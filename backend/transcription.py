"""Local transcription with faster-whisper (CTranslate2, CPU int8).

Whisper is used ONLY to recognize spoken words and produce a text transcript.
Nothing in this module touches the source video: audio is decoded to a private
temporary WAV file inside the project's data folder, read into memory and
transcribed. The source file is opened read-only by FFmpeg.
"""
from __future__ import annotations

import re
import threading
import time
import wave
from pathlib import Path

from . import config
from .jobs import Job, JobCancelled
from .logging_setup import get_logger
from .media import MediaError, probe_media
from .srt_utils import sanitize_filename

log = get_logger("clipstudio.transcription")

_model = None
_model_lock = threading.Lock()

LANG_CODE_RE = re.compile(r"^[a-z]{2,3}$")


class TranscriptionError(RuntimeError):
    pass


def _load_model(job: Job):
    """Load (and cache) the faster-whisper model once per server process.

    First tries to load from local cache only. If the model is not found,
    falls back to downloading from the Hugging Face hub (requires internet).
    """
    global _model
    with _model_lock:
        if _model is not None:
            return _model
        job.check_cancel()
        job.update(progress=4, stage="Loading local Whisper model",
                   detail=f"faster-whisper '{config.WHISPER_MODEL}' / CPU / {config.WHISPER_COMPUTE_TYPE} / {config.WHISPER_CPU_THREADS} threads")
        try:
            from faster_whisper import WhisperModel
        except Exception as exc:  # pragma: no cover - environment dependent
            raise TranscriptionError(
                "faster-whisper is not installed. Install it with: python -m pip install faster-whisper"
            ) from exc
        t0 = time.time()
        # Try local cache first (fast, no network)
        try:
            model = WhisperModel(
                config.WHISPER_MODEL,
                device=config.WHISPER_DEVICE,
                compute_type=config.WHISPER_COMPUTE_TYPE,
                cpu_threads=config.WHISPER_CPU_THREADS,
                local_files_only=True,
            )
        except Exception as exc:
            # Fall back to downloading from Hugging Face hub if model not cached
            job.log(f"Model '{config.WHISPER_MODEL}' not in local cache; downloading from Hugging Face hub…")
            job.update(progress=4, stage="Downloading Whisper model",
                       detail=f"Fetching '{config.WHISPER_MODEL}' from Hugging Face hub (requires internet)")
            try:
                model = WhisperModel(
                    config.WHISPER_MODEL,
                    device=config.WHISPER_DEVICE,
                    compute_type=config.WHISPER_COMPUTE_TYPE,
                    cpu_threads=config.WHISPER_CPU_THREADS,
                    local_files_only=False,
                )
            except Exception as exc2:  # noqa: BLE001
                raise TranscriptionError(
                    f"Could not load the Whisper model '{config.WHISPER_MODEL}' from local cache or Hugging Face hub "
                    f"({type(exc2).__name__}: {exc2}). Make sure the model name is correct and you have internet access."
                ) from exc2
        _model = model
        job.log(f"Whisper model '{config.WHISPER_MODEL}' loaded in {time.time() - t0:.1f}s")
        return _model


def _decode_audio(job: Job, source: Path, wav_path: Path, duration: float) -> None:
    """Decode the first original audio stream to 16 kHz mono PCM (private temp file)."""
    import subprocess

    job.update(progress=2, stage="Extracting audio for transcription",
               detail="Decoding the original audio stream to a temporary mono 16 kHz WAV")
    cmd = [
        config.FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
        "-i", str(source),
        "-vn", "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
        str(wav_path),
    ]
    t0 = time.time()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=1800, shell=False, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        raise TranscriptionError("Timed out while decoding the audio for transcription.") from exc
    if proc.returncode != 0 or not wav_path.exists():
        detail = (proc.stderr or "").strip().splitlines()
        raise TranscriptionError(
            "FFmpeg could not decode the audio stream: " + (detail[-1] if detail else f"exit code {proc.returncode}")
        )
    job.log(f"Audio decoded to temporary WAV in {time.time() - t0:.1f}s")


def _read_wav_float32(wav_path: Path):
    import numpy as np

    with wave.open(str(wav_path), "rb") as w:
        sr = w.getframerate()
        channels = w.getnchannels()
        frames = w.getnframes()
        raw = w.readframes(frames)
    if sr != 16000 or channels != 1:
        raise TranscriptionError("Unexpected temporary audio format.")
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return data, frames / float(sr)


def _unique_transcript_path(stem: str, language: str) -> Path:
    base = sanitize_filename(stem, max_len=70)
    lang = sanitize_filename(language or "und", max_len=8)
    config.TRANSCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
    candidate = config.TRANSCRIPTS_DIR / f"{base}_{lang}.srt"
    i = 2
    while candidate.exists():
        candidate = config.TRANSCRIPTS_DIR / f"{base}_{lang}_{i}.srt"
        i += 1
    return candidate


def transcribe_source(job: Job, source: Path, language: str = "en") -> dict:
    """Run local Whisper transcription; returns transcript data (no files written yet)."""
    if not config.tool_status()["ffmpeg_available"]:
        raise TranscriptionError("FFmpeg is not available.")

    lang_code = (language or "en").strip().lower()
    if lang_code in ("auto", "auto-detect", ""):
        whisper_language = None
    elif LANG_CODE_RE.match(lang_code):
        whisper_language = lang_code
    else:
        raise TranscriptionError(f"Unsupported language code: {language!r}")

    job.check_cancel()
    probe = probe_media(source)
    if not probe["has_audio"]:
        raise TranscriptionError(
            "The selected video has no audio stream, so there is nothing to transcribe. "
            "No audio will be invented or added."
        )
    duration = float(probe["duration"])
    job.log(
        f"Source: {source.name} ({duration:.1f}s, audio: "
        f"{probe['audio_streams'][0].get('codec')} {probe['audio_streams'][0].get('sample_rate')}Hz "
        f"{probe['audio_streams'][0].get('channels')}ch)"
    )

    config.TMP_DIR.mkdir(parents=True, exist_ok=True)
    wav_path = config.TMP_DIR / f"audio_{job.id}.wav"
    try:
        _decode_audio(job, source, wav_path, duration)
        job.check_cancel()
        job.update(progress=6, stage="Reading decoded audio")
        audio, audio_duration = _read_wav_float32(wav_path)
    finally:
        try:
            if wav_path.exists():
                wav_path.unlink()
        except OSError:
            pass

    if audio_duration < 0.2:
        raise TranscriptionError("The decoded audio is empty.")

    model = _load_model(job)
    job.check_cancel()
    job.update(progress=8, stage="Transcribing with Whisper",
               detail="Recognizing speech (segments appear as they are decoded)")

    t0 = time.time()
    try:
        segment_iter, info = model.transcribe(
            audio,
            language=whisper_language,
            beam_size=config.WHISPER_BEAM_SIZE,
            vad_filter=False,
            word_timestamps=False,
            condition_on_previous_text=True,
        )
    except Exception as exc:  # noqa: BLE001
        raise TranscriptionError(f"Whisper failed to start transcription: {type(exc).__name__}: {exc}") from exc

    detected = getattr(info, "language", None) or (lang_code if whisper_language else "und")
    prob = getattr(info, "language_probability", None)
    job.log(
        f"Whisper language: {detected}" + (f" (confidence {prob:.2f})" if isinstance(prob, (int, float)) else "")
        + ("" if whisper_language else " [auto-detect]")
    )

    segments: list[dict] = []
    last_pct = 8.0
    try:
        for seg in segment_iter:
            job.check_cancel()
            s = max(0.0, float(seg.start))
            e = min(audio_duration, max(s + 0.05, float(seg.end)))
            text = re.sub(r"\s+", " ", str(seg.text or "")).strip()
            if text:
                segments.append({"start": round(s, 2), "end": round(e, 2), "text": text})
            pct = 8.0 + 88.0 * min(1.0, e / audio_duration)
            if pct - last_pct >= 0.4 or pct >= 95.9:
                last_pct = pct
                job.update(
                    progress=pct,
                    stage="Transcribing with Whisper",
                    detail=f"{int(e // 60):02d}:{int(e % 60):02d} of {int(audio_duration // 60):02d}:{int(audio_duration % 60):02d} processed",
                )
    except JobCancelled:
        raise
    except Exception as exc:  # noqa: BLE001
        raise TranscriptionError(f"Whisper failed while transcribing: {type(exc).__name__}: {exc}") from exc

    if not segments:
        raise TranscriptionError(
            "Whisper did not recognize any speech in this audio. No clip suggestions can be made."
        )

    elapsed = time.time() - t0
    words = sum(len(s["text"].split()) for s in segments)
    job.log(f"Transcribed {len(segments)} segments / {words} words in {elapsed:.0f}s")
    job.update(progress=96, stage="Preparing transcript", detail=f"{len(segments)} segments, {words} words")

    return {
        "segments": segments,
        "language": detected,
        "language_probability": round(float(prob), 3) if isinstance(prob, (int, float)) else None,
        "requested_language": "auto" if whisper_language is None else whisper_language,
        "auto_detected": whisper_language is None,
        "duration": round(audio_duration, 2),
        "segment_count": len(segments),
        "word_count": words,
        "model": config.WHISPER_MODEL,
        "engine": "faster-whisper",
        "transcribe_seconds": round(elapsed, 1),
        "source_stem": source.stem,
        "source_path": str(source),
    }


def write_transcript_srt(data: dict) -> Path:
    """Write the SRT transcript into <workspace>/transcripts with a unique name."""
    from .srt_utils import write_srt

    path = _unique_transcript_path(data["source_stem"], data["language"])
    write_srt(path, data["segments"])
    return path
