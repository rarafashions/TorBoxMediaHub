"""User Taste & Pattern Learning Engine for Smart News AI Agent."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import database_manager as db
import smart_news_db as smart_db
from taste_stopwords import ID_STOPWORDS

_STOPWORDS = {
    # English conversational & query filler
    "the", "and", "for", "with", "from", "that", "this", "movie", "movies",
    "film", "films", "best", "top", "list", "show", "find", "adult", "video",
    "videos", "starring", "featuring", "projects", "project", "television",
    "series", "recent", "new", "latest", "only", "focus", "based", "about",
    "into", "like", "similar", "good", "great", "high", "rated", "not", "all",
    "library", "watch", "watching", "recommend", "recommended", "curated",
    # Generic media tokens
    "jav", "xxx", "1080p", "2160p", "4k", "web", "rip", "bluray",
} | set(ID_STOPWORDS)


def _safe_list(raw: Any) -> List[str]:
    items: Any = raw
    if isinstance(raw, str):
        try:
            items = json.loads(raw)
        except Exception:
            return []
    if not isinstance(items, list):
        return []
    out: List[str] = []
    for x in items:
        if isinstance(x, dict):
            val = str(x.get("name") or x.get("title") or "").strip()
        else:
            val = str(x).strip()
        if val:
            out.append(val)
    return out


def _extract_tokens(text: str) -> List[str]:
    tokens = re.findall(r"[a-z0-9]{3,}", str(text or "").lower())
    return [t for t in tokens if t not in _STOPWORDS]


def pick_feedback_target_key(category: str, title: str, year: Optional[int] = None) -> str:
    cat = "adult" if str(category or "").lower() == "adult" else "general"
    normalized = " ".join(unicodedata.normalize("NFKC", str(title or "")[:200]).casefold().split())
    clean_year = None
    if year is not None and not isinstance(year, bool):
        try:
            candidate_year = int(year)
            if 1900 <= candidate_year <= 2100:
                clean_year = candidate_year
        except (TypeError, ValueError):
            pass
    identity = f"{cat}|{clean_year or ''}|{normalized}"
    return "pick_" + hashlib.sha256(identity.encode("utf-8")).hexdigest()


def attach_pick_feedback(category: str, picks: List[Dict[str, Any]]) -> None:
    keyed = [(pick, pick_feedback_target_key(category, pick.get("title"), pick.get("year")))
             for pick in picks if str(pick.get("title") or "").strip()]
    saved = smart_db.get_pick_feedback(category, [key for _, key in keyed])
    for pick, key in keyed:
        pick["user_feedback"] = saved.get(key)


def record_event(
    category: str,
    event_type: str,
    target_key: str,
    *,
    label: str = "",
    metadata: Optional[Dict[str, Any]] = None,
    weight: float = 1.0,
) -> None:
    cat = "adult" if str(category or "").lower() == "adult" else "general"
    smart_db.record_behavior_event(
        cat,
        event_type=event_type,
        target_key=target_key,
        label=label,
        metadata=metadata,
        weight=weight,
    )


def build_taste_profile(category: str, *, force: bool = False) -> Dict[str, Any]:
    """Build or load the user's learned taste profile for 'general' or 'adult'."""
    cat = "adult" if str(category or "").lower() == "adult" else "general"
    smart_db.init_smart_db()
    if not force:
        cached = smart_db.get_taste_profile(cat)
        if cached and cached.get("updated_at"):
            try:
                updated = datetime.fromisoformat(str(cached["updated_at"]))
                if datetime.now() - updated < timedelta(minutes=30):
                    return cached
            except Exception:
                pass

    is_adult_flag = 1 if cat == "adult" else 0
    genre_weights: Counter[str] = Counter()
    creator_weights: Counter[str] = Counter()
    decade_weights: Counter[str] = Counter()
    keyword_weights: Counter[str] = Counter()
    negative_tokens: Counter[str] = Counter()
    negative_genres: Counter[str] = Counter()
    signals_count = 0

    with db.get_connection() as conn:
        rows = conn.execute(
            """
            SELECT title, year, studio, director, genres_json, cast_json, actresses_json,
                   rating_star, is_watched, content_category
            FROM media_items
            WHERE COALESCE(is_adult, 0) = ?
            ORDER BY is_watched DESC, rating_star DESC, updated_at DESC
            LIMIT 600
            """,
            (is_adult_flag,),
        ).fetchall()

        for row in rows:
            signals_count += 1
            star = int(row["rating_star"] or 0)
            watched = bool(row["is_watched"])
            w = 1.0 + (1.2 if watched else 0.0) + (1.5 if star >= 4 else (0.5 if star == 3 else 0.0))
            if star == 1:
                for tok in _extract_tokens(row["title"] or ""):
                    negative_tokens[tok] += 1.0
                continue

            for genre in _safe_list(row["genres_json"]):
                genre_weights[genre] += w

            for field in ("studio", "director"):
                val = str(row[field] or "").strip()
                if val and val.lower() not in ("unknown", "none", "n/a"):
                    creator_weights[val] += w * 0.9

            year = row["year"]
            if year and isinstance(year, int) and 1950 <= year <= 2030:
                decade = f"{(year // 10) * 10}s"
                decade_weights[decade] += w

        # Pull clean, deduplicated top artists/performers from the relational artists table.
        try:
            artist_rows = conn.execute(
                """
                SELECT name, media_count
                FROM artists
                WHERE category = ? AND media_count > 0
                ORDER BY media_count DESC, works_count DESC
                LIMIT 12
                """,
                (cat,),
            ).fetchall()
            for arow in artist_rows:
                aname = str(arow["name"] or "").strip()
                if aname:
                    creator_weights[aname] += float(arow["media_count"] or 1) * 2.5
        except Exception:
            pass

        search_rows = conn.execute(
            """
            SELECT keyword, search_count
            FROM library_search_history
            ORDER BY last_searched_at DESC, search_count DESC
            LIMIT 40
            """
        ).fetchall()
        for srow in search_rows:
            cnt = min(5, int(srow["search_count"] or 1))
            for tok in _extract_tokens(srow["keyword"] or ""):
                keyword_weights[tok] += 0.6 * cnt
            signals_count += 1

    behavior_events = smart_db.list_behavior_events(cat, limit=150)
    for ev in behavior_events:
        signals_count += 1
        ew = float(ev.get("weight") or 1.0)
        ev_type = str(ev.get("event_type") or "")
        boost = 2.0 if ev_type in ("send_to_finder", "ai_prompt") else 1.2
        for tok in _extract_tokens(f"{ev.get('label', '')} {ev.get('target_key', '')}"):
            if ev_type == "pick_dislike":
                negative_tokens[tok] += ew
            else:
                keyword_weights[tok] += ew * (3.0 if ev_type == "pick_like" else boost)
        meta = ev.get("metadata") or {}
        for g in _safe_list(meta.get("genres")):
            if ev_type == "pick_dislike":
                negative_genres[g] += ew
            else:
                genre_weights[g] += ew * (3.0 if ev_type == "pick_like" else boost)

    top_genres = [{"name": k, "score": round(v, 1)} for k, v in genre_weights.most_common(6)]
    top_creators = [{"name": k, "score": round(v, 1)} for k, v in creator_weights.most_common(6)]
    top_decades = [{"name": k, "score": round(v, 1)} for k, v in decade_weights.most_common(4)]
    top_keywords = [{"name": k, "score": round(v, 1)} for k, v in keyword_weights.most_common(10)]
    avoid_tokens = [k for k, _ in negative_tokens.most_common(10)]

    parts: List[str] = []
    if top_genres:
        parts.append("Top genres: " + ", ".join(x["name"] for x in top_genres[:4]))
    if top_creators:
        label = "Top studios/performers" if cat == "adult" else "Top directors/studios"
        parts.append(f"{label}: " + ", ".join(x["name"] for x in top_creators[:3]))
    if top_decades:
        parts.append("Preferred eras: " + ", ".join(x["name"] for x in top_decades[:2]))
    if top_keywords:
        parts.append("Frequent interests: " + ", ".join(x["name"] for x in top_keywords[:4]))
    summary_text = " · ".join(parts) if parts else (
        "No strong pattern learned yet — explore topics or sync library items to train your taste profile."
    )

    profile = {
        "category": cat,
        "top_genres": top_genres,
        "top_creators": top_creators,
        "top_decades": top_decades,
        "top_keywords": top_keywords,
        "avoid_tokens": avoid_tokens,
        "avoid_genres": [k for k, _ in negative_genres.most_common(10)],
        "signals_count": signals_count,
    }
    smart_db.upsert_taste_profile(cat, profile, summary_text, signals_count)
    return {
        "category": cat,
        "profile": profile,
        "summary_text": summary_text,
        "signals_count": signals_count,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }


def score_pick_for_taste(pick: Dict[str, Any], taste_record: Dict[str, Any]) -> Dict[str, Any]:
    """Attach taste_score (0..100) and taste_reason to a curated pick."""
    profile = (taste_record or {}).get("profile") or {}
    if not profile or int(profile.get("signals_count") or 0) == 0:
        return {"taste_score": None, "taste_reason": ""}

    top_genres = {x["name"].lower(): float(x["score"]) for x in (profile.get("top_genres") or [])}
    top_creators = {x["name"].lower(): float(x["score"]) for x in (profile.get("top_creators") or [])}
    top_decades = {x["name"].lower() for x in (profile.get("top_decades") or [])[:2]}
    top_keywords = {x["name"].lower() for x in (profile.get("top_keywords") or [])[:8]}
    avoid_tokens = set(profile.get("avoid_tokens") or [])
    avoid_genres = {str(g).casefold() for g in (profile.get("avoid_genres") or [])}

    score = 45.0
    reasons: List[str] = []

    pick_genres = [str(g).strip() for g in (pick.get("genres") or []) if str(g).strip()]
    matched_genres = [g for g in pick_genres if g.lower() in top_genres]
    if matched_genres:
        score += min(30.0, 15.0 * len(matched_genres))
        reasons.append(f"Matches {', '.join(matched_genres[:2])}")

    title_text = str(pick.get("title") or "")
    title_lower = title_text.lower()
    matched_creators = [c for c in top_creators if c in title_lower or c in str(pick.get("source_name") or "").lower()]
    if matched_creators:
        score += 15.0
        reasons.append("Matches favorite creator/studio")

    year = pick.get("year")
    if year and isinstance(year, int):
        decade = f"{(year // 10) * 10}s".lower()
        if decade in top_decades:
            score += 8.0
            reasons.append(f"{decade} era")

    kw_pool = set(_extract_tokens(title_text)) | {
        str(k).lower() for k in (pick.get("keywords") or [])
    }
    matched_kws = [k for k in kw_pool if k in top_keywords]
    if matched_kws:
        score += min(12.0, 6.0 * len(matched_kws))
        if not reasons:
            reasons.append(f"Fits '{matched_kws[0]}' interest")

    if any(t in kw_pool for t in avoid_tokens):
        score -= 20.0
        reasons.append("Avoids a title pattern you marked")
    avoided = [g for g in pick_genres if g.casefold() in avoid_genres]
    if avoided:
        score -= min(30.0, 20.0 * len(avoided))
        reasons.append(f"Includes avoided {', '.join(avoided[:2])}")

    clamped = max(10, min(99, int(round(score))))
    return {
        "taste_score": clamped if reasons else (clamped if clamped >= 55 else None),
        "taste_reason": " · ".join(reasons[:2]),
    }
