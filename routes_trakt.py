"""Route handlers for the Trakt surface.

All Trakt traffic and every token stays in ``trakt_client``.  The browser only
starts the PKCE sign-in, polls status, and asks for already-normalized feed
rows; it never handles a token or an arbitrary URL.
"""

from urllib.parse import urlparse

from flask import Blueprint, jsonify, redirect, request

import database_manager as db
import trakt_client as trakt

bp = Blueprint("trakt", __name__)

_ALLOWED_FEEDS = ("recommended", "watchlist", "liked")
_ALLOWED_SEARCH_TYPES = ("movie", "show")


def _redirect_uri() -> str:
    """Fixed loopback callback; only the port follows the live server."""
    settings = db.get_settings()
    configured = (settings.get(trakt.SETTING_REDIRECT_URI) or "").strip()
    if configured:
        return configured
    host = (request.host or "").strip()
    parsed = urlparse(f"//{host}" if "//" not in host else host)
    port = parsed.port or 5050
    return f"http://127.0.0.1:{port}{trakt.DEFAULT_REDIRECT_PATH}"


def _error(message: str, status: int = 400):
    return jsonify({"ok": False, "error": message}), status


@bp.route("/api/trakt/status", methods=["GET"])
def api_trakt_status():
    return jsonify({"ok": True, **trakt.connection_status()})


@bp.route("/api/trakt/device/start", methods=["POST"])
def api_trakt_start():
    """Begin PKCE sign-in: return the authorize URL for the browser to open."""
    try:
        redirect_uri = _redirect_uri()
        result = trakt.start_pending(redirect_uri, force_login=True)
    except trakt.TraktError as exc:
        return _error(str(exc), exc.status)
    return jsonify({"ok": True, "authorize_url": result["authorize_url"]})


@bp.route("/api/trakt/callback", methods=["GET"])
def api_trakt_callback():
    """Trakt redirects here with ``code`` and ``state``; exchange then redirect."""
    error = (request.args.get("error") or "").strip()
    if error:
        return redirect("/?trakt=error&reason=denied")
    code = (request.args.get("code") or "").strip()
    state = (request.args.get("state") or "").strip()
    pending = trakt.take_pending(state)
    if not pending:
        return redirect("/?trakt=error&reason=state")
    if not code:
        return redirect("/?trakt=error&reason=code")
    try:
        trakt.exchange_code(code, pending["verifier"], pending["redirect_uri"])
        username = trakt.fetch_username()
        if username:
            trakt.store_username(username)
    except trakt.TraktError as exc:
        return redirect(f"/?trakt=error&reason={exc.code or 'exchange'}")
    return redirect("/?trakt=connected")


@bp.route("/api/trakt/disconnect", methods=["POST"])
def api_trakt_disconnect():
    trakt.revoke_and_clear()
    return jsonify({"ok": True, **trakt.connection_status()})


@bp.route("/api/trakt/feeds", methods=["GET"])
def api_trakt_feeds():
    """Normalized rows for one Trakt surface: recommended|watchlist|liked."""
    kind = (request.args.get("feed") or "recommended").strip().lower()
    if kind not in _ALLOWED_FEEDS:
        return _error("Feed Trakt tidak dikenal.", 400)
    try:
        limit = min(max(int(request.args.get("limit") or 40), 1), 100)
    except (TypeError, ValueError):
        limit = 40
    try:
        rows = trakt.feed_rows(kind, limit)
    except trakt.TraktError as exc:
        status = exc.status
        return jsonify({
            "ok": False,
            "error": str(exc),
            "code": exc.code,
            "connected": status != 401,
        }), status
    return jsonify({"ok": True, "feed": kind, "count": len(rows), "results": rows})


@bp.route("/api/trakt/search", methods=["GET"])
def api_trakt_search():
    """Search Trakt by title without exposing the upstream API to the browser."""
    query = (request.args.get("q") or "").strip()
    media_type = (request.args.get("type") or "movie").strip().lower()
    if len(query) < 2:
        return _error("Kata pencarian Trakt minimal 2 karakter.", 400)
    if media_type not in _ALLOWED_SEARCH_TYPES:
        return _error("Jenis pencarian Trakt tidak dikenal.", 400)
    try:
        limit = min(max(int(request.args.get("limit") or 20), 1), 50)
    except (TypeError, ValueError):
        limit = 20
    try:
        rows = trakt.search_media(query, media_type, limit)
    except trakt.TraktError as exc:
        return jsonify({"ok": False, "error": str(exc), "code": exc.code}), exc.status
    return jsonify({"ok": True, "query": query, "type": media_type, "count": len(rows), "results": rows})


@bp.route("/api/trakt/sync", methods=["POST"])
def api_trakt_sync():
    """Explicitly sync watched local Library items to Trakt history."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("Payload sinkronisasi Trakt tidak valid.", 400)
    scope = payload.get("scope", "watched")
    if scope not in ("watched", "two_way"):
        return _error("Scope sinkronisasi Trakt tidak dikenal.", 400)
    try:
        result = (
            trakt.sync_watched_two_way()
            if scope == "two_way"
            else trakt.sync_watched_library()
        )
    except trakt.TraktError as exc:
        return jsonify({"ok": False, "error": str(exc), "code": exc.code}), exc.status
    return jsonify({"ok": True, "scope": scope, **result})


@bp.route("/api/trakt/list", methods=["GET"])
def api_trakt_list():
    """Items of one liked personal list, by owner slug and list slug."""
    user = (request.args.get("user") or "").strip()
    slug = (request.args.get("slug") or "").strip()
    if not user or not slug:
        return _error("Parameter user dan slug wajib diisi.", 400)
    # Slugs come from the liked-lists feed; keep them to a safe alphabet so a
    # caller cannot smuggle path traversal into the Trakt API URL.
    safe = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")
    if not (set(user) <= safe and set(slug) <= safe):
        return _error("Slug daftar tidak valid.", 400)
    try:
        limit = min(max(int(request.args.get("limit") or 100), 1), 100)
    except (TypeError, ValueError):
        limit = 100
    try:
        rows = trakt.fetch_list_items(user, slug, limit)
    except trakt.TraktError as exc:
        return jsonify({"ok": False, "error": str(exc), "code": exc.code}), exc.status
    return jsonify({"ok": True, "count": len(rows), "results": rows})
