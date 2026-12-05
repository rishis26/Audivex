import { useState } from 'react'
import { LockCheckIcon, ShieldIcon } from './Icons'
import { SeverityBadge, StatusBadge } from './StatusBadge'

function renderTurnWithHighlights(text, turnViolations) {
  const ranges = turnViolations
    .map((v) => ({
      start: v.evidence?.char_start,
      end: v.evidence?.char_end,
    }))
    .filter(
      (r) =>
        typeof r.start === 'number' &&
        typeof r.end === 'number' &&
        r.start >= 0 &&
        r.end > r.start &&
        r.end <= text.length
    )
    .sort((a, b) => a.start - b.start)

  if (ranges.length === 0) {
    return text
  }

  const merged = []
  for (const r of ranges) {
    if (merged.length === 0 || r.start > merged[merged.length - 1].end) {
      merged.push({ ...r })
    } else {
      merged[merged.length - 1].end = Math.max(merged[merged.length - 1].end, r.end)
    }
  }

  const parts = []
  let cursor = 0
  merged.forEach((span, idx) => {
    if (span.start > cursor) {
      parts.push(<span key={`t-${idx}`}>{text.slice(cursor, span.start)}</span>)
    }
    parts.push(
      <mark key={`m-${idx}`} className="cc-evidence-mark">
        {text.slice(span.start, span.end)}
      </mark>
    )
    cursor = span.end
  })
  if (cursor < text.length) {
    parts.push(<span key="tail">{text.slice(cursor)}</span>)
  }
  return parts
}

export function AuditReportView({ record }) {
  const [copied, setCopied] = useState(false)
  const [copyError, setCopyError] = useState('')
  const [showDropped, setShowDropped] = useState(true)
  const [showInvariants, setShowInvariants] = useState(true)
  const [showTranscript, setShowTranscript] = useState(true)

  if (!record || !record.report) {
    return (
      <div className="cc-card cc-empty-report">
        <div className="cc-clay-emblem">
          <ShieldIcon size={26} />
        </div>
        <h3>No forensic report loaded</h3>
        <p>
          Submit a conversation transcript or audio recording to generate a
          deterministically verified audit report, or open an existing record from
          Audit History.
        </p>
      </div>
    )
  }

  const { report } = record
  const violations = report.violations ?? []
  const dropped = report.dropped_findings ?? []
  const invariants = report.invariant_checks ?? []
  const turns = report.turns ?? []
  const warnings = report.transcript_warnings ?? []
  const meta = report.metadata ?? {}

  const violationsByTurn = new Map()
  for (const v of violations) {
    const idx = v.evidence?.turn_index
    if (typeof idx === 'number') {
      const list = violationsByTurn.get(idx) ?? []
      list.push(v)
      violationsByTurn.set(idx, list)
    }
  }

  const llmOverridden =
    report.llm_proposed_status && report.llm_proposed_status !== report.status

  async function handleCopyJson() {
    setCopyError('')
    try {
      await navigator.clipboard.writeText(JSON.stringify(report, null, 2))
      setCopied(true)
      setTimeout(() => setCopied(false), 1800)
    } catch {
      setCopyError('Clipboard unavailable in this browser context.')
    }
  }

  function handleDownloadJson() {
    const blob = new Blob([JSON.stringify(record, null, 2)], {
      type: 'application/json',
    })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `audivex-${report.conversation_id}.json`
    link.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div className="cc-card cc-report-shell">
      <div className="cc-card-header">
        <div className="cc-report-title-group">
          <div className="cc-clay-emblem-sm">
            <LockCheckIcon size={18} />
          </div>
          <div>
            <h2 className="cc-card-title">Forensic Audit Report</h2>
            <div className="cc-report-ids">
              <span className="mono">{report.conversation_id}</span>
              <span className="cc-sep">/</span>
              <span className="mono">audit:{record.audit_id.slice(0, 12)}</span>
              {record.created_at && (
                <>
                  <span className="cc-sep">/</span>
                  <span>{new Date(record.created_at).toLocaleString()}</span>
                </>
              )}
            </div>
          </div>
        </div>

        <div className="cc-actions-row">
          <button type="button" className="cc-btn-ghost" onClick={handleCopyJson}>
            {copied ? 'Copied JSON' : 'Copy JSON'}
          </button>
          <button type="button" className="cc-btn-ghost" onClick={handleDownloadJson}>
            Export
          </button>
          <StatusBadge status={report.status} />
        </div>
      </div>

      <div className="cc-card-body">
        {copyError && <div className="cc-alert cc-alert-warn">{copyError}</div>}

        {/* Verification Distinction Strip: AI Proposed vs Deterministic Verified */}
        <div className="cc-forensic-grid">
          <div className="cc-forensic-cell">
            <span className="cc-meta-label">Deterministic Verdict</span>
            <div className="cc-forensic-val">
              <StatusBadge status={report.status} />
            </div>
          </div>
          <div className="cc-forensic-cell">
            <span className="cc-meta-label">AI Proposed Status</span>
            <div className="cc-forensic-val mono">
              {report.llm_proposed_status || 'n/a'}
            </div>
          </div>
          <div className="cc-forensic-cell">
            <span className="cc-meta-label">Verified Violations</span>
            <div className="cc-forensic-val num">{violations.length}</div>
          </div>
          <div className="cc-forensic-cell">
            <span className="cc-meta-label">Rejected AI Findings</span>
            <div className="cc-forensic-val num">{dropped.length}</div>
          </div>
          <div className="cc-forensic-cell">
            <span className="cc-meta-label">Total Latency</span>
            <div className="cc-forensic-val num">
              {meta.total_latency_ms !== undefined ? `${meta.total_latency_ms} ms` : '—'}
            </div>
          </div>
        </div>

        {(meta.stt_latency_ms !== undefined ||
          meta.llm_latency_ms !== undefined ||
          meta.verify_latency_ms !== undefined) && (
          <div className="cc-latency-strip">
            <span className="cc-latency-label">Pipeline Stage Timing</span>
            <div className="cc-latency-items">
              {meta.stt_latency_ms !== undefined && (
                <span>
                  STT ({meta.stt_model || 'whisper'}):{' '}
                  <strong className="mono">{meta.stt_latency_ms} ms</strong>
                </span>
              )}
              {meta.llm_latency_ms !== undefined && (
                <span>
                  LLM ({meta.llm_model || 'groq'}):{' '}
                  <strong className="mono">{meta.llm_latency_ms} ms</strong>
                </span>
              )}
              {meta.verify_latency_ms !== undefined && (
                <span>
                  Invariant Verifier:{' '}
                  <strong className="mono">{meta.verify_latency_ms} ms</strong>
                </span>
              )}
            </div>
          </div>
        )}

        {llmOverridden && (
          <div className="cc-alert cc-alert-warn">
            Deterministic verification overrode the AI proposal (
            <span className="mono">{report.llm_proposed_status}</span> to{' '}
            <span className="mono">{report.status}</span>) based on transcript grounding
            and invariant rules.
          </div>
        )}

        {warnings.length > 0 && (
          <div className="cc-alert cc-alert-warn">
            Transcript normalization warnings:{' '}
            <span className="mono">{warnings.join(', ')}</span>
          </div>
        )}

        <div className="cc-summary-block">
          <div className="cc-section-label">Executive Summary</div>
          <p>{report.summary || 'No narrative summary returned.'}</p>
        </div>

        {/* Priority 1: Deterministically Verified Violations & Evidence */}
        <div className="cc-section">
          <div className="cc-section-head">
            <h3 className="cc-section-title">
              Deterministically Verified Violations ({violations.length})
            </h3>
            <span className="cc-section-hint">
              Grounded verbatim in source transcript and active policy registry
            </span>
          </div>

          {violations.length === 0 ? (
            <div className="cc-clean-box">
              No policy violations passed deterministic verification.
            </div>
          ) : (
            <div className="cc-violation-stack">
              {violations.map((v, idx) => (
                <article key={`${v.policy_id}-${idx}`} className="cc-violation-card">
                  <div className="cc-violation-top">
                    <div className="cc-violation-id">
                      <span className="mono cc-policy-code">{v.policy_id}</span>
                      <span>{v.policy_title}</span>
                    </div>
                    <div className="cc-violation-tags">
                      <SeverityBadge severity={v.severity} />
                      <span className="cc-confidence-pill mono">
                        {Math.round(v.confidence * 100)}% conf
                      </span>
                    </div>
                  </div>

                  <blockquote className="cc-evidence-quote">
                    &ldquo;{v.evidence.quote}&rdquo;
                  </blockquote>

                  <div className="cc-evidence-meta mono">
                    <span>turn={v.evidence.turn_index}</span>
                    <span>speaker={v.evidence.speaker}</span>
                    <span>match={v.evidence.match_type}</span>
                    {v.evidence.char_start !== null && v.evidence.char_end !== null && (
                      <span>
                        chars={v.evidence.char_start}..{v.evidence.char_end}
                      </span>
                    )}
                    {v.evidence.start_sec !== null && (
                      <span>
                        audio={v.evidence.start_sec}s..{v.evidence.end_sec ?? v.evidence.start_sec}s
                      </span>
                    )}
                  </div>

                  <p className="cc-violation-rationale">{v.rationale}</p>
                </article>
              ))}
            </div>
          )}
        </div>

        {/* Priority 2: AI Findings Rejected by Invariant Engine */}
        {dropped.length > 0 && (
          <div className="cc-section">
            <button
              type="button"
              className="cc-collapse-btn"
              onClick={() => setShowDropped((prev) => !prev)}
              aria-expanded={showDropped}
            >
              <span>
                AI-Proposed Findings Rejected During Verification ({dropped.length})
              </span>
              <span className="cc-collapse-state">{showDropped ? 'Collapse' : 'Expand'}</span>
            </button>
            {showDropped && (
              <div className="cc-table-wrap">
                <table className="cc-table">
                  <thead>
                    <tr>
                      <th>Proposed Policy</th>
                      <th>Proposed Quote</th>
                      <th>Rejection Reasons</th>
                    </tr>
                  </thead>
                  <tbody>
                    {dropped.map((d, idx) => (
                      <tr key={idx}>
                        <td className="mono">
                          {d.raw_finding?.policy_id || 'Unknown'}
                        </td>
                        <td className="mono cc-muted">
                          {d.raw_finding?.quote || '—'}
                        </td>
                        <td className="mono cc-warn-text">
                          {d.reasons.join(', ')}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}

        {/* Priority 3: Deterministic Invariant Checks */}
        <div className="cc-section">
          <button
            type="button"
            className="cc-collapse-btn"
            onClick={() => setShowInvariants((prev) => !prev)}
            aria-expanded={showInvariants}
          >
            <span>Deterministic Invariant Checks ({invariants.length})</span>
            <span className="cc-collapse-state">
              {showInvariants ? 'Collapse' : 'Expand'}
            </span>
          </button>
          {showInvariants && (
            <div className="cc-table-wrap">
              <table className="cc-table">
                <thead>
                  <tr>
                    <th>Invariant</th>
                    <th>Result</th>
                    <th>Verification Details</th>
                  </tr>
                </thead>
                <tbody>
                  {invariants.map((chk) => (
                    <tr key={chk.name}>
                      <td className="mono">{chk.name}</td>
                      <td>
                        <StatusBadge status={chk.passed ? 'PASS' : 'FAIL'} />
                      </td>
                      <td className="cc-muted">{chk.details}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        {/* Priority 4: Normalized Conversation Evidence Log */}
        {turns.length > 0 && (
          <div className="cc-section">
            <button
              type="button"
              className="cc-collapse-btn"
              onClick={() => setShowTranscript((prev) => !prev)}
              aria-expanded={showTranscript}
            >
              <span>Normalized Transcript Log ({turns.length} turns)</span>
              <span className="cc-collapse-state">
                {showTranscript ? 'Collapse' : 'Expand'}
              </span>
            </button>
            {showTranscript && (
              <div className="cc-turns-log">
                {turns.map((turn) => {
                  const turnViolations = violationsByTurn.get(turn.turn_index) ?? []
                  return (
                    <div
                      key={turn.turn_index}
                      className={`cc-turn-row ${
                        turnViolations.length > 0 ? 'flagged' : ''
                      }`}
                    >
                      <div className="cc-turn-meta mono">
                        <span>
                          turn[{turn.turn_index}] · {turn.speaker.toUpperCase()}
                        </span>
                        {turn.start_sec !== null && (
                          <span>
                            {turn.start_sec}s–{turn.end_sec ?? turn.start_sec}s
                          </span>
                        )}
                      </div>
                      <div className="cc-turn-body">
                        {renderTurnWithHighlights(turn.text, turnViolations)}
                      </div>
                    </div>
                  )
                })}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
