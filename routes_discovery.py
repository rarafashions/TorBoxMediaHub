"""Route handlers for the discovery surface."""

from environment import get_environment_info as _get_environment_info
from flask import Blueprint, abort, jsonify, request, send_file
from import_policy import _import_origin_label, _release_quality_score, _sanitize_import_metadata, _sanitize_import_subtitles
from requests.exceptions import RequestException, Timeout
from search_providers import _sanitize_error_text, _search_public_nzb_candidates, _search_public_torrent_candidates, _search_universal_torrent_candidates
from task_state import TASK_MGR
from torbox_api import TORBOX_API_BASE, _check_torbox_cached_hashes, _get_torbox_user_info, delete_torbox_cloud_item
from torbox_monitor import TORBOX_MONITOR
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Tuple
from media_payloads import _public_items
from download_service import DownloadRequestError, attach_request_envelope, standardize_source
from adult_service import annotate_title_library
from urllib.parse import quote_plus, urljoin, urlparse
from werkzeug.exceptions import HTTPException
import adult_nzb_discovery as adult_nzb
import database_manager as db
import discovery_catalog as catalog
import discovery_indexers as disc_idx
import discovery_sources
import dns_pin
import hashlib
import json
import logging
import metadata_engine as meta_eng
import os
import re
import requests
import threading
import time

bp = Blueprint("discovery", __name__)
logger = logging.getLogger("app")


@bp.route("/api/discover/providers", methods=["GET"])
def api_discover_providers():
    """Discovery-indexer health and configuration, without any credential."""
    return jsonify(disc_idx.provider_health_payload())


@bp.route("/api/bootstrap", methods=["GET"])
def api_bootstrap():
    db.verify_subtitle_files()
    pl_scope = request.args.get("playlist_scope", "unassigned")
    try:
        limit = int(request.args.get("limit") or 0)
    except (TypeError, ValueError):
        limit = 0
    if limit > 0:
        limit = min(limit, 500)
    else:
        limit = None
    try:
        offset = max(int(request.args.get("offset") or 0), 0)
    except (TypeError, ValueError):
        offset = 0

    filters = {
        "search": request.args.get("search", ""),
        "source": request.args.get("source", "all"),
        "meta_status": request.args.get("meta_status", "all"),
        "sub_status": request.args.get("sub_status", "all"),
        "category": request.args.get("category", "all"),
        "watched_status": request.args.get("watched_status", "all"),
        "genre": request.args.get("genre", ""),
        "playlist_scope": pl_scope,
        "classification_status": request.args.get("classification_status", "all"),
    }
    items = db.query_media_items(
        **filters,
        sort_by=request.args.get("sort_by", "newest"),
        limit=limit,
        offset=offset,
    )
    _attach_subtitle_track_summaries(items)
    total = db.count_media_items(**filters) if limit is not None else len(items)
    has_more = (offset + len(items)) < total
    masked = db.get_masked_settings()
    try:
        scan_paths = json.loads(masked.get("local_scan_paths") or "[]")
    except (ValueError, TypeError):
        scan_paths = []
    if not isinstance(scan_paths, list):
        scan_paths = []
    return jsonify(
        {
            "ok": True,
            "version": APP_VERSION,
            "env": _get_environment_info(),
            "setup": {
                "has_torbox_api_key": bool(masked.get("has_torbox_api_key")),
                "has_tmdb_api_key": bool(masked.get("has_tmdb_api_key")),
                "has_tpdb_api_key": bool(masked.get("has_tpdb_api_key")),
                "local_folders_count": len([p for p in scan_paths if str(p or "").strip()]),
            },
            "stats": db.get_telemetry_stats(),
            "items": _public_items(items),
            "playlists": _public_playlists(db.get_all_playlists()),
            "marks": db.get_media_tombstone_marks(),
            "task": TASK_MGR.status(),
            "total": total,
            "limit": limit,
            "offset": offset,
            "has_more": has_more,
            "next_offset": (offset + len(items)) if has_more else None,
        }
    )


@bp.route("/api/discover", methods=["GET"])
def api_discover():
    """Catalog feeds for the four categories Roxxy has no good feed for.

    JAV, English Adult and Indo discovery/search deliberately live in Roxxy;
    this endpoint rejects them instead of keeping a second implementation.
    """
    category = (request.args.get("category") or "general_movie").strip().lower()
    if category not in DISCOVERY_CATEGORIES:
        return jsonify({
            "ok": False,
            "error": (
                "Discovery only supports General Movie, TV Show, Anime, and Donghua. "
                "Use Video Feeds for JAV, English Adult, and Indo."
            ),
        }), 400
    feed = (request.args.get("feed") or "trending").strip().lower()
    query = (request.args.get("query") or "").strip()
    try:
        limit = min(max(int(request.args.get("limit") or 50), 1), 50)
    except ValueError:
        limit = 50
    try:
        offset = max(int(request.args.get("offset") or 0), 0)
    except ValueError:
        offset = 0

    # v2: rows carry the Library annotation (Fase 13 E2), so an old cached entry
    # without it must never be served after this deploy.
    cache_key = f"v2:{category}:{feed}:{query.lower()}:{limit}:{offset}"
    now_ts = time.time()
    with _DISCOVER_CACHE_LOCK:
        cached_entry = _DISCOVER_CACHE.get(cache_key)
        if cached_entry and (now_ts - cached_entry[0]) <= DISCOVER_CACHE_TTL:
            cached_results = cached_entry[1]
            return jsonify(catalog.response(
                cached_results,
                page=offset // limit + 1,
                has_more=cached_entry[2],
                cache=catalog.cache_state(hit=True, ttl=DISCOVER_CACHE_TTL),
                category=category,
                feed=feed,
                count=len(cached_results),
                results=cached_results,
                offset=offset,
                limit=limit,
                cached=True,
            ))

    settings = db.get_settings()
    tmdb_key = (settings.get("tmdb_api_key") or "").strip()
    results: List[Dict[str, Any]] = []
    discover_errors: List[Dict[str, Any]] = []
    has_more = False

    try:
        # 1. GENERAL MOVIE & TV SHOW (TMDb paginated in provider-sized batches)
        if category in ("general_movie", "tv_show"):
            if not tmdb_key:
                return jsonify({
                    "ok": False,
                    "error": (
                        "TMDb API Key is not configured. Open Settings > TMDb API Key (v3), "
                        "then save the key from your TMDb account."
                    ),
                }), 400

            mtype = "tv" if category == "tv_show" else "movie"
            if query:
                url = f"https://api.themoviedb.org/3/search/{mtype}"
                base_params: Dict[str, Any] = {"api_key": tmdb_key, "query": query, "include_adult": "false"}
            elif feed == "popular":
                url = f"https://api.themoviedb.org/3/{mtype}/popular"
                base_params = {"api_key": tmdb_key}
            elif feed == "top_rated":
                url = f"https://api.themoviedb.org/3/{mtype}/top_rated"
                base_params = {"api_key": tmdb_key}
            else:
                url = f"https://api.themoviedb.org/3/trending/{mtype}/week"
                base_params = {"api_key": tmdb_key}

            page_size = 20
            page = offset // page_size + 1
            skip_on_page = offset % page_size
            total_pages = page
            tmdb_page_limit = 500
            while len(results) < limit and page <= tmdb_page_limit:
                page_params = {**base_params, "page": page}
                r = meta_eng.HTTP_SESSION.get(url, params=page_params, timeout=12)
                if r.status_code != 200:
                    discover_errors.append({
                        "provider": "tmdb",
                        "endpoint": f"search/{mtype}",
                        "http_status": int(r.status_code),
                    })
                    break
                payload = r.json()
                rows = payload.get("results") or []
                # TMDb rejects page numbers above 500, even when total_pages
                # reports a larger result count.
                total_pages = min(tmdb_page_limit, max(1, int(payload.get("total_pages") or 1)))
                if not rows:
                    break

                page_rows = rows[skip_on_page:]
                skip_on_page = 0
                for row_index, row in enumerate(page_rows):
                    row_id = row.get("id")
                    title_val = row.get("title") or row.get("name") or ""
                    date_val = row.get("release_date") or row.get("first_air_date") or ""
                    year_val = int(date_val[:4]) if len(date_val) >= 4 and date_val[:4].isdigit() else None
                    poster_path = row.get("poster_path")
                    results.append(
                        {
                            "id": f"tmdb:{row_id}",
                            "tmdb_id": row_id,
                            "anilist_id": None,
                            "title": title_val,
                            "year": year_val,
                            "rating": round(float(row.get("vote_average") or 0), 1),
                            "poster_url": f"https://image.tmdb.org/t/p/w342{poster_path}" if poster_path else "",
                            "overview": (row.get("overview") or "")[:240],
                            "category": category,
                            "search_query": title_val,
                        }
                    )
                    if len(results) >= limit:
                        has_more = row_index < len(page_rows) - 1 or page < total_pages
                        break

                if len(results) >= limit or page >= total_pages:
                    break
                page += 1

        # 2. ANIME & DONGHUA (AniList GraphQL provider-sized batches)
        elif category in ("anime", "donghua"):
            country_code = "CN" if category == "donghua" else "JP"
            sort_enum = "SEARCH_MATCH" if query else (
                "SCORE_DESC" if feed == "top_rated" else (
                    "POPULARITY_DESC" if feed == "popular" else "TRENDING_DESC"
                )
            )
            gql = """
            query ($search: String, $country: CountryCode, $sort: [MediaSort], $perPage: Int, $page: Int) {
              Page(page: $page, perPage: $perPage) {
                pageInfo { hasNextPage }
                media(type: ANIME, search: $search, countryOfOrigin: $country, sort: $sort, isAdult: false) {
                  id
                  title { romaji english }
                  seasonYear
                  averageScore
                  episodes
                  description(asHtml: false)
                  coverImage { large }
                }
              }
            }
            """
            per_page = 50
            page_no = offset // per_page + 1
            skip_on_page = offset % per_page
            while len(results) < limit:
                variables: Dict[str, Any] = {
                    "country": country_code,
                    "sort": [sort_enum],
                    "perPage": per_page,
                    "page": page_no,
                }
                if query:
                    variables["search"] = query
                r = meta_eng.HTTP_SESSION.post(
                    "https://graphql.anilist.co",
                    json={"query": gql, "variables": variables},
                    timeout=12,
                )
                if r.status_code != 200:
                    discover_errors.append({
                        "provider": "anilist",
                        "endpoint": "graphql",
                        "http_status": int(r.status_code),
                    })
                    break
                page_data = (r.json().get("data") or {}).get("Page") or {}
                media_list = page_data.get("media") or []
                page_rows = media_list[skip_on_page:]
                skip_on_page = 0
                has_next_page = bool((page_data.get("pageInfo") or {}).get("hasNextPage"))
                for row_index, m in enumerate(page_rows):
                    t_obj = m.get("title") or {}
                    title_val = t_obj.get("english") or t_obj.get("romaji") or ""
                    score = m.get("averageScore")
                    desc_clean = re.sub(r"<[^>]+>", "", m.get("description") or "")[:240]
                    results.append(
                        {
                            "id": f"anilist:{m.get('id')}",
                            "tmdb_id": None,
                            "anilist_id": m.get("id"),
                            "title": title_val,
                            "year": m.get("seasonYear"),
                            "rating": round(float(score) / 10.0, 1) if score else 0.0,
                            "episodes": m.get("episodes"),
                            "poster_url": (m.get("coverImage") or {}).get("large") or "",
                            "overview": desc_clean,
                            "category": category,
                            "search_query": title_val,
                        }
                    )
                    if len(results) >= limit:
                        has_more = row_index < len(page_rows) - 1 or has_next_page
                        break
                if len(results) >= limit or not has_next_page:
                    break
                page_no += 1

        final_results = results[:limit]
        # One canonical row shape for every Discovery surface (Fase 12.1).
        # The provider keys stay untouched; the cache stores the normalized
        # rows so a cache hit returns the same shape as a fresh crawl.
        normalized = catalog.normalize_items(
            final_results, source_key="mainstream", source_kind="catalog"
        )
        # Fase 13 E2: Film & Serial states its real Library badge. Annotate
        # before the cache so a cache hit returns the annotated rows too.
        normalized = annotate_title_library(normalized, category)
        if discover_errors and final_results:
            # Keep a continuation button after a transient failure mid-page;
            # the next request retries from the number of results already shown.
            has_more = True
        if not discover_errors:
            with _DISCOVER_CACHE_LOCK:
                _DISCOVER_CACHE[cache_key] = (time.time(), normalized, has_more)
                if len(_DISCOVER_CACHE) > 80:
                    oldest_key = next(iter(_DISCOVER_CACHE))
                    del _DISCOVER_CACHE[oldest_key]

        if not final_results and discover_errors:
            # A rejected key or an unreachable provider is not an empty catalog.
            failure = discover_errors[0]
            return jsonify(catalog.failure(
                _discover_failure_message(failure),
                page=offset // limit + 1,
                provider=failure.get("provider"),
                http_status=failure.get("http_status"),
                category=category,
                feed=feed,
                count=0,
                results=[],
                offset=offset,
                limit=limit,
                has_more=False,
            ))

        return jsonify(catalog.response(
            normalized,
            page=offset // limit + 1,
            has_more=has_more,
            cache=catalog.cache_state(ttl=DISCOVER_CACHE_TTL),
            category=category,
            feed=feed,
            count=len(normalized),
            results=normalized,
            offset=offset,
            limit=limit,
        ))
    except Exception as exc:
        return jsonify(catalog.failure(f"Could not reach the Discovery source: {exc}")), 500


# --------------------------- TMDb Top 10 home rails ------------------------

TOP10_PROVIDERS: Dict[str, Dict[str, Any]] = {
    "netflix": {"provider_id": 8, "name": "Netflix"},
    "prime_video": {"provider_id": 9, "name": "Prime Video"},
}

TOP10_LIMIT = 10
TOP10_PROVIDER_TAKE = 5  # five movies + five series keeps both media types visible

_TOP10_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_TOP10_CACHE_LOCK = threading.Lock()


def _top10_item(row: Dict[str, Any], mtype: str, provider_key: str = "") -> Dict[str, Any]:
    """Map one TMDb discover row to the shape Discovery cards already consume."""
    row_id = row.get("id")
    date_val = row.get("release_date") or row.get("first_air_date") or ""
    year_val = int(date_val[:4]) if len(date_val) >= 4 and date_val[:4].isdigit() else None
    poster_path = row.get("poster_path")
    title_val = row.get("title") or row.get("name") or ""
    item = {
        "id": f"tmdb:{mtype}:{row_id}",
        "tmdb_id": row_id,
        "anilist_id": None,
        "media_type": mtype,
        "title": title_val,
        "year": year_val,
        "rating": round(float(row.get("vote_average") or 0), 1),
        "poster_url": f"https://image.tmdb.org/t/p/w342{poster_path}" if poster_path else "",
        "overview": (row.get("overview") or "")[:240],
        "category": "tv_show" if mtype == "tv" else "general_movie",
        "search_query": title_val,
        "popularity": float(row.get("popularity") or 0),
    }
    if provider_key:
        item["provider"] = provider_key
        item["provider_name"] = TOP10_PROVIDERS[provider_key]["name"]
    return item


def _top10_fetch(
    api_key: str,
    mtype: str,
    provider_key: str = "",
    provider_id: int = 0,
    region: str = "US",
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Fetch one TMDb discover page; failures are returned, never disguised as empty."""
    params: Dict[str, Any] = {
        "api_key": api_key,
        "include_adult": "false",
        "sort_by": "popularity.desc",
        "vote_count.gte": 25,
        "page": 1,
    }
    if provider_id:
        params.update({
            "watch_region": region,
            "with_watch_providers": str(provider_id),
            "with_watch_monetization_types": "flatrate",
        })
    try:
        response = meta_eng.HTTP_SESSION.get(
            f"https://api.themoviedb.org/3/discover/{mtype}",
            params=params,
            timeout=12,
        )
    except RequestException as exc:
        return [], [{
            "provider": "tmdb",
            "http_status": 0,
            "endpoint": f"discover/{mtype}",
            "message": str(exc)[:160],
        }]
    if response.status_code != 200:
        return [], [{
            "provider": "tmdb",
            "http_status": int(response.status_code),
            "endpoint": f"discover/{mtype}",
        }]
    try:
        rows = (response.json() or {}).get("results") or []
    except ValueError:
        return [], [{
            "provider": "tmdb",
            "http_status": int(response.status_code),
            "endpoint": f"discover/{mtype}",
            "message": "Invalid JSON",
        }]
    return [_top10_item(row, mtype, provider_key) for row in rows], []


def _top10_general(api_key: str, mtype: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    items, failures = _top10_fetch(api_key, mtype)
    for entry in items:
        entry.pop("popularity", None)
    return items[:TOP10_LIMIT], failures


def _top10_provider(
    api_key: str, provider_key: str, region: str
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    provider = TOP10_PROVIDERS[provider_key]
    movie_items, movie_failures = _top10_fetch(
        api_key, "movie", provider_key, provider["provider_id"], region
    )
    tv_items, tv_failures = _top10_fetch(
        api_key, "tv", provider_key, provider["provider_id"], region
    )
    # TMDb's movie and TV popularity scales are not directly comparable, so a
    # straight merge can let one medium fill every slot. Five of each keeps the
    # rail a genuine movie + series mix, then TMDb popularity orders those ten.
    picks = movie_items[:TOP10_PROVIDER_TAKE] + tv_items[:TOP10_PROVIDER_TAKE]
    picks.sort(key=lambda entry: entry.get("popularity") or 0, reverse=True)
    for entry in picks:
        entry.pop("popularity", None)
    return picks[:TOP10_LIMIT], movie_failures + tv_failures


def _build_top10_payload(api_key: str, region: str) -> Dict[str, Any]:
    loaders = {
        "general_movies": lambda: _top10_general(api_key, "movie"),
        "tv_shows": lambda: _top10_general(api_key, "tv"),
        "netflix": lambda: _top10_provider(api_key, "netflix", region),
        "prime_video": lambda: _top10_provider(api_key, "prime_video", region),
    }
    section_order = [
        ("general_movies", "Top 10 General Movies", "TMDb · most popular movies", None),
        ("tv_shows", "Top 10 TV Show", "TMDb · most popular series", None),
        ("netflix", "Top 10 Netflix", f"Movies & series · region {region}", "netflix"),
        ("prime_video", "Top 10 Prime Video", f"Movies & series · region {region}", "prime_video"),
    ]

    results: Dict[str, List[Dict[str, Any]]] = {}
    failures: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        future_map = {pool.submit(loaders[key]): key for key, _t, _n, _p in section_order}
        for future in as_completed(future_map):
            key = future_map[future]
            try:
                items, section_failures = future.result()
            except Exception as exc:  # one bad section must not blank the home page
                items, section_failures = [], [{
                    "provider": "tmdb",
                    "http_status": 0,
                    "message": str(exc)[:160],
                }]
            results[key] = items
            failures.extend({**failure, "section": key} for failure in section_failures)

    sections = []
    for key, title, note, provider_key in section_order:
        provider = TOP10_PROVIDERS[provider_key] if provider_key else None
        sections.append({
            "key": key,
            "title": title,
            "note": note,
            "category": "mixed" if provider else ("tv_show" if key == "tv_shows" else "general_movie"),
            "provider": provider,
            "items": results.get(key, []),
        })
    return {"ok": True, "region": region, "sections": sections, "errors": failures}


@bp.route("/api/discover/top10", methods=["GET"])
def api_discover_top10():
    """Four TMDb Top 10 rails for the GUI v6 home page.

    The provider rails are popularity-ranked titles that TMDb reports as
    flatrate-streaming in the requested region. TMDb has no official provider
    Top 10, so this is explicitly "most popular on that provider", not a
    Netflix/Prime editorial chart.
    """
    region = (request.args.get("region") or "US").strip().upper()
    if not re.fullmatch(r"[A-Z]{2}", region):
        return jsonify({
            "ok": False,
            "error": "Region must be a two-letter country code, such as US.",
        }), 400

    cache_key = f"top10:{region}"
    now_ts = time.time()
    with _TOP10_CACHE_LOCK:
        cached_entry = _TOP10_CACHE.get(cache_key)
        if cached_entry and (now_ts - cached_entry[0]) <= DISCOVER_CACHE_TTL:
            payload = dict(cached_entry[1])
            payload["cached"] = True
            return jsonify(payload)

    settings = db.get_settings()
    tmdb_key = (settings.get("tmdb_api_key") or "").strip()
    if not tmdb_key:
        return jsonify({
            "ok": False,
            "error": (
                "TMDb API Key is not configured. Open Settings > TMDb API Key (v3), "
                "then save the key from your TMDb account."
            ),
        }), 400

    try:
        payload = _build_top10_payload(tmdb_key, region)
    except Exception as exc:
        return jsonify({
            "ok": False,
            "error": f"Could not reach TMDb: {exc}",
        }), 500

    failures = payload.get("errors") or []
    if not any(section.get("items") for section in payload.get("sections") or []):
        message = (
            _discover_failure_message(failures[0])
            if failures
            else "TMDb returned no titles for this region."
        )
        return jsonify({
            "ok": False,
            "error": message,
            "region": region,
            "sections": payload.get("sections") or [],
        }), 502

    if not failures:
        with _TOP10_CACHE_LOCK:
            _TOP10_CACHE[cache_key] = (time.time(), payload)
            if len(_TOP10_CACHE) > 12:
                del _TOP10_CACHE[next(iter(_TOP10_CACHE))]

    payload["cached"] = False
    return jsonify(payload)


# Fase 11.8 — width variants. TMDb is the only provider whose artwork paths
# carry a predictable size token, so the proxy rewrites those and passes every
# other host through unchanged. Variants are separate URLs, hence separate
# cache entries, which is why the cache is pruned by count below.
_TMDB_POSTER_WIDTHS = ("w92", "w154", "w185", "w342", "w500", "w780", "original")
_POSTER_CACHE_MAX_FILES = 1500
_POSTER_CACHE_TARGET_FILES = 1200
_POSTER_CACHE_PRUNE_INTERVAL = 1800
_POSTER_CACHE_LOCK = threading.Lock()
_POSTER_CACHE_LAST_PRUNE = 0.0

# Fase 13 E4 — read-only cover health. The proxy counters live in memory only;
# the Library counts are a read-only query over `media_items.poster_status`.
# There is no new table and no write path.
_COVER_PROXY_METRICS: Dict[str, Any] = {
    "hits": 0,
    "fetches": 0,
    "errors": 0,
    "hosts": {},
}
_COVER_PROXY_METRICS_LOCK = threading.Lock()

# `poster_status` -> the three buckets the panel shows.
_COVER_STATUS_BUCKETS = {
    "found": "found",
    "manual": "found",
    "not_checked": "pending",
    "": "pending",
    "missing": "missing",
    "invalid_url": "missing",
    "invalid_image": "missing",
    "unreachable": "missing",
    "load_error": "missing",
}
_COVER_MISSING_STATUSES = (
    "missing",
    "invalid_url",
    "invalid_image",
    "unreachable",
    "load_error",
)


def _cover_proxy_metric(event: str, host: str = "") -> None:
    """Count one proxy outcome in memory; never raises or touches the DB."""
    with _COVER_PROXY_METRICS_LOCK:
        _COVER_PROXY_METRICS[event] = int(_COVER_PROXY_METRICS.get(event) or 0) + 1
        name = str(host or "unknown").strip().lower() or "unknown"
        bucket = _COVER_PROXY_METRICS["hosts"].setdefault(
            name, {"hits": 0, "fetches": 0, "errors": 0}
        )
        bucket[event] = int(bucket.get(event) or 0) + 1


def _cover_library_snapshot(limit: int = 20) -> Tuple[Dict[str, int], List[Dict[str, Any]]]:
    """Read the Library cover states. A locked DB must not break Settings."""
    library = {"found": 0, "pending": 0, "missing": 0}
    items: List[Dict[str, Any]] = []
    try:
        with db.get_connection() as conn:
            for row in conn.execute(
                "SELECT poster_status, COUNT(*) AS total FROM media_items "
                "GROUP BY poster_status"
            ).fetchall():
                status = str(row["poster_status"] or "").strip().lower()
                bucket = _COVER_STATUS_BUCKETS.get(status)
                if bucket:
                    library[bucket] += int(row["total"] or 0)
            placeholders = ", ".join("?" for _ in _COVER_MISSING_STATUSES)
            rows = conn.execute(
                "SELECT id, title, poster_status FROM media_items "
                f"WHERE poster_status IN ({placeholders}) "
                "ORDER BY id DESC LIMIT ?",
                (*_COVER_MISSING_STATUSES, max(0, int(limit))),
            ).fetchall()
        # Only identity + label: the panel needs no stored URL or error text.
        items = [
            {
                "id": int(row["id"]),
                "title": str(row["title"] or ""),
                "poster_status": str(row["poster_status"] or ""),
            }
            for row in rows
        ]
    except Exception:
        logger.debug("cover health snapshot unavailable", exc_info=True)
    return library, items


def _poster_width_variant(url, width):
    """Return `url` at the requested TMDb width, or unchanged if it has none."""
    if not width:
        return url
    parsed = urlparse(url)
    if (parsed.hostname or "").lower() != "image.tmdb.org":
        return url
    parts = parsed.path.split("/")
    # /t/p/w500/abc.jpg -> ["", "t", "p", "w500", "abc.jpg"]
    if len(parts) < 5 or parts[1] != "t" or parts[2] != "p":
        return url
    if parts[3] not in _TMDB_POSTER_WIDTHS:
        return url
    parts[3] = width
    return parsed._replace(path="/".join(parts)).geturl()


def _prune_poster_cache(cache_dir):
    """Keep the poster cache bounded; newest files win. Runs at most hourly."""
    global _POSTER_CACHE_LAST_PRUNE
    now = time.time()
    with _POSTER_CACHE_LOCK:
        if now - _POSTER_CACHE_LAST_PRUNE < _POSTER_CACHE_PRUNE_INTERVAL:
            return
        _POSTER_CACHE_LAST_PRUNE = now
    try:
        entries = [(entry.stat().st_mtime, entry.path) for entry in os.scandir(cache_dir) if entry.is_file()]
    except OSError:
        return
    if len(entries) <= _POSTER_CACHE_MAX_FILES:
        return
    entries.sort()
    for _mtime, path in entries[: len(entries) - _POSTER_CACHE_TARGET_FILES]:
        try:
            os.remove(path)
        except OSError:
            pass


def _serve_poster_bytes(data, content_type, cache_dir, url_hash):
    """Validate, cache, and serve a poster body shared by both proxy paths."""
    if "image" not in content_type and "octet-stream" not in content_type:
        return abort(415)
    if len(data) < 256:
        return abort(404)
    ext = ".webp" if "webp" in content_type else (".png" if "png" in content_type else ".jpg")
    out_file = os.path.join(cache_dir, f"{url_hash}{ext}")
    with open(out_file, "wb") as handle:
        handle.write(data)
    _prune_poster_cache(cache_dir)
    return send_file(out_file, mimetype=content_type.split(";")[0], max_age=86400)


def _serve_pinned_poster(raw_url, headers, cache_dir, url_hash):
    """Poster fetch for DNS-hijacked hosts: each hop revalidated, then DoH-pinned."""
    current_url = raw_url
    for _hop in range(_PROXY_MAX_REDIRECTS + 1):
        allowed, _reason = meta_eng._poster_url_is_public(current_url)
        if not allowed:
            return abort(403)
        if not _poster_host_allowed(urlparse(current_url).hostname or ""):
            return abort(403)
        result = dns_pin.fetch(
            current_url, headers=headers, timeout=(6, 12), max_bytes=_PROXY_IMAGE_MAX_BYTES
        )
        if result.error:
            return abort(413 if result.error == "too_large" else 502)
        if result.status in (301, 302, 303, 307, 308):
            location = (result.headers.get("Location") or "").strip()
            if not location:
                return abort(502)
            current_url = urljoin(current_url, location)
            continue
        if result.status != 200:
            return abort(404)
        content_type = (result.headers.get("Content-Type") or "image/jpeg").lower()
        _cover_proxy_metric("fetches", urlparse(current_url).hostname or "")
        return _serve_poster_bytes(result.content, content_type, cache_dir, url_hash)
    return abort(502)


@bp.route("/api/discover/poster-proxy", methods=["GET"])
def api_discover_poster_proxy():
    """Count every proxy outcome for `/api/discovery/cover/health`."""
    host = (urlparse((request.args.get("url") or "").strip()).hostname or "").lower()
    try:
        return _poster_proxy_respond()
    except HTTPException:
        _cover_proxy_metric("errors", host)
        raise
    except Exception:
        _cover_proxy_metric("errors", host)
        raise


def _note_drunkenslug_cover(url: str, *, missing: bool) -> None:
    """Record a DrunkenSlug 404 or success for the Browse cover cache.

    The Browse tab reads this negative cache so a missing sample is not
    re-fetched for a week and the detail sheet can show a sibling cover or the
    "No thumbnail on DrunkenSlug" note without another failed image request.
    Other hosts and any failure inside the cache are ignored.
    """
    try:
        import adult_ds_browse

        if missing:
            adult_ds_browse.mark_cover_missing_for_url(url)
        else:
            adult_ds_browse.clear_cover_missing_for_url(url)
    except Exception:
        pass


def _poster_proxy_respond():
    """
    Proxies and caches external discovery cover images with valid Referer headers so
    hotlink-protected covers render cleanly in the browser.

    The Discovery UI now hotlinks TMDb and AniList covers directly, but the endpoint
    stays registered and hardened for providers whose CDNs block hotlinking.
    """
    raw_url = (request.args.get("url") or "").strip()
    if not raw_url or not raw_url.startswith(("http://", "https://")):
        return abort(400)

    # Optional width hint (Fase 11.8). Only a whitelisted token is accepted and
    # only TMDb paths are rewritten, so a bad hint cannot become an arbitrary
    # size or a different origin.
    width = (request.args.get("w") or "").strip()
    if width and width not in _TMDB_POSTER_WIDTHS:
        return abort(400)
    raw_url = _poster_width_variant(raw_url, width)

    allowed, _reason = meta_eng._poster_url_is_public(raw_url)
    if not allowed:
        return abort(403)
    if not _poster_host_allowed(urlparse(raw_url).hostname or ""):
        return abort(403)

    parsed = urlparse(raw_url)
    host = (parsed.hostname or "").lower()
    if not host:
        return abort(403)

    cache_dir = os.path.join(db.CACHE_DIR, "discover_posters")
    os.makedirs(cache_dir, exist_ok=True)
    url_hash = hashlib.sha256(raw_url.encode("utf-8")).hexdigest()[:24]

    for ext in (".jpg", ".webp", ".png"):
        cached_file = os.path.join(cache_dir, f"{url_hash}{ext}")
        if os.path.isfile(cached_file) and os.path.getsize(cached_file) > 256:
            mime = "image/webp" if ext == ".webp" else ("image/png" if ext == ".png" else "image/jpeg")
            _cover_proxy_metric("hits", host)
            _note_drunkenslug_cover(raw_url, missing=False)
            return send_file(cached_file, mimetype=mime, max_age=86400)

    referer = f"{parsed.scheme}://{parsed.netloc}/"
    if any(k in host for k in ("missav", "fourhoi", "surrit")):
        referer = "https://missav.ws/"
    elif "dmm.co.jp" in host:
        referer = "https://www.dmm.co.jp/"
    elif "javdatabase" in host:
        referer = "https://www.javdatabase.com/"

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        "Referer": referer,
    }

    # DNS-hijacked catalogue hosts (ISP block pages) are fetched server-side
    # through DoH + a pinned address; the browser only ever sees this proxy.
    if dns_pin.host_is_pinned(raw_url):
        return _serve_pinned_poster(raw_url, headers, cache_dir, url_hash)

    current_url = raw_url
    resp = None
    # One-shot session: poster hosts vary per cover, so keeping them in the shared
    # HTTP_SESSION pool only accumulates idle sockets. Covers are cached for a day,
    # so the extra handshake is negligible.
    session = requests.Session()
    try:
        for _hop in range(_PROXY_MAX_REDIRECTS + 1):
            allowed, _reason = meta_eng._poster_url_is_public(current_url)
            if not allowed:
                return abort(403)
            if not _poster_host_allowed(urlparse(current_url).hostname or ""):
                return abort(403)
            # fetch_response retries a non-listed host through DoH when its
            # system-DNS request lands on a sinkhole (TLS failure / timeout).
            resp = dns_pin.fetch_response(
                current_url,
                session=session,
                headers=headers,
                timeout=(6, 12),
                allow_redirects=False,
                stream=True,
                max_bytes=_PROXY_IMAGE_MAX_BYTES,
            )
            if resp.status_code in (301, 302, 303, 307, 308):
                location = (resp.headers.get("Location") or "").strip()
                resp.close()
                resp = None
                if not location:
                    return abort(502)
                # Each hop is re-validated: a public host may redirect to metadata.
                current_url = urljoin(current_url, location)
                continue
            break
        else:
            return abort(502)

        if resp.status_code != 200:
            if resp.status_code == 404:
                _note_drunkenslug_cover(raw_url, missing=True)
            return abort(404)
        content_type = (resp.headers.get("Content-Type") or "image/jpeg").lower()
        if "image" not in content_type and "octet-stream" not in content_type:
            return abort(415)

        declared = (resp.headers.get("Content-Length") or "").strip()
        if declared.isdigit() and int(declared) > _PROXY_IMAGE_MAX_BYTES:
            return abort(413)

        data, _read_error = meta_eng._read_poster_response(resp, max_bytes=_PROXY_IMAGE_MAX_BYTES)
        if data is None:
            return abort(413)
        if len(data) < 256:
            _note_drunkenslug_cover(raw_url, missing=True)
            return abort(404)

        _cover_proxy_metric("fetches", host)
        _note_drunkenslug_cover(raw_url, missing=False)
        return _serve_poster_bytes(data, content_type, cache_dir, url_hash)
    except HTTPException:
        raise
    except (RequestException, Timeout):
        return abort(502)
    except Exception:
        return abort(502)
    finally:
        if resp is not None:
            resp.close()
        session.close()


@bp.route("/api/discovery/cover/health", methods=["GET"])
def api_discovery_cover_health():
    """Read-only cover health: Library buckets plus in-memory proxy counters.

    Fase 13 E4. The panel in Settings reads this; retrying a `missing` row uses
    the existing `POST /api/media/<id>/poster/retry`, so there is no second
    write path. The additive ``drunkenslug`` block reports how many saved
    DrunkenSlug Browse covers the proxy already cached, how many saved rows
    still lack a cover file, and the manual retry sweep state. No URL, error
    text, or cache path leaves the server.
    """
    library, items = _cover_library_snapshot()
    drunkenslug = {
        "rows": 0,
        "cached": 0,
        "missing": 0,
        "unchecked": 0,
        "not_found": 0,
        "batch_size": 0,
        "sweep": {
            "running": False,
            "stop_requested": False,
            "total": 0,
            "done": 0,
            "cached": 0,
            "missing": 0,
            "failed": 0,
            "batch": 0,
            "remaining": 0,
            "started_at": "",
            "finished_at": "",
            "error": "",
        },
    }
    try:
        import adult_ds_browse

        drunkenslug = adult_ds_browse.cover_health_snapshot()
    except Exception:
        logger.debug("drunkenslug cover counts unavailable", exc_info=True)
    with _COVER_PROXY_METRICS_LOCK:
        proxy = {
            "hits": int(_COVER_PROXY_METRICS.get("hits") or 0),
            "fetches": int(_COVER_PROXY_METRICS.get("fetches") or 0),
            "errors": int(_COVER_PROXY_METRICS.get("errors") or 0),
            "hosts": {
                name: {
                    "hits": int(counts.get("hits") or 0),
                    "fetches": int(counts.get("fetches") or 0),
                    "errors": int(counts.get("errors") or 0),
                }
                for name, counts in _COVER_PROXY_METRICS["hosts"].items()
            },
        }
    return jsonify(
        {
            "ok": True,
            "library": library,
            "items": items,
            "proxy": proxy,
            "drunkenslug": drunkenslug,
            "retry_endpoint": "/api/media/<id>/poster/retry",
        }
    )


@bp.route("/api/discovery/cover/resolve", methods=["POST"])
def api_discovery_cover_resolve():
    """Resolve a cover for a Discovery detail sheet ("Cari cover").

    Thin wrapper over ``metadata_engine.resolve_cover_url``. The item arrives as
    JSON, never as a URL the client expects the server to trust blindly: each
    candidate is validated against the public-host guard before any request.
    """
    payload = request.get_json(silent=True) or {}
    item = payload.get("item")
    if not isinstance(item, dict) or not (item.get("title") or item.get("name")):
        return jsonify({"ok": False, "error": "Item with a title is required."}), 400
    result = meta_eng.resolve_cover_url(
        item,
        db.get_settings(),
        force_download=bool(payload.get("force")),
    )
    status_code = 200 if result.get("status") == "found" else 404
    return jsonify({
        "ok": result.get("status") == "found",
        "url": result.get("url") or "",
        "source": result.get("source") or "none",
        "status": result.get("status") or "missing",
        "error": result.get("error"),
        "attempts": result.get("attempts") or [],
    }), status_code


@bp.route("/api/discover/search-cache", methods=["POST"])
def api_discover_search_cache():
    """
    TorBox Instant Cache search across library categories, for new media or quality upgrades.
    """
    payload = request.get_json(silent=True) or {}
    query = (payload.get("query") or "").strip()
    category = (payload.get("category") or "general_movie").strip()
    tmdb_id = payload.get("tmdb_id")
    imdb_id = (payload.get("imdb_id") or "").strip() or None
    year = payload.get("year")
    season = payload.get("season")
    episode = payload.get("episode")
    stage = (payload.get("stage") or "").strip().lower()
    association_scope = str(payload.get("association_scope") or "").strip()
    association_key = str(payload.get("association_key") or "").strip()
    association = payload.get("association") if isinstance(payload.get("association"), dict) else {}
    if not association_scope:
        association_scope = str(association.get("scope") or "").strip()
    if not association_key:
        association_key = str(association.get("key") or "").strip()
    # The manual Finder renders public indexers first and asks for the slow
    # configured endpoints (Prowlarr/Newznab) as a second request, because one
    # cold Prowlarr search costs 8-28 s while the public providers answer in 2-4 s.
    if stage not in ("fast", "configured"):
        stage = ""

    if not query and not tmdb_id and not imdb_id:
        return jsonify({"ok": False, "error": "Search query or metadata ID is required."}), 400

    settings = db.get_settings()
    api_key = (settings.get("torbox_api_key") or "").strip()
    if not api_key:
        return jsonify({"ok": False, "error": "TorBox API Key is not configured in Settings."}), 400

    user_info = _get_torbox_user_info(api_key)
    is_pro = bool(user_info.get("is_pro"))

    provider_diagnostics: List[Dict[str, Any]] = []
    torrent_cands = _search_universal_torrent_candidates(
        query=query,
        category=category,
        tmdb_id=int(tmdb_id) if tmdb_id else None,
        imdb_id=imdb_id,
        year=int(year) if year else None,
        season=int(season) if season else None,
        episode=int(episode) if episode else None,
        diagnostics=provider_diagnostics,
        include_configured=stage != "fast",
        configured_only=stage == "configured",
    )
    nzbgeek_key = (settings.get("nzbgeek_api_key") or "").strip()
    nzb_cands = (
        _search_public_nzb_candidates(
            query,
            season_num=int(season) if season else None,
            missing_episodes=[int(episode)] if episode else None,
            diagnostics=provider_diagnostics,
            category=category,
            nzbgeek_api_key=nzbgeek_key,
            include_configured=stage != "fast",
            configured_only=stage == "configured",
        )
        if is_pro and query
        else []
    )
    if query and not is_pro:
        provider_diagnostics.append({"provider": "NZB (Free & Pro)", "status": "unavailable_requires_pro"})

    cache_diagnostics: Dict[str, Any] = {}
    cached_torrent_hashes = _check_torbox_cached_hashes(
        api_key, "torrent", [c["hash"] for c in torrent_cands], diagnostics=cache_diagnostics
    )
    cache_verified = bool(cache_diagnostics.get("ok") or cached_torrent_hashes)

    results: List[Dict[str, Any]] = []
    for c in torrent_cands:
        row = {
            **c,
            "cached": (c["hash"] in cached_torrent_hashes) if cache_verified else None,
        }
        row["source_card"] = standardize_source(row, channel="discovery")
        results.append(row)
    for c in nzb_cands:
        # The MD5 here deduplicates NZB titles; it is not TorBox's NZB file hash,
        # so it cannot be used to assert cached/uncached status.
        row = {**c, "cached": None}
        row["source_card"] = standardize_source(row, channel="discovery")
        results.append(row)

    def _res_score(r: Dict[str, Any]) -> int:
        t = (r.get("title") or "").lower()
        if "2160p" in t or "4k" in t:
            return 0
        if "1080p" in t or "fhd" in t:
            return 1
        if "720p" in t:
            return 2
        return 3

    results.sort(
        key=lambda r: (
            0 if r["cached"] is True else 1,
            _res_score(r),
            -(int(r.get("seeders") or 0)),
            0 if r["kind"] == "torrent" else 1,
        )
    )

    cached_count = sum(1 for r in results if r["cached"])
    provider_notices: List[str] = []
    if query and not is_pro:
        provider_notices.append("NZB search (NZBIndex, Binsearch, NZBKing, AnimeTosho) is only available to TorBox Pro accounts.")
    for diag in provider_diagnostics:
        notice = disc_idx.provider_notice_text(diag)
        if notice and notice not in provider_notices:
            provider_notices.append(notice)
        if diag.get("key") == "nzbfinder" and diag.get("http_status") in (401, 403):
            notice = (
                "NZBFinder rejected the API key. NZBFinder keys only work on premium accounts; "
                "free NZB indexer results are still shown."
            )
            if notice not in provider_notices:
                provider_notices.append(notice)
    if association_scope or association_key:
        # Persist validated results for the 90-day source store only when the
        # caller supplies a category-scoped association (e.g. selected pick).
        # Persistence failures never break the search response.
        try:
            import download_sources_service as ds_svc

            ds_svc.observe_search_results(
                category,
                results,
                association_scope=association_scope,
                association_key=association_key,
                limit=100,
            )
        except Exception as exc:
            logger.warning(
                "Download source observation persistence skipped: %s",
                type(exc).__name__,
            )
    return jsonify(
        {
            "ok": True,
            "stage": stage,
            "is_pro": is_pro,
            "plan": user_info.get("plan", 0),
            "cached_count": cached_count,
            "total_checked": len(results),
            "cache_check_ok": bool(cache_diagnostics.get("ok")) if torrent_cands else None,
            "cache_check_http_status": cache_diagnostics.get("http_status"),
            "provider_errors": [
                d for d in provider_diagnostics
                if d.get("status") in ("http_error", "request_error", "rate_limited", "auth_error", "blocked")
            ],
            "provider_status": provider_diagnostics,
            "provider_notices": provider_notices,
            "results": results[:40],
        }
    )


# TorBox identifies a Usenet item by the MD5 of its NZB file, and DrunkenSlug
# publishes no file hash. The mainstream release list therefore asks for the
# cache state per release on demand (the NZB itself is a tiny XML file), never
# for every search result at once.
_DS_CACHE_RATE: Dict[str, List[float]] = {}
_DS_CACHE_RATE_LOCK = threading.Lock()
_DS_CACHE_ITEM_RE = re.compile(r"^[A-Za-z0-9._~-]{1,200}$")


def _ds_cache_rate_allowed(client_id: str, limit: int = 30, window: float = 60.0) -> bool:
    now = time.time()
    with _DS_CACHE_RATE_LOCK:
        hits = [
            stamp for stamp in _DS_CACHE_RATE.get(client_id, [])
            if now - stamp < window
        ]
        if len(hits) >= limit:
            _DS_CACHE_RATE[client_id] = hits
            return False
        hits.append(now)
        _DS_CACHE_RATE[client_id] = hits
        if len(_DS_CACHE_RATE) > 128:
            for key in [
                entry for entry, stamps in _DS_CACHE_RATE.items()
                if not stamps or now - stamps[-1] > window
            ]:
                _DS_CACHE_RATE.pop(key, None)
        return True


@bp.route("/api/discovery/nzb/cache-status", methods=["GET"])
def api_nzb_cache_status():
    """TorBox Usenet cache state for one DrunkenSlug release.

    The NZB is fetched with the stored DrunkenSlug key and hashed server-side;
    the browser only supplies the opaque release id and the title it already
    displays, so no credential or key-bearing URL can be replayed from here.
    """
    indexer = (request.args.get("indexer") or "").strip().lower()
    if indexer != "drunkenslug":
        return jsonify({
            "ok": False,
            "error": "Only DrunkenSlug NZB cache status is available here.",
        }), 400
    item_id = (request.args.get("id") or "").strip()
    if not _DS_CACHE_ITEM_RE.match(item_id):
        return jsonify({
            "ok": False,
            "error": "Invalid DrunkenSlug release id.",
        }), 400
    title = " ".join((request.args.get("title") or "").split())[:400]
    if len(title) < 2:
        return jsonify({
            "ok": False,
            "error": "A release title is required for the cache check.",
        }), 400
    if not _ds_cache_rate_allowed(request.remote_addr or "local"):
        return jsonify({
            "ok": False,
            "error": "Too many cache checks. Wait a moment and try again.",
        }), 429
    settings = db.get_settings()
    torbox_key = (settings.get("torbox_api_key") or "").strip()
    if not torbox_key:
        return jsonify({
            "ok": True,
            "configured": False,
            "checked": False,
            "cached": False,
            "reason": "missing_api_key",
            "message": "Add the TorBox API key in Settings to check the Usenet cache.",
        })
    state = adult_nzb.drunkenslug_cache_state(
        {"nzb_item_id": item_id, "title": title}, torbox_key
    )
    reason = _sanitize_error_text(state.get("reason") or "", 160)
    for secret in (torbox_key, (settings.get("drunkenslug_api_key") or "").strip()):
        if secret and secret in reason:
            reason = reason.replace(secret, "[redacted]")
    return jsonify({
        "ok": bool(state.get("ok")),
        "configured": True,
        "indexer": "drunkenslug",
        "id": item_id,
        "checked": bool(state.get("checked")),
        "cached": bool(state.get("cached")),
        "matched_by": state.get("matched_by") or "",
        "download_state": state.get("download_state") or "",
        "reason": reason,
        "message": (
            "This NZB is already in the TorBox Usenet cache."
            if state.get("cached")
            else "This NZB is not in the TorBox cache yet."
        ),
    })


_SERIES_MANAGE_ACTIONS = {
    "rename_series", "set_category", "set_poster", "split_pack", "remove_grouping",
    "fix_match", "merge_series", "split_series",
}


def _media_season_number(item: Dict[str, Any]) -> int:
    """Season number preserving season 0 (Specials) instead of coercing to 1."""
    raw = item.get("season_num")
    if raw is None or str(raw).strip() == "":
        return 1
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 1


def _series_season_name(season_number: int, fallback: str = "") -> str:
    if int(season_number) == 0:
        return fallback or "Specials"
    return fallback or f"Season {int(season_number)}"


def _resolve_series_group_items(
    series_title: str,
    category: str,
    anchor_id: str = "",
    series_key: str = "",
):
    """Return the library rows that belong to one series, honouring adult folder anchors."""
    normalized = str(series_title or "").strip().lower()
    category_items = db.query_media_items(category=category, playlist_scope="all")
    requested_key = str(series_key or "").strip()
    all_series_items: List[Dict[str, Any]] = []
    if requested_key:
        all_series_items = [
            it for it in category_items
            if db.series_key_for_row(it) == requested_key
        ]
    if not all_series_items and normalized:
        all_series_items = [
            it for it in category_items
            if str(it.get("series_title") or "").strip().lower() == normalized
        ]

    anchor_row = None
    anchor_adult_folder = False
    if anchor_id:
        anchor_row = next(
            (it for it in all_series_items if str(it.get("id") or "") == str(anchor_id)),
            None,
        )
        if not anchor_row:
            # A linked provider ID or a retitled row may move the item out of
            # the legacy title filter; allow the anchor to identify the group.
            candidate = next(
                (it for it in category_items if str(it.get("id") or "") == str(anchor_id)),
                None,
            )
            if candidate and not all_series_items:
                all_series_items = [candidate]
                anchor_row = candidate
        if anchor_row and category in {"english_adult", "jav", "indo_movie"}:
            anchor_adult_folder = True
            if anchor_row.get("source_type") == "cloud" and anchor_row.get("torbox_item_id") is not None:
                tb_id = str(anchor_row.get("torbox_item_id"))
                all_series_items = [
                    it for it in all_series_items
                    if it.get("source_type") == "cloud" and str(it.get("torbox_item_id") or "") == tb_id
                ]
            elif anchor_row.get("parent_name"):
                parent = str(anchor_row.get("parent_name"))
                all_series_items = [it for it in all_series_items if str(it.get("parent_name") or "") == parent]
    return all_series_items, anchor_row, anchor_adult_folder


def _series_text_list(value) -> List[str]:
    """Normalise a JSON list or comma-separated metadata value into clean names."""
    if isinstance(value, list):
        entries = value
    else:
        entries = str(value or "").split(",")
    names: List[str] = []
    for entry in entries:
        name = entry.get("name") if isinstance(entry, dict) else entry
        clean = " ".join(str(name or "").split()).strip()
        if clean and clean not in names:
            names.append(clean)
    return names


def _series_overview_payload(items: List[Dict[str, Any]], season_source: str = "",
                              external_id: Any = None,
                              meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Build series-level metadata from a representative episode, never inventing values.

    Display-only ``series_meta`` rows (fix match / manual edits) win over the
    representative episode, while episodes keep their own metadata untouched.
    """
    meta = meta or {}
    representative = next(
        (it for it in items if str(it.get("plot") or "").strip() or int(it.get("has_metadata") or 0)),
        items[0] if items else {},
    )
    provider = str(representative.get("metadata_source") or "").strip()
    if provider.lower() in ("", "none", "manual"):
        provider = season_source if season_source != "library" else ""

    def _first(*values):
        for value in values:
            if value not in (None, "", 0, "[]"):
                return value
        return None

    poster_url = ""
    if representative.get("has_poster") and representative.get("id") is not None:
        poster_url = f"/api/media/{int(representative['id'])}/poster"
    poster_url = str(meta.get("poster_url") or poster_url)

    tmdb_id = meta.get("tmdb_id") if meta.get("tmdb_id") not in (None, "") else representative.get("tmdb_id")
    anilist_id = meta.get("anilist_id") if meta.get("anilist_id") not in (None, "") else representative.get("anilist_id")
    genres = _series_text_list(meta.get("genres")) or _series_text_list(representative.get("genres"))
    cast = _series_text_list(meta.get("cast")) or _series_text_list(representative.get("cast"))

    return {
        "display_title": str(meta.get("display_title") or representative.get("series_title") or "").strip(),
        "plot": str(meta.get("plot") or representative.get("plot") or ""),
        "genres": genres,
        "cast": cast,
        "studio": str(meta.get("studio") or representative.get("studio") or ""),
        "director": representative.get("director") or "",
        "year": meta.get("year") or representative.get("year") or None,
        "release_date": representative.get("release_date") or "",
        "rating": float(representative.get("rating") or 0.0),
        "runtime": int(representative.get("runtime") or 0),
        "poster_url": poster_url,
        "provider": provider,
        "provider_id": _first(tmdb_id, anilist_id, external_id),
        "external_id": external_id,
        "tmdb_id": tmdb_id,
        "anilist_id": anilist_id,
    }


def _blank_subtitle_stats() -> Dict[str, Any]:
    return {"total": 0, "by_language": {"id": 0, "en": 0, "other": 0}, "missing": 0}


def _series_subtitle_stats(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Count episodes with at least one accepted ID/EN/other subtitle track per season."""
    overall = _blank_subtitle_stats()
    by_season: Dict[str, Dict[str, Any]] = {}
    for item in items:
        season_number = _media_season_number(item)
        bucket = by_season.setdefault(
            str(season_number),
            {"season_number": season_number, **_blank_subtitle_stats()},
        )
        languages = set()
        for track in item.get("subtitle_tracks") or []:
            language = str((track or {}).get("language") or "").strip().lower()
            if language:
                languages.add(language)
        for language in item.get("subtitle_languages") or []:
            clean = str(language or "").strip().lower()
            if clean:
                languages.add(clean)
        # Legacy one-track rows have no language inventory; keep them visible as "other".
        if not languages and (item.get("has_subtitle") or item.get("subtitle_path")):
            languages.add("other")
        has_other = any(language not in ("id", "en") for language in languages)
        for target in (overall, bucket):
            target["total"] += 1
            if "id" in languages:
                target["by_language"]["id"] += 1
            if "en" in languages:
                target["by_language"]["en"] += 1
            if has_other:
                target["by_language"]["other"] += 1
            if not languages:
                target["missing"] += 1
    return {
        "total": overall["total"],
        "by_language": overall["by_language"],
        "missing": overall["missing"],
        "by_season": by_season,
    }


def _series_pack_rows(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Return pack audit/settings rows whose parent pack owns at least one series row."""
    parent_keys = {
        db.pack_key(item.get("torbox_kind"), item.get("torbox_item_id"))
        for item in items
        if item.get("torbox_kind") and item.get("torbox_item_id") not in (None, "")
    }
    if not parent_keys:
        return []

    settings = {
        str(row.get("pack_key") or ""): row
        for row in (db.pack_settings_list() or [])
        if row.get("pack_key")
    }
    seen = set()

    def _matching_setting(pack_key: str) -> Dict[str, Any]:
        return settings.get(pack_key) or {}

    def _matches(pack_key: str) -> bool:
        return bool(pack_key) and any(
            pack_key == parent_key or pack_key.startswith(parent_key + ":")
            for parent_key in parent_keys
        )

    rows: List[Dict[str, Any]] = []
    for row in db.pack_audit_rows() or []:
        pack_key = str(row.get("pack_key") or "")
        if not _matches(pack_key):
            continue
        setting = _matching_setting(pack_key)
        rows.append({
            "pack_key": pack_key,
            "kind": row.get("torbox_kind") or "",
            "item_id": row.get("torbox_item_id") or "",
            "parent_name": row.get("parent_name") or "",
            "series_title": setting.get("series_title") or row.get("series_title") or "",
            "video_files": int(row.get("video_files") or 0),
            "decision": row.get("decision") or "skipped",
            "reason": row.get("reason") or "",
            "mode": setting.get("numbering_mode") or "auto",
            "episode_start": int(setting.get("episode_start") or 1),
            "overridden": bool(setting),
            "updated_at": row.get("updated_at") or "",
        })
        seen.add(pack_key)

    # A saved override can exist before the next consolidation writes its audit row.
    for pack_key, setting in settings.items():
        if pack_key in seen or not _matches(pack_key):
            continue
        parent_key = next(
            (key for key in parent_keys if pack_key == key or pack_key.startswith(key + ":")),
            pack_key,
        )
        kind, _, item_id = parent_key.partition(":")
        rows.append({
            "pack_key": pack_key,
            "kind": kind,
            "item_id": item_id,
            "parent_name": setting.get("series_title") or pack_key,
            "series_title": setting.get("series_title") or "",
            "video_files": 0,
            "decision": "skipped",
            "reason": "",
            "mode": setting.get("numbering_mode") or "auto",
            "episode_start": int(setting.get("episode_start") or 1),
            "overridden": True,
            "updated_at": "",
        })

    return sorted(rows, key=lambda row: str(row.get("pack_key") or ""))


@bp.route("/api/series/episodes-status", methods=["GET"])
def api_series_episodes_status():
    """
    Computes season structure and completeness status for a TV Show, Anime, or Donghua.
    """
    series_title = (request.args.get("series_title") or "").strip()
    category = (request.args.get("category") or "tv_show").strip()
    season_arg = (request.args.get("season") or "").strip()
    anchor_id = (request.args.get("anchor_id") or "").strip()
    series_key_arg = (request.args.get("series_key") or "").strip()
    numbering = (request.args.get("numbering") or "").strip().lower()
    absolute_numbering = numbering == "absolute"
    force_refresh = (
        request.args.get("refresh") == "1"
        or request.args.get("force_refresh") == "1"
    )

    if not series_title and not series_key_arg:
        return jsonify({"ok": False, "error": "series_title or series_key is required."}), 400

    all_series_items, _anchor_row, anchor_adult_folder = _resolve_series_group_items(
        series_title, category, anchor_id, series_key_arg,
    )
    if not series_title and all_series_items:
        series_title = str(all_series_items[0].get("series_title") or "").strip()
    if series_key_arg and not all_series_items:
        return jsonify({"ok": False, "error": "Series was not found."}), 404

    tmdb_id = next((it.get("tmdb_id") for it in all_series_items if it.get("tmdb_id")), None)
    anilist_id = next((it.get("anilist_id") for it in all_series_items if it.get("anilist_id")), None)
    series_key = series_key_arg or db.series_identity_key(
        category, series_title, tmdb_id, anilist_id,
    )
    series_meta = db.get_series_meta(category, series_key) if series_key else None

    season_source = "library"
    season_cache_updated_at = None
    cached = None
    if anchor_adult_folder:
        ext_id = None
        official_seasons = []
    else:
        cache_key = f"{category}:{series_title.lower()}"
        cached = db.get_cached_series_seasons(cache_key)
        if force_refresh:
            settings = db.get_settings()
            fetched_ext_id, fetched_seasons = meta_eng.fetch_official_series_seasons(
                series_title,
                category=category,
                tmdb_api_key=settings.get("tmdb_api_key", ""),
                tmdb_id=tmdb_id,
                anilist_id=anilist_id,
            )
            if fetched_seasons:
                db.save_cached_series_seasons(
                    cache_key, category, fetched_seasons, external_id=fetched_ext_id,
                )
                cached = db.get_cached_series_seasons(cache_key) or cached
                ext_id = (cached or {}).get("external_id") or fetched_ext_id
                official_seasons = fetched_seasons
            elif cached and cached.get("seasons"):
                # A provider miss must not drop a previously verified cache.
                official_seasons = cached["seasons"]
                ext_id = cached.get("external_id")
            else:
                official_seasons = []
                ext_id = fetched_ext_id
        elif cached and cached.get("seasons"):
            official_seasons = cached["seasons"]
            ext_id = cached.get("external_id")
        else:
            # Cache-first: an unrequested provider lookup never happens here.
            official_seasons = []
            ext_id = None
        season_cache_updated_at = (cached or {}).get("updated_at")
        if official_seasons:
            season_source = next(
                (
                    str(season.get("source") or "").strip().lower()
                    for season in official_seasons
                    if str(season.get("source") or "").strip().lower() not in ("", "library")
                ),
                "library",
            )

    _attach_subtitle_track_summaries(all_series_items)
    subtitle_stats = _series_subtitle_stats(all_series_items)
    try:
        packs_payload = _series_pack_rows(all_series_items)
    except Exception:
        logger.exception("Could not load series pack rows for %s", series_title)
        packs_payload = []

    season_map: Dict[int, Dict[str, Any]] = {}
    for s in official_seasons:
        try:
            sn = int(s.get("season_number")) if s.get("season_number") not in (None, "") else 1
        except (TypeError, ValueError):
            sn = 1
        entry = dict(s)
        entry["season_number"] = sn
        entry["name"] = _series_season_name(sn, str(s.get("name") or ""))
        season_map[sn] = entry

    for it in all_series_items:
        sn = _media_season_number(it)
        if sn not in season_map:
            season_map[sn] = {
                "season_number": sn,
                "name": _series_season_name(sn),
                "episode_count": 0,
                "year": it.get("year"),
                "source": "library",
            }

    if not season_map:
        season_map[1] = {"season_number": 1, "name": "Season 1", "episode_count": 0, "year": None, "source": "library"}

    seasons_sorted = [season_map[k] for k in sorted(season_map.keys())]
    default_season = next(
        (seasons_sorted[idx]["season_number"] for idx, sn in enumerate(sorted(season_map)) if sn > 0),
        seasons_sorted[0]["season_number"],
    )
    active_season = (
        int(season_arg)
        if re.fullmatch(r"\d+", season_arg or "")
        else default_season
    )
    if active_season not in season_map:
        active_season = default_season

    season_info = season_map[active_season]
    season_items = (
        list(all_series_items)
        if absolute_numbering
        else [it for it in all_series_items if _media_season_number(it) == active_season]
    )

    def _episode_sort_number(item: Dict[str, Any]) -> int:
        if item.get("episode_num") in (None, ""):
            return 9999
        try:
            return int(item["episode_num"])
        except (TypeError, ValueError):
            return 9999

    season_items.sort(key=lambda x: (
        _episode_sort_number(x),
        -_release_quality_score(x.get("file_name") or ""),
        -(int(x.get("file_size") or 0)),
        x.get("file_name") or "",
    ))

    present_ep_nums = sorted({
        int(it["episode_num"])
        for it in season_items
        if it.get("episode_num") is not None
        and str(it.get("episode_num")).strip().isdigit()
        and int(it["episode_num"]) > 0
    })
    official_total = 0 if active_season == 0 or absolute_numbering else int(season_info.get("episode_count") or 0)
    max_present = max(present_ep_nums) if present_ep_nums else 0
    expected_total = official_total if official_total > 0 else max_present

    missing_episodes: List[int] = []
    if active_season != 0 and expected_total > 0:
        present_set = set(present_ep_nums)
        missing_episodes = [ep for ep in range(1, expected_total + 1) if ep not in present_set]

    if active_season == 0:
        # Specials/OVA are a separate bucket: never report them as missing
        # regular episodes, even when a provider lists a specials season.
        is_complete = bool(season_items)
        status_message = f"Specials: {len(season_items)} video{'' if len(season_items) == 1 else 's'} available"
    else:
        is_complete = bool(expected_total > 0 and len(missing_episodes) == 0 and len(present_ep_nums) >= expected_total)
        label = "Absolute numbering" if absolute_numbering else _series_season_name(active_season)
        status_message = (
            f"{label}: All episodes available ({len(present_ep_nums)}/{expected_total})"
            if is_complete
            else (
                f"{label}: {len(present_ep_nums)}/{expected_total} episodes available · "
                f"{len(missing_episodes)} missing"
                if expected_total > 0
                else f"{label}: {len(season_items)} videos available in the library"
            )
        )

    specials_count = sum(1 for it in all_series_items if _media_season_number(it) == 0)
    return jsonify(
        {
            "ok": True,
            "series_title": series_title,
            "series_key": series_key,
            "series_meta": series_meta,
            "category": category,
            "external_id": ext_id,
            "tmdb_id": tmdb_id,
            "anilist_id": anilist_id,
            "seasons": seasons_sorted,
            "active_season": active_season,
            "is_specials": active_season == 0,
            "specials_count": specials_count,
            "numbering": "absolute" if absolute_numbering else "season",
            "official_episode_count": official_total,
            "expected_total": expected_total,
            "present_episodes": present_ep_nums,
            "missing_episodes": missing_episodes,
            "is_complete": is_complete,
            "status_message": status_message,
            "items": season_items,
            "overview": _series_overview_payload(
                all_series_items, season_source=season_source,
                external_id=ext_id, meta=series_meta,
            ),
            "subtitle_stats": subtitle_stats,
            "packs": packs_payload,
            "season_source": season_source,
            "provider": season_source,
            "season_cache_updated_at": season_cache_updated_at,
        }
    )


@bp.route("/api/series/match-candidates", methods=["GET"])
def api_series_match_candidates():
    """Search the provider catalogue before saving a fix-match selection."""
    series_title = (request.args.get("series_title") or "").strip()
    category = (request.args.get("category") or "").strip().lower()
    if not series_title:
        return jsonify({"ok": False, "error": "series_title is required."}), 400
    if len(series_title) > 300:
        return jsonify({"ok": False, "error": "series_title is too long."}), 400
    if category not in ("tv_show", "anime", "donghua"):
        return jsonify({"ok": False, "error": "category must be tv_show, anime, or donghua."}), 400
    raw_limit = (request.args.get("limit") or "").strip()
    if raw_limit:
        if not raw_limit.isdigit() or not 1 <= int(raw_limit) <= 10:
            return jsonify({"ok": False, "error": "limit must be between 1 and 10."}), 400
        limit = int(raw_limit)
    else:
        limit = 5
    try:
        settings = db.get_settings()
        candidates = meta_eng.search_series_matches(
            series_title, category,
            tmdb_api_key=settings.get("tmdb_api_key", ""),
            limit=limit,
        )
    except Exception as exc:
        logger.exception("Series match search failed for %s", series_title)
        return jsonify({"ok": False, "error": str(exc)}), 500
    return jsonify({
        "ok": True,
        "series_title": series_title,
        "category": category,
        "items": candidates or [],
    })


@bp.route("/api/series/manage", methods=["POST"])
def api_series_manage():
    """Explicit, validated series-level actions that never delete media files."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "A JSON request body is required."}), 400

    action = str(payload.get("action") or "").strip().lower()
    if action not in _SERIES_MANAGE_ACTIONS:
        return jsonify({
            "ok": False,
            "error": (
                "action must be rename_series, set_category, set_poster, split_pack, "
                "remove_grouping, fix_match, merge_series, or split_series."
            ),
        }), 400

    series_title = " ".join(str(payload.get("series_title") or "").split()).strip()
    series_key_arg = str(payload.get("series_key") or "").strip()
    if not series_title and not series_key_arg:
        return jsonify({"ok": False, "error": "series_title or series_key is required."}), 400
    if len(series_title) > 300:
        return jsonify({"ok": False, "error": "series_title is too long."}), 400

    category = str(payload.get("category") or "").strip().lower()
    if category not in db.VALID_CATEGORIES:
        return jsonify({"ok": False, "error": "A valid category is required."}), 400

    anchor_id = str(payload.get("anchor_id") or "").strip()
    if anchor_id and not anchor_id.isdigit():
        return jsonify({"ok": False, "error": "anchor_id must be a positive integer."}), 400

    items, anchor_row, _anchor_adult_folder = _resolve_series_group_items(
        series_title, category, anchor_id, series_key_arg,
    )
    if anchor_id and not anchor_row:
        return jsonify({"ok": False, "error": "Anchor episode was not found in this series."}), 404
    if not items:
        return jsonify({"ok": False, "error": "No episodes were found for this series."}), 404
    if not series_title:
        series_title = str(items[0].get("series_title") or "").strip()

    group_tmdb = next((it.get("tmdb_id") for it in items if it.get("tmdb_id")), None)
    group_anilist = next((it.get("anilist_id") for it in items if it.get("anilist_id")), None)
    series_key = series_key_arg or db.series_identity_key(
        category, series_title, group_tmdb, group_anilist,
    )

    updated = failed = skipped = 0
    failed_ids: List[int] = []
    skipped_ids: List[int] = []
    errors: List[Dict[str, Any]] = []
    result_title = series_title
    result_category = category
    result_key = series_key
    extra_result: Dict[str, Any] = {}

    def _fail(item: Dict[str, Any], message: str) -> None:
        nonlocal failed
        failed += 1
        media_id = int(item.get("id") or 0)
        failed_ids.append(media_id)
        if len(errors) < 20:
            errors.append({"id": media_id, "error": message})

    if action == "rename_series":
        new_title = " ".join(str(payload.get("new_series_title") or "").split()).strip()
        if not new_title:
            return jsonify({"ok": False, "error": "new_series_title is required."}), 400
        if len(new_title) > 300:
            return jsonify({"ok": False, "error": "new_series_title is too long."}), 400
        result_title = new_title
        if new_title == series_title:
            skipped = len(items)
            skipped_ids = [int(item.get("id") or 0) for item in items]
        else:
            for item in items:
                try:
                    if db.update_media_series_title(int(item["id"]), new_title):
                        updated += 1
                    else:
                        _fail(item, "Episode was not updated.")
                except Exception as exc:
                    _fail(item, str(exc))
            # JF-07: when every episode update failed, no row moved to the new
            # title, so do not create an orphan series_meta row for it.
            if updated == 0:
                result_title = series_title
        message = (
            f"Series title is already \"{new_title}\"."
            if skipped else f"Renamed {updated} episode{'' if updated == 1 else 's'} to \"{new_title}\"."
        )
        if updated > 0 and new_title != series_title:
            new_key = db.series_identity_key(category, new_title, group_tmdb, group_anilist)
            old_meta = db.get_series_meta(category, series_key) or {}
            aliases = list(old_meta.get("aliases") or [])
            if series_title and series_title not in aliases:
                aliases.append(series_title)
            if new_key != series_key:
                db.upsert_series_meta(
                    category, new_key, display_title=new_title,
                    aliases=aliases,
                    year=old_meta.get("year"),
                    poster_url=old_meta.get("poster_url"),
                    plot=old_meta.get("plot"),
                    genres=old_meta.get("genres"),
                    cast=old_meta.get("cast"),
                    studio=old_meta.get("studio"),
                    tmdb_id=group_tmdb, anilist_id=group_anilist,
                )
                # A partial rename keeps the old meta for the rows that still
                # use the old series_title; remove it only when none remain.
                if updated == len(items):
                    db.delete_series_meta(category, series_key)
            else:
                db.upsert_series_meta(
                    category, new_key, display_title=new_title,
                    aliases=aliases,
                    tmdb_id=group_tmdb, anilist_id=group_anilist,
                )
            result_key = new_key

    elif action == "set_category":
        target_category = str(
            payload.get("new_category") or payload.get("target_category") or ""
        ).strip().lower()
        if target_category not in db.VALID_CATEGORIES - {"uncategorized"}:
            return jsonify({"ok": False, "error": "A valid target category is required."}), 400
        for flag in ("lock", "force", "learn"):
            if flag in payload and not isinstance(payload.get(flag), bool):
                return jsonify({"ok": False, "error": f"{flag} must be true or false."}), 400
        lock = bool(payload.get("lock", True))
        force = bool(payload.get("force", False))
        learn = bool(payload.get("learn", False))
        note = str(payload.get("note") or "Manual series edit").strip()[:300] or "Manual series edit"
        result_category = target_category
        for item in items:
            media_id = int(item.get("id") or 0)
            if int(item.get("classification_locked") or 0) and not force:
                skipped += 1
                skipped_ids.append(media_id)
                continue
            normalized_title = " ".join(str(
                item.get("series_title") or series_title or item.get("title") or item.get("file_name") or ""
            ).split()).strip()
            try:
                updated_item = db.apply_manual_classification(
                    media_id,
                    category=target_category,
                    normalized_title=normalized_title or series_title,
                    note=note,
                    lock=lock,
                )
                if not updated_item:
                    _fail(item, "Episode was not found.")
                    continue
                if learn:
                    db.learn_classification_rules_from_item(updated_item, target_category)
                updated += 1
            except ValueError as exc:
                _fail(item, str(exc))
            except Exception as exc:
                _fail(item, str(exc))
        message = (
            f"Category applied to {updated} episode{'' if updated == 1 else 's'}"
            + (f"; {skipped} locked episode{'' if skipped == 1 else 's'} skipped." if skipped else ".")
        )
        if failed:
            message += f" {failed} failed."
        if updated:
            new_key = db.series_identity_key(target_category, series_title, group_tmdb, group_anilist)
            old_meta = db.get_series_meta(category, series_key) or {}
            if new_key != series_key:
                aliases = list(old_meta.get("aliases") or [])
                if series_title and series_title not in aliases:
                    aliases.append(series_title)
                db.upsert_series_meta(
                    target_category, new_key,
                    display_title=old_meta.get("display_title") or series_title,
                    aliases=aliases,
                    year=old_meta.get("year"),
                    poster_url=old_meta.get("poster_url"),
                    plot=old_meta.get("plot"),
                    genres=old_meta.get("genres"),
                    cast=old_meta.get("cast"),
                    studio=old_meta.get("studio"),
                    tmdb_id=group_tmdb, anilist_id=group_anilist,
                )
                if updated == len(items):
                    db.delete_series_meta(category, series_key)
            else:
                db.upsert_series_meta(
                    target_category, new_key, display_title=series_title,
                    tmdb_id=group_tmdb, anilist_id=group_anilist,
                )
            result_key = new_key

    elif action == "set_poster":
        poster_url = str(payload.get("poster_url") or "").strip()
        if not poster_url:
            return jsonify({"ok": False, "error": "poster_url is required."}), 400
        if len(poster_url) > 2048:
            return jsonify({"ok": False, "error": "poster_url is too long."}), 400
        parsed = urlparse(poster_url)
        if (
            parsed.scheme.lower() not in ("http", "https")
            or not parsed.netloc
            or parsed.username or parsed.password
        ):
            return jsonify({"ok": False, "error": "poster_url must be a valid public http(s) URL."}), 400
        try:
            result = meta_eng.download_poster_image_result(
                poster_url,
                f"series:{category}:{series_title.lower()}",
                force_download=True,
            )
        except Exception as exc:
            error = f"Poster could not be validated: {exc}"
            return jsonify({
                "ok": False, "error": error, "message": error, "action": action,
                "updated": 0, "failed": len(items), "skipped": 0,
            }), 400
        if result.get("poster_status") != "found" or not result.get("local_poster_path"):
            error = result.get("poster_error") or "Poster could not be validated."
            return jsonify({
                "ok": False, "error": error, "message": error, "action": action,
                "updated": 0, "failed": len(items), "skipped": 0,
            }), 400
        for item in items:
            media_id = int(item.get("id") or 0)
            try:
                if not db.update_media_poster_state(
                    media_id,
                    poster_url=poster_url,
                    local_poster_path=result["local_poster_path"],
                    status="manual",
                    error=None,
                    source="manual",
                    is_manual=True,
                    allow_manual_overwrite=True,
                ):
                    _fail(item, "Episode was not updated.")
                    continue
                updated += 1
            except Exception as exc:
                _fail(item, str(exc))
        message = f"Series cover saved for {updated} episode{'' if updated == 1 else 's'}."
        if failed:
            message += f" {failed} failed."
        if updated:
            db.upsert_series_meta(category, series_key, poster_url=poster_url)

    elif action == "fix_match":
        provider = str(payload.get("provider") or "").strip().lower()
        if provider not in ("anilist", "tmdb"):
            return jsonify({"ok": False, "error": "provider must be anilist or tmdb."}), 400
        raw_provider_id = payload.get("provider_id")
        if isinstance(raw_provider_id, bool) or not str(raw_provider_id or "").strip().isdigit():
            return jsonify({"ok": False, "error": "provider_id must be a positive integer."}), 400
        provider_id = int(str(raw_provider_id).strip())
        if provider_id <= 0:
            return jsonify({"ok": False, "error": "provider_id must be a positive integer."}), 400
        if provider == "anilist" and category not in ("anime", "donghua"):
            return jsonify({"ok": False, "error": "AniList match requires anime or donghua category."}), 400
        if provider == "tmdb" and category != "tv_show":
            return jsonify({"ok": False, "error": "TMDb match requires tv_show category."}), 400
        match_title = " ".join(str(payload.get("display_title") or "").split()).strip()
        if len(match_title) > 300:
            return jsonify({"ok": False, "error": "display_title is too long."}), 400
        match_year = payload.get("year")
        if match_year not in (None, ""):
            if isinstance(match_year, bool) or not str(match_year).strip().isdigit():
                return jsonify({"ok": False, "error": "year must be a number."}), 400
            match_year = int(str(match_year).strip())
        else:
            match_year = None
        for item in items:
            try:
                if db.update_media_provider_id(int(item["id"]), provider, provider_id):
                    updated += 1
                else:
                    _fail(item, "Episode was not updated.")
            except Exception as exc:
                _fail(item, str(exc))
        new_tmdb = provider_id if provider == "tmdb" else None
        new_anilist = provider_id if provider == "anilist" else None
        new_key = db.series_identity_key(category, series_title, new_tmdb, new_anilist)
        if updated:
            db.delete_cached_series_seasons(f"{category}:{series_title.lower()}")
            old_meta = db.get_series_meta(category, series_key) or {}
            # A provider switch replaces the opposite ID so the canonical key
            # and the provider catalogue cannot disagree.
            db.upsert_series_meta(
                category, new_key,
                display_title=match_title or old_meta.get("display_title") or None,
                aliases=old_meta.get("aliases"),
                year=match_year if match_year is not None else old_meta.get("year"),
                poster_url=old_meta.get("poster_url"),
                plot=old_meta.get("plot"),
                genres=old_meta.get("genres"),
                cast=old_meta.get("cast"),
                studio=old_meta.get("studio"),
                tmdb_id=new_tmdb, anilist_id=new_anilist,
                clear_fields=["anilist_id"] if provider == "tmdb" else ["tmdb_id"],
            )
            if new_key != series_key and updated == len(items):
                db.delete_series_meta(category, series_key)
            result_key = new_key
        extra_result["match"] = {
            "provider": provider,
            "provider_id": provider_id,
            "display_title": match_title or series_title,
        }
        message = (
            f"Matched {updated} episode{'' if updated == 1 else 's'} to "
            f"{'AniList' if provider == 'anilist' else 'TMDb'} #{provider_id}."
        )
        if failed:
            message += f" {failed} failed."

    elif action == "merge_series":
        target_title = " ".join(str(payload.get("target_series_title") or "").split()).strip()
        if not target_title:
            return jsonify({"ok": False, "error": "target_series_title is required."}), 400
        if len(target_title) > 300:
            return jsonify({"ok": False, "error": "target_series_title is too long."}), 400
        target_category = str(payload.get("target_category") or category).strip().lower()
        if target_category not in db.VALID_CATEGORIES - {"uncategorized"}:
            return jsonify({"ok": False, "error": "A valid target category is required."}), 400
        if "force" in payload and not isinstance(payload.get("force"), bool):
            return jsonify({"ok": False, "error": "force must be true or false."}), 400
        if target_title.lower() == series_title.lower() and target_category == category:
            return jsonify({"ok": False, "error": "Source and target series are the same."}), 400
        target_items, _target_anchor, _target_adult = _resolve_series_group_items(target_title, target_category)
        target_tmdb = next((it.get("tmdb_id") for it in target_items if it.get("tmdb_id")), None)
        target_anilist = next((it.get("anilist_id") for it in target_items if it.get("anilist_id")), None)
        target_meta = db.get_series_meta(
            target_category,
            db.series_identity_key(target_category, target_title, target_tmdb, target_anilist),
        ) or {}
        target_tmdb = target_meta.get("tmdb_id") or target_tmdb
        target_anilist = target_meta.get("anilist_id") or target_anilist
        for item in items:
            if int(item.get("classification_locked") or 0) and not bool(payload.get("force", False)):
                skipped += 1
                skipped_ids.append(int(item.get("id") or 0))
                continue
            try:
                if db.update_media_series_assignment(
                    int(item["id"]), target_title, target_category, target_tmdb, target_anilist,
                ):
                    updated += 1
                else:
                    _fail(item, "Episode was not updated.")
            except Exception as exc:
                _fail(item, str(exc))
        new_key = db.series_identity_key(
            target_category, target_title, target_tmdb, target_anilist,
        )
        if updated:
            if new_key != series_key:
                if updated == len(items):
                    db.delete_series_meta(category, series_key)
                target_meta = target_meta or (db.get_series_meta(category, series_key) or {})
            db.upsert_series_meta(
                target_category, new_key, display_title=target_meta.get("display_title") or target_title,
                year=target_meta.get("year"),
                poster_url=target_meta.get("poster_url"),
                plot=target_meta.get("plot"),
                genres=target_meta.get("genres"),
                cast=target_meta.get("cast"),
                studio=target_meta.get("studio"),
                tmdb_id=target_tmdb, anilist_id=target_anilist,
            )
            result_title = target_title
            result_category = target_category
            result_key = new_key
        else:
            result_title = series_title
        message = f"Merged {updated} episode{'' if updated == 1 else 's'} into \"{target_title}\"."
        if skipped:
            message += f" {skipped} locked episode{'' if skipped == 1 else 's'} skipped."
        if failed:
            message += f" {failed} failed."

    elif action == "split_series":
        raw_ids = payload.get("media_ids")
        if not isinstance(raw_ids, list) or not raw_ids:
            return jsonify({"ok": False, "error": "media_ids must be a non-empty list of positive integers."}), 400
        selected_ids: List[int] = []
        for value in raw_ids:
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                return jsonify({"ok": False, "error": "media_ids must contain only positive integers."}), 400
            if value not in selected_ids:
                selected_ids.append(value)
        if len(selected_ids) > 1000:
            return jsonify({"ok": False, "error": "media_ids is limited to 1000 items."}), 400
        new_title = " ".join(str(payload.get("new_series_title") or "").split()).strip()
        if not new_title:
            return jsonify({"ok": False, "error": "new_series_title is required."}), 400
        if len(new_title) > 300:
            return jsonify({"ok": False, "error": "new_series_title is too long."}), 400
        new_category = str(payload.get("new_category") or category).strip().lower()
        if new_category not in db.VALID_CATEGORIES - {"uncategorized"}:
            return jsonify({"ok": False, "error": "A valid target category is required."}), 400
        item_by_id = {int(item.get("id") or 0): item for item in items}
        unknown_ids = [mid for mid in selected_ids if mid not in item_by_id]
        if unknown_ids:
            return jsonify({
                "ok": False,
                "error": "media_ids must belong to this series.",
                "unknown_media_ids": unknown_ids,
            }), 400
        if len(selected_ids) >= len(items):
            return jsonify({
                "ok": False,
                "error": "Split must leave at least one episode in the original series.",
            }), 400
        for media_id in selected_ids:
            item = item_by_id[media_id]
            try:
                # Clearing provider IDs makes the new title the canonical key,
                # otherwise the shared provider ID would regroup the split rows.
                if db.update_media_series_assignment(media_id, new_title, new_category, None, None):
                    updated += 1
                else:
                    _fail(item, "Episode was not updated.")
            except Exception as exc:
                _fail(item, str(exc))
        new_key = db.series_identity_key(new_category, new_title)
        if updated:
            db.upsert_series_meta(new_category, new_key, display_title=new_title)
        extra_result["split"] = {
            "series_title": new_title,
            "category": new_category,
            "series_key": new_key,
            "updated": updated,
        }
        message = f"Split {updated} episode{'' if updated == 1 else 's'} into \"{new_title}\"."
        if failed:
            message += f" {failed} failed."

    elif action == "split_pack":
        kind = str(payload.get("kind") or "").strip().lower()
        item_id = str(payload.get("item_id") or "").strip()
        requested_key = str(payload.get("pack_key") or "").strip()
        if requested_key:
            parts = requested_key.split(":")
            if len(parts) < 2:
                return jsonify({"ok": False, "error": "Invalid pack identity."}), 400
            kind = kind or parts[0].strip().lower()
            item_id = item_id or parts[1].strip()
        if (kind and not re.fullmatch(r"[a-z0-9_-]{1,64}", kind)) or (
            item_id and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", item_id)
        ):
            return jsonify({"ok": False, "error": "Invalid pack identity."}), 400

        item_parent_keys = {
            db.pack_key(item.get("torbox_kind"), item.get("torbox_item_id"))
            for item in items
            if item.get("torbox_kind") and item.get("torbox_item_id") not in (None, "")
        }
        associated_rows = _series_pack_rows(items)
        associated_keys = {
            str(row.get("pack_key") or "") for row in associated_rows if row.get("pack_key")
        }
        if requested_key:
            base_key = db.pack_key(kind, item_id) if kind and item_id else ""
            if not base_key or not (
                requested_key == base_key or requested_key.startswith(base_key + ":")
            ):
                return jsonify({"ok": False, "error": "Invalid pack identity."}), 400
            if requested_key not in associated_keys and requested_key not in item_parent_keys:
                return jsonify({"ok": False, "error": "This pack is not part of the series."}), 404
            target_keys = [requested_key]
        elif kind or item_id:
            if not kind or not item_id:
                return jsonify({"ok": False, "error": "kind and item_id (or pack_key) are required."}), 400
            base_key = db.pack_key(kind, item_id)
            if base_key in associated_keys or base_key in item_parent_keys:
                target_keys = [base_key]
            else:
                target_keys = sorted(
                    key for key in associated_keys | item_parent_keys
                    if key.startswith(base_key + ":")
                )
                if not target_keys:
                    return jsonify({"ok": False, "error": "This pack is not part of the series."}), 404
        else:
            target_keys = sorted(associated_keys | item_parent_keys)
            if not target_keys:
                return jsonify({"ok": False, "error": "No TorBox Pack is associated with this series."}), 404

        settings_by_key = {
            str(row.get("pack_key") or ""): row
            for row in (db.pack_settings_list() or [])
            if row.get("pack_key")
        }
        try:
            for target_key in target_keys:
                parts = target_key.split(":", 2)
                base_setting = settings_by_key.get(
                    db.pack_key(parts[0], parts[1]),
                ) or {}
                existing_setting = settings_by_key.get(target_key) or base_setting
                db.pack_settings_set(
                    parts[0],
                    parts[1],
                    "off",
                    str(existing_setting.get("series_title") or ""),
                    int(existing_setting.get("episode_start") or 1),
                    pack_key_value=target_key,
                )
            updated = int(db.consolidate_series_groups() or 0)
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"ok": False, "error": str(exc)}), 500
        message = (
            f"{len(target_keys)} pack{'' if len(target_keys) == 1 else 's'} set to off; "
            f"{updated} row{'' if updated == 1 else 's'} re-consolidated."
        )
        result_title = series_title

    else:  # remove_grouping
        for item in items:
            try:
                if db.clear_media_grouping(int(item["id"])):
                    updated += 1
                else:
                    _fail(item, "Episode was not updated.")
            except Exception as exc:
                _fail(item, str(exc))
        message = f"Removed grouping from {updated} episode{'' if updated == 1 else 's'}. Files were not deleted."
        if failed:
            message += f" {failed} failed."
        if updated:
            db.delete_series_meta(category, series_key)

    response_body = {
        "ok": failed == 0,
        "action": action,
        "updated": updated,
        "failed": failed,
        "skipped": skipped,
        "failed_ids": failed_ids,
        "skipped_ids": skipped_ids,
        "errors": errors,
        "message": message,
        "series": {
            "series_title": result_title,
            "category": result_category,
            "series_key": result_key,
            "episode_count": len(items),
        },
    }
    response_body.update(extra_result)
    return jsonify(response_body)


@bp.route("/api/series/check-torbox-cache", methods=["POST"])
def api_series_check_torbox_cache():
    """
    On-demand TorBox Cache check (Torrents + Pro NZB/Usenet) for missing episodes.
    """
    payload = request.get_json(silent=True) or {}
    series_title = (payload.get("series_title") or "").strip()
    category = (payload.get("category") or "tv_show").strip()
    season_num = int(payload.get("season") or 1)
    missing_episodes = [int(x) for x in (payload.get("missing_episodes") or [])]
    tmdb_id = payload.get("tmdb_id")

    if not series_title:
        return jsonify({"ok": False, "error": "series_title is required."}), 400

    settings = db.get_settings()
    api_key = (settings.get("torbox_api_key") or "").strip()
    if not api_key:
        return jsonify({"ok": False, "error": "TorBox API Key is not configured in Settings."}), 400

    user_info = _get_torbox_user_info(api_key)
    is_pro = bool(user_info.get("is_pro"))

    torrent_cands = _search_public_torrent_candidates(
        series_title, season_num, missing_episodes, category, tmdb_id=tmdb_id
    )
    nzb_cands = (
        _search_public_nzb_candidates(
            series_title,
            season_num,
            missing_episodes,
            category=category,
            nzbgeek_api_key=(settings.get("nzbgeek_api_key") or "").strip(),
        )
        if is_pro
        else []
    )

    cached_torrent_hashes = _check_torbox_cached_hashes(
        api_key, "torrent", [c["hash"] for c in torrent_cands]
    )
    cached_nzb_hashes = (
        _check_torbox_cached_hashes(api_key, "usenet", [c["hash"] for c in nzb_cands])
        if is_pro and nzb_cands
        else set()
    )

    results: List[Dict[str, Any]] = []
    for c in torrent_cands:
        is_cached = c["hash"] in cached_torrent_hashes
        row = {**c, "cached": is_cached}
        row["source_card"] = standardize_source(row, channel="series")
        results.append(row)

    for c in nzb_cands:
        is_cached = c["hash"] in cached_nzb_hashes
        row = {**c, "cached": is_cached}
        row["source_card"] = standardize_source(row, channel="series")
        results.append(row)

    missing_set = set(missing_episodes)
    results.sort(
        key=lambda r: (
            0 if r["cached"] else 1,
            0 if (r.get("episode") in missing_set) else 1,
            0 if r["kind"] == "torrent" else 1,
        )
    )

    cached_count = sum(1 for r in results if r["cached"])
    return jsonify(
        {
            "ok": True,
            "is_pro": is_pro,
            "plan": user_info.get("plan", 0),
            "cached_count": cached_count,
            "total_checked": len(results),
            "results": results[:20],
        }
    )


@bp.route("/api/series/episode-search", methods=["POST"])
def api_series_episode_search():
    """Search TorBox cache, public indexers and Roxxy for missing episodes."""
    payload = request.get_json(silent=True) or {}
    series_title = (payload.get("series_title") or "").strip()
    category = (payload.get("category") or "tv_show").strip().lower()
    season = payload.get("season")
    raw_episodes = payload.get("episodes")

    if not series_title:
        return jsonify({"ok": False, "error": "series_title is required."}), 400
    if category not in ("tv_show", "anime", "donghua"):
        return jsonify({"ok": False, "error": "Episode search only supports TV Show, Anime, or Donghua."}), 400
    try:
        season_num = int(season or 1)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Invalid season."}), 400
    if season_num < 1:
        return jsonify({"ok": False, "error": "Invalid season."}), 400
    if not isinstance(raw_episodes, list) or not raw_episodes:
        return jsonify({"ok": False, "error": "The episode list to search is empty."}), 400
    episodes: List[int] = []
    for value in raw_episodes:
        try:
            number = int(value)
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "Invalid episode number."}), 400
        if number < 1:
            return jsonify({"ok": False, "error": "Invalid episode number."}), 400
        if number not in episodes:
            episodes.append(number)

    started = time.time()
    tmdb_id = payload.get("tmdb_id")
    try:
        tmdb_id = int(tmdb_id) if tmdb_id else None
    except (TypeError, ValueError):
        tmdb_id = None

    result = _search_episode_release_candidates(series_title, category, season_num, episodes, tmdb_id=tmdb_id)
    for episode_group in result.get("episodes") or []:
        for candidate in episode_group.get("candidates") or []:
            candidate["source_card"] = standardize_source(candidate, channel="series")
    result["elapsed_ms"] = int((time.time() - started) * 1000)
    return jsonify(result)


@bp.route("/api/torbox/add-cached", methods=["POST"])
def api_torbox_add_cached():
    """Adapter kept for older clients; the shared dispatcher calls the core."""
    return _add_cached_payload(request.get_json(silent=True) or {})


def _add_cached_payload(payload: Dict[str, Any]) -> Any:
    """
    Adds a cached or uncached magnet torrent / NZB link directly to TorBox Cloud and monitors completion.
    Supports optional `replace_media_id` for Quality Upgrade (deletes old physical file after import).
    """
    payload = dict(payload) if isinstance(payload, dict) else {}
    payload = discovery_sources.prepare(payload)
    kind = (payload.get("kind") or "torrent").strip().lower()
    try:
        payload = attach_request_envelope(
            payload,
            source_type=kind,
            surface="discovery",
        )
    except DownloadRequestError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    cache_mode = str(payload.get("cache_mode") or "uncached").strip().lower()
    if cache_mode not in ("cached", "uncached"):
        cache_mode = "uncached"
    magnet = (payload.get("magnet") or "").strip()
    nzb_url = (payload.get("nzb_url") or "").strip()
    name = (payload.get("title") or "").strip()
    series_title = (payload.get("series_title") or "").strip()
    category = (payload.get("category") or "").strip().lower()
    try:
        season = int(payload.get("season") or 1)
    except (TypeError, ValueError):
        season = 1
    if season < 1 or season > 200:
        season = 1
    try:
        episode = int(payload.get("episode") or 0)
    except (TypeError, ValueError):
        episode = 0
    if episode <= 0 or episode > 10000:
        episode = None
    replace_media_id = payload.get("replace_media_id")
    delete_remote_on_replace = bool(payload.get("delete_remote_on_replace", True))
    hint_metadata = _sanitize_import_metadata(payload.get("metadata"))
    hint_subtitles = _sanitize_import_subtitles(payload.get("subtitles"))
    expected_filename = os.path.basename(
        str(payload.get("expected_filename") or "").strip()
    )[:200]
    poster_url = str(
        payload.get("poster_url") or hint_metadata.get("poster") or ""
    ).strip()[:2048]
    # Addon-sourced downloads keep the category their manifest defines
    # (English Adult/OnlyFans, IndonesiaMovies, Donghua); only unspecific
    # submissions are re-classified from the hint.
    category = _apply_manifest_category_lock(
        category,
        hint_metadata,
        expected_filename,
        str(payload.get("parent_name") or ""),
    )

    settings = db.get_settings()
    api_key = (settings.get("torbox_api_key") or "").strip()
    if not api_key:
        return jsonify({"ok": False, "error": "TorBox API Key is not configured."}), 400

    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        if kind == "usenet":
            if cache_mode == "cached":
                return jsonify({"ok": False, "error": "NZB cache status cannot be confirmed from indexer results; submit it as NZB to TorBox."}), 409
            if payload.get("nzb_indexer") or payload.get("nzb_item_id"):
                import discovery_indexers as disc_idx
                try:
                    nzb_filename, nzb_content = adult_nzb.download_nzb(
                        payload.get("nzb_indexer"), payload.get("nzb_item_id")
                    )
                except disc_idx.NzbDownloadError as exc:
                    logger.warning(
                        "NZB fetch failed for %s: %s", payload.get("nzb_indexer"), type(exc).__name__
                    )
                    failure: Dict[str, Any] = {
                        "ok": False,
                        "error": str(exc),
                        "indexer": payload.get("nzb_indexer"),
                        "retryable": True,
                    }
                    if getattr(exc, "premium", False):
                        failure["premium"] = True
                        failure["hint"] = "NZBFinder API keys only work on premium accounts."
                    return jsonify(failure), 502
                except ValueError as exc:
                    return jsonify({"ok": False, "error": str(exc)}), 400
                except Exception as exc:
                    logger.warning("NZB fetch failed for %s: %s", payload.get("nzb_indexer"), type(exc).__name__)
                    return jsonify({
                        "ok": False,
                        "error": "The NZB file could not be fetched from the indexer. Try another indexer or retry in a moment.",
                        "indexer": payload.get("nzb_indexer"),
                        "retryable": True,
                    }), 502
                multipart_fields = {
                    "file": (nzb_filename, nzb_content, "application/x-nzb"),
                    "name": (None, name or "Usenet Download"),
                }
            else:
                safe, url_error = _validate_usenet_link(nzb_url)
                if not safe:
                    return jsonify({"ok": False, "error": url_error}), 400
                multipart_fields = {
                    "link": (None, nzb_url),
                    "name": (None, name or "Usenet Download"),
                }
            resp = meta_eng.HTTP_SESSION.post(
                f"{TORBOX_API_BASE}/usenet/createusenetdownload",
                headers=headers,
                files=multipart_fields,
                timeout=30,
            )
        else:
            if not magnet:
                return jsonify({"ok": False, "error": "Magnet link is missing."}), 400
            if cache_mode == "cached":
                hash_match = re.search(r"urn:btih:([A-Fa-f0-9]{40}|[A-Za-z2-7]{32})", magnet, re.I)
                if not hash_match:
                    return jsonify({"ok": False, "error": "Invalid magnet hash; cache status cannot be verified."}), 400
                cache_status: Dict[str, Any] = {}
                known_cached = _check_torbox_cached_hashes(
                    api_key, "torrent", [hash_match.group(1).lower()], diagnostics=cache_status
                )
                if not cache_status.get("ok"):
                    logger.warning("Cached torrent submission blocked: cache_check=%s", cache_status.get("reason") or cache_status.get("http_status"))
                    return jsonify({"ok": False, "error": "TorBox cache status could not be verified. Try again or choose Torrent uncached."}), 503
                if hash_match.group(1).lower() not in known_cached:
                    return jsonify({"ok": False, "error": "Torrent is not cached in TorBox yet. Choose the Torrent uncached option."}), 409
            if name and "&dn=" not in magnet.lower():
                magnet = f"{magnet}&dn={quote_plus(name)}"
            multipart_fields = {
                "magnet": (None, magnet),
                "seed": (None, "1"),
                "allow_zip": (None, "true"),
                "add_only_if_cached": (None, "true" if cache_mode == "cached" else "false"),
            }
            if name:
                multipart_fields["name"] = (None, name)

            resp = meta_eng.HTTP_SESSION.post(
                f"{TORBOX_API_BASE}/torrents/createtorrent",
                headers=headers,
                files=multipart_fields,
                timeout=30,
            )

        body: Dict[str, Any] = {}
        if resp.content:
            try:
                body = resp.json()
            except Exception:
                body = {"detail": resp.text[:250].strip()}

        if resp.status_code in (200, 201) and body.get("success", True):
            data_obj = body.get("data") or {}
            created_id = str(
                data_obj.get("torrent_id")
                or data_obj.get("usenetdownload_id")
                or data_obj.get("usenet_id")
                or data_obj.get("id")
                or ""
            )
            if not created_id and kind == "usenet" and name:
                # TorBox has returned both `usenetdownload_id` and older
                # `usenet_id` keys; when neither is present, resolve the row it
                # just created by release name so the monitor still imports it.
                try:
                    import torbox_api
                    found = torbox_api.find_usenet_by_title(api_key, name)
                except Exception:
                    found = None
                if isinstance(found, dict):
                    created_id = str(found.get("id") or "")
            if created_id:
                TORBOX_MONITOR.track(
                    kind=kind,
                    item_id=created_id,
                    title=name,
                    series_title=series_title,
                    category=category,
                    season=season,
                    replace_media_id=int(replace_media_id) if replace_media_id else None,
                    delete_remote_on_replace=delete_remote_on_replace,
                    poster_url=poster_url,
                    poster=payload.get("poster"),
                    metadata=hint_metadata or None,
                    subtitles=hint_subtitles or None,
                    expected_filename=expected_filename,
                    episode=episode,
                    source_label=_import_origin_label(hint_metadata, category),
                )

            detail_msg = body.get("detail") or f"Added '{name or kind}' to TorBox Cloud!"
            upgrade_note = " (Quality Upgrade: the old version will be deleted after the import finishes)" if replace_media_id else ""
            return jsonify(
                {
                    "ok": True,
                    "tracked_id": created_id,
                    "message": f"{detail_msg}{upgrade_note} — Auto-monitoring enabled.",
                }
            )

        err_detail = body.get("detail") or body.get("error") or f"TorBox API HTTP {resp.status_code}"
        logger.warning(
            "TorBox add rejected: kind=%s cache_mode=%s http_status=%s error_code=%s reason=%s",
            kind, cache_mode, int(resp.status_code), _sanitize_error_text(body.get("error") or "", 64),
            _sanitize_error_text(err_detail, 180),
        )
        client_status = int(resp.status_code) if 400 <= int(resp.status_code) < 600 else 502
        return jsonify({"ok": False, "error": err_detail}), client_status
    except Exception as exc:
        return jsonify({"ok": False, "error": f"Failed to add to TorBox: {exc}"}), 500


@bp.route("/api/torbox/watch-status", methods=["GET"])
def api_torbox_watch_status():
    """Returns progress of monitored TorBox downloads and any newly auto-imported items."""
    consume_imported = request.args.get("consume_imported", "1").strip() != "0"
    return jsonify({"ok": True, **TORBOX_MONITOR.status(consume_imported=consume_imported)})


@bp.route("/api/torbox/watch/<kind>/<item_id>/cancel", methods=["POST"])
def api_torbox_watch_cancel(kind: str, item_id: str):
    """User-initiated cancel of a monitored TorBox cloud download.

    Only valid while the download has not finished. Finishing moves the entry to
    the auto-import queue, so a late cancel is rejected with 409 and the import
    continues. When cancelled, the TorBox cloud item is deleted best-effort via
    the same control endpoint ``media_actions`` uses, then the monitor row and
    import hint are dropped.
    """
    kind = str(kind or "").strip().lower()
    item_id = str(item_id or "").strip()
    if kind not in ("torrent", "usenet", "webdl"):
        return jsonify({"ok": False, "error": "Unknown TorBox item type."}), 400
    if not item_id:
        return jsonify({"ok": False, "error": "TorBox item ID is required."}), 400

    state = TORBOX_MONITOR.watch_entry_state(kind, item_id)
    if not state.get("found"):
        return jsonify({"ok": False, "error": "TorBox download is not being monitored."}), 404
    if state.get("finished"):
        return jsonify(
            {
                "ok": False,
                "error": "Download already finished; auto-add is in progress. Cancel is disabled.",
                "finished": True,
            }
        ), 409

    settings = db.get_settings()
    api_key = (settings.get("torbox_api_key") or "").strip()
    if not api_key:
        return jsonify({"ok": False, "error": "TorBox API Key is not configured."}), 400

    # Cancel locally first (atomic pop from the watchlist) so the monitor loop
    # cannot move this entry into auto-import while the TorBox delete is in
    # flight. If TorBox rejects the delete, restore the entry for a retry.
    status = TORBOX_MONITOR.cancel(kind, item_id)
    if not status.get("ok"):
        if status.get("finished"):
            return jsonify(
                {
                    "ok": False,
                    "error": "Download already finished; auto-add is in progress. Cancel is disabled.",
                    "finished": True,
                }
            ), 409
        return jsonify({"ok": False, "error": "TorBox download is not being monitored."}), 404

    deletion = delete_torbox_cloud_item(api_key, kind, item_id)
    if not deletion.get("ok"):
        # Mirror media_actions: if the TorBox delete is rejected, keep the watch
        # so the user can retry the cancel instead of orphaning the download.
        TORBOX_MONITOR.restore_cancelled(kind, item_id, status.get("entry"))
        return jsonify({"ok": False, "error": deletion.get("error") or "TorBox delete failed."}), 502

    return jsonify(
        {
            "ok": True,
            "cancelled": True,
            "key": status.get("key"),
            "kind": kind,
            "item_id": item_id,
            "torbox_deleted": bool(deletion.get("deleted")),
            "torbox_already_missing": bool(deletion.get("already_missing")),
            "message": "Download cancelled and removed from monitoring.",
        }
    ), 200


@bp.route("/api/series/download-status", methods=["GET"])
def api_series_download_status():
    """Progress of downloads started from one series panel.

    Reads the monitor without consuming completion events so the Downloads view
    and the series panel can both observe the same import.
    """
    series_title = (request.args.get("series_title") or "").strip()
    if not series_title:
        return jsonify({"ok": False, "error": "series_title is required."}), 400
    season_raw = (request.args.get("season") or "").strip()
    season = int(season_raw) if season_raw.isdigit() else None

    snapshot = TORBOX_MONITOR.status(consume_imported=False)
    active = _filter_series_downloads(snapshot.get("active") or [], series_title, season)
    syncing = _filter_series_downloads(snapshot.get("syncing") or [], series_title, season)
    imported = _filter_series_downloads(snapshot.get("newly_imported") or [], series_title, season)
    return jsonify(
        {
            "ok": True,
            "series_title": series_title,
            "season": season,
            "active": active,
            "syncing": syncing,
            "newly_imported": imported,
            "active_count": len(active) + len(syncing),
        }
    )
