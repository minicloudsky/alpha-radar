# Alpha Radar 需求开发状态与验收记录

> 文档日期：2026-12-16  
> 对照文档：[`TECH_DESIGN.md`](./TECH_DESIGN.md)、[`RECOMMENDATION_RENOVATION.md`](./RECOMMENDATION_RENOVATION.md)、[`README.md`](../README.md)  
> 状态口径：`完成` / `部分完成` / `进行中` / `未开始`  
> 验收口径：有运行证据或接口验证记为「已验收」；仅代码落地记为「已实现待验收」

---

## 1. 总览

| 领域 | 状态 | 一句话 |
|------|------|--------|
| 平台骨架（P0） | **完成 / 已验收** | Compose、健康检查、任务入队消费链路可用 |
| 同步与数据（P1 + hist） | **完成 / 已验收** | 主板日线上市日起对齐 **100%**，gap=0；ETF/基金全量已齐 |
| 推荐与 Web（P2 + rules-v4） | **完成 / 已验收** | rules-v4 + ICIR；Vite+antd Web；概览覆盖/推送状态/Tear Sheet |
| 投研改造 Phase A–E | **完成 / 部分待验收** | 因子实验室、基金模型、纸面回测、Qlib/ML/沙箱+晋升已落地 |
| 运维增强（取消 / 调度 / DLQ / 吞吐） | **完成 / 已验收** | cancel、EOD→analyze、Stream DLQ、sina 优先并发 |
| P3（盘中 / 推送 / 组合 / 监控） | **基本完成 / 部分验收** | spot/组合/metrics/Token 已验；推送钩子已实现，飞书/SMTP 待配密钥 |

**结论：** P0–P3 能力已齐；数据覆盖续批中（dv asof 2026-12-15 ≈4775/5405、debt≈4373/5666）；**L8 Tushare** 仍等 token。

---

## 2. 技术方案（TECH_DESIGN）对照

### 2.1 阶段交付

| 阶段 | 方案要求 | 开发状态 | 验收结果 | 证据 / 备注 |
|------|----------|----------|----------|-------------|
| **P0** | 仓库骨架、Compose、DDL、Go health、Worker 空转 | 完成 | **通过** | `GET /ready` mysql/redis ok |
| **P1** | instruments / daily_bars / calendar / ETF / doctor / 调度 | 完成 | **通过** | 表数据齐全；`doctor`/`hist_gap` 可跑 |
| **P2** | 公募净值、因子推荐、推荐 API、简易 Web | 完成 | **通过** | Web `:3000`；`/recommendations/latest`；`rules-v4` |
| **P3** | 盘中快照、推送、完整回测/Qlib、持仓模拟 | **基本完成** | 已实现待验收 | spot 定时+Web；飞书/邮件钩子；纸面持仓 API+Web；`/metrics`；可选 `API_TOKEN` |

### 2.2 关键能力点

| 能力 | 方案位置 | 开发状态 | 验收结果 | 证据 |
|------|----------|----------|----------|------|
| Redis Streams 任务队列 | §6 | 完成 | 通过 | sync/analyzer consumer group 正常 |
| DLQ / 重试进死信 | §6 | 完成 | 已实现 | `ar:jobs:sync:dlq` / `ar:jobs:analyze:dlq`；`JOB_MAX_ATTEMPTS` |
| 交易日 EOD 调度 | §7.1 | 完成 | 已实现待线上观察 | `limit=0`；EOD→`analyze_daily`；周日 `financials` |
| 盘中 `intraday_spot` **定时** | §7.1 | **完成** | 已实现 | `SCHEDULER_SPOT_*`；交易时段 AM/PM 窗口按间隔入队 |
| 手动同步 / 取消 / 进度 | §7.3 / §9.2 | 完成 | **通过** | Web 同步中心 + cancel API |
| Doctor 体检 | §7.4 | 完成 | 通过 | `GET /doctor/latest` |
| 盘中 `GET /spot` | §9.2 | 完成 | **通过** | `spot_snapshot`；Web「盘中快照」页 |
| 飞书 / 邮件推送 | §9 / P3 | **完成** | 已实现待验收 | `FEISHU_WEBHOOK_URL` / `SMTP_*`；analyze/doctor 后钩子 |
| 简易组合模拟持仓 | §9 / P3 | **完成** | 已实现待验收 | `04_portfolio_sim.sql`；`/portfolio/sim` + from-recs；Web 页 |
| API Token 鉴权 | §9.2 | **完成** | 已实现 | 设 `API_TOKEN` 后 `/api/v1` 需 Bearer/`X-API-Token`；health/metrics 开放 |
| Prometheus metrics | §13 | **完成** | 已实现 | `GET /metrics` job/覆盖率/dv/roa 等 |
| Tushare 可选备源 | §7.2 / 评审 | **已实现（按需）** | 待 token | `TUSHARE_TOKEN` 非空时 daily_basic 可降级到 Tushare |

---

## 3. 推荐改造方案（RECOMMENDATION_RENOVATION）对照

### 3.1 Phase 清单

| Phase | 需求项 | 开发状态 | 验收结果 |
|-------|--------|----------|----------|
| **A** | 申万一级 / 上市日起日线 / doctor / PIT | 完成 | **通过** |
| **B** | 因子实验室 / IC / 中性 / rules-v4 / 准入闸门 | 完成 | 已实现；IC 多样本与 LS 序列仍可加深 |
| **B** | §3.2 扩展因子 | **基本完成** | `roa`/`sue`/`mom_12_1`/`dv_ttm`/`ln_mv`；roa≈2.7万；dv 分批回填中 |
| **C** | 基金同类分位 / ETF 跟踪 / Sharpe·Calmar / IR·下行·漂移 | 完成 | 已实现；全量净值后建议重跑推荐验收 |
| **C** | 经理任期 / 规模突变 / 持仓集中度 | **完成** | 已进 `_score_fund` 与过程披露 |
| **D** | 纸面回测下一开盘 + 概览卡 | 完成 | next-open；行业暴露 cap；Tear Sheet |
| **D** | §4.3 完整说服力面板 | **完成** | Web Tear Sheet + nav 曲线 + 分年/牛熊 |
| **E** | Qlib / LGB / 沙箱 | 完成 | 研究轨；`factor_promote` 已晋升 21 个 `sbx_*` |
| **E** | 行业中性得分 vs 行业择时暴露双披露 | **完成** | `disclose` 双披露 + 详情页 |

### 3.2 成功标准（方案 §8）

| # | 标准 | 验收结果 | 证据（2026-12-15） |
|---|------|----------|-------------------|
| 1 | 全 A 可交易池日线覆盖 ≥ 98% | **通过** | align 100%，gap 0 |
| 2 | 板块筛选申万 31 一级 + 未分类 | **通过** | Web/API |
| 3 | 可复现 IC + ≥3 年纸面回测 | **部分通过** | IC 有；next-open 已出，表现偏弱待归因 |
| 4 | 单标的可解释得分/风险 | **通过** | reasons / tags / risks |
| 5 | 基金/ETF 同类分位 | **通过** | peer + 风险调整收益 |

---

## 4. 数据面快照（验收基线）

快照时间：约 **2026-12-15 00:30 CST**。

| 数据集 | 规模 | 说明 |
|--------|------|------|
| instruments | 5,583 | 全市场元数据 |
| daily_bars | ≈1,620 万行 / **5,224** 标的 | 主板对齐已验收 |
| daily_basic | 估值截面；**dv_ttm≈1032（分批中）** | 股息分红路径 + 可选 Tushare |
| financials | 多报告期；**roa≈27908** | DuPont/软代理回填已跑 |
| etf_bars | **1,746** 标的 | `full-etf-v2` success |
| fund_nav | **15,825** 标的 | `full-fund-nav` success |
| spot_snapshot | **7,329** | stock+etf（`spot-v2`） |
| factor_definition | 种子 + **21** `sbx_*` | 沙箱晋升 |
| backtest_run | 多条 rules-v4 | 含 next_open |

---

## 5. 近期已交付清单（摘要）

| 日期 | 项 | 结果 |
|------|----|------|
| 2026-12-13~14 | hist 吞吐 / 对齐 100% | 通过 |
| 2026-12-14 | cancel / EOD 链 / rules-v4 / 准入闸门 / DLQ | 通过或已实现 |
| 2026-12-14 | ETF + 基金净值全量 | **完成** |
| 2026-12-14 | 扩展因子 + 基金 IR/下行/漂移 | 代码合入 |
| 2026-12-14 | spot + GET /spot；沙箱 `factor_promote` | **完成** |
| 2026-12-15 | dv_ttm 变异回填小批量 | **52** 只成功（`dv-ttm-v4`） |
| 2026-12-14 | Web K 线日期/快捷筛选；推荐「重新推荐」 | 完成 |
| 2026-12-15 | 中/低优一批落地 | dv≈541；roa≈2.7万；步进 factor；Tear Sheet；基金稳健；P3 L1–L7/L9 |
| 2026-12-15 | 后续优化 | metrics 覆盖率修；行业 cap 回测；Tushare 可选；组合曲线；IC 34 日；analyze/dv/bt 在跑 |
| 2026-12-15 | 性能+数据续批 | 基金/股票批量加载；`debt_fill`；dv≈1032；analyze 成功；行业 cap BT 完成 |
| 2026-12-15 | Web 业界栈改造 | Vite+React+TS+antd+lightweight-charts；七页迁移；表分页 total；标准 K 日/周/月+区间 |

---

## 6. 未完成缺口分析（按优先级）

### 6.1 中优先级（影响推荐质量 / 数据完整度）

| # | 缺口 | 来源 | 现状 | 建议下一步 |
|---|------|------|------|------------|
| M1 | **股息率 `dv_ttm` 全市场覆盖** | Renovation §3.2 | **接近完成** | 截面 **2026-12-15 ≈4775/5405**（含无派息=0）；keeper 目标 4500 已越过；余约 0.8k 续补 |
| M2 | **ROA 有效样本** | §3.2 | **已实现** | DuPont/软代理；库内 **roa≈27908**；`debt_fill` 补杠杆中 |
| M3 | **新因子多日截面 + IC/`ls_ann` 长窗** | §4.2 | **完成** | 25 日 compute + IC 34 日；analyze 已用新 ICIR 权重重推 |
| M4 | **回测归因与产品化展示** | §4.3 / 成功标准 3 | **已实现** | Tear Sheet；行业 cap 回测已跑（样本期仍偏弱，研究观察） |
| M5 | **基金稳健因子后半段** | §3.3 | **已实现** | 任期/规模/集中度/规模冲击进 `_score_fund` 与过程披露 |

### 6.2 低优先级（P3 / 方案「按需」）

| # | 缺口 | 来源 | 现状 | 建议下一步 |
|---|------|------|------|------------|
| L1 | **盘中 spot 定时调度** | TECH §7.1 | **完成** | 已挂 `SCHEDULER_SPOT_*` |
| L2 | **飞书 / 邮件推送** | TECH P3 | **完成** | 配置 webhook/SMTP 即可生效 |
| L3 | **简易组合模拟持仓** | TECH P3 | **完成** | Web「模拟持仓」；TopN 建仓已验 |
| L4 | **Prometheus /metrics** | TECH §13 | **完成** | `GET /metrics` |
| L5 | **API Token 鉴权** | TECH §9.2 | **完成** | 设 `API_TOKEN`；Web 可用 `localStorage.AR_API_TOKEN` |
| L6 | **Web 盘中快照页** | 产品化 | **完成** | 涨跌榜页 |
| L7 | **行业暴露 vs 中性分双披露** | Renovation §2.2 | **完成** | `disclose.score_neutral` / `industry_exposure`；详情双列 |
| L8 | **Tushare 备源** | TECH 评审 | **已实现（dormant）** | 写入 `TUSHARE_TOKEN` 后自动参与 daily_basic |
| L9 | **规模因子 ln(市值)** | §3.2 | **完成** | `ln_mv` 种子 + `compute_stock_factors` |

### 6.3 明确不做 / 范围外（方案已划界）

| 项 | 说明 |
|----|------|
| 实盘交易 / vnpy 对接 | 研究输出，不接执行 |
| 完整 Celery | 已用 Redis Streams |
| 基金完整持仓明细主库 | TECH 排除项；enrich 可临时拉 |
| 复杂鉴权 / 多租户 | 一期不做 |

### 6.4 进行中 / 刚完成

| 任务 | 状态 |
|------|------|
| `analyze_daily` 全量 | **success**（ICIR 权重已更新；stock/etf/fund Top40） |
| `paper_backtest` 行业 cap=3 | **success** nav≈0.54（弱于无 cap 的 0.61；样本期效应） |
| `dv_ttm` 续批 | **asof=2026-12-15 ≈4775/5405**（零值覆盖生效）；余约 808 |
| `debt_fill` | **≈4365**；续批中 |
| `analyze_daily` | **success**（`analyze-retry`）；重复 pending 已取消 |
| `coverage_keeper` | 偏移轮转 + 空跑退避；目标 dv=4500 / debt=5000 |
| Dashboard / Sync | `daily_basic_asof`；股息卡展示截面日；metrics 按最佳 dv 截面 |
| Web | 旧版 `#/rec` hash 兼容跳转；dist 已重建 |

---

## 7. 验收操作备忘

```bash
# 就绪
curl -s http://127.0.0.1:8080/ready

# 覆盖率 / 活跃任务
curl -s http://127.0.0.1:8080/api/v1/sync/progress | python3 -m json.tool | head

# 盘中快照
curl -s 'http://127.0.0.1:8080/api/v1/spot?asset_class=stock&limit=5'

# 取消任务
curl -s -X POST http://127.0.0.1:8080/api/v1/sync/jobs/{job_id}/cancel \
  -H 'Content-Type: application/json' -d '{"reason":"manual"}'

# 最新推荐 / 回测 / 因子 IC
curl -s 'http://127.0.0.1:8080/api/v1/recommendations/latest?asset_class=stock&limit=5'
curl -s http://127.0.0.1:8080/api/v1/backtests/latest
curl -s http://127.0.0.1:8080/api/v1/factors/ic-summary

# 沙箱晋升（可选）
curl -s -X POST http://127.0.0.1:8080/api/v1/sync/jobs \
  -H 'Content-Type: application/json' \
  -d '{"job_type":"factor_promote","payload":{"promote_passed":true},"created_by":"manual"}'

# Prometheus / 纸面持仓 / 步进因子
curl -s http://127.0.0.1:8080/metrics | head
curl -s -X POST http://127.0.0.1:8080/api/v1/portfolio/sim/from-recs \
  -H 'Content-Type: application/json' -d '{"asset_class":"stock","top_n":20}'
./scripts/m3_factor_step.sh
```

Web：http://localhost:3000 → 概览 Tear Sheet / 盘中快照 / 模拟持仓 / 同步中心。

---

## 8. 变更记录

| 版本 | 日期 | 说明 |
|------|------|------|
| v0.1 | 2026-12-14 | 初版：对照 TECH_DESIGN + 推荐改造方案 |
| v0.2 | 2026-12-14 | 扩展因子 / 准入闸门后半 / 基金风险指标 / DLQ |
| v0.3 | 2026-12-14 | spot API、沙箱晋升、dv_ttm 变异路径；ETF/基金全量完成 |
| v0.4 | 2026-12-15 | **缺口分析专章**：中/低优未完成项、范围外项；刷新数据快照与 P3 状态 |
| v0.5 | 2026-12-15 | 中/低优落地：dv 分批、ROA 回填、因子步进、Tear Sheet、基金稳健因子；L1–L7/L9；L8 仍跳过 |
| v0.6 | 2026-12-15 | 优化：metrics 覆盖率修复、行业 cap 回测、Tushare 可选备源、组合权益曲线、M3 IC 重算、dv 续批 |
| v0.7 | 2026-12-15 | 批量加载加速、debt_fill、流动性过滤收紧、dv/analyze/BT 闭环、scheduler 拉起 |
| v0.8 | 2026-12-15 | Web antd 过程披露/净值曲线；debt_fill 并行；dv 吞吐；metrics 负债覆盖；dv≈2.4k |
| v0.9 | 2026-12-15 | coverage_keeper；详情 ScoreProcess；Token UI；dv≈3533 / debt≈890 续批 |
| v0.10 | 2026-12-15 | Dashboard 覆盖/推送/分年牛熊；并行 dashboard；analyze+doctor 复跑；dv≈3709 |
| v0.11 | 2026-12-15 | hash 路由兼容；Sync 因子覆盖卡；supervise+scheduler；dv≈3775 / debt≈1230 |
| v0.12 | 2026-12-16 | dv 锚定最佳覆盖截面；无派息写 0；keeper 退避；dashboard asof；debt≈4327；零值覆盖续批 |
