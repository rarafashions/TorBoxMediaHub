"""Curated film feed routes (Film Kurasi).

Three endpoints: the chip/sub-category summary, the items of one sub-category
(optionally forcing a re-scrape), and the source resolver for a selected film.
The browser only ever sends a fixed sub-category id and the server-side
``film_key``; no page URL is accepted here, so these cannot become arbitrary
fetches.
"""

import threading
import time
from typing import Dict, List, Tuple

from flask import Blueprint, jsonify, request

import curated_films
import database_manager as db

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


@bp.route("/api/curated/feeds", methods=["GET"])
def api_curated_feeds():
    """The two chips and their sub-categories with stored counts."""
    return jsonify(curated_films.feeds_payload())


@bp.route("/api/curated/feeds/<sub_id>", methods=["GET"])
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
            "error": "Terlalu banyak permintaan crawl feed. Coba lagi sebentar.",
        }), 429
    try:
        payload = curated_films.feed_payload(
            sub_id,
            force=force,
            search=request.args.get("q") or "",
            more=more,
            year_from=request.args.get("year_from", 0, type=int),
            year_to=request.args.get("year_to", 0, type=int),
            rating_min=request.args.get("rating_min", 0.0, type=float),
            genre=request.args.get("genre") or "",
            genre_mode=request.args.get("genre_mode") or "or",
            duration_min=request.args.get("duration_min", 0, type=int),
            duration_max=request.args.get("duration_max", 0, type=int),
            metadata=request.args.get("metadata") or "all",
            sort_by=request.args.get("sort") or "rank",
        )
    except curated_films.CuratedFeedError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    return jsonify(payload)


@bp.route("/api/curated/feeds/<sub_id>/<film_key>/sources", methods=["GET"])
def api_curated_feed_sources(sub_id, film_key):
    """Metadata plus download sources for one curated film."""
    client = request.remote_addr or "local"
    if not _rate_allowed("sources", SOURCE_RATE_LIMIT, client):
        return jsonify({
            "ok": False,
            "error": "Terlalu banyak pemeriksaan sumber film. Coba lagi sebentar.",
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
