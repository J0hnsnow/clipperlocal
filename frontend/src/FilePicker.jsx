import { useCallback, useEffect, useRef, useState } from 'react'
import { get } from './api'
import { fmtBytes } from './format'

export default function FilePicker({ open, initialPath, onClose, onSelect }) {
  const [listing, setListing] = useState(null)
  const [pathInput, setPathInput] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const inputRef = useRef(null)

  const load = useCallback(async (path) => {
    setLoading(true)
    setError('')
    try {
      const data = await get('/api/fs/list?path=' + encodeURIComponent(path || ''))
      setListing(data)
      setPathInput(data.path || '')
    } catch (e) {
      setError(e.message || 'Could not read the folder.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!open) return
    setListing(null)
    load(initialPath || '')
    const onKey = (e) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, initialPath, load, onClose])

  if (!open) return null

  const choose = (path) => {
    if (!path || !path.trim()) return
    onSelect(path.trim())
  }

  const submitPath = (e) => {
    e.preventDefault()
    load(pathInput.trim())
  }

  return (
    <div className="modal-backdrop" onMouseDown={onClose} role="presentation">
      <div className="modal file-picker" onMouseDown={(e) => e.stopPropagation()} role="dialog" aria-modal="true" aria-label="Choose a video">
        <div className="modal-head">
          <div>
            <h3>Choose a video on this computer</h3>
            <p className="muted small">Browse folders or paste a path. Videos are opened read-only; nothing is uploaded.</p>
          </div>
          <button className="icon-btn" onClick={onClose} aria-label="Close">×</button>
        </div>

        <form className="picker-path" onSubmit={submitPath}>
          <input
            ref={inputRef}
            value={pathInput}
            onChange={(e) => setPathInput(e.target.value)}
            placeholder="C:\Users\Administrator\Desktop\input.mp4"
            spellCheck={false}
            aria-label="Folder or file path"
          />
          <button type="submit" className="btn btn-sm">Open folder</button>
          <button type="button" className="btn btn-sm btn-primary" onClick={() => choose(pathInput)} disabled={!pathInput.trim()}>
            Use this path
          </button>
        </form>

        <div className="picker-nav">
          <button className="btn btn-sm" onClick={() => load('')} disabled={loading}>Drives</button>
          <button
            className="btn btn-sm"
            onClick={() => listing && listing.parent !== null && load(listing.parent)}
            disabled={loading || !listing || listing.parent === null || listing.path === ''}
          >
            ↑ Up
          </button>
          {listing && listing.path && <span className="picker-current mono">{listing.path}</span>}
        </div>

        {error && <div className="alert alert-error">{error}</div>}

        <div className="picker-body">
          {loading && <div className="picker-empty muted">Loading…</div>}
          {!loading && listing && listing.path === '' && (
            <>
              <div className="picker-section">Drives</div>
              <div className="picker-roots">
                {(listing.roots || []).map((r) => (
                  <button key={r.path} className="root-chip" onClick={() => load(r.path)}>{r.name}</button>
                ))}
                {listing.home && (
                  <button className="root-chip" onClick={() => load(listing.home)} title={listing.home}>Home folder</button>
                )}
              </div>
            </>
          )}
          {!loading && listing && listing.path !== '' && (
            <>
              {(listing.dirs || []).length === 0 && (listing.files || []).length === 0 && (
                <div className="picker-empty muted">This folder is empty.</div>
              )}
              {(listing.dirs || []).length > 0 && (
                <>
                  <div className="picker-section">Folders</div>
                  {listing.dirs.map((d) => (
                    <button key={d.path} className="picker-row" onClick={() => load(d.path)}>
                      <span className="picker-tag tag-dir">DIR</span>
                      <span className="picker-name">{d.name}</span>
                    </button>
                  ))}
                </>
              )}
              {(listing.files || []).length > 0 && (
                <>
                  <div className="picker-section">Videos</div>
                  {listing.files.map((f) => (
                    <button key={f.path} className="picker-row" onClick={() => choose(f.path)} title={f.path}>
                      <span className="picker-tag tag-video">MP4</span>
                      <span className="picker-name">{f.name}</span>
                      <span className="picker-size muted">{fmtBytes(f.size_bytes)}</span>
                    </button>
                  ))}
                </>
              )}
              {(listing.dirs_truncated || listing.files_truncated) && (
                <div className="muted small" style={{ padding: '8px 4px' }}>Some entries are hidden because this folder is very large. Paste a path above to go directly to a file.</div>
              )}
            </>
          )}
        </div>

        <div className="modal-foot">
          <span className="muted small">Tip: a folder containing a single video (like <span className="mono">input.mp4</span>) can be used directly with “Use this path”.</span>
          <button className="btn" onClick={onClose}>Cancel</button>
        </div>
      </div>
    </div>
  )
}
