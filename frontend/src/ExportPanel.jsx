import JobProgress from './JobProgress.jsx'
import { fmtClock, fmtDuration } from './format.js'

function pad2(n) {
  return String(n).padStart(2, '0')
}

function findCheck(verification, prefix) {
  return (verification && verification.checks ? verification.checks : []).find((c) => c.name.startsWith(prefix))
}

function VerificationSummary({ verification }) {
  const ver = verification || {}
  const checks = ver.checks || []
  const audio = ver.audio || {}
  const clipAudio = (ver.clip_audio_streams || [])[0] || null
  const audioCheck = findCheck(ver, 'original audio content verified')
  const streamCheck = findCheck(ver, 'audio stream preserved') || findCheck(ver, 'no audio invented')
  const durationCheck = findCheck(ver, 'audio duration consistent')
  const sourceCheck = findCheck(ver, 'source file untouched')
  const badges = [audioCheck, streamCheck, durationCheck, sourceCheck].filter(Boolean)

  return (
    <div className="verif">
      <div className="verif-badges">
        {badges.map((c) => (
          <span key={c.name} className={`verif-badge ${c.ok ? 'ok' : 'bad'}`} title={c.detail}>
            {c.ok ? '✓' : '✗'} {c.name.replace(' (envelope correlation)', '')}
          </span>
        ))}
      </div>
      {ver.source_has_audio && (
        <div className="verif-audio muted small">
          {clipAudio
            ? `Audio: ${clipAudio.codec} · ${clipAudio.sample_rate} Hz · ${clipAudio.channels} ch · ${fmtDuration(clipAudio.duration)}`
            : 'Audio stream info unavailable'}
          {audio.correlation != null && ` · envelope correlation ${Number(audio.correlation).toFixed(3)}`}
          {audio.rms_diff_db != null && ` · RMS level diff ${Number(audio.rms_diff_db).toFixed(2)} dB`}
        </div>
      )}
      {ver.note && <div className="muted small">{ver.note}</div>}
      {checks.length > 0 && (
        <details className="verif-details">
          <summary>Verification checks ({checks.filter((c) => c.ok).length}/{checks.length} passed)</summary>
          <ul>
            {checks.map((c) => (
              <li key={c.name} className={c.ok ? 'ok-text' : 'bad-text'}>
                {c.ok ? '✓' : '✗'} <strong>{c.name}:</strong> {c.detail}
              </li>
            ))}
          </ul>
          {ver.ffmpeg_command && (
            <pre className="cmd-preview">{ver.ffmpeg_command.join(' ')}</pre>
          )}
        </details>
      )}
    </div>
  )
}

export default function ExportPanel({
  clips,
  approved,
  onExport,
  job,
  exportResult,
  disabled,
  clipsDir,
  onDismissJob,
}) {
  const exportRunning = job && job.kind === 'export' && (job.status === 'running' || job.status === 'queued')
  const buttonsDisabled = disabled || exportRunning || approved.length === 0
  const result = exportResult || null

  return (
    <section className="panel" id="export">
      <div className="panel-head">
        <div>
          <div className="step-kicker">Step 4</div>
          <h2>Export approved clips</h2>
        </div>
        <span className={`chip ${approved.length ? 'chip-green' : ''}`}>{approved.length} approved</span>
      </div>

      <p className="muted small hint">
        Only clips with status <strong>Approved</strong> are exported, using FFmpeg with explicit stream mapping
        (<span className="mono">-map 0:v:0 -map 0:a:0?</span>). The original audio is kept and verified after each export —
        nothing is generated, replaced, dubbed or filtered. The source video is never modified.
      </p>

      {approved.length === 0 ? (
        <div className="empty-state">
          No approved clips yet. Review the suggestions above and approve the clips you want, then export them here.
        </div>
      ) : (
        <ul className="export-list">
          {approved.map((c) => (
            <li key={c.id}>
              <span className="pill pill-approved">Approved</span>
              <strong>Clip {pad2(c.number)}</strong>
              <span className="mono">{fmtClock(c.start, true)} → {fmtClock(c.end, true)}</span>
              <span className="muted">({fmtDuration(c.duration)})</span>
              <span className="export-target mono">→ {clipsDir ? `${clipsDir}\\` : 'clips\\'}clip_{pad2(c.number)}.mp4</span>
            </li>
          ))}
        </ul>
      )}

      <div className="export-actions">
        <button className="btn btn-primary btn-lg" onClick={onExport} disabled={buttonsDisabled}>
          {exportRunning ? 'Exporting…' : 'Export Approved Clips'}
        </button>
        {clips && clips.length > 0 && (
          <span className="muted small">
            {approved.length} of {clips.length} suggested clips approved
          </span>
        )}
      </div>

      {job && job.kind === 'export' && (
        <JobProgress job={job} onDismiss={onDismissJob} />
      )}

      {result && !exportRunning && (
        <div className="export-result">
          <div className="export-result-head">
            <strong className={result.ok ? 'ok-text' : 'bad-text'}>
              {result.ok
                ? `All ${result.total} clip${result.total === 1 ? '' : 's'} exported and verified`
                : `${result.succeeded} of ${result.total} clip${result.total === 1 ? '' : 's'} exported and verified`}
            </strong>
            <span className="muted small">
              {result.on_conflict === 'overwrite' ? 'Existing files were overwritten (confirmed).' : result.on_conflict === 'unique' ? 'Unique filenames were used.' : 'No existing files were overwritten.'}
            </span>
          </div>
          {result.clips_dir && (
            <div className="muted small">Saved in <span className="mono">{result.clips_dir}</span></div>
          )}
          {result.finished_at && <div className="muted small">Finished {new Date(result.finished_at).toLocaleString()}</div>}

          {(result.clips || []).map((item) => (
            <div key={`${item.number}-${item.filename}`} className={`export-item ${item.ok ? 'ok' : 'bad'}`}>
              <div className="export-item-head">
                <span className={`export-icon ${item.ok ? 'ok' : 'bad'}`}>{item.ok ? '✓' : '✗'}</span>
                <strong className="mono">{item.filename}</strong>
                <span className="muted small">
                  Clip {pad2(item.number)} · {fmtClock(item.start, true)} → {fmtClock(item.end, true)} ({fmtDuration(item.duration)})
                </span>
                {item.ok && (
                  <a className="btn btn-sm btn-link" href={`/api/export/download?name=${encodeURIComponent(item.filename)}`} download={item.filename}>
                    Download
                  </a>
                )}
              </div>
      {item.ok ? (
        <>
          <VerificationSummary verification={item.verification} />
          {item.output_path && <div className="muted small mono">{item.output_path}</div>}
        </>
      ) : (
        <>
          {!item.ok && item.verification && (
            <VerificationSummary verification={item.verification} />
          )}
          {item.error && <div className="inline-error">{item.error}</div>}
        </>
      )}
            </div>
          ))}
        </div>
      )}
    </section>
  )
}
