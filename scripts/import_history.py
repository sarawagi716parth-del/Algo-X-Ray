"""Local-only CLI for importing team-provided authorized historical CSV data."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.delta.history import HistoryCacheStore, align_paired_candles
from backend.delta.models import CandleBar, HistoricalSeries
from backend.settings import load_settings


def _parse_ts(raw: str) -> int:
    s = raw.strip()
    if s.isdigit():
        val = int(s)
        if val > 10**14:
            return val // 1_000_000
        if val > 10**11:
            return val // 1_000
        return val
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        raise ValueError(f"Ambiguous naive timestamp without timezone: {raw}")
    return int(dt.astimezone(timezone.utc).timestamp())


def load_csv_bars(csv_path: Path, expected_symbol: str, price_type: str) -> tuple[list[CandleBar], str]:
    raw_bytes = csv_path.read_bytes()
    file_hash = hashlib.sha256(raw_bytes).hexdigest()
    lines = raw_bytes.decode("utf-8").splitlines()
    reader = csv.DictReader(lines)
    if not reader.fieldnames:
        raise ValueError("Empty CSV or missing header")
    fields = {f.strip().lower(): f for f in reader.fieldnames}
    if "timestamp" not in fields and "time" not in fields:
        raise ValueError(f"CSV must contain explicit 'timestamp' or 'time' column; got {reader.fieldnames}")
    ts_col = fields.get("timestamp") or fields["time"]

    if "close" in fields and "open" in fields and "high" in fields and "low" in fields:
        mode = "ohlc"
    elif "price" in fields:
        mode = "trades"
    else:
        raise ValueError(f"Ambiguous columns {reader.fieldnames}; require OHLC or price")

    if "venue" in fields:
        pass

    buckets: dict[int, list[float]] = {}
    ohlc_bars: dict[int, CandleBar] = {}

    for row in reader:
        if "symbol" in fields and row[fields["symbol"]].strip().upper() not in (expected_symbol.upper(), f"MARK:{expected_symbol.upper()}"):
            raise ValueError(f"Row symbol mismatch in {csv_path.name}: {row[fields['symbol']]}")
        if "venue" in fields and "delta" not in row[fields["venue"]].strip().lower():
            raise ValueError(f"Unexpected venue in {csv_path.name}: {row[fields['venue']]}")
        ts = _parse_ts(row[ts_col])
        if mode == "ohlc":
            o = float(row[fields["open"]])
            h = float(row[fields["high"]])
            l = float(row[fields["low"]])
            c = float(row[fields["close"]])
            if min(o, h, l, c) <= 0 or h < max(o, c) or l > min(o, c):
                raise ValueError(f"Invalid OHLC bar at {ts}")
            ohlc_bars[ts] = CandleBar(
                timestamp=ts,
                time_utc=datetime.fromtimestamp(ts, tz=timezone.utc),
                open=o,
                high=h,
                low=l,
                close=c,
            )
        else:
            minute_ts = (ts // 60) * 60
            px = float(row[fields["price"]])
            if px <= 0:
                raise ValueError(f"Nonpositive trade price at {ts}")
            buckets.setdefault(minute_ts, []).append(px)

    if mode == "ohlc":
        return [ohlc_bars[k] for k in sorted(ohlc_bars.keys())], file_hash

    if price_type != "traded_close":
        raise ValueError("Raw trade ticks aggregated into bars must be labelled price_type=traded_close")
    bars: list[CandleBar] = []
    for m_ts in sorted(buckets.keys()):
        pxs = buckets[m_ts]
        bars.append(
            CandleBar(
                timestamp=m_ts,
                time_utc=datetime.fromtimestamp(m_ts, tz=timezone.utc),
                open=pxs[0],
                high=max(pxs),
                low=min(pxs),
                close=pxs[-1],
            )
        )
    return bars, file_hash


def main() -> int:
    parser = argparse.ArgumentParser(description="Import authorized historical CSV bars locally")
    parser.add_argument("--event-id", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--btc-csv", required=True, type=Path)
    parser.add_argument("--eth-csv", required=True, type=Path)
    parser.add_argument("--price-type", choices=["mark_price", "traded_close"], default="traded_close")
    args = parser.parse_args()

    settings = load_settings()
    btc_bars, btc_hash = load_csv_bars(args.btc_csv, "BTCUSD", args.price_type)
    eth_bars, eth_hash = load_csv_bars(args.eth_csv, "ETHUSD", args.price_type)
    aligned_btc, aligned_eth = align_paired_candles(btc_bars, eth_bars)
    if not aligned_btc:
        raise SystemExit("No aligned timestamps between BTC and ETH CSV inputs.")

    series = HistoricalSeries(
        event_id=args.event_id,
        title=args.title,
        symbol_btc=f"LOCAL:{args.btc_csv.name}",
        symbol_eth=f"LOCAL:{args.eth_csv.name}",
        price_type=args.price_type,
        resolution="1m",
        resolution_seconds=60,
        start_utc=aligned_btc[0].time_utc,
        end_utc=aligned_btc[-1].time_utc,
        fetched_at_utc=datetime.now(timezone.utc),
        expected_bars=len(aligned_btc),
        actual_bars=len(aligned_btc),
        gaps_detected=0,
        checksum_sha256=hashlib.sha256(f"{btc_hash}:{eth_hash}".encode()).hexdigest(),
        source_endpoint=f"local_csv://{args.btc_csv.name}+{args.eth_csv.name}",
        bars_btc=aligned_btc,
        bars_eth=aligned_eth,
        is_fallback=True,
        fallback_reason=f"Imported local CSV ({args.price_type}); cannot establish historical IV or fills.",
    )
    store = HistoryCacheStore(settings.cache_dir)
    out = store.save_series(series)
    print(json.dumps({"saved": str(out), "bars": len(aligned_btc), "checksum": series.checksum_sha256}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
