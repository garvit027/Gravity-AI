#!/usr/bin/env bash
# Gravity AI — local web quick start.
set -euo pipefail

cd "$(dirname "$0")"

PORT="${PORT:-8000}"
HOST="${HOST:-127.0.0.1}"
PYTHON="${PYTHON:-python3}"

echo "Gravity AI — Speak. Understand. Act."
echo "Data directory: ${GRAVITY_DATA_DIR:-$(pwd)/data}"
echo ""

if lsof -Pi :"$PORT" -sTCP:LISTEN -t >/dev/null 2>&1; then
  echo "Port $PORT is already serving. Open http://$HOST:$PORT"
  exit 0
fi

if ! "$PYTHON" -c "import fastapi, uvicorn, httpx" >/dev/null 2>&1; then
  echo "Installing Python dependencies…"
  "$PYTHON" -m pip install -r requirements.txt
fi

echo "Starting on http://$HOST:$PORT"
exec "$PYTHON" server.py --host "$HOST" --port "$PORT"
