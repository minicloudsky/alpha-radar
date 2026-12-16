from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd
from pymysql.connections import Connection

from app.factors.engine import compute_stock_factors
from app.factors.neutralize import neutralize

log = logging.getLogger(__name__)


def _as_date(v: Any) -> date | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return datetime.strptime(str(v)[:10], "%Y-%m-%d").date()


def _latest_trade_date(conn: Connection) -> date | None:
    with conn.cursor() as cur:
        cur.execute("SELECT MAX(trade_date) AS d FROM daily_bars")
        row = cur.fetchone()
        d = row["d"] if row else None
        if isinstance(d, datetime):
            return d.date()
        return d


def _progress(conn: Connection, job_id: str, pct: int, msg: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sync_job SET progress=%s, message=%s WHERE job_id=%s",
            (pct, msg[:480], job_id),
        )

# Composite dimension → underlying factor_codes (for ICIR blend)
DIM_FACTORS: dict[str, list[str]] = {
    "val": ["ep", "bp", "sp", "dv_ttm"],
    "qual": ["roe", "roa", "gross_margin", "debt_to_asset"],
    "growth": ["revenue_yoy", "n_income_yoy", "sue"],
    "mom": ["ret_20", "ret_60", "ret_120", "mom_12_1"],
    "liq": ["avg_amount_20", "avg_turnover_20"],
    "risk": ["vol_20", "vol_60", "mdd_60", "mdd_120", "ln_mv"],
}

DEFAULT_DIM_WEIGHTS = {
    "val": 0.22,
    "qual": 0.22,
    "growth": 0.16,
    "mom": 0.18,
    "liq": 0.10,
    "risk": 0.12,
}

SEED_FACTORS: list[dict[str, Any]] = [
    {"factor_code": "ep", "name": "盈利收益率", "category": "value", "direction": 1, "neutralize": "industry_size"},
    {"factor_code": "bp", "name": "账面市值比", "category": "value", "direction": 1, "neutralize": "industry_size"},
    {"factor_code": "sp", "name": "营收收益率", "category": "value", "direction": 1, "neutralize": "industry_size"},
    {"factor_code": "dv_ttm", "name": "股息率TTM", "category": "value", "direction": 1, "neutralize": "industry_size"},
    {"factor_code": "roe", "name": "ROE", "category": "quality", "direction": 1, "neutralize": "industry"},
    {"factor_code": "roa", "name": "ROA", "category": "quality", "direction": 1, "neutralize": "industry"},
    {"factor_code": "gross_margin", "name": "毛利率", "category": "quality", "direction": 1, "neutralize": "industry"},
    {"factor_code": "debt_to_asset", "name": "资产负债率", "category": "quality", "direction": -1, "neutralize": "industry"},
    {"factor_code": "revenue_yoy", "name": "营收同比", "category": "growth", "direction": 1, "neutralize": "industry"},
    {"factor_code": "n_income_yoy", "name": "净利同比", "category": "growth", "direction": 1, "neutralize": "industry"},
    {"factor_code": "sue", "name": "标准化意外盈余", "category": "growth", "direction": 1, "neutralize": "industry"},
    {"factor_code": "ret_20", "name": "20日动量", "category": "mom", "direction": 1, "neutralize": "market"},
    {"factor_code": "ret_60", "name": "60日动量", "category": "mom", "direction": 1, "neutralize": "market"},
    {"factor_code": "ret_120", "name": "半年动量", "category": "mom", "direction": 1, "neutralize": "market"},
    {"factor_code": "mom_12_1", "name": "12-1月动量", "category": "mom", "direction": 1, "neutralize": "market"},
    {"factor_code": "avg_amount_20", "name": "成交额流动性", "category": "liq", "direction": 1, "neutralize": "market"},
    {"factor_code": "avg_turnover_20", "name": "换手流动性", "category": "liq", "direction": 1, "neutralize": "market"},
    {"factor_code": "vol_20", "name": "20日波动", "category": "risk", "direction": -1, "neutralize": "market"},
    {"factor_code": "vol_60", "name": "60日波动", "category": "risk", "direction": -1, "neutralize": "market"},
    {"factor_code": "mdd_60", "name": "60日回撤", "category": "risk", "direction": 1, "neutralize": "market"},  # mdd negative; higher (shallower) better after z
    {"factor_code": "mdd_120", "name": "120日回撤", "category": "risk", "direction": 1, "neutralize": "market"},
    {"factor_code": "ln_mv", "name": "对数市值", "category": "risk", "direction": -1, "neutralize": "industry"},  # 小盘偏好研究配置
]


def seed_factor_definitions(conn: Connection) -> int:
    sql = """
    INSERT INTO factor_definition
      (factor_code, name, category, direction, neutralize, asset_class, enabled, description)
    VALUES (%s,%s,%s,%s,%s,'stock',1,%s)
    ON DUPLICATE KEY UPDATE
      name=VALUES(name), category=VALUES(category), direction=VALUES(direction),
      neutralize=VALUES(neutralize), enabled=1, description=VALUES(description)
    """
    rows = [
        (
            f["factor_code"],
            f["name"],
            f["category"],
            f["direction"],
            f["neutralize"],
            f.get("description") or f["name"],
        )
        for f in SEED_FACTORS
    ]
    with conn.cursor() as cur:
        cur.executemany(sql, rows)
    return len(rows)


def _load_defs(conn: Connection) -> list[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT factor_code, name, category, direction, neutralize
            FROM factor_definition
            WHERE asset_class='stock' AND enabled=1
            """
        )
        return list(cur.fetchall())


_CATEGORY_TO_DIM = {
    "value": "val",
    "quality": "qual",
    "growth": "growth",
    "mom": "mom",
    "liq": "liq",
    "risk": "risk",
}


def dim_factors_from_db(conn: Connection) -> dict[str, list[str]]:
    """Build dimension→factor_codes from enabled factor_definition (includes sandbox promotions)."""
    out: dict[str, list[str]] = {k: [] for k in DEFAULT_DIM_WEIGHTS}
    # start from static map then extend
    for dim, codes in DIM_FACTORS.items():
        out[dim] = list(codes)
    for d in _load_defs(conn):
        dim = _CATEGORY_TO_DIM.get(str(d.get("category") or ""))
        code = d.get("factor_code")
        if not dim or not code:
            continue
        if code not in out[dim]:
            out[dim].append(code)
    return out


def _compute_sue(n_income: pd.Series) -> float | None:
    """Standardized unexpected earnings vs year-ago (or earliest) / hist std.

    With short report history (<8 quarters) fall back to sequential change / std.
    """
    s = pd.to_numeric(n_income, errors="coerce").dropna()
    if len(s) < 2:
        return None
    if len(s) >= 5:
        unexpected = float(s.iloc[-1] - s.iloc[-5])
        hist = s.diff(4).dropna()
    else:
        unexpected = float(s.iloc[-1] - s.iloc[0])
        hist = s.diff().dropna()
    if hist.empty:
        return None
    sd = float(hist.std()) if len(hist) >= 2 else float(abs(hist.iloc[-1]) or 0.0)
    if sd <= 1e-12 or np.isnan(sd):
        # soft floor so a single large jump still ranks
        sd = max(abs(unexpected) * 0.25, 1.0)
    return unexpected / sd


def _pit_financials(conn: Connection, as_of: date) -> dict[str, dict[str, Any]]:
    """Use ann_date when present to avoid look-ahead; else fall back to end_date <= as_of.

    Also attaches SUE from up to 8 prior reports per symbol.
    """
    fin_map: dict[str, dict[str, Any]] = {}
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT f.symbol, f.end_date, f.ann_date, f.roe, f.roa, f.revenue_yoy, f.n_income_yoy,
                   f.gross_margin, f.debt_to_asset, f.n_income
            FROM financials f
            INNER JOIN (
              SELECT symbol, MAX(end_date) AS mx
              FROM financials
              WHERE COALESCE(ann_date, end_date) <= %s
              GROUP BY symbol
            ) t ON f.symbol=t.symbol AND f.end_date=t.mx
            WHERE COALESCE(f.ann_date, f.end_date) <= %s
            """,
            (as_of, as_of),
        )
        for row in cur.fetchall():
            fin_map[row["symbol"]] = dict(row)

    # SUE history: last ~8 reports with n_income
    hist: dict[str, list[float]] = {}
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT symbol, end_date, n_income
            FROM financials
            WHERE COALESCE(ann_date, end_date) <= %s AND n_income IS NOT NULL
            ORDER BY symbol, end_date
            """,
            (as_of,),
        )
        for row in cur.fetchall():
            hist.setdefault(row["symbol"], []).append(float(row["n_income"]))
    for symbol, vals in hist.items():
        if symbol not in fin_map:
            continue
        # keep last 8
        sue = _compute_sue(pd.Series(vals[-8:]))
        if sue is not None:
            fin_map[symbol]["sue"] = sue
    return fin_map


def _load_panel(conn: Connection, as_of: date, limit: int | None) -> pd.DataFrame:
    sql = """
    SELECT i.symbol, i.name, i.is_st, i.status, i.industry, i.industry_l1, i.list_date
    FROM instruments i
    WHERE i.status='L' AND (i.is_st=0 OR i.is_st IS NULL)
    ORDER BY i.symbol
    """
    if limit:
        sql += f" LIMIT {int(limit)}"
    with conn.cursor() as cur:
        cur.execute(sql)
        instruments = cur.fetchall()
    if not instruments:
        return pd.DataFrame()

    symbols = [r["symbol"] for r in instruments]
    fin_map = _pit_financials(conn, as_of)
    basic_map: dict[str, dict[str, Any]] = {}
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT b.symbol, b.trade_date, b.pe_ttm, b.pb, b.ps_ttm, b.dv_ttm, b.total_mv, b.circ_mv, b.volume_ratio
            FROM daily_basic b
            INNER JOIN (
              SELECT symbol, MAX(trade_date) AS mx FROM daily_basic WHERE trade_date<=%s GROUP BY symbol
            ) t ON b.symbol=t.symbol AND b.trade_date=t.mx
            """,
            (as_of,),
        )
        for row in cur.fetchall():
            basic_map[row["symbol"]] = row

    start = as_of - timedelta(days=520)
    bars_by_sym: dict[str, list] = {s: [] for s in symbols}
    chunk = 400
    with conn.cursor() as cur:
        for i in range(0, len(symbols), chunk):
            part = symbols[i : i + chunk]
            ph = ",".join(["%s"] * len(part))
            cur.execute(
                f"""
                SELECT symbol, trade_date, close, amount, vol, turnover
                FROM daily_bars
                WHERE trade_date BETWEEN %s AND %s AND symbol IN ({ph})
                ORDER BY symbol, trade_date
                """,
                [start, as_of, *part],
            )
            for row in cur.fetchall():
                bars_by_sym.setdefault(row["symbol"], []).append(row)

    rows_out: list[dict[str, Any]] = []
    for inst in instruments:
        symbol = inst["symbol"]
        rows = bars_by_sym.get(symbol) or []
        if len(rows) < 40:
            continue
        bars = pd.DataFrame(rows).sort_values("trade_date")
        fin = dict(fin_map.get(symbol) or {})
        ind_l1 = inst.get("industry_l1") or "未分类"
        fin["industry"] = ind_l1
        fin["industry_l1"] = ind_l1
        fin["industry_l2"] = inst.get("industry")
        factors = compute_stock_factors(bars, basic_map.get(symbol), fin)
        rows_out.append(
            {
                "symbol": symbol,
                "name": inst["name"],
                "industry_l1": ind_l1,
                **factors,
            }
        )
    return pd.DataFrame(rows_out)


def _open_trade_dates(conn: Connection, start: date, end: date) -> list[date]:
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
    if days:
        return days
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT trade_date AS cal_date FROM daily_bars
            WHERE trade_date BETWEEN %s AND %s
            ORDER BY trade_date
            """,
            (start, end),
        )
        return [_as_date(r["cal_date"]) for r in cur.fetchall()]


def _resolve_factor_compute_dates(conn: Connection, payload: dict[str, Any], end: date) -> list[date]:
    raw_dates = payload.get("dates")
    if raw_dates:
        out = sorted({d for d in (_as_date(x) for x in raw_dates) if d})
        return out or [end]
    lookback = payload.get("lookback_days")
    if lookback is not None:
        lb = int(lookback)
        step = max(1, int(payload.get("step") or 5))
        start = end - timedelta(days=lb)
        days = _open_trade_dates(conn, start, end)
        if not days:
            return [end]
        if step > 1:
            days = days[::step]
            if not days or days[-1] != end:
                days = sorted(set(days + [end]))
        return days
    return [end]


def _compute_factor_panel_one(
    conn: Connection,
    as_of: date,
    limit: int | None,
    defs: list[dict[str, Any]],
) -> tuple[int, int]:
    panel = _load_panel(conn, as_of, limit)
    if panel.empty:
        return 0, 0
    industry = panel["industry_l1"] if "industry_l1" in panel.columns else pd.Series("未分类", index=panel.index)
    total_mv = panel["total_mv"] if "total_mv" in panel.columns else None
    records: list[tuple] = []
    for d in defs:
        code = d["factor_code"]
        if code not in panel.columns:
            continue
        raw = pd.to_numeric(panel[code], errors="coerce")
        invert = int(d.get("direction") or 1) < 0
        if code == "mdd_60":
            invert = False
        z = neutralize(
            raw,
            d.get("neutralize") or "industry",
            industry=industry,
            total_mv=total_mv,
            invert=invert,
        )
        for i, row in panel.iterrows():
            rv = raw.loc[i]
            zv = z.loc[i]
            if pd.isna(rv) and pd.isna(zv):
                continue
            records.append(
                (
                    as_of,
                    row["symbol"],
                    code,
                    None if pd.isna(rv) else float(rv),
                    None if pd.isna(zv) else float(zv),
                    row.get("industry_l1"),
                )
            )
    n = _upsert_factor_values(conn, as_of, records)
    return len(panel), n


def _upsert_factor_values(conn: Connection, as_of: date, records: list[tuple]) -> int:
    if not records:
        return 0
    sql = """
    INSERT INTO factor_value (as_of_date, symbol, factor_code, raw_value, z_value, industry_l1)
    VALUES (%s,%s,%s,%s,%s,%s)
    ON DUPLICATE KEY UPDATE
      raw_value=VALUES(raw_value), z_value=VALUES(z_value), industry_l1=VALUES(industry_l1)
    """
    with conn.cursor() as cur:
        cur.executemany(sql, records)
    return len(records)


def compute_factor_panel(conn: Connection, job_id: str, payload: dict[str, Any] | None = None) -> str:
    payload = payload or {}
    seed_factor_definitions(conn)
    end = _as_date(payload["as_of_date"]) if payload.get("as_of_date") else (_latest_trade_date(conn) or date.today())
    limit = int(payload["limit"]) if payload.get("limit") is not None else None
    dates = _resolve_factor_compute_dates(conn, payload, end)
    defs = _load_defs(conn)
    total_rows = 0
    last_symbols = 0
    for i, as_of in enumerate(dates):
        _progress(
            conn,
            job_id,
            min(85, 15 + int(70 * i / max(len(dates), 1))),
            f"factor_compute as_of={as_of} ({i + 1}/{len(dates)})",
        )
        sym_n, n = _compute_factor_panel_one(conn, as_of, limit, defs)
        last_symbols = sym_n
        total_rows += n
    if total_rows == 0 and last_symbols == 0:
        return f"factor_compute empty panel dates={len(dates)} last={dates[-1]}"
    return (
        f"ok: factor_compute dates={len(dates)} last_as_of={dates[-1]} "
        f"symbols={last_symbols} rows={total_rows} factors={len(defs)}"
    )


def _forward_returns(conn: Connection, as_of: date, horizon: int) -> pd.Series:
    """Close(as_of+horizon)/Close(as_of)-1 using trading calendar approximation via ordered dates."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT trade_date FROM daily_bars
            WHERE trade_date >= %s
            ORDER BY trade_date
            LIMIT %s
            """,
            (as_of, horizon + 5),
        )
        dates = [r["trade_date"] for r in cur.fetchall()]
    if not dates or dates[0] != as_of and str(dates[0])[:10] != str(as_of):
        # find as_of in list
        dates_s = [str(d)[:10] for d in dates]
        as_s = str(as_of)[:10]
        if as_s not in dates_s:
            # load including as_of
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT DISTINCT trade_date FROM daily_bars
                    WHERE trade_date >= %s
                    ORDER BY trade_date LIMIT %s
                    """,
                    (as_of, horizon + 20),
                )
                dates = [r["trade_date"] for r in cur.fetchall()]
                dates_s = [str(d)[:10] for d in dates]
        if as_s not in dates_s:
            return pd.Series(dtype=float)
        i0 = dates_s.index(as_s)
    else:
        i0 = 0
    if i0 + horizon >= len(dates):
        return pd.Series(dtype=float)
    d0, d1 = dates[i0], dates[i0 + horizon]
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT a.symbol, a.close AS c0, b.close AS c1
            FROM daily_bars a
            INNER JOIN daily_bars b ON a.symbol=b.symbol AND b.trade_date=%s
            WHERE a.trade_date=%s
            """,
            (d1, d0),
        )
        rows = cur.fetchall()
    data = {}
    for r in rows:
        c0, c1 = float(r["c0"]), float(r["c1"])
        if c0:
            data[r["symbol"]] = c1 / c0 - 1.0
    return pd.Series(data, dtype=float)


def compute_factor_ic(conn: Connection, job_id: str, payload: dict[str, Any] | None = None) -> str:
    payload = payload or {}
    seed_factor_definitions(conn)
    horizon = int(payload.get("horizon") or 20)
    lookback = int(payload.get("lookback_days") or 60)
    as_of = _as_date(payload["as_of_date"]) if payload.get("as_of_date") else (_latest_trade_date(conn) or date.today())
    _progress(conn, job_id, 10, f"factor_ic as_of={as_of} horizon={horizon}")

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT as_of_date FROM factor_value
            WHERE as_of_date <= %s
            ORDER BY as_of_date DESC
            LIMIT %s
            """,
            (as_of, lookback),
        )
        signal_dates = [r["as_of_date"] for r in cur.fetchall()]
    if not signal_dates:
        # compute panel for as_of first
        compute_factor_panel(conn, job_id, {"as_of_date": str(as_of), "limit": payload.get("limit")})
        with conn.cursor() as cur:
            cur.execute(
                "SELECT DISTINCT as_of_date FROM factor_value WHERE as_of_date<=%s ORDER BY as_of_date DESC LIMIT %s",
                (as_of, lookback),
            )
            signal_dates = [r["as_of_date"] for r in cur.fetchall()]

    defs = _load_defs(conn)
    codes = [d["factor_code"] for d in defs]
    written = 0
    for i, sig in enumerate(reversed(signal_dates)):
        fwd = _forward_returns(conn, sig if isinstance(sig, date) else _as_date(sig), horizon)
        if fwd.empty or len(fwd) < 50:
            continue
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT symbol, factor_code, z_value FROM factor_value
                WHERE as_of_date=%s AND factor_code IN ({})
                """.format(",".join(["%s"] * len(codes))),
                [sig, *codes],
            )
            rows = cur.fetchall()
        if not rows:
            continue
        df = pd.DataFrame(rows)
        for code, g in df.groupby("factor_code"):
            s = g.set_index("symbol")["z_value"].astype(float)
            common = s.index.intersection(fwd.index)
            if len(common) < 50:
                continue
            ic = float(s.loc[common].rank().corr(fwd.loc[common].rank()))
            if ic != ic:
                continue
            # Quintile long-short annualized (top 20% − bottom 20%)
            ls_ann = None
            try:
                ranks = s.loc[common].rank(pct=True)
                fwd_c = fwd.loc[common]
                long_m = float(fwd_c[ranks >= 0.8].mean())
                short_m = float(fwd_c[ranks <= 0.2].mean())
                if long_m == long_m and short_m == short_m:
                    ls = long_m - short_m
                    ls_ann = float((1.0 + ls) ** (252.0 / float(horizon)) - 1.0)
            except Exception:
                ls_ann = None
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO factor_ic_daily (as_of_date, factor_code, horizon, rank_ic, sample_n, ls_ann)
                    VALUES (%s,%s,%s,%s,%s,%s)
                    ON DUPLICATE KEY UPDATE
                      rank_ic=VALUES(rank_ic), sample_n=VALUES(sample_n), ls_ann=VALUES(ls_ann)
                    """,
                    (sig, code, horizon, ic, int(len(common)), ls_ann),
                )
            written += 1
        if (i + 1) % 10 == 0:
            _progress(conn, job_id, min(90, 10 + i), f"factor_ic processed {i+1}/{len(signal_dates)}")
    return f"ok: factor_ic as_of={as_of} horizon={horizon} rows={written} dates={len(signal_dates)}"


def _drop_redundant_factors(
    conn: Connection,
    as_of: date,
    w_factor: dict[str, float],
    max_corr: float = 0.7,
) -> dict[str, float]:
    """Greedy keep higher-ICIR factors; drop pairs with |corr| >= max_corr on latest panel."""
    if len(w_factor) < 2:
        return w_factor
    codes = list(w_factor.keys())
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT MAX(as_of_date) AS d FROM factor_value
            WHERE as_of_date <= %s AND factor_code IN ({})
            """.format(",".join(["%s"] * len(codes))),
            [as_of, *codes],
        )
        row = cur.fetchone()
        panel_d = row["d"] if row else None
    if not panel_d:
        return w_factor
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT symbol, factor_code, z_value FROM factor_value
            WHERE as_of_date=%s AND factor_code IN ({})
            """.format(",".join(["%s"] * len(codes))),
            [panel_d, *codes],
        )
        rows = cur.fetchall()
    if not rows:
        return w_factor
    wide = (
        pd.DataFrame(rows)
        .pivot_table(index="symbol", columns="factor_code", values="z_value", aggfunc="first")
        .astype(float)
    )
    # sort by weight desc (ICIR)
    ordered = sorted(w_factor.keys(), key=lambda c: w_factor[c], reverse=True)
    kept: list[str] = []
    for code in ordered:
        if code not in wide.columns:
            kept.append(code)
            continue
        ok = True
        for k in kept:
            if k not in wide.columns:
                continue
            pair = wide[[code, k]].dropna()
            if len(pair) < 50:
                continue
            c = float(pair[code].corr(pair[k]))
            if c == c and abs(c) >= float(max_corr):
                ok = False
                break
        if ok:
            kept.append(code)
    return {c: w_factor[c] for c in kept}


def load_icir_dim_weights(
    conn: Connection,
    as_of: date,
    horizon: int = 20,
    lookback: int = 120,
    *,
    min_mean_ic: float = 0.02,
    min_icir: float = 0.3,
    min_obs: int = 20,
    min_ls_ann: float = 0.02,
    max_corr: float = 0.7,
) -> dict[str, float]:
    """Return dimension weights from rolling ICIR; fall back to DEFAULT_DIM_WEIGHTS.

    Admission gates (RECOMMENDATION_RENOVATION §4.2):
    - |mean Rank IC| > min_mean_ic
    - |ICIR| > min_icir
    - enough observations in the lookback window
    - mean layered long-short annualized > min_ls_ann (cost buffer; skip if ls_ann missing)
    - pairwise |corr| of z-values < max_corr (drop lower-ICIR redundant factor)
    Only factors passing gates contribute positive ICIR weight to their dimension.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT factor_code, as_of_date, rank_ic, ls_ann
            FROM factor_ic_daily
            WHERE horizon=%s AND as_of_date < %s
            ORDER BY as_of_date DESC
            LIMIT 8000
            """,
            (horizon, as_of),
        )
        rows = cur.fetchall()
    if not rows:
        return dict(DEFAULT_DIM_WEIGHTS)

    df = pd.DataFrame(rows)
    df["as_of_date"] = pd.to_datetime(df["as_of_date"])
    # keep last lookback days per factor
    w_factor: dict[str, float] = {}
    for code, g in df.groupby("factor_code"):
        g = g.sort_values("as_of_date").tail(lookback)
        if len(g) < max(5, int(min_obs)):
            continue
        mu = float(g["rank_ic"].mean())
        sd = float(g["rank_ic"].std())
        if sd <= 1e-9:
            continue
        icir = mu / sd
        # §4.2 admission: require meaningful mean IC and ICIR before entering blend
        if abs(mu) < float(min_mean_ic) or abs(icir) < float(min_icir):
            continue
        # layered LS annualized vs cost assumption (only when series available)
        if "ls_ann" in g.columns and g["ls_ann"].notna().any():
            ls_mu = float(g["ls_ann"].dropna().mean())
            if ls_mu < float(min_ls_ann):
                continue
        w_factor[code] = max(icir, 0.0)

    if not w_factor:
        return dict(DEFAULT_DIM_WEIGHTS)

    w_factor = _drop_redundant_factors(conn, as_of, w_factor, max_corr=max_corr)
    if not w_factor:
        return dict(DEFAULT_DIM_WEIGHTS)

    dim_map = dim_factors_from_db(conn)
    dim_w: dict[str, float] = {}
    for dim, codes in dim_map.items():
        vals = [w_factor[c] for c in codes if c in w_factor]
        dim_w[dim] = float(np.mean(vals)) if vals else 0.0

    # if all zero, fallback
    if sum(dim_w.values()) <= 1e-9:
        return dict(DEFAULT_DIM_WEIGHTS)

    # blend with priors to avoid extreme concentration
    prior = DEFAULT_DIM_WEIGHTS
    blended = {k: 0.5 * prior.get(k, 0) + 0.5 * dim_w.get(k, 0) for k in prior}
    s = sum(blended.values())
    return {k: v / s for k, v in blended.items()}
