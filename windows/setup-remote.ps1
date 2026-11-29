#Requires -Version 5.1
<#
.SYNOPSIS
    Prepares this PC for your assistant's remote supervision (run as administrator).

.DESCRIPTION
    1. Installs Tailscale (via winget) if missing - the private tunnel your assistant uses.
    2. Installs the Windows OpenSSH Server, starts it, sets it to Automatic,
       and opens the firewall for port 22 on the private network.
    3. Installs your assistant's public SSH key (assistant-key.pub, placed next to this
       script) into authorized_keys - key-only login, no password ever used.
    4. Disables SSH password authentication in sshd_config (key-only),
       restarts sshd.
    5. Prints numbered next steps.

    This script never prints, logs, or asks for any password. Access is granted
    with that public key only - delete its line from authorized_keys to
    revoke it.
#>

$ErrorActionPreference = 'Stop'

# ---------------------------------------------------------------- elevation
function Test-IsAdmin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $p  = New-Object Security.Principal.WindowsPrincipal($id)
    return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

if (-not (Test-IsAdmin)) {
    Write-Host 'This setup needs administrator rights - requesting them now...'
    Start-Process powershell.exe -ArgumentList @(
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $PSCommandPath
    ) -Verb RunAs
    exit 0
}

# ---------------------------------------------------------------- 1. tailscale
Write-Host ''
Write-Host '=== Step 1/3: Tailscale (private tunnel) ===' -ForegroundColor Yellow
if (Get-Command tailscale.exe -ErrorAction SilentlyContinue) {
    Write-Host 'Tailscale is already installed.' -ForegroundColor Green
}
else {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw 'winget was not found. Install "App Installer" from the Microsoft Store, then re-run.'
    }
    Write-Host 'Installing Tailscale...' -ForegroundColor Cyan
    winget install --id Tailscale.Tailscale -e --silent `
        --accept-package-agreements --accept-source-agreements
    $m = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $u = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = "$m;$u"
    Write-Host 'Tailscale installed.' -ForegroundColor Green
}

# ---------------------------------------------------------------- 2. openssh
Write-Host ''
Write-Host '=== Step 2/3: OpenSSH Server ===' -ForegroundColor Yellow
$cap = Get-WindowsCapability -Online |
    Where-Object { $_.Name -like 'OpenSSH.Server*' } |
    Select-Object -First 1
if (-not $cap) {
    throw 'OpenSSH Server capability was not found on this Windows edition.'
}
if ($cap.State -ne 'Installed') {
    Write-Host 'Installing OpenSSH Server (Windows capability)...' -ForegroundColor Cyan
    Add-WindowsCapability -Online -Name $cap.Name | Out-Null
    Write-Host 'OpenSSH Server installed.' -ForegroundColor Green
}
else {
    Write-Host 'OpenSSH Server is already installed.' -ForegroundColor Green
}

Start-Service sshd
Set-Service -Name sshd -StartupType 'Automatic'
Write-Host 'sshd service is running and set to start automatically.' -ForegroundColor Green

if (-not (Get-NetFirewallRule -Name 'AgentWorkstation-sshd' -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -Name 'AgentWorkstation-sshd' `
        -DisplayName 'AgentWorkstation OpenSSH (sshd)' `
        -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort 22 | Out-Null
    Write-Host 'Firewall rule for SSH (port 22) added.' -ForegroundColor Green
}
else {
    Write-Host 'Firewall rule for SSH already exists.' -ForegroundColor Green
}

# Harden sshd itself: key-only logins. Installing the key is not enough
# on its own -- without this, anyone reaching port 22 could still try a
# password against a local account.
$sshdConfig = Join-Path $env:ProgramData 'ssh\sshd_config'
if (Test-Path $sshdConfig) {
    $cfgText = Get-Content -Raw -Path $sshdConfig
    if ($cfgText -match '(?m)^#?PasswordAuthentication\s+') {
        $cfgText = $cfgText -replace '(?m)^#?PasswordAuthentication\s+.*$', 'PasswordAuthentication no'
    }
    else {
        $cfgText += "`r`nPasswordAuthentication no`r`n"
    }
    Set-Content -Path $sshdConfig -Value $cfgText -Encoding UTF8
    Restart-Service sshd
    Write-Host 'SSH password logins disabled (key-only).' -ForegroundColor Green
}
else {
    Write-Host 'sshd_config not found - SSH left at defaults.' -ForegroundColor DarkYellow
}

# ---------------------------------------------------------------- 3. key
Write-Host ''
Write-Host '=== Step 3/3: Assistant supervision key ===' -ForegroundColor Yellow
$keyFile = Join-Path $PSScriptRoot 'assistant-key.pub'
if (-not (Test-Path $keyFile)) {
    Write-Host 'assistant-key.pub not found next to this script - skipping key install.' -ForegroundColor Yellow
}
else {
    $sshDir   = Join-Path $env:USERPROFILE '.ssh'
    $authKeys = Join-Path $sshDir 'authorized_keys'
    if (-not (Test-Path $sshDir)) { New-Item -ItemType Directory -Path $sshDir | Out-Null }

    $keyLines = Get-Content $keyFile | Where-Object { $_ -notmatch '^\s*#' -and $_ -match '\S' }
    $existing = ''
    if (Test-Path $authKeys) { $existing = Get-Content -Raw $authKeys }
    $added = $false
    foreach ($kl in $keyLines) {
        if ($existing -notmatch [regex]::Escape($kl.Trim())) {
            Add-Content -Path $authKeys -Value $kl.Trim()
            $added = $true
        }
    }
    # OpenSSH on Windows refuses loose permissions on authorized_keys.
    icacls $authKeys /inheritance:r | Out-Null
    icacls $authKeys /grant:r "$($env:USERNAME):(R,W)" | Out-Null
    icacls $authKeys /grant:r 'SYSTEM:(F)' | Out-Null
    icacls $authKeys /grant:r 'Administrators:(F)' | Out-Null
    if ($added) { Write-Host 'Assistant supervision key installed (key-only login).' -ForegroundColor Green }
    else        { Write-Host 'Assistant supervision key already present.' -ForegroundColor Green }
}

# ---------------------------------------------------------------- next steps
Write-Host ''
Write-Host '============================================================' -ForegroundColor Green
Write-Host '  This PC is ready for remote supervision.' -ForegroundColor Green
Write-Host '============================================================' -ForegroundColor Green
Write-Host ''
Write-Host 'Your next steps (in order):'
Write-Host ''
Write-Host '  1. Open Tailscale from the system tray (bottom-right corner),'
Write-Host '     sign in, and make sure it shows "Connected".'
Write-Host ''
Write-Host '  2. Tell your assistant "remote is ready". It will join your Tailscale'
Write-Host '     network as a new device - approve it once in your'
Write-Host '     Tailscale admin console.'
Write-Host ''
Write-Host '  3. Keep this PC on (or set it to never sleep) while you want'
Write-Host '     supervision. Your assistant can then check the Manager, review jobs,'
Write-Host '     and guide it - and you can ask your assistant for updates from your phone.'
Write-Host ''
Write-Host 'To revoke access at any time: remove the assistant device in your'
Write-Host 'Tailscale admin console, or delete the key line from'
Write-Host '  $env:USERPROFILE\.ssh\authorized_keys'
Write-Host 'Nothing here phones home - the tunnel is yours alone.'
Write-Host ''
