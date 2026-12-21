#!/usr/bin/env bash
# Start local object storage + FastAPI backend (Linux/macOS).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"
PY="$ROOT/.venv/bin/python"
[ -x "$PY" ] || { echo "venv missing (see AGENTS.md)"; exit 1; }
[ -f .env ] || cp .env.example .env
mkdir -p .run data

if command -v docker >/dev/null 2>&1 && docker compose up -d; then
  echo "[start] MinIO via docker compose"
else
  if ! curl -sf http://127.0.0.1:9000/ >/dev/null 2>&1; then
    echo "[start] local S3 stand-in on :9000"
    nohup "$PY" scripts/local_s3.py >.run/local_s3.log 2>&1 &
    echo $! >.run/local_s3.pid
    for _ in $(seq 1 40); do curl -sf http://127.0.0.1:9000/ >/dev/null 2>&1 && break; sleep 0.25; done
  fi
fi

"$PY" scripts/init_buckets.py

if ! curl -sf http://127.0.0.1:8000/api/health >/dev/null 2>&1; then
  nohup "$PY" -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 >.run/backend.log 2>&1 &
  echo $! >.run/backend.pid
  for _ in $(seq 1 80); do curl -sf http://127.0.0.1:8000/api/health >/dev/null 2>&1 && break; sleep 0.25; done
fi
echo "[start] http://127.0.0.1:8000/login"
