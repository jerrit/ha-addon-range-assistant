#!/bin/sh
set -eu
cd /app
export DATA_DIR="${DATA_DIR:-/data}"
export PORT="${PORT:-8099}"
# Refuse anything but Home Assistant's ingress proxy (see app/ingress_guard.py).
export INGRESS_ONLY="${INGRESS_ONLY:-1}"
mkdir -p "$DATA_DIR"
exec python -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --no-proxy-headers
