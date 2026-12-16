"""End-to-end backend API workflow test against a running ClipStudio server.

Usage (server must be running, ideally with CLIPSTUDIO_DATA_ROOT pointed at a
scratch workspace containing one short sample video):

    python tests/test_api.py http://127.0.0.1:8799 "<path-to-sample.mp4>"

The test performs: health -> file browser -> select -> video streaming (Range)
-> transcription job -> SRT download -> clip suggestions -> timestamp/hook/title
edits -> approval/rejection -> conflict handling -> export -> audio verification.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8799").rstrip("/")
SAMPLE = Path(sys.argv[2]) if len(sys.argv) > 2 else None

PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}" + (f" - {detail}" if detail else ""), flush=True)
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" - {detail}" if detail else ""), flush=True)


def call(method: str, path: str, body: dict | None = None, timeout: int = 120):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            ctype = resp.headers.get("content-type", "")
            if "json" in ctype:
                return resp.status, json.loads(raw)
            return resp.status, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, raw.decode("utf-8", "replace")


def wait_job(job_id: str, timeout: int = 900) -> dict:
    t0 = time.time()
    last_stage = None
    while time.time() - t0 < timeout:
        status, job = call("GET", f"/api/jobs/{job_id}")
        if status != 200:
            raise RuntimeError(f"job poll failed: {status} {job}")
        stage_line = f"{job['status']} {job['progress']}% {job['stage']} {job['detail']}"
        if stage_line != last_stage:
            last_stage = stage_line
            print(f"    job[{job['kind']}] {stage_line}", flush=True)
        if job["status"] in ("succeeded", "failed", "cancelled"):
            return job
        time.sleep(2)
    raise RuntimeError("job timed out")


def file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    print(f"Testing server at {BASE}")
    status, health = call("GET", "/api/health")
    print("  health:", {k: health.get(k) for k in ("ok", "ffmpeg_available", "ffprobe_available", "whisper_available", "whisper_engine", "whisper_model")} if isinstance(health, dict) else health)
    check("health endpoint", status == 200 and isinstance(health, dict) and health.get("ok") is True)
    check("binds report clips path", isinstance(health, dict) and "clips" in health.get("paths", {}), str(health.get("paths") if isinstance(health, dict) else ""))

    clips_dir = Path(health["paths"]["clips"])
    transcripts_dir = Path(health["paths"]["transcripts"])

    status, fs = call("GET", "/api/fs/list?path=")
    check("fs roots listed", status == 200 and len(fs.get("roots", [])) > 0, f"{len(fs.get('roots', []))} drives")

    if SAMPLE is not None:
        sample = SAMPLE.resolve()
        parent = sample.parent
        status, listing = call("GET", "/api/fs/list?path=" + urllib.parse.quote(str(parent)))
        names = [f["name"] for f in listing.get("files", [])] if isinstance(listing, dict) else []
        check("fs list shows sample video", status == 200 and sample.name in names, f"{len(names)} videos in {parent}")

        status, bad = call("POST", "/api/video/select", {"path": str(parent / "does_not_exist.mp4")})
        check("invalid path rejected", status == 400, str(bad)[:120])

        source_sha_before = file_sha(sample)
        source_stat_before = sample.stat()

        status, sel = call("POST", "/api/video/select", {"path": str(sample)})
        check("select video", status == 200 and sel["state"]["source"]["path"] == str(sample), str(status))
        if status != 200:
            print(sel)
            return 1
        video = sel["state"]["video"]
        duration = video["duration"]
        print(f"    video: {video['filename']} {duration}s {video['video']['width']}x{video['video']['height']} @ {video['video']['fps']} fps")

        # Folder that contains a single video resolves to that video
        status, sel_folder = call("POST", "/api/video/select", {"path": str(parent)})
        check("folder with single video resolves with notice",
              status == 200 and sel_folder["state"]["source"]["path"] == str(sample) and "folder" in (sel_folder.get("notice") or "").lower(),
              str(sel_folder.get("notice"))[:120])
        # Reset selection path notice to direct selection
        status, sel = call("POST", "/api/video/select", {"path": str(sample)})

        # ---- Streaming with Range ------------------------------------------
        req = urllib.request.Request(BASE + "/api/video/stream", headers={"Range": "bytes=0-1023"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            chunk = resp.read()
            check("video stream Range request", resp.status == 206 and len(chunk) == 1024,
                  f"status={resp.status} len={len(chunk)} content-range={resp.headers.get('Content-Range')}")
        req = urllib.request.Request(BASE + "/api/video/stream", method="GET")
        with urllib.request.urlopen(req, timeout=30) as resp:
            first = resp.read(2048)
            check("video stream full request", resp.status == 200 and len(first) == 2048, f"status={resp.status}")

        # ---- Transcription --------------------------------------------------
        print("  Starting transcription job (this can take a while on CPU)...", flush=True)
        status, tr = call("POST", "/api/transcribe", {"language": "en"})
        check("transcribe job started", status == 200 and "job_id" in tr, str(tr)[:160])
        if status != 200:
            return 1
        job = wait_job(tr["job_id"], timeout=1200)
        check("transcription job succeeded", job["status"] == "succeeded", job.get("error") or "")
        if job["status"] != "succeeded":
            print(job.get("logs"))
            return 1
        res = job["result"]
        print(f"    transcript: {res['segment_count']} segments, {res['word_count']} words, language={res['language']}, {res['transcribe_seconds']}s")
        check("SRT file created", (transcripts_dir / res["srt_filename"]).is_file(), res["srt_filename"])
        check("detected/requested language en", res["language"] == "en", str(res["language"]))

        status, session = call("GET", "/api/session")
        state = session["state"]
        check("session has transcript", bool(state.get("transcript")) and len(state["transcript"]["segments"]) > 3)
        check("suggestions cleared after new transcript", state.get("suggestions") is None)

        status, srt_raw = call("GET", "/api/transcript/download")
        srt_text = srt_raw.decode("utf-8", "replace") if isinstance(srt_raw, bytes) else str(srt_raw)
        check("SRT download works", status == 200 and "-->" in srt_text and len(srt_text) > 100, f"{len(srt_text)} chars")
        if isinstance(srt_raw, bytes):
            (transcripts_dir.parent / "_last_test_transcript.srt").write_bytes(srt_raw)

        # ---- Suggestions ----------------------------------------------------
        status, sug = call("POST", "/api/suggestions")
        check("suggestions generated", status == 200 and len(sug.get("clips", [])) >= 1,
              f"{len(sug.get('clips', []))} clips; message={sug.get('message')}")
        if status != 200 or not sug.get("clips"):
            print(sug)
            return 1
        clips = sug["clips"]
        for c in clips:
            print(f"    clip {c['number']:02d}: {c['start']:.2f}-{c['end']:.2f} ({c['duration']:.1f}s) score={c['score']} title={c['title']!r}")
            print(f"      hook: {c['hook'][:110]}")
            print(f"      why: {c['why'][:150]}")
        check("all suggestions within 30-60s", all(30.0 <= c["duration"] <= 60.0 for c in clips),
              ", ".join(f"{c['duration']:.1f}" for c in clips))
        check("suggestions inside video bounds", all(0 <= c["start"] < c["end"] <= duration for c in clips))
        check("suggestions are pending by default", all(c["status"] == "pending" for c in clips))

        # Export with no approvals must fail
        status, exp = call("POST", "/api/export", {"on_conflict": "ask"})
        check("export blocked without approvals", status == 400, str(exp)[:120])

        # ---- Editing + validation -------------------------------------------
        clip1 = clips[0]
        cid = clip1["id"]
        status, bad = call("PATCH", f"/api/clips/{cid}", {"start": clip1["end"] - 1, "end": clip1["start"] + 1})
        check("invalid time range rejected", status == 400, str(bad)[:120])
        status, bad = call("PATCH", f"/api/clips/{cid}", {"end": duration + 500})
        check("end beyond video rejected", status == 400, str(bad)[:120])

        new_start = round(clip1["start"] + 0.25, 2)
        status, upd = call("PATCH", f"/api/clips/{cid}", {"start": new_start, "hook": "Edited hook text", "title": "Edited clip title"})
        check("clip edit saved", status == 200 and upd["clip"]["start"] == new_start
              and upd["clip"]["hook"] == "Edited hook text" and upd["clip"]["title"] == "Edited clip title",
              str(upd)[:140] if status != 200 else f"new start={upd['clip']['start']}")
        if status == 200:
            check("duration recomputed", abs(upd["clip"]["duration"] - (upd["clip"]["end"] - new_start)) < 0.02)
            check("excerpt recomputed for new range", "Edited hook" not in upd["clip"]["excerpt"] and len(upd["clip"]["excerpt"]) > 0)
            check("edit keeps pending status", upd["clip"]["status"] == "pending")

        status, upd = call("PATCH", f"/api/clips/{cid}", {"status": "approved"})
        check("clip approved", status == 200 and upd["clip"]["status"] == "approved")

        if len(clips) > 1:
            status, upd2 = call("PATCH", f"/api/clips/{clips[1]['id']}", {"status": "rejected"})
            check("second clip rejected", status == 200 and upd2["clip"]["status"] == "rejected")
        status, upd3 = call("PATCH", f"/api/clips/{cid}", {"start": round(new_start + 0.1, 2)})
        check("editing approved clip resets to pending", status == 200 and upd3["clip"]["status"] == "pending")
        status, upd4 = call("PATCH", f"/api/clips/{cid}", {"status": "approved"})
        check("re-approved after edit", status == 200 and upd4["clip"]["status"] == "approved")
        approved_start = upd4["clip"]["start"]

        # ---- Export ----------------------------------------------------------
        target1 = clips_dir / f"clip_{clip1['number']:02d}.mp4"
        if target1.exists():
            target1.unlink()  # scratch workspace: remove stale file from a previous test run
        print("  Exporting approved clip...", flush=True)
        status, exp = call("POST", "/api/export", {"on_conflict": "ask"})
        check("export job started", status == 200 and "job_id" in exp, str(exp)[:160])
        if status != 200:
            return 1
        job = wait_job(exp["job_id"], timeout=900)
        check("export job succeeded", job["status"] == "succeeded", job.get("error") or "")
        summary = job.get("result") or {}
        check("export summary ok", summary.get("ok") is True and summary.get("succeeded") == 1 and summary.get("total") == 1,
              f"total={summary.get('total')} succeeded={summary.get('succeeded')}")
        check("only approved clip exported", summary.get("total") == 1)
        item = (summary.get("clips") or [{}])[0]
        ver = item.get("verification") or {}
        audio = ver.get("audio") or {}
        print(f"    exported: {item.get('output_path')}")
        print(f"    verification ok={ver.get('ok')} audio={audio}")
        for c in ver.get("checks", []):
            print(f"      - [{'ok' if c['ok'] else 'FAIL'}] {c['name']}: {c['detail']}")
        check("exported file exists", target1.is_file() and item.get("ok") is True, target1.name)
        check("export verification passed", ver.get("ok") is True)
        check("clip has original audio stream", len(ver.get("clip_audio_streams") or []) == 1)
        check("audio correlation >= 0.85", (audio.get("correlation") or 0) >= 0.85, f"correlation={audio.get('correlation')}")
        check("audio duration matches clip", any(c["name"] == "audio duration consistent with clip" and c["ok"] for c in ver.get("checks", [])))
        check("clip duration close to edited range", abs(ver["clip"]["duration"] - item["duration"]) <= 0.4,
              f"file={ver['clip']['duration']}s requested={item['duration']}s")
        check("clip-video stream count == 1", ver["clip"]["video_stream_count"] == 1)

        # Conflict -> ask returns 409 with conflict list
        status, conflict = call("POST", "/api/export", {"on_conflict": "ask"})
        detail = conflict.get("detail") if isinstance(conflict, dict) else conflict
        check("conflict detected (409)", status == 409 and isinstance(detail, dict) and len(detail.get("conflicts", [])) == 1,
              f"status={status} {str(detail)[:140]}")

        # Unique naming
        mtime_before = target1.stat().st_mtime_ns
        status, exp2 = call("POST", "/api/export", {"on_conflict": "unique"})
        check("unique export started", status == 200, str(exp2)[:140])
        if status == 200:
            job2 = wait_job(exp2["job_id"], timeout=900)
            s2 = job2.get("result") or {}
            item2 = (s2.get("clips") or [{}])[0]
            unique_file = Path(item2.get("output_path", ""))
            check("unique export succeeded with new filename",
                  job2["status"] == "succeeded" and s2.get("ok") is True and unique_file.name == f"clip_{clip1['number']:02d}_2.mp4" and unique_file.is_file(),
                  unique_file.name)
            check("original export not overwritten in unique mode", target1.stat().st_mtime_ns == mtime_before)
            check("unique export verification passed", (item2.get("verification") or {}).get("ok") is True)

        # Explicit overwrite
        status, exp3 = call("POST", "/api/export", {"on_conflict": "overwrite"})
        if status == 200:
            job3 = wait_job(exp3["job_id"], timeout=900)
            check("explicit overwrite export succeeds", job3["status"] == "succeeded" and (job3.get("result") or {}).get("ok") is True,
                  str(job3.get("error") or "")[:120])
            check("overwrite kept the same filename", Path((job3["result"]["clips"][0]).get("output_path", "")).name == target1.name)
        else:
            check("explicit overwrite export starts", False, str(exp3)[:120])

        # ---- Source integrity -------------------------------------------------
        source_sha_after = file_sha(sample)
        source_stat_after = sample.stat()
        check("source file bytes unchanged", source_sha_before == source_sha_after)
        check("source size+mtime unchanged",
              source_stat_before.st_size == source_stat_after.st_size and source_stat_before.st_mtime_ns == source_stat_after.st_mtime_ns)

        # ---- Un-approve blocks future export -----------------------------------
        status, upd = call("PATCH", f"/api/clips/{cid}", {"status": "rejected"})
        status, exp = call("POST", "/api/export", {"on_conflict": "ask"})
        check("export blocked after un-approving", status == 400, str(exp)[:120])

        print(f"  approved_start={approved_start} exported clip start={item.get('start')}")
    else:
        print("No SAMPLE path supplied; only health/session endpoints tested.")
        status, session = call("GET", "/api/session")
        check("session endpoint responds", status == 200, str(session)[:140])

    print(f"\nAPI RESULT: {PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
