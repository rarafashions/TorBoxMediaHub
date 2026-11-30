"""Search public NZB indexers for the English Adult Discovery view."""
from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Dict, List, Tuple
from urllib.parse import quote_plus, urlparse

import requests
from bs4 import BeautifulSoup


HTTP = requests.Session()
HTTP.headers.update({
    "User-Agent": "TorBoxMediaHub/1.3 (NZB search)",
    "Accept": "application/rss+xml, application/xml, text/xml, text/html;q=0.9, */*;q=0.8",
})
TIMEOUT = (5, 12)
MAX_BODY_BYTES = 12 * 1024 * 1024
MAX_RESULTS_PER_INDEXER = 30
_LOCK = threading.Lock()
_CACHE: Dict[Tuple[str, str], Tuple[float, Dict[str, Any]]] = {}
_CACHE_TTL = 180

_INDEXER_HOSTS = {
    "nzbindex": {"nzbindex.com", "www.nzbindex.com"},
    "binsearch": {"binsearch.info", "www.binsearch.info"},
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
            raise ValueError("Respons indexer terlalu besar.")
        chunks.append(chunk)
    return b"".join(chunks)


def _nzbindex_search(query: str, sort: str) -> Dict[str, Any]:
    site_sort = "sizedesc" if sort == "size" else "agedesc"
    url = f"https://nzbindex.com/search/rss/?q={quote_plus(query)}&hidespam=1&sort={site_sort}&complete=1&max={MAX_RESULTS_PER_INDEXER}"
    response = HTTP.get(url, timeout=TIMEOUT, stream=True)
    try:
        if response.status_code != 200:
            raise RuntimeError(f"HTTP {response.status_code}")
        soup = BeautifulSoup(_read_response(response), "xml")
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


_SEARCHERS = {"nzbindex": _nzbindex_search, "binsearch": _binsearch_search}


def search(query: Any, sort: Any = "newest") -> Dict[str, Any]:
    cleaned = " ".join(str(query or "").split())[:160]
    if len(cleaned) < 2:
        raise ValueError("Masukkan kata kunci minimal 2 karakter untuk mencari NZB.")
    order = "size" if str(sort or "").strip().lower() == "size" else "newest"
    key = (cleaned.casefold(), order)
    now = time.monotonic()
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and now - cached[0] < _CACHE_TTL:
            return dict(cached[1])

    states = {name: {"id": name, "label": label, "status": "pending", "count": 0}
              for name, label in (("nzbindex", "NZBIndex"), ("binsearch", "Binsearch"))}
    results: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {pool.submit(searcher, cleaned, order): name for name, searcher in _SEARCHERS.items()}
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


def download_nzb(indexer: Any, item_id: Any) -> Tuple[str, bytes]:
    """Download an NZB only from the two indexers returned by ``search``."""
    source = str(indexer or "").strip().lower()
    ref = str(item_id or "").strip()
    if source not in _INDEXER_HOSTS or not ref or len(ref) > 2048:
        raise ValueError("Referensi NZB tidak valid.")
    if source == "nzbindex":
        parsed = urlparse(ref)
        if parsed.scheme != "https" or parsed.hostname not in _INDEXER_HOSTS[source] or not parsed.path.startswith("/download/"):
            raise ValueError("Tautan NZBIndex tidak valid.")
        url = ref
        filename = parsed.path.rsplit("/", 1)[-1] or "download.nzb"
    else:
        if not re.fullmatch(r"[A-Za-z0-9._~:-]{1,200}", ref):
            raise ValueError("ID NZB Binsearch tidak valid.")
        url = f"https://binsearch.info/nzb?{ref}=on"
        filename = f"{ref[:120]}.nzb"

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
                    raise ValueError("Redirect NZB keluar dari domain indexer yang diizinkan.")
                continue
            if response.status_code != 200:
                raise RuntimeError(f"Indexer mengembalikan HTTP {response.status_code}.")
            body = _read_response(response)
            if not re.search(rb"<nzb(?:\s|>)", body[:4096], re.I):
                raise ValueError("Indexer tidak mengembalikan file NZB yang valid.")
            return filename, body
        finally:
            response.close()
    raise RuntimeError("Terlalu banyak redirect saat mengambil NZB.")
