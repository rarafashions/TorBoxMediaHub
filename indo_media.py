"""Direct media discovery for the curated Indonesian sites.

Smart Indo Finder cards point at a release *page*.  TorBox WebDL can read some
of those pages, but the local engine (``aria2c``/``yt-dlp``) needs the media
URL itself.  This module reads the page a visitor sees and reports the media
URLs the site publishes there, in the same card shape
:mod:`adult_streams` uses, so the existing "Download sources" panel works.

Extraction is deliberately conservative:

- Only a page owned by a registered site is read (``indo_sites`` ownership
  check), and only URLs whose host is in that site's ``media_domains`` are
  reported.  A page can therefore never turn this module into a generic
  fetcher for arbitrary hosts.
- Every strategy is something the page publishes to a plain browser:
  ``<video>``/``<source>`` tags, the base64 payload of a WordPress player
  iframe, or the player's own JSON config endpoint.  No token is decrypted and
  no login, cookie, age wall or bot check is bypassed; a site that hides its
  stream behind a signed player reports no stream and the UI says so.
- Media is never downloaded or proxied here.  The URL is handed to the local
  engine, which fetches it itself.
"""

from __future__ import annotations

import base64
import binascii
import html as html_lib
import json
import re
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, unquote, urlparse

from bs4 import BeautifulSoup

import adult_site_search as base
import indo_sites

MAX_STREAMS = 6
CACHE_TTL_SECONDS = 900
CACHE_MAX_ENTRIES = 200
MAX_URL_LEN = 2048

_MEDIA_RE = re.compile(r"https?://[^\s\"'<>\\]+?\.(?:mp4|m3u8)(?:\?[^\s\"'<>\\]*)?", re.I)
_SIZE_RE = re.compile(r"_(\d{3,4})x(\d{3,4})_", re.I)
_QUALITY_RE = re.compile(r"_(\d{3,4})p?[._-]", re.I)

# Per-site media policy.  ``media_domains`` is the allowlist for the final media
# URL; ``embed_domains`` (when present) is the player host whose JSON config the
# release page embeds.  Anything not listed here is ignored on purpose.
SITE_MEDIA: Dict[str, Dict[str, Any]] = {
    "bokepking": {"media_domains": ("bokepking.cam",)},
    "kingbokep": {"media_domains": ("kingbokep.video",)},
    "pornone": {"media_domains": ("pornone.com",)},
    "bokepmontok": {
        "media_domains": ("streamsilk.fyi", "bokepmontok.com"),
        # WordPress "clean-tube-player" iframe on the site's own host.
        "plugin_prefix": "/wp-content/plugins/",
    },
    "drbokep18": {
        "media_domains": ("drstream.cc",),
        "embed_domains": ("pemersatu.link",),
        "config": True,
    },
    "pasarbokep": {
        "media_domains": ("pasarbokep.co",),
        # Next.js site: the release page itself carries no media URL, but its
        # own public JSON API publishes the player URL the CDN path is built
        # from (see ``_NEXT_WATCH``).
        "api": True,
    },
    "kayatan": {
        "media_domains": ("kayatan.vip",),
        "api": True,
    },
    "lootedpinay": {
        # The site lives on ``.ph`` but serves media from its own ``.cc`` CDN.
        "media_domains": ("lootedpinay.cc",),
        "api": True,
    },
    "sebokep": {
        # Same pemersatu.link player family as Drbokep: the release page embeds
        # the player, whose public config lists a drstream HLS manifest (its
        # segments are the ``master_00N.ts`` files the site publishes).
        "media_domains": ("drstream.cc",),
        "embed_domains": ("pemersatu.link",),
        "config": True,
    },
}

_CACHE: "OrderedDict[str, Tuple[float, Dict[str, Any]]]" = OrderedDict()
_LOCK = threading.Lock()

SUPPORTED_SITE_IDS = tuple(SITE_MEDIA)


class MediaError(ValueError):
    """Raised when a direct-media request is invalid."""


# --------------------------------------------------------------------------- #
# URL safety
# --------------------------------------------------------------------------- #


def _host(raw: str) -> str:
    try:
        return str(urlparse(raw).hostname or "").rstrip(".").lower()
    except ValueError:
        return ""


def _host_in(domains: Tuple[str, ...], host: str) -> bool:
    for domain in domains:
        domain = str(domain or "").strip().lower()
        if domain and (host == domain or host.endswith("." + domain)):
            return True
    return False


def _public_https(raw: Any, domains: Tuple[str, ...]) -> str:
    """Return a clean https URL on an allowed host, or an empty string."""
    text = html_lib.unescape(str(raw or "")).strip().replace("\\/", "/")
    if text.startswith("//"):
        text = "https:" + text
    if not text.lower().startswith("https://") or len(text) > MAX_URL_LEN:
        return ""
    try:
        parsed = urlparse(text)
    except ValueError:
        return ""
    if parsed.scheme != "https" or not parsed.hostname:
        return ""
    if parsed.username or parsed.password:
        return ""
    host = str(parsed.hostname).rstrip(".").lower()
    if not host or base._host_is_private(host):
        return ""
    if not _host_in(domains, host):
        return ""
    return text.split("#", 1)[0]


def _is_media(url: str) -> bool:
    path = urlparse(url).path.lower()
    return path.endswith(".mp4") or path.endswith(".m3u8")


def media_allowed(site_id: Any, raw_url: Any) -> str:
    """Return the URL when it is a public HTTPS link on a site's media allowlist.

    Playback and segment proxying reuse this: a browser request can therefore
    never turn the proxy into a generic fetcher, because only hosts a registered
    Indonesian site publishes for itself are accepted.
    """
    policy = SITE_MEDIA.get(str(site_id or "").strip().lower())
    if not policy:
        return ""
    return _public_https(raw_url, tuple(policy.get("media_domains") or ()))


def site_referer(site_id: Any) -> str:
    """Site origin used as ``Referer`` when a CDN checks the request origin."""
    entry = indo_sites.SITE_BY_ID.get(str(site_id or "").strip().lower()) or {}
    domains = entry.get("domains") or ()
    host = str(domains[0] if domains else "").strip().lower()
    return f"https://{host}/" if host else ""


def stream_path(site_id: Any, raw_url: Any) -> str:
    """Local proxy URL for one site media link, or ``""`` when not allowed."""
    key = str(site_id or "").strip().lower()
    url = media_allowed(key, raw_url)
    if not url:
        return ""
    return (
        "/api/adult/indo-site/stream?site="
        + quote(key, safe="")
        + "&url="
        + quote(url, safe="")
    )


def _quality_of(url: str) -> str:
    match = _SIZE_RE.search(urlparse(url).path)
    if match:
        return f"{match.group(2)}p"
    match = _QUALITY_RE.search(urlparse(url).path)
    if match:
        return f"{match.group(1)}p"
    return ""


# --------------------------------------------------------------------------- #
# Page markup readers
# --------------------------------------------------------------------------- #


def _media_from_markup(markup: str, domains: Tuple[str, ...]) -> List[str]:
    """Media URLs published by ``<video>``/``<source>`` tags, then plain text."""
    found: List[str] = []

    def add(raw: Any) -> None:
        url = _public_https(raw, domains)
        if url and _is_media(url) and url not in found:
            found.append(url)

    try:
        soup = BeautifulSoup(markup or "", "html.parser")
    except Exception:
        soup = None
    if soup is not None:
        for node in soup.find_all(["video", "source"]):
            for attr in ("src", "data-src", "data-url", "data-file"):
                add(node.get(attr))
    # Some players keep the URL in a JSON blob or an inline attribute; only
    # hosts from the site's own media allowlist survive this scan.
    for match in _MEDIA_RE.finditer(markup or ""):
        add(match.group(0))
    return found


def _decode_plugin_payload(iframe_url: str) -> str:
    """Decode the ``q=<base64>`` payload of a WordPress player iframe."""
    query = urlparse(iframe_url).query
    for part in query.split("&"):
        if not part.startswith("q="):
            continue
        raw = unquote(part[2:])
        try:
            return base64.b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8", "replace")
        except (binascii.Error, ValueError):
            return ""
    return ""


def _plugin_iframes(markup: str, prefix: str, domains: Tuple[str, ...]) -> List[str]:
    try:
        soup = BeautifulSoup(markup or "", "html.parser")
    except Exception:
        return []
    urls: List[str] = []
    for node in soup.find_all("iframe"):
        raw = node.get("src") or node.get("data-src") or ""
        url = _public_https(raw, domains)
        if not url or urlparse(url).path.startswith(prefix) is False:
            continue
        if url not in urls:
            urls.append(url)
    return urls


def _config_urls(embed_markup: str) -> List[str]:
    """Config paths published by a player page (``"configPath":"..."``)."""
    urls: List[str] = []
    for match in re.finditer(r'"configPath"\s*:\s*"([^"]+)"', embed_markup or ""):
        # The path is embedded in a <script> string, so JSON escapes survive;
        # only the slash and \uXXXX escapes need undoing.
        path = match.group(1).replace("\\/", "/")
        path = re.sub(
            r"\\u([0-9a-fA-F]{4})",
            lambda m: chr(int(m.group(1), 16)),
            path,
        )
        if path.startswith("/") and path not in urls:
            urls.append(path)
    return urls


def _config_media(config_markup: str, domains: Tuple[str, ...]) -> List[str]:
    try:
        payload = json.loads(config_markup)
    except (TypeError, ValueError):
        return []
    rows = payload.get("urls") if isinstance(payload, dict) else None
    found: List[str] = []
    if isinstance(rows, list):
        for row in rows:
            url = _public_https(row.get("url") if isinstance(row, dict) else row, domains)
            if url and _is_media(url) and url not in found:
                found.append(url)
    for match in _MEDIA_RE.finditer(config_markup or ""):
        url = _public_https(match.group(0), domains)
        if url and _is_media(url) and url not in found:
            found.append(url)
    return found


# --------------------------------------------------------------------------- #
# Extraction
# --------------------------------------------------------------------------- #


def _fetch_site(url: str, site_id: str, domains: Tuple[str, ...]) -> Dict[str, Any]:
    synthetic = {"id": f"{site_id}:media", "domains": domains}
    return base._fetch(url, synthetic)


def _extract(site_id: str, page_url: str, markup: str) -> Dict[str, Any]:
    policy = SITE_MEDIA.get(site_id) or {}
    media_domains = tuple(policy.get("media_domains") or ())
    warnings: List[Dict[str, str]] = []
    rows: List[str] = []

    rows.extend(_media_from_markup(markup, media_domains))

    if not rows and policy.get("plugin_prefix"):
        # WordPress player iframe on the site's own host: its q= payload is the
        # <video> tag, and the iframe page repeats the <source> tag.
        for iframe in _plugin_iframes(
            markup, str(policy["plugin_prefix"]), tuple(indo_sites.SITE_BY_ID[site_id]["domains"])
        ):
            decoded = _decode_plugin_payload(iframe)
            rows.extend(_media_from_markup(decoded, media_domains))
            if rows:
                break
            fetched = _fetch_site(
                iframe, site_id, tuple(indo_sites.SITE_BY_ID[site_id]["domains"])
            )
            if fetched.get("ok"):
                rows.extend(_media_from_markup(fetched.get("text") or "", media_domains))
            if rows:
                break

    if not rows and policy.get("config") and policy.get("embed_domains"):
        rows.extend(_extract_from_player_config(site_id, markup, policy, media_domains))

    if not rows and policy.get("api"):
        rows.extend(_extract_next_watch(site_id, page_url, media_domains))

    deduped: List[str] = []
    for url in rows:
        if url not in deduped:
            deduped.append(url)
    deduped = deduped[:MAX_STREAMS]

    label = str((indo_sites.SITE_BY_ID.get(site_id) or {}).get("label") or site_id)
    if not deduped:
        warnings.append(
            {
                "provider": site_id,
                "code": "no_direct_media",
                "message": (
                    f"{label} does not publish direct media URLs on this page; "
                    "open the release page or use the player/local download."
                ),
            }
        )
    return {"urls": deduped, "warnings": warnings}


def _extract_from_player_config(
    site_id: str, markup: str, policy: Dict[str, Any], media_domains: Tuple[str, ...]
) -> List[str]:
    embed_domains = tuple(policy.get("embed_domains") or ())
    try:
        soup = BeautifulSoup(markup or "", "html.parser")
    except Exception:
        return []
    for node in soup.find_all("iframe"):
        embed = _public_https(node.get("src") or node.get("data-src") or "", embed_domains)
        if not embed:
            continue
        fetched = _fetch_site(embed, site_id, embed_domains)
        if not fetched.get("ok"):
            continue
        embed_markup = fetched.get("text") or ""
        for path in _config_urls(embed_markup):
            if not path.startswith("/"):
                continue
            config_url = f"https://{_host(embed)}{path}"
            config = _fetch_site(config_url, site_id, embed_domains)
            if not config.get("ok"):
                continue
            rows = _config_media(config.get("text") or "", media_domains)
            if rows:
                return rows
    return []


# --------------------------------------------------------------------------- #
# Next.js "watch" sites
# --------------------------------------------------------------------------- #
#
# PasarBokep, Kayatan and LootedPinay run the same Next.js front-end: the
# release page carries no media URL, but the site's own JSON API
# (``/api/videos/<id>``) lists ``sources``.  One of those sources points at the
# site's player, and the player's path segment is *also* the CDN directory:
#
#   base64("<internal-id>-<slug>:<len*106>")  ->  cdn.<site>/<token>/master.m3u8
#
# So the manifest URL is read straight out of the public API payload.  Nothing
# is decrypted or signature-guessed; a wrong token simply makes the CDN answer
# 404 and the stream is dropped.
_NEXT_WATCH_PATH_RE = re.compile(r"^/watch/(\d{1,9})/")

# site_id -> (API origin, player-URL token pattern, CDN host)
_NEXT_WATCH: Dict[str, Tuple[str, "re.Pattern[str]", str]] = {
    "pasarbokep": (
        "https://www.pasarbokep.co",
        re.compile(r"https?://player\.sebokep\.vip/pasarbokep/([A-Za-z0-9_\-]+)"),
        "cdn.pasarbokep.co",
    ),
    "kayatan": (
        "https://kayatan.vip",
        re.compile(r"https?://player\.kayatan\.vip/kayatan/([A-Za-z0-9_\-]+)"),
        "cdn.kayatan.vip",
    ),
    "lootedpinay": (
        "https://lootedpinay.ph",
        # The player URL carries the CDN directory as an escaped ``src`` param.
        re.compile(
            r"https?://vids\.lootedpinay\.cc/\?src=https?%3A%2F%2Fcdn\.lootedpinay\.cc"
            r"%2F([A-Za-z0-9_\-]+)"
        ),
        "cdn.lootedpinay.cc",
    ),
}

# Kept for the PasarBokep-specific tests and callers.
_PASARBOKEP_TOKEN_RE = _NEXT_WATCH["pasarbokep"][1]
_PASARBOKEP_QUALITY_RE = re.compile(r"^(\d{3,4})p/index\.m3u8$")


def _next_watch_video_id(page_url: str) -> str:
    """Return the numeric API id of a ``/watch/<id>/<slug>`` page URL."""
    try:
        path = urlparse(page_url).path
    except ValueError:
        return ""
    match = _NEXT_WATCH_PATH_RE.match(path)
    return match.group(1) if match else ""


def _next_watch_token(api_text: str, pattern: "re.Pattern[str]") -> str:
    """Extract the CDN directory token from the API's ``sources`` list."""
    match = pattern.search(api_text or "")
    if not match:
        return ""
    token = match.group(1).strip().rstrip("=")
    # The player uses the token verbatim as a path segment.
    if len(token) < 8 or not re.fullmatch(r"[A-Za-z0-9_\-]+", token):
        return ""
    return token


def _next_watch_manifest(token: str, cdn_host: str) -> str:
    return f"https://{cdn_host}/{token}/master.m3u8" if token else ""


def _extract_next_watch(
    site_id: str, page_url: str, media_domains: Tuple[str, ...]
) -> List[str]:
    """Resolve a Next.js watch site to its HLS manifest via the public API."""
    spec = _NEXT_WATCH.get(site_id)
    if not spec:
        return []
    api_origin, token_re, cdn_host = spec
    video_id = _next_watch_video_id(page_url)
    if not video_id:
        return []
    domains = tuple(indo_sites.SITE_BY_ID[site_id]["domains"])
    fetched = _fetch_site(f"{api_origin}/api/videos/{video_id}", site_id, domains)
    if not fetched.get("ok"):
        return []
    manifest = _public_https(
        _next_watch_manifest(_next_watch_token(fetched.get("text") or "", token_re), cdn_host),
        media_domains,
    )
    if not manifest:
        return []
    # Only report the manifest once the CDN actually serves it.
    if not _fetch_site(manifest, site_id, media_domains).get("ok"):
        return []
    return [manifest]


# PasarBokep aliases (the original names remain part of the module API).
_pasarbokep_video_id = _next_watch_video_id


def _pasarbokep_play_token(api_text: str) -> str:
    return _next_watch_token(api_text, _PASARBOKEP_TOKEN_RE)


def _pasarbokep_manifest(token: str) -> str:
    return _next_watch_manifest(token, "cdn.pasarbokep.co")


def _extract_pasarbokep(
    site_id: str, page_url: str, markup: str, media_domains: Tuple[str, ...]
) -> List[str]:
    return _extract_next_watch(site_id, page_url, media_domains)


def _stream_card(site_id: str, title: str, url: str) -> Dict[str, Any]:
    label = str((indo_sites.SITE_BY_ID.get(site_id) or {}).get("label") or site_id)
    ext = urlparse(url).path.lower()
    is_hls = ext.endswith(".m3u8")
    quality = _quality_of(url)
    name = " · ".join(part for part in (label, quality or ("HLS" if is_hls else "MP4")) if part)
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", str(title or "")).strip(" .")
    filename = (stem[:110] or "video") + (".m3u8" if is_hls else ".mp4")
    return {
        "name": name,
        "title": name,
        "url": url,
        "quality": quality,
        "behaviorHints": {"filename": filename},
        "playable": True,
        "is_hls": is_hls,
        # aria2c downloads a plain MP4; an HLS manifest needs yt-dlp/ffmpeg.
        "route_hint": "yt_dlp_candidate" if is_hls else "aria2_candidate",
        "site": site_id,
        "site_label": label,
        "source_kind": "indo_site",
        # Same-origin proxy: these CDNs send no CORS headers, so the inline
        # player and hls.js need the bytes to come from this server.
        "proxy_url": stream_path(site_id, url),
    }


def _cache_get(key: str) -> Optional[Dict[str, Any]]:
    now = time.monotonic()
    with _LOCK:
        entry = _CACHE.get(key)
        if not entry:
            return None
        stored, payload = entry
        if now - stored > CACHE_TTL_SECONDS:
            _CACHE.pop(key, None)
            return None
        _CACHE.move_to_end(key)
    return dict(payload)


def _cache_set(key: str, payload: Dict[str, Any]) -> None:
    with _LOCK:
        _CACHE[key] = (time.monotonic(), payload)
        _CACHE.move_to_end(key)
        while len(_CACHE) > CACHE_MAX_ENTRIES:
            _CACHE.popitem(last=False)


def reset_state_for_tests() -> None:
    with _LOCK:
        _CACHE.clear()


def streams_for(site_id: Any, raw_url: Any, force: bool = False) -> Dict[str, Any]:
    """Return the media URLs a registered Indonesian site page publishes."""
    key_site = str(site_id or "").strip().lower()
    page_url = str(raw_url or "").strip()
    if key_site not in SITE_MEDIA:
        raise MediaError("This Indo site does not expose direct media URLs.")
    if not indo_sites.page_belongs_to_site(key_site, page_url):
        raise MediaError("This URL does not belong to a registered Indo site.")

    cache_key = f"{key_site}|{page_url}"
    if not force:
        cached = _cache_get(cache_key)
        if cached is not None:
            return {**cached, "cached": True}

    site = indo_sites.SITE_BY_ID[key_site]
    fetched = base._fetch(page_url, site)
    if not fetched.get("ok"):
        code = str(fetched.get("code") or "network")
        raise MediaError(indo_sites._message(code, str(site.get("label") or key_site)))

    extracted = _extract(key_site, page_url, fetched.get("text") or "")
    meta = _page_meta(fetched.get("text") or "")
    title = str(meta.get("title") or "")
    streams = [_stream_card(key_site, title, url) for url in extracted["urls"]]
    payload = {
        "ok": True,
        "streams": streams,
        "page_meta": meta,
        "warnings": extracted["warnings"],
        "site": {"id": key_site, "label": site.get("label") or key_site},
        "url": page_url,
        "cached": False,
    }
    _cache_set(cache_key, payload)
    return payload


def _page_meta(markup: str) -> Dict[str, Any]:
    from adult_streams import page_metadata

    return page_metadata(markup)
