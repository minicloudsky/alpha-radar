#!/usr/bin/env bash
# M1: enqueue sequential dv_ttm dividend batches (offset advances by MAX each run)
set -euo pipefail
API="${API_BASE:-http://127.0.0.1:8080/api/v1}"
MAX="${DV_TTM_MAX_SYMBOLS:-800}"
OFFSET="${DV_TTM_OFFSET:-0}"
BATCHES="${BATCHES:-3}"

for i in $(seq 0 $((BATCHES - 1))); do
  off=$((OFFSET + i * MAX))
  echo "== batch $((i+1))/$BATCHES offset=$off max=$MAX =="
  curl -sS -X POST "$API/sync/jobs" \
    -H 'Content-Type: application/json' \
    ${AR_API_TOKEN:+-H "Authorization: Bearer $AR_API_TOKEN"} \
    -d "{\"job_type\":\"manual_sync\",\"payload\":{\"datasets\":[\"daily_basic\"],\"dv_ttm_offset\":$off,\"dv_ttm_max\":$MAX},\"created_by\":\"dv-batch-$off\"}"
  echo
done
echo "enqueued $BATCHES jobs — poll /api/v1/sync/jobs (run serially preferred)"
