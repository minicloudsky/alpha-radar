from __future__ import annotations

import json
import logging
import uuid
from datetime import date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd
from pymysql.connections import Connection

from app.factors.lab import load_icir_dim_weights
from app.recommend.engine import (
    MODEL_VERSION,
    TOP_N,
    _as_date,
    _latest_trade_date,
    _load_stock_universe,
    _progress,
    _rank_frame,
    _score_stock,
)
from app.screener.filters import filter_stocks

log = logging.getLogger(__name__)


def _cap_industry(ranked: pd.DataFrame, top_n: int, max_per_industry: int = 3) -> pd.DataFrame:
    """Greedy TopN with per industry_l1 cap to avoid single-sector concentration."""
    if ranked.empty or top_n <= 0:
        return ranked.head(0)
    if max_per_industry <= 0:
        return ranked.head(top_n)
    col = "industry_l1" if "industry_l1" in ranked.columns else ("industry" if "industry" in ranked.columns else None)
    if col is None:
        return ranked.head(top_n)
    counts: dict[str, int] = {}
    rows: list[pd.Series] = []
    for _, row in ranked.iterrows():
        ind = str(row.get(col) or "未分类") or "未分类"
        if counts.get(ind, 0) >= max_per_industry:
            continue
        rows.append(row)
        counts[ind] = counts.get(ind, 0) + 1
        if len(rows) >= top_n:
            break
    return pd.DataFrame(rows) if rows else ranked.head(0)


def _month_ends(conn: Connection, start: date, end: date) -> list[date]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT cal_date FROM trading_calendar
            WHERE is_open=1 AND cal_date BETWEEN %s AND %s
            ORDER BY cal_date
            """,
            (start, end),
        )
        days = [_as_date(r["cal_date"]) for r in cur.fetchall()]
    if not days:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT DISTINCT trade_date AS cal_date FROM daily_bars
                WHERE trade_date BETWEEN %s AND %s ORDER BY trade_date
                """,
                (start, end),
            )
            days = [_as_date(r["cal_date"]) for r in cur.fetchall()]
    if not days:
        return []
    # last trading day of each calendar month
    out: list[date] = []
    cur_m = None
    bucket: list[date] = []
    for d in days:
        key = (d.year, d.month)
        if cur_m is None:
            cur_m = key
        if key != cur_m:
            out.append(bucket[-1])
            bucket = [d]
            cur_m = key
        else:
            bucket.append(d)
    if bucket:
        out.append(bucket[-1])
    return out


def _next_session(conn: Connection, after: date) -> date | None:
    """First open trading day strictly after ``after``."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT cal_date FROM trading_calendar
            WHERE is_open=1 AND cal_date > %s
            ORDER BY cal_date ASC
            LIMIT 1
            """,
            (after,),
        )
        row = cur.fetchone()
    if row:
        return _as_date(row["cal_date"])
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT MIN(trade_date) AS d FROM daily_bars WHERE trade_date > %s
            """,
            (after,),
        )
        row = cur.fetchone()
    return _as_date(row["d"]) if row and row.get("d") else None


def _fwd_ret_map(conn: Connection, d0: date, d1: date, *, price: str = "open") -> dict[str, float]:
    """Period return from session d0 → d1 using open (default) or close."""
    col = "open" if price == "open" else "close"
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT a.symbol, a.{col} AS p0, b.{col} AS p1
            FROM daily_bars a
            INNER JOIN daily_bars b ON a.symbol=b.symbol AND b.trade_date=%s
            WHERE a.trade_date=%s
            """,
            (d1, d0),
        )
        rows = cur.fetchall()
    out: dict[str, float] = {}
    for r in rows:
        p0, p1 = float(r["p0"]), float(r["p1"])
        if p0:
            out[r["symbol"]] = p1 / p0 - 1.0
    return out


_BENCH_CANDIDATES = ("000300.SH", "000985.SH")


def _pick_benchmark_symbol(conn: Connection) -> str | None:
    with conn.cursor() as cur:
        ph = ",".join(["%s"] * len(_BENCH_CANDIDATES))
        cur.execute(
            f"""
            SELECT symbol FROM daily_bars
            WHERE symbol IN ({ph})
            GROUP BY symbol
            HAVING COUNT(*) >= 60
            ORDER BY FIELD(symbol, {ph})
            LIMIT 1
            """,
            (*_BENCH_CANDIDATES, *_BENCH_CANDIDATES),
        )
        row = cur.fetchone()
    return row["symbol"] if row else None


def _index_fwd_ret(
    conn: Connection, symbol: str, d0: date, d1: date, *, price: str = "open"
) -> float | None:
    m = _fwd_ret_map(conn, d0, d1, price=price)
    return m.get(symbol)


def _ew_market_ret(fwd: dict[str, float], symbols: set[str]) -> float | None:
    rets = [fwd[s] for s in symbols if s in fwd]
    if not rets:
        return None
    return float(np.mean(rets))


def _yearly_returns(nav: pd.Series) -> dict[str, float]:
    if nav.empty:
        return {}
    s = nav.sort_index()
    out: dict[str, float] = {}
    for year in sorted(set(s.index.year)):
        chunk = s[s.index.year == year]
        if chunk.empty:
            continue
        if len(chunk) < 2:
            out[str(year)] = 0.0
            continue
        out[str(year)] = round(float(chunk.iloc[-1] / chunk.iloc[0] - 1.0), 4)
    return out


def _regime_returns(port: pd.Series, bench: pd.Series) -> dict[str, Any]:
    py = _yearly_returns(port)
    by = _yearly_returns(bench)
    bull: list[float] = []
    bear: list[float] = []
    for y, pr in py.items():
        br = by.get(y, 0.0)
        (bull if br > 0 else bear).append(pr)

    def _agg(rets: list[float]) -> dict[str, Any]:
        if not rets:
            return {"years": 0, "avg_return": 0.0}
        return {"years": len(rets), "avg_return": round(float(np.mean(rets)), 4)}

    return {"bull": _agg(bull), "bear": _agg(bear)}


def _excess_sharpe(port: pd.Series, bench: pd.Series) -> float:
    if port.empty or bench.empty:
        return 0.0
    pr = port.sort_index().pct_change().dropna()
    br = bench.sort_index().pct_change().dropna()
    common = pr.index.intersection(br.index)
    if len(common) < 2:
        return 0.0
    ex = pr.loc[common] - br.loc[common]
    vol = float(ex.std() * np.sqrt(12))
    if vol < 1e-9:
        return 0.0
    return round(float((ex.mean() * 12) / vol), 4)


def _metrics(nav: pd.Series) -> dict[str, Any]:
    if nav.empty or len(nav) < 2:
        return {"total_return": 0.0, "max_drawdown": 0.0, "ann_return": 0.0, "sharpe": 0.0}
    rets = nav.pct_change().dropna()
    total = float(nav.iloc[-1] / nav.iloc[0] - 1.0)
    peak = nav.cummax()
    dd = float(((nav / peak) - 1.0).min())
    days = max((nav.index[-1] - nav.index[0]).days, 1)
    ann = (1.0 + total) ** (365.0 / days) - 1.0 if total > -1 else -1.0
    vol = float(rets.std() * np.sqrt(252)) if len(rets) else 0.0
    sharpe = float((rets.mean() * 252) / vol) if vol > 1e-9 else 0.0
    return {
        "total_return": round(total, 4),
        "ann_return": round(float(ann), 4),
        "max_drawdown": round(dd, 4),
        "sharpe": round(sharpe, 4),
        "n_days": int(len(nav)),
        "n_rebals": None,
    }


def run_paper_backtest(
    conn: Connection,
    job_id: str,
    payload: dict[str, Any] | None = None,
) -> str:
    """
    Research paper backtest (not a return promise):
    - TopN equal-weight stocks from rules-v4
    - Signal on month-end; fill next open → next rebal open (open-to-open)
    - Cost haircut applied per rebalance (default 20bps round-trip)
    """
    payload = payload or {}
    end = _as_date(payload.get("end_date")) or (_latest_trade_date(conn) or date.today())
    start = _as_date(payload.get("start_date")) or (end - timedelta(days=3 * 365))
    limit = int(payload.get("limit") or 500)
    top_n = int(payload.get("top_n") or TOP_N)
    cost_bps = float(payload.get("cost_bps") or 20.0) / 10000.0
    max_per_ind = int(payload.get("max_per_industry") if payload.get("max_per_industry") is not None else 3)
    model = payload.get("model_version") or MODEL_VERSION
    run_id = str(uuid.uuid4())

    _progress(conn, job_id, 8, f"paper_backtest {start}→{end} top={top_n} next-open ind_cap={max_per_ind}")
    months = _month_ends(conn, start, end)
    if len(months) < 3:
        return f"fail: need >=3 month-ends, got {len(months)}"

    params = {
        "start_date": str(start),
        "end_date": str(end),
        "limit": limit,
        "top_n": top_n,
        "cost_bps": cost_bps * 10000,
        "max_per_industry": max_per_ind,
        "model_version": model,
        "execution": "next_open",
        "note": "research only; monthly signal @ month-end, fill next open→next open; equal weight + industry cap; not investable advice",
    }
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO backtest_run (run_id, model_version, start_date, end_date, params_json, status, message)
            VALUES (%s,%s,%s,%s,%s,'running',%s)
            """,
            (run_id, model, start, end, json.dumps(params, ensure_ascii=False), "started"),
        )

    bench_sym = payload.get("benchmark_symbol") or _pick_benchmark_symbol(conn)
    bench_mode = "index" if bench_sym else "ew_universe"

    nav = 1.0
    bnav = 1.0
    nav_rows: list[tuple] = []
    turnover_sum = 0.0
    prev_hold: set[str] = set()
    rebal_n = 0

    for i in range(len(months) - 1):
        signal = months[i]
        signal_next = months[i + 1]
        exec0 = _next_session(conn, signal)
        exec1 = _next_session(conn, signal_next)
        _progress(
            conn,
            job_id,
            min(90, 10 + int(80 * i / max(len(months) - 1, 1))),
            f"rebal signal={signal} fill={exec0}→{exec1}",
        )
        if exec0 is None or exec1 is None or exec1 <= exec0:
            continue
        try:
            # Score with info available at month-end signal (no look-ahead into fill day).
            dim_w = load_icir_dim_weights(conn, signal)
            raw = _load_stock_universe(conn, signal, limit)
            kept = filter_stocks(raw)  # list[dict]
            ranked_full = _rank_frame(kept, _score_stock, dim_weights=dim_w)
            ranked = _cap_industry(ranked_full, top_n=top_n, max_per_industry=max_per_ind)
            holds = set(ranked["symbol"].tolist()) if not ranked.empty else set()
            universe_syms = {r["symbol"] for r in kept if r.get("symbol")} if kept else holds
        except Exception as e:
            log.exception("rebal failed %s", signal)
            holds = set()
            universe_syms = set()
            _progress(conn, job_id, min(90, 10 + i), f"rebal skip {signal}: {e}")

        fwd = _fwd_ret_map(conn, exec0, exec1, price="open")
        bench_ret: float | None = None
        if bench_sym:
            bench_ret = _index_fwd_ret(conn, bench_sym, exec0, exec1, price="open")
        if bench_ret is None and universe_syms:
            bench_ret = _ew_market_ret(fwd, universe_syms)

        if not holds:
            if bench_ret is not None:
                bnav *= 1.0 + bench_ret
            nav_rows.append((run_id, exec1, nav, float(bnav) if bench_ret is not None else None))
            continue
        rets = [fwd[s] for s in holds if s in fwd]
        if not rets:
            if bench_ret is not None:
                bnav *= 1.0 + bench_ret
            nav_rows.append((run_id, exec1, nav, float(bnav) if bench_ret is not None else None))
            continue
        port_ret = float(np.mean(rets))
        if bench_ret is not None:
            bnav *= 1.0 + bench_ret
        # turnover approx: fraction replaced
        if prev_hold:
            turned = 1.0 - (len(holds & prev_hold) / max(len(holds), 1))
        else:
            turned = 1.0
        turnover_sum += turned
        cost = cost_bps * turned
        nav *= 1.0 + port_ret - cost
        prev_hold = holds
        rebal_n += 1
        nav_rows.append((run_id, exec1, float(nav), float(bnav)))

    if nav_rows:
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO backtest_nav (run_id, trade_date, nav, benchmark_nav)
                VALUES (%s,%s,%s,%s)
                ON DUPLICATE KEY UPDATE nav=VALUES(nav), benchmark_nav=VALUES(benchmark_nav)
                """,
                nav_rows,
            )

    series = pd.Series(
        {pd.Timestamp(r[1]): r[2] for r in nav_rows},
        dtype=float,
    ).sort_index()
    bseries = pd.Series(
        {pd.Timestamp(r[1]): r[3] for r in nav_rows if r[3] is not None},
        dtype=float,
    ).sort_index()

    metrics = _metrics(series)
    metrics["n_rebals"] = rebal_n
    metrics["avg_turnover"] = round(turnover_sum / max(rebal_n, 1), 4)
    metrics["final_nav"] = round(float(nav), 4)
    metrics["benchmark_mode"] = bench_mode
    metrics["yearly_returns"] = _yearly_returns(series)
    if bench_sym:
        metrics["benchmark_symbol"] = bench_sym
    if not bseries.empty:
        bmet = _metrics(bseries)
        metrics["benchmark_total_return"] = bmet["total_return"]
        metrics["benchmark_sharpe"] = bmet["sharpe"]
        metrics["final_benchmark_nav"] = round(float(bnav), 4)
        metrics["excess_return"] = round(metrics["total_return"] - bmet["total_return"], 4)
        metrics["excess_sharpe"] = _excess_sharpe(series, bseries)
        metrics["benchmark_yearly_returns"] = _yearly_returns(bseries)
        metrics["regime_returns"] = _regime_returns(series, bseries)
    metrics["disclaimer"] = "纸面回测仅供研究，不构成收益承诺或投资建议"

    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE backtest_run
            SET status='success', metrics_json=%s, message=%s, updated_at=CURRENT_TIMESTAMP(6)
            WHERE run_id=%s
            """,
            (
                json.dumps(metrics, ensure_ascii=False),
                f"ok nav={nav:.3f} rebals={rebal_n} mdd={metrics['max_drawdown']}",
                run_id,
            ),
        )
    _progress(conn, job_id, 95, f"paper_backtest done {run_id}")
    return f"ok: paper_backtest run_id={run_id} nav={nav:.4f} rebals={rebal_n} sharpe={metrics['sharpe']}"
