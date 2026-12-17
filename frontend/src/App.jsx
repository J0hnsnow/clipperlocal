import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { get, post, patch } from './api'
import ClipCard from './ClipCard.jsx'
import ExportPanel from './ExportPanel.jsx'
import FilePicker from './FilePicker.jsx'
import TranscriptPanel from './TranscriptPanel.jsx'
import { fmtBytes, fmtClock, fmtDuration, fmtFps, languageLabel } from './format.js'

const DEFAULT_LANGUAGES = [
  { code: 'en', label: 'English' },
  { code: 'auto', label: 'Auto-detect' },
]

function pad2(n) {
  return String(n).padStart(2, '0')
}

function humanTime(seconds) {
  return `${fmtDuration(seconds)} · ${fmtClock(seconds)}`
}

export default function App() {
  const [health, setHealth] = useState(null)
  const [session, setSession] = useState(null)
  const [loadError, setLoadError] = useState(null)
  const [candidates, setCandidates] = useState([])
  const [defaultPath, setDefaultPath] = useState('')
  const [notice, setNotice] = useState(null)
  const [language, setLanguage] = useState('en')
  const [job, setJob] = useState(null)
  const [exportResult, setExportResult] = useState(null)
  const [conflict, setConflict] = useState(null)
  const [pickerOpen, setPickerOpen] = useState(false)
  const [preview, setPreview] = useState(null)
  const [previewEnded, setPreviewEnded] = useState(false)
  const [playerTime, setPlayerTime] = useState(0)
  const [suggestBusy, setSuggestBusy] = useState(false)
  const [selectingPath, setSelectingPath] = useState(null)
  const [toast, setToast] = useState(null)
  const [youtubeUrl, setYoutubeUrl] = useState('')
  const youtubeUrlRef = useRef(null)
  const [lastDownloadedVideo, setLastDownloadedVideo] = useState(null)

  const videoRef = useRef(null)
  const previewRef = useRef(null)
  const toastTimer = useRef(null)

  const showToast = useCallback((text, type = 'info') => {
    setToast({ text, type, id: Date.now() })
    if (toastTimer.current) clearTimeout(toastTimer.current)
    toastTimer.current = setTimeout(() => setToast(null), type === 'error' ? 10000 : 5500)
  }, [])

  useEffect(() => () => { if (toastTimer.current) clearTimeout(toastTimer.current) }, [])

  // Keep a ref of the preview range for the video's timeupdate handler.
  useEffect(() => {
    previewRef.current = preview
  }, [preview])

  const refreshSession = useCallback(async () => {
    try {
      const s = await get('/api/session')
      if (s.state) {
        setSession(s.state)
        setLoadError(null)
        if (s.state.source && s.state.source.notice) setNotice(s.state.source.notice)
        return s.state
      }
    } catch (e) {
      // Non-fatal: keep the current state; errors surface through actions.
    }
    return null
  }, [])

  // ---- Initial load: health + current/default session ----------------------
  useEffect(() => {
    let cancelled = false
    ;(async () => {
      let h = null
      try {
        h = await get('/api/health')
        if (!cancelled) setHealth(h)
      } catch (e) {
        if (!cancelled) setHealth({ ok: false, error: e.message })
      }
      try {
        const s = await get('/api/session')
        if (cancelled) return
        if (s.state) {
          setSession(s.state)
          setNotice(s.notice || (s.state.source && s.state.source.notice) || null)
          if (s.state.last_export) setExportResult(s.state.last_export)
          const reqLang = s.state.transcript && s.state.transcript.requested_language
          if (reqLang && reqLang !== 'auto') setLanguage(reqLang)
        } else {
          setLoadError(s.error || 'No video selected yet.')
          setCandidates(s.candidates || [])
          setDefaultPath(s.default_path || '')
        }
      } catch (e) {
        if (!cancelled) setLoadError(e.message)
      }
      if (!cancelled && h && h.active_job && (h.active_job.status === 'queued' || h.active_job.status === 'running')) {
        setJob(h.active_job)
      }
    })()
    return () => { cancelled = true }
  }, [])

  // ---- Job completion handling ----------------------------------------------
  const finishJob = useCallback(async (j) => {
    if (j.kind === 'transcribe') {
      if (j.status === 'succeeded') {
        const st = await refreshSession()
        showToast(`Transcript ready: ${(j.result && j.result.srt_filename) || '.srt'}`, 'success')
        if (st && st.transcript) {
          const reqLang = st.transcript.requested_language
          if (reqLang && reqLang !== 'auto') setLanguage(reqLang)
        }
      } else if (j.status === 'failed') {
        showToast(j.error || 'Transcription failed.', 'error')
      }
    } else if (j.kind === 'export') {
      if (j.result) setExportResult(j.result)
      await refreshSession()
      if (j.status === 'succeeded') {
        const r = j.result || {}
        if (r.ok) showToast(`Export complete — ${r.succeeded} clip${r.succeeded === 1 ? '' : 's'} exported and audio-verified.`, 'success')
        else showToast(`Export finished with problems: ${r.succeeded || 0} of ${r.total || 0} clips verified.`, 'error')
      } else if (j.status === 'failed') {
        showToast(j.error || 'Export failed.', 'error')
      }
    } else if (j.kind === 'youtube_download') {
      if (j.status === 'succeeded') {
        const r = j.result || {}
        if (r.ok) {
          const name = r.filename || r.path || 'video'
          showToast(`YouTube video downloaded and saved: ${name}`, 'success')
          // Store the downloaded video info without auto-switching session.
          // User can click "Use this video" in the welcome panel to navigate.
          setLastDownloadedVideo(r)
        } else {
          showToast(`Download complete but could not select: ${r.error || 'unknown error'}`, 'error')
        }
      } else if (j.status === 'failed') {
        showToast(j.error || 'YouTube download failed.', 'error')
      }
    }
  }, [refreshSession, showToast])

  // ---- Poll the active job ----------------------------------------------------
  const jobId = job && job.id
  const jobStatus = job && job.status
  useEffect(() => {
    if (!jobId) return undefined
    if (jobStatus !== 'queued' && jobStatus !== 'running') return undefined
    let stopped = false
    const tick = async () => {
      try {
        const j = await get(`/api/jobs/${jobId}`)
        if (stopped) return
        setJob(j)
        if (j.status === 'succeeded' || j.status === 'failed' || j.status === 'cancelled') {
          finishJob(j)
        }
      } catch (e) {
        // Transient poll errors are ignored; the next tick retries.
      }
    }
    const timer = setInterval(tick, 800)
    tick()
    return () => {
      stopped = true
      clearInterval(timer)
    }
  }, [jobId, jobStatus, finishJob])

  const activeJob = job && (job.status === 'queued' || job.status === 'running') ? job : null
  const anyJobRunning = !!activeJob

  // ---- Video selection ----------------------------------------------------------
  const selectVideo = useCallback(async (path) => {
    if (!path || !path.trim()) return
    setSelectingPath(path)
    try {
      const res = await post('/api/video/select', { path })
      setSession(res.state)
      setNotice(res.notice || (res.state.source && res.state.source.notice) || null)
      setLoadError(null)
      setPickerOpen(false)
      setJob(null)
      setExportResult(res.state.last_export || null)
      setPreview(null)
      setPreviewEnded(false)
      setPlayerTime(0)
      const reqLang = res.state.transcript && res.state.transcript.requested_language
      if (reqLang && reqLang !== 'auto') setLanguage(reqLang)
      showToast(`Selected ${res.state.source.filename}`, 'success')
    } catch (e) {
      showToast(e.message || 'Could not select that video.', 'error')
    } finally {
      setSelectingPath(null)
    }
  }, [showToast])

  // ---- YouTube download -------------------------------------------------------------
  const downloadYoutube = useCallback(async () => {
    if (!youtubeUrl.trim()) return
    setSuggestBusy(true)
    try {
      const res = await post('/api/youtube/download', { url: youtubeUrl.trim() })
      setYoutubeUrl('')
      setJob({ id: res.job_id, kind: 'youtube_download', status: 'queued', progress: 0, stage: 'Starting download…', detail: '', logs: [] })
      showToast('YouTube download started in background.', 'info')
    } catch (e) {
      showToast(e.message || 'Could not start YouTube download.', 'error')
    } finally {
      setSuggestBusy(false)
    }
  }, [youtubeUrl, showToast])

  // ---- Transcription -------------------------------------------------------------
  const startTranscribe = useCallback(async () => {
    setJob({ id: null, kind: 'transcribe', status: 'queued', progress: 0, stage: 'Starting transcription…', detail: '', logs: [] })
    try {
      const res = await post('/api/transcribe', { language })
      setJob({ id: res.job_id, kind: 'transcribe', status: 'queued', progress: 0, stage: 'Starting transcription…', detail: '', logs: [] })
    } catch (e) {
      setJob(null)
      showToast(e.message || 'Could not start transcription.', 'error')
    }
  }, [language, showToast])

  const cancelJob = useCallback(async (id) => {
    try {
      await post(`/api/jobs/${id}/cancel`)
      showToast('Cancellation requested — it takes effect after the current step.', 'info')
    } catch (e) {
      showToast(e.message || 'Could not cancel the job.', 'error')
    }
  }, [showToast])

  const dismissJob = useCallback(() => setJob(null), [])

  // ---- Suggestions ---------------------------------------------------------------
  const clips = (session && session.suggestions && session.suggestions.clips) || []
  const suggestionMessage = session && session.suggestions ? session.suggestions.message : null
  const hasTranscript = !!(session && session.transcript)

  const generateSuggestions = useCallback(async () => {
    if (!session) return
    const existing = (session.suggestions && session.suggestions.clips) || []
    const hasWork = existing.some((c) => c.status !== 'pending' || (c.updated_at && c.created_at && c.updated_at !== c.created_at))
    if (existing.length > 0) {
      const ok = window.confirm(
        hasWork
          ? 'Regenerating suggestions replaces the current clips and clears all edits and approvals. Continue?'
          : 'Regenerate clip suggestions from the transcript?'
      )
      if (!ok) return
    }
    setSuggestBusy(true)
    try {
      const res = await post('/api/suggestions')
      setSession((s) => (s ? { ...s, suggestions: { created_at: new Date().toISOString(), clips: res.clips, message: res.message }, approved_count: 0 } : s))
      setExportResult(null)
      setPreview(null)
      if (res.clips.length === 0) showToast(res.message || 'No clip suggestions could be made.', 'error')
      else showToast(res.message || `${res.clips.length} clip suggestion${res.clips.length === 1 ? '' : 's'} generated.`, res.message ? 'info' : 'success')
    } catch (e) {
      showToast(e.message || 'Could not generate suggestions.', 'error')
    } finally {
      setSuggestBusy(false)
    }
  }, [session, showToast])

  // ---- Clip edits / approval ------------------------------------------------------
  const patchClip = useCallback(async (clipId, payload) => {
    const res = await patch(`/api/clips/${clipId}`, payload)
    setSession((s) => {
      if (!s || !s.suggestions) return s
      const nextClips = s.suggestions.clips.map((c) => (c.id === clipId ? res.clip : c))
      const approved = nextClips.filter((c) => c.status === 'approved').length
      return { ...s, suggestions: { ...s.suggestions, clips: nextClips }, approved_count: approved }
    })
    showToast(`Clip ${pad2(res.clip.number)} updated.`, 'success')
    return res.clip
  }, [showToast])

  // ---- Export ---------------------------------------------------------------------
  const runExport = useCallback(async (onConflict) => {
    setConflict(null)
    try {
      const res = await post('/api/export', { on_conflict: onConflict })
      setExportResult(null)
      setJob({ id: res.job_id, kind: 'export', status: 'queued', progress: 0, stage: 'Starting export…', detail: '', logs: [] })
    } catch (e) {
      if (e.status === 409 && e.detail && typeof e.detail === 'object' && Array.isArray(e.detail.conflicts)) {
        setConflict({ message: e.message, conflicts: e.detail.conflicts })
      } else {
        showToast(e.message || 'Could not start the export.', 'error')
      }
    }
  }, [showToast])

  // ---- Player helpers -------------------------------------------------------------
  const previewClip = useCallback((range) => {
    const v = videoRef.current
    if (!v) return
    setPreviewEnded(false)
    setPreview({ clipId: range.id, number: range.number, start: range.start, end: range.end })
    try {
      v.currentTime = range.start
    } catch (e) {
      // ignore seek errors on unloaded media
    }
    const p = v.play()
    if (p && p.catch) p.catch(() => {})
    if (v.scrollIntoView) v.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  }, [])

  const stopPreview = useCallback(() => {
    const v = videoRef.current
    if (v) v.pause()
    setPreview(null)
    setPreviewEnded(false)
  }, [])

  const seekTo = useCallback((t) => {
    const v = videoRef.current
    if (!v) return
    setPreview(null)
    setPreviewEnded(false)
    try {
      v.currentTime = Math.max(0, Number(t) || 0)
    } catch (e) {
      // ignore
    }
  }, [])

  const handleTimeUpdate = useCallback(() => {
    const v = videoRef.current
    if (!v) return
    const t = v.currentTime
    setPlayerTime(t)
    const range = previewRef.current
    if (!range) return
    if (t >= range.end - 0.01) {
      if (!v.paused) v.pause()
      if (!previewEnded) setPreviewEnded(true)
    } else if (t < range.start - 1.5) {
      setPreview(null)
      setPreviewEnded(false)
    }
  }, [previewEnded])

  const getPlayerTime = useCallback(() => (videoRef.current ? videoRef.current.currentTime : 0), [])

  // ---- Derived data -----------------------------------------------------------------
  const video = session && session.video
  const duration = (video && video.duration) || 0
  const languages = (health && health.languages) || DEFAULT_LANGUAGES
  const approvedClips = useMemo(() => clips.filter((c) => c.status === 'approved'), [clips])
  const transcript = session && session.transcript
  const source = session && session.source
  const pendingSuggestWork = useMemo(
    () => clips.some((c) => c.status !== 'pending'),
    [clips]
  )
  const healthOk = !!(health && health.ok)
  const healthMissing = useMemo(() => {
    if (!health) return []
    const missing = []
    if (health.ffmpeg_available === false) missing.push('FFmpeg')
    if (health.ffprobe_available === false) missing.push('FFprobe')
    if (health.whisper_available === false) missing.push('Whisper (faster-whisper)')
    return missing
  }, [health])

  const audioSummary = useMemo(() => {
    if (!video) return '—'
    const streams = video.audio_streams || []
    if (streams.length === 0) return 'No audio stream'
    const a = streams[0]
    const base = `${(a.codec || 'audio').toUpperCase()} · ${a.sample_rate ? `${Math.round(a.sample_rate / 100) / 10} kHz` : '—'} · ${a.channels || '?'} ch`
    return streams.length > 1 ? `${base} (+${streams.length - 1} more)` : base
  }, [video])

  const pickerInitialPath = useMemo(() => {
    if (!source || !source.path) return ''
    const idx = Math.max(source.path.lastIndexOf('\\'), source.path.lastIndexOf('/'))
    return idx > 0 ? source.path.slice(0, idx) : source.path
  }, [source])

  // -----------------------------------------------------------------------------------
  // Render
  // -----------------------------------------------------------------------------------
  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-mark" aria-hidden="true">
            <svg viewBox="0 0 32 32" width="26" height="26">
              <rect width="32" height="32" rx="8" fill="#2557d6" />
              <path d="M12 9.5v13l10-6.5z" fill="#fff" />
            </svg>
          </div>
          <div>
            <h1>ClipStudio</h1>
            <p className="muted small">Local video clipping assistant — transcribe, review, approve, export.</p>
          </div>
        </div>
        <div className="status-chips">
          <span className={`chip status-chip ${health && health.ffmpeg_available ? 'chip-ok' : 'chip-bad'}`} title={health ? `FFmpeg: ${health.ffmpeg_path || 'not found'}` : ''}>
            {health && health.ffmpeg_available ? '✓' : '✗'} FFmpeg
          </span>
          <span className={`chip status-chip ${health && health.whisper_available ? 'chip-ok' : 'chip-bad'}`} title={health ? `Whisper: ${health.whisper_engine || 'whisper'} model ${health.whisper_model || ''} (${health.whisper_compute || 'CPU'})` : ''}>
            {health && health.whisper_available ? '✓' : '✗'} Whisper {(health && health.whisper_model) || ''}
          </span>
          <span className="chip status-chip chip-local" title="The server only listens on 127.0.0.1. Nothing is uploaded.">Local only · 127.0.0.1</span>
        </div>
      </header>

      {health && (health.error || healthMissing.length > 0) && (
        <div className="alert alert-error" style={{ marginBottom: 16 }}>
          <strong>Environment problem:</strong>{' '}
          {health.error
            ? health.error
            : `Missing required tools: ${healthMissing.join(', ')}. Transcription/export will not work until these are available on PATH.`}
          {health && health.whisper_error && health.whisper_available === false ? ` (${health.whisper_error})` : ''}
        </div>
      )}

      {!session && (
        <div className="panel welcome">
          <h2>Select a video to begin</h2>
          <p className="muted">
            Choose a video file from this computer. It is opened read-only and is never modified.
          </p>
          {loadError && <div className="alert alert-warn">{loadError}</div>}
          {defaultPath && (
            <p className="muted small">Default source checked: <span className="mono">{defaultPath}</span></p>
          )}
          {candidates.length > 0 && (
            <div className="welcome-list">
              <div className="mini-label">Videos found in the workspace folder</div>
              {candidates.map((c) => (
                <button key={c.path} className="picker-row welcome-row" onClick={() => selectVideo(c.path)} disabled={!!selectingPath}>
                  <span className="picker-tag tag-video">VIDEO</span>
                  <span className="picker-name">{c.name}</span>
                  <span className="picker-size muted">{fmtBytes(c.size)}</span>
                </button>
              ))}
            </div>
          )}
          {health && health.yt_dlp_available && (
            <div className="welcome-list" style={{ marginTop: 12 }}>
              <div className="mini-label">Paste a YouTube link</div>
              <div style={{ marginBottom: 8 }}>
                <input
                  type="text"
                  ref={inputRef => { youtubeUrlRef.current = inputRef; }}
                  value={youtubeUrl}
                  onChange={(e) => setYoutubeUrl(e.target.value)}
                  placeholder="https://www.youtube.com/watch?v=..."
                  className="input-youtube"
                />
              </div>
              <button
                className="btn btn-primary"
                onClick={() => downloadYoutube()}
                disabled={!!selectingPath || !youtubeUrl.trim()}
              >
                {suggestBusy ? 'Downloading…' : 'Download & Select'}
              </button>
              {suggestBusy && <span className="muted small">Starting background job…</span>}
            </div>
          )}
          {lastDownloadedVideo && (
            <div className="welcome-list" style={{ marginTop: 12, borderTop: '1px solid var(--line)', paddingTop: 12 }}>
              <div className="mini-label">Recently downloaded</div>
              <div style={{ marginBottom: 8 }}>
                <h4>{lastDownloadedVideo.title || 'Unknown title'}</h4>
                <p className="muted small">Duration: {lastDownloadedVideo.duration ? `${Math.round(lastDownloadedVideo.duration / 60)}:${String(Math.round(lastDownloadedVideo.duration) % 60).padStart(2, '0')} min` : 'Unknown duration'}</p>
              </div>
              <button
                className="btn btn-primary"
                style={{ width: '100%' }}
                onClick={() => selectVideo(lastDownloadedVideo.path)}
              >
                Use this video
              </button>
              <button
                className="btn"
                style={{ width: '100%', marginTop: 8 }}
                onClick={() => setLastDownloadedVideo(null)}
              >
                Skip — continue browsing
              </button>
            </div>
          )}
          <div style={{ marginTop: 16 }}>
            <button className="btn btn-primary" onClick={() => setPickerOpen(true)}>Browse for a video…</button>
          </div>
          {selectingPath && <p className="muted small" style={{ marginTop: 10 }}>Opening {selectingPath}…</p>}
        </div>
      )}

      {session && video && (
        <div className="main-grid">
          {/* ------------------------------ Left column ------------------------------ */}
          <aside className="side-col">
            <section className="panel source-panel">
              <div className="panel-head">
                <div>
                  <div className="step-kicker">Step 1</div>
                  <h2>Source video</h2>
                </div>
                <span className="chip chip-readonly">Read-only</span>
              </div>

              <div className="video-wrap">
                <video
                  ref={videoRef}
                  key={session.key}
                  className="video-el"
                  src={`/api/video/stream?v=${session.key}`}
                  controls
                  preload="metadata"
                  onTimeUpdate={handleTimeUpdate}
                />
                {preview && (
                  <div className={`preview-badge${previewEnded ? ' ended' : ''}`}>
                    <span>
                      Previewing clip {pad2(preview.number)} · {fmtClock(preview.start, true)} → {fmtClock(preview.end, true)}
                      {previewEnded ? ' · finished' : ''}
                    </span>
                    <button className="badge-btn" onClick={stopPreview}>Stop preview</button>
                  </div>
                )}
              </div>

              {duration > 0 && (
                <div className="timeline" aria-label="Clip timeline">
                  <div className="timeline-track" />
                  {clips.map((c) => {
                    const left = Math.max(0, Math.min(100, (c.start / duration) * 100))
                    const width = Math.max(0.4, Math.min(100 - left, ((c.end - c.start) / duration) * 100))
                    return (
                      <button
                        key={c.id}
                        className={`tl-clip tl-${c.status}${preview && preview.clipId === c.id ? ' tl-active' : ''}`}
                        style={{ left: `${left}%`, width: `${width}%` }}
                        title={`Clip ${pad2(c.number)} · ${fmtClock(c.start)} → ${fmtClock(c.end)} · ${c.status}`}
                        onClick={() => previewClip({ id: c.id, number: c.number, start: c.start, end: c.end })}
                        aria-label={`Preview clip ${c.number}`}
                      />
                    )
                  })}
                  <div className="tl-playhead" style={{ left: `${duration ? Math.min(100, (playerTime / duration) * 100) : 0}%` }} />
                </div>
              )}
              {clips.length > 0 && (
                <div className="timeline-legend muted small">
                  <span><i className="sw sw-pending" /> pending</span>
                  <span><i className="sw sw-approved" /> approved</span>
                  <span><i className="sw sw-rejected" /> rejected</span>
                  <span className="legend-time mono">{fmtClock(playerTime, true)} / {fmtClock(duration)}</span>
                </div>
              )}

              <div className="source-name" title={source.path}>{source.filename}</div>

              {notice && <div className="alert alert-warn small" style={{ marginTop: 10 }}>{notice}</div>}

              <dl className="meta-grid">
                <div><dt>Duration</dt><dd>{humanTime(video.duration)}</dd></div>
                <div><dt>Resolution</dt><dd>{video.video.width} × {video.video.height}</dd></div>
                <div><dt>Frame rate</dt><dd>{fmtFps(video.video.fps)}</dd></div>
                <div><dt>File size</dt><dd>{fmtBytes(video.size_bytes)}</dd></div>
                <div><dt>Video codec</dt><dd>{String(video.video.codec || '—').toUpperCase()}{video.video.bit_rate ? ` · ${Math.round(video.video.bit_rate / 1000)} kbps` : ''}</dd></div>
                <div><dt>Audio</dt><dd>{audioSummary}</dd></div>
                <div className="meta-wide"><dt>Full path</dt><dd className="mono path-text">{source.path}</dd></div>
              </dl>

              {!video.has_audio && (
                <div className="alert alert-warn small" style={{ marginTop: 10 }}>
                  This video has no audio stream. It can be exported as video only, but it cannot be transcribed and no audio will be added.
                </div>
              )}

              <div className="source-actions">
                <button className="btn" onClick={() => setPickerOpen(true)} disabled={anyJobRunning} title={anyJobRunning ? 'Wait for the current task to finish' : ''}>
                  Change video…
                </button>
                <span className="muted small">The source file is never moved, renamed or written to.</span>
              </div>
            </section>
          </aside>

          {/* ------------------------------ Right column ----------------------------- */}
          <main className="work-col">
            <TranscriptPanel
              transcript={transcript}
              languages={languages}
              language={language}
              setLanguage={setLanguage}
              onTranscribe={startTranscribe}
              onCancelJob={cancelJob}
              onDismissJob={dismissJob}
              job={job}
              activeJob={activeJob}
              hasSuggestions={clips.length > 0}
              onSeek={seekTo}
              whisperModel={health && health.whisper_model}
            />

            <section className="panel" id="suggestions">
              <div className="panel-head">
                <div>
                  <div className="step-kicker">Step 3</div>
                  <h2>Clip suggestions</h2>
                </div>
                {clips.length > 0 && <span className="chip">{clips.length} suggestion{clips.length === 1 ? '' : 's'}</span>}
              </div>
              <p className="muted small hint">
                Five 30–60 second segments are picked from the transcript using local heuristics (strong opening,
                insight, complete sentences, speech density, topic focus). These are recommendations to review —
                nothing is cut or exported until you approve a clip.
              </p>
              <div className="suggest-actions">
                <button
                  className="btn btn-primary"
                  onClick={generateSuggestions}
                  disabled={!hasTranscript || anyJobRunning || suggestBusy}
                >
                  {suggestBusy ? 'Analysing transcript…' : clips.length > 0 ? 'Regenerate clip suggestions' : 'Suggest 5 clips'}
                </button>
                {!hasTranscript && <span className="muted small">Transcribe the video first.</span>}
                {transcript && clips.length === 0 && (
                  <span className="muted small">Transcript ready ({transcript.segment_count} segments).</span>
                )}
                {suggestionMessage && <span className="muted small">{suggestionMessage}</span>}
                {pendingSuggestWork && clips.length > 0 && (
                  <span className="muted small">{approvedClips.length} approved · {clips.filter((c) => c.status === 'rejected').length} rejected</span>
                )}
              </div>

              {clips.length > 0 && (
                <div className="clips-list">
                  {clips.map((clip) => (
                    <ClipCard
                      key={clip.id}
                      clip={clip}
                      videoDuration={duration}
                      minTarget={(health && health.limits && health.limits.min_clip_seconds) || 30}
                      maxTarget={(health && health.limits && health.limits.max_clip_seconds) || 60}
                      disabled={anyJobRunning}
                      patchClip={patchClip}
                      onPreview={previewClip}
                      previewing={!!(preview && preview.clipId === clip.id)}
                      getPlayerTime={getPlayerTime}
                    />
                  ))}
                </div>
              )}
            </section>

            <ExportPanel
              clips={clips}
              approved={approvedClips}
              onExport={() => runExport('ask')}
              job={job}
              exportResult={exportResult}
              disabled={anyJobRunning}
              clipsDir={health && health.paths ? health.paths.clips : ''}
              onDismissJob={dismissJob}
            />
          </main>
        </div>
      )}

      <footer className="footer muted small">
        <span>ClipStudio runs only on this computer (127.0.0.1).</span>
        {health && health.paths && (
          <span className="footer-paths">
            Transcripts: <span className="mono">{health.paths.transcripts}</span> · Clips: <span className="mono">{health.paths.clips}</span> · Logs: <span className="mono">{health.paths.logs}</span>
          </span>
        )}
      </footer>

      <FilePicker
        open={pickerOpen}
        initialPath={pickerInitialPath}
        onClose={() => setPickerOpen(false)}
        onSelect={(path) => selectVideo(path)}
      />

      {conflict && (
        <div className="modal-backdrop" onMouseDown={() => setConflict(null)} role="presentation">
          <div className="modal conflict-modal" onMouseDown={(e) => e.stopPropagation()} role="dialog" aria-modal="true" aria-label="Existing files">
            <div className="modal-head">
              <div>
                <h3>Some export files already exist</h3>
                <p className="muted small">{conflict.message}</p>
              </div>
              <button className="icon-btn" onClick={() => setConflict(null)} aria-label="Close">×</button>
            </div>
            <ul className="conflict-list">
              {conflict.conflicts.map((c) => (
                <li key={c.path}><strong className="mono">{c.filename}</strong> <span className="muted small mono">{c.path}</span></li>
              ))}
            </ul>
            <p className="muted small">
              Nothing has been overwritten. Choose <strong>Save with unique names</strong> to keep existing files (new files get
              names like <span className="mono">clip_01_2.mp4</span>), or <strong>Overwrite</strong> to replace only the files listed above.
            </p>
            <div className="modal-foot">
              <button className="btn" onClick={() => setConflict(null)}>Cancel</button>
              <button className="btn" onClick={() => runExport('unique')}>Save with unique names</button>
              <button className="btn btn-danger" onClick={() => runExport('overwrite')}>Overwrite existing files</button>
            </div>
          </div>
        </div>
      )}

      {toast && (
        <div className={`toast toast-${toast.type}`} role="status">
          <span>{toast.text}</span>
          <button className="toast-close" onClick={() => setToast(null)} aria-label="Dismiss notification">×</button>
        </div>
      )}
    </div>
  )
}
