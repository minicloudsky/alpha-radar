#!/usr/bin/env python3
"""Keep hist daily_bars backfill queue non-empty until alignment target.

Runs as a supervised daemon. Enqueues prefer_gaps batches when active hist
jobs drop below capacity and gaps remain.
"""
from __future__ import annotations

import json
import os
import signal
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "data" / "logs" / "supervisor" / "hist_keeper.log"
API = os.environ.get("AR_API_BASE", "http://127.0.0.1:8080/api/v1").rstrip("/")
BATCH = int(os.environ.get("HIST_KEEPER_BATCH", "150"))
TARGET_ALIGN = float(os.environ.get("HIST_KEEPER_TARGET_ALIGN", "95"))
POLL_SEC = int(os.environ.get("HIST_KEEPER_POLL_SEC", "30"))
MAX_PIPELINE = int(os.environ.get("HIST_KEEPER_MAX_PIPELINE", "6"))

_running = True


def log(msg: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    # Supervisor already redirects stdout into hist_keeper.log — avoid double-write.
    print(line, flush=True)


def _stop(*_a) -> None:
    global _running
    _running = False


def api_json(method: str, path: str, body: dict | None = None) -> dict:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        f"{API}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if payload.get("code") not in (0, None):
        raise RuntimeError(payload.get("message") or "api error")
    return payload.get("data") or {}


def _is_hist_job(j: dict) -> bool:
    if j.get("job_type") != "manual_sync":
        return False
    by = str(j.get("created_by") or "")
    return (
        by.startswith("hist-")
        or by.startswith("web-hist")
        or by in {"gap-keeper", "hist-force-v4", "hist-force-v6"}
    )


def main() -> int:
    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    replicas = max(1, int(os.environ.get("SYNC_REPLICAS", "2")))
    log(f"hist_queue_keeper start api={API} batch={BATCH} replicas={replicas}")

    while _running:
        try:
            prog = api_json("GET", "/sync/progress")
            cov = prog.get("coverage") or {}
            active = prog.get("active_jobs") or []
            hist_active = [j for j in active if _is_hist_job(j)]
            running = sum(1 for j in hist_active if j.get("status") == "running")
            pending = sum(1 for j in hist_active if j.get("status") == "pending")
            pipeline = running + pending
            align = float(cov.get("stock_list_align_pct") or 0)
            gap = int(cov.get("stock_gap_count") or 0)
            no_bars = int(cov.get("stock_no_bars") or 0)

            if align >= TARGET_ALIGN and gap <= 50 and no_bars == 0:
                log(f"target reached align={align:.2f}% gap={gap}; idle")
                time.sleep(POLL_SEC)
                continue

            # Keep pipeline warm: at least `replicas` jobs, up to MAX_PIPELINE.
            want = min(MAX_PIPELINE, max(replicas, replicas * 2 if gap > 500 else replicas))
            to_add = max(0, want - pipeline)

            if to_add > 0 and (gap > 0 or no_bars > 0 or align < TARGET_ALIGN):
                today = date.today().isoformat()
                for _ in range(to_add):
                    body = {
                        "job_type": "manual_sync",
                        "payload": {
                            "datasets": ["daily_bars"],
                            "start_date": "1990-01-01",
                            "end_date": today,
                            "force": True,
                            "prefer_gaps": True,
                            "limit": BATCH,
                            "gap_offset": 0,
                        },
                        "created_by": "gap-keeper",
                    }
                    job = api_json("POST", "/sync/jobs", body)
                    log(
                        f"enqueued job={str(job.get('job_id'))[:8]} "
                        f"align={align:.2f}% gap={gap} pipeline={pipeline}->{pipeline + 1}"
                    )
                    pipeline += 1
            else:
                log(
                    f"pipeline ok align={align:.2f}% gap={gap} "
                    f"running={running} pending={pending}"
                )
        except urllib.error.URLError as e:
            log(f"api unreachable: {e}")
        except Exception as e:
            log(f"keeper error: {e}")
        time.sleep(POLL_SEC)

    log("hist_queue_keeper stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
