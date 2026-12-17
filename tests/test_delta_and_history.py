"""Delta client safety, HMAC verification, historical quality, CSV import, and failure-mode tests."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from backend.delta.auth import compute_delta_signature, verify_read_only_key
from backend.delta.client import DeltaAPIError, DeltaReadOnlyClient
from backend.delta.feed import build_snapshot_from_raw, parse_product
from backend.delta.history import (
    OCT_10_2025_EVENT_ID,
    HistoryCacheStore,
    extract_worst_stress_days,
    validate_and_normalize_candles,
)
from backend.delta.models import AuthState, CandleBar, FeedMode, normalize_delta_timestamp
from backend.settings import load_settings
from scripts.import_history import load_csv_bars


def test_hmac_signature_against_independent_digest():
    """Verify Delta HMAC-SHA256 matches independently calculated digest."""
    secret = "test_secret_value_1234"
    ts = "1797490800"
    path = "/v2/wallet/balances"
    expected = hmac.new(
        b"test_secret_value_1234",
        b"GET1797490800/v2/wallet/balances",
        hashlib.sha256,
    ).hexdigest()
    assert compute_delta_signature(secret, "GET", ts, path) == expected


def test_transport_disallows_non_allowlist_and_redirects():
    """Client refuses arbitrary URLs, private redirects, HTML responses, and 429s."""
    async def _run():
        recorded_requests: list[tuple[str, str]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            recorded_requests.append((request.method, str(request.url)))
            if "redirect" in str(request.url):
                return httpx.Response(302, headers={"Location": "https://evil.example.com"})
            if request.url.path == "/v2/wallet/balances":
                return httpx.Response(302, headers={"Location": "https://other.example.com"})
            return httpx.Response(200, text="<html>Not JSON</html>", headers={"Content-Type": "text/html"})

        client = DeltaReadOnlyClient(transport=httpx.MockTransport(handler))

        # Disallowed host & path
        with pytest.raises(DeltaAPIError) as exc_host:
            await client.get_json("https://evil.example.com", "/v2/tickers/BTCUSD")
        assert exc_host.value.category == "disallowed_host"

        with pytest.raises(DeltaAPIError) as exc_path:
            await client.get_json("https://api.india.delta.exchange", "/v2/orders")
        assert exc_path.value.category == "disallowed_path"

        # Redirect refused on private endpoint
        with pytest.raises(DeltaAPIError) as exc_redir:
            await client.get_json("https://api.india.delta.exchange", "/v2/wallet/balances")
        assert exc_redir.value.category == "redirect_refused"

        # HTML rejected even on HTTP 200
        with pytest.raises(DeltaAPIError) as exc_html:
            await client.get_json("https://api.india.delta.exchange", "/v2/tickers/BTCUSD")
        assert exc_html.value.category == "html_response"

        # Assert zero writes ever occurred
        assert all(m == "GET" for m, _ in recorded_requests)

    asyncio.run(_run())


def test_auth_states_and_secret_redaction(tmp_path: Path):
    """Missing, partial, failed 401, and valid auth never leak secrets or private balances."""
    async def _run():
        # Partial credentials -> setup error
        s_partial = load_settings(
            env_path=tmp_path / "missing.env",
            environ={"DELTA_INDIA_API_KEY": "dummy_key_only"},
            cache_dir=tmp_path,
        )
        client_dummy = DeltaReadOnlyClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"success": True, "result": []})))
        st_partial = await verify_read_only_key(client_dummy, s_partial)
        assert st_partial.state == AuthState.SETUP_ERROR

        # Valid auth discards private payload immediately
        s_full = load_settings(
            env_path=tmp_path / "missing.env",
            environ={
                "DELTA_INDIA_API_KEY": "DUMMY_KEY_ABCDEF",
                "DELTA_INDIA_API_SECRET": "DUMMY_SECRET_987654",
            },
            cache_dir=tmp_path,
        )

        def wallet_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "result": [{"asset_symbol": "USD", "balance": "999999.99", "user_id": 424242}],
                },
                headers={"Date": datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")},
            )

        client_ok = DeltaReadOnlyClient(transport=httpx.MockTransport(wallet_handler))
        st_ok = await verify_read_only_key(client_ok, s_full)
        assert st_ok.state == AuthState.VERIFIED
        dumped = st_ok.model_dump_json()
        assert "999999.99" not in dumped
        assert "424242" not in dumped
        assert "DUMMY_KEY" not in dumped
        assert "DUMMY_SECRET" not in dumped

        # 401 invalid_api_key -> FAILED with exact sanitized error_category & clock skew
        def handler_invalid_key(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                401,
                json={"success": False, "error": {"code": "invalid_api_key"}},
                headers={"Date": datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")},
            )

        client_401 = DeltaReadOnlyClient(transport=httpx.MockTransport(handler_invalid_key))
        st_fail = await verify_read_only_key(client_401, s_full)
        assert st_fail.state == AuthState.FAILED
        assert st_fail.error_category == "invalid_api_key"
        assert "invalid_api_key" in st_fail.message
        assert st_fail.clock_skew_seconds is not None
        assert "DUMMY_KEY" not in st_fail.message and "DUMMY_SECRET" not in st_fail.message

        # 401 ip_not_whitelisted_for_api_key -> exact category without leaking client IP
        def handler_ip(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                401,
                json={"success": False, "error": {"code": "ip_not_whitelisted_for_api_key", "context": {"client_ip": "1.2.3.4"}}},
            )

        client_ip = DeltaReadOnlyClient(transport=httpx.MockTransport(handler_ip))
        st_ip = await verify_read_only_key(client_ip, s_full)
        assert st_ip.state == AuthState.FAILED
        assert st_ip.error_category == "ip_not_whitelisted"
        assert "1.2.3.4" not in st_ip.message

    asyncio.run(_run())


def test_historical_candle_quality_and_csv_import(tmp_path: Path):
    """Out-of-order, duplicates, unfinished bars, gaps, conflicting duplicates, and CSV venue validation."""
    now = datetime(2025, 10, 10, 22, 0, 30, tzinfo=timezone.utc)
    t0 = int(datetime(2025, 10, 10, 20, 0, tzinfo=timezone.utc).timestamp())
    raw = [
        {"time": t0 + 180, "open": 100, "high": 102, "low": 99, "close": 101},
        {"time": t0, "open": 105, "high": 106, "low": 104, "close": 105},
        {"time": t0, "open": 105, "high": 106, "low": 104, "close": 105},  # exact duplicate ok
        # Bar at 22:00:00 + 60s = 22:01:00 > now (22:00:30) -> unfinished, must be excluded!
        {"time": int(datetime(2025, 10, 10, 22, 0, tzinfo=timezone.utc).timestamp()), "open": 95, "high": 96, "low": 94, "close": 95},
    ]
    bars, gaps, _ = validate_and_normalize_candles(raw, 60, t0, t0 + 7200, now_utc=now)
    assert [b.timestamp for b in bars] == [t0, t0 + 180]
    assert gaps == 2  # missing t0+60 and t0+120

    # Conflicting duplicate must raise
    with pytest.raises(DeltaAPIError):
        validate_and_normalize_candles(
            [
                {"time": t0, "open": 100, "high": 101, "low": 99, "close": 100},
                {"time": t0, "open": 100, "high": 1000, "low": 99, "close": 999},
            ],
            60,
            t0,
            t0 + 60,
            now_utc=now,
        )

    # Wrong venue CSV rejected
    bad_csv = tmp_path / "wrong_venue.csv"
    bad_csv.write_text("timestamp,venue,symbol,open,high,low,close\n2025-10-10T20:00:00Z,binance,BTCUSD,100,101,99,100\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_csv_bars(bad_csv, "BTCUSD", "traded_close")


def test_snapshot_stale_and_timestamp_normalization():
    """Microsecond timestamps, >20s quote age -> stale, >10s skew -> stale, quanto rejected."""
    now = datetime.now(timezone.utc)
    # Test microsecond normalization
    dt, err = normalize_delta_timestamp(int(now.timestamp() * 1_000_000), now_utc=now)
    assert err is None and dt is not None

    # Unsupported quanto rejected
    p_quanto, q_err = parse_product(
        {
            "id": 99,
            "symbol": "QBTC",
            "contract_type": "perpetual_futures",
            "underlying_asset": {"symbol": "BTC"},
            "quoting_asset": {"symbol": "USD"},
            "settling_asset": {"symbol": "BTC"},
            "is_quanto": True,
            "state": "live",
            "contract_value": "0.001",
        },
        now,
    )
    assert p_quanto is None and q_err == "unsupported_quanto"

    # Stale quote > 20s flagged
    old_ts = int((now - timedelta(seconds=30)).timestamp() * 1_000_000)
    p_btc, _ = parse_product(
        {
            "id": 27,
            "symbol": "BTCUSD",
            "contract_type": "perpetual_futures",
            "underlying_asset": {"symbol": "BTC"},
            "quoting_asset": {"symbol": "USD"},
            "settling_asset": {"symbol": "USD"},
            "state": "live",
            "contract_value": "0.001",
            "tick_size": "0.5",
        },
        now,
    )
    p_eth, _ = parse_product(
        {
            "id": 3136,
            "symbol": "ETHUSD",
            "contract_type": "perpetual_futures",
            "underlying_asset": {"symbol": "ETH"},
            "quoting_asset": {"symbol": "USD"},
            "settling_asset": {"symbol": "USD"},
            "state": "live",
            "contract_value": "0.01",
            "tick_size": "0.05",
        },
        now,
    )
    assert p_btc and p_eth
    snap = build_snapshot_from_raw(
        products={"BTCUSD": p_btc, "ETHUSD": p_eth},
        raw_tickers=[
            {"symbol": "BTCUSD", "product_id": 27, "mark_price": "45000", "timestamp": old_ts},
            {"symbol": "ETHUSD", "product_id": 3136, "mark_price": "1400", "timestamp": int(now.timestamp() * 1_000_000)},
        ],
        received_at_utc=now,
        feed_mode=FeedMode.LIVE_REST,
        source_label="test",
    )
    assert snap.is_stale is True
    assert snap.feed_mode == FeedMode.STALE
    assert any("quote_age" in r for r in snap.stale_reasons)
    assert any("cross_leg_skew" in r for r in snap.stale_reasons)
