"""FastAPI application, same-origin security middleware, background collectors, and API routes."""

from __future__ import annotations

import asyncio
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.delta.auth import verify_read_only_key
from backend.delta.client import DeltaReadOnlyClient
from backend.delta.feed import MarketFeedCollector, probe_testnet
from backend.delta.history import HistoryCacheStore, OCT_10_2025_EVENT_ID
from backend.delta.models import (
    AuthCheckStatus,
    AuthState,
    FeedMode,
    MarketSnapshot,
    TestnetProbeStatus,
)
from backend.engine.es99 import compute_block_bootstrap_es99
from backend.engine.ml_classifier import ExposureClassifierService
from backend.engine.references import STRATEGY_CATALOG, StrategyId
from backend.services.analyzer import (
    AnalysisRecord,
    AnalyzeRequest,
    CompareRequest,
    MODEL_VERSION,
    SleeveInput,
    compute_plan_hash,
    run_analysis,
    run_comparison_on_record,
)
from backend.services.session_guard import (
    AuditRecord,
    GuardPolicy,
    GuardStatus,
    POLICY_TTL_SECONDS,
    PaperQueueItem,
    SessionManager,
    SessionState,
    evaluate_pinned_policy_on_snapshot,
    sign_session_cookie,
    verify_session_cookie,
)
from backend.settings import PROJECT_ROOT, Settings, load_settings

SESSION_COOKIE_NAME = "xray_sid"
MAX_BODY_BYTES = 65_536


class GuardApproveRequest(BaseModel):
    analysis_id: str
    explicit_consent: bool


class PaperAttemptRequest(BaseModel):
    analysis_id: str
    policy_id: str
    idempotency_key: str = Field(min_length=8, max_length=128)


class Es99Request(BaseModel):
    analysis_id: str
    num_paths: int = Field(default=2000, ge=2000, le=10000)
    jump_pct: float = Field(default=-10.0, ge=-50.0, le=50.0)
    jump_prob: float = Field(default=0.05, ge=0.0, le=1.0)


class AppRuntime:
    """Shared server-owned collectors, history store, auth status, and session manager."""

    def __init__(
        self,
        settings: Settings,
        collector: MarketFeedCollector | None = None,
        history_store: HistoryCacheStore | None = None,
        start_background: bool = True,
    ) -> None:
        self.settings = settings
        self.client = DeltaReadOnlyClient()
        self.collector = collector or MarketFeedCollector(settings, self.client)
        self.history_store = history_store or HistoryCacheStore(settings.cache_dir)
        self.sessions = SessionManager(settings.cache_dir / "sessions.sqlite3")
        self.ml_service = ExposureClassifierService(settings.cache_dir / "models")
        self.start_background = start_background

        if settings.india_key_status.partial:
            init_state = AuthState.SETUP_ERROR
            init_msg = settings.india_key_status.error or "Half-configured Delta India credentials."
        elif settings.india_key_status.configured:
            init_state = AuthState.VERIFYING
            init_msg = "Verification in progress"
        else:
            init_state = AuthState.PENDING_KEY
            init_msg = "Public market data only — Delta India read-only key not configured."

        self.india_auth: AuthCheckStatus = AuthCheckStatus(
            environment="india_production",
            state=init_state,
            message=init_msg,
        )
        self.testnet_status: TestnetProbeStatus = TestnetProbeStatus()
        self._stop_event = asyncio.Event()
        self._bg_tasks: list[asyncio.Task[Any]] = []
        self._rate_buckets: dict[str, list[float]] = {}

    def india_auth_effective_ok(self) -> bool:
        if not self.settings.india_key_status.configured:
            return True  # Pending key runs cleanly in public-data Development mode
        if self.india_auth.state != AuthState.VERIFIED or self.india_auth.last_verified_utc is None:
            return False
        return (datetime.now(timezone.utc) - self.india_auth.last_verified_utc).total_seconds() <= 300.0

    def india_auth_failed_when_configured(self) -> bool:
        return self.settings.india_key_status.configured and not self.india_auth_effective_ok()

    async def refresh_auth_and_testnet(self) -> None:
        self.india_auth = await verify_read_only_key(self.client, self.settings, environment="india_production")
        self.testnet_status = await probe_testnet(self.client, self.settings)

    async def _auth_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.refresh_auth_and_testnet()
                if self.india_auth_failed_when_configured() and self.collector.latest_snapshot is not None:
                    _, _, _, _ = (), (), (), ()
                    h_btc, _, _, _ = self.history_store.load_hourly_context()
                    await self.sessions.watch_tick_all_sessions(
                        self.collector.latest_snapshot,
                        self.history_store,
                        h_btc,
                        self.settings.xray_inr_per_usd,
                        auth_failed=True,
                    )
            except Exception:
                pass
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=120.0)
            except asyncio.TimeoutError:
                pass

    async def _watch_loop(self) -> None:
        last_snap_id: str | None = None
        while not self._stop_event.is_set():
            snap = self.collector.latest_snapshot
            if snap is not None and snap.snapshot_id != last_snap_id:
                last_snap_id = snap.snapshot_id
                h_btc, _, _, _ = self.history_store.load_hourly_context()
                await self.sessions.watch_tick_all_sessions(
                    snap,
                    self.history_store,
                    h_btc,
                    self.settings.xray_inr_per_usd,
                    auth_failed=self.india_auth_failed_when_configured(),
                )
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                pass

    async def start(self) -> None:
        if not self.start_background:
            return

        async def _init_feed() -> None:
            try:
                await asyncio.wait_for(self.collector.refresh_once(), timeout=10.0)
            except Exception:
                pass

        async def _init_auth() -> None:
            try:
                await asyncio.wait_for(self.refresh_auth_and_testnet(), timeout=8.0)
            except Exception:
                pass

        await asyncio.gather(_init_feed(), _init_auth())

        self._bg_tasks = [
            asyncio.create_task(self.collector.run_rest_loop(self._stop_event, interval_seconds=5.0)),
            asyncio.create_task(self.collector.run_ws_loop(self._stop_event)),
            asyncio.create_task(self._auth_loop()),
            asyncio.create_task(self._watch_loop()),
        ]

    async def stop(self) -> None:
        self._stop_event.set()
        for t in self._bg_tasks:
            t.cancel()
        if self._bg_tasks:
            await asyncio.gather(*self._bg_tasks, return_exceptions=True)
        self._bg_tasks.clear()


def _is_https_request(request: Request, settings: Settings) -> bool:
    if request.url.scheme == "https" or settings.xray_public_origin.startswith("https://"):
        return True
    client_host = request.client.host if request.client else ""
    if client_host in ("127.0.0.1", "::1") and request.headers.get("x-forwarded-proto") == "https":
        return True
    return False


def _validate_write_origin(request: Request, settings: Settings) -> None:
    origin = request.headers.get("origin")
    referer = request.headers.get("referer")
    candidate_origin: str | None = None
    if origin:
        candidate_origin = origin.rstrip("/")
    elif referer:
        parsed = urlparse(referer)
        if parsed.scheme and parsed.netloc:
            candidate_origin = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")

    if candidate_origin is None:
        # Allow TestClient / same-host requests without browser Origin header only if Host is local
        host = (request.headers.get("host") or "").split(":")[0]
        if host in ("127.0.0.1", "localhost", "testserver"):
            return
        raise HTTPException(status_code=403, detail="Missing Origin header on write request.")

    allowed = set(settings.allowed_origins)
    allowed.add("http://testserver")
    req_host = (request.headers.get("host") or "").strip()
    parsed_cand = urlparse(candidate_origin)
    same_loopback = (
        parsed_cand.hostname in ("127.0.0.1", "localhost")
        and parsed_cand.netloc == req_host
    )
    if candidate_origin not in allowed and not same_loopback:
        raise HTTPException(status_code=403, detail="Cross-origin write rejected.")


def _default_plan_payload(available_event_id: str) -> dict[str, Any]:
    return {
        "revision": 1,
        "capital_inr": 200000,
        "budget_inr": 30000,
        "existing": [
            {"id": "A", "allocation_inr": 66000, "stop_pct": 20},
            {"id": "B", "allocation_inr": 66000, "stop_pct": 20},
        ],
        "candidate": {"id": "C", "allocation_inr": 66000, "stop_pct": 20},
        "scenario": {
            "kind": "historical",
            "event_id": available_event_id,
            "iv_add_points": 20,
            "stop_basis": "peak",
            "exit_delay_bars": 0,
            "extra_drag_pct_of_capital": 2,
        },
    }


def _presets_payload(available_event_id: str) -> list[dict[str, Any]]:
    return [
        {
            "id": "priya_default",
            "label": "Priya's initial plan (₹66k × 3 · ₹2k idle)",
            "plan": _default_plan_payload(available_event_id),
        },
        {
            "id": "reduced_45k",
            "label": "Reduced ₹45,000 × 3 (₹65k idle)",
            "plan": {
                "revision": 1,
                "capital_inr": 200000,
                "budget_inr": 30000,
                "existing": [
                    {"id": "A", "allocation_inr": 45000, "stop_pct": 20},
                    {"id": "B", "allocation_inr": 45000, "stop_pct": 20},
                ],
                "candidate": {"id": "C", "allocation_inr": 45000, "stop_pct": 20},
                "scenario": {
                    "kind": "historical",
                    "event_id": available_event_id,
                    "iv_add_points": 20,
                    "stop_basis": "peak",
                    "exit_delay_bars": 0,
                    "extra_drag_pct_of_capital": 2,
                },
            },
        },
        {
            "id": "priya_second_plan",
            "label": "Priya's second plan (₹70k seller + ₹60k Trend · ₹70k idle)",
            "plan": {
                "revision": 1,
                "capital_inr": 200000,
                "budget_inr": 30000,
                "existing": [
                    {"id": "A", "allocation_inr": 70000, "stop_pct": 20},
                ],
                "candidate": {"id": "D", "allocation_inr": 60000, "stop_pct": 20},
                "scenario": {
                    "kind": "historical",
                    "event_id": available_event_id,
                    "iv_add_points": 20,
                    "stop_basis": "peak",
                    "exit_delay_bars": 0,
                    "extra_drag_pct_of_capital": 2,
                },
            },
        },
    ]


def create_app(
    settings: Settings | None = None,
    collector: MarketFeedCollector | None = None,
    history_store: HistoryCacheStore | None = None,
    start_background: bool = True,
) -> FastAPI:
    cfg = settings or load_settings()
    runtime = AppRuntime(cfg, collector=collector, history_store=history_store, start_background=start_background)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await runtime.start()
        try:
            yield
        finally:
            await runtime.stop()

    # Disable /docs, /redoc, /openapi.json so development schemas are never exposed over public tunnel
    fastapi_app = FastAPI(
        title="Algo X-Ray",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    fastapi_app.state.runtime = runtime

    @fastapi_app.middleware("http")
    async def security_and_limits_middleware(request: Request, call_next):
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            cl = request.headers.get("content-length")
            if cl and cl.isdigit() and int(cl) > MAX_BODY_BYTES:
                return JSONResponse({"detail": "Request payload too large."}, status_code=413)

        # Basic per-client sliding window throttle (120 req / 60s)
        client_key = request.client.host if request.client else "unknown"
        now_m = time.monotonic()
        bucket = runtime._rate_buckets.setdefault(client_key, [])
        bucket[:] = [t for t in bucket if now_m - t < 60.0]
        if len(bucket) >= 180:
            return JSONResponse({"detail": "Rate limit exceeded; please slow down."}, status_code=429)
        bucket.append(now_m)

        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'"
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def _get_session_from_cookie(request: Request) -> SessionState | None:
        raw_cookie = request.cookies.get(SESSION_COOKIE_NAME)
        sid = verify_session_cookie(raw_cookie, cfg.xray_session_secret)
        return runtime.sessions.get_existing(sid)

    def _require_write_auth(request: Request) -> SessionState:
        _validate_write_origin(request, cfg)
        sess = _get_session_from_cookie(request)
        if sess is None:
            raise HTTPException(status_code=401, detail="No active session; call /api/bootstrap first.")
        csrf = request.headers.get("x-csrf-token")
        if not csrf or csrf != sess.csrf_token:
            raise HTTPException(status_code=403, detail="Invalid or missing CSRF token.")
        return sess

    def _set_session_cookie(response: Response, request: Request, sess: SessionState) -> None:
        signed = sign_session_cookie(sess.session_id, cfg.xray_session_secret)
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=signed,
            httponly=True,
            samesite="lax",
            secure=_is_https_request(request, cfg),
            path="/",
            max_age=7200,
        )

    def _resolve_default_event_id() -> str:
        all_series = runtime.history_store.list_series()
        ids = [s.event_id for s in all_series]
        if OCT_10_2025_EVENT_ID in ids:
            return OCT_10_2025_EVENT_ID
        if ids:
            return ids[0]
        return OCT_10_2025_EVENT_ID

    @fastapi_app.get("/api/health")
    async def api_health() -> dict[str, Any]:
        snap = runtime.collector.latest_snapshot
        all_series = runtime.history_store.list_series()
        return {
            "ok": True,
            "feed_available": snap is not None,
            "feed_mode": snap.feed_mode.value if snap else FeedMode.OFFLINE.value,
            "history_ready": len(all_series) > 0,
            "ml_ready": runtime.ml_service.artifact is not None,
            "auth_state": runtime.india_auth.state.value,
        }

    @fastapi_app.get("/api/status")
    async def api_status() -> dict[str, Any]:
        snap = runtime.collector.latest_snapshot
        now_utc = datetime.now(timezone.utc)
        feed_age_s: float | None = None
        if snap is not None:
            feed_age_s = round(max(0.0, (now_utc - snap.as_of_utc).total_seconds()), 1)

        if runtime.settings.india_key_status.partial:
            key_badge = "Auth failed · partial key"
        elif runtime.settings.india_key_status.configured:
            if runtime.india_auth.state == AuthState.VERIFIED and runtime.india_auth_effective_ok():
                key_badge = "India read-only key verified"
            elif runtime.india_auth.state == AuthState.VERIFYING:
                key_badge = "Verification in progress"
            elif runtime.india_auth.state == AuthState.VERIFIED:
                key_badge = "Verification stale · re-checking"
            else:
                cat = runtime.india_auth.error_category
                key_badge = f"India key failed ({cat})" if cat else "India key check failed"
        else:
            key_badge = "Public market data only"

        all_series = runtime.history_store.list_series()
        oct_present = any(s.event_id == OCT_10_2025_EVENT_ID for s in all_series)

        # Isolated testnet small reference check (never merged with production)
        tn = runtime.testnet_status
        tn_ref_note = None
        if tn.public_ok and tn.observed_mark_price:
            # 1 lot BTCUSD (0.001 BTC) 5% shock sanity check using isolated testnet quote
            one_lot_inr = 1 * 0.001 * tn.observed_mark_price * cfg.xray_inr_per_usd
            tn_ref_note = (
                f"Isolated testnet BTCUSD mark ${tn.observed_mark_price:,.2f} "
                f"(1-lot notional ₹{one_lot_inr:,.2f}; 5% move = ₹{one_lot_inr * 0.05:,.2f})."
            )

        return {
            "app": "Algo X-Ray",
            "tagline": "See the crash before you subscribe",
            "mode_banner": "Reference strategies · Paper entries only",
            "development_mode": not cfg.india_key_status.configured,
            "inr_per_usd": cfg.xray_inr_per_usd,
            "feed": {
                "available": snap is not None,
                "snapshot_id": snap.snapshot_id if snap else None,
                "feed_mode": snap.feed_mode.value if snap else FeedMode.OFFLINE.value,
                "source_label": snap.source_label if snap else "Offline / connecting",
                "as_of_utc": snap.as_of_utc.isoformat() if snap else None,
                "received_at_utc": snap.received_at_utc.isoformat() if snap else None,
                "feed_age_seconds": feed_age_s,
                "max_quote_age_seconds": snap.max_quote_age_seconds if snap else None,
                "cross_leg_skew_seconds": snap.cross_leg_skew_seconds if snap else None,
                "is_stale": snap.is_stale if snap else True,
                "frozen_suspected": snap.frozen_suspected if snap else False,
                "stale_reasons": snap.stale_reasons if snap else ["no_snapshot_yet"],
                "ws_connected": runtime.collector.ws_connected,
                "btc_mark_usd": snap.perpetuals["BTCUSD"].mark_price if (snap and "BTCUSD" in snap.perpetuals) else None,
                "eth_mark_usd": snap.perpetuals["ETHUSD"].mark_price if (snap and "ETHUSD" in snap.perpetuals) else None,
                "option_counts": {
                    "BTC": sum(1 for o in snap.options.values() if o.underlying == "BTC") if snap else 0,
                    "ETH": sum(1 for o in snap.options.values() if o.underlying == "ETH") if snap else 0,
                },
                "last_error": runtime.collector.last_error,
            },
            "team_key": {
                "badge": key_badge,
                "state": runtime.india_auth.state.value,
                "configured": cfg.india_key_status.configured,
                "verified_within_5m": runtime.india_auth_effective_ok() if cfg.india_key_status.configured else False,
                "last_checked_utc": runtime.india_auth.last_checked_utc.isoformat() if runtime.india_auth.last_checked_utc else None,
                "last_verified_utc": runtime.india_auth.last_verified_utc.isoformat() if runtime.india_auth.last_verified_utc else None,
                "clock_skew_seconds": runtime.india_auth.clock_skew_seconds,
                "message": runtime.india_auth.message,
            },
            "testnet": {
                "public_ok": tn.public_ok,
                "symbol": tn.symbol,
                "observed_mark_price": tn.observed_mark_price,
                "checked_at_utc": tn.checked_at_utc.isoformat() if tn.checked_at_utc else None,
                "error": tn.error,
                "auth_state": tn.auth_status.state.value if tn.auth_status else "not_configured",
                "isolated_reference_check": tn_ref_note,
                "reference_gate_check": tn.reference_gate_check,
            },
            "history": {
                "oct_10_available": oct_present,
                "events_count": len(all_series),
            },
        }

    @fastapi_app.get("/api/bootstrap")
    async def api_bootstrap(request: Request, response: Response) -> dict[str, Any]:
        raw_cookie = request.cookies.get(SESSION_COOKIE_NAME)
        cookie_sid = verify_session_cookie(raw_cookie, cfg.xray_session_secret)
        sess, _created = runtime.sessions.get_or_create(cookie_sid)
        _set_session_cookie(response, request, sess)

        all_series = runtime.history_store.list_series()
        default_event_id = _resolve_default_event_id()
        events_meta = [
            {
                "event_id": s.event_id,
                "title": s.title,
                "price_type": s.price_type,
                "resolution": s.resolution,
                "actual_bars": s.actual_bars,
                "expected_bars": s.expected_bars,
                "gaps_detected": s.gaps_detected,
                "start_utc": s.start_utc.isoformat(),
                "end_utc": s.end_utc.isoformat(),
                "is_fallback": s.is_fallback,
                "fallback_reason": s.fallback_reason,
                "checksum_sha256": s.checksum_sha256,
            }
            for s in all_series
        ]

        catalog = [
            {
                "id": meta.id.value,
                "name": meta.name,
                "short_label": meta.short_label,
                "asset": meta.asset,
                "rule_summary": meta.rule_summary,
                "descriptive_tag": meta.descriptive_tag,
                "exposure_summary": meta.exposure_summary,
            }
            for meta in STRATEGY_CATALOG.values()
        ]

        return {
            "session_active": True,
            "csrf_token": sess.csrf_token,
            "catalogue": catalog,
            "available_events": events_meta,
            "oct_10_available": any(s.event_id == OCT_10_2025_EVENT_ID for s in all_series),
            "default_event_id": default_event_id,
            "input_limits": {
                "capital_min_inr": 1000,
                "capital_max_inr": 10_000_000,
                "stop_min_pct": 5,
                "stop_max_pct": 95,
                "custom_shock_min_pct": -50,
                "custom_shock_max_pct": 50,
                "iv_add_min_pts": 0,
                "iv_add_max_pts": 100,
                "exit_delay_options": [0, 1, 2],
                "drag_pct_options": [0, 2, 3, 5],
            },
            "presets": _presets_payload(default_event_id),
            "latest_revision": sess.latest_revision,
        }

    @fastapi_app.post("/api/analyze")
    async def api_analyze(request: Request, body: AnalyzeRequest) -> dict[str, Any]:
        sess = _require_write_auth(request)
        async with sess.lock:
            if body.revision <= sess.latest_revision:
                raise HTTPException(
                    status_code=409,
                    detail=f"Superseded revision {body.revision}; latest is {sess.latest_revision}.",
                )

            snap = runtime.collector.latest_snapshot
            if snap is None:
                try:
                    snap = await runtime.collector.refresh_once()
                except Exception as exc:
                    raise HTTPException(
                        status_code=503,
                        detail=f"Market snapshot unavailable: {cfg.redact_text(str(exc))}",
                    )

            hist_series = (
                runtime.history_store.load_series(body.scenario.event_id)
                if body.scenario.kind == "historical"
                else None
            )
            if body.scenario.kind == "historical" and hist_series is None:
                raise HTTPException(
                    status_code=503,
                    detail=f"Historical dataset '{body.scenario.event_id}' not cached. Run scripts/warm_history.py or choose Custom scenario.",
                )

            hourly_btc, hourly_eth, stress_days, _ = runtime.history_store.load_hourly_context()
            analysis_id = f"an_{uuid.uuid4().hex[:16]}"
            t0 = time.perf_counter()
            record, err = run_analysis(
                req=body,
                snapshot=snap,
                historical_series=hist_series,
                hourly_btc=hourly_btc,
                stress_days=stress_days,
                inr_per_usd=cfg.xray_inr_per_usd,
                analysis_id=analysis_id,
                hourly_eth=hourly_eth,
                ml_service=runtime.ml_service,
            )
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            if record is None:
                raise HTTPException(status_code=503, detail=err or "Analysis could not complete.")

            if sess.first_edit_utc is None and body.revision > 1:
                sess.first_edit_utc = datetime.now(timezone.utc)

            sess.latest_revision = body.revision
            sess.snapshots[snap.snapshot_id] = snap
            sess.analyses[analysis_id] = record
            sess.latest_analysis_id = analysis_id
            # Keep bounded history in session
            if len(sess.analyses) > 25:
                oldest_keys = list(sess.analyses.keys())[:-25]
                for k in oldest_keys:
                    sess.analyses.pop(k, None)

            # Invalidate active policy if material plan/scenario hash changed
            if sess.policy is not None and sess.policy.status in (
                GuardStatus.ARMED,
                GuardStatus.PAUSED_BREACH,
                GuardStatus.SUSPENDED_STALE,
                GuardStatus.SUSPENDED_CONTRACT_CHANGE,
                GuardStatus.SUSPENDED_AUTH,
            ):
                if sess.policy.plan_hash != record.plan_hash:
                    now = datetime.now(timezone.utc)
                    sess.policy.status = GuardStatus.INVALIDATED_PLAN_CHANGED
                    sess.policy.last_status_reason = "Plan inputs or scenario changed; prior guard approval invalidated."
                    runtime.sessions.record_audit_event(
                        sess,
                        AuditRecord(
                            event_id=str(uuid.uuid4()),
                            timestamp_utc=now,
                            event_type="PLAN_CHANGED_INVALIDATED",
                            rule_id=sess.policy.rule_id,
                            reason_code="PLAN_HASH_CHANGED",
                            message=sess.policy.last_status_reason,
                            plan_hash=record.plan_hash,
                            snapshot_id=snap.snapshot_id,
                            data_mode=snap.feed_mode.value,
                            queue_count_before=len(sess.paper_queue),
                            queue_count_after=len(sess.paper_queue),
                            decision="INFO",
                        ),
                    )

            out = record.model_dump(mode="json")
            out["compute_ms"] = elapsed_ms
            if sess.first_edit_utc is not None:
                out["session_elapsed_seconds"] = round(
                    (datetime.now(timezone.utc) - sess.first_edit_utc).total_seconds(), 1
                )
            else:
                out["session_elapsed_seconds"] = 0.0
            return out

    @fastapi_app.post("/api/compare")
    async def api_compare(request: Request, body: CompareRequest) -> dict[str, Any]:
        sess = _require_write_auth(request)
        async with sess.lock:
            record = sess.analyses.get(body.analysis_id)
            if record is None:
                raise HTTPException(status_code=404, detail="Analysis ID not found in this session.")
            if sess.latest_analysis_id != body.analysis_id:
                raise HTTPException(status_code=409, detail="Superseded analysis; recalculate before comparing.")

            snap = sess.snapshots.get(record.snapshot_id)
            if snap is None:
                raise HTTPException(status_code=409, detail="Pinned snapshot expired; recalculate.")

            hist_series = (
                runtime.history_store.load_series(record.request.scenario.event_id)
                if record.request.scenario.kind == "historical"
                else None
            )
            hourly_btc, _, _, _ = runtime.history_store.load_hourly_context()
            t0 = time.perf_counter()
            res = run_comparison_on_record(
                record=record,
                snapshot=snap,
                historical_series=hist_series,
                hourly_btc=hourly_btc,
                inr_per_usd=cfg.xray_inr_per_usd,
                mode=body.mode,
                step_inr=body.step_inr,
            )
            res["compute_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            return res

    @fastapi_app.post("/api/es99")
    async def api_es99(request: Request, body: Es99Request) -> dict[str, Any]:
        sess = _require_write_auth(request)
        async with sess.lock:
            record = sess.analyses.get(body.analysis_id)
            if record is None:
                raise HTTPException(status_code=404, detail="Analysis ID not found in this session.")
            hourly_btc, hourly_eth, _, _ = runtime.history_store.load_hourly_context()
            return compute_block_bootstrap_es99(
                constructions=record.constructions,
                hourly_btc=hourly_btc,
                hourly_eth=hourly_eth,
                scenario=record.request.scenario,
                inr_per_usd=cfg.xray_inr_per_usd,
                num_paths=body.num_paths,
                jump_pct=body.jump_pct,
                jump_prob=body.jump_prob,
            )

    @fastapi_app.post("/api/guard/approve")
    async def api_guard_approve(request: Request, body: GuardApproveRequest) -> dict[str, Any]:
        sess = _require_write_auth(request)
        async with sess.lock:
            if not body.explicit_consent:
                raise HTTPException(status_code=422, detail="Explicit user consent is required to arm the entry guard.")
            record = sess.analyses.get(body.analysis_id)
            if record is None:
                raise HTTPException(status_code=404, detail="Analysis ID not found.")
            if sess.latest_analysis_id != body.analysis_id:
                raise HTTPException(status_code=409, detail="Outdated analysis; recalculate current plan before approving.")

            if record.request.candidate is None or record.request.candidate.allocation_inr <= 0:
                raise HTTPException(status_code=422, detail="No positive candidate allocation to guard.")

            if record.evidence_status != "ok":
                raise HTTPException(
                    status_code=409,
                    detail=f"Cannot arm guard without complete live evidence ({', '.join(record.reasons)}).",
                )
            if runtime.india_auth_failed_when_configured():
                raise HTTPException(
                    status_code=409,
                    detail="Team India key check is failing; resolve authentication before arming.",
                )

            cand_constr = record.constructions[-1]
            if cand_constr.strategy_id != record.request.candidate.id or cand_constr.status != "ok":
                raise HTTPException(status_code=422, detail="Candidate legs are not validly resolved.")

            now = datetime.now(timezone.utc)
            expires = now + timedelta(seconds=POLICY_TTL_SECONDS)
            policy_id = f"pol_{uuid.uuid4().hex[:14]}"

            # If initial preview already breaches budget, allow approval and immediately set PAUSED_BREACH
            # so the user can test and verify a blocked paper entry attempt.
            initial_status = (
                GuardStatus.PAUSED_BREACH if record.combined.breaches_budget else GuardStatus.ARMED
            )
            reason_code = "BREACH_ON_APPROVAL" if initial_status == GuardStatus.PAUSED_BREACH else "ARMED_OK"
            status_msg = (
                f"Guard approved and immediately PAUSED: stressed loss ₹{record.combined.stressed_loss_paise/100:,.2f} "
                f"exceeds ₹{record.request.budget_inr:,} budget."
                if initial_status == GuardStatus.PAUSED_BREACH
                else f"Guard ARMED for 15 minutes; watching {cand_constr.strategy_name} against ₹{record.request.budget_inr:,} limit."
            )

            pol = GuardPolicy(
                policy_id=policy_id,
                analysis_id=record.analysis_id,
                plan_hash=record.plan_hash,
                snapshot_id=record.snapshot_id,
                candidate_id=cand_constr.strategy_id,
                candidate_name=cand_constr.strategy_name,
                candidate_allocation_inr=cand_constr.allocation_inr,
                budget_inr=record.request.budget_inr,
                capital_inr=record.request.capital_inr,
                pinned_legs=cand_constr.legs,
                request_snapshot=record.request,
                status=initial_status,
                approved_at_utc=now,
                expires_at_utc=expires,
                last_evaluated_utc=now,
                last_snapshot_id=record.snapshot_id,
                last_estimated_loss_paise=record.combined.stressed_loss_paise,
                last_status_reason=status_msg,
            )
            sess.policy = pol

            runtime.sessions.record_audit_event(
                sess,
                AuditRecord(
                    event_id=str(uuid.uuid4()),
                    timestamp_utc=now,
                    event_type="GUARD_APPROVED_PAUSED" if initial_status == GuardStatus.PAUSED_BREACH else "GUARD_APPROVED",
                    rule_id=pol.rule_id,
                    reason_code=reason_code,
                    message=status_msg,
                    plan_hash=pol.plan_hash,
                    snapshot_id=record.snapshot_id,
                    data_mode=record.market_mode,
                    symbols=[l.symbol for l in pol.pinned_legs],
                    lots=[l.integer_lots for l in pol.pinned_legs],
                    limit_paise=pol.budget_inr * 100,
                    estimated_loss_paise=pol.last_estimated_loss_paise,
                    queue_count_before=len(sess.paper_queue),
                    queue_count_after=len(sess.paper_queue),
                    decision="BLOCK" if initial_status == GuardStatus.PAUSED_BREACH else "INFO",
                ),
            )
            return {"policy": pol.model_dump(mode="json")}

    @fastapi_app.get("/api/guard")
    async def api_guard_state(request: Request) -> dict[str, Any]:
        sess = _get_session_from_cookie(request)
        if sess is None:
            return {
                "status": GuardStatus.PREVIEW_ONLY.value,
                "policy": None,
                "paper_queue": [],
                "queue_count": 0,
                "audit_log": [],
                "exchange_orders_sent": 0,
            }
        async with sess.lock:
            if sess.policy is not None and sess.policy.status == GuardStatus.ARMED:
                if datetime.now(timezone.utc) >= sess.policy.expires_at_utc:
                    sess.policy.status = GuardStatus.EXPIRED
                    sess.policy.last_status_reason = "15-minute approval window expired."
            return {
                "status": sess.policy.status.value if sess.policy else GuardStatus.PREVIEW_ONLY.value,
                "policy": sess.policy.model_dump(mode="json") if sess.policy else None,
                "paper_queue": [q.model_dump(mode="json") for q in sess.paper_queue],
                "queue_count": len(sess.paper_queue),
                "audit_log": [a.model_dump(mode="json") for a in sess.audit_log],
                "exchange_orders_sent": 0,
            }

    @fastapi_app.post("/api/guard/revoke")
    async def api_guard_revoke(request: Request) -> dict[str, Any]:
        sess = _require_write_auth(request)
        async with sess.lock:
            now = datetime.now(timezone.utc)
            if sess.policy is not None:
                sess.policy.status = GuardStatus.REVOKED
                sess.policy.last_status_reason = "Guard approval revoked by user."
                runtime.sessions.record_audit_event(
                    sess,
                    AuditRecord(
                        event_id=str(uuid.uuid4()),
                        timestamp_utc=now,
                        event_type="GUARD_REVOKED",
                        rule_id=sess.policy.rule_id,
                        reason_code="USER_REVOKED",
                        message=sess.policy.last_status_reason,
                        plan_hash=sess.policy.plan_hash,
                        snapshot_id=sess.policy.last_snapshot_id,
                        queue_count_before=len(sess.paper_queue),
                        queue_count_after=len(sess.paper_queue),
                        decision="INFO",
                    ),
                )
            return {
                "status": sess.policy.status.value if sess.policy else GuardStatus.PREVIEW_ONLY.value,
                "policy": sess.policy.model_dump(mode="json") if sess.policy else None,
            }

    @fastapi_app.post("/api/paper/attempt")
    async def api_paper_attempt(request: Request, body: PaperAttemptRequest) -> dict[str, Any]:
        sess = _require_write_auth(request)
        async with sess.lock:
            if body.idempotency_key in sess.idempotency_receipts:
                return sess.idempotency_receipts[body.idempotency_key]

            now = datetime.now(timezone.utc)
            q_before = len(sess.paper_queue)
            pol = sess.policy

            def make_blocked_receipt(reason_code: str, msg: str, snap_id: str | None = None, data_mode: str | None = None, est_loss: int | None = None) -> dict[str, Any]:
                audit = AuditRecord(
                    event_id=str(uuid.uuid4()),
                    timestamp_utc=now,
                    event_type="PAPER_ENTRY_BLOCKED",
                    rule_id=pol.rule_id if pol else "XRAY-PAUSE-OVER-BUDGET",
                    reason_code=reason_code,
                    message=msg,
                    plan_hash=pol.plan_hash if pol else None,
                    snapshot_id=snap_id,
                    data_mode=data_mode,
                    symbols=[l.symbol for l in pol.pinned_legs] if pol else [],
                    lots=[l.integer_lots for l in pol.pinned_legs] if pol else [],
                    limit_paise=(pol.budget_inr * 100) if pol else None,
                    estimated_loss_paise=est_loss,
                    queue_count_before=q_before,
                    queue_count_after=q_before,
                    exchange_orders_sent=0,
                    decision="BLOCK",
                )
                runtime.sessions.record_audit_event(sess, audit)
                receipt = {
                    "accepted": False,
                    "decision": "BLOCKED",
                    "reason_code": reason_code,
                    "message": msg,
                    "queue_count_before": q_before,
                    "queue_count_after": q_before,
                    "exchange_orders_sent": 0,
                    "audit_event": audit.model_dump(mode="json"),
                    "paper_item": None,
                }
                sess.idempotency_receipts[body.idempotency_key] = receipt
                return receipt

            if pol is None or pol.policy_id != body.policy_id:
                return make_blocked_receipt("MISSING_OR_MISMATCHED_POLICY", "No matching approved entry guard policy.")

            if pol.analysis_id != body.analysis_id or sess.latest_analysis_id != body.analysis_id:
                return make_blocked_receipt("SUPERSEDED_ANALYSIS", "Plan changed or analysis superseded; re-analyze and approve again.")

            if pol.accepted_count >= 1 or pol.status == GuardStatus.CONSUMED:
                return make_blocked_receipt("ONE_USE_POLICY_CONSUMED", "One approval permits at most one accepted paper entry. Re-arm for another.")

            if now >= pol.expires_at_utc or pol.status == GuardStatus.EXPIRED:
                pol.status = GuardStatus.EXPIRED
                return make_blocked_receipt("POLICY_EXPIRED", "15-minute approval window expired.")

            if pol.status == GuardStatus.REVOKED:
                return make_blocked_receipt("POLICY_REVOKED", "Entry guard was revoked.")

            if pol.status == GuardStatus.INVALIDATED_PLAN_CHANGED:
                return make_blocked_receipt("PLAN_CHANGED", "Plan changed after approval; re-approve required.")

            if pol.status == GuardStatus.PAUSED_BREACH:
                return make_blocked_receipt(
                    "GUARD_PAUSED_BREACH",
                    f"Blocked by armed entry guard: stressed loss ₹{pol.last_estimated_loss_paise/100:,.2f} exceeds ₹{pol.budget_inr:,} limit.",
                    snap_id=pol.last_snapshot_id,
                    est_loss=pol.last_estimated_loss_paise,
                )

            if pol.status != GuardStatus.ARMED:
                return make_blocked_receipt("GUARD_NOT_ARMED", f"Guard status is {pol.status.value}; cannot enqueue.")

            if runtime.india_auth_failed_when_configured():
                pol.status = GuardStatus.SUSPENDED_AUTH
                return make_blocked_receipt("TEAM_KEY_FAILED", "Configured team key verification failed; entry suspended.")

            snap = runtime.collector.latest_snapshot
            if snap is None or snap.is_stale or snap.feed_mode not in (FeedMode.LIVE_REST, FeedMode.LIVE_WS):
                pol.status = GuardStatus.SUSPENDED_STALE
                return make_blocked_receipt(
                    "STALE_OR_UNAVAILABLE_SNAPSHOT",
                    "Fresh live market snapshot required at final entry check.",
                    snap_id=snap.snapshot_id if snap else None,
                    data_mode=snap.feed_mode.value if snap else "offline",
                )

            hist_series = (
                runtime.history_store.load_series(pol.request_snapshot.scenario.event_id)
                if pol.request_snapshot.scenario.kind == "historical"
                else None
            )
            hourly_btc, _, _, _ = runtime.history_store.load_hourly_context()
            ok, new_status, reason_code, est_loss_paise = evaluate_pinned_policy_on_snapshot(
                pol, snap, hist_series, hourly_btc, cfg.xray_inr_per_usd
            )
            pol.last_evaluated_utc = now
            pol.last_snapshot_id = snap.snapshot_id
            pol.last_estimated_loss_paise = est_loss_paise

            if not ok:
                pol.status = new_status
                pol.last_status_reason = f"Blocked at final server check ({reason_code})."
                return make_blocked_receipt(
                    reason_code,
                    f"Blocked at final server check: loss ₹{est_loss_paise/100:,.2f} vs ₹{pol.budget_inr:,} limit ({reason_code}).",
                    snap_id=snap.snapshot_id,
                    data_mode=snap.feed_mode.value,
                    est_loss=est_loss_paise,
                )

            # Eligible and within budget: atomically enqueue exactly 1 paper batch
            receipt_id = f"ppr_{uuid.uuid4().hex[:14]}"
            q_after = q_before + 1
            paper_item = PaperQueueItem(
                receipt_id=receipt_id,
                policy_id=pol.policy_id,
                analysis_id=pol.analysis_id,
                created_at_utc=now,
                candidate_id=pol.candidate_id,
                candidate_name=pol.candidate_name,
                legs=[
                    {
                        "symbol": l.symbol,
                        "product_id": l.product_id,
                        "side": l.side,
                        "integer_lots": l.integer_lots,
                        "reference_mark_usd": l.entry_mark_usd,
                        "quote_timestamp_utc": l.quote_timestamp_utc.isoformat(),
                    }
                    for l in pol.pinned_legs
                ],
                exchange_orders_sent=0,
            )
            audit = AuditRecord(
                event_id=str(uuid.uuid4()),
                timestamp_utc=now,
                event_type="PAPER_ENTRY_QUEUED",
                rule_id=pol.rule_id,
                reason_code="WITHIN_BUDGET_QUEUED_LOCAL",
                message=(
                    f"Accepted into isolated local paper queue (loss ₹{est_loss_paise/100:,.2f} "
                    f"≤ ₹{pol.budget_inr:,} limit). Exchange orders sent = 0."
                ),
                plan_hash=pol.plan_hash,
                snapshot_id=snap.snapshot_id,
                data_mode=snap.feed_mode.value,
                symbols=[l.symbol for l in pol.pinned_legs],
                lots=[l.integer_lots for l in pol.pinned_legs],
                limit_paise=pol.budget_inr * 100,
                estimated_loss_paise=est_loss_paise,
                queue_count_before=q_before,
                queue_count_after=q_after,
                exchange_orders_sent=0,
                decision="ALLOW",
            )
            pol.accepted_count = 1
            pol.status = GuardStatus.CONSUMED
            pol.last_status_reason = "Paper batch queued locally; one-time approval consumed."
            runtime.sessions.enqueue_paper(sess, paper_item, audit)

            receipt = {
                "accepted": True,
                "decision": "QUEUED_LOCAL_PAPER",
                "reason_code": "WITHIN_BUDGET_QUEUED_LOCAL",
                "message": audit.message,
                "queue_count_before": q_before,
                "queue_count_after": q_after,
                "exchange_orders_sent": 0,
                "audit_event": audit.model_dump(mode="json"),
                "paper_item": paper_item.model_dump(mode="json"),
            }
            sess.idempotency_receipts[body.idempotency_key] = receipt
            return receipt

    @fastapi_app.post("/api/reset")
    async def api_reset(request: Request) -> dict[str, Any]:
        sess = _require_write_auth(request)
        async with sess.lock:
            runtime.sessions.clear_session_storage(sess)
            default_event_id = _resolve_default_event_id()
            return {
                "reset": True,
                "csrf_token": sess.csrf_token,
                "default_plan": _default_plan_payload(default_event_id),
            }

    # Serve compiled Vite UI at same origin
    dist_dir = PROJECT_ROOT / "frontend" / "dist"
    if (dist_dir / "assets").is_dir():
        fastapi_app.mount("/assets", StaticFiles(directory=str(dist_dir / "assets")), name="assets")

    @fastapi_app.get("/favicon.svg")
    async def serve_favicon() -> Response:
        fav = dist_dir / "favicon.svg"
        if fav.is_file():
            return FileResponse(str(fav), media_type="image/svg+xml")
        raise HTTPException(status_code=404, detail="Favicon not found")

    @fastapi_app.get("/")
    async def serve_index() -> Response:
        index_file = dist_dir / "index.html"
        if index_file.is_file():
            return FileResponse(str(index_file))
        return JSONResponse(
            {
                "app": "Algo X-Ray",
                "status": "Frontend not built yet. Run npm --prefix frontend run build or python scripts/bootstrap.py.",
            }
        )

    return fastapi_app


app = create_app()
