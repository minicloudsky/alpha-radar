package handler

import (
	"net/http"
	"os"
	"strings"
)

// TokenAuth optionally guards /api/v1 when API_TOKEN is set.
// Health/ready/metrics stay open. Pass Authorization: Bearer <token> or X-API-Token.
func TokenAuth(next http.Handler) http.Handler {
	token := strings.TrimSpace(os.Getenv("API_TOKEN"))
	if token == "" {
		return next
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		got := strings.TrimSpace(r.Header.Get("X-API-Token"))
		if got == "" {
			auth := r.Header.Get("Authorization")
			if strings.HasPrefix(strings.ToLower(auth), "bearer ") {
				got = strings.TrimSpace(auth[7:])
			}
		}
		if got == "" || got != token {
			Fail(w, http.StatusUnauthorized, 401, "unauthorized: set Authorization Bearer or X-API-Token")
			return
		}
		next.ServeHTTP(w, r)
	})
}
