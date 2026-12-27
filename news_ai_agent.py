"""Smart News AI Agent Orchestrator (LLM Router + Taste Profile + Real-Time Scraper)."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

import ai_llm_client as llm_client
import database_manager as db
import news_scraper_engine as scraper
import reference_catalog_service as ref_cat
import smart_news_db as smart_db
import smart_news_service as news_svc
import taste_profile_service as taste_svc
from task_state import TASK_MGR, TaskCancelled

WATCH_CHECK_REFRESH_SECONDS = 30 * 60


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

    cleaned = re.sub(
        r"\b(cari|carikan|buatkan|daftar|film|movies?|television|projects?|starring|featuring|emphasizing|recent|yang|belum ada di library|not in library|top \d+|best|terbaik|tolong)\b",
        " ",
        q,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.-") or q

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
        w in low for w in ("european", "czech", "iafd", "performer", "performers")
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
        # Only pull ref_ctx search_seeds if the prompt actually matched a series/seed, not generic P1 fallback.
        if ref_ctx.get("series") or ref_ctx.get("releases"):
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
    note = f"Searching {'curated archive & TMDB' if is_cinema_erotica else 'TMDB'} for '{person_name or cleaned}'"
    if target_sources:
        note += f" and {', '.join(target_sources)}"
    if hints:
        note += f" · {hints[0]}"
    elif top_genres:
        note += f", weighted toward your {', '.join(top_genres)} taste."

    if is_cinema_erotica:
        content_hint = "cinema_archive"
    elif is_fanza_jav or ("jav" in low and not is_reality_variety and not is_european_studio):
        content_hint = "jav"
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
            "You are an adult/JAV media curation planner for TorBoxMediaHub. "
            "CRITICAL: NEVER invent, translate, or fabricate English movie titles (such as 'Street Scouting Survival' or 'Audition Trap'). "
            "NEVER recommend Gay, homosexual, or LGBT titles. "
            "Deprioritize hardcore, BDSM, and anal content; strongly prefer softcore, story-driven drama, cinema erotica, narrative features, reality-style, variety/game-show, and documentary-style formats. "
            "NEVER use generic studio prefixes (such as 'MIGD', 'SSIS', 'MIDV', 'IPZZ', 'STARS') for thematic/story requests because studio prefixes return unrelated movies. "
            "Only use a series prefix if the series itself IS the requested theme (e.g. 'SDMM' for Magic Mirror). "
            "For story/theme prompts (e.g. 'jebakan suami istri', 'cheating wife', 'office'), put 3-5 concise ENGLISH thematic keywords that appear in ThePornDB titles/descriptions in adult_search_queries (e.g. ['cheating wife', 'married woman', 'husband', 'blackmail', 'ntr']). "
            "Only include an entry in recommended_titles if it is an exact verified JAV code (e.g. 'SDMM-123'). Otherwise leave recommended_titles as []. "
            "Return JSON only with keys: "
            "content_hint ('jav'|'english_adult'|'all'), "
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
            "Given the user's request and their taste profile, directly recommend real, accurate titles AND provide a structured search plan. "
            "Return a compact JSON object with keys: "
            "recommended_titles (array of 6-10 objects: {\"title\": string, \"year\": integer|null, \"media_type\": \"movie\"|\"tv\", \"reason\": string}), "
            "person_name (string or empty if not asking about a specific actor/actress/director), "
            "search_query (concise English search keywords), "
            "year_min (integer or null), year_max (integer or null), "
            f"target_sources (array of 0-2 keys from {allowed_sources}; only include if the user asks for awards/editorial lists, otherwise []), "
            "agent_note (1 short English sentence explaining the curation)."
        )
    ref_ctx = ref_cat.query_reference_context(category, prompt, limit=4)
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
    if ref_ctx.get("matched_preferences"):
        ref_lines.append("Strong-signal preferred themes: " + ", ".join(ref_ctx["matched_preferences"][:6]))
    if ref_ctx.get("releases"):
        ref_titles = ", ".join(str(r.get("title") or "") for r in ref_ctx["releases"][:5] if r.get("title"))
        if ref_titles:
            ref_lines.append(f"Verified reference titles/codes: {ref_titles}")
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
    return {
        "plan": plan,
        "provider": res.get("provider") or "local_heuristic",
        "model": res.get("model") or "",
        "fallback": bool(res.get("fallback", True)),
        "degraded": bool(res.get("degraded", res.get("fallback", True))),
        "llm_error": res.get("error") or "",
    }


def _heuristic_chat_narrow(category: str, messages: List[Dict[str, str]], taste_record: Dict[str, Any]) -> Dict[str, Any]:
    last_user = ""
    for m in reversed(messages):
        if m.get("role") == "user":
            last_user = str(m.get("content") or "").strip()
            break
    plan = _heuristic_plan(category, last_user, taste_record)
    low = last_user.lower()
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
                f"I prepared a search plan for '{last_user}'. "
                "Reply to narrow down year, sub-genre, or performer, or click Approve & Execute Search."
            )
            refinements = ["2023–2026 releases only", "Exclude titles in Library"]
    else:
        reply = (
            f"I prepared a curation plan for '{last_user}'. "
            "Would you like to narrow down release years, mood, or sub-genre, or click Approve & Execute Search?"
        )
        refinements = ["2020–2026 releases only", "Focus on drama & mystery", "Exclude titles in Library"]
    return {
        "assistant_reply": reply,
        "suggested_refinements": refinements,
        "proposed_plan": plan,
        "ready_to_execute": True,
    }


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
    if clean_prompt and (not history or history[-1].get("content") != clean_prompt):
        history.append({"role": "user", "content": clean_prompt})
    if not history:
        return {"ok": False, "error": "Enter a prompt first."}

    TASK_MGR.raise_if_cancelled()
    smart_db.init_smart_db()
    taste_record = taste_svc.build_taste_profile(cat) if use_taste else {}
    taste_summary = str(taste_record.get("summary_text") or "") if use_taste else ""

    convo_text = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in history[-8:])
    if cat == "adult":
        sys_prompt = (
            "You are an interactive media curation assistant for TorBoxMediaHub (18+ / JAV). "
            "Your job is to have a brief narrow-down Q&A with the user BEFORE running the search, and propose an accurate search plan. "
            "CRITICAL: NEVER invent fake English movie titles and NEVER use generic studio prefixes (like MIGD/SSIS/MIDV) for thematic requests. "
            "Use concise ENGLISH thematic keywords that match ThePornDB titles/descriptions (e.g. 'cheating wife', 'married woman', 'blackmail', 'husband', 'ntr'). "
            "Reply in the same language as the user (Indonesian if user writes Indonesian, English if English). "
            "Return JSON only with keys: "
            "assistant_reply (1-2 friendly sentences clarifying/narrowing down sub-themes or confirming the search plan), "
            "suggested_refinements (array of 2-4 short clickable follow-up options to narrow down), "
            "ready_to_execute (boolean, true when a clear search plan is ready), "
            "proposed_plan (object with keys: content_hint ('jav'|'english_adult'|'all'), adult_search_queries (array of 3-5 English thematic keywords), "
            "recommended_titles (array, [] unless exact verified JAV code), person_name (string), search_query (string), year_min (int|null), year_max (int|null), target_sources (array), agent_note (string))."
        )
    else:
        sys_prompt = (
            "You are an interactive film & TV curation assistant for TorBoxMediaHub. "
            "Have a brief narrow-down Q&A with the user BEFORE running the search, and propose a structured curation plan. "
            "Reply in the same language as the user (Indonesian if user writes Indonesian, English if English). "
            "Return JSON only with keys: "
            "assistant_reply (1-2 friendly sentences asking a helpful narrow-down question or confirming the plan), "
            "suggested_refinements (array of 2-4 short clickable follow-up options to narrow down), "
            "ready_to_execute (boolean, true when a clear search plan is ready), "
            "proposed_plan (object with keys: recommended_titles (array of 6-15 {\"title\", \"year\", \"media_type\", \"reason\"}), "
            "person_name (string), search_query (string), year_min (int|null), year_max (int|null), target_sources (array), agent_note (string))."
        )

    user_prompt = (
        f"Category: {cat}\n"
        + (f"Learned taste: {taste_summary}\n" if taste_summary else "")
        + f"Conversation:\n{convo_text}\nOutput JSON only."
    )
    res = llm_client.generate_json(
        sys_prompt,
        user_prompt,
        fallback_fn=lambda: _heuristic_chat_narrow(cat, history, taste_record),
        timeout_s=20.0,
    )
    TASK_MGR.raise_if_cancelled()
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    if not data.get("assistant_reply") or not isinstance(data.get("proposed_plan"), dict):
        data = _heuristic_chat_narrow(cat, history, taste_record)

    return {
        "ok": True,
        "category": cat,
        "provider": res.get("provider") or "local_heuristic",
        "model": res.get("model") or "",
        "fallback": bool(res.get("fallback", True)),
        "degraded": bool(res.get("degraded", res.get("fallback", True))),
        "assistant_reply": str(data.get("assistant_reply") or ""),
        "suggested_refinements": list(data.get("suggested_refinements") or [])[:4],
        "ready_to_execute": bool(data.get("ready_to_execute", True)),
        "proposed_plan": data.get("proposed_plan") or {},
        "scraper_capabilities": scraper.get_scraper_capabilities(),
    }


def _search_local_jav_catalog(
    queries: List[str],
    *,
    keywords_tag: str = "",
    limit: int = 35,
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
    plan = planned["plan"]
    search_query = str(plan.get("search_query") or clean_prompt).strip()
    tmdb_key = str(db.get_settings().get("tmdb_api_key") or "").strip()

    combined: List[Dict[str, Any]] = []
    seen_titles: set[str] = set()

    def _push_pick(row: Dict[str, Any]) -> None:
        title = str(row.get("title") or "").strip()
        if not title or ref_cat.is_blocked_reference(title) or title.lower() in seen_titles:
            return
        if cat == "adult":
            hay = f"{title} {row.get('reason') or ''} {' '.join(str(g) for g in (row.get('genres') or []))}"
            if ref_cat.is_excluded_adult_content(hay):
                return
            row["_pref_delta"] = ref_cat.adult_preference_score_delta(hay)
        seen_titles.add(title.lower())
        combined.append(row)

    # 1. Direct LLM-curated titles (grounded against TMDB for general, or JAV code/ThePornDB for adult).
    _jav_code_re = re.compile(r"\b[A-Z]{2,6}-\d{2,5}\b")
    rec_titles = plan.get("recommended_titles") or []
    if isinstance(rec_titles, list):
        for idx, rec in enumerate(rec_titles[:20]):
            if not isinstance(rec, dict) or not rec.get("title"):
                continue
            rec_title = str(rec["title"]).strip()
            rec_year = rec.get("year") if isinstance(rec.get("year"), int) else None
            rec_type = str(rec.get("media_type") or "multi").strip().lower()
            rec_reason = str(rec.get("reason") or "").strip()
            if cat == "adult":
                # Never surface unverified invented English phrases as clickable Adult/JAV titles.
                has_jav_code = bool(_jav_code_re.search(rec_title.upper()))
                if str(plan.get("content_hint") or "") == "cinema_archive" and not has_jav_code:
                    resolved_cinema = (
                        news_svc.tmdb_lookup_title(rec_title, tmdb_key, year=rec_year, media_type="movie")
                        if tmdb_key
                        else None
                    )
                    pick_row = {
                        "pick_key": "cinema_" + hashlib.sha1(f"{rec_title.lower()}|{rec_year or ''}".encode("utf-8")).hexdigest()[:14],
                        "category": "adult",
                        "title": resolved_cinema["title"] if resolved_cinema else rec_title,
                        "year": resolved_cinema.get("year") if resolved_cinema else rec_year,
                        "score_label": resolved_cinema.get("score_label", "") if resolved_cinema else (rec_reason or "Archive Cinema"),
                        "award_status": rec_reason[:60] if rec_reason else "Archive Cinema",
                        "genres": ["Classic", "Cinema Erotica"],
                        "keywords": [clean_prompt],
                        "poster_url": resolved_cinema.get("poster_url", "") if resolved_cinema else "",
                        "source_name": "TMDB · Archive" if resolved_cinema else "Archive Cinema",
                        "source_url": "",
                        "rank_order": idx + 1,
                        "taste_reason": rec_reason,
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
                    if str(plan.get("content_hint") or "") == "cinema_archive":
                        resolved_cinema = (
                            news_svc.tmdb_lookup_title(rec_title, tmdb_key, year=rec_year, media_type="movie")
                            if tmdb_key
                            else None
                        )
                        pick_row = {
                            "pick_key": "cinema_" + hashlib.sha1(f"{rec_title.lower()}|{rec_year or ''}".encode("utf-8")).hexdigest()[:14],
                            "category": "adult",
                            "title": resolved_cinema["title"] if resolved_cinema else rec_title,
                            "year": resolved_cinema.get("year") if resolved_cinema else rec_year,
                            "score_label": resolved_cinema.get("score_label", "") if resolved_cinema else (rec_reason or "Archive Cinema"),
                            "award_status": rec_reason[:60] if rec_reason else "Archive Cinema",
                            "genres": ["Classic", "Cinema Erotica"],
                            "keywords": [clean_prompt],
                            "poster_url": resolved_cinema.get("poster_url", "") if resolved_cinema else "",
                            "source_name": "TMDB · Archive" if resolved_cinema else "Archive Cinema",
                            "source_url": "",
                            "rank_order": idx + 1,
                            "taste_reason": rec_reason,
                        }
                        smart_db.upsert_pick(pick_row)
                        _push_pick(pick_row)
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
                        "source_url": "",
                        "rank_order": idx + 1,
                        "taste_reason": rec_reason,
                    }
                    smart_db.upsert_pick(pick_row)
                    _push_pick(pick_row)
                    continue

            resolved = (
                news_svc.tmdb_lookup_title(rec_title, tmdb_key, year=rec_year, media_type=rec_type)
                if (cat == "general" and tmdb_key)
                else None
            )
            title = resolved["title"] if resolved else rec_title
            year = resolved.get("year") if resolved else rec_year
            poster_url = resolved.get("poster_url", "") if resolved else ""
            score_label = resolved.get("score_label", "") if resolved else (planned["provider"].title())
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
                "source_name": "AI Curator" if not resolved else "AI + TMDB",
                "source_url": "",
                "rank_order": idx + 1,
                "taste_reason": rec_reason,
            }
            smart_db.upsert_pick(pick_row)
            _push_pick(pick_row)

    # 1a. Relational Artists DB & JavWord filmography lookup when a performer/director is targeted.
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
            for w_idx, w in enumerate(works_sorted[:25]):
                if len(combined) >= 100:
                    break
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
    except Exception:
        pass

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
            # Keep cinema_archive results strictly on-topic (TMDB + curated archive picks, no clip-site noise).
            pass
        else:
            if content_hint in ("jav", "all"):
                local_jav_picks = _search_local_jav_catalog(adult_queries or [clean_prompt], keywords_tag=clean_prompt, limit=30)
                for l_pick in local_jav_picks:
                    if len(combined) >= 100:
                        break
                    smart_db.upsert_pick(l_pick)
                    _push_pick(l_pick)

            # Local ds_catalog_items (5,000+ indexed 18+/JAV releases) + ds_browse/selected enrichment.
            wants_hardcore = any(w in low_prompt for w in ("anal", "bdsm", "hardcore", "tushy"))
            try:
                terms = [
                    tok
                    for aq in adult_queries[:4]
                    for tok in re.findall(r"[a-z0-9]{3,}", aq.lower())
                    if tok not in ("jav", "the", "and", "with", "for", "adult", "movie", "movies")
                ]
                if not terms and search_query:
                    terms = [t for t in re.findall(r"[a-z0-9]{3,}", search_query.lower()) if t != "jav"]
                if terms:
                    with db.get_connection() as main_conn:
                        cat_rows = main_conn.execute(
                            "SELECT guid, title, cover_url, release_url, category, grabs, site_id FROM ds_catalog_items "
                            "UNION ALL "
                            "SELECT guid, title, cover_url, release_url, category, grabs, '' AS site_id FROM ds_browse_items "
                            "ORDER BY grabs DESC LIMIT 1200"
                        ).fetchall()
                    scored_local: List[tuple[int, int, Dict[str, Any]]] = []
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
                        hits = sum(1 for tok in set(terms) if tok in hay)
                        if hits > 0:
                            scored_local.append((hits, int(row["grabs"] or 0), dict(row)))
                    scored_local.sort(key=lambda x: (x[0], x[1]), reverse=True)
                    for idx, (hits, grabs, row) in enumerate(scored_local[:35]):
                        if len(combined) >= 100:
                            break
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
                            "source_url": row.get("release_url") or "",
                            "rank_order": max(1, 28 - hits * 4) + idx,
                        }
                        smart_db.upsert_pick(pick_row)
                        _push_pick(pick_row)
            except Exception:
                pass

            # Supplement with external configured provider (ThePornDB) after local JAV results.
            try:
                import adult_catalog
                if adult_catalog.configured() and len(combined) < 40:
                    theme_tokens = {
                        tok
                        for q_item in adult_queries
                        for tok in re.findall(r"[a-z0-9]{3,}", q_item.lower())
                        if tok not in ("jav", "the", "and", "with", "for")
                    }
                    for q_idx, aq in enumerate(adult_queries[:4]):
                        if len(combined) >= 100:
                            break
                        cat_res = adult_catalog.search(query=aq, content=content_hint, per_page=25)
                        for r_idx, item in enumerate(cat_res.get("items") or []):
                            v_title = str(item.get("title") or "").strip()
                            v_code = str(item.get("code_id") or "").strip()
                            display_title = f"{v_code} {v_title}".strip() if (v_code and v_code.lower() not in v_title.lower()) else v_title
                            if not display_title:
                                continue
                            hay = f"{display_title} {item.get('description') or ''} {item.get('site') or ''}".lower()
                            theme_hits = sum(1 for tok in theme_tokens if tok in hay)
                            pick_key = "tpdb_" + hashlib.sha1(display_title.lower().encode("utf-8")).hexdigest()[:14]
                            pick_row = {
                                "pick_key": pick_key,
                                "category": "adult",
                                "title": display_title,
                                "year": item.get("year"),
                                "score_label": item.get("site") or ("JAV" if content_hint == "jav" else "ThePornDB"),
                                "award_status": "Verified Release",
                                "genres": [],
                                "keywords": [clean_prompt, aq],
                                "poster_url": item.get("poster_url") or "",
                                "source_name": "ThePornDB",
                                "source_url": "",
                                "rank_order": max(10, 35 - theme_hits * 5) + q_idx * 6 + r_idx,
                                "_theme_hits": theme_hits,
                            }
                            smart_db.upsert_pick(pick_row)
                            _push_pick(pick_row)
            except Exception:
                pass

    # 2. Person / Actor / Director credits on TMDB (e.g. "starring Agnez Mo").
    person_name = str(plan.get("person_name") or "").strip()
    if person_name and cat == "general" and tmdb_key:
        for idx, cred in enumerate(news_svc.tmdb_search_person_credits(person_name, tmdb_key, limit=40)):
            pick_key = "person_" + hashlib.sha1(f"{cat}|{person_name.lower()}|{cred['title'].lower()}".encode("utf-8")).hexdigest()[:14]
            pick_row = {
                "pick_key": pick_key,
                "category": cat,
                "title": cred["title"],
                "year": cred.get("year"),
                "score_label": cred.get("score_label") or "TMDB",
                "award_status": cred.get("media_type", "movie").upper(),
                "genres": [],
                "keywords": [clean_prompt, person_name],
                "poster_url": cred.get("poster_url") or "",
                "source_name": cred.get("source_name") or "TMDB",
                "source_url": "",
                "rank_order": 20 + idx,
            }
            smart_db.upsert_pick(pick_row)
            _push_pick(pick_row)

    # 3. Topic / Discover / Local catalog fallback when more picks are needed.
    TASK_MGR.raise_if_cancelled()
    if len(combined) < 40 and str(plan.get("content_hint") or "") != "cinema_archive":
        topic_res = news_svc.explore_topic(
            cat,
            search_query,
            label=clean_prompt,
            refresh=refresh,
            limit=80,
        )
        is_jav_prompt = cat == "adult" and "jav" in clean_prompt.lower()
        for p in topic_res.get("picks") or []:
            if is_jav_prompt:
                t_up = str(p.get("title") or "").upper()
                if not _jav_code_re.search(t_up) and "jav" not in str(p.get("score_label") or "").lower():
                    continue
            _push_pick(p)

    # 4. External editorial scraping (only when target_sources requested).
    raw_scrape_notes: List[str] = []
    scraped_any = False
    target_sources = plan.get("target_sources") or []
    if isinstance(target_sources, list):
        for idx, src_key in enumerate(target_sources[:2]):
            TASK_MGR.raise_if_cancelled()
            url = scraper.SOURCE_TARGET_URLS.get(str(src_key or "").strip())
            if not url:
                continue
            src_label = str(src_key).replace("_", " ").title()
            scraped = scraper.scrape_source_live(
                url,
                source_name=src_label,
                category=cat,
                use_playwright=use_playwright,
                force=refresh,
                limit=30,
            )
            items = scraped.get("items") or []
            if items:
                scraped_any = True
                if scraped.get("note"):
                    raw_scrape_notes.append(f"{src_label}: {scraped['note']}")
            elif scraped.get("note"):
                raw_scrape_notes.append(f"{src_label}: {scraped['note']}")
            for rank_offset, item in enumerate(items):
                title = str(item.get("title") or "").strip()
                if not title or title.lower() in seen_titles:
                    continue
                pick_key = "agent_" + hashlib.sha1(f"{cat}|{src_key}|{title.lower()}".encode("utf-8")).hexdigest()[:14]
                pick_row = {
                    "pick_key": pick_key,
                    "category": cat,
                    "title": title,
                    "year": item.get("year"),
                    "score_label": item.get("score_label") or src_label,
                    "award_status": "Live Scraped",
                    "genres": item.get("genres") or [],
                    "keywords": [clean_prompt],
                    "poster_url": item.get("poster_url") or "",
                    "source_name": src_label,
                    "source_url": item.get("source_url") or url,
                    "rank_order": 50 + idx * 15 + rank_offset,
                }
                smart_db.upsert_pick(pick_row)
                _push_pick(pick_row)

    scrape_notes = raw_scrape_notes if (scraped_any or not combined) else []

    year_min = plan.get("year_min")
    year_max = plan.get("year_max")
    if isinstance(year_min, int):
        filtered = [p for p in combined if not p.get("year") or int(p["year"]) >= year_min]
        if filtered:
            combined = filtered
    if isinstance(year_max, int):
        filtered = [p for p in combined if not p.get("year") or int(p["year"]) <= year_max]
        if filtered:
            combined = filtered

    combined = news_svc._attach_library_matches(combined)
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

    combined.sort(
        key=lambda p: (
            1 if p.get("in_library") else 0,
            -(int(p.get("taste_score") or 0)) if use_taste else 0,
            int(p.get("rank_order") or 999),
        )
    )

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
        "total": len(combined[:100]),
        "picks": combined[:100],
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
    selected = watches[:limit]
    if only_stale and not force:
        selected = [w for w in selected if _watch_needs_refresh(w, force=False)]
    total = len(selected)
    checked = 0
    total_new = 0
    updated: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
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
        except TaskCancelled:
            raise
        except Exception as exc:
            errors.append({
                "watch_key": w.get("watch_key", ""),
                "label": w.get("label", ""),
                "error": f"{type(exc).__name__}: {exc}"[:300],
            })
            if progress:
                progress(idx, total, f"Watch failed: {w.get('label') or w.get('prompt') or ''}")
            continue
        checked += 1
        picks = list(res.get("picks") or [])
        person_name = str((w.get("plan") or {}).get("person_name") or "").strip()
        if person_name and cat == "adult":
            try:
                import artists_service
                detail = artists_service.get_artist_detail(person_name, limit=25)
                if detail.get("ok"):
                    existing_low = {str(p.get("title") or "").strip().lower() for p in picks if p.get("title")}
                    for wk in detail.get("works") or []:
                        wt = str(wk.get("code") or wk.get("title") or "").strip()
                        if wt and wt.lower() not in existing_low:
                            existing_low.add(wt.lower())
                            picks.append({
                                "title": wt,
                                "code": str(wk.get("code") or ""),
                                "year": wk.get("year") or "",
                                "cover_url": str(wk.get("poster_url") or ""),
                                "source": str(wk.get("source") or "Artist Works"),
                                "in_library": bool(wk.get("in_library")),
                            })
            except Exception:
                pass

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
                "code": str(p.get("code") or "")[:40],
                "year": p.get("year") or "",
                "cover_url": str(p.get("cover_url") or "")[:500],
                "source": str(p.get("source") or "")[:80],
                "in_library": bool(p.get("in_library")),
            })
        merged_seen = list(dict.fromkeys(list(prev_seen) + current_titles))[:150]
        total_new += len(new_hits)
        saved = smart_db.upsert_topic_watch(
            w["watch_key"],
            cat,
            w["label"],
            w["prompt"],
            plan=w.get("plan"),
            seen_titles=merged_seen,
            last_count=len(picks),
            new_count=len(new_hits),
            new_titles=new_picks_payload[:12],
        )
        updated.append(saved)
        if progress:
            progress(idx, total, f"Checked watch {idx}/{total}")
    return {
        "ok": True,
        "checked": checked,
        "total": total,
        "total_new": total_new,
        "watches": updated,
        "errors": errors,
        "failed": len(errors),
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
