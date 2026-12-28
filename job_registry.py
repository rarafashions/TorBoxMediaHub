"""Named registry for TMH background jobs (Fase 11.10).

Every long-running worker (sync, scan, enrich, subtitle batch, playlist,
download queue) used to be a bare daemon thread: invisible while it ran and
abandoned mid-write when the process stopped. This registry makes those jobs
nameable, inspectable through the task status payload, and joinable at exit
with a bounded budget so a slow provider cannot hang shutdown forever.

The registry is deliberately tiny: a lock, a dict of jobs, and no opinion about
what a job does. It never raises; a broken job name must not break a route.
"""

from __future__ import annotations

import atexit
import logging
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from task_state import TASK_MGR, TaskCancelled

LOGGER = logging.getLogger(__name__)

_LOCK = threading.RLock()
_JOBS: Dict[str, Dict[str, Any]] = {}
# Finished jobs stay visible for a while so the UI can show "done 12s ago",
# but the table must not grow without bound in a long-running server.
_FINISHED_TTL_SECONDS = 300
_MAX_FINISHED = 24


def _now() -> float:
    return time.time()


def _prune_locked() -> None:
    now = _now()
    finished = [
        (name, entry)
        for name, entry in _JOBS.items()
        if entry.get("finished_at") and now - float(entry["finished_at"]) > _FINISHED_TTL_SECONDS
    ]
    for name, _entry in finished:
        _JOBS.pop(name, None)
    keep = [
        (name, entry)
        for name, entry in _JOBS.items()
        if entry.get("finished_at")
    ]
    if len(keep) > _MAX_FINISHED:
        keep.sort(key=lambda item: float(item[1].get("finished_at") or 0))
        for name, _entry in keep[: len(keep) - _MAX_FINISHED]:
            _JOBS.pop(name, None)


def _wrap(name: str, target: Callable[..., Any], task_id: Optional[str] = None) -> Callable[..., Any]:
    def runner(*args: Any, **kwargs: Any) -> None:
        if task_id:
            TASK_MGR.bind_thread(task_id)
        error = ""
        try:
            result = target(*args, **kwargs)
            if task_id:
                TASK_MGR.set_result(result, task_id)
                TASK_MGR.complete_if_active(task_id)
        except TaskCancelled:
            error = "TaskCancelled"
            if task_id:
                TASK_MGR.mark_cancelled(task_id)
        except BaseException as exc:  # keep the thread's failure visible
            error = f"{type(exc).__name__}: {exc}"
            LOGGER.warning("Background job %s failed: %s", name, error, exc_info=True)
            if task_id:
                TASK_MGR.mark_failed(task_id, error)
        finally:
            if task_id:
                TASK_MGR.unbind_thread(task_id)
            with _LOCK:
                entry = _JOBS.get(name)
                if entry is not None and entry.get("thread") is threading.current_thread():
                    entry["finished_at"] = _now()
                    entry["error"] = error

    return runner


def register(name: str, thread: threading.Thread, label: str = "") -> threading.Thread:
    """Track an already-created thread under a stable name."""
    clean = str(name or "").strip() or f"job-{int(_now())}"
    with _LOCK:
        entry = _JOBS.get(clean)
        if entry is not None and entry.get("thread") is not None and entry["thread"].is_alive():
            LOGGER.warning("Job %s is still running; the new thread is tracked anyway", clean)
            clean = f"{clean}-{int(_now() * 1000) % 100000}"
        _JOBS[clean] = {
            "name": clean,
            "label": str(label or clean),
            "thread": thread,
            "started_at": _now(),
            "finished_at": None,
            "error": "",
        }
        _prune_locked()
    return thread


def spawn(
    name: str,
    target: Callable[..., Any],
    args: Tuple[Any, ...] = (),
    kwargs: Optional[Dict[str, Any]] = None,
    *,
    label: str = "",
    daemon: bool = True,
    task_id: Optional[str] = None,
) -> threading.Thread:
    """Start a named daemon thread and register it before it begins work."""
    bound_task_id = str(task_id) if task_id else TASK_MGR.consume_pending_task_id()
    try:
        thread = threading.Thread(
            target=_wrap(name, target, bound_task_id),
            args=tuple(args),
            kwargs=dict(kwargs or {}),
            daemon=daemon,
        )
    except BaseException as exc:
        if bound_task_id:
            TASK_MGR.mark_failed(
                bound_task_id,
                f"Background job could not be created: {type(exc).__name__}",
            )
        raise
    try:
        thread.name = name
    except (AttributeError, TypeError):
        pass
    register(name, thread, label or name)
    if bound_task_id:
        # Keep the task discoverable from the job entry until the worker exits.
        _JOBS[name]["task_id"] = bound_task_id
    try:
        thread.start()
    except BaseException as exc:
        # A failed start must not leave the task registry stuck in "running".
        if bound_task_id:
            TASK_MGR.mark_failed(
                bound_task_id,
                f"Background job could not start: {type(exc).__name__}",
            )
        with _LOCK:
            entry = _JOBS.get(name)
            if entry is not None and entry.get("thread") is thread:
                _JOBS.pop(name, None)
        raise
    return thread


def _entry_payload(entry: Dict[str, Any]) -> Dict[str, Any]:
    thread = entry.get("thread")
    is_alive = getattr(thread, "is_alive", None)
    try:
        alive = bool(callable(is_alive) and is_alive())
    except Exception:
        alive = False
    started = float(entry.get("started_at") or 0.0)
    finished = entry.get("finished_at")
    task_id = str(entry.get("task_id") or "")
    task = TASK_MGR.get_task(task_id) if task_id else None
    return {
        "name": entry.get("name") or "",
        "label": entry.get("label") or entry.get("name") or "",
        "running": alive,
        "seconds": int(max(0.0, (_now() if alive else float(finished or _now())) - started)) if started else 0,
        "error": str(entry.get("error") or ""),
        "task_id": task_id,
        "status": (task or {}).get("status") or ("running" if alive else "completed"),
        "cancellable": bool((task or {}).get("cancellable")),
        "cancel_requested": bool((task or {}).get("cancel_requested")),
    }


def active_jobs() -> List[Dict[str, Any]]:
    """Snapshot of every tracked job, newest first."""
    with _LOCK:
        _prune_locked()
        rows = [_entry_payload(entry) for entry in _JOBS.values()]
    rows.sort(key=lambda row: (not row["running"], -row["seconds"]))
    return rows


def job_summary() -> Dict[str, Any]:
    rows = active_jobs()
    return {
        "active": sum(1 for row in rows if row["running"]),
        "total": len(rows),
        "jobs": rows,
    }


def shutdown_budget(
    timeout: float = 5.0,
    *,
    names: Optional[Iterable[str]] = None,
    logger: Optional[logging.Logger] = None,
) -> Dict[str, List[str]]:
    """Join tracked jobs for at most ``timeout`` seconds in total.

    Joining one job after another would let ten jobs cost ten timeouts, so the
    loop shares a single deadline. Returns which jobs were reaped and which
    were still busy when the budget ran out.
    """
    log = logger or LOGGER
    wanted = set(names) if names is not None else None
    with _LOCK:
        targets = [
            (name, entry.get("thread"))
            for name, entry in _JOBS.items()
            if (wanted is None or name in wanted)
        ]
    reaped: List[str] = []
    lingering: List[str] = []
    deadline = time.monotonic() + max(0.0, float(timeout or 0.0))
    for name, thread in targets:
        if thread is None or not thread.is_alive():
            reaped.append(name)
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            lingering.append(name)
            continue
        thread.join(timeout=remaining)
        (reaped if not thread.is_alive() else lingering).append(name)
    if lingering:
        log.warning("Shutdown budget %.1fs elapsed; jobs still running: %s", timeout, ", ".join(lingering))
    return {"reaped": reaped, "lingering": lingering}


def _join_at_exit() -> None:
    try:
        result = shutdown_budget(5.0)
    except Exception:  # shutdown must never raise
        return
    if result.get("lingering"):
        LOGGER.warning("Leaving %d background job(s) to daemon exit", len(result["lingering"]))


atexit.register(_join_at_exit)
