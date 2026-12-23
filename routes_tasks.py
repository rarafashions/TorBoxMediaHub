"""Route handlers for the tasks surface."""

from flask import Blueprint, jsonify, request
from library_workers import _batch_enrich_worker, _batch_subtitle_worker, _classify_pending_worker, _scan_local_folders_worker
from task_state import TASK_MGR
from torbox_sync import _sync_torbox_cloud_worker

import adult_ds_catalog
import adult_selected_catalog
import curated_films
import database_manager as db
import job_registry

bp = Blueprint("tasks", __name__)


@bp.route("/api/tasks/sync-torbox", methods=["POST"])
def api_task_sync_torbox():
    payload = request.get_json(silent=True) or {}
    auto_enrich = bool(payload.get("auto_enrich", False))
    if not TASK_MGR.start("sync_torbox", "Starting TorBox Cloud sync..."):
        active = TASK_MGR.status()
        return jsonify({
            "ok": False,
            "error": f"Sync not started: background task '{active.get('task_type')}' is still running.",
            "active_task": active,
        }), 409
    # Inventory always inspects supplied tracks. Provider enrichment is separate.
    check_subtitles = True
    try:
        job_registry.spawn(
            "sync_torbox", _sync_torbox_cloud_worker,
            (auto_enrich, None, check_subtitles),
            kwargs={"preserve_missing": payload.get("preserve_missing") is True}, label="TorBox Cloud sync",
        )
    except Exception:
        TASK_MGR.finish("Failed to start TorBox Cloud sync.")
        raise
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/tasks/retry-cloud-inspection", methods=["POST"])
def api_task_retry_cloud_inspection():
    from builtin_retry import retry_failed_cloud_inspections
    payload = request.get_json(silent=True) or {}
    if not TASK_MGR.start("sync_torbox", "Starting cloud inspection retry..."):
        return jsonify({"ok": False, "error": "Another background task is already running."}), 409
    try:
        job_registry.spawn("retry_builtin_cloud", retry_failed_cloud_inspections,
                           kwargs={"metadata_only": payload.get("metadata_only") is True},
                           label="Cloud inspection retry")
    except Exception:
        TASK_MGR.finish("Failed to start cloud inspection retry.")
        raise
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/tasks/scan-local", methods=["POST"])
def api_task_scan_local():
    payload = request.get_json(silent=True) or {}
    auto_enrich = bool(payload.get("auto_enrich", False))
    if not TASK_MGR.start("scan_local", "Starting local folder scan..."):
        return jsonify({"ok": False, "error": "Another background task is already running."}), 409
    job_registry.spawn("scan_local", _scan_local_folders_worker, (auto_enrich,),
                       kwargs={"preserve_missing": payload.get("preserve_missing") is True},
                       label="Local folder scan")
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/tasks/classify-pending", methods=["POST"])
def api_task_classify_pending():
    if not TASK_MGR.start("classify_pending", "Starting classification of new uncategorized media..."):
        return jsonify({"ok": False, "error": "Another background task is already running."}), 409
    job_registry.spawn("classify_pending", _classify_pending_worker, label="Classification")
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/tasks/cancel", methods=["POST"])
def api_task_cancel():
    if not TASK_MGR.request_cancel():
        return jsonify({"ok": False, "error": "The current background task cannot be cancelled."}), 409
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/tasks/batch-enrich", methods=["POST"])
def api_task_batch_enrich():
    payload = request.get_json(silent=True) or {}
    force = bool(payload.get("force", False))
    if not TASK_MGR.start("batch_enrich", "Starting metadata, poster & duration enrichment..."):
        return jsonify({"ok": False, "error": "Another background task is already running."}), 409
    job_registry.spawn("batch_enrich", _batch_enrich_worker, (force,), label="Metadata enrichment")
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/tasks/batch-enrich-film-adult", methods=["POST"])
def api_task_batch_enrich_film_adult():
    if not TASK_MGR.start("batch_enrich_film_adult", "Starting film-adult catalogue enrichment..."):
        return jsonify({"ok": False, "error": "Another background task is already running."}), 409

    def worker():
        try:
            count = curated_films.bulk_enrich_film_adult()
            TASK_MGR.finish(f"film-adult enrichment completed: {count} items updated.")
        except Exception as exc:
            TASK_MGR.finish(f"film-adult enrichment failed: {exc}")

    job_registry.spawn("batch_enrich_film_adult", worker, label="Film-adult enrichment")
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
        return jsonify({
            "ok": False,
            "error": "Another background task is already running.",
        }), 409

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
                TASK_MGR.finish(
                    f"DrunkenSlug catalog failed: {result.get('error') or 'unknown'}"
                )
        except Exception as exc:
            TASK_MGR.finish(f"DrunkenSlug catalog failed: {exc}")

    job_registry.spawn("sync_ds_catalog", worker, label="DrunkenSlug catalog")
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
        return jsonify({
            "ok": False,
            "error": "Another background task is already running.",
        }), 409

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
                TASK_MGR.finish(
                    f"Selected keywords failed: {result.get('error') or 'unknown'}"
                )
        except Exception as exc:
            TASK_MGR.finish(f"Selected keywords failed: {exc}")

    job_registry.spawn("sync_selected_keywords", worker, label="Selected keywords")
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/tasks/batch-subtitle", methods=["POST"])
def api_task_batch_subtitle():
    if not TASK_MGR.start("batch_subtitle", "Starting batch subtitle search..."):
        return jsonify({"ok": False, "error": "Another background task is already running."}), 409
    job_registry.spawn("batch_subtitle", _batch_subtitle_worker, label="Batch subtitle search")
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/task/status", methods=["GET"])
def api_task_status():
    return jsonify({
        "ok": True,
        "task": TASK_MGR.status(),
        "stats": _task_telemetry_stats(),
        "jobs": job_registry.job_summary(),
    })


@bp.route("/api/sync/reports", methods=["GET"])
def api_sync_reports():
    """Last TorBox sync outcomes (counts, skips, archives, warnings)."""
    try:
        return jsonify({"ok": True, "runs": db.sync_run_list(15)})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
