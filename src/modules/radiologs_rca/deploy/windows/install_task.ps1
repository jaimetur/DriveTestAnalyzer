# Registers the scheduled task "RadioLogs RCA": it starts the watch when the computer starts and restarts it if it stops.
# The schedule itself (watch every N minutes, nightly) is read from radiologs_rca_settings.json. Run as administrator.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$cli = Join-Path $root 'RadioLogsRCA_cli.exe'
if (Test-Path $cli) {
    $action = New-ScheduledTaskAction -Execute $cli -Argument 'run --watch' -WorkingDirectory $root
} else {
    $python = Join-Path $root '.venv\Scripts\python.exe'
    $runner = Join-Path $root 'radiologs_rca_runner\radiologs_rca_run.py'
    $action = New-ScheduledTaskAction -Execute $python -Argument "`"$runner`" --watch" -WorkingDirectory $root
}
$trigger = New-ScheduledTaskTrigger -AtStartup
$settings = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 5) -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable -AllowStartIfOnBatteries
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
Register-ScheduledTask -TaskName 'RadioLogs RCA' -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskName 'RadioLogs RCA'
Write-Host 'Scheduled task "RadioLogs RCA" installed and started.'
