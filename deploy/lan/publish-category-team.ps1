. (Join-Path $PSScriptRoot 'common.ps1')
$stage = Join-Path $ProjectRoot '.cache\category-team-release'
$frontendRelease = Join-Path $stage 'frontend\dist'
$pointer = Join-Path $RuntimeRoot 'backend-release-root.txt'
$previousBackend = $BackendRoot
$statusPath = Join-Path $ProjectRoot '.cache\category-team-publish-status.json'
$phase = 'preflight'
$switched = $false
$frontendBackup = $null
function Save-Status([string]$state, [string]$message) {
    @{state=$state;phase=$phase;message=$message;at=(Get-Date).ToString('o');url=$PublicUrl} |
        ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
}
try {
    Save-Status 'running' 'Checking reviewed category release and business jobs.'
    $index = Get-Content -LiteralPath (Join-Path $frontendRelease 'index.html') -Raw
    $assets = @([regex]::Matches($index, '/assets/([^"'']+\.(?:js|css))') | ForEach-Object { $_.Groups[1].Value })
    if ($assets.Count -lt 2) { throw 'Built frontend release is missing.' }
    & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
    if ($LASTEXITCODE -ne 0) { throw 'Business jobs are active. No service was stopped.' }
    $release = Join-Path $RuntimeRoot ('releases\category-team-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    New-Item -ItemType Directory -Path $release -Force | Out-Null
    Copy-Item -LiteralPath (Join-Path $stage 'backend') -Destination (Join-Path $release 'backend') -Recurse
    $previousBackend | Set-Content -LiteralPath (Join-Path $release 'previous-backend-root.txt') -Encoding UTF8
    # The previous application needs to recognize the additive revision after
    # rollback, otherwise its startup migration check would refuse to run.
    $rollbackBackend = Join-Path $release 'rollback-backend'
    Copy-Item -LiteralPath $previousBackend -Destination $rollbackBackend -Recurse
    Copy-Item -LiteralPath (Join-Path $stage 'backend\migrations\versions\0036_category_research.py') -Destination (Join-Path $rollbackBackend 'migrations\versions\0036_category_research.py') -Force
    $phase = 'backup-and-backend'
    Join-Path $release 'backend' | Set-Content -LiteralPath $pointer -Encoding UTF8
    $switched = $true
    Save-Status 'running' 'Backing up database and configuration; enabling category migration and backend.'
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Backend update failed.' }
    $phase = 'verify-api'
    $ready = $false
    for ($attempt=0; $attempt -lt 90; $attempt++) {
        try {
            if ((Invoke-RestMethod -Uri "$PublicUrl/api/health" -TimeoutSec 3).status -eq 'ok') { $ready=$true; break }
        } catch {}
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw 'API health verification failed.' }
    $schema = Invoke-RestMethod -Uri ("http://127.0.0.1:{0}/openapi.json" -f $Settings.ApiPort) -TimeoutSec 15
    if (-not $schema.paths.'/api/category-research/team/studies' -or
        -not $schema.paths.'/api/category-research/team/studies/{identifier}/copy') { throw 'Team research API is not running.' }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) { throw 'Saved model configuration verification failed.' }
    $phase = 'research-data'
    $env:PYTHONPATH = Join-Path $release 'backend'
    & $PythonExe (Join-Path $PSScriptRoot 'import-category-preview.py') $ProjectRoot
    if ($LASTEXITCODE -ne 0) { throw 'Local research import failed.' }
    $phase = 'frontend'
    $destination = Join-Path $ProjectRoot 'frontend\dist'
    $frontendBackup = Join-Path $RuntimeRoot ('backups\frontend-before-category-team-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.zip')
    Compress-Archive -Path (Join-Path $destination '*') -DestinationPath $frontendBackup
    Get-ChildItem -LiteralPath (Join-Path $frontendRelease 'assets') -File | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $destination 'assets') -Force
    }
    Get-ChildItem -LiteralPath $frontendRelease -File | Where-Object Name -ne 'index.html' | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $destination -Force
    }
    Copy-Item -LiteralPath (Join-Path $frontendRelease 'index.html') -Destination (Join-Path $destination 'index.html') -Force
    $phase = 'live-verification'
    $live = Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/" -TimeoutSec 10
    foreach ($asset in $assets) {
        if (-not $live.Content.Contains($asset)) { throw 'LAN is serving a different frontend release.' }
        $response = Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/assets/$asset" -TimeoutSec 15
        if ($response.StatusCode -ne 200) { throw 'Published asset could not be loaded.' }
    }
    if ((Invoke-RestMethod -Uri "$PublicUrl/api/health" -TimeoutSec 10).status -ne 'ok') { throw 'Final API health check failed.' }
    $phase = 'complete'
    Save-Status 'complete' 'Team research, independent copies, and category analysis enabled. No paid calls.'
} catch {
    $failure = $_.Exception.Message
    if ($switched) {
        # New schema is additive and compatible with the previous backend.
        & (Join-Path $PSScriptRoot 'stop.ps1') -Component Api
        $rollbackBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
        Start-ScheduledTask -TaskName $ApiTaskName
        if ($frontendBackup -and (Test-Path -LiteralPath $frontendBackup)) {
            Expand-Archive -LiteralPath $frontendBackup -DestinationPath (Join-Path $ProjectRoot 'frontend\dist') -Force
        }
    }
    Save-Status 'failed' $failure
    Write-Error $failure
    exit 1
}
