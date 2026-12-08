. (Join-Path $PSScriptRoot 'common.ps1')
$stage = Join-Path $ProjectRoot '.cache\category-team-release'
if (Test-Path -LiteralPath $stage) { throw 'Release staging directory already exists; preserve and inspect it.' }
New-Item -ItemType Directory -Path $stage -Force | Out-Null
Copy-Item -LiteralPath $BackendRoot -Destination (Join-Path $stage 'backend') -Recurse
$frontendSource = Join-Path $ProjectRoot '.cache\final-images-release-source\frontend'
$frontend = Join-Path $stage 'frontend'
New-Item -ItemType Directory -Path $frontend | Out-Null
foreach ($entry in Get-ChildItem -LiteralPath $frontendSource) {
    if ($entry.Name -in @('node_modules', 'dist', '*.tsbuildinfo')) { continue }
    Copy-Item -LiteralPath $entry.FullName -Destination $frontend -Recurse
}
# Only these reviewed category changes are layered onto the current release.
foreach ($relative in @('app\category_research.py','app\category_sources.py','app\reddit_browser.py',
    'app\main.py','app\admin_center.py','migrations\env.py','migrations\versions\0036_category_research.py',
    'pyproject.toml','uv.lock')) {
    Copy-Item -LiteralPath (Join-Path (Join-Path $ProjectRoot 'backend') $relative) -Destination (Join-Path (Join-Path $stage 'backend') $relative) -Force
}
foreach ($name in @('App.tsx','AdminCenter.tsx','CategoryResearch.tsx','category-research.css')) {
    Copy-Item -LiteralPath (Join-Path $ProjectRoot "frontend\src\$name") -Destination (Join-Path $frontend "src\$name") -Force
}
# Node module resolution can use the workspace frontend's installed modules.
New-Item -ItemType Junction -Path (Join-Path $frontend 'node_modules') -Target (Join-Path $ProjectRoot 'frontend\node_modules') | Out-Null
Write-Output "Category team release staged: $stage"
