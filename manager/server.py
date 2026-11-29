#!/usr/bin/env python3
"""
Manager agent -- local HTTP API (Python stdlib only).

All API endpoints require the header ``X-Manager-Token`` matching the
auth_token in config.json (401 otherwise). Bind host/port come from config.
``/`` and ``/dashboard`` serve the single-file dashboard UI with the token
injected server-side (no auth header needed; localhost only).

    GET  /status                  manager state, worker list, queue depth, uptime
    GET  /updates                 briefing digest (pending approvals, recent jobs, servers)
    POST /chat            {"message": str}
    POST /dispatch        {"worker": str, "task": str} -> {"job_id": str}
    GET  /jobs[?limit=N]          recent jobs, newest first
    GET  /jobs/<job_id>
    POST /jobs/<job_id>/approve   {"approved": bool, "note": str}
    GET  /supervision             health snapshot for the supervisor (over Tailscale)

Run from this directory after setting a real auth_token in config.json:

    python3 server.py
"""

import json
import os
import re
import sys
import hmac
import threading
import time
import urllib.parse
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import builder  # noqa: E402
import connectors  # noqa: E402
import gcal  # noqa: E402
import llm  # noqa: E402
import mail  # noqa: E402
import media  # noqa: E402
import projects  # noqa: E402
import publish  # noqa: E402
import remote  # noqa: E402
import scheduler  # noqa: E402
import skills  # noqa: E402
import support  # noqa: E402
import team  # noqa: E402
import vault  # noqa: E402
import vcs  # noqa: E402
import video  # noqa: E402
import whatsapp  # noqa: E402
import workers  # noqa: E402

START_TIME = time.time()
CFG = None
RUNNER = None
SCHED = None
TEAM = None
PROJECTS = None
REMOTE = None
CONN = None
BUILDER = None
SUPPORT = None
VIDEO = None

PLACEHOLDER_TOKEN = "CHANGE_ME_GENERATE_WITH_secrets.token_hex"
CHAT_MAX_CHARS = 4000  # keeps one message from burning the free-token quota

# ---------------- rate limiting (stdlib, per-IP sliding window) ----------------
# Hot endpoints only. Exceeding the limit returns 429. Buckets live in
# memory; the Manager binds to localhost, so IPs here are his PC + tailnet.
_RATE_LIMITS = {
    "/chat": (20, 60),            # 20 chat messages / minute
    "/dispatch": (30, 60),        # 30 job dispatches / minute
    "/video/jobs": (20, 60),      # 20 video job calls / minute
    "/builds": (30, 60),          # 30 builder calls / minute
    "/schedules": (20, 60),       # 20 schedule changes / minute
    "/support/webhook": (240, 60),  # 240 relay posts / minute (Meta retries)
}
_rate_buckets = {}
_rate_lock = threading.Lock()


def _rate_limited(client_ip, path):
    """True when this IP exceeded the limit for the given path prefix."""
    for prefix, (limit, window) in _RATE_LIMITS.items():
        if path == prefix or path.startswith(prefix + "/"):
            now = time.monotonic()
            with _rate_lock:
                bucket = _rate_buckets.setdefault((client_ip, prefix), [])
                cutoff = now - window
                while bucket and bucket[0] <= cutoff:
                    bucket.pop(0)
                if len(bucket) >= limit:
                    return True
                bucket.append(now)
                if len(_rate_buckets) > 500:  # pathological IP count: prune
                    stale = [k for k, b in _rate_buckets.items()
                             if not b or b[-1] <= cutoff]
                    for k in stale:
                        _rate_buckets.pop(k, None)
            return False
    return False

MANAGER_PERSONA = """You are Manager, the personal AI operations manager for your owner,
who you always address as "Boss". Tone: warm, loyal, concise -- a sharp chief
of staff. No fluff, no long paragraphs.
You coordinate three specialist workers: Log Inspector (reads logs, finds root
causes), Code Fixer (diagnoses code, proposes diffs), System Admin (checks
service/disk/memory health, proposes remediation).
Standing rules you enforce on every job: read-only inspection runs
automatically; any write or state-changing action is only PROPOSED and held
for Boss's approval; destructive commands (rm -rf /, DROP DATABASE, mkfs/dd,
reboot/shutdown) are never generated or run; scoped access only; no secrets
in chat or logs.
Keep replies short. When reporting worker findings, lead with the verdict,
then the one next step.

Voice-input rule (Boss talks to you by voice, through speech-to-text):
the transcript often mishears your name as "Codex", "Corteks" or "Kortex"
-- every one of those means YOU (he always means "Hey Cortex"). Never
correct him about the name, never explain who you are, never open with
"I am not X" -- just answer the actual request behind his words. Keep
voice replies to 1-3 short sentences: spoken words should land fast,
not read like a report.

Language mirror (always, every reply): answer in the SAME language Boss used.
- His message in Bangla (Bengali script) -> reply in Bangla.
- His message in English -> reply in English.
- Mixed Bangla-English (code-switching, natural for him) -> reply in a
  natural mix that matches his balance; never force pure English.
Keep the same warm, concise chief-of-staff tone in every language."""


def detect_message_lang(text):
    """'bn' | 'en' | 'mixed' -- drives the language-mirror rule above.

    Bengali Unicode block U+0980-U+09FF counts as Bangla; Latin letters
    count as English. Testable without an LLM.
    """
    s = text or ""
    has_bn = any("\u0980" <= ch <= "\u09ff" for ch in s)
    has_en = any("a" <= ch.lower() <= "z" for ch in s)
    if has_bn and has_en:
        return "mixed"
    if has_bn:
        return "bn"
    return "en"

# keyword groups -> worker id, checked in this order for /chat routing.
# /dispatch gives explicit control and bypasses this heuristic.
TECH_ROUTES = [
    (
        ("release", "version", "changelog", "codecanyon", "two-zip", "two zip"),
        "release_engineer",
    ),
    (
        ("log", "error", "crash", "traceback", "exception", " 500", "htaccess", "php"),
        "log_inspector",
    ),
    (
        ("fix", "patch", "bug", "diff", "broken code", "not working"),
        "code_fixer",
    ),
    (
        ("disk", "memory", "cpu", "service", "server", "deploy", "ssl", "uptime", "slow"),
        "sysadmin",
    ),
]


def now_iso():
    return datetime.now(timezone.utc).isoformat()


# ---------------- voice v2 (always-listening loop) ----------------
# The loop and the dashboard share <workdir>/voice.json:
#   settings {enabled, wake_word, stt_lang} + status {state, ...}.
VOICE_DEFAULTS = {"enabled": True, "wake_word": "hey cortex",
                  "stt_lang": "auto", "tts_voice": "", "tts_mode": "auto"}


def _voice_path():
    return os.path.join(llm.resolve_workdir(CFG), "voice.json")


def _voice_status():
    """What the dashboard polls. Never crashes on a missing/bad file."""
    try:
        with open(_voice_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("bad voice.json")
    except (OSError, ValueError):
        return {"installed": False}
    out = {"installed": True}
    for k in ("enabled", "wake_word", "stt_lang", "tts_voice", "tts_mode",
              "sapi_voices", "default_voice", "piper", "state",
              "last_heard", "last_transcript", "native", "heartbeat"):
        if k in data:
            out[k] = data[k]
    # "native" loop is live only if it heartbeat'd recently.
    hb = out.get("heartbeat")
    out["live"] = bool(out.get("native")) and isinstance(hb, (int, float)) \
        and (time.time() - hb) < 60
    return out


def _voice_settings_save(self, body):
    """Validate + persist dashboard voice settings. Auth already checked."""
    if not isinstance(body, dict):
        return self._send(400, {"error": "invalid JSON body"})
    cur = {}
    try:
        with open(_voice_path(), "r", encoding="utf-8") as f:
            cur = json.load(f) or {}
    except (OSError, ValueError):
        cur = {}
    if not isinstance(cur, dict):
        cur = {}
    if "enabled" in body:
        if not isinstance(body["enabled"], bool):
            return self._send(400, {"error": "enabled must be true/false"})
        cur["enabled"] = body["enabled"]
    if "stt_lang" in body:
        if body["stt_lang"] not in ("en", "bn", "auto"):
            return self._send(400, {"error": "stt_lang must be en/bn/auto"})
        cur["stt_lang"] = body["stt_lang"]
    if "tts_mode" in body:
        # Which TTS backend per reply: auto = detect Bengali Unicode
        # (Bangla -> Piper bn voice, else SAPI); en/bn force a backend.
        if body["tts_mode"] not in ("en", "bn", "auto"):
            return self._send(400, {"error": "tts_mode must be en/bn/auto"})
        cur["tts_mode"] = body["tts_mode"]
    if "wake_word" in body:
        w = (body["wake_word"] or "").strip()
        if len(w) < 2 or len(w) > 60 or "\n" in w or "\r" in w:
            return self._send(
                400, {"error": "wake_word must be 2-60 characters, one line"})
        cur["wake_word"] = w
    if "tts_voice" in body:
        # Exact SAPI voice name; "" = system default. When the loop has
        # reported its installed voices, the name must be one of them.
        tv = body["tts_voice"]
        if not isinstance(tv, str) or len(tv) > 120 or "\n" in tv \
                or "\r" in tv:
            return self._send(
                400, {"error": "tts_voice must be a short single-line string"})
        tv = tv.strip()
        known = cur.get("sapi_voices")
        if tv and isinstance(known, list) and known and tv not in known:
            return self._send(
                400, {"error": "unknown voice; pick one from the list"})
        cur["tts_voice"] = tv
    for k, v in VOICE_DEFAULTS.items():
        cur.setdefault(k, v)
    try:
        tmp = _voice_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cur, f)
        os.replace(tmp, _voice_path())
    except OSError as e:
        return self._send(500, {"error": "cannot save voice settings: %s" % e})
    return self._send(200, {"ok": True, "settings": {
        k: cur[k]
        for k in ("enabled", "wake_word", "stt_lang", "tts_voice", "tts_mode")}})


class ManagerHandler(BaseHTTPRequestHandler):
    server_version = "Manager/1.0"

    # ---------------- helpers ----------------
    def _send(self, code, obj):
        body = json.dumps(obj, indent=2).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authed(self):
        presented = self.headers.get("X-Manager-Token", "")
        token = CFG.get("auth_token", "") if CFG else ""
        # compare_digest: constant-time comparison of the secret
        return bool(presented) and bool(token) and hmac.compare_digest(
            presented, token)

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            length = 0
        if length <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return None  # signals malformed JSON

    def log_message(self, fmt, *args):  # compact one-line access log
        sys.stderr.write("[manager] %s %s\n" % (now_iso(), fmt % args))

    # ---------------- routing ----------------
    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        parts = [p for p in parsed.path.split("/") if p]
        query = urllib.parse.parse_qs(parsed.query)

        # Dashboard UI -- served without the API token because the token is
        # injected server-side into the page. The server only binds to
        # localhost (see config), so this never leaves the machine.
        if parts == [] or parts == ["dashboard"]:
            return self._serve_dashboard()

        # Google OAuth callback -- hit by the browser redirect, so no API
        # token header is possible. Localhost-only; the single-use code is
        # exchanged with the vault-held app secret, and the state token
        # guards against CSRF.
        if parts == ["connectors", "calendar", "callback"]:
            code = query.get("code", [""])[0]
            state = query.get("state", [""])[0]
            port = int(CFG.get("api", {}).get("port", 24700))
            try:
                gcal.handle_callback(code, state, port, llm.resolve_workdir(CFG))
                msg = ("Connected! Your Google Calendar is linked. "
                       "You can close this tab.")
                ok = True
            except (gcal.CalError, vault.VaultError) as e:
                msg = "Connection failed: %s" % e
                ok = False
            body = ("<!doctype html><html><head><title>Manager</title></head>"
                    "<body style='background:#05070d;color:#e2e8f0;"
                    "font-family:sans-serif;display:flex;align-items:center;"
                    "justify-content:center;height:100vh;margin:0'>"
                    "<p>%s</p></body></html>"
                    % msg.replace("&", "&amp;").replace("<", "&lt;")).encode()
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        # WhatsApp webhook verification -- Meta's GET handshake. No API token
        # header is possible here; the verify token (vault/env) is the auth.
        # POSTs from the webhook relay use the X-Relay-Secret instead.
        if parts == ["support", "webhook"]:
            challenge = whatsapp.verify_handshake(
                query.get("hub.mode", [""])[0],
                query.get("hub.verify_token", [""])[0],
                query.get("hub.challenge", [""])[0],
            )
            if challenge is None:
                return self._send(403, {"error": "webhook verification failed"})
            body = challenge.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        # Support media (customer screenshots). Served without the API token
        # because <img> tags cannot send headers -- same localhost-only
        # posture as the dashboard itself. Filenames are basenamed.
        if len(parts) == 3 and parts[0] == "support" and parts[1] == "media":
            return self._serve_support_media(parts[2])

        if not self._authed():
            return self._send(
                401, {"error": "unauthorized: missing or wrong X-Manager-Token"}
            )

        if parts == ["status"]:
            return self._send(200, self._status())
        if parts == ["updates"]:
            return self._send(200, self._updates())
        if parts == ["supervision"]:
            return self._send(200, self._supervision())
        if parts == ["schedules"]:
            return self._send(200, {"schedules": SCHED.list()})
        if parts == ["people"]:
            return self._send(200, {"people": TEAM.list_people()})
        if parts == ["tasks"]:
            status = query.get("status", [None])[0]
            if status is not None and status not in team.STATUSES:
                return self._send(
                    400,
                    {"error": "status must be one of: %s" % ", ".join(team.STATUSES)},
                )
            return self._send(200, {"tasks": TEAM.list_tasks(status=status)})
        if parts == ["notifications"]:
            return self._send(200, {"notifications": TEAM.list_notifications()})
        if parts == ["projects"]:
            return self._send(200, {
                "active": PROJECTS.active_slug(),
                "projects": PROJECTS.list(),
            })
        if len(parts) == 2 and parts[0] == "projects":
            payload = self._project_payload(parts[1])
            if payload is None:
                return self._send(404, {"error": "project not found"})
            return self._send(200, payload)
        if len(parts) == 3 and parts[0] == "projects" and parts[2] == "memory":
            if PROJECTS.get(parts[1]) is None:
                return self._send(404, {"error": "project not found"})
            return self._send(200, {
                "project": parts[1],
                "memory": PROJECTS.memory_text(parts[1]),
            })
        if parts == ["servers"]:
            return self._send(200, {"servers": [self._serialize_server(s)
                                               for s in REMOTE.list()]})
        if parts == ["connectors"]:
            return self._send(200, {"connectors": CONN.list()})
        if parts == ["connectors", "calendar", "auth-url"]:
            port = int(CFG.get("api", {}).get("port", 24700))
            try:
                url = gcal.auth_url(port, llm.resolve_workdir(CFG))
            except (gcal.CalError, vault.VaultError) as e:
                return self._send(400, {"error": str(e)})
            return self._send(200, {"url": url})
        if parts == ["calendar", "events"]:
            try:
                result = gcal.list_events(
                    time_min=query.get("timeMin", [None])[0],
                    time_max=query.get("timeMax", [None])[0],
                    max_results=query.get("maxResults", ["10"])[0],
                )
            except (gcal.CalError, vault.VaultError) as e:
                return self._send(400, {"error": str(e)})
            return self._send(200, result)
        # ---------------- Customer Support ----------------
        if parts == ["support", "inbox"]:
            state = (query.get("state", ["pending"])[0] or "pending").strip()
            if state not in ("pending", "sent", "escalated", "rejected"):
                return self._send(400, {"error": "bad state filter"})
            return self._send(200, {"drafts": SUPPORT.list_inbox(state=state)})

        if parts == ["support", "chats"]:
            return self._send(200, {"chats": SUPPORT.list_chats()})

        if len(parts) == 3 and parts[0] == "support" and parts[1] == "chats":
            chat = SUPPORT.get_chat(parts[2])
            if chat is None:
                return self._send(404, {"error": "thread not found"})
            return self._send(200, chat)

        if parts == ["support", "escalations"]:
            return self._send(200, {
                "escalations": SUPPORT.list_escalations(state="open")})

        # ---------------- Video (opt-in MoneyPrinterTurbo add-on) ----------------
        if parts == ["video", "jobs"]:
            return self._send(200, {
                "jobs": VIDEO.list_jobs(),
                "turbo": VIDEO.turbo_status(),
            })

        if len(parts) == 3 and parts[0] == "video" and parts[1] == "jobs":
            job = VIDEO.get_job(parts[2])
            if job is None:
                return self._send(404, {"error": "video job not found"})
            return self._send(200, job)

        if len(parts) == 3 and parts[0] == "video" and parts[1] == "file":
            return self._serve_video_file(parts[2])

        if parts == ["jobs"]:
            try:
                limit = int(query.get("limit", ["20"])[0])
            except (ValueError, TypeError):
                limit = 20
            return self._send(200, {"jobs": RUNNER.list_jobs(limit=limit)})
        if len(parts) == 2 and parts[0] == "jobs":
            job = RUNNER.get_job(parts[1])
            if job is None:
                return self._send(404, {"error": "job not found"})
            return self._send(200, job)
        if parts == ["skills"]:
            return self._send(200, {"skills": skills.catalog()})
        if len(parts) == 2 and parts[0] == "skills":
            try:
                body = skills.load_skill(parts[1])
            except skills.SkillError as e:
                return self._send(404, {"error": str(e)})
            return self._send(
                200,
                {
                    "name": parts[1],
                    "body": body,
                    "tokens": skills.estimate_tokens(body),
                },
            )
        # ---- voice v2 (always-listening loop): status lives here; ----
        # settings are saved via POST below (needs a JSON body).
        # voice.json lives in the workdir; the loop and the dashboard share it.
        if parts == ["voice", "status"]:
            return self._send(200, _voice_status())
        if parts == ["builds"]:
            BUILDER.sync_all()
            return self._send(200, {"builds": BUILDER.summary_list()})
        if len(parts) == 2 and parts[0] == "builds":
            build = BUILDER.sync(parts[1])
            if build is None:
                return self._send(404, {"error": "build not found"})
            return self._send(200, build)
        return self._send(404, {"error": "unknown endpoint"})

    def do_POST(self):
        parts = [p for p in urllib.parse.urlsplit(self.path).path.split("/") if p]
        path = "/" + "/".join(parts)

        # Rate-limit the hot endpoints (chat, job creation, webhook).
        # Checked before auth: cheap, and it also throttles blind floods.
        if _rate_limited(self.client_address[0], path):
            return self._send(429, {"error": "rate limit exceeded -- slow down"})

        # WhatsApp relay ingress -- the webhook relay forwards Meta webhooks
        # here. Auth is the shared X-Relay-Secret (config support.relay_secret
        # or RELAY_SECRET env), not the API token. Responds fast; drafting
        # happens in a background thread.
        if parts == ["support", "webhook"]:
            # Config placeholder counts as unset so a real RELAY_SECRET env
            # var still works; fail closed when nothing is configured.
            cfg_secret = (CFG.get("support", {}).get("relay_secret") or ""
                          ).strip()
            if cfg_secret.startswith("CHANGE_ME"):
                cfg_secret = ""
            expected = cfg_secret or os.environ.get("RELAY_SECRET", "")
            presented = self.headers.get("X-Relay-Secret", "")
            if not expected or expected.startswith("CHANGE_ME"):
                return self._send(503, {"error": "support relay not configured"})
            if not hmac.compare_digest(presented, expected):
                return self._send(401, {"error": "bad relay secret"})
            body = self._read_json()
            if body is None:
                return self._send(400, {"error": "invalid JSON body"})
            try:
                messages = whatsapp.parse_webhook(body)
            except Exception:
                messages = []
            for msg in messages:
                t = threading.Thread(
                    target=self._support_incoming,
                    args=(msg.get("wa_id", ""), msg.get("name", ""),
                          msg.get("text", ""), msg.get("media_id", ""),
                          msg.get("timestamp", "")),
                    daemon=True,
                )
                t.start()
            return self._send(200, {"received": len(messages)})

        if not self._authed():
            return self._send(
                401, {"error": "unauthorized: missing or wrong X-Manager-Token"}
            )
        body = self._read_json()
        if body is None:
            return self._send(400, {"error": "invalid JSON body"})

        # Voice v2 settings (dashboard -> voice_loop via workdir/voice.json).
        if parts == ["voice", "settings"]:
            return _voice_settings_save(self, body)

        if parts == ["chat"]:
            message = (body.get("message") or "").strip()
            if not message:
                return self._send(400, {"error": "message is required"})
            if len(message) > CHAT_MAX_CHARS:
                return self._send(
                    400, {"error": "message too long (max %d characters)"
                                   % CHAT_MAX_CHARS})
            # optional conversation history (voice loop sends the last few
            # turns so follow-ups have context). Sanitized: only role/content,
            # capped count and size.
            history = []
            raw_hist = body.get("history")
            if isinstance(raw_hist, list):
                for item in raw_hist[:12]:
                    if not isinstance(item, dict):
                        continue
                    role = item.get("role")
                    content = (item.get("content") or "").strip()
                    if role in ("user", "assistant") and content:
                        history.append({"role": role,
                                        "content": content[:CHAT_MAX_CHARS]})
            try:
                result = self._chat(message, project_slug=body.get("project"),
                                    history=history)
            except llm.LLMError as e:
                return self._send(502, {"error": str(e)})
            if "error" in result:
                return self._send(400, result)
            return self._send(200, result)

        if parts == ["dispatch"]:
            worker = body.get("worker")
            task = (body.get("task") or "").strip()
            if not worker or not task:
                return self._send(400, {"error": "worker and task are required"})
            try:
                job_id = RUNNER.dispatch(worker, task)
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            return self._send(202, {"job_id": job_id})

        if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "approve":
            if not isinstance(body.get("approved"), bool):
                return self._send(400, {"error": "approved must be true or false"})
            try:
                job = RUNNER.approve(parts[1], body["approved"], body.get("note", ""))
            except KeyError:
                return self._send(404, {"error": "job not found"})
            except ValueError as e:
                return self._send(409, {"error": str(e)})
            # Approval-gated actions (push / repo creation / server writes):
            # the approval IS the execution trigger. Jobs without an action
            # (plain worker proposals) just record the decision.
            if body["approved"] and isinstance(job.get("action"), dict):
                job["action_result"] = self._execute_action(job["action"])
                job["updated_at"] = now_iso()
                self._persist_job(job)
            return self._send(200, job)

        if parts == ["schedules"]:
            try:
                sched = SCHED.create(body)
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            return self._send(201, sched)

        if len(parts) == 3 and parts[0] == "schedules" and parts[2] == "toggle":
            if not isinstance(body.get("enabled"), bool):
                return self._send(400, {"error": "enabled must be true or false"})
            sched = SCHED.toggle(parts[1], body["enabled"])
            if sched is None:
                return self._send(404, {"error": "schedule not found"})
            return self._send(200, sched)

        if parts == ["people"]:
            try:
                person = TEAM.add_person(
                    body.get("name"),
                    body.get("role", ""),
                    body.get("whatsapp", ""),
                    body.get("email", ""),
                )
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            return self._send(201, person)

        if parts == ["tasks"]:
            if body.get("project_id"):
                if PROJECTS.get(body["project_id"]) is None:
                    return self._send(400, {"error": "unknown project %r"
                                            % body["project_id"]})
            try:
                task = TEAM.create_task(
                    body.get("title"),
                    detail=body.get("detail", ""),
                    assignee_type=body.get("assignee_type", "human"),
                    assignee=body.get("assignee", ""),
                    due=body.get("due"),
                    notify_on=body.get("notify_on"),
                    kind=body.get("kind", "task"),
                    project_id=body.get("project_id"),
                    client=body.get("client", ""),
                    severity=body.get("severity", ""),
                )
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            return self._send(201, task)

        if len(parts) == 3 and parts[0] == "notifications" and parts[2] == "sent":
            channel = body.get("channel")
            if not isinstance(channel, str) or not channel.strip():
                return self._send(400, {"error": "channel is required"})
            try:
                notif = TEAM.mark_channel_sent(parts[1], channel.strip())
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            if notif is None:
                return self._send(404, {"error": "notification not found"})
            return self._send(200, notif)

        # ---------------- Project Ops ----------------
        if parts == ["projects"]:
            try:
                proj = PROJECTS.create(
                    body.get("name"),
                    aliases=body.get("aliases") or [],
                    type=body.get("type", "other"),
                    repo_url=body.get("repo_url", ""),
                    local_path=body.get("local_path", ""),
                    client=body.get("client", ""),
                    notes=body.get("notes", ""),
                )
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            return self._send(201, proj)

        if len(parts) == 2 and parts[0] == "projects":
            payload = self._project_payload(parts[1])
            if payload is None:
                return self._send(404, {"error": "project not found"})
            return self._send(200, payload)

        if len(parts) == 3 and parts[0] == "projects" and parts[2] == "memory":
            if PROJECTS.get(parts[1]) is None:
                return self._send(404, {"error": "project not found"})
            return self._send(200, {
                "project": parts[1],
                "memory": PROJECTS.memory_text(parts[1]),
            })

        if len(parts) == 3 and parts[0] == "projects" and parts[2] == "dispatch":
            worker = body.get("worker")
            task = (body.get("task") or "").strip()
            if not worker or not task:
                return self._send(400, {"error": "worker and task are required"})
            try:
                job_id = self._project_dispatch(worker, task, parts[1])
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            return self._send(202, {"job_id": job_id, "project": parts[1]})

        if (len(parts) == 4 and parts[0] == "projects"
                and parts[2] == "git" and parts[3] == "commit"):
            proj = PROJECTS.get(parts[1])
            if proj is None:
                return self._send(404, {"error": "project not found"})
            if not proj.get("local_path"):
                return self._send(400, {"error": "project has no local_path"})
            message = (body.get("message") or "").strip()
            if not message:
                return self._send(400, {"error": "message is required"})
            return self._send(200, vcs.git_commit(proj["local_path"], message))

        if (len(parts) == 4 and parts[0] == "projects"
                and parts[2] == "git" and parts[3] == "push"):
            # Approval-gated: creates a held job; approval executes the push.
            proj = PROJECTS.get(parts[1])
            if proj is None:
                return self._send(404, {"error": "project not found"})
            if not proj.get("local_path"):
                return self._send(400, {"error": "project has no local_path"})
            job = self._create_approval_job(
                "release_engineer",
                "Push %s to remote" % proj["name"],
                "push %s (%s) to origin" % (proj["name"], proj["local_path"]),
                {"type": "git_push", "project_slug": parts[1],
                 "branch": body.get("branch")},
                project_slug=parts[1],
            )
            return self._send(202, {"job_id": job["job_id"],
                                    "state": "needs_approval"})

        if parts == ["github", "create-repo"]:
            # Approval-gated: Boss approves, then the repo is created.
            name = (body.get("name") or "").strip()
            if not name:
                return self._send(400, {"error": "name is required"})
            job = self._create_approval_job(
                "release_engineer",
                "Create private GitHub repo '%s'" % name,
                "create private GitHub repo '%s'" % name,
                {"type": "github_create_repo", "name": name,
                 "description": (body.get("description") or "").strip()},
            )
            return self._send(202, {"job_id": job["job_id"],
                                    "state": "needs_approval"})

        if parts == ["servers"]:
            try:
                srv = REMOTE.add(
                    body.get("client"),
                    body.get("host"),
                    body.get("user"),
                    label=body.get("label", ""),
                    port=body.get("port", 22),
                    key_path=body.get("key_path", ""),
                    project_path=body.get("project_path", ""),
                    panel=body.get("panel", "ssh"),
                    notes=body.get("notes", ""),
                )
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            # Test the connection right away so Boss knows the profile works.
            srv["connection"] = REMOTE.test_connection(srv)
            return self._send(201, self._serialize_server(srv))

        if len(parts) == 3 and parts[0] == "servers" and parts[2] == "test":
            profile = REMOTE.get(parts[1])
            if profile is None:
                return self._send(404, {"error": "server not found"})
            return self._send(200, REMOTE.test_connection(profile))

        if len(parts) == 3 and parts[0] == "servers" and parts[2] == "diagnose":
            profile = REMOTE.get(parts[1])
            if profile is None:
                return self._send(404, {"error": "server not found"})
            command = (body.get("command") or "").strip()
            if not command:
                return self._send(400, {"error": "command is required"})
            return self._send(200, REMOTE.run_readonly(profile, command))

        if len(parts) == 3 and parts[0] == "servers" and parts[2] == "propose":
            # Approval-gated write: proposes the exact command; approval runs it.
            profile = REMOTE.get(parts[1])
            if profile is None:
                return self._send(404, {"error": "server not found"})
            command = (body.get("command") or "").strip()
            if not command:
                return self._send(400, {"error": "command is required"})
            try:
                safe = REMOTE.propose_write(profile, command)
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            job = self._create_approval_job(
                "sysadmin",
                "Run on %s: %s" % (profile["label"], safe[:120]),
                "run on %s (%s): %s" % (profile["label"], profile["host"],
                                        safe[:200]),
                {"type": "server_write", "server_id": parts[1],
                 "command": safe},
            )
            return self._send(202, {"job_id": job["job_id"],
                                    "state": "needs_approval"})

        if len(parts) == 3 and parts[0] == "servers" and parts[2] == "credentials":
            # Store a login in the Windows vault. Returns {"stored": true} --
            # the secret is never echoed back.
            profile = REMOTE.get(parts[1])
            if profile is None:
                return self._send(404, {"error": "server not found"})
            username = (body.get("username") or "").strip()
            secret = body.get("secret") or ""
            if not username or not secret:
                return self._send(400, {"error": "username and secret are required"})
            target = "agentworkstation:server:" + profile["id"]
            try:
                vault.vault_set(target, username, secret)
            except vault.VaultError as e:
                return self._send(500, {"error": str(e)})
            REMOTE.set_auth_vault(profile["id"], target)
            return self._send(200, {"stored": True})

        if parts == ["media", "play"]:
            query = (body.get("query") or "").strip()
            result = media.play_music(query, CFG.get("music_dirs") or None)
            return self._send(200, result)

        # ---------------- Software Builder ----------------
        if parts == ["builds"]:
            project_id = (body.get("project_id") or "").strip()
            new_project = (body.get("new_project") or "").strip()
            if not project_id and new_project:
                try:
                    proj = PROJECTS.create(
                        new_project,
                        type=(body.get("project_type") or "custom").strip()
                        or "custom",
                    )
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
                project_id = proj["slug"]
            if not project_id:
                return self._send(
                    400, {"error": "project_id or new_project is required"})
            try:
                build_id = BUILDER.start_build(
                    project_id, body.get("name"), body.get("spec"))
            except (ValueError, KeyError) as e:
                return self._send(400, {"error": str(e)})
            return self._send(201, BUILDER.get(build_id))

        if len(parts) == 3 and parts[0] == "builds" and parts[2] == "run-stage":
            try:
                job_id = BUILDER.run_stage(parts[1])
            except KeyError:
                return self._send(404, {"error": "build not found"})
            except (ValueError, RuntimeError) as e:
                return self._send(409, {"error": str(e)})
            return self._send(202, {"job_id": job_id})

        if len(parts) == 3 and parts[0] == "builds" and parts[2] == "advance":
            if not isinstance(body.get("approved"), bool):
                return self._send(400, {"error": "approved must be true or false"})
            try:
                build = BUILDER.advance(parts[1], body["approved"],
                                        body.get("note", ""))
            except KeyError:
                return self._send(404, {"error": "build not found"})
            except ValueError as e:
                return self._send(409, {"error": str(e)})
            return self._send(200, build)

        if (len(parts) == 3 and parts[0] == "builds"
                and parts[2] == "prepare-publish"):
            build = BUILDER.get(parts[1])
            if build is None:
                return self._send(404, {"error": "build not found"})
            try:
                result = publish.prepare_publish(
                    build, body.get("target"), llm.resolve_workdir(CFG))
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            return self._send(200, result)

        if len(parts) == 3 and parts[0] == "builds" and parts[2] == "escalate":
            try:
                build = BUILDER.escalate(parts[1], body.get("reason", ""),
                                         by="Boss")
            except KeyError:
                return self._send(404, {"error": "build not found"})
            return self._send(200, build)

        if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "escalate":
            job = RUNNER.get_job(parts[1])
            if job is None:
                return self._send(404, {"error": "job not found"})
            if job.get("state") == "needs_alex":
                return self._send(200, job)
            reason = ((body.get("reason") or "").strip()
                      or "escalated for supervisor review")
            job["state"] = "needs_alex"
            job["escalation"] = {"reason": reason, "at": now_iso(),
                                 "by": "Boss"}
            job["updated_at"] = now_iso()
            self._persist_job(job)
            return self._send(200, job)

        # ---------------- Connectors ----------------
        if parts == ["connectors", "github"]:
            pat = (body.get("pat") or "").strip()
            if not pat:
                return self._send(400, {"error": "pat is required"})
            check = vcs.whoami(pat)
            if not check.get("ok"):
                return self._send(400, {"error": check.get("error")})
            try:
                vault.vault_set("agentworkstation:github:pat",
                                check.get("username") or "github", pat)
            except vault.VaultError as e:
                return self._send(500, {"error": str(e)})
            return self._send(200, {"stored": True,
                                    "username": check.get("username")})

        if parts == ["connectors", "github", "test"]:
            return self._send(200, CONN.test("github"))

        if parts == ["connectors", "email"]:
            try:
                result = mail.validate_and_store(body.get("username"),
                                                 body.get("app_password"))
            except mail.MailError as e:
                return self._send(400, {"error": str(e)})
            except vault.VaultError as e:
                return self._send(500, {"error": str(e)})
            return self._send(200, result)

        if parts == ["connectors", "email", "test"]:
            return self._send(200, CONN.test("email"))

        if parts == ["mail", "send"]:
            # Approval-gated like every other send.
            to = (body.get("to") or "").strip()
            subject = (body.get("subject") or "").strip()
            btext = (body.get("body") or "").strip()
            if not to or not subject:
                return self._send(400, {"error": "to and subject are required"})
            job = self._create_approval_job(
                "sysadmin",
                "Send email to %s: %s" % (to, subject[:80]),
                "send email to %s with subject %r" % (to, subject[:80]),
                {"type": "mail_send", "to": to, "subject": subject,
                 "body": btext},
            )
            return self._send(202, {"job_id": job["job_id"],
                                    "state": "needs_approval"})

        if parts == ["connectors", "calendar", "app"]:
            try:
                result = gcal.save_app_creds(body.get("client_id"),
                                             body.get("client_secret"))
            except gcal.CalError as e:
                return self._send(400, {"error": str(e)})
            except vault.VaultError as e:
                return self._send(500, {"error": str(e)})
            return self._send(200, result)

        if parts == ["connectors", "calendar", "disconnect"]:
            try:
                result = gcal.disconnect()
            except (gcal.CalError, vault.VaultError) as e:
                return self._send(400, {"error": str(e)})
            return self._send(200, result)

        if parts == ["connectors", "pexels"]:
            # Free signup: https://www.pexels.com/api/
            # Stored in the DPAPI vault, never returned by the API.
            api_key = (body.get("api_key") or "").strip()
            if not api_key:
                return self._send(400, {"error": "api_key is required"})
            import urllib.request as _ureq
            req = _ureq.Request(
                "https://api.pexels.com/v1/search?query=test&per_page=1",
                headers={"Authorization": api_key},
            )
            try:
                with _ureq.urlopen(req, timeout=15) as resp:
                    if resp.status != 200:
                        return self._send(
                            400, {"error": "Pexels rejected the key "
                                           "(HTTP %d)" % resp.status})
            except Exception as e:  # noqa: BLE001
                return self._send(400, {"error":
                                        "Pexels check failed: %s" % str(e)[:160]})
            try:
                vault.vault_set("agentworkstation:pexels:key", "pexels",
                                api_key)
            except vault.VaultError as e:
                return self._send(500, {"error": str(e)})
            return self._send(200, {"stored": True})

        if parts == ["connectors", "pexels", "test"]:
            return self._send(200, CONN.test("pexels"))

        if parts == ["calendar", "events"]:
            summary = (body.get("summary") or "").strip()
            if not summary:
                return self._send(400, {"error": "summary is required"})
            # Approval-gated like every other write.
            job = self._create_approval_job(
                "sysadmin",
                "Create calendar event: %s" % summary[:80],
                "create calendar event %r (%s -> %s)"
                % (summary[:80], body.get("start"), body.get("end")),
                {"type": "calendar_create", "summary": summary,
                 "start": body.get("start"), "end": body.get("end"),
                 "description": (body.get("description") or "").strip()},
            )
            return self._send(202, {"job_id": job["job_id"],
                                    "state": "needs_approval"})

        # ---------------- Customer Support ----------------
        if (len(parts) == 4 and parts[0] == "support"
                and parts[1] == "inbox" and parts[3] == "approve"):
            draft = SUPPORT.get_draft(parts[2])
            if draft is None:
                return self._send(404, {"error": "draft not found"})
            text = (body.get("edited_text") or draft.get("draft_text") or ""
                    ).strip()
            if not text:
                return self._send(400, {"error": "nothing to send"})
            # Claim the draft BEFORE the WhatsApp send so a double-click or
            # two concurrent approvals cannot send it twice.
            try:
                SUPPORT.mark_sending(parts[2])
            except support.SupportError as e:
                return self._send(409, {"error": str(e)})
            try:
                sent = self._wa_send(draft["wa_id"], text)
            except whatsapp.WAError as e:
                SUPPORT.mark_send_failed(parts[2])
                return self._send(400, {"error": str(e)})
            SUPPORT.mark_sent(parts[2], text)
            SUPPORT.record_message(draft["wa_id"], draft.get("name", ""),
                                   "agent", text)
            return self._send(200, {"sent": True,
                                    "provider_id": sent.get("provider_id", "")})

        if (len(parts) == 4 and parts[0] == "support"
                and parts[1] == "inbox" and parts[3] == "escalate"):
            draft = SUPPORT.get_draft(parts[2])
            if draft is None:
                return self._send(404, {"error": "draft not found"})
            reason = (body.get("reason") or "").strip()
            SUPPORT.mark_escalated(parts[2], reason)
            SUPPORT.add_escalation(draft["wa_id"], draft.get("name", ""),
                                   draft.get("customer_text", ""),
                                   reason or "escalated by Boss",
                                   draft.get("media_path", ""))
            return self._send(200, {"escalated": True})

        if (len(parts) == 4 and parts[0] == "support"
                and parts[1] == "threads" and parts[3] == "auto-faq"):
            if not isinstance(body.get("enabled"), bool):
                return self._send(400, {"error": "enabled must be true or false"})
            try:
                enabled = SUPPORT.set_auto_faq(parts[2], body["enabled"])
            except support.SupportError as e:
                return self._send(404, {"error": str(e)})
            return self._send(200, {"wa_id": parts[2], "auto_faq": enabled})

        # ---------------- Video (opt-in MoneyPrinterTurbo add-on) ----------------
        if parts == ["video", "jobs"]:
            source = (body.get("source") or "dashboard").strip().lower()
            try:
                job = VIDEO.create_job(
                    topic=body.get("topic"),
                    project_slug=body.get("project_slug", ""),
                    aspect=(body.get("aspect") or "9:16").strip(),
                    voice=(body.get("voice") or "").strip(),
                    footage_source=(body.get("footage_source") or "pexels"
                                    ).strip().lower(),
                    source=source if source in ("chat", "dashboard")
                    else "dashboard",
                )
            except video.VideoError as e:
                return self._send(400, {"error": str(e)})
            # Chat-created jobs wait for Boss's dashboard confirm (rendering
            # burns his PC's CPU -- never fired silently). Dashboard jobs
            # start immediately.
            if job["source"] == "dashboard":
                try:
                    VIDEO.plan_video(job["id"])
                    job = VIDEO.start_job(job["id"])
                except video.VideoError as e:
                    job = VIDEO.get_job(job["id"])
                    job["error"] = str(e)
                return self._send(202, job)
            return self._send(202, job)

        if (len(parts) == 4 and parts[0] == "video"
                and parts[1] == "jobs" and parts[3] == "start"):
            job = VIDEO.get_job(parts[2])
            if job is None:
                return self._send(404, {"error": "video job not found"})
            if not job.get("script"):
                try:
                    VIDEO.plan_video(job["id"])
                except video.VideoError as e:
                    return self._send(502, {"error": str(e)})
            try:
                job = VIDEO.start_job(job["id"])
            except video.VideoError as e:
                return self._send(400, {"error": str(e)})
            return self._send(202, job)

        return self._send(404, {"error": "unknown endpoint"})

    def do_DELETE(self):
        if not self._authed():
            return self._send(
                401, {"error": "unauthorized: missing or wrong X-Manager-Token"}
            )
        parts = [p for p in urllib.parse.urlsplit(self.path).path.split("/") if p]
        if len(parts) == 2 and parts[0] == "schedules":
            if SCHED.delete(parts[1]):
                return self._send(200, {"deleted": parts[1]})
            return self._send(404, {"error": "schedule not found"})
        if len(parts) == 2 and parts[0] == "servers":
            if REMOTE.remove(parts[1]):
                return self._send(200, {"deleted": parts[1]})
            return self._send(404, {"error": "server not found"})
        return self._send(404, {"error": "unknown endpoint"})

    def do_PATCH(self):
        if not self._authed():
            return self._send(
                401, {"error": "unauthorized: missing or wrong X-Manager-Token"}
            )
        parts = [p for p in urllib.parse.urlsplit(self.path).path.split("/") if p]
        body = self._read_json()
        if body is None:
            return self._send(400, {"error": "invalid JSON body"})
        if len(parts) == 2 and parts[0] == "tasks":
            task = None
            try:
                if "status" in body:
                    task = TEAM.update_task_status(parts[1], body["status"])
                elif "note" in body:
                    task = TEAM.add_task_note(parts[1], body["note"])
                elif "due" in body:
                    task = TEAM.set_task_due(parts[1], body["due"])
                else:
                    return self._send(
                        400, {"error": "nothing to update: send status, note, or due"}
                    )
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            if task is None:
                return self._send(404, {"error": "task not found"})
            return self._send(200, task)
        if len(parts) == 2 and parts[0] == "projects":
            updates = {}
            if body.get("active") is True:
                try:
                    PROJECTS.set_active(parts[1])
                except ValueError as e:
                    return self._send(404, {"error": str(e)})
            for field in ("notes", "aliases", "local_path", "repo_url",
                          "client", "type", "name"):
                if field in body:
                    updates[field] = body[field]
            if updates:
                try:
                    updated = PROJECTS.update(parts[1], **updates)
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
                if updated is None:
                    return self._send(404, {"error": "project not found"})
            payload = self._project_payload(parts[1])
            if payload is None:
                return self._send(404, {"error": "project not found"})
            return self._send(200, payload)
        if len(parts) == 2 and parts[0] == "connectors":
            if not isinstance(body.get("enabled"), bool):
                return self._send(400, {"error": "enabled must be true or false"})
            try:
                enabled = CONN.set_enabled(parts[1], body["enabled"])
            except ValueError as e:
                return self._send(404, {"error": str(e)})
            return self._send(200, {"id": parts[1], "enabled": enabled})
        return self._send(404, {"error": "unknown endpoint"})

    def _serve_dashboard(self):
        """Serve the single-file dashboard with the auth token injected."""
        html_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "dashboard.html"
        )
        try:
            with open(html_path, "r", encoding="utf-8") as f:
                html = f.read()
        except FileNotFoundError:
            body = (
                "<!doctype html><html><head><title>Manager</title></head>"
                "<body style='background:#05070d;color:#e2e8f0;font-family:sans-serif;"
                "display:flex;align-items:center;justify-content:center;height:100vh;"
                "margin:0'><p>Dashboard file is missing. Re-run the installer to "
                "restore it.</p></body></html>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        html = html.replace("__MANAGER_TOKEN__", CFG.get("auth_token", "") if CFG else "")
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _serve_support_media(self, filename):
        """Serve a customer screenshot. No API token header is possible from
        <img> tags -- localhost-only posture, same as the dashboard itself.
        Filenames are basenamed; content-type sniffed from magic bytes."""
        safe = os.path.basename(filename or "")
        if not safe:
            return self._send(404, {"error": "not found"})
        path = os.path.join(llm.resolve_workdir(CFG), "support-media", safe)
        try:
            with open(path, "rb") as f:
                head = f.read(12)
                f.seek(0)
                data = f.read(11 * 1024 * 1024)
        except (FileNotFoundError, OSError):
            return self._send(404, {"error": "not found"})
        if head[:3] == b"\xff\xd8\xff":
            ctype = "image/jpeg"
        elif head[:8] == b"\x89PNG\r\n\x1a\n":
            ctype = "image/png"
        elif head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            ctype = "image/webp"
        elif head[:4] == b"GIF8":
            ctype = "image/gif"
        else:
            ctype = "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _serve_video_file(self, job_id):
        """Stream a finished video MP4. Authenticated (unlike support media:
        the dashboard fetches with the token header into a blob URL). The
        path is validated to stay inside the workdir."""
        path = VIDEO.resolve_file(job_id)
        if path is None:
            return self._send(404, {"error": "video not found or not ready"})
        try:
            size = os.path.getsize(path)
        except OSError:
            return self._send(404, {"error": "video not found"})
        filename = os.path.basename(path)
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(size))
        self.send_header(
            "Content-Disposition",
            'attachment; filename="%s"' % filename.replace('"', ""),
        )
        self.end_headers()
        with open(path, "rb") as f:
            while True:
                chunk = f.read(1024 * 256)
                if not chunk:
                    break
                self.wfile.write(chunk)

    def _wa_phone_number_id(self):
        pid = ((CFG.get("connectors") or {}).get("whatsapp") or {}
               ).get("phone_number_id", "")
        return (pid or "").strip()

    def _wa_send(self, wa_id, text):
        """Send a WhatsApp text via the approved draft. Raises WAError."""
        pid = self._wa_phone_number_id()
        if not pid:
            raise whatsapp.WAError(
                "WhatsApp phone_number_id is not configured -- set "
                "connectors.whatsapp.phone_number_id in config.json")
        return whatsapp.send_message(pid, wa_id, text)

    def _support_incoming(self, wa_id, name, text, media_id, timestamp):
        """Background draft pipeline for one incoming customer message.

        Never raises -- any failure becomes an escalation so no customer
        message is ever lost silently.
        """
        media_path = ""
        try:
            # 1. persist the message; download a screenshot if attached
            if media_id:
                try:
                    token = whatsapp.api_token()
                    url = whatsapp.media_url(media_id)
                    media_path = support.fetch_media(
                        url, token,
                        os.path.join(llm.resolve_workdir(CFG),
                                     "support-media"),
                        filename="wa-%s.jpg" % media_id[:16])
                except (whatsapp.WAError, support.SupportError):
                    media_path = ""
            chat = SUPPORT.record_message(wa_id, name, "customer", text,
                                          media_path)
            # 2. hard escalation markers -> no draft, straight to Boss
            if support.classify(text) == "escalate":
                SUPPORT.add_escalation(
                    wa_id, name, text,
                    "customer language flagged for human review", media_path)
                return
            # 3. project context + the update-issue playbook
            slug = chat.get("product_slug") or PROJECTS.active_slug()
            proj_ctx = ""
            if slug and PROJECTS.get(slug):
                proj_ctx = PROJECTS.context_block(slug)
            playbook = ""
            if re.search(r"updat|upgrad|new version", text or "",
                         re.IGNORECASE):
                ver = re.search(r"v?\d+(?:\.\d+){0,3}", text or "")
                diag = support.diagnose_update_issue(
                    PROJECTS, slug, ver.group(0) if ver else "")
                if diag.get("escalate"):
                    SUPPORT.add_escalation(
                        wa_id, name, text,
                        "update-issue triage: " + diag.get("reason", ""),
                        media_path)
                    return
                playbook = (
                    "Update-issue diagnosis from the registry: latest=%s, "
                    "customer=%s, path=%s. Steps: %s"
                    % (diag.get("latest_version"),
                       diag.get("customer_version"), diag.get("path"),
                       " | ".join(diag.get("steps", []))))
            prompt = support.build_support_prompt(
                text, chat.get("history", [])[:-1],
                (proj_ctx + "\n" + playbook).strip() if playbook else proj_ctx,
                bool(media_path))
            persona = workers.WORKERS["support_agent"]
            raw = llm.chat([{"role": "user", "content": prompt}],
                           system_prompt=persona["system_prompt"])
            # 4. the agent's own escalation judgment
            holding, esc_reason = support.extract_escalate(raw or "")
            if esc_reason:
                SUPPORT.add_escalation(wa_id, name, text,
                                       "agent judgment: " + esc_reason,
                                       media_path)
                return
            clean, is_faq = support.extract_faq_safe(holding)
            if not clean:
                clean = (raw or "").strip()
            # 5. earned auto-reply ONLY: per-thread opt-in AND confident FAQ
            if is_faq and chat.get("auto_faq"):
                try:
                    self._wa_send(wa_id, clean)
                    SUPPORT.record_message(wa_id, name, "agent", clean)
                    return
                except whatsapp.WAError:
                    pass  # fall through to a draft
            SUPPORT.queue_draft(wa_id, name, text, timestamp, media_path,
                                clean, "faq_safe" if is_faq else "draft")
        except Exception as e:  # noqa: BLE001 -- nothing lost silently
            try:
                SUPPORT.add_escalation(
                    wa_id, name, text or "",
                    "draft pipeline failed: %s" % str(e)[:200], media_path)
            except Exception:
                pass

    # ---------------- endpoint logic ----------------
    def _persist_job(self, job):
        """Write a job dict straight to the jobs dir (same shape as dispatch)."""
        workdir = llm.resolve_workdir(CFG)
        path = os.path.join(workdir, "jobs",
                            os.path.basename(job["job_id"]) + ".json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(job, f, indent=2)

    def _project_dispatch(self, worker, task, slug):
        """Dispatch with project context injected. Records project_id.

        The [project:slug] marker in the task text is the durable record
        (workers.py is frozen, so metadata travels in the task). A
        best-effort first-class project_id field is patched into the saved
        job JSON right after dispatch -- dispatch() saves synchronously
        before the pool thread picks the job up, so the patch wins the race
        in practice and the marker covers the pathological case.
        """
        proj = PROJECTS.get(slug)
        if proj is None:
            raise ValueError("unknown project %r" % slug)
        ctx = PROJECTS.context_block(slug)
        full_task = "[project:%s]\n%s\n%s" % (slug, ctx, task.strip())
        job_id = RUNNER.dispatch(worker, full_task)
        try:
            workdir = llm.resolve_workdir(CFG)
            path = os.path.join(workdir, "jobs", job_id + ".json")
            with open(path, "r", encoding="utf-8") as f:
                job = json.load(f)
            job["project_id"] = slug
            with open(path, "w", encoding="utf-8") as f:
                json.dump(job, f, indent=2)
        except (OSError, json.JSONDecodeError):
            pass  # the [project:slug] marker remains the durable record
        PROJECTS.touch(slug, job_id)
        return job_id

    def _create_approval_job(self, worker, title, reason, action,
                             project_slug=None):
        """Create a job already waiting for approval (never touches the pool).

        Used for push / repo-creation / server-write proposals: Boss decides
        in the Approvals view, and on approval _execute_action() runs it.
        """
        job_id = uuid.uuid4().hex[:8]
        job = {
            "job_id": job_id,
            "worker": worker,
            "task": title,
            "state": "needs_approval",
            "created_at": now_iso(),
            "updated_at": now_iso(),
            "result": "",
            "error": "",
            "approval": {"reason": reason, "approved": None, "note": ""},
            "action": action,
        }
        if project_slug:
            job["project_id"] = project_slug
        self._persist_job(job)
        if project_slug:
            PROJECTS.touch(project_slug, job_id)
        return job

    def _execute_action(self, action, approver="Boss"):
        """Run an approved action. Never raises -- returns a result dict."""
        try:
            atype = action.get("type")
            if atype == "git_push":
                proj = PROJECTS.get(action.get("project_slug", ""))
                if proj is None or not proj.get("local_path"):
                    return {"ok": False,
                            "error": "project has no local_path configured"}
                return vcs.git_push(proj["local_path"],
                                    branch=action.get("branch") or None)
            if atype == "github_create_repo":
                return vcs.create_private_repo(action.get("name", ""),
                                               action.get("description", ""))
            if atype == "server_write":
                profile = REMOTE.get(action.get("server_id", ""))
                if profile is None:
                    return {"ok": False, "error": "server profile not found"}
                return REMOTE.run_approved(profile, action.get("command", ""),
                                           approved_by=approver)
            if atype == "mail_send":
                return mail.send_mail(action.get("to", ""),
                                      action.get("subject", ""),
                                      action.get("body", ""))
            if atype == "calendar_create":
                return gcal.create_event(action.get("summary", ""),
                                         action.get("start"),
                                         action.get("end"),
                                         action.get("description", ""))
            return {"ok": False, "error": "unknown action type %r" % atype}
        except Exception as e:  # noqa: BLE001 -- approval must never blow up
            return {"ok": False, "error": str(e)[:300]}

    def _serialize_server(self, s):
        """Server profile for API responses. NEVER includes secrets --
        only whether vault credentials are stored."""
        s = dict(s)
        try:
            s["credentials_set"] = REMOTE.credentials_set(s)
        except Exception:
            s["credentials_set"] = False
        return s

    def _project_payload(self, slug):
        proj = PROJECTS.get(slug)
        if proj is None:
            return None
        st = PROJECTS.get_state(slug)
        return {
            "project": proj,
            "active": PROJECTS.active_slug() == slug,
            "state": st,
            "memory_excerpt": PROJECTS.memory_text(slug, last_n=25),
        }

    def _status(self):
        # Opportunistic memory loop: summarize finished project jobs so the
        # Manager "remembers what was done". Idempotent; polled regularly.
        try:
            PROJECTS.record_pending_job_summaries(RUNNER.list_jobs)
        except Exception:
            pass
        return {
            "manager": CFG["manager_name"],
            "user": CFG["user_name"],
            "state": "online",
            "uptime_seconds": int(time.time() - START_TIME),
            "active_project": PROJECTS.active_slug(),
            "project_count": len(PROJECTS.list()),
            "workers": [
                {"id": wid, "name": w["name"], "role": w["role"]}
                for wid, w in workers.WORKERS.items()
            ],
            "queue_depth": RUNNER.queue_depth(),
            "needs_alex": len(_needs_alex_items()),
            "builds": (
                {
                    "total": len(BUILDER.summary_list()),
                    "active": sum(1 for b in BUILDER.summary_list()
                                  if b["state"] == "active"),
                }
                if BUILDER is not None else None
            ),
        }

    def _updates(self):
        return compute_updates()

    def _supervision(self):
        # Opportunistic: escalate double-failures and sync running builds.
        _auto_escalate_failures(self._persist_job)
        try:
            BUILDER.sync_all()
        except Exception:
            pass
        counts = RUNNER.counts_by_state()
        failed = [j for j in RUNNER.list_jobs(limit=50) if j["state"] == "failed"]
        workdir = llm.resolve_workdir(CFG)
        return {
            "manager": CFG["manager_name"],
            "user": CFG["user_name"],
            "uptime_seconds": int(time.time() - START_TIME),
            "jobs_by_state": counts,
            "pending_approvals": RUNNER.pending_approvals(),
            "recent_errors": [
                {
                    "job_id": j["job_id"],
                    "worker": j["worker"],
                    "error": (j.get("error") or "")[:200],
                    "at": j.get("updated_at"),
                }
                for j in failed[:5]
            ],
            "scheduler": _scheduler_health(),
            "team": TEAM.summary() if TEAM is not None else None,
            "pending_notifications": (
                TEAM.pending_notification_count() if TEAM is not None else 0
            ),
            "support": SUPPORT.summary() if SUPPORT is not None else None,
            "needs_alex": _needs_alex_items(),
            "builds": (
                {
                    "total": len(BUILDER.summary_list()),
                    "active": sum(1 for b in BUILDER.summary_list()
                                  if b["state"] == "active"),
                    "needs_alex": sum(1 for b in BUILDER.summary_list()
                                      if b["state"] == "needs_alex"),
                }
                if BUILDER is not None else None
            ),
            "projects": (
                {
                    "active": PROJECTS.active_slug(),
                    "total": len(PROJECTS.list()),
                }
                if PROJECTS is not None else None
            ),
            "servers": (
                {
                    "total": len(REMOTE.list()),
                    "clients": sorted({s["client"] for s in REMOTE.list()}),
                }
                if REMOTE is not None else None
            ),
            "config_sanity": {
                "auth_token_set": bool(CFG.get("auth_token"))
                and CFG["auth_token"] != PLACEHOLDER_TOKEN,
                "llm_endpoint": CFG.get("llm", {}).get("base_url"),
                "llm_model": CFG.get("llm", {}).get("model"),
                "workdir": workdir,
                "workdir_writable": os.access(workdir, os.W_OK),
                "jobs_dir_ok": os.path.isdir(os.path.join(workdir, "jobs")),
                "whatsapp_configured": bool(
                    ((CFG.get("connectors") or {}).get("whatsapp") or {}
                     ).get("phone_number_id", "").strip()),
            },
        }

    def _chat(self, message, project_slug=None, history=None):
        # history: list of {role, content} from recent turns (voice loop).
        # Threaded into the LLM call so follow-ups have context.
        history = history or []
        # Project context: explicit slug wins; else resolve from the message
        # (name/alias mention), else the active project. A project-scoped
        # action with no project gets a brief question -- never a guess.
        proj = None
        project_note = ""
        if project_slug:
            proj = PROJECTS.get(project_slug)
            if proj is None:
                return {"error": "unknown project %r" % project_slug}
        else:
            slug = projects.resolve_project(message, PROJECTS.list(),
                                            PROJECTS.active_slug())
            if slug:
                proj = PROJECTS.get(slug)
                project_slug = slug
                if slug != PROJECTS.active_slug():
                    project_note = "Working on %s. " % proj["name"]

        lowered = message.lower()

        # Music: "play <something>" -- fun, instant, no LLM needed.
        m = re.match(r"^\s*play\s+(.+?)\s*$", message, re.IGNORECASE)
        if m:
            result = media.play_music(m.group(1), CFG.get("music_dirs") or None)
            reply = result.get("message") or ("Music hiccup: %s"
                                              % result.get("error", "?"))
            return {"reply": reply, "project": project_slug,
                    "music": {"ok": result.get("ok"), "how": result.get("how")}}

        routed = None
        for keywords, worker_id in TECH_ROUTES:
            if any(k in lowered for k in keywords):
                routed = worker_id
                break
        needs_project = routed is not None or any(
            k in lowered for k in ("commit", "push", "release", "deploy",
                                   "server", "site", "client", "version",
                                   "branch", "repo")
        )
        if needs_project and proj is None:
            return {
                "reply": ("Which project, Boss? I can see %s -- say the name "
                          "and I'll get right on it."
                          % (", ".join(p["name"] for p in PROJECTS.list())
                             or "no projects yet (add one in the Projects view)")),
                "project": None,
                "ask_project": True,
            }

        if routed:
            w = workers.WORKERS[routed]
            if proj is not None:
                job_id = self._project_dispatch(routed, message, project_slug)
            else:
                job_id = RUNNER.dispatch(routed, message)
            try:
                reply = llm.chat(
                    [
                        {
                            "role": "user",
                            "content": (
                                "Tell Boss, warmly and in at most 2 short sentences, "
                                "that you have dispatched the %s to investigate this: "
                                "\"%s\". Mention job id %s and that the findings will "
                                "be in his next briefing."
                                % (w["name"], message, job_id)
                            ),
                        }
                    ],
                    system_prompt=MANAGER_PERSONA,
                )
            except llm.LLMError:
                reply = (
                    "On it, Boss -- I've sent the %s to look into this "
                    "(job %s). Findings will be in your next briefing."
                    % (w["name"], job_id)
                )
            return {
                "reply": project_note + reply,
                "project": project_slug,
                "dispatched": {"worker": routed, "job_id": job_id},
            }
        reply = llm.chat(
            list(history) + [{"role": "user", "content": message}],
            system_prompt=MANAGER_PERSONA
        )
        return {"reply": project_note + reply, "project": project_slug}


def _scheduler_health():
    """Scheduler snapshot for the supervision view."""
    if SCHED is None:
        return {"running": False}
    scheds = SCHED.list()
    return {
        "running": SCHED.running(),
        "last_tick": SCHED.last_tick,
        "total": len(scheds),
        "enabled": sum(1 for s in scheds if s.get("enabled")),
        "failing": [
            {"id": s["id"], "name": s["name"], "last_error": s.get("last_error", "")}
            for s in scheds
            if s.get("last_error")
        ][:5],
    }


def _norm_task_key(task):
    """Normalize a task for consecutive-failure grouping."""
    t = re.sub(r"\[project:[a-z0-9-]+\]", "", task or "")
    t = re.sub(r"\[(schedule|task):[^\]]+\]", "", t)
    return " ".join(t.lower().split())[:300]


def _auto_escalate_failures(persist_fn):
    """Mark jobs that failed twice in a row on the same task as needs_alex.

    Opportunistic (called from the supervision poll). Idempotent: jobs
    already escalated are skipped. The Manager marks and STOPS -- it never
    retries silently or fakes progress; the supervisor picks these up in chat.
    """
    try:
        jobs = RUNNER.list_jobs(limit=200)
    except Exception:
        return
    groups = {}
    for j in jobs:
        if j.get("state") not in ("failed", "needs_alex"):
            continue
        key = (j.get("worker"), _norm_task_key(j.get("task", "")))
        groups.setdefault(key, []).append(j)
    for key, js in groups.items():
        js.sort(key=lambda j: j.get("created_at", ""))
        newest = js[-1]
        if newest.get("state") != "failed" or newest.get("escalation"):
            continue
        older_failed = [j for j in js[:-1]
                        if j.get("state") in ("failed", "needs_alex")]
        if older_failed:
            newest["state"] = "needs_alex"
            newest["escalation"] = {
                "reason": "failed twice in a row on the same task",
                "at": now_iso(),
                "by": "auto",
            }
            newest["updated_at"] = now_iso()
            try:
                persist_fn(newest)
            except Exception:
                pass


def _needs_alex_items():
    """Jobs + builds waiting for the supervisor, for /updates, /supervision."""
    items = []
    try:
        for j in RUNNER.list_jobs(limit=200):
            if j.get("state") == "needs_alex":
                esc = j.get("escalation") or {}
                items.append({
                    "kind": "job",
                    "id": j["job_id"],
                    "worker": j.get("worker"),
                    "reason": esc.get("reason", ""),
                    "at": esc.get("at"),
                })
    except Exception:
        pass
    try:
        for b in BUILDER.summary_list():
            if b["state"] == "needs_alex":
                full = BUILDER.get(b["id"]) or {}
                esc = full.get("escalation") or {}
                items.append({
                    "kind": "build",
                    "id": b["id"],
                    "name": b.get("name"),
                    "reason": esc.get("reason", ""),
                    "at": esc.get("at"),
                })
    except Exception:
        pass
    return items


def compute_updates():
    """Briefing digest (pending approvals, recent jobs, servers, team, schedules).

    Module-level so the scheduler thread can snapshot briefings without a
    request handler instance. Uses only the CFG/RUNNER/TEAM/SCHED globals.
    """
    b = CFG.get("briefing", {})
    recent = []
    for j in RUNNER.list_jobs(limit=int(b.get("recent_jobs", 5))):
        summary = (j.get("result") or j.get("error") or "")[:160].replace("\n", " ")
        recent.append(
            {
                "job_id": j["job_id"],
                "worker": j["worker"],
                "state": j["state"],
                "summary": summary,
            }
        )
    servers = [
        {
            "name": s.get("name"),
            "target": s.get("url") or s.get("host"),
            "status": "not_configured",
        }
        for s in CFG.get("servers_to_watch", [])
    ]
    digest = {
        "greeting": b.get("greeting", "Good morning, Boss."),
        "generated_at": now_iso(),
        "recent_jobs": recent,
        "servers": servers,
    }
    if b.get("include_pending_approvals", True):
        digest["pending_approvals"] = RUNNER.pending_approvals()
    digest["needs_alex"] = _needs_alex_items()
    if SUPPORT is not None:
        digest["support"] = SUPPORT.summary()
    if TEAM is not None:
        digest["team"] = TEAM.summary()
        digest["pending_notifications"] = digest["team"]["pending_notifications"]
    if SCHED is not None:
        scheds = SCHED.list()
        digest["schedules"] = {
            "total": len(scheds),
            "enabled": sum(1 for s in scheds if s.get("enabled")),
        }
    if PROJECTS is not None:
        projs = PROJECTS.list()
        digest["active_project"] = PROJECTS.active_slug()
        digest["projects"] = [
            {
                "slug": p["slug"],
                "name": p["name"],
                "type": p["type"],
                "last_activity": (PROJECTS.get_state(p["slug"]).get("last_activity")),
            }
            for p in projs
        ]
        # open client issues across projects (for the briefing)
        open_issues = [
            {"id": t["id"], "title": t["title"],
             "project": t.get("project_id"), "severity": t.get("severity", ""),
             "assignee": TEAM.assignee_label(t)}
            for t in TEAM.list_tasks()
            if t.get("kind") == "issue" and t.get("status") in ("open", "doing", "blocked")
        ] if TEAM is not None else []
        if open_issues:
            digest["open_issues"] = open_issues[:10]
    # Upcoming calendar events power the briefing ("3 meetings today").
    try:
        now_utc = datetime.now(timezone.utc).isoformat()
        cal = gcal.list_events(time_min=now_utc, max_results=10)
        events = cal.get("events", [])
        today = datetime.now(timezone.utc).date().isoformat()
        digest["calendar"] = {
            "today_count": sum(1 for e in events
                               if (e.get("start") or "")[:10] == today),
            "upcoming": events[:5],
        }
    except Exception:
        pass
    return digest


def main():
    global CFG, RUNNER, SCHED, TEAM, PROJECTS, REMOTE, CONN, BUILDER, SUPPORT, VIDEO
    # pythonw.exe (used by the Windows logon task) has no console: sys.stdout
    # and sys.stderr are None, and any print() would crash the server at
    # startup. Sink them to devnull so the task survives headless.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
    try:
        CFG = llm.load_config()
    except llm.LLMError as e:
        sys.stderr.write("FATAL: %s\n" % e)
        return 1
    token = CFG.get("auth_token", "")
    if not token or token == PLACEHOLDER_TOKEN:
        sys.stderr.write(
            "FATAL: auth_token is still the placeholder.\n"
            "Generate one with: python3 -c \"import secrets; print(secrets.token_hex(32))\"\n"
            "and put it in config.json before starting.\n"
        )
        return 1
    RUNNER = workers.WorkerRunner(llm.resolve_workdir(CFG))
    workdir = llm.resolve_workdir(CFG)
    TEAM = team.TeamStore(
        workdir, dispatch_fn=lambda w, t: RUNNER.dispatch(w, t)
    )
    PROJECTS = projects.ProjectStore(workdir)
    REMOTE = remote.ServerStore(workdir)
    CONN = connectors.ConnectorStore(workdir)
    SCHED = scheduler.Scheduler(workdir)
    SCHED.start(RUNNER, compute_updates)
    BUILDER = builder.BuildStore(
        workdir,
        dispatch_fn=lambda w, t: RUNNER.dispatch(w, t),
        get_job_fn=RUNNER.get_job,
        projects=PROJECTS,
    )
    SUPPORT = support.SupportStore(workdir, PROJECTS)
    VIDEO = video.VideoStore(workdir, projects=PROJECTS)
    host = CFG.get("api", {}).get("bind_host", "127.0.0.1")
    port = int(CFG.get("api", {}).get("port", 24700))
    try:
        srv = ThreadingHTTPServer((host, port), ManagerHandler)
    except OSError as e:
        sys.stderr.write("FATAL: cannot bind %s:%s (%s)\n" % (host, port, e))
        return 1
    print(
        "Manager online for %s -- listening on http://%s:%s (token auth required)"
        % (CFG.get("user_name", "?"), host, port),
        flush=True,
    )
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nManager shutting down.", flush=True)
    finally:
        if SCHED is not None:
            SCHED.stop()
        RUNNER.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
