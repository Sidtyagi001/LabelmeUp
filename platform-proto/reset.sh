#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"
./stop.sh
rm -rf data .local-s3
mkdir -p data
./start.sh
[ -f scripts/seed_videos.py ] && .venv/bin/python scripts/seed_videos.py || true
echo "[reset] clean platform ready."
