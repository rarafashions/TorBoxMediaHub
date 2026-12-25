"""In-memory background task state shared by the server and its workers."""

from datetime import datetime
from time import monotonic
from threading import Lock
from typing import Any, Dict, List, Optional


class BackgroundTaskManager:
    def __init__(self) -> None:
        self._lock = Lock()
        self.stage = ""
        self._started = self._updated = monotonic()
        self._stage_started = self._last_progress = self._started
        self.running: bool = False
        self.task_type: str = "idle"
        self.message: str = "Ready"
        self.current: int = 0
        self.total: int = 0
        self.logs: List[str] = []
        self.builtin_progress = None
        self._cancel_requested = False

    def start(self, task_type: str, message: str, total: int = 0) -> bool:
        with self._lock:
            if self.running:
                return False
            self.running = True
            self.builtin_progress = None
            self._cancel_requested = False
            self.stage = ""
            self._started = self._updated = monotonic()
            self._stage_started = self._last_progress = self._started
            self.task_type = task_type
            self.message = message
            self.current = 0
            self.total = total
            self.logs = [f"[{datetime.now().strftime('%H:%M:%S')}] {message}"]
            return True

    def update(
        self,
        current: Optional[int] = None,
        total: Optional[int] = None,
        message: Optional[str] = None,
        log_line: Optional[str] = None,
        stage: Optional[str] = None,
    ) -> None:
        with self._lock:
            self._updated = monotonic()
            if stage is not None and stage != self.stage:
                self.stage = stage
                self.current = self.total = 0
                self._stage_started = self._last_progress = self._updated
                self.logs.append(f"[{datetime.now().strftime('%H:%M:%S')}] {stage}")
                self.logs = self.logs[-80:]
            if current is not None:
                if current > self.current:
                    self._last_progress = self._updated
                elif current < self.current:
                    self._stage_started = self._last_progress = self._updated
                self.current = current
            if total is not None:
                self.total = total
            if message is not None:
                self.message = message
            if log_line:
                self.logs.append(f"[{datetime.now().strftime('%H:%M:%S')}] {log_line}")
                if len(self.logs) > 80:
                    self.logs = self.logs[-80:]

    def request_cancel(self) -> bool:
        """Request cooperative cancellation for supported background tasks."""
        cancellable = {"batch_enrich", "batch_subtitle", "batch_reclassify"}
        with self._lock:
            if not self.running or self.task_type not in cancellable:
                return False
            if not self._cancel_requested:
                self._cancel_requested = True
                self.message = "Stopping background task; waiting for active step..."
                self.logs.append(f"[{datetime.now().strftime('%H:%M:%S')}] {self.message}")
                self.logs = self.logs[-80:]
            return True

    def cancellation_requested(self) -> bool:
        with self._lock:
            return self._cancel_requested

    def begin_builtin_progress(self, total: int, totals: Optional[Dict[str, int]] = None) -> None:
        """Start an inventory of per-video built-in checks for this task."""
        with self._lock:
            self.builtin_progress = {
                key: {"total": max(0, int((totals or {}).get(key, total))), "checked": 0,
                      "found": 0, "not_found": 0, "failed": 0}
                for key in ("cover", "metadata", "subtitles")
            }

    def record_builtin_inspection(self, result: Dict[str, Any], categories=None) -> None:
        """Record only categories actually checked; never infer unknown data."""
        skipped_unchanged = bool(result.get("skipped_unchanged"))
        probe_ok = result.get("status") == "complete"
        nfos = result.get("metadata_sidecars") or []
        nfo_failed = any(row.get("status") != "complete" for row in nfos)
        found = {
            "cover": bool(result.get("artwork")),
            "metadata": bool(result.get("metadata")) or any(
                row.get("status") == "complete" and bool(row.get("metadata")) for row in nfos),
            "subtitles": bool(result.get("subtitles")),
        }
        with self._lock:
            if self.builtin_progress is None:
                return
            for key, item in self.builtin_progress.items():
                if categories is not None and key not in categories:
                    continue
                if item["checked"] >= item["total"]:
                    continue
                item["checked"] += 1
                if skipped_unchanged:
                    item["skipped"] = int(item.get("skipped", 0)) + 1
                elif not probe_ok or (key == "metadata" and nfo_failed):
                    item["failed"] += 1
                else:
                    outcome = "found" if found[key] else "not_found"
                    item[outcome] += 1

    def finish(self, message: str) -> None:
        with self._lock:
            self.running = False
            self._updated = monotonic()
            if self.stage:
                self.stage = ""
                self.current = self.total = 0
            self.message = message
            self.logs.append(f"[{datetime.now().strftime('%H:%M:%S')}] {message}")
            if len(self.logs) > 80:
                self.logs = self.logs[-80:]

    def status(self) -> Dict[str, Any]:
        with self._lock:
            timing = {}
            if self.task_type in ("sync_torbox", "auto_import_torbox", "batch_subtitle"):
                now = monotonic()
                phase_seconds = now - self._stage_started
                remaining = None
                stage = self.stage or ("Searching subtitles" if self.task_type == "batch_subtitle" and self.running else "")
                if (self.running and stage and self.total > self.current >= 5
                        and phase_seconds >= 10 and now - self._last_progress < 30):
                    remaining = int((self.total - self.current) * phase_seconds / self.current)
                timing = {
                    "stage_remaining_seconds": remaining,
                    "stage": stage,
                    "elapsed_seconds": int((now if self.running else self._updated) - self._started),
                    "idle_seconds": int(now - self._updated) if self.running else 0,
                }
            return {
                "cloud_sync_options": True,
                "builtin_progress": ({key: dict(value) for key, value in self.builtin_progress.items()}
                                     if self.builtin_progress is not None else None),
                **timing,
                "cancel_requested": self._cancel_requested,
                "running": self.running,
                "task_type": self.task_type,
                "message": self.message,
                "current": self.current,
                "total": self.total,
                "logs": list(self.logs),
            }


TASK_MGR = BackgroundTaskManager()