import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ComparePanel } from './components/ComparePanel';
import { EntryGuardPanel } from './components/EntryGuardPanel';
import { EvidenceDrawer, type EvidenceTab } from './components/EvidenceDrawer';
import { ReplayChart } from './components/ReplayChart';
import { formatInr, formatIst, formatPaise } from './format';
import type {
  AnalysisResponse,
  BootstrapResponse,
  CompareResponse,
  GuardResponse,
  PaperAttemptResponse,
  PlanInput,
  StatusResponse,
  StrategyId,
} from './types';

function clonePlan(p: PlanInput): PlanInput {
  return JSON.parse(JSON.stringify(p)) as PlanInput;
}

function validatePlanLocally(plan: PlanInput): string[] {
  const errs: string[] = [];
  if (!Number.isInteger(plan.capital_inr) || plan.capital_inr < 1000 || plan.capital_inr > 10_000_000) {
    errs.push('Capital must be an integer between ₹1,000 and ₹1,00,00,000.');
  }
  if (!Number.isInteger(plan.budget_inr) || plan.budget_inr <= 0 || plan.budget_inr > plan.capital_inr) {
    errs.push('Loss budget must be a positive integer up to total capital.');
  }
  const allSleeves = [...plan.existing, ...(plan.candidate ? [plan.candidate] : [])];
  const totalAlloc = allSleeves.reduce((s, x) => s + x.allocation_inr, 0);
  if (totalAlloc > plan.capital_inr) {
    errs.push(`Total allocated (${formatInr(totalAlloc)}) exceeds capital (${formatInr(plan.capital_inr)}).`);
  }
  if (totalAlloc <= 0) {
    errs.push('Allocate at least ₹1,000 to one strategy sleeve.');
  }
  const ids = allSleeves.map((s) => s.id);
  if (new Set(ids).size !== ids.length) {
    errs.push('Duplicate strategy selected. Each strategy ID may appear at most once.');
  }
  for (const s of allSleeves) {
    if (!Number.isInteger(s.allocation_inr) || s.allocation_inr < 0) {
      errs.push(`Allocation for ${s.id} must be a non-negative integer.`);
    }
    if (!Number.isFinite(s.stop_pct) || s.stop_pct < 5 || s.stop_pct > 95) {
      errs.push(`Stop for ${s.id} must be between 5% and 95%.`);
    }
  }
  return errs;
}

const TrashIcon: React.FC = () => (
  <svg width="15" height="15" viewBox="0 0 16 16" fill="none" aria-hidden="true">
    <path d="M2.5 4.5H13.5M6 4.5V3H10V4.5M5 4.5L5.5 13H10.5L11 4.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);

export const App: React.FC = () => {
  const [bootstrap, setBootstrap] = useState<BootstrapResponse | null>(null);
  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [plan, setPlan] = useState<PlanInput | null>(null);
  const [selectedPresetId, setSelectedPresetId] = useState<string>('priya_default');
  const [undoStack, setUndoStack] = useState<PlanInput[]>([]);
  const [analysis, setAnalysis] = useState<AnalysisResponse | null>(null);
  const [comparison, setComparison] = useState<CompareResponse | null>(null);
  const [guard, setGuard] = useState<GuardResponse | null>(null);

  const [bootError, setBootError] = useState<string | null>(null);
  const [analyzeError, setAnalyzeError] = useState<string | null>(null);
  const [analyzing, setAnalyzing] = useState<boolean>(false);
  const [comparing, setComparing] = useState<boolean>(false);
  const [isOutdated, setIsOutdated] = useState<boolean>(false);

  const [drawerOpen, setDrawerOpen] = useState<boolean>(false);
  const [drawerTab, setDrawerTab] = useState<EvidenceTab>('ml');

  const [baselineLossPaise, setBaselineLossPaise] = useState<number | null>(null);
  const [baselineBudgetInr, setBaselineBudgetInr] = useState<number | null>(null);

  const csrfRef = useRef<string>('');
  const revRef = useRef<number>(0);
  const abortRef = useRef<AbortController | null>(null);

  const refreshStatusAndGuard = useCallback(async () => {
    try {
      const [stRes, gdRes] = await Promise.all([
        fetch('/api/status', { cache: 'no-store' }),
        fetch('/api/guard', { cache: 'no-store' }),
      ]);
      if (stRes.ok) {
        setStatus((await stRes.json()) as StatusResponse);
      }
      if (gdRes.ok) {
        setGuard((await gdRes.json()) as GuardResponse);
      }
    } catch {
      // Keep UI truthful on network failure
    }
  }, []);

  const executeAnalyze = useCallback(
    async (targetPlan: PlanInput) => {
      const errs = validatePlanLocally(targetPlan);
      if (errs.length > 0) {
        setAnalyzing(false);
        return;
      }

      if (abortRef.current) {
        abortRef.current.abort();
      }
      const controller = new AbortController();
      abortRef.current = controller;

      const nextRev = revRef.current + 1;
      revRef.current = nextRev;
      const payload: PlanInput = { ...targetPlan, revision: nextRev };

      setAnalyzing(true);
      setAnalyzeError(null);
      try {
        const res = await fetch('/api/analyze', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRF-Token': csrfRef.current,
          },
          body: JSON.stringify(payload),
          signal: controller.signal,
        });
        const data = await res.json();
        if (!res.ok) {
          throw new Error(data.detail || `Analysis failed (HTTP ${res.status})`);
        }
        if (nextRev !== revRef.current) return;
        const rec = data as AnalysisResponse;
        setAnalysis(rec);
        setComparison(null);
        setIsOutdated(false);
        setBaselineLossPaise((prev) => (prev === null ? rec.combined.stressed_loss_paise : prev));
        setBaselineBudgetInr((prev) => (prev === null ? rec.request.budget_inr : prev));
        void refreshStatusAndGuard();
      } catch (err) {
        if (err instanceof DOMException && err.name === 'AbortError') return;
        if (nextRev === revRef.current) {
          setAnalyzeError(err instanceof Error ? err.message : 'Network error during analysis.');
        }
      } finally {
        if (nextRev === revRef.current) {
          setAnalyzing(false);
        }
      }
    },
    [refreshStatusAndGuard]
  );

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const res = await fetch('/api/bootstrap', { cache: 'no-store' });
        if (!res.ok) throw new Error(`Bootstrap failed (${res.status})`);
        const boot = (await res.json()) as BootstrapResponse;
        if (!active) return;
        csrfRef.current = boot.csrf_token;
        revRef.current = boot.latest_revision || 0;
        setBootstrap(boot);
        const initialPlan = clonePlan(boot.presets[0].plan);
        setPlan(initialPlan);
        await refreshStatusAndGuard();
        await executeAnalyze(initialPlan);
      } catch (e) {
        if (active) {
          setBootError(e instanceof Error ? e.message : 'Failed to connect to local Algo X-Ray server.');
        }
      }
    })();
    return () => {
      active = false;
    };
  }, [executeAnalyze, refreshStatusAndGuard]);

  useEffect(() => {
    const id = window.setInterval(() => {
      void refreshStatusAndGuard();
    }, 4000);
    return () => window.clearInterval(id);
  }, [refreshStatusAndGuard]);

  const firstMountSkipRef = useRef(true);
  useEffect(() => {
    if (!plan || !bootstrap) return;
    if (firstMountSkipRef.current) {
      firstMountSkipRef.current = false;
      return;
    }
    const errs = validatePlanLocally(plan);
    setIsOutdated(true);
    if (errs.length > 0) return;

    const timer = window.setTimeout(() => {
      void executeAnalyze(plan);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [plan, bootstrap, executeAnalyze]);

  const updatePlan = (updater: (prev: PlanInput) => PlanInput, pushUndo = true) => {
    setPlan((prev) => {
      if (!prev) return prev;
      if (pushUndo) {
        setUndoStack((st) => [...st.slice(-10), clonePlan(prev)]);
      }
      return updater(clonePlan(prev));
    });
  };

  const localErrors = useMemo(() => (plan ? validatePlanLocally(plan) : []), [plan]);

  const allocatedInr = useMemo(() => {
    if (!plan) return 0;
    return (
      plan.existing.reduce((s, x) => s + x.allocation_inr, 0) +
      (plan.candidate ? plan.candidate.allocation_inr : 0)
    );
  }, [plan]);

  const idleInr = plan ? Math.max(0, plan.capital_inr - allocatedInr) : 0;
  const nominalStopInr = useMemo(() => {
    if (!plan) return 0;
    const all = [...plan.existing, ...(plan.candidate ? [plan.candidate] : [])];
    return all.reduce((s, x) => s + x.allocation_inr * (x.stop_pct / 100), 0);
  }, [plan]);

  const usedIds = useMemo(() => {
    if (!plan) return new Set<StrategyId>();
    const set = new Set<StrategyId>(plan.existing.map((s) => s.id));
    if (plan.candidate) set.add(plan.candidate.id);
    return set;
  }, [plan]);

  const handleRunCompare = async (mode: 'swap' | 'resize' | 'both') => {
    if (!analysis) return;
    setComparing(true);
    try {
      const res = await fetch('/api/compare', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRF-Token': csrfRef.current,
        },
        body: JSON.stringify({ analysis_id: analysis.analysis_id, mode, step_inr: 1000 }),
      });
      if (!res.ok) {
        const d = await res.json();
        throw new Error(d.detail || 'Comparison failed');
      }
      setComparison((await res.json()) as CompareResponse);
    } catch (e) {
      setAnalyzeError(e instanceof Error ? e.message : 'Comparison failed');
    } finally {
      setComparing(false);
    }
  };

  const handleApproveGuard = async () => {
    if (!analysis) return;
    const res = await fetch('/api/guard/approve', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRF-Token': csrfRef.current,
      },
      body: JSON.stringify({ analysis_id: analysis.analysis_id, explicit_consent: true }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Guard approval failed');
    await refreshStatusAndGuard();
  };

  const handleRevokeGuard = async () => {
    await fetch('/api/guard/revoke', {
      method: 'POST',
      headers: { 'X-CSRF-Token': csrfRef.current },
    });
    await refreshStatusAndGuard();
  };

  const handleAttemptPaper = async (): Promise<PaperAttemptResponse | null> => {
    if (!analysis || !guard?.policy) return null;
    const idem = `att-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    const res = await fetch('/api/paper/attempt', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRF-Token': csrfRef.current,
      },
      body: JSON.stringify({
        analysis_id: analysis.analysis_id,
        policy_id: guard.policy.policy_id,
        idempotency_key: idem,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Paper attempt failed');
    await refreshStatusAndGuard();
    return data as PaperAttemptResponse;
  };

  const handleResetDemo = async () => {
    const res = await fetch('/api/reset', {
      method: 'POST',
      headers: { 'X-CSRF-Token': csrfRef.current },
    });
    if (!res.ok) return;
    const data = await res.json();
    csrfRef.current = data.csrf_token;
    revRef.current = 0;
    setSelectedPresetId('priya_default');
    setUndoStack([]);
    setComparison(null);
    setBaselineLossPaise(null);
    setBaselineBudgetInr(null);
    const freshPlan = clonePlan(data.default_plan as PlanInput);
    firstMountSkipRef.current = true;
    setPlan(freshPlan);
    await refreshStatusAndGuard();
    await executeAnalyze(freshPlan);
  };

  const openEvidence = (tab: EvidenceTab) => {
    setDrawerTab(tab);
    setDrawerOpen(true);
  };

  if (bootError) {
    return (
      <main className="app-shell">
        <div className="banner banner-red">
          <span><strong>Connection error:</strong> {bootError}</span>
          <button type="button" className="btn btn-sm" onClick={() => window.location.reload()}>
            Retry
          </button>
        </div>
      </main>
    );
  }

  if (!bootstrap || !plan) {
    return (
      <main className="app-shell">
        <div className="card">Loading Algo X-Ray and live Delta India quotes…</div>
      </main>
    );
  }

  const catalogById = Object.fromEntries(bootstrap.catalogue.map((c) => [c.id, c]));
  const hasNewPrices =
    status?.feed.snapshot_id &&
    analysis?.snapshot_id &&
    status.feed.snapshot_id !== analysis.snapshot_id;

  const feedAgeText =
    status?.feed.feed_age_seconds !== null && status?.feed.feed_age_seconds !== undefined
      ? `${status.feed.feed_age_seconds.toFixed(0)}s`
      : 'Offline';

  const feedPillClass =
    !status?.feed.available || status.feed.feed_mode === 'offline'
      ? 'pill-bad'
      : status.feed.is_stale
      ? 'pill-warn'
      : 'pill-live';

  const shortKeyLabel =
    status?.team_key.state === 'verified'
      ? 'Key: Verified'
      : status?.team_key.state === 'failed' || status?.team_key.state === 'setup_error'
      ? 'Key: Check failed'
      : 'Key: Pending';

  const combined = analysis?.combined;
  const budgetPaise = (analysis?.request.budget_inr ?? 1) * 100;
  const utilPct = combined ? Math.round((combined.stressed_loss_paise / budgetPaise) * 1000) / 10 : 0;
  const isNearLimit = !!combined && !combined.breaches_budget && utilPct >= 80;

  const heroToneClass =
    !analysis || analysis.evidence_status !== 'ok' || analysis.depends_on_execution
      ? 'hero-uncertain'
      : combined?.breaches_budget
      ? 'hero-breach'
      : isNearLimit
      ? 'hero-near'
      : 'hero-pass';

  const compliancePill =
    !analysis || analysis.evidence_status !== 'ok'
      ? { label: 'Insufficient evidence', cls: 'pill-warn' }
      : combined?.breaches_budget
      ? { label: 'Over budget', cls: 'pill-bad' }
      : isNearLimit
      ? { label: 'Near limit', cls: 'pill-warn' }
      : { label: 'Within budget', cls: 'pill-live' };

  const utilColor = combined?.breaches_budget ? '#dc2626' : isNearLimit ? '#d97706' : '#16a34a';

  // Before vs after & sleeve contribution bar maxima
  const beforeLossP = analysis?.before.stressed_loss_paise ?? 0;
  const combLossP = combined?.stressed_loss_paise ?? 0;
  const maxBarRef = Math.max(1, beforeLossP, combLossP, budgetPaise);
  const worstIdx = combined?.worst_bar_index ?? 0;
  const maxContribAbs = analysis
    ? Math.max(1, ...analysis.per_sleeve.map((s) => Math.abs(s.stressed_series_paise[worstIdx] ?? 0)))
    : 1;

  return (
    <div className="app-shell">
      <header className="top-header">
        <div className="brand-group">
          <svg className="brand-logo" viewBox="0 0 32 32" fill="none" aria-hidden="true">
            <rect width="32" height="32" rx="7" fill="#0F1E36" />
            <path d="M6 20L12 13L17 17L26 8" stroke="#60A5FA" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
            <path d="M6 24H26" stroke="#94A3B8" strokeWidth="1.5" strokeDasharray="3 2" />
            <circle cx="17" cy="17" r="2.5" fill="#EF4444" stroke="#FFFFFF" strokeWidth="1" />
          </svg>
          <div>
            <h1 className="brand-title">Algo X-Ray</h1>
            <div className="brand-tag">See the crash before you subscribe</div>
          </div>
        </div>

        <div className="header-pills">
          <span className={`pill pill-fixed-feed ${feedPillClass}`} title={status?.feed.source_label ?? ''}>
            <span className="status-dot" />
            {status?.feed.ws_connected ? 'Live WS' : status?.feed.feed_mode ?? 'Feed'} · {feedAgeText}
          </span>
          <span className="pill pill-subtle" title={status?.team_key.message ?? ''}>
            {shortKeyLabel}
          </span>
          <button
            type="button"
            className={`btn btn-sm ${hasNewPrices ? 'btn-primary' : ''}`}
            onClick={() => void executeAnalyze(plan)}
            title="Re-run analysis on latest server snapshot"
          >
            {hasNewPrices ? 'New prices · Refresh' : 'Refresh'}
          </button>
          <button type="button" className="btn btn-sm" onClick={() => openEvidence('ml')}>
            Evidence
          </button>
          <button type="button" className="btn btn-sm" onClick={() => void handleResetDemo()}>
            Reset
          </button>
        </div>
      </header>

      <div className="question-bar">
        <p className="question-text">What happens if these strategies lose together?</p>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <span className="pill pill-blue">Reference strategies · Paper entries only</span>
          {status?.feed.btc_mark_usd && status?.feed.eth_mark_usd && (
            <span className="muted num">
              BTCUSD ${status.feed.btc_mark_usd.toLocaleString(undefined, { maximumFractionDigits: 1 })} · ETHUSD $
              {status.feed.eth_mark_usd.toLocaleString(undefined, { maximumFractionDigits: 2 })} · ₹
              {status.inr_per_usd}/USD
            </span>
          )}
        </div>
      </div>

      {status?.feed.is_stale && (
        <div className="banner banner-amber">
          <span>
            <strong>Stale or incomplete feed:</strong> {status.feed.stale_reasons.join(', ')}. Last values shown for
            inspection only; paper entry guard cannot pass on stale quotes.
          </span>
          <button type="button" className="btn btn-sm" onClick={() => void executeAnalyze(plan)}>
            Retry live snapshot
          </button>
        </div>
      )}

      {analyzeError && (
        <div className="banner banner-red">
          <span><strong>Analysis error:</strong> {analyzeError}</span>
          <button type="button" className="btn btn-sm" onClick={() => void executeAnalyze(plan)}>
            Retry
          </button>
        </div>
      )}

      <div className="first-screen-grid">
        {/* LEFT COLUMN: BUILD PLAN */}
        <section className="card" aria-labelledby="plan-heading">
          <div className="card-header">
            <h2 id="plan-heading" className="card-title">
              1. Build plan
            </h2>
            <select
              aria-label="Load demo preset"
              className="select"
              style={{ width: 'auto', maxWidth: 235, fontSize: '0.78rem', padding: '4px 8px' }}
              value={selectedPresetId}
              onChange={(e) => {
                const chosen = bootstrap.presets.find((pr) => pr.id === e.target.value);
                if (!chosen) return;
                setSelectedPresetId(chosen.id);
                updatePlan(() => clonePlan(chosen.plan));
              }}
            >
              {bootstrap.presets.map((pr) => (
                <option key={pr.id} value={pr.id}>
                  Preset: {pr.label}
                </option>
              ))}
            </select>
          </div>

          <div className="field-grid-2">
            <div>
              <label htmlFor="capital-input" className="field-label">
                Total capital ({formatInr(plan.capital_inr)})
              </label>
              <input
                id="capital-input"
                type="number"
                className="input"
                min={1000}
                max={10000000}
                step={1000}
                value={plan.capital_inr}
                onChange={(e) =>
                  updatePlan((p) => ({ ...p, capital_inr: Math.max(0, Math.round(Number(e.target.value) || 0)) }))
                }
              />
            </div>
            <div>
              <label htmlFor="budget-input" className="field-label">
                Loss budget ({formatInr(plan.budget_inr)})
              </label>
              <input
                id="budget-input"
                type="number"
                className="input"
                min={1}
                max={plan.capital_inr}
                step={1000}
                value={plan.budget_inr}
                onChange={(e) =>
                  updatePlan((p) => ({ ...p, budget_inr: Math.max(0, Math.round(Number(e.target.value) || 0)) }))
                }
              />
            </div>
          </div>

          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', margin: '8px 0 6px' }}>
            <span className="field-label" style={{ margin: 0 }}>
              Existing portfolio ({plan.existing.length})
            </span>
            {plan.existing.length < 4 && usedIds.size < 5 && (
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => {
                  const avail = bootstrap.catalogue.find((c) => !usedIds.has(c.id));
                  if (!avail) return;
                  updatePlan((p) => ({
                    ...p,
                    existing: [...p.existing, { id: avail.id, allocation_inr: 30000, stop_pct: 20 }],
                  }));
                }}
              >
                + Add existing
              </button>
            )}
          </div>

          {plan.existing.map((sl, idx) => (
            <div key={`ex-${idx}`} className="sleeve-row">
              <div className="sleeve-top">
                <select
                  aria-label={`Existing strategy ${idx + 1}`}
                  className="select"
                  value={sl.id}
                  onChange={(e) => {
                    const nextId = e.target.value as StrategyId;
                    updatePlan((p) => {
                      p.existing[idx].id = nextId;
                      return p;
                    });
                  }}
                >
                  {bootstrap.catalogue.map((c) => {
                    const takenElsewhere =
                      plan.candidate?.id === c.id ||
                      plan.existing.some((other, j) => j !== idx && other.id === c.id);
                    return (
                      <option key={c.id} value={c.id} disabled={takenElsewhere}>
                        {c.short_label} ({c.id}) — {c.exposure_summary}
                      </option>
                    );
                  })}
                </select>
                <button
                  type="button"
                  className="btn-icon"
                  aria-label={`Remove existing strategy ${sl.id}`}
                  title="Remove strategy"
                  onClick={() =>
                    updatePlan((p) => {
                      p.existing.splice(idx, 1);
                      return p;
                    })
                  }
                >
                  <TrashIcon />
                </button>
              </div>
              <div className="sleeve-controls">
                <div>
                  <label className="field-label" htmlFor={`ex-alloc-${idx}`}>
                    Allocation ({formatInr(sl.allocation_inr)})
                  </label>
                  <input
                    id={`ex-alloc-${idx}`}
                    type="number"
                    className="input"
                    min={0}
                    step={1000}
                    value={sl.allocation_inr}
                    onChange={(e) =>
                      updatePlan((p) => {
                        p.existing[idx].allocation_inr = Math.max(0, Math.round(Number(e.target.value) || 0));
                        return p;
                      })
                    }
                  />
                </div>
                <div>
                  <label className="field-label" htmlFor={`ex-stop-${idx}`}>
                    Stop %
                  </label>
                  <input
                    id={`ex-stop-${idx}`}
                    type="number"
                    className="input"
                    min={5}
                    max={95}
                    step={1}
                    value={sl.stop_pct}
                    onChange={(e) =>
                      updatePlan((p) => {
                        p.existing[idx].stop_pct = Number(e.target.value) || 20;
                        return p;
                      })
                    }
                  />
                </div>
              </div>
            </div>
          ))}

          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', margin: '8px 0 6px' }}>
            <span className="field-label" style={{ margin: 0, color: 'var(--blue)' }}>
              Proposed candidate to add
            </span>
            {!plan.candidate && usedIds.size < 5 && (
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => {
                  const avail = bootstrap.catalogue.find((c) => !usedIds.has(c.id));
                  if (!avail) return;
                  updatePlan((p) => ({
                    ...p,
                    candidate: { id: avail.id, allocation_inr: 66000, stop_pct: 20 },
                  }));
                }}
              >
                + Add candidate
              </button>
            )}
          </div>

          {plan.candidate && (
            <div className="sleeve-row sleeve-row-cand">
              <div className="sleeve-top">
                <select
                  aria-label="Candidate strategy"
                  className="select"
                  value={plan.candidate.id}
                  onChange={(e) => {
                    const nextId = e.target.value as StrategyId;
                    updatePlan((p) => {
                      if (p.candidate) p.candidate.id = nextId;
                      return p;
                    });
                  }}
                >
                  {bootstrap.catalogue.map((c) => {
                    const taken = plan.existing.some((ex) => ex.id === c.id);
                    return (
                      <option key={c.id} value={c.id} disabled={taken}>
                        {c.short_label} ({c.id}) — {c.exposure_summary}
                      </option>
                    );
                  })}
                </select>
                <button
                  type="button"
                  className="btn-icon"
                  aria-label="Remove candidate strategy"
                  title="Remove candidate"
                  onClick={() => updatePlan((p) => ({ ...p, candidate: null }))}
                >
                  <TrashIcon />
                </button>
              </div>
              <div className="sleeve-controls">
                <div>
                  <label className="field-label" htmlFor="cand-alloc">
                    Allocation ({formatInr(plan.candidate.allocation_inr)})
                  </label>
                  <input
                    id="cand-alloc"
                    type="number"
                    className="input"
                    min={0}
                    step={1000}
                    value={plan.candidate.allocation_inr}
                    onChange={(e) =>
                      updatePlan((p) => {
                        if (p.candidate) {
                          p.candidate.allocation_inr = Math.max(0, Math.round(Number(e.target.value) || 0));
                        }
                        return p;
                      })
                    }
                  />
                </div>
                <div>
                  <label className="field-label" htmlFor="cand-stop">
                    Stop %
                  </label>
                  <input
                    id="cand-stop"
                    type="number"
                    className="input"
                    min={5}
                    max={95}
                    step={1}
                    value={plan.candidate.stop_pct}
                    onChange={(e) =>
                      updatePlan((p) => {
                        if (p.candidate) p.candidate.stop_pct = Number(e.target.value) || 20;
                        return p;
                      })
                    }
                  />
                </div>
              </div>
              <div className="muted" style={{ marginTop: 4 }}>
                {catalogById[plan.candidate.id]?.rule_summary}
              </div>
            </div>
          )}

          <div className="summary-strip">
            <span>Allocated: <strong className="num">{formatInr(allocatedInr)}</strong></span>
            <span>Idle cash: <strong className="num">{formatInr(idleInr)}</strong></span>
            <span title="Sanity check only: sum of allocation × stop %">
              Nominal stops: <strong className="num">{formatInr(nominalStopInr)}</strong>
            </span>
          </div>

          {localErrors.map((err, i) => (
            <div key={i} className="error-inline">{err}</div>
          ))}

          {/* Collapsible Advanced Simulation Settings */}
          <details style={{ marginTop: 10 }}>
            <summary style={{ cursor: 'pointer', fontWeight: 600, fontSize: '0.84rem', color: 'var(--ink-navy)' }}>
              Advanced simulation settings ({plan.scenario.kind === 'historical' ? 'Historical' : 'Custom'} · +{plan.scenario.iv_add_points} IV · {plan.scenario.extra_drag_pct_of_capital}% drag)
            </summary>
            <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 8 }}>
              <div className="field-grid-2" style={{ marginBottom: 0 }}>
                <div>
                  <label htmlFor="scenario-kind" className="field-label">Path source</label>
                  <select
                    id="scenario-kind"
                    className="select"
                    value={plan.scenario.kind}
                    onChange={(e) =>
                      updatePlan((p) => ({
                        ...p,
                        scenario: { ...p.scenario, kind: e.target.value as 'historical' | 'custom' },
                      }))
                    }
                  >
                    <option value="historical">Verified Delta history</option>
                    <option value="custom">Custom synthetic shock</option>
                  </select>
                </div>

                {plan.scenario.kind === 'historical' ? (
                  <div>
                    <label htmlFor="event-select" className="field-label">Historical event</label>
                    <select
                      id="event-select"
                      className="select"
                      value={plan.scenario.event_id}
                      onChange={(e) =>
                        updatePlan((p) => ({
                          ...p,
                          scenario: { ...p.scenario, event_id: e.target.value },
                        }))
                      }
                    >
                      {bootstrap.available_events.map((ev) => (
                        <option key={ev.event_id} value={ev.event_id}>
                          {ev.title}
                        </option>
                      ))}
                    </select>
                  </div>
                ) : (
                  <div>
                    <label htmlFor="custom-shape" className="field-label">Synthetic shape</label>
                    <select
                      id="custom-shape"
                      className="select"
                      value={plan.scenario.custom_path_shape}
                      onChange={(e) =>
                        updatePlan((p) => ({
                          ...p,
                          scenario: { ...p.scenario, custom_path_shape: e.target.value as 'jump' | 'gradual' },
                        }))
                      }
                    >
                      <option value="gradual">Gradual 2h ramp</option>
                      <option value="jump">Instant jump</option>
                    </select>
                  </div>
                )}
              </div>

              {plan.scenario.kind === 'custom' && (
                <div className="field-grid-2" style={{ marginBottom: 0 }}>
                  <div>
                    <label htmlFor="custom-btc" className="field-label">BTC shock (%)</label>
                    <input
                      id="custom-btc"
                      type="number"
                      className="input"
                      min={-50}
                      max={50}
                      value={plan.scenario.custom_btc_pct}
                      onChange={(e) =>
                        updatePlan((p) => ({
                          ...p,
                          scenario: {
                            ...p.scenario,
                            custom_btc_pct: Math.max(-50, Math.min(50, Number(e.target.value) || 0)),
                          },
                        }))
                      }
                    />
                  </div>
                  <div>
                    <label htmlFor="custom-eth" className="field-label">ETH shock (%)</label>
                    <input
                      id="custom-eth"
                      type="number"
                      className="input"
                      min={-50}
                      max={50}
                      value={plan.scenario.custom_eth_pct}
                      onChange={(e) =>
                        updatePlan((p) => ({
                          ...p,
                          scenario: {
                            ...p.scenario,
                            custom_eth_pct: Math.max(-50, Math.min(50, Number(e.target.value) || 0)),
                          },
                        }))
                      }
                    />
                  </div>
                </div>
              )}

              <div className="field-grid-2" style={{ marginBottom: 0 }}>
                <div>
                  <label htmlFor="iv-stress" className="field-label">
                    IV stress (+{plan.scenario.iv_add_points} vol pts)
                  </label>
                  <input
                    id="iv-stress"
                    type="range"
                    min={0}
                    max={100}
                    step={5}
                    value={plan.scenario.iv_add_points}
                    onChange={(e) =>
                      updatePlan((p) => ({
                        ...p,
                        scenario: { ...p.scenario, iv_add_points: Number(e.target.value) },
                      }))
                    }
                    style={{ width: '100%' }}
                  />
                </div>
                <div>
                  <label htmlFor="stop-basis" className="field-label">Stop basis</label>
                  <select
                    id="stop-basis"
                    className="select"
                    value={plan.scenario.stop_basis}
                    onChange={(e) =>
                      updatePlan((p) => ({
                        ...p,
                        scenario: { ...p.scenario, stop_basis: e.target.value as 'peak' | 'initial' },
                      }))
                    }
                  >
                    <option value="peak">Running peak equity</option>
                    <option value="initial">Fixed initial capital</option>
                  </select>
                </div>
              </div>

              <div className="field-grid-2" style={{ marginBottom: 0 }}>
                <div>
                  <label htmlFor="delay-bars" className="field-label">Exit delay</label>
                  <select
                    id="delay-bars"
                    className="select"
                    value={plan.scenario.exit_delay_bars}
                    onChange={(e) =>
                      updatePlan((p) => ({
                        ...p,
                        scenario: { ...p.scenario, exit_delay_bars: Number(e.target.value) as 0 | 1 | 2 },
                      }))
                    }
                  >
                    <option value={0}>0 bars (same bar)</option>
                    <option value={1}>1 bar delay</option>
                    <option value={2}>2 bars delay</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="drag-pct" className="field-label">Extra execution drag</label>
                  <select
                    id="drag-pct"
                    className="select"
                    value={plan.scenario.extra_drag_pct_of_capital}
                    onChange={(e) =>
                      updatePlan((p) => ({
                        ...p,
                        scenario: {
                          ...p.scenario,
                          extra_drag_pct_of_capital: Number(e.target.value) as 0 | 2 | 3 | 5,
                        },
                      }))
                    }
                  >
                    <option value={0}>0% of capital</option>
                    <option value={2}>2% of capital (default)</option>
                    <option value={3}>3% of capital</option>
                    <option value={5}>5% of capital</option>
                  </select>
                </div>
              </div>
            </div>
          </details>
        </section>

        {/* RIGHT COLUMN: PRIMARY X-RAY ANSWER */}
        <section className="card" aria-labelledby="xray-heading">
          <div className="card-header">
            <div>
              <h2 id="xray-heading" className="card-title">
                2. X-Ray Result
              </h2>
              {analysis && (
                <div className="muted">
                  {analysis.paths.scenario_title} · As of {formatIst(analysis.as_of_utc)}
                </div>
              )}
            </div>
            {analysis && (
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                <button type="button" className="btn btn-sm" onClick={() => openEvidence('legs')}>
                  Why?
                </button>
                <button type="button" className="btn btn-sm" onClick={() => openEvidence('ml')}>
                  AI &amp; ML
                </button>
                <button type="button" className="btn btn-sm" onClick={() => openEvidence('es99')}>
                  Monte Carlo ES99
                </button>
              </div>
            )}
          </div>

          {!analysis && analyzing && <p>Running Black-76 repricing and historical replay…</p>}

          {analysis && combined && (
            <div style={isOutdated ? { opacity: 0.62 } : undefined}>
              {isOutdated && (
                <div className="banner banner-amber" style={{ marginBottom: 8 }}>
                  <span>Updating result for your latest edit…</span>
                </div>
              )}

              <div className={`hero-outcome ${heroToneClass}`}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 6 }}>
                  <strong style={{ fontSize: '1.04rem' }}>
                    {analysis.evidence_status !== 'ok'
                      ? 'Not enough evidence to pass entry'
                      : combined.breaches_budget
                      ? `Exceeds ₹${analysis.request.budget_inr.toLocaleString('en-IN')} limit by ${formatPaise(-combined.headroom_paise)}`
                      : combined.on_exact_limit
                      ? 'Exactly on your loss limit'
                      : isNearLimit
                      ? `Near limit (${formatPaise(combined.headroom_paise)} headroom left)`
                      : `Within budget (${formatPaise(combined.headroom_paise)} headroom)`}
                  </strong>
                  <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                    <span className={`pill ${compliancePill.cls}`}>{compliancePill.label}</span>
                    <span className="pill">Severity: {analysis.risk_level}</span>
                  </div>
                </div>

                <div className="hero-numbers">
                  <div>
                    <div className="metric-label">Stressed stop loss</div>
                    <div className="metric-val" style={{ color: combined.breaches_budget ? 'var(--red)' : 'var(--ink-navy)' }}>
                      {formatPaise(combined.stressed_loss_paise)}
                    </div>
                  </div>
                  <div>
                    <div className="metric-label">Your loss budget</div>
                    <div className="metric-val">{formatInr(analysis.request.budget_inr)}</div>
                  </div>
                  <div>
                    <div className="metric-label">Candidate adds (marginal)</div>
                    <div className="metric-val" style={{ color: analysis.marginal_loss_paise > 0 ? 'var(--red)' : 'var(--green)' }}>
                      {analysis.request.candidate ? formatPaise(analysis.marginal_loss_paise, true) : '—'}
                    </div>
                  </div>
                </div>

                {/* Dynamic Loss-Budget Utilization Meter */}
                <div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.75rem', fontWeight: 600 }}>
                    <span>Loss budget utilization</span>
                    <span className="num">{utilPct.toFixed(1)}% of {formatInr(analysis.request.budget_inr)}</span>
                  </div>
                  <div className="util-track" role="progressbar" aria-valuenow={Math.min(100, Math.round(utilPct))} aria-valuemin={0} aria-valuemax={100}>
                    <div
                      className="util-fill"
                      style={{
                        width: `${Math.min(100, Math.max(0, utilPct))}%`,
                        background: utilColor,
                      }}
                    />
                  </div>
                </div>

                <div className="riskometer-bar" aria-label={`Riskometer severity ${analysis.risk_level}`}>
                  {(['Low', 'Moderate', 'Elevated', 'High', 'Very high'] as const).map((lvl) => {
                    const isActive = analysis.risk_level === lvl;
                    const cls = isActive ? `active-${lvl.split(' ')[0]}` : '';
                    return (
                      <div key={lvl} className={`risk-seg ${cls}`}>
                        {lvl}
                      </div>
                    );
                  })}
                </div>

                <p style={{ margin: '6px 0 0', fontSize: '0.86rem' }}>
                  {analysis.explanation_facts.driver_sentence}
                </p>
                <div className="muted" style={{ marginTop: 3 }}>
                  No-stop worst loss: <strong className="num">{formatPaise(combined.no_stop_loss_paise)}</strong> · Actual losses can exceed these scenarios.
                </div>
              </div>

              {analysis.reasons.length > 0 && (
                <div className="banner banner-amber" style={{ marginBottom: 8 }}>
                  <span><strong>Evidence notes:</strong> {analysis.reasons.join(' · ')}</span>
                </div>
              )}

              {/* Compact Before-vs-After & Strategy Loss Contribution Visual */}
              <div className="mini-bars-grid">
                <div className="mini-bar-card">
                  <strong style={{ fontSize: '0.78rem' }}>Before vs. Combined Loss</strong>
                  {[
                    { label: 'Before (A+B)', val: beforeLossP, color: '#64748b' },
                    { label: 'Combined', val: combLossP, color: combined.breaches_budget ? '#dc2626' : '#1d4ed8' },
                    { label: 'Loss Budget', val: budgetPaise, color: '#0f1e36' },
                  ].map((b) => (
                    <div key={b.label} className="hbar-row">
                      <span>{b.label}</span>
                      <div className="hbar-bg">
                        <div className="hbar-fg" style={{ width: `${Math.min(100, Math.round((b.val / maxBarRef) * 100))}%`, background: b.color }} />
                      </div>
                      <span className="num" style={{ textAlign: 'right' }}>{formatPaise(b.val)}</span>
                    </div>
                  ))}
                </div>
                <div className="mini-bar-card">
                  <strong style={{ fontSize: '0.78rem' }}>Trough Loss Contributions</strong>
                  {analysis.per_sleeve.map((s) => {
                    const p = s.stressed_series_paise[worstIdx] ?? 0;
                    const wPct = Math.min(100, Math.round((Math.abs(p) / maxContribAbs) * 100));
                    return (
                      <div key={s.strategy_id} className="hbar-row">
                        <span>{catalogById[s.strategy_id]?.short_label ?? s.strategy_id}</span>
                        <div className="hbar-bg">
                          <div className="hbar-fg" style={{ width: `${wPct}%`, background: p < 0 ? '#dc2626' : '#16a34a' }} />
                        </div>
                        <span className="num" style={{ textAlign: 'right', color: p < 0 ? 'var(--red)' : 'var(--green)' }}>
                          {formatPaise(p, true)}
                        </span>
                      </div>
                    );
                  })}
                </div>
              </div>

              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Comparison stage</th>
                      <th className="num">Allocated</th>
                      <th className="num">Stressed loss</th>
                      <th className="num">No-stop loss</th>
                      <th className="num">Losing at trough</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td>Existing portfolio (before)</td>
                      <td className="num">{formatInr(analysis.before.allocated_inr)}</td>
                      <td className="num">{formatPaise(analysis.before.stressed_loss_paise)}</td>
                      <td className="num">{formatPaise(analysis.before.no_stop_loss_paise)}</td>
                      <td className="num">{analysis.before.losing_together_at_worst} / {analysis.before.active_count}</td>
                    </tr>
                    {analysis.candidate_alone && (
                      <tr>
                        <td>Candidate alone ({analysis.request.candidate?.id})</td>
                        <td className="num">{formatInr(analysis.candidate_alone.allocated_inr)}</td>
                        <td className="num">{formatPaise(analysis.candidate_alone.stressed_loss_paise)}</td>
                        <td className="num">{formatPaise(analysis.candidate_alone.no_stop_loss_paise)}</td>
                        <td className="num">{analysis.candidate_alone.losing_together_at_worst} / 1</td>
                      </tr>
                    )}
                    <tr style={{ fontWeight: 700 }}>
                      <td>Combined plan (marginal {formatPaise(analysis.marginal_loss_paise, true)})</td>
                      <td className="num">{formatInr(combined.allocated_inr)}</td>
                      <td className="num">{formatPaise(combined.stressed_loss_paise)}</td>
                      <td className="num">{formatPaise(combined.no_stop_loss_paise)}</td>
                      <td className="num">{combined.losing_together_at_worst} / {combined.active_count}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </section>
      </div>

      {/* LOWER WORKSPACE STAGES */}
      {analysis && (
        <div className="section-stack">
          <ReplayChart analysis={analysis} />

          <ComparePanel
            analysis={analysis}
            comparison={comparison}
            comparing={comparing}
            onRunCompare={(mode) => void handleRunCompare(mode)}
            onApplyCandidateSwap={(nextId) =>
              updatePlan((p) => {
                if (p.candidate) p.candidate.id = nextId;
                return p;
              })
            }
            onApplyResize={(newAlloc) =>
              updatePlan((p) => {
                if (p.candidate) p.candidate.allocation_inr = newAlloc;
                return p;
              })
            }
            onApplyPriyaSecondPlan={() => {
              const second = bootstrap.presets.find((x) => x.id === 'priya_second_plan');
              if (second) {
                setSelectedPresetId(second.id);
                updatePlan(() => clonePlan(second.plan));
              }
            }}
            canUndo={undoStack.length > 0}
            onUndo={() => {
              setUndoStack((st) => {
                if (st.length === 0) return st;
                const prev = st[st.length - 1];
                setPlan(clonePlan(prev));
                return st.slice(0, -1);
              });
            }}
          />

          <EntryGuardPanel
            analysis={analysis}
            guard={guard}
            isOutdated={isOutdated || analyzing}
            onApprove={handleApproveGuard}
            onRevoke={handleRevokeGuard}
            onAttemptPaper={handleAttemptPaper}
          />
        </div>
      )}

      {/* Mobile sticky summary bar */}
      {analysis && combined && (
        <div className="mobile-sticky-bar">
          <div style={{ fontSize: '0.8rem' }}>
            <strong>{formatPaise(combined.stressed_loss_paise)}</strong> vs {formatInr(analysis.request.budget_inr)} ({compliancePill.label})
          </div>
          <button type="button" className="btn btn-primary btn-sm" onClick={() => void executeAnalyze(plan)}>
            {analyzing ? 'Updating…' : 'Recalculate'}
          </button>
        </div>
      )}

      <EvidenceDrawer
        open={drawerOpen}
        initialTab={drawerTab}
        onClose={() => setDrawerOpen(false)}
        status={status}
        analysis={analysis}
        guard={guard}
        baselineLossPaise={baselineLossPaise}
        baselineBudgetInr={baselineBudgetInr}
        csrfToken={csrfRef.current}
      />
    </div>
  );
};

export default App;
