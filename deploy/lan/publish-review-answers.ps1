$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$stage = Join-Path $ProjectRoot '.cache\review-answers-release'
$statusPath = Join-Path $ProjectRoot '.cache\review-answers-publish-status.json'
$previousBackend = $BackendRoot
$pointer = Join-Path $RuntimeRoot 'backend-release-root.txt'
$destination = Join-Path $ProjectRoot 'frontend\dist'
$switched = $false
$frontendBackup = $null
function Save-Status([string]$state, [string]$message) {
    @{state=$state;message=$message;at=(Get-Date).ToString('o');url=$PublicUrl} | ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
}
function Assets([string]$index) {
    @([regex]::Matches($index, '/assets/([^"'']+\.(?:js|css))') | ForEach-Object {$_.Groups[1].Value})
}
try {
    Save-Status 'preflight' 'Checking idle jobs and scoped review-answer release.'
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {throw 'Administrator privileges required.'}
    if ($previousBackend -ne (Get-Content (Join-Path $stage 'baseline-backend.txt') -Raw).Trim()) {throw 'Backend baseline changed.'}
    $live = (Invoke-WebRequest -UseBasicParsing "$PublicUrl/" -TimeoutSec 15).Content
    foreach ($asset in (Assets (Get-Content (Join-Path $stage 'baseline-dist\index.html') -Raw))) {
        if (-not $live.Contains($asset) -or (Get-FileHash (Join-Path $destination "assets\$asset")).Hash -ne (Get-FileHash (Join-Path $stage "baseline-dist\assets\$asset")).Hash) {throw 'Frontend baseline changed.'}
    }
    $newAssets = Assets (Get-Content (Join-Path $stage 'dist\index.html') -Raw)
    if ($newAssets.Count -lt 2) {throw 'Frontend build incomplete.'}
    while ($true) {
        & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
        if ($LASTEXITCODE -eq 0) {break}
        Save-Status 'waiting' 'Waiting for business jobs; no service stopped.'
        Start-Sleep -Seconds 5
    }
    $release = Join-Path $RuntimeRoot ('releases\review-answers-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    $newBackend = Join-Path $release 'backend'
    New-Item -ItemType Directory -Path $release | Out-Null
    Copy-Item -LiteralPath $previousBackend -Destination $newBackend -Recurse
    $previousBackend | Set-Content (Join-Path $release 'previous-backend-root.txt') -Encoding UTF8
    foreach ($name in @('sellersprite.py','category_research.py','product_research.py','analysis_pipeline.py','creation_projects.py','analysis_questions.py')) {
        $source = Join-Path $stage "backend\app\$name"
        $target = Join-Path $newBackend "app\$name"
        Copy-Item -LiteralPath $source -Destination $target -Force
        if ((Get-FileHash $source).Hash -ne (Get-FileHash $target).Hash) {throw 'Backend copy mismatch.'}
    }
    $frontendBackup = Join-Path $RuntimeRoot ('backups\frontend-before-review-answers-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.zip')
    Compress-Archive -Path (Join-Path $destination '*') -DestinationPath $frontendBackup
    Save-Status 'updating' 'Backing up database and configuration; restarting scoped backend.'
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
    $schema = Invoke-RestMethod ("http://127.0.0.1:{0}/openapi.json" -f $Settings.ApiPort) -TimeoutSec 15
    if (-not $schema.paths.'/api/creation-projects/{identifier}/analysis-answers') {throw 'Answer API missing.'}
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) {throw 'Saved model configuration check failed.'}
    Get-ChildItem (Join-Path $stage 'dist\assets') -File | ForEach-Object {Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $destination 'assets') -Force}
    Copy-Item (Join-Path $stage 'dist\index.html') (Join-Path $destination 'index.html') -Force
    $live = (Invoke-WebRequest -UseBasicParsing "$PublicUrl/" -TimeoutSec 15).Content
    foreach ($asset in $newAssets) {
        if (-not $live.Contains($asset) -or (Invoke-WebRequest -UseBasicParsing "$PublicUrl/assets/$asset" -TimeoutSec 15).StatusCode -ne 200) {throw 'Frontend verification failed.'}
        if ((Get-FileHash (Join-Path $stage "dist\assets\$asset")).Hash -ne (Get-FileHash (Join-Path $destination "assets\$asset")).Hash) {throw 'Frontend hash mismatch.'}
    }
    Save-Status 'complete' 'Review contract fix, answer workflow and collapsible questions published; backups preserved.'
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
