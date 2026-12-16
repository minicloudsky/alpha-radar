from __future__ import annotations

import json
import logging
import os
import time
from datetime import date, datetime, timedelta
from typing import Any

from pymysql.connections import Connection

from app.db import JobCancelled, is_cancelled, mark_progress
from app.db.writers import (
    doctor_report,
    hist_align_report_fast,
    hist_gap_report,
    persist_doctor_json,
    get_watermark,
    list_etf_symbols,
    list_hist_gap_symbols,
    list_instrument_symbols,
    list_open_fund_symbols,
    touch_watermark,
    upsert_daily_bars,
    upsert_daily_basic,
    upsert_etf_bars,
    upsert_financials,
    upsert_fund_basic,
    upsert_fund_nav,
    upsert_instruments,
    upsert_spot_snapshot,
    upsert_trading_calendar,
)
from app.industry.shenwan_l1 import backfill_industry_l1_batch
from app.providers.akshare_provider import AkshareProvider

log = logging.getLogger(__name__)


def _parse_date(v: Any, default: date | None = None) -> date | None:
    if v is None or v == "":
        return default
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    return datetime.strptime(str(v)[:10], "%Y-%m-%d").date()


def _provider() -> AkshareProvider:
    return AkshareProvider()


def _sync_instruments(conn: Connection, job_id: str) -> int:
    mark_progress(conn, job_id, 15, "fetching instruments")
    p = _provider()
    df = p.fetch_instruments()
    mark_progress(conn, job_id, 50, f"upserting instruments n={len(df)}")
    n = upsert_instruments(conn, df)
    # Preserve/recover list_date: BJ feed brings IPO dates; bars proxy fills the rest.
    try:
        from app.enrich import fill_list_date_from_bars

        mark_progress(conn, job_id, 70, "backfilling list_date from bars")
        n_ld = fill_list_date_from_bars(conn)
        mark_progress(conn, job_id, 85, f"list_date from bars≈{n_ld}")
    except Exception as e:
        log.warning("list_date bars backfill failed: %s", e)
    touch_watermark(conn, "instruments", "*", date.today(), p.name)
    return n


def _sync_calendar(conn: Connection, job_id: str) -> int:
    mark_progress(conn, job_id, 20, "fetching trading_calendar")
    p = _provider()
    df = p.fetch_trading_calendar()
    n = upsert_trading_calendar(conn, df)
    touch_watermark(conn, "trading_calendar", "*", date.today(), p.name)
    mark_progress(conn, job_id, 35, f"calendar rows={n}")
    return n


def _fetch_bars_http(symbol: str, start: str, end: str):
    """In-process HTTP fetch (sina/em/tencent). Safe when baostock is unavailable."""
    import pandas as pd

    try:
        df = _provider().fetch_daily_bars(symbol, start, end)
        if df is None or getattr(df, "empty", True):
            return pd.DataFrame() if df is not None else None, "empty"
        return df, "http"
    except Exception:
        log.exception("daily_bars http failed symbol=%s", symbol)
        return None, "error"


def _fetch_bars_batch_isolated(items: list[dict], timeout_sec: int = 180):
    """Fetch a batch of symbols in one child (one baostock login).

    items: [{symbol, start, end}, ...]
    returns: {symbol: (df, src)}
    """
    import os
    import pickle
    import signal
    import subprocess
    import sys
    import tempfile
    from pathlib import Path

    if not items:
        return {}
    fd_work, work_path = tempfile.mkstemp(prefix="ar-bars-work-", suffix=".json")
    os.close(fd_work)
    fd_out, out_path = tempfile.mkstemp(prefix="ar-bars-", suffix=".pkl")
    os.close(fd_out)
    proc = None
    try:
        Path(work_path).write_text(json.dumps(items), encoding="utf-8")
        cmd = [
            sys.executable,
            "-m",
            "app.tools.fetch_bars_child",
            "--batch",
            work_path,
            out_path,
        ]
        env = os.environ.copy()
        for k in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
            env.pop(k, None)
        env.setdefault("PYTHONPATH", os.getcwd())
        proc = subprocess.Popen(
            cmd,
            cwd=os.getcwd(),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            _stdout, stderr = proc.communicate(timeout=timeout_sec)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=5)
            except Exception:
                pass
            log.warning("bars batch child timeout n=%s", len(items))
            return {it["symbol"]: (None, "timeout") for it in items}
        raw = Path(out_path).read_bytes() if Path(out_path).exists() else b""
        if not raw:
            log.warning("bars batch child empty out code=%s err=%s", proc.returncode, (stderr or "")[:200])
            return {it["symbol"]: (None, "error") for it in items}
        payload = pickle.loads(raw)
        if payload.get("error") and not payload.get("results"):
            log.warning("bars batch child error=%s", payload.get("error"))
            return {it["symbol"]: (None, "error") for it in items}
        out: dict = {}
        results = payload.get("results") or {}
        for it in items:
            symbol = it["symbol"]
            entry = results.get(symbol) or {}
            df = entry.get("df")
            err = entry.get("error")
            if err:
                log.warning("bars batch symbol=%s err=%s", symbol, err)
            if df is None or getattr(df, "empty", True):
                out[symbol] = (df, "empty" if df is not None else "error")
            else:
                out[symbol] = (df, "baostock" if err is None and "baostock" not in str(err or "") else "http")
        return out
    except Exception:
        log.exception("bars batch child exception n=%s", len(items))
        return {it["symbol"]: (None, "error") for it in items}
    finally:
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                pass
        for p in (work_path, out_path):
            try:
                os.unlink(p)
            except OSError:
                pass


def _sync_daily_bars(
    conn: Connection,
    job_id: str,
    symbols: list[str],
    start: date,
    end: date,
    force: bool,
) -> int:
    """High-throughput daily bars sync.

    - Long hist / baostock cooldown → in-process HTTP (sina-first), high thread concurrency
    - Short incremental with baostock available → batched isolated children (login once/batch)
    """
    import os
    from concurrent.futures import ThreadPoolExecutor, as_completed

    from app.db.writers import is_trade_day
    from app.providers.baostock_gate import baostock_allowed

    total = 0
    n_sym = max(len(symbols), 1)
    # clamp end to last known open day to avoid empty weekend/holiday fetches
    effective_end = end
    probe = end
    for _ in range(14):
        open_flag = is_trade_day(conn, probe)
        if open_flag is True:
            effective_end = probe
            break
        if open_flag is False:
            probe -= timedelta(days=1)
            continue
        break
    else:
        effective_end = probe

    span_days = max((effective_end - start).days, 1)
    use_http_fast = (not baostock_allowed()) or force or span_days > 400
    # HTTP path can sustain higher concurrency; baostock path stays conservative.
    default_workers = "8" if use_http_fast else "3"
    workers = max(1, min(int(os.getenv("BARS_FETCH_WORKERS", default_workers)), 12 if use_http_fast else 4))
    batch_size = max(1, min(int(os.getenv("BARS_BATCH_SIZE", "12")), 30))

    mark_progress(
        conn,
        job_id,
        18,
        f"daily_bars mode={'http' if use_http_fast else 'batch-child'} "
        f"symbols={n_sym} workers={workers} end={effective_end}",
    )
    list_dates: dict[str, date] = {}
    already_aligned: set[str] = set()
    if force and symbols:
        # Only inspect this batch (full-market MIN(trade_date) GROUP BY is too slow).
        with conn.cursor() as cur:
            placeholders = ",".join(["%s"] * len(symbols))
            cur.execute(
                f"SELECT symbol, list_date FROM instruments WHERE symbol IN ({placeholders}) AND list_date IS NOT NULL",
                symbols,
            )
            for row in cur.fetchall():
                ld = row["list_date"]
                if hasattr(ld, "date"):
                    ld = ld.date()
                list_dates[row["symbol"]] = ld
            cur.execute(
                f"""
                SELECT b.symbol, MIN(b.trade_date) AS first_d, i.list_date
                FROM daily_bars b
                INNER JOIN instruments i ON i.symbol=b.symbol AND i.list_date IS NOT NULL
                WHERE b.symbol IN ({placeholders})
                GROUP BY b.symbol, i.list_date
                """,
                symbols,
            )
            for row in cur.fetchall():
                ld = row["list_date"]
                fd = row["first_d"]
                if hasattr(ld, "date"):
                    ld = ld.date()
                if hasattr(fd, "date"):
                    fd = fd.date()
                if ld and fd and (fd - ld).days <= 5:
                    already_aligned.add(row["symbol"])
        if already_aligned:
            mark_progress(
                conn,
                job_id,
                19,
                f"force resume: skip {len(already_aligned)}/{n_sym} already-aligned in batch",
            )

    timeouts = 0
    skipped = 0
    done = 0
    t0 = time.time()
    # Build work queue first (skip aligned / watermark-complete), then fetch in parallel.
    work: list[tuple[int, str, str, str]] = []  # (index, symbol, start, end)
    for i, symbol in enumerate(symbols):
        sym_start = start
        if force and symbol in already_aligned:
            skipped += 1
            done += 1
            continue
        if force and symbol in list_dates:
            sym_start = max(start, list_dates[symbol])
        if not force:
            wm = get_watermark(conn, "daily_bars", symbol)
            if wm:
                sym_start = max(start, wm + timedelta(days=1))
        if sym_start > effective_end:
            skipped += 1
            done += 1
            continue
        work.append((i, symbol, sym_start.isoformat(), effective_end.isoformat()))

    mark_progress(
        conn,
        job_id,
        20,
        f"daily_bars plan fetch={len(work)} skip={skipped}/{n_sym} workers={workers} "
        f"mode={'http' if use_http_fast else 'batch'} end={effective_end}",
    )

    def _flush_progress(current_sym: str = "") -> None:
        if is_cancelled(conn, job_id):
            raise JobCancelled(f"cancelled during daily_bars at {done}/{n_sym}")
        elapsed = max(time.time() - t0, 0.1)
        rate = done / elapsed
        eta = int((n_sym - done) / rate) if rate > 0 else -1
        eta_s = f" eta≈{eta}s" if eta >= 0 else ""
        pct = 20 + int(65 * done / n_sym)
        sym_bit = f" {current_sym}" if current_sym else ""
        mark_progress(
            conn,
            job_id,
            min(pct, 90),
            f"daily_bars {done}/{n_sym}{sym_bit} rows={total} timeouts={timeouts} "
            f"skip={skipped} workers={workers}{eta_s}",
        )

    def _commit_one(symbol: str, df, src: str) -> None:
        nonlocal total, timeouts
        if src == "timeout":
            timeouts += 1
        try:
            source = "baostock" if src == "baostock" else "http"
            n = upsert_daily_bars(conn, df, source)
            total += n
            if df is not None and not getattr(df, "empty", True):
                touch_watermark(conn, "daily_bars", symbol, max(df["trade_date"]), source)
            elif not force and src != "timeout":
                touch_watermark(conn, "daily_bars", symbol, effective_end, source)
        except Exception:
            log.exception("daily_bars upsert failed symbol=%s", symbol)

    if use_http_fast:
        # Sliding window of parallel HTTP fetches; upsert serially (pymysql not thread-safe).
        inflight: dict = {}
        wi = 0
        with ThreadPoolExecutor(max_workers=workers) as pool:
            while wi < len(work) or inflight:
                while wi < len(work) and len(inflight) < workers:
                    idx, symbol, s0, s1 = work[wi]
                    fut = pool.submit(_fetch_bars_http, symbol, s0, s1)
                    inflight[fut] = (idx, symbol)
                    wi += 1
                if not inflight:
                    break
                for fut in as_completed(list(inflight.keys()), timeout=None):
                    idx, symbol = inflight.pop(fut)
                    try:
                        df, src = fut.result()
                    except Exception:
                        log.exception("daily_bars failed symbol=%s", symbol)
                        df, src = None, "error"
                    _commit_one(symbol, df, src)
                    done += 1
                    if done % max(1, workers) == 0 or done == n_sym:
                        _flush_progress(symbol)
                    break  # refill window
    else:
        # Batched isolated children: fewer process spawns, one baostock login per batch.
        batches: list[list[tuple[int, str, str, str]]] = []
        for i in range(0, len(work), batch_size):
            batches.append(work[i : i + batch_size])
        inflight = {}
        bi = 0
        # Parallelism counted in batches; workers ≈ concurrent children.
        with ThreadPoolExecutor(max_workers=workers) as pool:
            while bi < len(batches) or inflight:
                while bi < len(batches) and len(inflight) < workers:
                    batch = batches[bi]
                    items = [{"symbol": s, "start": s0, "end": s1} for _, s, s0, s1 in batch]
                    # ~8s/symbol worst-case http fallback inside child + login
                    timeout = max(120, 20 * len(items))
                    fut = pool.submit(_fetch_bars_batch_isolated, items, timeout)
                    inflight[fut] = batch
                    bi += 1
                if not inflight:
                    break
                for fut in as_completed(list(inflight.keys()), timeout=None):
                    batch = inflight.pop(fut)
                    try:
                        results = fut.result()
                    except Exception:
                        log.exception("daily_bars batch failed n=%s", len(batch))
                        results = {s: (None, "error") for _, s, _, _ in batch}
                    for _, symbol, _, _ in batch:
                        df, src = results.get(symbol, (None, "error"))
                        _commit_one(symbol, df, src)
                        done += 1
                    _flush_progress(batch[-1][1] if batch else "")
                    break
    _flush_progress()
    return total


def _sync_daily_basic(
    conn: Connection,
    job_id: str,
    symbols: list[str] | None,
    payload: dict[str, Any] | None = None,
) -> int:
    import os

    import pandas as pd

    payload = payload or {}
    mark_progress(conn, job_id, 70, "fetching daily_basic")
    p = _provider()
    df = p.fetch_daily_basic_from_spot(symbols)
    source = p.name
    if df is None or df.empty:
        # L8: optional Tushare valuation when token present
        try:
            from app.providers.tushare_provider import TushareProvider

            ts = TushareProvider()
            if ts.enabled():
                mark_progress(conn, job_id, 71, "spot empty → tushare daily_basic")
                with conn.cursor() as cur:
                    cur.execute("SELECT MAX(trade_date) AS d FROM daily_bars")
                    row = cur.fetchone()
                    d = row["d"] if row else None
                if d is not None:
                    trade_date = d.isoformat() if hasattr(d, "isoformat") else str(d)[:10]
                    syms = symbols or list_instrument_symbols(conn, limit=None)
                    df = ts.fetch_daily_basic_batch(syms, trade_date)
                    if df is not None and not df.empty:
                        source = "tushare"
        except Exception as e:
            log.warning("tushare daily_basic skipped: %s", e)
    if df is None or df.empty:
        # fallback: baostock pe/pb on latest bars date (may be blacklisted)
        mark_progress(conn, job_id, 72, "spot empty → baostock valuation")
        with conn.cursor() as cur:
            cur.execute("SELECT MAX(trade_date) AS d FROM daily_bars")
            row = cur.fetchone()
            d = row["d"] if row else None
        if d is not None:
            trade_date = d.isoformat() if hasattr(d, "isoformat") else str(d)[:10]
            syms = symbols or list_instrument_symbols(conn, limit=None)
            if symbols is None and len(syms) > 2500:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT DISTINCT symbol FROM daily_bars WHERE trade_date=%s ORDER BY symbol",
                        (d,),
                    )
                    syms = [r["symbol"] for r in cur.fetchall()]
            mark_progress(conn, job_id, 75, f"baostock basic symbols={len(syms)} date={trade_date}")
            try:
                df = p.fetch_daily_basic_baostock_batch(syms, trade_date)
                source = "baostock"
            except Exception as e:
                log.warning("baostock daily_basic failed: %s — continue with dv_ttm patch only", e)
                df = pd.DataFrame()
                source = "dividend_ttm"
        else:
            df = pd.DataFrame()
            source = "dividend_ttm"
    n = upsert_daily_basic(conn, df, source) if df is not None and not df.empty else 0

    # Patch dv_ttm from dividend history when missing (EM clist often blocked)
    try:
        mark_progress(conn, job_id, 82, "fetching dv_ttm from dividends")
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT b.symbol, b.close
                FROM daily_bars b
                INNER JOIN (
                  SELECT symbol, MAX(trade_date) AS mx FROM daily_bars GROUP BY symbol
                ) t ON b.symbol=t.symbol AND b.trade_date=t.mx
                """
            )
            price_map = {r["symbol"]: float(r["close"]) for r in cur.fetchall() if r.get("close")}
            # Anchor to recent basic date with best dv coverage (then row density)
            cur.execute(
                """
                SELECT trade_date, COUNT(*) AS c, SUM(dv_ttm IS NOT NULL) AS dv
                FROM daily_basic
                WHERE trade_date >= DATE_SUB(CURDATE(), INTERVAL 21 DAY)
                GROUP BY trade_date
                ORDER BY dv DESC, c DESC, trade_date DESC
                LIMIT 1
                """
            )
            row = cur.fetchone()
            anchor = row["trade_date"] if row and row.get("trade_date") else None
            if anchor is None:
                cur.execute("SELECT MAX(trade_date) AS mx FROM daily_bars")
                br = cur.fetchone()
                anchor = br["mx"] if br and br.get("mx") else date.today()
        syms = symbols or list(price_map.keys())
        # skip symbols that already have dv_ttm on the anchor slice
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT DISTINCT symbol FROM daily_basic
                WHERE dv_ttm IS NOT NULL AND trade_date=%s
                """,
                (anchor,),
            )
            have = {r["symbol"] for r in cur.fetchall()}
        need = [s for s in syms if s in price_map and s not in have]
        cap = int(payload.get("dv_ttm_max") or os.getenv("DV_TTM_MAX_SYMBOLS", "800"))
        offset = int(payload.get("dv_ttm_offset") or os.getenv("DV_TTM_OFFSET", "0"))
        if len(need) > offset:
            need = need[offset:]
        else:
            need = []
        if len(need) > cap:
            need = need[:cap]
        workers = max(4, min(int(os.getenv("DV_TTM_WORKERS", "16")), 32))
        if need:
            mark_progress(
                conn,
                job_id,
                84,
                f"dv_ttm batch asof={anchor} offset={offset} n={len(need)} w={workers}",
            )
            dv_df = p.fetch_dv_ttm_from_dividends(
                need, price_by_symbol=price_map, max_workers=workers, trade_date=anchor
            )
            if dv_df is not None and not dv_df.empty:
                n_dv = upsert_daily_basic(conn, dv_df, "dividend_ttm")
                n += n_dv
                mark_progress(
                    conn,
                    job_id,
                    88,
                    f"dv_ttm patched={n_dv} asof={anchor} remaining≈{max(0, len(syms) - len(have) - offset - len(need))}",
                )
        else:
            mark_progress(conn, job_id, 88, f"dv_ttm nothing to patch asof={anchor}")
    except Exception as e:
        log.exception("dv_ttm patch failed: %s", e)

    touch_watermark(conn, "daily_basic", "*", date.today(), source)
    mark_progress(conn, job_id, 90, f"daily_basic upserted={n}")
    return n


def _sync_financials(conn: Connection, job_id: str, report_date: str | None = None) -> int:
    mark_progress(conn, job_id, 20, "fetching financials yjbb")
    p = _provider()
    df = p.fetch_financials_yjbb(report_date)
    mark_progress(conn, job_id, 55, f"upserting financials n={len(df)}")
    n = upsert_financials(conn, df, "akshare_yjbb")
    # derive rough PE/PB from latest close + EPS/BPS when daily_basic empty
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS c FROM daily_basic")
            basic_n = cur.fetchone()["c"]
        if basic_n == 0 and not df.empty:
            mark_progress(conn, job_id, 70, "deriving pe/pb from close×eps/bps")
            rows = []
            with conn.cursor() as cur:
                for _, r in df.iterrows():
                    eps = r.get("eps")
                    bps = r.get("bps")
                    cur.execute(
                        "SELECT trade_date, close FROM daily_bars WHERE symbol=%s ORDER BY trade_date DESC LIMIT 1",
                        (r["symbol"],),
                    )
                    bar = cur.fetchone()
                    if not bar:
                        continue
                    close = float(bar["close"])
                    pe = None
                    pb = None
                    try:
                        if eps is not None and float(eps) > 0:
                            pe = close / float(eps)
                    except Exception:
                        pe = None
                    try:
                        if bps is not None and float(bps) > 0:
                            pb = close / float(bps)
                    except Exception:
                        pb = None
                    if pe is None and pb is None:
                        continue
                    rows.append(
                        {
                            "symbol": r["symbol"],
                            "trade_date": bar["trade_date"],
                            "pe_ttm": pe,
                            "pb": pb,
                            "ps_ttm": None,
                            "dv_ttm": None,
                            "total_mv": None,
                            "circ_mv": None,
                            "volume_ratio": None,
                        }
                    )
            if rows:
                import pandas as pd

                upsert_daily_basic(conn, pd.DataFrame(rows), "derived_yjbb")
    except Exception:
        log.exception("derive daily_basic from yjbb failed")
    # M2: DuPont ROA backfill where roa missing but roe+debt available
    try:
        mark_progress(conn, job_id, 80, "dupont roa backfill")
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE financials
                SET roa = ROUND(roe * (1.0 - debt_to_asset / 100.0), 4)
                WHERE roa IS NULL
                  AND roe IS NOT NULL
                  AND debt_to_asset IS NOT NULL
                  AND debt_to_asset >= 0 AND debt_to_asset < 100
                """
            )
            n_roa = int(cur.rowcount or 0)
            # soft proxy when only ROE present
            cur.execute(
                """
                UPDATE financials
                SET roa = ROUND(roe * 0.6, 4)
                WHERE roa IS NULL AND roe IS NOT NULL
                """
            )
            n_roa += int(cur.rowcount or 0)
        mark_progress(conn, job_id, 85, f"roa backfilled≈{n_roa}")
    except Exception:
        log.exception("roa backfill failed")
    touch_watermark(conn, "financials", "*", date.today(), "akshare_yjbb")
    mark_progress(conn, job_id, 90, f"financials upserted={n}")
    return n


def _sync_etf_basic(conn: Connection, job_id: str) -> int:
    mark_progress(conn, job_id, 25, "fetching etf basic")
    p = _provider()
    df = p.fetch_etf_basic()
    n = upsert_fund_basic(conn, df)
    touch_watermark(conn, "fund_basic", "*", date.today(), p.name)
    return n


def _sync_etf_bars(
    conn: Connection,
    job_id: str,
    symbols: list[str],
    start: date,
    end: date,
    force: bool,
) -> int:
    p = _provider()
    total = 0
    n_sym = max(len(symbols), 1)
    for i, symbol in enumerate(symbols):
        sym_start = start
        if not force:
            wm = get_watermark(conn, "etf_bars", symbol)
            if wm:
                sym_start = wm + timedelta(days=1)
        if sym_start > end:
            continue
        try:
            df = p.fetch_etf_bars(symbol, sym_start.isoformat(), end.isoformat())
            n = upsert_etf_bars(conn, df, "akshare_sina")
            total += n
            last = end
            if df is not None and not df.empty:
                last = max(df["trade_date"])
            touch_watermark(conn, "etf_bars", symbol, last, "akshare_sina")
        except Exception:
            log.exception("etf_bars failed symbol=%s", symbol)
        if i % 5 == 0 or i + 1 == n_sym:
            pct = 40 + int(45 * (i + 1) / n_sym)
            mark_progress(conn, job_id, min(pct, 90), f"etf_bars {i+1}/{n_sym} rows={total}")
        time.sleep(0.2)
    return total


def _sync_open_fund_basic(conn: Connection, job_id: str) -> int:
    mark_progress(conn, job_id, 20, "fetching open fund basic")
    p = _provider()
    df = p.fetch_open_fund_basic()
    n = upsert_fund_basic(conn, df)
    touch_watermark(conn, "open_fund_basic", "*", date.today(), p.name)
    mark_progress(conn, job_id, 35, f"open_fund_basic={n}")
    return n


def _sync_fund_nav(
    conn: Connection,
    job_id: str,
    symbols: list[str],
    start: date,
    end: date,
    force: bool,
) -> int:
    p = _provider()
    total = 0
    n_sym = max(len(symbols), 1)
    for i, symbol in enumerate(symbols):
        sym_start = start
        if not force:
            wm = get_watermark(conn, "fund_nav", symbol)
            if wm:
                sym_start = wm + timedelta(days=1)
        if sym_start > end:
            continue
        try:
            df = p.fetch_fund_nav(symbol, sym_start.isoformat(), end.isoformat())
            n = upsert_fund_nav(conn, df, "akshare")
            total += n
            last = end
            if df is not None and not df.empty:
                last = max(df["nav_date"])
            touch_watermark(conn, "fund_nav", symbol, last, "akshare")
        except Exception:
            log.exception("fund_nav failed symbol=%s", symbol)
        if i % 5 == 0 or i + 1 == n_sym:
            pct = 40 + int(50 * (i + 1) / n_sym)
            mark_progress(conn, job_id, min(pct, 95), f"fund_nav {i+1}/{n_sym} rows={total}")
        time.sleep(0.15)
    return total


def _enqueue_analyze_via_api(payload: dict[str, Any] | None = None) -> str | None:
    """Best-effort POST analyze_daily after EOD (uses local API)."""
    import os
    import urllib.error
    import urllib.request

    api = (
        os.environ.get("AR_API_BASE")
        or os.environ.get("API_BASE_URL")
        or "http://127.0.0.1:8080"
    ).rstrip("/")
    if not api.endswith("/api/v1"):
        api = f"{api}/api/v1"
    body = json.dumps(
        {
            "job_type": "analyze_daily",
            "payload": payload or {"limit": 0, "asset_classes": ["stock", "etf", "fund"]},
            "created_by": "eod-chain",
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{api}/sync/jobs",
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        job = (data.get("data") or {}) if isinstance(data, dict) else {}
        return job.get("job_id")
    except Exception as e:
        log.warning("chain analyze enqueue failed: %s", e)
        return None


def handle_job(conn: Connection, job_type: str, payload: dict[str, Any], job_id: str) -> str:
    datasets = payload.get("datasets") or []
    if isinstance(datasets, str):
        datasets = [datasets]
    symbols = payload.get("symbols")
    if symbols == []:
        symbols = None
    force = bool(payload.get("force", False))
    end = _parse_date(payload.get("end_date"), date.today()) or date.today()
    start = _parse_date(payload.get("start_date"))
    if start is None:
        start = end - timedelta(days=30)

    # limit missing → per-path defaults; <=0 → full universe (explicit all)
    _limit_raw = payload.get("limit", "__missing__")
    limit_all = False
    if _limit_raw == "__missing__":
        limit = None
    else:
        limit = int(_limit_raw)
        if limit <= 0:
            limit_all = True
            limit = None

    def _sym_limit(default: int | None) -> int | None:
        if limit_all:
            return None
        return limit if limit is not None else default

    if job_type == "noop":
        mark_progress(conn, job_id, 50, "noop")
        time.sleep(0.05)
        return "ok: noop"

    if job_type == "doctor":
        report = doctor_report(conn)
        report_path = persist_doctor_json(report, "latest.json")
        gaps = report.get("hist_gaps") or {}
        warnings = report.get("warnings") or []
        try:
            # optional: copy analyzer notify if PYTHONPATH includes analyzer; else inline webhook
            import sys
            from pathlib import Path

            ana = Path(__file__).resolve().parents[3] / "analyzer"
            if str(ana) not in sys.path:
                sys.path.insert(0, str(ana))
            from app.notify import push_doctor_alert  # type: ignore

            push_doctor_alert(str(report.get("level") or ""), list(warnings))
        except Exception:
            pass
        summary = {
            "level": report.get("level"),
            "report_file": report_path,
            "instruments": report.get("instruments"),
            "daily_bars_symbols_on_max_date": report.get("daily_bars_symbols_on_max_date"),
            "etf_count": report.get("etf_count"),
            "hist_gaps": {
                "stock_coverage_pct": gaps.get("stock_coverage_pct"),
                "stock_list_align_pct": gaps.get("stock_list_align_pct"),
                "stock_gap_count": gaps.get("stock_gap_count"),
                "stock_no_bars": gaps.get("stock_no_bars"),
                "etf_gap_count": gaps.get("etf_gap_count"),
            },
            "warnings": warnings[:5],
        }
        return json.dumps(summary, ensure_ascii=False)[:500]

    if job_type == "hist_gap":
        mark_progress(conn, job_id, 40, "scanning hist gaps")
        report = hist_gap_report(conn, sample_limit=int(payload.get("sample_limit") or 40))
        report_path = persist_doctor_json(report, "hist_gaps_latest.json")
        summary = {
            "report_file": report_path,
            "stock_gap_count": report.get("stock_gap_count"),
            "stock_coverage_pct": report.get("stock_coverage_pct"),
            "stock_list_align_pct": report.get("stock_list_align_pct"),
            "stock_no_bars": report.get("stock_no_bars"),
            "etf_gap_count": report.get("etf_gap_count"),
            "sample": [g.get("symbol") for g in (report.get("stock_gap_sample") or [])[:8]],
        }
        return json.dumps(summary, ensure_ascii=False)[:500]

    if job_type == "industry_l1_backfill":
        mark_progress(conn, job_id, 30, "backfill industry_l1")
        stats = backfill_industry_l1_batch(conn)
        mark_progress(conn, job_id, 95, f"updated={stats['updated']}/{stats['scanned']}")
        return json.dumps(stats, ensure_ascii=False)[:500]

    if job_type in {"daily_eod", "manual_sync"}:
        # default daily_eod datasets
        if job_type == "daily_eod" and not datasets:
            datasets = ["trading_calendar", "instruments", "daily_bars", "etf_basic", "etf_bars"]

        want_cal = not datasets or "trading_calendar" in datasets or "calendar" in datasets
        want_inst = not datasets or "instruments" in datasets
        want_bars = not datasets or "daily_bars" in datasets
        want_basic = "daily_basic" in datasets  # optional; spot often flaky
        want_etf_basic = not datasets or "etf_basic" in datasets or "fund_basic" in datasets
        want_etf_bars = not datasets or "etf_bars" in datasets
        want_open_fund = "open_fund_basic" in datasets or "fund_open_basic" in datasets
        want_fund_nav = "fund_nav" in datasets
        want_financials = "financials" in datasets

        # if datasets explicitly provided, only run listed ones
        if datasets:
            want_cal = "trading_calendar" in datasets or "calendar" in datasets
            want_inst = "instruments" in datasets
            want_bars = "daily_bars" in datasets
            want_basic = "daily_basic" in datasets
            want_etf_basic = "etf_basic" in datasets or "fund_basic" in datasets
            want_etf_bars = "etf_bars" in datasets
            want_open_fund = "open_fund_basic" in datasets or "fund_open_basic" in datasets
            want_fund_nav = "fund_nav" in datasets
            want_financials = "financials" in datasets

        msg_parts: list[str] = []

        if want_cal:
            try:
                n = _sync_calendar(conn, job_id)
                msg_parts.append(f"calendar={n}")
            except Exception as e:
                log.exception("calendar failed")
                msg_parts.append(f"calendar_error={e}")

        if want_inst:
            n = _sync_instruments(conn, job_id)
            msg_parts.append(f"instruments={n}")

        if want_etf_basic:
            try:
                n = _sync_etf_basic(conn, job_id)
                msg_parts.append(f"etf_basic={n}")
            except Exception as e:
                log.exception("etf_basic failed")
                msg_parts.append(f"etf_basic_error={e}")

        syms = symbols
        prefer_gaps = bool(payload.get("prefer_gaps", force and not symbols))
        gap_offset = int(payload.get("gap_offset") or 0)
        if want_bars:
            if not syms:
                if prefer_gaps:
                    mark_progress(
                        conn,
                        job_id,
                        12,
                        f"selecting hist-gap symbols limit={_sym_limit(80)} offset={gap_offset}",
                    )
                    syms = list_hist_gap_symbols(
                        conn,
                        limit=_sym_limit(80),
                        offset=gap_offset,
                        job_id=job_id,
                    )
                    msg_parts.append(f"gap_pool={len(syms)} offset={gap_offset}")
                else:
                    syms = list_instrument_symbols(conn, limit=limit)
            if not syms:
                if prefer_gaps:
                    msg_parts.append("gap_pool=0")
                else:
                    raise ValueError("no symbols for daily_bars; sync instruments first")
            else:
                claimed = list(syms) if prefer_gaps else []
                try:
                    n = _sync_daily_bars(conn, job_id, syms, start, end, force)
                finally:
                    if claimed:
                        try:
                            from app.db.gap_claim import release_symbols

                            release_symbols(claimed, job_id)
                        except Exception:
                            log.exception("release gap claims failed")
                msg_parts.append(f"daily_bars_rows={n}")
                # Empty hist backfill is not success — forces keeper to retry.
                if (force or prefer_gaps) and n == 0:
                    raise RuntimeError(
                        "hist backfill wrote 0 rows for "
                        f"{len(syms)} symbols (provider empty/blacklist?); "
                        + ", ".join(msg_parts)
                    )
                # Don't block the pipeline on full-table coverage SQL (was stalling ~1–2min
                # at 92%). /sync/progress already computes live align; doctor job does deep report.
                # Best-effort async refresh of hist_gaps_latest.json, throttled across workers.
                if force or prefer_gaps:
                    try:
                        import os
                        import threading
                        from pathlib import Path

                        data_dir = os.environ.get("ALPHA_DATA_DIR")
                        if data_dir:
                            gaps_path = Path(data_dir) / "doctor" / "hist_gaps_latest.json"
                        else:
                            root = Path(__file__).resolve().parents[4]
                            gaps_path = root / "data" / "doctor" / "hist_gaps_latest.json"

                        def _refresh_coverage() -> None:
                            try:
                                if gaps_path.exists() and (time.time() - gaps_path.stat().st_mtime) < 90:
                                    return
                                lock = gaps_path.with_suffix(".lock")
                                try:
                                    fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                                    os.close(fd)
                                except FileExistsError:
                                    return
                                try:
                                    from app.config import load_settings
                                    from app.db import connect as _connect

                                    c2 = _connect(load_settings().mysql)
                                    try:
                                        gaps = hist_align_report_fast(c2, sample_limit=20)
                                        persist_doctor_json(gaps, "hist_gaps_latest.json")
                                    finally:
                                        c2.close()
                                finally:
                                    try:
                                        lock.unlink()
                                    except OSError:
                                        pass
                            except Exception:
                                log.exception("async hist coverage refresh failed")

                        threading.Thread(
                            target=_refresh_coverage, name="hist-cov-refresh", daemon=True
                        ).start()
                        msg_parts.append("coverage_refresh=async")
                    except Exception as e:
                        msg_parts.append(f"coverage_refresh_error={e}")

        if want_basic:
            try:
                n = _sync_daily_basic(conn, job_id, symbols, payload=payload)
                msg_parts.append(f"daily_basic_rows={n}")
            except Exception as e:
                log.exception("daily_basic failed")
                msg_parts.append(f"daily_basic_error={e}")

        if want_etf_bars:
            etf_syms = symbols
            if not etf_syms:
                etf_syms = list_etf_symbols(conn, limit=limit)
            if not etf_syms:
                # try fetch list on the fly
                try:
                    _sync_etf_basic(conn, job_id)
                    etf_syms = list_etf_symbols(conn, limit=_sym_limit(20))
                except Exception:
                    etf_syms = []
            if not etf_syms:
                msg_parts.append("etf_bars_skipped=no_symbols")
            else:
                # default safety: omit limit → small set; limit=0 (limit_all) → full universe
                if symbols is None and limit is None and not limit_all and job_type == "manual_sync":
                    etf_syms = etf_syms[:20]
                n = _sync_etf_bars(conn, job_id, etf_syms, start, end, force)
                msg_parts.append(f"etf_bars_rows={n}")

        if want_open_fund:
            try:
                n = _sync_open_fund_basic(conn, job_id)
                msg_parts.append(f"open_fund_basic={n}")
            except Exception as e:
                log.exception("open_fund_basic failed")
                msg_parts.append(f"open_fund_basic_error={e}")

        if want_fund_nav:
            fund_syms = symbols
            if not fund_syms:
                fund_syms = list_open_fund_symbols(conn, limit=limit)
            if not fund_syms:
                try:
                    _sync_open_fund_basic(conn, job_id)
                    fund_syms = list_open_fund_symbols(conn, limit=limit or 30)
                except Exception:
                    fund_syms = []
            if not fund_syms:
                msg_parts.append("fund_nav_skipped=no_symbols")
            else:
                if symbols is None and limit is None and job_type == "manual_sync":
                    fund_syms = fund_syms[:30]
                n = _sync_fund_nav(conn, job_id, fund_syms, start, end, force)
                msg_parts.append(f"fund_nav_rows={n}")

        if want_financials:
            try:
                n = _sync_financials(conn, job_id, payload.get("report_date"))
                msg_parts.append(f"financials={n}")
            except Exception as e:
                log.exception("financials failed")
                msg_parts.append(f"financials_error={e}")

        # daily_eod → analyze_daily chain (TECH_DESIGN §10.3); skip if cancelled.
        chain = payload.get("chain_analyze")
        if chain is None:
            import os

            chain = os.getenv("CHAIN_ANALYZE_AFTER_EOD", "1") == "1"
        if job_type == "daily_eod" and chain and not is_cancelled(conn, job_id):
            ana_id = _enqueue_analyze_via_api(
                {
                    "limit": 0 if limit is None or int(limit) <= 0 else int(limit),
                    "asset_classes": payload.get("asset_classes") or ["stock", "etf", "fund"],
                }
            )
            if ana_id:
                msg_parts.append(f"chained_analyze={ana_id[:8]}")
            else:
                msg_parts.append("chained_analyze=failed")

        return "ok: " + ", ".join(msg_parts)

    if job_type == "financials":
        n = _sync_financials(conn, job_id, payload.get("report_date"))
        msg = f"ok: financials={n}"
        if payload.get("fill_debt") or payload.get("enrich_debt"):
            n_debt = _batch_fill_debt(conn, job_id, limit=int(payload.get("debt_limit") or 200))
            msg += f" debt_filled≈{n_debt}"
        return msg

    if job_type == "debt_fill":
        n_debt = _batch_fill_debt(conn, job_id, limit=int(payload.get("limit") or payload.get("debt_limit") or 300))
        return f"ok: debt_fill≈{n_debt}"

    if job_type == "fund_nav":
        msg_parts: list[str] = []
        try:
            n = _sync_open_fund_basic(conn, job_id)
            msg_parts.append(f"open_fund_basic={n}")
        except Exception as e:
            log.exception("open_fund_basic failed")
            msg_parts.append(f"open_fund_basic_error={e}")
        fund_syms = symbols
        if not fund_syms:
            fund_syms = list_open_fund_symbols(conn, limit=_sym_limit(300))
        if not fund_syms:
            return "ok: " + ", ".join(msg_parts + ["fund_nav_skipped=no_symbols"])
        n = _sync_fund_nav(conn, job_id, fund_syms, start, end, force)
        msg_parts.append(f"fund_nav_rows={n}")
        return "ok: " + ", ".join(msg_parts)

    if job_type == "intraday_spot":
        return _sync_intraday_spot(conn, job_id, symbols)

    raise ValueError(f"unsupported sync job_type: {job_type}")


def _batch_fill_debt(conn: Connection, job_id: str, limit: int = 200) -> int:
    """Fill debt_to_asset / ROA gaps for latest financials rows missing leverage."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    from app.config import load_settings
    from app.db.mysql import connect as _connect
    from app.enrich import _fill_debt

    limit = max(1, min(int(limit or 200), 1500))
    workers = max(1, min(int(os.getenv("DEBT_FILL_WORKERS", "10")), 24))
    mark_progress(conn, job_id, 30, f"debt_fill select limit={limit} workers={workers}")
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT f.symbol
            FROM financials f
            INNER JOIN (
              SELECT symbol, MAX(end_date) AS mx FROM financials GROUP BY symbol
            ) t ON f.symbol=t.symbol AND f.end_date=t.mx
            WHERE f.debt_to_asset IS NULL
            ORDER BY f.symbol
            LIMIT %s
            """,
            (limit,),
        )
        syms = [r["symbol"] for r in cur.fetchall()]
    if not syms:
        mark_progress(conn, job_id, 90, "debt_fill nothing to do")
        return 0

    cfg = load_settings().mysql
    done = 0
    ok = 0

    def _one(sym: str) -> bool:
        local = _connect(cfg)
        try:
            _fill_debt(local, sym)
            return True
        except Exception as e:
            log.warning("debt_fill %s: %s", sym, e)
            return False
        finally:
            local.close()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_one, s): s for s in syms}
        for fut in as_completed(futs):
            if is_cancelled(conn, job_id):
                for pending in futs:
                    pending.cancel()
                raise JobCancelled("cancelled during debt_fill")
            done += 1
            try:
                if fut.result():
                    ok += 1
            except Exception as e:
                log.warning("debt_fill future: %s", e)
            if done % 5 == 0 or done == len(syms):
                mark_progress(
                    conn,
                    job_id,
                    min(90, 35 + int(55 * done / len(syms))),
                    f"debt_fill {done}/{len(syms)} ok≈{ok} w={workers}",
                )
    # refresh DuPont ROA after new debt rows
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE financials
                SET roa = ROUND(roe * (1.0 - debt_to_asset / 100.0), 4)
                WHERE debt_to_asset IS NOT NULL AND debt_to_asset >= 0 AND debt_to_asset < 100
                  AND roe IS NOT NULL
                  AND (roa IS NULL OR ABS(roa - ROUND(roe * 0.6, 4)) < 1e-6)
                """
            )
    except Exception:
        log.exception("debt_fill roa refresh failed")
    return ok


def _sync_intraday_spot(conn: Connection, job_id: str, symbols: list[str] | None) -> str:
    mark_progress(conn, job_id, 20, "fetching intraday spot")
    p = _provider()
    df = p.fetch_intraday_spot(symbols)
    if df is None or df.empty:
        return "ok: intraday_spot=0"
    mark_progress(conn, job_id, 70, f"upserting spot n={len(df)}")
    n = upsert_spot_snapshot(conn, df)
    touch_watermark(conn, "intraday_spot", "*", date.today(), p.name)
    mark_progress(conn, job_id, 95, f"spot upserted={n}")
    return f"ok: intraday_spot={n}"
