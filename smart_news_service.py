"""Smart App News & Reference Curation Service (General Movies + Adults Movies)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Any, Dict, List, Optional

import database_manager as db
import metadata_engine as meta_eng
import news_scraper_engine as scraper_eng
import reference_catalog_service as ref_cat
import smart_news_db as smart_db
from task_state import TASK_MGR, TaskCancelled

logger = logging.getLogger("app")

_SEED_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "smart_news_seed.json")
NEWS_REFRESH_STALE_SECONDS = 6 * 3600


def _safe_source_url(value: Any) -> str:
    """Return a link only when it is a plain http(s) URL without credentials."""
    raw = str(value or "")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        return ""
    text = raw.strip()
    if not text:
        return ""
    try:
        parsed = urllib.parse.urlsplit(text)
    except ValueError:
        return ""
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        return ""
    if parsed.username or parsed.password or "@" in parsed.netloc:
        return ""
    return text

GENERAL_SOURCES: List[Dict[str, Any]] = [
    {
        "source_key": "tmdb_curated",
        "name": "TMDB",
        "category": "general",
        "base_url": "https://www.themoviedb.org/movie/top-rated",
        "source_type": "database",
        "description": "Top rated, trending weekly, and community-verified movie metadata.",
    },
    {
        "source_key": "metacritic_movies",
        "name": "Metacritic",
        "category": "general",
        "base_url": "https://www.metacritic.com/",
        "source_type": "critics",
        "description": "Weighted critic Metascore consensus and Must-See editorial picks.",
    },
    {
        "source_key": "rotten_tomatoes",
        "name": "Rotten Tomatoes",
        "category": "general",
        "base_url": "https://editorial.rottentomatoes.com/guide/popular-movies/",
        "source_type": "editorial",
        "description": "30 Most Popular Movies, Certified Fresh guides, and Trophy Talk awards coverage.",
    },
    {
        "source_key": "imdb_curated",
        "name": "IMDb Lists",
        "category": "general",
        "base_url": "https://www.imdb.com/list/ls063596142/",
        "source_type": "list",
        "description": "Community and editorial movie recommendation lists and Top 250 rankings.",
    },
    {
        "source_key": "letterboxd",
        "name": "Letterboxd",
        "category": "general",
        "base_url": "https://letterboxd.com/films/popular/",
        "source_type": "community",
        "description": "Cinephile lists, festival buzz, and hidden gem film diaries.",
    },
    {
        "source_key": "taste_io",
        "name": "Taste.io",
        "category": "general",
        "base_url": "https://www.taste.io/",
        "source_type": "recommendation",
        "description": "Taste-matched recommendations built around mood, tone, and viewer profiles.",
    },
    {
        "source_key": "trakt_trending",
        "name": "Trakt",
        "category": "general",
        "base_url": "https://trakt.tv/movies/trending",
        "source_type": "tracking",
        "description": "Real-time community scrobble trends, anticipated releases, and watchlists.",
    },
]

ADULT_SOURCES: List[Dict[str, Any]] = [
    {
        "source_key": "avn_news",
        "name": "AVN News",
        "category": "adult",
        "base_url": "https://avn.com/feed/articles.rss",
        "source_type": "editorial",
        "description": "AVN editorial reporting on adult video releases, performers, studios, and industry developments.",
    },
    {
        "source_key": "xbiz_movies_stars",
        "name": "XBIZ Movies & Stars",
        "category": "adult",
        "base_url": "https://www.xbiz.com/rss/news/movies-stars.xml",
        "source_type": "editorial",
        "description": "XBIZ Movies & Stars news and feature reporting on adult video releases and performers.",
    },
    {
        "source_key": "xbiz_european_market",
        "name": "XBIZ European Market",
        "category": "adult",
        "base_url": "https://www.xbiz.com/rss/news/europe.xml",
        "source_type": "editorial",
        "description": "XBIZ European Market reporting, kept separate from JAV/FANZA and U.S. studio coverage.",
    },
    {
        "source_key": "avn_awards",
        "name": "AVN Awards",
        "category": "adult",
        "base_url": "https://awards.avn.com/winners",
        "source_type": "awards",
        "description": "Official AVN Awards winners, nominees, and adult cinema industry news.",
    },
    {
        "source_key": "xbiz_awards",
        "name": "XBIZ Awards",
        "category": "adult",
        "base_url": "https://www.xbiz.com/",
        "source_type": "awards",
        "description": "XBIZ creative & production awards, studio spotlights, and industry news.",
    },
    {
        "source_key": "imdb_adult_lists",
        "name": "IMDb 18+ Lists",
        "category": "adult",
        "base_url": "https://www.imdb.com/list/ls4111506575/",
        "source_type": "list",
        "description": "Curated Sex & Nudity Movies 2026, Erotic Romance 18+, and Top Performer lists.",
    },
    {
        "source_key": "netflix_tudum_sexy",
        "name": "Netflix Tudum",
        "category": "adult",
        "base_url": "https://www.netflix.com/tudum/articles/sexy-movies-series",
        "source_type": "editorial",
        "description": "Mainstream steamy cinema, romantic thrillers, and editorial watch guides.",
    },
    {
        "source_key": "iafd_db",
        "name": "IAFD",
        "category": "adult",
        "base_url": "https://www.iafd.com/",
        "source_type": "database",
        "description": "Internet Adult Film Database for performer credits, studios, and release history.",
    },
    {
        "source_key": "adult_dvd_empire",
        "name": "Adult DVD Empire",
        "category": "adult",
        "base_url": "https://www.adultdvdempire.com/",
        "source_type": "editorial",
        "description": "Feature reviews, studio releases, and viewer-rated adult collections.",
    },
]

SEED_ARTICLES: List[Dict[str, Any]] = [
    {
        "article_key": "gen_popular_30_rt",
        "category": "general",
        "article_type": "hot_news",
        "title": "30 Most Popular Movies Streaming & In Theaters Right Now",
        "subtitle": "Editorial consensus from Rotten Tomatoes & Metacritic",
        "summary": "A cross-platform snapshot of the titles dominating viewer watchlists, pairing Tomatometer freshness with Metacritic Must-See critic scores.",
        "body_text": "Combines high-velocity streaming hits with critically acclaimed theater releases. Use the curated picks below to check which titles are already in your Library or launch a Discovery search.",
        "source_name": "Rotten Tomatoes · Metacritic",
        "source_url": "https://editorial.rottentomatoes.com/guide/popular-movies/",
        "badge_label": "Hot News",
        "published_at": "2026-12-25",
        "featured": 1,
        "tags": ["popular", "streaming", "critics", "tomatometer"],
    },
    {
        "article_key": "gen_tmdb_top_rated",
        "category": "general",
        "article_type": "awards",
        "title": "All-Time Top Rated & Awards Season Essentials",
        "subtitle": "TMDB Top Rated + IMDb Must-Watch Recommendations",
        "summary": "Timeless cinema and recent Oscar/festival winners ranked by audience longevity and critical acclaim.",
        "body_text": "Curated from TMDB Top Rated and IMDb recommendation lists (ls063596142) to surface films with enduring rewatch value.",
        "source_name": "TMDB · IMDb",
        "source_url": "https://www.themoviedb.org/movie/top-rated",
        "badge_label": "Awards & Top Rated",
        "published_at": "2026-12-24",
        "featured": 0,
        "tags": ["top-rated", "oscars", "classics", "imdb"],
    },
    {
        "article_key": "gen_taste_mood_picks",
        "category": "general",
        "article_type": "recommendation",
        "title": "Smart Taste Picks: Mind-Bending Sci-Fi & Neo-Noir Thrillers",
        "subtitle": "Inspired by Taste.io & Letterboxd community curation",
        "summary": "High-tension mysteries, nonlinear sci-fi, and atmospheric thrillers frequently searched by viewers looking for a plot twist.",
        "body_text": "Built around real viewer search intents—plot twists, rain-soaked neo-noir, and taut psychological suspense.",
        "source_name": "Taste.io · Letterboxd",
        "source_url": "https://www.taste.io/",
        "badge_label": "Smart Picks",
        "published_at": "2026-12-23",
        "featured": 0,
        "tags": ["sci-fi", "thriller", "plot-twist", "letterboxd"],
    },
    {
        "article_key": "adult_avn_awards_spotlight",
        "category": "adult",
        "article_type": "awards",
        "title": "AVN Awards Winners & Nominees Spotlight",
        "subtitle": "Feature productions, Best Director, and Performer of the Year highlights",
        "summary": "Coverage of the top-honored feature films, high-budget parodies, and standout studio productions from AVN Winners & Nominees.",
        "body_text": "Tracks flagship feature winners and nominees recognized for cinematography, screenplay, and performance—ideal for Smart Finding in DrunkenSlug and Roxxy.",
        "source_name": "AVN Awards · XBIZ",
        "source_url": "https://awards.avn.com/winners",
        "badge_label": "AVN Awards",
        "published_at": "2026-12-25",
        "featured": 1,
        "tags": ["avn", "xbiz", "awards", "winners", "nominees"],
    },
    {
        "article_key": "adult_erotic_cinema_2026",
        "category": "adult",
        "article_type": "recommendation",
        "title": "Sex & Nudity Movies 2026: Erotic Romance & Steamy Thrillers",
        "subtitle": "Curated from IMDb 18+ Lists & Netflix Tudum",
        "summary": "Mainstream and crossover erotic dramas, European romance cinema, and critically noted 18+ series.",
        "body_text": "Blends IMDb's Adult Erotic Romance 18+ (ls081690192) and Sex & Nudity 2026 (ls4111506575) lists with editorial picks.",
        "source_name": "IMDb 18+ · Netflix Tudum",
        "source_url": "https://www.imdb.com/list/ls4111506575/",
        "badge_label": "18+ Editorial",
        "published_at": "2026-12-24",
        "featured": 0,
        "tags": ["erotic", "romance", "18+", "crossover"],
    },
    {
        "article_key": "adult_performers_studios_news",
        "category": "adult",
        "article_type": "hot_news",
        "title": "Top Performers & European Studio Releases Watchlist",
        "subtitle": "IAFD, IMDb Star Rankings, and Adult DVD Empire features",
        "summary": "Trending performers, multi-part European studio packs, and boutique narrative productions drawing viewer interest.",
        "body_text": "Highlights high-demand performer searches and multi-part studio series so you can jump straight to Discovery or subtitle lookup.",
        "source_name": "IAFD · IMDb · ADE",
        "source_url": "https://www.imdb.com/list/ls089197632/",
        "badge_label": "Hot News",
        "published_at": "2026-12-22",
        "featured": 0,
        "tags": ["performers", "czech", "studio", "iafd"],
    },
]

SEED_PICKS: List[Dict[str, Any]] = [
    {"pick_key": "gen_dune_part_two", "category": "general", "article_key": "gen_popular_30_rt", "title": "Dune: Part Two", "year": 2024, "score_label": "92% Tomatometer · 79 Metascore", "award_status": "Oscar Nominee", "genres": ["Sci-Fi", "Adventure"], "keywords": ["epic sci-fi", "imax"], "source_name": "Rotten Tomatoes", "source_url": "https://www.rottentomatoes.com/", "rank_order": 1},
    {"pick_key": "gen_parasite", "category": "general", "article_key": "gen_tmdb_top_rated", "title": "Parasite", "year": 2019, "score_label": "99% Tomatometer · 96 Metascore", "award_status": "Best Picture Winner", "genres": ["Thriller", "Drama"], "keywords": ["korean thriller", "plot twist"], "source_name": "Metacritic", "source_url": "https://www.metacritic.com/", "rank_order": 2},
    {"pick_key": "gen_interstellar", "category": "general", "article_key": "gen_taste_mood_picks", "title": "Interstellar", "year": 2014, "score_label": "8.7 IMDb · 8.4 TMDB", "award_status": "Oscar Winner (VFX)", "genres": ["Sci-Fi", "Drama"], "keywords": ["mind-bending sci-fi", "space"], "source_name": "TMDB", "source_url": "https://www.themoviedb.org/movie/top-rated", "rank_order": 3},
    {"pick_key": "gen_oppenheimer", "category": "general", "article_key": "gen_tmdb_top_rated", "title": "Oppenheimer", "year": 2023, "score_label": "93% Tomatometer · 90 Metascore", "award_status": "Best Picture Winner", "genres": ["Biography", "Drama"], "keywords": ["oscar winner", "historical"], "source_name": "Metacritic", "source_url": "https://www.metacritic.com/", "rank_order": 4},
    {"pick_key": "gen_prisoners", "category": "general", "article_key": "gen_taste_mood_picks", "title": "Prisoners", "year": 2013, "score_label": "8.2 IMDb · 81% Tomatometer", "award_status": "Cinephile Favorite", "genres": ["Thriller", "Crime"], "keywords": ["neo-noir", "dark mystery"], "source_name": "Taste.io", "source_url": "https://www.taste.io/", "rank_order": 5},
    {"pick_key": "gen_the_substance", "category": "general", "article_key": "gen_popular_30_rt", "title": "The Substance", "year": 2024, "score_label": "89% Tomatometer · 78 Metascore", "award_status": "Cannes Best Screenplay", "genres": ["Horror", "Sci-Fi"], "keywords": ["festival buzz", "body horror"], "source_name": "Letterboxd", "source_url": "https://letterboxd.com/", "rank_order": 6},
    {"pick_key": "adult_avn_feature_showcase", "category": "adult", "article_key": "adult_avn_awards_spotlight", "title": "AVN Best Feature Showcase", "year": 2025, "score_label": "AVN Winner", "award_status": "AVN Best Feature", "genres": ["Feature", "Narrative"], "keywords": ["avn winner", "feature"], "source_name": "AVN Awards", "source_url": "https://awards.avn.com/winners", "rank_order": 1},
    {"pick_key": "adult_babygirl", "category": "adult", "article_key": "adult_erotic_cinema_2026", "title": "Babygirl", "year": 2024, "score_label": "76% Tomatometer · 79 Metascore", "award_status": "Venice Best Actress", "genres": ["Erotic Thriller", "Drama"], "keywords": ["erotic thriller", "18+"], "source_name": "IMDb 18+", "source_url": "https://www.imdb.com/list/ls4111506575/", "rank_order": 2},
    {"pick_key": "adult_anora", "category": "adult", "article_key": "adult_erotic_cinema_2026", "title": "Anora", "year": 2024, "score_label": "93% Tomatometer · 91 Metascore", "award_status": "Palme d'Or & Oscar Winner", "genres": ["Drama", "Romance"], "keywords": ["sex & nudity", "award winner"], "source_name": "IMDb 18+", "source_url": "https://www.imdb.com/list/ls081690192/", "rank_order": 3},
    {"pick_key": "adult_czech_harem", "category": "adult", "article_key": "adult_performers_studios_news", "title": "Czech Harem", "year": 2024, "score_label": "European Studio Series", "award_status": "Trending Pack", "genres": ["European", "Series"], "keywords": ["czech", "multi-part"], "source_name": "IAFD", "source_url": "https://www.iafd.com/", "rank_order": 4},
]

SEED_KEYWORDS: List[Dict[str, Any]] = [
    {"keyword_key": "kw_gen_mind_bending", "category": "general", "intent_group": "mood", "label": "Mind-bending sci-fi", "search_query": "sci-fi mystery", "popularity_score": 96, "source_hint": "Taste.io"},
    {"keyword_key": "kw_gen_plot_twist", "category": "general", "intent_group": "mood", "label": "Best plot twist ending", "search_query": "thriller twist", "popularity_score": 93, "source_hint": "IMDb Lists"},
    {"keyword_key": "kw_gen_oscar_winners", "category": "general", "intent_group": "awards", "label": "Oscar Best Picture winners", "search_query": "oscar", "popularity_score": 91, "source_hint": "Metacritic"},
    {"keyword_key": "kw_gen_korean_revenge", "category": "general", "intent_group": "genre", "label": "Korean revenge thriller", "search_query": "korean thriller", "popularity_score": 89, "source_hint": "Letterboxd"},
    {"keyword_key": "kw_gen_rainy_day", "category": "general", "intent_group": "mood", "label": "Cozy rainy day movie", "search_query": "feel good drama", "popularity_score": 84, "source_hint": "Taste.io"},
    {"keyword_key": "kw_gen_top_rated_2025", "category": "general", "intent_group": "trending", "label": "30 most popular movies", "search_query": "popular 2025", "popularity_score": 88, "source_hint": "Rotten Tomatoes"},
    {"keyword_key": "kw_adult_avn_winners", "category": "adult", "intent_group": "awards", "label": "AVN Award winners", "search_query": "AVN", "popularity_score": 95, "source_hint": "AVN Awards"},
    {"keyword_key": "kw_adult_erotic_romance", "category": "adult", "intent_group": "mood", "label": "Adult erotic romance 18+", "search_query": "erotic romance", "popularity_score": 92, "source_hint": "IMDb 18+"},
    {"keyword_key": "kw_adult_czech_series", "category": "adult", "intent_group": "trending", "label": "Czech studio series", "search_query": "Czech", "popularity_score": 90, "source_hint": "IAFD"},
    {"keyword_key": "kw_adult_xbiz_feature", "category": "adult", "intent_group": "awards", "label": "XBIZ feature of the year", "search_query": "XBIZ", "popularity_score": 86, "source_hint": "XBIZ"},
    {"keyword_key": "kw_adult_steamy_thriller", "category": "adult", "intent_group": "genre", "label": "Steamy thriller 18+", "search_query": "steamy thriller", "popularity_score": 84, "source_hint": "Netflix Tudum"},
]


def load_seed_data() -> Dict[str, Any]:
    """Load the versioned editorial seed, falling back to the bundled constants."""
    try:
        with open(_SEED_PATH, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        if isinstance(payload, dict) and isinstance(payload.get("articles"), list):
            return {
                "seed_version": int(payload.get("seed_version") or 1),
                "articles": payload.get("articles") or [],
                "picks": payload.get("picks") or [],
                "keywords": payload.get("keywords") or [],
            }
    except Exception:
        logger.warning("Editorial seed file unavailable; using bundled seed constants.")
    return {
        "seed_version": 1,
        "articles": SEED_ARTICLES,
        "picks": SEED_PICKS,
        "keywords": SEED_KEYWORDS,
    }


def ensure_seeded() -> None:
    """Populate/upgrade smart_app.db with baseline sources, articles, picks, and keywords."""
    smart_db.init_smart_db()
    seed = load_seed_data()
    version = int(seed.get("seed_version") or 1)
    with smart_db.get_connection() as conn:
        count = conn.execute("SELECT COUNT(*) FROM smart_news_articles").fetchone()[0]
        row = conn.execute("SELECT value FROM smart_meta WHERE key = 'seed_version'").fetchone()
        try:
            seeded_version = int(row["value"]) if row else 0
        except (TypeError, ValueError):
            seeded_version = 0
        if count > 0 and seeded_version >= version:
            return
        for src in GENERAL_SOURCES + ADULT_SOURCES:
            smart_db.upsert_source(src, conn=conn)
        article_ids: Dict[str, int] = {}
        for art in seed["articles"]:
            article_ids[art["article_key"]] = smart_db.upsert_article(art, conn=conn)
        for pick in seed["picks"]:
            row_data = dict(pick)
            article_key = row_data.pop("article_key", "")
            if article_key and article_ids.get(article_key):
                row_data["article_id"] = article_ids[article_key]
            smart_db.upsert_pick(row_data, conn=conn)
        for kw in seed["keywords"]:
            smart_db.upsert_keyword(kw, conn=conn)
        smart_db._meta_set(conn, "seed_version", str(version))
        conn.commit()


def _attach_library_matches(picks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Mark curated picks that match Library items and backfill missing poster URLs from local caches."""
    if not picks:
        return picks
    title_map: Dict[str, Dict[str, Any]] = {}
    curated_posters: Dict[str, str] = {}
    jav_code_re = re.compile(r"\b([A-Z]{2,6}-\d{2,5})\b")
    try:
        with db.get_connection() as conn:
            for row in conn.execute(
                "SELECT id, normalized_title, title, series_title, poster_url, local_poster_path FROM media_items"
            ).fetchall():
                info = {
                    "id": int(row["id"]),
                    "poster": f"/api/media/{int(row['id'])}/poster"
                    if row["local_poster_path"]
                    else (row["poster_url"] or ""),
                }
                for key in (row["normalized_title"], row["title"], row["series_title"]):
                    norm = str(key or "").strip().lower()
                    if norm and norm not in title_map:
                        title_map[norm] = info
            for row in conn.execute(
                "SELECT title, poster_url FROM curated_films WHERE poster_url IS NOT NULL AND TRIM(poster_url) <> ''"
            ).fetchall():
                norm = str(row["title"] or "").strip().lower()
                if norm and norm not in curated_posters:
                    curated_posters[norm] = str(row["poster_url"])
            try:
                for row in conn.execute(
                    "SELECT code_id, title, poster_url FROM jav_local_catalog WHERE poster_url IS NOT NULL AND TRIM(poster_url) <> ''"
                ).fetchall():
                    purl = str(row["poster_url"] or "").strip()
                    for key in (row["code_id"], row["title"]):
                        norm = str(key or "").strip().lower()
                        if norm and norm not in curated_posters:
                            curated_posters[norm] = purl
            except Exception:
                pass
    except Exception:
        return picks

    try:
        with smart_db.get_connection() as sconn:
            for row in sconn.execute(
                "SELECT title, poster_url FROM smart_curated_picks WHERE poster_url IS NOT NULL AND TRIM(poster_url) <> ''"
            ).fetchall():
                raw_title = str(row["title"] or "").strip()
                purl = str(row["poster_url"] or "").strip()
                norm = raw_title.lower()
                if norm and norm not in curated_posters:
                    curated_posters[norm] = purl
                code_m = jav_code_re.search(raw_title.upper())
                if code_m:
                    code_norm = code_m.group(1).lower()
                    if code_norm not in curated_posters:
                        curated_posters[code_norm] = purl
    except Exception:
        pass

    for pick in picks:
        raw_title = str(pick.get("title") or "").strip()
        norm = raw_title.lower()
        info = title_map.get(norm)
        pick["in_library"] = info is not None
        pick["media_id"] = info["id"] if info else None
        if not pick.get("poster_url"):
            code_m = jav_code_re.search(raw_title.upper())
            code_norm = code_m.group(1).lower() if code_m else ""
            pick["poster_url"] = (
                (info["poster"] if info else "")
                or curated_posters.get(norm, "")
                or (curated_posters.get(code_norm, "") if code_norm else "")
            )
    return picks


def _clean_html_snippet(raw: str, limit: int = 240) -> str:
    text = re.sub(r"<[^>]+>", " ", str(raw or ""))
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        return text[: limit - 1].rstrip() + "…"
    return text


def _extract_rss_image(item: ET.Element, raw_desc: str = "") -> str:
    """Extract an image URL from RSS media:content, media:thumbnail, enclosure, or inline <img>."""
    for child in item.iter():
        tag_low = str(child.tag or "").lower()
        if tag_low.endswith("content") or tag_low.endswith("thumbnail"):
            url = _safe_source_url(child.attrib.get("url"))
            if url:
                return url
        if tag_low.endswith("enclosure"):
            mime = str(child.attrib.get("type") or "").lower()
            if not mime or mime.startswith("image/"):
                url = _safe_source_url(child.attrib.get("url"))
                if url:
                    return url
    img_m = re.search(r'<img[^>]+src=["\'](https?://[^"\']+)["\']', str(raw_desc or ""), re.IGNORECASE)
    if img_m:
        return _safe_source_url(img_m.group(1))
    return ""


def _rss_child_text(item: ET.Element, names: tuple[str, ...]) -> str:
    for child in item:
        local_name = str(child.tag or "").rsplit("}", 1)[-1].split(":")[-1].lower()
        if local_name not in names:
            continue
        value = "".join(child.itertext()).strip()
        if value:
            return value
        if local_name == "link":
            href = _safe_source_url(child.attrib.get("href"))
            if href:
                return href
    return ""


def _rss_entry_link_and_guid(item: ET.Element) -> tuple[str, str]:
    """Read a usable article link and publisher ID from RSS or Atom entries."""
    link_candidates: List[tuple[int, str]] = []
    guid = ""
    for child in item:
        local_name = str(child.tag or "").rsplit("}", 1)[-1].split(":")[-1].lower()
        if local_name == "link":
            href = _safe_source_url(child.attrib.get("href"))
            text_link = _safe_source_url("".join(child.itertext()).strip())
            candidate = href or text_link
            if candidate:
                rel = str(child.attrib.get("rel") or "alternate").strip().lower()
                if rel in ("", "alternate"):
                    link_candidates.append((0 if rel == "alternate" else 1, candidate))
        elif local_name in ("guid", "id") and not guid:
            guid = "".join(child.itertext()).strip()
    link_candidates.sort(key=lambda pair: pair[0])
    return (link_candidates[0][1] if link_candidates else "", guid)


def _rss_entries(root: ET.Element) -> List[ET.Element]:
    items = [node for node in root.iter() if str(node.tag or "").rsplit("}", 1)[-1].lower() == "item"]
    if items:
        return items
    return [node for node in root.iter() if str(node.tag or "").rsplit("}", 1)[-1].lower() == "entry"]


def _canonical_article_url(value: str) -> str:
    safe = _safe_source_url(value)
    if not safe:
        return ""
    parsed = urllib.parse.urlsplit(safe)
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    try:
        port = parsed.port
    except ValueError:
        return ""
    if port and not ((parsed.scheme.lower() == "http" and port == 80) or (parsed.scheme.lower() == "https" and port == 443)):
        host = f"{host}:{port}"
    query = [
        (key, val)
        for key, val in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        if not key.lower().startswith("utm_")
        and key.lower() not in {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "ref_src", "igshid"}
    ]
    path = parsed.path or "/"
    if path != "/":
        path = path.rstrip("/")
    return urllib.parse.urlunsplit(("https", host, path, urllib.parse.urlencode(sorted(query)), ""))


def _rss_article_key(
    category: str,
    source_url: str,
    guid: str,
    title: str,
    published_at: str,
    feed_url: str,
    source_key: str = "",
) -> str:
    canonical = _canonical_article_url(source_url) or _canonical_article_url(guid)
    if canonical:
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]
        return f"rss_{category}_{digest}"
    feed_host = (urllib.parse.urlsplit(_safe_source_url(feed_url)).hostname or "unknown-feed").lower()
    feed_scope = str(source_key or feed_host).strip().casefold()
    stable_id = re.sub(r"\s+", " ", str(guid or "")).strip()
    if stable_id:
        identity = f"{feed_scope}\0guid\0{stable_id}"
        prefix = "guid"
    else:
        normalized_title = re.sub(r"[^a-z0-9]+", " ", str(title or "").casefold()).strip()
        identity = f"{feed_scope}\0title\0{normalized_title}\0{str(published_at or '')[:10]}"
        prefix = "fallback"
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]
    return f"rss_{category}_{prefix}_{digest}"


def _summary_from_source(summary: str, body_text: str) -> str:
    source_summary = _clean_html_snippet(summary, limit=240)
    if len(source_summary) >= 120:
        return source_summary
    blocks = [part.strip() for part in re.split(r"\n\s*\n", str(body_text or "")) if part.strip()]
    candidate = source_summary
    for block in blocks:
        clean = _clean_html_snippet(block, limit=240)
        if clean and clean not in candidate:
            candidate = f"{candidate} {clean}".strip()
        if len(candidate) >= 120:
            break
    if len(candidate) > 240:
        candidate = candidate[:240].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    return candidate or source_summary


def _associate_article_picks(article_id: int, category: str, article_text: str, conn: Any) -> int:
    """Associate only exact, multi-word pick titles present in this source article."""
    normalized_text = re.sub(r"[^a-z0-9]+", " ", str(article_text or "").casefold()).strip()
    if not normalized_text:
        return 0
    padded_text = f" {normalized_text} "
    rows = conn.execute(
        "SELECT id, title FROM smart_curated_picks WHERE category = ? AND (article_id IS NULL OR article_id = ?) "
        "ORDER BY updated_at DESC LIMIT 240",
        (category, article_id),
    ).fetchall()
    linked = 0
    for row in rows:
        pick_title = re.sub(r"\s*\(\d{4}\)\s*$", "", str(row["title"] or "").strip())
        normalized_pick = re.sub(r"[^a-z0-9]+", " ", pick_title.casefold()).strip()
        if len(normalized_pick) < 12 or len(normalized_pick.split()) < 2:
            continue
        if f" {normalized_pick} " not in padded_text:
            continue
        cursor = conn.execute(
            "UPDATE smart_curated_picks SET article_id = ? WHERE id = ? AND (article_id IS NULL OR article_id = ?)",
            (article_id, row["id"], article_id),
        )
        linked += max(0, cursor.rowcount)
        if linked >= 6:
            break
    return linked


def _finish_feeder_result(result: Dict[str, Any], result_out: Optional[Dict[str, Any]]) -> int:
    if result_out is not None:
        result_out.clear()
        result_out.update(result)
    return int(result.get("items_upserted") or 0)


def _fetch_rss_articles(
    feed_url: str,
    *,
    category: str,
    article_type: str,
    source_name: str,
    badge_label: str,
    source_key: str = "",
    limit: int = 5,
    conn: Any = None,
    result_out: Optional[Dict[str, Any]] = None,
) -> int:
    """Fetch live editorial articles from an RSS/Atom feed and enrich shallow stories via article scraper."""
    try:
        resp = meta_eng.HTTP_SESSION.get(feed_url, timeout=6)
        status_code = int(getattr(resp, "status_code", 0) or 0)
        if status_code != 200:
            status = "blocked" if status_code in (401, 403) else "rate_limited" if status_code == 429 else "error"
            return _finish_feeder_result({
                "key": source_key or feed_url,
                "name": source_name,
                "url": feed_url,
                "status": status,
                "items_seen": 0,
                "items_upserted": 0,
                "message": f"HTTP {status_code}",
            }, result_out)
        if not getattr(resp, "text", ""):
            return _finish_feeder_result({"key": source_key or feed_url, "name": source_name, "url": feed_url, "status": "empty", "items_seen": 0, "items_upserted": 0, "message": "Feed response was empty."}, result_out)
        root = ET.fromstring(resp.text)
    except ET.ParseError:
        return _finish_feeder_result({"key": source_key or feed_url, "name": source_name, "url": feed_url, "status": "invalid_xml", "items_seen": 0, "items_upserted": 0, "message": "Feed response was not valid RSS/Atom XML."}, result_out)
    except Exception as exc:
        return _finish_feeder_result({"key": source_key or feed_url, "name": source_name, "url": feed_url, "status": "error", "items_seen": 0, "items_upserted": 0, "message": str(exc)[:240] or "Request failed."}, result_out)

    items = _rss_entries(root)[:limit]
    if not items:
        return _finish_feeder_result({"key": source_key or feed_url, "name": source_name, "url": feed_url, "status": "empty", "items_seen": 0, "items_upserted": 0, "message": "Feed returned no entries."}, result_out)
    changed_count = 0
    new_count = 0
    known_rows = []
    if conn is not None:
        known_rows = conn.execute(
            "SELECT article_key, source_url FROM smart_news_articles WHERE category = ? AND article_key LIKE 'rss\\_%' ESCAPE '\\'",
            (category,),
        ).fetchall()
    for idx, item in enumerate(items, start=1):
        title = _rss_child_text(item, ("title",))
        link, guid = _rss_entry_link_and_guid(item)
        raw_desc = _rss_child_text(item, ("description", "summary", "content", "encoded"))
        desc = _clean_html_snippet(raw_desc)
        cover_url = _extract_rss_image(item, raw_desc)
        pub_raw = _rss_child_text(item, ("pubdate", "published", "updated", "date"))
        pub_date = datetime.now().strftime("%Y-%m-%d")
        if pub_raw:
            try:
                from email.utils import parsedate_to_datetime
                pub_date = parsedate_to_datetime(pub_raw).strftime("%Y-%m-%d")
            except Exception:
                try:
                    pub_date = datetime.fromisoformat(pub_raw.replace("Z", "+00:00")).strftime("%Y-%m-%d")
                except ValueError:
                    pass
        if not title:
            continue

        body_text = desc
        item_link = _safe_source_url(link)
        if item_link and (len(desc) < 140 or not cover_url):
            scraped = scraper_eng.scrape_article_content(
                item_link,
                source_name=source_name,
                category=category,
                timeout_s=6.0,
                conn=conn,
            )
            if scraped.get("ok"):
                if not cover_url and scraped.get("cover_url"):
                    cover_url = _safe_source_url(scraped["cover_url"])
                if len(desc) < 140 and scraped.get("description"):
                    desc = _clean_html_snippet(scraped["description"], limit=280)
                if scraped.get("body_text"):
                    body_text = str(scraped["body_text"])

        safe_link = item_link or _safe_source_url(feed_url)
        canonical_link = _canonical_article_url(item_link)
        existing = next(
            (row for row in known_rows if canonical_link and _canonical_article_url(str(row["source_url"] or "")) == canonical_link),
            None,
        )
        article_key = str(existing["article_key"]) if existing else _rss_article_key(
            category, item_link, guid, title, pub_date, feed_url, source_key
        )
        summary = _summary_from_source(desc, body_text)
        article = {
            "article_key": article_key,
            "category": category,
            "article_type": article_type,
            "title": title,
            "subtitle": f"Live from {source_name}",
            "summary": summary or f"Editorial update from {source_name}.",
            "body_text": body_text or desc,
            "source_name": source_name,
            "source_url": safe_link,
            "cover_url": cover_url,
            "badge_label": badge_label,
            "published_at": pub_date,
            "featured": 1 if idx == 1 else 0,
            "tags": [category, article_type, "live", source_key or source_name],
        }
        old_row = conn.execute(
            "SELECT title, summary, body_text, cover_url, published_at, source_name FROM smart_news_articles WHERE article_key = ?",
            (article_key,),
        ).fetchone() if conn is not None else None
        if old_row is not None and not article["cover_url"]:
            article["cover_url"] = str(old_row["cover_url"] or "")
        changed = old_row is None or any(
            str(old_row[field] or "") != str(article[field] or "")
            for field in ("title", "summary", "body_text", "cover_url", "published_at", "source_name")
        )
        article_id = smart_db.upsert_article(article, conn=conn)
        if conn is not None:
            _associate_article_picks(article_id, category, f"{title}\n\n{summary}\n\n{body_text}", conn)
        changed_count += int(changed)
        new_count += int(old_row is None)
        if existing is None and item_link:
            known_rows.append({"article_key": article_key, "source_url": safe_link})

    status = "updated" if changed_count else "no_new_items"
    message = f"{new_count} new, {changed_count - new_count} updated, {len(items)} checked."
    return _finish_feeder_result({
        "key": source_key or feed_url,
        "name": source_name,
        "url": feed_url,
        "status": status,
        "items_seen": len(items),
        "items_upserted": changed_count,
        "message": message,
    }, result_out)


def _sync_local_discovery_picks(category: str, conn: Any) -> int:
    """Promote fresh local curated_films / ds_browse_items into smart_curated_picks."""
    upserted = 0
    try:
        with db.get_connection() as main_conn:
            if category in ("general", "all"):
                rows = main_conn.execute(
                    "SELECT film_key, title, year, rank, poster_url, source, source_url, sub_category "
                    "FROM curated_films ORDER BY id DESC LIMIT 10"
                ).fetchall()
                for idx, row in enumerate(rows, start=1):
                    title = str(row["title"] or "").strip()
                    if not title or ref_cat.is_blocked_reference(title) or ref_cat.is_excluded_adult_content(title):
                        continue
                    smart_db.upsert_pick(
                        {
                            "pick_key": f"curated_{row['film_key']}",
                            "category": "general",
                            "title": title,
                            "year": row["year"],
                            "score_label": f"Rank #{row['rank']}" if row["rank"] else "Curated Pick",
                            "award_status": str(row["sub_category"] or "Curated").replace("_", " ").title(),
                            "genres": [],
                            "keywords": ["curated", str(row["sub_category"] or "")],
                            "poster_url": row["poster_url"] or "",
                            "source_name": row["source"] or "Curated Feed",
                            "source_url": _safe_source_url(row["source_url"]),
                            "rank_order": 20 + idx,
                        },
                        conn=conn,
                    )
                    upserted += 1
            if category in ("adult", "all"):
                rows = main_conn.execute(
                    "SELECT guid, title, cover_url, release_url, category, grabs "
                    "FROM ds_browse_items ORDER BY grabs DESC, id DESC LIMIT 10"
                ).fetchall()
                for idx, row in enumerate(rows, start=1):
                    title = str(row["title"] or "").strip()
                    if not title or ref_cat.is_blocked_reference(title) or ref_cat.is_excluded_adult_content(title):
                        continue
                    grabs = int(row["grabs"] or 0)
                    smart_db.upsert_pick(
                        {
                            "pick_key": f"ds_live_{row['guid']}",
                            "category": "adult",
                            "title": title,
                            "year": None,
                            "score_label": f"{grabs} grabs" if grabs else "Trending Release",
                            "award_status": "Live Discovery",
                            "genres": [str(row["category"] or "Adult")],
                            "keywords": ["drunkenslug", "trending"],
                            "poster_url": row["cover_url"] or "",
                            "source_name": "DrunkenSlug",
                            "source_url": _safe_source_url(row["release_url"]),
                            "rank_order": 20 + idx,
                        },
                        conn=conn,
                    )
                    upserted += 1
    except Exception:
        pass
    return upserted


ARTICLE_BRIEF_POINTS: Dict[str, List[Dict[str, str]]] = {
    "gen_popular_30_rt": [
        {"heading": "Theatrical & streaming momentum", "text": "Led by Dune: Part Two (92% Tomatometer) and Cannes screenplay winner The Substance (89% Tomatometer)."},
        {"heading": "Critics & audience consensus", "text": "Balances high-velocity streaming debuts with Metacritic Must-See theatrical holdovers."},
        {"heading": "4K & Dolby Vision availability", "text": "Prioritizes verified digital and UHD releases with strong home-theater audio/video transfers."},
    ],
    "gen_tmdb_top_rated": [
        {"heading": "Modern & all-time benchmarks", "text": "Pairs Best Picture winners Parasite (99% Tomatometer, 96 Metascore) and Oppenheimer (93% Tomatometer) with enduring IMDb Top 250 staples."},
        {"heading": "Craft & longevity", "text": "Selected for standout directing, cinematography, and screenplay craft with high rewatch value."},
        {"heading": "Awards pedigree", "text": "Draws from TMDB Top Rated and Academy Award / Palme d'Or / Golden Lion laureates."},
    ],
    "gen_taste_mood_picks": [
        {"heading": "Nonlinear sci-fi & neo-noir", "text": "Anchored by Christopher Nolan's Interstellar (8.7 IMDb) and Denis Villeneuve's Prisoners (8.2 IMDb, 81% Tomatometer)."},
        {"heading": "Tension & pacing", "text": "Focuses on rain-soaked mysteries, moral labyrinths, and character-driven psychological twists."},
        {"heading": "Community-curated mood", "text": "Reflects top viewer search intents on Taste.io and Letterboxd for late-night atmospheric cinema."},
    ],
    "adult_avn_awards_spotlight": [
        {"heading": "Feature Productions", "text": "Highlights full-length narrative features honored by AVN & XBIZ for screenplay, cinematography, and editing."},
        {"heading": "Director & Studio Craft", "text": "Covers flagship studio releases from Vixen Media Group, Pure Taboo, and Wicked Pictures."},
        {"heading": "Awards Roster", "text": "Focuses on official AVN and XBIZ feature winners and nominees."},
    ],
    "adult_erotic_cinema_2026": [
        {"heading": "Festival & crossover cinema", "text": "Led by Venice Best Actress winner Babygirl (2024, 79 Metascore) and Palme d'Or & Oscar winner Anora (2024, 93% Tomatometer)."},
        {"heading": "Arthouse & romantic drama", "text": "Bridges mainstream theatrical erotic thrillers with European romance cinema and IMDb 18+ curated lists."},
        {"heading": "Critical acclaim", "text": "Titles selected for strong performances, direction, and festival recognition."},
    ],
    "adult_performers_studios_news": [
        {"heading": "European & boutique series", "text": "Tracks multi-part European studio productions and trending performer showcases indexed on IAFD and ADE."},
        {"heading": "Studio & performer spotlights", "text": "Covers high-demand studio packs from Vixen, Brazzers, and Czech labels with release metadata."},
    ],
    "gen_digital_4k_drops": [
        {"heading": "Conclave (2024 — 4K PVOD)", "text": "Edward Berger's papal thriller (93% Tomatometer, Oscar Winner for Adapted Screenplay) arrives on 4K Digital following its theatrical run."},
        {"heading": "Nosferatu (2024 — Dolby Vision)", "text": "Robert Eggers' gothic horror (85% Tomatometer) transitions to 4K Digital and UHD Blu-ray with Dolby Vision mastering."},
        {"heading": "The Wild Robot (2024 — 4K & Atmos)", "text": "Chris Sanders' acclaimed animation (97% Tomatometer, 85 Metascore) brings reference-grade HDR color and Dolby Atmos audio home."},
    ],
    "gen_boutique_4k_vault": [
        {"heading": "Seven Samurai (1954 — Criterion 4K)", "text": "Akira Kurosawa's landmark epic receives a flagship 4K UHD restoration from The Criterion Collection."},
        {"heading": "Archival & cult restorations", "text": "Tracks monthly 4K UHD upgrades from Criterion and Arrow Video, including Paris, Texas and classic world cinema."},
        {"heading": "Transfer provenance", "text": "Focuses on native 4K camera-negative scans, Dolby Vision grades, and restored original mono/surround tracks."},
    ],
    "gen_festival_awards_radar": [
        {"heading": "Anatomy of a Fall (Palme d'Or)", "text": "Justine Triet's courtroom drama (96% Tomatometer, 86 Metascore) anchors recent Cannes competition standouts."},
        {"heading": "The Brutalist (Venice Best Director)", "text": "Brady Corbet's 2024 epic (93% Tomatometer, 90 Metascore) leads Venice and Academy Award craft contenders."},
        {"heading": "Verified competition slate", "text": "Follows official winners and nominees from Cannes, Venice, Sundance, TIFF, BAFTA, and the Oscars."},
    ],
    "gen_world_cinema_gems": [
        {"heading": "Decision to Leave & Korean Neo-Noir", "text": "Park Chan-wook's Cannes Best Director thriller (94% Tomatometer) alongside Exhuma and Korean genre standouts."},
        {"heading": "Godzilla Minus One (Japan Live-Action)", "text": "Toho's Oscar-winning VFX triumph (99% Tomatometer) — kept distinct from anime series catalogs."},
        {"heading": "Indonesian New Wave (FFI Piala Citra)", "text": "Spotlight on FFI Best Picture winner Jatuh Cinta Seperti di Film-Film (2023) and acclaimed regional cinema."},
    ],
    "gen_tmdb_weekly_trending": [
        {"heading": "Live weekly momentum", "text": "Pulled directly from the TMDB Trending Movies API to reflect what global audiences are watching this week."},
        {"heading": "Cross-checked with Library", "text": "Matches trending theatrical and streaming titles against your local and cloud Library."},
        {"heading": "Daily News check", "text": "Automatically checks News once per local day on first use. Manual News refresh remains available."},
    ],
    "adult_fanza_jav_charts": [
        {"heading": "IPVR-415 (IdeaPocket VR 8K)", "text": "8K VR showcase release tracked with ThePornDB metadata."},
        {"heading": "MUDR-374 (Muku Narrative)", "text": "Story-driven JAV feature from Muku."},
    ],
    "adult_cinema_erotica_features": [
        {"heading": "XConfessions Vol. 1-30", "text": "Erika Lust's director-led arthouse anthology series focusing on cinematography, consent-forward storytelling, and mood."},
        {"heading": "Pure Taboo & Vixen 4K", "text": "Pairs dramatic narrative adult features with high-production 4K glamour showcases."},
        {"heading": "Feature-length focus", "text": "Curated for cohesive narrative productions rather than unindexed clip compilations."},
    ],
    "adult_reality_variety_guide": [
        {"heading": "SOD女子社員 (SDJS-347) & Magic Mirror (SDMM-103)", "text": "Pairs JAV workplace/variety codes with Japanese aliases while keeping SDDM and SDMT distinct."},
        {"heading": "Swingers Wife Swap 5: The Pajama Party", "text": "Disambiguates generic franchise searches into exact Adam & Eve and Czech installments."},
        {"heading": "Scripted vs reality separation", "text": "Excludes scripted drama misclassifications (such as RBK-088) and HOLD_METADATA_ONLY entries."},
    ],
    "adult_hk_erotic_cinema_archive": [
        {"heading": "Sex and Zen (1991)", "text": "Landmark Hong Kong Category III fantasy-erotica classic preserved via Hong Kong Film Archive provenance."},
        {"heading": "Erotic Ghost Story (1990) & Viva Erotica (1996)", "text": "Completes the 1990s HK Category III archival triad, kept separate from modern AV feeds."},
        {"heading": "Historical cinema context", "text": "Preserves original release years and Hong Kong Film Archive references."},
    ],
}


def _build_dynamic_brief_points(article: Dict[str, Any], related_picks: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """Build substantive, article-specific brief points from scraped paragraphs, list items, and linked picks."""
    source = str(article.get("source_name") or "Editorial").strip()
    summary = str(article.get("summary") or "").strip()
    body_text = str(article.get("body_text") or "").strip()
    pub_at = str(article.get("published_at") or "").strip()

    raw_blocks = [b.strip() for b in body_text.split("\n\n") if b.strip()]
    featured_line = next((b for b in raw_blocks if b.startswith("Featured in this guide:")), "")
    prose_blocks = [b for b in raw_blocks if not b.startswith("Featured in this guide:")]

    points: List[Dict[str, str]] = []
    lead = prose_blocks[0] if prose_blocks else summary
    if lead:
        points.append({"heading": f"{source} story overview", "text": lead})
    if len(prose_blocks) > 1:
        points.append({"heading": "Key details", "text": prose_blocks[1]})
    if featured_line:
        points.append({"heading": "Titles & sections covered", "text": featured_line.replace("Featured in this guide:", "").strip()})
    elif related_picks:
        preview = ", ".join(
            f"{p.get('title')} ({p.get('year')})" if p.get("year") else str(p.get("title") or "")
            for p in related_picks[:4]
            if p.get("title")
        )
        if preview:
            points.append({"heading": "Matched titles", "text": preview})
    if len(points) < 2:
        points.append(
            {
                "heading": "Publication details",
                "text": f"Published by {source}" + (f" on {pub_at}." if pub_at else "."),
            }
        )
    return points[:3]

CURATED_RUBRICS: Dict[str, Dict[str, Any]] = {
    "general": {
        "rubrics": [
            {"key": "festival", "label": "Festival & Awards Radar", "query": "Oscar Cannes Venice Sundance award winners", "tag": "Awards"},
            {"key": "digital4k", "label": "New Digital / 4K Releases", "query": "recent 2024 2025 2026 4K digital releases", "tag": "4K Digital Ready"},
            {"key": "hidden_gems", "label": "Hidden Gems Under-the-Radar", "query": "underrated indie thriller sci-fi hidden gems", "tag": "Critics Pick"},
            {"key": "director", "label": "Director & Cinematography Spotlight", "query": "Denis Villeneuve Christopher Nolan Bong Joon-ho", "tag": "Auteur"},
        ],
    },
    "adult": {
        "performers": ["Remu Suzumori", "Yua Mikami", "Aika Yumeno", "Angela White", "Vanna Bardot", "Blake Blossom"],
        "studios": ["S1 No.1 Style", "Moodyz", "Madonna", "SOD Create", "Vixen", "Brazzers"],
    },
}


def news_needs_refresh(last_sync: Optional[Dict[str, Any]], *, now: Optional[datetime] = None) -> bool:
    """True when a category has never synced, failed/cancelled, or is older than 6 hours."""
    if not last_sync:
        return True
    if str(last_sync.get("status") or "").lower() in ("failed", "cancelled"):
        return True
    finished_at = last_sync.get("finished_at") or last_sync.get("started_at")
    if not finished_at:
        return True
    try:
        age = ((now or datetime.now()) - datetime.fromisoformat(str(finished_at))).total_seconds()
    except (TypeError, ValueError):
        return True
    return age > NEWS_REFRESH_STALE_SECONDS


def _news_article_body_completeness(body_text: Any) -> tuple:
    """Measure captured prose without the related-pick block appended by TMH."""
    paragraphs = [
        paragraph.strip()
        for paragraph in re.split(r"\n\s*\n", str(body_text or "").strip())
        if paragraph.strip()
    ]
    prose_paragraphs = [
        paragraph for paragraph in paragraphs
        if not paragraph.casefold().startswith("featured in this guide:")
    ]
    meaningful_body = re.sub(r"\s+", " ", " ".join(prose_paragraphs)).strip()
    substantive_paragraphs = [
        paragraph for paragraph in prose_paragraphs
        if len(re.sub(r"\s+", " ", paragraph).strip()) >= 45
    ]
    return len(meaningful_body), len(substantive_paragraphs)


def _classify_news_article_content(article_key: Any, body_text: Any) -> Dict[str, str]:
    """Label full captured text only when TMH-added picks do not satisfy its length floor."""
    meaningful_chars, substantive_paragraphs = _news_article_body_completeness(body_text)
    if meaningful_chars >= 400 and substantive_paragraphs >= 2:
        return {
            "content_status": "full_article",
            "content_label": "Full article text captured",
            "content_notice": "",
        }
    if str(article_key or "").startswith("rss_"):
        return {
            "content_status": "short_update",
            "content_label": "Short feed update",
            "content_notice": "The source text is brief; open the original source for full coverage.",
        }
    return {
        "content_status": "curated_guide",
        "content_label": "Curated guide",
        "content_notice": "This is a curated guide, not a captured full article.",
    }


def get_news_payload(category: str, *, article_type: str = "all", query: str = "") -> Dict[str, Any]:
    """Read-only News feed payload; callers start a ``news_refresh`` task when stale."""
    ensure_seeded()
    data = smart_db.get_news_feed(category, article_type=article_type, query=query)
    data["needs_refresh"] = news_needs_refresh(data.get("last_sync"))
    picks = _attach_library_matches(data.get("picks") or [])
    jav_code_re = re.compile(r"\b[A-Z]{2,6}-\d{2,5}\b")
    for p in picks:
        t_up = str(p.get("title") or "").upper()
        code_m = jav_code_re.search(t_up)
        if code_m:
            p["release_code"] = code_m.group(0)
            p["segment"] = "jav"
        elif "jav" in str(p.get("score_label") or "").lower() or "fanza" in str(p.get("source_name") or "").lower():
            p["segment"] = "jav"
        else:
            p["segment"] = "western"
    picks_by_article: Dict[int, List[Dict[str, Any]]] = {}
    for p in picks:
        aid = p.get("article_id")
        if aid:
            picks_by_article.setdefault(aid, []).append(p)
    for art in data.get("articles") or []:
        key = art.get("article_key") or ""
        rel_picks = picks_by_article.get(art.get("id"), [])
        if not art.get("cover_url"):
            art["cover_url"] = next((p.get("poster_url") for p in rel_picks if p.get("poster_url")), "") or ""
        saved_brief_points = ARTICLE_BRIEF_POINTS.get(key)
        art["brief_points"] = saved_brief_points or _build_dynamic_brief_points(art, rel_picks)
        art["brief_points_origin"] = "tmh_editorial" if saved_brief_points else "source_derived"

        art.update(_classify_news_article_content(key, art.get("body_text")))

        src_url = _safe_source_url(art.get("source_url"))
        src_name = str(art.get("source_name") or "source").strip()
        scrape_status = "unscraped"
        source_notice = ""
        if src_url:
            cache_key = "article:" + hashlib.sha1(src_url.encode("utf-8")).hexdigest()[:16]
            cached = smart_db.get_scrape_cache(cache_key)
            if cached:
                c_status = str(cached.get("status") or "").lower()
                c_payload = cached.get("payload") if isinstance(cached.get("payload"), dict) else {}
                if c_status == "ok" and c_payload.get("ok"):
                    scrape_status = "ok"
                else:
                    scrape_status = c_status or "error"
                    reason = str(c_payload.get("note") or c_status or "blocked or unreachable").strip()
                    source_notice = (
                        f"Live data could not be retrieved from {src_name} ({reason}). "
                        "Showing the saved feed text or guide and related picks — visit the source link below for the publisher's current page."
                    )
            elif str(key).startswith("rss_") and len(str(art.get("body_text") or "")) < 140:
                scrape_status = "unavailable"
                source_notice = (
                    f"Full article text could not be retrieved from {src_name}. "
                    "Showing the feed summary and related imagery only — visit the source link below."
                )
            elif not str(key).startswith("rss_") and key != "gen_tmdb_weekly_trending":
                scrape_status = "unscraped"
                source_notice = (
                    f"The publisher's full page from {src_name} has not been captured (or is not directly scrapable). "
                    "Showing the saved guide and related picks — visit the source link below."
                )
        art["scrape_status"] = scrape_status
        art["source_notice"] = source_notice
    data["picks"] = picks
    cat = "adult" if str(category or "").lower() == "adult" else "general"
    data["curated_extras"] = CURATED_RUBRICS.get(cat, {})
    return data


_REFERENCE_FEEDS = {
    "general": (
        "https://www.criterion.com/shop/browse?sort=newest",
        "https://www.metacritic.com/browse/movie/",
    ),
    "adult": (
        "https://avn.com/awards",
        "https://www.xbiz.com/p/xbiz-awards",
    ),
}


def _reference_scrape_picks(category: str, *, query: str = "", force: bool = False, use_playwright: bool = True) -> tuple:
    """Collect bounded, attributable candidates from approved reference feeds."""
    catalog = ref_cat.load_reference_catalog().get(category, {})
    sources = {str(row.get("url") or ""): row for row in catalog.get("sources", []) if isinstance(row, dict)}
    terms = ref_cat._tokens(query)
    picks, notices, checked, feeder_results = [], [], 0, []
    for url in _REFERENCE_FEEDS.get(category, ()):
        TASK_MGR.raise_if_cancelled()
        source = sources.get(url)
        if not source:
            notices.append("Reference feed: not present in the local catalog")
            feeder_results.append({
                "key": f"reference:{category}:{url}", "name": "Reference feed", "url": url,
                "status": "not_configured", "items_seen": 0, "items_upserted": 0,
                "message": "URL is not present in the local reference catalog.",
            })
            continue
        name = str(source.get("source_title") or source.get("publisher") or "Reference feed")
        checked += 1
        try:
            result = scraper_eng.scrape_source_live(
                url, source_name=name, category=category, use_playwright=use_playwright, force=force, limit=20,
            )
        except TaskCancelled:
            raise
        except Exception as exc:
            result = {"ok": False, "status": "error", "note": str(exc)[:240]}
        if not result.get("ok"):
            status = str(result.get("status") or "error")
            message = str(result.get("note") or status)[:240]
            notices.append(f"{name}: {message}")
            feeder_results.append({
                "key": f"reference:{category}:{url}", "name": name, "url": url,
                "status": status, "items_seen": 0, "items_upserted": 0, "message": message,
            })
            continue
        if not result.get("items"):
            notices.append(f"{name}: no entries extracted")
            feeder_results.append({
                "key": f"reference:{category}:{url}", "name": name, "url": url,
                "status": "no_items", "items_seen": 0, "items_upserted": 0,
                "cached": bool(result.get("cached")), "message": "No entries extracted.",
            })
            continue
        before_count = len(picks)
        for item in result.get("items") or []:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title or ref_cat.is_blocked_reference(title):
                continue
            if category == "adult" and ref_cat.is_excluded_adult_content(title):
                continue
            source_matches = bool(query and query.casefold() in name.casefold())
            if query and not source_matches and (not terms or not any(t in title.lower() for t in terms)):
                continue
            source_url = _safe_source_url(item.get("source_url"))
            poster_url = _safe_source_url(item.get("poster_url"))
            if not source_url or (source_url.rstrip("/") == url.rstrip("/") and not (item.get("year") and poster_url)):
                continue
            source_host = (urllib.parse.urlsplit(url).hostname or "").removeprefix("www.")
            item_parts = urllib.parse.urlsplit(source_url)
            item_host = (item_parts.hostname or "").removeprefix("www.")
            if item_parts.scheme.lower() != "https" or (item_host != source_host and not item_host.endswith("." + source_host)):
                continue
            identity = hashlib.sha256(f"{category}|{url}|{query.casefold()}|{title.casefold()}".encode("utf-8")).hexdigest()[:20]
            key_prefix = "topic_reference" if query else "reference_scrape"
            picks.append({
                "pick_key": f"{key_prefix}_{identity}", "category": category,
                "title": title, "year": item.get("year"), "poster_url": poster_url,
                "source_name": name, "source_url": source_url,
                "score_label": str(item.get("score_label") or name),
                "award_status": "Cached reference feed" if result.get("cached") else "Reference feed", "genres": [],
                "keywords": [query.lower()] if query else [], "rank_order": 50 + len(picks),
            })
        matched = len(picks) - before_count
        feeder_results.append({
            "key": f"reference:{category}:{url}", "name": name, "url": url,
            "status": "success" if matched else "no_new_items",
            "items_seen": len(result.get("items") or []), "items_upserted": matched,
            "cached": bool(result.get("cached")),
            "message": f"{matched} matching pick(s) from {len(result.get('items') or [])} extracted item(s).",
        })
    return picks, notices, checked, feeder_results


def refresh_news_feed(category: str = "all") -> Dict[str, Any]:
    """Refresh Smart News from reference feeds, RSS, and local curated data."""
    ensure_seeded()
    cat = str(category or "all").strip().lower()
    if cat not in ("general", "adult", "all"):
        cat = "all"
    scraped_picks, feeder_results = [], []
    for scrape_cat in (("general", "adult") if cat == "all" else (cat,)):
        rows, _notices, _checked, results = _reference_scrape_picks(scrape_cat)
        scraped_picks.extend(rows)
        feeder_results.extend(results)
    articles_upserted = 0
    picks_upserted = 0
    notes: List[str] = []

    TASK_MGR.raise_if_cancelled()
    with smart_db.get_connection() as conn:
        for src in GENERAL_SOURCES + ADULT_SOURCES:
            smart_db.upsert_source(src, conn=conn)

        picks_upserted += _sync_local_discovery_picks(cat, conn)
        for pick in scraped_picks:
            TASK_MGR.raise_if_cancelled()
            smart_db.upsert_pick(pick, conn=conn)
            picks_upserted += 1
        TASK_MGR.raise_if_cancelled()

        if cat in ("general", "all"):
            rt_result: Dict[str, Any] = {}
            rt_count = _fetch_rss_articles(
                "https://editorial.rottentomatoes.com/feed/",
                category="general",
                article_type="hot_news",
                source_name="Rotten Tomatoes",
                badge_label="Live Editorial",
                source_key="rotten_tomatoes_editorial_rss",
                limit=4,
                conn=conn,
                result_out=rt_result,
            )
            if not rt_result:
                rt_result = {
                    "key": "rotten_tomatoes_editorial_rss", "name": "Rotten Tomatoes",
                    "url": "https://editorial.rottentomatoes.com/feed/",
                    "status": "updated" if rt_count else "no_new_items",
                    "items_seen": rt_count, "items_upserted": rt_count,
                    "message": f"{rt_count} article(s) processed.",
                }
            feeder_results.append(rt_result)
            articles_upserted += int(rt_result.get("items_upserted") or 0)
            TASK_MGR.raise_if_cancelled()

        if cat in ("adult", "all"):
            adult_rss_feeds = (
                ("avn_news", "AVN News", "https://avn.com/feed/articles.rss", "Live AVN"),
                ("xbiz_movies_stars", "XBIZ Movies & Stars", "https://www.xbiz.com/rss/news/movies-stars.xml", "Live XBIZ · Movies & Stars"),
                ("xbiz_european_market", "XBIZ European Market", "https://www.xbiz.com/rss/news/europe.xml", "Live XBIZ · European Market"),
            )
            for source_key, source_name, feed_url, badge_label in adult_rss_feeds:
                result: Dict[str, Any] = {}
                item_count = _fetch_rss_articles(
                    feed_url,
                    category="adult",
                    article_type="hot_news",
                    source_name=source_name,
                    badge_label=badge_label,
                    source_key=source_key,
                    limit=4,
                    conn=conn,
                    result_out=result,
                )
                if not result:
                    result = {
                        "key": source_key, "name": source_name, "url": feed_url,
                        "status": "updated" if item_count else "no_new_items",
                        "items_seen": item_count, "items_upserted": item_count,
                        "message": f"{item_count} article(s) processed.",
                    }
                feeder_results.append(result)
                articles_upserted += int(result.get("items_upserted") or 0)
            TASK_MGR.raise_if_cancelled()

        # Enrich any existing RSS articles missing cover_url or with shallow body_text (< 140 chars).
        try:
            cat_filter = ("general", "adult") if cat == "all" else (cat,)
            placeholders = ",".join("?" for _ in cat_filter)
            stale_rows = conn.execute(
                f"SELECT * FROM smart_news_articles WHERE category IN ({placeholders}) "
                "AND article_key LIKE 'rss\\_%' ESCAPE '\\' "
                "AND source_url != '' AND (cover_url = '' OR LENGTH(body_text) < 140) LIMIT 6",
                cat_filter,
            ).fetchall()
            for row in stale_rows:
                TASK_MGR.raise_if_cancelled()
                src_url = _safe_source_url(row["source_url"])
                if not src_url:
                    continue
                scraped = scraper_eng.scrape_article_content(
                    src_url,
                    source_name=str(row["source_name"] or ""),
                    category=str(row["category"] or "general"),
                    timeout_s=6.0,
                    conn=conn,
                )
                if not scraped.get("ok"):
                    continue
                new_cover = _safe_source_url(scraped.get("cover_url")) or str(row["cover_url"] or "")
                new_summary = str(row["summary"] or "")
                if len(new_summary) < 140 and scraped.get("description"):
                    new_summary = _clean_html_snippet(scraped["description"], limit=280)
                new_body = str(row["body_text"] or "")
                if len(new_body) < 140 and scraped.get("body_text"):
                    new_body = str(scraped["body_text"])
                if new_cover != row["cover_url"] or new_body != row["body_text"] or new_summary != row["summary"]:
                    conn.execute(
                        "UPDATE smart_news_articles SET cover_url = ?, summary = ?, body_text = ? WHERE id = ?",
                        (new_cover, new_summary, new_body, row["id"]),
                    )
                    articles_upserted += 1
        except TaskCancelled:
            raise
        except Exception:
            pass

        conn.commit()

    sources_checked = sum(
        1 for result in feeder_results if result.get("status") != "not_configured"
    )
    failures = [
        result for result in feeder_results
        if result.get("status") not in ("success", "updated", "no_new_items")
    ]
    successful = [
        result for result in feeder_results
        if result.get("status") in ("success", "updated", "no_new_items")
    ]
    sync_status = "failed" if feeder_results and not successful else "partial" if failures else "completed"
    feeder_notes = [
        f"{result.get('name')}: {result.get('message') or result.get('status')}"
        for result in feeder_results
    ]
    if scraped_picks:
        notes.append(f"Reference feeds ({len(scraped_picks)} picks)")
    if picks_upserted:
        notes.append(f"Local discovery ({picks_upserted} picks)")
    notes.extend(feeder_notes)
    note = "Refresh " + sync_status + (": " + "; ".join(notes) if notes else ". No feeder results were recorded.")
    smart_db.record_sync_run(
        cat,
        sync_status,
        sources_checked=max(1, sources_checked),
        articles_upserted=articles_upserted,
        picks_upserted=picks_upserted,
        note=note,
        feeder_results=feeder_results,
    )
    try:
        smart_db.prune_smart_data()
    except Exception:
        logger.warning("Smart App pruning after News refresh failed.")
    return {
        "ok": sync_status != "failed",
        "status": sync_status,
        "articles_upserted": articles_upserted,
        "picks_upserted": picks_upserted,
        "feeders": feeder_results,
        "note": note,
    }


def _normalize_tmdb_row(row: Dict[str, Any], default_source: str = "TMDB") -> Optional[Dict[str, Any]]:
    title = str(row.get("title") or row.get("name") or "").strip()
    if not title:
        return None
    rdate = str(row.get("release_date") or row.get("first_air_date") or "")
    year = int(rdate[:4]) if len(rdate) >= 4 and rdate[:4].isdigit() else None
    poster = row.get("poster_path")
    poster_url = f"https://image.tmdb.org/t/p/w342{poster}" if poster else ""
    vote = row.get("vote_average")
    media_type = str(row.get("media_type") or ("tv" if row.get("first_air_date") and not row.get("release_date") else "movie"))
    return {
        "tmdb_id": row.get("id"),
        "title": title,
        "year": year,
        "poster_url": poster_url,
        "score_label": f"TMDB {float(vote):.1f}" if vote else default_source,
        "media_type": media_type,
        "source_name": default_source,
    }


def tmdb_lookup_title(
    title: str,
    tmdb_key: str,
    *,
    year: Optional[int] = None,
    media_type: str = "multi",
) -> Optional[Dict[str, Any]]:
    """Resolve a specific movie or TV title via TMDB API to fetch real poster, year, and score."""
    if not tmdb_key or not str(title or "").strip():
        return None
    mt = media_type if media_type in ("movie", "tv", "multi") else "multi"
    params: Dict[str, Any] = {"api_key": tmdb_key, "language": "en-US", "query": str(title).strip()}
    if year and mt == "movie":
        params["year"] = int(year)
    elif year and mt == "tv":
        params["first_air_date_year"] = int(year)
    try:
        resp = meta_eng.HTTP_SESSION.get(f"https://api.themoviedb.org/3/search/{mt}", params=params, timeout=6)
        if resp.status_code != 200:
            return None
        results = [
            r for r in ((resp.json() or {}).get("results") or [])
            if isinstance(r, dict) and r.get("media_type") != "person"
        ]
        if not results:
            return None
        if year:
            for r in results:
                rdate = str(r.get("release_date") or r.get("first_air_date") or "")
                if rdate.startswith(str(year)):
                    return _normalize_tmdb_row(r)
        return _normalize_tmdb_row(results[0])
    except Exception:
        return None


def tmdb_search_person_credits(person_name: str, tmdb_key: str, *, limit: int = 12) -> List[Dict[str, Any]]:
    """Search TMDB for a person (actor/actress/director) and return their movie + TV credits."""
    if not tmdb_key or not str(person_name or "").strip():
        return []
    try:
        resp = meta_eng.HTTP_SESSION.get(
            "https://api.themoviedb.org/3/search/person",
            params={"api_key": tmdb_key, "language": "en-US", "query": str(person_name).strip()},
            timeout=6,
        )
        if resp.status_code != 200:
            return []
        people = (resp.json() or {}).get("results") or []
        if not people:
            return []
        person_id = people[0].get("id")
        if not person_id:
            return []
        cred_resp = meta_eng.HTTP_SESSION.get(
            f"https://api.themoviedb.org/3/person/{person_id}/combined_credits",
            params={"api_key": tmdb_key, "language": "en-US"},
            timeout=8,
        )
        if cred_resp.status_code != 200:
            return []
        data = cred_resp.json() or {}
        raw_credits = list(data.get("cast") or []) + list(data.get("crew") or [])
        raw_credits.sort(key=lambda r: (float(r.get("popularity") or 0), int(r.get("vote_count") or 0)), reverse=True)
        out: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for row in raw_credits:
            norm = _normalize_tmdb_row(row, default_source=f"TMDB · {people[0].get('name') or person_name}")
            if not norm:
                continue
            key = norm["title"].lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(norm)
            if len(out) >= limit:
                break
        return out
    except Exception:
        return []


def _tmdb_discover_for_topic(query: str, tmdb_key: str, *, limit: int = 120) -> List[Dict[str, Any]]:
    """Fetch topic-specific movies/TV from TMDB Discover/Search API (multi-page up to limit)."""
    if not tmdb_key:
        return []
    q = str(query or "").lower()
    params: Dict[str, Any] = {"api_key": tmdb_key, "language": "en-US", "sort_by": "vote_average.desc", "vote_count.gte": 400}
    endpoint = "https://api.themoviedb.org/3/discover/movie"
    if "apocalyptic" in q or "dystopian" in q:
        params["with_genres"] = "878,18"
        params["with_keywords"] = "2853|4458|4565"
        params["vote_count.gte"] = 150
    elif "sci-fi" in q or "science fiction" in q or "mind" in q:
        params["with_genres"] = "878,18" if "drama" in q else "878"
    elif "korean" in q:
        params["with_original_language"] = "ko"
        params["with_genres"] = "53,18"
    elif "thriller" in q or "twist" in q or "noir" in q:
        params["with_genres"] = "53,9648"
    elif "feel good" in q or "rainy" in q or "comedy" in q:
        params["with_genres"] = "35,18"
    elif "oscar" in q or "award" in q or "metacritic" in q:
        params["vote_count.gte"] = 2500
    elif "popular" in q or "rotten" in q or "trending" in q or "weekly" in q:
        params["sort_by"] = "popularity.desc"
        params["primary_release_date.gte"] = "2019-01-01"
    else:
        endpoint = "https://api.themoviedb.org/3/search/multi"
        params = {"api_key": tmdb_key, "language": "en-US", "query": query}
    collected: List[Dict[str, Any]] = []
    max_pages = max(1, min(6, (max(1, int(limit)) + 19) // 20))
    try:
        for page in range(1, max_pages + 1):
            page_params = {**params, "page": page}
            resp = meta_eng.HTTP_SESSION.get(endpoint, params=page_params, timeout=8)
            if resp.status_code != 200:
                break
            payload = resp.json() or {}
            results = [
                r for r in (payload.get("results") or [])
                if isinstance(r, dict) and r.get("media_type") != "person"
            ]
            if not results:
                break
            collected.extend(results)
            if len(collected) >= limit or page >= int(payload.get("total_pages") or 1):
                break
    except Exception:
        pass
    return collected[:limit]


def explore_topic(
    category: str,
    query: str,
    *,
    label: str = "",
    keyword_key: str = "",
    refresh: bool = False,
    limit: int = 250,
    use_playwright: bool = True,
) -> Dict[str, Any]:
    """Scrape/fetch curated titles + covers for a News keyword/portal into smart_app.db."""
    ensure_seeded()
    cat = "adult" if str(category or "").strip().lower() == "adult" else "general"
    q = str(query or label or "").strip()
    topic_label = str(label or q or "Curated Picks").strip()
    tag = re.sub(r"[^a-z0-9]+", "_", (keyword_key or q or topic_label).lower()).strip("_")[:48]

    scraped_picks, scrape_notices, _, _ = _reference_scrape_picks(cat, query=q, force=refresh, use_playwright=use_playwright) if q else ([], [], 0, [])

    with smart_db.get_connection() as conn:
        tag_pattern = smart_db._like_contains(tag) if tag else "%\x00%"
        query_pattern = smart_db._like_contains(q.lower())
        existing_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM smart_curated_picks WHERE category = ? "
                "AND (LOWER(keywords_json) LIKE ? ESCAPE '\\' OR LOWER(title) LIKE ? ESCAPE '\\'"
                " OR LOWER(source_name) LIKE ? ESCAPE '\\') "
                "ORDER BY rank_order ASC, id DESC LIMIT ?",
                (cat, tag_pattern, query_pattern, query_pattern, max(20, int(limit))),
            ).fetchall()
        ]
        TASK_MGR.raise_if_cancelled()
        if refresh or len(existing_rows) < 12:
            for pick in scraped_picks:
                TASK_MGR.raise_if_cancelled()
                pick["keywords"] = [tag, q.lower()]
                pick["award_status"] = topic_label[:28]
                smart_db.upsert_pick(pick, conn=conn)
            # Also harvest matching entries from local curated_films / ds_* tables.
            try:
                with db.get_connection() as main_conn:
                    terms = [t for t in re.split(r"[\s\-_]+", q.lower()) if len(t) >= 3][:3]
                    if cat == "general":
                        rows = main_conn.execute(
                            "SELECT film_key, title, year, rank, poster_url, source, source_url, sub_category, overview "
                            "FROM curated_films ORDER BY rank ASC, id DESC LIMIT 200"
                        ).fetchall()
                        matched = [
                            r for r in rows
                            if not terms or any(
                                t in f"{r['title'] or ''} {r['sub_category'] or ''} {r['overview'] or ''}".lower()
                                for t in terms
                            )
                        ][:max(20, int(limit or 100))]
                        for idx, row in enumerate(matched, start=1):
                            smart_db.upsert_pick(
                                {
                                    "pick_key": f"topic_{tag}_cf_{row['film_key']}",
                                    "category": "general",
                                    "title": str(row["title"] or "").strip(),
                                    "year": row["year"],
                                    "score_label": f"Rank #{row['rank']}" if row["rank"] else "Curated",
                                    "award_status": topic_label[:28],
                                    "genres": [],
                                    "keywords": [tag, q.lower()],
                                    "poster_url": row["poster_url"] or "",
                                    "source_name": row["source"] or "Curated",
                                    "source_url": _safe_source_url(row["source_url"]),
                                    "rank_order": 20 + idx,
                                },
                                conn=conn,
                            )
                    else:
                        rows = main_conn.execute(
                            "SELECT guid, title, cover_url, release_url, category, grabs, '' AS site_id FROM ds_browse_items "
                            "UNION ALL "
                            "SELECT guid, title, cover_url, release_url, category, grabs, '' AS site_id FROM ds_selected_items "
                            "UNION ALL "
                            "SELECT guid, title, cover_url, release_url, category, grabs, site_id FROM ds_catalog_items "
                            "ORDER BY grabs DESC LIMIT 600"
                        ).fetchall()
                        matched = [
                            r for r in rows
                            if not terms or any(
                                t in f"{r['title'] or ''} {r['category'] or ''} {r['site_id'] or ''}".lower()
                                for t in terms
                            )
                        ][:max(40, int(limit or 100))]
                        for idx, row in enumerate(matched, start=1):
                            grabs = int(row["grabs"] or 0)
                            site_label = str(row["site_id"] or "").replace("_", " ").strip()
                            smart_db.upsert_pick(
                                {
                                    "pick_key": f"topic_{tag}_ds_{row['guid']}",
                                    "category": "adult",
                                    "title": str(row["title"] or "").strip(),
                                    "year": None,
                                    "score_label": f"{grabs} grabs" if grabs else "18+ Pick",
                                    "award_status": topic_label[:28],
                                    "genres": [str(row["category"] or "Adult")],
                                    "keywords": [tag, q.lower()],
                                    "poster_url": row["cover_url"] or "",
                                    "source_name": site_label.title() if site_label else "Adults Index",
                                    "source_url": _safe_source_url(row["release_url"]),
                                    "rank_order": 20 + idx,
                                },
                                conn=conn,
                            )
            except Exception:
                pass
            conn.commit()

        final_rows = conn.execute(
            "SELECT * FROM smart_curated_picks WHERE category = ? "
            "AND (LOWER(keywords_json) LIKE ? ESCAPE '\\' OR LOWER(title) LIKE ? ESCAPE '\\'"
            " OR LOWER(source_name) LIKE ? ESCAPE '\\') "
            "ORDER BY rank_order ASC, id DESC LIMIT ?",
            (cat, tag_pattern, query_pattern, query_pattern, max(20, int(limit or 250))),
        ).fetchall()
        if not final_rows:
            final_rows = conn.execute(
                "SELECT * FROM smart_curated_picks WHERE category = ? ORDER BY rank_order ASC, id DESC LIMIT 12",
                (cat,),
            ).fetchall()

    picks = []
    seen_titles = set()
    for row in final_rows:
        d = dict(row)
        norm_title = str(d.get("title") or "").strip().lower()
        if norm_title:
            if norm_title in seen_titles:
                continue
            seen_titles.add(norm_title)
        d["genres"] = smart_db._safe_json_loads(d.pop("genres_json", "[]"), [])
        d["keywords"] = smart_db._safe_json_loads(d.pop("keywords_json", "[]"), [])
        picks.append(d)
        if limit and len(picks) >= int(limit):
            break
    picks = _attach_library_matches(picks)
    return {"ok": True, "category": cat, "label": topic_label, "query": q, "picks": picks, "source_notices": scrape_notices}
