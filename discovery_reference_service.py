"""Bounded Discovery catalogue from public reference pages; no TMDb API."""
from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, List
from urllib.parse import quote_plus, urljoin, urlsplit

from bs4 import BeautifulSoup
import movie_feeds
import news_scraper_engine as scraper

_GUIDES = {
    "general_movie": {"popular": "https://editorial.rottentomatoes.com/guide/popular-movies/",
                      "top_rated": "https://editorial.rottentomatoes.com/guide/best-movies-of-all-time/"},
    "tv_show": {"popular": "https://editorial.rottentomatoes.com/guide/popular-tv-shows/",
                "top_rated": "https://editorial.rottentomatoes.com/guide/best-tv-shows-of-all-time/"},
}
_RT_SEARCH = "https://www.rottentomatoes.com/search?search="
_NETFLIX_COUNTRIES = {"US": "united-states", "ID": "indonesia"}


def prime_top10(region: str) -> Dict[str, Any]:
    """Read a chart only when the public page identifies its country and rail."""
    if str(region or '').upper() != 'US':
        return {'ok': False, 'items': [], 'status': 'region_unsupported'}
    url = 'https://www.primevideo.com/collection/SVODTop10/ref=atv_nb_lcl_en_US'
    try:
        response = movie_feeds.meta_eng.HTTP_SESSION.get(url, headers=movie_feeds.REQUEST_HEADERS, timeout=12, allow_redirects=False)
    except Exception:
        return {'ok': False, 'items': [], 'status': 'unavailable'}
    if response.status_code != 200:
        status = 'rate_limited' if response.status_code == 429 else 'blocked' if response.status_code in (401, 403) else 'unavailable'
        return {'ok': False, 'items': [], 'status': status}
    if scraper._is_blocked_html(response.text):
        return {'ok': False, 'items': [], 'status': 'blocked'}
    soup = BeautifulSoup(response.text, 'html.parser')
    heading = soup.find(re.compile('^h[1-6]$'), string=re.compile(r'Top\s*10\s+in\s+(?:the\s+)?(?:US|United States)\b', re.I))
    if not heading:
        return {'ok': False, 'items': [], 'status': 'region_unverified'}
    container = heading.parent
    links = []
    for _ in range(4):
        if container is None or container.name in ('body', 'html'):
            break
        links = container.select('a[href*="/detail/"]')
        if links:
            break
        container = container.parent
    else:
        links = []
    items = []
    for link in (links if container is not None and container.name not in ('body', 'html') else []):
        title = (link.get('aria-label') or link.get_text(' ', strip=True)).strip()
        target = urljoin(url, link.get('href') or '')
        if not title or urlsplit(target).hostname != 'www.primevideo.com':
            continue
        if any(item['title'].casefold() == title.casefold() for item in items):
            continue
        identity = hashlib.sha256(target.encode('utf-8')).hexdigest()[:20]
        items.append({'id': f'prime:{identity}', 'title': title, 'category': 'mixed',
                      'media_type': 'unknown', 'source_name': 'Prime Video Top 10', 'source_url': target,
                      'search_query': title})
        if len(items) == 10:
            break
    return {'ok': bool(items), 'items': items, 'status': 'ok' if items else 'no_chart_data'}


def _render_netflix_chart(url: str) -> str:
    """Fallback for JavaScript-rendered public charts; keep requests on Netflix hosts."""
    if not scraper.PLAYWRIGHT_AVAILABLE:
        return ""
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(service_workers="block")

                def restrict(route):
                    parts = urlsplit(route.request.url)
                    host = (parts.hostname or "").lower()
                    if parts.scheme == "https" and (host == "netflix.com" or host.endswith(".netflix.com") or host.endswith(".nflximg.net")):
                        route.continue_()
                    else:
                        route.abort()

                page.route("**/*", restrict)
                page.goto(url, wait_until="domcontentloaded", timeout=15000)
                return page.content()
            finally:
                browser.close()
    except Exception:
        return ""


def netflix_top10(region: str) -> Dict[str, Any]:
    """Read Netflix's public country chart without guessing for other regions."""
    slug = _NETFLIX_COUNTRIES.get(str(region or "").upper())
    if not slug:
        return {"ok": False, "items": [], "status": "region_unsupported"}
    url = f"https://www.netflix.com/tudum/top10/{slug}"
    try:
        response = movie_feeds.meta_eng.HTTP_SESSION.get(url, headers=movie_feeds.REQUEST_HEADERS,
                                                        timeout=12, allow_redirects=False)
    except Exception:
        return {"ok": False, "items": [], "status": "unavailable"}
    if response.status_code != 200:
        status = "rate_limited" if response.status_code == 429 else "blocked" if response.status_code in (401, 403) else "unavailable"
        return {"ok": False, "items": [], "status": status}
    if scraper._is_blocked_html(response.text):
        return {"ok": False, "items": [], "status": "blocked"}
    soup = BeautifulSoup(response.text, "html.parser")
    expected_country = {"US": "united states", "ID": "indonesia"}[str(region).upper()]
    if not soup.title or expected_country not in soup.title.get_text(" ", strip=True).casefold():
        return {"ok": False, "items": [], "status": "region_unverified"}
    if not soup.select('td[data-uia="top10-table-row-title"]'):
        rendered = _render_netflix_chart(url)
        if rendered and not scraper._is_blocked_html(rendered):
            soup = BeautifulSoup(rendered, "html.parser")
            if not soup.title or expected_country not in soup.title.get_text(" ", strip=True).casefold():
                return {"ok": False, "items": [], "status": "region_unverified"}
    items = []
    for cell in soup.select('td[data-uia="top10-table-row-title"]')[:10]:
        label = cell.find(["button", "a"])
        title = label.get_text(" ", strip=True) if label else ""
        if not title:
            continue
        img = cell.find("img")
        poster = str(img.get("src") or "") if img else ""
        poster_parts = urlsplit(poster)
        if poster_parts.scheme != "https" or not (poster_parts.hostname or "").endswith(".nflximg.net"):
            poster = ""
        identity = hashlib.sha256(f"netflix|{region}|{title.casefold()}".encode("utf-8")).hexdigest()[:20]
        items.append({"id": f"netflix:{identity}", "title": title, "year": None, "rating": 0,
                      "poster_url": poster, "category": "general_movie", "media_type": "movie",
                      "source_name": "Netflix Top 10", "source_url": url, "search_query": title})
    return {"ok": bool(items), "items": items, "status": "ok" if items else "no_chart_data"}


def _safe_rt_detail(value: Any, category: str) -> str:
    url = urljoin("https://www.rottentomatoes.com/", str(value or ""))
    parsed = urlsplit(url)
    expected = "/tv/" if category == "tv_show" else "/m/"
    if parsed.hostname == "editorial.rottentomatoes.com" and parsed.path.startswith(expected):
        url = "https://www.rottentomatoes.com" + parsed.path
        parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in {"rottentomatoes.com", "www.rottentomatoes.com"}:
        return ""
    if not parsed.path.startswith(expected) or parsed.username or parsed.password:
        return ""
    return url


def _normalize(row: Dict[str, Any], category: str) -> Dict[str, Any]:
    title = str(row.get("title") or "").strip()
    detail = _safe_rt_detail(row.get("rt_url") or row.get("source_url"), category)
    if not title or not detail:
        return {}
    identity = hashlib.sha256(f"{category}|{detail}".encode("utf-8")).hexdigest()[:20]
    return {"id": f"rt:{identity}", "tmdb_id": None, "anilist_id": None,
            "title": title, "year": row.get("year") or None,
            "rating": 0.0, "poster_url": str(row.get("poster_url") or ""),
            "overview": str(row.get("overview") or "")[:240], "category": category,
            "search_query": title, "source_name": "Rotten Tomatoes", "source_url": detail}


def search_catalog(category: str, query: str = "", *, feed: str = "trending", limit: int = 100) -> Dict[str, Any]:
    """Use fixed reference hosts; surface blocked, empty and partial results."""
    if category not in _GUIDES:
        return {"ok": False, "items": [], "status": "unsupported"}
    query = " ".join(str(query or "").split())[:150]
    if query:
        rows, status = movie_feeds._search_rt(query)
        if rows:
            items = [_normalize(row, category) for row in rows if isinstance(row, dict)]
            items = [item for item in items if item]
            terms = [word for word in re.findall(r"[\w]+", query.casefold()) if len(word) >= 2]
            items = [item for item in items if all(term in item["title"].casefold() for term in terms)]
            if items:
                return {"ok": True, "items": items[:limit], "status": "ok", "tier": "http"}
        if status in ("http_401", "http_403", "http_429"):
            return {"ok": False, "items": [], "status": "rate_limited" if status == "http_429" else "blocked"}
        # The search URL has a fixed host and only the encoded search parameter varies.
        url = _RT_SEARCH + quote_plus(query)
    else:
        url = _GUIDES[category]["top_rated" if feed == "top_rated" else "popular"]
        status = "no_results"
    response = scraper.scrape_http_url(url, source_name="Rotten Tomatoes", category=category, limit=limit)
    if not response.get("items") and response.get("status") not in ("blocked", "rate_limited") and scraper.PLAYWRIGHT_AVAILABLE:
        response = scraper.scrape_with_playwright(url, source_name="Rotten Tomatoes", category=category, limit=limit)
    items: List[Dict[str, Any]] = []
    terms = [word for word in re.findall(r"[\w]+", query.casefold()) if len(word) >= 2]
    for row in response.get("items") or []:
        if not isinstance(row, dict):
            continue
        item = _normalize(row, category)
        if not item:
            continue
        if terms and not all(term in item["title"].casefold() for term in terms):
            continue
        if not any(old["id"] == item["id"] for old in items):
            items.append(item)
    return {"ok": bool(response.get("ok")), "items": items[:limit],
            "status": response.get("status") or status, "tier": response.get("tier") or "http"}
