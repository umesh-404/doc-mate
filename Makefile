# Doc-mate developer shortcuts. Windows: use .\dev.ps1 instead.
COMPOSE := docker compose -f infra/docker-compose.yml
SECRETS_DIR ?= /run/docmate/secrets

.PHONY: help dev dev-seed stop infra infra-down infra-reset migrate test lint typecheck prod-config

help:
	@echo "make dev          start dependencies, migrate, seed if empty, run API + web"
	@echo "make dev-seed     same, always re-run the seeders"
	@echo "make stop         stop dependency containers (keeps data)"
	@echo "make infra        start Postgres + S3 only"
	@echo "make infra-reset  stop and DELETE local dev data"
	@echo "make migrate      alembic upgrade head"
	@echo "make test         backend tests"
	@echo "make lint         ruff (backend) + next lint (frontend)"
	@echo "make typecheck    frontend typecheck"
	@echo "make prod-config  render deploy/compose.prod.yml with the example env"

dev:
	scripts/dev.sh

dev-seed:
	scripts/dev.sh --seed

stop:
	scripts/dev.sh --stop

infra:
	$(COMPOSE) up -d

infra-down:
	$(COMPOSE) down

infra-reset:
	$(COMPOSE) down -v

migrate:
	cd backend && .venv/bin/python -m alembic upgrade head

test:
	cd backend && .venv/bin/python -m pytest -q

lint:
	cd backend && .venv/bin/python -m ruff check .
	cd frontend && npm run lint --if-present

typecheck:
	cd frontend && npm run typecheck

# Needs the per-service env files in SECRETS_DIR (decrypt-secrets.sh output,
# or empty placeholder files for a syntax-only check).
prod-config:
	SECRETS_DIR=$(SECRETS_DIR) docker compose -f deploy/compose.prod.yml --env-file deploy/deploy.env.example config -q
	@echo "deploy/compose.prod.yml OK"
