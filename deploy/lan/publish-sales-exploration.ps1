# Publish the reviewed multi-selection comparison workspace.
. (Join-Path $PSScriptRoot 'common.ps1')
$statusFile = Join-Path $ProjectRoot '.cache\sales-exploration-publish-status.json'
$publishLog = Join-Path $ProjectRoot '.cache\sales-exploration-publish.log'
$phase = 'starting'
function Save-PublishStatus([string]$State, [string]$Message) {
    @{state=$State;phase=$phase;message=$Message;at=(Get-Date).ToString('o');url=$PublicUrl} | ConvertTo-Json | Set-Content -LiteralPath $statusFile -Encoding UTF8
}
Start-Transcript -Path $publishLog -Append | Out-Null
try {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator privileges are required.' }
    $build = Join-Path $ProjectRoot '.cache\sales-exploration-build'
    $reviewedIndex = Get-Content -LiteralPath (Join-Path $build 'index.html') -Raw
    $reviewedAssets = @([regex]::Matches($reviewedIndex, '/assets/([^"'']+\.(?:js|css))') | ForEach-Object { $_.Groups[1].Value })
    if ($reviewedAssets.Count -lt 2) { throw 'The reviewed build must include JavaScript and CSS.' }
    foreach ($asset in $reviewedAssets) {
        if (-not (Test-Path -LiteralPath (Join-Path $build ('assets\' + $asset)))) { throw 'A reviewed frontend asset is missing.' }
    }
    $phase = 'backend-backup-and-migration'; Save-PublishStatus 'running' 'Checking idle state, backing up production database and configuration, then migrating.'
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Backend update failed; inspect the update log.' }
    $phase = 'credential-verification'; Save-PublishStatus 'running' 'Verifying encrypted model profiles without provider requests.'
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) { throw 'Credential verification failed.' }
    $phase = 'historical-attribution-verification'; Save-PublishStatus 'running' 'Checking historical attribution and preserving source metrics without changes.'
    & $PythonExe (Join-Path $PSScriptRoot 'sync-report-attribution.py')
    if ($LASTEXITCODE -ne 0) { throw 'Historical attribution verification failed.' }
    $phase = 'frontend-publication'; Save-PublishStatus 'running' 'Backing up and publishing the reviewed frontend.'
    $destination = Join-Path $ProjectRoot 'frontend\dist'
    if (Test-Path -LiteralPath $destination) {
        $archive = Join-Path $RuntimeRoot ('backups\frontend-before-sales-exploration-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.zip')
        Compress-Archive -Path (Join-Path $destination '*') -DestinationPath $archive
    }
    $assets = Join-Path $destination 'assets'
    New-Item -ItemType Directory -Path $assets -Force | Out-Null
    Get-ChildItem -LiteralPath (Join-Path $build 'assets') -File | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $assets -Force }
    Get-ChildItem -LiteralPath $build -File | Where-Object Name -ne 'index.html' | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $destination -Force }
    Copy-Item -LiteralPath (Join-Path $build 'index.html') -Destination (Join-Path $destination 'index.html') -Force
    $phase = 'health-verification'; Save-PublishStatus 'running' 'Checking production health, frontend assets and new API routes.'
    $healthy = $false
    for ($attempt=0; $attempt -lt 30; $attempt++) {
        try {
            $health = Invoke-RestMethod -Uri "$PublicUrl/api/health" -TimeoutSec 3
            if ($health.status -eq 'ok') { $healthy=$true;break }
        } catch { }
        Start-Sleep -Seconds 1
    }
    if (-not $healthy) { throw 'The production API did not become healthy.' }
    $response = Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/" -TimeoutSec 10
    foreach ($asset in $reviewedAssets) {
        if (-not $response.Content.Contains($asset)) { throw 'The live frontend is not the reviewed build.' }
        $assetResponse = Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/assets/$asset" -TimeoutSec 10
        if ($assetResponse.StatusCode -ne 200) { throw 'A published frontend asset is unavailable.' }
    }
    $schema = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/openapi.json' -TimeoutSec 10
    foreach ($route in @('/api/sales-analysis/period-comparison/links', '/api/sales-analysis/comparison-presets')) {
        if (-not ($schema.paths.PSObject.Properties.Name -contains $route)) { throw "The new API route is unavailable: $route" }
    }
    $phase = 'complete'; Save-PublishStatus 'complete' 'Multi-selection dimensions, independent comparison link scopes, private comparison presets and collapsible panels published; production database, configuration and frontend backed up.'
    Write-Output "Publication complete: $PublicUrl"
} catch {
    Save-PublishStatus 'failed' $_.Exception.Message
    Write-Error $_
    exit 1
} finally { Stop-Transcript | Out-Null }
