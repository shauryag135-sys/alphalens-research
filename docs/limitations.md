# Known limitations

This list is maintained as the project grows. Every item here should also appear in the
research report where it affects a result.

## Data

* **Survivorship and selection bias.** The universe in `config/universe.yaml` was chosen
  in 2026 from large companies that exist today. Backtests over 2016+ therefore exclude
  companies that shrank, were acquired or were delisted, which biases historical results
  upward. Universe memberships are stored with effective dates so that point-in-time
  membership can be added later, but the current data does not provide it.
* **Data source.** The initial provider is Yahoo Finance via `yfinance`, whose data is
  intended for personal use. Raw market data is not committed to this repository and
  must not be redistributed. A public demo must use synthetic or licensed data.
* **Static sectors.** Sector labels are current GICS classifications, not point-in-time.
