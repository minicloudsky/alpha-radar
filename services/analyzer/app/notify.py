"""L2: optional Feishu / email push after recommend or doctor alerts."""
from __future__ import annotations

import json
import logging
import os
import smtplib
import urllib.error
import urllib.request
from email.message import EmailMessage
from typing import Any

log = logging.getLogger(__name__)


def _feishu_webhook() -> str:
    return (os.getenv("FEISHU_WEBHOOK_URL") or os.getenv("LARK_WEBHOOK_URL") or "").strip()


def _smtp_cfg() -> dict[str, str]:
    return {
        "host": os.getenv("SMTP_HOST", "").strip(),
        "port": os.getenv("SMTP_PORT", "587").strip(),
        "user": os.getenv("SMTP_USER", "").strip(),
        "password": os.getenv("SMTP_PASSWORD", "").strip(),
        "from": os.getenv("SMTP_FROM", "").strip() or os.getenv("SMTP_USER", "").strip(),
        "to": os.getenv("SMTP_TO", "").strip(),
    }


def push_text(title: str, body: str, *, level: str = "info") -> dict[str, Any]:
    """Best-effort push; never raises to callers."""
    result: dict[str, Any] = {"feishu": None, "email": None}
    text = f"{title}\n\n{body}".strip()
    wh = _feishu_webhook()
    if wh:
        try:
            payload = {
                "msg_type": "text",
                "content": {"text": f"[{level}] Alpha Radar\n{text}"[:4000]},
            }
            req = urllib.request.Request(
                wh,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                result["feishu"] = f"ok:{resp.status}"
        except Exception as e:
            log.warning("feishu push failed: %s", e)
            result["feishu"] = f"err:{e}"
    cfg = _smtp_cfg()
    if cfg["host"] and cfg["to"]:
        try:
            msg = EmailMessage()
            msg["Subject"] = f"[Alpha Radar] {title}"
            msg["From"] = cfg["from"] or "alpha-radar@localhost"
            msg["To"] = cfg["to"]
            msg.set_content(text[:8000])
            port = int(cfg["port"] or 587)
            with smtplib.SMTP(cfg["host"], port, timeout=12) as s:
                s.ehlo()
                try:
                    s.starttls()
                except Exception:
                    pass
                if cfg["user"] and cfg["password"]:
                    s.login(cfg["user"], cfg["password"])
                s.send_message(msg)
            result["email"] = "ok"
        except Exception as e:
            log.warning("email push failed: %s", e)
            result["email"] = f"err:{e}"
    if result["feishu"] is None and result["email"] is None:
        result["skipped"] = "no FEISHU_WEBHOOK_URL / SMTP configured"
    return result


def push_recommend_digest(as_of: str, parts: list[str], top_lines: list[str] | None = None) -> dict[str, Any]:
    body = f"as_of={as_of}\n" + "\n".join(parts)
    if top_lines:
        body += "\n\nTop:\n" + "\n".join(top_lines[:15])
    return push_text("推荐日更", body, level="info")


def push_doctor_alert(level: str, warnings: list[str]) -> dict[str, Any]:
    if level in ("green", "ok", "") and not warnings:
        return {"skipped": "healthy"}
    body = f"level={level}\n" + "\n".join(f"- {w}" for w in (warnings or [])[:20])
    return push_text("体检告警", body, level="warn" if level != "green" else "info")
