$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$stage = Join-Path $ProjectRoot '.cache/monitor-related-release'
$statusPath = Join-Path $ProjectRoot '.cache/monitor-related-publish-status.json'
$previousBackend = $BackendRoot
$pointer = Join-Path $RuntimeRoot 'backend-release-root.txt'
$frontend = Join-Path $ProjectRoot 'frontend/dist'
$switched = $false
$frontendSwitched = $false
$monitorStopped = $false
function Save-Status([string]$state, [string]$message) {
    @{state=$state;message=$message;at=(Get-Date).ToString('o');url=$PublicUrl} | ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
}
function Stop-Monitor {
    & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
    if ($LASTEXITCODE -ne 0) {throw 'Business tasks active; monitor stop cancelled.'}
    $pidPath = Join-Path $RuntimeRoot 'pids/monitor.pid'
    $monitorId = [int](Get-Content -LiteralPath $pidPath -Raw).Trim()
    $process = Get-CimInstance Win32_Process -Filter "ProcessId=$monitorId"
    if (-not $process -or $process.Name -ne 'python.exe' -or $process.CommandLine -notlike '*-m app.monitor_worker*' -or $process.SessionId -eq 0) {throw 'Monitor process identity mismatch.'}
    if ([Math]::Abs(($process.CreationDate - (Get-Item -LiteralPath $pidPath).LastWriteTime).TotalSeconds) -gt 15) {throw 'Monitor PID is stale.'}
    $processes = @(Get-CimInstance Win32_Process)
    $targets = @($monitorId)
    for ($index=0; $index -lt $targets.Count; $index++) {
        $parentId = $targets[$index]
        $targets += @($processes | Where-Object {$_.ParentProcessId -eq $parentId} | Select-Object -ExpandProperty ProcessId)
    }
    Stop-ScheduledTask -TaskName 'SkillForge-Monitor'
    foreach ($targetId in @($targets | Sort-Object -Descending)) {Stop-Process -Id $targetId -Force -ErrorAction SilentlyContinue}
}
try {
    Save-Status 'preflight' 'Checking related-link release and idle tasks.'
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {throw 'Administrator privileges required.'}
    if ($previousBackend -ne (Get-Content (Join-Path $stage 'baseline-backend.txt') -Raw).Trim()) {throw 'Backend baseline changed.'}
    if ((Get-FileHash (Join-Path $frontend 'index.html')).Hash -ne (Get-FileHash (Join-Path $stage 'baseline-index.html')).Hash) {throw 'Frontend baseline changed.'}
    & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
    if ($LASTEXITCODE -ne 0) {throw 'Business tasks active; services unchanged.'}
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) {throw 'Saved model configuration verification failed.'}
    $release = Join-Path $RuntimeRoot ('releases/monitor-related-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    New-Item -ItemType Directory -Path $release | Out-Null
    $newBackend = Join-Path $release 'backend'
    Copy-Item -LiteralPath $previousBackend -Destination $newBackend -Recurse
    $previousBackend | Set-Content (Join-Path $release 'previous-backend-root.txt') -Encoding UTF8
    foreach ($name in @('main.py','competitor_monitor.py','monitor_collector.py','monitor_discovery.py','monitor_related.py','monitor_product_profile.py')) {
        $source = Join-Path $stage "backend/app/$name"
        $destination = Join-Path $newBackend "app/$name"
        Copy-Item -LiteralPath $source -Destination $destination -Force
        if ((Get-FileHash $source).Hash -ne (Get-FileHash $destination).Hash) {throw 'Backend copy mismatch.'}
    }
    if ((Get-FileHash (Join-Path $previousBackend 'app/creation_materials.py')).Hash -ne (Get-FileHash (Join-Path $newBackend 'app/creation_materials.py')).Hash -or
        (Get-FileHash (Join-Path $previousBackend 'app/creation_projects.py')).Hash -ne (Get-FileHash (Join-Path $newBackend 'app/creation_projects.py')).Hash) {throw 'Upload settings changed unexpectedly.'}
    Save-Status 'updating' 'Backing up data, restarting API and dedicated monitor worker.'
    Stop-Monitor
    $monitorStopped = $true
    $newBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
    $switched = $true
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
    if ($LASTEXITCODE -ne 0) {throw 'Backend update failed.'}
    $ready = $false
    for ($attempt=0; $attempt -lt 60; $attempt++) {
        try {if ((Invoke-RestMethod "$PublicUrl/api/health" -TimeoutSec 2).status -eq 'ok') {$ready=$true;break}} catch {}
        Start-Sleep -Seconds 1
    }
    if (-not $ready) {throw 'Backend health check failed.'}
    $schema = Invoke-RestMethod ("http://127.0.0.1:{0}/openapi.json" -f $Settings.ApiPort) -TimeoutSec 15
    if (-not $schema.paths.'/api/competitor-monitor/discoveries/related' -or -not $schema.paths.'/api/competitor-monitor/discoveries/{identifier}/evidence') {throw 'Related-link API missing.'}
    Start-ScheduledTask -TaskName 'SkillForge-Monitor'
    Start-Sleep -Seconds 6
    if ((Get-ScheduledTask -TaskName 'SkillForge-Monitor').State -ne 'Running') {throw 'Monitor worker did not start.'}
    $monitorId = [int](Get-Content (Join-Path $RuntimeRoot 'pids/monitor.pid') -Raw).Trim()
    $process = Get-CimInstance Win32_Process -Filter "ProcessId=$monitorId"
    if (-not $process -or $process.CommandLine -notlike '*-m app.monitor_worker*' -or $process.SessionId -eq 0) {throw 'Monitor worker identity check failed.'}
    $monitorStopped = $false
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) {throw 'Saved model configuration check failed.'}
    Save-Status 'publishing' 'Publishing related-link UI and checking live assets.'
    Get-ChildItem (Join-Path $stage 'dist/assets') -File | ForEach-Object {Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $frontend 'assets') -Force}
    $frontendSwitched = $true
    Copy-Item -LiteralPath (Join-Path $stage 'dist/index.html') -Destination (Join-Path $frontend 'index.html') -Force
    $live = (Invoke-WebRequest -UseBasicParsing "$PublicUrl/" -TimeoutSec 15).Content
    $index = Get-Content (Join-Path $stage 'dist/index.html') -Raw
    foreach($match in [regex]::Matches($index, '/assets/([^"'']+\.(?:js|css))')) {
        $asset = $match.Groups[1].Value
        if (-not $live.Contains($asset) -or (Invoke-WebRequest -UseBasicParsing "$PublicUrl/assets/$asset" -TimeoutSec 15).StatusCode -ne 200) {throw 'Frontend verification failed.'}
        if ((Get-FileHash (Join-Path $stage "dist/assets/$asset")).Hash -ne (Get-FileHash (Join-Path $frontend "assets/$asset")).Hash) {throw 'Frontend hash mismatch.'}
    }
    if ((Invoke-RestMethod "$PublicUrl/api/health" -TimeoutSec 10).status -ne 'ok') {throw 'Final health check failed.'}
    Save-Status 'complete' 'Related-link detection published; API, monitor worker and UI verified. MPO/JPG and 200MB/500MB upload limits preserved.'
} catch {
    $failure = $_.Exception.Message
    if ($frontendSwitched) {Copy-Item -LiteralPath (Join-Path $stage 'baseline-index.html') -Destination (Join-Path $frontend 'index.html') -Force}
    try {
        if ($switched) {
            if (-not $monitorStopped) {Stop-Monitor; $monitorStopped=$true}
            & (Join-Path $PSScriptRoot 'stop.ps1') -Component Api
            $previousBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
            Start-ScheduledTask -TaskName $ApiTaskName
        }
        if ($monitorStopped) {Start-ScheduledTask -TaskName 'SkillForge-Monitor'}
    } catch {$failure += ' Rollback needs inspection: ' + $_.Exception.Message}
    Save-Status 'failed' $failure
    Write-Error $failure
    exit 1
}
