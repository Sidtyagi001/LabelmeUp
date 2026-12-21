# Stop everything, delete the SQLite DB and object storage, restart clean.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

& (Join-Path $PSScriptRoot "stop.ps1")
Remove-Item -Recurse -Force (Join-Path $Root "data"), (Join-Path $Root ".local-s3") -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path (Join-Path $Root "data") | Out-Null

& (Join-Path $PSScriptRoot "start.ps1")

# Re-seed the sample videos/links if the seed script exists.
$py = Join-Path $Root ".venv\Scripts\python.exe"
if (Test-Path (Join-Path $Root "scripts\seed_videos.py")) {
    & $py scripts/seed_videos.py
}
Write-Host "[reset] clean platform ready."
