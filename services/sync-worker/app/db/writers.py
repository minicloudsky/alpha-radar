from __future__ import annotations

import bisect
import json
import os
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
from pymysql.connections import Connection

from app.industry.shenwan_l1 import ensure_l1


def _none_if_nan(v: Any) -> Any:
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except Exception:
        pass
    return v


def upsert_instruments(conn: Connection, df: pd.DataFrame) -> int:
    if df is None or df.empty:
        return 0
    sql = """
    INSERT INTO instruments
      (symbol, code, name, exchange, asset_type, industry, industry_l1, list_date, delist_date, is_st, status)
    VALUES
      (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    ON DUPLICATE KEY UPDATE
      name=VALUES(name),
      exchange=VALUES(exchange),
      asset_type=VALUES(asset_type),
      industry=COALESCE(NULLIF(VALUES(industry), ''), industry),
      industry_l1=COALESCE(NULLIF(VALUES(industry_l1), ''), industry_l1),
      list_date=COALESCE(VALUES(list_date), list_date),
      delist_date=COALESCE(VALUES(delist_date), delist_date),
      is_st=VALUES(is_st),
      status=VALUES(status)
    """
    rows = []
    for _, r in df.iterrows():
        ind = _none_if_nan(r.get("industry"))
        ind_l1 = ensure_l1(_none_if_nan(r.get("industry_l1")), ind)
        rows.append(
            (
                r["symbol"],
                r["code"],
                r["name"],
                r["exchange"],
                r.get("asset_type", "stock"),
                ind,
                ind_l1,
                _none_if_nan(r.get("list_date")),
                _none_if_nan(r.get("delist_date")),
                int(r.get("is_st") or 0),
                r.get("status", "L"),
            )
        )
    with conn.cursor() as cur:
        cur.executemany(sql, rows)
    return len(rows)


def upsert_daily_bars(conn: Connection, df: pd.DataFrame, source: str) -> int:
    if df is None or df.empty:
        return 0
    now = datetime.now()
    sql = """
    INSERT INTO daily_bars
      (symbol, trade_date, open, high, low, close, pre_close, pct_chg, vol, amount, turnover, adj_factor, source, fetched_at)
    VALUES
      (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    ON DUPLICATE KEY UPDATE
      open=VALUES(open), high=VALUES(high), low=VALUES(low), close=VALUES(close),
      pre_close=VALUES(pre_close), pct_chg=VALUES(pct_chg), vol=VALUES(vol),
      amount=VALUES(amount), turnover=VALUES(turnover), adj_factor=VALUES(adj_factor),
      source=VALUES(source), fetched_at=VALUES(fetched_at)
    """
    rows = []
    for _, r in df.iterrows():
        rows.append(
            (
                r["symbol"],
                r["trade_date"],
                _none_if_nan(r["open"]),
                _none_if_nan(r["high"]),
                _none_if_nan(r["low"]),
                _none_if_nan(r["close"]),
                _none_if_nan(r.get("pre_close")),
                _none_if_nan(r.get("pct_chg")),
                _none_if_nan(r.get("vol")),
                _none_if_nan(r.get("amount")),
                _none_if_nan(r.get("turnover")),
                _none_if_nan(r.get("adj_factor")),
                source,
                now,
            )
        )
    with conn.cursor() as cur:
        cur.executemany(sql, rows)
    return len(rows)


def upsert_financials(conn: Connection, df: pd.DataFrame, source: str) -> int:
    if df is None or df.empty:
        return 0
    now = datetime.now()
    sql = """
    INSERT INTO financials
      (symbol, end_date, ann_date, roe, roa, revenue, n_income, revenue_yoy, n_income_yoy,
       gross_margin, debt_to_asset, source, fetched_at)
    VALUES
      (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    ON DUPLICATE KEY UPDATE
      ann_date=VALUES(ann_date), roe=VALUES(roe), roa=VALUES(roa),
      revenue=VALUES(revenue), n_income=VALUES(n_income),
      revenue_yoy=VALUES(revenue_yoy), n_income_yoy=VALUES(n_income_yoy),
      gross_margin=VALUES(gross_margin), debt_to_asset=VALUES(debt_to_asset),
      source=VALUES(source), fetched_at=VALUES(fetched_at)
    """
    rows = []
    for _, r in df.iterrows():
        rows.append(
            (
                r["symbol"],
                r["end_date"],
                _none_if_nan(r.get("ann_date")),
                _none_if_nan(r.get("roe")),
                _none_if_nan(r.get("roa")),
                _none_if_nan(r.get("revenue")),
                _none_if_nan(r.get("n_income")),
                _none_if_nan(r.get("revenue_yoy")),
                _none_if_nan(r.get("n_income_yoy")),
                _none_if_nan(r.get("gross_margin")),
                _none_if_nan(r.get("debt_to_asset")),
                source,
                now,
            )
        )
    with conn.cursor() as cur:
        cur.executemany(sql, rows)
    # best-effort industry backfill
    with conn.cursor() as cur:
        for _, r in df.iterrows():
            ind = _none_if_nan(r.get("industry"))
            if ind:
                ind_s = str(ind)[:64]
                ind_l1 = ensure_l1(None, ind_s)
                cur.execute(
                    """
                    UPDATE instruments
                    SET industry=%s,
                        industry_l1=COALESCE(NULLIF(industry_l1,''), %s)
                    WHERE symbol=%s AND (industry IS NULL OR industry='')
                    """,
                    (ind_s, ind_l1, r["symbol"]),
                )
    return len(rows)


def upsert_daily_basic(conn: Connection, df: pd.DataFrame, source: str) -> int:
    if df is None or df.empty:
        return 0
    now = datetime.now()
    sql = """
    INSERT INTO daily_basic
      (symbol, trade_date, pe_ttm, pb, ps_ttm, dv_ttm, total_mv, circ_mv, volume_ratio, source, fetched_at)
    VALUES
      (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    ON DUPLICATE KEY UPDATE
      pe_ttm=COALESCE(VALUES(pe_ttm), pe_ttm),
      pb=COALESCE(VALUES(pb), pb),
      ps_ttm=COALESCE(VALUES(ps_ttm), ps_ttm),
      dv_ttm=COALESCE(VALUES(dv_ttm), dv_ttm),
      total_mv=COALESCE(VALUES(total_mv), total_mv),
      circ_mv=COALESCE(VALUES(circ_mv), circ_mv),
      volume_ratio=COALESCE(VALUES(volume_ratio), volume_ratio),
      source=VALUES(source), fetched_at=VALUES(fetched_at)
    """
    rows = []
    for _, r in df.iterrows():
        rows.append(
            (
                r["symbol"],
                r["trade_date"],
                _none_if_nan(r.get("pe_ttm")),
                _none_if_nan(r.get("pb")),
                _none_if_nan(r.get("ps_ttm")),
                _none_if_nan(r.get("dv_ttm")),
                _none_if_nan(r.get("total_mv")),
                _none_if_nan(r.get("circ_mv")),
                _none_if_nan(r.get("volume_ratio")),
                source,
                now,
            )
        )
    with conn.cursor() as cur:
        cur.executemany(sql, rows)
    return len(rows)


def upsert_spot_snapshot(conn: Connection, df: pd.DataFrame) -> int:
    if df is None or df.empty:
        return 0
    sql = """
    INSERT INTO spot_snapshot
      (symbol, asset_class, snap_time, price, pct_chg, amount, volume, extra_json)
    VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
    ON DUPLICATE KEY UPDATE
      price=VALUES(price), pct_chg=VALUES(pct_chg), amount=VALUES(amount),
      volume=VALUES(volume), extra_json=VALUES(extra_json)
    """
    import json

    rows = []
    for _, r in df.iterrows():
        extra = None
        if r.get("name"):
            extra = json.dumps({"name": str(r.get("name"))}, ensure_ascii=False)
        rows.append(
            (
                r["symbol"],
                r.get("asset_class") or "stock",
                r["snap_time"],
                _none_if_nan(r.get("price")),
                _none_if_nan(r.get("pct_chg")),
                _none_if_nan(r.get("amount")),
                _none_if_nan(r.get("volume")),
                extra,
            )
        )
    with conn.cursor() as cur:
        # chunk to avoid huge packets
        for i in range(0, len(rows), 800):
            cur.executemany(sql, rows[i : i + 800])
    return len(rows)


def touch_watermark(conn: Connection, dataset: str, symbol: str, last_date: date | None, source: str) -> None:
    sql = """
    INSERT INTO sync_watermark (dataset, symbol, last_success_date, source)
    VALUES (%s, %s, %s, %s)
    ON DUPLICATE KEY UPDATE
      last_success_date=VALUES(last_success_date),
      source=VALUES(source)
    """
    with conn.cursor() as cur:
        cur.execute(sql, (dataset, symbol, last_date, source))


def get_watermark(conn: Connection, dataset: str, symbol: str = "*") -> date | None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT last_success_date FROM sync_watermark WHERE dataset=%s AND symbol=%s",
            (dataset, symbol),
        )
        row = cur.fetchone()
        if not row:
            return None
        return row["last_success_date"]


def list_instrument_symbols(conn: Connection, limit: int | None = None) -> list[str]:
    sql = "SELECT symbol FROM instruments WHERE status='L' ORDER BY symbol"
    if limit:
        sql += f" LIMIT {int(limit)}"
    with conn.cursor() as cur:
        cur.execute(sql)
        return [r["symbol"] for r in cur.fetchall()]


def iter_hist_gap_candidates(conn: Connection, scan_limit: int = 2000) -> list[str]:
    """Ordered gap candidates (oldest list_date first). Caller may claim a slice."""
    scan = max(int(scan_limit), 80)
    out: list[str] = []
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT i.symbol
            FROM instruments i
            WHERE i.status='L' AND i.list_date IS NOT NULL
              AND i.symbol REGEXP '^(00|30|60)'
              AND NOT EXISTS (SELECT 1 FROM daily_bars b WHERE b.symbol=i.symbol)
            ORDER BY i.list_date ASC, i.symbol ASC
            LIMIT %s
            """,
            (scan,),
        )
        out = [r["symbol"] for r in cur.fetchall()]
        if len(out) >= scan:
            return out
        have = set(out)
        cur.execute(
            """
            SELECT symbol, list_date
            FROM instruments
            WHERE status='L' AND list_date IS NOT NULL
              AND symbol REGEXP '^(00|30|60)'
            ORDER BY list_date ASC, symbol ASC
            """
        )
        for row in cur.fetchall():
            if len(out) >= scan:
                break
            sym = row["symbol"]
            if sym in have:
                continue
            ld = row["list_date"]
            if hasattr(ld, "date"):
                ld = ld.date()
            cur.execute("SELECT MIN(trade_date) AS fd FROM daily_bars WHERE symbol=%s", (sym,))
            r = cur.fetchone()
            fd = r["fd"] if r else None
            if fd is None:
                out.append(sym)
                have.add(sym)
                continue
            if hasattr(fd, "date"):
                fd = fd.date()
            if ld and (fd - ld).days > 5:
                out.append(sym)
                have.add(sym)
    return out


def list_hist_gap_symbols(
    conn: Connection,
    limit: int | None = 80,
    offset: int = 0,
    job_id: str | None = None,
) -> list[str]:
    """Symbols whose first daily bar is missing or >5d after list_date (main board).

    When ``job_id`` is set, claim via Redis so parallel workers get disjoint sets.
    ``offset`` is a soft skip used when claims are unavailable.
    """
    lim = int(limit or 80)
    off = max(0, int(offset or 0))
    # Over-scan so Redis claims can skip already-leased names.
    scan = max(off + lim * 4, lim * 3, 200)
    candidates = iter_hist_gap_candidates(conn, scan_limit=scan)
    if off:
        candidates = candidates[off:]
    if job_id:
        from app.db.gap_claim import claim_symbols

        return claim_symbols(candidates, job_id, lim)
    return candidates[:lim]


def upsert_trading_calendar(conn: Connection, df: pd.DataFrame) -> int:
    if df is None or df.empty:
        return 0
    sql = """
    INSERT INTO trading_calendar (cal_date, exchange, is_open, pretrade_date)
    VALUES (%s, %s, %s, %s)
    ON DUPLICATE KEY UPDATE
      is_open=VALUES(is_open),
      pretrade_date=VALUES(pretrade_date)
    """
    rows = []
    for _, r in df.iterrows():
        rows.append(
            (
                r["cal_date"],
                r["exchange"],
                int(r.get("is_open") or 0),
                _none_if_nan(r.get("pretrade_date")),
            )
        )
    with conn.cursor() as cur:
        cur.executemany(sql, rows)
    return len(rows)


def upsert_fund_basic(conn: Connection, df: pd.DataFrame) -> int:
    if df is None or df.empty:
        return 0
    sql = """
    INSERT INTO fund_basic
      (symbol, code, name, fund_type, market, management, custodian, benchmark,
       m_fee, c_fee, found_date, list_date, status)
    VALUES
      (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    ON DUPLICATE KEY UPDATE
      name=VALUES(name), fund_type=VALUES(fund_type), market=VALUES(market),
      management=VALUES(management), custodian=VALUES(custodian),
      benchmark=VALUES(benchmark), m_fee=VALUES(m_fee), c_fee=VALUES(c_fee),
      found_date=VALUES(found_date), list_date=VALUES(list_date), status=VALUES(status)
    """
    rows = []
    for _, r in df.iterrows():
        rows.append(
            (
                r["symbol"],
                r["code"],
                r["name"],
                r.get("fund_type", "ETF"),
                r.get("market", "E"),
                _none_if_nan(r.get("management")),
                _none_if_nan(r.get("custodian")),
                _none_if_nan(r.get("benchmark")),
                _none_if_nan(r.get("m_fee")),
                _none_if_nan(r.get("c_fee")),
                _none_if_nan(r.get("found_date")),
                _none_if_nan(r.get("list_date")),
                r.get("status", "L"),
            )
        )
    with conn.cursor() as cur:
        cur.executemany(sql, rows)
    return len(rows)


def upsert_etf_bars(conn: Connection, df: pd.DataFrame, source: str) -> int:
    if df is None or df.empty:
        return 0
    now = datetime.now()
    sql = """
    INSERT INTO etf_bars
      (symbol, trade_date, open, high, low, close, pct_chg, vol, amount, discount, share, source, fetched_at)
    VALUES
      (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    ON DUPLICATE KEY UPDATE
      open=VALUES(open), high=VALUES(high), low=VALUES(low), close=VALUES(close),
      pct_chg=VALUES(pct_chg), vol=VALUES(vol), amount=VALUES(amount),
      discount=VALUES(discount), share=VALUES(share),
      source=VALUES(source), fetched_at=VALUES(fetched_at)
    """
    rows = []
    for _, r in df.iterrows():
        rows.append(
            (
                r["symbol"],
                r["trade_date"],
                _none_if_nan(r.get("open")),
                _none_if_nan(r.get("high")),
                _none_if_nan(r.get("low")),
                _none_if_nan(r.get("close")),
                _none_if_nan(r.get("pct_chg")),
                _none_if_nan(r.get("vol")),
                _none_if_nan(r.get("amount")),
                _none_if_nan(r.get("discount")),
                _none_if_nan(r.get("share")),
                source,
                now,
            )
        )
    with conn.cursor() as cur:
        cur.executemany(sql, rows)
    return len(rows)


def upsert_fund_nav(conn: Connection, df: pd.DataFrame, source: str) -> int:
    if df is None or df.empty:
        return 0
    now = datetime.now()
    sql = """
    INSERT INTO fund_nav
      (symbol, nav_date, unit_nav, accum_nav, adj_nav, daily_return, source, fetched_at)
    VALUES
      (%s,%s,%s,%s,%s,%s,%s,%s)
    ON DUPLICATE KEY UPDATE
      unit_nav=VALUES(unit_nav), accum_nav=VALUES(accum_nav), adj_nav=VALUES(adj_nav),
      daily_return=VALUES(daily_return), source=VALUES(source), fetched_at=VALUES(fetched_at)
    """
    rows = []
    for _, r in df.iterrows():
        rows.append(
            (
                r["symbol"],
                r["nav_date"],
                _none_if_nan(r.get("unit_nav")),
                _none_if_nan(r.get("accum_nav")),
                _none_if_nan(r.get("adj_nav")),
                _none_if_nan(r.get("daily_return")),
                source,
                now,
            )
        )
    with conn.cursor() as cur:
        cur.executemany(sql, rows)
    return len(rows)


def list_etf_symbols(conn: Connection, limit: int | None = None) -> list[str]:
    sql = "SELECT symbol FROM fund_basic WHERE fund_type='ETF' AND status='L' ORDER BY symbol"
    if limit:
        sql += f" LIMIT {int(limit)}"
    with conn.cursor() as cur:
        cur.execute(sql)
        return [r["symbol"] for r in cur.fetchall()]


def list_open_fund_symbols(conn: Connection, limit: int | None = None) -> list[str]:
    sql = """
    SELECT symbol FROM fund_basic
    WHERE market='O' AND status='L'
      AND (fund_type LIKE %s OR fund_type LIKE %s OR fund_type LIKE %s OR fund_type LIKE %s)
    ORDER BY symbol
    """
    if limit:
        sql += f" LIMIT {int(limit)}"
    with conn.cursor() as cur:
        cur.execute(sql, ("%股票%", "%混合型-偏股%", "%混合型-灵活%", "%指数型-股票%"))
        return [r["symbol"] for r in cur.fetchall()]


def doctor_data_dir() -> Path:
    root = Path(os.getenv("ALPHA_DATA_DIR", "data"))
    d = root / "doctor"
    d.mkdir(parents=True, exist_ok=True)
    return d


def persist_doctor_json(report: dict[str, Any], filename: str = "latest.json") -> str:
    path = doctor_data_dir() / filename
    path.write_text(json.dumps(report, ensure_ascii=False, default=str), encoding="utf-8")
    return str(path.resolve())


def _load_open_calendar_dates(conn: Connection, exchange: str = "SSE") -> list[date]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT cal_date AS d FROM trading_calendar
            WHERE exchange=%s AND is_open=1
            ORDER BY cal_date
            """,
            (exchange,),
        )
        return [r["d"] for r in cur.fetchall()]


def _expected_open_days(open_dates: list[date], start: date, end: date) -> int:
    if not open_dates or start > end:
        return 0
    lo = bisect.bisect_left(open_dates, start)
    hi = bisect.bisect_right(open_dates, end)
    return max(0, hi - lo)


def _small_missing(expected: int, missing: int) -> bool:
    """Suspension carve-out: ≤2% missing bars or ≤2 absolute days."""
    if expected <= 0:
        return missing <= 0
    return missing <= max(2, int(round(0.02 * expected)))


def _stock_calendar_coverage_ok(
    *,
    expected: int,
    actual: int,
    gap_days: int | None,
) -> bool:
    """
    Calendar depth coverage (RECOMMENDATION_RENOVATION §8):
    expected = open days on trading_calendar from list_date through data end;
    actual = COUNT(daily_bars) in same window.
    coverage_ok when first_bar is within 5 calendar days of list_date AND
    (actual/expected >= 0.98 OR missing open days is 'small' per suspension carve-out).
    """
    if expected <= 0:
        return actual > 0
    if gap_days is None:
        return False
    if gap_days > 5:
        return False
    missing = expected - actual
    ratio = actual / expected
    return ratio >= 0.98 or _small_missing(expected, missing)


def is_trade_day(conn: Connection, d: date, exchange: str = "SSE") -> bool | None:
    """Return True/False if calendar known; None if calendar empty/missing."""
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS c FROM trading_calendar")
        if cur.fetchone()["c"] == 0:
            return None
        cur.execute(
            "SELECT is_open FROM trading_calendar WHERE cal_date=%s AND exchange=%s",
            (d, exchange),
        )
        row = cur.fetchone()
        if not row:
            return False
        return bool(row["is_open"])


def hist_align_report_fast(conn: Connection, sample_limit: int = 20) -> dict[str, Any]:
    """Fast list-date alignment metrics (no per-symbol bar COUNT / calendar depth).

    Used after hist batches so jobs don't stall 1–2 minutes on full-table coverage.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT
              COUNT(*) AS listed_with_date,
              SUM(CASE WHEN first_bar IS NULL THEN 1 ELSE 0 END) AS no_bars_dated,
              SUM(CASE WHEN first_bar IS NOT NULL AND DATEDIFF(first_bar, list_date) <= 5 THEN 1 ELSE 0 END) AS aligned,
              SUM(CASE WHEN first_bar IS NOT NULL AND DATEDIFF(first_bar, list_date) > 5 THEN 1 ELSE 0 END) AS gap_n
            FROM (
              SELECT i.list_date, MIN(b.trade_date) AS first_bar
              FROM instruments i
              LEFT JOIN daily_bars b ON b.symbol = i.symbol
              WHERE i.status='L' AND i.list_date IS NOT NULL
                AND i.symbol REGEXP '^(00|30|60)'
              GROUP BY i.symbol, i.list_date
            ) t
            """
        )
        agg = cur.fetchone() or {}
        cur.execute(
            """
            SELECT COUNT(*) AS listed,
                   SUM(CASE WHEN b.symbol IS NULL THEN 1 ELSE 0 END) AS no_bars
            FROM instruments i
            LEFT JOIN (SELECT DISTINCT symbol FROM daily_bars) b ON b.symbol=i.symbol
            WHERE i.status='L' AND i.symbol REGEXP '^(00|30|60)'
            """
        )
        cov = cur.fetchone() or {}
        cur.execute(
            """
            SELECT i.symbol, i.name, i.list_date AS list_or_found,
                   MIN(b.trade_date) AS first_bar,
                   DATEDIFF(MIN(b.trade_date), i.list_date) AS gap_days
            FROM instruments i
            INNER JOIN daily_bars b ON b.symbol = i.symbol
            WHERE i.status='L' AND i.list_date IS NOT NULL
              AND i.symbol REGEXP '^(00|30|60)'
            GROUP BY i.symbol, i.name, i.list_date
            HAVING gap_days > 5
            ORDER BY gap_days DESC
            LIMIT %s
            """,
            (int(sample_limit),),
        )
        samples = cur.fetchall()

    listed_with_date = int(agg.get("listed_with_date") or 0)
    no_bars_dated = int(agg.get("no_bars_dated") or 0)
    aligned = int(agg.get("aligned") or 0)
    gap_n = int(agg.get("gap_n") or 0)
    denom = max(listed_with_date - no_bars_dated, 1)
    listed = int(cov.get("listed") or 0)
    no_bars = int(cov.get("no_bars") or 0)
    return {
        "stock_gap_count": gap_n,
        "stock_listed": listed,
        "stock_listed_with_date": listed_with_date,
        "stock_no_bars": no_bars,
        "stock_no_bars_with_date": no_bars_dated,
        "stock_coverage_pct": round(100.0 * (listed - no_bars) / listed, 2) if listed else 0.0,
        "stock_list_align_pct": round(100.0 * aligned / denom, 2),
        "calendar_coverage_end_date": None,
        "calendar_open_days_loaded": 0,
        "stock_gap_sample": [
            {
                "symbol": r["symbol"],
                "name": r.get("name"),
                "list_or_found": str(r.get("list_or_found") or ""),
                "first_bar": str(r.get("first_bar") or ""),
                "gap_days": int(r["gap_days"]) if r.get("gap_days") is not None else None,
            }
            for r in samples
        ],
        "etf_gap_count": 0,
        "etf_gap_sample": [],
        "fast": True,
    }


def hist_gap_report(conn: Connection, sample_limit: int = 30) -> dict[str, Any]:
    """Calendar-based hist coverage plus list-date alignment (>5 calendar days)."""
    today = date.today()
    open_dates = _load_open_calendar_dates(conn)
    with conn.cursor() as cur:
        cur.execute("SELECT MAX(trade_date) AS mx FROM daily_bars")
        bars_max = cur.fetchone()["mx"]
        end_date = max(bars_max or today, today) if bars_max else today

        cur.execute(
            """
            SELECT i.symbol, i.name, i.list_date,
                   MIN(b.trade_date) AS first_bar,
                   COUNT(b.trade_date) AS actual
            FROM instruments i
            LEFT JOIN daily_bars b
              ON b.symbol = i.symbol AND b.trade_date >= i.list_date AND b.trade_date <= %s
            WHERE i.status='L' AND i.list_date IS NOT NULL
            GROUP BY i.symbol, i.name, i.list_date
            """,
            (end_date,),
        )
        stock_rows = cur.fetchall()
        cur.execute(
            """
            SELECT COUNT(*) AS listed,
                   SUM(CASE WHEN b.symbol IS NULL THEN 1 ELSE 0 END) AS no_bars
            FROM instruments i
            LEFT JOIN (SELECT DISTINCT symbol FROM daily_bars) b ON b.symbol=i.symbol
            WHERE i.status='L'
            """
        )
        cov = cur.fetchone()
        cur.execute(
            """
            SELECT symbol, name, start_d, first_bar, gap_days FROM (
              SELECT f.symbol, f.name,
                     COALESCE(f.list_date, f.found_date) AS start_d,
                     MIN(e.trade_date) AS first_bar,
                     DATEDIFF(MIN(e.trade_date), COALESCE(f.list_date, f.found_date)) AS gap_days
              FROM fund_basic f
              INNER JOIN etf_bars e ON e.symbol=f.symbol
              WHERE f.fund_type='ETF' AND f.status='L'
                AND COALESCE(f.list_date, f.found_date) IS NOT NULL
              GROUP BY f.symbol, f.name, COALESCE(f.list_date, f.found_date)
            ) g
            WHERE gap_days > 5
            ORDER BY gap_days DESC
            LIMIT %s
            """,
            (int(sample_limit),),
        )
        etf_gaps = cur.fetchall()
        cur.execute(
            """
            SELECT COUNT(*) AS c FROM (
              SELECT f.symbol,
                     DATEDIFF(MIN(e.trade_date), COALESCE(f.list_date, f.found_date)) AS gap_days
              FROM fund_basic f
              INNER JOIN etf_bars e ON e.symbol=f.symbol
              WHERE f.fund_type='ETF' AND f.status='L'
                AND COALESCE(f.list_date, f.found_date) IS NOT NULL
              GROUP BY f.symbol, COALESCE(f.list_date, f.found_date)
            ) t
            WHERE gap_days > 5
            """
        )
        etf_gap_n = cur.fetchone()["c"]

    def _row(r: dict[str, Any]) -> dict[str, Any]:
        return {
            "symbol": r["symbol"],
            "name": r.get("name"),
            "list_or_found": str(r.get("list_date") or r.get("start_d") or ""),
            "first_bar": str(r.get("first_bar") or ""),
            "gap_days": int(r["gap_days"]) if r.get("gap_days") is not None else None,
        }

    stock_gap_n = 0
    coverage_ok_n = 0
    list_align_n = 0
    no_bars_dated = 0
    gap_samples: list[dict[str, Any]] = []
    denom = len(stock_rows)
    use_calendar = bool(open_dates)

    for r in stock_rows:
        list_d = r["list_date"]
        first_bar = r.get("first_bar")
        actual = int(r["actual"] or 0)
        if first_bar is None:
            no_bars_dated += 1
            gap_days = None
        else:
            gap_days = (first_bar - list_d).days
            if gap_days <= 5:
                list_align_n += 1
            if gap_days > 5:
                stock_gap_n += 1

        expected = _expected_open_days(open_dates, list_d, end_date) if use_calendar else 0
        if use_calendar:
            ok = _stock_calendar_coverage_ok(expected=expected, actual=actual, gap_days=gap_days)
            if ok:
                coverage_ok_n += 1
            else:
                missing = expected - actual
                gap_samples.append(
                    {
                        "symbol": r["symbol"],
                        "name": r.get("name"),
                        "list_or_found": str(list_d),
                        "first_bar": str(first_bar or ""),
                        "gap_days": gap_days,
                        "expected_open_days": expected,
                        "actual_bars": actual,
                        "missing_days": missing,
                        "depth_pct": round(100.0 * actual / expected, 2) if expected else 0.0,
                    }
                )

    gap_samples.sort(key=lambda x: (x.get("missing_days") or 0, x.get("gap_days") or 0), reverse=True)
    stock_gap_sample = gap_samples[: int(sample_limit)]

    listed = int(cov["listed"] or 0)
    no_bars = int(cov["no_bars"] or 0)
    if use_calendar and denom:
        stock_coverage_pct = round(100.0 * coverage_ok_n / denom, 2)
        stock_list_align_pct = round(100.0 * list_align_n / max(denom - no_bars_dated, 1), 2)
    else:
        stock_coverage_pct = round(100.0 * (listed - no_bars) / listed, 2) if listed else 0.0
        stock_list_align_pct = round(100.0 * (denom - stock_gap_n - no_bars_dated) / max(denom - no_bars_dated, 1), 2)

    return {
        "stock_gap_count": int(stock_gap_n),
        "stock_listed": listed,
        "stock_listed_with_date": denom,
        "stock_no_bars": no_bars,
        "stock_no_bars_with_date": no_bars_dated,
        "stock_coverage_pct": stock_coverage_pct,
        "stock_list_align_pct": stock_list_align_pct,
        "calendar_coverage_end_date": str(end_date),
        "calendar_open_days_loaded": len(open_dates),
        "stock_gap_sample": stock_gap_sample,
        "etf_gap_count": int(etf_gap_n or 0),
        "etf_gap_sample": [_row(r) for r in etf_gaps],
    }


def doctor_report(conn: Connection) -> dict[str, Any]:
    today = date.today()
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS c FROM instruments")
        instruments = cur.fetchone()["c"]
        cur.execute("SELECT COUNT(*) AS c, MAX(trade_date) AS mx FROM daily_bars")
        bars = cur.fetchone()
        cur.execute("SELECT COUNT(*) AS c, MAX(trade_date) AS mx FROM daily_basic")
        basic = cur.fetchone()
        cur.execute("SELECT COUNT(*) AS c FROM fund_basic WHERE fund_type='ETF'")
        etf_n = cur.fetchone()["c"]
        cur.execute("SELECT COUNT(*) AS c, MAX(trade_date) AS mx FROM etf_bars")
        etf_bars = cur.fetchone()
        cur.execute("SELECT COUNT(*) AS c FROM fund_basic WHERE market='O'")
        open_fund_n = cur.fetchone()["c"]
        cur.execute("SELECT COUNT(*) AS c, MAX(nav_date) AS mx FROM fund_nav")
        fund_nav = cur.fetchone()
        cur.execute("SELECT COUNT(*) AS c, MAX(cal_date) AS mx FROM trading_calendar WHERE is_open=1")
        cal = cur.fetchone()
        cur.execute(
            """
            SELECT status, COUNT(*) AS c FROM sync_job
            WHERE created_at >= (NOW() - INTERVAL 1 DAY)
            GROUP BY status
            """
        )
        jobs = {r["status"]: r["c"] for r in cur.fetchall()}
        cur.execute(
            "SELECT COUNT(DISTINCT symbol) AS c FROM daily_bars WHERE trade_date=(SELECT MAX(trade_date) FROM daily_bars)"
        )
        bars_cov = cur.fetchone()["c"]
        cur.execute("SELECT COUNT(*) AS c FROM recommendation_snapshot WHERE as_of_date=(SELECT MAX(as_of_date) FROM recommendation_snapshot)")
        rec_n = cur.fetchone()["c"]
        cur.execute(
            """
            SELECT COUNT(*) AS c FROM information_schema.tables
            WHERE table_schema=DATABASE() AND table_name='factor_value'
            """
        )
        has_factor = cur.fetchone()["c"] > 0
        factor_n = 0
        factor_max = None
        if has_factor:
            cur.execute("SELECT COUNT(*) AS c, MAX(as_of_date) AS mx FROM factor_value")
            fr = cur.fetchone()
            factor_n = fr["c"]
            factor_max = fr["mx"]

    gaps = hist_gap_report(conn, sample_limit=15)
    trade = is_trade_day(conn, today)
    warnings: list[str] = []
    if instruments == 0:
        warnings.append("instruments empty")
    if bars["c"] == 0:
        warnings.append("daily_bars empty")
    elif instruments and bars_cov < max(int(instruments * 0.01), 1):
        warnings.append(f"daily_bars coverage low: {bars_cov}/{instruments} on max date")
    if gaps["stock_gap_count"] > 0:
        warnings.append(f"hist gap>5d: {gaps['stock_gap_count']} stocks (cov {gaps['stock_coverage_pct']}%)")
    if gaps["stock_no_bars"] > 0:
        with conn.cursor() as cur2:
            cur2.execute(
                """
                SELECT
                  SUM(CASE WHEN i.exchange='BSE' OR i.code LIKE '92%' THEN 1 ELSE 0 END) AS bse_n,
                  SUM(CASE WHEN NOT (i.exchange='BSE' OR i.code LIKE '92%') THEN 1 ELSE 0 END) AS main_n
                FROM instruments i
                LEFT JOIN (SELECT DISTINCT symbol AS s FROM daily_bars) b ON i.symbol=b.s
                WHERE i.status='L' AND b.s IS NULL
                """
            )
            nb = cur2.fetchone() or {}
        bse_n = int(nb.get("bse_n") or 0)
        main_n = int(nb.get("main_n") or 0)
        if main_n > 0:
            warnings.append(f"listed stocks with no bars: {main_n} (excl. BSE {bse_n})")
        elif bse_n > 0:
            warnings.append(f"BSE stocks with no bars (source limited): {bse_n}")
    if gaps["etf_gap_count"] > 0:
        warnings.append(f"etf hist gap>5d: {gaps['etf_gap_count']}")
    if cal["c"] == 0:
        warnings.append("trading_calendar empty")
    if etf_n == 0:
        warnings.append("etf fund_basic empty")
    if etf_bars["c"] == 0:
        warnings.append("etf_bars empty")
    if open_fund_n == 0:
        warnings.append("open fund_basic empty")
    if fund_nav["c"] == 0:
        warnings.append("fund_nav empty")

    level = "green"
    # BSE-only missing bars is informational (data source limited); don't force yellow alone.
    material = [w for w in warnings if not w.startswith("BSE stocks with no bars")]
    if material:
        level = "yellow" if instruments and bars["c"] else "red"
    if gaps.get("stock_listed_with_date", 0) > 100 and gaps["stock_coverage_pct"] < 98 and instruments:
        level = "yellow" if level == "green" else level

    return {
        "level": level,
        "as_of": str(today),
        "is_trade_day_today": trade,
        "instruments": instruments,
        "daily_bars_count": bars["c"],
        "daily_bars_max_date": str(bars["mx"]) if bars["mx"] else None,
        "daily_bars_symbols_on_max_date": bars_cov,
        "daily_basic_count": basic["c"],
        "daily_basic_max_date": str(basic["mx"]) if basic["mx"] else None,
        "etf_count": etf_n,
        "etf_bars_count": etf_bars["c"],
        "etf_bars_max_date": str(etf_bars["mx"]) if etf_bars["mx"] else None,
        "open_fund_count": open_fund_n,
        "fund_nav_count": fund_nav["c"],
        "fund_nav_max_date": str(fund_nav["mx"]) if fund_nav["mx"] else None,
        "recommendation_count_on_max_date": rec_n,
        "factor_value_count": factor_n,
        "factor_value_max_date": str(factor_max) if factor_max else None,
        "hist_gaps": gaps,
        "calendar_open_days": cal["c"],
        "calendar_max_date": str(cal["mx"]) if cal["mx"] else None,
        "jobs_last_24h": jobs,
        "warnings": warnings,
    }
