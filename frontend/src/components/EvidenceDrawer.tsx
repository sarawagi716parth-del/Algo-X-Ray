import React, { useEffect, useState } from 'react';
import { formatInr, formatIst, formatPaise } from '../format';
import type { AnalysisResponse, GuardResponse, StatusResponse } from '../types';

export type EvidenceTab = 'feed' | 'history' | 'legs' | 'formulas' | 'overlap' | 'audit' | 'value';

interface EvidenceDrawerProps {
  open: boolean;
  initialTab: EvidenceTab;
  onClose: () => void;
  status: StatusResponse | null;
  analysis: AnalysisResponse | null;
  guard: GuardResponse | null;
  baselineLossPaise: number | null;
  baselineBudgetInr: number | null;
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
}) => {
  const [tab, setTab] = useState<EvidenceTab>(initialTab);

  useEffect(() => {
    setTab(initialTab);
  }, [initialTab, open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  const tabs: { id: EvidenceTab; label: string }[] = [
    { id: 'feed', label: 'Feed & API' },
    { id: 'history', label: 'Event & History' },
    { id: 'legs', label: 'Legs & Greeks' },
    { id: 'formulas', label: 'Formulas & Stops' },
    { id: 'overlap', label: 'Overlap' },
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

  return (
    <div className="drawer-backdrop" role="dialog" aria-modal="true" aria-label="Evidence and diagnostics drawer">
      <div className="drawer-panel">
        <div className="card-header">
          <h2 className="card-title">Evidence, provenance &amp; model audit</h2>
          <button type="button" className="btn btn-sm" onClick={onClose}>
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

        {tab === 'feed' && status && (
          <div>
            <h3>Delta Exchange India Production Feed</h3>
            <p className="muted">
              Source: {status.feed.source_label} · Snapshot: {status.feed.snapshot_id ?? '—'} · Mode:{' '}
              {status.feed.feed_mode}
            </p>
            <ul>
              <li>As of (IST): {formatIst(status.feed.as_of_utc)}</li>
              <li>Feed age: {status.feed.feed_age_seconds ?? '—'} s (max quote age {status.feed.max_quote_age_seconds ?? '—'} s, skew {status.feed.cross_leg_skew_seconds ?? '—'} s)</li>
              <li>WebSocket stream: {status.feed.ws_connected ? 'Connected (mark_price)' : 'REST fallback active'}</li>
              <li>Live options validated: BTC {status.feed.option_counts.BTC} · ETH {status.feed.option_counts.ETH}</li>
              <li>Platform conversion rate: ₹{status.inr_per_usd} per USD (separate from market FX)</li>
            </ul>
            <h3>Team Read-Only India Key</h3>
            <p>
              {status.team_key.badge === status.team_key.message
                ? status.team_key.badge
                : `${status.team_key.badge} — ${status.team_key.message}`}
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
              Deterministic Black-76 repricing and mechanical classification remain sole gate authority.
              Below is the observational scikit-learn GBDT classifier and exploratory 2,000-path block-bootstrap ES99.
            </p>

            {analysis.ml_exposure && analysis.ml_exposure.length > 0 && (
              <div style={{ marginTop: 12 }}>
                <h3>Observational GBDT Exposure Inference (Live Strategies)</h3>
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
                          <td>{m.strategy_name}</td>
                          <td>{m.deterministic_label}</td>
                          <td>
                            <strong>{m.predicted_label}</strong>
                            <div className="muted">{m.reason}</div>
                          </td>
                          <td className="num">
                            {m.confidence !== null && m.confidence !== undefined
                              ? `${(m.confidence * 100).toFixed(1)}% (${m.inference_ms ?? 0}ms)`
                              : '—'}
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

            {analysis.ml_model_report && (
              <div style={{ marginTop: 12 }}>
                <h3>Out-of-Sample GBDT Validation &amp; Benchmarks</h3>
                <p className="muted">
                  {analysis.ml_model_report.model_type} · Train: {analysis.ml_model_report.train_date_range} (
                  {analysis.ml_model_report.train_samples} samples) · Held-out Test:{' '}
                  {analysis.ml_model_report.test_date_range} ({analysis.ml_model_report.test_samples} samples)
                </p>
                <p className="muted">Held-out parameter families: {analysis.ml_model_report.held_out_parameter_families}</p>
                <ul>
                  <li>
                    <strong>Macro F1:</strong> {analysis.ml_model_report.macro_f1} (Accuracy{' '}
                    {(analysis.ml_model_report.accuracy * 100).toFixed(2)}%) vs LogisticRegression{' '}
                    {analysis.ml_model_report.baselines.logistic_regression_macro_f1} vs Majority{' '}
                    {analysis.ml_model_report.baselines.majority_dummy_macro_f1}
                  </li>
                  <li>
                    <strong>Incremental value:</strong> {analysis.ml_model_report.baselines.incremental_value_note}
                  </li>
                  <li>
                    <strong>CPU Benchmarks:</strong> Train {analysis.ml_model_report.benchmarks.train_time_ms} ms ·
                    Inference {analysis.ml_model_report.benchmarks.inference_latency_ms_per_sample} ms/sample · Peak RAM{' '}
                    {analysis.ml_model_report.benchmarks.peak_memory_mb} MB
                  </li>
                  <li>
                    <strong>Abstention rule:</strong> {analysis.ml_model_report.abstention_rule}
                  </li>
                </ul>
              </div>
            )}

            {analysis.es99 && (
              <div style={{ marginTop: 12 }}>
                <h3>Exploratory Synthetic Jump Distribution (ES99 · Separate from Gate)</h3>
                {analysis.es99.available ? (
                  <div>
                    <p className="muted">{analysis.es99.note}</p>
                    <div className="table-wrap">
                      <table className="data-table">
                        <tbody>
                          <tr>
                            <td>ES99 (mean of worst 1% of {analysis.es99.num_paths} paths)</td>
                            <td className="num"><strong>{formatPaise(analysis.es99.es99_loss_paise ?? 0)}</strong></td>
                          </tr>
                          <tr>
                            <td>Median 2h loss / Worst single sampled path</td>
                            <td className="num">
                              {formatPaise(analysis.es99.median_loss_paise ?? 0)} /{' '}
                              {formatPaise(analysis.es99.worst_path_loss_paise ?? 0)}
                            </td>
                          </tr>
                          <tr>
                            <td>Verified blocks / Seed / Compute time</td>
                            <td className="num">
                              {analysis.es99.distinct_blocks} blocks · seed {analysis.es99.seed} · {analysis.es99.compute_ms} ms
                            </td>
                          </tr>
                        </tbody>
                      </table>
                    </div>
                  </div>
                ) : (
                  <p className="muted">{analysis.es99.reason}</p>
                )}
              </div>
            )}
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
