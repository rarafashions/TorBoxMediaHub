"""Route handlers for the tasks surface."""

from flask import Blueprint, jsonify, request
from library_workers import (
    GRADUAL_REENRICH_DEFAULT_CHUNK,
    GRADUAL_REENRICH_DEFAULT_PAUSE,
    _batch_enrich_worker,
    _batch_subtitle_worker,
    _gradual_reenrich_worker,
    _naming_classification_worker,
    _poster_audit_worker,
    _scan_local_folders_worker,
)
from task_state import TASK_MGR, TaskCancelled, task_label
from torbox_sync import _sync_torbox_cloud_worker

import adult_ds_catalog
import adult_selected_catalog
import curated_films
import database_manager as db
import job_registry

bp = Blueprint("tasks", __name__)

MAX_BATCH_MEDIA_IDS = 1000


def _parse_batch_media_ids(payload):
    """Validate an optional media_ids list; ``(None, None)`` means a global task."""
    if not isinstance(payload, dict) or "media_ids" not in payload or payload.get("media_ids") is None:
        return None, None
    raw = payload.get("media_ids")
    if not isinstance(raw, list):
        return None, "media_ids must be a list of positive integers."
    if not raw:
        return None, "media_ids must not be empty."
    if len(raw) > MAX_BATCH_MEDIA_IDS:
        return None, f"media_ids is limited to {MAX_BATCH_MEDIA_IDS} items."
    cleaned = []
    seen = set()
    for value in raw:
        if isinstance(value, bool) or not isinstance(value, int):
            return None, "media_ids must contain only positive integers."
        media_id = value
        if media_id <= 0:
            return None, "media_ids must contain only positive integers."
        if media_id not in seen:
            seen.add(media_id)
            cleaned.append(media_id)
    return cleaned, None


def _validate_scoped_media_ids(payload):
    """Return ``(media_ids, ignored_ids, error, status)`` for a task request."""
    requested, error = _parse_batch_media_ids(payload)
    if error:
        return None, [], error, 400
    if requested is None:
        return None, [], None, None
    found_items = db.get_media_items_by_ids(requested)
    if not found_items:
        return None, [], "No media items were found for the supplied media_ids.", 404
    found_ids = [int(item["id"]) for item in found_items]
    found_set = set(found_ids)
    ignored = [media_id for media_id in requested if media_id not in found_set]
    return found_ids, ignored, None, None


# Backward-compatible import alias for callers that patched the old worker symbol.
_classify_pending_worker = _naming_classification_worker


def _task_snapshot():
    """One task payload for both the canonical and the legacy-compatible route."""
    task = TASK_MGR.status()
    return {
        "ok": True,
        "task": task,
        "tasks": task.get("tasks", []),
        "recent": task.get("recent", []),
        "jobs": job_registry.job_summary(),
        "stats": _task_telemetry_stats(),
    }


def _task_conflict(error: str):
    """Uniform ST-3 conflict: 409 always carries the active task snapshot."""
    return jsonify({
        "ok": False,
        "error": error,
        "active_task": TASK_MGR.status(),
    }), 409


def _spawn_or_fail(task_type, worker, args=(), kwargs=None):
    """Spawn a worker and mark the started task failed if launch explodes."""
    label = task_label(task_type)
    try:
        if kwargs:
            job_registry.spawn(task_type, worker, args, kwargs=kwargs, label=label)
        else:
            job_registry.spawn(task_type, worker, args, label=label)
    except Exception:
        TASK_MGR.fail(f"Failed to start {label.lower()}.")
        raise


@bp.route("/api/tasks/sync-torbox", methods=["POST"])
def api_task_sync_torbox():
    payload = request.get_json(silent=True) or {}
    if not TASK_MGR.start("sync_torbox", "Starting TorBox Cloud sync..."):
        active = TASK_MGR.status()
        return jsonify({
            "ok": False,
            "error": f"Sync not started: background task '{active.get('task_type')}' is still running.",
            "active_task": active,
        }), 409
    # Inventory always inspects supplied tracks. Provider enrichment is separate.
    check_subtitles = True
    _spawn_or_fail(
        "sync_torbox",
        _sync_torbox_cloud_worker,
        kwargs={
            "incremental_entries": None,
            "check_subtitles": check_subtitles,
            "preserve_missing": payload.get("preserve_missing") is True,
            "refresh_existing": payload.get("refresh_existing") is True,
        },
    )
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/tasks/retry-cloud-inspection", methods=["POST"])
def api_task_retry_cloud_inspection():
    from builtin_retry import retry_failed_cloud_inspections
    payload = request.get_json(silent=True) or {}
    if not TASK_MGR.start(
        "retry_builtin_cloud",
        "Starting cloud inspection retry...",
        label=task_label("retry_builtin_cloud"),
    ):
        return _task_conflict("Another background task is already running.")
    def worker(metadata_only=False):
        did_recover, got_metadata, result = retry_failed_cloud_inspections(
            metadata_only=metadata_only
        )
        return {
            "task": "retry_builtin_cloud",
            "recovered": bool(did_recover),
            "metadata": bool(got_metadata),
            "result": result if isinstance(result, dict) else {"status": str(result)},
        }

    _spawn_or_fail(
        "retry_builtin_cloud",
        worker,
        kwargs={"metadata_only": payload.get("metadata_only") is True},
    )
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/tasks/scan-local", methods=["POST"])
def api_task_scan_local():
    payload = request.get_json(silent=True) or {}
    if not TASK_MGR.start("scan_local", "Starting local folder scan..."):
        return _task_conflict("Another background task is already running.")
    _spawn_or_fail(
        "scan_local",
        _scan_local_folders_worker,
        kwargs={"preserve_missing": payload.get("preserve_missing") is True},
    )
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/tasks/naming-classification", methods=["POST"])
@bp.route("/api/tasks/classify-pending", methods=["POST"])
def api_task_naming_classification():
    """Canonical Naming & Classification task; legacy path stays an alias."""
    if not TASK_MGR.start(
        "naming_classification",
        "Starting naming and classification of pending media...",
    ):
        return _task_conflict("Another background task is already running.")
    _spawn_or_fail("naming_classification", _naming_classification_worker)
    return jsonify({"ok": True, "task": TASK_MGR.status()})


# Legacy endpoint function name kept for direct imports.
api_task_classify_pending = api_task_naming_classification


@bp.route("/api/tasks/cancel", methods=["POST"])
def api_task_cancel():
    """Legacy compatibility alias; prefer ``POST /api/tasks/<task_id>/cancel``."""
    payload = request.get_json(silent=True)
    task_id = payload.get("task_id") if isinstance(payload, dict) else None
    if not TASK_MGR.request_cancel(str(task_id) if task_id else None):
        return jsonify({"ok": False, "error": "The current background task cannot be cancelled."}), 409
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/tasks", methods=["GET"])
def api_tasks_list():
    """Canonical task snapshot: primary task, active list, history, jobs and stats."""
    return jsonify(_task_snapshot())


@bp.route("/api/tasks/<task_id>", methods=["GET"])
def api_task_detail(task_id: str):
    task = TASK_MGR.get_task(task_id)
    if not task:
        return jsonify({"ok": False, "error": "Task not found."}), 404
    return jsonify({"ok": True, "task": task})


@bp.route("/api/tasks/<task_id>/result", methods=["GET"])
def api_task_result(task_id: str):
    task = TASK_MGR.get_task(task_id)
    if not task:
        return jsonify({"ok": False, "error": "Task not found."}), 404
    if task.get("status") in ("queued", "running", "cancelling"):
        return jsonify({"ok": False, "error": "Task is still running.", "task": task}), 409
    return jsonify({"ok": True, "result": task.get("result"), "task": task})


@bp.route("/api/tasks/<task_id>/cancel", methods=["POST"])
def api_task_cancel_one(task_id: str):
    """Canonical cancellation endpoint for one task."""
    task = TASK_MGR.get_task(task_id)
    if not task:
        return jsonify({"ok": False, "error": "Task not found."}), 404
    if not task.get("running"):
        return jsonify({"ok": False, "error": "Task already finished.", "task": task}), 409
    if not task.get("cancellable"):
        return jsonify({"ok": False, "error": "This task cannot be cancelled.", "task": task}), 409
    TASK_MGR.request_cancel(task_id)
    return jsonify({"ok": True, "task": TASK_MGR.get_task(task_id)})


@bp.route("/api/tasks/batch-enrich", methods=["POST"])
def api_task_batch_enrich():
    payload = request.get_json(silent=True)
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "A JSON object body is required."}), 400
    force = bool(payload.get("force", False))
    media_ids, ignored_ids, error, status = _validate_scoped_media_ids(payload)
    if error:
        return jsonify({"ok": False, "error": error}), status
    message = (
        f"Starting metadata enrichment for {len(media_ids)} selected items..."
        if media_ids is not None
        else "Starting metadata, poster & duration enrichment..."
    )
    if not TASK_MGR.start("batch_enrich", message):
        return _task_conflict("Another background task is already running.")
    _spawn_or_fail(
        "batch_enrich", _batch_enrich_worker, (force, media_ids),
    )
    result = {"ok": True, "task": TASK_MGR.status()}
    if media_ids is not None:
        result["media_ids"] = media_ids
        result["ignored_media_ids"] = ignored_ids
    return jsonify(result)


@bp.route("/api/tasks/gradual-reenrich", methods=["POST"])
def api_task_gradual_reenrich():
    """Paced metadata re-enrichment for the rate-limit-deferred backlog."""
    payload = request.get_json(silent=True)
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "A JSON object body is required."}), 400
    try:
        chunk_size = int(payload.get("chunk_size", GRADUAL_REENRICH_DEFAULT_CHUNK))
        pause_seconds = int(payload.get("pause_seconds", GRADUAL_REENRICH_DEFAULT_PAUSE))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "chunk_size and pause_seconds must be integers."}), 400
    if not 1 <= chunk_size <= 100:
        return jsonify({"ok": False, "error": "chunk_size must be between 1 and 100."}), 400
    if not 0 <= pause_seconds <= 600:
        return jsonify({"ok": False, "error": "pause_seconds must be between 0 and 600."}), 400
    if not TASK_MGR.start("gradual_reenrich", "Starting gradual metadata re-enrichment..."):
        return _task_conflict("Another background task is already running.")
    _spawn_or_fail(
        "gradual_reenrich", _gradual_reenrich_worker, (chunk_size, pause_seconds),
    )
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/tasks/batch-enrich-film-adult", methods=["POST"])
def api_task_batch_enrich_film_adult():
    if not TASK_MGR.start("batch_enrich_film_adult", "Starting film-adult catalogue enrichment..."):
        return _task_conflict("Another background task is already running.")

    def worker():
        try:
            count = curated_films.bulk_enrich_film_adult()
            message = f"film-adult enrichment completed: {count} items updated."
            TASK_MGR.finish(message)
            return {"task": "batch_enrich_film_adult", "processed": count, "summary": message}
        except TaskCancelled:
            raise
        except Exception as exc:
            TASK_MGR.fail(f"film-adult enrichment failed: {exc}")
            return {"task": "batch_enrich_film_adult", "ok": False, "error": str(exc)}

    _spawn_or_fail("batch_enrich_film_adult", worker)
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/tasks/sync-drunkenslug-catalog", methods=["POST"])
def api_task_sync_drunkenslug_catalog():
    """Fill the Adults Media Finder catalogue for every registry site."""
    payload = request.get_json(silent=True) or {}
    try:
        pages = max(1, min(int(payload.get("pages") or 1), adult_ds_catalog.CATALOG_MAX_PAGES))
    except (TypeError, ValueError):
        pages = 1
    if not TASK_MGR.start(
        "sync_ds_catalog",
        "Starting DrunkenSlug Finder catalogue sync...",
    ):
        return _task_conflict("Another background task is already running.")

    def worker():
        try:
            result = adult_ds_catalog.sync_all(pages=pages)
            if result.get("ok"):
                sites = int(result.get("sites") or 0)
                added = int(result.get("added") or 0)
                stored = int(result.get("stored") or 0)
                TASK_MGR.finish(
                    f"DrunkenSlug catalog finished: {sites} site{'' if sites == 1 else 's'}, "
                    f"{added} new release{'' if added == 1 else 's'}, "
                    f"{stored} total release{'' if stored == 1 else 's'}."
                )
            else:
                TASK_MGR.fail(
                    f"DrunkenSlug catalog failed: {result.get('error') or 'unknown'}"
                )
            return {"task": "sync_ds_catalog", **dict(result)}
        except TaskCancelled:
            raise
        except Exception as exc:
            TASK_MGR.fail(f"DrunkenSlug catalog failed: {exc}")
            return {"task": "sync_ds_catalog", "ok": False, "error": str(exc)}

    _spawn_or_fail("sync_ds_catalog", worker)
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/tasks/sync-selected-keywords", methods=["POST"])
def api_task_sync_selected_keywords():
    """Append the latest DrunkenSlug releases for every Selected keyword card."""
    payload = request.get_json(silent=True) or {}
    try:
        pages = max(
            1,
            min(
                int(payload.get("pages") or 1),
                adult_selected_catalog.MAX_PAGES,
            ),
        )
    except (TypeError, ValueError):
        pages = 1
    if not TASK_MGR.start(
        "sync_selected_keywords",
        "Starting Selected Adults Media keyword sync...",
    ):
        return _task_conflict("Another background task is already running.")

    def worker():
        try:
            result = adult_selected_catalog.sync_all(pages=pages)
            if result.get("ok"):
                keywords = int(result.get("keywords") or 0)
                added = int(result.get("added") or 0)
                stored = int(result.get("stored") or 0)
                TASK_MGR.finish(
                    f"Selected keywords finished: {keywords} keyword{'' if keywords == 1 else 's'}, "
                    f"{added} new release{'' if added == 1 else 's'}, "
                    f"{stored} total release{'' if stored == 1 else 's'}."
                )
            else:
                TASK_MGR.fail(
                    f"Selected keywords failed: {result.get('error') or 'unknown'}"
                )
            return {"task": "sync_selected_keywords", **dict(result)}
        except TaskCancelled:
            raise
        except Exception as exc:
            TASK_MGR.fail(f"Selected keywords failed: {exc}")
            return {"task": "sync_selected_keywords", "ok": False, "error": str(exc)}

    _spawn_or_fail("sync_selected_keywords", worker)
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/tasks/batch-subtitle", methods=["POST"])
def api_task_batch_subtitle():
    payload = request.get_json(silent=True)
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "A JSON object body is required."}), 400
    media_ids, ignored_ids, error, status = _validate_scoped_media_ids(payload)
    if error:
        return jsonify({"ok": False, "error": error}), status
    message = (
        f"Starting subtitle search for {len(media_ids)} selected items..."
        if media_ids is not None
        else "Starting batch subtitle search..."
    )
    if not TASK_MGR.start("batch_subtitle", message):
        return _task_conflict("Another background task is already running.")
    _spawn_or_fail("batch_subtitle", _batch_subtitle_worker, (media_ids,))
    result = {"ok": True, "task": TASK_MGR.status()}
    if media_ids is not None:
        result["media_ids"] = media_ids
        result["ignored_media_ids"] = ignored_ids
    return jsonify(result)


@bp.route("/api/tasks/poster-audit", methods=["POST"])
def api_task_poster_audit():
    """Validate cached poster paths. Safe by default: dry run unless opted out."""
    payload = request.get_json(silent=True)
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "A JSON object body is required."}), 400
    dry_run = payload.get("dry_run", True)
    if not isinstance(dry_run, bool):
        return jsonify({"ok": False, "error": "dry_run must be a boolean."}), 400
    message = (
        "Starting poster audit dry run..."
        if dry_run
        else "Starting poster audit repair..."
    )
    if not TASK_MGR.start("poster_audit", message):
        return _task_conflict("Another background task is already running.")
    _spawn_or_fail("poster_audit", _poster_audit_worker, (dry_run,))
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/task/status", methods=["GET"])
def api_task_status():
    """Legacy-compatible alias of ``GET /api/tasks`` (same payload)."""
    return jsonify(_task_snapshot())


@bp.route("/api/sync/reports", methods=["GET"])
def api_sync_reports():
    """Last TorBox sync outcomes (counts, skips, archives, warnings)."""
    try:
        return jsonify({"ok": True, "runs": db.sync_run_list(15)})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
