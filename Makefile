.DEFAULT_GOAL := help
COMPOSE := docker compose -f docker/docker-compose.yml
IMAGE   := solai-server

.PHONY: help api api-only worker infra infra-down migrate migration test lint format typecheck \
        prod docker-build docker-run

help: ## Show available commands
	@grep -E '^[a-zA-Z_-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

# --- Development -------------------------------------------------------------

api: ## Run the whole backend: infra + migrations + API + worker (hot reload)
	@./scripts/dev.sh

api-only: ## Same as `api` but skip docker compose (infra already running)
	@./scripts/dev.sh --no-infra

worker: ## Run only the Arq worker
	uv run arq app.workers.settings.WorkerSettings --watch app

infra: ## Start Postgres, Redis and MinIO
	$(COMPOSE) up -d --wait postgres redis minio
	$(COMPOSE) up minio-init

infra-down: ## Stop the infra containers (data is kept)
	$(COMPOSE) down

migrate: ## Apply database migrations
	uv run alembic upgrade head

migration: ## Create a migration: make migration m="add foo"
	uv run alembic revision --autogenerate -m "$(m)"

# --- Quality -----------------------------------------------------------------

test: ## Run the test suite
	uv run pytest

lint: ## Lint with ruff
	uv run ruff check .

format: ## Format with ruff
	uv run ruff format .

typecheck: ## Type-check with mypy
	uv run mypy app

# --- Production --------------------------------------------------------------

prod: ## Run the production stack locally (gunicorn + worker, no reload)
	PROCESS_ROLE=all uv run --no-dev ./scripts/start.sh

docker-build: ## Build the production image (what Render builds)
	docker build -f docker/Dockerfile -t $(IMAGE) .

docker-run: docker-build ## Run the production image against local infra
	docker run --rm -it --network host --env-file .env \
		-e PROCESS_ROLE=all $(IMAGE)
