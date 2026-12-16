#!/usr/bin/env bash
# M3: 限池步进 factor_compute → factor_ic（避免全市场多日一次跑爆）
set -euo pipefail
API="${API_BASE:-http://127.0.0.1:8080/api/v1}"
LIMIT="${LIMIT:-400}"
LOOKBACK="${LOOKBACK_DAYS:-120}"
STEP="${STEP:-5}"
HORIZON="${HORIZON:-20}"

post() {
  curl -sS -X POST "$API/sync/jobs" \
    -H 'Content-Type: application/json' \
    ${AR_API_TOKEN:+-H "Authorization: Bearer $AR_API_TOKEN"} \
    -d "$1"
}

echo "== factor_compute limit=$LIMIT lookback=$LOOKBACK step=$STEP =="
FC=$(post "{\"job_type\":\"factor_compute\",\"payload\":{\"limit\":$LIMIT,\"lookback_days\":$LOOKBACK,\"step\":$STEP},\"created_by\":\"m3-step\"}")
echo "$FC" | python3 -m json.tool | head -40
echo "== factor_ic horizon=$HORIZON lookback=$LOOKBACK =="
IC=$(post "{\"job_type\":\"factor_ic\",\"payload\":{\"horizon\":$HORIZON,\"lookback_days\":$LOOKBACK},\"created_by\":\"m3-step\"}")
echo "$IC" | python3 -m json.tool | head -40
echo "done — poll /api/v1/sync/jobs"
