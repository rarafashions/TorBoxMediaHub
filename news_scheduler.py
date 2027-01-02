"""Daily first-use News refresh coordination.

One automatic refresh attempt is allowed per local calendar day. The marker is
stored in the existing Smart News metadata table, so the rule survives app
restarts without adding schema. Manual refresh remains available.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

import job_registry
import smart_news_db as smart_db
import smart_news_service as news_svc
from task_state import TASK_MGR, TaskCancelled, task_label

LOGGER = logging.getLogger("app")

NEWS_CATEGORIES = ("general", "adult")
DAILY_REFRESH_META_KEY = "news_daily_refresh_state"

_LOCK = threading.RLock()


def news_scheduler_enabled() -> bool:
    """Daily automatic refresh is off in tests and when explicitly disabled."""
    raw = str(os.environ.get("TBH_NEWS_SCHEDULER", "1")).strip().lower()
    if raw in ("0", "false", "off", "no"):
        return False
    if "pytest" in sys.modules:
        return False
    return True


def _local_date(now: Optional[datetime] = None) -> str:
    return (now or datetime.now()).date().isoformat()


def _empty_state(local_date: str) -> Dict[str, Any]:
    return {
        "local_date": local_date,
        "completed_categories": [],
        "automatic_attempted": False,
        "automatic_status": "",
        "automatic_attempted_at": "",
        "automatic_finished_at": "",
        "last_manual_status": "",
        "last_manual_at": "",
    }


def _read_state(now: Optional[datetime] = None) -> Dict[str, Any]:
    today = _local_date(now)
    try:
        raw = smart_db.get_meta(DAILY_REFRESH_META_KEY, "")
        stored = json.loads(raw) if raw else None
    except (TypeError, ValueError, json.JSONDecodeError):
        LOGGER.warning("Stored daily News refresh state is invalid; treating it as empty.")
        stored = None
    if not isinstance(stored, dict) or stored.get("local_date") != today:
        return _empty_state(today)
    state = _empty_state(today)
    state.update(stored)
    state["completed_categories"] = [
        category for category in state.get("completed_categories", [])
        if category in NEWS_CATEGORIES
    ]
    return state


def _write_state(state: Dict[str, Any]) -> None:
    smart_db.set_meta(DAILY_REFRESH_META_KEY, json.dumps(state, ensure_ascii=False))


def daily_refresh_status(now: Optional[datetime] = None) -> Dict[str, Any]:
    """Return the current local-day state without starting a task."""
    if not news_scheduler_enabled():
        return {
            "available": True,
            "local_date": _local_date(now),
            "due": False,
            "categories_due": [],
            "completed_categories": [],
            "automatic_attempted": False,
            "status": "disabled",
            "message": "Automatic News refresh is disabled. Manual Refresh remains available.",
        }
    try:
        state = _read_state(now)
    except Exception:
        LOGGER.warning("Could not inspect daily News refresh state.", exc_info=True)
        return {
            "available": False,
            "local_date": _local_date(now),
            "due": False,
            "categories_due": [],
            "status": "state_unavailable",
            "message": "Automatic refresh status is unavailable. Manual Refresh remains available.",
        }
    completed = set(state["completed_categories"])
    categories_due = [category for category in NEWS_CATEGORIES if category not in completed]
    attempted = bool(state.get("automatic_attempted"))
    due = bool(categories_due) and not attempted
    status = str(state.get("automatic_status") or "")
    if not categories_due and state.get("last_manual_status") in ("completed", "partial"):
        status = "recovered_by_manual" if attempted and status in ("failed", "cancelled", "blocked") else "satisfied_by_manual"
    message = ""
    if status == "recovered_by_manual":
        message = "The automatic refresh did not complete, but a manual refresh completed today's News check."
    elif attempted and status in ("failed", "cancelled", "blocked"):
        message = "Automatic News refresh did not complete today. Use Manual Refresh to retry."
    return {
        "available": True,
        "local_date": state["local_date"],
        "due": due,
        "categories_due": categories_due,
        "completed_categories": list(state["completed_categories"]),
        "automatic_attempted": attempted,
        "status": status or ("due" if due else "up_to_date"),
        "attempted_at": state.get("automatic_attempted_at") or "",
        "finished_at": state.get("automatic_finished_at") or "",
        "message": message,
    }


def _categories_for(category: str) -> List[str]:
    clean = str(category or "all").strip().lower()
    return list(NEWS_CATEGORIES) if clean == "all" else [clean] if clean in NEWS_CATEGORIES else []


def _record_refresh_result(
    category: str,
    result: Optional[Dict[str, Any]],
    trigger: str,
    now: Optional[datetime] = None,
) -> None:
    try:
        with _LOCK:
            clock = now or datetime.now()
            state = _read_state(clock)
            payload = result or {}
            status = str(payload.get("status") or ("completed" if payload.get("ok") else "failed")).lower()
            ok = bool(payload.get("ok")) and status in ("completed", "partial")
            now_text = clock.isoformat(timespec="seconds")
            if ok:
                completed = set(state["completed_categories"])
                completed.update(_categories_for(category))
                state["completed_categories"] = [
                    value for value in NEWS_CATEGORIES if value in completed
                ]
            if trigger == "automatic":
                state["automatic_attempted"] = True
                state["automatic_status"] = status if ok else ("cancelled" if status == "cancelled" else "failed")
                state["automatic_finished_at"] = now_text
            else:
                state["last_manual_status"] = status if ok else ("cancelled" if status == "cancelled" else "failed")
                state["last_manual_at"] = now_text
            _write_state(state)
    except Exception:
        LOGGER.warning("Could not persist daily News refresh outcome.", exc_info=True)


def record_manual_refresh_result(
    category: str,
    result: Optional[Dict[str, Any]],
    now: Optional[datetime] = None,
) -> None:
    """Record manual success so covered categories are not refreshed automatically again today."""
    _record_refresh_result(category, result, "manual", now)


def _start_refresh_task(category: str, *, trigger: str) -> Optional[str]:
    label = "News scheduled refresh" if trigger == "automatic" else task_label("news_refresh")
    if not TASK_MGR.start(
        "news_refresh",
        f"Starting News refresh ({category})...",
        label=label,
    ):
        return None
    task = next(
        (item for item in TASK_MGR.active_tasks() if item.get("task_type") == "news_refresh"),
        None,
    )
    task_id = (task or {}).get("task_id")

    def worker():
        try:
            result = news_svc.refresh_news_feed(category)
        except TaskCancelled:
            _record_refresh_result(category, {"ok": False, "status": "cancelled"}, trigger)
            raise
        except Exception:
            _record_refresh_result(category, {"ok": False, "status": "failed"}, trigger)
            raise
        _record_refresh_result(category, result, trigger)
        return result

    try:
        job_registry.spawn("news_refresh", worker, label=label)
    except Exception:
        _record_refresh_result(category, {"ok": False, "status": "failed"}, trigger)
        TASK_MGR.fail("Failed to start News refresh.")
        raise
    return task_id


def maybe_start_daily_refresh(now: Optional[datetime] = None) -> Dict[str, Any]:
    """Start at most one automatic task today, covering categories not refreshed manually."""
    if not news_scheduler_enabled():
        return {"ok": True, "started": False, "disabled": True, "categories": [], "task_id": None}

    with _LOCK:
        clock = now or datetime.now()
        state = _read_state(clock)
        completed = set(state["completed_categories"])
        categories = [category for category in NEWS_CATEGORIES if category not in completed]
        if not categories or state.get("automatic_attempted"):
            return {
                "ok": True,
                "started": False,
                "categories": categories,
                "task_id": None,
                "daily_refresh": daily_refresh_status(clock),
            }
        conflict = TASK_MGR.active_conflict("news_refresh")
        if conflict:
            return {
                "ok": False,
                "started": False,
                "conflict": True,
                "active_task": conflict,
                "categories": categories,
                "task_id": None,
            }

        category = "all" if len(categories) == len(NEWS_CATEGORIES) else categories[0]
        state["automatic_attempted"] = True
        state["automatic_status"] = "starting"
        state["automatic_attempted_at"] = clock.isoformat(timespec="seconds")
        state["automatic_finished_at"] = ""
        _write_state(state)
        try:
            task_id = _start_refresh_task(category, trigger="automatic")
        except Exception:
            return {
                "ok": False,
                "started": False,
                "categories": categories,
                "task_id": None,
                "daily_refresh": daily_refresh_status(clock),
            }
        if not task_id:
            state["automatic_status"] = "blocked"
            state["automatic_finished_at"] = clock.isoformat(timespec="seconds")
            _write_state(state)
            return {
                "ok": False,
                "started": False,
                "conflict": True,
                "active_task": TASK_MGR.active_conflict("news_refresh") or TASK_MGR.status(),
                "categories": categories,
                "task_id": None,
            }
        return {"ok": True, "started": True, "categories": categories, "task_id": task_id}


def run_news_scheduler_tick(
    categories: List[str] | tuple[str, ...] = NEWS_CATEGORIES,
) -> Dict[str, Any]:
    """Compatibility wrapper for callers/tests; no periodic poll is scheduled."""
    requested = {category for category in categories if category in NEWS_CATEGORIES}
    status = daily_refresh_status()
    due = [category for category in status.get("categories_due", []) if category in requested]
    if not due:
        return {"ok": True, "started": False, "categories": [], "task_id": None}
    return maybe_start_daily_refresh()


def run_startup_prune() -> Dict[str, int]:
    """Prune stale Smart App rows once at server startup."""
    try:
        return smart_db.prune_smart_data()
    except Exception:
        LOGGER.warning("Smart App startup pruning failed.", exc_info=True)
        return {}


def start_news_scheduler(interval_seconds: Optional[float] = None) -> bool:
    """Check once at startup; News access performs the next local-day check."""
    del interval_seconds  # Retained for source compatibility; no periodic loop remains.
    if not news_scheduler_enabled():
        return False
    try:
        maybe_start_daily_refresh()
        return True
    except Exception:
        LOGGER.warning("Daily News startup refresh check failed.", exc_info=True)
        return False


def stop_news_scheduler() -> None:
    """Compatibility no-op: daily refresh coordination owns no scheduler thread."""
    return None
