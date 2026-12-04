# Stops and removes the scheduled task "Logs RCA". Run as administrator.
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
New-Item -ItemType File -Force -Path (Join-Path $root 'data\work\logs_rca.stop') | Out-Null
Stop-ScheduledTask -TaskName 'Logs RCA' -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName 'Logs RCA' -Confirm:$false -ErrorAction SilentlyContinue
Write-Host 'Scheduled task "Logs RCA" removed.'
