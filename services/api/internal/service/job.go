package service

import (
	"context"
	"encoding/json"
	"fmt"
	"strings"
	"time"

	"github.com/google/uuid"
	"github.com/minicloudsky/alpha-radar/services/api/internal/model"
	"github.com/minicloudsky/alpha-radar/services/api/internal/queue"
	"github.com/minicloudsky/alpha-radar/services/api/internal/repo"
)

var allowedJobTypes = map[string]struct{}{
	"daily_eod":      {},
	"fund_nav":       {},
	"financials":     {},
	"debt_fill":      {},
	"intraday_spot":  {},
	"manual_sync":    {},
	"analyze_daily":  {},
	"factor_compute": {},
	"factor_ic":      {},
	"paper_backtest":   {},
	"research_export":  {},
	"qlib_export":      {},
	"ml_train":         {},
	"ml_score":         {},
	"factor_sandbox":   {},
	"research_sandbox": {},
	"factor_promote":   {},
	"sandbox_promote":  {},
	"doctor":                {},
	"hist_gap":              {},
	"industry_l1_backfill":  {},
	"noop":             {}, // P0 idle test job
}

type JobService struct {
	jobs *repo.JobRepo
	q    *queue.Producer
}

func NewJobService(jobs *repo.JobRepo, q *queue.Producer) *JobService {
	return &JobService{jobs: jobs, q: q}
}

func (s *JobService) Create(ctx context.Context, req model.CreateJobRequest) (*model.SyncJob, error) {
	jobType := strings.TrimSpace(req.JobType)
	if _, ok := allowedJobTypes[jobType]; !ok {
		return nil, fmt.Errorf("unsupported job_type: %s", jobType)
	}
	createdBy := strings.TrimSpace(req.CreatedBy)
	if createdBy == "" {
		createdBy = "api"
	}
	payload := req.Payload
	if len(payload) == 0 {
		payload = json.RawMessage(`{}`)
	}
	if !json.Valid(payload) {
		return nil, fmt.Errorf("payload must be valid JSON")
	}

	jobID := uuid.NewString()
	if err := s.jobs.Create(ctx, jobID, jobType, payload, createdBy); err != nil {
		return nil, err
	}

	_, err := s.q.Enqueue(ctx, queue.JobMessage{
		JobID:     jobID,
		JobType:   jobType,
		CreatedAt: time.Now().Format(time.RFC3339Nano),
		Payload:   payload,
		Attempt:   1,
	})
	if err != nil {
		return nil, fmt.Errorf("enqueue redis: %w", err)
	}

	return s.jobs.GetByJobID(ctx, jobID)
}

func (s *JobService) Get(ctx context.Context, jobID string) (*model.SyncJob, error) {
	return s.jobs.GetByJobID(ctx, jobID)
}

func (s *JobService) Cancel(ctx context.Context, jobID, reason string) (*model.SyncJob, error) {
	jobID = strings.TrimSpace(jobID)
	if jobID == "" {
		return nil, fmt.Errorf("job_id required")
	}
	job, err := s.jobs.Cancel(ctx, jobID, reason)
	if err != nil {
		return job, err
	}
	if job == nil {
		return nil, fmt.Errorf("job not found")
	}
	return job, nil
}

func (s *JobService) List(ctx context.Context, limit, offset int) ([]model.SyncJob, error) {
	return s.jobs.List(ctx, limit, offset)
}
