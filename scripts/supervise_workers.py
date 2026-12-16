#!/usr/bin/env python3
"""Durable process supervisor for alpha-radar API / sync / analyzer.

- Single instance via fcntl flock (works on macOS)
- Restarts children by owned PID only (never pkill -f)
- Unique Redis consumer names per launch
"""
from __future__ import annotations

import fcntl
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "data" / "logs"
PY = os.environ.get("PY", "/opt/anaconda3/bin/python3.12")
API_BIN = os.environ.get("API_BIN", "/tmp/ar-api")
MYSQL_DSN = os.environ.get(
    "MYSQL_DSN",
    "alpha:alpha_pass@tcp(127.0.0.1:3306)/alpha_radar?parseTime=true&loc=Asia%2FShanghai&charset=utf8mb4",
)
REDIS_ADDR = os.environ.get("REDIS_ADDR", "127.0.0.1:6379")
REDIS_PASSWORD = os.environ.get("REDIS_PASSWORD", "redis123")
API_ADDR = os.environ.get("API_ADDR", "127.0.0.1:8080")

LOCK_PATH = Path("/tmp/ar-supervise-workers.lock")
PID_PATH = Path("/tmp/ar-supervise-workers.pid")

_running = True
_children: dict[str, subprocess.Popen] = {}


def log(msg: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    path = LOG / "supervisor" / "supervise.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def _stop(*_a) -> None:
    global _running
    _running = False
    log("shutdown signal")


def _env_base() -> dict[str, str]:
    env = os.environ.copy()
    for k in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
        env.pop(k, None)
    env["MYSQL_DSN"] = MYSQL_DSN
    env["REDIS_ADDR"] = REDIS_ADDR
    env["REDIS_PASSWORD"] = REDIS_PASSWORD
    env["PYTHONUNBUFFERED"] = "1"
    env["ALPHA_DATA_DIR"] = str(ROOT / "data")
    # Throughput: hist uses in-process HTTP (sina-first); baostock only for short incremental.
    # Effective parallelism ≈ SYNC_REPLICAS * BARS_FETCH_WORKERS.
    env["BARS_FETCH_WORKERS"] = os.environ.get("BARS_FETCH_WORKERS", "8")
    env["BARS_BATCH_SIZE"] = os.environ.get("BARS_BATCH_SIZE", "12")
    env["SYNC_REPLICAS"] = os.environ.get("SYNC_REPLICAS", "3")
    env["HIST_KEEPER_BATCH"] = os.environ.get("HIST_KEEPER_BATCH", "150")
    env["HIST_KEEPER_MAX_PIPELINE"] = os.environ.get("HIST_KEEPER_MAX_PIPELINE", "6")
    env["DEBT_FILL_WORKERS"] = os.environ.get("DEBT_FILL_WORKERS", "10")
    env["DV_TTM_WORKERS"] = os.environ.get("DV_TTM_WORKERS", "8")
    return env


def _spawn(name: str, args: list[str], cwd: Path, log_file: Path, extra_env: dict[str, str] | None = None) -> None:
    old = _children.get(name)
    if old and old.poll() is None:
        return
    if old:
        log(f"restart {name} old_pid={old.pid} rc={old.returncode}")
    log_file.parent.mkdir(parents=True, exist_ok=True)
    env = _env_base()
    if extra_env:
        env.update(extra_env)
    out = log_file.open("a", encoding="utf-8")
    proc = subprocess.Popen(
        args,
        cwd=str(cwd),
        env=env,
        stdout=out,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    _children[name] = proc
    # mirror pid files for compatibility with older scripts
    Path(f"/tmp/ar-{name}.pid").write_text(str(proc.pid), encoding="utf-8")
    log(f"started {name} pid={proc.pid}")


def ensure() -> None:
    if Path(API_BIN).exists():
        _spawn(
            "api",
            [API_BIN],
            ROOT,
            LOG / "api" / "api.log",
            {"API_ADDR": API_ADDR},
        )
    # Multiple sync consumers → multiple Redis jobs in parallel.
    replicas = max(1, min(int(os.environ.get("SYNC_REPLICAS", "3")), 6))
    for i in range(replicas):
        name = "sync" if i == 0 else f"sync{i + 1}"
        _spawn(
            name,
            [PY, "-m", "app.worker"],
            ROOT / "services" / "sync-worker",
            LOG / "sync-worker" / f"worker-{i + 1}.log",
            {"WORKER_NAME": f"sync-{os.getpid()}-r{i + 1}-{int(time.time()) % 100000}"},
        )
    _spawn(
        "analyzer",
        [PY, "-m", "app.worker"],
        ROOT / "services" / "analyzer",
        LOG / "analyzer" / "analyzer.log",
        {
            "PYTHONPATH": str(ROOT / "services" / "analyzer"),
            "WORKER_NAME": f"ana-{os.getpid()}-{int(time.time()) % 100000}",
        },
    )
    # Prefer Vite preview (proxies /api → :8080). Fallback: static dist + CORS to API.
    vite_bin = ROOT / "web" / "node_modules" / ".bin" / "vite"
    web_dist = ROOT / "web" / "dist"
    if vite_bin.exists() and (web_dist / "index.html").exists():
        _spawn(
            "web",
            [str(vite_bin), "preview", "--host", "0.0.0.0", "--port", "3000", "--bypass-lock"],
            ROOT / "web",
            LOG / "web" / "web.log",
            {"PATH": os.environ.get("PATH", "")},
        )
    else:
        _spawn(
            "web",
            [PY, "-m", "http.server", "3000"],
            web_dist if (web_dist / "index.html").exists() else ROOT / "web" / "legacy-public",
            LOG / "web" / "web.log",
            {},
        )
    api_base = (
        f"{API_ADDR.rstrip('/')}/api/v1"
        if API_ADDR.startswith("http")
        else f"http://{API_ADDR}/api/v1"
    )
    # Auto-refill hist gap queue so sync never goes idle while coverage is low.
    _spawn(
        "histkeeper",
        [PY, str(ROOT / "scripts" / "hist_queue_keeper.py")],
        ROOT,
        LOG / "supervisor" / "hist_keeper.log",
        {
            "AR_API_BASE": api_base,
            "SYNC_REPLICAS": os.environ.get("SYNC_REPLICAS", "3"),
            "HIST_KEEPER_BATCH": os.environ.get("HIST_KEEPER_BATCH", "150"),
            "HIST_KEEPER_MAX_PIPELINE": os.environ.get("HIST_KEEPER_MAX_PIPELINE", "6"),
            "REDIS_ADDR": REDIS_ADDR,
            "REDIS_PASSWORD": REDIS_PASSWORD,
        },
    )
    # Keep dv_ttm / debt_fill warm until coverage targets.
    _spawn(
        "covkeeper",
        [PY, str(ROOT / "scripts" / "coverage_keeper.py")],
        ROOT,
        LOG / "supervisor" / "coverage_keeper.log",
        {
            "AR_API_BASE": api_base,
            "COVERAGE_DV_TARGET": os.environ.get("COVERAGE_DV_TARGET", "4500"),
            "COVERAGE_DEBT_TARGET": os.environ.get("COVERAGE_DEBT_TARGET", "5000"),
            "COVERAGE_DV_MAX": os.environ.get("COVERAGE_DV_MAX", "1000"),
            "COVERAGE_DEBT_LIMIT": os.environ.get("COVERAGE_DEBT_LIMIT", "800"),
            "DEBT_FILL_WORKERS": os.environ.get("DEBT_FILL_WORKERS", "10"),
            "DV_TTM_WORKERS": os.environ.get("DV_TTM_WORKERS", "16"),
        },
    )
    # Trading-day EOD / fund_nav / doctor / intraday spot scheduler.
    sched_bin = Path(os.environ.get("SCHEDULER_BIN", "/tmp/ar-scheduler"))
    if not sched_bin.exists():
        alt = Path("/tmp/alpha-radar-scheduler")
        if alt.exists():
            sched_bin = alt
    if sched_bin.exists():
        _spawn(
            "scheduler",
            [str(sched_bin)],
            ROOT,
            LOG / "scheduler" / "scheduler.log",
            {
                "API_BASE": (
                    API_ADDR.rstrip("/")
                    if API_ADDR.startswith("http")
                    else f"http://{API_ADDR}"
                ),
                "SCHEDULER_SPOT_ENABLED": os.environ.get("SCHEDULER_SPOT_ENABLED", "1"),
            },
        )


def shutdown_children() -> None:
    for name, proc in list(_children.items()):
        if proc.poll() is None:
            log(f"stopping {name} pid={proc.pid}")
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    deadline = time.time() + 8
    for name, proc in list(_children.items()):
        while proc.poll() is None and time.time() < deadline:
            time.sleep(0.2)
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            log(f"killed {name} pid={proc.pid}")


def _daemonize() -> None:
    """Detach from launching shell/session so agent/tool cleanup cannot SIGKILL us."""
    if os.environ.get("SUPERVISE_FOREGROUND") == "1":
        return
    if os.fork() > 0:
        os._exit(0)
    os.setsid()
    if os.fork() > 0:
        os._exit(0)
    os.chdir("/")
    fd = os.open(os.devnull, os.O_RDWR)
    os.dup2(fd, 0)
    # keep stdout/stderr for nohup redirect if present; else silence
    if not sys.stdout.isatty():
        pass
    else:
        os.dup2(fd, 1)
        os.dup2(fd, 2)


def main() -> int:
    LOG.mkdir(parents=True, exist_ok=True)
    (LOG / "supervisor").mkdir(parents=True, exist_ok=True)

    # Acquire lock before daemonize so parent can report lock failure.
    lock_fd = open(LOCK_PATH, "w", encoding="utf-8")
    try:
        fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("another supervise_workers is holding the lock; exit", flush=True)
        return 0

    _daemonize()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    # Ignore SIGHUP from dying parents
    signal.signal(signal.SIGHUP, signal.SIG_IGN)

    PID_PATH.write_text(str(os.getpid()), encoding="utf-8")
    try:
        lock_fd.seek(0)
        lock_fd.truncate()
        lock_fd.write(str(os.getpid()))
        lock_fd.flush()
    except Exception:
        pass
    log(f"supervise_workers start pid={os.getpid()} daemon=1")

    try:
        while _running:
            try:
                PID_PATH.write_text(str(os.getpid()), encoding="utf-8")
            except OSError:
                pass
            ensure()
            for name, proc in list(_children.items()):
                rc = proc.poll()
                if rc is not None:
                    log(f"child exited {name} pid={proc.pid} rc={rc}")
                    _children.pop(name, None)
            time.sleep(10)
    finally:
        shutdown_children()
        try:
            PID_PATH.unlink()
        except OSError:
            pass
        try:
            fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)
            lock_fd.close()
        except Exception:
            pass
        log("supervise_workers stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
