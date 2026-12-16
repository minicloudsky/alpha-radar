-- Alpha Radar schema
-- charset utf8mb4, no foreign keys, DATETIME(6) audit columns
SET NAMES utf8mb4;
SET time_zone = '+08:00';

CREATE DATABASE IF NOT EXISTS alpha_radar
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_unicode_ci;

USE alpha_radar;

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

CREATE TABLE instruments (
  id              BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  symbol          VARCHAR(16)  NOT NULL COMMENT '证券代码，如600519.SH',
  code            VARCHAR(8)   NOT NULL COMMENT '六位数字代码，如600519',
  name            VARCHAR(64)  NOT NULL COMMENT '证券简称',
  exchange        VARCHAR(8)   NOT NULL COMMENT '交易所：SH上交所/SZ深交所',
  asset_type      VARCHAR(16)  NOT NULL DEFAULT 'stock' COMMENT '资产类型：stock等',
  industry        VARCHAR(64)  NULL COMMENT '所属行业（申万二级口径）',
  industry_l1     VARCHAR(32)  NULL COMMENT '申万一级行业',
  main_business   VARCHAR(1024) NULL COMMENT '主营业务',
  business_scope  TEXT         NULL COMMENT '经营范围',
  list_date       DATE         NULL COMMENT '上市日期',
  found_date      DATE         NULL COMMENT '公司成立日期',
  delist_date     DATE         NULL COMMENT '退市日期',
  is_st           TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '是否ST：1是0否',
  status          VARCHAR(16)  NOT NULL DEFAULT 'L' COMMENT '状态：L上市/D退市',
  created_at      DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
  updated_at      DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_symbol (symbol),
  KEY idx_exchange_status (exchange, status),
  KEY idx_code (code),
  KEY idx_industry_l1 (industry_l1)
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
  roa             DECIMAL(16,4) NULL COMMENT '总资产收益率ROA(%)',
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

CREATE TABLE fund_basic (
  id              BIGINT        NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  symbol          VARCHAR(16)   NOT NULL COMMENT '基金代码，如510300.SH或110022',
  code            VARCHAR(8)    NOT NULL COMMENT '基金数字代码',
  name            VARCHAR(128)  NOT NULL COMMENT '基金简称',
  fund_type       VARCHAR(32)   NOT NULL COMMENT '基金类型：ETF/LOF/股票型/混合型等',
  market          CHAR(1)       NOT NULL COMMENT '市场：E场内/O场外',
  management      VARCHAR(64)   NULL COMMENT '基金管理人',
  fund_manager    VARCHAR(128)  NULL COMMENT '基金经理',
  custodian       VARCHAR(64)   NULL COMMENT '基金托管人',
  benchmark       VARCHAR(256)  NULL COMMENT '业绩比较基准',
  asset_scale     VARCHAR(128)  NULL COMMENT '净资产规模',
  top_holdings    VARCHAR(1024) NULL COMMENT '前十大持仓摘要',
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
