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


# Build small, ordered shelves from the same complete snapshot already loaded
# for recommendations. No additional file scans or network requests.
def _viewing_shelves(items, ranked, requested, limit):
    def num(value):
        try:
            return float(value or 0)
        except (TypeError, ValueError):
            return 0

    def eligible(x):
        return (x.get("content_category") in {"general_movie","tv_show","anime","donghua","indo_movie"}
                and not num(x.get("is_adult")))

    def started(x):
        return num(x.get("watch_position_sec")) > 5

    def watched(x):
        return bool(num(x.get("is_watched")))

    def newest(rows, field):
        return sorted(rows, key=lambda x: (x.get(field) or "", x["id"]), reverse=True)

    def slim(rows, maximum=limit):
        fields = ("id title file_name content_category source_type year runtime genres rating rating_star "
                  "has_poster has_subtitle watch_position_sec watch_duration_sec is_watched created_at "
                  "updated_at last_watched_at smart_reason season_num episode_num is_adult").split()
        return [{k: x.get(k) for k in fields} for x in rows[:maximum]]

    by_id = {x["id"]: x for x in items}
    progress = newest([x for x in items if started(x) and not watched(x)
                       and (not num(x.get("watch_duration_sec")) or
                            num(x["watch_duration_sec"]) > num(x.get("watch_position_sec")) + 10)], "last_watched_at")
    history = newest([x for x in items if x.get("last_watched_at") and watched(x)], "last_watched_at")
    unseen = [x for x in items if eligible(x) and not watched(x) and not started(x)]
    scored = sorted(unseen, key=lambda x: (num(x.get("rating")), x.get("created_at") or ""), reverse=True)
    favorites = sorted([x for x in items if num(x.get("rating_star")) > 0],
                       key=lambda x: num(x["rating_star"]), reverse=True)
    like = []
    seed = ""
    for x in [h for h in history if eligible(h)][:3]:
        like = smart_engine.related_items(x, unseen, limit=limit)
        if like:
            seed = x.get("title") or "your last film"
            break
    personal = [x for x in ranked if eligible(x) and not watched(x) and not started(x)]
    preferred_ids = {x["id"] for x in personal}
    pool = personal + [x for x in scored if x["id"] not in preferred_ids]
    moods = {"Any mood": slim(pool)}
    for name, genres in [
        ("Light & easy", {"comedy","family","romance"}),
        ("Edge of your seat", {"thriller","action","crime","horror"}),
        ("Mind bending", {"mystery","sci-fi","science fiction","fantasy"}),
        ("Real stories", {"documentary","history","biography"}),
    ]:
        matches = [x for x in pool if genres.intersection(str(g).lower() for g in (x.get("genres") or []))]
        if matches:
            moods[name] = slim(matches)
    short = [x for x in pool if 0 < num(x.get("runtime")) <= 90]
    if short:
        moods["90 min or less"] = slim(short)
    saved = []
    seen = set()
    if isinstance(requested, list):
        for token in requested:
            if not isinstance(token, str):
                continue
            ident, _, date = token.partition("|")
            if ident.isascii() and ident.isdigit() and len(ident) <= 19:
                row = by_id.get(int(ident))
                if row and row["id"] not in seen and (row.get("created_at") or "") == date:
                    seen.add(row["id"])
                    saved.append(row)
    featured = {x["id"] for x in pool[:limit]}
    return dict(resume=slim(progress), recent=slim(newest(items, "created_at")), rated=slim(favorites),
                history=slim(history), seed=seed, related=slim(like), moods=moods,
                gems=slim([x for x in scored if num(x.get("rating")) >= 7.5 and x["id"] not in featured]),
                saved=slim(saved, len(saved)))


@bp.route("/api/smart/home", methods=["GET", "POST"])
def api_smart_home():
    """Personalised home rails, ranked only from local behaviour."""
    limit = _limit(request.args.get("limit"))
    profile = smart_engine.get_profile()
    items = db.query_media_items(playlist_scope="all", sort_by="newest")
    payload = smart_engine.home_payload(profile, items, limit)
    for rail in payload.get("rails") or []:
        rail["items"] = _public_items(rail.get("items") or [])
    if request.args.get("viewing") == "1":
        body = request.get_json(silent=True) or {}
        saved = body.get("saved", []) if isinstance(body, dict) else []
        ranked = next((r["items"] for r in payload.get("rails", []) if r["id"] == "for_you"), [])
        payload["viewing"] = _viewing_shelves(items, ranked, saved, limit)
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