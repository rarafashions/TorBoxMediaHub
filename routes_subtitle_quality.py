"""Route handlers for the subtitle quality surface."""

from concurrent.futures import ThreadPoolExecutor
from flask import Blueprint, jsonify, request
from media_payloads import _get_item_subtitle_tracks
from task_state import TASK_MGR, TaskCancelled, task_label
from typing import Any, Dict, List, Optional
import database_manager as db
import job_registry
import os
import subtitle_quality_audit as subtitle_audit
import threading

bp = Blueprint("subtitle_quality", __name__)


@bp.route("/api/subtitle-quality/audit", methods=["POST"])
def api_subtitle_quality_audit():
    """Audit one media item synchronously for the Individual Detail Card."""
    payload = request.get_json(silent=True) or {}
    raw_ids = payload.get("media_ids") or []
    if not isinstance(raw_ids, list) or len(raw_ids) > 1:
        return jsonify({"ok": False, "error": "Individual audit accepts exactly one media ID."}), 400
    if not raw_ids:
        return jsonify({"ok": False, "error": "A media ID is required."}), 400
    result = _audit_one_media_item(raw_ids[0])
    if result is None:
        return jsonify({"ok": False, "error": "Media item not found."}), 404
    return jsonify({"ok": True, "results": [result], "audited": 1})


def _audit_one_media_item(raw_id: Any) -> Optional[Dict[str, Any]]:
    try:
        media_id = int(raw_id)
    except (TypeError, ValueError):
        return None
    item = db.get_media_item(media_id)
    if not item:
        return None
    tracks = _get_item_subtitle_tracks(item)
    track_reports = []
    for track in tracks:
        path = str(track.get("subtitle_path") or "")
        language = str(track.get("language") or "").lower()
        if track.get("is_embedded") or path.startswith("embedded://"):
            track_reports.append({"language": language, "source": "embedded", "status": "not_applicable", "issues": ["embedded_track_not_file_audited"]})
            continue
        if not path or not os.path.isfile(path):
            track_reports.append({"language": language, "source": "external", "status": "invalid", "issues": ["subtitle_file_missing"]})
            continue
        report = subtitle_audit.audit_subtitle_file(path, expected_language=language)
        report.pop("path", None)
        track_reports.append({"language": language, "source": "external", **report})

    external = [r for r in track_reports if r.get("source") == "external"]
    if not external:
        overall = "not_applicable" if track_reports else "not_available"
    elif any(r.get("status") == "invalid" for r in external):
        overall = "invalid"
    elif any(r.get("status") in ("warning", "unsupported") for r in external):
        overall = "warning"
    else:
        overall = "healthy"
    return {
        "media_id": media_id,
        "title": item.get("title") or item.get("file_name") or f"Media {media_id}",
        "status": overall,
        "tracks": track_reports,
        "db_has_subtitle": bool(item.get("has_subtitle")),
        "verified_track_count": len(tracks),
    }


def _subtitle_quality_audit_worker(media_ids: List[int]) -> None:
    global _SUBTITLE_AUDIT_BATCH_RESULTS, _SUBTITLE_AUDIT_BATCH_SUMMARY
    results: List[Dict[str, Any]] = []
    counts = {key: 0 for key in ("healthy", "warning", "invalid", "not_applicable", "not_available")}
    db_flagged = 0
    track_backed = 0
    db_flag_only = 0
    track_only = 0
    total = len(media_ids)
    try:
        TASK_MGR.update(total=total, current=0, message=f"Subtitle Quality Audit (0/{total})...")
        executor = ThreadPoolExecutor(max_workers=4)
        futures = [executor.submit(_audit_one_media_item, media_id) for media_id in media_ids]
        try:
            for index, (media_id, future) in enumerate(zip(media_ids, futures), start=1):
                TASK_MGR.raise_if_cancelled()
                result = future.result()
                if result is not None:
                    results.append(result)
                    counts[result["status"]] = counts.get(result["status"], 0) + 1
                    has_verified_tracks = result["verified_track_count"] > 0
                    db_flagged += int(result["db_has_subtitle"])
                    track_backed += int(has_verified_tracks)
                    db_flag_only += int(result["db_has_subtitle"] and not has_verified_tracks)
                    track_only += int(has_verified_tracks and not result["db_has_subtitle"])
                TASK_MGR.update(
                    current=index,
                    total=total,
                    message=f"Subtitle Quality Audit ({index}/{total}): {result['title'] if result else 'Media unavailable'}",
                    log_line=f"{index}/{total} | {result['status'] if result else 'SKIPPED'} | {result['title'] if result else media_id}",
                )
        except BaseException:
            for future in futures:
                future.cancel()
            executor.shutdown(wait=False, cancel_futures=True)
            raise
        else:
            executor.shutdown(wait=True)
        summary = {
            "counts": counts,
            "audited": len(results),
            "db_has_subtitle_count": db_flagged,
            "verified_track_media_count": track_backed,
            "db_flag_without_verified_tracks": db_flag_only,
            "verified_tracks_without_db_flag": track_only,
        }
        with _SUBTITLE_AUDIT_BATCH_LOCK:
            _SUBTITLE_AUDIT_BATCH_RESULTS = results
            _SUBTITLE_AUDIT_BATCH_SUMMARY = summary
        TASK_MGR.finish(
            f"Subtitle Quality Audit completed: {len(results)} media | "
            f"{counts['healthy']} healthy, {counts['warning']} warning, {counts['invalid']} invalid, "
            f"{counts['not_applicable']} embedded-only, {counts['not_available']} without subtitle tracks."
        )
        return {"task": "subtitle_quality_audit", "ok": True, **summary}
    except TaskCancelled:
        TASK_MGR.finish("Subtitle Quality Audit cancelled by user. Partial results were kept.")
        raise
    except Exception as exc:
        TASK_MGR.fail(f"Subtitle Quality Audit failed: {exc}")
        return {"task": "subtitle_quality_audit", "ok": False, "error": str(exc)}


@bp.route("/api/subtitle-quality/audit-visible", methods=["POST"])
def api_subtitle_quality_audit_visible():
    payload = request.get_json(silent=True) or {}
    raw_ids = payload.get("media_ids") or []
    if not isinstance(raw_ids, list) or not raw_ids or len(raw_ids) > 500:
        return jsonify({"ok": False, "error": "media_ids must contain 1 to 500 IDs."}), 400
    media_ids = []
    for value in raw_ids:
        try:
            media_ids.append(int(value))
        except (TypeError, ValueError):
            continue
    if not media_ids:
        return jsonify({"ok": False, "error": "No valid media IDs were supplied."}), 400
    if not TASK_MGR.start("subtitle_quality_audit", "Starting Subtitle Quality Audit...", total=len(media_ids)):
        return jsonify({
            "ok": False,
            "error": "Another background task is already running.",
            "active_task": TASK_MGR.status(),
        }), 409
    with _SUBTITLE_AUDIT_BATCH_LOCK:
        _SUBTITLE_AUDIT_BATCH_RESULTS = []
        _SUBTITLE_AUDIT_BATCH_SUMMARY = {}
    job_registry.spawn(
        "subtitle_quality_audit", _subtitle_quality_audit_worker, (media_ids,),
        label=task_label("subtitle_quality_audit"),
    )
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/subtitle-quality/audit-visible/results", methods=["GET"])
def api_subtitle_quality_audit_visible_results():
    with _SUBTITLE_AUDIT_BATCH_LOCK:
        return jsonify({"ok": True, "results": list(_SUBTITLE_AUDIT_BATCH_RESULTS), "summary": dict(_SUBTITLE_AUDIT_BATCH_SUMMARY)})


# Batch status kept with the routes that own it.
_SUBTITLE_AUDIT_BATCH_LOCK = threading.Lock()
_SUBTITLE_AUDIT_BATCH_RESULTS: List[Dict[str, Any]] = []
_SUBTITLE_AUDIT_BATCH_SUMMARY: Dict[str, Any] = {}
