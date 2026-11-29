#Requires -Version 5.1
<#
.SYNOPSIS
    One-click installer for the AgentWorkstation Manager (Windows 10/11).

.DESCRIPTION
    1. Ensures Python 3.10+ and Node.js LTS are installed (via winget).
    2. Installs the OmniRoute gateway (npm install -g omniroute) for free-token LLM routing.
    3. Copies the Manager core (../manager) to $env:USERPROFILE\AgentWorkstation\manager.
    4. Generates a strong auth token into config.json (keeps your existing one on re-run).
    5. Registers the logon Scheduled Tasks (server + greeting).

    Safe to re-run: it keeps your existing token and settings.

    YOUR RULES (always enforced by the Manager):
    - Read-only checks run automatically.
    - Any write or state-changing action is PROPOSED and waits for YOUR approval.
    - Destructive commands (rm -rf /, DROP DATABASE, mkfs/dd, reboot/shutdown) are BLOCKED.
#>

$ErrorActionPreference = 'Stop'

# ---------------------------------------------------------------- elevation
function Test-IsAdmin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $p  = New-Object Security.Principal.WindowsPrincipal($id)
    return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

if (-not (Test-IsAdmin)) {
    Write-Host 'Requesting administrator rights (needed for system installs)...'
    Start-Process powershell.exe -ArgumentList @(
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $PSCommandPath
    ) -Verb RunAs
    exit 0
}

# ---------------------------------------------------------------- helpers
function Refresh-Path {
    $m = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $u = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = "$m;$u"
}

function Install-WingetPackage([string]$Id, [string]$Friendly) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw 'winget was not found. Install "App Installer" from the Microsoft Store, then re-run this script.'
    }
    $already = winget list --id $Id -e 2>$null | Select-String -SimpleMatch $Id
    if ($already) {
        Write-Host "$Friendly is already installed." -ForegroundColor Green
        return
    }
    Write-Host "Installing $Friendly (this can take a few minutes)..." -ForegroundColor Cyan
    winget install --id $Id -e --silent `
        --accept-package-agreements --accept-source-agreements
    Refresh-Path
}

function Find-Python {
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    foreach ($p in @(
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
        "$env:ProgramFiles\Python312\python.exe",
        "$env:ProgramFiles\Python313\python.exe"
    )) {
        if (Test-Path $p) {
            $dir = Split-Path $p -Parent
            $env:Path = "$dir;$env:Path"
            return $p
        }
    }
    return $null
}

function New-StrongToken {
    $rng = New-Object System.Security.Cryptography.RNGCryptoServiceProvider
    try {
        $b = New-Object byte[] 32
        $rng.GetBytes($b)
        return ([BitConverter]::ToString($b)).Replace('-', '').ToLower()
    }
    finally { $rng.Dispose() }
}

function Read-JsonFile([string]$Path) {
    return (Get-Content -Raw -Path $Path -Encoding UTF8 | ConvertFrom-Json)
}

function Write-JsonFile([string]$Path, $Object) {
    $json = $Object | ConvertTo-Json -Depth 12
    [IO.File]::WriteAllText($Path, $json, [Text.UTF8Encoding]::new($false))
}

# ---------------------------------------------------------------- 1. runtimes
Write-Host ''
Write-Host '=== Step 1/5: Python + Node.js ===' -ForegroundColor Yellow
Install-WingetPackage 'Python.Python.3.12' 'Python 3.12'
Install-WingetPackage 'OpenJS.NodeJS.LTS'  'Node.js LTS'
Refresh-Path

$python = Find-Python
if (-not $python) { throw 'Python was not found after install. Reboot and re-run this script.' }
$pyVer = & $python --version 2>&1
Write-Host "Using $pyVer ($python)" -ForegroundColor Green

$node = Get-Command node.exe -ErrorAction SilentlyContinue
if (-not $node) { throw 'Node.js was not found after install. Reboot and re-run this script.' }
Write-Host "Using $((& node.exe --version)) (node)" -ForegroundColor Green

# ---------------------------------------------------------------- 2. omniroute
Write-Host ''
Write-Host '=== Step 2/5: OmniRoute gateway (free-token routing) ===' -ForegroundColor Yellow
if (Get-Command omniroute -ErrorAction SilentlyContinue) {
    Write-Host 'OmniRoute is already installed.' -ForegroundColor Green
}
else {
    Write-Host 'Installing OmniRoute (npm install -g omniroute)...' -ForegroundColor Cyan
    & npm install -g omniroute
    Refresh-Path
    if (-not (Get-Command omniroute -ErrorAction SilentlyContinue)) {
        throw 'OmniRoute install finished but the command was not found. Reboot and re-run this script.'
    }
    Write-Host 'OmniRoute installed.' -ForegroundColor Green
}

# ---------------------------------------------------------------- 3. copy core
Write-Host ''
Write-Host '=== Step 3/5: Copying the Manager ===' -ForegroundColor Yellow
$srcRoot    = Split-Path $PSScriptRoot -Parent
$srcManager = Join-Path $srcRoot 'manager'
if (-not (Test-Path (Join-Path $srcManager 'server.py'))) {
    throw "Manager core not found at $srcManager. Keep the 'manager' folder next to the 'windows' folder, then re-run."
}

$installRoot = Join-Path $env:USERPROFILE 'AgentWorkstation'
$dstManager  = Join-Path $installRoot 'manager'

$oldConfig = $null
if (Test-Path (Join-Path $dstManager 'config.json')) {
    $oldConfig = Read-JsonFile (Join-Path $dstManager 'config.json')
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    Rename-Item -Path $dstManager -NewName "manager.backup-$stamp"
    Write-Host "Previous install backed up to manager.backup-$stamp." -ForegroundColor DarkYellow
}
New-Item -ItemType Directory -Force -Path $dstManager | Out-Null
Copy-Item -Path (Join-Path $srcManager '*') -Destination $dstManager -Recurse -Force
Write-Host "Manager copied to $dstManager" -ForegroundColor Green

# Copy the Windows-side helpers next to it so everything lives in one place.
foreach ($f in @('chat_gui.py', 'greet.ps1', 'register-tasks.ps1', 'setup-remote.ps1', 'assistant-key.pub')) {
    $src = Join-Path $PSScriptRoot $f
    if (Test-Path $src) { Copy-Item $src $installRoot -Force }
}

# ---------------------------------------------------------------- 4. token
Write-Host ''
Write-Host '=== Step 4/5: Security token ===' -ForegroundColor Yellow
$cfgPath = Join-Path $dstManager 'config.json'
$cfg = Read-JsonFile $cfgPath
$placeholder = 'CHANGE_ME_GENERATE_WITH_secrets.token_hex'

if ($oldConfig -and $oldConfig.auth_token -and $oldConfig.auth_token -ne $placeholder) {
    $cfg.auth_token = $oldConfig.auth_token
    Write-Host 'Kept your existing auth token.' -ForegroundColor Green
}
else {
    $cfg.auth_token = New-StrongToken
    Write-Host 'Generated a new 64-character auth token.' -ForegroundColor Green
}
# The server only ever listens on this PC itself - never the whole network.
$cfg.api.bind_host = '127.0.0.1'
Write-JsonFile $cfgPath $cfg
Write-Host "Token saved in: $cfgPath" -ForegroundColor DarkGray
Write-Host '(The token is secret. Never paste it into chat or email.)' -ForegroundColor DarkGray

# ---------------------------------------------------------------- 4b. data folder
# The app itself always lives on C: (scheduled tasks need it there).
# But ALL data - projects, videos, jobs, logs, support media - can live on
# any drive. Ask once on fresh install; keep the existing choice on re-run.
Write-Host ''
Write-Host '=== Step 4b/5: Data folder ===' -ForegroundColor Yellow
$defaultWork = Join-Path $dstManager 'work'
if ($oldConfig -and $oldConfig.workdir) {
    $cfg.workdir = $oldConfig.workdir
    Write-Host "Kept your existing data folder: $($cfg.workdir)" -ForegroundColor Green
}
else {
    Write-Host 'Where should your project data live? (projects, videos, jobs, logs)' -ForegroundColor Cyan
    Write-Host "  Press Enter for the default: $defaultWork" -ForegroundColor DarkGray
    Write-Host '  Or type another drive, e.g.  D:\AgentData' -ForegroundColor DarkGray
    Write-Host '  (The app itself stays on C: - only the data moves.)' -ForegroundColor DarkGray
    $answer = Read-Host 'Data folder'
    if ([string]::IsNullOrWhiteSpace($answer)) {
        $cfg.workdir = './work'
        $wdAbs = $defaultWork
    }
    else {
        # Forward slashes: Python handles them on Windows and they avoid JSON escaping bugs.
        $cfg.workdir = ($answer.Trim().TrimEnd('\') -replace '\\', '/')
        $wdAbs = $cfg.workdir
    }
    New-Item -ItemType Directory -Force -Path $wdAbs | Out-Null
    Write-Host "Data folder: $wdAbs" -ForegroundColor Green
}

# Lock the Manager folder down (config.json holds the auth token): only this
# user, SYSTEM, and Administrators may read it. Local unprivileged users
# are shut out of the whole tree, including work/ (jobs, drafts, media).
# Grant by the real NTAccount name: $env:USERNAME can resolve to a broken
# empty principal (seen as "PCNAME\:") on some OEM installs, which locks the
# interactive user out of the folder (their scheduled tasks run non-elevated).
$me = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
icacls $dstManager /inheritance:r | Out-Null
icacls $dstManager /grant:r "$($me):(OI)(CI)F" | Out-Null
icacls $dstManager /grant:r 'SYSTEM:(OI)(CI)F' | Out-Null
icacls $dstManager /grant:r 'Administrators:(OI)(CI)F' | Out-Null
Write-Host 'Manager folder locked to your user account only.' -ForegroundColor Green

# ---------------------------------------------------------------- 5. tasks
Write-Host ''
Write-Host '=== Step 5/5: Logon tasks (server + greeting + OmniRoute) ===' -ForegroundColor Yellow
& (Join-Path $installRoot 'register-tasks.ps1') -InstallDir $installRoot

# ---------------------------------------------------------------- desktop shortcut
$dashPort = $cfg.api.port
if (-not $dashPort) { $dashPort = 24700 }
$dashUrl = "http://127.0.0.1:$dashPort/"
try {
    $ws  = New-Object -ComObject WScript.Shell
    $lnk = $ws.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'Manager Chat.lnk')
    $lnk.TargetPath = $dashUrl
    $lnk.Description = 'Open your Manager dashboard'
    $lnk.Save()
    Write-Host 'Desktop shortcut "Manager Chat" created (opens your dashboard).' -ForegroundColor Green
} catch {
    Write-Host 'Could not create the desktop shortcut - open the dashboard at:' -ForegroundColor Yellow
    Write-Host "  $dashUrl" -ForegroundColor Cyan
}

# ---------------------------------------------------------------- summary
Write-Host ''
Write-Host '============================================================' -ForegroundColor Green
Write-Host '  Manager installed successfully, Boss.' -ForegroundColor Green
Write-Host '============================================================' -ForegroundColor Green
Write-Host ''
Write-Host 'What was set up:'
Write-Host "  - Manager core:      $dstManager"
$wdShow = $cfg.workdir
if ($wdShow -eq './work') { $wdShow = Join-Path $dstManager 'work' }
Write-Host "  - Your data + jobs:  $wdShow"
Write-Host "  - Auth token in:     $cfgPath"
Write-Host '  - Server starts automatically at every logon (hidden).'
Write-Host '  - A greeting with your briefing appears at every logon.'
Write-Host '  - "Manager Chat" icon is on your Desktop - double-click to open your dashboard.'
Write-Host ''
Write-Host 'Next steps:'
Write-Host '  1. Add your free provider keys: the OmniRoute gateway starts'
Write-Host '     automatically at every logon. Open http://localhost:20128'
Write-Host '     and add your keys (OpenRouter :free, Groq, Gemini, Cloudflare).'
Write-Host '     The Manager talks to the gateway - keys never go into chat.'
Write-Host '  2. Double-click "Manager Chat" to open the dashboard and say hello.'
Write-Host '  3. For remote supervision by your assistant, run setup-remote.ps1 as administrator'
Write-Host '     (it is in your AgentWorkstation folder).'
Write-Host ''
Write-Host 'Your standing rules are active:'
Write-Host '  - Read-only checks run automatically.'
Write-Host '  - Any write or state-changing action waits for YOUR approval.'
Write-Host '  - Destructive commands are blocked and will never run.'
Write-Host ''
