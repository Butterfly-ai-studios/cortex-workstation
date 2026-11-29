#!/usr/bin/env python3
"""Always-listening voice loop (v2, fully OFFLINE).

Standalone background process -- separate from the Manager server so a mic
crash can never kill it. Runs on the Boss's Windows PC under his own user.

Pipeline:
  mic -> webrtcvad (always-on, cheap) -> on speech, capture utterance ->
  faster-whisper `base` (offline, multilingual en+bn) -> fuzzy-match the
  WAKE PHRASE (configurable, default "hey cortex"; must be within the first
  ~6 words; STT often mishears it as "hey codex", which counts) ->
  SMOOTH CONVERSATION (v2.1):
    * one-shot: if the wake utterance already contains a command
      ("Hey Cortex, what's the status"), answer it directly -- no ack
      round trip, no repeating yourself.
    * two-step: bare wake -> "Yes, Boss?" (Bangla wake -> Bangla ack)
      via TTS -> capture the follow-up command.
    * follow-up window: after a reply, 8s to just keep talking -- the
      next command needs NO wake word (Alexa-style follow-up mode).
  The wake phrase is ALWAYS stripped from the text sent to the Manager,
  so the brain never wastes a reply arguing about its own name. Commands
  go to the Manager's /chat API on 127.0.0.1 -> speak the reply.
  TTS is language-aware: English -> Windows SAPI (female voice default);
  Bangla -> Piper neural TTS (offline, `python -m piper` in the voice
  venv). One backend per reply; VAD stays paused while either speaks.

Privacy: after the one-time downloads (Whisper ~145MB, Piper ~105MB),
NO audio or text ever leaves this PC. STT, VAD and TTS are all local.

Honest limits (v2.2 of the loop):
  - No voice biometrics: ANY clear speech containing the wake phrase
    activates it (TV, guests). Pick a distinctive wake phrase.
  - No barge-in: the VAD is paused while TTS plays (no echo/self-trigger).
  - Far-field laptop mics are the weak link: speech from across the
    room may be too quiet to catch. A headset/webcam mic helps a lot;
    the energy gate drops anything under peak 0.05 (room noise is ~0.02,
    laptop-distance speech ~0.17, measured on his PC 2026-10-19).
  - STT is Whisper `small` (int8, CPU): EN perfect, Bangla proper with
    language='bn' (base was blind for Bangla -- wrong script, 13s).
    Accented/distant speech is the residual accuracy risk.
  - The free brain takes 3-8s; a filler phrase ("On it, Boss.") covers
    anything past 2.5s.
  - Needs the Manager server running (chat API on 127.0.0.1).

Settings + status live in <workdir>/voice.json, shared with the dashboard:
  settings: {enabled, wake_word, stt_lang, tts_voice, tts_mode}
  status:   {state, last_heard, last_transcript, native, heartbeat, piper}
  states:   idle (waiting for wake) | listening (heard speech) |
            active (awake, say the command) | thinking (brain working) |
            speaking (TTS reply playing)
The loop re-reads settings every cycle, so dashboard edits apply live.
"""

import difflib
import json
import os
import re
import string
import subprocess
import sys
import threading
import time
import urllib.request

# ---------------------------------------------------------------- constants

SAMPLE_RATE = 16000          # webrtcvad sweet spot
FRAME_MS = 30                # 10/20/30ms are the only valid webrtcvad sizes
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000   # 480
FRAME_BYTES = FRAME_SAMPLES * 2                  # 16-bit mono
VAD_AGGRESSIVENESS = 3       # 0..3; 3 = strictest. Measured on his PC:
                             # agg 2 gave 26 false onsets in 15s of room
                             # noise (loop spent all day transcribing noise).
ONSET_FRAMES = 6             # look at last N frames for speech onset
ONSET_VOICED = 4             # ...this many voiced => speech started
                             # (stricter: blips don't open a capture)

WHISPER_MODEL = "small"      # v2.2: base is blind for Bangla (hears the
                             # words but writes Arabic script; 13s for a
                             # 2.4s phrase). small = proper EN+Bangla in
                             # ~2-3.5s on his PC (measured).
WHISPER_HOTWORDS = "Cortex"  # bias STT toward the wake name (no downside)
GAIN_TARGET_PEAK = 0.7       # far-field laptop mics whisper-quiet; boost
GAIN_MAX = 12.0              # ...but never boost pure noise into speech
ENERGY_GATE_PEAK = 0.05      # measured on his PC: room noise peaks ~0.02,
                             # laptop-distance speech peaks ~0.17. Below
                             # this the capture is noise, not a command.
WAKE_SILENCE_S = 1.2         # end wake-check utterance after this silence
WAKE_MAX_S = 8.0             # ...or this long, whichever first
CMD_SILENCE_S = 2.0          # end command capture after this silence
                             # (2.0s: thinking pauses must not cut him off)
CMD_MAX_S = 20.0             # hard cap on one command
MIN_UTTERANCE_S = 0.5        # ignore blips shorter than this
FOLLOWUP_S = 8.0             # after a reply, listen this long for a
                             # follow-up command WITHOUT the wake word
MIN_ONESHOT_WORDS = 2        # wake remainder with >= this many words is
                             # treated as a command (one-shot, no ack)
WAKE_WINDOW_WORDS = 6        # wake phrase must start within first N words
WAKE_RATIO = 0.82            # difflib threshold for mispronunciations
WAKE_BARE_RATIO = 0.92       # stricter threshold for the bare last word
                             # ("cortex" without "hey") at utterance start
TTS_REPLY_CAP = 1000         # don't monologue; speak at most this many chars
CHAT_TIMEOUT_S = 60
API_DOWN_TTS_COOLDOWN_S = 60
HEARTBEAT_S = 10

DEFAULT_WAKE_WORD = "hey cortex"
DEFAULT_SETTINGS = {
    "enabled": True,
    "wake_word": DEFAULT_WAKE_WORD,
    "stt_lang": "auto",          # "en" | "bn" | "auto"
    "tts_voice": "",             # "" = auto-pick female en-US SAPI voice
    "tts_mode": "auto",          # "auto" (detect) | "en" | "bn"
}

_HERE = os.path.dirname(os.path.abspath(__file__))


# ---------------------------------------------------------------- pure logic
# (kept import-free so unit tests can exercise this without a mic/whisper)

def normalize_text(s):
    """Lowercase, strip punctuation -> plain word stream."""
    s = (s or "").lower()
    s = s.translate(str.maketrans("", "", string.punctuation))
    return re.sub(r"\s+", " ", s).strip()


# Whisper consistently mishears "cortex" as "codex" (and friends).
# Canonicalize BEFORE matching/stripping so the mishearing still wakes
# the loop -- and never reaches the Manager as a "wrong name" to argue
# about. Applied to both sides (transcript and configured phrase).
WAKE_ALIASES = (("codex", "cortex"), ("corteks", "cortex"),
                ("kortex", "cortex"), ("courtex", "cortex"))


def _canon_wake(s):
    s = normalize_text(s)
    for wrong, right in WAKE_ALIASES:
        s = re.sub(r"\b%s\b" % wrong, right, s)
    return s


def wake_match(transcript, wake_phrase):
    """True if the wake phrase opens the transcript (fuzzy-tolerant).

    The phrase must occur within the first WAKE_WINDOW_WORDS words --
    a TV sentence mentioning the name mid-sentence does NOT trigger.
    The bare last word of a multi-word phrase ("cortex" without "hey")
    also counts at utterance start, but with a STRICTER threshold.
    """
    t = _canon_wake(transcript)
    w = _canon_wake(wake_phrase)
    if not t or not w:
        return False
    words = t.split()
    wwords = w.split()
    window = words[:WAKE_WINDOW_WORDS]
    # exact: phrase is a prefix of the window
    if " ".join(window).startswith(w):
        return True
    # fuzzy: compare against the first len(wwords) and len(wwords)+1 words
    # (the +1 tolerates a leading filler like "uh").
    for n in (len(wwords), len(wwords) + 1):
        cand = " ".join(window[:n])
        if not cand:
            continue
        if difflib.SequenceMatcher(None, cand, w).ratio() >= WAKE_RATIO:
            return True
    # bare last word ("cortex") at utterance start: strict, no filler.
    if len(wwords) > 1 and window:
        bare = wwords[-1]
        if difflib.SequenceMatcher(None, window[0], bare).ratio() \
                >= WAKE_BARE_RATIO:
            return True
    return False


def strip_wake_prefix(text, wake_phrase):
    """Remove a leading wake phrase (fuzzy) from a command string.

    People naturally repeat the wake word WITH their command ("Hey
    Cortex, give me the status") -- and whisper often hears "codex".
    The Manager must never see the wake phrase as part of the request,
    otherwise it wastes the reply arguing about its own name ("this is
    not Codex...") instead of doing the work. Returns (remainder,
    exact): remainder stripped ("" when nothing is left), and exact=True
    when the phrase matched EXACTLY (after canonicalizing mishearings).
    The one-shot path only trusts exact matches -- a fuzzy borderline
    (e.g. a TV sentence "the cortex is part of the brain", ratio 0.9)
    must never fire a command on its own.
    """
    t = _canon_wake(text)
    w = _canon_wake(wake_phrase)
    if not t or not w:
        return t, False
    words = t.split()
    wwords = w.split()
    # exact: the phrase is a prefix of the whole transcript
    if t == w or t.startswith(w + " "):
        return t[len(w):].strip(), True
    # fuzzy: drop the first len(wwords) (or +1 filler) words when they
    # look like the wake phrase
    for n in (len(wwords), len(wwords) + 1):
        cand = " ".join(words[:n])
        if cand and difflib.SequenceMatcher(None, cand, w).ratio() \
                >= WAKE_RATIO:
            return " ".join(words[n:]).strip(), False
    # bare last word ("cortex") at start: strict, mirrors wake_match
    if len(wwords) > 1 and words:
        if difflib.SequenceMatcher(None, words[0], wwords[-1]).ratio() \
                >= WAKE_BARE_RATIO:
            return " ".join(words[1:]).strip(), True
    return t, False


def validate_wake_word(s):
    """Shared validation rule (the server enforces the same)."""
    s = (s or "").strip()
    if len(s) < 2 or len(s) > 60:
        raise ValueError("wake_word must be 2-60 characters")
    if "\n" in s or "\r" in s:
        raise ValueError("wake_word must be a single line")
    return s


class VadGate:
    """Speech-onset detector over webrtcvad frames (testable without audio)."""

    def __init__(self, vad=None, aggressiveness=VAD_AGGRESSIVENESS):
        # vad is injectable for tests; real one is created lazily.
        self._vad = vad
        self._aggr = aggressiveness
        self._recent = []

    def _ensure(self):
        if self._vad is None:
            import webrtcvad
            self._vad = webrtcvad.Vad(self._aggr)

    def is_voiced(self, frame_bytes):
        self._ensure()
        return bool(self._vad.is_speech(frame_bytes, SAMPLE_RATE))

    def onset(self, voiced):
        """Feed one frame's voiced bool; True when speech just started."""
        self._recent.append(bool(voiced))
        del self._recent[:-ONSET_FRAMES]
        return (len(self._recent) == ONSET_FRAMES
                and sum(self._recent) >= ONSET_VOICED)

    def reset(self):
        """Forget recent frames (call after TTS: room state is stale)."""
        self._recent = []


def read_settings(path):
    """Merge voice.json over defaults; never crash on a bad file."""
    cfg = dict(DEFAULT_SETTINGS)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            for k in ("enabled", "wake_word", "stt_lang", "tts_voice",
                       "tts_mode"):
                if k in data:
                    cfg[k] = data[k]
            try:
                cfg["wake_word"] = validate_wake_word(cfg["wake_word"])
            except (ValueError, TypeError):
                cfg["wake_word"] = DEFAULT_WAKE_WORD
            if cfg["stt_lang"] not in ("en", "bn", "auto"):
                cfg["stt_lang"] = "auto"
            if cfg["tts_mode"] not in ("en", "bn", "auto"):
                cfg["tts_mode"] = "auto"
            cfg["enabled"] = bool(cfg["enabled"])
            if not isinstance(cfg.get("tts_voice"), str):
                cfg["tts_voice"] = ""
            cfg["tts_voice"] = cfg["tts_voice"].strip()[:120]
    except (OSError, ValueError):
        pass
    return cfg


def write_status(path, state, settings, last_heard=None, last_transcript=None):
    """Atomic-ish status write for the dashboard (temp file + replace)."""
    payload = {
        "enabled": bool(settings.get("enabled", True)),
        "wake_word": settings.get("wake_word", DEFAULT_WAKE_WORD),
        "stt_lang": settings.get("stt_lang", "auto"),
        "tts_voice": settings.get("tts_voice", "") or "",
        "tts_mode": settings.get("tts_mode", "auto"),
        "default_voice": SAPI_DEFAULT_VOICE,  # Cortex female default (or None)
        "sapi_voices": list(SAPI_VOICES),  # for the dashboard dropdown
        "piper": piper_available(),        # Bangla TTS backend present?
        "state": state,  # idle|listening|active|thinking|speaking
        "last_heard": last_heard,
        "last_transcript": (last_transcript or "")[:200],
        "native": True,                       # this loop owns TTS; dashboard
        "heartbeat": time.time(),             # must NOT double-speak
    }
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f)
        os.replace(tmp, path)
    except OSError:
        pass


# ---------------------------------------------------------------- audio I/O

def open_mic():
    """pyaudio preferred, sounddevice fallback. Returns (stream, close_fn)."""
    try:
        import pyaudio
        pa = pyaudio.PyAudio()
        stream = pa.open(format=pyaudio.paInt16, channels=1,
                         rate=SAMPLE_RATE, input=True,
                         frames_per_buffer=FRAME_SAMPLES)
        return stream, lambda: (stream.stop_stream(), stream.close(),
                                pa.terminate())
    except Exception as e1:
        try:
            import sounddevice as sd
            stream = sd.RawInputStream(samplerate=SAMPLE_RATE, channels=1,
                                       dtype="int16",
                                       blocksize=FRAME_SAMPLES)
            stream.start()
            return stream, stream.close
        except Exception as e2:
            raise RuntimeError(
                "No microphone backend: pyaudio failed (%s); "
                "sounddevice failed (%s). Re-run install-voice.ps1."
                % (e1, e2))


def read_frame(stream):
    data = stream.read(FRAME_SAMPLES, exception_on_overflow=False)
    if isinstance(data, tuple):          # sounddevice returns (data, overflow)
        data = data[0]
    raw = bytes(data)
    if len(raw) < FRAME_BYTES:           # pad short reads; never feed VAD junk
        raw = raw + b"\x00" * (FRAME_BYTES - len(raw))
    return raw[:FRAME_BYTES]


# ---------------------------------------------------------------- speech

_whisper_model = None
SAPI_VOICES = []            # installed Windows TTS voices, enumerated at startup
SAPI_DEFAULT_VOICE = None   # Cortex default: preferred female en-US voice

# Substrings marking well-known female SAPI voices (Windows ships
# "Microsoft Zira Desktop" en-US female / "Microsoft David Desktop" male).
FEMALE_TOKENS = ("zira", "female", "aria", "jenny", "samantha", "eva")


def list_sapi_voices():
    """Names of installed SAPI voices (e.g. Microsoft David/Desktop)."""
    ps = ("Add-Type -AssemblyName System.Speech; "
          "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
          "$s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name }")
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, text=True, timeout=30)
        names = [ln.strip() for ln in (out.stdout or "").splitlines()
                 if ln.strip()]
        return [n for n in names if len(n) <= 120]
    except Exception:
        return []


def _choose_female(pairs):
    """Pure heuristic over [(name, culture)] -> preferred female voice name.

    Female en-US first, then female en-*, then any female voice.
    `pairs` is injectable so unit tests don't need PowerShell.
    """
    def is_female(name):
        nl = name.lower()
        return any(tok in nl for tok in FEMALE_TOKENS)

    def culture_rank(culture):
        c = (culture or "").lower()
        if c.startswith("en-us"):
            return 0
        if c.startswith("en"):
            return 1
        return 2

    cands = [(culture_rank(c), n) for n, c in pairs if is_female(n)]
    if not cands:
        return None
    cands.sort(key=lambda t: t[0])
    return cands[0][1]


def pick_female_voice():
    """Preferred female SAPI voice for Cortex; None if none installed."""
    ps = ("Add-Type -AssemblyName System.Speech; "
          "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
          "$s.GetInstalledVoices() | ForEach-Object { "
          "$_.VoiceInfo.Name + '|' + $_.VoiceInfo.Culture.Name }")
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, text=True, timeout=30)
        pairs = []
        for ln in (out.stdout or "").splitlines():
            ln = ln.strip()
            if "|" in ln:
                name, _, culture = ln.partition("|")
                pairs.append((name.strip(), culture.strip()))
        return _choose_female(pairs)
    except Exception:
        return None


def _resolve_voice(requested):
    """Which SAPI voice to use. Explicit pick wins; otherwise Cortex's
    female default when one was found, else None (system default).
    Never raises."""
    if requested and requested in SAPI_VOICES:
        return requested
    if SAPI_DEFAULT_VOICE and SAPI_DEFAULT_VOICE in SAPI_VOICES:
        return SAPI_DEFAULT_VOICE
    return None


def _sapi_command(text, voice_name=None):
    safe = (text or "").replace("'", "''")
    parts = ["Add-Type -AssemblyName System.Speech;",
             "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;",
             "$s.Rate = 0;"]
    if voice_name:
        parts.append("$s.SelectVoice('%s');" % voice_name.replace("'", "''"))
    parts.append("$s.Speak('%s');" % safe)
    return " ".join(parts)


def speak(text, voice_name=None):
    """Windows SAPI TTS via PowerShell -- fully offline. Blocks while talking."""
    text = (text or "").strip()
    if not text:
        return
    ps = _sapi_command(text, _resolve_voice(voice_name))
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive",
                        "-Command", ps],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=120, check=False)
    except Exception:
        pass


def has_bangla(s):
    """True if the text contains any Bengali Unicode (U+0980-U+09FF)."""
    return any("\u0980" <= ch <= "\u09ff" for ch in (s or ""))


PIPER_VOICE_NAME = "bn_BD-google-medium"   # only bn voice shipped by piper-voices
PIPER_SPEAKER = 0                          # default speaker of that voice


def _piper_model():
    """Path of the bundled Bangla voice model (installer puts it here)."""
    base = os.path.normpath(os.path.join(_HERE, os.pardir, "voice", "piper"))
    return base, os.path.join(base, PIPER_VOICE_NAME + ".onnx")


def piper_available():
    """True when the piper-tts package is importable AND the bn voice
    model (+ its .json) exists. Both are needed to speak Bangla."""
    _base, model = _piper_model()
    try:
        import piper  # noqa: F401  (bundled binary + espeak data)
    except Exception:
        return False
    return os.path.isfile(model) and os.path.isfile(model + ".json")


def speak_piper(text):
    """Bangla TTS via local Piper (offline neural). Blocks while talking.

    Writes a temp WAV then plays it with SoundPlayer -- same audio path as
    SAPI (speakers, no network). Returns True on success.
    """
    base, model = _piper_model()
    text = (text or "").strip()
    if not text or not piper_available():
        return False
    wav = os.path.join(base, "_reply.wav")
    try:
        # piper-tts runs in-process via `python -m piper`; it bundles its
        # own espeak-ng data, so no extra files are needed.
        p = subprocess.run(
            [sys.executable, "-m", "piper", "--model", model,
             "--speaker", str(PIPER_SPEAKER), "--output_file", wav],
            input=text.encode("utf-8"),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=90)
        if p.returncode != 0 or not os.path.isfile(wav):
            return False
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "(New-Object System.Media.SoundPlayer '%s').PlaySync()"
             % wav.replace("'", "''")],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=180, check=False)
        return True
    except Exception:
        return False
    finally:
        try:
            os.remove(wav)
        except OSError:
            pass


def speak_reply(text, settings):
    """Language-aware TTS dispatcher -- one backend per reply.

    tts_mode "auto": Bangla (Bengali Unicode present) -> Piper bn voice,
    else -> SAPI female en-US voice. "en"/"bn" force a backend (Piper falls
    back to SAPI when missing). Returns "piper" | "sapi".
    """
    mode = (settings or {}).get("tts_mode", "auto")
    if mode == "bn":
        use_piper = True
    elif mode == "en":
        use_piper = False
    else:
        use_piper = has_bangla(text)
    if use_piper and piper_available() and speak_piper(text):
        return "piper"
    speak(text, (settings or {}).get("tts_voice"))
    return "sapi"


def get_model(models_dir):
    global _whisper_model
    if _whisper_model is None:
        from faster_whisper import WhisperModel
        _whisper_model = WhisperModel(
            WHISPER_MODEL, device="cpu", compute_type="int8",
            download_root=models_dir)
    return _whisper_model


def frames_peak(frames):
    """Peak amplitude of captured frames (0..1). Cheap noise gate."""
    import numpy as np
    if not frames:
        return 0.0
    audio = np.frombuffer(b"".join(frames), dtype=np.int16).astype("float32")
    return float(np.max(np.abs(audio)) / 32768.0)


def transcribe(frames, models_dir, lang="auto"):
    """frames: list of 16-bit mono byte frames -> transcript text.

    - gain-normalizes far-field (quiet) audio before STT
    - hotwords bias the wake name "Cortex"
    - auto-lang retries whisper's favorite Bengali misdetect ("hi") as "bn"
    """
    import numpy as np
    audio = np.frombuffer(b"".join(frames), dtype=np.int16).astype("float32")
    audio /= 32768.0
    if audio.size < int(SAMPLE_RATE * MIN_UTTERANCE_S):
        return ""
    peak = float(np.max(np.abs(audio)))
    if peak > 0 and peak < GAIN_TARGET_PEAK:
        audio = audio * min(GAIN_TARGET_PEAK / peak, GAIN_MAX)
    model = get_model(models_dir)

    def _run(language):
        kwargs = {"beam_size": 1, "vad_filter": False,
                  "hotwords": WHISPER_HOTWORDS}
        if language in ("en", "bn"):
            kwargs["language"] = language
        segments, info = model.transcribe(audio, **kwargs)
        return ("".join(s.text for s in segments).strip(), info.language)

    text, detected = _run(lang if lang in ("en", "bn") else None)
    if lang not in ("en", "bn") and detected == "hi":
        # whisper reads Bengali as Hindi (Devanagari, same words). Retry.
        text, _ = _run("bn")
    return text


# ---------------------------------------------------------------- manager API

def load_manager_cfg():
    path = os.path.join(_HERE, "config.json")
    with open(path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    token = (cfg.get("auth_token") or "").strip()
    if not token or token.startswith("CHANGE_ME"):
        raise RuntimeError("config.json still holds the placeholder token -- "
                           "run install.ps1 first.")
    port = int(cfg.get("api", {}).get("port", 24700))
    # resolve workdir exactly like llm.resolve_workdir
    wd = cfg.get("workdir", "./work")
    workdir = wd if os.path.isabs(wd) else os.path.join(_HERE, wd)
    return token, port, workdir


def chat_api(port, token, message, history=None):
    body = json.dumps({"message": message,
                       "history": history or []}).encode("utf-8")
    req = urllib.request.Request(
        "http://127.0.0.1:%d/chat" % port, data=body,
        headers={"Content-Type": "application/json",
                 "X-Manager-Token": token},
        method="POST")
    with urllib.request.urlopen(req, timeout=CHAT_TIMEOUT_S) as resp:
        return json.loads(resp.read().decode("utf-8"))


# ---------------------------------------------------------------- the loop

def capture_utterance(stream, gate, silence_s, max_s, on_state=None):
    """Capture frames until `silence_s` of quiet or `max_s` total.

    Returns (frames, seconds). Leading silence is trimmed by the caller
    starting capture on onset; trailing silence is stripped here.
    """
    frames = []
    silent = 0.0
    total = 0.0
    frame_s = FRAME_MS / 1000.0
    while total < max_s:
        fr = read_frame(stream)
        frames.append(fr)
        total += frame_s
        if gate.is_voiced(fr):
            silent = 0.0
        else:
            silent += frame_s
        if on_state and int(total * 2) != int((total - frame_s) * 2):
            on_state()
        if silent >= silence_s and total >= MIN_UTTERANCE_S:
            # strip trailing silence
            keep = int(len(frames) - silent / frame_s)
            return frames[:max(keep, 0)], total - silent
    return frames, total


def main():
    global SAPI_VOICES, SAPI_DEFAULT_VOICE
    token, port, workdir = load_manager_cfg()
    os.makedirs(workdir, exist_ok=True)
    SAPI_VOICES = list_sapi_voices()
    SAPI_DEFAULT_VOICE = pick_female_voice()
    print("SAPI voices: %s" % (", ".join(SAPI_VOICES) or "none found"),
          flush=True)
    if SAPI_DEFAULT_VOICE:
        print("Cortex default voice (female): %s" % SAPI_DEFAULT_VOICE,
              flush=True)
    else:
        print("No female SAPI voice found; using the system default voice.",
              flush=True)
    voice_path = os.path.join(workdir, "voice.json")
    # Models live next to the install (<AgentWorkstation>/voice/models),
    # NOT in the data dir -- split-drive safe, and the installer pre-downloads.
    models_dir = os.path.normpath(os.path.join(_HERE, os.pardir, "voice",
                                               "models"))
    os.makedirs(models_dir, exist_ok=True)

    stream, close_mic = open_mic()
    gate = VadGate()
    last_api_down_tts = 0.0
    last_heartbeat = 0.0
    # Preload the STT model now (small takes ~15s once): the first real
    # utterance must not pay for it while the Boss is waiting.
    print("Loading STT model (%s)..." % WHISPER_MODEL, flush=True)
    get_model(models_dir)
    print("STT model ready.", flush=True)

    # Diagnostics survive heartbeats: a status write without explicit
    # heard/transcript keeps the last ones (the dashboard shows them).
    diag = {"heard": None, "transcript": None}
    history = []   # rolling voice conversation: [{role, content}], last 6 turns

    def status(state, settings, heard=None, transcript=None):
        if heard is not None:
            diag["heard"] = heard
        if transcript is not None:
            diag["transcript"] = transcript
        write_status(voice_path, state, settings,
                     last_heard=diag["heard"],
                     last_transcript=diag["transcript"])

    def capture_command(settings):
        """Capture one command utterance -> transcript ("" on trouble).

        The energy gate drops noise blips BEFORE the (slow) transcription:
        room noise peaks around 0.02 on his PC, real speech around 0.17.
        """
        frames, dur = capture_utterance(stream, gate, CMD_SILENCE_S,
                                        CMD_MAX_S)
        if dur < MIN_UTTERANCE_S:
            return ""
        if frames_peak(frames) < ENERGY_GATE_PEAK:
            return ""
        try:
            return transcribe(frames, models_dir, settings["stt_lang"])
        except Exception:
            return ""

    FILLER_WAIT_S = 2.5   # if the brain takes longer, say something first

    def ask_and_speak(cmd, settings, heard_at, history):
        """Stage 3: Manager brain -> TTS reply. Returns the reply text,
        or None when the brain did not answer.

        The free brain can take 5-8s; silence feels broken, so after
        FILLER_WAIT_S the loop says a short filler ("On it, Boss.") and
        keeps waiting -- perceived latency drops to one breath.
        """
        nonlocal last_api_down_tts
        status("thinking", settings, heard=heard_at, transcript=cmd)
        box = {}

        def _call():
            try:
                box["r"] = chat_api(port, token, cmd, history)
            except Exception as e:
                box["e"] = e

        th = threading.Thread(target=_call, daemon=True)
        th.start()
        th.join(FILLER_WAIT_S)
        if th.is_alive():
            speak_reply("দেখছি, বস।" if has_bangla(cmd) else "On it, Boss.",
                        settings)
            th.join(CHAT_TIMEOUT_S)
        if "e" in box:
            now = time.time()
            if now - last_api_down_tts > API_DOWN_TTS_COOLDOWN_S:
                speak_reply(
                    "The Manager isn't answering right now, Boss.",
                    settings)
                last_api_down_tts = now
            return None
        reply = (box["r"].get("reply") or "").strip() or \
            "I heard you, Boss, but I have no words right now."
        status("speaking", settings, heard=heard_at, transcript=cmd)
        speak_reply(reply[:TTS_REPLY_CAP], settings)
        time.sleep(0.3)   # let the room settle before VAD resumes
        return reply

    def wait_for_followup(settings):
        """After a reply, listen up to FOLLOWUP_S for the Boss to just
        keep talking (no wake word). Returns the transcript or ""."""
        deadline = time.time() + FOLLOWUP_S
        while time.time() < deadline:
            fr = read_frame(stream)
            if gate.onset(gate.is_voiced(fr)):
                break
        else:
            return ""
        status("listening", settings)
        return capture_command(settings)

    try:
        while True:
            settings = read_settings(voice_path)
            now = time.time()
            if now - last_heartbeat >= HEARTBEAT_S:
                status("idle", settings)
                last_heartbeat = now
            if not settings["enabled"]:
                time.sleep(0.5)
                continue

            fr = read_frame(stream)
            if not gate.onset(gate.is_voiced(fr)):
                continue

            # ---- Stage 1: speech! capture a wake-check utterance ----
            status("listening", settings)
            frames, dur = capture_utterance(stream, gate, WAKE_SILENCE_S,
                                            WAKE_MAX_S)
            if dur < MIN_UTTERANCE_S:
                status("idle", settings)
                continue
            heard_at = time.strftime("%Y-%m-%d %H:%M:%S")
            if frames_peak(frames) < ENERGY_GATE_PEAK:
                # room noise (peaks ~0.02 on his PC), not the Boss (~0.17)
                status("idle", settings, heard=heard_at,
                       transcript="(room noise)")
                continue
            try:
                text = transcribe(frames, models_dir, settings["stt_lang"])
            except Exception:
                status("idle", settings)
                continue
            if not wake_match(text, settings["wake_word"]):
                # TV / background chatter: heard, but not for us.
                status("idle", settings, heard=heard_at, transcript=text)
                continue
            # a fresh conversation starts here: forget the old context
            history = []

            # ---- Stage 2: WAKE! one-shot, or ack + capture ----
            # The wake phrase never reaches the Manager: strip it first.
            # One-shot fires only on an EXACT match of the leading phrase
            # (after canonicalizing STT mishearings like "codex") -- a
            # fuzzy borderline never issues a command on its own.
            remainder, exact = strip_wake_prefix(text, settings["wake_word"])
            if exact and len(remainder.split()) >= MIN_ONESHOT_WORDS:
                # One-shot: "Hey Cortex, give me the status" -- the
                # command is already here. No ack round trip, no
                # repeating yourself.
                cmd = remainder
            else:
                status("active", settings, heard=heard_at, transcript=text)
                # language-mirroring ack: Bangla wake -> Bangla ack
                ack = "হ্যাঁ বস, শুনছি" if has_bangla(text) else "Yes, Boss?"
                speak_reply(ack, settings)
                gate.reset()
                cmd = capture_command(settings)
                if not cmd:
                    status("idle", settings, heard=heard_at)
                    continue
                cmd, _ = strip_wake_prefix(cmd, settings["wake_word"])
                if not cmd:
                    status("idle", settings, heard=heard_at)
                    continue

            # ---- Stage 3 + follow-up: one smooth conversation ----
            while True:
                reply = ask_and_speak(cmd, settings, heard_at, history)
                if reply is None:
                    status("idle", settings, heard=heard_at, transcript=cmd)
                    break
                # remember the exchange so follow-ups have context
                history.append({"role": "user", "content": cmd})
                history.append({"role": "assistant", "content": reply[:400]})
                history = history[-12:]   # last 6 turns
                # The Boss can just keep talking -- no wake word needed
                # inside the follow-up window.
                gate.reset()
                nxt = wait_for_followup(settings)
                if not nxt:
                    status("idle", settings, heard=heard_at, transcript=cmd)
                    break
                cmd = strip_wake_prefix(nxt, settings["wake_word"])[0]
                if not cmd:
                    status("idle", settings, heard=heard_at, transcript=cmd)
                    break
                heard_at = time.strftime("%Y-%m-%d %H:%M:%S")
    except KeyboardInterrupt:
        pass
    finally:
        try:
            close_mic()
        except Exception:
            pass


if __name__ == "__main__":
    main()
