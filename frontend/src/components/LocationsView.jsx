import { useEffect, useState } from 'react'
import { api } from '../lib/api.js'

export default function LocationsView({ onOpenRun, onError }) {
  const [locations, setLocations] = useState([])
  const [form, setForm] = useState({ label: '', query: '', lat: '', lng: '', radius_m: '', notes: '' })
  const [batch, setBatch] = useState('')
  const [busy, setBusy] = useState(false)

  const refresh = () => api.listLocations().then(setLocations).catch((e) => onError(e.message))
  useEffect(() => {
    refresh()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const update = (key) => (event) => setForm({ ...form, [key]: event.target.value })

  const add = async (event) => {
    event.preventDefault()
    try {
      await api.createLocation({
        label: form.label.trim(),
        query: form.query.trim() || form.label.trim(),
        lat: form.lat ? Number(form.lat) : null,
        lng: form.lng ? Number(form.lng) : null,
        radius_m: form.radius_m ? Number(form.radius_m) : null,
        notes: form.notes || null,
      })
      setForm({ label: '', query: '', lat: '', lng: '', radius_m: '', notes: '' })
      refresh()
    } catch (e) {
      onError(e.message)
    }
  }

  const runOne = async (id) => {
    try {
      const response = await api.runLocation(id)
      onOpenRun(response.run_id)
    } catch (e) {
      onError(e.message)
    }
  }

  const runAll = async () => {
    setBusy(true)
    try {
      const response = await api.runAllLocations()
      if (response.queued?.length) onOpenRun(response.queued[0])
    } catch (e) {
      onError(e.message)
    } finally {
      setBusy(false)
    }
  }

  const queueBatch = async () => {
    const rows = batch
      .split('\n')
      .map((line) => line.trim())
      .filter(Boolean)
    if (!rows.length) return
    setBusy(true)
    try {
      const runs = await api.startBatch(
        rows.map((query) => ({ query, mode: 'location', save_location: true })),
      )
      setBatch('')
      if (runs.length) onOpenRun(runs[0].id)
      refresh()
    } catch (e) {
      onError(e.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <div className="card">
        <h2>Saved locations</h2>
        <p className="hint">
          Recurring corridors, re-runnable with one click. Runs are queued and executed one at a time so
          API rate limits are respected.
        </p>
        {!locations.length && <div className="empty">No saved locations yet.</div>}
        {!!locations.length && (
          <table>
            <thead>
              <tr>
                <th>Label</th>
                <th>Query</th>
                <th className="num">Runs</th>
                <th>Last run</th>
                <th className="num">Scored</th>
                <th className="num">Tier A</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {locations.map((location) => (
                <tr key={location.id}>
                  <td>
                    <b>{location.label}</b>
                    {location.notes && <div className="small">{location.notes}</div>}
                  </td>
                  <td className="small">{location.query}</td>
                  <td className="num">{location.run_count}</td>
                  <td className="small">
                    {location.last_run_at ? new Date(location.last_run_at).toLocaleString() : '—'}
                  </td>
                  <td className="num">{location.last_run?.stats?.qualified ?? '—'}</td>
                  <td className="num">{location.last_run?.stats?.tiers?.A ?? '—'}</td>
                  <td>
                    <button className="btn small" onClick={() => runOne(location.id)}>
                      Re-run
                    </button>{' '}
                    {location.last_run && (
                      <button className="btn small secondary" onClick={() => onOpenRun(location.last_run.id)}>
                        Open last
                      </button>
                    )}{' '}
                    <button
                      className="btn small danger"
                      onClick={async () => {
                        await api.deleteLocation(location.id)
                        refresh()
                      }}
                    >
                      Delete
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {!!locations.length && (
          <button className="btn" style={{ marginTop: 14 }} onClick={runAll} disabled={busy}>
            Run every saved location (weekly batch)
          </button>
        )}
      </div>

      <div className="split">
        <form className="card" onSubmit={add}>
          <h2>Add a location</h2>
          <div className="field">
            <label>Label</label>
            <input type="text" value={form.label} onChange={update('label')} placeholder="ECR Chennai" />
          </div>
          <div className="field" style={{ marginTop: 8 }}>
            <label>Search query</label>
            <input type="text" value={form.query} onChange={update('query')} placeholder="ECR Chennai" />
          </div>
          <div className="row" style={{ marginTop: 8 }}>
            <div className="field">
              <label>Lat</label>
              <input type="text" value={form.lat} onChange={update('lat')} />
            </div>
            <div className="field">
              <label>Lng</label>
              <input type="text" value={form.lng} onChange={update('lng')} />
            </div>
            <div className="field">
              <label>Radius (m)</label>
              <input type="number" value={form.radius_m} onChange={update('radius_m')} />
            </div>
          </div>
          <div className="field" style={{ marginTop: 8 }}>
            <label>Notes</label>
            <input type="text" value={form.notes} onChange={update('notes')} />
          </div>
          <button className="btn" style={{ marginTop: 12 }} disabled={!form.label.trim()}>
            Save location
          </button>
        </form>

        <div className="card">
          <h2>Batch queue</h2>
          <p className="hint">
            One location per line. They run sequentially — the weekly one-new-pincode cadence.
          </p>
          <textarea
            value={batch}
            onChange={(e) => setBatch(e.target.value)}
            placeholder={'ECR Chennai\nMadurai Temple District\n600041'}
          />
          <button className="btn" style={{ marginTop: 12 }} onClick={queueBatch} disabled={busy || !batch.trim()}>
            Queue batch
          </button>
          <p className="small" style={{ marginTop: 12 }}>
            Prefer cron? The same pipeline runs headless:
            <br />
            <span className="mono">30 6 * * 1 cd /path/to/backend &amp;&amp; ../.venv/bin/python -m app.cli weekly</span>
          </p>
        </div>
      </div>
    </>
  )
}
