$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$statePath = Join-Path $project '.cache\category-research-local\processes.json'
if (-not (Test-Path -LiteralPath $statePath)) { throw 'Preview process record is unavailable.' }
$state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
$started = [datetimeoffset]::Parse($state.started_at)
$snapshot = @(Get-CimInstance Win32_Process)
$targets = @()
foreach ($component in @(@{id=[int]$state.api_pid;pattern='category_preview.py'}, @{id=[int]$state.web_pid;pattern='vite.*5194'})) {
    $process = $snapshot | Where-Object ProcessId -eq $component.id
    if (-not $process) { continue }
    if ($process.CommandLine -notmatch $component.pattern -or [Math]::Abs((([datetimeoffset]$process.CreationDate) - $started).TotalSeconds) -gt 30) {
        throw 'Saved preview process identity changed; refusing to stop it.'
    }
    $targets += [int]$process.ProcessId
}
for ($i = 0; $i -lt $targets.Count; $i++) {
    $parent = $targets[$i]
    $targets += @($snapshot | Where-Object { $_.ParentProcessId -eq $parent -and $_.ProcessId -notin $targets } | Select-Object -ExpandProperty ProcessId)
}
foreach ($port in @(8021, 5194)) {
    foreach ($listener in @(Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)) {
        if ($listener.OwningProcess -notin $targets) { throw 'Preview port belongs to another process; refusing to stop it.' }
    }
}
foreach ($target in @($targets | Sort-Object -Unique -Descending)) {
    Stop-Process -Id $target -Force -ErrorAction SilentlyContinue
}
Write-Output 'Only the local category preview processes were stopped; its database is retained.'
