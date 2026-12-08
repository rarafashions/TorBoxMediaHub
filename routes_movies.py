"""Movie search routes.

Only two endpoints are needed: the dedicated search engine (TMDB + Rotten
Tomatoes) and the source resolver for a chosen search result.  Credentials and
indexer URLs stay in server settings; the browser sends a text query, a numeric
TMDB id, or the title/year used as a search query - never a page URL to fetch.
"""

import threading
import time
from typing import Dict, List, Tuple

from flask import Blueprint, jsonify, request

import database_manager as db
import movie_feeds

bp = Blueprint("movies", __name__)

SEARCH_RATE_LIMIT = 20
SOURCE_RATE_LIMIT = 10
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


def _client() -> str:
    return request.remote_addr or "local"


@bp.route("/api/movies/search", methods=["GET"])
def api_movies_search():
    """Search TMDB and Rotten Tomatoes in one call."""
    if not _rate_allowed("search", SEARCH_RATE_LIMIT, _client()):
        return jsonify({
            "ok": False,
            "error": "Terlalu banyak pencarian film. Coba lagi sebentar.",
        }), 429
    settings = db.get_settings()
    try:
        payload = movie_feeds.search_movies(
            request.args.get("q") or "",
            str(settings.get("tmdb_api_key") or ""),
            limit=int(request.args.get("limit") or 24),
        )
    except (movie_feeds.MovieFeedError, ValueError) as exc:
        status = getattr(exc, "status", 400)
        return jsonify({"ok": False, "error": str(exc)}), status
    return jsonify(payload)


@bp.route("/api/movies/search/sources", methods=["POST"])
def api_movies_search_sources():
    """Resolve download sources for one dedicated-search result."""
    if not _rate_allowed("sources", SOURCE_RATE_LIMIT, _client()):
        return jsonify({
            "ok": False,
            "error": "Terlalu banyak pemeriksaan sumber film. Coba lagi sebentar.",
        }), 429
    payload = request.get_json(silent=True) or {}
    settings = db.get_settings()
    try:
        data = movie_feeds.resolve_search_sources(
            tmdb_id=payload.get("tmdb_id"),
            title=payload.get("title"),
            year=payload.get("year"),
            api_key=str(settings.get("torbox_api_key") or ""),
            tmdb_key=str(settings.get("tmdb_api_key") or ""),
            include_nzb=payload.get("nzb") is not False,
        )
    except movie_feeds.MovieFeedError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    return jsonify(data)