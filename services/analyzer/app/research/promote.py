from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
from pymysql.connections import Connection

from app.factors.lab import seed_factor_definitions
from app.research.qlib_adapter import DEFAULT_ROOT
from app.research.sandbox import SANDBOX_DIR

log = logging.getLogger(__name__)

CATEGORY_TO_DIM = {
    "value": "val",
    "quality": "qual",
    "growth": "growth",
    "mom": "mom",
    "liq": "liq",
    "risk": "risk",
}


def _progress(conn: Connection, job_id: str, pct: int, msg: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sync_job SET progress=%s, message=%s WHERE job_id=%s",
            (pct, msg[:480], job_id),
        )


def _load_latest_sandbox() -> dict[str, Any]:
    path = SANDBOX_DIR / "latest.json"
    if not path.exists():
        alt = Path(os.getenv("AR_RESEARCH_ROOT", str(DEFAULT_ROOT))) / "sandbox" / "latest.json"
        path = alt
    if not path.exists():
        raise FileNotFoundError(f"sandbox latest.json not found under {SANDBOX_DIR}")
    return json.loads(path.read_text(encoding="utf-8"))


def _parse_candidate(name: str) -> tuple[str, str] | None:
    """Return (base_factor_code, transform) for supported recipes."""
    if name.endswith("__rank"):
        return name[: -len("__rank")], "rank"
    if name.endswith("__z"):
        return name[: -len("__z")], "z"
    if name.endswith("__lag1"):
        return name[: -len("__lag1")], "lag1"
    return None


def _base_meta(conn: Connection, base: str) -> dict[str, Any] | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT factor_code, name, category, direction, neutralize
            FROM factor_definition
            WHERE factor_code=%s AND asset_class='stock'
            LIMIT 1
            """,
            (base,),
        )
        row = cur.fetchone()
    return dict(row) if row else None


def _upsert_definition(
    conn: Connection,
    code: str,
    name: str,
    category: str,
    direction: int,
    neutralize: str,
    description: str,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO factor_definition
              (factor_code, name, category, direction, neutralize, asset_class, enabled, description)
            VALUES (%s,%s,%s,%s,%s,'stock',1,%s)
            ON DUPLICATE KEY UPDATE
              name=VALUES(name), category=VALUES(category), direction=VALUES(direction),
              neutralize=VALUES(neutralize), enabled=1, description=VALUES(description)
            """,
            (code, name[:64], category, direction, neutralize, description[:255]),
        )


def _materialize_transform(
    conn: Connection,
    base: str,
    transform: str,
    new_code: str,
    as_of: date | None,
    lookback_dates: int,
) -> int:
    """Copy recent factor_value panels for base, apply transform, write as new_code."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT as_of_date FROM factor_value
            WHERE factor_code=%s
            ORDER BY as_of_date DESC
            LIMIT %s
            """,
            (base, lookback_dates),
        )
        dates = [r["as_of_date"] for r in cur.fetchall()]
    if as_of is not None:
        dates = [d for d in dates if (d if not isinstance(d, datetime) else d.date()) <= as_of] or dates[:1]
    if not dates:
        return 0

    written = 0
    sql = """
    INSERT INTO factor_value (as_of_date, symbol, factor_code, raw_value, z_value, industry_l1)
    VALUES (%s,%s,%s,%s,%s,%s)
    ON DUPLICATE KEY UPDATE
      raw_value=VALUES(raw_value), z_value=VALUES(z_value), industry_l1=VALUES(industry_l1)
    """
    for d in dates:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT symbol, raw_value, z_value, industry_l1
                FROM factor_value
                WHERE as_of_date=%s AND factor_code=%s
                """,
                (d, base),
            )
            rows = cur.fetchall()
        if not rows:
            continue
        df = pd.DataFrame(rows)
        raw = pd.to_numeric(df["raw_value"], errors="coerce")
        if transform == "rank":
            # cross-section rank mapped to [-1,1]-ish
            r = raw.rank(pct=True)
            z = (r - 0.5) * 2.0
            out_raw = r
        elif transform == "z":
            mu, sd = raw.mean(), raw.std()
            z = (raw - mu) / sd if sd and sd == sd and sd > 1e-12 else raw * 0.0
            out_raw = z
        elif transform == "lag1":
            # lag requires prior date — skip materialize here; keep definition only
            continue
        else:
            continue
        batch = []
        for i, row in df.iterrows():
            rv = out_raw.loc[i]
            zv = z.loc[i]
            if pd.isna(rv) and pd.isna(zv):
                continue
            batch.append(
                (
                    d,
                    row["symbol"],
                    new_code,
                    None if pd.isna(rv) else float(rv),
                    None if pd.isna(zv) else float(zv),
                    row.get("industry_l1"),
                )
            )
        if batch:
            with conn.cursor() as cur:
                cur.executemany(sql, batch)
            written += len(batch)
    return written


def run_factor_promote(conn: Connection, job_id: str, payload: dict[str, Any] | None = None) -> str:
    """
    Promote sandbox candidates into factor_definition (+ optional factor_value materialization).

    Payload:
      - candidates: list[str] explicit names (e.g. roe__z)
      - promote_passed: bool — promote all gate_pass from latest.json
      - lookback_dates: int — materialize panels (default 30)
      - as_of_date: optional
    Never auto-enables LLM code; only deterministic transforms.
    """
    payload = payload or {}
    seed_factor_definitions(conn)
    _progress(conn, job_id, 10, "load sandbox latest")
    doc = _load_latest_sandbox()

    names: list[str] = []
    if payload.get("candidates"):
        names = [str(x) for x in payload["candidates"]]
    elif payload.get("promote_passed"):
        names = [str(x["candidate"]) for x in (doc.get("passed") or []) if x.get("candidate")]
    else:
        # default: promote passed if any, else top-3 by |icir|
        passed = doc.get("passed") or []
        if passed:
            names = [str(x["candidate"]) for x in passed[:10]]
        else:
            names = [str(x["candidate"]) for x in (doc.get("top") or [])[:3]]

    if not names:
        return "fail: no candidates to promote"

    lookback = int(payload.get("lookback_dates") or 30)
    as_of = None
    if payload.get("as_of_date"):
        as_of = datetime.strptime(str(payload["as_of_date"])[:10], "%Y-%m-%d").date()

    promoted = []
    skipped = []
    rows_written = 0
    for i, name in enumerate(names):
        parsed = _parse_candidate(name)
        if not parsed:
            skipped.append({"candidate": name, "reason": "unsupported transform"})
            continue
        base, transform = parsed
        meta = _base_meta(conn, base)
        if not meta:
            skipped.append({"candidate": name, "reason": f"base {base} missing"})
            continue
        new_code = f"sbx_{base}_{transform}"[:32]
        desc = f"sandbox promote of {name}; base={base}; transform={transform}"
        _upsert_definition(
            conn,
            new_code,
            f"沙箱:{meta.get('name') or base}/{transform}",
            meta.get("category") or "mom",
            int(meta.get("direction") or 1),
            meta.get("neutralize") or "market",
            desc,
        )
        n = _materialize_transform(conn, base, transform, new_code, as_of, lookback)
        rows_written += n
        promoted.append({"candidate": name, "factor_code": new_code, "rows": n})
        _progress(conn, job_id, min(90, 20 + i * 5), f"promoted {new_code} rows={n}")

    audit = {
        "promoted_at": datetime.now().isoformat(timespec="seconds"),
        "promoted": promoted,
        "skipped": skipped,
        "source": "sandbox/latest.json",
    }
    SANDBOX_DIR.mkdir(parents=True, exist_ok=True)
    (SANDBOX_DIR / "last_promote.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    _progress(conn, job_id, 100, f"promoted={len(promoted)}")
    return f"ok: factor_promote n={len(promoted)} skipped={len(skipped)} value_rows={rows_written}"
