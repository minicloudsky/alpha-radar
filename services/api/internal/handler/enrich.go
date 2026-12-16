package handler

import (
	"context"
	"log"
	"os"
	"os/exec"
	"time"
)

func enrichProfile(kind, symbol string) {
	if symbol == "" || (kind != "stock" && kind != "fund") {
		return
	}
	root := os.Getenv("AR_ROOT")
	if root == "" {
		root = "/Users/minicloudsky/codes/alpha-radar"
	}
	python := os.Getenv("AR_PYTHON")
	if python == "" {
		python = "/opt/anaconda3/bin/python3.12"
	}
	ctx, cancel := context.WithTimeout(context.Background(), 25*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, python, "-m", "app.enrich", kind, symbol)
	cmd.Dir = root + "/services/sync-worker"
	cmd.Env = append(os.Environ(), "PYTHONPATH=.")
	out, err := cmd.CombinedOutput()
	if err != nil {
		log.Printf("enrich %s %s: %v %s", kind, symbol, err, string(out))
	}
}
