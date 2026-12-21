"""Curated Discovery Feeds for the Adults Media Finder.

Three fixed feeds turn the existing public-provider catalogue into a small,
opinionated surface:

* ``best_all_time`` - highest rated public videos (rating first, views tiebreak).
* ``rt_sexiest_all_time`` - mainstream movies curated by Rotten Tomatoes,
  delegated to ``movie_feeds``; enriched with TMDB cover, synopsis and trailer
  on selection. It deliberately does not reuse ``sexiest_all_time``: that key
  belongs to the Film Kurasi adult curation, and the two catalogues must never
  share an id.
* ``for_you`` - search terms derived from the local adult affinity profile.

The module never keeps credentials and never returns an indexer URL.  Every
item is re-identified server-side by a stable hash, so the resolve endpoint can
only inspect a video that belongs to a feed built by this module.  Feed pages
are cached briefly because the upstream providers already cache their own
catalogue responses.
"""

import copy
import hashlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

import adult_availability
import adult_discovery as adult_disc
import adult_streams
from download_service import standardize_source
from adult_service import annotate_title_library
import movie_feeds
import smart_engine
import source_priority

CACHE_TTL_SECONDS = 600.0
MAX_FEED_ITEMS = 60
MAX_FEED_PAGES = 20
MAX_STREAMS = 12
MAX_TAGS = 8

FEEDS: Tuple[Dict[str, Any], ...] = (
    {
        "id": "best_all_time",
        "title": "Best Porn Movies all the time",
        "subtitle": "Highest rating from the public catalog, then view count.",
        "preference": False,
    },
    {
        # Rotten Tomatoes' mainstream list. It is not the adult catalogue, so it
        # has its own key: the Film Kurasi tab owns "sexiest_all_time" (adult
        # curation) and the two must never be confused.
        "id": "rt_sexiest_all_time",
        "title": "Sexiest Movies of all time",
        "subtitle": (
            "Mainstream films curated by Rotten Tomatoes - Hollywood, Netflix, Prime Video, "
            "HBO - with covers, synopsis, and trailer."
        ),
        "preference": False,
        "category": "general_movie",
    },
    {
        "id": "for_you",
        "title": "Adults Videos Based on preferences",
        "subtitle": "Personalised from favourite studios, genres, and performers in the Library.",
        "preference": True,
    },
)

# The old shared key keeps resolving so a cached client/browser bookmark does
# not 404; it is not listed, so only the new key is advertised.
FEED_ALIASES = {"sexiest_all_time": "rt_sexiest_all_time"}

_FEED_INDEX = {row["id"]: row for row in FEEDS}
_FEED_INDEX.update(
    {alias: _FEED_INDEX[target] for alias, target in FEED_ALIASES.items() if target in _FEED_INDEX}
)
_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_CACHE_LOCK = threading.Lock()


class FeedError(Exception):
    """A safe, user-facing feed failure with an HTTP status."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #


def _now() -> float:
    return time.time()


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
    if number < 0 or number != number:  # negative or NaN
        return default
    return number


def _text(value: Any, limit: int = 400) -> str:
    return " ".join(str(value or "").split())[:limit]


def feed_public(definition: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": definition["id"],
        "title": definition["title"],
        "subtitle": definition["subtitle"],
        "preference": bool(definition.get("preference")),
    }


def _definition(feed_id: Any) -> Dict[str, Any]:
    key = str(feed_id or "").strip().lower()
    definition = _FEED_INDEX.get(key)
    if definition is None:
        raise FeedError("Unknown feed.", 404)
    return definition


def _stable_id(item: Dict[str, Any]) -> str:
    provider = str(item.get("provider") or "").strip().lower()
    provider_id = str(item.get("provider_id") or "").strip()
    page_url = str(item.get("page_url") or "").strip()
    seed = f"{provider}:{provider_id or page_url}"
    return hashlib.sha1(seed.encode("utf-8")).hexdigest()[:24]


def _prepare(item: Dict[str, Any], feed_id: str) -> Optional[Dict[str, Any]]:
    if not isinstance(item, dict):
        return None
    page_url = str(item.get("page_url") or "").strip()
    title = _text(item.get("title"))
    provider = str(item.get("provider") or "").strip().lower()
    if not page_url or not title or not provider:
        return None
    prepared = dict(item)
    prepared["id"] = _stable_id(item)
    prepared["feed"] = feed_id
    prepared["title"] = title
    prepared["page_url"] = page_url
    prepared["url"] = page_url
    prepared["site"] = str(item.get("site_label") or provider)[:120]
    prepared["network"] = prepared["site"]
    prepared["poster_url"] = str(item.get("thumb") or "")[:2048]
    prepared["date"] = _text(item.get("published"), 40)
    prepared["external_id"] = ""
    prepared["metadata_endpoint"] = "scenes"
    prepared["category"] = "english_adult"
    prepared["tags"] = [
        _text(tag, 60)
        for tag in (item.get("tags") or [])
        if _text(tag, 60)
    ][:MAX_TAGS]
    return prepared


def _dedupe(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    rows: List[Dict[str, Any]] = []
    for item in items:
        key = _stable_id(item)
        if key in seen:
            continue
        seen.add(key)
        rows.append(item)
    return rows


def public_item(item: Dict[str, Any]) -> Dict[str, Any]:
    """Only display data.  Credentials and indexer internals never reach here."""
    row = {
        "id": str(item.get("id") or ""),
        "feed": str(item.get("feed") or ""),
        "provider": str(item.get("provider") or ""),
        "provider_id": str(item.get("provider_id") or "")[:120],
        "page_url": str(item.get("page_url") or ""),
        "title": _text(item.get("title")),
        "thumb": str(item.get("thumb") or "")[:2048],
        "duration_sec": max(0, _as_int(item.get("duration_sec"))),
        "views": max(0, _as_int(item.get("views"))),
        "rating": round(min(10.0, _as_float(item.get("rating"))), 2),
        "published": _text(item.get("published"), 40),
        "tags": list(item.get("tags") or [])[:MAX_TAGS],
        "site_label": str(item.get("site_label") or item.get("provider") or "")[:120],
        "webdl": str(item.get("webdl") or "unsupported"),
        "webdl_supported": str(item.get("webdl") or "") == "ok",
        "library_state": str(item.get("library_state") or "not_in_library"),
        "in_library": bool(item.get("in_library")),
        "was_in_library": bool(item.get("was_in_library")),
        "library_match": item.get("library_match"),
        "was_library_match": item.get("was_library_match"),
        "library_count": int(item.get("library_count") or 0),
        "was_library_count": int(item.get("was_library_count") or 0),
    }
    if str(item.get("media_type") or "") == "movie":
        row.update({
            "media_type": "movie",
            "year": max(0, _as_int(item.get("year"))),
            "overview": _text(item.get("overview"), 900),
            "consensus": _text(item.get("consensus"), 500),
            "tomato_score": max(0, min(100, _as_int(item.get("tomato_score")))),
            "rank": max(0, _as_int(item.get("rank"))),
            "cast": [str(name)[:120] for name in (item.get("cast") or [])][:8],
            "director": _text(item.get("director"), 160),
            "poster_url": str(item.get("thumb") or "")[:2048],
        })
    return row


# --------------------------------------------------------------------------- #
# Building feeds
# --------------------------------------------------------------------------- #


def _empty_payload(definition: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "ok": True,
        "feed": feed_public(definition),
        "title": definition["title"],
        "items": [],
        "providers": [],
        "warnings": [],
        "has_more": False,
        "needs_preferences": False,
        "page": 1,
        "message": "",
    }


def _fetch_feed_mode(mode: str, page: int = 1) -> Dict[str, Any]:
    try:
        payload = adult_disc.feed(provider="all", mode=mode, page=page)
    except adult_disc.AdultDiscoveryError as exc:
        return {
            "ok": False,
            "items": [],
            "providers": [],
            "warnings": [{"code": "feed_error", "message": str(exc)}],
            "has_more": False,
        }
    except Exception as exc:  # defensive: a provider crash must not 500 the feed
        return {
            "ok": False,
            "items": [],
            "providers": [],
            "warnings": [
                {
                    "code": "feed_error",
                    "message": f"The public catalog could not be loaded ({type(exc).__name__}).",
                }
            ],
            "has_more": False,
        }
    return payload if isinstance(payload, dict) else {"ok": False, "items": []}


def _merge_payloads(payloads: List[Dict[str, Any]]) -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    providers: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    has_more = False
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        items.extend(
            row for row in (payload.get("items") or []) if isinstance(row, dict)
        )
        providers.extend(
            row for row in (payload.get("providers") or []) if isinstance(row, dict)
        )
        warnings.extend(
            row for row in (payload.get("warnings") or []) if isinstance(row, dict)
        )
        has_more = has_more or bool(payload.get("has_more"))
    return {
        "items": items,
        "providers": providers,
        "warnings": warnings,
        "has_more": has_more,
    }


def _best_key(item: Dict[str, Any]) -> Tuple[float, int, str]:
    return (
        _as_float(item.get("rating")),
        _as_int(item.get("views")),
        str(item.get("published") or ""),
    )


def _preference_queries(preferences: Dict[str, List[str]]) -> List[Tuple[str, str]]:
    """Specific terms first, then broad ones, with duplicates removed."""
    order = ("performers", "studios", "genres", "keywords")
    labels = {
        "performers": "favourite performer",
        "studios": "favourite studio",
        "genres": "favourite genre",
        "keywords": "favourite keyword",
    }
    queries: List[Tuple[str, str]] = []
    seen = set()
    for key in order:
        for raw in preferences.get(key) or []:
            text = _text(raw, 80)
            if len(text) < 2 or text.casefold() in seen:
                continue
            seen.add(text.casefold())
            queries.append((labels[key], text))
    return queries[:3]


def _build_for_you(definition: Dict[str, Any]) -> Dict[str, Any]:
    payload = _empty_payload(definition)
    profile = smart_engine.get_profile()
    preferences = smart_engine.adult_preferences(profile)
    if not preferences:
        payload["needs_preferences"] = True
        payload["message"] = (
            "No preference signals yet. Watch or import adult videos into the "
            "Library so this feed can be personalised."
        )
        return payload

    queries = _preference_queries(preferences)
    if not queries:
        payload["needs_preferences"] = True
        payload["message"] = "Preferences are not specific enough to build this feed."
        return payload

    items: List[Dict[str, Any]] = []
    providers: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    reason = queries[0][0]
    used = ""
    for label, query in queries:
        try:
            result = adult_disc.search(query=query, provider_filter="all", page=1)
        except adult_disc.AdultDiscoveryError as exc:
            warnings.append({"code": "search_error", "message": str(exc)})
            continue
        batch = [
            row
            for row in (result.get("items") or [])
            if isinstance(row, dict)
        ]
        providers.extend(
            row for row in (result.get("providers") or []) if isinstance(row, dict)
        )
        warnings.extend(
            row for row in (result.get("warnings") or []) if isinstance(row, dict)
        )
        if batch:
            items = batch
            used = query
            break

    if not items:
        payload["providers"] = providers
        payload["warnings"] = warnings
        payload["message"] = (
            "No public results match the current preferences. "
            "Try again later or update the Library."
        )
        return payload

    items = smart_engine.rank_catalog_items(items, profile)
    # rank_catalog_items returns raw discovery rows; they must be prepared so
    # each row gets the same stable id the resolve endpoint re-derives.
    prepared = [
        row
        for row in (_prepare(item, definition["id"]) for item in items)
        if row
    ]
    payload["items"] = _dedupe(prepared)[:MAX_FEED_ITEMS]
    payload["providers"] = providers
    payload["warnings"] = warnings
    payload["message"] = (
        f"Personalised from {reason}: {used}. "
        "Ordering uses local Library signals; results without a match are still shown."
    )
    return payload


def _build(feed_id: str, definition: Dict[str, Any], page: int = 1) -> Dict[str, Any]:
    if definition["id"] == "for_you":
        payload = _build_for_you(definition)
        payload["page"] = 1
        payload["has_more"] = False
        return payload
    if definition["id"] == "rt_sexiest_all_time":
        # Mainstream movies curated by Rotten Tomatoes, not the adult catalog.
        payload = movie_feeds.build_payload()
        payload["page"] = 1
        payload["has_more"] = False
        return payload

    if definition["id"] == "best_all_time":
        sources = [_fetch_feed_mode("top_rated", page)]
        key = _best_key
    else:  # defensive: every feed above returns early
        raise FeedError("Feed has no known builder.", 404)

    merged = _merge_payloads(sources)
    prepared = [
        row
        for row in (_prepare(item, definition["id"]) for item in merged["items"])
        if row
    ]
    prepared = _dedupe(prepared)
    prepared.sort(key=key, reverse=True)
    payload = _empty_payload(definition)
    # Muat lebih banyak: each page is a full upstream page; the client appends
    # pages instead of the server truncating the whole feed at a fixed cap.
    payload["items"] = prepared[:MAX_FEED_ITEMS]
    payload["providers"] = merged["providers"]
    payload["warnings"] = merged["warnings"]
    payload["has_more"] = bool(merged["has_more"]) and page < MAX_FEED_PAGES
    payload["page"] = page
    if not payload["items"]:
        payload["message"] = (
            "The public catalog returned no results. Check source health "
            "in the English Adult tab."
        )
    return payload


def _cache_get(feed_id: str) -> Optional[Dict[str, Any]]:
    now = _now()
    with _CACHE_LOCK:
        entry = _CACHE.get(feed_id)
        if not entry:
            return None
        stored_at, payload = entry
        if now - stored_at >= CACHE_TTL_SECONDS:
            _CACHE.pop(feed_id, None)
            return None
        return copy.deepcopy(payload)


def _cache_set(feed_id: str, payload: Dict[str, Any]) -> None:
    with _CACHE_LOCK:
        _CACHE[feed_id] = (_now(), copy.deepcopy(payload))


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def cache_size() -> int:
    with _CACHE_LOCK:
        return len(_CACHE)


def _normalise_page(value: Any) -> int:
    try:
        page = int(float(value))
    except (TypeError, ValueError):
        return 1
    return max(1, min(MAX_FEED_PAGES, page))


def build_feed(feed_id: Any, force: bool = False, page: Any = 1) -> Dict[str, Any]:
    definition = _definition(feed_id)
    key = definition["id"]
    page_number = _normalise_page(page)
    cache_key = key if page_number == 1 else f"{key}:p{page_number}"
    if not force:
        cached = _cache_get(cache_key)
        if cached is not None:
            cached["cache_state"] = {"hit": True, "ttl": int(CACHE_TTL_SECONDS)}
            return cached
    payload = _build(key, definition, page_number)
    payload["cache_state"] = {"hit": False, "ttl": int(CACHE_TTL_SECONDS)}
    _cache_set(cache_key, payload)
    return copy.deepcopy(payload)


def feed_public_payload(feed_id: Any, force: bool = False, page: Any = 1) -> Dict[str, Any]:
    """Public feed page: items are display-only rows with stable ids."""
    payload = build_feed(feed_id, force=force, page=page)
    # Category comes from the feed definition (the RT movie list is mainstream,
    # every other feed is adult), never from the id the caller happened to use.
    definition = _definition(feed_id)
    category = str(definition.get("category") or "english_adult")
    items = annotate_title_library(payload.get("items") or [], category)
    return {
        **payload,
        "items": [public_item(item) for item in items],
    }


def get_item(feed_id: Any, item_id: Any) -> Dict[str, Any]:
    """Re-derive one item from the server-built feed (never trust the client URL)."""
    wanted = str(item_id or "").strip()
    if not wanted:
        raise FeedError("Invalid feed item.", 400)
    definition = _definition(feed_id)
    # Pages are cached separately; scan them under one lock so an item opened
    # from page 3 resolves without rebuilding page 1.
    now = _now()
    found: Optional[Dict[str, Any]] = None
    with _CACHE_LOCK:
        for page in range(1, MAX_FEED_PAGES + 1):
            cache_key = definition["id"] if page == 1 else f"{definition['id']}:p{page}"
            entry = _CACHE.get(cache_key)
            if not entry:
                continue
            stored_at, payload = entry
            if now - stored_at >= CACHE_TTL_SECONDS:
                continue
            for item in payload.get("items") or []:
                if str(item.get("id") or "") == wanted:
                    found = copy.deepcopy(item)
                    break
            if found is not None:
                break
    if found is not None:
        return found
    # Fall back to a fresh build (cache may be cold) before giving up.
    payload = build_feed(feed_id)
    for item in payload.get("items") or []:
        if str(item.get("id") or "") == wanted:
            return item
    raise FeedError("Feed item not found. Reload the feed.", 404)


def feeds_payload() -> Dict[str, Any]:
    """The three feed definitions plus a lightweight preference summary."""
    profile = smart_engine.get_profile()
    preferences = smart_engine.adult_preferences(profile)
    favorites = smart_engine.adult_favorites(profile, limit=5)
    feeds = []
    for definition in FEEDS:
        cached = _cache_get(definition["id"])
        feeds.append({
            **feed_public(definition),
            "item_count": len(cached.get("items") or []) if cached else 0,
            "cached": cached is not None,            "needs_preferences": bool(
                definition.get("preference") and not preferences
            ),
        })
    return {
        "ok": True,
        "feeds": feeds,
        "has_signals": bool(preferences),
        "preferences": {
            "performers": [row.get("name") for row in favorites.get("performers") or []][:5],
            "genres": [row.get("name") for row in favorites.get("tags") or []][:5],
            "studios": [row.get("label") for row in favorites.get("sites") or []][:5],
            "keywords": [row.get("name") for row in favorites.get("keywords") or []][:5],
        },
        "message": "" if preferences else (
            "The \"Based on preferences\" feed becomes active once there are signals from the adult Library."
        ),
    }


# --------------------------------------------------------------------------- #
# Source resolution
# --------------------------------------------------------------------------- #


def _availability(
    item: Dict[str, Any],
    api_key: str,
    *,
    include_nzb: bool,
    force: bool,
) -> Dict[str, Any]:
    if not str(api_key or "").strip():
        return {
            "ok": False,
            "configured": False,
            "error": "TorBox API Key is not set in Settings.",
            "torrents": {"cached": [], "uncached": [], "unknown": []},
            "nzb": [],
            "nzb_groups": {"drunkenslug": [], "nzb_other": []},
            "counts": {
                "cached": 0,
                "uncached": 0,
                "unknown": 0,
                "nzb": 0,
                "drunkenslug": 0,
                "nzb_other": 0,
            },
            "recommended_order": source_priority.recommended_order(),
            "webdl": "unknown",
            "webdl_supported": False,
            "message": "",
        }
    try:
        return adult_availability.resolve_cached(
            item,
            api_key,
            include_nzb=include_nzb,
            force=force,
            scope="feed",
        )
    except adult_availability.AvailabilityError as exc:
        return {
            "ok": False,
            "configured": True,
            "error": str(exc),
            "torrents": {"cached": [], "uncached": [], "unknown": []},
            "nzb": [],
            "nzb_groups": {"drunkenslug": [], "nzb_other": []},
            "counts": {
                "cached": 0,
                "uncached": 0,
                "unknown": 0,
                "nzb": 0,
                "drunkenslug": 0,
                "nzb_other": 0,
            },
            "recommended_order": source_priority.recommended_order(),
            "webdl": "unknown",
            "webdl_supported": False,
            "message": "",
        }
    except Exception as exc:  # defensive: stream extraction should still return
        return {
            "ok": False,
            "configured": True,
            "error": f"Availability check failed ({type(exc).__name__}).",
            "torrents": {"cached": [], "uncached": [], "unknown": []},
            "nzb": [],
            "nzb_groups": {"drunkenslug": [], "nzb_other": []},
            "counts": {
                "cached": 0,
                "uncached": 0,
                "unknown": 0,
                "nzb": 0,
                "drunkenslug": 0,
                "nzb_other": 0,
            },
            "recommended_order": source_priority.recommended_order(),
            "webdl": "unknown",
            "webdl_supported": False,
            "message": "",
        }


def _direct_streams(item: Dict[str, Any], force: bool) -> Dict[str, Any]:
    try:
        payload = adult_streams.streams_for(item, force=force)
    except adult_disc.AdultDiscoveryError as exc:
        return {
            "ok": False,
            "streams": [],
            "warnings": [{"code": "streams_error", "message": str(exc)}],
            "page_meta": {},
        }
    except Exception as exc:  # defensive: never leak provider internals
        return {
            "ok": False,
            "streams": [],
            "warnings": [
                {
                    "code": "streams_error",
                    "message": f"Direct source could not be analysed ({type(exc).__name__}).",
                }
            ],
            "page_meta": {},
        }
    streams = [
        row
        for row in (payload.get("streams") or [])
        if isinstance(row, dict) and row.get("url")
    ][:MAX_STREAMS]
    for stream in streams:
        stream["source_card"] = standardize_source(stream, channel="discovery-feed")
    return {
        "ok": True,
        "streams": streams,
        "warnings": [
            row for row in (payload.get("warnings") or []) if isinstance(row, dict)
        ],
        "page_meta": payload.get("page_meta") or {},
        "cached": bool(payload.get("cached")),
    }


def resolve_sources(
    feed_id: Any,
    item_id: Any,
    api_key: str,
    *,
    include_nzb: bool = True,
    force: bool = False,
    tmdb_key: str = "",
) -> Dict[str, Any]:
    """Check every source type for one feed item in parallel.

    TorBox availability and provider stream extraction are independent, so a
    slow indexer never hides the direct HTML5/VLC/MPV streams.  The original
    provider page is always returned as the fallback "website" source.
    """
    definition = _definition(feed_id)
    item = get_item(feed_id, item_id)
    if definition["id"] == "rt_sexiest_all_time":
        return movie_feeds.resolve_item_sources(
            item, api_key, tmdb_key=tmdb_key, include_nzb=include_nzb
        )
    with ThreadPoolExecutor(max_workers=2) as pool:
        availability_future = pool.submit(
            _availability,
            item,
            api_key,
            include_nzb=include_nzb,
            force=force,
        )
        streams_future = pool.submit(_direct_streams, item, force)
        availability = availability_future.result()
        streams = streams_future.result()

    public = public_item(item)
    return {
        **public,
        "ok": True,
        "original_url": public["page_url"],
        "availability": availability,
        "streams": streams.get("streams") or [],
        "stream_warnings": streams.get("warnings") or [],
        "stream_page_meta": streams.get("page_meta") or {},
        "auto_add": {
            "enabled": True,
            "note": (
                "Torrents/NZBs sent to TorBox are monitored automatically and "
                "imported into the Library after the download finishes. Local downloads "
                "use the same auto-add queue."
            ),
        },
        "play_modes": ["web", "vlc", "mpv"],
    }
