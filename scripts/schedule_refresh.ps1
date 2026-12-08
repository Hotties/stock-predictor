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

# Trigger times come from config/settings.toml (morning = prediction_open_time + 10 min, evening = data_final_time + 5 min).
Push-Location $root
try { $timeLines = & $python -m app.jobs.schedule_times } finally { Pop-Location }
if ($LASTEXITCODE -ne 0) { throw "Could not read schedule times from settings (exit code $LASTEXITCODE)" }
$morningAt = ($timeLines | Where-Object { $_ -like "morning=*" }) -replace "morning=", ""
$eveningAt = ($timeLines | Where-Object { $_ -like "evening=*" }) -replace "evening=", ""
if ($morningAt -notmatch '^\d\d:\d\d$' -or $eveningAt -notmatch '^\d\d:\d\d$') { throw "Unexpected schedule times: $timeLines" }

$weekdays = "Monday","Tuesday","Wednesday","Thursday","Friday"
$morning  = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $weekdays -At $morningAt   # creates today's prediction (window opens at prediction_open_time)
$evening  = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $weekdays -At $eveningAt   # loads today's final close (data_final_time) and fills actuals
$logon    = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME                # PC turned on late: catch up
$logon.Delay = "PT3M"

$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 3)
if ($WakeToRun) { $settings.WakeToRun = $true }

$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($morning, $evening, $logon) `
    -Settings $settings -Principal $principal -Force | Out-Null

Write-Host "Registered task: $TaskName"
Write-Host "  triggers : Mon-Fri $morningAt, Mon-Fri $eveningAt, and 3 minutes after logon"
Write-Host "  command  : $python -m app.jobs.run_refresh"
Write-Host "  log      : $log"
Write-Host "Test now   : Start-ScheduledTask -TaskName $TaskName"
