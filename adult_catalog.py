"""Release metadata for Adults Media Finder (ThePornDB).

This module is deliberately *read-only*.  It resolves the 50 registry entries to
ThePornDB sites and returns normalized release metadata for the GUI.  It never
downloads media, never bypasses a paywall and never sends a page URL to TorBox.

Design rules:

- The API key comes from settings and only ever travels in an Authorization
  header.  It is never returned, logged or embedded in an error message.
- User input is limited to a short query, a registry site ID and bounded
  pagination values.  Upstream paths are fixed.
- Raw upstream payloads are cached for ten minutes.  A failed request never
  poisons the cache, and one endpoint failing does not erase the other.
- Normalized rows keep only display fields.  Posters must be HTTPS; page links
  are optional and validated before they reach the browser.
"""

import copy
import json
import re
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlsplit

import requests
from requests.exceptions import RequestException, Timeout

import adult_registry
import database_manager as db

TPDB_BASE = "https://api.theporndb.net"
HTTP_TIMEOUT = (4, 12)
CACHE_TTL_SECONDS = 600
CACHE_MAX_ENTRIES = 192
MAX_QUERY_LEN = 120
MAX_PER_PAGE = 24
MAX_PAGE = 50
MAX_TITLE_LEN = 240
MAX_DESCRIPTION_LEN = 1600
MAX_PERFORMERS = 8
MAX_TAGS = 10
MAX_URL_LEN = 2048
MAX_ID_LEN = 64
MAX_RELATED = 12

_ORDER_VALUES = frozenset(
    {
        "duration_asc",
        "duration_desc",
        "former_created",
        "former_released",
        "former_updated",
        "most_relevant",
        "recently_created",
        "recently_released",
        "recently_updated",
    }
)
_ID_RE = re.compile(r"^[0-9a-fA-F-]{8,64}$")

HTTP_SESSION = requests.Session()

_CACHE: "OrderedDict[str, Tuple[float, Dict[str, Any]]]" = OrderedDict()
_CACHE_LOCK = threading.Lock()


class CatalogError(Exception):
    """A safe, user-facing catalog failure with an HTTP status."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = int(status)


def configured() -> bool:
    """True when a TPDB key is available; the registry works without it."""
    return bool(str(db.get_settings().get("tpdb_api_key") or "").strip())


def _api_key() -> str:
    return str(db.get_settings().get("tpdb_api_key") or "").strip()


def _cache_get(key: str) -> Optional[Dict[str, Any]]:
    now = time.time()
    with _CACHE_LOCK:
        row = _CACHE.get(key)
        if not row:
            return None
        saved_at, value = row
        if now - saved_at >= CACHE_TTL_SECONDS:
            _CACHE.pop(key, None)
            return None
        _CACHE.move_to_end(key)
        return copy.deepcopy(value)


def _cache_set(key: str, value: Dict[str, Any]) -> None:
    with _CACHE_LOCK:
        _CACHE[key] = (time.time(), copy.deepcopy(value))
        _CACHE.move_to_end(key)
        while len(_CACHE) > CACHE_MAX_ENTRIES:
            _CACHE.popitem(last=False)


def _safe_text(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _safe_https(value: Any) -> str:
    text = str(value or "").strip()
    if not text or len(text) > MAX_URL_LEN:
        return ""
    parsed = urlsplit(text)
    if parsed.scheme != "https" or not parsed.netloc:
        return ""
    return text


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _names(values: Any, limit: int) -> List[str]:
    rows: List[str] = []
    seen = set()
    for value in values or []:
        name = value.get("name") if isinstance(value, dict) else value
        clean = _safe_text(name, 120)
        key = clean.casefold()
        if not clean or key in seen:
            continue
        seen.add(key)
        rows.append(clean)
        if len(rows) >= limit:
            break
    return rows


def _meta(payload: Dict[str, Any]) -> Dict[str, Any]:
    meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
    current = _as_int(meta.get("current_page"), 1)
    last = _as_int(meta.get("last_page"), 0)
    total = _as_int(meta.get("total"), 0)
    return {
        "current_page": current,
        "last_page": last,
        "total": total,
        "has_more": bool(last and current < last),
    }


def _request(path: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """Call one fixed TPDB path. Never leaks the key or response body."""
    api_key = _api_key()
    if not api_key:
        raise CatalogError("ThePornDB API key is not set in Settings.", 503)

    cache_key = path + "|" + json.dumps(params, sort_keys=True, default=str)
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
    }
    try:
        response = HTTP_SESSION.get(
            f"{TPDB_BASE}{path}",
            params=params,
            headers=headers,
            timeout=HTTP_TIMEOUT,
        )
    except Timeout:
        raise CatalogError("ThePornDB did not respond. Try again.", 504)
    except RequestException:
        raise CatalogError("Connection to ThePornDB failed.", 502)

    status = int(response.status_code)
    if status in (401, 403):
        raise CatalogError("ThePornDB rejected the API key. Check Settings.", 401)
    if status == 404:
        raise CatalogError("Release not found on ThePornDB.", 404)
    if status == 429:
        raise CatalogError("ThePornDB rate-limited the request. Try again in a moment.", 429)
    if status >= 500:
        raise CatalogError("ThePornDB is unavailable. Try again.", 502)
    if status != 200:
        raise CatalogError(f"ThePornDB returned HTTP {status}.", 502)

    try:
        payload = response.json()
    except ValueError:
        raise CatalogError("Invalid ThePornDB response.", 502)
    if not isinstance(payload, dict):
        raise CatalogError("Invalid ThePornDB response.", 502)

    _cache_set(cache_key, payload)
    return payload


def _page_number(value: Any, default: int = 1) -> int:
    page = _as_int(value, default)
    if page < 1 or page > MAX_PAGE:
        raise CatalogError("Invalid page.", 400)
    return page


def _per_page(value: Any) -> int:
    per_page = _as_int(value, MAX_PER_PAGE)
    if per_page < 1:
        raise CatalogError("Invalid page size.", 400)
    return min(per_page, MAX_PER_PAGE)


def _pick_image(row: Dict[str, Any]) -> str:
    candidates: List[Any] = [
        row.get("poster"),
        row.get("poster_image"),
    ]
    background = row.get("background")
    if isinstance(background, dict):
        candidates.extend(
            [background.get("large"), background.get("full"), background.get("medium")]
        )
    elif isinstance(background, str):
        candidates.append(background)
    candidates.extend([row.get("image"), row.get("back_image")])
    for value in candidates:
        clean = _safe_https(value)
        if clean:
            return clean
    return ""


def _pick_background(row: Dict[str, Any]) -> str:
    background = row.get("background")
    if isinstance(background, dict):
        for key in ("full", "large", "medium"):
            clean = _safe_https(background.get(key))
            if clean:
                return clean
    elif isinstance(background, str):
        clean = _safe_https(background)
        if clean:
            return clean
    return ""


def _site_fields(row: Dict[str, Any], fallback_site: str) -> Tuple[str, str, int, str]:
    site = row.get("site")
    if isinstance(site, str):
        return site, "", 0, ""
    if not isinstance(site, dict):
        return fallback_site, "", 0, ""
    site_name = _safe_text(site.get("name"), 160) or fallback_site
    network = site.get("network")
    if isinstance(network, dict):
        network_name = _safe_text(network.get("name"), 160)
    else:
        network_name = _safe_text(network, 160)
    site_id = _as_int(site.get("id"), 0)
    site_url = _safe_https(site.get("url"))
    return site_name, network_name, site_id, site_url


def _normalize(
    row: Dict[str, Any],
    fallback_site: str = "",
    endpoint: str = "scenes",
    detail: bool = False,
) -> Dict[str, Any]:
    if not isinstance(row, dict):
        return {}
    release_id = _safe_text(row.get("id") or row.get("_id"), MAX_ID_LEN)
    title = _safe_text(row.get("title"), MAX_TITLE_LEN) or "(Untitled)"
    date_value = _safe_text(row.get("date"), 10)
    year = _as_int(date_value[:4], 0) if re.match(r"^\d{4}", date_value) else 0
    site_name, network_name, site_id, site_url = _site_fields(row, fallback_site)
    duration = _as_int(row.get("duration"), 0)
    if duration < 0 or duration > 86400:
        duration = 0
    rating = _as_float(row.get("rating"), 0.0)
    if rating < 0 or rating > 10:
        rating = 0.0
    item: Dict[str, Any] = {
        "id": release_id,
        "title": title,
        "date": date_value,
        "year": year,
        "site": site_name,
        "site_id": site_id,
        "network": network_name,
        "poster_url": _pick_image(row),
        "performers": _names(row.get("performers"), MAX_PERFORMERS),
        "tags": _names(row.get("tags"), MAX_TAGS),
        "duration_sec": duration,
        "rating": round(rating, 2),
        "url": _safe_https(row.get("url")),
        "external_id": _safe_text(row.get("external_id") or row.get("sku"), 48),
        "slug": _safe_text(row.get("slug"), 200),
        "type": _safe_text(row.get("type"), 24),
        "metadata_source": "ThePornDB",
        "metadata_endpoint": endpoint,
    }
    if detail:
        item["description"] = _safe_text(row.get("description"), MAX_DESCRIPTION_LEN)
        item["background_url"] = _pick_background(row)
        item["site_url"] = site_url
        # The official trailer/sample is the only direct media URL ThePornDB
        # publishes.  It feeds the local yt-dlp/aria2c source panel; it is kept
        # out of list responses so search payloads stay small.
        item["trailer"] = _safe_https(row.get("trailer"))
    return item


def _search_one(
    endpoint: str,
    site: Optional[Dict[str, Any]],
    query: str,
    page: int,
    per_page: int,
    order: str,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    params: Dict[str, Any] = {
        "per_page": per_page,
        "page": page,
        "orderBy": order,
    }
    if site is not None:
        params["site"] = site["tpdb_name"]
        operation = site.get("tpdb_site_operation")
        if operation:
            params["site_operation"] = operation
    if query:
        params["q"] = query
    payload = _request(f"/{endpoint}", params)
    rows = payload.get("data")
    if not isinstance(rows, list):
        rows = []
    fallback = site["label"] if site else ""
    items = [
        item
        for item in (_normalize(row, fallback_site=fallback, endpoint=endpoint) for row in rows)
        if item.get("id")
    ]
    return items, _meta(payload)


def search(
    query: str = "",
    site_id: str = "",
    content: str = "all",
    page: Any = 1,
    per_page: Any = MAX_PER_PAGE,
    order: str = "recently_released",
    pages: int = 1,
) -> Dict[str, Any]:
    """Search release metadata, optionally scoped to one registry site."""
    clean_query = " ".join(str(query or "").split())[:MAX_QUERY_LEN]
    if clean_query and len(clean_query) < 2:
        raise CatalogError("Search term must be at least 2 characters.", 400)
    clean_order = str(order or "").strip()
    if clean_order not in _ORDER_VALUES:
        clean_order = "recently_released"
    page_value = _page_number(page)
    per_page_value = _per_page(per_page)
    try:
        pages_value = max(1, min(5, int(pages or 1)))
    except (TypeError, ValueError):
        pages_value = 1

    site: Optional[Dict[str, Any]] = None
    if str(site_id or "").strip():
        site = adult_registry.get_site(site_id)
        if site is None:
            raise CatalogError("Site not found in the registry.", 404)
        clean_content = site["content"]
    else:
        clean_content = str(content or "all").strip()
        if clean_content not in ("all", "english_adult", "jav"):
            raise CatalogError("Unknown content type.", 400)

    if not clean_query and site is None:
        raise CatalogError("Select a site or enter a search term.", 400)

    base: Dict[str, Any] = {
        "ok": True,
        "configured": configured(),
        "query": clean_query,
        "query_used": clean_query,
        "page": page_value,
        "per_page": per_page_value,
        "sources": [],
    }
    if site is not None:
        base["site"] = adult_registry.site_public(site)
    if not base["configured"]:
        base.update(
            {
                "items": [],
                "has_more": False,
                "total": 0,
                "message": (
                    "ThePornDB API key is not set in Settings. The registry can "
                    "still be opened; new metadata becomes active after the key is set."
                ),
            }
        )
        return base

    if site is not None:
        endpoint = site["tpdb_endpoint"]
        items, meta = _search_one(
            endpoint, site, clean_query, page_value, per_page_value, clean_order
        )
        base.update(
            {
                "items": items,
                "has_more": meta["has_more"],
                "total": meta["total"],
                "sources": [{"provider": "theporndb", "endpoint": endpoint}],
            }
        )
        return base

    endpoints = (
        ["jav"]
        if clean_content == "jav"
        else ["scenes"]
        if clean_content == "english_adult"
        else ["scenes", "jav"]
    )
    slice_size = per_page_value if len(endpoints) == 1 else max(1, per_page_value // 2)

    def run_search(query_text: str) -> Dict[str, Any]:
        """Run the fixed endpoint set once (or across bounded pages) and merge normalized rows."""
        rows: List[Dict[str, Any]] = []
        row_ids: set = set()
        run_errors: List[CatalogError] = []
        run_sources: List[Dict[str, Any]] = []
        seen_sources: set = set()
        run_has_more = False
        run_totals = 0
        run_total_known = True
        for endpoint in endpoints:
            ep_has_more = False
            for p_offset in range(pages_value):
                cur_page = page_value + p_offset
                if cur_page > MAX_PAGE:
                    break
                try:
                    items, meta = _search_one(
                        endpoint, None, query_text, cur_page, slice_size, clean_order
                    )
                except CatalogError as exc:
                    run_errors.append(exc)
                    break
                if endpoint not in seen_sources:
                    seen_sources.add(endpoint)
                    run_sources.append({"provider": "theporndb", "endpoint": endpoint})
                ep_has_more = bool(meta["has_more"])
                if p_offset == 0:
                    if meta["total"]:
                        run_totals += int(meta["total"])
                    else:
                        run_total_known = False
                for item in items:
                    key = item.get("id") or ""
                    if not key or key in row_ids:
                        continue
                    row_ids.add(key)
                    rows.append(item)
                if not ep_has_more or not items:
                    break
            run_has_more = run_has_more or ep_has_more
        return {
            "items": rows,
            "errors": run_errors,
            "sources": run_sources,
            "has_more": run_has_more,
            "totals": run_totals,
            "total_known": run_total_known,
        }

    result = run_search(clean_query)
    merged: List[Dict[str, Any]] = result["items"]
    errors: List[CatalogError] = result["errors"]
    sources: List[Dict[str, Any]] = result["sources"]
    has_more = result["has_more"]
    totals = result["totals"]
    total_known = result["total_known"]

    if not merged and errors and len(errors) == len(endpoints):
        raise errors[0]

    if clean_order != "most_relevant" or not clean_query:
        merged.sort(key=lambda item: (item.get("date") or "", item.get("title") or ""), reverse=True)
    max_items = per_page_value * pages_value if pages_value > 1 else per_page_value
    base.update(
        {
            "items": merged[:max_items],
            "has_more": has_more,
            "total": totals if total_known else 0,
            "sources": sources,
        }
    )
    messages = []
    if errors:
        messages.append(
            "Some metadata could not be loaded from ThePornDB. "
            "Available results are still shown."
            if merged
            else "Some metadata could not be loaded from ThePornDB."
        )
    if messages:
        base["message"] = " ".join(messages)
    return base


def detail(release_id: str) -> Dict[str, Any]:
    """Fetch one release by its ThePornDB UUID."""
    clean_id = str(release_id or "").strip()
    if not clean_id or len(clean_id) > MAX_ID_LEN or not _ID_RE.match(clean_id):
        raise CatalogError("Invalid release ID.", 400)
    if not configured():
        return {
            "ok": True,
            "configured": False,
            "item": None,
            "message": "ThePornDB API key is not set in Settings.",
        }

    last_error: Optional[CatalogError] = None
    for endpoint in ("scenes", "jav"):
        try:
            payload = _request(f"/{endpoint}/{quote(clean_id, safe='')}", {})
        except CatalogError as exc:
            if exc.status == 404:
                last_error = exc
                continue
            raise
        row = payload.get("data")
        if isinstance(row, list):
            row = row[0] if row else None
        if isinstance(row, dict):
            item = _normalize(row, endpoint=endpoint, detail=True)
            if item.get("id"):
                return {
                    "ok": True,
                    "configured": True,
                    "item": item,
                    "source": {"provider": "theporndb", "endpoint": endpoint},
                }
        last_error = CatalogError("Release not found on ThePornDB.", 404)
    raise last_error or CatalogError("Release not found on ThePornDB.", 404)


def _registry_site_for_name(name: str) -> Optional[Dict[str, Any]]:
    wanted = " ".join(str(name or "").split()).casefold()
    if not wanted:
        return None
    for site in adult_registry.SITES:
        candidates = [site.get("label"), site.get("id"), *(site.get("aliases") or ())]
        if any(" ".join(str(value or "").split()).casefold() == wanted for value in candidates):
            return site
    return None


def _related_score_seed(seed: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "tags": {
            " ".join(str(tag).split()).casefold()
            for tag in (seed.get("tags") or [])
            if str(tag or "").strip()
        },
        "performers": {
            " ".join(str(name).split()).casefold()
            for name in (seed.get("performers") or [])
            if str(name or "").strip()
        },
        "site": " ".join(str(seed.get("site") or "").split()).casefold(),
    }


def related(release_id: str, limit: Any = 8) -> Dict[str, Any]:
    """Return metadata-only related releases for one catalog release.

    Signals, in order: shared performers, shared tags, same site.  All calls are
    bounded read-only ThePornDB searches; nothing is downloaded and no provider
    page is fetched.  A failing sub-search degrades to partial results.
    """
    seed_payload = detail(release_id)
    if seed_payload.get("configured") is False:
        return {
            "ok": True,
            "configured": False,
            "seed": None,
            "items": [],
            "message": seed_payload.get("message")
            or "ThePornDB API key is not set in Settings.",
        }
    seed = seed_payload.get("item")
    if not isinstance(seed, dict) or not seed.get("id"):
        return {
            "ok": True,
            "configured": True,
            "seed": None,
            "items": [],
            "message": "Release not found on ThePornDB.",
        }

    try:
        wanted_limit = max(1, min(MAX_RELATED, int(limit)))
    except (TypeError, ValueError):
        wanted_limit = 8
    tags = [tag for tag in (seed.get("tags") or []) if str(tag or "").strip()][:2]
    performers = [
        name for name in (seed.get("performers") or []) if str(name or "").strip()
    ][:2]
    site = seed.get("site") or ""
    site_entry = _registry_site_for_name(site)
    site_id = site_entry["id"] if site_entry else ""
    content = "jav" if seed.get("metadata_endpoint") == "jav" else "english_adult"
    signals = _related_score_seed(seed)

    candidates: Dict[str, Dict[str, Any]] = {}
    errors: List[CatalogError] = []
    search_count = 0

    def collect(rows: List[Dict[str, Any]], reason: str, weight: float) -> None:
        for row in rows:
            key = str(row.get("id") or "")
            if not key or key == str(seed.get("id")):
                continue
            entry = candidates.get(key)
            if entry is None:
                entry = {"item": row, "score": 0.0, "reasons": []}
                candidates[key] = entry
            entry["score"] += weight
            entry["reasons"].append((weight, reason))

    for performer in performers:
        try:
            payload = search(
                query=performer,
                content=content,
                per_page=10,
                order="most_relevant",
            )
        except CatalogError as exc:
            errors.append(exc)
            continue
        search_count += 1
        wanted = " ".join(performer.split()).casefold()
        matched = [
            row
            for row in payload.get("items") or []
            if wanted
            in {
                " ".join(str(name).split()).casefold()
                for name in (row.get("performers") or [])
            }
        ]
        collect(matched, f"Pemain {performer}", 2.5)

    for tag in tags:
        try:
            payload = search(
                query=tag,
                site_id=site_id,
                content=content,
                per_page=10,
                order="most_relevant",
            )
        except CatalogError as exc:
            errors.append(exc)
            continue
        search_count += 1
        wanted = " ".join(tag.split()).casefold()
        matched = [
            row
            for row in payload.get("items") or []
            if wanted
            in {
                " ".join(str(value).split()).casefold()
                for value in (row.get("tags") or [])
            }
        ]
        collect(matched, f"Tag {tag}", 2.0)

    if not candidates and site_id:
        try:
            payload = search(site_id=site_id, per_page=12)
        except CatalogError as exc:
            errors.append(exc)
        else:
            search_count += 1
            collect(payload.get("items") or [], f"Studio {site}", 1.0)

    ranked: List[Tuple[float, Dict[str, Any]]] = []
    for entry in candidates.values():
        row = entry["item"]
        score = float(entry["score"])
        if str(row.get("site") or "").casefold() == signals["site"] and signals["site"]:
            score += 1.0
            entry["reasons"].append((1.0, f"Studio {row.get('site')}"))
        rating = float(row.get("rating") or 0.0)
        if rating > 0:
            score += min(10.0, rating) * 0.05
        entry["reasons"].sort(key=lambda value: value[0], reverse=True)
        reason = " · ".join(
            dict.fromkeys(label for _weight, label in entry["reasons"][:2])
        )
        card = dict(row)
        card["related_reason"] = reason
        card["related_score"] = round(score, 3)
        ranked.append((score, card))

    ranked.sort(key=lambda value: value[0], reverse=True)
    items = [card for _score, card in ranked[:wanted_limit]]
    payload: Dict[str, Any] = {
        "ok": True,
        "configured": True,
        "seed": seed,
        "items": items,
        "sources": [{"provider": "theporndb", "endpoint": seed.get("metadata_endpoint") or "scenes"}],
        "queries": search_count,
    }
    if errors and not items:
        raise errors[0]
    if errors:
        payload["message"] = (
            "Some related searches could not be loaded from ThePornDB. "
            "Available results are still shown."
        )
    elif not items:
        payload["message"] = (
            "No related releases from ThePornDB match this item yet."
        )
    return payload