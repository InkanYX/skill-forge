param([switch]$ResumeFrontend)
. (Join-Path $PSScriptRoot 'common.ps1')
$statusPath = Join-Path $ProjectRoot '.cache\final-images-publish-status.json'
$sourceRoot = Join-Path $ProjectRoot '.cache\final-images-release-source'
$frontendRelease = Join-Path $sourceRoot 'frontend\dist'
$pointer = Join-Path $RuntimeRoot 'backend-release-root.txt'
$phase = 'preflight'
function Save-Status([string]$state, [string]$message) {
    @{state=$state;phase=$phase;message=$message;at=(Get-Date).ToString('o');url=$PublicUrl} |
        ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
}
try {
    Save-Status 'running' 'Checking reviewed release and idle business tasks.'
    $index = Get-Content -LiteralPath (Join-Path $frontendRelease 'index.html') -Raw
    $assets = @([regex]::Matches($index, '/assets/([^"'']+\.(?:js|css))') | ForEach-Object { $_.Groups[1].Value })
    if ($assets.Count -lt 2) { throw 'Reviewed frontend release is missing.' }
    if (-not $ResumeFrontend) {
        & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
        if ($LASTEXITCODE -ne 0) { throw 'Business jobs are active. No service was stopped.' }
        $phase = 'stage-backend'
        $release = Join-Path $RuntimeRoot ('releases\final-images-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
        Expand-Archive -LiteralPath (Join-Path $ProjectRoot '.cache\final-images-source.zip') -DestinationPath $release
        foreach ($relative in @('app\image_final_versions.py','app\image_exports.py','app\project_delivery.py','app\team_sharing.py','app\authorization.py','app\creation_projects.py','app\project_recolor.py','app\main.py')) {
            $from = Join-Path (Join-Path $sourceRoot 'backend') $relative
            $to = Join-Path (Join-Path $release 'backend') $relative
            Copy-Item -LiteralPath $from -Destination $to -Force
            if ((Get-FileHash -LiteralPath $from).Hash -ne (Get-FileHash -LiteralPath $to).Hash) { throw 'Backend release hash mismatch.' }
        }
        if (Test-Path -LiteralPath $pointer) {
            Copy-Item -LiteralPath $pointer -Destination (Join-Path $release 'previous-backend-root.txt')
        }
        Join-Path $release 'backend' | Set-Content -LiteralPath $pointer -Encoding UTF8
        $phase = 'backup-and-backend'
        Save-Status 'running' 'Backing up database and encryption configuration, restarting reviewed backend.'
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
        if ($LASTEXITCODE -ne 0) { throw 'Backend update failed; frontend was not published.' }
    }
    $phase = 'verify-api'
    $ready = $false
    # Startup backfills final team sets and can take longer on image-heavy data.
    for ($attempt=0; $attempt -lt 180; $attempt++) {
        try {
            if ((Invoke-RestMethod -Uri "$PublicUrl/api/health" -TimeoutSec 3).status -eq 'ok') { $ready=$true; break }
        } catch {}
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw 'API health verification failed.' }
    $schema = Invoke-RestMethod -Uri ("http://127.0.0.1:{0}/openapi.json" -f $Settings.ApiPort) -TimeoutSec 15
    if (-not $schema.paths.'/api/creation-projects/{project_id}/recolor' -or
        -not $schema.paths.'/api/creation-projects/{project_id}/recolor-source') {
        throw 'Expected recolor endpoints are not running; frontend was not published.'
    }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) { throw 'Saved model configuration verification failed.' }
    $phase = 'frontend'
    Save-Status 'running' 'Publishing reviewed frontend assets, index last.'
    $destination = Join-Path $ProjectRoot 'frontend\dist'
    $archive = Join-Path $RuntimeRoot ('backups\frontend-before-final-images-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.zip')
    Compress-Archive -Path (Join-Path $destination '*') -DestinationPath $archive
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
        if ((Get-FileHash -LiteralPath (Join-Path $frontendRelease "assets\$asset")).Hash -ne
            (Get-FileHash -LiteralPath (Join-Path $destination "assets\$asset")).Hash) { throw 'Frontend hash mismatch.' }
    }
    if ((Invoke-RestMethod -Uri "$PublicUrl/api/health" -TimeoutSec 10).status -ne 'ok') { throw 'Final API health check failed.' }
    $phase = 'complete'
    Save-Status 'complete' 'Final image sets and reference-based recoloring enabled. Model credentials verified. No paid calls.'
} catch {
    Save-Status 'failed' $_.Exception.Message
    Write-Error $_
    exit 1
}
