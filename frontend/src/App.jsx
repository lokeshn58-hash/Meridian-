import { useEffect, useState } from 'react'
import { api } from './lib/api.js'
import AuditView from './components/AuditView.jsx'
import LocationsView from './components/LocationsView.jsx'
import SettingsView from './components/SettingsView.jsx'

const TABS = [
  ['audit', 'Run audit'],
  ['locations', 'Saved locations'],
  ['settings', 'Settings'],
]

export default function App() {
  const [tab, setTab] = useState('audit')
  const [health, setHealth] = useState(null)
  const [error, setError] = useState(null)
  const [activeRunId, setActiveRunId] = useState(null)

  const refreshHealth = () => api.health().then(setHealth).catch((e) => setError(e.message))
  useEffect(() => {
    refreshHealth()
  }, [])

  const openRun = (runId) => {
    setActiveRunId(runId)
    setTab('audit')
  }

  return (
    <>
      <header className="topbar">
        <div>
          <h1>PropertyAudit</h1>
          <div className="sub">Hospitality revenue &amp; visibility audits · single-operator tool</div>
        </div>
        <nav>
          {TABS.map(([key, label]) => (
            <button key={key} className={tab === key ? 'active' : ''} onClick={() => setTab(key)}>
              {label}
            </button>
          ))}
        </nav>
      </header>

      {error && <div className="banner error">{error}</div>}
      {health && health.data_source === 'fixtures' && (
        <div className="banner">
          Running on <b>synthetic fixture data</b> — every figure below is demo data, not a real market.
          Set PROPERTYAUDIT_GOOGLE_MAPS_API_KEY and unset PROPERTYAUDIT_USE_FIXTURES for live runs.
        </div>
      )}
      {health && !health.google_api_key_configured && health.data_source !== 'fixtures' && (
        <div className="banner">
          No Google Maps API key configured — add PROPERTYAUDIT_GOOGLE_MAPS_API_KEY to <code>.env</code>,
          or tick “use demo data” below to try the pipeline on fixtures.
        </div>
      )}
      {health && !health.villa_filter_enabled && (
        <div className="banner">
          <b>Villa / vacation-rental exclusion filter is OFF.</b> Vacation rentals will appear in results.
          Re-enable it under Settings → Exclusions.
        </div>
      )}

      <main>
        {tab === 'audit' && (
          <AuditView
            health={health}
            activeRunId={activeRunId}
            setActiveRunId={setActiveRunId}
            onError={setError}
          />
        )}
        {tab === 'locations' && <LocationsView onOpenRun={openRun} onError={setError} />}
        {tab === 'settings' && <SettingsView onSaved={refreshHealth} onError={setError} />}
      </main>
    </>
  )
}
