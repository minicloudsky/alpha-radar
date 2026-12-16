package handler

import (
	"net/http"
	"strconv"

	"github.com/go-chi/chi/v5"
	"github.com/minicloudsky/alpha-radar/services/api/internal/repo"
)

type FactorHandler struct {
	factors   *repo.FactorRepo
	backtests *repo.BacktestRepo
}

func NewFactorHandler(f *repo.FactorRepo, b *repo.BacktestRepo) *FactorHandler {
	return &FactorHandler{factors: f, backtests: b}
}

func (h *FactorHandler) ICSummary(w http.ResponseWriter, r *http.Request) {
	horizon, _ := strconv.Atoi(r.URL.Query().Get("horizon"))
	lookback, _ := strconv.Atoi(r.URL.Query().Get("lookback"))
	out, err := h.factors.ICSummary(r.Context(), horizon, lookback)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	OK(w, out)
}

func (h *FactorHandler) LatestBacktest(w http.ResponseWriter, r *http.Request) {
	out, err := h.backtests.Latest(r.Context())
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	if out == nil {
		Fail(w, http.StatusNotFound, 404, "no backtest yet")
		return
	}
	OK(w, out)
}

func (h *FactorHandler) GetBacktest(w http.ResponseWriter, r *http.Request) {
	runID := chi.URLParam(r, "run_id")
	out, err := h.backtests.Get(r.Context(), runID)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	if out == nil {
		Fail(w, http.StatusNotFound, 404, "backtest not found")
		return
	}
	OK(w, out)
}
