package repo

import (
	"context"
	"database/sql"
	"encoding/json"
	"time"
)

type Recommendation struct {
	ID            int64           `json:"id"`
	AsOfDate      time.Time       `json:"as_of_date"`
	AssetClass    string          `json:"asset_class"`
	Symbol        string          `json:"symbol"`
	Name          string          `json:"name"`
	RankNo        int             `json:"rank_no"`
	Score         float64         `json:"score"`
	ScoreDetail   json.RawMessage `json:"score_detail"`
	Tags          json.RawMessage `json:"tags,omitempty"`
	Reasons       json.RawMessage `json:"reasons"`
	RiskNotes     json.RawMessage `json:"risk_notes,omitempty"`
	ModelVersion  string          `json:"model_version"`
	CreatedAt     time.Time       `json:"created_at"`
	UpdatedAt     time.Time       `json:"updated_at"`
}

type FundBasic struct {
	ID         int64      `json:"id"`
	Symbol     string     `json:"symbol"`
	Code       string     `json:"code"`
	Name       string     `json:"name"`
	FundType   string     `json:"fund_type"`
	Market     string     `json:"market"`
	Management *string    `json:"management,omitempty"`
	Status     string     `json:"status"`
	FoundDate  *time.Time `json:"found_date,omitempty"`
	ListDate   *time.Time `json:"list_date,omitempty"`
	CreatedAt  time.Time  `json:"created_at"`
	UpdatedAt  time.Time  `json:"updated_at"`
}

type FundNav struct {
	ID          int64     `json:"id"`
	Symbol      string    `json:"symbol"`
	NavDate     time.Time `json:"nav_date"`
	UnitNav     *float64  `json:"unit_nav,omitempty"`
	AccumNav    *float64  `json:"accum_nav,omitempty"`
	AdjNav      *float64  `json:"adj_nav,omitempty"`
	DailyReturn *float64  `json:"daily_return,omitempty"`
	Source      string    `json:"source"`
}

type ETFBar struct {
	ID        int64     `json:"id"`
	Symbol    string    `json:"symbol"`
	TradeDate time.Time `json:"trade_date"`
	Open      *float64  `json:"open,omitempty"`
	High      *float64  `json:"high,omitempty"`
	Low       *float64  `json:"low,omitempty"`
	Close     *float64  `json:"close,omitempty"`
	PctChg    *float64  `json:"pct_chg,omitempty"`
	Vol       *float64  `json:"vol,omitempty"`
	Amount    *float64  `json:"amount,omitempty"`
	Source    string    `json:"source"`
}

type RecommendRepo struct {
	db *sql.DB
}

func NewRecommendRepo(db *sql.DB) *RecommendRepo {
	return &RecommendRepo{db: db}
}

func (r *RecommendRepo) ListRecommendations(ctx context.Context, asOf, assetClass, modelVersion string, limit int) ([]Recommendation, error) {
	if limit <= 0 || limit > 200 {
		limit = 50
	}
	// Default production track: rules-v4*; research models (lgb-v1) opt-in via model_version.
	if modelVersion == "" {
		modelVersion = "rules-v4%"
	}
	q := `
		SELECT id, as_of_date, asset_class, symbol, name, rank_no, score,
		       score_detail, tags, reasons, risk_notes, model_version, created_at, updated_at
		FROM recommendation_snapshot
		WHERE (? = '' OR as_of_date = ?)
		  AND (? = '' OR asset_class = ?)
		  AND (? = '' OR model_version LIKE ?)
		ORDER BY as_of_date DESC, asset_class, rank_no
		LIMIT ?`
	rows, err := r.db.QueryContext(ctx, q, asOf, asOf, assetClass, assetClass, modelVersion, modelVersion, limit)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	return scanRecommendations(rows)
}

func (r *RecommendRepo) LatestRecommendations(ctx context.Context, assetClass, modelVersion string, limit int) ([]Recommendation, error) {
	if limit <= 0 || limit > 200 {
		limit = 50
	}
	var maxDate sql.NullTime
	err := r.db.QueryRowContext(ctx, `SELECT MAX(as_of_date) FROM recommendation_snapshot`).Scan(&maxDate)
	if err != nil {
		return nil, err
	}
	if !maxDate.Valid {
		return []Recommendation{}, nil
	}
	asOf := maxDate.Time.Format("2006-01-02")
	return r.ListRecommendations(ctx, asOf, assetClass, modelVersion, limit)
}

func scanRecommendations(rows *sql.Rows) ([]Recommendation, error) {
	out := make([]Recommendation, 0)
	for rows.Next() {
		var it Recommendation
		var tags, risks sql.NullString
		var detail, reasons []byte
		if err := rows.Scan(
			&it.ID, &it.AsOfDate, &it.AssetClass, &it.Symbol, &it.Name, &it.RankNo, &it.Score,
			&detail, &tags, &reasons, &risks, &it.ModelVersion, &it.CreatedAt, &it.UpdatedAt,
		); err != nil {
			return nil, err
		}
		it.ScoreDetail = json.RawMessage(detail)
		it.Reasons = json.RawMessage(reasons)
		if tags.Valid {
			it.Tags = json.RawMessage(tags.String)
		}
		if risks.Valid {
			it.RiskNotes = json.RawMessage(risks.String)
		}
		out = append(out, it)
	}
	return out, rows.Err()
}

func (r *RecommendRepo) ListFunds(ctx context.Context, market, fundType, query string, limit, offset int) ([]FundBasic, error) {
	if limit <= 0 || limit > 500 {
		limit = 50
	}
	if offset < 0 {
		offset = 0
	}
	q := `
		SELECT id, symbol, code, name, fund_type, market, management, status, found_date, list_date, created_at, updated_at
		FROM fund_basic
		WHERE (? = '' OR market = ?)
		  AND (? = '' OR fund_type LIKE CONCAT('%', ?, '%'))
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
	rows, err := r.db.QueryContext(ctx, q, market, market, fundType, fundType, query, query, query, query, query, query, query, limit, offset)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]FundBasic, 0)
	for rows.Next() {
		var it FundBasic
		if err := rows.Scan(
			&it.ID, &it.Symbol, &it.Code, &it.Name, &it.FundType, &it.Market, &it.Management,
			&it.Status, &it.FoundDate, &it.ListDate, &it.CreatedAt, &it.UpdatedAt,
		); err != nil {
			return nil, err
		}
		out = append(out, it)
	}
	return out, rows.Err()
}

type FundProfile struct {
	Symbol      string     `json:"symbol"`
	Code        string     `json:"code"`
	Name        string     `json:"name"`
	FundType    string     `json:"fund_type"`
	Market      string     `json:"market"`
	Management  *string    `json:"management,omitempty"`
	FundManager *string    `json:"fund_manager,omitempty"`
	Custodian   *string    `json:"custodian,omitempty"`
	Benchmark   *string    `json:"benchmark,omitempty"`
	AssetScale  *string    `json:"asset_scale,omitempty"`
	TopHoldings *string    `json:"top_holdings,omitempty"`
	MFee        *float64   `json:"m_fee,omitempty"`
	CFee        *float64   `json:"c_fee,omitempty"`
	FoundDate   *time.Time `json:"found_date,omitempty"`
	ListDate    *time.Time `json:"list_date,omitempty"`
}

func (r *RecommendRepo) GetFund(ctx context.Context, symbol string) (*FundProfile, error) {
	row := r.db.QueryRowContext(ctx, `
		SELECT symbol, code, name, fund_type, market, management, fund_manager, custodian,
		       benchmark, asset_scale, top_holdings, m_fee, c_fee, found_date, list_date
		FROM fund_basic WHERE symbol=? OR code=? LIMIT 1`, symbol, symbol)
	var it FundProfile
	err := row.Scan(
		&it.Symbol, &it.Code, &it.Name, &it.FundType, &it.Market, &it.Management, &it.FundManager,
		&it.Custodian, &it.Benchmark, &it.AssetScale, &it.TopHoldings, &it.MFee, &it.CFee,
		&it.FoundDate, &it.ListDate,
	)
	if err == sql.ErrNoRows {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return &it, nil
}

func (r *RecommendRepo) ListFundNav(ctx context.Context, symbol string, limit int) ([]FundNav, error) {
	if limit <= 0 || limit > 1500 {
		limit = 250
	}
	rows, err := r.db.QueryContext(ctx, `
		SELECT id, symbol, nav_date, unit_nav, accum_nav, adj_nav, daily_return, source
		FROM fund_nav WHERE symbol = ?
		ORDER BY nav_date DESC LIMIT ?`, symbol, limit)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]FundNav, 0)
	for rows.Next() {
		var it FundNav
		if err := rows.Scan(
			&it.ID, &it.Symbol, &it.NavDate, &it.UnitNav, &it.AccumNav, &it.AdjNav, &it.DailyReturn, &it.Source,
		); err != nil {
			return nil, err
		}
		out = append(out, it)
	}
	return out, rows.Err()
}

func (r *RecommendRepo) ListETFBars(ctx context.Context, symbol string, limit int) ([]ETFBar, error) {
	if limit <= 0 || limit > 1500 {
		limit = 250
	}
	rows, err := r.db.QueryContext(ctx, `
		SELECT id, symbol, trade_date, open, high, low, close, pct_chg, vol, amount, source
		FROM etf_bars WHERE symbol = ?
		ORDER BY trade_date DESC LIMIT ?`, symbol, limit)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]ETFBar, 0)
	for rows.Next() {
		var it ETFBar
		if err := rows.Scan(
			&it.ID, &it.Symbol, &it.TradeDate, &it.Open, &it.High, &it.Low, &it.Close,
			&it.PctChg, &it.Vol, &it.Amount, &it.Source,
		); err != nil {
			return nil, err
		}
		out = append(out, it)
	}
	return out, rows.Err()
}

func (r *RecommendRepo) Dashboard(ctx context.Context) (map[string]interface{}, error) {
	out := map[string]interface{}{}
	var instruments, bars, etfN, fundNavN, openFundN, recN int
	var barsMax, navMax, recMax sql.NullTime
	var doctorLevel sql.NullString
	var dvN, basicN, debtN, finLatestN int
	var basicAsOf string
	var listDateN, noBarsN int

	run := func(fn func() error) error { return fn() }

	// Parallelize independent aggregates — dashboard was sequential and slow on large tables.
	errs := make(chan error, 10)
	go func() { errs <- run(func() error { return r.db.QueryRowContext(ctx, `SELECT COUNT(*) FROM instruments`).Scan(&instruments) }) }()
	go func() {
		errs <- run(func() error {
			return r.db.QueryRowContext(ctx, `SELECT COUNT(*), MAX(trade_date) FROM daily_bars`).Scan(&bars, &barsMax)
		})
	}()
	go func() {
		errs <- run(func() error {
			return r.db.QueryRowContext(ctx, `SELECT COUNT(*) FROM fund_basic WHERE fund_type='ETF'`).Scan(&etfN)
		})
	}()
	go func() {
		errs <- run(func() error {
			return r.db.QueryRowContext(ctx, `SELECT COUNT(*) FROM fund_basic WHERE market='O'`).Scan(&openFundN)
		})
	}()
	go func() {
		errs <- run(func() error {
			return r.db.QueryRowContext(ctx, `SELECT COUNT(*), MAX(nav_date) FROM fund_nav`).Scan(&fundNavN, &navMax)
		})
	}()
	go func() {
		errs <- run(func() error {
			return r.db.QueryRowContext(ctx, `SELECT COUNT(*), MAX(as_of_date) FROM recommendation_snapshot`).Scan(&recN, &recMax)
		})
	}()
	go func() {
		errs <- run(func() error {
			_ = r.db.QueryRowContext(ctx, `
				SELECT message FROM sync_job
				WHERE job_type='doctor' AND status='success'
				ORDER BY finished_at DESC LIMIT 1`).Scan(&doctorLevel)
			return nil
		})
	}()
	go func() {
		errs <- run(func() error {
			var densest sql.NullTime
			if err := r.db.QueryRowContext(ctx, `
				SELECT trade_date FROM (
				  SELECT trade_date, COUNT(*) AS c, SUM(dv_ttm IS NOT NULL) AS dv
				  FROM daily_basic
				  WHERE trade_date >= DATE_SUB(CURDATE(), INTERVAL 21 DAY)
				  GROUP BY trade_date
				  ORDER BY dv DESC, c DESC, trade_date DESC
				  LIMIT 1
				) densest`).Scan(&densest); err != nil {
				return err
			}
			if !densest.Valid {
				return nil
			}
			d := densest.Time.Format("2006-01-02")
			basicAsOf = d
			if err := r.db.QueryRowContext(ctx, `SELECT COUNT(*) FROM daily_basic WHERE trade_date=? AND dv_ttm IS NOT NULL`, d).Scan(&dvN); err != nil {
				return err
			}
			return r.db.QueryRowContext(ctx, `SELECT COUNT(*) FROM daily_basic WHERE trade_date=?`, d).Scan(&basicN)
		})
	}()
	go func() {
		errs <- run(func() error {
			return r.db.QueryRowContext(ctx, `
				SELECT
				  COALESCE(SUM(CASE WHEN f.debt_to_asset IS NOT NULL THEN 1 ELSE 0 END),0),
				  COUNT(*)
				FROM financials f
				INNER JOIN (
				  SELECT symbol, MAX(end_date) AS mx FROM financials GROUP BY symbol
				) t ON f.symbol=t.symbol AND f.end_date=t.mx`).Scan(&debtN, &finLatestN)
		})
	}()
	go func() {
		errs <- run(func() error {
			if err := r.db.QueryRowContext(ctx, `SELECT COUNT(*) FROM instruments WHERE list_date IS NOT NULL`).Scan(&listDateN); err != nil {
				return err
			}
			return r.db.QueryRowContext(ctx, `
				SELECT COUNT(*) FROM instruments i
				LEFT JOIN (SELECT DISTINCT symbol AS s FROM daily_bars) b ON i.symbol=b.s
				WHERE i.status='L' AND b.s IS NULL`).Scan(&noBarsN)
		})
	}()
	for i := 0; i < 10; i++ {
		if err := <-errs; err != nil {
			// non-fatal: keep partial dashboard
			_ = err
		}
	}

	out["instruments"] = instruments
	out["daily_bars_count"] = bars
	if barsMax.Valid {
		out["daily_bars_max_date"] = barsMax.Time.Format("2006-01-02")
	}
	out["etf_count"] = etfN
	out["open_fund_count"] = openFundN
	out["fund_nav_count"] = fundNavN
	if navMax.Valid {
		out["fund_nav_max_date"] = navMax.Time.Format("2006-01-02")
	}
	out["recommendation_count"] = recN
	if recMax.Valid {
		out["recommendation_max_date"] = recMax.Time.Format("2006-01-02")
	}
	if doctorLevel.Valid {
		out["doctor_message"] = doctorLevel.String
	}
	out["dv_ttm_count"] = dvN
	out["daily_basic_latest_count"] = basicN
	if basicAsOf != "" {
		out["daily_basic_asof"] = basicAsOf
	}
	out["debt_to_asset_count"] = debtN
	out["financials_latest_count"] = finLatestN
	out["list_date_count"] = listDateN
	out["no_bars_count"] = noBarsN
	return out, nil
}
