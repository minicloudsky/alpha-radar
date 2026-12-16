package queue

import (
	"context"
	"encoding/json"
	"fmt"
	"time"

	"github.com/redis/go-redis/v9"
)

type Producer struct {
	rdb           *redis.Client
	syncStream    string
	analyzeStream string
}

func NewProducer(addr, password, syncStream, analyzeStream string) *Producer {
	rdb := redis.NewClient(&redis.Options{
		Addr:     addr,
		Password: password,
	})
	return &Producer{
		rdb:           rdb,
		syncStream:    syncStream,
		analyzeStream: analyzeStream,
	}
}

func (p *Producer) Ping(ctx context.Context) error {
	return p.rdb.Ping(ctx).Err()
}

func (p *Producer) Close() error {
	return p.rdb.Close()
}

type JobMessage struct {
	JobID     string          `json:"job_id"`
	JobType   string          `json:"job_type"`
	CreatedAt string          `json:"created_at"`
	Payload   json.RawMessage `json:"payload"`
	Attempt   int             `json:"attempt"`
}

func (p *Producer) Enqueue(ctx context.Context, msg JobMessage) (string, error) {
	stream := p.syncStream
	switch msg.JobType {
	case "analyze_daily", "factor_compute", "factor_ic", "paper_backtest", "backtest",
		"research_export", "qlib_export", "ml_train", "ml_score",
		"factor_sandbox", "research_sandbox", "factor_promote", "sandbox_promote":
		stream = p.analyzeStream
	}

	if msg.CreatedAt == "" {
		msg.CreatedAt = time.Now().Format(time.RFC3339Nano)
	}
	if msg.Attempt == 0 {
		msg.Attempt = 1
	}

	body, err := json.Marshal(msg)
	if err != nil {
		return "", fmt.Errorf("marshal job message: %w", err)
	}

	id, err := p.rdb.XAdd(ctx, &redis.XAddArgs{
		Stream: stream,
		Values: map[string]interface{}{
			"body": string(body),
		},
	}).Result()
	if err != nil {
		return "", fmt.Errorf("xadd %s: %w", stream, err)
	}
	return id, nil
}
