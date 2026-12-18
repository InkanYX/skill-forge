$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$previousBackend = $BackendRoot
$pointer = Join-Path $RuntimeRoot 'backend-release-root.txt'
$statusPath = Join-Path $ProjectRoot '.cache/mpo-upload-publish-status.json'
$switched = $false
function Save-Status([string]$state, [string]$message) {
    @{state=$state;message=$message;at=(Get-Date).ToString('o');url=$PublicUrl} | ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
}
try {
    Save-Status 'preflight' 'Checking idle tasks before scoped JPG upload release.'
    & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
    if ($LASTEXITCODE -ne 0) { throw 'Business tasks active; services unchanged.' }
    $source = Join-Path $ProjectRoot '.cache/mpo-upload-release/backend/app/creation_materials.py'
    $baseline = Join-Path $ProjectRoot '.cache/material-size-release/backend/app/creation_materials.py'
    if ((Get-FileHash (Join-Path $previousBackend 'app/creation_materials.py')).Hash -ne (Get-FileHash $baseline).Hash) { throw 'Upload baseline changed; restage required.' }
    $release = Join-Path $RuntimeRoot ('releases/mpo-upload-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    New-Item -ItemType Directory -Path $release | Out-Null
    $newBackend = Join-Path $release 'backend'
    Copy-Item -LiteralPath $previousBackend -Destination $newBackend -Recurse
    $previousBackend | Set-Content (Join-Path $release 'previous-backend-root.txt') -Encoding UTF8
    Copy-Item -LiteralPath $source -Destination (Join-Path $newBackend 'app/creation_materials.py') -Force
    if ((Get-FileHash $source).Hash -ne (Get-FileHash (Join-Path $newBackend 'app/creation_materials.py')).Hash) { throw 'Copy verification failed.' }
    Save-Status 'updating' 'Publishing only material validation; frontend unchanged.'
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
    Save-Status 'complete' 'Camera MPO/JPG compatibility published, actual supplied file verified; 200MB single and 500MB total limits preserved.'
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
