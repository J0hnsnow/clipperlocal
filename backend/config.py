"""Configuration and path discovery for ClipStudio.

All values are resolved at import time. Environment variables can override the
data root, ports and tool locations.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Workspace where generated artifacts live. By default this is the folder that
# contains the project (on this machine: C:\Users\Administrator\Desktop).
DATA_ROOT = Path(os.environ.get("CLIPSTUDIO_DATA_ROOT", str(PROJECT_ROOT.parent))).resolve()

CLIPS_DIR = DATA_ROOT / "clips"
TRANSCRIPTS_DIR = DATA_ROOT / "transcripts"
LOGS_DIR = DATA_ROOT / "logs"

# Application-internal data (session state, temp files) stays inside the project.
DATA_DIR = PROJECT_ROOT / "data"
SESSIONS_DIR = DATA_DIR / "sessions"
TMP_DIR = DATA_DIR / "tmp"

FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"

HOST = "127.0.0.1"
PORT = int(os.environ.get("CLIPSTUDIO_PORT", "8765"))

FFMPEG = os.environ.get("CLIPSTUDIO_FFMPEG") or shutil.which("ffmpeg") or ""
FFPROBE = os.environ.get("CLIPSTUDIO_FFPROBE") or shutil.which("ffprobe") or ""

# Local Whisper (faster-whisper / CTranslate2). The cached model on this machine
# is "small"; local_files_only avoids unexpected network access.
WHISPER_MODEL = os.environ.get("CLIPSTUDIO_WHISPER_MODEL", "small")
WHISPER_DEVICE = "cpu"
WHISPER_COMPUTE_TYPE = "int8"
WHISPER_CPU_THREADS = int(os.environ.get("CLIPSTUDIO_WHISPER_THREADS", "4"))
WHISPER_BEAM_SIZE = int(os.environ.get("CLIPSTUDIO_WHISPER_BEAM", "1"))

VIDEO_EXTS = {
    ".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mpg", ".mpeg",
    ".wmv", ".flv", ".ts", ".mts", ".m2ts", ".3gp", ".ogv",
}

MIN_CLIP_SECONDS = 30.0
MAX_CLIP_SECONDS = 60.0
MIN_HARD_SECONDS = 2.0       # absolute minimum after manual edits
MAX_HARD_SECONDS = 600.0     # sanity cap after manual edits
DEFAULT_SOURCE_NAME = "input.mp4"

SRT_LANGUAGES = [
    ("en", "English"),
    ("auto", "Auto-detect"),
    ("id", "Indonesian"),
    ("es", "Spanish"),
    ("fr", "French"),
    ("de", "German"),
    ("pt", "Portuguese"),
    ("sw", "Swahili"),
    ("ar", "Arabic"),
    ("hi", "Hindi"),
    ("zh", "Chinese"),
    ("ja", "Japanese"),
    ("ko", "Korean"),
    ("ru", "Russian"),
    ("tr", "Turkish"),
    ("it", "Italian"),
    ("nl", "Dutch"),
    ("pl", "Polish"),
    ("uk", "Ukrainian"),
    ("vi", "Vietnamese"),
    ("th", "Thai"),
    ("fil", "Filipino"),
    ("ms", "Malay"),
]


def ensure_dirs() -> None:
    for d in (CLIPS_DIR, TRANSCRIPTS_DIR, LOGS_DIR, SESSIONS_DIR, TMP_DIR):
        d.mkdir(parents=True, exist_ok=True)


def tool_status() -> dict:
    """Return availability information for the external tools we rely on."""
    return {
        "ffmpeg": FFMPEG,
        "ffprobe": FFPROBE,
        "ffmpeg_available": bool(FFMPEG) and Path(FFMPEG).exists(),
        "ffprobe_available": bool(FFPROBE) and Path(FFPROBE).exists(),
        "yt_dlp_available": _yt_dlp_available(),
    }


def _yt_dlp_available() -> bool:
    try:
        import yt_dlp  # noqa: F401
        return True
    except Exception:  # pragma: no cover
        return False


def whisper_available() -> tuple[bool, str | None]:
    try:
        import faster_whisper  # noqa: F401
        return True, None
    except Exception as exc:  # pragma: no cover - environment dependent
        return False, f"{type(exc).__name__}: {exc}"
