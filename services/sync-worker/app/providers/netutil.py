from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Iterator


def clear_proxy_env() -> None:
    """Permanently drop proxy-related env vars for this process."""
    for k in list(os.environ):
        if "proxy" in k.lower():
            os.environ.pop(k, None)
    os.environ["NO_PROXY"] = "*"
    os.environ["no_proxy"] = "*"


def disable_requests_trust_env() -> None:
    """Force requests to ignore env/system proxies. Patch once; repeating wraps until recursion blows up."""
    try:
        import requests

        current = requests.sessions.Session.request
        if getattr(current, "_ar_proxy_patched", False):
            return
        _orig = current

        def _request(self, method, url, **kwargs):  # type: ignore[no-untyped-def]
            self.trust_env = False
            kwargs.setdefault("proxies", {"http": None, "https": None})
            return _orig(self, method, url, **kwargs)

        _request._ar_proxy_patched = True  # type: ignore[attr-defined]
        requests.sessions.Session.request = _request  # type: ignore[method-assign]
    except Exception:
        pass


@contextmanager
def without_proxy() -> Iterator[None]:
    """Temporarily drop HTTP(S) proxy env — local proxies often break Eastmoney/Sina."""
    keys = [k for k in os.environ if "proxy" in k.lower()]
    saved = {k: os.environ.pop(k) for k in keys}
    os.environ["NO_PROXY"] = "*"
    os.environ["no_proxy"] = "*"
    try:
        yield
    finally:
        for k in ("NO_PROXY", "no_proxy"):
            if k not in saved:
                os.environ.pop(k, None)
        os.environ.update(saved)
