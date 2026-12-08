"""Library Intelligence related-title helpers."""

from typing import Any, Dict, List, Optional



def _library_intelligence_related(items: List[Dict[str, Any]], limit: int = 18) -> List[Dict[str, Any]]:
    def values(item: Dict[str, Any], key: str) -> set:
        raw = item.get(key)
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, list):
            return set()
        return {" ".join(str(value).split()).casefold() for value in raw if str(value).strip()}

    def group_key(item: Dict[str, Any]) -> str:
        return " ".join(str(item.get("series_title") or item.get("title") or "").split()).casefold()

    usable = [item for item in items if item.get("title") and (item.get("genres") or item.get("studio") or item.get("actresses"))]
    if len(usable) < 2:
        return []
    favorites = sorted(
        [item for item in usable if int(item.get("rating_star") or 0) > 0 or int(item.get("is_watched") or 0) == 1],
        key=lambda item: (int(item.get("rating_star") or 0), float(item.get("rating") or 0), item.get("updated_at") or ""),
        reverse=True,
    )[:40]
    seeds = favorites or sorted(usable, key=lambda item: (len(values(item, "genres")) + bool(item.get("studio")), float(item.get("rating") or 0)), reverse=True)[:25]
    recommendations: Dict[str, Dict[str, Any]] = {}
    for candidate in usable:
        candidate_group = group_key(candidate)
        best_score = 0.0
        best_seed: Optional[Dict[str, Any]] = None
        best_reasons: List[str] = []
        c_genres = values(candidate, "genres")
        c_cast = values(candidate, "actresses")
        c_studio = " ".join(str(candidate.get("studio") or "").split()).casefold()
        c_category = str(candidate.get("content_category") or "").casefold()
        try:
            c_year = int(candidate.get("year") or 0)
        except (TypeError, ValueError):
            c_year = 0
        for seed in seeds:
            if int(seed.get("id") or 0) == int(candidate.get("id") or 0) or group_key(seed) == candidate_group:
                continue
            s_genres = values(seed, "genres")
            s_cast = values(seed, "actresses")
            s_studio = " ".join(str(seed.get("studio") or "").split()).casefold()
            s_category = str(seed.get("content_category") or "").casefold()
            try:
                s_year = int(seed.get("year") or 0)
            except (TypeError, ValueError):
                s_year = 0
            shared_genres = c_genres & s_genres
            shared_cast = c_cast & s_cast
            reasons: List[str] = []
            score = 0.0
            if shared_genres:
                score += min(4, len(shared_genres)) * 2.0
                reasons.append("Genre " + ", ".join(sorted(shared_genres)[:2]))
            if shared_cast:
                score += min(3, len(shared_cast)) * 2.5
                reasons.append("Pemeran " + ", ".join(sorted(shared_cast)[:2]))
            if c_studio and c_studio == s_studio:
                score += 2.5
                reasons.append("Studio sama")
            if c_category and c_category == s_category:
                score += 0.75
                if not reasons:
                    reasons.append("Kategori sama")
            if c_year and s_year and abs(c_year - s_year) <= 3:
                score += 0.4
            if int(candidate.get("is_watched") or 0):
                score -= 0.25
            if score > best_score:
                best_score, best_seed, best_reasons = score, seed, reasons
        if not best_seed or best_score < 1.5:
            continue
        key = candidate_group or str(candidate.get("id"))
        current = recommendations.get(key)
        if current and current["score"] >= best_score:
            continue
        recommendations[key] = {
            "id": int(candidate["id"]), "title": candidate.get("title") or "",
            "series_title": candidate.get("series_title") or "", "year": candidate.get("year"),
            "content_category": candidate.get("content_category") or "",
            "poster_url": candidate.get("poster_url") or "", "has_poster": bool(candidate.get("has_poster")),
            "related_to": best_seed.get("series_title") or best_seed.get("title") or "",
            "reason": " · ".join(best_reasons) or "Kecocokan katalog",
            "score": round(best_score, 2), "is_watched": bool(candidate.get("is_watched")),
        }
    ordered = sorted(recommendations.values(), key=lambda item: (item["score"], not item["is_watched"]), reverse=True)
    return ordered[:max(1, min(30, int(limit)))]
