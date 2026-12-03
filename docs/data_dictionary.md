# Data dictionary

## `daily_prices`

One row per instrument per exchange session. Primary key `(equity_id, trade_date)`.

| Column | Type | Meaning |
|---|---|---|
| `equity_id` | bigint | FK → `equities` |
| `trade_date` | date | NYSE session date (exchange-local) |
| `open_price`, `high_price`, `low_price`, `close_price` | double | Provider OHLC. **Yahoo: split-adjusted, not dividend-adjusted**, relative to the latest split |
| `adjusted_close` | double | Split- and dividend-adjusted close, relative to the latest corporate action. Use for return calculations |
| `volume` | bigint | Shares traded. **Yahoo: split-adjusted** |
| `dividend` | double | Cash dividend whose ex-date is this session (0 if none) |
| `split_ratio` | double | Split factor effective this session (NULL if none). Yahoo also encodes **spin-offs** here as fractional ratios |
| `quality_flags` | varchar[] | Non-fatal validation findings (see below). Empty when clean |
| `data_source` | varchar | Provider name, e.g. `yfinance` |
| `ingestion_run_id` | varchar | Run that last inserted or changed this row |
| `ingested_at` | timestamptz | When the row was last inserted or changed |

### Quality flags (row stored, marked for review)

| Flag | Rule |
|---|---|
| `open_outside_range` | open < low or open > high |
| `close_outside_range` | close < low or close > high |
| `extreme_return` | \|adjusted-close return\| > `validation.extreme_return_threshold` (default 40%) |
| `missing_adjusted_close` | adjusted close absent; exclude from return research |
| `missing_open_high_low_volume` | any of open, high, low or volume absent |
| `non_session_date` | date is not an NYSE session |

### Rejections (row not stored; recorded in `ingestion_errors`)

| `error_type` | Rule |
|---|---|
| `nonpositive_price` | any of open/high/low/close/adjusted close ≤ 0 |
| `missing_close` | close absent |
| `negative_volume` | volume < 0 |
| `high_below_low` | high < low |
| `future_date` | session after the run date |
| `conflicting_duplicate` | two rows for the same ticker/date with different values (both rejected) |

### Batch-level findings (`ingestion_errors`, severity `warning`)

| `error_type` | Meaning |
|---|---|
| `missing_sessions` | NYSE sessions inside a ticker's fetched range with no row. Never filled in |
| `duplicate_dropped` | identical duplicate row dropped |
| `adjustment_basis_changed` | provider rescaled stored closes (new split or dividend); full history re-fetched |
| `incomplete_session_dropped` | provider returned a bar for a session that had not closed |
| `fetch_failed` | ticker failed after all retries (severity `error`) |
| `flagged` | a stored row received quality flags |

## `ingestion_runs`

One row per `ingest_data.py` invocation: mode, status (`running`, `succeeded`,
`partial`, `failed`), timestamps, and counts of tickers and rows (processed, inserted,
updated, rejected). `parameters` (JSONB) holds the requested tickers and session range.

## `dataset_versions`

Snapshot of the whole price table: SHA-256 over every row's values in a fixed order,
row and ticker counts, and date range. Identical data produces the identical checksum,
so a backtest can record exactly which data it ran on.
