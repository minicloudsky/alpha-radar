#!/usr/bin/env bash
set -euo pipefail

API_BASE="${API_BASE_URL:-http://127.0.0.1:8080}"

curl -sS -X POST "${API_BASE}/api/v1/sync/jobs" \
  -H 'Content-Type: application/json' \
  -d '{"job_type":"doctor","payload":{},"created_by":"cli"}'
echo
