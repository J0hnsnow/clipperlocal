import { memo, useEffect, useMemo, useState } from 'react'
import { fmtClock, fmtDuration, fmtInputTime } from './format.js'

const MIN_HARD = 2
const MAX_HARD = 600

function makeDraft(clip) {
  return {
    start: fmtInputTime(clip.start),
    end: fmtInputTime(clip.end),
    hook: clip.hook || '',
    title: clip.title || '',
    summary: clip.summary || '',
  }
}

const STATUS_TEXT = {
  pending: 'Pending review',
  approved: 'Approved',
  rejected: 'Rejected',
}

function toNumber(value) {
  if (value === null || value === undefined) return NaN
  const s = String(value).trim()
  if (s === '') return NaN
  return Number(s)
}

function ClipCard({
  clip,
  videoDuration,
  minTarget,
  maxTarget,
  disabled,
  patchClip,
  onPreview,
  previewing,
  getPlayerTime,
}) {
  const [draft, setDraft] = useState(() => makeDraft(clip))
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    setDraft(makeDraft(clip))
    setError('')
  }, [clip.id, clip.updated_at])

  const startNum = toNumber(draft.start)
  const endNum = toNumber(draft.end)

  const { timeError, duration } = useMemo(() => {
    if (!Number.isFinite(startNum) || !Number.isFinite(endNum)) {
      return { timeError: 'Enter start and end as numbers of seconds.', duration: NaN }
    }
    if (startNum < 0) return { timeError: 'Start cannot be negative.', duration: NaN }
    if (endNum <= startNum) return { timeError: 'End must be greater than start.', duration: NaN }
    if (endNum > videoDuration + 0.05) {
      return { timeError: `End cannot exceed the video duration (${fmtClock(videoDuration)}).`, duration: NaN }
    }
    const d = endNum - startNum
    if (d < MIN_HARD) return { timeError: `A clip must be at least ${MIN_HARD} seconds long.`, duration: d }
    if (d > MAX_HARD) return { timeError: `A clip cannot be longer than ${MAX_HARD} seconds.`, duration: d }
    return { timeError: '', duration: d }
  }, [startNum, endNum, videoDuration])

  const valid = !timeError
  const timeDirty =
    Number.isFinite(startNum) &&
    Number.isFinite(endNum) &&
    (Math.abs(startNum - Number(clip.start)) > 0.001 || Math.abs(endNum - Number(clip.end)) > 0.001)
  const dirty =
    timeDirty ||
    draft.hook !== (clip.hook || '') ||
    draft.title !== (clip.title || '') ||
    draft.summary !== (clip.summary || '')

  const outsideTarget = valid && (duration < minTarget - 0.01 || duration > maxTarget + 0.01)

  const set = (field) => (e) => setDraft((d) => ({ ...d, [field]: e.target.value }))

  const buildPayload = (status) => {
    const payload = {}
    if (valid) {
      payload.start = Math.round(startNum * 1000) / 1000
      payload.end = Math.round(endNum * 1000) / 1000
      payload.hook = draft.hook
      payload.title = draft.title
      payload.summary = draft.summary
    }
    if (status) payload.status = status
    return payload
  }

  const apply = async (status) => {
    if (status !== 'pending' && status !== 'rejected' && !valid) return
    setSaving(true)
    setError('')
    try {
      await patchClip(clip.id, buildPayload(status))
    } catch (e) {
      setError(e.message || 'Could not save the clip.')
    } finally {
      setSaving(false)
    }
  }

  const resetDraft = () => {
    setDraft(makeDraft(clip))
    setError('')
  }

  const handlePreview = () => {
    if (!valid) return
    onPreview({ id: clip.id, number: clip.number, start: startNum, end: endNum })
  }

  const stampStart = () => {
    const t = Math.max(0, Math.min(videoDuration, Number(getPlayerTime()) || 0))
    setDraft((d) => ({ ...d, start: fmtInputTime(Math.round(t * 100) / 100) }))
  }
  const stampEnd = () => {
    const t = Math.max(0, Math.min(videoDuration, Number(getPlayerTime()) || 0))
    setDraft((d) => ({ ...d, end: fmtInputTime(Math.round(t * 100) / 100) }))
  }

  const busy = saving || disabled

  return (
    <article className={`clip-card clip-${clip.status}${previewing ? ' clip-previewing' : ''}`} id={`clip-${clip.number}`}>
      <header className="clip-head">
        <div className="clip-title-row">
          <span className="clip-number">Clip {String(clip.number).padStart(2, '0')}</span>
          <span className={`pill pill-${clip.status}`}>{STATUS_TEXT[clip.status] || clip.status}</span>
          {outsideTarget && <span className="pill pill-warn">outside {minTarget}–{maxTarget}s target</span>}
        </div>
        <div className="clip-head-right">
          <span className="chip mono" title="Start and end timestamps">{fmtClock(clip.start)} → {fmtClock(clip.end)}</span>
          <span className="chip" title="Clip duration">{fmtDuration(clip.duration)}</span>
          <span className="chip chip-score" title="Heuristic strength score from the transcript analysis">{Math.round(clip.score)} / 100</span>
        </div>
      </header>

      {clip.status === 'approved' && (
        <div className="clip-banner banner-approved">Approved — this clip will be exported when you click “Export Approved Clips”.</div>
      )}
      {clip.status === 'rejected' && (
        <div className="clip-banner banner-rejected">Rejected — this clip will not be exported.</div>
      )}

      <div className="clip-preview-row">
        <button className="btn btn-primary btn-sm" onClick={handlePreview} disabled={!valid || disabled}>
          {previewing ? '▶ Previewing…' : '▶ Preview clip'}
        </button>
        <span className="muted small">Plays only the selected range, then stops. Adjust the times below to preview edits before saving.</span>
      </div>

      <div className="clip-time-grid">
        <label className="field">
          <span>Start (seconds)</span>
          <input
            type="number"
            step="0.1"
            min="0"
            value={draft.start}
            onChange={set('start')}
            disabled={busy}
            className={timeError ? 'input-invalid' : ''}
          />
          <span className="field-sub mono">{Number.isFinite(startNum) ? fmtClock(startNum, true) : '—'}</span>
        </label>
        <label className="field">
          <span>End (seconds)</span>
          <input
            type="number"
            step="0.1"
            min="0"
            value={draft.end}
            onChange={set('end')}
            disabled={busy}
            className={timeError ? 'input-invalid' : ''}
          />
          <span className="field-sub mono">{Number.isFinite(endNum) ? fmtClock(endNum, true) : '—'}</span>
        </label>
        <div className="field computed-field">
          <span>Duration</span>
          <strong className={`computed-duration${outsideTarget ? ' warn-text' : ''}`}>
            {valid ? fmtDuration(duration) : '—'}
          </strong>
          <span className="field-sub mono">
            {valid ? `${fmtClock(startNum, true)} → ${fmtClock(endNum, true)}` : 'fix times'}
          </span>
        </div>
      </div>

      <div className="time-tools">
        <button className="btn btn-sm btn-subtle" onClick={stampStart} disabled={busy} title="Use the video player's current position as the start time">
          Set start to player position
        </button>
        <button className="btn btn-sm btn-subtle" onClick={stampEnd} disabled={busy} title="Use the video player's current position as the end time">
          Set end to player position
        </button>
      </div>

      {timeError && <div className="inline-error">{timeError}</div>}
      {outsideTarget && (
        <div className="inline-warn">
          This range is outside the recommended {minTarget}–{maxTarget} second target. You can still save and export it.
        </div>
      )}

      <div className="clip-fields">
        <label className="field">
          <span>Title</span>
          <input type="text" value={draft.title} onChange={set('title')} disabled={busy} maxLength={200} placeholder="Short clip title" />
        </label>
        <label className="field">
          <span>Opening hook</span>
          <textarea value={draft.hook} onChange={set('hook')} disabled={busy} rows={2} maxLength={400} placeholder="The line that grabs attention" />
        </label>
        <label className="field">
          <span>Brief content summary</span>
          <textarea value={draft.summary} onChange={set('summary')} disabled={busy} rows={2} maxLength={1000} placeholder="What this clip is about" />
        </label>
      </div>

      <div className="clip-why">
        <div className="mini-label">Why it is worth clipping</div>
        <p>{clip.why}</p>
      </div>

      <div className="clip-excerpt">
        <div className="mini-label">
          Transcript excerpt from the saved range
          {timeDirty && <span className="muted"> · save edits to refresh this excerpt</span>}
        </div>
        <pre>{clip.excerpt}</pre>
      </div>

      {error && <div className="alert alert-error" style={{ marginTop: 10 }}>{error}</div>}

      <footer className="clip-actions">
        {clip.status !== 'approved' && (
          <button className="btn btn-approve" onClick={() => apply('approved')} disabled={busy || !valid}>
            {saving ? 'Saving…' : 'Approve clip'}
          </button>
        )}
        {clip.status === 'approved' && dirty && (
          <button className="btn btn-approve" onClick={() => apply('approved')} disabled={busy || !valid}>
            {saving ? 'Saving…' : 'Save edits & keep approved'}
          </button>
        )}
        {dirty && clip.status !== 'approved' && (
          <button className="btn" onClick={() => apply(undefined)} disabled={busy || !valid}>
            {saving ? 'Saving…' : 'Save edits'}
          </button>
        )}
        {dirty && clip.status === 'approved' && (
          <button className="btn" onClick={() => apply(undefined)} disabled={busy || !valid} title="Saving changed timestamps on an approved clip returns it to pending review">
            {saving ? 'Saving…' : 'Save edits (re-review)'}
          </button>
        )}
        {clip.status !== 'rejected' && (
          <button className="btn btn-subtle" onClick={() => apply('rejected')} disabled={saving || disabled}>
            Reject
          </button>
        )}
        {clip.status !== 'pending' && (
          <button className="btn btn-subtle" onClick={() => apply('pending')} disabled={saving || disabled}>
            Set to pending
          </button>
        )}
        {dirty && (
          <button className="btn btn-link" onClick={resetDraft} disabled={saving}>
            Discard changes
          </button>
        )}
      </footer>
    </article>
  )
}

export default memo(ClipCard)
