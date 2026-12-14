"""Route handlers for the tasks surface."""

from flask import Blueprint, jsonify, request
from library_workers import _batch_enrich_worker, _batch_subtitle_worker, _classify_pending_worker, _scan_local_folders_worker
from task_state import TASK_MGR
from torbox_sync import _sync_torbox_cloud_worker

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
    job_registry.spawn("sync_torbox", _sync_torbox_cloud_worker, (auto_enrich,), label="TorBox Cloud sync")
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/tasks/scan-local", methods=["POST"])
def api_task_scan_local():
    payload = request.get_json(silent=True) or {}
    auto_enrich = bool(payload.get("auto_enrich", False))
    if not TASK_MGR.start("scan_local", "Starting local folder scan..."):
        return jsonify({"ok": False, "error": "Another background task is already running."}), 409
    job_registry.spawn("scan_local", _scan_local_folders_worker, (auto_enrich,), label="Local folder scan")
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/tasks/classify-pending", methods=["POST"])
def api_task_classify_pending():
    if not TASK_MGR.start("classify_pending", "Starting classification of new uncategorized media..."):
        return jsonify({"ok": False, "error": "Another background task is already running."}), 409
    job_registry.spawn("classify_pending", _classify_pending_worker, label="Classification")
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
