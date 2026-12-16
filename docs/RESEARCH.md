# 开源调研摘要

调研日期：2026-03-13。用于支撑 `TECH_DESIGN.md` 的选型依据。

## 1. 数据源

| 方案 | 许可/成本 | 覆盖 | 结论 |
|------|-----------|------|------|
| [AKShare](https://github.com/akfamily/akshare) | 免费 | A 股、ETF、公募净值/列表最全 | **主数据源** |
| [Tushare Pro](https://tushare.pro) | 积分制 | 日线、每日指标、财报、基金净值质量好 | **可选增强源** |
| BaoStock | 免费 | 日线稳定 | 行情降级备源 |
| 腾讯/新浪行情接口 | 免费 | ETF/股票日线备源 | 降级链路 |

## 2. 一体化 / 数据湖项目

| 项目 | 亮点 | 对本项目的借鉴 |
|------|------|----------------|
| [CNEquity](https://github.com/rootSunc/CNEquity) | DuckLake + Parquet，PIT、退市、ETF profiles | 数据契约、覆盖台账、增量水位 |
| [QFO-Quant-Platform](https://github.com/yeh2017/QFO-Quant-Platform) | Tushare 主 + AkShare 备，股票/ETF 同步与选股 | 数据中台与强制补历史 |
| [quanti](https://github.com/coo-moon/quanti) | 交易日感知后台同步、一票一源、doctor | 盘后守护、混源禁止、体检 |
| [quant-toolkit](https://github.com/SteelUnion/quant-toolkit) | 全市场日线 + 三因子选股 | 轻量因子打分 |
| [etf-quant](https://github.com/yansongwel/etf-quant) | ETF 多因子、轮动、推荐 Dashboard | ETF 推荐链路 |
| [Sequoia-X](https://github.com/sngyai/Sequoia-X) | 盘后选股 + 飞书推送 | 推送闭环 |
| [ashare-mcp](https://github.com/CharmYue/ashare-mcp) | AkShare MCP + 多源降级 | Provider 降级模式 |
| [microsoft/qlib](https://github.com/microsoft/qlib) | Alpha158 + LightGBM | **二期** ML 选股（自备数据） |

## 3. 任务队列（非 Celery）

在「Go 入队 + Python 消费」的多语言约束下：

| 方案 | 说明 | 适配 |
|------|------|------|
| **Redis Streams + Consumer Group** | 语言无关 JSON 协议，原生 Docker 友好 | **推荐** |
| ARQ / RQ | Python 侧成熟，Go 入队需兼容其 key 格式 | 次选 |
| asynq | Go 侧优秀，Python 消费不自然 | 不适合主链路 |
| Celery | 用户明确排除 | 不用 |

## 4. 关键结论

没有单一开源仓库同时满足：全 A + ETF/公募、MySQL、Go API、Python 同步、可解释推荐。采用 **自建 Alpha Radar**，数据与因子思路复用上述开源实践，存储与服务按本仓库技术约束实现。
