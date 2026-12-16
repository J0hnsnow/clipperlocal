"""SRT helpers: formatting, writing, parsing and timestamp utilities."""
from __future__ import annotations

import re
from pathlib import Path


def format_srt_time(seconds: float) -> str:
    if seconds < 0:
        seconds = 0.0
    total_ms = int(round(seconds * 1000))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def format_clock(seconds: float, millis: bool = False) -> str:
    """Human friendly timestamp: HH:MM:SS or HH:MM:SS.mmm."""
    if seconds is None:
        return "-"
    seconds = max(0.0, float(seconds))
    total_ms = int(round(seconds * 1000))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    if millis:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}.{ms:03d}"
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def segments_to_srt(segments: list[dict]) -> str:
    blocks: list[str] = []
    for i, seg in enumerate(segments, start=1):
        start = format_srt_time(float(seg["start"]))
        end = format_srt_time(float(seg["end"]))
        text = str(seg["text"]).strip()
        if not text:
            continue
        blocks.append(f"{i}\n{start} --> {end}\n{text}\n")
    return "\n".join(blocks)


def write_srt(path: Path, segments: list[dict]) -> None:
    path.write_text(segments_to_srt(segments), encoding="utf-8", newline="\n")


_TIME_LINE = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})"
)


def _to_seconds(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000.0


def parse_srt(content: str) -> list[dict]:
    """Parse SRT text into [{start, end, text}] (used by tests and fallbacks)."""
    segments: list[dict] = []
    for block in re.split(r"\r?\n\s*\r?\n", content.strip()):
        lines = [ln for ln in block.splitlines() if ln.strip() != ""]
        if len(lines) < 2:
            continue
        idx = 0
        if lines[0].strip().isdigit():
            idx = 1
        if idx >= len(lines):
            continue
        m = _TIME_LINE.search(lines[idx])
        if not m:
            continue
        start = _to_seconds(*m.groups()[:4])
        end = _to_seconds(*m.groups()[4:])
        text = " ".join(ln.strip() for ln in lines[idx + 1:]).strip()
        if text:
            segments.append({"start": round(start, 3), "end": round(end, 3), "text": text})
    return segments


def sanitize_filename(name: str, max_len: int = 80) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        cleaned = "video"
    return cleaned[:max_len].rstrip(" .")
