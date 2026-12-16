from __future__ import annotations

from datetime import date, datetime
from typing import Any

import numpy as np
import pandas as pd
from pymysql.connections import Connection


def _as_date(v: Any) -> date | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return datetime.strptime(str(v)[:10], "%Y-%m-%d").date()


def build_ic_summary(
    conn: Connection,
    horizon: int = 20,
    lookback: int = 120,
    as_of: date | None = None,
) -> dict[str, Any]:
    """Alphalens-style compact JSON: mean IC, ICIR, hit rate, recent series."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT factor_code, as_of_date, rank_ic, sample_n
            FROM factor_ic_daily
            WHERE horizon=%s
            ORDER BY as_of_date DESC
            LIMIT 8000
            """,
            (horizon,),
        )
        rows = cur.fetchall()
        cur.execute(
            "SELECT factor_code, name, category, direction FROM factor_definition WHERE enabled=1"
        )
        defs = {r["factor_code"]: r for r in cur.fetchall()}

    if not rows:
        return {
            "horizon": horizon,
            "lookback": lookback,
            "as_of": str(as_of) if as_of else None,
            "factors": [],
            "alerts": ["no factor_ic_daily rows yet — run factor_compute then factor_ic"],
        }

    df = pd.DataFrame(rows)
    df["as_of_date"] = pd.to_datetime(df["as_of_date"])
    if as_of:
        df = df[df["as_of_date"] <= pd.Timestamp(as_of)]

    factors_out: list[dict[str, Any]] = []
    alerts: list[str] = []
    for code, g in df.groupby("factor_code"):
        g = g.sort_values("as_of_date").tail(lookback)
        ic = pd.to_numeric(g["rank_ic"], errors="coerce").dropna()
        if ic.empty:
            continue
        mu = float(ic.mean())
        sd = float(ic.std()) if len(ic) > 1 else 0.0
        icir = (mu / sd) if sd > 1e-9 else 0.0
        hit = float((ic > 0).mean())
        meta = defs.get(code) or {}
        stale = False
        last = g["as_of_date"].max()
        if as_of and (pd.Timestamp(as_of) - last).days > 14:
            stale = True
            alerts.append(f"{code}: IC stale (last {str(last)[:10]})")
        if abs(mu) < 0.02 and len(ic) >= 10:
            alerts.append(f"{code}: weak |mean IC|={mu:.3f}")
        if icir < 0.3 and len(ic) >= 10 and mu > 0:
            alerts.append(f"{code}: low ICIR={icir:.2f}")
        factors_out.append(
            {
                "factor_code": code,
                "name": meta.get("name") or code,
                "category": meta.get("category"),
                "direction": meta.get("direction"),
                "n": int(len(ic)),
                "mean_ic": round(mu, 4),
                "icir": round(icir, 4),
                "hit_rate": round(hit, 4),
                "last_ic": round(float(ic.iloc[-1]), 4),
                "last_date": str(last.date()) if hasattr(last, "date") else str(last)[:10],
                "stale": stale,
                "series": [
                    {"date": str(d.date()) if hasattr(d, "date") else str(d)[:10], "ic": round(float(v), 4)}
                    for d, v in zip(g["as_of_date"].tail(20), ic.tail(20))
                ],
            }
        )

    factors_out.sort(key=lambda x: abs(x["icir"]), reverse=True)
    return {
        "horizon": horizon,
        "lookback": lookback,
        "as_of": str(as_of) if as_of else (factors_out[0]["last_date"] if factors_out else None),
        "factor_count": len(factors_out),
        "factors": factors_out,
        "alerts": alerts[:20],
    }
