"""Typed models and plausibility validators for Delta Exchange India market data."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class ContractKind(str, Enum):
    PERPETUAL = "perpetual_futures"
    CALL = "call_options"
    PUT = "put_options"


class FeedMode(str, Enum):
    LIVE_WS = "live_ws"
    LIVE_REST = "live_rest"
    STALE = "stale"
    OFFLINE = "offline"
    DEVELOPMENT_FIXTURE = "development_fixture"


class AuthState(str, Enum):
    VERIFIED = "verified"
    VERIFYING = "verifying"
    PENDING_KEY = "pending_key"
    SETUP_ERROR = "setup_error"
    FAILED = "failed"


class NormalizedProduct(BaseModel):
    product_id: int
    symbol: str
    underlying: str
    contract_type: ContractKind
    contract_value: float = Field(gt=0)
    contract_unit_currency: str
    quoting_asset: str
    settling_asset: str
    tick_size: float = Field(gt=0)
    strike_price: float | None = None
    settlement_time_utc: datetime | None = None
    trading_status: str = "operational"
    state: str = "live"
    is_quanto: bool = False
    min_size: int = 1
    size_step: int = 1


class NormalizedQuote(BaseModel):
    symbol: str
    product_id: int
    underlying: str
    contract_type: ContractKind
    mark_price: float = Field(gt=0)
    spot_price: float | None = None
    strike_price: float | None = None
    contract_value: float = Field(gt=0)
    tick_size: float = Field(gt=0)
    mark_iv: float | None = None
    bid_iv: float | None = None
    ask_iv: float | None = None
    best_bid: float | None = None
    best_ask: float | None = None
    delta: float | None = None
    gamma: float | None = None
    vega: float | None = None
    theta: float | None = None
    settlement_time_utc: datetime | None = None
    exchange_time_utc: datetime | None = None
    received_at_utc: datetime
    timestamp_source: str = "exchange_timestamp"
    trading_status: str = "operational"


class MarketSnapshot(BaseModel):
    snapshot_id: str
    as_of_utc: datetime
    received_at_utc: datetime
    feed_mode: FeedMode
    source_label: str
    perpetuals: dict[str, NormalizedQuote]
    options: dict[str, NormalizedQuote]
    products: dict[str, NormalizedProduct]
    max_quote_age_seconds: float
    cross_leg_skew_seconds: float
    is_stale: bool = False
    frozen_suspected: bool = False
    validation_warnings: list[str] = Field(default_factory=list)
    stale_reasons: list[str] = Field(default_factory=list)


class AuthCheckStatus(BaseModel):
    environment: str
    state: AuthState
    last_checked_utc: datetime | None = None
    last_verified_utc: datetime | None = None
    error_category: str | None = None
    message: str
    clock_skew_seconds: float | None = None


class TestnetProbeStatus(BaseModel):
    environment: str = "india_testnet"
    public_ok: bool = False
    symbol: str = "BTCUSD"
    observed_mark_price: float | None = None
    eth_mark_price: float | None = None
    checked_at_utc: datetime | None = None
    error: str | None = None
    auth_status: AuthCheckStatus | None = None
    reference_gate_check: dict[str, Any] | None = None


class CandleBar(BaseModel):
    timestamp: int
    time_utc: datetime
    open: float = Field(gt=0)
    high: float = Field(gt=0)
    low: float = Field(gt=0)
    close: float = Field(gt=0)
    volume: float | None = None


class HistoricalSeries(BaseModel):
    event_id: str
    title: str
    symbol_btc: str
    symbol_eth: str
    price_type: str  # "mark_price" or "traded_close"
    resolution: str
    resolution_seconds: int
    start_utc: datetime
    end_utc: datetime
    fetched_at_utc: datetime
    expected_bars: int
    actual_bars: int
    gaps_detected: int
    checksum_sha256: str
    source_endpoint: str
    bars_btc: list[CandleBar]
    bars_eth: list[CandleBar]
    is_fallback: bool = False
    fallback_reason: str | None = None


class StressDaySummary(BaseModel):
    day_utc: str
    window_start_utc: datetime
    window_end_utc: datetime
    btc_2h_return: float
    eth_2h_return: float
    btc_start_close: float
    btc_end_close: float
    eth_start_close: float
    eth_end_close: float


def normalize_delta_timestamp(raw_ts: Any, now_utc: datetime | None = None) -> tuple[datetime | None, str | None]:
    """Parse Delta numeric timestamp (microseconds, milliseconds, or seconds) with plausibility checks.

    Returns (utc_datetime, error_reason).
    """
    if raw_ts is None:
        return None, "missing_timestamp"
    try:
        val = float(raw_ts)
    except (TypeError, ValueError):
        return None, "invalid_timestamp_type"

    if val <= 0:
        return None, "nonpositive_timestamp"

    # Microseconds ~ 1.7e15, milliseconds ~ 1.7e12, seconds ~ 1.7e9
    if val >= 1e14:
        seconds = val / 1_000_000.0
    elif val >= 1e11:
        seconds = val / 1_000.0
    elif val >= 1e8:
        seconds = val
    else:
        return None, "implausible_timestamp_scale"

    try:
        dt = datetime.fromtimestamp(seconds, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None, "timestamp_out_of_range"

    ref_now = now_utc or datetime.now(timezone.utc)
    min_plausible = datetime(2020, 1, 1, tzinfo=timezone.utc)
    if dt < min_plausible:
        return None, "timestamp_too_old"
    if (dt - ref_now).total_seconds() > 15.0:
        return None, "timestamp_in_future"

    return dt, None


def parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        cleaned = raw.strip()
        if cleaned.endswith("Z"):
            cleaned = cleaned[:-1] + "+00:00"
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def safe_positive_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        f = float(val)
        if f > 0 and f == f and abs(f) != float("inf"):
            return f
        return None
    except (TypeError, ValueError):
        return None


def safe_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        f = float(val)
        if f == f and abs(f) != float("inf"):
            return f
        return None
    except (TypeError, ValueError):
        return None
