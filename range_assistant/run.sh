#!/bin/sh
set -eu
cd /app
export DATA_DIR="${DATA_DIR:-/data}"
export PORT="${PORT:-8099}"
mkdir -p "$DATA_DIR"
exec python -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --proxy-headers --forwarded-allow-ips='*'
