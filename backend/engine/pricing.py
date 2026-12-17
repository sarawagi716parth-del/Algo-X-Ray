"""Black-76 option pricing (r=0), analytical Greeks, IV solver, and paise rounding."""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from scipy.optimize import brentq

SECONDS_PER_YEAR = 365.0 * 86400.0
_INV_SQRT_2PI = 1.0 / math.sqrt(2.0 * math.pi)
_INV_SQRT_2 = 1.0 / math.sqrt(2.0)


def to_paise(inr_amount: float) -> int:
    """Round float INR amount to exact integer paise consistently (half-up)."""
    if not math.isfinite(inr_amount):
        raise ValueError(f"Non-finite INR amount: {inr_amount}")
    d = Decimal(str(round(inr_amount, 6)))
    return int((d * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def norm_cdf(x: float) -> float:
    return 0.5 * math.erfc(-x * _INV_SQRT_2)


def norm_pdf(x: float) -> float:
    return _INV_SQRT_2PI * math.exp(-0.5 * x * x)


@dataclass(frozen=True)
class Black76Result:
    price: float
    delta: float
    gamma: float
    vega_per_vol_unit: float
    vega_per_1pct: float
    theta_per_day: float


def black76_value(forward: float, strike: float, time_years: float, sigma: float, is_call: bool) -> float:
    """Compute Black-76 option value at r=0."""
    if forward <= 0 or strike <= 0:
        raise ValueError("Forward and strike must be positive")
    if time_years <= 0 or sigma <= 0:
        return max(0.0, forward - strike) if is_call else max(0.0, strike - forward)

    vol_sqrt_t = sigma * math.sqrt(time_years)
    if vol_sqrt_t <= 1e-12:
        return max(0.0, forward - strike) if is_call else max(0.0, strike - forward)

    d1 = (math.log(forward / strike) + 0.5 * sigma * sigma * time_years) / vol_sqrt_t
    d2 = d1 - vol_sqrt_t
    if is_call:
        return max(0.0, forward * norm_cdf(d1) - strike * norm_cdf(d2))
    return max(0.0, strike * norm_cdf(-d2) - forward * norm_cdf(-d1))


def black76_full(forward: float, strike: float, time_years: float, sigma: float, is_call: bool) -> Black76Result:
    """Compute Black-76 value and analytical Greeks at r=0."""
    if forward <= 0 or strike <= 0:
        raise ValueError("Forward and strike must be positive")
    if time_years <= 0 or sigma <= 0:
        intrinsic = max(0.0, forward - strike) if is_call else max(0.0, strike - forward)
        if forward > strike:
            c_delta = 1.0
        elif forward < strike:
            c_delta = 0.0
        else:
            c_delta = 0.5
        delta = c_delta if is_call else c_delta - 1.0
        return Black76Result(
            price=intrinsic,
            delta=delta,
            gamma=0.0,
            vega_per_vol_unit=0.0,
            vega_per_1pct=0.0,
            theta_per_day=0.0,
        )

    sqrt_t = math.sqrt(time_years)
    vol_sqrt_t = sigma * sqrt_t
    if vol_sqrt_t <= 1e-12:
        return black76_full(forward, strike, 0.0, sigma, is_call)

    d1 = (math.log(forward / strike) + 0.5 * sigma * sigma * time_years) / vol_sqrt_t
    d2 = d1 - vol_sqrt_t
    nd1 = norm_cdf(d1)
    nd2 = norm_cdf(d2)
    pdf_d1 = norm_pdf(d1)

    if is_call:
        price = max(0.0, forward * nd1 - strike * nd2)
        delta = nd1
    else:
        price = max(0.0, strike * norm_cdf(-d2) - forward * norm_cdf(-d1))
        delta = nd1 - 1.0

    gamma = pdf_d1 / (forward * vol_sqrt_t)
    vega_unit = forward * pdf_d1 * sqrt_t
    theta_per_year = -(forward * pdf_d1 * sigma) / (2.0 * sqrt_t)

    return Black76Result(
        price=price,
        delta=delta,
        gamma=gamma,
        vega_per_vol_unit=vega_unit,
        vega_per_1pct=vega_unit * 0.01,
        theta_per_day=theta_per_year / 365.0,
    )


def solve_implied_volatility(
    mark_price: float,
    forward: float,
    strike: float,
    time_years: float,
    is_call: bool,
    tick_size: float = 0.1,
) -> tuple[float | None, str | None]:
    """Solve Black-76 implied volatility using bounded Brent root-finding.

    Returns (iv, error_reason). Rejects arbitrage-inconsistent or unsolvable marks.
    """
    if mark_price <= 0 or forward <= 0 or strike <= 0 or time_years <= 0:
        return None, "nonpositive_inputs_for_iv"

    intrinsic = max(0.0, forward - strike) if is_call else max(0.0, strike - forward)
    upper = forward if is_call else strike
    # Allow tiny forward-proxy basis tolerance (e.g. perp vs option forward)
    basis_tol = max(tick_size * 2.0, 0.002 * forward)

    if mark_price < intrinsic - basis_tol:
        return None, f"mark_below_intrinsic({mark_price:.2f}<{intrinsic:.2f})"
    if mark_price > upper + basis_tol:
        return None, f"mark_above_upper_bound({mark_price:.2f}>{upper:.2f})"

    # Clamp slightly inside bounds if within basis tolerance
    target_price = max(intrinsic + 1e-6, min(upper - 1e-6, mark_price))

    def obj(vol: float) -> float:
        return black76_value(forward, strike, time_years, vol, is_call) - target_price

    lo, hi = 1e-4, 5.0
    f_lo = obj(lo)
    f_hi = obj(hi)
    if f_lo > 0:
        return None, "mark_at_zero_extrinsic"
    if f_hi < 0:
        return None, "iv_above_500pct_bound"

    iv = float(brentq(obj, lo, hi, xtol=1e-7, maxiter=100))
    repriced = black76_value(forward, strike, time_years, iv, is_call)
    tol = max(tick_size * 2.0, 1e-3 * target_price, 0.05)
    if abs(repriced - target_price) > tol:
        return None, "iv_repricing_tolerance_failed"
    return iv, None


def resolve_option_iv(
    mark_price: float,
    reported_mark_iv: float | None,
    forward: float,
    strike: float,
    time_years: float,
    is_call: bool,
    tick_size: float = 0.1,
) -> tuple[float | None, str, str | None]:
    """Resolve validated initial IV for an option leg.

    Returns (sigma_0, iv_source, error_reason).
    Checks reported_mark_iv (must be decimal fraction in (0.005, 5.0]) and verifies repricing,
    or solves via Brentq against observed mark_price.
    """
    if reported_mark_iv is not None:
        if reported_mark_iv > 5.0 or reported_mark_iv <= 0.001:
            return None, "rejected", f"invalid_reported_iv_unit:{reported_mark_iv}"
        model_px = black76_value(forward, strike, time_years, reported_mark_iv, is_call)
        # Allow small forward basis difference between perp mark and option forward
        basis_tol = max(tick_size * 5.0, 0.005 * forward, 0.02 * mark_price)
        if abs(model_px - mark_price) <= basis_tol:
            return reported_mark_iv, "delta_mark_iv", None

    solved_iv, err = solve_implied_volatility(mark_price, forward, strike, time_years, is_call, tick_size=tick_size)
    if solved_iv is not None:
        return solved_iv, "solved_from_mark", None

    if reported_mark_iv is not None and 0.005 <= reported_mark_iv <= 5.0:
        # If mark is near deep ITM intrinsic where solver is insensitive, validate intrinsic consistency
        intrinsic = max(0.0, forward - strike) if is_call else max(0.0, strike - forward)
        if mark_price >= intrinsic - max(tick_size * 5.0, 0.005 * forward):
            return reported_mark_iv, "delta_mark_iv_anchored", None

    return None, "missing", err or "unsolvable_iv"
