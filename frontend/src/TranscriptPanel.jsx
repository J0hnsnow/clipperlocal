import { memo, useMemo, useState } from 'react'
import JobProgress from './JobProgress.jsx'
import { fmtClock, fmtConfidence, languageLabel } from './format.js'

function TranscriptPanel({
  transcript,
  languages,
  language,
  setLanguage,
  onTranscribe,
  onCancelJob,
  onDismissJob,
  job,
  activeJob,
  hasSuggestions,
  onSeek,
  whisperModel,
}) {
  const [query, setQuery] = useState('')

  const filtered = useMemo(() => {
    const segs = (transcript && transcript.segments) || []
    const q = query.trim().toLowerCase()
    if (!q) return segs
    return segs.filter((s) => s.text.toLowerCase().includes(q))
  }, [transcript, query])

  const running = activeJob && activeJob.kind === 'transcribe'
  const disabled = !!activeJob

  const handleTranscribe = () => {
    if (transcript && hasSuggestions) {
      const ok = window.confirm(
        'Transcribing again replaces the current transcript and clears the existing clip suggestions, edits and approvals. Continue?'
      )
      if (!ok) return
    }
    onTranscribe()
  }

  return (
    <section className="panel" id="transcript">
      <div className="panel-head">
        <div>
          <div className="step-kicker">Step 2</div>
          <h2>Transcription</h2>
        </div>
        {transcript && <span className="chip chip-green">SRT ready</span>}
      </div>

      <div className="tr-controls">
        <label className="field-inline">
          <span>Spoken language</span>
          <select value={language} onChange={(e) => setLanguage(e.target.value)} disabled={running}>
            {(languages || []).map((l) => (
              <option key={l.code} value={l.code}>{l.label}</option>
            ))}
          </select>
        </label>
        <button className="btn btn-primary" onClick={handleTranscribe} disabled={disabled}>
          {running ? 'Transcribing…' : transcript ? 'Re-transcribe' : 'Transcribe with local Whisper'}
        </button>
      </div>

      <p className="muted small hint">
        Local Whisper ({whisperModel || 'small'}, CPU) only recognizes speech and writes text — it never changes the audio.
        Pick the language actually spoken in the video: auto-detect can choose the wrong language on some recordings.
        Transcription starts only when you click the button, and a long video can take a while on CPU.
      </p>

      {job && job.kind === 'transcribe' && (
        <JobProgress job={job} onCancel={onCancelJob} onDismiss={onDismissJob} />
      )}

      {transcript && (
        <>
          <div className="tr-meta">
            <span className="chip">
              Language: <strong>{languageLabel(transcript.language, languages)}</strong>
              {transcript.auto_detected
                ? ` (auto-detected${transcript.language_probability != null ? `, ${fmtConfidence(transcript.language_probability)}` : ''})`
                : ' (selected)'}
            </span>
            <span className="chip">{transcript.segment_count} segments</span>
            <span className="chip">{transcript.word_count} words</span>
            <span className="chip">Whisper {transcript.model}</span>
            <span className="chip">Saved as {transcript.srt_filename}</span>
          </div>

          <div className="tr-actions">
            <a className="btn btn-sm btn-primary" href="/api/transcript/download" download={transcript.srt_filename}>
              Download .srt
            </a>
            <input
              className="tr-search"
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Filter transcript text…"
              aria-label="Filter transcript text"
            />
            <span className="muted small">{query.trim() ? `${filtered.length} of ${transcript.segments.length} segments` : `${transcript.segments.length} segments`}</span>
          </div>

          <div className="transcript-list" tabIndex={0}>
            {filtered.length === 0 && <div className="muted small" style={{ padding: 12 }}>No transcript segments match “{query}”.</div>}
            {filtered.map((seg, i) => (
              <div className="tr-row" key={`${seg.start}-${i}`}>
                <button
                  className="ts-btn mono"
                  onClick={() => onSeek(seg.start)}
                  title="Jump the video player to this moment"
                >
                  {fmtClock(seg.start, true)}
                </button>
                <span className="tr-text">{seg.text}</span>
              </div>
            ))}
          </div>
        </>
      )}
    </section>
  )
}

export default memo(TranscriptPanel)
