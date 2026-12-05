import { useState } from 'react'
import { PolicyIcon } from './Icons'
import { SeverityBadge, StatusBadge } from './StatusBadge'

export function PoliciesView({ policies, history }) {
  const [search, setSearch] = useState('')
  const [severityFilter, setSeverityFilter] = useState('')

  const hitCounts = new Map()
  for (const record of history) {
    for (const v of record.report?.violations ?? []) {
      hitCounts.set(v.policy_id, (hitCounts.get(v.policy_id) ?? 0) + 1)
    }
  }

  const filtered = policies.filter((rule) => {
    if (severityFilter && rule.default_severity !== severityFilter) {
      return false
    }
    if (search.trim()) {
      const q = search.trim().toLowerCase()
      return (
        rule.policy_id.toLowerCase().includes(q) ||
        rule.title.toLowerCase().includes(q) ||
        rule.category.toLowerCase().includes(q) ||
        rule.description.toLowerCase().includes(q)
      )
    }
    return true
  })

  return (
    <div className="cc-view-stack">
      <section className="cc-card">
        <div className="cc-card-header">
          <div className="cc-report-title-group">
            <div className="cc-clay-emblem-sm">
              <PolicyIcon size={18} />
            </div>
            <div>
              <h2 className="cc-card-title">Safety &amp; Compliance Policy Registry</h2>
              <p className="cc-card-subtitle">
                Active deterministic rules enforced by PolicyRegistry and verified on
                every audit
              </p>
            </div>
          </div>

          <div className="cc-actions-row">
            <input
              type="text"
              className="cc-input cc-search-input"
              placeholder="Filter policies..."
              aria-label="Filter policies"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <select
              aria-label="Filter by severity"
              className="cc-select"
              value={severityFilter}
              onChange={(e) => setSeverityFilter(e.target.value)}
            >
              <option value="">All severities</option>
              <option value="critical">Critical</option>
              <option value="high">High</option>
              <option value="medium">Medium</option>
              <option value="low">Low</option>
            </select>
          </div>
        </div>

        <div className="cc-card-body">
          {filtered.length === 0 ? (
            <p className="cc-muted">No policies match the current filter.</p>
          ) : (
            <div className="cc-policy-grid">
              {filtered.map((rule) => {
                const hits = hitCounts.get(rule.policy_id) ?? 0
                return (
                  <article key={rule.policy_id} className="cc-policy-card">
                    <div className="cc-policy-top">
                      <span className="mono cc-policy-code">{rule.policy_id}</span>
                      <div className="cc-actions-row">
                        <SeverityBadge severity={rule.default_severity} />
                        <StatusBadge status={rule.enabled ? 'PASS' : 'ERROR'} />
                      </div>
                    </div>
                    <h3 className="cc-policy-title">{rule.title}</h3>
                    <p className="cc-policy-desc">{rule.description}</p>
                    <div className="cc-policy-foot">
                      <span className="mono">category: {rule.category}</span>
                      <span className="mono num">observed hits: {hits}</span>
                    </div>
                  </article>
                )
              })}
            </div>
          )}
        </div>
      </section>
    </div>
  )
}
