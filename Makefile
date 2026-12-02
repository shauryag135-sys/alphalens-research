.PHONY: setup db db-down migrate seed test test-unit lint format check

setup:
	pip install -e ".[dev]"

db:
	docker compose up -d

db-down:
	docker compose down

migrate:
	alembic upgrade head

seed:
	python scripts/seed_database.py

test:
	pytest -v

test-unit:
	pytest -v tests/unit

lint:
	ruff check .
	ruff format --check .

format:
	ruff check --fix .
	ruff format .

check: lint test
