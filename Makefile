.PHONY: test lint typecheck check run migrate smoke backup

test:
	uv run pytest

lint:
	uv run ruff check .

typecheck:
	uv run mypy

check: test lint typecheck

run:
	uv run python -m xau

migrate:
	uv run alembic upgrade head

smoke:
	uv run python scripts/smoke.py

backup:
	uv run bash scripts/backup.sh
