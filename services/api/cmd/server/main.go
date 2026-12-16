package main

import (
	"context"
	"log"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/go-chi/chi/v5"
	"github.com/go-chi/chi/v5/middleware"
	"github.com/minicloudsky/alpha-radar/services/api/internal/config"
	"github.com/minicloudsky/alpha-radar/services/api/internal/handler"
	"github.com/minicloudsky/alpha-radar/services/api/internal/queue"
	"github.com/minicloudsky/alpha-radar/services/api/internal/repo"
	"github.com/minicloudsky/alpha-radar/services/api/internal/service"
)

func cors(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Access-Control-Allow-Origin", "*")
		w.Header().Set("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
		w.Header().Set("Access-Control-Allow-Headers", "Content-Type, Authorization")
		if r.Method == http.MethodOptions {
			w.WriteHeader(http.StatusNoContent)
			return
		}
		next.ServeHTTP(w, r)
	})
}

func main() {
	cfg := config.Load()

	db, err := repo.OpenMySQL(cfg.MySQLDSN)
	if err != nil {
		log.Fatalf("mysql: %v", err)
	}
	defer db.Close()

	producer := queue.NewProducer(cfg.RedisAddr, cfg.RedisPassword, cfg.SyncStream, cfg.AnalyzeStream)
	defer producer.Close()

	jobRepo := repo.NewJobRepo(db)
	marketRepo := repo.NewMarketRepo(db)
	recRepo := repo.NewRecommendRepo(db)
	factorRepo := repo.NewFactorRepo(db)
	backtestRepo := repo.NewBacktestRepo(db)
	jobSvc := service.NewJobService(jobRepo, producer)
	healthH := handler.NewHealthHandler(db, producer)
	jobH := handler.NewJobHandler(jobSvc)
	marketH := handler.NewMarketHandler(marketRepo)
	doctorH := handler.NewDoctorHandler(db, cfg.DataDir)
	recH := handler.NewRecommendHandler(recRepo)
	factorH := handler.NewFactorHandler(factorRepo, backtestRepo)
	researchRoot := os.Getenv("AR_RESEARCH_ROOT")
	if researchRoot == "" {
		researchRoot = "/Users/minicloudsky/codes/alpha-radar/data/research"
	}
	researchH := handler.NewResearchHandler(researchRoot)

	r := chi.NewRouter()
	r.Use(middleware.RequestID)
	r.Use(middleware.RealIP)
	r.Use(middleware.Logger)
	r.Use(middleware.Recoverer)
	r.Use(middleware.Timeout(60 * time.Second))
	r.Use(cors)

	metricsH := handler.NewMetricsHandler(db)
	portRepo := repo.NewPortfolioRepo(db)
	portH := handler.NewPortfolioHandler(portRepo)

	r.Get("/health", healthH.Health)
	r.Get("/ready", healthH.Ready)
	r.Get("/metrics", metricsH.Prometheus)
	r.Route("/api/v1", func(api chi.Router) {
		api.Use(handler.TokenAuth)
		api.Post("/sync/jobs", jobH.Create)
		api.Get("/sync/jobs", jobH.List)
		api.Get("/sync/jobs/{job_id}", jobH.Get)
		api.Post("/sync/jobs/{job_id}/cancel", jobH.Cancel)
		api.Get("/meta/industries", marketH.ListIndustries)
		api.Get("/meta/industry-map", marketH.ListIndustryMap)
		api.Get("/instruments", marketH.ListInstruments)
		api.Get("/instruments/{symbol}", marketH.GetInstrument)
		api.Get("/instruments/{symbol}/bars", marketH.ListBars)
		api.Get("/instruments/{symbol}/profile", marketH.Profile)
		api.Get("/funds", recH.ListFunds)
		api.Get("/funds/{symbol}/profile", recH.FundProfile)
		api.Get("/funds/{symbol}/nav", recH.FundNav)
		api.Get("/funds/{symbol}/bars", recH.FundBars)
		api.Get("/recommendations", recH.List)
		api.Get("/recommendations/latest", recH.Latest)
		api.Get("/factors/ic-summary", factorH.ICSummary)
		api.Get("/backtests/latest", factorH.LatestBacktest)
		api.Get("/backtests/{run_id}", factorH.GetBacktest)
		api.Get("/research/latest", researchH.Latest)
		api.Get("/dashboard", recH.Dashboard)
		api.Get("/doctor/latest", doctorH.Latest)
		api.Get("/hist-gaps", doctorH.HistGaps)
		api.Get("/sync/progress", doctorH.SyncProgress)
		api.Get("/spot", marketH.LatestSpot)
		api.Get("/portfolio/sim", portH.Get)
		api.Post("/portfolio/sim/from-recs", portH.FromRecs)
	})

	srv := &http.Server{
		Addr:              cfg.APIAddr,
		Handler:           r,
		ReadHeaderTimeout: 10 * time.Second,
	}

	go func() {
		log.Printf("alpha-radar api listening on %s", cfg.APIAddr)
		if err := srv.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			log.Fatalf("listen: %v", err)
		}
	}()

	stop := make(chan os.Signal, 1)
	signal.Notify(stop, syscall.SIGINT, syscall.SIGTERM)
	<-stop

	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	_ = srv.Shutdown(ctx)
	log.Println("api stopped")
}
