$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$stage = Join-Path $ProjectRoot '.cache/revision-assets-release'
$statusPath = Join-Path $ProjectRoot '.cache/revision-assets-publish-status.json'
$previousBackend = $BackendRoot
$pointer = Join-Path $RuntimeRoot 'backend-release-root.txt'
$destination = Join-Path $ProjectRoot 'frontend/dist'
$switched = $false
$frontendBackup = $null
function Save-Status([string]$state, [string]$message) {
    @{state=$state;message=$message;at=(Get-Date).ToString('o');url=$PublicUrl} | ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
}
function Assets([string]$index) {
    @([regex]::Matches($index, '/assets/([^"'']+\.(?:js|css))') | ForEach-Object {$_.Groups[1].Value})
}
try {
    Save-Status 'preflight' 'Checking revision assets release.'
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {throw 'Administrator privileges required.'}
    while ($true) {
        & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
        if ($LASTEXITCODE -eq 0) {break}
        if ($LASTEXITCODE -ne 1) {throw 'Cannot verify active jobs.'}
        Save-Status 'waiting' 'Waiting for active business tasks; services remain online.'
        Start-Sleep -Seconds 10
    }
    if ($previousBackend -ne (Get-Content (Join-Path $stage 'baseline-backend-root.txt') -Raw).Trim() -or $previousBackend -ne (Get-Content $pointer -Raw).Trim()) {throw 'Backend baseline changed.'}
    foreach ($entry in (Get-Content (Join-Path $stage 'baseline-backend-hashes.json') -Raw | ConvertFrom-Json)) {
        if ((Get-FileHash (Join-Path $previousBackend ('app/'+$entry.file))).Hash -ne $entry.hash) {throw 'Backend file baseline changed.'}
    }
    if ((Get-FileHash (Join-Path $destination 'index.html')).Hash -ne (Get-FileHash (Join-Path $stage 'baseline-dist/index.html')).Hash) {throw 'Frontend baseline changed.'}
    $newAssets = Assets (Get-Content (Join-Path $stage 'dist/index.html') -Raw)
    if ($newAssets.Count -lt 2) {throw 'Incomplete frontend build.'}
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) {throw 'Saved model configuration unavailable.'}
    $release = Join-Path $RuntimeRoot ('releases/revision-assets-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    New-Item -ItemType Directory -Path $release | Out-Null
    $newBackend = Join-Path $release 'backend'
    Copy-Item -LiteralPath $previousBackend -Destination $newBackend -Recurse
    $previousBackend | Set-Content (Join-Path $release 'previous-backend-root.txt') -Encoding UTF8
    foreach ($file in @('image_revision.py','standard_image_worker.py','image_retry.py','revision_assets.py')) {
        $source = Join-Path $stage ('backend-overlay/'+$file)
        $target = Join-Path $newBackend ('app/'+$file)
        Copy-Item -LiteralPath $source -Destination $target -Force
        if ((Get-FileHash $source).Hash -ne (Get-FileHash $target).Hash) {throw 'Backend copy verification failed.'}
    }
    $frontendBackup = Join-Path $RuntimeRoot ('backups/frontend-before-revision-assets-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.zip')
    Compress-Archive -Path (Join-Path $destination '*') -DestinationPath $frontendBackup
    Save-Status 'updating' 'Backing up database and configuration, then publishing revision assets.'
    $newBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
    $switched = $true
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
    if ($LASTEXITCODE -ne 0) {throw 'Backend update failed.'}
    $ready = $false
    for ($attempt=0; $attempt -lt 45; $attempt++) {
        try {if ((Invoke-RestMethod "$PublicUrl/api/health" -TimeoutSec 2).status -eq 'ok') {$ready=$true;break}} catch {}
        Start-Sleep -Seconds 1
    }
    if (-not $ready) {throw 'Backend health check failed.'}
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) {throw 'Saved model configuration verification failed.'}
    Get-ChildItem (Join-Path $stage 'dist/assets') -File | ForEach-Object {Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $destination 'assets') -Force}
    Copy-Item (Join-Path $stage 'dist/index.html') (Join-Path $destination 'index.html') -Force
    $live = (Invoke-WebRequest -UseBasicParsing "$PublicUrl/" -TimeoutSec 15).Content
    foreach ($asset in $newAssets) {
        if (-not $live.Contains($asset) -or (Invoke-WebRequest -UseBasicParsing "$PublicUrl/assets/$asset" -TimeoutSec 15).StatusCode -ne 200) {throw 'Published frontend unavailable.'}
        if ((Get-FileHash (Join-Path $stage "dist/assets/$asset")).Hash -ne (Get-FileHash (Join-Path $destination "assets/$asset")).Hash) {throw 'Frontend content mismatch.'}
    }
    Save-Status 'complete' 'Revision material selection, actual image references and original image composition published; health and model configuration verified.'
} catch {
    $failure = $_.Exception.Message
    if ($switched) {
        try {
            & (Join-Path $PSScriptRoot 'stop.ps1') -Component Api
            $previousBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
            if ($frontendBackup) {Expand-Archive -LiteralPath $frontendBackup -DestinationPath $destination -Force}
            Start-ScheduledTask -TaskName $ApiTaskName
        } catch {$failure += ' Rollback needs inspection: ' + $_.Exception.Message}
    }
    Save-Status 'failed' $failure
    Write-Error $failure
    exit 1
}
