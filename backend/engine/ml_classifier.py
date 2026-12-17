"""Gradient-boosted exposure classifier (observational only, never alters order gate)."""

from __future__ import annotations

import json
import math
import time
import tracemalloc
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from backend.delta.models import CandleBar
from backend.engine.pricing import SECONDS_PER_YEAR, black76_full, black76_value

CLASS_NAMES = [
    "Short volatility",
    "Long volatility",
    "Directional",
    "Flat / Mixed",
]

FEATURE_NAMES = [
    "delta_norm",
    "abs_delta_norm",
    "gamma_norm",
    "vega_1pt_norm",
    "pnl_up_5pct_norm",
    "pnl_dn_5pct_norm",
    "pnl_iv_10_norm",
    "asymmetry_norm",
]

FIXED_SEED = 42
CONFIDENCE_ABSTAIN_THRESHOLD = 0.75
OOD_ZSCORE_THRESHOLD = 5.0


def _rule_label_from_bumps(pnl_up: float, pnl_dn: float, pnl_iv10: float, alloc: float) -> int:
    """Deterministic rule ground-truth label matching Section 5 exposure logic."""
    tol = max(1.0, 0.0001 * alloc)
    avg_ud = 0.5 * (pnl_up + pnl_dn)
    if pnl_iv10 < -tol and avg_ud < -tol:
        return 0  # Short volatility
    if pnl_iv10 > tol and avg_ud > tol:
        return 1  # Long volatility
    if (pnl_up > tol and pnl_dn < -tol) or (pnl_up < -tol and pnl_dn > tol):
        return 2  # Directional
    return 3  # Flat / Mixed


def _synthesize_position_features(
    fwd: float,
    archetype: str,
    alloc_inr: float,
    expiry_days: float,
    iv: float,
    strike_offset: float,
    iv_obs_noise: float = 0.0,
    inr_per_usd: float = 85.0,
) -> tuple[list[float], int]:
    """Instantiate varied multi-leg positions at a real historical forward.

    Ground-truth label comes from clean repricing; features reflect observed market sensitivities
    (with optional IV observation noise in held-out stress evaluation to avoid trivial tautology).
    """
    t_y = (expiry_days * 86400.0) / SECONDS_PER_YEAR
    base_unit = alloc_inr / (inr_per_usd * fwd)

    legs: list[tuple[str, float, float, float]] = []
    if archetype == "short_straddle":
        legs = [("call", -2.0 * base_unit, fwd, iv), ("put", -2.0 * base_unit, fwd, iv)]
    elif archetype == "short_strangle":
        legs = [
            ("put", -2.0 * base_unit, fwd * (1.0 - strike_offset), iv),
            ("call", -2.0 * base_unit, fwd * (1.0 + strike_offset), iv),
        ]
    elif archetype == "hybrid_short_strangle_perp":
        legs = [
            ("put", -2.0 * base_unit, fwd * (1.0 - strike_offset), iv),
            ("call", -2.0 * base_unit, fwd * (1.0 + strike_offset), iv),
            ("perp", +0.25 * base_unit, fwd, iv),
        ]
    elif archetype == "hybrid_boundary_ratio":
        # Boundary case where directional perp partially offsets short-vol convexity
        legs = [
            ("put", -0.6 * base_unit, fwd * (1.0 - strike_offset), iv),
            ("call", -0.6 * base_unit, fwd * (1.0 + strike_offset), iv),
            ("perp", +1.4 * base_unit, fwd, iv),
        ]
    elif archetype == "long_put":
        legs = [("put", +1.0 * base_unit, fwd * (1.0 - strike_offset * 0.5), iv)]
    elif archetype == "long_straddle":
        legs = [("call", +1.0 * base_unit, fwd, iv), ("put", +1.0 * base_unit, fwd, iv)]
    elif archetype == "collar_mixed":
        legs = [
            ("perp", +0.5 * base_unit, fwd, iv),
            ("put", +0.5 * base_unit, fwd * (1.0 - strike_offset), iv),
            ("call", -0.5 * base_unit, fwd * (1.0 + strike_offset), iv),
        ]
    elif archetype == "long_perp":
        legs = [("perp", +1.0 * base_unit, fwd, iv)]
    elif archetype == "short_perp":
        legs = [("perp", -1.0 * base_unit, fwd, iv)]
    else:
        legs = [("perp", +0.002 * base_unit, fwd, iv)]

    # Clean labels
    clean_up = 0.0
    clean_dn = 0.0
    clean_iv10 = 0.0
    # Observed features (with optional IV measurement noise)
    delta_units = 0.0
    gamma_units = 0.0
    vega_1pt_inr = 0.0
    obs_up = 0.0
    obs_dn = 0.0
    obs_iv10 = 0.0

    for kind, signed_u, k, sig in legs:
        if kind == "perp":
            delta_units += signed_u
            du = signed_u * (fwd * 1.05 - fwd) * inr_per_usd
            dd = signed_u * (fwd * 0.95 - fwd) * inr_per_usd
            clean_up += du
            clean_dn += dd
            obs_up += du
            obs_dn += dd
        else:
            is_call = kind == "call"
            v0_c = black76_value(fwd, k, t_y, sig, is_call)
            clean_up += signed_u * (black76_value(fwd * 1.05, k, t_y, sig, is_call) - v0_c) * inr_per_usd
            clean_dn += signed_u * (black76_value(fwd * 0.95, k, t_y, sig, is_call) - v0_c) * inr_per_usd
            clean_iv10 += signed_u * (black76_value(fwd, k, t_y, sig + 0.10, is_call) - v0_c) * inr_per_usd

            sig_obs = max(0.05, sig + iv_obs_noise)
            res0 = black76_full(fwd, k, t_y, sig_obs, is_call)
            delta_units += signed_u * res0.delta
            gamma_units += signed_u * res0.gamma
            vega_1pt_inr += signed_u * res0.vega_per_1pct * inr_per_usd
            v0_o = res0.price
            obs_up += signed_u * (black76_value(fwd * 1.05, k, t_y, sig_obs, is_call) - v0_o) * inr_per_usd
            obs_dn += signed_u * (black76_value(fwd * 0.95, k, t_y, sig_obs, is_call) - v0_o) * inr_per_usd
            obs_iv10 += signed_u * (black76_value(fwd, k, t_y, sig_obs + 0.10, is_call) - v0_o) * inr_per_usd

    delta_norm = (delta_units * fwd * inr_per_usd) / alloc_inr
    gamma_norm = (gamma_units * (fwd ** 2) * inr_per_usd) / alloc_inr
    vega_norm = vega_1pt_inr / alloc_inr
    up_norm = obs_up / alloc_inr
    dn_norm = obs_dn / alloc_inr
    iv_norm = obs_iv10 / alloc_inr
    asym_norm = up_norm - dn_norm

    feats = [
        delta_norm,
        abs(delta_norm),
        gamma_norm,
        vega_norm,
        up_norm,
        dn_norm,
        iv_norm,
        asym_norm,
    ]
    label = _rule_label_from_bumps(clean_up, clean_dn, clean_iv10, alloc_inr)
    return feats, label


def build_feature_vector_from_fingerprint(
    delta_btc: float,
    delta_eth: float,
    gamma_btc: float,
    gamma_eth: float,
    btc_fwd: float,
    eth_fwd: float,
    vega_1pt_inr: float,
    pnl_up_5pct_inr: float,
    pnl_dn_5pct_inr: float,
    pnl_iv10_inr: float,
    alloc_inr: float,
    inr_per_usd: float = 85.0,
) -> list[float]:
    """Build identical normalized sensitivity feature vector for live strategy inference."""
    a = max(1.0, float(alloc_inr))
    delta_norm = ((delta_btc * btc_fwd + delta_eth * eth_fwd) * inr_per_usd) / a
    gamma_norm = ((gamma_btc * (btc_fwd ** 2) + gamma_eth * (eth_fwd ** 2)) * inr_per_usd) / a
    vega_norm = vega_1pt_inr / a
    up_norm = pnl_up_5pct_inr / a
    dn_norm = pnl_dn_5pct_inr / a
    iv_norm = pnl_iv10_inr / a
    return [
        delta_norm,
        abs(delta_norm),
        gamma_norm,
        vega_norm,
        up_norm,
        dn_norm,
        iv_norm,
        up_norm - dn_norm,
    ]


def train_and_evaluate_classifier(
    hourly_btc: list[CandleBar],
    hourly_eth: list[CandleBar],
    model_dir: Path,
) -> dict[str, Any]:
    """Train HistGradientBoostingClassifier on chronological train split and held-out parameter families."""
    if len(hourly_btc) < 72 or len(hourly_eth) < 72:
        raise ValueError("Require at least 72 hourly bars to train and chronologically validate classifier.")

    model_dir.mkdir(parents=True, exist_ok=True)
    tracemalloc.start()
    t_start = time.perf_counter()

    # Chronological 70% train / 30% held-out test split (sample every 6 hours to keep market states distinct)
    n = min(len(hourly_btc), len(hourly_eth))
    split_idx = int(n * 0.70)
    train_bars = [hourly_btc[i].close for i in range(0, split_idx, 6)] + [hourly_eth[i].close for i in range(0, split_idx, 12)]
    test_bars = [hourly_btc[i].close for i in range(split_idx, n, 6)] + [hourly_eth[i].close for i in range(split_idx, n, 12)]

    archetypes = [
        "short_straddle",
        "short_strangle",
        "hybrid_short_strangle_perp",
        "hybrid_boundary_ratio",
        "long_put",
        "long_straddle",
        "collar_mixed",
        "long_perp",
        "short_perp",
        "flat",
    ]

    # Separate parameter families between train and held-out test
    train_params = [
        (exp, iv, off, alloc)
        for exp in (2.0, 4.0, 7.0, 10.0)
        for iv in (0.45, 0.65, 0.85)
        for off in (0.02, 0.04)
        for alloc in (45000.0, 66000.0)
    ]
    test_params = [
        (exp, iv, off, alloc)
        for exp in (3.0, 5.5, 12.0)
        for iv in (0.55, 0.75, 0.95)
        for off in (0.03, 0.05)
        for alloc in (55000.0, 75000.0)
    ]

    rng = np.random.default_rng(FIXED_SEED)

    X_train_list: list[list[float]] = []
    y_train_list: list[int] = []
    for idx_f, fwd in enumerate(train_bars):
        chosen = [train_params[(idx_f * 7 + k) % len(train_params)] for k in range(12)]
        for exp, iv, off, alloc in chosen:
            for arch in archetypes:
                noise = float(rng.normal(0.0, 0.015))
                feats, lbl = _synthesize_position_features(fwd, arch, alloc, exp, iv, off, iv_obs_noise=noise)
                X_train_list.append(feats)
                y_train_list.append(lbl)

    X_test_list: list[list[float]] = []
    y_test_list: list[int] = []
    test_meta: list[dict[str, Any]] = []
    for idx_f, fwd in enumerate(test_bars):
        chosen = [test_params[(idx_f * 5 + k) % len(test_params)] for k in range(10)]
        for exp, iv, off, alloc in chosen:
            for arch in archetypes:
                noise = float(rng.normal(0.0, 0.03))
                feats, lbl = _synthesize_position_features(fwd, arch, alloc, exp, iv, off, iv_obs_noise=noise)
                X_test_list.append(feats)
                y_test_list.append(lbl)
                test_meta.append({"archetype": arch, "fwd": round(fwd, 2), "exp_d": exp, "iv": iv, "off": off})

    X_train = np.array(X_train_list, dtype=float)
    y_train = np.array(y_train_list, dtype=int)
    X_test = np.array(X_test_list, dtype=float)
    y_test = np.array(y_test_list, dtype=int)

    # Train HistGradientBoostingClassifier + baselines
    gbdt = HistGradientBoostingClassifier(
        max_iter=80,
        max_depth=4,
        learning_rate=0.08,
        random_state=FIXED_SEED,
    )
    gbdt.fit(X_train, y_train)
    train_ms = (time.perf_counter() - t_start) * 1000.0

    # Linear logistic baseline and majority dummy baseline
    logreg = make_pipeline(StandardScaler(), LogisticRegression(max_iter=500, random_state=FIXED_SEED))
    logreg.fit(X_train, y_train)
    dummy = DummyClassifier(strategy="most_frequent")
    dummy.fit(X_train, y_train)

    # Benchmark inference latency
    t_inf0 = time.perf_counter()
    y_pred = gbdt.predict(X_test)
    y_prob = gbdt.predict_proba(X_test)
    inf_total_ms = (time.perf_counter() - t_inf0) * 1000.0
    inf_per_sample_ms = inf_total_ms / max(1, len(X_test))

    y_pred_logreg = logreg.predict(X_test)
    y_pred_dummy = dummy.predict(X_test)

    _, peak_mem_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    macro_f1 = float(f1_score(y_test, y_pred, average="macro", zero_division=0))
    acc = float(accuracy_score(y_test, y_pred))
    logreg_f1 = float(f1_score(y_test, y_pred_logreg, average="macro", zero_division=0))
    dummy_f1 = float(f1_score(y_test, y_pred_dummy, average="macro", zero_division=0))
    cm = confusion_matrix(y_test, y_pred, labels=[0, 1, 2, 3]).tolist()
    support = {CLASS_NAMES[c]: int(np.sum(y_test == c)) for c in range(4)}

    # Collect sample failure cases if any
    failures: list[dict[str, Any]] = []
    for idx in range(len(y_test)):
        if y_pred[idx] != y_test[idx]:
            failures.append({
                **test_meta[idx],
                "true_label": CLASS_NAMES[int(y_test[idx])],
                "pred_label": CLASS_NAMES[int(y_pred[idx])],
                "confidence": round(float(np.max(y_prob[idx])), 4),
            })
            if len(failures) >= 5:
                break

    feat_mean = np.mean(X_train, axis=0).tolist()
    feat_std = np.maximum(1e-6, np.std(X_train, axis=0)).tolist()

    artifact = {
        "model": gbdt,
        "feature_names": FEATURE_NAMES,
        "class_names": CLASS_NAMES,
        "feat_mean": feat_mean,
        "feat_std": feat_std,
        "seed": FIXED_SEED,
        "trained_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    model_path = model_dir / "exposure_gbdt.joblib"
    joblib.dump(artifact, model_path)

    report = {
        "model_type": "HistGradientBoostingClassifier (scikit-learn)",
        "seed": FIXED_SEED,
        "trained_at_utc": artifact["trained_at_utc"],
        "train_date_range": f"{hourly_btc[0].time_utc.date()} to {hourly_btc[split_idx - 1].time_utc.date()}",
        "test_date_range": f"{hourly_btc[split_idx].time_utc.date()} to {hourly_btc[n - 1].time_utc.date()}",
        "held_out_parameter_families": "expiry {3d, 5.5d, 12d}, IV {55%, 75%, 95%}, offsets {3%, 5%}, alloc {55k, 75k}",
        "features_used": FEATURE_NAMES,
        "excluded_from_features": ["strategy_name", "strategy_id", "dates", "descriptive_tags", "future_outcomes"],
        "train_samples": int(len(X_train)),
        "test_samples": int(len(X_test)),
        "per_class_support": support,
        "macro_f1": round(macro_f1, 4),
        "accuracy": round(acc, 4),
        "confusion_matrix": cm,
        "baselines": {
            "logistic_regression_macro_f1": round(logreg_f1, 4),
            "majority_dummy_macro_f1": round(dummy_f1, 4),
            "incremental_value_note": (
                f"GBDT achieves {macro_f1:.4f} macro-F1 on held-out dates & parameter families vs. "
                f"{logreg_f1:.4f} linear LogisticRegression and {dummy_f1:.4f} majority baseline "
                "because short-vol vs. long-vol vs. directional boundaries are nonlinear in signed bumps & Greeks. "
                "Deterministic repricing remains the sole authoritative gate rule."
            ),
        },
        "benchmarks": {
            "train_time_ms": round(train_ms, 2),
            "inference_latency_ms_per_sample": round(inf_per_sample_ms, 4),
            "peak_memory_mb": round(peak_mem_bytes / (1024.0 * 1024.0), 2),
        },
        "failure_cases": failures,
        "abstention_rule": f"Abstain if max(predict_proba) < {CONFIDENCE_ABSTAIN_THRESHOLD} or max(|z-score|) > {OOD_ZSCORE_THRESHOLD}.",
        "gate_authority": "Observational only — cannot alter stop gate or paper queue decisions.",
    }
    report_path = model_dir / "exposure_gbdt_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


class ExposureClassifierService:
    """Loads cached GBDT artifact safely; degrades gracefully if unavailable."""

    def __init__(self, model_dir: Path) -> None:
        self.model_dir = model_dir
        self.artifact: dict[str, Any] | None = None
        self.report: dict[str, Any] | None = None
        self.load_error: str | None = None
        self._load()

    def _load(self) -> None:
        model_path = self.model_dir / "exposure_gbdt.joblib"
        report_path = self.model_dir / "exposure_gbdt_report.json"
        if not model_path.is_file():
            self.load_error = "Cached ML model not found (run scripts/train_classifier.py)."
            return
        try:
            self.artifact = joblib.load(model_path)
            if report_path.is_file():
                self.report = json.loads(report_path.read_text(encoding="utf-8"))
            self.load_error = None
        except Exception as exc:
            self.artifact = None
            self.load_error = f"ML load failed cleanly: {type(exc).__name__}"

    def predict_strategy(self, features: list[float], deterministic_label: str) -> dict[str, Any]:
        if self.artifact is None:
            return {
                "available": False,
                "predicted_label": "Unavailable",
                "confidence": None,
                "abstained": True,
                "reason": self.load_error or "ML artifact not loaded",
                "agrees_with_deterministic": None,
            }

        try:
            t0 = time.perf_counter()
            x = np.array([features], dtype=float)
            mean = np.array(self.artifact["feat_mean"], dtype=float)
            std = np.array(self.artifact["feat_std"], dtype=float)
            max_z = float(np.max(np.abs((x[0] - mean) / std)))

            probs = self.artifact["model"].predict_proba(x)[0]
            best_idx = int(np.argmax(probs))
            conf = float(probs[best_idx])
            raw_pred = CLASS_NAMES[best_idx]
            entropy = float(-np.sum([p * math.log(max(p, 1e-12)) for p in probs]))
            lat_ms = (time.perf_counter() - t0) * 1000.0

            abstained = False
            abstain_reason = None
            if max_z > OOD_ZSCORE_THRESHOLD:
                abstained = True
                abstain_reason = f"Out-of-domain feature z-score ({max_z:.2f} > {OOD_ZSCORE_THRESHOLD})"
            elif conf < CONFIDENCE_ABSTAIN_THRESHOLD:
                abstained = True
                abstain_reason = f"Low prediction confidence ({conf:.2f} < {CONFIDENCE_ABSTAIN_THRESHOLD})"

            det_norm = deterministic_label.lower()
            agrees = False
            if not abstained:
                if raw_pred == "Short volatility" and "short volatility" in det_norm:
                    agrees = True
                elif raw_pred == "Long volatility" and "long volatility" in det_norm:
                    agrees = True
                elif raw_pred == "Directional" and "directional" in det_norm:
                    agrees = True
                elif raw_pred == "Flat / Mixed" and ("flat" in det_norm or "mixed" in det_norm):
                    agrees = True

            return {
                "available": True,
                "predicted_label": "Abstain" if abstained else raw_pred,
                "raw_top_class": raw_pred,
                "confidence": round(conf, 4),
                "entropy": round(entropy, 4),
                "max_ood_zscore": round(max_z, 2),
                "abstained": abstained,
                "reason": abstain_reason or "Confident in-domain prediction",
                "agrees_with_deterministic": None if abstained else agrees,
                "inference_ms": round(lat_ms, 3),
                "class_probabilities": {CLASS_NAMES[i]: round(float(probs[i]), 4) for i in range(len(CLASS_NAMES))},
            }
        except Exception as exc:
            return {
                "available": False,
                "predicted_label": "Error (fallback to deterministic)",
                "confidence": None,
                "abstained": True,
                "reason": f"Inference failed cleanly: {type(exc).__name__}",
                "agrees_with_deterministic": None,
            }
