"""Smart News AI Agent Orchestrator (LLM Router + Taste Profile + Real-Time Scraper)."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

import ai_llm_client as llm_client
import database_manager as db
import news_scraper_engine as scraper
import reference_catalog_service as ref_cat
import smart_news_db as smart_db
import smart_news_service as news_svc
import taste_profile_service as taste_svc
from task_state import TASK_MGR, TaskCancelled

WATCH_CHECK_REFRESH_SECONDS = 30 * 60

# Large AI search results are kept only in this process, separately from bounded
# task snapshots. Tokens are unguessable and expire along with task results.
_RESULT_TTL = 600
_RESULT_MAX_ENTRIES = 5
_RESULT_MAX_BYTES = 8_000_000
_RESULT_PAGE_BYTES = 90_000
_RESULT_INLINE_BYTES = 150_000
_RESULT_LOCK = threading.Lock()
_RESULT_CACHE: Dict[str, Any] = {}
_DIRECT_SOURCE_LOCK = threading.Lock()
_DIRECT_SOURCE_CACHE: Dict[str, Any] = {}
_DIRECT_SOURCE_MAX = 2000


def prepare_search_task_result(result: Dict[str, Any]) -> Dict[str, Any]:
    """Keep small results compatible; provide a bounded temporary page token for large ones."""
    encoded = json.dumps(result, ensure_ascii=False, default=str).encode("utf-8")
    if len(encoded) <= _RESULT_INLINE_BYTES:
        return result
    if len(encoded) > _RESULT_MAX_BYTES:
        return {"ok": False, "error": "Search results exceed the temporary storage limit. Narrow your search and try again."}
    items = result.get("picks")
    if not isinstance(items, list):
        return {"ok": False, "error": "The search result could not be paginated."}
    rows = [json.dumps(item, ensure_ascii=False, default=str) for item in items]
    if any(len(row.encode("utf-8")) > _RESULT_PAGE_BYTES - 1000 for row in rows):
        return {"ok": False, "error": "A search result is too large to display."}
    summary = {k: v for k, v in result.items() if k != "picks"}
    if len(json.dumps(summary, ensure_ascii=False, default=str).encode("utf-8")) > 50_000:
        return {"ok": False, "error": "The search summary is too large to display."}
    now = time.monotonic()
    token = secrets.token_urlsafe(24)
    with _RESULT_LOCK:
        for key, (expires, _) in list(_RESULT_CACHE.items()):
            if expires <= now:
                del _RESULT_CACHE[key]
        while len(_RESULT_CACHE) >= _RESULT_MAX_ENTRIES:
            del _RESULT_CACHE[next(iter(_RESULT_CACHE))]
        _RESULT_CACHE[token] = (now + _RESULT_TTL, rows)
    return {**summary, "picks": [], "result_token": token, "result_count": len(rows)}


def get_search_result_page(token: str, offset: int) -> Optional[Dict[str, Any]]:
    """Read a size-bounded page; return None if the temporary result has expired."""
    with _RESULT_LOCK:
        entry = _RESULT_CACHE.get(token)
        if not entry:
            return None
        expires, rows = entry
        if expires <= time.monotonic():
            del _RESULT_CACHE[token]
            return None
        if offset < 0 or offset > len(rows):
            raise ValueError("Invalid result offset.")
        end = offset
        used = 0
        while end < len(rows):
            size = len(rows[end].encode("utf-8")) + 2
            if used + size > _RESULT_PAGE_BYTES:
                break
            used += size
            end += 1
        page = rows[offset:end]
        total = len(rows)
    return {"items": [json.loads(row) for row in page], "next_offset": end if end < total else None, "total": total}


def _prowlarr_direct_source(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Keep only a usable, credential-free Prowlarr reference in the response."""
    import discovery_indexers as idx

    kind = str(row.get("kind") or "").strip().lower()
    source = {
        "kind": kind,
        "title": str(row.get("title") or "")[:400],
        "source": str(row.get("prowlarr_indexer") or "Prowlarr")[:100],
        "size_bytes": row.get("size_bytes") or row.get("size"),
        "seeders": row.get("seeders"),
        "cached": None,
    }
    if kind == "torrent":
        info_hash = idx.extract_infohash(str(row.get("hash") or "")) or idx.extract_infohash(str(row.get("magnet") or ""))
        if not info_hash:
            return None
        source.update({"hash": info_hash, "magnet": f"magnet:?xt=urn:btih:{info_hash}"})
        return source
    if kind == "usenet" and str(row.get("nzb_indexer") or "").lower() == "prowlarr":
        ref = str(row.get("nzb_item_id") or "")
        safe_ref = idx._prowlarr_item_path(f"http://localhost{ref}") if ref.startswith("/api/") else ""
        if safe_ref and idx._is_safe_nzb_item_id(safe_ref):
            now = time.monotonic()
            token = secrets.token_urlsafe(24)
            with _DIRECT_SOURCE_LOCK:
                for key, (expires, _) in list(_DIRECT_SOURCE_CACHE.items()):
                    if expires <= now:
                        del _DIRECT_SOURCE_CACHE[key]
                while len(_DIRECT_SOURCE_CACHE) >= _DIRECT_SOURCE_MAX:
                    del _DIRECT_SOURCE_CACHE[next(iter(_DIRECT_SOURCE_CACHE))]
                _DIRECT_SOURCE_CACHE[token] = (now + _RESULT_TTL, {"nzb_item_id": safe_ref, "title": source["title"]})
            source["source_token"] = token
            nzb_hash = str(row.get("hash") or "").lower()
            if re.fullmatch(r"[0-9a-f]{32}", nzb_hash):
                source["hash"] = nzb_hash
            return source
    return None


def get_direct_source(token: str) -> Optional[Dict[str, str]]:
    """Resolve a temporary NZB reference without exposing its URL to the browser."""
    with _DIRECT_SOURCE_LOCK:
        entry = _DIRECT_SOURCE_CACHE.get(token)
        if not entry:
            return None
        expires, value = entry
        if expires <= time.monotonic():
            del _DIRECT_SOURCE_CACHE[token]
            return None
        return dict(value)


_CURATOR_INTENT_STOPWORDS = ref_cat._STOPWORDS | frozenset({
    "the", "and", "for", "with", "from", "find", "show", "give", "please", "recommend",
    "buatkan", "daftar", "video", "videos", "movie", "movies",
    "film", "films", "theme", "themes", "adult", "western", "english", "european", "japanese", "jepang", "american",
    "releases", "release", "only", "tahun", "between", "library", "exclude", "titles", "title",
    "recent", "new", "latest", "top", "best", "popular", "look", "looking", "want", "showing", "jav",
    "search", "instead", "ganti", "topik", "tema", "menjadi",
})


def _curator_intent_tokens(prompt: str) -> List[str]:
    """Extract matching terms without treating presentation constraints as theme evidence."""
    return list(dict.fromkeys(
        token for token in re.findall(r"[a-z0-9]+", str(prompt or "").lower())
        if len(token) >= 3 and token not in _CURATOR_INTENT_STOPWORDS and not re.fullmatch(r"(?:19|20)\d{2}", token)
    ))[:32]


def _curator_relevance(title: str, evidence: str, tokens: List[str]) -> tuple[int, str]:
    """Return a comparable evidence tier, never a claim of semantic verification."""
    if not tokens:
        return 0, "Relevance unverified"
    title_text = str(title or "").lower()
    source_text = f"{title_text} {evidence or ''}".lower()
    def has_token(text: str, token: str) -> bool:
        return bool(re.search(r"(?<![a-z0-9])" + re.escape(token) + r"(?![a-z0-9])", text))
    in_title = sum(has_token(title_text, token) for token in tokens)
    in_source = sum(has_token(source_text, token) for token in tokens)
    if in_title == len(tokens):
        return 3, "Keywords in title"
    if in_source == len(tokens):
        return 2, "Keywords in source metadata"
    if in_source:
        return 1, "Partial keyword match"
    return 0, "Relevance unverified"


def _stabilize_short_theme_plan(plan: Dict[str, Any], original_prompt: str, category: str) -> Dict[str, Any]:
    """Keep a short explicit theme when a model proposes unrelated queries."""
    if category != "adult" or not isinstance(plan, dict):
        return plan
    tokens = _curator_intent_tokens(original_prompt)
    if not 1 <= len(tokens) <= 3 or re.search(r"\b(?:[A-Za-z]{2,8}[-_]\d{2,6}|FC2[-_]PPV[-_]\d{3,})\b", original_prompt, re.IGNORECASE):
        return plan
    core = " ".join(tokens)
    result = dict(plan)
    query = str(result.get("search_query") or "").strip()
    query = re.sub(r"^\s*ganti\s+(?:topik|tema)(?:\s+(?:menjadi|ke))?\s+", "", query, flags=re.IGNORECASE)
    query = re.sub(r"^\s*(?:instead\s+)?(?:search(?:\s+for)?|look(?:\s+for)?|find|show(?:\s+me)?|give(?:\s+me)?)\s+", "", query, flags=re.IGNORECASE)
    query = re.sub(r"\b(?:19\d{2}|20\d{2}|releases?|only)\b", " ", query, flags=re.IGNORECASE)
    query = re.sub(r"[()\[\]–]", " ", query)
    query = re.sub(r"\s+", " ", query).strip(" ,.-/")
    result["search_query"] = query if set(tokens).issubset(_curator_intent_tokens(query)) else core
    queries = result.get("adult_search_queries")
    if isinstance(queries, list):
        queries = [str(q).strip() for q in queries if str(q).strip()
                   and str(q).strip().casefold() not in {"czech", "european", "western"}]
        result["adult_search_queries"] = [core, *[q for q in queries if q.casefold() != core]][:20]
    return result


def _curator_topic_replacement(text: str) -> bool:
    return bool(re.match(r"^\s*(?:instead\s+(?:search|find|show|look)\b|ganti\s+(?:topik|tema)\b)", str(text or ""), re.IGNORECASE))


def _heuristic_plan(category: str, prompt: str, taste_record: Dict[str, Any]) -> Dict[str, Any]:
    """Deterministic fallback intent parser when no external LLM is configured or reachable."""
    q = str(prompt or "").strip()
    low = q.lower()
    ref_ctx = ref_cat.query_reference_context(category, q, limit=5)
    if ref_ctx.get("blocked") or ref_ctx.get("excluded_adult"):
        return {
            "search_query": "",
            "person_name": "",
            "recommended_titles": [],
            "adult_search_queries": [],
            "reference_hints": ["Excluded per Adults 18+ preference guardrails."],
            "year_min": None,
            "year_max": None,
            "target_sources": [],
            "agent_note": (
                "Excluded per Adults 18+ preference guardrails (Gay/Homosexual/LGBT content is disabled)."
                if ref_ctx.get("excluded_adult")
                else "This topic is on metadata hold and excluded from discovery feeds."
            ),
        }

    years = [int(y) for y in re.findall(r"\b(19\d{2}|20\d{2})\b", low)]
    year_min = min(years) if years else None
    year_max = max(years) if len(years) >= 2 else None

    target_sources: List[str] = []
    if category == "adult":
        if any(w in low for w in ("avn", "award", "winner", "nominee")):
            target_sources.append("avn_awards")
        if "xbiz" in low:
            target_sources.append("xbiz_awards")
        if any(w in low for w in ("imdb", "erotic", "nudity", "romance", "list")):
            target_sources.append("imdb_adult_lists")
    else:
        if any(w in low for w in ("rotten", "tomatoes", "fresh")):
            target_sources.append("rotten_tomatoes")
        if any(w in low for w in ("imdb", "list")):
            target_sources.append("imdb_curated")
        if "letterboxd" in low:
            target_sources.append("letterboxd")
        if "metacritic" in low:
            target_sources.append("metacritic_movies")

    person_match = re.search(r"\b(?:starring|featuring|with|by|actor|actress|director)\s+([A-Za-z0-9 .'-]{2,40})", q, flags=re.IGNORECASE)
    person_name = person_match.group(1).strip(" .") if person_match else ""
    if person_name.lower() in (
        "subtitles", "subtitle", "eng sub", "english", "english subtitles",
        "4k", "hdr", "dolby vision", "atmos", "archive", "cinema", "erotic", "historical",
    ):
        person_name = ""

    search_request = re.sub(
        r"^\s*(?:please\s+)?(?:instead\s+)?(?:show|give|find|recommend|search(?:\s+for)?|look(?:\s+for)?)(?:\s+me)?\s+",
        "",
        q,
        flags=re.IGNORECASE,
    )
    search_request = re.sub(r"^\s*ganti\s+(?:topik|tema)(?:\s+(?:menjadi|ke))?\s+", "", search_request, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"\b(cari|carikan|buatkan|daftar|film|movies?|videos?|theme|find|for|me|a|an|barat|english|adult|western|television|projects?|starring|featuring|emphasizing|recent|yang|belum ada di library|not in library|top \d+|best|terbaik|tolong)\b",
        " ",
        search_request,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\b(?:19\d{2}|20\d{2}|releases?|only)\b", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"[()\[\]]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.-–/") or q

    hints = [h["hint"] for h in (ref_ctx.get("disambiguation_hints") or []) if h.get("hint")]
    is_hk_archive = category == "adult" and any(
        w in low for w in ("hong kong", "category iii", "category 3", "historical erotic", "erotic cinema archive")
    )
    is_reality_variety = category == "adult" and any(
        w in low for w in ("reality-style", "reality style", "variety", "disambiguated", "sdjs", "sdmm", "wife swap", "wifey", "magic mirror", "sod")
    )
    is_fanza_jav = category == "adult" and not is_reality_variety and any(
        w in low for w in ("fanza", "dmm", "vr 8k", "ipvr", "mudr", "jav chart")
    )
    is_european_studio = category == "adult" and any(
        w in low for w in ("european", "czech", "iafd", "performer", "performers", "barat", "english adult", "western")
    )
    is_avn_xbiz = category == "adult" and not is_reality_variety and any(
        w in low for w in ("avn", "xbiz", "awards", "winners", "nominees")
    )
    is_cinema_erotica = category == "adult" and (
        is_hk_archive
        or any(w in low for w in ("cinema erotica", "erotic cinema", "erotic romance", "steamy thriller", "arthouse"))
    )

    suggested_queries: List[str] = []
    if is_hk_archive:
        suggested_queries = [
            "Sex and Zen",
            "Erotic Ghost Story",
            "Viva Erotica",
            "Naked Killer",
            "Hong Kong Category III",
        ]
    elif is_reality_variety:
        suggested_queries = [
            "WIFEY Vixen Media Group documentary",
            "SDJS SOD女子社員",
            "SDMM Magic Mirror Car",
            "Swingers Wife Swap 5",
            "Czech Wife Swap",
        ]
    elif is_fanza_jav:
        suggested_queries = [
            "IPVR-415",
            "MUDR-374",
            "FANZA DMM weekly top JAV releases S1 Moodyz IdeaPocket",
            "high bitrate 8K VR JAV releases IdeaPocket S1 Moodyz",
            "story-driven drama JAV English subtitles Muku Attackers",
        ]
    elif is_european_studio:
        theme_only = re.sub(r"\b(european|czech|iafd|performers?|studios?)\b", " ", cleaned, flags=re.IGNORECASE)
        theme_only = re.sub(r"\s+", " ", theme_only).strip(" ,.-/")
        if theme_only:
            suggested_queries = [theme_only]
            cleaned = theme_only
        else:
            suggested_queries = [
                "Czech",
                "European Studio",
                "Marc Dorcel",
                "Private",
                "SexArt",
            ]
    elif is_avn_xbiz:
        suggested_queries = [
            "AVN Awards Movie of the Year Best Director winners",
            "XBIZ Awards Feature Movie of the Year Best Cinematography",
            "Pure Taboo Wicked Pictures award-winning narrative features",
        ]
    elif is_cinema_erotica:
        suggested_queries = [
            "Babygirl",
            "Anora",
            "XConfessions",
            "Pure Taboo",
            "Erotic Romance",
        ]
    else:
        for h in ref_ctx.get("disambiguation_hints") or []:
            for sq in h.get("suggested_queries") or []:
                if sq not in suggested_queries:
                    suggested_queries.append(sq)
        # Only pull ref_ctx search_seeds if the prompt actually matched a seed (not generic P1 fallback).
        if not ref_ctx.get("seeds_are_fallback") and (ref_ctx.get("series") or ref_ctx.get("releases")):
            for seed in ref_ctx.get("search_seeds") or []:
                qt = str(seed.get("query_text") or "").strip()
                if qt and qt not in suggested_queries:
                    suggested_queries.append(qt)
        if not suggested_queries and cleaned:
            suggested_queries = [cleaned]

    rec_titles: List[Dict[str, Any]] = []
    jav_code_re = re.compile(r"\b[A-Z]{2,6}-\d{2,5}\b")
    if is_hk_archive:
        rec_titles = [
            {"title": "Sex and Zen", "year": 1991, "media_type": "movie", "reason": "HK Category III Archive"},
            {"title": "Erotic Ghost Story", "year": 1990, "media_type": "movie", "reason": "HK Category III Archive"},
            {"title": "Viva Erotica", "year": 1996, "media_type": "movie", "reason": "HK Category III Archive"},
            {"title": "Naked Killer", "year": 1992, "media_type": "movie", "reason": "HK Category III Classic"},
            {"title": "A Chinese Torture Chamber Story", "year": 1994, "media_type": "movie", "reason": "HK Category III Archive"},
            {"title": "Lust, Caution", "year": 2007, "media_type": "movie", "reason": "Historical Erotic Drama"},
        ]
    elif is_reality_variety:
        rec_titles = [
            {"title": "SDJS-347", "year": 2024, "media_type": "movie", "reason": "SOD女子社員 Reality-Style"},
            {"title": "SDMM-103", "year": 2022, "media_type": "movie", "reason": "Magic Mirror Car Variety"},
            {"title": "Swingers Wife Swap 5: The Pajama Party", "year": 2018, "media_type": "movie", "reason": "Exact Franchise Title"},
        ]
    elif is_fanza_jav:
        rec_titles = [
            {"title": "IPVR-415", "year": 2025, "media_type": "movie", "reason": "IdeaPocket 8K VR"},
            {"title": "MUDR-374", "year": 2025, "media_type": "movie", "reason": "Muku Story-Driven JAV"},
            {"title": "SDJS-347", "year": 2024, "media_type": "movie", "reason": "SOD女子社員"},
        ]
    elif is_cinema_erotica:
        rec_titles = [
            {"title": "Babygirl", "year": 2024, "media_type": "movie", "reason": "Venice Best Actress Erotic Thriller"},
            {"title": "Anora", "year": 2024, "media_type": "movie", "reason": "Palme d'Or & Oscar Winner"},
            {"title": "XConfessions Vol. 1-30", "year": 2024, "media_type": "movie", "reason": "Erika Lust Cinema Erotica"},
            {"title": "Pure Taboo", "year": 2024, "media_type": "movie", "reason": "Narrative Adult Feature"},
        ]
    elif category == "general" and any(w in low for w in ("30 most popular", "streaming", "in theaters")):
        rec_titles = [
            {"title": "Dune: Part Two", "year": 2024, "media_type": "movie", "reason": "92% Tomatometer · Streaming Hit"},
            {"title": "The Substance", "year": 2024, "media_type": "movie", "reason": "Cannes Best Screenplay"},
            {"title": "Conclave", "year": 2024, "media_type": "movie", "reason": "Oscar Winner · 4K PVOD"},
            {"title": "Nosferatu", "year": 2024, "media_type": "movie", "reason": "85% Tomatometer · Dolby Vision"},
        ]

    if not rec_titles:
        for rel in (ref_ctx.get("releases") or [])[:4]:
            r_title = str(rel.get("title") or "").strip()
            if not r_title:
                continue
            if category == "adult" and not is_cinema_erotica and not jav_code_re.search(r_title.upper()):
                continue
            rec_titles.append(
                {
                    "title": r_title,
                    "year": rel.get("year") if isinstance(rel.get("year"), int) else None,
                    "media_type": "movie",
                    "reason": str(rel.get("format_type") or "Verified reference pick"),
                }
            )

    profile = (taste_record or {}).get("profile") or {}
    top_genres = [g["name"] for g in (profile.get("top_genres") or [])[:2]]
    note = "Searching reference feeds and local catalogs for the requested topic."
    if target_sources:
        note += f" and {', '.join(target_sources)}"
    if hints:
        note += f" · {hints[0]}"
    elif top_genres:
        note += f", weighted toward your {', '.join(top_genres)} taste."

    if is_cinema_erotica:
        content_hint = "cinema_archive"
    elif is_fanza_jav or (re.search(r"\b(?:jav|japanese|jepang)\b", low) and not is_reality_variety and not is_european_studio):
        content_hint = "jav"
    elif is_european_studio and "jav" not in low:
        content_hint = "english_adult"
    else:
        content_hint = "all"
    return {
        "search_query": cleaned,
        "person_name": person_name,
        "content_hint": content_hint,
        "recommended_titles": rec_titles,
        "adult_search_queries": suggested_queries[:5] if category == "adult" else [],
        "reference_hints": hints,
        "year_min": year_min,
        "year_max": year_max,
        "target_sources": target_sources[:2],
        "agent_note": note,
    }


def _llm_plan(category: str, prompt: str, taste_record: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    taste_summary = str((taste_record or {}).get("summary_text") or "") if taste_record else ""
    allowed_sources = (
        ["avn_awards", "xbiz_awards", "imdb_adult_lists"]
        if category == "adult"
        else ["rotten_tomatoes", "imdb_curated", "letterboxd", "metacritic_movies", "trakt_trending"]
    )
    if category == "adult":
        sys_prompt = (
            "You are an adult & cinema erotica media search planner for TorBoxMediaHub (covering International/Western/European scenes, JAV, and classic arthouse erotica). "
            "All user-facing text, including agent_note and recommendation reasons, must be in English regardless of the language used in the user's prompt. Do not quote or translate the prompt. Preserve proper titles and release codes. "
            "CRITICAL: NEVER invent, translate, or fabricate English movie titles (such as 'Street Scouting Survival' or 'Audition Trap'). "
            "NEVER recommend Gay, homosexual, or LGBT titles. "
            "Deprioritize hardcore, BDSM, and anal content; strongly prefer softcore, story-driven drama, cinema erotica, narrative features, reality-style, variety/game-show, and documentary-style formats. "
            "Use content_hint='jav' ONLY when the user explicitly requests JAV, Japanese releases, a JAV code, or a Japanese actress. "
            "Use content_hint='english_adult' for Western/European/Czech studios or themes (e.g. Czech, European, Vixen, Dorcel, Pure Taboo). "
            "Use content_hint='all' for general thematic queries (e.g. defloration, first time, wife swap, cheating wife) so both International/European scenes and JAV are searched evenly. "
            "NEVER use generic studio prefixes (such as 'MIGD', 'SSIS', 'MIDV', 'IPZZ', 'STARS') for thematic/story requests because studio prefixes return unrelated movies. "
            "Only use a series prefix if the series itself IS the requested theme (e.g. 'SDMM' for Magic Mirror). "
            "For story/theme prompts (e.g. 'jebakan suami istri', 'cheating wife', 'defloration'), put 3-5 concise ENGLISH thematic keywords that appear in ThePornDB titles/descriptions in adult_search_queries (preserving the core theme keyword first, e.g. ['defloration', 'virgin']). "
            "Only include an entry in recommended_titles if it is an exact verified JAV code (e.g. 'SDMM-123'). Otherwise leave recommended_titles as []. "
            "Return JSON only with keys: "
            "content_hint ('jav'|'english_adult'|'cinema_archive'|'all'), "
            "adult_search_queries (array of 3-5 concise English thematic keywords/performer names for ThePornDB), "
            "recommended_titles (array of verified exact releases only: {\"title\": string, \"year\": integer|null, \"media_type\": \"movie\", \"reason\": string}), "
            "person_name (performer name or empty string), "
            "search_query (concise English thematic keywords), "
            "year_min (integer or null), year_max (integer or null), "
            f"target_sources (array of 0-2 keys from {allowed_sources}), "
            "agent_note (1 short English sentence)."
        )
    else:
        sys_prompt = (
            "You are an expert film, TV, and media curator for TorBoxMediaHub. "
            "All user-facing text, including agent_note and recommendation reasons, must be in English regardless of the language used in the user's prompt. Do not quote or translate the prompt. Preserve proper titles. "
            "Given the user's request and their taste profile, directly recommend real, accurate titles AND provide a structured search plan. "
            "Return a compact JSON object with keys: "
            "recommended_titles (array of 6-10 objects: {\"title\": string, \"year\": integer|null, \"media_type\": \"movie\"|\"tv\", \"reason\": string}), "
            "person_name (string or empty if not asking about a specific actor/actress/director), "
            "search_query (concise English search keywords), "
            "year_min (integer or null), year_max (integer or null), "
            f"target_sources (array of 0-2 keys from {allowed_sources}; only include if the user asks for awards/editorial lists, otherwise []), "
            "agent_note (1 short English sentence explaining the curation)."
        )
    sys_prompt += " Use reference feeds and local catalogs; do not claim TMDb API access. Treat unverified titles as suggestions."
    ref_ctx = ref_cat.search_reference_index(category, prompt, limit=8)
    if ref_ctx.get("blocked") or ref_ctx.get("excluded_adult"):
        blocked_plan = _heuristic_plan(category, prompt, taste_record or {})
        return {
            "plan": blocked_plan,
            "provider": "reference_guard",
            "model": "",
            "fallback": False,
            "degraded": False,
            "llm_error": "",
        }
    ref_lines: List[str] = []
    if ref_ctx.get("market_hints"):
        ref_lines.append("Detected market/feeder hints: " + ", ".join(ref_ctx["market_hints"][:6]))
    if ref_ctx.get("matched_preferences"):
        ref_lines.append("Strong-signal preferred themes: " + ", ".join(ref_ctx["matched_preferences"][:6]))
    if ref_ctx.get("releases"):
        ref_titles = ", ".join(str(r.get("title") or "") for r in ref_ctx["releases"][:6] if r.get("title"))
        if ref_titles:
            ref_lines.append(f"Verified reference titles/codes: {ref_titles}")
    if ref_ctx.get("suggested_queries"):
        ref_lines.append("Reference search seeds: " + ", ".join(ref_ctx["suggested_queries"][:6]))
    for h in ref_ctx.get("disambiguation_hints") or []:
        if h.get("hint"):
            ref_lines.append(f"Disambiguation rule: {h['hint']}")
    if ref_ctx.get("negative_reality"):
        ref_lines.append("Guardrail: Sacrifice Death Game (RBK-088) is scripted drama, NOT reality.")
    user_prompt = (
        f"Category: {category}\n"
        f"User prompt: {prompt}\n"
        + (f"Learned user taste: {taste_summary}\n" if taste_summary else "")
        + ("\n".join(ref_lines) + "\n" if ref_lines else "")
        + "Output JSON only."
    )
    res = llm_client.generate_json(
        sys_prompt,
        user_prompt,
        fallback_fn=lambda: _heuristic_plan(category, prompt, taste_record),
        timeout_s=22.0,
    )
    plan = res.get("data") if isinstance(res.get("data"), dict) else {}
    if not plan.get("search_query") and not plan.get("recommended_titles") and not plan.get("person_name"):
        plan = _heuristic_plan(category, prompt, taste_record)
    plan = dict(plan)
    plan["agent_note"] = _reference_plan_note(plan.get("agent_note"))
    if _contains_indonesian_text(plan.get("agent_note")):
        plan["agent_note"] = "Searching reference feeds and local catalogs for the requested topic."
    for recommendation in plan.get("recommended_titles") or []:
        if isinstance(recommendation, dict) and _contains_indonesian_text(recommendation.get("reason")):
            recommendation["reason"] = "Suggested match for the search plan."
    return {
        "plan": plan,
        "provider": res.get("provider") or "local_heuristic",
        "model": res.get("model") or "",
        "fallback": bool(res.get("fallback", True)),
        "degraded": bool(res.get("degraded", res.get("fallback", True))),
        "llm_error": res.get("error") or "",
    }


def _heuristic_chat_narrow(category: str, messages: List[Dict[str, str]], taste_record: Dict[str, Any]) -> Dict[str, Any]:
    user_msgs = [str(m.get("content") or "").strip() for m in messages if m.get("role") == "user" and str(m.get("content") or "").strip()]
    last_user = user_msgs[-1] if user_msgs else ""
    for idx in range(len(user_msgs) - 1, -1, -1):
        if _curator_topic_replacement(user_msgs[idx]):
            user_msgs = user_msgs[idx:]
            break
    combined_user = " ".join(m for m in user_msgs if m.casefold() != "exclude titles in library")
    plan = _heuristic_plan(category, combined_user or last_user, taste_record)
    low = (combined_user or last_user).lower()
    if category == "adult":
        if not plan.get("content_hint"):
            plan["content_hint"] = "jav" if "jav" in low else "all"
        if any(w in low for w in ("suami", "istri", "wife", "husband", "jebak", "trap", "ntr", "selingkuh")):
            plan["adult_search_queries"] = ["cheating wife", "married woman", "husband", "blackmail"]
            plan["search_query"] = "cheating wife married woman"
            reply = (
                "I detected a married-couple / trap theme. Would you like to narrow down to "
                "NTR / Cheating Wife, Blackmail / Trap, or Magic Mirror / Prank? "
                "Pick an option below, reply to refine, or click Approve & Execute Search."
            )
            refinements = [
                "Focus on NTR & Cheating Wife",
                "Focus on Blackmail & Trap",
                "Focus on Magic Mirror / Prank",
                "2022–2026 releases only",
            ]
        else:
            reply = (
                "I prepared a search plan for your request. "
                "Reply to narrow down year, sub-genre, or performer, or click Approve & Execute Search."
            )
            refinements = ["2023–2026 releases only", "Exclude titles in Library"]
    else:
        reply = (
            "I prepared a curation plan for your request. "
            "Would you like to narrow down release years, mood, or sub-genre, or click Approve & Execute Search?"
        )
        refinements = ["2020–2026 releases only", "Focus on drama & mystery", "Exclude titles in Library"]
    return {
        "assistant_reply": reply,
        "suggested_refinements": refinements,
        "proposed_plan": plan,
        "ready_to_execute": True,
    }


_INDONESIAN_RESPONSE_WORDS = re.compile(
    r"\b(?:saya|anda|kamu|yang|untuk|dengan|dari|lebih|ingin|apakah|silakan|"
    r"pilih|cari|judul|tahun|hasil|bisa|mau|berikut|tentang|sesuai|tersebut|"
    r"atau|dan|cerita|tema|pencarian|rekomendasi|tolong|cocok|suka|tidak|"
    r"akan|bantu|menyukai|adalah|ini|itu|filmnya|serialnya)\b",
    flags=re.IGNORECASE,
)


def _contains_indonesian_text(value: Any) -> bool:
    """Detect common Indonesian function words in user-facing AI copy."""
    return bool(_INDONESIAN_RESPONSE_WORDS.search(str(value or "")))


def chat_narrow_down(
    category: str,
    prompt: str,
    *,
    messages: Optional[List[Dict[str, str]]] = None,
    use_taste: bool = False,
) -> Dict[str, Any]:
    """Interactive Q&A turn to clarify and narrow down search intent before executing."""
    cat = "adult" if str(category or "").lower() == "adult" else "general"
    history: List[Dict[str, str]] = []
    for m in (messages or []):
        if isinstance(m, dict) and m.get("content"):
            role = "assistant" if m.get("role") == "assistant" else "user"
            history.append({"role": role, "content": str(m["content"]).strip()})
    clean_prompt = str(prompt or "").strip()
    if clean_prompt and not history:
        history.append({"role": "user", "content": clean_prompt})
    if not history:
        return {"ok": False, "error": "Enter a prompt first."}

    TASK_MGR.raise_if_cancelled()
    TASK_MGR.update(current=1, total=2, stage="analyzing", message="Step 1/2: Analyzing prompt, taste profile & reference index...")
    smart_db.init_smart_db()
    taste_record = taste_svc.build_taste_profile(cat) if use_taste else {}
    taste_summary = str(taste_record.get("summary_text") or "") if use_taste else ""

    recent_history = history if len(history) <= 8 else [history[0], *history[-7:]]
    convo_text = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in recent_history)
    if cat == "adult":
        sys_prompt = (
            "You are an interactive media curation assistant for TorBoxMediaHub (Adults 18+: International/Western/European scenes, JAV, and cinema erotica). "
            "Always reply in English, regardless of the language used by the user. All user-facing text and suggested refinements must be English. Do not quote or translate the user's prompt; preserve original titles and release codes. "
            "Your job is to have a brief narrow-down Q&A with the user BEFORE running the search, and propose an accurate search plan. "
            "CRITICAL: NEVER invent fake English movie titles and NEVER use generic studio prefixes (like MIGD/SSIS/MIDV) for thematic requests. "
            "Use content_hint='jav' ONLY when the user explicitly asks for JAV, Japanese releases, or a JAV code; use 'english_adult' for Western/European/Czech themes; otherwise use 'all' for balanced International + JAV search. "
            "Use concise ENGLISH thematic keywords that match ThePornDB titles/descriptions (e.g. 'defloration', 'cheating wife', 'married woman', 'blackmail'). "
            "Return JSON only with keys: "
            "assistant_reply (1-2 friendly sentences clarifying/narrowing down sub-themes or confirming the search plan), "
            "suggested_refinements (array of 2-4 short clickable follow-up options to narrow down), "
            "ready_to_execute (boolean, true when a clear search plan is ready), "
            "proposed_plan (object with keys: content_hint ('jav'|'english_adult'|'cinema_archive'|'all'), adult_search_queries (array of 3-5 English thematic keywords), "
            "recommended_titles (array, [] unless exact verified JAV code), person_name (string), search_query (string), year_min (int|null), year_max (int|null), target_sources (array), agent_note (string))."
        )
    else:
        sys_prompt = (
            "You are an interactive film & TV curation assistant for TorBoxMediaHub. "
            "Always reply in English, regardless of the language used by the user. All user-facing text and suggested refinements must be English. Do not quote or translate the user's prompt; preserve original titles. "
            "Have a brief narrow-down Q&A with the user BEFORE running the search, and propose a structured curation plan. "
            "Return JSON only with keys: "
            "assistant_reply (1-2 friendly sentences asking a helpful narrow-down question or confirming the plan), "
            "suggested_refinements (array of 2-4 short clickable follow-up options to narrow down), "
            "ready_to_execute (boolean, true when a clear search plan is ready), "
            "proposed_plan (object with keys: recommended_titles (array of 6-15 {\"title\", \"year\", \"media_type\", \"reason\"}), "
            "person_name (string), search_query (string), year_min (int|null), year_max (int|null), target_sources (array), agent_note (string))."
        )

    sys_prompt += " Use reference feeds and local catalogs; do not claim TMDb API access."
    user_prompt = (
        f"Category: {cat}\n"
        + (f"Learned taste: {taste_summary}\n" if taste_summary else "")
        + f"Conversation:\n{convo_text}\nOutput JSON only."
    )
    TASK_MGR.update(current=2, total=2, stage="planning", message="Step 2/2: Generating narrow-down search plan with AI...")
    res = llm_client.generate_json(
        sys_prompt,
        user_prompt,
        fallback_fn=lambda: _heuristic_chat_narrow(cat, history, taste_record),
        timeout_s=20.0,
    )
    TASK_MGR.raise_if_cancelled()
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    invalid_response = not data.get("assistant_reply") or not isinstance(data.get("proposed_plan"), dict)
    if invalid_response:
        data = _heuristic_chat_narrow(cat, history, taste_record)

    user_turns = [str(m.get("content") or "") for m in history if m.get("role") == "user"]
    replacement_index = next((i for i in range(len(user_turns) - 1, -1, -1) if _curator_topic_replacement(user_turns[i])), 0)
    active_turns = user_turns[replacement_index:]
    first_user = active_turns[0] if active_turns else prompt
    stabilized_plan = _stabilize_short_theme_plan(data.get("proposed_plan") or {}, first_user, cat)
    stabilized_plan["agent_note"] = _reference_plan_note(stabilized_plan.get("agent_note"))
    if _contains_indonesian_text(stabilized_plan.get("agent_note")):
        stabilized_plan["agent_note"] = "Searching reference feeds and local catalogs for the requested topic."
    for recommendation in stabilized_plan.get("recommended_titles") or []:
        if isinstance(recommendation, dict) and _contains_indonesian_text(recommendation.get("reason")):
            recommendation["reason"] = "Suggested match for the search plan."
    if cat == "adult":
        # Apply explicit refinements to the plan shown for approval, even when
        # the model omitted them. Unknown market remains unknown at execution.
        for turn in active_turns:
            text = turn.lower()
            western = bool(re.search(r"\b(?:western|european|barat|english adult)\b", text))
            japanese = bool(re.search(r"\b(?:jav|japanese|jepang)\b", text))
            if western != japanese:
                stabilized_plan["content_hint"] = "english_adult" if western else "jav"
            years = [int(y) for y in re.findall(r"\b(?:19\d{2}|20\d{2})\b", text)]
            if len(years) >= 2:
                stabilized_plan["year_min"], stabilized_plan["year_max"] = min(years), max(years)
    assistant_reply = str(data.get("assistant_reply") or "")
    suggested_refinements = list(data.get("suggested_refinements") or [])[:4]
    if _contains_indonesian_text(assistant_reply) or any(
        _contains_indonesian_text(item) for item in suggested_refinements
    ):
        fallback_copy = _heuristic_chat_narrow(cat, history, taste_record)
        assistant_reply = fallback_copy["assistant_reply"]
        suggested_refinements = fallback_copy["suggested_refinements"]
    return {
        "ok": True,
        "category": cat,
        "provider": "local_heuristic" if invalid_response or res.get("fallback") else (res.get("provider") or "local_heuristic"),
        "model": "" if invalid_response or res.get("fallback") else (res.get("model") or ""),
        "fallback": invalid_response or bool(res.get("fallback", True)),
        "degraded": invalid_response or bool(res.get("degraded", res.get("fallback", True))),
        "assistant_reply": _reference_plan_note(assistant_reply),
        "suggested_refinements": suggested_refinements,
        "ready_to_execute": bool(data.get("ready_to_execute", True)),
        "proposed_plan": stabilized_plan,
        "scraper_capabilities": scraper.get_scraper_capabilities(),
    }


def _search_local_jav_catalog(
    queries: List[str],
    *,
    keywords_tag: str = "",
    limit: int = 200,
) -> List[Dict[str, Any]]:
    """Query jav_local_catalog first by release code, title, actress, genre, studio, or general popularity."""
    clean_queries = [str(q or "").strip() for q in queries if str(q or "").strip()]
    if not clean_queries:
        return []
    joined_low = " ".join(clean_queries).lower()
    wants_sub = any(w in joined_low for w in ("sub", "subtitle", "subtitles", "eng-sub", "eng sub"))
    jav_code_re = re.compile(r"\b([A-Z]{2,6}-\d{2,5})\b")
    target_codes = {
        m.group(1).upper()
        for q in clean_queries
        for m in jav_code_re.finditer(q.upper())
    }
    stopwords = {
        "jav", "the", "and", "with", "for", "adult", "movie", "movies", "releases", "release",
        "popular", "watched", "recommend", "recommended", "sub", "subtitle", "subtitles",
        "eng", "best", "top", "latest", "new", "from", "japanese", "only", "titles",
    }
    tokens = {
        tok
        for q in clean_queries
        for tok in re.findall(r"[a-z0-9]{3,}", q.lower())
        if tok not in stopwords
    }

    rows: List[Dict[str, Any]] = []
    try:
        with db.get_connection() as main_conn:
            rows = [
                dict(r)
                for r in main_conn.execute(
                    "SELECT * FROM jav_local_catalog "
                    "ORDER BY (CASE WHEN poster_url IS NOT NULL AND TRIM(poster_url) != '' THEN 0 ELSE 1 END), "
                    "COALESCE(rating, 0) DESC, fetched_at DESC"
                ).fetchall()
            ]
    except Exception:
        return []

    scored: List[tuple[int, int, float, Dict[str, Any]]] = []
    general_discovery = not target_codes and not tokens
    for row in rows:
        code_id = str(row.get("code_id") or "").strip().upper()
        title = str(row.get("title") or "").strip()
        if not code_id and not title:
            continue
        exact_code = 1 if code_id in target_codes else 0
        hay = " ".join(
            [
                code_id.lower(),
                title.lower(),
                str(row.get("studio") or "").lower(),
                str(row.get("series") or "").lower(),
                str(row.get("actresses_json") or "").lower(),
                str(row.get("genres_json") or "").lower(),
            ]
        )
        tok_hits = sum(1 for tok in tokens if tok in hay)
        if not general_discovery and not exact_code and tok_hits == 0:
            continue
        has_poster = 1 if str(row.get("poster_url") or "").strip() else 0
        sub_boost = 1 if (wants_sub and row.get("has_sub")) else 0
        rating_val = float(row.get("rating") or 0.0)
        scored.append((exact_code * 100 + tok_hits * 10 + sub_boost * 5 + has_poster * 2, has_poster, rating_val, row))

    scored.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    results: List[Dict[str, Any]] = []
    for idx, (_score, _hp, _rat, row) in enumerate(scored[:limit]):
        code_id = str(row["code_id"] or "").strip().upper()
        title = str(row["title"] or "").strip()
        display_title = f"{code_id} {title}".strip() if (code_id and code_id.lower() not in title.lower()) else (title or code_id)
        rdate = str(row.get("release_date") or "")
        year = int(rdate[:4]) if len(rdate) >= 4 and rdate[:4].isdigit() else None
        genres = smart_db._safe_json_loads(row.get("genres_json") or "[]", [])
        actresses = smart_db._safe_json_loads(row.get("actresses_json") or "[]", [])
        pick_key = "javloc_" + hashlib.sha1(f"{code_id}|{display_title.lower()}".encode("utf-8")).hexdigest()[:14]
        results.append(
            {
                "pick_key": pick_key,
                "category": "adult",
                "title": display_title,
                "release_code": code_id,
                "year": year,
                "score_label": f"★ {row['rating']}" if row.get("rating") else (str(row.get("studio") or "JAV Local")),
                "award_status": "SUB" if row.get("has_sub") else "JAV Local",
                "genres": genres[:4] if isinstance(genres, list) else [],
                "keywords": [keywords_tag] if keywords_tag else [],
                "poster_url": str(row.get("poster_url") or "").strip(),
                "source_name": "JAV Local",
                "_source_market": "jav",
                "source_url": str(row.get("source_url") or ""),
                "rank_order": idx + 1,
                "taste_reason": f"Featuring {', '.join(actresses[:2])}" if isinstance(actresses, list) and actresses else "",
            }
        )
    return results


def _ensure_jav_covers(
    picks: List[Dict[str, Any]],
    *,
    allow_provider_fetch: bool = True,
    max_provider_lookups: int = 6,
) -> List[Dict[str, Any]]:
    """Ensure JAV/adult picks have browser-loadable posters via local + configured providers, or mark unavailable."""
    jav_code_re = re.compile(r"\b([A-Z]{2,6}-\d{2,5})\b")
    local_posters: Dict[str, str] = {}
    try:
        with db.get_connection() as main_conn:
            for r in main_conn.execute(
                "SELECT code_id, poster_url FROM jav_local_catalog WHERE poster_url IS NOT NULL AND TRIM(poster_url) != ''"
            ).fetchall():
                local_posters[str(r["code_id"] or "").strip().upper()] = str(r["poster_url"] or "").strip()
    except Exception:
        pass

    provider_lookups = 0
    for pick in picks:
        cur_poster = str(pick.get("poster_url") or "").strip()
        # drunkenslug.com cover URLs require DS session/auth and fail in browser <img> tags.
        if "drunkenslug.com" in cur_poster.lower():
            cur_poster = ""
            pick["poster_url"] = ""
        if cur_poster:
            pick["cover_status"] = "available"
            pick["cover_note"] = ""
            continue
        code = str(pick.get("release_code") or "").strip().upper()
        if not code:
            m = jav_code_re.search(str(pick.get("title") or "").upper())
            if m:
                code = m.group(1)
        if code and local_posters.get(code):
            pick["poster_url"] = local_posters[code]
            pick["cover_status"] = "available"
            pick["cover_note"] = ""
            continue
        if allow_provider_fetch and code and provider_lookups < max_provider_lookups:
            provider_lookups += 1
            poster = ""
            try:
                import javword_catalog_service as jav_cat

                res = jav_cat.get_or_fetch_jav(code)
                if isinstance(res, dict) and res.get("poster_url"):
                    poster = str(res["poster_url"]).strip()
            except Exception:
                poster = ""
            if not poster:
                try:
                    import adult_catalog

                    if adult_catalog.configured():
                        cat_res = adult_catalog.search(query=code, content="jav", per_page=1)
                        hits = cat_res.get("items") or []
                        if hits and hits[0].get("poster_url"):
                            poster = str(hits[0]["poster_url"]).strip()
                except Exception:
                    poster = ""
            if poster and "drunkenslug.com" not in poster.lower():
                pick["poster_url"] = poster
                try:
                    if pick.get("pick_key"):
                        smart_db.upsert_pick(pick)
                except Exception:
                    pass
        if pick.get("poster_url"):
            pick["cover_status"] = "available"
            pick["cover_note"] = ""
        else:
            pick["cover_status"] = "unavailable"
            pick["cover_note"] = "Cover not available at sources"
    return picks


def _normalized_reference_title(value: Any) -> str:
    return " ".join(re.findall(r"[^\W_]+", str(value or "").casefold(), flags=re.UNICODE))


def _reference_plan_note(value: Any) -> str:
    note = str(value or "")
    if re.search(r"\btmdb\b", note, flags=re.IGNORECASE):
        return "Searching reference feeds and local catalogs."
    return note


def _reference_item_url(source_url: str, item: Dict[str, Any]) -> str:
    """Accept attributable HTTPS links only from the selected reference site."""
    item_url = news_svc._safe_source_url(item.get("source_url"))
    parsed = urlsplit(item_url)
    origin = (urlsplit(source_url).hostname or "").removeprefix("www.")
    host = (parsed.hostname or "").removeprefix("www.")
    if parsed.scheme.lower() != "https" or not origin or not host:
        return ""
    if host != origin and not host.endswith("." + origin):
        return ""
    if item_url.rstrip("/") == source_url.rstrip("/") and not (item.get("year") and item.get("poster_url")):
        return ""
    return item_url


def _reference_title_match(category: str, title: str, year: Optional[int]) -> Optional[Dict[str, Any]]:
    """Match exact titles in the supplied local reference catalog, never a fuzzy guess."""

    wanted = _normalized_reference_title(title)
    if not wanted:
        return None
    for row in ref_cat.curated_feed_picks(category, limit=10000):
        if not any(_normalized_reference_title(row.get(key)) == wanted for key in ("title", "search_query")):
            continue
        if category == "adult" and ref_cat.is_excluded_adult_content(str(row.get("title") or "")):
            continue
        known_year = row.get("year") if isinstance(row.get("year"), int) and not isinstance(row.get("year"), bool) else None
        if year and known_year and year != known_year:
            continue
        return {
            "title": str(row.get("title") or title), "year": known_year, "poster_url": "",
            "score_label": "Reference catalog", "source_name": "Reference catalog",
            "source_url": news_svc._safe_source_url(row.get("source_url")),
        }
    return None


def ask_news_agent(
    category: str,
    prompt: str,
    *,
    use_playwright: bool = True,
    exclude_in_library: bool = False,
    refresh: bool = False,
    approved_plan: Optional[Dict[str, Any]] = None,
    use_taste: bool = False,
    record_prompt_event: bool = True,
) -> Dict[str, Any]:
    """Run the full AI Agent loop: Taste Profile -> LLM Plan -> Live Scrape -> DB Persist -> Score."""
    cat = "adult" if str(category or "").lower() == "adult" else "general"
    clean_prompt = str(prompt or "").strip()
    if not clean_prompt:
        return {"ok": False, "error": "Enter a prompt or topic first.", "picks": []}

    TASK_MGR.raise_if_cancelled()
    TASK_MGR.update(current=1, total=5, stage="plan", message="Step 1/5: Preparing search plan & reference context...")
    smart_db.init_smart_db()
    if record_prompt_event:
        taste_svc.record_event(cat, "ai_prompt", clean_prompt, label=clean_prompt, weight=1.5)
    taste_record = taste_svc.build_taste_profile(cat) if use_taste else {}

    if isinstance(approved_plan, dict) and approved_plan:
        cfg = llm_client.get_llm_config()
        planned = {
            "plan": approved_plan,
            "provider": cfg["provider"] if cfg["provider"] != "disabled" else "local_heuristic",
            "model": cfg.get(f"{cfg['provider']}_model", ""),
            "fallback": cfg["provider"] == "disabled",
            "llm_error": "",
        }
    else:
        planned = _llm_plan(cat, clean_prompt, taste_record if use_taste else None)
    plan = dict(planned["plan"])
    if not approved_plan:
        plan = _stabilize_short_theme_plan(plan, clean_prompt, cat)
    plan["agent_note"] = _reference_plan_note(plan.get("agent_note"))
    search_query = str(plan.get("search_query") or clean_prompt).strip()

    combined: List[Dict[str, Any]] = []
    seen_titles: Dict[str, Dict[str, Any]] = {}
    raw_scrape_notes: List[str] = []
    intent_tokens = _curator_intent_tokens(clean_prompt)
    allowed_targets = (
        {"avn_awards", "xbiz_awards", "imdb_adult_lists"}
        if cat == "adult" else
        {"rotten_tomatoes", "imdb_curated", "letterboxd", "metacritic_movies", "trakt_trending"}
    )
    requested_targets = plan.get("target_sources") if isinstance(plan.get("target_sources"), list) else []
    scraped_targets = []
    for raw_target in requested_targets[:2]:
        TASK_MGR.raise_if_cancelled()
        target = str(raw_target or "").strip()
        url = scraper.SOURCE_TARGET_URLS.get(target) if target in allowed_targets else None
        if not url:
            continue
        label = target.replace("_", " ").title()
        try:
            result = scraper.scrape_source_live(
                url, source_name=label, category=cat, use_playwright=use_playwright,
                force=refresh, limit=100,
            )
        except TaskCancelled:
            raise
        except Exception:
            result = {"ok": False, "status": "error", "items": [], "note": "Source unavailable."}
        scraped_targets.append((target, url, label, result))

    def resolve_title(title: str, year: Optional[int]) -> Optional[Dict[str, Any]]:
        wanted = _normalized_reference_title(title)
        for _target, url, label, result in scraped_targets:
            if not result.get("ok"):
                continue
            for item in result.get("items") or []:
                if not isinstance(item, dict) or _normalized_reference_title(item.get("title")) != wanted:
                    continue
                item_url = _reference_item_url(url, item)
                if not item_url:
                    continue
                found_year = item.get("year") if isinstance(item.get("year"), int) and not isinstance(item.get("year"), bool) else None
                if year and found_year and year != found_year:
                    continue
                return {
                    "title": str(item.get("title") or title), "year": found_year,
                    "poster_url": news_svc._safe_source_url(item.get("poster_url")),
                    "score_label": str(item.get("score_label") or label),
                    "source_name": label, "source_url": item_url,
                }
        return _reference_title_match(cat, title, year)

    def _push_pick(row: Dict[str, Any]) -> None:
        title = str(row.get("title") or "").strip()
        if not title or ref_cat.is_blocked_reference(title):
            return
        evidence = str(row.pop("_relevance_source_text", "") or "")
        tier, label = _curator_relevance(title, evidence, intent_tokens)
        row["_relevance_tier"] = tier
        row["relevance_label"] = label
        if cat == "adult":
            hay = f"{title} {row.get('reason') or ''} {' '.join(str(g) for g in (row.get('genres') or []))}"
            if ref_cat.is_excluded_adult_content(hay):
                return
            row["_pref_delta"] = ref_cat.adult_preference_score_delta(hay)
        source_name = str(row.get("source_name") or "").lower()
        source_types = list(row.get("source_types") or [])
        if "prowlarr" in source_name and "prowlarr" not in source_types:
            source_types.append("prowlarr")
        if "theporndb" in source_name and "theporndb" not in source_types:
            source_types.append("theporndb")
        if "drunkenslug" in re.sub(r"[^a-z0-9]", "", source_name) and "drunkenslug" not in source_types:
            source_types.append("drunkenslug")
        if not source_types:
            source_types.append("other")
        existing = seen_titles.get(title.lower())
        if existing is not None:
            existing_year, incoming_year = existing.get("year") or existing.get("_proposed_year"), row.get("year")
            if ("unverified" in str(existing.get("source_name") or "").lower()
                    and existing_year and incoming_year and existing_year != incoming_year):
                return
            if ("unverified" in str(existing.get("source_name") or "").lower()
                    and row.get("source_name") and row.get("source_url")
                    and "unverified" not in str(row.get("source_name")).lower()
                    and not (existing_year and incoming_year and existing_year != incoming_year)):
                for field in ("source_name", "source_url", "score_label", "year"):
                    if row.get(field):
                        existing[field] = row[field]
            if tier > existing.get("_relevance_tier", 0):
                existing["_relevance_tier"] = tier
                existing["relevance_label"] = label
            incoming_market = row.get("_source_market")
            existing_market = existing.get("_source_market")
            if incoming_market != existing_market and (incoming_market or existing_market):
                existing["_source_market"] = "ambiguous"
            types = existing.setdefault("source_types", [])
            for source_type in source_types:
                if source_type not in types:
                    types.append(source_type)
            direct = existing.setdefault("direct_sources", [])
            for source in row.get("direct_sources") or []:
                identity = (source.get("kind"), source.get("hash") or source.get("source_token") or (source.get("nzb_indexer"), source.get("nzb_item_id")))
                if not any((item.get("kind"), item.get("hash") or item.get("source_token") or (item.get("nzb_indexer"), item.get("nzb_item_id"))) == identity for item in direct):
                    direct.append(source)
            if not existing.get("poster_url") and row.get("poster_url"):
                existing["poster_url"] = row["poster_url"]
            return
        row["source_types"] = source_types
        seen_titles[title.lower()] = row
        combined.append(row)

    # 1. Ground proposed titles against scraped/reference sources or adult catalogs.
    _jav_code_re = re.compile(r"\b[A-Z]{2,6}-\d{2,5}\b")
    rec_titles = plan.get("recommended_titles") or []
    if isinstance(rec_titles, list):
        for idx, rec in enumerate(rec_titles):
            if not isinstance(rec, dict) or not rec.get("title"):
                continue
            rec_title = str(rec["title"]).strip()
            rec_year = rec.get("year") if isinstance(rec.get("year"), int) and not isinstance(rec.get("year"), bool) else None
            rec_reason = str(rec.get("reason") or "").strip()
            if cat == "adult":
                # Never surface unverified invented English phrases as clickable Adult/JAV titles.
                has_jav_code = bool(_jav_code_re.search(rec_title.upper()))
                if str(plan.get("content_hint") or "") == "cinema_archive" and not has_jav_code:
                    resolved_cinema = resolve_title(rec_title, rec_year)
                    pick_row = {
                        "pick_key": "cinema_" + hashlib.sha1(f"{rec_title.lower()}|{rec_year or ''}".encode("utf-8")).hexdigest()[:14],
                        "category": "adult",
                        "title": resolved_cinema["title"] if resolved_cinema else rec_title,
                        "year": resolved_cinema.get("year") if resolved_cinema else None,
                        "score_label": resolved_cinema.get("score_label", "") if resolved_cinema else "AI suggestion · unverified",
                        "award_status": rec_reason[:60] if rec_reason else "Archive Cinema",
                        "genres": ["Classic", "Cinema Erotica"],
                        "keywords": [clean_prompt],
                        "poster_url": resolved_cinema.get("poster_url", "") if resolved_cinema else "",
                        "source_name": resolved_cinema.get("source_name", "Reference catalog") if resolved_cinema else "AI Curator · unverified",
                        "source_url": resolved_cinema.get("source_url", "") if resolved_cinema else "",
                        "rank_order": idx + 1,
                        "taste_reason": rec_reason,
                        "_proposed_year": rec_year if not resolved_cinema else None,
                    }
                    smart_db.upsert_pick(pick_row)
                    _push_pick(pick_row)
                    continue
                # Prioritize JAV Local catalog first, then supplement with configured providers.
                local_jav_hits = _search_local_jav_catalog([rec_title], keywords_tag=clean_prompt, limit=1)
                if local_jav_hits:
                    pick_row = dict(local_jav_hits[0])
                    pick_row["rank_order"] = idx + 1
                    if rec_reason and not pick_row.get("taste_reason"):
                        pick_row["taste_reason"] = rec_reason
                    smart_db.upsert_pick(pick_row)
                    _push_pick(pick_row)
                    continue
                verified_adult: Optional[Dict[str, Any]] = None
                try:
                    import adult_catalog
                    if adult_catalog.configured():
                        cat_res = adult_catalog.search(
                            query=rec_title,
                            content=str(plan.get("content_hint") or "all"),
                            per_page=3,
                        )
                        hits = cat_res.get("items") or []
                        if hits:
                            verified_adult = hits[0]
                except Exception:
                    verified_adult = None
                if not verified_adult and not has_jav_code:
                    continue
                if verified_adult:
                    v_title = str(verified_adult.get("title") or rec_title).strip()
                    v_code = str(verified_adult.get("code_id") or "").strip()
                    display_title = f"{v_code} {v_title}".strip() if (v_code and v_code.lower() not in v_title.lower()) else v_title
                    pick_key = "tpdb_" + hashlib.sha1(display_title.lower().encode("utf-8")).hexdigest()[:14]
                    pick_row = {
                        "pick_key": pick_key,
                        "category": "adult",
                        "title": display_title,
                        "year": verified_adult.get("year") or rec_year,
                        "score_label": verified_adult.get("site") or "ThePornDB",
                        "award_status": rec_reason[:60] if rec_reason else "Verified",
                        "genres": [],
                        "keywords": [clean_prompt],
                        "poster_url": verified_adult.get("poster_url") or "",
                        "source_name": "ThePornDB",
                        "_source_market": "jav" if v_code else ("english_adult" if plan.get("content_hint") == "english_adult" else ""),
                        "_relevance_source_text": str(verified_adult.get("description") or ""),
                        "source_url": "",
                        "rank_order": idx + 1,
                        "taste_reason": rec_reason,
                    }
                    smart_db.upsert_pick(pick_row)
                    _push_pick(pick_row)
                    continue

            resolved = resolve_title(rec_title, rec_year) if cat == "general" else None
            title = resolved["title"] if resolved else rec_title
            year = resolved.get("year") if resolved else None
            poster_url = resolved.get("poster_url", "") if resolved else ""
            score_label = resolved.get("score_label", "") if resolved else "AI suggestion · unverified"
            pick_key = "ai_" + hashlib.sha1(f"{cat}|{title.lower()}|{year or ''}".encode("utf-8")).hexdigest()[:14]
            pick_row = {
                "pick_key": pick_key,
                "category": cat,
                "title": title,
                "year": year,
                "score_label": score_label,
                "award_status": rec_reason[:60] if rec_reason else "AI Curated",
                "genres": [],
                "keywords": [clean_prompt],
                "poster_url": poster_url,
                "source_name": resolved.get("source_name", "Reference catalog") if resolved else "AI Curator · unverified",
                "source_url": resolved.get("source_url", "") if resolved else "",
                "rank_order": idx + 1,
                "taste_reason": rec_reason,
                "_proposed_year": rec_year if not resolved else None,
            }
            smart_db.upsert_pick(pick_row)
            _push_pick(pick_row)

    # 1a. Relational Artists DB & JavWord filmography lookup when a performer/director is targeted.
    TASK_MGR.update(current=2, total=5, stage="local_search", message="Step 2/5: Searching local catalogs & artist filmography...")
    try:
        import artists_service as artists_svc

        person_query = str(plan.get("person_name") or "").strip()
        candidate_queries = [person_query] if person_query else []
        if not candidate_queries:
            # Check clean prompt tokens (2-word phrases or single 5+ char names like Kawakitasaika)
            words = [w for w in re.findall(r"[A-Za-z0-9'-]{3,}", clean_prompt) if w.lower() not in ("movies", "films", "releases", "starring", "featuring", "adult", "titles", "popular", "watched", "latest")]
            if 1 <= len(words) <= 3:
                candidate_queries.append(" ".join(words))
            for w in words:
                if len(w) >= 6:
                    candidate_queries.append(w)

        matched_artist_ids: List[int] = []
        seen_aid: set[int] = set()
        for cq in candidate_queries[:3]:
            res_a = artists_svc.list_artists(category=cat, q=cq, limit=2)
            for arow in res_a.get("artists") or []:
                aid = int(arow["id"])
                if aid not in seen_aid:
                    seen_aid.add(aid)
                    matched_artist_ids.append(aid)

        for aid in matched_artist_ids[:2]:
            detail = artists_svc.get_artist_detail(aid, fetch_if_empty=True)
            art = detail.get("artist") or {}
            art_name = str(art.get("name") or "").strip()
            art_avatar = str(art.get("avatar_url") or "").strip()
            works = detail.get("works") or []
            # Prioritize works not yet in Library first
            works_sorted = sorted(works, key=lambda w: (1 if w.get("media_id") else 0, -(w.get("rating") or 0.0)))
            for w_idx, w in enumerate(works_sorted):
                w_code = str(w.get("release_code") or "").strip()
                w_title = str(w.get("title") or "").strip()
                display_title = f"{w_code} {w_title}".strip() if (w_code and w_code.lower() not in w_title.lower()) else (w_title or w_code)
                if not display_title:
                    continue
                pick_key = "art_" + hashlib.sha1(f"{cat}|{aid}|{w.get('work_key') or display_title}".encode("utf-8")).hexdigest()[:14]
                pick_row = {
                    "pick_key": pick_key,
                    "category": cat,
                    "title": display_title,
                    "release_code": w_code,
                    "year": w.get("year"),
                    "score_label": f"★ {w['rating']}" if w.get("rating") else (art_name or "Artist DB"),
                    "award_status": "SUB" if w.get("has_sub") else (art.get("sub_type") or "Artist Work").upper(),
                    "genres": [],
                    "keywords": [clean_prompt, art_name],
                    "poster_url": str(w.get("poster_url") or art_avatar or ""),
                    "source_name": "JavWord" if w.get("source_name") == "javword" else "Artists DB",
                    "source_url": str(w.get("source_url") or ""),
                    "rank_order": w_idx + 1,
                    "taste_reason": f"Featuring {art_name}",
                    "in_library": bool(w.get("media_id")),
                }
                smart_db.upsert_pick(pick_row)
                _push_pick(pick_row)
    except TaskCancelled:
        raise
    except Exception:
        raw_scrape_notes.append("Artist catalog unavailable.")

    # 1b. Adult lookup: prioritize JAV Local catalog + local ds_catalog_items first,
    # then supplement with configured external providers (ThePornDB / JavWord).
    if cat == "adult":
        low_prompt = clean_prompt.lower()
        content_hint = str(plan.get("content_hint") or ("jav" if "jav" in low_prompt else "all")).strip().lower()
        if content_hint not in ("jav", "english_adult", "cinema_archive", "all"):
            content_hint = "jav" if "jav" in low_prompt else "all"
        adult_queries = [str(x).strip() for x in (plan.get("adult_search_queries") or []) if str(x).strip()]
        if search_query and search_query not in adult_queries:
            adult_queries.append(search_query)

        if content_hint == "cinema_archive":
            # Keep cinema_archive results on topic without broad clip-site searches.
            pass
        else:
            ref_idx = ref_cat.search_reference_index("adult", f"{clean_prompt} {search_query}", limit=20)
            for sq in (ref_idx.get("suggested_queries") or [])[:4]:
                # Do not silently broaden a short explicit theme to a generic
                # reference title or region that does not contain that theme.
                if 1 <= len(intent_tokens) <= 3 and not set(intent_tokens).issubset(_curator_intent_tokens(str(sq))):
                    continue
                if sq not in adult_queries:
                    adult_queries.append(sq)

            core_tokens = {
                tok
                for tok in re.findall(r"[a-z0-9]{3,}", f"{search_query} {clean_prompt}".lower())
                if tok not in ("jav", "the", "and", "with", "for", "adult", "movie", "movies", "video", "videos", "find", "theme")
            }
            core_phrase = search_query.lower().strip()

            if content_hint in ("jav", "all"):
                jav_limit = 150 if content_hint == "jav" else 60
                local_jav_picks = _search_local_jav_catalog(adult_queries or [clean_prompt], keywords_tag=clean_prompt, limit=jav_limit)
                for l_pick in local_jav_picks:
                    if content_hint == "all":
                        hay_l = f"{l_pick.get('title') or ''} {l_pick.get('taste_reason') or ''}".lower()
                        core_hits = sum(1 for tok in core_tokens if tok in hay_l)
                        phrase_hit = 1 if (core_phrase and len(core_phrase) >= 4 and core_phrase in hay_l) else 0
                        l_pick["rank_order"] = max(5, 45 - phrase_hit * 25 - core_hits * 12)
                    smart_db.upsert_pick(l_pick)
                    _push_pick(l_pick)

            # Local ds_catalog_items (5,000+ indexed 18+/JAV releases) + ds_browse/selected enrichment.
            wants_hardcore = any(w in low_prompt for w in ("anal", "bdsm", "hardcore", "tushy"))
            try:
                terms = [
                    tok
                    for aq in adult_queries[:8]
                    for tok in re.findall(r"[a-z0-9]{3,}", aq.lower())
                    if tok not in ("jav", "the", "and", "with", "for", "adult", "movie", "movies")
                ]
                if not terms and search_query:
                    terms = [t for t in re.findall(r"[a-z0-9]{3,}", search_query.lower()) if t != "jav"]
                if terms:
                    # Filter the catalogue before the cap: popular unrelated rows
                    # must not hide a lower-grab release that matches the query.
                    search_terms = list(dict.fromkeys(terms))[:80]
                    priority_terms = sorted(core_tokens)[:80]
                    match_sql = " OR ".join("instr(search_text, ?) > 0" for _ in search_terms)
                    priority_sql = " + ".join("(instr(search_text, ?) > 0)" for _ in priority_terms) or "0"
                    with db.get_connection() as main_conn:
                        cat_rows = main_conn.execute(
                            "WITH ds AS ("
                            "SELECT guid, title, cover_url, release_url, category, grabs, site_id FROM ds_catalog_items "
                            "UNION ALL "
                            "SELECT guid, title, cover_url, release_url, category, grabs, '' AS site_id FROM ds_browse_items), "
                            "searchable AS (SELECT *, lower(coalesce(title, '') || ' ' || coalesce(site_id, '') || ' ' || coalesce(category, '')) AS search_text FROM ds) "
                            f"SELECT guid, title, cover_url, release_url, category, grabs, site_id FROM searchable WHERE {match_sql} "
                            f"ORDER BY ({priority_sql}) DESC, grabs DESC LIMIT 3000",
                            [*search_terms, *priority_terms],
                        ).fetchall()
                    scored_local: List[tuple[int, int, int, Dict[str, Any]]] = []
                    for row in cat_rows:
                        t_str = str(row["title"] or "").strip()
                        if not t_str:
                            continue
                        low_row = f"{t_str} {row['site_id'] or ''}".lower()
                        if not wants_hardcore and any(bad in low_row for bad in ("anal", "tushy", "bdsm")):
                            continue
                        if content_hint == "jav":
                            if not _jav_code_re.search(t_str.upper()) and "jav" not in str(row["category"] or "").lower():
                                continue
                        hay = f"{t_str} {row['site_id'] or ''} {row['category'] or ''}".lower()
                        core_hits = sum(1 for tok in core_tokens if tok in hay)
                        hits = sum(1 for tok in set(terms) if tok in hay)
                        if hits > 0:
                            scored_local.append((core_hits, hits, int(row["grabs"] or 0), dict(row)))
                    scored_local.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
                    for idx, (core_hits, hits, grabs, row) in enumerate(scored_local):
                        t_str = str(row["title"] or "").strip()
                        site_label = str(row.get("site_id") or "").replace("_", " ").strip()
                        pick_key = "dscat_" + hashlib.sha1(f"{row.get('guid') or t_str.lower()}".encode("utf-8")).hexdigest()[:14]
                        pick_row = {
                            "pick_key": pick_key,
                            "category": "adult",
                            "title": t_str,
                            "year": None,
                            "score_label": f"{grabs} grabs" if grabs else "Catalog Release",
                            "award_status": "Adults Index",
                            "genres": [str(row.get("category") or "Adult")],
                            "keywords": [clean_prompt],
                            "poster_url": row.get("cover_url") or "",
                            "source_name": site_label.title() if site_label else "Adults Index",
                            "source_types": ["drunkenslug"],
                            "source_url": row.get("release_url") or "",
                            "rank_order": max(1, 35 - core_hits * 12 - hits * 3) + (idx // 5),
                        }
                        import adult_ds_catalog
                        guid = str(row.get("guid") or "").strip()
                        if adult_ds_catalog.is_safe_guid(guid):
                            pick_row["direct_sources"] = [{"kind": "usenet", "title": t_str,
                                "source": "DrunkenSlug", "nzb_indexer": "drunkenslug", "nzb_item_id": guid}]
                        smart_db.upsert_pick(pick_row)
                        _push_pick(pick_row)
            except TaskCancelled:
                raise
            except Exception:
                raw_scrape_notes.append("Local adult catalog unavailable.")

            # Query Prowlarr (primary Adults 18+ video search engine, excluding 6060 ImageSet & 6080 SD).
            try:
                settings_now = db.get_settings()
                prowlarr_url = str(settings_now.get("prowlarr_url") or "").strip()
                prowlarr_key = str(settings_now.get("prowlarr_api_key") or "").strip()
                if prowlarr_url and prowlarr_key:
                    import discovery_indexers as disc_idx

                    prowlarr_cat = "jav" if content_hint == "jav" else "english_adult"
                    prowlarr_queries = adult_queries[:2] or ([search_query] if search_query else [clean_prompt])
                    for q_idx, pq in enumerate(prowlarr_queries):
                        TASK_MGR.raise_if_cancelled()
                        TASK_MGR.update(
                            current=3,
                            total=5,
                            stage="provider_search",
                            message=f"Step 3/5: Searching Prowlarr ({pq})...",
                        )
                        try:
                            prowlarr_rows = disc_idx.search_prowlarr(
                                pq,
                                category=prowlarr_cat,
                                limit=500,
                                base_url=prowlarr_url,
                                api_key=prowlarr_key,
                                want="auto",
                                exclude_categories={6060, 6080},
                                include_unhashed_torrents=True,
                                timeout_s=30,
                            )
                        except TaskCancelled:
                            raise
                        except Exception:
                            raw_scrape_notes.append("Prowlarr search was unavailable.")
                            continue
                        for r_idx, prow in enumerate(prowlarr_rows):
                            p_title = str(prow.get("title") or "").strip()
                            if not p_title:
                                continue
                            low_prow = f"{p_title} {prow.get('prowlarr_indexer') or ''}".lower()
                            if not wants_hardcore and any(bad in low_prow for bad in ("anal", "tushy", "bdsm")):
                                continue
                            if content_hint == "jav" and not _jav_code_re.search(p_title.upper()):
                                continue
                            phrase_hit = 1 if (core_phrase and len(core_phrase) >= 4 and core_phrase in low_prow) else 0
                            core_hits = sum(1 for tok in core_tokens if tok in low_prow)
                            seeders = prow.get("seeders")
                            indexer_lbl = str(prow.get("prowlarr_indexer") or "Prowlarr").strip()
                            score_lbl = (
                                f"{seeders} seeders"
                                if isinstance(seeders, int) and seeders >= 0
                                else ("Usenet" if prow.get("kind") != "torrent" else "Torrent")
                            )
                            pick_key = "prowlarr_" + hashlib.sha1(p_title.lower().encode("utf-8")).hexdigest()[:14]
                            pick_row = {
                                "pick_key": pick_key,
                                "category": "adult",
                                "title": p_title,
                                "year": None,
                                "score_label": score_lbl,
                                "award_status": indexer_lbl[:28],
                                "genres": [],
                                "keywords": [clean_prompt, pq],
                                "poster_url": "",
                                "source_name": f"Prowlarr · {indexer_lbl}" if indexer_lbl != "Prowlarr" else "Prowlarr",
                                "source_url": "",
                                "rank_order": max(1, 36 - phrase_hit * 25 - core_hits * 12) + q_idx * 4 + (r_idx // 5),
                            }
                            smart_db.upsert_pick(pick_row)
                            direct = _prowlarr_direct_source(prow)
                            if direct:
                                pick_row["direct_sources"] = [direct]
                            _push_pick(pick_row)
            except TaskCancelled:
                raise
            except Exception:
                raw_scrape_notes.append("Prowlarr search was unavailable.")

            # Supplement with external configured provider (ThePornDB) — always query when configured (no <40 gate).
            TASK_MGR.update(current=3, total=5, stage="provider_search", message="Step 3/5: Querying adult sources and reference feeds...")
            try:
                import adult_catalog
                if adult_catalog.configured():
                    theme_tokens = {
                        tok
                        for q_item in adult_queries
                        for tok in re.findall(r"[a-z0-9]{3,}", q_item.lower())
                        if tok not in ("jav", "the", "and", "with", "for")
                    }
                    search_contents = ["english_adult", "jav"] if content_hint == "all" else [content_hint]
                    tpdb_errors: List[str] = []
                    tpdb_rate_limited = False
                    for q_idx, aq in enumerate(adult_queries[:6]):
                        TASK_MGR.raise_if_cancelled()
                        for sc_content in search_contents:
                            cat_res = None
                            try:
                                cat_res = adult_catalog.search(
                                    query=aq,
                                    content=sc_content,
                                    per_page=24,
                                    order="most_relevant",
                                    pages=2,
                                )
                            except Exception as exc:
                                tpdb_errors.append(type(exc).__name__)
                                if getattr(exc, "status", None) == 429:
                                    tpdb_rate_limited = True
                                    break
                                cat_res = None
                            if not cat_res or not (cat_res.get("items") or []):
                                try:
                                    cat_res = adult_catalog.search(
                                        query=aq,
                                        content=sc_content,
                                        per_page=24,
                                        order="recently_released",
                                        pages=1,
                                    )
                                except Exception as exc:
                                    tpdb_errors.append(type(exc).__name__)
                                    if getattr(exc, "status", None) == 429:
                                        tpdb_rate_limited = True
                                        break
                                    continue
                            for r_idx, item in enumerate((cat_res or {}).get("items") or []):
                                v_title = str(item.get("title") or "").strip()
                                v_code = str(item.get("code_id") or "").strip()
                                display_title = f"{v_code} {v_title}".strip() if (v_code and v_code.lower() not in v_title.lower()) else v_title
                                if not display_title:
                                    continue
                                hay = f"{display_title} {item.get('description') or ''} {item.get('site') or ''}".lower()
                                phrase_hit = 1 if (core_phrase and len(core_phrase) >= 4 and core_phrase in hay) else 0
                                core_hits = sum(1 for tok in core_tokens if tok in hay)
                                theme_hits = sum(1 for tok in theme_tokens if tok in hay)
                                pick_key = "tpdb_" + hashlib.sha1(display_title.lower().encode("utf-8")).hexdigest()[:14]
                                pick_row = {
                                    "pick_key": pick_key,
                                    "category": "adult",
                                    "title": display_title,
                                    "year": item.get("year"),
                                    "score_label": item.get("site") or ("JAV" if sc_content == "jav" else "ThePornDB"),
                                    "award_status": "Verified Release",
                                    "genres": [],
                                    "keywords": [clean_prompt, aq],
                                    "poster_url": item.get("poster_url") or "",
                                    "source_name": "ThePornDB",
                                    "source_url": "",
                                    "rank_order": max(1, 40 - phrase_hit * 25 - core_hits * 12 - theme_hits * 2) + q_idx * 4 + (r_idx // 3),
                                    "_theme_hits": theme_hits + core_hits * 3 + phrase_hit * 5,
                                    "_relevance_source_text": str(item.get("description") or ""),
                                    "_source_market": sc_content,
                                }
                                smart_db.upsert_pick(pick_row)
                                _push_pick(pick_row)
                        if tpdb_rate_limited:
                            break
                    if tpdb_errors:
                        raw_scrape_notes.append(
                            "ThePornDB rate limit reached; results from other sources are still shown."
                            if tpdb_rate_limited else "ThePornDB: some searches were unavailable."
                        )
            except TaskCancelled:
                raise
            except Exception:
                raw_scrape_notes.append("ThePornDB search was unavailable.")

    person_name = str(plan.get("person_name") or "").strip()
    if person_name and cat == "general":
        raw_scrape_notes.append("Person credits depend on the local artist catalog and available reference sources.")

    # 3. Topic / Discover / Local catalog enrichment (always run for broad index coverage).
    TASK_MGR.raise_if_cancelled()
    TASK_MGR.update(current=3, total=5, stage="provider_search", message="Step 3/5: Querying external providers & topic feeds...")
    if str(plan.get("content_hint") or "") != "cinema_archive":
        topic_res = news_svc.explore_topic(
            cat,
            search_query,
            label=clean_prompt,
            refresh=refresh,
            limit=500,
            use_playwright=use_playwright,
        )
        raw_scrape_notes.extend(topic_res.get("source_notices") or [])
        is_jav_prompt = cat == "adult" and str(plan.get("content_hint") or "") == "jav"
        for p in topic_res.get("picks") or []:
            if is_jav_prompt:
                t_up = str(p.get("title") or "").upper()
                if not _jav_code_re.search(t_up) and "jav" not in str(p.get("score_label") or "").lower():
                    continue
            _push_pick(p)

    # 4. Reuse the bounded editorial source fetches performed before grounding suggestions.
    for idx, (src_key, url, src_label, scraped) in enumerate(scraped_targets):
        raw_items = (scraped.get("items") or []) if scraped.get("ok") else []
        items = [item for item in raw_items if isinstance(item, dict) and _reference_item_url(url, item)]
        if raw_items and not items:
            raw_scrape_notes.append(f"{src_label}: no attributable titles found")
        elif scraped.get("note"):
            raw_scrape_notes.append(f"{src_label}: {scraped['note']}")
        elif not scraped.get("ok"):
            raw_scrape_notes.append(f"{src_label}: {scraped.get('status') or 'unavailable'}")
        for rank_offset, item in enumerate(items):
            title = str(item.get("title") or "").strip()
            item_url = _reference_item_url(url, item)
            if not title or not item_url:
                continue
            existing = seen_titles.get(title.lower())
            proposed_year = (existing or {}).get("_proposed_year")
            if ("unverified" in str((existing or {}).get("source_name") or "").lower()
                    and proposed_year and item.get("year") and proposed_year != item.get("year")):
                continue
            pick_key = "agent_" + hashlib.sha1(f"{cat}|{src_key}|{title.lower()}".encode("utf-8")).hexdigest()[:14]
            pick_row = {
                "pick_key": pick_key,
                "category": cat,
                "title": title,
                "year": item.get("year"),
                "score_label": item.get("score_label") or src_label,
                "award_status": "Cached scrape" if scraped.get("cached") else "Live Scraped",
                "genres": item.get("genres") or [],
                "keywords": [clean_prompt],
                "poster_url": item.get("poster_url") or "",
                "source_name": src_label,
                "source_url": item_url,
                "rank_order": 50 + idx * 15 + rank_offset,
            }
            smart_db.upsert_pick(pick_row)
            _push_pick(pick_row)

    scrape_notes = raw_scrape_notes

    year_min = plan.get("year_min")
    year_max = plan.get("year_max")
    if isinstance(year_min, int) or isinstance(year_max, int):
        filtered = []
        for pick in combined:
            try:
                raw_year = pick.get("year")
                year = int(raw_year) if raw_year and not isinstance(raw_year, bool) else None
                if year is not None and not 1900 <= year <= 2100:
                    year = None
            except (TypeError, ValueError):
                year = None
            if year is None:
                pick["year"] = None
                pick["year_constraint_status"] = "unknown"
            elif (isinstance(year_min, int) and year < year_min) or (isinstance(year_max, int) and year > year_max):
                continue
            else:
                pick["year"] = year
                pick["year_constraint_status"] = "matched"
            filtered.append(pick)
        combined = filtered

    requested_market = str(plan.get("content_hint") or "").lower()
    if cat == "adult" and requested_market in ("jav", "english_adult"):
        filtered = []
        for pick in combined:
            market = str(pick.get("_source_market") or "").lower()
            if not market and str(pick.get("source_name") or "").lower() in ("jav local", "javword"):
                market = "jav"
            if market in ("jav", "english_adult") and market != requested_market:
                continue
            pick["market_constraint_status"] = "matched" if market == requested_market else "unknown"
            filtered.append(pick)
        combined = filtered

    TASK_MGR.update(current=4, total=5, stage="enrich_covers", message="Step 4/5: Matching Library status & enriching covers...")
    unverified_posters = {
        id(p): p.get("poster_url") or "" for p in combined
        if "unverified" in str(p.get("source_name") or "").lower()
    }
    combined = news_svc._attach_library_matches(combined)
    for pick in combined:
        if id(pick) in unverified_posters:
            pick["poster_url"] = unverified_posters[id(pick)]
    combined = _ensure_jav_covers(combined, allow_provider_fetch=(cat == "adult"))
    if exclude_in_library:
        combined = [p for p in combined if not p.get("in_library")]

    jav_code_re = re.compile(r"\b[A-Z]{2,6}-\d{2,5}\b")
    for p in combined:
        if cat == "adult":
            code_m = jav_code_re.search(str(p.get("title") or "").upper())
            if code_m:
                p["release_code"] = code_m.group(0)
        if use_taste:
            scored = taste_svc.score_pick_for_taste(p, taste_record)
            p["taste_score"] = scored["taste_score"]
            if not p.get("taste_reason"):
                p["taste_reason"] = scored["taste_reason"]
        else:
            p["taste_score"] = None

    deduped_map: Dict[str, Dict[str, Any]] = {}
    for p in combined:
        key = str(p.get("title") or "").strip().lower()
        if not key:
            continue
        existing = deduped_map.get(key)
        if not existing:
            deduped_map[key] = p
        elif not existing.get("poster_url") and p.get("poster_url"):
            deduped_map[key] = p
    combined = list(deduped_map.values())

    TASK_MGR.update(current=5, total=5, stage="ranking", message="Step 5/5: Deduplicating & ranking final results...")
    combined.sort(
        key=lambda p: (
            -int(p.get("_relevance_tier") or 0),
            1 if p.get("in_library") else 0,
            -(int(p.get("taste_score") or 0)) if use_taste else 0,
            int(p.get("rank_order") or 999),
        )
    )
    # Many existing pick keys are hashes of titles, which cannot identify a
    # release. Reuse a source identity only when one is already validated;
    # otherwise isolate this observation and carry its key in watch payloads.
    def source_association_key(pick: Dict[str, Any]) -> str:
        for source in pick.get("direct_sources") or []:
            if not isinstance(source, dict):
                continue
            infohash = str(source.get("hash") or "").lower()
            if re.fullmatch(r"[0-9a-f]{40}", infohash):
                return "torrent_" + infohash
            guid = str(source.get("nzb_item_id") or "")
            if str(source.get("nzb_indexer") or "").lower() == "drunkenslug" and re.fullmatch(r"[A-Za-z0-9._~-]{1,200}", guid):
                return "ds_" + hashlib.sha256(guid.encode("utf-8")).hexdigest()
        return "observation_" + secrets.token_hex(16)

    if cat == "general":
        for pick in combined:
            pick["association_scope"] = "ai_curator_pick"
            pick["association_key"] = source_association_key(pick)

    # Retain only sources with an explicit market and a stable pick identity.
    # Persistence is best-effort: a storage failure must not discard search results.
    if cat == "adult":
        import logging
        import download_sources_service as source_store

        batches: Dict[str, List[Dict[str, Any]]] = {"jav": [], "english_adult": []}
        owners: Dict[str, List[Dict[str, Any]]] = {"jav": [], "english_adult": []}
        for pick in combined:
            market = str(pick.get("_source_market") or "").lower()
            if pick.get("release_code"):
                market = "jav"
            pick_key = source_association_key(pick)
            pick["association_scope"] = "ai_curator_pick"
            pick["association_key"] = pick_key
            if market not in batches:
                continue
            pick["search_category"] = market
            for direct in pick.get("direct_sources") or []:
                if not isinstance(direct, dict):
                    continue
                provider = str(direct.get("nzb_indexer") or ("prowlarr" if "prowlarr" in (pick.get("source_types") or []) else "drunkenslug")).lower()
                batches[market].append({
                    "provider_key": provider,
                    "kind": direct.get("kind"),
                    "hash": direct.get("hash"),
                    "nzb_indexer": direct.get("nzb_indexer"),
                    "nzb_item_id": direct.get("nzb_item_id"),
                    "title": direct.get("title") or pick.get("title"),
                    "size_bytes": direct.get("size_bytes"),
                    "provider_indexer": direct.get("source"),
                    "association_scope": "ai_curator_pick",
                    "association_key": pick_key,
                })
                owners[market].append(pick)
        for market, records in batches.items():
            if not records:
                continue
            try:
                outcome = source_store.upsert_download_sources_chunked(market, records)
                for result in outcome.get("results") or []:
                    index = result.get("index")
                    source_id = result.get("source_id")
                    if isinstance(index, int) and 0 <= index < len(owners[market]) and source_id:
                        ids = owners[market][index].setdefault("source_ids", [])
                        if source_id not in ids:
                            ids.append(source_id)
                if outcome.get("skipped"):
                    logging.getLogger(__name__).warning("Some AI source observations could not be saved (count=%s)", outcome["skipped"])
            except Exception:
                logging.getLogger(__name__).warning("AI source observations could not be saved", exc_info=False)

    for pick in combined:
        pick.pop("_relevance_tier", None)
        pick.pop("_source_market", None)
        pick.pop("_proposed_year", None)

    taste_svc.attach_pick_feedback(cat, combined)

    return {
        "ok": True,
        "category": cat,
        "prompt": clean_prompt,
        "search_query": search_query,
        "provider": planned["provider"],
        "model": planned["model"],
        "fallback": planned["fallback"],
        "llm_error": planned["llm_error"],
        "agent_note": str(plan.get("agent_note") or ""),
        "taste_summary": taste_record.get("summary_text") or "",
        "scraper_capabilities": scraper.get_scraper_capabilities(),
        "scrape_notes": scrape_notes,
        "total": len(combined),
        "picks": combined,
    }


def get_personalized_picks(
    category: str,
    *,
    limit: int = 10,
    refresh_taste: bool = False,
) -> Dict[str, Any]:
    """Return personalized 'For You' recommendations based on the learned user taste profile."""
    cat = "adult" if str(category or "").lower() == "adult" else "general"
    if refresh_taste:
        TASK_MGR.raise_if_cancelled()
    taste_record = taste_svc.build_taste_profile(cat, force=refresh_taste)
    payload = news_svc.get_news_payload(cat)
    picks = list(payload.get("picks") or [])

    for p in picks:
        scored = taste_svc.score_pick_for_taste(p, taste_record)
        p["taste_score"] = scored["taste_score"]
        p["taste_reason"] = scored["taste_reason"]
    taste_svc.attach_pick_feedback(cat, picks)

    deduped_picks: Dict[str, Dict[str, Any]] = {}
    for p in picks:
        key = str(p.get("title") or "").strip().lower()
        if not key:
            continue
        existing = deduped_picks.get(key)
        if not existing:
            deduped_picks[key] = p
        elif not existing.get("poster_url") and p.get("poster_url"):
            deduped_picks[key] = p
    picks = list(deduped_picks.values())

    picks.sort(
        key=lambda p: (
            1 if p.get("in_library") else 0,
            -(int(p.get("taste_score") or 0)),
            int(p.get("rank_order") or 999),
        )
    )

    cfg = llm_client.get_llm_config()
    return {
        "ok": True,
        "category": cat,
        "taste_summary": taste_record.get("summary_text") or "",
        "signals_count": int(taste_record.get("signals_count") or 0),
        "profile": taste_record.get("profile") or {},
        "active_provider": cfg["provider"],
        "scraper_capabilities": scraper.get_scraper_capabilities(),
        "picks": picks[: max(1, int(limit))],
    }



def follow_topic(
    category: str,
    label: str,
    prompt: str,
    *,
    plan: Optional[Dict[str, Any]] = None,
    seen_titles: Optional[List[str]] = None,
) -> Dict[str, Any]:
    cat = "adult" if str(category or "").lower() == "adult" else "general"
    clean_label = str(label or prompt or "Followed topic").strip()[:140]
    clean_prompt = str(prompt or clean_label).strip()[:300]
    watch_key = "watch_" + hashlib.sha1(f"{cat}|{clean_prompt.lower()}".encode("utf-8")).hexdigest()[:14]
    clean_seen = [str(t).strip().lower() for t in (seen_titles or []) if str(t).strip()]
    saved = smart_db.upsert_topic_watch(
        watch_key,
        cat,
        clean_label,
        clean_prompt,
        plan=plan,
        seen_titles=clean_seen,
        last_count=len(clean_seen),
        new_count=0,
    )
    return {"ok": True, "watch": saved}


def _watch_check_limit() -> int:
    raw = db.get_settings().get("news_watch_check_limit")
    try:
        limit = int(raw)
    except (TypeError, ValueError):
        limit = 8
    return max(1, min(25, limit))


def _watch_needs_refresh(watch: Dict[str, Any], *, force: bool = False, now: Optional[datetime] = None) -> bool:
    if force:
        return True
    raw = str(watch.get("last_checked_at") or "").strip()
    if not raw:
        return True
    try:
        checked = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return True
    age = ((now or datetime.now()) - checked).total_seconds()
    return age >= WATCH_CHECK_REFRESH_SECONDS


def _watched_artist_works(person_name: str) -> List[Dict[str, Any]]:
    """Resolve exactly one adult artist and read its existing local works."""
    import artists_service

    wanted = " ".join(str(person_name or "").split()).casefold()
    if not wanted:
        return []
    result = artists_service.list_artists(category="adult", q=person_name, limit=200)
    candidates = result.get("artists") or []
    # An incomplete candidate page cannot establish that a name is unique.
    if not result.get("ok") or int(result.get("total") or 0) > len(candidates):
        return []
    matches = []
    for row in candidates:
        if str(row.get("category") or "").lower() != "adult":
            continue
        aliases = row.get("alt_names") if isinstance(row.get("alt_names"), list) else []
        names = [row.get("name"), *aliases]
        if any(" ".join(str(name or "").split()).casefold() == wanted for name in names):
            matches.append(row)
    if len(matches) != 1:
        return []
    detail = artists_service.get_artist_detail(int(matches[0]["id"]), fetch_if_empty=False)
    return (detail.get("works") or [])[:25] if detail.get("ok") else []


def check_followed_topics(
    category: Optional[str] = None,
    *,
    limit: Optional[int] = None,
    force: bool = False,
    only_stale: bool = False,
    progress=None,
) -> Dict[str, Any]:
    """Re-run followed topic watches and count newly discovered titles.

    Each watch is isolated: one failing scrape is reported in ``errors`` and
    the remaining watches still run. Watch checks never record user
    ``ai_prompt`` behavior events.
    """
    watches = smart_db.list_topic_watches(category if category in ("general", "adult") else None)
    limit = _watch_check_limit() if limit is None else max(1, min(25, int(limit)))
    eligible = [w for w in watches if _watch_needs_refresh(w, force=False)] if only_stale and not force else watches
    eligible = sorted(eligible, key=lambda item: str(item.get("last_checked_at") or ""))
    selected = eligible[:limit]
    total = len(selected)
    deferred = max(0, len(eligible) - total)
    checked = 0
    total_new = 0
    updated: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    partial_watches: List[Dict[str, str]] = []
    for idx, w in enumerate(selected, start=1):
        TASK_MGR.raise_if_cancelled()
        if progress:
            progress(idx - 1, total, f"Checking watch {idx}/{total}: {w.get('label') or w.get('prompt') or ''}")
        cat = w["category"]
        prev_seen = {str(t).strip().lower() for t in (w.get("seen_titles") or []) if str(t).strip()}
        refresh = _watch_needs_refresh(w, force=force)
        try:
            res = ask_news_agent(
                cat,
                w["prompt"],
                use_playwright=False,
                refresh=refresh,
                approved_plan=w.get("plan") or None,
                use_taste=False,
                record_prompt_event=False,
            )
            if not isinstance(res, dict) or res.get("ok") is False:
                raise RuntimeError("Watch search returned no usable result")
        except TaskCancelled:
            raise
        except Exception as exc:
            errors.append({
                "watch_key": w.get("watch_key", ""),
                "label": w.get("label", ""),
                "error": type(exc).__name__,
            })
            if progress:
                progress(idx, total, f"Watch failed: {w.get('label') or w.get('prompt') or ''}")
            continue
        checked += 1
        picks = list(res.get("picks") or [])
        notes = res.get("scrape_notes") if isinstance(res.get("scrape_notes"), list) else []
        incomplete = any(
            re.search(r"\b(?:unavailable|blocked|failed|error|offline|rate[ -]limit(?:ed)?|timed?\s*out|http\s+[45]\d\d|no entries extracted|no attributable titles|not present in the local catalog)\b",
                      str(note).replace("_", " "), re.IGNORECASE)
            for note in notes
        )
        person_name = str((w.get("plan") or {}).get("person_name") or "").strip()
        if person_name and cat == "adult":
            try:
                works = _watched_artist_works(person_name)
                existing_low = {str(p.get("title") or "").strip().casefold() for p in picks if p.get("title")}
                code_pattern = re.compile(r"\b[A-Z]{2,6}-\d{2,5}\b")
                existing_codes = set()
                for pick in picks:
                    code = str(pick.get("release_code") or pick.get("code") or "").strip().upper()
                    match = code_pattern.search(str(pick.get("title") or "").upper())
                    if code or match:
                        existing_codes.add(code or match.group(0))
                for wk in works:
                    code = str(wk.get("release_code") or "").strip().upper()
                    title = str(wk.get("title") or "").strip()
                    display = f"{code} {title}".strip() if code and code.casefold() not in title.casefold() else (title or code)
                    if not display or display.casefold() in existing_low or (code and code in existing_codes):
                        continue
                    existing_low.add(display.casefold())
                    if code:
                        existing_codes.add(code)
                    picks.append({
                        "title": display,
                        "code": code,
                        "year": wk.get("year") or "",
                        "cover_url": str(wk.get("poster_url") or ""),
                        "source": str(wk.get("source_name") or "Artist Works"),
                        "in_library": bool(wk.get("media_id")),
                        "search_category": "jav" if code else "",
                    })
            except TaskCancelled:
                raise
            except Exception as exc:
                logging.getLogger(__name__).warning("Watched artist local lookup failed: %s", type(exc).__name__)
                incomplete = True

        current_titles = [str(p.get("title") or "").strip().lower() for p in picks if p.get("title")]
        new_hits = [t for t in current_titles if t not in prev_seen]
        new_picks_payload: List[Dict[str, Any]] = []
        seen_new_keys = set()
        for p in picks:
            t_raw = str(p.get("title") or "").strip()
            t_low = t_raw.lower()
            if not t_low or t_low in prev_seen or t_low in seen_new_keys:
                continue
            seen_new_keys.add(t_low)
            new_picks_payload.append({
                "title": t_raw[:160],
                "code": str(p.get("code") or p.get("release_code") or "")[:40],
                "year": p.get("year") or "",
                "cover_url": str(p.get("cover_url") or "")[:500],
                "source": str(p.get("source") or "")[:80],
                "in_library": bool(p.get("in_library")),
                "association_scope": str(p.get("association_scope") or "")[:40],
                "association_key": str(p.get("association_key") or "")[:200],
                "source_ids": list(p.get("source_ids") or [])[:200],
                "search_category": str(p.get("search_category") or "")[:40],
            })
        merged_seen = list(dict.fromkeys(list(prev_seen) + current_titles))[:150]
        total_new += len(new_hits)
        if incomplete:
            partial_watches.append({"watch_key": str(w.get("watch_key") or ""), "label": str(w.get("label") or "")[:140]})
        # Only an explicit Mark seen action clears previously displayed alerts.
        previous = [p for p in (w.get("new_titles") or []) if isinstance(p, (dict, str))]
        prior_titles = {str(p.get("title") or "").strip().casefold() if isinstance(p, dict) else p.strip().casefold() for p in previous}
        new_picks_payload = previous + [p for p in new_picks_payload if p["title"].casefold() not in prior_titles]
        saved_new_count = len(new_hits) + max(0, int(w.get("new_count") or 0))
        saved = smart_db.upsert_topic_watch(
            w["watch_key"],
            cat,
            w["label"],
            w["prompt"],
            plan=w.get("plan"),
            seen_titles=merged_seen,
            last_count=len(picks),
            new_count=saved_new_count,
            new_titles=new_picks_payload[:12],
        )
        updated.append(saved)
        if progress:
            progress(idx, total, f"Checked watch {idx}/{total}")
    outcome = "failed" if errors and not checked else "partial" if errors or partial_watches or deferred else "completed" if checked else "not_checked"
    return {
        "ok": True,
        "outcome": outcome,
        "checked": checked,
        "total": total,
        "eligible_total": len(eligible),
        "deferred": deferred,
        "deferred_watches": [{"watch_key": str(w.get("watch_key") or ""), "label": str(w.get("label") or "")[:140]} for w in eligible[limit:limit + 25]],
        "total_new": total_new,
        "watches": updated,
        "errors": errors,
        "failed": len(errors),
        "partial": len(partial_watches),
        "partial_watches": partial_watches,
    }


def check_picks_availability(category: str, titles: List[str]) -> Dict[str, Any]:
    """Fast local pre-check for Library, Subtitle, and Indexed catalog availability."""
    cat = "adult" if str(category or "").lower() == "adult" else "general"
    clean_titles = [str(t).strip() for t in (titles or []) if str(t).strip()][:100]
    status_by_title: Dict[str, Dict[str, Any]] = {}
    if not clean_titles:
        return {"ok": True, "status_by_title": status_by_title}

    with db.get_connection() as conn:
        lib_rows = conn.execute(
            "SELECT LOWER(title) AS lt, has_subtitle, subtitle_lang FROM media_items WHERE title IS NOT NULL"
        ).fetchall()
        lib_map = {
            str(r["lt"]): {"has_subtitle": bool(r["has_subtitle"]), "subtitle_lang": str(r["subtitle_lang"] or "")}
            for r in lib_rows if r["lt"]
        }
        curated_rows = conn.execute(
            "SELECT LOWER(title) AS lt FROM curated_films WHERE title IS NOT NULL"
        ).fetchall()
        curated_set = {str(r["lt"]) for r in curated_rows if r["lt"]}
        ds_rows = conn.execute(
            "SELECT LOWER(title) AS lt FROM ds_browse_items WHERE title IS NOT NULL "
            "UNION SELECT LOWER(title) AS lt FROM ds_selected_items WHERE title IS NOT NULL "
            "UNION SELECT LOWER(title) AS lt FROM ds_catalog_items WHERE title IS NOT NULL"
        ).fetchall()
        ds_set = {str(r["lt"]) for r in ds_rows if r["lt"]}

    for t in clean_titles:
        low = t.lower()
        in_lib = low in lib_map
        sub_info = lib_map.get(low) or {}
        indexed = (low in ds_set) if cat == "adult" else (low in curated_set)
        if not indexed and cat == "adult":
            # Prefix/code match in adult index cache (e.g. "SDMM-123 ...")
            code_match = re.match(r"^([a-z]{2,6}-\d{2,5})\b", low)
            if code_match:
                code_prefix = code_match.group(1)
                indexed = any(code_prefix in ds_title for ds_title in ds_set)
        if in_lib:
            ready_label = "In Library + Sub" if sub_info.get("has_subtitle") else "In Library"
        elif indexed:
            ready_label = "Indexed Ready"
        else:
            ready_label = "Search Needed"
        status_by_title[low] = {
            "in_library": in_lib,
            "has_subtitle": bool(sub_info.get("has_subtitle")),
            "indexed": indexed,
            "ready_label": ready_label,
        }
    return {"ok": True, "status_by_title": status_by_title}
