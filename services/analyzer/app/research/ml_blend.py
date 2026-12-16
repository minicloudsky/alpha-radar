from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from pymysql.connections import Connection

from app.research.qlib_adapter import DEFAULT_ROOT, load_factor_panel, load_forward_labels

log = logging.getLogger(__name__)

MODEL_DIR = Path(os.getenv("AR_ML_MODEL_DIR", str(DEFAULT_ROOT / "models")))
MODEL_VERSION = "lgb-v1"


def _progress(conn: Connection, job_id: str, pct: int, msg: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sync_job SET progress=%s, message=%s WHERE job_id=%s",
            (pct, msg[:480], job_id),
        )


def _as_date(v: Any) -> date | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return datetime.strptime(str(v)[:10], "%Y-%m-%d").date()


def _time_split(
    dates: list[pd.Timestamp],
    valid_ratio: float = 0.25,
    purge_days: int = 20,
) -> tuple[list[pd.Timestamp], list[pd.Timestamp]]:
    """Strict time-ordered split with purge gap to reduce leakage."""
    dates = sorted(set(dates))
    if len(dates) < 6:
        cut = max(1, len(dates) - 2)
        return dates[:cut], dates[cut:]
    n_valid = max(1, int(len(dates) * valid_ratio))
    valid = dates[-n_valid:]
    train_end = valid[0] - pd.Timedelta(days=purge_days)
    train = [d for d in dates if d < train_end]
    if not train:
        train = dates[: max(1, len(dates) - n_valid - 1)]
        valid = dates[len(train) :]
    return train, valid


def _rank_ic(pred: pd.Series, y: pd.Series) -> float:
    common = pred.dropna().index.intersection(y.dropna().index)
    if len(common) < 30:
        return float("nan")
    return float(pred.loc[common].rank().corr(y.loc[common].rank()))


def run_ml_train(conn: Connection, job_id: str, payload: dict[str, Any] | None = None) -> str:
    """
    Train LightGBM on factor z-panel → forward return.
    Anti-leakage: label is t→t+H; features only as_of=t; time split + purge gap.
    Research only — does not replace rules-v4 by default.
    """
    payload = payload or {}
    horizon = int(payload.get("horizon") or 20)
    start = _as_date(payload.get("start_date"))
    end = _as_date(payload.get("end_date"))
    purge = int(payload.get("purge_days") or horizon)

    _progress(conn, job_id, 10, "ml_train load panel")
    feats = load_factor_panel(conn, start, end)
    if feats.empty or feats.index.get_level_values(0).nunique() < 5:
        return "fail: need factor_value on >=5 dates (run factor_compute history first)"

    dates = feats.index.get_level_values("datetime").unique().tolist()
    labels = load_forward_labels(conn, dates, horizon=horizon)
    if labels.empty or labels.notna().sum() < 100:
        return "fail: insufficient forward labels for training"

    df = feats.copy()
    df["label"] = labels.reindex(df.index)
    df = df.dropna(subset=["label"])
    if len(df) < 200:
        return f"fail: too few labeled rows ({len(df)})"

    feature_cols = [c for c in df.columns if c != "label"]
    dt_index = df.index.get_level_values("datetime")
    train_dates, valid_dates = _time_split(list(dt_index.unique()), purge_days=purge)
    train_mask = dt_index.isin(train_dates)
    valid_mask = dt_index.isin(valid_dates)
    X_train, y_train = df.loc[train_mask, feature_cols], df.loc[train_mask, "label"]
    X_valid, y_valid = df.loc[valid_mask, feature_cols], df.loc[valid_mask, "label"]
    if len(X_train) < 100 or len(X_valid) < 30:
        return f"fail: split too small train={len(X_train)} valid={len(X_valid)}"

    _progress(conn, job_id, 40, f"fitting lgb train={len(X_train)} valid={len(X_valid)}")
    try:
        import lightgbm as lgb
    except ImportError:
        return "fail: lightgbm not installed"

    model = lgb.LGBMRegressor(
        n_estimators=int(payload.get("n_estimators") or 120),
        learning_rate=float(payload.get("learning_rate") or 0.05),
        num_leaves=int(payload.get("num_leaves") or 31),
        subsample=0.8,
        colsample_bytree=0.8,
        random_state=42,
        verbosity=-1,
    )
    model.fit(
        X_train,
        y_train,
        eval_set=[(X_valid, y_valid)],
        callbacks=[lgb.early_stopping(20, verbose=False)],
    )

    pred_tr = pd.Series(model.predict(X_train), index=X_train.index)
    pred_va = pd.Series(model.predict(X_valid), index=X_valid.index)
    ic_tr = _rank_ic(pred_tr, y_train)
    ic_va = _rank_ic(pred_va, y_valid)

    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    model_path = MODEL_DIR / f"{MODEL_VERSION}.txt"
    model.booster_.save_model(str(model_path))
    meta = {
        "model_version": MODEL_VERSION,
        "horizon": horizon,
        "purge_days": purge,
        "feature_cols": feature_cols,
        "train_dates": [str(pd.Timestamp(d).date()) for d in train_dates[:3] + train_dates[-1:]],
        "valid_dates": [str(pd.Timestamp(d).date()) for d in valid_dates],
        "n_train": int(len(X_train)),
        "n_valid": int(len(X_valid)),
        "rank_ic_train": None if ic_tr != ic_tr else round(float(ic_tr), 4),
        "rank_ic_valid": None if ic_va != ic_va else round(float(ic_va), 4),
        "best_iteration": int(getattr(model, "best_iteration_", model.n_estimators) or 0),
        "disclaimer": "research ML blend; purged time-split; not investment advice",
        "trained_at": datetime.now().isoformat(timespec="seconds"),
    }
    (MODEL_DIR / f"{MODEL_VERSION}.meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    # feature importance dump
    imp = sorted(
        zip(feature_cols, model.feature_importances_.tolist()),
        key=lambda x: x[1],
        reverse=True,
    )
    meta["top_features"] = [{"code": c, "gain": int(g)} for c, g in imp[:12]]
    (MODEL_DIR / f"{MODEL_VERSION}.meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    _progress(conn, job_id, 95, f"ml_train done ic_va={meta['rank_ic_valid']}")
    return (
        f"ok: ml_train {MODEL_VERSION} ic_train={meta['rank_ic_train']} "
        f"ic_valid={meta['rank_ic_valid']} path={model_path}"
    )


def _load_model():
    import lightgbm as lgb

    model_path = MODEL_DIR / f"{MODEL_VERSION}.txt"
    meta_path = MODEL_DIR / f"{MODEL_VERSION}.meta.json"
    if not model_path.exists() or not meta_path.exists():
        raise FileNotFoundError(f"missing model at {model_path}; run ml_train first")
    booster = lgb.Booster(model_file=str(model_path))
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    return booster, meta


def run_ml_score(conn: Connection, job_id: str, payload: dict[str, Any] | None = None) -> str:
    """Score latest (or given) factor cross-section with trained LGB; write recommendation_snapshot."""
    payload = payload or {}
    top_n = int(payload.get("top_n") or 40)
    as_of = _as_date(payload.get("as_of_date"))

    _progress(conn, job_id, 15, "ml_score load model")
    try:
        booster, meta = _load_model()
    except Exception as e:
        return f"fail: {e}"

    cols = meta.get("feature_cols") or []
    with conn.cursor() as cur:
        if as_of is None:
            cur.execute("SELECT MAX(as_of_date) AS d FROM factor_value")
            row = cur.fetchone()
            as_of = _as_date(row["d"]) if row else None
        if as_of is None:
            return "fail: no factor_value"
        cur.execute(
            """
            SELECT symbol, factor_code, z_value FROM factor_value WHERE as_of_date=%s
            """,
            (as_of,),
        )
        rows = cur.fetchall()
        cur.execute("SELECT symbol, name FROM instruments WHERE status='L'")
        names = {r["symbol"]: r["name"] for r in cur.fetchall()}

    if not rows:
        return f"fail: no factor_value on {as_of}"

    df = pd.DataFrame(rows)
    wide = df.pivot_table(index="symbol", columns="factor_code", values="z_value", aggfunc="last")
    for c in cols:
        if c not in wide.columns:
            wide[c] = np.nan
    X = wide[cols].astype(float)
    pred = pd.Series(booster.predict(X), index=X.index, name="score")
    ranked = pred.sort_values(ascending=False).head(top_n)

    # write recommendations under model lgb-v1 (research track)
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM recommendation_snapshot WHERE as_of_date=%s AND asset_class=%s AND model_version=%s",
            (as_of, "stock", MODEL_VERSION),
        )
    sql = """
    INSERT INTO recommendation_snapshot
      (as_of_date, asset_class, symbol, name, rank_no, score, score_detail, tags, reasons, risk_notes, model_version)
    VALUES (%s,'stock',%s,%s,%s,%s,%s,%s,%s,%s,%s)
    """
    out_rows = []
    for i, (sym, score) in enumerate(ranked.items(), start=1):
        detail = {
            "model": MODEL_VERSION,
            "method": "LightGBM nonlinear blend on neutralized factor z; purged time-split train",
            "disclaimer": "research track only; not a return forecast or investment advice",
            "confidence": 0.5,
            "raw": {c: (None if pd.isna(X.loc[sym, c]) else float(X.loc[sym, c])) for c in cols[:8]},
            "meta": {
                "rank_ic_valid": meta.get("rank_ic_valid"),
                "horizon": meta.get("horizon"),
            },
            "process": [
                {
                    "dim": "ML合成",
                    "key": "ml",
                    "weight": 1.0,
                    "z": float(score),
                    "contrib": float(score),
                    "inputs": f"LGB predict · valid Rank IC {meta.get('rank_ic_valid')}",
                    "present": True,
                }
            ],
        }
        out_rows.append(
            (
                as_of,
                sym,
                names.get(sym) or sym,
                i,
                float(score),
                json.dumps(detail, ensure_ascii=False),
                json.dumps(["研究轨", "LGB"], ensure_ascii=False),
                json.dumps(["非线性因子合成得分（样本外 IC 见 meta）"], ensure_ascii=False),
                json.dumps(["研究模型，存在过拟合与失效风险"], ensure_ascii=False),
                MODEL_VERSION,
            )
        )
    with conn.cursor() as cur:
        cur.executemany(sql, out_rows)

    _progress(conn, job_id, 95, f"ml_score wrote {len(out_rows)}")
    return f"ok: ml_score {MODEL_VERSION} as_of={as_of} n={len(out_rows)} ic_valid={meta.get('rank_ic_valid')}"
