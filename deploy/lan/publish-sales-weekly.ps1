# Publish the reviewed sales-analysis build without changing Git branches or remote refs.
. (Join-Path $PSScriptRoot 'common.ps1')
$statusFile = Join-Path $ProjectRoot '.cache\sales-weekly-publish-status.json'
$publishLog = Join-Path $ProjectRoot '.cache\sales-weekly-publish.log'
$phase = 'starting'
function Save-PublishStatus([string]$State, [string]$Message) {
    @{ state=$State; phase=$phase; message=$Message; at=(Get-Date).ToString('o'); url=$PublicUrl } | ConvertTo-Json | Set-Content -LiteralPath $statusFile -Encoding UTF8
}
Start-Transcript -Path $publishLog -Append | Out-Null
try {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator privileges are required.' }
    $build = Join-Path $ProjectRoot '.cache\sales-build'
    if (-not (Test-Path -LiteralPath (Join-Path $build 'index.html'))) { throw 'The reviewed frontend build is unavailable.' }
    $phase = 'backend-backup-and-migration'; Save-PublishStatus 'running' 'Backing up production database, checking idle state and migrating.'
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Backend update failed. See the deployment update log.' }
    $phase = 'material-source-verification'; Save-PublishStatus 'running' 'Verifying shared material relationships.'
    & $PythonExe (Join-Path $PSScriptRoot 'import-material-sources.py')
    if ($LASTEXITCODE -ne 0) { throw 'Material source verification failed.' }
    $phase = 'sales-data-cutover'; Save-PublishStatus 'running' 'Preserving advertisement data and withdrawing the original monthly report.'
    & $PythonExe (Join-Path $PSScriptRoot 'prepare-sales-data.py') --apply
    if ($LASTEXITCODE -ne 0) { throw 'Sales data cutover failed.' }
    & $PythonExe (Join-Path $PSScriptRoot 'normalize-sales-packages.py') --apply
    if ($LASTEXITCODE -ne 0) { throw 'Package attribution normalization failed.' }
    & $PythonExe (Join-Path $PSScriptRoot 'rematch-sales-registry.py') --apply
    if ($LASTEXITCODE -ne 0) { throw 'Registry-based sales attribution failed.' }
    $phase = 'frontend-publication'; Save-PublishStatus 'running' 'Backing up and publishing the reviewed frontend assets.'
    $destination = Join-Path $ProjectRoot 'frontend\dist'
    if (Test-Path -LiteralPath $destination) {
        $archive = Join-Path $RuntimeRoot ('backups\frontend-before-sales-weekly-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.zip')
        Compress-Archive -Path (Join-Path $destination '*') -DestinationPath $archive
    }
    $assets = Join-Path $destination 'assets'
    New-Item -ItemType Directory -Path $assets -Force | Out-Null
    Get-ChildItem -LiteralPath (Join-Path $build 'assets') -File | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $assets -Force }
    # Publish index last. Existing hashed assets remain available to open browser sessions.
    Get-ChildItem -LiteralPath $build -File | Where-Object Name -ne 'index.html' | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $destination -Force }
    Copy-Item -LiteralPath (Join-Path $build 'index.html') -Destination (Join-Path $destination 'index.html') -Force
    $phase = 'health-verification'; Save-PublishStatus 'running' 'Checking the live service and deployed frontend.'
    $healthy = $false
    for ($attempt=0; $attempt -lt 12; $attempt++) {
        try {
            $health = Invoke-RestMethod -Uri "$PublicUrl/api/health" -TimeoutSec 5
            if ($health.status -eq 'ok') { $healthy=$true; break }
        } catch { }
        Start-Sleep -Seconds 2
    }
    if (-not $healthy) { throw 'The production API did not become healthy.' }
    $response = Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/" -TimeoutSec 10
    $reviewedIndex = Get-Content -LiteralPath (Join-Path $build 'index.html') -Raw
    $scriptNames = @([regex]::Matches($reviewedIndex, '/assets/([^"'']+\.js)') | ForEach-Object { $_.Groups[1].Value })
    if (-not ($scriptNames | Where-Object { $response.Content.Contains($_) })) { throw 'The live frontend is not the reviewed build.' }
    $phase='complete'; Save-PublishStatus 'complete' 'Weekly sales analysis is live; database and previous frontend were backed up.'
    Write-Output "Sales weekly publication complete: $PublicUrl"
} catch {
    Save-PublishStatus 'failed' $_.Exception.Message
    Write-Error $_
    exit 1
} finally { Stop-Transcript | Out-Null }
