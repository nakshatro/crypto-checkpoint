# Point-in-time CMI feature archive

The collector appends one compact record to `docs/data/feature_snapshots.jsonl` whenever it appends a new hourly forecast snapshot (minimum interval: 55 minutes).

## Record contract

- `schema_version`: archive schema version; increment when the record contract changes.
- `snapshot_id`: deterministic ID derived from the forecast timestamp; duplicate appends are ignored.
- `captured_at_utc`: point-in-time capture timestamp.
- `collector_commit`: Git commit SHA running the collector.
- `model_version`: explicit five-layer model version label.
- `global_features`: Fear & Greed, stablecoin supply change, dated ETF flow metadata, upcoming event calendar and a SHA-256 digest of the headline titles.
- `coins`: per-asset price/candle timestamps, compact technical features, derivatives inputs and source availability, funding percentile, layer/component scores, horizon outputs, confidence, market phase, pre-move state, level validation and analogue forecast summaries.
- `limitations`: fields intentionally not retained in this compact archive.

## Data integrity and usage

- JSON Lines is append-only so Git stores small line additions rather than rewriting a growing JSON array on every refresh.
- The collector records the code SHA and model version so later evaluations can segment results by implementation.
- The archive records source timestamps and provenance when the provider supplies them; unavailable inputs remain explicitly unavailable.
- Use only forecasts captured before their target outcomes when evaluating predictive skill. Keep forecast origins non-overlapping by horizon and compare against a past-only base-rate benchmark.
- This archive enables point-in-time feature/forecast auditing. It is not a raw exchange tick archive: raw headline text and full derivatives time series are intentionally not copied into every snapshot. OHLCV candles are not duplicated in this compact archive; consult the separate market-data/backfill artifacts and their retention limits.

## Privacy and storage

The archive contains public market data and model features, not user account data or trading credentials. It is committed with generated forecast data by the scheduled workflow. Because it is append-only, monitor repository size and define a cold-storage/rotation policy before it grows beyond the intended research horizon.
