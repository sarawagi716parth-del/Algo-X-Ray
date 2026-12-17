"""Tests for observational GBDT exposure classifier, abstention, graceful fallback, and ES99 bootstrap."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.delta.models import CandleBar
from backend.engine.es99 import compute_block_bootstrap_es99
from backend.engine.ml_classifier import (
    ExposureClassifierService,
    build_feature_vector_from_fingerprint,
    train_and_evaluate_classifier,
)
from backend.engine.references import StrategyId, construct_strategy
from backend.engine.replay import ScenarioConfig
from tests.conftest import make_fixture_snapshot


def _make_hourly_bars(n: int = 120) -> tuple[list[CandleBar], list[CandleBar]]:
    t0 = datetime(2026, 9, 1, 0, 0, tzinfo=timezone.utc)
    btc: list[CandleBar] = []
    eth: list[CandleBar] = []
    b_px, e_px = 50000.0, 2000.0
    for i in range(n):
        t = t0 + timedelta(hours=i)
        ts = int(t.timestamp())
        # Mild oscillations
        b_px = b_px * (1.0 + (0.006 if i % 3 == 0 else -0.004))
        e_px = e_px * (1.0 + (0.008 if i % 4 == 0 else -0.005))
        btc.append(CandleBar(timestamp=ts, time_utc=t, open=b_px, high=b_px * 1.01, low=b_px * 0.99, close=b_px))
        eth.append(CandleBar(timestamp=ts, time_utc=t, open=e_px, high=e_px * 1.01, low=e_px * 0.99, close=e_px))
    return btc, eth


def test_ml_classifier_train_predict_abstain_and_graceful_fallback(tmp_path: Path):
    # 1. Missing model degrades gracefully
    missing_svc = ExposureClassifierService(tmp_path / "empty_models")
    res_missing = missing_svc.predict_strategy([0.0] * 8, "Short volatility")
    assert res_missing["available"] is False
    assert res_missing["abstained"] is True

    # 2. Train on chronological split & held-out parameter families
    h_btc, h_eth = _make_hourly_bars(140)
    model_dir = tmp_path / "models"
    report = train_and_evaluate_classifier(h_btc, h_eth, model_dir)
    assert report["macro_f1"] >= 0.85
    assert report["train_samples"] > 0 and report["test_samples"] > 0
    assert (model_dir / "exposure_gbdt.joblib").is_file()

    # 3. Live inference on real Strategy A agrees with short-vol and abstains on extreme out-of-domain input
    from backend.engine.analysis import compute_fingerprint
    snap = make_fixture_snapshot()
    c_a = construct_strategy(StrategyId.A, 66000, 20.0, snap, 85.0)
    fp_a = compute_fingerprint(c_a, 85.0)
    svc = ExposureClassifierService(model_dir)
    feats_short_vol = build_feature_vector_from_fingerprint(
        delta_btc=fp_a.delta_btc_units,
        delta_eth=fp_a.delta_eth_units,
        gamma_btc=fp_a.gamma_btc,
        gamma_eth=fp_a.gamma_eth,
        btc_fwd=snap.perpetuals["BTCUSD"].mark_price,
        eth_fwd=snap.perpetuals["ETHUSD"].mark_price,
        vega_1pt_inr=fp_a.vega_1pt_inr,
        pnl_up_5pct_inr=fp_a.pnl_up_5pct_paise / 100.0,
        pnl_dn_5pct_inr=fp_a.pnl_down_5pct_paise / 100.0,
        pnl_iv10_inr=fp_a.pnl_iv_plus_10_paise / 100.0,
        alloc_inr=66000.0,
    )
    pred = svc.predict_strategy(feats_short_vol, fp_a.classification_label)
    assert pred["available"] is True
    assert pred["abstained"] is False
    assert pred["predicted_label"] == "Short volatility"
    assert pred["agrees_with_deterministic"] is True

    ood_pred = svc.predict_strategy([999.0] * 8, "Short volatility")
    assert ood_pred["abstained"] is True
    assert ood_pred["predicted_label"] == "Abstain"


def test_es99_bootstrap_repeatable_and_abstains_on_short_history():
    snap = make_fixture_snapshot()
    c_a = construct_strategy(StrategyId.A, 66000, 20.0, snap, 85.0)
    c_b = construct_strategy(StrategyId.B, 66000, 20.0, snap, 85.0)
    h_btc, h_eth = _make_hourly_bars(100)

    r1 = compute_block_bootstrap_es99([c_a, c_b], h_btc, h_eth, ScenarioConfig(), 85.0)
    r2 = compute_block_bootstrap_es99([c_a, c_b], h_btc, h_eth, ScenarioConfig(), 85.0)
    assert r1["available"] is True
    assert r1["num_paths"] == 2000
    assert r1["es99_loss_paise"] == r2["es99_loss_paise"]
    assert r1["es99_loss_paise"] >= r1["median_loss_paise"]

    short_res = compute_block_bootstrap_es99([c_a], h_btc[:10], h_eth[:10], ScenarioConfig(), 85.0)
    assert short_res["available"] is False
