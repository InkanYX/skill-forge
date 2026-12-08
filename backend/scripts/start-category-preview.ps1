$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$preview = Join-Path $project '.cache\category-research-local'
$python = Join-Path $project 'backend\.venv\Scripts\python.exe'
$node = 'D:\project\.tooling\node-v24.22.3-win-x64\node.exe'
New-Item -ItemType Directory -Path $preview -Force | Out-Null
# Local snapshot includes encrypted account connections and their key material.
$identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$acl = Get-Acl -LiteralPath $preview
if (-not $acl.AreAccessRulesProtected) {
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($account in @($identity, 'NT AUTHORITY\SYSTEM', 'BUILTIN\Administrators')) {
        $rule = New-Object System.Security.AccessControl.FileSystemAccessRule($account, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')
        $acl.AddAccessRule($rule)
    }
    Set-Acl -LiteralPath $preview -AclObject $acl
}
& $python (Join-Path $PSScriptRoot 'category_preview.py') --bootstrap
if ($LASTEXITCODE -ne 0) { throw 'Local snapshot preparation failed; no deployment changed.' }
foreach ($port in @(8021, 5194)) {
    if (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) {
        throw "Preview port $port is already in use; existing process was preserved."
    }
}
$api = Start-Process -FilePath $python -ArgumentList ('"{0}"' -f (Join-Path $PSScriptRoot 'category_preview.py')) -WorkingDirectory (Join-Path $project 'backend') -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $preview 'api.out.log') -RedirectStandardError (Join-Path $preview 'api.err.log')
$env:API_PROXY_TARGET = 'http://127.0.0.1:8021'
$web = Start-Process -FilePath $node -ArgumentList 'node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5194 --strictPort' -WorkingDirectory (Join-Path $project 'frontend') -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $preview 'web.out.log') -RedirectStandardError (Join-Path $preview 'web.err.log')
@{api_pid=$api.Id;web_pid=$web.Id;url='http://127.0.0.1:5194/#/category-research';started_at=(Get-Date).ToString('o')} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $preview 'processes.json') -Encoding UTF8
$ready = $false
for ($attempt = 0; $attempt -lt 30; $attempt++) {
    try {
        $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8021/api/health' -TimeoutSec 2 -UseBasicParsing
        $page = Invoke-WebRequest -Uri 'http://127.0.0.1:5194/' -TimeoutSec 2 -UseBasicParsing
        if ($health.status -eq 'ok' -and $page.StatusCode -eq 200) { $ready = $true; break }
    } catch { }
    Start-Sleep -Seconds 1
}
if (-not $ready) { throw 'Preview did not become ready; inspect its api/web logs. Process records were preserved.' }
Write-Output 'Local preview started: http://127.0.0.1:5194/#/category-research'
Write-Output 'Use your existing login. Research data and settings changes are local only.'
