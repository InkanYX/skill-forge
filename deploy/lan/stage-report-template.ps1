param(
    [string]$StageName = 'report-template-v3-20261217',
    [string]$BaselineName = 'reddit-browser-release-20261217'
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
foreach ($file in @('joint_research.py','joint_research_report.py','joint_report_layout.py','joint_report_validation.py','joint_report_template.py','joint_report_reference_html.py','joint_report_data.py','joint_keyword_data.py','joint_market_data.py','joint_report_context.py','joint_collection_context.py','joint_research_skills.py','joint_enrichment_plan.py','joint_market_dimensions.py','joint_keyword_depth.py','joint_sampling.py')) {
    Copy-Item (Join-Path $ProjectRoot ('backend/app/'+$file)) (Join-Path $stage ('backend/app/'+$file)) -Force
}
foreach ($file in @('website-report-profile.md','provenance.json','sellersprite-amazon-research/SKILL.md','sellersprite-amazon-research/comprehensive/market-analysis.md','sellersprite-amazon-research/comprehensive/review-insights.md','sellersprite-amazon-research/reference/tools_index.md','xiyou-insight/SKILL.md')) {
    Copy-Item (Join-Path $ProjectRoot ('backend/resources/research-skills/'+$file)) (Join-Path $stage ('backend/resources/research-skills/'+$file)) -Force
}
Copy-Item (Join-Path $baseline 'src') (Join-Path $stage 'src') -Recurse
Copy-Item (Join-Path $ProjectRoot 'frontend/src/MarketResearch.tsx') (Join-Path $stage 'src/MarketResearch.tsx') -Force
foreach ($file in @('index.html','package.json','tsconfig.app.json','tsconfig.json','tsconfig.node.json','vite.config.ts')) {
    Copy-Item (Join-Path $baseline $file) (Join-Path $stage $file)
}
New-Item -ItemType Junction -Path (Join-Path $stage 'node_modules') -Target (Join-Path $ProjectRoot 'frontend/node_modules') | Out-Null
Write-Output 'Fixed report template staged; live services and existing report versions are unchanged.'
