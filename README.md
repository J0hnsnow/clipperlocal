# ClipStudio — Local Video Clipping Application

ClipStudio is a lightweight, **manually controlled** desktop-style web app that runs entirely on this computer
(Windows 11, `127.0.0.1` only). It lets you:

1. Select a local video (never modified).
2. Transcribe its spoken audio with your locally installed Whisper and save an `.srt` transcript.
3. Get five suggested 30–60 second short-form clip ideas from the transcript.
4. Preview each suggestion in the video player, edit start/end times, title, hook and summary, and
   **explicitly approve or reject** each clip.
5. Export only the approved clips with FFmpeg, keeping the **original audio**, with automatic
   post-export audio verification.

Nothing is uploaded, scheduled, watched or run automatically. Every action starts when you click a button.

---

## 1. Requirements

| Component | What was verified on this machine |
|---|---|
| OS | Windows 11 Pro |
| Python | 3.14.5 (`C:\Python314\python.exe`, on PATH) |
| FFmpeg / FFprobe | 9.1 full build from `winget` links, on PATH |
| Whisper | `faster-whisper` 1.2.1 (CTranslate2 4.9.3) with the `Systran/faster-whisper-small` model in the local Hugging Face cache. `openai-whisper` 20250625 (`small.pt`) is also installed but not required. |
| Node.js / npm | Node 24.15, npm 11.12 (only needed once to build the web interface) |
| Python packages | `fastapi`, `uvicorn` installed; `faster-whisper` and `numpy` already present |

Everything runs on CPU. No GPU is assumed or required.

---

## 2. Quick start

Open PowerShell, go to the project folder and run one command:

```powershell
cd C:\Users\Administrator\Desktop\clipstudio
.\start.ps1
```

The script:

1. checks Python, FFmpeg, FFprobe and the Python packages (installing missing Python packages from
   `backend\requirements.txt` if needed),
2. builds the React frontend if `frontend\dist` is missing or out of date (runs `npm install` if needed),
3. starts the FastAPI backend on `http://127.0.0.1:8765` and opens your default browser.

Options:

```powershell
.\start.ps1 -Port 8770        # use another port
.\start.ps1 -NoBrowser        # do not open the browser automatically
.\start.ps1 -Rebuild          # force a frontend rebuild
```

Stop the app with `Ctrl+C` in the PowerShell window.

> If PowerShell blocks the script because of its execution policy, run:
> `powershell -ExecutionPolicy Bypass -File .\start.ps1 -NoBrowser`

On first start, ClipStudio looks for `<workspace>\input.mp4`. **On this machine `input.mp4` is actually a folder**
containing one video (`Sharp Boys, Forex Scams and Crypto Traps _ The Signal Podcast EP 7.mp4`), so the app
detects the single video inside it and shows a notice. It never writes to that folder or file. If the default
source cannot be resolved, the start screen lists the videos found in the workspace and offers a file browser.

---

## 3. Where files are stored

The **project folder** is `C:\Users\Administrator\Desktop\clipstudio`. Generated files go to the **workspace**,
which defaults to the folder containing the project (`C:\Users\Administrator\Desktop`):

| Folder | Contents |
|---|---|
| `C:\Users\Administrator\Desktop\transcripts\` | Generated `.srt` transcripts (never overwritten — a new name such as `_en_2.srt` is used) |
| `C:\Users\Administrator\Desktop\clips\` | Exported, verified clips: `clip_01.mp4`, `clip_02.mp4`, … |
| `C:\Users\Administrator\Desktop\logs\` | `app.log` (rotating, up to 5 MB × 4) with jobs, commands and verification results |
| `clipstudio\data\` | Internal session state (`data\sessions\*.json`) and short-lived temp files (`data\tmp\`, removed after use) |

Existing files in `Desktop\clips` (from earlier work) are left alone. Set `CLIPSTUDIO_DATA_ROOT` before starting to
use a different workspace (e.g. `$env:CLIPSTUDIO_DATA_ROOT = 'D:\clipping'; .\start.ps1`). The footer of the app
always shows the active folders.

```
clipstudio\
  start.ps1                 one-command launcher (PowerShell 5.1+)
  backend\
    app.py                  FastAPI routes (API + serves built frontend)
    config.py               paths, env vars, limits
    media.py                FFprobe/FFmpeg, source resolver, streaming, export + audio verification
    transcription.py        faster-whisper integration, temporary WAV decoding, SRT writing
    suggestions.py          local heuristic clip recommendation engine
    state.py                per-video session state (transcript, suggestions, approvals)
    jobs.py                 in-memory background jobs (one at a time, progress + cancel)
    srt_utils.py            SRT formatting/parsing, filename sanitising
    models.py               request schemas
    logging_setup.py        rotating file log + console
    requirements.txt
  frontend\                 React + Vite app (source in src\, built to dist\)
  tests\
    test_core.py            probe, export, audio verification, suggestion engine tests
    test_api.py             full backend workflow test against a running server
    test_ui.py              optional browser test (Playwright + installed Chrome)
  data\                     session state + temp (created automatically)
```

---

## 4. Using the application

### Step 1 — Source video
- The left panel shows the filename, duration, resolution, frame rate, file size, video/audio codec, the full path
  and a read-only badge, plus a standard HTML5 video player.
- **Change video…** opens a local file browser (folders + video files only) where you can navigate or paste a path.
  A folder containing a single video (like `input.mp4` here) can also be selected directly.
- The source is only opened for reading. It is never overwritten, renamed, moved or deleted.

### Step 2 — Transcription
- Choose the **spoken language** (default: English) and click **Transcribe with local Whisper**.
- Progress, stage (decoding → loading model → transcribing → writing SRT), elapsed time and a rough ETA are shown.
  You can cancel; cancellation takes effect after the current segment.
- The finished transcript is displayed with clickable timestamps (click to jump the player), a text filter and a
  **Download .srt** button. The `.srt` is saved in `transcripts\`.
- **Language note:** Whisper's auto-detect can pick the wrong language. On this machine's input audio, `Auto-detect`
  misidentified the speech as Indonesian, while `English` produced the correct English transcript. If a transcript
  looks wrong, select the spoken language and re-transcribe.
- Re-transcribing replaces the transcript and clears existing suggestions, edits and approvals (you are asked to
  confirm first).

### Step 3 — Clip suggestions
- Click **Suggest 5 clips** after transcribing. The analyzer uses only the transcript and picks up to five
  non-overlapping segments of 30–60 seconds aligned to sentence boundaries, scored for:
  strong opening/questions, insight or surprising language, concrete numbers, completeness, speech density
  (words/sec + filler ratio), topic focus and mid-range duration (40–55 s preferred).
- Each card shows: clip number, start/end timestamp, duration, a suggested **title**, the **opening hook**,
  a brief **content summary**, **why it is worth clipping**, the actual **transcript excerpt**, a heuristic score 0–100
  and a preview button.
- These are recommendations only. Nothing is cut, exported or changed until you act on it.
- If a short video cannot fit five non-overlapping 30–60 s clips, you get as many as fit and a message explaining it.

### Step 4 — Review and approval
- On each card:
  - **Preview clip** plays only the clip range in the main player, then stops (a badge shows the clip and range).
    Preview uses the times currently typed in the card, so you can test edits before saving.
  - Edit **Start (seconds)**, **End (seconds)**, **Title**, **Opening hook**, **Brief content summary**.
    The **Set start to player position** / **Set end to player position** buttons use the current player position. Format (`HH:MM:SS.mmm`) and duration
    update live; ranges outside 30–60 s or beyond the video are flagged.
  - **Save edits** validates on the server and refreshes the transcript excerpt for the new range.
  - **Approve clip** saves the current edits and marks the clip approved (green card, green timeline marker,
    included in the export list). **Reject** excludes it. **Set to pending** removes either decision.
- Editing an approved clip’s timestamps resets it to pending if you save without re-approving; the
  **Save edits & keep approved** button re-approves explicitly.
- The timeline under the player shows all clip ranges by status and the current playhead; click a marker to preview.

### Step 5 — Export
- **Export Approved Clips** exports only clips with status **Approved**, in clip-number order, to
  `<workspace>\clips\clip_01.mp4`, `clip_02.mp4`, … using FFmpeg.
- Per-clip encoding progress is shown, then a verification report for every exported clip.
- **Existing files are never overwritten silently.** Before exporting, the backend checks the target names.
  If any exist, the app shows a dialog listing them and asks you to choose:
  - **Save with unique names** — keeps existing files and writes `clip_01_2.mp4`, etc.
  - **Overwrite existing files** — replaces only the listed files (explicit confirmation).
  - **Cancel** — nothing happens.
- Failed clips are reported individually with the reason; a clip that fails verification is discarded and not left
  in the `clips` folder.

---

## 5. Original audio preservation (non-negotiable policy)

The app never introduces, generates, replaces, translates, dubs, mixes, filters, separates or enhances audio.

**Whisper** is used only to recognize speech and write text. The transcription step decodes a copy of the audio to
a temporary mono 16 kHz WAV inside `clipstudio\data\tmp` for recognition and deletes it afterwards. Whatever Whisper
outputs (including mistakes or wrong language) never affects the source or exported audio.

**Export command** (built as an argument list, `shell=False`, no user input interpolated as a command string):

```
ffmpeg -hide_banner -nostdin -loglevel error -progress pipe:1 -nostats ^
  -ss START -i SOURCE -t DURATION ^
  -map 0:v:0 -map 0:a:0? ^
  -c:v libx264 -preset medium -crf 20 -pix_fmt yuv420p ^
  -c:a aac -b:a 192k -movflags +faststart -f mp4 PARTIAL_OUTPUT
```

- `-map 0:v:0` selects the first original video stream.
- `-map 0:a:0?` selects the first original audio stream when present.
- No `-an`, no extra inputs, no audio filters (`-af`, `-filter_complex`), no replacement audio, no TTS/dubbing services.
- If the source has no audio stream, the export contains no audio stream and the UI says so; nothing is invented.
- The re-encode converts the original audio samples to AAC (the source here is already AAC 44.1 kHz stereo); the
  content is the original audio.

**Pre-export inspection:** FFprobe records the source stream layout and audio stream parameters
(codec, sample rate, channels, duration) and the source file size + modification time.

**Post-export verification** (any failure marks the clip as not exported and deletes the partial file):

1. The partial file is probe-able and contains exactly one video stream and no unexpected streams.
2. If the source has audio: the clip has exactly **one** audio stream (the mapped original), with a compatible
   codec, and its audio duration matches the clip duration within tolerance (`max(0.35 s, 3%)`).
3. If the source has no audio: the clip must have no audio streams.
4. Clip duration matches the requested range within tolerance (`max(0.4 s, 3%)`).
5. **Audio content check:** up to 60 s of the source segment and the exported clip are decoded to 8 kHz mono PCM.
   A 100 ms RMS envelope is computed for both; the envelope correlation must be **≥ 0.85** and the RMS levels must
   differ by **≤ 4 dB**. (Re-encoded original audio scores ≈ 1.00; a different/replaced/generated audio segment scores
   near 0 — the test suite checks this negative control.)
6. The source file's size and modification time must be unchanged after export.
7. The final file is only moved into `clips\` after all checks pass. The exact FFmpeg command and all check details
   are shown in the UI (“Verification checks”) and written to `logs\app.log`.

> Even with the “Overwrite existing files” option, the export target is checked to make sure it can never be the
> source file itself.

---

## 6. Source file protection & safety

- The source video is opened read-only for probing, streaming and FFmpeg input. There is no code path that writes,
  renames, moves or deletes it; the export function refuses paths outside `clips\` and refuses to write to the source.
- Every generated file gets a unique name if a file already exists (SRT transcripts, `_2` clips with “unique”).
- The server binds to `127.0.0.1` only. No telemetry, no cloud APIs, no background watchers, no scheduled jobs, no
  persistent queue. Subprocess calls use argument lists without a shell.
- Existing approvals and edits persist per source file in `clipstudio\data\sessions\`; reopening the same video
  restores its transcript, suggestions and decisions. Changing the video is blocked while a job is running.
- Only one heavy job (transcription or export) runs at a time.

---

## 7. Performance on this machine

- Whisper engine: `faster-whisper`, model `small`, CPU `int8`, 4 threads, beam size 1, no VAD (the Silero VAD model
  is not cached and `vad_filter=True` triggers a network download that hangs here).
- Measured: a 150 s sample transcribes in ≈ 88 s after the model loads (≈ 0.6× realtime). The full 51.6-minute
  podcast can be expected to take roughly **30–50 minutes** on this CPU; the progress panel shows the percentage
  and a rough ETA. Model load takes ~6–40 s the first time and is cached in the server process afterwards.
- Export re-encodes video with libx264 `medium`/CRF 20 (~10–15 s for a 35–50 s 480p clip) and is faster than
  realtime.
- No GPU is used. Peak memory is dominated by the Whisper model (well under 2 GB).

### Why not PyAV / VAD / auto language?
The installed `faster-whisper 1.2.1` calls `av.open(..., metadata_errors="ignore")` which the installed PyAV build
does not accept. ClipStudio therefore decodes audio with FFmpeg to a temporary WAV and passes a NumPy float32 array
to `WhisperModel.transcribe`, bypassing PyAV entirely.

---

## 8. Configuration (environment variables)

| Variable | Default | Purpose |
|---|---|---|
| `CLIPSTUDIO_DATA_ROOT` | parent of project folder (`C:\Users\Administrator\Desktop`) | Workspace containing `clips\`, `transcripts\`, `logs\` |
| `CLIPSTUDIO_PORT` | `8765` | Informational port value (start.ps1 passes `-Port` to uvicorn) |
| `CLIPSTUDIO_WHISPER_MODEL` | `small` | faster-whisper model name (must exist in local cache) |
| `CLIPSTUDIO_WHISPER_THREADS` | `4` | CPU threads for CTranslate2 (4 measured fastest here) |
| `CLIPSTUDIO_WHISPER_BEAM` | `1` | Beam size (1 = fastest) |
| `CLIPSTUDIO_FFMPEG` / `CLIPSTUDIO_FFPROBE` | PATH lookup | Explicit tool paths |

Backend API (all JSON, localhost only):

| Method & path | Purpose |
|---|---|
| `GET /api/health` | tool/whisper status, paths, languages, active job |
| `GET /api/session` | current session state (auto-opens default `input.mp4` on first use) |
| `POST /api/video/select` | `{path}` — validate, probe and select a video (file or single-video folder) |
| `GET /api/fs/list?path=` | folder browser (drives, folders, video files) |
| `GET /api/video/stream` | read-only byte-range stream of the current source for the player |
| `POST /api/transcribe` | `{language}` → `{job_id}` |
| `POST /api/suggestions` | generate (or regenerate) clip suggestions |
| `PATCH /api/clips/{id}` | edit `start`, `end`, `hook`, `title`, `summary`, `status` |
| `POST /api/export` | `{on_conflict: "ask"｜"overwrite"｜"unique"}` → `{job_id}` or 409 conflict list |
| `GET /api/jobs/{id}`, `POST /api/jobs/{id}/cancel` | job progress / cancellation |
| `GET /api/transcript/download`, `GET /api/export/download?name=` | download SRT / exported clip |

---

## 9. Testing

Run from the project folder.

```powershell
# 1. Core tests: SRT helpers, range parsing, suggestion engine, real export + audio verification
#    Uses a scratch workspace with the real Desktop input as the read-only source.
$env:CLIPSTUDIO_DATA_ROOT = "$env:TEMP\clipstudio_test_ws"
python tests\test_core.py

# 2. Full API workflow test against a running server on a scratch workspace
#    (put a short sample video in the scratch workspace first, e.g. a 2-3 minute cut of the source)
$env:CLIPSTUDIO_DATA_ROOT = "$env:TEMP\clipstudio_test_ws2"
python -m uvicorn backend.app:app --host 127.0.0.1 --port 8799
# in a second terminal:
python tests\test_api.py http://127.0.0.1:8799 "$env:TEMP\clipstudio_test_ws2\sample.mp4"

# 3. Optional browser E2E test (requires: python -m pip install playwright, and Google Chrome installed)
python tests\test_ui.py http://127.0.0.1:8799 "$env:TEMP\clipstudio_test_ws2"
```

What the tests cover:

- `test_core.py` — SRT round-trip; HTTP Range parsing; 5 non-overlapping 30–60 s suggestions from a 51-minute SRT;
  a real 35 s FFmpeg export whose verification passes (audio correlation ≈ 1.0, RMS diff 0.0 dB, duration 35.00 s,
  source size/mtime unchanged); **negative control** proving the audio check rejects a mismatched audio segment;
  refusal to overwrite without confirmation; unique naming.
- `test_api.py` — health, file browser, video select (file and single-video folder), Range streaming, transcription
  job + SRT download, suggestions, edit validation, timestamp/hook/title edits with excerpt refresh, approval /
  rejection / re-approval on edit, export blocked without approvals, export of only approved clips, verification
  report, 409 conflict detection, unique export without overwriting, explicit overwrite, source SHA-256 unchanged,
  export blocked again after un-approving.
- `test_ui.py` — headless Chrome drives the real interface: welcome screen → select → transcribe with progress →
  transcript display / filter / seek → suggestions → range preview stopping at the edited end time → edit + save +
  approve/reject → export + verification badges + download → conflict dialog → unique export → file picker →
  reload persistence → no console errors.

---

## 10. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `Port 8765 is already in use` | Another app (or a previous ClipStudio window) uses it. Close it or run `.\start.ps1 -Port 8766`. |
| PowerShell refuses to run `start.ps1` | Execution policy. Run `powershell -ExecutionPolicy Bypass -File .\start.ps1`. |
| `FFmpeg was not found on PATH` | Install FFmpeg (or open a new terminal after installing). Verify with `ffmpeg -version` and `ffprobe -version`. |
| Frontend shows “Frontend is not built” / 503 | Run `.\start.ps1 -Rebuild` (or `cd frontend; npm install; npm run build`). |
| `faster-whisper is not available` | `python -m pip install -r backend\requirements.txt`. |
| `Could not load the local Whisper model 'small'` | The model is not in the local cache. Either restore the cached `Systran/faster-whisper-small` model or run once with network: `python -c "from faster_whisper import WhisperModel; WhisperModel('small')"`. |
| Transcription never progresses after “Transcribing…” | Confirm the installed faster-whisper is used (VAD is disabled on purpose because it hangs while fetching Silero VAD). Check `logs\app.log`. |
| Transcript is in the wrong language / nonsense | Auto-detect misidentified the speech. Select the spoken language (English for this input) and click **Re-transcribe**. The audio is never touched. |
| “The selected video has no audio stream” | The file has no audio track; transcription is impossible and no audio will be invented. Export still works as video-only with the verification note. |
| Browser shows a black/unplayable preview for some files | The player streams the original file as-is. H.264/AAC MP4 (like `input.mp4`'s video) plays in Chrome/Edge. Exotic codecs may not decode in the browser even though FFmpeg/export handles them. |
| Export fails with “Export verification failed” | The clip was discarded, nothing was kept. The verification panel/logs list which check failed (audio missing, duration mismatch, correlation < 0.85, RMS difference > 4 dB, source changed). |
| “Some export files already exist” | Choose **Save with unique names** (e.g. `clip_01_2.mp4`) or **Overwrite existing files** in the dialog. |
| Suggestion quality seems generic | Suggestions come from local transcript heuristics (no LLM/service). Every field is editable before approval, and approving is always manual. The English-oriented keyword lists also work on other languages but are tuned for English. |
| `Permission denied` reading a source path | Choose a file readable by your Windows user. A folder path is accepted only when it contains exactly one video. |
| Full podcast transcription is slow | Expected on this 4-core Xeon with no GPU: `small` int8 ≈ 0.6–0.8× realtime. Progress and rough ETA are shown; you can cancel. Do not start other heavy work simultaneously. |
| App state looks stale | Session state is saved per video in `clipstudio\data\sessions\`. Re-select the video. Deleting `clipstudio\data\sessions\*.json` resets saved sessions (optional, manual). Logs are in `logs\app.log`. |

---

## 11. Known limitations (by design)

- Suggestions are heuristic and deterministic; there is no AI summarisation and no external API.
- The UI runs one job at a time; there is no queue or parallel export.
- Preview streams the original file to the browser; unsupported codecs in the browser cannot be previewed there.
- Whisper runs on CPU with the locally cached `small` model only (no automatic model downloads at runtime).
- The app is designed for a single local user on `127.0.0.1`; there is no authentication.
