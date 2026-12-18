param(
    [string]$StageName = 'reddit-browser-release-20261217',
    [string]$BaselineName = 'joint-chart-fix-release-20261217'
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$stage = Join-Path $ProjectRoot ('.cache/' + $StageName)
$baseline = Join-Path $ProjectRoot ('.cache/' + $BaselineName)
if (Test-Path $stage) { throw 'Staging directory already exists.' }
if ((Get-FileHash (Join-Path $baseline 'dist/index.html')).Hash -ne (Get-FileHash (Join-Path $ProjectRoot 'frontend/dist/index.html')).Hash) { throw 'Frontend baseline changed.' }
New-Item -ItemType Directory $stage | Out-Null
$BackendRoot | Set-Content (Join-Path $stage 'baseline-backend.txt') -Encoding UTF8
Copy-Item (Join-Path $ProjectRoot 'frontend/dist/index.html') (Join-Path $stage 'baseline-index.html')
Copy-Item -LiteralPath $BackendRoot -Destination (Join-Path $stage 'backend') -Recurse
foreach ($file in @('main.py','monitor_worker.py','reddit_browser.py')) {
    Copy-Item (Join-Path $ProjectRoot ('backend/app/' + $file)) (Join-Path $stage ('backend/app/' + $file)) -Force
}
Copy-Item (Join-Path $baseline 'src') (Join-Path $stage 'src') -Recurse
Copy-Item (Join-Path $ProjectRoot 'frontend/src/CategoryResearch.tsx') (Join-Path $stage 'src/CategoryResearch.tsx') -Force
foreach ($file in @('index.html','package.json','tsconfig.app.json','tsconfig.json','tsconfig.node.json','vite.config.ts')) {
    Copy-Item (Join-Path $baseline $file) (Join-Path $stage $file)
}
New-Item -ItemType Junction -Path (Join-Path $stage 'node_modules') -Target (Join-Path $ProjectRoot 'frontend/node_modules') | Out-Null
Write-Output 'Reddit monitor-browser release staged.'
