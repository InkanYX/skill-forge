$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$previousBackend = $BackendRoot
$pointer = Join-Path $RuntimeRoot 'backend-release-root.txt'
$stage = Join-Path $ProjectRoot '.cache/material-size-release'
$statusPath = Join-Path $ProjectRoot '.cache/material-size-publish-status.json'
$frontend = Join-Path $ProjectRoot 'frontend/dist'
$frontendSwitched = $false
$switched = $false
function Save-Status([string]$state, [string]$message) {
    @{state=$state;message=$message;at=(Get-Date).ToString('o');url=$PublicUrl} | ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
}
try {
    Save-Status 'preflight' 'Checking idle tasks before material size release.'
    & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
    if ($LASTEXITCODE -ne 0) { throw 'Business tasks active; services unchanged.' }
    if ($previousBackend -ne (Get-Content (Join-Path $stage 'baseline-backend.txt') -Raw).Trim()) {throw 'Backend baseline changed.'}
    if ((Get-FileHash (Join-Path $frontend 'index.html')).Hash -ne (Get-FileHash (Join-Path $stage 'baseline-index.html')).Hash) {throw 'Frontend baseline changed.'}
    $release = Join-Path $RuntimeRoot ('releases/material-size-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    New-Item -ItemType Directory -Path $release | Out-Null
    $newBackend = Join-Path $release 'backend'
    Copy-Item -LiteralPath $previousBackend -Destination $newBackend -Recurse
    $previousBackend | Set-Content (Join-Path $release 'previous-backend-root.txt') -Encoding UTF8
    foreach ($name in @('creation_materials.py','creation_projects.py','main.py')) {
        $source = Join-Path $stage "backend/app/$name"
        $destination = Join-Path $newBackend "app/$name"
        Copy-Item -LiteralPath $source -Destination $destination -Force
        if ((Get-FileHash $source).Hash -ne (Get-FileHash $destination).Hash) {throw 'Copy verification failed.'}
    }
    Save-Status 'updating' 'Publishing 200MB single file, 500MB product total and 120s upload timeout.'
    $newBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
    $switched = $true
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Backend updater failed.' }
    $ready = $false
    for ($attempt=0; $attempt -lt 45; $attempt++) {
        try { if ((Invoke-RestMethod "$PublicUrl/api/health" -TimeoutSec 2).status -eq 'ok') {$ready=$true;break} } catch {}
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw 'Backend health verification failed.' }
    Get-ChildItem (Join-Path $stage 'dist/assets') -File | ForEach-Object {Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $frontend 'assets') -Force}
    $frontendSwitched = $true
    Copy-Item -LiteralPath (Join-Path $stage 'dist/index.html') -Destination (Join-Path $frontend 'index.html') -Force
    $live = (Invoke-WebRequest -UseBasicParsing "$PublicUrl/" -TimeoutSec 15).Content
    $index = Get-Content (Join-Path $stage 'dist/index.html') -Raw
    foreach($match in [regex]::Matches($index, '/assets/([^"'']+\.(?:js|css))')) {
        $asset = $match.Groups[1].Value
        if (-not $live.Contains($asset) -or (Invoke-WebRequest -UseBasicParsing "$PublicUrl/assets/$asset" -TimeoutSec 15).StatusCode -ne 200) {throw 'Frontend verification failed.'}
        if ((Get-FileHash (Join-Path $stage "dist/assets/$asset")).Hash -ne (Get-FileHash (Join-Path $frontend "assets/$asset")).Hash) {throw 'Frontend hash mismatch.'}
    }
    Save-Status 'complete' 'Published: 200MB single file, 500MB product total, 120s upload timeout. Original image preservation retained.'
} catch {
    $failure = $_.Exception.Message
    if ($frontendSwitched) {Copy-Item -LiteralPath (Join-Path $stage 'baseline-index.html') -Destination (Join-Path $frontend 'index.html') -Force}
    if ($switched) {
        try {
            & (Join-Path $PSScriptRoot 'stop.ps1') -Component Api
            $previousBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
            Start-ScheduledTask -TaskName $ApiTaskName
        } catch { $failure += ' Rollback needs inspection: ' + $_.Exception.Message }
    }
    Save-Status 'failed' $failure
    Write-Error $failure
    exit 1
}
