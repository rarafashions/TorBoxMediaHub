"""One canonical Discovery item/response shape (Fase 12.1 / D5b).

The seven Discovery surfaces grew their own payloads (Film & Serial, Film
Kurasi, English Adult, Discovery Feeds 18+, Adults Media Finder, Smart Indo
Finder, Finder Manual). The cards can only stay identical if the data has the
same shape, so every endpoint builds its rows through this module.

Nothing is removed: the provider-specific fields stay exactly as they were and
the canonical keys are added on top. That keeps the old endpoints compatible
while giving every surface the same vocabulary:

    item = {
        id, stable_id, source_key, source_kind,
        title, year, overview, rating, genres, duration_sec, episodes,
        page_url, category, media_type, site_label,
        poster: {url, source, status},
        library_state, capabilities: {torbox, webdl, stream, nzb, local},
    }

`source_kind` keeps the provenance value the row already carries (`api`,
`html`, `manual`, `registry_site`, `indo_site`, ...). It is never rewritten,
because the UI and the Indo capability rules test it by value.

There is deliberately no `raw` copy of the original row: every provider field
stays at the top level, so a duplicate would double each response for nothing.
"""

from typing import Any, Dict, Iterable, List, Optional

LIBRARY_STATES = ("in_library", "was_in_library", "not_in_library")

# Mirrors DEFAULT_COVER_KEYS in static/ui/core/cover.js, in the same order.
POSTER_KEYS = (
    "poster.url",
    "poster_source",
    "thumb",
    "poster_url",
    "background_url",
    "page_meta.poster",
    "tpdb.poster_url",
)

CAPABILITY_KEYS = ("torbox", "webdl", "stream", "nzb", "local")

_WEBDL_SENDABLE = frozenset({"ok", "conditional"})
_SERIES_CATEGORIES = frozenset({"tv_show", "anime", "donghua"})


def _pick(item: Any, key: str) -> str:
    value: Any = item
    for part in key.split("."):
        if not isinstance(value, dict):
            return ""
        value = value.get(part)
    return value.strip() if isinstance(value, str) else ""


def _url(value: Any) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not text:
        return ""
    if text.startswith("/api/discover/poster-proxy"):
        return text
    if text.startswith("https://") or text.startswith("http://"):
        return text
    return ""


def _source_for(key: str, item: Dict[str, Any], url: str = "") -> str:
    declared = _pick(item, "poster.source") if isinstance(item.get("poster"), dict) else ""
    if declared in {"tmdb", "anilist", "page", "site", "none"}:
        return declared
    host = ""
    try:
        from urllib.parse import urlparse

        host = (urlparse(url).hostname or "").lower()
    except Exception:
        host = ""
    if host.endswith("image.tmdb.org"):
        return "tmdb"
    if "anilist" in host:
        return "anilist"
    if key.startswith("tpdb."):
        return "tpdb"
    if "tmdb" in key:
        return "tmdb"
    if "anilist" in key:
        return "anilist"
    if "site" in key or "cover_url" in key:
        return "site"
    return "page"


def poster_for(item: Any) -> Dict[str, str]:
    """`{url, source, status}` using the same order as the browser."""

    row = item if isinstance(item, dict) else {}
    for key in POSTER_KEYS:
        url = _url(_pick(row, key))
        if url:
            return {"url": url, "source": _source_for(key, row, url), "status": "found"}
    declared = row.get("poster") if isinstance(row.get("poster"), dict) else {}
    status = str(declared.get("status") or "").strip().lower()
    if status not in {"pending", "missing"}:
        status = "missing"
    return {"url": "", "source": str(declared.get("source") or "none"), "status": status}


def library_state_for(item: Any) -> str:
    """Annotated library state, or `unknown` when the surface does not annotate."""

    row = item if isinstance(item, dict) else {}
    value = str(row.get("library_state") or "").strip().lower()
    if value in LIBRARY_STATES:
        return value
    if row.get("in_library"):
        return "in_library"
    if row.get("was_in_library"):
        return "was_in_library"
    return "unknown"


def capabilities_for(item: Any, source_kind: str = "") -> Dict[str, bool]:
    """Which channels can act on this row.

    A site page (`indo_site`) is never a TorBox source: the TorBox host cannot
    fetch it, so only the player and the local downloader are offered. Every
    other row follows the fields it already publishes.
    """

    row = item if isinstance(item, dict) else {}
    kind = str(source_kind or row.get("source_kind") or "").strip().lower()
    page_url = bool(str(row.get("page_url") or row.get("url") or "").strip())
    webdl = str(row.get("webdl") or ("ok" if row.get("webdl_supported") else "")).strip().lower()
    kind_value = str(row.get("kind") or "").strip().lower()

    if kind == "indo_site":
        return {
            "torbox": False,
            "webdl": False,
            "stream": page_url,
            "nzb": False,
            "local": page_url,
        }

    sendable = webdl in _WEBDL_SENDABLE
    return {
        "torbox": bool(sendable or kind_value in {"torrent", "usenet"}),
        "webdl": sendable,
        "stream": page_url,
        "nzb": kind_value == "usenet",
        "local": page_url,
    }


def _native_id(item: Dict[str, Any]) -> str:
    for key in ("id", "provider_id", "film_key", "url", "page_url", "title"):
        value = str(item.get(key) or "").strip()
        if value:
            return value
    return ""


def stable_id(item: Any, source_key: str) -> str:
    """`"<source>:<native id>"`, stable across calls and tabs."""

    row = item if isinstance(item, dict) else {}
    native = _native_id(row)
    existing = str(row.get("id") or "").strip()
    if existing and ":" in existing:
        return existing
    return f"{source_key}:{native}" if native else ""


def normalize_item(
    item: Any,
    *,
    source_key: str,
    source_kind: str = "",
    category: str = "",
    media_type: str = "",
) -> Dict[str, Any]:
    """Return a copy of `item` with the canonical keys filled in."""

    if not isinstance(item, dict):
        return {}
    row = dict(item)
    key = str(source_key or row.get("provider") or "discovery").strip()
    kind = str(source_kind or row.get("source_kind") or "").strip()

    stable = stable_id(row, key)
    if not str(row.get("id") or "").strip() and stable:
        row["id"] = stable
    row["stable_id"] = stable
    row["source_key"] = key
    if kind:
        row["source_kind"] = kind
    if category and not row.get("category"):
        row["category"] = category
    if media_type and not row.get("media_type"):
        row["media_type"] = media_type
    elif not row.get("media_type"):
        tagged = str(row.get("category") or "").strip().lower()
        if tagged:
            row["media_type"] = "series" if tagged in _SERIES_CATEGORIES else "movie"
    row["poster"] = poster_for(row)
    row["library_state"] = library_state_for(row)
    row["capabilities"] = capabilities_for(row, kind or str(row.get("source_kind") or ""))
    return row


def normalize_items(items: Iterable[Any], *, source_key: Any = "", **kwargs: Any) -> List[Dict[str, Any]]:
    """Normalize each row. `source_key` may be a callable when one endpoint
    mixes providers (the adult catalogue does)."""

    rows = items if isinstance(items, (list, tuple)) else []
    key = source_key
    if callable(key):
        return [
            normalize_item(item, source_key=str(key(item) or "discovery"), **kwargs)
            for item in rows
            if isinstance(item, dict)
        ]
    return [normalize_item(item, source_key=str(key or "discovery"), **kwargs) for item in rows if isinstance(item, dict)]


def auto_add_state(
    enabled: bool = False, category: str = "", note: str = ""
) -> Dict[str, Any]:
    return {"enabled": bool(enabled), "category": str(category or ""), "note": str(note or "")}


def cache_state(
    *,
    hit: bool = False,
    built_at: str = "",
    ttl: int = 0,
) -> Dict[str, Any]:
    return {"hit": bool(hit), "built_at": str(built_at or ""), "ttl": int(ttl or 0)}


def response(
    items: Optional[List[Dict[str, Any]]] = None,
    *,
    ok: bool = True,
    page: int = 1,
    has_more: bool = False,
    providers: Optional[List[Dict[str, Any]]] = None,
    warnings: Optional[List[Any]] = None,
    notices: Optional[List[str]] = None,
    auto_add: Optional[Dict[str, Any]] = None,
    cache: Optional[Dict[str, Any]] = None,
    **legacy: Any,
) -> Dict[str, Any]:
    """Canonical response envelope plus the endpoint's legacy keys.

    Legacy keys (`results`, `count`, `offset`, `sites`, ...) are merged on top
    so no client breaks. `items` and `results` point at the same list.
    """

    rows = items if isinstance(items, list) else []
    payload: Dict[str, Any] = {
        "ok": bool(ok),
        "items": rows,
        "page": int(page or 1),
        "has_more": bool(has_more),
        "providers": list(providers or []),
        "warnings": list(warnings or []),
        "notices": list(notices or []),
        "auto_add": auto_add if isinstance(auto_add, dict) else auto_add_state(),
        "cache": cache if isinstance(cache, dict) else cache_state(),
    }
    payload.update(legacy)
    return payload


def failure(
    error: str,
    *,
    page: int = 1,
    **legacy: Any,
) -> Dict[str, Any]:
    """Error envelope with the same canonical keys and an empty item list."""

    legacy.setdefault("error", str(error or "Discovery gagal."))
    return response(
        [],
        ok=False,
        page=page,
        notices=[str(error)] if error else [],
        **legacy,
    )
