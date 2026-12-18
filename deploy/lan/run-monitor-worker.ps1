. (Join-Path $PSScriptRoot 'common.ps1')
$env:SKILL_FORGE_MONITOR_BROWSER_CHANNEL = 'chrome'
$env:SKILL_FORGE_MONITOR_MANUAL_VERIFICATION = '1'
$env:SKILL_FORGE_REDDIT_HEADED = '1'
$child = Start-Process -FilePath $PythonExe -ArgumentList '-m app.monitor_worker' -WorkingDirectory $BackendRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $RuntimeRoot 'logs\monitor.out.log') -RedirectStandardError (Join-Path $RuntimeRoot 'logs\monitor.err.log')
$child.Id | Set-Content -LiteralPath (Join-Path $RuntimeRoot 'pids\monitor.pid') -Encoding Ascii
$child.WaitForExit()
throw 'Monitor process stopped; scheduled task will restart it.'
