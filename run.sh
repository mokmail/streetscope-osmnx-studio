#!/usr/bin/env bash
# Start StreetScope locally.
#
#   ./run.sh              # http://127.0.0.1:8000
#   PORT=9000 ./run.sh
#
# The first run creates a virtual environment and installs dependencies.

set -euo pipefail
cd "$(dirname "$0")"

PORT="${PORT:-8000}"
HOST="${HOST:-127.0.0.1}"

if [ ! -d .venv ]; then
  echo "→ creating virtual environment"
  if command -v uv >/dev/null 2>&1; then
    uv venv .venv --python 3.12
    uv pip install --python .venv/bin/python -r requirements.txt
  else
    python3 -m venv .venv
    ./.venv/bin/pip install --upgrade pip
    ./.venv/bin/pip install -r requirements.txt
  fi
fi

export MPLBACKEND=Agg
# Overpass mirror: app/config.py carries the default list. Override with
# OVERPASS_URL=https://your.mirror/api before running if it is slow or banned.

echo "→ StreetScope on http://${HOST}:${PORT}  (Ctrl+C to stop)"
exec ./.venv/bin/python -m uvicorn app.main:app --host "$HOST" --port "$PORT" "$@"
