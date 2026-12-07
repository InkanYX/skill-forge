param([switch]$ResumeFrontend)
. (Join-Path $PSScriptRoot 'common.ps1')
$statusPath = Join-Path $ProjectRoot '.cache\selling-workflow-publish-status.json'
$releasePath = Join-Path $ProjectRoot '.cache\selling-workflow-release'
$phase = 'preflight'
function Save-ReleaseStatus([string]$State, [string]$Message) {
    @{state=$State;phase=$phase;message=$Message;at=(Get-Date).ToString('o');url=$PublicUrl} |
        ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
}
Start-Transcript -Path (Join-Path $ProjectRoot '.cache\selling-workflow-publish.log') -Append | Out-Null
try {
    Save-ReleaseStatus 'running' 'Validating reviewed frontend assets.'
    $releaseIndex = Get-Content -LiteralPath (Join-Path $releasePath 'index.html') -Raw
    $releaseAssets = @([regex]::Matches($releaseIndex, '/assets/([^"'']+\.(?:js|css))') | ForEach-Object { $_.Groups[1].Value })
    if ($releaseAssets.Count -lt 2) { throw 'Reviewed JavaScript or CSS is missing.' }
    foreach ($asset in $releaseAssets) {
        if (-not (Test-Path -LiteralPath (Join-Path $releasePath ('assets\' + $asset)))) { throw 'A release asset is missing.' }
    }
    $phase = 'backup-and-api-update'
    Save-ReleaseStatus 'running' 'Checking idle state and preserving database and encryption configuration before API restart.'
    if (-not $ResumeFrontend) {
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
        if ($LASTEXITCODE -ne 0) { throw 'Backend update did not complete; frontend was not changed.' }
    }
    $phase = 'api-verification'
    Save-ReleaseStatus 'running' 'Checking restarted API, new sync endpoint and stored model credentials.'
    $ready = $false
    for ($attempt=0; $attempt -lt 30; $attempt++) {
        try {
            $health = Invoke-RestMethod -Uri "$PublicUrl/api/health" -TimeoutSec 3
            if ($health.status -eq 'ok') { $ready=$true; break }
        } catch {}
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw 'API health check failed.' }
    $schema = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/openapi.json' -TimeoutSec 10
    if (-not ($schema.paths.PSObject.Properties.Name -contains '/api/creation-projects/{identifier}/sync-analysis')) {
        throw 'New selling point sync endpoint is missing.'
    }
    # RankedSellingPoint is an internal validation model, not an OpenAPI response schema.
    Push-Location -LiteralPath $BackendRoot
    try {
        & $PythonExe -c "from app.product_research import RankedSellingPoint; assert 'user_confirmed' in RankedSellingPoint.model_fields; print('User confirmation model verified.')"
        if ($LASTEXITCODE -ne 0) { throw 'User-confirmed selling point model verification failed.' }
    } finally { Pop-Location }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) { throw 'Saved model configuration verification failed.' }
    $phase = 'frontend-publication'
    Save-ReleaseStatus 'running' 'Backing up current frontend and publishing reviewed assets.'
    $destination = Join-Path $ProjectRoot 'frontend\dist'
    if (Test-Path -LiteralPath $destination) {
        $archive = Join-Path $RuntimeRoot ('backups\frontend-before-selling-workflow-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.zip')
        Compress-Archive -Path (Join-Path $destination '*') -DestinationPath $archive
    }
    $destinationAssets = Join-Path $destination 'assets'
    New-Item -ItemType Directory -Path $destinationAssets -Force | Out-Null
    Get-ChildItem -LiteralPath (Join-Path $releasePath 'assets') -File | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $destinationAssets -Force
    }
    Get-ChildItem -LiteralPath $releasePath -File | Where-Object Name -ne 'index.html' | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $destination -Force
    }
    Copy-Item -LiteralPath (Join-Path $releasePath 'index.html') -Destination (Join-Path $destination 'index.html') -Force
    $phase = 'live-verification'
    Save-ReleaseStatus 'running' 'Verifying LAN frontend assets and health.'
    $live = Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/" -TimeoutSec 10
    foreach ($asset in $releaseAssets) {
        if (-not $live.Content.Contains($asset)) { throw 'LAN page is serving a different release.' }
        $assetResponse = Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/assets/$asset" -TimeoutSec 10
        if ($assetResponse.StatusCode -ne 200) { throw 'A published asset could not be loaded.' }
    }
    $health = Invoke-RestMethod -Uri "$PublicUrl/api/health" -TimeoutSec 10
    if ($health.status -ne 'ok') { throw 'Final API health check failed.' }
    $phase = 'complete'
    Save-ReleaseStatus 'complete' 'Selling point confirmation, synchronization, priority coverage, repetition review and workflow transitions published. No provider requests submitted.'
    Write-Output "Published: $PublicUrl"
} catch {
    Save-ReleaseStatus 'failed' $_.Exception.Message
    Write-Error $_
    exit 1
} finally { Stop-Transcript | Out-Null }
