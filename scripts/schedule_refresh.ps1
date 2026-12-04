# Registers (or removes) a Windows Task Scheduler job that runs the daily refresh.
#   Register : powershell -ExecutionPolicy Bypass -File scripts\schedule_refresh.ps1
#   Wake PC  : ... -File scripts\schedule_refresh.ps1 -WakeToRun
#   Remove   : ... -File scripts\schedule_refresh.ps1 -Remove
# Run it from any folder; paths are derived from this file's location.
# This file is ASCII only on purpose (Windows PowerShell 5.1 misreads UTF-8 without BOM).
param(
    [switch]$Remove,
    [switch]$WakeToRun,
    [string]$TaskName = "StockPredictorRefresh"
)
$ErrorActionPreference = "Stop"

if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Removed task: $TaskName"
    return
}

$root   = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root "venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "Python not found: $python (create the venv first)" }

$logDir = Join-Path $root "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir "refresh.log"

# cmd.exe handles the redirect; PYTHONUTF8=1 makes the log UTF-8 (no space before && on purpose).
$cmdArgs = '/c "set PYTHONUTF8=1&& "{0}" -m app.jobs.run_refresh >> "{1}" 2>&1"' -f $python, $log
$action  = New-ScheduledTaskAction -Execute "cmd.exe" -Argument $cmdArgs -WorkingDirectory $root

$weekdays = "Monday","Tuesday","Wednesday","Thursday","Friday"
$morning  = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $weekdays -At "07:10"   # creates today's prediction (window 07:00-16:30)
$evening  = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $weekdays -At "20:15"   # loads today's final close (data settles ~20:00) and fills actuals
$logon    = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME                # PC turned on late: catch up
$logon.Delay = "PT3M"

$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 3)
if ($WakeToRun) { $settings.WakeToRun = $true }

$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($morning, $evening, $logon) `
    -Settings $settings -Principal $principal -Force | Out-Null

Write-Host "Registered task: $TaskName"
Write-Host "  triggers : Mon-Fri 07:10, Mon-Fri 20:15, and 3 minutes after logon"
Write-Host "  command  : $python -m app.jobs.run_refresh"
Write-Host "  log      : $log"
Write-Host "Test now   : Start-ScheduledTask -TaskName $TaskName"
