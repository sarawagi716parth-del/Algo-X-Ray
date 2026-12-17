"""2,000-path paired 2-hour block-bootstrap ES99 view from verified 90d hourly Delta marks."""

from __future__ import annotations

import time
from typing import Any

import numpy as np

from backend.delta.models import CandleBar, ContractKind
from backend.engine.pricing import SECONDS_PER_YEAR, norm_cdf, to_paise
from backend.engine.references import StrategyConstruction
from backend.engine.replay import ScenarioConfig

ES99_DEFAULT_SEED = 20261217
ES99_NUM_PATHS = 2000


def _vec_black76(F: np.ndarray, K: float, T: float, sigma: np.ndarray, is_call: bool) -> np.ndarray:
    if T <= 0:
        return np.maximum(0.0, F - K) if is_call else np.maximum(0.0, K - F)
    sqrt_t = np.sqrt(T)
    vs = sigma * sqrt_t
    d1 = (np.log(F / K) + 0.5 * (sigma ** 2) * T) / vs
    d2 = d1 - vs
    # Vectorized normal CDF via scipy.special.ndtr if available, else math.erf vectorize
    from scipy.special import ndtr
    if is_call:
        return np.maximum(0.0, F * ndtr(d1) - K * ndtr(d2))
    return np.maximum(0.0, K * ndtr(-d2) - F * ndtr(-d1))


def compute_block_bootstrap_es99(
    constructions: list[StrategyConstruction],
    hourly_btc: list[CandleBar],
    hourly_eth: list[CandleBar],
    scenario: ScenarioConfig,
    inr_per_usd: float,
    num_paths: int = ES99_NUM_PATHS,
    seed: int = ES99_DEFAULT_SEED,
    jump_pct: float = -10.0,
    jump_prob: float = 0.05,
) -> dict[str, Any]:
    """Resample paired contiguous 2-hour hourly blocks, superimpose declared jump, apply stops, report ES99."""
    t0 = time.perf_counter()
    active = [c for c in constructions if c.status == "ok" and c.allocation_inr > 0]
    if not active:
        return {"available": False, "reason": "No active strategy sleeves."}

    n_bars = min(len(hourly_btc), len(hourly_eth))
    if n_bars < 24:
        return {"available": False, "reason": f"Inadequate hourly history ({n_bars} bars); ES99 omitted."}

    # Build contiguous 2-hour blocks (t0 -> t1 -> t2, where each step is 1 hour = 3600s)
    btc_closes = np.array([b.close for b in hourly_btc[:n_bars]], dtype=float)
    eth_closes = np.array([e.close for e in hourly_eth[:n_bars]], dtype=float)
    ts = [b.timestamp for b in hourly_btc[:n_bars]]

    valid_starts = [
        i
        for i in range(n_bars - 2)
        if ts[i + 1] - ts[i] == 3600 and ts[i + 2] - ts[i + 1] == 3600
    ]
    if len(valid_starts) < 12:
        return {"available": False, "reason": "Insufficient contiguous 2-hour hourly blocks."}

    rng = np.random.default_rng(seed)
    sampled_idx = rng.choice(valid_starts, size=num_paths, replace=True)

    # Ratios at [0, 1h, 2h] -> shape (num_paths, 3)
    btc_r = np.column_stack([
        np.ones(num_paths),
        btc_closes[sampled_idx + 1] / btc_closes[sampled_idx],
        btc_closes[sampled_idx + 2] / btc_closes[sampled_idx],
    ])
    eth_r = np.column_stack([
        np.ones(num_paths),
        eth_closes[sampled_idx + 1] / eth_closes[sampled_idx],
        eth_closes[sampled_idx + 2] / eth_closes[sampled_idx],
    ])

    # Superimpose common jump at 2h (or 1h) with declared probability
    jump_mask = rng.random(num_paths) < jump_prob
    j_mult = 1.0 + (jump_pct / 100.0)
    btc_r[jump_mask, 1:] *= j_mult
    eth_r[jump_mask, 1:] *= j_mult

    iv_max = scenario.iv_add_points / 100.0
    btc_iv_bump = iv_max * np.minimum(1.0, np.abs(btc_r - 1.0) / 0.10)
    eth_iv_bump = iv_max * np.minimum(1.0, np.abs(eth_r - 1.0) / 0.10)

    port_stressed = np.zeros((num_paths, 3), dtype=float)
    d = scenario.extra_drag_pct_of_capital / 100.0

    for c in active:
        sleeve_raw = np.zeros((num_paths, 3), dtype=float)
        for leg in c.legs:
            r_mat = btc_r if leg.underlying == "BTC" else eth_r
            iv_mat = btc_iv_bump if leg.underlying == "BTC" else eth_iv_bump
            if leg.contract_type == ContractKind.PERPETUAL:
                f0 = leg.entry_forward_usd
                sleeve_raw += leg.signed_units * (f0 * r_mat - f0) * inr_per_usd
            else:
                assert leg.strike_price is not None and leg.expiry_seconds is not None and leg.initial_iv is not None
                is_call = leg.contract_type == ContractKind.CALL
                v0 = leg.model_entry_value_usd
                for step in (1, 2):
                    rem_sec = max(0.0, leg.expiry_seconds - step * 3600.0)
                    t_y = rem_sec / SECONDS_PER_YEAR
                    f_s = leg.entry_forward_usd * r_mat[:, step]
                    sig_s = np.maximum(0.0001, leg.initial_iv + iv_mat[:, step])
                    v_s = _vec_black76(f_s, leg.strike_price, t_y, sig_s, is_call)
                    sleeve_raw[:, step] += leg.signed_units * (v_s - v0) * inr_per_usd

        # Vectorized stop application at 1h resolution (no delay beyond bar, drag d*A on trigger)
        A = float(c.allocation_inr)
        p = c.stop_pct / 100.0
        eq = A + sleeve_raw
        sleeve_stressed = sleeve_raw.copy()
        if scenario.stop_basis == "peak":
            peak1 = np.maximum(A, eq[:, 1])
            trig1 = eq[:, 1] <= A * (1.0 - p)
            trig2 = (~trig1) & (eq[:, 2] <= peak1 * (1.0 - p))
        else:
            trig1 = eq[:, 1] <= A * (1.0 - p)
            trig2 = (~trig1) & (eq[:, 2] <= A * (1.0 - p))

        exit1 = sleeve_raw[:, 1] - d * A
        sleeve_stressed[trig1, 1] = exit1[trig1]
        sleeve_stressed[trig1, 2] = exit1[trig1]
        sleeve_stressed[trig2, 2] = sleeve_raw[trig2, 2] - d * A
        port_stressed += sleeve_stressed

    losses = np.maximum(0.0, -np.min(port_stressed, axis=1))
    sorted_losses = np.sort(losses)[::-1]
    tail_n = max(1, int(np.ceil(0.01 * num_paths)))
    es99_inr = float(np.mean(sorted_losses[:tail_n]))
    median_inr = float(np.median(losses))
    worst_inr = float(sorted_losses[0])
    tail_cutoff_inr = float(sorted_losses[tail_n - 1])

    # Build 20-bin histogram of actual simulated losses with worst 1% tail flagged
    max_loss_hist = max(1.0, worst_inr)
    counts, edges = np.histogram(losses, bins=20, range=(0.0, max_loss_hist))
    histogram = [
        {
            "bin_start_paise": to_paise(float(edges[i])),
            "bin_end_paise": to_paise(float(edges[i + 1])),
            "count": int(counts[i]),
            "is_tail_1pct": float(edges[i + 1]) >= tail_cutoff_inr and int(counts[i]) > 0,
        }
        for i in range(len(counts))
    ]

    return {
        "available": True,
        "num_paths": num_paths,
        "distinct_blocks": len(valid_starts),
        "bar_interval": "1h",
        "historical_start_utc": hourly_btc[0].time_utc.isoformat(),
        "historical_end_utc": hourly_btc[n_bars - 1].time_utc.isoformat(),
        "seed": seed,
        "jump_pct": jump_pct,
        "jump_prob": jump_prob,
        "es99_loss_paise": to_paise(es99_inr),
        "median_loss_paise": to_paise(median_inr),
        "worst_path_loss_paise": to_paise(worst_inr),
        "tail_cutoff_paise": to_paise(tail_cutoff_inr),
        "tail_path_count": tail_n,
        "histogram": histogram,
        "compute_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "note": (
            f"Exploratory {num_paths:,}-path paired 2-hour block bootstrap from {len(valid_starts)} verified 1h blocks "
            f"(seed={seed}, common {jump_pct:+.0f}% jump at {jump_prob*100:.0f}% prob). "
            "Resampling does not create new independent crash evidence and is kept separate from the historical gate."
        ),
    }
