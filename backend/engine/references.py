"""Five reference strategy constructors, contract selection, and lot sizing."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field

from backend.delta.models import CandleBar, ContractKind, MarketSnapshot, NormalizedQuote
from backend.engine.pricing import SECONDS_PER_YEAR, black76_value, resolve_option_iv


class StrategyId(str, Enum):
    A = "A"
    B = "B"
    C = "C"
    D = "D"
    E = "E"


@dataclass(frozen=True)
class StrategyCatalogMeta:
    id: StrategyId
    name: str
    short_label: str
    asset: str
    rule_summary: str
    descriptive_tag: str
    exposure_summary: str


STRATEGY_CATALOG: dict[StrategyId, StrategyCatalogMeta] = {
    StrategyId.A: StrategyCatalogMeta(
        id=StrategyId.A,
        name="Reference strategy · BTC Premium",
        short_label="BTC Premium",
        asset="BTC",
        rule_summary="Sell 1 ATM BTC call & 1 ATM BTC put (2× allocation per leg) at closest 2–7d expiry",
        descriptive_tag="Income / Short Volatility",
        exposure_summary="2× call + 2× put (short)",
    ),
    StrategyId.B: StrategyCatalogMeta(
        id=StrategyId.B,
        name="Reference strategy · ETH Range",
        short_label="ETH Range",
        asset="ETH",
        rule_summary="Sell ETH put nearest 97% of mark & ETH call nearest 103% of mark (2× per leg)",
        descriptive_tag="Range-bound / Short Volatility",
        exposure_summary="2× OTM put + 2× OTM call (short)",
    ),
    StrategyId.C: StrategyCatalogMeta(
        id=StrategyId.C,
        name="Reference strategy · Hybrid",
        short_label="Hybrid",
        asset="BTC",
        rule_summary="Sell BTC put nearest 96% & call nearest 104% (2× per option) + 0.25× long BTC perpetual",
        descriptive_tag="Hybrid Balanced",
        exposure_summary="2× OTM strangle (short) + 0.25× long perp",
    ),
    StrategyId.D: StrategyCatalogMeta(
        id=StrategyId.D,
        name="Reference strategy · BTC Trend",
        short_label="BTC Trend",
        asset="BTC",
        rule_summary="1× BTC perpetual: long if 12h mean >= 48h mean of complete hourly closes, else short",
        descriptive_tag="Directional Trend",
        exposure_summary="1× directional perp",
    ),
    StrategyId.E: StrategyCatalogMeta(
        id=StrategyId.E,
        name="Reference strategy · ETH Downside",
        short_label="ETH Downside",
        asset="ETH",
        rule_summary="Buy ETH put nearest 98% of mark (1× allocation)",
        descriptive_tag="Protective / Long Downside",
        exposure_summary="1× long OTM put",
    ),
}


class ResolvedLeg(BaseModel):
    strategy_id: StrategyId
    symbol: str
    product_id: int
    underlying: str
    contract_type: ContractKind
    side: Literal["buy", "sell"]
    side_sign: int  # +1 or -1
    exposure_factor: float
    integer_lots: int
    base_units_per_lot: float
    signed_units: float
    strike_price: float | None = None
    settlement_time_utc: datetime | None = None
    expiry_seconds: float | None = None
    entry_forward_usd: float
    entry_mark_usd: float
    initial_iv: float | None = None
    iv_source: str = "not_applicable"
    model_entry_value_usd: float
    notional_usd: float
    notional_inr: float
    quote_timestamp_utc: datetime
    is_theoretical_sandbox: bool = False


class StrategyConstruction(BaseModel):
    strategy_id: StrategyId
    strategy_name: str
    allocation_inr: int
    stop_pct: float
    status: Literal["ok", "excluded_zero", "below_minimum_lot", "unsupported"]
    min_workable_allocation_inr: int
    reason: str | None = None
    expiry_reason: str | None = None
    trend_signal_detail: str | None = None
    legs: list[ResolvedLeg] = Field(default_factory=list)


def compute_trend_direction(hourly_btc: list[CandleBar]) -> tuple[int, str]:
    """12h mean >= 48h mean of complete hourly closes -> +1 (long), else -1 (short)."""
    if len(hourly_btc) < 48:
        return 1, f"Insufficient hourly bars ({len(hourly_btc)}/48); defaulting to +1 long proxy flagged."
    last_48 = [b.close for b in hourly_btc[-48:]]
    last_12 = last_48[-12:]
    mean_12 = sum(last_12) / 12.0
    mean_48 = sum(last_48) / 48.0
    side_sign = 1 if mean_12 >= mean_48 else -1
    label = "LONG" if side_sign > 0 else "SHORT"
    return side_sign, f"12h mean (${mean_12:,.2f}) {'≥' if side_sign > 0 else '<'} 48h mean (${mean_48:,.2f}) → {label}"


def _pick_expiry_options(
    snapshot: MarketSnapshot,
    underlying: str,
    scenario_duration_seconds: float,
    now_utc: datetime,
) -> tuple[datetime | None, list[NormalizedQuote], str | None]:
    """Select closest common tradable expiry with 2–14 days remaining (prefer 2–7 days) covering scenario."""
    min_rem = max(2 * 86400.0, scenario_duration_seconds + 3600.0)
    pref_max = 7 * 86400.0
    hard_max = 14 * 86400.0

    by_expiry: dict[datetime, list[NormalizedQuote]] = {}
    for q in snapshot.options.values():
        if q.underlying != underlying or q.settlement_time_utc is None or q.strike_price is None:
            continue
        rem = (q.settlement_time_utc - now_utc).total_seconds()
        if rem >= min_rem and rem <= hard_max:
            by_expiry.setdefault(q.settlement_time_utc, []).append(q)

    # Require at least one call and one put at that expiry
    valid_expiries: list[datetime] = []
    for exp, quotes in by_expiry.items():
        has_call = any(q.contract_type == ContractKind.CALL for q in quotes)
        has_put = any(q.contract_type == ContractKind.PUT for q in quotes)
        if has_call and has_put:
            valid_expiries.append(exp)

    if not valid_expiries:
        # Fallback: look outside 2-14 days (> scenario_duration + 3600s) if market chain is sparse
        fallback_exp: dict[datetime, list[NormalizedQuote]] = {}
        for q in snapshot.options.values():
            if q.underlying != underlying or q.settlement_time_utc is None or q.strike_price is None:
                continue
            rem = (q.settlement_time_utc - now_utc).total_seconds()
            if rem >= max(14400.0, scenario_duration_seconds + 3600.0):
                fallback_exp.setdefault(q.settlement_time_utc, []).append(q)
        fb_valid = [
            exp
            for exp, qs in fallback_exp.items()
            if any(q.contract_type == ContractKind.CALL for q in qs)
            and any(q.contract_type == ContractKind.PUT for q in qs)
        ]
        if not fb_valid:
            return None, [], f"No tradable {underlying} option expiry covering scenario horizon"
        chosen = min(fb_valid, key=lambda e: abs((e - now_utc).total_seconds() - 4 * 86400.0))
        rem_days = (chosen - now_utc).total_seconds() / 86400.0
        return chosen, fallback_exp[chosen], f"Fallback expiry {chosen.strftime('%d %b %Y %H:%M UTC')} ({rem_days:.1f}d; outside 2–14d target)"

    preferred = [e for e in valid_expiries if (e - now_utc).total_seconds() <= pref_max]
    if preferred:
        chosen = min(preferred)
        return chosen, by_expiry[chosen], None

    chosen = min(valid_expiries)
    rem_days = (chosen - now_utc).total_seconds() / 86400.0
    return chosen, by_expiry[chosen], f"Fallback to 7–14d expiry {chosen.strftime('%d %b %Y %H:%M UTC')} ({rem_days:.1f}d)"


def _select_strike(
    quotes: list[NormalizedQuote],
    contract_type: ContractKind,
    target_strike: float,
    constraint: Literal["any", "below_spot", "above_spot"] = "any",
    spot_usd: float = 0.0,
) -> NormalizedQuote | None:
    pool = [q for q in quotes if q.contract_type == contract_type and q.strike_price is not None]
    if constraint == "below_spot":
        filtered = [q for q in pool if q.strike_price < spot_usd]
        pool = filtered or pool
    elif constraint == "above_spot":
        filtered = [q for q in pool if q.strike_price > spot_usd]
        pool = filtered or pool
    if not pool:
        return None
    # Consistent tie-break: smallest distance to target, then lower strike
    return min(pool, key=lambda q: (abs(q.strike_price - target_strike), q.strike_price, q.symbol))


def _compute_lots(
    allocation_inr: int,
    exposure_factor: float,
    inr_per_usd: float,
    underlying_usd: float,
    contract_value: float,
) -> tuple[int, int]:
    """Return (integer_lots, min_workable_allocation_inr_for_this_leg)."""
    one_lot_inr = inr_per_usd * underlying_usd * contract_value
    min_alloc_inr = int(math.ceil(one_lot_inr / max(exposure_factor, 1e-9)))
    target_units = (allocation_inr * exposure_factor) / (inr_per_usd * underlying_usd)
    lots = int(math.floor(target_units / contract_value + 1e-12))
    return lots, min_alloc_inr


def construct_strategy(
    strategy_id: StrategyId,
    allocation_inr: int,
    stop_pct: float,
    snapshot: MarketSnapshot,
    inr_per_usd: float,
    hourly_btc: list[CandleBar] | None = None,
    scenario_duration_seconds: float = 7200.0,
) -> StrategyConstruction:
    """Resolve real Delta Exchange contracts, strikes, IVs, and lot counts for a reference strategy."""
    meta = STRATEGY_CATALOG[strategy_id]
    if allocation_inr <= 0:
        return StrategyConstruction(
            strategy_id=strategy_id,
            strategy_name=meta.name,
            allocation_inr=0,
            stop_pct=stop_pct,
            status="excluded_zero",
            min_workable_allocation_inr=0,
            reason="Zero allocation excluded before leg resolution.",
        )

    asset = meta.asset
    perp_sym = "BTCUSD" if asset == "BTC" else "ETHUSD"
    perp_q = snapshot.perpetuals.get(perp_sym)
    if perp_q is None:
        return StrategyConstruction(
            strategy_id=strategy_id,
            strategy_name=meta.name,
            allocation_inr=allocation_inr,
            stop_pct=stop_pct,
            status="unsupported",
            min_workable_allocation_inr=0,
            reason=f"Missing primary perpetual mark for {perp_sym}.",
        )

    fwd_usd = perp_q.mark_price
    now_utc = snapshot.as_of_utc

    # Build leg blueprint list: (kind, side_sign, exposure_factor, target_ratio, strike_constraint)
    blueprints: list[tuple[ContractKind, int, float, float, Literal["any", "below_spot", "above_spot"]]]
    trend_detail: str | None = None

    if strategy_id == StrategyId.A:
        blueprints = [
            (ContractKind.CALL, -1, 2.0, 1.0, "any"),
            (ContractKind.PUT, -1, 2.0, 1.0, "any"),
        ]
    elif strategy_id == StrategyId.B:
        blueprints = [
            (ContractKind.PUT, -1, 2.0, 0.97, "below_spot"),
            (ContractKind.CALL, -1, 2.0, 1.03, "above_spot"),
        ]
    elif strategy_id == StrategyId.C:
        blueprints = [
            (ContractKind.PUT, -1, 2.0, 0.96, "below_spot"),
            (ContractKind.CALL, -1, 2.0, 1.04, "above_spot"),
            (ContractKind.PERPETUAL, 1, 0.25, 1.0, "any"),
        ]
    elif strategy_id == StrategyId.D:
        sign, trend_detail = compute_trend_direction(hourly_btc or [])
        blueprints = [(ContractKind.PERPETUAL, sign, 1.0, 1.0, "any")]
    else:  # StrategyId.E
        blueprints = [(ContractKind.PUT, 1, 1.0, 0.98, "below_spot")]

    needs_options = any(bp[0] != ContractKind.PERPETUAL for bp in blueprints)
    expiry_dt: datetime | None = None
    expiry_pool: list[NormalizedQuote] = []
    expiry_reason: str | None = None
    if needs_options:
        expiry_dt, expiry_pool, expiry_reason = _pick_expiry_options(
            snapshot, asset, scenario_duration_seconds, now_utc
        )
        if expiry_dt is None:
            return StrategyConstruction(
                strategy_id=strategy_id,
                strategy_name=meta.name,
                allocation_inr=allocation_inr,
                stop_pct=stop_pct,
                status="unsupported",
                min_workable_allocation_inr=0,
                reason=expiry_reason or f"No eligible {asset} option expiry available.",
            )

    resolved_legs: list[ResolvedLeg] = []
    min_alloc_required = 0

    # For Strategy A (ATM straddle), share a common strike nearest perpetual mark
    common_atm_strike: float | None = None
    if strategy_id == StrategyId.A:
        calls = {q.strike_price: q for q in expiry_pool if q.contract_type == ContractKind.CALL and q.strike_price}
        puts = {q.strike_price: q for q in expiry_pool if q.contract_type == ContractKind.PUT and q.strike_price}
        common_strikes = sorted(set(calls.keys()) & set(puts.keys()))
        if not common_strikes:
            return StrategyConstruction(
                strategy_id=strategy_id,
                strategy_name=meta.name,
                allocation_inr=allocation_inr,
                stop_pct=stop_pct,
                status="unsupported",
                min_workable_allocation_inr=0,
                reason=f"No common BTC call/put strike at expiry {expiry_dt.isoformat()}",
            )
        common_atm_strike = min(common_strikes, key=lambda k: (abs(k - fwd_usd), k))

    for kind, side_sign, exp_factor, target_ratio, constraint in blueprints:
        if kind == ContractKind.PERPETUAL:
            q = perp_q
            lots, leg_min_alloc = _compute_lots(allocation_inr, exp_factor, inr_per_usd, fwd_usd, q.contract_value)
            min_alloc_required = max(min_alloc_required, leg_min_alloc)
            signed_units = side_sign * lots * q.contract_value
            notional_usd = abs(signed_units) * fwd_usd
            resolved_legs.append(
                ResolvedLeg(
                    strategy_id=strategy_id,
                    symbol=q.symbol,
                    product_id=q.product_id,
                    underlying=asset,
                    contract_type=kind,
                    side="buy" if side_sign > 0 else "sell",
                    side_sign=side_sign,
                    exposure_factor=exp_factor,
                    integer_lots=lots,
                    base_units_per_lot=q.contract_value,
                    signed_units=signed_units,
                    entry_forward_usd=fwd_usd,
                    entry_mark_usd=q.mark_price,
                    model_entry_value_usd=q.mark_price,
                    notional_usd=notional_usd,
                    notional_inr=notional_usd * inr_per_usd,
                    quote_timestamp_utc=q.exchange_time_utc or q.received_at_utc,
                )
            )
            continue

        target_k = common_atm_strike if (strategy_id == StrategyId.A and common_atm_strike is not None) else (fwd_usd * target_ratio)
        q = _select_strike(expiry_pool, kind, target_k, constraint=constraint, spot_usd=fwd_usd)
        if q is None or q.strike_price is None or q.settlement_time_utc is None:
            return StrategyConstruction(
                strategy_id=strategy_id,
                strategy_name=meta.name,
                allocation_inr=allocation_inr,
                stop_pct=stop_pct,
                status="unsupported",
                min_workable_allocation_inr=0,
                reason=f"Missing eligible {asset} {kind.value} contract.",
            )

        rem_sec = (q.settlement_time_utc - now_utc).total_seconds()
        time_years = rem_sec / SECONDS_PER_YEAR
        is_call = kind == ContractKind.CALL
        sigma_0, iv_source, iv_err = resolve_option_iv(
            mark_price=q.mark_price,
            reported_mark_iv=q.mark_iv,
            forward=fwd_usd,
            strike=q.strike_price,
            time_years=time_years,
            is_call=is_call,
            tick_size=q.tick_size,
        )
        if sigma_0 is None:
            return StrategyConstruction(
                strategy_id=strategy_id,
                strategy_name=meta.name,
                allocation_inr=allocation_inr,
                stop_pct=stop_pct,
                status="unsupported",
                min_workable_allocation_inr=0,
                reason=f"Option {q.symbol} rejected: {iv_err}",
            )

        lots, leg_min_alloc = _compute_lots(allocation_inr, exp_factor, inr_per_usd, fwd_usd, q.contract_value)
        min_alloc_required = max(min_alloc_required, leg_min_alloc)
        signed_units = side_sign * lots * q.contract_value
        model_v0 = black76_value(fwd_usd, q.strike_price, time_years, sigma_0, is_call)
        notional_usd = abs(signed_units) * fwd_usd

        resolved_legs.append(
            ResolvedLeg(
                strategy_id=strategy_id,
                symbol=q.symbol,
                product_id=q.product_id,
                underlying=asset,
                contract_type=kind,
                side="buy" if side_sign > 0 else "sell",
                side_sign=side_sign,
                exposure_factor=exp_factor,
                integer_lots=lots,
                base_units_per_lot=q.contract_value,
                signed_units=signed_units,
                strike_price=q.strike_price,
                settlement_time_utc=q.settlement_time_utc,
                expiry_seconds=rem_sec,
                entry_forward_usd=fwd_usd,
                entry_mark_usd=q.mark_price,
                initial_iv=sigma_0,
                iv_source=iv_source,
                model_entry_value_usd=model_v0,
                notional_usd=notional_usd,
                notional_inr=notional_usd * inr_per_usd,
                quote_timestamp_utc=q.exchange_time_utc or q.received_at_utc,
            )
        )

    if any(leg.integer_lots <= 0 for leg in resolved_legs):
        return StrategyConstruction(
            strategy_id=strategy_id,
            strategy_name=meta.name,
            allocation_inr=allocation_inr,
            stop_pct=stop_pct,
            status="below_minimum_lot",
            min_workable_allocation_inr=min_alloc_required,
            reason=f"Allocation ₹{allocation_inr:,} rounds at least one leg to 0 lots. Minimum workable allocation: ₹{min_alloc_required:,}.",
            expiry_reason=expiry_reason,
            trend_signal_detail=trend_detail,
            legs=resolved_legs,
        )

    return StrategyConstruction(
        strategy_id=strategy_id,
        strategy_name=meta.name,
        allocation_inr=allocation_inr,
        stop_pct=stop_pct,
        status="ok",
        min_workable_allocation_inr=min_alloc_required,
        expiry_reason=expiry_reason,
        trend_signal_detail=trend_detail,
        legs=resolved_legs,
    )
