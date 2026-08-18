import { useEffect, useState } from 'react'
import { api } from '../lib/api.js'

const PILLAR_KEYS = ['pictures', 'content', 'communication', 'pricing']

function KeywordEditor({ title, hint, value, onChange }) {
  return (
    <div className="field" style={{ marginBottom: 12 }}>
      <label>{title}</label>
      {hint && <span className="small">{hint}</span>}
      <textarea
        value={value.join('\n')}
        onChange={(e) => onChange(e.target.value.split('\n').map((s) => s.trim()).filter(Boolean))}
      />
    </div>
  )
}

export default function SettingsView({ onSaved, onError }) {
  const [state, setState] = useState(null)
  const [draft, setDraft] = useState(null)
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)

  const load = () =>
    api
      .settings()
      .then((data) => {
        setState(data)
        setDraft(JSON.parse(JSON.stringify(data.config)))
      })
      .catch((e) => onError(e.message))

  useEffect(() => {
    load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  if (!draft) return <div className="empty">Loading settings…</div>

  const setPath = (path, value) => {
    const next = JSON.parse(JSON.stringify(draft))
    let node = next
    const parts = path.split('.')
    parts.slice(0, -1).forEach((part) => {
      node[part] = node[part] ?? {}
      node = node[part]
    })
    node[parts[parts.length - 1]] = value
    setDraft(next)
    setSaved(false)
  }

  const weightTotal = PILLAR_KEYS.reduce((sum, key) => sum + Number(draft.scoring.weights[key] || 0), 0)

  const save = async () => {
    setSaving(true)
    try {
      await api.saveSettings(draft)
      setSaved(true)
      await load()
      onSaved?.()
    } catch (e) {
      onError(e.message)
    } finally {
      setSaving(false)
    }
  }

  const reset = async () => {
    try {
      await api.resetSettings()
      await load()
      onSaved?.()
    } catch (e) {
      onError(e.message)
    }
  }

  return (
    <>
      <div className="card">
        <h2>Exclusions — villa / vacation-rental filter</h2>
        <p className="hint">
          On by default. Vacation-rental villas and holiday homes are a different business to the
          properties this audit is built for, so they are filtered out of every run unless you turn this
          off deliberately.
        </p>
        <label className="check" style={{ fontSize: 15, color: 'var(--ink)' }}>
          <input
            type="checkbox"
            checked={draft.exclusions.villa_filter_enabled}
            onChange={(e) => setPath('exclusions.villa_filter_enabled', e.target.checked)}
          />
          <b>Exclude villas, vacation homes and holiday homes</b>
        </label>
        {!draft.exclusions.villa_filter_enabled && (
          <div className="banner error" style={{ borderRadius: 8, marginTop: 10 }}>
            Filter disabled — vacation rentals will be scored alongside hotels and will skew the cluster
            medians.
          </div>
        )}
        <div className="split" style={{ marginTop: 12 }}>
          <KeywordEditor
            title="Excluded name keywords"
            value={draft.exclusions.name_keywords}
            onChange={(value) => setPath('exclusions.name_keywords', value)}
          />
          <KeywordEditor
            title="Excluded Google place types"
            value={draft.exclusions.place_types}
            onChange={(value) => setPath('exclusions.place_types', value)}
          />
        </div>
      </div>

      <div className="card">
        <h2>Scoring weights &amp; thresholds</h2>
        <p className="hint">Weights must total 1.00. Tiers are cut on the acquisition priority score.</p>
        <div className="row">
          {PILLAR_KEYS.map((key) => (
            <div className="field" key={key}>
              <label>{key}</label>
              <input
                type="number"
                step="0.01"
                value={draft.scoring.weights[key]}
                onChange={(e) => setPath(`scoring.weights.${key}`, Number(e.target.value))}
              />
            </div>
          ))}
          <div className="field">
            <label>Total</label>
            <input
              type="text"
              readOnly
              value={weightTotal.toFixed(2)}
              style={{ color: Math.abs(weightTotal - 1) < 0.001 ? 'var(--green)' : 'var(--red)' }}
            />
          </div>
        </div>
        <div className="row" style={{ marginTop: 12 }}>
          {['A', 'B', 'C'].map((tier) => (
            <div className="field" key={tier}>
              <label>Tier {tier} priority ≥</label>
              <input
                type="number"
                value={draft.scoring.tier_thresholds[tier]}
                onChange={(e) => setPath(`scoring.tier_thresholds.${tier}`, Number(e.target.value))}
              />
            </div>
          ))}
          <div className="field">
            <label>Low-signal review floor</label>
            <input
              type="number"
              value={draft.scoring.low_signal.max_reviews}
              onChange={(e) => setPath('scoring.low_signal.max_reviews', Number(e.target.value))}
            />
          </div>
          <div className="field">
            <label>Delta rating threshold</label>
            <input
              type="number"
              step="0.1"
              value={draft.scoring.delta_thresholds.rating}
              onChange={(e) => setPath('scoring.delta_thresholds.rating', Number(e.target.value))}
            />
          </div>
          <div className="field">
            <label>Places cache TTL (days)</label>
            <input
              type="number"
              value={draft.discovery.cache_ttl_days}
              onChange={(e) => setPath('discovery.cache_ttl_days', Number(e.target.value))}
            />
          </div>
        </div>
      </div>

      <div className="card">
        <h2>Complaint keywords (English + Tamil)</h2>
        <p className="hint">
          Scanned against every available review snippet. Tamil script and common transliterations ship by
          default — add the phrases you actually see on your corridors.
        </p>
        <div className="split">
          {Object.entries(draft.complaint_keywords).map(([category, terms]) => (
            <KeywordEditor
              key={category}
              title={category}
              value={terms}
              onChange={(value) => setPath(`complaint_keywords.${category}`, value)}
            />
          ))}
        </div>
        <KeywordEditor
          title="Fraud / scam keywords (drive the FLAG-RISK warning)"
          value={draft.fraud_keywords}
          onChange={(value) => setPath('fraud_keywords', value)}
        />
      </div>

      <div className="card">
        <h2>Demand calendar</h2>
        <p className="hint">
          Ships with a starter Tamil Nadu calendar — verify the dates against the official calendar before
          quoting peak-date pricing to an owner, and edit freely.
        </p>
        <table>
          <thead>
            <tr>
              <th>Name</th>
              <th>Start</th>
              <th>End</th>
              <th>Kind</th>
              <th>Demand</th>
              <th>Region</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {draft.demand_calendar.map((entry, index) => (
              <tr key={index}>
                {['name', 'start', 'end', 'kind', 'demand', 'region'].map((field) => (
                  <td key={field}>
                    <input
                      type="text"
                      style={{ minWidth: field === 'name' ? 200 : 90 }}
                      value={entry[field] || ''}
                      onChange={(e) => {
                        const next = [...draft.demand_calendar]
                        next[index] = { ...entry, [field]: e.target.value }
                        setPath('demand_calendar', next)
                      }}
                    />
                  </td>
                ))}
                <td>
                  <button
                    className="btn small danger"
                    onClick={() =>
                      setPath(
                        'demand_calendar',
                        draft.demand_calendar.filter((_, i) => i !== index),
                      )
                    }
                  >
                    Remove
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <button
          className="btn small secondary"
          style={{ marginTop: 10 }}
          onClick={() =>
            setPath('demand_calendar', [
              ...draft.demand_calendar,
              { name: '', start: '2026-01-01', end: '2026-01-01', kind: 'festival', demand: 'high', region: '' },
            ])
          }
        >
          Add date
        </button>
      </div>

      <div className="card">
        <h2>Report branding</h2>
        <div className="row">
          <div className="field grow">
            <label>Operator name</label>
            <input
              type="text"
              value={draft.report.operator_name}
              onChange={(e) => setPath('report.operator_name', e.target.value)}
            />
          </div>
          <div className="field grow">
            <label>Contact line</label>
            <input
              type="text"
              value={draft.report.operator_contact}
              onChange={(e) => setPath('report.operator_contact', e.target.value)}
            />
          </div>
        </div>
        <div className="field" style={{ marginTop: 10 }}>
          <label>Retainer offer (report page 4)</label>
          <input
            type="text"
            value={draft.report.retainer_offer}
            onChange={(e) => setPath('report.retainer_offer', e.target.value)}
          />
        </div>
      </div>

      <div className="card">
        <h2>Environment &amp; guardrails</h2>
        <div className="kv">
          <p>
            Google API key: <b>{state.environment.google_api_key_configured ? 'configured' : 'not set'}</b> ·
            Meta token: <b>{state.environment.meta_token_configured ? 'configured' : 'not set'}</b> · data
            source: <b>{state.environment.use_fixtures ? 'fixtures (demo)' : 'live Places API'}</b>
          </p>
          <p>
            OTA access: <b>{state.guardrails.ota_bulk_scraping}</b> — manual, one-URL-at-a-time capture only.
            Licensed dataset seam: {state.guardrails.licensed_datasets.note || 'provider registered'}
          </p>
          <p>
            Outbound identity: <span className="mono">{state.environment.user_agent}</span>
          </p>
          <p>
            Overrides file: <span className="mono">{state.overrides_path}</span> · cached API payloads:{' '}
            {Object.entries(state.cache || {})
              .map(([ns, count]) => `${ns}: ${count}`)
              .join(' · ') || 'empty'}
          </p>
        </div>
      </div>

      <div className="card">
        <button className="btn" onClick={save} disabled={saving || Math.abs(weightTotal - 1) > 0.001}>
          {saving ? 'Saving…' : 'Save settings'}
        </button>{' '}
        <button className="btn secondary" onClick={reset}>
          Reset to defaults
        </button>
        {saved && <span className="small" style={{ marginLeft: 12, color: 'var(--green)' }}>Saved.</span>}
        {Math.abs(weightTotal - 1) > 0.001 && (
          <span className="small" style={{ marginLeft: 12, color: 'var(--red)' }}>
            Weights must total 1.00 before saving.
          </span>
        )}
      </div>
    </>
  )
}
