$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$log = Join-Path $ProjectRoot '.cache/pause-joint-report-20261218.log'
Start-Transcript -Path $log -Append | Out-Null
try {
    & $PythonExe (Join-Path $PSScriptRoot 'pause-joint-report.py') $BackendRoot
    if ($LASTEXITCODE -ne 0) { throw 'Report pause preflight failed; API unchanged.' }
    $apiPidPath = Join-Path $RuntimeRoot 'pids/api.pid'
    $apiProcessId = [int](Get-Content $apiPidPath -Raw).Trim()
    $apiProcess = Get-CimInstance Win32_Process -Filter "ProcessId=$apiProcessId"
    if (-not $apiProcess -or $apiProcess.Name -ne 'python.exe' -or
        $apiProcess.CommandLine -notlike '*-m uvicorn app.main:app*' -or
        [Math]::Abs(($apiProcess.CreationDate - (Get-Item $apiPidPath).LastWriteTime).TotalSeconds) -gt 15) {
        throw 'API process identity mismatch; no process stopped.'
    }
    $listeners = @(Get-NetTCPConnection -State Listen -LocalPort $Settings.ApiPort -ErrorAction SilentlyContinue)
    $targets = @($apiProcessId)
    $processes = @(Get-CimInstance Win32_Process)
    for ($index=0; $index -lt $targets.Count; $index++) {
        $parentId = $targets[$index]
        $targets += @($processes | Where-Object ParentProcessId -eq $parentId | Select-Object -ExpandProperty ProcessId)
    }
    if (@($listeners | Where-Object { $_.OwningProcess -notin $targets }).Count) {
        throw 'API listener ownership mismatch; no process stopped.'
    }
    Stop-ScheduledTask -TaskName $ApiTaskName
    foreach ($targetId in @($targets | Sort-Object -Descending)) {
        Stop-Process -Id $targetId -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Seconds 1
    try {
        & $PythonExe (Join-Path $PSScriptRoot 'pause-joint-report.py') $BackendRoot
        if ($LASTEXITCODE -ne 0) { throw 'Report checkpoint verification failed.' }
    } finally { Start-ScheduledTask -TaskName $ApiTaskName }
    Write-Output 'Report worker stopped; saved progress retained; API restarting.'
} catch {
    Write-Output ('Pause failed: '+$_.Exception.Message)
    throw
} finally { Stop-Transcript | Out-Null }
