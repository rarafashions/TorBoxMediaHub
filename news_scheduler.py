"""Lightweight background scheduler for stale Smart News feeds.

The HTTP feed endpoints are read-only. When a category has never synced or its
last sync is older than six hours, this daemon starts a ``news_refresh`` task
(the same one the manual Refresh button uses), so concurrent manual/scheduled
refreshes dedupe through the task registry.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
from typing import Any, Dict, List, Optional

import job_registry
import smart_news_db as smart_db
import smart_news_service as news_svc
from task_state import TASK_MGR, task_label

LOGGER = logging.getLogger("app")

NEWS_SCHEDULER_INTERVAL_SECONDS = 15 * 60
NEWS_CATEGORIES = ("general", "adult")

_LOCK = threading.Lock()
_STOP = threading.Event()
_THREAD: Optional[threading.Thread] = None


def news_scheduler_enabled() -> bool:
    """Scheduler runs by default in the server, but is off in tests and when disabled."""
    raw = str(os.environ.get("TBH_NEWS_SCHEDULER", "1")).strip().lower()
    if raw in ("0", "false", "off", "no"):
        return False
    if "pytest" in sys.modules:
        return False
    return True


def _stale_categories(categories: List[str] | tuple[str, ...]) -> List[str]:
    stale: List[str] = []
    for cat in categories:
        try:
            feed = smart_db.get_news_feed(cat)
            if news_svc.news_needs_refresh(feed.get("last_sync")):
                stale.append(cat)
        except Exception:
            LOGGER.warning("News scheduler could not inspect %s feed", cat, exc_info=True)
    return stale


def _start_refresh_task(category: str, *, scheduler: bool = True) -> Optional[str]:
    label = "News scheduled refresh" if scheduler else task_label("news_refresh")
    if not TASK_MGR.start(
        "news_refresh",
        f"Starting News refresh ({category})...",
        label=label,
    ):
        return None

    def worker():
        return news_svc.refresh_news_feed(category)

    try:
        job_registry.spawn("news_refresh", worker, label=label)
    except Exception:
        TASK_MGR.finish("Failed to start News refresh.")
        raise
    task = next(
        (item for item in TASK_MGR.active_tasks() if item.get("task_type") == "news_refresh"),
        None,
    )
    return (task or {}).get("task_id")


def run_news_scheduler_tick(
    categories: List[str] | tuple[str, ...] = NEWS_CATEGORIES,
) -> Dict[str, Any]:
    """Start one refresh task when any category is stale. Safe to call repeatedly."""
    with _LOCK:
        stale = _stale_categories(categories)
        if not stale:
            return {"ok": True, "started": False, "categories": [], "task_id": None}
        category = "all" if len(stale) > 1 else stale[0]
        # The task registry enforces one ``news_refresh`` at a time; a manual
        # refresh already running simply wins this tick.
        task_id = _start_refresh_task(category)
        return {
            "ok": True,
            "started": bool(task_id),
            "categories": stale,
            "task_id": task_id,
        }


def run_startup_prune() -> Dict[str, int]:
    """Prune stale Smart App rows once at server startup."""
    try:
        return smart_db.prune_smart_data()
    except Exception:
        LOGGER.warning("Smart App startup pruning failed.", exc_info=True)
        return {}


def _loop(interval_seconds: float) -> None:
    while not _STOP.is_set():
        if _STOP.wait(interval_seconds):
            break
        try:
            run_news_scheduler_tick()
        except Exception:
            LOGGER.warning("News scheduler tick failed", exc_info=True)


def start_news_scheduler(interval_seconds: Optional[float] = None) -> bool:
    """Start the daemon thread once; returns False when disabled or already running."""
    global _THREAD
    if not news_scheduler_enabled():
        return False
    with _LOCK:
        if _THREAD is not None and _THREAD.is_alive():
            return False
        interval = float(interval_seconds or NEWS_SCHEDULER_INTERVAL_SECONDS)
        _STOP.clear()
        _THREAD = threading.Thread(
            target=_loop,
            args=(interval,),
            name="news-scheduler",
            daemon=True,
        )
        _THREAD.start()
    return True


def stop_news_scheduler() -> None:
    _STOP.set()
    thread = _THREAD
    if thread is not None and thread.is_alive() and thread is not threading.current_thread():
        thread.join(timeout=2.0)
