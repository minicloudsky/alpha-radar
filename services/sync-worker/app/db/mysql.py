from __future__ import annotations

from typing import Any

import pymysql
from pymysql.connections import Connection


def connect(cfg: dict[str, Any]) -> Connection:
    return pymysql.connect(
        host=cfg["host"],
        port=cfg["port"],
        user=cfg["user"],
        password=cfg["password"],
        database=cfg["database"],
        charset=cfg.get("charset", "utf8mb4"),
        autocommit=cfg.get("autocommit", True),
        cursorclass=pymysql.cursors.DictCursor,
    )


def mark_running(conn: Connection, job_id: str, message: str = "running") -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE sync_job
            SET status='running', progress=1, message=%s, started_at=CURRENT_TIMESTAMP(6)
            WHERE job_id=%s
            """,
            (message, job_id),
        )


def mark_progress(conn: Connection, job_id: str, progress: int, message: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE sync_job
            SET progress=%s, message=%s
            WHERE job_id=%s AND status='running'
            """,
            (progress, message, job_id),
        )


def mark_success(conn: Connection, job_id: str, message: str = "success") -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE sync_job
            SET status='success', progress=100, message=%s, finished_at=CURRENT_TIMESTAMP(6)
            WHERE job_id=%s AND status='running'
            """,
            (message, job_id),
        )


def mark_failed(conn: Connection, job_id: str, error: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE sync_job
            SET status='failed', message='failed', error_detail=%s, finished_at=CURRENT_TIMESTAMP(6)
            WHERE job_id=%s AND status IN ('pending','running')
            """,
            (error[:4000], job_id),
        )


def mark_retry_pending(conn: Connection, job_id: str, attempt: int, error: str) -> None:
    """Reset job to pending for stream redelivery after a transient failure."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE sync_job
            SET status='pending', progress=0,
                message=%s, error_detail=%s,
                started_at=NULL, finished_at=NULL
            WHERE job_id=%s AND status IN ('pending','running')
            """,
            (f"retry attempt={attempt}", error[:4000], job_id),
        )


def get_job_status(conn: Connection, job_id: str) -> str | None:
    with conn.cursor() as cur:
        cur.execute("SELECT status FROM sync_job WHERE job_id=%s", (job_id,))
        row = cur.fetchone()
    return row["status"] if row else None


def is_cancelled(conn: Connection, job_id: str) -> bool:
    return get_job_status(conn, job_id) == "cancelled"


class JobCancelled(Exception):
    """Raised when a running job is cancelled via API."""
