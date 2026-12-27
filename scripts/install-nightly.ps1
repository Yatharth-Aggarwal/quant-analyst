<#
.SYNOPSIS
  Adds the "Quant nightly run" task to Windows Task Scheduler for the signed-in user (no admin rights).
  Run it again after moving the project folder. Use -Remove to take the task away.
#>
param([switch]$Remove)
$ErrorActionPreference = 'Stop'
$name = 'Quant nightly run'
if ($Remove) { Unregister-ScheduledTask -TaskName $name -Confirm:$false; Write-Host 'Removed.'; return }

$script = Join-Path $PSScriptRoot 'nightly.ps1'
# conhost --headless keeps a black window from flashing up.
$action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\conhost.exe" -WorkingDirectory (Split-Path -Parent $PSScriptRoot) `
    -Argument "--headless powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$script`""
# NSE publishes the day's prices by early evening, so 23:00 already has them. 00:15 is a spare try. Every one
# of these is before the next 09:15 market open, so each session is scored on time. Later runs stop at once when an earlier one did the work.
$triggers = '23:00', '23:25', '23:50', '00:15' | ForEach-Object { New-ScheduledTaskTrigger -Daily -At $_ }
# StartWhenAvailable runs a missed time as soon as the laptop is on again.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 3)
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $name -Action $action -Trigger $triggers -Settings $settings -Principal $principal -Force `
    -Description 'Loads the day''s NSE prices, scores every tracked model and shows an alert if that fails.' | Out-Null
Get-ScheduledTask -TaskName $name | Get-ScheduledTaskInfo | Select-Object TaskName, NextRunTime
