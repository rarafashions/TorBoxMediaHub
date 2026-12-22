"""Read-only film recommendations for Film Kurasi / Porn DB and Your Videos.

Four surfaces read from the rows that are already stored in SQLite:

* **Similar films** - weighted overlap of genre, director, cast, release year,
  and rating against one seed title.
* **Next to watch** - an unwatched queue ordered by the on-demand taste
  profile, rating, metadata completeness, and freshness.
* **Score explanation** - every item carries a short English reason list.
* **Taste profile** - top genres, directors, and cast from watched and
  high-rated Library rows, computed on demand and never stored per row.

Nothing in this module fetches a provider, crawls a catalogue, marks an item
watched, or writes to the database. A recommendation read can therefore never
change the catalog, move the crawl state, or spend an upstream quota.

Scores are deterministic: the same database snapshot always returns the same
order, with the score, rating, year, and title as explicit tie-breakers.
"""

import os
import re
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import curated_films
import database_manager as db

# A short cache keeps one detail sheet from re-reading the Library per panel
# while a watched toggle still shows up almost immediately (routes invalidate).
_CACHE_TTL_SECONDS = 20.0
_CACHE: Dict[str, Tuple[float, Any]] = {}
_CACHE_LOCK = threading.Lock()

LIMIT_DEFAULT = 12
LIMIT_MAX = 40

# Similarity weights. The sum is the divisor that turns points into a percent.
_SIMILAR_GENRE_POINTS = 3.0
_SIMILAR_DIRECTOR_POINTS = 2.0
_SIMILAR_CAST_POINTS = 2.0
_SIMILAR_YEAR_POINTS = 1.0
_SIMILAR_RATING_POINTS = 1.0
_SIMILAR_MAX_POINTS = (
    _SIMILAR_GENRE_POINTS
    + _SIMILAR_DIRECTOR_POINTS
    + _SIMILAR_CAST_POINTS
    + _SIMILAR_YEAR_POINTS
    + _SIMILAR_RATING_POINTS
)

# High-rating threshold for the taste basis: provider rating (0-10) or the
# user's own stars (0-5) both count as "rated highly".
_HIGH_RATING = 7.0
_HIGH_RATING_STAR = 4

_QUEUE_MAX_POINTS = 100.0
_PER_SERIES_LIMIT = 2

_VIDEO_SUFFIXES = frozenset({
    ".mp4", ".mkv", ".avi", ".mov", ".m4v", ".wmv", ".webm", ".ts", ".mpg", ".mpeg",
})

_CATEGORY_LABELS = {
    "general_movie": "Movies",
    "tv_show": "TV series",
    "anime": "Anime",
    "donghua": "Donghua",
    "indo": "Indonesian",
    "indo_movie": "Indonesian movie",
    "english_adult": "English adult",
    "jav": "JAV",
}


# --------------------------------------------------------------------------- #
# Cache and small helpers
# --------------------------------------------------------------------------- #


def invalidate() -> None:
    """Drop the snapshot cache after a watched/rating change."""
    with _CACHE_LOCK:
        _CACHE.clear()


def _cached(key: str, builder) -> Any:
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit and now - hit[0] < _CACHE_TTL_SECONDS:
            return hit[1]
    value = builder()
    with _CACHE_LOCK:
        _CACHE[key] = (time.monotonic(), value)
        if len(_CACHE) > 64:
            stale = sorted(_CACHE.items(), key=lambda entry: entry[1][0])[:16]
            for stale_key, _ in stale:
                _CACHE.pop(stale_key, None)
    return value


def parse_limit(raw: Any, default: int = LIMIT_DEFAULT, maximum: int = LIMIT_MAX) -> int:
    """Validate a ``limit`` query value; raises ``ValueError`` for bad input."""
    if raw is None or str(raw).strip() == "":
        return default
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        raise ValueError("limit")
    if value < 1 or value > maximum:
        raise ValueError("limit")
    return value


def _text(value: Any, limit: int = 400) -> str:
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


def _norm(value: Any) -> str:
    """Fold a genre, name, or title into a comparison key."""
    text = re.sub(r"[^0-9a-z]+", " ", str(value or "").casefold())
    return " ".join(text.split())


def _title_key(value: Any) -> str:
    """Title key that also drops a video extension (Library file names)."""
    text = str(value or "").strip()
    stem, extension = os.path.splitext(text)
    if extension.casefold() in _VIDEO_SUFFIXES:
        text = stem
    key = _norm(text)
    return key if len(key) >= 3 and any(char.isalpha() for char in key) else ""


def _join_names(names: Sequence[str]) -> str:
    rows = [str(name).strip() for name in names if str(name).strip()]
    if not rows:
        return ""
    if len(rows) == 1:
        return rows[0]
    if len(rows) == 2:
        return f"{rows[0]} and {rows[1]}"
    return ", ".join(rows[:-1]) + f", and {rows[-1]}"


def _runtime_label(seconds: Any) -> str:
    minutes = _as_int(round(_as_float(seconds) / 60.0)) if _as_float(seconds) > 0 else 0
    if minutes <= 0:
        return ""
    hours, rest = divmod(minutes, 60)
    if hours and rest:
        return f"{hours}h {rest}m"
    if hours:
        return f"{hours}h"
    return f"{rest}m"


def _row_genres(row: Dict[str, Any]) -> List[str]:
    values = row.get("genres")
    if not isinstance(values, (list, tuple)):
        return []
    return [str(value).strip() for value in values if str(value).strip()]


def _row_cast(row: Dict[str, Any]) -> List[str]:
    values: List[str] = []
    for field in ("cast", "actresses"):
        source = row.get(field)
        if not isinstance(source, (list, tuple)):
            continue
        for entry in source:
            # TMDb rows keep billings as objects (name/character/profile_url);
            # adult rows and older imports keep plain names.
            name = entry.get("name") if isinstance(entry, dict) else entry
            text = str(name or "").strip()
            if text:
                values.append(text)
    seen = set()
    out = []
    for name in values:
        key = _norm(name)
        if key and key not in seen:
            seen.add(key)
            out.append(name)
    return out


def _row_duration_seconds(row: Dict[str, Any]) -> int:
    seconds = _as_int(row.get("duration_sec"))
    if seconds > 0:
        return seconds
    # Library rows store runtime in minutes.
    return max(0, _as_int(row.get("runtime"))) * 60


def _metadata_completeness(row: Dict[str, Any], *, library: bool) -> float:
    checks = [
        bool(str(row.get("overview") or row.get("plot") or "").strip()),
        bool(str(row.get("director") or "").strip()),
        bool(_row_cast(row)),
        bool(_row_genres(row)),
        _row_duration_seconds(row) > 0,
    ]
    if library:
        checks.append(bool(row.get("has_poster")))
    else:
        checks.append(bool(str(row.get("poster_url") or "").strip()))
    return sum(1 for check in checks if check) / float(len(checks))


# --------------------------------------------------------------------------- #
# Snapshots (one read per cache window, never a write)
# --------------------------------------------------------------------------- #


def _media_rows() -> List[Dict[str, Any]]:
    return _cached(
        "media",
        lambda: db.query_media_items_for_recommendations(),
    )


def _curated_rows(category: str) -> List[Dict[str, Any]]:
    key = f"curated:{category}"
    return _cached(key, lambda: db.query_curated_films_by_category(category))


def _library_title_hits() -> Dict[str, Dict[str, Any]]:
    def build() -> Dict[str, Dict[str, Any]]:
        hits: Dict[str, Dict[str, Any]] = {}
        for row in _media_rows():
            key = _title_key(row.get("title"))
            if not key:
                continue
            entry = hits.setdefault(key, {"watched": False})
            if _as_int(row.get("is_watched")):
                entry["watched"] = True
        return hits

    return _cached("library-hits", build)


def _failed_playback_ids() -> set:
    """Ids whose latest playback/stream event failed (spec exclusion rule)."""

    def build() -> set:
        sql = (
            "SELECT DISTINCT e.media_id FROM media_process_events AS e "
            "JOIN (SELECT media_id, MAX(id) AS last_id FROM media_process_events "
            "WHERE stage IN ('playback', 'play', 'stream') GROUP BY media_id) AS latest "
            "ON latest.last_id = e.id WHERE e.status = 'failed'"
        )
        try:
            with db.get_connection() as conn:
                return {int(row[0]) for row in conn.execute(sql).fetchall()}
        except Exception:
            # Older snapshots may not have the event table yet.
            return set()

    return _cached("failed-playback", build)


def _reference_year(rows: Sequence[Dict[str, Any]]) -> int:
    years = [_as_int(row.get("year")) for row in rows]
    return max((year for year in years if year > 0), default=0)


# --------------------------------------------------------------------------- #
# Taste profile
# --------------------------------------------------------------------------- #


def _count_field(
    rows: Sequence[Dict[str, Any]], values_for, *, limit: int = 5
) -> List[Dict[str, Any]]:
    counts: Dict[str, int] = {}
    display: Dict[str, str] = {}
    for row in rows:
        seen = set()
        for value in values_for(row):
            key = _norm(value)
            if not key or key in seen:
                continue
            seen.add(key)
            counts[key] = counts.get(key, 0) + 1
            display.setdefault(key, _text(value, 120))
    ranked = sorted(counts.items(), key=lambda entry: (-entry[1], entry[0]))
    return [
        {"name": display[key], "count": count}
        for key, count in ranked[:limit]
    ]


def _build_taste_profile() -> Dict[str, Any]:
    rows = _media_rows()
    watched = [row for row in rows if _as_int(row.get("is_watched"))]
    high_rated = [
        row for row in rows
        if not _as_int(row.get("is_watched"))
        and (
            _as_float(row.get("rating")) >= _HIGH_RATING
            or _as_int(row.get("rating_star")) >= _HIGH_RATING_STAR
        )
    ]
    basis = watched + high_rated
    # The taste panel shows up to 10 per group; scoring still reads the top 5.
    top_genres = _count_field(basis, _row_genres, limit=10)
    top_directors = _count_field(
        basis,
        lambda row: [row.get("director")] if str(row.get("director") or "").strip() else [],
        limit=10,
    )
    top_cast = _count_field(basis, _row_cast, limit=10)
    favorite_categories = _count_field(
        basis,
        lambda row: [row.get("content_category")] if row.get("content_category") else [],
        limit=10,
    )
    band_order = ("9+", "7-8.9", "5-6.9", "Under 5", "Unrated")
    band_counts = {label: 0 for label in band_order}
    for row in basis:
        rating = _as_float(row.get("rating"))
        if rating <= 0:
            band_counts["Unrated"] += 1
        elif rating >= 9:
            band_counts["9+"] += 1
        elif rating >= 7:
            band_counts["7-8.9"] += 1
        elif rating >= 5:
            band_counts["5-6.9"] += 1
        else:
            band_counts["Under 5"] += 1
    rating_bands = [
        {"label": label, "count": band_counts[label]}
        for label in band_order
        if label != "Unrated" or band_counts[label]
    ]
    ratings = [_as_float(row.get("rating")) for row in basis if _as_float(row.get("rating")) > 0]
    durations = sorted(
        _row_duration_seconds(row) for row in basis if _row_duration_seconds(row) > 0
    )
    typical_duration = durations[len(durations) // 2] if durations else 0
    average_rating = round(sum(ratings) / len(ratings), 2) if ratings else 0.0

    if basis:
        summary = f"Taste profile from {len(basis)} titles"
        if top_genres:
            summary += ": " + _join_names([entry["name"] for entry in top_genres[:2]])
        parts = []
        if top_directors:
            parts.append(f"director {top_directors[0]['name']}")
        if typical_duration:
            parts.append(f"about {_runtime_label(typical_duration)}")
        if parts:
            summary += ("; " if top_genres else ": ") + ", ".join(parts)
        summary += "."
    else:
        summary = "Watch or rate a few titles to build a taste profile."

    return {
        "basis": {
            "watched": len(watched),
            "high_rated": len(high_rated),
            "titles": len(basis),
        },
        "top_genres": top_genres,
        "top_directors": top_directors,
        "top_cast": top_cast,
        "favorite_categories": [
            {
                "id": entry["name"],
                "label": _CATEGORY_LABELS.get(entry["name"], entry["name"]),
                "count": entry["count"],
            }
            for entry in favorite_categories
        ],
        "rating_bands": rating_bands,
        "avg_rating": average_rating,
        "typical_runtime_sec": typical_duration,
        "summary": summary,
    }


def taste_profile() -> Dict[str, Any]:
    """On-demand preference summary from watched and high-rated rows."""
    return _cached("taste", _build_taste_profile)


# --------------------------------------------------------------------------- #
# Similarity
# --------------------------------------------------------------------------- #


def _similarity(seed: Dict[str, Any], candidate: Dict[str, Any]) -> Tuple[int, List[str]]:
    """Weighted overlap score (0-100) plus short English explanations."""
    points = 0.0
    reasons: List[str] = []

    seed_genres = {_norm(genre): genre for genre in _row_genres(seed) if _norm(genre)}
    candidate_genres = {_norm(genre): genre for genre in _row_genres(candidate) if _norm(genre)}
    shared_genres = [seed_genres[key] for key in seed_genres if key in candidate_genres]
    if shared_genres:
        ratio = len(shared_genres) / float(min(len(seed_genres), len(candidate_genres)))
        points += _SIMILAR_GENRE_POINTS * min(ratio, 1.0)
        reasons.append("Shared genre: " + _join_names(shared_genres[:3]))

    seed_director = _norm(seed.get("director"))
    candidate_director = _norm(candidate.get("director"))
    same_director = bool(seed_director) and seed_director == candidate_director
    if same_director:
        points += _SIMILAR_DIRECTOR_POINTS
        reasons.append(f"Same director: {_text(seed.get('director'), 120)}")

    seed_cast = {_norm(name) for name in _row_cast(seed) if _norm(name)}
    candidate_cast = {_norm(name): name for name in _row_cast(candidate) if _norm(name)}
    shared_cast = [candidate_cast[key] for key in candidate_cast if key in seed_cast]
    if shared_cast:
        points += _SIMILAR_CAST_POINTS * min(len(shared_cast), 3) / 3.0
        reasons.append("Shared cast: " + _join_names(shared_cast[:3]))

    # A shared rating or decade alone is not a similarity signal: a candidate
    # must overlap on genre, director, or cast before the softer signals count.
    if not (shared_genres or same_director or shared_cast):
        return 0, []

    seed_year = _as_int(seed.get("year"))
    candidate_year = _as_int(candidate.get("year"))
    if seed_year and candidate_year:
        delta = abs(seed_year - candidate_year)
        if delta <= 20:
            points += _SIMILAR_YEAR_POINTS * (1.0 - delta / 20.0)
            if delta <= 5:
                reasons.append(f"Close release year: {candidate_year}")

    rating = _as_float(candidate.get("rating"))
    if rating > 0:
        points += _SIMILAR_RATING_POINTS * min(rating, 10.0) / 10.0
        if rating >= 7.5:
            reasons.append(f"Strong rating: {rating:.1f}")

    if points <= 0:
        return 0, []
    score = int(round(100 * min(points, _SIMILAR_MAX_POINTS) / _SIMILAR_MAX_POINTS))
    return min(score, 100), reasons[:4]


def _rank_scored(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    items.sort(
        key=lambda item: (
            -int(item.get("score") or 0),
            -_as_float(item.get("rating")),
            -_as_int(item.get("year")),
            str(item.get("title") or "").casefold(),
        )
    )
    return items


# --------------------------------------------------------------------------- #
# Public item shapes
# --------------------------------------------------------------------------- #


def _curated_public(
    row: Dict[str, Any], hits: Dict[str, Dict[str, Any]]
) -> Optional[Dict[str, Any]]:
    """API item for one curated row; ``None`` when the sub id is unknown."""
    try:
        sub = curated_films.sub_definition(row.get("sub_category"))
    except curated_films.CuratedFeedError:
        return None
    item = curated_films._db_row_to_item(sub, row)
    key = _title_key(item.get("title"))
    hit = hits.get(key) or {}
    return {
        "id": item["id"],
        "feed": item["feed"],
        "title": item["title"],
        "year": item["year"],
        "poster_url": item.get("poster_url") or item.get("thumb") or "",
        "thumb": item.get("thumb") or item.get("poster_url") or "",
        "rating": item.get("rating") or 0.0,
        "genres": list(item.get("genres") or [])[:6],
        "duration_sec": item.get("duration_sec") or 0,
        "category": item.get("category") or "general_movie",
        "media_type": "movie",
        "site_label": item.get("site_label") or "Curated",
        "in_library": bool(hit),
        "watched": bool(hit.get("watched")),
    }


def _media_public(row: Dict[str, Any]) -> Dict[str, Any]:
    media_id = _as_int(row.get("id"))
    has_poster = bool(row.get("has_poster"))
    return {
        "id": media_id,
        "title": _text(row.get("title") or "Untitled", 300),
        "series_title": _text(row.get("series_title"), 300),
        "year": _as_int(row.get("year")),
        "rating": round(_as_float(row.get("rating")), 2),
        "runtime": _as_int(row.get("runtime")),
        "content_category": str(row.get("content_category") or ""),
        "season_num": row.get("season_num"),
        "episode_num": row.get("episode_num"),
        "has_poster": has_poster,
        "poster": f"/api/media/{media_id}/poster" if has_poster else "",
        "watched": bool(_as_int(row.get("is_watched"))),
    }


# --------------------------------------------------------------------------- #
# Public surfaces
# --------------------------------------------------------------------------- #


def curated_similar(
    sub_id: Any, film_key: Any, *, limit: int = LIMIT_DEFAULT
) -> Dict[str, Any]:
    """Similar films from the same catalog category (Porn DB / Film Kurasi)."""
    sub = curated_films.sub_definition(sub_id)
    key = str(film_key or "").strip()
    if not key:
        raise curated_films.CuratedFeedError("Invalid movie item.", 400)
    row = db.get_curated_film(sub["id"], key)
    if not row:
        # Deliberately no ensure_sub(): a recommendation read never crawls.
        raise curated_films.CuratedFeedError("Movie item not found. Reload the feed.", 404)
    seed = curated_films._db_row_to_item(sub, row)
    seed_title_key = _title_key(seed.get("title"))
    hits = _library_title_hits()

    items: List[Dict[str, Any]] = []
    for candidate_row in _curated_rows(sub["category"]):
        if str(candidate_row.get("film_key") or "") == key:
            continue
        if seed_title_key and _title_key(candidate_row.get("title")) == seed_title_key:
            continue
        score, reasons = _similarity(seed, candidate_row)
        if score <= 0:
            continue
        item = _curated_public(candidate_row, hits)
        if not item:
            continue
        item["score"] = score
        item["reasons"] = reasons
        items.append(item)

    _rank_scored(items)
    return {
        "ok": True,
        "scope": "curated",
        "sub": sub["id"],
        "seed": {
            "id": seed.get("id"),
            "title": seed.get("title"),
            "year": seed.get("year"),
        },
        "items": items[:limit],
        "count": len(items),
    }


def curated_next_to_watch(sub_id: Any, *, limit: int = LIMIT_DEFAULT) -> Dict[str, Any]:
    """Unwatched queue over the same catalog category, scored locally."""
    sub = curated_films.sub_definition(sub_id)
    rows = _curated_rows(sub["category"])
    hits = _library_title_hits()
    taste = taste_profile()
    # Scoring keeps the original top-5 affinity set; the payload exposes up to
    # 10 entries per group for the taste panels.
    genre_keys = {_norm(entry["name"]) for entry in (taste.get("top_genres") or [])[:5]}
    director_keys = {_norm(entry["name"]) for entry in (taste.get("top_directors") or [])[:5]}
    cast_keys = {_norm(entry["name"]) for entry in (taste.get("top_cast") or [])[:5]}
    reference = _reference_year(rows)

    items: List[Dict[str, Any]] = []
    for row in rows:
        title_key = _title_key(row.get("title"))
        if title_key and (hits.get(title_key) or {}).get("watched"):
            continue
        item = _curated_public(row, hits)
        if not item:
            continue
        score, reasons = _queue_score(
            row, taste, genre_keys, director_keys, cast_keys, reference, library=False
        )
        item["score"] = score
        item["reasons"] = reasons or ["In the curated catalog"]
        items.append(item)

    _rank_scored(items)
    return {
        "ok": True,
        "scope": "curated",
        "sub": sub["id"],
        "items": items[:limit],
        "count": len(items),
        "taste": {"summary": taste.get("summary") or ""},
    }


def media_similar(media_id: int, *, limit: int = LIMIT_DEFAULT) -> Dict[str, Any]:
    """Similar titles inside one Library category, excluding the seed itself."""
    if int(media_id) <= 0:
        raise LookupError("Media not found.")
    seed = db.get_media_item(int(media_id))
    if not seed:
        raise LookupError("Media not found.")
    category = str(seed.get("content_category") or "")
    seed_title_key = _title_key(seed.get("title"))

    items: List[Dict[str, Any]] = []
    for row in _media_rows():
        if _as_int(row.get("id")) == int(media_id):
            continue
        if seed_title_key and _title_key(row.get("title")) == seed_title_key:
            continue
        if category and str(row.get("content_category") or "") != category:
            continue
        score, reasons = _similarity(seed, row)
        if score <= 0:
            continue
        item = _media_public(row)
        item["score"] = score
        item["reasons"] = reasons
        items.append(item)

    _rank_scored(items)
    return {
        "ok": True,
        "scope": "media",
        "seed": {"id": int(media_id), "title": seed.get("title") or ""},
        "items": items[:limit],
        "count": len(items),
    }


def _media_has_source(row: Dict[str, Any]) -> bool:
    """A row without a stream, local file, or cloud handle cannot be played."""
    if str(row.get("stream_url") or "").strip():
        return True
    if str(row.get("file_path") or "").strip():
        return True
    return str(row.get("source_type") or "") == "cloud"


def media_next_to_watch(*, limit: int = LIMIT_DEFAULT) -> Dict[str, Any]:
    """Unwatched, unstarted Library rows ordered by the local taste profile."""
    rows = _media_rows()
    taste = taste_profile()
    genre_keys = {_norm(entry["name"]) for entry in (taste.get("top_genres") or [])[:5]}
    director_keys = {_norm(entry["name"]) for entry in (taste.get("top_directors") or [])[:5]}
    cast_keys = {_norm(entry["name"]) for entry in (taste.get("top_cast") or [])[:5]}
    reference = _reference_year(rows)
    failed = _failed_playback_ids()

    items: List[Dict[str, Any]] = []
    series_counts: Dict[str, int] = {}
    for row in rows:
        media_id = _as_int(row.get("id"))
        if _as_int(row.get("is_watched")):
            continue
        # In-progress titles live in the Continue watching rail, not this queue.
        if _as_int(row.get("watch_position_sec")) > 0:
            continue
        if media_id in failed or not _media_has_source(row):
            continue
        series_key = _norm(row.get("series_title") or row.get("title"))
        if series_key and series_counts.get(series_key, 0) >= _PER_SERIES_LIMIT:
            continue
        item = _media_public(row)
        score, reasons = _queue_score(
            row, taste, genre_keys, director_keys, cast_keys, reference, library=True
        )
        if not reasons:
            # A row with nothing to recommend on still queues, but behind the
            # rows that carry a real genre, director, cast, or rating signal.
            reasons = ["Ready in your Library"]
        item["score"] = score
        item["reasons"] = reasons
        items.append(item)
        if series_key:
            series_counts[series_key] = series_counts.get(series_key, 0) + 1

    _rank_scored(items)
    return {
        "ok": True,
        "scope": "media",
        "items": items[:limit],
        "count": len(items),
        "taste": {"summary": taste.get("summary") or ""},
    }


def _queue_score(
    item: Dict[str, Any],
    taste: Dict[str, Any],
    genre_keys: set,
    director_keys: set,
    cast_keys: set,
    reference_year: int,
    *,
    library: bool,
) -> Tuple[int, List[str]]:
    """Next-to-watch score: taste affinity, rating, fit, metadata, freshness."""
    points = 0.0
    reasons: List[str] = []

    shared_genres = [genre for genre in _row_genres(item) if _norm(genre) in genre_keys]
    if shared_genres:
        points += min(len(shared_genres), 2) * 15.0
        reasons.append("Genre you watch: " + _join_names(shared_genres[:2]))

    director = str(item.get("director") or "").strip()
    if director and _norm(director) in director_keys:
        points += 20.0
        reasons.append(f"Director you follow: {_text(director, 120)}")

    shared_cast = [name for name in _row_cast(item) if _norm(name) in cast_keys]
    if shared_cast:
        points += min(len(shared_cast), 2) * 7.5
        reasons.append("Cast you follow: " + _join_names(shared_cast[:2]))

    rating = _as_float(item.get("rating"))
    if rating > 0:
        points += 25.0 * min(rating, 10.0) / 10.0
        if rating >= 7.5:
            reasons.append(f"High rating: {rating:.1f}")

    duration = _row_duration_seconds(item)
    typical = _as_int(taste.get("typical_runtime_sec"))
    if duration > 0 and typical > 0:
        fit = max(0.0, 1.0 - abs(duration - typical) / float(typical))
        points += 10.0 * fit
        if fit >= 0.6:
            reasons.append(f"Close to your usual length: {_runtime_label(duration)}")

    points += 10.0 * _metadata_completeness(item, library=library)

    year = _as_int(item.get("year"))
    if year and reference_year and reference_year - year <= 2:
        points += 5.0
        reasons.append(f"Recent release: {year}")

    return min(100, int(round(points))), reasons[:4]
