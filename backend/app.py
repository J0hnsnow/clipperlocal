"""ClipStudio FastAPI backend (localhost only)."""
from __future__ import annotations

import mimetypes
import os
import platform
import string
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, config, media, transcription, youtube
from .jobs import Job, JobManager
from .logging_setup import get_logger
from .media import (
    ExportVerificationError,
    MediaError,
    SourceError,
    resolve_source_path,
)
from .models import ClipUpdate, ExportRequest, SelectVideoRequest, TranscribeRequest, YouTubeDownloadRequest
from .state import SessionStore
from .suggestions import suggest_clips

log = get_logger("clipstudio.app")

config.ensure_dirs()

app = FastAPI(title="ClipStudio", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
store = SessionStore()
jobs = JobManager()


def _err(status: int, message: str, **extra):
    detail = {"message": message, **extra} if extra else message
    raise HTTPException(status_code=status, detail=detail)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@app.on_event("startup")
def _startup() -> None:
    config.ensure_dirs()
    st = config.tool_status()
    wh_ok, wh_err = config.whisper_available()
    log.info(
        "ClipStudio %s starting | workspace=%s | ffmpeg=%s | ffprobe=%s | whisper=%s | clips=%s",
        __version__, config.DATA_ROOT, st["ffmpeg_available"], st["ffprobe_available"],
        "faster-whisper" if wh_ok else f"unavailable ({wh_err})", config.CLIPS_DIR,
    )


# --------------------------------------------------------------------------- #
# Health / session
# --------------------------------------------------------------------------- #
@app.get("/api/health")
def health() -> dict:
    wh_ok, wh_err = config.whisper_available()
    tools = config.tool_status()
    active = jobs.active_job()
    return {
        "ok": bool(tools["ffmpeg_available"] and tools["ffprobe_available"] and wh_ok),
        "version": __version__,
        "python": platform.python_version(),
        "ffmpeg_available": tools["ffmpeg_available"],
        "ffprobe_available": tools["ffprobe_available"],
        "yt_dlp_available": tools["yt_dlp_available"],
        "ffmpeg_path": tools["ffmpeg"],
        "ffprobe_path": tools["ffprobe"],
        "whisper_available": wh_ok,
        "whisper_error": wh_err,
        "whisper_engine": "faster-whisper",
        "whisper_model": config.WHISPER_MODEL,
        "whisper_compute": f"{config.WHISPER_DEVICE}/{config.WHISPER_COMPUTE_TYPE}/{config.WHISPER_CPU_THREADS} threads",
        "paths": {
            "workspace": str(config.DATA_ROOT),
            "clips": str(config.CLIPS_DIR),
            "transcripts": str(config.TRANSCRIPTS_DIR),
            "logs": str(config.LOGS_DIR),
        },
        "active_job": active.to_dict() if active else None,
        "languages": [{"code": c, "label": n} for c, n in config.SRT_LANGUAGES],
        "limits": {
            "min_clip_seconds": config.MIN_CLIP_SECONDS,
            "max_clip_seconds": config.MAX_CLIP_SECONDS,
        },
    }


@app.get("/api/session")
def get_session() -> dict:
    """Return the current session, or open the default source (input.mp4) on first use."""
    if store.has_source():
        return {"state": store.public_state()}
    default_path = config.DATA_ROOT / config.DEFAULT_SOURCE_NAME
    try:
        resolved, notice = resolve_source_path(str(default_path))
        probe = media.probe_media(resolved)
        state = store.open_source(resolved, str(default_path), notice, probe)
        return {"state": state, "notice": notice}
    except (SourceError, MediaError) as exc:
        return {
            "state": None,
            "error": str(exc),
            "default_path": str(default_path),
            "candidates": media.default_source_candidates(),
        }


@app.post("/api/video/select")
def select_video(req: SelectVideoRequest) -> dict:
    if jobs.active_job():
        _err(409, "A processing task is running. Wait for it to finish before changing the video.")
    try:
        resolved, notice = resolve_source_path(req.path)
        probe = media.probe_media(resolved)
    except SourceError as exc:
        _err(400, str(exc))
    except MediaError as exc:
        _err(400, str(exc))
    state = store.open_source(resolved, req.path.strip(), notice, probe)
    return {"state": state, "notice": notice}


@app.post("/api/youtube/download")
def download_youtube(req: YouTubeDownloadRequest) -> dict:
    url = (req.url or "").strip()
    if not url:
        _err(400, "Please provide a YouTube URL.")
    if not config.tool_status()["yt_dlp_available"]:
        _err(500, "yt-dlp is not installed. Install it with: python -m pip install yt-dlp")
    try:
        youtube.parse_youtube_url(url)
    except youtube.YouTubeError as exc:
        _err(400, str(exc))
    if jobs.active_job():
        _err(409, "A processing task is running. Wait for it to finish before downloading.")

    out_dir = youtube.DOWNLOAD_FOLDER

    def target(job: Job) -> dict:
        job.log(f"Downloading YouTube video: {url}")
        try:
            job.check_cancel()

            def progress_cb(pct: float, detail_text: str) -> None:
                job.update(progress=pct, stage="Downloading YouTube video",
                           detail=detail_text)

            result = youtube.download_youtube(url, out_dir=out_dir,
                                              progress_cb=progress_cb,
                                              cancel_check=job.check_cancel)
            job.log(f"Downloaded: {result['filename']}")
            try:
                resolved, notice = resolve_source_path(result["path"])
                probe = media.probe_media(resolved)
                state = store.open_source(resolved, result["path"], notice, probe)
            except (SourceError, MediaError) as exc:
                job.log(f"Downloaded but could not select as source: {exc}")
                return {
                    "ok": False,
                    "error": f"Downloaded but could not be selected: {exc}",
                    "path": result["path"],
                    "filename": result["filename"],
                }
            job.log(f"Video selected: {result['filename']}")
            return {
                "ok": True,
                "path": result["path"],
                "filename": result["filename"],
                "title": result.get("title"),
                "duration": result.get("duration"),
                "video_stream_count": result.get("video_stream_count"),
                "audio_stream_count": result.get("audio_stream_count"),
            }
        except youtube.YouTubeError as exc:
            raise youtube.YouTubeError(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            job.log(f"Download failed: {exc}")
            raise exc

    try:
        job = jobs.start("youtube_download", target)
    except Exception as exc:  # noqa: BLE001
        log.exception("YouTube download start failed")
        _err(500, f"Could not start download: {exc}")
    return {"job_id": job.id, "url": url}


# --------------------------------------------------------------------------- #
# Local filesystem browser (for choosing a video on this computer)
# --------------------------------------------------------------------------- #
@app.get("/api/fs/list")
def fs_list(path: str = "") -> dict:
    raw = (path or "").strip().strip('"')
    if not raw:
        roots = []
        try:
            drives = list(os.listdrives()) if hasattr(os, "listdrives") else [f"{c}:\\" for c in string.ascii_uppercase if Path(f"{c}:\\").exists()]
        except OSError:
            drives = []
        for d in drives:
            roots.append({"name": d, "path": d})
        home = Path.home()
        return {"path": "", "parent": None, "roots": roots, "home": str(home), "dirs": [], "files": []}

    p = Path(raw)
    try:
        p = p.resolve()
    except OSError:
        pass
    if not p.exists():
        _err(404, f"Folder not found: {p}")
    if not p.is_dir():
        _err(400, f"Not a folder: {p}")

    dirs: list[dict] = []
    files: list[dict] = []
    try:
        for entry in p.iterdir():
            try:
                if entry.is_dir():
                    dirs.append({"name": entry.name, "path": str(entry)})
                elif entry.is_file() and entry.suffix.lower() in config.VIDEO_EXTS:
                    size = entry.stat().st_size
                    if size > 0:
                        files.append({"name": entry.name, "path": str(entry), "size_bytes": size})
            except OSError:
                continue
    except PermissionError:
        _err(403, f"Permission denied: {p}")
    except OSError as exc:
        _err(400, f"Cannot read folder: {exc}")
    dirs.sort(key=lambda d: d["name"].lower())
    files.sort(key=lambda f: f["name"].lower())
    parent = str(p.parent) if p.parent != p else ""
    return {
        "path": str(p),
        "parent": parent,
        "roots": [],
        "dirs": dirs[:400],
        "dirs_truncated": len(dirs) > 400,
        "files": files[:400],
        "files_truncated": len(files) > 400,
    }


# --------------------------------------------------------------------------- #
# Video streaming (read-only, supports Range for seeking)
# --------------------------------------------------------------------------- #
@app.get("/api/video/stream")
def video_stream(request: Request):
    source = store.source_path()
    if not source or not source.is_file():
        _err(404, "No video is selected.")
    try:
        size = source.stat().st_size
    except OSError as exc:
        _err(404, f"Source video cannot be read: {exc}")

    range_header = request.headers.get("range")
    media_type = mimetypes.guess_type(source.name)[0] or "application/octet-stream"
    headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "no-store",
        "Content-Disposition": "inline",
    }
    if range_header:
        start, end = media.parse_range(range_header, size)
        if start < 0:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        length = end - start + 1
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        headers["Content-Length"] = str(length)
        return StreamingResponse(
            media.iter_file_range(source, start, end),
            status_code=206,
            media_type=media_type,
            headers=headers,
        )
    headers["Content-Length"] = str(size)
    return StreamingResponse(
        media.iter_file_range(source, 0, size - 1),
        status_code=200,
        media_type=media_type,
        headers=headers,
    )


# --------------------------------------------------------------------------- #
# Transcription
# --------------------------------------------------------------------------- #
@app.post("/api/transcribe")
def start_transcription(req: TranscribeRequest) -> dict:
    state = store.public_state()
    if not state:
        _err(400, "Select a video first.")
    source = Path(state["source"]["path"])
    if not source.is_file():
        _err(400, "The selected source video no longer exists on disk.")
    if not config.tool_status()["ffmpeg_available"]:
        _err(500, "FFmpeg is not available. Install FFmpeg and make sure it is on PATH.")
    wh_ok, wh_err = config.whisper_available()
    if not wh_ok:
        _err(500, f"faster-whisper is not available: {wh_err}")
    if jobs.active_job():
        _err(409, "A processing task is already running. Wait for it to finish.")
    language = (req.language or "en").strip().lower()

    def target(job: Job) -> dict:
        job.log(f"Starting transcription (language={language})")
        result = transcription.transcribe_source(job, source, language)
        job.check_cancel()
        job.update(progress=98, stage="Writing SRT transcript", detail="Saving the .srt file")
        srt_path = transcription.write_transcript_srt(result)
        transcript = {
            "srt_path": str(srt_path),
            "srt_filename": srt_path.name,
            "language": result["language"],
            "language_probability": result["language_probability"],
            "requested_language": result["requested_language"],
            "auto_detected": result["auto_detected"],
            "duration": result["duration"],
            "segment_count": result["segment_count"],
            "word_count": result["word_count"],
            "model": result["model"],
            "engine": result["engine"],
            "transcribe_seconds": result["transcribe_seconds"],
            "created_at": _now_iso(),
            "segments": result["segments"],
        }
        store.set_transcript(transcript)
        job.log(f"Transcript saved: {srt_path}")
        job.update(progress=99, stage="Transcription complete", detail=f"Saved {srt_path.name}")
        return {
            "srt_filename": srt_path.name,
            "srt_path": str(srt_path),
            "language": result["language"],
            "language_probability": result["language_probability"],
            "auto_detected": result["auto_detected"],
            "segment_count": result["segment_count"],
            "word_count": result["word_count"],
            "transcribe_seconds": result["transcribe_seconds"],
        }

    try:
        job = jobs.start("transcribe", target)
    except Exception as exc:  # noqa: BLE001
        log.exception("Transcription start failed")
        _err(500, f"Could not start transcription: {exc}")
    return {"job_id": job.id}


@app.get("/api/transcript/download")
def download_transcript():
    meta = store.transcript_meta()
    if not meta or not meta.get("srt_path"):
        _err(404, "No transcript is available yet.")
    path = Path(meta["srt_path"])
    try:
        path = path.resolve()
        path.relative_to(config.TRANSCRIPTS_DIR.resolve())
    except (OSError, ValueError):
        _err(400, "Transcript path is outside the transcripts folder.")
    if not path.is_file():
        _err(404, "The transcript file no longer exists on disk.")
    return FileResponse(path, media_type="application/x-subrip", filename=path.name)


# --------------------------------------------------------------------------- #
# Suggestions / clip review
# --------------------------------------------------------------------------- #
def _transcript_language(tr: dict) -> str:
    """Extract a language code from the transcript metadata (defaults to en)."""
    req = (tr.get("requested_language") or "").strip().lower()
    if req and req != "auto" and req in ("en", "es", "fr", "de", "pt", "it", "nl", "pl", "ru", "tr", "id", "sw", "ar", "hi", "zh", "ja", "ko", "vi", "th", "fil", "ms"):
        return req
    det = (tr.get("language") or "").strip().lower()
    if det and det not in ("und", "auto") and len(det) == 2:
        return det
    return "en"


@app.post("/api/suggestions")
def create_suggestions() -> dict:
    state = store.public_state()
    if not state:
        _err(400, "Select a video first.")
    tr = state.get("transcript")
    if not tr or not tr.get("segments"):
        _err(400, "Run transcription first - clip suggestions are built from the transcript.")
    if jobs.active_job():
        _err(409, "A processing task is already running. Wait for it to finish.")
    try:
        result = suggest_clips(tr["segments"], float(state["video"]["duration"]), count=5, language=_transcript_language(tr))
    except Exception as exc:  # noqa: BLE001
        log.exception("Suggestion engine failed")
        _err(500, f"Clip suggestion failed: {type(exc).__name__}: {exc}")
    store.set_suggestions(result["clips"], result.get("message"))
    log.info("Generated %d clip suggestions for %s", len(result["clips"]), state["source"]["path"])
    return {"clips": result["clips"], "message": result.get("message")}


@app.patch("/api/clips/{clip_id}")
def patch_clip(clip_id: int, req: ClipUpdate) -> dict:
    try:
        clip = store.update_clip(clip_id, req.model_dump(exclude_none=True))
    except ValueError as exc:
        _err(400, str(exc))
    return {"clip": clip}


# --------------------------------------------------------------------------- #
# Export
# --------------------------------------------------------------------------- #
def _resolve_target(clip: dict, on_conflict: str, source: Path) -> tuple[Path, bool]:
    """Return (final path, allow_overwrite) for one approved clip."""
    stem = f"clip_{int(clip['number']):02d}"
    candidate = config.CLIPS_DIR / f"{stem}.mp4"
    if candidate.resolve() == source.resolve():
        candidate = media.unique_output_path(config.CLIPS_DIR, stem)
    if on_conflict == "overwrite":
        return candidate, True
    if on_conflict == "unique":
        return media.unique_output_path(config.CLIPS_DIR, stem), False
    return candidate, False  # "ask": conflicts were already rejected by the endpoint


@app.post("/api/export")
def start_export(req: ExportRequest):
    state = store.public_state()
    if not state:
        _err(400, "Select a video first.")
    approved = store.approved_clips()
    if not approved:
        _err(400, "No approved clips. Review the suggestions and approve at least one clip before exporting.")
    source = Path(state["source"]["path"])
    if not source.is_file():
        _err(400, "The selected source video no longer exists on disk.")
    if not config.tool_status()["ffmpeg_available"] or not config.tool_status()["ffprobe_available"]:
        _err(500, "FFmpeg/FFprobe is not available.")
    if jobs.active_job():
        _err(409, "A processing task is already running. Wait for it to finish.")
    config.CLIPS_DIR.mkdir(parents=True, exist_ok=True)

    if req.on_conflict == "ask":
        conflicts = []
        for clip in approved:
            target = config.CLIPS_DIR / f"clip_{int(clip['number']):02d}.mp4"
            if target.exists():
                conflicts.append({
                    "clip_id": clip.get("id"),
                    "number": clip.get("number"),
                    "filename": target.name,
                    "path": str(target),
                })
        if conflicts:
            _err(
                409,
                "Some export files already exist. Choose whether to overwrite them or save with unique names.",
                conflicts=conflicts,
            )

    video_duration = float(state["video"]["duration"])
    source_name = state["source"]["filename"]

    def target(job: Job) -> dict:
        job.log(f"Starting export of {len(approved)} approved clip(s) from {source_name}")
        try:
            source_probe = media.probe_media(source)
        except MediaError as exc:
            raise MediaError(f"Cannot inspect the source video before export: {exc}") from exc
        job.log(
            "Source streams: video=" + str(source_probe["video_stream_count"])
            + " audio=" + str(source_probe["audio_stream_count"])
            + " (" + ", ".join(f"{a.get('codec')} {a.get('sample_rate')}Hz {a.get('channels')}ch" for a in source_probe["audio_streams"]) + ")"
        )

        results: list[dict] = []
        n = len(approved)
        for idx, clip in enumerate(approved):
            job.check_cancel()
            start = float(clip["start"])
            end = min(float(clip["end"]), video_duration)
            duration = end - start
            base_pct = idx / n * 100.0
            span = 100.0 / n

            final_path, allow_overwrite = _resolve_target(clip, req.on_conflict, source)
            job.update(
                progress=base_pct,
                stage=f"Exporting clip {int(clip['number']):02d} ({idx + 1} of {n})",
                detail=f"{clip['start']:.2f}s -> {clip['end']:.2f}s ({duration:.1f}s) => {final_path.name}",
            )
            job.log(f"Clip {int(clip['number']):02d}: ffmpeg -ss {start:.3f} -t {duration:.3f} -> {final_path}")

            def progress_cb(pct: float) -> None:
                job.update(progress=base_pct + span * (pct / 100.0), detail=f"Encoding {final_path.name}: {pct:.0f}%")

            item: dict = {
                "clip_id": clip.get("id"),
                "number": clip.get("number"),
                "start": round(start, 3),
                "end": round(end, 3),
                "duration": round(duration, 2),
            }
            try:
                outcome = media.export_clip(
                    source, final_path, start, end,
                    progress_cb=progress_cb,
                    allow_overwrite=allow_overwrite,
                    source_probe=source_probe,
                )
                item.update({
                    "ok": True,
                    "filename": outcome["filename"],
                    "output_path": outcome["output_path"],
                    "verification": outcome["verification"],
                })
                job.log(
                    f"Clip {int(clip['number']):02d} exported and verified: {outcome['filename']} "
                    f"(audio correlation={outcome['verification'].get('audio', {}).get('correlation')})"
                )
            except FileExistsError:
                item.update({
                    "ok": False,
                    "filename": final_path.name,
                    "error": "Target file already exists and overwriting was not confirmed.",
                })
                job.log(f"Clip {int(clip['number']):02d} failed: {item['error']}")
            except ExportVerificationError as exc:
                item.update({
                    "ok": False,
                    "filename": final_path.name,
                    "error": str(exc),
                    "verification": exc.verification,
                })
                job.log(f"Clip {int(clip['number']):02d} FAILED verification: {exc}")
            except MediaError as exc:
                item.update({"ok": False, "filename": final_path.name, "error": str(exc)})
                job.log(f"Clip {int(clip['number']):02d} failed: {exc}")
            except Exception as exc:  # noqa: BLE001
                item.update({"ok": False, "filename": final_path.name, "error": f"{type(exc).__name__}: {exc}"})
                job.log(f"Clip {int(clip['number']):02d} failed: {item['error']}")
            results.append(item)
            job.update(progress=base_pct + span)

        succeeded = sum(1 for r in results if r["ok"])
        summary = {
            "ok": succeeded == n,
            "total": n,
            "succeeded": succeeded,
            "failed": n - succeeded,
            "on_conflict": req.on_conflict,
            "finished_at": _now_iso(),
            "clips_dir": str(config.CLIPS_DIR),
            "clips": results,
        }
        store.set_last_export(summary)
        job.log(f"Export finished: {succeeded}/{n} clip(s) exported and verified.")
        job.update(progress=99.5, stage="Export complete",
                   detail=f"{succeeded} of {n} clip(s) exported and verified")
        return summary

    job = jobs.start("export", target)
    return {"job_id": job.id}


@app.get("/api/export/download")
def download_export(name: str):
    name = Path(name).name
    if not name or name != name.strip():
        _err(400, "Invalid file name.")
    path = (config.CLIPS_DIR / name).resolve()
    try:
        path.relative_to(config.CLIPS_DIR.resolve())
    except ValueError:
        _err(400, "Invalid file name.")
    if not path.is_file():
        _err(404, "Exported file not found.")
    return FileResponse(path, media_type="video/mp4", filename=path.name)


# --------------------------------------------------------------------------- #
# Jobs
# --------------------------------------------------------------------------- #
@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    job = jobs.get(job_id)
    if not job:
        _err(404, "Job not found.")
    return job.to_dict()


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict:
    job = jobs.get(job_id)
    if not job:
        _err(404, "Job not found.")
    cancelled = jobs.cancel(job_id)
    return {"ok": cancelled}


@app.get("/api/{rest:path}")
def api_not_found(rest: str):
    return JSONResponse(status_code=404, content={"detail": f"Unknown API endpoint: /api/{rest}"})


# --------------------------------------------------------------------------- #
# Frontend static files
# --------------------------------------------------------------------------- #
if (config.FRONTEND_DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=str(config.FRONTEND_DIST / "assets")), name="assets")


@app.get("/{full_path:path}")
def frontend(full_path: str):
    dist = config.FRONTEND_DIST
    index = dist / "index.html"
    if not index.is_file():
        return JSONResponse(
            status_code=503,
            content={"detail": "Frontend is not built. Run start.ps1 (it builds the frontend) or 'npm run build' in frontend/."},
        )
    # Serve static files from dist when they exist (favicon etc.)
    if full_path:
        candidate = (dist / full_path).resolve()
        try:
            candidate.relative_to(dist.resolve())
            if candidate.is_file():
                return FileResponse(candidate)
        except ValueError:
            pass
    return FileResponse(index, media_type="text/html", headers={"Cache-Control": "no-cache"})
