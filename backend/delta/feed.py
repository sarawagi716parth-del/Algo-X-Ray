"""Public Delta Exchange India market feed, product catalog, WS stream, and testnet probe."""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
from datetime import datetime, timezone
from typing import Any

import websockets

from backend.delta.auth import verify_read_only_key
from backend.delta.client import DeltaAPIError, DeltaReadOnlyClient
from backend.delta.models import (
    ContractKind,
    FeedMode,
    MarketSnapshot,
    NormalizedProduct,
    NormalizedQuote,
    TestnetProbeStatus,
    normalize_delta_timestamp,
    parse_iso_utc,
    safe_float,
    safe_positive_float,
)
from backend.settings import DELTA_INDIA_BASE_URL, DELTA_TESTNET_BASE_URL, DELTA_INDIA_WS_URL, Settings

DEFAULT_MAX_QUOTE_AGE_SECONDS = 20.0
DEFAULT_MAX_CROSS_LEG_SKEW_SECONDS = 10.0


def parse_product(raw: dict[str, Any], now_utc: datetime) -> tuple[NormalizedProduct | None, str | None]:
    """Validate and normalize a raw /v2/products entry."""
    symbol = str(raw.get("symbol") or "").strip()
    pid = raw.get("id")
    if not symbol or not isinstance(pid, int):
        return None, "missing_symbol_or_id"

    ctype_raw = str(raw.get("contract_type") or "")
    try:
        ctype = ContractKind(ctype_raw)
    except ValueError:
        return None, f"unsupported_contract_type:{ctype_raw}"

    underlying_obj = raw.get("underlying_asset") or {}
    underlying = str(underlying_obj.get("symbol") or raw.get("contract_unit_currency") or "").upper()
    if underlying not in ("BTC", "ETH"):
        return None, f"non_btc_eth:{underlying}"

    quoting_obj = raw.get("quoting_asset") or {}
    quoting = str(quoting_obj.get("symbol") or "").upper()
    settling_obj = raw.get("settling_asset") or {}
    settling = str(settling_obj.get("symbol") or "").upper()
    if quoting != "USD":
        return None, f"unsupported_quoting_asset:{quoting}"

    if bool(raw.get("is_quanto", False)):
        return None, "unsupported_quanto"

    state = str(raw.get("state") or "")
    trading_status = str(raw.get("trading_status") or raw.get("product_trading_status") or "operational")
    if state != "live":
        return None, f"not_live:{state}"

    cval = safe_positive_float(raw.get("contract_value"))
    if cval is None:
        return None, "missing_contract_value"

    tick_size = safe_positive_float(raw.get("tick_size")) or 0.1
    settlement_utc = parse_iso_utc(raw.get("settlement_time"))
    strike = safe_positive_float(raw.get("strike_price"))

    if ctype in (ContractKind.CALL, ContractKind.PUT):
        if settlement_utc is None or settlement_utc <= now_utc:
            return None, "expired_or_missing_settlement"
        if strike is None:
            return None, "missing_strike"
    else:
        if symbol not in ("BTCUSD", "ETHUSD"):
            return None, f"non_reference_perp:{symbol}"

    return (
        NormalizedProduct(
            product_id=pid,
            symbol=symbol,
            underlying=underlying,
            contract_type=ctype,
            contract_value=cval,
            contract_unit_currency=str(raw.get("contract_unit_currency") or underlying),
            quoting_asset=quoting,
            settling_asset=settling or quoting,
            tick_size=tick_size,
            strike_price=strike,
            settlement_time_utc=settlement_utc,
            trading_status=trading_status,
            state=state,
            is_quanto=False,
        ),
        None,
    )


def parse_ticker_quote(
    raw: dict[str, Any],
    products: dict[str, NormalizedProduct],
    received_at_utc: datetime,
    expected_symbol: str | None = None,
) -> tuple[NormalizedQuote | None, str | None]:
    """Validate and normalize a raw /v2/tickers item against product metadata."""
    symbol = str(raw.get("symbol") or expected_symbol or "").strip()
    if not symbol:
        return None, "missing_symbol"

    prod = products.get(symbol)
    if prod is None:
        return None, f"unknown_or_filtered_product:{symbol}"

    pid = raw.get("product_id")
    if isinstance(pid, int) and pid != prod.product_id:
        return None, f"product_id_mismatch:{symbol}"

    mark_price = safe_positive_float(raw.get("mark_price"))
    if mark_price is None:
        return None, f"nonpositive_mark:{symbol}"

    cval = safe_positive_float(raw.get("contract_value")) or prod.contract_value
    if abs(cval - prod.contract_value) > 1e-12:
        return None, f"contract_value_mismatch:{symbol}"

    trading_status = str(raw.get("product_trading_status") or prod.trading_status or "operational")
    if trading_status != "operational":
        return None, f"not_operational:{symbol}:{trading_status}"

    if prod.contract_type in (ContractKind.CALL, ContractKind.PUT):
        if prod.settlement_time_utc is not None and prod.settlement_time_utc <= received_at_utc:
            return None, f"expired_option:{symbol}"

    ex_dt, ts_err = normalize_delta_timestamp(raw.get("timestamp"), now_utc=received_at_utc)
    ts_source = "exchange_timestamp"
    if ex_dt is None:
        ts_source = f"receipt_fallback({ts_err})"

    quotes_obj = raw.get("quotes") if isinstance(raw.get("quotes"), dict) else {}
    greeks_obj = raw.get("greeks") if isinstance(raw.get("greeks"), dict) else {}

    mark_iv = safe_positive_float(quotes_obj.get("mark_iv")) or safe_positive_float(raw.get("mark_vol"))
    bid_iv = safe_positive_float(quotes_obj.get("bid_iv"))
    ask_iv = safe_positive_float(quotes_obj.get("ask_iv"))

    # Guard against percentage-encoded IV (e.g. 65 instead of 0.65)
    if mark_iv is not None and mark_iv > 5.0:
        return None, f"implausible_iv_unit:{symbol}:{mark_iv}"

    return (
        NormalizedQuote(
            symbol=symbol,
            product_id=prod.product_id,
            underlying=prod.underlying,
            contract_type=prod.contract_type,
            mark_price=mark_price,
            spot_price=safe_positive_float(raw.get("spot_price")),
            strike_price=prod.strike_price or safe_positive_float(raw.get("strike_price")),
            contract_value=cval,
            tick_size=prod.tick_size,
            mark_iv=mark_iv,
            bid_iv=bid_iv,
            ask_iv=ask_iv,
            best_bid=safe_positive_float(quotes_obj.get("best_bid")),
            best_ask=safe_positive_float(quotes_obj.get("best_ask")),
            delta=safe_float(greeks_obj.get("delta")),
            gamma=safe_float(greeks_obj.get("gamma")),
            vega=safe_float(greeks_obj.get("vega")),
            theta=safe_float(greeks_obj.get("theta")),
            settlement_time_utc=prod.settlement_time_utc,
            exchange_time_utc=ex_dt,
            received_at_utc=received_at_utc,
            timestamp_source=ts_source,
            trading_status=trading_status,
        ),
        None,
    )


def build_snapshot_from_raw(
    products: dict[str, NormalizedProduct],
    raw_tickers: list[dict[str, Any]],
    received_at_utc: datetime,
    feed_mode: FeedMode,
    source_label: str,
    max_quote_age_s: float = DEFAULT_MAX_QUOTE_AGE_SECONDS,
    max_skew_s: float = DEFAULT_MAX_CROSS_LEG_SKEW_SECONDS,
    frozen_suspected: bool = False,
) -> MarketSnapshot:
    """Construct an immutable validated MarketSnapshot from normalized products and ticker dicts."""
    perpetuals: dict[str, NormalizedQuote] = {}
    options: dict[str, NormalizedQuote] = {}
    warnings: list[str] = []
    seen_symbols: dict[str, float] = {}

    for item in raw_tickers:
        if not isinstance(item, dict):
            continue
        sym = str(item.get("symbol") or "").strip()
        quote, err = parse_ticker_quote(item, products, received_at_utc)
        if err is not None or quote is None:
            if err and not err.startswith("unknown_or_filtered_product"):
                warnings.append(err)
            continue

        if sym in seen_symbols:
            if abs(seen_symbols[sym] - quote.mark_price) > 1e-9:
                warnings.append(f"duplicate_price_mismatch:{sym}")
                continue
        seen_symbols[sym] = quote.mark_price

        if quote.contract_type == ContractKind.PERPETUAL:
            perpetuals[sym] = quote
        else:
            options[sym] = quote

    all_quotes = list(perpetuals.values()) + list(options.values())
    ex_times = [q.exchange_time_utc for q in all_quotes if q.exchange_time_utc is not None]
    if ex_times:
        oldest_ts = min(ex_times)
        newest_ts = max(ex_times)
        as_of_utc = newest_ts
        max_age = max(0.0, (received_at_utc - oldest_ts).total_seconds())
        skew = max(0.0, (newest_ts - oldest_ts).total_seconds())
    else:
        as_of_utc = received_at_utc
        max_age = 0.0
        skew = 0.0
        warnings.append("no_exchange_timestamps_using_receipt_time")

    stale_reasons: list[str] = []
    if max_age > max_quote_age_s:
        stale_reasons.append(f"quote_age_{max_age:.1f}s_exceeds_{max_quote_age_s:.0f}s")
    if skew > max_skew_s:
        stale_reasons.append(f"cross_leg_skew_{skew:.1f}s_exceeds_{max_skew_s:.0f}s")
    if frozen_suspected:
        stale_reasons.append("exchange_feed_timestamps_frozen")
    if "BTCUSD" not in perpetuals or "ETHUSD" not in perpetuals:
        stale_reasons.append("missing_primary_perpetual_mark")

    is_stale = bool(stale_reasons)
    effective_mode = FeedMode.STALE if (is_stale and feed_mode in (FeedMode.LIVE_REST, FeedMode.LIVE_WS)) else feed_mode

    digest_payload = json.dumps(
        {
            "as_of": as_of_utc.isoformat(),
            "perps": {k: v.mark_price for k, v in sorted(perpetuals.items())},
            "opts_count": len(options),
        },
        sort_keys=True,
    )
    snap_id = "snap_" + hashlib.sha256(digest_payload.encode("utf-8")).hexdigest()[:16]

    return MarketSnapshot(
        snapshot_id=snap_id,
        as_of_utc=as_of_utc,
        received_at_utc=received_at_utc,
        feed_mode=effective_mode,
        source_label=source_label,
        perpetuals=perpetuals,
        options=options,
        products=products,
        max_quote_age_seconds=round(max_age, 2),
        cross_leg_skew_seconds=round(skew, 2),
        is_stale=is_stale,
        frozen_suspected=frozen_suspected,
        validation_warnings=warnings[:30],
        stale_reasons=stale_reasons,
    )


class MarketFeedCollector:
    """Single shared collector maintaining validated Delta India production quotes & WS overlay."""

    def __init__(self, settings: Settings, client: DeltaReadOnlyClient | None = None) -> None:
        self.settings = settings
        self.client = client or DeltaReadOnlyClient()
        self.products: dict[str, NormalizedProduct] = {}
        self.products_fetched_at: datetime | None = None
        self.latest_snapshot: MarketSnapshot | None = None
        self.ws_connected: bool = False
        self.ws_last_message_utc: datetime | None = None
        self.ws_error: str | None = None
        self.last_error: str | None = None
        self._ws_quotes: dict[str, dict[str, Any]] = {}
        self._last_exchange_fingerprint: tuple[Any, ...] | None = None
        self._unchanged_since: datetime | None = None
        self._lock = asyncio.Lock()

    def _needs_product_refresh(self, now_utc: datetime) -> bool:
        if not self.products or self.products_fetched_at is None:
            return True
        if (now_utc - self.products_fetched_at).total_seconds() > 300:
            return True
        # Refresh on contract rollover if any cached option expired
        for prod in self.products.values():
            if prod.settlement_time_utc is not None and prod.settlement_time_utc <= now_utc:
                return True
        return False

    async def refresh_products(self) -> dict[str, NormalizedProduct]:
        """Fetch paginated live BTC/ETH linear perpetuals and options from Delta India."""
        now_utc = datetime.now(timezone.utc)
        collected: dict[str, NormalizedProduct] = {}
        after_cursor: str | None = None
        seen_cursors: set[str] = set()

        for _ in range(20):  # hard bound on pages
            params: dict[str, Any] = {
                "contract_types": "perpetual_futures,call_options,put_options",
                "states": "live",
                "page_size": 200,
            }
            if after_cursor:
                params["after"] = after_cursor
            payload, _ = await self.client.get_json(DELTA_INDIA_BASE_URL, "/v2/products", params=params)
            for item in payload.get("result", []):
                if not isinstance(item, dict):
                    continue
                prod, _ = parse_product(item, now_utc)
                if prod is not None:
                    collected[prod.symbol] = prod

            meta = payload.get("meta") or {}
            next_after = meta.get("after") if isinstance(meta, dict) else None
            if not next_after or next_after in seen_cursors:
                break
            seen_cursors.add(str(next_after))
            after_cursor = str(next_after)

        if "BTCUSD" not in collected or "ETHUSD" not in collected:
            raise DeltaAPIError("missing_core_products", "BTCUSD or ETHUSD missing from /v2/products")

        self.products = collected
        self.products_fetched_at = now_utc
        return collected

    async def refresh_once(self) -> MarketSnapshot:
        """Fetch fresh REST quotes (and merge valid fresher WS updates if active)."""
        async with self._lock:
            now_utc = datetime.now(timezone.utc)
            if self._needs_product_refresh(now_utc):
                await self.refresh_products()

            btc_task = self.client.get_json(DELTA_INDIA_BASE_URL, "/v2/tickers/BTCUSD")
            eth_task = self.client.get_json(DELTA_INDIA_BASE_URL, "/v2/tickers/ETHUSD")
            btc_opt_task = self.client.get_json(
                DELTA_INDIA_BASE_URL,
                "/v2/tickers",
                params={"contract_types": "call_options,put_options", "underlying_asset_symbols": "BTC"},
            )
            eth_opt_task = self.client.get_json(
                DELTA_INDIA_BASE_URL,
                "/v2/tickers",
                params={"contract_types": "call_options,put_options", "underlying_asset_symbols": "ETH"},
            )

            btc_res, eth_res, btc_opts_res, eth_opts_res = await asyncio.gather(
                btc_task, eth_task, btc_opt_task, eth_opt_task
            )

            received_at = datetime.now(timezone.utc)
            raw_list: list[dict[str, Any]] = [
                btc_res[0]["result"],
                eth_res[0]["result"],
                *btc_opts_res[0]["result"],
                *eth_opts_res[0]["result"],
            ]

            # Overlay WS updates if newer exchange timestamp
            by_sym: dict[str, dict[str, Any]] = {}
            for item in raw_list:
                if isinstance(item, dict) and item.get("symbol"):
                    by_sym[str(item["symbol"])] = item

            used_ws = False
            if self.ws_connected and self._ws_quotes:
                for sym, ws_item in list(self._ws_quotes.items()):
                    rest_item = by_sym.get(sym)
                    ws_ts = ws_item.get("timestamp") or 0
                    rest_ts = (rest_item or {}).get("timestamp") or 0
                    if rest_item is not None and ws_ts > rest_ts:
                        merged = dict(rest_item)
                        merged.update({k: v for k, v in ws_item.items() if v is not None})
                        by_sym[sym] = merged
                        used_ws = True

            # Frozen feed detection across consecutive polls
            btc_r = by_sym.get("BTCUSD", {})
            eth_r = by_sym.get("ETHUSD", {})
            fp = (
                btc_r.get("timestamp"),
                btc_r.get("mark_price"),
                eth_r.get("timestamp"),
                eth_r.get("mark_price"),
            )
            frozen_suspected = False
            if self._last_exchange_fingerprint == fp:
                if self._unchanged_since is None:
                    self._unchanged_since = received_at
                elif (received_at - self._unchanged_since).total_seconds() > 35.0:
                    frozen_suspected = True
            else:
                self._last_exchange_fingerprint = fp
                self._unchanged_since = None

            mode = FeedMode.LIVE_WS if used_ws else FeedMode.LIVE_REST
            source_label = (
                "Delta India REST + Public WebSocket"
                if used_ws
                else "Delta India REST (/v2/tickers)"
            )
            snap = build_snapshot_from_raw(
                products=self.products,
                raw_tickers=list(by_sym.values()),
                received_at_utc=received_at,
                feed_mode=mode,
                source_label=source_label,
                frozen_suspected=frozen_suspected,
            )
            self.latest_snapshot = snap
            self.last_error = None
            return snap

    async def run_rest_loop(self, stop_event: asyncio.Event, interval_seconds: float = 5.0) -> None:
        while not stop_event.is_set():
            try:
                await self.refresh_once()
            except Exception as exc:
                self.last_error = self.settings.redact_text(str(exc))
                if self.latest_snapshot is not None:
                    age = (datetime.now(timezone.utc) - self.latest_snapshot.received_at_utc).total_seconds()
                    if age > DEFAULT_MAX_QUOTE_AGE_SECONDS:
                        self.latest_snapshot = self.latest_snapshot.model_copy(
                            update={
                                "is_stale": True,
                                "feed_mode": FeedMode.STALE,
                                "stale_reasons": [f"rest_refresh_failed:{self.last_error}"],
                            }
                        )
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
            except asyncio.TimeoutError:
                pass

    async def run_ws_loop(self, stop_event: asyncio.Event) -> None:
        """Maintain public Delta India WebSocket stream for BTCUSD/ETHUSD mark updates with backoff."""
        backoff = 1.0
        while not stop_event.is_set():
            try:
                async with websockets.connect(
                    DELTA_INDIA_WS_URL,
                    ping_interval=20,
                    ping_timeout=10,
                    close_timeout=5,
                ) as ws:
                    self.ws_connected = True
                    self.ws_error = None
                    backoff = 1.0
                    sub_msg = {
                        "type": "subscribe",
                        "payload": {
                            "channels": [
                                {"name": "mark_price", "symbols": ["MARK:BTCUSD", "MARK:ETHUSD"]},
                            ]
                        },
                    }
                    await ws.send(json.dumps(sub_msg))
                    while not stop_event.is_set():
                        try:
                            raw_msg = await asyncio.wait_for(ws.recv(), timeout=25.0)
                        except asyncio.TimeoutError:
                            await ws.ping()
                            continue
                        data = json.loads(raw_msg)
                        if isinstance(data, dict) and data.get("type") == "mark_price" and data.get("sy"):
                            raw_sym = str(data["sy"])
                            sym = raw_sym.removeprefix("MARK:")
                            if sym in ("BTCUSD", "ETHUSD"):
                                self._ws_quotes[sym] = {
                                    "symbol": sym,
                                    "mark_price": data.get("p"),
                                    "timestamp": data.get("ts"),
                                }
                                self.ws_last_message_utc = datetime.now(timezone.utc)
            except Exception as exc:
                self.ws_connected = False
                self.ws_error = self.settings.redact_text(f"{type(exc).__name__}: {exc}")
                delay = min(30.0, backoff) + random.uniform(0.1, 0.5)
                backoff = min(30.0, backoff * 2.0)
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=delay)
                except asyncio.TimeoutError:
                    pass


async def probe_testnet(client: DeltaReadOnlyClient, settings: Settings) -> TestnetProbeStatus:
    """Run isolated read-only India testnet probe and evaluate a small testnet-only reference entry through the local gate."""
    checked_at = datetime.now(timezone.utc)
    auth_status = None
    if settings.testnet_key_status.configured or settings.testnet_key_status.partial:
        auth_status = await verify_read_only_key(client, settings, environment="india_testnet")

    try:
        btc_payload, _ = await client.get_json(DELTA_TESTNET_BASE_URL, "/v2/tickers/BTCUSD", max_retries=1)
        btc_raw = btc_payload.get("result") or {}
        btc_mark = safe_positive_float(btc_raw.get("mark_price"))
        if btc_mark is None:
            return TestnetProbeStatus(
                environment="india_testnet",
                public_ok=False,
                symbol="BTCUSD",
                checked_at_utc=checked_at,
                error="Missing mark_price on testnet BTCUSD",
                auth_status=auth_status,
            )

        # Build an isolated testnet-only MarketSnapshot (never merged with production)
        cval = safe_positive_float(btc_raw.get("contract_value")) or 0.001
        pid = int(btc_raw.get("product_id") or 27)
        ts_dt, _ = normalize_delta_timestamp(btc_raw.get("timestamp"), now_utc=checked_at)
        tn_prod = NormalizedProduct(
            product_id=pid,
            symbol="BTCUSD",
            underlying="BTC",
            contract_type=ContractKind.PERPETUAL,
            contract_value=cval,
            contract_unit_currency="BTC",
            quoting_asset="USD",
            settling_asset="USD",
            tick_size=safe_positive_float(btc_raw.get("tick_size")) or 0.5,
        )
        tn_quote = NormalizedQuote(
            symbol="BTCUSD",
            product_id=pid,
            underlying="BTC",
            contract_type=ContractKind.PERPETUAL,
            mark_price=btc_mark,
            spot_price=safe_positive_float(btc_raw.get("spot_price")),
            contract_value=cval,
            tick_size=tn_prod.tick_size,
            exchange_time_utc=ts_dt,
            received_at_utc=checked_at,
            timestamp_source="exchange_timestamp" if ts_dt else "receipt_fallback",
        )
        tn_snap = MarketSnapshot(
            snapshot_id=f"tn_snap_{int(checked_at.timestamp())}",
            as_of_utc=ts_dt or checked_at,
            received_at_utc=checked_at,
            feed_mode=FeedMode.LIVE_REST,
            source_label="Delta India Testnet (isolated)",
            perpetuals={"BTCUSD": tn_quote},
            options={},
            products={"BTCUSD": tn_prod},
            max_quote_age_seconds=0.0,
            cross_leg_skew_seconds=0.0,
        )

        # Evaluate small testnet-only reference entry (1x BTC Trend at ₹50,000, 10% shock vs ₹4,000 budget -> local gate block/allow)
        from backend.engine.references import StrategyId, construct_strategy
        from backend.engine.replay import apply_stop_modes_from_raw, build_shock_path, ScenarioConfig, compute_strategy_raw_pnl_inr

        tn_constr = construct_strategy(
            strategy_id=StrategyId.D,
            allocation_inr=50000,
            stop_pct=20.0,
            snapshot=tn_snap,
            inr_per_usd=settings.xray_inr_per_usd,
        )
        tn_gate: dict[str, Any]
        if tn_constr.status == "ok":
            sc = ScenarioConfig(kind="custom", custom_btc_pct=-10.0, custom_eth_pct=-10.0, iv_add_points=0.0)
            path, _ = build_shock_path(sc, None, anchor_utc=tn_snap.as_of_utc)
            assert path is not None
            raw = compute_strategy_raw_pnl_inr(tn_constr, path, settings.xray_inr_per_usd)
            tr = apply_stop_modes_from_raw(
                StrategyId.D, tn_constr.strategy_name, 50000, 20.0, raw, path.timestamps_utc, "peak", 0, 2.0
            )
            loss_paise = max(0, -tr.stressed_worst_pnl_paise)
            budget_inr = 4000
            tn_gate = {
                "snapshot_id": tn_snap.snapshot_id,
                "strategy": tn_constr.strategy_name,
                "symbol": tn_constr.legs[0].symbol,
                "lots": tn_constr.legs[0].integer_lots,
                "allocation_inr": 50000,
                "test_budget_inr": budget_inr,
                "modeled_loss_paise": loss_paise,
                "gate_decision": "BLOCKED" if loss_paise > budget_inr * 100 else "ALLOWED_LOCAL_PAPER",
                "exchange_orders_sent": 0,
            }
        else:
            tn_gate = {"status": tn_constr.status, "reason": tn_constr.reason}

        return TestnetProbeStatus(
            environment="india_testnet",
            public_ok=True,
            symbol="BTCUSD",
            observed_mark_price=btc_mark,
            checked_at_utc=checked_at,
            error=None,
            auth_status=auth_status,
            reference_gate_check=tn_gate,
        )
    except DeltaAPIError as exc:
        return TestnetProbeStatus(
            environment="india_testnet",
            public_ok=False,
            symbol="BTCUSD",
            observed_mark_price=None,
            checked_at_utc=checked_at,
            error=settings.redact_text(str(exc)),
            auth_status=auth_status,
        )
