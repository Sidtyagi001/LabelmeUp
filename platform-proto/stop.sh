#!/usr/bin/env bash
set -u
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"
for name in backend local_s3; do
  if [ -f ".run/$name.pid" ]; then
    kill "$(cat ".run/$name.pid")" 2>/dev/null || true
    rm -f ".run/$name.pid"
  fi
done
command -v docker >/dev/null 2>&1 && docker compose down || true
echo "[stop] done"
