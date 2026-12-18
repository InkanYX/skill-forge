$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$stage = Join-Path $ProjectRoot '.cache/ecom-lan-20261217'
if (Test-Path $stage) {throw 'Staging directory already exists.'}
New-Item -ItemType Directory $stage | Out-Null
$BackendRoot | Set-Content (Join-Path $stage 'baseline-backend.txt') -Encoding UTF8
Copy-Item (Join-Path $ProjectRoot 'frontend/dist/index.html') (Join-Path $stage 'baseline-index.html')
Copy-Item -LiteralPath $BackendRoot -Destination (Join-Path $stage 'backend') -Recurse
foreach ($file in @('brief_planning.py','creation_projects.py','creation_skills.py','image_workflows.py','planning_json.py','skill_image_workflow.py')) {
    Copy-Item (Join-Path $ProjectRoot ('backend/app/'+$file)) (Join-Path $stage ('backend/app/'+$file)) -Force
}
$experimental = Join-Path $stage 'backend/resources/builtin-skills/premium-listing-experimental'
if (-not (Test-Path $experimental)) {
    Copy-Item (Join-Path $ProjectRoot 'backend/resources/builtin-skills/premium-listing-experimental') $experimental -Recurse
}
$baseline = Join-Path $ProjectRoot '.cache/revision-assets-release'
if ((Get-FileHash (Join-Path $baseline 'dist/index.html')).Hash -ne (Get-FileHash (Join-Path $stage 'baseline-index.html')).Hash) {throw 'Frontend baseline changed.'}
Copy-Item (Join-Path $baseline 'src') (Join-Path $stage 'src') -Recurse
foreach ($file in @('App.tsx','BriefReader.tsx','CreationFlow.tsx','creationProjectApi.ts','ecom-single.css','EcomSeriesTemplates.tsx','EcomSingle.tsx','image-workflows.css','ImagePlanEditor.tsx','ImageProduction.tsx','ImageWorkflowPicker.tsx','ProductPlans.tsx','projectProgress.d.mts','projectProgress.mjs','resumeCreation.ts')) {
    Copy-Item (Join-Path $ProjectRoot ('frontend/src/'+$file)) (Join-Path $stage ('src/'+$file)) -Force
}
foreach ($file in @('index.html','package.json','tsconfig.app.json','tsconfig.json','tsconfig.node.json','vite.config.ts')) {
    Copy-Item (Join-Path $baseline $file) (Join-Path $stage $file)
}
New-Item -ItemType Junction -Path (Join-Path $stage 'node_modules') -Target (Join-Path $ProjectRoot 'frontend/node_modules') | Out-Null
Write-Output 'Scoped ecom release staged.'
