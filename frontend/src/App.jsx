import { useCallback, useEffect, useState } from 'react'
import './App.css'
import { AnalyticsView } from './components/AnalyticsView'
import { AuditWorkspace } from './components/AuditWorkspace'
import {
  AnalyticsIcon,
  OverviewGridIcon,
  PolicyIcon,
  SettingsIcon,
  ShieldIcon,
} from './components/Icons'
import { OverviewView } from './components/OverviewView'
import { PoliciesView } from './components/PoliciesView'
import { SettingsView } from './components/SettingsView'

const VIEW_META = {
  overview: {
    title: 'Safety Overview',
    desc: 'Operational summary of audited voice agent conversations and system readiness.',
  },
  audits: {
    title: 'Audit Workspace',
    desc: 'Submit transcripts or audio recordings for policy analysis and deterministic invariant verification.',
  },
  policies: {
    title: 'Policy Governance',
    desc: 'Inspect active safety and compliance rules enforced during audit verification.',
  },
  analytics: {
    title: 'Safety Analytics',
    desc: 'Violation distribution, invariant rejection telemetry, and pipeline stage latency.',
  },
  settings: {
    title: 'System & Invariants',
    desc: 'Runtime configuration, upload security boundaries, and deterministic verification guarantees.',
  },
}

function App() {
  const [activeView, setActiveView] = useState('audits')
  const [health, setHealth] = useState(null)
  const [policies, setPolicies] = useState([])
  const [history, setHistory] = useState([])
  const [statusFilter, setStatusFilter] = useState('')
  const [selectedRecord, setSelectedRecord] = useState(null)

  const refreshHistory = useCallback(async (filterValue = statusFilter) => {
    try {
      const params = new URLSearchParams({ limit: '200' })
      if (filterValue) {
        params.set('status', filterValue)
      }
      const resp = await fetch(`/api/audits?${params.toString()}`)
      if (resp.ok) {
        setHistory(await resp.json())
      }
    } catch {
      // Keep current history if backend is temporarily unreachable
    }
  }, [statusFilter])

  const refreshAll = useCallback(async () => {
    try {
      const params = new URLSearchParams({ limit: '200' })
      if (statusFilter) {
        params.set('status', statusFilter)
      }
      const [hResp, pResp, aResp] = await Promise.all([
        fetch('/api/health'),
        fetch('/api/policies'),
        fetch(`/api/audits?${params.toString()}`),
      ])
      if (hResp.ok) {
        setHealth(await hResp.json())
      } else {
        setHealth({ status: 'degraded', llm_configured: false })
      }
      if (pResp.ok) {
        setPolicies(await pResp.json())
      }
      if (aResp.ok) {
        setHistory(await aResp.json())
      }
    } catch {
      setHealth({ status: 'unreachable', llm_configured: false })
    }
  }, [statusFilter])

  useEffect(() => {
    let cancelled = false

    async function loadInitialData() {
      try {
        const [hResp, pResp, aResp] = await Promise.all([
          fetch('/api/health'),
          fetch('/api/policies'),
          fetch('/api/audits?limit=200'),
        ])
        if (cancelled) return
        if (hResp.ok) {
          setHealth(await hResp.json())
        } else {
          setHealth({ status: 'degraded', llm_configured: false })
        }
        if (pResp.ok) {
          setPolicies(await pResp.json())
        }
        if (aResp.ok) {
          setHistory(await aResp.json())
        }
      } catch {
        if (!cancelled) {
          setHealth({ status: 'unreachable', llm_configured: false })
        }
      }
    }

    loadInitialData()
    return () => {
      cancelled = true
    }
  }, [])

  function handleStatusFilterChange(nextFilter) {
    setStatusFilter(nextFilter)
    refreshHistory(nextFilter)
  }

  async function handleAuditCompleted(record) {
    setSelectedRecord(record)
    await refreshHistory(statusFilter)
  }

  function handleOpenAudit(record) {
    setSelectedRecord(record)
    setActiveView('audits')
  }

  const isHealthy = health?.status === 'ok' && health?.llm_configured
  const meta = VIEW_META[activeView]

  return (
    <div className="cc-shell">
      <aside className="cc-rail">
        <div>
          <div className="cc-rail-brand">
            <div className="cc-logo-pedestal">
              <img src="/logo.png" alt="Audivex logo" className="cc-logo-img" />
            </div>
            <div>
              <h1 className="cc-brand-title">Audivex</h1>
              <p className="cc-brand-tag">AI Safety &amp; Audit</p>
            </div>
          </div>

          <nav className="cc-nav" aria-label="Primary navigation">
            <button
              type="button"
              className={`cc-nav-btn ${activeView === 'overview' ? 'active' : ''}`}
              onClick={() => setActiveView('overview')}
            >
              <span className="cc-nav-btn-left">
                <OverviewGridIcon size={17} className="cc-nav-icon" />
                <span>Overview</span>
              </span>
            </button>

            <button
              type="button"
              className={`cc-nav-btn ${activeView === 'audits' ? 'active' : ''}`}
              onClick={() => setActiveView('audits')}
            >
              <span className="cc-nav-btn-left">
                <ShieldIcon size={17} className="cc-nav-icon" />
                <span>Audits</span>
              </span>
              <span className="cc-nav-count mono">{history.length}</span>
            </button>

            <button
              type="button"
              className={`cc-nav-btn ${activeView === 'policies' ? 'active' : ''}`}
              onClick={() => setActiveView('policies')}
            >
              <span className="cc-nav-btn-left">
                <PolicyIcon size={17} className="cc-nav-icon" />
                <span>Policies</span>
              </span>
              <span className="cc-nav-count mono">{policies.length}</span>
            </button>

            <button
              type="button"
              className={`cc-nav-btn ${activeView === 'analytics' ? 'active' : ''}`}
              onClick={() => setActiveView('analytics')}
            >
              <span className="cc-nav-btn-left">
                <AnalyticsIcon size={17} className="cc-nav-icon" />
                <span>Analytics</span>
              </span>
            </button>

            <button
              type="button"
              className={`cc-nav-btn ${activeView === 'settings' ? 'active' : ''}`}
              onClick={() => setActiveView('settings')}
            >
              <span className="cc-nav-btn-left">
                <SettingsIcon size={17} className="cc-nav-icon" />
                <span>Settings</span>
              </span>
            </button>
          </nav>
        </div>

        <div className="cc-rail-foot">
          <div className="cc-health-line">
            <span className={`cc-dot ${isHealthy ? 'ok' : health ? 'down' : ''}`} />
            <span>
              {isHealthy
                ? 'Pipeline Ready'
                : health
                ? 'Service Degraded'
                : 'Connecting...'}
            </span>
          </div>
          <div className="mono">
            {health ? `${health.llm_model || 'n/a'} · ${health.storage_backend || 'n/a'}` : 'Awaiting health check'}
          </div>
        </div>
      </aside>

      <main className="cc-main">
        <header className="cc-topbar">
          <div>
            <h2 className="cc-page-title">{meta.title}</h2>
            <p className="cc-page-desc">{meta.desc}</p>
          </div>
          <button
            type="button"
            className="cc-btn-ghost"
            onClick={refreshAll}
          >
            Sync Backend
          </button>
        </header>

        {activeView === 'overview' && (
          <OverviewView
            history={history}
            health={health}
            policies={policies}
            onOpenAudit={handleOpenAudit}
            onNavigate={setActiveView}
          />
        )}

        {activeView === 'audits' && (
          <AuditWorkspace
            history={history}
            statusFilter={statusFilter}
            onStatusFilterChange={handleStatusFilterChange}
            onRefreshHistory={() => refreshHistory(statusFilter)}
            selectedRecord={selectedRecord}
            onSelectRecord={setSelectedRecord}
            onAuditCompleted={handleAuditCompleted}
          />
        )}

        {activeView === 'policies' && (
          <PoliciesView policies={policies} history={history} />
        )}

        {activeView === 'analytics' && (
          <AnalyticsView history={history} policies={policies} />
        )}

        {activeView === 'settings' && (
          <SettingsView health={health} policiesCount={policies.length} />
        )}
      </main>
    </div>
  )
}

export default App
