# Droutey developer commands. Run from the repository root.
.PHONY: help fmt lint test-unit test test-sqlite gen-api check migration update-templates dev-db dev-db-down run

BACKEND := cd backend &&
HAS_FRONTEND := $(wildcard frontend/package.json)

help:
	@echo "fmt lint test-unit test test-sqlite gen-api check migration update-templates m=... dev-db dev-db-down run"

fmt:
	$(BACKEND) uv run ruff format . && uv run ruff check --fix .
ifneq ($(HAS_FRONTEND),)
	cd frontend && npm run format
endif

lint:
	$(BACKEND) uv run ruff check . && uv run ruff format --check . && uv run mypy
ifneq ($(HAS_FRONTEND),)
	cd frontend && npm run lint && npm run typecheck
endif

test-unit:
	$(BACKEND) uv run pytest tests/unit

test:
	$(BACKEND) uv run pytest
ifneq ($(HAS_FRONTEND),)
	cd frontend && npm test
endif

# The integration suite again, on a throwaway SQLite file. `make test` covers PostgreSQL.
test-sqlite:
	@dir=$$(mktemp -d) && trap 'rm -rf "$$dir"' EXIT && $(BACKEND) \
		DROUTEY_TEST_DATABASE_URL="sqlite+aiosqlite:///$$dir/droutey_test.db" uv run pytest tests/integration

gen-api:
ifneq ($(HAS_FRONTEND),)
	cd frontend && npm run gen:api
else
	@echo "gen-api: no frontend yet, skipping"
endif

check: lint test test-sqlite gen-api
ifneq ($(HAS_FRONTEND),)
	git diff --exit-code -- frontend/src/api/schema.d.ts
endif

migration:
	@test -n "$(m)" || (echo 'usage: make migration m="short description"'; exit 1)
	$(BACKEND) uv run alembic revision --autogenerate -m "$(m)"

update-templates:
	$(BACKEND) uv run python ../scripts/update_model_templates.py && uv run ruff format src/droutey/services/templates.py

dev-db:
	docker compose -f docker-compose.dev.yml up -d --wait db

dev-db-down:
	docker compose -f docker-compose.dev.yml down

run:
	$(BACKEND) uv run uvicorn droutey.main:create_app --factory --reload --port 8000
