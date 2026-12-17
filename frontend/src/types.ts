export type StrategyId = 'A' | 'B' | 'C' | 'D' | 'E';

export interface SleeveInput {
  id: StrategyId;
  allocation_inr: number;
  stop_pct: number;
}

export interface ScenarioConfig {
  kind: 'historical' | 'custom';
  event_id: string;
  iv_add_points: number;
  custom_btc_pct: number;
  custom_eth_pct: number;
  custom_path_shape: 'jump' | 'gradual';
  stop_basis: 'peak' | 'initial';
  exit_delay_bars: 0 | 1 | 2;
  extra_drag_pct_of_capital: 0 | 2 | 3 | 5;
}

export interface PlanInput {
  revision: number;
  capital_inr: number;
  budget_inr: number;
  existing: SleeveInput[];
  candidate: SleeveInput | null;
  scenario: ScenarioConfig;
}

export interface CatalogItem {
  id: StrategyId;
  name: string;
  short_label: string;
  asset: string;
  rule_summary: string;
  descriptive_tag: string;
  exposure_summary: string;
}

export interface EventMeta {
  event_id: string;
  title: string;
  price_type: string;
  resolution: string;
  actual_bars: number;
  expected_bars: number;
  gaps_detected: number;
  start_utc: string;
  end_utc: string;
  is_fallback: boolean;
  fallback_reason: string | null;
  checksum_sha256: string;
}

export interface PresetItem {
  id: string;
  label: string;
  plan: PlanInput;
}

export interface BootstrapResponse {
  session_active: boolean;
  csrf_token: string;
  catalogue: CatalogItem[];
  available_events: EventMeta[];
  oct_10_available: boolean;
  default_event_id: string;
  input_limits: {
    capital_min_inr: number;
    capital_max_inr: number;
    stop_min_pct: number;
    stop_max_pct: number;
    custom_shock_min_pct: number;
    custom_shock_max_pct: number;
    iv_add_min_pts: number;
    iv_add_max_pts: number;
    exit_delay_options: number[];
    drag_pct_options: number[];
  };
  presets: PresetItem[];
  latest_revision: number;
}

export interface StatusResponse {
  app: string;
  tagline: string;
  mode_banner: string;
  development_mode: boolean;
  inr_per_usd: number;
  feed: {
    available: boolean;
    snapshot_id: string | null;
    feed_mode: string;
    source_label: string;
    as_of_utc: string | null;
    received_at_utc: string | null;
    feed_age_seconds: number | null;
    max_quote_age_seconds: number | null;
    cross_leg_skew_seconds: number | null;
    is_stale: boolean;
    frozen_suspected: boolean;
    stale_reasons: string[];
    ws_connected: boolean;
    btc_mark_usd: number | null;
    eth_mark_usd: number | null;
    option_counts: { BTC: number; ETH: number };
    last_error: string | null;
  };
  team_key: {
    badge: string;
    state: string;
    configured: boolean;
    verified_within_5m: boolean;
    last_checked_utc: string | null;
    last_verified_utc: string | null;
    clock_skew_seconds: number | null;
    message: string;
  };
  testnet: {
    public_ok: boolean;
    symbol: string;
    observed_mark_price: number | null;
    checked_at_utc: string | null;
    error: string | null;
    auth_state: string;
    isolated_reference_check: string | null;
    reference_gate_check: Record<string, unknown> | null;
  };
  history: {
    oct_10_available: boolean;
    events_count: number;
  };
}

export interface PlanMetrics {
  label: string;
  allocated_inr: number;
  idle_cash_inr: number;
  budget_inr: number;
  nominal_stop_sum_paise: number;
  no_stop_loss_paise: number;
  ideal_loss_paise: number;
  stressed_loss_paise: number;
  stressed_end_pnl_paise: number;
  no_stop_end_pnl_paise: number;
  headroom_paise: number;
  on_exact_limit: boolean;
  breaches_budget: boolean;
  risk_level: string;
  q_ratio: number;
  worst_bar_index: number;
  worst_time_utc: string;
  losing_together_at_worst: number;
  frozen_at_worst: number;
  active_count: number;
  no_stop_series_paise: number[];
  ideal_series_paise: number[];
  stressed_series_paise: number[];
}

export interface StopTraceSummary {
  strategy_id: StrategyId;
  strategy_name: string;
  allocation_inr: number;
  stop_pct: number;
  stop_basis: 'peak' | 'initial';
  triggered: boolean;
  trigger_bar_index: number | null;
  trigger_time_utc: string | null;
  trigger_equity_paise: number | null;
  exit_bar_index: number | null;
  exit_time_utc: string | null;
  exit_unresolved: boolean;
  signed_gap_paise: number;
  extra_drag_paise: number;
  ideal_exit_pnl_paise: number | null;
  stressed_exit_pnl_paise: number | null;
  no_stop_end_pnl_paise: number;
  no_stop_worst_pnl_paise: number;
  ideal_worst_pnl_paise: number;
  stressed_worst_pnl_paise: number;
  possible_earlier_liquidation: boolean;
  no_stop_series_paise: number[];
  ideal_series_paise: number[];
  stressed_series_paise: number[];
  frozen_in_stressed: boolean[];
}

export interface StrategyFingerprint {
  strategy_id: StrategyId;
  strategy_name: string;
  descriptive_tag: string;
  delta_btc_units: number;
  delta_eth_units: number;
  gamma_btc: number;
  gamma_eth: number;
  vega_1pt_inr: number;
  pnl_up_5pct_paise: number;
  pnl_down_5pct_paise: number;
  pnl_iv_plus_10_paise: number;
  avg_up_down_paise: number;
  detected_exposures: string[];
  classification_label: string;
  plain_english: string;
  tag_comparison_note: string;
}

export interface OverlapReport {
  status: 'ok' | 'withheld' | 'single_strategy';
  reason: string | null;
  stress_days_evaluated: number;
  effective_count: number | null;
  co_loss_pairs: {
    pair_label: string;
    co_loss_2pct_count: number;
    co_loss_5pct_count: number;
    total_days: number;
  }[];
  day_returns: {
    day_utc: string;
    btc_2h_pct: number;
    eth_2h_pct: number;
    returns_pct: Record<string, number>;
  }[];
  methodology_note: string;
}

export interface AnalysisResponse {
  analysis_id: string;
  revision: number;
  plan_hash: string;
  snapshot_id: string;
  as_of_utc: string;
  model_version: string;
  source_manifest: Record<string, unknown>;
  market_mode: string;
  evidence_status: 'ok' | 'not_enough_evidence';
  reasons: string[];
  assumptions: string[];
  request: PlanInput;
  constructions: {
    strategy_id: StrategyId;
    strategy_name: string;
    allocation_inr: number;
    stop_pct: number;
    status: string;
    min_workable_allocation_inr: number;
    reason: string | null;
    expiry_reason: string | null;
    trend_signal_detail: string | null;
  }[];
  instrument_legs: {
    strategy_id: StrategyId;
    strategy_name: string;
    symbol: string;
    product_id: number;
    underlying: string;
    contract_type: string;
    side: string;
    integer_lots: number;
    base_units_per_lot: number;
    signed_units: number;
    strike_price: number | null;
    settlement_time_utc: string | null;
    entry_forward_usd: number;
    entry_mark_usd: number;
    initial_iv: number | null;
    iv_source: string;
    notional_inr: number;
    quote_timestamp_utc: string;
  }[];
  fingerprints: StrategyFingerprint[];
  paths: {
    scenario_title: string;
    is_synthetic: boolean;
    resolution: string;
    resolution_seconds: number;
    timestamps_utc: string[];
    btc_pct_moves: number[];
    eth_pct_moves: number[];
  };
  per_sleeve: StopTraceSummary[];
  before: PlanMetrics;
  candidate_alone: PlanMetrics | null;
  combined: PlanMetrics;
  marginal_loss_paise: number;
  stop_baseline_paise: number;
  depends_on_execution: boolean;
  drag_0pct_loss_paise: number | null;
  drag_5pct_loss_paise: number | null;
  overlap: OverlapReport;
  risk_level: string;
  decision_preview: {
    has_candidate_intent: boolean;
    candidate_id: StrategyId | null;
    candidate_name: string | null;
    candidate_allocation_inr: number;
    would_pass_if_armed: boolean;
    preview_reason: string;
  };
  explanation_facts: {
    driver_sentence: string;
    contributions_at_worst: {
      strategy_id: string;
      strategy_name: string;
      pnl_at_worst_paise: number;
      frozen_at_worst: boolean;
    }[];
  };
  compute_ms: number;
  session_elapsed_seconds: number;
  ml_exposure: {
    strategy_id: string;
    strategy_name: string;
    deterministic_label: string;
    available: boolean;
    predicted_label: string;
    confidence?: number | null;
    entropy?: number | null;
    max_ood_zscore?: number | null;
    abstained: boolean;
    reason: string;
    agrees_with_deterministic: boolean | null;
    inference_ms?: number;
  }[];
  ml_model_report: {
    model_type: string;
    seed: number;
    train_date_range: string;
    test_date_range: string;
    train_last_bar_utc?: string;
    test_first_bar_utc?: string;
    chronological_gap_seconds?: number;
    held_out_parameter_families: string;
    features_used: string[];
    excluded_from_features: string[];
    train_samples: number;
    test_samples: number;
    macro_f1: number;
    accuracy: number;
    confusion_matrix: number[][];
    per_class_support: Record<string, number>;
    per_class_metrics?: {
      class_name: string;
      precision: number;
      recall: number;
      f1: number;
      support: number;
    }[];
    calibration_note?: string;
    baselines: {
      logistic_regression_macro_f1: number;
      majority_dummy_macro_f1: number;
      incremental_value_note: string;
    };
    benchmarks: {
      train_time_ms: number;
      inference_latency_ms_per_sample: number;
      peak_memory_mb: number;
    };
    failure_cases: {
      archetype?: string;
      fwd?: number;
      exp_d?: number;
      iv?: number;
      off?: number;
      true_label?: string;
      pred_label?: string;
      confidence?: number;
    }[];
    abstention_rule: string;
  } | null;
  es99: {
    available: boolean;
    num_paths?: number;
    distinct_blocks?: number;
    bar_interval?: string;
    historical_start_utc?: string;
    historical_end_utc?: string;
    seed?: number;
    jump_pct?: number;
    jump_prob?: number;
    es99_loss_paise?: number;
    median_loss_paise?: number;
    worst_path_loss_paise?: number;
    tail_cutoff_paise?: number;
    tail_path_count?: number;
    histogram?: {
      bin_start_paise: number;
      bin_end_paise: number;
      count: number;
      is_tail_1pct: boolean;
    }[];
    compute_ms?: number;
    note?: string;
    reason?: string;
  } | null;
}

export interface CompareResponse {
  analysis_id: string;
  snapshot_id: string;
  compute_ms: number;
  swaps: {
    strategy_id: StrategyId;
    strategy_name: string;
    status: string;
    reason: string | null;
    allocated_inr: number;
    idle_cash_inr: number;
    combined_stressed_loss_paise: number;
    marginal_loss_paise: number;
    headroom_paise: number;
    breaches_budget: boolean;
    risk_level: string;
    loss_delta_vs_current_paise: number;
  }[];
  resize: {
    requested_allocation_inr: number;
    max_within_budget_inr: number | null;
    step_inr: number;
    released_cash_inr: number;
    remaining_headroom_paise: number | null;
    note: string;
    tested_points: {
      allocation_inr: number;
      status: string;
      combined_stressed_loss_paise?: number;
      headroom_paise?: number;
      within_budget: boolean;
    }[];
  } | null;
}

export interface GuardResponse {
  status: string;
  policy: {
    policy_id: string;
    rule_id: string;
    analysis_id: string;
    plan_hash: string;
    snapshot_id: string;
    candidate_id: StrategyId;
    candidate_name: string;
    candidate_allocation_inr: number;
    budget_inr: number;
    status: string;
    approved_at_utc: string;
    expires_at_utc: string;
    last_evaluated_utc: string;
    last_snapshot_id: string;
    last_estimated_loss_paise: number;
    last_status_reason: string;
    accepted_count: number;
    pinned_legs: {
      symbol: string;
      product_id: number;
      side: string;
      integer_lots: number;
    }[];
  } | null;
  paper_queue: {
    receipt_id: string;
    policy_id: string;
    created_at_utc: string;
    candidate_id: StrategyId;
    candidate_name: string;
    status: string;
    exchange_orders_sent: number;
    legs: { symbol: string; side: string; integer_lots: number; reference_mark_usd: number }[];
  }[];
  queue_count: number;
  audit_log: {
    event_id: string;
    timestamp_utc: string;
    event_type: string;
    reason_code: string;
    message: string;
    snapshot_id: string | null;
    plan_hash: string | null;
    data_mode: string | null;
    symbols: string[];
    lots: number[];
    limit_paise: number | null;
    estimated_loss_paise: number | null;
    queue_count_before: number;
    queue_count_after: number;
    exchange_orders_sent: number;
    decision: 'ALLOW' | 'BLOCK' | 'INFO';
  }[];
  exchange_orders_sent: number;
}

export interface PaperAttemptResponse {
  accepted: boolean;
  decision: string;
  reason_code: string;
  message: string;
  queue_count_before: number;
  queue_count_after: number;
  exchange_orders_sent: number;
  audit_event: GuardResponse['audit_log'][number];
  paper_item: GuardResponse['paper_queue'][number] | null;
}
