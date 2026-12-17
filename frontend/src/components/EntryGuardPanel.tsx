import React, { useState } from 'react';
import { formatInr, formatIst, formatPaise } from '../format';
import type { AnalysisResponse, GuardResponse, PaperAttemptResponse } from '../types';

interface EntryGuardPanelProps {
  analysis: AnalysisResponse;
  guard: GuardResponse | null;
  isOutdated: boolean;
  onApprove: () => Promise<void>;
  onRevoke: () => Promise<void>;
  onAttemptPaper: () => Promise<PaperAttemptResponse | null>;
}

export const EntryGuardPanel: React.FC<EntryGuardPanelProps> = ({
  analysis,
  guard,
  isOutdated,
  onApprove,
  onRevoke,
  onAttemptPaper,
}) => {
  const [consentChecked, setConsentChecked] = useState(false);
  const [busy, setBusy] = useState(false);
  const [lastReceipt, setLastReceipt] = useState<PaperAttemptResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [showAudit, setShowAudit] = useState(false);

  React.useEffect(() => {
    setLastReceipt(null);
    setErrorMsg(null);
  }, [analysis.analysis_id]);

  const policy = guard?.policy ?? null;
  const isPolicyForCurrent = policy !== null && policy.analysis_id === analysis.analysis_id;
  const status = isPolicyForCurrent ? policy.status : guard?.status ?? 'preview_only';
  const hasCandidate = analysis.decision_preview.has_candidate_intent;

  const canApprove =
    hasCandidate &&
    !isOutdated &&
    analysis.evidence_status === 'ok' &&
    consentChecked &&
    !busy;

  const canAttempt = isPolicyForCurrent && policy !== null && !isOutdated && !busy;

  const handleApprove = async () => {
    setBusy(true);
    setErrorMsg(null);
    try {
      await onApprove();
    } catch (e) {
      setErrorMsg(e instanceof Error ? e.message : 'Approval failed');
    } finally {
      setBusy(false);
    }
  };

  const handleAttempt = async () => {
    setBusy(true);
    setErrorMsg(null);
    try {
      const rec = await onAttemptPaper();
      if (rec) setLastReceipt(rec);
    } catch (e) {
      setErrorMsg(e instanceof Error ? e.message : 'Paper attempt failed');
    } finally {
      setBusy(false);
    }
  };

  const statusMeta: Record<string, { label: string; cls: string }> = {
    preview_only: { label: 'Preview only', cls: 'pill-warn' },
    armed: { label: 'Watching prices', cls: 'pill-live' },
    paused_breach: { label: 'Paused · Over budget', cls: 'pill-bad' },
    consumed: { label: 'Approval used', cls: 'pill-blue' },
    revoked: { label: 'Revoked', cls: 'pill-warn' },
    expired: { label: 'Expired', cls: 'pill-warn' },
    invalidated_plan_changed: { label: 'Plan changed', cls: 'pill-warn' },
  };
  const badgeInfo = statusMeta[status] ?? {
    label: status.replaceAll('_', ' ').toUpperCase(),
    cls: status.startsWith('suspended') ? 'pill-bad' : 'pill-warn',
  };

  return (
    <section className="card" aria-labelledby="guard-heading">
      <div className="card-header">
        <div>
          <h2 id="guard-heading" className="card-title">
            Paper entry guard
          </h2>
          <div className="muted">
            Server-side risk gate for candidate paper entries · Real exchange trading is permanently disabled
          </div>
        </div>
        <span className={`pill ${badgeInfo.cls}`}>
          <span className="status-dot" />
          Guard: {badgeInfo.label}
        </span>
      </div>

      <div className="summary-strip" style={{ marginBottom: 10 }}>
        <span>
          <strong>Candidate scope:</strong>{' '}
          {hasCandidate
            ? `${analysis.decision_preview.candidate_name} (${formatInr(analysis.decision_preview.candidate_allocation_inr)})`
            : 'None (existing-only plan)'}
        </span>
        <span>
          <strong>Budget vs Loss:</strong> {formatInr(analysis.request.budget_inr)} vs {formatPaise(analysis.combined.stressed_loss_paise)}
        </span>
        <span>
          <strong>Paper queue:</strong> <span className="num">{guard?.queue_count ?? 0}</span> ·{' '}
          <strong>Exchange orders sent:</strong> <span className="num">0</span>
        </span>
      </div>

      <p style={{ margin: '0 0 10px', fontSize: '0.86rem' }}>
        <strong>Preview only ·</strong> {analysis.decision_preview.preview_reason}
      </p>

      {isOutdated && (
        <div className="banner banner-amber">
          <span>Recalculating updated inputs — approval and paper entry paused until fresh server result arrives.</span>
        </div>
      )}

      {errorMsg && <div className="error-inline">{errorMsg}</div>}

      <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginTop: 8 }}>
        <label style={{ display: 'flex', alignItems: 'flex-start', gap: 8, fontSize: '0.84rem', cursor: 'pointer' }}>
          <input
            type="checkbox"
            checked={consentChecked}
            onChange={(e) => setConsentChecked(e.target.checked)}
            style={{ marginTop: 3 }}
          />
          <span>
            Approve 15-min local paper guard for <strong>{analysis.decision_preview.candidate_name ?? 'candidate'}</strong> under{' '}
            {analysis.paths.scenario_title} ({analysis.request.scenario.stop_basis} stops, {analysis.request.scenario.exit_delay_bars}-bar delay,{' '}
            {analysis.request.scenario.extra_drag_pct_of_capital}% drag) against a <strong>{formatInr(analysis.request.budget_inr)}</strong> loss limit.
          </span>
        </label>

        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
          <button
            type="button"
            className="btn btn-primary"
            disabled={!canApprove}
            onClick={handleApprove}
          >
            Approve entry guard
          </button>

          <button
            type="button"
            className="btn btn-danger"
            disabled={!canAttempt}
            onClick={handleAttempt}
          >
            Try paper entry
          </button>

          {policy && (status === 'armed' || status === 'paused_breach' || status.startsWith('suspended')) && (
            <button type="button" className="btn" disabled={busy} onClick={onRevoke}>
              Revoke
            </button>
          )}

          <button type="button" className="btn btn-sm" onClick={() => setShowAudit((s) => !s)}>
            {showAudit ? 'Hide queue & audit' : `Queue & audit (${guard?.audit_log.length ?? 0})`}
          </button>
        </div>
      </div>

      {policy && isPolicyForCurrent && (
        <div
          className={`banner ${status === 'armed' ? 'banner-blue' : status === 'paused_breach' ? 'banner-red' : 'banner-amber'}`}
          style={{ marginTop: 10, marginBottom: 0 }}
        >
          <div>
            Guard expires {formatIst(policy.expires_at_utc)}
            <details><summary>Policy details</summary>{policy.policy_id} · {policy.last_status_reason}
            <div className="muted" style={{ color: 'inherit', opacity: 0.9 }}>
              Pinned legs: {policy.pinned_legs.map((l) => `${l.side} ${l.integer_lots}× ${l.symbol}`).join(' · ')} |
              Last watch: {formatIst(policy.last_evaluated_utc)} | Expires: {formatIst(policy.expires_at_utc)}
            </div>
            </details>
          </div>
        </div>
      )}

      {lastReceipt && (
        <div
          className={`banner ${lastReceipt.accepted ? 'banner-green' : 'banner-red'}`}
          style={{ marginTop: 10, marginBottom: 0 }}
        >
          <div>
            <strong>
              {lastReceipt.accepted ? 'ACCEPTED INTO LOCAL PAPER QUEUE' : 'ENTRY BLOCKED SERVER-SIDE'}
            </strong>
            <div>{lastReceipt.message}</div>
            <div className="muted" style={{ color: 'inherit' }}>
              Paper queue count: {lastReceipt.queue_count_before} → {lastReceipt.queue_count_after} ·{' '}
              <strong>Exchange orders sent = {lastReceipt.exchange_orders_sent}</strong> ·{' '}
              <details><summary>Receipt details</summary>{lastReceipt.reason_code} · {lastReceipt.audit_event.event_id}</details>
            </div>
          </div>
        </div>
      )}

      {showAudit && guard && (
        <div style={{ marginTop: 12 }}>
          <h3 style={{ fontSize: '0.88rem', margin: '0 0 6px' }}>
            Local Paper Queue ({guard.queue_count}) · Exchange Orders Sent: 0
          </h3>
          {guard.paper_queue.length > 0 ? (
            <div className="table-wrap" style={{ marginBottom: 10 }}>
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Receipt ID</th>
                    <th>Candidate</th>
                    <th>Legs</th>
                    <th>Time (IST)</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {guard.paper_queue.map((item) => (
                    <tr key={item.receipt_id}>
                      <td className="num">{item.receipt_id}</td>
                      <td>{item.candidate_name}</td>
                      <td>{item.legs.map((l) => `${l.side} ${l.integer_lots}× ${l.symbol}`).join(', ')}</td>
                      <td>{formatIst(item.created_at_utc)}</td>
                      <td>{item.status} (exchange=0)</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="muted">Paper queue is empty.</p>
          )}

          <h3 style={{ fontSize: '0.88rem', margin: '0 0 6px' }}>Audit Trail</h3>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Time (IST)</th>
                  <th>Event</th>
                  <th>Reason</th>
                  <th>Snapshot</th>
                  <th className="num">Est. loss</th>
                  <th className="num">Queue</th>
                </tr>
              </thead>
              <tbody>
                {guard.audit_log.map((ev) => (
                  <tr key={ev.event_id}>
                    <td>{formatIst(ev.timestamp_utc)}</td>
                    <td><strong>{ev.event_type}</strong></td>
                    <td>{ev.reason_code}: {ev.message}</td>
                    <td className="num">{ev.snapshot_id ?? '—'}</td>
                    <td className="num">
                      {ev.estimated_loss_paise !== null ? formatPaise(ev.estimated_loss_paise, false, true) : '—'}
                    </td>
                    <td className="num">{ev.queue_count_before}→{ev.queue_count_after}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  );
};
