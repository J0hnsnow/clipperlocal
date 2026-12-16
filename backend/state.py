"""Session state for the currently selected video, persisted per source file."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import config
from .suggestions import excerpt_for_range
from .logging_setup import get_logger

log = get_logger("clipstudio.state")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _session_key(resolved: Path) -> str:
    return hashlib.sha1(str(resolved).lower().encode("utf-8")).hexdigest()[:16]


class SessionStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._state: Optional[dict] = None
        self._path: Optional[Path] = None

    # ------------------------------------------------------------------ #
    # Persistence
    # ------------------------------------------------------------------ #
    def _save(self) -> None:
        if not self._state or not self._path:
            return
        try:
            config.SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._state, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self._path)
        except OSError as exc:
            log.warning("Could not save session state: %s", exc)

    def _load(self, path: Path) -> Optional[dict]:
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return None
            return data
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("Could not read session state %s: %s", path, exc)
            return None

    # ------------------------------------------------------------------ #
    # Source selection
    # ------------------------------------------------------------------ #
    def open_source(self, resolved: Path, requested_path: str, notice: Optional[str], probe: dict) -> dict:
        with self._lock:
            key = _session_key(resolved)
            path = config.SESSIONS_DIR / f"{key}.json"
            state = self._load(path)
            if not state or state.get("key") != key:
                state = {
                    "key": key,
                    "source": {},
                    "video": probe,
                    "transcript": None,
                    "suggestions": None,
                    "last_export": None,
                }
            else:
                # Drop references to generated files that no longer exist.
                tr = state.get("transcript")
                if tr and not Path(tr.get("srt_path", "")).exists():
                    state["transcript"] = None
                    state["suggestions"] = None
                state["video"] = probe

            st = resolved.stat()
            state["source"] = {
                "path": str(resolved),
                "filename": resolved.name,
                "size_bytes": st.st_size,
                "mtime_ns": st.st_mtime_ns,
                "requested_path": requested_path,
                "notice": notice,
            }
            state["selected_at"] = _now_iso()
            self._state = state
            self._path = path
            self._save()
            log.info("Selected source: %s%s", resolved, f" (notice: {notice})" if notice else "")
            return self.public_state()

    def has_source(self) -> bool:
        with self._lock:
            return bool(self._state and self._state.get("source", {}).get("path"))

    def source_path(self) -> Optional[Path]:
        with self._lock:
            if not self._state:
                return None
            p = self._state.get("source", {}).get("path")
            return Path(p) if p else None

    def _require_state(self) -> dict:
        if not self._state:
            raise ValueError("No video is selected. Select a video first.")
        return self._state

    # ------------------------------------------------------------------ #
    # Transcript / suggestions
    # ------------------------------------------------------------------ #
    def set_transcript(self, transcript: dict) -> None:
        with self._lock:
            st = self._require_state()
            st["transcript"] = transcript
            # A new transcript invalidates previous suggestions.
            st["suggestions"] = None
            self._save()

    def set_suggestions(self, clips: list[dict], message: Optional[str]) -> None:
        with self._lock:
            st = self._require_state()
            st["suggestions"] = {
                "created_at": _now_iso(),
                "clips": clips,
                "message": message,
            }
            self._save()

    def clear_suggestions(self) -> None:
        with self._lock:
            st = self._require_state()
            st["suggestions"] = None
            self._save()

    # ------------------------------------------------------------------ #
    # Clip editing / approval
    # ------------------------------------------------------------------ #
    def _find_clip(self, state: dict, clip_id: int) -> dict:
        sug = state.get("suggestions") or {}
        for clip in sug.get("clips", []):
            if int(clip.get("id", -1)) == int(clip_id):
                return clip
        raise ValueError(f"Clip {clip_id} was not found. Generate clip suggestions first.")

    def update_clip(self, clip_id: int, patch: dict) -> dict:
        with self._lock:
            state = self._require_state()
            clip = self._find_clip(state, clip_id)
            video_duration = float(state["video"]["duration"])
            updated = copy.deepcopy(clip)

            times_changed = False
            if patch.get("start") is not None or patch.get("end") is not None:
                try:
                    new_start = float(patch["start"]) if patch.get("start") is not None else float(updated["start"])
                    new_end = float(patch["end"]) if patch.get("end") is not None else float(updated["end"])
                except (TypeError, ValueError):
                    raise ValueError("Start and end must be numbers (seconds).")
                if not (math.isfinite(new_start) and math.isfinite(new_end)):
                    raise ValueError("Start and end must be finite numbers.")
                if new_start < 0:
                    raise ValueError("Start time cannot be negative.")
                if new_end > video_duration + 0.05:
                    raise ValueError(f"End time cannot exceed the video duration ({video_duration:.2f}s).")
                new_end = min(new_end, video_duration)
                if new_end <= new_start:
                    raise ValueError("End time must be greater than start time.")
                dur = new_end - new_start
                if dur < config.MIN_HARD_SECONDS:
                    raise ValueError(f"A clip must be at least {config.MIN_HARD_SECONDS:.0f} seconds long.")
                if dur > config.MAX_HARD_SECONDS:
                    raise ValueError(f"A clip cannot be longer than {config.MAX_HARD_SECONDS:.0f} seconds.")
                times_changed = (abs(new_start - float(updated["start"])) > 1e-6
                                 or abs(new_end - float(updated["end"])) > 1e-6)
                updated["start"] = round(new_start, 3)
                updated["end"] = round(new_end, 3)
                updated["duration"] = round(dur, 2)

            for field, max_len in (("hook", 400), ("title", 200), ("summary", 1000)):
                if patch.get(field) is not None:
                    text = str(patch[field]).strip()
                    if len(text) > max_len:
                        raise ValueError(f"{field.capitalize()} is too long (max {max_len} characters).")
                    updated[field] = text

            if times_changed:
                segments = (state.get("transcript") or {}).get("segments") or []
                updated["excerpt"] = excerpt_for_range(segments, updated["start"], updated["end"])

            status = patch.get("status")
            if status is not None:
                if status not in ("pending", "approved", "rejected"):
                    raise ValueError("Status must be pending, approved or rejected.")
                updated["status"] = status
            elif times_changed and updated.get("status") == "approved":
                # Changing the range of an approved clip requires a fresh approval.
                updated["status"] = "pending"

            updated["updated_at"] = _now_iso()
            clip.clear()
            clip.update(updated)
            self._save()
            return copy.deepcopy(updated)

    def approved_clips(self) -> list[dict]:
        with self._lock:
            st = self._state or {}
            clips = ((st.get("suggestions") or {}).get("clips")) or []
            approved = [copy.deepcopy(c) for c in clips if c.get("status") == "approved"]
            approved.sort(key=lambda c: int(c.get("number", 0)))
            return approved

    def set_last_export(self, summary: dict) -> None:
        with self._lock:
            if not self._state:
                return
            self._state["last_export"] = summary
            self._save()

    # ------------------------------------------------------------------ #
    # Read models
    # ------------------------------------------------------------------ #
    def public_state(self) -> Optional[dict]:
        with self._lock:
            if not self._state:
                return None
            state = copy.deepcopy(self._state)
            clips = ((state.get("suggestions") or {}).get("clips")) or []
            state["approved_count"] = sum(1 for c in clips if c.get("status") == "approved")
            return state

    def transcript_meta(self) -> Optional[dict]:
        with self._lock:
            if not self._state or not self._state.get("transcript"):
                return None
            tr = self._state["transcript"]
            return {
                "srt_path": tr.get("srt_path"),
                "srt_filename": tr.get("srt_filename"),
            }
