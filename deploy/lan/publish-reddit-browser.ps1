param(
    [string]$StageName = 'reddit-browser-release-20261217',
    [ValidateSet('reddit-browser','report-template')][string]$ReleaseKind = 'reddit-browser'
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$stage = Join-Path $ProjectRoot ('.cache/' + $StageName)
$statusPath = Join-Path $stage 'publish-status.json'
$pointer = Join-Path $RuntimeRoot 'backend-release-root.txt'
$modeFile = Join-Path $RuntimeRoot 'category-desktop-worker.enabled'
$previousMode = Test-Path $modeFile
$previousBackend = $BackendRoot
$destination = Join-Path $ProjectRoot 'frontend/dist'
$switched = $false
$desktopStopped = $false
$frontendBackup = $null
function Save-Status([string]$state, [string]$message) {
    @{state=$state;message=$message;at=(Get-Date).ToString('o');url=$PublicUrl} | ConvertTo-Json | Set-Content $statusPath -Encoding UTF8
}
function Stop-DesktopWorker {
    $pidPath = Join-Path $RuntimeRoot 'pids/monitor.pid'
    if (-not (Test-Path $pidPath)) { throw 'Monitor PID missing; no processes stopped.' }
    $workerId = [int](Get-Content $pidPath -Raw).Trim()
    $processes = @(Get-CimInstance Win32_Process)
    $workerProcess = $processes | Where-Object ProcessId -eq $workerId
    if ($workerProcess) {
        if ($workerProcess.CommandLine -notlike '*-m app.monitor_worker*' -or
            [Math]::Abs(($workerProcess.CreationDate - (Get-Item $pidPath).LastWriteTime).TotalSeconds) -gt 15) {
            throw 'Monitor process identity changed; no processes stopped.'
        }
        $targets = @($workerId)
        for ($index=0; $index -lt $targets.Count; $index++) {
            $parentId = $targets[$index]
            $targets += @($processes | Where-Object ParentProcessId -eq $parentId | Select-Object -ExpandProperty ProcessId)
        }
    } else { $targets = @() }
    Stop-ScheduledTask -TaskName 'SkillForge-Monitor'
    foreach ($targetId in @($targets | Sort-Object -Descending)) {
        Stop-Process -Id $targetId -Force -ErrorAction SilentlyContinue
    }
}
try {
    Save-Status 'preflight' 'Checking release, desktop task and idle state.'
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator privileges required.' }
    if ($BackendRoot -ne (Get-Content (Join-Path $stage 'baseline-backend.txt') -Raw).Trim()) { throw 'Backend baseline changed.' }
    if ((Get-FileHash (Join-Path $destination 'index.html')).Hash -ne (Get-FileHash (Join-Path $stage 'baseline-index.html')).Hash) { throw 'Frontend baseline changed.' }
    if (-not (Test-Path (Join-Path $stage 'dist/index.html'))) { throw 'Staged frontend build missing.' }
    $task = Get-ScheduledTask -TaskName 'SkillForge-Monitor'
    if ([string]$task.Principal.LogonType -ne 'Interactive') { throw 'Monitor must run in the logged-in desktop session.' }
    & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
    if ($LASTEXITCODE -ne 0) { throw 'Active business tasks; no services stopped.' }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) { throw 'Saved model configuration verification failed.' }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-reddit-browser.py') (Join-Path $stage 'backend')
    if ($LASTEXITCODE -ne 0) { throw 'Staged Reddit verification failed.' }
    if ($ReleaseKind -eq 'report-template') {
        & $PythonExe (Join-Path $PSScriptRoot 'verify-report-template.py') (Join-Path $stage 'backend')
        if ($LASTEXITCODE -ne 0) { throw 'Staged report template verification failed.' }
    }
    $release = Join-Path $RuntimeRoot ('releases/' + $ReleaseKind + '-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    New-Item -ItemType Directory $release | Out-Null
    $newBackend = Join-Path $release 'backend'
    Copy-Item -LiteralPath (Join-Path $stage 'backend') -Destination $newBackend -Recurse
    $previousBackend | Set-Content (Join-Path $release 'previous-backend-root.txt') -Encoding UTF8
    $frontendBackup = Join-Path $RuntimeRoot ('backups/frontend-before-' + $ReleaseKind + '-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.zip')
    Compress-Archive -Path (Join-Path $destination '*') -DestinationPath $frontendBackup
    Save-Status 'updating' 'Stopping idle desktop worker, backing up data and restarting API.'
    Stop-DesktopWorker
    $desktopStopped = $true
    $newBackend | Set-Content $pointer -Encoding UTF8
    $switched = $true
    New-Item -ItemType File -Path $modeFile -Force | Out-Null
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Backend update failed.' }
    $ready = $false
    # Startup refreshes existing team snapshots before accepting HTTP. Larger
    # installations can exceed 45 seconds without an application failure.
    for ($attempt=0; $attempt -lt 180; $attempt++) {
        try { if ((Invoke-RestMethod "$PublicUrl/api/health" -TimeoutSec 2).status -eq 'ok') { $ready=$true; break } } catch {}
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw 'Backend health verification failed.' }
    Start-ScheduledTask -TaskName 'SkillForge-Monitor'
    Start-Sleep -Seconds 6
    if ((Get-ScheduledTask -TaskName 'SkillForge-Monitor').State -ne 'Running') { throw 'Desktop worker task did not start.' }
    $workerId = [int](Get-Content (Join-Path $RuntimeRoot 'pids/monitor.pid') -Raw).Trim()
    $workerProcess = Get-CimInstance Win32_Process -Filter "ProcessId=$workerId"
    if (-not $workerProcess -or $workerProcess.CommandLine -notlike '*-m app.monitor_worker*' -or $workerProcess.SessionId -eq 0) { throw 'Desktop worker is not in an interactive session.' }
    $log = (Get-Content (Join-Path $RuntimeRoot 'logs/monitor.err.log') -Tail 20) -join "`n"
    if (-not $log.Contains('Interactive category research worker started (Reddit: DrissionPage).')) { throw 'Category desktop worker startup not confirmed.' }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) { throw 'Saved model configuration changed.' }
    Get-ChildItem (Join-Path $stage 'dist/assets') -File | ForEach-Object { Copy-Item $_.FullName (Join-Path $destination 'assets') -Force }
    Copy-Item (Join-Path $stage 'dist/index.html') (Join-Path $destination 'index.html') -Force
    $live = (Invoke-WebRequest -UseBasicParsing "$PublicUrl/" -TimeoutSec 15).Content
    foreach ($match in [regex]::Matches((Get-Content (Join-Path $stage 'dist/index.html') -Raw), '/assets/([^"'']+\.(?:js|css))')) {
        $asset = $match.Groups[1].Value
        if (-not $live.Contains($asset) -or (Invoke-WebRequest -UseBasicParsing "$PublicUrl/assets/$asset" -TimeoutSec 15).StatusCode -ne 200) { throw 'Published frontend asset unavailable.' }
        if ((Get-FileHash (Join-Path $stage "dist/assets/$asset")).Hash -ne (Get-FileHash (Join-Path $destination "assets/$asset")).Hash) { throw 'Frontend checksum mismatch.' }
    }
    if ($ReleaseKind -eq 'report-template') {
        & $PythonExe (Join-Path $PSScriptRoot 'verify-report-template.py') $newBackend
        if ($LASTEXITCODE -ne 0) { throw 'Published report template verification failed.' }
        Save-Status 'complete' 'Reference market report v3 published; desktop worker, model configuration and frontend verified.'
    } else {
        Save-Status 'complete' 'Reddit uses the Walmart DrissionPage tool and interactive desktop worker; saved configuration verified.'
    }
} catch {
    $failure = $_.Exception.Message
    if ($switched) {
        try {
            Stop-DesktopWorker
            & (Join-Path $PSScriptRoot 'stop.ps1') -Component Api
            $previousBackend | Set-Content $pointer -Encoding UTF8
            if (-not $previousMode -and (Test-Path $modeFile)) { Remove-Item -LiteralPath $modeFile }
            if ($frontendBackup) { Expand-Archive -LiteralPath $frontendBackup -DestinationPath $destination -Force }
            Start-ScheduledTask -TaskName $ApiTaskName
        } catch { $failure += ' Rollback needs inspection: ' + $_.Exception.Message }
    }
    if ($desktopStopped) { Start-ScheduledTask -TaskName 'SkillForge-Monitor' }
    Save-Status 'failed' $failure
    Write-Error $failure
    exit 1
}
