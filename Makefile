.PHONY: help env data up down logs ps api-tidy sync-install doctor noop health web-up web-install web-dev web-build

COMPOSE := docker compose -f deploy/docker-compose.yml --env-file deploy/.env

help:
	@echo "Targets: env data up down web-up web-dev web-build logs ps api-tidy sync-install noop health doctor"

env:
	@test -f deploy/.env || cp deploy/.env.example deploy/.env
	@echo "deploy/.env ready"

data:
	mkdir -p data/mysql data/redis data/logs/api data/logs/sync-worker data/logs/analyzer data/logs/scheduler

up: env data
	$(COMPOSE) up -d --build

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f --tail=200

ps:
	$(COMPOSE) ps

api-tidy:
	cd services/api && go mod tidy

sync-install:
	cd services/sync-worker && pip install -e .

noop:
	./scripts/sync_manual.sh noop

health:
	curl -sS http://127.0.0.1:8080/health && echo && curl -sS http://127.0.0.1:8080/ready && echo

doctor:
	./scripts/doctor.sh

web-install:
	cd web && bun install

web-dev:
	cd web && bun run dev

web-build:
	cd web && bun run build

web-up: env data web-build
	$(COMPOSE) --profile web up -d --build
