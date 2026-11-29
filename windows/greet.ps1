#Requires -Version 5.1
<#
.SYNOPSIS
    Logon greeting for the Manager: toast notification + spoken briefing.

.DESCRIPTION
    Waits up to 60s for the local Manager server, fetches /updates, then shows
    a Windows toast ("Welcome back, Boss") and speaks a short voice summary.
    Never errors visibly: every failure path is silent and exits 0.
#>

try {
    # ---- locate config (this script lives in the AgentWorkstation folder) ----
    $installDir = $PSScriptRoot
    $cfgPath    = Join-Path $installDir 'manager\config.json'
    if (-not (Test-Path $cfgPath)) {
        $cfgPath = Join-Path $env:USERPROFILE 'AgentWorkstation\manager\config.json'
    }
    if (-not (Test-Path $cfgPath)) { exit 0 }

    $cfg   = Get-Content -Raw -Path $cfgPath -Encoding UTF8 | ConvertFrom-Json
    $port  = $cfg.api.port
    $token = $cfg.auth_token
    $headers = @{ 'X-Manager-Token' = $token }

    # ---- wait for the server (up to 60s) ----
    $deadline = (Get-Date).AddSeconds(60)
    $up = $false
    while ((Get-Date) -lt $deadline) {
        try {
            $r = Invoke-WebRequest -Uri "http://127.0.0.1:$port/status" `
                -Headers $headers -UseBasicParsing -TimeoutSec 3
            if ($r.StatusCode -eq 200) { $up = $true; break }
        }
        catch { }
        Start-Sleep -Seconds 3
    }
    if (-not $up) { exit 0 }

    # ---- fetch the briefing ----
    $updates = Invoke-RestMethod -Uri "http://127.0.0.1:$port/updates" `
        -Headers $headers -TimeoutSec 10

    $approvals = @($updates.pending_approvals)
    $nApprovals = $approvals.Count

    $latestLine = 'no jobs yet'
    if ($updates.recent_jobs -and $updates.recent_jobs.Count -gt 0) {
        $j = $updates.recent_jobs[0]
        $latestLine = "$($j.worker): $($j.state)"
        if ($j.summary) { $latestLine += " - $($j.summary)" }
    }

    $serverBits = @()
    foreach ($s in @($updates.servers)) { $serverBits += "$($s.name): $($s.status)" }
    $serverLine = if ($serverBits.Count -gt 0) { $serverBits -join ', ' } else { 'no servers watched yet' }

    $summary = "Approvals waiting: $nApprovals. Latest job - $latestLine. Servers - $serverLine."
    if ($summary.Length -gt 250) { $summary = $summary.Substring(0, 247) + '...' }

    # ---- toast notification (built-in WinRT API, no extra modules) ----
    try {
        [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
        $safe = [System.Security.SecurityElement]::Escape($summary)
        [xml]$xml = @"
<toast>
  <visual>
    <binding template="ToastGeneric">
      <text>Welcome back, Boss</text>
      <text>$safe</text>
    </binding>
  </visual>
</toast>
"@
        $toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
        [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('AgentWorkstation.Manager').Show($toast)
    }
    catch { }

    # ---- spoken greeting (short; silent if no audio device) ----
    try {
        Add-Type -AssemblyName System.Speech
        $voice = "Welcome back, Boss. "
        if ($nApprovals -gt 0) {
            $voice += "You have $nApprovals approval"
            if ($nApprovals -gt 1) { $voice += 's' }
            $voice += ' waiting. '
        }
        else {
            $voice += 'Nothing waiting for approval. '
        }
        $voice += "Latest job: $latestLine."
        if ($voice.Length -gt 300) { $voice = $voice.Substring(0, 297) + '...' }

        $synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
        try { $synth.Rate = 1 } catch { }
        $synth.Speak($voice)
        $synth.Dispose()
    }
    catch { }
}
catch { }

exit 0
