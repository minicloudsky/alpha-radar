package handler

import (
	"net/http"
	"os"
	"strconv"
	"strings"

	"github.com/go-chi/chi/v5"
	"github.com/minicloudsky/alpha-radar/services/api/internal/repo"
)

type RecommendHandler struct {
	repo *repo.RecommendRepo
}

func NewRecommendHandler(r *repo.RecommendRepo) *RecommendHandler {
	return &RecommendHandler{repo: r}
}

func (h *RecommendHandler) List(w http.ResponseWriter, r *http.Request) {
	limit, _ := strconv.Atoi(r.URL.Query().Get("page_size"))
	if limit == 0 {
		limit, _ = strconv.Atoi(r.URL.Query().Get("limit"))
	}
	items, err := h.repo.ListRecommendations(
		r.Context(),
		r.URL.Query().Get("as_of_date"),
		r.URL.Query().Get("asset_class"),
		r.URL.Query().Get("model_version"),
		limit,
	)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	OK(w, map[string]interface{}{"items": items})
}

func (h *RecommendHandler) Latest(w http.ResponseWriter, r *http.Request) {
	limit, _ := strconv.Atoi(r.URL.Query().Get("page_size"))
	if limit == 0 {
		limit, _ = strconv.Atoi(r.URL.Query().Get("limit"))
	}
	items, err := h.repo.LatestRecommendations(
		r.Context(),
		r.URL.Query().Get("asset_class"),
		r.URL.Query().Get("model_version"),
		limit,
	)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	OK(w, map[string]interface{}{"items": items})
}

func (h *RecommendHandler) ListFunds(w http.ResponseWriter, r *http.Request) {
	limit, _ := strconv.Atoi(r.URL.Query().Get("page_size"))
	page, _ := strconv.Atoi(r.URL.Query().Get("page"))
	if page <= 0 {
		page = 1
	}
	offset := (page - 1) * limit
	items, err := h.repo.ListFunds(
		r.Context(),
		r.URL.Query().Get("market"),
		r.URL.Query().Get("fund_type"),
		strings.TrimSpace(r.URL.Query().Get("q")),
		limit,
		offset,
	)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	OK(w, map[string]interface{}{"items": items, "page": page, "page_size": limit})
}

func (h *RecommendHandler) FundProfile(w http.ResponseWriter, r *http.Request) {
	symbol := chi.URLParam(r, "symbol")
	it, err := h.repo.GetFund(r.Context(), symbol)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	if it == nil {
		Fail(w, http.StatusNotFound, 404, "fund not found")
		return
	}
	if it.FoundDate == nil || it.Management == nil {
		enrichProfile("fund", it.Symbol)
		if again, err2 := h.repo.GetFund(r.Context(), symbol); err2 == nil && again != nil {
			it = again
		}
	}
	OK(w, it)
}

func (h *RecommendHandler) FundNav(w http.ResponseWriter, r *http.Request) {
	symbol := chi.URLParam(r, "symbol")
	limit, _ := strconv.Atoi(r.URL.Query().Get("limit"))
	items, err := h.repo.ListFundNav(r.Context(), symbol, limit)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	OK(w, map[string]interface{}{"items": items})
}

func (h *RecommendHandler) FundBars(w http.ResponseWriter, r *http.Request) {
	symbol := chi.URLParam(r, "symbol")
	limit, _ := strconv.Atoi(r.URL.Query().Get("limit"))
	items, err := h.repo.ListETFBars(r.Context(), symbol, limit)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	OK(w, map[string]interface{}{"items": items})
}

func (h *RecommendHandler) Dashboard(w http.ResponseWriter, r *http.Request) {
	data, err := h.repo.Dashboard(r.Context())
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	// Push channel readiness (no secrets); used for P3 验收展示
	data["notify"] = map[string]interface{}{
		"feishu_configured": strings.TrimSpace(os.Getenv("FEISHU_WEBHOOK_URL")) != "",
		"smtp_configured":   strings.TrimSpace(os.Getenv("SMTP_HOST")) != "" && strings.TrimSpace(os.Getenv("SMTP_TO")) != "",
	}
	OK(w, data)
}
