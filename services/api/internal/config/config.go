package config

import (
	"os"
	"strings"
)

type Config struct {
	APIAddr       string
	MySQLDSN      string
	RedisAddr     string
	RedisPassword string
	SyncStream    string
	AnalyzeStream string
	DataDir       string
}

func Load() Config {
	return Config{
		APIAddr:       getenv("API_ADDR", ":8080"),
		MySQLDSN:      getenv("MYSQL_DSN", "alpha:alpha_pass@tcp(127.0.0.1:3306)/alpha_radar?parseTime=true&loc=Asia%2FShanghai&charset=utf8mb4"),
		RedisAddr:     getenv("REDIS_ADDR", "127.0.0.1:6379"),
		RedisPassword: os.Getenv("REDIS_PASSWORD"),
		SyncStream:    getenv("REDIS_SYNC_STREAM", "ar:jobs:sync"),
		AnalyzeStream: getenv("REDIS_ANALYZE_STREAM", "ar:jobs:analyze"),
		DataDir:       getenv("ALPHA_DATA_DIR", "data"),
	}
}

func getenv(key, fallback string) string {
	if v := strings.TrimSpace(os.Getenv(key)); v != "" {
		return v
	}
	return fallback
}
