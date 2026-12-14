.PHONY: dev test test-cov lint lint-fix format format-check typecheck build run clean install

install:
	uv sync --frozen

dev:
	uv run uvicorn dpe.api.main:app --reload --port 8000 --no-server-header

test:
	uv run pytest -v

test-cov:
	uv run pytest -v --cov=src/dpe --cov-report=term-missing

lint:
	uv run ruff check src/ tests/

lint-fix:
	uv run ruff check --fix src/ tests/

format:
	uv run ruff format src/ tests/

format-check:
	uv run ruff format --check src/ tests/

typecheck:
	uv run mypy src/

build:
	docker compose build

run:
	docker compose up

clean:
	find . -type d -name __pycache__ -exec rm -rf {} +
	rm -rf .mypy_cache .ruff_cache .pytest_cache dist build *.egg-info
