"""In-memory, user-triggered background jobs (one heavy job at a time, queued).

There is no persistent queue, no scheduler and no watcher: a job only exists
after the user clicks a button in the interface. Jobs are queued and run
sequentially; the caller is never blocked or rejected.
"""
from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Callable

from .logging_setup import get_logger

log = get_logger("clipstudio.jobs")


class JobBusyError(RuntimeError):
    """Kept for compatibility; no longer raised."""
    pass


class JobCancelled(Exception):
    pass


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Job:
    def __init__(self, kind: str):
        self.id = uuid.uuid4().hex[:12]
        self.kind = kind
        self.status = "queued"          # queued | running | succeeded | failed | cancelled
        self.progress = 0.0
        self.stage = "Queued"
        self.detail = ""
        self.created_at = _now_iso()
        self.started_at: float | None = None
        self.finished_at: float | None = None
        self.result: dict | None = None
        self.error: str | None = None
        self.logs: list[str] = []
        self.cancel_requested = False
        self._lock = threading.Lock()

    def log(self, message: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        with self._lock:
            self.logs.append(f"[{stamp}] {message}")
            if len(self.logs) > 60:
                self.logs = self.logs[-60:]
        log.info("[job %s/%s] %s", self.kind, self.id, message)

    def update(self, progress: float | None = None, stage: str | None = None, detail: str | None = None) -> None:
        with self._lock:
            if progress is not None:
                self.progress = max(self.progress, min(100.0, max(0.0, float(progress))))
            if stage is not None:
                self.stage = stage
            if detail is not None:
                self.detail = detail

    def check_cancel(self) -> None:
        if self.cancel_requested:
            raise JobCancelled()

    def cancel(self) -> None:
        with self._lock:
            self.cancel_requested = True

    @property
    def active(self) -> bool:
        return self.status in ("queued", "running")

    def to_dict(self) -> dict:
        with self._lock:
            elapsed = None
            if self.started_at:
                elapsed = round((self.finished_at or time.time()) - self.started_at, 1)
            return {
                "id": self.id,
                "kind": self.kind,
                "status": self.status,
                "progress": round(self.progress, 1),
                "stage": self.stage,
                "detail": self.detail,
                "created_at": self.created_at,
                "elapsed_seconds": elapsed,
                "result": self.result,
                "error": self.error,
                "logs": self.logs[-8:],
                "cancel_requested": self.cancel_requested,
            }


class JobManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}
        self._order: list[str] = []
        self._active_id: str | None = None
        self._queue: list[tuple[Job, Callable[[Job], dict | None]]] = []

    def active_job(self) -> Job | None:
        with self._lock:
            if self._active_id and self._active_id in self._jobs:
                j = self._jobs.get(self._active_id)
                if j and j.active:
                    return j
            return None

    def start(self, kind: str, target: Callable[[Job], dict | None]) -> Job:
        with self._lock:
            job = Job(kind)
            self._jobs[job.id] = job
            self._order.append(job.id)
            # Keep only the 30 most recent jobs in memory.
            while len(self._order) > 30:
                old = self._order.pop(0)
                self._jobs.pop(old, None)
            if self._active_id is None or not (self._active_id in self._jobs and self._jobs[self._active_id].active):
                # No active job: this one will be started immediately below.
                self._active_id = job.id
            else:
                # A heavy job is already running: queue this one.
                self._queue.append((job, target))
                return job
        thread = threading.Thread(target=self._run, args=(job, target), daemon=True, name=f"job-{kind}-{job.id}")
        thread.start()
        return job

    def _run(self, job: Job, target: Callable[[Job], dict | None]) -> None:
        job.status = "running"
        job.started_at = time.time()
        with job._lock:
            if job.stage == "Queued":
                job.stage = {"transcribe": "Starting transcription…", "export": "Starting export…"}.get(job.kind, "Starting…")
        try:
            result = target(job)
            job.result = result or {}
            job.status = "succeeded"
            job.progress = 100.0
            job.log("Finished successfully.")
        except JobCancelled:
            job.status = "cancelled"
            job.error = "Cancelled by user."
            job.log("Cancelled by user.")
        except Exception as exc:  # noqa: BLE001 - surfaced to the UI
            job.status = "failed"
            job.error = str(exc) or type(exc).__name__
            job.log(f"Failed: {job.error}")
        finally:
            job.finished_at = time.time()

            # Drain the queue: if this job is done and nothing is active,
            # promote the next queued job to active and schedule it.
            with self._lock:
                if self._active_id == job.id:
                    self._active_id = None
                next_pair = None
                if self._queue and self._active_id is None:
                    next_pair = self._queue.pop(0)
                    next_job = next_pair[0]
                    next_job.status = "running"
                    next_job.started_at = time.time()
                    self._active_id = next_job.id
            # Spawn thread for the next queued job, after releasing the lock.
            if next_pair is not None:
                next_job, next_target = next_pair
                thread = threading.Thread(
                    target=self._run,
                    args=(next_job, next_target),
                    daemon=True,
                    name=f"job-{next_job.kind}-{next_job.id}",
                )
                thread.start()

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
        if not job or not job.active:
            return False
        job.cancel()
        return True
