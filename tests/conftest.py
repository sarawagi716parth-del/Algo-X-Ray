"""Independent small test fixtures for Algo X-Ray (never used as default app backend)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.delta.models import (
    CandleBar,
    ContractKind,
    FeedMode,
    HistoricalSeries,
    MarketSnapshot,
    NormalizedProduct,
    NormalizedQuote,
    StressDaySummary,
)
from backend.engine.pricing import SECONDS_PER_YEAR, black76_value


def make_fixture_snapshot(
    btc_fwd: float = 50000.0,
    eth_fwd: float = 2000.0,
    btc_iv: float = 0.60,
    eth_iv: float = 0.70,
    now_utc: datetime | None = None,
    is_stale: bool = False,
) -> MarketSnapshot:
    now = now_utc or datetime.now(timezone.utc)
    exp = now + timedelta(days=4)
    t_y = (exp - now).total_seconds() / SECONDS_PER_YEAR

    products: dict[str, NormalizedProduct] = {
        "BTCUSD": NormalizedProduct(
            product_id=27,
            symbol="BTCUSD",
            underlying="BTC",
            contract_type=ContractKind.PERPETUAL,
            contract_value=0.001,
            contract_unit_currency="BTC",
            quoting_asset="USD",
            settling_asset="USD",
            tick_size=0.5,
        ),
        "ETHUSD": NormalizedProduct(
            product_id=3136,
            symbol="ETHUSD",
            underlying="ETH",
            contract_type=ContractKind.PERPETUAL,
            contract_value=0.01,
            contract_unit_currency="ETH",
            quoting_asset="USD",
            settling_asset="USD",
            tick_size=0.05,
        ),
    }

    perpetuals = {
        "BTCUSD": NormalizedQuote(
            symbol="BTCUSD",
            product_id=27,
            underlying="BTC",
            contract_type=ContractKind.PERPETUAL,
            mark_price=btc_fwd,
            spot_price=btc_fwd,
            contract_value=0.001,
            tick_size=0.5,
            exchange_time_utc=now,
            received_at_utc=now,
        ),
        "ETHUSD": NormalizedQuote(
            symbol="ETHUSD",
            product_id=3136,
            underlying="ETH",
            contract_type=ContractKind.PERPETUAL,
            mark_price=eth_fwd,
            spot_price=eth_fwd,
            contract_value=0.01,
            tick_size=0.05,
            exchange_time_utc=now,
            received_at_utc=now,
        ),
    }

    options: dict[str, NormalizedQuote] = {}
    pid = 10000
    for asset, fwd, cval, iv, strikes in [
        ("BTC", btc_fwd, 0.001, btc_iv, [round(btc_fwd * m, -2) for m in (0.94, 0.96, 0.98, 1.0, 1.02, 1.04, 1.06)]),
        ("ETH", eth_fwd, 0.01, eth_iv, [round(eth_fwd * m, -1) for m in (0.94, 0.97, 0.98, 1.0, 1.03, 1.06)]),
    ]:
        for k in strikes:
            for kind, prefix in [(ContractKind.CALL, "C"), (ContractKind.PUT, "P")]:
                pid += 1
                sym = f"{prefix}-{asset}-{int(k)}-FIX"
                is_call = kind == ContractKind.CALL
                mark = max(1.0, black76_value(fwd, k, t_y, iv, is_call))
                products[sym] = NormalizedProduct(
                    product_id=pid,
                    symbol=sym,
                    underlying=asset,
                    contract_type=kind,
                    contract_value=cval,
                    contract_unit_currency=asset,
                    quoting_asset="USD",
                    settling_asset="USD",
                    tick_size=0.1,
                    strike_price=float(k),
                    settlement_time_utc=exp,
                )
                options[sym] = NormalizedQuote(
                    symbol=sym,
                    product_id=pid,
                    underlying=asset,
                    contract_type=kind,
                    mark_price=mark,
                    spot_price=fwd,
                    strike_price=float(k),
                    contract_value=cval,
                    tick_size=0.1,
                    mark_iv=iv,
                    settlement_time_utc=exp,
                    exchange_time_utc=now,
                    received_at_utc=now,
                )

    return MarketSnapshot(
        snapshot_id=f"snap_fix_{int(btc_fwd)}_{int(eth_fwd)}_{int(btc_iv*100)}",
        as_of_utc=now,
        received_at_utc=now,
        feed_mode=FeedMode.STALE if is_stale else FeedMode.LIVE_REST,
        source_label="unit-fixture",
        perpetuals=perpetuals,
        options=options,
        products=products,
        max_quote_age_seconds=25.0 if is_stale else 1.0,
        cross_leg_skew_seconds=0.5,
        is_stale=is_stale,
        stale_reasons=["fixture_stale"] if is_stale else [],
    )


def make_fixture_crash_series(event_id: str = "india-2025-10-10-2000utc") -> HistoricalSeries:
    start = datetime(2025, 10, 10, 20, 0, tzinfo=timezone.utc)
    bars_btc: list[CandleBar] = []
    bars_eth: list[CandleBar] = []
    for i in range(61):
        t = start + timedelta(minutes=i)
        ts = int(t.timestamp())
        # Drop 12% BTC, 15% ETH over 60 minutes with a partial bounce at the end
        frac = min(1.0, i / 40.0) if i <= 40 else (1.0 - 0.15 * ((i - 40) / 20.0))
        b_px = 100000.0 * (1.0 - 0.12 * frac)
        e_px = 4000.0 * (1.0 - 0.15 * frac)
        bars_btc.append(CandleBar(timestamp=ts, time_utc=t, open=b_px, high=b_px * 1.001, low=b_px * 0.999, close=b_px))
        bars_eth.append(CandleBar(timestamp=ts, time_utc=t, open=e_px, high=e_px * 1.001, low=e_px * 0.999, close=e_px))
    return HistoricalSeries(
        event_id=event_id,
        title="Fixture Crash Series",
        symbol_btc="MARK:BTCUSD",
        symbol_eth="MARK:ETHUSD",
        price_type="mark_price",
        resolution="1m",
        resolution_seconds=60,
        start_utc=start,
        end_utc=start + timedelta(minutes=60),
        fetched_at_utc=datetime.now(timezone.utc),
        expected_bars=61,
        actual_bars=61,
        gaps_detected=0,
        checksum_sha256="fixture_sha256",
        source_endpoint="fixture://local",
        bars_btc=bars_btc,
        bars_eth=bars_eth,
    )


def make_fixture_stress_days(n_days: int = 10) -> list[StressDaySummary]:
    base = datetime(2025, 11, 1, 10, 0, tzinfo=timezone.utc)
    days: list[StressDaySummary] = []
    for i in range(n_days):
        ws = base + timedelta(days=i)
        we = ws + timedelta(hours=2)
        b_ret = -0.04 - 0.008 * i
        e_ret = -0.05 - 0.01 * i
        days.append(
            StressDaySummary(
                day_utc=ws.strftime("%Y-%m-%d"),
                window_start_utc=ws,
                window_end_utc=we,
                btc_2h_return=b_ret,
                eth_2h_return=e_ret,
                btc_start_close=50000.0,
                btc_end_close=50000.0 * (1.0 + b_ret),
                eth_start_close=2000.0,
                eth_end_close=2000.0 * (1.0 + e_ret),
            )
        )
    return days


def make_fixture_hourly_bars(n: int = 120) -> tuple[list[CandleBar], list[CandleBar]]:
    """Shared deterministic hourly BTC/ETH fixture bars for ES99, ML, and browser E2E tests."""
    t0 = datetime(2026, 9, 1, 0, 0, tzinfo=timezone.utc)
    btc: list[CandleBar] = []
    eth: list[CandleBar] = []
    b_px, e_px = 50000.0, 2000.0
    for i in range(n):
        t = t0 + timedelta(hours=i)
        ts = int(t.timestamp())
        b_px = b_px * (1.0 + (0.006 if i % 3 == 0 else -0.004))
        e_px = e_px * (1.0 + (0.008 if i % 4 == 0 else -0.005))
        btc.append(CandleBar(timestamp=ts, time_utc=t, open=b_px, high=b_px * 1.01, low=b_px * 0.99, close=b_px))
        eth.append(CandleBar(timestamp=ts, time_utc=t, open=e_px, high=e_px * 1.01, low=e_px * 0.99, close=e_px))
    return btc, eth


@pytest.fixture
def fixture_snapshot() -> MarketSnapshot:
    return make_fixture_snapshot()


@pytest.fixture
def fixture_crash() -> HistoricalSeries:
    return make_fixture_crash_series()


@pytest.fixture
def fixture_stress_days() -> list[StressDaySummary]:
    return make_fixture_stress_days()
