. (Join-Path $PSScriptRoot 'common.ps1')
$statusPath = Join-Path $ProjectRoot '.cache\planning-concurrency-deployment.json'
$logPath = Join-Path $ProjectRoot '.cache\planning-concurrency-deployment.log'
$phase = 'postgresql-tests'
function Save-PlanningStatus([string]$State, [string]$Message) {
    @{state=$State;phase=$phase;message=$Message;at=(Get-Date).ToString('o');url=$PublicUrl} |
        ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
}
Start-Transcript -Path $logPath -Append | Out-Null
try {
    Save-PlanningStatus 'running' 'Testing concurrent planning in an isolated PostgreSQL schema; no provider calls.'
    $env:SKILL_FORGE_SCHEDULER_TEST_POSTGRES = $env:DATABASE_URL
    Push-Location -LiteralPath $BackendRoot
    try {
        $testTemp = Join-Path $ProjectRoot ('.cache\pytest-planning-postgres-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
        & $PythonExe -m pytest tests/test_creation_scheduler.py -q --tb=short --basetemp=$testTemp
        if ($LASTEXITCODE -ne 0) { throw 'PostgreSQL planning concurrency tests failed; service not restarted.' }
    } finally {
        Pop-Location
        Remove-Item Env:\SKILL_FORGE_SCHEDULER_TEST_POSTGRES -ErrorAction SilentlyContinue
    }
    $phase = 'waiting-for-idle'
    Save-PlanningStatus 'running' 'Waiting for existing business tasks to finish before restarting.'
    while ($true) {
        & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
        if ($LASTEXITCODE -eq 0) { break }
        Start-Sleep -Seconds 15
    }
    $phase = 'backup-and-update'
    Save-PlanningStatus 'running' 'Backing up production data and encryption keys, then updating the API.'
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Backend updater failed; inspect deployment logs.' }
    $phase = 'health-verification'
    Save-PlanningStatus 'running' 'Verifying the restarted API and persisted model credentials.'
    $healthy = $false
    for ($attempt=0; $attempt -lt 45; $attempt++) {
        try {
            $health = Invoke-RestMethod -Uri "$PublicUrl/api/health" -TimeoutSec 3
            if ($health.status -eq 'ok') { $healthy=$true;break }
        } catch { }
        Start-Sleep -Seconds 1
    }
    if (-not $healthy) { throw 'Production API health verification timed out.' }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) { throw 'Persisted credential verification failed.' }
    $phase = 'complete'
    Save-PlanningStatus 'complete' 'Planning concurrency deployed: four global slots, one per account; health and credentials verified.'
} catch {
    Save-PlanningStatus 'failed' $_.Exception.Message
    Write-Error $_
    exit 1
} finally {
    Stop-Transcript | Out-Null
}
