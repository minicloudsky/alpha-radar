package handler

import (
	"context"
	"database/sql"
	"encoding/json"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"time"
)

type DoctorHandler struct {
	db               *sql.DB
	doctorReportPath string
	histGapsPath     string
}

func NewDoctorHandler(db *sql.DB, dataRoot string) *DoctorHandler {
	root := strings.TrimSpace(dataRoot)
	if root == "" {
		root = "data"
	}
	return &DoctorHandler{
		db:               db,
		doctorReportPath: filepath.Join(root, "doctor", "latest.json"),
		histGapsPath:     filepath.Join(root, "doctor", "hist_gaps_latest.json"),
	}
}

func getenvDefault(key, def string) string {
	if v := strings.TrimSpace(os.Getenv(key)); v != "" {
		return v
	}
	return def
}

func readJSONFile(path string) (map[string]any, error) {
	b, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var out map[string]any
	if err := json.Unmarshal(b, &out); err != nil {
		return nil, err
	}
	return out, nil
}

func parseReportFileFromMessage(message string) string {
	var m map[string]any
	if err := json.Unmarshal([]byte(message), &m); err != nil {
		return ""
	}
	if p, ok := m["report_file"].(string); ok {
		return strings.TrimSpace(p)
	}
	return ""
}

// Latest returns the full doctor report (file-first) with job metadata.
func (h *DoctorHandler) Latest(w http.ResponseWriter, r *http.Request) {
	row := h.db.QueryRowContext(r.Context(), `
		SELECT job_id, status, message, created_at, finished_at
		FROM sync_job
		WHERE job_type = 'doctor'
		ORDER BY id DESC
		LIMIT 1
	`)
	var jobID, status string
	var message sql.NullString
	var createdAt time.Time
	var finishedAt sql.NullTime
	if err := row.Scan(&jobID, &status, &message, &createdAt, &finishedAt); err == sql.ErrNoRows {
		report, fileErr := readJSONFile(h.doctorReportPath)
		if fileErr != nil {
			Fail(w, http.StatusNotFound, 404, "no doctor job yet")
			return
		}
		OK(w, map[string]any{
			"job_id":      nil,
			"status":      "file_only",
			"report":      report,
			"report_path": h.doctorReportPath,
		})
		return
	} else if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}

	var report map[string]any
	reportPath := h.doctorReportPath
	if message.Valid {
		if p := parseReportFileFromMessage(message.String); p != "" {
			reportPath = p
		}
	}
	if fileReport, err := readJSONFile(reportPath); err == nil {
		report = fileReport
	} else if message.Valid {
		var partial map[string]any
		if err := json.Unmarshal([]byte(message.String), &partial); err == nil {
			report = partial
		} else {
			report = map[string]any{"raw_message": message.String}
		}
	}

	out := map[string]any{
		"job_id":      jobID,
		"status":      status,
		"report":      report,
		"report_path": reportPath,
		"created_at":  createdAt,
	}
	if finishedAt.Valid {
		out["finished_at"] = finishedAt.Time
	}
	OK(w, out)
}

// SyncProgress returns live job progress + latest hist-gap coverage for the sync UI.
func (h *DoctorHandler) SyncProgress(w http.ResponseWriter, r *http.Request) {
	out := map[string]any{
		"active_jobs": []any{},
		"coverage":    map[string]any{},
	}

	rows, err := h.db.QueryContext(r.Context(), `
		SELECT job_id, job_type, status, progress, message, created_by, created_at, updated_at
		FROM sync_job
		WHERE status IN ('pending','running')
		ORDER BY FIELD(status,'running','pending'), updated_at DESC
		LIMIT 20
	`)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	defer rows.Close()
	active := make([]map[string]any, 0, 8)
	for rows.Next() {
		var jobID, jobType, status string
		var progress int
		var message, createdBy sql.NullString
		var createdAt, updatedAt time.Time
		if err := rows.Scan(&jobID, &jobType, &status, &progress, &message, &createdBy, &createdAt, &updatedAt); err != nil {
			Fail(w, http.StatusInternalServerError, 500, err.Error())
			return
		}
		item := map[string]any{
			"job_id":     jobID,
			"job_type":   jobType,
			"status":     status,
			"progress":   progress,
			"created_at": createdAt,
			"updated_at": updatedAt,
		}
		if message.Valid {
			item["message"] = message.String
		}
		if createdBy.Valid {
			item["created_by"] = createdBy.String
		}
		active = append(active, item)
	}
	out["active_jobs"] = active

	coverage := map[string]any{}
	if gaps, err := readJSONFile(h.histGapsPath); err == nil {
		coverage["stock_coverage_pct"] = gaps["stock_coverage_pct"]
		coverage["stock_list_align_pct"] = gaps["stock_list_align_pct"]
		coverage["stock_gap_count"] = gaps["stock_gap_count"]
		coverage["stock_no_bars"] = gaps["stock_no_bars"]
		coverage["etf_gap_count"] = gaps["etf_gap_count"]
		coverage["source"] = "hist_gaps"
		coverage["report_path"] = h.histGapsPath
		if st, err := os.Stat(h.histGapsPath); err == nil {
			coverage["refreshed_at"] = st.ModTime().Format(time.RFC3339)
		}
	} else if doc, err := readJSONFile(h.doctorReportPath); err == nil {
		if hg, ok := doc["hist_gaps"].(map[string]any); ok {
			coverage["stock_coverage_pct"] = hg["stock_coverage_pct"]
			coverage["stock_list_align_pct"] = hg["stock_list_align_pct"]
			coverage["stock_gap_count"] = hg["stock_gap_count"]
			coverage["stock_no_bars"] = hg["stock_no_bars"]
			coverage["etf_gap_count"] = hg["etf_gap_count"]
			coverage["source"] = "doctor"
		}
	}

	var mainN sql.NullInt64
	_ = h.db.QueryRowContext(r.Context(), `
		SELECT COUNT(*) FROM instruments
		WHERE status='L' AND list_date IS NOT NULL AND symbol REGEXP '^(00|30|60)'
	`).Scan(&mainN)
	if mainN.Valid {
		coverage["main_board_instruments"] = mainN.Int64
	}

	// Approximate row count is cheap and updates as writers progress.
	var approxRows sql.NullInt64
	_ = h.db.QueryRowContext(r.Context(), `
		SELECT TABLE_ROWS FROM information_schema.TABLES
		WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'daily_bars'
	`).Scan(&approxRows)
	if approxRows.Valid {
		coverage["daily_bars_rows_approx"] = approxRows.Int64
	}

	// Best-effort live align snapshot (2.5s budget). Falls back to file metrics above.
	liveCtx, liveCancel := context.WithTimeout(r.Context(), 2500*time.Millisecond)
	defer liveCancel()
	var listed, aligned, notAligned, noBars sql.NullInt64
	liveErr := h.db.QueryRowContext(liveCtx, `
		SELECT
		  COUNT(*) AS listed,
		  SUM(CASE WHEN b.fd IS NULL THEN 1 ELSE 0 END) AS no_bars,
		  SUM(CASE WHEN b.fd IS NOT NULL AND DATEDIFF(b.fd, i.list_date) <= 5 THEN 1 ELSE 0 END) AS aligned,
		  SUM(CASE WHEN b.fd IS NOT NULL AND DATEDIFF(b.fd, i.list_date) > 5 THEN 1 ELSE 0 END) AS not_aligned
		FROM instruments i
		LEFT JOIN (
		  SELECT symbol, MIN(trade_date) AS fd FROM daily_bars GROUP BY symbol
		) b ON b.symbol = i.symbol
		WHERE i.status='L' AND i.list_date IS NOT NULL AND i.symbol REGEXP '^(00|30|60)'
	`).Scan(&listed, &noBars, &aligned, &notAligned)
	if liveErr == nil && listed.Valid && listed.Int64 > 0 {
		coverage["live"] = true
		coverage["main_board_instruments"] = listed.Int64
		if noBars.Valid {
			coverage["stock_no_bars"] = noBars.Int64
		}
		if notAligned.Valid {
			coverage["stock_gap_count"] = notAligned.Int64
		}
		if aligned.Valid {
			denom := listed.Int64
			if noBars.Valid {
				denom = listed.Int64 - noBars.Int64
			}
			if denom < 1 {
				denom = 1
			}
			coverage["stock_list_align_pct"] = float64(aligned.Int64) * 100.0 / float64(denom)
			coverage["aligned_count"] = aligned.Int64
		}
		coverage["refreshed_at"] = time.Now().Format(time.RFC3339)
		coverage["source"] = "live"
	} else if liveErr != nil {
		coverage["live_error"] = liveErr.Error()
	}

	out["coverage"] = coverage
	out["bars_fetch_workers"] = getenvDefault("BARS_FETCH_WORKERS", "8")
	out["sync_replicas"] = getenvDefault("SYNC_REPLICAS", "3")
	OK(w, out)
}

// HistGaps returns the latest hist gap scan (dedicated job file or nested in doctor report).
func (h *DoctorHandler) HistGaps(w http.ResponseWriter, r *http.Request) {
	if gaps, err := readJSONFile(h.histGapsPath); err == nil {
		OK(w, map[string]any{"report": gaps, "report_path": h.histGapsPath})
		return
	}
	if doc, err := readJSONFile(h.doctorReportPath); err == nil {
		if hg, ok := doc["hist_gaps"]; ok {
			OK(w, map[string]any{"report": hg, "report_path": h.doctorReportPath, "source": "doctor"})
			return
		}
	}
	row := h.db.QueryRowContext(r.Context(), `
		SELECT message FROM sync_job
		WHERE job_type IN ('hist_gap', 'doctor') AND status='success'
		ORDER BY id DESC LIMIT 1
	`)
	var message sql.NullString
	if err := row.Scan(&message); err == sql.ErrNoRows || !message.Valid {
		Fail(w, http.StatusNotFound, 404, "no hist gap report yet")
		return
	} else if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	if p := parseReportFileFromMessage(message.String); p != "" {
		if gaps, err := readJSONFile(p); err == nil {
			OK(w, map[string]any{"report": gaps, "report_path": p})
			return
		}
	}
	var report any
	if err := json.Unmarshal([]byte(message.String), &report); err != nil {
		report = message.String
	}
	OK(w, map[string]any{"report": report})
}