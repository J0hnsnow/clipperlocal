"""FFmpeg / FFprobe helpers, source resolution, streaming and audio verification.

Safety notes
------------
* All subprocess calls use argument lists with ``shell=False``.
* The source video is only ever opened for reading.
* Exports map the first original video stream and the first original audio
  stream (``-map 0:v:0 -map 0:a:0?``) and never apply audio filters.
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import time
import uuid
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator, Optional

from . import config
from .logging_setup import get_logger

log = get_logger("clipstudio.media")

AUDIO_CORRELATION_THRESHOLD = 0.85
AUDIO_RMS_TOLERANCE_DB = 4.0
AUDIO_SAMPLE_RATE = 8000
ENVELOPE_WINDOW = 0.1  # seconds


class SourceError(ValueError):
    """Raised when a user supplied path cannot be used as a source video."""


class MediaError(RuntimeError):
    """Raised when FFmpeg / FFprobe fails."""


class ExportVerificationError(RuntimeError):
    """Raised when the exported clip fails source-audio preservation checks."""

    def __init__(self, message: str, verification: dict):
        super().__init__(message)
        self.verification = verification


# --------------------------------------------------------------------------- #
# Tool checks
# --------------------------------------------------------------------------- #
def require_tools() -> None:
    st = config.tool_status()
    missing = []
    if not st["ffmpeg_available"]:
        missing.append("ffmpeg")
    if not st["ffprobe_available"]:
        missing.append("ffprobe")
    if missing:
        raise MediaError(
            "Required tools not found on PATH: " + ", ".join(missing)
            + ". Install FFmpeg and make sure ffmpeg.exe and ffprobe.exe are accessible."
        )


def _run(cmd: list[str], timeout: int = 120) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=False,
            stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError as exc:
        raise MediaError(f"Executable not found: {cmd[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise MediaError(f"Command timed out after {timeout}s: {cmd[0]}") from exc


# --------------------------------------------------------------------------- #
# Source resolution
# --------------------------------------------------------------------------- #
def resolve_source_path(raw: str) -> tuple[Path, Optional[str]]:
    """Validate a user supplied path and return (resolved video file, notice).

    A path to a video file is used directly. If the path is a directory that
    contains exactly one video file (this is the case for ``input.mp4`` on this
    machine, which is a folder), that video is used and a notice is returned.
    Anything else raises SourceError with a helpful message.
    """
    if not raw or not raw.strip():
        raise SourceError("No video path was provided.")
    text = raw.strip().strip('"').strip("'")
    p = Path(text)
    if not p.is_absolute():
        p = config.DATA_ROOT / p
    try:
        p = p.resolve()
    except OSError:
        p = Path(os.path.abspath(p))
    if not p.exists():
        raise SourceError(f"Path does not exist: {p}")

    if p.is_dir():
        try:
            entries = list(p.iterdir())
        except OSError as exc:
            raise SourceError(f"Cannot read folder {p}: {exc}") from exc
        videos = sorted(
            [c for c in entries if c.is_file() and c.suffix.lower() in config.VIDEO_EXTS and c.stat().st_size > 0],
            key=lambda c: c.name.lower(),
        )
        if len(videos) == 1:
            notice = (
                f"'{p.name}' is a folder, not a video file. Using the single video inside it: "
                f"{videos[0].name}"
            )
            return videos[0], notice
        if not videos:
            raise SourceError(
                f"'{p}' is a folder and it does not contain any supported video files."
            )
        names = ", ".join(v.name for v in videos[:6])
        raise SourceError(
            f"'{p}' is a folder containing {len(videos)} videos ({names}...). Pick one of the files instead."
        )

    if not p.is_file():
        raise SourceError(f"Not a regular file: {p}")
    if p.suffix.lower() not in config.VIDEO_EXTS:
        raise SourceError(
            f"Unsupported file type '{p.suffix}'. Supported: {', '.join(sorted(config.VIDEO_EXTS))}"
        )
    try:
        if p.stat().st_size == 0:
            raise SourceError("The selected file is empty (0 bytes).")
    except OSError as exc:
        raise SourceError(f"Cannot read file information: {exc}") from exc
    return p, None


def list_videos_in_folder(folder: Path) -> list[Path]:
    try:
        return sorted(
            [c for c in folder.iterdir() if c.is_file() and c.suffix.lower() in config.VIDEO_EXTS],
            key=lambda c: c.name.lower(),
        )
    except OSError:
        return []


def default_source_candidates() -> list[dict]:
    """Possible default sources shown when input.mp4 cannot be resolved."""
    out: list[dict] = []
    for c in list_videos_in_folder(config.DATA_ROOT):
        try:
            out.append({"path": str(c), "name": c.name, "size": c.stat().st_size})
        except OSError:
            continue
    return out


# --------------------------------------------------------------------------- #
# Probing
# --------------------------------------------------------------------------- #
def _parse_fps(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    try:
        if "/" in value:
            num, den = value.split("/", 1)
            den_f = float(den)
            if den_f == 0:
                return None
            f = float(num) / den_f
        else:
            f = float(value)
        return round(f, 3) if f > 0 else None
    except (ValueError, ZeroDivisionError):
        return None


def _safe_float(value) -> Optional[float]:
    try:
        if value is None or value == "N/A":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def probe_media(path: Path) -> dict:
    """Inspect a media file with FFprobe and return a normalized dictionary."""
    require_tools()
    cmd = [
        config.FFPROBE, "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ]
    proc = _run(cmd, timeout=90)
    if proc.returncode != 0:
        raise MediaError(
            "FFprobe could not read this file: "
            + (proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else "unknown error")
        )
    try:
        raw = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise MediaError("FFprobe returned unreadable output.") from exc

    fmt = raw.get("format") or {}
    streams = raw.get("streams") or []
    video_streams = [s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")]
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
    other_streams = [s for s in streams if s.get("codec_type") not in ("video", "audio")]

    duration = _safe_float(fmt.get("duration"))
    if duration is None:
        for s in video_streams + audio_streams:
            duration = _safe_float(s.get("duration"))
            if duration:
                break
    if not video_streams:
        raise MediaError("The file does not contain a video stream.")
    if not duration or duration <= 0:
        raise MediaError("Could not determine the video duration.")

    v0 = video_streams[0]
    fps = _parse_fps(v0.get("avg_frame_rate")) or _parse_fps(v0.get("r_frame_rate"))
    size = None
    try:
        size = Path(path).stat().st_size
    except OSError:
        size = int(_safe_float(fmt.get("size")) or 0)

    audio_info = []
    for a in audio_streams:
        audio_info.append({
            "index": a.get("index"),
            "codec": a.get("codec_name"),
            "sample_rate": int(_safe_float(a.get("sample_rate")) or 0) or None,
            "channels": a.get("channels"),
            "channel_layout": a.get("channel_layout"),
            "bit_rate": int(_safe_float(a.get("bit_rate")) or 0) or None,
            "language": (a.get("tags") or {}).get("language"),
            "duration": _safe_float(a.get("duration")),
        })

    return {
        "path": str(path),
        "filename": Path(path).name,
        "size_bytes": size,
        "duration": round(duration, 3),
        "format_name": fmt.get("format_name"),
        "bit_rate": int(_safe_float(fmt.get("bit_rate")) or 0) or None,
        "video": {
            "index": v0.get("index"),
            "codec": v0.get("codec_name"),
            "profile": v0.get("profile"),
            "width": v0.get("width"),
            "height": v0.get("height"),
            "fps": fps,
            "pix_fmt": v0.get("pix_fmt"),
            "bit_rate": int(_safe_float(v0.get("bit_rate")) or 0) or None,
        },
        "audio_streams": audio_info,
        "has_audio": len(audio_info) > 0,
        "video_stream_count": len(video_streams),
        "audio_stream_count": len(audio_info),
        "other_stream_count": len(other_streams),
    }


# --------------------------------------------------------------------------- #
# Streaming (read-only, byte ranges for <video>)
# --------------------------------------------------------------------------- #
_RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)")


def parse_range(header: Optional[str], file_size: int) -> tuple[int, int]:
    """Return inclusive (start, end) byte offsets for a Range header."""
    if not header:
        return 0, file_size - 1
    m = _RANGE_RE.match(header.strip())
    if not m:
        return 0, file_size - 1
    start_s, end_s = m.group(1), m.group(2)
    if start_s == "" and end_s == "":
        return 0, file_size - 1
    if start_s == "":
        # suffix range: last N bytes
        n = int(end_s)
        start = max(0, file_size - n)
        return start, file_size - 1
    start = int(start_s)
    end = int(end_s) if end_s else file_size - 1
    end = min(end, file_size - 1)
    if start > end or start >= file_size:
        return -1, -1
    return start, end


def iter_file_range(path: Path, start: int, end: int, chunk_size: int = 512 * 1024) -> Iterator[bytes]:
    remaining = end - start + 1
    with open(path, "rb") as fh:
        fh.seek(start)
        while remaining > 0:
            data = fh.read(min(chunk_size, remaining))
            if not data:
                break
            remaining -= len(data)
            yield data


# --------------------------------------------------------------------------- #
# Audio helpers (used for export verification)
# --------------------------------------------------------------------------- #
def _decode_pcm(path: Path, start: float, duration: float, sr: int = AUDIO_SAMPLE_RATE):
    import numpy as np

    cmd = [
        config.FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "error",
        "-ss", f"{max(0.0, start):.3f}", "-i", str(path),
        "-t", f"{max(0.05, duration):.3f}",
        "-vn", "-map", "0:a:0", "-ac", "1", "-ar", str(sr), "-f", "s16le", "pipe:1",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=180, shell=False, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        raise MediaError("Timed out while decoding audio for verification.") from exc
    if proc.returncode != 0:
        msg = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise MediaError("Audio decode failed: " + (msg[-1] if msg else "unknown error"))
    if not proc.stdout:
        return np.zeros(0, dtype=np.float32)
    return np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def _envelope(samples, sr: int = AUDIO_SAMPLE_RATE, win: float = ENVELOPE_WINDOW):
    import numpy as np

    n = int(sr * win)
    frames = len(samples) // n
    if frames < 3:
        return None
    arr = samples[: frames * n].reshape(frames, n)
    return np.sqrt(np.mean(arr * arr, axis=1) + 1e-12)


def _rms_db(samples) -> Optional[float]:
    import numpy as np

    if samples is None or len(samples) == 0:
        return None
    rms = float(np.sqrt(np.mean(samples.astype(np.float64) ** 2) + 1e-12))
    if rms <= 1e-6:
        return -120.0
    return round(20.0 * math.log10(rms), 2)


def compare_audio(source: Path, source_start: float, clip: Path, clip_start: float, duration: float) -> dict:
    """Compare the source segment audio with the exported clip audio.

    The source segment and the exported clip are decoded to 8 kHz mono PCM.
    A 100 ms RMS envelope is computed for both and correlated. Re-encoding the
    same audio (AAC -> AAC) keeps the envelope nearly identical (correlation
    close to 1), while replaced/dubbed/silent/generated audio does not.
    """
    import numpy as np

    out = {
        "checked": False,
        "correlation": None,
        "rms_source_db": None,
        "rms_clip_db": None,
        "rms_diff_db": None,
        "source_decoded_seconds": 0.0,
        "clip_decoded_seconds": 0.0,
        "error": None,
    }
    try:
        src = _decode_pcm(source, source_start, duration)
        clp = _decode_pcm(clip, clip_start, duration)
    except MediaError as exc:
        out["error"] = str(exc)
        return out

    sr = AUDIO_SAMPLE_RATE
    out["source_decoded_seconds"] = round(len(src) / sr, 3)
    out["clip_decoded_seconds"] = round(len(clp) / sr, 3)
    out["rms_source_db"] = _rms_db(src)
    out["rms_clip_db"] = _rms_db(clp)

    if len(clp) < int(sr * 0.5):
        out["error"] = "Exported clip audio is missing or shorter than 0.5 seconds."
        return out
    if out["rms_source_db"] is not None and out["rms_clip_db"] is not None:
        out["rms_diff_db"] = round(abs(out["rms_clip_db"] - out["rms_source_db"]), 2)

    env_src = _envelope(src)
    env_clp = _envelope(clp)
    out["checked"] = True
    if env_src is None or env_clp is None:
        out["note"] = "Segment too short for envelope correlation; RMS level compared instead."
        return out
    n = min(len(env_src), len(env_clp))
    a = env_src[:n].astype(np.float64)
    b = env_clp[:n].astype(np.float64)
    if float(np.std(a)) < 1e-4 or float(np.std(b)) < 1e-4:
        out["note"] = "Near-silent audio; envelope correlation not meaningful, RMS level compared instead."
        return out
    a = a - a.mean()
    b = b - b.mean()
    denom = float(np.sqrt(np.sum(a * a) * np.sum(b * b)))
    corr = float(np.sum(a * b) / denom) if denom > 0 else 0.0
    out["correlation"] = round(corr, 4)
    return out


# --------------------------------------------------------------------------- #
# Export
# --------------------------------------------------------------------------- #
def unique_output_path(folder: Path, stem: str, suffix: str = ".mp4") -> Path:
    """Return a non-existing path: stem.mp4, stem_2.mp4, stem_3.mp4, ..."""
    candidate = folder / f"{stem}{suffix}"
    i = 2
    while candidate.exists():
        candidate = folder / f"{stem}_{i}{suffix}"
        i += 1
    return candidate


def _first_audio_params(source_probe: dict) -> tuple[int | None, int | None]:
    """Return (sample_rate, channels) from the first source audio stream, or (None, None)."""
    audio = source_probe.get("audio_streams") or []
    if not audio:
        return None, None
    a = audio[0]
    try:
        sr = int(a.get("sample_rate") or 0) or None
    except (TypeError, ValueError):
        sr = None
    try:
        ch = int(a.get("channels") or 0) or None
    except (TypeError, ValueError):
        ch = None
    return sr, ch


def build_export_command(source: Path, temp_out: Path, start: float, duration: float,
                           audio_params: tuple[int | None, int | None] | None = None,
                           include_original_audio: bool = False) -> list[str]:
    """Build the FFmpeg argument list.

    * first original video stream mapped explicitly
    * when ``include_original_audio`` is True, the first original audio stream is
      mapped explicitly (``-map 0:a:0?``) and ``audio_params`` is used to pin the
      sample rate / channel count so post-export comparison is consistent.
    * when ``include_original_audio`` is False (the default) ``-an`` is added so
      no audio stream is carried into the exported video — silent video by default.
    * source is only read
    * audio_params is only honoured when ``include_original_audio`` is True.
    """
    cmd = [
        config.FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "error",
        "-progress", "pipe:1", "-nostats",
        "-ss", f"{start:.3f}",
        "-i", str(source),
        "-t", f"{duration:.3f}",
        "-map", "0:v:0",
    ]
    if include_original_audio:
        cmd += ["-map", "0:a:0?"]
        if audio_params is not None:
            sr, ch = audio_params
            if sr:
                cmd += ["-ar", str(sr)]
            if ch:
                cmd += ["-ac", str(ch)]
        cmd += ["-c:a", "aac", "-b:a", "192k"]
    else:
        cmd += ["-an"]
    cmd += [
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        "-f", "mp4",
        str(temp_out),
    ]
    return cmd


_OUT_TIME_RE = re.compile(r"out_time=(\d+):(\d+):(\d+(?:\.\d+)?)")


def _file_stat(path: Path) -> dict:
    st = path.stat()
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns}


def export_clip(
    source: Path,
    final_path: Path,
    start: float,
    end: float,
    progress_cb: Optional[Callable[[float], None]] = None,
    allow_overwrite: bool = False,
    source_probe: Optional[dict] = None,
    include_original_audio: bool = False,
) -> dict:
    """Export [start, end] from ``source`` to ``final_path`` and verify audio.

    Raises ExportVerificationError when verification fails; the partial file is
    removed and ``final_path`` is left untouched.
    """
    require_tools()
    log.info("Export requested: source=%s start=%.3f end=%.3f out=%s", source, start, end, final_path)
    if not source.is_file():
        raise MediaError(f"Source video not found: {source}")
    final_path = final_path.resolve()
    if final_path == source.resolve():
        raise MediaError("Refusing to export over the source video.")
    if final_path.parent != config.CLIPS_DIR.resolve():
        raise MediaError("Refusing to write outside the clips folder.")
    if final_path.exists() and not allow_overwrite:
        raise FileExistsError(str(final_path))

    src_probe_before = source_probe or probe_media(source)
    stat_before = _file_stat(source)
    duration = float(end) - float(start)
    if duration <= 0:
        raise MediaError("Clip duration must be positive.")

    audio_params = _first_audio_params(src_probe_before) if include_original_audio else None
    temp_path = final_path.with_name(f"{final_path.stem}.{uuid.uuid4().hex[:8]}.partial.mp4")
    cmd = build_export_command(source, temp_path, start, duration, audio_params=audio_params, include_original_audio=include_original_audio)
    started = time.time()
    tail: list[str] = []

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            shell=False,
        )
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = raw_line.strip()
            if not line:
                continue
            m = _OUT_TIME_RE.search(line)
            if m and progress_cb:
                t = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
                progress_cb(max(0.0, min(100.0, t / duration * 100.0)))
            elif "=" not in line:
                tail.append(line)
                if len(tail) > 40:
                    tail.pop(0)
        returncode = proc.wait(timeout=3600)
    except subprocess.TimeoutExpired:
        proc.kill()
        _safe_unlink(temp_path)
        raise MediaError("FFmpeg timed out during export.")
    except FileNotFoundError as exc:
        _safe_unlink(temp_path)
        raise MediaError("ffmpeg executable not found.") from exc

    if returncode != 0 or not temp_path.exists() or temp_path.stat().st_size == 0:
        _safe_unlink(temp_path)
        detail = " | ".join(tail[-6:]) if tail else "no error output captured"
        log.error("FFmpeg export failed (rc=%s): %s", returncode, detail)
        raise MediaError(f"FFmpeg failed to export the clip (exit code {returncode}): {detail}")

    # ---- Post-export verification -----------------------------------------
    verification = verify_export(source, temp_path, src_probe_before, stat_before, start, duration, include_original_audio=include_original_audio)
    verification["ffmpeg_command"] = cmd
    verification["export_seconds"] = round(time.time() - started, 2)

    if not verification["ok"]:
        _safe_unlink(temp_path)
        failed = [c["name"] + ": " + c["detail"] for c in verification["checks"] if not c["ok"]]
        log.error("Export verification FAILED for %s: %s", final_path.name, "; ".join(failed))
        raise ExportVerificationError(
            "Export verification failed - the clip was discarded. " + "; ".join(failed),
            verification,
        )

    # ---- Move into place ---------------------------------------------------
    if final_path.exists() and not allow_overwrite:
        _safe_unlink(temp_path)
        raise FileExistsError(str(final_path))
    os.replace(temp_path, final_path)
    audio_corr = (verification.get("audio") or {}).get("correlation")
    log.info(
        "Export OK: %s (%.2fs, %.2f MB) audio_correlation=%s",
        final_path, verification["clip"]["duration"],
        final_path.stat().st_size / 1_048_576, audio_corr,
    )
    return {
        "output_path": str(final_path),
        "filename": final_path.name,
        "verification": verification,
    }


def _safe_unlink(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def verify_export(
    source: Path,
    clip_path: Path,
    source_probe_before: dict,
    source_stat_before: dict,
    start: float,
    requested_duration: float,
    include_original_audio: bool = False,
) -> dict:
    """Verify the exported clip.
    * ``include_original_audio=False`` (default): clip must contain no audio stream
      (silent export). The ``no audio in exported clip`` check enforces this.
    * ``include_original_audio=True``: the exported clip should contain the original
      audio stream from the source, and audio content comparison is performed."""
    checks: list[dict] = []
    result: dict = {"ok": False, "checks": checks}

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    # Source video stream snapshot
    src_audio = source_probe_before.get("audio_streams") or []
    has_src_audio = bool(src_audio)
    result["source_audio_streams"] = src_audio
    result["source_has_audio"] = has_src_audio

    # Clip probe
    try:
        clip_probe = probe_media(clip_path)
    except MediaError as exc:
        add("clip readable", False, str(exc))
        return result
    result["clip"] = clip_probe
    clip_dur = float(clip_probe["duration"])
    clip_audio = clip_probe.get("audio_streams") or []
    result["clip_audio_streams"] = clip_audio

    add("video stream present", clip_probe.get("video_stream_count", 0) == 1,
        f"{clip_probe.get('video_stream_count', 0)} video stream(s), codec={clip_probe['video'].get('codec')}")
    add("single video stream only", clip_probe.get("video_stream_count", 0) == 1,
        "only the first original video stream was mapped")

    dur_tol = max(0.4, 0.03 * requested_duration)
    dur_ok = abs(clip_dur - requested_duration) <= dur_tol
    result["expected_duration"] = round(requested_duration, 3)
    add("clip duration matches requested range", dur_ok,
        f"requested {requested_duration:.2f}s, got {clip_dur:.2f}s (tolerance ±{dur_tol:.2f}s)")

    if include_original_audio:
        if has_src_audio:
            add("audio stream preserved", len(clip_audio) == 1,
                f"source has {len(src_audio)} audio stream(s); clip has {len(clip_audio)}")
            if clip_audio:
                a = clip_audio[0]
                audio_dur = a.get("duration") or clip_dur
                audio_tol = max(0.35, 0.03 * requested_duration)
                audio_dur_ok = abs(float(audio_dur) - clip_dur) <= audio_tol
                result["clip_audio_duration"] = round(float(audio_dur), 3)
                add("audio duration consistent with clip", audio_dur_ok,
                    f"audio {float(audio_dur):.2f}s vs video {clip_dur:.2f}s (tolerance ±{audio_tol:.2f}s)")
                add("no extra audio streams introduced", clip_probe.get("audio_stream_count", 0) == 1,
                    "exactly one audio stream (mapped from source 0:a:0)")
                src_a = src_audio[0]
                add("audio codec compatibility", a.get("codec") == "aac",
                    f"source audio {src_a.get('codec')} {src_a.get('sample_rate')}Hz "
                    f"{src_a.get('channels')}ch -> clip audio {a.get('codec')} {a.get('sample_rate')}Hz {a.get('channels')}ch")
        else:
            add("no audio in clip for silent source", len(clip_audio) == 0,
                "source has no audio stream; clip must not contain an audio stream")
            result["note"] = "Source video has no audio stream. No audio was added to the export."
    else:
        add("no audio in exported clip", len(clip_audio) == 0,
            f"source has_audio={has_src_audio}; clip has {len(clip_audio)} audio stream(s) — silent export by default")
        if has_src_audio:
            result["note"] = "Source video has audio stream(s). No audio was carried into the export (silent by default)."
        else:
            result["note"] = "Source video has no audio stream. No audio was added to the export."

    # Original audio content comparison
    audio_cmp = {"checked": False}
    if has_src_audio and clip_audio:
        audio_cmp = compare_audio(source, start, clip_path, 0.0, min(clip_dur, requested_duration))
        result["audio"] = audio_cmp
        if not audio_cmp.get("checked"):
            add("original audio content verified", False,
                audio_cmp.get("error") or "could not compare audio content")
        else:
            rms_ok = audio_cmp["rms_diff_db"] is not None and audio_cmp["rms_diff_db"] <= AUDIO_RMS_TOLERANCE_DB
            add("audio level matches source segment", rms_ok,
                f"source {audio_cmp['rms_source_db']} dB, clip {audio_cmp['rms_clip_db']} dB, "
                f"diff {audio_cmp['rms_diff_db']} dB (tolerance {AUDIO_RMS_TOLERANCE_DB} dB)")
            corr = audio_cmp.get("correlation")
            if corr is None:
                add("original audio content verified", True,
                    audio_cmp.get("note") or "RMS-only comparison")
            else:
                add("original audio content verified (envelope correlation)", corr >= AUDIO_CORRELATION_THRESHOLD,
                    f"source-vs-clip envelope correlation {corr:.3f} (threshold {AUDIO_CORRELATION_THRESHOLD})")
    else:
        result["audio"] = audio_cmp

    # Source integrity
    try:
        stat_after = _file_stat(source)
        unchanged = stat_after == source_stat_before
        add("source file untouched", unchanged,
            f"size {stat_after['size']} bytes, mtime_ns {stat_after['mtime_ns']}"
            + ("" if unchanged else f" (was size {source_stat_before['size']}, mtime_ns {source_stat_before['mtime_ns']})"))
    except OSError as exc:
        add("source file untouched", False, f"cannot stat source: {exc}")

    result["ok"] = all(c["ok"] for c in checks)
    return result
