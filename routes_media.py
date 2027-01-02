"""Route handlers for the media surface."""

import logging
import threading

from flask import Blueprint, Response, jsonify, redirect, request, send_file
from import_policy import _restore_roxxy_manifest_provenance
from torbox_api import _attach_cloud_stream_for_probe, _request_torbox_stream_url
from typing import Any, Dict, Optional
from urllib.parse import urlparse
import classification_engine as class_eng
import database_manager as db
import dual_subtitle_engine as dual_subs
import film_recommendations
import metadata_engine as meta_eng
import os
import re
import subtitle_engine as sub_eng
import subtitle_timing
from media_payloads import _public_item
from task_state import TASK_MGR

bp = Blueprint("media", __name__)
logger = logging.getLogger("app")

# ST-5: a per-item enrich/subtitle action must not race the matching batch or
# an automatic inventory follow-on that performs the same provider work.
_ENRICH_CONFLICT_TASK_TYPES = frozenset({
    "batch_enrich",
    "batch_enrich_film_adult",
    "sync_torbox",
    "scan_local",
    "auto_import_torbox",
})
_SUBTITLE_CONFLICT_TASK_TYPES = frozenset({
    "batch_subtitle",
    "sync_torbox",
    "scan_local",
    "auto_import_torbox",
})
# Classification writes share the main Library rows with inventory/classification
# passes, so per-item and bulk manual classification must not race them (or each
# other). Bulk classification also registers itself as a heavy task in TASK_MGR
# for the duration of the request, which blocks starting new heavy tasks.
_CLASSIFICATION_CONFLICT_TASK_TYPES = frozenset({
    "bulk_classification",
    "naming_classification",
    "classify_pending",
    "sync_torbox",
    "scan_local",
    "auto_import_torbox",
    "library_maintenance",
})
_CLASSIFICATION_WRITE_LOCK = threading.Lock()


def _domain_conflict_response(conflict_types):
    try:
        active = TASK_MGR.active_tasks()
    except Exception:
        active = []
    for task in active:
        if str(task.get("task_type") or "") in conflict_types:
            label = str(task.get("label") or task.get("task_type") or "background task")
            return jsonify({
                "ok": False,
                "error": (
                    f"Cannot run this action while '{label}' is running. "
                    "Wait for it to finish or cancel it first."
                ),
                "active_task": TASK_MGR.status(),
            }), 409
    return None


def _classification_busy_response():
    return jsonify({
        "ok": False,
        "error": "Another classification action is already in progress. Wait for it to finish.",
        "active_task": TASK_MGR.status(),
    }), 409


def _media_catalog_refs(item: Dict[str, Any]) -> list:
    """Read-only catalog identity refs for JAV media (exact canonical code only)."""
    if str(item.get("content_category") or "").strip() != "jav":
        return []
    source_code = str(item.get("code_id") or "").strip()
    if not source_code:
        return []
    normalized = meta_eng.extract_jav_code(source_code, allow_generic_fallback=False)
    if not normalized or normalized != source_code.upper():
        return []
    ref = db.get_catalog_identifier_ref("jav_code", normalized)
    if not ref:
        return []
    return [{
        "catalog_item_id": ref["catalog_item_id"],
        "namespace": ref["namespace"],
        "value": ref["value"],
        "match_method": "exact_canonical_jav_code",
    }]


@bp.route("/api/media/<int:media_id>", methods=["GET"])
def api_media_detail(media_id: int):
    item = db.get_media_item(media_id)
    if not item:
        return jsonify({"ok": False, "error": "Media not found."}), 404
    _attach_subtitle_track_summaries([item])
    import builtin_inspection
    inventory = builtin_inspection.read_inventory(media_id) or {}
    item["built_in_metadata"] = [
        row.get("metadata") for row in inventory.get("metadata_sidecars", [])
        if row.get("status") == "complete" and row.get("metadata")
    ]
    item["catalog_refs"] = _media_catalog_refs(item)
    return jsonify({"ok": True, "item": _public_item(item)})


@bp.route("/api/media/<int:media_id>/built-in-inspection", methods=["GET"])
def api_media_built_in_inspection(media_id):
    import json
    if not db.get_media_item(media_id):
        return jsonify({"ok": False, "error": "Media not found."}), 404
    with db.get_connection() as conn:
        row = conn.execute("SELECT inspected_at, result_json FROM media_builtin_inspection WHERE media_id=?", (media_id,)).fetchone()
    return jsonify({"ok": True, "inspection": json.loads(row["result_json"]) if row else None,
                    "inspected_at": row["inspected_at"] if row else None})


@bp.route("/api/media/<int:media_id>/process-history", methods=["GET"])
def api_media_process_history(media_id: int):
    if not db.get_media_item(media_id):
        return jsonify({"ok": False, "error": "Media not found."}), 404
    return jsonify({"ok": True, "events": db.get_media_process_history(media_id)})


@bp.route("/api/media/<int:media_id>/similar", methods=["GET"])
def api_media_similar(media_id: int):
    """Similar titles inside one Library category (local scoring only)."""
    try:
        limit = film_recommendations.parse_limit(request.args.get("limit"))
    except ValueError:
        return jsonify({"ok": False, "error": "Invalid parameter: limit."}), 400
    try:
        payload = film_recommendations.media_similar(media_id, limit=limit)
    except LookupError:
        return jsonify({"ok": False, "error": "Media not found."}), 404
    return jsonify(payload)


@bp.route("/api/media/next-to-watch", methods=["GET"])
def api_media_next_to_watch():
    """Unwatched Library queue built from the on-demand taste profile."""
    try:
        limit = film_recommendations.parse_limit(request.args.get("limit"), default=8)
    except ValueError:
        return jsonify({"ok": False, "error": "Invalid parameter: limit."}), 400
    return jsonify(film_recommendations.media_next_to_watch(limit=limit))


@bp.route("/api/recommendations/taste-profile", methods=["GET"])
def api_recommendations_taste_profile():
    """On-demand taste summary from watched and high-rated Library rows."""
    return jsonify({"ok": True, "profile": film_recommendations.taste_profile()})


@bp.route("/api/media", methods=["GET"])
def api_media_list():
    pl_scope = request.args.get("playlist_scope", "unassigned")
    if request.args.get("only_unassigned") == "1":
        pl_scope = "unassigned"

    def _int_arg(name: str, default: int = 0) -> int:
        raw = request.args.get(name)
        if raw is None or str(raw).strip() == "":
            return default
        try:
            return int(str(raw).strip())
        except (TypeError, ValueError):
            raise ValueError(name)

    def _float_arg(name: str, default: float = 0.0) -> float:
        raw = request.args.get(name)
        if raw is None or str(raw).strip() == "":
            return default
        try:
            return float(str(raw).strip())
        except (TypeError, ValueError):
            raise ValueError(name)

    try:
        year_from = _int_arg("year_from")
        year_to = _int_arg("year_to")
        rating_min = _float_arg("rating_min")
        duration_min = _int_arg("duration_min")
        duration_max = _int_arg("duration_max")
    except ValueError as exc:
        return jsonify({"ok": False, "error": f"Invalid parameter: {exc.args[0]}."}), 400

    sort_by = request.args.get("sort_by", "newest")
    metadata = request.args.get("metadata", "all")
    genre_mode = request.args.get("genre_mode", "or")
    if sort_by not in db.VALID_MEDIA_SORTS:
        return jsonify({"ok": False, "error": f"Invalid sort: {sort_by}."}), 400
    if metadata not in db.VALID_MEDIA_METADATA:
        return jsonify({"ok": False, "error": f"Invalid metadata filter: {metadata}."}), 400
    if genre_mode not in db.VALID_GENRE_MODES:
        return jsonify({"ok": False, "error": f"Invalid genre mode: {genre_mode}."}), 400

    filter_kwargs = dict(
        search=request.args.get("search", ""),
        source=request.args.get("source", "all"),
        meta_status=request.args.get("meta_status", "all"),
        sub_status=request.args.get("sub_status", "all"),
        category=request.args.get("category", "all"),
        watched_status=request.args.get("watched_status", "all"),
        genre=request.args.get("genre", ""),
        genre_mode=genre_mode,
        sort_by=sort_by,
        playlist_scope=pl_scope,
        classification_status=request.args.get("classification_status", "all"),
        year_from=year_from,
        year_to=year_to,
        rating_min=rating_min,
        director=request.args.get("director", ""),
        cast=request.args.get("cast", ""),
        duration_min=duration_min,
        duration_max=duration_max,
        metadata=metadata,
    )
    try:
        limit = int(request.args.get("limit") or 0)
    except (TypeError, ValueError):
        limit = 0
    limit = min(max(limit, 0), 500)
    try:
        offset = max(int(request.args.get("offset") or 0), 0)
    except (TypeError, ValueError):
        offset = 0

    page_limit = limit if limit > 0 else None
    items = db.query_media_items(**filter_kwargs, limit=page_limit, offset=offset)
    _attach_subtitle_track_summaries(items)
    total = db.count_media_items(**{k: v for k, v in filter_kwargs.items() if k != "sort_by"})
    has_more = page_limit is not None and (offset + len(items)) < total
    # Compact mode drops heavy per-row fields (plot, cast, samples) that the
    # grid never renders; the detail drawer lazy-loads them from /api/media/<id>.
    compact = request.args.get("compact") == "1"
    return jsonify(
        {
            "ok": True,
            "items": _public_items(items, rich=not compact),
            "marks": db.get_media_tombstone_marks(),
            "stats": db.get_telemetry_stats(),
            "total": total,
            "limit": page_limit,
            "offset": offset,
            "has_more": has_more,
        }
    )


# Upper bound for /api/media/facets?people=1&limit=... so the facet endpoint
# rejects runaway values instead of trusting the query string.
PEOPLE_FACET_LIMIT_MAX = 1000


@bp.route("/api/media/facets", methods=["GET"])
def api_media_facets():
    """Per-category counts and optional person facets for the Library filters."""
    with db.get_connection() as conn:
        rows = conn.execute(
            "SELECT content_category, COUNT(*) FROM media_items GROUP BY content_category"
        ).fetchall()
    categories = {str(row[0] or "uncategorized"): int(row[1]) for row in rows}
    payload = {"ok": True, "total": sum(categories.values()), "categories": categories}
    # Opt-in so the legacy Your Videos sidebar keeps its cheap payload; Library
    # asks for unique directors/cast instead of draining every catalog page.
    if request.args.get("people") == "1":
        category = str(request.args.get("category") or "all").strip() or "all"
        limit: Optional[int] = None
        raw_limit = request.args.get("limit")
        if raw_limit is not None and str(raw_limit).strip() != "":
            try:
                limit = film_recommendations.parse_limit(
                    raw_limit, maximum=PEOPLE_FACET_LIMIT_MAX
                )
            except ValueError:
                return jsonify({"ok": False, "error": "Invalid parameter: limit."}), 400
        payload["people"] = db.get_media_person_facets(category=category, limit=limit)
    return jsonify(payload)


@bp.route("/api/media/<int:media_id>/poster", methods=["GET"])
def api_media_poster(media_id: int):
    item = db.get_media_item(media_id)
    if not item:
        return ("", 404)
    lp = item.get("local_poster_path")
    if lp and item.get("has_poster"):
        return send_file(lp, max_age=120)
    return ("", 404)


@bp.route("/api/media/<int:media_id>/cast-photo/<int:cast_index>", methods=["GET"])
def api_media_cast_photo(media_id: int, cast_index: int):
    """Serve a TMDb cast portrait from the server-side cache.

    The browser never hotlinks TMDb: the profile URL is validated, downloaded and
    cached by the server exactly like posters, so viewer IPs stay private and the
    remote host only ever sees this machine.
    """
    item = db.get_media_item(media_id)
    if not item:
        return ("", 404)
    cast = item.get("cast") or []
    if not isinstance(cast, list) or cast_index < 0 or cast_index >= len(cast):
        return ("", 404)
    row = cast[cast_index] if isinstance(cast[cast_index], dict) else {}
    url = str(row.get("profile_url") or "").strip()
    if not url:
        return ("", 404)
    try:
        host = urlparse(url).hostname or ""
    except Exception:
        return ("", 404)
    if host.lower() != "image.tmdb.org" or not url.startswith("https://"):
        return ("", 404)
    result = meta_eng.download_poster_image_result(url, f"{item.get('unique_key') or item['id']}:cast:{cast_index}")
    local_path = result.get("local_poster_path")
    if not local_path or not os.path.isfile(local_path):
        return ("", 404)
    return send_file(local_path, max_age=86400)


@bp.route("/api/media/<int:media_id>/poster/retry", methods=["POST"])
def api_media_poster_retry(media_id: int):
    item = db.get_media_item(media_id)
    if not item:
        return jsonify({"ok": False, "error": "Media not found."}), 404

    poster_url = item.get("poster_url")
    result = None
    source = item.get("poster_source") or item.get("metadata_source") or "metadata_provider"
    if poster_url:
        result = meta_eng.download_poster_image_result(
            poster_url, item.get("unique_key") or str(media_id), force_download=True
        )
    if not poster_url or (result and result.get("poster_status") != "found" and not item.get("poster_is_manual")):
        # If the saved URL is stale or missing, refresh provider metadata but persist poster fields only.
        settings = db.get_settings()
        probe_ready_item = _attach_cloud_stream_for_probe(item, settings)
        enriched = meta_eng.enrich_media_item(probe_ready_item, settings)
        refreshed_url = enriched.get("poster_url")
        refreshed_result = {
            "local_poster_path": enriched.get("local_poster_path"),
            "poster_status": enriched.get("poster_status") or "missing",
            "poster_error": enriched.get("poster_error"),
        }
        if refreshed_result.get("poster_status") == "found" or not result or refreshed_url != poster_url:
            result = refreshed_result
            poster_url = refreshed_url
            source = enriched.get("poster_source") or enriched.get("metadata_source") or "metadata_provider"

    if result.get("poster_status") == "found" and result.get("local_poster_path"):
        db.update_media_poster_state(
            media_id, poster_url=poster_url,
            local_poster_path=result.get("local_poster_path"),
            status="manual" if item.get("poster_is_manual") else "found",
            error=None, source=source,
            allow_manual_overwrite=bool(item.get("poster_is_manual")),
            replace_url=(poster_url != item.get("poster_url")),
        )
    else:
        db.update_media_poster_state(
            media_id, poster_url=poster_url,
            status=result.get("poster_status") or "unreachable",
            error=result.get("poster_error"), source=source,
            allow_manual_overwrite=bool(item.get("poster_is_manual")),
            replace_url=(poster_url != item.get("poster_url")),
        )
    updated = db.get_media_item(media_id)
    return jsonify({"ok": result.get("poster_status") == "found", "result": result, "item": _public_item(updated)})


@bp.route("/api/media/<int:media_id>/poster/manual", methods=["POST"])
def api_media_poster_manual(media_id: int):
    item = db.get_media_item(media_id)
    if not item:
        return jsonify({"ok": False, "error": "Media not found."}), 404
    payload = request.get_json(silent=True) or {}
    poster_url = str(payload.get("poster_url") or "").strip()
    if not poster_url:
        return jsonify({"ok": False, "error": "Poster URL is required."}), 400
    result = meta_eng.download_poster_image_result(
        poster_url, item.get("unique_key") or str(media_id), force_download=True
    )
    if result.get("poster_status") != "found" or not result.get("local_poster_path"):
        return jsonify({"ok": False, "error": result.get("poster_error") or "Poster could not be validated.", "result": result}), 400
    db.update_media_poster_state(
        media_id, poster_url=poster_url,
        local_poster_path=result["local_poster_path"],
        status="manual", error=None, source="manual",
        is_manual=True, allow_manual_overwrite=True,
    )
    return jsonify({"ok": True, "item": _public_item(db.get_media_item(media_id))})


@bp.route("/api/media/<int:media_id>/poster/automatic", methods=["POST"])
def api_media_poster_automatic(media_id: int):
    if not db.get_media_item(media_id):
        return jsonify({"ok": False, "error": "Media not found."}), 404
    if not db.clear_manual_poster_selection(media_id):
        return jsonify({"ok": False, "error": "Unable to clear manual poster selection."}), 500
    return api_media_poster_retry(media_id)


@bp.route("/api/media/<int:media_id>/poster/load-error", methods=["POST"])
def api_media_poster_load_error(media_id: int):
    if not db.get_media_item(media_id):
        return jsonify({"ok": False, "error": "Media not found."}), 404
    db.update_media_poster_state(
        media_id, status="load_error", error="Browser failed to render the cached poster.", source="browser"
    )
    return jsonify({"ok": True})


def _stream_redirect_location(item: Dict[str, Any]) -> Optional[str]:
    """Resolve a playback target for ``/stream/*``.

    Local media goes to the range-capable file route; cloud media resolves a
    fresh signed URL on every playback because TorBox links expire. Returning
    ``None`` means no usable target.
    """
    media_id = int(item["id"])
    if item.get("source_type") == "local":
        return f"/api/media/{media_id}/stream"

    settings = db.get_settings()
    torbox_key = (settings.get("torbox_api_key") or "").strip()
    target = ""
    if torbox_key and item.get("torbox_item_id"):
        fid_val = str(item.get("torbox_file_id")) if item.get("torbox_file_id") not in (None, "") else "0"
        target = _request_torbox_stream_url(
            torbox_key,
            item.get("torbox_kind") or "torrent",
            str(item["torbox_item_id"]),
            fid_val,
        ) or ""
    if not target:
        target = item.get("stream_url") or ""

    # A redirect is only safe to http(s). Reject javascript:, file:, data: and
    # any other scheme a compromised/stale row could carry.
    if not isinstance(target, str):
        return None
    parsed = urlparse(target)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return target


def _stream_redirect_response(item: Dict[str, Any]) -> Response:
    """Build the 302 (or error) response shared by every ``/stream/*`` route."""
    target = _stream_redirect_location(item)
    if not target:
        return Response("Stream URL unavailable", status=502, mimetype="text/plain")
    # Never cache the redirect: the signed TorBox target expires within minutes,
    # and a cached 302 would replay an expired link.
    response = redirect(target, code=302)
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.route("/stream/id/<int:media_id>", methods=["GET"])
def stream_redirect_by_id(media_id: int):
    """Stable playback URL keyed by opaque media id.

    This is the form embedded in generated M3U files: it never exposes the
    server's local file path or import key, and it survives a re-scan that
    rebuilds ``unique_key`` for the same row.
    """
    item = db.get_media_item(media_id)
    if not item:
        return Response("Media not found", status=404, mimetype="text/plain")
    return _stream_redirect_response(item)


@bp.route("/stream/<path:unique_key>", methods=["GET"])
def stream_redirect(unique_key: str):
    """Legacy key-based playback URL kept for M3U files generated before v1.5.

    TorBox signed URLs expire, so playlists should point at this route family
    instead of embedding them. Local media redirects to the range-capable file
    route; cloud media resolves a fresh signed URL on every playback.
    """
    item = db.get_media_item_by_unique_key(unique_key)
    if not item:
        return Response("Media not found", status=404, mimetype="text/plain")
    return _stream_redirect_response(item)


@bp.route("/api/media/<int:media_id>/stream", methods=["GET"])
def api_media_http_stream(media_id: int):
    """Serves local video with HTTP Range support so remote LAN/mobile players can stream seamlessly."""
    item = db.get_media_item(media_id)
    if not item or item.get("source_type") != "local":
        return ("Local media not found", 404)
    fp = item.get("file_path")
    if not fp or not os.path.isfile(fp):
        return ("File missing on server", 404)
    return send_file(fp, conditional=True)


@bp.route("/api/media/<int:media_id>/subtitle-file", methods=["GET"])
def api_media_http_subtitle(media_id: int):
    """Serves cached/sidecar subtitle over HTTP for remote LAN/mobile clients."""
    item = db.get_media_item(media_id)
    if not item:
        return ("Media not found", 404)
    sp = dual_subs.resolve_servable_subtitle_path(
        item.get("subtitle_path") or "", db.CACHE_DIR,
        media_file_path=item.get("file_path") or "",
    )
    if not sp:
        return ("Subtitle file not available", 404)
    return send_file(sp, mimetype="text/plain; charset=utf-8", as_attachment=False)


@bp.route("/api/media/<int:media_id>/subtitle-file/<language>", methods=["GET"])
def api_media_http_subtitle_language(media_id: int, language: str):
    """Serve one verified external subtitle track by language for compatible players."""
    language = (language or "").strip().lower()
    if language not in ("en", "id"):
        return ("Unsupported subtitle language", 400)
    item = db.get_media_item(media_id)
    if not item:
        return ("Media not found", 404)
    requested_kind = (request.args.get("kind") or "").strip().lower()
    if requested_kind and requested_kind not in ("full", "sdh", "forced"):
        return ("Unsupported subtitle kind", 400)
    variant_id = request.args.get("variant", type=int)
    if "variant" in request.args and (variant_id is None or variant_id < 1):
        return ("Invalid subtitle variant", 400)
    candidates = [db.get_media_subtitle_variant(media_id, variant_id)] if variant_id else db.get_media_subtitles(media_id)
    track = next((row for row in candidates if row and row.get("language") == language and row.get("verified")
                  and (not requested_kind or dual_subs.track_kind(row) == requested_kind)), None)
    if not track:
        return ("Subtitle language not available", 404)
    sp = dual_subs.resolve_servable_subtitle_path(
        track.get("subtitle_path") or "", db.CACHE_DIR,
        media_file_path=item.get("file_path") or "",
    )
    if not sp:
        return ("External subtitle file not available", 404)
    return send_file(sp, mimetype="text/plain; charset=utf-8", as_attachment=False)


@bp.route("/api/media/<int:media_id>/subtitle-vtt/<language>", methods=["GET"])
def api_media_http_subtitle_vtt(media_id: int, language: str):
    """Serve verified EN/ID subtitle track in WebVTT format for HTML5 <video>."""
    language = (language or "").strip().lower()
    if language not in ("en", "id"):
        return ("Unsupported subtitle language", 400)
    item = db.get_media_item(media_id)
    if not item:
        return ("Media not found", 404)
    requested_kind = (request.args.get("kind") or "").strip().lower()
    if requested_kind and requested_kind not in ("full", "sdh", "forced"):
        return ("Unsupported subtitle kind", 400)
    variant_id = request.args.get("variant", type=int)
    if "variant" in request.args and (variant_id is None or variant_id < 1):
        return ("Invalid subtitle variant", 400)
    candidates = [db.get_media_subtitle_variant(media_id, variant_id)] if variant_id else db.get_media_subtitles(media_id)
    track = next(
        (row for row in candidates if row and row.get("language") == language and row.get("verified")
         and (not requested_kind or dual_subs.track_kind(row) == requested_kind)), None,
    )
    if not track:
        return ("Subtitle language not available", 404)
    sp = dual_subs.resolve_servable_subtitle_path(
        track.get("subtitle_path") or "", db.CACHE_DIR,
        media_file_path=item.get("file_path") or "",
    )
    if not sp:
        return ("External subtitle file not available", 404)
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            with open(sp, "r", encoding=enc) as f:
                content = f.read()
            break
        except UnicodeDecodeError:
            content = ""
    return Response(_srt_text_to_webvtt(content), mimetype="text/vtt; charset=utf-8",
                    headers={"Cache-Control": "no-cache"})


@bp.route("/api/media/<int:media_id>/built-in-subtitle/<int:slot>.vtt", methods=["GET"])
def api_media_built_in_subtitle(media_id, slot):
    import builtin_inspection
    item = db.get_media_item(media_id)
    inventory = builtin_inspection.read_inventory(media_id) if item else None
    tracks = inventory.get("subtitles", []) if inventory else []
    if slot < 0 or slot >= len(tracks):
        return ("Subtitle not available", 404)
    key = (db.get_settings().get("torbox_api_key") or "") if item.get("source_type") == "cloud" else ""
    content = builtin_inspection.convert_supplied_subtitle(item, tracks[slot], key)
    if content is None:
        return ("This subtitle cannot be converted for browser playback. Try an external player.", 422)
    return Response(content, mimetype="text/vtt; charset=utf-8", headers={"Cache-Control": "no-store"})


@bp.route("/api/media/<int:media_id>/subtitle-variant/<int:variant_id>.vtt", methods=["GET"])
def api_media_embedded_subtitle_variant(media_id, variant_id):
    """Convert a stored embedded variant without relying on inventory ordering."""
    import builtin_inspection
    item = db.get_media_item(media_id)
    track = db.get_media_subtitle_variant(media_id, variant_id) if item else None
    if not track or not track.get("is_embedded") or track.get("stream_index") is None:
        return ("Embedded subtitle not available", 404)
    key = (db.get_settings().get("torbox_api_key") or "") if item.get("source_type") == "cloud" else ""
    source = {"source": "embedded", "stream_index": track["stream_index"], "language": track["language"],
              "forced": dual_subs.track_kind(track) == "forced"}
    content = builtin_inspection.convert_supplied_subtitle(item, source, key)
    if content is None:
        return ("This subtitle cannot be converted for browser playback. Try an external player.", 422)
    return Response(content, mimetype="text/vtt; charset=utf-8", headers={"Cache-Control": "no-store"})


@bp.route("/api/media/<int:media_id>/web-stream-url", methods=["GET"])
def api_media_web_stream_url(media_id: int):
    """Return playable URL (local HTTP range or fresh TorBox CDN link) + VTT tracks + watch progress."""
    item = db.get_media_item(media_id)
    if not item:
        return jsonify({"ok": False, "error": "Media not found."}), 404
    stream_url = ""
    if item.get("source_type") == "local":
        fp = item.get("file_path") or ""
        if not fp or not os.path.isfile(fp):
            return jsonify({"ok": False, "error": "Local file not found on the server."}), 404
        stream_url = f"/api/media/{media_id}/stream"
    else:
        settings = db.get_settings()
        api_key = (settings.get("torbox_api_key") or "").strip()
        if not api_key:
            return jsonify({"ok": False, "error": "TorBox API key is not set in Settings."}), 400
        stream_url = _request_torbox_stream_url(
            api_key,
            str(item.get("torbox_kind") or "torrent"),
            str(item.get("torbox_item_id") or ""),
            str(item.get("torbox_file_id") or ""),
        ) or ""
        if not stream_url:
            return jsonify({"ok": False, "error": "Failed to request a stream URL from TorBox."}), 502

    subtitles = []
    for row in db.get_media_subtitles(media_id):
        lang = row.get("language")
        sp = dual_subs.resolve_servable_subtitle_path(
            row.get("subtitle_path") or "", db.CACHE_DIR,
            media_file_path=item.get("file_path") or "",
        )
        if lang in ("en", "id") and row.get("verified") and sp:
            version = int(os.path.getmtime(sp))
            kind = dual_subs.track_kind(row)
            label = "Indonesia" if lang == "id" else "English"
            subtitles.append({
                "language": lang,
                "label": label + (" · Forced" if kind == "forced" else " · SDH" if kind == "sdh" else ""),
                "kind": kind,
                "vtt_url": f"/api/media/{media_id}/subtitle-vtt/{lang}?kind={kind}" + (f"&variant={row['variant_id']}" if row.get("variant_id") else "") + f"&v={version}",
            })
    for sub in subtitles:
        similar = [other for other in subtitles if other["language"] == sub["language"] and other["kind"] == sub["kind"]]
        if len(similar) > 1:
            sub["label"] += f" · Track {similar.index(sub) + 1}"
    import builtin_inspection
    inventory = builtin_inspection.read_inventory(media_id) or {}
    unsupported_codecs = {"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub"}
    available_tracks = []
    for slot, track in enumerate(inventory.get("subtitles") or []):
        language = str(track.get("language") or "und")[:16]
        fallback = language.upper() + " · " + str(track.get("source") or "subtitle")
        if track.get("source") == "embedded":
            fallback += " · Track " + str(track.get("stream_index"))
            if track.get("forced"):
                fallback += " · Forced"
        label = str(track.get("title") or track.get("name") or fallback)[:200]
        codec = str(track.get("codec") or "")
        name = str(track.get("name") or "").lower()
        supported = codec not in unsupported_codecs and not name.endswith((".sub", ".sup"))
        row = {"language": language, "label": label, "supported": supported,
               "vtt_url": f"/api/media/{media_id}/built-in-subtitle/{slot}.vtt"}
        available_tracks.append(row)
    inventory_streams = {track.get("stream_index") for track in (inventory.get("subtitles") or []) if track.get("source") == "embedded"}
    for track in db.get_media_subtitles(media_id):
        variant_id = track.get("variant_id")
        stream_index = track.get("stream_index")
        if not variant_id or not track.get("is_embedded") or stream_index is None or stream_index in inventory_streams:
            continue
        kind = dual_subs.track_kind(track)
        available_tracks.append({"language": track["language"],
            "label": f"{track['language'].upper()} · Track {stream_index}" + (" · Forced" if kind == "forced" else ""),
            "supported": True, "vtt_url": f"/api/media/{media_id}/subtitle-variant/{variant_id}.vtt"})
    return jsonify({
        "ok": True,
        "url": stream_url,
        "built_in_subtitles": available_tracks,
        "subtitles": subtitles,
        "watch_position_sec": int(item.get("watch_position_sec") or 0),
        "watch_duration_sec": int(item.get("watch_duration_sec") or 0),
        "is_watched": bool(item.get("is_watched")),
    })


@bp.route("/api/media/<int:media_id>/progress", methods=["POST"])
def api_media_watch_progress(media_id: int):
    """Persist playback position and auto-mark watched at >=90% completion."""
    payload = request.get_json(silent=True) or {}
    try:
        position_sec = int(float(payload.get("position_sec") or 0))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Invalid position_sec."}), 400
    duration_raw = payload.get("duration_sec")
    duration_sec: Optional[int] = None
    if duration_raw is not None:
        try:
            duration_sec = int(float(duration_raw))
        except (TypeError, ValueError):
            duration_sec = None
    updated = db.update_watch_progress(media_id, position_sec, duration_sec=duration_sec)
    if not updated:
        return jsonify({"ok": False, "error": "Media not found."}), 404
    film_recommendations.invalidate()
    return jsonify({
        "ok": True,
        "watch_position_sec": int(updated.get("watch_position_sec") or 0),
        "watch_duration_sec": int(updated.get("watch_duration_sec") or 0),
        "is_watched": bool(updated.get("is_watched")),
    })


@bp.route("/api/media/<int:media_id>/remote-m3u", methods=["GET"])
def api_media_remote_m3u(media_id: int):
    """Generates an on-the-fly single-item .m3u with HTTP URLs for remote/mobile clients."""
    item = db.get_media_item(media_id)
    if not item:
        return ("Media not found", 404)
    base_url = request.host_url.rstrip("/")
    content, _ = _generate_m3u_content(item.get("title") or item["file_name"], [item], remote_base_url=base_url)
    safe_name = re.sub(r"[^\w\-]+", "_", (item.get("title") or "stream"))[:40]
    return Response(
        content,
        mimetype="audio/x-mpegurl",
        headers={
            "Content-Disposition": f'attachment; filename="{safe_name}.m3u"',
            "Cache-Control": "no-store",
        },
    )


@bp.route("/api/media/<int:media_id>/classification/preview", methods=["POST"])
def api_media_classification_preview(media_id: int):
    item = db.get_media_item(media_id)
    if not item:
        return jsonify({"ok": False, "error": "Media not found."}), 404
    payload = request.get_json(silent=True) or {}
    normalized_title = (payload.get("normalized_title") or "").strip() or None
    result = class_eng.classify_media(
        item.get("file_name") or "",
        item.get("parent_name") or "",
        normalized_title=normalized_title,
        learned_rules=db.get_learned_classification_rules(limit=500),
    )
    return jsonify({"ok": True, "result": result, "current_category": item.get("content_category"),
                    "classification_locked": bool(item.get("classification_locked"))})


@bp.route("/api/media/<int:media_id>/classification/apply", methods=["POST"])
def api_media_classification_apply(media_id: int):
    conflict = _domain_conflict_response(_CLASSIFICATION_CONFLICT_TASK_TYPES)
    if conflict:
        return conflict
    if not _CLASSIFICATION_WRITE_LOCK.acquire(blocking=False):
        return _classification_busy_response()
    try:
        payload = request.get_json(silent=True) or {}
        category = (payload.get("category") or "").strip().lower()
        normalized_title = (payload.get("normalized_title") or "").strip()
        note = (payload.get("note") or "Manual confirmation from Needs Review workflow").strip()
        lock = bool(payload.get("lock", True))
        learn = bool(payload.get("learn", True))
        try:
            updated = db.apply_manual_classification(
                media_id, category=category, normalized_title=normalized_title,
                note=note, lock=lock,
            )
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        if not updated:
            return jsonify({"ok": False, "error": "Media not found."}), 404
        learned_count = db.learn_classification_rules_from_item(updated, category) if learn else 0
        return jsonify({
            "ok": True,
            "item": _public_item(updated),
            "history": db.get_classification_history(media_id, 10),
            "learned_rules_added": learned_count,
            "stats": db.get_telemetry_stats(),
        })
    finally:
        _CLASSIFICATION_WRITE_LOCK.release()


@bp.route("/api/media/bulk-classification", methods=["POST"])
def api_media_bulk_classification():
    """Apply one user-confirmed category to many selected items in one call.

    Runs as a single-flight synchronous action: it registers the heavy
    ``bulk_classification`` task while it works, so it is refused with 409 while
    inventory/naming/other heavy work is active and blocks new heavy work from
    starting concurrently. Per-row failures are reported per item instead of
    failing the whole batch.
    """
    payload = request.get_json(silent=True) or {}
    raw_ids = payload.get("media_ids")
    if not isinstance(raw_ids, list) or not raw_ids:
        return jsonify({"ok": False, "error": "media_ids must be a non-empty list."}), 400
    media_ids = []
    seen = set()
    for value in raw_ids:
        try:
            mid = int(value)
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "media_ids must contain integers."}), 400
        if mid <= 0:
            return jsonify({"ok": False, "error": "media_ids must contain positive integers."}), 400
        if mid in seen:
            continue
        seen.add(mid)
        media_ids.append(mid)
    category = str(payload.get("category") or "").strip().lower()
    if category not in db.VALID_CATEGORIES - {"uncategorized"}:
        return jsonify({
            "ok": False,
            "error": "Bulk classification requires a supported content category.",
        }), 400
    max_batch = db.BULK_CLASSIFICATION_MAX_BATCH
    if len(media_ids) > max_batch:
        return jsonify({
            "ok": False,
            "error": f"Bulk classification supports at most {max_batch} items per request.",
        }), 400
    note = str(payload.get("note") or "Bulk manual classification").strip()
    lock = bool(payload.get("lock", True))
    learn = bool(payload.get("learn", True))
    include_locked = bool(payload.get("include_locked", False))

    if not _CLASSIFICATION_WRITE_LOCK.acquire(blocking=False):
        return _classification_busy_response()
    try:
        if not TASK_MGR.start(
            "bulk_classification",
            f"Classifying {len(media_ids)} item(s)...",
            total=len(media_ids),
        ):
            return jsonify({
                "ok": False,
                "error": (
                    "Bulk classification cannot run while another background task "
                    "is running. Wait for it to finish or cancel it first."
                ),
                "active_task": TASK_MGR.status(),
            }), 409
        task_id = TASK_MGR.consume_pending_task_id() or str(
            (TASK_MGR.status() or {}).get("task_id") or ""
        )
        try:
            try:
                result = db.bulk_apply_manual_classification(
                    media_ids,
                    category=category,
                    note=note,
                    lock=lock,
                    learn=learn,
                    include_locked=include_locked,
                )
                result["ok"] = True
                result["stats"] = db.get_telemetry_stats()
            except ValueError as exc:
                TASK_MGR.complete_if_active(task_id, "Bulk classification rejected.")
                return jsonify({"ok": False, "error": str(exc)}), 400
            except Exception:
                logger.exception("Bulk classification failed.")
                TASK_MGR.mark_failed(task_id, "Bulk classification failed.")
                return jsonify({"ok": False, "error": "Bulk classification failed."}), 500
            TASK_MGR.complete_if_active(
                task_id, f"Classified {result.get('updated', 0)} item(s)."
            )
            return jsonify(result)
        except BaseException:
            TASK_MGR.mark_failed(task_id, "Bulk classification interrupted.")
            raise
    finally:
        _CLASSIFICATION_WRITE_LOCK.release()


@bp.route("/api/classification/learned-rules", methods=["GET"])
def api_classification_learned_rules():
    return jsonify({"ok": True, "rules": db.get_learned_classification_rules(limit=500)})


@bp.route("/api/classification/learned-rules/sync", methods=["POST"])
def api_classification_learned_rules_sync():
    """Learn missing rules from all existing manual classifications.

    Re-reads current item fields (for example a studio filled by later
    enrichment) and only adds/updates ``classification_learned_rules``. It
    never changes media categories, locks, or classification history.
    """
    conflict = _domain_conflict_response(_CLASSIFICATION_CONFLICT_TASK_TYPES)
    if conflict:
        return conflict
    if not _CLASSIFICATION_WRITE_LOCK.acquire(blocking=False):
        return _classification_busy_response()
    try:
        summary = db.sync_learned_classification_rules_from_manual()
    except Exception:
        logger.exception("Learned-rule sync from manual classifications failed.")
        return jsonify({"ok": False, "error": "Could not learn from manual classifications."}), 500
    finally:
        _CLASSIFICATION_WRITE_LOCK.release()
    return jsonify({"ok": True, **summary})


@bp.route("/api/classification/learned-rules/preview", methods=["POST"])
def api_classification_learned_rules_preview():
    """Read-only preview of unresolved rows the learned rules would classify.

    Applying stays an explicit bulk-classification action; this endpoint never
    mutates media rows or learned rules.
    """
    payload = request.get_json(silent=True) or {}
    try:
        limit = int(payload.get("limit") or 200)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "limit must be an integer."}), 400
    limit = max(1, min(limit, 1000))
    rules = db.get_learned_classification_rules(limit=500)
    if not rules:
        return jsonify({"ok": True, "rules_available": 0, "scanned": 0, "matches": []})
    candidates = db.get_learned_rule_preview_candidates(limit=limit)
    matches = []
    for item in candidates:
        metadata = {
            "name": item.get("title") or "",
            "studio": item.get("studio") or "",
            "genres": item.get("genres") or [],
            "description": item.get("plot") or "",
            "year": item.get("year") or None,
            "tmdb_id": item.get("tmdb_id") or None,
        }
        verdict = class_eng.classify_media(
            item.get("file_name") or "",
            item.get("parent_name") or "",
            normalized_title=item.get("normalized_title") or item.get("title") or None,
            metadata=metadata,
            learned_rules=rules,
        )
        if verdict.get("classification_method") != "learned_user_rule":
            continue
        proposed = verdict.get("detected_category")
        if verdict.get("classification_status") != "classified" or not proposed:
            continue
        current = str(item.get("content_category") or "uncategorized")
        if proposed == current:
            continue
        matched_signal = next(
            (
                str(signal)
                for signal in (verdict.get("signals") or [])
                if str(signal).startswith("learned_rule:")
            ),
            "",
        )
        matches.append({
            "id": item.get("id"),
            "title": item.get("title"),
            "file_name": item.get("file_name"),
            "parent_name": item.get("parent_name"),
            "current_category": current,
            "classification_status": item.get("classification_status"),
            "proposed_category": proposed,
            "matched_rule": matched_signal,
        })
    return jsonify({
        "ok": True,
        "rules_available": len(rules),
        "scanned": len(candidates),
        "matches": matches,
    })


@bp.route("/api/classification/learned-rules/<int:rule_id>", methods=["DELETE"])
def api_classification_delete_learned_rule(rule_id: int):
    deleted = db.delete_learned_classification_rule(rule_id)
    if not deleted:
        return jsonify({"ok": False, "error": "Rule not found."}), 404
    return jsonify({"ok": True})


@bp.route("/api/media/<int:media_id>/classification/history", methods=["GET"])
def api_media_classification_history(media_id: int):
    if not db.get_media_item(media_id):
        return jsonify({"ok": False, "error": "Media not found."}), 404
    return jsonify({"ok": True, "history": db.get_classification_history(media_id)})


@bp.route("/api/media/<int:media_id>/enrich", methods=["POST"])
def api_media_enrich_single(media_id: int):
    item = db.get_media_item(media_id)
    if not item:
        return jsonify({"ok": False, "error": "Media not found."}), 404
    conflict = _domain_conflict_response(_ENRICH_CONFLICT_TASK_TYPES)
    if conflict:
        return conflict
    try:
        # Keep the current poster until a replacement has been downloaded and validated.
        settings = db.get_settings()
        probe_ready_item = _attach_cloud_stream_for_probe(item, settings)
        enriched = meta_eng.enrich_media_item(probe_ready_item, settings, preserve_category=True)
        enriched = meta_eng.apply_enrichment_category_guard(item, enriched)
        enriched["unique_key"] = item["unique_key"]
        enriched["file_name"] = item["file_name"]
        enriched["_force_meta"] = True
        db.upsert_media_item(enriched)
        meta_eng.persist_enrichment_aliases(enriched)
        if enriched.get("poster_status"):
            db.update_media_poster_state(
                media_id,
                poster_url=enriched.get("poster_url"),
                local_poster_path=enriched.get("local_poster_path"),
                status=enriched.get("poster_status"),
                error=enriched.get("poster_error"),
                source=enriched.get("poster_source") or enriched.get("metadata_source"),
                replace_url=True,
            )
        updated = db.get_media_item(media_id)
        lookup = enriched.get("_lookup") or {}
        logger.info(
            "Single-item enrichment media_id=%s provider=%s status=%s query=%s poster_status=%s",
            media_id, lookup.get("provider"), lookup.get("status"), lookup.get("query"), lookup.get("poster_status")
        )
        return jsonify({"ok": True, "item": _public_item(updated), "lookup": lookup, "stats": db.get_telemetry_stats()})
    except Exception as exc:
        db.record_media_process_event(media_id, "metadata", "failed",
                                      f"Metadata enrichment failed ({type(exc).__name__}).", source="metadata_provider")
        logger.exception("Single-item metadata enrichment failed for media_id=%s", media_id)
        return jsonify({"ok": False, "error": f"Metadata enrichment failed: {exc}"}), 500


@bp.route("/api/media/<int:media_id>/manual", methods=["POST"])
def api_media_manual_edit(media_id: int):
    payload = request.get_json(silent=True) or {}
    updated = db.update_media_manual(media_id, payload)
    if not updated:
        return jsonify({"ok": False, "error": "Media not found."}), 404
    return jsonify({"ok": True, "item": _public_item(updated), "stats": db.get_telemetry_stats()})


@bp.route("/api/media/<int:media_id>/delete-physical", methods=["POST"])
def api_media_delete_physical(media_id: int):
    """Permanently deletes a media file from Local Disk and/or TorBox Cloud and removes its DB entry."""
    payload = request.get_json(silent=True) or {}
    delete_local = bool(payload.get("delete_local", True))
    delete_remote = bool(payload.get("delete_remote", True))

    res = delete_media_physical(
        media_id,
        delete_local=delete_local,
        delete_remote=delete_remote,
        require_physical=True,
    )
    if not res.get("ok"):
        status_code = int(res.pop("status_code", 409))
        return jsonify(res), status_code
    return jsonify({**res, "stats": db.get_telemetry_stats()})


@bp.route("/api/media/<int:media_id>/watched", methods=["POST"])
def api_media_watched(media_id: int):
    payload = request.get_json(silent=True) or {}
    db.update_media_watched(media_id, int(payload.get("is_watched", 1)))
    film_recommendations.invalidate()
    return jsonify({"ok": True, "item": _public_item(db.get_media_item(media_id)), "stats": db.get_telemetry_stats()})


@bp.route("/api/media/<int:media_id>/rating", methods=["POST"])
def api_media_rating(media_id: int):
    payload = request.get_json(silent=True) or {}
    db.update_media_rating(media_id, int(payload.get("rating_star", 0)))
    film_recommendations.invalidate()
    return jsonify({"ok": True, "item": _public_item(db.get_media_item(media_id)), "stats": db.get_telemetry_stats()})


def _subtitle_sources_hint(item: Dict[str, Any]) -> str:
    """Explain which subtitle providers were tried for this category."""
    cat = str(item.get("content_category") or "").strip().lower()
    if cat == "english_adult":
        return (
            "Sources tried: local sidecars, TorBox Cloud, embedded subtitles, "
            "SubtitleDB, SubtitleCat, SubDL, and OpenSubtitles when an API key is set."
        )
    if cat == "jav":
        return (
            "Sources tried: local sidecars, TorBox Cloud, embedded subtitles, "
            "SubtitleCat, SubtitleDB, SubDL, and OpenSubtitles when an API key is set."
        )
    return (
        "Sources tried: local sidecars, TorBox Cloud, embedded subtitles, "
        "SubtitleDB, SubDL, and OpenSubtitles when an API key is set."
    )


@bp.route("/api/media/<int:media_id>/subtitle/<language>", methods=["POST"])
def api_media_subtitle_language(media_id: int, language: str):
    """Find or download exactly one requested subtitle language."""
    language = (language or "").lower().strip()
    if language not in ("en", "id"):
        return jsonify({"ok": False, "error": "Language must be en or id."}), 400
    item = db.get_media_item(media_id)
    if not item:
        return jsonify({"ok": False, "error": "Media not found."}), 404
    conflict = _domain_conflict_response(_SUBTITLE_CONFLICT_TASK_TYPES)
    if conflict:
        return conflict
    item = _restore_roxxy_manifest_provenance(item)

    usable_existing = dual_subs.filter_usable_subtitle_tracks(db.get_media_subtitles(media_id), db.CACHE_DIR)
    # A forced-only track does not satisfy "this language is available"; keep
    # searching for a full track in that case.
    existing = next((x for x in dual_subs.primary_subtitle_tracks(usable_existing)
                     if x.get("language") == language), None)
    if existing:
        return jsonify({"ok": True, "already_available": True, "subtitle": existing,
                        "item": _public_item(db.get_media_item(media_id))})

    settings = db.get_settings()
    torbox_key = (settings.get("torbox_api_key") or "").strip()
    opensubtitles_key = (settings.get("opensubtitles_api_key") or "").strip()
    subdl_key = (settings.get("subdl_api_key") or "").strip()
    diagnostics = []
    try:
        result = sub_eng.fetch_subtitle_for_language(item, language, torbox_api_key=torbox_key,
                                                     opensubtitles_api_key=opensubtitles_key,
                                                     subdl_api_key=subdl_key,
                                                     diagnostics=diagnostics)
    except sub_eng.SubtitleProviderError as exc:
        db.record_media_process_event(media_id, "subtitle", "failed",
                                      f"Subtitle provider unavailable ({type(exc).__name__}).", language=language)
        logger.warning("Subtitle provider lookup unavailable: media_id=%s language=%s (%s)",
                       media_id, language, str(exc))
        return jsonify({"ok": False, "error": str(exc),
                        "providers": sub_eng.subtitle_provider_states()}), 503
    except ValueError as exc:
        db.record_media_process_event(media_id, "subtitle", "failed",
                                      "Invalid subtitle search parameter.", language=language)
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        db.record_media_process_event(media_id, "subtitle", "failed",
                                      f"Subtitle search failed ({type(exc).__name__}).", language=language)
        logger.exception("Language-specific subtitle lookup failed: media_id=%s language=%s", media_id, language)
        return jsonify({
            "ok": False,
            "error": f"Subtitle search failed. {_subtitle_sources_hint(item)}",
            "providers": sub_eng.subtitle_provider_states(),
            "retryable": True,
        }), 500

    if not result or not result.get("subtitle_path") or result.get("subtitle_lang") != language:
        reasons = sorted(set(diagnostics)) or ["provider_no_match"]
        reason_text = ", ".join(reasons)
        db.record_media_process_event(media_id, "subtitle", "missing",
                                      f"Subtitle {language.upper()} not found. Reason: {reason_text}.",
                                      language=language)
        label = "English" if language == "en" else "Indonesian"
        hint = _subtitle_sources_hint(item)
        return jsonify({
            "ok": False,
            "language": language,
            "error": f"Subtitle {label} not found. Reason: {reason_text}. {hint}",
            "reasons": reasons,
            "providers": sub_eng.subtitle_provider_states(),
            "hint": hint,
            "retryable": True,
        }), 404

    db.upsert_media_subtitle(
        media_id, language, result["subtitle_path"], result.get("subtitle_source") or "auto",
        is_embedded=bool(result.get("is_embedded", False)),
        stream_index=result.get("stream_index"), verified=True,
        track_kind=result.get("track_kind") or dual_subs.track_kind(result),
    )
    return jsonify({"ok": True, "already_available": False, "subtitle": result,
                    "item": _public_item(db.get_media_item(media_id)), "stats": db.get_telemetry_stats()})


@bp.route("/api/media/<int:media_id>/subtitle/<language>/shift", methods=["POST"])
def api_media_subtitle_shift(media_id: int, language: str):
    """Shift a local subtitle file's timing by +/- up to 60 s, keeping one .bak."""
    language = (language or "").strip().lower()
    if language not in ("en", "id"):
        return jsonify({"ok": False, "error": "Language must be en or id."}), 400
    item = db.get_media_item(media_id)
    if not item:
        return jsonify({"ok": False, "error": "Media not found."}), 404
    conflict = _domain_conflict_response(_SUBTITLE_CONFLICT_TASK_TYPES)
    if conflict:
        return conflict
    payload = request.get_json(silent=True) or {}
    try:
        offset_ms = int(payload.get("offset_ms"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "offset_ms must be an integer."}), 400
    if offset_ms == 0 or abs(offset_ms) > subtitle_timing.MAX_SHIFT_MS:
        return jsonify({
            "ok": False,
            "error": f"offset_ms must be between -{subtitle_timing.MAX_SHIFT_MS} and {subtitle_timing.MAX_SHIFT_MS}, not 0.",
        }), 400

    track = next((row for row in db.get_media_subtitles(media_id)
                  if row.get("language") == language and row.get("verified")), None)
    if not track:
        return jsonify({"ok": False, "error": "No subtitle is available for this language yet."}), 404
    path = dual_subs.resolve_external_path(track.get("subtitle_path") or "", db.CACHE_DIR)
    if not path or path.startswith("embedded://") or not os.path.isfile(path):
        return jsonify({
            "ok": False,
            "error": "Timing can only be shifted for local subtitle files, not embedded tracks.",
        }), 409
    try:
        result = subtitle_timing.shift_subtitle_file(path, offset_ms)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except OSError as exc:
        logger.warning("Subtitle shift failed: media_id=%s language=%s (%s)", media_id, language, type(exc).__name__)
        return jsonify({"ok": False, "error": "Failed to write the subtitle file."}), 500

    db.record_media_process_event(
        media_id, "subtitle", "completed",
        f"Subtitle timing for {language.upper()} shifted {offset_ms:+d} ms.",
        language=language,
    )
    return jsonify({
        "ok": True,
        "language": language,
        "offset_ms": result["offset_ms"],
        "backup": bool(result.get("backup")),
        "item": _public_item(db.get_media_item(media_id)),
        "providers": sub_eng.subtitle_provider_states(),
    })


@bp.route("/api/media/<int:media_id>/subtitle", methods=["POST"])
def api_media_subtitle_single(media_id: int):
    item = db.get_media_item(media_id)
    if not item:
        return jsonify({"ok": False, "error": "Media not found."}), 404
    conflict = _domain_conflict_response(_SUBTITLE_CONFLICT_TASK_TYPES)
    if conflict:
        return conflict
    item = _restore_roxxy_manifest_provenance(item)

    settings = db.get_settings()
    torbox_key = (settings.get("torbox_api_key") or "").strip()
    opensubtitles_key = (settings.get("opensubtitles_api_key") or "").strip()
    subdl_key = (settings.get("subdl_api_key") or "").strip()
    diagnostics = []
    try:
        res = sub_eng.fetch_subtitle_for_item(item, torbox_api_key=torbox_key,
                                             opensubtitles_api_key=opensubtitles_key,
                                             subdl_api_key=subdl_key,
                                             diagnostics=diagnostics)
    except sub_eng.SubtitleProviderError as exc:
        db.record_media_process_event(media_id, "subtitle", "failed",
                                      f"Subtitle provider unavailable ({type(exc).__name__}).")
        logger.warning("Subtitle provider lookup unavailable: media_id=%s (%s)", media_id, str(exc))
        return jsonify({"ok": False, "error": str(exc),
                        "providers": sub_eng.subtitle_provider_states()}), 503
    if res and res.get("subtitle_path"):
        language = res.get("subtitle_lang") or "en"
        db.upsert_media_subtitle(
            media_id,
            language,
            res["subtitle_path"],
            res.get("subtitle_source") or "auto",
            is_embedded=bool(res.get("is_embedded", False)),
            stream_index=res.get("stream_index"),
            verified=True,
            track_kind=res.get("track_kind") or dual_subs.track_kind(res),
        )
        return jsonify({"ok": True, "item": _public_item(db.get_media_item(media_id)), "stats": db.get_telemetry_stats()})

    reasons = sorted(set(diagnostics)) or ["provider_no_match"]
    db.record_media_process_event(
        media_id, "subtitle", "missing",
        f"Subtitle not found. Reason: {', '.join(reasons)}.",
    )

    hint = _subtitle_sources_hint(item)
    return jsonify({
        "ok": False,
        "error": f"Subtitle not found. Reason: {', '.join(reasons)}. {hint}",
        "reasons": reasons,
        "providers": sub_eng.subtitle_provider_states(),
        "hint": hint,
        "retryable": True,
    }), 404


@bp.route("/api/media/<int:media_id>/play", methods=["POST"])
def api_media_play(media_id: int):
    item = db.get_media_item(media_id)
    if not item:
        return jsonify({"ok": False, "error": "Media not found."}), 404
    ok, msg, code = _launch_items_in_player([item], item["title"], player_override=(request.get_json(silent=True) or {}).get("player", ""))
    return (jsonify({"ok": True, "message": msg}), 200) if ok else (jsonify({"ok": False, "error": msg}), code)


@bp.route("/api/media/play-batch", methods=["POST"])
def api_media_play_batch():
    payload = request.get_json(silent=True) or {}
    media_ids = [int(x) for x in (payload.get("media_ids") or [])]
    label = (payload.get("label") or "Season Queue").strip()
    items = [it for it in (db.get_media_item(mid) for mid in media_ids) if it]
    ok, msg, code = _launch_items_in_player(items, label)
    return (jsonify({"ok": True, "message": msg}), 200) if ok else (jsonify({"ok": False, "error": msg}), code)
