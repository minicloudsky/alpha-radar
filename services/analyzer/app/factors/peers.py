from __future__ import annotations

import pandas as pd


def peer_percentile(series: pd.Series, bucket: pd.Series) -> pd.Series:
    """Within-bucket percentile rank in (0, 1]; higher = better within the peer group."""
    out = pd.Series(float("nan"), index=series.index, dtype=float)
    grp = bucket.fillna("other").astype(str)
    for _, idx in grp.groupby(grp).groups.items():
        part = pd.to_numeric(series.loc[idx], errors="coerce")
        if part.notna().sum() < 2:
            continue
        out.loc[idx] = part.rank(pct=True, method="average")
    return out


def fund_peer_bucket(fund_type: str | None) -> str:
    """Map Chinese fund_type labels into coarse peer pools."""
    t = (fund_type or "").strip()
    if not t:
        return "other"
    if any(k in t for k in ("债", "货币", "理财", "短债", "纯债")):
        return "bond"
    if any(k in t for k in ("指数", "联接", "ETF", "被动")):
        return "index"
    if any(k in t for k in ("混合", "偏股", "灵活", "平衡", "偏债混合")):
        return "hybrid"
    if any(k in t for k in ("股票", "普通股票", "权益")):
        return "equity"
    return "other"


PEER_LABELS = {
    "equity": "股票型",
    "hybrid": "混合型",
    "bond": "债券/货币",
    "index": "指数/被动",
    "other": "其他",
}

ETF_PEER_LABELS = {
    "etf_broad": "宽基指数",
    "etf_sector": "行业主题",
    "etf_bond": "债券ETF",
    "etf_commodity": "商品",
    "etf_cross": "跨境/QDII",
    "etf_other": "其他ETF",
}


def etf_peer_bucket(name: str | None) -> str:
    """Coarse ETF peer pool from name keywords (no holdings data)."""
    t = (name or "").strip()
    if not t:
        return "etf_other"
    if any(k in t for k in ("债", "国债", "信用债", "利率", "短债", "城投")):
        return "etf_bond"
    if any(k in t for k in ("黄金", "豆粕", "原油", "商品", "有色", "能源", "白银")):
        return "etf_commodity"
    if any(k in t for k in ("QDII", "qdii", "纳指", "标普", "恒生", "港股", "日经", "美国", "德国", "法国", "越南", "沙特")):
        return "etf_cross"
    if any(
        k in t
        for k in (
            "沪深300",
            "中证500",
            "中证1000",
            "上证50",
            "创业板",
            "科创50",
            "A500",
            "中证800",
            "全指",
            "MSCI",
        )
    ):
        return "etf_broad"
    if any(k in t for k in ("白酒", "消费", "医药", "医疗", "半导体", "芯片", "新能源", "光伏", "银行", "证券", "军工", "科技", "机器人", "煤炭", "钢铁", "地产", "传媒", "游戏")):
        return "etf_sector"
    if "ETF" in t.upper() or "指数" in t:
        return "etf_broad"
    return "etf_other"
