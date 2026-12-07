# Run elevated. Tokens and private CA keys never appear in output or transcripts.
. (Join-Path $PSScriptRoot 'common.ps1')
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
$statusFile = Join-Path $ProjectRoot '.cache\inbound-deployment.json'
function Status([string]$phase, [string]$message) {
    @{ phase=$phase; message=$message; at=(Get-Date).ToString('o') } |
        ConvertTo-Json | Set-Content -LiteralPath $statusFile -Encoding UTF8
}
function Protect-Directory([string]$path) {
    New-Item -ItemType Directory -Path $path -Force | Out-Null
    $acl = Get-Acl -LiteralPath $path
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($account in @($identity.Name, 'NT AUTHORITY\SYSTEM', 'BUILTIN\Administrators')) {
        $rule = New-Object System.Security.AccessControl.FileSystemAccessRule($account, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')
        $acl.AddAccessRule($rule)
    }
    Set-Acl -LiteralPath $path -AclObject $acl
}
try {
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Run enable-inbound.ps1 in administrator PowerShell.'
    }
    Status 'checking' 'Checking active business tasks and HTTPS configuration.'
    & $PythonExe (Join-Path $PSScriptRoot 'check-idle.py')
    if ($LASTEXITCODE -ne 0) { throw 'Business tasks are active; no services were stopped. Retry when idle.' }
    Protect-Directory (Join-Path $RuntimeRoot 'secrets')
    Protect-Directory (Join-Path $RuntimeRoot 'data\caddy')
    Protect-Directory (Join-Path $RuntimeRoot 'integration')
    if (-not (Test-Path -LiteralPath $env:SKILL_FORGE_INBOUND_TOKEN_FILE)) {
        # Exclusive creation preserves the existing credential on repeated runs.
        & $PythonExe (Join-Path $PSScriptRoot 'provision-inbound.py')
        if ($LASTEXITCODE -ne 0) { throw 'Unable to provision receiver token.' }
    }
    & $CaddyExe validate --config $CaddyConfig --adapter caddyfile
    if ($LASTEXITCODE -ne 0) { throw 'Caddy HTTPS validation failed; no services were stopped.' }
    Status 'migrating' 'Backing up database and updating the API.'
    & (Join-Path $PSScriptRoot 'update-backend.ps1') -Revision '0034_inbound_events'
    if ($LASTEXITCODE -ne 0) { throw 'Backend update failed; inspect the deployment log.' }
    Status 'starting-https' 'Restarting reverse proxy and enabling scoped HTTPS firewall rule.'
    & (Join-Path $PSScriptRoot 'stop.ps1') -Component Web
    try {
        $remoteAddresses = @('LocalSubnet')
        foreach ($name in @('SkillForge-WiFi-10.50.28.0-22-8080', 'SkillForge-Feilian-10.8.8.0-22-8080', 'SkillForge-Feilian-Gateway-10.199.1.88-8080')) {
            $existing = Get-NetFirewallRule -Name $name -ErrorAction SilentlyContinue
            if ($existing -and $existing.Enabled -eq 'True' -and $existing.Action -eq 'Allow') {
                $remoteAddresses += @(($existing | Get-NetFirewallAddressFilter).RemoteAddress)
            }
        }
        $remoteAddresses = @($remoteAddresses | Where-Object { $_ -and $_ -ne 'Any' } | Sort-Object -Unique)
        $ruleName = 'SkillForge-HTTPS-Inbound-8443'
        $previous = Get-NetFirewallRule -Name $ruleName -ErrorAction SilentlyContinue
        if ($previous) { Remove-NetFirewallRule -Name $ruleName }
        New-NetFirewallRule -Name $ruleName -DisplayName 'Skill Forge HTTPS JSON receiver' -Enabled True -Direction Inbound -Action Allow -Profile Any -Protocol TCP -LocalPort $env:SKILL_FORGE_INBOUND_PORT -LocalAddress $Settings.LanAddress -RemoteAddress $remoteAddresses -Program $CaddyExe | Out-Null
    } finally {
        Start-ScheduledTask -TaskName $WebTaskName
    }
    $rootCert = Join-Path $RuntimeRoot 'data\caddy\pki\authorities\local\root.crt'
    $publicCert = Join-Path $RuntimeRoot 'integration\saiwei-root.crt'
    if (-not (Test-Path -LiteralPath $rootCert)) { throw 'Caddy internal CA certificate was not generated.' }
    Copy-Item -LiteralPath $rootCert -Destination $publicCert -Force
    $ready = $false
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        if ((Get-NetTCPConnection -State Listen -LocalAddress $Settings.LanAddress -LocalPort $env:SKILL_FORGE_INBOUND_PORT -ErrorAction SilentlyContinue) -and
            (Get-NetTCPConnection -State Listen -LocalAddress '127.0.0.1' -LocalPort $Settings.ApiPort -ErrorAction SilentlyContinue)) { $ready = $true; break }
        Start-Sleep -Seconds 2
    }
    if (-not $ready) { throw 'API or HTTPS listener did not start; check runtime logs.' }
    Status 'verifying' 'Checking TLS, machine authentication, persistence and idempotency.'
    & $PythonExe (Join-Path $PSScriptRoot 'verify-inbound.py')
    if ($LASTEXITCODE -ne 0) { throw 'HTTPS integration verification failed.' }
    $health = Invoke-RestMethod -Uri ($PublicUrl + '/api/health') -TimeoutSec 15 -UseBasicParsing
    if ($health.status -ne 'ok') { throw 'Existing HTTP site health check failed.' }
    Status 'complete' 'HTTPS JSON receiver is live. TLS, authorization, persistence and duplicate handling passed; existing HTTP site is healthy.'
    Write-Output ('Receiver: https://{0}:{1}/api/integrations/saiwei/events' -f $Settings.LanAddress, $env:SKILL_FORGE_INBOUND_PORT)
    Write-Output 'Credential and CA certificate are in protected runtime directories; no secret values were printed.'
} catch {
    Status 'failed' $_.Exception.Message
    Write-Error $_
    exit 1
}
