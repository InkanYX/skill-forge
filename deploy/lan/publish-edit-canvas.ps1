$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$previousBackend = $BackendRoot
$pointer = Join-Path $RuntimeRoot 'backend-release-root.txt'
$statusPath = Join-Path $ProjectRoot '.cache/edit-canvas-publish-status.json'
$stage = Join-Path $ProjectRoot '.cache/edit-canvas-release'
$switched = $false
function Save-Status([string]$state, [string]$message) {
    @{state=$state;message=$message;at=(Get-Date).ToString('o');url=$PublicUrl} |
        ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
}
try {
    Save-Status 'preflight' 'Checking edit canvas release and active tasks.'
    while ($true) {
        & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
        if ($LASTEXITCODE -eq 0) {break}
        Save-Status 'waiting' 'Waiting for active business tasks; services remain online.'
        Start-Sleep -Seconds 10
    }
    if ($previousBackend -ne (Get-Content (Join-Path $stage 'baseline-backend.txt') -Raw).Trim() -or
        $previousBackend -ne (Get-Content -LiteralPath $pointer -Raw).Trim()) {throw 'Backend baseline changed.'}
    if ((Get-FileHash (Join-Path $previousBackend 'app/image_revision.py')).Hash -ne
        (Get-FileHash (Join-Path $stage 'baseline-image_revision.py')).Hash) {throw 'Code baseline changed.'}
    $release = Join-Path $RuntimeRoot ('releases/edit-canvas-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    New-Item -ItemType Directory -Path $release | Out-Null
    $newBackend = Join-Path $release 'backend'
    Copy-Item -LiteralPath $previousBackend -Destination $newBackend -Recurse
    $previousBackend | Set-Content (Join-Path $release 'previous-backend-root.txt') -Encoding UTF8
    $source = Join-Path $stage 'image_revision.py'
    $target = Join-Path $newBackend 'app/image_revision.py'
    Copy-Item -LiteralPath $source -Destination $target -Force
    if ((Get-FileHash $source).Hash -ne (Get-FileHash $target).Hash) {throw 'Copy verification failed.'}
    Save-Status 'updating' 'Backing up database/configuration and publishing edit canvas comparison.'
    $newBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
    $switched = $true
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
    if ($LASTEXITCODE -ne 0) {throw 'Backend updater failed.'}
    $ready = $false
    for ($attempt=0; $attempt -lt 60; $attempt++) {
        try {if ((Invoke-RestMethod "$PublicUrl/api/health" -TimeoutSec 2).status -eq 'ok') {$ready=$true;break}} catch {}
        Start-Sleep -Seconds 1
    }
    if (-not $ready) {throw 'Backend health verification failed.'}
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) {throw 'Saved configuration verification failed.'}
    if ((Invoke-WebRequest -UseBasicParsing "$PublicUrl/" -TimeoutSec 10).StatusCode -ne 200) {throw 'LAN page unavailable.'}
    Save-Status 'complete' 'Edit canvas inspection and paired structural comparison published; health and saved model configuration verified.'
} catch {
    $failure = $_.Exception.Message
    if ($switched) {
        try {
            & (Join-Path $PSScriptRoot 'stop.ps1') -Component Api
            $previousBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
            Start-ScheduledTask -TaskName $ApiTaskName
        } catch {$failure += ' Rollback needs inspection: ' + $_.Exception.Message}
    }
    Save-Status 'failed' $failure
    Write-Error $failure
    exit 1
}
