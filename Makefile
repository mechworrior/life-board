UV ?= uv
PNPM ?= pnpm
DATA_DIR ?= $(CURDIR)/data
DEV_SECRETS := deploy/docker/.env.dev-secrets
# 32 random bytes as base64url (43 chars); needs only coreutils, so it works in Git Bash too.
GEN_SECRET = head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '=[:space:]'
# --env-file .env: compose interpolation (PUBLIC_URL for app and caddy) reads the root .env,
# not deploy/docker/.env.
# COMPOSE_PROJECT_NAME=<name> (env or command line) runs an isolated stack, unguarded.
# Stripped: "lifeboard " must not slip past the guard.
PROJECT := $(or $(strip $(COMPOSE_PROJECT_NAME)),lifeboard)
COMPOSE = docker compose
COMPOSE_ARGS = -p $(PROJECT) $(if $(wildcard .env),--env-file .env )-f deploy/docker/compose.yml

.DEFAULT_GOAL := help
.PHONY: help install install-api install-web dev dev-api dev-web test test-api test-web lint lint-api lint-web \
	api-client api-client-check migrate migration release-migrations issue-setup-token build e2e check warn-empty-secrets up down logs pin-live

# `up`, `down` and `logs` on project `lifeboard` act on live data (its volumes, even with no
# containers). Fail closed: they run only from the directory in the pin file, and only if no
# container's working_dir label disagrees. No pin, another dir, or docker unreachable: refuse.
# `make pin-live CONFIRM_LIVE=1` writes the pin once; CONFIRM_LIVE=1 overrides the rest.
# Checked at parse time, so nothing else runs first, also under -j.
LIVE_DIRS_CMD ?= docker ps -a --filter label=com.docker.compose.project=lifeboard --format '{{.Label "com.docker.compose.project.working_dir"}}'
LIVE_PIN ?= $(or $(HOME),$(USERPROFILE))/.config/lifeboard/live-dir
# Backslashes (octal: native make halves \\) to /, lowercase, /c/... to c:/..., no trailing /,
# unique non-empty lines.
NORM_DIRS = tr -d '\r' | tr '\134' / | tr A-Z a-z | sed -E 's|^/([a-z])/|\1:/|; s|/+$$||' | grep . | sort -u
# The project name as compose normalises it (lowercase, only [a-z0-9_-]): "LifeBoard" is guarded.
LIVE_PROJECT = $(shell printf '%s' '$(subst ','\'',$(PROJECT))' | tr A-Z a-z | tr -cd 'a-z0-9_-')
# A stubbed compose (tests) must never read or write the real pin.
ifneq ($(filter up down logs pin-live,$(MAKECMDGOALS)),)
ifneq ($(origin COMPOSE)$(origin LIVE_PIN),filefile)
ifeq ($(origin LIVE_PIN),file)
$(error refusing: stubbing COMPOSE needs LIVE_PIN=<scratch file>; never touch the real pin)
endif
endif
endif
LIVE_GOALS := $(if $(filter up down logs,$(MAKECMDGOALS)),$(filter lifeboard,$(LIVE_PROJECT)))
ifneq ($(LIVE_GOALS)$(filter pin-live,$(MAKECMDGOALS)),)
# "<state> <labels> <dirs>": state unreachable|nopin|other|labels|match; labels lok when no
# container label names another dir than this one, else lbad (also when docker is unreachable).
LIVE_GUARD := $(shell \
	here=$$(echo '$(CURDIR)/deploy/docker' | $(NORM_DIRS)); \
	if labels=$$({ $(LIVE_DIRS_CMD); } 2>/dev/null); then reach=1; else reach=0; fi; \
	labels=$$(printf '%s\n' "$$labels" | $(NORM_DIRS)); \
	if [ $$reach = 1 ] && { [ -z "$$labels" ] || [ "$$labels" = "$$here" ]; }; then l=lok; else l=lbad; fi; \
	pin=$$(cat "$(LIVE_PIN)" 2>/dev/null | $(NORM_DIRS)); \
	if [ $$reach = 0 ]; then echo unreachable $$l; \
	elif [ -z "$$pin" ]; then echo nopin $$l $$labels; \
	elif [ "$$pin" != "$$here" ]; then echo other $$l $$pin; \
	elif [ $$l = lbad ]; then echo labels $$l $$labels; \
	else echo match $$l; fi)
LIVE_STATE := $(word 1,$(LIVE_GUARD))
LIVE_LABELS := $(word 2,$(LIVE_GUARD))
LIVE_SEEN := $(wordlist 3,999,$(LIVE_GUARD))
LIVE_HINT := Set COMPOSE_PROJECT_NAME for an isolated stack, or CONFIRM_LIVE=1 if you mean it
LIVE_WHY_unreachable := could not list its containers (is docker running?)
LIVE_WHY_nopin := no live checkout is pinned ($(LIVE_PIN) is missing). Run `make pin-live CONFIRM_LIVE=1` from the live checkout once
LIVE_WHY_other := it runs from $(LIVE_SEEN) (pinned in $(LIVE_PIN)), not $(CURDIR)/deploy/docker. Run it there
LIVE_WHY_elsewhere := containers of `lifeboard` run from $(LIVE_SEEN), not $(CURDIR)/deploy/docker. Run it from there
LIVE_WHY_labels := its containers run from $(LIVE_SEEN), which disagrees with the pin $(CURDIR)/deploy/docker
ifneq ($(LIVE_GOALS),)
ifeq ($(filter match,$(LIVE_STATE))$(filter 1,$(CONFIRM_LIVE)),)
$(error refusing up/down/logs: compose project `lifeboard` holds live data and $(or $(LIVE_WHY_$(LIVE_STATE)),the guard failed ($(LIVE_GUARD))). $(LIVE_HINT))
endif
# `up` pins this dir after compose succeeds: on a match, or confirmed with no label elsewhere.
LIVE_PIN_ON_UP := $(or $(filter match,$(LIVE_STATE)),$(and $(filter 1,$(CONFIRM_LIVE)),$(filter lok,$(LIVE_LABELS))))
endif
ifneq ($(filter pin-live,$(MAKECMDGOALS)),)
ifeq ($(filter 1,$(CONFIRM_LIVE)),)
$(error refusing pin-live: it makes $(CURDIR)/deploy/docker the checkout that owns the live data. Rerun with CONFIRM_LIVE=1 from the live checkout)
endif
# Even confirmed: never pin this dir while the stack runs elsewhere.
ifneq ($(LIVE_LABELS),lok)
$(error refusing pin-live: $(if $(filter unreachable,$(LIVE_STATE)),$(LIVE_WHY_unreachable),$(LIVE_WHY_elsewhere)). The pin guards live data; CONFIRM_LIVE=1 does not override this)
endif
endif
endif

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

# Generated once and kept, so sessions survive restarts; values in .env take precedence.
$(DEV_SECRETS):
	@umask 077; { echo "# Generated by make up. Local only; never commit."; \
		echo "SESSION_SECRET=$$($(GEN_SECRET))"; echo "MCP_TOKEN=$$($(GEN_SECRET))"; } > $@

# An empty SESSION_SECRET=/MCP_TOKEN= in .env overrides the generated values. Also catches
# `export KEY=`, KEY='' and KEY="   ", a trailing ` # comment`, and a reference to a variable
# that may be unset: $VAR, ${VAR}, ${VAR:-}, ${VAR:=}, ${VAR:-""}, ${VAR:-  }, ${VAR:-$OTHER},
# ${VAR:+x}, also in double quotes. A non-empty default (${VAR:-x}) is fine. Nested defaults
# such as ${VAR:-${OTHER:-}} and concatenations such as $UNSET$OTHER or ${A}${B} are not checked.
SECRET_VAR_RE = [$$]([A-Za-z_][A-Za-z0-9_]*|[{][A-Za-z_][A-Za-z0-9_]*[}])
SECRET_REF_RE = [$$]([A-Za-z_][A-Za-z0-9_]*|[{][A-Za-z_][A-Za-z0-9_]*(:?[-=](\"[[:space:]]*\"|'[[:space:]]*'|[[:space:]]+|$(SECRET_VAR_RE))?|:?[+][^}]*)?[}])
EMPTY_SECRET_RE = ^[[:space:]]*(export[[:space:]]+)?(SESSION_SECRET|MCP_TOKEN)[[:space:]]*=[[:space:]]*(\"[[:space:]]*\"|'[[:space:]]*'|$(SECRET_REF_RE)|\"$(SECRET_REF_RE)\")?([[:space:]]+\#.*)?[[:space:]]*$$

warn-empty-secrets:
	@if [ -f .env ] && grep -Eq "$(EMPTY_SECRET_RE)" .env; then \
		echo "warning: .env sets SESSION_SECRET or MCP_TOKEN to an empty value or a variable that may be"; \
		echo "  unset, which overrides $(DEV_SECRETS); the app will refuse to start. Remove or comment"; \
		echo "  out that line."; \
	fi

up: $(DEV_SECRETS) warn-empty-secrets ## Build and start the Docker stack (https://localhost)
	$(COMPOSE) $(COMPOSE_ARGS) up --build -d
ifneq ($(LIVE_PIN_ON_UP),)
	@$(WRITE_PIN)
endif

down:
	$(COMPOSE) $(COMPOSE_ARGS) down

logs:
	$(COMPOSE) $(COMPOSE_ARGS) logs -f

WRITE_PIN = mkdir -p "$$(dirname "$(LIVE_PIN)")" && echo '$(CURDIR)/deploy/docker' > "$(LIVE_PIN)"

pin-live: ## Adopt this checkout as the live one (once, CONFIRM_LIVE=1)
	@$(WRITE_PIN) && echo "pinned $(CURDIR)/deploy/docker in $(LIVE_PIN)"
