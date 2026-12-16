#!/usr/bin/env bash
# Thin wrapper → Python daemon supervisor (fcntl lock + double-fork).
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${PY:-/opt/anaconda3/bin/python3.12}"
exec "$PY" "$ROOT/scripts/supervise_workers.py" "$@"
