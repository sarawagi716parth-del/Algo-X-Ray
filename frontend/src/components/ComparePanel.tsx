import React, { useState } from 'react';
import { formatInr, formatPaise } from '../format';
import type { AnalysisResponse, CompareResponse, StrategyId } from '../types';

interface ComparePanelProps {
  analysis: AnalysisResponse;
  comparison: CompareResponse | null;
  comparing: boolean;
  onRunCompare: (mode: 'swap' | 'resize' | 'both') => void;
  onApplyCandidateSwap: (strategyId: StrategyId) => void;
  onApplyResize: (newAllocationInr: number) => void;
  onApplyPriyaSecondPlan: () => void;
  canUndo: boolean;
  onUndo: () => void;
}

export const ComparePanel: React.FC<ComparePanelProps> = ({
  analysis,
  comparison,
  comparing,
  onRunCompare,
  onApplyCandidateSwap,
  onApplyResize,
  onApplyPriyaSecondPlan,
  canUndo,
  onUndo,
}) => {
  const [selectedSwapId, setSelectedSwapId] = useState<StrategyId | null>(null);
  const hasCandidate = analysis.request.candidate !== null && analysis.request.candidate.allocation_inr > 0;

  const swaps = comparison?.swaps ?? [];
  const resize = comparison?.resize ?? null;
  const chosenSwap =
    swaps.find((s) => s.strategy_id === selectedSwapId) ??
    swaps.find((s) => s.strategy_id !== analysis.request.candidate?.id && s.status === 'ok') ??
    swaps[0] ??
    null;

  return (
    <section className="card" aria-labelledby="compare-heading">
      <div className="card-header">
        <div>
          <h2 id="compare-heading" className="card-title">
            Compare plans &amp; alternatives
          </h2>
          <div className="muted">
            Pinned snapshot {analysis.snapshot_id} · same capital &amp; scenario ({analysis.paths.scenario_title})
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={!hasCandidate || comparing}
            onClick={() => onRunCompare('both')}
          >
            {comparing ? 'Evaluating…' : 'Swap at equal amount & find smaller size'}
          </button>
          <button type="button" className="btn btn-sm" onClick={onApplyPriyaSecondPlan}>
            Priya&apos;s second plan (₹70k + ₹60k Trend)
          </button>
          {canUndo && (
            <button type="button" className="btn btn-sm" onClick={onUndo}>
              Undo last change
            </button>
          )}
        </div>
      </div>

      {!hasCandidate && (
        <p className="muted">
          Add a candidate strategy with a positive allocation above to evaluate equal-capital swaps or resizing.
        </p>
      )}

      {comparison && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(300px, 1fr))', gap: 14, marginTop: 8 }}>
          <div>
            <h3 style={{ fontSize: '0.9rem', margin: '0 0 8px' }}>
              Swap candidate at equal allocation ({formatInr(analysis.request.candidate?.allocation_inr ?? 0)})
            </h3>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Candidate</th>
                    <th className="num">Combined loss</th>
                    <th className="num">Marginal</th>
                    <th>Rating</th>
                    <th>Action</th>
                  </tr>
                </thead>
                <tbody>
                  {swaps.map((sw) => {
                    const isCurrent = sw.strategy_id === analysis.request.candidate?.id;
                    return (
                      <tr
                        key={sw.strategy_id}
                        style={sw.strategy_id === chosenSwap?.strategy_id ? { background: 'var(--blue-soft)' } : undefined}
                      >
                        <td>
                          <button
                            type="button"
                            className="btn btn-sm"
                            style={{ padding: '2px 6px', fontWeight: 600 }}
                            onClick={() => setSelectedSwapId(sw.strategy_id)}
                          >
                            {sw.strategy_name.replace('Reference strategy · ', '')}
                          </button>
                          {isCurrent && <span className="muted"> (current)</span>}
                          {sw.reason && <div className="error-inline">{sw.reason}</div>}
                        </td>
                        <td className="num">{sw.status === 'ok' ? formatPaise(sw.combined_stressed_loss_paise) : '—'}</td>
                        <td className="num">{sw.status === 'ok' ? formatPaise(sw.marginal_loss_paise, true) : '—'}</td>
                        <td>{sw.risk_level}</td>
                        <td>
                          <button
                            type="button"
                            className="btn btn-sm"
                            disabled={isCurrent || sw.status !== 'ok'}
                            onClick={() => onApplyCandidateSwap(sw.strategy_id)}
                          >
                            Apply
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          <div>
            <h3 style={{ fontSize: '0.9rem', margin: '0 0 8px' }}>Side-by-side &amp; ₹1,000 resize search</h3>
            {chosenSwap && (
              <div className="table-wrap" style={{ marginBottom: 10 }}>
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Metric</th>
                      <th className="num">Current plan</th>
                      <th className="num">Selected swap</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td><strong>Allocated / Idle cash</strong></td>
                      <td className="num">
                        {formatInr(analysis.combined.allocated_inr)} / {formatInr(analysis.combined.idle_cash_inr)}
                      </td>
                      <td className="num">
                        {formatInr(chosenSwap.allocated_inr)} / {formatInr(chosenSwap.idle_cash_inr)}
                      </td>
                    </tr>
                    <tr>
                      <td>Stressed loss</td>
                      <td className="num">{formatPaise(analysis.combined.stressed_loss_paise)}</td>
                      <td className="num">{formatPaise(chosenSwap.combined_stressed_loss_paise)}</td>
                    </tr>
                    <tr>
                      <td>Headroom vs budget</td>
                      <td className="num">{formatPaise(analysis.combined.headroom_paise, true)}</td>
                      <td className="num">{formatPaise(chosenSwap.headroom_paise, true)}</td>
                    </tr>
                    <tr>
                      <td>Risk level</td>
                      <td className="num">{analysis.combined.risk_level}</td>
                      <td className="num">{chosenSwap.risk_level}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            )}

            {resize && (
              <div className="banner banner-blue" style={{ marginBottom: 0 }}>
                <div>
                  <strong>Resize candidate:</strong> {resize.note}
                </div>
                {resize.max_within_budget_inr !== null &&
                  resize.max_within_budget_inr !== analysis.request.candidate?.allocation_inr && (
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      onClick={() => onApplyResize(resize.max_within_budget_inr!)}
                    >
                      Apply {formatInr(resize.max_within_budget_inr)}
                    </button>
                  )}
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
};
