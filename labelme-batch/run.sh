#!/usr/bin/env bash
# Launch labelme (with built-in Batch menu) using the project venv.
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -x ".venv/bin/python" ]; then
    echo "[run.sh] venv not found at .venv. Create it first, see AGENTS.md." >&2
    exit 1
fi
exec ".venv/bin/python" -m labelme "$@"
