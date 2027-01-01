import hashlib
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Tuple

import requests
from flask import Flask, jsonify, request
from werkzeug.exceptions import HTTPException

import database_manager as db
import classification_engine as class_eng
import metadata_engine as meta_eng
import adult_discovery as adult_disc
import adult_streams
import library_workers

from logging_setup import setup_server_logging
from request_guard import (
    LOOPBACK_HOSTS as _LOOPBACK_HOSTS,
    guard_cross_site_writes as _guard_cross_site_writes,
)
from torbox_api import (
    _check_torbox_cached_hashes,
    _get_torbox_user_info,
)
from torbox_monitor import (
    TORBOX_MONITOR,
    TORBOX_RECENT_IMPORT_TTL_SECONDS,
    TorboxDownloadMonitor,
    _TORBOX_IMPORT_HINTS,
    _forget_import_hints,
)
import torbox_monitor
import torbox_sync
from torbox_sync import _sync_torbox_cloud_worker
from library_workers import _classify_pending_worker
from import_policy import (
    _apply_series_hint,
    _classify_import_hint,
    _guard_adult_reclassification,
    _import_hint_media_payload,
    _preserve_evidence_backed_category,
    _reclassification_category_change_allowed,
    _release_quality_score,
    _sanitize_import_metadata,
    _sanitize_import_subtitles,
    _unmatched_movie_should_be_adult,
)
from search_providers import (
    _EPISODE_SEARCH_MAX_EPISODES,
    _1337x_episode_candidates,
    _anidex_episode_candidates,
    _animetosho_episode_candidates,
    _binsearch_episode_candidates,
    _btdigg_episode_candidates,
    _drunkenslug_episode_candidates,
    _episode_release_candidate,
    _eztv_episode_candidates,
    _knaben_episode_candidates,
    _newznab_episode_candidates,
    _nyaa_episode_candidates,
    _nzbgeek_episode_candidates,
    _nzbfinder_episode_candidates,
    _nzbindex_episode_candidates,
    _nzbking_episode_candidates,
    _parse_size_bytes,
    _prowlarr_episode_candidates,
    _release_show_matches,
    _resolve_imdb_id_from_tmdb,
    _sanitize_error_text,
    _subsplease_episode_candidates,
    _torrentio_episode_candidates,
    _tpb_episode_candidates,
    _tvmaze_series_title,
)
from roxxy_module import roxxy_bp
from roxxy_download_engine import localdl_bp

# Domain helpers moved out of this module.  They are imported back here so the
# route dependency injection and legacy ``app.<helper>`` call sites keep working.
from adult_service import (
    _ADULT_LOCAL_JOB_FIELDS,
    _adult_download_entries,
    _adult_library_matches,
    _adult_tombstone_matches,
    annotate_adult_library,
    annotate_indo_library,
)
from discovery_support import (
    DISCOVERY_CATEGORIES,
    DISCOVER_CACHE_TTL,
    _DISCOVER_CACHE,
    _DISCOVER_CACHE_LOCK,
    _PROXY_IMAGE_MAX_BYTES,
    _PROXY_MAX_REDIRECTS,
    _discover_failure_message,
    _filter_series_downloads,
    _poster_host_allowed,
    _validate_usenet_link,
)
from intelligence_service import _library_intelligence_related
from manifest_policy import (
    _MANIFEST_LOCKED_CATEGORIES,
    _apply_manifest_category_lock,
)
from media_actions import _launch_items_in_player, delete_media_physical
from media_payloads import (
    _attach_subtitle_track_summaries,
    _get_item_subtitle_tracks,
    _get_playback_subtitle_tracks,
    _public_item,
    _public_items,
    _public_playlist,
    _public_playlists,
    _srt_text_to_webvtt,
)
from playlist_service import (
    _append_playlist_worker,
    _create_playlist_worker,
    _generate_m3u_content,
    _generate_m3u_file,
    _is_m3u_file_fresh,
    _read_m3u_media_entries,
    _resolve_runtime_playlist_path,
)
from settings_service import _probe_api_key
from task_telemetry import (
    _TASK_STATS_TTL_SECONDS,
    _task_stats_cache,
    _task_telemetry_stats,
)
from webdl_service import (
    _WEB_DL_HOSTERS_CACHE,
    _WEB_DL_RECENT_LINKS,
    _WEB_DL_SUBMIT_PER_HOUR,
    _WEB_DL_SUBMIT_TIMES,
    _torbox_webdl_hosters,
    _webdl_submit,
)

APP_VERSION = "v2.0"  # single source of truth; templates render this

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _compute_asset_version(base_dir: str) -> str:
    """Content-derived cache buster for /static assets.

    APP_VERSION only changes on a release, but static JS/CSS change far more
    often. Versioned static responses are cached ``immutable`` for a year, so a
    stale APP_VERSION would pin browsers to an old controller forever. Hash the
    front-end sources instead, so any edit yields a new ``?v=`` automatically.
    """
    watch_dirs = (
        os.path.join(base_dir, "static", "ui"),
        os.path.join(base_dir, "static", "your-videos"),
    )
    watch_files = (os.path.join(base_dir, "static", "favicon.ico"),)
    digest = hashlib.sha256()
    paths = list(watch_files)
    for directory in watch_dirs:
        for root, _dirs, files in os.walk(directory):
            for name in sorted(files):
                if name.endswith((".js", ".css", ".html")):
                    paths.append(os.path.join(root, name))
    for path in sorted(set(paths)):
        if not os.path.isfile(path):
            continue
        digest.update(os.path.relpath(path, base_dir).replace(os.sep, "/").encode("utf-8"))
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                digest.update(chunk)
    return f"{APP_VERSION}-{digest.hexdigest()[:12]}"


ASSET_VERSION = _compute_asset_version(BASE_DIR)

app = Flask(
    __name__,
    template_folder=os.path.join(BASE_DIR, "templates"),
    static_folder=os.path.join(BASE_DIR, "static"),
)
app.register_blueprint(roxxy_bp)
from roxxy_download_engine import localdl_bp
app.register_blueprint(localdl_bp)


@app.context_processor
def _inject_asset_version():
    """Expose the content-derived cache buster to every template."""
    return {"asset_version": ASSET_VERSION}


app.before_request(_guard_cross_site_writes)


@app.before_request
def _api_request_timer():
    if request.path.startswith("/api/"):
        request.environ["tbh.request_started"] = time.perf_counter()


@app.errorhandler(Exception)
def _api_exception_handler(error):
    """Keep uncaught API failures JSON-shaped without exposing internals."""
    if request.path.startswith("/api/"):
        if isinstance(error, HTTPException):
            status = error.code or 500
            message = error.description or error.name
        else:
            status = 500
            app.logger.exception("Unhandled API error: %s", error)
            message = "Internal server error."
        return jsonify({"ok": False, "error": message}), status
    if isinstance(error, HTTPException):
        # Non-API routing/HTTP misses keep their real status (e.g. 404 for a
        # removed route) instead of bubbling into a 500 here.
        return error.get_response()
    raise error


@app.after_request
def _api_response_metrics(response):
    """Expose lightweight API timing and response-size diagnostics."""
    if request.path.startswith("/api/"):
        started = request.environ.get("tbh.request_started")
        if started is not None:
            response.headers["X-TMH-Response-Time-Ms"] = str(round((time.perf_counter() - started) * 1000, 2))
        # Never materialize a streamed body to measure it: calling
        # ``calculate_content_length()`` on a generator response drains the
        # whole stream (for a video, the entire file) into memory before the
        # first byte reaches the client, so playback only starts after the
        # full download. ``content_length`` reads the header instead and stays
        # ``None`` when the length is genuinely unknown.
        response.headers["X-TMH-Response-Bytes"] = str(response.content_length or 0)
    return response


@app.after_request
def _api_response_contract(response):
    """Normalize JSON API responses to stable {ok: bool} contract."""
    if not request.path.startswith("/api/") or not response.is_json:
        return response
    try:
        payload = response.get_json(silent=True)
        if isinstance(payload, dict) and "ok" not in payload:
            payload = {"ok": response.status_code < 400, **payload}
            response.set_data(app.json.dumps(payload))
            response.content_type = "application/json"
    except Exception:
        app.logger.exception("API response contract normalization failed")
    return response


@app.after_request
def _static_cache_headers(response):
    """Cache versioned assets for a year; keep unversioned files short-lived.

    Templates append ``?v={{ asset_version }}`` to JS/CSS: the version is
    derived from the front-end source contents (``ASSET_VERSION``), so it
    changes the moment any JS/CSS changes. Those responses are safe to cache
    ``immutable`` for a year. Logos and favicons without a version stay on a
    short cache to keep upgrades visible. HTML pages are never cached, so the
    version pointers they carry are always fresh.
    """
    if request.path.startswith("/static/"):
        if request.args.get("v"):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        elif "Cache-Control" not in response.headers:
            response.headers["Cache-Control"] = "public, max-age=300"
    elif response.headers.get("Content-Type", "").split(";")[0].strip() == "text/html":
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response

# The workers live in separate modules; keep their log lines on the app logger.
library_workers.set_logger(app.logger)
torbox_sync.set_logger(app.logger)


# The monitor lives in torbox_monitor; wire its two app-local collaborators
# once, after delete_media_physical is available.
torbox_monitor.configure_import_runtime(
    sync_worker=_sync_torbox_cloud_worker,
    delete_media_physical=delete_media_physical,
)


# ==================== DISCOVERY, SERIES & TORBOX CACHE HELPERS ====================

# Kept in app.py so the /api/discover/search-cache route keeps patching
# app._check_torbox_cached_hashes through this wrapper.
def _check_cached_hashes_chunked(
    api_key: str,
    kind: str,
    hashes: List[str],
    subtitle_files_out: Optional[Dict[str, List[str]]] = None,
) -> set:
    unique = list(dict.fromkeys(h for h in hashes if h))[:200]
    cached: set = set()
    for index in range(0, len(unique), 25):
        chunk = unique[index:index + 25]
        if subtitle_files_out is not None and kind == "torrent":
            diag: Dict[str, Any] = {}
            try:
                cached |= _check_torbox_cached_hashes(api_key, kind, chunk, diagnostics=diag)
            except TypeError:
                cached |= _check_torbox_cached_hashes(api_key, kind, chunk)
            sub_map = diag.get("subtitle_files")
            if isinstance(sub_map, dict):
                subtitle_files_out.update(sub_map)
        else:
            cached |= _check_torbox_cached_hashes(api_key, kind, chunk)
    return cached


def _search_episode_release_candidates(
    series_title: str,
    category: str,
    season: int,
    episodes: List[int],
    tmdb_id: Optional[int] = None,
    resolve_tmdb_api: bool = True,
) -> Dict[str, Any]:
    """Aggregate cached TorBox, public indexers and Roxxy for missing episodes."""
    settings = db.get_settings()
    torbox_api_key = (settings.get("torbox_api_key") or "").strip()
    nzbgeek_key = (settings.get("nzbgeek_api_key") or "").strip()
    nzbfinder_key = (settings.get("nzbfinder_api_key") or "").strip()
    drunkenslug_key = (settings.get("drunkenslug_api_key") or "").strip()
    newznab_url = (settings.get("newznab_url") or "").strip()
    newznab_key = (settings.get("newznab_api_key") or "").strip()
    prowlarr_url = (settings.get("prowlarr_url") or "").strip()
    prowlarr_key = (settings.get("prowlarr_api_key") or "").strip()
    query_title, title_source = _tvmaze_series_title(series_title, category)

    wanted = sorted({int(ep) for ep in episodes if str(ep).strip().isdigit() and int(ep) > 0})
    truncated = len(wanted) > _EPISODE_SEARCH_MAX_EPISODES
    target_eps = wanted[:_EPISODE_SEARCH_MAX_EPISODES]

    imdb_id = _resolve_imdb_id_from_tmdb(
        int(tmdb_id) if tmdb_id else None,
        (settings.get("tmdb_api_key") or "").strip(),
        media_type="tv",
    ) if tmdb_id and resolve_tmdb_api else None

    sources: Dict[str, Dict[str, Any]] = {
        "torbox_cache": {
            "key": "torbox_cache",
            "label": "TorBox cache",
            "kind": "cache",
            "state": "ok" if torbox_api_key else "unconfigured",
            "count": 0,
            "error": "",
            "note": "" if torbox_api_key else "TorBox API key is not configured; cached status cannot be checked.",
        },
        "tpb": {"key": "tpb", "label": "The Pirate Bay (APIBay)", "kind": "torrent", "state": "idle", "count": 0, "error": ""},
        "knaben": {"key": "knaben", "label": "Knaben", "kind": "torrent", "state": "idle", "count": 0, "error": ""},
        "eztv": {"key": "eztv", "label": "EZTV", "kind": "torrent", "state": "idle", "count": 0, "error": ""},
        "torrentio": {"key": "torrentio", "label": "Torrentio", "kind": "torrent", "state": "idle", "count": 0, "error": ""},
        "nyaa": {"key": "nyaa", "label": "Nyaa", "kind": "torrent", "state": "idle", "count": 0, "error": ""},
        "animetosho": {"key": "animetosho", "label": "AnimeTosho", "kind": "torrent", "state": "idle", "count": 0, "error": ""},
        "subsplease": {"key": "subsplease", "label": "SubsPlease", "kind": "torrent", "state": "idle", "count": 0, "error": ""},
        "nzbindex": {"key": "nzbindex", "label": "NZBIndex (free)", "kind": "usenet", "state": "idle", "count": 0, "error": ""},
        "binsearch": {"key": "binsearch", "label": "Binsearch (free)", "kind": "usenet", "state": "idle", "count": 0, "error": ""},
        "nzbking": {"key": "nzbking", "label": "NZBKing (free)", "kind": "usenet", "state": "idle", "count": 0, "error": ""},
        "animetosho_nzb": {"key": "animetosho_nzb", "label": "AnimeTosho NZB (free)", "kind": "usenet", "state": "idle", "count": 0, "error": ""},
        "nzbgeek": {
            "key": "nzbgeek",
            "label": "NZBGeek (premium)",
            "kind": "usenet",
            "state": "ok" if nzbgeek_key else "unconfigured",
            "count": 0,
            "error": "",
            "note": "" if nzbgeek_key else "NZBGeek is a paid premium NZB indexer; add the API key in Settings → API keys.",
        },
        "nzbfinder": {
            "key": "nzbfinder",
            "label": "NZBFinder",
            "kind": "usenet",
            "state": "ok" if nzbfinder_key else "unconfigured",
            "count": 0,
            "error": "",
            "note": "" if nzbfinder_key else "NZBFinder is a paid premium NZB indexer; add the API key in Settings → API keys.",
        },
        "drunkenslug": {
            "key": "drunkenslug",
            "label": "DrunkenSlug",
            "kind": "usenet",
            "state": "ok" if drunkenslug_key else "unconfigured",
            "count": 0,
            "error": "",
            "note": "" if drunkenslug_key else "DrunkenSlug is an NZB indexer; add the API key in Settings → API keys.",
        },
        "newznab": {
            "key": "newznab",
            "label": "Newznab",
            "kind": "usenet",
            "state": "ok" if (newznab_url and newznab_key) else "unconfigured",
            "count": 0,
            "error": "",
            "note": "" if (newznab_url and newznab_key) else "Set the Newznab/Jackett URL and API key in Settings → Indexer.",
        },
        "prowlarr": {
            "key": "prowlarr",
            "label": "Prowlarr",
            "kind": "mixed",
            "state": "ok" if (prowlarr_url and prowlarr_key) else "unconfigured",
            "count": 0,
            "error": "",
            "note": "" if (prowlarr_url and prowlarr_key) else "Set the Prowlarr URL and API key in Settings → Indexer.",
        },
        "x1337": {"key": "x1337", "label": "1337x", "kind": "torrent", "state": "idle", "count": 0, "error": ""},
        "anidex": {"key": "anidex", "label": "AniDex", "kind": "torrent", "state": "idle", "count": 0, "error": ""},
        "btdigg": {"key": "btdigg", "label": "BTDigg", "kind": "torrent", "state": "idle", "count": 0, "error": ""},
    }
    if category in ("anime", "donghua"):
        sources["roxxy"] = {
            "key": "roxxy",
            "label": "Roxxy (Donghua)",
            "kind": "torrent",
            "state": "idle",
            "count": 0,
            "error": "",
        }
    else:
        sources["roxxy"] = {
            "key": "roxxy",
            "label": "Roxxy",
            "kind": "torrent",
            "state": "skipped",
            "count": 0,
            "error": "",
            "note": "Roxxy is only used for Anime and Donghua.",
        }

    jobs: List[Tuple[str, Any]] = []
    if category not in ("anime", "donghua"):
        sources["nyaa"]["state"] = "skipped"
        sources["nyaa"]["note"] = "Nyaa is used for Anime and Donghua."
        sources["animetosho"]["state"] = "skipped"
        sources["animetosho"]["note"] = "AnimeTosho is used for Anime and Donghua."
        sources["animetosho_nzb"]["state"] = "skipped"
        sources["animetosho_nzb"]["note"] = "AnimeTosho NZB is used for Anime and Donghua."
        sources["anidex"]["state"] = "skipped"
        sources["anidex"]["note"] = "AniDex is used for Anime and Donghua."
    if category != "anime":
        sources["subsplease"]["state"] = "skipped"
        sources["subsplease"]["note"] = "SubsPlease is used for Anime."
    stremio_id = imdb_id or (f"tmdb:{int(tmdb_id)}" if tmdb_id else "")
    if not stremio_id:
        sources["torrentio"]["state"] = "skipped"
        sources["torrentio"]["note"] = "TMDb/IMDb ID required for Torrentio."
    if not imdb_id:
        sources["eztv"]["state"] = "skipped"
        sources["eztv"]["note"] = "IMDb ID required for EZTV."
    for episode in target_eps:
        jobs.append(("tpb", lambda ep=episode: _tpb_episode_candidates(query_title, season, ep)))
        jobs.append(("knaben", lambda ep=episode: _knaben_episode_candidates(query_title, season, ep, category)))
        jobs.append(("nzbindex", lambda ep=episode: _nzbindex_episode_candidates(query_title, season, ep)))
        jobs.append(("binsearch", lambda ep=episode: _binsearch_episode_candidates(query_title, season, ep)))
        jobs.append(("nzbking", lambda ep=episode: _nzbking_episode_candidates(query_title, season, ep)))
        if category in ("anime", "donghua"):
            jobs.append(("nyaa", lambda ep=episode: _nyaa_episode_candidates(query_title, season, ep)))
            jobs.append(("animetosho", lambda ep=episode: _animetosho_episode_candidates(query_title, season, ep, only_nzb=False)))
            jobs.append(("animetosho_nzb", lambda ep=episode: _animetosho_episode_candidates(query_title, season, ep, only_nzb=True)))
            jobs.append(("anidex", lambda ep=episode: _anidex_episode_candidates(query_title, season, ep)))
        if category == "anime":
            jobs.append(("subsplease", lambda ep=episode: _subsplease_episode_candidates(query_title, season, ep)))
        if nzbgeek_key:
            jobs.append(("nzbgeek", lambda ep=episode: _nzbgeek_episode_candidates(query_title, season, ep, nzbgeek_key)))
        if nzbfinder_key:
            jobs.append(("nzbfinder", lambda ep=episode: _nzbfinder_episode_candidates(
                query_title, season, ep, nzbfinder_key, category)))
        if drunkenslug_key:
            jobs.append(("drunkenslug", lambda ep=episode: _drunkenslug_episode_candidates(
                query_title, season, ep, drunkenslug_key, category)))
        if newznab_key and newznab_url:
            jobs.append(("newznab", lambda ep=episode: _newznab_episode_candidates(
                query_title, season, ep, newznab_url, newznab_key, category)))
        if prowlarr_key and prowlarr_url:
            jobs.append(("prowlarr", lambda ep=episode: _prowlarr_episode_candidates(
                query_title, season, ep, prowlarr_url, prowlarr_key, category)))
        jobs.append(("x1337", lambda ep=episode: _1337x_episode_candidates(query_title, season, ep)))
        jobs.append(("btdigg", lambda ep=episode: _btdigg_episode_candidates(query_title, season, ep)))
        if stremio_id:
            jobs.append(("torrentio", lambda ep=episode, sid=stremio_id: _torrentio_episode_candidates(sid, season, ep)))
    if imdb_id:
        jobs.append(("eztv", lambda: _eztv_episode_candidates(imdb_id, season, target_eps)))

    candidates: List[Dict[str, Any]] = []
    roxxy_holder: Dict[str, Any] = {"result": {}}
    if category in ("anime", "donghua"):
        from roxxy_module import search_episode_releases

        def _roxxy_job() -> List[Dict[str, Any]]:
            roxxy_holder["result"] = search_episode_releases(series_title, season, target_eps, source="donghua")
            return []

        jobs.append(("roxxy", _roxxy_job))

    errors_by_source: Dict[str, str] = {}
    if jobs:
        with ThreadPoolExecutor(max_workers=12) as pool:
            futures = {}
            for key, job in jobs:
                futures[pool.submit(job)] = key
            for future in as_completed(futures):
                key = futures[future]
                try:
                    rows = future.result() or []
                except Exception as exc:
                    errors_by_source.setdefault(key, _sanitize_error_text(exc))
                    continue
                candidates.extend(rows)

    roxxy_result: Dict[str, Any] = roxxy_holder["result"] or {}
    if category in ("anime", "donghua"):
        for candidate in roxxy_result.get("candidates") or []:
            normalized = _episode_release_candidate(
                candidate.get("kind") or "torrent",
                candidate.get("source") or "Roxxy",
                candidate.get("title") or "",
                episode=candidate.get("episode"),
                magnet=candidate.get("magnet") or "",
                nzb_url=candidate.get("nzb_url") or "",
                indexer=candidate.get("indexer") or "",
            )
            if normalized:
                candidates.append(normalized)
        sources["roxxy"].update(
            state="ok" if roxxy_result.get("ok") else "error",
            count=len(roxxy_result.get("candidates") or []),
            error=_sanitize_error_text(roxxy_result.get("error") or "", 300),
        )
        direct = int(roxxy_result.get("direct_streams") or 0)
        if direct:
            sources["roxxy"]["note"] = f"{direct} direct streams (not magnet/NZB) are skipped; open Roxxy to play."
    elif not jobs:
        sources["roxxy"]["state"] = "skipped"

    source_keys = {
        "tpb": {"TPB"},
        "knaben": {"Knaben"},
        "eztv": {"EZTV"},
        "torrentio": {"Torrentio"},
        "nyaa": {"Nyaa"},
        "animetosho": {"AnimeTosho"},
        "subsplease": {"SubsPlease"},
        "nzbindex": {"NZBIndex"},
        "binsearch": {"Binsearch"},
        "nzbking": {"NZBKing"},
        "animetosho_nzb": {"AnimeTosho NZB"},
        "nzbgeek": {"NZBGeek"},
        "nzbfinder": {"NZBFinder"},
        "drunkenslug": {"DrunkenSlug"},
        "newznab": {"Newznab"},
        "prowlarr": {"Prowlarr"},
        "x1337": {"1337x"},
        "anidex": {"AniDex"},
        "btdigg": {"BTDigg"},
        "roxxy": {"Roxxy Donghua", "Roxxy (Donghua)"},
    }
    for key, status in sources.items():
        if key in ("torbox_cache", "roxxy"):
            continue
        if key == "nzbgeek" and not nzbgeek_key:
            continue
        if status["state"] in ("unconfigured", "skipped"):
            continue
        found = sum(1 for c in candidates if c.get("source") in source_keys.get(key, set()))
        if key in errors_by_source:
            status["state"] = "error"
            status["error"] = errors_by_source[key]
        elif found:
            status["state"] = "ok"
            status["count"] = found
        else:
            status["state"] = "empty"

    # Unique by source/hash/title, keeping the row that first found it.
    seen: set = set()
    unique_candidates: List[Dict[str, Any]] = []
    for candidate in candidates:
        key = (candidate.get("kind"), candidate.get("hash"), candidate.get("episode"))
        if key in seen:
            continue
        seen.add(key)
        unique_candidates.append(candidate)

    torrent_subtitle_files: Dict[str, List[str]] = {}
    cached_torrents = _check_cached_hashes_chunked(
        torbox_api_key,
        "torrent",
        [c["hash"] for c in unique_candidates if c["kind"] == "torrent" and c.get("hash")],
        subtitle_files_out=torrent_subtitle_files,
    ) if torbox_api_key else set()
    user_info = _get_torbox_user_info(torbox_api_key) if torbox_api_key else {"is_pro": False, "plan": 0}
    cached_usenet = (
        _check_cached_hashes_chunked(
            torbox_api_key, "usenet", [c["hash"] for c in unique_candidates if c["kind"] == "usenet" and c.get("hash")]
        )
        if torbox_api_key and user_info.get("is_pro")
        else set()
    )
    for candidate in unique_candidates:
        if candidate["kind"] == "torrent":
            candidate["cached"] = candidate["hash"] in cached_torrents
            subs = torrent_subtitle_files.get(candidate["hash"]) or []
            if candidate["cached"] and subs:
                candidate["has_subtitle_files"] = True
                candidate["subtitle_files"] = subs
        else:
            # Usenet cache is keyed on the NZB file hash, but indexer results only
            # give a title. A match means cached; otherwise the state is unknown.
            candidate["cached"] = True if candidate["hash"] in cached_usenet else None
    sources["torbox_cache"]["count"] = sum(1 for c in unique_candidates if c["cached"] is True)
    usenet_unknown = sum(1 for c in unique_candidates if c["kind"] == "usenet" and c["cached"] is None)
    if usenet_unknown:
        note = "NZB cache status cannot be confirmed (TorBox uses the NZB file hash, not the title)."
        existing = sources["torbox_cache"].get("note") or ""
        sources["torbox_cache"]["note"] = f"{existing} {note}".strip()
    if torbox_api_key and not user_info.get("is_pro"):
        sources["torbox_cache"]["note"] = "TorBox Standard: Usenet/NZB cache is not checked (requires Pro)."

    unique_candidates.sort(
        key=lambda c: (
            0 if c.get("cached") else 1,
            -(c.get("seeders") or 0),
            -_release_quality_score(c.get("title") or ""),
            -(c.get("size") or 0),
            c.get("title") or "",
        )
    )

    buckets: Dict[int, List[Dict[str, Any]]] = {ep: [] for ep in target_eps}
    packs: List[Dict[str, Any]] = []
    for candidate in unique_candidates:
        episode = candidate.get("episode")
        if episode in buckets:
            buckets[episode].append(candidate)
        else:
            packs.append(candidate)

    episode_rows = [
        {"episode": ep, "candidates": buckets[ep], "cached_count": sum(1 for c in buckets[ep] if c["cached"])}
        for ep in target_eps
    ]
    if packs:
        episode_rows.append({
            "episode": None,
            "label": "Season pack / no episode number",
            "candidates": packs,
            "cached_count": sum(1 for c in packs if c["cached"]),
        })

    notes: List[str] = []
    if title_source == "tvmaze" and query_title.lower() != series_title.strip().lower():
        notes.append(f"Search title uses the TVMaze name: {query_title}.")
    if truncated:
        notes.append(f"Search limited to {_EPISODE_SEARCH_MAX_EPISODES} episodes per request.")
    if not nzbgeek_key:
        notes.append("NZBGeek (premium) is not configured. Free NZB indexers are often empty for new episodes; public torrents can also have few seeders.")
    if category not in ("anime", "donghua"):
        notes.append("Roxxy is not used for this category.")
    if category == "anime":
        notes.append("SubsPlease uses a feed of the 50 latest releases; results are limited to currently airing episodes.")

    return {
        "ok": True,
        "series_title": series_title,
        "query_title": query_title,
        "title_source": title_source,
        "category": category,
        "season": int(season),
        "episodes": episode_rows,
        "candidates": unique_candidates,
        "cached_count": sum(1 for c in unique_candidates if c.get("cached")),
        "total_checked": len(unique_candidates),
        "torbox": {
            "configured": bool(torbox_api_key),
            "is_pro": bool(user_info.get("is_pro")),
            "plan": user_info.get("plan", 0),
        },
        "sources": list(sources.values()),
        "notes": notes,
        "truncated": truncated,
        "roxxy": {
            "ok": bool(roxxy_result.get("ok")),
            "catalogs": roxxy_result.get("catalogs", 0),
            "metas": roxxy_result.get("metas", 0),
            "error": _sanitize_error_text(roxxy_result.get("error", ""), 300),
        } if category in ("anime", "donghua") else None,
    }


# Route modules are imported after every helper is defined. Collaborators that
# still live here are assigned explicitly so running ``python app.py`` does not
# import this module a second time under its package name.
import routes_pages
import routes_discovery
import routes_media
import routes_adult
import routes_webdl
import routes_tasks
import routes_playlists
import routes_system
import routes_admin
import routes_smart
import routes_subtitle_quality
import routes_movies
import routes_trakt
import routes_curated
import routes_news
import routes_downloads
import routes_catalog

_ROUTE_DEPENDENCIES = (
    (routes_pages, (
        "APP_VERSION",
    )),
    (routes_discovery, (
        "APP_VERSION",
        "DISCOVERY_CATEGORIES",
        "DISCOVER_CACHE_TTL",
        "_DISCOVER_CACHE",
        "_DISCOVER_CACHE_LOCK",
        "_PROXY_IMAGE_MAX_BYTES",
        "_PROXY_MAX_REDIRECTS",
        "_apply_manifest_category_lock",
        "_attach_subtitle_track_summaries",
        "_discover_failure_message",
        "_filter_series_downloads",
        "_poster_host_allowed",
        "_public_items",
        "_public_playlists",
        "_search_episode_release_candidates",
        "_validate_usenet_link",
    )),
    (routes_media, (
        "_attach_subtitle_track_summaries",
        "_generate_m3u_content",
        "_launch_items_in_player",
        "_public_item",
        "_public_items",
        "_srt_text_to_webvtt",
        "delete_media_physical",
    )),
    (routes_adult, (
        "_ADULT_LOCAL_JOB_FIELDS",
        "_adult_download_entries",
        "_adult_library_matches",
        "_adult_tombstone_matches",
        "_webdl_submit",
        "annotate_adult_library",
        "annotate_indo_library",
    )),
    (routes_webdl, (
        "_WEB_DL_SUBMIT_PER_HOUR",
        "_torbox_webdl_hosters",
        "_webdl_submit",
    )),
    (routes_tasks, (
        "_task_telemetry_stats",
    )),
    (routes_playlists, (
        "_append_playlist_worker",
        "_create_playlist_worker",
        "_generate_m3u_content",
        "_generate_m3u_file",
        "delete_media_physical",
        "_get_playback_subtitle_tracks",
        "_is_m3u_file_fresh",
        "_public_playlist",
        "_public_playlists",
        "_read_m3u_media_entries",
        "_resolve_runtime_playlist_path",
    )),
    (routes_admin, (
        "_library_intelligence_related",
        "_probe_api_key",
    )),
    (routes_smart, (
        "_public_item",
        "_public_items",
    )),
    (routes_subtitle_quality, (
        "_get_item_subtitle_tracks",
    )),
)

for _route_module, _route_names in _ROUTE_DEPENDENCIES:
    for _route_name in _route_names:
        setattr(_route_module, _route_name, globals()[_route_name])

for _route_blueprint in (
    routes_pages.bp,
    routes_discovery.bp,
    routes_media.bp,
    routes_adult.bp,
    routes_webdl.bp,
    routes_tasks.bp,
    routes_playlists.bp,
    routes_system.bp,
    routes_admin.bp,
    routes_smart.bp,
    routes_subtitle_quality.bp,
    routes_movies.bp,
    routes_trakt.bp,
    routes_curated.bp,
    routes_news.bp,
    routes_downloads.bp,
    routes_catalog.bp,
):
    app.register_blueprint(_route_blueprint)

del _route_blueprint, _route_module, _route_name, _route_names, _ROUTE_DEPENDENCIES

# Initialize schema during application startup, not only CLI execution. This
# prevents fresh test/runtime databases from reaching routes without settings.
try:
    db.init_db()
except Exception as exc:
    app.logger.exception("Database startup initialization failed: %s", exc)
    raise


if __name__ == "__main__":
    log_path = setup_server_logging(app, BASE_DIR)
    print(f"[INFO] Log file: {log_path}", flush=True)
    db.init_db()
    from prowlarr_runtime import ensure_local_prowlarr_running
    ensure_local_prowlarr_running(db.get_settings(), app.logger)
    adult_disc.load_user_disabled_keys()
    # One-time local reclassification after a classifier revision change.
    library_workers.maybe_start_classifier_upgrade_reclassification()
    from news_scheduler import run_startup_prune, start_news_scheduler
    run_startup_prune()
    start_news_scheduler()
    from roxxy_download_engine import start_library_task_worker
    start_library_task_worker()
    host = os.environ.get("TBH_HOST", "127.0.0.1")
    port = int(os.environ.get("TBH_PORT", "5050"))
    if host not in _LOOPBACK_HOSTS:
        print(
            f"[WARN] Listening on {host}:{port}. There is no authentication: any client that can\n"
            "       reach this port can control downloads, delete files, and read settings.\n"
            "       Keep it on loopback, or put it behind a reverse proxy that authenticates.\n",
            flush=True,
        )
    app.run(host=host, port=port, debug=False, threaded=True)
