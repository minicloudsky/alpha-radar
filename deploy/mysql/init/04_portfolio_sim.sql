-- L3: 简易纸面组合模拟持仓
CREATE TABLE IF NOT EXISTS paper_portfolio (
  id              BIGINT        NOT NULL AUTO_INCREMENT COMMENT '主键',
  name            VARCHAR(64)   NOT NULL DEFAULT 'default' COMMENT '组合名',
  cash            DECIMAL(18,4) NOT NULL DEFAULT 1000000 COMMENT '可用现金',
  note            VARCHAR(256)  NULL COMMENT '备注',
  created_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  UNIQUE KEY uk_name (name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='纸面模拟组合';

CREATE TABLE IF NOT EXISTS paper_position (
  id              BIGINT        NOT NULL AUTO_INCREMENT,
  portfolio_id    BIGINT        NOT NULL,
  symbol          VARCHAR(16)   NOT NULL,
  asset_class     VARCHAR(16)   NOT NULL DEFAULT 'stock',
  name            VARCHAR(128)  NULL,
  qty             DECIMAL(18,4) NOT NULL DEFAULT 0 COMMENT '持仓数量(股/份)',
  entry_price     DECIMAL(16,4) NOT NULL COMMENT '建仓价',
  entry_date      DATE          NOT NULL,
  last_price      DECIMAL(16,4) NULL COMMENT '最近标记价',
  mark_date       DATE          NULL,
  created_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  UNIQUE KEY uk_port_symbol (portfolio_id, symbol),
  KEY idx_port (portfolio_id),
  CONSTRAINT fk_paper_pos_port FOREIGN KEY (portfolio_id) REFERENCES paper_portfolio(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='纸面持仓';

INSERT IGNORE INTO paper_portfolio (id, name, cash, note)
VALUES (1, 'default', 1000000, '从推荐 TopN 一键建仓的研究组合');
