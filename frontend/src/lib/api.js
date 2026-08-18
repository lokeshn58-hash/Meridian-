const BASE = ''

async function request(path, options = {}) {
  const response = await fetch(`${BASE}${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  })
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const body = await response.json()
      if (body.detail) detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail)
    } catch {
      /* non-JSON error body */
    }
    throw new Error(detail)
  }
  if (response.status === 204) return null
  return response.json()
}

export const api = {
  health: () => request('/api/health'),

  startRun: (payload) => request('/api/runs', { method: 'POST', body: JSON.stringify(payload) }),
  startBatch: (runs) => request('/api/runs/batch', { method: 'POST', body: JSON.stringify({ runs }) }),
  listRuns: (limit = 25) => request(`/api/runs?limit=${limit}`),
  getRun: (id) => request(`/api/runs/${id}`),
  runEvents: (id, afterId = 0) => request(`/api/runs/${id}/events?after_id=${afterId}`),
  runResults: (id) => request(`/api/runs/${id}/results`),
  runCluster: (id) => request(`/api/runs/${id}/cluster`),
  propertyDetail: (runId, propertyId) => request(`/api/runs/${runId}/properties/${propertyId}`),
  rescore: (id) => request(`/api/runs/${id}/rescore`, { method: 'POST' }),
  cancelRun: (id) => request(`/api/runs/${id}/cancel`, { method: 'POST' }),
  queue: () => request('/api/runs/queue'),

  listLocations: () => request('/api/locations'),
  createLocation: (payload) => request('/api/locations', { method: 'POST', body: JSON.stringify(payload) }),
  deleteLocation: (id) => request(`/api/locations/${id}`, { method: 'DELETE' }),
  runLocation: (id) => request(`/api/locations/${id}/run`, { method: 'POST' }),
  runAllLocations: () => request('/api/locations/run-all', { method: 'POST' }),

  settings: () => request('/api/settings'),
  saveSettings: (patch) => request('/api/settings', { method: 'PUT', body: JSON.stringify({ patch }) }),
  resetSettings: () => request('/api/settings/reset', { method: 'POST' }),

  otaPolicy: () => request('/api/ota/policy'),
  otaListings: (propertyId) => request(`/api/ota/listings/${propertyId}`),
  otaCapture: (payload) => request('/api/ota/capture', { method: 'POST', body: JSON.stringify(payload) }),

  reportUrl: (runId, propertyId) => `/api/runs/${runId}/properties/${propertyId}/report.pdf`,
  csvUrl: (runId) => `/api/runs/${runId}/export.csv`,
  clusterPdfUrl: (runId) => `/api/runs/${runId}/cluster.pdf`,
}

export const rupees = (value) =>
  value == null ? '—' : `₹${Math.round(value).toLocaleString('en-IN')}`

export const tierColour = (tier) =>
  ({ A: 'tier-a', B: 'tier-b', C: 'tier-c', D: 'tier-d', FLAG: 'tier-flag' }[tier] || 'tier-d')
