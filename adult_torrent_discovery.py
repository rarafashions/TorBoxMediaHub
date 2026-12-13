"""Search public torrent indexes for English Adult Discovery titles."""
from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus

import requests


HTTP = requests.Session()
HTTP.headers.update({"User-Agent": "TorBoxMediaHub/1.3 (torrent search)", "Accept": "application/json, application/rss+xml, application/xml;q=0.9, */*;q=0.8"})
TIMEOUT = (5, 12)
_LOCK = threading.Lock()
_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_TTL = 180
_HASH = re.compile(r"^(?:[a-fA-F0-9]{40}|[A-Z2-7]{32})$")
_TRACKERS = (
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
)


def _integer(value: Any) -> Optional[int]:
    try:
        if value is None or isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            return max(0, int(value))
        raw = str(value).strip().replace(",", "")
        match = re.fullmatch(r"([\d.]+)\s*(bytes?|[kmgt]i?b)?", raw, re.I)
        if not match:
            return None
        amount = float(match.group(1))
        unit = (match.group(2) or "").lower()
        power = {"": 0, "b": 0, "byte": 0, "bytes": 0,
                 "kb": 1, "kib": 1, "mb": 2, "mib": 2,
                 "gb": 3, "gib": 3, "tb": 4, "tib": 4}.get(unit)
        return max(0, int(amount * (1024 ** power))) if power is not None else None
    except (TypeError, ValueError, OverflowError):
        return None


def _magnet(info_hash: str, title: str) -> str:
    trackers = "".join(f"&tr={quote_plus(tracker)}" for tracker in _TRACKERS)
    return f"magnet:?xt=urn:btih:{info_hash}&dn={quote_plus(title)}{trackers}"


def _row(source: str, title: Any, info_hash: Any, seeds: Any, leechers: Any,
         size: Any = None, url: str = "") -> Optional[Dict[str, Any]]:
    ih = str(info_hash or "").strip()
    if not _HASH.fullmatch(ih):
        return None
    clean_title = " ".join(str(title or "").split())[:400]
    if not clean_title:
        return None
    seed_count, leech_count = _integer(seeds), _integer(leechers)
    peer_count = seed_count + leech_count if seed_count is not None and leech_count is not None else None
    return {
        "kind": "torrent", "hash": ih.lower(), "title": clean_title,
        "magnet": _magnet(ih, clean_title), "source": source,
        "seeders": seed_count, "leechers": leech_count, "peers": peer_count,
        "size_bytes": _integer(size), "url": str(url or "")[:1000],
        "health_ratio": round(seed_count / max(1, leech_count), 2) if seed_count is not None and leech_count is not None else None,
    }


def _solidtorrents(query: str) -> Dict[str, Any]:
    response = HTTP.get("https://solidtorrents.eu/api/v1/search", params={"q": query, "category": 10, "sort": "seeders", "order": "desc", "limit": 30}, timeout=TIMEOUT)
    if response.status_code != 200:
        raise RuntimeError(f"HTTP {response.status_code}")
    payload = response.json()
    results = payload.get("results") or []
    items = []
    for entry in results:
        item = _row("SolidTorrents", entry.get("title"), entry.get("infohash") or entry.get("infoHash"), entry.get("seeders"), entry.get("leechers"), entry.get("size"), "https://solidtorrents.eu/")
        if item:
            items.append(item)
    return {"items": items, "status": "ok"}


def _apibay(query: str) -> Dict[str, Any]:
    response = HTTP.get("https://apibay.org/q.php", params={"q": query, "cat": "500"}, timeout=TIMEOUT)
    if response.status_code != 200:
        raise RuntimeError(f"HTTP {response.status_code}")
    rows = response.json()
    items = []
    if isinstance(rows, list):
        for entry in rows[:40]:
            item = _row("APIBay", entry.get("name"), entry.get("info_hash"), entry.get("seeders"), entry.get("leechers"), entry.get("size"), "https://apibay.org/")
            if item:
                items.append(item)
    return {"items": items, "status": "ok"}


def _nyaa(query: str) -> Dict[str, Any]:
    response = HTTP.get("https://sukebei.nyaa.net/", params={"page": "rss", "q": query, "c": "2_2", "f": "0"}, timeout=TIMEOUT)
    if response.status_code != 200:
        raise RuntimeError(f"HTTP {response.status_code}")
    from feed_parser import parse_feed

    soup = parse_feed(response.content)
    items = []
    for entry in soup.find_all("item")[:40]:
        title = entry.title.get_text(" ", strip=True) if entry.title else ""
        hash_tag = entry.find(lambda tag: tag.name and tag.name.lower().endswith("infohash"))
        ih = hash_tag.get_text(strip=True) if hash_tag else ""
        seeds_tag = entry.find(lambda tag: tag.name and tag.name.lower().endswith("seeders"))
        leech_tag = entry.find(lambda tag: tag.name and tag.name.lower().endswith("leechers"))
        size_tag = entry.find(lambda tag: tag.name and tag.name.lower().endswith("size"))
        enclosure = entry.find("enclosure")
        size = size_tag.get_text(strip=True) if size_tag else None
        if size is None and enclosure:
            size = enclosure.get("length")
        item = _row("Sukebei", title, ih, seeds_tag.get_text(strip=True) if seeds_tag else None, leech_tag.get_text(strip=True) if leech_tag else None, size, "https://sukebei.nyaa.net/")
        if item:
            items.append(item)
    return {"items": items, "status": "ok"}


def _knaben(query: str) -> Dict[str, Any]:
    import discovery_indexers as disc_idx
    items = disc_idx.search_knaben_torrents(query, category="english_adult", limit=30)
    return {"items": items, "status": "ok"}


def _x1337(query: str) -> Dict[str, Any]:
    import discovery_indexers as disc_idx
    items = disc_idx.search_1337x_torrents(query, limit=20)
    return {"items": items, "status": "ok"}


def _btdigg(query: str) -> Dict[str, Any]:
    import discovery_indexers as disc_idx
    items = disc_idx.search_btdigg_torrents(query, limit=20)
    return {"items": items, "status": "ok"}


def _torrentscsv(query: str) -> Dict[str, Any]:
    import discovery_indexers as disc_idx
    items = disc_idx.search_torrentscsv_torrents(query, limit=20)
    return {"items": items, "status": "ok"}


_SEARCHERS = {
    "SolidTorrents": _solidtorrents,
    "APIBay": _apibay,
    "Sukebei": _nyaa,
    "Knaben": _knaben,
    "1337x": _x1337,
    "BTDigg": _btdigg,
    "TorrentsCSV": _torrentscsv,
}


def _configured_searchers() -> Dict[str, Any]:
    """Torrent searchers for Prowlarr/Jackett configured in Settings.

    Prowlarr and Jackett (Newznab/Torznab) index dozens of adult trackers behind
    one credential, so they are only queried when both URL and key are present.
    """
    try:
        import database_manager as db
        from discovery_support import normalize_indexer_base_url
    except Exception:
        return {}
    try:
        settings = db.get_settings() or {}
    except Exception:
        return {}
    out: Dict[str, Any] = {}
    for source, label in (("prowlarr", "Prowlarr"), ("newznab", "Newznab")):
        base, _err = normalize_indexer_base_url(settings.get(f"{source}_url") or "")
        api_key = str(settings.get(f"{source}_api_key") or "").strip()
        if not base or not api_key:
            continue

        def _configured(
            query: str,
            source: str = source,
            base: str = base,
            api_key: str = api_key,
        ) -> Dict[str, Any]:
            import discovery_indexers as disc_idx

            search = disc_idx.search_prowlarr if source == "prowlarr" else disc_idx.search_newznab
            items = search(
                query, category="english_adult", limit=30,
                base_url=base, api_key=api_key, want="torrent",
            )
            return {"items": items, "status": "ok"}

        out[label] = _configured
    return out


# Searchers that belong to the slow second stage. Prowlarr and Jackett query
# dozens of trackers behind one endpoint, so the manual Finder shows public
# indexer results first and adds these afterwards.
CONFIGURED_STAGE_LABELS = ("Prowlarr", "Newznab")


def configured_stage_indexers() -> List[str]:
    """Configured Prowlarr/Jackett endpoints as stable lowercase ids."""
    try:
        return sorted(label.lower() for label in _configured_searchers())
    except Exception:
        return []


def search(query: Any, stage: str = "all") -> Dict[str, Any]:
    cleaned = " ".join(str(query or "").split())[:160]
    if len(cleaned) < 2:
        raise ValueError("Judul harus berisi minimal 2 karakter untuk mencari torrent.")
    stage = str(stage or "all").strip().lower()
    if stage not in {"all", "local", "configured"}:
        stage = "all"
    key = (cleaned.casefold(), stage)
    now = time.monotonic()
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and now - cached[0] < _TTL:
            return dict(cached[1])

    results: List[Dict[str, Any]] = []
    configured = _configured_searchers()
    if stage == "configured":
        searchers = dict(configured)
    elif stage == "local":
        searchers = dict(_SEARCHERS)
    else:
        searchers = dict(_SEARCHERS)
        searchers.update(configured)
    if not searchers:
        payload = {"ok": True, "query": cleaned, "items": [], "providers": [],
                   "sort": "seeders_desc_then_seed_leech_ratio", "total": 0}
        with _LOCK:
            _CACHE[key] = (now, payload)
        return payload
    states = [{"provider": name, "status": "pending", "count": 0} for name in searchers]
    with ThreadPoolExecutor(max_workers=len(searchers)) as pool:
        futures = {pool.submit(searcher, cleaned): name for name, searcher in searchers.items()}
        for future in as_completed(futures):
            name = futures[future]
            state = next(row for row in states if row["provider"] == name)
            try:
                items = future.result().get("items") or []
                state.update(status="results" if items else "no_results", count=len(items))
                results.extend(items)
            except Exception as exc:
                state.update(status="error", error=str(exc)[:160])

    by_hash: Dict[str, Dict[str, Any]] = {}
    for item in results:
        existing = by_hash.get(item["hash"])
        if not existing:
            item["sources"] = [item["source"]]
            by_hash[item["hash"]] = item
            continue
        if item["source"] not in existing["sources"]:
            existing["sources"].append(item["source"])
        for field in ("seeders", "leechers", "peers"):
            if item[field] is not None and (existing[field] is None or item[field] > existing[field]):
                existing[field] = item[field]
        if existing["seeders"] is not None and existing["leechers"] is not None:
            existing["health_ratio"] = round(existing["seeders"] / max(1, existing["leechers"]), 2)

    items = list(by_hash.values())
    items.sort(key=lambda item: (
        item["seeders"] is not None,
        item["seeders"] if item["seeders"] is not None else -1,
        item["health_ratio"] if item["health_ratio"] is not None else -1,
        item["peers"] if item["peers"] is not None else -1,
    ), reverse=True)
    payload = {"ok": True, "query": cleaned, "items": items[:60], "providers": states,
               "sort": "seeders_desc_then_seed_leech_ratio", "total": len(items)}
    with _LOCK:
        _CACHE[key] = (now, payload)
        if len(_CACHE) > 100:
            oldest = min(_CACHE, key=lambda cache_key: _CACHE[cache_key][0])
            _CACHE.pop(oldest, None)
    return payload
