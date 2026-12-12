# Run by a Windows scheduled task every 15 minutes.
#  1. wowah sync:  copy snapshots collected in the cloud (Google Drive, fallback artifacts) to the data folder
#  2. wowah fetch: fetch the current snapshot locally too (fallback if a cloud run was missed)
#  3. optional local hook: scripts\after-collect.ps1, if present (e.g. your own processing)
# Output is appended to a monthly log in <data>\logs (default E:\wow-forever-ah\logs).

$ErrorActionPreference = "Continue"
$project = Split-Path -Parent $PSScriptRoot
$dataDir = if ($env:WOWAH_DATA_DIR) { $env:WOWAH_DATA_DIR } else { "E:\wow-forever-ah" }
$logDir = Join-Path $dataDir "logs"
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir ((Get-Date -Format "yyyy-MM") + ".log")
$uv = Join-Path $env:USERPROFILE ".local\bin\uv.exe"

"=== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ===" | Out-File -Append -Encoding utf8 $log
Set-Location $project
$env:PYTHONIOENCODING = "utf-8"
foreach ($cmd in "sync", "fetch") {
    & $uv run --project $project wowah $cmd *>&1 | ForEach-Object { "$_" } | Out-File -Append -Encoding utf8 $log
    "wowah $cmd exit code: $LASTEXITCODE" | Out-File -Append -Encoding utf8 $log
}
$hook = Join-Path $PSScriptRoot "after-collect.ps1"
if (Test-Path $hook) {
    & $hook *>&1 | ForEach-Object { "$_" } | Out-File -Append -Encoding utf8 $log
    "after-collect exit code: $LASTEXITCODE" | Out-File -Append -Encoding utf8 $log
}
