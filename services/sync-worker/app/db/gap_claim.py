"""Redis leases so parallel hist jobs claim disjoint gap symbols."""
from __future__ import annotations

import logging
import os
from typing import Iterable

import redis

log = logging.getLogger(__name__)

CLAIM_PREFIX = "ar:hist:claim:"
CLAIM_TTL = int(os.getenv("HIST_CLAIM_TTL_SEC", "7200"))  # 2h


def _redis() -> redis.Redis | None:
    try:
        addr = os.getenv("REDIS_ADDR", "127.0.0.1:6379")
        host, port = addr.rsplit(":", 1)
        r = redis.Redis(
            host=host,
            port=int(port),
            password=os.getenv("REDIS_PASSWORD") or None,
            decode_responses=True,
        )
        r.ping()
        return r
    except Exception:
        log.exception("gap_claim redis unavailable")
        return None


def claim_symbols(candidates: Iterable[str], job_id: str, limit: int) -> list[str]:
    """Claim up to ``limit`` symbols not already leased by other jobs."""
    r = _redis()
    out: list[str] = []
    if r is None:
        return list(candidates)[:limit]
    for sym in candidates:
        if len(out) >= limit:
            break
        key = CLAIM_PREFIX + sym
        try:
            ok = r.set(key, job_id, nx=True, ex=CLAIM_TTL)
            if ok:
                out.append(sym)
        except Exception:
            # if redis flakes, take the symbol anyway
            out.append(sym)
    return out


def release_symbols(symbols: Iterable[str], job_id: str) -> None:
    r = _redis()
    if r is None:
        return
    for sym in symbols:
        key = CLAIM_PREFIX + sym
        try:
            owner = r.get(key)
            if owner == job_id:
                r.delete(key)
        except Exception:
            pass
