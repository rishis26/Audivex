import { AnalyticsIcon } from './Icons'

function percentile(sorted, p) {
  if (sorted.length === 0) return null
  if (sorted.length === 1) return Math.round(sorted[0])
  const idx = (sorted.length - 1) * (p / 100)
  const lo = Math.floor(idx)
  const hi = Math.ceil(idx)
  if (lo === hi) return Math.round(sorted[lo])
  return Math.round(sorted[lo] + (idx - lo) * (sorted[hi] - sorted[lo]))
}

export function AnalyticsView({ history, policies }) {
  if (history.length === 0) {
    return (
      <section className="cc-card cc-empty-report">
        <div className="cc-clay-emblem">
          <AnalyticsIcon size={24} />
        </div>
        <h3>No telemetry recorded yet</h3>
        <p>
          Analytics visualizations compute directly from persisted audit reports. Run
          one or more audits in the Audits workspace to inspect policy distributions and
          stage latencies.
        </p>
      </section>
    )
  }

  const statusCounts = { PASS: 0, FAIL: 0, NEEDS_REVIEW: 0, ERROR: 0 }
  const severityCounts = { critical: 0, high: 0, medium: 0, low: 0 }
  const policyHits = new Map(policies.map((p) => [p.policy_id, 0]))

  const totalLatencies = []
  const llmLatencies = []
  const verifyLatencies = []
  const sttLatencies = []
  let totalDropped = 0

  for (const record of history) {
    statusCounts[record.status] = (statusCounts[record.status] || 0) + 1
    const r = record.report
    if (!r) continue
    totalDropped += r.dropped_findings?.length ?? 0

    for (const v of r.violations ?? []) {
      severityCounts[v.severity] = (severityCounts[v.severity] || 0) + 1
      policyHits.set(v.policy_id, (policyHits.get(v.policy_id) ?? 0) + 1)
    }

    const m = r.metadata ?? {}
    if (typeof m.total_latency_ms === 'number') totalLatencies.push(m.total_latency_ms)
    if (typeof m.llm_latency_ms === 'number') llmLatencies.push(m.llm_latency_ms)
    if (typeof m.verify_latency_ms === 'number') verifyLatencies.push(m.verify_latency_ms)
    if (typeof m.stt_latency_ms === 'number') sttLatencies.push(m.stt_latency_ms)
  }

  totalLatencies.sort((a, b) => a - b)
  const avg = (arr) =>
    arr.length ? Math.round(arr.reduce((s, x) => s + x, 0) / arr.length) : null

  const policyRows = Array.from(policyHits.entries()).sort((a, b) => b[1] - a[1])
  const maxPolicyHit = Math.max(1, ...policyRows.map(([, c]) => c))
  const totalStatus = history.length

  return (
    <div className="cc-view-stack">
      {/* Latency & Detection Telemetry */}
      <section className="cc-overview-cards">
        <article className="cc-clay-metric">
          <span className="cc-meta-label">Avg Total Latency</span>
          <div className="cc-metric-figure num">
            {avg(totalLatencies) !== null ? `${avg(totalLatencies)} ms` : '—'}
          </div>
          <div className="cc-metric-foot">Across {totalLatencies.length} timed runs</div>
        </article>
        <article className="cc-clay-metric">
          <span className="cc-meta-label">p50 / p95 Latency</span>
          <div className="cc-metric-figure num">
            {percentile(totalLatencies, 50) ?? '—'} /{' '}
            {percentile(totalLatencies, 95) ?? '—'} ms
          </div>
          <div className="cc-metric-foot">End-to-end audit turnaround</div>
        </article>
        <article className="cc-clay-metric">
          <span className="cc-meta-label">Avg Verifier Overhead</span>
          <div className="cc-metric-figure num">
            {avg(verifyLatencies) !== null ? `${avg(verifyLatencies)} ms` : '—'}
          </div>
          <div className="cc-metric-foot">Deterministic Python checks</div>
        </article>
        <article className="cc-clay-metric">
          <span className="cc-meta-label">Rejected AI Findings</span>
          <div className="cc-metric-figure num cc-warn-ink">{totalDropped}</div>
          <div className="cc-metric-foot">Caught before reaching final output</div>
        </article>
      </section>

      <div className="cc-overview-split">
        {/* Policy Violation Distribution Chart */}
        <section className="cc-card">
          <div className="cc-card-header">
            <div>
              <h2 className="cc-card-title">Policy Violation Frequency</h2>
              <p className="cc-card-subtitle">
                Verified findings grouped by active policy rule
              </p>
            </div>
          </div>
          <div className="cc-card-body">
            <div className="cc-bar-chart" role="img" aria-label="Policy violation counts">
              {policyRows.map(([policyId, count]) => {
                const widthPct = Math.round((count / maxPolicyHit) * 100)
                const rule = policies.find((p) => p.policy_id === policyId)
                return (
                  <div key={policyId} className="cc-bar-row">
                    <div className="cc-bar-label">
                      <span className="mono">{policyId}</span>
                      <span className="cc-muted">{rule?.title || ''}</span>
                    </div>
                    <div className="cc-bar-track">
                      <div
                        className="cc-bar-fill"
                        style={{ width: `${widthPct}%` }}
                      />
                    </div>
                    <span className="cc-bar-count mono num">{count}</span>
                  </div>
                )
              })}
            </div>
          </div>
        </section>

        {/* Outcome & Severity Breakdown */}
        <section className="cc-card">
          <div className="cc-card-header">
            <div>
              <h2 className="cc-card-title">Audit Outcomes &amp; Severity</h2>
              <p className="cc-card-subtitle">
                Proportion of verified statuses and violation severities
              </p>
            </div>
          </div>
          <div className="cc-card-body">
            <div className="cc-section-label">Outcome Distribution ({totalStatus} runs)</div>
            <div className="cc-stacked-bar">
              {statusCounts.PASS > 0 && (
                <div
                  className="cc-seg-pass"
                  style={{ width: `${(statusCounts.PASS / totalStatus) * 100}%` }}
                  title={`PASS: ${statusCounts.PASS}`}
                />
              )}
              {statusCounts.FAIL > 0 && (
                <div
                  className="cc-seg-fail"
                  style={{ width: `${(statusCounts.FAIL / totalStatus) * 100}%` }}
                  title={`FAIL: ${statusCounts.FAIL}`}
                />
              )}
              {statusCounts.NEEDS_REVIEW > 0 && (
                <div
                  className="cc-seg-warn"
                  style={{
                    width: `${(statusCounts.NEEDS_REVIEW / totalStatus) * 100}%`,
                  }}
                  title={`NEEDS_REVIEW: ${statusCounts.NEEDS_REVIEW}`}
                />
              )}
              {statusCounts.ERROR > 0 && (
                <div
                  className="cc-seg-err"
                  style={{ width: `${(statusCounts.ERROR / totalStatus) * 100}%` }}
                  title={`ERROR: ${statusCounts.ERROR}`}
                />
              )}
            </div>

            <div className="cc-legend-grid">
              <div className="cc-legend-item">
                <span className="cc-swatch cc-seg-pass" />
                <span>PASS: {statusCounts.PASS}</span>
              </div>
              <div className="cc-legend-item">
                <span className="cc-swatch cc-seg-fail" />
                <span>FAIL: {statusCounts.FAIL}</span>
              </div>
              <div className="cc-legend-item">
                <span className="cc-swatch cc-seg-warn" />
                <span>NEEDS_REVIEW: {statusCounts.NEEDS_REVIEW}</span>
              </div>
              <div className="cc-legend-item">
                <span className="cc-swatch cc-seg-err" />
                <span>ERROR: {statusCounts.ERROR}</span>
              </div>
            </div>

            <div className="cc-section-label" style={{ marginTop: 22 }}>
              Verified Severity Breakdown
            </div>
            <dl className="cc-kv-list">
              <div className="cc-kv-row">
                <dt>Critical</dt>
                <dd className="mono num">{severityCounts.critical}</dd>
              </div>
              <div className="cc-kv-row">
                <dt>High</dt>
                <dd className="mono num">{severityCounts.high}</dd>
              </div>
              <div className="cc-kv-row">
                <dt>Medium</dt>
                <dd className="mono num">{severityCounts.medium}</dd>
              </div>
              <div className="cc-kv-row">
                <dt>Low</dt>
                <dd className="mono num">{severityCounts.low}</dd>
              </div>
            </dl>

            {sttLatencies.length > 0 && (
              <p className="cc-muted" style={{ marginTop: 14 }}>
                Avg Audio STT latency: <strong className="mono">{avg(sttLatencies)} ms</strong> ·
                Avg LLM latency: <strong className="mono">{avg(llmLatencies)} ms</strong>
              </p>
            )}
          </div>
        </section>
      </div>
    </div>
  )
}
