.PHONY: setup lint format typecheck test test-web check precommit openapi lock check-lockfiles up down

# Never relock implicitly: plain `uv run`/`uv sync` rewrite uv.lock whenever the configured index
# (e.g. a mirror in UV_INDEX_URL) differs from the one recorded. Only `make lock` changes it.
export UV_FROZEN := 1

setup:            ## Install all Python + web dependencies and git hooks
	uv sync --all-packages
	cd apps/web && npm ci
	uvx pre-commit install

lint:
	uv run ruff check .
	uv run ruff format --check .
	cd apps/web && npm run lint

format:
	uv run ruff check --fix .
	uv run ruff format .

typecheck:
	uv run mypy
	cd apps/web && npm run typecheck

test:
	uv run pytest --cov=apps --cov=packages --cov=mcp-servers --cov-report=term-missing

test-web:
	cd apps/web && npm test

check: lint typecheck test test-web   ## Everything CI runs

openapi:          ## Regenerate OpenAPI spec + typed web client
	uv run python -m aboa_api.openapi_export > apps/web/src/api/openapi.json.tmp
	mv apps/web/src/api/openapi.json.tmp apps/web/src/api/openapi.json
	cd apps/web && npm run gen:api

lock:             ## Re-lock Python deps against public PyPI (overrides a mirror UV_INDEX_URL)
	UV_FROZEN=0 UV_INDEX_URL= UV_DEFAULT_INDEX=https://pypi.org/simple uv lock
	./scripts/check-lockfiles.sh

check-lockfiles:  ## Fail if a lockfile points at a non-public package registry
	./scripts/check-lockfiles.sh

up:               ## Local stack: http://localhost:58080 (dev login: rep@aboa.local)
	docker compose -f deploy/compose/docker-compose.yml up --build -d

down:
	docker compose -f deploy/compose/docker-compose.yml down

precommit:
	uvx pre-commit run --all-files
