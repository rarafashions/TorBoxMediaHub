"""Hybrid Real-Time Scraper Engine (Tier 1 HTTP/RSS + Tier 2 Playwright Chromium)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional

import smart_news_db as smart_db

PLAYWRIGHT_AVAILABLE = importlib.util.find_spec("playwright") is not None

_BLOCK_MARKERS = (
    "cf-turnstile",
    "verify you are human",
    "g-recaptcha",
    "hcaptcha",
    "attention required! | cloudflare",
    "access denied",
)

SOURCE_TARGET_URLS: Dict[str, str] = {
    "tmdb_curated": "https://www.themoviedb.org/movie/top-rated",
    "metacritic_movies": "https://www.metacritic.com/browse/movie/",
    "rotten_tomatoes": "https://editorial.rottentomatoes.com/guide/popular-movies/",
    "imdb_curated": "https://www.imdb.com/list/ls063596142/",
    "letterboxd": "https://letterboxd.com/films/popular/",
    "taste_io": "https://www.taste.io/",
    "trakt_trending": "https://trakt.tv/movies/trending",
    "avn_awards": "https://awards.avn.com/winners",
    "xbiz_awards": "https://www.xbiz.com/",
    "imdb_adult_lists": "https://www.imdb.com/list/ls4111506575/",
}


def get_scraper_capabilities() -> Dict[str, Any]:
    return {
        "playwright_available": PLAYWRIGHT_AVAILABLE,
        "tier1_http": True,
    }


def _is_blocked_html(html: str) -> bool:
    low = (html or "")[:12000].lower()
    return any(marker in low for marker in _BLOCK_MARKERS)


class _SimpleMediaHTMLParser(HTMLParser):
    """Extract JSON-LD blocks, headings/links, and poster image URLs from HTML."""

    def __init__(self) -> None:
        super().__init__()
        self.json_ld_blocks: List[str] = []
        self.candidates: List[Dict[str, str]] = []
        self.images: List[Dict[str, str]] = []
        self._in_ld = False
        self._ld_buf: List[str] = []
        self._in_title_tag = False
        self._title_buf: List[str] = []
        self._current_href = ""

    def handle_starttag(self, tag: str, attrs: List[tuple[str, Optional[str]]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        t = tag.lower()
        if t == "script" and "ld+json" in attr_map.get("type", "").lower():
            self._in_ld = True
            self._ld_buf = []
        elif t in ("h2", "h3", "h4"):
            self._in_title_tag = True
            self._title_buf = []
            self._current_href = ""
        elif t == "a" and any(x in attr_map.get("href", "") for x in ("/title/tt", "/movie/", "/film/")):
            self._in_title_tag = True
            self._title_buf = []
            self._current_href = attr_map.get("href", "")
        elif t == "img":
            src = attr_map.get("src") or attr_map.get("data-src") or ""
            alt = attr_map.get("alt") or ""
            if src.startswith("http") and alt:
                self.images.append({"src": src, "alt": alt.strip()})

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "script" and self._in_ld:
            self._in_ld = False
            raw = "".join(self._ld_buf).strip()
            if raw:
                self.json_ld_blocks.append(raw)
        elif t in ("h2", "h3", "h4", "a") and self._in_title_tag:
            self._in_title_tag = False
            text = re.sub(r"\s+", " ", "".join(self._title_buf)).strip()
            if 2 <= len(text) <= 120:
                self.candidates.append({"text": text, "href": self._current_href})

    def handle_data(self, data: str) -> None:
        if self._in_ld:
            self._ld_buf.append(data)
        elif self._in_title_tag:
            self._title_buf.append(data)


def _clean_title_and_year(raw: str) -> tuple[str, Optional[int]]:
    text = re.sub(r"^\d+[\.\)]\s*", "", str(raw or "").strip())
    year = None
    m = re.search(r"\((\d{4})\)\s*$", text)
    if m:
        y = int(m.group(1))
        if 1920 <= y <= 2030:
            year = y
            text = text[: m.start()].strip()
    return text, year


def extract_media_candidates_from_html(
    html: str,
    *,
    source_name: str,
    source_url: str,
    category: str,
    limit: int = 20,
) -> List[Dict[str, Any]]:
    """Parse JSON-LD ItemList / Movie entries and fallback DOM headings/images into normalized picks."""
    parser = _SimpleMediaHTMLParser()
    parser.feed(html or "")

    img_by_alt = {img["alt"].lower(): img["src"] for img in parser.images}
    items: List[Dict[str, Any]] = []
    seen: set[str] = set()

    def _add(title: str, year: Optional[int] = None, poster_url: str = "", score_label: str = "", item_url: str = "") -> None:
        clean = re.sub(r"\s+", " ", str(title or "")).strip()
        if not clean or len(clean) < 2 or clean.lower() in seen:
            return
        if any(bad in clean.lower() for bad in ("sign in", "log in", "cookie", "privacy", "menu", "subscribe")):
            return
        seen.add(clean.lower())
        if not poster_url:
            poster_url = img_by_alt.get(clean.lower(), "")
        items.append({
            "title": clean,
            "year": year,
            "poster_url": poster_url,
            "score_label": score_label or source_name,
            "source_name": source_name,
            "source_url": item_url or source_url,
            "category": category,
            "genres": [],
            "keywords": [],
        })

    for block in parser.json_ld_blocks:
        try:
            data = json.loads(block)
        except Exception:
            continue
        nodes = data if isinstance(data, list) else [data]
        for node in nodes:
            if not isinstance(node, dict):
                continue
            elems = node.get("itemListElement") or []
            if isinstance(elems, list) and elems:
                for el in elems:
                    target = el.get("item") if isinstance(el, dict) and isinstance(el.get("item"), dict) else el
                    if not isinstance(target, dict):
                        continue
                    title, yr = _clean_title_and_year(str(target.get("name") or ""))
                    img = target.get("image")
                    poster = img.get("url", "") if isinstance(img, dict) else (str(img) if isinstance(img, str) else "")
                    rating = (target.get("aggregateRating") or {}).get("ratingValue")
                    score = f"Score {rating}" if rating else source_name
                    _add(title, yr, poster, score, str(target.get("url") or ""))
                    if len(items) >= limit:
                        return items
            elif node.get("name"):
                title, yr = _clean_title_and_year(str(node.get("name")))
                _add(title, yr, str(node.get("image") or ""), source_name, str(node.get("url") or ""))
                if len(items) >= limit:
                    return items

    for cand in parser.candidates:
        title, yr = _clean_title_and_year(cand["text"])
        href = cand["href"]
        if href and href.startswith("/"):
            parsed = urllib.parse.urlsplit(source_url)
            href = f"{parsed.scheme}://{parsed.netloc}{href}"
        _add(title, yr, "", source_name, href or source_url)
        if len(items) >= limit:
            break

    return items


def scrape_http_url(
    url: str,
    *,
    source_name: str,
    category: str,
    timeout_s: float = 10.0,
    limit: int = 16,
) -> Dict[str, Any]:
    """Tier 1 fast HTTP scraper using urllib + HTMLParser."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            html = resp.read().decode("utf-8", errors="replace")
        if _is_blocked_html(html):
            return {"ok": False, "status": "blocked", "tier": "tier1_http", "items": [], "note": f"{source_name} gated behind anti-bot check."}
        items = extract_media_candidates_from_html(html, source_name=source_name, source_url=url, category=category, limit=limit)
        return {"ok": True, "status": "ok", "tier": "tier1_http", "items": items, "note": f"Scraped {len(items)} items via HTTP."}
    except Exception as exc:
        return {"ok": False, "status": "error", "tier": "tier1_http", "items": [], "note": str(exc)}


def scrape_with_playwright(
    url: str,
    *,
    source_name: str,
    category: str,
    timeout_ms: int = 15000,
    limit: int = 16,
) -> Dict[str, Any]:
    """Tier 2 headless Chromium scraper via Playwright (if installed)."""
    if not PLAYWRIGHT_AVAILABLE:
        return {
            "ok": False,
            "status": "playwright_unavailable",
            "tier": "tier2_playwright",
            "items": [],
            "note": "Playwright package is not installed.",
        }
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"
                )
                page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                page.wait_for_timeout(1200)
                html = page.content()
            finally:
                browser.close()
        if _is_blocked_html(html):
            return {"ok": False, "status": "blocked", "tier": "tier2_playwright", "items": [], "note": f"{source_name} gated behind anti-bot check."}
        items = extract_media_candidates_from_html(html, source_name=source_name, source_url=url, category=category, limit=limit)
        return {"ok": True, "status": "ok", "tier": "tier2_playwright", "items": items, "note": f"Scraped {len(items)} items via Playwright."}
    except Exception as exc:
        return {"ok": False, "status": "error", "tier": "tier2_playwright", "items": [], "note": str(exc)}


def scrape_source_live(
    url: str,
    *,
    source_name: str,
    category: str,
    use_playwright: bool = True,
    force: bool = False,
    limit: int = 16,
) -> Dict[str, Any]:
    """Scrape a curated source with smart_scrape_cache TTL and automatic Tier 2 -> Tier 1 fallback."""
    cache_key = "scrape:" + hashlib.sha1(f"{category}|{url}|{use_playwright}".encode("utf-8")).hexdigest()[:16]
    if not force:
        cached = smart_db.get_scrape_cache(cache_key)
        if cached and isinstance(cached.get("payload"), dict):
            payload = cached["payload"]
            return {**payload, "cached": True}

    result: Dict[str, Any]
    if use_playwright and PLAYWRIGHT_AVAILABLE:
        result = scrape_with_playwright(url, source_name=source_name, category=category, limit=limit)
        if not result.get("items") and result.get("status") != "blocked":
            http_res = scrape_http_url(url, source_name=source_name, category=category, limit=limit)
            if http_res.get("items"):
                result = http_res
    else:
        result = scrape_http_url(url, source_name=source_name, category=category, limit=limit)

    if result.get("items"):
        smart_db.set_scrape_cache(
            cache_key,
            category,
            source_name,
            result,
            scraper_tier=str(result.get("tier") or "tier1_http"),
            status=str(result.get("status") or "ok"),
            ttl_minutes=180,
        )
    return {**result, "cached": False}
