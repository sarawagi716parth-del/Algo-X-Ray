"""Phase 3 reliability tests: expiry, live watch spike, concurrency, drag straddle, unresolved exits, 5% stop math, 5m fallback."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.delta.client import DeltaReadOnlyClient
from backend.delta.feed import MarketFeedCollector
from backend.delta.history import OCT_10_2025_EVENT_ID, HistoryCacheStore, warm_all_history
from backend.engine.references import StrategyId
from backend.engine.replay import apply_stop_modes_from_raw
from backend.services.analyzer import AnalyzeRequest, SleeveInput, run_analysis
from backend.services.session_guard import GuardStatus
from tests.conftest import make_fixture_crash_series, make_fixture_snapshot, make_fixture_stress_days
from tests.test_api_guard_isolation import _analyze_payload, _build_test_app


def test_policy_expired_blocks_guard_and_attempt(tmp_path: Path):
    app, _ = _build_test_app(tmp_path)
    with TestClient(app) as client:
        boot = client.get("/api/bootstrap").json()
        headers = {"X-CSRF-Token": boot["csrf_token"]}
        an = client.post("/api/analyze", json=_analyze_payload(1, budget=150000), headers=headers).json()
        pol = client.post(
            "/api/guard/approve",
            json={"analysis_id": an["analysis_id"], "explicit_consent": True},
            headers=headers,
        ).json()["policy"]
        assert pol["status"] == "armed"

        # Force policy expiry in session manager to simulate >15-minute TTL
        runtime = app.state.runtime
        sess = next(iter(runtime.sessions._sessions.values()))
        sess.policy.expires_at_utc = datetime.now(timezone.utc) - timedelta(seconds=5)

        att = client.post(
            "/api/paper/attempt",
            json={"analysis_id": an["analysis_id"], "policy_id": pol["policy_id"], "idempotency_key": "idem_exp_001"},
            headers=headers,
        ).json()
        assert att["accepted"] is False
        assert att["reason_code"] == "POLICY_EXPIRED"
        assert att["queue_count_after"] == 0
        assert att["exchange_orders_sent"] == 0
        assert client.get("/api/guard").json()["status"] == "expired"


def test_watch_tick_live_price_spike_pauses_armed_policy(tmp_path: Path):
    """watch_tick_all_sessions detects a fresh snapshot raising loss above budget and latches PAUSED_BREACH."""
    from backend.delta.models import ContractKind
    from backend.engine.pricing import SECONDS_PER_YEAR, black76_value

    snap_calm = make_fixture_snapshot(btc_fwd=50000.0, eth_fwd=2000.0, btc_iv=0.90, eth_iv=0.95)
    app, _ = _build_test_app(tmp_path, snap=snap_calm)
    with TestClient(app) as client:
        boot = client.get("/api/bootstrap").json()
        headers = {"X-CSRF-Token": boot["csrf_token"]}
        an = client.post("/api/analyze", json=_analyze_payload(1, budget=25000), headers=headers).json()
        loss_calm = an["combined"]["stressed_loss_paise"]
        # Pick budget just ₹100 above calm loss so it arms cleanly
        tight_budget = (loss_calm // 100) + 100
        an2 = client.post("/api/analyze", json=_analyze_payload(2, budget=tight_budget), headers=headers).json()
        assert an2["combined"]["breaches_budget"] is False

        pol = client.post(
            "/api/guard/approve",
            json={"analysis_id": an2["analysis_id"], "explicit_consent": True},
            headers=headers,
        ).json()["policy"]
        assert pol["status"] == "armed"

        # Feed a fresh snapshot with same strikes & tighter starting IV (steeper gamma/vega crash sensitivity)
        new_iv = 0.35
        new_opts = {}
        for k, q in snap_calm.options.items():
            fwd = snap_calm.perpetuals["BTCUSD" if q.underlying == "BTC" else "ETHUSD"].mark_price
            t_y = (q.settlement_time_utc - snap_calm.as_of_utc).total_seconds() / SECONDS_PER_YEAR
            new_m = max(1.0, black76_value(fwd, q.strike_price, t_y, new_iv, q.contract_type == ContractKind.CALL))
            new_opts[k] = q.model_copy(update={"mark_price": new_m, "mark_iv": new_iv})

        snap_spike = snap_calm.model_copy(
            update={
                "snapshot_id": "snap_spike_steep",
                "options": new_opts,
            }
        )
        runtime = app.state.runtime
        runtime.collector.latest_snapshot = snap_spike
        asyncio.run(
            runtime.sessions.watch_tick_all_sessions(
                snap_spike, runtime.history_store, [], runtime.settings.xray_inr_per_usd
            )
        )

        guard_after = client.get("/api/guard").json()
        assert guard_after["status"] == GuardStatus.PAUSED_BREACH.value
        assert any(ev["event_type"] == "AUTO_PAUSED_BREACH" for ev in guard_after["audit_log"])

        # Subsequent paper attempt is blocked without touching queue
        att = client.post(
            "/api/paper/attempt",
            json={"analysis_id": an2["analysis_id"], "policy_id": pol["policy_id"], "idempotency_key": "idem_spike_01"},
            headers=headers,
        ).json()
        assert att["accepted"] is False
        assert att["reason_code"] == "GUARD_PAUSED_BREACH"
        assert att["queue_count_after"] == 0
        assert att["exchange_orders_sent"] == 0


def test_concurrent_paper_attempts_allow_strictly_one_entry(tmp_path: Path):
    """Concurrent /api/paper/attempt calls with distinct keys enqueue strictly 1 batch under session lock."""
    app, _ = _build_test_app(tmp_path)
    with TestClient(app) as client:
        boot = client.get("/api/bootstrap").json()
        headers = {"X-CSRF-Token": boot["csrf_token"]}
        an = client.post("/api/analyze", json=_analyze_payload(1, budget=150000), headers=headers).json()
        pol = client.post(
            "/api/guard/approve",
            json={"analysis_id": an["analysis_id"], "explicit_consent": True},
            headers=headers,
        ).json()["policy"]

        def fire_attempt(idx: int):
            return client.post(
                "/api/paper/attempt",
                json={
                    "analysis_id": an["analysis_id"],
                    "policy_id": pol["policy_id"],
                    "idempotency_key": f"idem_conc_{idx:03d}",
                },
                headers=headers,
            ).json()

        with ThreadPoolExecutor(max_workers=5) as ex:
            results = list(ex.map(fire_attempt, range(6)))

        accepted = [r for r in results if r["accepted"]]
        blocked = [r for r in results if not r["accepted"]]
        assert len(accepted) == 1
        assert len(blocked) == 5
        assert all(r["exchange_orders_sent"] == 0 for r in results)
        guard_state = client.get("/api/guard").json()
        assert guard_state["queue_count"] == 1
        # Audit log records approval + 1 queued + 5 blocked
        assert any(a["event_type"] == "PAPER_ENTRY_QUEUED" for a in guard_state["audit_log"])
        queued_audit = next(a for a in guard_state["audit_log"] if a["event_type"] == "PAPER_ENTRY_QUEUED")
        assert queued_audit["plan_hash"] == an["plan_hash"]
        assert queued_audit["snapshot_id"] == an["snapshot_id"]
        assert queued_audit["exchange_orders_sent"] == 0
        assert len(queued_audit["symbols"]) > 0 and len(queued_audit["lots"]) == len(queued_audit["symbols"])


def test_drag_straddle_depends_on_execution_and_unresolved_delay_exit(tmp_path: Path):
    """0% vs 5% drag straddling budget yields 'Depends on execution'; exit_delay > 0 on last bar marks unresolved."""
    snap = make_fixture_snapshot()
    crash = make_fixture_crash_series()
    sdays = make_fixture_stress_days()

    # Check drag straddle: compute loss at 0% and 5% drag first, then pick budget strictly between them
    req0 = AnalyzeRequest(
        revision=1,
        capital_inr=200000,
        budget_inr=100000,
        existing=[SleeveInput(id=StrategyId.A, allocation_inr=66000, stop_pct=10)],
    )
    r_base, _ = run_analysis(req0, snap, crash, [], sdays, 85.0, "an_strad0")
    assert r_base is not None and r_base.drag_0pct_loss_paise is not None and r_base.drag_5pct_loss_paise is not None
    if r_base.drag_0pct_loss_paise < r_base.drag_5pct_loss_paise:
        mid_budget_inr = (r_base.drag_0pct_loss_paise + r_base.drag_5pct_loss_paise) // 200
        req_mid = req0.model_copy(update={"budget_inr": mid_budget_inr})
        r_mid, _ = run_analysis(req_mid, snap, crash, [], sdays, 85.0, "an_strad_mid")
        assert r_mid is not None
        assert r_mid.depends_on_execution is True
        assert r_mid.risk_level == "Depends on execution"

    # Unresolved exit when trigger occurs on final bar and exit_delay_bars == 2
    t0 = datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc)
    ts = [t0 + timedelta(minutes=i) for i in range(4)]
    raw_pnl = [0.0, 0.0, 0.0, -3000.0]  # Triggers 20% stop on last bar (index 3)
    tr_unres = apply_stop_modes_from_raw(
        StrategyId.A, "A", 10000, 20.0, raw_pnl, ts, "peak", exit_delay_bars=2, extra_drag_pct_of_capital=2.0
    )
    assert tr_unres.triggered is True
    assert tr_unres.exit_unresolved is True
    assert tr_unres.stressed_exit_pnl_paise is None


def test_5pct_stop_nominal_vs_stressed_overshoot_math(fixture_snapshot, fixture_crash, fixture_stress_days):
    """3 x ₹66,000 at 5% stop: nominal sum = ₹9,900; stressed loss = sum(ideal + bar gap + 2% drag) when triggered."""
    req = AnalyzeRequest(
        revision=1,
        capital_inr=200000,
        budget_inr=30000,
        existing=[
            SleeveInput(id=StrategyId.A, allocation_inr=66000, stop_pct=5),
            SleeveInput(id=StrategyId.B, allocation_inr=66000, stop_pct=5),
        ],
        candidate=SleeveInput(id=StrategyId.C, allocation_inr=66000, stop_pct=5),
    )
    rec, err = run_analysis(req, fixture_snapshot, fixture_crash, [], fixture_stress_days, 85.0, "an_5pct_unit")
    assert err is None and rec is not None
    assert rec.stop_baseline_paise == 9900 * 100
    # Verify exact accounting identity per triggered sleeve: stressed_exit = ideal_exit + signed_gap - extra_drag
    for tr in rec.per_sleeve:
        if tr.triggered and not tr.exit_unresolved:
            assert tr.extra_drag_paise == 1320 * 100  # 2% of 66,000
            assert tr.stressed_exit_pnl_paise == tr.ideal_exit_pnl_paise + tr.signed_gap_paise - tr.extra_drag_paise


def test_five_minute_historical_fallback_and_es99_api(tmp_path: Path):
    """When 1m history is unavailable, warm_all_history falls back to 5m bars with explicit fallback metadata."""
    t0 = int(datetime(2025, 10, 10, 20, 0, tzinfo=timezone.utc).timestamp())

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        res = params.get("resolution")
        if res == "1m":
            return httpx.Response(200, json={"success": True, "result": []})
        if res == "5m":
            rows = [
                {"time": t0 + i * 300, "open": 100000 - i * 100, "high": 100100 - i * 100, "low": 99900 - i * 100, "close": 100000 - i * 100}
                for i in range(25)
            ]
            return httpx.Response(200, json={"success": True, "result": rows})
        # 1h context
        h_start = int(params.get("start", t0))
        rows_1h = [
            {"time": h_start + i * 3600, "open": 50000, "high": 50100, "low": 49900, "close": 50000 - (i % 5) * 200}
            for i in range(48)
        ]
        return httpx.Response(200, json={"success": True, "result": rows_1h})

    async def _run():
        client = DeltaReadOnlyClient(transport=httpx.MockTransport(handler))
        summary = await warm_all_history(client, tmp_path, days=2)
        assert summary["oct_bars"] == 25
        store = HistoryCacheStore(tmp_path)
        s = store.load_series(OCT_10_2025_EVENT_ID)
        assert s is not None
        assert s.resolution == "5m"
        assert s.resolution_seconds == 300
        assert s.is_fallback is True
        assert s.fallback_reason and "5m" in s.fallback_reason

    asyncio.run(_run())

    # Test POST /api/es99 endpoint responds with histogram & reacts to jump_pct changes
    app, _ = _build_test_app(tmp_path)
    # Seed 60 hourly bars in tmp_path so ES99 has >= 24 blocks
    hs = app.state.runtime.history_store
    t_h0 = datetime(2026, 10, 1, 0, 0, tzinfo=timezone.utc)
    from backend.delta.models import CandleBar
    hb = [CandleBar(timestamp=int((t_h0 + timedelta(hours=i)).timestamp()), time_utc=t_h0 + timedelta(hours=i), open=50000, high=50500, low=49500, close=50000 * (1 - 0.005 * (i % 4))) for i in range(60)]
    he = [CandleBar(timestamp=int((t_h0 + timedelta(hours=i)).timestamp()), time_utc=t_h0 + timedelta(hours=i), open=2000, high=2020, low=1980, close=2000 * (1 - 0.006 * (i % 4))) for i in range(60)]
    hs.save_hourly_context(hb, he, make_fixture_stress_days(), "MARK:BTCUSD", "MARK:ETHUSD")

    with TestClient(app) as client:
        boot = client.get("/api/bootstrap").json()
        headers = {"X-CSRF-Token": boot["csrf_token"]}
        an = client.post("/api/analyze", json=_analyze_payload(1, budget=30000), headers=headers).json()
        es_low = client.post("/api/es99", json={"analysis_id": an["analysis_id"], "num_paths": 2000, "jump_pct": -5, "jump_prob": 0.05}, headers=headers).json()
        es_high = client.post("/api/es99", json={"analysis_id": an["analysis_id"], "num_paths": 2000, "jump_pct": -25, "jump_prob": 0.50}, headers=headers).json()
        assert es_low["available"] is True and len(es_low["histogram"]) == 20
        assert es_high["es99_loss_paise"] >= es_low["es99_loss_paise"]
