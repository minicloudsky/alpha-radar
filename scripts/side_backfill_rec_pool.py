#!/usr/bin/env python3
"""Fill fund_nav + shallow recommendation stock bars without blocking the main hist job."""
from __future__ import annotations

import uuid
from datetime import date

from app.config import load_settings
from app.db import connect, mark_failed, mark_running, mark_success
from app.db.writers import list_open_fund_symbols
from app.jobs.handlers import _sync_daily_bars, _sync_daily_basic, _sync_fund_nav


def main() -> None:
    cfg = load_settings()
    conn = connect(cfg.mysql)

    funds = list_open_fund_symbols(conn, limit=250)
    print(f"fund_nav symbols={len(funds)}", flush=True)
    job_id = str(uuid.uuid4())
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO sync_job (job_id, job_type, payload_json, status, progress, created_by)
            VALUES (%s,'fund_nav',%s,'running',0,'side-backfill')
            """,
            (job_id, '{"limit":250,"start_date":"2020-01-01","force":false}'),
        )
    mark_running(conn, job_id, "side fund_nav")
    try:
        n = _sync_fund_nav(conn, job_id, funds, date(2020, 1, 1), date(2026, 12, 13), False)
        mark_success(conn, job_id, f"ok: side fund_nav_rows={n}")
        print(f"fund_nav done rows={n}", flush=True)
    except Exception as e:
        mark_failed(conn, job_id, str(e))
        print(f"fund_nav fail {e}", flush=True)
        raise

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT r.symbol
            FROM recommendation_snapshot r
            WHERE r.asset_class='stock'
              AND r.as_of_date=(SELECT MAX(as_of_date) FROM recommendation_snapshot WHERE asset_class='stock')
            """
        )
        rec_syms = [row["symbol"] for row in cur.fetchall()]

    shallow: list[str] = []
    with conn.cursor() as cur:
        for sym in rec_syms:
            cur.execute("SELECT MIN(trade_date) mn, COUNT(*) c FROM daily_bars WHERE symbol=%s", (sym,))
            row = cur.fetchone()
            cur.execute("SELECT list_date FROM instruments WHERE symbol=%s", (sym,))
            inst = cur.fetchone()
            if not row or not row["c"]:
                shallow.append(sym)
                continue
            ld = inst["list_date"] if inst else None
            mn = row["mn"]
            if hasattr(ld, "date"):
                ld = ld.date()
            if hasattr(mn, "date"):
                mn = mn.date()
            if ld and mn and (mn - ld).days > 5:
                shallow.append(sym)
            elif int(row["c"]) < 250:
                shallow.append(sym)

    shallow = shallow[:80]
    print(f"rec shallow symbols={len(shallow)} / {len(rec_syms)}", flush=True)
    if shallow:
        job2 = str(uuid.uuid4())
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO sync_job (job_id, job_type, payload_json, status, progress, created_by)
                VALUES (%s,'manual_sync',%s,'running',0,'side-backfill')
                """,
                (job2, '{"datasets":["daily_bars"],"force":true}'),
            )
        mark_running(conn, job2, f"side force bars n={len(shallow)}")
        try:
            n = _sync_daily_bars(conn, job2, shallow, date(1990, 1, 1), date(2026, 12, 13), True)
            mark_success(conn, job2, f"ok: side daily_bars_rows={n}")
            print(f"side bars done rows={n}", flush=True)
        except Exception as e:
            mark_failed(conn, job2, str(e))
            print(f"side bars fail {e}", flush=True)
            raise

    job3 = str(uuid.uuid4())
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO sync_job (job_id, job_type, payload_json, status, progress, created_by)
            VALUES (%s,'manual_sync',%s,'running',0,'side-backfill')
            """,
            (job3, '{"datasets":["daily_basic"]}'),
        )
    mark_running(conn, job3, "side daily_basic")
    try:
        n = _sync_daily_basic(conn, job3, None)
        mark_success(conn, job3, f"ok: side daily_basic={n}")
        print(f"daily_basic done {n}", flush=True)
    except Exception as e:
        mark_failed(conn, job3, str(e))
        print(f"daily_basic fail {e}", flush=True)

    conn.close()
    print("SIDE_BACKFILL_DONE", flush=True)


if __name__ == "__main__":
    main()
