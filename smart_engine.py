"""Local-only smart recommendation engine.

The engine reads behaviour that is already stored by the app:

- ``media_items`` category, genres, studio, cast, rating and watch progress;
- ``library_search_history`` (search intent);
- ``classification_learned_rules`` (explicit manual classification fixes).

It never calls a provider, never writes to the database and never receives a
browser-supplied URL.  Output is deterministic and explainable: every card can
say which category, genre, studio or search term caused it to be recommended.

The classifier itself learns folder/studio/code patterns from manual
classification (``classification_learned_rules``); this module only turns the
same local signals into *interest* affinities.  Recommendation and
classification stay separate so a taste signal can never change a category.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import adult_registry
import database_manager as db

CACHE_TTL_SECONDS = 60
DEFAULT_LIMIT = 12
MAX_LIMIT = 24
MAX_SEARCH_ROWS = 80
MAX_RULES = 300
MAX_GENRES_PER_ITEM = 8

ADULT_CATEGORIES = frozenset({"jav", "english_adult", "indo"})
SERIES_CATEGORIES = frozenset({"tv_show", "anime", "donghua"})

CATEGORY_LABELS: Dict[str, str] = {
    "general_movie": "Film",
    "tv_show": "Serial",
    "anime": "Anime",
    "donghua": "Donghua",
    "jav": "JAV",
    "english_adult": "English Adult",
    "indo": "Indo",
    "indo_movie": "Film Indo",
    "uncategorized": "Belum diklasifikasi",
}

# Tags that describe encoding rather than taste.  They must never become a
# favourite genre just because every release carries them.
_GENERIC_TAGS = frozenset(
    {
        "1080p", "720p", "2160p", "480p", "4k", "8k", "hd", "sd", "uhd",
        "hevc", "x264", "x265", "h264", "h265", "10bit", "8bit", "webdl",
        "web-dl", "webrip", "bluray", "bdrip", "dvdrip", "aac", "ac3", "dts",
        "hdr", "hdr10", "dual audio", "multi", "sub", "subs", "esub",
        "uncensored", "censored", "full hd", "fullhd",
    }
)

_PROFILE_CACHE: Dict[str, Any] = {"at": 0.0, "profile": None}
_PROFILE_LOCK = threading.Lock()


def _norm(value: Any) -> str:
    return " ".join(str(value or "").split()).casefold()


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_list(value: Any) -> List[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    rows: List[str] = []
    for entry in value:
        text = " ".join(str(entry or "").split())[:80]
        if text:
            rows.append(text)
    return rows


def _parse_datetime(value: Any) -> Optional[datetime]:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return parsed


def _bump(store: Dict[str, Dict[str, Any]], display: Any, weight: float) -> None:
    name = " ".join(str(display or "").split())[:80]
    key = _norm(name)
    if len(key) < 2 or key in _GENERIC_TAGS:
        return
    row = store.get(key)
    if row is None:
        row = {"name": name, "score": 0.0, "count": 0}
        store[key] = row
    row["score"] += max(0.0, float(weight))
    row["count"] += 1


def _finalize(store: Dict[str, Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
    rows = list(store.values())
    if not rows:
        return []
    max_score = max((row["score"] for row in rows), default=0.0) or 1.0
    rows.sort(
        key=lambda row: (-row["score"], -row["count"], row["name"].casefold())
    )
    return [
        {
            "name": row["name"],
            "score": round(row["score"] / max_score * 100.0, 1),
            "count": int(row["count"]),
        }
        for row in rows[: max(1, int(limit))]
    ]


def _engagement(item: Dict[str, Any], now: datetime) -> float:
    """Weight one library row by explicit and implicit interest."""
    weight = 1.0
    watched = bool(_as_int(item.get("is_watched")))
    position = max(0, _as_int(item.get("watch_position_sec")))
    if watched:
        weight += 3.0
    elif position > 5:
        weight += 1.5
    star = min(5, max(0, _as_int(item.get("rating_star"))))
    weight += star * 0.6
    rating = min(10.0, max(0.0, _as_float(item.get("rating"))))
    weight += rating * 0.12
    if _as_list(item.get("playlist_names")):
        weight += 1.0
    last_watched = _parse_datetime(item.get("last_watched_at"))
    if last_watched is not None:
        age_days = max(0.0, (now - last_watched).total_seconds() / 86400.0)
        if age_days <= 14:
            weight += 1.5
        elif age_days <= 60:
            weight += 0.7
    return weight


def build_profile(
    items: Sequence[Dict[str, Any]],
    searches: Sequence[Dict[str, Any]] = (),
    learned_rules: Sequence[Dict[str, Any]] = (),
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Build an explainable affinity profile from local rows (pure function)."""
    now = now or datetime.now()
    rows = [item for item in items if isinstance(item, dict)]
    categories: Dict[str, Dict[str, Any]] = {}
    genres: Dict[str, Dict[str, Any]] = {}
    studios: Dict[str, Dict[str, Any]] = {}
    performers: Dict[str, Dict[str, Any]] = {}
    adult_categories: Dict[str, Dict[str, Any]] = {}
    adult_genres: Dict[str, Dict[str, Any]] = {}
    adult_studios: Dict[str, Dict[str, Any]] = {}
    adult_performers: Dict[str, Dict[str, Any]] = {}
    adult_text: List[str] = []
    engagement_total = 0.0
    watched = in_progress = rated = playlist_items = 0

    for item in rows:
        category = _norm(item.get("content_category")) or "uncategorized"
        weight = _engagement(item, now)
        engagement_total += weight
        if _as_int(item.get("is_watched")):
            watched += 1
        elif _as_int(item.get("watch_position_sec")) > 5:
            in_progress += 1
        if _as_int(item.get("rating_star")) > 0:
            rated += 1
        if _as_list(item.get("playlist_names")):
            playlist_items += 1

        if category != "uncategorized":
            _bump(categories, category, weight)
            if category in ADULT_CATEGORIES:
                _bump(adult_categories, category, weight)

        studio = " ".join(str(item.get("studio") or "").split())[:80]
        if studio:
            _bump(studios, studio, weight)
            if category in ADULT_CATEGORIES:
                _bump(adult_studios, studio, weight)

        item_genres = _as_list(item.get("genres"))[:MAX_GENRES_PER_ITEM]
        for genre in item_genres:
            _bump(genres, genre, weight)
            if category in ADULT_CATEGORIES:
                _bump(adult_genres, genre, weight)

        for performer in _as_list(item.get("actresses"))[:8]:
            _bump(performers, performer, weight)
            if category in ADULT_CATEGORIES:
                _bump(adult_performers, performer, weight)

        if category in ADULT_CATEGORIES:
            adult_text.append(
                " ".join(
                    [
                        str(item.get("title") or ""),
                        str(item.get("file_name") or ""),
                        str(item.get("series_title") or ""),
                        str(item.get("studio") or ""),
                        " ".join(item_genres),
                        " ".join(_as_list(item.get("actresses"))),
                        str(item.get("parent_name") or ""),
                    ]
                ).casefold()
            )

    keyword_store: Dict[str, Dict[str, Any]] = {}
    adult_keywords: Dict[str, Dict[str, Any]] = {}
    adult_haystack = " ".join(adult_text)
    for row in list(searches)[:MAX_SEARCH_ROWS]:
        if not isinstance(row, dict):
            continue
        keyword = " ".join(str(row.get("keyword") or "").split())[:80]
        key = _norm(keyword)
        if len(key) < 2:
            continue
        count = max(1, min(50, _as_int(row.get("search_count"), 1)))
        existing = keyword_store.get(key)
        if existing is None:
            keyword_store[key] = {"name": keyword, "score": float(count), "count": count}
        else:
            existing["score"] += count
            existing["count"] += count
        if adult_haystack and key in adult_haystack:
            adult_keywords.setdefault(
                key,
                {"name": keyword, "score": float(count), "count": count},
            )

    manual_rules = 0
    for rule in list(learned_rules)[:MAX_RULES]:
        if not isinstance(rule, dict):
            continue
        category = _norm(rule.get("category"))
        if category not in CATEGORY_LABELS or category == "uncategorized":
            continue
        hits = max(1, min(100, _as_int(rule.get("hit_count"), 1)))
        manual_rules += 1
        _bump(categories, category, 0.5 * hits)
        if category in ADULT_CATEGORIES:
            _bump(adult_categories, category, 0.5 * hits)
        if _norm(rule.get("rule_type")) == "studio":
            pattern = " ".join(str(rule.get("pattern") or "").split())[:80]
            if pattern:
                _bump(studios, pattern, 0.4 * hits)
                if category in ADULT_CATEGORIES:
                    _bump(adult_studios, pattern, 0.4 * hits)

    profile = {
        "generated_at": now.isoformat(timespec="seconds"),
        "signals": {
            "items": len(rows),
            "watched": watched,
            "in_progress": in_progress,
            "rated": rated,
            "playlist_items": playlist_items,
            "searches": len(keyword_store),
            "learned_rules": manual_rules,
            "engagement_weight": round(engagement_total, 2),
        },
        "favorite_categories": _finalize(categories, 6),
        "favorite_genres": _finalize(genres, 10),
        "favorite_studios": _finalize(studios, 10),
        "favorite_performers": _finalize(performers, 10),
        "keywords": _finalize(keyword_store, 10),
        "adult": {
            "count": len(adult_text),
            "favorite_categories": _finalize(adult_categories, 4),
            "favorite_genres": _finalize(adult_genres, 10),
            "favorite_studios": _finalize(adult_studios, 8),
            "favorite_performers": _finalize(adult_performers, 8),
            "keywords": _finalize(adult_keywords, 8),
        },
    }
    return profile


def get_profile(force: bool = False) -> Dict[str, Any]:
    """Return the cached profile for the current local library."""
    now = time.time()
    if not force:
        with _PROFILE_LOCK:
            cached = _PROFILE_CACHE.get("profile")
            if cached is not None and now - float(_PROFILE_CACHE.get("at") or 0) < CACHE_TTL_SECONDS:
                return cached
    items = db.query_media_items(playlist_scope="all", sort_by="newest")
    profile = build_profile(
        items,
        searches=db.get_library_search_history(MAX_SEARCH_ROWS),
        learned_rules=db.get_learned_classification_rules(limit=MAX_RULES),
    )
    with _PROFILE_LOCK:
        _PROFILE_CACHE["at"] = time.time()
        _PROFILE_CACHE["profile"] = profile
    return profile


def clear_cache() -> None:
    with _PROFILE_LOCK:
        _PROFILE_CACHE["at"] = 0.0
        _PROFILE_CACHE["profile"] = None


def profile_public(profile: Dict[str, Any]) -> Dict[str, Any]:
    """Return only the affinity summary that the browser needs."""
    adult = profile.get("adult") or {}
    return {
        "generated_at": profile.get("generated_at") or "",
        "signals": profile.get("signals") or {},
        "favorite_categories": profile.get("favorite_categories") or [],
        "favorite_genres": profile.get("favorite_genres") or [],
        "favorite_studios": profile.get("favorite_studios") or [],
        "favorite_performers": profile.get("favorite_performers") or [],
        "keywords": profile.get("keywords") or [],
        "adult": {
            "count": int(adult.get("count") or 0),
            "favorite_categories": adult.get("favorite_categories") or [],
            "favorite_genres": adult.get("favorite_genres") or [],
            "favorite_studios": adult.get("favorite_studios") or [],
            "favorite_performers": adult.get("favorite_performers") or [],
            "keywords": adult.get("keywords") or [],
        },
    }


def _maps(profile: Dict[str, Any]) -> Tuple[Dict[str, float], Dict[str, float], Dict[str, float]]:
    categories = {_norm(row.get("name")): float(row.get("score") or 0) for row in profile.get("favorite_categories") or []}
    genres = {_norm(row.get("name")): float(row.get("score") or 0) for row in profile.get("favorite_genres") or []}
    studios = {_norm(row.get("name")): float(row.get("score") or 0) for row in profile.get("favorite_studios") or []}
    return categories, genres, studios


def _keyword_rows(profile: Dict[str, Any]) -> List[Tuple[str, int]]:
    rows = []
    for row in profile.get("keywords") or []:
        key = _norm(row.get("name"))
        if key:
            rows.append((key, max(1, _as_int(row.get("count"), 1))))
    return rows


def _safe_card(item: Dict[str, Any], score: float, reason: str) -> Dict[str, Any]:
    card = dict(item)
    card.pop("stream_url", None)
    card["smart_score"] = round(float(score), 3)
    card["smart_reason"] = reason
    return card


def _item_text(item: Dict[str, Any]) -> str:
    return " ".join(
        [
            str(item.get("title") or ""),
            str(item.get("file_name") or ""),
            str(item.get("series_title") or ""),
            str(item.get("studio") or ""),
            " ".join(_as_list(item.get("genres"))),
            " ".join(_as_list(item.get("actresses"))),
            str(item.get("parent_name") or ""),
        ]
    ).casefold()


def recommend_library(
    profile: Dict[str, Any],
    items: Sequence[Dict[str, Any]],
    limit: int = DEFAULT_LIMIT,
    category: str = "",
    genre: str = "",
    studio: str = "",
) -> List[Dict[str, Any]]:
    """Rank unwatched/unstarted library rows against the affinity profile."""
    categories, genre_scores, studio_scores = _maps(profile)
    keywords = _keyword_rows(profile)
    wanted_category = _norm(category)
    wanted_genre = _norm(genre)
    wanted_studio = _norm(studio)
    ranked: List[Tuple[float, str, Dict[str, Any]]] = []
    for item in items:
        if not isinstance(item, dict) or not item.get("title"):
            continue
        if _as_int(item.get("is_watched")) or _as_int(item.get("watch_position_sec")) > 5:
            continue
        item_category = _norm(item.get("content_category"))
        item_genres = [_norm(entry) for entry in _as_list(item.get("genres"))]
        item_studio = _norm(item.get("studio"))
        if wanted_category and item_category != wanted_category:
            continue
        if wanted_genre and wanted_genre not in item_genres:
            continue
        if wanted_studio and item_studio != wanted_studio:
            continue

        score = 0.0
        reasons: List[Tuple[float, str]] = []
        category_score = categories.get(item_category, 0.0)
        if category_score:
            score += category_score * 0.012
            reasons.append((category_score, f"Kategori {CATEGORY_LABELS.get(item_category, item_category)}"))
        genre_hits = sorted(
            ((genre_scores[name], name) for name in item_genres if genre_scores.get(name)),
            reverse=True,
        )[:3]
        for value, name in genre_hits:
            score += value * 0.007
        if genre_hits:
            reasons.append((genre_hits[0][0] * 1.4, f"Genre {genre_hits[0][1].title()}"))
        studio_score = studio_scores.get(item_studio, 0.0)
        if studio_score:
            score += studio_score * 0.008
            reasons.append((studio_score, f"Studio {item.get('studio')}"))
        text = _item_text(item)
        keyword_hits = [(key, count) for key, count in keywords if key in text]
        for key, count in keyword_hits[:2]:
            score += 0.25 * min(3, count)
            reasons.append((0.25 * min(3, count), f"Pencarian {key}"))
        star = min(5, max(0, _as_int(item.get("rating_star"))))
        score += star * 0.05
        score += min(10.0, max(0.0, _as_float(item.get("rating")))) * 0.02
        if not reasons:
            score += 0.05
            reasons.append((0.05, "Baru di Library"))
        reasons.sort(key=lambda row: row[0], reverse=True)
        reason = " · ".join(dict.fromkeys(label for _weight, label in reasons[:2]))
        ranked.append((score, str(item.get("updated_at") or ""), _safe_card(item, score, reason)))

    # Stable tie-break: newest first when scores are equal.
    ranked.sort(key=lambda row: row[1], reverse=True)
    ranked.sort(key=lambda row: row[0], reverse=True)
    return _unique_cards(
        [row[2] for row in ranked],
        max(1, min(MAX_LIMIT, int(limit))),
    )


def home_payload(
    profile: Dict[str, Any],
    items: Sequence[Dict[str, Any]],
    limit: int = DEFAULT_LIMIT,
) -> Dict[str, Any]:
    """Build the home rail payload from the profile and the library rows."""
    limit = max(1, min(MAX_LIMIT, int(limit)))
    rails: List[Dict[str, Any]] = []
    for_you = recommend_library(profile, items, limit)
    if for_you:
        rails.append(
            {
                "id": "for_you",
                "title": "Untuk Anda",
                "note": "Dari kategori, genre, studio, rating, pencarian, dan klasifikasi manual.",
                "items": for_you,
            }
        )

    favourite_genres = profile.get("favorite_genres") or []
    if favourite_genres:
        genre = favourite_genres[0]["name"]
        rows = recommend_library(profile, items, limit, genre=genre)
        if rows:
            rails.append(
                {
                    "id": "favourite_genre",
                    "title": f"Karena Anda suka {genre}",
                    "note": "Genre paling sering muncul pada tontonan dan rating Anda.",
                    "items": rows,
                }
            )

    favourite_studios = profile.get("favorite_studios") or []
    if favourite_studios:
        studio = favourite_studios[0]["name"]
        rows = recommend_library(profile, items, limit, studio=studio)
        if rows:
            rails.append(
                {
                    "id": "favourite_studio",
                    "title": f"Dari {studio}",
                    "note": "Studio yang paling sering Anda tonton atau beri rating.",
                    "items": rows,
                }
            )

    favourite_categories = profile.get("favorite_categories") or []
    if favourite_categories:
        category = favourite_categories[0]["name"]
        rows = recommend_library(profile, items, limit, category=category)
        if rows:
            rails.append(
                {
                    "id": "favourite_category",
                    "title": f"Kategori favorit: {CATEGORY_LABELS.get(category, category)}",
                    "note": "Kategori dengan sinyal keterlibatan tertinggi.",
                    "items": rows,
                }
            )

    return {
        "profile": profile_public(profile),
        "rails": rails,
        "message": (
            ""
            if rails
            else "Smart Engine belum punya cukup sinyal. Tonton, beri rating, atau klasifikasi beberapa video lebih dulu."
        ),
    }


def _site_matches_studio(site: Dict[str, Any], studio_name: str) -> bool:
    studio = _norm(studio_name)
    if len(studio) < 2:
        return False
    candidates = [
        site.get("id"),
        site.get("label"),
        site.get("network"),
        *(site.get("aliases") or ()),
    ]
    for candidate in candidates:
        key = _norm(candidate)
        if not key:
            continue
        if studio == key:
            return True
        if len(key) >= 4 and (key in studio or studio in key):
            return True
    return False


def registry_site_for_studio(studio_name: Any) -> Optional[Dict[str, Any]]:
    """Return the public registry entry for an exact studio/site name."""
    wanted = _norm(studio_name)
    if len(wanted) < 2:
        return None
    for site in adult_registry.SITES:
        if _norm(site.get("label")) == wanted or any(
            _norm(alias) == wanted for alias in site.get("aliases") or ()
        ):
            return adult_registry.site_public(site)
    for site in adult_registry.SITES:
        if _site_matches_studio(site, studio_name):
            return adult_registry.site_public(site)
    return None


def adult_favorites(profile: Dict[str, Any], limit: int = 5) -> Dict[str, Any]:
    """Map favourite adult studios to registry sites, keeping reasons public."""
    adult = profile.get("adult") or {}
    studios = adult.get("favorite_studios") or []
    matched: Dict[str, Dict[str, Any]] = {}
    for row in studios:
        name = str(row.get("name") or "")
        if not name:
            continue
        for site in adult_registry.SITES:
            if not _site_matches_studio(site, name):
                continue
            public = adult_registry.site_public(site)
            score = float(row.get("score") or 0)
            current = matched.get(public["id"])
            if current is None or score > current["score"]:
                matched[public["id"]] = {
                    **public,
                    "score": round(score, 1),
                    "reason": f"Studio favorit: {name}",
                }
    sites = sorted(
        matched.values(),
        key=lambda row: (-row["score"], row["label"].casefold()),
    )[: max(1, min(8, int(limit)))]
    return {
        "sites": sites,
        "tags": adult.get("favorite_genres") or [],
        "performers": adult.get("favorite_performers") or [],
        "keywords": adult.get("keywords") or [],
        "categories": adult.get("favorite_categories") or [],
        "has_signals": bool(adult.get("count")),
    }


def adult_preferences(profile: Dict[str, Any]) -> Optional[Dict[str, List[str]]]:
    """Compact preference object for Smart Indo Finder ranking."""
    favorites = adult_favorites(profile, limit=5)
    if not favorites["has_signals"]:
        return None
    return {
        "genres": [row.get("name") for row in favorites.get("tags") or [] if row.get("name")],
        "studios": [row.get("label") for row in favorites.get("sites") or [] if row.get("label")],
        "performers": [row.get("name") for row in favorites.get("performers") or [] if row.get("name")],
        "keywords": [row.get("name") for row in favorites.get("keywords") or [] if row.get("name")],
    }


def _catalog_reason(score: float, reasons: List[Tuple[float, str]]) -> str:
    if not reasons:
        return ""
    reasons.sort(key=lambda row: row[0], reverse=True)
    return " · ".join(dict.fromkeys(label for _weight, label in reasons[:2]))


def rank_catalog_items(
    items: Sequence[Dict[str, Any]],
    profile: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Stable personalisation for ThePornDB catalog rows.

    Catalog rows carry ``tags``, ``performers``, ``site`` and ``network`` but no
    library id, so this ranker only needs the adult affinity profile.  Rows that
    match nothing keep their upstream order.
    """
    adult = profile.get("adult") or {}
    tag_scores = {_norm(row.get("name")): float(row.get("score") or 0) for row in adult.get("favorite_genres") or []}
    studio_scores = {_norm(row.get("name")): float(row.get("score") or 0) for row in adult.get("favorite_studios") or []}
    performer_scores = {_norm(row.get("name")): float(row.get("score") or 0) for row in adult.get("favorite_performers") or []}
    keywords = [(str(row.get("name") or "").strip(), _as_int(row.get("count"), 1)) for row in adult.get("keywords") or []]
    keywords = [(key, count) for key, count in keywords if len(key) >= 2]

    ranked: List[Tuple[float, int, Dict[str, Any]]] = []
    for index, raw in enumerate(items):
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        score = 0.0
        reasons: List[Tuple[float, str]] = []

        tag_hits = sorted(
            (
                (tag_scores[name], display)
                for name, display in ((_norm(tag), tag) for tag in _as_list(item.get("tags")))
                if tag_scores.get(name)
            ),
            reverse=True,
        )[:2]
        for value, display in tag_hits:
            score += 3.0 * (value / 100.0)
        if tag_hits:
            reasons.append((tag_hits[0][0], f"Tag {tag_hits[0][1]}"))

        performer_hits = [
            (performer_scores[_norm(name)], name)
            for name in _as_list(item.get("performers"))
            if performer_scores.get(_norm(name))
        ]
        if performer_hits:
            value, display = max(performer_hits)
            score += 4.0 * (value / 100.0)
            reasons.append((value, f"Pemain {display}"))

        site_names = [item.get("site"), item.get("site_label"), item.get("provider"), item.get("network")]
        best_site = 0.0
        best_name = ""
        for site_name in site_names:
            key = _norm(site_name)
            if not key:
                continue
            for studio_key, value in studio_scores.items():
                if key == studio_key or (len(studio_key) >= 4 and (studio_key in key or key in studio_key)):
                    if value > best_site:
                        best_site = value
                        best_name = str(site_name)
        if best_site:
            score += 3.0 * (best_site / 100.0)
            reasons.append((best_site, f"Studio {best_name}"))

        text = " ".join(
            [
                str(item.get("title") or ""),
                str(item.get("site") or ""),
                str(item.get("site_label") or ""),
                str(item.get("network") or ""),
                " ".join(_as_list(item.get("tags"))),
            ]
        ).casefold()
        keyword_hits = [(key, count) for key, count in keywords if key.casefold() in text]
        for key, count in keyword_hits[:2]:
            score += 0.5 * min(3, count)
            reasons.append((0.5 * min(3, count), f"Pencarian {key}"))

        item["smart_score"] = round(score, 3)
        item["smart_reason"] = _catalog_reason(score, reasons)
        ranked.append((score, index, item))

    ranked.sort(key=lambda row: (-row[0], row[1]))
    return [row[2] for row in ranked]


def _same_series(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    left = _norm(a.get("series_title") or a.get("title"))
    right = _norm(b.get("series_title") or b.get("title"))
    return bool(left and left == right)


def _dedupe_key(item: Dict[str, Any]) -> str:
    """Dedupe episodic rows per series and other rows per title+year."""
    title = _norm(item.get("title") or item.get("file_name"))
    if not title:
        return ""
    if _norm(item.get("content_category")) in SERIES_CATEGORIES:
        return "series:" + _norm(item.get("series_title") or item.get("title"))
    return "title:" + title + ":" + str(_as_int(item.get("year")))


def _unique_cards(cards: Sequence[Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
    """Keep at most one card per series or per title+year."""
    selected: List[Dict[str, Any]] = []
    seen = set()
    for card in cards:
        if len(selected) >= limit:
            break
        key = _dedupe_key(card)
        if key:
            if key in seen:
                continue
            seen.add(key)
        selected.append(card)
    return selected


def related_items(
    seed: Dict[str, Any],
    items: Sequence[Dict[str, Any]],
    limit: int = DEFAULT_LIMIT,
    adult_only: Optional[bool] = None,
) -> List[Dict[str, Any]]:
    """Score related library titles by genre, cast, studio, category and year."""
    if not isinstance(seed, dict) or not seed.get("id"):
        return []
    seed_id = _as_int(seed.get("id"))
    seed_category = _norm(seed.get("content_category"))
    if adult_only is None:
        adult_only = seed_category in ADULT_CATEGORIES
    seed_genres = {_norm(entry) for entry in _as_list(seed.get("genres")) if _norm(entry)}
    seed_cast = {_norm(entry) for entry in _as_list(seed.get("actresses")) if _norm(entry)}
    seed_studio = _norm(seed.get("studio"))
    seed_year = _as_int(seed.get("year"))
    ranked: List[Tuple[float, Dict[str, Any]]] = []
    for candidate in items:
        if not isinstance(candidate, dict) or not candidate.get("title"):
            continue
        if _as_int(candidate.get("id")) == seed_id:
            continue
        category = _norm(candidate.get("content_category"))
        if adult_only and category not in ADULT_CATEGORIES:
            continue
        if not adult_only and category in ADULT_CATEGORIES:
            continue
        if _same_series(seed, candidate):
            continue
        candidate_genres = {_norm(entry) for entry in _as_list(candidate.get("genres")) if _norm(entry)}
        candidate_cast = {_norm(entry) for entry in _as_list(candidate.get("actresses")) if _norm(entry)}
        shared_genres = sorted(seed_genres & candidate_genres)
        shared_cast = sorted(seed_cast & candidate_cast)
        score = 0.0
        reasons: List[Tuple[float, str]] = []
        if shared_genres:
            score += min(2, len(shared_genres)) * 2.0
            reasons.append((min(2, len(shared_genres)) * 2.0, f"Genre {shared_genres[0].title()}"))
        if shared_cast:
            score += min(2, len(shared_cast)) * 2.5
            reasons.append((min(2, len(shared_cast)) * 2.5, f"Pemain {shared_cast[0].title()}"))
        candidate_studio = _norm(candidate.get("studio"))
        if seed_studio and candidate_studio == seed_studio:
            score += 2.5
            reasons.append((2.5, f"Studio {candidate.get('studio')}"))
        if seed_category and category == seed_category:
            score += 0.75
            if not reasons:
                reasons.append((0.75, f"Kategori {CATEGORY_LABELS.get(category, category)}"))
        candidate_year = _as_int(candidate.get("year"))
        if seed_year and candidate_year and abs(seed_year - candidate_year) <= 3:
            score += 0.4
        if _as_int(candidate.get("is_watched")):
            score -= 0.25
        if score < 1.5:
            continue
        reasons.sort(key=lambda row: row[0], reverse=True)
        reason = " · ".join(dict.fromkeys(label for _weight, label in reasons[:2]))
        ranked.append((score, _safe_card(candidate, score, reason)))
    ranked.sort(key=lambda row: row[0], reverse=True)
    return _unique_cards(
        [card for _score, card in ranked],
        max(1, min(MAX_LIMIT, int(limit))),
    )


def related_for_media(media_id: int, limit: int = DEFAULT_LIMIT) -> List[Dict[str, Any]]:
    seed = db.get_media_item(int(media_id))
    if not seed:
        return []
    items = db.query_media_items(playlist_scope="all", sort_by="newest")
    return related_items(seed, items, limit=limit)


def catalog_related_plan(seed: Dict[str, Any]) -> Dict[str, Any]:
    """Describe the ThePornDB lookups that can enrich a library item.

    The plan contains only metadata derived from the local seed (title, tags,
    performers, studio).  The caller performs the read-only catalog request, so
    this module still never talks to an upstream provider.
    """
    if not isinstance(seed, dict):
        return {"enabled": False, "content": "", "queries": [], "site": None, "seed_title": ""}
    category = _norm(seed.get("content_category"))
    if category not in ADULT_CATEGORIES:
        return {"enabled": False, "content": "", "queries": [], "site": None, "seed_title": ""}
    site = registry_site_for_studio(seed.get("studio"))
    queries: List[Dict[str, str]] = []
    for tag in _as_list(seed.get("genres"))[:2]:
        queries.append({"query": tag, "reason": f"Tag {tag}", "kind": "tag"})
    for performer in _as_list(seed.get("actresses"))[:1]:
        queries.append({"query": performer, "reason": f"Pemain {performer}", "kind": "performer"})
    if not queries and site is not None:
        queries.append({"query": "", "reason": f"Studio {site['label']}", "kind": "site"})
    return {
        "enabled": bool(queries),
        "content": "jav" if category == "jav" else "english_adult",
        "queries": queries[:3],
        "site": site,
        "seed_title": str(seed.get("title") or "").strip(),
    }