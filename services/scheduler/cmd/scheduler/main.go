package main

import (
	"bytes"
	"database/sql"
	"encoding/json"
	"io"
	"log"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"strings"
	"syscall"
	"time"

	_ "github.com/go-sql-driver/mysql"
)

func getenv(k, def string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return def
}

func postJob(apiBase, jobType string, payload map[string]any) (string, error) {
	body, _ := json.Marshal(map[string]any{
		"job_type":   jobType,
		"payload":    payload,
		"created_by": "scheduler",
	})
	req, err := http.NewRequest(http.MethodPost, apiBase+"/api/v1/sync/jobs", bytes.NewReader(body))
	if err != nil {
		return "", err
	}
	req.Header.Set("Content-Type", "application/json")
	client := &http.Client{Timeout: 20 * time.Second}
	resp, err := client.Do(req)
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()
	raw, _ := io.ReadAll(resp.Body)
	log.Printf("scheduler posted %s status=%d", jobType, resp.StatusCode)
	if resp.StatusCode >= 300 {
		return "", nil
	}
	var out struct {
		Data struct {
			JobID string `json:"job_id"`
		} `json:"data"`
	}
	_ = json.Unmarshal(raw, &out)
	return out.Data.JobID, nil
}

func getJobStatus(apiBase, jobID string) string {
	client := &http.Client{Timeout: 10 * time.Second}
	resp, err := client.Get(apiBase + "/api/v1/sync/jobs/" + jobID)
	if err != nil {
		return ""
	}
	defer resp.Body.Close()
	raw, _ := io.ReadAll(resp.Body)
	var out struct {
		Data struct {
			Status string `json:"status"`
		} `json:"data"`
	}
	_ = json.Unmarshal(raw, &out)
	return out.Data.Status
}

func isTradeDay(db *sql.DB, day time.Time) (bool, error) {
	var n int
	if err := db.QueryRow(`SELECT COUNT(*) FROM trading_calendar`).Scan(&n); err != nil {
		return false, err
	}
	if n == 0 {
		wd := day.Weekday()
		return wd != time.Saturday && wd != time.Sunday, nil
	}
	var open int
	err := db.QueryRow(
		`SELECT is_open FROM trading_calendar WHERE cal_date = ? AND exchange = 'SSE'`,
		day.Format("2006-01-02"),
	).Scan(&open)
	if err == sql.ErrNoRows {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	return open == 1, nil
}

func parseHHMM(s string) (int, int) {
	parts := strings.Split(s, ":")
	if len(parts) != 2 {
		return 16, 30
	}
	h, _ := strconv.Atoi(parts[0])
	m, _ := strconv.Atoi(parts[1])
	return h, m
}

func hhmmToMinutes(s string) int {
	h, m := parseHHMM(s)
	return h*60 + m
}

func inSpotSession(now time.Time, amStart, amEnd, pmStart, pmEnd string) bool {
	mins := now.Hour()*60 + now.Minute()
	return (mins >= hhmmToMinutes(amStart) && mins <= hhmmToMinutes(amEnd)) ||
		(mins >= hhmmToMinutes(pmStart) && mins <= hhmmToMinutes(pmEnd))
}

func main() {
	apiBase := getenv("API_BASE_URL", "http://127.0.0.1:8080")
	dsn := getenv("MYSQL_DSN", "alpha:alpha_pass@tcp(127.0.0.1:3306)/alpha_radar?parseTime=true&loc=Asia%2FShanghai&charset=utf8mb4")
	eodHH, eodMM := parseHHMM(getenv("SCHEDULER_EOD_TIME", "16:30"))
	navHH, navMM := parseHHMM(getenv("SCHEDULER_FUND_NAV_TIME", "21:00"))
	finHH, finMM := parseHHMM(getenv("SCHEDULER_FINANCIALS_TIME", "22:00"))
	docHH, docMM := parseHHMM(getenv("SCHEDULER_DOCTOR_TIME", "22:30"))
	// 0 = full universe (TECH_DESIGN: no artificial cap for EOD)
	limit, _ := strconv.Atoi(getenv("SCHEDULER_SYMBOL_LIMIT", "0"))
	fundLimit, _ := strconv.Atoi(getenv("SCHEDULER_FUND_LIMIT", "0"))
	chainAnalyze := getenv("SCHEDULER_CHAIN_ANALYZE", "1") != "0"

	db, err := sql.Open("mysql", dsn)
	if err != nil {
		log.Fatalf("mysql open: %v", err)
	}
	defer db.Close()
	db.SetMaxOpenConns(2)
	if err := db.Ping(); err != nil {
		log.Fatalf("mysql ping: %v", err)
	}

	loc, err := time.LoadLocation("Asia/Shanghai")
	if err != nil {
		loc = time.Local
	}

	spotEnabled := getenv("SCHEDULER_SPOT_ENABLED", "1") != "0"
	spotIntervalMin, _ := strconv.Atoi(getenv("SCHEDULER_SPOT_INTERVAL_MIN", "15"))
	if spotIntervalMin < 5 {
		spotIntervalMin = 5
	}
	// A-share session windows (local): morning 09:30-11:30, afternoon 13:00-15:00
	spotStartAM := getenv("SCHEDULER_SPOT_AM_START", "09:30")
	spotEndAM := getenv("SCHEDULER_SPOT_AM_END", "11:35")
	spotStartPM := getenv("SCHEDULER_SPOT_PM_START", "13:00")
	spotEndPM := getenv("SCHEDULER_SPOT_PM_END", "15:05")

	log.Printf(
		"scheduler started api=%s eod=%02d:%02d fund_nav=%02d:%02d financials(Sun)=%02d:%02d doctor=%02d:%02d spot=%v/%dm limit=%d fund_limit=%d chain_analyze=%v",
		apiBase, eodHH, eodMM, navHH, navMM, finHH, finMM, docHH, docMM, spotEnabled, spotIntervalMin, limit, fundLimit, chainAnalyze,
	)

	var lastEOD string
	var lastFundNav string
	var lastDoctor string
	var lastFinancials string
	var lastSpotSlot string
	var pendingEODJob string
	var pendingEODDay string

	ticker := time.NewTicker(30 * time.Second)
	defer ticker.Stop()

	stop := make(chan os.Signal, 1)
	signal.Notify(stop, syscall.SIGINT, syscall.SIGTERM)

	if os.Getenv("SCHEDULER_RUN_ONCE") == "1" {
		_, _ = postJob(apiBase, "manual_sync", map[string]any{
			"datasets": []string{"trading_calendar"},
		})
		_, _ = postJob(apiBase, "doctor", map[string]any{})
	}

	for {
		select {
		case <-ticker.C:
			now := time.Now().In(loc)
			dayKey := now.Format("2006-01-02")

			open, err := isTradeDay(db, now)
			if err != nil {
				log.Printf("isTradeDay: %v", err)
				continue
			}

			// Poll EOD job → chain analyze when success (primary path).
			if pendingEODJob != "" {
				st := getJobStatus(apiBase, pendingEODJob)
				if st == "success" {
					if chainAnalyze {
						payload := map[string]any{
							"limit":         limit,
							"asset_classes": []string{"stock", "etf", "fund"},
						}
						if _, err := postJob(apiBase, "analyze_daily", payload); err != nil {
							log.Printf("chain analyze: %v", err)
						}
					}
					pendingEODJob = ""
					pendingEODDay = ""
				} else if st == "failed" || st == "cancelled" {
					log.Printf("eod job terminal status=%s id=%s — skip chain analyze", st, pendingEODJob)
					pendingEODJob = ""
					pendingEODDay = ""
				}
			}

			if open && now.Hour() == eodHH && now.Minute() == eodMM && lastEOD != dayKey {
				payload := map[string]any{
					"datasets":      []string{"trading_calendar", "instruments", "etf_basic", "etf_bars", "daily_bars", "daily_basic"},
					"limit":         limit,
					"chain_analyze": false, // scheduler owns the chain via poll
				}
				jobID, err := postJob(apiBase, "daily_eod", payload)
				if err != nil {
					log.Printf("post daily_eod: %v", err)
				} else {
					lastEOD = dayKey
					if chainAnalyze && jobID != "" {
						pendingEODJob = jobID
						pendingEODDay = dayKey
					}
				}
			}

			if open && now.Hour() == navHH && now.Minute() == navMM && lastFundNav != dayKey {
				_, err := postJob(apiBase, "fund_nav", map[string]any{"limit": fundLimit})
				if err != nil {
					log.Printf("post fund_nav: %v", err)
				} else {
					lastFundNav = dayKey
				}
			}

			// Weekly financials (Sunday)
			if now.Weekday() == time.Sunday && now.Hour() == finHH && now.Minute() == finMM && lastFinancials != dayKey {
				_, err := postJob(apiBase, "financials", map[string]any{})
				if err != nil {
					log.Printf("post financials: %v", err)
				} else {
					lastFinancials = dayKey
				}
			}

			if now.Hour() == docHH && now.Minute() == docMM && lastDoctor != dayKey {
				_, err := postJob(apiBase, "doctor", map[string]any{})
				if err != nil {
					log.Printf("post doctor: %v", err)
				} else {
					lastDoctor = dayKey
				}
			}

			// Intraday spot during trading sessions (optional).
			if open && spotEnabled && inSpotSession(now, spotStartAM, spotEndAM, spotStartPM, spotEndPM) {
				slot := now.Truncate(time.Duration(spotIntervalMin) * time.Minute).Format("2006-01-02 15:04")
				if lastSpotSlot != slot {
					if _, err := postJob(apiBase, "intraday_spot", map[string]any{}); err != nil {
						log.Printf("post intraday_spot: %v", err)
					} else {
						lastSpotSlot = slot
					}
				}
			}

			_ = pendingEODDay // retained for debugging / future timeout

		case <-stop:
			log.Println("scheduler stopped")
			return
		}
	}
}
