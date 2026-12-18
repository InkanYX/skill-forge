param(
    [string]$StageName = 'ecom-lan-20261217',
    [string]$ReleasePrefix = 'ecom',
    [string]$VerificationScript = 'verify-ecom.py',
    [string]$ExpectedApiPath = '/api/creation-projects/workflows',
    [string]$CompletionMessage = 'Ecom single-image design and per-shot automatic/manual templates published; health and saved model configuration verified.'
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$stage = Join-Path $ProjectRoot ('.cache/' + $StageName)
$statusPath = Join-Path $stage 'publish-status.json'
$previousBackend = $BackendRoot
$pointer = Join-Path $RuntimeRoot 'backend-release-root.txt'
$destination = Join-Path $ProjectRoot 'frontend/dist'
$switched = $false
$frontendBackup = $null
function Save-Status([string]$state, [string]$message) {
    @{state=$state;message=$message;at=(Get-Date).ToString('o');url=$PublicUrl} | ConvertTo-Json | Set-Content $statusPath -Encoding UTF8
}
try {
    Save-Status 'preflight' 'Checking scoped release and active jobs.'
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {throw 'Administrator privileges required.'}
    if ($BackendRoot -ne (Get-Content (Join-Path $stage 'baseline-backend.txt') -Raw).Trim()) {throw 'Backend baseline changed.'}
    if ((Get-FileHash (Join-Path $destination 'index.html')).Hash -ne (Get-FileHash (Join-Path $stage 'baseline-index.html')).Hash) {throw 'Frontend baseline changed.'}
    if (-not (Test-Path (Join-Path $stage 'dist/index.html'))) {throw 'Frontend build missing.'}
    & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
    if ($LASTEXITCODE -ne 0) {throw 'Active business tasks; no services stopped.'}
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) {throw 'Saved model configuration check failed.'}
    $release = Join-Path $RuntimeRoot ('releases/' + $ReleasePrefix + '-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    New-Item -ItemType Directory $release | Out-Null
    $newBackend = Join-Path $release 'backend'
    Copy-Item -LiteralPath (Join-Path $stage 'backend') -Destination $newBackend -Recurse
    $previousBackend | Set-Content (Join-Path $release 'previous-backend-root.txt') -Encoding UTF8
    $frontendBackup = Join-Path $RuntimeRoot ('backups/frontend-before-' + $ReleasePrefix + '-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.zip')
    Compress-Archive -Path (Join-Path $destination '*') -DestinationPath $frontendBackup
    Save-Status 'updating' 'Backing up data and configuration, then restarting scoped release.'
    $newBackend | Set-Content $pointer -Encoding UTF8
    $switched = $true
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
    if ($LASTEXITCODE -ne 0) {throw 'Backend updater failed.'}
    $ready = $false
    for ($attempt=0; $attempt -lt 45; $attempt++) {
        try {if ((Invoke-RestMethod "$PublicUrl/api/health" -TimeoutSec 2).status -eq 'ok') {$ready=$true;break}} catch {}
        Start-Sleep -Seconds 1
    }
    if (-not $ready) {throw 'Backend health verification failed.'}
    $schema = Invoke-RestMethod ("http://127.0.0.1:{0}/openapi.json" -f $Settings.ApiPort) -TimeoutSec 15
    if (-not $schema.paths.$ExpectedApiPath) {throw 'Expected API missing.'}
    & $PythonExe (Join-Path $PSScriptRoot $VerificationScript) $newBackend
    if ($LASTEXITCODE -ne 0) {throw 'Ecom contract verification failed.'}
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) {throw 'Saved configuration verification failed.'}
    Get-ChildItem (Join-Path $stage 'dist/assets') -File | ForEach-Object {Copy-Item $_.FullName (Join-Path $destination 'assets') -Force}
    Copy-Item (Join-Path $stage 'dist/index.html') (Join-Path $destination 'index.html') -Force
    $live = (Invoke-WebRequest -UseBasicParsing "$PublicUrl/" -TimeoutSec 15).Content
    $index = Get-Content (Join-Path $stage 'dist/index.html') -Raw
    foreach ($match in [regex]::Matches($index, '/assets/([^"'']+\.(?:js|css))')) {
        $asset = $match.Groups[1].Value
        if (-not $live.Contains($asset)) {throw 'Published frontend mismatch.'}
        if ((Invoke-WebRequest -UseBasicParsing "$PublicUrl/assets/$asset" -TimeoutSec 15).StatusCode -ne 200) {throw 'Frontend asset unavailable.'}
        if ((Get-FileHash (Join-Path $stage "dist/assets/$asset")).Hash -ne (Get-FileHash (Join-Path $destination "assets/$asset")).Hash) {throw 'Published asset checksum mismatch.'}
    }
    Save-Status 'complete' $CompletionMessage
} catch {
    $failure = $_.Exception.Message
    if ($switched) {
        try {
            & (Join-Path $PSScriptRoot 'stop.ps1') -Component Api
            $previousBackend | Set-Content $pointer -Encoding UTF8
            if ($frontendBackup) {Expand-Archive -LiteralPath $frontendBackup -DestinationPath $destination -Force}
            Start-ScheduledTask -TaskName $ApiTaskName
        } catch {$failure += ' Rollback needs inspection: ' + $_.Exception.Message}
    }
    Save-Status 'failed' $failure
    Write-Error $failure
    exit 1
}
