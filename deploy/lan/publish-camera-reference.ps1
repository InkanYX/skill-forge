$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$previousBackend = $BackendRoot
$pointer = Join-Path $RuntimeRoot 'backend-release-root.txt'
$stage = Join-Path $ProjectRoot '.cache/camera-reference-release'
$statusPath = Join-Path $ProjectRoot '.cache/camera-reference-publish-status.json'
$switched = $false
function Save-Status([string]$state, [string]$message) {
    @{state=$state;message=$message;at=(Get-Date).ToString('o');url=$PublicUrl} | ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
}
try {
    Save-Status 'preflight' 'Checking camera reference compatibility release.'
    while ($true) {
        & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
        if ($LASTEXITCODE -eq 0) {break}
        Save-Status 'waiting' 'Waiting for business tasks to finish; no services stopped.'
        Start-Sleep -Seconds 10
    }
    if ($previousBackend -ne (Get-Content (Join-Path $stage 'baseline-backend.txt') -Raw).Trim() -or $previousBackend -ne (Get-Content -LiteralPath $pointer -Raw).Trim()) {throw 'Backend baseline changed.'}
    foreach ($name in @('creation_materials.py','creation_projects.py')) {
        if ((Get-FileHash (Join-Path $previousBackend "app/$name")).Hash -ne (Get-FileHash (Join-Path $stage "baseline-$name")).Hash) {throw 'Code baseline changed.'}
    }
    $release = Join-Path $RuntimeRoot ('releases/camera-reference-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    New-Item -ItemType Directory -Path $release | Out-Null
    $newBackend = Join-Path $release 'backend'
    Copy-Item -LiteralPath $previousBackend -Destination $newBackend -Recurse
    $previousBackend | Set-Content (Join-Path $release 'previous-backend-root.txt') -Encoding UTF8
    foreach ($name in @('creation_materials.py','creation_projects.py')) {
        $source = Join-Path $stage "backend/app/$name"
        $target = Join-Path $newBackend "app/$name"
        Copy-Item -LiteralPath $source -Destination $target -Force
        if ((Get-FileHash $source).Hash -ne (Get-FileHash $target).Hash) {throw 'Copy verification failed.'}
    }
    Save-Status 'updating' 'Publishing 10MiB camera reference derivatives; backing up database and model configuration.'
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
    Save-Status 'restoring' 'Verifying original hashes and restoring only six fhx materials and pre-deletion analysis selection.'
    $restoreOutput = Join-Path $ProjectRoot '.cache/camera-reference-restore-result.json'
    $restoreError = Join-Path $ProjectRoot '.cache/camera-reference-restore-error.txt'
    $restore = Start-Process -FilePath $PythonExe -ArgumentList @((Join-Path $PSScriptRoot 'restore-fhx-materials.py'),'--apply') -WindowStyle Hidden -Wait -PassThru -RedirectStandardOutput $restoreOutput -RedirectStandardError $restoreError
    if ($restore.ExitCode -ne 0) {throw 'Targeted material restoration failed; inspect restoration diagnostic.'}
    if ((Invoke-RestMethod "$PublicUrl/api/health" -TimeoutSec 10).status -ne 'ok') {throw 'Final health check failed.'}
    Save-Status 'complete' 'Camera JPG/MPO references prepared within 10MiB; six fhx originals and pre-deletion analysis selection restored; model configuration preserved.'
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
