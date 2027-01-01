"""Route handlers for the admin surface."""

from environment import get_environment_info as _get_environment_info
from discovery_support import normalize_indexer_base_url, sanitize_api_key
from flask import Blueprint, jsonify, request, g
from genre_labels import normalize_genre_label
from player_detection import detect_installed_players
from typing import Any, Dict, List
import re
from threading import RLock
import database_manager as db

bp = Blueprint("admin", __name__)


@bp.route("/api/library-intelligence", methods=["GET"])
def api_library_intelligence():
    items = db.query_media_items(playlist_scope="all", sort_by="newest")
    tag_counts: Dict[str, Dict[str, Any]] = {}
    for item in items:
        genres = item.get("genres") or []
        if isinstance(genres, str):
            genres = [genres]
        if not isinstance(genres, list):
            continue
        # Rows written before the label normaliser still hold `fantasy` beside
        # `Fantasy`, so the wall canonicalises once here as well (finding #29).
        seen_in_item = set()
        for raw_tag in genres:
            tag = normalize_genre_label(raw_tag)
            if len(tag) < 2:
                continue
            key = tag.casefold()
            if key in seen_in_item:
                continue
            seen_in_item.add(key)
            row = tag_counts.setdefault(key, {"tag": tag, "count": 0})
            row["count"] += 1
    tags = sorted(tag_counts.values(), key=lambda row: (-row["count"], row["tag"].casefold()))
    return jsonify({
        "ok": True,
        "total_items": len(items),
        "tags": tags,
        "searches": db.get_library_search_history(50),
        "related": _library_intelligence_related(items),
    })


@bp.route("/api/library-intelligence/deletions", methods=["GET"])
def api_library_intelligence_deletions():
    """Durable deletion report for GUI v6: outcomes, failures, tombstone history."""
    try:
        days = int(request.args.get("days") or 7)
    except (TypeError, ValueError):
        days = 7
    try:
        limit = int(request.args.get("limit") or 30)
    except (TypeError, ValueError):
        limit = 30
    report = db.get_media_deletion_report(days=days, limit=limit)
    return jsonify({"ok": True, **report})


@bp.route("/api/library-intelligence/searches", methods=["POST"])
def api_library_intelligence_record_search():
    payload = request.get_json(silent=True) or {}
    keyword = " ".join(str(payload.get("keyword") or "").split())[:160]
    if len(keyword) < 2:
        return jsonify({"ok": False, "error": "Keyword must be at least 2 characters."}), 400
    source = str(payload.get("source") or "library").strip().lower()
    if source not in {"library", "discovery", "roxxy"}:
        source = "library"
    db.record_library_search(keyword, source)
    return jsonify({"ok": True})


@bp.route("/api/library-intelligence/searches", methods=["DELETE"])
def api_library_intelligence_clear_searches():
    cleared = db.clear_library_search_history()
    return jsonify({"ok": True, "cleared": cleared})


def _key_shape(value: str) -> str:
    """Describe a key's format without revealing the secret itself."""
    text = (value or "").strip()
    if not text:
        return "empty"
    if re.fullmatch(r"[a-fA-F0-9]{32}", text):
        return "32-hex"
    if re.fullmatch(r"[a-fA-F0-9]{8}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{12}", text):
        return "uuid"
    if re.fullmatch(r"[A-Za-z0-9._~-]+", text):
        return "alnum"
    return "with-symbols"


@bp.route("/api/settings/test-key", methods=["POST"])
def api_settings_test_key():
    payload = request.get_json(silent=True) or {}
    setting = str(payload.get("setting") or "").strip()
    if setting not in db.SECRET_SETTING_KEYS:
        return jsonify({"ok": False, "error": "Unknown key field."}), 400
    raw_value = str(payload.get("value") or "").strip()
    if not raw_value:
        raw_value = str(db.get_settings().get(setting) or "").strip()
    if not raw_value:
        return jsonify({"ok": True, "valid": None, "message": "No key to test yet."})
    value = sanitize_api_key(raw_value)
    probe_url = str(payload.get("url") or "").strip()
    result = _probe_api_key(setting, value, url=probe_url)
    body = {
        "ok": True,
        "valid": result.get("valid"),
        "message": result.get("message") or "",
        "key_length": len(value),
        "key_shape": _key_shape(value),
        "cleaned": value != raw_value,
    }
    # Indexer probes also report whether the caps exposed XXX categories, so the
    # Settings test button can distinguish a working key from a missing tracker.
    for extra in ("xxx_categories", "indexer_count", "categories_count"):
        if extra in result:
            body[extra] = result[extra]
    return jsonify(body)


@bp.route("/api/settings/test-ai", methods=["POST"])
def api_settings_test_ai():
    import ai_llm_client as llm_client

    payload = request.get_json(silent=True) or {}
    provider = str(payload.get("provider") or "disabled").strip().lower()
    raw_key = str(payload.get("api_key") or "").strip()
    if "•" in raw_key:
        raw_key = ""
    base_url = str(payload.get("base_url") or "").strip()
    if base_url and provider in ("openai", "ollama"):
        _clean_base, url_error = llm_client.validate_ai_endpoint(base_url)
        if url_error:
            return jsonify({"ok": False, "valid": False, "error": url_error, "field": "base_url", "message": url_error}), 400
    result = llm_client.test_llm_connection(
        provider,
        api_key=raw_key,
        model=str(payload.get("model") or "").strip(),
        base_url=base_url,
    )
    return jsonify(result)


@bp.route("/api/settings", methods=["GET", "POST"])
def api_settings():
    if request.method == "GET":
        scraper_caps = {"playwright": False, "http": True}
        try:
            import news_scraper_engine as scraper

            scraper_caps = scraper.get_scraper_capabilities()
        except Exception:
            pass
        return jsonify({
            "ok": True,
            "settings": db.get_masked_settings(),
            "subtitle_preferences": db.get_subtitle_preferences(),
            "subtitle_language_stats": db.get_subtitle_language_stats(),
            "backups": db.list_db_backups(),
            "default_paths": db.get_default_player_paths(),
            "default_download_path": db.get_default_download_dir(),
            "download_path": db.get_local_download_path(),
            "detected_players": detect_installed_players(),
            "os_platform": db.detect_runtime_os(),
            "env": _get_environment_info(),
            "scraper_capabilities": scraper_caps,
        })
    payload = request.get_json(silent=True) or {}
    warnings: List[str] = []
    import ai_llm_client as llm_client

    for url_key in ("ai_openai_base_url", "ai_ollama_url"):
        if url_key not in payload:
            continue
        raw_ai_url = str(payload.get(url_key) or "").strip()
        if not raw_ai_url:
            payload[url_key] = ""
            continue
        normalized_ai_url, ai_url_error = llm_client.validate_ai_endpoint(raw_ai_url)
        if ai_url_error:
            return jsonify({"ok": False, "error": ai_url_error, "field": url_key}), 400
        payload[url_key] = normalized_ai_url
    for url_key in ("newznab_url", "prowlarr_url"):
        if url_key not in payload:
            continue
        raw_url = str(payload.get(url_key) or "").strip()
        if not raw_url:
            payload[url_key] = ""
            continue
        normalized, url_error = normalize_indexer_base_url(raw_url)
        if url_error:
            return jsonify({"ok": False, "error": url_error, "field": url_key}), 400
        payload[url_key] = normalized
    # Indexer keys are saved without a blocking provider probe: a temporary
    # outage or a pasted `apikey=` fragment must not prevent the user from
    # storing the key. Sanitize the paste and let the "Uji" button validate it.
    indexer_labels = {
        "nzbfinder_api_key": "NZBFinder",
        "newznab_api_key": "Newznab",
        "prowlarr_api_key": "Prowlarr",
        "nzbgeek_api_key": "NZBGeek",
        "drunkenslug_api_key": "DrunkenSlug",
    }
    for key_name, label in indexer_labels.items():
        if key_name not in payload:
            continue
        raw_key = str(payload.get(key_name) or "")
        if not raw_key or "•" in raw_key:
            continue
        cleaned_key = sanitize_api_key(raw_key)
        payload[key_name] = cleaned_key
        if cleaned_key and cleaned_key != raw_key.strip():
            warnings.append(f"{label} API key was cleaned of spaces/URL parameters.")
    tmdb_validated = False
    for setting_key in ("tmdb_api_key", "torbox_api_key"):
        candidate = str(payload.get(setting_key) or "").strip()
        if not candidate or "•" in candidate:
            continue
        probe = _probe_api_key(setting_key, candidate)
        if probe.get("valid") is False:
            return jsonify({
                "ok": False,
                "error": probe.get("message") or "The provider rejected the API key.",
                "field": setting_key,
            }), 400
        if probe.get("valid") is True and setting_key == "tmdb_api_key":
            tmdb_validated = True
        if probe.get("valid") is None and probe.get("message"):
            warnings.append(str(probe.get("message")))
    if "local_download_path" in payload:
        folder = str(payload.get("local_download_path") or "").strip()
        if folder:
            from roxxy_download_engine import _safe_download_dir

            try:
                folder = _safe_download_dir(folder)
            except ValueError as exc:
                return jsonify({
                    "ok": False,
                    "error": str(exc),
                    "field": "local_download_path",
                }), 400
        # Both keys are saved so the Settings page, Roxxy, Discovery Hub, and
        # the legacy Roxxy page resolve exactly the same destination.
        payload["local_download_path"] = folder
        payload["roxxy_download_path"] = folder
    saved = db.save_settings(payload)
    repair_hint = ""
    if tmdb_validated:
        try:
            with db.get_connection() as conn:
                row = conn.execute(
                    "SELECT COUNT(*) FROM media_items "
                    "WHERE metadata_source = 'unmatched_adult_fallback' "
                    "AND content_category = 'english_adult' AND has_metadata = 0"
                ).fetchone()
            pending = int(row[0]) if row else 0
            if pending:
                repair_hint = (
                    f"{pending} items are still in the Adult category from the old fallback. "
                    "Run Enrich metadata to recover them."
                )
        except Exception:
            repair_hint = ""
    subtitle_preferences = db.get_subtitle_preferences()
    if "indonesian_enabled" in payload:
        subtitle_preferences = db.save_subtitle_preferences(bool(payload.get("indonesian_enabled")))
    return jsonify({
        "ok": True,
        "settings": saved,
        "subtitle_preferences": subtitle_preferences,
        "warnings": warnings,
        "repair_hint": repair_hint,
    })


# Reserve maintenance against both background jobs and HTTP writes that may
# already be in flight. The app runs this guard for every blueprint.
_MAINTENANCE_LOCK = RLock()
_MAINTENANCE_ACTIVE = False
_ACTIVE_MUTATIONS = 0


@bp.before_app_request
def _guard_library_maintenance():
    global _ACTIVE_MUTATIONS
    _endpoint = str(request.endpoint or "")
    if request.method in ("GET", "HEAD", "OPTIONS") or _endpoint.startswith("admin.api_library_maintenance_"):
        return None
    # Destructive DB routes now also go through _run_library_maintenance and
    # must not count their own POST body as a concurrent mutation.
    _MAINTENANCE_DB_ENDPOINTS = frozenset({
        "admin.api_db_restore",
        "admin.api_db_reset_metadata",
        "admin.api_db_erase_all",
    })
    if _endpoint in _MAINTENANCE_DB_ENDPOINTS:
        return None
    from task_state import TASK_MGR
    with _MAINTENANCE_LOCK:
        task = TASK_MGR.status()
        if _MAINTENANCE_ACTIVE or (task.get("running") and task.get("task_type") == "library_maintenance"):
            return jsonify({
                "ok": False,
                "error": "Library maintenance is running. Please wait.",
                "active_task": task if task.get("running") else None,
            }), 409
        _ACTIVE_MUTATIONS += 1
        g.maintenance_mutation_counted = True
    return None


@bp.teardown_app_request
def _release_library_mutation(_error):
    global _ACTIVE_MUTATIONS
    with _MAINTENANCE_LOCK:
        if getattr(g, "maintenance_mutation_counted", False):
            _ACTIVE_MUTATIONS -= 1
            g.maintenance_mutation_counted = False


def _maintenance_queues_idle():
    from torbox_monitor import TORBOX_MONITOR
    import roxxy_download_engine as roxxy
    import job_registry
    watch = TORBOX_MONITOR.status(consume_imported=False)
    if watch.get("active_count") or watch.get("active") or watch.get("syncing"):
        return False
    with roxxy._lock:
        if any(str(item.get("status") or "").lower() in {"queued", "downloading", "starting", "running", "retrying"} for item in roxxy._jobs.values()):
            return False
    active_states = {"queued", "validating", "identified", "registering", "metadata", "classification", "cover", "subtitle", "running"}
    if any(str(item.get("status") or "").lower() in active_states for item in db.list_roxxy_library_tasks(10000)):
        return False
    daemons = {"roxxy-library-queue", "roxxy-library-registration"}
    return not any(job.get("running") and job.get("name") not in daemons for job in job_registry.active_jobs())


def _run_library_maintenance(operation, label):
    global _MAINTENANCE_ACTIVE
    from task_state import TASK_MGR
    with _MAINTENANCE_LOCK:
        if _MAINTENANCE_ACTIVE or _ACTIVE_MUTATIONS:
            return jsonify({
                "ok": False,
                "error": "Another operation is running. Please wait.",
                "active_task": TASK_MGR.status() if TASK_MGR.running else None,
            }), 409
        if not TASK_MGR.start("library_maintenance", label):
            return jsonify({
                "ok": False,
                "error": "Another background task is running. Please wait.",
                "active_task": TASK_MGR.status(),
            }), 409
        _MAINTENANCE_ACTIVE = True
    try:
        if not _maintenance_queues_idle():
            TASK_MGR.fail("Library maintenance was not started: other work is active.")
            return jsonify({
                "ok": False,
                "error": "Downloads or library tasks are active. Please wait.",
                "active_task": TASK_MGR.status() if TASK_MGR.running else None,
            }), 409
        result = operation()
        try:
            TASK_MGR.set_result({
                "task": "library_maintenance",
                "ok": True,
                **(dict(result) if isinstance(result, dict) else {}),
            })
        except Exception:
            pass
        TASK_MGR.finish("Library maintenance completed.")
        return jsonify({"ok": True, **result})
    except Exception as exc:
        TASK_MGR.fail("Library maintenance failed; see the error message.")
        return jsonify({"ok": False, "error": str(exc) or "Library maintenance failed."}), 400
    finally:
        with _MAINTENANCE_LOCK:
            _MAINTENANCE_ACTIVE = False


def _restore_backup_guarded(file_name):
    """Restore a raw DB backup with mandatory pre-restore safety backup."""
    backup = db.create_db_backup()
    if not backup or not backup.get("backup_file"):
        raise RuntimeError("Pre-restore backup failed; restore aborted.")
    report = db.restore_db_backup_with_report(file_name)
    if not report.get("ok"):
        raise RuntimeError(str(report.get("error") or "Failed to restore database backup."))
    return {
        "stats": db.get_telemetry_stats(),
        "pre_restore_backup": backup,
        "restore": report,
    }


@bp.route("/api/library-maintenance", methods=["GET"])
def api_library_maintenance_status():
    import library_maintenance as maintenance
    return jsonify({"ok": True, "preview": maintenance.reset_preview(), "backups": maintenance.list_backups(),
                    "series_repair": maintenance.repair_series_preview(),
                    "series_title_recompute": maintenance.recompute_series_titles_preview()})


@bp.route("/api/library-maintenance/backup", methods=["POST"])
def api_library_maintenance_backup():
    import library_maintenance as maintenance
    return _run_library_maintenance(lambda: {"backup": maintenance.create_backup()}, "Creating verified library backup...")


@bp.route("/api/library-maintenance/reset", methods=["POST"])
def api_library_maintenance_reset():
    import library_maintenance as maintenance
    return _run_library_maintenance(maintenance.reset_metadata, "Backing up and resetting metadata...")


@bp.route("/api/library-maintenance/repair-series", methods=["POST"])
def api_library_maintenance_repair_series():
    import library_maintenance as maintenance
    payload = request.get_json(silent=True) or {}
    return _run_library_maintenance(
        lambda: maintenance.repair_series_selected(payload.get("source"), payload.get("fingerprint")),
        "Backing up and correcting Series metadata...")


@bp.route("/api/library-maintenance/recompute-series-titles", methods=["POST"])
def api_library_maintenance_recompute_series_titles():
    import library_maintenance as maintenance
    return _run_library_maintenance(
        maintenance.recompute_series_titles,
        "Backing up and refreshing stored series titles...")


@bp.route("/api/library-maintenance/restore", methods=["POST"])
def api_library_maintenance_restore():
    import library_maintenance as maintenance
    name = (request.get_json(silent=True) or {}).get("file_name") or ""
    return _run_library_maintenance(lambda: maintenance.restore_backup(name), "Verifying and restoring library backup...")


@bp.route("/api/db/backup", methods=["POST"])
def api_db_backup():
    res = db.create_db_backup()
    return jsonify({"ok": True, **res, "backups": db.list_db_backups()})


@bp.route("/api/db/restore", methods=["POST"])
def api_db_restore():
    payload = request.get_json(silent=True) or {}
    file_name = (payload.get("file_name") or "").strip()
    if not file_name:
        return jsonify({"ok": False, "error": "Backup file name is required."}), 400
    return _run_library_maintenance(
        lambda: _restore_backup_guarded(file_name),
        "Verifying and restoring database backup...",
    )


@bp.route("/api/db/maintenance", methods=["POST"])
def api_db_maintenance():
    res = db.run_db_maintenance()
    return jsonify({"ok": True, **res, "stats": db.get_telemetry_stats()})


@bp.route("/api/db/reset-metadata", methods=["POST"])
def api_db_reset_metadata():
    return _run_library_maintenance(
        db.reset_all_metadata,
        "Backing up and resetting metadata...",
    )


@bp.route("/api/db/erase-all", methods=["POST"])
def api_db_erase_all():
    return _run_library_maintenance(
        db.erase_all_media_data,
        "Backing up and erasing all library data...",
    )
