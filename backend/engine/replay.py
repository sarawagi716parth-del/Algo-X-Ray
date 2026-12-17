"""Market shock path construction, Black-76 leg repricing, and 3-mode stop engine."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, Field

from backend.delta.models import ContractKind, HistoricalSeries
from backend.engine.pricing import SECONDS_PER_YEAR, black76_value, to_paise
from backend.engine.references import ResolvedLeg, StrategyConstruction, StrategyId


class ScenarioConfig(BaseModel):
    kind: Literal["historical", "custom"] = "historical"
    event_id: str = "india-2025-10-10-2000utc"
    iv_add_points: float = Field(default=20.0, ge=0.0, le=100.0)
    custom_btc_pct: float = Field(default=-15.0, ge=-50.0, le=50.0)
    custom_eth_pct: float = Field(default=-18.0, ge=-50.0, le=50.0)
    custom_path_shape: Literal["jump", "gradual"] = "gradual"
    stop_basis: Literal["peak", "initial"] = "peak"
    exit_delay_bars: Literal[0, 1, 2] = 0
    extra_drag_pct_of_capital: Literal[0, 2, 3, 5] = 2


class ShockPath(BaseModel):
    scenario_title: str
    is_synthetic: bool
    resolution: str
    resolution_seconds: int
    timestamps_utc: list[datetime]
    btc_ratios: list[float]
    eth_ratios: list[float]
    btc_iv_bumps: list[float]
    eth_iv_bumps: list[float]
    btc_pct_moves: list[float]
    eth_pct_moves: list[float]


class StopTraceSummary(BaseModel):
    strategy_id: StrategyId
    strategy_name: str
    allocation_inr: int
    stop_pct: float
    stop_basis: Literal["peak", "initial"]
    triggered: bool
    trigger_bar_index: int | None = None
    trigger_time_utc: datetime | None = None
    trigger_equity_paise: int | None = None
    exit_bar_index: int | None = None
    exit_time_utc: datetime | None = None
    exit_unresolved: bool = False
    signed_gap_paise: int = 0
    extra_drag_paise: int = 0
    ideal_exit_pnl_paise: int | None = None
    stressed_exit_pnl_paise: int | None = None
    no_stop_end_pnl_paise: int
    no_stop_worst_pnl_paise: int
    ideal_worst_pnl_paise: int
    stressed_worst_pnl_paise: int
    possible_earlier_liquidation: bool = False
    no_stop_series_paise: list[int]
    ideal_series_paise: list[int]
    stressed_series_paise: list[int]
    frozen_in_stressed: list[bool]


def build_shock_path(
    scenario: ScenarioConfig,
    historical_series: HistoricalSeries | None,
    anchor_utc: datetime | None = None,
) -> tuple[ShockPath | None, str | None]:
    """Construct aligned BTC/ETH forward ratios and IV bump schedules."""
    if scenario.kind == "historical":
        if historical_series is None or len(historical_series.bars_btc) < 2:
            return None, f"Historical dataset '{scenario.event_id}' unavailable."
        b0 = historical_series.bars_btc[0].close
        e0 = historical_series.bars_eth[0].close
        timestamps = [b.time_utc for b in historical_series.bars_btc]
        btc_ratios = [b.close / b0 for b in historical_series.bars_btc]
        eth_ratios = [e.close / e0 for e in historical_series.bars_eth]
        max_iv_dec = scenario.iv_add_points / 100.0
        btc_iv = [max_iv_dec * min(1.0, abs(r - 1.0) / 0.10) for r in btc_ratios]
        eth_iv = [max_iv_dec * min(1.0, abs(r - 1.0) / 0.10) for r in eth_ratios]
        return (
            ShockPath(
                scenario_title=historical_series.title,
                is_synthetic=False,
                resolution=historical_series.resolution,
                resolution_seconds=historical_series.resolution_seconds,
                timestamps_utc=timestamps,
                btc_ratios=btc_ratios,
                eth_ratios=eth_ratios,
                btc_iv_bumps=btc_iv,
                eth_iv_bumps=eth_iv,
                btc_pct_moves=[(r - 1.0) * 100.0 for r in btc_ratios],
                eth_pct_moves=[(r - 1.0) * 100.0 for r in eth_ratios],
            ),
            None,
        )

    # Custom synthetic 2-hour path at 1-minute resolution (121 points)
    start_t = (anchor_utc or datetime.now(timezone.utc)).replace(second=0, microsecond=0)
    n_steps = 121
    timestamps = [start_t + timedelta(minutes=i) for i in range(n_steps)]
    btc_target = scenario.custom_btc_pct / 100.0
    eth_target = scenario.custom_eth_pct / 100.0
    iv_target = scenario.iv_add_points / 100.0

    if scenario.custom_path_shape == "jump":
        fracs = [0.0] + [1.0] * (n_steps - 1)
    else:
        fracs = [i / float(n_steps - 1) for i in range(n_steps)]

    btc_ratios = [1.0 + btc_target * f for f in fracs]
    eth_ratios = [1.0 + eth_target * f for f in fracs]
    btc_iv = [iv_target * f for f in fracs]
    eth_iv = [iv_target * f for f in fracs]
    title = (
        f"Synthetic {scenario.custom_path_shape} shock: "
        f"BTC {scenario.custom_btc_pct:+.0f}%, ETH {scenario.custom_eth_pct:+.0f}%, "
        f"IV +{scenario.iv_add_points:.0f} pts"
    )
    return (
        ShockPath(
            scenario_title=title,
            is_synthetic=True,
            resolution="1m",
            resolution_seconds=60,
            timestamps_utc=timestamps,
            btc_ratios=btc_ratios,
            eth_ratios=eth_ratios,
            btc_iv_bumps=btc_iv,
            eth_iv_bumps=eth_iv,
            btc_pct_moves=[(r - 1.0) * 100.0 for r in btc_ratios],
            eth_pct_moves=[(r - 1.0) * 100.0 for r in eth_ratios],
        ),
        None,
    )


def compute_leg_per_lot_pnl_inr(leg: ResolvedLeg, path: ShockPath, inr_per_usd: float) -> list[float]:
    """Compute signed INR P&L per 1 lot (preserving leg.side_sign) along the shock path."""
    ratios = path.btc_ratios if leg.underlying == "BTC" else path.eth_ratios
    iv_bumps = path.btc_iv_bumps if leg.underlying == "BTC" else path.eth_iv_bumps
    t0 = path.timestamps_utc[0]
    unit_per_lot = leg.side_sign * leg.base_units_per_lot

    if leg.contract_type == ContractKind.PERPETUAL:
        f0 = leg.entry_forward_usd
        return [unit_per_lot * (f0 * r - f0) * inr_per_usd for r in ratios]

    assert leg.strike_price is not None and leg.expiry_seconds is not None and leg.initial_iv is not None
    is_call = leg.contract_type == ContractKind.CALL
    v0 = leg.model_entry_value_usd
    out: list[float] = [0.0]
    for idx in range(1, len(path.timestamps_utc)):
        elapsed = (path.timestamps_utc[idx] - t0).total_seconds()
        rem_sec = max(0.0, leg.expiry_seconds - elapsed)
        t_years = rem_sec / SECONDS_PER_YEAR
        f_t = leg.entry_forward_usd * ratios[idx]
        sigma_t = max(0.0001, leg.initial_iv + iv_bumps[idx])
        v_t = black76_value(f_t, leg.strike_price, t_years, sigma_t, is_call)
        out.append(unit_per_lot * (v_t - v0) * inr_per_usd)
    return out


def compute_strategy_raw_pnl_inr(
    construction: StrategyConstruction,
    path: ShockPath,
    inr_per_usd: float,
) -> list[float]:
    """Sum leg P&Ls (INR) across all legs of a strategy along the shock path."""
    n = len(path.timestamps_utc)
    if not construction.legs:
        return [0.0] * n
    total = [0.0] * n
    for leg in construction.legs:
        per_lot = compute_leg_per_lot_pnl_inr(leg, path, inr_per_usd)
        lots = leg.integer_lots
        for i in range(n):
            total[i] += per_lot[i] * lots
    return total


def apply_stop_modes_from_raw(
    strategy_id: StrategyId,
    strategy_name: str,
    allocation_inr: int,
    stop_pct: float,
    raw_pnl_inr: list[float],
    timestamps_utc: list[datetime],
    stop_basis: Literal["peak", "initial"],
    exit_delay_bars: int,
    extra_drag_pct_of_capital: float,
) -> StopTraceSummary:
    """Apply No-stop, Ideal execution, and Stressed execution independently to a sleeve."""
    n = len(raw_pnl_inr)
    A = float(allocation_inr)
    p = stop_pct / 100.0
    d = extra_drag_pct_of_capital / 100.0

    no_stop_paise = [to_paise(x) for x in raw_pnl_inr]
    possible_liq = any(x <= -A + 1e-6 for x in raw_pnl_inr)

    # Locate first trigger bar
    peak_eq = A
    trigger_idx: int | None = None
    trigger_eq: float | None = None

    for k in range(n):
        eq = A + raw_pnl_inr[k]
        if stop_basis == "peak":
            if eq > peak_eq:
                peak_eq = eq
            trig_level = peak_eq * (1.0 - p)
        else:
            trig_level = A * (1.0 - p)

        if k > 0 and eq <= trig_level + 1e-9:
            trigger_idx = k
            trigger_eq = trig_level
            break

    if trigger_idx is None or trigger_eq is None:
        return StopTraceSummary(
            strategy_id=strategy_id,
            strategy_name=strategy_name,
            allocation_inr=allocation_inr,
            stop_pct=stop_pct,
            stop_basis=stop_basis,
            triggered=False,
            no_stop_end_pnl_paise=no_stop_paise[-1],
            no_stop_worst_pnl_paise=min(no_stop_paise),
            ideal_worst_pnl_paise=min(no_stop_paise),
            stressed_worst_pnl_paise=min(no_stop_paise),
            possible_earlier_liquidation=possible_liq,
            no_stop_series_paise=no_stop_paise,
            ideal_series_paise=list(no_stop_paise),
            stressed_series_paise=list(no_stop_paise),
            frozen_in_stressed=[False] * n,
        )

    ideal_exit_inr = trigger_eq - A
    ideal_exit_paise = to_paise(ideal_exit_inr)
    ideal_series = [
        no_stop_paise[k] if k < trigger_idx else ideal_exit_paise
        for k in range(n)
    ]

    exit_idx = trigger_idx + exit_delay_bars
    drag_inr = d * A
    drag_paise = to_paise(drag_inr)

    if exit_idx >= n:
        # Unresolved exit: keep open exposure visible and disallow clean pass
        return StopTraceSummary(
            strategy_id=strategy_id,
            strategy_name=strategy_name,
            allocation_inr=allocation_inr,
            stop_pct=stop_pct,
            stop_basis=stop_basis,
            triggered=True,
            trigger_bar_index=trigger_idx,
            trigger_time_utc=timestamps_utc[trigger_idx],
            trigger_equity_paise=to_paise(trigger_eq),
            exit_bar_index=None,
            exit_time_utc=None,
            exit_unresolved=True,
            signed_gap_paise=0,
            extra_drag_paise=drag_paise,
            ideal_exit_pnl_paise=ideal_exit_paise,
            stressed_exit_pnl_paise=None,
            no_stop_end_pnl_paise=no_stop_paise[-1],
            no_stop_worst_pnl_paise=min(no_stop_paise),
            ideal_worst_pnl_paise=min(ideal_series),
            stressed_worst_pnl_paise=min(no_stop_paise),
            possible_earlier_liquidation=possible_liq,
            no_stop_series_paise=no_stop_paise,
            ideal_series_paise=ideal_series,
            stressed_series_paise=list(no_stop_paise),
            frozen_in_stressed=[False] * n,
        )

    raw_at_exit = raw_pnl_inr[exit_idx]
    stressed_exit_inr = raw_at_exit - drag_inr
    stressed_exit_paise = to_paise(stressed_exit_inr)
    signed_gap_paise = to_paise(raw_at_exit - ideal_exit_inr)

    stressed_series: list[int] = []
    frozen_flags: list[bool] = []
    for k in range(n):
        if k < exit_idx:
            stressed_series.append(no_stop_paise[k])
            frozen_flags.append(False)
        else:
            stressed_series.append(stressed_exit_paise)
            frozen_flags.append(True)

    return StopTraceSummary(
        strategy_id=strategy_id,
        strategy_name=strategy_name,
        allocation_inr=allocation_inr,
        stop_pct=stop_pct,
        stop_basis=stop_basis,
        triggered=True,
        trigger_bar_index=trigger_idx,
        trigger_time_utc=timestamps_utc[trigger_idx],
        trigger_equity_paise=to_paise(trigger_eq),
        exit_bar_index=exit_idx,
        exit_time_utc=timestamps_utc[exit_idx],
        exit_unresolved=False,
        signed_gap_paise=signed_gap_paise,
        extra_drag_paise=drag_paise,
        ideal_exit_pnl_paise=ideal_exit_paise,
        stressed_exit_pnl_paise=stressed_exit_paise,
        no_stop_end_pnl_paise=no_stop_paise[-1],
        no_stop_worst_pnl_paise=min(no_stop_paise),
        ideal_worst_pnl_paise=min(ideal_series),
        stressed_worst_pnl_paise=min(stressed_series),
        possible_earlier_liquidation=possible_liq,
        no_stop_series_paise=no_stop_paise,
        ideal_series_paise=ideal_series,
        stressed_series_paise=stressed_series,
        frozen_in_stressed=frozen_flags,
    )


def compute_portfolio_scenario_metrics(
    traces: list[StopTraceSummary],
    timestamps_utc: list[datetime],
) -> dict[str, object]:
    """Sum active sleeve timelines at the same t and compute scenario loss L = max(0, -min V(t))."""
    n = len(timestamps_utc)
    if not traces:
        zeros = [0] * n
        return {
            "no_stop_series_paise": zeros,
            "ideal_series_paise": zeros,
            "stressed_series_paise": zeros,
            "no_stop_loss_paise": 0,
            "ideal_loss_paise": 0,
            "stressed_loss_paise": 0,
            "stressed_end_pnl_paise": 0,
            "no_stop_end_pnl_paise": 0,
            "worst_bar_index": 0,
            "worst_time_utc": timestamps_utc[0],
            "losing_together_at_worst": 0,
            "frozen_at_worst": 0,
            "active_count": len(traces),
        }

    no_stop_port = [sum(tr.no_stop_series_paise[i] for tr in traces) for i in range(n)]
    ideal_port = [sum(tr.ideal_series_paise[i] for tr in traces) for i in range(n)]
    stressed_port = [sum(tr.stressed_series_paise[i] for tr in traces) for i in range(n)]

    def worst_loss_and_idx(series: list[int]) -> tuple[int, int]:
        # Earliest tie for minimum V(t)
        min_v = series[0]
        min_idx = 0
        for idx, val in enumerate(series):
            if val < min_v:
                min_v = val
                min_idx = idx
        return max(0, -min_v), min_idx

    no_stop_loss, _ = worst_loss_and_idx(no_stop_port)
    ideal_loss, _ = worst_loss_and_idx(ideal_port)
    stressed_loss, worst_idx = worst_loss_and_idx(stressed_port)

    losing_at_worst = sum(1 for tr in traces if tr.stressed_series_paise[worst_idx] < 0)
    frozen_at_worst = sum(1 for tr in traces if tr.frozen_in_stressed[worst_idx])

    return {
        "no_stop_series_paise": no_stop_port,
        "ideal_series_paise": ideal_port,
        "stressed_series_paise": stressed_port,
        "no_stop_loss_paise": no_stop_loss,
        "ideal_loss_paise": ideal_loss,
        "stressed_loss_paise": stressed_loss,
        "stressed_end_pnl_paise": stressed_port[-1],
        "no_stop_end_pnl_paise": no_stop_port[-1],
        "worst_bar_index": worst_idx,
        "worst_time_utc": timestamps_utc[worst_idx],
        "losing_together_at_worst": losing_at_worst,
        "frozen_at_worst": frozen_at_worst,
        "active_count": len(traces),
    }
