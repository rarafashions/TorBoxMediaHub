"""Search public NZB indexers for the English Adult Discovery view."""
from __future__ import annotations

import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus, urlparse

import requests
from bs4 import BeautifulSoup

from feed_parser import parse_feed


HTTP = requests.Session()
HTTP.headers.update({
    "User-Agent": "TorBoxMediaHub/1.3 (NZB search)",
    "Accept": "application/rss+xml, application/xml, text/xml, text/html;q=0.9, */*;q=0.8",
})
TIMEOUT = (5, 12)
MAX_BODY_BYTES = 12 * 1024 * 1024
MAX_RESULTS_PER_INDEXER = 60
_LOCK = threading.Lock()
_CACHE: Dict[Tuple[str, str], Tuple[float, Dict[str, Any]]] = {}
_CACHE_TTL = 180

_INDEXER_HOSTS = {
    "nzbindex": {"nzbindex.com", "www.nzbindex.com", "nzbindex.nl", "www.nzbindex.nl"},
    "binsearch": {"binsearch.info", "www.binsearch.info"},
    "nzbking": {"nzbking.com", "www.nzbking.com"},
}


def _file_size(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, (int, float)):
        return max(0, int(value))
    match = re.search(r"([\d.,]+)\s*(bytes?|[KMGT]i?B)?\b", str(value), re.I)
    if not match:
        return 0
    raw = match.group(1)
    if "," in raw and "." not in raw:
        tail = raw.rsplit(",", 1)[-1]
        raw = raw.replace(",", "" if len(tail) == 3 else ".")
    else:
        raw = raw.replace(",", "")
    try:
        amount = float(raw)
    except ValueError:
        return 0
    unit = (match.group(2) or "").lower()
    power = {"": 0, "b": 0, "byte": 0, "bytes": 0, "kb": 1, "kib": 1,
             "mb": 2, "mib": 2, "gb": 3, "gib": 3, "tb": 4, "tib": 4}.get(unit)
    return max(0, int(amount * 1024 ** power)) if power is not None else 0


def _published(value: str) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        return ""
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError, OverflowError):
        return text[:80]


def _published_from_text(value: str) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        return ""
    absolute = _published(text)
    if absolute != text:
        return absolute
    age = re.search(r"(\d+)\s*(minute|hour|day|week|month|year)s?\s+ago", text, re.I)
    if age:
        amount = int(age.group(1))
        unit = age.group(2).lower()
        seconds = amount * {"minute": 60, "hour": 3600, "day": 86400,
                            "week": 604800, "month": 2592000, "year": 31536000}[unit]
        stamp = datetime.now(timezone.utc).timestamp() - seconds
        return datetime.fromtimestamp(stamp, timezone.utc).isoformat(timespec="seconds")
    return ""


def _read_response(response: requests.Response) -> bytes:
    chunks: List[bytes] = []
    total = 0
    for chunk in response.iter_content(65536):
        if not chunk:
            continue
        total += len(chunk)
        if total > MAX_BODY_BYTES:
            raise ValueError("Indexer response is too large.")
        chunks.append(chunk)
    return b"".join(chunks)


def _nzbindex_search(query: str, sort: str) -> Dict[str, Any]:
    site_sort = "sizedesc" if sort == "size" else "agedesc"
    url = f"https://nzbindex.com/search/rss/?q={quote_plus(query)}&hidespam=1&sort={site_sort}&complete=1&max={MAX_RESULTS_PER_INDEXER}"
    response = HTTP.get(url, timeout=TIMEOUT, stream=True)
    try:
        if response.status_code != 200:
            raise RuntimeError(f"HTTP {response.status_code}")
        soup = parse_feed(_read_response(response))
    finally:
        response.close()
    items = []
    for row in soup.find_all("item"):
        title = row.title.get_text(" ", strip=True) if row.title else ""
        link = row.link.get_text(" ", strip=True) if row.link else ""
        enclosure = row.find("enclosure")
        download_ref = str(enclosure.get("url") if enclosure else link).strip()
        if not title or not download_ref:
            continue
        parsed = urlparse(download_ref)
        if parsed.scheme != "https" or parsed.hostname not in _INDEXER_HOSTS["nzbindex"]:
            continue
        description = row.description.get_text(" ", strip=True) if row.description else ""
        items.append({
            "indexer": "nzbindex",
            "indexer_label": "NZBIndex",
            "site_label": "NZBIndex",
            "nzb_item_id": download_ref,
            "title": title[:400],
            "file_size": _file_size(description),
            "published": _published(row.pubDate.get_text(" ", strip=True) if row.pubDate else ""),
            "kind": "usenet",
        })
    return {"items": items, "status": "ok"}


def _binsearch_search(query: str, sort: str) -> Dict[str, Any]:
    url = f"https://binsearch.info/?q={quote_plus(query)}&max=100&adv_age=1100&server=2"
    response = HTTP.get(url, timeout=TIMEOUT, stream=True)
    try:
        if response.status_code != 200:
            raise RuntimeError(f"HTTP {response.status_code}")
        soup = BeautifulSoup(_read_response(response), "html.parser")
    finally:
        response.close()
    items = []
    seen = set()
    for link in soup.select('a[href^="/details/"]'):
        href = str(link.get("href") or "").strip()
        item_id = href.split("/details/", 1)[-1].strip("/")
        if not item_id or item_id in seen:
            continue
        seen.add(item_id)
        title = " ".join((link.get("title") or link.get_text(" ", strip=True) or "").split())
        if not title:
            title = " ".join(link.parent.get_text(" ", strip=True).split())[:400]
        if not title:
            continue
        row = link.find_parent("tr") or link.parent
        for _ in range(2):
            if row is None or row.name in {"tr", "li"}:
                break
            row = row.parent
        context = " ".join((row or link.parent).get_text(" ", strip=True).split())
        size = _file_size(context)
        published = _published_from_text(context)
        items.append({
            "indexer": "binsearch",
            "indexer_label": "Binsearch",
            "site_label": "Binsearch",
            "nzb_item_id": item_id[:200],
            "title": title[:400],
            "file_size": size,
            "published": published,
            "kind": "usenet",
        })
    return {"items": items, "status": "ok"}


def _nzbking_search(query: str, sort: str) -> Dict[str, Any]:
    import discovery_indexers as disc_idx
    items = disc_idx.search_nzbking_html(query, limit=MAX_RESULTS_PER_INDEXER, video_only=True)
    return {"items": items, "status": "ok"}


_SEARCHERS = {"nzbindex": _nzbindex_search, "binsearch": _binsearch_search, "nzbking": _nzbking_search}
_INDEXER_LABELS = {
    "nzbindex": "NZBIndex",
    "binsearch": "Binsearch",
    "nzbking": "NZBKing",
    "nzbfinder": "NZBFinder",
    "nzbgeek": "NZBGeek",
    "drunkenslug": "DrunkenSlug",
    "newznab": "Newznab",
    "prowlarr": "Prowlarr",
}


def _normalize_configured_rows(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Coerce configured-indexer rows into the shape the adult view sorts/renders."""
    out: List[Dict[str, Any]] = []
    for row in items or []:
        if not isinstance(row, dict):
            continue
        normalized = dict(row)
        normalized["published"] = _published(row.get("published") or "")
        normalized["file_size"] = _file_size(row.get("file_size") or row.get("size"))
        label = str(
            row.get("indexer_label") or row.get("source") or row.get("indexer") or ""
        ).strip()
        normalized["indexer_label"] = label
        normalized["site_label"] = str(row.get("site_label") or label)
        if normalized.get("indexer") and normalized.get("nzb_item_id"):
            out.append(normalized)
    return out


def _configured_searchers() -> Dict[str, Any]:
    """Build searchers for NZB indexers configured in Settings.

    NZBFinder, Newznab and Prowlarr keep their base URL and API key in the
    server database. They are only queried when fully configured so a missing
    credential never becomes a runtime error for the adult views.
    """
    try:
        import database_manager as db
        from discovery_support import normalize_indexer_base_url, sanitize_api_key
    except Exception:
        return {}
    try:
        settings = db.get_settings() or {}
    except Exception:
        return {}
    out: Dict[str, Any] = {}

    # DrunkenSlug is the primary adult NZB indexer, so it is listed first.
    drunkenslug_key = sanitize_api_key(settings.get("drunkenslug_api_key"))
    if drunkenslug_key:
        def _drunkenslug(query: str, sort: str, api_key: str = drunkenslug_key) -> Dict[str, Any]:
            import discovery_indexers as disc_idx

            items = disc_idx.search_drunkenslug(
                query, category="english_adult",
                limit=MAX_RESULTS_PER_INDEXER, api_key=api_key,
            )
            return {"items": _normalize_configured_rows(items), "status": "ok"}

        out["drunkenslug"] = _drunkenslug

    nzbfinder_key = str(settings.get("nzbfinder_api_key") or "").strip()
    if nzbfinder_key:
        def _nzbfinder(query: str, sort: str, api_key: str = nzbfinder_key) -> Dict[str, Any]:
            import discovery_indexers as disc_idx

            items = disc_idx.search_nzbfinder(
                query, category="english_adult",
                limit=MAX_RESULTS_PER_INDEXER, api_key=api_key, want="nzb",
            )
            return {"items": _normalize_configured_rows(items), "status": "ok"}

        out["nzbfinder"] = _nzbfinder

    nzbgeek_key = sanitize_api_key(settings.get("nzbgeek_api_key"))
    if nzbgeek_key:
        def _nzbgeek(query: str, sort: str, api_key: str = nzbgeek_key) -> Dict[str, Any]:
            import discovery_indexers as disc_idx

            items = disc_idx.search_nzbgeek(
                query, category="english_adult",
                limit=MAX_RESULTS_PER_INDEXER, api_key=api_key,
            )
            return {"items": _normalize_configured_rows(items), "status": "ok"}

        out["nzbgeek"] = _nzbgeek

    for source in ("newznab", "prowlarr"):
        base, _err = normalize_indexer_base_url(settings.get(f"{source}_url") or "")
        api_key = str(settings.get(f"{source}_api_key") or "").strip()
        if not base or not api_key:
            continue

        def _configured(
            query: str,
            sort: str,
            source: str = source,
            base: str = base,
            api_key: str = api_key,
        ) -> Dict[str, Any]:
            import discovery_indexers as disc_idx

            search = disc_idx.search_newznab if source == "newznab" else disc_idx.search_prowlarr
            items = search(
                query, category="english_adult", limit=MAX_RESULTS_PER_INDEXER,
                base_url=base, api_key=api_key, want="nzb",
            )
            return {"items": _normalize_configured_rows(items), "status": "ok"}

        out[source] = _configured
    return out


# Stage 2 indexers query a shared Prowlarr/Jackett instance and are slow, so the
# manual Finder resolves them after the public indexers have rendered.
CONFIGURED_STAGE_IDS = ("newznab", "prowlarr")


def configured_stage_indexers() -> List[str]:
    """Configured Prowlarr/Jackett NZB endpoints, as stable lowercase ids."""
    try:
        return sorted(key for key in _configured_searchers() if key in CONFIGURED_STAGE_IDS)
    except Exception:
        return []


def search(query: Any, sort: Any = "newest", stage: str = "all") -> Dict[str, Any]:
    cleaned = " ".join(str(query or "").split())[:160]
    if len(cleaned) < 2:
        raise ValueError("Enter a keyword with at least 2 characters to search NZB.")
    order = "size" if str(sort or "").strip().lower() == "size" else "newest"
    stage = str(stage or "all").strip().lower()
    if stage not in {"all", "local", "configured"}:
        stage = "all"
    key = (cleaned.casefold(), order, stage)
    now = time.monotonic()
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and now - cached[0] < _CACHE_TTL:
            return dict(cached[1])

    configured = _configured_searchers()
    stage_two = {name: fn for name, fn in configured.items() if name in CONFIGURED_STAGE_IDS}
    if stage == "configured":
        searchers = dict(stage_two)
    elif stage == "local":
        searchers = dict(_SEARCHERS)
        searchers.update({name: fn for name, fn in configured.items() if name not in CONFIGURED_STAGE_IDS})
    else:
        searchers = dict(_SEARCHERS)
        searchers.update(configured)
    if not searchers:
        payload = {"ok": True, "items": [], "providers": [], "sort": order, "query": cleaned}
        with _LOCK:
            _CACHE[key] = (now, payload)
        return payload
    states = {
        name: {"id": name, "label": _INDEXER_LABELS.get(name, name), "status": "pending", "count": 0}
        for name in searchers
    }
    results: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=len(searchers)) as pool:
        futures = {pool.submit(searcher, cleaned, order): name for name, searcher in searchers.items()}
        for future in as_completed(futures):
            name = futures[future]
            try:
                data = future.result()
                fresh = data.get("items") or []
                states[name].update(status="results" if fresh else "no_results", count=len(fresh))
                results.extend(fresh)
            except Exception as exc:
                states[name].update(status="error", error=str(exc)[:160])

    unique = {}
    for item in results:
        key_item = (item["indexer"], item["nzb_item_id"])
        unique.setdefault(key_item, item)
    results = list(unique.values())
    if order == "size":
        results.sort(key=lambda item: (int(item.get("file_size") or 0) > 0,
                                       int(item.get("file_size") or 0)), reverse=True)
    else:
        results.sort(key=lambda item: item.get("published") or "", reverse=True)
    payload = {
        "ok": True,
        "items": results[:60],
        "providers": list(states.values()),
        "sort": order,
        "query": cleaned,
    }
    with _LOCK:
        _CACHE[key] = (now, payload)
        if len(_CACHE) > 100:
            oldest = min(_CACHE, key=lambda entry: _CACHE[entry][0])
            _CACHE.pop(oldest, None)
    return payload


_DS_ORDER_SORT = {"relevance": "", "newest": "age", "size": "size", "grabs": "grabs"}
# Fetch new releases / Fetch older in the Browse DrunkenSlug tab are limited to
# these XXX subcategories instead of the whole 6000 parent category.
_DS_BROWSE_CATEGORY_IDS = ("6010", "6030", "6040", "6045", "6070")
_DS_PER_PAGE = 50
_DS_MAX_PER_PAGE = 100
# A browse URL can name any page. The saved feed only ever holds what a person
# paged through, so cap the request: asking for page 10,000 would otherwise
# walk the indexer one API call per missing page.
_DS_MAX_BROWSE_PAGE = 40

# The browser only ever sends the opaque DrunkenSlug item id back, so the last
# cards the user saw are kept in memory to rebuild one release without another
# indexer search. Durable cards now live in the ds_browse_items table managed by
# adult_ds_browse: the old cache/drunkenslug_items.json write was removed, and
# the constant only remains so reset can delete the legacy file on upgrade.
_DS_ITEMS: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_DS_ITEM_TTL = 6 * 3600
_DS_ITEM_LIMIT = 500
_DS_ITEMS_FILE = "drunkenslug_items.json"
_DS_NZB_HASHES: Dict[str, Tuple[float, str]] = {}
_DS_NZB_HASH_TTL = 30 * 60
_DS_MAX_SITES = 8


def _ds_items_path() -> str:
    import database_manager as db

    return os.path.join(db.CACHE_DIR, _DS_ITEMS_FILE)


def _trim_ds_items_locked(now: float) -> None:
    for key in [k for k, (stamp, _) in _DS_ITEMS.items() if now - stamp > _DS_ITEM_TTL]:
        _DS_ITEMS.pop(key, None)
    while len(_DS_ITEMS) > _DS_ITEM_LIMIT:
        oldest = min(_DS_ITEMS, key=lambda entry: _DS_ITEMS[entry][0])
        _DS_ITEMS.pop(oldest, None)


def reset_drunkenslug_item_cache(*, disk: bool = False) -> None:
    """Clear the in-memory cards (tests); with ``disk`` also the saved rows."""
    with _LOCK:
        _DS_ITEMS.clear()
    if disk:
        try:
            os.remove(_ds_items_path())
        except OSError:
            pass
        try:
            import adult_ds_browse

            adult_ds_browse.clear_cache()
        except Exception:
            pass


def _remember_ds_memory(items: List[Dict[str, Any]]) -> None:
    now = time.time()
    with _LOCK:
        for item in items:
            guid = str(item.get("nzb_item_id") or "")
            if guid:
                _DS_ITEMS[guid] = (now, dict(item))
        _trim_ds_items_locked(now)


def _remember_ds_items(items: List[Dict[str, Any]], scope: str = "") -> None:
    """Keep the cards for the detail sheet and append them to SQLite.

    The table write is best-effort: a read-only data directory must never break
    search or the card detail. The Browse cache path writes through
    adult_ds_browse.browse_feed directly, so it does not call this twice.
    """
    _remember_ds_memory(items)
    if not scope:
        return
    try:
        import adult_ds_browse

        adult_ds_browse.store_items(scope, items)
    except Exception:
        pass


def drunkenslug_item(guid: Any) -> Optional[Dict[str, Any]]:
    """Return one DS card seen earlier by id, or ``None`` when unknown.

    Only opaque item ids are accepted, so a browser cannot ask the server to
    rebuild an arbitrary indexer row. A memory miss reads the durable
    ``ds_browse_items`` table, so an open detail sheet survives a restart.
    """
    key = str(guid or "").strip()
    if not key or not re.fullmatch(r"[A-Za-z0-9._~-]{1,200}", key):
        return None
    with _LOCK:
        entry = _DS_ITEMS.get(key)
    if entry and time.time() - entry[0] <= _DS_ITEM_TTL:
        return dict(entry[1])
    try:
        import adult_ds_browse

        saved = adult_ds_browse.item_by_guid(key)
    except Exception:
        saved = None
    if saved:
        return dict(saved)
    # The Adults Media Finder serves its cached DrunkenSlug catalogue from
    # SQLite, so a card opened from that grid may not be in the recent-card
    # table. Fall back to the catalogue row by opaque guid.
    try:
        import adult_ds_catalog

        catalog_item = adult_ds_catalog.item_by_guid(key)
    except Exception:
        catalog_item = None
    if catalog_item:
        return dict(catalog_item)
    # Selected Adults Media has its own per-keyword catalogue table.
    try:
        import adult_selected_catalog

        selected_item = adult_selected_catalog.item_by_guid(key)
    except Exception:
        selected_item = None
    return dict(selected_item) if selected_item else None



def drunkenslug_nzb_hash(item: Dict[str, Any], api_key: str) -> Dict[str, Any]:
    """MD5 of the NZB file, the identity TorBox uses for Usenet cache checks.

    DrunkenSlug publishes no file hash, so the NZB itself is fetched once (a
    small XML file, not media) and hashed. The result is cached briefly because
    the detail panel polls it while a download runs.
    """
    import hashlib

    import discovery_indexers as disc_idx

    guid = str((item or {}).get("nzb_item_id") or "").strip()
    if not guid:
        return {"ok": False, "hash": "", "reason": "missing_item_id"}
    if not api_key:
        return {"ok": False, "hash": "", "reason": "missing_api_key"}
    now = time.time()
    with _LOCK:
        cached = _DS_NZB_HASHES.get(guid)
    if cached and now - cached[0] <= _DS_NZB_HASH_TTL:
        return {"ok": True, "hash": cached[1], "reason": ""}
    try:
        _name, body = disc_idx._download_configured_nzb("drunkenslug", guid)
    except Exception as exc:
        return {"ok": False, "hash": "", "reason": str(exc)[:160]}
    digest = hashlib.md5(body).hexdigest().lower()
    with _LOCK:
        _DS_NZB_HASHES[guid] = (now, digest)
        if len(_DS_NZB_HASHES) > 1000:
            oldest = min(_DS_NZB_HASHES, key=lambda entry: _DS_NZB_HASHES[entry][0])
            _DS_NZB_HASHES.pop(oldest, None)
    return {"ok": True, "hash": digest, "reason": ""}


def drunkenslug_cache_state(item: Dict[str, Any], api_key: str) -> Dict[str, Any]:
    """Ask TorBox whether this release is already available for Usenet.

    A release that already exists in the TorBox Usenet list is found by title
    first, so the common cached case costs no DrunkenSlug NZB download. Only
    when no title matches is the NZB fetched once and hashed for
    /usenet/checkcached, because DrunkenSlug publishes no file hash.
    """
    from torbox_api import _check_torbox_cached_hashes, find_usenet_by_title

    state: Dict[str, Any] = {
        "ok": False,
        "checked": False,
        "cached": False,
        "hash": "",
        "reason": "",
        "usenet_id": "",
        "download_state": "",
        "matched_by": "",
    }
    if not api_key:
        state["reason"] = "missing_api_key"
        return state
    title_diagnostics: Dict[str, Any] = {}
    title_row = find_usenet_by_title(
        api_key, item.get("title") or "", diagnostics=title_diagnostics
    )
    if title_row and title_row.get("id"):
        state["checked"] = True
        state["ok"] = True
        state["cached"] = True
        state["matched_by"] = "title"
        state["usenet_id"] = str(title_row.get("id") or "")
        state["download_state"] = str(title_row.get("download_state") or "")
        state["hash"] = ""
        return state
    digest = drunkenslug_nzb_hash(item, api_key)
    state["hash"] = digest.get("hash") or ""
    if not digest.get("ok"):
        state["reason"] = digest.get("reason") or ""
        return state
    diagnostics: Dict[str, Any] = {}
    found = _check_torbox_cached_hashes(
        api_key, "usenet", [state["hash"]], diagnostics=diagnostics
    )
    state["checked"] = bool(diagnostics.get("ok"))
    state["ok"] = bool(diagnostics.get("ok"))
    state["cached"] = state["hash"] in {str(value).lower() for value in found}
    if state["cached"]:
        state["matched_by"] = "hash"
    if not state["ok"]:
        state["reason"] = str(diagnostics.get("reason") or "cache_check_failed")
    return state


def _drunkenslug_catalog_item(
    row: Dict[str, Any],
    *,
    site: Any = None,
    cover: str = "",
) -> Dict[str, Any]:
    """Shape one DrunkenSlug NZB row as a Discovery catalog card.

    The row keeps the opaque item id only; the key-bearing download URL never
    leaves the indexer row, and the release page is rebuilt from the safe id.
    DrunkenSlug sends no artwork, so the registry cover of the matched studio
    (or the selected site) is attached as the card cover.
    """
    from urllib.parse import urljoin

    import adult_registry

    item_id = str(row.get("nzb_item_id") or "").strip()
    title = str(row.get("title") or "").strip()[:400]
    label = str((site or {}).get("label") or "").strip()
    query = adult_registry.ds_keyword(site) if site is not None else ""
    # DrunkenSlug publishes the real release thumbnail at a stable public path;
    # derive it from the opaque guid before falling back to the registry brand.
    ds_cover = ""
    try:
        import adult_ds_catalog

        ds_cover = adult_ds_catalog.cover_url_for_guid(item_id)
    except Exception:
        ds_cover = ""
    if ds_cover:
        cover = ds_cover
    elif not cover:
        cover = adult_registry.cover_for_title(title)
    published_raw = str(row.get("published") or "").strip()
    published = _published(published_raw) if published_raw else ""
    date = published[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", published) else ""
    size = int(row.get("file_size") or row.get("size") or 0)
    release_url = ""
    if item_id and re.fullmatch(r"[A-Za-z0-9._~-]{1,200}", item_id):
        release_url = urljoin("https://drunkenslug.com/", f"details/{item_id}")
    return {
        "id": f"drunkenslug:{item_id}",
        "title": title,
        "kind": "usenet",
        "source_kind": "drunkenslug",
        "media_type": "adult",
        "content": "english_adult",
        "provider": label or "DrunkenSlug",
        "site": label or "DrunkenSlug",
        "site_id": str((site or {}).get("id") or ""),
        "source": "DrunkenSlug",
        "indexer": "drunkenslug",
        "indexer_label": "DrunkenSlug",
        "nzb_indexer": "drunkenslug",
        "nzb_item_id": item_id,
        "hash": str(row.get("hash") or ""),
        "file_size": size,
        "size": size,
        "size_bytes": size,
        "published": published,
        "date": date,
        "category": str(row.get("category") or "XXX")[:80],
        "grabs": row.get("grabs"),
        "release_url": release_url,
        "query": query,
        "cover_url": cover,
        "poster_url": cover,
        "poster": (
            {"url": cover, "source": "drunkenslug", "status": "found"}
            if ds_cover
            else {"url": cover, "source": "site", "status": "found"}
            if cover
            else {"url": "", "source": "none", "status": "missing"}
        ),
    }


def drunkenslug_status() -> Dict[str, Any]:
    """Key state and public caps for the DrunkenSlug Discovery tab.

    The key itself never leaves the server: the payload carries only whether it
    is stored and its length. Caps come from the public Newznab endpoint.
    """
    import database_manager as db
    import discovery_indexers as disc_idx
    from discovery_support import sanitize_api_key

    try:
        settings = db.get_settings() or {}
    except Exception:
        settings = {}
    api_key = sanitize_api_key(settings.get("drunkenslug_api_key"))
    caps = disc_idx.drunkenslug_caps()
    return {
        "ok": True,
        "configured": bool(api_key),
        "key_length": len(api_key),
        "server": str(caps.get("server") or ""),
        "version": str(caps.get("version") or ""),
        "limit": caps.get("limit"),
        "xxx_categories": caps.get("xxx"),
        "caps_ok": bool(caps.get("ok")),
        "caps_error": str(caps.get("error") or ""),
        "max_results": _DS_MAX_PER_PAGE,
        "account_url": "https://drunkenslug.com",
        "note": (
            "DrunkenSlug public Newznab caps: category 6000 (XXX) and a limit of "
            f"{_DS_MAX_PER_PAGE} results per request."
        ),
    }


def browse_drunkenslug(
    *,
    site_id: Any = "",
    sites: Any = None,
    query: Any = "",
    page: Any = 1,
    per_page: Any = _DS_PER_PAGE,
    order: Any = "newest",
    refresh: Any = False,
    older: Any = False,
    anchor: Any = "",
) -> Dict[str, Any]:
    """Browse/search DrunkenSlug for the Adults Media Finder and the DS chip.

    ``site_id``/``sites`` are resolved against the registry so the browser never
    chooses the keyword for a known site; a free ``query`` is used only when no
    site is given (the Browse DrunkenSlug chip). Several sites are searched one
    keyword each on the same page and interleaved, so multi-site Finder results
    never read the sites' own pages and never need the per-card availability
    endpoint. A missing key returns a normal ``configured: false`` payload so
    the UI can point at Settings instead of showing an error.
    """
    import adult_ds_catalog
    import adult_registry
    import database_manager as db
    from discovery_support import sanitize_api_key

    def _failure(message: str) -> Dict[str, Any]:
        return {
            "ok": False,
            "configured": True,
            "items": [],
            "error": message,
            "page": 1,
            "per_page": _DS_PER_PAGE,
            "offset": 0,
            "has_more": False,
            "auto_add": adult_ds_catalog.auto_add_state(),
        }

    raw_ids: List[str] = []
    if isinstance(sites, str):
        raw_ids = [part.strip().lower() for part in sites.split(",") if part.strip()]
    elif isinstance(sites, (list, tuple, set)):
        raw_ids = [str(part).strip().lower() for part in sites if str(part).strip()]
    clean_site = str(site_id or "").strip().lower()
    if clean_site:
        raw_ids = [clean_site] + [key for key in raw_ids if key != clean_site]
    requested_ids = list(dict.fromkeys(raw_ids))
    if len(requested_ids) > _DS_MAX_SITES:
        return _failure(
            f"At most {_DS_MAX_SITES} sites per DrunkenSlug search. "
            "Pick fewer sites or use a keyword."
        )

    selected: List[Tuple[Dict[str, Any], str]] = []
    for key in requested_ids:
        site = adult_registry.get_site(key)
        if site is None:
            return _failure("Site is not in the Adults Media Finder registry.")
        keyword = adult_registry.ds_keyword(site)
        if not keyword:
            return _failure("This site has no DrunkenSlug keyword.")
        selected.append((site, keyword))

    extra = " ".join(str(query or "").split())[:80]
    if not selected:
        keyword = " ".join(str(query or "").split())[:160]
        # An empty keyword is the Browse DrunkenSlug chip: it lists the XXX
        # category by age. A single character is still rejected as too broad.
        if keyword and len(keyword) < 2:
            return _failure("Enter a keyword with at least 2 characters.")
        display_query = keyword
    else:
        if extra and len(extra) < 2:
            # A typed keyword narrows the site search instead of escaping the
            # registry scope, so "Evil Angel" + "anal" stays on-brand.
            extra = ""
        # A single site reports the keyword actually sent to DrunkenSlug so the
        # UI and tests keep the "Pornhub" / "Evil Angel anal" label; several
        # sites report only the typed narrowing text.
        display_query = (
            f"{selected[0][1]} {extra}".strip()
            if len(selected) == 1
            else extra
        )

    try:
        current_page = max(1, min(int(page), _DS_MAX_BROWSE_PAGE))
    except (TypeError, ValueError):
        current_page = 1
    try:
        page_size = max(1, min(int(per_page), _DS_MAX_PER_PAGE))
    except (TypeError, ValueError):
        page_size = _DS_PER_PAGE
    offset = (current_page - 1) * page_size
    order_key = str(order or "newest").strip().lower()
    if order_key not in _DS_ORDER_SORT:
        order_key = "newest"

    try:
        settings = db.get_settings() or {}
    except Exception:
        settings = {}
    api_key = sanitize_api_key(settings.get("drunkenslug_api_key"))
    site_public_rows = [
        adult_registry.site_public(site) for site, _ in selected
    ]
    single_site = selected[0][0] if len(selected) == 1 else None
    site_public = site_public_rows[0] if single_site is not None else None
    site_label = ", ".join(
        str((row or {}).get("label") or "") for row in site_public_rows
    ).strip(", ")
    base = {
        "configurable": True,
        "page": current_page,
        "per_page": page_size,
        "offset": offset,
        "page_offset": offset,
        "order": order_key,
        "query": display_query,
        "site": site_public,
        "site_label": site_label,
        "sites": site_public_rows,
        "auto_add": adult_ds_catalog.auto_add_state(),
    }
    if not api_key:
        return {
            "ok": True,
            "configured": False,
            "items": [],
            "has_more": False,
            "message": "Fill in the DrunkenSlug API key in Settings to search releases for this site.",
            **base,
        }

    import adult_ds_browse
    import discovery_indexers as disc_idx

    def _search(
        keyword_text: str,
        page_number: int = 1,
        *,
        category_ids: Any = None,
    ) -> List[Dict[str, Any]]:
        return disc_idx.search_drunkenslug(
            keyword_text,
            category="english_adult",
            category_ids=category_ids,
            limit=page_size,
            offset=(max(1, int(page_number)) - 1) * page_size,
            sort=_DS_ORDER_SORT[order_key],
            api_key=api_key,
        )

    def _cards(
        site: Any,
        rows: List[Dict[str, Any]],
        seen_ids: set,
    ) -> List[Dict[str, Any]]:
        cover = adult_registry.cover_url(site) if site is not None else ""
        cards = []
        for row in rows:
            item = _drunkenslug_catalog_item(row, site=site, cover=cover)
            if not item["title"] or not item["nzb_item_id"] or item["id"] in seen_ids:
                continue
            seen_ids.add(item["id"])
            cards.append(item)
        return cards

    site_ids = [str(site.get("id") or "") for site, _ in selected]
    scope = adult_ds_browse.scope_for(
        site_ids=site_ids,
        query=keyword if not selected else extra,
        order=order_key,
        per_page=page_size,
    )
    # The Browse DrunkenSlug tab (free keyword or empty category browse) is
    # served from the ds_browse_items table. Registry site searches keep the
    # live path, but still append their cards for the detail sheet.
    cache_browse = not selected and order_key in {"newest", "size", "grabs"}
    items: List[Dict[str, Any]] = []
    has_more = False
    # Browse DrunkenSlug reads a saved page first, so the tab can report how
    # many listings it has and whether the page came from the local table. The
    # keys are additive: a site search keeps the previous payload shape.
    browse_info: Dict[str, Any] = {}
    try:
        if cache_browse:
            def _fetch_page(page_number: int) -> List[Dict[str, Any]]:
                rows = _search(
                    keyword,
                    page_number,
                    category_ids=_DS_BROWSE_CATEGORY_IDS,
                )
                return _cards(None, rows, set())[:page_size]

            result = adult_ds_browse.browse_feed(
                scope,
                page=current_page,
                per_page=page_size,
                order=order_key,
                fetch=_fetch_page,
                ttl_seconds=adult_ds_browse.BROWSE_TTL_SECONDS,
                refresh=(
                    refresh is True
                    or str(refresh).strip().lower() in {"1", "true", "yes", "on"}
                ),
                older=(
                    older is True
                    or str(older).strip().lower() in {"1", "true", "yes", "on"}
                ),
                anchor=str(anchor or "")[:80],
            )
            items = result["items"]
            has_more = bool(result["has_more"])
            browse_info = {
                "total": int(result.get("total") or 0),
                "covered_pages": int(result.get("covered_pages") or 0),
                "from_cache": bool(result.get("from_cache")),
                "stale": bool(result.get("stale")),
                "fetched_pages": int(result.get("fetched_pages") or 0),
                "fetched_page": int(result.get("fetched_page") or 0),
                "added": int(result.get("added") or 0),
                "scope_has_more": bool(result.get("scope_has_more")),
                "next_page": int(result.get("next_page") or 0),
                "last_fetched": str(result.get("last_fetched") or ""),
                "last_scan_at": str(result.get("last_scan_at") or ""),
                "page_fetched_at": str(result.get("page_fetched_at") or ""),
                "added_ids": [
                    str(value)
                    for value in (result.get("added_ids") or [])[:100]
                ],
                "anchor_page": int(result.get("anchor_page") or 0),
                "expired": bool(result.get("expired")),
            }
            _remember_ds_memory(items)
        else:
            if not selected:
                groups: List[Tuple[Dict[str, Any], List[Dict[str, Any]]]] = [
                    (None, _search(keyword, current_page))
                ]
            else:
                groups = [
                    (
                        site,
                        _search(
                            f"{site_keyword} {extra}".strip()[:160],
                            current_page,
                        ),
                    )
                    for site, site_keyword in selected
                ]
            seen: set = set()
            if len(groups) == 1:
                rows = groups[0][1]
                items = _cards(groups[0][0], rows, seen)[:page_size]
                has_more = len(rows) >= page_size and bool(items)
            else:
                buckets = [_cards(site, rows, seen) for site, rows in groups]
                cursor = 0
                while len(items) < page_size and any(cursor < len(bucket) for bucket in buckets):
                    for bucket in buckets:
                        if cursor >= len(bucket) or len(items) >= page_size:
                            continue
                        items.append(bucket[cursor])
                    cursor += 1
                has_more = any(len(bucket) >= page_size for bucket in buckets) and bool(items)
            _remember_ds_items(items, scope)
    except ValueError as exc:
        return {**base, "ok": False, "items": [], "has_more": False, "error": str(exc)}
    except Exception as exc:
        return {
            **base,
            "ok": False,
            "items": [],
            "has_more": False,
            "error": str(exc)[:240],
        }

    message = ""
    hint = ""
    if not items:
        if len(selected) == 1:
            hint = (
                f'No releases for "{display_query}" on DrunkenSlug. '
                "Try a shorter keyword, such as the brand name without extra words."
            )
        elif selected:
            hint = (
                f"No DrunkenSlug releases for {len(selected)} selected site"
                f"{'' if len(selected) == 1 else 's'}. "
                "Try a shorter keyword or pick fewer sites."
            )
        else:
            hint = "No releases for that keyword. Try another shorter keyword."
    return {
        "ok": True,
        "configured": True,
        "items": items,
        "has_more": has_more,
        "message": message,
        "hint": hint,
        **browse_info,
        **base,
    }


def download_nzb(indexer: Any, item_id: Any) -> Tuple[str, bytes]:
    """Download an NZB only from the indexers returned by ``search``.

    Newznab and Prowlarr NZBs are delegated to ``discovery_indexers`` because
    their base URL and API key live in the server settings, not in the payload.
    """
    source = str(indexer or "").strip().lower()
    ref = str(item_id or "").strip()
    if source in {"newznab", "prowlarr", "nzbfinder", "nzbgeek", "drunkenslug"}:
        import discovery_indexers as disc_idx

        return disc_idx.download_public_nzb(source, ref)
    if source not in _INDEXER_HOSTS or not ref or len(ref) > 2048:
        raise ValueError("Invalid NZB reference.")
    if source == "nzbindex":
        parsed = urlparse(ref)
        if parsed.scheme != "https" or parsed.hostname not in _INDEXER_HOSTS[source] or not parsed.path.startswith("/download/"):
            raise ValueError("Invalid NZBIndex link.")
        url = ref
        filename = parsed.path.rsplit("/", 1)[-1] or "download.nzb"
    elif source == "nzbking":
        import discovery_indexers as disc_idx
        return disc_idx.download_public_nzb(source, ref)
    else:
        if not re.fullmatch(r"[A-Za-z0-9._~:-]{1,200}", ref):
            raise ValueError("Invalid Binsearch NZB ID.")
        url = f"https://binsearch.info/nzb?{ref}=on"
        filename = f"{ref[:120]}.nzb"

    import discovery_indexers as disc_idx
    label = disc_idx._INDEXER_LABELS.get(source, source.title())
    for _ in range(4):
        response = HTTP.get(url, timeout=TIMEOUT, stream=True, allow_redirects=False)
        try:
            if response.is_redirect or response.is_permanent_redirect:
                location = response.headers.get("Location") or ""
                response.close()
                from urllib.parse import urljoin
                url = urljoin(url, location)
                parsed = urlparse(url)
                if parsed.scheme != "https" or parsed.hostname not in _INDEXER_HOSTS[source]:
                    raise disc_idx.NzbDownloadError(
                        "The indexer redirected the NZB download to a disallowed domain."
                    )
                continue
            if response.status_code in (401, 403):
                raise disc_idx.NzbDownloadError(
                    f"{label} rejected the request (HTTP {response.status_code}). Try another indexer."
                )
            if response.status_code == 429:
                raise disc_idx.NzbDownloadError(
                    f"{label} is rate-limiting requests (HTTP 429). Try again shortly or pick another indexer."
                )
            if response.status_code == 404:
                raise disc_idx.NzbDownloadError(
                    f"The NZB release is no longer available on {label} (HTTP 404)."
                )
            if response.status_code != 200:
                raise disc_idx.NzbDownloadError(
                    f"{label} returned HTTP {response.status_code}. Try another indexer."
                )
            body = _read_response(response)
            if not re.search(rb"<nzb(?:\s|>)", body[:4096], re.I):
                raise disc_idx.NzbDownloadError(
                    f"{label} did not return a valid NZB file. Try another indexer."
                )
            return filename, body
        finally:
            response.close()
    raise disc_idx.NzbDownloadError("Too many redirects while fetching the NZB. Try another indexer.")
