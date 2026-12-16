from __future__ import annotations

from datetime import date
from typing import Any

import numpy as np
import pandas as pd


def _safe_ret(closes: pd.Series, n: int) -> float | None:
    if len(closes) <= n:
        return None
    a = float(closes.iloc[-1])
    b = float(closes.iloc[-(n + 1)])
    if b == 0 or np.isnan(a) or np.isnan(b):
        return None
    return (a / b - 1.0) * 100.0


def _mom_12_1(closes: pd.Series, skip: int = 21, look: int = 252) -> float | None:
    """Classic 12-1 month momentum: return from t-look to t-skip (skip recent month)."""
    need = look + 1
    if len(closes) <= need:
        return None
    a = float(closes.iloc[-(skip + 1)])
    b = float(closes.iloc[-(look + 1)])
    if b == 0 or np.isnan(a) or np.isnan(b):
        return None
    return (a / b - 1.0) * 100.0


def _vol(closes: pd.Series, n: int = 20) -> float | None:
    if len(closes) < n + 1:
        return None
    rets = closes.pct_change().dropna().tail(n)
    if rets.empty:
        return None
    return float(rets.std() * np.sqrt(252) * 100.0)


def _max_drawdown(closes: pd.Series, n: int = 60) -> float | None:
    s = closes.tail(n)
    if len(s) < 5:
        return None
    peak = s.cummax()
    dd = (s / peak - 1.0) * 100.0
    return float(dd.min())


def _avg_amount(amounts: pd.Series, n: int = 20) -> float | None:
    s = amounts.dropna().tail(n)
    if s.empty:
        return None
    return float(s.mean())


def _turnover_avg(turnovers: pd.Series, n: int = 20) -> float | None:
    s = turnovers.dropna().tail(n)
    if s.empty:
        return None
    return float(s.mean())


def compute_stock_factors(
    bars: pd.DataFrame,
    basic: dict[str, Any] | None = None,
    fin: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """bars: trade_date ascending with close/amount/vol[/turnover]."""
    closes = bars["close"].astype(float)
    amounts = bars["amount"].astype(float) if "amount" in bars.columns else pd.Series(dtype=float)
    turnovers = bars["turnover"].astype(float) if "turnover" in bars.columns else pd.Series(dtype=float)
    out: dict[str, Any] = {
        "ret_5": _safe_ret(closes, 5),
        "ret_20": _safe_ret(closes, 20),
        "ret_60": _safe_ret(closes, 60),
        "ret_120": _safe_ret(closes, 120),
        "ret_250": _safe_ret(closes, 250),
        "mom_12_1": _mom_12_1(closes),
        "vol_20": _vol(closes, 20),
        "vol_60": _vol(closes, 60),
        "mdd_60": _max_drawdown(closes, 60),
        "mdd_120": _max_drawdown(closes, 120),
        "avg_amount_20": _avg_amount(amounts, 20),
        "avg_turnover_20": _turnover_avg(turnovers, 20),
        "close": float(closes.iloc[-1]) if len(closes) else None,
        "pe_ttm": None,
        "pb": None,
        "ps_ttm": None,
        "dv_ttm": None,
        "total_mv": None,
        "circ_mv": None,
        "volume_ratio": None,
        "roe": None,
        "roa": None,
        "sue": None,
        "revenue_yoy": None,
        "n_income_yoy": None,
        "gross_margin": None,
        "debt_to_asset": None,
        "industry": None,
    }
    if basic:
        for k in ("pe_ttm", "pb", "ps_ttm", "dv_ttm", "total_mv", "circ_mv", "volume_ratio"):
            if basic.get(k) is not None:
                out[k] = basic.get(k)
    if fin:
        for k in (
            "roe",
            "roa",
            "sue",
            "revenue_yoy",
            "n_income_yoy",
            "gross_margin",
            "debt_to_asset",
            "industry",
            "industry_l1",
            "industry_l2",
        ):
            if fin.get(k) is not None:
                out[k] = fin.get(k)
    # earnings / book / sales yields (higher better)
    try:
        pe = out.get("pe_ttm")
        out["ep"] = (100.0 / float(pe)) if pe is not None and float(pe) > 0 else None
    except Exception:
        out["ep"] = None
    try:
        pb = out.get("pb")
        out["bp"] = (1.0 / float(pb)) if pb is not None and float(pb) > 0 else None
    except Exception:
        out["bp"] = None
    try:
        ps = out.get("ps_ttm")
        out["sp"] = (1.0 / float(ps)) if ps is not None and float(ps) > 0 else None
    except Exception:
        out["sp"] = None
    # DuPont ROA proxy when raw ROA missing: ROE × equity ratio
    if out.get("roa") is None and out.get("roe") is not None and out.get("debt_to_asset") is not None:
        try:
            da = float(out["debt_to_asset"])
            if 0.0 <= da < 100.0:
                out["roa"] = float(out["roe"]) * (1.0 - da / 100.0)
        except Exception:
            pass
    # Soft ROA proxy when only ROE present (assume 40% leverage if debt missing)
    if out.get("roa") is None and out.get("roe") is not None:
        try:
            out["roa"] = float(out["roe"]) * 0.6
        except Exception:
            pass
    # Size factor
    try:
        mv = out.get("total_mv")
        out["ln_mv"] = float(np.log(float(mv))) if mv is not None and float(mv) > 0 else None
    except Exception:
        out["ln_mv"] = None
    return out


def compute_etf_factors(bars: pd.DataFrame) -> dict[str, Any]:
    closes = bars["close"].astype(float)
    amounts = bars["amount"].astype(float) if "amount" in bars.columns else pd.Series(dtype=float)
    # Tracking proxy without IOPV: short-horizon residual noise (lower better).
    track_err = None
    premium_proxy = None
    try:
        if len(closes) >= 40:
            rets = closes.pct_change().dropna()
            # residual vs 20d rolling mean return → std as tracking-error proxy
            mu = rets.rolling(20).mean()
            resid = (rets - mu).dropna().tail(20)
            if len(resid) >= 10:
                track_err = float(resid.std() * np.sqrt(252) * 100.0)
            ma20 = closes.rolling(20).mean().iloc[-1]
            last = float(closes.iloc[-1])
            if ma20 and float(ma20) > 0:
                premium_proxy = (last / float(ma20) - 1.0) * 100.0
    except Exception:
        pass
    return {
        "ret_5": _safe_ret(closes, 5),
        "ret_20": _safe_ret(closes, 20),
        "ret_60": _safe_ret(closes, 60),
        "vol_20": _vol(closes, 20),
        "mdd_60": _max_drawdown(closes, 60),
        "avg_amount_20": _avg_amount(amounts, 20),
        "track_err_proxy": track_err,
        "premium_proxy": premium_proxy,
        "close": float(closes.iloc[-1]) if len(closes) else None,
    }


def _sharpe(closes: pd.Series, n: int = 60, rf_annual: float = 0.02) -> float | None:
    if len(closes) < n + 1:
        return None
    rets = closes.pct_change().dropna().tail(n)
    if len(rets) < 10:
        return None
    mu = float(rets.mean() * 252)
    sig = float(rets.std() * np.sqrt(252))
    if sig <= 1e-12 or np.isnan(sig):
        return None
    return (mu - rf_annual) / sig


def _downside_vol(closes: pd.Series, n: int = 60) -> float | None:
    """Annualized downside deviation (negative returns only), percent."""
    if len(closes) < n + 1:
        return None
    rets = closes.pct_change().dropna().tail(n)
    if len(rets) < 10:
        return None
    neg = rets.clip(upper=0.0)
    # sortino-style second moment
    dd = float(np.sqrt((neg ** 2).mean()) * np.sqrt(252) * 100.0)
    if np.isnan(dd):
        return None
    return dd


def _info_ratio(closes: pd.Series, n: int = 60) -> float | None:
    """IR proxy vs local trend: excess over rolling-mean return / residual vol."""
    if len(closes) < n + 10:
        return None
    rets = closes.pct_change().dropna().tail(n)
    if len(rets) < 20:
        return None
    mu = rets.rolling(20).mean()
    resid = (rets - mu).dropna()
    if len(resid) < 15:
        return None
    te = float(resid.std() * np.sqrt(252))
    if te <= 1e-12 or np.isnan(te):
        return None
    excess = float(rets.mean() * 252)
    return excess / te


def _style_drift(closes: pd.Series, n: int = 120) -> float | None:
    """Style-drift proxy: 1 - corr(early half, late half) of daily returns (higher = more drift)."""
    if len(closes) < n + 1:
        return None
    rets = closes.pct_change().dropna().tail(n)
    if len(rets) < 40:
        return None
    half = len(rets) // 2
    a = rets.iloc[:half].reset_index(drop=True)
    b = rets.iloc[half : half * 2].reset_index(drop=True)
    m = min(len(a), len(b))
    if m < 20:
        return None
    c = float(a.iloc[:m].corr(b.iloc[:m]))
    if c != c:
        return None
    return float(max(0.0, 1.0 - c))


def _calmar(closes: pd.Series, n: int = 250) -> float | None:
    """Annualized-ish return / abs(max drawdown) over window."""
    if len(closes) < min(n, 40) + 1:
        return None
    window = min(n, len(closes) - 1)
    ret = _safe_ret(closes, window)
    mdd = _max_drawdown(closes, window)
    if ret is None or mdd is None:
        return None
    # mdd is negative percent; abs for ratio. Scale ret to annual approx.
    years = max(window / 252.0, 0.25)
    ann = (1.0 + ret / 100.0) ** (1.0 / years) - 1.0
    dd = abs(float(mdd) / 100.0)
    if dd < 1e-6:
        return None
    return float(ann / dd)


def _parse_asset_scale(raw: Any) -> float | None:
    """Parse fund AUM text like '123.45亿' into 亿元 float."""
    if raw is None:
        return None
    s = str(raw).strip().replace(",", "")
    if not s or s in ("nan", "None"):
        return None
    try:
        import re

        m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*(亿|万)?", s)
        if not m:
            return float(s)
        v = float(m.group(1))
        unit = m.group(2) or "亿"
        if unit == "万":
            return v / 10000.0
        return v
    except Exception:
        return None


def _holding_concentration(top_holdings: Any) -> float | None:
    """Proxy: count of holdings tokens; fewer → higher concentration (0-1)."""
    if top_holdings is None:
        return None
    s = str(top_holdings).strip()
    if not s or s in ("nan", "None"):
        return None
    parts = [p for p in s.replace("；", ";").replace("，", ",").replace("|", ",").split(",") if p.strip()]
    if not parts:
        parts = [p for p in s.split(";") if p.strip()]
    n = len(parts)
    if n <= 0:
        return None
    # 1 holding → 1.0 concentrated; 10+ → ~0
    return float(max(0.0, min(1.0, 1.0 - (n - 1) / 10.0)))


def _manager_tenure_years(found_date: Any, as_of: Any = None) -> float | None:
    """Proxy tenure using fund found_date when manager start date unavailable."""
    if found_date is None:
        return None
    try:
        if hasattr(found_date, "year"):
            fd = found_date
        else:
            fd = pd.to_datetime(str(found_date)[:10]).date()
        end = as_of if as_of is not None else date.today()
        if hasattr(end, "date"):
            end = end.date()
        days = (end - fd).days
        if days < 0:
            return None
        return round(days / 365.25, 2)
    except Exception:
        return None


def compute_fund_factors(nav: pd.DataFrame, meta: dict[str, Any] | None = None) -> dict[str, Any]:
    closes = nav["unit_nav"].astype(float)
    out: dict[str, Any] = {
        "ret_20": _safe_ret(closes, 20),
        "ret_60": _safe_ret(closes, 60),
        "ret_120": _safe_ret(closes, 120),
        "ret_250": _safe_ret(closes, 250),
        "vol_20": _vol(closes, 20),
        "mdd_60": _max_drawdown(closes, 60),
        "sharpe_60": _sharpe(closes, 60),
        "calmar_250": _calmar(closes, 250),
        "downside_vol_60": _downside_vol(closes, 60),
        "ir_60": _info_ratio(closes, 60),
        "style_drift_120": _style_drift(closes, 120),
        "unit_nav": float(closes.iloc[-1]) if len(closes) else None,
        "aum_yi": None,
        "manager_tenure_y": None,
        "holding_conc": None,
        "scale_shock": None,
    }
    if meta:
        out["aum_yi"] = _parse_asset_scale(meta.get("asset_scale"))
        out["manager_tenure_y"] = _manager_tenure_years(meta.get("found_date"))
        out["holding_conc"] = _holding_concentration(meta.get("top_holdings"))
        # scale shock proxy: missing history → None; caller may overwrite with 2-point AUM delta
        if meta.get("asset_scale_prev") is not None and out["aum_yi"] is not None:
            prev = _parse_asset_scale(meta.get("asset_scale_prev"))
            if prev and prev > 0:
                out["scale_shock"] = abs(out["aum_yi"] / prev - 1.0)
    return out


def winsorize(s: pd.Series, lower: float = 0.02, upper: float = 0.98) -> pd.Series:
    x = s.astype(float)
    if x.notna().sum() < 5:
        return x
    lo = x.quantile(lower)
    hi = x.quantile(upper)
    return x.clip(lo, hi)


def zscore_series(s: pd.Series, invert: bool = False, winsor: bool = True) -> pd.Series:
    x = s.astype(float)
    if winsor:
        x = winsorize(x)
    mu = x.mean(skipna=True)
    sigma = x.std(skipna=True)
    if sigma is None or sigma == 0 or np.isnan(sigma):
        out = pd.Series(0.0, index=x.index)
    else:
        out = (x - mu) / sigma
    if invert:
        out = -out
    return out.fillna(0.0)


def rank_zscore(s: pd.Series, invert: bool = False) -> pd.Series:
    """Cross-sectional percentile rank mapped to approx z-like [-1,1] then centered."""
    x = s.astype(float)
    if x.notna().sum() < 3:
        return pd.Series(0.0, index=x.index)
    r = x.rank(pct=True, method="average")
    if invert:
        r = 1.0 - r
    # map to roughly standard-ish scale
    out = (r - 0.5) * 2.0
    return out.fillna(0.0)


def rank_zscore_by_group(s: pd.Series, group: pd.Series, invert: bool = False) -> pd.Series:
    """Industry-neutral ranking: percentile within each sector, then map to [-1,1]."""
    out = pd.Series(0.0, index=s.index, dtype=float)
    g = group.fillna("未分类").astype(str)
    for key, idx in g.groupby(g).groups.items():
        part = s.loc[idx]
        if part.notna().sum() < 5:
            # fall back to market-wide rank for tiny industries
            out.loc[idx] = rank_zscore(part, invert=invert)
        else:
            out.loc[idx] = rank_zscore(part, invert=invert)
    return out.fillna(0.0)
