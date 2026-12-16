from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from pymysql.connections import Connection

from app.research.qlib_adapter import DEFAULT_ROOT, load_factor_panel, load_forward_labels

log = logging.getLogger(__name__)

SANDBOX_DIR = Path(os.getenv("AR_SANDBOX_DIR", str(DEFAULT_ROOT / "sandbox")))


def _progress(conn: Connection, job_id: str, pct: int, msg: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sync_job SET progress=%s, message=%s WHERE job_id=%s",
            (pct, msg[:480], job_id),
        )


def _rank_ic_by_date(factor: pd.Series, label: pd.Series) -> pd.Series:
    """Daily Rank IC between factor and label (both MultiIndex datetime, instrument)."""
    df = pd.concat([factor.rename("f"), label.rename("y")], axis=1).dropna()
    if df.empty:
        return pd.Series(dtype=float)
    out = {}
    for dt, g in df.groupby(level=0):
        if len(g) < 50:
            continue
        ic = g["f"].rank().corr(g["y"].rank())
        if ic == ic:
            out[dt] = float(ic)
    return pd.Series(out).sort_index()


def _cs_rank(s: pd.Series) -> pd.Series:
    return s.groupby(level=0).rank(pct=True)


def _cs_z(s: pd.Series) -> pd.Series:
    def _z(x: pd.Series) -> pd.Series:
        mu, sd = x.mean(), x.std()
        if sd is None or sd == 0 or sd != sd:
            return x * 0.0
        return (x - mu) / sd

    return s.groupby(level=0).transform(_z)


def generate_candidates(panel: pd.DataFrame) -> dict[str, pd.Series]:
    """
    RD-Agent-style *stub*: deterministic transform search only (no LLM, no code exec).
    Candidates stay in sandbox until human promotion.
    """
    cands: dict[str, pd.Series] = {}
    cols = list(panel.columns)
    for c in cols:
        s = panel[c].astype(float)
        cands[f"{c}__rank"] = _cs_rank(s)
        cands[f"{c}__z"] = _cs_z(s)
        # lag within instrument
        try:
            cands[f"{c}__lag1"] = s.groupby(level="instrument").shift(1)
        except Exception:
            pass
    # pairwise diffs for a small subset (avoid combinatorial explosion)
    base = [c for c in cols if c in {"ep", "bp", "roe", "ret_20", "ret_60", "vol_20"}]
    for i, a in enumerate(base):
        for b in base[i + 1 :]:
            cands[f"{a}_minus_{b}"] = panel[a].astype(float) - panel[b].astype(float)
            cands[f"{a}_div_{b}"] = panel[a].astype(float) / panel[b].astype(float).replace(0, np.nan)
    return cands


def run_factor_sandbox(conn: Connection, job_id: str, payload: dict[str, Any] | None = None) -> str:
    """
    Research sandbox: expand transforms → Rank IC gate → write candidates JSON.
    Never auto-writes into factor_definition / production scoring.
    """
    payload = payload or {}
    horizon = int(payload.get("horizon") or 20)
    min_ic = float(payload.get("min_mean_ic") or 0.02)
    min_icir = float(payload.get("min_icir") or 0.3)
    min_n = int(payload.get("min_days") or 5)

    _progress(conn, job_id, 10, "sandbox load panel")
    panel = load_factor_panel(conn)
    if panel.empty or panel.index.get_level_values(0).nunique() < min_n:
        return "fail: need multi-date factor_value for sandbox"

    dates = panel.index.get_level_values("datetime").unique().tolist()
    labels = load_forward_labels(conn, dates, horizon=horizon)
    if labels.empty:
        return "fail: no forward labels"

    _progress(conn, job_id, 35, "generating transform candidates")
    cands = generate_candidates(panel)
    results = []
    passed = []

    for i, (name, series) in enumerate(cands.items()):
        ic_s = _rank_ic_by_date(series, labels)
        if len(ic_s) < min_n:
            continue
        mu = float(ic_s.mean())
        sd = float(ic_s.std()) if len(ic_s) > 1 else 0.0
        icir = (mu / sd) if sd > 1e-9 else 0.0
        hit = float((ic_s > 0).mean())
        row = {
            "candidate": name,
            "n_days": int(len(ic_s)),
            "mean_ic": round(mu, 4),
            "icir": round(icir, 4),
            "hit_rate": round(hit, 4),
            "gate_pass": bool(abs(mu) >= min_ic and abs(icir) >= min_icir and len(ic_s) >= min_n),
        }
        results.append(row)
        if row["gate_pass"]:
            passed.append(row)
        if (i + 1) % 20 == 0:
            _progress(conn, job_id, min(85, 35 + i // 2), f"sandbox evaluated {i+1}/{len(cands)}")

    results.sort(key=lambda x: abs(x["icir"]), reverse=True)
    SANDBOX_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "horizon": horizon,
        "gates": {"min_mean_ic": min_ic, "min_icir": min_icir, "min_days": min_n},
        "n_candidates": len(results),
        "n_passed": len(passed),
        "passed": passed[:50],
        "top": results[:40],
        "disclaimer": "sandbox only — candidates are NOT promoted to production scoring",
        "policy": "no LLM code-exec; deterministic transforms; human review required",
    }
    path = SANDBOX_DIR / f"candidates_{stamp}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    (SANDBOX_DIR / "latest.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    _progress(conn, job_id, 95, f"sandbox passed={len(passed)}")
    return f"ok: factor_sandbox candidates={len(results)} passed={len(passed)} path={path}"
