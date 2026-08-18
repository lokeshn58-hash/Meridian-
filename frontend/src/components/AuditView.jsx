import { useCallback, useEffect, useRef, useState } from 'react'
import { api, rupees, tierColour } from '../lib/api.js'
import PropertyDrawer from './PropertyDrawer.jsx'

const PILLARS = [
  ['pictures', 'Pic'],
  ['content', 'Con'],
  ['communication', 'Comm'],
  ['pricing', 'Price'],
]

function RunForm({ health, onStarted, onError }) {
  const [query, setQuery] = useState('')
  const [label, setLabel] = useState('')
  const [mode, setMode] = useState('location')
  const [radius, setRadius] = useState('')
  const [lat, setLat] = useState('')
  const [lng, setLng] = useState('')
  const [includeMeta, setIncludeMeta] = useState(false)
  const [saveLocation, setSaveLocation] = useState(true)
  const [useFixtures, setUseFixtures] = useState(false)
  const [busy, setBusy] = useState(false)

  const submit = async (event) => {
    event.preventDefault()
    if (!query.trim()) return
    setBusy(true)
    try {
      const run = await api.startRun({
        query: query.trim(),
        label: label.trim() || null,
        mode,
        lat: lat ? Number(lat) : null,
        lng: lng ? Number(lng) : null,
        radius_m: radius ? Number(radius) : null,
        include_meta: includeMeta,
        save_location: saveLocation && mode === 'location',
        use_fixtures: useFixtures || null,
      })
      onStarted(run.id)
    } catch (e) {
      onError(e.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="card" onSubmit={submit}>
      <h2>Run an audit</h2>
      <p className="hint">
        One input: a city, corridor or pincode (e.g. “ECR Chennai”, “Madurai Temple District”, “600041”).
        Switch to single-property mode to audit one hotel by name or Google Maps URL — it is still scored
        against the cluster around it.
      </p>
      <div className="row">
        <div className="field grow">
          <label>Location or property</label>
          <input
            type="text"
            value={query}
            placeholder={mode === 'location' ? 'ECR Chennai' : 'Hotel name or Google Maps URL'}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        <div className="field">
          <label>Mode</label>
          <select value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="location">Location sweep</option>
            <option value="property">Single property</option>
          </select>
        </div>
        <div className="field">
          <label>Label (optional)</label>
          <input type="text" value={label} onChange={(e) => setLabel(e.target.value)} placeholder="ECR Chennai" />
        </div>
        <button className="btn" disabled={busy || !query.trim()}>
          {busy ? 'Starting…' : 'Run audit'}
        </button>
      </div>
      <div className="row" style={{ marginTop: 12 }}>
        <div className="field">
          <label>Lat (optional)</label>
          <input type="text" value={lat} onChange={(e) => setLat(e.target.value)} placeholder="12.80" />
        </div>
        <div className="field">
          <label>Lng (optional)</label>
          <input type="text" value={lng} onChange={(e) => setLng(e.target.value)} placeholder="80.24" />
        </div>
        <div className="field">
          <label>Radius (m)</label>
          <input type="number" value={radius} onChange={(e) => setRadius(e.target.value)} placeholder="8000" />
        </div>
        <label className="check">
          <input type="checkbox" checked={includeMeta} onChange={(e) => setIncludeMeta(e.target.checked)} />
          Include public Meta check
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={saveLocation}
            disabled={mode !== 'location'}
            onChange={(e) => setSaveLocation(e.target.checked)}
          />
          Save for weekly re-runs
        </label>
        {health && !health.google_api_key_configured && (
          <label className="check">
            <input type="checkbox" checked={useFixtures} onChange={(e) => setUseFixtures(e.target.checked)} />
            Use demo data
          </label>
        )}
      </div>
    </form>
  )
}

function Progress({ run, events, onCancel }) {
  const logRef = useRef(null)
  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight
  }, [events.length])
  if (!run) return null
  const pct = Math.round((run.progress || 0) * 100)
  return (
    <div className="card">
      <h2>
        Run #{run.id} · {run.label}
      </h2>
      <div className="phase">
        <span>
          <b>{run.phase}</b> — {run.message}
        </span>
        <span>
          {pct}%
          {run.status === 'running' && (
            <button className="btn small secondary" style={{ marginLeft: 10 }} onClick={onCancel}>
              Cancel
            </button>
          )}
        </span>
      </div>
      <div className="progress">
        <div style={{ width: `${pct}%` }} />
      </div>
      {run.error && <p className="small" style={{ color: 'var(--red)' }}>{run.error}</p>}
      <div className="log" ref={logRef}>
        {events.map((event) => (
          <div key={event.id} className={event.level}>
            [{new Date(event.ts).toLocaleTimeString()}] {event.phase ? `${event.phase}: ` : ''}
            {event.message}
          </div>
        ))}
        {!events.length && <div>waiting for the first event…</div>}
      </div>
    </div>
  )
}

function ClusterPanel({ cluster, run }) {
  if (!cluster || cluster.empty) return null
  const medians = cluster.medians || {}
  const delta = cluster.delta || {}
  return (
    <div className="card">
      <h2>Cluster intelligence — {cluster.label}</h2>
      <div className="tiles">
        <div className="tile">
          <div className="label">Properties scored</div>
          <div className="value">{cluster.properties_scored}</div>
        </div>
        <div className="tile">
          <div className="label">Median rating</div>
          <div className="value">{medians.rating ?? '—'}★</div>
        </div>
        <div className="tile">
          <div className="label">Median reviews</div>
          <div className="value">{medians.review_count ?? '—'}</div>
        </div>
        <div className="tile">
          <div className="label">Median photos</div>
          <div className="value">{medians.photo_count ?? '—'}</div>
        </div>
        <div className="tile">
          <div className="label">Median rate</div>
          <div className="value">{medians.adr ? rupees(medians.adr) : 'not captured'}</div>
        </div>
        <div className="tile">
          <div className="label">Monthly value at risk</div>
          <div className="value">{rupees(cluster.total_monthly_value_lost_low)}</div>
        </div>
      </div>
      <div className="split" style={{ marginTop: 16 }}>
        <div className="kv">
          <p>
            <b>Local benchmark:</b> {cluster.benchmark_property?.name} — score{' '}
            {cluster.benchmark_property?.quality_score}/100, {cluster.benchmark_property?.rating}★ from{' '}
            {cluster.benchmark_property?.reviews} reviews. This is what “good” looks like on this corridor.
          </p>
          <p>
            <b>Common gaps:</b>{' '}
            {(cluster.common_gaps || []).map((gap) => `${gap.pillar} ${gap.mean_score}`).join(' · ')}
          </p>
          <p>
            <b>Complaint themes:</b>{' '}
            {Object.entries(cluster.complaint_themes || {})
              .map(([theme, count]) => `${theme} (${count})`)
              .join(' · ') || 'none detected'}
          </p>
          {!!(cluster.excluded || []).length && (
            <p>
              <b>Excluded by filter:</b>{' '}
              {cluster.excluded.map((item) => `${item.name} — ${item.reason}`).join(' · ')}
            </p>
          )}
        </div>
        <div className="kv">
          <b>Since the previous run</b>
          {delta.first_run !== false ? (
            <p>{delta.note || 'First run for this location.'}</p>
          ) : (
            <ul style={{ paddingLeft: 18, margin: '6px 0' }}>
              <li>New properties: {(delta.new_properties || []).join(', ') || 'none'}</li>
              <li>
                Tier changes:{' '}
                {(delta.tier_changes || []).map((c) => `${c.name} ${c.from}→${c.to}`).join(', ') || 'none'}
              </li>
              <li>
                Rating moves:{' '}
                {(delta.rating_changes || [])
                  .map((c) => `${c.name} ${c.from}→${c.to} (${c.change > 0 ? '+' : ''}${c.change})`)
                  .join(', ') || 'none'}
              </li>
              <li>
                Review jumps:{' '}
                {(delta.review_jumps || [])
                  .map((c) => `${c.name} ${c.from}→${c.to} (${c.change_pct}%)`)
                  .join(', ') || 'none'}
              </li>
              <li>Disappeared: {(delta.disappeared_properties || []).join(', ') || 'none'}</li>
            </ul>
          )}
          <div style={{ marginTop: 10 }}>
            <a className="btn small secondary" href={api.csvUrl(run.id)}>
              Download ranked CSV
            </a>{' '}
            <a className="btn small secondary" href={api.clusterPdfUrl(run.id)}>
              Cluster summary PDF
            </a>
          </div>
        </div>
      </div>
    </div>
  )
}

export default function AuditView({ health, activeRunId, setActiveRunId, onError }) {
  const [run, setRun] = useState(null)
  const [events, setEvents] = useState([])
  const [results, setResults] = useState([])
  const [cluster, setCluster] = useState(null)
  const [recent, setRecent] = useState([])
  const [selected, setSelected] = useState(null)
  const [rescoring, setRescoring] = useState(false)

  const loadRecent = useCallback(() => {
    api.listRuns(12).then(setRecent).catch(() => {})
  }, [])

  const loadResults = useCallback(
    async (runId) => {
      try {
        const [rows, clusterData] = await Promise.all([api.runResults(runId), api.runCluster(runId)])
        setResults(rows)
        setCluster(clusterData)
      } catch (e) {
        onError(e.message)
      }
    },
    [onError],
  )

  useEffect(() => {
    loadRecent()
  }, [loadRecent])

  useEffect(() => {
    if (!activeRunId) return undefined
    setEvents([])
    setResults([])
    setCluster(null)
    let stop = false
    let lastEventId = 0

    const tick = async () => {
      if (stop) return
      try {
        const current = await api.getRun(activeRunId)
        setRun(current)
        const newEvents = await api.runEvents(activeRunId, lastEventId)
        if (newEvents.length) {
          lastEventId = newEvents[newEvents.length - 1].id
          setEvents((prev) => [...prev, ...newEvents])
        }
        if (['complete', 'failed', 'cancelled'].includes(current.status)) {
          stop = true
          loadRecent()
          if (current.status === 'complete') loadResults(activeRunId)
          return
        }
      } catch (e) {
        onError(e.message)
        stop = true
        return
      }
      setTimeout(tick, 1200)
    }
    tick()
    return () => {
      stop = true
    }
  }, [activeRunId, loadRecent, loadResults, onError])

  const rescore = async () => {
    setRescoring(true)
    try {
      await api.rescore(run.id)
      await loadResults(run.id)
    } catch (e) {
      onError(e.message)
    } finally {
      setRescoring(false)
    }
  }

  return (
    <>
      <RunForm health={health} onStarted={setActiveRunId} onError={onError} />
      <Progress
        run={run}
        events={events}
        onCancel={async () => {
          try {
            await api.cancelRun(run.id)
          } catch (e) {
            onError(e.message)
          }
        }}
      />

      {!!results.length && (
        <div className="card">
          <h2>
            Ranked prospects — {results.length} properties
            <button className="btn small secondary" style={{ float: 'right' }} onClick={rescore} disabled={rescoring}>
              {rescoring ? 'Re-scoring…' : 'Re-score from stored evidence'}
            </button>
          </h2>
          <p className="hint">
            Priority is the acquisition score: lower pillar performance on higher review volume ranks
            higher. A well-run property scores high on quality and therefore low on priority — Tier C/D is
            an upsell conversation, not an audit target.
          </p>
          <table>
            <thead>
              <tr>
                <th>#</th>
                <th>Tier</th>
                <th className="num">Priority</th>
                <th className="num">Quality</th>
                <th>Property</th>
                <th className="num">Rating</th>
                <th className="num">Reviews</th>
                {PILLARS.map(([key, short]) => (
                  <th key={key} className="num">
                    {short}
                  </th>
                ))}
                <th className="num">Value at risk</th>
                <th>Top finding</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {results.map((row, index) => (
                <tr key={row.property_id} className="clickable" onClick={() => setSelected(row)}>
                  <td>{index + 1}</td>
                  <td>
                    <span className={`badge ${tierColour(row.tier)}`}>
                      {row.tier === 'FLAG' ? 'FLAG' : row.tier}
                    </span>
                  </td>
                  <td className="num">{row.priority_score?.toFixed(1)}</td>
                  <td className="num">{row.quality_score?.toFixed(1)}</td>
                  <td>
                    <b>{row.name}</b>
                    <div className="small">{row.address}</div>
                  </td>
                  <td className="num">{row.rating ?? '—'}</td>
                  <td className="num">{row.reviews ?? 0}</td>
                  {PILLARS.map(([key]) => (
                    <td key={key} className="num">
                      {row.pillars[key]?.toFixed(0)}
                    </td>
                  ))}
                  <td className="num">{rupees(row.monthly_value_lost_low)}</td>
                  <td className="small">{row.top_finding}</td>
                  <td>
                    <a
                      className="btn small secondary"
                      href={api.reportUrl(run.id, row.property_id)}
                      onClick={(e) => e.stopPropagation()}
                    >
                      PDF
                    </a>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <ClusterPanel cluster={cluster} run={run} />

      <div className="card">
        <h2>Recent runs</h2>
        {!recent.length && <div className="empty">No runs yet.</div>}
        {!!recent.length && (
          <table>
            <thead>
              <tr>
                <th>#</th>
                <th>Label</th>
                <th>Status</th>
                <th className="num">Scored</th>
                <th className="num">Tier A</th>
                <th>Started</th>
                <th>Trigger</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {recent.map((item) => (
                <tr key={item.id}>
                  <td>{item.id}</td>
                  <td>{item.label}</td>
                  <td>{item.status}</td>
                  <td className="num">{item.stats?.qualified ?? '—'}</td>
                  <td className="num">{item.stats?.tiers?.A ?? '—'}</td>
                  <td className="small">{new Date(item.created_at).toLocaleString()}</td>
                  <td className="small">{item.trigger}</td>
                  <td>
                    <button className="btn small secondary" onClick={() => setActiveRunId(item.id)}>
                      Open
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {selected && (
        <PropertyDrawer
          runId={run.id}
          propertyId={selected.property_id}
          onClose={() => setSelected(null)}
          onCaptured={() => loadResults(run.id)}
          onError={onError}
        />
      )}
    </>
  )
}
