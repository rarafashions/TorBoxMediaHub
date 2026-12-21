"""Public local-engine sources for Adults Media Finder catalog releases.

The catalog is metadata-only, but the detail view can offer the same local
``yt-dlp``/``aria2c`` pipeline as the English Adult provider modal.  Two honest
sources are used:

- the ``trailer`` URL present on the release card (official site page, or a
  legacy ThePornDB row for English Adult catalog releases),
- formats that ``yt-dlp`` reports for the release's official page, and
- a public preview/sample extracted by a site-specific HTML adapter when
  ``yt-dlp`` cannot read the page.

Safety rules:

- Finder routes rebuild the release server-side from ``(site, url)`` and reject
  foreign URLs; legacy catalog routes accept only a catalog UUID.  The browser
  never submits arbitrary metadata, a magnet or a hash to this module, so the
  endpoint cannot become an open fetcher.
- A page is probed only when its host belongs to the registry entry that owns
  the release.  Aggregator pages (for example an R18 metadata page for a JAV
  title) are reported as unsupported instead of fetched speculatively.
- ``yt-dlp`` runs without cookies, login data, config files or cache; a paywall
  or bot wall is reported as a limitation, never bypassed.
- Site HTML adapters never log in, accept a consent/age wall or use cookies.
  They return public previews labelled as samples, never as full videos.
- Returned URLs must be public HTTPS media URLs.  Error output is reduced to a
  safe code so tokens in a URL never reach the browser.
- Results are cached briefly and the cache is bounded.
"""

from __future__ import annotations

import copy
import html as html_lib
import ipaddress
import json
import logging
import os
import re
import subprocess
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import requests

import dns_pin
import adult_registry
import platform_support
import source_priority

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 10 * 60
CACHE_TTL_ERROR_SECONDS = 60
CACHE_MAX_ENTRIES = 64
PROBE_TIMEOUT_SECONDS = 45
PROBE_MAX_OUTPUT_BYTES = 4 * 1024 * 1024
MAX_STREAMS = 8
MAX_PAGE_STREAMS = 6
MAX_URL_LEN = 2048

# A probed stream only counts as the full release when yt-dlp reports a duration
# close to the metadata duration.  A short duration means the page exposes a
# trailer/preview, not the release; the GUI must not present that as a full
# download.
FULL_DURATION_RATIO = 0.6
# Durations below one minute are not trustworthy evidence in either direction:
# some ThePornDB scene rows report placeholder values (for example ``1``), and a
# clip under a minute is a preview regardless.
MIN_DURATION_SECONDS = 60

_CACHE: Dict[str, Tuple[float, int, Dict[str, Any]]] = {}
_CACHE_LOCK = threading.Lock()

_MEDIA_EXTENSIONS = {".mp4", ".m3u8", ".mpd", ".webm", ".mkv"}
_BAD_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_QUALITY_RE = re.compile(r"(?<!\d)(\d{3,4})p(?!\d)", re.I)

_PROBE_MESSAGES: Dict[str, str] = {
    "ytdlp_missing": (
        "yt-dlp was not found. The official trailer/sample can still be downloaded "
        "with aria2c."
    ),
    "timeout": "Page analysis timed out.",
    "unsupported": "yt-dlp does not support this site's page yet.",
    "login_required": (
        "The page asks for a login or subscription; the full source was not opened."
    ),
    "blocked": "The page rejects automated access (Cloudflare/bot check).",
    "http_error": "The page returned an HTTP error.",
    "too_large": "The page data is too large to analyze.",
    "engine_error": "yt-dlp cannot run from the server.",
    "parse_error": "The yt-dlp output could not be read.",
    "error": "The page could not be analyzed.",
}

# Recommended order comes from ``source_priority`` so the panel cannot drift
# from the rest of the app: TorBox cached -> uncached torrent -> other NZB ->
# a local full-video download.  DrunkenSlug is not listed here because this
# panel never queries an NZB indexer.  Trailers/samples never count as the full
# release.
RECOMMENDED_ORDER: Tuple[Tuple[str, str], ...] = (
    ("torbox_cached", source_priority.label_for("torbox_cached")),
    ("torrent_uncached", source_priority.label_for("torrent_uncached")),
    ("nzb_other", source_priority.label_for("nzb_other")),
    ("local_full", "Full video yt-dlp/aria2c"),
)

KIND_LABELS: Dict[str, str] = {
    "full": "Full video",
    "sample": "Trailer/sample",
    "unknown": "Duration unverified",
    "trailer": "Official trailer/sample",
}


class SourceError(Exception):
    """A safe, user-facing local-source failure with an HTTP status."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = int(status)


def reset_state_for_tests() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def _now() -> float:
    return time.monotonic()


# --------------------------------------------------------------------------- #
# URL safety and small helpers
# --------------------------------------------------------------------------- #


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _clean(value: Any, limit: int = 200) -> str:
    return " ".join(html_lib.unescape(str(value or "")).split())[:limit]


def _safe_media_url(raw: Any) -> str:
    """Return a public HTTPS media/page URL or an empty string."""
    text = html_lib.unescape(str(raw or "").strip())
    if text.startswith("//"):
        text = "https:" + text
    elif text.startswith("http://"):
        text = "https://" + text[7:]
    if not text.startswith("https://") or len(text) > MAX_URL_LEN:
        return ""
    try:
        parsed = urlparse(text)
    except ValueError:
        return ""
    if not parsed.hostname or parsed.username or parsed.password:
        return ""
    if parsed.port not in (None, 443):
        return ""
    host = parsed.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        return ""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        return ""
    return text


def _host_allowed(host: str, site: Dict[str, Any]) -> bool:
    clean_host = str(host or "").rstrip(".").lower()
    for domain in site.get("domains") or ():
        domain = str(domain or "").rstrip(".").lower()
        if clean_host == domain or clean_host.endswith("." + domain):
            return True
    return False


def _site_for_url(raw_url: Any) -> Optional[Dict[str, Any]]:
    safe = _safe_media_url(raw_url)
    if not safe:
        return None
    try:
        host = str(urlparse(safe).hostname or "").rstrip(".").lower()
    except ValueError:
        return None
    for site in adult_registry.SITES:
        if _host_allowed(host, site):
            return site
    return None


def _known_extension(url: str) -> str:
    try:
        path = urlparse(url).path.lower()
    except ValueError:
        return ""
    ext = os.path.splitext(path)[1]
    return ext if ext in _MEDIA_EXTENSIONS else ""


def _extension(url: str) -> str:
    return _known_extension(url) or ".mp4"


def _quality_from_url(url: str) -> str:
    match = _QUALITY_RE.search(urlparse(url).path or "")
    return f"{match.group(1)}p" if match else ""


def _filename(title: Any, url: str) -> str:
    stem = _BAD_FILENAME_RE.sub(" ", str(title or "")).strip(" .")
    return (stem[:110] or "video") + _extension(url)


def _quality_rank(value: Any) -> int:
    text = str(value or "").lower()
    match = re.search(r"(\d{3,4})", text)
    if match:
        return int(match.group(1))
    if "hls" in text:
        return 100
    return 0


def _classify_duration(probe_seconds: Any, release_seconds: Any) -> str:
    """Return ``full`` when the probed duration matches the release.

    ``sample`` means the page only exposes a clip/trailer; ``unknown`` means
    there is not enough evidence either way.  The GUI ranks only ``full`` as a
    full-video download and labels the rest honestly.
    """
    probe = _as_int(probe_seconds, 0)
    release = _as_int(release_seconds, 0)
    if probe < MIN_DURATION_SECONDS or release < MIN_DURATION_SECONDS:
        return "unknown"
    if probe < release * FULL_DURATION_RATIO:
        return "sample"
    return "full"


def _stream(
    site_label: str,
    title: str,
    url: str,
    quality: str,
    label: str,
    source_label: str,
    *,
    source: str,
    filesize: int = 0,
    height: int = 0,
    format_id: str = "",
    content_kind: str = "unknown",
    probe_duration: int = 0,
    release_duration: int = 0,
) -> Optional[Dict[str, Any]]:
    safe = _safe_media_url(url)
    if not safe:
        return None
    ext = _extension(safe)
    protocol_label = label or ("HLS" if ext in {".m3u8", ".mpd"} else "MP4")
    manifest = ext in {".m3u8", ".mpd"} or protocol_label.upper() == "HLS"
    display_quality = str(quality or "").strip()
    if display_quality.isdigit():
        display_quality = f"{display_quality}p"

    parts = [_clean(site_label, 80) or "Adult", source_label]
    if display_quality:
        parts.append(display_quality)
    elif manifest:
        parts.append("HLS")
    display = " · ".join(parts)
    return {
        "name": display,
        "title": display,
        "url": safe,
        "quality": display_quality,
        "behaviorHints": {"filename": _filename(f"{title} - {source_label}", safe)},
        "playable": True,
        "route_hint": "yt_dlp_candidate" if manifest else "aria2_candidate",
        "site": str(source or ""),
        "site_label": _clean(site_label, 80),
        "source": source,
        "source_label": source_label,
        "format_id": _clean(format_id, 80),
        "ext": ext.lstrip("."),
        "filesize": max(0, _as_int(filesize)),
        "height": max(0, _as_int(height)),
        "content_kind": content_kind if content_kind in KIND_LABELS else "unknown",
        "content_label": KIND_LABELS.get(content_kind, KIND_LABELS["unknown"]),
        "is_full": content_kind == "full",
        "probe_duration_sec": max(0, _as_int(probe_duration)),
        "release_duration_sec": max(0, _as_int(release_duration)),
    }


# --------------------------------------------------------------------------- #
# Trailer / sample published on the release card
# --------------------------------------------------------------------------- #


def trailer_stream(release: Dict[str, Any], site_label: str = "") -> Optional[Dict[str, Any]]:
    """The trailer/sample MP4 already present on the release card."""
    safe = _safe_media_url(release.get("trailer"))
    if not safe:
        return None
    path = (urlparse(safe).path or "").lower()
    source_label = (
        "Official sample"
        if "sample" in path or "preview" in path
        else "Official trailer"
    )
    return _stream(
        site_label or str(release.get("site") or ""),
        str(release.get("title") or ""),
        safe,
        _quality_from_url(safe),
        "HLS" if path.endswith(".m3u8") else "MP4",
        source_label,
        source="trailer",
        content_kind="trailer",
        release_duration=_as_int(release.get("duration_sec"), 0),
    )


# --------------------------------------------------------------------------- #
# yt-dlp page probe
# --------------------------------------------------------------------------- #


def _resolve_ytdlp() -> str:
    return str(platform_support.resolve_executable("yt-dlp") or "")


def _probe_failure_code(stderr: str) -> str:
    text = str(stderr or "").lower()
    if "unsupported url" in text:
        return "unsupported"
    if any(
        marker in text
        for marker in (
            "sign in",
            "log in",
            "login",
            "premium",
            "subscription",
            "members only",
            "authentication",
        )
    ):
        return "login_required"
    if any(
        marker in text
        for marker in (
            "http error 403",
            "http error 429",
            "cloudflare",
            "just a moment",
            "captcha",
            "verify you are human",
            "bot check",
        )
    ):
        return "blocked"
    if "timed out" in text or "timeout" in text:
        return "timeout"
    if "http error" in text:
        return "http_error"
    return "error"


def _first_video_info(info: Any) -> Dict[str, Any]:
    """Pick the first playable entry from a yt-dlp JSON payload."""
    if not isinstance(info, dict):
        return {}
    formats = info.get("formats")
    if isinstance(formats, list) and formats:
        return info
    if isinstance(info.get("url"), str) and info.get("url"):
        return info
    entries = info.get("entries")
    if isinstance(entries, list):
        for entry in entries:
            picked = _first_video_info(entry)
            if picked:
                return picked
    return {}


def _probe_page(page_url: str) -> Dict[str, Any]:
    """Run yt-dlp in JSON mode without cookies, config or cache."""
    exe = _resolve_ytdlp()
    if not exe:
        return {"ok": False, "code": "ytdlp_missing"}
    cmd = [
        exe,
        "--dump-single-json",
        "--no-warnings",
        "--no-playlist",
        "--no-progress",
        "--no-color",
        "--ignore-config",
        "--no-cache-dir",
        "--socket-timeout",
        "15",
        "--retries",
        "1",
        "--",
        page_url,
    ]
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=PROBE_TIMEOUT_SECONDS,
            env=env,
            creationflags=creationflags,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "code": "timeout"}
    except (FileNotFoundError, OSError):
        return {"ok": False, "code": "engine_error"}

    stdout = proc.stdout or ""
    if len(stdout) > PROBE_MAX_OUTPUT_BYTES:
        return {"ok": False, "code": "too_large"}
    if proc.returncode != 0:
        return {"ok": False, "code": _probe_failure_code(proc.stderr or "")}
    try:
        payload = json.loads(stdout)
    except (TypeError, ValueError):
        return {"ok": False, "code": "parse_error"}
    info = _first_video_info(payload)
    if not info:
        return {"ok": False, "code": "parse_error"}
    return {"ok": True, "code": "", "info": info}


def _verify_media_url(url: str) -> bool:
    """Reject extensionless URLs that are clearly HTML/404, not media.

    yt-dlp's generic extractor occasionally reports a player endpoint (for
    example Caribbeancom's ``Movie.sample_flash_url``) as a format even though
    it returns 404/text-html.  A quick HEAD check filters that false positive
    without adding latency for normal ``.mp4``/``.m3u8`` formats.  Transport
    errors are treated as uncertain and keep the stream.
    """
    headers = {"User-Agent": "TorBoxMediaHub-LocalSources/1.4"}
    try:
        response = requests.head(
            url, allow_redirects=False, timeout=(5, 10), headers=headers
        )
        if response.status_code in (403, 405, 501):
            response.close()
            response = requests.get(
                url,
                headers={**headers, "Range": "bytes=0-0"},
                allow_redirects=False,
                stream=True,
                timeout=(5, 10),
            )
        status = response.status_code
        content_type = (
            response.headers.get("Content-Type") or ""
        ).split(";")[0].strip().lower()
        location = response.headers.get("Location") or ""
        response.close()
        if 300 <= status < 400 and location:
            target = _safe_media_url(urljoin(url, location))
            if not target:
                return False
            redirected = requests.head(
                target, allow_redirects=False, timeout=(5, 10), headers=headers
            )
            status = redirected.status_code
            content_type = (
                redirected.headers.get("Content-Type") or ""
            ).split(";")[0].strip().lower()
            redirected.close()
            if 300 <= status < 400:
                return True
        if status in (401, 403, 404, 410) or status >= 400:
            return False
        if content_type.startswith("text/html"):
            return False
        return True
    except requests.RequestException:
        return True


def _page_streams(
    info: Dict[str, Any], release: Dict[str, Any], site_label: str
) -> List[Dict[str, Any]]:
    formats = info.get("formats")
    if not isinstance(formats, list) or not formats:
        formats = [info] if info.get("url") else []
    rows: List[Dict[str, Any]] = []
    seen_urls: set = set()
    probe_duration = _as_int(info.get("duration"), 0)
    release_duration = _as_int(release.get("duration_sec"), 0)
    content_kind = _classify_duration(probe_duration, release_duration)
    for fmt in formats:
        if not isinstance(fmt, dict):
            continue
        raw_url = fmt.get("url")
        if not isinstance(raw_url, str) or not raw_url.strip():
            continue
        vcodec = str(fmt.get("vcodec") or "").strip().lower()
        if vcodec == "none":
            continue
        safe = _safe_media_url(raw_url)
        if not safe or safe in seen_urls:
            continue
        seen_urls.add(safe)
        ext = str(fmt.get("ext") or "").strip().lower()
        protocol = str(fmt.get("protocol") or "").strip().lower()
        manifest = (
            ext in {"m3u8", "mpd"}
            or "m3u8" in protocol
            or "dash" in protocol
        )
        # A normal media extension is trusted; an extensionless player URL must
        # prove it serves media before it reaches the GUI.
        if not _known_extension(safe) and not manifest and not _verify_media_url(safe):
            continue
        height = _as_int(fmt.get("height"))
        quality = f"{height}p" if height > 0 else _clean(
            fmt.get("format_note") or fmt.get("resolution"), 20
        )
        filesize = _as_int(
            fmt.get("filesize") or fmt.get("filesize_approx") or 0
        )
        label = "HLS" if manifest else ("MP4" if ext in {"", "mp4"} else ext.upper())
        stream = _stream(
            site_label,
            str(release.get("title") or ""),
            safe,
            quality,
            label,
            "Official page",
            source="page",
            filesize=filesize,
            height=height,
            format_id=str(fmt.get("format_id") or ""),
            content_kind=content_kind,
            probe_duration=probe_duration,
            release_duration=release_duration,
        )
        if stream:
            rows.append(stream)
    rows.sort(
        key=lambda row: (
            bool(row.get("is_full")),
            _quality_rank(row.get("quality")),
            int(row.get("filesize") or 0),
        ),
        reverse=True,
    )
    return rows[:MAX_PAGE_STREAMS]


# --------------------------------------------------------------------------- #
# Public page adapters (HTML-only, no login/paywall/cookie bypass)
# --------------------------------------------------------------------------- #

ADAPTER_TIMEOUT_SECONDS = 15
ADAPTER_MAX_BYTES = 1_500_000
ADAPTER_MAX_REDIRECTS = 3
_ADAPTER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)

_ADAPTER_MESSAGES: Dict[str, str] = {
    "page_missing": "The official page was not found (404).",
    "age_gate": (
        "The official page asks for age confirmation; the adapter does not bypass it. "
        "Use the official trailer/sample or TorBox availability."
    ),
    "consent_wall": (
        "The official page asks for privacy/cookie consent; the adapter does not "
        "bypass it. Use the official trailer/sample or TorBox availability."
    ),
    "paywall": (
        "The official page only exposes a public preview; the full video needs a "
        "subscription. Use TorBox availability."
    ),
    "blocked": "The page rejects automated access (Cloudflare/bot check).",
    "redirect_blocked": (
        "The official page redirects to a domain outside the registry; analysis "
        "stopped."
    ),
    "too_large": "The page data is too large to analyze.",
    "http_error": "The page returned an HTTP error.",
    "not_html": "The page did not return HTML.",
    "no_public_preview": (
        "The official page has no downloadable public preview."
    ),
    "js_required": (
        "The official page loads content through JavaScript; the HTML adapter does "
        "not run a browser and does not bypass the age gate."
    ),
    "preview_unavailable": (
        "The public preview on the page could not be verified as media."
    ),
}


def _decode_adapter_url(raw: Any) -> str:
    """Decode a URL embedded in HTML/JSON and return a safe public HTTPS URL."""
    text = str(raw or "").strip()
    text = (
        text.replace("\\/", "/")
        .replace("\\u0026", "&")
        .replace("\\u003d", "=")
        .replace("\\u002F", "/")
    )
    text = html_lib.unescape(text)
    return _safe_media_url(text)


def _adapter_fetch(page_url: str, site: Dict[str, Any]) -> Dict[str, Any]:
    """Fetch one public HTML page, following only registry-owned redirects."""
    current = page_url
    headers = {
        "User-Agent": _ADAPTER_UA,
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-US,en;q=0.9",
    }
    for _ in range(ADAPTER_MAX_REDIRECTS + 1):
        try:
            response = dns_pin.fetch_response(
                current,
                headers=headers,
                timeout=(6, ADAPTER_TIMEOUT_SECONDS),
                allow_redirects=False,
                stream=True,
            )
        except requests.RequestException:
            return {"ok": False, "code": "http_error"}
        try:
            status = int(response.status_code)
            location = str(response.headers.get("Location") or "")
            if 300 <= status < 400 and location:
                target = _decode_adapter_url(urljoin(current, location))
                if not target:
                    return {"ok": False, "code": "redirect_blocked"}
                host = str(urlparse(target).hostname or "").rstrip(".").lower()
                if not _host_allowed(host, site):
                    return {"ok": False, "code": "redirect_blocked"}
                current = target
                continue
            if status == 404:
                return {"ok": False, "code": "page_missing"}
            if status in (401, 403, 429):
                return {"ok": False, "code": "blocked"}
            if status >= 400:
                return {"ok": False, "code": "http_error"}
            content_type = str(response.headers.get("Content-Type") or "").lower()
            if content_type and "html" not in content_type:
                return {"ok": False, "code": "not_html"}
            chunks: List[bytes] = []
            total = 0
            try:
                for chunk in response.iter_content(65536):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > ADAPTER_MAX_BYTES:
                        return {"ok": False, "code": "too_large"}
                    chunks.append(chunk)
            except requests.RequestException:
                return {"ok": False, "code": "http_error"}
            return {
                "ok": True,
                "html": b"".join(chunks).decode("utf-8", "replace"),
            }
        finally:
            response.close()
    return {"ok": False, "code": "redirect_blocked"}


def _adapter_wall(html: str) -> str:
    """Return a known public wall code before any site-specific extraction."""
    match = re.search(r"<title[^>]*>(.*?)</title>", html or "", re.I | re.S)
    title = _clean(match.group(1) if match else "", 200).casefold()
    if "page not found" in title or "404 not found" in title:
        return "page_missing"
    if any(
        marker in title
        for marker in ("just a moment", "attention required", "access denied")
    ):
        return "blocked"
    if "privacy policy acceptance" in title:
        return "consent_wall"
    if (
        "年齢チェック" in (html or "")
        or "age verification" in title
        or "age check" in title
        or "age gate" in title
    ):
        return "age_gate"
    return ""


def _adapter_result(
    code: str = "", streams: Optional[List[Dict[str, Any]]] = None
) -> Dict[str, Any]:
    rows = list(streams or [])
    return {
        "ok": bool(rows),
        "code": "" if rows else code,
        "streams": rows,
        "message": "" if rows else _ADAPTER_MESSAGES.get(code, ""),
    }


def _adapter_brazzers(
    html: str,
    page_url: str,
    release: Dict[str, Any],
    site_label: str,
) -> Dict[str, Any]:
    """Brazzers exposes a public ``mediabook`` preview for the current scene.

    Only the first ``data-mediabook-src`` is used: later hits belong to related
    scene cards.  It is a preview (sample), never the full scene.
    """
    match = re.search(r'data-mediabook-src=["\']([^"\']+)["\']', html or "", re.I)
    if not match:
        return _adapter_result("no_public_preview")
    safe = _decode_adapter_url(match.group(1))
    if not safe or not _verify_media_url(safe):
        return _adapter_result("preview_unavailable")
    stream = _stream(
        site_label,
        str(release.get("title") or ""),
        safe,
        _quality_from_url(safe),
        "MP4",
        "Page preview",
        source="adapter",
        content_kind="sample",
        release_duration=_as_int(release.get("duration_sec"), 0),
    )
    return _adapter_result(streams=[stream] if stream else [])


def _adapter_caribbeancom(
    html: str,
    page_url: str,
    release: Dict[str, Any],
    site_label: str,
) -> Dict[str, Any]:
    """Caribbeancom publishes a free sample URL in its ``Movie`` JSON."""
    match = re.search(r'"sample_flash_url"\s*:\s*"([^"]+)"', html or "")
    if not match:
        return _adapter_result("no_public_preview")
    safe = _decode_adapter_url(match.group(1))
    if not safe or not _verify_media_url(safe):
        return _adapter_result("preview_unavailable")
    stream = _stream(
        site_label,
        str(release.get("title") or ""),
        safe,
        _quality_from_url(safe),
        "MP4",
        "Official sample",
        source="adapter",
        content_kind="sample",
        release_duration=_as_int(release.get("duration_sec"), 0),
    )
    return _adapter_result(streams=[stream] if stream else [])


def _adapter_no_preview(
    html: str,
    page_url: str,
    release: Dict[str, Any],
    site_label: str,
) -> Dict[str, Any]:
    """Sites whose public page only shows a login/privacy/age wall."""
    return _adapter_result("no_public_preview")


def _adapter_spa_only(
    html: str,
    page_url: str,
    release: Dict[str, Any],
    site_label: str,
) -> Dict[str, Any]:
    """The page is a JavaScript shell; do not run a browser or pass its gate."""
    return _adapter_result("js_required")


_SITE_ADAPTERS = {
    "brazzers": _adapter_brazzers,
    "1pondo": _adapter_spa_only,
    "kink": _adapter_no_preview,
    "caribbeancom": _adapter_caribbeancom,
}


def _adapter_probe(
    release: Dict[str, Any],
    site: Dict[str, Any],
    page_url: str,
) -> Dict[str, Any]:
    """Try the registry page's public HTML adapter.

    The adapter never logs in, accepts consent, solves a challenge or uses
    cookies.  A wall is reported as a limitation, and every extracted URL is
    labelled as a sample.
    """
    parser = _SITE_ADAPTERS.get(str(site.get("id") or ""))
    if parser is None:
        return _adapter_result("no_public_preview")
    fetched = _adapter_fetch(page_url, site)
    if not fetched.get("ok"):
        return _adapter_result(str(fetched.get("code") or "http_error"))
    html = str(fetched.get("html") or "")
    wall = _adapter_wall(html)
    if wall:
        return _adapter_result(wall)
    return parser(
        html,
        page_url,
        release,
        str(site.get("label") or release.get("site") or ""),
    )


# --------------------------------------------------------------------------- #
# Cache
# --------------------------------------------------------------------------- #


def _cache_get(key: str) -> Optional[Tuple[Dict[str, Any], int, int]]:
    now = _now()
    with _CACHE_LOCK:
        entry = _CACHE.get(key)
        if not entry:
            return None
        stored_at, ttl, payload = entry
        age = now - stored_at
        if age >= ttl:
            _CACHE.pop(key, None)
            return None
    return copy.deepcopy(payload), max(0, int(age)), int(ttl)


def _cache_set(key: str, payload: Dict[str, Any], ttl: int) -> None:
    with _CACHE_LOCK:
        _CACHE[key] = (_now(), int(ttl), copy.deepcopy(payload))
        while len(_CACHE) > CACHE_MAX_ENTRIES:
            _CACHE.pop(next(iter(_CACHE)))


def cache_size() -> int:
    with _CACHE_LOCK:
        return len(_CACHE)


# --------------------------------------------------------------------------- #
# Public entry point
# --------------------------------------------------------------------------- #


def _release_public(release: Dict[str, Any]) -> Dict[str, Any]:
    category = (
        "jav"
        if str(release.get("metadata_endpoint") or "").strip().lower() == "jav"
        else "english_adult"
    )
    return {
        "id": _clean(release.get("id"), 64),
        "title": _clean(release.get("title"), 240),
        "site": _clean(release.get("site"), 120),
        "network": _clean(release.get("network"), 120),
        "date": _clean(release.get("date"), 10),
        "external_id": _clean(release.get("external_id"), 48),
        "poster_url": _safe_media_url(release.get("poster_url")),
        "page_url": _safe_media_url(release.get("url")),
        "category": category,
    }


def _warning(code: str, message: str) -> Dict[str, str]:
    return {"code": code, "message": message}


def sources_for(
    release: Dict[str, Any],
    *,
    probe_page: bool = False,
    force: bool = False,
) -> Dict[str, Any]:
    """Return local-engine streams for one normalized catalog release.

    ``probe_page=False`` only reads the trailer already present on the release
    card, so the detail modal can show a source immediately.  ``probe_page=True``
    also asks yt-dlp for formats on the release's official registry page.
    """
    started = _now()
    release_id = str(release.get("id") or "").strip()
    if not release_id:
        raise SourceError("The release has no metadata ID.", 400)

    site = _site_for_url(release.get("url"))
    page_url = _safe_media_url(release.get("url")) if site else ""
    page_allowed = bool(site and page_url)
    site_label = (
        str(site.get("label") or "") if site else str(release.get("site") or "")
    )

    key = f"{release_id}:{'page' if probe_page else 'base'}"
    if not force:
        cached = _cache_get(key)
        if cached is not None:
            payload, age, ttl = cached
            payload["cache_state"] = {
                "hit": True,
                "age_seconds": age,
                "ttl": ttl,
            }
            payload["elapsed_ms"] = int((_now() - started) * 1000)
            return payload

    streams: List[Dict[str, Any]] = []
    warnings: List[Dict[str, str]] = []
    trailer = trailer_stream(release, site_label)
    if trailer:
        streams.append(trailer)

    ytdlp_path = _resolve_ytdlp()
    probe: Dict[str, Any] = {
        "requested": bool(probe_page),
        "ok": False,
        "code": "",
        "ytdlp_available": bool(ytdlp_path),
    }
    ttl = CACHE_TTL_SECONDS

    if probe_page:
        if not page_allowed:
            probe["code"] = "page_not_registry"
            warnings.append(
                _warning(
                    "page_not_registry",
                    (
                        "This release page is not an official registry domain, so "
                        "yt-dlp analysis was skipped. Use the official trailer/sample "
                        "or TorBox availability."
                    ),
                )
            )
        elif not ytdlp_path:
            probe["code"] = "ytdlp_missing"
            warnings.append(
                _warning("ytdlp_missing", _PROBE_MESSAGES["ytdlp_missing"])
            )
            ttl = CACHE_TTL_ERROR_SECONDS
        else:
            result = _probe_page(page_url)
            if not result.get("ok"):
                code = str(result.get("code") or "error")
                probe["code"] = code
                message = _PROBE_MESSAGES.get(code, _PROBE_MESSAGES["error"])
                warnings.append(
                    _warning(
                        "page_probe_failed",
                        f"{site_label or 'Site'}: {message}",
                    )
                )
                ttl = CACHE_TTL_ERROR_SECONDS
            else:
                page_streams = _page_streams(
                    result.get("info") or {}, release, site_label
                )
                if page_streams:
                    probe["ok"] = True
                    streams.extend(page_streams)
                else:
                    probe["code"] = "page_no_streams"
                    warnings.append(
                        _warning(
                            "page_no_streams",
                            (
                                f"{site_label or 'Site'}: the page has no yt-dlp "
                                "downloadable media stream."
                            ),
                        )
                    )
                    ttl = CACHE_TTL_ERROR_SECONDS

    if probe_page and page_allowed and not probe.get("ok"):
        page_present = any(stream.get("source") == "page" for stream in streams)
        if not page_present:
            adapter = _adapter_probe(release, site, page_url)
            adapter_streams = adapter.get("streams") or []
            probe["adapter"] = {
                "code": str(adapter.get("code") or ""),
                "streams": len(adapter_streams),
            }
            if adapter_streams:
                probe["adapter_ok"] = True
                streams.extend(adapter_streams)
                ttl = CACHE_TTL_SECONDS
            elif adapter.get("code"):
                warnings.append(
                    _warning(
                        "page_adapter",
                        f"{site_label or 'Site'}: {adapter.get('message') or _ADAPTER_MESSAGES['no_public_preview']}",
                    )
                )

    if not streams and not page_allowed:
        warnings.append(
            _warning(
                "sources_empty",
                (
                    "There is no direct trailer/sample and the release page is not an "
                    "official registry domain. Use TorBox availability."
                ),
            )
        )

    seen: set = set()
    unique_streams: List[Dict[str, Any]] = []
    for stream in streams:
        url = str(stream.get("url") or "")
        if not url or url in seen:
            continue
        seen.add(url)
        unique_streams.append(stream)
    unique_streams = unique_streams[:MAX_STREAMS]
    # Full page streams first, then unverified page formats, trailers last.
    unique_streams.sort(
        key=lambda row: (
            0 if row.get("is_full") else 2 if row.get("source") == "trailer" else 1,
            -_quality_rank(row.get("quality")),
            -int(row.get("filesize") or 0),
        )
    )

    full_count = sum(1 for row in unique_streams if row.get("is_full"))
    sample_count = sum(
        1
        for row in unique_streams
        if row.get("source") in ("page", "adapter")
        and row.get("content_kind") == "sample"
    )
    trailer_count = sum(1 for row in unique_streams if row.get("source") == "trailer")
    if sample_count and not full_count:
        warnings.append(
            _warning(
                "page_sample_only",
                (
                    f"{site_label or 'Site'}: the page only contains a trailer/sample, "
                    "not the full video. Use TorBox availability for the complete "
                    "release."
                ),
            )
        )
    if full_count:
        warnings.append(
            _warning(
                "page_full_verified",
                (
                    f"{site_label or 'Site'}: {full_count} official page stream"
                    f"{'' if full_count == 1 else 's'} match the release duration and "
                    "are marked as full video."
                ),
            )
        )

    if trailer and page_allowed:
        capability = "trailer+page"
    elif trailer:
        capability = "trailer"
    elif page_allowed:
        capability = "page"
    else:
        capability = "metadata"
    if full_count:
        capability = "full+page" if page_allowed else "full"
    elif sample_count and page_allowed:
        capability = "sample+page"

    site_advice = (
        adult_registry.source_advice(site)
        if site
        else {
            "capability": "mixed",
            "label": adult_registry.SOURCE_LABELS["mixed"],
            "note": adult_registry.SOURCE_NOTES["mixed"],
        }
    )
    _notes = {
        "torbox_cached": "Available directly in your TorBox account; no need to download from the swarm.",
        "torrent_uncached": "TorBox downloads from the swarm and then stores it in the cloud.",
        "nzb_other": "Usenet via TorBox; NZB size follows the indexer.",
    }
    recommended = source_priority.recommended_order(
        {"torbox_cached": 0, "torrent_uncached": 0, "nzb_other": 0}
    )
    recommended = [row for row in recommended if row["id"] in _notes]
    for row in recommended:
        row["note"] = _notes[row["id"]]
    recommended.append(
        {
            "id": "local_full",
            "rank": source_priority.rank_of("ytdlp"),
            "label": "Full video yt-dlp/aria2c",
            "note": (
                "Only official page streams whose duration matches the metadata."
                if full_count
                else "No verified full video stream for this release yet."
            ),
            "available": bool(full_count),
        }
    )

    payload: Dict[str, Any] = {
        "ok": True,
        "release": _release_public(release),
        "site": site_label,
        "page_url": page_url,
        "release_page_url": page_url,
        "release_page_label": "Open release page",
        "page_allowed": page_allowed,
        "capability": capability,
        "site_advice": site_advice,
        "recommended_order": recommended,
        "probe": probe,
        "streams": unique_streams,
        "full_count": full_count,
        "sample_count": sample_count,
        "trailer_count": trailer_count,
        "verified_full": full_count > 0,
        "warnings": warnings,
    }
    _cache_set(key, payload, ttl)
    payload["cache_state"] = {"hit": False, "age_seconds": 0, "ttl": ttl}
    payload["elapsed_ms"] = int((_now() - started) * 1000)
    return payload