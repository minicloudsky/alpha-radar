package handler

import (
	"encoding/json"
	"net/http"
	"os"
	"path/filepath"
)

type ResearchHandler struct {
	root string
}

func NewResearchHandler(root string) *ResearchHandler {
	if root == "" {
		root = "/Users/minicloudsky/codes/alpha-radar/data/research"
	}
	return &ResearchHandler{root: root}
}

func (h *ResearchHandler) Latest(w http.ResponseWriter, r *http.Request) {
	out := map[string]interface{}{
		"disclaimer": "research track only; not investment advice",
	}

	metaPath := filepath.Join(h.root, "models", "lgb-v1.meta.json")
	if b, err := os.ReadFile(metaPath); err == nil {
		var meta interface{}
		if json.Unmarshal(b, &meta) == nil {
			out["ml"] = meta
		}
	}

	sandboxPath := filepath.Join(h.root, "sandbox", "latest.json")
	if b, err := os.ReadFile(sandboxPath); err == nil {
		var sb interface{}
		if json.Unmarshal(b, &sb) == nil {
			out["sandbox"] = sb
		}
	}

	qlibMeta := filepath.Join(h.root, "qlib_panel", "meta.json")
	if b, err := os.ReadFile(qlibMeta); err == nil {
		var qm interface{}
		if json.Unmarshal(b, &qm) == nil {
			out["qlib_export"] = qm
		}
	}

	OK(w, out)
}
