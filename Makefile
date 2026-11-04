UV ?= uv
PNPM ?= pnpm
DATA_DIR ?= $(CURDIR)/data

.DEFAULT_GOAL := help
.PHONY: help install install-api install-web dev dev-api dev-web test test-api test-web lint lint-api lint-web \
	api-client api-client-check migrate migration build up down logs

help: ## Show targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | sed -E 's/:.*## /\t/'

install: install-api install-web ## Install api and web dependencies

install-api:
	cd api && $(UV) sync --locked

install-web:
	cd web && $(PNPM) install --frozen-lockfile

dev: ## API on :8000 (reload) + Vite on :5173
	$(MAKE) -j2 dev-api dev-web

dev-api: migrate
	cd api && DATA_DIR="$(DATA_DIR)" $(UV) run uvicorn lifeboard.main:app --reload --port 8000

dev-web:
	cd web && $(PNPM) --filter @lifeboard/shell dev

test: test-api test-web ## Run all tests

test-api:
	cd api && $(UV) run pytest

test-web:
	cd web && $(PNPM) test

lint: lint-api lint-web ## Run all linters and type checks

lint-api:
	cd api && $(UV) run ruff format --check .
	cd api && $(UV) run ruff check .

lint-web:
	cd web && $(PNPM) lint
	cd web && $(PNPM) typecheck

api-client: ## Regenerate web/api-client from the OpenAPI schema
	cd api && $(UV) run python -m lifeboard.openapi ../web/api-client/openapi.json
	cd web && $(PNPM) --filter @lifeboard/api-client generate

api-client-check: api-client ## Fail if web/api-client is stale
	@if [ -n "$$(git status --porcelain -- web/api-client)" ]; then \
		echo "web/api-client is stale: run 'make api-client' and commit the result."; \
		git status --short -- web/api-client; \
		exit 1; \
	fi

migrate: ## alembic upgrade head against $(DATA_DIR)/lifeboard.db
	cd api && DATA_DIR="$(DATA_DIR)" $(UV) run alembic upgrade head

migration: ## Autogenerate a revision: make migration m="<id> tables"
	@test -n "$(m)" || { echo 'usage: make migration m="<id> tables"'; exit 1; }
	cd api && DATA_DIR="$(DATA_DIR)" $(UV) run alembic upgrade head
	cd api && DATA_DIR="$(DATA_DIR)" $(UV) run alembic revision --autogenerate -m "$(m)"

build: ## Build the SPA to web/shell/dist
	cd web && $(PNPM) --filter @lifeboard/shell build

up: ## Build and start the Docker stack (https://localhost)
	docker compose -f deploy/docker/compose.yml up --build -d

down:
	docker compose -f deploy/docker/compose.yml down

logs:
	docker compose -f deploy/docker/compose.yml logs -f
