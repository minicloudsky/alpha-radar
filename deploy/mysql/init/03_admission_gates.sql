-- Admission / factor lab extensions (RECOMMENDATION_RENOVATION §3.2 / §4.2)
-- Apply once on existing DBs. Ignore duplicate-column errors on re-run.

ALTER TABLE factor_ic_daily
  ADD COLUMN ls_ann DOUBLE NULL COMMENT '分层多空年化(五分位 top-bottom)' AFTER sample_n;

ALTER TABLE financials
  ADD COLUMN roa DECIMAL(16,4) NULL COMMENT '总资产收益率ROA(%)' AFTER roe;
