. (Join-Path $PSScriptRoot 'common.ps1')
$statusFile = Join-Path $ProjectRoot '.cache\image-policy-publish-status.json'
$publishLog = Join-Path $ProjectRoot '.cache\image-policy-publish.log'
$phase = 'preflight'
function Save-ImagePolicyStatus([string]$State, [string]$Message) {
    @{state=$State;phase=$phase;message=$Message;at=(Get-Date).ToString('o');url=$PublicUrl} |
        ConvertTo-Json | Set-Content -LiteralPath $statusFile -Encoding UTF8
}
Start-Transcript -Path $publishLog -Append | Out-Null
try {
    Save-ImagePolicyStatus 'running' 'Checking reviewed release assets.'
    $build = Join-Path $ProjectRoot '.cache\skill-sync-release-build'
    $reviewedIndex = Get-Content -LiteralPath (Join-Path $build 'index.html') -Raw
    $reviewedAssets = @([regex]::Matches($reviewedIndex, '/assets/([^"'']+\.(?:js|css))') | ForEach-Object { $_.Groups[1].Value })
    if ($reviewedAssets.Count -lt 2) { throw 'Reviewed JavaScript or CSS is missing.' }
    foreach ($asset in $reviewedAssets) {
        if (-not (Test-Path -LiteralPath (Join-Path $build ('assets\' + $asset)))) { throw 'A reviewed asset is missing.' }
    }
    $phase = 'backup-and-backend-update'
    Save-ImagePolicyStatus 'running' 'Checking idle state, backing up database and encryption configuration, then updating API.'
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Backend update failed.' }
    $phase = 'skill-synchronization'
    Save-ImagePolicyStatus 'running' 'Activating reviewed built-ins and synchronizing current tasks across all accounts.'
    & $PythonExe (Join-Path $PSScriptRoot 'activate-aplus-skills.py') --activate
    if ($LASTEXITCODE -ne 0) { throw 'Skill activation or task synchronization failed.' }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) { throw 'Encrypted model configuration verification failed.' }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-image-policy.py')
    if ($LASTEXITCODE -ne 0) { throw 'Image policy verification failed.' }
    $phase = 'frontend-publication'
    Save-ImagePolicyStatus 'running' 'Backing up and publishing reviewed frontend.'
    $destination = Join-Path $ProjectRoot 'frontend\dist'
    if (Test-Path -LiteralPath $destination) {
        $archive = Join-Path $RuntimeRoot ('backups\frontend-before-image-policy-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.zip')
        Compress-Archive -Path (Join-Path $destination '*') -DestinationPath $archive
    }
    $assets = Join-Path $destination 'assets'
    New-Item -ItemType Directory -Path $assets -Force | Out-Null
    Get-ChildItem -LiteralPath (Join-Path $build 'assets') -File | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $assets -Force }
    Get-ChildItem -LiteralPath $build -File | Where-Object Name -ne 'index.html' | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $destination -Force }
    Copy-Item -LiteralPath (Join-Path $build 'index.html') -Destination (Join-Path $destination 'index.html') -Force
    $phase = 'health-verification'
    Save-ImagePolicyStatus 'running' 'Verifying live health, reviewed assets and direction confirmation route.'
    $healthy = $false
    for ($attempt=0; $attempt -lt 30; $attempt++) {
        try {
            $health = Invoke-RestMethod -Uri "$PublicUrl/api/health" -TimeoutSec 3
            if ($health.status -eq 'ok') { $healthy=$true; break }
        } catch { }
        Start-Sleep -Seconds 1
    }
    if (-not $healthy) { throw 'API health verification failed.' }
    $response = Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/" -TimeoutSec 10
    foreach ($asset in $reviewedAssets) {
        if (-not $response.Content.Contains($asset)) { throw 'Live frontend differs from reviewed build.' }
        $assetResponse = Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/assets/$asset" -TimeoutSec 10
        if ($assetResponse.StatusCode -ne 200) { throw 'Published asset is unavailable.' }
    }
    $schema = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/openapi.json' -TimeoutSec 10
    if (-not ($schema.paths.PSObject.Properties.Name -contains '/api/creation-projects/{identifier}/creative-directions/confirm')) {
        throw 'Direction confirmation route is unavailable.'
    }
    $phase = 'complete'
    Save-ImagePolicyStatus 'complete' 'Listing square default, unchanged A+ dimensions, active built-in synchronization and direction confirmation published. No provider requests submitted.'
    Write-Output "Publication complete: $PublicUrl"
} catch {
    Save-ImagePolicyStatus 'failed' $_.Exception.Message
    Write-Error $_
    exit 1
} finally { Stop-Transcript | Out-Null }
