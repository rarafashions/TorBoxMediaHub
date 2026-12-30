"""Curated film feeds for the *Film Kurasi* Discovery surface.

Two chips, each with sub-categories that are scraped from public curation
sites, normalised into one SQLite table (``curated_films``) and re-used as the
starting point for a download:

* **General Movies** - Letterboxd Top 500, Taste.io Super Hero and Mind-Bending
  Sci-Fi. These are mainstream movies: metadata comes from reference feeds and the
  download sources are TorBox cached / torrent uncached / NZB in the
  ``general_movie`` category.
* **Sexiest Movies of all time** - Rotten Tomatoes editorial guides (Soft), a
  trio of adult award/porn lists (Hard) and the film-adult.video catalogue
  (Porn DB).  These are adult titles: availability is resolved through
  :mod:`adult_availability` and anything imported lands in ``english_adult``.

Design rules that match the rest of the app:

- Nothing here accepts a page URL from the browser.  A film is re-identified
  server-side by ``sub_category`` + ``film_key`` from the stored table.
- A build is on demand: the stored feed is served while younger than
  ``CURATED_TTL_SECONDS``; otherwise (or with ``force``) the sources are
  re-scraped and the sub-category rows replaced atomically.
- A source that is unreachable or bot-blocked never breaks the feed: its status
  is recorded and the rows from the other sources are still displayed.
"""

import hashlib
import html as html_module
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

import adult_availability
import database_manager as db
import dns_pin
from genre_labels import normalize_genre_list
import movie_feeds
import source_priority

CURATED_TTL_SECONDS = 12 * 60 * 60.0

LETTERBOXD_TOP500 = "https://letterboxd.com/official/list/letterboxds-top-500-films/"
TASTE_SUPERHERO = "https://www.taste.io/browse/superhero"
TASTE_SCIFI = "https://www.taste.io/browse/mind-bending-sci-fi"
RT_SEXIEST = "https://editorial.rottentomatoes.com/guide/sexiest-movies/"
RT_EROTIC = "https://editorial.rottentomatoes.com/guide/erotic-movies-ranked-worst-to-best/"
IMDB_SEXIEST = "https://www.imdb.com/list/ls050638103/"
LORD_AWARDED = "https://thelordofporn.com/top-10-most-awarded-porn-movies-of-all-time"
FILMADULT_TOP100 = "https://film-adult.video/en/top100.html"
FILMADULT_MOVIES = "https://film-adult.video/en/movies/"
# film-adult movies is a paged catalogue (400+ pages, ~15 films each). It is
# crawled incrementally: every batch adds a few pages to the permanent SQLite
# store, so the feed is offline-served instantly and grows on demand.
FILMADULT_PAGE_DELIM = "/page/{page}/"
FILMADULT_PAGE_ITEMS = 15
CRAWL_BATCH_PAGES = 8
LETTERBOXD_PORN = (
    "https://letterboxd.com/loeweyequeue/list/best-porn-movies-of-my-lifetime/"
)

TMDB_IMAGE = "https://image.tmdb.org/t/p/w500"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.8",
}

SESSION = requests.Session()
SESSION.headers.update(HEADERS)

MAIN_CATEGORIES: Tuple[Dict[str, Any], ...] = (
    {
        "id": "general_movies",
        "title": "General Movies",
        "subtitle": (
            "Mainstream films curated by Letterboxd and Taste.io - superhero, sci-fi, and "
            "the 500 best films of all time."
        ),
        "category": "general_movie",
    },
    {
        "id": "sexiest_all_time",
        "title": "Sexiest Movies of all time",
        "subtitle": (
            "Rotten Tomatoes curation plus award-winning adult film lists; "
            "available in Soft, Hard, and Porn DB versions."
        ),
        "category": "english_adult",
    },
)

SUB_CATEGORIES: Tuple[Dict[str, Any], ...] = (
    {
        "id": "general_top_500",
        "main": "general_movies",
        "title": "Top 500 Movies",
        "label": "Letterboxd Top 500",
        "category": "general_movie",
        "kind": "mainstream",
    },
    {
        "id": "general_superhero",
        "main": "general_movies",
        "title": "Super Hero",
        "label": "Taste.io Super Hero",
        "category": "general_movie",
        "kind": "mainstream",
    },
    {
        "id": "general_scifi",
        "main": "general_movies",
        "title": "Sci-fi",
        "label": "Taste.io Sci-Fi",
        "category": "general_movie",
        "kind": "mainstream",
    },
    {
        "id": "sexiest_soft",
        "main": "sexiest_all_time",
        "title": "Soft",
        "label": "Rotten Tomatoes Editorial",
        "category": "english_adult",
        "kind": "adult",
    },
    {
        "id": "sexiest_hard",
        "main": "sexiest_all_time",
        "title": "Hard",
        "label": "Awarded & Top Adult Films",
        "category": "english_adult",
        "kind": "adult",
    },
    {
        "id": "sexiest_porn_db",
        "main": "sexiest_all_time",
        "title": "Porn DB",
        "label": "film-adult.video",
        "category": "english_adult",
        "kind": "adult",
        "paged": True,
    },
)

_SUB_INDEX = {row["id"]: row for row in SUB_CATEGORIES}
_MAIN_INDEX = {row["id"]: row for row in MAIN_CATEGORIES}

_BUILD_LOCKS: Dict[str, threading.Lock] = {row["id"]: threading.Lock() for row in SUB_CATEGORIES}
_LOCKS_GUARD = threading.Lock()


class CuratedFeedError(Exception):
    """Safe, user-facing failure with an HTTP status."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #


def _text(value: Any, limit: int = 600) -> str:
    return " ".join(str(value or "").split())[:limit]


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number or number < 0:
        return default
    return number


_TAG_RE = re.compile(r"<[^>]+>")


def _plain(value: str) -> str:
    return _text(html_module.unescape(_TAG_RE.sub(" ", str(value or ""))))


def _stable_id(seed: str) -> str:
    return hashlib.sha1(seed.encode("utf-8")).hexdigest()[:24]


def _lock_for(sub_id: str) -> threading.Lock:
    with _LOCKS_GUARD:
        lock = _BUILD_LOCKS.get(sub_id)
        if lock is None:
            lock = threading.Lock()
            _BUILD_LOCKS[sub_id] = lock
        return lock


_PAGE_MAX_BYTES = 8 * 1024 * 1024


def _fetch(url: str, timeout: int = 25) -> Tuple[str, str]:
    """Return ``(html, error_code)``; never raises."""
    if not re.match(r"^https?://", str(url or ""), re.I):
        return "", "invalid_url"
    # Catalogue hosts whose DNS is hijacked by ISP sinkholes are fetched through
    # DoH + a pinned address; the crawl itself stays identical for other hosts.
    if dns_pin.host_is_pinned(url):
        result = dns_pin.fetch(
            url, headers=dict(HEADERS), timeout=(6, timeout), max_bytes=_PAGE_MAX_BYTES
        )
        if result.error:
            return "", result.error
        if result.status != 200:
            return "", f"http_{result.status}"
        return result.content.decode("utf-8", "replace"), ""
    try:
        resp = SESSION.get(url, timeout=timeout)
    except Exception as exc:
        return "", type(exc).__name__
    if resp.status_code != 200:
        return "", f"http_{resp.status_code}"
    return resp.text or "", ""


# --------------------------------------------------------------------------- #
# Letterboxd list markup
# --------------------------------------------------------------------------- #


def _letterboxd_poster(uid: str, slug: str) -> str:
    digits = re.sub(r"\D", "", str(uid or ""))
    clean_slug = re.sub(r"[^a-z0-9-]+", "-", str(slug or "").lower()).strip("-")
    if not digits or not clean_slug:
        return ""
    path = "/".join(digits)
    return (
        f"https://a.ltrbxd.com/resized/film-poster/{path}/"
        f"{digits}-{clean_slug}-0-600-0-900-crop.jpg"
    )


def _split_title_year(name: str) -> Tuple[str, int]:
    text = _text(html_module.unescape(name), 400)
    match = re.match(r"^(.*?)\s*\((\d{4})\)\s*$", text)
    if match:
        return _text(match.group(1), 300), _as_int(match.group(2))
    return text, 0


def _parse_letterboxd_list(html_text: str) -> List[Dict[str, Any]]:
    source = str(html_text or "")
    if "posteritem" not in source:
        return []
    blocks = re.split(r'<li class="posteritem[^"]*"', source)[1:]
    rows: List[Dict[str, Any]] = []
    for order, block in enumerate(blocks, start=1):
        name_match = re.search(r'data-item-name="([^"]*)"', block)
        if not name_match:
            continue
        title, year = _split_title_year(name_match.group(1))
        if not title:
            continue
        slug_match = re.search(r'data-item-slug="([^"]*)"', block)
        link_match = re.search(r'data-item-link="([^"]*)"', block)
        uid_match = re.search(r"film:(\d+)", block)
        rank_match = re.search(r'<p class="list-number">\s*(\d+)\s*</p>', block)
        slug = str(slug_match.group(1)).strip() if slug_match else ""
        uid = str(uid_match.group(1)).strip() if uid_match else ""
        page_url = ""
        if link_match and str(link_match.group(1)).startswith("/"):
            page_url = "https://letterboxd.com" + str(link_match.group(1))
        rows.append(
            {
                "title": title,
                "year": year,
                "rank": _as_int(rank_match.group(1)) if rank_match else order,
                "poster_url": _letterboxd_poster(uid, slug),
                "page_url": page_url,
                "source": "letterboxd",
                "source_url": page_url or LETTERBOXD_TOP500,
                "provider_id": uid or slug,
            }
        )
    return rows


def _collect_letterboxd(list_url: str, label: str, max_pages: int) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    pages = 0
    error = ""
    for page in range(1, max_pages + 1):
        url = list_url if page == 1 else f"{list_url.rstrip('/')}/page/{page}/"
        html_text, err = _fetch(url)
        if err:
            error = error or err
            break
        chunk = _parse_letterboxd_list(html_text)
        if not chunk:
            break
        rows.extend(chunk)
        pages += 1
        if len(chunk) < 100:
            break
    status = "ok" if rows else ("blocked" if error in ("http_403", "http_429") else ("error" if error else "empty"))
    return rows, {
        "id": "letterboxd",
        "label": label,
        "status": status,
        "count": len(rows),
        "pages": pages,
        "note": error,
    }


# --------------------------------------------------------------------------- #
# Taste.io browse markup
# --------------------------------------------------------------------------- #


def _parse_taste(html_text: str) -> List[Dict[str, Any]]:
    source = str(html_text or "")
    match = re.search(
        r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
        source,
        re.S,
    )
    if not match:
        return []
    try:
        payload = json.loads(match.group(1))
    except (TypeError, ValueError):
        return []
    items = (((payload or {}).get("props") or {}).get("pageProps") or {}).get("items") or []
    rows: List[Dict[str, Any]] = []
    for order, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            continue
        title = _text(item.get("name"), 300)
        if not title:
            continue
        slug = str(item.get("slug") or "").strip()
        poster_path = str(item.get("poster") or "").strip()
        poster = (
            f"{TMDB_IMAGE}{poster_path}"
            if poster_path.startswith("/")
            else (poster_path if poster_path.startswith("https://") else "")
        )
        year = 0
        slug_year = re.search(r"-(\d{4})-[A-Za-z0-9_]+$", slug)
        if slug_year:
            year = _as_int(slug_year.group(1))
        directors = [
            _text(row.get("name"), 160)
            for row in (item.get("directors") or [])
            if isinstance(row, dict) and row.get("name")
        ]
        cast = [
            _text(row.get("name"), 120)
            for row in (item.get("cast") or [])
            if isinstance(row, dict) and row.get("name")
        ]
        rating = 0.0
        aggregate = item.get("aggregateRating")
        if isinstance(aggregate, dict):
            rating = _as_float(aggregate.get("ratingValue"))
        if not rating:
            external = item.get("external") or {}
            imdb = external.get("imdb") or {}
            rating = _as_float(imdb.get("ratingAverage"))
        rows.append(
            {
                "title": title,
                "year": year,
                "rank": order,
                "poster_url": poster,
                "page_url": f"https://www.taste.io/movies/{slug}" if slug else "",
                "source": "taste",
                "source_url": f"https://www.taste.io/movies/{slug}" if slug else "",
                "provider_id": slug,
                "overview": _text(item.get("description"), 900),
                "director": ", ".join(directors[:3]),
                "cast": cast[:8],
                "genres": [str(g) for g in (item.get("genre") or [])][:8],
                "rating": rating,
                "rating_source": "IMDb" if rating else "",
                "age_rating": _text(item.get("contentRating"), 20),
                "duration_sec": _as_int(item.get("duration")) * 60,
            }
        )
    return rows


def _collect_taste(url: str, label: str) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    html_text, err = _fetch(url)
    rows = _parse_taste(html_text) if html_text else []
    status = "ok" if rows else ("blocked" if err in ("http_403", "http_429") else ("error" if err else "empty"))
    return rows, {
        "id": "taste",
        "label": label,
        "status": status,
        "count": len(rows),
        "pages": 1 if rows else 0,
        "note": err,
    }


# --------------------------------------------------------------------------- #
# film-adult.video markup (DLE engine)
# --------------------------------------------------------------------------- #


def _parse_film_adult(html_text: str) -> List[Dict[str, Any]]:
    source = str(html_text or "")
    if "poster grid-item" not in source:
        return []
    blocks = re.split(r'<a class="poster grid-item[^"]*"', source)[1:]
    rows: List[Dict[str, Any]] = []
    for order, block in enumerate(blocks, start=1):
        href_match = re.search(r'href="([^"]+)"', block)
        title_match = re.search(r'<h3 class="poster__title[^"]*">(.*?)</h3>', block, re.S)
        title = _plain(title_match.group(1)) if title_match else ""
        if not title:
            img_alt = re.search(r'<img[^>]+alt="([^"]*)"', block)
            title = _plain(img_alt.group(1)) if img_alt else ""
        if not title:
            continue
        href = str(href_match.group(1)).strip() if href_match else ""
        page_url = href if href.startswith("http") else f"https://film-adult.video{href}" if href else ""
        img_match = re.search(r'<img[^>]+src="([^"]+)"', block)
        poster = str(img_match.group(1)).strip() if img_match else ""
        if poster.startswith("/"):
            poster = "https://film-adult.video" + poster
        meta_match = re.search(r'<span class="main_title_new">(.*?)</span>', block, re.S)
        meta_text = _plain(meta_match.group(1)) if meta_match else ""
        year_match = re.search(r"(\d{4})", meta_text)
        quality_match = re.search(r"(4K|2160p|1080p|720p|HD)", meta_text, re.I)
        rating_match = re.search(r'poster__rating-likes[^"]*">\s*([\d.]+)\s*<', block)
        rows.append(
            {
                "title": title,
                "year": _as_int(year_match.group(1)) if year_match else 0,
                "rank": order,
                "poster_url": poster,
                "page_url": page_url,
                "source": "film_adult",
                "source_url": page_url,
                "provider_id": (re.search(r"/en/(\d+)-", href).group(1) if re.search(r"/en/(\d+)-", href) else ""),
                "rating": _as_float(rating_match.group(1)) if rating_match else 0.0,
                "rating_source": "film-adult" if rating_match else "",
                "metadata": {"quality": quality_match.group(1).upper() if quality_match else ""},
            }
        )
    return rows


def _collect_film_adult(url: str, label: str, limit: int = 120) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    html_text, err = _fetch(url)
    rows = _parse_film_adult(html_text)[:limit] if html_text else []
    status = "ok" if rows else ("blocked" if err in ("http_403", "http_429") else ("error" if err else "empty"))
    return rows, {
        "id": "film_adult",
        "label": label,
        "status": status,
        "count": len(rows),
        "pages": 1 if rows else 0,
        "note": err,
    }


def _parse_film_adult_total_pages(html_text: str) -> int:
    """Highest ``/page/N/`` number in the DLE pagination block (0 if absent)."""
    pages = [int(n) for n in re.findall(r"/page/(\d+)/", str(html_text or ""))]
    return max(pages) if pages else 0


def _film_adult_page_url(page: int) -> str:
    base = FILMADULT_MOVIES.rstrip("/")
    return base + "/" if page <= 1 else f"{base}/page/{page}/"


def _collect_film_adult_pages(
    start_page: int, batch_pages: int
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Fetch ``batch_pages`` consecutive catalogue pages of film-adult movies.

    Returns the merged raw rows and a provider dict carrying the crawl cursor so
    the caller can persist where to continue next time. Stops early when a page
    yields no rows (end of catalogue) or a fetch error occurs, keeping whatever
    was already collected.
    """
    rows: List[Dict[str, Any]] = []
    total_pages = 0
    last_page = max(int(start_page or 1), 1)
    error = ""
    pages_done = 0
    exhausted = False
    for offset in range(max(int(batch_pages), 1)):
        page = int(start_page or 1) + offset
        html_text, err = _fetch(_film_adult_page_url(page))
        if err:
            error = error or err
            break
        if page == int(start_page or 1):
            total_pages = _parse_film_adult_total_pages(html_text)
        chunk = _parse_film_adult(html_text)
        if not chunk:
            if page == int(start_page or 1):
                # Source may have changed its markup; surface it as an error.
                error = error or "empty"
            exhausted = True
            break
        # Rank across the whole catalogue keeps the display order stable as more
        # pages stream in.
        base_rank = (page - 1) * FILMADULT_PAGE_ITEMS
        for index, row in enumerate(chunk, start=1):
            row["rank"] = base_rank + index
        rows.extend(chunk)
        pages_done += 1
        last_page = page
        if len(chunk) < FILMADULT_PAGE_ITEMS:
            exhausted = True
            break
        if total_pages and page >= total_pages:
            break
    status = "ok" if rows else ("blocked" if error in ("http_403", "http_429") else ("error" if error else "empty"))
    complete = (bool(total_pages) and last_page >= total_pages) or (not total_pages and exhausted)
    return rows, {
        "id": "film_adult",
        "label": "film-adult Movies",
        "status": status,
        "count": len(rows),
        "pages": pages_done,
        "page": last_page,
        "total_pages": total_pages,
        "complete": complete,
        "note": error,
    }


_DURATION_RE = re.compile(
    r"(?:(\d{1,2}):)?(\d{1,2}):(\d{2})"
)


def _parse_film_adult_detail(html_text: str) -> Dict[str, Any]:
    """Detail-page metadata for one film-adult movie (director, cast, duration)."""
    source = str(html_text or "")
    patch: Dict[str, Any] = {}

    director_match = re.search(
        r"<li><span>Directed by:</span>\s*<a[^>]*>(.*?)</a>", source, re.S
    )
    if director_match:
        patch["director"] = _text(director_match.group(1), 160)

    casting_match = re.search(r"<li><span>Casting:</span>(.*?)</li>", source, re.S)
    if casting_match:
        patch["cast"] = [
            _plain(chunk)
            for chunk in re.findall(r">([^<>]+)</a>", casting_match.group(1))
            if _plain(chunk)
        ][:12]

    genre_match = re.search(r"<li><span>Genre:</span>(.*?)</li>", source, re.S)
    if genre_match:
        patch["genres"] = normalize_genre_list([
            _plain(chunk)
            for chunk in re.findall(r">([^<>]+)</a>", genre_match.group(1))
            if _plain(chunk)
        ], limit=8)

    duration_match = re.search(
        r"<li><span>Duration:</span>\s*([\d:]+)\s*</li>", source
    )
    if duration_match:
        parts = _DURATION_RE.match(duration_match.group(1))
        if parts:
            hours = _as_int(parts.group(1)) if parts.group(1) else 0
            patch["duration_sec"] = (hours * 60 + _as_int(parts.group(2))) * 60 + _as_int(parts.group(3))

    description_match = re.search(
        r'<div class="page__text full-text[^"]*">(.*?)</div>', source, re.S
    )
    if description_match:
        patch["overview"] = _text(description_match.group(1), 900)

    ld_match = re.search(
        r'<script type="application/ld\+json">(.*?)</script>', source, re.S
    )
    if ld_match:
        try:
            graph = json.loads(ld_match.group(1)) or {}
        except (TypeError, ValueError):
            graph = {}
        movie = None
        if isinstance(graph, dict):
            movie = graph
            nodes = graph.get("@graph")
            if isinstance(nodes, list):
                for node in nodes:
                    if isinstance(node, dict) and node.get("@type") == "Movie":
                        movie = node
                        break
        if isinstance(movie, dict):
            patch.setdefault("overview", _text(movie.get("description"), 900))
    return patch


def _enrich_film_adult_item(sub: Dict[str, Any], item: Dict[str, Any]) -> Dict[str, Any]:
    """Fill director/cast/duration from the movie's own detail page once."""
    page_url = str(item.get("page_url") or "")
    if str(item.get("provider") or "").lower() != "film_adult" or not page_url:
        return item
    if item.get("director") and item.get("cast"):
        return item
    html_text, err = _fetch(page_url)
    if err:
        return item
    patch = _parse_film_adult_detail(html_text)
    if not patch:
        return item
    item = dict(item)
    for key, value in patch.items():
        if value and (key == "overview" or not item.get(key)):
            item[key] = value
    try:
        db.update_curated_film_metadata(sub["id"], item["id"], patch)
    except Exception:
        pass
    return item


# --------------------------------------------------------------------------- #
# thelordofporn top-10 markup
# --------------------------------------------------------------------------- #


def _parse_lordofporn(html_text: str) -> List[Dict[str, Any]]:
    source = str(html_text or "")
    if "top-slider__slide" not in source:
        return []
    blocks = re.split(r'<div class="top-slider__slide">', source)[1:]
    rows: List[Dict[str, Any]] = []
    for order, block in enumerate(blocks, start=1):
        title_match = re.search(r'<h3 class="top-slider__title">(.*?)</h3>', block, re.S)
        if not title_match:
            continue
        raw = _plain(title_match.group(1))
        rank_match = re.search(r"#(\d+)", raw)
        title = re.sub(r"^#?\d+\s*", "", raw).strip()
        if not title:
            continue
        img_match = re.search(r'data-lazy-src="([^"]+)"', block) or re.search(r'<noscript><img[^>]+src="([^"]+)"', block)
        poster = str(img_match.group(1)).strip() if img_match else ""
        cast: List[str] = []
        cast_match = re.search(
            r"<strong>CAST:\s*</strong>(.*?)</h4>", block, re.S | re.I
        )
        if cast_match:
            cast = [
                _plain(chunk)
                for chunk in re.findall(r">([^<>]+)</a>", cast_match.group(1))
                if _plain(chunk)
            ][:12]
        producer = ""
        prod_match = re.search(r"<strong>PRODUCER:\s*</strong>\s*<a[^>]*>(.*?)</a>", block, re.S | re.I)
        if prod_match:
            producer = _plain(prod_match.group(1))
        release_match = re.search(r"<strong>RELEASE:</strong>\s*([^<]+)</h4>", block, re.I)
        release = _plain(release_match.group(1)) if release_match else ""
        year_match = re.search(r"(\d{4})", release)
        rows.append(
            {
                "title": title,
                "year": _as_int(year_match.group(1)) if year_match else 0,
                "rank": _as_int(rank_match.group(1)) if rank_match else order,
                "poster_url": poster,
                "page_url": LORD_AWARDED,
                "source": "thelordofporn",
                "source_url": LORD_AWARDED,
                "provider_id": title.casefold(),
                "cast": cast,
                "metadata": {"producer": producer, "release": release},
            }
        )
    rows.sort(key=lambda row: (row["rank"] or 999, row["title"].casefold()))
    return rows


def _collect_lordofporn() -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    html_text, err = _fetch(LORD_AWARDED)
    rows = _parse_lordofporn(html_text) if html_text else []
    status = "ok" if rows else ("blocked" if err in ("http_403", "http_429") else ("error" if err else "empty"))
    return rows, {
        "id": "thelordofporn",
        "label": "TheLordOfPorn",
        "status": status,
        "count": len(rows),
        "pages": 1 if rows else 0,
        "note": err,
    }


# --------------------------------------------------------------------------- #
# Rotten Tomatoes editorial (reuses the existing parser)
# --------------------------------------------------------------------------- #


def _collect_editorial(url: str, label: str, provider_id: str = "rottentomatoes") -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    html_text, err = _fetch(url)
    parsed = movie_feeds._parse_editorial(html_text) if html_text else []
    rows: List[Dict[str, Any]] = []
    for row in parsed:
        rows.append(
            {
                "title": _text(row.get("title"), 300),
                "year": _as_int(row.get("year")),
                "rank": _as_int(row.get("rank")),
                "poster_url": str(row.get("poster") or ""),
                "page_url": str(row.get("rt_url") or ""),
                "source": "rottentomatoes",
                "source_url": str(row.get("rt_url") or ""),
                "provider_id": str(row.get("rt_slug") or ""),
                "overview": _text(row.get("overview"), 900),
                "director": _text(row.get("director"), 160),
                "cast": [str(name)[:120] for name in (row.get("cast") or [])][:8],
                "rating": 0.0,
                "rating_source": "",
                "metadata": {"tomato_score": _as_int(row.get("tomato_score"))},
            }
        )
    status = "ok" if rows else ("blocked" if err in ("http_403", "http_429") else ("error" if err else "empty"))
    return rows, {
        "id": provider_id,
        "label": label,
        "status": status,
        "count": len(rows),
        "pages": 1 if rows else 0,
        "note": err,
    }


# --------------------------------------------------------------------------- #
# IMDb placeholder (bot-blocked: recorded, never fatal)
# --------------------------------------------------------------------------- #


def _collect_imdb(url: str, label: str) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    html_text, err = _fetch(url)
    usable = bool(html_text) and "<li" in html_text and len(html_text) > 20000
    status = "ok" if usable else ("blocked" if not usable else "empty")
    return [], {
        "id": "imdb",
        "label": label,
        "status": status,
        "count": 0,
        "pages": 0,
        "note": err or "IMDb blocked automated access (HTTP 202 with no content).",
    }


# --------------------------------------------------------------------------- #
# Builders per sub-category
# --------------------------------------------------------------------------- #


def _merge_results(
    results: List[Tuple[List[Dict[str, Any]], Dict[str, Any]]]
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    rows: List[Dict[str, Any]] = []
    providers: List[Dict[str, Any]] = []
    for chunk, provider in results:
        rows.extend(chunk)
        providers.append(provider)
    return rows, providers


def _build_top_500() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    return _merge_results([_collect_letterboxd(LETTERBOXD_TOP500, "Letterboxd Top 500", 5)])


def _build_superhero() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    return _merge_results([_collect_taste(TASTE_SUPERHERO, "Taste.io Super Hero")])


def _build_scifi() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    return _merge_results([_collect_taste(TASTE_SCIFI, "Taste.io Sci-Fi")])


def _build_soft() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    with ThreadPoolExecutor(max_workers=3) as pool:
        future_sex = pool.submit(
            _collect_editorial, RT_SEXIEST, "RT Sexiest Movies", "rt_sexiest"
        )
        future_erotic = pool.submit(
            _collect_editorial, RT_EROTIC, "RT Erotic Movies", "rt_erotic"
        )
        future_imdb = pool.submit(_collect_imdb, IMDB_SEXIEST, "IMDb Sexiest List")
        results = [future_sex.result(), future_erotic.result(), future_imdb.result()]
    return _merge_results(results)


def _build_hard() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    with ThreadPoolExecutor(max_workers=3) as pool:
        future_lord = pool.submit(_collect_lordofporn)
        future_fa = pool.submit(_collect_film_adult, FILMADULT_TOP100, "film-adult Top 100")
        future_lb = pool.submit(_collect_letterboxd, LETTERBOXD_PORN, "Letterboxd Best Porn", 2)
        results = [future_lord.result(), future_fa.result(), future_lb.result()]
    return _merge_results(results)


def _build_porn_db() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    # First batch of the paged catalogue. Later batches are fetched by the
    # incremental crawl in ``ensure_sub`` (see ``_crawl_paged_sub``).
    rows, provider = _collect_film_adult_pages(1, CRAWL_BATCH_PAGES)
    return _merge_results([(rows, provider)])


_BUILDERS: Dict[str, Callable[[], Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]]] = {
    "general_top_500": _build_top_500,
    "general_superhero": _build_superhero,
    "general_scifi": _build_scifi,
    "sexiest_soft": _build_soft,
    "sexiest_hard": _build_hard,
    "sexiest_porn_db": _build_porn_db,
}


# --------------------------------------------------------------------------- #
# Row normalisation + persistence
# --------------------------------------------------------------------------- #


def _normalise_rows(sub: Dict[str, Any], rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Deduplicate and turn raw parser rows into ``curated_films`` payloads."""
    seen: set = set()
    out: List[Dict[str, Any]] = []
    for row in rows:
        title = _text(row.get("title"), 300)
        if not title:
            continue
        year = _as_int(row.get("year"))
        key_seed = f"{sub['id']}|{row.get('source') or ''}|{title.casefold()}|{year}"
        dedupe_key = f"{title.casefold()}|{year}"
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        out.append(
            {
                "film_key": _stable_id(key_seed),
                "title": title,
                "year": year,
                "rank": _as_int(row.get("rank")) or len(out) + 1,
                "poster_url": str(row.get("poster_url") or ""),
                "overview": _text(row.get("overview"), 900),
                "director": _text(row.get("director"), 160),
                "cast": [str(name)[:120] for name in (row.get("cast") or [])][:12],
                "actresses": [str(name)[:120] for name in (row.get("actresses") or [])][:12],
                "genres": [str(g)[:60] for g in (row.get("genres") or [])][:8],
                "rating": round(_as_float(row.get("rating")), 2),
                "rating_source": _text(row.get("rating_source"), 40),
                "age_rating": _text(row.get("age_rating"), 20),
                "duration_sec": _as_int(row.get("duration_sec")),
                "source": _text(row.get("source"), 120),
                "source_url": str(row.get("source_url") or row.get("page_url") or ""),
                "page_url": str(row.get("page_url") or row.get("source_url") or ""),
                "provider_id": str(row.get("provider_id") or "")[:120],
                "metadata": dict(row.get("metadata") or {}),
                "media_type": "movie",
                "category": sub["category"],
            }
        )
    # Stable display order: known ranks first, then title.
    out.sort(key=lambda row: (row["rank"] or 99999, row["title"].casefold()))
    return out


def _state_is_fresh(state: Optional[Dict[str, Any]]) -> bool:
    if not state:
        return False
    built_at = str(state.get("built_at") or "").strip()
    if not built_at:
        return False
    try:
        stamp = time.mktime(time.strptime(built_at[:19], "%Y-%m-%dT%H:%M:%S"))
    except (TypeError, ValueError):
        return False
    return (time.time() - stamp) < CURATED_TTL_SECONDS


def _store(sub: Dict[str, Any], rows: List[Dict[str, Any]], providers: List[Dict[str, Any]]) -> int:
    status_map = {row["id"]: row for row in providers if isinstance(row, dict)}
    return db.replace_curated_films(sub["id"], rows, status_map)


def _provider_crawl(
    providers: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Extract the crawl cursor from the (single) paged provider, if any."""
    for provider in providers or []:
        if isinstance(provider, dict) and provider.get("total_pages") is not None:
            return provider
    return {}


def _store_paged(sub: Dict[str, Any], rows: List[Dict[str, Any]], providers: List[Dict[str, Any]]) -> int:
    """Persist a paged source: replace on the first batch, append afterwards.

    ``rows`` is already the full stored set on a replace (cursor page == total),
    but ``append_curated_films`` also refreshes metadata for the same films, so
    always appending is safe and keeps earlier pages when a batch fails midway.
    """
    status_map = {row["id"]: row for row in providers if isinstance(row, dict)}
    crawl = _provider_crawl(providers)
    page = int(crawl.get("page") or 0)
    total = int(crawl.get("total_pages") or 0)
    complete = bool(crawl.get("complete"))
    note = str(crawl.get("note") or "")
    return db.append_curated_films(
        sub["id"],
        rows,
        status_map,
        crawl_page=max(page, 0),
        crawl_total_pages=max(total, 0),
        crawl_complete=complete,
        crawl_note=note,
    )


def _fetch_first_batch(sub: Dict[str, Any], keep_cursor: Dict[str, Any] = None) -> None:
    """Build/refresh the first batch of a paged source (pages 1..BATCH).

    ``keep_cursor`` lets a refresh keep the previously reached crawl position so
    the accumulated catalogue and its "more" progress are not thrown away when
    the user just wants fresh first-page metadata.
    """
    raw_rows, providers = _BUILDERS[sub["id"]]()
    rows = _normalise_rows(sub, raw_rows)
    crawl = _provider_crawl(providers)
    if keep_cursor:
        old_page = _as_int(keep_cursor.get("crawl_page"))
        old_total = _as_int(keep_cursor.get("crawl_total_pages"))
        old_complete = bool(_as_int(keep_cursor.get("crawl_complete")))
        if old_page > _as_int(crawl.get("page")):
            crawl = dict(crawl)
            crawl["page"] = old_page
            crawl["total_pages"] = old_total or _as_int(crawl.get("total_pages"))
            crawl["complete"] = old_complete
            providers = [crawl]
    _store_paged(sub, rows, providers)


def _crawl_paged_sub(
    sub: Dict[str, Any],
    state: Optional[Dict[str, Any]],
    force: bool,
    more: bool,
) -> None:
    """Advance one batch of the incremental film-adult movie crawl.

    ``force`` re-fetches the first batch (metadata refresh) but keeps the stored
    rows and crawl cursor. ``more`` appends the next batch. Otherwise (first
    open with no rows) the first batch is built. The permanent offline store is
    never touched when nothing is asked, so a paged feed stays instantly
    browsable across restarts.
    """
    state = state or {}
    total_pages = _as_int(state.get("crawl_total_pages"))
    page = _as_int(state.get("crawl_page"))
    complete = bool(_as_int(state.get("crawl_complete")))
    have = db.count_curated_films(sub["id"])

    if force:
        # Refresh the first page's metadata but keep the accumulated catalogue
        # and crawl cursor: forcing must not shrink a growing paged feed.
        _fetch_first_batch(sub, keep_cursor=state)
        return

    if more:
        if complete or (total_pages and page >= total_pages):
            return
        next_page = (page + 1) if page else 1
        if not total_pages or next_page <= 1:
            _fetch_first_batch(sub)
            return
        raw_rows, provider = _collect_film_adult_pages(next_page, CRAWL_BATCH_PAGES)
        rows = _normalise_rows(sub, raw_rows)
        if not rows:
            db.mark_curated_feed_error(sub["id"], "The next page returned no films.")
            return
        _store_paged(sub, rows, [provider])
        return

    # First open: build the first batch if the store is empty.
    if have <= 0:
        _fetch_first_batch(sub)



# --------------------------------------------------------------------------- #
# Public feed payloads
# --------------------------------------------------------------------------- #


def main_definitions() -> List[Dict[str, Any]]:
    return [dict(row) for row in MAIN_CATEGORIES]


def sub_definition(sub_id: Any) -> Dict[str, Any]:
    key = str(sub_id or "").strip().lower()
    sub = _SUB_INDEX.get(key)
    if not sub:
        raise CuratedFeedError("Unknown film sub-category.", 404)
    return sub


def feeds_payload() -> Dict[str, Any]:
    """The two main chips, each with its sub-categories and stored counts."""
    mains: List[Dict[str, Any]] = []
    for main in MAIN_CATEGORIES:
        subs = []
        for sub in SUB_CATEGORIES:
            if sub["main"] != main["id"]:
                continue
            state = db.get_curated_feed_state(sub["id"]) or {}
            subs.append(
                {
                    "id": sub["id"],
                    "title": sub["title"],
                    "label": sub["label"],
                    "category": sub["category"],
                    # Data-driven 18+ gate: the client gates on this flag, never
                    # on the sub id, so a new adult sub-category inherits it.
                    "gate": sub["category"] == "english_adult",
                    "paged": bool(sub.get("paged")),
                    "item_count": int(state.get("item_count") or db.count_curated_films(sub["id"])),
                    "crawl_page": _as_int(state.get("crawl_page")),
                    "crawl_total_pages": _as_int(state.get("crawl_total_pages")),
                    "crawl_complete": bool(_as_int(state.get("crawl_complete"))),
                    "built_at": str(state.get("built_at") or ""),
                    "last_error": str(state.get("last_error") or ""),
                }
            )
        mains.append(
            {
                "id": main["id"],
                "title": main["title"],
                "subtitle": main["subtitle"],
                "category": main["category"],
                "subs": subs,
            }
        )
    return {"ok": True, "mains": mains}


def _db_row_to_item(sub: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
    metadata = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    item = {
        "id": str(row.get("film_key") or ""),
        "feed": sub["id"],
        "provider": str(row.get("source") or "curated"),
        "provider_id": str(row.get("provider_id") or ""),
        "page_url": str(row.get("source_url") or ""),
        "title": _text(row.get("title"), 300),
        "thumb": str(row.get("poster_url") or ""),
        "poster_url": str(row.get("poster_url") or ""),
        "year": _as_int(row.get("year")),
        "rank": _as_int(row.get("rank")),
        "overview": _text(row.get("overview"), 900),
        "director": _text(row.get("director"), 160),
        "cast": list(row.get("cast") or [])[:12],
        "actresses": list(row.get("actresses") or [])[:12],
        "genres": list(row.get("genres") or [])[:8],
        "rating": round(_as_float(row.get("rating")), 2),
        "rating_source": str(row.get("rating_source") or ""),
        "age_rating": str(row.get("age_rating") or ""),
        "duration_sec": _as_int(row.get("duration_sec")),
        "media_type": "movie",
        "category": sub["category"],
        "site_label": _label_for(sub, row),
        "tomato_score": _as_int(metadata.get("tomato_score")),
        "quality": str(metadata.get("quality") or ""),
    }
    return item


def _label_for(sub: Dict[str, Any], row: Dict[str, Any]) -> str:
    source = str(row.get("source") or "").lower()
    return {
        "letterboxd": "Letterboxd",
        "taste": "Taste.io",
        "rottentomatoes": "Rotten Tomatoes",
        "film_adult": "film-adult.video",
        "thelordofporn": "TheLordOfPorn",
    }.get(source, sub.get("label") or "Curated")


def _build_sub(sub: Dict[str, Any]) -> List[Dict[str, Any]]:
    builder = _BUILDERS.get(sub["id"])
    if not builder:
        raise CuratedFeedError("Sub-category has no builder.", 404)
    try:
        raw_rows, providers = builder()
    except Exception as exc:  # defensive: a scraper bug must not kill the tab
        db.mark_curated_feed_error(sub["id"], f"{type(exc).__name__}: {exc}")
        raise CuratedFeedError(
            "The curated source could not be read right now. Try again later.", 502
        )
    rows = _normalise_rows(sub, raw_rows)
    if not rows:
        db.mark_curated_feed_error(sub["id"], "No films could be read.")
        raise CuratedFeedError(
            "The curated source returned no films. Try again later.", 502
        )
    _store(sub, rows, providers)
    return rows


def _is_paged_sub(sub: Dict[str, Any]) -> bool:
    return bool(sub.get("paged"))


def ensure_sub(sub_id: Any, force: bool = False, more: bool = False) -> Dict[str, Any]:
    """Return ``(sub, items, providers, cache_state)`` for one sub-category.

    Non-paged sub-categories serve the stored rows while the build is fresh and
    re-scrape under a per-sub-category lock when stale.

    Paged sub-categories (film-adult Movies, 400+ pages) keep a crawl cursor in
    ``curated_feed_state``: the first request builds the first batch and later
    ``more=True`` requests append the next batch, so the offline catalogue grows
    without ever re-fetching pages that are already stored. ``force`` refreshes
    the first batch's metadata while keeping the accumulated catalogue and the
    crawl cursor, so a growing paged feed never shrinks.
    """
    sub = sub_definition(sub_id)
    if _is_paged_sub(sub):
        return _ensure_paged_sub(sub, force=force, more=more)

    state = db.get_curated_feed_state(sub["id"])
    if not force and _state_is_fresh(state) and db.count_curated_films(sub["id"]) > 0:
        return {"sub": sub, "cache_hit": True, "state": state}

    lock = _lock_for(sub["id"])
    with lock:
        state = db.get_curated_feed_state(sub["id"])
        if not force and _state_is_fresh(state) and db.count_curated_films(sub["id"]) > 0:
            return {"sub": sub, "cache_hit": True, "state": state}
        stored = _build_sub(sub)
        return {
            "sub": sub,
            "cache_hit": False,
            "state": db.get_curated_feed_state(sub["id"]),
            "items": [_db_row_to_item(sub, row) for row in stored],
        }


def _ensure_paged_sub(sub: Dict[str, Any], force: bool, more: bool) -> Dict[str, Any]:
    sub_id = sub["id"]
    lock = _lock_for(sub_id)
    with lock:
        state = db.get_curated_feed_state(sub_id) or {}
        have = db.count_curated_films(sub_id)

        # Already have an offline catalogue and nothing new is requested.
        if not force and not more and have > 0:
            return {"sub": sub, "cache_hit": True, "state": state, "paged": True}

        _crawl_paged_sub(sub, state, force=force, more=more)
        new_state = db.get_curated_feed_state(sub_id) or {}
        return {
            "sub": sub,
            "cache_hit": False,
            "state": new_state,
            "paged": True,
            "items": [
                _db_row_to_item(sub, row)
                for row in db.query_curated_films(sub_id)
            ],
        }


def feed_payload(
    sub_id: Any,
    force: bool = False,
    search: str = "",
    more: bool = False,
    page: int = 1,
    per_page: int = 48,
    **filters: Any,
) -> Dict[str, Any]:
    result = ensure_sub(sub_id, force=force, more=more)
    sub = result["sub"]
    state = result.get("state") or {}
    paged = bool(result.get("paged"))
    raw = result.get("items")
    has_filters = bool(str(search or "").strip())
    if not has_filters:
        has_filters = any(
            filters.get(key) not in (None, "", 0, 0.0)
            for key in (
                "year_from", "year_to", "rating_min", "genre",
                "duration_min", "duration_max", "director", "cast",
            )
        ) or filters.get("metadata", "all") != "all" or filters.get("sort_by", "rank") != "rank"
    total_filtered = None
    if raw is None or has_filters:
        total_filtered = db.count_curated_films(
            sub["id"],
            search=search,
            **{key: value for key, value in filters.items() if key != "sort_by"},
        )
        rows = db.query_curated_films(
            sub["id"],
            search=search,
            limit=per_page,
            offset=max(0, (page - 1) * per_page),
            **filters,
        )
        items = [_db_row_to_item(sub, row) for row in rows]
    else:
        clean = str(search or "").strip().lower()
        items = [
            item for item in raw
            if not clean or clean in item["title"].lower()
        ]
    stored_total = db.count_curated_films(sub["id"])
    if total_filtered is None:
        total_filtered = stored_total
    page_total = max(0, (total_filtered + per_page - 1) // per_page)
    has_more_filtered = page < page_total
    provider_status = state.get("provider_status") or {}
    if isinstance(provider_status, str):
        try:
            provider_status = json.loads(provider_status)
        except (TypeError, ValueError):
            provider_status = {}
    providers = [
        {
            "id": str(row.get("id") or ""),
            "label": str(row.get("label") or row.get("id") or "Source"),
            "status": str(row.get("status") or "unknown"),
            "count": _as_int(row.get("count")),
        }
        for row in (provider_status.values() if isinstance(provider_status, dict) else [])
        if isinstance(row, dict)
    ]
    crawl_page = _as_int(state.get("crawl_page"))
    crawl_total = _as_int(state.get("crawl_total_pages"))
    crawl_complete = bool(_as_int(state.get("crawl_complete")))
    has_more = paged and not crawl_complete
    if paged:
        msg = (
            f"page {crawl_page}/{crawl_total} - {stored_total} films stored. "
            "Select a film to check download sources."
        )
    else:
        msg = (
            f"{stored_total} films from {sub['label']}. Select a film to check "
            "download sources."
        )
    main = _MAIN_INDEX.get(sub["main"]) or {}
    return {
        "ok": True,
        "main": {"id": main.get("id"), "title": main.get("title")},
        "feed": {
            "id": sub["id"],
            "title": sub["title"],
            "label": sub["label"],
            "category": sub["category"],
            "paged": paged,
        },
        "items": items,
        "providers": providers,
        "warnings": [],
        "has_more": has_more,
        "result": {
            "page": page,
            "per_page": per_page,
            "total": total_filtered,
            "total_pages": page_total,
            "has_more": has_more_filtered,
            "paginated": bool(raw is None or has_filters),
        },
        "crawl": {
            "page": crawl_page,
            "total_pages": crawl_total,
            "complete": crawl_complete,
        },
        "message": msg,
        "cache_state": {
            "hit": bool(result.get("cache_hit")),
            "ttl": int(CURATED_TTL_SECONDS),
            "built_at": str(state.get("built_at") or ""),
        },
    }


def get_item(sub_id: Any, film_key: Any) -> Dict[str, Any]:
    sub = sub_definition(sub_id)
    key = str(film_key or "").strip()
    if not key:
        raise CuratedFeedError("Invalid movie item.", 400)
    row = db.get_curated_film(sub["id"], key)
    if row:
        return _db_row_to_item(sub, row)
    # Cold cache: build once, then look again.
    ensure_sub(sub["id"])
    row = db.get_curated_film(sub["id"], key)
    if not row:
        raise CuratedFeedError("Movie item not found. Reload the feed.", 404)
    return _db_row_to_item(sub, row)


# --------------------------------------------------------------------------- #
# Source resolution
# --------------------------------------------------------------------------- #


def _mainstream_sources(item: Dict[str, Any], api_key: str, tmdb_key: str, include_nzb: bool) -> Dict[str, Any]:
    proxy = {
        "id": item["id"],
        "feed": item["feed"],
        "provider": item.get("provider") or "curated",
        "provider_id": item.get("provider_id") or "",
        "page_url": item.get("page_url") or "",
        "title": item["title"],
        "thumb": item.get("thumb") or "",
        "site_label": item.get("site_label") or "Curated",
        "year": _as_int(item.get("year")),
        "overview": item.get("overview") or "",
        "media_type": "movie",
        "webdl": "unsupported",
    }
    payload = movie_feeds.resolve_item_sources(
        proxy, api_key, tmdb_key=tmdb_key, include_nzb=include_nzb
    )
    links: List[Dict[str, str]] = []
    if item.get("page_url"):
        links.append({"label": item.get("site_label") or "Curated source", "url": item["page_url"]})
    for link in payload.get("links") or []:
        if link.get("url") and all(link["url"] != row["url"] for row in links):
            links.append(link)
    payload["links"] = links
    payload["feed"] = item["feed"]
    payload["category"] = "general_movie"
    payload["site_label"] = item.get("site_label") or "Curated"
    if not payload.get("release_page_url"):
        payload["release_page_url"] = item.get("page_url") or ""
    payload["release_page_label"] = "Open release page"
    if not payload.get("overview"):
        payload["overview"] = item.get("overview") or ""
    if not payload.get("poster_url"):
        payload["poster_url"] = item.get("thumb") or ""
    return payload


def _empty_adult_availability(error: str, *, configured: bool) -> Dict[str, Any]:
    """Availability shape used when the adult resolver cannot run.

    The panel still receives the priority legend and the release-page link, so a
    missing key degrades to "no sources yet" instead of an orderless payload.
    """
    return {
        "ok": False,
        "configured": configured,
        "error": error,
        "torrents": {"cached": [], "uncached": [], "unknown": []},
        "nzb": [],
        "nzb_groups": {"drunkenslug": [], "nzb_other": []},
        "counts": {
            "cached": 0,
            "uncached": 0,
            "unknown": 0,
            "nzb": 0,
            "drunkenslug": 0,
            "nzb_other": 0,
        },
        "recommended_order": source_priority.recommended_order(),
        "webdl": "unknown",
        "webdl_supported": False,
    }


def _adult_sources(item: Dict[str, Any], api_key: str, include_nzb: bool) -> Dict[str, Any]:
    release = {
        "id": item["id"],
        "title": item["title"],
        "site": item.get("site_label") or "Adult curation",
        "network": "",
        "date": "",
        "external_id": "",
        "poster_url": item.get("thumb") or "",
        "url": item.get("page_url") or "",
        "metadata_endpoint": "scenes",
        "webdl": item.get("webdl") or "unsupported",
    }
    if str(api_key or "").strip():
        try:
            availability = adult_availability.resolve_cached(
                release, api_key, include_nzb=include_nzb, scope="feed"
            )
        except adult_availability.AvailabilityError as exc:
            availability = _empty_adult_availability(str(exc), configured=True)
        except Exception as exc:  # defensive
            availability = _empty_adult_availability(
                f"Availability check failed ({type(exc).__name__}).",
                configured=True,
            )
    else:
        availability = _empty_adult_availability(
            "TorBox API Key is not set in Settings.", configured=False
        )
    links: List[Dict[str, str]] = []
    if item.get("page_url"):
        links.append({"label": item.get("site_label") or "Curated source", "url": item["page_url"]})
    return {
        **item,
        "ok": True,
        "original_url": item.get("page_url") or "",
        "release_page_url": item.get("page_url") or "",
        "release_page_label": "Open release page",
        "availability": availability,
        "streams": [],
        "stream_warnings": [
            {
                "code": "streams_unsupported",
                "message": (
                    "Direct sources are not fetched for adult curated films; "
                    "use torrent, NZB, or open the original page."
                ),
            }
        ],
        "links": links,
        "metadata": {},
        "tmdb": {},
        "trailer_url": "",
        "trailer_name": "",
        "category": "english_adult",
        "webdl": "unsupported",
        "auto_add": {
            "enabled": True,
            "note": (
                "Torrents/NZBs sent to TorBox are monitored automatically and imported "
                "into the Library after the download finishes."
            ),
        },
        "metadata_status": {"source": "ok" if item.get("page_url") else "partial"},
    }


def bulk_enrich_film_adult() -> int:
    """Fill missing film-adult detail metadata after catalogue crawl completes.

    This is separate from catalogue crawling. Existing fields stay untouched in
    ``update_curated_film_metadata``; only rows with at least one missing field
    are fetched.
    """
    from task_state import TASK_MGR, TaskCancelled

    sub = sub_definition("sexiest_porn_db")
    state = db.get_curated_feed_state(sub["id"]) or {}
    if not bool(_as_int(state.get("crawl_complete"))):
        raise CuratedFeedError(
            "Complete the film-adult crawl to EOF before running metadata enrichment.",
            409,
        )
    rows = db.query_curated_films(sub["id"])
    targets = [
        row for row in rows
        if row.get("source") == "film_adult"
        and (row.get("source_url") or row.get("page_url"))
        and (
            not row.get("overview")
            or not row.get("director")
            or not row.get("cast")
            or not row.get("genres")
            or int(row.get("duration_sec") or 0) <= 0
        )
    ]
    TASK_MGR.update(total=len(targets), current=0)
    if not targets:
        return 0

    completed = 0
    updated = 0
    lock = threading.Lock()

    def enrich(row: Dict[str, Any]) -> bool:
        detail_url = str(row.get("source_url") or row.get("page_url") or "")
        html_text, err = _fetch(detail_url)
        if err or not html_text:
            return False
        patch = _parse_film_adult_detail(html_text)
        if not patch:
            return False
        db.update_curated_film_metadata(sub["id"], str(row.get("film_key") or ""), patch)
        return True

    pool = ThreadPoolExecutor(max_workers=4)
    futures = [pool.submit(enrich, row) for row in targets]
    try:
        for future in as_completed(futures):
            TASK_MGR.raise_if_cancelled()
            with lock:
                completed += 1
                if future.result():
                    updated += 1
                TASK_MGR.update(
                    current=completed,
                    message=f"Enrich film-adult ({completed}/{len(targets)})",
                )
    except BaseException:
        for future in futures:
            future.cancel()
        pool.shutdown(wait=False, cancel_futures=True)
        raise
    else:
        pool.shutdown(wait=True)
    return updated


def resolve_item_sources(
    sub_id: Any,
    film_key: Any,
    api_key: str,
    *,
    tmdb_key: str = "",
    include_nzb: bool = True,
) -> Dict[str, Any]:
    sub = sub_definition(sub_id)
    item = get_item(sub["id"], film_key)
    if sub["kind"] == "adult":
        item = _enrich_film_adult_item(sub, item)
        return _adult_sources(item, api_key, include_nzb)
    return _mainstream_sources(item, api_key, tmdb_key, include_nzb)
