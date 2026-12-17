import React, { useEffect, useState } from 'react';
import { formatIst, formatIstShort, formatPaise } from '../format';
import type { AnalysisResponse } from '../types';

interface ReplayChartProps {
  analysis: AnalysisResponse;
}

export const ReplayChart: React.FC<ReplayChartProps> = ({ analysis }) => {
  const { paths, combined, per_sleeve } = analysis;
  const n = paths.timestamps_utc.length;
  const [cursorIdx, setCursorIdx] = useState<number>(combined.worst_bar_index);
  const [playing, setPlaying] = useState<boolean>(false);
  const [showTable, setShowTable] = useState<boolean>(false);

  // Snap cursor to new trough whenever analysis updates
  useEffect(() => {
    setCursorIdx(combined.worst_bar_index);
    setPlaying(false);
  }, [analysis.analysis_id, combined.worst_bar_index]);

  useEffect(() => {
    if (!playing || n <= 1) return;
    const id = window.setInterval(() => {
      setCursorIdx((prev) => {
        if (prev >= n - 1) {
          setPlaying(false);
          return n - 1;
        }
        return prev + 1;
      });
    }, 80);
    return () => window.clearInterval(id);
  }, [playing, n]);

  if (n < 2) {
    return (
      <section className="card">
        <h2 className="card-title">Replay this crash</h2>
        <p className="muted">Not enough timestamps to plot replay.</p>
      </section>
    );
  }

  const safeIdx = Math.max(0, Math.min(n - 1, cursorIdx));
  const budgetLinePaise = -analysis.request.budget_inr * 100;

  const allVals = [
    ...combined.no_stop_series_paise,
    ...combined.ideal_series_paise,
    ...combined.stressed_series_paise,
    budgetLinePaise,
    0,
  ];
  const minVal = Math.min(...allVals);
  const maxVal = Math.max(...allVals);
  const span = Math.max(10000, maxVal - minVal);
  const padMin = minVal - span * 0.08;
  const padMax = maxVal + span * 0.08;

  const W = 760;
  const H = 260;
  const M_L = 82;
  const M_R = 18;
  const M_T = 18;
  const M_B = 34;
  const plotW = W - M_L - M_R;
  const plotH = H - M_T - M_B;

  const xOf = (idx: number) => M_L + (idx / (n - 1)) * plotW;
  const yOf = (val: number) => M_T + ((padMax - val) / (padMax - padMin)) * plotH;

  const toPolyline = (arr: number[]) =>
    arr.map((v, i) => `${xOf(i).toFixed(1)},${yOf(v).toFixed(1)}`).join(' ');

  const yZero = yOf(0);
  const yBudget = yOf(budgetLinePaise);
  const worstX = xOf(combined.worst_bar_index);
  const worstY = yOf(combined.stressed_series_paise[combined.worst_bar_index]);
  const cursorX = xOf(safeIdx);

  const cursorTime = paths.timestamps_utc[safeIdx];
  const cursorNoStop = combined.no_stop_series_paise[safeIdx];
  const cursorIdeal = combined.ideal_series_paise[safeIdx];
  const cursorStressed = combined.stressed_series_paise[safeIdx];
  const cursorLosing = per_sleeve.filter((s) => s.stressed_series_paise[safeIdx] < 0).length;
  const cursorFrozen = per_sleeve.filter((s) => s.frozen_in_stressed[safeIdx]).length;

  // Pick sampled rows for equivalent numeric table
  const tableIndices = new Set<number>([0, combined.worst_bar_index, safeIdx, n - 1]);
  for (const s of per_sleeve) {
    if (s.trigger_bar_index !== null) tableIndices.add(s.trigger_bar_index);
    if (s.exit_bar_index !== null) tableIndices.add(s.exit_bar_index);
  }
  const step = Math.max(1, Math.floor(n / 10));
  for (let i = 0; i < n; i += step) tableIndices.add(i);
  const sortedTableIndices = Array.from(tableIndices).sort((a, b) => a - b);

  return (
    <section className="card" aria-labelledby="replay-heading">
      <div className="card-header">
        <div>
          <h2 id="replay-heading" className="card-title">
            Replay this crash · {paths.scenario_title}
          </h2>
          <div className="muted">
            {paths.is_synthetic ? 'Synthetic custom scenario' : 'Verified historical path'} · {paths.resolution} bars ·
            Worst portfolio trough at {formatIstShort(combined.worst_time_utc)} ({formatPaise(-combined.stressed_loss_paise)})
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              if (!playing && safeIdx >= n - 1) setCursorIdx(0);
              setPlaying((p) => !p);
            }}
          >
            {playing ? 'Pause replay' : 'Play replay'}
          </button>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => setCursorIdx(combined.worst_bar_index)}
          >
            Jump to worst trough
          </button>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => setShowTable((t) => !t)}
          >
            {showTable ? 'Hide table' : 'Numeric table'}
          </button>
        </div>
      </div>

      <div className="chart-box">
        <svg
          viewBox={`0 0 ${W} ${H}`}
          className="chart-svg"
          role="img"
          aria-label="Combined portfolio P&L comparing No stop, Ideal stop, and Stressed exit against negative budget limit"
        >
          {/* Horizontal zero and budget lines */}
          <line x1={M_L} y1={yZero} x2={W - M_R} y2={yZero} stroke="#cbd5e1" strokeWidth="1" />
          <text x={M_L - 6} y={yZero + 4} textAnchor="end" fontSize="11" fill="#475569">
            ₹0
          </text>

          <line
            x1={M_L}
            y1={yBudget}
            x2={W - M_R}
            y2={yBudget}
            stroke="#b91c1c"
            strokeWidth="1.5"
            strokeDasharray="6 4"
          />
          <text x={M_L - 6} y={yBudget + 4} textAnchor="end" fontSize="11" fill="#b91c1c" fontWeight="600">
            −{formatPaise(analysis.request.budget_inr * 100)}
          </text>
          <text x={W - M_R - 4} y={yBudget - 5} textAnchor="end" fontSize="10" fill="#b91c1c">
            Loss limit (−Budget)
          </text>

          {/* Min Y label (hide if too close to budget label to avoid overlap) */}
          {Math.abs(H - M_B - yBudget) >= 18 && (
            <text x={M_L - 6} y={H - M_B} textAnchor="end" fontSize="10" fill="#64748b">
              {formatPaise(padMin)}
            </text>
          )}

          {/* Curves */}
          <polyline
            fill="none"
            stroke="#64748b"
            strokeWidth="1.8"
            strokeDasharray="4 3"
            points={toPolyline(combined.no_stop_series_paise)}
          />
          <polyline
            fill="none"
            stroke="#1d4ed8"
            strokeWidth="2"
            points={toPolyline(combined.ideal_series_paise)}
          />
          <polyline
            fill="none"
            stroke="#0f1e36"
            strokeWidth="2.6"
            points={toPolyline(combined.stressed_series_paise)}
          />

          {/* Worst trough marker */}
          <circle cx={worstX} cy={worstY} r="4.5" fill="#b91c1c" stroke="#fff" strokeWidth="1.5" />

          {/* Scrub cursor */}
          <line x1={cursorX} y1={M_T} x2={cursorX} y2={H - M_B} stroke="#1d4ed8" strokeWidth="1.3" />
          <circle
            cx={cursorX}
            cy={yOf(cursorStressed)}
            r="4"
            fill="#1d4ed8"
            stroke="#fff"
            strokeWidth="1.5"
          />

          {/* X axis start / end labels */}
          <text x={M_L} y={H - 10} textAnchor="start" fontSize="10.5" fill="#475569">
            {formatIstShort(paths.timestamps_utc[0])}
          </text>
          <text x={W / 2} y={H - 10} textAnchor="middle" fontSize="10.5" fill="#475569">
            {formatIstShort(paths.timestamps_utc[Math.floor(n / 2)])}
          </text>
          <text x={W - M_R} y={H - 10} textAnchor="end" fontSize="10.5" fill="#475569">
            {formatIstShort(paths.timestamps_utc[n - 1])}
          </text>
        </svg>
      </div>

      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 14, fontSize: '0.8rem', margin: '6px 0 10px' }}>
        <span><strong style={{ color: '#0f1e36' }}>━━ Stressed exit</strong> (default gate)</span>
        <span><strong style={{ color: '#1d4ed8' }}>━━ Ideal stop</strong></span>
        <span><strong style={{ color: '#64748b' }}>╌╌ No stop</strong></span>
        <span><strong style={{ color: '#b91c1c' }}>╌╌ −Budget limit</strong></span>
        <span><strong style={{ color: '#b91c1c' }}>●</strong> Worst stressed trough</span>
      </div>

      <div style={{ marginBottom: 10 }}>
        <label htmlFor="replay-scrubber" className="field-label">
          Scrub timeline cursor ({safeIdx + 1} / {n}): {formatIst(cursorTime)} · BTC{' '}
          {paths.btc_pct_moves[safeIdx] >= 0 ? '+' : ''}
          {paths.btc_pct_moves[safeIdx].toFixed(2)}% · ETH{' '}
          {paths.eth_pct_moves[safeIdx] >= 0 ? '+' : ''}
          {paths.eth_pct_moves[safeIdx].toFixed(2)}%
        </label>
        <input
          id="replay-scrubber"
          type="range"
          min={0}
          max={n - 1}
          value={safeIdx}
          onChange={(e) => {
            setPlaying(false);
            setCursorIdx(Number(e.target.value));
          }}
          style={{ width: '100%' }}
        />
      </div>

      <div className="summary-strip" style={{ marginBottom: 10 }}>
        <span>
          <strong>Cursor P&amp;L ({formatIstShort(cursorTime)}):</strong> Stressed{' '}
          <strong className="num">{formatPaise(cursorStressed, true)}</strong> · Ideal{' '}
          <span className="num">{formatPaise(cursorIdeal, true)}</span> · No stop{' '}
          <span className="num">{formatPaise(cursorNoStop, true)}</span>
        </span>
        <span>
          <strong>{cursorLosing} of {per_sleeve.length}</strong> losing at cursor ({cursorFrozen} frozen by stop)
        </span>
        <span>
          <strong>Overall worst stressed loss:</strong>{' '}
          <span className="num">{formatPaise(combined.stressed_loss_paise)}</span> (ending{' '}
          <span className="num">{formatPaise(combined.stressed_end_pnl_paise, true)}</span>)
        </span>
      </div>

      <div className="table-wrap">
        <table className="data-table">
          <thead>
            <tr>
              <th>Strategy sleeve</th>
              <th className="num">Cursor Stressed P&amp;L</th>
              <th className="num">Cursor No-Stop P&amp;L</th>
              <th>Stop Status</th>
              <th className="num">Gap / Drag</th>
              <th className="num">Sleeve Worst Stressed</th>
            </tr>
          </thead>
          <tbody>
            {per_sleeve.map((s) => {
              const curVal = s.stressed_series_paise[safeIdx];
              const curNoStop = s.no_stop_series_paise[safeIdx];
              const isFrozen = s.frozen_in_stressed[safeIdx];
              return (
                <tr key={s.strategy_id}>
                  <td>
                    <strong>{s.strategy_name}</strong>
                    {s.possible_earlier_liquidation && (
                      <div className="error-inline">Loss reached 100% capital — possible earlier liquidation</div>
                    )}
                  </td>
                  <td className="num" style={{ color: curVal < 0 ? 'var(--red)' : 'var(--green)', fontWeight: 600 }}>
                    {formatPaise(curVal, true)} {isFrozen ? '(frozen)' : ''}
                  </td>
                  <td className="num">{formatPaise(curNoStop, true)}</td>
                  <td>
                    {s.exit_unresolved
                      ? 'Unresolved exit (next bar unavailable)'
                      : s.triggered
                      ? `Triggered ${formatIstShort(s.trigger_time_utc)} → Exit ${formatIstShort(s.exit_time_utc)}`
                      : 'Not triggered'}
                  </td>
                  <td className="num">
                    {s.triggered
                      ? `Gap ${formatPaise(s.signed_gap_paise, true)} · Drag −${formatPaise(s.extra_drag_paise)}`
                      : '—'}
                  </td>
                  <td className="num">{formatPaise(s.stressed_worst_pnl_paise, true)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {analysis.depends_on_execution && analysis.drag_0pct_loss_paise !== null && analysis.drag_5pct_loss_paise !== null && (
        <div className="banner banner-amber" style={{ marginTop: 10, marginBottom: 0 }}>
          <span>
            <strong>Depends on execution assumption:</strong> At 0% extra drag, loss is{' '}
            <span className="num">{formatPaise(analysis.drag_0pct_loss_paise)}</span> (within budget); at 5% drag, loss is{' '}
            <span className="num">{formatPaise(analysis.drag_5pct_loss_paise)}</span> (over budget).
          </span>
        </div>
      )}

      {showTable && (
        <div className="table-wrap" style={{ marginTop: 12 }}>
          <table className="data-table">
            <thead>
              <tr>
                <th>Time (IST)</th>
                <th className="num">BTC %</th>
                <th className="num">ETH %</th>
                <th className="num">No-stop P&amp;L</th>
                <th className="num">Ideal stop P&amp;L</th>
                <th className="num">Stressed exit P&amp;L</th>
              </tr>
            </thead>
            <tbody>
              {sortedTableIndices.map((idx) => (
                <tr key={idx} style={idx === combined.worst_bar_index ? { background: '#fef2f2' } : undefined}>
                  <td>
                    {formatIst(paths.timestamps_utc[idx])}{' '}
                    {idx === combined.worst_bar_index ? <strong>(Worst trough)</strong> : null}
                  </td>
                  <td className="num">{paths.btc_pct_moves[idx].toFixed(2)}%</td>
                  <td className="num">{paths.eth_pct_moves[idx].toFixed(2)}%</td>
                  <td className="num">{formatPaise(combined.no_stop_series_paise[idx], true)}</td>
                  <td className="num">{formatPaise(combined.ideal_series_paise[idx], true)}</td>
                  <td className="num">{formatPaise(combined.stressed_series_paise[idx], true)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
};
