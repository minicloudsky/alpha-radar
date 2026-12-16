package handler

import (
	"encoding/json"
	"net/http"
	"strconv"

	"github.com/go-chi/chi/v5"
	"github.com/minicloudsky/alpha-radar/services/api/internal/model"
	"github.com/minicloudsky/alpha-radar/services/api/internal/service"
)

type JobHandler struct {
	svc *service.JobService
}

func NewJobHandler(svc *service.JobService) *JobHandler {
	return &JobHandler{svc: svc}
}

func (h *JobHandler) Create(w http.ResponseWriter, r *http.Request) {
	var req model.CreateJobRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		Fail(w, http.StatusBadRequest, 400, "invalid json body")
		return
	}
	job, err := h.svc.Create(r.Context(), req)
	if err != nil {
		Fail(w, http.StatusBadRequest, 400, err.Error())
		return
	}
	OK(w, job)
}

func (h *JobHandler) Get(w http.ResponseWriter, r *http.Request) {
	jobID := chi.URLParam(r, "job_id")
	job, err := h.svc.Get(r.Context(), jobID)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	if job == nil {
		Fail(w, http.StatusNotFound, 404, "job not found")
		return
	}
	OK(w, job)
}

func (h *JobHandler) Cancel(w http.ResponseWriter, r *http.Request) {
	jobID := chi.URLParam(r, "job_id")
	reason := ""
	var body struct {
		Reason string `json:"reason"`
	}
	if r.Body != nil {
		_ = json.NewDecoder(r.Body).Decode(&body)
		reason = body.Reason
	}
	job, err := h.svc.Cancel(r.Context(), jobID, reason)
	if err != nil {
		if job == nil {
			Fail(w, http.StatusNotFound, 404, err.Error())
			return
		}
		Fail(w, http.StatusConflict, 409, err.Error())
		return
	}
	OK(w, job)
}

func (h *JobHandler) List(w http.ResponseWriter, r *http.Request) {
	limit, _ := strconv.Atoi(r.URL.Query().Get("page_size"))
	page, _ := strconv.Atoi(r.URL.Query().Get("page"))
	if page <= 0 {
		page = 1
	}
	offset := (page - 1) * limit
	jobs, err := h.svc.List(r.Context(), limit, offset)
	if err != nil {
		Fail(w, http.StatusInternalServerError, 500, err.Error())
		return
	}
	OK(w, map[string]interface{}{
		"items":     jobs,
		"page":      page,
		"page_size": limit,
	})
}
