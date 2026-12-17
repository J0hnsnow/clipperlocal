"""YouTube video download via yt-dlp.

Downloads are run as a background job through the JobManager. Each download
writes to ``DATA_ROOT / "youtube"`` and returns the path to the downloaded
file so the caller can select it as the ClipStudio source video.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Callable, Optional

from . import config
from .logging_setup import get_logger

log = get_logger("clipstudio.youtube")

DOWNLOAD_FOLDER = config.DATA_ROOT / "youtube"

YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "music.youtube.com"}


class YouTubeError(RuntimeError):
    """Raised when yt-dlp cannot download the requested URL."""


def parse_youtube_url(url: str) -> None:
    """Validate that *url* looks like a YouTube link. Raises YouTubeError if not."""
    from urllib.parse import parse_qs, urlparse
    try:
        parsed = urlparse(url.strip())
    except Exception as exc:
        raise YouTubeError(f"Invalid URL: {exc}") from exc
    host = parsed.netloc.lower()
    if host in YOUTUBE_HOSTS or host.endswith("youtube.com") or host.endswith("youtu.be"):
        if host == "youtu.be":
            if not parsed.path or parsed.path == "/":
                raise YouTubeError("Not a valid YouTube video link.")
            return
        if parsed.path in ("/watch", "/embed/", "/v/", "/live/"):
            qs = parse_qs(parsed.query)
            if "v" in qs:
                return
            if parsed.path == "/live/" and parsed.path.strip("/"):
                return
            raise YouTubeError("Could not find a video ID in the YouTube link.")
        if "/shorts/" in parsed.path:
            return
        raise YouTubeError("Unsupported YouTube page — use a watch, shorts, embed or youtu.be link.")
    raise YouTubeError("Not a YouTube URL. Paste a youtube.com or youtu.be link.")


def fmt_bytes(n: int | float) -> str:
    """Human readable byte count."""
    units = ["B", "KB", "MB", "GB", "TB"]
    size = float(n)
    for u in units:
        if size < 1024.0:
            return f"{size:.1f} {u}"
        size /= 1024.0
    return f"{size:.1f} PB"


def download_youtube(url: str, out_dir: Path = DOWNLOAD_FOLDER,
                     progress_cb: Optional[Callable[[float, str], None]] = None,
                     cancel_check: Optional[Callable[[], None]] = None) -> dict:
    """Download a YouTube video to ``out_dir`` using the yt-dlp Python API.

    Returns a dict with ``path`` (downloaded file), ``title``, ``duration``
    and ``filename``. Raises YouTubeError on failure.
    """
    try:
        import yt_dlp
    except ImportError as exc:
        raise YouTubeError("yt-dlp is not installed. Run: python -m pip install yt-dlp") from exc

    out_dir.mkdir(parents=True, exist_ok=True)

    class _Logger:
        def debug(self, msg):  # noqa: N802
            if msg and not msg.startswith("[debug]"):
                log.info("yt-dlp: %s", msg)

        def info(self, msg):  # noqa: N802
            log.info("yt-dlp: %s", msg)

        def warning(self, msg):  # noqa: N802
            log.warning("yt-dlp: %s", msg)

        def error(self, msg):  # noqa: N802
            log.error("yt-dlp: %s", msg)

    def _hook(d: dict) -> None:
        if cancel_check:
            cancel_check()
        if not progress_cb:
            return
        status = d.get("status")
        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes") or 0
            pct = (done / total * 100.0) if total else 0.0
            speed = d.get("speed") or 0
            progress_cb(pct, f"Downloading {fmt_bytes(done)} of {fmt_bytes(total)} ({fmt_bytes(speed)}/s)")
        elif status == "finished":
            progress_cb(100.0, "Download finished — merging audio/video…")

    ydl_opts = {
        "format": "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
        "merge_output_format": "mp4",
        "outtmpl": str(out_dir / "%(title)s.%(ext)s"),
        "noplaylist": True,
        "progress_hooks": [_hook],
        "logger": _Logger(),
        "quiet": True,
        "no_warnings": False,
        "socket_timeout": 30,
    }

    log.info("Starting yt-dlp download: %s -> %s", url, out_dir)
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except yt_dlp.utils.DownloadError as exc:
        raise YouTubeError(f"yt-dlp could not download this video: {exc}") from exc
    except Exception as exc:  # noqa: BLE001
        raise YouTubeError(f"Download failed: {type(exc).__name__}: {exc}") from exc

    if info is None:
        raise YouTubeError("yt-dlp returned no video information.")
    if "entries" in info:
        entries = list(info["entries"])
        if not entries:
            raise YouTubeError("yt-dlp returned no downloadable entries.")
        info = entries[0]

    requested_path = info.get("requested_downloads") or []
    filepath = None
    for rd in requested_path:
        if rd.get("filepath"):
            filepath = Path(rd["filepath"])
            break
    if filepath is None:
        # Fall back: prepare_filename gives the expected final path.
        with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
            filepath = Path(ydl.prepare_filename(info))
            # merged mp4 may differ in extension
            if not filepath.exists():
                filepath = filepath.with_suffix(".mp4")

    if not filepath.exists():
        # Last resort: newest video file in out_dir.
        candidates = sorted(
            [f for f in out_dir.iterdir()
             if f.is_file() and f.suffix.lower() in config.VIDEO_EXTS and f.stat().st_size > 0],
            key=lambda f: f.stat().st_mtime, reverse=True,
        )
        if not candidates:
            raise YouTubeError("yt-dlp reported success but no video file was found in the output folder.")
        filepath = candidates[0]

    return {
        "path": str(filepath),
        "filename": filepath.name,
        "title": info.get("title") or filepath.stem,
        "duration": float(info.get("duration") or 0),
        "size_bytes": filepath.stat().st_size,
        "video_stream_count": 1,
        "audio_stream_count": 1,
        "id": info.get("id"),
        "uploader": info.get("uploader"),
    }


def _probe(path: Path) -> dict:
    """Light probe using ffprobe if available; returns best-effort metadata."""
    ffprobe = config.FFPROBE
    if not ffprobe or not Path(ffprobe).exists():
        return {}
    try:
        out = subprocess.run(
            [ffprobe, "-v", "quiet", "-print_format", "json",
             "-show_format", "-show_streams", str(path)],
            capture_output=True, text=True, timeout=30,
        )
        if out.returncode != 0:
            return {}
        data = json.loads(out.stdout)
        fmt = data.get("format", {})
        streams = data.get("streams", [])
        video_count = sum(1 for s in streams if s.get("codec_type") == "video")
        audio_count = sum(1 for s in streams if s.get("codec_type") == "audio")
        return {
            "title": fmt.get("tags", {}).get("title") or path.stem,
            "duration": float(fmt.get("duration") or 0),
            "video_stream_count": video_count,
            "audio_stream_count": audio_count,
        }
    except Exception:  # pragma: no cover - best effort only
        return {}