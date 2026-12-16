#!/usr/bin/env bash
set -euo pipefail

API_BASE="${API_BASE_URL:-http://127.0.0.1:8080}"
JOB_TYPE="${1:-noop}"
PAYLOAD="${2:-{}}"

curl -sS -X POST "${API_BASE}/api/v1/sync/jobs" \
  -H 'Content-Type: application/json' \
  -d "{\"job_type\":\"${JOB_TYPE}\",\"payload\":${PAYLOAD},\"created_by\":\"cli\"}"
echo
