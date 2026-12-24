"""Search the curated Indonesian video-sharing sites.

This is the *site plane* of Smart Indo Finder: instead of the English tube
providers in :mod:`adult_providers`, these adapters read the public result page
each Indonesian site publishes for a keyword.  Only sites whose result page was
verified to be readable without JavaScript, a login or a Cloudflare challenge
are enabled here; every other domain stays a plain link in the feeder note.

Design rules mirror :mod:`adult_site_search`:

- Every URL is built from :data:`SITES`; user text only ever reaches the encoded
  query parameter.
- The final host is re-checked against the site's registered domains, so a
  redirect cannot smuggle in another host, and private/local destinations are
  rejected before the socket opens.
- One slow or blocked site never fails the request.  Each site reports its own
  status and a short cooldown stops repeat hits on failures.
- Nothing here extracts or proxies a media file.  The page URL is what TorBox
  WebDL receives; the local engine resolves the stream itself.
"""

from __future__ import annotations

import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import quote, urlparse

from bs4 import BeautifulSoup

import adult_site_search as base

PARSER = Callable[[BeautifulSoup, Dict[str, Any]], List[Dict[str, Any]]]


# --------------------------------------------------------------------------- #
# Registry
# --------------------------------------------------------------------------- #

# ``search`` holds ``(first_page, paged)``.  ``{query}`` is the encoded keyword,
# ``{page}`` the page number.  ``browse`` is the site's own landing page.
SITES: Tuple[Dict[str, Any], ...] = (
    {
        "id": "websitebokep",
        "label": "Website Bokep",
        "domains": ("websitebokep.com",),
        "parser": "video_card",
        "search": (
            "https://www.websitebokep.com/cari?kata-kunci={query}",
            "https://www.websitebokep.com/cari/halaman/{page}?kata-kunci={query}",
        ),
        "browse": "https://www.websitebokep.com/",
        "categories": (
            {"id": "terbaru", "label": "Newest",
             "url": "https://www.websitebokep.com/?filter=terbaru",
             "page": "https://www.websitebokep.com/halaman/{page}?filter=terbaru"},
            {"id": "banyak-dilihat", "label": "Most watched",
             "url": "https://www.websitebokep.com/?filter=banyak-dilihat",
             "page": "https://www.websitebokep.com/halaman/{page}?filter=banyak-dilihat"},
            {"id": "durasi-panjang", "label": "Long duration",
             "url": "https://www.websitebokep.com/?filter=durasi-panjang",
             "page": "https://www.websitebokep.com/halaman/{page}?filter=durasi-panjang"},
        ),
        "webdl": "conditional",
        "direct_media": True,
        "note": "Publishes HLS streams via the site's embed player.",
    },
    {
        "id": "indoav",
        "label": "Indo AV",
        "domains": ("indoav.com",),
        "parser": "video_card",
        "search": (
            "https://www.indoav.com/cari?kata-kunci={query}",
            "https://www.indoav.com/cari/halaman/{page}?kata-kunci={query}",
        ),
        "browse": "https://www.indoav.com/",
        "categories": (
            {"id": "terbaru", "label": "Newest",
             "url": "https://www.indoav.com/?filter=terbaru",
             "page": "https://www.indoav.com/halaman/{page}?filter=terbaru"},
            {"id": "banyak-dilihat", "label": "Most watched",
             "url": "https://www.indoav.com/?filter=banyak-dilihat",
             "page": "https://www.indoav.com/halaman/{page}?filter=banyak-dilihat"},
            {"id": "durasi-panjang", "label": "Long duration",
             "url": "https://www.indoav.com/?filter=durasi-panjang",
             "page": "https://www.indoav.com/halaman/{page}?filter=durasi-panjang"},
        ),
        "webdl": "conditional",
        "direct_media": True,
        "note": "Publishes HLS streams via the site's embed player.",
    },
    {
        "id": "drbokep18",
        "label": "Drbokep",
        "domains": ("drbokep18.org",),
        "parser": "wp_loop",
        "search": (
            "https://drbokep18.org/?s={query}",
            "https://drbokep18.org/page/{page}/?s={query}",
        ),
        "browse": "https://drbokep18.org/",
        "webdl": "conditional",
        "direct_media": True,
        "note": "The embed player provides an HLS manifest; download with yt-dlp.",
    },
    {
        "id": "bokepmontok",
        "label": "Bokep Montok",
        "domains": ("bokepmontok.com",),
        "parser": "wp_loop",
        "search": (
            "https://bokepmontok.com/?s={query}",
            "https://bokepmontok.com/page/{page}/?s={query}",
        ),
        "browse": "https://bokepmontok.com/",
        "webdl": "conditional",
        "direct_media": True,
        "enabled": False,
        "note": "Disabled: domain currently redirects outside the Indo site allowlist.",
    },
    {
        "id": "bokepking",
        "label": "KingBokep (cam)",
        "domains": ("bokepking.cam",),
        "parser": "wp_thumb",
        "search": (
            "https://bokepking.cam/?s={query}",
            "https://bokepking.cam/page/{page}/?s={query}",
        ),
        "browse": "https://bokepking.cam/",
        "categories": (
            {"id": "latest", "label": "Newest",
             "url": "https://bokepking.cam/?filter=latest",
             "page": "https://bokepking.cam/page/{page}/?filter=latest"},
            {"id": "popular", "label": "Trending",
             "url": "https://bokepking.cam/?filter=popular",
             "page": "https://bokepking.cam/page/{page}/?filter=popular"},
            {"id": "longest", "label": "Long duration",
             "url": "https://bokepking.cam/?filter=longest",
             "page": "https://bokepking.cam/page/{page}/?filter=longest"},
        ),
        "webdl": "ok",
        "direct_media": True,
        "note": "The release page serves a direct MP4 file, suitable for aria2c.",
    },
    {
        "id": "kingbokep",
        "label": "KingBokep TV",
        "domains": ("kingbokep.tv",),
        "parser": "kb_card",
        "search": (
            "https://kingbokep.tv/search/?keyword={query}",
            "https://kingbokep.tv/search/?keyword={query}&page={page}",
        ),
        "browse": "https://kingbokep.tv/",
        "categories": (
            {"id": "indonesia", "label": "Indo",
             "url": "https://kingbokep.tv/category/indonesia/",
             "page": "https://kingbokep.tv/category/indonesia/page/{page}/"},
            {"id": "scandal", "label": "Scandal",
             "url": "https://kingbokep.tv/category/scandal/",
             "page": "https://kingbokep.tv/category/scandal/page/{page}/"},
            {"id": "jilbab", "label": "Hijab",
             "url": "https://kingbokep.tv/category/jilbab/",
             "page": "https://kingbokep.tv/category/jilbab/page/{page}/"},
        ),
        "webdl": "conditional",
        "direct_media": True,
        "note": "The player serves an HLS manifest from its own CDN; download with yt-dlp.",
    },
    {
        "id": "pornone",
        "label": "PornOne",
        "domains": ("pornone.com",),
        "parser": "pornone",
        "search": (
            "https://pornone.com/search?q={query}",
            "https://pornone.com/search?q={query}&page={page}",
        ),
        "browse": "https://pornone.com/",
        "categories": (
            {"id": "terbaru", "label": "Newest",
             "url": "https://pornone.com/indonesian/",
             "page": "https://pornone.com/indonesian/{page}/"},
            {"id": "trending", "label": "Trending",
             "url": "https://pornone.com/indonesian/views/",
             "page": "https://pornone.com/indonesian/views/{page}/"},
            {"id": "durasi-panjang", "label": "Long duration",
             "url": "https://pornone.com/indonesian/longest/",
             "page": "https://pornone.com/indonesian/longest/{page}/"},
            {"id": "czech", "label": "Czech",
             "url": "https://pornone.com/czech/longest/",
             "page": "https://pornone.com/czech/longest/{page}/"},
            {"id": "beauty", "label": "Beauty",
             "url": "https://pornone.com/beautiful/rating/",
             "page": "https://pornone.com/beautiful/rating/{page}/"},
            {"id": "erotic", "label": "Erotic",
             "url": "https://pornone.com/erotic/rating/",
             "page": "https://pornone.com/erotic/rating/{page}/"},
            {"id": "full-movie", "label": "Full Movie",
             "url": "https://pornone.com/full-movie/views/",
             "page": "https://pornone.com/full-movie/views/{page}/"},
        ),
        "webdl": "ok",
        "direct_media": True,
        "note": "The release page serves a direct MP4 file per resolution, suitable for aria2c.",
    },
    {
        "id": "pasarbokep",
        "label": "PasarBokep",
        "domains": ("pasarbokep.co",),
        "parser": "pasarbokep",
        "search": (
            "https://www.pasarbokep.co/videos?q={query}",
            "https://www.pasarbokep.co/videos?q={query}&page={page}",
        ),
        "browse": "https://www.pasarbokep.co/videos",
        "categories": (
            {"id": "indo", "label": "Indo",
             "url": "https://www.pasarbokep.co/category/bokep-indo",
             "page": "https://www.pasarbokep.co/category/bokep-indo?page={page}"},
            {"id": "trending", "label": "Trending",
             "url": "https://www.pasarbokep.co/category/bokep-indo-viral",
             "page": "https://www.pasarbokep.co/category/bokep-indo-viral?page={page}"},
            {"id": "hijab", "label": "Hijab",
             "url": "https://www.pasarbokep.co/category/bokep-hijab-terbaru",
             "page": "https://www.pasarbokep.co/category/bokep-hijab-terbaru?page={page}"},
            {"id": "jilbab", "label": "Hijab",
             "url": "https://www.pasarbokep.co/category/bokep-jilbab",
             "page": "https://www.pasarbokep.co/category/bokep-jilbab?page={page}"},
            {"id": "cindo", "label": "Cindo",
             "url": "https://www.pasarbokep.co/category/bokep-chinese-hd",
             "page": "https://www.pasarbokep.co/category/bokep-chinese-hd?page={page}"},
        ),
        "webdl": "conditional",
        "direct_media": True,
        "note": "The player serves an HLS manifest from its own CDN; the URL is built from a public API token.",
    },
    {
        "id": "kayatan",
        "label": "Kayatan",
        "domains": ("kayatan.vip",),
        "parser": "next_watch",
        "search": (
            "https://kayatan.vip/search?q={query}",
            "https://kayatan.vip/search?q={query}&page={page}",
        ),
        "browse": "https://kayatan.vip/videos",
        "webdl": "conditional",
        "direct_media": True,
        "note": "The player serves an HLS manifest from its own CDN; the URL is built from a public API token.",
    },
    {
        "id": "lootedpinay",
        "label": "LootedPinay",
        "domains": ("lootedpinay.ph",),
        "parser": "next_watch",
        "search": (
            "https://lootedpinay.ph/search?q={query}",
            "https://lootedpinay.ph/search?q={query}&page={page}",
        ),
        "browse": "https://lootedpinay.ph/videos",
        "webdl": "conditional",
        "direct_media": True,
        "note": "The player serves an HLS manifest from its own CDN; the URL is built from a public API token.",
    },
    {
        "id": "sebokep",
        "label": "Sebokep",
        "domains": ("sebokep.com",),
        "parser": "sebokep",
        "search": (
            "https://www.sebokep.com/?s={query}",
            "https://www.sebokep.com/page/{page}/?s={query}",
        ),
        "browse": "https://www.sebokep.com/",
        "categories": (
            {"id": "indo", "label": "Indo",
             "url": "https://www.sebokep.com/category/bokep-indonesia/",
             "page": "https://www.sebokep.com/category/bokep-indonesia/page/{page}/"},
            {"id": "perawan", "label": "Perawan",
             "url": "https://www.sebokep.com/tag/bokep-perawan/",
             "page": "https://www.sebokep.com/tag/bokep-perawan/page/{page}/"},
            {"id": "jilbab", "label": "Hijab",
             "url": "https://www.sebokep.com/tag/bokep-jilbab/",
             "page": "https://www.sebokep.com/tag/bokep-jilbab/page/{page}/"},
            {"id": "sma", "label": "SMA",
             "url": "https://www.sebokep.com/tag/bokep-sma/",
             "page": "https://www.sebokep.com/tag/bokep-sma/page/{page}/"},
            {"id": "trending", "label": "Trending",
             "url": "https://www.sebokep.com/tag/bokep-viral/",
             "page": "https://www.sebokep.com/tag/bokep-viral/page/{page}/"},
        ),
        "webdl": "conditional",
        "direct_media": True,
        "note": "The pemersatu.link player publishes an HLS manifest (.ts segments) on the drstream CDN; download with yt-dlp.",
    },
)

SITE_BY_ID: Dict[str, Dict[str, Any]] = {site["id"]: site for site in SITES}
MAX_PER_SITE = 40
MAX_ITEMS = 80
MAX_PAGE = 40
CACHE_TTL_SECONDS = 600
CACHE_MAX_ENTRIES = 240
FAILURES_BEFORE_COOLDOWN = 3
COOLDOWN_SECONDS = 120

_CACHE: "OrderedDict[str, Tuple[float, Dict[str, Any]]]" = OrderedDict()
_CACHE_LOCK = threading.Lock()
_STATE: Dict[str, Dict[str, Any]] = {}
_STATE_LOCK = threading.Lock()


class SiteError(ValueError):
    """Raised for an invalid Indonesian-site request."""


# --------------------------------------------------------------------------- #
# Parsers
# --------------------------------------------------------------------------- #


def _first(node: Any, selector: str) -> Any:
    return node.select_one(selector) if node is not None else None


def _text(node: Any, selector: str = "") -> str:
    target = node.select_one(selector) if (node is not None and selector) else node
    if target is None:
        return ""
    return base._clean(target.get_text(" ", strip=True), 300)


def _img_src(node: Any) -> str:
    if node is None:
        return ""
    for attr in ("data-src", "data-main-thumb", "data-thumb", "src"):
        value = str(node.get(attr) or "").strip()
        if value and not value.startswith("data:"):
            return value
    return ""


def _parse_video_card(soup: BeautifulSoup, site: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Website Bokep / Indo AV: ``article.video-card``."""
    rows: List[Dict[str, Any]] = []
    for card in soup.select("article.video-card"):
        link = card.select_one("a.video-card__link") or card.find("a", href=True)
        if link is None:
            continue
        href = str(link.get("href") or "").strip()
        image = card.find("img")
        title = base._clean(link.get("aria-label") or "")
        if not title:
            title = _text(card, ".video-card__title a") or _text(card, ".video-card__title")
        if not title and image:
            title = base._clean(image.get("alt"))
        if not href or not title:
            continue
        duration = _text(card.select_one('[data-icon="clock"]')) if card.select_one(
            '[data-icon="clock"]'
        ) else ""
        views = _text(card.select_one('[data-icon="eye"]')) if card.select_one(
            '[data-icon="eye"]'
        ) else ""
        rows.append(
            {
                "href": href,
                "title": title,
                "thumb": _img_src(image),
                "duration": duration,
                "views": views,
                "tags": [],
            }
        )
    return rows


WP_ARTICLES = (
    "article.loop-video",
    "article.thumb-block",
    "article.video-preview-item",
)


def _parse_wp_loop(soup: BeautifulSoup, site: Dict[str, Any]) -> List[Dict[str, Any]]:
    """WordPress tube themes: ``article.loop-video`` with a thumbnail link."""
    rows: List[Dict[str, Any]] = []
    seen = set()
    for card in soup.select(",".join(WP_ARTICLES)):
        link = card.find("a", href=True)
        if link is None:
            continue
        href = str(link.get("href") or "").strip()
        if not href or href in seen:
            continue
        seen.add(href)
        image = card.find("img")
        title = base._clean(link.get("title") or "")
        if not title:
            title = _text(card, ".entry-header span") or _text(card, ".entry-header")
        if not title and image:
            title = base._clean(image.get("alt"))
        if not title:
            continue
        duration = _text(card, ".duration")
        tags = [
            cls.split("-", 1)[1].replace("-", " ")
            for cls in (card.get("class") or [])
            if cls.startswith("tag-")
        ][:8]
        rows.append(
            {
                "href": href,
                "title": title,
                "thumb": _img_src(image) or str(card.get("data-main-thumb") or ""),
                "duration": duration,
                "tags": tags,
            }
        )
    return rows


def _parse_wp_thumb(soup: BeautifulSoup, site: Dict[str, Any]) -> List[Dict[str, Any]]:
    """KingBokep (cam): ``article.thumb-block`` with a lazy thumbnail."""
    rows: List[Dict[str, Any]] = []
    seen = set()
    for card in soup.select("article.thumb-block"):
        link = card.find("a", href=True)
        if link is None:
            continue
        href = str(link.get("href") or "").strip()
        if not href or href in seen:
            continue
        seen.add(href)
        image = card.find("img")
        title = base._clean(link.get("title") or "")
        if not title:
            title = _text(card, ".entry-header .title") or _text(card, ".entry-header")
        if not title and image:
            title = base._clean(image.get("alt"))
        if not title:
            continue
        rows.append(
            {
                "href": href,
                "title": title,
                "thumb": _img_src(image),
                "duration": _text(card, ".duration"),
                "tags": [],
            }
        )
    return rows


def _parse_sebokep(soup: BeautifulSoup, site: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Sebokep: ``article.thumb-block`` cards, poster on ``img`` or ``video``.

    The UltimaTube theme prints some cards as a lazy ``<img data-src>`` and
    others as a muted ``<video poster>`` trailer, so the poster attribute is
    read from whichever element is present.  Both values may be
    protocol-relative (``//vid-media-1.drstream.cc/...``) and are kept raw for
    ``base._thumb`` to normalise.
    """
    rows: List[Dict[str, Any]] = []
    seen = set()
    for card in soup.select("article.thumb-block"):
        link = card.find("a", href=True)
        if link is None:
            continue
        href = str(link.get("href") or "").strip()
        if not href or href in seen:
            continue
        seen.add(href)
        title = base._clean(link.get("title") or "")
        if not title:
            title = _text(card, ".entry-header .title") or _text(card, "header")
        thumb = _img_src(card.find("img"))
        if not thumb:
            video = card.find("video")
            if video is not None:
                thumb = str(video.get("poster") or "").strip()
        if not title:
            image = card.find("img")
            title = base._clean(image.get("alt") if image else "")
        if not title:
            continue
        rows.append(
            {
                "href": href,
                "title": title,
                "thumb": thumb,
                "duration": _text(card, ".duration"),
                "tags": [],
            }
        )
    return rows


def _parse_kb_card(soup: BeautifulSoup, site: Dict[str, Any]) -> List[Dict[str, Any]]:
    """KingBokep TV: plain ``a[href^='/view/']`` cards with a title span."""
    rows: List[Dict[str, Any]] = []
    seen = set()
    for link in soup.select("a[href*='/view/']"):
        href = str(link.get("href") or "").strip()
        if not href or href in seen:
            continue
        seen.add(href)
        image = link.find("img")
        title = _text(link, ".video-card-title")
        if not title:
            title = base._clean(link.get("aria-label") or "")
        if not title or title.lower() == "video":
            title = base._clean(image.get("alt") if image else "")
        if not title or title.lower() == "video":
            continue
        duration = ""
        badge = link.select_one(".video-card-badge-duration")
        if badge is not None:
            duration = base._clean(badge.get_text(" ", strip=True), 20)
        rows.append(
            {
                "href": href,
                "title": title,
                "thumb": _img_src(image),
                "duration": duration,
                "tags": [],
            }
        )
    return rows


def _parse_pornone(soup: BeautifulSoup, site: Dict[str, Any]) -> List[Dict[str, Any]]:
    """PornOne: ``a.videocard`` with a ``.videotitle`` and duration label."""
    rows: List[Dict[str, Any]] = []
    seen = set()
    for link in soup.select("a.videocard"):
        href = str(link.get("href") or "").strip()
        if not href or href in seen:
            continue
        seen.add(href)
        image = link.select_one("img.imgvideo") or link.select_one("img.thumbimg")
        title = _text(link, ".videotitle")
        if not title and image:
            title = base._clean(image.get("alt"))
        if not title:
            continue
        duration = _text(link, ".durlabel")
        author = _text(link, ".author .font-semibold")
        rows.append(
            {
                "href": href,
                "title": title,
                "thumb": _img_src(image),
                "duration": duration,
                "tags": [author] if author else [],
            }
        )
    return rows


def _parse_pasarbokep(soup: BeautifulSoup, site: Dict[str, Any]) -> List[Dict[str, Any]]:
    """PasarBokep (Next.js): ``a[href^='/watch/']`` grid cards.

    Each card keeps the poster in ``img[alt]``, the title in ``h3``, a duration
    badge inside a positioned ``div`` and view/like counters in ``span[title]``.
    Thumbnails are site-relative (``/images/...``), so they are resolved against
    the site's own host; anything from another host is dropped by ``_urljoin``.
    """
    return _parse_next_watch(soup, site)


def _parse_next_watch(soup: BeautifulSoup, site: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Shared Next.js grid-card parser (PasarBokep, Kayatan, LootedPinay).

    The three sites ship the same server-rendered markup: an ``a.group`` grid
    card whose ``href`` is ``/watch/<id>/<slug>``, a poster ``img`` carrying the
    full title in ``alt``, an ``h3`` with the (sometimes clipped) title and a
    duration badge in the poster overlay.  ``span[title="Total Views"]`` holds
    the view counter.
    """
    rows: List[Dict[str, Any]] = []
    seen = set()
    for link in soup.select("a[href^='/watch/']"):
        href = str(link.get("href") or "").strip()
        if not href or href in seen:
            continue
        seen.add(href)
        image = link.find("img")
        title = _text(link, "h3")
        # ``h3`` is visually clipped on the Next.js grid; ``alt`` keeps the
        # full title, so prefer it for clipped titles and otherwise the
        # longer of the two.
        alt = base._clean(image.get("alt")) if image else ""
        if title.endswith("...") or title.endswith("\u2026"):
            title = alt or title
        elif alt and len(alt) > len(title):
            title = alt
        if not title and image:
            title = alt
        if not title:
            continue
        duration = ""
        views = ""
        for span in link.select("span[title]"):
            label = str(span.get("title") or "").lower()
            if "view" in label:
                views = base._clean(span.get_text(" ", strip=True), 20)
        # The duration badge is the only text node shaped like a clock label.
        for node in link.select("div"):
            text = base._clean(node.get_text(" ", strip=True), 20)
            if re.fullmatch(r"\d{1,2}:\d{2}(?::\d{2})?", text):
                duration = text
                break
        rows.append(
            {
                "href": href,
                "title": title,
                "thumb": _urljoin(site, _img_src(image)) if image else "",
                "duration": duration,
                "views": views,
                "tags": [],
            }
        )
    return rows


_PARSERS: Dict[str, PARSER] = {
    "video_card": _parse_video_card,
    "wp_loop": _parse_wp_loop,
    "wp_thumb": _parse_wp_thumb,
    "kb_card": _parse_kb_card,
    "pornone": _parse_pornone,
    "pasarbokep": _parse_pasarbokep,
    "sebokep": _parse_sebokep,
    "next_watch": _parse_next_watch,
}


# --------------------------------------------------------------------------- #
# URL building, state, fetching
# --------------------------------------------------------------------------- #


def _clean_query(raw: Any) -> str:
    return " ".join(str(raw or "").split())[:base.MAX_QUERY_LEN]


def _urljoin(site: Dict[str, Any], href: str) -> str:
    """Resolve a card href and keep only https URLs on the site's own domains."""
    from urllib.parse import urljoin

    domains = list(site.get("domains") or ())
    if not domains:
        return ""
    page_url = urljoin(f"https://www.{domains[0]}/", href).split("#", 1)[0]
    try:
        parsed = urlparse(page_url)
    except ValueError:
        return ""
    if parsed.scheme != "https" or parsed.username or parsed.password:
        return ""
    host = str(parsed.hostname or "").rstrip(".").lower()
    if not host or base._host_is_private(host):
        return ""
    if not base._host_allowed({"domains": domains}, host):
        return ""
    return page_url


def _parse_duration(raw: Any) -> int:
    """Accept ``01:20`` and ``1h 56m 48s`` style labels."""
    text = str(raw or "").strip()
    direct = base._parse_clock(text)
    if direct:
        return direct
    import re as _re

    match = _re.fullmatch(
        r"(?:(\d+)\s*h)?\s*(?:(\d+)\s*m)?\s*(?:(\d+)\s*s?)?",
        text,
        _re.IGNORECASE,
    )
    if not match or not any(match.groups()):
        return 0
    hours, minutes, seconds = (int(part) if part else 0 for part in match.groups())
    if hours == minutes == seconds == 0:
        return 0
    return hours * 3600 + minutes * 60 + seconds


def _parse_count(raw: Any) -> int:
    """``18.7k`` / ``1,2 jt`` -> an integer, or 0 when unknown."""
    import re as _re

    text = str(raw or "").strip().lower().replace(",", ".")
    match = _re.search(r"(\d+(?:\.\d+)?)\s*([kmjt]?)", text)
    if not match:
        return 0
    number = float(match.group(1))
    unit = match.group(2)
    multiplier = {"k": 1_000, "m": 1_000_000, "j": 1_000, "t": 1_000_000_000}.get(unit, 1)
    try:
        return int(number * multiplier)
    except (TypeError, ValueError):
        return 0


def _normalise_page(raw: Any) -> int:
    try:
        page = int(raw)
    except (TypeError, ValueError):
        page = 1
    return max(1, min(MAX_PAGE, page))


def enabled_sites() -> Tuple[Dict[str, Any], ...]:
    return tuple(
        site
        for site in SITES
        if site.get("enabled", True) and site["parser"] in _PARSERS
    )


def resolve_sites(site_filter: Any = "") -> Tuple[Tuple[Dict[str, Any], ...], List[Dict[str, str]]]:
    """Return the requested registry sites; unknown ids become a warning."""
    requested = str(site_filter or "").strip().lower()
    available = enabled_sites()
    if not requested or requested in {"all", "auto"}:
        return available, []
    selected: List[Dict[str, Any]] = []
    warnings: List[Dict[str, str]] = []
    for part in requested.split(","):
        key = part.strip().lower()
        if not key or any(site["id"] == key for site in selected):
            continue
        site = SITE_BY_ID.get(key)
        if site is None or not site.get("enabled", True) or site["parser"] not in _PARSERS:
            warnings.append(
                {
                    "provider": key,
                    "code": "unknown_site",
                    "message": f"Indo site '{key}' is not registered.",
                }
            )
            continue
        selected.append(site)
    if not selected:
        raise SiteError("No Indo site is selected.")
    return tuple(selected), warnings


def _page_url(site: Dict[str, Any], query: str, page: int) -> Optional[str]:
    first, paged = site["search"]
    if not query:
        return site.get("browse") or None
    url = first.replace("{query}", quote(query, safe=""))
    if page > 1:
        url = paged.replace("{query}", quote(query, safe="")).replace("{page}", str(page))
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if parsed.scheme != "https" or not parsed.hostname:
        return None
    return url


def _state(site_id: str) -> Dict[str, Any]:
    with _STATE_LOCK:
        return _STATE.setdefault(
            site_id, {"failures": 0, "cooldown_until": 0.0, "ok": 0, "fail": 0}
        )


def _cooldown_remaining(site_id: str) -> int:
    state = _state(site_id)
    remaining = float(state.get("cooldown_until") or 0) - time.time()
    return int(remaining) if remaining > 0 else 0


def _record_success(site_id: str) -> None:
    with _STATE_LOCK:
        state = _STATE.setdefault(site_id, {"failures": 0, "cooldown_until": 0.0, "ok": 0, "fail": 0})
        state["failures"] = 0
        state["ok"] = int(state.get("ok") or 0) + 1


def _record_failure(site_id: str) -> None:
    with _STATE_LOCK:
        state = _STATE.setdefault(site_id, {"failures": 0, "cooldown_until": 0.0, "ok": 0, "fail": 0})
        state["failures"] = int(state.get("failures") or 0) + 1
        state["fail"] = int(state.get("fail") or 0) + 1
        if state["failures"] >= FAILURES_BEFORE_COOLDOWN:
            state["cooldown_until"] = time.time() + COOLDOWN_SECONDS


def reset_state_for_tests() -> None:
    with _STATE_LOCK:
        _STATE.clear()
    with _CACHE_LOCK:
        _CACHE.clear()
    with _DETAIL_LOCK:
        _DETAIL_CACHE.clear()


def _cache_get(key: str) -> Optional[Dict[str, Any]]:
    now = time.monotonic()
    with _CACHE_LOCK:
        entry = _CACHE.get(key)
        if not entry:
            return None
        stored, payload = entry
        if now - stored > CACHE_TTL_SECONDS:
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


def _slug(site_id: str, page_url: str) -> str:
    slug = base._slug(site_id, page_url)
    if slug:
        return slug
    try:
        parts = [part for part in urlparse(page_url).path.split("/") if part]
    except ValueError:
        return ""
    return base._clean(parts[-1] if parts else "", 80)


def _item(site: Dict[str, Any], raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    href = str(raw.get("href") or "").strip()
    if not href:
        return None
    page_url = _urljoin(site, href)
    if not page_url:
        return None
    title = base._clean(raw.get("title"), 300)
    if not title:
        return None
    provider_id = _slug(site["id"], page_url)
    duration = raw.get("duration")
    duration_sec = duration if isinstance(duration, int) else _parse_duration(duration)
    tags = [base._clean(tag, 60) for tag in (raw.get("tags") or ()) if str(tag or "").strip()]
    # Indosiar-style release pages are web pages; TorBox hosted cannot download
    # them, so the payload never advertises WebDL for source_kind "indo_site".
    return {
        "id": f"{site['id']}:{provider_id or page_url}",
        "provider": site["id"],
        "provider_id": provider_id,
        "page_url": page_url,
        "url": page_url,
        "title": title[:300],
        "poster_url": base._thumb(raw.get("thumb")),
        "thumb": base._thumb(raw.get("thumb")),
        "description": "",
        "duration_sec": max(0, duration_sec),
        "performers": [],
        "tags": tags[:8],
        "date": "",
        "site": site["label"],
        "site_label": site["label"],
        "network": site["label"],
        "content": "indo",
        "external_id": "",
        "rating": 0.0,
        "views": _parse_count(raw.get("views")),
        "source_kind": "indo_site",
        "webdl": "unsupported",
        "webdl_supported": False,
        "direct_media": bool(site.get("direct_media")),
        "webdl_note": str(site.get("note") or ""),
        "metadata_endpoint": "",
        "registry_site": True,
    }


def _site_result(site: Dict[str, Any], query: str, page: int) -> Dict[str, Any]:
    site_id = str(site["id"])
    key = f"{site_id}|{query.casefold()}|{page}"
    cached = _cache_get(key)
    if cached is not None:
        return {**cached, "cached": True, "ms": 0}

    remaining = _cooldown_remaining(site_id)
    if remaining:
        return {"error": "cooldown", "cooldown": remaining, "ms": 0}

    url = _page_url(site, query, page)
    if not url:
        return {"error": "no_url", "ms": 0}
    return _fetch_site_page(site, url, key)


def _fetch_site_page(site: Dict[str, Any], url: str, cache_key: str) -> Dict[str, Any]:
    """Fetch one registry page and parse it into the shared item shape."""
    site_id = str(site["id"])
    started = time.monotonic()
    fetched = base._fetch(url, site)
    elapsed = int((time.monotonic() - started) * 1000)
    if not fetched.get("ok"):
        code = str(fetched.get("code") or "network")
        _record_failure(site_id)
        return {"error": code, "status": fetched.get("status", 0), "ms": elapsed}

    parser = _PARSERS.get(str(site.get("parser") or ""))
    if parser is None:
        return {"error": "manual_only", "ms": elapsed}
    try:
        soup = BeautifulSoup(fetched.get("text") or "", "html.parser")
        rows = parser(soup, site)
    except Exception:
        _record_failure(site_id)
        return {"error": "parse_error", "ms": elapsed}

    items: List[Dict[str, Any]] = []
    seen = set()
    for raw in rows:
        item = _item(site, raw)
        if not item or item["page_url"] in seen:
            continue
        seen.add(item["page_url"])
        items.append(item)
    items = items[:MAX_PER_SITE]
    _record_success(site_id)
    payload = {
        "id": site_id,
        "label": site["label"],
        "items": items,
        "count": len(items),
        "has_more": len(items) >= 20,
        "ms": elapsed,
    }
    if items and cache_key:
        _cache_set(cache_key, payload)
    return payload


def categories_for(site: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The site's own browse categories, plus a plain "latest" fallback.

    Sites that publish no curated categories still get one entry that reads
    their landing page, so the catalog dropdown never shows an empty list.
    """
    cats = list(site.get("categories") or ())
    if cats:
        return cats
    browse = str(site.get("browse") or "")
    if not browse:
        return []
    return [{"id": "terbaru", "label": "Newest", "url": browse}]


def category_url(site: Dict[str, Any], category_id: Any, page: int) -> Optional[str]:
    key = str(category_id or "").strip().lower()
    if not key:
        return None
    for cat in categories_for(site):
        if str(cat["id"]).lower() != key:
            continue
        url = str(cat.get("url") or "")
        if page > 1:
            template = str(cat.get("page") or "")
            if template:
                url = template.replace("{page}", str(page))
        try:
            parsed = urlparse(url)
        except ValueError:
            return None
        if parsed.scheme != "https" or not parsed.hostname:
            return None
        return url
    return None


def browse_category(site_id: Any, category_id: Any, page: Any = 1) -> Dict[str, Any]:
    """Read one registered site's category listing page."""
    key_site = str(site_id or "").strip().lower()
    site = SITE_BY_ID.get(key_site)
    if site is None or site["parser"] not in _PARSERS:
        raise SiteError(f"Indo site '{key_site}' is not registered.")
    page_number = _normalise_page(page)
    key_cat = str(category_id or "").strip().lower()
    url = category_url(site, key_cat, page_number)
    if not url:
        raise SiteError("That category does not exist on this site.")
    cache_key = f"{key_site}|cat:{key_cat}|{page_number}"
    cached = _cache_get(cache_key)
    if cached is not None:
        payload = {**cached, "cached": True, "ms": 0}
    else:
        remaining = _cooldown_remaining(key_site)
        if remaining:
            payload = {"error": "cooldown", "cooldown": remaining, "ms": 0}
        else:
            payload = _fetch_site_page(site, url, cache_key)
    report, warnings = _report({key_site: payload})
    items = [item for item in (payload.get("items") or []) if isinstance(item, dict)]
    return {
        "ok": True,
        "items": items,
        "page": page_number,
        "query": "",
        "category": key_cat,
        "site": {"id": key_site, "label": site["label"], "url": url},
        "has_more": bool(payload.get("has_more")),
        "sites": report,
        "warnings": warnings,
        "source": "indo_site",
        "note": (
            "Categories are read from the site's public listing page; no login "
            "or protection bypass."
        ),
    }


def site_public(site: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": site["id"],
        "label": site["label"],
        "domains": list(site.get("domains") or ()),
        "site_url": site.get("browse") or "",
        # The site itself is never a TorBox source; only the player and the
        # local downloader apply. Kept for registry display compatibility.
        "webdl": "unsupported",
        "direct_media": bool(site.get("direct_media")),
        "note": str(site.get("note") or ""),
        "categories": [
            {"id": cat["id"], "label": cat["label"]}
            for cat in (site.get("categories") or ())
        ],
    }


def sites_payload() -> Dict[str, Any]:
    return {
        "sites": [dict(site_public(site), status="live") for site in enabled_sites()],
        "count": len(enabled_sites()),
    }


def _gather(sites: Sequence[Dict[str, Any]], query: str, page: int) -> Dict[str, Dict[str, Any]]:
    results: Dict[str, Dict[str, Any]] = {}
    if not sites:
        return results
    workers = min(4, len(sites))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_site_result, site, query, page): site for site in sites}
        for future, site in futures.items():
            try:
                results[str(site["id"])] = future.result()
            except Exception:
                results[str(site["id"])] = {"error": "network", "ms": 0}
    return results


def _interleave(results: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Round-robin the per-site rows so one site cannot dominate the page."""
    queues = [
        [item for item in (payload.get("items") or []) if isinstance(item, dict)]
        for _site_id, payload in results.items()
        if payload.get("items")
    ]
    merged: List[Dict[str, Any]] = []
    index = 0
    while any(index < len(queue) for queue in queues):
        for queue in queues:
            if index < len(queue):
                merged.append(queue[index])
        index += 1
        if len(merged) >= MAX_ITEMS * 3:
            break
    return merged


def _report(results: Dict[str, Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    report: List[Dict[str, Any]] = []
    warnings: List[Dict[str, str]] = []
    for site_id, payload in results.items():
        site = SITE_BY_ID.get(site_id) or {"label": site_id}
        error = str(payload.get("error") or "")
        report.append(
            {
                "id": site_id,
                "label": site.get("label") or site_id,
                "status": "error" if error else "ok",
                "code": error,
                "count": int(payload.get("count") or 0),
                "ms": int(payload.get("ms") or 0),
                "cached": bool(payload.get("cached")),
            }
        )
        if error:
            warnings.append(
                {
                    "provider": site_id,
                    "code": error,
                    "message": _message(error, str(site.get("label") or site_id)),
                }
            )
    return report, warnings


def _message(code: str, label: str) -> str:
    if code == "cooldown":
        return f"{label} is cooling down after repeated failures."
    if code == "blocked":
        return f"{label} rejected the automated request (bot protection)."
    if code == "timeout":
        return f"{label} did not respond in time."
    if code == "redirect":
        return f"{label} redirected to a domain outside the list, so it was skipped."
    if code == "parse_error":
        return f"The page structure of {label} changed; this site's results were skipped."
    if code == "too_large":
        return f"The page from {label} is too large to read."
    return f"{label} failed to load."


def search(
    query: Any,
    site_filter: Any = "",
    page: Any = 1,
) -> Dict[str, Any]:
    """Search the curated Indonesian sites for one keyword."""
    clean = _clean_query(query)
    page_number = _normalise_page(page)
    if clean and len(clean) < 2:
        raise SiteError("Enter at least 2 characters.")
    sites, site_warnings = resolve_sites(site_filter)
    results = _gather(sites, clean, page_number)
    report, warnings = _report(results)
    items = _interleave(results)
    return {
        "ok": True,
        "items": items,
        "page": page_number,
        "query": clean,
        "has_more": any(bool(payload.get("has_more")) for payload in results.values()),
        "sites": report,
        "warnings": [*site_warnings, *warnings],
        "source": "indo_site",
        "note": (
            "Results are read from the registered sites' public search pages; "
            "no login, cookies, or protection bypass."
        ),
    }


def page_belongs_to_site(site_id: Any, raw_url: Any) -> bool:
    """True when ``raw_url`` is https and its host is one of ``site_id``'s."""
    site = SITE_BY_ID.get(str(site_id or "").strip().lower())
    if site is None:
        return False
    text = str(raw_url or "").strip()
    if not text:
        return False
    try:
        parsed = urlparse(text)
    except ValueError:
        return False
    if parsed.scheme != "https" or parsed.username or parsed.password:
        return False
    host = str(parsed.hostname or "").rstrip(".").lower()
    if not host or base._host_is_private(host):
        return False
    return base._host_allowed(
        {"domains": site.get("domains") or ()}, host
    )


def site_for_host(host: Any) -> str:
    candidate = str(host or "").rstrip(".").lower()
    if not candidate:
        return ""
    for site in enabled_sites():
        if base._host_allowed({"domains": site.get("domains") or ()}, candidate):
            return site["id"]
    return ""


_DETAIL_CACHE: "OrderedDict[str, Tuple[float, Dict[str, Any]]]" = OrderedDict()
_DETAIL_LOCK = threading.Lock()
DETAIL_TTL_SECONDS = 900


def detail(site_id: Any, raw_url: Any, use_cache: bool = True) -> Dict[str, Any]:
    """Read one registered site page and return its own metadata card."""
    key_site = str(site_id or "").strip().lower()
    page_url = str(raw_url or "").strip()
    if not page_belongs_to_site(key_site, page_url):
        raise SiteError("This URL does not belong to a registered Indo site.")
    site = SITE_BY_ID[key_site]

    cache_key = f"{key_site}|{page_url}"
    if use_cache:
        with _DETAIL_LOCK:
            entry = _DETAIL_CACHE.get(cache_key)
            if entry and time.monotonic() - entry[0] <= DETAIL_TTL_SECONDS:
                return dict(entry[1], cached=True)
            if entry:
                _DETAIL_CACHE.pop(cache_key, None)

    fetched = base._fetch(page_url, site)
    if not fetched.get("ok"):
        code = str(fetched.get("code") or "network")
        raise SiteError(_message(code, str(site.get("label") or key_site)))

    from adult_streams import page_metadata

    meta = page_metadata(fetched.get("text") or "")
    payload = {
        "ok": True,
        "site": {"id": key_site, "label": site.get("label") or key_site},
        "url": page_url,
        "title": str(meta.get("title") or "")[:300],
        "poster_url": str(meta.get("poster") or ""),
        "description": str(meta.get("description") or "")[:600],
        "duration_sec": int(meta.get("duration_sec") or 0),
        "metadata_source": "website",
        # Site pages are not TorBox-hosted downloads; see ``_item``.
        "webdl": "unsupported",
        "note": str(site.get("note") or ""),
        "cached": False,
    }
    with _DETAIL_LOCK:
        _DETAIL_CACHE[cache_key] = (time.monotonic(), payload)
        while len(_DETAIL_CACHE) > 200:
            _DETAIL_CACHE.popitem(last=False)
    return payload
