UV ?= uv
PNPM ?= pnpm
DATA_DIR ?= $(CURDIR)/data
DEV_SECRETS := deploy/docker/.env.dev-secrets
# 32 random bytes as base64url (43 chars); needs only coreutils, so it works in Git Bash too.
GEN_SECRET = head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '=[:space:]'
# --env-file .env: compose interpolation (PUBLIC_URL for app and caddy) reads the root .env,
# not deploy/docker/.env.
# COMPOSE_PROJECT_NAME=<name> (env or command line) runs an isolated stack, unguarded; the
# guard lowercases it and drops other characters, so "LifeBoard" is still guarded (compose rejects it).
PROJECT := $(or $(strip $(COMPOSE_PROJECT_NAME)),lifeboard)
COMPOSE ?= docker compose
COMPOSE_ARGS = -p "$(PROJECT)" $(if $(wildcard .env),--env-file .env )-f deploy/docker/compose.yml

.DEFAULT_GOAL := help
.PHONY: help install install-api install-web dev dev-api dev-web test test-api test-web lint lint-api lint-web \
	api-client api-client-check new-plugin migrate migration release-migrations issue-setup-token build e2e check warn-empty-secrets up down logs pin-live

# `up`, `down` and `logs` on project `lifeboard` act on live data (its volumes, even with no
# containers). scripts/live_guard.py decides, as each recipe's first line, so it works from any
# shell (cmd.exe too) and anything failing (python missing, a crash) stops make. It refuses
# unless this dir is the one in the pin file and no container label disagrees;
# CONFIRM_LIVE=1 on the command line overrides (an exported one is ignored; known limit: one
# passed through an exported MAKEFLAGS/GNUMAKEFLAGS counts as command line). Only `make pin-live CONFIRM_LIVE=1` writes the pin.
ifeq ($(OS),Windows_NT)
GUARD_PY ?= python
else
GUARD_PY ?= python3
endif
LIVE_PIN ?= $(or $(HOME),$(USERPROFILE))/.config/lifeboard/live-dir
# Tests: a file of working_dir labels, or UNREACHABLE. Empty: ask docker.
LIVE_LABELS_FROM ?=
# --compose/--default-pin: a stub (COMPOSE="echo ...", tests) must never read or write the real
# pin, and LIVE_PIN/LIVE_LABELS_FROM work only with such a stub.
GUARD = $(GUARD_PY) scripts/live_guard.py
GUARD_ARGS = --here "$(CURDIR)/deploy/docker" --pin "$(LIVE_PIN)" --confirm "$(if $(filter command line,$(origin CONFIRM_LIVE)),$(CONFIRM_LIVE))"
GUARD_ARGS += $(if $(LIVE_LABELS_FROM),--labels-from "$(LIVE_LABELS_FROM)")
GUARD_ARGS += --compose "$(COMPOSE)"
GUARD_ARGS += $(if $(filter file,$(origin LIVE_PIN)),--default-pin)

help: ## Show targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | sed -E 's/:.*## /\t/'

install: install-api install-web ## Install api and web dependencies

install-api:
	cd api && $(UV) sync --locked

install-web:
	cd web && $(PNPM) install --frozen-lockfile

dev: ## API on :8000 (reload) + Vite on :5173
	$(MAKE) -j2 dev-api dev-web

# Throwaway secrets when unset: restarting signs you out. PUBLIC_URL defaults to the Vite origin
# the browser is on (Vite proxies /api here), or passkeys would never match it.
dev-api: migrate
	cd api && DATA_DIR="$(DATA_DIR)" \
		PUBLIC_URL="$${PUBLIC_URL:-http://localhost:5173}" \
		SESSION_SECRET="$${SESSION_SECRET:-$$($(GEN_SECRET))}" \
		MCP_TOKEN="$${MCP_TOKEN:-$$($(GEN_SECRET))}" \
		$(UV) run uvicorn lifeboard.main:app --reload --port 8000

dev-web:
	cd web && $(PNPM) --filter @lifeboard/shell dev

test: test-api test-web ## Run all tests

test-api:
	cd api && $(UV) run pytest

test-web:
	cd web && $(PNPM) test

lint: lint-api lint-web ## Run all linters and type checks

# ../scripts uses api's ruff config.
lint-api:
	cd api && $(UV) run ruff format --check . ../scripts
	cd api && $(UV) run ruff check . ../scripts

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

# id and name are untrusted text: $(value) and := keep make from expanding them, and they reach the
# script through the environment, so no shell parses them. `unexport`: make would otherwise expand
# them while exporting command-line variables. Only the command line counts, not an exported `name`.
unexport id name
new-plugin: export NEW_PLUGIN_ID := $(if $(filter command line,$(origin id)),$(value id))
new-plugin: export NEW_PLUGIN_NAME := $(if $(filter command line,$(origin name)),$(value name))
new-plugin: export PNPM := $(PNPM)
new-plugin: ## Scaffold a plugin on both sides: make new-plugin id=<id> [name="<Name>"]
	@cd api && $(UV) run python ../scripts/new_plugin.py

migrate: ## alembic upgrade head against $(DATA_DIR)/lifeboard.db
	cd api && DATA_DIR="$(DATA_DIR)" $(UV) run alembic upgrade head

migration: ## Autogenerate a revision: make migration m="<id> tables"
	@test -n "$(m)" || { echo 'usage: make migration m="<id> tables"'; exit 1; }
	cd api && DATA_DIR="$(DATA_DIR)" $(UV) run alembic upgrade head
	cd api && DATA_DIR="$(DATA_DIR)" $(UV) run alembic revision --autogenerate -m "$(m)"

release-migrations: ## Append released.txt lines for migrations not yet listed (same PR as the migration)
	cd api && $(UV) run python migrations/release.py line --write

# ARGS=--reset-passkeys: registering with the token also deletes every other passkey.
issue-setup-token: migrate ## Print a one-time token to register a passkey (first one or recovery)
	cd api && DATA_DIR="$(DATA_DIR)" $(UV) run python -m lifeboard.cli issue-setup-token $(ARGS)

# The full gate, serial. CI runs this; run it before pushing.
check: ## Full gate: lint, test, api-client-check, build, e2e
	$(MAKE) lint
	$(MAKE) test
	$(MAKE) api-client-check
	$(MAKE) build
	$(MAKE) e2e

build: ## Build the SPA to web/shell/dist
	cd web && $(PNPM) --filter @lifeboard/shell build

# Builds the SPA into a temp DATA_DIR and serves it from there (STATIC_DIR) with the API on :8300.
# E2E_PORT=<port> runs a second suite alongside; runs share no build output or database.
# Passkeys come from Playwright's Chromium virtual authenticator. Not part of `make test`.
e2e: ## Playwright end-to-end tests (Chromium) against a fresh server on :8300
	cd web && UV="$(UV)" PNPM="$(PNPM)" $(PNPM) --filter @lifeboard/e2e test

# An empty SESSION_SECRET=/MCP_TOKEN= in .env overrides the generated values. Also catches
# `export KEY=`, KEY='' and KEY="   ", a trailing ` # comment`, and a reference to a variable
# that may be unset: $VAR, ${VAR}, ${VAR:-}, ${VAR:=}, ${VAR:-""}, ${VAR:-  }, ${VAR:-$OTHER},
# ${VAR:+x}, also in double quotes. A non-empty default (${VAR:-x}) is fine. Nested defaults
# such as ${VAR:-${OTHER:-}} and concatenations such as $UNSET$OTHER or ${A}${B} are not checked.
SECRET_VAR_RE = [$$]([A-Za-z_][A-Za-z0-9_]*|[{][A-Za-z_][A-Za-z0-9_]*[}])
SECRET_REF_RE = [$$]([A-Za-z_][A-Za-z0-9_]*|[{][A-Za-z_][A-Za-z0-9_]*(:?[-=](\"[[:space:]]*\"|'[[:space:]]*'|[[:space:]]+|$(SECRET_VAR_RE))?|:?[+][^}]*)?[}])
EMPTY_SECRET_RE = ^[[:space:]]*(export[[:space:]]+)?(SESSION_SECRET|MCP_TOKEN)[[:space:]]*=[[:space:]]*(\"[[:space:]]*\"|'[[:space:]]*'|$(SECRET_REF_RE)|\"$(SECRET_REF_RE)\")?([[:space:]]+\#.*)?[[:space:]]*$$

WARN_EMPTY_SECRETS = if [ -f .env ] && grep -Eq "$(EMPTY_SECRET_RE)" .env; then \
	echo "warning: .env sets SESSION_SECRET or MCP_TOKEN to an empty value or a variable that may be"; \
	echo "  unset, which overrides $(DEV_SECRETS); the app will refuse to start. Remove or comment"; \
	echo "  out that line."; \
	fi

warn-empty-secrets:
	@$(WARN_EMPTY_SECRETS)

# Nothing runs before the guard, and each guard shares one line with what it protects (`&&`
# works in cmd.exe too), so `make -i` cannot run compose past a refusal. No $(MAKE) on these
# lines: make runs such a line even under -n and -t. The guard creates $(DEV_SECRETS) for `up`
# (once, kept so sessions survive restarts; values in .env take precedence).
up: ## Build and start the Docker stack (https://localhost)
	@$(GUARD) check up --project="$(PROJECT)" $(GUARD_ARGS) --dev-secrets "$(DEV_SECRETS)" && $(WARN_EMPTY_SECRETS) && $(COMPOSE) $(COMPOSE_ARGS) up --build -d

down:
	@$(GUARD) check down --project="$(PROJECT)" $(GUARD_ARGS) && $(COMPOSE) $(COMPOSE_ARGS) down

logs:
	@$(GUARD) check logs --project="$(PROJECT)" $(GUARD_ARGS) && $(COMPOSE) $(COMPOSE_ARGS) logs -f

pin-live: ## Adopt this checkout as the live one (once, CONFIRM_LIVE=1)
	@$(GUARD) pin $(GUARD_ARGS)
