from __future__ import annotations

from typing import Any


def filter_stocks(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    定性硬过滤（可交易 + 基本面底线）——对齐常见投研可交易股票池：
    - 非 ST / 非退市
    - 日线条数充足
    - 流动性底线
    - 股价不过低
    - 估值不过度畸形（若有）
    - 资产负债率不过高（若有）
    - ROE / 成长不做硬杀，留给打分；但亏损且高估值可降权在打分侧处理
    """
    kept = []
    for r in rows:
        name = r.get("name") or ""
        if r.get("is_st") or "ST" in name.upper() or "退" in name:
            continue
        if r.get("status") and r["status"] != "L":
            continue
        factors = r.get("factors") or {}
        bar_n = int(r.get("bar_count") or 0)
        if bar_n < 40:
            continue
        close = factors.get("close")
        if close is not None and close < 1.5:
            continue
        avg_amt = factors.get("avg_amount_20")
        # 流动性底线：默认 1200 万；过低流动性抬高冲击成本，纸面回测易失真
        if avg_amt is not None and avg_amt < 12_000_000:
            continue
        pe = factors.get("pe_ttm")
        if pe is not None:
            try:
                pe_f = float(pe)
                # 排除极端负值陷阱以外的离谱估值；负 PE 允许进入但会在估值因子降权
                if pe_f > 150:
                    continue
            except Exception:
                pass
        pb = factors.get("pb")
        if pb is not None:
            try:
                if float(pb) <= 0 or float(pb) > 25:
                    continue
            except Exception:
                pass
        debt = factors.get("debt_to_asset")
        if debt is not None:
            try:
                if float(debt) > 80:
                    continue
            except Exception:
                pass
        # 财务质量底线：若有 ROE 且极度恶化
        roe = factors.get("roe")
        if roe is not None:
            try:
                if float(roe) < -40:
                    continue
            except Exception:
                pass
        # 上市不足一年（若有 list_date / bar_count）
        bar_n = int(r.get("bar_count") or 0)
        if bar_n < 60:
            continue
        kept.append(r)
    return kept


def filter_etfs(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    kept = []
    for r in rows:
        factors = r.get("factors") or {}
        if int(r.get("bar_count") or 0) < 20:
            continue
        avg_amt = factors.get("avg_amount_20")
        if avg_amt is not None and avg_amt < 3_000_000:
            continue
        kept.append(r)
    return kept


def filter_funds(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    kept = []
    for r in rows:
        if int(r.get("bar_count") or 0) < 40:
            continue
        factors = r.get("factors") or {}
        # 至少要有中期收益可算
        if factors.get("ret_60") is None and factors.get("ret_120") is None:
            continue
        kept.append(r)
    return kept
