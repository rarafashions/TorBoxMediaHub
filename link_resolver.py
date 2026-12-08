"""Resolve a pasted public URL into a Finder card.

The Smart Indo Finder and the Adults Finder both let a user paste a link that
the curated providers do not cover: a Facebook video, a Dailymotion page, a file
hoster landing page, or a direct media URL on an "indexed" site. This module
reads *that one page* server-side and reports what the page itself publishes
(OpenGraph / JSON-LD), plus whether TorBox WebDL supports the host.

Safety rules, mirroring :mod:`adult_site_search`:

- Only ``http``/``https`` and only public destinations.  ``localhost``, private
  ranges, link-local, credentials in the URL and the internal Roxxy proxy are
  rejected before any socket is opened.
- Redirects are followed by hand (max 3 hops) and every hop is re-validated, so
  a redirect cannot land the fetch on an internal address.
- The body is capped at 3 MB and only HTML/text is parsed; a direct media URL is
  never downloaded, only described.
- No DNS lookups beyond the request itself, no cookies, no JavaScript.  A page
  behind a login wall or Cloudflare returns a clear status instead of guessing.

Nothing here extracts a media URL: the resolved page URL is what TorBox WebDL
receives.
"""

from __future__ import annotations

import ipaddress
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests

import adult_streams
import webdl_resolver

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
HTTP_TIMEOUT = 15
MAX_BODY_BYTES = 3_000_000
MAX_URL_LEN = 2048
MAX_REDIRECTS = 3
CACHE_TTL_SECONDS = 600
CACHE_MAX_ENTRIES = 200

HTTP_SESSION = requests.Session()

_CACHE: "Dict[str, Tuple[float, Dict[str, Any]]]" = {}
_CACHE_LOCK = threading.Lock()
_CACHE_ORDER: List[str] = []

# Domain -> TorBox hoster label, only for hosts whose label TorBox does not
# spell the way the domain does.  Everything else falls back to a normalised
# comparison against the live hoster list.
_HOSTER_HINTS: Dict[str, str] = {
    "facebook.com": "Facebook",
    "fb.watch": "Facebook",
    "fb.com": "Facebook",
    "instagram.com": "Instagram",
    "x.com": "Twitter",
    "twitter.com": "Twitter",
    "dailymotion.com": "DailyMotion",
    "dai.ly": "DailyMotion",
    "terabox.com": "Terabox",
    "teraboxapp.com": "Terabox",
    "1024terabox.com": "Terabox",
    "4funbox.com": "Terabox",
    "mirrobox.com": "Terabox",
    "nephobox.com": "Terabox",
    "gofile.io": "GoFile",
    "pixeldrain.com": "Pixeldrain",
    "bunkr.si": "Bunkr",
    "bunkrr.su": "Bunkr",
    "krakenfiles.com": "Krakenfiles",
    "mediafire.com": "Mediafire",
    "mega.nz": "Mega",
    "drive.google.com": "Google Drive",
    "docs.google.com": "Google Drive",
    "dropbox.com": "Dropbox",
    "streamtape.com": "Streamtape",
    "doodstream.com": "DoodStream",
    "dood.to": "DoodStream",
    "youtube.com": "YouTube",
    "youtu.be": "YouTube",
    "tiktok.com": "TikTok",
    "reddit.com": "Reddit",
    "redgifs.com": "RedGifs",
    "vimeo.com": "Vimeo",
    "telegram.org": "Telegram",
    "t.me": "Telegram",
    "tumblr.com": "Tumblr",
    "vk.com": "VK",
    "ok.ru": "OdNoklassniki",
    "rumble.com": "Rumble",
    "bitrix24.com": "Bitrix24",
    "archive.org": "Archive.org",
}

_MEDIA_EXTENSIONS = (
    ".mp4", ".m4v", ".webm", ".mkv", ".mov", ".avi", ".flv", ".ts", ".m3u8", ".mpd",
)
_IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".gif")

_LOGIN_WALL_MARKERS = (
    "log in to continue",
    "you must log in",
    "sign in to continue",
    "masuk untuk melanjutkan",
)


class LinkResolveError(ValueError):
    """Raised when a pasted URL cannot be used."""


def _host_is_private(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return not address.is_global


def _host_is_blocked(host: str) -> bool:
    host = str(host or "").rstrip(".").lower()
    if not host:
        return True
    if host in {"localhost", "localhost.localdomain"}:
        return True
    if host.endswith((".local", ".internal", ".localhost", ".home.arpa")):
        return True
    if _host_is_private(host):
        return True
    for suffix in webdl_resolver.INTERNAL_PROXY_SUFFIXES:
        if host == suffix or host.endswith("." + suffix):
            return True
    return False


def normalise_url(raw: Any) -> str:
    """Validate a pasted link and return it with a fragment stripped.

    Public scheme/host only.  Unlike :func:`webdl_resolver.validate_webdl_url`
    this does not reject hosters TorBox does not support: the link is still a
    legitimate page to read, it just cannot be submitted to WebDL.
    """
    text = str(raw or "").strip()
    if not text:
        raise LinkResolveError("Tempel tautan terlebih dahulu.")
    if len(text) > MAX_URL_LEN:
        raise LinkResolveError(f"Tautan terlalu panjang (maksimum {MAX_URL_LEN} karakter).")
    if text.startswith("//"):
        text = "https:" + text
    if not re.match(r"(?i)^https?://", text):
        # A bare domain is a common paste; assume https rather than failing.
        if re.match(r"(?i)^[a-z0-9][a-z0-9.-]*\.[a-z]{2,}(?:/|$)", text):
            text = "https://" + text
        else:
            raise LinkResolveError("Tautan harus diawali http:// atau https://.")
    try:
        parsed = urlparse(text)
    except ValueError:
        raise LinkResolveError("Tautan tidak valid.")
    if parsed.scheme.lower() not in ("http", "https"):
        raise LinkResolveError("Hanya tautan http atau https yang didukung.")
    if parsed.username or parsed.password:
        raise LinkResolveError("Tautan yang memuat kredensial tidak diizinkan.")
    host = parsed.hostname or ""
    if _host_is_blocked(host):
        raise LinkResolveError("Host jaringan lokal atau privat tidak diizinkan.")
    cleaned = parsed._replace(fragment="").geturl()
    return cleaned


def _host_of(url: str) -> str:
    try:
        return str(urlparse(url).hostname or "").rstrip(".").lower()
    except ValueError:
        return ""


def _base_label(host: str) -> str:
    """``www.mediafire.com`` -> ``mediafire``."""
    parts = [part for part in str(host or "").lower().split(".") if part]
    if not parts:
        return ""
    if len(parts) >= 3 and parts[0] in {"www", "m", "mobile", "web"}:
        return parts[1]
    if len(parts) >= 2:
        return parts[-2]
    return parts[0]


def _normalise_name(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def hoster_for(
    host: str, hoster_names: Optional[List[str]] = None
) -> Dict[str, Any]:
    """Map a host to a TorBox hoster label and whether WebDL supports it."""
    host = str(host or "").rstrip(".").lower()
    names = [str(name) for name in (hoster_names or []) if str(name).strip()]
    if not host:
        return {"label": "", "supported": False, "hoster_names": names[:0]}

    # Exact domain hint first.
    for domain, label in _HOSTER_HINTS.items():
        if host == domain or host.endswith("." + domain):
            if not names:
                return {"label": label, "supported": False, "known": True}
            supported = any(_normalise_name(name) == _normalise_name(label) for name in names)
            return {"label": label, "supported": supported, "known": True}

    if not names:
        return {"label": "", "supported": False}

    # Fall back to the registrable label: mediafire.com -> "Mediafire".
    label = _base_label(host)
    if label:
        for name in names:
            if _normalise_name(name) == _normalise_name(label):
                return {"label": name, "supported": True, "known": True}
    # And to the full host without a subdomain, e.g. "files.vc".
    trimmed = re.sub(r"^(?:www|m|mobile)\.", "", host)
    for name in names:
        if _normalise_name(name) == _normalise_name(trimmed):
            return {"label": name, "supported": True, "known": True}
    return {"label": "", "supported": False}


def _fetch(url: str) -> Dict[str, Any]:
    """GET one page, following at most ``MAX_REDIRECTS`` validated hops."""
    current = url
    for hop in range(MAX_REDIRECTS + 1):
        try:
            response = HTTP_SESSION.get(
                current,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
                    "Accept-Language": "id-ID,id;q=0.9,en;q=0.8",
                },
                timeout=HTTP_TIMEOUT,
                allow_redirects=False,
                stream=True,
            )
        except requests.exceptions.SSLError:
            raise LinkResolveError("Situs tujuan memakai sertifikat HTTPS yang tidak valid.")
        except requests.exceptions.Timeout:
            raise LinkResolveError("Situs tujuan tidak merespons tepat waktu.")
        except requests.exceptions.RequestException:
            raise LinkResolveError("Situs tujuan tidak dapat dihubungi.")

        try:
            status = int(getattr(response, "status_code", 0) or 0)
            if status in (301, 302, 303, 307, 308):
                location = str(response.headers.get("Location") or "").strip()
                if not location:
                    raise LinkResolveError("Situs mengalihkan tautan tanpa tujuan yang jelas.")
                nxt = normalise_url(location if location.startswith("http") else _join(current, location))
                if hop >= MAX_REDIRECTS:
                    raise LinkResolveError("Tautan mengalihkan terlalu banyak kali.")
                current = nxt
                continue

            content_type = str(response.headers.get("Content-Type") or "").lower()
            body = _read_body(response)
            return {
                "url": current,
                "status": status,
                "content_type": content_type,
                "body": body,
            }
        finally:
            try:
                response.close()
            except Exception:
                pass
    raise LinkResolveError("Tautan mengalihkan terlalu banyak kali.")


def _join(base: str, location: str) -> str:
    from urllib.parse import urljoin

    return urljoin(base, location)


def _read_body(response: Any) -> str:
    raw = b""
    try:
        for chunk in response.iter_content(chunk_size=65536):
            if not chunk:
                continue
            raw += chunk
            if len(raw) > MAX_BODY_BYTES:
                break
    except Exception:
        pass
    if not raw:
        return ""
    raw = raw[:MAX_BODY_BYTES]
    encoding = getattr(response, "encoding", None) or "utf-8"
    try:
        return raw.decode(encoding, "replace")
    except LookupError:
        return raw.decode("utf-8", "replace")


def _looks_like_media(url: str) -> bool:
    try:
        path = urlparse(url).path.lower()
    except ValueError:
        return False
    return path.endswith(_MEDIA_EXTENSIONS)


def _looks_like_image(url: str) -> bool:
    try:
        path = urlparse(url).path.lower()
    except ValueError:
        return False
    return path.endswith(_IMAGE_EXTENSIONS)


def _filename_title(url: str) -> str:
    try:
        path = urlparse(url).path
    except ValueError:
        path = ""
    name = os.path.basename(path)
    name = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", name)
    name = re.sub(r"[_+]+", " ", name)
    name = re.sub(r"\.{2,}", " ", name)
    name = re.sub(r"^\d{6,}[-_]?", "", name)
    return " ".join(name.split())[:200]


def _is_login_wall(text: str) -> bool:
    lowered = str(text or "")[:6000].lower()
    return any(marker in lowered for marker in _LOGIN_WALL_MARKERS)


def _cache_get(key: str) -> Optional[Dict[str, Any]]:
    now = time.monotonic()
    with _CACHE_LOCK:
        entry = _CACHE.get(key)
        if not entry:
            return None
        stored, payload = entry
        if now - stored > CACHE_TTL_SECONDS:
            _CACHE.pop(key, None)
            if key in _CACHE_ORDER:
                _CACHE_ORDER.remove(key)
            return None
    return payload


def _cache_set(key: str, payload: Dict[str, Any]) -> None:
    with _CACHE_LOCK:
        if key not in _CACHE:
            _CACHE_ORDER.append(key)
        _CACHE[key] = (time.monotonic(), payload)
        while len(_CACHE_ORDER) > CACHE_MAX_ENTRIES:
            oldest = _CACHE_ORDER.pop(0)
            _CACHE.pop(oldest, None)


def reset_state_for_tests() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()
        _CACHE_ORDER.clear()


def resolve(
    raw_url: Any,
    hoster_names: Optional[List[str]] = None,
    use_cache: bool = True,
) -> Dict[str, Any]:
    """Read one pasted page and return a Finder-shaped item.

    The result carries the validated page URL, whatever metadata the page
    publishes about itself, and the TorBox hoster verdict.  It never contains
    HTML, headers or a media URL.
    """
    url = normalise_url(raw_url)
    cache_key = url
    if use_cache:
        cached = _cache_get(cache_key)
        if cached is not None:
            return dict(cached, cached=True)

    host = _host_of(url)
    hoster = hoster_for(host, hoster_names or [])

    if _looks_like_media(url) or _looks_like_image(url):
        # Direct file link: nothing to parse and nothing to download.
        title = _filename_title(url)
        is_image = _looks_like_image(url)
        payload = {
            "ok": True,
            "url": url,
            "host": host,
            "kind": "image" if is_image else "media",
            "title": title or (host or "Tautan langsung"),
            "description": "",
            "poster": "" if not is_image else url,
            "duration_sec": 0,
            "hoster": hoster,
            "webdl": "ok" if hoster.get("supported") else "unknown",
            "source": "direct_url",
            "note": (
                "Tautan file langsung. Gunakan \"Unduh lokal → MP4\" untuk menyimpan "
                "berkasnya (yt-dlp untuk .m3u8, aria2c untuk .ts/.mp4) dan mengonversinya "
                "ke MP4; TorBox WebDL untuk berkas mentah bergantung pada host."
            ),
            "cached": False,
        }
        if use_cache:
            _cache_set(cache_key, payload)
        return payload

    fetched = _fetch(url)
    final_url = fetched["url"]
    final_host = _host_of(final_url)
    if final_host != host:
        # A redirect may move to another public host; keep the hoster verdict
        # honest by recomputing it for the destination.
        hoster = hoster_for(final_host, hoster_names or [])
        host = final_host
    status = int(fetched.get("status") or 0)
    body = str(fetched.get("body") or "")
    content_type = str(fetched.get("content_type") or "")

    if status in (401, 403):
        raise LinkResolveError(
            "Situs menolak akses otomatis (login atau proteksi bot). Buka halaman di browser."
        )
    if status == 429:
        raise LinkResolveError("Situs membatasi permintaan. Coba lagi beberapa saat lagi.")
    if status and status >= 400:
        raise LinkResolveError(f"Situs mengembalikan HTTP {status}.")
    if "html" not in content_type and content_type and not body.lstrip().startswith("<"):
        raise LinkResolveError("Tautan ini bukan halaman yang bisa dibaca.")

    meta: Dict[str, Any] = {}
    if body:
        meta = adult_streams.page_metadata(body)

    title = str(meta.get("title") or "").strip() or _filename_title(final_url) or host
    poster = str(meta.get("poster") or "").strip()
    duration = int(meta.get("duration_sec") or 0)

    login_wall = _is_login_wall(body)
    payload = {
        "ok": True,
        "url": final_url,
        "host": host,
        "kind": "page",
        "title": title[:200],
        "description": str(meta.get("description") or "")[:600],
        "poster": poster,
        "duration_sec": duration,
        "hoster": hoster,
        "webdl": "ok" if hoster.get("supported") else ("conditional" if poster else "unknown"),
        "source": "pasted_link",
        "login_wall": login_wall,
        "note": (
            "Situs meminta login, jadi judul/kover mungkin tidak lengkap. "
            "TorBox WebDL tetap bisa mencoba tautan halaman ini."
            if login_wall
            else "Metadata dibaca dari halaman itu sendiri (OpenGraph/JSON-LD)."
        ),
        "cached": False,
    }
    if use_cache:
        _cache_set(cache_key, payload)
    return payload


def to_item(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Shape a resolved link like a Finder card so the existing UI can render it."""
    hoster = payload.get("hoster") or {}
    host = str(payload.get("host") or "")
    label = str(hoster.get("label") or host or "Tautan")
    supported = bool(hoster.get("supported"))
    url = str(payload.get("url") or "")
    provider_id = ""
    try:
        provider_id = os.path.basename(urlparse(url).path.rstrip("/")) or ""
    except ValueError:
        provider_id = ""
    return {
        "id": f"link:{provider_id or host}",
        "provider": "link",
        "provider_id": provider_id,
        "page_url": url,
        "url": url,
        "title": payload.get("title") or label,
        "poster_url": payload.get("poster") or "",
        "thumb": payload.get("poster") or "",
        "description": payload.get("description") or "",
        "duration_sec": int(payload.get("duration_sec") or 0),
        "tags": [label] if label else [],
        "site": label,
        "site_label": label,
        "content": "indo",
        "source_kind": "pasted_link",
        "webdl": "ok" if supported else "conditional",
        "webdl_supported": supported,
        "hoster": label,
        "hoster_supported": supported,
        "link_kind": payload.get("kind") or "page",
        "note": payload.get("note") or "",
    }
