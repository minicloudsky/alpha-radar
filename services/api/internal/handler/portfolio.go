package handler

import (
	"encoding/json"
	"net/http"

	"github.com/minicloudsky/alpha-radar/services/api/internal/repo"
)

type PortfolioHandler struct {
	repo *repo.PortfolioRepo
}

func NewPortfolioHandler(r *repo.PortfolioRepo) *PortfolioHandler {
	return &PortfolioHandler{repo: r}
}

func (h *PortfolioHandler) Get(w http.ResponseWriter, r *http.Request) {
	id, err := h.repo.EnsureDefault(r.Context())
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	_ = h.repo.MarkToMarket(r.Context(), id)
	out, err := h.repo.Snapshot(r.Context(), id)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	if out == nil {
		Fail(w, http.StatusNotFound, 404, "portfolio not found — apply 04_portfolio_sim.sql")
		return
	}
	OK(w, out)
}

type fromRecsReq struct {
	AssetClass string  `json:"asset_class"`
	TopN       int     `json:"top_n"`
	Notional   float64 `json:"notional"`
}

func (h *PortfolioHandler) FromRecs(w http.ResponseWriter, r *http.Request) {
	var req fromRecsReq
	_ = json.NewDecoder(r.Body).Decode(&req)
	if req.AssetClass == "" {
		req.AssetClass = "stock"
	}
	if req.TopN <= 0 {
		req.TopN = 20
	}
	if req.Notional <= 0 {
		req.Notional = 1_000_000
	}
	id, err := h.repo.EnsureDefault(r.Context())
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	cands, err := h.repo.LatestRecPrices(r.Context(), req.AssetClass, req.TopN)
	if err != nil {
		Fail(w, http.StatusBadRequest, 400, err.Error())
		return
	}
	per := req.Notional / float64(len(cands))
	positions := make([]repo.PosInput, 0, len(cands))
	spent := 0.0
	for _, c := range cands {
		qty := per / c.EntryPrice
		c.Qty = qty
		spent += qty * c.EntryPrice
		positions = append(positions, c)
	}
	cashLeft := req.Notional - spent
	if cashLeft < 0 {
		cashLeft = 0
	}
	if err := h.repo.ReplaceFromRecs(r.Context(), id, positions, cashLeft); err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	_ = h.repo.MarkToMarket(r.Context(), id)
	out, err := h.repo.Snapshot(r.Context(), id)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	OK(w, out)
}
