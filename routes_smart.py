"""Route handlers for the local smart-recommendation surface.

Every endpoint here reads only local library state.  Nothing is downloaded, no
provider page is fetched, and no API key ever leaves the server.
"""

from flask import Blueprint, jsonify, request

import database_manager as db
import smart_engine

bp = Blueprint("smart", __name__)

MIN_LIMIT = 4
MAX_LIMIT = smart_engine.MAX_LIMIT


def _limit(value, default=smart_engine.DEFAULT_LIMIT):
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(MIN_LIMIT, min(MAX_LIMIT, number))


@bp.route("/api/smart/profile", methods=["GET"])
def api_smart_profile():
    """Affinity summary from watch progress, ratings, searches and manual fixes."""
    profile = smart_engine.get_profile(force=request.args.get("force") == "1")
    payload = smart_engine.profile_public(profile)
    favorites = smart_engine.adult_favorites(profile)
    payload.update(
        {
            "ok": True,
            "adult_favorites": favorites,
            "has_adult_signals": bool(favorites.get("has_signals")),
        }
    )
    return jsonify(payload)


@bp.route("/api/smart/home", methods=["GET"])
def api_smart_home():
    """Personalised home rails, ranked only from local behaviour."""
    limit = _limit(request.args.get("limit"))
    profile = smart_engine.get_profile()
    items = db.query_media_items(playlist_scope="all", sort_by="newest")
    payload = smart_engine.home_payload(profile, items, limit)
    for rail in payload.get("rails") or []:
        rail["items"] = _public_items(rail.get("items") or [])
    payload["ok"] = True
    return jsonify(payload)


@bp.route("/api/media/<int:media_id>/related", methods=["GET"])
def api_media_related(media_id):
    """Related Library titles for one row, ranked only from local behaviour."""
    seed = db.get_media_item(int(media_id))
    if not seed:
        return jsonify({"ok": False, "error": "Media not found."}), 404
    limit = _limit(request.args.get("limit"))
    items = db.query_media_items(playlist_scope="all", sort_by="newest")
    library = smart_engine.related_items(seed, items, limit=limit)
    return jsonify(
        {
            "ok": True,
            "seed": _public_item(seed),
            "library": _public_items(library),
            "library_count": len(library),
        }
    )