from __future__ import annotations

import numpy as np
import pandas as pd

from app.factors.engine import rank_zscore, rank_zscore_by_group, winsorize, zscore_series


def industry_neutral_z(raw: pd.Series, industry: pd.Series, invert: bool = False) -> pd.Series:
    """Within Shenwan L1 percentile → [-1,1]."""
    return rank_zscore_by_group(raw, industry, invert=invert)


def size_residualize(raw: pd.Series, log_mv: pd.Series) -> pd.Series:
    """Cross-sectional residual of winsorized raw vs ln(mcap)."""
    y = winsorize(pd.to_numeric(raw, errors="coerce"))
    x = winsorize(pd.to_numeric(log_mv, errors="coerce"))
    mask = y.notna() & x.notna()
    out = pd.Series(np.nan, index=raw.index, dtype=float)
    if mask.sum() < 30:
        return y
    xv = x[mask].astype(float).values
    yv = y[mask].astype(float).values
    X = np.column_stack([np.ones(len(xv)), xv])
    try:
        beta, *_ = np.linalg.lstsq(X, yv, rcond=None)
        resid = yv - X @ beta
        out.loc[mask] = resid
    except Exception:
        return y
    return out


def industry_size_neutral_z(
    raw: pd.Series,
    industry: pd.Series,
    total_mv: pd.Series | None,
    invert: bool = False,
) -> pd.Series:
    """Industry rank after optional size residualization."""
    s = pd.to_numeric(raw, errors="coerce")
    if total_mv is not None:
        mv = pd.to_numeric(total_mv, errors="coerce")
        log_mv = np.log(mv.where(mv > 0))
        s = size_residualize(s, log_mv)
    if invert:
        s = -s
    return industry_neutral_z(s, industry, invert=False)


def market_z(raw: pd.Series, invert: bool = False) -> pd.Series:
    return zscore_series(raw, invert=invert)


def neutralize(
    raw: pd.Series,
    mode: str,
    industry: pd.Series | None = None,
    total_mv: pd.Series | None = None,
    invert: bool = False,
) -> pd.Series:
    mode = (mode or "none").lower()
    if mode in {"industry", "ind"}:
        if industry is None:
            return rank_zscore(raw, invert=invert)
        return industry_neutral_z(raw, industry, invert=invert)
    if mode in {"industry_size", "ind_size", "industry+size"}:
        if industry is None:
            return market_z(raw, invert=invert)
        return industry_size_neutral_z(raw, industry, total_mv, invert=invert)
    if mode in {"market", "z"}:
        return market_z(raw, invert=invert)
    # none → plain rank
    return rank_zscore(raw, invert=invert)
