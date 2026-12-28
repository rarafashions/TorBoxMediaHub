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


_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "into", "about",
    "find", "me", "my", "give", "show", "want", "looking", "search",
    "theme", "themes", "video", "videos", "movie", "movies", "film", "films",
    "best", "top", "good", "new", "latest", "recent", "popular", "all",
    "english", "adult", "barat", "only", "please", "tolong", "cari", "carikan",
    "in", "exclude", "titles", "library",
})


def _tokens(text: str) -> List[str]:
    return [
        t for t in re.split(r"[^a-z0-9\u3040-\u30ff\u4e00-\u9faf]+", (text or "").lower())
        if len(t) >= 2 and t not in _STOPWORDS
    ]


def _score_entry(entry: Dict[str, Any], prompt_low: str, prompt_tokens: List[str]) -> int:
    hay = " ".join(
        [
            str(entry.get("title") or ""),
            str(entry.get("display_title") or ""),
            str(entry.get("theme") or ""),
            str(entry.get("format_cluster") or ""),
            str(entry.get("movie_theme_classification") or ""),
            str(entry.get("lane") or ""),
            str(entry.get("feeder_id") or ""),
            str(entry.get("market") or ""),
            str(entry.get("origin_country") or ""),
            str(entry.get("language") or ""),
            str(entry.get("target_label") or ""),
            str(entry.get("query_text") or ""),
            str(entry.get("publisher") or ""),
            str(entry.get("source_type") or ""),
            str(entry.get("what_it_supports") or ""),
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


def _is_hold_entry(entry: Dict[str, Any]) -> bool:
    status = str(entry.get("feeder_status") or entry.get("default_status") or "").strip().upper()
    guard = str(entry.get("guardrail") or "").strip().upper()
    return "HOLD_METADATA_ONLY" in status or "HOLD_METADATA_ONLY" in guard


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
            if _is_hold_entry(row):
                continue
            title = str(row.get("title") or row.get("display_title") or row.get("target_label") or "")
            if is_blocked_reference(title):
                continue
            if cat == "adult" and is_excluded_adult_content(title):
                continue
            sc = _score_entry(row, prompt_low, toks) if toks else (2 if row.get("priority") == "P1" else 1)
            if sc >= min_score:
                scored.append((sc, row))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [pair[1] for pair in scored[:cap]]

    matched_series = _top_matches(list(bucket.get("series") or []), limit, min_score=3)
    matched_releases = _top_matches(list(bucket.get("releases") or []), limit, min_score=4)
    matched_seeds = _top_matches(list(bucket.get("search_seeds") or []), limit, min_score=3)
    seeds_are_fallback = False

    if not matched_seeds:
        seeds_are_fallback = True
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
        "seeds_are_fallback": seeds_are_fallback,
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
        if _is_hold_entry(row):
            continue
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


def search_reference_index(
    category: str,
    query: str,
    *,
    limit: int = 30,
) -> Dict[str, Any]:
    """Search across the full indexed reference catalog (series, releases, seeds, sources).

    Returns matched entries, inferred market_hints, suggested_queries, and
    disambiguation_hints while enforcing blocked_terms, HOLD_METADATA_ONLY,
    and excluded_adult_terms.
    """
    cat = "adult" if str(category or "").strip().lower() == "adult" else "general"
    ctx = query_reference_context(cat, query, limit=max(1, int(limit or 30)))
    if ctx.get("blocked") or ctx.get("excluded_adult"):
        return {
            **ctx,
            "market_hints": [],
            "suggested_queries": [],
            "matched_sources": [],
        }

    catalog = load_reference_catalog()
    bucket = catalog.get(cat) or {}
    prompt_low = (query or "").strip().lower()
    toks = _tokens(prompt_low)

    # Match sources specifically against query tokens
    matched_sources: List[Dict[str, Any]] = []
    if toks:
        scored_src = []
        for src in bucket.get("sources") or []:
            sc = _score_entry(src, prompt_low, toks)
            if sc >= 2:
                scored_src.append((sc, src))
        scored_src.sort(key=lambda pair: pair[0], reverse=True)
        matched_sources = [pair[1] for pair in scored_src[:limit]]

    # Infer market / feeder hints from query + matched entries
    market_hints: List[str] = []
    if cat == "adult":
        if any(w in prompt_low for w in ("jav", "fanza", "dmm", "sdmm", "sdjs", "sddm", "sdmt", "ipvr", "mudr", "japanese")):
            market_hints.append("jav")
        if any(w in prompt_low for w in ("czech", "european", "dorcel", "marc dorcel", "private", "xconfessions", "erika lust")):
            market_hints.append("european")
        if any(w in prompt_low for w in ("english", "western", "american", "vixen", "blacked", "deeper", "slayed", "wifey", "pure taboo", "brazzers")):
            market_hints.append("english_adult")
        if any(w in prompt_low for w in ("hong kong", "category iii", "category 3", "cinema erotica", "arthouse", "historical erotic")):
            market_hints.append("cinema_archive")
        if not market_hints:
            market_hints.append("all")
    else:
        for row in (ctx.get("search_seeds") or []) + (ctx.get("series") or []) + (ctx.get("releases") or []):
            fid = str(row.get("feeder_id") or row.get("market") or "").strip()
            if fid and fid not in market_hints:
                market_hints.append(fid)

    suggested_queries: List[str] = []
    seen_sq: set[str] = set()

    def _add_sq(val: str) -> None:
        clean = str(val or "").strip()
        if not clean:
            return
        if is_blocked_reference(clean) or (cat == "adult" and is_excluded_adult_content(clean)):
            return
        key = clean.lower()
        if key not in seen_sq:
            seen_sq.add(key)
            suggested_queries.append(clean)

    for h in ctx.get("disambiguation_hints") or []:
        for sq in h.get("suggested_queries") or []:
            _add_sq(sq)
    if not ctx.get("seeds_are_fallback"):
        for seed in ctx.get("search_seeds") or []:
            if not _is_hold_entry(seed):
                _add_sq(seed.get("query_text") or "")
    for rel in ctx.get("releases") or []:
        if not _is_hold_entry(rel):
            _add_sq(rel.get("search_query") or rel.get("title") or "")

    return {
        **ctx,
        "market_hints": market_hints,
        "suggested_queries": suggested_queries[:limit],
        "matched_sources": matched_sources,
    }
