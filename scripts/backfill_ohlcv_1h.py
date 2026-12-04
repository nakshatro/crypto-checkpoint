#!/usr/bin/env python3
"""Backfill 1h spot and USD-M futures candles from Binance Vision archives.

Writes the exact spot paths consumed by scripts/backtest_v2.py:
  data/historical/{coin}_spot_1h.csv.gz
Also writes separate futures-market candles:
  data/historical/{coin}_linear_1h.csv.gz

No credentials are required. Public archive data only; the window ends at the last completed UTC month.
"""
from __future__ import annotations

import argparse
import io
import zipfile
import csv
import gzip
import json
import math
import os
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

BASE_URL = "https://data.binance.vision/data"
COINS = ("btc", "eth", "xrp", "sol")
SYMBOLS = {coin: coin.upper() + "USDT" for coin in COINS}
HOUR_MS = 60 * 60 * 1000
FIELDS = ("open_time_ms", "open", "high", "low", "close", "volume")
FUNDING_FIELDS = ("funding_time_ms", "funding_rate", "source_calc_time_ms")
FUNDING_URL = "https://data.binance.vision/data/futures/um/monthly/fundingRate"


def month_starts(start_ms: int, end_ms: int):
    start = datetime.fromtimestamp(start_ms / 1000, timezone.utc).replace(day=1)
    end = datetime.fromtimestamp(end_ms / 1000, timezone.utc).replace(day=1)
    current = start
    while current <= end:
        yield current
        current = (current.replace(day=28) + timedelta(days=4)).replace(day=1)


def download_zip_csv(url: str) -> list[list[str]]:
    last_error = None
    for attempt in range(5):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "crypto-checkpoint-backtest/2.0"}
            )
            with urllib.request.urlopen(req, timeout=60) as response:
                raw = response.read()
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                names = [name for name in archive.namelist() if name.lower().endswith(".csv")]
                if not names:
                    raise RuntimeError(f"No CSV member in archive: {url}")
                with archive.open(names[0]) as stream:
                    text = io.TextIOWrapper(stream, encoding="utf-8-sig", newline="")
                    return list(csv.reader(text))
        except Exception as exc:
            last_error = exc
            if attempt == 4:
                break
            time.sleep(min(2 ** attempt, 20))
    raise RuntimeError(f"Unable to download archive {url}: {last_error}") from last_error


def normalize_timestamp(value: str) -> int:
    ts = int(float(value))
    # Binance spot archive timestamps switched to microseconds from 2025-01-01.
    if ts > 100_000_000_000_000:
        ts //= 1000
    return ts


def normalize_funding_timestamp(value: str) -> tuple[int, int]:
    """Return hourly-aligned funding time and original archive calc_time."""
    source_ts = normalize_timestamp(value)
    aligned_ts = round(source_ts / HOUR_MS) * HOUR_MS
    offset_ms = abs(source_ts - aligned_ts)
    if offset_ms > 1000:
        raise ValueError(
            f"Funding calc_time is {offset_ms}ms from an hourly boundary: {source_ts}"
        )
    return aligned_ts, source_ts


def fetch_market(category: str, symbol: str, start_ms: int, end_ms: int) -> list[dict]:
    """Fetch monthly Binance Vision spot or USD-M futures klines."""
    rows: dict[int, dict] = {}
    market_path = "spot" if category == "spot" else "futures/um"
    for month in month_starts(start_ms, end_ms):
        ym = month.strftime("%Y-%m")
        filename = f"{symbol}-1h-{ym}.zip"
        url = f"{BASE_URL}/{market_path}/monthly/klines/{symbol}/1h/{filename}"
        page = download_zip_csv(url)
        for item in page:
            if len(item) < 6:
                continue
            try:
                ts = normalize_timestamp(item[0])
                if not start_ms <= ts <= end_ms:
                    continue
                o, h, low, close, volume = [float(x) for x in item[1:6]]
                if min(o, h, low, close) <= 0:
                    continue
                if not all(math.isfinite(x) for x in (o, h, low, close, volume)):
                    continue
                rows[ts] = {
                    "open_time_ms": ts, "open": o, "high": h,
                    "low": low, "close": close, "volume": max(0.0, volume),
                }
            except (TypeError, ValueError, IndexError):
                # Header rows are present in some archive eras and absent in others.
                continue
        time.sleep(0.08)
    return [rows[k] for k in sorted(rows)]


def fetch_funding(symbol: str, start_ms: int, end_ms: int) -> list[dict]:
    """Fetch monthly Binance USD-M funding archives for the backtest window."""
    rows: dict[int, dict] = {}
    for month in month_starts(start_ms, end_ms):
        ym = month.strftime("%Y-%m")
        filename = f"{symbol}-fundingRate-{ym}.zip"
        url = f"{FUNDING_URL}/{symbol}/{filename}"
        page = download_zip_csv(url)
        for item in page:
            if len(item) < 3:
                continue
            try:
                ts, source_ts = normalize_funding_timestamp(item[0])
                rate = float(item[2])
                if start_ms <= ts <= end_ms and math.isfinite(rate):
                    rows[ts] = {
                        "funding_time_ms": ts, "funding_rate": rate,
                        "source_calc_time_ms": source_ts,
                    }
            except (TypeError, ValueError, IndexError):
                # Header rows are present in some archive eras and absent in others.
                continue
        time.sleep(0.08)
    return [rows[k] for k in sorted(rows)]


def write_funding_gzip_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name, suffix=".tmp", dir=path.parent)
    os.close(fd)
    try:
        with gzip.open(temp_name, "wt", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=FUNDING_FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def write_gzip_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name, suffix=".tmp", dir=path.parent)
    os.close(fd)
    try:
        with gzip.open(temp_name, "wt", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def audit(rows: list[dict], start_ms: int, end_ms: int) -> dict:
    expected = ((end_ms - start_ms) // HOUR_MS) + 1
    times = [int(r["open_time_ms"]) for r in rows]
    missing = []
    have = set(times)
    # Store a bounded sample of missing timestamps; count remains exact.
    missing_count = 0
    for ts in range(start_ms, end_ms + 1, HOUR_MS):
        if ts not in have:
            missing_count += 1
            if len(missing) < 24:
                missing.append(datetime.fromtimestamp(ts / 1000, timezone.utc).isoformat())
    coverage = (len(rows) / expected) if expected else 0
    return {
        "rows": len(rows), "expected_rows": expected,
        "coverage_pct": round(coverage * 100, 4),
        "missing_hours": missing_count, "missing_sample_utc": missing,
        "first_open_utc": datetime.fromtimestamp(times[0] / 1000, timezone.utc).isoformat() if times else None,
        "last_open_utc": datetime.fromtimestamp(times[-1] / 1000, timezone.utc).isoformat() if times else None,
        "complete": missing_count == 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=730,
                        help="History length; default 730 days (24 months)")
    parser.add_argument("--output-dir", default="data/historical")
    parser.add_argument("--minimum-coverage", type=float, default=99.5)
    args = parser.parse_args()
    if args.days < 30 or args.days > 2000:
        parser.error("--days must be between 30 and 2000")

    # Binance Vision publishes daily files the next day and monthly files
    # after month-end. Anchor on the last completed UTC month so every archive
    # in this reproducible window is published and immutable for this run.
    now = datetime.now(timezone.utc)
    end_dt = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0) - timedelta(hours=1)
    end_ms = int(end_dt.timestamp() * 1000)
    start_ms = end_ms - (args.days * 24 - 1) * HOUR_MS
    output = Path(args.output_dir)
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "source": "Binance Vision public monthly spot/USD-M futures kline and funding archives",
        "interval": "1h", "requested_days": args.days,
        "start_utc": datetime.fromtimestamp(start_ms / 1000, timezone.utc).isoformat(),
        "end_utc": datetime.fromtimestamp(end_ms / 1000, timezone.utc).isoformat(),
        "markets": {}, "funding": {}, "passed": True,
    }

    for coin, symbol in SYMBOLS.items():
        report["markets"][coin] = {}
        for category, suffix in (("spot", "spot"), ("linear", "linear")):
            print(f"Fetching Binance Vision {category} {symbol} ...", flush=True)
            rows = fetch_market(category, symbol, start_ms, end_ms)
            path = output / f"{coin}_{suffix}_1h.csv.gz"
            write_gzip_csv(path, rows)
            result = audit(rows, start_ms, end_ms)
            result["file"] = str(path)
            result["category"] = category
            report["markets"][coin][category] = result
            if result["coverage_pct"] < args.minimum_coverage:
                report["passed"] = False
            print(f"  {result['rows']}/{result['expected_rows']} candles "
                  f"({result['coverage_pct']}% coverage)", flush=True)

        print(f"Fetching Binance Vision funding history {symbol} ...", flush=True)
        funding_rows = fetch_funding(symbol, start_ms, end_ms)
        funding_path = output / f"{coin}_funding.csv.gz"
        write_funding_gzip_csv(funding_path, funding_rows)
        funding_times = [int(x["funding_time_ms"]) for x in funding_rows]
        report["funding"][coin] = {
            "file": str(funding_path), "rows": len(funding_rows),
            "first_funding_utc": datetime.fromtimestamp(funding_times[0] / 1000, timezone.utc).isoformat() if funding_times else None,
            "last_funding_utc": datetime.fromtimestamp(funding_times[-1] / 1000, timezone.utc).isoformat() if funding_times else None,
            "funding_rows_present": bool(funding_rows),
        }
        if not funding_rows:
            report["passed"] = False
        print(f"  {len(funding_rows)} funding events", flush=True)

    report_path = output / "backtest" / "hourly_backfill_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 2


if __name__ == "__main__":
    sys.exit(main())
