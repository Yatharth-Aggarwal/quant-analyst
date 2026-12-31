<#
.SYNOPSIS
  Runs Quant's nightly job and shows a Windows alert when it fails.
  Windows Task Scheduler starts it (scripts\install-nightly.ps1). It is safe to run by hand.

.PARAMETER TestAlert
  Only shows a sample alert, to check that alerts reach the screen.
#>
param([switch]$TestAlert)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
# After waking by itself, Windows sleeps again within two minutes unless a program holds it awake.
# The hold ends with this script. The screen may still turn off.
try {
    $power = Add-Type -Name Power -Namespace Nightowlery -PassThru -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint flags);'
    [void]$power::SetThreadExecutionState([uint32]2147483649)   # ES_CONTINUOUS + ES_SYSTEM_REQUIRED
}
catch { }
$dir = Join-Path $root 'data\logs\nightly'
New-Item -ItemType Directory -Force $dir | Out-Null
$log = Join-Path $dir ("nightly-{0:yyyy-MM}.log" -f (Get-Date))
$flag = Join-Path $dir 'alert-open.txt'
$statusFile = Join-Path $dir 'status.json'
$python = Join-Path $root '.venv\Scripts\python.exe'
$env:PATH += ';C:\Program Files\Docker\Docker\resources\bin'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONWARNINGS = 'ignore'

function Write-Log([string]$text) {
    Add-Content -Path $log -Encoding utf8 -Value ("{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $text)
}

function Show-Alert([string]$title, [string]$body, [switch]$Stay) {
    # The alert needs a registered name, or Windows labels it "Windows PowerShell".
    $app = 'Nightowlery.Quant'
    $key = "HKCU:\Software\Classes\AppUserModelId\$app"
    if (-not (Test-Path $key)) {
        New-Item -Path $key -Force | Out-Null
        New-ItemProperty -Path $key -Name DisplayName -Value 'Quant Analyst' | Out-Null
    }
    [void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
    [void][Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom, ContentType = WindowsRuntime]
    $esc = { param($s) [Security.SecurityElement]::Escape($s) }
    if ($body.Length -gt 300) { $body = $body.Substring(0, 297) + '...' }
    $scenario = if ($Stay) { ' scenario="reminder"' } else { '' }
    $link = ([Uri]$log).AbsoluteUri
    $doc = New-Object Windows.Data.Xml.Dom.XmlDocument
    $doc.LoadXml("<toast$scenario><visual><binding template=`"ToastGeneric`"><text>$(& $esc $title)</text>" +
        "<text>$(& $esc $body)</text></binding></visual><actions>" +
        "<action content=`"Open the log`" activationType=`"protocol`" arguments=`"$(& $esc $link)`"/>" +
        "<action content=`"Dismiss`" activationType=`"system`" arguments=`"dismiss`"/></actions></toast>")
    $toast = New-Object Windows.UI.Notifications.ToastNotification $doc
    [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show($toast)
}

# Company announcements (qa news) run beside the scores. Whatever happens in here, the scores and this
# script's result stay the same: errors are only logged, and a slow run is stopped after two minutes.
$newsLog = Join-Path $dir ("news-{0:yyyy-MM}.log" -f (Get-Date))
function Save-News([switch]$InBackground) {
    try {
        $what = if ($InBackground) { 'news --fetch-only' } else { 'news' }
        $p = Start-Process cmd.exe -WindowStyle Hidden -PassThru -ArgumentList '/c', "`"`"$python`" -m workers.cli $what >> `"$newsLog`" 2>&1`""
        if ($InBackground) { return }
        $null = $p.Handle
        if (-not $p.WaitForExit(120 * 1000)) {
            cmd /c "taskkill /T /F /PID $($p.Id) >nul 2>nul"
            Write-Log 'News: stopped after two minutes. The scores are not affected.'
        }
        elseif ($p.ExitCode -ne 0) {
            Write-Log "News: there was a problem (code $($p.ExitCode)), see $(Split-Path -Leaf $newsLog). The scores are not affected."
            # A lost day cannot be fetched later, so say it once a night when three days are missing.
            $now = Get-Date
            if ($p.ExitCode -eq 2 -and $now.Hour -eq 23 -and $now.Minute -ge 45) {
                Show-Alert 'Company news is not being saved' 'Nothing was saved for three days. The scores are not affected.'
            }
        }
    }
    catch { try { Write-Log "News: could not run. $_" } catch { } }
}

function Stop-WithAlert([string]$reason) {
    Write-Log "FAILED: $reason"
    Set-Content -Path $flag -Encoding utf8 -Value $reason
    try { Show-Alert "Quant's nightly run failed" "$reason It will try again at the next scheduled time." -Stay }
    catch { Write-Log "The alert could not be shown: $_" }
    Save-News      # the announcements can still be saved as a file without the database
    exit 1
}

function Test-Docker { cmd /c 'docker info >nul 2>nul'; return ($LASTEXITCODE -eq 0) }

if ($TestAlert) { Show-Alert 'Quant alert test' 'This is what you will see if a nightly run fails.' -Stay; exit 0 }

try {
    # Nothing new since the last good run: stop here, without starting Docker.
    cmd /c "`"$python`" -m workers.cli nightly --if-needed >nul 2>nul"
    if ($LASTEXITCODE -eq 3) { Write-Log 'Nothing to do.'; Save-News; exit 0 }

    Write-Log 'Started.'
    # After sleep the network needs a moment.
    $deadline = (Get-Date).AddMinutes(3)
    while ($true) {
        try { [void][Net.Dns]::GetHostAddresses('nsearchives.nseindia.com'); break } catch { }
        if ((Get-Date) -gt $deadline) { Stop-WithAlert 'There is no internet connection.' }
        Start-Sleep -Seconds 10
    }

    Save-News -InBackground      # does not wait: the feed empties at midnight, scoring may take long

    if (-not (Test-Docker)) {
        Write-Log 'Starting Docker Desktop.'
        Start-Process 'C:\Program Files\Docker\Docker\Docker Desktop.exe'
        $deadline = (Get-Date).AddMinutes(6)
        while (-not (Test-Docker)) {
            if ((Get-Date) -gt $deadline) { Stop-WithAlert 'Docker Desktop did not start, so the database is off.' }
            Start-Sleep -Seconds 10
        }
    }
    cmd /c "docker compose up -d --wait db >> `"$log`" 2>&1"
    if ($LASTEXITCODE -ne 0) { Stop-WithAlert 'The database did not start.' }

    $started = Get-Date
    $job = Start-Process cmd.exe -WindowStyle Hidden -PassThru -ArgumentList '/c', "`"`"$python`" -m workers.cli nightly >> `"$log`" 2>&1`""
    $null = $job.Handle   # keeps the exit code readable after the process ends
    if (-not $job.WaitForExit(150 * 60 * 1000)) {
        cmd /c "taskkill /T /F /PID $($job.Id) >nul 2>nul"
        Stop-WithAlert 'It was still running after two and a half hours and was stopped.'
    }
    $fresh = (Test-Path $statusFile) -and ((Get-Item $statusFile).LastWriteTime -ge $started)
    if (-not $fresh) { Stop-WithAlert 'It stopped before it finished. The log has the details.' }
    $status = Get-Content $statusFile -Raw -Encoding utf8 | ConvertFrom-Json
    if (-not $status.ok) { Stop-WithAlert ($status.problems -join ' ') }

    Write-Log ("Finished. Scored through {0}. {1}" -f $status.scored_through, ($status.notes -join ' '))
    if (Test-Path $flag) {
        Remove-Item $flag -Confirm:$false
        Show-Alert 'Quant is working again' "Scores are up to date through $($status.scored_through)."
    }
    Save-News
    exit 0
}
catch { Stop-WithAlert "Unexpected error: $($_.Exception.Message)." }
