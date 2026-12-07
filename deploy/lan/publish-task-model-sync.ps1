. (Join-Path $PSScriptRoot 'common.ps1')
$statusPath = Join-Path $ProjectRoot '.cache\task-model-sync-deployment.json'
$logPath = Join-Path $ProjectRoot '.cache\task-model-sync-deployment.log'
$phase = 'waiting-for-idle'
function Save-TaskModelStatus([string]$State, [string]$Message) {
    @{state=$State;phase=$phase;message=$Message;at=(Get-Date).ToString('o');url=$PublicUrl} |
        ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
}
Start-Transcript -Path $logPath -Append | Out-Null
try {
    Save-TaskModelStatus 'running' 'Waiting for existing tasks to finish; no active request will be interrupted.'
    while ($true) {
        & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
        if ($LASTEXITCODE -eq 0) { break }
        Start-Sleep -Seconds 15
    }
    $phase = 'deployment'
    Save-TaskModelStatus 'running' 'Backing up and publishing tested backend and reviewed frontend.'
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'publish-sales-exploration.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Deployment failed; brief restart not submitted.' }
    $phase = 'account-model-synchronization'
    Save-TaskModelStatus 'running' 'Synchronizing existing owned projects and queued tasks with personal defaults.'
    & $PythonExe (Join-Path $PSScriptRoot 'sync-task-models.py')
    if ($LASTEXITCODE -ne 0) { throw 'Task model synchronization failed; brief restart not submitted.' }
    $phase = 'gsy-brief-restart'
    Save-TaskModelStatus 'deployed' 'Latest failed gsy brief will be restarted once using current planning model.'
    & $PythonExe (Join-Path $PSScriptRoot 'restart-latest-brief.py') ganshuyu '90ac8797-bada-40be-9702-079e7287ce86' (Join-Path $ProjectRoot '.cache\gsy-brief-restart-20261204.json')
    if ($LASTEXITCODE -ne 0) { throw 'Brief restart did not complete; inspect saved task before resubmitting.' }
    $result = Get-Content -LiteralPath (Join-Path $ProjectRoot '.cache\gsy-brief-restart-20261204.json') -Raw | ConvertFrom-Json
    if ($result.status -ne 'succeeded') { throw "The restarted brief ended with status: $($result.status)" }
    $phase = 'complete'
    Save-TaskModelStatus 'complete' 'Account model synchronization deployed and latest gsy brief regenerated successfully.'
} catch {
    Save-TaskModelStatus 'failed' $_.Exception.Message
    Write-Error $_
    exit 1
} finally { Stop-Transcript | Out-Null }
