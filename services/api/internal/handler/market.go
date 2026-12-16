package handler

import (
	"net/http"
	"strconv"
	"strings"

	"github.com/go-chi/chi/v5"
	"github.com/minicloudsky/alpha-radar/services/api/internal/repo"
)

type MarketHandler struct {
	repo *repo.MarketRepo
}

func NewMarketHandler(r *repo.MarketRepo) *MarketHandler {
	return &MarketHandler{repo: r}
}

func (h *MarketHandler) ListIndustries(w http.ResponseWriter, r *http.Request) {
	items, err := h.repo.ListIndustries(r.Context())
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	OK(w, map[string]interface{}{"items": items})
}

func (h *MarketHandler) ListIndustryMap(w http.ResponseWriter, r *http.Request) {
	items, err := h.repo.ListIndustryMap(r.Context())
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	OK(w, map[string]interface{}{"items": items})
}

func (h *MarketHandler) ListInstruments(w http.ResponseWriter, r *http.Request) {
	limit, _ := strconv.Atoi(r.URL.Query().Get("page_size"))
	if limit <= 0 {
		limit, _ = strconv.Atoi(r.URL.Query().Get("limit"))
	}
	page, _ := strconv.Atoi(r.URL.Query().Get("page"))
	if page <= 0 {
		page = 1
	}
	offset := (page - 1) * limit
	// sector filter is Shenwan L1 only; accept industry or industry_l1
	ind := strings.TrimSpace(r.URL.Query().Get("industry_l1"))
	if ind == "" {
		ind = strings.TrimSpace(r.URL.Query().Get("industry"))
	}
	exchange := r.URL.Query().Get("exchange")
	q := strings.TrimSpace(r.URL.Query().Get("q"))
	items, err := h.repo.ListInstruments(r.Context(), exchange, q, ind, limit, offset)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	total, err := h.repo.CountInstruments(r.Context(), exchange, q, ind)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	OK(w, map[string]interface{}{"items": items, "page": page, "page_size": limit, "total": total})
}

func (h *MarketHandler) GetInstrument(w http.ResponseWriter, r *http.Request) {
	symbol := chi.URLParam(r, "symbol")
	it, err := h.repo.GetInstrument(r.Context(), symbol)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	if it == nil {
		Fail(w, http.StatusNotFound, 404, "instrument not found")
		return
	}
	OK(w, it)
}

func (h *MarketHandler) ListBars(w http.ResponseWriter, r *http.Request) {
	symbol := chi.URLParam(r, "symbol")
	limit, _ := strconv.Atoi(r.URL.Query().Get("limit"))
	items, err := h.repo.ListBars(r.Context(), symbol, limit)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	OK(w, map[string]interface{}{"items": items})
}

func (h *MarketHandler) Profile(w http.ResponseWriter, r *http.Request) {
	symbol := chi.URLParam(r, "symbol")
	it, err := h.repo.GetInstrument(r.Context(), symbol)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	if it == nil {
		Fail(w, http.StatusNotFound, 404, "instrument not found")
		return
	}
	needProfile := it.MainBusiness == nil || *it.MainBusiness == ""
	fin, err := h.repo.LatestFinancial(r.Context(), symbol)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	needDebt := fin != nil && fin.DebtToAsset == nil
	if needProfile || needDebt {
		enrichProfile("stock", symbol)
		if again, err2 := h.repo.GetInstrument(r.Context(), symbol); err2 == nil && again != nil {
			it = again
		}
		if refreshed, err2 := h.repo.LatestFinancial(r.Context(), symbol); err2 == nil && refreshed != nil {
			fin = refreshed
		}
	}
	val, err := h.repo.LatestValuation(r.Context(), symbol)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	bars, err := h.repo.ListBars(r.Context(), symbol, 1500)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	fins, err := h.repo.ListFinancials(r.Context(), symbol, 8)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	OK(w, map[string]interface{}{
		"instrument": it,
		"financial":  fin,
		"financials": fins,
		"valuation":  val,
		"bars":       bars,
	})
}

func (h *MarketHandler) LatestSpot(w http.ResponseWriter, r *http.Request) {
	limit, _ := strconv.Atoi(r.URL.Query().Get("limit"))
	if limit <= 0 {
		limit, _ = strconv.Atoi(r.URL.Query().Get("page_size"))
	}
	items, snap, err := h.repo.ListLatestSpot(
		r.Context(),
		strings.TrimSpace(r.URL.Query().Get("asset_class")),
		strings.TrimSpace(r.URL.Query().Get("symbol")),
		limit,
	)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	OK(w, map[string]interface{}{
		"snap_time": snap,
		"count":     len(items),
		"items":     items,
	})
}
