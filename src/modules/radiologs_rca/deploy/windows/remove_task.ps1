# Stops and removes the scheduled task "RadioLogs RCA". Run as administrator.
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
New-Item -ItemType File -Force -Path (Join-Path $root 'data\work\radiologs_rca.stop') | Out-Null
Stop-ScheduledTask -TaskName 'RadioLogs RCA' -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName 'RadioLogs RCA' -Confirm:$false -ErrorAction SilentlyContinue
Write-Host 'Scheduled task "RadioLogs RCA" removed.'
