"""Curated film feed routes (Film Kurasi).

Three endpoints: the chip/sub-category summary, the items of one sub-category
(optionally forcing a re-scrape), and the source resolver for a selected film.
The browser only ever sends a fixed sub-category id and the server-side
``film_key``; no page URL is accepted here, so these cannot become arbitrary
fetches.
"""

import threading
import time
from typing import Dict, List, Optional, Tuple

from flask import Blueprint, jsonify, request

import curated_films
import database_manager as db
import discovery_catalog as catalog
import film_recommendations
from adult_service import annotate_title_library

bp = Blueprint("curated_films", __name__)

SOURCE_RATE_LIMIT = 12
CRAWL_RATE_LIMIT = 6
RATE_WINDOW = 60.0
_RATE_PRUNE_THRESHOLD = 128
_rate: Dict[Tuple[str, str], List[float]] = {}
_rate_lock = threading.Lock()


def _rate_allowed(bucket: str, limit: int, client: str) -> bool:
    now = time.time()
    key = (bucket, client or "local")
    with _rate_lock:
        if len(_rate) > _RATE_PRUNE_THRESHOLD:
            # Drop expired buckets so one-off clients cannot grow this map forever.
            for stored_key, stamps in list(_rate.items()):
                fresh = [stamp for stamp in stamps if now - stamp < RATE_WINDOW]
                if fresh:
                    _rate[stored_key] = fresh
                else:
                    _rate.pop(stored_key, None)
        recent = [stamp for stamp in _rate.get(key, []) if now - stamp < RATE_WINDOW]
        if len(recent) >= limit:
            if recent:
                _rate[key] = recent
            else:
                _rate.pop(key, None)
            return False
        recent.append(now)
        _rate[key] = recent
        return True


def _reset_rate_limit() -> None:
    with _rate_lock:
        _rate.clear()


def _recommendation_limit(default: int = film_recommendations.LIMIT_DEFAULT) -> int:
    """Validated ``limit`` value; raises ``ValueError`` for a bad query value."""
    return film_recommendations.parse_limit(request.args.get("limit"), default=default)


def _invalid_limit_response():
    return jsonify({"ok": False, "error": "Invalid parameter: limit."}), 400


@bp.route("/api/curated/feeds", methods=["GET"])
def api_curated_feeds():
    """The two chips and their sub-categories with stored counts."""
    return jsonify(curated_films.feeds_payload())


@bp.route("/api/curated/feeds/<sub_id>", methods=["POST"])
def api_curated_feed_items(sub_id):
    """Items for one sub-category.

    ``?force=1`` re-scrapes the sources (paged feeds refresh the first batch's
    metadata); ``?more=1`` appends the next batch of a paged source to the
    offline store. Both trigger network crawls, so they share a per-client rate
    limit (``CRAWL_RATE_LIMIT``) on top of the per-sub-category build lock.
    """
    force = request.args.get("force") == "1"
    more = request.args.get("more") == "1"
    if (force or more) and not _rate_allowed("crawl", CRAWL_RATE_LIMIT, request.remote_addr or "local"):
        return jsonify({
            "ok": False,
            "error": "Too many feed crawl requests. Try again in a moment.",
        }), 429

    # Filter params — validated; invalid values are rejected, not silently ignored.
    valid_sorts = {
        "rank", "rating_desc", "rating_asc", "year_desc", "year_asc",
        "title_asc", "title_desc", "duration_desc", "duration_asc",
        "added_desc", "metadata_desc", "recommended",
    }
    valid_metadata = {"all", "complete", "incomplete", "poster", "no_poster"}

    def _int_arg(name: str, default: int = 0) -> Optional[int]:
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
        page = max(1, _int_arg("page", 1))
        per_page = min(200, max(1, _int_arg("per_page", 48)))
    except ValueError as exc:
        return jsonify({"ok": False, "error": f"Invalid parameter: {exc.args[0]}."}), 400
    sort_by = request.args.get("sort") or "rank"
    metadata = request.args.get("metadata") or "all"
    if sort_by not in valid_sorts:
        return jsonify({"ok": False, "error": f"Invalid sort: {sort_by}."}), 400
    if metadata not in valid_metadata:
        return jsonify({"ok": False, "error": f"Invalid metadata filter: {metadata}."}), 400

    try:
        payload = curated_films.feed_payload(
            sub_id,
            force=force,
            search=request.args.get("q") or "",
            more=more,
            year_from=year_from,
            year_to=year_to,
            rating_min=rating_min,
            genre=request.args.get("genre") or "",
            genre_mode=request.args.get("genre_mode") or "or",
            duration_min=duration_min,
            duration_max=duration_max,
            metadata=metadata,
            director=request.args.get("director") or "",
            cast=request.args.get("cast") or "",
            sort_by=sort_by,
            page=page,
            per_page=per_page,
        )
    except curated_films.CuratedFeedError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    sub = curated_films.sub_definition(sub_id)
    category = str((sub or {}).get("category") or "general_movie")
    items = annotate_title_library(payload.get("items") or [], category)
    items = catalog.normalize_items(
        items,
        source_key=f"curated:{sub_id}",
        source_kind="curated",
        category=category,
        media_type="movie",
    )
    payload["items"] = items
    result = payload.get("result") if isinstance(payload.get("result"), dict) else {}
    return jsonify(catalog.response(
        items,
        page=int(result.get("page") or 1),
        has_more=bool(result.get("has_more", payload.get("has_more"))),
        providers=list(payload.get("providers") or []),
        warnings=list(payload.get("warnings") or []),
        cache=catalog.cache_state(built_at=str(payload.get("built_at") or "")),
        **{key: value for key, value in payload.items() if key not in {
            "ok", "items", "page", "has_more", "providers", "warnings",
        }},
    ))


@bp.route("/api/curated/feeds/<sub_id>/<film_key>/similar", methods=["GET"])
def api_curated_feed_similar(sub_id, film_key):
    """Similar films from the stored catalog (local scoring, no crawl)."""
    try:
        limit = _recommendation_limit()
    except ValueError:
        return _invalid_limit_response()
    try:
        payload = film_recommendations.curated_similar(sub_id, film_key, limit=limit)
    except curated_films.CuratedFeedError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    return jsonify(payload)


@bp.route("/api/curated/feeds/<sub_id>/next-to-watch", methods=["GET"])
def api_curated_next_to_watch(sub_id):
    """Unwatched catalog queue built from the on-demand taste profile."""
    try:
        limit = _recommendation_limit(8)
    except ValueError:
        return _invalid_limit_response()
    try:
        payload = film_recommendations.curated_next_to_watch(sub_id, limit=limit)
    except curated_films.CuratedFeedError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    return jsonify(payload)


@bp.route("/api/curated/feeds/<sub_id>/<film_key>/sources", methods=["POST"])
def api_curated_feed_sources(sub_id, film_key):
    """Metadata plus download sources for one curated film."""
    client = request.remote_addr or "local"
    if not _rate_allowed("sources", SOURCE_RATE_LIMIT, client):
        return jsonify({
            "ok": False,
            "error": "Too many film source checks. Try again in a moment.",
        }), 429
    settings = db.get_settings()
    try:
        payload = curated_films.resolve_item_sources(
            sub_id,
            film_key,
            str(settings.get("torbox_api_key") or ""),
            tmdb_key=str(settings.get("tmdb_api_key") or ""),
            include_nzb=request.args.get("nzb") != "0",
        )
    except curated_films.CuratedFeedError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    return jsonify(payload)
