# Alpha Radar 股票 / 基金推荐能力改造技术方案

> 版本：2026-12-13  
> 范围：研究输出向推荐系统（非交易执行）  
> 约束：MySQL + Go API + Python sync/analyzer + Redis Streams + Web

---

## 1. 现状与问题

| 维度 | 现状 | 问题 |
| --- | --- | --- |
| 因子 | rules-v3：估值/质量/成长行业内排名 + 动量/流动/风险全市场 z | 权重固定；无 IC/ICIR 验证；无市值中性；无因子衰减监控 |
| 行业 | 原二级行业混用；已补申万一级字段 `industry_l1` | 打分与展示需全面切到一级；二级仅作明细 |
| 数据 | 日线/净值强制从上市日起补数中 | 全市场历史长尾仍在补；ETF/基金净值窗口不齐 |
| 评价 | 仅截面得分 + 置信度 | 无前瞻收益、分层回测、换手、费后夏普 |
| 基金 | 收益/回撤/费率简单合成 | 缺风格暴露、持仓重合、同类排名、信息比率 |

---

## 2. 业界与开源调研结论

### 2.1 开源项目（可借鉴能力）

| 项目 | 星数量级 | 可借鉴点 | 对本项目建议 |
| --- | --- | --- | --- |
| [microsoft/qlib](https://github.com/microsoft/qlib) | 50k+ | 数据管道、因子/模型、回测、组合；RD-Agent 自动挖因子 | **中长期核心参考**：因子研究与回测框架对齐其 Handler/Dataset/Backtest 抽象，不必整库迁入 |
| [quantopian/alphalens](https://github.com/quantopian/alphalens) | 4.5k | 因子 tear sheet：收益、IC、换手、分组 | **短期必做**：对每个候选因子产出 IC/ICIR/分层单调性报告 |
| [skfolio/skfolio](https://github.com/skfolio/skfolio) | 2.7k | 组合优化、风险模型、约束 | 推荐榜 → 模拟组合时用约束（行业/换手上限） |
| [0xfdf/toraniko](https://github.com/0xfdf/toraniko) | 1k | Barra 风格特征因子风险模型 | 行业+市值+风格中性化参考实现 |
| [vnpy/vnpy](https://github.com/vnpy/vnpy) | 高 | 国内行情/交易全链路 | 本项目研究向，不接实盘；仅作数据源/工程化对照 |
| awesome-systematic-trading | 策展 | 回测、执行、数据库清单 | 选型时对照，避免重复造轮子 |

### 2.2 A 股业界标准流程（定性 + 定量）

业界多因子选股的共识链路：

1. **股票池**：剔除 ST / 停牌 / 上市不足 N 日 / 流动性过低；可选中证 800、全 A 可交易池。  
2. **因子定义**：价值（EP/BP/SP/CFP）、质量（ROE/ROA/毛利率/应计）、成长（营收/净利同比、SUE）、动量（12-1M）、低波、规模、流动性。  
3. **预处理**：去极值（MAD/分位缩尾）→ 缺失处理 → **行业中性**（申万一级 z-score 或回归残差）→ 可选市值中性。  
4. **检验**：Rank IC、ICIR、分层收益单调性、换手、多空与纯多头；样本外与不同市态稳健性。  
5. **合成**：等权 / ICIR 动态加权 / 机器学习（LightGBM 等，Qlib 范式）。  
6. **组合**：TopN 等权或优化；行业暴露约束；下一交易日执行假设。  
7. **披露**：研究结论 + 风险标签；**不构成投资建议**。

中证研究等结论要点：多数因子超额主要来自**行业内选股**；价值/低波/成长的多空端受益于行业中性；纯多头有时受益于行业暴露——因此推荐产品应**同时展示「行业中性得分」与「行业择时暴露」**，避免把行业 beta 伪装成 alpha。

基金侧业界标准：

- 同类排名（晨星/银河风格箱或中信一级）  
- 收益：1M/3M/6M/1Y/3Y，年化、最大回撤、Calmar、Sharpe、信息比率  
- 风险：波动、下行波动、跟踪误差（相对基准）  
- 定性：经理稳定性、规模突变、费率、持仓集中度、风格漂移  

---

## 3. 目标架构

```
┌─────────────┐   jobs    ┌──────────────┐   factors   ┌────────────────┐
│ sync-worker │ ───────▶ │   MySQL      │ ◀────────── │ analyzer       │
│ bars/nav/   │           │ instruments │             │ factor lab     │
│ financials  │           │ daily_bars  │             │ IC/backtest    │
└─────────────┘           │ fund_nav    │             │ recommend-v4   │
                          │ factor_*    │             └────────┬───────┘
                          └──────┬──────┘                      │ snapshot
                                 │                             ▼
                          ┌──────▼──────┐              recommendation_*
                          │   Go API    │ ◀────────────────────┘
                          └──────┬──────┘
                                 ▼
                          ┌─────────────┐
                          │ Web 工作台  │  申万一级筛选 / 过程透明 / 回测卡
                          └─────────────┘
```

### 3.1 数据层改造

| 表 / 字段 | 用途 |
| --- | --- |
| `instruments.industry_l1` | 申万一级（已落地） |
| `factor_definition` | 因子元数据：名称、方向、中性化方式、衰减 |
| `factor_value` | `(as_of, symbol, factor_id, raw, z, ic_eligible)` |
| `factor_ic_daily` | 日度 Rank IC / 前瞻收益 horizon |
| `recommendation_snapshot` | 扩展：pool、horizon、cost 假设、模型版本 |
| `backtest_run` / `backtest_nav` | 推荐组合纸面回测 |

日线 / 净值：**强制从 `list_date` / `found_date` 起全量**；watermark 仅用于增量；缺口巡检任务每日输出「上市日与首根 K 线偏离 > 5 日」清单。

### 3.2 因子库（股票）

| 大类 | 因子 | 方向 | 中性化 |
| --- | --- | --- | --- |
| 价值 | EP、BP、SP、股息率 | 高好 | 申万一级 |
| 质量 | ROE、ROA、毛利率、负债率（反向） | 视方向 | 申万一级 |
| 成长 | 营收同比、净利同比、SUE | 高好 | 申万一级 |
| 动量 | ret_20/60/120，12-1M | 高好 | 全市场或一级 |
| 低波 | vol_20/60、mdd_60 | 低好 | 全市场 |
| 流动性 | 成交额、换手 | 适度 | 全市场 |
| 规模 | ln(市值) | 研究可配 | 一级内 |

合成：**默认 ICIR 滚动加权（120 日）**；兜底等权。模型版本 `rules-v4`。

### 3.3 因子库（基金 / ETF）

| 大类 | 指标 |
| --- | --- |
| 业绩 | 多窗口收益、同类分位 |
| 风险 | 波动、最大回撤、下行波动 |
| 性价比 | Sharpe、Calmar、费率惩罚 |
| 稳健 | 规模、经理任期、风格漂移代理 |
| ETF 增强 | 跟踪误差、折溢价、流动性 |

---

## 4. 推荐引擎改造（rules-v4）

### 4.1 评分

```
score = Σ w_i(t) · z_i
w_i(t) = max(ICIR_i, 0) / Σ max(ICIR_j, 0)   # 滚动 120 日，horizon=20
```

- 股票：行业中性在申万一级内完成。  
- 置信度：有效因子覆盖率 × IC 样本充分度。  
- 理由：保留定量输入 + 相对行业中位数（PE/PB/ROE）。  
- 风险：波动/回撤分档 + 估值极端 + 流动性告警。

### 4.2 评价闸门（上线门槛）

单因子进入合成池需同时满足（建议初值，可调）：

- Rank IC 均值 > 0.02（或方向正确后绝对值）  
- ICIR > 0.3  
- 最近 3 年分层多空年化 > 交易成本假设  
- 与库内已有因子相关性 < 0.7（降冗余）

### 4.3 回测与「说服力」面板

对每个模型版本自动生成：

1. Top40 等权、月度调仓、下一开盘执行  
2. 相对中证全指 / 沪深 300 超额  
3. 最大回撤、换手、费后夏普  
4. 分年度、分牛熊稳健性  

Web 推荐详情增加「纸面回测摘要」卡片（研究用，非收益承诺）。

---

## 5. 实施路线图

### Phase A — 数据与行业（1–2 周）✅ 部分完成

- [x] `industry_l1` 申万一级回填与筛选  
- [x] 强制历史日线从上市日起（进行中）  
- [x] 缺口巡检 job（`doctor` / `hist_gap`）+ ETF 缺口统计  
- [x] 财务对齐披露日（`ann_date` PIT，防前视）

### Phase B — 因子实验室（2–3 周）

- [x] `factor_*` 表与批量计算（`factor_compute` / `factor_ic`）  
- [x] Alphalens 风格 IC 报告（`GET /factors/ic-summary` + 概览页）  
- [x] 行业 + 市值中性化工具函数  
- [x] rules-v4 ICIR 合成替换固定权重

### Phase C — 基金专用模型（2 周）

- [x] 同类池划分（股票型/混合/债基/指数）  
- [x] 同类分位 + 费率惩罚  
- [x] ETF 跟踪误差与折溢价代理（无 IOPV 时用残差波动 / MA20）

### Phase D — 回测与工作台（2 周）

- [x] 纸面回测服务（`paper_backtest` → `backtest_run`/`nav`）  
- [x] 概览：回测卡、因子 IC 摘要；推荐页一级筛选（已有）  
- [x] 医生项：历史覆盖率、因子失效告警（IC alerts）

### Phase E — 可选增强（之后）

- [x] Qlib Dataset 适配层（`research_export` → `data/research/qlib_panel`，无需安装 qlib）  
- [x] LightGBM 非线性合成（`ml_train`/`ml_score`，时间切分+purge，模型 `lgb-v1` 研究轨）  
- [x] 因子研究沙箱（`factor_sandbox`：确定性变换 + IC 闸门，不自动上线）

---

## 6. 与当前代码的映射

| 模块 | 路径 | 改造要点 |
| --- | --- | --- |
| 推荐 | `services/analyzer/app/recommend/engine.py` | v4：ICIR 权重；`industry_l1` 中性 |
| 因子 | `services/analyzer/app/factors/engine.py` | 扩展因子；中性化；写入 `factor_value` |
| 同步 | `services/sync-worker/app/jobs/handlers.py` | 缺口强制补数；上市日起点 |
| API | `services/api/internal/repo/market.go` | 一级行业列表/映射（已做） |
| Web | `web/public/*` | 一级滚动选择器；去噪声元数据（已做） |

---

## 7. 风险与合规

- 输出保持「研究输出，不构成投资建议」。  
- 禁止把回测收益写成预期收益；展示费后与样本外。  
- 财务因子必须按公告日对齐，杜绝前视偏差。  
- 不接入实盘下单；与 vnpy 类执行框架隔离。

---

## 8. 成功标准（验收）

1. 全 A 可交易池：上市日至最新日线覆盖率 ≥ 98%（允许停牌空洞）。  
2. 板块筛选仅为申万 31 个一级 + 未分类。  
3. 推荐模型有可复现的 IC 报告与至少 3 年纸面回测。  
4. 单标的详情能解释：得分来源、行业相对位置、主要风险、历史样本起点。  
5. 基金/ETF 推荐有同类分位，而非仅绝对收益排序。

---

## 9. 参考资料

- 申万行业分类 2021：一级 31 / 二级 134  
- 中证：策略指数收益来源——因子溢价 vs 行业暴露  
- DolphinDB / BigQuant：行业中性多因子与 ICIR 动态加权教程  
- Qlib 论文与文档；Alphalens tear sheet；skfolio / toraniko 风险模型
