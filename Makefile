.PHONY: setup lint format typecheck test test-web check precommit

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
	uv run pytest --cov=apps --cov=packages --cov=mcp --cov-report=term-missing

test-web:
	cd apps/web && npm test

check: lint typecheck test test-web   ## Everything CI runs

precommit:
	uvx pre-commit run --all-files
