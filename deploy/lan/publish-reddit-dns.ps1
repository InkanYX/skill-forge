param([switch]$DesktopWorkerOnly, [switch]$ReaderOnly, [switch]$BackupRedditSessions)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$previousBackend = $BackendRoot
$pointer = Join-Path $RuntimeRoot 'backend-release-root.txt'
$switched = $false
$workerStopped = $false
$idleCheck = if ($DesktopWorkerOnly) { 'check-browser-worker-idle.py' } else { 'check-idle.py' }
$redditPrincipal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $redditPrincipal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Administrator privileges are required to restart the deployed session-zero API.'
}

function Stop-RedditDesktopWorker {
    $pidPath = Join-Path $RuntimeRoot 'pids/monitor.pid'
    $workerId = [int](Get-Content -LiteralPath $pidPath -Raw).Trim()
    $processes = @(Get-CimInstance Win32_Process)
    $worker = $processes | Where-Object ProcessId -eq $workerId
    if ($worker -and ($worker.CommandLine -notlike '*-m app.monitor_worker*' -or
        [Math]::Abs(($worker.CreationDate - (Get-Item $pidPath).LastWriteTime).TotalSeconds) -gt 15)) {
        throw 'Desktop worker identity changed; no processes stopped.'
    }
    $redditTargets = @()
    if ($worker) { $redditTargets = @([int]$workerId) }
    for ($redditCursor=0; $redditCursor -lt $redditTargets.Count; $redditCursor++) {
        $redditParent = [int]$redditTargets[$redditCursor]
        $redditTargets += @($processes | Where-Object ParentProcessId -eq $redditParent | Select-Object -ExpandProperty ProcessId)
    }
    Stop-ScheduledTask -TaskName 'SkillForge-Monitor'
    foreach ($targetId in @($redditTargets | Sort-Object -Descending)) {
        Stop-Process -Id $targetId -Force -ErrorAction SilentlyContinue
    }
}

try {
    & $PythonExe (Join-Path $PSScriptRoot $idleCheck)
    if ($LASTEXITCODE -ne 0) { throw 'Business tasks active; no services stopped.' }
    if (-not (Test-Path (Join-Path $RuntimeRoot 'category-desktop-worker.enabled'))) {
        throw 'Expected category desktop worker is not enabled.'
    }
    $release = Join-Path $RuntimeRoot ('releases/reddit-dns-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    New-Item -ItemType Directory -Path $release | Out-Null
    $newBackend = Join-Path $release 'backend'
    Copy-Item -LiteralPath $previousBackend -Destination $newBackend -Recurse
    $redditFiles = if ($ReaderOnly) { @('reddit_browser.py') } else { @('monitor_network.py','reddit_browser.py','monitor_browser.py') }
    foreach ($name in $redditFiles) {
        $from = Join-Path $ProjectRoot ('backend/app/' + $name)
        $to = Join-Path $newBackend ('app/' + $name)
        Copy-Item -LiteralPath $from -Destination $to -Force
        if ((Get-FileHash $from).Hash -ne (Get-FileHash $to).Hash) { throw 'Release checksum mismatch.' }
    }
    $previousBackend | Set-Content (Join-Path $release 'previous-backend-root.txt') -Encoding UTF8
    & $PythonExe (Join-Path $PSScriptRoot 'verify-reddit-browser.py') $newBackend
    if ($LASTEXITCODE -ne 0) { throw 'Release import verification failed.' }
    & $PythonExe (Join-Path $PSScriptRoot $idleCheck)
    if ($LASTEXITCODE -ne 0) { throw 'Business tasks started; no services stopped.' }
    if ((Get-Content -LiteralPath $pointer -Raw).Trim() -ne $previousBackend) {
        throw 'Live backend changed during staging; no services stopped. Stage again from the new release.'
    }
    Stop-RedditDesktopWorker
    $workerStopped = $true
    if ($BackupRedditSessions) {
        $redditSessionRoot = Join-Path $env:SKILL_FORGE_DATA_DIR 'reddit-browser'
        if (Test-Path -LiteralPath $redditSessionRoot) {
            $redditBackup = Join-Path $RuntimeRoot ('backups/reddit-sessions-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
            New-Item -ItemType Directory -Path $redditBackup | Out-Null
            # Windows PowerShell Copy-Item cannot handle long Chromium cache
            # paths. Robocopy copies without deleting or changing the source.
            & robocopy.exe $redditSessionRoot (Join-Path $redditBackup 'reddit-browser') /E /COPY:DAT /R:0 /W:0 /NFL /NDL /NP /NJH /NJS | Out-Null
            if ($LASTEXITCODE -ge 8) { throw 'Dedicated Reddit session backup failed; current sessions were not changed.' }
            Write-Output 'Dedicated Reddit sessions backed up; existing sessions retained in place.'
        }
    }
    if (-not $DesktopWorkerOnly) { & (Join-Path $PSScriptRoot 'stop.ps1') -Component Api }
    $newBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
    $switched = $true
    if (-not $DesktopWorkerOnly) { Start-ScheduledTask -TaskName $ApiTaskName }
    Start-ScheduledTask -TaskName 'SkillForge-Monitor'
    $ready = $false
    for ($attempt=0; $attempt -lt 30; $attempt++) {
        try { if ((Invoke-RestMethod 'http://127.0.0.1:8000/api/health' -TimeoutSec 2).status -eq 'ok') { $ready=$true; break } } catch {}
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw 'API health check failed.' }
    Start-Sleep -Seconds 3
    if ((Get-ScheduledTask -TaskName 'SkillForge-Monitor').State -ne 'Running') { throw 'Desktop worker failed to start.' }
    $workerId = [int](Get-Content (Join-Path $RuntimeRoot 'pids/monitor.pid') -Raw).Trim()
    $worker = Get-CimInstance Win32_Process -Filter "ProcessId=$workerId"
    if (-not $worker -or $worker.SessionId -eq 0 -or $worker.CommandLine -notlike '*-m app.monitor_worker*') { throw 'Interactive desktop worker missing.' }
    Write-Output 'Published Reddit collector; API and desktop worker healthy. Frontend and database unchanged.'
} catch {
    $failure = $_.Exception.Message
    if ($switched) {
        try {
            Stop-RedditDesktopWorker
            if (-not $DesktopWorkerOnly) { & (Join-Path $PSScriptRoot 'stop.ps1') -Component Api }
            $previousBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
            if (-not $DesktopWorkerOnly) { Start-ScheduledTask -TaskName $ApiTaskName }
        } catch { $failure += ' Rollback requires inspection: ' + $_.Exception.Message }
    } else {
        if (-not $DesktopWorkerOnly) { Start-ScheduledTask -TaskName $ApiTaskName }
    }
    if ($workerStopped) { Start-ScheduledTask -TaskName 'SkillForge-Monitor' }
    throw $failure
}
