# Publish explicit bundle attribution without replacing the existing frontend.
. (Join-Path $PSScriptRoot 'common.ps1')
$statusPath = Join-Path $ProjectRoot '.cache\sales-bundles-publish-status.json'
$phase = 'starting'
function Save-BundleStatus([string]$State, [string]$Message) {
    @{state=$State;phase=$phase;message=$Message;at=(Get-Date).ToString('o');url=$PublicUrl} |
        ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
}
Start-Transcript -Path (Join-Path $ProjectRoot '.cache\sales-bundles-publish.log') -Append | Out-Null
try {
    Save-BundleStatus 'running' 'Checking idle state and backing up production database and encryption configuration.'
    $phase = 'backend-update'
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Backend update failed; inspect the deployment update log.' }
    $phase = 'historical-attribution'
    Save-BundleStatus 'running' 'Updating historical report attribution using explicit combination SKU relationships.'
    & $PythonExe (Join-Path $PSScriptRoot 'sync-report-attribution.py') --apply
    if ($LASTEXITCODE -ne 0) { throw 'Historical attribution synchronization failed.' }
    $phase = 'verification'
    & $PythonExe (Join-Path $PSScriptRoot 'sync-report-attribution.py')
    if ($LASTEXITCODE -ne 0) { throw 'Attribution integrity verification failed.' }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) { throw 'Model configuration verification failed.' }
    $healthy = $false
    for ($attempt=0; $attempt -lt 15; $attempt++) {
        try {
            $response = Invoke-RestMethod -Uri "$PublicUrl/api/health" -TimeoutSec 3
            if ($response.status -eq 'ok') { $healthy=$true;break }
        } catch { }
        Start-Sleep -Seconds 1
    }
    if (-not $healthy) { throw 'LAN API health verification failed.' }
    $page = Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/" -TimeoutSec 10
    if ($page.StatusCode -ne 200) { throw 'LAN frontend verification failed.' }
    $phase = 'complete'
    Save-BundleStatus 'complete' 'Explicit combination SKU attribution is live; historical reports synchronized, source metrics and model configurations verified.'
    Write-Output "Bundle attribution update complete: $PublicUrl"
} catch {
    Save-BundleStatus 'failed' $_.Exception.Message
    Write-Error $_
    exit 1
} finally { Stop-Transcript | Out-Null }
