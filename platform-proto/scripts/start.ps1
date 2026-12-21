# Start object storage (MinIO via Docker if available, else local stand-in)
# and the FastAPI backend. Windows / PowerShell 5.1.
param([switch]$NoBrowser)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    throw "venv missing. Run: uv venv --python 3.11 .venv; uv pip install --python .venv/Scripts/python.exe -r requirements.txt"
}
if (-not (Test-Path (Join-Path $Root ".env"))) {
    Copy-Item (Join-Path $Root ".env.example") (Join-Path $Root ".env")
}
New-Item -ItemType Directory -Force -Path (Join-Path $Root ".run"), (Join-Path $Root "data") | Out-Null

function Test-Port([int]$Port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne(300)) { return $false }
        $client.EndConnect($async)
        return $true
    } catch { return $false } finally { $client.Close() }
}

$docker = Get-Command docker -ErrorAction SilentlyContinue
$usingDocker = $false
if ($docker) {
    Write-Host "[start] starting MinIO with docker compose..."
    docker compose up -d
    if ($LASTEXITCODE -eq 0) { $usingDocker = $true }
}
if (-not $usingDocker) {
    Write-Host "[start] Docker/MinIO unavailable; using local S3 stand-in on :9000"
    if (-not (Test-Port 9000)) {
        $out = Join-Path $Root ".run\local_s3.log"
        $err = Join-Path $Root ".run\local_s3.err.log"
        $p = Start-Process -FilePath $py -ArgumentList "scripts/local_s3.py" `
            -WorkingDirectory $Root -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput $out -RedirectStandardError $err
        $p.Id | Set-Content (Join-Path $Root ".run\local_s3.pid")
        for ($i = 0; $i -lt 40 -and -not (Test-Port 9000); $i++) { Start-Sleep -Milliseconds 250 }
    }
}

Write-Host "[start] ensuring buckets..."
& $py scripts/init_buckets.py
if ($LASTEXITCODE -ne 0) { throw "bucket init failed" }

if (-not (Test-Port 8000)) {
    Write-Host "[start] starting backend on http://127.0.0.1:8000 ..."
    $out = Join-Path $Root ".run\backend.log"
    $err = Join-Path $Root ".run\backend.err.log"
    $p = Start-Process -FilePath $py -ArgumentList "-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", "8000" `
        -WorkingDirectory $Root -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $out -RedirectStandardError $err
    $p.Id | Set-Content (Join-Path $Root ".run\backend.pid")
    for ($i = 0; $i -lt 80; $i++) {
        if (Test-Port 8000) { break }
        Start-Sleep -Milliseconds 250
    }
}

Write-Host "[start] open http://127.0.0.1:8000/login  (admin: see .env)"
if (-not $NoBrowser) { Start-Process "http://127.0.0.1:8000/login" }
