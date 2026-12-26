"""Shared helpers for tests that start background tasks through route handlers."""

from __future__ import annotations

import time


def wait_task_result(client, response, *, timeout: float = 10.0):
    """Poll a started task until it finishes and return its result (or final task)."""
    data = response.get_json() or {}
    task = data.get("task") or {}
    task_id = task.get("task_id")
    if not task_id:
        return data
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        detail = client.get(f"/api/tasks/{task_id}").get_json() or {}
        current = detail.get("task") or {}
        status = str(current.get("status") or "")
        if not current.get("running") and status not in ("queued", "running", "cancelling"):
            result = current.get("result")
            return result if result is not None else current
        time.sleep(0.02)
    raise AssertionError(f"Task {task_id} did not finish within {timeout}s")
