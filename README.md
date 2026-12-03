# AlphaLens Research

A quantitative equity research platform: historical data ingestion, PostgreSQL storage,
feature engineering, trading signals, machine learning, portfolio construction,
event-driven backtesting and risk analytics, with a Streamlit research interface.

> **Status: Milestone 2 of 10 (data pipeline).** The database schema, universe seeding
> and a validated, incremental price-ingestion pipeline are implemented and tested.
> Features, signals, backtesting, models and the dashboard are not built yet. No
> research results exist yet, so none are reported here.

**Research question.** Can historical price, volume, volatility and momentum
characteristics produce equity selection strategies with meaningful *out-of-sample*
performance relative to market benchmarks, after risk and transaction costs? A "no" is
a valid result.

## Quick start

Requires Python 3.12 and Docker (or a local PostgreSQL 16).

```bash
python3.12 -m venv .venv && source .venv/bin/activate
make setup                 # pip install -e ".[dev]"
cp .env.example .env       # then edit credentials if needed
make db                    # PostgreSQL 16 in Docker (also creates alphalens_test)
make migrate               # alembic upgrade head
make seed                  # load the 50-stock universe + 4 benchmark ETFs
make ingest                # download, validate and store full daily history
make test                  # unit + integration tests
```

### Data ingestion

```bash
python scripts/ingest_data.py --all                 # full history for every ticker
python scripts/ingest_data.py --ticker AAPL MSFT    # full history for named tickers
python scripts/ingest_data.py --incremental         # only new sessions (+ overlap)
python scripts/ingest_data.py --refresh-history     # re-download, overwrite revisions
python scripts/ingest_data.py --report              # data-health summary only
```

Add `--snapshot` to record a checksummed dataset version. Each run validates every
row (rejecting impossible prices, flagging suspicious ones, reporting missing NYSE
sessions without ever filling them), retries failed requests with exponential
backoff, continues past tickers that fail, and records everything in
`ingestion_runs` and `ingestion_errors`. Re-running never creates duplicates.

A first full load (54 instruments, 2016-01-04 to 2026-12-02) stored 148,230 rows in
about 70 seconds with 100% coverage of expected NYSE sessions, no rejected rows and
4 flagged rows. See [docs/data_dictionary.md](docs/data_dictionary.md) for columns,
flags and rejection rules.

`make test` runs the database integration tests only when `TEST_DATABASE_URL` is set
(it is in `.env.example`). They drop and rebuild that database's schema, so it must be
a disposable database whose name contains `test`.

## Layout

```
config/            settings.yaml, universe.yaml, strategies.yaml
src/alphalens/     config, logging, database/ (models, engine, repositories), and
                   module packages for data, features, signals, models, portfolio,
                   backtesting, analytics, research, services
migrations/        Alembic migrations (the only way the schema is created or changed)
scripts/           command-line entry points (seed_database.py, ingest_data.py)
tests/             unit/ (no DB) and integration/ (PostgreSQL)
docs/              architecture.md, data_dictionary.md, limitations.md
```

See [docs/architecture.md](docs/architecture.md) for module boundaries, the schema and
the invariants the database enforces, and [docs/limitations.md](docs/limitations.md).

## Roadmap

1. ✅ Foundation: repository, configuration, PostgreSQL schema, migrations, seeding
2. ✅ Data ingestion, validation and repositories
3. Feature engineering and feature pipeline
4. Momentum, mean-reversion, low-volatility, trend and multifactor signals
5. Portfolio construction and event-driven backtester
6. Baseline, logistic regression and random forest with chronological evaluation
7. Performance and risk analytics
8. Streamlit research interface
9. Research experiments and report
10. Testing, documentation and release hardening

## Disclaimer

Historical simulation and research only. Nothing here is investment advice, and the
platform has no live-trading functionality.
