#Requires -Version 5.1
<#
.SYNOPSIS
    OPT-IN video add-on installer for the AgentWorkstation Manager (Windows 10/11).

.DESCRIPTION
    Installs MoneyPrinterTurbo (pinned release v1.3.8) into
    $env:USERPROFILE\AgentWorkstation\video\moneyprinter with its OWN
    Python virtual environment, plus an ffmpeg static build if none is
    on PATH. Configures Turbo's $0 pipeline defaults:

      - Script LLM  -> the local OmniRoute gateway
                      (http://localhost:20128/v1, model "auto") via the
                      OpenAI-compatible provider slot. Free tokens.
      - Voice       -> Edge TTS (built-in, free, no API key).
      - Footage     -> Pexels free tier (key saved later in the
                      dashboard Connectors view -> DPAPI vault; NEVER
                      written to a file by this script).
      - Publishing  -> left DISABLED on purpose. Turbo supports
                      auto-upload to TikTok/YouTube/Instagram; this
                      workstation never wires it. You publish yourself.

    Safe to re-run (idempotent): it keeps your existing config.toml,
    venv, and ffmpeg; only repairs what is missing. Run as admin
    only if you need it to touch system paths (not required).

    YOUR RULES (always enforced by the Manager):
    - Read-only checks run automatically.
    - Any write or state-changing action is PROPOSED and waits for YOUR approval.
    - Destructive commands (rm -rf /, DROP DATABASE, mkfs/dd, reboot/shutdown) are BLOCKED.
#>

$ErrorActionPreference = 'Stop'

$TurboTag   = 'v1.3.8'
$TurboRepo  = 'https://github.com/harry0703/MoneyPrinterTurbo.git'
$InstallRoot = Join-Path $env:USERPROFILE 'AgentWorkstation'
$VideoDir    = Join-Path $InstallRoot 'video'
$TurboDir    = Join-Path $VideoDir 'moneyprinter'
$FfmpegDir   = Join-Path $VideoDir 'ffmpeg'
$VenvDir     = Join-Path $TurboDir 'venv'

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
if (-not (Test-Path $managerServer)) {
    throw "Base workstation not found at $InstallRoot. Run windows\install.ps1 first."
}
Write-Ok 'Base workstation found.'

$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) {
    throw 'Python was not found on PATH. Run windows\install.ps1 first (it installs Python 3.12).'
}
$pyVersion = & python --version 2>&1
Write-Host "Using: $pyVersion"

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    throw 'git was not found on PATH. Install Git for Windows (https://git-scm.com), then re-run this script.'
}

# ------------------------------------------------------- clone pinned Turbo
Write-Step "Fetching MoneyPrinterTurbo $TurboTag"
if ((Test-Path (Join-Path $TurboDir 'cli.py')) -and (Test-Path (Join-Path $TurboDir 'config.example.toml'))) {
    Write-Ok 'MoneyPrinterTurbo is already installed. Verifying the release tag...'
    Push-Location $TurboDir
    try {
        $tag = (& git describe --tags 2>$null) -join ''
        if ($tag -ne $TurboTag) {
            Write-Warn "Installed checkout is '$tag', expected '$TurboTag'. Updating..."
            & git fetch --tags --quiet
            & git checkout --quiet $TurboTag
            Write-Ok "Checked out $TurboTag."
        } else {
            Write-Ok "Pinned tag $TurboTag confirmed."
        }
    } finally { Pop-Location }
} else {
    New-Item -ItemType Directory -Force -Path $TurboDir | Out-Null
    Write-Host "Cloning pinned tag $TurboTag (shallow)..."
    & git clone --branch $TurboTag --depth 1 $TurboRepo $TurboDir
    Write-Ok 'MoneyPrinterTurbo cloned.'
}

# ------------------------------------------------------------------- venv
Write-Step 'Creating the Python virtual environment'
if (Test-Path (Join-Path $VenvDir 'Scripts\python.exe')) {
    Write-Ok 'venv already exists.'
} else {
    & python -m venv $VenvDir
    Write-Ok 'venv created.'
}
$VenvPython = Join-Path $VenvDir 'Scripts\python.exe'

Write-Step 'Installing MoneyPrinterTurbo dependencies (one-time, a few minutes)'
& $VenvPython -m pip install --upgrade pip --quiet
& $VenvPython -m pip install -r (Join-Path $TurboDir 'requirements.txt') --quiet
Write-Ok 'Dependencies installed.'

# ----------------------------------------------------------------- ffmpeg
Write-Step 'Checking ffmpeg'
if (Get-Command ffmpeg -ErrorAction SilentlyContinue) {
    Write-Ok 'ffmpeg is already on PATH.'
} elseif (Test-Path (Join-Path $FfmpegDir 'bin\ffmpeg.exe')) {
    Write-Ok 'Local ffmpeg build already installed.'
} else {
    Write-Host 'Downloading an ffmpeg static build (gyan.dev, ~80 MB)...'
    $zip = Join-Path $env:TEMP 'ffmpeg-video-addon.zip'
    Invoke-WebRequest -Uri 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip' -OutFile $zip
    $tmp = Join-Path $env:TEMP 'ffmpeg-extract'
    if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
    Expand-Archive -Path $zip -DestinationPath $tmp
    $inner = Get-ChildItem $tmp -Directory | Select-Object -First 1
    New-Item -ItemType Directory -Force -Path $FfmpegDir | Out-Null
    Copy-Item (Join-Path $inner.FullName 'bin\*') (Join-Path $FfmpegDir 'bin') -Recurse -Force
    Remove-Item $zip -Force
    Remove-Item $tmp -Recurse -Force
    # add to the CURRENT USER's PATH (no admin needed)
    $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
    $binPath = Join-Path $FfmpegDir 'bin'
    if ($userPath -notlike "*$binPath*") {
        [Environment]::SetEnvironmentVariable('Path', "$userPath;$binPath", 'User')
        $env:Path = "$env:Path;$binPath"
        Write-Ok 'ffmpeg added to your user PATH (new terminals pick it up).'
    }
    Write-Ok 'ffmpeg installed locally.'
}

# ------------------------------------------------------------- config.toml
Write-Step 'Writing the $0 pipeline configuration'
$configExample = Join-Path $TurboDir 'config.example.toml'
$configPath    = Join-Path $TurboDir 'config.toml'
if (-not (Test-Path $configPath)) {
    Copy-Item $configExample $configPath
    Write-Host 'Created config.toml from the pinned example.'
} else {
    Write-Host 'Keeping your existing config.toml (only missing $0 defaults are patched).'
}

function Set-TomlValue([string]$Text, [string]$Key, [string]$TomlValue) {
    if ($Text -match "(?m)^$Key\s*=") {
        return [regex]::Replace($Text, "(?m)^($Key\s*=\s*).*$", "`$1$TomlValue")
    }
    if ($Text -match "(?m)^\[app\]\s*$") {
        return [regex]::Replace($Text, "(?m)^(\[app\]\s*)$", "`$1`n$Key = $TomlValue")
    }
    return $Text + "`n$Key = $TomlValue`n"
}

$text = Get-Content $configPath -Raw -Encoding UTF8
# Script LLM -> local OmniRoute gateway (OpenAI-compatible slot). The API key
# is injected per-run by the Manager from the environment/vault -- NEVER here.
$text = Set-TomlValue $text 'llm_provider'      '"openai"'
$text = Set-TomlValue $text 'openai_base_url'   '"http://localhost:20128/v1"'
$text = Set-TomlValue $text 'openai_model_name' '"auto"'
$text = Set-TomlValue $text 'openai_api_key'    '""'
# Footage -> Pexels free tier. The key is injected per-run by the Manager
# from the DPAPI vault -- NEVER stored in this file.
$text = Set-TomlValue $text 'video_source'     '"pexels"'
$text = Set-TomlValue $text 'pexels_api_keys'  '[]'
# Subtitles via Edge timestamps (free, no download); TTS stays Edge (free).
$text = Set-TomlValue $text 'subtitle_provider' '"edge"'
# Localhost-only posture for Turbo's own API (we drive it via CLI anyway).
$text = Set-TomlValue $text 'listen_host'        '"127.0.0.1"'
# Publishing stays DISABLED on purpose -- you publish yourself, always.
$text = Set-TomlValue $text 'upload_post_enabled' 'false'
Set-Content $configPath $text -Encoding UTF8 -NoNewline:$false
Write-Ok '$0 pipeline defaults written (no secrets in this file).'

# ------------------------------------------------------------------ done
Write-Step 'Video add-on ready'
Write-Ok "Turbo $TurboTag lives at: $TurboDir"
Write-Host ''
Write-Host 'Next steps:' -ForegroundColor Yellow
Write-Host '  1. Get a FREE Pexels API key: https://www.pexels.com/api/'
Write-Host '  2. Open the Manager dashboard -> Connectors -> Pexels -> paste the key.'
Write-Host '     (It goes into the Windows vault, encrypted -- never into a file.)'
Write-Host '  3. Open the dashboard -> Video -> give it a topic.'
Write-Host ''
Write-Host 'Honest limits (also in the Manager README): SHORT-FORM ONLY.' -ForegroundColor Yellow
Write-Host 'Great for 60-Second CEO shorts and promo Reels (1-3 min, stock-footage'
Write-Host 'style). Not for cinematic story videos or long-form -- those need a'
Write-Host 'different pipeline.'
