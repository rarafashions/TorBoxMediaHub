"""Smart News AI Agent Orchestrator (LLM Router + Taste Profile + Real-Time Scraper)."""

from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, List, Optional

import ai_llm_client as llm_client
import news_scraper_engine as scraper
import smart_news_db as smart_db
import smart_news_service as news_svc
import taste_profile_service as taste_svc


def _heuristic_plan(category: str, prompt: str, taste_record: Dict[str, Any]) -> Dict[str, Any]:
    """Deterministic fallback intent parser when no external LLM is configured or reachable."""
    q = str(prompt or "").strip()
    low = q.lower()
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
        if not target_sources:
            target_sources = ["avn_awards", "imdb_adult_lists"]
    else:
        if any(w in low for w in ("rotten", "tomatoes", "fresh", "popular")):
            target_sources.append("rotten_tomatoes")
        if any(w in low for w in ("imdb", "top", "best", "list")):
            target_sources.append("imdb_curated")
        if "letterboxd" in low or "indie" in low or "hidden" in low:
            target_sources.append("letterboxd")
        if "metacritic" in low or "critic" in low:
            target_sources.append("metacritic_movies")
        if not target_sources:
            target_sources = ["rotten_tomatoes", "imdb_curated"]

    cleaned = re.sub(
        r"\b(cari|carikan|buatkan|daftar|film|movies?|yang|belum ada di library|not in library|top \d+|best|terbaik|tolong)\b",
        " ",
        q,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.-") or q

    profile = (taste_record or {}).get("profile") or {}
    top_genres = [g["name"] for g in (profile.get("top_genres") or [])[:2]]
    note = f"Matched query '{cleaned}' against TMDB and {', '.join(target_sources)}"
    if top_genres:
        note += f", weighted toward your {', '.join(top_genres)} taste."

    return {
        "search_query": cleaned,
        "year_min": year_min,
        "year_max": year_max,
        "target_sources": target_sources[:2],
        "agent_note": note,
    }


def _llm_plan(category: str, prompt: str, taste_record: Dict[str, Any]) -> Dict[str, Any]:
    taste_summary = str((taste_record or {}).get("summary_text") or "")
    allowed_sources = (
        ["avn_awards", "xbiz_awards", "imdb_adult_lists"]
        if category == "adult"
        else ["tmdb_curated", "rotten_tomatoes", "imdb_curated", "letterboxd", "metacritic_movies", "trakt_trending"]
    )
    sys_prompt = (
        "You are a media curation planner for TorBoxMediaHub. "
        "Return a compact JSON object with keys: "
        "search_query (string, concise English keywords for TMDB/search), "
        "year_min (integer or null), year_max (integer or null), "
        f"target_sources (array of up to 2 keys from {allowed_sources}), "
        "agent_note (1 short English sentence explaining the plan)."
    )
    user_prompt = (
        f"Category: {category}\n"
        f"User prompt: {prompt}\n"
        f"Learned user taste: {taste_summary}\n"
        "Output JSON only."
    )
    res = llm_client.generate_json(
        sys_prompt,
        user_prompt,
        fallback_fn=lambda: _heuristic_plan(category, prompt, taste_record),
        timeout_s=18.0,
    )
    plan = res.get("data") if isinstance(res.get("data"), dict) else {}
    if not plan.get("search_query"):
        plan = _heuristic_plan(category, prompt, taste_record)
    return {
        "plan": plan,
        "provider": res.get("provider") or "local_heuristic",
        "model": res.get("model") or "",
        "fallback": bool(res.get("fallback", True)),
        "llm_error": res.get("error") or "",
    }


def ask_news_agent(
    category: str,
    prompt: str,
    *,
    use_playwright: bool = True,
    exclude_in_library: bool = False,
    refresh: bool = False,
) -> Dict[str, Any]:
    """Run the full AI Agent loop: Taste Profile -> LLM Plan -> Live Scrape -> DB Persist -> Score."""
    cat = "adult" if str(category or "").lower() == "adult" else "general"
    clean_prompt = str(prompt or "").strip()
    if not clean_prompt:
        return {"ok": False, "error": "Enter a prompt or topic first.", "picks": []}

    smart_db.init_smart_db()
    taste_svc.record_event(cat, "ai_prompt", clean_prompt, label=clean_prompt, weight=1.5)
    taste_record = taste_svc.build_taste_profile(cat)

    planned = _llm_plan(cat, clean_prompt, taste_record)
    plan = planned["plan"]
    search_query = str(plan.get("search_query") or clean_prompt).strip()

    topic_res = news_svc.explore_topic(
        cat,
        search_query,
        label=clean_prompt,
        refresh=refresh,
    )
    combined: List[Dict[str, Any]] = list(topic_res.get("picks") or [])
    seen_titles = {str(p.get("title") or "").strip().lower() for p in combined if p.get("title")}

    scrape_notes: List[str] = []
    target_sources = plan.get("target_sources") or []
    if isinstance(target_sources, list):
        for idx, src_key in enumerate(target_sources[:2]):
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
                limit=10,
            )
            if scraped.get("note"):
                scrape_notes.append(f"{src_label}: {scraped['note']}")
            for rank_offset, item in enumerate(scraped.get("items") or []):
                title = str(item.get("title") or "").strip()
                if not title or title.lower() in seen_titles:
                    continue
                seen_titles.add(title.lower())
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
                combined.append(pick_row)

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
    if exclude_in_library:
        combined = [p for p in combined if not p.get("in_library")]

    for p in combined:
        scored = taste_svc.score_pick_for_taste(p, taste_record)
        p["taste_score"] = scored["taste_score"]
        p["taste_reason"] = scored["taste_reason"]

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
            -(int(p.get("taste_score") or 0)),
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
        "picks": combined[:24],
    }


def get_personalized_picks(
    category: str,
    *,
    limit: int = 10,
    refresh_taste: bool = False,
) -> Dict[str, Any]:
    """Return personalized 'For You' recommendations based on the learned user taste profile."""
    cat = "adult" if str(category or "").lower() == "adult" else "general"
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
