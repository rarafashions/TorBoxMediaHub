"""Server-side media proxy and launcher for the curated Indonesian sites.

The five resolvable Indonesian sites (bokepking, kingbokep, pornone,
bokepmontok, drbokep18) publish direct MP4/HLS URLs on their own CDNs, but
those CDNs do not send CORS headers.  A browser ``<video>`` element and
``hls.js`` therefore cannot read a manifest or its segments cross-origin.

This module streams one validated media URL through the local server and, for
HLS manifests, rewrites every URI so the segments also flow through the proxy.
Only URLs whose host sits on a registered site's media allowlist are ever
fetched, so the endpoint cannot be turned into a generic proxy.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import requests
from flask import Response, jsonify, stream_with_context

import dns_pin
import adult_site_search as base
import indo_media
import indo_sites

USER_AGENT = base.USER_AGENT
_CHUNK = 64 * 1024
_TIMEOUT = (8, 30)
_MAX_HOPS = 3
_MAX_MANIFEST_BYTES = 4 * 1024 * 1024

_URI_ATTR_RE = re.compile(r'(URI=")([^"]+)(")')


class MediaProxyError(ValueError):
    """Raised when a proxy request is invalid or the upstream fails."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def _validate(site_id: Any, raw_url: Any) -> str:
    url = indo_media.media_allowed(site_id, raw_url)
    if not url:
        raise MediaProxyError(
            "This media URL does not belong to the Indo site's official hosts.", 403
        )
    return url


def _is_manifest(url: str, content_type: str) -> bool:
    ct = (content_type or "").split(";")[0].strip().lower()
    if "mpegurl" in ct:
        return True
    return urlparse(url).path.lower().endswith(".m3u8")


def _proxy_path(site_id: str, url: str) -> str:
    return indo_media.stream_path(site_id, url)


def _rewrite_attr_line(line: str, site_id: str, base_url: str) -> str:
    def repl(match: re.Match) -> str:
        target = urljoin(base_url, match.group(2))
        if indo_media.media_allowed(site_id, target):
            return match.group(1) + _proxy_path(site_id, target) + match.group(3)
        return match.group(0)

    return _URI_ATTR_RE.sub(repl, line)


def rewrite_manifest(site_id: str, base_url: str, text: str) -> str:
    """Rewrite every URI in an HLS playlist to flow through the local proxy."""
    out: List[str] = []
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped:
            out.append(line)
            continue
        if stripped.startswith("#"):
            out.append(_rewrite_attr_line(line, site_id, base_url))
            continue
        target = urljoin(base_url, stripped)
        if indo_media.media_allowed(site_id, target):
            out.append(_proxy_path(site_id, target))
        else:
            # Leave an off-allowlist URI untouched rather than dropping the line:
            # hls.js will skip it, but the playlist stays valid for the rest.
            out.append(line)
    return "\n".join(out) + "\n"


def _fetch(site_id: str, url: str, headers: Dict[str, str]) -> requests.Response:
    current = url
    for _ in range(_MAX_HOPS):
        # fetch_response keeps the plain request path and retries through DoH
        # only when the ISP resolver sinkholes the CDN/site host.
        resp = dns_pin.fetch_response(
            current,
            headers=headers,
            stream=True,
            allow_redirects=False,
            timeout=_TIMEOUT,
        )
        if resp.status_code in (301, 302, 303, 307, 308):
            location = (resp.headers.get("Location") or "").strip()
            resp.close()
            if not location:
                raise MediaProxyError("The CDN redirected without a destination.", 502)
            target = urljoin(current, location)
            if not indo_media.media_allowed(site_id, target):
                raise MediaProxyError(
                    "The CDN redirect leaves the site's official hosts.", 403
                )
            current = target
            continue
        return resp
    raise MediaProxyError("Too many CDN redirects.", 502)


def _headers_for(site_id: str, range_header: str) -> Dict[str, str]:
    headers: Dict[str, str] = {
        "User-Agent": USER_AGENT,
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
    }
    referer = indo_media.site_referer(site_id)
    if referer:
        headers["Referer"] = referer
    if range_header:
        headers["Range"] = range_header
    return headers


def _read_manifest(resp: requests.Response) -> str:
    chunks: List[bytes] = []
    total = 0
    try:
        for chunk in resp.iter_content(_CHUNK):
            if not chunk:
                continue
            total += len(chunk)
            if total > _MAX_MANIFEST_BYTES:
                raise MediaProxyError("The manifest is too large.", 413)
            chunks.append(chunk)
    finally:
        resp.close()
    return b"".join(chunks).decode("utf-8", "replace")


def proxy(site_id: Any, raw_url: Any, range_header: str = "") -> Response:
    """Stream one validated site media URL, rewriting HLS on the fly."""
    key = str(site_id or "").strip().lower()
    url = _validate(key, raw_url)
    headers = _headers_for(key, range_header)
    try:
        resp = _fetch(key, url, headers)
    except requests.RequestException:
        raise MediaProxyError("The site CDN did not respond.", 502)

    status = resp.status_code
    content_type = resp.headers.get("Content-Type") or ""
    if _is_manifest(url, content_type):
        text = _read_manifest(resp)
        body = rewrite_manifest(key, url, text)
        return Response(
            body,
            status=200,
            mimetype="application/vnd.apple.mpegurl",
            headers={"Cache-Control": "no-store"},
        )

    if (indo_media.SITE_MEDIA.get(key) or {}).get("rc4_embed"):
        try:
            raw = resp.content
        finally:
            resp.close()
        ts = indo_media.rc4_embed_decrypt_segment(key, raw)
        return Response(
            ts,
            status=200,
            mimetype="video/mp2t",
            headers={
                "Cache-Control": "private, max-age=3600",
                "Content-Length": str(len(ts)),
            },
        )

    # Progressive MP4 / .ts segment: forward bytes and the Range handshake so
    # the <video> element can seek without buffering the whole file.
    out_headers: Dict[str, str] = {
        "Cache-Control": "private, max-age=3600",
        "Accept-Ranges": "bytes",
    }
    for name in ("Content-Type", "Content-Length", "Content-Range"):
        value = resp.headers.get(name)
        if value:
            out_headers[name] = value
    # Some CDNs label MPEG-TS segments as a generic binary stream; hls.js and
    # the <video> element expect the proper container type for .ts paths.
    if urlparse(url).path.lower().endswith(".ts"):
        ctype = (out_headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if not ctype or ctype in {"application/octet-stream", "binary/octet-stream"}:
            out_headers["Content-Type"] = "video/mp2t"

    def pump() -> Any:
        try:
            for chunk in resp.iter_content(_CHUNK):
                if chunk:
                    yield chunk
        finally:
            resp.close()

    return Response(
        stream_with_context(pump()),
        status=status,
        headers=out_headers,
    )


def error_response(exc: MediaProxyError) -> Response:
    return jsonify({"ok": False, "error": str(exc)}), exc.status


__all__ = [
    "MediaProxyError",
    "proxy",
    "error_response",
    "rewrite_manifest",
]
