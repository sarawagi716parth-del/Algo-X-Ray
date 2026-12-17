"""Per-session isolation, signed cookies, CSRF, armed entry guard, SQLite paper queue & audit log."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.delta.models import CandleBar, ContractKind, FeedMode, HistoricalSeries, MarketSnapshot
from backend.engine.pricing import SECONDS_PER_YEAR, black76_value
from backend.engine.references import ResolvedLeg, StrategyConstruction, StrategyId, construct_strategy
from backend.engine.replay import apply_stop_modes_from_raw, build_shock_path, compute_portfolio_scenario_metrics, compute_strategy_raw_pnl_inr
from backend.services.analyzer import AnalysisRecord, AnalyzeRequest, MODEL_VERSION, run_analysis

POLICY_TTL_SECONDS = 15 * 60  # 15 minutes
SESSION_IDLE_TTL_SECONDS = 2 * 3600
MAX_SESSIONS = 500


class GuardStatus(str, Enum):
    PREVIEW_ONLY = "preview_only"
    ARMED = "armed"
    PAUSED_BREACH = "paused_breach"
    SUSPENDED_STALE = "suspended_stale"
    SUSPENDED_AUTH = "suspended_auth"
    SUSPENDED_CONTRACT_CHANGE = "suspended_contract_change"
    REVOKED = "revoked"
    EXPIRED = "expired"
    CONSUMED = "consumed"
    INVALIDATED_PLAN_CHANGED = "invalidated_plan_changed"


class GuardPolicy(BaseModel):
    policy_id: str
    rule_id: str = "XRAY-PAUSE-OVER-BUDGET"
    analysis_id: str
    plan_hash: str
    snapshot_id: str
    candidate_id: StrategyId
    candidate_name: str
    candidate_allocation_inr: int
    budget_inr: int
    capital_inr: int
    pinned_legs: list[ResolvedLeg]
    request_snapshot: AnalyzeRequest
    status: GuardStatus
    approved_at_utc: datetime
    expires_at_utc: datetime
    last_evaluated_utc: datetime
    last_snapshot_id: str
    last_estimated_loss_paise: int
    last_status_reason: str
    accepted_count: int = 0


class PaperQueueItem(BaseModel):
    receipt_id: str
    policy_id: str
    analysis_id: str
    created_at_utc: datetime
    candidate_id: StrategyId
    candidate_name: str
    legs: list[dict[str, Any]]
    status: Literal["QUEUED_LOCAL_PAPER"] = "QUEUED_LOCAL_PAPER"
    exchange_orders_sent: int = 0


class AuditRecord(BaseModel):
    event_id: str
    timestamp_utc: datetime
    event_type: str
    rule_id: str
    reason_code: str
    message: str
    plan_hash: str | None = None
    snapshot_id: str | None = None
    data_mode: str | None = None
    symbols: list[str] = Field(default_factory=list)
    lots: list[int] = Field(default_factory=list)
    model_version: str = MODEL_VERSION
    limit_paise: int | None = None
    estimated_loss_paise: int | None = None
    queue_count_before: int = 0
    queue_count_after: int = 0
    exchange_orders_sent: int = 0
    decision: Literal["ALLOW", "BLOCK", "INFO"] = "INFO"


class SessionState:
    """Isolated per-visitor session state protected by an async lock."""

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.csrf_token = secrets.token_urlsafe(24)
        self.created_at_utc = datetime.now(timezone.utc)
        self.last_seen_utc = self.created_at_utc
        self.latest_revision: int = 0
        self.analyses: dict[str, AnalysisRecord] = {}
        self.latest_analysis_id: str | None = None
        self.snapshots: dict[str, MarketSnapshot] = {}
        self.policy: GuardPolicy | None = None
        self.paper_queue: list[PaperQueueItem] = []
        self.audit_log: list[AuditRecord] = []
        self.idempotency_receipts: dict[str, dict[str, Any]] = {}
        self.first_edit_utc: datetime | None = None
        self.lock = asyncio.Lock()

    def touch(self) -> None:
        self.last_seen_utc = datetime.now(timezone.utc)

    def reset(self) -> None:
        self.latest_revision = 0
        self.analyses.clear()
        self.latest_analysis_id = None
        self.snapshots.clear()
        self.policy = None
        self.paper_queue.clear()
        self.audit_log.clear()
        self.idempotency_receipts.clear()
        self.first_edit_utc = None
        self.touch()


class PaperAuditStore:
    """Lightweight SQLite persistence for atomic local paper queue & audit receipts (ephemeral across approvals)."""

    def __init__(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self._init_db()

    def _init_db(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS paper_queue (
                    receipt_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    policy_id TEXT NOT NULL,
                    created_at_utc TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_events (
                    event_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    timestamp_utc TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def record_audit(self, session_id: str, event: AuditRecord) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO audit_events (event_id, session_id, timestamp_utc, payload_json) VALUES (?, ?, ?, ?)",
                (event.event_id, session_id, event.timestamp_utc.isoformat(), event.model_dump_json()),
            )
            conn.commit()

    def enqueue_paper_atomic(self, session_id: str, item: PaperQueueItem, audit: AuditRecord) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO paper_queue (receipt_id, session_id, policy_id, created_at_utc, payload_json) VALUES (?, ?, ?, ?, ?)",
                (item.receipt_id, session_id, item.policy_id, item.created_at_utc.isoformat(), item.model_dump_json()),
            )
            conn.execute(
                "INSERT INTO audit_events (event_id, session_id, timestamp_utc, payload_json) VALUES (?, ?, ?, ?)",
                (audit.event_id, session_id, audit.timestamp_utc.isoformat(), audit.model_dump_json()),
            )
            conn.commit()

    def clear_session(self, session_id: str) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM paper_queue WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM audit_events WHERE session_id = ?", (session_id,))
            conn.commit()


def sign_session_cookie(session_id: str, secret: str) -> str:
    sig = hmac.new(secret.encode("utf-8"), session_id.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{session_id}.{sig}"


def verify_session_cookie(raw_cookie: str | None, secret: str) -> str | None:
    if not raw_cookie or "." not in raw_cookie:
        return None
    sid, sig = raw_cookie.rsplit(".", 1)
    expected = hmac.new(secret.encode("utf-8"), sid.encode("utf-8"), hashlib.sha256).hexdigest()
    if hmac.compare_digest(sig, expected):
        return sid
    return None


def _reanchor_pinned_leg(leg: ResolvedLeg, snapshot: MarketSnapshot, inr_per_usd: float) -> ResolvedLeg | None:
    """Re-anchor a pinned contract and lot count to fresh marks without changing strike/expiry/lots."""
    perp_sym = "BTCUSD" if leg.underlying == "BTC" else "ETHUSD"
    perp_q = snapshot.perpetuals.get(perp_sym)
    if perp_q is None:
        return None
    fwd_usd = perp_q.mark_price

    if leg.contract_type == ContractKind.PERPETUAL:
        return leg.model_copy(
            update={
                "entry_forward_usd": fwd_usd,
                "entry_mark_usd": perp_q.mark_price,
                "model_entry_value_usd": perp_q.mark_price,
                "notional_usd": abs(leg.signed_units) * fwd_usd,
                "notional_inr": abs(leg.signed_units) * fwd_usd * inr_per_usd,
                "quote_timestamp_utc": perp_q.exchange_time_utc or perp_q.received_at_utc,
            }
        )

    opt_q = snapshot.options.get(leg.symbol)
    if opt_q is None or opt_q.product_id != leg.product_id or opt_q.settlement_time_utc is None:
        return None
    rem_sec = (opt_q.settlement_time_utc - snapshot.as_of_utc).total_seconds()
    if rem_sec <= 60.0:
        return None
    iv = opt_q.mark_iv or leg.initial_iv
    if iv is None or iv <= 0:
        return None
    t_y = rem_sec / SECONDS_PER_YEAR
    is_call = leg.contract_type == ContractKind.CALL
    v0 = black76_value(fwd_usd, leg.strike_price or 0.0, t_y, iv, is_call)
    return leg.model_copy(
        update={
            "expiry_seconds": rem_sec,
            "entry_forward_usd": fwd_usd,
            "entry_mark_usd": opt_q.mark_price,
            "initial_iv": iv,
            "model_entry_value_usd": v0,
            "notional_usd": abs(leg.signed_units) * fwd_usd,
            "notional_inr": abs(leg.signed_units) * fwd_usd * inr_per_usd,
            "quote_timestamp_utc": opt_q.exchange_time_utc or opt_q.received_at_utc,
        }
    )


def evaluate_pinned_policy_on_snapshot(
    policy: GuardPolicy,
    snapshot: MarketSnapshot,
    historical_series: HistoricalSeries | None,
    hourly_btc: list[CandleBar],
    inr_per_usd: float,
) -> tuple[bool, GuardStatus, str, int]:
    """Re-evaluate an armed/paused policy against a fresh snapshot using pinned candidate contracts.

    Returns (within_limit_and_valid, resulting_status, reason_code, estimated_loss_paise).
    """
    now_utc = datetime.now(timezone.utc)
    if now_utc >= policy.expires_at_utc:
        return False, GuardStatus.EXPIRED, "POLICY_EXPIRED", policy.last_estimated_loss_paise

    if snapshot.is_stale or snapshot.feed_mode not in (FeedMode.LIVE_REST, FeedMode.LIVE_WS):
        return False, GuardStatus.SUSPENDED_STALE, "STALE_OR_OFFLINE_FEED", policy.last_estimated_loss_paise

    path, err = build_shock_path(policy.request_snapshot.scenario, historical_series, anchor_utc=snapshot.as_of_utc)
    if path is None:
        return False, GuardStatus.SUSPENDED_STALE, "SCENARIO_PATH_UNAVAILABLE", policy.last_estimated_loss_paise

    scenario_dur = max(3600.0, (path.timestamps_utc[-1] - path.timestamps_utc[0]).total_seconds())

    # Check if reference rule would now select different contracts or direction for candidate
    fresh_cand = construct_strategy(
        strategy_id=policy.candidate_id,
        allocation_inr=policy.candidate_allocation_inr,
        stop_pct=policy.request_snapshot.candidate.stop_pct if policy.request_snapshot.candidate else 20.0,
        snapshot=snapshot,
        inr_per_usd=inr_per_usd,
        hourly_btc=hourly_btc,
        scenario_duration_seconds=scenario_dur,
    )
    pinned_sig = [(l.symbol, l.product_id, l.side_sign) for l in policy.pinned_legs]
    fresh_sig = [(l.symbol, l.product_id, l.side_sign) for l in fresh_cand.legs]
    if fresh_cand.status != "ok" or pinned_sig != fresh_sig:
        return (
            False,
            GuardStatus.SUSPENDED_CONTRACT_CHANGE,
            "CONTRACT_OR_DIRECTION_CHANGED",
            policy.last_estimated_loss_paise,
        )

    reanchored_legs: list[ResolvedLeg] = []
    for pleg in policy.pinned_legs:
        rl = _reanchor_pinned_leg(pleg, snapshot, inr_per_usd)
        if rl is None:
            return False, GuardStatus.SUSPENDED_CONTRACT_CHANGE, "PINNED_CONTRACT_UNAVAILABLE", policy.last_estimated_loss_paise
        reanchored_legs.append(rl)

    # Reconstruct existing sleeves on fresh snapshot + pinned candidate sleeve
    constructions: list[StrategyConstruction] = []
    for s in policy.request_snapshot.existing:
        c = construct_strategy(
            strategy_id=s.id,
            allocation_inr=s.allocation_inr,
            stop_pct=s.stop_pct,
            snapshot=snapshot,
            inr_per_usd=inr_per_usd,
            hourly_btc=hourly_btc,
            scenario_duration_seconds=scenario_dur,
        )
        if c.status == "unsupported" or c.status == "below_minimum_lot":
            return False, GuardStatus.SUSPENDED_STALE, f"EXISTING_UNRESOLVED:{s.id.value}", policy.last_estimated_loss_paise
        if c.status == "ok":
            constructions.append(c)

    cand_c = StrategyConstruction(
        strategy_id=policy.candidate_id,
        strategy_name=policy.candidate_name,
        allocation_inr=policy.candidate_allocation_inr,
        stop_pct=policy.request_snapshot.candidate.stop_pct if policy.request_snapshot.candidate else 20.0,
        status="ok",
        min_workable_allocation_inr=0,
        legs=reanchored_legs,
    )
    constructions.append(cand_c)

    sc = policy.request_snapshot.scenario
    traces = []
    for c in constructions:
        raw = compute_strategy_raw_pnl_inr(c, path, inr_per_usd)
        tr = apply_stop_modes_from_raw(
            strategy_id=c.strategy_id,
            strategy_name=c.strategy_name,
            allocation_inr=c.allocation_inr,
            stop_pct=c.stop_pct,
            raw_pnl_inr=raw,
            timestamps_utc=path.timestamps_utc,
            stop_basis=sc.stop_basis,
            exit_delay_bars=sc.exit_delay_bars,
            extra_drag_pct_of_capital=sc.extra_drag_pct_of_capital,
        )
        if tr.exit_unresolved or tr.possible_earlier_liquidation:
            return False, GuardStatus.PAUSED_BREACH, "INSUFFICIENT_STOP_EVIDENCE", tr.stressed_worst_pnl_paise
        traces.append(tr)

    port = compute_portfolio_scenario_metrics(traces, path.timestamps_utc)
    est_loss_paise = int(port["stressed_loss_paise"])
    budget_paise = policy.budget_inr * 100

    if est_loss_paise > budget_paise:
        return False, GuardStatus.PAUSED_BREACH, "BUDGET_EXCEEDED", est_loss_paise

    return True, GuardStatus.ARMED, "WITHIN_BUDGET", est_loss_paise


class SessionManager:
    """In-memory session registry; approvals never persist across server restart."""

    def __init__(self, db_path: Path) -> None:
        self._sessions: dict[str, SessionState] = {}
        self._store = PaperAuditStore(db_path)

    def _evict_expired(self) -> None:
        now = datetime.now(timezone.utc)
        stale_ids = [
            sid
            for sid, sess in self._sessions.items()
            if (now - sess.last_seen_utc).total_seconds() > SESSION_IDLE_TTL_SECONDS
        ]
        for sid in stale_ids:
            self._sessions.pop(sid, None)
        if len(self._sessions) > MAX_SESSIONS:
            oldest = sorted(self._sessions.items(), key=lambda kv: kv[1].last_seen_utc)
            for sid, _ in oldest[: len(self._sessions) - MAX_SESSIONS]:
                self._sessions.pop(sid, None)

    def get_or_create(self, session_id: str | None) -> tuple[SessionState, bool]:
        self._evict_expired()
        if session_id and session_id in self._sessions:
            sess = self._sessions[session_id]
            sess.touch()
            return sess, False
        new_id = secrets.token_urlsafe(24)
        sess = SessionState(new_id)
        self._sessions[new_id] = sess
        return sess, True

    def get_existing(self, session_id: str | None) -> SessionState | None:
        if not session_id:
            return None
        sess = self._sessions.get(session_id)
        if sess is not None:
            sess.touch()
        return sess

    def record_audit_event(self, sess: SessionState, event: AuditRecord) -> None:
        sess.audit_log.insert(0, event)
        if len(sess.audit_log) > 200:
            sess.audit_log = sess.audit_log[:200]
        self._store.record_audit(sess.session_id, event)

    def enqueue_paper(self, sess: SessionState, item: PaperQueueItem, audit: AuditRecord) -> None:
        sess.paper_queue.append(item)
        sess.audit_log.insert(0, audit)
        self._store.enqueue_paper_atomic(sess.session_id, item, audit)

    def clear_session_storage(self, sess: SessionState) -> None:
        sess.reset()
        self._store.clear_session(sess.session_id)

    async def watch_tick_all_sessions(
        self,
        snapshot: MarketSnapshot,
        history_store: Any,
        hourly_btc: list[CandleBar],
        inr_per_usd: float,
        auth_failed: bool = False,
    ) -> None:
        """Re-evaluate all ARMED policies when a fresh snapshot arrives or auth fails."""
        for sess in list(self._sessions.values()):
            if sess.policy is None or sess.policy.status != GuardStatus.ARMED:
                continue
            async with sess.lock:
                pol = sess.policy
                if pol is None or pol.status != GuardStatus.ARMED:
                    continue
                now = datetime.now(timezone.utc)
                if auth_failed:
                    pol.status = GuardStatus.SUSPENDED_AUTH
                    pol.last_evaluated_utc = now
                    pol.last_status_reason = "Read-only team key verification failed; armed guard suspended."
                    self.record_audit_event(
                        sess,
                        AuditRecord(
                            event_id=str(uuid.uuid4()),
                            timestamp_utc=now,
                            event_type="AUTO_SUSPENDED_AUTH",
                            rule_id=pol.rule_id,
                            reason_code="TEAM_KEY_VERIFICATION_FAILED",
                            message=pol.last_status_reason,
                            plan_hash=pol.plan_hash,
                            snapshot_id=snapshot.snapshot_id,
                            data_mode=snapshot.feed_mode.value,
                            symbols=[l.symbol for l in pol.pinned_legs],
                            lots=[l.integer_lots for l in pol.pinned_legs],
                            limit_paise=pol.budget_inr * 100,
                            estimated_loss_paise=pol.last_estimated_loss_paise,
                            queue_count_before=len(sess.paper_queue),
                            queue_count_after=len(sess.paper_queue),
                            decision="BLOCK",
                        ),
                    )
                    continue

                hist_series = (
                    history_store.load_series(pol.request_snapshot.scenario.event_id)
                    if pol.request_snapshot.scenario.kind == "historical"
                    else None
                )
                ok, new_status, reason_code, loss_paise = evaluate_pinned_policy_on_snapshot(
                    pol, snapshot, hist_series, hourly_btc, inr_per_usd
                )
                pol.last_evaluated_utc = now
                pol.last_snapshot_id = snapshot.snapshot_id
                pol.last_estimated_loss_paise = loss_paise
                if not ok:
                    pol.status = new_status
                    pol.last_status_reason = f"Live watch changed status to {new_status.value}: {reason_code}"
                    self.record_audit_event(
                        sess,
                        AuditRecord(
                            event_id=str(uuid.uuid4()),
                            timestamp_utc=now,
                            event_type=f"AUTO_{new_status.value.upper()}",
                            rule_id=pol.rule_id,
                            reason_code=reason_code,
                            message=pol.last_status_reason,
                            plan_hash=pol.plan_hash,
                            snapshot_id=snapshot.snapshot_id,
                            data_mode=snapshot.feed_mode.value,
                            symbols=[l.symbol for l in pol.pinned_legs],
                            lots=[l.integer_lots for l in pol.pinned_legs],
                            limit_paise=pol.budget_inr * 100,
                            estimated_loss_paise=loss_paise,
                            queue_count_before=len(sess.paper_queue),
                            queue_count_after=len(sess.paper_queue),
                            decision="BLOCK",
                        ),
                    )
                else:
                    pol.last_status_reason = f"Armed and watching; live loss ₹{loss_paise/100:,.2f} within ₹{pol.budget_inr:,} limit."
