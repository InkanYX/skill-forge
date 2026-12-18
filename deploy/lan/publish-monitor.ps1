$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$statusPath = Join-Path $ProjectRoot '.cache\monitor-publish-status.json'
$build = Join-Path $ProjectRoot '.cache\monitor-lan-build'
$destination = Join-Path $ProjectRoot 'frontend\dist'
$previousBackend = $BackendRoot
$pointer = Join-Path $RuntimeRoot 'backend-release-root.txt'
$phase = 'preflight'; $switched = $false; $frontendBackup = $null; $monitorRegistered = $false
function Save-Status([string]$state, [string]$message) {
    @{state=$state;phase=$phase;message=$message;at=(Get-Date).ToString('o');url=$PublicUrl} | ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
}
try {
    Save-Status 'running' 'Checking idle state and reviewed build.'
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator privileges required.' }
    if (Get-ScheduledTask -TaskName 'SkillForge-Monitor' -ErrorAction SilentlyContinue) { throw 'Monitor task already exists; inspect before replacing.' }
    $index = Get-Content -LiteralPath (Join-Path $build 'index.html') -Raw
    $assets = @([regex]::Matches($index, '/assets/([^"'']+\.(?:js|css))') | ForEach-Object {$_.Groups[1].Value})
    if ($assets.Count -lt 2) { throw 'Frontend build incomplete.' }
    & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
    if ($LASTEXITCODE -ne 0) { throw 'Active business jobs; no services stopped.' }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) { throw 'Model keys unavailable.' }
    $phase = 'stage'
    $release = Join-Path $RuntimeRoot ('releases\monitor-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    $newBackend = Join-Path $release 'backend'
    New-Item -ItemType Directory -Path $release | Out-Null
    Copy-Item -LiteralPath $previousBackend -Destination $newBackend -Recurse
    foreach ($relative in @('app\main.py','app\competitor_monitor.py','app\competitor_monitor_models.py','app\monitor_collector.py','app\monitor_engine.py','app\monitor_images.py','app\monitor_prices.py','app\monitor_worker.py','migrations\env.py','migrations\versions\0037_competitor_monitor.py','pyproject.toml','uv.lock')) {
        $from = Join-Path (Join-Path $ProjectRoot 'backend') $relative
        $to = Join-Path $newBackend $relative
        Copy-Item -LiteralPath $from -Destination $to -Force
        if ((Get-FileHash -LiteralPath $from).Hash -ne (Get-FileHash -LiteralPath $to).Hash) { throw 'Backend copy mismatch.' }
    }
    $rollbackBackend = Join-Path $release 'rollback-backend'
    Copy-Item -LiteralPath $previousBackend -Destination $rollbackBackend -Recurse
    Copy-Item -LiteralPath (Join-Path $newBackend 'migrations\versions\0037_competitor_monitor.py') -Destination (Join-Path $rollbackBackend 'migrations\versions\0037_competitor_monitor.py')
    $phase = 'backup-migrate-restart'
    Save-Status 'running' 'Backing up data and keys, applying additive migration and restarting API.'
    $newBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
    $switched = $true
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Backend update failed.' }
    $phase = 'verify-api'
    $ready = $false
    for ($attempt=0; $attempt -lt 120; $attempt++) {
        try { if ((Invoke-RestMethod -Uri "$PublicUrl/api/health" -TimeoutSec 3).status -eq 'ok') { $ready=$true; break } } catch {}
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw 'API health check failed.' }
    $schema = Invoke-RestMethod -Uri ("http://127.0.0.1:{0}/openapi.json" -f $Settings.ApiPort) -TimeoutSec 20
    if (-not $schema.paths.'/api/competitor-monitor/runs/{identifier}/verification') { throw 'Monitor verification API missing.' }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) { throw 'Saved model keys failed verification.' }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-monitor.py') $newBackend
    if ($LASTEXITCODE -ne 0) { throw 'Monitor schema verification failed.' }
    $phase = 'interactive-worker'
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + (Join-Path $PSScriptRoot 'run-monitor-worker.ps1') + '"') -WorkingDirectory $ProjectRoot
    $taskPrincipal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Limited
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
    $taskSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RestartCount 20 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName 'SkillForge-Monitor' -Action $action -Principal $taskPrincipal -Trigger $trigger -Settings $taskSettings | Out-Null
    $monitorRegistered = $true
    Start-ScheduledTask -TaskName 'SkillForge-Monitor'
    Start-Sleep -Seconds 6
    if ((Get-ScheduledTask -TaskName 'SkillForge-Monitor').State -ne 'Running') { throw 'Interactive monitor worker did not start.' }
    $monitorPid = [int](Get-Content -LiteralPath (Join-Path $RuntimeRoot 'pids\monitor.pid') -Raw)
    $monitorProcess = Get-CimInstance Win32_Process -Filter "ProcessId=$monitorPid"
    if (-not $monitorProcess -or $monitorProcess.CommandLine -notlike '*app.monitor_worker*' -or $monitorProcess.SessionId -eq 0) { throw 'Monitor worker is not in an interactive desktop session.' }
    $phase = 'frontend'
    Save-Status 'running' 'Publishing verified frontend assets; index last.'
    $frontendBackup = Join-Path $RuntimeRoot ('backups\frontend-before-monitor-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.zip')
    Compress-Archive -Path (Join-Path $destination '*') -DestinationPath $frontendBackup
    Get-ChildItem -LiteralPath (Join-Path $build 'assets') -File | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $destination 'assets') -Force }
    Get-ChildItem -LiteralPath $build -File | Where-Object Name -ne 'index.html' | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $destination -Force }
    Copy-Item -LiteralPath (Join-Path $build 'index.html') -Destination (Join-Path $destination 'index.html') -Force
    $phase = 'live-verification'
    $live = (Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/" -TimeoutSec 15).Content
    foreach ($asset in $assets) {
        if (-not $live.Contains($asset)) { throw 'LAN frontend release mismatch.' }
        $response = Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/assets/$asset" -TimeoutSec 20
        if ($response.StatusCode -ne 200) { throw 'Published asset unavailable.' }
        if ((Get-FileHash -LiteralPath (Join-Path $build "assets\$asset")).Hash -ne (Get-FileHash -LiteralPath (Join-Path $destination "assets\$asset")).Hash) { throw 'Asset hash mismatch.' }
        if ($asset.EndsWith('.js') -and -not $response.Content.Contains('/competitor-monitor')) { throw 'Monitor UI missing.' }
    }
    if ((Invoke-RestMethod -Uri "$PublicUrl/api/health" -TimeoutSec 15).status -ne 'ok') { throw 'Final health verification failed.' }
    $phase = 'complete'
    Save-Status 'complete' 'Competitor monitoring published. Data and model keys preserved; interactive Chrome worker running.'
} catch {
    $failure = $_.Exception.Message
    try {
        if ($monitorRegistered) { Stop-ScheduledTask -TaskName 'SkillForge-Monitor'; Unregister-ScheduledTask -TaskName 'SkillForge-Monitor' -Confirm:$false }
        if ($switched) {
            & (Join-Path $PSScriptRoot 'stop.ps1') -Component Api
            $rollbackBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
            Start-ScheduledTask -TaskName $ApiTaskName
            if ($frontendBackup) { Expand-Archive -LiteralPath $frontendBackup -DestinationPath $destination -Force }
        }
    } catch { $failure += ' Rollback needs inspection: ' + $_.Exception.Message }
    Save-Status 'failed' $failure
    Write-Error $failure
    exit 1
}
