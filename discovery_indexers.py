"""Public Torrent & NZB discovery indexers for TorBox Media Hub.

Provides normalized, parallelized search adapters with per-provider diagnostics,
lightweight circuit breaking, and domain-pinned NZB downloads. Public indexers
need no account, while Newznab and Prowlarr reuse a server-side base URL and API
key so those credentials never reach the browser.
"""
from __future__ import annotations

import hashlib
import base64
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qsl, quote, quote_plus, urlencode, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from discovery_support import normalize_indexer_base_url, sanitize_api_key
from feed_parser import feed_tag, parse_feed
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

HTTP = requests.Session()
HTTP.headers.update({
    "User-Agent": "TorBoxMediaHub/1.3 (Discovery Indexers)",
    "Accept": "application/json, application/rss+xml, application/xml, text/html;q=0.9, */*;q=0.8",
})
_ADAPTER = HTTPAdapter(pool_connections=16, pool_maxsize=16, max_retries=Retry(total=1, connect=1, read=0, status=0))
HTTP.mount("http://", _ADAPTER)
HTTP.mount("https://", _ADAPTER)

TIMEOUT = (5, 10)
# Prowlarr and Jackett aggregate many trackers behind one endpoint, and Prowlarr
# only sends the response after every enabled indexer answers, so a cold search
# routinely takes 8–20 s. Keep a longer read timeout for configured indexers so
# the parallel availability search does not abort them with a read timeout.
_CONFIGURED_TIMEOUT = (5, 30)
MAX_BODY_BYTES = 8 * 1024 * 1024
_HASH_RE = re.compile(r"^(?:[a-fA-F0-9]{40}|[A-Z2-7]{32})$", re.I)
_INFOHASH_IN_MAGNET_RE = re.compile(r"urn:btih:([A-Fa-f0-9]{40}|[A-Za-z2-7]{32})", re.I)

_TRACKERS = (
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://tracker.openbittorrent.com:80/announce",
    "udp://tracker.moeking.me:6969/announce",
    "udp://explodie.org:6969/announce",
    "udp://tracker.dler.org:6969/announce",
    "https://tracker.tamersunion.org:443/announce",
)

_BREAKER_LOCK = threading.Lock()
_BREAKER_STATE: Dict[str, Dict[str, Any]] = {}
_BREAKER_THRESHOLD = 3
_BREAKER_COOLDOWN_SEC = 300

_NZB_INDEXER_HOSTS = {
    "nzbindex": {"nzbindex.com", "www.nzbindex.com", "nzbindex.nl", "www.nzbindex.nl"},
    "binsearch": {"binsearch.info", "www.binsearch.info"},
    "nzbking": {"nzbking.com", "www.nzbking.com"},
}

# Some Newznab indexers (DrunkenSlug included) answer a rejected key with HTTP
# 200 and an XML <error> document, so the status code alone is misleading.
_NEWZNAB_ERROR_RE = re.compile(
    rb"<error\b[^>]*\bcode=\"(\d{3})\"[^>]*\bdescription=\"([^\"]*)\"", re.IGNORECASE
)


def _newznab_error(body: bytes) -> Tuple[int, str]:
    """Return (code, description) from a Newznab XML error body, or (0, "")."""
    match = _NEWZNAB_ERROR_RE.search(body[:4096] if body else b"")
    if not match:
        return 0, ""
    description = match.group(2).decode("utf-8", "replace")
    description = re.sub(r"(?i)\b(apikey|api_key|api-key|key)=([^&\s]+)", r"\1=***", description)
    return int(match.group(1)), " ".join(description.split())[:160]

# Indexers configured through Settings. Their base URL and API key come from the
# database, never from the request payload, and their NZBs are downloaded with a
# server-side credential so nothing sensitive is serialized to the browser.
_CONFIGURED_INDEXERS = {"newznab", "prowlarr", "nzbfinder", "nzbgeek", "drunkenslug"}
_CONFIGURE_LABELS = {
    "newznab": "Newznab",
    "prowlarr": "Prowlarr",
    "nzbfinder": "NZBFinder",
    "nzbgeek": "NZBGeek",
    "drunkenslug": "DrunkenSlug",
}

# Health registry for the discovery surface. Each entry groups the internal job
# keys (movie/series variants share one provider) so the UI can show one row per
# real source instead of leaking the fan-out detail. ``needs`` lists the settings
# a provider cannot run without; public indexers have no requirements.
_PROVIDER_CATALOG: Tuple[Dict[str, Any], ...] = (
    {"id": "drunkenslug", "label": "DrunkenSlug", "kind": "nzb", "needs": ("drunkenslug_api_key",),
     "premium": True, "note": "Primary NZB indexer; API key from drunkenslug.com/apihelp.",
     "aliases": ("drunkenslug",)},
    {"id": "newznab", "label": "Newznab", "kind": "nzb", "needs": ("newznab_url", "newznab_api_key"),
     "premium": False, "note": "Requires a Newznab/Jackett URL and API key.", "aliases": ("newznab",)},
    {"id": "prowlarr", "label": "Prowlarr", "kind": "nzb", "needs": ("prowlarr_url", "prowlarr_api_key"),
     "premium": False, "note": "Requires a Prowlarr base URL and API key.", "aliases": ("prowlarr",)},
    {"id": "nzbfinder", "label": "NZBFinder", "kind": "nzb", "needs": ("nzbfinder_api_key",),
     "premium": True, "note": "NZBFinder API keys only work with premium accounts.",
     "aliases": ("nzbfinder",)},
    {"id": "nzbgeek", "label": "NZBGeek", "kind": "nzb", "needs": ("nzbgeek_api_key",),
     "premium": True, "note": "Premium NZB indexer with an API key.", "aliases": ("nzbgeek",)},
    {"id": "nzbindex", "label": "NZBIndex", "kind": "nzb", "needs": (), "premium": False,
     "note": "Public NZB indexer, no account required.", "aliases": ("nzbindex",)},
    {"id": "binsearch", "label": "Binsearch", "kind": "nzb", "needs": (), "premium": False,
     "note": "Public NZB indexer, no account required.", "aliases": ("binsearch",)},
    {"id": "nzbking", "label": "NZBKing", "kind": "nzb", "needs": (), "premium": False,
     "note": "Public NZB indexer, no account required.", "aliases": ("nzbking",)},
    {"id": "animetosho", "label": "AnimeTosho", "kind": "nzb", "needs": (), "premium": False,
     "note": "Public anime feed (torrent and NZB).",
     "aliases": ("animetosho_nzb", "animetosho_torrent")},
    {"id": "1337x", "label": "1337x", "kind": "torrent", "needs": (), "premium": False,
     "note": "Public torrent indexer; often hits Cloudflare.", "aliases": ("x1337",)},
    {"id": "btdigg", "label": "BTDigg", "kind": "torrent", "needs": (), "premium": False,
     "note": "Public DHT search with a rate limit.", "aliases": ("btdigg",)},
    {"id": "anidex", "label": "AniDex", "kind": "torrent", "needs": (), "premium": False,
     "note": "Public anime tracker.", "aliases": ("anidex",)},
    {"id": "knaben", "label": "Knaben", "kind": "torrent", "needs": (), "premium": False,
     "note": "Public torrent meta-indexer.",
     "aliases": ("knaben_movie", "knaben_tv", "knaben")},
    {"id": "torrentscsv", "label": "TorrentsCSV", "kind": "torrent", "needs": (), "premium": False,
     "note": "Public torrent dump.",
     "aliases": ("torrentscsv_movie", "torrentscsv_tv", "torrentscsv")},
    {"id": "solidtorrents", "label": "SolidTorrents", "kind": "torrent", "needs": (), "premium": False,
     "note": "Public torrent indexer.",
     "aliases": ("solidtorrents_movie", "solidtorrents_tv", "solidtorrents")},
    {"id": "internet_archive", "label": "Internet Archive", "kind": "torrent", "needs": (), "premium": False,
     "note": "Public Internet Archive collection.",
     "aliases": ("internet_archive_movie", "internet_archive_tv", "internet_archive")},
    {"id": "tpb", "label": "TPB", "kind": "torrent", "needs": (), "premium": False,
     "note": "The Pirate Bay via public API.", "aliases": ("tpb_movie", "tpb")},
    {"id": "eztv", "label": "EZTV", "kind": "torrent", "needs": (), "premium": False,
     "note": "Public EZTV API for TV series episodes.", "aliases": ("eztv",)},
    {"id": "yts", "label": "YTS", "kind": "torrent", "needs": (), "premium": False,
     "note": "YTS movie catalog.", "aliases": ("yts_movie", "yts")},
    {"id": "comet", "label": "Comet", "kind": "torrent", "needs": ("torbox_api_key",), "premium": False,
     "note": "Comet ElfHosted uses a per-request TorBox config URL.", "aliases": ("comet_movie", "comet_series", "comet")},
    {"id": "nyaa", "label": "Nyaa", "kind": "torrent", "needs": (), "premium": False,
     "note": "Public anime tracker.", "aliases": ("nyaa_broad", "nyaa")},
    {"id": "subsplease", "label": "SubsPlease", "kind": "torrent", "needs": (), "premium": False,
     "note": "Weekly anime releases.", "aliases": ("subsplease_anime", "subsplease")},
    {"id": "torrentio", "label": "Torrentio", "kind": "torrent", "needs": (), "premium": False,
     "note": "Public Stremio addon.", "aliases": ("torrentio",)},
)

_HEALTH_SAMPLE_SIZE = 20

_SETTING_LABELS = {
    "newznab_url": "URL Newznab",
    "newznab_api_key": "API key Newznab",
    "prowlarr_url": "URL Prowlarr",
    "prowlarr_api_key": "API key Prowlarr",
    "nzbfinder_api_key": "API key NZBFinder",
    "nzbgeek_api_key": "API key NZBGeek",
    "drunkenslug_api_key": "API key DrunkenSlug",
}

_INDEXER_LABELS = {
    "newznab": "Newznab",
    "prowlarr": "Prowlarr",
    "nzbfinder": "NZBFinder",
    "nzbgeek": "NZBGeek",
    "drunkenslug": "DrunkenSlug",
    "nzbindex": "NZBIndex",
    "binsearch": "Binsearch",
    "nzbking": "NZBKing",
}


class NzbDownloadError(ValueError):
    """A user-safe NZB download failure that the UI can explain and retry."""

    def __init__(self, message: str, *, premium: bool = False) -> None:
        super().__init__(message)
        self.premium = premium

_NZBFINDER_BASE = (os.environ.get("TBH_NZBFINDER_BASE") or "https://nzbfinder.ws").rstrip("/")
_NZBGEEK_BASE = (os.environ.get("TBH_NZBGEEK_BASE") or "https://api.nzbgeek.info").rstrip("/")
# DrunkenSlug exposes a standard Newznab API; its caps endpoint is public and
# advertises category 6000 (XXX) with a 100-result page limit.
_DRUNKENSLUG_BASE = (os.environ.get("TBH_DRUNKENSLUG_BASE") or "https://drunkenslug.com").rstrip("/")
_MAX_DRUNKENSLUG_RESULTS = 100
# Newznab search endpoints DrunkenSlug advertises in its caps: keyword search,
# movie search, and TV search (season/episode filters). Mainstream Discovery
# uses the typed endpoints; the adult browse keeps the plain search.
_DRUNKENSLUG_SEARCH_TYPES = {
    "search": "search",
    "movie": "movie",
    "movie-search": "movie",
    "tv": "tvsearch",
    "tvsearch": "tvsearch",
    "tv-search": "tvsearch",
}
# Caps barely change; cache the parsed facts so opening the DrunkenSlug tab
# does not hit the indexer on every render.
_DRUNKENSLUG_CAPS_TTL = float(os.environ.get("TBH_DRUNKENSLUG_CAPS_TTL") or 600)
_DRUNKENSLUG_CAPS_LOCK = threading.Lock()
_DRUNKENSLUG_CAPS_CACHE: Dict[str, Any] = {"at": 0.0, "value": None}

_NEWZNAB_CAT_MAP = {
    "general_movie": "2000",
    "tv_show": "5000",
    "anime": "5070",
    "donghua": "5070",
    "english_adult": "6000",
    "jav": "6000",
}
_PROWLARR_CAT_MAP = {
    "general_movie": [2000, 2010, 2030, 2040, 2045, 2050, 2060],
    "tv_show": [5000, 5020, 5030, 5040, 5045, 5050],
    "anime": [5070],
    "donghua": [5070],
    "english_adult": [6000, 6010, 6020, 6030, 6040, 6050, 6060, 6070, 6080, 6090],
    "jav": [6000, 6010, 6020, 6030, 6040, 6050, 6060, 6070, 6080, 6090],
}

_MAX_CONFIGURED_RESULTS = 100
_MAX_NZB_ITEM_ID = 1024

# A cold Prowlarr search costs 8–28 s because it waits for every enabled
# indexer. Repeating the same query seconds later (open a film, close the
# dialog, reopen it) should not pay that again, so identical searches share a
# short-lived cache. Only normalized rows are stored: no API key, no URLs with
# credentials.
_PROWLARR_CACHE_LOCK = threading.Lock()
_PROWLARR_CACHE: Dict[Tuple[Any, ...], Tuple[float, List[Dict[str, Any]]]] = {}
# One Prowlarr response carries both torrent and Usenet releases; the cache
# stores the raw release list per HTTP request so the torrent and NZB wants
# share a single upstream call instead of querying Prowlarr twice.
_PROWLARR_INFLIGHT_LOCK = threading.Lock()
_PROWLARR_INFLIGHT: Dict[Tuple[Any, ...], threading.Lock] = {}
_PROWLARR_CACHE_TTL = float(os.environ.get("TBH_PROWLARR_CACHE_TTL") or 180)
_PROWLARR_CACHE_MAX = 64


class ProviderRows(list):
    """Normalized rows that also carry what the search learned about indexers.

    ``run_provider_jobs`` records one diagnostic per provider; a list subclass
    lets Prowlarr return its per-indexer breakdown without changing every
    adapter signature.
    """

    def __init__(self, rows: Iterable[Dict[str, Any]] = (), stats: Optional[Dict[str, Any]] = None):
        super().__init__(rows or ())
        self.stats: Dict[str, Any] = dict(stats or {})


def clear_prowlarr_cache() -> None:
    """Drop cached Prowlarr searches (tests and Settings "Tes koneksi")."""
    with _PROWLARR_CACHE_LOCK:
        _PROWLARR_CACHE.clear()


_1337X_MIRRORS = tuple(
    entry.strip().rstrip("/")
    for entry in (
        os.environ.get("TBH_1337X_MIRRORS")
        or "https://1337x.to,https://1337x.st,https://x1337x.ws"
    ).split(",")
    if entry.strip()
)
_1337X_DETAIL_LIMIT = 8
_ANIDEX_BASE = (os.environ.get("TBH_ANIDEX_BASE") or "https://anidex.info").rstrip("/")
_BTDIGG_BASE = (os.environ.get("TBH_BTDIGG_BASE") or "https://btdig.com").rstrip("/")

_SIZE_POWERS = {
    "": 0, "b": 0, "byte": 0, "bytes": 0,
    "kb": 1, "kib": 1,
    "mb": 2, "mib": 2,
    "gb": 3, "gib": 3,
    "tb": 4, "tib": 4,
}

_SUBSPLEASE_RSS_URL = "https://subsplease.org/rss/?r=1080"
_SUBSPLEASE_TTL_SECONDS = 600
_SUBSPLEASE_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_SUBSPLEASE_LOCK = threading.Lock()


def parse_size_bytes(value: Any) -> Optional[int]:
    """Parse integer byte counts or human-readable size strings into bytes."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = int(value)
        return num if num > 0 else None
    raw = str(value).strip()
    if not raw:
        return None
    if re.fullmatch(r"\d+", raw):
        num = int(raw)
        return num if num > 0 else None
    match = re.search(r"([\d.,]+)\s*(bytes?|[kmgt]i?b)\b", raw, re.I)
    if not match:
        return None
    num_str = match.group(1)
    if "," in num_str and "." not in num_str:
        tail = num_str.rsplit(",", 1)[-1]
        num_str = num_str.replace(",", "" if len(tail) == 3 else ".")
    else:
        num_str = num_str.replace(",", "")
    try:
        amount = float(num_str)
    except ValueError:
        return None
    unit = (match.group(2) or "").lower()
    power = _SIZE_POWERS.get(unit)
    if power is None or amount <= 0:
        return None
    return int(amount * (1024 ** power))


def parse_count(value: Any) -> Optional[int]:
    try:
        if value is None or isinstance(value, bool):
            return None
        num = int(str(value).strip().replace(",", ""))
        return num if num >= 0 else None
    except (TypeError, ValueError):
        return None


def build_magnet(info_hash: str, title: str) -> str:
    trackers = "".join(f"&tr={quote_plus(t)}" for t in _TRACKERS)
    return f"magnet:?xt=urn:btih:{info_hash.lower()}&dn={quote_plus(title)}{trackers}"


def extract_infohash(value: str) -> Optional[str]:
    text = str(value or "").strip()
    if _HASH_RE.fullmatch(text):
        return text.lower()
    match = _INFOHASH_IN_MAGNET_RE.search(text)
    return match.group(1).lower() if match else None


def extract_quality_tags(title: str) -> List[str]:
    low = (title or "").lower()
    tags: List[str] = []
    if "2160p" in low or "4k" in low or "uhd" in low:
        tags.append("4K")
    elif "1080p" in low or "fhd" in low:
        tags.append("1080p")
    elif "720p" in low:
        tags.append("720p")
    if "hevc" in low or "x265" in low or "h265" in low or "h.265" in low:
        tags.append("HEVC")
    elif "x264" in low or "h264" in low or "h.264" in low:
        tags.append("x264")
    if "remux" in low:
        tags.append("REMUX")
    elif "bluray" in low or "bdrip" in low:
        tags.append("BluRay")
    elif "web-dl" in low or "webdl" in low or "webrip" in low:
        tags.append("WEB")
    if "hdr" in low or "dolby vision" in low or "dovi" in low:
        tags.append("HDR")
    return tags[:4]


def _breaker_remaining(provider_key: str) -> int:
    with _BREAKER_LOCK:
        entry = _BREAKER_STATE.get(provider_key)
        if not entry:
            return 0
        rem = float(entry.get("cooldown_until") or 0.0) - time.monotonic()
        return max(0, int(rem + 0.999)) if rem > 0 else 0


def _record_provider_ok(provider_key: str, elapsed_ms: Optional[int] = None) -> None:
    with _BREAKER_LOCK:
        entry = _BREAKER_STATE.setdefault(provider_key, {})
        entry["failures"] = 0
        entry["cooldown_until"] = 0.0
        entry["last_error"] = ""
        entry["last_http_status"] = None
        entry["last_ok_at"] = time.time()
        entry["total_ok"] = int(entry.get("total_ok") or 0) + 1
        if elapsed_ms is not None:
            entry["last_latency_ms"] = max(0, int(elapsed_ms))
        samples = entry.setdefault("samples", [])
        samples.append(1)
        del samples[:-_HEALTH_SAMPLE_SIZE]


def _record_provider_fail(
    provider_key: str,
    message: str = "",
    elapsed_ms: Optional[int] = None,
    *,
    http_status: Optional[int] = None,
    retry_after: Optional[int] = None,
    limit_note: str = "",
) -> None:
    with _BREAKER_LOCK:
        entry = _BREAKER_STATE.setdefault(provider_key, {})
        entry["last_error"] = str(message or "")[:240]
        entry["last_error_at"] = time.time()
        entry["total_fail"] = int(entry.get("total_fail") or 0) + 1
        status = int(http_status) if http_status else _http_status_from_text(message)
        if status:
            entry["last_http_status"] = status
        if limit_note:
            entry["last_limit_note"] = str(limit_note)[:60]
        if elapsed_ms is not None:
            entry["last_latency_ms"] = max(0, int(elapsed_ms))
        samples = entry.setdefault("samples", [])
        samples.append(0)
        del samples[:-_HEALTH_SAMPLE_SIZE]
        entry["failures"] = int(entry.get("failures") or 0) + 1
        if status in (401, 403):
            # A rejected credential does not heal on its own; trip immediately
            # and back off longer instead of retrying the same key every search.
            entry["failures"] = max(entry["failures"], _BREAKER_THRESHOLD)
            entry["cooldown_until"] = time.monotonic() + 900
        elif status == 429:
            # The provider told us to wait: honour its hint (clamped to a sane
            # 30 s..24 h range) instead of guessing, so the next search does not
            # immediately retry inside the window the provider just announced.
            pause = _BREAKER_COOLDOWN_SEC
            if retry_after:
                pause = min(max(int(retry_after), 30), 86400)
            entry["last_rate_limited_at"] = time.time()
            entry["retry_after_seconds"] = int(retry_after or 0)
            entry["failures"] = max(entry["failures"], _BREAKER_THRESHOLD)
            entry["cooldown_until"] = time.monotonic() + pause
        elif entry["failures"] >= _BREAKER_THRESHOLD:
            entry["cooldown_until"] = time.monotonic() + _BREAKER_COOLDOWN_SEC


def reset_breakers() -> None:
    """Reset in-memory provider cooldowns (primarily for tests)."""
    with _BREAKER_LOCK:
        _BREAKER_STATE.clear()


def _provider_health_row(spec: Dict[str, Any], settings: Dict[str, Any]) -> Dict[str, Any]:
    aliases = tuple(spec.get("aliases") or (spec.get("id"),))
    total_ok = total_fail = failures = latency = 0
    last_ok_at = last_error_at = 0.0
    last_error = ""
    last_http_status: Optional[int] = None
    last_limit_note = ""
    samples: List[int] = []
    cooldown = 0
    with _BREAKER_LOCK:
        for alias in aliases:
            entry = _BREAKER_STATE.get(alias) or {}
            total_ok += int(entry.get("total_ok") or 0)
            total_fail += int(entry.get("total_fail") or 0)
            failures = max(failures, int(entry.get("failures") or 0))
            last_ok_at = max(last_ok_at, float(entry.get("last_ok_at") or 0.0))
            err_at = float(entry.get("last_error_at") or 0.0)
            if err_at >= last_error_at:
                last_error_at = err_at
                last_error = str(entry.get("last_error") or "")
                last_http_status = entry.get("last_http_status")
                last_limit_note = str(entry.get("last_limit_note") or "")
            latency = max(latency, int(entry.get("last_latency_ms") or 0))
            samples.extend(entry.get("samples") or ())
            rem = float(entry.get("cooldown_until") or 0.0) - time.monotonic()
            if rem > 0:
                cooldown = max(cooldown, int(rem + 0.999))

    missing = [
        need
        for need in (spec.get("needs") or ())
        if not str(settings.get(need) or "").strip()
    ]
    configured = not missing
    if not configured:
        status = "unconfigured"
    elif last_http_status == 401:
        # A rejected key stays visible as such even while the breaker rests.
        status = "auth_error"
    elif last_http_status == 403:
        status = "blocked"
    elif cooldown > 0 and last_http_status == 429:
        status = "rate_limited"
    elif cooldown > 0:
        status = "cooldown"
    elif last_error and total_fail > 0:
        status = "degraded" if total_ok > 0 else "error"
    elif total_ok > 0:
        status = "ok"
    else:
        status = "idle"

    success_rate = int(round(100.0 * sum(samples) / len(samples))) if samples else None
    return {
        "id": spec.get("id"),
        "label": spec.get("label") or spec.get("id"),
        "kind": spec.get("kind") or "torrent",
        "note": spec.get("note") or "",
        "premium": bool(spec.get("premium")),
        "configured": configured,
        "missing": missing,
        "missing_labels": [_SETTING_LABELS.get(need, need) for need in missing],
        "status": status,
        "cooldown_seconds": cooldown,
        "paused_until": _paused_until_iso(cooldown),
        "limit_note": last_limit_note,
        "failures": failures,
        "total_ok": total_ok,
        "total_fail": total_fail,
        "success_rate": success_rate,
        "samples": len(samples),
        "last_ok_at": last_ok_at,
        "last_error_at": last_error_at,
        "last_http_status": last_http_status,
        "last_error": last_error,
        "last_latency_ms": latency,
    }


_STATUS_ORDER = {
    "auth_error": 0,
    "blocked": 1,
    "rate_limited": 2,
    "error": 3,
    "degraded": 4,
    "cooldown": 5,
    "unconfigured": 6,
    "idle": 7,
    "ok": 8,
}


def provider_health_payload() -> Dict[str, Any]:
    """Describe every discovery indexer's state without exposing credentials."""
    settings = _configured_settings()
    rows = [_provider_health_row(spec, settings) for spec in _PROVIDER_CATALOG]
    rows.sort(key=lambda row: (_STATUS_ORDER.get(row["status"], 9), str(row["label"]).lower()))
    issues = sum(
        1
        for row in rows
        if row["status"] in ("auth_error", "blocked", "rate_limited", "error", "degraded", "cooldown")
    )
    return {
        "ok": True,
        "providers": rows,
        "total": len(rows),
        "configured": sum(1 for row in rows if row["configured"]),
        "issues": issues,
        "threshold": _BREAKER_THRESHOLD,
        "cooldown_seconds": _BREAKER_COOLDOWN_SEC,
        "checked_at": time.time(),
    }


def _read_limited_bytes(response: requests.Response) -> bytes:
    chunks: List[bytes] = []
    total = 0
    for chunk in response.iter_content(65536):
        if not chunk:
            continue
        total += len(chunk)
        if total > MAX_BODY_BYTES:
            raise ValueError("Indexer response exceeded the size limit.")
        chunks.append(chunk)
    return b"".join(chunks)


_SECRET_MESSAGE_RE = re.compile(r"(?i)\b(apikey|api_key|token|key|pass|password)=([^&\s\"']+)")


def _diagnostic_text(exc: BaseException, limit: int = 160) -> str:
    """Short, secret-free error text for provider diagnostics."""
    text = str(exc or "")
    text = re.sub(r"https?://[^\s\"']+", lambda m: m.group(0).split("?")[0], text)
    text = _SECRET_MESSAGE_RE.sub(lambda m: f"{m.group(1)}=***", text)
    return " ".join(text.split())[:limit]


def _http_status_from_text(text: str) -> Optional[int]:
    match = re.search(r"\bHTTP\s+(\d{3})\b", str(text or ""))
    return int(match.group(1)) if match else None


# Fase 11.10 — indexers say "Daily limit reached (5000/5000)" or "retry in 120
# seconds" in their own words. Reading that is cheap and keeps TMH from hammering
# a source that already told us when it will answer again.
_LIMIT_QUOTA_RE = re.compile(r"\(?\b(\d{1,7})\s*/\s*(\d{1,7})\b\)?")
_RETRY_HINT_RE = re.compile(
    r"retry[\s-]*(?:in|after)?[\s-]*[:=]?\s*(\d{1,6})\s*(milliseconds?|ms|seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h)?\b",
    re.I,
)
_RETRY_UNIT_SECONDS = {"ms": 1 / 1000, "s": 1, "m": 60, "h": 3600}


def retry_after_seconds(headers: Any) -> Optional[int]:
    """Parse a Retry-After header (seconds or HTTP date); None when absent."""
    try:
        raw = str((headers or {}).get("Retry-After") or "").strip()
    except AttributeError:
        return None
    if not raw:
        return None
    if raw.isdigit():
        return max(0, int(raw))
    try:
        from email.utils import parsedate_to_datetime
        from datetime import datetime as _dt
        from datetime import timezone as _tz

        target = parsedate_to_datetime(raw)
        return max(0, int((target - _dt.now(_tz.utc)).total_seconds()))
    except (TypeError, ValueError, OverflowError):
        return None


def parse_limit_hint(text: Any) -> Dict[str, Any]:
    """Read "(used/total)" quota strings and "retry in N <unit>" from a message."""
    message = str(text or "")
    hint: Dict[str, Any] = {}
    quota = _LIMIT_QUOTA_RE.search(message)
    if quota:
        used, total = int(quota.group(1)), int(quota.group(2))
        hint["limit_used"] = used
        hint["limit_total"] = total
        hint["limit_note"] = f"{used}/{total}"
    retry = _RETRY_HINT_RE.search(message)
    if retry:
        unit = (retry.group(2) or "s").lower()
        if unit.startswith("ms") or unit.startswith("millisecond"):
            factor = _RETRY_UNIT_SECONDS["ms"]
        else:
            factor = _RETRY_UNIT_SECONDS.get(unit[0], 1)
        raw = int(retry.group(1)) * factor
        # A sub-second hint still means "wait", so round up to one second.
        hint["retry_after_seconds"] = max(1, int(round(raw))) if raw > 0 else 0
    return hint


def _paused_until_iso(seconds: int) -> str:
    """Local clock time when a cooldown ends, for honest "dipause sampai" copy."""
    if seconds <= 0:
        return ""
    from datetime import datetime as _dt
    from datetime import timedelta as _td

    return (_dt.now() + _td(seconds=seconds)).isoformat(timespec="seconds")


def _cooldown_fields(seconds: int) -> Dict[str, Any]:
    if seconds <= 0:
        return {"cooldown_seconds": 0, "paused_until": ""}
    return {"cooldown_seconds": int(seconds), "paused_until": _paused_until_iso(int(seconds))}


def provider_diagnostic(
    label: str,
    key: str,
    status: str,
    *,
    count: int = 0,
    elapsed_ms: Optional[int] = None,
    http_status: Optional[int] = None,
    message: str = "",
    error: str = "",
    retry_after: Optional[int] = None,
    **extra: Any,
) -> Dict[str, Any]:
    """One diagnostic shape for every source, legacy inline or shared runner."""
    row: Dict[str, Any] = {
        "provider": label,
        "key": key,
        "status": status,
        "count": int(count or 0),
        "http_status": int(http_status) if http_status else None,
    }
    if elapsed_ms is not None:
        row["elapsed_ms"] = int(elapsed_ms)
    if message:
        row["message"] = str(message)[:240]
    if error:
        row["error"] = str(error)
    if retry_after:
        row["retry_after_seconds"] = int(retry_after)
    row.update(extra)
    return row


def classify_provider_failure(http_status: Optional[int]) -> str:
    """Status word the UI can trust instead of a blanket "gagal"."""
    if http_status == 401:
        return "auth_error"
    if http_status == 403:
        # A 403 is the source refusing access (Cloudflare, geo block, stale key);
        # only a 401 proves the credential itself was rejected.
        return "blocked"
    if http_status == 429:
        return "rate_limited"
    if http_status:
        return "http_error"
    return "request_error"


def record_provider_success(
    provider_key: str, label: str, count: int, elapsed_ms: Optional[int] = None, **extra: Any
) -> Dict[str, Any]:
    _record_provider_ok(provider_key, elapsed_ms)
    return provider_diagnostic(
        label, provider_key, "results" if count else "no_results",
        count=count, elapsed_ms=elapsed_ms, **extra,
    )


def record_provider_failure(
    provider_key: str,
    label: str,
    message: str = "",
    *,
    error: str = "",
    http_status: Optional[int] = None,
    elapsed_ms: Optional[int] = None,
    retry_after: Optional[int] = None,
    headers: Any = None,
) -> Dict[str, Any]:
    """Record a real failure (breaker + honest diagnostic), never a silent skip."""
    status_code = int(http_status) if http_status else _http_status_from_text(message)
    hint = parse_limit_hint(message)
    retry = retry_after if retry_after is not None else retry_after_seconds(headers)
    if retry is None:
        retry = hint.get("retry_after_seconds")
    _record_provider_fail(
        provider_key, message or error, elapsed_ms,
        http_status=status_code, retry_after=retry, limit_note=hint.get("limit_note"),
    )
    limit_note = {"limit_note": hint["limit_note"]} if hint.get("limit_note") else {}
    if hint.get("limit_used") is not None:
        limit_note["limit_used"] = hint["limit_used"]
        limit_note["limit_total"] = hint["limit_total"]
    if status_code == 429 and retry:
        limit_note.update(_cooldown_fields(int(retry)))
    return provider_diagnostic(
        label, provider_key, classify_provider_failure(status_code),
        http_status=status_code, message=message, error=error,
        elapsed_ms=elapsed_ms, retry_after=retry,
        error_message=message, **limit_note,
    )


def provider_notice_text(diag: Dict[str, Any]) -> str:
    """One user-facing line per provider problem, never a bare "gagal"."""
    status = str(diag.get("status") or "")
    provider = str(diag.get("provider") or "Source")
    if status in ("results", "no_results"):
        return ""
    message = str(diag.get("message") or diag.get("error_message") or "").strip()
    if status == "unavailable_requires_pro":
        return message
    if status == "cooldown":
        seconds = int(diag.get("cooldown_seconds") or 0)
        return f"{provider} skipped: still in a {seconds}s cooldown after an earlier failure."
    if status == "rate_limited":
        seconds = int(diag.get("retry_after_seconds") or diag.get("cooldown_seconds") or 0)
        quota = f" (quota {diag.get('limit_note')})" if diag.get("limit_note") else ""
        wait = f" Try again in {seconds}s." if seconds else ""
        return f"{provider} rate-limited requests{quota}.{wait} Other sources are still used."
    if status == "auth_error":
        return f"{provider} rejected the API key (HTTP {diag.get('http_status') or 401})."
    if status == "blocked":
        return f"{provider} blocked the request (HTTP {diag.get('http_status') or 403}). Other sources are still used."
    if status == "incomplete_config":
        return f"{provider} skipped: configuration is incomplete."
    if status == "http_error":
        http_status = diag.get("http_status")
        suffix = f" (HTTP {http_status})" if http_status else ""
        return f"{provider} did not respond{suffix}. Other sources are still used."
    if status == "request_error":
        return f"{provider} could not be reached. Other sources are still used."
    if status in ("error", "degraded"):
        return message or f"{provider} had a problem. Other sources are still used."
    return message

def provider_skipped(label: str, key: str, reason: str, message: str = "",
                     cooldown_seconds: int = 0) -> Dict[str, Any]:
    """A source that was not called at all, with a reason the UI can name."""
    extra: Dict[str, Any] = {"skipped": True, "reason": reason}
    extra.update(_cooldown_fields(cooldown_seconds))
    return provider_diagnostic(label, key, reason, message=message, **extra)


def _configured_settings() -> Dict[str, str]:
    """Read indexer credentials from the server database (never from clients)."""
    try:
        import database_manager as db

        return db.get_settings() or {}
    except Exception:
        return {}


def configured_credentials(indexer: str) -> Tuple[str, str]:
    """Return the validated base URL and API key for a configured indexer."""
    source = str(indexer or "").strip().lower()
    if source not in _CONFIGURED_INDEXERS:
        return "", ""
    settings = _configured_settings()
    if source == "nzbfinder":
        return _NZBFINDER_BASE, sanitize_api_key(settings.get("nzbfinder_api_key"))
    if source == "nzbgeek":
        return _NZBGEEK_BASE, sanitize_api_key(settings.get("nzbgeek_api_key"))
    if source == "drunkenslug":
        return _DRUNKENSLUG_BASE, sanitize_api_key(settings.get("drunkenslug_api_key"))
    base, _err = normalize_indexer_base_url(settings.get(f"{source}_url") or "")
    key = sanitize_api_key(settings.get(f"{source}_api_key"))
    return base, key


def _nzbfinder_item_id(item: Any) -> str:
    """Extract an opaque NZBFinder item id from an RSS item, never its API URL."""
    link = str(item.get("link") or "").strip()
    if link:
        try:
            params = parse_qsl(urlparse(link).query, keep_blank_values=True)
        except Exception:
            params = []
        for key, value in params:
            if key.lower() == "id" and value:
                return value
    guid_tag = item.find("guid")
    guid = guid_tag.get_text(" ", strip=True) if guid_tag else ""
    if not guid:
        return ""
    parsed = urlparse(guid)
    if parsed.scheme in ("http", "https"):
        path = (parsed.path or "").rstrip("/")
        if "/details/" in path:
            return path.split("/details/", 1)[-1].split("/")[0]
        return path.rsplit("/", 1)[-1] if path else ""
    return guid


def _rss_attr(item: Any, name: str) -> Any:
    """Read a newznab:attr value from an RSS item, ignoring namespace case."""
    wanted = str(name or "").strip().lower()
    for tag in item.find_all(True):
        local_name = str(tag.name or "").split(":")[-1].lower()
        if local_name != "attr":
            continue
        if str(tag.get("name") or "").strip().lower() == wanted:
            return tag.get("value")
    return None


def _newznab_attr(item: Dict[str, Any], name: str) -> Any:
    wanted = str(name or "").strip().lower()
    for attr in item.get("attr") or []:
        if not isinstance(attr, dict):
            continue
        inner = attr.get("@attributes")
        if not isinstance(inner, dict):
            inner = attr
        if str(inner.get("name") or "").strip().lower() == wanted:
            return inner.get("value")
    return None


def _newznab_endpoint(base_url: str) -> str:
    base = str(base_url or "").rstrip("/")
    if base.lower().endswith("/api"):
        return base
    return f"{base}/api"


def _newznab_item_id(item: Dict[str, Any]) -> str:
    link = str(item.get("link") or "").strip()
    if link:
        try:
            params = parse_qsl(urlparse(link).query, keep_blank_values=True)
        except Exception:
            params = []
        for key, value in params:
            if key.lower() == "id" and value:
                return value
    return str(item.get("guid") or "").strip()


def _prowlarr_item_path(download_url: str) -> str:
    """Reduce a Prowlarr download URL to a base-relative path without secrets.

    Prowlarr returns absolute download links that may differ in host from the
    configured base (for example ``localhost`` vs ``127.0.0.1``). Keeping only
    the path and query, and dropping any credential parameters, lets the
    downloader rebuild the URL against the configured server and keeps the
    browser payload free of tokens.
    """
    text = str(download_url or "").strip()
    if not text:
        return ""
    try:
        parsed = urlparse(text)
    except Exception:
        return ""
    if parsed.scheme.lower() not in ("http", "https"):
        return ""
    path = parsed.path or ""
    if not path.startswith("/") or ".." in path:
        return ""
    if not path.startswith("/api/"):
        return ""
    query = urlencode([
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.lower() not in ("apikey", "api_key", "token", "key")
    ])
    return f"{path}?{query}" if query else path


def _is_safe_nzb_item_id(value: str) -> bool:
    text = str(value or "").strip()
    if not text or len(text) > _MAX_NZB_ITEM_ID:
        return False
    return not any(ch in text for ch in "\r\n\t ")


def _same_nzbgeek_host(url: str) -> bool:
    """NZBGeek may redirect between its own hosts, but never off-site."""
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return host == "nzbgeek.info" or host.endswith(".nzbgeek.info")


def _same_drunkenslug_host(url: str) -> bool:
    """DrunkenSlug downloads may follow its own host, never a foreign domain."""
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return host == "drunkenslug.com" or host.endswith(".drunkenslug.com")


def _same_origin(url: str, base_url: str) -> bool:
    try:
        target = urlparse(url)
        base = urlparse(base_url)
    except Exception:
        return False
    if target.scheme.lower() not in ("http", "https"):
        return False
    if target.scheme.lower() != base.scheme.lower():
        return False
    return (target.netloc or "").lower() == (base.netloc or "").lower()


def _torrent_candidate(
    source: str,
    title: Any,
    info_hash: Any,
    *,
    magnet: str = "",
    seeders: Any = None,
    leechers: Any = None,
    size_bytes: Any = None,
    episode: Optional[int] = None,
    url: str = "",
) -> Optional[Dict[str, Any]]:
    ih = extract_infohash(str(info_hash or "")) or extract_infohash(magnet)
    if not ih:
        return None
    clean_title = " ".join(str(title or "").split())[:400]
    if not clean_title:
        return None
    seeds = parse_count(seeders)
    leech = parse_count(leechers)
    peers = (seeds + leech) if (seeds is not None and leech is not None) else None
    size_val = parse_size_bytes(size_bytes)
    return {
        "kind": "torrent",
        "hash": ih,
        "title": clean_title,
        "magnet": magnet.strip() if magnet and "urn:btih:" in magnet.lower() else build_magnet(ih, clean_title),
        "source": source,
        "indexer": source,
        "seeders": seeds,
        "leechers": leech,
        "peers": peers,
        "size": size_val,
        "size_bytes": size_val,
        "episode": episode,
        "tags": extract_quality_tags(clean_title),
        "url": str(url or "")[:1000],
        "health_ratio": round(seeds / max(1, leech), 2) if (seeds is not None and leech is not None) else None,
    }


def _nzb_candidate(
    indexer: str,
    indexer_label: str,
    title: Any,
    *,
    nzb_url: str = "",
    nzb_item_id: str = "",
    size_bytes: Any = None,
    published: str = "",
    episode: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    clean_title = " ".join(str(title or "").split())[:400]
    clean_url = str(nzb_url or "").strip()
    clean_id = str(nzb_item_id or "").strip()
    if not clean_title or (not clean_url and not clean_id):
        return None
    size_val = parse_size_bytes(size_bytes) or 0
    dedupe_key = clean_url or f"{indexer}:{clean_id}" or clean_title
    md5_hash = hashlib.md5(dedupe_key.encode("utf-8")).hexdigest().lower()
    row: Dict[str, Any] = {
        "kind": "usenet",
        "hash": md5_hash,
        "title": clean_title,
        "source": indexer_label,
        "indexer": indexer,
        "indexer_label": indexer_label,
        "site_label": indexer_label,
        "nzb_url": clean_url,
        "nzb_indexer": indexer,
        "nzb_item_id": clean_id or clean_url,
        "file_size": size_val,
        "size": size_val if size_val > 0 else None,
        "published": published,
        "episode": episode,
        "tags": extract_quality_tags(clean_title),
    }
    return row


# --------------------------------------------------------------------------- #
# Free Public Torrent Indexers
# --------------------------------------------------------------------------- #


def search_knaben_torrents(
    query: str,
    category: str = "general_movie",
    limit: int = 25,
) -> List[Dict[str, Any]]:
    """Query Knaben multi-tracker JSON API (no key required)."""
    clean_q = " ".join(str(query or "").split())[:160]
    if len(clean_q) < 2:
        return []
    cat_map = {
        "general_movie": [3000000],
        "tv_show": [2000000],
        "anime": [6000000],
        "donghua": [6000000],
        "english_adult": [5000000],
    }
    payload: Dict[str, Any] = {
        "query": clean_q,
        "order_by": "seeders",
        "search_field": "title",
        "size": max(1, min(int(limit), 50)),
    }
    if category in cat_map:
        payload["categories"] = cat_map[category]
    resp = HTTP.post(
        "https://api.knaben.org/v1",
        json=payload,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        timeout=TIMEOUT,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code}")
    data = resp.json() or {}
    hits = data.get("hits") or []
    out: List[Dict[str, Any]] = []
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        magnet = str(hit.get("magnetUrl") or hit.get("magnetLink") or "").strip()
        ih = hit.get("hash") or hit.get("infoHash") or extract_infohash(magnet)
        item = _torrent_candidate(
            "Knaben",
            hit.get("title"),
            ih,
            magnet=magnet,
            seeders=hit.get("seeders"),
            leechers=hit.get("peers") or hit.get("leechers"),
            size_bytes=hit.get("bytes") or hit.get("size"),
            url=hit.get("details") or hit.get("link") or "https://knaben.org/",
        )
        if item:
            out.append(item)
    return out


def search_torrentscsv_torrents(query: str, limit: int = 25) -> List[Dict[str, Any]]:
    """Query Torrents-CSV open JSON search API (no key, no Cloudflare)."""
    clean_q = " ".join(str(query or "").split())[:160]
    if len(clean_q) < 2:
        return []
    resp = HTTP.get(
        "https://torrents-csv.com/service/search",
        params={"q": clean_q, "size": max(1, min(int(limit), 50)), "page": 1},
        timeout=TIMEOUT,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code}")
    payload = resp.json()
    rows = payload.get("torrents") if isinstance(payload, dict) else payload
    out: List[Dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        item = _torrent_candidate(
            "TorrentsCSV",
            row.get("name") or row.get("title"),
            row.get("infohash") or row.get("info_hash"),
            seeders=row.get("seeders"),
            leechers=row.get("leechers"),
            size_bytes=row.get("size_bytes") or row.get("size"),
            url="https://torrents-csv.com/",
        )
        if item:
            out.append(item)
    return out


def search_solidtorrents_torrents(
    query: str,
    category: str = "general_movie",
    limit: int = 25,
) -> List[Dict[str, Any]]:
    """Query SolidTorrents public search API across movies/TV/anime/adult."""
    clean_q = " ".join(str(query or "").split())[:160]
    if len(clean_q) < 2:
        return []
    params: Dict[str, Any] = {
        "q": clean_q,
        "sort": "seeders",
        "order": "desc",
        "limit": max(1, min(int(limit), 40)),
    }
    if category == "english_adult":
        params["category"] = 10
    elif category in ("general_movie", "tv_show", "anime", "donghua"):
        params["category"] = "Video"
    resp = HTTP.get("https://solidtorrents.eu/api/v1/search", params=params, timeout=TIMEOUT)
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code}")
    payload = resp.json() or {}
    out: List[Dict[str, Any]] = []
    for entry in payload.get("results") or []:
        if not isinstance(entry, dict):
            continue
        item = _torrent_candidate(
            "SolidTorrents",
            entry.get("title"),
            entry.get("infohash") or entry.get("infoHash"),
            magnet=str(entry.get("magnet") or ""),
            seeders=entry.get("seeders"),
            leechers=entry.get("leechers"),
            size_bytes=entry.get("size"),
            url="https://solidtorrents.eu/",
        )
        if item:
            out.append(item)
    return out


def reset_subsplease_cache() -> None:
    """Clear the cached SubsPlease feed (primarily for tests)."""
    with _SUBSPLEASE_LOCK:
        _SUBSPLEASE_CACHE.clear()


def _load_subsplease_items() -> List[Dict[str, Any]]:
    """Fetch and normalize the 1080p SubsPlease RSS feed, cached for a short TTL."""
    now = time.monotonic()
    with _SUBSPLEASE_LOCK:
        cached = _SUBSPLEASE_CACHE.get("1080p")
        if cached and now - cached[0] < _SUBSPLEASE_TTL_SECONDS:
            return list(cached[1])

        resp = HTTP.get(_SUBSPLEASE_RSS_URL, timeout=TIMEOUT)
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")
        body = resp.content or b""
        if len(body) > MAX_BODY_BYTES:
            raise ValueError("SubsPlease response exceeded the size limit.")
        soup = parse_feed(body)

        items: List[Dict[str, Any]] = []
        for row in soup.find_all("item")[:50]:
            title_tag = row.find("title")
            title = " ".join(title_tag.get_text(" ", strip=True).split()) if title_tag else ""
            if not title:
                continue
            guide = feed_tag(row, "guid")
            guid = guide.get_text(strip=True) if guide else ""
            link_tag = row.find("link")
            link_text = link_tag.get_text(strip=True) if link_tag else ""
            # HTML parsing drops <link> text, so the guid (base32/hex infohash)
            # is the primary source and the magnet remains a fallback.
            magnet = link_text if "urn:btih:" in link_text.lower() else ""
            size_tag = feed_tag(row, "subsplease:size")
            pub_tag = feed_tag(row, "pubdate")
            item = _torrent_candidate(
                "SubsPlease",
                title,
                guid or magnet,
                magnet=magnet,
                size_bytes=size_tag.get_text(strip=True) if size_tag else None,
                url="https://subsplease.org/",
            )
            if not item:
                continue
            if pub_tag:
                item["published"] = pub_tag.get_text(strip=True)
            items.append(item)

        _SUBSPLEASE_CACHE["1080p"] = (time.monotonic(), list(items))
        return items


def search_subsplease_feed(query: str, limit: int = 50) -> List[Dict[str, Any]]:
    """Filter the recent SubsPlease release feed by series title tokens."""
    clean_q = " ".join(str(query or "").split())[:160]
    if len(clean_q) < 2:
        return []
    query_tokens = {t for t in re.split(r"[^a-z0-9]+", clean_q.lower()) if t}
    if not query_tokens:
        return []
    max_items = max(1, min(int(limit), 50))
    out: List[Dict[str, Any]] = []
    for item in _load_subsplease_items():
        title_tokens = {
            t for t in re.split(r"[^a-z0-9]+", str(item.get("title") or "").lower()) if t
        }
        if not query_tokens.issubset(title_tokens):
            continue
        out.append(item)
        if len(out) >= max_items:
            break
    return out


def search_internet_archive_torrents(query: str, limit: int = 25) -> List[Dict[str, Any]]:
    """Search Internet Archive movie items and use their published ``btih`` values.

    Archive.org's advanced search exposes the torrent infohash for most movie
    items, so no torrent-file download or bencode parsing is required. Items
    without a btih are skipped because they cannot be handed to TorBox.
    """
    clean_q = " ".join(str(query or "").split())[:160]
    if len(clean_q) < 2:
        return []
    terms = re.sub(r"[^\w\s.'-]+", " ", clean_q, flags=re.UNICODE)
    terms = " ".join(terms.split())
    if not terms:
        return []
    max_items = max(1, min(int(limit), 50))
    params = [
        ("q", f"title:({terms}) AND mediatype:(movies)"),
        ("fl[]", "identifier"),
        ("fl[]", "title"),
        ("fl[]", "year"),
        ("fl[]", "btih"),
        ("fl[]", "item_size"),
        ("rows", str(min(max_items * 3, 100))),
        ("page", "1"),
        ("output", "json"),
        ("sort[]", "downloads desc"),
    ]
    resp = HTTP.get("https://archive.org/advancedsearch.php", params=params, timeout=TIMEOUT)
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code}")
    payload = resp.json()
    response = payload.get("response") if isinstance(payload, dict) else None
    docs = response.get("docs") if isinstance(response, dict) else None
    if not isinstance(docs, list):
        return []

    out: List[Dict[str, Any]] = []
    seen = set()
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        info_hash = extract_infohash(str(doc.get("btih") or ""))
        if not info_hash or info_hash in seen:
            continue
        identifier = str(doc.get("identifier") or "").strip()
        title = " ".join(str(doc.get("title") or identifier).split())
        year = str(doc.get("year") or "").strip()
        if year and year not in title:
            title = f"{title} ({year})"
        item = _torrent_candidate(
            "Internet Archive",
            title,
            info_hash,
            size_bytes=doc.get("item_size"),
            url=f"https://archive.org/details/{identifier}" if identifier else "",
        )
        if not item:
            continue
        seen.add(info_hash)
        out.append(item)
        if len(out) >= max_items:
            break
    return out


def search_animetosho_feed(
    query: str,
    *,
    only_nzb: bool = False,
    limit: int = 25,
) -> List[Dict[str, Any]]:
    """Query AnimeTosho JSON feed (returns Torrents and/or NZBs with no API key)."""
    clean_q = " ".join(str(query or "").split())[:160]
    if len(clean_q) < 2:
        return []
    params: Dict[str, Any] = {"q": clean_q}
    if only_nzb:
        params["only_nzb"] = 1
    resp = HTTP.get("https://feed.animetosho.org/json", params=params, timeout=TIMEOUT)
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code}")
    rows = resp.json() or []
    if not isinstance(rows, list):
        return []
    out: List[Dict[str, Any]] = []
    for entry in rows[:max(1, min(int(limit), 50))]:
        if not isinstance(entry, dict):
            continue
        title = entry.get("title") or entry.get("torrent_name") or ""
        size_val = entry.get("total_size") or entry.get("size")
        if only_nzb:
            nzb_url = str(entry.get("nzb_url") or "").strip()
            if not nzb_url:
                continue
            ts = entry.get("timestamp")
            published = ""
            if isinstance(ts, (int, float)) and ts > 0:
                from datetime import datetime, timezone
                published = datetime.fromtimestamp(float(ts), timezone.utc).isoformat(timespec="seconds")
            nzb_item = _nzb_candidate(
                "animetosho",
                "AnimeTosho NZB",
                title,
                nzb_url=nzb_url,
                nzb_item_id=nzb_url,
                size_bytes=size_val,
                published=published,
            )
            if nzb_item:
                out.append(nzb_item)
        else:
            ih = entry.get("info_hash") or ""
            magnet = str(entry.get("magnet_uri") or "").strip()
            item = _torrent_candidate(
                "AnimeTosho",
                title,
                ih,
                magnet=magnet,
                seeders=entry.get("seeders"),
                leechers=entry.get("leechers"),
                size_bytes=size_val,
                url=str(entry.get("link") or "https://animetosho.org/"),
            )
            if item:
                out.append(item)
    return out


def search_comet_stremio(
    stremio_id: str,
    *,
    media_type: str = "movie",
    season: Optional[int] = None,
    episode: Optional[int] = None,
    fallback_title: str = "",
    torbox_api_key: str = "",
) -> List[Dict[str, Any]]:
    """Best-effort Comet lookup, using a configured TorBox service when available."""
    sid = str(stremio_id or "").strip()
    if not sid:
        return []
    if media_type == "series":
        target = f"{sid}:{int(season or 1)}:{int(episode or 1)}"
    else:
        target = sid
    # Comet stores provider credentials in the per-user Base64 config path.
    # The public unconfigured endpoint cannot query TorBox and may return 403.
    api_key = str(torbox_api_key or "").strip()
    if api_key:
        config = {
            "debridServices": [{"service": "torbox", "apiKey": api_key}],
            "enableTorrent": False,
        }
        config_b64 = base64.b64encode(
            json.dumps(config, separators=(",", ":")).encode("utf-8")
        ).decode("ascii")
        path_prefix = f"/{config_b64}"
    else:
        path_prefix = ""
    url = f"https://comet.elfhosted.com{path_prefix}/stream/{media_type}/{target}.json"
    resp = HTTP.get(url, timeout=TIMEOUT)
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code}")
    streams = (resp.json() or {}).get("streams") or []
    out: List[Dict[str, Any]] = []
    for st in streams[:15]:
        if not isinstance(st, dict):
            continue
        ih = st.get("infoHash") or ""
        detail = str(st.get("title") or st.get("description") or st.get("name") or fallback_title or sid)
        seeds_m = re.search(r"(?:👤|seeds?:?)\s*(\d+)", detail, re.I)
        size_m = re.search(r"(?:💾|size:?)\s*([\d.,]+\s*[KMGT]i?B)", detail, re.I)
        item = _torrent_candidate(
            "Comet",
            detail.split("\n")[0],
            ih,
            seeders=seeds_m.group(1) if seeds_m else None,
            size_bytes=size_m.group(1) if size_m else None,
            episode=episode if media_type == "series" else None,
        )
        if item:
            out.append(item)
    return out


# --------------------------------------------------------------------------- #
# Configured Newznab / Prowlarr Bridges
# --------------------------------------------------------------------------- #


def _feed_text(node: Any, *names: str) -> str:
    for name in names:
        tag = feed_tag(node, name)
        if tag is None:
            continue
        text = " ".join(tag.get_text(" ", strip=True).split())
        if text:
            return text
    return ""


def search_newznab(
    query: str,
    *,
    category: str = "general_movie",
    limit: int = 20,
    base_url: str = "",
    api_key: str = "",
    want: str = "auto",
) -> List[Dict[str, Any]]:
    """Query a configured Newznab or Torznab endpoint (Jackett compatible).

    Credentials come from the caller, which reads them from the server settings.
    Torrent hits are normalized to infohashes; Usenet hits carry only an opaque
    item id so the NZB is fetched server-side with the configured API key.
    """
    clean_q = " ".join(str(query or "").split())[:160]
    if len(clean_q) < 2:
        return []
    base, err = normalize_indexer_base_url(base_url)
    key = sanitize_api_key(api_key)
    if err or not base or not key:
        return []
    want = str(want or "auto").lower()
    params: Dict[str, Any] = {
        "t": "search",
        "q": clean_q,
        "apikey": key,
        "o": "json",
        "limit": max(1, min(int(limit), _MAX_CONFIGURED_RESULTS)),
    }
    cat = _NEWZNAB_CAT_MAP.get(str(category or "").lower())
    if cat:
        params["cat"] = cat

    resp = HTTP.get(_newznab_endpoint(base), params=params, timeout=_CONFIGURED_TIMEOUT, stream=True)
    try:
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")
        body = _read_limited_bytes(resp)
    finally:
        resp.close()

    try:
        payload = json.loads(body or b"{}")
    except Exception as exc:
        raise RuntimeError("Newznab response is not valid JSON.") from exc
    channel = payload.get("channel") if isinstance(payload, dict) else None
    items = channel.get("item") if isinstance(channel, dict) else None
    if not items and isinstance(payload, dict):
        items = payload.get("item")
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        return []

    out: List[Dict[str, Any]] = []
    # Torznab feeds can mix torrent hits that carry no infohash with Usenet
    # items, so scan past unusable entries instead of slicing the first page.
    for item in items:
        if len(out) >= _MAX_CONFIGURED_RESULTS:
            break
        if not isinstance(item, dict):
            continue
        title = " ".join(str(item.get("title") or "").split())
        if not title:
            continue
        enclosure = item.get("enclosure")
        enc: Dict[str, Any] = {}
        if isinstance(enclosure, dict):
            enc = enclosure.get("@attributes") if isinstance(enclosure.get("@attributes"), dict) else enclosure
        enc_url = str(enc.get("url") or "")
        enc_type = str(enc.get("type") or "")
        link = str(item.get("link") or "")
        magnet = str(
            _newznab_attr(item, "magneturl")
            or item.get("magneturl")
            or item.get("magnet")
            or ""
        ).strip()
        info_hash = extract_infohash(str(_newznab_attr(item, "infohash") or item.get("infohash") or ""))
        if not info_hash and magnet:
            info_hash = extract_infohash(magnet)
        size = (
            item.get("size")
            or _newznab_attr(item, "size")
            or enc.get("length")
        )
        published = str(item.get("pubDate") or item.get("publishdate") or item.get("published") or "").strip()

        torrent_like = bool(
            info_hash
            or magnet
            or "bittorrent" in enc_type.lower()
            or ".torrent" in (enc_url + link).lower()
        )
        if torrent_like:
            if want == "nzb" or not info_hash:
                continue
            item_row = _torrent_candidate(
                _CONFIGURE_LABELS["newznab"],
                title,
                info_hash,
                magnet=magnet,
                seeders=_newznab_attr(item, "seeders"),
                leechers=_newznab_attr(item, "peers") or _newznab_attr(item, "leechers"),
                size_bytes=size,
                url=link or enc_url,
            )
            if item_row:
                item_row["published"] = published
                out.append(item_row)
            continue

        if want == "torrent":
            continue
        item_id = _newznab_item_id(item)
        if not _is_safe_nzb_item_id(item_id):
            continue
        nzb_row = _nzb_candidate(
            "newznab",
            _CONFIGURE_LABELS["newznab"],
            title,
            nzb_item_id=item_id,
            size_bytes=size,
            published=published,
        )
        if nzb_row:
            out.append(nzb_row)
    return out


def _prowlarr_search_type(
    category: str,
    search_type: str,
    season: Optional[int],
    episode: Optional[int],
    year: Optional[int],
) -> str:
    """Pick the Newznab/Prowlarr search type the query actually represents."""
    explicit = str(search_type or "").strip().lower()
    if explicit in ("search", "tvsearch", "movie", "music", "book"):
        return explicit
    if str(category or "").strip().lower() in ("anime", "donghua"):
        # Anime releases follow "Show - 02" naming, so a seasonal filter loses hits.
        return "search"
    if season:
        return "tvsearch"
    if year and str(category or "").strip().lower() == "general_movie":
        return "movie"
    return "search"


def _prowlarr_cache_key(
    base: str, api_key: str, params: Dict[str, Any]
) -> Tuple[Any, ...]:
    """Cache key that never stores the API key itself, only a digest.

    The key describes the upstream request (query, search type, categories,
    limit); ``want`` is not part of it because filtering torrents/Usenet rows
    happens locally on the cached release list.
    """
    return (
        base,
        hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16],
        str(params.get("query") or "").lower(),
        params.get("type"),
        params.get("season"),
        params.get("ep"),
        params.get("year"),
        tuple(params.get("categories") or ()),
        params.get("limit"),
    )


def _prowlarr_inflight(key: Tuple[Any, ...]) -> threading.Lock:
    """Per-request lock so concurrent identical searches make one HTTP call."""
    with _PROWLARR_INFLIGHT_LOCK:
        lock = _PROWLARR_INFLIGHT.get(key)
        if lock is None:
            if len(_PROWLARR_INFLIGHT) >= _PROWLARR_CACHE_MAX * 2:
                _PROWLARR_INFLIGHT.clear()
            lock = threading.Lock()
            _PROWLARR_INFLIGHT[key] = lock
        return lock


def _prowlarr_cache_get(key: Tuple[Any, ...]) -> Optional[List[Dict[str, Any]]]:
    if _PROWLARR_CACHE_TTL <= 0:
        return None
    now = time.monotonic()
    with _PROWLARR_CACHE_LOCK:
        hit = _PROWLARR_CACHE.get(key)
        if not hit:
            return None
        expires_at, releases = hit
        if expires_at <= now:
            _PROWLARR_CACHE.pop(key, None)
            return None
    # Each caller builds fresh normalized rows from the raw releases, so
    # decorating a row (`cached`, `source_card`) cannot leak into the cache.
    return list(releases)


def _prowlarr_cache_put(key: Tuple[Any, ...], releases: List[Dict[str, Any]]) -> None:
    if _PROWLARR_CACHE_TTL <= 0:
        return
    now = time.monotonic()
    with _PROWLARR_CACHE_LOCK:
        expired = [k for k, (expires_at, _) in _PROWLARR_CACHE.items() if expires_at <= now]
        for expired_key in expired:
            _PROWLARR_CACHE.pop(expired_key, None)
        if len(_PROWLARR_CACHE) >= _PROWLARR_CACHE_MAX:
            oldest = min(_PROWLARR_CACHE, key=lambda k: _PROWLARR_CACHE[k][0])
            _PROWLARR_CACHE.pop(oldest, None)
        _PROWLARR_CACHE[key] = (now + _PROWLARR_CACHE_TTL, list(releases))


def search_prowlarr(
    query: str,
    *,
    category: str = "general_movie",
    limit: int = 20,
    base_url: str = "",
    api_key: str = "",
    want: str = "auto",
    search_type: str = "",
    season: Optional[int] = None,
    episode: Optional[int] = None,
    year: Optional[int] = None,
    exclude_categories: Optional[Any] = None,
    include_unhashed_torrents: bool = False,
    timeout_s: Optional[float] = None,
) -> "ProviderRows":
    """Query a configured Prowlarr instance for torrent and Usenet releases."""
    clean_q = " ".join(str(query or "").split())[:160]
    if len(clean_q) < 2:
        return ProviderRows()
    base, err = normalize_indexer_base_url(base_url)
    key = sanitize_api_key(api_key)
    if err or not base or not key:
        return ProviderRows()
    want = str(want or "auto").lower()
    stype = _prowlarr_search_type(category, search_type, season, episode, year)

    effective_cap = max(1, min(int(limit or 20), 500))
    if timeout_s is None:
        req_timeout = _CONFIGURED_TIMEOUT
    elif float(timeout_s) <= 0:
        req_timeout = (5, None)
    else:
        req_timeout = (5, max(10.0, float(timeout_s)))
    params: Dict[str, Any] = {
        "query": clean_q,
        "type": stype,
        "limit": effective_cap,
        "offset": 0,
    }
    excluded_cat_ids: set = set()
    for raw_cat in (exclude_categories or []):
        try:
            excluded_cat_ids.add(int(raw_cat))
        except (TypeError, ValueError):
            continue
    cats = _PROWLARR_CAT_MAP.get(str(category or "").lower())
    if cats:
        filtered_cats = [c for c in cats if c not in excluded_cat_ids] if excluded_cat_ids else list(cats)
        if filtered_cats:
            params["categories"] = filtered_cats
    if stype == "tvsearch":
        if season:
            params["season"] = int(season)
        if episode:
            params["ep"] = int(episode)
    elif stype == "movie" and year:
        params["year"] = int(year)

    cache_key = _prowlarr_cache_key(base, key, params)
    releases = _prowlarr_cache_get(cache_key)
    cache_hit = releases is not None
    if not cache_hit:
        # Stage-2 availability runs the torrent and NZB searchers side by side,
        # so the second caller waits for the first response instead of issuing
        # the same Prowlarr request again.
        with _prowlarr_inflight(cache_key):
            releases = _prowlarr_cache_get(cache_key)
            cache_hit = releases is not None
            if not cache_hit:
                resp = HTTP.get(
                    f"{base}/api/v1/search",
                    params=params,
                    headers={"X-Api-Key": key, "Accept": "application/json"},
                    timeout=req_timeout,
                    stream=True,
                )
                try:
                    if resp.status_code != 200:
                        raise RuntimeError(f"HTTP {resp.status_code}")
                    body = _read_limited_bytes(resp)
                finally:
                    resp.close()
                try:
                    parsed = json.loads(body or b"[]")
                except Exception as exc:
                    raise RuntimeError("Prowlarr response is not valid JSON.") from exc
                if not isinstance(parsed, list):
                    return ProviderRows()
                releases = parsed
                _prowlarr_cache_put(cache_key, releases)

    out: List[Dict[str, Any]] = []
    seen_hashes: set = set()
    seen_nzbs: set = set()
    raw_by_indexer: Dict[str, int] = {}
    used_by_indexer: Dict[str, int] = {}
    skipped_without_hash = 0
    # Prowlarr merges every enabled indexer, and some torrent indexers return
    # releases with only a download URL (no infohash). Those are skipped below,
    # so do not cap the input slice: keep scanning until enough usable rows are
    # collected, otherwise a page dominated by download-only hits hides every
    # usable row behind it.
    for release in releases:
        if len(out) >= effective_cap:
            break
        if not isinstance(release, dict):
            continue
        if excluded_cat_ids:
            rel_cats = release.get("categories") or []
            rel_cat_ids: set = set()
            if isinstance(rel_cats, list):
                for rc in rel_cats:
                    try:
                        val = rc.get("id") if isinstance(rc, dict) else rc
                        if val is not None:
                            rel_cat_ids.add(int(val))
                    except (TypeError, ValueError):
                        continue
            if rel_cat_ids & excluded_cat_ids:
                continue
        indexer_name = str(
            release.get("indexer") or release.get("indexerName") or ""
        ).strip() or _CONFIGURE_LABELS["prowlarr"]
        raw_by_indexer[indexer_name] = raw_by_indexer.get(indexer_name, 0) + 1
        title = " ".join(str(release.get("title") or "").split())
        if not title:
            continue
        protocol = str(release.get("protocol") or "").strip().lower()
        magnet = str(release.get("magnetUrl") or release.get("magnet_url") or "").strip()
        info_hash = extract_infohash(str(release.get("infoHash") or release.get("info_hash") or ""))
        if not info_hash and magnet:
            info_hash = extract_infohash(magnet)
        size = release.get("size")
        published = str(release.get("publishDate") or release.get("publish_date") or "").strip()

        if protocol == "torrent" or (protocol != "usenet" and info_hash):
            if not info_hash:
                if not include_unhashed_torrents or want == "nzb":
                    skipped_without_hash += 1
                    continue
                unhashed_url = str(release.get("infoUrl") or release.get("guid") or "")
                dedupe_key = f"unhashed:{title.lower()}|{indexer_name.lower()}"
                if dedupe_key in seen_hashes:
                    continue
                seen_hashes.add(dedupe_key)
                out.append({
                    "kind": "torrent",
                    "source": "prowlarr",
                    "indexer": _CONFIGURE_LABELS["prowlarr"],
                    "title": title,
                    "seeders": release.get("seeders") if isinstance(release.get("seeders"), int) else None,
                    "leechers": release.get("leechers") if isinstance(release.get("leechers"), int) else None,
                    "size_bytes": size,
                    "url": unhashed_url,
                    "published": published,
                    "prowlarr_indexer": indexer_name,
                })
                used_by_indexer[indexer_name] = used_by_indexer.get(indexer_name, 0) + 1
                continue
            if want == "nzb" or info_hash in seen_hashes:
                continue
            item_row = _torrent_candidate(
                _CONFIGURE_LABELS["prowlarr"],
                title,
                info_hash,
                magnet=magnet,
                seeders=release.get("seeders"),
                leechers=release.get("leechers"),
                size_bytes=size,
                url=str(release.get("infoUrl") or release.get("guid") or ""),
            )
            if item_row:
                seen_hashes.add(info_hash)
                item_row["published"] = published
                item_row["prowlarr_indexer"] = indexer_name
                used_by_indexer[indexer_name] = used_by_indexer.get(indexer_name, 0) + 1
                out.append(item_row)
            continue

        if want == "torrent":
            continue
        item_path = _prowlarr_item_path(release.get("downloadUrl") or release.get("download_url") or "")
        if not _is_safe_nzb_item_id(item_path) or item_path in seen_nzbs:
            continue
        nzb_row = _nzb_candidate(
            "prowlarr",
            _CONFIGURE_LABELS["prowlarr"],
            title,
            nzb_item_id=item_path,
            size_bytes=size,
            published=published,
        )
        if nzb_row:
            seen_nzbs.add(item_path)
            nzb_row["prowlarr_indexer"] = indexer_name
            used_by_indexer[indexer_name] = used_by_indexer.get(indexer_name, 0) + 1
            out.append(nzb_row)

    # Prowlarr returns releases in indexer order, which mixes a dead 0-seeder
    # row in front of a healthy one. Torrents go by seeders, Usenet by date.
    torrents = [row for row in out if row.get("kind") == "torrent"]
    usenet = [row for row in out if row.get("kind") != "torrent"]
    torrents.sort(
        key=lambda row: (
            row.get("seeders") if isinstance(row.get("seeders"), int) else -1,
            row.get("size") or 0,
        ),
        reverse=True,
    )
    usenet.sort(key=lambda row: str(row.get("published") or ""), reverse=True)
    ordered = torrents + usenet

    stats = {
        "type": stype,
        "raw_releases": len(releases),
        "raw_by_indexer": raw_by_indexer,
        "indexers": used_by_indexer,
        "indexer_count": len(used_by_indexer),
        "skipped_without_hash": skipped_without_hash,
        "cached": cache_hit,
    }
    return ProviderRows(ordered, stats)


def search_nzbfinder(
    query: str,
    *,
    category: str = "general_movie",
    limit: int = 20,
    api_key: str = "",
    want: str = "nzb",
) -> List[Dict[str, Any]]:
    """Query NZBFinder's Newznab-compatible RSS API for Usenet releases.

    NZBFinder speaks XML only (``o=json`` is rejected), so this adapter parses
    the RSS/Newznab feed and keeps the API key server-side. The browser receives
    only an opaque item id, never a download URL that carries the key.
    """
    clean_q = " ".join(str(query or "").split())[:160]
    if len(clean_q) < 2:
        return []
    key = sanitize_api_key(api_key)
    if not key:
        return []
    if str(want or "nzb").lower() == "torrent":
        return []

    params: Dict[str, Any] = {
        "t": "search",
        "q": clean_q,
        "apikey": key,
        "limit": max(1, min(int(limit), 50)),
        "extended": 1,
    }
    cat = _NEWZNAB_CAT_MAP.get(str(category or "").lower())
    if cat:
        params["cat"] = cat
    resp = HTTP.get(f"{_NZBFINDER_BASE}/api", params=params, timeout=TIMEOUT, stream=True)
    try:
        if resp.status_code in (401, 403):
            raise ValueError(
                f"HTTP {resp.status_code} NZBFinder rejected the API key; "
                "NZBFinder keys only work on premium accounts."
            )
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")
        body = _read_limited_bytes(resp)
    finally:
        resp.close()

    soup = parse_feed(body)
    out: List[Dict[str, Any]] = []
    for item in soup.find_all("item")[: _MAX_CONFIGURED_RESULTS]:
        title = " ".join(_feed_text(item, "title").split())
        if not title:
            continue
        item_id = _nzbfinder_item_id(item)
        if not _is_safe_nzb_item_id(item_id):
            continue
        enclosure = item.find("enclosure")
        size = enclosure.get("length") if enclosure else None
        size = _rss_attr(item, "size") or _rss_attr(item, "usenetrage") or _rss_attr(item, "filesize") or size
        published = _feed_text(item, "pubDate", "pubdate")
        nzb_row = _nzb_candidate(
            "nzbfinder",
            _CONFIGURE_LABELS["nzbfinder"],
            title,
            nzb_item_id=item_id,
            size_bytes=size,
            published=published,
        )
        if nzb_row:
            out.append(nzb_row)
    return out


def _nzbgeek_item_id(item: Dict[str, Any]) -> str:
    """Extract the opaque NZBGeek item id, never the key-bearing download URL."""
    for field in ("link", "guid"):
        raw = str(item.get(field) or "").strip()
        if not raw:
            continue
        try:
            params = parse_qsl(urlparse(raw).query, keep_blank_values=True)
        except Exception:
            params = []
        for name, value in params:
            if name.lower() == "id" and value:
                return value
    return ""


def search_nzbgeek(
    query: str,
    *,
    category: str = "general_movie",
    limit: int = 20,
    api_key: str = "",
) -> List[Dict[str, Any]]:
    """Query NZBGeek's Newznab JSON API (premium) and normalize rows.

    Only an opaque item id reaches the caller: the download URL embeds the API
    key, so it is never stored in a row the browser can read.
    """
    clean_q = " ".join(str(query or "").split())[:160]
    key = sanitize_api_key(api_key)
    if len(clean_q) < 2 or not key:
        return []
    params: Dict[str, Any] = {
        "t": "search",
        "q": clean_q,
        "apikey": key,
        "o": "json",
        "limit": max(1, min(int(limit), _MAX_CONFIGURED_RESULTS)),
    }
    cat = _NEWZNAB_CAT_MAP.get(str(category or "").lower())
    if cat:
        params["cat"] = cat
    resp = HTTP.get(f"{_NZBGEEK_BASE}/api", params=params, timeout=TIMEOUT, stream=True)
    try:
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")
        body = _read_limited_bytes(resp)
    finally:
        resp.close()
    try:
        payload = json.loads(body or b"{}")
    except Exception as exc:
        raise RuntimeError("NZBGeek response is not valid JSON.") from exc
    channel = payload.get("channel") if isinstance(payload, dict) else None
    items = channel.get("item") if isinstance(channel, dict) else None
    if not items and isinstance(payload, dict):
        items = payload.get("item")
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        return []
    out: List[Dict[str, Any]] = []
    for entry in items[: _MAX_CONFIGURED_RESULTS]:
        if not isinstance(entry, dict):
            continue
        title = " ".join(str(entry.get("title") or "").split())
        item_id = _nzbgeek_item_id(entry)
        if not title or not _is_safe_nzb_item_id(item_id):
            continue
        size = entry.get("size")
        for attr in entry.get("attr") or []:
            if not isinstance(attr, dict):
                continue
            inner = attr.get("@attributes") if isinstance(attr.get("@attributes"), dict) else attr
            if str(inner.get("name") or "").strip().lower() in ("size", "usenetrage", "filesize"):
                size = inner.get("value") or size
        published = str(entry.get("pubDate") or entry.get("publishdate") or "").strip()
        nzb_row = _nzb_candidate(
            "nzbgeek",
            _CONFIGURE_LABELS["nzbgeek"],
            title,
            nzb_item_id=item_id,
            size_bytes=size,
            published=published,
        )
        if nzb_row:
            out.append(nzb_row)
    return out


def _json_attr_value(entry: Dict[str, Any], names: Tuple[str, ...]) -> Any:
    """Read the first Newznab attribute value from a JSON item, if present.

    NZBGeek emits ``attr`` entries shaped ``{"@attributes": {"name", "value"}}``
    while DrunkenSlug emits ``newznab:attr`` entries shaped ``{"_name", "_value"}``.
    """
    wanted = {name.lower() for name in names}
    attrs = entry.get("attr") or entry.get("attributes") or entry.get("newznab:attr") or []
    if isinstance(attrs, dict):
        attrs = [attrs]
    if not isinstance(attrs, list):
        return None
    for attr in attrs:
        if not isinstance(attr, dict):
            continue
        inner = attr.get("@attributes") if isinstance(attr.get("@attributes"), dict) else attr
        name = inner.get("name") if inner.get("name") is not None else inner.get("_name")
        if str(name or "").strip().lower() in wanted:
            value = inner.get("value")
            if value in (None, ""):
                value = inner.get("_value")
            if value not in (None, ""):
                return value
    return None


def _drunkenslug_item_id(entry: Dict[str, Any]) -> str:
    """Extract DrunkenSlug's opaque release hash, never its token-bearing link.

    DrunkenSlug's item id is the release hash in ``/details/<hash>`` or
    ``/getnzb/<hash>.nzb``. The ``link`` field also carries an account token in
    its query string, so it is never copied into a row.
    """
    guid = entry.get("guid")
    guid_text = ""
    if isinstance(guid, dict):
        guid_text = str(guid.get("text") or guid.get("#text") or "").strip()
    elif guid:
        guid_text = str(guid).strip()
    for raw in (guid_text, str(entry.get("link") or "").strip()):
        if not raw:
            continue
        path = urlparse(raw).path or ""
        for marker in ("/details/", "/getnzb/"):
            if marker in path:
                tail = path.split(marker, 1)[-1].split("/")[0]
                if tail.lower().endswith(".nzb"):
                    tail = tail[:-4]
                if _is_safe_nzb_item_id(tail):
                    return tail
    return _nzbgeek_item_id(entry)


def _drunkenslug_json_rows(payload: Any, limit: int) -> List[Dict[str, Any]]:
    channel = payload.get("channel") if isinstance(payload, dict) else None
    items = channel.get("item") if isinstance(channel, dict) else None
    if not items and isinstance(payload, dict):
        items = payload.get("item")
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        return []
    out: List[Dict[str, Any]] = []
    for entry in items[:limit]:
        if not isinstance(entry, dict):
            continue
        title = " ".join(str(entry.get("title") or "").split())
        item_id = _drunkenslug_item_id(entry)
        if not title or not _is_safe_nzb_item_id(item_id):
            continue
        enclosure = entry.get("enclosure") if isinstance(entry.get("enclosure"), dict) else {}
        size = entry.get("size") or enclosure.get("_length") or enclosure.get("length")
        for name in ("size", "usenetrage", "filesize"):
            value = _json_attr_value(entry, (name,))
            if value is not None:
                size = value
                break
        row = _nzb_candidate(
            "drunkenslug",
            _CONFIGURE_LABELS["drunkenslug"],
            title,
            nzb_item_id=item_id,
            size_bytes=size,
            published=str(entry.get("pubDate") or entry.get("publishdate") or "").strip(),
        )
        if not row:
            continue
        category = entry.get("category")
        if isinstance(category, list):
            category = category[0] if category else ""
        if isinstance(category, dict):
            category = category.get("name") or category.get("text") or ""
        if category:
            row["category"] = " ".join(str(category).split())[:80]
        grabs = _json_attr_value(entry, ("grabs", "grabs_count"))
        if grabs is None:
            grabs = entry.get("grabs")
        try:
            if grabs not in (None, ""):
                row["grabs"] = max(0, int(str(grabs).strip()))
        except (TypeError, ValueError):
            pass
        out.append(row)
    return out


def _rss_link_text(item: Any) -> str:
    """Read an RSS ``<link>`` value.

    BeautifulSoup's XML builder treats ``link`` as an empty element, so the URL
    that follows it becomes a tail string instead of the tag's text. Atom feeds
    keep theirs in ``href``. Both shapes must resolve to the same value.
    """
    node = feed_tag(item, "link")
    if node is None:
        return ""
    href = node.get("href")
    if href:
        return " ".join(str(href).split())
    text = " ".join(node.get_text(" ", strip=True).split())
    if text:
        return text
    sibling = getattr(node, "next_sibling", None)
    if sibling is not None and getattr(sibling, "name", None) is None:
        return " ".join(str(sibling).split())
    return ""


def _rss_nzb_item_id(item: Any) -> str:
    """Read an opaque Newznab item id from an RSS item's link or guid."""
    link = _rss_link_text(item)
    if link:
        try:
            for name, value in parse_qsl(urlparse(link).query, keep_blank_values=True):
                if name.lower() == "id" and value:
                    return value
        except Exception:
            pass
    guid = _feed_text(item, "guid")
    if not guid:
        return ""
    parsed = urlparse(guid)
    if parsed.scheme in ("http", "https"):
        path = (parsed.path or "").rstrip("/")
        if "/details/" in path:
            return path.split("/details/", 1)[-1].split("/")[0]
        return path.rsplit("/", 1)[-1] if path else ""
    return guid


def _drunkenslug_rss_rows(body: bytes, limit: int) -> List[Dict[str, Any]]:
    soup = parse_feed(body)
    out: List[Dict[str, Any]] = []
    for item in soup.find_all("item")[:limit]:
        title = " ".join(_feed_text(item, "title").split())
        item_id = _rss_nzb_item_id(item)
        if not title or not _is_safe_nzb_item_id(item_id):
            continue
        enclosure = item.find("enclosure")
        size = enclosure.get("length") if enclosure else None
        size = _rss_attr(item, "size") or _rss_attr(item, "usenetrage") or _rss_attr(item, "filesize") or size
        row = _nzb_candidate(
            "drunkenslug",
            _CONFIGURE_LABELS["drunkenslug"],
            title,
            nzb_item_id=item_id,
            size_bytes=size,
            published=_feed_text(item, "pubDate", "pubdate"),
        )
        if row:
            out.append(row)
    return out


def _caps_attr(tag: str, name: str) -> str:
    """Read one double-quoted XML attribute from a tag snippet."""
    match = re.search(rf'\b{re.escape(name)}\s*=\s*"([^"]*)"', tag or "", re.I)
    return match.group(1).strip() if match else ""


def _collect_caps_ids(node: Any, ids: set) -> None:
    """Collect Newznab category ids from a JSON caps tree."""
    if isinstance(node, dict):
        for key, value in node.items():
            if str(key).lower() in ("id", "_id", "categoryid", "category_id"):
                try:
                    ids.add(int(str(value).strip()))
                except (TypeError, ValueError):
                    pass
            else:
                _collect_caps_ids(value, ids)
    elif isinstance(node, list):
        for entry in node:
            _collect_caps_ids(entry, ids)


def _drunkenslug_caps_facts(body: bytes) -> Dict[str, Any]:
    """Parse server/version/page-limit/XXX from a Newznab caps response.

    DrunkenSlug answers JSON when asked, but the parser also reads XML so a
    proxy that ignores ``o=json`` still fills the status box.
    """
    facts: Dict[str, Any] = {"server": "", "version": "", "limit": None, "xxx": None}
    text = (body or b"")[:65536].decode("utf-8", "replace")
    server_tag = re.search(r"<server\b[^>]*>", text, re.I)
    if server_tag:
        facts["server"] = _caps_attr(server_tag.group(0), "title")
        facts["version"] = _caps_attr(server_tag.group(0), "version")
    limits_tag = re.search(r"<limits\b[^>]*>", text, re.I)
    if limits_tag:
        raw_max = _caps_attr(limits_tag.group(0), "max")
        if raw_max.isdigit():
            facts["limit"] = int(raw_max)
    ids = {
        int(match.group(1))
        for match in re.finditer(r'<category\b[^>]*\bid="(\d{2,5})"', text, re.I)
    }
    if not facts["server"] or not ids or facts["limit"] is None:
        try:
            payload = json.loads(body or b"{}")
        except Exception:
            payload = None
        if isinstance(payload, dict):
            caps = payload.get("caps") if isinstance(payload.get("caps"), dict) else payload
            server = caps.get("server") if isinstance(caps, dict) else None
            if isinstance(server, dict):
                # DrunkenSlug's JSON uses underscore-prefixed keys:
                # _title "DS", _strapline "DrunkenSlug", _appversion "0.8.21.0".
                if not facts["server"]:
                    facts["server"] = str(
                        server.get("_strapline") or server.get("strapline")
                        or server.get("_title") or server.get("title") or ""
                    ).strip()
                if not facts["version"]:
                    facts["version"] = str(
                        server.get("_appversion") or server.get("appversion")
                        or server.get("_version") or server.get("version") or ""
                    ).strip()
            limits = caps.get("limits") if isinstance(caps, dict) else None
            if isinstance(limits, dict) and facts["limit"] is None:
                try:
                    facts["limit"] = int(str(limits.get("_max") or limits.get("max")).strip())
                except (TypeError, ValueError):
                    pass
            _collect_caps_ids(payload, ids)
    if ids:
        facts["xxx"] = any(6000 <= cid <= 6099 for cid in ids)
    facts["server"] = facts["server"][:80]
    facts["version"] = facts["version"][:40]
    return facts


def reset_drunkenslug_caps() -> None:
    """Drop the cached caps (tests and an explicit retry)."""
    with _DRUNKENSLUG_CAPS_LOCK:
        _DRUNKENSLUG_CAPS_CACHE["at"] = 0.0
        _DRUNKENSLUG_CAPS_CACHE["value"] = None


def drunkenslug_caps(force: bool = False) -> Dict[str, Any]:
    """Public Newznab caps for the DrunkenSlug Discovery tab.

    The caps endpoint needs no key, so the tab can describe the indexer even
    before the user saves one. The API key is never sent or returned here.
    """
    now = time.monotonic()
    with _DRUNKENSLUG_CAPS_LOCK:
        cached = _DRUNKENSLUG_CAPS_CACHE.get("value")
        if (
            not force
            and cached is not None
            and now - float(_DRUNKENSLUG_CAPS_CACHE.get("at") or 0) < _DRUNKENSLUG_CAPS_TTL
        ):
            return dict(cached)
    result: Dict[str, Any] = {
        "ok": False, "server": "", "version": "", "limit": None, "xxx": None, "error": "",
    }
    try:
        resp = HTTP.get(
            f"{_DRUNKENSLUG_BASE}/api",
            params={"t": "caps", "o": "json"},
            timeout=TIMEOUT,
        )
        try:
            if getattr(resp, "status_code", 0) != 200:
                raise RuntimeError(f"HTTP {getattr(resp, 'status_code', 0)}")
            body = getattr(resp, "content", b"") or b""
        finally:
            close = getattr(resp, "close", None)
            if callable(close):
                close()
        result.update(_drunkenslug_caps_facts(body))
        result["ok"] = True
    except Exception:
        result["error"] = "Could not read DrunkenSlug caps."
    with _DRUNKENSLUG_CAPS_LOCK:
        _DRUNKENSLUG_CAPS_CACHE["at"] = now
        _DRUNKENSLUG_CAPS_CACHE["value"] = dict(result)
    return dict(result)


def _drunkenslug_positive_int(value: Any, upper: int) -> Optional[int]:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    if number < 1 or number > upper:
        return None
    return number


def _drunkenslug_category_ids(value: Any) -> List[str]:
    """Normalize an explicit category filter to Newznab's comma-separated list."""
    if value is None:
        return []
    if isinstance(value, str):
        parts: List[Any] = value.replace(",", " ").split()
    else:
        try:
            parts = list(value)
        except TypeError:
            return []
    ids: List[str] = []
    for part in parts:
        text = str(part or "").strip()
        if not text.isdigit() or not (2 <= len(text) <= 5):
            continue
        if text not in ids:
            ids.append(text)
    return ids


def search_drunkenslug(
    query: str,
    *,
    category: str = "english_adult",
    category_ids: Optional[Iterable[Any]] = None,
    limit: int = 50,
    offset: int = 0,
    sort: str = "",
    api_key: str = "",
    search_type: str = "search",
    season: Optional[int] = None,
    episode: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Query DrunkenSlug's Newznab API and normalize rows.

    DrunkenSlug publishes only an opaque item id; the key-bearing download URL
    is never stored in the row, so the NZB is fetched server-side later. An
    empty query browses the category (used by the Browse DrunkenSlug chip and
    the adult surfaces); ``movie`` and ``tvsearch`` add the typed Newznab
    endpoints used by mainstream Film & Series discovery. ``category_ids``
    overrides the single-category lookup with a comma-separated filter, which
    is how the Browse new/older fetches narrow XXX to chosen subcategories.
    """
    clean_q = " ".join(str(query or "").split())[:160]
    key = sanitize_api_key(api_key)
    if not key or (clean_q and len(clean_q) < 2):
        return []
    try:
        start = max(0, int(offset))
    except (TypeError, ValueError):
        start = 0
    page = max(1, min(int(limit), _MAX_DRUNKENSLUG_RESULTS))
    search_kind = _DRUNKENSLUG_SEARCH_TYPES.get(
        str(search_type or "").strip().lower(), "search"
    )
    if search_kind != "search" and not clean_q:
        # Category browsing only exists on the plain search endpoint.
        search_kind = "search"
    params: Dict[str, Any] = {
        "t": search_kind,
        "apikey": key,
        "o": "json",
        "limit": page,
        "extended": 1,
    }
    if clean_q:
        params["q"] = clean_q
    if search_kind == "tvsearch":
        season_num = _drunkenslug_positive_int(season, 200)
        episode_num = _drunkenslug_positive_int(episode, 10000)
        if season_num is not None:
            params["season"] = season_num
        if episode_num is not None:
            params["ep"] = episode_num
    if start:
        params["offset"] = start
    # Newznab sorting is optional; an empty ``sort`` keeps DrunkenSlug's own
    # relevance/age default so a keyword search behaves like the website.
    sort_key = str(sort or "").strip().lower()
    if sort_key in {"age", "size", "grabs"}:
        params["sort"] = sort_key
        params["order"] = "desc"
    explicit_cats = _drunkenslug_category_ids(category_ids)
    if explicit_cats:
        params["cat"] = ",".join(explicit_cats)
    else:
        cat = _NEWZNAB_CAT_MAP.get(str(category or "").lower())
        if cat:
            params["cat"] = cat
    resp = HTTP.get(f"{_DRUNKENSLUG_BASE}/api", params=params, timeout=TIMEOUT, stream=True)
    try:
        if resp.status_code in (401, 403):
            raise ValueError(
                "DrunkenSlug rejected the API key (HTTP {0}). "
                "Copy the key from drunkenslug.com/apihelp and save it in Settings.".format(resp.status_code)
            )
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")
        body = _read_limited_bytes(resp)
    finally:
        resp.close()
    code, description = _newznab_error(body)
    if code:
        if code in (401, 403):
            raise ValueError(
                "DrunkenSlug rejected the API key (error {0}). "
                "Copy the key from drunkenslug.com/apihelp and save it in Settings.".format(code)
            )
        detail = f": {description}" if description else "."
        raise RuntimeError(f"DrunkenSlug returned error {code}{detail}")
    try:
        payload = json.loads(body or b"{}")
    except Exception:
        payload = None
    if isinstance(payload, dict):
        return _drunkenslug_json_rows(payload, page)
    try:
        return _drunkenslug_rss_rows(body, page)
    except Exception as exc:
        raise RuntimeError("Could not read the DrunkenSlug response.") from exc


def _int_from_node(node: Any) -> Optional[int]:
    if node is None:
        return None
    return parse_count(node.get_text(" ", strip=True))


def _fetch_1337x_search(mirror: str, query: str) -> List[Tuple[str, str, Any, Any, Any]]:
    url = f"{mirror}/search/{quote_plus(query)}/1/"
    resp = HTTP.get(url, timeout=TIMEOUT, stream=True)
    try:
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")
        body = _read_limited_bytes(resp)
    finally:
        resp.close()
    soup = BeautifulSoup(body, "html.parser")
    mirror_host = urlparse(mirror).hostname or ""
    rows: List[Tuple[str, str, Any, Any, Any]] = []
    for tr in soup.select("table.table-list tbody tr"):
        name_cell = tr.select_one("td.name")
        if name_cell is None:
            continue
        links = name_cell.select("a[href]")
        if not links:
            continue
        # The first anchor is an icon for some mirrors; the release title is the
        # second anchor, or the only one on simplified skins.
        link = links[1] if len(links) > 1 else links[0]
        href = str(link.get("href") or "").strip()
        title = " ".join(link.get_text(" ", strip=True).split())
        if not href or not title:
            continue
        detail_url = urljoin(f"{mirror}/", href)
        parsed = urlparse(detail_url)
        if parsed.hostname != mirror_host:
            continue
        size_node = tr.select_one("td.size")
        seed_node = tr.select_one("td.seeds")
        leech_node = tr.select_one("td.leeches")
        rows.append((
            detail_url,
            title,
            _int_from_node(seed_node),
            _int_from_node(leech_node),
            size_node.get_text(" ", strip=True) if size_node else None,
        ))
    return rows


def _fetch_1337x_infohash(detail_url: str) -> str:
    resp = HTTP.get(detail_url, timeout=TIMEOUT, stream=True)
    try:
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")
        body = _read_limited_bytes(resp)
    finally:
        resp.close()
    soup = BeautifulSoup(body, "html.parser")
    magnet = soup.select_one('a[href^="magnet:"]')
    if magnet is None:
        return ""
    return extract_infohash(str(magnet.get("href") or "")) or ""


def search_1337x_torrents(query: str, limit: int = 25) -> List[Dict[str, Any]]:
    """Query a 1337x mirror's HTML search and resolve detail magnets.

    1337x fronts every mirror with Cloudflare, so a 403 is surfaced as a normal
    provider error (and trips the breaker) instead of being reported as an empty
    result set. Only a handful of detail pages are fetched per search.
    """
    clean_q = " ".join(str(query or "").split())[:160]
    if len(clean_q) < 2:
        return []
    max_items = max(1, min(int(limit), 20))
    last_err: Optional[Exception] = None
    for mirror in _1337X_MIRRORS:
        try:
            rows = _fetch_1337x_search(mirror, clean_q)
        except Exception as exc:
            last_err = exc
            continue
        out: List[Dict[str, Any]] = []
        for detail_url, title, seeds, leech, size in rows[: min(max_items, _1337X_DETAIL_LIMIT)]:
            try:
                info_hash = _fetch_1337x_infohash(detail_url)
            except Exception:
                continue
            if not info_hash:
                continue
            item = _torrent_candidate(
                "1337x",
                title,
                info_hash,
                seeders=seeds,
                leechers=leech,
                size_bytes=size,
                url=detail_url,
            )
            if item:
                out.append(item)
        return out
    if last_err is not None:
        raise last_err
    return []


def search_anidex_torrents(query: str, limit: int = 25) -> List[Dict[str, Any]]:
    """Query AniDex's RSS feed for anime releases (infohash is in the feed)."""
    clean_q = " ".join(str(query or "").split())[:160]
    if len(clean_q) < 2:
        return []
    resp = HTTP.get(
        f"{_ANIDEX_BASE}/rss/",
        params={"q": clean_q, "s": "seeders", "o": "desc"},
        timeout=TIMEOUT,
        stream=True,
    )
    try:
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")
        body = _read_limited_bytes(resp)
    finally:
        resp.close()
    soup = parse_feed(body)
    out: List[Dict[str, Any]] = []
    for row in soup.find_all("item")[: max(1, min(int(limit), 50))]:
        title = _feed_text(row, "title")
        if not title:
            continue
        info_hash = _feed_text(row, "nyaa:infoHash", "infoHash", "info_hash")
        link = _feed_text(row, "link")
        magnet = _feed_text(row, "magnet")
        if not magnet and "urn:btih:" in link.lower():
            magnet = link
        if not info_hash and magnet:
            info_hash = extract_infohash(magnet) or ""
        if not info_hash:
            continue
        item = _torrent_candidate(
            "AniDex",
            title,
            info_hash,
            magnet=magnet,
            seeders=_feed_text(row, "nyaa:seeders", "seeders"),
            leechers=_feed_text(row, "nyaa:leechers", "leechers"),
            size_bytes=_feed_text(row, "nyaa:size", "size"),
            url=link if link.startswith("http") else "",
        )
        if item:
            item["published"] = _feed_text(row, "pubDate", "pubdate")
            out.append(item)
    return out


def search_btdigg_torrents(query: str, limit: int = 25) -> List[Dict[str, Any]]:
    """Query BTDigg's DHT search page; rate limiting is reported as an error."""
    clean_q = " ".join(str(query or "").split())[:160]
    if len(clean_q) < 2:
        return []
    resp = HTTP.get(
        f"{_BTDIGG_BASE}/search",
        params={"q": clean_q, "order": 0},
        timeout=TIMEOUT,
        stream=True,
    )
    try:
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")
        body = _read_limited_bytes(resp)
    finally:
        resp.close()
    head = body[:4096].lower()
    if b"too many requests" in head or b"<h1>429" in head:
        raise RuntimeError("HTTP 429 (Too Many Requests)")
    soup = BeautifulSoup(body, "html.parser")
    out: List[Dict[str, Any]] = []
    seen = set()
    blocks = soup.select("div.one_result")
    for block in blocks[: max(1, min(int(limit), 50))]:
        title_node = block.select_one("div.torrent_name a")
        magnet_node = block.select_one('div.torrent_magnet a[href^="magnet:"]')
        title = " ".join((title_node.get_text(" ", strip=True) if title_node else "").split())
        magnet = str(magnet_node.get("href") or "") if magnet_node else ""
        info_hash = extract_infohash(magnet)
        if not title or not info_hash or info_hash in seen:
            continue
        seen.add(info_hash)
        size_node = block.select_one(".torrent_size")
        item = _torrent_candidate(
            "BTDigg",
            title,
            info_hash,
            magnet=magnet,
            size_bytes=size_node.get_text(" ", strip=True) if size_node else None,
            url=urljoin(f"{_BTDIGG_BASE}/", str(title_node.get("href") or "")) if title_node else "",
        )
        if item:
            out.append(item)
    return out


# --------------------------------------------------------------------------- #
# Free Public NZB Indexers
# --------------------------------------------------------------------------- #


def search_nzbindex_rss(query: str, sort: str = "newest", limit: int = 20) -> List[Dict[str, Any]]:
    """Query NZBIndex RSS with automatic fallback to alternate RSS path/mirror."""
    clean_q = " ".join(str(query or "").split())[:160]
    if len(clean_q) < 2:
        return []
    site_sort = "sizedesc" if sort == "size" else "agedesc"
    endpoints = (
        f"https://nzbindex.com/search/rss/?q={quote_plus(clean_q)}&hidespam=1&sort={site_sort}&complete=1&max={int(limit)}",
        f"https://nzbindex.com/rss/?q={quote_plus(clean_q)}&sort={site_sort}&max={int(limit)}",
    )
    last_err: Optional[Exception] = None
    for url in endpoints:
        try:
            resp = HTTP.get(url, timeout=TIMEOUT, stream=True)
            try:
                if resp.status_code != 200:
                    last_err = RuntimeError(f"HTTP {resp.status_code}")
                    continue
                body = _read_limited_bytes(resp)
            finally:
                resp.close()
            if b"<item>" not in body:
                return []
            soup = parse_feed(body)
            out: List[Dict[str, Any]] = []
            for row in soup.find_all("item")[:limit]:
                title = row.title.get_text(" ", strip=True) if row.title else ""
                link = row.link.get_text(" ", strip=True) if row.link else ""
                enc = row.find("enclosure")
                dl_ref = str(enc.get("url") if enc else link).strip()
                if not title or not dl_ref:
                    continue
                parsed = urlparse(dl_ref)
                if parsed.scheme != "https" or parsed.hostname not in _NZB_INDEXER_HOSTS["nzbindex"]:
                    continue
                desc = row.description.get_text(" ", strip=True) if row.description else ""
                size_raw = (enc.get("length") if enc else None) or desc
                pub_raw = row.pubDate.get_text(" ", strip=True) if row.pubDate else ""
                item = _nzb_candidate(
                    "nzbindex",
                    "NZBIndex",
                    title,
                    nzb_url=dl_ref,
                    nzb_item_id=dl_ref,
                    size_bytes=size_raw,
                    published=pub_raw,
                )
                if item:
                    out.append(item)
            return out
        except Exception as exc:
            last_err = exc
    if last_err:
        raise last_err
    return []


def search_binsearch_html(query: str, limit: int = 25) -> List[Dict[str, Any]]:
    """Query Binsearch public HTML search (no API key)."""
    clean_q = " ".join(str(query or "").split())[:160]
    if len(clean_q) < 2:
        return []
    url = f"https://binsearch.info/?q={quote_plus(clean_q)}&max=60&adv_age=1100&server=2"
    resp = HTTP.get(url, timeout=TIMEOUT, stream=True)
    try:
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")
        body = _read_limited_bytes(resp)
    finally:
        resp.close()
    soup = BeautifulSoup(body, "html.parser")
    out: List[Dict[str, Any]] = []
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
        row = link.find_parent("tr") or link.parent
        context = " ".join(row.get_text(" ", strip=True).split()) if row else title
        item = _nzb_candidate(
            "binsearch",
            "Binsearch",
            title,
            nzb_url=f"https://binsearch.info/nzb?{item_id}=on",
            nzb_item_id=item_id[:200],
            size_bytes=context,
        )
        if item:
            out.append(item)
        if len(out) >= limit:
            break
    return out


def search_nzbking_html(query: str, limit: int = 25, video_only: bool = True) -> List[Dict[str, Any]]:
    """Query NZBKing public HTML Usenet search (no API key)."""
    clean_q = " ".join(str(query or "").split())[:160]
    if len(clean_q) < 2:
        return []
    params = {"q": clean_q, "so": "m"}
    if video_only:
        params["ft"] = "vi"
    resp = HTTP.get("https://nzbking.com/search/", params=params, timeout=TIMEOUT, stream=True)
    try:
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")
        body = _read_limited_bytes(resp)
    finally:
        resp.close()
    soup = BeautifulSoup(body, "html.parser")
    out: List[Dict[str, Any]] = []
    seen = set()
    # NZBKing exposes direct NZB links or detail links (/nzb/... or /detail/...)
    anchors = soup.select('a[href*="/nzb"], a[href*="/detail/"]')
    for link in anchors:
        href = str(link.get("href") or "").strip()
        if not href:
            continue
        full_url = urljoin("https://nzbking.com/", href)
        parsed = urlparse(full_url)
        if parsed.hostname not in _NZB_INDEXER_HOSTS["nzbking"]:
            continue
        item_ref = f"{parsed.path}?{parsed.query}" if parsed.query else parsed.path
        if item_ref in seen:
            continue
        seen.add(item_ref)
        row = link.find_parent("tr") or link.find_parent("div") or link.parent
        title = " ".join((link.get("title") or link.get_text(" ", strip=True) or "").split())
        if not title or title.lower() in {"nzb", "download", "get nzb"}:
            if row is not None:
                subject_el = row.select_one(".search-subject, .subject, td:nth-of-type(2), strong, b")
                title = " ".join((subject_el.get_text(" ", strip=True) if subject_el else row.get_text(" ", strip=True)).split())
        context = " ".join(row.get_text(" ", strip=True).split()) if row else title
        nzb_url = full_url if "/nzb" in parsed.path.lower() else ""
        if not nzb_url and "/detail/" in parsed.path.lower():
            detail_id = parsed.path.rstrip("/").rsplit("/", 1)[-1]
            if detail_id:
                nzb_url = f"https://nzbking.com/nzb/{detail_id}/"
        if not nzb_url:
            continue
        item = _nzb_candidate(
            "nzbking",
            "NZBKing",
            title[:400],
            nzb_url=nzb_url,
            nzb_item_id=nzb_url,
            size_bytes=context,
        )
        if item:
            out.append(item)
        if len(out) >= limit:
            break
    return out


def _download_configured_nzb(source: str, ref: str) -> Tuple[str, bytes]:
    """Fetch an NZB from a server-configured Newznab/Prowlarr indexer.

    The base URL and API key are read from the database on every call; the
    browser only supplies an opaque item id or a base-relative path. Redirects
    must stay on the configured origin so the credential cannot be replayed to a
    third-party host.
    """
    base, key = configured_credentials(source)
    if not base or not key:
        if source == "nzbfinder":
            raise ValueError("NZBFinder is not configured. Set the NZBFinder API key in Settings.")
        if source == "drunkenslug":
            raise ValueError("DrunkenSlug is not configured. Set the DrunkenSlug API key in Settings.")
        raise ValueError("Indexer is not configured. Set the URL and API key in Settings.")
    if not _is_safe_nzb_item_id(ref):
        raise ValueError("Invalid NZB reference.")

    if source == "newznab":
        url = _newznab_endpoint(base)
        params: Optional[List[Tuple[str, str]]] = [("t", "get"), ("apikey", key), ("id", ref)]
        headers: Dict[str, str] = {}
        safe_ref = re.sub(r"[^A-Za-z0-9._-]", "_", ref)[:60] or "item"
        filename = f"newznab-{safe_ref}.nzb"
    elif source == "nzbfinder":
        if not _is_safe_nzb_item_id(ref):
            raise ValueError("Invalid NZBFinder NZB reference.")
        url = f"{_NZBFINDER_BASE}/api"
        params = [("t", "get"), ("id", ref), ("apikey", key)]
        headers = {}
        safe_ref = re.sub(r"[^A-Za-z0-9._-]", "_", ref)[:60] or "item"
        filename = f"nzbfinder-{safe_ref}.nzb"
    elif source == "nzbgeek":
        url = f"{_NZBGEEK_BASE}/api"
        params = [("t", "get"), ("id", ref), ("apikey", key)]
        headers = {}
        safe_ref = re.sub(r"[^A-Za-z0-9._-]", "_", ref)[:60] or "item"
        filename = f"nzbgeek-{safe_ref}.nzb"
    elif source == "drunkenslug":
        url = f"{_DRUNKENSLUG_BASE}/api"
        params = [("t", "get"), ("id", ref), ("apikey", key)]
        headers = {}
        safe_ref = re.sub(r"[^A-Za-z0-9._-]", "_", ref)[:60] or "item"
        filename = f"drunkenslug-{safe_ref}.nzb"
    else:
        if not ref.startswith("/api/") or ".." in ref:
            raise ValueError("Invalid Prowlarr NZB reference.")
        url = f"{base}{ref}"
        params = None
        headers = {"X-Api-Key": key}
        filename = "prowlarr.nzb"

    for _ in range(4):
        resp = HTTP.get(
            url,
            params=params,
            headers=headers,
            timeout=TIMEOUT,
            stream=True,
            allow_redirects=False,
        )
        try:
            if resp.is_redirect or resp.is_permanent_redirect:
                location = resp.headers.get("Location") or ""
                resp.close()
                url = urljoin(url, location)
                base_for_redirect = _NZBFINDER_BASE if source == "nzbfinder" else base
                if source == "nzbgeek":
                    base_for_redirect = _NZBGEEK_BASE
                if source == "drunkenslug":
                    base_for_redirect = _DRUNKENSLUG_BASE
                same_site = (
                    _same_nzbgeek_host(url) if source == "nzbgeek"
                    else _same_drunkenslug_host(url) if source == "drunkenslug"
                    else _same_origin(url, base_for_redirect)
                )
                if not same_site:
                    raise NzbDownloadError(
                        "The indexer redirected the NZB download to another domain. Check the indexer URL in Settings."
                    )
                params = None  # the redirect target already carries its query
                if source in {"newznab", "nzbfinder", "nzbgeek", "drunkenslug"} and "apikey=" not in url.lower():
                    separator = "&" if "?" in url else "?"
                    url = f"{url}{separator}apikey={quote(key)}"
                continue
            label = _INDEXER_LABELS.get(source, source.title())
            if resp.status_code in (401, 403):
                if source == "nzbfinder":
                    raise NzbDownloadError(
                        "NZBFinder rejected the API key; NZBFinder keys only work on premium accounts.",
                        premium=True,
                    )
                raise NzbDownloadError(
                    f"{label} rejected the API key (HTTP {resp.status_code}). "
                    "Check the indexer URL and API key in Settings."
                )
            if resp.status_code == 429:
                raise NzbDownloadError(
                    f"{label} rate-limited requests (HTTP 429). Try again shortly or pick another indexer."
                )
            if resp.status_code == 404:
                raise NzbDownloadError(
                    f"The NZB release is no longer available on {label} (HTTP 404)."
                )
            if resp.status_code != 200:
                raise NzbDownloadError(
                    f"{label} returned HTTP {resp.status_code}. "
                    "Try another indexer or retry in a moment."
                )
            body = _read_limited_bytes(resp)
            if not re.search(rb"<nzb(?:\s|>)", body[:4096], re.I):
                raise NzbDownloadError(
                    f"{label} did not return a valid NZB file. Try another indexer."
                )
            return filename, body
        finally:
            resp.close()
    raise NzbDownloadError("Too many redirects while fetching the NZB. Try another indexer.")


def download_public_nzb(indexer: Any, item_id: Any) -> Tuple[str, bytes]:
    """Safely download NZB XML from an allowlisted public or configured indexer."""
    source = str(indexer or "").strip().lower()
    ref = str(item_id or "").strip()
    if source in _CONFIGURED_INDEXERS:
        return _download_configured_nzb(source, ref)
    if source not in _NZB_INDEXER_HOSTS or not ref or len(ref) > 2048:
        raise ValueError("Invalid NZB reference.")

    if source == "nzbindex":
        parsed = urlparse(ref)
        if parsed.scheme != "https" or parsed.hostname not in _NZB_INDEXER_HOSTS[source] or not parsed.path.startswith("/download/"):
            raise ValueError("Invalid NZBIndex link.")
        url = ref
        filename = parsed.path.rsplit("/", 1)[-1] or "download.nzb"
    elif source == "binsearch":
        if ref.startswith("https://"):
            parsed = urlparse(ref)
            if parsed.hostname not in _NZB_INDEXER_HOSTS[source]:
                raise ValueError("Invalid Binsearch link.")
            url = ref
            filename = "binsearch.nzb"
        else:
            if not re.fullmatch(r"[A-Za-z0-9._~:-]{1,200}", ref):
                raise ValueError("Invalid Binsearch NZB ID.")
            url = f"https://binsearch.info/nzb?{ref}=on"
            filename = f"{ref[:120]}.nzb"
    else:  # nzbking
        if ref.startswith("/"):
            ref = urljoin("https://nzbking.com/", ref)
        parsed = urlparse(ref)
        if parsed.scheme != "https" or parsed.hostname not in _NZB_INDEXER_HOSTS[source]:
            raise ValueError("Invalid NZBKing link.")
        url = ref
        filename = (parsed.path.rstrip("/").rsplit("/", 1)[-1] or "nzbking") + ".nzb"

    for _ in range(4):
        resp = HTTP.get(url, timeout=TIMEOUT, stream=True, allow_redirects=False)
        try:
            if resp.is_redirect or resp.is_permanent_redirect:
                location = resp.headers.get("Location") or ""
                resp.close()
                url = urljoin(url, location)
                parsed = urlparse(url)
                if parsed.scheme != "https" or parsed.hostname not in _NZB_INDEXER_HOSTS[source]:
                    raise NzbDownloadError(
                        "The indexer redirected the NZB download to a disallowed domain."
                    )
                continue
            label = _INDEXER_LABELS.get(source, source.title())
            if resp.status_code == 403:
                raise NzbDownloadError(
                    f"{label} rejected the request (HTTP 403). Try another indexer."
                )
            if resp.status_code == 429:
                raise NzbDownloadError(
                    f"{label} rate-limited requests (HTTP 429). Try again shortly or pick another indexer."
                )
            if resp.status_code == 404:
                raise NzbDownloadError(
                    f"The NZB release is no longer available on {label} (HTTP 404)."
                )
            if resp.status_code != 200:
                raise NzbDownloadError(
                    f"{label} returned HTTP {resp.status_code}. Try another indexer."
                )
            body = _read_limited_bytes(resp)
            if not re.search(rb"<nzb(?:\s|>)", body[:4096], re.I):
                raise NzbDownloadError(
                    f"{label} did not return a valid NZB file. Try another indexer."
                )
            return filename, body
        finally:
            resp.close()
    raise NzbDownloadError("Too many redirects while fetching the NZB. Try another indexer.")


# --------------------------------------------------------------------------- #
# Parallel Provider Runner & Deduplication
# --------------------------------------------------------------------------- #


def run_provider_jobs(
    jobs: Iterable[Tuple[str, str, Any]],
    *,
    max_workers: int = 8,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Execute (provider_key, label, callable) jobs in parallel with circuit breaker."""
    job_list = list(jobs)
    items: List[Dict[str, Any]] = []
    diagnostics: List[Dict[str, Any]] = []
    active: List[Tuple[str, str, Any, float]] = []

    for key, label, fn in job_list:
        cooldown = _breaker_remaining(key)
        if cooldown > 0:
            diagnostics.append(provider_skipped(
                label, key, "cooldown",
                message=f"Skipped: {label} is still in a {cooldown}s cooldown.",
                cooldown_seconds=cooldown,
            ))
        else:
            active.append((key, label, fn, time.monotonic()))

    if not active:
        return items, diagnostics

    with ThreadPoolExecutor(max_workers=min(max_workers, len(active))) as pool:
        future_map = {
            pool.submit(fn): (key, label, started)
            for key, label, fn, started in active
        }
        for future in as_completed(future_map):
            key, label, started = future_map[future]
            elapsed_ms = int((time.monotonic() - started) * 1000)
            try:
                rows = future.result() or []
                stats = getattr(rows, "stats", None)
                diagnostics.append(
                    record_provider_success(
                        key, label, len(rows), elapsed_ms, **(stats or {})
                    )
                )
                items.extend(rows)
            except Exception as exc:
                message = _diagnostic_text(exc)
                diagnostics.append(record_provider_failure(
                    key, label, message,
                    error=type(exc).__name__, elapsed_ms=elapsed_ms,
                ))
    return items, diagnostics


def merge_torrent_candidates(candidates: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Deduplicate torrent candidates by infohash while merging source/health stats."""
    by_hash: Dict[str, Dict[str, Any]] = {}
    for raw in candidates:
        if not isinstance(raw, dict):
            continue
        ih = str(raw.get("hash") or "").lower().strip()
        if not ih:
            continue
        existing = by_hash.get(ih)
        if not existing:
            item = dict(raw)
            src = str(item.get("source") or "").strip()
            sources = list(item.get("sources") or ([src] if src else []))
            item["sources"] = sources
            by_hash[ih] = item
            continue
        src = str(raw.get("source") or "").strip()
        if src and src not in existing["sources"]:
            existing["sources"].append(src)
        for field in ("seeders", "leechers", "peers", "size", "size_bytes"):
            val = raw.get(field)
            if val is not None and (existing.get(field) is None or val > existing.get(field)):
                existing[field] = val
        # Indexers often return the same hash with different tracker sets.
        # Preserve the union so TorBox gets a better chance of finding peers.
        merged_magnet = _merge_magnet_trackers(existing.get("magnet"), raw.get("magnet"))
        if merged_magnet:
            existing["magnet"] = merged_magnet
        if existing.get("seeders") is not None and existing.get("leechers") is not None:
            existing["health_ratio"] = round(existing["seeders"] / max(1, existing["leechers"]), 2)
    return list(by_hash.values())


def _merge_magnet_trackers(left: Any, right: Any) -> str:
    """Union tracker parameters without changing the torrent identity."""
    first = str(left or "").strip()
    second = str(right or "").strip()
    if not first:
        return second
    if not second:
        return first
    try:
        first_parts = urlparse(first)
        second_parts = urlparse(second)
        if first_parts.scheme.lower() != "magnet" or second_parts.scheme.lower() != "magnet":
            return first
        params = parse_qsl(first_parts.query, keep_blank_values=True)
        seen = {value for key, value in params if key.lower() == "tr"}
        for key, value in parse_qsl(second_parts.query, keep_blank_values=True):
            if key.lower() == "tr" and value not in seen:
                params.append(("tr", value))
                seen.add(value)
        return urlunparse(first_parts._replace(query=urlencode(params)))
    except Exception:
        return first
