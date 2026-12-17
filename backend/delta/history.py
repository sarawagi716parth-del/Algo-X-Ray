"""Historical candle fetching, validation, caching, and manifest provenance."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backend.delta.client import DeltaAPIError, DeltaReadOnlyClient
from backend.delta.models import CandleBar, HistoricalSeries, StressDaySummary, safe_positive_float
from backend.settings import DELTA_INDIA_BASE_URL

OCT_10_2025_EVENT_ID = "india-2025-10-10-2000utc"
OCT_10_START_UTC = datetime(2025, 10, 10, 20, 0, 0, tzinfo=timezone.utc)
OCT_10_END_UTC = datetime(2025, 10, 10, 22, 0, 0, tzinfo=timezone.utc)

RESOLUTION_SECONDS = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "1h": 3600,
}


def validate_and_normalize_candles(
    raw_rows: list[dict[str, Any]],
    resolution_seconds: int,
    start_ts: int,
    end_ts: int,
    now_utc: datetime | None = None,
) -> tuple[list[CandleBar], int, list[str]]:
    """Sort, deduplicate, filter unfinished bars, check OHLC sanity, and detect gaps.

    Returns (bars, gaps_detected, warnings).
    """
    ref_now = now_utc or datetime.now(timezone.utc)
    now_ts = int(ref_now.timestamp())
    warnings: list[str] = []
    by_ts: dict[int, CandleBar] = {}

    for row in raw_rows:
        if not isinstance(row, dict):
            continue
        raw_t = row.get("time")
        try:
            ts = int(raw_t)
        except (TypeError, ValueError):
            warnings.append("invalid_candle_time")
            continue

        if ts < start_ts or ts > end_ts:
            continue

        # Filter unfinished bars whose bar interval has not yet closed
        if ts + resolution_seconds > now_ts:
            continue

        o = safe_positive_float(row.get("open"))
        h = safe_positive_float(row.get("high"))
        l = safe_positive_float(row.get("low"))
        c = safe_positive_float(row.get("close"))
        if o is None or h is None or l is None or c is None:
            warnings.append(f"nonpositive_ohlc:{ts}")
            continue

        if h < max(o, c) - 1e-9 or l > min(o, c) + 1e-9 or h < l - 1e-9:
            warnings.append(f"inconsistent_ohlc:{ts}")
            continue

        vol_raw = row.get("volume")
        vol = float(vol_raw) if vol_raw is not None else None
        bar = CandleBar(
            timestamp=ts,
            time_utc=datetime.fromtimestamp(ts, tz=timezone.utc),
            open=o,
            high=h,
            low=l,
            close=c,
            volume=vol,
        )

        if ts in by_ts:
            prev = by_ts[ts]
            if (
                abs(prev.open - bar.open) > 1e-6
                or abs(prev.high - bar.high) > 1e-6
                or abs(prev.low - bar.low) > 1e-6
                or abs(prev.close - bar.close) > 1e-6
            ):
                raise DeltaAPIError("conflicting_duplicate_candle", f"Conflicting duplicate candle at {ts}")
            continue
        by_ts[ts] = bar

    sorted_bars = [by_ts[k] for k in sorted(by_ts.keys())]
    gaps = 0
    for idx in range(1, len(sorted_bars)):
        diff = sorted_bars[idx].timestamp - sorted_bars[idx - 1].timestamp
        if diff > resolution_seconds:
            gaps += int(diff // resolution_seconds) - 1

    return sorted_bars, gaps, warnings


def align_paired_candles(
    bars_btc: list[CandleBar],
    bars_eth: list[CandleBar],
) -> tuple[list[CandleBar], list[CandleBar]]:
    """Keep strictly aligned timestamps present in both BTC and ETH series."""
    eth_map = {b.timestamp: b for b in bars_eth}
    aligned_btc: list[CandleBar] = []
    aligned_eth: list[CandleBar] = []
    for b in bars_btc:
        if b.timestamp in eth_map:
            aligned_btc.append(b)
            aligned_eth.append(eth_map[b.timestamp])
    return aligned_btc, aligned_eth


async def fetch_candle_span(
    client: DeltaReadOnlyClient,
    symbol: str,
    resolution: str,
    start_ts: int,
    end_ts: int,
    now_utc: datetime | None = None,
) -> tuple[list[CandleBar], int, list[str]]:
    """Fetch padded candle span up to 2000 candles per call with advancing cursor."""
    res_sec = RESOLUTION_SECONDS[resolution]
    max_span = 1800 * res_sec
    cursor = start_ts - res_sec
    hard_end = end_ts + res_sec
    all_raw: list[dict[str, Any]] = []

    for _ in range(30):
        chunk_end = min(hard_end, cursor + max_span)
        payload, _ = await client.get_json(
            DELTA_INDIA_BASE_URL,
            "/v2/history/candles",
            params={
                "resolution": resolution,
                "symbol": symbol,
                "start": cursor,
                "end": chunk_end,
            },
            allow_empty_result=True,
        )
        rows = payload.get("result") or []
        all_raw.extend(rows)
        if chunk_end >= hard_end:
            break
        next_cursor = chunk_end + res_sec
        if next_cursor <= cursor:
            raise DeltaAPIError("cursor_stall", "Historical candle cursor did not advance")
        cursor = next_cursor

    return validate_and_normalize_candles(all_raw, res_sec, start_ts, end_ts, now_utc=now_utc)


async def fetch_paired_series(
    client: DeltaReadOnlyClient,
    event_id: str,
    title: str,
    start_utc: datetime,
    end_utc: datetime,
    resolution: str = "1m",
) -> HistoricalSeries:
    """Fetch synchronized MARK:BTCUSD and MARK:ETHUSD (falling back to traded close if needed)."""
    res_sec = RESOLUTION_SECONDS[resolution]
    start_ts = int(start_utc.timestamp())
    end_ts = int(end_utc.timestamp())
    expected_bars = ((end_ts - start_ts) // res_sec) + 1

    sym_btc = "MARK:BTCUSD"
    sym_eth = "MARK:ETHUSD"
    price_type = "mark_price"
    fallback_reason: str | None = None

    btc_bars, btc_gaps, _ = await fetch_candle_span(client, sym_btc, resolution, start_ts, end_ts)
    eth_bars, eth_gaps, _ = await fetch_candle_span(client, sym_eth, resolution, start_ts, end_ts)
    aligned_btc, aligned_eth = align_paired_candles(btc_bars, eth_bars)

    if len(aligned_btc) < max(3, int(0.8 * expected_bars)):
        # Try traded-close fallback explicitly labelled
        sym_btc = "BTCUSD"
        sym_eth = "ETHUSD"
        price_type = "traded_close"
        fallback_reason = "MARK: candles incomplete; used explicit traded_close fallback."
        btc_bars, btc_gaps, _ = await fetch_candle_span(client, sym_btc, resolution, start_ts, end_ts)
        eth_bars, eth_gaps, _ = await fetch_candle_span(client, sym_eth, resolution, start_ts, end_ts)
        aligned_btc, aligned_eth = align_paired_candles(btc_bars, eth_bars)

    if not aligned_btc:
        raise DeltaAPIError("no_historical_candles", f"No aligned candles for {event_id}")

    gaps = max(btc_gaps, eth_gaps)
    for i in range(1, len(aligned_btc)):
        if aligned_btc[i].timestamp - aligned_btc[i - 1].timestamp > res_sec:
            gaps += 1

    payload_for_hash = json.dumps(
        {
            "event_id": event_id,
            "btc": [b.model_dump(mode="json") for b in aligned_btc],
            "eth": [b.model_dump(mode="json") for b in aligned_eth],
        },
        sort_keys=True,
    )
    checksum = hashlib.sha256(payload_for_hash.encode("utf-8")).hexdigest()

    return HistoricalSeries(
        event_id=event_id,
        title=title,
        symbol_btc=sym_btc,
        symbol_eth=sym_eth,
        price_type=price_type,
        resolution=resolution,
        resolution_seconds=res_sec,
        start_utc=start_utc,
        end_utc=end_utc,
        fetched_at_utc=datetime.now(timezone.utc),
        expected_bars=expected_bars,
        actual_bars=len(aligned_btc),
        gaps_detected=gaps,
        checksum_sha256=checksum,
        source_endpoint=f"{DELTA_INDIA_BASE_URL}/v2/history/candles",
        bars_btc=aligned_btc,
        bars_eth=aligned_eth,
        is_fallback=fallback_reason is not None,
        fallback_reason=fallback_reason,
    )


def extract_worst_stress_days(
    hourly_btc: list[CandleBar],
    hourly_eth: list[CandleBar],
    top_n: int = 10,
) -> list[StressDaySummary]:
    """For each complete UTC day (24 hourly bars + start anchor), find worst aligned 2h BTC return.

    Ties choose earliest window. Days are ranked solely by BTC 2h return before inspecting strategies.
    """
    aligned_btc, aligned_eth = align_paired_candles(hourly_btc, hourly_eth)
    if len(aligned_btc) < 26:
        return []

    by_day: dict[str, list[tuple[CandleBar, CandleBar]]] = {}
    for b, e in zip(aligned_btc, aligned_eth):
        day_str = b.time_utc.strftime("%Y-%m-%d")
        by_day.setdefault(day_str, []).append((b, e))

    # Build lookup by timestamp for 2-hour lookback (t - 7200s)
    btc_by_ts = {b.timestamp: b for b in aligned_btc}
    eth_by_ts = {e.timestamp: e for e in aligned_eth}

    day_summaries: list[StressDaySummary] = []
    for day_str, pairs in sorted(by_day.items()):
        if len(pairs) < 24:
            continue  # require complete UTC day
        worst: StressDaySummary | None = None
        for b_end, e_end in pairs:
            t_start = b_end.timestamp - 7200
            b_start = btc_by_ts.get(t_start)
            e_start = eth_by_ts.get(t_start)
            if b_start is None or e_start is None:
                continue
            btc_ret = (b_end.close / b_start.close) - 1.0
            eth_ret = (e_end.close / e_start.close) - 1.0
            cand = StressDaySummary(
                day_utc=day_str,
                window_start_utc=b_start.time_utc,
                window_end_utc=b_end.time_utc,
                btc_2h_return=btc_ret,
                eth_2h_return=eth_ret,
                btc_start_close=b_start.close,
                btc_end_close=b_end.close,
                eth_start_close=e_start.close,
                eth_end_close=e_end.close,
            )
            if worst is None or cand.btc_2h_return < worst.btc_2h_return:
                worst = cand
        if worst is not None:
            day_summaries.append(worst)

    day_summaries.sort(key=lambda d: (d.btc_2h_return, d.window_start_utc))
    return day_summaries[:top_n]


class HistoryCacheStore:
    """Disk persistence for validated historical datasets and manifests."""

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = cache_dir
        self.history_dir = cache_dir / "history"
        self.history_dir.mkdir(parents=True, exist_ok=True)

    def save_series(self, series: HistoricalSeries) -> Path:
        out_path = self.history_dir / f"{series.event_id}.json"
        out_path.write_text(series.model_dump_json(indent=2), encoding="utf-8")
        return out_path

    def load_series(self, event_id: str) -> HistoricalSeries | None:
        p = self.history_dir / f"{event_id}.json"
        if not p.is_file():
            return None
        return HistoricalSeries.model_validate_json(p.read_text(encoding="utf-8"))

    def list_series(self) -> list[HistoricalSeries]:
        items: list[HistoricalSeries] = []
        for p in sorted(self.history_dir.glob("*.json")):
            if p.name in ("hourly_context.json", "manifest.json"):
                continue
            try:
                items.append(HistoricalSeries.model_validate_json(p.read_text(encoding="utf-8")))
            except Exception:
                continue
        return items

    def save_hourly_context(
        self,
        bars_btc: list[CandleBar],
        bars_eth: list[CandleBar],
        stress_days: list[StressDaySummary],
        source_symbol_btc: str,
        source_symbol_eth: str,
    ) -> Path:
        payload = {
            "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
            "source_symbol_btc": source_symbol_btc,
            "source_symbol_eth": source_symbol_eth,
            "bars_btc": [b.model_dump(mode="json") for b in bars_btc],
            "bars_eth": [b.model_dump(mode="json") for b in bars_eth],
            "stress_days": [d.model_dump(mode="json") for d in stress_days],
        }
        p = self.history_dir / "hourly_context.json"
        p.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return p

    def load_hourly_context(self) -> tuple[list[CandleBar], list[CandleBar], list[StressDaySummary], str]:
        p = self.history_dir / "hourly_context.json"
        if not p.is_file():
            return [], [], [], "missing"
        data = json.loads(p.read_text(encoding="utf-8"))
        btc = [CandleBar.model_validate(x) for x in data.get("bars_btc", [])]
        eth = [CandleBar.model_validate(x) for x in data.get("bars_eth", [])]
        days = [StressDaySummary.model_validate(x) for x in data.get("stress_days", [])]
        return btc, eth, days, str(data.get("source_symbol_btc", "MARK:BTCUSD"))

    def write_manifest(self, entries: list[dict[str, Any]]) -> Path:
        p = self.history_dir / "manifest.json"
        p.write_text(json.dumps({"generated_at_utc": datetime.now(timezone.utc).isoformat(), "entries": entries}, indent=2), encoding="utf-8")
        return p


async def warm_all_history(client: DeltaReadOnlyClient, cache_dir: Path, days: int = 90) -> dict[str, Any]:
    """Fetch and cache the Oct 10 2025 event, 90d hourly context, and worst-stress alternate event.

    Falls back cleanly to 5-minute bars (explicitly labelled) only if 1-minute data is unavailable.
    """
    store = HistoryCacheStore(cache_dir)
    manifest_entries: list[dict[str, Any]] = []

    try:
        oct_series = await fetch_paired_series(
            client,
            event_id=OCT_10_2025_EVENT_ID,
            title="10 Oct 2025 Crash (20:00–22:00 UTC · 11 Oct 01:30–03:30 IST)",
            start_utc=OCT_10_START_UTC,
            end_utc=OCT_10_END_UTC,
            resolution="1m",
        )
    except DeltaAPIError as exc_1m:
        oct_series = await fetch_paired_series(
            client,
            event_id=OCT_10_2025_EVENT_ID,
            title="10 Oct 2025 Crash (20:00–22:00 UTC · 5m fallback)",
            start_utc=OCT_10_START_UTC,
            end_utc=OCT_10_END_UTC,
            resolution="5m",
        )
        oct_series = oct_series.model_copy(
            update={
                "is_fallback": True,
                "fallback_reason": f"1m history unavailable ({exc_1m.category}); fell back to 5m bars (coarser stop timing).",
            }
        )
    store.save_series(oct_series)
    manifest_entries.append(
        {
            "event_id": oct_series.event_id,
            "endpoint": oct_series.source_endpoint,
            "symbols": [oct_series.symbol_btc, oct_series.symbol_eth],
            "price_type": oct_series.price_type,
            "resolution": oct_series.resolution,
            "start_utc": oct_series.start_utc.isoformat(),
            "end_utc": oct_series.end_utc.isoformat(),
            "expected_bars": oct_series.expected_bars,
            "actual_bars": oct_series.actual_bars,
            "gaps_detected": oct_series.gaps_detected,
            "fetched_at_utc": oct_series.fetched_at_utc.isoformat(),
            "checksum_sha256": oct_series.checksum_sha256,
        }
    )

    now_utc = datetime.now(timezone.utc)
    end_hourly = now_utc.replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
    start_hourly = end_hourly - timedelta(days=days)
    h_start_ts = int(start_hourly.timestamp())
    h_end_ts = int(end_hourly.timestamp())

    h_btc, _, _ = await fetch_candle_span(client, "MARK:BTCUSD", "1h", h_start_ts, h_end_ts, now_utc=now_utc)
    h_eth, _, _ = await fetch_candle_span(client, "MARK:ETHUSD", "1h", h_start_ts, h_end_ts, now_utc=now_utc)
    aligned_h_btc, aligned_h_eth = align_paired_candles(h_btc, h_eth)
    stress_days = extract_worst_stress_days(aligned_h_btc, aligned_h_eth, top_n=10)
    store.save_hourly_context(aligned_h_btc, aligned_h_eth, stress_days, "MARK:BTCUSD", "MARK:ETHUSD")

    manifest_entries.append(
        {
            "event_id": "hourly_context_90d",
            "endpoint": f"{DELTA_INDIA_BASE_URL}/v2/history/candles",
            "symbols": ["MARK:BTCUSD", "MARK:ETHUSD"],
            "resolution": "1h",
            "start_utc": start_hourly.isoformat(),
            "end_utc": end_hourly.isoformat(),
            "actual_bars": len(aligned_h_btc),
            "stress_days_found": len(stress_days),
        }
    )

    alt_series: HistoricalSeries | None = None
    if stress_days:
        worst_day = stress_days[0]
        alt_id = f"stress-{worst_day.day_utc}-{worst_day.window_start_utc.strftime('%H%M')}utc"
        ist_start = worst_day.window_start_utc + timedelta(hours=5, minutes=30)
        ist_end = worst_day.window_end_utc + timedelta(hours=5, minutes=30)
        alt_title = (
            f"Worst 90d Stress Window ({worst_day.window_start_utc.strftime('%d %b %Y %H:%M')}–"
            f"{worst_day.window_end_utc.strftime('%H:%M')} UTC · "
            f"{ist_start.strftime('%d %b %H:%M')}–{ist_end.strftime('%H:%M')} IST)"
        )
        alt_series = await fetch_paired_series(
            client,
            event_id=alt_id,
            title=alt_title,
            start_utc=worst_day.window_start_utc,
            end_utc=worst_day.window_end_utc,
            resolution="1m",
        )
        store.save_series(alt_series)
        manifest_entries.append(
            {
                "event_id": alt_series.event_id,
                "endpoint": alt_series.source_endpoint,
                "symbols": [alt_series.symbol_btc, alt_series.symbol_eth],
                "price_type": alt_series.price_type,
                "resolution": alt_series.resolution,
                "start_utc": alt_series.start_utc.isoformat(),
                "end_utc": alt_series.end_utc.isoformat(),
                "expected_bars": alt_series.expected_bars,
                "actual_bars": alt_series.actual_bars,
                "gaps_detected": alt_series.gaps_detected,
                "checksum_sha256": alt_series.checksum_sha256,
            }
        )

    manifest_path = store.write_manifest(manifest_entries)
    return {
        "oct_event": oct_series.event_id,
        "oct_bars": oct_series.actual_bars,
        "hourly_bars": len(aligned_h_btc),
        "stress_days": len(stress_days),
        "alt_event": alt_series.event_id if alt_series else None,
        "alt_bars": alt_series.actual_bars if alt_series else 0,
        "manifest_path": str(manifest_path),
    }
