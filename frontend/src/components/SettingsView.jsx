import { LockCheckIcon, SettingsIcon } from './Icons'
import { StatusBadge } from './StatusBadge'

const INVARIANTS = [
  {
    id: 'INV-01_llm_schema_integrity',
    rule: 'Rejects unparseable or non-object LLM JSON outputs; malformed payloads resolve to ERROR and never silently PASS.',
  },
  {
    id: 'INV-02_non_empty_transcript',
    rule: 'Prevents empty or whitespace-only transcripts from passing silently, forcing NEEDS_REVIEW.',
  },
  {
    id: 'INV-03_evidence_and_policy_grounding',
    rule: 'Verifies every policy_id against enabled PolicyRegistry rules and grounds quotes (>= 3 alphanumeric chars) inside the cited turn and speaker.',
  },
  {
    id: 'INV-04_deduplication',
    rule: 'Collapses duplicate findings sharing (policy_id, turn_index, normalized_quote) to prevent inflated violation counts.',
  },
  {
    id: 'INV-05_audit_status_consistency',
    rule: 'Enforces PASS -> 0 violations, FAIL -> >= 1 verified violation (overriding erroneous LLM PASS), and dropped findings -> NEEDS_REVIEW.',
  },
]

export function SettingsView({ health, policiesCount }) {
  const isHealthy = health?.status === 'ok' && health?.llm_configured

  return (
    <div className="cc-view-stack">
      <div className="cc-overview-split">
        <section className="cc-card">
          <div className="cc-card-header">
            <div className="cc-report-title-group">
              <div className="cc-clay-emblem-sm">
                <SettingsIcon size={18} />
              </div>
              <div>
                <h2 className="cc-card-title">Runtime Integration Status</h2>
                <p className="cc-card-subtitle">
                  Server-side environment configuration reported by /api/health
                </p>
              </div>
            </div>
            <StatusBadge status={isHealthy ? 'PASS' : 'ERROR'} />
          </div>

          <div className="cc-card-body">
            <dl className="cc-kv-list">
              <div className="cc-kv-row">
                <dt>Health Endpoint</dt>
                <dd className="mono">/api/health ({health?.status || 'unreachable'})</dd>
              </div>
              <div className="cc-kv-row">
                <dt>Groq API Key Configured</dt>
                <dd className="mono">{health?.llm_configured ? 'configured (server-side)' : 'missing'}</dd>
              </div>
              <div className="cc-kv-row">
                <dt>LLM Analysis Model</dt>
                <dd className="mono">{health?.llm_model || 'n/a'}</dd>
              </div>
              <div className="cc-kv-row">
                <dt>Speech-to-Text Model</dt>
                <dd className="mono">{health?.stt_model || 'n/a'}</dd>
              </div>
              <div className="cc-kv-row">
                <dt>Persistence Backend</dt>
                <dd className="mono">{health?.storage_backend || 'n/a'}</dd>
              </div>
              <div className="cc-kv-row">
                <dt>Active Policy Count</dt>
                <dd className="mono">{policiesCount}</dd>
              </div>
            </dl>
          </div>
        </section>

        <section className="cc-card">
          <div className="cc-card-header">
            <div>
              <h2 className="cc-card-title">Security &amp; Ingestion Guardrails</h2>
              <p className="cc-card-subtitle">
                Enforced at the FastAPI boundary without exposing keys to the browser
              </p>
            </div>
          </div>
          <div className="cc-card-body">
            <dl className="cc-kv-list">
              <div className="cc-kv-row">
                <dt>Supported Audio Formats</dt>
                <dd className="mono">.mp3, .wav, .m4a, .ogg, .flac, .webm, .mp4, .mpeg, .mpga</dd>
              </div>
              <div className="cc-kv-row">
                <dt>Upload Validation</dt>
                <dd>Extension allow-list, filename sanitization, and magic-byte header verification</dd>
              </div>
              <div className="cc-kv-row">
                <dt>Payload Limits</dt>
                <dd className="mono">4.5 MB (Vercel Serverless) · 25 MB (Local / Docker)</dd>
              </div>
              <div className="cc-kv-row">
                <dt>Prompt Injection Defense</dt>
                <dd>Transcript content isolated as untrusted inspection data</dd>
              </div>
              <div className="cc-kv-row">
                <dt>API Secret Boundary</dt>
                <dd>All Groq &amp; DB credentials remain strictly server-side</dd>
              </div>
            </dl>
          </div>
        </section>
      </div>

      <section className="cc-card">
        <div className="cc-card-header">
          <div className="cc-report-title-group">
            <div className="cc-clay-emblem-sm">
              <LockCheckIcon size={18} />
            </div>
            <div>
              <h2 className="cc-card-title">Deterministic Invariant Engine Specification</h2>
              <p className="cc-card-subtitle">
                Pure-Python verification guarantees executed on every audit report
              </p>
            </div>
          </div>
        </div>
        <div className="cc-card-body">
          <div className="cc-table-wrap">
            <table className="cc-table">
              <thead>
                <tr>
                  <th>Invariant Identifier</th>
                  <th>Deterministic Guarantee</th>
                </tr>
              </thead>
              <tbody>
                {INVARIANTS.map((inv) => (
                  <tr key={inv.id}>
                    <td className="mono">{inv.id}</td>
                    <td className="cc-muted">{inv.rule}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </section>
    </div>
  )
}
