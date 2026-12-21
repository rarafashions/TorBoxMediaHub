"""Search the official websites listed in :mod:`adult_registry`.

This module is the Adults Media Finder *search plane*: the browser asks for a
keyword, the server reads the public result pages the site itself publishes,
and the answer never depends on ThePornDB.  Metadata (cover, synopsis,
duration) is read from the release page with
:func:`adult_streams.page_metadata` when a card is opened; ThePornDB is only
used later, during Enrich Meta or after a download is added to the library.

Design rules:

- Only registry sites with a verified public search adapter are queried.
  Sites that hide search behind JavaScript, a login wall or Cloudflare stay
  ``manual_only``: the API returns their official URL instead of pretending
  there are no results.
- Every URL is built from the registry; user text only ever reaches an encoded
  query parameter.  Page URLs are re-checked against the site's registered
  domains, so a redirect cannot smuggle in another host.
- One slow or blocked site never fails the whole request.  Each site reports
  its own status, and a short cooldown stops repeat hits on failures.
- Responses are cached in memory (10 minutes) and never include a stack trace,
  provider HTML, credentials or tracking parameters.
"""

import html as html_lib
import ipaddress
import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlencode, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

import dns_pin
import adult_registry
import adult_streams

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
HTTP_TIMEOUT = 15
MAX_BODY_BYTES = 3_000_000
MAX_QUERY_LEN = 120
MIN_QUERY_LEN = 2
MAX_PAGE = 40
MAX_PER_PAGE = 48
MAX_AGGREGATE_ITEMS = 96
CACHE_TTL_SECONDS = 600
CACHE_MAX_ENTRIES = 200
COOLDOWN_SECONDS = 120
FAILURES_BEFORE_COOLDOWN = 2

HTTP_SESSION = requests.Session()

_CACHE: "OrderedDict[str, Tuple[float, Dict[str, Any]]]" = OrderedDict()
_CACHE_LOCK = threading.Lock()
_STATE: Dict[str, Dict[str, Any]] = {}
_STATE_LOCK = threading.Lock()
_TURN: Dict[str, float] = {}
_TURN_LOCK = threading.Lock()

# Search adapters, keyed by registry id.  Each entry needs a ``site`` builder
# (URL with ``{query}``/``{page}``) and a parser that returns raw card dicts.
Adapter = Callable[[BeautifulSoup, Dict[str, Any]], List[Dict[str, Any]]]


# --------------------------------------------------------------------------- #
# Page parsers
# --------------------------------------------------------------------------- #


def _clean(value: Any, limit: int = 400) -> str:
    text = html_lib.unescape(str(value or ""))
    return " ".join(text.split())[:limit]


def _parse_clock(value: Any) -> int:
    match = re.search(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", str(value or ""))
    if not match:
        return 0
    parts = [int(part) for part in match.groups() if part is not None]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def _thumb(raw: Any) -> str:
    """Only public HTTPS images; relative paths are resolved by the caller."""
    text = html_lib.unescape(str(raw or "").strip())
    if text.startswith("//"):
        text = "https:" + text
    if not text.lower().startswith("https://") or len(text) > 2048:
        return ""
    try:
        parsed = urlparse(text)
    except ValueError:
        return ""
    if not parsed.hostname or parsed.username or parsed.password:
        return ""
    host = parsed.hostname.lower()
    if (
        host == "localhost"
        or host.endswith(".localhost")
        or host.endswith(".local")
        or _host_is_private(host)
    ):
        return ""
    return text.split("#", 1)[0]


def _split_performers(raw: Any) -> List[str]:
    parts = re.split(r"\s*(?:,|&|\band\b)\s*", _clean(raw, 300))
    rows: List[str] = []
    for part in parts:
        name = part.strip(" .")
        if name and name not in rows and len(name) <= 60:
            rows.append(name)
    return rows[:12]


def _parse_teamskeet(soup: BeautifulSoup, site: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for card in soup.select("a.vcard"):
        href = str(card.get("href") or "").strip()
        image = card.find("img")
        title = _clean(
            (card.select_one(".vcard-title").get_text(" ", strip=True)
             if card.select_one(".vcard-title") else "")
            or (image.get("alt") if image else "")
        )
        if not href or not title:
            continue
        rows.append(
            {
                "href": href,
                "title": title,
                "thumb": _thumb(image.get("src") if image else ""),
                "duration": _clean(
                    card.select_one(".vcard-duration").get_text(" ", strip=True)
                    if card.select_one(".vcard-duration") else ""
                ),
                "series": _clean(
                    card.select_one(".vcard-series").get_text(" ", strip=True)
                    if card.select_one(".vcard-series") else ""
                ),
                "performers": _split_performers(
                    card.select_one(".vcard-views").get_text(" ", strip=True)
                    if card.select_one(".vcard-views") else ""
                ),
                "date": "",
            }
        )
    return rows


_PRIVATE_TITLE_SUFFIX = re.compile(
    r"\s*(?:HD Videos &(?:amp;)?\s*Por?n?\s*Photos?)?"
    r"(?:\s*-\s*Private)?"
    r"(?:\s+Por?n?\s+Sex\s+Videos?)?\s*$",
    re.I,
)
_PRIVATE_TITLE_PREFIX = re.compile(r"^Private HD porn video:\s*", re.I)


def _parse_private(soup: BeautifulSoup, site: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    seen = set()
    for anchor in soup.select("a[href*='/scene/']"):
        href = str(anchor.get("href") or "").strip()
        if not href or href in seen:
            continue
        image = anchor.find("img")
        title = _clean(anchor.get("href") and anchor.get("title") or "")
        title = _PRIVATE_TITLE_PREFIX.sub("", title)
        title = _PRIVATE_TITLE_SUFFIX.sub("", title).strip()
        if not title and image:
            title = _PRIVATE_TITLE_PREFIX.sub("", _clean(image.get("alt")))
            title = _PRIVATE_TITLE_SUFFIX.sub("", title).strip()
        if not title:
            heading = anchor.parent.select_one(".desc-scene h3 a") if anchor.parent else None
            title = _clean(heading.get_text(" ", strip=True) if heading else "")
        if not title:
            continue
        seen.add(href)
        thumb = ""
        if image:
            thumb = _thumb(image.get("src"))
        if not thumb:
            source = anchor.select_one("picture source")
            if source:
                srcset = str(source.get("srcset") or "").strip()
                first = srcset.split(",")[0].strip()
                thumb = _thumb(first.split()[0] if first else "")
        card = anchor.parent.parent if anchor.parent else None
        performers: List[str] = []
        description = ""
        if card is not None:
            performers = [
                _clean(node.get_text(" ", strip=True), 60)
                for node in card.select(".scene-models a")
                if _clean(node.get_text(" ", strip=True), 60)
            ][:12]
            node = card.select_one(".description-result")
            description = _clean(node.get_text(" ", strip=True) if node else "", 600)
        rows.append(
            {
                "href": href,
                "title": title,
                "thumb": thumb,
                "duration": "",
                "series": "",
                "performers": performers,
                "date": "",
                "description": description,
            }
        )
    return rows


def _parse_cherrypimps(soup: BeautifulSoup, site: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    seen = set()
    for anchor in soup.select("a[href*='/trailers/'][title]"):
        href = str(anchor.get("href") or "").strip()
        title = _clean(anchor.get("title"))
        if not href or not title or href in seen:
            continue
        seen.add(href)
        card = anchor
        for _ in range(8):
            if card.parent is None:
                break
            card = card.parent
            has_thumb = bool(
                card.select_one("img.video_placeholder")
                or card.select_one("[data-videoposter]")
                or card.select_one("img")
            )
            if card.select_one(".item-date") and has_thumb:
                break
        thumb = ""
        duration = 0
        date = ""
        series = ""
        performers: List[str] = []
        if card is not None:
            image = card.select_one("img.video_placeholder") or card.select_one("img")
            thumb = _thumb(image.get("src") if image else "")
            if not thumb:
                holder = card.select_one("[data-videoposter]")
                if holder:
                    thumb = _thumb(holder.get("data-videoposter"))
            meta = card.select_one(".item-date")
            meta_text = _clean(meta.get_text(" ", strip=True) if meta else "", 120)
            duration = _parse_clock(meta_text)
            date_match = re.search(
                r"(January|February|March|April|May|June|July|August|September|"
                r"October|November|December)\s+\d{1,2},?\s+\d{4}",
                meta_text,
                re.I,
            )
            date = _clean(date_match.group(0) if date_match else "", 40)
            series = _clean(
                card.select_one(".item-sitename").get_text(" ", strip=True)
                if card.select_one(".item-sitename") else ""
            )
            performers = [
                _clean(node.get_text(" ", strip=True), 60)
                for node in card.select(".item-models a")
                if _clean(node.get_text(" ", strip=True), 60)
            ][:12]
        rows.append(
            {
                "href": href,
                "title": title,
                "thumb": thumb,
                "duration": str(duration),
                "series": series,
                "performers": performers,
                "date": date,
            }
        )
    return rows


_ADAPTERS: Dict[str, Adapter] = {
    "teamskeet": _parse_teamskeet,
    "private": _parse_private,
    "cherrypimps": _parse_cherrypimps,
}

# Sites whose search form also accepts a documented sort value.  Everything
# else is relevance-only; the payload says so instead of silently reordering.
_SORT_PARAMS: Dict[str, Dict[str, str]] = {
    "teamskeet": {"recent": "sort=recent", "popular": "sort=popular"},
}

_SITE_ORDER: Tuple[str, ...] = tuple(
    site["id"] for site in adult_registry.SITES if site["id"] in _ADAPTERS
)


def searchable_sites(content: str = "") -> Tuple[Dict[str, Any], ...]:
    keys = _SITE_ORDER
    if content:
        keys = tuple(
            key
            for key in keys
            if str(adult_registry.get_site(key).get("content")) == content
        )
    return tuple(adult_registry.get_site(key) for key in keys)


def _manual_sites(content: str = "") -> List[Dict[str, Any]]:
    """Registry sites in one content group without a public search adapter."""
    rows: List[Dict[str, Any]] = []
    for site in adult_registry.SITES:
        if content and site.get("content") != content:
            continue
        spec = site.get("search")
        if site.get("id") in _ADAPTERS and isinstance(spec, dict) and spec.get("url"):
            continue
        rows.append(site)
    return rows


def capability(site_id: str) -> Dict[str, Any]:
    """Search capability for one registry id, as shown on the site cards."""
    site = adult_registry.get_site(site_id)
    if not site:
        return {"search_ready": False, "manual_only": True, "search_note": ""}
    spec = site.get("search") if isinstance(site.get("search"), dict) else {}
    ready = site_id in _ADAPTERS and bool(spec.get("url"))
    domains = list(site.get("domains") or ())
    origin = f"https://www.{domains[0]}" if domains else ""
    return {
        "search_ready": ready,
        "manual_only": not ready,
        "site_url": origin,
        "search_note": (
            "Direct search on the site's official page."
            if ready
            else "This site does not expose public search results; open the "
                 "official site to search manually."
        ),
    }


# --------------------------------------------------------------------------- #
# Transport
# --------------------------------------------------------------------------- #


def _state(site_id: str) -> Dict[str, Any]:
    with _STATE_LOCK:
        return _STATE.setdefault(
            site_id, {"failures": 0, "until": 0.0, "code": "", "ms": 0}
        )


def _cooldown_remaining(site_id: str) -> int:
    with _STATE_LOCK:
        until = float(_STATE.get(site_id, {}).get("until") or 0.0)
    return max(0, int(round(until - time.monotonic())))


def _record_success(site_id: str, ms: int = 0) -> None:
    with _STATE_LOCK:
        row = _STATE.setdefault(
            site_id, {"failures": 0, "until": 0.0, "code": "", "ms": 0}
        )
        row.update({"failures": 0, "until": 0.0, "code": "", "ms": int(ms)})


def _record_failure(site_id: str, code: str, ms: int = 0) -> None:
    with _STATE_LOCK:
        row = _STATE.setdefault(
            site_id, {"failures": 0, "until": 0.0, "code": "", "ms": 0}
        )
        row["failures"] = int(row.get("failures") or 0) + 1
        row["code"] = str(code or "network")
        row["ms"] = int(ms)
        if row["failures"] >= FAILURES_BEFORE_COOLDOWN:
            row["until"] = time.monotonic() + COOLDOWN_SECONDS


def _wait_turn(site_id: str) -> None:
    """Space requests per site so one keyword cannot burst the same host."""
    key = site_id
    with _TURN_LOCK:
        now = time.monotonic()
        ready = float(_TURN.get(key) or 0.0)
        _TURN[key] = max(now, ready) + 1.0
    delay = max(0.0, ready - now)
    if delay:
        time.sleep(min(delay, 5.0))


def reset_state_for_tests() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()
    with _STATE_LOCK:
        _STATE.clear()
    with _TURN_LOCK:
        _TURN.clear()


def _is_login_wall(final_url: Any, text: str) -> bool:
    try:
        path = urlparse(str(final_url or "")).path.lower()
    except ValueError:
        path = ""
    if path.startswith(("/login", "/signin", "/sign-in", "/register", "/join", "/age-verification")):
        return True
    head = str(text or "")[:4000].lower()
    return any(
        marker in head
        for marker in ("<title>login", "<title>sign in", "<title>log in", "<title>register")
    )


def _read_body(response: Any) -> Tuple[Optional[str], bool]:
    chunks: List[bytes] = []
    size = 0
    iterator = getattr(response, "iter_content", None)
    if callable(iterator):
        for chunk in iterator(65536):
            if not chunk:
                continue
            size += len(chunk)
            if size > MAX_BODY_BYTES:
                return None, True
            chunks.append(chunk)
        raw = b"".join(chunks)
    else:
        raw = getattr(response, "content", b"") or b""
        if len(raw) > MAX_BODY_BYTES:
            return None, True
    encoding = getattr(response, "encoding", None) or "utf-8"
    try:
        return raw.decode(encoding, "replace"), False
    except LookupError:
        return raw.decode("utf-8", "replace"), False


def _host_allowed(site: Dict[str, Any], host: str) -> bool:
    host = str(host or "").rstrip(".").lower()
    if not host:
        return False
    for domain in site.get("domains") or ():
        domain = str(domain or "").strip().lower()
        if not domain:
            continue
        if host == domain or host.endswith("." + domain):
            return True
    return False


def _host_is_private(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return not address.is_global


def _fetch(url: str, site: Dict[str, Any]) -> Dict[str, Any]:
    """GET one site page and classify failures into stable codes."""
    site_id = str(site.get("id") or "")
    _wait_turn(site_id)
    try:
        # Self-healing fetch: plain request first, DoH-pinned retry only when
        # the local resolver returns a sinkhole (TLS failure / connect timeout).
        response = dns_pin.fetch_response(
            url,
            session=HTTP_SESSION,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml;q=0.9",
                "Accept-Language": "en-US,en;q=0.9",
            },
            timeout=HTTP_TIMEOUT,
            stream=True,
            max_bytes=MAX_BODY_BYTES,
        )
    except requests.exceptions.SSLError:
        return {"ok": False, "code": "ssl_error"}
    except requests.exceptions.Timeout:
        return {"ok": False, "code": "timeout"}
    except requests.exceptions.RequestException:
        return {"ok": False, "code": "network"}
    except Exception:
        return {"ok": False, "code": "network"}

    try:
        status = int(getattr(response, "status_code", 0) or 0)
        final_url = str(getattr(response, "url", "") or url)
        try:
            final_host = str(urlparse(final_url).hostname or "").rstrip(".").lower()
        except ValueError:
            final_host = ""
        if not final_host or not _host_allowed(site, final_host) or _host_is_private(final_host):
            return {"ok": False, "code": "redirect", "status": status}
        text, truncated = _read_body(response)
        if truncated or text is None:
            return {"ok": False, "code": "too_large"}
        lowered = text[:4000].lower()
        if status == 403 or "just a moment" in lowered or "cf-mitigated" in lowered:
            return {"ok": False, "code": "blocked"}
        if status == 429:
            return {"ok": False, "code": "rate_limited"}
        if status != 200:
            return {"ok": False, "code": "http_error", "status": status}
        if _is_login_wall(final_url, text):
            return {"ok": False, "code": "blocked"}
        return {"ok": True, "text": text}
    finally:
        try:
            response.close()
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# URL building and item normalisation
# --------------------------------------------------------------------------- #


def _clean_query(raw: Any) -> str:
    text = " ".join(str(raw or "").split())
    return text[:MAX_QUERY_LEN]


def _normalise_page(raw: Any, default: int = 1) -> int:
    try:
        page = int(raw)
    except (TypeError, ValueError):
        page = default
    return max(1, min(MAX_PAGE, page))


def _page_url(site: Dict[str, Any], query: str, page: int) -> Optional[str]:
    spec = site.get("search") if isinstance(site.get("search"), dict) else None
    if not spec:
        return None
    template = str(spec.get("url") or "").strip()
    if query:
        if not template or "{query}" not in template:
            return None
        url = template.replace("{query}", requests.utils.quote(query, safe=""))
        if page > 1:
            if spec.get("page_param"):
                url += f"&{spec['page_param']}={page}"
            elif "{page}" in url:
                url = url.replace("{page}", str(page))
            else:
                return None
    else:
        browse = str(spec.get("browse") or "").strip()
        if not browse:
            return None
        url = browse
        if page > 1 and spec.get("page_param"):
            url += f"&{spec['page_param']}={page}"
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if parsed.scheme != "https" or not parsed.hostname:
        return None
    return url


def _sort_query(site_id: str, order: str) -> str:
    mapping = _SORT_PARAMS.get(site_id) or {}
    return mapping.get(order, "")


def _slug(site_id: str, page_url: str) -> str:
    """Stable provider id from the public path (last non-file segment)."""
    try:
        path = urlparse(page_url).path.strip("/")
    except ValueError:
        path = ""
    if not path:
        return ""
    parts = [part for part in path.split("/") if part]
    tail = parts[-1] if parts else ""
    if not tail or re.fullmatch(r"(?i)index\.(?:html?|php)", tail):
        tail = parts[-2] if len(parts) > 1 else ""
    tail = re.sub(r"\.(?:html?|php|aspx?)$", "", tail, flags=re.I)
    return re.sub(r"[^A-Za-z0-9._-]", "", tail)[:80]


_WEB_DL_BY_SITE: Dict[str, str] = {}

# Every normalized card is remembered so the detail modal can rebuild the same
# item server-side from (site, page_url) instead of trusting client JSON.
_ITEM_CACHE: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
_ITEM_LOCK = threading.Lock()
ITEM_CACHE_MAX = 2000


def _remember_item(site_id: str, page_url: str, item: Dict[str, Any]) -> None:
    key = f"{site_id}|{page_url}"
    with _ITEM_LOCK:
        _ITEM_CACHE[key] = item
        _ITEM_CACHE.move_to_end(key)
        while len(_ITEM_CACHE) > ITEM_CACHE_MAX:
            _ITEM_CACHE.popitem(last=False)


def cached_item(site_id: Any, page_url: Any) -> Optional[Dict[str, Any]]:
    """Return the card built by a recent search, or ``None``."""
    site = adult_registry.get_site(site_id)
    if not site:
        return None
    url = _safe_page(site, page_url)
    if not url:
        return None
    with _ITEM_LOCK:
        item = _ITEM_CACHE.get(f"{site['id']}|{url}")
        return dict(item) if item else None


def related(site_id: Any, page_url: Any, limit: Any = 8) -> Dict[str, Any]:
    """Other cards the same site returned recently (no extra upstream call)."""
    site = adult_registry.get_site(site_id)
    if not site:
        raise SiteSearchError("Unknown site.")
    url = _safe_page(site, page_url)
    try:
        wanted = max(1, min(24, int(limit)))
    except (TypeError, ValueError):
        wanted = 8
    prefix = f"{site['id']}|"
    rows: List[Dict[str, Any]] = []
    seen = set()
    with _ITEM_LOCK:
        snapshot = list(_ITEM_CACHE.items())
    for key, item in reversed(snapshot):
        if not key.startswith(prefix):
            continue
        item_url = str(item.get("page_url") or "")
        if not item_url or item_url == url or item_url in seen:
            continue
        seen.add(item_url)
        rows.append(dict(item))
        if len(rows) >= wanted:
            break
    return {
        "ok": True,
        "items": rows,
        "site": {"id": site["id"], "label": site["label"]},
        "note": (
            "Related videos come from the same site's search results in this "
            "session; no extra requests are made to other services."
        ),
    }


def _item(site: Dict[str, Any], raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    href = str(raw.get("href") or "").strip()
    if not href:
        return None
    page_url = urljoin(f"https://www.{site['domains'][0]}/", href).split("#", 1)[0]
    try:
        parsed = urlparse(page_url)
    except ValueError:
        return None
    if parsed.scheme != "https" or not _host_allowed(site, parsed.hostname or ""):
        return None
    title = _clean(raw.get("title"))
    if not title:
        return None
    provider_id = _slug(site["id"], page_url)
    if not provider_id:
        return None
    series = _clean(raw.get("series"), 120)
    tags: List[str] = []
    if series:
        tags.append(series)
    for performer in raw.get("performers") or ():
        name = _clean(performer, 60)
        if name and name not in tags:
            tags.append(name)
    webdl = _WEB_DL_BY_SITE.get(site["id"], "unknown")
    duration = raw.get("duration")
    if isinstance(duration, bool):
        duration_sec = 0
    elif isinstance(duration, int):
        duration_sec = max(0, duration)
    elif isinstance(duration, str) and duration.strip().isdigit():
        duration_sec = int(duration.strip())
    else:
        duration_sec = _parse_clock(duration)
    item = {
        "id": f"{site['id']}:{provider_id}",
        "provider": site["id"],
        "provider_id": provider_id,
        "page_url": page_url,
        "url": page_url,
        "title": title,
        "poster_url": _thumb(raw.get("thumb")),
        "thumb": _thumb(raw.get("thumb")),
        "description": _clean(raw.get("description"), 600),
        "duration_sec": duration_sec,
        "performers": list(raw.get("performers") or ())[:12],
        "tags": tags[:12],
        "date": _clean(raw.get("date"), 40),
        "site": site["label"],
        "network": str(site.get("network") or site["label"]),
        "site_label": site["label"],
        "external_id": "",
        "content": site["content"],
        "metadata_endpoint": "jav" if site["content"] == "jav" else "scenes",
        "rating": 0.0,
        "views": 0,
        "source_kind": "registry_site",
        "webdl": webdl,
        "webdl_supported": webdl == "ok",
        "webdl_note": (
            "The official page can be sent to TorBox WebDL."
            if webdl == "ok"
            else "WebDL support for this site is not verified yet; full downloads "
                 "depend on TorBox sources."
        ),
    }
    _remember_item(site["id"], page_url, item)
    return item


# --------------------------------------------------------------------------- #
# Fetching and caching
# --------------------------------------------------------------------------- #


def _cache_get(key: str) -> Optional[Dict[str, Any]]:
    now = time.monotonic()
    with _CACHE_LOCK:
        entry = _CACHE.get(key)
        if not entry:
            return None
        stored_at, payload = entry
        if now - stored_at > CACHE_TTL_SECONDS:
            _CACHE.pop(key, None)
            return None
        _CACHE.move_to_end(key)
    return payload


def _cache_set(key: str, payload: Dict[str, Any]) -> None:
    with _CACHE_LOCK:
        _CACHE[key] = (time.monotonic(), payload)
        _CACHE.move_to_end(key)
        while len(_CACHE) > CACHE_MAX_ENTRIES:
            _CACHE.popitem(last=False)


def _site_result(
    site: Dict[str, Any], query: str, page: int, order: str
) -> Dict[str, Any]:
    site_id = str(site.get("id") or "")
    cache_key = f"{site_id}|{query.casefold()}|{page}|{order}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return {**cached, "cached": True, "ms": 0}

    remaining = _cooldown_remaining(site_id)
    if remaining:
        return {"error": "cooldown", "cooldown": remaining, "ms": 0}

    url = _page_url(site, query, page)
    if not url:
        return {"error": "manual_only", "ms": 0}
    extra = _sort_query(site_id, order)
    if extra and query:
        url += "&" + extra

    started = time.monotonic()
    fetched = _fetch(url, site)
    elapsed = int((time.monotonic() - started) * 1000)
    if not fetched.get("ok"):
        code = str(fetched.get("code") or "network")
        _record_failure(site_id, code, elapsed)
        return {"error": code, "status": fetched.get("status", 0), "ms": elapsed}

    parser = _ADAPTERS.get(site_id)
    if parser is None:
        _record_failure(site_id, "manual_only", elapsed)
        return {"error": "manual_only", "ms": elapsed}

    try:
        soup = BeautifulSoup(fetched.get("text") or "", "html.parser")
        raw_rows = parser(soup, site)
    except Exception:
        _record_failure(site_id, "parse_error", elapsed)
        return {"error": "parse_error", "ms": elapsed}

    items: List[Dict[str, Any]] = []
    seen = set()
    dropped = 0
    for raw in raw_rows:
        item = _item(site, raw)
        if not item:
            dropped += 1
            continue
        key = item["page_url"]
        if key in seen:
            continue
        seen.add(key)
        items.append(item)

    _record_success(site_id, elapsed)
    result = {
        "items": items,
        "has_more": len(items) >= 24 or bool(soup.select_one("a[href*='page=2']")),
        "dropped": dropped,
        "order_applied": bool(extra),
        "ms": elapsed,
    }
    _cache_set(cache_key, result)
    return {**result, "cached": False}


def _gather(
    sites: Iterable[Dict[str, Any]], query: str, page: int, order: str
) -> Dict[str, Dict[str, Any]]:
    rows = list(sites)
    if not rows:
        return {}
    results: Dict[str, Dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=min(3, len(rows))) as pool:
        futures = {
            pool.submit(_site_result, site, query, page, order): site for site in rows
        }
        for future, site in futures.items():
            site_id = str(site.get("id"))
            try:
                results[site_id] = future.result()
            except Exception:
                results[site_id] = {"error": "parse_error", "ms": 0}
    return results


def _interleave(results: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    lists = [result.get("items") or [] for result in results.values()]
    merged: List[Dict[str, Any]] = []
    seen = set()
    index = 0
    while len(merged) < MAX_AGGREGATE_ITEMS and any(index < len(items) for items in lists):
        for items in lists:
            if index >= len(items) or len(merged) >= MAX_AGGREGATE_ITEMS:
                continue
            item = items[index]
            key = (item.get("provider"), item.get("provider_id"))
            if key in seen:
                continue
            seen.add(key)
            merged.append(item)
        index += 1
    return merged


_ERROR_MESSAGES = {
    "blocked": "{label} rejected automated requests (Cloudflare/login).",
    "cooldown": "{label} is paused for {seconds} seconds after several failures.",
    "http_error": "{label} returned an invalid HTTP response.",
    "network": "{label} could not be reached.",
    "parse_error": "{label} changed its page structure so results could not be read.",
    "rate_limited": "{label} is rate-limiting requests. Try again in a few minutes.",
    "redirect": "{label} redirected to a domain outside the official site.",
    "ssl_error": "{label} failed on the HTTPS connection.",
    "timeout": "{label} did not respond in time.",
    "too_large": "{label} sent a page too large to analyze.",
    "manual_only": "{label} does not provide publicly readable search.",
}


def _message(code: str, label: str, **extra: Any) -> str:
    template = _ERROR_MESSAGES.get(code, "{label} failed to load.")
    return template.format(label=label, **extra)


def _report(
    results: Dict[str, Dict[str, Any]],
    manual_sites: Iterable[Dict[str, Any]] = (),
) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]], List[Dict[str, Any]]]:
    report: List[Dict[str, Any]] = []
    warnings: List[Dict[str, str]] = []
    manual: List[Dict[str, Any]] = []
    for site_id, result in results.items():
        site = adult_registry.get_site(site_id) or {}
        label = str(site.get("label") or site_id)
        error = str(result.get("error") or "")
        if error:
            warnings.append(
                {
                    "provider": site_id,
                    "code": error,
                    "message": _message(
                        error,
                        label,
                        seconds=result.get("cooldown", 0),
                        status=result.get("status", 0),
                    ),
                }
            )
            report.append(
                {
                    "id": site_id,
                    "label": label,
                    "status": error,
                    "count": 0,
                    "ms": result.get("ms", 0),
                    "cached": bool(result.get("cached")),
                }
            )
            continue
        if result.get("dropped"):
            dropped = int(result["dropped"])
            warnings.append(
                {
                    "provider": site_id,
                    "code": "dropped_invalid",
                    "message": f"{dropped} card{'' if dropped == 1 else 's'} from {label} had no valid title/URL.",
                }
            )
        report.append(
            {
                "id": site_id,
                "label": label,
                "status": "ok",
                "count": len(result.get("items") or []),
                "ms": result.get("ms", 0),
                "cached": bool(result.get("cached")),
                "order_applied": bool(result.get("order_applied")),
            }
        )
    for site in manual_sites:
        site_id = str(site.get("id") or "")
        label = str(site.get("label") or site_id)
        cap = capability(site_id)
        manual.append(
            {
                "id": site_id,
                "label": label,
                "site_url": cap.get("site_url", ""),
                "note": cap.get("search_note", ""),
            }
        )
        report.append(
            {
                "id": site_id,
                "label": label,
                "status": "manual_only",
                "count": 0,
                "ms": 0,
                "cached": False,
            }
        )
    return report, warnings, manual


def _payload(
    query: str,
    page: int,
    results: Dict[str, Dict[str, Any]],
    order: str,
    manual_sites: Iterable[Dict[str, Any]] = (),
) -> Dict[str, Any]:
    items = _interleave(results)
    report, warnings, manual = _report(results, manual_sites)
    applied = any(bool(result.get("order_applied")) for result in results.values())
    return {
        "ok": True,
        "items": items,
        "page": page,
        "query": query,
        "order": order,
        "order_applied": applied,
        "has_more": any(bool(result.get("has_more")) for result in results.values()),
        "sites": report,
        "warnings": warnings,
        "manual_sites": manual,
        "metadata_source": "website",
        "note": (
            "Search results are read from registry sites' official pages. Card "
            "metadata is taken from the release page when opened; ThePornDB is "
            "not used here."
        ),
    }


def search(
    query: Any = "",
    site_id: Any = "",
    site_ids: Any = None,
    content: Any = "all",
    page: Any = 1,
    per_page: Any = MAX_PER_PAGE,
    order: Any = "relevance",
) -> Dict[str, Any]:
    """Search one registry site, or every search-ready site in a content group."""
    clean_query = _clean_query(query)
    selected = str(content or "all").strip().lower() or "all"
    if selected not in {*adult_registry.CONTENT_LABELS, "all"}:
        raise SiteSearchError("Unknown content type.", 400)
    if len(clean_query) == 1:
        raise SiteSearchError("Enter a keyword with at least 2 characters.", 400)

    page_number = _normalise_page(page)
    order_key = str(order or "relevance").strip().lower() or "relevance"
    if order_key not in {"relevance", "recent", "popular"}:
        order_key = "relevance"
    try:
        limit = max(1, min(MAX_PER_PAGE, int(per_page)))
    except (TypeError, ValueError):
        limit = MAX_PER_PAGE

    raw_site_ids = site_ids if site_ids is not None else site_id
    if isinstance(raw_site_ids, str):
        requested_site_keys = [
            part.strip().lower() for part in raw_site_ids.split(",") if part.strip()
        ]
    elif isinstance(raw_site_ids, (list, tuple, set)):
        requested_site_keys = [
            str(part).strip().lower() for part in raw_site_ids if str(part).strip()
        ]
    else:
        requested_site_keys = []
    # Preserve order while preventing duplicate provider calls.
    requested_site_keys = list(dict.fromkeys(requested_site_keys))
    site_key = requested_site_keys[0] if requested_site_keys else ""
    if len(requested_site_keys) > 1:
        sites = []
        for requested in requested_site_keys:
            site = adult_registry.get_site(requested)
            if not site:
                raise SiteSearchError("Unknown site.")
            if selected != "all" and site["content"] != selected:
                raise SiteSearchError("This site is not part of the selected content type.")
            sites.append(site)
        if not clean_query:
            raise SiteSearchError("Select several sites only after entering a keyword.")
        results = _gather(tuple(sites), clean_query, page_number, order_key)
        payload = _payload(clean_query, page_number, results, order_key)
        payload["items"] = payload["items"][:limit]
        payload["selected_sites"] = requested_site_keys
        return payload
    if site_key:
        site = adult_registry.get_site(site_key)
        if not site:
            raise SiteSearchError("Unknown site.")
        if selected != "all" and site["content"] != selected:
            raise SiteSearchError("This site is not part of the selected content type.")
        if site_key not in _ADAPTERS or not isinstance(site.get("search"), dict):
            cap = capability(site_key)
            return {
                "ok": True,
                "items": [],
                "page": page_number,
                "query": clean_query,
                "order": order_key,
                "order_applied": False,
                "has_more": False,
                "sites": [],
                "warnings": [],
                "manual_sites": [
                    {
                        "id": site_key,
                        "label": site["label"],
                        "site_url": cap.get("site_url", ""),
                        "note": cap.get("search_note", ""),
                    }
                ],
                "metadata_source": "website",
                "message": cap.get("search_note", ""),
            }
        if not clean_query:
            site_has_browse = bool(
                isinstance(site.get("search"), dict) and site["search"].get("browse")
            )
            if not site_has_browse:
                raise SiteSearchError(
                    "This site needs a keyword. Enter at least 2 characters."
                )
            if page_number < 1:
                raise SiteSearchError("Invalid page.")
        results = _gather((site,), clean_query, page_number, order_key)
        payload = _payload(clean_query, page_number, results, order_key)
        payload["items"] = payload["items"][:limit]
        payload["site"] = {
            "id": site["id"],
            "label": site["label"],
            "content": site["content"],
            "domains": list(site.get("domains") or ()),
        }
        return payload

    if not clean_query:
        raise SiteSearchError("Enter a keyword with at least 2 characters.")

    sites = list(searchable_sites("" if selected == "all" else selected))
    if not sites:
        if selected == "all":
            raise SiteSearchError(
                "No site with public search is available for this content type yet.", 503
            )
        manual = _manual_sites(selected)
        return {
            "ok": True,
            "items": [],
            "page": page_number,
            "query": clean_query,
            "order": order_key,
            "order_applied": False,
            "has_more": False,
            "sites": [],
            "warnings": [],
            "manual_sites": [
                {
                    "id": str(site.get("id") or ""),
                    "label": str(site.get("label") or site.get("id") or ""),
                    "site_url": capability(str(site.get("id") or "")).get("site_url", ""),
                    "note": capability(str(site.get("id") or "")).get("search_note", ""),
                }
                for site in manual
            ],
            "metadata_source": "website",
            "message": (
                "Sites in this group do not expose public search results; open "
                "the official site to search manually."
            ),
        }
    results = _gather(sites, clean_query, page_number, order_key)
    payload = _payload(clean_query, page_number, results, order_key)
    payload["items"] = payload["items"][:limit]
    return payload


# --------------------------------------------------------------------------- #
# Card detail (metadata read from the provider's own release page)
# --------------------------------------------------------------------------- #

_DETAIL_CACHE: "OrderedDict[str, Tuple[float, Dict[str, Any]]]" = OrderedDict()
_DETAIL_LOCK = threading.Lock()


def _detail_cache_get(key: str) -> Optional[Dict[str, Any]]:
    now = time.monotonic()
    with _DETAIL_LOCK:
        entry = _DETAIL_CACHE.get(key)
        if not entry:
            return None
        stored_at, payload = entry
        if now - stored_at > CACHE_TTL_SECONDS:
            _DETAIL_CACHE.pop(key, None)
            return None
        _DETAIL_CACHE.move_to_end(key)
    return payload


def _detail_cache_set(key: str, payload: Dict[str, Any]) -> None:
    with _DETAIL_LOCK:
        _DETAIL_CACHE[key] = (time.monotonic(), payload)
        _DETAIL_CACHE.move_to_end(key)
        while len(_DETAIL_CACHE) > CACHE_MAX_ENTRIES:
            _DETAIL_CACHE.popitem(last=False)


def _safe_page(site: Dict[str, Any], raw_url: Any) -> str:
    text = str(raw_url or "").strip()
    if not text or len(text) > 2048:
        return ""
    try:
        parsed = urlparse(text)
    except ValueError:
        return ""
    if parsed.scheme != "https" or not parsed.hostname:
        return ""
    if parsed.username or parsed.password or parsed.port not in (None, 443):
        return ""
    host = parsed.hostname.rstrip(".").lower()
    if not _host_allowed(site, host) or _host_is_private(host):
        return ""
    return text.split("#", 1)[0]


_DETAIL_TITLE_SEPARATOR = " | "


def _detail_title(raw: Any) -> str:
    """Undo the site's own title boilerplate on a release page."""
    text = _clean(raw, 300).strip().strip("|").strip()
    if _DETAIL_TITLE_SEPARATOR in text:
        head = text.split(_DETAIL_TITLE_SEPARATOR, 1)[0].strip()
        if len(head) >= 6:
            text = head
    text = _PRIVATE_TITLE_PREFIX.sub("", text).strip()
    if text.lower().endswith(" porn"):
        text = text[:-5].strip()
    return _PRIVATE_TITLE_SUFFIX.sub("", text).strip() or _clean(raw, 300)


def detail(site_id: Any, page_url: Any, force: bool = False) -> Dict[str, Any]:
    """Cover, synopsis and duration published by the release page itself."""
    site = adult_registry.get_site(site_id)
    if not site:
        raise SiteSearchError("Unknown site.")
    url = _safe_page(site, page_url)
    if not url:
        raise SiteSearchError(
            "The page URL does not belong to this site.", 400
        )
    cache_key = f"{site['id']}|{url}"
    cached = None if force else _detail_cache_get(cache_key)
    if cached is not None:
        return {**cached, "cached": True}

    fetched = _fetch(url, site)
    if not fetched.get("ok"):
        code = str(fetched.get("code") or "network")
        raise SiteSearchError(
            _message(code, str(site.get("label") or site["id"])), 502
        )
    try:
        meta = adult_streams.page_metadata(fetched.get("text"))
    except Exception:
        meta = {}
    # The search card already carries what the teaser grid published: duration,
    # performers and the site label.  Keep those when the release page itself
    # is sparse, so the detail panel never looks emptier than the card.
    card = cached_item(site["id"], url) or {}
    payload = {
        "ok": True,
        "provider": site["id"],
        "page_url": url,
        "title": _detail_title(meta.get("title")) or _clean(card.get("title"), 300),
        "description": _clean(meta.get("description"), 600)
        or _clean(card.get("description"), 600),
        "poster_url": _thumb(meta.get("poster")) or _clean(card.get("poster_url"), 600),
        "duration_sec": int(meta.get("duration_sec") or 0)
        or int(card.get("duration_sec") or 0),
        "site": _clean(card.get("site"), 120) or str(site.get("label") or ""),
        "date": _clean(card.get("date"), 80),
        "performers": list(card.get("performers") or []),
        "tags": list(card.get("tags") or []),
        "webdl_supported": card.get("webdl_supported"),
        "metadata_source": "website",
    }
    _detail_cache_set(cache_key, payload)
    return {**payload, "cached": False}


class SiteSearchError(Exception):
    """A safe, user-facing site-search failure with an HTTP status."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = int(status)
