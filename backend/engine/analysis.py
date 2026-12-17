"""Fingerprint sensitivities, overlap math, Riskometer rating, comparison swaps, and resizing."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, Field

from backend.delta.models import CandleBar, ContractKind, HistoricalSeries, MarketSnapshot, StressDaySummary
from backend.engine.pricing import SECONDS_PER_YEAR, black76_full, black76_value, to_paise
from backend.engine.references import (
    STRATEGY_CATALOG,
    StrategyConstruction,
    StrategyId,
    construct_strategy,
)
from backend.engine.replay import (
    ScenarioConfig,
    ShockPath,
    StopTraceSummary,
    apply_stop_modes_from_raw,
    build_shock_path,
    compute_leg_per_lot_pnl_inr,
    compute_portfolio_scenario_metrics,
    compute_strategy_raw_pnl_inr,
)

RISK_LEVELS = ("Low", "Moderate", "Elevated", "High", "Very high")


class StrategyFingerprint(BaseModel):
    strategy_id: StrategyId
    strategy_name: str
    descriptive_tag: str
    delta_btc_units: float = 0.0
    delta_eth_units: float = 0.0
    gamma_btc: float = 0.0
    gamma_eth: float = 0.0
    vega_1pt_inr: float = 0.0
    pnl_up_5pct_paise: int
    pnl_down_5pct_paise: int
    pnl_iv_plus_10_paise: int
    avg_up_down_paise: int
    detected_exposures: list[str]
    classification_label: str
    plain_english: str
    tag_comparison_note: str


class PlanMetrics(BaseModel):
    label: str
    allocated_inr: int
    idle_cash_inr: int
    budget_inr: int
    nominal_stop_sum_paise: int
    no_stop_loss_paise: int
    ideal_loss_paise: int
    stressed_loss_paise: int
    stressed_end_pnl_paise: int
    no_stop_end_pnl_paise: int
    headroom_paise: int
    on_exact_limit: bool
    breaches_budget: bool
    risk_level: str
    q_ratio: float
    worst_bar_index: int
    worst_time_utc: datetime
    losing_together_at_worst: int
    frozen_at_worst: int
    active_count: int
    no_stop_series_paise: list[int]
    ideal_series_paise: list[int]
    stressed_series_paise: list[int]


class CoLossPair(BaseModel):
    pair_label: str
    co_loss_2pct_count: int
    co_loss_5pct_count: int
    total_days: int


class OverlapReport(BaseModel):
    status: Literal["ok", "withheld", "single_strategy"]
    reason: str | None = None
    stress_days_evaluated: int
    effective_count: float | None = None
    co_loss_pairs: list[CoLossPair] = Field(default_factory=list)
    day_returns: list[dict[str, Any]] = Field(default_factory=list)
    methodology_note: str


class SwapOptionResult(BaseModel):
    strategy_id: StrategyId
    strategy_name: str
    status: str
    reason: str | None = None
    allocated_inr: int
    idle_cash_inr: int
    combined_stressed_loss_paise: int
    marginal_loss_paise: int
    headroom_paise: int
    breaches_budget: bool
    risk_level: str
    loss_delta_vs_current_paise: int


class ResizeSearchResult(BaseModel):
    requested_allocation_inr: int
    max_within_budget_inr: int | None
    step_inr: int = 1000
    tested_points: list[dict[str, Any]]
    released_cash_inr: int
    remaining_headroom_paise: int | None
    note: str


def rate_risk_level(
    loss_paise: int,
    budget_paise: int,
    evidence_ok: bool,
    depends_on_execution: bool = False,
) -> tuple[str, float]:
    """Classify plan against personal budget using Section 7.3 cutoffs."""
    if not evidence_ok:
        return "Not enough evidence", 0.0
    if budget_paise <= 0:
        return "Not enough evidence", 0.0
    q = loss_paise / float(budget_paise)
    if depends_on_execution:
        return "Depends on execution", q
    if q < 0.25:
        level = "Low"
    elif q < 0.50:
        level = "Moderate"
    elif q < 0.80:
        level = "Elevated"
    elif q <= 1.00:
        level = "High"
    else:
        level = "Very high"
    return level, q


def compute_fingerprint(construction: StrategyConstruction, inr_per_usd: float) -> StrategyFingerprint:
    """Reprice strategy at ±5% underlying moves (IV flat) and +10 vol points (forwards fixed)."""
    meta = STRATEGY_CATALOG[construction.strategy_id]
    if construction.status != "ok" or not construction.legs:
        return StrategyFingerprint(
            strategy_id=construction.strategy_id,
            strategy_name=construction.strategy_name,
            descriptive_tag=meta.descriptive_tag,
            pnl_up_5pct_paise=0,
            pnl_down_5pct_paise=0,
            pnl_iv_plus_10_paise=0,
            avg_up_down_paise=0,
            detected_exposures=["Unavailable"],
            classification_label="Not enough evidence",
            plain_english=construction.reason or "Strategy legs not resolved.",
            tag_comparison_note="No live leg evidence available to compare against tag.",
        )

    delta_btc = 0.0
    delta_eth = 0.0
    gamma_btc = 0.0
    gamma_eth = 0.0
    vega_1pt_inr = 0.0

    pnl_up = 0.0
    pnl_dn = 0.0
    pnl_iv10 = 0.0

    for leg in construction.legs:
        if leg.contract_type == ContractKind.PERPETUAL:
            if leg.underlying == "BTC":
                delta_btc += leg.signed_units
            else:
                delta_eth += leg.signed_units
            f0 = leg.entry_forward_usd
            pnl_up += leg.signed_units * (f0 * 1.05 - f0) * inr_per_usd
            pnl_dn += leg.signed_units * (f0 * 0.95 - f0) * inr_per_usd
            continue

        assert leg.strike_price is not None and leg.expiry_seconds is not None and leg.initial_iv is not None
        t_y = leg.expiry_seconds / SECONDS_PER_YEAR
        is_call = leg.contract_type == ContractKind.CALL
        res0 = black76_full(leg.entry_forward_usd, leg.strike_price, t_y, leg.initial_iv, is_call)
        if leg.underlying == "BTC":
            delta_btc += leg.signed_units * res0.delta
            gamma_btc += leg.signed_units * res0.gamma
        else:
            delta_eth += leg.signed_units * res0.delta
            gamma_eth += leg.signed_units * res0.gamma
        vega_1pt_inr += leg.signed_units * res0.vega_per_1pct * inr_per_usd

        v0 = leg.model_entry_value_usd
        v_up = black76_value(leg.entry_forward_usd * 1.05, leg.strike_price, t_y, leg.initial_iv, is_call)
        v_dn = black76_value(leg.entry_forward_usd * 0.95, leg.strike_price, t_y, leg.initial_iv, is_call)
        v_iv = black76_value(leg.entry_forward_usd, leg.strike_price, t_y, leg.initial_iv + 0.10, is_call)
        pnl_up += leg.signed_units * (v_up - v0) * inr_per_usd
        pnl_dn += leg.signed_units * (v_dn - v0) * inr_per_usd
        pnl_iv10 += leg.signed_units * (v_iv - v0) * inr_per_usd

    avg_up_dn = 0.5 * (pnl_up + pnl_dn)
    noise_tol = max(1.0, 0.0001 * construction.allocation_inr)  # 0.01% of allocation

    exposures: list[str] = []
    # Short volatility: +10 IV loses money AND average ±5% price move is negative beyond noise
    if pnl_iv10 < -noise_tol and avg_up_dn < -noise_tol:
        exposures.append("Short volatility")
    elif pnl_iv10 > noise_tol and avg_up_dn > noise_tol:
        exposures.append("Long volatility")

    # Directional exposure when one side gains and opposite loses noticeably
    if (pnl_up > noise_tol and pnl_dn < -noise_tol) or (pnl_up < -noise_tol and pnl_dn > noise_tol):
        direction = "Long directional" if pnl_up > pnl_dn else "Short directional"
        exposures.append(direction)

    if not exposures:
        exposures.append("Flat / Mixed small exposure")

    label = " + ".join(exposures)
    up_paise = to_paise(pnl_up)
    dn_paise = to_paise(pnl_dn)
    iv_paise = to_paise(pnl_iv10)
    avg_paise = to_paise(avg_up_dn)

    if "Short volatility" in exposures and "Long directional" in exposures:
        plain = (
            f"Has short-volatility convexity (loses ₹{abs(pnl_iv10):,.0f} on +10 vol pts, "
            f"average ±5% move ₹{avg_up_dn:,.0f}) alongside a small directional tilt."
        )
    elif "Short volatility" in exposures:
        plain = (
            f"Short-volatility exposure: loses money when prices swing sharply in either direction "
            f"(+5%: ₹{pnl_up:+,.0f}, −5%: ₹{pnl_dn:+,.0f}) and loses ₹{abs(pnl_iv10):,.0f} on +10 vol pts."
        )
    elif "Long volatility" in exposures:
        plain = (
            f"Positive convexity: gains on large moves (average ±5%: ₹{avg_up_dn:+,.0f}) "
            f"and gains ₹{pnl_iv10:+,.0f} when IV rises +10 vol pts."
        )
    else:
        plain = (
            f"Directional linear exposure: +5% move gives ₹{pnl_up:+,.0f}, "
            f"−5% move gives ₹{pnl_dn:+,.0f}, IV sensitivity ₹{pnl_iv10:+,.0f}."
        )

    if "Short volatility" in exposures and "hybrid" in meta.descriptive_tag.lower():
        tag_note = (
            f"Tag says '{meta.descriptive_tag}', but repricing shows +10 vol pts loses ₹{abs(pnl_iv10):,.0f} "
            f"and ±5% moves average ₹{avg_up_dn:,.0f}."
        )
    else:
        tag_note = f"Computed from live legs and Black-76 repricing (independent of card label '{meta.descriptive_tag}')."

    return StrategyFingerprint(
        strategy_id=construction.strategy_id,
        strategy_name=construction.strategy_name,
        descriptive_tag=meta.descriptive_tag,
        delta_btc_units=round(delta_btc, 6),
        delta_eth_units=round(delta_eth, 6),
        gamma_btc=round(gamma_btc, 8),
        gamma_eth=round(gamma_eth, 8),
        vega_1pt_inr=round(vega_1pt_inr, 2),
        pnl_up_5pct_paise=up_paise,
        pnl_down_5pct_paise=dn_paise,
        pnl_iv_plus_10_paise=iv_paise,
        avg_up_down_paise=avg_paise,
        detected_exposures=exposures,
        classification_label=label,
        plain_english=plain,
        tag_comparison_note=tag_note,
    )


def evaluate_plan_on_path(
    label: str,
    constructions: list[StrategyConstruction],
    capital_inr: int,
    budget_inr: int,
    path: ShockPath,
    scenario: ScenarioConfig,
    inr_per_usd: float,
    evidence_ok: bool,
    depends_on_execution: bool = False,
) -> tuple[PlanMetrics, list[StopTraceSummary]]:
    """Run replay & stop modes across all valid sleeves of a plan and aggregate portfolio metrics."""
    active = [c for c in constructions if c.status == "ok" and c.allocation_inr > 0]
    traces: list[StopTraceSummary] = []

    for c in active:
        raw_pnl = compute_strategy_raw_pnl_inr(c, path, inr_per_usd)
        tr = apply_stop_modes_from_raw(
            strategy_id=c.strategy_id,
            strategy_name=c.strategy_name,
            allocation_inr=c.allocation_inr,
            stop_pct=c.stop_pct,
            raw_pnl_inr=raw_pnl,
            timestamps_utc=path.timestamps_utc,
            stop_basis=scenario.stop_basis,
            exit_delay_bars=scenario.exit_delay_bars,
            extra_drag_pct_of_capital=scenario.extra_drag_pct_of_capital,
        )
        traces.append(tr)

    port = compute_portfolio_scenario_metrics(traces, path.timestamps_utc)
    allocated_inr = sum(c.allocation_inr for c in active)
    idle_cash_inr = max(0, capital_inr - allocated_inr)
    nominal_stop_paise = sum(to_paise(c.allocation_inr * (c.stop_pct / 100.0)) for c in active)

    budget_paise = budget_inr * 100
    stressed_loss_paise = int(port["stressed_loss_paise"])
    headroom_paise = budget_paise - stressed_loss_paise
    on_exact_limit = headroom_paise == 0
    breaches = stressed_loss_paise > budget_paise

    has_unresolved = any(tr.exit_unresolved or tr.possible_earlier_liquidation for tr in traces)
    eff_evidence_ok = evidence_ok and not has_unresolved
    risk_level, q_ratio = rate_risk_level(
        stressed_loss_paise,
        budget_paise,
        evidence_ok=eff_evidence_ok,
        depends_on_execution=depends_on_execution and eff_evidence_ok,
    )

    metrics = PlanMetrics(
        label=label,
        allocated_inr=allocated_inr,
        idle_cash_inr=idle_cash_inr,
        budget_inr=budget_inr,
        nominal_stop_sum_paise=nominal_stop_paise,
        no_stop_loss_paise=int(port["no_stop_loss_paise"]),
        ideal_loss_paise=int(port["ideal_loss_paise"]),
        stressed_loss_paise=stressed_loss_paise,
        stressed_end_pnl_paise=int(port["stressed_end_pnl_paise"]),
        no_stop_end_pnl_paise=int(port["no_stop_end_pnl_paise"]),
        headroom_paise=headroom_paise,
        on_exact_limit=on_exact_limit,
        breaches_budget=breaches,
        risk_level=risk_level,
        q_ratio=round(q_ratio, 4),
        worst_bar_index=int(port["worst_bar_index"]),
        worst_time_utc=port["worst_time_utc"],  # type: ignore[arg-type]
        losing_together_at_worst=int(port["losing_together_at_worst"]),
        frozen_at_worst=int(port["frozen_at_worst"]),
        active_count=int(port["active_count"]),
        no_stop_series_paise=port["no_stop_series_paise"],  # type: ignore[arg-type]
        ideal_series_paise=port["ideal_series_paise"],  # type: ignore[arg-type]
        stressed_series_paise=port["stressed_series_paise"],  # type: ignore[arg-type]
    )
    return metrics, traces


def compute_overlap_matrix(
    constructions: list[StrategyConstruction],
    stress_days: list[StressDaySummary],
    iv_add_points: float,
    inr_per_usd: float,
) -> OverlapReport:
    """Compute cross-day endpoint returns, co-loss counts, and effective strategy count 1 / (w^T O w)."""
    active = [c for c in constructions if c.status == "ok" and c.allocation_inr > 0]
    m = len(active)
    note = (
        "Structural stress overlap: today's resolved positions repriced across the worst aligned 2-hour windows "
        "in the 90-day hourly history (no-stop endpoint returns). Heuristic count, not empirical independence."
    )
    if m <= 1:
        return OverlapReport(
            status="single_strategy",
            reason="Only one active strategy; pairwise overlap panel not needed.",
            stress_days_evaluated=len(stress_days),
            methodology_note=note,
        )

    if len(stress_days) < 8:
        return OverlapReport(
            status="withheld",
            reason=f"Require at least 8 complete distinct stress days; only {len(stress_days)} available.",
            stress_days_evaluated=len(stress_days),
            methodology_note=note,
        )

    # Compute endpoint return r[i, d] = P&L[i, d, end] / allocation[i]
    D = len(stress_days)
    returns_mat = np.zeros((m, D), dtype=float)
    day_rows: list[dict[str, Any]] = []

    max_iv_dec = iv_add_points / 100.0
    for d_idx, day in enumerate(stress_days):
        btc_ratio = 1.0 + day.btc_2h_return
        eth_ratio = 1.0 + day.eth_2h_return
        elapsed_sec = max(0.0, (day.window_end_utc - day.window_start_utc).total_seconds())
        row_info: dict[str, Any] = {
            "day_utc": day.day_utc,
            "btc_2h_pct": round(day.btc_2h_return * 100.0, 2),
            "eth_2h_pct": round(day.eth_2h_return * 100.0, 2),
            "returns_pct": {},
        }
        for i, c in enumerate(active):
            pnl_end = 0.0
            for leg in c.legs:
                ratio = btc_ratio if leg.underlying == "BTC" else eth_ratio
                if leg.contract_type == ContractKind.PERPETUAL:
                    f_end = leg.entry_forward_usd * ratio
                    pnl_end += leg.signed_units * (f_end - leg.entry_forward_usd) * inr_per_usd
                else:
                    assert leg.strike_price is not None and leg.expiry_seconds is not None and leg.initial_iv is not None
                    rem = max(0.0, leg.expiry_seconds - elapsed_sec)
                    t_y = rem / SECONDS_PER_YEAR
                    iv_bump = max_iv_dec * min(1.0, abs(ratio - 1.0) / 0.10)
                    v_end = black76_value(
                        leg.entry_forward_usd * ratio,
                        leg.strike_price,
                        t_y,
                        leg.initial_iv + iv_bump,
                        leg.contract_type == ContractKind.CALL,
                    )
                    pnl_end += leg.signed_units * (v_end - leg.model_entry_value_usd) * inr_per_usd
            r_val = pnl_end / float(c.allocation_inr)
            returns_mat[i, d_idx] = r_val
            row_info["returns_pct"][c.strategy_id.value] = round(r_val * 100.0, 2)
        day_rows.append(row_info)

    # Pairwise co-loss counts at 2% and 5%
    co_pairs: list[CoLossPair] = []
    for i in range(m):
        for j in range(i + 1, m):
            c2 = int(np.sum((returns_mat[i] <= -0.02) & (returns_mat[j] <= -0.02)))
            c5 = int(np.sum((returns_mat[i] <= -0.05) & (returns_mat[j] <= -0.05)))
            co_pairs.append(
                CoLossPair(
                    pair_label=f"{active[i].strategy_id.value} & {active[j].strategy_id.value}",
                    co_loss_2pct_count=c2,
                    co_loss_5pct_count=c5,
                    total_days=D,
                )
            )

    loss_mat = np.maximum(0.0, -returns_mat)
    nonzero_counts = np.sum(loss_mat > 1e-9, axis=1)
    norms = np.linalg.norm(loss_mat, axis=1)

    for i, c in enumerate(active):
        if int(nonzero_counts[i]) < 2 or norms[i] <= 1e-12:
            return OverlapReport(
                status="withheld",
                reason=(
                    f"Strategy {c.strategy_id.value} had fewer than 2 nonzero loss days "
                    f"({int(nonzero_counts[i])}/{D}) in the stress sample; effective count withheld."
                ),
                stress_days_evaluated=D,
                co_loss_pairs=co_pairs,
                day_returns=day_rows,
                methodology_note=note,
            )

    O = np.zeros((m, m), dtype=float)
    for i in range(m):
        for j in range(m):
            O[i, j] = float(np.dot(loss_mat[i], loss_mat[j]) / (norms[i] * norms[j]))

    total_alloc = float(sum(c.allocation_inr for c in active))
    w = np.array([c.allocation_inr / total_alloc for c in active], dtype=float)
    denom = float(w.T @ O @ w)
    if denom <= 1e-12:
        return OverlapReport(
            status="withheld",
            reason="Zero weighted overlap denominator.",
            stress_days_evaluated=D,
            co_loss_pairs=co_pairs,
            day_returns=day_rows,
            methodology_note=note,
        )

    eff_count = 1.0 / denom
    return OverlapReport(
        status="ok",
        stress_days_evaluated=D,
        effective_count=round(eff_count, 3),
        co_loss_pairs=co_pairs,
        day_returns=day_rows,
        methodology_note=note,
    )


def evaluate_equal_capital_swaps(
    existing: list[StrategyConstruction],
    current_candidate: StrategyConstruction | None,
    candidate_alloc_inr: int,
    candidate_stop_pct: float,
    capital_inr: int,
    budget_inr: int,
    snapshot: MarketSnapshot,
    path: ShockPath,
    scenario: ScenarioConfig,
    inr_per_usd: float,
    hourly_btc: list[CandleBar],
    existing_loss_paise: int,
    current_combined_loss_paise: int,
) -> list[SwapOptionResult]:
    """Evaluate all eligible candidate strategies at the identical allocation and stop."""
    existing_ids = {c.strategy_id for c in existing}
    results: list[SwapOptionResult] = []
    evidence_ok = not snapshot.is_stale

    for sid in StrategyId:
        if sid in existing_ids:
            continue
        if current_candidate is not None and sid == current_candidate.strategy_id:
            cand = current_candidate
        else:
            cand = construct_strategy(
                strategy_id=sid,
                allocation_inr=candidate_alloc_inr,
                stop_pct=candidate_stop_pct,
                snapshot=snapshot,
                inr_per_usd=inr_per_usd,
                hourly_btc=hourly_btc,
                scenario_duration_seconds=(path.timestamps_utc[-1] - path.timestamps_utc[0]).total_seconds(),
            )

        if cand.status != "ok":
            results.append(
                SwapOptionResult(
                    strategy_id=sid,
                    strategy_name=cand.strategy_name,
                    status=cand.status,
                    reason=cand.reason,
                    allocated_inr=sum(c.allocation_inr for c in existing),
                    idle_cash_inr=max(0, capital_inr - sum(c.allocation_inr for c in existing)),
                    combined_stressed_loss_paise=existing_loss_paise,
                    marginal_loss_paise=0,
                    headroom_paise=(budget_inr * 100) - existing_loss_paise,
                    breaches_budget=existing_loss_paise > budget_inr * 100,
                    risk_level="Not enough evidence",
                    loss_delta_vs_current_paise=0,
                )
            )
            continue

        metrics, _ = evaluate_plan_on_path(
            label=f"Swap: {cand.strategy_name}",
            constructions=[*existing, cand],
            capital_inr=capital_inr,
            budget_inr=budget_inr,
            path=path,
            scenario=scenario,
            inr_per_usd=inr_per_usd,
            evidence_ok=evidence_ok,
        )
        results.append(
            SwapOptionResult(
                strategy_id=sid,
                strategy_name=cand.strategy_name,
                status="ok",
                allocated_inr=metrics.allocated_inr,
                idle_cash_inr=metrics.idle_cash_inr,
                combined_stressed_loss_paise=metrics.stressed_loss_paise,
                marginal_loss_paise=metrics.stressed_loss_paise - existing_loss_paise,
                headroom_paise=metrics.headroom_paise,
                breaches_budget=metrics.breaches_budget,
                risk_level=metrics.risk_level,
                loss_delta_vs_current_paise=metrics.stressed_loss_paise - current_combined_loss_paise,
            )
        )

    return results


def search_candidate_size_grid(
    existing_traces: list[StopTraceSummary],
    candidate_id: StrategyId,
    requested_alloc_inr: int,
    candidate_stop_pct: float,
    budget_inr: int,
    snapshot: MarketSnapshot,
    path: ShockPath,
    scenario: ScenarioConfig,
    inr_per_usd: float,
    hourly_btc: list[CandleBar],
    step_inr: int = 1000,
) -> ResizeSearchResult:
    """Evaluate 0, step_inr multiples, and exact requested_alloc_inr using cached per-lot paths."""
    if requested_alloc_inr <= 0:
        return ResizeSearchResult(
            requested_allocation_inr=0,
            max_within_budget_inr=0,
            step_inr=step_inr,
            tested_points=[],
            released_cash_inr=0,
            remaining_headroom_paise=None,
            note="Candidate allocation is already ₹0 (existing-only plan).",
        )

    # Build reference construction at requested_alloc_inr to obtain per-lot curves & contract specs
    ref_cand = construct_strategy(
        strategy_id=candidate_id,
        allocation_inr=requested_alloc_inr,
        stop_pct=candidate_stop_pct,
        snapshot=snapshot,
        inr_per_usd=inr_per_usd,
        hourly_btc=hourly_btc,
        scenario_duration_seconds=(path.timestamps_utc[-1] - path.timestamps_utc[0]).total_seconds(),
    )
    if not ref_cand.legs:
        return ResizeSearchResult(
            requested_allocation_inr=requested_alloc_inr,
            max_within_budget_inr=None,
            step_inr=step_inr,
            tested_points=[],
            released_cash_inr=0,
            remaining_headroom_paise=None,
            note=ref_cand.reason or "Candidate contracts could not be resolved.",
        )

    per_lot_curves = [compute_leg_per_lot_pnl_inr(leg, path, inr_per_usd) for leg in ref_cand.legs]
    n = len(path.timestamps_utc)
    existing_stressed = [sum(tr.stressed_series_paise[i] for tr in existing_traces) for i in range(n)]
    budget_paise = budget_inr * 100

    grid = list(range(0, requested_alloc_inr + 1, step_inr))
    if requested_alloc_inr not in grid:
        grid.append(requested_alloc_inr)

    tested: list[dict[str, Any]] = []
    best_within: dict[str, Any] | None = None

    for alloc in grid:
        if alloc == 0:
            cand_stressed = [0] * n
            lots_summary = [0 for _ in ref_cand.legs]
            below_min = False
        else:
            lots_summary = []
            for leg in ref_cand.legs:
                target_units = (alloc * leg.exposure_factor) / (inr_per_usd * leg.entry_forward_usd)
                lots = int(math.floor(target_units / leg.base_units_per_lot + 1e-12))
                lots_summary.append(lots)

            if any(l <= 0 for l in lots_summary):
                below_min = True
                cand_stressed = [0] * n
            else:
                below_min = False
                raw_inr = [
                    sum(per_lot_curves[idx][t] * lots_summary[idx] for idx in range(len(ref_cand.legs)))
                    for t in range(n)
                ]
                tr = apply_stop_modes_from_raw(
                    strategy_id=candidate_id,
                    strategy_name=ref_cand.strategy_name,
                    allocation_inr=alloc,
                    stop_pct=candidate_stop_pct,
                    raw_pnl_inr=raw_inr,
                    timestamps_utc=path.timestamps_utc,
                    stop_basis=scenario.stop_basis,
                    exit_delay_bars=scenario.exit_delay_bars,
                    extra_drag_pct_of_capital=scenario.extra_drag_pct_of_capital,
                )
                cand_stressed = tr.stressed_series_paise

        if below_min:
            tested.append({
                "allocation_inr": alloc,
                "status": "below_minimum_lot",
                "within_budget": False,
            })
            continue

        combined_series = [existing_stressed[t] + cand_stressed[t] for t in range(n)]
        comb_loss = max(0, -min(combined_series))
        headroom = budget_paise - comb_loss
        within = comb_loss <= budget_paise
        pt = {
            "allocation_inr": alloc,
            "status": "ok",
            "combined_stressed_loss_paise": comb_loss,
            "headroom_paise": headroom,
            "within_budget": within,
            "lots": lots_summary,
        }
        tested.append(pt)
        if within:
            if best_within is None or alloc > int(best_within["allocation_inr"]):
                best_within = pt

    existing_only_loss = max(0, -min(existing_stressed)) if existing_traces else 0
    if best_within is None:
        return ResizeSearchResult(
            requested_allocation_inr=requested_alloc_inr,
            max_within_budget_inr=None,
            step_inr=step_inr,
            tested_points=tested,
            released_cash_inr=0,
            remaining_headroom_paise=budget_paise - existing_only_loss,
            note=f"Even ₹0 candidate leaves existing exposure loss (₹{existing_only_loss/100:,.2f}) above ₹{budget_inr:,} budget.",
        )

    max_alloc = int(best_within["allocation_inr"])
    released = requested_alloc_inr - max_alloc
    rem_headroom = int(best_within["headroom_paise"])
    if max_alloc == 0:
        note = (
            f"Only ₹0 candidate keeps combined loss within ₹{budget_inr:,} "
            f"(existing exposure alone already uses ₹{existing_only_loss/100:,.0f}); ₹{released:,} cash released."
        )
    else:
        note = (
            f"Largest tested size within ₹{budget_inr:,} budget on ₹{step_inr:,} grid is ₹{max_alloc:,} "
            f"(releases ₹{released:,} cash, ₹{rem_headroom/100:,.0f} headroom left)."
        )

    return ResizeSearchResult(
        requested_allocation_inr=requested_alloc_inr,
        max_within_budget_inr=max_alloc,
        step_inr=step_inr,
        tested_points=tested,
        released_cash_inr=released,
        remaining_headroom_paise=rem_headroom,
        note=note,
    )
