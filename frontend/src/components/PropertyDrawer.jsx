import { useEffect, useState } from 'react'
import { api, rupees, tierColour } from '../lib/api.js'

const PILLAR_ORDER = ['pictures', 'content', 'communication', 'pricing']

function checkpointClass(checkpoint) {
  if (!checkpoint.assessed) return 'none'
  const ratio = checkpoint.max_points ? checkpoint.points / checkpoint.max_points : 0
  if (ratio >= 0.7) return 'good'
  if (ratio >= 0.45) return 'mid'
  return 'bad'
}

function OtaCapture({ propertyId, onCaptured, onError }) {
  const [listings, setListings] = useState([])
  const [policy, setPolicy] = useState(null)
  const [form, setForm] = useState({
    url: '', html: '', weekday_rate: '', weekend_rate: '', festival_rate: '',
    festival_note: '', room_count: '', notes: '',
  })
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState(null)

  const refresh = () => api.otaListings(propertyId).then(setListings).catch(() => {})
  useEffect(() => {
    refresh()
    api.otaPolicy().then(setPolicy).catch(() => {})
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [propertyId])

  const update = (key) => (event) => setForm({ ...form, [key]: event.target.value })

  const submit = async (event) => {
    event.preventDefault()
    setBusy(true)
    setResult(null)
    try {
      const payload = {
        property_id: propertyId,
        url: form.url.trim(),
        html: form.html.trim() || null,
        weekday_rate: form.weekday_rate ? Number(form.weekday_rate) : null,
        weekend_rate: form.weekend_rate ? Number(form.weekend_rate) : null,
        festival_rate: form.festival_rate ? Number(form.festival_rate) : null,
        festival_note: form.festival_note || null,
        room_count: form.room_count ? Number(form.room_count) : null,
        notes: form.notes || null,
      }
      const response = await api.otaCapture(payload)
      setResult(response)
      setForm({ ...form, url: '', html: '' })
      refresh()
      onCaptured?.()
    } catch (e) {
      onError(e.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="card">
      <h2>OTA capture (manual, one listing at a time)</h2>
      <div className="guardrail">
        <b>Why this is manual.</b> {policy?.explanation}
        {policy && (
          <div style={{ marginTop: 6 }}>
            One request per pasted URL · minimum {policy.per_domain_min_seconds}s between requests per
            domain · hard ceiling of {policy.hourly_cap_per_domain} per domain per hour · identified as{' '}
            <span className="mono">{policy.user_agent}</span>. Pasting page source instead makes no
            request at all.
          </div>
        )}
      </div>
      <form onSubmit={submit}>
        <div className="row">
          <div className="field grow">
            <label>Listing URL</label>
            <input type="text" value={form.url} onChange={update('url')} placeholder="https://www.booking.com/hotel/in/…" />
          </div>
          <div className="field">
            <label>Weekday rate</label>
            <input type="number" value={form.weekday_rate} onChange={update('weekday_rate')} placeholder="2600" />
          </div>
          <div className="field">
            <label>Weekend rate</label>
            <input type="number" value={form.weekend_rate} onChange={update('weekend_rate')} placeholder="2600" />
          </div>
          <div className="field">
            <label>Peak-date rate</label>
            <input type="number" value={form.festival_rate} onChange={update('festival_rate')} placeholder="3100" />
          </div>
          <div className="field">
            <label>Rooms (if known)</label>
            <input type="number" value={form.room_count} onChange={update('room_count')} placeholder="22" />
          </div>
        </div>
        <div className="row" style={{ marginTop: 10 }}>
          <div className="field grow">
            <label>Peak date note (from the demand calendar)</label>
            <input type="text" value={form.festival_note} onChange={update('festival_note')} placeholder="Pongal, 15 Jan" />
          </div>
          <div className="field grow">
            <label>Notes</label>
            <input type="text" value={form.notes} onChange={update('notes')} />
          </div>
        </div>
        <div className="field" style={{ marginTop: 10 }}>
          <label>Or paste the page source (no request is made at all)</label>
          <textarea value={form.html} onChange={update('html')} placeholder="<html>…" />
        </div>
        <button className="btn" style={{ marginTop: 10 }} disabled={busy || !form.url.trim()}>
          {busy ? 'Capturing…' : 'Capture this listing'}
        </button>
      </form>
      {result && (
        <p className="small" style={{ marginTop: 10 }}>
          Captured via <b>{result.capture_method}</b>. {result.next_step}
        </p>
      )}
      {!!listings.length && (
        <table style={{ marginTop: 14 }}>
          <thead>
            <tr>
              <th>Platform</th>
              <th>Captured</th>
              <th className="num">Weekday</th>
              <th className="num">Weekend</th>
              <th className="num">Peak</th>
              <th className="num">Photos</th>
              <th>Method</th>
            </tr>
          </thead>
          <tbody>
            {listings.map((listing) => (
              <tr key={listing.id}>
                <td>
                  <a href={listing.url} target="_blank" rel="noreferrer">
                    {listing.platform}
                  </a>
                </td>
                <td className="small">{new Date(listing.captured_at).toLocaleString()}</td>
                <td className="num">{listing.weekday_rate ? rupees(listing.weekday_rate) : '—'}</td>
                <td className="num">{listing.weekend_rate ? rupees(listing.weekend_rate) : '—'}</td>
                <td className="num">{listing.festival_rate ? rupees(listing.festival_rate) : '—'}</td>
                <td className="num">{listing.photo_count ?? '—'}</td>
                <td className="small">{listing.capture_method}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}

export default function PropertyDrawer({ runId, propertyId, onClose, onCaptured, onError }) {
  const [data, setData] = useState(null)

  useEffect(() => {
    api.propertyDetail(runId, propertyId).then(setData).catch((e) => onError(e.message))
  }, [runId, propertyId, onError])

  if (!data) {
    return (
      <div className="drawer" onClick={onClose}>
        <div onClick={(e) => e.stopPropagation()}>
          <p className="empty">Loading…</p>
        </div>
      </div>
    )
  }

  const { property, snapshot, score } = data

  return (
    <div className="drawer" onClick={onClose}>
      <div onClick={(e) => e.stopPropagation()}>
        <button className="btn small secondary close" onClick={onClose}>
          Close
        </button>
        <h2>{property.name}</h2>
        <p className="small">
          {property.address} · {property.phone || 'no phone listed'} ·{' '}
          {property.website ? (
            <a href={property.website} target="_blank" rel="noreferrer">
              website
            </a>
          ) : (
            'no website listed'
          )}{' '}
          ·{' '}
          <a href={property.maps} target="_blank" rel="noreferrer">
            Google Maps
          </a>
        </p>

        <div className="tiles" style={{ marginBottom: 16 }}>
          <div className="tile">
            <div className="label">Tier</div>
            <div className="value">
              <span className={`badge ${tierColour(score.tier)}`}>{score.tier}</span>
            </div>
          </div>
          <div className="tile">
            <div className="label">Priority</div>
            <div className="value">{score.priority_score?.toFixed(1)}</div>
          </div>
          <div className="tile">
            <div className="label">Quality</div>
            <div className="value">{score.quality_score?.toFixed(1)}</div>
          </div>
          <div className="tile">
            <div className="label">Rating</div>
            <div className="value">
              {snapshot.rating ?? '—'}★ <span className="small">({snapshot.reviews ?? 0})</span>
            </div>
          </div>
          <div className="tile">
            <div className="label">Value at risk / mo</div>
            <div className="value">{rupees(score.monthly_value_lost_low)}</div>
          </div>
        </div>

        <p className="small">{score.coverage?.priority_working}</p>
        <p className="small">
          <b>Tier rationale:</b> {score.coverage?.tier_rationale}
        </p>
        {score.flag_risk && (
          <div className="banner error" style={{ borderRadius: 8, marginBottom: 14 }}>
            <b>FLAG-RISK</b> — {score.flag_reasons.join(' · ')}
          </div>
        )}

        <a className="btn small" href={api.reportUrl(runId, propertyId)}>
          Download 4-page PDF audit
        </a>

        <h3 style={{ marginTop: 22 }}>Scoring detail — every checkpoint shows its working</h3>
        {PILLAR_ORDER.map((key) => {
          const pillar = score.pillars?.[key]
          if (!pillar) return null
          return (
            <div className="card" key={key}>
              <h2>
                {pillar.label} — {pillar.score}/100{' '}
                <span className="pill">weight {(pillar.weight * 100).toFixed(0)}%</span>
                <span className="pill">{(pillar.coverage * 100).toFixed(0)}% assessable</span>
              </h2>
              {pillar.checkpoints.map((checkpoint) => (
                <div className={`checkpoint ${checkpointClass(checkpoint)}`} key={checkpoint.key}>
                  <div>
                    <b>{checkpoint.label}</b>{' '}
                    <span className="small">
                      {checkpoint.assessed
                        ? `${checkpoint.points}/${checkpoint.max_points} pts`
                        : 'not assessed'}
                    </span>
                  </div>
                  <div className="working">{checkpoint.working}</div>
                  {(checkpoint.evidence || []).map((item, index) => (
                    <div className="evidence" key={index}>
                      — {item}
                    </div>
                  ))}
                  {checkpoint.note && <div className="evidence">{checkpoint.note}</div>}
                  <div style={{ marginTop: 4 }}>
                    <span className="pill">confidence: {checkpoint.confidence}</span>
                    <span className="pill">source: {checkpoint.source}</span>
                  </div>
                </div>
              ))}
            </div>
          )
        })}

        <h3>Revenue leaks</h3>
        {!score.leaks?.length && <p className="empty">No quantifiable leak against this cluster.</p>}
        {(score.leaks || []).map((leak) => (
          <div className="leak" key={leak.key}>
            <div className="head">
              <div>
                <b>{leak.title}</b>{' '}
                <span className={`basis ${leak.basis}`}>{leak.basis}</span>{' '}
                <span className="pill">confidence: {leak.confidence}</span>
              </div>
              <div className="amount">{rupees(leak.headline_monthly)}/mo</div>
            </div>
            <div className="small" style={{ marginTop: 6 }}>
              {leak.rationale}
            </div>
            <div className="small" style={{ marginTop: 6 }}>
              range {rupees(leak.monthly_low)} – {rupees(leak.monthly_high)}
            </div>
            {!!leak.observed_inputs?.length && (
              <div className="small">Observed: {leak.observed_inputs.join('; ')}</div>
            )}
            {!!leak.assumed_inputs?.length && (
              <div className="small">Assumed: {leak.assumed_inputs.join('; ')}</div>
            )}
            {leak.fix && (
              <div className="small" style={{ marginTop: 6 }}>
                <b>Fix:</b> {leak.fix}
              </div>
            )}
          </div>
        ))}

        <h3>Complaint themes</h3>
        <div className="kv">
          {Object.entries(score.complaints?.by_category || {}).map(([theme, count]) => (
            <div key={theme}>
              <b>{theme}</b>: {count} mention(s)
              {(score.complaints.examples?.[theme] || []).map((quote, index) => (
                <div className="small" key={index}>
                  “{quote}”
                </div>
              ))}
            </div>
          ))}
          {!Object.keys(score.complaints?.by_category || {}).length && (
            <div className="empty">No complaint keywords matched in the available review snippets.</div>
          )}
        </div>

        <h3>Raw evidence</h3>
        <div className="kv">
          <p>
            Google snapshot fetched {new Date(snapshot.fetched_at).toLocaleString()}
            {snapshot.from_cache ? ' (served from cache)' : ''} · {snapshot.photos} photos · price level{' '}
            {snapshot.price_level ?? '—'} ·{' '}
            {snapshot.booking_links?.length
              ? `booking links Google exposes: ${snapshot.booking_links.join(', ')}`
              : 'no booking partner links exposed by Google'}
          </p>
          {snapshot.hero_analysis && (
            <p>
              Hero image: {snapshot.hero_analysis.width}×{snapshot.hero_analysis.height}, brightness{' '}
              {snapshot.hero_analysis.brightness} —{' '}
              {snapshot.hero_analysis.issues?.join('; ') || 'passed all checks'}
            </p>
          )}
          {(snapshot.reviews_sample || []).map((review, index) => (
            <p key={index} className="small">
              {review.rating}★ · {review.relative_time} — “{review.text?.slice(0, 260)}”
            </p>
          ))}
        </div>

        <OtaCapture propertyId={propertyId} onCaptured={onCaptured} onError={onError} />
      </div>
    </div>
  )
}
