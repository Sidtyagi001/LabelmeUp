$ErrorActionPreference = "SilentlyContinue"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

foreach ($name in @("backend", "local_s3")) {
    $pidFile = Join-Path $Root ".run\$name.pid"
    if (Test-Path $pidFile) {
        $processId = Get-Content $pidFile | Select-Object -First 1
        if ($processId) {
            Write-Host "[stop] stopping $name (pid $processId)"
            Stop-Process -Id ([int]$processId) -Force
        }
        Remove-Item $pidFile -Force
    }
}

$docker = Get-Command docker -ErrorAction SilentlyContinue
if ($docker) {
    docker compose down
}
Write-Host "[stop] done"
