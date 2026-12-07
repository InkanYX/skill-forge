. (Join-Path $PSScriptRoot 'common.ps1')
& $PythonExe (Join-Path $PSScriptRoot 'diagnose-image-account.py') gsy | Set-Content -LiteralPath (Join-Path $ProjectRoot '.cache\gsy-image-diagnostics.json') -Encoding UTF8
if ($LASTEXITCODE -ne 0) { throw 'Read-only account diagnosis failed.' }
