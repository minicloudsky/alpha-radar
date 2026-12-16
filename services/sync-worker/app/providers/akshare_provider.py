from __future__ import annotations

import logging
import re
from datetime import date, datetime

import pandas as pd

from app.providers.netutil import without_proxy

log = logging.getLogger(__name__)


def _to_symbol(code: str) -> str:
    code = str(code).zfill(6)
    # ETF/LOF: 15/16 -> SZ; 50/51/56/58/588 -> SH; stocks 6/9 SH, 0/3 SZ
    if code.startswith(("5", "6", "9")):
        return f"{code}.SH"
    return f"{code}.SZ"


def _exchange(symbol: str) -> str:
    return "SH" if symbol.endswith(".SH") else "SZ"


def _code_of(symbol: str) -> str:
    return symbol.split(".")[0]


def _sina_code(symbol: str) -> str:
    code = _code_of(symbol)
    prefix = "sh" if symbol.endswith(".SH") else "sz"
    return f"{prefix}{code}"


def _is_st(name: str) -> int:
    n = name or ""
    return 1 if ("ST" in n.upper() or "st" in n) else 0


def _parse_sina_etf_code(raw: str) -> str | None:
    # e.g. sz159998 / sh510300
    m = re.fullmatch(r"(sh|sz)(\d{6})", str(raw).lower())
    if not m:
        return None
    market, code = m.group(1), m.group(2)
    return f"{code}.{'SH' if market == 'sh' else 'SZ'}"


class AkshareProvider:
    name = "akshare"

    def fetch_instruments(self) -> pd.DataFrame:
        import akshare as ak

        with without_proxy():
            df = ak.stock_info_a_code_name()
        rows = []
        seen: set[str] = set()
        for _, r in df.iterrows():
            code = str(r["code"]).zfill(6)
            name = str(r["name"]).replace(" ", "")
            symbol = _to_symbol(code)
            seen.add(symbol)
            rows.append(
                {
                    "symbol": symbol,
                    "code": code,
                    "name": name,
                    "exchange": _exchange(symbol),
                    "asset_type": "stock",
                    "industry": None,
                    "list_date": None,
                    "delist_date": None,
                    "is_st": _is_st(name),
                    "status": "L",
                }
            )
        # Beijing Stock Exchange (北交所) — include list_date; keep .SH suffix for legacy symbols.
        try:
            with without_proxy():
                bj = ak.stock_info_bj_name_code()
            if bj is not None and not bj.empty:
                for _, r in bj.iterrows():
                    code = str(r.get("证券代码") or "").zfill(6)
                    if not code.isdigit():
                        continue
                    name = str(r.get("证券简称") or "").replace(" ", "")
                    symbol = f"{code}.SH"
                    ld = pd.to_datetime(r.get("上市日期"), errors="coerce")
                    list_date = None if pd.isna(ld) else ld.date()
                    industry = r.get("所属行业")
                    industry = None if industry is None or (isinstance(industry, float) and pd.isna(industry)) else str(industry)
                    row = {
                        "symbol": symbol,
                        "code": code,
                        "name": name or code,
                        "exchange": "BSE",
                        "asset_type": "stock",
                        "industry": industry,
                        "list_date": list_date,
                        "delist_date": None,
                        "is_st": _is_st(name),
                        "status": "L",
                    }
                    if symbol in seen:
                        # upgrade existing A-list row with BJ metadata
                        for i, prev in enumerate(rows):
                            if prev["symbol"] == symbol:
                                rows[i] = {**prev, **{k: v for k, v in row.items() if v is not None}}
                                break
                    else:
                        seen.add(symbol)
                        rows.append(row)
                log.info("akshare BJ instruments merged n=%s", len(bj))
        except Exception as e:
            log.warning("BJ instruments fetch failed: %s", e)
        out = pd.DataFrame(rows)
        log.info("akshare instruments rows=%s", len(out))
        return out

    def fetch_trading_calendar(self) -> pd.DataFrame:
        import akshare as ak

        with without_proxy():
            df = ak.tool_trade_date_hist_sina()
        if df is None or df.empty:
            return pd.DataFrame()
        col = "trade_date" if "trade_date" in df.columns else df.columns[0]
        dates = pd.to_datetime(df[col]).dt.date.tolist()
        date_set = set(dates)
        rows = []
        for i, d in enumerate(dates):
            pre = dates[i - 1] if i > 0 else None
            for exchange in ("SSE", "SZSE"):
                rows.append(
                    {
                        "cal_date": d,
                        "exchange": exchange,
                        "is_open": 1,
                        "pretrade_date": pre,
                    }
                )
        # also mark recent non-trading weekdays? skip — only open days from sina list
        out = pd.DataFrame(rows)
        log.info("trading calendar open days=%s rows=%s", len(date_set), len(out))
        return out

    def fetch_daily_bars(self, symbol: str, start: str, end: str) -> pd.DataFrame:
        """Fetch daily bars with source fallback.

        Order matters for hist throughput:
        - Sina: full history in ~1–2s (single request)
        - Eastmoney: usually fast when reachable
        - Tencent: year-chunked (~1s/year → 25–30s for full hist) — last resort
        """
        errors: list[str] = []
        saw_ok_empty = False
        for name, fn in (
            ("sina", self._bars_sina),
            ("eastmoney", self._bars_eastmoney),
            ("tencent", self._bars_tencent),
        ):
            try:
                df = fn(symbol, start, end)
                if df is not None and not df.empty:
                    return df
                saw_ok_empty = True
            except Exception as e:
                errors.append(f"{name}:{e}")
                log.warning("daily_bars fallback %s failed symbol=%s err=%s", name, symbol, e)
        if errors and not saw_ok_empty:
            raise RuntimeError("; ".join(errors[-2:]))
        return pd.DataFrame()

    def _normalize_bars(self, symbol: str, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        df["symbol"] = symbol
        df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.date
        if "pct_chg" not in df.columns or df["pct_chg"].isna().all():
            df = df.sort_values("trade_date")
            df["pct_chg"] = pd.to_numeric(df["close"], errors="coerce").pct_change() * 100.0
        if "pre_close" not in df.columns:
            df["pre_close"] = None
        if "adj_factor" not in df.columns:
            df["adj_factor"] = None
        if "turnover" not in df.columns:
            df["turnover"] = None
        keep = [
            "symbol",
            "trade_date",
            "open",
            "high",
            "low",
            "close",
            "pre_close",
            "pct_chg",
            "vol",
            "amount",
            "turnover",
            "adj_factor",
        ]
        for c in ("open", "high", "low", "close", "vol", "amount", "pct_chg", "turnover"):
            if c in df.columns:
                df[c] = pd.to_numeric(df[c], errors="coerce")
        return df[keep]

    def _bars_eastmoney(self, symbol: str, start: str, end: str) -> pd.DataFrame:
        import akshare as ak

        code = _code_of(symbol)
        start_n = start.replace("-", "")
        end_n = end.replace("-", "")
        with without_proxy():
            df = ak.stock_zh_a_hist(
                symbol=code,
                period="daily",
                start_date=start_n,
                end_date=end_n,
                adjust="",
            )
        if df is None or df.empty:
            return pd.DataFrame()
        df = df.rename(
            columns={
                "日期": "trade_date",
                "开盘": "open",
                "收盘": "close",
                "最高": "high",
                "最低": "low",
                "成交量": "vol",
                "成交额": "amount",
                "涨跌幅": "pct_chg",
                "换手率": "turnover",
            }
        )
        return self._normalize_bars(symbol, df)

    def _bars_tencent(self, symbol: str, start: str, end: str) -> pd.DataFrame:
        import akshare as ak

        with without_proxy():
            df = ak.stock_zh_a_hist_tx(
                symbol=_sina_code(symbol),
                start_date=start.replace("-", ""),
                end_date=end.replace("-", ""),
                adjust="",
            )
        if df is None or df.empty:
            return pd.DataFrame()
        df = df.rename(
            columns={
                "date": "trade_date",
                "open": "open",
                "close": "close",
                "high": "high",
                "low": "low",
                "volume": "vol",
                "amount": "amount",
                "turnover": "turnover",
            }
        )
        return self._normalize_bars(symbol, df)

    def _bars_sina(self, symbol: str, start: str, end: str) -> pd.DataFrame:
        import akshare as ak

        with without_proxy():
            df = ak.stock_zh_a_daily(
                symbol=_sina_code(symbol),
                start_date=start.replace("-", ""),
                end_date=end.replace("-", ""),
                adjust="",
            )
        if df is None or df.empty:
            return pd.DataFrame()
        df = df.rename(
            columns={
                "date": "trade_date",
                "open": "open",
                "high": "high",
                "low": "low",
                "close": "close",
                "volume": "vol",
                "amount": "amount",
                "turnover": "turnover",
            }
        )
        return self._normalize_bars(symbol, df)

    def _bars_baostock_with_session(self, symbol: str, start: str, end: str) -> pd.DataFrame:
        """Query using an already-logged-in baostock session."""
        import baostock as bs

        code = _code_of(symbol)
        bao_code = f"{'sh' if symbol.endswith('.SH') else 'sz'}.{code}"
        rs = bs.query_history_k_data_plus(
            bao_code,
            "date,open,high,low,close,preclose,volume,amount,pctChg,turn",
            start_date=start[:10],
            end_date=end[:10],
            frequency="d",
            adjustflag="3",
        )
        rows = []
        while rs.error_code == "0" and rs.next():
            rows.append(rs.get_row_data())
        if not rows:
            return pd.DataFrame()
        df = pd.DataFrame(
            rows,
            columns=[
                "trade_date",
                "open",
                "high",
                "low",
                "close",
                "pre_close",
                "vol",
                "amount",
                "pct_chg",
                "turnover",
            ],
        )
        return self._normalize_bars(symbol, df)

    def _bars_baostock(self, symbol: str, start: str, end: str) -> pd.DataFrame:
        import baostock as bs

        lg = bs.login()
        if lg.error_code != "0":
            raise RuntimeError(f"baostock login failed: {lg.error_msg}")
        try:
            return self._bars_baostock_with_session(symbol, start, end)
        finally:
            bs.logout()

    def fetch_em_clist_valuation(self, symbols: list[str] | None = None) -> pd.DataFrame:
        """Eastmoney push2 clist: pe/pb/mv + f133 股息率TTM(%)."""
        import requests

        want = set(symbols) if symbols else None
        trade_date = datetime.now().date()
        fields = "f12,f14,f2,f9,f10,f20,f21,f23,f133,f115"
        fs = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048"
        url = "https://82.push2.eastmoney.com/api/qt/clist/get"
        headers = {
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://quote.eastmoney.com/",
        }
        rows: list[dict] = []
        with without_proxy():
            for pn in range(1, 80):
                params = {
                    "pn": str(pn),
                    "pz": "100",
                    "po": "1",
                    "np": "1",
                    "fltt": "2",
                    "invt": "2",
                    "fid": "f12",
                    "fs": fs,
                    "fields": fields,
                }
                try:
                    resp = requests.get(url, params=params, headers=headers, timeout=12)
                    resp.raise_for_status()
                    payload = resp.json()
                    data = (payload.get("data") or {}).get("diff") or []
                except Exception as e:
                    log.warning("em clist pn=%s failed: %s", pn, e)
                    if pn == 1:
                        return pd.DataFrame()
                    break
                if not data:
                    break
                for r in data:
                    code = str(r.get("f12") or "").zfill(6)
                    if not re.fullmatch(r"\d{6}", code):
                        continue
                    if code.startswith(("4", "8")):
                        continue
                    symbol = _to_symbol(code)
                    if want is not None and symbol not in want:
                        continue

                    def _num(v):
                        if v is None or v == "-" or v == "":
                            return None
                        try:
                            return float(v)
                        except Exception:
                            return None

                    # f115=PE TTM when present; else f9 dynamic PE
                    pe = _num(r.get("f115"))
                    if pe is None:
                        pe = _num(r.get("f9"))
                    rows.append(
                        {
                            "symbol": symbol,
                            "trade_date": trade_date,
                            "pe_ttm": pe,
                            "pb": _num(r.get("f23")),
                            "ps_ttm": None,
                            "dv_ttm": _num(r.get("f133")),
                            "total_mv": _num(r.get("f20")),
                            "circ_mv": _num(r.get("f21")),
                            "volume_ratio": _num(r.get("f10")),
                        }
                    )
                if len(data) < 100:
                    break
        log.info("em clist valuation rows=%s dv_nonnull=%s", len(rows), sum(1 for x in rows if x.get("dv_ttm") is not None))
        return pd.DataFrame(rows)

    def fetch_daily_basic_from_spot(self, symbols: list[str] | None = None) -> pd.DataFrame:
        import akshare as ak

        # Prefer eastmoney clist (includes dv_ttm / 股息率). Avoid stock_zh_a_spot_em —
        # it paginates slowly and often hangs behind flaky networks.
        try:
            em = self.fetch_em_clist_valuation(symbols)
            if em is not None and not em.empty:
                return em
        except Exception as e:
            log.warning("em clist valuation failed: %s", e)
        return pd.DataFrame()

    def fetch_intraday_spot(self, symbols: list[str] | None = None) -> pd.DataFrame:
        """A-share + ETF intraday snapshot. Prefer EM clist (fast); fallback sina/akshare."""
        import akshare as ak

        snap_time = datetime.now()
        # Fast path: reuse EM clist (price in f2, change in f3, amount f6, volume f5)
        try:
            import requests

            want = set(symbols) if symbols else None
            rows: list[dict] = []
            url = "https://82.push2.eastmoney.com/api/qt/clist/get"
            headers = {"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"}
            specs = [
                ("stock", "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048"),
                ("etf", "b:MK0021,b:MK0022,b:MK0023,b:MK0024"),
            ]
            with without_proxy():
                for asset_class, fs in specs:
                    for pn in range(1, 80):
                        params = {
                            "pn": str(pn),
                            "pz": "100",
                            "po": "1",
                            "np": "1",
                            "fltt": "2",
                            "invt": "2",
                            "fid": "f3",
                            "fs": fs,
                            "fields": "f12,f14,f2,f3,f5,f6",
                        }
                        try:
                            resp = requests.get(url, params=params, headers=headers, timeout=12)
                            resp.raise_for_status()
                            data = (resp.json().get("data") or {}).get("diff") or []
                        except Exception as e:
                            log.warning("spot clist %s pn=%s failed: %s", asset_class, pn, e)
                            break
                        if not data:
                            break
                        for r in data:
                            code = str(r.get("f12") or "").zfill(6)
                            if not re.fullmatch(r"\d{6}", code):
                                continue
                            symbol = _to_symbol(code)
                            if want is not None and symbol not in want:
                                continue

                            def _n(v):
                                if v is None or v == "-":
                                    return None
                                try:
                                    return float(v)
                                except Exception:
                                    return None

                            rows.append(
                                {
                                    "symbol": symbol,
                                    "asset_class": asset_class,
                                    "snap_time": snap_time,
                                    "price": _n(r.get("f2")),
                                    "pct_chg": _n(r.get("f3")),
                                    "amount": _n(r.get("f6")),
                                    "volume": _n(r.get("f5")),
                                    "name": r.get("f14"),
                                }
                            )
                        if len(data) < 100:
                            break
            if rows:
                out = pd.DataFrame(rows)
                log.info("intraday spot(em-clist) rows=%s", len(out))
                return out
        except Exception as e:
            log.warning("intraday em-clist failed: %s", e)

        frames: list[pd.DataFrame] = []

        def _from_spot(df: pd.DataFrame, asset_class: str) -> pd.DataFrame:
            if df is None or df.empty:
                return pd.DataFrame()
            col_code = "代码" if "代码" in df.columns else df.columns[1]
            col_name = "名称" if "名称" in df.columns else None
            col_price = next((c for c in df.columns if c in ("最新价", "现价", "trade")), None)
            col_pct = next((c for c in df.columns if "涨跌幅" in str(c) or c == "changepercent"), None)
            col_amt = next((c for c in df.columns if "成交额" in str(c) or c == "amount"), None)
            col_vol = next((c for c in df.columns if c in ("成交量", "volume") or str(c).startswith("成交量")), None)
            out = []
            for _, r in df.iterrows():
                code = str(r[col_code]).replace("sh", "").replace("sz", "").zfill(6)
                code = re.sub(r"\D", "", code)[-6:]
                if not re.fullmatch(r"\d{6}", code):
                    continue
                symbol = _to_symbol(code)
                if symbols and symbol not in symbols:
                    continue

                def _n(v):
                    try:
                        if v is None or v == "-" or (isinstance(v, float) and pd.isna(v)):
                            return None
                        return float(v)
                    except Exception:
                        return None

                out.append(
                    {
                        "symbol": symbol,
                        "asset_class": asset_class,
                        "snap_time": snap_time,
                        "price": _n(r[col_price]) if col_price else None,
                        "pct_chg": _n(r[col_pct]) if col_pct else None,
                        "amount": _n(r[col_amt]) if col_amt else None,
                        "volume": _n(r[col_vol]) if col_vol else None,
                        "name": str(r[col_name]) if col_name else None,
                    }
                )
            return pd.DataFrame(out)

        # Sina spot first (usually faster than EM paginated spot)
        try:
            with without_proxy():
                spot = ak.stock_zh_a_spot()
            frames.append(_from_spot(spot, "stock"))
        except Exception as e:
            log.warning("intraday sina spot failed: %s", e)
            try:
                with without_proxy():
                    spot = ak.stock_zh_a_spot_em()
                frames.append(_from_spot(spot, "stock"))
            except Exception as e2:
                log.warning("intraday stock spot_em failed: %s", e2)
        try:
            with without_proxy():
                etf = ak.fund_etf_category_sina(symbol="ETF基金")
            # sina etf columns differ
            if etf is not None and not etf.empty:
                rows = []
                for _, r in etf.iterrows():
                    raw = str(r.get("代码") or "")
                    m = re.search(r"(\d{6})", raw)
                    if not m:
                        continue
                    symbol = _to_symbol(m.group(1))
                    if symbols and symbol not in symbols:
                        continue
                    try:
                        price = float(r.get("最新价")) if r.get("最新价") not in (None, "") else None
                    except Exception:
                        price = None
                    rows.append(
                        {
                            "symbol": symbol,
                            "asset_class": "etf",
                            "snap_time": snap_time,
                            "price": price,
                            "pct_chg": None,
                            "amount": None,
                            "volume": None,
                            "name": str(r.get("名称") or "") or None,
                        }
                    )
                frames.append(pd.DataFrame(rows))
        except Exception as e:
            log.warning("intraday etf sina failed: %s", e)

        if not frames:
            return pd.DataFrame()
        out = pd.concat([f for f in frames if f is not None and not f.empty], ignore_index=True)
        log.info("intraday spot rows=%s", len(out))
        return out

    def fetch_dv_ttm_from_dividends(
        self,
        symbols: list[str],
        price_by_symbol: dict[str, float] | None = None,
        max_workers: int = 12,
        trade_date: date | None = None,
    ) -> pd.DataFrame:
        """Compute TTM dividend yield (%) from recent cash dividends / last price.

        派息口径按「元/10股」折算每股。网络抖动时单票失败忽略。
        trade_date 应锚定最新行情/估值截面日，避免写入「日历今天」造成指标截面漂移。
        """
        import akshare as ak
        from concurrent.futures import ThreadPoolExecutor, as_completed

        trade_date = trade_date or datetime.now().date()
        cut = pd.Timestamp(trade_date) - pd.Timedelta(days=400)

        def _row(symbol: str, dv: float) -> dict:
            return {
                "symbol": symbol,
                "trade_date": trade_date,
                "pe_ttm": None,
                "pb": None,
                "ps_ttm": None,
                "dv_ttm": round(float(dv), 4),
                "total_mv": None,
                "circ_mv": None,
                "volume_ratio": None,
            }

        def _one(symbol: str) -> dict | None:
            code = _code_of(symbol)
            df = None
            last_err: Exception | None = None
            for _attempt in range(3):
                try:
                    with without_proxy():
                        df = ak.stock_history_dividend_detail(symbol=code, indicator="分红")
                    last_err = None
                    break
                except Exception as e:
                    last_err = e
                    df = None
            if last_err is not None and df is None:
                return None
            if df is None or df.empty:
                # History endpoint ok-empty → treat as covered zero yield
                return _row(symbol, 0.0)
            ex = pd.to_datetime(df.get("除权除息日"), errors="coerce")
            if ex.isna().all() and "公告日期" in df.columns:
                ex = pd.to_datetime(df.get("公告日期"), errors="coerce")
            cash = pd.to_numeric(df.get("派息"), errors="coerce")
            prog = df.get("进度")
            sub = pd.DataFrame({"ex": ex, "cash": cash})
            if prog is not None:
                sub["prog"] = prog.astype(str)
                # keep implemented cash rows; also keep any positive cash regardless of status text
                sub = sub[(sub["cash"].fillna(0) > 0) & (sub["prog"].str.contains("实施", na=False) | (sub["cash"] > 0))]
            sub = sub.dropna(subset=["ex", "cash"])
            sub = sub[sub["ex"] >= cut]
            sub = sub[sub["cash"] > 0]
            if sub.empty:
                return _row(symbol, 0.0)
            # 元/10股 → 每股
            dps = float(sub["cash"].sum()) / 10.0
            px = None
            if price_by_symbol:
                px = price_by_symbol.get(symbol)
            if px is None or px <= 0:
                return None
            dv = (dps / float(px)) * 100.0
            if dv < 0 or dv > 40:
                return _row(symbol, 0.0)
            return _row(symbol, dv)

        rows: list[dict] = []
        miss = 0
        zeros = 0
        with ThreadPoolExecutor(max_workers=max_workers) as ex:
            futs = {ex.submit(_one, s): s for s in symbols}
            for i, fut in enumerate(as_completed(futs), 1):
                try:
                    r = fut.result()
                except Exception:
                    r = None
                if r:
                    rows.append(r)
                    if float(r.get("dv_ttm") or 0) <= 0:
                        zeros += 1
                else:
                    miss += 1
                if i % 200 == 0:
                    log.info(
                        "dv_ttm progress %s/%s hit=%s zero=%s miss=%s",
                        i,
                        len(symbols),
                        len(rows),
                        zeros,
                        miss,
                    )
        log.info(
            "dv_ttm from dividends symbols=%s hit=%s zero=%s miss=%s asof=%s",
            len(symbols),
            len(rows),
            zeros,
            miss,
            trade_date,
        )
        return pd.DataFrame(rows)

    def fetch_financials_yjbb(self, report_date: str | None = None) -> pd.DataFrame:
        """东财业绩报表：ROE/营收同比/净利同比/毛利率/资产负债等。"""
        import akshare as ak

        dates = []
        if report_date:
            dates = [report_date]
        else:
            # try recent quarter ends
            today = datetime.now().date()
            y = today.year
            candidates = [
                f"{y}0930",
                f"{y}0630",
                f"{y}0331",
                f"{y-1}1231",
                f"{y-1}0930",
            ]
            dates = candidates

        df = None
        used = None
        last_err = None
        for d in dates:
            try:
                with without_proxy():
                    df = ak.stock_yjbb_em(date=d)
                if df is not None and not df.empty:
                    used = d
                    break
            except Exception as e:
                last_err = e
                log.warning("yjbb %s failed: %s", d, e)
        if df is None or df.empty:
            raise RuntimeError(f"stock_yjbb_em failed: {last_err}")

        end_date = datetime.strptime(used, "%Y%m%d").date()
        rows = []
        for _, r in df.iterrows():
            code = str(r.get("股票代码") or "").zfill(6)
            if not re.fullmatch(r"\d{6}", code):
                continue
            # skip BJ / weird
            if code.startswith(("4", "8")):
                continue
            symbol = _to_symbol(code)
            name = str(r.get("股票简称") or "")
            ann = r.get("最新公告日期")
            if hasattr(ann, "date"):
                ann_date = ann.date() if not isinstance(ann, datetime) else ann.date()
            else:
                try:
                    ann_date = pd.to_datetime(ann).date() if ann is not None and str(ann) != "nan" else None
                except Exception:
                    ann_date = None
            # ROA: prefer explicit column when eastmoney exposes it; else None (analyzer may DuPont-proxy)
            roa_raw = None
            for key in ("总资产收益率", "总资产报酬率", "ROA"):
                if key in r.index and r.get(key) is not None and str(r.get(key)) not in ("", "nan", "None"):
                    roa_raw = r.get(key)
                    break
            rows.append(
                {
                    "symbol": symbol,
                    "code": code,
                    "name": name,
                    "industry": (str(r.get("所处行业") or "") or None),
                    "end_date": end_date,
                    "ann_date": ann_date,
                    "roe": r.get("净资产收益率"),
                    "roa": roa_raw,
                    "revenue": r.get("营业总收入-营业总收入"),
                    "n_income": r.get("净利润-净利润"),
                    "revenue_yoy": r.get("营业总收入-同比增长"),
                    "n_income_yoy": r.get("净利润-同比增长"),
                    "gross_margin": r.get("销售毛利率"),
                    "debt_to_asset": None,
                    "eps": r.get("每股收益"),
                    "bps": r.get("每股净资产"),
                    "ocf_ps": r.get("每股经营现金流量"),
                }
            )
        out = pd.DataFrame(rows).drop_duplicates(subset=["symbol"])
        log.info("yjbb financials rows=%s report=%s", len(out), used)
        return out

    def fetch_daily_basic_baostock_batch(
        self, symbols: list[str], trade_date: str
    ) -> pd.DataFrame:
        """单日估值：baostock peTTM/pbMRQ。"""
        import baostock as bs

        lg = bs.login()
        if lg.error_code != "0":
            raise RuntimeError(f"baostock login failed: {lg.error_msg}")
        rows = []
        try:
            for i, symbol in enumerate(symbols):
                code = _code_of(symbol)
                bao = f"{'sh' if symbol.endswith('.SH') else 'sz'}.{code}"
                rs = bs.query_history_k_data_plus(
                    bao,
                    "date,close,peTTM,pbMRQ,psTTM,pcfNcfTTM",
                    start_date=trade_date[:10],
                    end_date=trade_date[:10],
                    frequency="d",
                    adjustflag="3",
                )
                data = []
                while rs.error_code == "0" and rs.next():
                    data.append(rs.get_row_data())
                if not data:
                    continue
                d = data[-1]
                try:
                    pe = float(d[2]) if d[2] not in ("", None) else None
                except Exception:
                    pe = None
                try:
                    pb = float(d[3]) if d[3] not in ("", None) else None
                except Exception:
                    pb = None
                try:
                    ps = float(d[4]) if d[4] not in ("", None) else None
                except Exception:
                    ps = None
                rows.append(
                    {
                        "symbol": symbol,
                        "trade_date": pd.to_datetime(d[0]).date(),
                        "pe_ttm": pe,
                        "pb": pb,
                        "ps_ttm": ps,
                        "dv_ttm": None,
                        "total_mv": None,
                        "circ_mv": None,
                        "volume_ratio": None,
                    }
                )
                if i % 50 == 49:
                    import time as _t

                    _t.sleep(0.15)
        finally:
            bs.logout()
        return pd.DataFrame(rows)

    def fetch_etf_basic(self) -> pd.DataFrame:
        """ETF list from Sina spot."""
        import akshare as ak

        with without_proxy():
            df = ak.fund_etf_category_sina(symbol="ETF基金")
        if df is None or df.empty:
            return pd.DataFrame()
        rows = []
        for _, r in df.iterrows():
            symbol = _parse_sina_etf_code(r.get("代码"))
            if not symbol:
                continue
            name = str(r.get("名称") or "")
            rows.append(
                {
                    "symbol": symbol,
                    "code": _code_of(symbol),
                    "name": name,
                    "fund_type": "ETF",
                    "market": "E",
                    "management": None,
                    "custodian": None,
                    "benchmark": None,
                    "m_fee": None,
                    "c_fee": None,
                    "found_date": None,
                    "list_date": None,
                    "status": "L",
                }
            )
        out = pd.DataFrame(rows).drop_duplicates(subset=["symbol"])
        log.info("etf basic rows=%s", len(out))
        return out

    def fetch_etf_bars(self, symbol: str, start: str, end: str) -> pd.DataFrame:
        """ETF daily bars via Sina hist, filtered by [start, end]."""
        import akshare as ak

        sina = _sina_code(symbol)
        with without_proxy():
            df = ak.fund_etf_hist_sina(symbol=sina)
        if df is None or df.empty:
            return pd.DataFrame()

        df = df.rename(
            columns={
                "date": "trade_date",
                "open": "open",
                "high": "high",
                "low": "low",
                "close": "close",
                "volume": "vol",
                "amount": "amount",
            }
        )
        df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.date
        start_d = pd.to_datetime(start).date()
        end_d = pd.to_datetime(end).date()
        df = df[(df["trade_date"] >= start_d) & (df["trade_date"] <= end_d)].copy()
        if df.empty:
            return pd.DataFrame()
        df["symbol"] = symbol
        df["pct_chg"] = None
        df["discount"] = None
        df["share"] = None
        # compute pct_chg from close
        df = df.sort_values("trade_date")
        df["pct_chg"] = df["close"].pct_change() * 100.0
        keep = [
            "symbol",
            "trade_date",
            "open",
            "high",
            "low",
            "close",
            "pct_chg",
            "vol",
            "amount",
            "discount",
            "share",
        ]
        return df[keep].copy()

    def list_etf_symbols(self) -> list[str]:
        df = self.fetch_etf_basic()
        if df.empty:
            return []
        return df["symbol"].tolist()

    def fetch_open_fund_basic(self) -> pd.DataFrame:
        """主动股票/偏股混合等场外公募列表（天天基金）。"""
        import akshare as ak

        with without_proxy():
            df = ak.fund_name_em()
        if df is None or df.empty:
            return pd.DataFrame()

        want_types = ("股票型", "混合型-偏股", "混合型-灵活", "指数型-股票")
        rows = []
        for _, r in df.iterrows():
            ftype = str(r.get("基金类型") or "")
            name = str(r.get("基金简称") or "")
            if "后端" in name:
                continue
            if not any(t in ftype for t in want_types):
                continue
            code = str(r.get("基金代码") or "").zfill(6)
            if not code.isdigit():
                continue
            rows.append(
                {
                    "symbol": code,
                    "code": code,
                    "name": name,
                    "fund_type": ftype[:32],
                    "market": "O",
                    "management": None,
                    "custodian": None,
                    "benchmark": None,
                    "m_fee": None,
                    "c_fee": None,
                    "found_date": None,
                    "list_date": None,
                    "status": "L",
                }
            )
        out = pd.DataFrame(rows).drop_duplicates(subset=["symbol"])
        log.info("open fund basic rows=%s", len(out))
        return out

    def fetch_fund_nav(self, symbol: str, start: str, end: str) -> pd.DataFrame:
        """场外基金单位净值走势。symbol 为六位代码。"""
        import akshare as ak

        code = _code_of(symbol)
        with without_proxy():
            df = ak.fund_open_fund_info_em(symbol=code, indicator="单位净值走势")
        if df is None or df.empty:
            return pd.DataFrame()

        rename = {
            "净值日期": "nav_date",
            "单位净值": "unit_nav",
            "累计净值": "accum_nav",
            "日增长率": "daily_return",
        }
        df = df.rename(columns={k: v for k, v in rename.items() if k in df.columns})
        if "nav_date" not in df.columns or "unit_nav" not in df.columns:
            return pd.DataFrame()
        df["nav_date"] = pd.to_datetime(df["nav_date"]).dt.date
        start_d = pd.to_datetime(start).date()
        end_d = pd.to_datetime(end).date()
        df = df[(df["nav_date"] >= start_d) & (df["nav_date"] <= end_d)].copy()
        if df.empty:
            return pd.DataFrame()
        df["symbol"] = code
        if "accum_nav" not in df.columns:
            df["accum_nav"] = None
        if "daily_return" not in df.columns:
            df["daily_return"] = None
        df["adj_nav"] = df["unit_nav"]
        return df[["symbol", "nav_date", "unit_nav", "accum_nav", "adj_nav", "daily_return"]].copy()
