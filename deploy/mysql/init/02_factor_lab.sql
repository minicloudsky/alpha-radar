-- Factor lab schema (Phase B). Apply on existing DBs with mysql < 02_factor_lab.sql

CREATE TABLE IF NOT EXISTS factor_definition (
  id              BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  factor_code     VARCHAR(32)  NOT NULL COMMENT '因子代码，如 ep、roe、ret_20',
  name            VARCHAR(64)  NOT NULL COMMENT '显示名称',
  category        VARCHAR(32)  NOT NULL COMMENT '大类：value/quality/growth/mom/liq/risk/size',
  direction       TINYINT      NOT NULL DEFAULT 1 COMMENT '方向：1越高越好，-1越低越好',
  neutralize      VARCHAR(32)  NOT NULL DEFAULT 'industry' COMMENT '中性化：none/industry/industry_size',
  asset_class     VARCHAR(16)  NOT NULL DEFAULT 'stock' COMMENT '资产类别',
  enabled         TINYINT(1)   NOT NULL DEFAULT 1 COMMENT '是否启用',
  description     VARCHAR(255) NULL COMMENT '说明',
  created_at      DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
  updated_at      DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_factor_code_asset (factor_code, asset_class)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='因子定义';

CREATE TABLE IF NOT EXISTS factor_value (
  id              BIGINT        NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  as_of_date      DATE          NOT NULL COMMENT '截面日期',
  symbol          VARCHAR(16)   NOT NULL COMMENT '证券代码',
  factor_code     VARCHAR(32)   NOT NULL COMMENT '因子代码',
  raw_value       DOUBLE        NULL COMMENT '原始值',
  z_value         DOUBLE        NULL COMMENT '中性化/标准化后 z',
  industry_l1     VARCHAR(32)   NULL COMMENT '申万一级（快照）',
  created_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
  updated_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_date_symbol_factor (as_of_date, symbol, factor_code),
  KEY idx_date_factor (as_of_date, factor_code),
  KEY idx_symbol_date (symbol, as_of_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='因子截面值';

CREATE TABLE IF NOT EXISTS factor_ic_daily (
  id              BIGINT        NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  as_of_date      DATE          NOT NULL COMMENT '信号日',
  factor_code     VARCHAR(32)   NOT NULL COMMENT '因子代码',
  horizon         INT           NOT NULL DEFAULT 20 COMMENT '前瞻收益交易日数',
  rank_ic         DOUBLE        NULL COMMENT 'Rank IC',
  sample_n        INT           NULL COMMENT '有效样本数',
  ls_ann          DOUBLE        NULL COMMENT '分层多空年化(五分位 top-bottom)',
  created_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
  updated_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_date_factor_horizon (as_of_date, factor_code, horizon),
  KEY idx_factor_date (factor_code, as_of_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='因子日度 Rank IC';

CREATE TABLE IF NOT EXISTS backtest_run (
  id              BIGINT        NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  run_id          VARCHAR(36)   NOT NULL COMMENT '回测运行UUID',
  model_version   VARCHAR(32)   NOT NULL COMMENT '模型版本',
  start_date      DATE          NOT NULL COMMENT '回测开始',
  end_date        DATE          NOT NULL COMMENT '回测结束',
  params_json     JSON          NOT NULL COMMENT '参数JSON',
  metrics_json    JSON          NULL COMMENT '汇总指标JSON',
  status          VARCHAR(16)   NOT NULL DEFAULT 'pending' COMMENT '状态',
  message         VARCHAR(512)  NULL COMMENT '摘要',
  created_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
  updated_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_run_id (run_id),
  KEY idx_model_created (model_version, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='纸面回测运行';

CREATE TABLE IF NOT EXISTS backtest_nav (
  id              BIGINT        NOT NULL AUTO_INCREMENT COMMENT '主键ID',
  run_id          VARCHAR(36)   NOT NULL COMMENT '回测运行UUID',
  trade_date      DATE          NOT NULL COMMENT '交易日',
  nav             DOUBLE        NOT NULL COMMENT '组合净值',
  benchmark_nav   DOUBLE        NULL COMMENT '基准净值',
  created_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_run_date (run_id, trade_date),
  KEY idx_trade_date (trade_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='纸面回测净值曲线';
