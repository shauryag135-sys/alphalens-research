# Known limitations

This list is maintained as the project grows. Every item here should also appear in the
research report where it affects a result.

## Data

* **Survivorship and selection bias.** The universe in `config/universe.yaml` was chosen
  in 2026 from large companies that exist today. Backtests over 2016+ therefore exclude
  companies that shrank, were acquired or were delisted, which biases historical results
  upward. Universe memberships are stored with effective dates so that point-in-time
  membership can be added later, but the current data does not provide it.
* **Data source and rights.** The initial provider is Yahoo Finance via `yfinance`,
  whose data is intended for personal use. Raw market data is not committed to this
  repository and must not be redistributed. A public demo must use synthetic or
  licensed data.
* **Yahoo prices are split-adjusted, not as-traded.** Yahoo's OHLC and volume are
  restated after every split (AAPL's 2020-08-28 close is stored as ~$124.81, not the
  ~$499 that printed). True as-traded prices, needed for share-count-accurate
  simulation, are not available from this source. Research uses `adjusted_close`.
* **Spin-offs appear as fractional splits.** Yahoo encodes spin-offs (e.g. PFE→Viatris
  2020, MRK→Organon 2021, GE and HON separations) as non-integer `split_ratio` values.
  The adjusted-close series treats the spun-off value as retained by the shareholder,
  which is appropriate for total-return research.
* **Adjustment basis drifts.** Every new split or dividend rescales all earlier
  adjusted values. Incremental ingestion detects this on its overlap window and
  rewrites the ticker's full history, so stored history always shares one basis. A
  consequence is that adjusted prices stored today will differ from those stored
  after the next dividend; dataset versions (checksums) record which basis a run used.
* **Same-day bars can be preliminary.** A bar fetched shortly after the close can
  still be revised by the provider (observed: opens slightly outside the day's range
  for DIA, LLY and NEE on 2026-12-02, flagged `open_outside_range`). The next
  incremental run re-fetches the overlap window and overwrites revised values.
* **Rows the provider stops returning are not deleted.** Refreshes overwrite changed
  rows but never delete stored rows absent from a new response.
* **Static sectors.** Sector labels are current GICS classifications, not point-in-time.
