import { fmtDuration } from './format'

const STATUS_LABEL = {
  queued: 'Starting…',
  running: 'In progress',
  succeeded: 'Completed',
  failed: 'Failed',
  cancelled: 'Cancelled',
}

function etaText(job) {
  if (job.status !== 'running') return ''
  const p = Number(job.progress) || 0
  const elapsed = Number(job.elapsed_seconds) || 0
  if (p < 3 || elapsed < 4) return ''
  const remaining = (elapsed / p) * (100 - p)
  if (!Number.isFinite(remaining) || remaining <= 0) return ''
  if (remaining > 120) return `rough estimate: ~${Math.ceil(remaining / 60)} min left`
  return `rough estimate: ~${Math.ceil(remaining)} s left`
}

export default function JobProgress({ job, onCancel, onDismiss }) {
  if (!job) return null
  const active = job.status === 'running' || job.status === 'queued'
  const progress = Math.max(0, Math.min(100, Number(job.progress) || 0))
  const eta = etaText(job)
  const logs = job.logs || []

  return (
    <div className={`job-box job-${job.status}`} role="status" aria-live="polite">
      <div className="job-head">
        <div className="job-title">
          <span className={`job-dot dot-${job.status}`} />
          <strong>{job.kind === 'export' ? 'Export' : 'Transcription'}</strong>
          <span className="job-status">{STATUS_LABEL[job.status] || job.status}</span>
        </div>
        <div className="job-meta muted small">
          {job.elapsed_seconds ? `${fmtDuration(job.elapsed_seconds)} elapsed` : ''}
        </div>
      </div>

      <div className="progress" aria-hidden="true">
        <div className={`progress-fill ${job.status === 'failed' ? 'fill-failed' : ''}`} style={{ width: `${job.status === 'succeeded' ? 100 : progress}%` }} />
      </div>

      <div className="job-line">
        <span className="job-stage">{job.stage || STATUS_LABEL[job.status]}</span>
        <span className="job-pct">{job.status === 'succeeded' ? '100%' : `${Math.round(progress)}%`}</span>
      </div>
      {job.detail && <div className="job-detail muted small">{job.detail}</div>}
      {eta && <div className="job-eta muted small">{eta}</div>}

      {job.error && (
        <div className="alert alert-error" style={{ marginTop: 10 }}>
          {job.error}
        </div>
      )}

      {logs.length > 0 && (
        <details className="job-logs" open={job.status === 'failed'}>
          <summary>Progress log</summary>
          <pre>{logs.join('\n')}</pre>
        </details>
      )}

      <div className="job-actions">
        {active && onCancel && job.id && (
          <button className="btn btn-sm" onClick={() => onCancel(job.id)} disabled={job.cancel_requested}>
            {job.cancel_requested ? 'Cancelling…' : 'Cancel'}
          </button>
        )}
        {!active && onDismiss && (
          <button className="btn btn-sm" onClick={onDismiss}>Dismiss</button>
        )}
      </div>
    </div>
  )
}
