package repo

import (
	"context"
	"database/sql"
	"fmt"
	"time"
)

type PortfolioRepo struct {
	db *sql.DB
}

func NewPortfolioRepo(db *sql.DB) *PortfolioRepo {
	return &PortfolioRepo{db: db}
}

func (r *PortfolioRepo) EnsureDefault(ctx context.Context) (int64, error) {
	_, err := r.db.ExecContext(ctx, `
		INSERT IGNORE INTO paper_portfolio (id, name, cash, note)
		VALUES (1, 'default', 1000000, '研究用纸面组合')`)
	if err != nil {
		return 0, err
	}
	var id int64
	err = r.db.QueryRowContext(ctx, `SELECT id FROM paper_portfolio WHERE name='default' LIMIT 1`).Scan(&id)
	return id, err
}

type PosInput struct {
	Symbol     string
	AssetClass string
	Name       string
	Qty        float64
	EntryPrice float64
	EntryDate  string
}

func (r *PortfolioRepo) ReplaceFromRecs(ctx context.Context, portfolioID int64, positions []PosInput, cashLeft float64) error {
	tx, err := r.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer func() { _ = tx.Rollback() }()
	if _, err := tx.ExecContext(ctx, `DELETE FROM paper_position WHERE portfolio_id=?`, portfolioID); err != nil {
		return err
	}
	for _, p := range positions {
		ac := p.AssetClass
		if ac == "" {
			ac = "stock"
		}
		if _, err := tx.ExecContext(ctx, `
			INSERT INTO paper_position
			  (portfolio_id, symbol, asset_class, name, qty, entry_price, entry_date, last_price, mark_date)
			VALUES (?,?,?,?,?,?,?,?,?)
			ON DUPLICATE KEY UPDATE
			  qty=VALUES(qty), entry_price=VALUES(entry_price), entry_date=VALUES(entry_date),
			  name=VALUES(name), last_price=VALUES(last_price), mark_date=VALUES(mark_date)`,
			portfolioID, p.Symbol, ac, p.Name, p.Qty, p.EntryPrice, p.EntryDate, p.EntryPrice, p.EntryDate,
		); err != nil {
			return err
		}
	}
	if _, err := tx.ExecContext(ctx, `UPDATE paper_portfolio SET cash=? WHERE id=?`, cashLeft, portfolioID); err != nil {
		return err
	}
	return tx.Commit()
}

func (r *PortfolioRepo) MarkToMarket(ctx context.Context, portfolioID int64) error {
	rows, err := r.db.QueryContext(ctx, `
		SELECT id, symbol, asset_class FROM paper_position WHERE portfolio_id=?`, portfolioID)
	if err != nil {
		return err
	}
	defer rows.Close()
	type row struct {
		id   int64
		sym  string
		ac   string
	}
	var list []row
	for rows.Next() {
		var x row
		if err := rows.Scan(&x.id, &x.sym, &x.ac); err != nil {
			continue
		}
		list = append(list, x)
	}
	for _, x := range list {
		var price sql.NullFloat64
		var d sql.NullTime
		if x.ac == "etf" {
			_ = r.db.QueryRowContext(ctx, `
				SELECT close, trade_date FROM etf_bars WHERE symbol=? ORDER BY trade_date DESC LIMIT 1`, x.sym).Scan(&price, &d)
		} else if x.ac == "fund" {
			_ = r.db.QueryRowContext(ctx, `
				SELECT unit_nav, nav_date FROM fund_nav WHERE symbol=? ORDER BY nav_date DESC LIMIT 1`, x.sym).Scan(&price, &d)
		} else {
			_ = r.db.QueryRowContext(ctx, `
				SELECT close, trade_date FROM daily_bars WHERE symbol=? ORDER BY trade_date DESC LIMIT 1`, x.sym).Scan(&price, &d)
		}
		if !price.Valid {
			continue
		}
		var md interface{}
		if d.Valid {
			md = d.Time.Format("2006-01-02")
		} else {
			md = time.Now().Format("2006-01-02")
		}
		_, _ = r.db.ExecContext(ctx, `
			UPDATE paper_position SET last_price=?, mark_date=? WHERE id=?`, price.Float64, md, x.id)
	}
	return nil
}

func (r *PortfolioRepo) EquityCurve(ctx context.Context, portfolioID int64, days int) ([]map[string]interface{}, error) {
	if days <= 0 || days > 500 {
		days = 60
	}
	rows, err := r.db.QueryContext(ctx, `
		SELECT symbol, asset_class, qty, entry_price, entry_date
		FROM paper_position WHERE portfolio_id=?`, portfolioID)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	type pos struct {
		sym, ac string
		qty     float64
		entry   float64
		ed      string
	}
	var list []pos
	for rows.Next() {
		var p pos
		var ed sql.NullTime
		if err := rows.Scan(&p.sym, &p.ac, &p.qty, &p.entry, &ed); err != nil {
			continue
		}
		if ed.Valid {
			p.ed = ed.Time.Format("2006-01-02")
		}
		list = append(list, p)
	}
	if len(list) == 0 {
		return []map[string]interface{}{}, nil
	}
	// use stock calendar dates from first stock-like position
	dateRows, err := r.db.QueryContext(ctx, `
		SELECT DISTINCT trade_date FROM daily_bars
		WHERE trade_date >= DATE_SUB((SELECT MAX(trade_date) FROM daily_bars), INTERVAL ? DAY)
		ORDER BY trade_date`, days+30)
	if err != nil {
		return nil, err
	}
	defer dateRows.Close()
	var dates []time.Time
	for dateRows.Next() {
		var d time.Time
		if dateRows.Scan(&d) == nil {
			dates = append(dates, d)
		}
	}
	if len(dates) > days {
		dates = dates[len(dates)-days:]
	}
	out := make([]map[string]interface{}, 0, len(dates))
	for _, d := range dates {
		ds := d.Format("2006-01-02")
		mv := 0.0
		ok := 0
		for _, p := range list {
			if p.ed != "" && ds < p.ed {
				mv += p.entry * p.qty
				ok++
				continue
			}
			var px sql.NullFloat64
			switch p.ac {
			case "etf":
				_ = r.db.QueryRowContext(ctx, `
					SELECT close FROM etf_bars WHERE symbol=? AND trade_date<=? ORDER BY trade_date DESC LIMIT 1`,
					p.sym, ds).Scan(&px)
			case "fund":
				_ = r.db.QueryRowContext(ctx, `
					SELECT unit_nav FROM fund_nav WHERE symbol=? AND nav_date<=? ORDER BY nav_date DESC LIMIT 1`,
					p.sym, ds).Scan(&px)
			default:
				_ = r.db.QueryRowContext(ctx, `
					SELECT close FROM daily_bars WHERE symbol=? AND trade_date<=? ORDER BY trade_date DESC LIMIT 1`,
					p.sym, ds).Scan(&px)
			}
			if px.Valid {
				mv += px.Float64 * p.qty
				ok++
			} else {
				mv += p.entry * p.qty
			}
		}
		var cash float64
		_ = r.db.QueryRowContext(ctx, `SELECT cash FROM paper_portfolio WHERE id=?`, portfolioID).Scan(&cash)
		out = append(out, map[string]interface{}{
			"trade_date":   ds,
			"equity":       cash + mv,
			"market_value": mv,
			"marked":       ok,
		})
	}
	return out, nil
}

func (r *PortfolioRepo) Snapshot(ctx context.Context, portfolioID int64) (map[string]interface{}, error) {
	var name string
	var cash float64
	err := r.db.QueryRowContext(ctx, `SELECT name, cash FROM paper_portfolio WHERE id=?`, portfolioID).Scan(&name, &cash)
	if err == sql.ErrNoRows {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	rows, err := r.db.QueryContext(ctx, `
		SELECT symbol, asset_class, name, qty, entry_price, entry_date, last_price, mark_date
		FROM paper_position WHERE portfolio_id=? ORDER BY symbol`, portfolioID)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	items := make([]map[string]interface{}, 0)
	mv := 0.0
	cost := 0.0
	for rows.Next() {
		var sym, ac string
		var nm sql.NullString
		var qty, entry float64
		var last sql.NullFloat64
		var ed, md sql.NullTime
		if err := rows.Scan(&sym, &ac, &nm, &qty, &entry, &ed, &last, &md); err != nil {
			continue
		}
		mark := entry
		if last.Valid {
			mark = last.Float64
		}
		pnl := (mark - entry) * qty
		pnlPct := 0.0
		if entry != 0 {
			pnlPct = (mark/entry - 1) * 100
		}
		mv += mark * qty
		cost += entry * qty
		row := map[string]interface{}{
			"symbol":      sym,
			"asset_class": ac,
			"qty":         qty,
			"entry_price": entry,
			"last_price":  mark,
			"market_value": mark * qty,
			"pnl":         pnl,
			"pnl_pct":     pnlPct,
		}
		if nm.Valid {
			row["name"] = nm.String
		}
		if ed.Valid {
			row["entry_date"] = ed.Time.Format("2006-01-02")
		}
		if md.Valid {
			row["mark_date"] = md.Time.Format("2006-01-02")
		}
		items = append(items, row)
	}
	total := cash + mv
	ret := 0.0
	base := cash + cost
	if base > 0 {
		ret = (total/base - 1) * 100
	}
	curve, _ := r.EquityCurve(ctx, portfolioID, 60)
	return map[string]interface{}{
		"portfolio_id":   portfolioID,
		"name":           name,
		"cash":           cash,
		"market_value":   mv,
		"cost_basis":     cost,
		"total_equity":   total,
		"return_pct":     ret,
		"position_count": len(items),
		"positions":      items,
		"equity_curve":   curve,
		"disclaimer":     "纸面模拟，非实盘；价格取最近收盘/净值。",
	}, nil
}

func (r *PortfolioRepo) LatestRecPrices(ctx context.Context, assetClass string, topN int) ([]PosInput, error) {
	if topN <= 0 {
		topN = 20
	}
	rows, err := r.db.QueryContext(ctx, `
		SELECT r.symbol, r.name, r.asset_class, r.as_of_date
		FROM recommendation_snapshot r
		INNER JOIN (
		  SELECT MAX(as_of_date) AS d FROM recommendation_snapshot WHERE asset_class=?
		) t ON r.as_of_date=t.d
		WHERE r.asset_class=?
		ORDER BY r.rank_no ASC
		LIMIT ?`, assetClass, assetClass, topN)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := make([]PosInput, 0)
	for rows.Next() {
		var sym, name, ac string
		var ad sql.NullTime
		if err := rows.Scan(&sym, &name, &ac, &ad); err != nil {
			continue
		}
		var price sql.NullFloat64
		ed := time.Now().Format("2006-01-02")
		if ad.Valid {
			ed = ad.Time.Format("2006-01-02")
		}
		switch ac {
		case "etf":
			_ = r.db.QueryRowContext(ctx, `
				SELECT close FROM etf_bars WHERE symbol=? ORDER BY trade_date DESC LIMIT 1`, sym).Scan(&price)
		case "fund":
			_ = r.db.QueryRowContext(ctx, `
				SELECT unit_nav FROM fund_nav WHERE symbol=? ORDER BY nav_date DESC LIMIT 1`, sym).Scan(&price)
		default:
			_ = r.db.QueryRowContext(ctx, `
				SELECT close FROM daily_bars WHERE symbol=? ORDER BY trade_date DESC LIMIT 1`, sym).Scan(&price)
		}
		if !price.Valid || price.Float64 <= 0 {
			continue
		}
		out = append(out, PosInput{
			Symbol: sym, AssetClass: ac, Name: name, EntryPrice: price.Float64, EntryDate: ed,
		})
	}
	if len(out) == 0 {
		return nil, fmt.Errorf("no recommendations with prices for %s", assetClass)
	}
	return out, nil
}
