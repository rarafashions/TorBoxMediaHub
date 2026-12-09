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
RATE_WINDOW = 60.0
_rate: Dict[Tuple[str, str], List[float]] = {}
_rate_lock = threading.Lock()


def _rate_allowed(bucket: str, limit: int, client: str) -> bool:
    now = time.time()
    key = (bucket, client or "local")
    with _rate_lock:
        recent = [stamp for stamp in _rate.get(key, []) if now - stamp < RATE_WINDOW]
        if len(recent) >= limit:
            _rate[key] = recent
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

    ``?force=1`` re-scrapes the sources (paged feeds restart from page 1);
    ``?more=1`` appends the next batch of a paged source to the offline store.
    """
    try:
        payload = curated_films.feed_payload(
            sub_id,
            force=request.args.get("force") == "1",
            search=request.args.get("q") or "",
            more=request.args.get("more") == "1",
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
