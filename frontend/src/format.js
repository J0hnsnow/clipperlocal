export function fmtClock(seconds, millis = false) {
  if (seconds === null || seconds === undefined || Number.isNaN(Number(seconds))) return '—'
  let s = Math.max(0, Number(seconds))
  const totalMs = Math.round(s * 1000)
  const h = Math.floor(totalMs / 3600000)
  const m = Math.floor((totalMs % 3600000) / 60000)
  const sec = Math.floor((totalMs % 60000) / 1000)
  const ms = totalMs % 1000
  const pad = (n) => String(n).padStart(2, '0')
  const base = h > 0 ? `${h}:${pad(m)}:${pad(sec)}` : `${pad(m)}:${pad(sec)}`
  return millis ? `${base}.${String(ms).padStart(3, '0')}` : base
}

export function fmtDuration(seconds) {
  const s = Number(seconds)
  if (!Number.isFinite(s)) return '—'
  if (s >= 60) {
    // Whole seconds, floored like the HH:MM:SS clocks so both displays agree
    // (e.g. 51m 37s · 51:37, never "1m 60s").
    const total = Math.max(0, Math.floor(s))
    const m = Math.floor(total / 60)
    const rest = total % 60
    return `${m}m ${String(rest).padStart(2, '0')}s`
  }
  return `${s.toFixed(1)}s`
}

export function fmtBytes(bytes) {
  const n = Number(bytes)
  if (!Number.isFinite(n) || n <= 0) return '—'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let v = n
  let i = 0
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024
    i += 1
  }
  return `${v >= 100 || i === 0 ? Math.round(v) : v.toFixed(v >= 10 ? 1 : 2)} ${units[i]}`
}

export function fmtFps(fps) {
  if (!fps) return '—'
  const r = Math.round(fps * 1000) / 1000
  return `${Number.isInteger(r) ? r : r.toFixed(2)} fps`
}

export function fmtInputTime(seconds) {
  const n = Number(seconds)
  if (!Number.isFinite(n)) return ''
  return String(Math.round(n * 1000) / 1000)
}

export function fmtConfidence(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return null
  return `${Math.round(Number(value) * 100)}%`
}

export function languageLabel(code, languages) {
  if (!code) return '—'
  const hit = (languages || []).find((l) => l.code === code)
  if (hit) return hit.label
  return code.toUpperCase()
}
