#!/bin/bash
# Phase B bootstrap: keep services alive and run factor_compute / hist_gap / doctor / analyze_daily
set -u
export MYSQL_DSN='alpha:alpha_pass@tcp(127.0.0.1:3306)/alpha_radar?parseTime=true&loc=Asia%2FShanghai&charset=utf8mb4'
export REDIS_ADDR=127.0.0.1:6379
export REDIS_PASSWORD=redis123
export API_ADDR=127.0.0.1:8080
ROOT=/Users/minicloudsky/codes/alpha-radar
LOG=$ROOT/data/logs
MYSQL=/usr/local/opt/mysql@8.0/bin/mysql
PY=/opt/anaconda3/bin/python3.12
API_BIN=/tmp/alpha-radar-api

mkdir -p "$LOG"/{api,sync-worker,analyzer,web,babysitter}

start_api() {
  pkill -f "$API_BIN" 2>/dev/null || true
  sleep 0.5
  nohup env MYSQL_DSN="$MYSQL_DSN" REDIS_ADDR="$REDIS_ADDR" REDIS_PASSWORD="$REDIS_PASSWORD" API_ADDR="$API_ADDR" \
    "$API_BIN" >>"$LOG/api/api.log" 2>&1 &
  echo $! > /tmp/ar-api.pid
}

start_sync() {
  # Prefer durable daemon supervisor (owns sync/api/analyzer; no broad pkill).
  if ! kill -0 $(cat /tmp/ar-supervise-workers.pid 2>/dev/null) 2>/dev/null; then
    $PY "$ROOT/scripts/supervise_workers.py"
    sleep 1
  fi
}

start_ana() {
  # analyzer is started by supervise_workers; keep as no-op ensure hook
  if ! kill -0 $(cat /tmp/ar-analyzer.pid 2>/dev/null) 2>/dev/null; then
    start_sync
  fi
}

start_web() {
  cd "$ROOT/web/public"
  nohup $PY -m http.server 3000 >>"$LOG/web/web.log" 2>&1 &
  echo $! > /tmp/ar-web.pid
}

ensure() {
  kill -0 $(cat /tmp/ar-api.pid 2>/dev/null) 2>/dev/null || start_api
  kill -0 $(cat /tmp/ar-sync.pid 2>/dev/null) 2>/dev/null || start_sync
  kill -0 $(cat /tmp/ar-analyzer.pid 2>/dev/null) 2>/dev/null || start_ana
  kill -0 $(cat /tmp/ar-web.pid 2>/dev/null) 2>/dev/null || start_web
}

echo "$(date) phaseb_boot start"
# cancel stale running
$MYSQL -ualpha -palpha_pass alpha_radar -e "
UPDATE sync_job SET status='cancelled', message=CONCAT(IFNULL(message,''),' | phaseb boot'), finished_at=CURRENT_TIMESTAMP(6)
WHERE status='running';" 2>/dev/null || true

start_api; start_sync; start_ana; start_web
for i in 1 2 3 4 5 6 7 8 9 10; do
  if curl -sf http://127.0.0.1:8080/ready >/dev/null; then
    echo READY
    break
  fi
  ensure
  sleep 1
done
curl -sf http://127.0.0.1:8080/ready || { echo API_FAIL; exit 1; }

post() {
  curl -sf -X POST http://127.0.0.1:8080/api/v1/sync/jobs -H 'Content-Type: application/json' -d "$1"
}

FC=$(post '{"job_type":"factor_compute","payload":{"limit":400},"created_by":"phase-b"}')
echo "FC=$FC"
FCID=$(echo "$FC" | $PY -c "import sys,json; print(json.load(sys.stdin)['data']['job_id'])")
HG=$(post '{"job_type":"hist_gap","payload":{},"created_by":"phase-b"}')
echo "HG=$HG"
HGID=$(echo "$HG" | $PY -c "import sys,json; print(json.load(sys.stdin)['data']['job_id'])")
DOC=$(post '{"job_type":"doctor","payload":{},"created_by":"phase-b"}')
echo "DOC=$DOC"
DOCID=$(echo "$DOC" | $PY -c "import sys,json; print(json.load(sys.stdin)['data']['job_id'])")

for i in $(seq 1 180); do
  ensure
  ROW=$($MYSQL -ualpha -palpha_pass -N alpha_radar -e "
    SELECT GROUP_CONCAT(CONCAT(job_type,':',status,':',progress,':',LEFT(IFNULL(IFNULL(error_detail,message),''),60)) SEPARATOR ' || ')
    FROM sync_job WHERE job_id IN ('$FCID','$HGID','$DOCID')" 2>/dev/null)
  echo "[$i] $ROW"
  DONE=$($MYSQL -ualpha -palpha_pass -N alpha_radar -e "
    SELECT COUNT(*) FROM sync_job WHERE job_id IN ('$FCID','$HGID','$DOCID') AND status IN ('success','failed','cancelled')" 2>/dev/null)
  [ "$DONE" = "3" ] && break
  sleep 5
done

echo '=== bootstrap results ==='
$MYSQL -ualpha -palpha_pass alpha_radar -e "
SELECT job_type,status,progress,LEFT(IFNULL(message,''),220) msg, LEFT(IFNULL(error_detail,''),180) err
FROM sync_job WHERE job_id IN ('$FCID','$HGID','$DOCID');
SELECT COUNT(*) rows_n, COUNT(DISTINCT symbol) syms, COUNT(DISTINCT factor_code) codes, MAX(as_of_date) mx FROM factor_value;
" 2>/dev/null

# factor_ic then analyze v4
IC=$(post '{"job_type":"factor_ic","payload":{"horizon":20,"lookback_days":30},"created_by":"phase-b"}')
echo "IC=$IC"
ICID=$(echo "$IC" | $PY -c "import sys,json; print(json.load(sys.stdin)['data']['job_id'])")
for i in $(seq 1 120); do
  ensure
  ROW=$($MYSQL -ualpha -palpha_pass -N alpha_radar -e "SELECT CONCAT(status,'|',progress,'|',LEFT(IFNULL(IFNULL(error_detail,message),''),100)) FROM sync_job WHERE job_id='$ICID'" 2>/dev/null)
  echo "[ic $i] $ROW"
  echo "$ROW" | grep -Eq '^success|^failed|^cancelled' && break
  sleep 5
done

AN=$(post '{"job_type":"analyze_daily","payload":{"limit":600,"asset_classes":["stock","etf","fund"]},"created_by":"phase-b"}')
echo "AN=$AN"
ANID=$(echo "$AN" | $PY -c "import sys,json; print(json.load(sys.stdin)['data']['job_id'])")
for i in $(seq 1 180); do
  ensure
  ROW=$($MYSQL -ualpha -palpha_pass -N alpha_radar -e "SELECT CONCAT(status,'|',progress,'|',LEFT(IFNULL(IFNULL(error_detail,message),''),120)) FROM sync_job WHERE job_id='$ANID'" 2>/dev/null)
  echo "[an $i] $ROW"
  echo "$ROW" | grep -Eq '^success|^failed|^cancelled' && break
  sleep 5
done

# continue hist force in background queue (non-blocking for verify)
HF=$(post '{"job_type":"manual_sync","payload":{"datasets":["daily_bars"],"start_date":"1990-01-01","end_date":"2026-12-13","force":true},"created_by":"hist-force-v4"}')
echo "HF=$HF"

echo '=== final verify ==='
$MYSQL -ualpha -palpha_pass alpha_radar -e "
SELECT job_type,status,LEFT(IFNULL(message,''),180) FROM sync_job WHERE job_id IN ('$FCID','$HGID','$DOCID','$ICID','$ANID');
SELECT COUNT(*) factor_rows, COUNT(DISTINCT symbol) factor_syms FROM factor_value;
SELECT COUNT(*) ic_rows FROM factor_ic_daily;
SELECT asset_class, COUNT(*) n, ROUND(AVG(score),3) avg_score FROM recommendation_snapshot GROUP BY asset_class;
SELECT symbol,name,rank_no,ROUND(score,3) score, JSON_UNQUOTE(JSON_EXTRACT(score_detail,'\$.model')) model
FROM recommendation_snapshot WHERE asset_class='stock' ORDER BY rank_no LIMIT 5;
" 2>/dev/null

curl -sf 'http://127.0.0.1:8080/api/v1/recommendations/latest?asset_class=stock&limit=2' | $PY -c "
import sys,json
d=json.load(sys.stdin)['data']
items=d if isinstance(d,list) else d.get('items') or d.get('recommendations') or []
print('api_recs', len(items))
if items:
  x=items[0]
  print(x.get('symbol'), x.get('model_version') or (x.get('score_detail') or {}).get('model'))
" 2>/dev/null || true

echo PHASEB_BOOT_DONE

# keep supervising forever
while true; do
  ensure
  sleep 20
done
