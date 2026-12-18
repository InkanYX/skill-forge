$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$previousBackend = $BackendRoot
$pointer = Join-Path $RuntimeRoot 'backend-release-root.txt'
$stage = Join-Path $ProjectRoot '.cache/brief-timeout-release'
$statusPath = Join-Path $ProjectRoot '.cache/brief-timeout-publish-status.json'
$switched = $false
function Save-Status([string]$state, [string]$message) {
    @{state=$state;message=$message;at=(Get-Date).ToString('o');url=$PublicUrl} | ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
}
try {
    Save-Status 'preflight' 'Checking idle tasks before brief timeout release.'
    while ($true) {
        & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
        if ($LASTEXITCODE -eq 0) {break}
        Save-Status 'waiting' 'Waiting for business tasks to finish; no services stopped.'
        Start-Sleep -Seconds 10
    }
    if ($previousBackend -ne (Get-Content (Join-Path $stage 'baseline-backend.txt') -Raw).Trim() -or $previousBackend -ne (Get-Content -LiteralPath $pointer -Raw).Trim()) {throw 'Backend baseline changed.'}
    $source = Join-Path $stage 'backend/app/creation_projects.py'
    $baseline = Join-Path $stage 'baseline-creation_projects.py'
    if ((Get-FileHash (Join-Path $previousBackend 'app/creation_projects.py')).Hash -ne (Get-FileHash $baseline).Hash) {throw 'Planning baseline changed; restage required.'}
    $release = Join-Path $RuntimeRoot ('releases/brief-timeout-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    New-Item -ItemType Directory -Path $release | Out-Null
    $newBackend = Join-Path $release 'backend'
    Copy-Item -LiteralPath $previousBackend -Destination $newBackend -Recurse
    $previousBackend | Set-Content (Join-Path $release 'previous-backend-root.txt') -Encoding UTF8
    Copy-Item -LiteralPath $source -Destination (Join-Path $newBackend 'app/creation_projects.py') -Force
    if ((Get-FileHash $source).Hash -ne (Get-FileHash (Join-Path $newBackend 'app/creation_projects.py')).Hash) {throw 'Copy verification failed.'}
    Save-Status 'updating' 'Publishing 900-second brief call timeout; frontend unchanged.'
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
    Push-Location -LiteralPath $newBackend
    try {
        & $PythonExe -c 'from app.creation_projects import BRIEF_CALL_TIMEOUT; assert BRIEF_CALL_TIMEOUT == 900'
        if ($LASTEXITCODE -ne 0) {throw 'Brief timeout verification failed.'}
        Write-Output 'Brief timeout verified: 900 seconds'
    } finally {Pop-Location}
    Save-Status 'complete' 'Brief model timeout updated to 900 seconds; existing uploads and monitor features preserved.'
} catch {
    $failure = $_.Exception.Message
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
