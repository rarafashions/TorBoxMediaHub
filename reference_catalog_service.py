"""Read-only curated reference catalog for Adults 18+ and General Movies.

Provides grounded themes, verified release picks, search seeds, source
provenance, disambiguation hints, and safety/compliance exclusions for
Smart News, Movie Feeds, and the News AI Agent without touching external APIs.
"""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from typing import Any, Dict, List

_CATALOG_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data", "reference_catalog.json"
)


@lru_cache(maxsize=1)
def load_reference_catalog() -> Dict[str, Any]:
    """Load and cache the static reference catalog JSON."""
    try:
        with open(_CATALOG_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {
        "catalog_version": 1,
        "blocked_terms": [],
        "negative_reality_terms": [],
        "disambiguation_rules": [],
        "adult": {"series": [], "releases": [], "search_seeds": [], "sources": []},
        "general": {"series": [], "releases": [], "search_seeds": [], "sources": []},
    }


def is_blocked_reference(text: str) -> bool:
    """Return True when text references a HOLD_METADATA_ONLY or legal-research exclusion."""
    low = (text or "").strip().lower()
    if not low:
        return False
    catalog = load_reference_catalog()
    return any(term in low for term in catalog.get("blocked_terms") or [])


def is_negative_reality_example(text: str) -> bool:
    """Return True when text matches a scripted drama excluded from reality lanes."""
    low = (text or "").strip().lower()
    if not low:
        return False
    catalog = load_reference_catalog()
    return any(term in low for term in catalog.get("negative_reality_terms") or [])


def is_excluded_adult_content(text: str) -> bool:
    """Return True when text matches Gay / Homosexual / LGBT adult exclusions."""
    low = (text or "").strip().lower()
    if not low:
        return False
    catalog = load_reference_catalog()
    for term in catalog.get("excluded_adult_terms") or []:
        if re.search(rf"(?<![a-z0-9]){re.escape(term.lower())}(?![a-z0-9])", low):
            return True
    return False


def is_downranked_adult_content(text: str) -> bool:
    """Return True when text matches down-ranked adult themes (hardcore, bdsm, anal)."""
    low = (text or "").strip().lower()
    if not low:
        return False
    catalog = load_reference_catalog()
    for term in catalog.get("downrank_adult_terms") or []:
        if re.search(rf"(?<![a-z0-9]){re.escape(term.lower())}(?![a-z0-9])", low):
            return True
    return False


def strong_adult_preferences() -> List[str]:
    """Return the configured list of strong-signal Adults 18+ preferences."""
    return list(load_reference_catalog().get("strong_adult_preferences") or [])


def matching_strong_preferences(text: str, *, limit: int = 8) -> List[str]:
    """Return strong-signal Adults 18+ preferences matching keywords in text."""
    low = (text or "").strip().lower()
    prefs = strong_adult_preferences()
    if not low:
        return prefs[:limit]
    toks = [t for t in _tokens(low) if len(t) >= 3]
    scored: List[tuple[int, str]] = []
    for pref in prefs:
        pref_low = pref.lower()
        score = 5 if pref_low in low else 0
        for tok in toks:
            if tok in pref_low:
                score += 2
        if score > 0:
            scored.append((score, pref))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [pair[1] for pair in scored[:limit]]


def adult_preference_score_delta(text: str) -> int:
    """Score adjustment: boost strong-signal preferences, penalize hardcore/bdsm/anal."""
    if not text:
        return 0
    delta = 0
    if matching_strong_preferences(text, limit=1):
        delta += 3
    if is_downranked_adult_content(text):
        delta -= 5
    return delta


def _tokens(text: str) -> List[str]:
    return [t for t in re.split(r"[^a-z0-9\u3040-\u30ff\u4e00-\u9faf]+", (text or "").lower()) if len(t) >= 2]


def _score_entry(entry: Dict[str, Any], prompt_low: str, prompt_tokens: List[str]) -> int:
    hay = " ".join(
        [
            str(entry.get("title") or ""),
            str(entry.get("display_title") or ""),
            str(entry.get("theme") or ""),
            str(entry.get("lane") or ""),
            str(entry.get("target_label") or ""),
            str(entry.get("query_text") or ""),
            " ".join(str(t) for t in (entry.get("tags") or [])),
        ]
    ).lower()
    score = 0
    for tok in prompt_tokens:
        if tok in hay:
            score += 3 if tok in str(entry.get("title") or "").lower() else 2
    if str(entry.get("priority") or "") == "P1":
        score += 1
    if prompt_low and prompt_low in hay:
        score += 5
    return score


def query_reference_context(
    category: str,
    prompt: str,
    *,
    limit: int = 6,
) -> Dict[str, Any]:
    """Return matching series, releases, search seeds, disambiguation hints, and sources."""
    cat = "adult" if str(category or "").strip().lower() == "adult" else "general"
    catalog = load_reference_catalog()
    bucket = catalog.get(cat) or {}
    prompt_low = (prompt or "").strip().lower()
    toks = _tokens(prompt_low)

    blocked = is_blocked_reference(prompt_low)
    excluded_adult = cat == "adult" and is_excluded_adult_content(prompt_low)
    negative_reality = is_negative_reality_example(prompt_low)
    matched_prefs = matching_strong_preferences(prompt_low, limit=8) if cat == "adult" else []

    def _top_matches(rows: List[Dict[str, Any]], cap: int, *, min_score: int = 1) -> List[Dict[str, Any]]:
        scored = []
        for row in rows:
            title = str(row.get("title") or row.get("display_title") or row.get("target_label") or "")
            if is_blocked_reference(title):
                continue
            sc = _score_entry(row, prompt_low, toks) if toks else (2 if row.get("priority") == "P1" else 1)
            if sc >= min_score:
                scored.append((sc, row))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [pair[1] for pair in scored[:cap]]

    matched_series = _top_matches(list(bucket.get("series") or []), limit, min_score=3)
    matched_releases = _top_matches(list(bucket.get("releases") or []), limit, min_score=4)
    matched_seeds = _top_matches(list(bucket.get("search_seeds") or []), limit, min_score=3)

    if not matched_seeds:
        matched_seeds = [s for s in (bucket.get("search_seeds") or []) if s.get("priority") == "P1"][:limit]

    hints: List[Dict[str, Any]] = []
    for rule in catalog.get("disambiguation_rules") or []:
        if rule.get("category") != cat:
            continue
        trig = str(rule.get("trigger") or "")
        if trig and re.search(trig, prompt_low):
            hints.append(
                {
                    "hint": str(rule.get("hint") or ""),
                    "suggested_queries": list(rule.get("suggested_queries") or []),
                }
            )

    return {
        "category": cat,
        "blocked": blocked,
        "excluded_adult": excluded_adult,
        "negative_reality": negative_reality,
        "matched_preferences": matched_prefs,
        "series": matched_series,
        "releases": matched_releases,
        "search_seeds": matched_seeds,
        "sources": list(bucket.get("sources") or [])[:6],
        "disambiguation_hints": hints,
    }


def curated_feed_picks(
    category: str,
    lane: str = "",
    *,
    limit: int = 12,
) -> List[Dict[str, Any]]:
    """Return curated release picks formatted for Smart News / Movie Feeds."""
    cat = "adult" if str(category or "").strip().lower() == "adult" else "general"
    catalog = load_reference_catalog()
    rows = list((catalog.get(cat) or {}).get("releases") or [])
    if lane:
        rows = [r for r in rows if str(r.get("lane") or "") == lane]
    picks: List[Dict[str, Any]] = []
    for row in rows:
        title = str(row.get("title") or "").strip()
        if not title or is_blocked_reference(title):
            continue
        picks.append(
            {
                "title": str(row.get("display_title") or title),
                "search_query": str(row.get("search_query") or title),
                "year": row.get("year"),
                "lane": str(row.get("lane") or ""),
                "format_type": str(row.get("format_type") or ""),
                "source_name": str(row.get("source_name") or "TMH Reference"),
                "source_url": str(row.get("source_url") or ""),
                "reason": str(row.get("format_type") or ""),
                "category": cat,
            }
        )
        if len(picks) >= max(1, int(limit or 12)):
            break
    return picks
