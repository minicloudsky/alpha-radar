from __future__ import annotations

import json
import logging
import os
import re
import signal
import sys
import time
from typing import Any

import pymysql
import redis

from app.backtest.paper import run_paper_backtest
from app.factors.lab import compute_factor_ic, compute_factor_panel
from app.recommend.engine import run_analyze_daily
from app.research.ml_blend import run_ml_score, run_ml_train
from app.research.qlib_adapter import export_qlib_panel
from app.research.promote import run_factor_promote
from app.research.sandbox import run_factor_sandbox

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
log = logging.getLogger("analyzer")

_running = True


def _stop(*_args: Any) -> None:
    global _running
    _running = False


def _parse_go_mysql_dsn(dsn: str) -> dict[str, Any]:
    m = re.match(
        r"^(?P<user>[^:]+):(?P<password>[^@]*)@tcp\((?P<host>[^:]+):(?P<port>\d+)\)/(?P<db>[^?]+)",
        dsn,
    )
    if not m:
        raise ValueError(f"unsupported MYSQL_DSN format: {dsn}")
    parts = m.groupdict()
    return {
        "host": parts["host"],
        "port": int(parts["port"]),
        "user": parts["user"],
        "password": parts["password"],
        "database": parts["db"],
        "charset": "utf8mb4",
        "autocommit": True,
        "cursorclass": pymysql.cursors.DictCursor,
    }


def _ensure_group(r: redis.Redis, stream: str, group: str) -> None:
    try:
        r.xgroup_create(name=stream, groupname=group, id="0", mkstream=True)
    except redis.ResponseError as e:
        if "BUSYGROUP" not in str(e):
            raise


def main() -> None:
    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    mysql_dsn = os.getenv(
        "MYSQL_DSN",
        "alpha:alpha_pass@tcp(127.0.0.1:3306)/alpha_radar?parseTime=true&loc=Asia%2FShanghai&charset=utf8mb4",
    )
    redis_addr = os.getenv("REDIS_ADDR", "127.0.0.1:6379")
    stream = os.getenv("REDIS_ANALYZE_STREAM", "ar:jobs:analyze")
    group = os.getenv("REDIS_ANALYZE_GROUP", "analyze-workers")
    dlq_stream = os.getenv("REDIS_ANALYZE_DLQ", f"{stream}:dlq")
    max_attempts = int(os.getenv("JOB_MAX_ATTEMPTS", "3"))
    worker_name = os.getenv("WORKER_NAME", "analyzer-1")
    block_ms = int(os.getenv("REDIS_BLOCK_MS", "5000"))

    host, port = redis_addr.rsplit(":", 1)
    r = redis.Redis(
        host=host,
        port=int(port),
        password=os.getenv("REDIS_PASSWORD") or None,
        decode_responses=True,
    )
    r.ping()
    _ensure_group(r, stream, group)

    conn = pymysql.connect(**_parse_go_mysql_dsn(mysql_dsn))
    log.info("analyzer started name=%s stream=%s dlq=%s", worker_name, stream, dlq_stream)

    def _handle(msg_id: str, fields: dict[str, Any]) -> None:
        job_id = None
        body: dict[str, Any] = {}
        try:
            body = json.loads(fields["body"])
            job_id = body["job_id"]
            job_type = body.get("job_type", "analyze_daily")
            payload = body.get("payload") or {}
            if isinstance(payload, str):
                payload = json.loads(payload) if payload else {}

            with conn.cursor() as cur:
                cur.execute("SELECT status FROM sync_job WHERE job_id=%s", (job_id,))
                row = cur.fetchone()
            if row and row["status"] in {"success", "failed", "cancelled"}:
                r.xack(stream, group, msg_id)
                return

            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE sync_job
                    SET status='running', progress=5, message=%s, started_at=CURRENT_TIMESTAMP(6),
                        finished_at=NULL, error_detail=NULL
                    WHERE job_id=%s
                    """,
                    (f"analyzer picked {job_type}", job_id),
                )

            if job_type in {"analyze_daily", "analyze"}:
                msg = run_analyze_daily(conn, job_id, payload)
            elif job_type == "factor_compute":
                msg = compute_factor_panel(conn, job_id, payload)
            elif job_type == "factor_ic":
                msg = compute_factor_ic(conn, job_id, payload)
            elif job_type in {"paper_backtest", "backtest"}:
                msg = run_paper_backtest(conn, job_id, payload)
            elif job_type in {"research_export", "qlib_export"}:
                msg = export_qlib_panel(conn, job_id, payload)
            elif job_type == "ml_train":
                msg = run_ml_train(conn, job_id, payload)
            elif job_type == "ml_score":
                msg = run_ml_score(conn, job_id, payload)
            elif job_type in {"factor_sandbox", "research_sandbox"}:
                msg = run_factor_sandbox(conn, job_id, payload)
            elif job_type in {"factor_promote", "sandbox_promote"}:
                msg = run_factor_promote(conn, job_id, payload)
            else:
                raise ValueError(f"unsupported analyze job_type: {job_type}")

            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE sync_job
                    SET status='success', progress=100, message=%s, finished_at=CURRENT_TIMESTAMP(6)
                    WHERE job_id=%s
                    """,
                    (msg[:480], job_id),
                )
            r.xack(stream, group, msg_id)
            log.info("acked analyze job_id=%s msg=%s", job_id, msg)
        except Exception as e:
            log.exception("analyze failed")
            err = str(e)
            attempt = int((body or {}).get("attempt") or 1)
            if attempt < max_attempts and job_id:
                nxt = attempt + 1
                body = dict(body or {})
                body["attempt"] = nxt
                try:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            UPDATE sync_job
                            SET status='pending', progress=0, message=%s, error_detail=%s,
                                started_at=NULL, finished_at=NULL
                            WHERE job_id=%s
                            """,
                            (f"retry attempt={nxt}", err[:4000], job_id),
                        )
                    r.xadd(stream, {"body": json.dumps(body, ensure_ascii=False)})
                    log.warning("requeued analyze job_id=%s attempt=%s/%s", job_id, nxt, max_attempts)
                except Exception:
                    log.exception("analyze retry failed job_id=%s", job_id)
                    if job_id:
                        with conn.cursor() as cur:
                            cur.execute(
                                """
                                UPDATE sync_job
                                SET status='failed', error_detail=%s, finished_at=CURRENT_TIMESTAMP(6)
                                WHERE job_id=%s
                                """,
                                (err[:4000], job_id),
                            )
            else:
                try:
                    r.xadd(
                        dlq_stream,
                        {
                            "body": json.dumps(body or {"job_id": job_id}, ensure_ascii=False),
                            "error": err[:2000],
                            "failed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                        },
                    )
                    log.error("moved analyze job to DLQ job_id=%s", job_id)
                except Exception:
                    log.exception("analyze dlq xadd failed job_id=%s", job_id)
                if job_id:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            UPDATE sync_job
                            SET status='failed', error_detail=%s, finished_at=CURRENT_TIMESTAMP(6)
                            WHERE job_id=%s
                            """,
                            (err[:4000], job_id),
                        )
            r.xack(stream, group, msg_id)

    # reclaim stale pending
    try:
        start_id = "0-0"
        while _running:
            claimed = r.xautoclaim(
                name=stream,
                groupname=group,
                consumername=worker_name,
                min_idle_time=30_000,
                start_id=start_id,
                count=5,
            )
            messages = claimed[1] if isinstance(claimed, (list, tuple)) else []
            if not messages:
                break
            for msg_id, fields in messages:
                if fields:
                    _handle(msg_id, fields)
            start_id = claimed[0] if claimed else "0-0"
            if start_id == "0-0":
                break
    except Exception:
        log.exception("xautoclaim failed")

    while _running:
        resp = r.xreadgroup(
            groupname=group,
            consumername=worker_name,
            streams={stream: ">"},
            count=1,
            block=block_ms,
        )
        if not resp:
            continue
        for _s, messages in resp:
            for msg_id, fields in messages:
                _handle(msg_id, fields)

    conn.close()
    r.close()


if __name__ == "__main__":
    main()
    sys.exit(0)
