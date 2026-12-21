"""Route handlers for the admin surface."""

from environment import get_environment_info as _get_environment_info
from discovery_support import normalize_indexer_base_url, sanitize_api_key
from flask import Blueprint, jsonify, request
from genre_labels import normalize_genre_label
from player_detection import detect_installed_players
from typing import Any, Dict, List
import re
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


@bp.route("/api/settings", methods=["GET", "POST"])
def api_settings():
    if request.method == "GET":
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
        })
    payload = request.get_json(silent=True) or {}
    warnings: List[str] = []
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


@bp.route("/api/db/backup", methods=["POST"])
def api_db_backup():
    res = db.create_db_backup()
    return jsonify({"ok": True, **res, "backups": db.list_db_backups()})


@bp.route("/api/db/restore", methods=["POST"])
def api_db_restore():
    payload = request.get_json(silent=True) or {}
    ok = db.restore_db_backup(payload.get("file_name") or "")
    if not ok:
        return jsonify({"ok": False, "error": "Failed to restore database backup."}), 400
    return jsonify({"ok": True, "stats": db.get_telemetry_stats()})


@bp.route("/api/db/maintenance", methods=["POST"])
def api_db_maintenance():
    res = db.run_db_maintenance()
    return jsonify({"ok": True, **res, "stats": db.get_telemetry_stats()})


@bp.route("/api/db/reset-metadata", methods=["POST"])
def api_db_reset_metadata():
    res = db.reset_all_metadata()
    return jsonify({"ok": True, **res, "stats": db.get_telemetry_stats()})


@bp.route("/api/db/erase-all", methods=["POST"])
def api_db_erase_all():
    res = db.erase_all_media_data()
    return jsonify({"ok": True, **res, "stats": db.get_telemetry_stats()})
