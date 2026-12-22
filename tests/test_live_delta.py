"""Live network integration tests against real Delta Exchange India public endpoints."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from backend.delta.client import DeltaReadOnlyClient
from backend.delta.feed import MarketFeedCollector, probe_testnet
from backend.delta.history import OCT_10_2025_EVENT_ID, HistoryCacheStore, warm_all_history
from backend.engine.references import StrategyId
from backend.services.analyzer import AnalyzeRequest, SleeveInput, run_analysis
from backend.settings import load_settings


@pytest.mark.live
def test_live_delta_india_end_to_end(tmp_path: Path):
    async def _run():
        settings = load_settings(cache_dir=tmp_path)
        client = DeltaReadOnlyClient()
        collector = MarketFeedCollector(settings, client)

        # Delta's 900-ticker REST sweep occasionally has ~10.2s cross-leg timestamp skew;
        # keep the strict 10s rule intact and allow one bounded retry on transient skew.
        snap = await collector.refresh_once()
        if snap.is_stale and all("cross_leg_skew" in r for r in snap.stale_reasons):
            await asyncio.sleep(2.0)
            snap = await collector.refresh_once()
        assert "BTCUSD" in snap.perpetuals
        assert "ETHUSD" in snap.perpetuals
        assert len(snap.options) > 50
        assert not snap.is_stale

        summary = await warm_all_history(client, tmp_path, days=30)
        assert summary["oct_bars"] == 121

        hist_store = HistoryCacheStore(tmp_path)
        oct_series = hist_store.load_series(OCT_10_2025_EVENT_ID)
        hourly_btc, _, stress_days, _ = hist_store.load_hourly_context()
        assert oct_series is not None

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
        rec, err = run_analysis(req, snap, oct_series, hourly_btc, stress_days, 85.0, "an_live")
        assert err is None and rec is not None
        assert rec.evidence_status == "ok"
        assert len(rec.instrument_legs) == 7  # A(2) + B(2) + C(3)
        assert rec.combined.stressed_loss_paise > 0

        tn = await probe_testnet(client, settings)
        assert tn.public_ok is True
        assert tn.observed_mark_price and tn.observed_mark_price > 0

    asyncio.run(_run())
