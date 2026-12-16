# Alpha Radar 完整技术方案

| 项 | 内容 |
|----|------|
| 项目名 | **alpha-radar**（阿尔法雷达） |
| 路径 | `~/codes/alpha-radar` |
| 文档版本 | v0.2 |
| 状态 | **待评审** — 确认后开始实现 |
| 更新日期 | 2026-03-13 |

> 免责声明：本系统输出仅供研究参考，不构成任何投资建议。

---

## 1. 目标与范围

### 1.1 产品目标

1. **数据同步**：每日同步上交所、深交所全部 A 股的行情与基本面（涨跌幅、成交额、估值等），以及中国公募基金、ETF 详细数据；支持定时与手动同步。
2. **投研推荐**：基于估值、行情、成交量等金融因子做定性过滤 + 定量打分，产出可解释的推荐标的（股票 / ETF / 主动基金）。

### 1.2 一期范围（MVP）

| 纳入 | 暂缓 / 分期 |
|------|----------------|
| 沪深 A 股日线 + 每日估值指标 | 北交所 |
| 财务报表核心指标（ROE、同比等） | 分钟线 / Tick |
| 场内 ETF/LOF 行情 | 基金完整持仓明细 |
| 股票型 / 混合型主动公募净值 | 全市场货币/债券等全品类公募 |
| 盘后增量同步 + 可选盘中快照 | 实盘交易 / 自动下单 |
| 规则多因子推荐 + REST API + CLI | **简易 Web → P2** |
| — | Qlib/ML、完整回测、飞书推送 → P3+ |

### 1.3 「实时」口径

- **主路径**：交易日盘后增量同步（日线、指标、净值）— 可靠、可审计。
- **辅路径**：盘中延迟快照（涨跌幅、成交额等）写入缓存表，**不覆盖**正式日线。
- 开源免费源无法提供交易所级无延迟 Tick；本方案不承诺 Level-2。

---

## 2. 已确认技术约束

| 决策点 | 选择 |
|--------|------|
| 数据库 | **MySQL** |
| API 层 | **Go** |
| 数据同步 / 因子计算 | **Python**（AKShare / Tushare 生态） |
| 部署 | **本地 Docker Compose**，数据目录**绑定挂载到宿主机磁盘** |
| 任务队列 | **Redis**（Streams），**不使用 Celery** |
| 数据源 | AKShare 主 + Tushare 可选增强 + BaoStock/腾讯·新浪降级 |
| 基金一期 | ETF/LOF + 股票型/混合型主动基金 |
| 交付 | P0–P1：REST API + CLI；**P2：简易 Web** |
| DDL 规范 | 全表 `created_at`/`updated_at`；**全字段 COMMENT**；**禁止外键**；日期用 `DATE`/`DATETIME` |

---

## 3. 总体架构

```
                    ┌──────────────────────┐
                    │   Web (Next.js/静态)  │
                    └──────────┬───────────┘
                               │ HTTP
                    ┌──────────▼───────────┐
                    │   Go API Gateway      │
                    │   · 查询/推荐         │
                    │   · 手动触发同步      │
                    │   · 任务状态          │
                    │   · 健康检查          │
                    └─────┬──────────┬─────┘
                          │          │
              ┌───────────▼──┐   ┌───▼──────────────┐
              │    MySQL     │   │  Redis            │
              │  主数据/水位  │   │  Streams 任务队列 │
              │  推荐快照     │   │  盘中快照缓存     │
              └───────▲──────┘   └───┬──────────────┘
                      │              │ XREADGROUP
         ┌────────────┴──────────────▼────────────┐
         │         Python Workers                  │
         │  sync-worker   │   analyzer-worker      │
         │  拉数/落库/体检 │   因子/打分/写推荐     │
         └────────────┬───────────────────────────┘
                      │
         ┌────────────▼───────────────────────────┐
         │  Provider 适配层                        │
         │  AKShare → BaoStock/Sina → Tushare(opt) │
         └────────────────────────────────────────┘

定时：scheduler 容器（或 API 内嵌 cron）按交易日历
向 Redis Streams 投递 daily_eod / fund_nav / analyze 任务
```

### 3.1 服务拆分

| 服务 | 语言 | 职责 |
|------|------|------|
| `api` | Go | REST、鉴权（可选）、入队、读库查询 |
| `sync-worker` | Python | 消费同步任务、多源拉取、写 MySQL、更新水位 |
| `analyzer` | Python | 消费分析任务、算因子、写推荐结果 |
| `scheduler` | Go 或轻量脚本 | 交易日定时投递任务 |
| `mysql` / `redis` | 官方镜像 | 存储与队列 |
| `web`（**P2**） | TypeScript | 同步按钮、任务进度、推荐列表、标的详情 |

### 3.2 为何这样拆

- Go 扛查询与并发入队，延迟低、资源占用小。
- Python 独占金融数据生态（pandas / akshare / tushare），避免在 Go 里重造爬虫适配。
- Redis Streams 语言无关，Go `XADD`、Python `xreadgroup`，无需 Celery。

---

## 4. 仓库目录规划

```
alpha-radar/
├── README.md
├── docs/
│   ├── TECH_DESIGN.md          # 本文档
│   └── RESEARCH.md             # 开源调研
├── deploy/
│   ├── docker-compose.yml
│   ├── .env.example
│   ├── mysql/init/             # 建库建表 SQL
│   └── nginx/                  # 可选反向代理
├── services/
│   ├── api/                    # Go module: github.com/.../alpha-radar/api
│   │   ├── cmd/server/
│   │   ├── internal/
│   │   │   ├── handler/
│   │   │   ├── service/
│   │   │   ├── repo/
│   │   │   ├── queue/          # Redis Streams producer
│   │   │   └── config/
│   │   ├── go.mod
│   │   └── Dockerfile
│   ├── sync-worker/
│   │   ├── app/
│   │   │   ├── providers/      # akshare / tushare / baostock
│   │   │   ├── jobs/
│   │   │   ├── db/
│   │   │   ├── quality/        # doctor
│   │   │   └── worker.py       # Streams consumer
│   │   ├── pyproject.toml
│   │   └── Dockerfile
│   ├── analyzer/
│   │   ├── app/
│   │   │   ├── factors/
│   │   │   ├── screener/
│   │   │   ├── recommend/
│   │   │   └── worker.py
│   │   ├── pyproject.toml
│   │   └── Dockerfile
│   └── scheduler/
│       ├── cmd/scheduler/
│       └── Dockerfile
├── web/                        # 简易前端（P2 再落地）
├── data/                       # 宿主机持久化根目录（gitignore，Compose 绑定挂载）
│   ├── mysql/
│   ├── redis/
│   └── logs/
├── scripts/
│   ├── sync_manual.sh
│   └── doctor.sh
└── Makefile
```

---

## 5. 数据模型（MySQL）

### 5.0 DDL 强制规范

| 规则 | 要求 |
|------|------|
| 字符集 / 引擎 | `utf8mb4` / `utf8mb4_unicode_ci`，InnoDB |
| 审计字段 | **每张表**必须含 `created_at`、`updated_at`（`DATETIME(6)`，默认当前时间；`updated_at` 随行更新） |
| 字段注释 | **每个字段**必须有 `COMMENT`；表本身有 `COMMENT` |
| 外键 | **禁止** `FOREIGN KEY`；关联仅应用层维护，用普通索引加速查询 |
| 日期类型 | 业务日用 `DATE`；时刻/审计用 `DATETIME(6)`；**不使用** `TIMESTAMP`（避免时区隐式转换） |
| 分区 | 时序大表可按 `trade_date`/`nav_date` 按年或按月 RANGE 分区（实现阶段按数据量定） |

公共列约定：

```sql
created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间'
```

### 5.1 公共 / 元数据

```sql
CREATE TABLE trading_calendar (
  id              BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  cal_date        DATE         NOT NULL COMMENT '日历日期',
  exchange        VARCHAR(8)   NOT NULL DEFAULT 'SSE' COMMENT '交易所代码：SSE上交所/SZSE深交所',
  is_open         TINYINT(1)   NOT NULL COMMENT '是否交易日：1是0否',
  pretrade_date   DATE         NULL COMMENT '上一交易日',
  created_at      DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
  updated_at      DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_cal_exchange (cal_date, exchange),
  KEY idx_is_open_date (is_open, cal_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='交易日历';

CREATE TABLE sync_watermark (
  id                  BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  dataset             VARCHAR(64)  NOT NULL COMMENT '数据集名称：daily_bars/daily_basic/fund_nav等',
  symbol              VARCHAR(16)  NOT NULL DEFAULT '*' COMMENT '证券代码；*表示全市场水位',
  last_success_date   DATE         NULL COMMENT '最近一次成功同步到的业务日期',
  source              VARCHAR(32)  NOT NULL COMMENT '数据来源：akshare/tushare/baostock等',
  created_at          DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
  updated_at          DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_dataset_symbol (dataset, symbol)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='同步水位表';

CREATE TABLE sync_job (
  id              BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  job_id          CHAR(36)     NOT NULL COMMENT '任务UUID，与Redis消息一致',
  job_type        VARCHAR(32)  NOT NULL COMMENT '任务类型：daily_eod/fund_nav/manual_sync/analyze_daily/doctor等',
  payload_json    JSON         NOT NULL COMMENT '任务参数JSON',
  status          VARCHAR(16)  NOT NULL COMMENT '状态：pending/running/success/failed/cancelled',
  progress        INT          NOT NULL DEFAULT 0 COMMENT '进度百分比0-100',
  message         VARCHAR(512) NULL COMMENT '进度或状态摘要信息',
  error_detail    TEXT         NULL COMMENT '失败时的错误详情',
  created_by      VARCHAR(64)  NOT NULL DEFAULT 'system' COMMENT '创建人：system或用户标识',
  started_at      DATETIME(6)  NULL COMMENT '开始执行时间',
  finished_at     DATETIME(6)  NULL COMMENT '结束执行时间',
  created_at      DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
  updated_at      DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_job_id (job_id),
  KEY idx_status_created (status, created_at),
  KEY idx_job_type_created (job_type, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='同步与分析任务表';
```

### 5.2 股票

```sql
CREATE TABLE instruments (
  id              BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  symbol          VARCHAR(16)  NOT NULL COMMENT '证券代码，如600519.SH',
  code            VARCHAR(8)   NOT NULL COMMENT '六位数字代码，如600519',
  name            VARCHAR(64)  NOT NULL COMMENT '证券简称',
  exchange        VARCHAR(8)   NOT NULL COMMENT '交易所：SH上交所/SZ深交所',
  asset_type      VARCHAR(16)  NOT NULL DEFAULT 'stock' COMMENT '资产类型：stock等',
  industry        VARCHAR(64)  NULL COMMENT '所属行业',
  list_date       DATE         NULL COMMENT '上市日期',
  delist_date     DATE         NULL COMMENT '退市日期',
  is_st           TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '是否ST：1是0否',
  status          VARCHAR(16)  NOT NULL DEFAULT 'L' COMMENT '状态：L上市/D退市',
  created_at      DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
  updated_at      DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_symbol (symbol),
  KEY idx_exchange_status (exchange, status),
  KEY idx_code (code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='A股证券基础信息';

CREATE TABLE daily_bars (
  id              BIGINT        NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  symbol          VARCHAR(16)   NOT NULL COMMENT '证券代码，如600519.SH',
  trade_date      DATE          NOT NULL COMMENT '交易日期',
  open            DECIMAL(12,4) NOT NULL COMMENT '开盘价',
  high            DECIMAL(12,4) NOT NULL COMMENT '最高价',
  low             DECIMAL(12,4) NOT NULL COMMENT '最低价',
  close           DECIMAL(12,4) NOT NULL COMMENT '收盘价',
  pre_close       DECIMAL(12,4) NULL COMMENT '昨收价',
  pct_chg         DECIMAL(10,4) NULL COMMENT '涨跌幅(%)',
  vol             DECIMAL(20,2) NULL COMMENT '成交量',
  amount          DECIMAL(20,2) NULL COMMENT '成交额',
  turnover        DECIMAL(10,4) NULL COMMENT '换手率(%)',
  adj_factor       DECIMAL(16,8) NULL COMMENT '复权因子',
  source          VARCHAR(32)   NOT NULL COMMENT '数据来源',
  fetched_at      DATETIME(6)   NOT NULL COMMENT '数据采集时间',
  created_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
  updated_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_symbol_trade_date (symbol, trade_date),
  KEY idx_trade_date (trade_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='A股日线行情';

CREATE TABLE daily_basic (
  id              BIGINT        NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  symbol          VARCHAR(16)   NOT NULL COMMENT '证券代码，如600519.SH',
  trade_date      DATE          NOT NULL COMMENT '交易日期',
  pe_ttm          DECIMAL(16,4) NULL COMMENT '市盈率TTM',
  pb              DECIMAL(16,4) NULL COMMENT '市净率',
  ps_ttm          DECIMAL(16,4) NULL COMMENT '市销率TTM',
  dv_ttm          DECIMAL(16,4) NULL COMMENT '股息率TTM(%)',
  total_mv        DECIMAL(20,4) NULL COMMENT '总市值',
  circ_mv         DECIMAL(20,4) NULL COMMENT '流通市值',
  volume_ratio    DECIMAL(16,4) NULL COMMENT '量比',
  source          VARCHAR(32)   NOT NULL COMMENT '数据来源',
  fetched_at      DATETIME(6)   NOT NULL COMMENT '数据采集时间',
  created_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
  updated_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_symbol_trade_date (symbol, trade_date),
  KEY idx_trade_date (trade_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='A股每日估值与指标';

CREATE TABLE financials (
  id              BIGINT        NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  symbol          VARCHAR(16)   NOT NULL COMMENT '证券代码，如600519.SH',
  end_date        DATE          NOT NULL COMMENT '报告期截止日期',
  ann_date        DATE          NULL COMMENT '公告日期（PIT点-in-time口径）',
  roe             DECIMAL(16,4) NULL COMMENT '净资产收益率ROE(%)',
  revenue         DECIMAL(20,4) NULL COMMENT '营业收入',
  n_income        DECIMAL(20,4) NULL COMMENT '净利润',
  revenue_yoy     DECIMAL(16,4) NULL COMMENT '营收同比(%)',
  n_income_yoy    DECIMAL(16,4) NULL COMMENT '净利润同比(%)',
  gross_margin    DECIMAL(16,4) NULL COMMENT '毛利率(%)',
  debt_to_asset   DECIMAL(16,4) NULL COMMENT '资产负债率(%)',
  source          VARCHAR(32)   NOT NULL COMMENT '数据来源',
  fetched_at      DATETIME(6)   NOT NULL COMMENT '数据采集时间',
  created_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
  updated_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_symbol_end_date (symbol, end_date),
  KEY idx_ann_date (ann_date),
  KEY idx_symbol_ann_date (symbol, ann_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='A股财务指标';
```

### 5.3 ETF / 公募

```sql
CREATE TABLE fund_basic (
  id              BIGINT        NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  symbol          VARCHAR(16)   NOT NULL COMMENT '基金代码，如510300.SH或110022',
  code            VARCHAR(8)    NOT NULL COMMENT '基金数字代码',
  name            VARCHAR(128)  NOT NULL COMMENT '基金简称',
  fund_type       VARCHAR(32)   NOT NULL COMMENT '基金类型：ETF/LOF/股票型/混合型等',
  market          CHAR(1)       NOT NULL COMMENT '市场：E场内/O场外',
  management      VARCHAR(64)   NULL COMMENT '基金管理人',
  custodian       VARCHAR(64)   NULL COMMENT '基金托管人',
  benchmark       VARCHAR(256)  NULL COMMENT '业绩比较基准',
  m_fee           DECIMAL(8,4)  NULL COMMENT '管理费率(%)',
  c_fee           DECIMAL(8,4)  NULL COMMENT '托管费率(%)',
  found_date      DATE          NULL COMMENT '成立日期',
  list_date       DATE          NULL COMMENT '上市日期（场内适用）',
  status          VARCHAR(16)   NOT NULL DEFAULT 'L' COMMENT '状态：L存续/D到期或摘牌',
  created_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
  updated_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_symbol (symbol),
  KEY idx_type_market (fund_type, market),
  KEY idx_code (code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='公募基金与ETF基础信息';

CREATE TABLE etf_bars (
  id              BIGINT        NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  symbol          VARCHAR(16)   NOT NULL COMMENT 'ETF/LOF代码，如510300.SH',
  trade_date      DATE          NOT NULL COMMENT '交易日期',
  open            DECIMAL(12,4) NULL COMMENT '开盘价',
  high            DECIMAL(12,4) NULL COMMENT '最高价',
  low             DECIMAL(12,4) NULL COMMENT '最低价',
  close           DECIMAL(12,4) NULL COMMENT '收盘价',
  pct_chg         DECIMAL(10,4) NULL COMMENT '涨跌幅(%)',
  vol             DECIMAL(20,2) NULL COMMENT '成交量',
  amount          DECIMAL(20,2) NULL COMMENT '成交额',
  discount        DECIMAL(10,4) NULL COMMENT '折溢价率(%)',
  share           DECIMAL(20,2) NULL COMMENT '基金份额',
  source          VARCHAR(32)   NOT NULL COMMENT '数据来源',
  fetched_at      DATETIME(6)   NOT NULL COMMENT '数据采集时间',
  created_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
  updated_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_symbol_trade_date (symbol, trade_date),
  KEY idx_trade_date (trade_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='ETF/LOF日线行情';

CREATE TABLE fund_nav (
  id              BIGINT        NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  symbol          VARCHAR(16)   NOT NULL COMMENT '基金代码',
  nav_date        DATE          NOT NULL COMMENT '净值日期',
  unit_nav        DECIMAL(16,6) NULL COMMENT '单位净值',
  accum_nav       DECIMAL(16,6) NULL COMMENT '累计净值',
  adj_nav         DECIMAL(16,6) NULL COMMENT '复权单位净值',
  daily_return    DECIMAL(12,6) NULL COMMENT '日增长率(%)',
  source          VARCHAR(32)   NOT NULL COMMENT '数据来源',
  fetched_at      DATETIME(6)   NOT NULL COMMENT '数据采集时间',
  created_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
  updated_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_symbol_nav_date (symbol, nav_date),
  KEY idx_nav_date (nav_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='公募基金净值';
```

### 5.4 推荐与盘中快照

```sql
CREATE TABLE recommendation_snapshot (
  id              BIGINT        NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  as_of_date      DATE          NOT NULL COMMENT '推荐基准业务日期',
  asset_class     VARCHAR(16)   NOT NULL COMMENT '资产类别：stock/etf/fund',
  symbol          VARCHAR(16)   NOT NULL COMMENT '证券或基金代码',
  name            VARCHAR(128)  NOT NULL COMMENT '名称',
  rank_no         INT           NOT NULL COMMENT '同类排名，从1开始',
  score           DECIMAL(10,4) NOT NULL COMMENT '综合得分',
  score_detail    JSON          NOT NULL COMMENT '分项得分JSON',
  tags            JSON          NULL COMMENT '定性标签JSON',
  reasons         JSON          NOT NULL COMMENT '可解释推荐理由JSON列表',
  risk_notes      JSON          NULL COMMENT '风险提示JSON列表',
  model_version   VARCHAR(32)   NOT NULL COMMENT '模型或规则版本号，如rules-v1',
  created_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
  updated_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_date_class_symbol (as_of_date, asset_class, symbol),
  KEY idx_date_class_rank (as_of_date, asset_class, rank_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='每日推荐结果快照';

CREATE TABLE spot_snapshot (
  id              BIGINT        NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  symbol          VARCHAR(16)   NOT NULL COMMENT '证券或基金代码',
  asset_class     VARCHAR(16)   NOT NULL COMMENT '资产类别：stock/etf/fund',
  snap_time       DATETIME(6)   NOT NULL COMMENT '快照时刻',
  price           DECIMAL(12,4) NULL COMMENT '最新价',
  pct_chg         DECIMAL(10,4) NULL COMMENT '涨跌幅(%)',
  amount          DECIMAL(20,2) NULL COMMENT '成交额',
  volume          DECIMAL(20,2) NULL COMMENT '成交量',
  extra_json      JSON          NULL COMMENT '扩展字段JSON',
  created_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
  updated_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_symbol_snap_time (symbol, snap_time),
  KEY idx_snap_time (snap_time),
  KEY idx_asset_class_snap_time (asset_class, snap_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='盘中行情快照（可定期清理）';
```

### 5.5 写入约定

- 日线 / 净值：**幂等 upsert**（`INSERT ... ON DUPLICATE KEY UPDATE`，同步刷新 `updated_at`/`fetched_at`）。
- **禁止外键**：`symbol` 等关联由应用保证一致性；删除/退市以软状态字段表达。
- **一票一源**：同一 `(dataset, symbol)` 时间序列禁止静默混源；换源须显式 `force` 并记审计。
- 复权：存原始价 + `adj_factor`；分析层按需后复权。
- 财务 PIT：筛选与回测用 `ann_date`，不用未来才公告的报告期数据。

---

## 6. 任务队列设计（Redis Streams，无 Celery）

### 6.1 Stream 与 Consumer Group

| Stream | Group | 消费者 |
|--------|-------|--------|
| `ar:jobs:sync` | `sync-workers` | `sync-worker` |
| `ar:jobs:analyze` | `analyze-workers` | `analyzer` |

可选 DLQ：`ar:jobs:sync:dlq` / `ar:jobs:analyze:dlq`（多次失败转入）。

### 6.2 消息协议（JSON）

```json
{
  "job_id": "550e8400-e29b-41d4-a716-446655440000",
  "job_type": "daily_eod",
  "created_at": "2026-03-13T16:05:00+08:00",
  "payload": {
    "trade_date": "2026-03-13",
    "datasets": ["instruments", "daily_bars", "daily_basic", "etf_bars"],
    "symbols": null,
    "force": false,
    "source": "auto"
  }
}
```

常用 `job_type`：

| job_type | 说明 |
|----------|------|
| `daily_eod` | 盘后股票 + ETF 日更 |
| `fund_nav` | 公募净值 |
| `financials` | 财务增量 |
| `intraday_spot` | 盘中快照 |
| `manual_sync` | 手动：可指定 datasets/symbols/date_range/force |
| `analyze_daily` | 因子计算 + 写推荐快照 |
| `doctor` | 数据质量体检 |

### 6.3 生命周期

1. Go API / scheduler：写 `sync_job(status=pending)` → `XADD` Stream。  
2. Worker：`XREADGROUP` → 更新 `running` → 执行 → `success/failed` + `progress`。  
3. 成功：`XACK`；失败：重试 N 次（消息内 `attempt`）后进 DLQ，并写 `error_detail`。  
4. 查询：API 读 MySQL `sync_job`（进度以 DB 为准，Redis 只做投递）。

### 6.4 并发与限速

- sync-worker 副本数可水平扩展；按 `symbol` 分片或全市场串行批次 + 线程池。  
- Provider 层统一限速（令牌桶），避免东财/新浪封禁。  
- 同一 `job_type + trade_date` 可加 Redis 分布式锁，防止重复全市场任务。

---

## 7. 同步方案

### 7.1 调度表

| 任务 | 默认触发（交易日） | 内容 |
|------|-------------------|------|
| `daily_eod` | 16:30 | instruments、daily_bars、daily_basic、etf_bars |
| `fund_nav` | 21:00 | 主动基金 + ETF 净值（东财约 20:30 后齐） |
| `financials` | 每周日 22:00 + 财报季加频 | 财务指标 |
| `analyze_daily` | `daily_eod` 成功后链式触发 | 打分推荐 |
| `intraday_spot` | 可选，交易时段每 5/15 分钟 | 快照 |
| `doctor` | 每日 22:30 | 覆盖率、缺口、异常值 |

非交易日：scheduler 查 `trading_calendar` 跳过（`doctor` 仍可跑）。

### 7.2 Provider 策略

```
请求 → primary(AKShare)
        ├─ 成功 → 校验 schema → 落库（标记 source）
        └─ 失败 → fallback(BaoStock / 腾讯·新浪)
                    └─ 仍失败且配置了 TUSHARE_TOKEN → Tushare
                         └─ 记失败，进入重试/DLQ
```

| 数据类型 | 主源 | 备源 |
|----------|------|------|
| A 股列表 / 日线 | AKShare | BaoStock / Tushare |
| 每日估值 | AKShare / Tushare `daily_basic` | — |
| 财务 | Tushare（有 token）或 AKShare 业绩报表 | — |
| ETF 行情 | AKShare | 腾讯/新浪 |
| 公募列表/净值 | AKShare 天天基金 | Tushare `fund_basic` / `fund_nav` |

### 7.3 手动同步

API：`POST /api/v1/sync/jobs`

```json
{
  "job_type": "manual_sync",
  "payload": {
    "datasets": ["daily_bars", "daily_basic"],
    "symbols": ["600519.SH", "000001.SZ"],
    "start_date": "2026-01-01",
    "end_date": "2026-03-13",
    "force": true,
    "source": "akshare"
  }
}
```

Web 提供同等表单；CLI：`scripts/sync_manual.sh`。

### 7.4 数据质量（doctor）

检查项示例：

- 今日应开市但 `daily_bars` 覆盖率 < 阈值  
- 单票连续缺口  
- `pct_chg` 极端异常（非涨跌停口径）  
- 净值日期滞后  
- 水位与实际 `MAX(trade_date)` 不一致  

结果写入日志 + 可选 `doctor_report` 表；API 可查询最近一次体检。

---

## 8. 分析与推荐引擎

### 8.1 流水线

```
硬过滤(定性) → 因子计算(定量) → 横截面 z-score 加权 → 排名 → 写 recommendation_snapshot
```

### 8.2 定性过滤（股票）

剔除或强降权：

- ST / *ST、停牌、退市整理  
- 上市不足 N 日（默认 60 交易日）  
- 近 20 日日均成交额过低  
- 关键财务缺失或资产负债率极端  

定性标签（可并存）：`价值低估` / `质量稳健` / `动量强势` / `放量突破` / `高股息` 等。

### 8.3 定量因子（一期）

**股票**

| 维度 | 因子 | 默认权重 |
|------|------|----------|
| 估值 | PE_TTM / PB 历史分位（越低越好） | 30% |
| 质量 | ROE、净利同比 | 25% |
| 动量 | 20/60 日收益、相对沪深300 | 20% |
| 流动性 | 成交额分位、量比 | 15% |
| 风险 | 波动率、回撤（惩罚项） | 10% |

**ETF**

| 维度 | 因子 | 说明 |
|------|------|------|
| 流动性 | 日均成交额 | 可交易性 |
| 性价比 | 折溢价、费率 | 场内效率 |
| 动量 | 20/60 日收益 | 板块/宽基趋势 |
| 风险 | 波动、最大回撤 | 惩罚 |

**主动基金**

| 维度 | 因子 |
|------|------|
| 业绩 | 近 3M/1Y 收益、夏普 |
| 稳定性 | 最大回撤 |
| 成本 | 管理费 |

权重全部配置化（YAML / 环境变量 / DB `app_config`），改权重不改代码。

### 8.4 推荐输出

每日每个 `asset_class` 输出 Top N（默认 20）：

- `score` + `score_detail`  
- `reasons`：如「PB 处于近 5 年 15% 分位；ROE>15%；20 日放量」  
- `risk_notes`：如「近期波动偏高」  

模型版本号：`rules-v1`，便于日后对比 `rules-v2` / `qlib-lgb-v1`。

### 8.5 二期方向

- 接入 Microsoft Qlib（自备 A 股数据）做 Alpha158 + LightGBM  
- VectorBT / Backtrader 样本外验证  
- 飞书 / 邮件推送  
- 简易组合模拟持仓  

---

## 9. Go API 设计

### 9.1 约定

- 前缀：`/api/v1`  
- 响应包络：`{ "code": 0, "message": "ok", "data": {} }`  
- 分页：`page` / `page_size`  
- 时间：ISO8601，时区 Asia/Shanghai  

### 9.2 主要端点

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/health` | 存活 |
| GET | `/ready` | MySQL/Redis 就绪 |
| GET | `/instruments` | 股票列表筛选 |
| GET | `/instruments/{symbol}` | 详情 |
| GET | `/instruments/{symbol}/bars` | 日线 |
| GET | `/funds` | 基金/ETF 列表 |
| GET | `/funds/{symbol}/nav` | 净值 |
| GET | `/funds/{symbol}/bars` | ETF 行情 |
| GET | `/recommendations` | `?as_of_date&asset_class` |
| GET | `/recommendations/latest` | 最新交易日推荐 |
| POST | `/sync/jobs` | 创建同步/分析任务 |
| GET | `/sync/jobs` | 任务列表 |
| GET | `/sync/jobs/{job_id}` | 任务详情 |
| POST | `/sync/jobs/{job_id}/cancel` | 取消（协作式） |
| GET | `/doctor/latest` | 最近体检 |
| GET | `/spot` | 最新盘中快照 |

一期可不做复杂鉴权；本地 Docker 默认内网访问。若暴露到局域网，可加简单 API Token。

### 9.3 Go 内部包建议

- `repo`：MySQL（database/sql + sqlx 或 GORM，**推荐 sqlx** 控 SQL）  
- `queue`：go-redis 封装 Streams  
- `service`：业务编排  
- `handler`：HTTP（gin 或 chi，**推荐 chi + 标准 net/http 中间件**）

---

## 10. Python Worker 设计

### 10.1 依赖（核心）

- `akshare`、`baostock`、可选 `tushare`  
- `pandas`、`numpy`  
- `PyMySQL` / `SQLAlchemy 2.x`  
- `redis`（Streams）  
- `pydantic`（消息校验）  
- `httpx`、`tenacity`（重试）  
- `uv` 管理环境  

### 10.2 模块边界

```
providers/     # 只负责「拉到标准 DataFrame」
normalizers/   # 列名/代码/复权口径统一
writers/       # upsert MySQL
jobs/          # 每种 job_type 一个 handler
quality/       # doctor
worker.py      # 消费循环、心跳、进度回调
```

### 10.3 与 Go 的契约

- 共享：MySQL schema、Redis Stream 名、JSON 字段名（见 §6.2）。  
- 进度：Worker 周期性 `UPDATE sync_job SET progress=?, message=?`。  
- 链式任务：`daily_eod` 成功后由 sync-worker 或 scheduler `XADD analyze_daily`（配置开关）。

---

## 11. 前端（简易 Web）— **P2 交付**

P0/P1 **不实现 Web**，仅提供 Go API + CLI/脚本触发同步与查询。  
**P2** 再落地 Web，页面规划：

1. **仪表盘**：最近同步时间、今日水位、doctor 红黄绿  
2. **同步中心**：一键盘后同步、按代码/日期手动同步、任务列表  
3. **推荐**：股票 / ETF / 基金 Tab，得分与理由  
4. **标的详情**：基础信息 + 近 1 年价量/净值图（ECharts）

技术：Next.js 或 Vite + React；只调 Go API。配色与布局保持克制、信息优先。  
Compose 中 `web` 使用 profile `web`：P0/P1 默认不起；P2 用 `docker compose --profile web up`。

---

## 12. Docker Compose 部署与数据持久化

### 12.1 持久化原则（强制）

- **禁止**仅依赖匿名/易丢卷：MySQL、Redis 必须**绑定挂载到宿主机磁盘目录**。  
- 默认数据根：`alpha-radar/data/`（`.gitignore`），compose 用相对路径挂载。  
- 容器重建、`docker compose down`（不加 `-v`）后数据仍在宿主机。  
- 日志挂载到 `data/logs/`；重要环境建议定期 `mysqldump` 备份 `data/mysql/`。

宿主机目录规划：

```text
data/
├── mysql/          # -> 容器 /var/lib/mysql
├── redis/          # -> 容器 /data（AOF/RDB）
└── logs/
    ├── api/
    ├── sync-worker/
    └── analyzer/
```

### 12.2 服务列表示意

```yaml
# deploy/docker-compose.yml（示意）
services:
  mysql:
    image: mysql:8.4
    command:
      - --character-set-server=utf8mb4
      - --collation-server=utf8mb4_unicode_ci
      - --default-time-zone=+08:00
    environment:
      MYSQL_DATABASE: alpha_radar
      MYSQL_USER: alpha
      MYSQL_PASSWORD: ${MYSQL_PASSWORD}
      MYSQL_ROOT_PASSWORD: ${MYSQL_ROOT_PASSWORD}
    volumes:
      - ../data/mysql:/var/lib/mysql
      - ./mysql/init:/docker-entrypoint-initdb.d:ro
    ports:
      - "3306:3306"
    healthcheck:
      test: ["CMD", "mysqladmin", "ping", "-h", "127.0.0.1", "-uroot", "-p${MYSQL_ROOT_PASSWORD}"]
      interval: 10s
      timeout: 5s
      retries: 10

  redis:
    image: redis:7-alpine
    command: ["redis-server", "--appendonly", "yes", "--dir", "/data"]
    volumes:
      - ../data/redis:/data
    ports:
      - "6379:6379"
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 10s
      timeout: 3s
      retries: 10

  api:
    build: ../services/api
    depends_on:
      mysql: { condition: service_healthy }
      redis: { condition: service_healthy }
    env_file: [.env]
    volumes:
      - ../data/logs/api:/var/log/alpha-radar
    ports:
      - "8080:8080"

  sync-worker:
    build: ../services/sync-worker
    depends_on:
      mysql: { condition: service_healthy }
      redis: { condition: service_healthy }
    env_file: [.env]
    volumes:
      - ../data/logs/sync-worker:/var/log/alpha-radar

  analyzer:
    build: ../services/analyzer
    depends_on:
      mysql: { condition: service_healthy }
      redis: { condition: service_healthy }
    env_file: [.env]
    volumes:
      - ../data/logs/analyzer:/var/log/alpha-radar

  scheduler:
    build: ../services/scheduler
    depends_on:
      mysql: { condition: service_healthy }
      redis: { condition: service_healthy }
    env_file: [.env]

  # P2 启用
  web:
    profiles: ["web"]
    build: ../web
    depends_on: [api]
    ports:
      - "3000:3000"
```

说明：

- MySQL / Redis：**bind mount** 到 `../data/...`，不以无名 volume 作为唯一存储。  
- Redis 开启 **AOF**（`appendonly yes`）。  
- 删除宿主机 `data/` 才会丢数；慎用手动清空目录与 `down -v`。  
- 首次：`mkdir -p data/mysql data/redis data/logs/{api,sync-worker,analyzer}`。

### 12.3 配置（`.env.example`）

```bash
MYSQL_DSN=alpha:pass@tcp(mysql:3306)/alpha_radar?parseTime=true&loc=Asia%2FShanghai&charset=utf8mb4
MYSQL_PASSWORD=pass
MYSQL_ROOT_PASSWORD=rootpass
REDIS_ADDR=redis:6379
TUSHARE_TOKEN=          # 可选
SYNC_PRIMARY=akshare
SYNC_FALLBACKS=baostock,sina
TZ=Asia/Shanghai
API_ADDR=:8080
TOP_N_RECOMMEND=20
```

### 12.4 本地开发

- `mkdir -p data/mysql data/redis data/logs` 后 `docker compose up mysql redis`。  
- Go / Python 可本机跑，连宿主机映射端口。  
- `make migrate` 执行 `deploy/mysql/init`（含完整 COMMENT DDL）。  
- P2：`docker compose --profile web up`。  

---

## 13. 非功能需求

| 项 | 目标 |
|----|------|
| 盘后全市场日线增量 | 单 worker 可接受 30–90 分钟量级（视网络与限速）；可水平扩 sync-worker |
| API P99（推荐列表） | < 200ms（走 MySQL 快照表，不现场算） |
| 数据幂等 | 重复跑同一交易日结果一致 |
| 数据持久化 | MySQL/Redis/日志绑定宿主机 `data/`，容器重建不丢数 |
| 可观测 | 结构化日志（job_id 贯穿）；后续可加 Prometheus metrics |
| 安全 | `.env` 不入库；Token 仅环境变量 |

---

## 14. 分阶段实施计划

| 阶段 | 交付 | 预估 |
|------|------|------|
| **P0** | 仓库骨架、Compose（含宿主机挂载）、MySQL 全 COMMENT DDL、Go health、Python worker 空转、CLI 雏形 | 2–3 天 |
| **P1** | instruments + daily_bars/basic 增量、ETF bars、手动/定时同步、doctor、API 查询 | 1–2 周 |
| **P2** | 公募净值、因子与推荐、推荐 API、**简易 Web** | 1–2 周 |
| **P3** | 盘中快照、推送、回测/Qlib、持仓模拟 | 按需 |

**评审通过后从 P0 开始。Web 明确在 P2，不提前做。**

---

## 15. 风险与对策

| 风险 | 对策 |
|------|------|
| 免费源限频 / 不稳定 | 多源降级、限速、断点续传、水位 |
| 东财字段变更 | Provider 契约测试 + schema 校验 |
| 公募净值更新偏晚 | `fund_nav` 独立调度到 21:00+ |
| 混源污染 | 一票一源守卫 |
| 推荐过拟合叙事 | 强制可解释 `reasons`；二期再做样本外 |
| MySQL 时序膨胀 | 分区 + 必要时冷数据归档到 Parquet（保留查询热数据在 MySQL） |
| Docker 数据丢失 | bind mount 到 `data/` + Redis AOF + 定期 mysqldump；慎用清空 `data/` |

---

## 16. 评审清单（请勾选 / 批注）

- [x] Web 明确进入 **P2**（P0/P1 仅 API + CLI）  
- [x] DDL：全表 `created_at`/`updated_at`、全字段 COMMENT、禁止外键、DATE/DATETIME  
- [x] Docker：MySQL/Redis/日志挂载宿主机 `data/` 持久化  
- [ ] 项目名 `alpha-radar` 与路径是否 OK  
- [ ] MySQL 表结构是否需增删字段（尤其基金侧）  
- [ ] Redis Streams 协议是否 OK  
- [ ] 同步时间表（16:30 / 21:00）是否符合习惯  
- [ ] 一期因子权重与 Top N 是否要调整  
- [ ] Tushare token：有 / 暂无  
- [ ] 其他修改意见：______________  

---

## 17. 下一步

你在本文件或对话中确认（或给出修改意见）后，按 **P0 → P1 → P2** 开始编码实现。  
确认前不创建业务代码，仅保留本方案文档。  

**变更记录（v0.2）**：DDL 规范强化（审计字段、COMMENT、禁外键、DATE/`DATETIME(6)`）；Docker 宿主机 `data/` 持久化；Web 锁定 P2。  
**变更记录（v0.2.1）**：全部 `DATETIME(3)` / `CURRENT_TIMESTAMP(3)` 调整为 `DATETIME(6)` / `CURRENT_TIMESTAMP(6)`。
