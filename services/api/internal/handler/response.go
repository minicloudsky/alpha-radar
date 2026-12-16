package handler

import (
	"encoding/json"
	"net/http"
)

type envelope struct {
	Code    int         `json:"code"`
	Message string      `json:"message"`
	Data    interface{} `json:"data,omitempty"`
}

func writeJSON(w http.ResponseWriter, status, code int, message string, data interface{}) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(envelope{
		Code:    code,
		Message: message,
		Data:    data,
	})
}

func OK(w http.ResponseWriter, data interface{}) {
	writeJSON(w, http.StatusOK, 0, "ok", data)
}

func Fail(w http.ResponseWriter, status, code int, message string) {
	writeJSON(w, status, code, message, nil)
}
