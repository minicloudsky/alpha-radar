"""Baostock cooldown gate — avoid hammering after blacklist / login failures."""
from __future__ import annotations

import time
from pathlib import Path

COOLDOWN_PATH = Path("/tmp/ar-baostock-cooldown")
DEFAULT_SECONDS = 1800  # 30 minutes


def mark_baostock_bad(reason: str = "", seconds: int = DEFAULT_SECONDS) -> None:
    until = time.time() + max(60, int(seconds))
    try:
        COOLDOWN_PATH.write_text(f"{until:.0f}\n{reason}\n", encoding="utf-8")
    except OSError:
        pass


def baostock_allowed() -> bool:
    try:
        raw = COOLDOWN_PATH.read_text(encoding="utf-8").splitlines()
        until = float(raw[0]) if raw else 0.0
        return time.time() >= until
    except Exception:
        return True


def clear_baostock_cooldown() -> None:
    try:
        COOLDOWN_PATH.unlink()
    except OSError:
        pass
