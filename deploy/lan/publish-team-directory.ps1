param([switch]$AnalysisReadFix,[switch]$SharedVersionFix)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$stage = Join-Path $ProjectRoot $(if ($SharedVersionFix) { '.cache\shared-version-release' } elseif ($AnalysisReadFix) { '.cache\team-versions-lan-release' } else { '.cache\team-directory-release' })
$destination = Join-Path $ProjectRoot 'frontend\dist'
$pointer = Join-Path $RuntimeRoot 'backend-release-root.txt'
$previousBackend = $BackendRoot
$statusPath = Join-Path $ProjectRoot $(if ($SharedVersionFix) { '.cache\shared-version-publish-status.json' } elseif ($AnalysisReadFix) { '.cache\analysis-read-publish-status.json' } else { '.cache\team-directory-publish-status.json' })
$switched = $false
$frontendBackup = $null
function Save-Status([string]$state, [string]$message) {
    @{state=$state;message=$message;at=(Get-Date).ToString('o');url=$PublicUrl} | ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
}
function Assets([string]$index) {
    @([regex]::Matches($index, '/assets/([^"'']+\.(?:js|css))') | ForEach-Object { $_.Groups[1].Value })
}
try {
    Save-Status 'running' 'Checking baseline and active business tasks.'
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator privileges required.' }
    if ($AnalysisReadFix -and $previousBackend -ne (Get-Content (Join-Path $stage 'analysis-baseline-backend.txt') -Raw).Trim()) { throw 'Production backend changed; review differences before publishing.' }
    if ($SharedVersionFix -and $previousBackend -ne (Get-Content (Join-Path $stage 'baseline-backend.txt') -Raw).Trim()) { throw 'Production backend changed; restage first.' }
    $baselineAssets = Assets (Get-Content (Join-Path $stage 'baseline-dist\index.html') -Raw)
    $live = (Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/" -TimeoutSec 15).Content
    if ($baselineAssets.Count -lt 2) { throw 'Missing baseline.' }
    foreach ($asset in $baselineAssets) {
        if (-not $live.Contains($asset) -or (Get-FileHash (Join-Path $stage "baseline-dist\assets\$asset")).Hash -ne (Get-FileHash (Join-Path $destination "assets\$asset")).Hash) { throw 'Production frontend changed; restage first.' }
    }
    $assets = Assets (Get-Content (Join-Path $stage 'dist\index.html') -Raw)
    if ($assets.Count -lt 2) { throw 'Incomplete build.' }
    if ($SharedVersionFix) {
        $probeOut=Join-Path $ProjectRoot '.cache\shared-version-idle.json'
        $probeErr=Join-Path $ProjectRoot '.cache\shared-version-idle.err'
        while ($true) {
            $probe=Start-Process -FilePath $PythonExe -ArgumentList ('"'+(Join-Path $PSScriptRoot 'check-idle.py')+'"') -WindowStyle Hidden -Wait -PassThru -RedirectStandardOutput $probeOut -RedirectStandardError $probeErr
            if ($probe.ExitCode -eq 0) {break}
            if ($probe.ExitCode -ne 1 -or (Get-Content $probeErr -Raw)) {throw 'Idle check failed; inspect probe log.'}
            Save-Status 'waiting' 'Waiting for active business work; no tasks interrupted.'
            Start-Sleep -Seconds 5
        }
        if ($previousBackend -ne (Get-Content $pointer -Raw).Trim()) {throw 'Backend changed while waiting; restage first.'}
    } else {
        & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
        if ($LASTEXITCODE -ne 0) { throw 'Business tasks active; no services stopped.' }
    }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) { throw 'Saved configuration check failed.' }
    $release = Join-Path $RuntimeRoot (('releases\' + $(if ($SharedVersionFix) { 'shared-versions-' } elseif ($AnalysisReadFix) { 'analysis-read-' } else { 'team-directory-' })) + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    $newBackend = Join-Path $release 'backend'
    New-Item -ItemType Directory -Path $release | Out-Null
    Copy-Item -LiteralPath $previousBackend -Destination $newBackend -Recurse
    $previousBackend | Set-Content (Join-Path $release 'previous-backend-root.txt') -Encoding UTF8
    $backendFiles = if ($AnalysisReadFix) { @('app\creation_materials.py','app\creation_projects.py','app\skill_agent.py') } else { @('app\team_sharing.py') }
    foreach ($relative in $backendFiles) {
        $sourceRoot = if ($AnalysisReadFix -or $SharedVersionFix) { Join-Path $stage 'backend' } else { Join-Path $ProjectRoot 'backend' }
        $source = Join-Path $sourceRoot $relative
        $target = Join-Path $newBackend $relative
        Copy-Item -LiteralPath $source -Destination $target -Force
        if ((Get-FileHash $source).Hash -ne (Get-FileHash $target).Hash) { throw 'Backend copy mismatch.' }
    }
    if ($AnalysisReadFix) {
        & $PythonExe (Join-Path $PSScriptRoot 'verify-analysis-read.py') $newBackend
        if ($LASTEXITCODE -ne 0) { throw 'Analysis release verification failed.' }
    }
    if ($SharedVersionFix) {
        & $PythonExe (Join-Path $PSScriptRoot 'verify-shared-versions.py') $newBackend
        if ($LASTEXITCODE -ne 0) {throw 'Shared-version release verification failed.'}
    }
    Save-Status 'running' 'Backing up database and configuration, restarting scoped backend.'
    $newBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
    $switched = $true
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Backend update failed.' }
    $ready = $false
    for ($attempt=0; $attempt -lt 45; $attempt++) {
        try { if ((Invoke-RestMethod "$PublicUrl/api/health" -TimeoutSec 2).status -eq 'ok') { $ready=$true; break } } catch {}
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw 'API health check failed.' }
    $schema = Invoke-RestMethod ("http://127.0.0.1:{0}/openapi.json" -f $Settings.ApiPort) -TimeoutSec 15
    if (-not $schema.paths.'/api/team-shares/directory') { throw 'Team directory API missing.' }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) { throw 'Saved configuration verification failed.' }
    $frontendBackup = Join-Path $RuntimeRoot ('backups\frontend-before-team-directory-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.zip')
    Compress-Archive -Path (Join-Path $destination '*') -DestinationPath $frontendBackup
    Get-ChildItem (Join-Path $stage 'dist\assets') -File | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $destination 'assets') -Force }
    Copy-Item (Join-Path $stage 'dist\index.html') (Join-Path $destination 'index.html') -Force
    $live = (Invoke-WebRequest -UseBasicParsing "$PublicUrl/" -TimeoutSec 15).Content
    foreach ($asset in $assets) {
        if (-not $live.Contains($asset)) { throw 'Frontend version mismatch.' }
        if ((Invoke-WebRequest -UseBasicParsing "$PublicUrl/assets/$asset" -TimeoutSec 15).StatusCode -ne 200) { throw 'Frontend asset unavailable.' }
        if ((Get-FileHash (Join-Path $stage "dist\assets\$asset")).Hash -ne (Get-FileHash (Join-Path $destination "assets\$asset")).Hash) { throw 'Frontend hash mismatch.' }
    }
    Save-Status 'complete' $(if ($SharedVersionFix) { '2 GiB shared bundles, 1000-item flat list, deletion synchronization and visible publication errors published. Database and configuration backed up.' } elseif ($AnalysisReadFix) { 'Analysis material coverage, bounded progress-aware continuation, 600-second requests and team image version selection published. Database and configuration backed up.' } else { 'Account, product and image-plan directory published. Database and configuration backed up and preserved.' })
} catch {
    $failure = $_.Exception.Message
    try {
        if ($switched) {
            & (Join-Path $PSScriptRoot 'stop.ps1') -Component Api
            $previousBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
            Start-ScheduledTask -TaskName $ApiTaskName
            if ($frontendBackup) { Expand-Archive -LiteralPath $frontendBackup -DestinationPath $destination -Force }
        }
    } catch { $failure += ' Rollback needs inspection: ' + $_.Exception.Message }
    Save-Status 'failed' $failure
    Write-Error $failure
    exit 1
}
