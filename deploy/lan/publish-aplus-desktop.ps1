param([switch]$ResumeFrontend)
. (Join-Path $PSScriptRoot 'common.ps1')
$statusPath = Join-Path $ProjectRoot '.cache\aplus-desktop-publish-status.json'
$releasePath = Join-Path $ProjectRoot '.cache\aplus-desktop-release'
$phase = 'preflight'
function Save-PublishStatus([string]$State, [string]$Message) {
    @{state=$State;phase=$phase;message=$Message;at=(Get-Date).ToString('o');url=$PublicUrl} |
        ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
}
Start-Transcript -Path (Join-Path $ProjectRoot '.cache\aplus-desktop-publish.log') -Append | Out-Null
try {
    Save-PublishStatus 'running' 'Validating reviewed frontend release.'
    $releaseIndex = Get-Content -LiteralPath (Join-Path $releasePath 'index.html') -Raw
    $assets = @([regex]::Matches($releaseIndex, '/assets/([^"'']+\.(?:js|css))') | ForEach-Object { $_.Groups[1].Value })
    if ($assets.Count -lt 2) { throw 'Reviewed JavaScript or CSS is missing.' }
    foreach ($asset in $assets) {
        if (-not (Test-Path -LiteralPath (Join-Path $releasePath ('assets\' + $asset)))) { throw 'A release asset is missing.' }
    }
    $phase = 'backup-and-backend'
    Save-PublishStatus 'running' 'Checking idle state, backing up database and encryption configuration, updating API.'
    if (-not $ResumeFrontend) {
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
        if ($LASTEXITCODE -ne 0) { throw 'Backend update did not complete; frontend was not changed.' }
    }
    $phase = 'api-verification'
    Save-PublishStatus 'running' 'Checking API health, desktop adaptation route and saved credentials.'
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
    foreach ($route in @('/api/creation-projects/{project_id}/desktop','/api/creation-projects/{project_id}/mobile')) {
        if (-not ($schema.paths.PSObject.Properties.Name -contains $route)) { throw "Adaptation route missing: $route" }
    }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) { throw 'Saved model credential verification failed.' }
    $phase = 'frontend-publication'
    Save-PublishStatus 'running' 'Backing up frontend and publishing reviewed assets, index last.'
    $destination = Join-Path $ProjectRoot 'frontend\dist'
    if (Test-Path -LiteralPath $destination) {
        $archive = Join-Path $RuntimeRoot ('backups\frontend-before-aplus-desktop-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.zip')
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
    $live = Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/" -TimeoutSec 10
    foreach ($asset in $assets) {
        if (-not $live.Content.Contains($asset)) { throw 'LAN page is serving a different release.' }
        $response = Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/assets/$asset" -TimeoutSec 10
        if ($response.StatusCode -ne 200) { throw 'A published asset could not be loaded.' }
        $expectedHash = (Get-FileHash -LiteralPath (Join-Path $releasePath ('assets\'+$asset)) -Algorithm SHA256).Hash
        $actualHash = (Get-FileHash -LiteralPath (Join-Path $destinationAssets $asset) -Algorithm SHA256).Hash
        if ($expectedHash -ne $actualHash) { throw 'Published asset hash differs from reviewed release.' }
    }
    $health = Invoke-RestMethod -Uri "$PublicUrl/api/health" -TimeoutSec 10
    if ($health.status -ne 'ok') { throw 'Final API health check failed.' }
    $phase = 'complete'
    Save-PublishStatus 'complete' 'Desktop/mobile A+ adaptation published; routes, frontend assets, credentials and LAN health verified. No provider requests.'
    Write-Output "Published: $PublicUrl"
} catch {
    Save-PublishStatus 'failed' $_.Exception.Message
    Write-Error $_
    exit 1
} finally { Stop-Transcript | Out-Null }
