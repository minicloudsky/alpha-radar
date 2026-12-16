from __future__ import annotations

from typing import Protocol

import pandas as pd


class MarketProvider(Protocol):
    name: str

    def fetch_instruments(self) -> pd.DataFrame:
        """Columns: symbol, code, name, exchange, asset_type, list_date?, is_st?, status"""

    def fetch_daily_bars(self, symbol: str, start: str, end: str) -> pd.DataFrame:
        """Columns: symbol, trade_date, open, high, low, close, pre_close?, pct_chg?, vol?, amount?, turnover?, adj_factor?"""

    def fetch_daily_basic(self, symbol: str, start: str, end: str) -> pd.DataFrame:
        """Columns: symbol, trade_date, pe_ttm?, pb?, ps_ttm?, dv_ttm?, total_mv?, circ_mv?, volume_ratio?"""
