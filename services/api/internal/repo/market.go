package repo

import (
	"context"
	"database/sql"
	"time"
)

type Instrument struct {
	ID            int64      `json:"id"`
	Symbol        string     `json:"symbol"`
	Code          string     `json:"code"`
	Name          string     `json:"name"`
	Exchange      string     `json:"exchange"`
	AssetType     string     `json:"asset_type"`
	Industry      *string    `json:"industry,omitempty"`
	IndustryL1    *string    `json:"industry_l1,omitempty"`
	MainBusiness  *string    `json:"main_business,omitempty"`
	BusinessScope *string    `json:"business_scope,omitempty"`
	ListDate      *time.Time `json:"list_date,omitempty"`
	FoundDate     *time.Time `json:"found_date,omitempty"`
	DelistDate    *time.Time `json:"delist_date,omitempty"`
	IsST          int        `json:"is_st"`
	Status        string     `json:"status"`
	CreatedAt     time.Time  `json:"created_at"`
	UpdatedAt     time.Time  `json:"updated_at"`
}

type DailyBar struct {
	ID        int64     `json:"id"`
	Symbol    string    `json:"symbol"`
	TradeDate time.Time `json:"trade_date"`
	Open      float64   `json:"open"`
	High      float64   `json:"high"`
	Low       float64   `json:"low"`
	Close     float64   `json:"close"`
	PctChg    *float64  `json:"pct_chg,omitempty"`
	Vol       *float64  `json:"vol,omitempty"`
	Amount    *float64  `json:"amount,omitempty"`
	Turnover  *float64  `json:"turnover,omitempty"`
	Source    string    `json:"source"`
}

// shenwanL1Order 申万一级行业 2021 版（31）
var shenwanL1Order = []string{
	"农林牧渔", "基础化工", "钢铁", "有色金属", "电子", "汽车", "家用电器", "食品饮料",
	"纺织服饰", "轻工制造", "医药生物", "公用事业", "交通运输", "房地产", "商贸零售", "社会服务",
	"银行", "非银金融", "综合", "建筑材料", "建筑装饰", "电力设备", "国防军工", "计算机",
	"传媒", "通信", "煤炭", "石油石化", "环保", "美容护理", "机械设备",
}

var shenwanL1Set map[string]struct{}

func init() {
	shenwanL1Set = make(map[string]struct{}, len(shenwanL1Order))
	for _, n := range shenwanL1Order {
		shenwanL1Set[n] = struct{}{}
	}
}

type MarketRepo struct {
	db *sql.DB
}

func NewMarketRepo(db *sql.DB) *MarketRepo {
	return &MarketRepo{db: db}
}

func (r *MarketRepo) instrumentFilterArgs(exchange, query, industry string) []interface{} {
	return []interface{}{exchange, exchange, industry, industry, query, query, query, query}
}

func (r *MarketRepo) CountInstruments(ctx context.Context, exchange, query, industry string) (int, error) {
	q := `
		SELECT COUNT(*)
		FROM instruments
		WHERE (? = '' OR exchange = ?)
		  AND (? = '' OR industry_l1 = ?)
		  AND (
		    ? = ''
		    OR name LIKE CONCAT('%', ?, '%')
		    OR code LIKE CONCAT(?, '%')
		    OR symbol LIKE CONCAT(?, '%')
		  )`
	var n int
	err := r.db.QueryRowContext(ctx, q, r.instrumentFilterArgs(exchange, query, industry)...).Scan(&n)
	return n, err
}

func (r *MarketRepo) ListInstruments(ctx context.Context, exchange, query, industry string, limit, offset int) ([]Instrument, error) {
	if limit <= 0 || limit > 500 {
		limit = 50
	}
	if offset < 0 {
		offset = 0
	}
	q := `
		SELECT id, symbol, code, name, exchange, asset_type, industry, industry_l1, main_business, business_scope,
		       list_date, found_date, delist_date, is_st, status, created_at, updated_at
		FROM instruments
		WHERE (? = '' OR exchange = ?)
		  AND (? = '' OR industry_l1 = ?)
		  AND (
		    ? = ''
		    OR name LIKE CONCAT('%', ?, '%')
		    OR code LIKE CONCAT(?, '%')
		    OR symbol LIKE CONCAT(?, '%')
		  )
		ORDER BY
		  CASE WHEN ? <> '' AND (name LIKE CONCAT(?, '%') OR code LIKE CONCAT(?, '%')) THEN 0 ELSE 1 END,
		  symbol
		LIMIT ? OFFSET ?`
	args := append(r.instrumentFilterArgs(exchange, query, industry), query, query, query, limit, offset)
	rows, err := r.db.QueryContext(ctx, q, args...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	out := make([]Instrument, 0)
	for rows.Next() {
		var it Instrument
		if err := rows.Scan(
			&it.ID, &it.Symbol, &it.Code, &it.Name, &it.Exchange, &it.AssetType, &it.Industry, &it.IndustryL1,
			&it.MainBusiness, &it.BusinessScope, &it.ListDate, &it.FoundDate, &it.DelistDate,
			&it.IsST, &it.Status, &it.CreatedAt, &it.UpdatedAt,
		); err != nil {
			return nil, err
		}
		out = append(out, it)
	}
	return out, rows.Err()
}

func (r *MarketRepo) GetInstrument(ctx context.Context, symbol string) (*Instrument, error) {
	row := r.db.QueryRowContext(ctx, `
		SELECT id, symbol, code, name, exchange, asset_type, industry, industry_l1, main_business, business_scope,
		       list_date, found_date, delist_date, is_st, status, created_at, updated_at
		FROM instruments WHERE symbol = ?`, symbol)
	var it Instrument
	err := row.Scan(
		&it.ID, &it.Symbol, &it.Code, &it.Name, &it.Exchange, &it.AssetType, &it.Industry, &it.IndustryL1,
		&it.MainBusiness, &it.BusinessScope, &it.ListDate, &it.FoundDate, &it.DelistDate,
		&it.IsST, &it.Status, &it.CreatedAt, &it.UpdatedAt,
	)
	if err == sql.ErrNoRows {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return &it, nil
}

func (r *MarketRepo) ListIndustries(ctx context.Context) ([]map[string]interface{}, error) {
	// 固定申万一级 31 + 未分类；计数来自 DB，非法一级并入未分类
	rows, err := r.db.QueryContext(ctx, `
		SELECT COALESCE(NULLIF(industry_l1,''), '未分类') AS industry, COUNT(*) AS n
		FROM instruments
		WHERE status='L'
		GROUP BY COALESCE(NULLIF(industry_l1,''), '未分类')`)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	counts := make(map[string]int)
	other := 0
	for rows.Next() {
		var name string
		var n int
		if err := rows.Scan(&name, &n); err != nil {
			return nil, err
		}
		if name == "未分类" {
			other += n
			continue
		}
		if _, ok := shenwanL1Set[name]; ok {
			counts[name] = n
		} else {
			other += n
		}
	}
	if err := rows.Err(); err != nil {
		return nil, err
	}
	out := make([]map[string]interface{}, 0, len(shenwanL1Order)+1)
	for _, name := range shenwanL1Order {
		out = append(out, map[string]interface{}{
			"industry": name,
			"count":    counts[name],
			"level":    1,
		})
	}
	out = append(out, map[string]interface{}{
		"industry": "未分类",
		"count":    other,
		"level":    1,
	})
	return out, nil
}

// ListIndustryMap returns L2→L1 mapping for recommendation filters (majority vote).
func (r *MarketRepo) ListIndustryMap(ctx context.Context) ([]map[string]interface{}, error) {
	rows, err := r.db.QueryContext(ctx, `
		SELECT industry_l2, industry_l1 FROM (
		  SELECT COALESCE(NULLIF(industry,''), '未分类') AS industry_l2,
		         COALESCE(NULLIF(industry_l1,''), '未分类') AS industry_l1,
		         COUNT(*) AS n,
		         ROW_NUMBER() OVER (
		           PARTITION BY COALESCE(NULLIF(industry,''), '未分类')
		           ORDER BY COUNT(*) DESC
		         ) AS rn
		  FROM instruments
		  WHERE status='L'
		  GROUP BY COALESCE(NULLIF(industry,''), '未分类'),
		           COALESCE(NULLIF(industry_l1,''), '未分类')
		) t
		WHERE rn = 1
		ORDER BY industry_l1, industry_l2`)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]map[string]interface{}, 0)
	for rows.Next() {
		var l2, l1 string
		if err := rows.Scan(&l2, &l1); err != nil {
			return nil, err
		}
		out = append(out, map[string]interface{}{"industry": l2, "industry_l1": l1})
	}
	return out, rows.Err()
}

func (r *MarketRepo) ListFinancials(ctx context.Context, symbol string, limit int) ([]FinancialSnap, error) {
	if limit <= 0 || limit > 12 {
		limit = 8
	}
	rows, err := r.db.QueryContext(ctx, `
		SELECT end_date, ann_date, roe, revenue, n_income, revenue_yoy, n_income_yoy, gross_margin, debt_to_asset
		FROM financials WHERE symbol=? ORDER BY end_date DESC LIMIT ?`, symbol, limit)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]FinancialSnap, 0)
	for rows.Next() {
		var it FinancialSnap
		if err := rows.Scan(&it.EndDate, &it.AnnDate, &it.ROE, &it.Revenue, &it.NIncome, &it.RevenueYoY, &it.NIncomeYoY, &it.GrossMargin, &it.DebtToAsset); err != nil {
			return nil, err
		}
		out = append(out, it)
	}
	return out, rows.Err()
}

type FinancialSnap struct {
	EndDate      time.Time `json:"end_date"`
	AnnDate      *time.Time `json:"ann_date,omitempty"`
	ROE          *float64  `json:"roe,omitempty"`
	Revenue      *float64  `json:"revenue,omitempty"`
	NIncome      *float64  `json:"n_income,omitempty"`
	RevenueYoY   *float64  `json:"revenue_yoy,omitempty"`
	NIncomeYoY   *float64  `json:"n_income_yoy,omitempty"`
	GrossMargin  *float64  `json:"gross_margin,omitempty"`
	DebtToAsset  *float64  `json:"debt_to_asset,omitempty"`
}

type ValuationSnap struct {
	TradeDate time.Time `json:"trade_date"`
	PETTM     *float64  `json:"pe_ttm,omitempty"`
	PB        *float64  `json:"pb,omitempty"`
	PSTTM     *float64  `json:"ps_ttm,omitempty"`
	TotalMV   *float64  `json:"total_mv,omitempty"`
	CircMV    *float64  `json:"circ_mv,omitempty"`
}

func (r *MarketRepo) LatestFinancial(ctx context.Context, symbol string) (*FinancialSnap, error) {
	row := r.db.QueryRowContext(ctx, `
		SELECT end_date, ann_date, roe, revenue, n_income, revenue_yoy, n_income_yoy, gross_margin, debt_to_asset
		FROM financials WHERE symbol=? ORDER BY end_date DESC LIMIT 1`, symbol)
	var it FinancialSnap
	err := row.Scan(&it.EndDate, &it.AnnDate, &it.ROE, &it.Revenue, &it.NIncome, &it.RevenueYoY, &it.NIncomeYoY, &it.GrossMargin, &it.DebtToAsset)
	if err == sql.ErrNoRows {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return &it, nil
}

func (r *MarketRepo) LatestValuation(ctx context.Context, symbol string) (*ValuationSnap, error) {
	row := r.db.QueryRowContext(ctx, `
		SELECT trade_date, pe_ttm, pb, ps_ttm, total_mv, circ_mv
		FROM daily_basic WHERE symbol=? ORDER BY trade_date DESC LIMIT 1`, symbol)
	var it ValuationSnap
	err := row.Scan(&it.TradeDate, &it.PETTM, &it.PB, &it.PSTTM, &it.TotalMV, &it.CircMV)
	if err == sql.ErrNoRows {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return &it, nil
}

func (r *MarketRepo) ListBars(ctx context.Context, symbol string, limit int) ([]DailyBar, error) {
	if limit <= 0 || limit > 1500 {
		limit = 250
	}
	rows, err := r.db.QueryContext(ctx, `
		SELECT id, symbol, trade_date, open, high, low, close, pct_chg, vol, amount, turnover, source
		FROM daily_bars
		WHERE symbol = ?
		ORDER BY trade_date DESC
		LIMIT ?`, symbol, limit)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]DailyBar, 0)
	for rows.Next() {
		var b DailyBar
		if err := rows.Scan(
			&b.ID, &b.Symbol, &b.TradeDate, &b.Open, &b.High, &b.Low, &b.Close,
			&b.PctChg, &b.Vol, &b.Amount, &b.Turnover, &b.Source,
		); err != nil {
			return nil, err
		}
		out = append(out, b)
	}
	return out, rows.Err()
}

type SpotRow struct {
	Symbol     string     `json:"symbol"`
	AssetClass string     `json:"asset_class"`
	SnapTime   time.Time  `json:"snap_time"`
	Price      *float64   `json:"price,omitempty"`
	PctChg     *float64   `json:"pct_chg,omitempty"`
	Amount     *float64   `json:"amount,omitempty"`
	Volume     *float64   `json:"volume,omitempty"`
	ExtraJSON  *string    `json:"extra_json,omitempty"`
}

// ListLatestSpot returns the newest snapshot batch (same snap_time max), optionally filtered.
func (r *MarketRepo) ListLatestSpot(ctx context.Context, assetClass, symbol string, limit int) ([]SpotRow, *time.Time, error) {
	if limit <= 0 || limit > 5000 {
		limit = 200
	}
	var maxSnap sql.NullTime
	qMax := `SELECT MAX(snap_time) FROM spot_snapshot`
	args := []any{}
	if assetClass != "" {
		qMax += ` WHERE asset_class = ?`
		args = append(args, assetClass)
	}
	if err := r.db.QueryRowContext(ctx, qMax, args...).Scan(&maxSnap); err != nil {
		return nil, nil, err
	}
	if !maxSnap.Valid {
		return []SpotRow{}, nil, nil
	}
	snap := maxSnap.Time
	query := `
		SELECT symbol, asset_class, snap_time, price, pct_chg, amount, volume, extra_json
		FROM spot_snapshot
		WHERE snap_time = ?`
	qargs := []any{snap}
	if assetClass != "" {
		query += ` AND asset_class = ?`
		qargs = append(qargs, assetClass)
	}
	if symbol != "" {
		query += ` AND symbol = ?`
		qargs = append(qargs, symbol)
	}
	query += ` ORDER BY ABS(COALESCE(pct_chg,0)) DESC, symbol LIMIT ?`
	qargs = append(qargs, limit)

	rows, err := r.db.QueryContext(ctx, query, qargs...)
	if err != nil {
		return nil, nil, err
	}
	defer rows.Close()
	out := make([]SpotRow, 0)
	for rows.Next() {
		var s SpotRow
		if err := rows.Scan(&s.Symbol, &s.AssetClass, &s.SnapTime, &s.Price, &s.PctChg, &s.Amount, &s.Volume, &s.ExtraJSON); err != nil {
			return nil, nil, err
		}
		out = append(out, s)
	}
	return out, &snap, rows.Err()
}
