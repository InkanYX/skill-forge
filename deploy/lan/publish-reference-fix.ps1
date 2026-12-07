param([switch]$FinalPromptPriority, [switch]$ConfirmedExecution, [switch]$VisualQuality, [switch]$BriefJsonFix)
. (Join-Path $PSScriptRoot 'common.ps1')
$statusName = if ($BriefJsonFix) { 'brief-json-publish-status.json' } elseif ($VisualQuality) { 'visual-quality-publish-status.json' } elseif ($ConfirmedExecution) { 'confirmed-execution-publish-status.json' } elseif ($FinalPromptPriority) { 'final-prompt-publish-status.json' } else { 'reference-fix-publish-status.json' }
$statusFile = Join-Path $ProjectRoot ('.cache\' + $statusName)
function Save-ReferenceFixStatus([string]$State, [string]$Message) {
    @{state=$State;message=$Message;at=(Get-Date).ToString('o');url=$PublicUrl} |
        ConvertTo-Json | Set-Content -LiteralPath $statusFile -Encoding UTF8
}
try {
    Save-ReferenceFixStatus 'running' 'Backing up configuration and database, checking idle state and restarting API.'
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Backend publication failed.' }
    & $PythonExe -X utf8 (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) { throw 'Encrypted model configuration verification failed.' }
    $healthy = $false
    for ($attempt=0; $attempt -lt 20; $attempt++) {
        try {
            $health = Invoke-RestMethod -Uri "$PublicUrl/api/health" -TimeoutSec 3
            if ($health.status -eq 'ok') { $healthy=$true; break }
        } catch { }
        Start-Sleep -Seconds 1
    }
    if (-not $healthy) { throw 'Live API health verification failed.' }
    $page = Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/" -TimeoutSec 10
    if ($page.StatusCode -ne 200) { throw 'LAN frontend verification failed.' }
    $completionMessage = if ($BriefJsonFix) {
        'Brief JSON syntax repair and per-shot card corrections published. Database and configuration backed up; saved model credentials, API health and LAN page verified. No failed jobs were retried.'
    } elseif ($VisualQuality) {
        'Visual quality planning, approved style anchors, high quality PNG defaults and visual review published. API and LAN page verified. No paid generation requests were made.'
    } elseif ($ConfirmedExecution) {
        'Confirmed prompts execute directly without text or vision preparation; system design markers accepted; post-generation review retained. API and LAN page verified. Failed jobs were not retried.'
    } elseif ($FinalPromptPriority) {
        'Final submitted prompt priority published; API and LAN page verified. Failed jobs were not retried.'
    } else {
        'Reference list preparation fix published; API and LAN page verified. Failed jobs were not retried.'
    }
    Save-ReferenceFixStatus 'complete' $completionMessage
} catch {
    Save-ReferenceFixStatus 'failed' $_.Exception.Message
    exit 1
}
