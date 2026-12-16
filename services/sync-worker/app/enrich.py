"""Fill company and fund profile fields from cninfo / eastmoney / baostock."""

from __future__ import annotations

import logging
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime

import pandas as pd

from app.config import load_settings
from app.db.mysql import connect
from app.industry.shenwan_l1 import ensure_l1
from app.providers.netutil import clear_proxy_env, disable_requests_trust_env

log = logging.getLogger("enrich")


def _as_date(v) -> date | None:
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except Exception:
        pass
    text = str(v).strip()
    m = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", text)
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    ts = pd.to_datetime(v, errors="coerce")
    if pd.isna(ts):
        return None
    return ts.date()


def _text(v, limit: int) -> str | None:
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except Exception:
        pass
    s = re.sub(r"\s+", " ", str(v)).strip()
    if not s or s.lower() == "nan":
        return None
    return s[:limit]


def _pct(v) -> float | None:
    if v is None:
        return None
    m = re.search(r"(-?\d+(?:\.\d+)?)\s*%", str(v))
    if not m:
        return None
    return float(m.group(1))


def _code(symbol: str) -> str:
    return symbol.split(".")[0].zfill(6)


def fill_ipo(conn) -> int:
    import baostock as bs

    lg = bs.login()
    if lg.error_code != "0":
        raise RuntimeError(lg.error_msg)
    rows = []
    try:
        rs = bs.query_stock_basic()
        while rs.error_code == "0" and rs.next():
            code, _name, ipo, _out, _typ, status = rs.get_row_data()
            if status != "1" or "." not in code:
                continue
            ex, num = code.split(".", 1)
            if not ipo:
                continue
            rows.append((ipo, f"{num}.{ex.upper()}"))
    finally:
        bs.logout()
    if not rows:
        return 0
    with conn.cursor() as cur:
        cur.executemany(
            "UPDATE instruments SET list_date=%s WHERE symbol=%s AND list_date IS NULL",
            rows,
        )
    log.info("ipo dates updated candidates=%s", len(rows))
    return len(rows)


def fill_list_date_from_bars(conn) -> int:
    """Proxy list_date ← first daily bar when IPO date is still null (keeps doctor/hist usable)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE instruments i
            INNER JOIN (
              SELECT symbol, MIN(trade_date) AS first_d FROM daily_bars GROUP BY symbol
            ) b ON i.symbol=b.symbol
            SET i.list_date=b.first_d
            WHERE i.list_date IS NULL
            """
        )
        n = cur.rowcount
    log.info("list_date backfilled from bars n=%s", n)
    return int(n or 0)


def _fill_debt(conn, symbol: str) -> None:
    """Fill debt_to_asset / gross_margin gaps from sina financial analysis."""
    import akshare as ak
    from app.providers.netutil import without_proxy

    code = _code(symbol)
    try:
        with without_proxy():
            df = ak.stock_financial_analysis_indicator(symbol=code)
    except Exception as e:
        log.warning("financial indicator %s: %s", symbol, e)
        return
    if df is None or df.empty:
        return
    df = df.copy()
    df["日期"] = pd.to_datetime(df["日期"], errors="coerce")
    df = df.dropna(subset=["日期"]).sort_values("日期", ascending=False)
    updated = 0
    with conn.cursor() as cur:
        for _, r in df.head(8).iterrows():
            end = r["日期"].date()
            debt = r.get("资产负债率(%)")
            gm = r.get("销售毛利率(%)")
            roa = None
            for key in ("总资产报酬率(%)", "总资产收益率(%)", "总资产净利率(%)", "ROA(%)"):
                if key in r.index and r.get(key) is not None and str(r.get(key)) not in ("", "nan", "--", "None"):
                    roa = r.get(key)
                    break
            try:
                debt_f = float(debt) if debt is not None and str(debt) not in ("", "nan", "--") else None
            except Exception:
                debt_f = None
            try:
                gm_f = float(gm) if gm is not None and str(gm) not in ("", "nan", "--") else None
            except Exception:
                gm_f = None
            try:
                roa_f = float(roa) if roa is not None and str(roa) not in ("", "nan", "--") else None
            except Exception:
                roa_f = None
            if debt_f is None and gm_f is None and roa_f is None:
                continue
            cur.execute(
                """
                UPDATE financials
                SET debt_to_asset=COALESCE(debt_to_asset, %s),
                    gross_margin=COALESCE(gross_margin, %s),
                    roa=COALESCE(roa, %s)
                WHERE symbol=%s AND end_date=%s
                """,
                (debt_f, gm_f, roa_f, symbol, end),
            )
            updated += int(cur.rowcount or 0)
    if updated:
        log.info("debt/gm filled %s rows=%s", symbol, updated)


def enrich_stock(conn, symbol: str) -> str:
    import akshare as ak

    code = _code(symbol)
    with_proxy_off()
    df = ak.stock_profile_cninfo(code)
    if df is None or df.empty:
        return "empty"
    row = df.iloc[0]
    found = _as_date(row.get("成立日期"))
    listed = _as_date(row.get("上市日期"))
    business = _text(row.get("主营业务"), 1000)
    scope = _text(row.get("经营范围"), 4000)
    industry = _text(row.get("所属行业"), 64)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT industry, industry_l1 FROM instruments WHERE symbol=%s",
            (symbol,),
        )
        prev = cur.fetchone() or {}
        merged_ind = industry or (prev.get("industry") or "")
        if merged_ind:
            merged_ind = str(merged_ind)[:64]
        ind_l1 = ensure_l1(prev.get("industry_l1"), merged_ind or None)
        cur.execute(
            """
            UPDATE instruments
            SET found_date=%s,
                list_date=COALESCE(list_date, %s),
                main_business=%s,
                business_scope=%s,
                industry=COALESCE(NULLIF(%s, ''), industry),
                industry_l1=%s
            WHERE symbol=%s
            """,
            (found, listed, business, scope, industry or "", ind_l1, symbol),
        )
    try:
        _fill_debt(conn, symbol)
    except Exception as e:
        log.warning("fill debt %s: %s", symbol, e)
    return business or "ok"


def _summarize_holdings(df: pd.DataFrame) -> str | None:
    if df is None or df.empty:
        return None
    cols = [str(c) for c in df.columns]
    name_col = next((c for c in cols if "名称" in c), None)
    ratio_col = next((c for c in cols if "比例" in c or "占比" in c), None)
    if not name_col:
        return None
    parts = []
    for _, r in df.head(8).iterrows():
        name = _text(r.get(name_col), 32)
        if not name:
            continue
        ratio = _text(r.get(ratio_col), 16) if ratio_col else None
        parts.append(f"{name} {ratio}" if ratio else name)
    if not parts:
        return None
    return "；".join(parts)[:1000]


def _holdings(code: str) -> str | None:
    import akshare as ak

    for year in ("2025", "2024", "2023"):
        try:
            df = ak.fund_portfolio_hold_em(symbol=code, date=year)
        except Exception:
            df = None
        text = _summarize_holdings(df)
        if text:
            return text
        try:
            bond = ak.fund_portfolio_bond_hold_em(symbol=code, date=year)
        except Exception:
            bond = None
        text = _summarize_holdings(bond)
        if text:
            return text
    return None


def enrich_fund(conn, symbol: str) -> str:
    import akshare as ak

    code = _code(symbol)
    with_proxy_off()
    df = ak.fund_overview_em(symbol=code)
    if df is None or df.empty:
        return "empty"
    row = df.iloc[0]
    found = _as_date(row.get("成立日期/规模") or row.get("成立日期"))
    holdings = None
    try:
        holdings = _holdings(code)
    except Exception as e:
        log.warning("holdings %s: %s", code, e)
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE fund_basic
            SET management=COALESCE(%s, management),
                custodian=COALESCE(%s, custodian),
                fund_manager=%s,
                benchmark=%s,
                m_fee=COALESCE(%s, m_fee),
                c_fee=COALESCE(%s, c_fee),
                found_date=%s,
                asset_scale=%s,
                top_holdings=%s
            WHERE symbol=%s OR code=%s
            """,
            (
                _text(row.get("基金管理人"), 64),
                _text(row.get("基金托管人"), 64),
                _text(row.get("基金经理人"), 128),
                _text(row.get("业绩比较基准") or row.get("跟踪标的"), 250),
                _pct(row.get("管理费率")),
                _pct(row.get("托管费率")),
                found,
                _text(row.get("净资产规模"), 128),
                holdings,
                symbol,
                code,
            ),
        )
    return _text(row.get("基金简称"), 64) or "ok"


def with_proxy_off() -> None:
    clear_proxy_env()
    disable_requests_trust_env()


def backlog_stocks(conn, workers: int = 4) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT symbol FROM instruments WHERE main_business IS NULL OR main_business='' ORDER BY symbol"
        )
        symbols = [r["symbol"] for r in cur.fetchall()]
    log.info("stock profiles pending=%s", len(symbols))

    def one(sym: str) -> str:
        # each thread needs its own connection
        local = connect(load_settings().mysql)
        try:
            return enrich_stock(local, sym)
        finally:
            local.close()

    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(one, s): s for s in symbols}
        for fut in as_completed(futs):
            done += 1
            sym = futs[fut]
            try:
                fut.result()
            except Exception as e:
                log.warning("stock %s failed: %s", sym, e)
            if done % 50 == 0:
                log.info("stock profiles %s/%s", done, len(symbols))


def backlog_funds(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT symbol FROM (
              SELECT symbol FROM fund_nav
              UNION
              SELECT symbol FROM recommendation_snapshot WHERE asset_class IN ('etf','fund')
            ) t
            """
        )
        symbols = [r["symbol"] for r in cur.fetchall()]
    log.info("fund profiles pending=%s", len(symbols))
    for i, sym in enumerate(symbols, 1):
        try:
            enrich_fund(conn, sym)
        except Exception as e:
            log.warning("fund %s failed: %s", sym, e)
        if i % 10 == 0:
            log.info("fund profiles %s/%s", i, len(symbols))


def extra_financials(conn) -> None:
    from app.db.writers import upsert_financials
    from app.providers.akshare_provider import AkshareProvider

    p = AkshareProvider()
    for d in ("20250630", "20250331", "20241231", "20240930"):
        try:
            df = p.fetch_financials_yjbb(d)
            n = upsert_financials(conn, df, "akshare_yjbb")
            log.info("financials %s rows=%s", d, n)
        except Exception as e:
            log.warning("financials %s failed: %s", d, e)


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with_proxy_off()
    conn = connect(load_settings().mysql)
    cmd = argv[1] if len(argv) > 1 else "backlog"
    if cmd == "ipo":
        print(fill_ipo(conn))
    elif cmd == "stock":
        print(enrich_stock(conn, argv[2]))
    elif cmd == "fund":
        print(enrich_fund(conn, argv[2]))
    elif cmd == "backlog":
        print("ipo", fill_ipo(conn))
        backlog_stocks(conn)
        backlog_funds(conn)
        extra_financials(conn)
        print("backlog done", datetime.now().isoformat())
    else:
        print("usage: python -m app.enrich ipo|stock SYM|fund SYM|backlog", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
