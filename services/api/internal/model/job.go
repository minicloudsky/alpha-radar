package model

import (
	"encoding/json"
	"time"
)

type SyncJob struct {
	ID          int64           `json:"id"`
	JobID       string          `json:"job_id"`
	JobType     string          `json:"job_type"`
	PayloadJSON json.RawMessage `json:"payload_json"`
	Status      string          `json:"status"`
	Progress    int             `json:"progress"`
	Message     *string         `json:"message,omitempty"`
	ErrorDetail *string         `json:"error_detail,omitempty"`
	CreatedBy   string          `json:"created_by"`
	StartedAt   *time.Time      `json:"started_at,omitempty"`
	FinishedAt  *time.Time      `json:"finished_at,omitempty"`
	CreatedAt   time.Time       `json:"created_at"`
	UpdatedAt   time.Time       `json:"updated_at"`
}

type CreateJobRequest struct {
	JobType   string          `json:"job_type"`
	Payload   json.RawMessage `json:"payload"`
	CreatedBy string          `json:"created_by"`
}
