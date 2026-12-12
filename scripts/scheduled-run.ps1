# Run by the Windows scheduled task "WoW Forever AH snapshot" every 15 minutes.
#  1. wowah sync: copy snapshots that GitHub Actions collected (e.g. overnight) to E:
#  2. wowah run:  fetch the current snapshot locally too (fallback), then process everything new
# Output is appended to a monthly log: E:\wow-forever-ah\logs\YYYY-MM.log

$ErrorActionPreference = "Continue"
$project = Split-Path -Parent $PSScriptRoot
$logDir = "E:\wow-forever-ah\logs"
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir ((Get-Date -Format "yyyy-MM") + ".log")
$uv = Join-Path $env:USERPROFILE ".local\bin\uv.exe"

"=== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ===" | Out-File -Append -Encoding utf8 $log
Set-Location $project
$env:PYTHONIOENCODING = "utf-8"
foreach ($cmd in "sync", "run") {
    & $uv run --project $project wowah $cmd *>&1 | ForEach-Object { "$_" } | Out-File -Append -Encoding utf8 $log
    "wowah $cmd exit code: $LASTEXITCODE" | Out-File -Append -Encoding utf8 $log
}
