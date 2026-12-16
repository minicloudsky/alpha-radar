from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from typing import Any, Callable

import pandas as pd
from pymysql.connections import Connection

from app.factors.engine import (
    compute_etf_factors,
    compute_fund_factors,
    compute_stock_factors,
    rank_zscore_by_group,
    zscore_series,
)
from app.factors.lab import DEFAULT_DIM_WEIGHTS, load_icir_dim_weights
from app.factors.neutralize import neutralize
from app.factors.peers import (
    ETF_PEER_LABELS,
    PEER_LABELS,
    etf_peer_bucket,
    fund_peer_bucket,
    peer_percentile,
)
from app.screener.filters import filter_etfs, filter_funds, filter_stocks

log = logging.getLogger(__name__)

MODEL_VERSION = "rules-v4"
TOP_N = 40


def _jsonable(v: Any) -> Any:
    if v is None:
        return None
    # MySQL Decimal / numpy scalars
    try:
        from decimal import Decimal

        if isinstance(v, Decimal):
            return float(v)
    except Exception:
        pass
    try:
        if pd.isna(v):
            return None
    except Exception:
        pass
    if isinstance(v, (float, int)):
        fv = float(v)
        if fv != fv or fv in (float("inf"), float("-inf")):
            return None
        return fv
    if hasattr(v, "item"):
        try:
            return _jsonable(v.item())
        except Exception:
            pass
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def _progress(conn: Connection, job_id: str, pct: int, msg: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sync_job SET progress=%s, message=%s WHERE job_id=%s",
            (pct, msg[:480], job_id),
        )


def _latest_trade_date(conn: Connection) -> date | None:
    with conn.cursor() as cur:
        cur.execute("SELECT MAX(trade_date) AS d FROM daily_bars")
        row = cur.fetchone()
        d = row["d"] if row else None
        if d is None:
            cur.execute("SELECT MAX(trade_date) AS d FROM etf_bars")
            row = cur.fetchone()
            d = row["d"] if row else None
        if isinstance(d, datetime):
            return d.date()
        return d


def _as_date(v: Any) -> date | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return datetime.strptime(str(v)[:10], "%Y-%m-%d").date()


def _load_stock_universe(
    conn: Connection,
    as_of: date,
    limit: int | None,
    *,
    job_id: str | None = None,
    progress_base: int = 20,
    progress_span: int = 25,
) -> list[dict[str, Any]]:
    """批量拉 instruments + 最新 financials/daily_basic + 近窗日线。"""
    sql = """
    SELECT i.symbol, i.name, i.is_st, i.status, i.industry, i.industry_l1, i.list_date
    FROM instruments i
    WHERE i.status='L'
    ORDER BY i.symbol
    """
    if limit:
        sql += f" LIMIT {int(limit)}"
    with conn.cursor() as cur:
        cur.execute(sql)
        instruments = cur.fetchall()
    if not instruments:
        return []

    symbols = [r["symbol"] for r in instruments]
    if job_id:
        _progress(conn, job_id, progress_base, f"load stocks n={len(symbols)}")
    hist_map: dict[str, Any] = {}
    chunk = 500
    with conn.cursor() as cur:
        for i in range(0, len(symbols), chunk):
            part = symbols[i : i + chunk]
            placeholders = ",".join(["%s"] * len(part))
            cur.execute(
                f"SELECT symbol, MIN(trade_date) AS hist_start FROM daily_bars WHERE symbol IN ({placeholders}) GROUP BY symbol",
                part,
            )
            for row in cur.fetchall():
                hist_map[row["symbol"]] = row["hist_start"]
    # PIT financials (+ SUE history) via factor lab helper
    from app.factors.lab import _pit_financials

    fin_map = _pit_financials(conn, as_of)
    if job_id:
        _progress(conn, job_id, progress_base + 4, f"pit financials={len(fin_map)}")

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

    # ~280 trading days ≈ 400 calendar days covers mom_12_1 / ret_250
    start = as_of - timedelta(days=400)
    bars_by_sym: dict[str, list[dict[str, Any]]] = {s: [] for s in symbols}
    n_chunks = max(1, (len(symbols) + chunk - 1) // chunk)
    with conn.cursor() as cur:
        for i in range(0, len(symbols), chunk):
            part = symbols[i : i + chunk]
            placeholders = ",".join(["%s"] * len(part))
            cur.execute(
                f"""
                SELECT symbol, trade_date, close, amount, vol, turnover
                FROM daily_bars
                WHERE trade_date BETWEEN %s AND %s
                  AND symbol IN ({placeholders})
                ORDER BY symbol, trade_date
                """,
                [start, as_of, *part],
            )
            for row in cur.fetchall():
                bars_by_sym.setdefault(row["symbol"], []).append(row)
            if job_id:
                done = i // chunk + 1
                pct = progress_base + 6 + int((progress_span - 10) * done / n_chunks)
                _progress(conn, job_id, min(progress_base + progress_span - 4, pct), f"bars chunk {done}/{n_chunks}")

    out: list[dict[str, Any]] = []
    n_inst = len(instruments)
    for idx, inst in enumerate(instruments):
        symbol = inst["symbol"]
        rows = bars_by_sym.get(symbol) or []
        if len(rows) < 40:
            continue
        # already ordered by SQL; avoid extra sort when possible
        bars = pd.DataFrame(rows)
        if not bars["trade_date"].is_monotonic_increasing:
            bars = bars.sort_values("trade_date")
        fin = fin_map.get(symbol)
        basic = basic_map.get(symbol)
        # attach industry from instruments if financials missing
        fin_payload = dict(fin) if fin else {}
        # 申万一级用于行业中性；空则未分类，不用二级作分组键
        ind_l1 = inst.get("industry_l1")
        ind_l2 = inst.get("industry")
        group_l1 = (str(ind_l1).strip() if ind_l1 else "") or "未分类"
        fin_payload["industry"] = group_l1
        fin_payload["industry_l1"] = group_l1
        if ind_l2:
            fin_payload["industry_l2"] = ind_l2
        factors = compute_stock_factors(bars, basic, fin_payload or None)
        out.append(
            {
                "symbol": symbol,
                "name": inst["name"],
                "is_st": inst["is_st"],
                "status": inst["status"],
                "list_date": inst.get("list_date"),
                "hist_start": hist_map.get(symbol),
                "industry_l1": group_l1,
                "bar_count": len(bars),
                "factors": factors,
            }
        )
        if job_id and idx and idx % 800 == 0:
            _progress(
                conn,
                job_id,
                min(progress_base + progress_span - 1, progress_base + 6 + int((progress_span - 6) * idx / n_inst)),
                f"factorize {idx}/{n_inst} kept={len(out)}",
            )
    return out


def _load_etf_universe(conn: Connection, as_of: date, limit: int | None) -> list[dict[str, Any]]:
    sql = """
    SELECT f.symbol, f.name
    FROM fund_basic f
    INNER JOIN (SELECT DISTINCT symbol FROM etf_bars) e ON e.symbol=f.symbol
    WHERE f.fund_type='ETF' AND f.status='L'
    ORDER BY f.symbol
    """
    if limit:
        sql += f" LIMIT {int(limit)}"
    with conn.cursor() as cur:
        cur.execute(sql)
        funds = cur.fetchall()
    if not funds:
        return []
    symbols = [f["symbol"] for f in funds]
    start = as_of - timedelta(days=140)
    bars_by: dict[str, list[dict[str, Any]]] = {s: [] for s in symbols}
    chunk = 400
    with conn.cursor() as cur:
        for i in range(0, len(symbols), chunk):
            part = symbols[i : i + chunk]
            ph = ",".join(["%s"] * len(part))
            cur.execute(
                f"""
                SELECT symbol, trade_date, close, amount, vol
                FROM etf_bars
                WHERE trade_date BETWEEN %s AND %s AND symbol IN ({ph})
                ORDER BY symbol, trade_date
                """,
                [start, as_of, *part],
            )
            for row in cur.fetchall():
                bars_by.setdefault(row["symbol"], []).append(row)
    out: list[dict[str, Any]] = []
    for f in funds:
        symbol = f["symbol"]
        rows = bars_by.get(symbol) or []
        if len(rows) < 20:
            continue
        bars = pd.DataFrame(rows)
        pb = etf_peer_bucket(f.get("name"))
        factors = compute_etf_factors(bars)
        factors["peer_bucket"] = pb
        factors["peer_label"] = ETF_PEER_LABELS.get(pb, "其他ETF")
        out.append(
            {
                "symbol": symbol,
                "name": f["name"],
                "bar_count": len(bars),
                "factors": factors,
            }
        )
    return out


def _load_fund_universe(
    conn: Connection,
    as_of: date,
    limit: int | None,
    *,
    job_id: str | None = None,
) -> list[dict[str, Any]]:
    sql = """
    SELECT f.symbol, f.name, f.fund_type, f.m_fee, f.asset_scale, f.top_holdings, f.found_date, f.fund_manager
    FROM fund_basic f
    INNER JOIN (SELECT DISTINCT symbol FROM fund_nav) n ON n.symbol = f.symbol
    WHERE f.market='O' AND f.status='L'
    ORDER BY f.symbol
    """
    if limit:
        sql += f" LIMIT {int(limit)}"
    with conn.cursor() as cur:
        cur.execute(sql)
        funds = cur.fetchall()
    if not funds:
        return []
    symbols = [f["symbol"] for f in funds]
    if job_id:
        _progress(conn, job_id, 72, f"load funds n={len(symbols)}")
    # Pull ~420 calendar days of NAV in chunks (enough for ret_250)
    start = as_of - timedelta(days=420)
    nav_by: dict[str, list[dict[str, Any]]] = {s: [] for s in symbols}
    chunk = 300
    n_chunks = max(1, (len(symbols) + chunk - 1) // chunk)
    with conn.cursor() as cur:
        for i in range(0, len(symbols), chunk):
            part = symbols[i : i + chunk]
            ph = ",".join(["%s"] * len(part))
            cur.execute(
                f"""
                SELECT symbol, nav_date, unit_nav, daily_return
                FROM fund_nav
                WHERE nav_date BETWEEN %s AND %s AND symbol IN ({ph})
                ORDER BY symbol, nav_date
                """,
                [start, as_of, *part],
            )
            for row in cur.fetchall():
                nav_by.setdefault(row["symbol"], []).append(row)
            if job_id:
                done = i // chunk + 1
                _progress(conn, job_id, min(88, 72 + int(14 * done / n_chunks)), f"fund nav chunk {done}/{n_chunks}")
    out: list[dict[str, Any]] = []
    for f in funds:
        symbol = f["symbol"]
        rows = nav_by.get(symbol) or []
        if len(rows) < 40:
            continue
        # keep last 280 points if longer history pulled
        if len(rows) > 280:
            rows = rows[-280:]
        nav = pd.DataFrame(rows)
        meta = {
            "asset_scale": f.get("asset_scale"),
            "top_holdings": f.get("top_holdings"),
            "found_date": f.get("found_date"),
            "fund_manager": f.get("fund_manager"),
        }
        factors = compute_fund_factors(nav, meta=meta)
        factors["m_fee"] = f.get("m_fee")
        factors["fund_type"] = f.get("fund_type")
        factors["peer_bucket"] = fund_peer_bucket(f.get("fund_type"))
        factors["peer_label"] = PEER_LABELS.get(factors["peer_bucket"], "其他")
        out.append(
            {
                "symbol": symbol,
                "name": f["name"],
                "bar_count": len(nav),
                "factors": factors,
            }
        )
    return out


def _blend(parts: list[tuple[pd.Series, float]]) -> pd.Series:
    total_w = sum(w for _, w in parts if w)
    if total_w <= 0:
        return parts[0][0] * 0
    acc = None
    for s, w in parts:
        piece = s * (w / total_w)
        acc = piece if acc is None else acc + piece
    return acc


def _score_stock(df: pd.DataFrame, dim_weights: dict[str, float] | None = None) -> pd.DataFrame:
    """
    rules-v4 股票打分：
    - 估值：行业+市值中性；质量/成长：申万一级内排名
    - 动量/流动性/风险：全市场标准化
    - 维度权重：滚动 ICIR（缺省则 DEFAULT_DIM_WEIGHTS）
    """
    out = df.copy()
    if "industry_l1" in out.columns:
        industry = out["industry_l1"].fillna("未分类").replace("", "未分类")
    elif "industry" in out.columns:
        industry = out["industry"].fillna("未分类").replace("", "未分类")
    else:
        industry = pd.Series("未分类", index=out.index)
    total_mv = out["total_mv"] if "total_mv" in out.columns else None

    has_ep = out["ep"].notna().any() if "ep" in out else False
    has_bp = out["bp"].notna().any() if "bp" in out else False
    has_sp = out["sp"].notna().any() if "sp" in out.columns else False
    has_dv = out["dv_ttm"].notna().any() if "dv_ttm" in out.columns else False
    z_ep = (
        neutralize(out["ep"], "industry_size", industry=industry, total_mv=total_mv)
        if has_ep
        else pd.Series(0.0, index=out.index)
    )
    z_bp = (
        neutralize(out["bp"], "industry_size", industry=industry, total_mv=total_mv)
        if has_bp
        else pd.Series(0.0, index=out.index)
    )
    z_sp = (
        neutralize(out["sp"], "industry_size", industry=industry, total_mv=total_mv)
        if has_sp
        else pd.Series(0.0, index=out.index)
    )
    z_dv = (
        neutralize(out["dv_ttm"], "industry_size", industry=industry, total_mv=total_mv)
        if has_dv
        else pd.Series(0.0, index=out.index)
    )
    val_parts = [
        (z_ep, 0.40 if has_ep else 0),
        (z_bp, 0.30 if has_bp else 0),
        (z_sp, 0.15 if has_sp else 0),
        (z_dv, 0.15 if has_dv else 0),
    ]
    if has_ep or has_bp or has_sp or has_dv:
        z_val = _blend(val_parts)
        avail_val = True
    else:
        z_val = pd.Series(0.0, index=out.index)
        avail_val = False

    has_roe = out["roe"].notna().any() if "roe" in out else False
    has_roa = out["roa"].notna().any() if "roa" in out.columns else False
    has_gm = out["gross_margin"].notna().any() if "gross_margin" in out else False
    has_debt = out["debt_to_asset"].notna().any() if "debt_to_asset" in out.columns else False
    z_roe = neutralize(out["roe"], "industry", industry=industry) if has_roe else pd.Series(0.0, index=out.index)
    z_roa = neutralize(out["roa"], "industry", industry=industry) if has_roa else pd.Series(0.0, index=out.index)
    z_gm = neutralize(out["gross_margin"], "industry", industry=industry) if has_gm else pd.Series(0.0, index=out.index)
    z_debt = (
        neutralize(out["debt_to_asset"], "industry", industry=industry, invert=True)
        if has_debt
        else pd.Series(0.0, index=out.index)
    )
    if has_roe or has_roa or has_gm or has_debt:
        z_qual = _blend(
            [
                (z_roe, 0.40 if has_roe else 0),
                (z_roa, 0.25 if has_roa else 0),
                (z_gm, 0.20 if has_gm else 0),
                (z_debt, 0.15 if has_debt else 0),
            ]
        )
        avail_qual = True
    else:
        z_qual = pd.Series(0.0, index=out.index)
        avail_qual = False

    has_ry = out["revenue_yoy"].notna().any() if "revenue_yoy" in out else False
    has_ny = out["n_income_yoy"].notna().any() if "n_income_yoy" in out else False
    has_sue = out["sue"].notna().any() if "sue" in out.columns else False
    z_ry = neutralize(out["revenue_yoy"], "industry", industry=industry) if has_ry else pd.Series(0.0, index=out.index)
    z_ny = neutralize(out["n_income_yoy"], "industry", industry=industry) if has_ny else pd.Series(0.0, index=out.index)
    z_sue = neutralize(out["sue"], "industry", industry=industry) if has_sue else pd.Series(0.0, index=out.index)
    if has_ry or has_ny or has_sue:
        z_growth = _blend(
            [
                (z_ry, 0.30 if has_ry else 0),
                (z_ny, 0.40 if has_ny else 0),
                (z_sue, 0.30 if has_sue else 0),
            ]
        )
        avail_growth = True
    else:
        z_growth = pd.Series(0.0, index=out.index)
        avail_growth = False

    mom_parts = [
        (neutralize(out["ret_20"], "market"), 0.25),
        (neutralize(out["ret_60"], "market"), 0.30),
    ]
    if "ret_120" in out.columns:
        mom_parts.append((neutralize(out["ret_120"], "market"), 0.20))
    if "mom_12_1" in out.columns and out["mom_12_1"].notna().any():
        mom_parts.append((neutralize(out["mom_12_1"], "market"), 0.20))
    if "ret_5" in out.columns:
        mom_parts.append((neutralize(out["ret_5"], "market"), 0.05))
    z_mom = _blend(mom_parts)
    liq_parts = [(neutralize(out["avg_amount_20"], "market"), 0.7)]
    if "avg_turnover_20" in out.columns and out["avg_turnover_20"].notna().any():
        liq_parts.append((neutralize(out["avg_turnover_20"], "market"), 0.3))
    z_liq = _blend(liq_parts)
    risk_parts = [
        (neutralize(out["vol_20"], "market", invert=True), 0.35),
        (neutralize(out["mdd_60"], "market"), 0.30),
    ]
    if "vol_60" in out.columns and out["vol_60"].notna().any():
        risk_parts.append((neutralize(out["vol_60"], "market", invert=True), 0.20))
    if "mdd_120" in out.columns and out["mdd_120"].notna().any():
        risk_parts.append((neutralize(out["mdd_120"], "market"), 0.15))
    z_risk = _blend(risk_parts)

    priors = dict(dim_weights or DEFAULT_DIM_WEIGHTS)
    # zero out missing fundamental dims then renorm
    if not avail_val:
        priors["val"] = 0.0
    if not avail_qual:
        priors["qual"] = 0.0
    if not avail_growth:
        priors["growth"] = 0.0
    s = sum(priors.values())
    base = {k: (v / s if s > 0 else 0.0) for k, v in priors.items()}

    # industry relative valuation snapshot for reasons (coerce Decimal → float)
    if "pe_ttm" in out.columns:
        pe = pd.to_numeric(out["pe_ttm"], errors="coerce")
        pe_med = pe.groupby(industry.fillna("未分类")).transform("median")
        out["pe_vs_ind"] = ((pe / pe_med) - 1.0) * 100.0
    else:
        out["pe_vs_ind"] = None
    if "pb" in out.columns:
        pb = pd.to_numeric(out["pb"], errors="coerce")
        pb_med = pb.groupby(industry.fillna("未分类")).transform("median")
        out["pb_vs_ind"] = ((pb / pb_med) - 1.0) * 100.0
    else:
        out["pb_vs_ind"] = None
    if "roe" in out.columns:
        roe = pd.to_numeric(out["roe"], errors="coerce")
        roe_med = roe.groupby(industry.fillna("未分类")).transform("median")
        out["roe_vs_ind"] = roe - roe_med
    else:
        out["roe_vs_ind"] = None

    # L7 dual disclose: industry-timing exposure vs industry-neutral alpha scores
    # exposure ≈ market-level z of industry-relative valuation (PE/PB vs industry median)
    # neutral_score keeps current industry(+size) neutralized dims for stock picking
    z_val_mkt = (
        _blend(
            [
                (neutralize(out["ep"], "market") if has_ep else pd.Series(0.0, index=out.index), 0.40 if has_ep else 0),
                (neutralize(out["bp"], "market") if has_bp else pd.Series(0.0, index=out.index), 0.30 if has_bp else 0),
                (neutralize(out["sp"], "market") if has_sp else pd.Series(0.0, index=out.index), 0.15 if has_sp else 0),
                (neutralize(out["dv_ttm"], "market") if has_dv else pd.Series(0.0, index=out.index), 0.15 if has_dv else 0),
            ]
        )
        if (has_ep or has_bp or has_sp or has_dv)
        else pd.Series(0.0, index=out.index)
    )
    # industry timing exposure: how much of market-z is "industry beta" vs neutralized residual
    industry_exposure = z_val_mkt - z_val
    score_neutral = (
        base.get("val", 0) * z_val
        + base.get("qual", 0) * z_qual
        + base.get("growth", 0) * z_growth
        + base.get("mom", 0) * z_mom
        + base.get("liq", 0) * z_liq
        + base.get("risk", 0) * z_risk
    )
    score = score_neutral  # ranking still uses neutral alpha
    out["score"] = score
    out["score_neutral"] = score_neutral
    out["z_val"] = z_val
    out["z_val_mkt"] = z_val_mkt
    out["industry_exposure"] = industry_exposure
    out["z_qual"] = z_qual
    out["z_growth"] = z_growth
    out["z_mom"] = z_mom
    out["z_liq"] = z_liq
    out["z_risk"] = z_risk
    out["w_val"] = base.get("val", 0)
    out["w_qual"] = base.get("qual", 0)
    out["w_growth"] = base.get("growth", 0)
    out["w_mom"] = base.get("mom", 0)
    out["w_liq"] = base.get("liq", 0)
    out["w_risk"] = base.get("risk", 0)
    return out


def _score_etf(df: pd.DataFrame) -> pd.DataFrame:
    z_mom = _blend(
        [
            (zscore_series(df["ret_5"]), 0.2),
            (zscore_series(df["ret_20"]), 0.45),
            (zscore_series(df["ret_60"]), 0.35),
        ]
    )
    z_liq = zscore_series(df["avg_amount_20"])
    z_risk = _blend(
        [
            (zscore_series(df["vol_20"], invert=True), 0.5),
            (zscore_series(df["mdd_60"], invert=False), 0.5),
        ]
    )
    # tracking / premium proxies (no IOPV): lower track_err better; |premium| smaller better
    if "track_err_proxy" in df.columns and df["track_err_proxy"].notna().any():
        z_track = zscore_series(df["track_err_proxy"], invert=True)
        w_track = 0.12
    else:
        z_track = pd.Series(0.0, index=df.index)
        w_track = 0.0
    if "premium_proxy" in df.columns and df["premium_proxy"].notna().any():
        z_prem = zscore_series(df["premium_proxy"].abs(), invert=True)
        w_prem = 0.08
    else:
        z_prem = pd.Series(0.0, index=df.index)
        w_prem = 0.0
    remain = 1.0 - w_track - w_prem
    w_mom, w_liq, w_risk = remain * 0.45, remain * 0.35, remain * 0.20
    out = df.copy()
    out["score"] = w_mom * z_mom + w_liq * z_liq + w_risk * z_risk + w_track * z_track + w_prem * z_prem
    out["z_mom"] = z_mom
    out["z_liq"] = z_liq
    out["z_risk"] = z_risk
    out["z_track"] = z_track
    out["z_prem"] = z_prem
    out["w_mom"] = w_mom
    out["w_liq"] = w_liq
    out["w_risk"] = w_risk
    out["w_track"] = w_track
    out["w_prem"] = w_prem
    if "peer_bucket" not in out.columns:
        out["peer_bucket"] = out["name"].map(etf_peer_bucket) if "name" in out.columns else "etf_other"
    peer = out["peer_bucket"].fillna("etf_other")
    mom_metric = (
        pd.to_numeric(out.get("ret_20"), errors="coerce").fillna(0) * 0.25
        + pd.to_numeric(out.get("ret_60"), errors="coerce").fillna(0) * 0.75
    )
    out["peer_pct"] = peer_percentile(mom_metric, peer)
    if "peer_label" not in out.columns and "name" in out.columns:
        out["peer_label"] = out["peer_bucket"].map(lambda x: ETF_PEER_LABELS.get(str(x), "其他ETF"))
    return out


def _score_fund(df: pd.DataFrame) -> pd.DataFrame:
    """Peer-relative fund score: returns ranked within peer_bucket + fee penalty."""
    out = df.copy()
    if "peer_bucket" not in out.columns:
        out["peer_bucket"] = out.get("fund_type", pd.Series(index=out.index)).map(fund_peer_bucket)
    peer = out["peer_bucket"].fillna("other")

    def peer_z(col: str, invert: bool = False) -> pd.Series:
        if col not in out.columns or not out[col].notna().any():
            return pd.Series(0.0, index=out.index)
        return rank_zscore_by_group(out[col], peer, invert=invert)

    z_mom = _blend(
        [
            (peer_z("ret_20"), 0.20),
            (peer_z("ret_60"), 0.30),
            (peer_z("ret_120"), 0.25),
            (peer_z("ret_250"), 0.25),
        ]
    )
    has_down = "downside_vol_60" in out.columns and out["downside_vol_60"].notna().any()
    z_risk = _blend(
        [
            (peer_z("vol_20", invert=True), 0.35),
            (peer_z("mdd_60", invert=False), 0.35),
            (peer_z("downside_vol_60", invert=True), 0.30 if has_down else 0),
        ]
    )
    # Sharpe / Calmar / IR: peer-relative quality of returns
    has_sharpe = "sharpe_60" in out.columns and out["sharpe_60"].notna().any()
    has_calmar = "calmar_250" in out.columns and out["calmar_250"].notna().any()
    has_ir = "ir_60" in out.columns and out["ir_60"].notna().any()
    z_eff = _blend(
        [
            (peer_z("sharpe_60"), 0.40 if has_sharpe else 0),
            (peer_z("calmar_250"), 0.30 if has_calmar else 0),
            (peer_z("ir_60"), 0.30 if has_ir else 0),
        ]
    )
    # style drift: lower better (stability)
    has_drift = "style_drift_120" in out.columns and out["style_drift_120"].notna().any()
    has_tenure = "manager_tenure_y" in out.columns and out["manager_tenure_y"].notna().any()
    has_conc = "holding_conc" in out.columns and out["holding_conc"].notna().any()
    has_shock = "scale_shock" in out.columns and out["scale_shock"].notna().any()
    stable_parts: list[tuple[pd.Series, float]] = []
    if has_drift:
        stable_parts.append((peer_z("style_drift_120", invert=True), 0.40))
    if has_tenure:
        stable_parts.append((peer_z("manager_tenure_y"), 0.30))
    if has_conc:
        # moderate concentration preferred: invert extremes via raw peer_z of conc (higher = more concentrated)
        stable_parts.append((peer_z("holding_conc", invert=True), 0.15))
    if has_shock:
        stable_parts.append((peer_z("scale_shock", invert=True), 0.15))
    z_stable = _blend(stable_parts) if stable_parts else pd.Series(0.0, index=out.index)
    # fee + scale: within-peer lower fee better; mid AUM preferred via mild invert of |log(aum)-median|
    if "m_fee" in out.columns and out["m_fee"].notna().any():
        z_cost = peer_z("m_fee", invert=True)
        w_cost = 0.07
    else:
        z_cost = pd.Series(0.0, index=out.index)
        w_cost = 0.0
    has_aum = "aum_yi" in out.columns and out["aum_yi"].notna().any()
    if has_aum:
        # prefer mid-large scale: higher aum mildly better within peer (capacity / continuity)
        z_scale = peer_z("aum_yi")
        w_scale = 0.05
    else:
        z_scale = pd.Series(0.0, index=out.index)
        w_scale = 0.0
    w_eff = 0.15 if (has_sharpe or has_calmar or has_ir) else 0.0
    w_stable = 0.10 if stable_parts else 0.0
    w_mom = 0.48
    w_risk = 0.17
    # renorm weights to sum ~1
    parts = [
        ("mom", w_mom),
        ("risk", w_risk),
        ("eff", w_eff),
        ("stable", w_stable),
        ("cost", w_cost),
        ("scale", w_scale),
    ]
    s = sum(w for _, w in parts) or 1.0
    w_mom, w_risk, w_eff, w_stable, w_cost, w_scale = (w / s for _, w in parts)
    mom_metric = (
        pd.to_numeric(out.get("ret_20"), errors="coerce").fillna(0) * 0.20
        + pd.to_numeric(out.get("ret_60"), errors="coerce").fillna(0) * 0.30
        + pd.to_numeric(out.get("ret_120"), errors="coerce").fillna(0) * 0.25
        + pd.to_numeric(out.get("ret_250"), errors="coerce").fillna(0) * 0.25
    )
    out["peer_pct"] = peer_percentile(mom_metric, peer)
    out["score"] = (
        w_mom * z_mom
        + w_risk * z_risk
        + w_eff * z_eff
        + w_stable * z_stable
        + w_cost * z_cost
        + w_scale * z_scale
    )
    out["z_mom"] = z_mom
    out["z_risk"] = z_risk
    out["z_eff"] = z_eff
    out["z_stable"] = z_stable
    out["z_cost"] = z_cost
    out["z_scale"] = z_scale
    out["w_mom"] = w_mom
    out["w_risk"] = w_risk
    out["w_eff"] = w_eff
    out["w_stable"] = w_stable
    out["w_cost"] = w_cost
    out["w_scale"] = w_scale
    return out


def _reasons_stock(row: pd.Series) -> tuple[list[str], list[str], list[str]]:
    reasons: list[str] = []
    tags: list[str] = []
    risks: list[str] = []

    if row.get("industry"):
        tags.append(str(row["industry"])[:16])
    if row.get("roe") is not None and float(row["roe"]) >= 12:
        reasons.append(f"ROE {float(row['roe']):.1f}%（质量门槛≥12%）")
        tags.append("质量稳健")
    if row.get("roa") is not None and float(row["roa"]) >= 5:
        reasons.append(f"ROA {float(row['roa']):.1f}%")
    if row.get("dv_ttm") is not None and float(row["dv_ttm"]) >= 2.5:
        reasons.append(f"股息率 {float(row['dv_ttm']):.1f}%")
        tags.append("高股息")
    if row.get("mom_12_1") is not None and float(row["mom_12_1"]) >= 15:
        reasons.append(f"12-1月动量 {float(row['mom_12_1']):.1f}%")
        tags.append("动量强势")
    if row.get("sue") is not None and float(row["sue"]) >= 1.0:
        reasons.append(f"SUE {float(row['sue']):.2f}")
        tags.append("盈余惊喜")
    if row.get("n_income_yoy") is not None and float(row["n_income_yoy"]) >= 15:
        yoy = float(row["n_income_yoy"])
        reasons.append(f"净利同比 {yoy:.1f}%" + ("（极端值按行业排名压缩）" if abs(yoy) > 300 else ""))
        tags.append("盈利成长")
    if row.get("revenue_yoy") is not None and float(row["revenue_yoy"]) >= 10:
        reasons.append(f"营收同比 {float(row['revenue_yoy']):.1f}%")
    if row.get("pe_ttm") is not None and float(row["pe_ttm"]) > 0:
        pe = float(row["pe_ttm"])
        reasons.append(f"PE_TTM {pe:.1f}")
        pe_vs = row.get("pe_vs_ind")
        if pe_vs is not None and not pd.isna(pe_vs):
            vs = float(pe_vs)
            reasons.append(f"相对行业PE中位数 {vs:+.0f}%")
            if vs <= -15:
                tags.append("行业相对低估")
            elif vs >= 30:
                tags.append("行业相对偏贵")
        elif pe < 20:
            tags.append("估值适中")
    roe_vs = row.get("roe_vs_ind")
    if roe_vs is not None and not pd.isna(roe_vs):
        rv = float(roe_vs)
        reasons.append(f"相对行业ROE中位数 {rv:+.1f}pct")
        if rv >= 5:
            tags.append("ROE高于行业")
        elif rv <= -5:
            tags.append("ROE低于行业")
    if row.get("pb") is not None and float(row["pb"]) > 0:
        reasons.append(f"PB {float(row['pb']):.2f}")
        pb_vs = row.get("pb_vs_ind")
        if pb_vs is not None and not pd.isna(pb_vs) and float(pb_vs) <= -15:
            tags.append("PB低于行业")
    if row.get("ep") is not None and float(row["ep"]) > 5:
        reasons.append(f"盈利收益率 EP {float(row['ep']):.1f}%")
        tags.append("盈利收益偏高")
    if row.get("ret_20") is not None and float(row["ret_20"]) > 5:
        reasons.append(f"近20日 {float(row['ret_20']):.1f}%")
        tags.append("短期动量")
    if row.get("ret_60") is not None and float(row["ret_60"]) > 8:
        reasons.append(f"近60日 {float(row['ret_60']):.1f}%")
    if row.get("ret_120") is not None and float(row["ret_120"]) > 10:
        reasons.append(f"近半年 {float(row['ret_120']):.1f}%")
        tags.append("中期趋势")
    if row.get("vol_20") is not None and float(row["vol_20"]) < 22:
        reasons.append(f"20日年化波动 {float(row['vol_20']):.1f}%（偏低）")
        tags.append("低波动")
    if row.get("avg_amount_20") is not None and float(row["avg_amount_20"]) > 80_000_000:
        reasons.append(f"日均成交额 {float(row['avg_amount_20'])/1e8:.2f}亿")
        tags.append("流动性好")
    if row.get("gross_margin") is not None and float(row["gross_margin"]) >= 30:
        reasons.append(f"毛利率 {float(row['gross_margin']):.1f}%")

    risks.extend(_risk_lines(row, asset="stock"))
    if not reasons:
        reasons.append("行业中性多因子综合得分靠前（估值/质量/成长/动量/风险）")
    return list(dict.fromkeys(tags)), reasons, risks


def _reasons_generic(row: pd.Series, asset: str) -> tuple[list[str], list[str], list[str]]:
    reasons: list[str] = []
    tags: list[str] = []
    risks: list[str] = []
    if asset in ("fund", "etf") and row.get("peer_label"):
        tags.append(str(row["peer_label"])[:12])
        pct = row.get("peer_pct")
        if pct is not None and not pd.isna(pct):
            reasons.append(f"同类业绩分位 {float(pct)*100:.0f}%")
            if float(pct) >= 0.8:
                tags.append("同类靠前")
    if row.get("ret_20") is not None:
        reasons.append(f"近20日 {float(row['ret_20']):.1f}%")
        if float(row["ret_20"]) > 3:
            tags.append("动量强势")
    if row.get("ret_60") is not None:
        reasons.append(f"近60日 {float(row['ret_60']):.1f}%")
    if asset == "etf" and row.get("avg_amount_20") is not None:
        reasons.append(f"日均成交额 {float(row['avg_amount_20'])/1e8:.2f}亿")
        tags.append("流动性好")
    if asset == "etf" and row.get("track_err_proxy") is not None and not pd.isna(row.get("track_err_proxy")):
        reasons.append(f"跟踪误差代理 {float(row['track_err_proxy']):.1f}%")
    if asset == "etf" and row.get("premium_proxy") is not None and not pd.isna(row.get("premium_proxy")):
        reasons.append(f"相对MA20 {float(row['premium_proxy']):+.1f}%")
    if asset == "fund":
        if row.get("ret_120") is not None:
            reasons.append(f"近半年 {float(row['ret_120']):.1f}%")
        if row.get("ret_250") is not None:
            reasons.append(f"近1年 {float(row['ret_250']):.1f}%")
        if row.get("m_fee") is not None:
            reasons.append(f"管理费 {float(row['m_fee']):.2f}%")
    risks.extend(_risk_lines(row, asset=asset))
    if not reasons:
        reasons.append("综合因子横截面得分靠前")
    return list(dict.fromkeys(tags)), reasons, risks


def _fmt(v: Any, digits: int = 1, suffix: str = "") -> str:
    if v is None:
        return "—"
    try:
        if pd.isna(v):
            return "—"
        return f"{float(v):.{digits}f}{suffix}"
    except Exception:
        return "—"


def _risk_lines(row: pd.Series, asset: str) -> list[str]:
    """Always emit a readable risk profile, not only extreme alerts."""
    notes: list[str] = []
    vol = row.get("vol_20")
    if vol is not None and not pd.isna(vol):
        v = float(vol)
        band = "偏低" if v < 22 else "中等" if v < 38 else "偏高"
        notes.append(f"波动{band}：20日年化 {v:.1f}%")
    else:
        notes.append("波动：历史窗口不足，未估计")
    mdd = row.get("mdd_60")
    if mdd is not None and not pd.isna(mdd):
        d = float(mdd)
        band = "浅" if d > -8 else "中等" if d > -18 else "深"
        notes.append(f"回撤{band}：近60日最大 {d:.1f}%")
    pe = row.get("pe_ttm")
    if asset == "stock" and pe is not None and not pd.isna(pe):
        pe_f = float(pe)
        if pe_f < 0:
            notes.append("估值风险：PE 为负（当期亏损）")
        elif pe_f > 60:
            notes.append(f"估值风险：PE_TTM {pe_f:.1f} 偏贵")
    debt = row.get("debt_to_asset")
    if asset == "stock" and debt is not None and not pd.isna(debt) and float(debt) > 70:
        notes.append(f"杠杆：资产负债率 {float(debt):.0f}%")
    amt = row.get("avg_amount_20")
    if amt is not None and not pd.isna(amt) and float(amt) < 30_000_000 and asset != "fund":
        notes.append(f"流动性：日均成交额仅 {float(amt)/1e8:.2f} 亿")
    if asset == "fund" and row.get("mdd_60") is None:
        notes.append("净值样本偏短，回撤估计不完整")
    return notes


def _ic_sample_sufficiency(conn: Connection, as_of: date) -> float:
    """0.35–1.0 from distinct factor_ic_daily dates before as_of (horizon=20)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT COUNT(DISTINCT as_of_date) AS n
            FROM factor_ic_daily
            WHERE horizon=20 AND as_of_date < %s
            """,
            (as_of,),
        )
        row = cur.fetchone()
        n = int((row or {}).get("n") or 0)
    return round(min(1.0, max(0.35, n / 60.0)), 3)


def _confidence(
    weights: dict[str, float],
    present: dict[str, bool],
    ic_sufficiency: float | None = None,
) -> tuple[float, float]:
    """Returns (confidence, coverage). confidence ≈ coverage × ic_sample_sufficiency for stocks."""
    keys = [k for k, w in weights.items() if w and w > 0.001]
    if not keys:
        coverage = 0.35
    else:
        hit = sum(1 for k in keys if present.get(k))
        coverage = round(hit / len(keys), 3)
    if ic_sufficiency is None:
        return coverage, coverage
    return round(coverage * ic_sufficiency, 3), coverage


def _upsert_recommendations(
    conn: Connection,
    as_of: date,
    asset_class: str,
    ranked: pd.DataFrame,
    ic_sufficiency: float | None = None,
) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM recommendation_snapshot WHERE as_of_date=%s AND asset_class=%s",
            (as_of, asset_class),
        )
    sql = """
    INSERT INTO recommendation_snapshot
      (as_of_date, asset_class, symbol, name, rank_no, score, score_detail, tags, reasons, risk_notes, model_version)
    VALUES
      (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    """
    rows = []
    for _, r in ranked.iterrows():
        if asset_class == "stock":
            tags, reasons, risks = _reasons_stock(r)
            present = {
                "val": r.get("pe_ttm") is not None and not pd.isna(r.get("pe_ttm")),
                "qual": r.get("roe") is not None and not pd.isna(r.get("roe")),
                "growth": (r.get("n_income_yoy") is not None and not pd.isna(r.get("n_income_yoy")))
                or (r.get("revenue_yoy") is not None and not pd.isna(r.get("revenue_yoy"))),
                "mom": r.get("ret_20") is not None and not pd.isna(r.get("ret_20")),
                "liq": r.get("avg_amount_20") is not None and not pd.isna(r.get("avg_amount_20")),
                "risk": r.get("vol_20") is not None and not pd.isna(r.get("vol_20")),
            }
            weights = {
                "val": float(r.get("w_val") or 0),
                "qual": float(r.get("w_qual") or 0),
                "growth": float(r.get("w_growth") or 0),
                "mom": float(r.get("w_mom") or 0),
                "liq": float(r.get("w_liq") or 0),
                "risk": float(r.get("w_risk") or 0),
            }
            ic_suff = ic_sufficiency if ic_sufficiency is not None else 1.0
            conf, coverage = _confidence(weights, present, ic_sufficiency=ic_suff)
            process = [
                {
                    "dim": "估值",
                    "key": "val",
                    "weight": weights["val"],
                    "z": _jsonable(r.get("z_val")),
                    "contrib": _jsonable(weights["val"] * float(r.get("z_val") or 0)),
                    "inputs": f"行业+市值中性 · PE {_fmt(r.get('pe_ttm'),1)} · PB {_fmt(r.get('pb'),2)} · EP {_fmt(r.get('ep'),1,'%')} · DV {_fmt(r.get('dv_ttm'),1,'%')} · 相对行业 PE/PB/ROE {_fmt(r.get('pe_vs_ind'),0,'%')}/{_fmt(r.get('pb_vs_ind'),0,'%')}/{_fmt(r.get('roe_vs_ind'),1,'pp')}",
                    "present": present["val"],
                    "z_neutral": _jsonable(r.get("z_val")),
                    "z_mkt": _jsonable(r.get("z_val_mkt")),
                    "industry_exposure": _jsonable(r.get("industry_exposure")),
                },
                {
                    "dim": "质量",
                    "key": "qual",
                    "weight": weights["qual"],
                    "z": _jsonable(r.get("z_qual")),
                    "contrib": _jsonable(weights["qual"] * float(r.get("z_qual") or 0)),
                    "inputs": f"申万一级内 · ROE {_fmt(r.get('roe'),1,'%')} · ROA {_fmt(r.get('roa'),1,'%')} · 毛利率 {_fmt(r.get('gross_margin'),1,'%')} · 负债率 {_fmt(r.get('debt_to_asset'),1,'%')}",
                    "present": present["qual"],
                },
                {
                    "dim": "成长",
                    "key": "growth",
                    "weight": weights["growth"],
                    "z": _jsonable(r.get("z_growth")),
                    "contrib": _jsonable(weights["growth"] * float(r.get("z_growth") or 0)),
                    "inputs": f"行业内排名 · 营收同比 {_fmt(r.get('revenue_yoy'),1,'%')} · 净利同比 {_fmt(r.get('n_income_yoy'),1,'%')}",
                    "present": present["growth"],
                },
                {
                    "dim": "动量",
                    "key": "mom",
                    "weight": weights["mom"],
                    "z": _jsonable(r.get("z_mom")),
                    "contrib": _jsonable(weights["mom"] * float(r.get("z_mom") or 0)),
                    "inputs": f"20日 {_fmt(r.get('ret_20'),1,'%')} · 60日 {_fmt(r.get('ret_60'),1,'%')} · 半年 {_fmt(r.get('ret_120'),1,'%')}",
                    "present": present["mom"],
                },
                {
                    "dim": "流动性",
                    "key": "liq",
                    "weight": weights["liq"],
                    "z": _jsonable(r.get("z_liq")),
                    "contrib": _jsonable(weights["liq"] * float(r.get("z_liq") or 0)),
                    "inputs": f"20日均成交额 {_fmt((float(r['avg_amount_20'])/1e8) if r.get('avg_amount_20') is not None and not pd.isna(r.get('avg_amount_20')) else None, 2, '亿')}",
                    "present": present["liq"],
                },
                {
                    "dim": "风险",
                    "key": "risk",
                    "weight": weights["risk"],
                    "z": _jsonable(r.get("z_risk")),
                    "contrib": _jsonable(weights["risk"] * float(r.get("z_risk") or 0)),
                    "inputs": f"年化波动 {_fmt(r.get('vol_20'),1,'%')} · 60日回撤 {_fmt(r.get('mdd_60'),1,'%')}",
                    "present": present["risk"],
                },
            ]
            detail = {
                "model": MODEL_VERSION,
                "confidence": conf,
                "coverage_of_factors": coverage,
                "ic_sample_sufficiency": ic_suff,
                "confidence_formula": "coverage_of_factors × ic_sample_sufficiency",
                "process": process,
                "weights": {
                    "val": _jsonable(r.get("w_val")),
                    "qual": _jsonable(r.get("w_qual")),
                    "growth": _jsonable(r.get("w_growth")),
                    "mom": _jsonable(r.get("w_mom")),
                    "liq": _jsonable(r.get("w_liq")),
                    "risk": _jsonable(r.get("w_risk")),
                },
                "z": {
                    "val": _jsonable(r.get("z_val")),
                    "val_mkt": _jsonable(r.get("z_val_mkt")),
                    "qual": _jsonable(r.get("z_qual")),
                    "growth": _jsonable(r.get("z_growth")),
                    "mom": _jsonable(r.get("z_mom")),
                    "liq": _jsonable(r.get("z_liq")),
                    "risk": _jsonable(r.get("z_risk")),
                },
                "disclose": {
                    "score_neutral": _jsonable(r.get("score_neutral")),
                    "industry_exposure": _jsonable(r.get("industry_exposure")),
                    "z_val_neutral": _jsonable(r.get("z_val")),
                    "z_val_mkt": _jsonable(r.get("z_val_mkt")),
                    "note": "综合排序用行业中性分；行业择时暴露=估值全市场z−行业中性z，避免把行业beta伪装成alpha",
                },
                "raw": {
                    "pe_ttm": _jsonable(r.get("pe_ttm")),
                    "pb": _jsonable(r.get("pb")),
                    "ep": _jsonable(r.get("ep")),
                    "bp": _jsonable(r.get("bp")),
                    "dv_ttm": _jsonable(r.get("dv_ttm")),
                    "pe_vs_ind": _jsonable(r.get("pe_vs_ind")),
                    "pb_vs_ind": _jsonable(r.get("pb_vs_ind")),
                    "roe_vs_ind": _jsonable(r.get("roe_vs_ind")),
                    "roe": _jsonable(r.get("roe")),
                    "roa": _jsonable(r.get("roa")),
                    "debt_to_asset": _jsonable(r.get("debt_to_asset")),
                    "hist_start": _jsonable(r.get("hist_start")),
                    "list_date": _jsonable(r.get("list_date")),
                    "bar_count": _jsonable(r.get("bar_count")),
                    "revenue_yoy": _jsonable(r.get("revenue_yoy")),
                    "n_income_yoy": _jsonable(r.get("n_income_yoy")),
                    "gross_margin": _jsonable(r.get("gross_margin")),
                    "ret_20": _jsonable(r.get("ret_20")),
                    "ret_60": _jsonable(r.get("ret_60")),
                    "ret_120": _jsonable(r.get("ret_120")),
                    "ret_250": _jsonable(r.get("ret_250")),
                    "avg_amount_20": _jsonable(r.get("avg_amount_20")),
                    "vol_20": _jsonable(r.get("vol_20")),
                    "mdd_60": _jsonable(r.get("mdd_60")),
                    "industry": _jsonable(r.get("industry")),
                    "industry_l1": _jsonable(r.get("industry_l1")),
                    "score_neutral": _jsonable(r.get("score_neutral")),
                    "industry_exposure": _jsonable(r.get("industry_exposure")),
                    "z_val_mkt": _jsonable(r.get("z_val_mkt")),
                },
                "method": "rules-v4：估值=行业+市值中性；质量/成长=申万一级；动量/流动/风险=全市场z；权重=滚动ICIR(缺省先验)；综合分=Σ(w×z)；双披露中性分与行业暴露",
                "weight_source": "icir" if any(
                    abs(float(r.get(f"w_{k}") or 0) - float(DEFAULT_DIM_WEIGHTS.get(k, 0))) > 1e-6
                    for k in ("val", "qual", "growth", "mom", "liq", "risk")
                )
                else "prior",
            }
        else:
            tags, reasons, risks = _reasons_generic(r, asset_class)
            if asset_class == "etf":
                weights = {
                    "mom": float(r.get("w_mom") or 0.45),
                    "liq": float(r.get("w_liq") or 0.35),
                    "risk": float(r.get("w_risk") or 0.20),
                    "track": float(r.get("w_track") or 0),
                    "prem": float(r.get("w_prem") or 0),
                }
                present = {
                    "mom": r.get("ret_20") is not None and not pd.isna(r.get("ret_20")),
                    "liq": r.get("avg_amount_20") is not None and not pd.isna(r.get("avg_amount_20")),
                    "risk": r.get("vol_20") is not None and not pd.isna(r.get("vol_20")),
                    "track": r.get("track_err_proxy") is not None and not pd.isna(r.get("track_err_proxy")),
                    "prem": r.get("premium_proxy") is not None and not pd.isna(r.get("premium_proxy")),
                }
                peer_pct = r.get("peer_pct")
                peer_pct_s = f"{float(peer_pct)*100:.0f}%" if peer_pct is not None and not pd.isna(peer_pct) else "—"
                process = [
                    {"dim": "动量", "key": "mom", "weight": weights["mom"], "z": _jsonable(r.get("z_mom")), "contrib": _jsonable(weights["mom"] * float(r.get("z_mom") or 0)), "inputs": f"同类池 {r.get('peer_label') or r.get('peer_bucket') or '—'} · 分位 {peer_pct_s} · 20日 {_fmt(r.get('ret_20'),1,'%')} · 60日 {_fmt(r.get('ret_60'),1,'%')}", "present": present["mom"]},
                    {"dim": "流动性", "key": "liq", "weight": weights["liq"], "z": _jsonable(r.get("z_liq")), "contrib": _jsonable(weights["liq"] * float(r.get("z_liq") or 0)), "inputs": f"日均成交额 {_fmt((float(r['avg_amount_20'])/1e8) if r.get('avg_amount_20') is not None and not pd.isna(r.get('avg_amount_20')) else None, 2, '亿')}", "present": present["liq"]},
                    {"dim": "风险", "key": "risk", "weight": weights["risk"], "z": _jsonable(r.get("z_risk")), "contrib": _jsonable(weights["risk"] * float(r.get("z_risk") or 0)), "inputs": f"波动 {_fmt(r.get('vol_20'),1,'%')} · 回撤 {_fmt(r.get('mdd_60'),1,'%')}", "present": present["risk"]},
                    {"dim": "跟踪", "key": "track", "weight": weights["track"], "z": _jsonable(r.get("z_track")), "contrib": _jsonable(weights["track"] * float(r.get("z_track") or 0)), "inputs": f"跟踪误差代理 {_fmt(r.get('track_err_proxy'),1,'%')}（低更好）", "present": present["track"]},
                    {"dim": "折溢价", "key": "prem", "weight": weights["prem"], "z": _jsonable(r.get("z_prem")), "contrib": _jsonable(weights["prem"] * float(r.get("z_prem") or 0)), "inputs": f"相对MA20 {_fmt(r.get('premium_proxy'),1,'%')}（|偏离|低更好）", "present": present["prem"]},
                ]
            else:
                weights = {
                    "mom": float(r.get("w_mom") or 0.50),
                    "risk": float(r.get("w_risk") or 0.18),
                    "eff": float(r.get("w_eff") or 0),
                    "stable": float(r.get("w_stable") or 0),
                    "cost": float(r.get("w_cost") or 0),
                    "scale": float(r.get("w_scale") or 0),
                }
                present = {
                    "mom": r.get("ret_60") is not None and not pd.isna(r.get("ret_60")),
                    "risk": r.get("vol_20") is not None and not pd.isna(r.get("vol_20")),
                    "eff": (r.get("sharpe_60") is not None and not pd.isna(r.get("sharpe_60")))
                    or (r.get("ir_60") is not None and not pd.isna(r.get("ir_60"))),
                    "stable": (
                        (r.get("style_drift_120") is not None and not pd.isna(r.get("style_drift_120")))
                        or (r.get("manager_tenure_y") is not None and not pd.isna(r.get("manager_tenure_y")))
                        or (r.get("holding_conc") is not None and not pd.isna(r.get("holding_conc")))
                    ),
                    "cost": r.get("m_fee") is not None and not pd.isna(r.get("m_fee")),
                    "scale": r.get("aum_yi") is not None and not pd.isna(r.get("aum_yi")),
                }
                peer_pct = r.get("peer_pct")
                peer_pct_s = f"{float(peer_pct)*100:.0f}%" if peer_pct is not None and not pd.isna(peer_pct) else "—"
                process = [
                    {"dim": "同类业绩", "key": "mom", "weight": weights["mom"], "z": _jsonable(r.get("z_mom")), "contrib": _jsonable(weights["mom"] * float(r.get("z_mom") or 0)), "inputs": f"同类池 {r.get('peer_label') or r.get('peer_bucket') or '—'} · 分位 {peer_pct_s} · 60日 {_fmt(r.get('ret_60'),1,'%')} · 1年 {_fmt(r.get('ret_250'),1,'%')}", "present": present["mom"]},
                    {"dim": "风险", "key": "risk", "weight": weights["risk"], "z": _jsonable(r.get("z_risk")), "contrib": _jsonable(weights["risk"] * float(r.get("z_risk") or 0)), "inputs": f"波动 {_fmt(r.get('vol_20'),1,'%')} · 下行波动 {_fmt(r.get('downside_vol_60'),1,'%')} · 回撤 {_fmt(r.get('mdd_60'),1,'%')}", "present": present["risk"]},
                    {"dim": "性价比", "key": "eff", "weight": weights["eff"], "z": _jsonable(r.get("z_eff")), "contrib": _jsonable(weights["eff"] * float(r.get("z_eff") or 0)), "inputs": f"Sharpe {_fmt(r.get('sharpe_60'),2)} · IR {_fmt(r.get('ir_60'),2)} · Calmar {_fmt(r.get('calmar_250'),2)}", "present": present["eff"]},
                    {"dim": "稳健", "key": "stable", "weight": weights["stable"], "z": _jsonable(r.get("z_stable")), "contrib": _jsonable(weights["stable"] * float(r.get("z_stable") or 0)), "inputs": f"风格漂移 {_fmt(r.get('style_drift_120'),2)} · 任期代理 {_fmt(r.get('manager_tenure_y'),1,'年')} · 集中度 {_fmt(r.get('holding_conc'),2)} · 规模冲击 {_fmt(r.get('scale_shock'),2)}", "present": present["stable"]},
                    {"dim": "费率", "key": "cost", "weight": weights["cost"], "z": _jsonable(r.get("z_cost")), "contrib": _jsonable(weights["cost"] * float(r.get("z_cost") or 0)), "inputs": f"管理费 {_fmt(r.get('m_fee'),2,'%')}（同类内越低越好）", "present": present["cost"]},
                    {"dim": "规模", "key": "scale", "weight": weights["scale"], "z": _jsonable(r.get("z_scale")), "contrib": _jsonable(weights["scale"] * float(r.get("z_scale") or 0)), "inputs": f"净资产 {_fmt(r.get('aum_yi'),2,'亿')}（同类内偏大略优）", "present": present["scale"]},
                ]
            conf, coverage = _confidence(weights, present)
            detail = {
                "model": MODEL_VERSION + ("-fund-peer" if asset_class == "fund" else "-etf"),
                "confidence": conf,
                "coverage_of_factors": coverage,
                "process": process,
                "weights": weights,
                "z": {
                    "mom": _jsonable(r.get("z_mom")),
                    "liq": _jsonable(r.get("z_liq")),
                    "risk": _jsonable(r.get("z_risk")),
                    "cost": _jsonable(r.get("z_cost")),
                    "scale": _jsonable(r.get("z_scale")),
                    "stable": _jsonable(r.get("z_stable")),
                    "track": _jsonable(r.get("z_track")),
                    "prem": _jsonable(r.get("z_prem")),
                },
                "raw": {
                    "ret_20": _jsonable(r.get("ret_20")),
                    "ret_60": _jsonable(r.get("ret_60")),
                    "ret_120": _jsonable(r.get("ret_120")),
                    "ret_250": _jsonable(r.get("ret_250")),
                    "avg_amount_20": _jsonable(r.get("avg_amount_20")),
                    "m_fee": _jsonable(r.get("m_fee")),
                    "fund_type": _jsonable(r.get("fund_type")),
                    "peer_bucket": _jsonable(r.get("peer_bucket")),
                    "peer_label": _jsonable(r.get("peer_label")),
                    "peer_pct": _jsonable(r.get("peer_pct")),
                    "track_err_proxy": _jsonable(r.get("track_err_proxy")),
                    "premium_proxy": _jsonable(r.get("premium_proxy")),
                    "aum_yi": _jsonable(r.get("aum_yi")),
                    "manager_tenure_y": _jsonable(r.get("manager_tenure_y")),
                    "holding_conc": _jsonable(r.get("holding_conc")),
                    "scale_shock": _jsonable(r.get("scale_shock")),
                    "style_drift_120": _jsonable(r.get("style_drift_120")),
                },
            }
        score_f = float(r["score"]) if r.get("score") is not None and not pd.isna(r["score"]) else 0.0
        if score_f != score_f:
            score_f = 0.0
        rows.append(
            (
                as_of,
                asset_class,
                r["symbol"],
                r["name"],
                int(r["rank_no"]),
                score_f,
                json.dumps(_jsonable(detail), ensure_ascii=False),
                json.dumps(_jsonable(tags), ensure_ascii=False),
                json.dumps(_jsonable(reasons), ensure_ascii=False),
                json.dumps(_jsonable(risks), ensure_ascii=False),
                MODEL_VERSION,
            )
        )
    if not rows:
        return 0
    with conn.cursor() as cur:
        cur.executemany(sql, rows)
    return len(rows)


_ITEM_META = ("list_date", "hist_start", "bar_count", "industry_l1")


def _rank_frame(
    items: list[dict[str, Any]],
    score_fn: Callable[..., pd.DataFrame],
    **score_kwargs: Any,
) -> pd.DataFrame:
    if not items:
        return pd.DataFrame()
    flat = []
    for it in items:
        row = {"symbol": it["symbol"], "name": it["name"], **(it.get("factors") or {})}
        for k in _ITEM_META:
            if it.get(k) is not None:
                row[k] = it[k]
        flat.append(row)
    df = pd.DataFrame(flat)
    scored = score_fn(df, **score_kwargs)
    scored = scored.sort_values("score", ascending=False).head(TOP_N).reset_index(drop=True)
    scored["rank_no"] = scored.index + 1
    return scored


def run_analyze_daily(
    conn: Connection,
    job_id: str,
    payload: dict[str, Any] | None = None,
) -> str:
    payload = payload or {}
    limit = payload.get("limit")
    if limit is not None:
        limit = int(limit)
    asset_classes = payload.get("asset_classes") or ["stock", "etf", "fund"]
    as_of = payload.get("as_of_date")
    as_of_d = _as_date(as_of) if as_of else (_latest_trade_date(conn) or date.today())

    _progress(conn, job_id, 12, f"analyze {MODEL_VERSION} as_of={as_of_d}")
    parts: list[str] = [f"as_of={as_of_d}", f"model={MODEL_VERSION}"]

    if "stock" in asset_classes:
        _progress(conn, job_id, 18, "load/score stocks")
        dim_w = load_icir_dim_weights(conn, as_of_d)
        ic_suff = _ic_sample_sufficiency(conn, as_of_d)
        parts.append("weights=" + ",".join(f"{k}:{dim_w[k]:.3f}" for k in ("val", "qual", "growth", "mom", "liq", "risk")))
        parts.append(f"ic_suff={ic_suff:.3f}")
        raw = _load_stock_universe(
            conn, as_of_d, limit, job_id=job_id, progress_base=18, progress_span=30
        )
        _progress(conn, job_id, 50, f"score stocks raw={len(raw)}")
        kept = filter_stocks(raw)
        ranked = _rank_frame(kept, _score_stock, dim_weights=dim_w)
        n = _upsert_recommendations(conn, as_of_d, "stock", ranked, ic_sufficiency=ic_suff)
        parts.append(f"stock={n}/{len(kept)}/{len(raw)}")

    if "etf" in asset_classes:
        _progress(conn, job_id, 55, "load/score etfs")
        raw = _load_etf_universe(conn, as_of_d, limit)
        kept = filter_etfs(raw)
        ranked = _rank_frame(kept, _score_etf)
        n = _upsert_recommendations(conn, as_of_d, "etf", ranked)
        parts.append(f"etf={n}/{len(kept)}/{len(raw)}")

    if "fund" in asset_classes:
        _progress(conn, job_id, 70, "load/score funds")
        raw = _load_fund_universe(conn, as_of_d, limit, job_id=job_id)
        _progress(conn, job_id, 90, f"score funds raw={len(raw)}")
        kept = filter_funds(raw)
        ranked = _rank_frame(kept, _score_fund)
        n = _upsert_recommendations(conn, as_of_d, "fund", ranked)
        parts.append(f"fund={n}/{len(kept)}/{len(raw)}")

    _progress(conn, job_id, 95, "analyze done")
    # L2 optional push (FEISHU_WEBHOOK_URL / SMTP_*)
    try:
        from app.notify import push_recommend_digest

        top_lines: list[str] = []
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT asset_class, rank_no, symbol, name, score
                FROM recommendation_snapshot
                WHERE as_of_date=%s AND rank_no<=5
                ORDER BY asset_class, rank_no
                """,
                (as_of_d,),
            )
            for row in cur.fetchall():
                top_lines.append(
                    f"{row['asset_class']}#{row['rank_no']} {row['symbol']} {row['name']} {float(row['score']):.3f}"
                )
        push_recommend_digest(str(as_of_d), parts, top_lines)
    except Exception:
        pass
    return "ok: " + ", ".join(parts)
