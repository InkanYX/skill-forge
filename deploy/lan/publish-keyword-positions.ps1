$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$stage = Join-Path $ProjectRoot '.cache\xiyou-keyword-release'
$build = Join-Path $stage 'dist'
$destination = Join-Path $ProjectRoot 'frontend\dist'
$previousBackend = $BackendRoot
$pointer = Join-Path $RuntimeRoot 'backend-release-root.txt'
$statusPath = Join-Path $ProjectRoot '.cache\xiyou-keyword-publish-status.json'
$switched = $false
$frontendBackup = $null
function Save-Status([string]$state, [string]$message) {
    @{state=$state;message=$message;at=(Get-Date).ToString('o');url=$PublicUrl} |
        ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
}
try {
    Save-Status 'running' 'Checking current release, idle jobs, and reviewed keyword build.'
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator privileges required.' }
    # The baseline must reproduce the exact deployed assets before replacing them.
    $baseline = Get-Content -LiteralPath (Join-Path $stage 'baseline-dist\index.html') -Raw
    $live = (Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/" -TimeoutSec 15).Content
    $baselineAssets = @([regex]::Matches($baseline, '/assets/([^"'']+\.(?:js|css))') | ForEach-Object { $_.Groups[1].Value })
    if ($baselineAssets.Count -lt 2) { throw 'Missing frontend baseline.' }
    foreach ($asset in $baselineAssets) {
        if (-not $live.Contains($asset) -or (Get-FileHash -LiteralPath (Join-Path $stage "baseline-dist\assets\$asset")).Hash -ne (Get-FileHash -LiteralPath (Join-Path $destination "assets\$asset")).Hash) {
            throw 'Production changed since this keyword release was prepared; rebuild before publishing.'
        }
    }
    $index = Get-Content -LiteralPath (Join-Path $build 'index.html') -Raw
    $assets = @([regex]::Matches($index, '/assets/([^"'']+\.(?:js|css))') | ForEach-Object { $_.Groups[1].Value })
    if ($assets.Count -lt 2) { throw 'Keyword frontend build incomplete.' }
    & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
    if ($LASTEXITCODE -ne 0) { throw 'Business jobs active; no service stopped.' }
    $release = Join-Path $RuntimeRoot ('releases\xiyou-keywords-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    $newBackend = Join-Path $release 'backend'
    New-Item -ItemType Directory -Path $release | Out-Null
    Copy-Item -LiteralPath $previousBackend -Destination $newBackend -Recurse
    $previousBackend | Set-Content -LiteralPath (Join-Path $release 'previous-backend-root.txt') -Encoding UTF8
    foreach ($relative in @('app\keyword_rankings.py', 'app\xiyou_keyword_positions.py')) {
        $source = Join-Path (Join-Path $ProjectRoot 'backend') $relative
        $target = Join-Path $newBackend $relative
        Copy-Item -LiteralPath $source -Destination $target -Force
        if ((Get-FileHash -LiteralPath $source).Hash -ne (Get-FileHash -LiteralPath $target).Hash) { throw 'Backend copy mismatch.' }
    }
    Save-Status 'running' 'Backing up database and keys; restarting the scoped keyword backend.'
    $newBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
    $switched = $true
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Backend update failed.' }
    $ready = $false
    for ($attempt=0; $attempt -lt 60; $attempt++) {
        try { if ((Invoke-RestMethod -Uri "$PublicUrl/api/health" -TimeoutSec 3).status -eq 'ok') { $ready=$true; break } } catch {}
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw 'API health check failed.' }
    $schema = Invoke-RestMethod -Uri ("http://127.0.0.1:{0}/openapi.json" -f $Settings.ApiPort) -TimeoutSec 15
    if ($schema.components.schemas.Submission.properties.provider.default -ne 'xiyou' -or
        $schema.components.schemas.Submission.properties.data_range.default -ne 'LAST_7_DAYS') {
        throw 'Keyword API is not using the Xiyou default.'
    }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) { throw 'Saved configuration verification failed.' }
    $frontendBackup = Join-Path $RuntimeRoot ('backups\frontend-before-xiyou-keywords-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.zip')
    Compress-Archive -Path (Join-Path $destination '*') -DestinationPath $frontendBackup
    Get-ChildItem -LiteralPath (Join-Path $build 'assets') -File | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $destination 'assets') -Force }
    Copy-Item -LiteralPath (Join-Path $build 'index.html') -Destination (Join-Path $destination 'index.html') -Force
    $live = (Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/" -TimeoutSec 15).Content
    foreach ($asset in $assets) {
        if (-not $live.Contains($asset)) { throw 'Published frontend version mismatch.' }
        if ((Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/assets/$asset" -TimeoutSec 15).StatusCode -ne 200) { throw 'Published asset unavailable.' }
    }
    Save-Status 'complete' 'Xiyou keyword coordinates and observation times published. Historical data retained. No paid calls during deployment.'
} catch {
    $failure = $_.Exception.Message
    try {
        if ($switched) {
            & (Join-Path $PSScriptRoot 'stop.ps1') -Component Api
            $previousBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
            Start-ScheduledTask -TaskName $ApiTaskName
            if ($frontendBackup) { Expand-Archive -LiteralPath $frontendBackup -DestinationPath $destination -Force }
        }
    } catch { $failure += ' Rollback needs inspection: ' + $_.Exception.Message }
    Save-Status 'failed' $failure
    Write-Error $failure
    exit 1
}
