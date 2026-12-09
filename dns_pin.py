"""DNS-over-HTTPS resolution with pinned-IP fetching for DNS-hijacked hosts.

Some ISP resolvers answer lookups for blocked catalogue domains with a sinkhole
address that serves a self-signed block page. The real site stays healthy
behind its CDN, but every request that uses the system resolver — including the
browser loading cover images — lands on the block page instead.

For hosts listed in ``TBH_PINNED_HOSTS`` (default: ``film-adult.video``) this
module resolves the name through public DNS-over-HTTPS endpoints, verifies the
returned addresses are globally routable, and connects to the real address while
keeping the TLS SNI, ``Host`` header, and certificate check on the original
hostname. The result is a normal fetch that restores cover rendering and
catalogue crawling without a VPN.

The public-URL policy lives with the callers: this module only pins hosts the
operator explicitly listed and refuses anything but https for them.
"""

import http.client
import ipaddress
import json
import os
import re
import socket
import threading
import time
from typing import Dict, NamedTuple, Optional, Tuple
from urllib.parse import urlencode, urlparse

import requests


DEFAULT_PINNED_HOSTS = "film-adult.video"

_DOH_ENDPOINTS = (
    "https://cloudflare-dns.com/dns-query",
    "https://dns.google/resolve",
)
_DOH_TIMEOUT = 6
_IP_CACHE_TTL = 600
_IP_CACHE: Dict[str, Tuple[float, list]] = {}
_IP_CACHE_LOCK = threading.Lock()


class FetchResult(NamedTuple):
    """Outcome of one hop; ``error`` is empty on success."""

    status: int = 0
    headers: Dict[str, str] = {}
    content: bytes = b""
    error: str = ""


def pinned_hosts() -> frozenset:
    """Configured pin set (comma separated hostnames). Empty disables pinning."""
    raw = os.environ.get("TBH_PINNED_HOSTS", DEFAULT_PINNED_HOSTS)
    return frozenset(
        entry.strip().lower().rstrip(".")
        for entry in (raw or "").split(",")
        if entry.strip()
    )


def host_is_pinned(url_or_host: str) -> bool:
    """True when a URL (or bare hostname) belongs to a pinned host."""
    value = str(url_or_host or "").strip()
    if "://" in value:
        try:
            value = urlparse(value).hostname or ""
        except Exception:
            return False
    return value.strip().lower().rstrip(".") in pinned_hosts()


def _is_global_ip(value: str) -> bool:
    try:
        return ipaddress.ip_address(str(value)).is_global
    except ValueError:
        return False


def _doh_lookup(host: str) -> list:
    """Ask public DoH resolvers for A records; private answers are dropped."""
    for endpoint in _DOH_ENDPOINTS:
        try:
            resp = requests.get(
                endpoint,
                params={"name": host, "type": "A"},
                headers={"Accept": "application/dns-json"},
                timeout=_DOH_TIMEOUT,
            )
            if resp.status_code != 200:
                continue
            answers = (resp.json() or {}).get("Answer") or []
            addresses = [
                str(answer.get("data") or "")
                for answer in answers
                if int(answer.get("type") or 0) == 1
            ]
            addresses = [item for item in addresses if _is_global_ip(item)]
            if addresses:
                return addresses
        except Exception:
            continue
    return []


def resolve_ips(host: str) -> list:
    """Cached DoH resolution for a pinned host; empty list means unreachable."""
    now = time.time()
    with _IP_CACHE_LOCK:
        cached = _IP_CACHE.get(host)
        if cached and now - cached[0] < _IP_CACHE_TTL:
            return cached[1]
    addresses = _doh_lookup(host)
    if addresses:
        with _IP_CACHE_LOCK:
            _IP_CACHE[host] = (now, addresses)
    return addresses


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection to a pinned IP with SNI/Host/cert-check on the real name."""

    def __init__(self, hostname: str, ip: str, timeout: float = 12.0):
        super().__init__(hostname, port=443, timeout=timeout)
        self._pinned_ip = ip

    def connect(self):  # noqa: D102 - mirrors http.client, address swapped
        sock = socket.create_connection((self._pinned_ip, 443), timeout=self.timeout)
        # server_hostname drives both SNI and the certificate check, so the
        # pin cannot silently downgrade verification for the original host.
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def _timeout_value(timeout, default: float = 12.0) -> float:
    if isinstance(timeout, tuple):
        return float(timeout[-1] or default)
    return float(timeout or default)


def _merge_query(target: str, params: Optional[dict]) -> str:
    """Append ``params`` to a request target without double-encoding."""
    if not params:
        return target
    pairs = []
    for key, value in params.items():
        if value is None:
            continue
        if isinstance(value, (list, tuple)):
            for item in value:
                pairs.append((key, str(item)))
        else:
            pairs.append((key, str(value)))
    if not pairs:
        return target
    encoded = urlencode(pairs)
    joiner = "&" if "?" in target else "?"
    return f"{target}{joiner}{encoded}"


def fetch(
    url: str,
    headers: Optional[Dict[str, str]] = None,
    timeout=(6, 12),
    max_bytes: Optional[int] = None,
    params: Optional[dict] = None,
    force_pin: bool = False,
) -> FetchResult:
    """Fetch one URL hop. Pinned hosts go through DoH + pinned IP; other hosts
    fall back to a plain requests call so behaviour off the pin list is unchanged.

    ``force_pin`` is used by ``fetch_response`` to retry a host that was not
    pre-listed after its system-DNS request failed. Redirects are never followed;
    callers validate each hop themselves.
    """
    return _fetch_once(
        url,
        headers=headers,
        timeout=timeout,
        max_bytes=max_bytes,
        params=params,
        force_pin=force_pin,
    )


def _fetch_once(
    url: str,
    headers: Optional[Dict[str, str]] = None,
    timeout=(6, 12),
    max_bytes: Optional[int] = None,
    params: Optional[dict] = None,
    force_pin: bool = False,
) -> FetchResult:
    parsed = urlparse(str(url or ""))
    host = parsed.hostname or ""
    if not host:
        return FetchResult(error="invalid_url")

    if not force_pin and not host_is_pinned(url):
        try:
            resp = requests.get(
                url, params=params, headers=headers, timeout=timeout, allow_redirects=False
            )
            content = resp.content or b""
            if max_bytes is not None and len(content) > max_bytes:
                return FetchResult(error="too_large")
            return FetchResult(status=resp.status_code, headers=dict(resp.headers), content=content)
        except Exception as exc:
            return FetchResult(error=type(exc).__name__)

    if parsed.scheme.lower() != "https":
        return FetchResult(error="unsupported_scheme")

    addresses = resolve_ips(host)
    if not addresses:
        return FetchResult(error="dns_lookup_failed")

    target = parsed.path or "/"
    if parsed.query:
        target += "?" + parsed.query
    target = _merge_query(target, params)

    last_error = "pinned_fetch_failed"
    for address in addresses:
        conn = None
        try:
            conn = _PinnedHTTPSConnection(host, address, timeout=_timeout_value(timeout))
            conn.request("GET", target, headers=dict(headers or {}))
            resp = conn.getresponse()
            declared = (resp.headers.get("Content-Length") or "").strip()
            if max_bytes is not None and declared.isdigit() and int(declared) > max_bytes:
                return FetchResult(error="too_large")
            chunks = []
            total = 0
            while True:
                chunk = resp.read(64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if max_bytes is not None and total > max_bytes:
                    return FetchResult(error="too_large")
                chunks.append(chunk)
            return FetchResult(
                status=resp.status,
                headers={key: resp.headers.get(key, "") for key in resp.headers.keys()},
                content=b"".join(chunks),
            )
        except Exception as exc:
            last_error = type(exc).__name__
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
    return FetchResult(error=last_error)


class PinnedResponse:
    """requests.Response-shaped shim so existing body readers work unchanged."""

    def __init__(self, result: FetchResult, url: str = ""):
        self.status_code = int(result.status or 0)
        self.headers = dict(result.headers or {})
        self.content = result.content or b""
        self.url = url
        self.encoding = self._detect_encoding()

    def _detect_encoding(self) -> str:
        content_type = str(self.headers.get("Content-Type") or "")
        match = re.search(r"charset=([\w.-]+)", content_type, re.I)
        return match.group(1) if match else "utf-8"

    @property
    def text(self) -> str:
        try:
            return self.content.decode(self.encoding or "utf-8", "replace")
        except LookupError:
            return self.content.decode("utf-8", "replace")

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 400

    def iter_content(self, chunk_size: int = 65536):
        for start in range(0, len(self.content), max(1, chunk_size)):
            yield self.content[start:start + chunk_size]

    def json(self):
        return json.loads(self.text)

    def close(self):
        pass


# Failures that mean "the system resolver sent us somewhere wrong" rather than
# "the site is down". A pinned retry is the right answer for these.
_PIN_RETRY_ERRORS = (requests.exceptions.SSLError, requests.exceptions.ConnectTimeout)


def fetch_response(
    url: str,
    session=None,
    timeout=(6, 12),
    params: Optional[dict] = None,
    max_bytes: Optional[int] = None,
    **kwargs,
):
    """``session.get`` that transparently retries through DoH when the local
    resolver is hijacked.

    Existing callers keep their normal request path; only a TLS/timeout failure
    that looks like a sinkhole triggers the pinned retry, so working hosts pay
    nothing and untouched providers behave exactly as before.
    """
    caller = session if session is not None else requests
    try:
        return caller.get(url, params=params, timeout=timeout, **kwargs)
    except _PIN_RETRY_ERRORS as exc:
        if urlparse(str(url or "")).scheme.lower() != "https":
            raise
        result = fetch(
            url,
            headers=kwargs.get("headers"),
            params=params,
            timeout=timeout,
            max_bytes=max_bytes,
            force_pin=True,
        )
        if result.error or not result.status:
            raise exc
        return PinnedResponse(result, url)
