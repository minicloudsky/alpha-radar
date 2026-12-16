from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
from pymysql.connections import Connection

log = logging.getLogger(__name__)

DEFAULT_ROOT = Path(os.getenv("AR_RESEARCH_ROOT", "/Users/minicloudsky/codes/alpha-radar/data/research"))


def _as_date(v: Any) -> date | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return datetime.strptime(str(v)[:10], "%Y-%m-%d").date()


def _progress(conn: Connection, job_id: str, pct: int, msg: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sync_job SET progress=%s, message=%s WHERE job_id=%s",
            (pct, msg[:480], job_id),
        )


def load_factor_panel(conn: Connection, start: date | None = None, end: date | None = None) -> pd.DataFrame:
    """Long factor_value → wide panel indexed by (datetime, instrument)."""
    sql = """
    SELECT as_of_date, symbol, factor_code, z_value, raw_value
    FROM factor_value
    WHERE 1=1
    """
    args: list[Any] = []
    if start:
        sql += " AND as_of_date >= %s"
        args.append(start)
    if end:
        sql += " AND as_of_date <= %s"
        args.append(end)
    with conn.cursor() as cur:
        cur.execute(sql, args)
        rows = cur.fetchall()
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    df["as_of_date"] = pd.to_datetime(df["as_of_date"])
    wide = df.pivot_table(
        index=["as_of_date", "symbol"],
        columns="factor_code",
        values="z_value",
        aggfunc="last",
    )
    wide = wide.sort_index()
    wide.index = wide.index.set_names(["datetime", "instrument"])
    return wide


def load_forward_labels(conn: Connection, dates: list, horizon: int = 20) -> pd.Series:
    """Close(t+H)/Close(t)-1 for each (date, symbol) in factor panel dates."""
    if not dates:
        return pd.Series(dtype=float)
    uniq = sorted({pd.Timestamp(d).date() if hasattr(d, "date") else _as_date(d) for d in dates})
    labels: dict[tuple, float] = {}
    with conn.cursor() as cur:
        for d0 in uniq:
            cur.execute(
                """
                SELECT DISTINCT trade_date FROM daily_bars
                WHERE trade_date >= %s ORDER BY trade_date LIMIT %s
                """,
                (d0, horizon + 5),
            )
            cal = [_as_date(r["trade_date"]) for r in cur.fetchall()]
            if not cal or cal[0] != d0:
                cal_s = [str(x) for x in cal]
                if str(d0) not in cal_s:
                    continue
                i0 = cal_s.index(str(d0))
            else:
                i0 = 0
            if i0 + horizon >= len(cal):
                continue
            d1 = cal[i0 + horizon]
            cur.execute(
                """
                SELECT a.symbol, a.close AS c0, b.close AS c1
                FROM daily_bars a
                INNER JOIN daily_bars b ON a.symbol=b.symbol AND b.trade_date=%s
                WHERE a.trade_date=%s
                """,
                (d1, d0),
            )
            for r in cur.fetchall():
                c0, c1 = float(r["c0"]), float(r["c1"])
                if c0:
                    labels[(pd.Timestamp(d0), r["symbol"])] = c1 / c0 - 1.0
    if not labels:
        return pd.Series(dtype=float)
    s = pd.Series(labels)
    s.index = pd.MultiIndex.from_tuples(s.index, names=["datetime", "instrument"])
    return s


class QlibStyleDataset:
    """
    Minimal research-side stand-in for a Qlib dataset handler.
    Does NOT require the qlib package — exports/loads a compatible panel.
    """

    def __init__(self, features: pd.DataFrame, labels: pd.Series | None = None, meta: dict | None = None):
        self.features = features
        self.labels = labels if labels is not None else pd.Series(dtype=float)
        self.meta = meta or {}

    def fetch(self, col_set: str = "feature") -> pd.DataFrame | pd.Series:
        if col_set in {"feature", "features"}:
            return self.features
        if col_set in {"label", "labels"}:
            return self.labels
        raise KeyError(col_set)

    def to_qlib_dump(self, root: Path) -> Path:
        root = Path(root)
        root.mkdir(parents=True, exist_ok=True)
        (root / "calendars").mkdir(exist_ok=True)
        (root / "instruments").mkdir(exist_ok=True)
        (root / "features").mkdir(exist_ok=True)

        dates = sorted({pd.Timestamp(i[0]).strftime("%Y-%m-%d") for i in self.features.index})
        (root / "calendars" / "day.txt").write_text("\n".join(dates) + "\n", encoding="utf-8")

        inst = sorted({i[1] for i in self.features.index})
        lines = []
        for sym in inst:
            sub = self.features.xs(sym, level="instrument")
            if sub.empty:
                continue
            start = pd.Timestamp(sub.index.min()).strftime("%Y-%m-%d")
            end = pd.Timestamp(sub.index.max()).strftime("%Y-%m-%d")
            lines.append(f"{sym}\t{start}\t{end}")
        (root / "instruments" / "all.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

        # Tabular dump (research-friendly; qlib bin converters can wrap later)
        feat_path = root / "features" / "panel.parquet"
        self.features.to_parquet(feat_path)
        if self.labels is not None and not self.labels.empty:
            lab = self.labels.to_frame("label")
            lab.to_parquet(root / "features" / "labels.parquet")
        meta = {
            **self.meta,
            "n_rows": int(len(self.features)),
            "n_instruments": len(inst),
            "n_dates": len(dates),
            "feature_cols": list(self.features.columns),
            "format": "qlib-style-tabular-v1",
            "note": "research bypass dump; not a live trading feed",
        }
        (root / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        # CSV fallback for environments without parquet engines
        self.features.reset_index().to_csv(root / "features" / "panel.csv", index=False)
        return root


def export_qlib_panel(conn: Connection, job_id: str, payload: dict[str, Any] | None = None) -> str:
    payload = payload or {}
    horizon = int(payload.get("horizon") or 20)
    start = _as_date(payload.get("start_date"))
    end = _as_date(payload.get("end_date"))
    out_dir = Path(payload.get("out_dir") or (DEFAULT_ROOT / "qlib_panel"))

    _progress(conn, job_id, 15, "loading factor panel")
    feats = load_factor_panel(conn, start, end)
    if feats.empty:
        return "fail: empty factor_value — run factor_compute across multiple dates first"

    _progress(conn, job_id, 50, f"building labels horizon={horizon}")
    dates = feats.index.get_level_values("datetime").unique().tolist()
    labels = load_forward_labels(conn, dates, horizon=horizon)
    # align
    common = feats.index.intersection(labels.index) if not labels.empty else feats.index[:0]
    aligned_lab = labels.reindex(feats.index)

    ds = QlibStyleDataset(
        feats,
        aligned_lab,
        meta={"horizon": horizon, "start": str(start), "end": str(end), "label_coverage": int(len(common))},
    )
    _progress(conn, job_id, 80, f"writing {out_dir}")
    try:
        root = ds.to_qlib_dump(out_dir)
    except Exception:
        # parquet may need pyarrow; CSV already written inside on success path — fallback
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "features").mkdir(exist_ok=True)
        feats.reset_index().to_csv(out_dir / "features" / "panel.csv", index=False)
        if not aligned_lab.empty:
            aligned_lab.rename("label").reset_index().to_csv(out_dir / "features" / "labels.csv", index=False)
        root = out_dir
        log.exception("parquet export failed; csv written")

    return f"ok: qlib_export path={root} rows={len(feats)} dates={feats.index.get_level_values(0).nunique()} label_hit={int(aligned_lab.notna().sum())}"
