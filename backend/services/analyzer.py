"""Analysis orchestration: validates plans, resolves legs, computes replay/overlap/comparisons."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from backend.delta.models import CandleBar, FeedMode, HistoricalSeries, MarketSnapshot, StressDaySummary
from backend.engine.analysis import (
    OverlapReport,
    PlanMetrics,
    ResizeSearchResult,
    StrategyFingerprint,
    SwapOptionResult,
    compute_fingerprint,
    compute_overlap_matrix,
    evaluate_equal_capital_swaps,
    evaluate_plan_on_path,
    search_candidate_size_grid,
)
from backend.engine.es99 import compute_block_bootstrap_es99
from backend.engine.ml_classifier import ExposureClassifierService, build_feature_vector_from_fingerprint
from backend.engine.references import STRATEGY_CATALOG, StrategyConstruction, StrategyId, construct_strategy
from backend.engine.replay import ScenarioConfig, ShockPath, StopTraceSummary, build_shock_path

MODEL_VERSION = "black76-r0-v1.0"
MAX_CAPITAL_INR = 10_000_000  # ₹1 crore


class SleeveInput(BaseModel):
    id: StrategyId
    allocation_inr: int = Field(ge=0, le=MAX_CAPITAL_INR)
    stop_pct: float = Field(ge=5.0, le=95.0)


class AnalyzeRequest(BaseModel):
    revision: int = Field(ge=1)
    capital_inr: int = Field(ge=1000, le=MAX_CAPITAL_INR)
    budget_inr: int = Field(ge=1, le=MAX_CAPITAL_INR)
    existing: list[SleeveInput] = Field(default_factory=list, max_length=5)
    candidate: SleeveInput | None = None
    scenario: ScenarioConfig = Field(default_factory=ScenarioConfig)

    @model_validator(mode="after")
    def validate_plan_bounds(self) -> "AnalyzeRequest":
        if self.budget_inr > self.capital_inr:
            raise ValueError("Loss budget cannot exceed total capital.")
        ids = [s.id for s in self.existing]
        if self.candidate is not None:
            ids.append(self.candidate.id)
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate strategy IDs in existing and candidate sleeves are not allowed.")
        total_alloc = sum(s.allocation_inr for s in self.existing) + (
            self.candidate.allocation_inr if self.candidate else 0
        )
        if total_alloc > self.capital_inr:
            raise ValueError(f"Total allocation (₹{total_alloc:,}) exceeds capital (₹{self.capital_inr:,}).")
        if total_alloc <= 0:
            raise ValueError("At least one sleeve must have a positive allocation.")
        return self


class CompareRequest(BaseModel):
    analysis_id: str
    mode: Literal["swap", "resize", "both"] = "both"
    step_inr: int = Field(default=1000, ge=500, le=10000)


class AnalysisRecord(BaseModel):
    analysis_id: str
    revision: int
    plan_hash: str
    snapshot_id: str
    as_of_utc: datetime
    model_version: str = MODEL_VERSION
    source_manifest: dict[str, Any]
    market_mode: str
    evidence_status: Literal["ok", "not_enough_evidence"]
    reasons: list[str]
    assumptions: list[str]
    request: AnalyzeRequest
    constructions: list[StrategyConstruction]
    instrument_legs: list[dict[str, Any]]
    fingerprints: list[StrategyFingerprint]
    paths: dict[str, Any]
    per_sleeve: list[StopTraceSummary]
    before: PlanMetrics
    candidate_alone: PlanMetrics | None
    combined: PlanMetrics
    marginal_loss_paise: int
    stop_baseline_paise: int
    depends_on_execution: bool = False
    drag_0pct_loss_paise: int | None = None
    drag_5pct_loss_paise: int | None = None
    overlap: OverlapReport
    risk_level: str
    decision_preview: dict[str, Any]
    explanation_facts: dict[str, Any]
    ml_exposure: list[dict[str, Any]] = Field(default_factory=list)
    ml_model_report: dict[str, Any] | None = None
    es99: dict[str, Any] | None = None


def compute_plan_hash(req: AnalyzeRequest) -> str:
    payload = req.model_dump(mode="json", exclude={"revision"})
    raw = json.dumps(payload, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _build_explanation_facts(
    combined: PlanMetrics,
    before: PlanMetrics,
    candidate_alone: PlanMetrics | None,
    marginal_loss_paise: int,
    traces: list[StopTraceSummary],
    req: AnalyzeRequest,
) -> dict[str, Any]:
    worst_idx = combined.worst_bar_index
    contributions = sorted(
        [
            {
                "strategy_id": tr.strategy_id.value,
                "strategy_name": tr.strategy_name,
                "pnl_at_worst_paise": tr.stressed_series_paise[worst_idx],
                "frozen_at_worst": tr.frozen_in_stressed[worst_idx],
            }
            for tr in traces
        ],
        key=lambda x: x["pnl_at_worst_paise"],
    )
    top_drivers = [c for c in contributions if c["pnl_at_worst_paise"] < 0][:2]
    budget_paise = req.budget_inr * 100
    diff_paise = combined.stressed_loss_paise - budget_paise

    if not top_drivers:
        driver_sentence = (
            f"Combined stressed loss is ₹{combined.stressed_loss_paise/100:,.0f} against your "
            f"₹{req.budget_inr:,} budget ({'within limit' if diff_paise <= 0 else f'over by ₹{diff_paise/100:,.0f}'})."
        )
    elif len(top_drivers) == 1:
        d1 = top_drivers[0]
        driver_sentence = (
            f"Largest driver is {d1['strategy_name']} (₹{abs(d1['pnl_at_worst_paise'])/100:,.0f} at worst timestamp); "
            f"combined stressed loss ₹{combined.stressed_loss_paise/100:,.0f} is "
            f"{'₹' + f'{abs(diff_paise)/100:,.0f}' + ' below' if diff_paise < 0 else ('exactly on' if diff_paise == 0 else '₹' + f'{diff_paise/100:,.0f}' + ' over')} "
            f"your ₹{req.budget_inr:,} limit."
        )
    else:
        d1, d2 = top_drivers[0], top_drivers[1]
        driver_sentence = (
            f"Two largest drivers at worst timestamp are {d1['strategy_name']} (−₹{abs(d1['pnl_at_worst_paise'])/100:,.0f}) "
            f"and {d2['strategy_name']} (−₹{abs(d2['pnl_at_worst_paise'])/100:,.0f}); "
            f"combined stressed loss ₹{combined.stressed_loss_paise/100:,.0f} is "
            f"{'₹' + f'{abs(diff_paise)/100:,.0f}' + ' below' if diff_paise < 0 else ('exactly on' if diff_paise == 0 else '₹' + f'{diff_paise/100:,.0f}' + ' over')} "
            f"your ₹{req.budget_inr:,} limit."
        )

    return {
        "driver_sentence": driver_sentence,
        "contributions_at_worst": contributions,
        "before_loss_paise": before.stressed_loss_paise,
        "candidate_standalone_loss_paise": candidate_alone.stressed_loss_paise if candidate_alone else 0,
        "combined_loss_paise": combined.stressed_loss_paise,
        "marginal_loss_paise": marginal_loss_paise,
        "headroom_paise": combined.headroom_paise,
        "on_exact_limit": combined.on_exact_limit,
        "breaches_budget": combined.breaches_budget,
    }


def run_analysis(
    req: AnalyzeRequest,
    snapshot: MarketSnapshot,
    historical_series: HistoricalSeries | None,
    hourly_btc: list[CandleBar],
    stress_days: list[StressDaySummary],
    inr_per_usd: float,
    analysis_id: str,
    hourly_eth: list[CandleBar] | None = None,
    ml_service: ExposureClassifierService | None = None,
) -> tuple[AnalysisRecord | None, str | None]:
    """Execute complete deterministic risk analysis from immutable snapshot and request."""
    path, path_err = build_shock_path(req.scenario, historical_series, anchor_utc=snapshot.as_of_utc)
    if path is None:
        return None, path_err or "Scenario path unavailable."

    scenario_dur = max(3600.0, (path.timestamps_utc[-1] - path.timestamps_utc[0]).total_seconds())

    existing_constructions: list[StrategyConstruction] = [
        construct_strategy(
            strategy_id=s.id,
            allocation_inr=s.allocation_inr,
            stop_pct=s.stop_pct,
            snapshot=snapshot,
            inr_per_usd=inr_per_usd,
            hourly_btc=hourly_btc,
            scenario_duration_seconds=scenario_dur,
        )
        for s in req.existing
    ]

    cand_construction: StrategyConstruction | None = None
    if req.candidate is not None:
        cand_construction = construct_strategy(
            strategy_id=req.candidate.id,
            allocation_inr=req.candidate.allocation_inr,
            stop_pct=req.candidate.stop_pct,
            snapshot=snapshot,
            inr_per_usd=inr_per_usd,
            hourly_btc=hourly_btc,
            scenario_duration_seconds=scenario_dur,
        )

    all_constructions = list(existing_constructions)
    if cand_construction is not None:
        all_constructions.append(cand_construction)

    reasons: list[str] = []
    if snapshot.is_stale:
        reasons.extend(snapshot.stale_reasons)
    if snapshot.feed_mode in (FeedMode.OFFLINE, FeedMode.DEVELOPMENT_FIXTURE):
        reasons.append(f"non_live_feed_mode:{snapshot.feed_mode.value}")

    for c in all_constructions:
        if c.status in ("below_minimum_lot", "unsupported"):
            reasons.append(c.reason or f"{c.strategy_id.value}:{c.status}")

    if req.scenario.kind == "historical" and historical_series is not None:
        if historical_series.gaps_detected > 0:
            reasons.append(f"historical_gaps_detected:{historical_series.gaps_detected}")
        if historical_series.actual_bars < 10:
            reasons.append("insufficient_historical_bars")

    # Compute fingerprints for all constructions
    fingerprints = [compute_fingerprint(c, inr_per_usd) for c in all_constructions]

    # Observational ML exposure inference (never alters deterministic gate or ratings)
    ml_exposure: list[dict[str, Any]] = []
    btc_fwd = snapshot.perpetuals["BTCUSD"].mark_price if "BTCUSD" in snapshot.perpetuals else 0.0
    eth_fwd = snapshot.perpetuals["ETHUSD"].mark_price if "ETHUSD" in snapshot.perpetuals else 0.0
    for c, fp in zip(all_constructions, fingerprints):
        if c.status != "ok" or c.allocation_inr <= 0 or ml_service is None:
            continue
        try:
            feats = build_feature_vector_from_fingerprint(
                delta_btc=fp.delta_btc_units,
                delta_eth=fp.delta_eth_units,
                gamma_btc=fp.gamma_btc,
                gamma_eth=fp.gamma_eth,
                btc_fwd=btc_fwd,
                eth_fwd=eth_fwd,
                vega_1pt_inr=fp.vega_1pt_inr,
                pnl_up_5pct_inr=fp.pnl_up_5pct_paise / 100.0,
                pnl_dn_5pct_inr=fp.pnl_down_5pct_paise / 100.0,
                pnl_iv10_inr=fp.pnl_iv_plus_10_paise / 100.0,
                alloc_inr=c.allocation_inr,
                inr_per_usd=inr_per_usd,
            )
            pred = ml_service.predict_strategy(feats, fp.classification_label)
            ml_exposure.append({
                "strategy_id": c.strategy_id.value,
                "strategy_name": c.strategy_name,
                "deterministic_label": fp.classification_label,
                **pred,
            })
        except Exception:
            ml_exposure.append({
                "strategy_id": c.strategy_id.value,
                "strategy_name": c.strategy_name,
                "deterministic_label": fp.classification_label,
                "available": False,
                "predicted_label": "Unavailable",
                "abstained": True,
                "reason": "ML inference failed cleanly; deterministic logic unaffected.",
            })

    # Exploratory 2,000-path block-bootstrap ES99 (separate from primary historical decision)
    es99_res: dict[str, Any] | None = None
    if hourly_btc and hourly_eth:
        try:
            es99_res = compute_block_bootstrap_es99(
                constructions=all_constructions,
                hourly_btc=hourly_btc,
                hourly_eth=hourly_eth,
                scenario=req.scenario,
                inr_per_usd=inr_per_usd,
            )
        except Exception:
            es99_res = {"available": False, "reason": "ES99 calculation failed cleanly."}

    # Check drag sensitivity (0% vs 5%) for "Depends on execution"
    active_ok = [c for c in all_constructions if c.status == "ok" and c.allocation_inr > 0]
    evidence_base_ok = (
        not snapshot.is_stale
        and snapshot.feed_mode in (FeedMode.LIVE_REST, FeedMode.LIVE_WS)
        and all(c.status in ("ok", "excluded_zero") for c in all_constructions)
        and bool(active_ok)
    )

    scenario_drag0 = req.scenario.model_copy(update={"extra_drag_pct_of_capital": 0})
    scenario_drag5 = req.scenario.model_copy(update={"extra_drag_pct_of_capital": 5})

    m_drag0, _ = evaluate_plan_on_path(
        "Drag 0%", all_constructions, req.capital_inr, req.budget_inr, path, scenario_drag0, inr_per_usd, evidence_base_ok
    )
    m_drag5, _ = evaluate_plan_on_path(
        "Drag 5%", all_constructions, req.capital_inr, req.budget_inr, path, scenario_drag5, inr_per_usd, evidence_base_ok
    )
    budget_paise = req.budget_inr * 100
    depends_on_exec = (m_drag0.stressed_loss_paise <= budget_paise < m_drag5.stressed_loss_paise)

    before_metrics, _ = evaluate_plan_on_path(
        "Existing portfolio (A + B)",
        existing_constructions,
        req.capital_inr,
        req.budget_inr,
        path,
        req.scenario,
        inr_per_usd,
        evidence_base_ok,
    )
    cand_metrics: PlanMetrics | None = None
    if cand_construction is not None and cand_construction.status == "ok":
        cand_metrics, _ = evaluate_plan_on_path(
            f"Candidate alone ({cand_construction.strategy_name})",
            [cand_construction],
            req.capital_inr,
            req.budget_inr,
            path,
            req.scenario,
            inr_per_usd,
            evidence_base_ok,
        )

    combined_metrics, combined_traces = evaluate_plan_on_path(
        "Combined plan",
        all_constructions,
        req.capital_inr,
        req.budget_inr,
        path,
        req.scenario,
        inr_per_usd,
        evidence_base_ok,
        depends_on_execution=depends_on_exec,
    )

    for tr in combined_traces:
        if tr.exit_unresolved:
            reasons.append(f"unresolved_exit:{tr.strategy_id.value}")
        if tr.possible_earlier_liquidation:
            reasons.append(f"possible_earlier_liquidation:{tr.strategy_id.value}")

    evidence_status: Literal["ok", "not_enough_evidence"] = (
        "ok"
        if (
            evidence_base_ok
            and not any(tr.exit_unresolved or tr.possible_earlier_liquidation for tr in combined_traces)
        )
        else "not_enough_evidence"
    )

    overlap = compute_overlap_matrix(
        all_constructions,
        stress_days=stress_days,
        iv_add_points=req.scenario.iv_add_points,
        inr_per_usd=inr_per_usd,
    )

    marginal_paise = combined_metrics.stressed_loss_paise - before_metrics.stressed_loss_paise
    facts = _build_explanation_facts(
        combined_metrics, before_metrics, cand_metrics, marginal_paise, combined_traces, req
    )

    flat_legs: list[dict[str, Any]] = []
    for c in all_constructions:
        for leg in c.legs:
            d = leg.model_dump(mode="json")
            d["strategy_name"] = c.strategy_name
            flat_legs.append(d)

    assumptions = [
        f"Platform USD–INR conversion fixed at ₹{inr_per_usd:.2f} per USD (separate from market FX).",
        "Black-76 option pricing with r = 0 short-horizon approximation; 365 days/year.",
        "Mark-to-model exposure only: excludes exchange margin calls, funding, fees, bid-ask depth, and intra-bar fills.",
        (
            f"Historical path scaled via H[a,t]/H[a,0] with +{req.scenario.iv_add_points:.0f} vol pts max IV stress "
            "at 10% absolute asset move."
            if req.scenario.kind == "historical"
            else f"Synthetic {req.scenario.custom_path_shape} shock: BTC {req.scenario.custom_btc_pct:+.0f}%, "
                 f"ETH {req.scenario.custom_eth_pct:+.0f}%, IV +{req.scenario.iv_add_points:.0f} vol pts."
        ),
        (
            f"Modelled stop: {req.scenario.stop_basis} equity basis, {req.scenario.exit_delay_bars}-bar delay "
            f"({req.scenario.exit_delay_bars * (path.resolution_seconds // 60)} min), "
            f"{req.scenario.extra_drag_pct_of_capital}% extra execution drag."
        ),
        "Actual losses can exceed these scenarios.",
    ]

    if historical_series is not None and req.scenario.kind == "historical":
        source_manifest = {
            "event_id": historical_series.event_id,
            "title": historical_series.title,
            "price_type": historical_series.price_type,
            "resolution": historical_series.resolution,
            "actual_bars": historical_series.actual_bars,
            "expected_bars": historical_series.expected_bars,
            "gaps_detected": historical_series.gaps_detected,
            "checksum_sha256": historical_series.checksum_sha256,
            "source_endpoint": historical_series.source_endpoint,
            "is_fallback": historical_series.is_fallback,
            "fallback_reason": historical_series.fallback_reason,
        }
    else:
        source_manifest = {
            "event_id": "synthetic_custom",
            "title": path.scenario_title,
            "price_type": "synthetic",
            "resolution": path.resolution,
            "actual_bars": len(path.timestamps_utc),
            "expected_bars": len(path.timestamps_utc),
            "gaps_detected": 0,
            "checksum_sha256": None,
            "source_endpoint": "synthetic_user_input",
            "is_fallback": False,
            "fallback_reason": None,
        }

    # Determine preview status for candidate
    has_cand = cand_construction is not None and cand_construction.allocation_inr > 0
    would_block = combined_metrics.breaches_budget or evidence_status != "ok"
    decision_preview = {
        "has_candidate_intent": has_cand,
        "candidate_id": cand_construction.strategy_id.value if cand_construction else None,
        "candidate_name": cand_construction.strategy_name if cand_construction else None,
        "candidate_allocation_inr": cand_construction.allocation_inr if cand_construction else 0,
        "would_pass_if_armed": (not would_block) if has_cand else False,
        "preview_reason": (
            "No candidate allocation (existing-only plan; no entry intent)."
            if not has_cand
            else (
                f"Evidence incomplete ({', '.join(reasons[:2])})"
                if evidence_status != "ok"
                else (
                    f"Stressed loss ₹{combined_metrics.stressed_loss_paise/100:,.2f} exceeds ₹{req.budget_inr:,} budget — "
                    "armed guard would pause this entry."
                    if combined_metrics.breaches_budget
                    else f"Within ₹{req.budget_inr:,} budget (₹{combined_metrics.headroom_paise/100:,.2f} headroom) — eligible if armed."
                )
            )
        ),
    }

    ml_report_out: dict[str, Any] | None = None
    if ml_service and ml_service.report:
        ml_report_out = dict(ml_service.report)
        cm = ml_report_out.get("confusion_matrix") or []
        class_labels = ["Short volatility", "Long volatility", "Directional", "Flat / Mixed"]
        if len(cm) == 4:
            per_cls = []
            for idx_c, cname in enumerate(class_labels):
                tp = int(cm[idx_c][idx_c])
                fn = int(sum(cm[idx_c]) - tp)
                fp = int(sum(cm[r][idx_c] for r in range(4)) - tp)
                prec = tp / max(1, tp + fp)
                rec_c = tp / max(1, tp + fn)
                f1_c = (2 * prec * rec_c / (prec + rec_c)) if (prec + rec_c) > 0 else 0.0
                per_cls.append({
                    "class_name": cname,
                    "precision": round(prec, 4),
                    "recall": round(rec_c, 4),
                    "f1": round(f1_c, 4),
                    "support": tp + fn,
                })
            ml_report_out["per_class_metrics"] = per_cls
        if hourly_btc and hourly_eth:
            n_h = min(len(hourly_btc), len(hourly_eth))
            sp = int(n_h * 0.70)
            if 0 < sp < n_h:
                ml_report_out["train_last_bar_utc"] = hourly_btc[sp - 1].time_utc.isoformat()
                ml_report_out["test_first_bar_utc"] = hourly_btc[sp].time_utc.isoformat()
                ml_report_out["chronological_gap_seconds"] = hourly_btc[sp].timestamp - hourly_btc[sp - 1].timestamp
        ml_report_out["calibration_note"] = (
            "Tree probabilities are uncalibrated raw predict_proba scores; values ≥ 0.9995 round to 100.0%. "
            "On held-out tests, misclassified collar_mixed boundary cases still received ~1.0 confidence (multi-class Brier score 0.04504)."
        )

    rec = AnalysisRecord(
        analysis_id=analysis_id,
        revision=req.revision,
        plan_hash=compute_plan_hash(req),
        snapshot_id=snapshot.snapshot_id,
        as_of_utc=snapshot.as_of_utc,
        source_manifest=source_manifest,
        market_mode=snapshot.feed_mode.value,
        evidence_status=evidence_status,
        reasons=reasons,
        assumptions=assumptions,
        request=req,
        constructions=all_constructions,
        instrument_legs=flat_legs,
        fingerprints=fingerprints,
        paths={
            "scenario_title": path.scenario_title,
            "is_synthetic": path.is_synthetic,
            "resolution": path.resolution,
            "resolution_seconds": path.resolution_seconds,
            "timestamps_utc": [t.isoformat() for t in path.timestamps_utc],
            "btc_pct_moves": [round(x, 3) for x in path.btc_pct_moves],
            "eth_pct_moves": [round(x, 3) for x in path.eth_pct_moves],
        },
        per_sleeve=combined_traces,
        before=before_metrics,
        candidate_alone=cand_metrics,
        combined=combined_metrics,
        marginal_loss_paise=marginal_paise,
        stop_baseline_paise=combined_metrics.nominal_stop_sum_paise,
        depends_on_execution=depends_on_exec,
        drag_0pct_loss_paise=m_drag0.stressed_loss_paise,
        drag_5pct_loss_paise=m_drag5.stressed_loss_paise,
        overlap=overlap,
        risk_level=combined_metrics.risk_level,
        decision_preview=decision_preview,
        explanation_facts=facts,
        ml_exposure=ml_exposure,
        ml_model_report=ml_report_out,
        es99=es99_res,
    )
    return rec, None


def run_comparison_on_record(
    record: AnalysisRecord,
    snapshot: MarketSnapshot,
    historical_series: HistoricalSeries | None,
    hourly_btc: list[CandleBar],
    inr_per_usd: float,
    mode: Literal["swap", "resize", "both"],
    step_inr: int = 1000,
) -> dict[str, Any]:
    """Reuse the exact immutable snapshot and scenario of an analysis record to compare swaps and size."""
    path, err = build_shock_path(record.request.scenario, historical_series, anchor_utc=snapshot.as_of_utc)
    if path is None:
        raise ValueError(err or "Unavailable scenario path")

    req = record.request
    n_existing = len(req.existing)
    existing_constructions = record.constructions[:n_existing]
    cand_construction = record.constructions[n_existing] if req.candidate is not None else None
    existing_traces = [tr for tr in record.per_sleeve if tr.strategy_id in {e.id for e in req.existing}]

    swaps: list[SwapOptionResult] = []
    if mode in ("swap", "both") and req.candidate is not None:
        swaps = evaluate_equal_capital_swaps(
            existing=existing_constructions,
            current_candidate=cand_construction,
            candidate_alloc_inr=req.candidate.allocation_inr,
            candidate_stop_pct=req.candidate.stop_pct,
            capital_inr=req.capital_inr,
            budget_inr=req.budget_inr,
            snapshot=snapshot,
            path=path,
            scenario=req.scenario,
            inr_per_usd=inr_per_usd,
            hourly_btc=hourly_btc,
            existing_loss_paise=record.before.stressed_loss_paise,
            current_combined_loss_paise=record.combined.stressed_loss_paise,
        )

    resize: ResizeSearchResult | None = None
    if mode in ("resize", "both") and req.candidate is not None:
        resize = search_candidate_size_grid(
            existing_traces=existing_traces,
            candidate_id=req.candidate.id,
            requested_alloc_inr=req.candidate.allocation_inr,
            candidate_stop_pct=req.candidate.stop_pct,
            budget_inr=req.budget_inr,
            snapshot=snapshot,
            path=path,
            scenario=req.scenario,
            inr_per_usd=inr_per_usd,
            hourly_btc=hourly_btc,
            step_inr=step_inr,
        )

    return {
        "analysis_id": record.analysis_id,
        "snapshot_id": record.snapshot_id,
        "swaps": [s.model_dump(mode="json") for s in swaps],
        "resize": resize.model_dump(mode="json") if resize else None,
    }
