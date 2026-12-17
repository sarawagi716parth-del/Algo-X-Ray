"""Mathematical, pricing, stop-engine, overlap, threshold, and live-dependency unit tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from backend.engine.analysis import (
    compute_fingerprint,
    compute_overlap_matrix,
    evaluate_plan_on_path,
    rate_risk_level,
)
from backend.engine.pricing import (
    SECONDS_PER_YEAR,
    black76_full,
    black76_value,
    resolve_option_iv,
    solve_implied_volatility,
    to_paise,
)
from backend.engine.references import STRATEGY_CATALOG, StrategyId, construct_strategy
from backend.engine.replay import (
    ScenarioConfig,
    apply_stop_modes_from_raw,
    build_shock_path,
    compute_portfolio_scenario_metrics,
)
from backend.services.analyzer import AnalyzeRequest, SleeveInput, run_analysis
from tests.conftest import make_fixture_crash_series, make_fixture_snapshot, make_fixture_stress_days


def test_priya_arithmetic(fixture_snapshot, fixture_crash, fixture_stress_days):
    """Priya: 3 x ₹66,000 = ₹1,98,000 allocated, ₹2,000 idle, nominal stop sum ₹39,600 > ₹30,000 by ₹9,600."""
    req = AnalyzeRequest(
        revision=1,
        capital_inr=200000,
        budget_inr=30000,
        existing=[
            SleeveInput(id=StrategyId.A, allocation_inr=66000, stop_pct=20),
            SleeveInput(id=StrategyId.B, allocation_inr=66000, stop_pct=20),
        ],
        candidate=SleeveInput(id=StrategyId.C, allocation_inr=66000, stop_pct=20),
    )
    rec, err = run_analysis(req, fixture_snapshot, fixture_crash, [], fixture_stress_days, 85.0, "an_priya")
    assert err is None and rec is not None
    assert rec.combined.allocated_inr == 198000
    assert rec.combined.idle_cash_inr == 2000
    assert rec.stop_baseline_paise == 39600 * 100
    assert rec.stop_baseline_paise - (req.budget_inr * 100) == 9600 * 100
    # Nominal stop sum does not dictate modelled replay loss
    assert rec.combined.stressed_loss_paise != rec.stop_baseline_paise


def test_matched_nominal_case():
    """3 x ₹45,000 x 20% = ₹27,000; if all hit exact 20% threshold + 3% drag, loss = ₹31,050."""
    t0 = datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc)
    ts = [t0, t0 + timedelta(minutes=1), t0 + timedelta(minutes=2)]
    raw_pnl = [0.0, -9000.0, -9000.0]  # Exact 20% of ₹45,000
    traces = [
        apply_stop_modes_from_raw(
            strategy_id=sid,
            strategy_name=f"Strat {sid.value}",
            allocation_inr=45000,
            stop_pct=20.0,
            raw_pnl_inr=raw_pnl,
            timestamps_utc=ts,
            stop_basis="peak",
            exit_delay_bars=0,
            extra_drag_pct_of_capital=3.0,
        )
        for sid in (StrategyId.A, StrategyId.B, StrategyId.C)
    ]
    port = compute_portfolio_scenario_metrics(traces, ts)
    assert port["ideal_loss_paise"] == 27000 * 100
    assert port["stressed_loss_paise"] == 31050 * 100


def test_shared_clock_earliest_tied_trough():
    """[0, -10, +3] and [0, +4, -9] -> combined [0, -6, -6], loss 6, earliest tie at index 1."""
    t0 = datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc)
    ts = [t0, t0 + timedelta(minutes=1), t0 + timedelta(minutes=2)]
    tr1 = apply_stop_modes_from_raw(StrategyId.A, "S1", 1000, 95, [0.0, -10.0, 3.0], ts, "peak", 0, 0)
    tr2 = apply_stop_modes_from_raw(StrategyId.B, "S2", 1000, 95, [0.0, 4.0, -9.0], ts, "peak", 0, 0)
    port = compute_portfolio_scenario_metrics([tr1, tr2], ts)
    assert port["stressed_loss_paise"] == 600  # ₹6.00
    assert port["worst_bar_index"] == 1
    assert port["worst_time_utc"] == ts[1]


def test_marginal_risk_negative():
    """Existing [0, -100, 0] + candidate [0, +40, -20] -> combined 60, marginal -40."""
    t0 = datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc)
    ts = [t0, t0 + timedelta(minutes=1), t0 + timedelta(minutes=2)]
    ex = apply_stop_modes_from_raw(StrategyId.A, "Ex", 1000, 95, [0.0, -100.0, 0.0], ts, "peak", 0, 0)
    ca = apply_stop_modes_from_raw(StrategyId.C, "Ca", 1000, 95, [0.0, 40.0, -20.0], ts, "peak", 0, 0)
    p_ex = compute_portfolio_scenario_metrics([ex], ts)
    p_comb = compute_portfolio_scenario_metrics([ex, ca], ts)
    assert p_ex["stressed_loss_paise"] == 10000
    assert p_comb["stressed_loss_paise"] == 6000
    assert p_comb["stressed_loss_paise"] - p_ex["stressed_loss_paise"] == -4000


def test_stop_gap_peak_vs_initial_basis():
    """A=₹10,000, equity [10000, 11000, 8400, 9500], 20% peak stop -> trigger ₹8,800, ideal ₹1,200, stressed ₹1,800; fixed initial never triggers."""
    t0 = datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc)
    ts = [t0 + timedelta(minutes=i) for i in range(4)]
    raw_pnl = [0.0, 1000.0, -1600.0, -500.0]

    peak_tr = apply_stop_modes_from_raw(StrategyId.A, "A", 10000, 20.0, raw_pnl, ts, "peak", 0, 2.0)
    assert peak_tr.triggered is True
    assert peak_tr.trigger_equity_paise == 8800 * 100
    assert peak_tr.ideal_worst_pnl_paise == -1200 * 100
    assert peak_tr.stressed_worst_pnl_paise == -1800 * 100
    assert peak_tr.signed_gap_paise == -400 * 100  # 8400 vs 8800
    assert peak_tr.extra_drag_paise == 200 * 100

    init_tr = apply_stop_modes_from_raw(StrategyId.A, "A", 10000, 20.0, raw_pnl, ts, "initial", 0, 2.0)
    assert init_tr.triggered is False
    assert init_tr.stressed_worst_pnl_paise == -1600 * 100


def test_black76_pricing_and_iv_solver(fixture_snapshot):
    """Put-call parity, expiry intrinsic, round-trip IV, short vs long sign, IV sensitivity, lot rounding, bad IV rejection."""
    F, K, T, sig = 50000.0, 48000.0, 7.0 / 365.0, 0.65
    c = black76_value(F, K, T, sig, is_call=True)
    p = black76_value(F, K, T, sig, is_call=False)
    assert abs((c - p) - (F - K)) < 1e-9

    # Expiry intrinsic
    assert black76_value(F, K, 0.0, sig, is_call=True) == 2000.0
    assert black76_value(F, K, 0.0, sig, is_call=False) == 0.0

    # Round-trip IV
    solved, err = solve_implied_volatility(c, F, K, T, is_call=True)
    assert err is None and solved is not None and abs(solved - sig) < 1e-6

    # Increasing IV increases both call and put value
    assert black76_value(F, K, T, sig + 0.10, True) > c
    assert black76_value(F, K, T, sig + 0.10, False) > p

    # Reject percentage-encoded IV (65 instead of 0.65) or arbitrage-violating mark
    bad_iv, _, bad_err = resolve_option_iv(c, 65.0, F, K, T, True)
    assert bad_iv is None and bad_err is not None
    arb_iv, arb_err = solve_implied_volatility(100.0, 50000.0, 40000.0, T, is_call=True)
    assert arb_iv is None and arb_err is not None

    # Short vs long Greeks sign
    res = black76_full(F, K, T, sig, is_call=True)
    assert res.delta > 0 and res.gamma > 0 and res.vega_per_1pct > 0

    # Lot rounding: too small allocation fails cleanly with min_workable_allocation_inr
    small = construct_strategy(StrategyId.A, 1000, 20.0, fixture_snapshot, 85.0)
    assert small.status == "below_minimum_lot"
    assert small.min_workable_allocation_inr > 1000


def test_conversion_exact_paise():
    """1 long lot of 0.001 BTC with +100 USD move earns ₹8.50 (850 paise) at 85 INR/USD; short reverses."""
    inr_per_usd = 85.0
    long_pnl = +1 * 0.001 * 100.0 * inr_per_usd
    short_pnl = -1 * 0.001 * 100.0 * inr_per_usd
    assert to_paise(long_pnl) == 850
    assert to_paise(short_pnl) == -850


def test_overlap_identical_disjoint_and_withhold(fixture_snapshot, fixture_stress_days):
    """Identical strategies -> effective count ~1; disjoint -> m; insufficient days -> withheld."""
    c_a = construct_strategy(StrategyId.A, 66000, 20, fixture_snapshot, 85.0)
    c_b = c_a.model_copy(update={"strategy_id": StrategyId.B})
    rep_same = compute_overlap_matrix([c_a, c_b], fixture_stress_days, 20.0, 85.0)
    assert rep_same.status == "ok" and rep_same.effective_count is not None
    assert abs(rep_same.effective_count - 1.0) < 1e-3

    # Insufficient stress days (< 8)
    rep_few = compute_overlap_matrix([c_a, c_b], fixture_stress_days[:5], 20.0, 85.0)
    assert rep_few.status == "withheld"

    # Direct disjoint loss vector math check: 2 strategies, 8 days, alternating losses
    # Using opposite-direction BTC Trend & Long Put on alternating up/down days
    alt_days = []
    base = datetime(2025, 11, 1, 10, 0, tzinfo=timezone.utc)
    for i in range(8):
        ws = base + timedelta(days=i)
        ret = -0.06 if i % 2 == 0 else +0.06
        alt_days.append(
            fixture_stress_days[0].model_copy(
                update={
                    "day_utc": ws.strftime("%Y-%m-%d"),
                    "window_start_utc": ws,
                    "window_end_utc": ws + timedelta(hours=2),
                    "btc_2h_return": ret,
                    "eth_2h_return": ret,
                }
            )
        )
    # Long perp (D with 12h >= 48h) vs Put buyer (E): E loses only on up days (wait, or long perp loses on down days, short perp loses on up days)
    long_d = construct_strategy(StrategyId.D, 66000, 20, fixture_snapshot, 85.0, hourly_btc=[])
    short_d_legs = [long_d.legs[0].model_copy(update={"side": "sell", "side_sign": -1, "signed_units": -long_d.legs[0].signed_units})]
    short_d = long_d.model_copy(update={"strategy_id": StrategyId.B, "legs": short_d_legs})
    rep_disjoint = compute_overlap_matrix([long_d, short_d], alt_days, 0.0, 85.0)
    assert rep_disjoint.status == "ok" and rep_disjoint.effective_count is not None
    assert abs(rep_disjoint.effective_count - 2.0) < 1e-3

    # Zero-loss abstention: both strategies gain on all days
    up_days = [d.model_copy(update={"btc_2h_return": 0.05, "eth_2h_return": 0.05}) for d in alt_days]
    rep_zero = compute_overlap_matrix([long_d, long_d.model_copy(update={"strategy_id": StrategyId.B})], up_days, 0.0, 85.0)
    assert rep_zero.status == "withheld"


def test_thresholds_edges_and_budget_invariance(fixture_snapshot, fixture_crash, fixture_stress_days):
    """Exact paise boundary, level cutoffs, and budget changes leave raw loss unchanged."""
    assert rate_risk_level(2499, 10000, True)[0] == "Low"
    assert rate_risk_level(2500, 10000, True)[0] == "Moderate"
    assert rate_risk_level(5000, 10000, True)[0] == "Elevated"
    assert rate_risk_level(8000, 10000, True)[0] == "High"
    assert rate_risk_level(10000, 10000, True)[0] == "High"  # equality within budget
    assert rate_risk_level(10001, 10000, True)[0] == "Very high"  # 1 paise over
    assert rate_risk_level(5000, 10000, False)[0] == "Not enough evidence"

    # Invalid budget rejected
    with pytest.raises(Exception):
        AnalyzeRequest(
            revision=1,
            capital_inr=100000,
            budget_inr=0,
            existing=[SleeveInput(id=StrategyId.A, allocation_inr=50000, stop_pct=20)],
        )
    with pytest.raises(Exception):
        AnalyzeRequest(
            revision=1,
            capital_inr=100000,
            budget_inr=150000,
            existing=[SleeveInput(id=StrategyId.A, allocation_inr=50000, stop_pct=20)],
        )

    # Budget change leaves raw stressed loss unchanged
    req1 = AnalyzeRequest(
        revision=1,
        capital_inr=200000,
        budget_inr=1000,
        existing=[SleeveInput(id=StrategyId.A, allocation_inr=66000, stop_pct=20)],
    )
    req2 = req1.model_copy(update={"budget_inr": 50000})
    r1, _ = run_analysis(req1, fixture_snapshot, fixture_crash, [], fixture_stress_days, 85.0, "a1")
    r2, _ = run_analysis(req2, fixture_snapshot, fixture_crash, [], fixture_stress_days, 85.0, "a2")
    assert r1 is not None and r2 is not None
    assert r1.combined.stressed_loss_paise == r2.combined.stressed_loss_paise
    assert r1.combined.breaches_budget != r2.combined.breaches_budget


def test_live_dependency_and_name_invariance(fixture_crash, fixture_stress_days):
    """Changing live snapshot prices/IV changes leg values, fingerprints, and replay losses; changing name changes nothing."""
    snap1 = make_fixture_snapshot(btc_fwd=45000.0, btc_iv=0.50)
    snap2 = make_fixture_snapshot(btc_fwd=65000.0, btc_iv=0.95)
    req = AnalyzeRequest(
        revision=1,
        capital_inr=200000,
        budget_inr=30000,
        existing=[SleeveInput(id=StrategyId.A, allocation_inr=66000, stop_pct=20)],
        candidate=SleeveInput(id=StrategyId.C, allocation_inr=66000, stop_pct=20),
    )
    r1, _ = run_analysis(req, snap1, fixture_crash, [], fixture_stress_days, 85.0, "s1")
    r2, _ = run_analysis(req, snap2, fixture_crash, [], fixture_stress_days, 85.0, "s2")
    assert r1 is not None and r2 is not None
    assert r1.instrument_legs[0]["entry_mark_usd"] != r2.instrument_legs[0]["entry_mark_usd"]
    assert r1.fingerprints[0].pnl_iv_plus_10_paise != r2.fingerprints[0].pnl_iv_plus_10_paise
    assert r1.combined.no_stop_loss_paise != r2.combined.no_stop_loss_paise

    # Fingerprint logic is independent of strategy name
    c1 = construct_strategy(StrategyId.C, 66000, 20, snap1, 85.0)
    c1_renamed = c1.model_copy(update={"strategy_name": "Totally Renamed Conservative Income"})
    fp1 = compute_fingerprint(c1, 85.0)
    fp2 = compute_fingerprint(c1_renamed, 85.0)
    assert fp1.classification_label == fp2.classification_label
    assert fp1.pnl_iv_plus_10_paise == fp2.pnl_iv_plus_10_paise
