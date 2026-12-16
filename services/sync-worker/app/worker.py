from __future__ import annotations

import json
import logging
import signal
import sys
import time
from typing import Any

import redis

from app.config import load_settings
from app.db import JobCancelled, connect, mark_failed, mark_retry_pending, mark_running, mark_success
from app.jobs import handle_job
from app.providers.netutil import clear_proxy_env, disable_requests_trust_env

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
log = logging.getLogger("sync-worker")

_running = True


def _stop(*_args: Any) -> None:
    global _running
    _running = False
    log.info("shutdown signal received")


def _ensure_group(r: redis.Redis, stream: str, group: str) -> None:
    try:
        r.xgroup_create(name=stream, groupname=group, id="0", mkstream=True)
        log.info("created consumer group %s on %s", group, stream)
    except redis.ResponseError as e:
        if "BUSYGROUP" not in str(e):
            raise


def _parse_body(fields: dict[str, Any]) -> dict[str, Any]:
    raw = fields.get("body") or fields.get(b"body")
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    if not raw:
        raise ValueError("missing body field")
    return json.loads(raw)


def main() -> None:
    import os

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    clear_proxy_env()
    disable_requests_trust_env()
    log.info("proxy disabled for data fetch")

    settings = load_settings()
    max_attempts = int(os.getenv("JOB_MAX_ATTEMPTS", "3"))
    dlq_stream = os.getenv("REDIS_SYNC_DLQ", f"{settings.sync_stream}:dlq")
    # Unique consumer name reduces Redis pending collisions across restarts.
    worker_name = settings.worker_name
    if not os.getenv("WORKER_NAME"):
        worker_name = f"{settings.worker_name}-{os.getpid()}"
    elif worker_name.endswith("-1") or worker_name in {"sync-worker", "sync-worker-1"}:
        worker_name = f"{worker_name}-{os.getpid()}"

    host, port = settings.redis_addr.rsplit(":", 1)
    r = redis.Redis(
        host=host,
        port=int(port),
        password=settings.redis_password or None,
        decode_responses=True,
    )
    r.ping()
    _ensure_group(r, settings.sync_stream, settings.sync_group)

    conn = connect(settings.mysql)
    heartbeat = f"/tmp/ar-sync-hb-{os.getpid()}"

    def _beat() -> None:
        try:
            with open(heartbeat, "w", encoding="utf-8") as f:
                f.write(f"{time.time():.0f} {worker_name}\n")
        except OSError:
            pass

    def _fresh_conn():
        nonlocal conn
        try:
            conn.ping(reconnect=True)
            return conn
        except Exception:
            log.warning("mysql reconnect")
            try:
                conn.close()
            except Exception:
                pass
            conn = connect(settings.mysql)
            return conn

    log.info(
        "sync-worker started name=%s stream=%s group=%s pid=%s",
        worker_name,
        settings.sync_stream,
        settings.sync_group,
        os.getpid(),
    )
    _beat()

    def _handle_message(msg_id: str, fields: dict[str, Any]) -> None:
        job_id = None
        try:
            c = _fresh_conn()
            body = _parse_body(fields)
            job_id = body["job_id"]
            job_type = body["job_type"]
            payload = body.get("payload") or {}
            if isinstance(payload, str):
                payload = json.loads(payload)

            # skip already terminal jobs (stale reclaim)
            with c.cursor() as cur:
                cur.execute("SELECT status FROM sync_job WHERE job_id=%s", (job_id,))
                row = cur.fetchone()
            if row and row["status"] in {"success", "failed", "cancelled"}:
                log.info("skip terminal job_id=%s status=%s", job_id, row["status"])
                r.xack(settings.sync_stream, settings.sync_group, msg_id)
                return

            mark_running(c, job_id, f"picked by {worker_name}")
            result = handle_job(c, job_type, payload, job_id)
            mark_success(c, job_id, result)
            r.xack(settings.sync_stream, settings.sync_group, msg_id)
            log.info("acked job_id=%s msg_id=%s", job_id, msg_id)
            _beat()
        except JobCancelled as e:
            log.info("job cancelled job_id=%s msg=%s", job_id, e)
            try:
                r.xack(settings.sync_stream, settings.sync_group, msg_id)
            except Exception:
                log.exception("xack failed msg_id=%s", msg_id)
        except Exception as e:
            log.exception("job failed msg_id=%s", msg_id)
            err = str(e)
            try:
                body = _parse_body(fields)
            except Exception:
                body = {"job_id": job_id, "job_type": "unknown", "payload": {}, "attempt": 1}
            attempt = int(body.get("attempt") or 1)
            if attempt < max_attempts and job_id:
                nxt = attempt + 1
                body["attempt"] = nxt
                try:
                    mark_retry_pending(_fresh_conn(), job_id, nxt, err)
                    r.xadd(settings.sync_stream, {"body": json.dumps(body, ensure_ascii=False)})
                    log.warning("requeued job_id=%s attempt=%s/%s", job_id, nxt, max_attempts)
                except Exception:
                    log.exception("retry requeue failed job_id=%s", job_id)
                    try:
                        mark_failed(_fresh_conn(), job_id, err)
                    except Exception:
                        log.exception("mark_failed failed job_id=%s", job_id)
            else:
                try:
                    r.xadd(
                        dlq_stream,
                        {
                            "body": json.dumps(body, ensure_ascii=False),
                            "error": err[:2000],
                            "failed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                        },
                    )
                    log.error("moved to DLQ job_id=%s stream=%s", job_id, dlq_stream)
                except Exception:
                    log.exception("dlq xadd failed job_id=%s", job_id)
                if job_id:
                    try:
                        mark_failed(_fresh_conn(), job_id, err)
                    except Exception:
                        log.exception("mark_failed failed job_id=%s", job_id)
            try:
                r.xack(settings.sync_stream, settings.sync_group, msg_id)
            except Exception:
                log.exception("xack failed msg_id=%s", msg_id)

    # reclaim stale pending from crashed consumers
    try:
        start_id = "0-0"
        while _running:
            claimed = r.xautoclaim(
                name=settings.sync_stream,
                groupname=settings.sync_group,
                consumername=worker_name,
                min_idle_time=30_000,
                start_id=start_id,
                count=5,
            )
            # redis-py: (next_id, [(id, fields), ...], deleted)
            messages = claimed[1] if isinstance(claimed, (list, tuple)) else []
            if not messages:
                break
            for msg_id, fields in messages:
                if fields:
                    _handle_message(msg_id, fields)
            start_id = claimed[0] if claimed else "0-0"
            if start_id == "0-0":
                break
    except Exception:
        log.exception("xautoclaim failed")

    while _running:
        try:
            _beat()
            resp = r.xreadgroup(
                groupname=settings.sync_group,
                consumername=worker_name,
                streams={settings.sync_stream: ">"},
                count=1,
                block=settings.block_ms,
            )
        except Exception:
            log.exception("xreadgroup failed")
            time.sleep(1)
            continue

        if not resp:
            continue

        for _stream, messages in resp:
            for msg_id, fields in messages:
                _handle_message(msg_id, fields)

    try:
        os.unlink(heartbeat)
    except OSError:
        pass
    try:
        conn.close()
    except Exception:
        pass
    r.close()
    log.info("sync-worker stopped")


if __name__ == "__main__":
    main()
    sys.exit(0)
