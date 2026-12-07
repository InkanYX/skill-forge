. (Join-Path $PSScriptRoot 'common.ps1')
$statusPath = Join-Path $ProjectRoot '.cache\image-retry-deployment.json'
try {
    @{state='deploying';at=(Get-Date).ToString('o')} | ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'publish-sales-exploration.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Deployment failed; no account retries submitted.' }
    $live = Invoke-WebRequest -UseBasicParsing -Uri "$PublicUrl/" -TimeoutSec 10
    $reviewed = Get-Content -LiteralPath (Join-Path $ProjectRoot '.cache\sales-exploration-build\index.html') -Raw
    $js = [regex]::Match($reviewed, '/assets/[^"'']+\.js').Value
    if (-not $js -or -not $live.Content.Contains($js)) { throw 'New frontend verification failed.' }
    @{state='deployed';url=$PublicUrl;asset=$js;at=(Get-Date).ToString('o')} | ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
    & $PythonExe (Join-Path $PSScriptRoot 'retry-account-images.py') ganshuyu 'be2ce8a1-34a9-4d76-b2b1-d81fc916ce6b' (Join-Path $ProjectRoot '.cache\gsy-retry-20261204.json')
    if ($LASTEXITCODE -ne 0) { throw 'Account retry operation interrupted; inspect saved operation before resuming.' }
} catch {
    @{state='failed';message=$_.Exception.Message;at=(Get-Date).ToString('o')} | ConvertTo-Json | Set-Content -LiteralPath $statusPath -Encoding UTF8
    exit 1
}
