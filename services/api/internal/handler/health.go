package handler

import (
	"context"
	"database/sql"
	"net/http"
	"time"

	"github.com/minicloudsky/alpha-radar/services/api/internal/queue"
)

type HealthHandler struct {
	db *sql.DB
	q  *queue.Producer
}

func NewHealthHandler(db *sql.DB, q *queue.Producer) *HealthHandler {
	return &HealthHandler{db: db, q: q}
}

func (h *HealthHandler) Health(w http.ResponseWriter, r *http.Request) {
	OK(w, map[string]string{"status": "up"})
}

func (h *HealthHandler) Ready(w http.ResponseWriter, r *http.Request) {
	ctx, cancel := context.WithTimeout(r.Context(), 3*time.Second)
	defer cancel()

	checks := map[string]string{}
	ok := true

	if err := h.db.PingContext(ctx); err != nil {
		checks["mysql"] = err.Error()
		ok = false
	} else {
		checks["mysql"] = "ok"
	}

	if err := h.q.Ping(ctx); err != nil {
		checks["redis"] = err.Error()
		ok = false
	} else {
		checks["redis"] = "ok"
	}

	if !ok {
		writeJSON(w, http.StatusServiceUnavailable, 503, "not ready", checks)
		return
	}
	OK(w, checks)
}
