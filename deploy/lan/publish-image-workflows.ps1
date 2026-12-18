$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$stage = Join-Path $ProjectRoot '.cache\image-workflows-lan-20261212'
$statusPath = Join-Path $ProjectRoot '.cache\image-workflows-lan-publish-status.json'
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
    Save-Status 'preflight' 'Checking scoped image workflows build and idle business jobs.'
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator privileges required.' }
    if ($previousBackend -ne (Get-Content (Join-Path $stage 'baseline-backend-root.txt') -Raw).Trim()) { throw 'Backend baseline changed; restage required.' }
    $live = (Invoke-WebRequest -UseBasicParsing "$PublicUrl/" -TimeoutSec 15).Content
    foreach ($asset in (Assets (Get-Content (Join-Path $stage 'baseline-dist\index.html') -Raw))) {
        if (-not $live.Contains($asset) -or (Get-FileHash (Join-Path $destination "assets\$asset")).Hash -ne (Get-FileHash (Join-Path $stage "baseline-dist\assets\$asset")).Hash) { throw 'Frontend baseline changed.' }
    }
    $newAssets = Assets (Get-Content (Join-Path $stage 'dist\index.html') -Raw)
    if ($newAssets.Count -lt 2) { throw 'Frontend build incomplete.' }
    & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
    if ($LASTEXITCODE -ne 0) { throw 'Business jobs active; no services stopped.' }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) { throw 'Saved model configuration unavailable.' }
    $release = Join-Path $RuntimeRoot ('releases\image-workflows-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    $newBackend = Join-Path $release 'backend'
    New-Item -ItemType Directory -Path $release | Out-Null
    Copy-Item -LiteralPath (Join-Path $stage 'backend') -Destination $newBackend -Recurse
    $previousBackend | Set-Content (Join-Path $release 'previous-backend-root.txt') -Encoding UTF8
    $frontendBackup = Join-Path $RuntimeRoot ('backups\frontend-before-image-workflows-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.zip')
    Compress-Archive -Path (Join-Path $destination '*') -DestinationPath $frontendBackup
    Save-Status 'updating' 'Backing up database/configuration and restarting reviewed backend.'
    $newBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
    $switched = $true
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'update-backend.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Backend update failed.' }
    $ready = $false
    for ($attempt=0; $attempt -lt 45; $attempt++) {
        try { if ((Invoke-RestMethod "$PublicUrl/api/health" -TimeoutSec 2).status -eq 'ok') { $ready=$true; break } } catch {}
        Start-Sleep -Seconds 1
    }
    if (-not $ready) { throw 'Backend health check failed.' }
    $schema = Invoke-RestMethod ("http://127.0.0.1:{0}/openapi.json" -f $Settings.ApiPort) -TimeoutSec 15
    if (-not $schema.paths.'/api/creation-projects/workflows') { throw 'Independent workflow API missing.' }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-image-workflows.py') $newBackend
    if ($LASTEXITCODE -ne 0) { throw 'Independent Skill activation or isolation verification failed.' }
    & $PythonExe (Join-Path $PSScriptRoot 'verify-model-keys.py')
    if ($LASTEXITCODE -ne 0) { throw 'Saved model configuration check failed.' }
    Get-ChildItem (Join-Path $stage 'dist\assets') -File | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $destination 'assets') -Force }
    Copy-Item (Join-Path $stage 'dist\index.html') (Join-Path $destination 'index.html') -Force
    $live = (Invoke-WebRequest -UseBasicParsing "$PublicUrl/" -TimeoutSec 15).Content
    foreach ($asset in $newAssets) {
        if (-not $live.Contains($asset) -or (Invoke-WebRequest -UseBasicParsing "$PublicUrl/assets/$asset" -TimeoutSec 15).StatusCode -ne 200) { throw 'Published frontend unavailable.' }
        if ((Get-FileHash (Join-Path $stage "dist\assets\$asset")).Hash -ne (Get-FileHash (Join-Path $destination "assets\$asset")).Hash) { throw 'Frontend content mismatch.' }
    }
    Save-Status 'complete' 'Independent baoyu/ecom workflows and reference evidence support published. Original workflow, data and model configuration preserved; no paid provider calls.'
} catch {
    $failure = $_.Exception.Message
    if ($switched) {
        try {
            & (Join-Path $PSScriptRoot 'stop.ps1') -Component Api
            $previousBackend | Set-Content -LiteralPath $pointer -Encoding UTF8
            if ($frontendBackup) { Expand-Archive -LiteralPath $frontendBackup -DestinationPath $destination -Force }
            Start-ScheduledTask -TaskName $ApiTaskName
        } catch { $failure += ' Rollback needs inspection: ' + $_.Exception.Message }
    }
    Save-Status 'failed' $failure
    Write-Error $failure
    exit 1
}
