package repo

import (
	"context"
	"database/sql"
	"encoding/json"
	"fmt"
	"strings"

	"github.com/minicloudsky/alpha-radar/services/api/internal/model"
)

type JobRepo struct {
	db *sql.DB
}

func NewJobRepo(db *sql.DB) *JobRepo {
	return &JobRepo{db: db}
}

func (r *JobRepo) Create(ctx context.Context, jobID, jobType string, payload json.RawMessage, createdBy string) error {
	if len(payload) == 0 {
		payload = json.RawMessage(`{}`)
	}
	_, err := r.db.ExecContext(ctx, `
		INSERT INTO sync_job (job_id, job_type, payload_json, status, progress, created_by)
		VALUES (?, ?, CAST(? AS JSON), 'pending', 0, ?)
	`, jobID, jobType, string(payload), createdBy)
	if err != nil {
		return fmt.Errorf("insert sync_job: %w", err)
	}
	return nil
}

func (r *JobRepo) GetByJobID(ctx context.Context, jobID string) (*model.SyncJob, error) {
	row := r.db.QueryRowContext(ctx, `
		SELECT id, job_id, job_type, payload_json, status, progress, message, error_detail,
		       created_by, started_at, finished_at, created_at, updated_at
		FROM sync_job WHERE job_id = ?
	`, jobID)

	var j model.SyncJob
	var payload []byte
	err := row.Scan(
		&j.ID, &j.JobID, &j.JobType, &payload, &j.Status, &j.Progress, &j.Message, &j.ErrorDetail,
		&j.CreatedBy, &j.StartedAt, &j.FinishedAt, &j.CreatedAt, &j.UpdatedAt,
	)
	if err == sql.ErrNoRows {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	j.PayloadJSON = payload
	return &j, nil
}

func (r *JobRepo) Cancel(ctx context.Context, jobID, reason string) (*model.SyncJob, error) {
	msg := strings.TrimSpace(reason)
	if msg == "" {
		msg = "cancelled by api"
	}
	res, err := r.db.ExecContext(ctx, `
		UPDATE sync_job
		SET status='cancelled',
		    message=CONCAT(IFNULL(message,''), CASE WHEN IFNULL(message,'')='' THEN '' ELSE ' | ' END, ?),
		    finished_at=CURRENT_TIMESTAMP(6),
		    updated_at=CURRENT_TIMESTAMP(6)
		WHERE job_id=? AND status IN ('pending','running')
	`, msg, jobID)
	if err != nil {
		return nil, fmt.Errorf("cancel sync_job: %w", err)
	}
	n, _ := res.RowsAffected()
	if n == 0 {
		job, err := r.GetByJobID(ctx, jobID)
		if err != nil {
			return nil, err
		}
		if job == nil {
			return nil, nil
		}
		return job, fmt.Errorf("job not cancellable (status=%s)", job.Status)
	}
	return r.GetByJobID(ctx, jobID)
}

func (r *JobRepo) List(ctx context.Context, limit, offset int) ([]model.SyncJob, error) {
	if limit <= 0 || limit > 200 {
		limit = 50
	}
	if offset < 0 {
		offset = 0
	}
	rows, err := r.db.QueryContext(ctx, `
		SELECT id, job_id, job_type, payload_json, status, progress, message, error_detail,
		       created_by, started_at, finished_at, created_at, updated_at
		FROM sync_job
		ORDER BY id DESC
		LIMIT ? OFFSET ?
	`, limit, offset)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	out := make([]model.SyncJob, 0)
	for rows.Next() {
		var j model.SyncJob
		var payload []byte
		if err := rows.Scan(
			&j.ID, &j.JobID, &j.JobType, &payload, &j.Status, &j.Progress, &j.Message, &j.ErrorDetail,
			&j.CreatedBy, &j.StartedAt, &j.FinishedAt, &j.CreatedAt, &j.UpdatedAt,
		); err != nil {
			return nil, err
		}
		j.PayloadJSON = payload
		out = append(out, j)
	}
	return out, rows.Err()
}
