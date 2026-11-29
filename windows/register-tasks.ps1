#Requires -Version 5.1
<#
.SYNOPSIS
    Registers the Manager's Windows Scheduled Tasks (logon).

.DESCRIPTION
    Creates three tasks (idempotent - old copies are removed first):
      AgentManagerServer - at logon, runs server.py hidden with pythonw.exe,
                           restarts up to 3 times if it crashes.
      AgentManagerGreet  - at logon + 45s, runs greet.ps1 (toast + voice briefing).
      AgentManagerOmniRoute - at logon, starts the OmniRoute free-token gateway
                           hidden (the Manager's LLM calls need it running).
    Also starts the server immediately so no reboot is needed.

.PARAMETER InstallDir
    The AgentWorkstation folder (contains manager\ and greet.ps1).
    Defaults to this script's own folder.
#>

param(
    [string]$InstallDir = $PSScriptRoot
)

$ErrorActionPreference = 'Stop'

$managerDir = Join-Path $InstallDir 'manager'
$greetPath  = Join-Path $InstallDir 'greet.ps1'
$cfgPath    = Join-Path $managerDir 'config.json'

if (-not (Test-Path (Join-Path $managerDir 'server.py'))) {
    throw "server.py not found in $managerDir. Run install.ps1 first."
}
if (-not (Test-Path $greetPath)) {
    throw "greet.ps1 not found in $InstallDir. Run install.ps1 first."
}

# ---- locate pythonw (hidden, no console window) ----
$pythonw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $pythonw) {
    $py = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
    if ($py) {
        $cand = Join-Path (Split-Path $py -Parent) 'pythonw.exe'
        if (Test-Path $cand) { $pythonw = $cand }
    }
}
if (-not $pythonw -or -not (Test-Path $pythonw)) {
    throw 'pythonw.exe not found. Install Python 3.10+ via install.ps1 first.'
}
Write-Host "Using $pythonw"

# ---- remove any previous copies (idempotent) ----
foreach ($name in @('AgentManagerServer', 'AgentManagerGreet', 'AgentManagerOmniRoute')) {
    $old = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if ($old) {
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
        Write-Host "Removed old task: $name" -ForegroundColor DarkYellow
    }
}

$userId    = "$env:COMPUTERNAME\$env:USERNAME"  # COMPUTERNAME, not USERDOMAIN (WORKGROUP\user is rejected by the scheduler)
$principal = New-ScheduledTaskPrincipal -UserId $userId -LogonType Interactive -RunLevel Limited

# ---- task 1: the server ----
$serverAction = New-ScheduledTaskAction `
    -Execute $pythonw `
    -Argument "`"$(Join-Path $managerDir 'server.py')`"" `
    -WorkingDirectory $managerDir
$serverTrigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$serverSettings = New-ScheduledTaskSettingsSet `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 5) `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero)

Register-ScheduledTask `
    -TaskName 'AgentManagerServer' `
    -Action $serverAction `
    -Trigger $serverTrigger `
    -Settings $serverSettings `
    -Principal $principal `
    -Description 'AgentWorkstation Manager API server (local only).' | Out-Null
Write-Host 'Registered task: AgentManagerServer (starts at logon).' -ForegroundColor Green

# ---- task 2: the greeting ----
$greetTrigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$greetTrigger.Delay = 'PT45S'   # let the server finish starting first
$greetAction = New-ScheduledTaskAction `
    -Execute 'powershell.exe' `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$greetPath`"" `
    -WorkingDirectory $InstallDir
$greetSettings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable

Register-ScheduledTask `
    -TaskName 'AgentManagerGreet' `
    -Action $greetAction `
    -Trigger $greetTrigger `
    -Settings $greetSettings `
    -Principal $principal `
    -Description 'AgentWorkstation morning briefing (toast + voice).' | Out-Null
Write-Host 'Registered task: AgentManagerGreet (briefing 45s after logon).' -ForegroundColor Green

# ---- task 3: the OmniRoute free-token gateway ----
# The Manager's LLM calls go to http://localhost:20128/v1, so the gateway
# must be running. This starts it hidden at every logon - the Boss never
# has to think about it.
$omniCmd = (Get-Command omniroute.cmd -ErrorAction SilentlyContinue).Source
if (-not $omniCmd) { $omniCmd = (Get-Command omniroute -ErrorAction SilentlyContinue).Source }
if ($omniCmd -and (Test-Path $omniCmd)) {
    $omniTrigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $omniTrigger.Delay = 'PT15S'   # let the network stack settle first
    $omniAction = New-ScheduledTaskAction `
        -Execute 'powershell.exe' `
        -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -Command `"& '$omniCmd'`"" `
        -WorkingDirectory $InstallDir
    $omniSettings = New-ScheduledTaskSettingsSet `
        -RestartCount 3 `
        -RestartInterval (New-TimeSpan -Minutes 5) `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -StartWhenAvailable `
        -ExecutionTimeLimit ([TimeSpan]::Zero)
    Register-ScheduledTask `
        -TaskName 'AgentManagerOmniRoute' `
        -Action $omniAction `
        -Trigger $omniTrigger `
        -Settings $omniSettings `
        -Principal $principal `
        -Description 'OmniRoute free-token LLM gateway for the AgentWorkstation Manager.' | Out-Null
    Write-Host 'Registered task: AgentManagerOmniRoute (gateway starts at logon).' -ForegroundColor Green
    try {
        Start-ScheduledTask -TaskName 'AgentManagerOmniRoute'
        Write-Host 'OmniRoute gateway task started.' -ForegroundColor Green
    }
    catch {
        Write-Host 'OmniRoute task start was blocked; it will start at next logon.' -ForegroundColor DarkYellow
    }
}
else {
    Write-Host 'OmniRoute command not found - skipping its logon task (run install.ps1 to set it up).' -ForegroundColor DarkYellow
}

# ---- start the server right now (no reboot needed) ----
try {
    Start-ScheduledTask -TaskName 'AgentManagerServer'
    Write-Host 'Server task started.' -ForegroundColor Green
}
catch {
    Write-Host 'Task start was blocked; starting the server directly instead...' -ForegroundColor DarkYellow
    Start-Process -FilePath $pythonw `
        -ArgumentList "`"$(Join-Path $managerDir 'server.py')`"" `
        -WorkingDirectory $managerDir -WindowStyle Hidden
}

# ---- verify it answers ----
$port  = 24700
$token = $null
try {
    $cfg   = Get-Content -Raw -Path $cfgPath -Encoding UTF8 | ConvertFrom-Json
    $port  = $cfg.api.port
    $token = $cfg.auth_token
}
catch { }

$ok = $false
for ($i = 0; $i -lt 10 -and -not $ok; $i++) {
    Start-Sleep -Seconds 2
    try {
        $r = Invoke-WebRequest -Uri "http://127.0.0.1:$port/status" `
            -Headers @{ 'X-Manager-Token' = $token } -UseBasicParsing -TimeoutSec 3
        if ($r.StatusCode -eq 200) { $ok = $true }
    }
    catch { }
}

if ($ok) {
    Write-Host "Manager server is answering on 127.0.0.1:$port." -ForegroundColor Green
}
else {
    Write-Host 'Server did not answer yet - it will be up after your next logon.' -ForegroundColor DarkYellow
}
