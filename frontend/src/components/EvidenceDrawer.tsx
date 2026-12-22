import React, { useEffect, useState } from 'react';
import { formatInr, formatIst, formatPaise } from '../format';
import type { AnalysisResponse, GuardResponse, StatusResponse } from '../types';

export type EvidenceTab =
  | 'feed'
  | 'history'
  | 'legs'
  | 'ml'
  | 'es99'
  | 'formulas'
  | 'overlap'
  | 'audit'
  | 'value';

interface EvidenceDrawerProps {
  pending: boolean;
  open: boolean;
  initialTab: EvidenceTab;
  onClose: () => void;
  status: StatusResponse | null;
  analysis: AnalysisResponse | null;
  guard: GuardResponse | null;
  baselineLossPaise: number | null;
  baselineBudgetInr: number | null;
  csrfToken: string;
}

type Es99Data = NonNullable<AnalysisResponse['es99']>;

function formatConfidenceExact(conf: number | null | undefined): string {
  if (conf === null || conf === undefined) return '—';
  const pct = conf * 100;
  if (pct >= 99.95) return '>99.95%';
  return `${pct.toFixed(2)}%`;
}

export const EvidenceDrawer: React.FC<EvidenceDrawerProps> = ({
  open,
  initialTab,
  onClose,
  status,
  analysis,
  guard,
  baselineLossPaise,
  baselineBudgetInr,
  pending,
  csrfToken,
}) => {
  const [tab, setTab] = useState<EvidenceTab>(initialTab);
  const [jumpPct, setJumpPct] = useState<number>(-10);
  const [jumpProbPct, setJumpProbPct] = useState<number>(5);
  const [numPaths, setNumPaths] = useState<number>(2000);
  const [customEs99, setCustomEs99] = useState<Es99Data | null>(null);
  const [esBusy, setEsBusy] = useState<boolean>(false);
  const [esError, setEsError] = useState<string | null>(null);

  useEffect(() => {
    setTab(initialTab);
  }, [initialTab, open]);

  // Analysis IDs resolve to immutable server-owned plans and snapshots.
  const flight = React.useRef<AbortController | null>(null);
  React.useLayoutEffect(() => {
    setCustomEs99(null);
    setEsBusy(false);
    setEsError(null);
    return () => flight.current?.abort();
  }, [analysis, pending, jumpPct, jumpProbPct, numPaths]);

  useEffect(() => {
    if (!open) return;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
      document.body.style.overflow = overflow;
    };
  }, [open, onClose]);

  if (!open) return null;

  const tabs: { id: EvidenceTab; label: string }[] = [
    { id: 'ml', label: 'AI & ML Validation' },
    { id: 'es99', label: 'Monte Carlo & ES99' },
    { id: 'legs', label: 'Legs & Greeks' },
    { id: 'overlap', label: 'Overlap' },
    { id: 'feed', label: 'Feed & API' },
    { id: 'history', label: 'Event & History' },
    { id: 'formulas', label: 'Formulas & Stops' },
    { id: 'audit', label: 'Order Audit' },
    { id: 'value', label: 'Delta Value' },
  ];

  const baseL = baselineLossPaise ?? analysis?.combined.stressed_loss_paise ?? 0;
  const baseB = (baselineBudgetInr ?? analysis?.request.budget_inr ?? 0) * 100;
  const curL = analysis?.combined.stressed_loss_paise ?? 0;
  const curB = (analysis?.request.budget_inr ?? 0) * 100;
  const excessBefore = Math.max(0, baseL - baseB);
  const excessAfter = Math.max(0, curL - curB);
  const excessReduction = excessBefore - excessAfter;

  const activeEs99 = pending ? null : customEs99;
  const capitalInr = analysis?.request.capital_inr ?? 200000;
  const budgetPaise = (analysis?.request.budget_inr ?? 0) * 100;

  const runEs99Simulation = async () => {
    if (!analysis || pending) return;
    if (!Number.isFinite(jumpPct) || jumpPct < -50 || jumpPct > 50) {
      setEsError('Jump size must be between -50% and +50%.');
      return;
    }
    if (!Number.isFinite(jumpProbPct) || jumpProbPct < 0 || jumpProbPct > 100) {
      setEsError('Jump probability must be between 0% and 100%.');
      return;
    }
    if (!Number.isInteger(numPaths) || numPaths < 2000 || numPaths > 10000) {
      setEsError('Simulation paths must be an integer between 2,000 and 10,000.');
      return;
    }

    flight.current?.abort();
    const controller = new AbortController();
    flight.current = controller;
    setCustomEs99(null);
    setEsBusy(true);
    setEsError(null);
    try {
      const res = await fetch('/api/es99', {
        signal: controller.signal,
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRF-Token': csrfToken,
        },
        body: JSON.stringify({
          analysis_id: analysis.analysis_id,
          num_paths: numPaths,
          jump_pct: jumpPct,
          jump_prob: jumpProbPct / 100,
        }),
      });
      if (!res.ok) throw new Error();
      const data: Es99Data = await res.json();
      if (controller.signal.aborted) return;
      if (data.available && (data.num_paths !== numPaths || data.jump_pct !== jumpPct ||
          data.jump_prob !== jumpProbPct / 100 || !Number.isInteger(data.seed) ||
          !Number.isFinite(data.es99_loss_paise))) throw new Error();
      setCustomEs99(data);
    } catch {
      if (!controller.signal.aborted) setEsError('Simulation failed. Retry or refresh the portfolio.');
    } finally {
      if (!controller.signal.aborted) setEsBusy(false);
    }
  };

  const cmClasses = ['Short vol', 'Long vol', 'Directional', 'Flat/Mixed'];

  return (
    <div className="drawer-backdrop" role="dialog" aria-modal="true" aria-label="Evidence and diagnostics drawer">
      <div className="drawer-panel">
        <div className="card-header">
          <div>
            <h2 className="card-title">Evidence, provenance &amp; model audit</h2>
            <div className="muted">Full methodology, ML validation, Monte Carlo ES99, and server audit trail</div>
          </div>
          <button type="button" className="btn btn-sm" autoFocus onClick={onClose}>
            Close (Esc)
          </button>
        </div>

        <div className="tab-row" role="tablist">
          {tabs.map((t) => (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={tab === t.id}
              className={`tab-btn ${tab === t.id ? 'active' : ''}`}
              onClick={() => setTab(t.id)}
            >
              {t.label}
            </button>
          ))}
        </div>

        {/* TAB: AI & ML VALIDATION */}
        {tab === 'ml' && analysis && (
          <div>
            <div className="banner banner-blue">
              <div>
                <strong>Observational exposure classifier only:</strong> ML validation measures how accurately the
                gradient-boosted classifier reproduces <em>deterministic exposure classifications</em> (Short volatility,
                Long volatility, Directional, Flat/Mixed) from sensitivity features—<strong>not</strong> crash
                forecasting accuracy. Deterministic Black-76 repricing remains 100% authoritative for the order gate.
              </div>
            </div>

            {analysis.ml_exposure && analysis.ml_exposure.length > 0 && (
              <div style={{ marginBottom: 16 }}>
                <h3>Live Strategy Inference (Current Snapshot)</h3>
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Strategy</th>
                        <th>Deterministic Rule</th>
                        <th>GBDT Prediction</th>
                        <th className="num">Confidence</th>
                        <th>Agreement</th>
                      </tr>
                    </thead>
                    <tbody>
                      {analysis.ml_exposure.map((m) => (
                        <tr key={m.strategy_id}>
                          <td><strong>{m.strategy_name}</strong></td>
                          <td>{m.deterministic_label}</td>
                          <td>
                            <span className={`pill ${m.abstained ? 'pill-warn' : m.agrees_with_deterministic ? 'pill-live' : 'pill-bad'}`}>
                              {m.predicted_label}
                            </span>
                            <div className="muted" style={{ marginTop: 2 }}>{m.reason}</div>
                          </td>
                          <td className="num">
                            {formatConfidenceExact(m.confidence)}
                            {m.inference_ms !== undefined && (
                              <div className="muted">{m.inference_ms.toFixed(2)} ms live</div>
                            )}
                          </td>
                          <td>
                            {m.abstained
                              ? 'Abstained'
                              : m.agrees_with_deterministic
                              ? 'Agrees'
                              : 'Disagrees'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {analysis.ml_model_report ? (
              <div>
                <h3>Trained Model &amp; Chronological Holdout Summary</h3>
                <div className="table-wrap" style={{ marginBottom: 12 }}>
                  <table className="data-table">
                    <tbody>
                      <tr>
                        <td>Model &amp; Library</td>
                        <td><strong>{analysis.ml_model_report.model_type}</strong> (seed {analysis.ml_model_report.seed})</td>
                      </tr>
                      <tr>
                        <td>Training Source &amp; Chronological Split</td>
                        <td>
                          90d Delta India hourly marks (<code>MARK:BTCUSD</code>, <code>MARK:ETHUSD</code>) ·{' '}
                          <strong>Train:</strong> {analysis.ml_model_report.train_samples.toLocaleString()} samples (
                          {analysis.ml_model_report.train_date_range}
                          {analysis.ml_model_report.train_last_bar_utc
                            ? `, last bar ${analysis.ml_model_report.train_last_bar_utc}`
                            : ''})
                          <br />
                          <strong>Held-out Test:</strong> {analysis.ml_model_report.test_samples.toLocaleString()} samples (
                          {analysis.ml_model_report.test_date_range}
                          {analysis.ml_model_report.test_first_bar_utc
                            ? `, first bar ${analysis.ml_model_report.test_first_bar_utc}`
                            : ''})
                          {analysis.ml_model_report.chronological_gap_seconds
                            ? ` — strict ${analysis.ml_model_report.chronological_gap_seconds}s forward gap (zero timestamp leakage)`
                            : ''}
                        </td>
                      </tr>
                      <tr>
                        <td>Held-out Parameter Families</td>
                        <td>{analysis.ml_model_report.held_out_parameter_families}</td>
                      </tr>
                      <tr>
                        <td>Features Used (8)</td>
                        <td>
                          <code>{analysis.ml_model_report.features_used.join(', ')}</code>
                          <div className="muted">
                            Excluded: {analysis.ml_model_report.excluded_from_features.join(', ')}
                          </div>
                        </td>
                      </tr>
                      <tr>
                        <td>Out-of-Sample Benchmarks</td>
                        <td>
                          <strong>GBDT Macro F1: {analysis.ml_model_report.macro_f1}</strong> (Accuracy{' '}
                          {(analysis.ml_model_report.accuracy * 100).toFixed(2)}%) vs.{' '}
                          LogisticRegression <strong>{analysis.ml_model_report.baselines.logistic_regression_macro_f1}</strong> vs.{' '}
                          Majority Dummy <strong>{analysis.ml_model_report.baselines.majority_dummy_macro_f1}</strong>
                        </td>
                      </tr>
                      <tr>
                        <td>CPU Runtime &amp; Latency Note</td>
                        <td>
                          Train: {analysis.ml_model_report.benchmarks.train_time_ms.toLocaleString()} ms · Peak RAM:{' '}
                          {analysis.ml_model_report.benchmarks.peak_memory_mb} MB · Vectorized batch inference:{' '}
                          {analysis.ml_model_report.benchmarks.inference_latency_ms_per_sample} ms/sample (16,400 rows amortized) vs.
                          ~10 ms single-sample Python wrapper overhead in live requests.
                        </td>
                      </tr>
                      <tr>
                        <td>Probability Calibration &amp; Rule Limits</td>
                        <td>
                          {analysis.ml_model_report.calibration_note}{' '}
                          <em>Limitation:</em> Labels are rule-generated from Black-76 sensitivity rules rather than external live bot outcomes.
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>

                {/* Benchmark visual bar */}
                <div className="mini-bar-card" style={{ marginBottom: 14 }}>
                  <strong style={{ fontSize: '0.84rem' }}>Held-Out Macro F1 vs. Baselines</strong>
                  {[
                    { name: 'GBDT (Cached)', val: analysis.ml_model_report.macro_f1, color: '#1d4ed8' },
                    { name: 'Logistic Reg.', val: analysis.ml_model_report.baselines.logistic_regression_macro_f1, color: '#64748b' },
                    { name: 'Majority Dummy', val: analysis.ml_model_report.baselines.majority_dummy_macro_f1, color: '#94a3b8' },
                  ].map((b) => (
                    <div key={b.name} className="hbar-row" style={{ gridTemplateColumns: '110px 1fr 56px' }}>
                      <span>{b.name}</span>
                      <div className="hbar-bg">
                        <div className="hbar-fg" style={{ width: `${Math.round(b.val * 100)}%`, background: b.color }} />
                      </div>
                      <span className="num"><strong>{b.val.toFixed(4)}</strong></span>
                    </div>
                  ))}
                </div>

                {analysis.ml_model_report.per_class_metrics && (
                  <div style={{ marginBottom: 14 }}>
                    <h3>Per-Class Precision, Recall, F1 &amp; Support ({analysis.ml_model_report.test_samples.toLocaleString()} Held-Out Samples)</h3>
                    <div className="table-wrap">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th>Exposure Class</th>
                            <th className="num">Precision</th>
                            <th className="num">Recall</th>
                            <th className="num">F1 Score</th>
                            <th className="num">Support</th>
                          </tr>
                        </thead>
                        <tbody>
                          {analysis.ml_model_report.per_class_metrics.map((pm) => (
                            <tr key={pm.class_name}>
                              <td><strong>{pm.class_name}</strong></td>
                              <td className="num">{pm.precision.toFixed(4)}</td>
                              <td className="num">{pm.recall.toFixed(4)}</td>
                              <td className="num">{pm.f1.toFixed(4)}</td>
                              <td className="num">{pm.support.toLocaleString()}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}

                {analysis.ml_model_report.confusion_matrix && (
                  <div style={{ marginBottom: 14 }}>
                    <h3>Confusion Matrix (Rows = True Label, Columns = Predicted)</h3>
                    <div className="table-wrap">
                      <table className="cm-table">
                        <thead>
                          <tr>
                            <th>True \ Pred</th>
                            {cmClasses.map((c) => <th key={c}>{c}</th>)}
                          </tr>
                        </thead>
                        <tbody>
                          {analysis.ml_model_report.confusion_matrix.map((row, rIdx) => (
                            <tr key={rIdx}>
                              <th>{cmClasses[rIdx]}</th>
                              {row.map((val, cIdx) => (
                                <td
                                  key={cIdx}
                                  className={rIdx === cIdx ? 'cm-diag' : val > 0 ? 'cm-err' : 'cm-zero'}
                                >
                                  {val.toLocaleString()}
                                </td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}

                {analysis.ml_model_report.failure_cases && analysis.ml_model_report.failure_cases.length > 0 && (
                  <div>
                    <h3>
                      Sample Boundary Failure Cases (of{' '}
                      {(analysis.ml_model_report.confusion_matrix ?? [])
                        .reduce((acc, row, r) => acc + row.reduce((s, v, c) => s + (r === c ? 0 : v), 0), 0)
                        .toLocaleString()}{' '}
                      misclassified rows)
                    </h3>
                    <div className="table-wrap">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th>Archetype</th>
                            <th className="num">Fwd USD</th>
                            <th className="num">Exp / IV</th>
                            <th>True Label</th>
                            <th>Predicted</th>
                            <th className="num">Confidence</th>
                          </tr>
                        </thead>
                        <tbody>
                          {analysis.ml_model_report.failure_cases.map((fc, idx) => (
                            <tr key={idx}>
                              <td><code>{fc.archetype}</code></td>
                              <td className="num">${fc.fwd?.toLocaleString()}</td>
                              <td className="num">{fc.exp_d}d / {((fc.iv ?? 0) * 100).toFixed(0)}%</td>
                              <td>{fc.true_label}</td>
                              <td style={{ color: 'var(--red)', fontWeight: 600 }}>{fc.pred_label}</td>
                              <td className="num">{formatConfidenceExact(fc.confidence)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}
              </div>
            ) : (
              <p className="muted">ML validation report unavailable; deterministic classifier running normally.</p>
            )}
          </div>
        )}

        {/* TAB: MONTE CARLO & ES99 */}
        {tab === 'es99' && analysis && (
          <div>
            <div className="banner banner-blue">
              <div>
                <strong>What is ES99?</strong> Expected Shortfall at 99% (ES99) is the <em>average portfolio loss across the worst 1% of simulated paths</em> (e.g., worst 20 out of 2,000 paths).
                Here we resample <strong>overlapping 2-hour paired blocks</strong> (<code>[t, t+1h, t+2h]</code>) from 90 days of hourly Delta India marks and overlay an optional shock.
                This is a hypothetical stress test—not a future prediction—and never overrides the historical order gate.
              </div>
            </div>

            <div className="card" style={{ marginBottom: 14, background: 'var(--bg-subtle)' }}>
              <h3 style={{ margin: '0 0 8px', fontSize: '0.9rem' }}>Simulation settings</h3>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 10 }}>
                <div>
                  <label htmlFor="es99-jump-pct" className="field-label">Common jump size (%)</label>
                  <input
                    id="es99-jump-pct"
                    type="number"
                    className="input"
                    min={-50}
                    max={50}
                    step={1}
                    value={Number.isNaN(jumpPct) ? '' : jumpPct}
                    onChange={(e) => setJumpPct(e.target.valueAsNumber)}
                  />
                </div>
                <div>
                  <label htmlFor="es99-jump-prob" className="field-label">Jump probability (%)</label>
                  <input
                    id="es99-jump-prob"
                    type="number"
                    className="input"
                    min={0}
                    max={100}
                    step={1}
                    value={Number.isNaN(jumpProbPct) ? '' : jumpProbPct}
                    onChange={(e) => setJumpProbPct(e.target.valueAsNumber)}
                  />
                </div>
                <div>
                  <label htmlFor="es99-paths" className="field-label">Simulated paths (≥ 2,000)</label>
                  <input
                    id="es99-paths"
                    type="number"
                    className="input"
                    min={2000}
                    max={10000}
                    step={500}
                    value={Number.isNaN(numPaths) ? '' : numPaths}
                    onChange={(e) => setNumPaths(e.target.valueAsNumber)}
                  />
                </div>
                <div style={{ display: 'flex', alignItems: 'flex-end' }}>
                  <button
                    type="button"
                    className="btn btn-primary"
                    style={{ width: '100%' }}
                    disabled={esBusy || pending}
                    onClick={() => void runEs99Simulation()}
                  >
                    {esBusy ? 'Running…' : 'Run Simulation'}
                  </button>
                </div>
              </div>
              <div className="muted" style={{ marginTop: 6 }}>
                Assumptions: Evaluates current resolved positions using Black-76, scenario IV stress (+{analysis.request.scenario.iv_add_points} vol pts max), and {analysis.request.scenario.stop_basis} stop + {analysis.request.scenario.extra_drag_pct_of_capital}% drag at 1h resolution.
              </div>
              {esError && <div className="error-inline">{esError}</div>}
            </div>

            {activeEs99 && activeEs99.available ? (
              <div>
                <div className="run-meta">
                  {activeEs99.jump_pct}% jump · {jumpProbPct}% probability · {activeEs99.num_paths} paths · Seed {activeEs99.seed}
                  <details><summary>Run details</summary>
                    Analysis {analysis.analysis_id} · Snapshot {analysis.snapshot_id}
                    <pre>{JSON.stringify(analysis.request, null, 2)}</pre>
                  </details>
                </div>
                <div className="hero-numbers" style={{ marginBottom: 12 }}>
                  <div className="mini-bar-card">
                    <div className="metric-label">ES99 (Worst 1% Average)</div>
                    <div className="metric-val" style={{ color: (activeEs99.es99_loss_paise ?? 0) > budgetPaise ? 'var(--red)' : 'var(--ink-navy)' }}>
                      {formatPaise(activeEs99.es99_loss_paise ?? 0)}
                    </div>
                    <div className="muted num">
                      {(((activeEs99.es99_loss_paise ?? 0) / 100 / capitalInr) * 100).toFixed(2)}% of ₹{capitalInr.toLocaleString('en-IN')} capital
                    </div>
                  </div>
                  <div className="mini-bar-card">
                    <div className="metric-label">Your Loss Budget (Comparison)</div>
                    <div className="metric-val">{formatInr(analysis.request.budget_inr)}</div>
                    <div className="muted num">
                      ES99 vs Budget: {formatPaise((activeEs99.es99_loss_paise ?? 0) - budgetPaise, true)}
                    </div>
                  </div>
                  <div className="mini-bar-card">
                    <div className="metric-label">Median / Worst Sampled Path</div>
                    <div className="metric-val" style={{ fontSize: '1.08rem' }}>
                      {formatPaise(activeEs99.median_loss_paise ?? 0)} / {formatPaise(activeEs99.worst_path_loss_paise ?? 0)}
                    </div>
                    <div className="muted num">
                      {activeEs99.num_paths?.toLocaleString()} paths · {activeEs99.compute_ms} ms
                    </div>
                  </div>
                </div>

                {/* Histogram SVG of simulated portfolio losses */}
                {activeEs99.histogram && activeEs99.histogram.length > 0 && (
                  <div className="card" style={{ marginBottom: 12, padding: 12 }}>
                    <h3 style={{ margin: '0 0 6px', fontSize: '0.88rem' }}>
                      Simulated 2-Hour Portfolio Loss Distribution (Worst 1% Tail Highlighted in Red)
                    </h3>
                    {(() => {
                      const bins = activeEs99.histogram!;
                      const maxCnt = Math.max(1, ...bins.map((b) => b.count));
                      const W = 720;
                      const H = 175;
                      const ML = 42;
                      const MR = 16;
                      const MT = 16;
                      const MB = 28;
                      const pw = W - ML - MR;
                      const ph = H - MT - MB;
                      const bw = pw / bins.length;
                      const maxLossP = Math.max(1, bins[bins.length - 1].bin_end_paise);
                      const budgetX = ML + Math.min(1, budgetPaise / maxLossP) * pw;
                      const esX = ML + Math.min(1, (activeEs99.es99_loss_paise ?? 0) / maxLossP) * pw;

                      return (
                        <svg viewBox={`0 0 ${W} ${H}`} className="chart-svg" role="img" aria-label="Monte Carlo ES99 simulated portfolio loss histogram">
                          <line x1={ML} y1={H - MB} x2={W - MR} y2={H - MB} stroke="#cbd5e1" strokeWidth="1" />
                          {bins.map((b, i) => {
                            const bh = (b.count / maxCnt) * ph;
                            const x = ML + i * bw + 1;
                            const y = H - MB - bh;
                            return (
                              <rect
                                key={i}
                                x={x}
                                y={y}
                                width={Math.max(2, bw - 2)}
                                height={bh}
                                rx={2}
                                fill={b.is_tail_1pct ? '#dc2626' : '#3b82f6'}
                                opacity={b.is_tail_1pct ? 0.9 : 0.72}
                              >
                                <title>{`${formatPaise(b.bin_start_paise)} – ${formatPaise(b.bin_end_paise)}: ${b.count} paths`}</title>
                              </rect>
                            );
                          })}
                          {budgetPaise <= maxLossP && (
                            <>
                              <line x1={budgetX} y1={MT} x2={budgetX} y2={H - MB} stroke="#0f1e36" strokeWidth="1.5" strokeDasharray="4 3" />
                              <text x={budgetX + 4} y={MT + 10} fontSize="10" fill="#0f1e36" fontWeight="700">
                                Budget ({formatInr(analysis.request.budget_inr)})
                              </text>
                            </>
                          )}
                          <line x1={esX} y1={MT} x2={esX} y2={H - MB} stroke="#b91c1c" strokeWidth="1.8" />
                          <text x={Math.min(W - 110, esX + 4)} y={MT + 23} fontSize="10" fill="#b91c1c" fontWeight="700">
                            ES99 ({formatPaise(activeEs99.es99_loss_paise ?? 0)})
                          </text>
                          <text x={ML} y={H - 8} fontSize="10" fill="#475569">₹0</text>
                          <text x={W - MR} y={H - 8} textAnchor="end" fontSize="10" fill="#475569">
                            {formatPaise(maxLossP)}
                          </text>
                        </svg>
                      );
                    })()}
                  </div>
                )}

                <div className="table-wrap">
                  <table className="data-table">
                    <tbody>
                      <tr>
                        <td>Historical Coverage &amp; Blocks</td>
                        <td>
                          {activeEs99.distinct_blocks?.toLocaleString()} overlapping 2h blocks ({activeEs99.bar_interval} hourly bars
                          {activeEs99.historical_start_utc ? `, ${activeEs99.historical_start_utc.slice(0, 10)} to ${activeEs99.historical_end_utc?.slice(0, 10)}` : ''})
                        </td>
                      </tr>
                      <tr>
                        <td>Fixed RNG Seed &amp; Worst 1% Tail</td>
                        <td className="num">
                          Seed <code>{activeEs99.seed}</code> · {activeEs99.tail_path_count ?? 20} tail paths (cutoff {formatPaise(activeEs99.tail_cutoff_paise ?? 0)})
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </div>
            ) : (
              <p className="muted">{pending ? 'Waiting for a current portfolio analysis.' : esBusy ? 'Simulating…' : activeEs99?.reason ?? 'Run simulation to see ES99 for these settings.'}</p>
            )}
          </div>
        )}

        {tab === 'feed' && status && (
          <div>
            <h3>Delta Exchange India Production Feed</h3>
            <p className="muted">
              Source: {status.feed.source_label} · Snapshot: {status.feed.snapshot_id ?? '—'} · Mode: {status.feed.feed_mode}
            </p>
            <ul>
              <li>As of (IST): {formatIst(status.feed.as_of_utc)}</li>
              <li>Feed age: {status.feed.feed_age_seconds ?? '—'} s (max quote age {status.feed.max_quote_age_seconds ?? '—'} s, skew {status.feed.cross_leg_skew_seconds ?? '—'} s)</li>
              <li>WebSocket stream: {status.feed.ws_connected ? 'Connected (mark_price)' : 'REST fallback active'}</li>
              <li>Live options validated: BTC {status.feed.option_counts.BTC} · ETH {status.feed.option_counts.ETH}</li>
              <li>Platform conversion rate: ₹{status.inr_per_usd} per USD (separate from market FX)</li>
            </ul>
            <h3>Delta India Read-Only Authentication</h3>
            <p>
              <strong>{status.team_key.badge}</strong>
              {status.team_key.message && status.team_key.message !== status.team_key.badge
                ? ` — ${status.team_key.message}`
                : ''}
            </p>
            <p className="muted">
              State: <code>{status.team_key.state}</code> · Configured: {status.team_key.configured ? 'Yes' : 'No'} · Verified within 5m:{' '}
              {status.team_key.verified_within_5m ? 'Yes' : 'No'}
              {status.team_key.clock_skew_seconds !== null ? ` · Clock skew: ${status.team_key.clock_skew_seconds.toFixed(2)}s` : ''}
            </p>
            <h3>Isolated India Testnet Probe</h3>
            <p>
              Public check: {status.testnet.public_ok ? `PASS (BTCUSD = $${status.testnet.observed_mark_price?.toFixed(2)})` : `FAIL (${status.testnet.error ?? 'unavailable'})`} ·{' '}
              Checked: {formatIst(status.testnet.checked_at_utc)} · Auth: {status.testnet.auth_state}
            </p>
            {status.testnet.isolated_reference_check && <p className="muted">{status.testnet.isolated_reference_check}</p>}
            {status.testnet.reference_gate_check && (
              <pre style={{ background: 'var(--bg-subtle)', padding: 8, borderRadius: 6, fontSize: '0.76rem', overflowX: 'auto' }}>
                {JSON.stringify(status.testnet.reference_gate_check, null, 2)}
              </pre>
            )}
          </div>
        )}

        {tab === 'history' && analysis && (
          <div>
            <h3>Scenario &amp; Historical Manifest</h3>
            <pre style={{ background: 'var(--bg-subtle)', padding: 10, borderRadius: 8, overflowX: 'auto', fontSize: '0.78rem' }}>
              {JSON.stringify(analysis.source_manifest, null, 2)}
            </pre>
            <p className="muted">
              Historical paths scale today&apos;s forward via H[a,t]/H[a,0] while deducting elapsed historical time from today&apos;s option life.
              Historical fills and option IV surfaces are not observed directly.
            </p>
          </div>
        )}

        {tab === 'legs' && analysis && (
          <div>
            <h3>Resolved Instrument Legs &amp; Paise-Precise Fingerprints</h3>
            <div className="table-wrap" style={{ marginBottom: 12 }}>
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Strategy</th>
                    <th>Symbol (ID)</th>
                    <th>Side / Lots</th>
                    <th className="num">Strike / Fwd</th>
                    <th className="num">Mark USD</th>
                    <th className="num">IV (source)</th>
                    <th className="num">Notional INR</th>
                  </tr>
                </thead>
                <tbody>
                  {analysis.instrument_legs.map((l, idx) => (
                    <tr key={`${l.symbol}-${idx}`}>
                      <td>{l.strategy_id}</td>
                      <td>{l.symbol} ({l.product_id})</td>
                      <td>{l.side} {l.integer_lots} × {l.base_units_per_lot}</td>
                      <td className="num">
                        {l.strike_price ? `$${l.strike_price.toLocaleString()}` : 'Perp'} / ${l.entry_forward_usd.toLocaleString(undefined, { maximumFractionDigits: 2 })}
                      </td>
                      <td className="num">${l.entry_mark_usd.toLocaleString(undefined, { maximumFractionDigits: 2 })}</td>
                      <td className="num">
                        {l.initial_iv !== null ? `${(l.initial_iv * 100).toFixed(1)}% (${l.iv_source})` : '—'}
                      </td>
                      <td className="num">{formatInr(l.notional_inr, false, true)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <h3>Live Repricing Fingerprints (±5% Price, +10 Vol Pts)</h3>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Strategy</th>
                    <th>Classification</th>
                    <th className="num">+5% Price</th>
                    <th className="num">−5% Price</th>
                    <th className="num">+10 Vol Pts</th>
                    <th className="num">Vega (₹/+1pt)</th>
                  </tr>
                </thead>
                <tbody>
                  {analysis.fingerprints.map((fp) => (
                    <tr key={fp.strategy_id}>
                      <td>
                        <strong>{fp.strategy_name}</strong>
                        <div className="muted">{fp.plain_english}</div>
                        <div className="muted">{fp.tag_comparison_note}</div>
                      </td>
                      <td>{fp.classification_label}</td>
                      <td className="num">{formatPaise(fp.pnl_up_5pct_paise, true, true)}</td>
                      <td className="num">{formatPaise(fp.pnl_down_5pct_paise, true, true)}</td>
                      <td className="num">{formatPaise(fp.pnl_iv_plus_10_paise, true, true)}</td>
                      <td className="num">{formatInr(fp.vega_1pt_inr, true, true)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {tab === 'formulas' && analysis && (
          <div>
            <h3>Black-76 &amp; Stop Mechanics</h3>
            <pre style={{ background: 'var(--bg-subtle)', padding: 10, borderRadius: 8, overflowX: 'auto', fontSize: '0.78rem' }}>
{`T = remaining_seconds / (365 × 86400),  r = 0 (declared short-horizon approximation)
d1 = [ln(F/K) + 0.5 × σ² × T] / (σ × √T),  d2 = d1 − σ × √T
Call = F·N(d1) − K·N(d2),  Put = K·N(−d2) − F·N(−d1)
option_PnL_INR(t) = signed_units × [option_value(t) − option_value(0)] × INR_per_USD
Scenario loss L = max(0, −min V(t))  (earliest tie, same t across sleeves)`}
            </pre>
            <h4>Declared Assumptions &amp; Limitations</h4>
            <ul>
              {analysis.assumptions.map((a, i) => <li key={i}>{a}</li>)}
            </ul>
            <p className="muted">
              See the dedicated <strong>AI &amp; ML Validation</strong> and <strong>Monte Carlo &amp; ES99</strong> tabs for full classifier validation metrics and bootstrap loss histograms.
            </p>
          </div>
        )}

        {tab === 'overlap' && analysis && (
          <div>
            <h3>Structural Stress Overlap (90d Worst 2h Windows)</h3>
            <p>{analysis.overlap.methodology_note}</p>
            <p>
              <strong>Effective count:</strong>{' '}
              {analysis.overlap.status === 'ok'
                ? `${analysis.overlap.effective_count} out of ${analysis.combined.active_count} active sleeves (${analysis.overlap.stress_days_evaluated} stress days)`
                : `${analysis.overlap.status} — ${analysis.overlap.reason}`}
            </p>
            {analysis.overlap.co_loss_pairs.length > 0 && (
              <div className="table-wrap" style={{ marginBottom: 10 }}>
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Pair</th>
                      <th className="num">Both lost ≥ 2%</th>
                      <th className="num">Both lost ≥ 5%</th>
                    </tr>
                  </thead>
                  <tbody>
                    {analysis.overlap.co_loss_pairs.map((p) => (
                      <tr key={p.pair_label}>
                        <td>{p.pair_label}</td>
                        <td className="num">{p.co_loss_2pct_count} / {p.total_days}</td>
                        <td className="num">{p.co_loss_5pct_count} / {p.total_days}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {analysis.overlap.day_returns.length > 0 && (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>UTC Day</th>
                      <th className="num">BTC 2h</th>
                      <th className="num">ETH 2h</th>
                      <th>Sleeve endpoint returns (%)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {analysis.overlap.day_returns.map((d) => (
                      <tr key={d.day_utc}>
                        <td>{d.day_utc}</td>
                        <td className="num">{d.btc_2h_pct}%</td>
                        <td className="num">{d.eth_2h_pct}%</td>
                        <td className="num">
                          {Object.entries(d.returns_pct).map(([k, v]) => `${k}: ${v}%`).join(' · ')}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}

        {tab === 'audit' && guard && (
          <div>
            <h3>Session Order Audit &amp; Paper Queue</h3>
            <p className="muted">Exchange orders sent = {guard.exchange_orders_sent}. Queue count = {guard.queue_count}.</p>
            <pre style={{ background: 'var(--bg-subtle)', padding: 10, borderRadius: 8, overflowX: 'auto', fontSize: '0.76rem' }}>
              {JSON.stringify(guard.audit_log, null, 2)}
            </pre>
          </div>
        )}

        {tab === 'value' && analysis && (
          <div>
            <h3>Session Value Measurement &amp; Pilot Hypothesis</h3>
            <div className="table-wrap">
              <table className="data-table">
                <tbody>
                  <tr>
                    <td>Baseline stressed loss (initial plan)</td>
                    <td className="num">{formatPaise(baseL, false, true)}</td>
                  </tr>
                  <tr>
                    <td>Current stressed loss</td>
                    <td className="num">{formatPaise(curL, false, true)}</td>
                  </tr>
                  <tr>
                    <td>Reduction in budget excess: max(0, L_before−B) − max(0, L_after−B)</td>
                    <td className="num">{formatPaise(excessReduction, true, true)}</td>
                  </tr>
                  <tr>
                    <td>Capital currently allocated / idle cash</td>
                    <td className="num">
                      {formatInr(analysis.combined.allocated_inr)} / {formatInr(analysis.combined.idle_cash_inr)}
                    </td>
                  </tr>
                  <tr>
                    <td>Blocked order attempts in session</td>
                    <td className="num">
                      {guard?.audit_log.filter((a) => a.event_type === 'PAPER_ENTRY_BLOCKED').length ?? 0}
                    </td>
                  </tr>
                  <tr>
                    <td>Elapsed time from first edit to review</td>
                    <td className="num">{analysis.session_elapsed_seconds}s</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p className="muted" style={{ marginTop: 10 }}>
              Pilot proposal (hypothesis only): randomize standard strategy cards vs. cards + Algo X-Ray in a no-money task
              holding capital, nominal stops, and starting information constant; measure modelled budget breaches and capital
              retained in lower-overlap alternatives.
            </p>
          </div>
        )}
      </div>
    </div>
  );
};
