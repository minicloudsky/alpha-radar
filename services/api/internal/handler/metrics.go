package handler

import (
	"database/sql"
	"fmt"
	"net/http"
	"strings"
	"time"
)

type MetricsHandler struct {
	db *sql.DB
}

func NewMetricsHandler(db *sql.DB) *MetricsHandler {
	return &MetricsHandler{db: db}
}

// Prometheus scrapes plain text; keep open even when API_TOKEN is set.
func (h *MetricsHandler) Prometheus(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	var b strings.Builder
	b.WriteString("# HELP alpha_radar_up 1 if metrics handler responds\n")
	b.WriteString("# TYPE alpha_radar_up gauge\n")
	b.WriteString("alpha_radar_up 1\n")

	writeGauge := func(name, help string, v float64, labels string) {
		b.WriteString("# HELP " + name + " " + help + "\n")
		b.WriteString("# TYPE " + name + " gauge\n")
		if labels == "" {
			fmt.Fprintf(&b, "%s %g\n", name, v)
		} else {
			fmt.Fprintf(&b, "%s{%s} %g\n", name, labels, v)
		}
	}

	// Job status counts
	rows, err := h.db.QueryContext(ctx, `
		SELECT status, COUNT(*) FROM sync_job
		WHERE created_at >= (NOW() - INTERVAL 7 DAY)
		GROUP BY status`)
	if err == nil {
		defer rows.Close()
		b.WriteString("# HELP alpha_radar_jobs jobs in last 7d by status\n")
		b.WriteString("# TYPE alpha_radar_jobs gauge\n")
		for rows.Next() {
			var st string
			var c int64
			if rows.Scan(&st, &c) == nil {
				fmt.Fprintf(&b, "alpha_radar_jobs{status=%q} %g\n", st, float64(c))
			}
		}
	}

	// Running / pending age (seconds since updated)
	var pending, running int64
	_ = h.db.QueryRowContext(ctx, `SELECT COUNT(*) FROM sync_job WHERE status='pending'`).Scan(&pending)
	_ = h.db.QueryRowContext(ctx, `SELECT COUNT(*) FROM sync_job WHERE status='running'`).Scan(&running)
	writeGauge("alpha_radar_jobs_pending", "pending jobs", float64(pending), "")
	writeGauge("alpha_radar_jobs_running", "running jobs", float64(running), "")

	var failRate float64
	var total, failed int64
	_ = h.db.QueryRowContext(ctx, `
		SELECT
		  COALESCE(SUM(status IN ('failed','cancelled')),0),
		  COUNT(*)
		FROM sync_job WHERE created_at >= (NOW() - INTERVAL 1 DAY)`).Scan(&failed, &total)
	if total > 0 {
		failRate = float64(failed) / float64(total)
	}
	writeGauge("alpha_radar_job_fail_rate_1d", "failed+cancelled / total jobs last 1d", failRate, "")

	// Coverage proxies
	var stockN, barSym int64
	_ = h.db.QueryRowContext(ctx, `SELECT COUNT(*) FROM instruments WHERE status='L'`).Scan(&stockN)
	_ = h.db.QueryRowContext(ctx, `
		SELECT COUNT(DISTINCT symbol) FROM daily_bars
		WHERE trade_date=(SELECT MAX(trade_date) FROM daily_bars)`).Scan(&barSym)
	cov := 0.0
	if stockN > 0 {
		cov = float64(barSym) / float64(stockN)
	}
	writeGauge("alpha_radar_stock_bar_coverage", "symbols with bars on max trade_date / listed", cov, "")

	// Prefer recent basic slice with best dv coverage (avoid calendar-today sparse patches / empty bars dates).
	var dvN, basicN int64
	_ = h.db.QueryRowContext(ctx, `
		SELECT COUNT(*) FROM daily_basic
		WHERE trade_date=(
		  SELECT trade_date FROM (
		    SELECT trade_date, COUNT(*) AS c, SUM(dv_ttm IS NOT NULL) AS dv
		    FROM daily_basic
		    WHERE trade_date >= DATE_SUB(CURDATE(), INTERVAL 21 DAY)
		    GROUP BY trade_date
		    ORDER BY dv DESC, c DESC, trade_date DESC
		    LIMIT 1
		  ) densest
		) AND dv_ttm IS NOT NULL`).Scan(&dvN)
	_ = h.db.QueryRowContext(ctx, `
		SELECT COUNT(*) FROM daily_basic
		WHERE trade_date=(
		  SELECT trade_date FROM (
		    SELECT trade_date, COUNT(*) AS c, SUM(dv_ttm IS NOT NULL) AS dv
		    FROM daily_basic
		    WHERE trade_date >= DATE_SUB(CURDATE(), INTERVAL 21 DAY)
		    GROUP BY trade_date
		    ORDER BY dv DESC, c DESC, trade_date DESC
		    LIMIT 1
		  ) densest
		)`).Scan(&basicN)
	writeGauge("alpha_radar_dv_ttm_count", "dv_ttm non-null on best-coverage recent basic date", float64(dvN), "")
	writeGauge("alpha_radar_daily_basic_count", "daily_basic rows on best-coverage recent date", float64(basicN), "")

	var roaN int64
	_ = h.db.QueryRowContext(ctx, `SELECT COUNT(*) FROM financials WHERE roa IS NOT NULL`).Scan(&roaN)
	writeGauge("alpha_radar_financials_roa_count", "financials rows with roa", float64(roaN), "")

	var debtN, finLatestN int64
	_ = h.db.QueryRowContext(ctx, `
		SELECT
		  SUM(CASE WHEN f.debt_to_asset IS NOT NULL THEN 1 ELSE 0 END),
		  COUNT(*)
		FROM financials f
		INNER JOIN (
		  SELECT symbol, MAX(end_date) AS mx FROM financials GROUP BY symbol
		) t ON f.symbol=t.symbol AND f.end_date=t.mx`).Scan(&debtN, &finLatestN)
	writeGauge("alpha_radar_financials_debt_count", "latest financials rows with debt_to_asset", float64(debtN), "")
	writeGauge("alpha_radar_financials_latest_count", "latest financials rows", float64(finLatestN), "")

	var recN int64
	_ = h.db.QueryRowContext(ctx, `
		SELECT COUNT(*) FROM recommendation_snapshot
		WHERE as_of_date=(SELECT MAX(as_of_date) FROM recommendation_snapshot)`).Scan(&recN)
	writeGauge("alpha_radar_recommendation_count", "latest recommendation rows", float64(recN), "")

	writeGauge("alpha_radar_scrape_unixtime", "unix time of scrape", float64(time.Now().Unix()), "")

	w.Header().Set("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
	w.WriteHeader(http.StatusOK)
	_, _ = w.Write([]byte(b.String()))
}
