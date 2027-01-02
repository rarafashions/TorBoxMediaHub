"""In-memory background task registry shared by the server and its workers.

The legacy API (``start``/``update``/``finish``/``status``) still works for one
task, but the registry now tracks every task: one per task type, heavy library
tasks are mutually exclusive, and light News tasks may run alongside them.
``job_registry.spawn`` transfers the task created by ``start`` to the worker
thread, so existing workers keep calling ``TASK_MGR.update()`` unchanged.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime
from time import monotonic
from typing import Any, Dict, List, Optional

TaskDict = Dict[str, Any]


class TaskCancelled(Exception):
    """Raised by a cooperative worker after the user cancels its task."""


# One task per type; these may run together with heavy library work. They write
# to smart_app.db, not the main library database.
LIGHT_TASK_TYPES = frozenset({
    "news_refresh",
    "news_explore",
    "news_agent_ask",
    "news_agent_chat",
    "news_agent_watch_check",
    "news_watch_check",
    "news_taste_refresh",
    "news_source_refresh",
    "news_source_cleanup",
})

# Target task type is `naming_classification`; the legacy `classify_pending`
# name stays accepted as an alias (route, start(), conflict checks) so existing
# API clients and workers keep working during migration.
TASK_TYPE_ALIASES: Dict[str, str] = {
    "classify_pending": "naming_classification",
}

# Heavy tasks inspect or write the main library DB and must run one at a time.
# Anything not listed as light is treated as heavy so a new endpoint cannot
# accidentally run in parallel with a library scan.
HEAVY_TASK_TYPES = frozenset({
    "sync_torbox",
    "auto_import_torbox",
    "scan_local",
    "retry_builtin_cloud",
    "naming_classification",
    "bulk_classification",
    "batch_enrich",
    "batch_enrich_film_adult",
    "gradual_reenrich",
    "batch_subtitle",
    "sync_ds_catalog",
    "sync_selected_keywords",
    "subtitle_quality_audit",
    "poster_audit",
    "promo_ads_scan",
    "create_playlist",
    "append_playlist",
    "library_maintenance",
})

# Only task types whose workers actually poll ``cancellation_requested()`` are
# advertised as cancellable. Add a type here only after its worker checks at
# loop/step boundaries, otherwise the UI would show "Stopping..." forever.
CANCELLABLE_TASK_TYPES = frozenset({
    "sync_torbox",
    "auto_import_torbox",
    "scan_local",
    "retry_builtin_cloud",
    "naming_classification",
    "batch_enrich",
    "batch_enrich_film_adult",
    "gradual_reenrich",
    "batch_subtitle",
    "sync_ds_catalog",
    "sync_selected_keywords",
    "subtitle_quality_audit",
    "poster_audit",
    "promo_ads_scan",
    "news_refresh",
    "news_explore",
    "news_agent_ask",
    "news_agent_chat",
    "news_agent_watch_check",
    "news_taste_refresh",
    "news_source_refresh",
    "news_source_cleanup",
})

MAX_ACTIVE_TASKS = 4
MAX_RECENT_TASKS = 20
RESULT_TTL_SECONDS = 600
MAX_RESULT_BYTES = 200_000
_ACTIVE_STATUSES = frozenset({"queued", "running", "cancelling"})
_ESTIMATE_TASK_TYPES = frozenset({"sync_torbox", "auto_import_torbox", "batch_subtitle"})

# Canonical human-readable labels (NC-04). Route spawn labels, task records and
# the GUI's task buttons all read this catalog (or use task_label()) so the same
# job never appears under two different names or wrong brand casing.
TASK_LABELS: Dict[str, str] = {
    "sync_torbox": "Sync TorBox Cloud",
    "auto_import_torbox": "Auto-import TorBox downloads",
    "scan_local": "Scan local folders",
    "retry_builtin_cloud": "Retry cloud inspection",
    "naming_classification": "Reclassify pending",
    # Legacy alias label kept for compatibility with old callers/snapshots.
    "classify_pending": "Reclassify pending",
    "bulk_classification": "Bulk classify",
    "batch_enrich": "Enrich metadata",
    "batch_enrich_film_adult": "Enrich film-adult",
    "gradual_reenrich": "Re-enrich gradually",
    "batch_subtitle": "Search subtitles",
    "sync_ds_catalog": "Sync DrunkenSlug catalog",
    "sync_selected_keywords": "Sync Selected keywords",
    "subtitle_quality_audit": "Subtitle quality audit",
    "poster_audit": "Poster audit",
    "promo_ads_scan": "Promo/ad scan",
    "create_playlist": "Create playlist",
    "append_playlist": "Add to playlist",
    "library_maintenance": "Library maintenance",
    "news_refresh": "News refresh",
    "news_explore": "News topic explore",
    "news_agent_chat": "News AI chat",
    "news_agent_ask": "News AI Curator",
    "news_agent_watch_check": "News watch check",
    "news_watch_check": "News watch check",
    "news_taste_refresh": "News taste refresh",
    "news_source_refresh": "News source refresh",
    "news_source_cleanup": "News source cleanup",
}


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def canonical_task_type(task_type: str) -> str:
    """Normalize legacy task-type aliases to the canonical task type."""
    key = str(task_type or "").strip()
    return TASK_TYPE_ALIASES.get(key, key)


def task_label(task_type: str) -> str:
    """Canonical label for a task type, with a brand-safe fallback."""
    key = canonical_task_type(task_type)
    if key in TASK_LABELS:
        return TASK_LABELS[key]
    label = key.replace("_", " ").strip().title()
    return label.replace("Torbox", "TorBox") or "Background task"


def _label_for(task_type: str) -> str:
    return task_label(task_type)


def _limit_result(result: Any) -> Any:
    """Keep a task result JSON-safe and bounded so status polling stays small."""
    if result is None:
        return None
    try:
        encoded = json.dumps(result, ensure_ascii=False, default=str)
    except Exception:
        return {"truncated": True, "message": "Task result could not be serialised."}
    if len(encoded.encode("utf-8")) <= MAX_RESULT_BYTES:
        try:
            return json.loads(encoded)
        except Exception:
            return {"truncated": True, "message": "Task result could not be serialised."}
    return {"truncated": True, "message": "Task result exceeded the display limit."}


def _blank_task() -> TaskDict:
    now = monotonic()
    return {
        "task_id": "",
        "task_type": "idle",
        "label": "",
        "cancellable": False,
        "status": "idle",
        "cancel_requested": False,
        "current": 0,
        "total": 0,
        "stage": "",
        "message": "Ready",
        "logs": [],
        "builtin_progress": None,
        "result": None,
        "error": "",
        "created_at": "",
        "started_at": "",
        "updated_at": "",
        "finished_at": None,
        "_started_mono": now,
        "_updated_mono": now,
        "_stage_started_mono": now,
        "_last_progress_mono": now,
        "_finished_mono": None,
        "_result_mono": None,
    }


class BackgroundTaskManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._active: Dict[str, TaskDict] = {}
        self._history: List[TaskDict] = []
        self._thread = threading.local()
        self._seq = 0
        # Legacy compatibility: workers called directly in tests (without
        # ``start``) still write progress here. It is never reported as running.
        self._compat = _blank_task()

    # ------------------------------------------------------------------ compat
    @property
    def running(self) -> bool:
        with self._lock:
            return bool(self._active)

    @property
    def task_type(self) -> str:
        task = self._primary()
        return str(task.get("task_type") or "idle") if task else "idle"

    @property
    def message(self) -> str:
        task = self._primary()
        return str(task.get("message") or "Ready") if task else "Ready"

    @property
    def current(self) -> int:
        task = self._primary()
        return int(task.get("current") or 0) if task else 0

    @property
    def total(self) -> int:
        task = self._primary()
        return int(task.get("total") or 0) if task else 0

    @property
    def stage(self) -> str:
        task = self._primary()
        return str(task.get("stage") or "") if task else ""

    @property
    def logs(self) -> List[str]:
        task = self._primary()
        return list(task.get("logs") or []) if task else []

    @property
    def builtin_progress(self) -> Optional[Dict[str, Any]]:
        task = self._primary()
        return _copy_progress(task.get("builtin_progress")) if task else None

    # ------------------------------------------------------------------ lookup
    def _find_history(self, task_id: str) -> Optional[TaskDict]:
        return next((task for task in self._history if task.get("task_id") == task_id), None)

    def _find_task(self, task_id: str) -> Optional[TaskDict]:
        return self._active.get(task_id) or self._find_history(task_id)

    def _primary_active(self) -> Optional[TaskDict]:
        if not self._active:
            return None
        return max(self._active.values(), key=lambda task: task.get("_started_mono") or 0.0)

    def _primary(self) -> Optional[TaskDict]:
        active = self._primary_active()
        if active is not None:
            return active
        candidates = [task for task in (self._history[0] if self._history else None, self._compat) if task]
        if not candidates:
            return None
        return max(candidates, key=lambda task: float(task.get("_updated_mono") or 0.0))
    def _bound_task(self, active_only: bool = False) -> Optional[TaskDict]:
        task_id = getattr(self._thread, "task_id", None)
        if not task_id:
            return None
        task = self._find_task(task_id)
        if task is None:
            return None
        if active_only and task.get("status") not in _ACTIVE_STATUSES:
            return self._primary_active()
        return task

    def _target(self, task_id: Optional[str] = None, *, active_only: bool = False) -> Optional[TaskDict]:
        if task_id:
            task = self._find_task(str(task_id))
            if task and active_only and task.get("status") not in _ACTIVE_STATUSES:
                return None
            return task
        task = self._bound_task(active_only=active_only)
        if task is not None:
            return task
        if active_only:
            return self._primary_active()
        return self._primary()

    def _write_target(self) -> TaskDict:
        """Pick the record a legacy ``update``/``finish`` call should mutate.

        A bound or currently running task wins; otherwise progress goes to the
        compatibility record so workers invoked directly (tests, tools) do not
        corrupt a finished task in the history.
        """
        task = self._bound_task(active_only=True) or self._primary_active()
        return task if task is not None else self._compat

    def _clear_thread_binding(self, task_id: str) -> None:
        if getattr(self._thread, "task_id", None) == task_id:
            self._thread.task_id = None
        if getattr(self._thread, "pending_task_id", None) == task_id:
            self._thread.pending_task_id = None

    def _conflict(self, task_type: str) -> Optional[TaskDict]:
        task_type = canonical_task_type(task_type)
        if any(task.get("task_type") == task_type for task in self._active.values()):
            return next(task for task in self._active.values() if task.get("task_type") == task_type)
        if task_type not in LIGHT_TASK_TYPES:
            heavy = [task for task in self._active.values() if task.get("task_type") not in LIGHT_TASK_TYPES]
            if heavy:
                return max(heavy, key=lambda task: task.get("_started_mono") or 0.0)
        if len(self._active) >= MAX_ACTIVE_TASKS:
            return self._primary_active()
        return None

    # ------------------------------------------------------------------ worker binding
    def bind_thread(self, task_id: str) -> None:
        self._thread.task_id = str(task_id)

    def bound_task_id(self) -> Optional[str]:
        """Return the task bound to the calling thread, if any.

        Pool workers use this to bind their own thread to the task they serve,
        so cancellation checks and progress updates target that task instead of
        whichever task happens to be the globally newest active one.
        """
        task_id = getattr(self._thread, "task_id", None)
        return str(task_id) if task_id else None

    def unbind_thread(self, task_id: Optional[str] = None) -> None:
        current = getattr(self._thread, "task_id", None)
        if task_id is None or current == str(task_id):
            self._thread.task_id = None

    def consume_pending_task_id(self) -> Optional[str]:
        """Transfer the task created by ``start()`` to the next ``spawn()``."""
        task_id = getattr(self._thread, "pending_task_id", None)
        self._thread.pending_task_id = None
        return task_id

    # ------------------------------------------------------------------ lifecycle
    def start(
        self,
        task_type: str,
        message: str,
        total: int = 0,
        *,
        label: str = "",
        cancellable: Optional[bool] = None,
    ) -> bool:
        task_type = canonical_task_type(task_type) or "task"
        with self._lock:
            conflict = self._conflict(task_type)
            if conflict is not None:
                return False
            self._seq += 1
            now = monotonic()
            task_id = f"task-{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}"
            task: TaskDict = {
                "task_id": task_id,
                "task_type": task_type,
                "label": str(label or _label_for(task_type)),
                "cancellable": (
                    bool(task_type in CANCELLABLE_TASK_TYPES)
                    if cancellable is None else bool(cancellable)
                ),
                "status": "running",
                "cancel_requested": False,
                "current": 0,
                "total": max(0, int(total or 0)),
                "stage": "",
                "message": str(message or ""),
                "logs": [f"[{datetime.now().strftime('%H:%M:%S')}] {message}"],
                "builtin_progress": None,
                "result": None,
                "error": "",
                "created_at": _now_iso(),
                "started_at": _now_iso(),
                "updated_at": _now_iso(),
                "finished_at": None,
                "_started_mono": now,
                "_updated_mono": now,
                "_stage_started_mono": now,
                "_last_progress_mono": now,
                "_finished_mono": None,
                "_result_mono": None,
            }
            self._active[task_id] = task
            self._thread.task_id = task_id
            self._thread.pending_task_id = task_id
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
            task = self._write_target()
            now = monotonic()
            if stage is not None and stage != task.get("stage"):
                task["stage"] = str(stage)
                task["current"] = task["total"] = 0
                task["_stage_started_mono"] = task["_last_progress_mono"] = now
                _append_log(task, str(stage))
            if current is not None:
                value = int(current)
                if value > int(task.get("current") or 0):
                    task["_last_progress_mono"] = now
                elif value < int(task.get("current") or 0):
                    task["_stage_started_mono"] = task["_last_progress_mono"] = now
                task["current"] = value
            if total is not None:
                task["total"] = max(0, int(total))
            if message is not None:
                task["message"] = str(message)
            if log_line:
                _append_log(task, str(log_line))
            task["_updated_mono"] = now
            task["updated_at"] = _now_iso()

    def finish(self, message: str) -> None:
        with self._lock:
            task = self._write_target()
            if task.get("status") not in _ACTIVE_STATUSES:
                # Legacy compatibility for workers called without ``start``:
                # record the message without pretending a task was running.
                task["message"] = str(message)
                task["_updated_mono"] = monotonic()
                task["updated_at"] = _now_iso()
                _append_log(task, str(message))
                return
            status = "cancelled" if task.get("cancel_requested") else "completed"
            self._finalize(task, status, str(message))

    def fail(self, message: str) -> None:
        """Finish the running task with status ``failed`` and an error message.

        Workers that catch their own exception call this so the Task Monitor
        shows a failed job instead of a successful one. Direct calls without a
        started task only record the message on the compatibility record.
        """
        with self._lock:
            task_id = getattr(self._thread, "task_id", None)
            task = self._active.get(str(task_id)) if task_id else None
            if task is None:
                task = self._primary_active()
            if task is None:
                compat = self._compat
                compat["message"] = str(message)
                compat["error"] = str(message)
                compat["_updated_mono"] = monotonic()
                compat["updated_at"] = _now_iso()
                _append_log(compat, str(message))
                return
            task["error"] = str(message or "Task failed.")
            self._finalize(task, "failed", str(message or "Task failed."))

    def complete_if_active(self, task_id: str, message: Optional[str] = None) -> None:
        with self._lock:
            task = self._active.get(str(task_id))
            if task is None:
                return
            if task.get("cancel_requested"):
                self._finalize(task, "cancelled", message or "Cancelled by user.")
            else:
                self._finalize(task, "completed", message or str(task.get("message") or "Task completed."))

    def mark_failed(self, task_id: str, message: str) -> None:
        with self._lock:
            task = self._active.get(str(task_id))
            if task is None:
                return
            task["error"] = str(message or "Task failed.")
            self._finalize(task, "failed", str(message or "Task failed."))

    def mark_cancelled(self, task_id: str, message: str = "") -> None:
        with self._lock:
            task = self._active.get(str(task_id))
            if task is None:
                return
            task["cancel_requested"] = True
            self._finalize(task, "cancelled", message or "Cancelled by user. Saved changes were kept.")

    def set_result(self, result: Any, task_id: Optional[str] = None) -> None:
        with self._lock:
            task = self._target(task_id)
            if task is None:
                return
            task["result"] = _limit_result(result)
            task["_result_mono"] = monotonic()

    def _finalize(self, task: TaskDict, status: str, message: str) -> None:
        now = monotonic()
        task["status"] = status
        task["message"] = str(message)
        task["updated_at"] = _now_iso()
        task["finished_at"] = task["updated_at"]
        task["_updated_mono"] = now
        task["_finished_mono"] = now
        task["builtin_progress"] = _copy_progress(task.get("builtin_progress"))
        _append_log(task, str(message))
        task_id = str(task.get("task_id") or "")
        self._active.pop(task_id, None)
        self._history.insert(0, task)
        del self._history[MAX_RECENT_TASKS:]
        self._clear_thread_binding(task_id)

    # ------------------------------------------------------------------ cancel
    def request_cancel(self, task_id: Optional[str] = None) -> bool:
        with self._lock:
            task = self._target(task_id, active_only=True)
            if task is None or task.get("status") not in ("queued", "running"):
                return False
            if not task.get("cancellable"):
                return False
            if not task.get("cancel_requested"):
                task["cancel_requested"] = True
                task["status"] = "cancelling"
                task["message"] = "Stopping background task; waiting for active step..."
                task["updated_at"] = _now_iso()
                task["_updated_mono"] = monotonic()
                _append_log(task, task["message"])
            return True

    def cancellation_requested(self, task_id: Optional[str] = None) -> bool:
        with self._lock:
            task = self._target(task_id, active_only=True)
            return bool(task and task.get("cancel_requested"))

    def raise_if_cancelled(self, task_id: Optional[str] = None) -> None:
        if self.cancellation_requested(task_id):
            raise TaskCancelled("Task cancelled by user.")

    # ------------------------------------------------------------------ progress detail
    def begin_builtin_progress(self, total: int, totals: Optional[Dict[str, int]] = None) -> None:
        with self._lock:
            task = self._write_target()
            task["builtin_progress"] = {
                key: {
                    "total": max(0, int((totals or {}).get(key, total))),
                    "checked": 0,
                    "found": 0,
                    "not_found": 0,
                    "failed": 0,
                }
                for key in ("cover", "metadata", "subtitles")
            }

    def record_builtin_inspection(self, result: Dict[str, Any], categories=None) -> None:
        skipped_unchanged = bool(result.get("skipped_unchanged"))
        probe_ok = result.get("status") == "complete"
        nfos = result.get("metadata_sidecars") or []
        nfo_failed = any(row.get("status") != "complete" for row in nfos)
        found = {
            "cover": bool(result.get("artwork")),
            "metadata": bool(result.get("metadata")) or any(
                row.get("status") == "complete" and bool(row.get("metadata")) for row in nfos
            ),
            "subtitles": bool(result.get("subtitles")),
        }
        with self._lock:
            task = self._write_target()
            progress = task.get("builtin_progress")
            if not progress:
                return
            for key, item in progress.items():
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

    # ------------------------------------------------------------------ reporting
    def _public_task(self, task: TaskDict) -> Dict[str, Any]:
        now = monotonic()
        status = str(task.get("status") or "idle")
        active = status in _ACTIVE_STATUSES
        finished = task.get("_finished_mono")
        started = float(task.get("_started_mono") or 0.0)
        elapsed = int((now if active else (finished or now)) - started) if started else 0
        idle = int(now - float(task.get("_updated_mono") or now)) if active else 0
        remaining = None
        stage = str(task.get("stage") or "")
        if not stage and active and task.get("task_type") == "batch_subtitle":
            stage = "Searching subtitles"
        if (active and task.get("task_type") in _ESTIMATE_TASK_TYPES and stage
                and int(task.get("total") or 0) > int(task.get("current") or 0) >= 5):
            phase_seconds = now - float(task.get("_stage_started_mono") or now)
            if phase_seconds >= 10 and now - float(task.get("_last_progress_mono") or now) < 30:
                current = int(task.get("current") or 0)
                remaining = int((int(task.get("total") or 0) - current) * phase_seconds / current)
        result = task.get("result")
        result_at = task.get("_result_mono")
        if result_at is not None and now - float(result_at) > RESULT_TTL_SECONDS:
            result = None
        return {
            "task_id": task.get("task_id") or "",
            "task_type": task.get("task_type") or "idle",
            "label": task.get("label") or "",
            "cancellable": bool(task.get("cancellable")),
            "status": status,
            "cancel_requested": bool(task.get("cancel_requested")),
            "running": active,
            "current": int(task.get("current") or 0),
            "total": int(task.get("total") or 0),
            "stage": stage,
            "message": task.get("message") or "",
            "logs": list(task.get("logs") or []),
            "builtin_progress": _copy_progress(task.get("builtin_progress")),
            "result": result,
            "error": task.get("error") or "",
            "created_at": task.get("created_at") or "",
            "started_at": task.get("started_at") or "",
            "updated_at": task.get("updated_at") or "",
            "finished_at": task.get("finished_at"),
            "elapsed_seconds": elapsed,
            "idle_seconds": idle,
            "stage_remaining_seconds": remaining,
        }

    def status(self) -> Dict[str, Any]:
        with self._lock:
            primary = self._primary() or self._compat
            payload = self._public_task(primary)
            payload["cloud_sync_options"] = True
            payload["tasks"] = [self._public_task(task) for task in self._sorted_active()]
            payload["recent"] = [self._public_task(task) for task in self._history]
            payload["running"] = bool(self._active)
            return payload

    def _sorted_active(self) -> List[TaskDict]:
        return sorted(
            self._active.values(),
            key=lambda task: task.get("_started_mono") or 0.0,
            reverse=True,
        )

    def active_tasks(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [self._public_task(task) for task in self._sorted_active()]

    def recent_tasks(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [self._public_task(task) for task in self._history]

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            task = self._find_task(str(task_id))
            return self._public_task(task) if task else None

    def active_conflict(self, task_type: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            task = self._conflict(canonical_task_type(task_type))
            return self._public_task(task) if task else None

    def has_active_heavy(self) -> bool:
        with self._lock:
            return any(task.get("task_type") not in LIGHT_TASK_TYPES for task in self._active.values())


def _append_log(task: TaskDict, line: str) -> None:
    logs = task.setdefault("logs", [])
    logs.append(f"[{datetime.now().strftime('%H:%M:%S')}] {line}")
    if len(logs) > 80:
        del logs[:-80]


def _copy_progress(progress: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if progress is None:
        return None
    return {key: dict(value) for key, value in progress.items()}


TASK_MGR = BackgroundTaskManager()
