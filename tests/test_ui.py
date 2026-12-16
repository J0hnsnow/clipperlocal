"""Browser UI end-to-end test using Playwright + the locally installed Chrome.

Usage:
    python tests/test_ui.py http://127.0.0.1:8799 "<workspace-with-one-sample-video>"

The server must be running with CLIPSTUDIO_DATA_ROOT pointing at the scratch
workspace. The script drives Chrome through the complete workflow:
welcome -> select video -> transcribe -> suggestions -> preview range ->
edit/approve/reject -> export -> conflict dialog (unique names) -> reload.
Screenshots are saved to CLIPSTUDIO_UI_SHOTS (default: system temp).
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright, expect

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8799").rstrip("/")
WORKSPACE = Path(sys.argv[2]) if len(sys.argv) > 2 else None
SHOTS = Path(os.environ.get("CLIPSTUDIO_UI_SHOTS", Path(tempfile.gettempdir()) / "clipstudio_ui_shots"))
SHOTS.mkdir(parents=True, exist_ok=True)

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


def shot(page, name: str) -> None:
    path = SHOTS / f"{name}.png"
    page.screenshot(path=str(path), full_page=True)
    print(f"    screenshot: {path}", flush=True)


def video_state(page) -> dict:
    return page.evaluate(
        """() => {
            const v = document.querySelector('video');
            if (!v) return null;
            return { currentTime: v.currentTime, paused: v.paused, readyState: v.readyState, duration: v.duration, src: v.currentSrc };
        }"""
    )


def main() -> int:
    if WORKSPACE is None:
        print("WORKSPACE argument required")
        return 2
    workspace = WORKSPACE.resolve()
    console_errors: list[str] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            channel="chrome",
            headless=True,
            args=["--autoplay-policy=no-user-gesture-required", "--window-size=1440,1000"],
        )
        context = browser.new_context(viewport={"width": 1440, "height": 1000}, accept_downloads=True)
        page = context.new_page()
        page.on("pageerror", lambda err: console_errors.append(f"pageerror: {err}"))

        def on_console(msg):
            if msg.type != "error":
                return
            # The export phase deliberately triggers one 409 (existing target files); Chrome logs
            # every non-2xx fetch as a console error. That one is expected and handled by the UI.
            if "status of 409" in msg.text:
                return
            console_errors.append(f"console.error: {msg.text}")

        page.on("console", on_console)

        # ---- 1. Welcome screen -------------------------------------------------
        print("== Welcome screen ==", flush=True)
        page.goto(BASE + "/", wait_until="domcontentloaded")
        page.wait_for_selector(".welcome", timeout=20000)
        expect(page.get_by_role("heading", name="Select a video to begin")).to_be_visible()
        shot(page, "01_welcome")
        rows = page.locator(".welcome-row")
        check("welcome lists workspace video candidate", rows.count() == 1 and "sample_150.mp4" in rows.first.inner_text(), rows.first.inner_text() if rows.count() else "")

        # ---- 2. Select video ----------------------------------------------------
        print("== Select video ==", flush=True)
        rows.first.click()
        page.wait_for_selector(".source-panel", timeout=60000)
        page.wait_for_function("() => { const v = document.querySelector('video'); return v && v.readyState >= 1; }", timeout=20000)
        meta = page.locator(".meta-grid").inner_text()
        check("source metadata shown (duration/resolution/fps/size)", all(x in meta for x in ["2m 30s", "854 × 480", "30 fps", "10.3 MB"]), meta.replace("\n", " | ")[:160])
        vs = video_state(page)
        check("video preview loaded from stream endpoint", vs and vs["readyState"] >= 1 and "/api/video/stream" in vs["src"], str(vs))
        page.wait_for_timeout(600)
        shot(page, "02_selected")

        # ---- 3. Transcription ---------------------------------------------------
        print("== Transcription (CPU, may take ~1-2 min for 150s sample) ==", flush=True)
        page.get_by_role("button", name="Transcribe with local Whisper").click()
        page.wait_for_selector(".job-box", timeout=10000)
        page.wait_for_timeout(1200)
        shot(page, "03_transcribing")
        check("job progress visible", "Transcription" in page.locator(".job-box").inner_text(), page.locator(".job-box").inner_text().replace("\n", " | ")[:140])
        page.wait_for_selector(".transcript-list .tr-row", timeout=900000)
        page.wait_for_selector(".job-box.job-succeeded", timeout=20000)
        rows_count = page.locator(".transcript-list .tr-row").count()
        check("transcript displayed with timestamps", rows_count > 5 and page.locator(".ts-btn").count() > 5, f"{rows_count} rows")
        meta_text = page.locator(".tr-meta").inner_text()
        check("transcript metadata shows language + model + SRT", "English" in meta_text and "Whisper small" in meta_text and ".srt" in meta_text, meta_text.replace("\n", " | ")[:160])
        dl = page.locator(".tr-actions a", has_text="Download .srt")
        check("download SRT link present", dl.count() == 1 and dl.first.get_attribute("href") == "/api/transcript/download")
        resp = page.request.get(BASE + "/api/transcript/download")
        body = resp.body().decode("utf-8", "replace")
        check("SRT download returns subtitle content", resp.status == 200 and "-->" in body and len(body) > 200, f"status={resp.status} bytes={len(body)}")
        page.wait_for_timeout(500)
        shot(page, "04_transcript")

        # Click a transcript timestamp to seek the player
        first_ts = page.locator(".ts-btn").nth(3)
        ts_text = first_ts.inner_text()
        first_ts.click()
        page.wait_for_timeout(500)
        vs = video_state(page)
        check("clicking transcript timestamp seeks video", vs["currentTime"] > 0, f"timestamp {ts_text} -> currentTime {vs['currentTime']:.2f}")

        # Filter transcript
        page.locator(".tr-search").fill("broker")
        page.wait_for_timeout(300)
        filtered_count = page.locator(".transcript-list .tr-row").count()
        check("transcript filter reduces rows", 0 < filtered_count < rows_count, f"{filtered_count} of {rows_count}")
        page.locator(".tr-search").fill("")
        page.wait_for_timeout(200)

        # ---- 4. Suggestions -----------------------------------------------------
        print("== Clip suggestions ==", flush=True)
        page.get_by_role("button", name="Suggest 5 clips").click()
        page.wait_for_selector(".clip-card", timeout=30000)
        cards = page.locator(".clip-card")
        card1 = cards.nth(0)
        n_cards = cards.count()
        check("clip suggestion cards shown", 1 <= n_cards <= 5, f"{n_cards} cards")
        card1_text = cards.nth(0).inner_text().lower()
        # CSS uppercases some labels, so compare case-insensitively. Field values live in
        # <input>/<textarea> and are not part of inner_text; check those separately.
        check("card shows hook/why/excerpt/timestamps",
              all(x in card1_text for x in ["clip 01", "pending review", "why it is worth clipping", "transcript excerpt", "start (seconds)", "opening hook", "title"]),
              card1_text.replace("\n", " | ")[:180])
        check("card fields contain suggested hook/title/summary/start/end",
              all([
                  bool(card1.locator("input[type=text]").input_value().strip()),
                  bool(card1.locator("textarea").nth(0).input_value().strip()),
                  bool(card1.locator("textarea").nth(1).input_value().strip()),
                  card1.locator("input[type=number]").nth(0).input_value().strip() != "",
                  card1.locator("input[type=number]").nth(1).input_value().strip() != "",
              ]),
              f"title={card1.locator('input[type=text]').input_value()!r} hook={card1.locator('textarea').nth(0).input_value()[:50]!r}")
        page.wait_for_timeout(400)
        shot(page, "05_suggestions")

        # ---- 5. Range preview using edited (unsaved) end time ------------------
        print("== Clip range preview ==", flush=True)
        start_val = float(card1.locator("input[type=number]").nth(0).input_value())
        end_input = card1.locator("input[type=number]").nth(1)
        end_input.fill(str(round(start_val + 3.0, 2)))
        card1.get_by_role("button", name="Preview clip").click()
        page.wait_for_selector(".preview-badge", timeout=5000)
        page.wait_for_timeout(700)
        vs = video_state(page)
        check("preview starts near clip start and plays", (not vs["paused"]) and abs(vs["currentTime"] - start_val) < 1.5, f"t={vs['currentTime']:.2f} paused={vs['paused']} start={start_val}")
        page.wait_for_timeout(4200)
        vs = video_state(page)
        check("preview stops at the edited end time", vs["paused"] and abs(vs["currentTime"] - (start_val + 3.0)) < 1.0,
              f"t={vs['currentTime']:.2f} paused={vs['paused']} expected_end={start_val + 3.0:.2f}")
        badge = page.locator(".preview-badge").inner_text()
        check("preview badge shows clip + finished", "Previewing clip 01" in badge and "finished" in badge, badge.replace("\n", " | "))
        shot(page, "06_preview_ended")
        card1.get_by_role("button", name="Discard changes").click()
        page.locator(".preview-badge button", has_text="Stop preview").click()
        page.wait_for_timeout(300)

        # ---- 6. Edit + save + approve --------------------------------------------
        print("== Edit, approve, reject ==", flush=True)
        card1.locator("input[type=text]").fill("UI Test Title — Edited")
        card1.locator("textarea").nth(0).fill("UI test hook: the opening line")
        new_start = round(start_val + 0.5, 2)
        card1.locator("input[type=number]").nth(0).fill(str(new_start))
        card1.get_by_role("button", name="Save edits").click()
        page.wait_for_selector(".toast.toast-success", timeout=8000)
        page.wait_for_timeout(600)
        check("edit saved to server (title persists)", card1.locator("input[type=text]").input_value() == "UI Test Title — Edited")
        saved_start = float(card1.locator("input[type=number]").nth(0).input_value())
        check("edited start timestamp saved", abs(saved_start - new_start) < 0.001, f"{saved_start}")
        check("status still pending after edits", "Pending review" in card1.inner_text())
        check("excerpt refreshed hint cleared", "save edits to refresh" not in card1.inner_text())
        card1.get_by_role("button", name="Approve clip").click()
        page.wait_for_selector(".clip-card.clip-approved", timeout=8000)
        check("approved card visually distinguished", "Approved — this clip will be exported" in cards.nth(0).inner_text())
        check("timeline shows approved marker", page.locator(".tl-clip.tl-approved").count() == 1)

        if n_cards > 1:
            card2 = cards.nth(1)
            card2.get_by_role("button", name="Reject").click()
            page.wait_for_selector(".clip-card.clip-rejected", timeout=8000)
            check("rejected card visually distinguished", "Rejected — this clip will not be exported" in card2.inner_text())
        check("export list contains only the approved clip", page.locator(".export-list li").count() == 1, page.locator(".export-list").inner_text().replace("\n", " | ")[:140])
        page.wait_for_timeout(400)
        shot(page, "07_reviewed")

        # ---- 7. Export ------------------------------------------------------------
        print("== Export ==", flush=True)
        page.get_by_role("button", name="Export Approved Clips").click()
        page.wait_for_selector("#export .job-box", timeout=10000)
        page.wait_for_selector(".export-result .export-item.ok", timeout=180000)
        result_text = page.locator(".export-result").inner_text()
        check("export result: all clips verified", "All 1 clip exported and verified" in result_text, result_text.replace("\n", " | ")[:160])
        check("verification badges shown", page.locator(".export-result .verif-badge.ok").count() >= 4, f"{page.locator('.export-result .verif-badge.ok').count()} badges")
        check("audio correlation reported", "envelope correlation" in result_text and "RMS level diff" in result_text,
              next((l for l in result_text.splitlines() if "envelope correlation" in l), "")[:150])
        clip_file = workspace / "clips" / "clip_01.mp4"
        check("exported clip exists on disk", clip_file.is_file() and clip_file.stat().st_size > 100000, str(clip_file))
        dl2 = page.locator(".export-result a", has_text="Download")
        if dl2.count():
            r = page.request.get(BASE + dl2.first.get_attribute("href"))
            check("exported clip downloadable from UI link", r.status == 200 and len(r.body()) > 100000, f"status={r.status} bytes={len(r.body())}")
        page.wait_for_timeout(400)
        shot(page, "08_exported")

        # ---- 8. Conflict dialog -> unique names -----------------------------------
        print("== Export conflict handling ==", flush=True)
        mtime_before = clip_file.stat().st_mtime_ns
        page.get_by_role("button", name="Export Approved Clips").click()
        page.wait_for_selector(".conflict-modal", timeout=10000)
        dialog_text = page.locator(".conflict-modal").inner_text()
        check("conflict dialog lists existing file", "clip_01.mp4" in dialog_text and "Nothing has been overwritten" in dialog_text)
        shot(page, "09_conflict_dialog")
        page.locator(".conflict-modal").get_by_role("button", name="Save with unique names").click()
        page.wait_for_selector(".export-result .export-item.ok", timeout=180000)
        page.wait_for_timeout(600)
        result_text2 = page.locator(".export-result").inner_text()
        check("unique export result shown", "clip_01_2.mp4" in result_text2 and "Unique filenames were used" in result_text2,
              result_text2.replace("\n", " | ")[:180])
        unique_file = workspace / "clips" / "clip_01_2.mp4"
        check("unique clip file created", unique_file.is_file() and unique_file.stat().st_size > 100000, str(unique_file))
        check("existing clip_01.mp4 was not overwritten", clip_file.stat().st_mtime_ns == mtime_before)
        shot(page, "10_unique_export")

        # ---- 9. File picker -------------------------------------------------------
        print("== File picker ==", flush=True)
        page.get_by_role("button", name="Change video…").click()
        page.wait_for_selector(".file-picker", timeout=8000)
        page.wait_for_selector(".file-picker .picker-row", timeout=8000)
        picker_text = page.locator(".file-picker").inner_text()
        check("file picker lists the video", "sample_150.mp4" in picker_text, picker_text.replace("\n", " | ")[:160])
        shot(page, "11_file_picker")
        page.locator(".file-picker").get_by_role("button", name="Cancel").click()
        page.wait_for_selector(".file-picker", state="detached", timeout=5000)

        # ---- 10. Reload restores session state -------------------------------------
        print("== Reload / persistence ==", flush=True)
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector(".clip-card.clip-approved", timeout=15000)
        check("approved state restored after reload", page.locator(".clip-card.clip-approved").count() == 1)
        check("transcript restored after reload", page.locator(".transcript-list .tr-row").count() > 5)
        check("last export result restored after reload", page.locator(".export-result").count() == 1)
        page.wait_for_function("() => { const v = document.querySelector('video'); return v && v.readyState >= 1; }", timeout=15000)
        page.wait_for_timeout(500)
        shot(page, "12_reloaded")

        check("no browser console errors or page errors", len(console_errors) == 0, " | ".join(console_errors[:3]))

        browser.close()

    print(f"\nUI RESULT: {PASS} passed, {FAIL} failed")
    print(f"Screenshots: {SHOTS}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
