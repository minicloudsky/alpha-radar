from __future__ import annotations

import os
import re
from dataclasses import dataclass


def _parse_go_mysql_dsn(dsn: str) -> dict[str, str]:
    """Parse Go mysql DSN: user:pass@tcp(host:port)/db?params"""
    m = re.match(
        r"^(?P<user>[^:]+):(?P<password>[^@]*)@tcp\((?P<host>[^:]+):(?P<port>\d+)\)/(?P<db>[^?]+)",
        dsn,
    )
    if not m:
        raise ValueError(f"unsupported MYSQL_DSN format: {dsn}")
    return m.groupdict()


@dataclass(frozen=True)
class Settings:
    mysql_dsn: str
    redis_addr: str
    redis_password: str
    sync_stream: str
    sync_group: str
    worker_name: str
    block_ms: int

    @property
    def mysql(self) -> dict[str, str | int]:
        parts = _parse_go_mysql_dsn(self.mysql_dsn)
        return {
            "host": parts["host"],
            "port": int(parts["port"]),
            "user": parts["user"],
            "password": parts["password"],
            "database": parts["db"],
            "charset": "utf8mb4",
            "autocommit": True,
        }


def load_settings() -> Settings:
    return Settings(
        mysql_dsn=os.getenv(
            "MYSQL_DSN",
            "alpha:alpha_pass@tcp(127.0.0.1:3306)/alpha_radar?parseTime=true&loc=Asia%2FShanghai&charset=utf8mb4",
        ),
        redis_addr=os.getenv("REDIS_ADDR", "127.0.0.1:6379"),
        redis_password=os.getenv("REDIS_PASSWORD", ""),
        sync_stream=os.getenv("REDIS_SYNC_STREAM", "ar:jobs:sync"),
        sync_group=os.getenv("REDIS_SYNC_GROUP", "sync-workers"),
        worker_name=os.getenv("WORKER_NAME", "sync-worker-1"),
        block_ms=int(os.getenv("REDIS_BLOCK_MS", "5000")),
    )
