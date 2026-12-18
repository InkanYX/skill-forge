$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$stage=Join-Path $ProjectRoot '.cache\analysis-summary-release'
$statusPath=Join-Path $ProjectRoot '.cache\analysis-summary-publish-status.json'
$pointer=Join-Path $RuntimeRoot 'backend-release-root.txt'
$previousBackend=$BackendRoot
$destination=Join-Path $ProjectRoot 'frontend\dist'
$apiStopped=$false; $switched=$false; $frontendBackup=$null
function Save-Status([string]$state,[string]$message) {
    @{state=$state;message=$message;at=(Get-Date).ToString('o');url=$PublicUrl} | ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
}
function Assets([string]$index) {
    @([regex]::Matches($index,'/assets/([^"'']+\.(?:js|css))') | ForEach-Object {$_.Groups[1].Value})
}
try {
    Save-Status 'preflight' 'Checking scoped release and authorized analysis.'
    $identity=[Security.Principal.WindowsIdentity]::GetCurrent()
    $admin=New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $admin.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {throw 'Administrator privileges required.'}
    if ($previousBackend -ne (Get-Content (Join-Path $stage 'baseline-backend.txt') -Raw).Trim()) {throw 'Backend baseline changed; restage first.'}
    $baselineAssets=Assets (Get-Content (Join-Path $stage 'baseline-dist\index.html') -Raw)
    $newAssets=Assets (Get-Content (Join-Path $stage 'dist\index.html') -Raw)
    if ($baselineAssets.Count -lt 2 -or $newAssets.Count -lt 2) {throw 'Frontend build incomplete.'}
    foreach ($asset in $baselineAssets) {
        if ((Get-FileHash (Join-Path $destination "assets\$asset")).Hash -ne (Get-FileHash (Join-Path $stage "baseline-dist\assets\$asset")).Hash) {throw 'Frontend baseline changed.'}
    }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-analysis-summary.py') (Join-Path $stage 'backend')
    if ($LASTEXITCODE -ne 0) {throw 'Release checks failed.'}
    # Wait for other accounts; only ljh's explicitly authorized analysis may be interrupted.
    $pauseScript=Join-Path $PSScriptRoot 'pause-ljh-analysis.py'
    $probeOut=Join-Path $ProjectRoot '.cache\analysis-summary-pause-check.json'
    $probeErr=Join-Path $ProjectRoot '.cache\analysis-summary-pause-check.err'
    while ($true) {
        $probe=Start-Process -FilePath $PythonExe -ArgumentList ('"'+$pauseScript+'" "'+$previousBackend+'"') -WindowStyle Hidden -Wait -PassThru -RedirectStandardOutput $probeOut -RedirectStandardError $probeErr
        if ($probe.ExitCode -eq 0) {break}
        $reason=Get-Content $probeErr -Raw
        if (-not $reason.Contains('Other business tasks active')) {throw 'Authorized pause check failed; inspect probe log.'}
        Save-Status 'waiting' 'Waiting for other accounts to finish; ljh analysis is the only authorized interruption.'
        Start-Sleep -Seconds 5
    }
    if ($previousBackend -ne (Get-Content $pointer -Raw).Trim()) {throw 'Production baseline changed while waiting.'}
    $release=Join-Path $RuntimeRoot ('releases\analysis-summary-'+(Get-Date -Format 'yyyyMMdd-HHmmss'))
    $newBackend=Join-Path $release 'backend'
    New-Item -ItemType Directory -Path $release | Out-Null
    Copy-Item -LiteralPath $previousBackend -Destination $newBackend -Recurse
    $previousBackend | Set-Content (Join-Path $release 'previous-backend-root.txt') -Encoding UTF8
    foreach ($relative in @('app\product_research.py','app\analysis_pipeline.py','app\creation_projects.py','app\batch_trash.py')) {
        $from=Join-Path (Join-Path $stage 'backend') $relative
        $to=Join-Path $newBackend $relative
        Copy-Item -LiteralPath $from -Destination $to -Force
        if ((Get-FileHash $from).Hash -ne (Get-FileHash $to).Hash) {throw 'Backend file copy mismatch.'}
    }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-analysis-summary.py') $newBackend
    if ($LASTEXITCODE -ne 0) {throw 'Copied release checks failed.'}
    $frontendBackup=Join-Path $RuntimeRoot ('backups\frontend-before-analysis-summary-'+(Get-Date -Format 'yyyyMMdd-HHmmss')+'.zip')
    Compress-Archive -Path (Join-Path $destination '*') -DestinationPath $frontendBackup
    # Verify the exact API process before stopping it. The usual stop script
    # deliberately refuses active work; here only the authorized target is allowed.
    $serverId=[int](Get-Content (Join-Path $RuntimeRoot 'pids\api.pid') -Raw).Trim()
    $server=Get-CimInstance Win32_Process -Filter "ProcessId=$serverId"
    $recordedAt=(Get-Item (Join-Path $RuntimeRoot 'pids\api.pid')).LastWriteTime
    if (-not $server -or $server.Name -ne 'python.exe' -or $server.CommandLine -notlike '*uvicorn app.main:app*' -or [Math]::Abs(($server.CreationDate-$recordedAt).TotalSeconds) -gt 15) {throw 'API process identity mismatch.'}
    # Windows virtualenv launchers may own the uvicorn listener in a child process.
    $apiTargets=@($serverId)
    $processSnapshot=@(Get-CimInstance Win32_Process)
    for ($index=0;$index -lt $apiTargets.Count;$index++) {
        $parentId=$apiTargets[$index]
        $apiTargets+=@($processSnapshot | Where-Object {$_.ParentProcessId -eq $parentId} | Select-Object -ExpandProperty ProcessId)
    }
    foreach ($listener in @(Get-NetTCPConnection -State Listen -LocalPort $Settings.ApiPort -ErrorAction SilentlyContinue)) {
        if ($listener.OwningProcess -notin $apiTargets) {throw 'API listener ownership mismatch.'}
    }
    $probe=Start-Process -FilePath $PythonExe -ArgumentList ('"'+$pauseScript+'" "'+$previousBackend+'"') -WindowStyle Hidden -Wait -PassThru -RedirectStandardOutput $probeOut -RedirectStandardError $probeErr
    if ($probe.ExitCode -ne 0) {throw 'Other business work started before maintenance; no tasks stopped.'}
    Save-Status 'updating' 'Stopping authorized analysis, preserving checkpoints and updating scoped release.'
    Stop-ScheduledTask -TaskName $ApiTaskName
    foreach ($targetId in @($apiTargets | Sort-Object -Descending)) {Stop-Process -Id $targetId -Force -ErrorAction SilentlyContinue}
    $apiStopped=$true
    Start-Sleep -Seconds 1
    if (Get-NetTCPConnection -State Listen -LocalPort $Settings.ApiPort -ErrorAction SilentlyContinue) {throw 'API port not released.'}
    & $PythonExe $pauseScript $previousBackend --pause
    if ($LASTEXITCODE -ne 0) {throw 'Could not preserve authorized pause state.'}
    $newBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
    $switched=$true
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
    if ($LASTEXITCODE -ne 0) {throw 'Backend update failed.'}
    $ready=$false
    for ($attempt=0;$attempt -lt 60;$attempt++) {
        try {if ((Invoke-RestMethod "$PublicUrl/api/health" -TimeoutSec 2).status -eq 'ok') {$ready=$true;break}} catch {}
        Start-Sleep -Seconds 1
    }
    if (-not $ready) {throw 'API health check failed.'}
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) {throw 'Saved model configuration check failed.'}
    Get-ChildItem (Join-Path $stage 'dist\assets') -File | ForEach-Object {Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $destination 'assets') -Force}
    Copy-Item (Join-Path $stage 'dist\index.html') (Join-Path $destination 'index.html') -Force
    $live=(Invoke-WebRequest -UseBasicParsing "$PublicUrl/" -TimeoutSec 15).Content
    foreach ($asset in $newAssets) {
        if (-not $live.Contains($asset)) {throw 'Frontend index mismatch.'}
        if ((Invoke-WebRequest -UseBasicParsing "$PublicUrl/assets/$asset" -TimeoutSec 15).StatusCode -ne 200) {throw 'Frontend asset unavailable.'}
        if ((Get-FileHash (Join-Path $stage "dist\assets\$asset")).Hash -ne (Get-FileHash (Join-Path $destination "assets\$asset")).Hash) {throw 'Frontend hash mismatch.'}
    }
    Save-Status 'complete' 'Analysis candidate save fix and uncertain old-version deletion published; database and configuration backed up.'
} catch {
    $failure=$_.Exception.Message
    if ($apiStopped) {
        try {
            if ($switched) {& (Join-Path $PSScriptRoot 'stop.ps1') -Component Api}
            $previousBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
            if ($frontendBackup) {Expand-Archive -LiteralPath $frontendBackup -DestinationPath $destination -Force}
            Start-ScheduledTask -TaskName $ApiTaskName
        } catch {$failure+=' Rollback needs inspection: '+$_.Exception.Message}
    }
    Save-Status 'failed' $failure
    Write-Error $failure
    exit 1
}
