"""Cached telemetry snapshot for the task status endpoint."""

import threading
import time
from typing import Any, Dict

import database_manager as db




_TASK_STATS_TTL_SECONDS = 3.0


_task_stats_cache: Dict[str, Any] = {}


_task_stats_lock = threading.Lock()


def _task_telemetry_stats() -> Dict[str, Any]:
    """Telemetry counters for the progress banner.

    The banner polls every 1.2 s and get_telemetry_stats() costs ~6.5 ms because it
    opens a fresh SQLite connection per call. A short cache removes most of that.
    Scope is this endpoint only: write endpoints still compute their own stats, so
    their responses never go stale.
    """
    now = time.monotonic()
    with _task_stats_lock:
        cached = _task_stats_cache.get("value")
        if cached and now - cached[0] < _TASK_STATS_TTL_SECONDS:
            return cached[1]
    stats = db.get_telemetry_stats()
    with _task_stats_lock:
        _task_stats_cache["value"] = (now, stats)
    return stats
