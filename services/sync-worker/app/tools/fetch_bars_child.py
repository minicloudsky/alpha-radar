"""Child process: daily bars fetch (optional baostock → akshare fallbacks).

Isolated so hangs/segfaults cannot take down the sync-worker parent.

Usage (single):
  python -m app.tools.fetch_bars_child SYMBOL START END OUT_PATH

Usage (batch — one login / one process for many symbols):
  python -m app.tools.fetch_bars_child --batch WORK.json OUT.pkl
  WORK.json = [{"symbol":"...","start":"...","end":"..."}, ...]
  OUT.pkl   = {"results": {symbol: {"df":..., "error":...}}, "error": None}
"""
from __future__ import annotations

import json
import pickle
import sys
from pathlib import Path


def _fetch_one(p, symbol: str, start: str, end: str, *, try_baostock: bool):
    err = None
    df = None
    if try_baostock:
        try:
            df = p._bars_baostock_with_session(symbol, start, end)
        except Exception as e:
            err = f"baostock:{e}"
            df = None
    if df is None or getattr(df, "empty", True):
        try:
            df = p.fetch_daily_bars(symbol, start, end)
            if df is not None and not getattr(df, "empty", True):
                err = None
        except Exception as e2:
            prefix = f"{err} | " if err else ""
            err = f"{prefix}fallback:{e2}"
            df = None
    return df, err


def main() -> int:
    # Batch mode
    if len(sys.argv) == 4 and sys.argv[1] == "--batch":
        work_path, out = sys.argv[2], sys.argv[3]
        try:
            from app.providers.baostock_gate import baostock_allowed, mark_baostock_bad
            from app.providers.netutil import clear_proxy_env, disable_requests_trust_env
            from app.providers.akshare_provider import AkshareProvider

            clear_proxy_env()
            disable_requests_trust_env()
            work = json.loads(Path(work_path).read_text(encoding="utf-8"))
            p = AkshareProvider()
            try_bs = baostock_allowed()
            bs_session = False
            if try_bs:
                import baostock as bs

                lg = bs.login()
                if lg.error_code != "0":
                    msg = lg.error_msg or "login failed"
                    if "黑名单" in str(msg) or "login failed" in str(msg).lower():
                        mark_baostock_bad(str(msg))
                    try_bs = False
                else:
                    bs_session = True
            results: dict = {}
            try:
                for item in work:
                    symbol = item["symbol"]
                    start = item["start"]
                    end = item["end"]
                    df, err = _fetch_one(p, symbol, start, end, try_baostock=try_bs)
                    results[symbol] = {"df": df, "error": err}
            finally:
                if bs_session:
                    try:
                        import baostock as bs

                        bs.logout()
                    except Exception:
                        pass
            Path(out).write_bytes(pickle.dumps({"error": None, "results": results}))
            ok = any(
                v.get("df") is not None and not getattr(v.get("df"), "empty", True)
                for v in results.values()
            )
            return 0 if ok else 1
        except Exception as e:
            Path(out).write_bytes(pickle.dumps({"error": str(e), "results": {}}))
            return 1

    if len(sys.argv) != 5:
        print(
            "usage: fetch_bars_child SYMBOL START END OUT_PATH\n"
            "       fetch_bars_child --batch WORK.json OUT.pkl",
            file=sys.stderr,
        )
        return 2
    symbol, start, end, out = sys.argv[1:5]
    err = None
    df = None
    try:
        from app.providers.baostock_gate import baostock_allowed, mark_baostock_bad
        from app.providers.netutil import clear_proxy_env, disable_requests_trust_env
        from app.providers.akshare_provider import AkshareProvider

        clear_proxy_env()
        disable_requests_trust_env()
        p = AkshareProvider()

        try_bs = False
        if baostock_allowed():
            import baostock as bs

            lg = bs.login()
            if lg.error_code != "0":
                err = f"baostock login failed: {lg.error_msg}"
                if "黑名单" in str(lg.error_msg) or "login failed" in str(lg.error_msg).lower():
                    mark_baostock_bad(str(lg.error_msg))
            else:
                try_bs = True
                try:
                    df = p._bars_baostock_with_session(symbol, start, end)
                finally:
                    bs.logout()
        else:
            err = "baostock:cooldown"

        if df is None or getattr(df, "empty", True):
            try:
                df = p.fetch_daily_bars(symbol, start, end)
                if df is not None and not getattr(df, "empty", True):
                    err = None
            except Exception as e2:
                prefix = f"{err} | " if err else ""
                err = f"{prefix}fallback:{e2}"
                df = None
    except Exception as e:
        Path(out).write_bytes(pickle.dumps({"error": str(e), "df": None}))
        return 1
    Path(out).write_bytes(pickle.dumps({"error": err, "df": df}))
    return 0 if df is not None and not getattr(df, "empty", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
