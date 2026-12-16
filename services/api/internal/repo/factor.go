package repo

import (
	"context"
	"database/sql"
	"encoding/json"
	"strconv"
)

type FactorRepo struct {
	db *sql.DB
}

func NewFactorRepo(db *sql.DB) *FactorRepo {
	return &FactorRepo{db: db}
}

type ICFactorRow struct {
	FactorCode string  `json:"factor_code"`
	Name       string  `json:"name"`
	Category   string  `json:"category"`
	N          int     `json:"n"`
	MeanIC     float64 `json:"mean_ic"`
	ICIR       float64 `json:"icir"`
	HitRate    float64 `json:"hit_rate"`
	LastIC     float64 `json:"last_ic"`
	LastDate   string  `json:"last_date"`
}

func (r *FactorRepo) ICSummary(ctx context.Context, horizon, lookback int) (map[string]interface{}, error) {
	if horizon <= 0 {
		horizon = 20
	}
	if lookback <= 0 {
		lookback = 120
	}
	rows, err := r.db.QueryContext(ctx, `
		SELECT f.factor_code,
		       COALESCE(MAX(d.name), f.factor_code) AS name,
		       COALESCE(MAX(d.category), '') AS category,
		       COUNT(*) AS n,
		       AVG(f.rank_ic) AS mean_ic,
		       CASE WHEN STDDEV_SAMP(f.rank_ic) IS NULL OR STDDEV_SAMP(f.rank_ic)=0 THEN 0
		            ELSE AVG(f.rank_ic)/STDDEV_SAMP(f.rank_ic) END AS icir,
		       AVG(CASE WHEN f.rank_ic > 0 THEN 1 ELSE 0 END) AS hit_rate,
		       SUBSTRING_INDEX(GROUP_CONCAT(f.rank_ic ORDER BY f.as_of_date DESC), ',', 1) AS last_ic,
		       MAX(f.as_of_date) AS last_date
		FROM factor_ic_daily f
		LEFT JOIN factor_definition d ON d.factor_code=f.factor_code AND d.enabled=1
		WHERE f.horizon=?
		  AND f.as_of_date >= DATE_SUB(
		        COALESCE((SELECT MAX(as_of_date) FROM factor_ic_daily WHERE horizon=?), CURDATE()),
		        INTERVAL ? DAY)
		GROUP BY f.factor_code
		ORDER BY ABS(AVG(f.rank_ic)) DESC
	`, horizon, horizon, lookback)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	factors := make([]ICFactorRow, 0)
	alerts := make([]string, 0)
	for rows.Next() {
		var it ICFactorRow
		var mean, icir, hit sql.NullFloat64
		var lastDate sql.NullTime
		var cat, lastStr sql.NullString
		if err := rows.Scan(&it.FactorCode, &it.Name, &cat, &it.N, &mean, &icir, &hit, &lastStr, &lastDate); err != nil {
			return nil, err
		}
		if cat.Valid {
			it.Category = cat.String
		}
		if mean.Valid {
			it.MeanIC = mean.Float64
		}
		if icir.Valid {
			it.ICIR = icir.Float64
		}
		if hit.Valid {
			it.HitRate = hit.Float64
		}
		if lastStr.Valid {
			if v, err := strconv.ParseFloat(lastStr.String, 64); err == nil {
				it.LastIC = v
			}
		}
		if lastDate.Valid {
			it.LastDate = lastDate.Time.Format("2006-01-02")
		}
		if it.N >= 8 {
			if abs(it.MeanIC) < 0.02 {
				alerts = append(alerts, it.FactorCode+": weak |mean IC|")
			}
			if it.ICIR < 0.3 && it.MeanIC > 0 {
				alerts = append(alerts, it.FactorCode+": low ICIR")
			}
		}
		factors = append(factors, it)
	}
	return map[string]interface{}{
		"horizon":      horizon,
		"lookback":     lookback,
		"factor_count": len(factors),
		"factors":      factors,
		"alerts":       alerts,
	}, rows.Err()
}

func abs(v float64) float64 {
	if v < 0 {
		return -v
	}
	return v
}

type BacktestRepo struct {
	db *sql.DB
}

func NewBacktestRepo(db *sql.DB) *BacktestRepo {
	return &BacktestRepo{db: db}
}

func (r *BacktestRepo) scanRun(
	ctx context.Context,
	runID, model, status string,
	start, end sql.NullTime,
	params, metrics sql.NullString,
	message sql.NullString,
	created sql.NullTime,
) (map[string]interface{}, error) {
	out := map[string]interface{}{
		"run_id":        runID,
		"model_version": model,
		"status":        status,
	}
	if start.Valid {
		out["start_date"] = start.Time.Format("2006-01-02")
	}
	if end.Valid {
		out["end_date"] = end.Time.Format("2006-01-02")
	}
	if message.Valid {
		out["message"] = message.String
	}
	if created.Valid {
		out["created_at"] = created.Time
	}
	if params.Valid {
		var p interface{}
		_ = json.Unmarshal([]byte(params.String), &p)
		out["params"] = p
	}
	if metrics.Valid {
		var m interface{}
		_ = json.Unmarshal([]byte(metrics.String), &m)
		out["metrics"] = m
	}

	navRows, err := r.db.QueryContext(ctx, `
		SELECT trade_date, nav, benchmark_nav FROM backtest_nav WHERE run_id=? ORDER BY trade_date
	`, runID)
	if err != nil {
		return out, nil
	}
	defer navRows.Close()
	nav := make([]map[string]interface{}, 0)
	for navRows.Next() {
		var d sql.NullTime
		var n float64
		var b sql.NullFloat64
		if err := navRows.Scan(&d, &n, &b); err != nil {
			continue
		}
		row := map[string]interface{}{"nav": n}
		if d.Valid {
			row["trade_date"] = d.Time.Format("2006-01-02")
		}
		if b.Valid {
			row["benchmark_nav"] = b.Float64
		}
		nav = append(nav, row)
	}
	out["nav"] = nav
	return out, nil
}

func (r *BacktestRepo) Latest(ctx context.Context) (map[string]interface{}, error) {
	var (
		runID, model, status string
		start, end           sql.NullTime
		params, metrics      sql.NullString
		message              sql.NullString
		created              sql.NullTime
	)
	err := r.db.QueryRowContext(ctx, `
		SELECT run_id, model_version, start_date, end_date, params_json, metrics_json, status, message, created_at
		FROM backtest_run
		ORDER BY created_at DESC LIMIT 1
	`).Scan(&runID, &model, &start, &end, &params, &metrics, &status, &message, &created)
	if err == sql.ErrNoRows {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return r.scanRun(ctx, runID, model, status, start, end, params, metrics, message, created)
}

func (r *BacktestRepo) Get(ctx context.Context, runID string) (map[string]interface{}, error) {
	var (
		model, status string
		start, end    sql.NullTime
		params, metrics sql.NullString
		message       sql.NullString
		created       sql.NullTime
	)
	err := r.db.QueryRowContext(ctx, `
		SELECT model_version, start_date, end_date, params_json, metrics_json, status, message, created_at
		FROM backtest_run
		WHERE run_id=?
	`, runID).Scan(&model, &start, &end, &params, &metrics, &status, &message, &created)
	if err == sql.ErrNoRows {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return r.scanRun(ctx, runID, model, status, start, end, params, metrics, message, created)
}
