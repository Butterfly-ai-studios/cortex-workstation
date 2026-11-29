#Requires -Version 5.1
<#
.SYNOPSIS
    OPT-IN always-listening voice installer for the AgentWorkstation Manager.

.DESCRIPTION
    Installs the offline voice loop (v2, wake-word activated) into
    $env:USERPROFILE\AgentWorkstation\voice with its OWN Python virtual
    environment:

      - faster-whisper (base model, ~145MB, downloaded once) --
        offline speech-to-text, English + Bangla.
      - webrtcvad -- always-on voice activity detection (tiny).
      - pyaudio (sounddevice fallback) -- microphone capture.
      - Windows SAPI -- offline English text-to-speech for replies.
      - piper-tts (neural TTS, pip package) + the bn_BD Bangla voice
        model (~77MB, downloaded once) -- offline Bangla text-to-speech.
        (The older standalone piper binary can't read current voice
        models, so the pip package is used instead.)

    After the one-time model download, NO audio ever leaves the PC:
    VAD, transcription and speech are all local. This matches the
    workstation's security posture.

    Registers the `AgentManagerVoice` Scheduled Task (at logon, hidden,
    restarts on crash) which runs manager\voice_loop.py. The loop talks
    to the Manager's own chat API on 127.0.0.1 using the token from
    config.json (same user, ACL'd file) -- no new secrets anywhere.

    Wake word: configurable in the dashboard Voice view
    (default "hey cortex"). Only speech starting with the wake phrase
    activates the Manager -- TV and background chatter are ignored.

    Honest limits (v1): no voice biometrics (any clear voice with the
    wake phrase activates it); no barge-in while TTS is speaking;
    distance = your microphone hardware.

    Safe to re-run (idempotent): keeps the venv and the downloaded model;
    only repairs what is missing. Zero secrets in this file.

    YOUR RULES (always enforced by the Manager):
    - Read-only checks run automatically.
    - Any write or state-changing action is PROPOSED and waits for YOUR approval.
    - Destructive commands (rm -rf /, DROP DATABASE, mkfs/dd, reboot/shutdown) are BLOCKED.
#>

$ErrorActionPreference = 'Stop'

$InstallRoot = Join-Path $env:USERPROFILE 'AgentWorkstation'
$VoiceDir    = Join-Path $InstallRoot 'voice'
$VenvDir     = Join-Path $VoiceDir 'venv'
$VenvPython  = Join-Path $VenvDir 'Scripts\python.exe'
$ModelsDir   = Join-Path $VoiceDir 'models'
$TaskName    = 'AgentManagerVoice'

function Write-Step([string]$Msg) {
    Write-Host "`n== $Msg ==" -ForegroundColor Cyan
}
function Write-Ok([string]$Msg) {
    Write-Host $Msg -ForegroundColor Green
}
function Write-Warn([string]$Msg) {
    Write-Host $Msg -ForegroundColor DarkYellow
}

# ------------------------------------------------------------------ guards
Write-Step 'Checking the base workstation'
$managerServer = Join-Path $InstallRoot 'manager\server.py'
$voiceLoop    = Join-Path $InstallRoot 'manager\voice_loop.py'
if (-not (Test-Path $managerServer)) {
    throw "Base workstation not found at $InstallRoot. Run windows\install.ps1 first."
}
if (-not (Test-Path $voiceLoop)) {
    throw "voice_loop.py not found. Re-run windows\install.ps1 to update the Manager first."
}
Write-Ok 'Base workstation found.'

$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) {
    throw 'Python was not found on PATH. Run windows\install.ps1 first (it installs Python 3.12).'
}
Write-Host "Using: $(& python --version 2>&1)"

# ------------------------------------------------------------- venv + deps
Write-Step 'Creating the voice virtual environment'
if (-not (Test-Path $VenvPython)) {
    & python -m venv $VenvDir
    Write-Ok 'Virtual environment created.'
}
else {
    Write-Ok 'Virtual environment already exists.'
}

Write-Step 'Installing voice packages (faster-whisper, webrtcvad, pyaudio)'
& $VenvPython -m pip install --quiet --upgrade pip
# webrtcvad (2.0.10, 2018) has no wheels for modern Python and its C
# extension fails to build on Python 3.13/Windows (missing io.h in the SDK
# config). webrtcvad-wheels is a drop-in with the same import name.
& $VenvPython -m pip install --quiet faster-whisper webrtcvad-wheels
# pyaudio wheels exist for Windows; fall back to sounddevice if it fails.
try {
    & $VenvPython -m pip install --quiet pyaudio
    Write-Ok 'pyaudio installed.'
}
catch {
    Write-Warn 'pyaudio failed; installing sounddevice fallback instead.'
    & $VenvPython -m pip install --quiet sounddevice
}
Write-Ok 'Voice packages ready.'

# ------------------------------------------------------- model pre-download
# v2.2: Whisper SMALL, not base -- measured 2026-10-19 on his PC:
# base is blind for Bangla (hears the words, writes Arabic script,
# 13s for 2.4s of audio); small = proper EN + Bangla in ~2-3.5s.
Write-Step 'Downloading the Whisper small model (~460MB, one time)'
$marker = Join-Path $ModelsDir '.small-downloaded'
if (Test-Path $marker) {
    Write-Ok 'Whisper small model already downloaded.'
}
else {
    New-Item -ItemType Directory -Force -Path $ModelsDir | Out-Null
    $dl = @'
import sys
from faster_whisper import WhisperModel
WhisperModel("small", device="cpu", compute_type="int8",
             download_root=r"""MODELS_DIR""")
print("MODEL_OK")
'@
    $dl = $dl -replace 'MODELS_DIR', $ModelsDir
    $out = & $VenvPython -c $dl 2>&1 | Out-String
    if ($out -notmatch 'MODEL_OK') {
        throw "Model download failed:`n$out"
    }
    Set-Content -Path $marker -Value 'small' -NoNewline
    Write-Ok 'Whisper small model downloaded (offline from here on).'
}

# ------------------------------------------------------- Piper (Bangla TTS)
# Windows SAPI has no Bangla voice, so Cortex uses Piper (MIT, offline
# neural) for Bangla replies. One-time internet needed (~105MB total:
# ~30MB pip package + ~77MB voice model). The voice loop calls it via
# `python -m piper` inside this venv -- no PATH or binary juggling.
Write-Step 'Installing Piper TTS + the Bangla voice (~105MB, one time)'
& $VenvPython -m pip install --quiet 'piper-tts==1.8.0'
$PiperDir = Join-Path $VoiceDir 'piper'
New-Item -ItemType Directory -Force -Path $PiperDir | Out-Null
$voiceOnnx  = Join-Path $PiperDir 'bn_BD-google-medium.onnx'
$voiceJson  = "$voiceOnnx.json"
$piperMarker = Join-Path $PiperDir '.piper-ready'
if ((Test-Path $voiceOnnx) -and (Test-Path $voiceJson)) {
    Write-Ok 'Bangla voice model already downloaded.'
}
else {
    # Bengali voice: bn_BD-google-medium (piper-voices repo).
    $vbase = 'https://huggingface.co/rhasspy/piper-voices/resolve/main/bn/bn_BD/google/medium/bn_BD-google-medium'
    Invoke-WebRequest -Uri "$vbase.onnx" -OutFile $voiceOnnx
    Invoke-WebRequest -Uri "$vbase.onnx.json" -OutFile $voiceJson
    # verify the onnx + onnx.json pair before declaring success.
    if (-not ((Test-Path $voiceOnnx) -and (Test-Path $voiceJson))) {
        throw 'Piper voice download incomplete: bn_BD-google-medium.onnx / .onnx.json pair not both present.'
    }
    if ((Get-Item $voiceOnnx).Length -lt 1MB) {
        throw 'Piper voice model looks truncated (under 1MB); check your connection and re-run.'
    }
    Set-Content -Path $piperMarker -Value 'piper' -NoNewline
    Write-Ok 'Bangla voice model downloaded.'
}
# verify the piper package actually imports (catches a broken venv early)
$piperCheck = & $VenvPython -c 'import piper; print("PIPER_OK")' 2>&1 | Out-String
if ($piperCheck -notmatch 'PIPER_OK') {
    throw "piper-tts installed but does not import:`n$piperCheck"
}
Write-Ok 'Piper + Bangla voice ready (offline from here on).'

# ------------------------------------------------------- scheduled task
Write-Step 'Registering the AgentManagerVoice logon task'
$old = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($old) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Warn 'Removed the old task copy.'
}
$userId    = "$env:COMPUTERNAME\$env:USERNAME"  # COMPUTERNAME, not USERDOMAIN (WORKGROUP\user is rejected by the scheduler)
$principal = New-ScheduledTaskPrincipal -UserId $userId -LogonType Interactive -RunLevel Limited
$action = New-ScheduledTaskAction `
    -Execute $VenvPython `
    -Argument "`"$(Join-Path $InstallRoot 'manager\voice_loop.py')`"" `
    -WorkingDirectory (Join-Path $InstallRoot 'manager')
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$trigger.Delay = 'PT30S'   # let the Manager server start first
$settings = New-ScheduledTaskSettingsSet `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 5) `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Principal $principal `
    -Description 'AgentWorkstation always-listening voice loop (offline, wake-word activated).' | Out-Null
Write-Ok 'Registered task: AgentManagerVoice (starts at logon).'

try {
    Start-ScheduledTask -TaskName $TaskName
    Write-Ok 'Voice loop task started.'
}
catch {
    Write-Warn 'Task start was blocked; it will start at your next logon.'
}

# ---------------------------------------------------------------- summary
Write-Host ''
Write-Host '============================================================' -ForegroundColor Green
Write-Host '  Voice loop installed, Boss.' -ForegroundColor Green
Write-Host '============================================================' -ForegroundColor Green
Write-Host ''
Write-Host 'How it works:'
Write-Host '  - It listens continuously, fully offline. Nothing leaves your PC.'
Write-Host '  - Say the wake word (default "hey cortex") to activate it.'
Write-Host '  - It answers "Yes, Boss?", takes your command, and speaks the reply.'
Write-Host '  - TV and background chatter are ignored (no wake word, no trigger).'
Write-Host ''
Write-Host 'Next:'
Write-Host '  1. Open the dashboard Voice view to change the wake word,'
Write-Host '     pick the language (English/Bangla), or turn it off.'
Write-Host '  2. Pick a distinctive wake word (2-3 syllables) so the TV'
Write-Host '     never triggers it by accident.'
Write-Host ''
Write-Host 'Honest limits: no voice biometrics yet (any clear voice with the'
Write-Host 'wake word activates it); no barge-in while it is speaking;'
Write-Host 'distance depends on your microphone.'
Write-Host ''
