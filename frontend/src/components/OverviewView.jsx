import { LockCheckIcon, PolicyIcon, ShieldIcon } from './Icons'
import { StatusBadge } from './StatusBadge'

export function OverviewView({
  history,
  health,
  policies,
  onOpenAudit,
  onNavigate,
}) {
  const totalAudited = history.length
  const passedCount = history.filter((r) => r.status === 'PASS').length
  const failedCount = history.filter((r) => r.status === 'FAIL').length
  const totalViolations = history.reduce(
    (acc, r) => acc + (r.report?.violations?.length ?? 0),
    0
  )
  const criticalIncidents = history.reduce(
    (acc, r) =>
      acc +
      (r.report?.violations?.filter(
        (v) => v.severity === 'critical' || v.severity === 'high'
      ).length ?? 0),
    0
  )

  const recentRecords = history.slice(0, 8)
  const isHealthy = health?.status === 'ok' && health?.llm_configured

  return (
    <div className="cc-view-stack">
      {/* Real Platform Metrics */}
      <section className="cc-overview-cards" aria-label="Platform safety summary">
        <article className="cc-clay-metric">
          <div className="cc-metric-top">
            <span className="cc-meta-label">Conversations Audited</span>
            <span className="cc-clay-emblem-sm">
              <ShieldIcon size={16} />
            </span>
          </div>
          <div className="cc-metric-figure num">{totalAudited}</div>
          <div className="cc-metric-foot">
            Persisted in {health?.storage_backend || 'repository'}
          </div>
        </article>

        <article className="cc-clay-metric">
          <div className="cc-metric-top">
            <span className="cc-meta-label">Verified Violations</span>
            <span className="cc-clay-emblem-sm">
              <PolicyIcon size={16} />
            </span>
          </div>
          <div className="cc-metric-figure num cc-fail-ink">{totalViolations}</div>
          <div className="cc-metric-foot">
            Across {failedCount} flagged conversation{failedCount === 1 ? '' : 's'}
          </div>
        </article>

        <article className="cc-clay-metric">
          <div className="cc-metric-top">
            <span className="cc-meta-label">Verified Compliant</span>
            <span className="cc-clay-emblem-sm">
              <LockCheckIcon size={16} />
            </span>
          </div>
          <div className="cc-metric-figure num cc-pass-ink">{passedCount}</div>
          <div className="cc-metric-foot">Passed all deterministic invariants</div>
        </article>

        <article className="cc-clay-metric">
          <div className="cc-metric-top">
            <span className="cc-meta-label">High &amp; Critical Alerts</span>
            <span className="cc-clay-emblem-sm">
              <ShieldIcon size={16} />
            </span>
          </div>
          <div className="cc-metric-figure num cc-warn-ink">{criticalIncidents}</div>
          <div className="cc-metric-foot">
            Active policy rules: {policies.length}
          </div>
        </article>
      </section>

      <div className="cc-overview-split">
        {/* Recent Audit Activity */}
        <section className="cc-card">
          <div className="cc-card-header">
            <div>
              <h2 className="cc-card-title">Recent Audit Activity</h2>
              <p className="cc-card-subtitle">
                Latest verified conversation evaluations
              </p>
            </div>
            <button
              type="button"
              className="cc-btn-primary cc-btn-compact"
              onClick={() => onNavigate('audits')}
            >
              New Audit
            </button>
          </div>

          <div className="cc-card-body">
            {recentRecords.length === 0 ? (
              <p className="cc-muted">
                No conversations audited yet. Open Audits to submit a transcript or
                audio recording.
              </p>
            ) : (
              <div className="cc-table-wrap">
                <table className="cc-table">
                  <thead>
                    <tr>
                      <th>Conversation ID</th>
                      <th>Violations</th>
                      <th>Latency</th>
                      <th>Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {recentRecords.map((item) => (
                      <tr
                        key={item.audit_id}
                        className="cc-history-row"
                        onClick={() => onOpenAudit(item)}
                      >
                        <td className="mono">
                          <strong>{item.conversation_id}</strong>
                        </td>
                        <td className="num">{item.report?.violations?.length ?? 0}</td>
                        <td className="num cc-muted">
                          {item.report?.metadata?.total_latency_ms !== undefined
                            ? `${item.report.metadata.total_latency_ms} ms`
                            : '—'}
                        </td>
                        <td>
                          <StatusBadge status={item.status} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </section>

        {/* System Processing Status */}
        <section className="cc-card">
          <div className="cc-card-header">
            <div>
              <h2 className="cc-card-title">System Processing Status</h2>
              <p className="cc-card-subtitle">Live backend readiness telemetry</p>
            </div>
            <StatusBadge status={isHealthy ? 'PASS' : 'ERROR'} />
          </div>

          <div className="cc-card-body">
            <dl className="cc-kv-list">
              <div className="cc-kv-row">
                <dt>API Service</dt>
                <dd className="mono">{health?.status || 'unreachable'}</dd>
              </div>
              <div className="cc-kv-row">
                <dt>LLM Analysis Configured</dt>
                <dd className="mono">{health?.llm_configured ? 'true' : 'false'}</dd>
              </div>
              <div className="cc-kv-row">
                <dt>LLM Model</dt>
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
                <dt>Enabled Policies</dt>
                <dd className="mono">{policies.length}</dd>
              </div>
            </dl>
          </div>
        </section>
      </div>
    </div>
  )
}
