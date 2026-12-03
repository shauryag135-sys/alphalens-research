.PHONY: setup db db-down migrate seed ingest update report test test-unit lint format check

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

ingest:
	python scripts/ingest_data.py --all --snapshot

update:
	python scripts/ingest_data.py --incremental

report:
	python scripts/ingest_data.py --report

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
