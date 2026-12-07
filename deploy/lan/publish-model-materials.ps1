# Publish the reviewed sales workspace and verify historical report attribution.
. (Join-Path $PSScriptRoot 'common.ps1')
$statusFile = Join-Path $ProjectRoot '.cache\model-materials-publish-status.json'
$publishLog = Join-Path $ProjectRoot '.cache\model-materials-publish.log'
$phase = 'starting'
function Save-PublishStatus([string]$State, [string]$Message) {
    @{state=$State;phase=$phase;message=$Message;at=(Get-Date).ToString('o');url=$PublicUrl} | ConvertTo-Json | Set-Content -LiteralPath $statusFile -Encoding UTF8
}
Start-Transcript -Path $publishLog -Append | Out-Null
try {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator privileges are required.' }
    $build = Join-Path $ProjectRoot '.cache\material-correction-build'
    if (-not (Test-Path -LiteralPath (Join-Path $build 'index.html'))) { throw 'The reviewed frontend build is unavailable.' }
    $phase = 'backend-backup-and-migration'; Save-PublishStatus 'running' 'Checking idle state, backing up production database and encryption files, then migrating.'
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Backend update failed; inspect the update log.' }
    $phase = 'credential-verification'; Save-PublishStatus 'running' 'Verifying encrypted model profiles without making provider calls.'
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) { throw 'Credential verification failed.' }
    $phase = 'historical-attribution-sync'; Save-PublishStatus 'running' 'Synchronizing historical sales and advertisement attribution; preserving source metrics and account visibility.'
    & $PythonExe (Join-Path $PSScriptRoot 'sync-report-attribution.py') --apply
    if ($LASTEXITCODE -ne 0) { throw 'Historical attribution synchronization failed; inspect the deployment log.' }
    $phase = 'frontend-publication'; Save-PublishStatus 'running' 'Backing up and publishing the reviewed frontend assets.'
    $destination = Join-Path $ProjectRoot 'frontend\dist'
    if (Test-Path -LiteralPath $destination) {
        $archive = Join-Path $RuntimeRoot ('backups\frontend-before-model-materials-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.zip')
        Compress-Archive -Path (Join-Path $destination '*') -DestinationPath $archive
    }
    $assets = Join-Path $destination 'assets'
    New-Item -ItemType Directory -Path $assets -Force | Out-Null
    Get-ChildItem -LiteralPath (Join-Path $build 'assets') -File | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $assets -Force }
    Get-ChildItem -LiteralPath $build -File | Where-Object Name -ne 'index.html' | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $destination -Force }
    Copy-Item -LiteralPath (Join-Path $build 'index.html') -Destination (Join-Path $destination 'index.html') -Force
    $phase = 'health-verification'; Save-PublishStatus 'running' 'Checking the live service and frontend version.'
    $healthy = $false
    for ($attempt=0; $attempt -lt 15; $attempt++) {
        try {
            $health = Invoke-RestMethod -Uri "$PublicUrl/api/health" -TimeoutSec 3
            if ($health.status -eq 'ok') { $healthy=$true;break }
        } catch { }
        Start-Sleep -Seconds 1
    }
    if (-not $healthy) { throw 'The production API did not become healthy.' }
    $response = Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/" -TimeoutSec 10
    $reviewedIndex = Get-Content -LiteralPath (Join-Path $build 'index.html') -Raw
    $scripts = @([regex]::Matches($reviewedIndex, '/assets/([^"'']+\.js)') | ForEach-Object { $_.Groups[1].Value })
    if (-not ($scripts | Where-Object { $response.Content.Contains($_) })) { throw 'The live frontend is not the reviewed build.' }
    $phase='complete';Save-PublishStatus 'complete' 'Sales period competitor comparison, own-data default and directional metric indicators are live; XLS compatibility and currency/date fixes preserved; historical attribution verified; database, encryption files and previous frontend backed up.'
    Write-Output "Publication complete: $PublicUrl"
} catch {
    Save-PublishStatus 'failed' $_.Exception.Message
    Write-Error $_
    exit 1
} finally { Stop-Transcript | Out-Null }
