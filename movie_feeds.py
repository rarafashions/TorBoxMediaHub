"""Curated mainstream movie feeds and the movie source engine.

The *Sexiest Movies of all time* feed is not the adult catalogue: it is a
mainstream movie list curated by Rotten Tomatoes' editorial guide, enriched
with TMDB metadata (cover, synopsis, trailer) and resolved to download sources
(TorBox cached, torrent uncached, NZB) when the user picks a title.

Two sources feed this module:

* ``RT_EDITORIAL_URL`` - the public countdown page.  Its markup is server
  rendered and stable enough to parse; when it changes or is unreachable a
  built-in fallback list keeps the feed usable, flagged as a warning.
* TMDB - the API key comes from server settings.  TMDB supplies the trailer,
  rating, runtime, genres and a higher quality cover.  It is optional: without
  a key the feed still works from the Rotten Tomatoes data.

Nothing here accepts a page URL from the browser.  A feed item is re-derived
from the server-side cached feed by ``feed_id``/``item_id``; the dedicated
search engine accepts only a text query or a numeric TMDB id.
"""

import html as html_module
import hashlib
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

import database_manager as db
import discovery_indexers as disc_idx
import metadata_engine as meta_eng
import search_providers
import source_priority
from download_service import standardize_source
import torbox_api

FEED_ID = "rt_sexiest_all_time"
FEED_TITLE = "Sexiest Movies of all time"
FEED_SUBTITLE = (
    "Mainstream films curated by Rotten Tomatoes - Hollywood, Netflix, Prime Video, HBO. "
    "Covers and synopses from Rotten Tomatoes/TMDB, trailers when available."
)
RT_LABEL = "Rotten Tomatoes"

RT_EDITORIAL_URL = "https://editorial.rottentomatoes.com/guide/sexiest-movies/"
RT_SEARCH_URL = "https://www.rottentomatoes.com/search"
TMDB_BASE = "https://api.themoviedb.org/3"
TMDB_IMAGE = "https://image.tmdb.org/t/p/w500"

REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.8",
}

EDITORIAL_TTL = 3 * 60 * 60.0
MAX_ITEMS = 125

# Used only when the editorial page cannot be read.  Titles mirror the guide,
# so the feed still offers a real starting point instead of an empty grid.
FALLBACK_TITLES: Tuple[Tuple[str, int], ...] = (
    ("Body Heat", 1981),
    ("Mr. & Mrs. Smith", 2005),
    ("Brokeback Mountain", 2005),
    ("Titanic", 1997),
    ("Unfaithful", 2002),
    ("Secretary", 2002),
    ("Gloria", 2012),
    ("Moonlight", 2016),
    ("In the Mood for Love", 2000),
    ("Y Tu Mama Tambien", 2001),
    ("Mulholland Drive", 2001),
    ("Lust, Caution", 2007),
    ("In the Realm of the Senses", 1976),
    ("Babygirl", 2024),
    ("Pillion", 2025),
    ("Portrait of a Lady on Fire", 2019),
    ("Parallel Mothers", 2021),
    ("The Handmaiden", 2016),
    ("Blue Is the Warmest Colour", 2013),
    ("Atonement", 2007),
    ("Out of Sight", 1998),
    ("The Thomas Crown Affair", 1999),
    ("Nocturnal Animals", 2016),
    ("Call Me by Your Name", 2017),
    ("The Dreamers", 2003),
)

_EDITORIAL_CACHE: Dict[str, Any] = {"at": 0.0, "rows": []}
_EDITORIAL_LOCK = threading.Lock()


class MovieFeedError(Exception):
    """Safe, user-facing failure with an HTTP status."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #


def _now() -> float:
    return time.time()


def _text(value: Any, limit: int = 600) -> str:
    return " ".join(str(value or "").split())[:limit]


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number or number < 0:
        return default
    return number


_TAG_RE = re.compile(r"<[^>]+>")


def _plain(value: str) -> str:
    """Strip inline markup from a fragment of the editorial page."""
    text = _TAG_RE.sub(" ", str(value or ""))
    return _text(html_module.unescape(text), 900)


def _stable_id(seed: str) -> str:
    return hashlib.sha1(seed.encode("utf-8")).hexdigest()[:24]


def _slug(rt_url: str) -> str:
    clean = str(rt_url or "").strip().rstrip("/")
    return clean.rsplit("/", 1)[-1] if clean else ""


# --------------------------------------------------------------------------- #
# Rotten Tomatoes editorial page
# --------------------------------------------------------------------------- #


def _parse_editorial(html_text: str) -> List[Dict[str, Any]]:
    """Parse the countdown blocks of editorial.rottentomatoes.com.

    Each block looks like ``<div id="countdown-index-3" ...>`` and carries the
    poster, title, year, Tomatometer score, synopsis, cast and director.
    """
    source = str(html_text or "")
    if "countdown-index-" not in source:
        return []
    parts = re.split(r'<div[^>]+id="countdown-index-\d+"', source)[1:]
    rows: List[Dict[str, Any]] = []
    for order, part in enumerate(parts, start=1):
        title_match = re.search(
            r'<a[^>]+class="meta-title"[^>]*>(.*?)</a>', part, re.S
        )
        if not title_match:
            continue
        title = _plain(title_match.group(1))
        if not title:
            continue

        href_match = re.search(
            r'class="poster-wrapper"\s+href="([^"]+)"', part
        ) or re.search(r'class="meta-title"\s+href="([^"]+)"', part)
        rt_url = str(href_match.group(1)).strip() if href_match else ""

        poster_match = re.search(
            r'<img[^>]+class="article_poster[^"]*"[^>]+src="([^"]+)"', part
        ) or re.search(
            r'<img[^>]+src="([^"]+)"[^>]+class="article_poster', part
        )
        poster = str(poster_match.group(1)).strip() if poster_match else ""

        year_match = re.search(
            r"<span class=['\"]meta-year['\"]>\s*\((\d{4})\)\s*</span>", part
        )
        year = _as_int(year_match.group(1)) if year_match else 0

        score_match = re.search(
            r'<span class="tMeterScore">\s*(\d{1,3})%\s*</span>', part
        )
        score = _as_int(score_match.group(1)) if score_match else 0

        synopsis = ""
        syn_match = re.search(
            r'<span class="title">Synopsis:</span>(.*?)(?:<a class="full-synopsis"|</p>)',
            part,
            re.S,
        )
        if syn_match:
            synopsis = _plain(syn_match.group(1)).rstrip(" .,")

        consensus = ""
        con_match = re.search(
            r'<span class="title">Critics Consensus:</span>(.*?)</p>', part, re.S
        )
        if con_match:
            consensus = _plain(con_match.group(1))

        cast: List[str] = []
        cast_match = re.search(
            r'<span class="title">\s*Starring:\s*</span>(.*?)</p>', part, re.S
        )
        if cast_match:
            cast = [
                _plain(chunk)
                for chunk in re.findall(r">([^<>]+)</a>", cast_match.group(1))
                if _plain(chunk)
            ][:8]

        director = ""
        dir_match = re.search(
            r'<span class="title">\s*Directed By:\s*</span>\s*<a[^>]*>(.*?)</a>',
            part,
            re.S,
        )
        if dir_match:
            director = _plain(dir_match.group(1))

        slug = _slug(rt_url)
        if not slug:
            slug = _stable_id(title.casefold())[:16]
        indicator = re.search(r'<span class="indicator">#(\d+)</span>', part)
        rows.append(
            {
                "title": title,
                "year": year,
                "rt_url": rt_url,
                "rt_slug": slug,
                "poster": poster,
                "tomato_score": score,
                "overview": synopsis or consensus,
                "consensus": consensus,
                "cast": cast,
                "director": director,
                "rank": _as_int(indicator.group(1)) if indicator else order,
            }
        )
    rows.sort(key=lambda row: (row["rank"] or 9999, row["title"].casefold()))
    return rows


def _fetch_editorial(force: bool = False) -> List[Dict[str, Any]]:
    with _EDITORIAL_LOCK:
        cached = _EDITORIAL_CACHE.get("rows") or []
        if not force and cached and (_now() - _EDITORIAL_CACHE.get("at", 0.0)) < EDITORIAL_TTL:
            return [dict(row) for row in cached]

    url = (os.environ.get("TBH_RT_EDITORIAL_URL") or RT_EDITORIAL_URL).strip()
    rows: List[Dict[str, Any]] = []
    if re.match(r"^https?://", url, re.I):
        try:
            resp = meta_eng.HTTP_SESSION.get(
                url, headers=REQUEST_HEADERS, timeout=15
            )
            if resp.status_code == 200:
                rows = _parse_editorial(resp.text)
        except Exception:
            rows = []

    if rows:
        with _EDITORIAL_LOCK:
            _EDITORIAL_CACHE["at"] = _now()
            _EDITORIAL_CACHE["rows"] = [dict(row) for row in rows]
        return rows
    return []


def _fallback_rows() -> List[Dict[str, Any]]:
    rows = []
    for index, (title, year) in enumerate(FALLBACK_TITLES, start=1):
        rows.append(
            {
                "title": title,
                "year": year,
                "rt_url": "",
                "rt_slug": _stable_id(f"{title}:{year}")[:16],
                "poster": "",
                "tomato_score": 0,
                "overview": "",
                "consensus": "",
                "cast": [],
                "director": "",
                "rank": index,
                "fallback": True,
            }
        )
    return rows


# --------------------------------------------------------------------------- #
# Feed building
# --------------------------------------------------------------------------- #


def _prepare_row(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    title = _text(row.get("title"), 300)
    if not title:
        return None
    slug = str(row.get("rt_slug") or "").strip()[:120]
    page_url = str(row.get("rt_url") or "").strip()
    seed = f"rt:{slug}" if slug else f"rt:{title.casefold()}:{row.get('year') or ''}"
    return {
        "id": _stable_id(seed),
        "feed": FEED_ID,
        "provider": "rottentomatoes",
        "provider_id": slug,
        "page_url": page_url,
        "title": title,
        "thumb": str(row.get("poster") or "")[:2048],
        "duration_sec": 0,
        "views": 0,
        "rating": 0.0,
        "published": "",
        "tags": [],
        "site_label": RT_LABEL,
        "webdl": "unsupported",
        "webdl_supported": False,
        "webdl_note": "WebDL does not apply to editorial film pages.",
        "media_type": "movie",
        "year": _as_int(row.get("year")),
        "overview": _text(row.get("overview"), 900),
        "consensus": _text(row.get("consensus"), 500),
        "tomato_score": max(0, min(100, _as_int(row.get("tomato_score")))),
        "rank": _as_int(row.get("rank")),
        "cast": [str(name)[:120] for name in (row.get("cast") or [])][:8],
        "director": _text(row.get("director"), 160),
        "fallback": bool(row.get("fallback")),
    }


def public_item(item: Dict[str, Any]) -> Dict[str, Any]:
    """Display-only movie row; no provider internals or credentials."""
    return {
        "id": str(item.get("id") or ""),
        "feed": str(item.get("feed") or FEED_ID),
        "provider": str(item.get("provider") or "rottentomatoes"),
        "provider_id": str(item.get("provider_id") or "")[:120],
        "page_url": str(item.get("page_url") or ""),
        "title": _text(item.get("title"), 300),
        "thumb": str(item.get("thumb") or "")[:2048],
        "poster_url": str(item.get("thumb") or "")[:2048],
        "duration_sec": 0,
        "views": 0,
        "rating": round(_as_float(item.get("rating")), 2),
        "published": "",
        "tags": list(item.get("tags") or []),
        "site_label": str(item.get("site_label") or RT_LABEL)[:120],
        "webdl": "unsupported",
        "webdl_supported": False,
        "media_type": "movie",
        "year": _as_int(item.get("year")),
        "overview": _text(item.get("overview"), 900),
        "consensus": _text(item.get("consensus"), 500),
        "tomato_score": max(0, min(100, _as_int(item.get("tomato_score")))),
        "rank": _as_int(item.get("rank")),
        "cast": [str(name)[:120] for name in (item.get("cast") or [])][:8],
        "director": _text(item.get("director"), 160),
    }


def build_payload() -> Dict[str, Any]:
    """The curated movie feed.  Rotten Tomatoes first, TMDB on selection."""
    rows = _fetch_editorial()
    warnings: List[Dict[str, str]] = []
    status = "ok"
    if not rows:
        rows = _fallback_rows()
        status = "fallback"
        warnings.append(
            {
                "code": "editorial_unavailable",
                "message": (
                    "The Rotten Tomatoes curation page could not be read right now; "
                    "the built-in list is used instead. Covers and trailers are filled "
                    "from TMDB when a film is selected."
                ),
            }
        )
    items = [
        prepared
        for prepared in (_prepare_row(row) for row in rows)
        if prepared
    ][:MAX_ITEMS]
    message = (
        f"Curated {RT_LABEL}: {len(items)} films. Select a film to check "
        "download sources (TorBox cached, torrent, NZB) and the trailer."
    )
    if status == "fallback":
        message = (
            "The curated list is using the fallback set. Select a film to look up "
            "TMDB metadata and download sources."
        )
    return {
        "ok": True,
        "feed": {
            "id": FEED_ID,
            "title": FEED_TITLE,
            "subtitle": FEED_SUBTITLE,
            "preference": False,
        },
        "title": FEED_TITLE,
        "items": items,
        "providers": [
            {
                "id": "rottentomatoes",
                "label": RT_LABEL,
                "status": status,
                "count": len(items),
            }
        ],
        "warnings": warnings,
        "has_more": False,
        "needs_preferences": False,
        "message": message,
    }


def get_item(item_id: Any) -> Dict[str, Any]:
    wanted = str(item_id or "").strip()
    if not wanted:
        raise MovieFeedError("Invalid movie item.", 400)
    for item in build_payload().get("items") or []:
        if str(item.get("id") or "") == wanted:
            return item
    raise MovieFeedError("Movie item not found. Reload the feed.", 404)


# --------------------------------------------------------------------------- #
# TMDB enrichment
# --------------------------------------------------------------------------- #


def _tmdb_key(provided: str = "") -> str:
    key = str(provided or "").strip()
    if key:
        return key
    try:
        return str(db.get_settings().get("tmdb_api_key") or "").strip()
    except Exception:
        return ""


def _tmdb_trailer(videos: List[Dict[str, Any]]) -> Tuple[str, str]:
    best: Optional[Dict[str, Any]] = None
    for want_site in ("YouTube",):
        for want_type in ("Trailer", "Teaser"):
            for row in videos or []:
                if not isinstance(row, dict):
                    continue
                if str(row.get("site") or "") != want_site:
                    continue
                if str(row.get("type") or "") != want_type:
                    continue
                if not str(row.get("key") or "").strip():
                    continue
                if best is None or (row.get("official") and not best.get("official")):
                    best = row
            if best:
                break
        if best:
            break
    if not best:
        return "", ""
    return (
        f"https://www.youtube.com/watch?v={str(best.get('key')).strip()}",
        _text(best.get("name"), 160),
    )


def _tmdb_metadata(title: str, year: int, tmdb_key: str) -> Optional[Dict[str, Any]]:
    if not tmdb_key or not title:
        return None
    try:
        base = meta_eng._fetch_tmdb_metadata(
            title, tmdb_key, year=year or None, prefer_tv=False
        )
    except Exception:
        base = None
    if not base:
        return None
    meta = {
        "tmdb_id": _as_int(base.get("tmdb_id")),
        "title": _text(base.get("title"), 300),
        "year": _as_int(base.get("year")) or year,
        "release_date": str(base.get("release_date") or ""),
        "rating": round(_as_float(base.get("rating")), 1),
        "runtime": _as_int(base.get("runtime")),
        "genres": [str(g) for g in (base.get("genres") or [])][:8],
        "poster_url": str(base.get("poster_url") or "")[:2048],
        "overview": _text(base.get("plot"), 900),
        "studio": _text(base.get("studio"), 200),
        "director": _text(base.get("director"), 160),
        "cast": [str(c)[:120] for c in (base.get("actresses") or [])][:8],
        "trailer_url": "",
        "trailer_name": "",
        "page_url": "",
        "confidence": str((base.get("_lookup") or {}).get("confidence") or ""),
    }
    if meta["tmdb_id"]:
        meta["page_url"] = f"https://www.themoviedb.org/movie/{meta['tmdb_id']}"
        try:
            resp = meta_eng.HTTP_SESSION.get(
                f"{TMDB_BASE}/movie/{meta['tmdb_id']}",
                params={"api_key": tmdb_key, "append_to_response": "videos"},
                timeout=10,
            )
            if resp.status_code == 200:
                videos = ((resp.json() or {}).get("videos") or {}).get("results") or []
                trailer, trailer_name = _tmdb_trailer(videos)
                meta["trailer_url"] = trailer
                meta["trailer_name"] = trailer_name
        except Exception:
            pass
    return meta


def tmdb_metadata_by_id(tmdb_id: int, tmdb_key: str) -> Optional[Dict[str, Any]]:
    """Detail for one explicit TMDB id, used by the dedicated search engine."""
    if not tmdb_key or not tmdb_id:
        return None
    try:
        resp = meta_eng.HTTP_SESSION.get(
            f"{TMDB_BASE}/movie/{int(tmdb_id)}",
            params={"api_key": tmdb_key, "append_to_response": "credits,videos"},
            timeout=12,
        )
        if resp.status_code != 200:
            return None
        det = resp.json() or {}
    except Exception:
        return None
    trailer, trailer_name = _tmdb_trailer(
        ((det.get("videos") or {}).get("results") or [])
    )
    credits = det.get("credits") or {}
    director = next(
        (
            str(row.get("name"))
            for row in (credits.get("crew") or [])
            if row.get("job") == "Director" and row.get("name")
        ),
        "",
    )
    companies = [
        str(row.get("name"))
        for row in (det.get("production_companies") or [])
        if row.get("name")
    ]
    release = str(det.get("release_date") or "")
    return {
        "tmdb_id": _as_int(det.get("id")),
        "title": _text(det.get("title"), 300),
        "year": _as_int(release[:4]) if len(release) >= 4 else 0,
        "release_date": release,
        "rating": round(_as_float(det.get("vote_average")), 1),
        "runtime": _as_int(det.get("runtime")),
        "genres": [
            str(row.get("name"))
            for row in (det.get("genres") or [])
            if row.get("name")
        ][:8],
        "poster_url": (
            f"{TMDB_IMAGE}{det.get('poster_path')}"
            if det.get("poster_path")
            else ""
        ),
        "overview": _text(det.get("overview"), 900),
        "studio": companies[0] if companies else "",
        "director": _text(director, 160),
        "cast": [
            str(row.get("name"))
            for row in (credits.get("cast") or [])[:8]
            if row.get("name")
        ],
        "trailer_url": trailer,
        "trailer_name": trailer_name,
        "page_url": f"https://www.themoviedb.org/movie/{_as_int(det.get('id'))}",
        "confidence": "exact",
    }


# --------------------------------------------------------------------------- #
# Download source engine
# --------------------------------------------------------------------------- #


def _torrent_sources(
    title: str,
    year: int,
    tmdb_id: int,
    api_key: str,
    diagnostics: List[Dict[str, Any]],
) -> Dict[str, Any]:
    try:
        candidates = search_providers._search_universal_torrent_candidates(
            query=title,
            category="general_movie",
            tmdb_id=tmdb_id or None,
            year=year or None,
            diagnostics=diagnostics,
        )
    except Exception as exc:
        diagnostics.append(
            {
                "provider": "torrent-indexers",
                "status": "request_error",
                "error": type(exc).__name__,
            }
        )
        candidates = []

    cache_diag: Dict[str, Any] = {}
    cached_hashes = torbox_api._check_torbox_cached_hashes(
        api_key,
        "torrent",
        [str(row.get("hash") or "") for row in candidates if row.get("hash")],
        diagnostics=cache_diag,
    ) if api_key else set()
    verified = bool(cache_diag.get("ok") or cached_hashes)

    rows = []
    for candidate in candidates:
        if not isinstance(candidate, dict) or not candidate.get("magnet"):
            continue
        size = _as_int(candidate.get("size"))
        rows.append(
            {
                "hash": str(candidate.get("hash") or ""),
                "magnet": str(candidate.get("magnet") or ""),
                "title": _text(candidate.get("title"), 400),
                "seeders": max(0, _as_int(candidate.get("seeders"))),
                "leechers": max(0, _as_int(candidate.get("leechers"))),
                "size_bytes": size,
                "original_url": str(candidate.get("url") or "")[:1000],
                "sources": [
                    _text(candidate.get("source"), 80)
                ] if candidate.get("source") else [],
                "cached": (
                    str(candidate.get("hash") or "").lower() in cached_hashes
                    if verified
                    else None
                ),
            }
        )
        rows[-1]["source_card"] = standardize_source(rows[-1], channel="curated-film")
    return {"rows": rows, "cache_diag": cache_diag, "verified": verified}


def _nzb_sources(
    title: str,
    diagnostics: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    try:
        settings = db.get_settings()
        nzbgeek_key = str(settings.get("nzbgeek_api_key") or "").strip()
        raw = search_providers._search_public_nzb_candidates(
            title,
            diagnostics=diagnostics,
            category="general_movie",
            nzbgeek_api_key=nzbgeek_key,
        )
    except Exception as exc:
        diagnostics.append(
            {
                "provider": "nzb-indexers",
                "status": "request_error",
                "error": type(exc).__name__,
            }
        )
        return []
    rows = []
    for candidate in raw:
        if not isinstance(candidate, dict):
            continue
        indexer = str(candidate.get("indexer") or "")
        item_id = str(candidate.get("nzb_item_id") or "")
        if not indexer or not item_id:
            continue
        rows.append(
            {
                "indexer": indexer,
                "indexer_label": _text(
                    candidate.get("indexer_label") or candidate.get("source") or indexer,
                    80,
                ),
                "nzb_item_id": item_id[:1024],
                "title": _text(candidate.get("title"), 400),
                "size_bytes": _as_int(candidate.get("size"))
                or _as_int(candidate.get("file_size")),
                "published": _text(candidate.get("published"), 40),
            }
        )
        rows[-1]["source_card"] = standardize_source(rows[-1], channel="curated-film")
    return rows


def _bucket_torrents(rows: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    buckets: Dict[str, List[Dict[str, Any]]] = {"cached": [], "uncached": [], "unknown": []}
    for row in rows:
        state = row.get("cached")
        if state is True:
            buckets["cached"].append(row)
        elif state is False:
            buckets["uncached"].append(row)
        else:
            buckets["unknown"].append(row)
    for key in ("cached", "uncached", "unknown"):
        buckets[key].sort(
            key=lambda row: (
                -(row.get("seeders") or 0),
                -(row.get("size_bytes") or 0),
                str(row.get("title") or ""),
            )
        )
    return buckets


def _notices(diagnostics: List[Dict[str, Any]]) -> Tuple[List[str], List[Dict[str, Any]]]:
    notices: List[str] = []
    errors: List[Dict[str, Any]] = []
    for diag in diagnostics:
        if not isinstance(diag, dict):
            continue
        if diag.get("status") in ("http_error", "request_error", "rate_limited", "auth_error", "blocked"):
            errors.append(diag)
        message = _text(disc_idx.provider_notice_text(diag), 300)
        if message and message not in notices:
            notices.append(message)
        if diag.get("key") == "nzbfinder" and diag.get("http_status") in (401, 403):
            premium = (
                "NZBFinder rejected the API key. The NZBFinder key only works on "
                "premium accounts; results from other free NZB indexers are still shown."
            )
            if premium not in notices:
                notices.append(premium)
    return notices, errors


def resolve_item_sources(
    item: Dict[str, Any],
    api_key: str,
    tmdb_key: str = "",
    *,
    include_nzb: bool = True,
) -> Dict[str, Any]:
    """TMDB metadata plus TorBox/torrent/NZB sources for one movie."""
    public = public_item(item)
    title = public["title"]
    year = public["year"]
    diagnostics: List[Dict[str, Any]] = []
    settings_key = _tmdb_key(tmdb_key)

    tmdb = _tmdb_metadata(title, year, settings_key)
    tmdb_id = _as_int((tmdb or {}).get("tmdb_id"))

    valid_key = bool(str(api_key or "").strip())
    is_pro = False
    if valid_key:
        try:
            is_pro = bool(torbox_api._get_torbox_user_info(api_key).get("is_pro"))
        except Exception:
            is_pro = False
    else:
        diagnostics.append(
            {
                "provider": "TorBox",
                "status": "unconfigured",
                "message": "TorBox API Key is not set in Settings.",
            }
        )

    torrent_data = {"rows": [], "cache_diag": {}, "verified": False}
    nzb_rows: List[Dict[str, Any]] = []
    if valid_key and (title or tmdb_id):
        torrent_data = _torrent_sources(title, year, tmdb_id, api_key, diagnostics)
        if include_nzb:
            if is_pro:
                nzb_rows = _nzb_sources(title, diagnostics)
            else:
                diagnostics.append(
                    {
                        "provider": "NZB",
                        "status": "unavailable_requires_pro",
                        "message": (
                            "Free NZB search is available for TorBox Pro accounts. "
                            "Torrent results are still shown."
                        ),
                    }
                )

    buckets = _bucket_torrents(torrent_data["rows"])
    notices, errors = _notices(diagnostics)
    cache_diag = torrent_data.get("cache_diag") or {}
    cache_ok = cache_diag.get("ok")
    nzb_split = source_priority.split_nzb(nzb_rows)
    counts = {
        "cached": len(buckets["cached"]),
        "uncached": len(buckets["uncached"]),
        "unknown": len(buckets["unknown"]),
        "nzb": len(nzb_rows),
        "drunkenslug": len(nzb_split["drunkenslug"]),
        "nzb_other": len(nzb_split["nzb_other"]),
    }

    if not valid_key:
        availability = {
            "ok": False,
            "configured": False,
            "error": "TorBox API Key is not set in Settings.",
        }
    elif errors:
        availability = {
            "ok": False,
            "configured": True,
            "error": "Some source providers could not be reached; the available results are still shown.",
        }
    else:
        availability = {"ok": True, "configured": True, "error": ""}
    availability.update(
        {
            "torrents": buckets,
            "nzb": nzb_rows,
            "nzb_groups": nzb_split,
            "counts": counts,
            "recommended_order": source_priority.recommended_order(
                {
                    "drunkenslug": counts["drunkenslug"],
                    "torbox_cached": counts["cached"],
                    "torrent_uncached": counts["uncached"],
                    "nzb_other": counts["nzb_other"],
                }
            ),
            "cache_check_ok": cache_ok,
            "cache_check_http_status": cache_diag.get("http_status"),
            "is_pro": is_pro,
            "notices": notices,
            "provider_errors": errors,
        }
    )

    links: List[Dict[str, str]] = []
    if public.get("page_url"):
        links.append({"label": "Rotten Tomatoes", "url": public["page_url"]})
    if tmdb and tmdb.get("page_url"):
        links.append({"label": "TMDB", "url": tmdb["page_url"]})
    if not links:
        links.append(
            {
                "label": "Search on TMDB",
                "url": f"https://www.themoviedb.org/search?query={title.replace(' ', '%20')}",
            }
        )

    overview = (tmdb or {}).get("overview") or public.get("overview") or ""
    poster = (tmdb or {}).get("poster_url") or public.get("thumb") or ""
    return {
        **public,
        "ok": True,
        "original_url": public.get("page_url") or (links[0]["url"] if links else ""),
        # The web/release page always travels with the payload; it is a reading
        # affordance, never a substitute for a real download source.
        "release_page_url": public.get("page_url") or "",
        "release_page_label": "Open release page",
        "webdl": source_priority.webdl_state(public.get("webdl")),
        "webdl_supported": source_priority.webdl_supported(public.get("webdl")),
        "year": _as_int((tmdb or {}).get("year")) or year,
        "overview": _text(overview, 900),
        "poster_url": poster,
        "metadata": tmdb or {},
        "tmdb": tmdb or {},
        "trailer_url": str((tmdb or {}).get("trailer_url") or ""),
        "trailer_name": str((tmdb or {}).get("trailer_name") or ""),
        "links": links,
        "availability": availability,
        "streams": [],
        "stream_warnings": [],
        "auto_add": {
            "enabled": True,
            "note": (
                "Torrents/NZBs sent to TorBox are monitored automatically and imported "
                "into the Library after the download finishes."
            ),
        },
        "play_modes": [],
        "metadata_status": {
            "tmdb": (
                "ok"
                if tmdb
                else ("unconfigured" if not settings_key else "not_found")
            ),
            "rottentomatoes": "ok" if public.get("page_url") else "partial",
        },
    }


def resolve_search_sources(
    *,
    tmdb_id: Any = None,
    title: Any = "",
    year: Any = None,
    api_key: str = "",
    tmdb_key: str = "",
    include_nzb: bool = True,
) -> Dict[str, Any]:
    """Resolve sources for a dedicated-search result.

    A numeric TMDB id is re-fetched server-side; otherwise the title/year is
    treated as a search query (never as a page URL to fetch).
    """
    key = _tmdb_key(tmdb_key)
    numeric = _as_int(tmdb_id)
    detail = tmdb_metadata_by_id(numeric, key) if numeric else None
    clean_title = _text(title, 300)
    resolved_year = _as_int(year) or _as_int((detail or {}).get("year"))
    if not clean_title and detail:
        clean_title = detail["title"]
    if not clean_title:
        raise MovieFeedError("No film title is available for the source search.", 400)
    item = {
        "id": f"search:{_stable_id(f'{numeric}:{clean_title}:{resolved_year}')}",
        "feed": "movie_search",
        "provider": "rottentomatoes",
        "provider_id": str(numeric or ""),
        "page_url": str((detail or {}).get("page_url") or ""),
        "title": clean_title,
        "thumb": str((detail or {}).get("poster_url") or ""),
        "site_label": "TMDB" if detail else RT_LABEL,
        "year": resolved_year,
        "overview": str((detail or {}).get("overview") or ""),
        "media_type": "movie",
        "webdl": "unsupported",
    }
    payload = resolve_item_sources(
        item, api_key, tmdb_key=tmdb_key, include_nzb=include_nzb
    )
    if detail:
        payload["metadata"] = {**detail, **{
            "trailer_url": payload.get("trailer_url") or detail.get("trailer_url", ""),
            "trailer_name": payload.get("trailer_name") or detail.get("trailer_name", ""),
        }}
        payload["tmdb"] = payload["metadata"]
        payload["overview"] = _text(detail.get("overview") or payload["overview"], 900)
        payload["poster_url"] = detail.get("poster_url") or payload["poster_url"]
    return payload


# --------------------------------------------------------------------------- #
# Dedicated search engine: TMDB + Rotten Tomatoes
# --------------------------------------------------------------------------- #


def _search_tmdb(query: str, key: str) -> List[Dict[str, Any]]:
    if not key:
        return []
    try:
        resp = meta_eng.HTTP_SESSION.get(
            f"{TMDB_BASE}/search/movie",
            params={"api_key": key, "query": query, "include_adult": "false"},
            timeout=12,
        )
        if resp.status_code != 200:
            return []
        rows = (resp.json() or {}).get("results") or []
    except Exception:
        return []
    out = []
    for row in rows[:20]:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        release = str(row.get("release_date") or "")
        out.append(
            {
                "title": _text(row.get("title") or row.get("original_title"), 300),
                "year": _as_int(release[:4]) if len(release) >= 4 else 0,
                "tmdb_id": _as_int(row.get("id")),
                "poster_url": (
                    f"https://image.tmdb.org/t/p/w342{row.get('poster_path')}"
                    if row.get("poster_path")
                    else ""
                ),
                "overview": _text(row.get("overview"), 700),
                "rating": round(_as_float(row.get("vote_average")), 1),
                "rt_url": "",
                "tomato_score": 0,
                "sources": ["tmdb"],
            }
        )
    return out


_RT_ROW_RE = re.compile(
    r"<search-page-media-row\b([^>]*)>(.*?)</search-page-media-row>", re.S
)


def _parse_rt_search(html_text: str) -> List[Dict[str, Any]]:
    source = str(html_text or "")
    out: List[Dict[str, Any]] = []
    for attr_text, inner in _RT_ROW_RE.findall(source):
        title_match = re.search(
            r'data-qa="info-name"[^>]*>(.*?)</a>', inner, re.S
        )
        if not title_match:
            continue
        title = _plain(title_match.group(1))
        if not title:
            continue
        href_match = re.search(r'href="([^"]+)"', inner)
        rt_url = str(href_match.group(1)).strip() if href_match else ""
        poster_match = re.search(r'<img[^>]+src="([^"]+)"', inner)
        year_match = re.search(r'release-year="(\d{4})"', attr_text) or re.search(
            r'start-year="(\d{4})"', attr_text
        )
        score_match = re.search(r'tomatometer-score="(\d{1,3})"', attr_text)
        out.append(
            {
                "title": title,
                "year": _as_int(year_match.group(1)) if year_match else 0,
                "tmdb_id": 0,
                "poster_url": str(poster_match.group(1)).strip() if poster_match else "",
                "overview": "",
                "rating": 0.0,
                "rt_url": rt_url or (
                    f"https://www.rottentomatoes.com/m/{_slug(rt_url)}"
                    if rt_url
                    else ""
                ),
                "tomato_score": _as_int(score_match.group(1)) if score_match else 0,
                "sources": ["rottentomatoes"],
            }
        )
        if len(out) >= 20:
            break
    return out


def _search_rt(query: str) -> Tuple[List[Dict[str, Any]], str]:
    try:
        resp = meta_eng.HTTP_SESSION.get(
            RT_SEARCH_URL,
            params={"search": query},
            headers=REQUEST_HEADERS,
            timeout=12,
        )
    except Exception:
        return [], "request_error"
    if resp.status_code != 200:
        return [], f"http_{resp.status_code}"
    rows = _parse_rt_search(resp.text)
    return rows, "ok" if rows else "no_results"


def _merge_search(
    tmdb_rows: List[Dict[str, Any]], rt_rows: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    merged: Dict[str, Dict[str, Any]] = {}

    def key_for(row: Dict[str, Any]) -> str:
        return f"{_text(row.get('title')).casefold()}|{row.get('year') or ''}"

    def absorb(row: Dict[str, Any]) -> None:
        key = key_for(row)
        current = merged.get(key)
        if current is None:
            merged[key] = dict(row)
            return
        sources = set(current.get("sources") or []) | set(row.get("sources") or [])
        current["sources"] = sorted(sources)
        for field in ("tmdb_id", "poster_url", "overview", "rt_url"):
            if not current.get(field) and row.get(field):
                current[field] = row[field]
        current["rating"] = current.get("rating") or row.get("rating") or 0.0
        current["tomato_score"] = current.get("tomato_score") or row.get("tomato_score") or 0
        current["year"] = current.get("year") or row.get("year") or 0

    for row in tmdb_rows:
        absorb(row)
    for row in rt_rows:
        absorb(row)

    # Drop duplicate TMDB rows that only differ by an empty RT year.
    def score(row: Dict[str, Any]) -> Tuple[int, int, int]:
        return (
            0 if "tmdb" in (row.get("sources") or []) else 1,
            0 if row.get("poster_url") else 1,
            -(row.get("tomato_score") or 0),
        )

    return sorted(merged.values(), key=score)


def search_movies(query: str, tmdb_key: str = "", limit: int = 24) -> Dict[str, Any]:
    clean = _text(query, 160)
    if len(clean) < 2:
        raise MovieFeedError("The search keyword needs at least 2 characters.", 400)
    key = _tmdb_key(tmdb_key)
    with ThreadPoolExecutor(max_workers=2) as pool:
        tmdb_future = pool.submit(_search_tmdb, clean, key)
        rt_future = pool.submit(_search_rt, clean)
        tmdb_rows = tmdb_future.result()
        rt_rows, rt_status = rt_future.result()

    rows = _merge_search(tmdb_rows, rt_rows)[: max(1, min(48, int(limit or 24)))]
    providers = [
        {
            "id": "tmdb",
            "label": "TMDB",
            "status": "ok" if key else "unconfigured",
            "count": len(tmdb_rows),
        },
        {
            "id": "rottentomatoes",
            "label": RT_LABEL,
            "status": rt_status,
            "count": len(rt_rows),
        },
    ]
    warnings: List[Dict[str, str]] = []
    if not key:
        warnings.append(
            {
                "code": "tmdb_unconfigured",
                "message": (
                    "TMDb API Key is not set. Rotten Tomatoes results are still "
                    "shown; set the key for TMDB covers, synopsis, and trailers."
                ),
            }
        )
    if rt_status not in ("ok",):
        warnings.append(
            {
                "code": "rt_search",
                "message": (
                    "The Rotten Tomatoes search returned no results; "
                    "TMDB results and download providers are still used."
                ),
            }
        )
    return {
        "ok": True,
        "query": clean,
        "results": rows,
        "providers": providers,
        "warnings": warnings,
        "message": "" if rows else "No results from TMDB or Rotten Tomatoes.",
        "source_engine": "tmdb+rottentomatoes",
    }
