param(
    [ValidatePattern('^[A-Za-z0-9-]+$')][string]$StageName = 'monitor-team-release',
    [switch]$CollectorOnly,
    [switch]$DiscoverySearch,
    [switch]$ResearchRecords,
    [switch]$ScheduleReadiness,
    [switch]$DiscoveryPagination,
    [switch]$MaterialUploadLimit,
    [switch]$MarketInsightsReport,
    [switch]$MarketCompetitors,
    [switch]$KeywordTraffic,
    [switch]$AdminImpersonation
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$stage = Join-Path $ProjectRoot ('.cache\' + $StageName)
$build = Join-Path $stage 'dist'
$destination = Join-Path $ProjectRoot 'frontend\dist'
$pointer = Join-Path $RuntimeRoot 'backend-release-root.txt'
$previousBackend = $BackendRoot
$statusPath = Join-Path $ProjectRoot ('.cache\' + $(if ($StageName -eq 'monitor-team-release') { 'monitor-team' } else { $StageName }) + '-publish-status.json')
$switched = $false
$workerStopped = $false
$frontendBackup = $null
function Save-Status([string]$state, [string]$message) {
    @{state=$state;message=$message;at=(Get-Date).ToString('o');url=$PublicUrl} | ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
}
function Stop-Monitor {
    $pidPath = Join-Path $RuntimeRoot 'pids\monitor.pid'
    $workerId = [int](Get-Content -LiteralPath $pidPath -Raw).Trim()
    $workerProcess = Get-CimInstance Win32_Process -Filter "ProcessId=$workerId"
    if ($workerProcess -and ($workerProcess.Name -ne 'python.exe' -or $workerProcess.CommandLine -notlike '*app.monitor_worker*')) { throw 'Monitor process identity mismatch.' }
    Stop-ScheduledTask -TaskName 'SkillForge-Monitor'
    if ($workerProcess) { Stop-Process -Id $workerId -Force -ErrorAction SilentlyContinue }
}
try {
    Save-Status 'running' 'Checking deployment baseline and idle business tasks.'
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator privileges required.' }
    if ($MarketCompetitors -or $KeywordTraffic -or $AdminImpersonation) {
        $expectedBackend = (Get-Content -LiteralPath (Join-Path $stage 'baseline-backend-root.txt') -Raw).Trim()
        if ($expectedBackend -ne $previousBackend) { throw 'Production backend changed; restage first.' }
    }
    $baseline = Get-Content -LiteralPath (Join-Path $stage 'baseline-dist\index.html') -Raw
    $live = (Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/" -TimeoutSec 15).Content
    $baselineAssets = @([regex]::Matches($baseline, '/assets/([^"'']+\.(?:js|css))') | ForEach-Object { $_.Groups[1].Value })
    if ($baselineAssets.Count -lt 2) { throw 'Missing baseline assets.' }
    foreach ($asset in $baselineAssets) {
        if (-not $live.Contains($asset) -or (Get-FileHash (Join-Path $stage "baseline-dist\assets\$asset")).Hash -ne (Get-FileHash (Join-Path $destination "assets\$asset")).Hash) { throw 'Production frontend changed; restage first.' }
    }
    $index = Get-Content -LiteralPath (Join-Path $build 'index.html') -Raw
    $assets = @([regex]::Matches($index, '/assets/([^"'']+\.(?:js|css))') | ForEach-Object { $_.Groups[1].Value })
    if ($assets.Count -lt 2) { throw 'Incomplete frontend build.' }
    & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
    if ($LASTEXITCODE -ne 0) { throw 'Business tasks active; no services stopped.' }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) { throw 'Saved model configuration unavailable.' }
    $release = Join-Path $RuntimeRoot ('releases\monitor-signals-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    $newBackend = Join-Path $release 'backend'
    $rollbackBackend = Join-Path $release 'rollback-backend'
    New-Item -ItemType Directory -Path $release | Out-Null
    Copy-Item -LiteralPath $previousBackend -Destination $newBackend -Recurse
    Copy-Item -LiteralPath $previousBackend -Destination $rollbackBackend -Recurse
    $previousBackend | Set-Content -LiteralPath (Join-Path $release 'previous-backend-root.txt') -Encoding UTF8
    $backendFiles = if ($AdminImpersonation) {
        @('app\auth.py','app\main.py')
    } elseif ($KeywordTraffic) {
        @('app\keyword_rankings.py','app\keyword_trends.py','app\keyword_traffic.py')
    } elseif ($MarketCompetitors) {
        @('app\market_insights.py','app\market_competitors.py')
    } elseif ($MarketInsightsReport) {
        @('app\sellersprite.py','app\market_insights.py','app\market_report.py')
    } elseif ($MaterialUploadLimit) {
        @('app\main.py','app\creation_materials.py','app\creation_projects.py','app\image_provider.py')
    } elseif ($DiscoveryPagination) {
        @('app\monitor_discovery.py')
    } elseif ($ScheduleReadiness) {
        @('app\competitor_monitor.py')
    } elseif ($ResearchRecords) {
        @('app\authorization.py','app\research_records.py','app\category_research.py','app\keyword_rankings.py','app\market_insights.py','app\competitor_monitor.py','app\monitor_discovery.py')
    } elseif ($DiscoverySearch) {
        @('app\main.py','app\competitor_monitor.py','app\competitor_monitor_models.py','app\monitor_collector.py','app\monitor_engine.py','app\monitor_images.py','app\monitor_prices.py','app\monitor_worker.py','app\monitor_signals.py','app\monitor_mail.py','app\monitor_sessions.py','app\monitor_network.py','app\monitor_browser.py','app\monitor_discovery.py','migrations\versions\0039_monitor_discovery.py','pyproject.toml','uv.lock')
    } elseif ($CollectorOnly) {
        @('app\competitor_monitor.py','app\monitor_collector.py','app\monitor_engine.py','app\monitor_signals.py')
    } else {
        @('app\main.py','app\authorization.py','app\competitor_monitor.py','app\competitor_monitor_models.py','app\monitor_collector.py','app\monitor_engine.py','app\monitor_images.py','app\monitor_prices.py','app\monitor_worker.py','app\monitor_signals.py','app\monitor_mail.py','migrations\env.py','migrations\versions\0038_monitor_notifications.py')
    }
    foreach ($relative in $backendFiles) {
        $source = if ($MarketCompetitors -or $KeywordTraffic -or $AdminImpersonation) { Join-Path (Join-Path $stage 'backend') $relative } else { Join-Path (Join-Path $ProjectRoot 'backend') $relative }
        $target = Join-Path $newBackend $relative
        Copy-Item -LiteralPath $source -Destination $target -Force
        if ((Get-FileHash $source).Hash -ne (Get-FileHash $target).Hash) { throw 'Backend copy mismatch.' }
    }
    Copy-Item -LiteralPath (Join-Path $newBackend 'migrations\versions\0038_monitor_notifications.py') -Destination (Join-Path $rollbackBackend 'migrations\versions\0038_monitor_notifications.py')
    if ($DiscoverySearch) {
        Copy-Item -LiteralPath (Join-Path $newBackend 'migrations\versions\0039_monitor_discovery.py') -Destination (Join-Path $rollbackBackend 'migrations\versions\0039_monitor_discovery.py')
        & $PythonExe -c 'import DrissionPage; print(DrissionPage.__version__)'
        if ($LASTEXITCODE -ne 0) { throw 'DrissionPage dependency missing.' }
    }
    Save-Status 'running' 'Stopping idle monitor; backing up database and encryption keys, migrating and restarting API.'
    Stop-Monitor
    $workerStopped = $true
    & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
    if ($LASTEXITCODE -ne 0) { throw 'Business tasks started during staging.' }
    $newBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
    $switched = $true
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Backend migration/update failed.' }
    $ready = $false
    for ($attempt=0; $attempt -lt 60; $attempt++) {
        try { if ((Invoke-RestMethod -Uri "$PublicUrl/api/health" -TimeoutSec 3).status -eq 'ok') { $ready=$true; break } } catch {}
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw 'API health check failed.' }
    $schema = Invoke-RestMethod -Uri ("http://127.0.0.1:{0}/openapi.json" -f $Settings.ApiPort) -TimeoutSec 15
    if (-not $schema.paths.'/api/competitor-monitor/notifications/test' -or -not $schema.components.schemas.TargetInput.properties.monitor_rating) { throw 'New monitoring APIs missing.' }
    if (($DiscoverySearch -or $DiscoveryPagination) -and -not $schema.paths.'/api/competitor-monitor/discoveries') { throw 'Discovery API missing.' }
    if ($ResearchRecords) {
        foreach ($prefix in @('/api/market-insights','/api/category-research','/api/keyword-rankings','/api/competitor-monitor','/api/competitor-monitor/discoveries')) {
            if (-not $schema.paths.($prefix + '/record-owners')) { throw "Record owners API missing: $prefix" }
        }
        foreach ($path in @('/api/market-insights/studies','/api/category-research/team/studies','/api/keyword-rankings/snapshots','/api/competitor-monitor/targets','/api/competitor-monitor/discoveries')) {
            if (-not @($schema.paths.$path.get.parameters | Where-Object name -eq 'owner_id').Count) { throw "Account filter API missing: $path" }
        }
    }
    if ($MarketInsightsReport) {
        if (-not $schema.paths.'/api/market-insights/studies/{identifier}/report') { throw 'Market report API missing.' }
        & $PythonExe (Join-Path $PSScriptRoot 'verify-market-report.py') $newBackend
        if ($LASTEXITCODE -ne 0) { throw 'Market tool mapping or report verification failed.' }
    }
    if ($MarketCompetitors) {
        foreach ($path in @('/api/market-insights/studies/{identifier}/competitors','/api/market-insights/queries/{identifier}/resume-competitor','/api/market-insights/competitor-products','/api/market-insights/studies/{identifier}/opportunities','/api/market-insights/studies/{identifier}/competitor-report')) {
            if (-not $schema.paths.$path) { throw "Competitor research API missing: $path" }
        }
        & $PythonExe (Join-Path $PSScriptRoot 'verify-market-competitors.py') $newBackend
        if ($LASTEXITCODE -ne 0) { throw 'Competitor research release verification failed.' }
    }
    if ($AdminImpersonation) {
        foreach ($path in @('/api/admin/users/{identifier}/impersonate','/api/auth/impersonation/stop')) {
            if (-not $schema.paths.$path.post) { throw "Admin impersonation API missing: $path" }
        }
    }
    $scopeParameter = @($schema.paths.'/api/competitor-monitor/targets'.get.parameters | Where-Object name -eq 'scope')
    if ($KeywordTraffic) {
        foreach ($kind in @('traffic_summary','traffic','keyword_counts')) {
            if ($kind -notin $schema.components.schemas.TrendInput.properties.kind.enum) { throw "Traffic query API missing: $kind" }
        }
        & $PythonExe (Join-Path $PSScriptRoot 'verify-keyword-traffic.py') $newBackend
        if ($LASTEXITCODE -ne 0) { throw 'Keyword traffic release verification failed.' }
    }
    if ($scopeParameter.Count -ne 1 -or 'team' -notin $scopeParameter[0].schema.enum) { throw 'Team monitor API missing.' }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) { throw 'Saved model keys verification failed.' }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-monitor.py') $newBackend
    if ($LASTEXITCODE -ne 0) { throw 'Monitoring schema verification failed.' }
    if ($ScheduleReadiness) {
        & $PythonExe (Join-Path $PSScriptRoot 'verify-monitor-schedule.py') $newBackend
        if ($LASTEXITCODE -ne 0) { throw 'Schedule readiness verification failed.' }
    }
    Start-ScheduledTask -TaskName 'SkillForge-Monitor'
    Start-Sleep -Seconds 6
    if ((Get-ScheduledTask -TaskName 'SkillForge-Monitor').State -ne 'Running') { throw 'Monitor task failed to start.' }
    $workerId = [int](Get-Content -LiteralPath (Join-Path $RuntimeRoot 'pids\monitor.pid') -Raw).Trim()
    $workerProcess = Get-CimInstance Win32_Process -Filter "ProcessId=$workerId"
    if (-not $workerProcess -or $workerProcess.CommandLine -notlike '*app.monitor_worker*' -or $workerProcess.SessionId -eq 0) { throw 'Interactive monitor process unavailable.' }
    Save-Status 'running' 'Publishing scoped frontend assets and verifying LAN responses.'
    $frontendBackup = Join-Path $RuntimeRoot ('backups\frontend-before-monitor-signals-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.zip')
    Compress-Archive -Path (Join-Path $destination '*') -DestinationPath $frontendBackup
    Get-ChildItem -LiteralPath (Join-Path $build 'assets') -File | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $destination 'assets') -Force }
    Copy-Item -LiteralPath (Join-Path $build 'index.html') -Destination (Join-Path $destination 'index.html') -Force
    $live = (Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/" -TimeoutSec 15).Content
    foreach ($asset in $assets) {
        if (-not $live.Contains($asset)) { throw 'Frontend version mismatch.' }
        if ((Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/assets/$asset" -TimeoutSec 15).StatusCode -ne 200) { throw 'Published asset unavailable.' }
        if ((Get-FileHash (Join-Path $build "assets\$asset")).Hash -ne (Get-FileHash (Join-Path $destination "assets\$asset")).Hash) { throw 'Published asset hash mismatch.' }
    }
    if ((Invoke-RestMethod -Uri "$PublicUrl/api/health" -TimeoutSec 15).status -ne 'ok') { throw 'Final health check failed.' }
    Save-Status 'complete' $(if ($MarketCompetitors) { 'Competitor research, keyword opportunities, scoped evidence reports and budgeted resume published; existing team directory, model keys and historical data preserved. No paid provider tests.' } elseif ($MarketInsightsReport) { 'Market insights MCP tool mappings, saved-data reports, historical result navigation and scoped context published; model keys and historical data preserved.' } elseif ($MaterialUploadLimit) { 'Product materials now support 100 MB per file; frontend and backend limits aligned; model keys and historical data preserved.' } elseif ($DiscoveryPagination) { 'Discovery pagination detection, delayed footer loading and explicit partial completion published; model keys and historical data preserved.' } elseif ($ScheduleReadiness) { 'Independent monitor schedule readiness and specific blocking reasons published; partial evidence remains unverified; model keys and historical data preserved.' } elseif ($ResearchRecords) { 'Personal/team research records and direct account picker published across five workspaces; model keys and historical data preserved.' } elseif ($DiscoverySearch) { 'Keyword search and Brand filtering published; Walmart ZIP checks disabled, Amazon ZIP verification preserved; model keys and historical data preserved.' } elseif ($CollectorOnly) { 'Collector v5 browser sessions, scoped gallery, ratings and variation diagnostics published; model keys and historical data preserved.' } else { 'Amazon access confirmation handling and personal/team monitoring published; model keys and historical data preserved.' })
    if ($KeywordTraffic) {
        Save-Status 'complete' 'Keyword traffic scores, structure, daily trends and enriched keyword exports published; current production features, model keys and historical data preserved. No paid provider calls.'
    }
    if ($AdminImpersonation) {
        Save-Status 'complete' 'Administrator account entry, return banner, session binding and audit published; existing features, personal model keys and historical data preserved.'
    }
} catch {
    $failure = $_.Exception.Message
    try {
        if ($switched) {
            Stop-Monitor
            & (Join-Path $PSScriptRoot 'stop.ps1') -Component Api
            $rollbackBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
            Start-ScheduledTask -TaskName $ApiTaskName
            if ($frontendBackup) { Expand-Archive -LiteralPath $frontendBackup -DestinationPath $destination -Force }
        }
        if ($workerStopped) { Start-ScheduledTask -TaskName 'SkillForge-Monitor' }
    } catch { $failure += ' Rollback needs inspection: ' + $_.Exception.Message }
    Save-Status 'failed' $failure
    Write-Error $failure
    exit 1
}
