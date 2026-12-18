param(
    [string]$StageName = 'joint-research-lan-20261217',
    [string]$BaselineName = 'ecom-lan-20261217'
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
foreach ($file in @('joint_research.py','joint_research_report.py','joint_report_validation.py','joint_report_layout.py','joint_report_template.py','joint_report_reference_html.py','market_insights.py','main.py')) {
    Copy-Item (Join-Path $ProjectRoot ('backend/app/'+$file)) (Join-Path $stage ('backend/app/'+$file)) -Force
}
$skillSource = Join-Path $ProjectRoot 'backend/resources/research-skills'
$skillDestination = Join-Path $stage 'backend/resources/research-skills'
Get-ChildItem -LiteralPath $skillSource -Recurse -File | ForEach-Object {
    $relative = $_.FullName.Substring($skillSource.Length).TrimStart('\','/')
    $target = Join-Path $skillDestination $relative
    New-Item -ItemType Directory -Path (Split-Path -Parent $target) -Force | Out-Null
    Copy-Item -LiteralPath $_.FullName -Destination $target -Force
}
Copy-Item (Join-Path $baseline 'src') (Join-Path $stage 'src') -Recurse
foreach ($file in @('App.tsx','MarketResearch.tsx','market-research.css')) {
    Copy-Item (Join-Path $ProjectRoot ('frontend/src/'+$file)) (Join-Path $stage ('src/'+$file)) -Force
}
foreach ($file in @('index.html','package.json','tsconfig.app.json','tsconfig.json','tsconfig.node.json','vite.config.ts')) {
    Copy-Item (Join-Path $baseline $file) (Join-Path $stage $file)
}
New-Item -ItemType Junction -Path (Join-Path $stage 'node_modules') -Target (Join-Path $ProjectRoot 'frontend/node_modules') | Out-Null
Write-Output 'Scoped joint research release staged.'
