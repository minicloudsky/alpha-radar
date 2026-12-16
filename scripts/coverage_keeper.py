#!/usr/bin/env python3
"""Keep dv_ttm + debt_fill queues warm until coverage targets.

Supervised daemon. Uses same API as hist_queue_keeper.

Avoids empty offset=0 spin: rotates dv_ttm_offset after zero-row successes
and backs off when densest slice has nothing left to patch.
"""
from __future__ import annotations

import json
import os
import signal
import time
import urllib.error
import urllib.request

API = os.environ.get("AR_API_BASE", "http://127.0.0.1:8080/api/v1").rstrip("/")
POLL_SEC = int(os.environ.get("COVERAGE_KEEPER_POLL_SEC", "45"))
DV_MAX = int(os.environ.get("COVERAGE_DV_MAX", "1000"))
DEBT_LIMIT = int(os.environ.get("COVERAGE_DEBT_LIMIT", "800"))
MAX_DV_PIPELINE = int(os.environ.get("COVERAGE_MAX_DV_PIPELINE", "2"))
MAX_DEBT_PIPELINE = int(os.environ.get("COVERAGE_MAX_DEBT_PIPELINE", "2"))
DV_TARGET = int(os.environ.get("COVERAGE_DV_TARGET", "4500"))
DEBT_TARGET = int(os.environ.get("COVERAGE_DEBT_TARGET", "5000"))

_running = True
_dv_offset = 0
_empty_streak = 0
_backoff_until = 0.0


def log(msg: str) -> None:
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}", flush=True)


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
    with urllib.request.urlopen(req, timeout=25) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if payload.get("code") not in (0, None):
        raise RuntimeError(payload.get("message") or "api error")
    return payload.get("data") or {}


def _active(items: list[dict], kind: str) -> list[dict]:
    out = []
    for j in items:
        st = j.get("status")
        if st not in ("pending", "running"):
            continue
        jt = j.get("job_type")
        by = str(j.get("created_by") or "")
        if kind == "debt" and jt == "debt_fill":
            out.append(j)
        elif kind == "dv" and jt == "manual_sync" and (
            by.startswith("dv-") or by.startswith("coverage-dv") or "dv_ttm" in json.dumps(j.get("payload_json") or {})
        ):
            pl = j.get("payload_json") or {}
            if isinstance(pl, str):
                try:
                    pl = json.loads(pl)
                except Exception:
                    pl = {}
            ds = pl.get("datasets") or []
            if "daily_basic" in ds or by.startswith("dv-") or by.startswith("coverage-dv"):
                out.append(j)
    return out


def metrics_gauges() -> dict[str, float]:
    base = API.rsplit("/api/v1", 1)[0]
    req = urllib.request.Request(f"{base}/metrics", method="GET")
    with urllib.request.urlopen(req, timeout=15) as resp:
        text = resp.read().decode("utf-8")
    out: dict[str, float] = {}
    for line in text.splitlines():
        if line.startswith("#") or not line.strip():
            continue
        parts = line.split()
        if len(parts) >= 2 and parts[0].startswith("alpha_radar_"):
            try:
                out[parts[0]] = float(parts[1])
            except ValueError:
                pass
    return out


def enqueue(job_type: str, payload: dict, created_by: str) -> str:
    data = api_json(
        "POST",
        "/sync/jobs",
        {"job_type": job_type, "payload": payload, "created_by": created_by},
    )
    return str(data.get("job_id") or "")


def _recent_dv_outcomes(items: list[dict]) -> tuple[int, bool]:
    """Return (empty_success_count_among_last_6, saw_nothing_to_patch)."""
    dv_done = []
    for j in items:
        by = str(j.get("created_by") or "")
        if not (by.startswith("coverage-dv") or by.startswith("dv-")):
            continue
        if j.get("status") not in ("success", "failed", "cancelled"):
            continue
        dv_done.append(j)
    empty = 0
    nothing = False
    for j in dv_done[:6]:
        msg = str(j.get("message") or "")
        if "nothing to patch" in msg:
            nothing = True
        if "daily_basic_rows=0" in msg or "patched=0" in msg or "nothing to patch" in msg:
            empty += 1
    return empty, nothing


def loop_once() -> None:
    global _dv_offset, _empty_streak, _backoff_until

    now = time.time()
    if now < _backoff_until:
        log(f"backoff {int(_backoff_until - now)}s left (empty_streak={_empty_streak})")
        return

    jobs = api_json("GET", "/sync/jobs?page_size=40").get("items") or []
    try:
        prog = api_json("GET", "/sync/progress")
        for j in prog.get("active_jobs") or []:
            if not any(x.get("job_id") == j.get("job_id") for x in jobs):
                jobs.append(j)
    except Exception as e:
        log(f"progress warn: {e}")

    g = metrics_gauges()
    dv_n = int(g.get("alpha_radar_dv_ttm_count") or 0)
    debt_n = int(g.get("alpha_radar_financials_debt_count") or 0)
    basic_n = int(g.get("alpha_radar_daily_basic_count") or 0)

    dv_active = _active(jobs, "dv")
    debt_active = _active(jobs, "debt")
    empty_recent, nothing = _recent_dv_outcomes(jobs)
    log(
        f"coverage dv={dv_n}/{DV_TARGET} basic={basic_n} debt={debt_n}/{DEBT_TARGET} "
        f"active_dv={len(dv_active)} active_debt={len(debt_active)} "
        f"offset={_dv_offset} empty_recent={empty_recent}"
    )

    if nothing or (dv_n >= DV_TARGET):
        if nothing and dv_n < DV_TARGET:
            log(f"dv densest slice full enough (dv={dv_n}); idle")
        return

    if empty_recent >= 3:
        _empty_streak += 1
        _dv_offset = (_dv_offset + DV_MAX) % max(DV_MAX * 4, 4000)
        _backoff_until = now + min(300, 60 * _empty_streak)
        log(f"rotate offset→{_dv_offset} backoff={int(_backoff_until - now)}s")
        return

    if dv_n < DV_TARGET and len(dv_active) < MAX_DV_PIPELINE:
        jid = enqueue(
            "manual_sync",
            {
                "datasets": ["daily_basic"],
                "dv_ttm_offset": _dv_offset,
                "dv_ttm_max": DV_MAX,
            },
            f"coverage-dv-{int(time.time()) % 100000}",
        )
        log(f"enqueued dv job {jid[:8]}… offset={_dv_offset} max={DV_MAX}")
        # advance for next slot so parallel batches don't collide
        _dv_offset = (_dv_offset + DV_MAX) % max(DV_MAX * 4, 4000)
        _empty_streak = 0

    if debt_n < DEBT_TARGET and len(debt_active) < MAX_DEBT_PIPELINE:
        jid = enqueue(
            "debt_fill",
            {"limit": DEBT_LIMIT},
            f"coverage-debt-{int(time.time()) % 100000}",
        )
        log(f"enqueued debt_fill {jid[:8]}… limit={DEBT_LIMIT}")


def main() -> None:
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    log(
        f"coverage_keeper start pid={os.getpid()} api={API} "
        f"dv_target={DV_TARGET} debt_target={DEBT_TARGET}"
    )
    while _running:
        try:
            loop_once()
        except (urllib.error.URLError, TimeoutError, RuntimeError) as e:
            log(f"loop error: {e}")
        except Exception as e:
            log(f"unexpected: {type(e).__name__}: {e}")
        for _ in range(POLL_SEC):
            if not _running:
                break
            time.sleep(1)
        if _running:
            log("heartbeat ok")
    log("coverage_keeper stop")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log(f"fatal: {type(e).__name__}: {e}")
        raise
