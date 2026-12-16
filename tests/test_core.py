"""Core backend tests: probe, export, audio-preservation verification, suggestions.

Run from the project folder:
    python tests/test_core.py

Uses CLIPSTUDIO_DATA_ROOT if set (point it at a scratch folder to keep the
Desktop workspace clean). The test writes only inside the configured clips dir
and removes the test clip it creates.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from backend import config, media  # noqa: E402
from backend.srt_utils import format_srt_time, parse_srt, segments_to_srt  # noqa: E402
from backend.suggestions import suggest_clips  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}" + (f" - {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" - {detail}" if detail else ""))


DESKTOP = PROJECT_ROOT.parent


def find_source() -> Path:
    default = DESKTOP / "input.mp4"
    resolved, notice = media.resolve_source_path(str(default))
    print(f"Workspace: {config.DATA_ROOT}")
    print(f"Source: {resolved} ({notice})")
    return resolved


def test_srt_roundtrip() -> None:
    print("\n== SRT helpers ==")
    segs = [
        {"start": 0.0, "end": 1.5, "text": "Hello there."},
        {"start": 3661.25, "end": 3663.0, "text": "Second line."},
    ]
    srt = segments_to_srt(segs)
    parsed = parse_srt(srt)
    check("format_srt_time", format_srt_time(3661.25) == "01:01:01,250", format_srt_time(3661.25))
    check("SRT roundtrip count", len(parsed) == 2, str(len(parsed)))
    check("SRT roundtrip timestamps", abs(parsed[1]["start"] - 3661.25) < 0.001 and parsed[1]["text"] == "Second line.")


def test_range_parsing() -> None:
    print("\n== Range parsing ==")
    check("no header", media.parse_range(None, 1000) == (0, 999))
    check("start-end", media.parse_range("bytes=100-199", 1000) == (100, 199))
    check("open ended", media.parse_range("bytes=500-", 1000) == (500, 999))
    check("suffix", media.parse_range("bytes=-100", 1000) == (900, 999))
    check("clamped end", media.parse_range("bytes=900-5000", 1000) == (900, 999))
    check("invalid range", media.parse_range("bytes=1200-1300", 1000) == (-1, -1))


def test_suggestions_from_srt() -> None:
    print("\n== Suggestions (existing Desktop SRT fixture) ==")
    srt = DESKTOP / "Sharp Boys, Forex Scams and Crypto Traps _ The Signal Podcast EP 7.srt"
    if not srt.exists():
        print("  (fixture SRT not found; skipped)")
        return
    segs = parse_srt(srt.read_text(encoding="utf-8"))
    t0 = time.time()
    res = suggest_clips(segs, 3097.466, 5)
    elapsed = time.time() - t0
    clips = res["clips"]
    check("returns 5 suggestions", len(clips) == 5, f"{len(clips)} in {elapsed:.2f}s")
    check("all clips 30-60s", all(30.0 <= c["duration"] <= 60.0 for c in clips),
          ", ".join(f"{c['duration']:.1f}s" for c in clips))
    check("sorted by start", [c["start"] for c in clips] == sorted(c["start"] for c in clips))
    no_overlap = all(clips[i]["end"] <= clips[i + 1]["start"] + 0.01 for i in range(len(clips) - 1))
    check("clips do not overlap", no_overlap)
    check("inside video bounds", all(0 <= c["start"] < c["end"] <= 3097.466 for c in clips))
    required = ("id", "number", "start", "end", "duration", "hook", "title", "summary", "why", "excerpt", "status")
    check("all required fields present", all(all(k in c for k in required) for c in clips))
    check("excerpts non-empty", all(len(c["excerpt"]) > 50 for c in clips))
    check("hook/summary/why populated", all(c["hook"] and c["summary"] and c["why"] for c in clips))
    for c in clips:
        print(f"   clip {c['number']:02d}: {c['start']:8.2f}-{c['end']:8.2f} ({c['duration']:.1f}s) score={c['score']} title={c['title']!r}")


def test_export_and_verification(source: Path) -> None:
    print("\n== Export + original-audio verification ==")
    start, end = 600.0, 635.0
    duration = end - start
    out = media.unique_output_path(config.CLIPS_DIR, "_test_clip_audio")
    stat_before = source.stat()

    progress: list[float] = []
    t0 = time.time()
    outcome = media.export_clip(source, out, start, end, progress_cb=lambda p: progress.append(p))
    elapsed = time.time() - t0
    ver = outcome["verification"]
    audio = ver.get("audio", {})
    print(f"  exported {out.name} in {elapsed:.1f}s, size={out.stat().st_size} bytes")
    print(f"  audio comparison: {audio}")
    for c in ver["checks"]:
        print(f"    - [{'ok' if c['ok'] else 'FAIL'}] {c['name']}: {c['detail']}")

    check("export produced a file", out.is_file() and out.stat().st_size > 0)
    check("verification ok", ver["ok"] is True)
    check("progress callbacks received", len(progress) > 0, f"{len(progress)} updates")
    check("clip duration ~35s", abs(ver["clip"]["duration"] - duration) < 0.4, f"{ver['clip']['duration']}s")
    check("clip has 1 video + 1 audio stream",
          ver["clip"]["video_stream_count"] == 1 and ver["clip"]["audio_stream_count"] == 1)
    check("audio preserved (stream exists)", ver["clip_audio_streams"][0]["codec"] == "aac",
          str(ver["clip_audio_streams"]))
    check("audio envelope correlation high", (audio.get("correlation") or 0) >= media.AUDIO_CORRELATION_THRESHOLD,
          f"correlation={audio.get('correlation')}")
    rms_diff = audio.get("rms_diff_db")
    check("audio rms diff small", rms_diff is not None and rms_diff <= media.AUDIO_RMS_TOLERANCE_DB,
          f"diff={rms_diff} dB")
    stat_after = source.stat()
    check("source file unchanged (size + mtime)",
          stat_before.st_size == stat_after.st_size and stat_before.st_mtime_ns == stat_after.st_mtime_ns)

    # Negative control: compare the clip audio against a *different* source segment.
    wrong = media.compare_audio(source, 1200.0, out, 0.0, duration)
    print(f"  negative control (wrong source segment): correlation={wrong['correlation']}")
    check("verification detects mismatched audio", (wrong["correlation"] or 0) < media.AUDIO_CORRELATION_THRESHOLD,
          f"correlation={wrong['correlation']}")

    # Refuses to overwrite without confirmation
    try:
        media.export_clip(source, out, start, end, allow_overwrite=False)
        check("refuses silent overwrite", False, "no exception raised")
    except FileExistsError:
        check("refuses silent overwrite", True)

    # Unique naming
    unique = media.unique_output_path(config.CLIPS_DIR, "_test_clip_audio")
    check("unique output path avoids existing file", unique != out and not unique.exists(), unique.name)

    # Cleanup only the files this test created.
    try:
        out.unlink()
        print("  (removed test clip)")
    except OSError as exc:
        print(f"  (could not remove test clip: {exc})")


def main() -> int:
    config.ensure_dirs()
    test_srt_roundtrip()
    test_range_parsing()
    source = find_source()
    print(f"\n== Probe: {source.name} ==")
    probe = media.probe_media(source)
    print(f"  duration={probe['duration']}s size={probe['size_bytes']} video={probe['video']}")
    print(f"  audio_streams={probe['audio_streams']}")
    check("probe finds duration > 0", probe["duration"] > 0)
    check("probe finds video + audio", probe["video_stream_count"] >= 1 and probe["has_audio"])
    test_suggestions_from_srt()
    test_export_and_verification(source)
    print(f"\nRESULT: {PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
