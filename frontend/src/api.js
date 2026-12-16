// Small fetch wrapper. All errors are normalized to Error objects with
// .status and .detail (the parsed FastAPI `detail` payload).
export class ApiError extends Error {
  constructor(message, status, detail) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
  }
}

export function errorMessage(payload, status) {
  const detail = payload && typeof payload === 'object' ? payload.detail : payload
  if (typeof detail === 'string' && detail.trim()) return detail
  if (detail && typeof detail === 'object') {
    if (typeof detail.message === 'string') return detail.message
    if (Array.isArray(detail)) {
      const msgs = detail
        .map((d) => (typeof d === 'string' ? d : d && d.msg ? `${(d.loc || []).slice(1).join('.') || 'input'}: ${d.msg}` : null))
        .filter(Boolean)
      if (msgs.length) return msgs.join('; ')
    }
  }
  if (typeof payload === 'string' && payload.trim()) return payload.slice(0, 300)
  return `Request failed (HTTP ${status})`
}

export async function api(method, url, body) {
  const options = { method, headers: {} }
  if (body !== undefined) {
    options.headers['Content-Type'] = 'application/json'
    options.body = JSON.stringify(body)
  }
  let res
  try {
    res = await fetch(url, options)
  } catch (err) {
    throw new ApiError('Cannot reach the local ClipStudio backend. Is the server running?', 0, null)
  }
  const ctype = res.headers.get('content-type') || ''
  let payload = null
  if (ctype.includes('application/json')) {
    try {
      payload = await res.json()
    } catch {
      payload = null
    }
  } else {
    const text = await res.text().catch(() => '')
    payload = text || null
  }
  if (!res.ok) {
    const message = errorMessage(payload, res.status)
    const detail = payload && typeof payload === 'object' ? payload.detail : null
    throw new ApiError(message, res.status, detail)
  }
  return payload
}

export const get = (url) => api('GET', url)
export const post = (url, body) => api('POST', url, body === undefined ? {} : body)
export const patch = (url, body) => api('PATCH', url, body)
