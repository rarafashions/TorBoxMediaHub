"""Pure helpers and shared state for the Discovery surface."""

import ipaddress
import os
import re
import threading
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlparse




DISCOVER_CACHE_TTL = 600  # 10 minutes cache for Discovery feeds


_DISCOVER_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]], bool]] = {}


_DISCOVER_CACHE_LOCK = threading.Lock()


DISCOVERY_CATEGORIES = ("general_movie", "tv_show", "anime", "donghua")


def _discover_failure_message(failure: Dict[str, Any]) -> str:
    """Human-readable reason a Discovery provider returned nothing.

    The UI must never present an auth failure as "no results", because the user
    then hunts for a catalog problem that is really a rejected API key.
    """
    provider = str(failure.get("provider") or "provider").strip()
    label = {"tmdb": "TMDb", "anilist": "AniList"}.get(provider.lower(), provider)
    status = int(failure.get("http_status") or 0)
    if provider.lower() == "tmdb" and status in (401, 403):
        return (
            f"TMDb menolak API key (HTTP {status}). "
            "Periksa Pengaturan > TMDb API Key (v3), lalu simpan ulang."
        )
    if status in (401, 403):
        return f"{label} menolak permintaan (HTTP {status})."
    if status == 429:
        return f"{label} membatasi permintaan (HTTP 429). Coba lagi beberapa menit."
    if status:
        return f"{label} membalas HTTP {status}. Coba lagi nanti."
    return f"Tidak dapat menghubungi {label}. Periksa koneksi internet."


_PROXY_IMAGE_MAX_BYTES = 5 * 1024 * 1024


_PROXY_MAX_REDIRECTS = 5


def _poster_host_allowed(host: str) -> bool:
    """Optional suffix allowlist via TBH_POSTER_HOST_ALLOWLIST (comma separated).

    Off by default so provider CDN changes cannot silently break every cover.
    Set it to the provider and CDN suffixes you actually rely on to shrink the
    proxy from "any public image" to "these hosts only".
    """
    configured = (os.environ.get("TBH_POSTER_HOST_ALLOWLIST") or "").strip()
    if not configured:
        return True
    host = (host or "").lower().rstrip(".")
    if not host:
        return False
    for entry in configured.split(","):
        candidate = entry.strip().lower().lstrip("*.").rstrip(".")
        if candidate and (host == candidate or host.endswith("." + candidate)):
            return True
    return False


def normalize_indexer_base_url(raw_url: Any) -> Tuple[str, str]:
    """Validate a user-configured Newznab/Prowlarr/Jackett base URL.

    Bridge tools normally run beside the app, so loopback and private hosts are
    allowed here. Credentials, non-HTTP schemes, query strings, and fragments
    are rejected so the stored value stays a stable API base.
    """
    text = str(raw_url or "").strip()
    if not text:
        return "", ""
    if len(text) > 2048:
        return "", "URL indexer terlalu panjang (maksimum 2048 karakter)."
    try:
        parsed = urlparse(text)
    except Exception:
        return "", "URL indexer tidak valid."
    if parsed.scheme.lower() not in ("http", "https"):
        return "", "URL indexer harus memakai http atau https."
    if not parsed.hostname:
        return "", "URL indexer tidak memiliki nama host."
    if parsed.username or parsed.password:
        return "", "URL indexer tidak boleh memuat kredensial."
    if parsed.query or parsed.fragment:
        return "", "URL indexer tidak boleh memuat query atau fragmen."
    path = (parsed.path or "").rstrip("/")
    return f"{parsed.scheme.lower()}://{parsed.netloc}{path}", ""


_API_KEY_PARAM_RE = re.compile(r"(?i)(?:[?&]|^)(?:apikey|api_key|api-key)=([^&\s#]+)")
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u2060\ufeff]")


def sanitize_api_key(value: Any) -> str:
    """Normalize a pasted indexer API key without changing a valid key.

    Users often paste the whole Newznab URL or an ``apikey=...`` fragment
    instead of just the token. Extract the token, drop quotes, zero-width
    characters and whitespace, and bound the length. A clean key passes through
    unchanged so callers can store and reuse it safely.
    """
    text = str(value or "").strip()
    if not text:
        return ""
    text = _ZERO_WIDTH_RE.sub("", text)
    text = text.strip().strip("'\"<>`\u201c\u201d\u2018\u2019")
    if "://" in text:
        try:
            parsed = urlparse(text)
            for key, val in parse_qsl(parsed.query, keep_blank_values=True):
                if key.strip().lower() in ("apikey", "api_key", "api-key"):
                    text = val
                    break
        except Exception:
            pass
    match = _API_KEY_PARAM_RE.search(text)
    if match:
        text = match.group(1)
    text = re.sub(r"\s+", "", text)
    return text.strip().strip("'\"<>`\u201c\u201d\u2018\u2019")[:256]


def _validate_usenet_link(raw_url: str) -> Tuple[bool, str]:
    """Validate an NZB link before TorBox Usenet fetches it.

    The URL travels to TorBox, not to this process, so this only rejects what
    can never work or should never be submitted: non-HTTP schemes, embedded
    credentials, over-long links, and local/private destinations. The Roxxy
    forwarder itself stays allowed, because a failed decode falls back to it.
    """
    text = str(raw_url or "").strip()
    if not text:
        return False, "NZB URL wajib diisi."
    if len(text) > 2048:
        return False, "NZB URL terlalu panjang (maksimum 2048 karakter)."
    try:
        parsed = urlparse(text)
    except Exception:
        return False, "NZB URL tidak valid."
    if parsed.scheme.lower() not in ("http", "https"):
        return False, "NZB URL harus memakai http atau https."
    if not parsed.hostname:
        return False, "NZB URL tidak memiliki nama host."
    if parsed.username or parsed.password:
        return False, "NZB URL yang memuat kredensial tidak diizinkan."
    host = parsed.hostname.rstrip(".").lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith((".local", ".internal")):
        return False, "Host jaringan lokal tidak diizinkan."
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        return False, "Alamat IP privat/reserved tidak diizinkan."
    return True, ""


_SERIES_DOWNLOAD_FIELDS = (
    "key",
    "kind",
    "title",
    "season",
    "episode",
    "progress",
    "download_state",
    "finished",
    "library_stage",
    "library_message",
    "imported_at",
)


def _filter_series_downloads(entries: List[Dict[str, Any]], title: str, season: Optional[int]) -> List[Dict[str, Any]]:
    wanted = title.strip().casefold()
    filtered: List[Dict[str, Any]] = []
    for entry in entries:
        if str(entry.get("series_title") or "").strip().casefold() != wanted:
            continue
        try:
            entry_season = int(entry.get("season"))
        except (TypeError, ValueError):
            entry_season = None
        if season is not None and entry_season is not None and entry_season != season:
            continue
        filtered.append({field: entry.get(field) for field in _SERIES_DOWNLOAD_FIELDS})
    return filtered
