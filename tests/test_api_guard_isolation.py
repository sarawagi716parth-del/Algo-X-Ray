"""FastAPI API contract, entry guard safety, session isolation, CSRF, and comparison tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.delta.feed import MarketFeedCollector
from backend.delta.history import HistoryCacheStore
from backend.settings import load_settings
from tests.conftest import make_fixture_crash_series, make_fixture_snapshot, make_fixture_stress_days


def _build_test_app(tmp_path: Path, snap=None):
    settings = load_settings(env_path=tmp_path / "no.env", environ={}, cache_dir=tmp_path)
    collector = MarketFeedCollector(settings)
    collector.latest_snapshot = snap or make_fixture_snapshot()
    hist_store = HistoryCacheStore(tmp_path)
    hist_store.save_series(make_fixture_crash_series())
    hist_store.save_hourly_context([], [], make_fixture_stress_days(), "MARK:BTCUSD", "MARK:ETHUSD")
    app = create_app(settings=settings, collector=collector, history_store=hist_store, start_background=False)
    return app, collector


def _analyze_payload(rev: int = 1, budget: int = 30000, cand_id: str = "C", cand_alloc: int = 66000):
    return {
        "revision": rev,
        "capital_inr": 200000,
        "budget_inr": budget,
        "existing": [
            {"id": "A", "allocation_inr": 66000, "stop_pct": 20},
            {"id": "B", "allocation_inr": 66000, "stop_pct": 20},
        ],
        "candidate": {"id": cand_id, "allocation_inr": cand_alloc, "stop_pct": 20} if cand_id else None,
        "scenario": {
            "kind": "historical",
            "event_id": "india-2025-10-10-2000utc",
            "iv_add_points": 20,
            "stop_basis": "peak",
            "exit_delay_bars": 0,
            "extra_drag_pct_of_capital": 2,
        },
    }


def test_docs_disabled_and_csrf_enforced(tmp_path: Path):
    app, _ = _build_test_app(tmp_path)
    with TestClient(app) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404

        boot = client.get("/api/bootstrap").json()
        # Missing CSRF rejected
        r_no_csrf = client.post("/api/analyze", json=_analyze_payload(1))
        assert r_no_csrf.status_code == 403

        # Wrong origin rejected
        r_bad_origin = client.post(
            "/api/analyze",
            json=_analyze_payload(1),
            headers={"X-CSRF-Token": boot["csrf_token"], "Origin": "https://evil.example.com"},
        )
        assert r_bad_origin.status_code == 403


def test_guard_safety_block_rearm_single_use_and_idempotency(tmp_path: Path):
    app, collector = _build_test_app(tmp_path)
    with TestClient(app) as client:
        boot = client.get("/api/bootstrap").json()
        headers = {"X-CSRF-Token": boot["csrf_token"]}

        # 1. Analyze with tight budget -> breach
        r_breach = client.post("/api/analyze", json=_analyze_payload(1, budget=1000), headers=headers)
        assert r_breach.status_code == 200
        an_breach = r_breach.json()
        assert an_breach["combined"]["breaches_budget"] is True

        # Cannot attempt without policy
        att_no_pol = client.post(
            "/api/paper/attempt",
            json={"analysis_id": an_breach["analysis_id"], "policy_id": "pol_none", "idempotency_key": "idem_12345678"},
            headers=headers,
        ).json()
        assert att_no_pol["accepted"] is False
        assert att_no_pol["queue_count_after"] == 0

        # Approve breaching plan -> immediately PAUSED_BREACH
        app_res = client.post(
            "/api/guard/approve",
            json={"analysis_id": an_breach["analysis_id"], "explicit_consent": True},
            headers=headers,
        ).json()
        pol_breach = app_res["policy"]
        assert pol_breach["status"] == "paused_breach"

        # Attempt on paused policy -> BLOCKED, queue stays 0
        att_blocked = client.post(
            "/api/paper/attempt",
            json={"analysis_id": an_breach["analysis_id"], "policy_id": pol_breach["policy_id"], "idempotency_key": "idem_block_01"},
            headers=headers,
        ).json()
        assert att_blocked["accepted"] is False
        assert att_blocked["decision"] == "BLOCKED"
        assert att_blocked["exchange_orders_sent"] == 0
        assert att_blocked["queue_count_before"] == 0 and att_blocked["queue_count_after"] == 0

        # 2. Switch to generous budget -> within limit, re-arm -> allow exactly ONE paper intent
        r_pass = client.post("/api/analyze", json=_analyze_payload(2, budget=150000), headers=headers)
        assert r_pass.status_code == 200
        an_pass = r_pass.json()
        assert an_pass["combined"]["breaches_budget"] is False

        # Old policy was invalidated by plan change
        g_mid = client.get("/api/guard").json()
        assert g_mid["status"] == "invalidated_plan_changed"

        app_ok = client.post(
            "/api/guard/approve",
            json={"analysis_id": an_pass["analysis_id"], "explicit_consent": True},
            headers=headers,
        ).json()
        pol_ok = app_ok["policy"]
        assert pol_ok["status"] == "armed"

        # First paper attempt -> ACCEPTED
        att_ok = client.post(
            "/api/paper/attempt",
            json={"analysis_id": an_pass["analysis_id"], "policy_id": pol_ok["policy_id"], "idempotency_key": "idem_pass_001"},
            headers=headers,
        ).json()
        assert att_ok["accepted"] is True
        assert att_ok["decision"] == "QUEUED_LOCAL_PAPER"
        assert att_ok["queue_count_before"] == 0 and att_ok["queue_count_after"] == 1
        assert att_ok["exchange_orders_sent"] == 0

        # Exact idempotent retry returns same receipt without incrementing queue
        att_retry = client.post(
            "/api/paper/attempt",
            json={"analysis_id": an_pass["analysis_id"], "policy_id": pol_ok["policy_id"], "idempotency_key": "idem_pass_001"},
            headers=headers,
        ).json()
        assert att_retry["accepted"] is True
        assert att_retry["paper_item"]["receipt_id"] == att_ok["paper_item"]["receipt_id"]
        assert client.get("/api/guard").json()["queue_count"] == 1

        # Second attempt with NEW idempotency key on same one-use approval -> BLOCKED
        att_second = client.post(
            "/api/paper/attempt",
            json={"analysis_id": an_pass["analysis_id"], "policy_id": pol_ok["policy_id"], "idempotency_key": "idem_pass_002"},
            headers=headers,
        ).json()
        assert att_second["accepted"] is False
        assert att_second["reason_code"] == "ONE_USE_POLICY_CONSUMED"
        assert client.get("/api/guard").json()["queue_count"] == 1

        # 3. Stale snapshot at final check blocks even an armed policy
        r_pass2 = client.post("/api/analyze", json=_analyze_payload(3, budget=150000), headers=headers).json()
        pol2 = client.post(
            "/api/guard/approve",
            json={"analysis_id": r_pass2["analysis_id"], "explicit_consent": True},
            headers=headers,
        ).json()["policy"]
        collector.latest_snapshot = make_fixture_snapshot(is_stale=True)
        att_stale = client.post(
            "/api/paper/attempt",
            json={"analysis_id": r_pass2["analysis_id"], "policy_id": pol2["policy_id"], "idempotency_key": "idem_stale_01"},
            headers=headers,
        ).json()
        assert att_stale["accepted"] is False
        assert att_stale["reason_code"] == "STALE_OR_UNAVAILABLE_SNAPSHOT"


def test_session_isolation_and_reset(tmp_path: Path):
    """Two separate browser sessions cannot view, approve, or reset each other's state."""
    app, _ = _build_test_app(tmp_path)
    with TestClient(app) as c1, TestClient(app) as c2:
        b1 = c1.get("/api/bootstrap").json()
        b2 = c2.get("/api/bootstrap").json()

        r1 = c1.post("/api/analyze", json=_analyze_payload(1, budget=150000), headers={"X-CSRF-Token": b1["csrf_token"]}).json()
        c1.post(
            "/api/guard/approve",
            json={"analysis_id": r1["analysis_id"], "explicit_consent": True},
            headers={"X-CSRF-Token": b1["csrf_token"]},
        )
        assert c1.get("/api/guard").json()["policy"] is not None
        assert c2.get("/api/guard").json()["policy"] is None

        # c2 cannot approve c1's analysis_id
        cross_app = c2.post(
            "/api/guard/approve",
            json={"analysis_id": r1["analysis_id"], "explicit_consent": True},
            headers={"X-CSRF-Token": b2["csrf_token"]},
        )
        assert cross_app.status_code == 404

        # Resetting c2 does not disturb c1
        c2.post("/api/reset", headers={"X-CSRF-Token": b2["csrf_token"]})
        assert c1.get("/api/guard").json()["policy"] is not None


def test_compare_swap_and_resize_grid(tmp_path: Path):
    """Compare swaps and ₹1,000-grid resize run on pinned snapshot and include 0 & exact request."""
    app, _ = _build_test_app(tmp_path)
    with TestClient(app) as client:
        boot = client.get("/api/bootstrap").json()
        headers = {"X-CSRF-Token": boot["csrf_token"]}
        r = client.post("/api/analyze", json=_analyze_payload(1, budget=35000), headers=headers).json()
        comp = client.post(
            "/api/compare",
            json={"analysis_id": r["analysis_id"], "mode": "both", "step_inr": 1000},
            headers=headers,
        ).json()
        assert comp["analysis_id"] == r["analysis_id"]
        assert comp["snapshot_id"] == r["snapshot_id"]
        assert len(comp["swaps"]) == 3  # C, D, E (A and B are in existing)
        pts = comp["resize"]["tested_points"]
        allocs = [p["allocation_inr"] for p in pts]
        assert 0 in allocs and 66000 in allocs
