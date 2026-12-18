$ErrorActionPreference = 'Stop'
$redditLog = Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) '.cache/reddit-historical-publish-20261217.log'
try {
    & (Join-Path $PSScriptRoot 'publish-reddit-dns.ps1') -DesktopWorkerOnly -ReaderOnly -BackupRedditSessions *> $redditLog
    exit 0
} catch {
    ($_ | Out-String) | Add-Content -LiteralPath $redditLog -Encoding UTF8
    exit 1
}
