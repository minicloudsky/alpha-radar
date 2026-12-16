"""L8: optional Tushare fallback when TUSHARE_TOKEN is set."""
from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Any

import pandas as pd

log = logging.getLogger(__name__)


def _to_symbol(ts_code: str) -> str:
    # 600519.SH already ok
    s = str(ts_code).strip().upper()
    if "." in s:
        return s
    if s.startswith(("6", "9")):
        return f"{s}.SH"
    return f"{s}.SZ"


class TushareProvider:
    name = "tushare"

    def __init__(self, token: str | None = None) -> None:
        self.token = (token or os.getenv("TUSHARE_TOKEN") or "").strip()

    def enabled(self) -> bool:
        return bool(self.token)

    def _api(self) -> Any:
        if not self.token:
            raise RuntimeError("TUSHARE_TOKEN empty")
        import tushare as ts

        return ts.pro_api(self.token)

    def fetch_daily_basic_batch(self, symbols: list[str], trade_date: str) -> pd.DataFrame:
        """One trade_date valuation cross-section (pe/pb/ps/dv_ttm/mv)."""
        if not self.enabled():
            return pd.DataFrame()
        pro = self._api()
        d = str(trade_date).replace("-", "")[:8]
        try:
            df = pro.daily_basic(
                trade_date=d,
                fields="ts_code,trade_date,pe_ttm,pb,ps_ttm,dv_ttm,total_mv,circ_mv,volume_ratio",
            )
        except Exception as e:
            log.warning("tushare daily_basic %s failed: %s", d, e)
            return pd.DataFrame()
        if df is None or df.empty:
            return pd.DataFrame()
        want = set(symbols) if symbols else None
        rows = []
        for _, r in df.iterrows():
            sym = _to_symbol(r.get("ts_code") or "")
            if want is not None and sym not in want:
                continue
            td = r.get("trade_date")
            try:
                if hasattr(td, "date"):
                    trade_d = td.date() if not isinstance(td, datetime) else td.date()
                else:
                    trade_d = datetime.strptime(str(td)[:8], "%Y%m%d").date()
            except Exception:
                trade_d = datetime.strptime(d, "%Y%m%d").date()
            rows.append(
                {
                    "symbol": sym,
                    "trade_date": trade_d,
                    "pe_ttm": r.get("pe_ttm"),
                    "pb": r.get("pb"),
                    "ps_ttm": r.get("ps_ttm"),
                    "dv_ttm": r.get("dv_ttm"),
                    "total_mv": r.get("total_mv"),
                    "circ_mv": r.get("circ_mv"),
                    "volume_ratio": r.get("volume_ratio"),
                }
            )
        out = pd.DataFrame(rows)
        log.info("tushare daily_basic date=%s rows=%s", d, len(out))
        return out
