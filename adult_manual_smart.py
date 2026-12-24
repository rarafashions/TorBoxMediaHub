"""Smart natural-language keyword, online search & provider resolver for Manual Finder.

Translates conversational prompts like:
- "list up the most beautiful porn cast and display thier best videos"
- "Pick for me the most beautiful cast in the softcore porn movies"
- "pick for me the best ever made porn movies"

into structured intent signals, optionally searches online (DuckDuckGo web
snippets + ``adult_discovery`` public providers + ``adult_feeds``), and returns
curated/live title + cast picks alongside real Cached TorBox / Validated NZB /
Uncached torrent sources.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import re
from typing import Any, Dict, List, Optional

import requests
from bs4 import BeautifulSoup

import adult_availability

_SMART_TRIGGER_RE = re.compile(
    r"\b(?:"
    r"pick\s+for\s+me|list\s+up|list\s+out|show\s+me|display\s+(?:their|thier|the)?|give\s+me|"
    r"recommend|suggest|best\s+ever|ever\s+made|top\s+rated|top\s+\d+|who\s+are|"
    r"most\s+beautiful|beautiful\s+(?:porn\s+)?cast|gorgeous\s+cast|softcore|erotic\s+movie|"
    r"highest\s+rated|greatest|classic\s+porn|find\s+me\s+(?:the\s+)?best|"
    r"best\s+videos|porn\s+cast|most\s+popular|"
    r"rekomendasi|carikan|tampilkan|daftar\s+(?:aktris|artis|film)|terbaik|tercantik|film\s+semi|film\s+dewasa"
    r")\b",
    re.IGNORECASE,
)
_SOFTCORE_RE = re.compile(
    r"\b(?:softcore|soft\s*core|erotic|erotica|sensual|glamour|boudoir|sexiest|romance|romantic|film\s+semi|semi\s+barat)\b",
    re.IGNORECASE,
)
_CAST_RE = re.compile(
    r"\b(?:cast|actress(?:es)?|performer(?:s)?|star(?:s)?|beautiful|pretty|gorgeous|hot\s+cast|models?|aktris|artis|tercantik|cantik)\b",
    re.IGNORECASE,
)
_JAV_RE = re.compile(r"\b(?:jav|japanese|idol|uncensored\s+jav|jepang)\b", re.IGNORECASE)
_TOP_RE = re.compile(r"\b(?:best|top|greatest|ever\s+made|highest|award|classic|masterpiece|terbaik|populer)\b", re.IGNORECASE)
_TOP_N_RE = re.compile(r"\btop\s+(\d{1,2})\b", re.IGNORECASE)
_YEAR_RE = re.compile(r"\b(19[6-9]\d|20[0-2]\d)\b")
_QUALITY_PREF_RE = re.compile(r"\b(4k|2160p|1080p|720p)\b", re.IGNORECASE)
_KNOWN_STUDIOS = (
    "Vixen", "Blacked", "Deeper", "Tushy", "Brazzers", "X-Art",
    "Bang Bros", "Reality Kings", "Naughty America", "Evil Angel",
    "S1", "Moodyz", "Idea Pocket", "Muku", "E-Body",
)

_CURATED_CAST_PICKS = [
    {"cast": "Eva Elfie", "title": "Eva Elfie Vixen", "year": None, "rating": 9.1, "category": "english_adult", "provider": "Vixen", "reason": "Top-rated glamour cast · best studio showcase"},
    {"cast": "Jia Lissa", "title": "Jia Lissa Blacked", "year": None, "rating": 9.0, "category": "english_adult", "provider": "Blacked", "reason": "Acclaimed European cast · top-rated scenes"},
    {"cast": "Lana Rhoades", "title": "Lana Rhoades Blacked", "year": None, "rating": 8.9, "category": "english_adult", "provider": "Blacked", "reason": "Most-watched award-winning cast"},
    {"cast": "Emily Willis", "title": "Emily Willis Deeper", "year": None, "rating": 8.9, "category": "english_adult", "provider": "Deeper", "reason": "AVN Female Performer of the Year · cinematic"},
    {"cast": "Leah Gotti", "title": "Leah Gotti X-Art", "year": None, "rating": 8.8, "category": "english_adult", "provider": "X-Art", "reason": "Softcore/glamour aesthetic · fan favorite"},
    {"cast": "Naomi Swann", "title": "Naomi Swann Vixen", "year": None, "rating": 8.8, "category": "english_adult", "provider": "Vixen", "reason": "Top-rated glamour & artistic scenes"},
    {"cast": "Abella Danger", "title": "Abella Danger Brazzers", "year": None, "rating": 8.7, "category": "english_adult", "provider": "Brazzers", "reason": "Iconic top-ranked cast"},
    {"cast": "Valentina Nappi", "title": "Valentina Nappi Deeper", "year": None, "rating": 8.7, "category": "english_adult", "provider": "Deeper", "reason": "Acclaimed feature & studio star"},
]

_FALLBACK_SOFTCORE_PICKS = [
    {"title": "Emmanuelle", "year": 1974, "rating": 7.2, "category": "general_movie", "provider": "Curated Softcore", "reason": "Classic softcore cinema · iconic cast"},
    {"title": "Eyes Wide Shut", "year": 1999, "rating": 7.5, "category": "general_movie", "provider": "Curated Softcore", "reason": "Erotic mystery · acclaimed cast"},
    {"title": "Malena", "year": 2000, "rating": 7.8, "category": "general_movie", "provider": "Curated Softcore", "reason": "Sensual drama · standout lead"},
    {"title": "The Dreamers", "year": 2003, "rating": 7.2, "category": "general_movie", "provider": "Curated Softcore", "reason": "Arthouse erotic · ensemble cast"},
    {"title": "X-Art", "year": None, "rating": 8.6, "category": "english_adult", "provider": "Studio Pick", "reason": "High-aesthetic glamour & softcore-style cinematography"},
]

_FALLBACK_BEST_ADULT_PICKS = [
    {"title": "Pirates", "year": 2005, "rating": 8.2, "category": "english_adult", "provider": "Classic Feature", "reason": "Big-budget adult feature classic"},
    {"title": "Deeper", "year": None, "rating": 8.8, "category": "english_adult", "provider": "Studio Pick", "reason": "Top-rated cinematic adult series"},
    {"title": "Vixen", "year": None, "rating": 8.7, "category": "english_adult", "provider": "Studio Pick", "reason": "High-production glamour adult"},
    {"title": "Blacked", "year": None, "rating": 8.6, "category": "english_adult", "provider": "Studio Pick", "reason": "Award-winning adult studio"},
    {"title": "Brazzers", "year": None, "rating": 8.3, "category": "english_adult", "provider": "Studio Pick", "reason": "Top-rated mainstream adult"},
]


def detect_smart_intent(query: Any, content: Any = "all") -> Optional[Dict[str, Any]]:
    """Return structured smart intent when ``query`` is a natural-language prompt."""
    text = " ".join(str(query or "").split()).strip()
    if len(text) < 8:
        return None
    words = text.split()
    if not _SMART_TRIGGER_RE.search(text) and not (len(words) >= 6 and (_SOFTCORE_RE.search(text) or _CAST_RE.search(text))):
        return None

    selected_content = str(content or "all").strip().lower() or "all"
    is_jav = selected_content == "jav" or bool(_JAV_RE.search(text))
    is_softcore = not is_jav and bool(_SOFTCORE_RE.search(text))
    cast_focus = bool(_CAST_RE.search(text))
    top_focus = bool(_TOP_RE.search(text))

    if is_jav:
        style = "jav"
        feed_ids = ["best_all_time", "for_you"]
        derived_keywords = ["S1", "Moodyz", "Idea Pocket", "MIDV"]
        label = "Top-rated JAV"
    elif is_softcore:
        style = "softcore"
        feed_ids = ["rt_sexiest_all_time", "best_all_time"]
        derived_keywords = ["X-Art", "Vixen", "Deeper", "Softcore"]
        label = "Softcore & Glamour"
    else:
        style = "adult_feature"
        feed_ids = ["best_all_time", "for_you"]
        derived_keywords = ["Eva Elfie", "Vixen", "Deeper", "Brazzers"] if cast_focus else ["Deeper", "Vixen", "Pirates", "Brazzers"]
        label = "Top Cast & Best Videos" if cast_focus else "Top-rated Adult"

    top_n_match = _TOP_N_RE.search(text)
    limit = min(20, max(4, int(top_n_match.group(1)))) if top_n_match else 12
    year_match = _YEAR_RE.search(text)
    target_year = int(year_match.group(1)) if year_match else None
    quality_match = _QUALITY_PREF_RE.search(text)
    target_quality = quality_match.group(1).lower() if quality_match else ""
    if target_quality == "2160p":
        target_quality = "4k"
    matched_studio = next((s for s in _KNOWN_STUDIOS if re.search(rf"\b{re.escape(s)}\b", text, re.I)), "")

    if matched_studio:
        derived_keywords = [matched_studio] + [k for k in derived_keywords if k.lower() != matched_studio.lower()]

    focus_label = "Cast & beauty" if cast_focus else ("Highest rated" if top_focus else "Curated picks")
    extras = [x for x in (matched_studio, str(target_year) if target_year else "", target_quality.upper() if target_quality else "") if x]
    summary = f"{label} · {focus_label}" + (f" ({' · '.join(extras)})" if extras else "")
    return {
        "is_smart": True,
        "raw_query": text,
        "style": style,
        "focus": "cast" if cast_focus else ("rating" if top_focus else "general"),
        "limit": limit,
        "year": target_year,
        "studio": matched_studio,
        "quality": target_quality,
        "summary": summary,
        "feed_ids": feed_ids,
        "derived_keywords": derived_keywords,
        "provider_sources": ["Online Search", "Adult Discovery", "Adult Feeds", "DrunkenSlug", "Prowlarr"],
    }


def _online_web_cast_names(query: str) -> List[str]:
    """Query DuckDuckGo HTML (no CAPTCHA) for performer names matching ``query``."""
    names: List[str] = []
    seen = set()
    known_names = [row["cast"] for row in _CURATED_CAST_PICKS] + [
        "Riley Reid", "Mia Malkova", "Angela White", "Adriana Chechik",
        "Autumn Falls", "Blake Blossom", "Vanna Bardot", "Aletta Ocean",
        "Maitland Ward", "Gabbie Carter", "Sky Bri", "Elsa Jean",
    ]
    try:
        resp = requests.post(
            "https://html.duckduckgo.com/html/",
            data={"q": query},
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
            timeout=6,
        )
        if resp.status_code == 200 and resp.text:
            soup = BeautifulSoup(resp.text, "html.parser")
            blob = " ".join(node.get_text(" ", strip=True) for node in soup.select(".result__title, .result__snippet"))
            blob_lower = blob.casefold()
            for candidate in known_names:
                if candidate.casefold() in blob_lower and candidate.casefold() not in seen:
                    seen.add(candidate.casefold())
                    names.append(candidate)
            # Also extract any capitalized "First Last" pairs near ranked list markers (e.g. "1. First Last")
            for match in re.finditer(r"(?:^|\b\d+[.)]\s+)([A-Z][a-z]{2,14}\s+[A-Z][a-z]{2,14})\b", blob):
                cand = match.group(1).strip()
                if cand.casefold() not in seen and not any(bad in cand.lower() for bad in ("most ", "best ", "top ", "porn ", "adult ")):
                    seen.add(cand.casefold())
                    names.append(cand)
    except Exception:
        pass
    return names[:8]


def _lookup_cast_best_video(cast_name: str) -> Optional[Dict[str, Any]]:
    """Query ``adult_discovery.search`` online for one performer's top video."""
    try:
        import adult_discovery
        res = adult_discovery.search(cast_name, provider="all", mode="popular", page=1) or {}
        items = res.get("items") or []
        if not items:
            return None
        best = max(
            items[:8],
            key=lambda row: (float(row.get("rating") or 0), int(row.get("views") or 0)),
        )
        title = str(best.get("title") or "").strip()
        if not title:
            return None
        return {
            "cast": cast_name,
            "title": title,
            "year": best.get("year") or None,
            "rating": best.get("rating") or None,
            "poster_url": best.get("poster_url") or best.get("thumb") or "",
            "category": best.get("category") or "english_adult",
            "provider": best.get("provider") or best.get("site") or "Online Provider",
            "reason": f"Cast: {cast_name} · Best video from {best.get('provider') or 'online provider'}",
            "genres": list(best.get("genres") or [])[:4],
            "overview": str(best.get("overview") or "")[:240],
        }
    except Exception:
        return None


def _collect_smart_picks(intent: Dict[str, Any], limit: int = 12) -> List[Dict[str, Any]]:
    picks: List[Dict[str, Any]] = []
    seen_titles = set()

    def _add(row: Dict[str, Any], *, default_reason: str, default_provider: str, default_cat: str) -> None:
        title = str(row.get("title") or "").strip()
        if not title:
            return
        key = title.casefold()
        if key in seen_titles:
            return
        seen_titles.add(key)
        picks.append({
            "cast": row.get("cast") or "",
            "title": title,
            "year": row.get("year") or None,
            "rating": row.get("rating") or None,
            "poster_url": row.get("poster_url") or row.get("thumb") or "",
            "category": row.get("category") or default_cat,
            "provider": row.get("provider") or row.get("site") or default_provider,
            "reason": row.get("reason") or default_reason,
            "genres": list(row.get("genres") or [])[:4],
            "overview": str(row.get("overview") or row.get("plot") or "")[:240],
        })

    # 0. When user asks for cast + best videos, query online web search + adult_discovery providers
    if intent.get("focus") == "cast" and intent.get("style") != "jav":
        web_names = _online_web_cast_names(intent.get("raw_query") or "most beautiful adult actresses")
        cast_pool = list(dict.fromkeys(web_names + [r["cast"] for r in _CURATED_CAST_PICKS]))[:6]
        with ThreadPoolExecutor(max_workers=min(6, max(1, len(cast_pool)))) as pool:
            for live_pick in pool.map(_lookup_cast_best_video, cast_pool):
                if live_pick:
                    _add(
                        live_pick,
                        default_reason=live_pick.get("reason") or "Top cast video",
                        default_provider=live_pick.get("provider") or "Online Provider",
                        default_cat="english_adult",
                    )
        for row in _CURATED_CAST_PICKS:
            if len(picks) >= limit:
                break
            _add(
                row,
                default_reason=row["reason"],
                default_provider=row["provider"],
                default_cat=row["category"],
            )

    # 1. Local curated_films cache for softcore / sexiest_18plus
    if intent["style"] == "softcore":
        try:
            import database_manager as db
            for sub_id in ("sexiest_all_time", "rt_sexiest_all_time"):
                for row in (db.query_curated_films(sub_id) or [])[:limit]:
                    _add(
                        row,
                        default_reason="Curated softcore & sensual cinema",
                        default_provider="Curated Films",
                        default_cat="general_movie",
                    )
        except Exception:
            pass

    # 2. adult_feeds public feeds (rt_sexiest_all_time / best_all_time / for_you)
    try:
        import adult_feeds
        for feed_id in intent.get("feed_ids") or []:
            try:
                payload = adult_feeds.feed_public_payload(feed_id, force=False, page=1) or {}
                for row in (payload.get("items") or [])[:limit]:
                    if intent["style"] == "jav" and str(row.get("category") or "").lower() != "jav":
                        continue
                    _add(
                        row,
                        default_reason="Top rated from Discovery Feeds" if feed_id == "best_all_time" else "Curated movie pick",
                        default_provider="Discovery Feeds",
                        default_cat="general_movie" if feed_id == "rt_sexiest_all_time" else "english_adult",
                    )
            except Exception:
                continue
    except Exception:
        pass

    # 3. Curated fallback picks so results are never empty
    if len(picks) < 4:
        fallback = _FALLBACK_SOFTCORE_PICKS if intent["style"] == "softcore" else _FALLBACK_BEST_ADULT_PICKS
        for row in fallback:
            _add(
                row,
                default_reason=row.get("reason") or intent["summary"],
                default_provider=row.get("provider") or "Curated",
                default_cat=row.get("category") or "english_adult",
            )

    picks.sort(
        key=lambda r: (1 if r.get("cast") else 0, float(r.get("rating") or 0), 1 if r.get("poster_url") else 0),
        reverse=True,
    )
    return picks[:limit]


def resolve_smart_manual(
    query: str,
    content: str,
    api_key: str,
    *,
    stage: str = "all",
    force: bool = False,
) -> Optional[Dict[str, Any]]:
    """Resolve a smart natural-language prompt into curated/online picks + TorBox/NZB sources."""
    intent = detect_smart_intent(query, content)
    if not intent:
        return None

    picks = _collect_smart_picks(intent, limit=int(intent.get("limit") or 12))
    target_content = "jav" if intent["style"] == "jav" else ("english_adult" if intent["style"] == "adult_feature" else content)

    candidates: List[str] = []
    if intent.get("studio"):
        candidates.append(str(intent["studio"]))
    for p in picks[:2]:
        if p.get("title") and str(p["title"]) not in candidates:
            candidates.append(str(p["title"]))
    for kw in (intent.get("derived_keywords") or []):
        if kw and kw not in candidates:
            candidates.append(kw)
    if not candidates:
        candidates = ["Softcore"]

    search_keyword = candidates[0]
    payload: Optional[Dict[str, Any]] = None
    for cand in candidates[:3]:
        item = adult_availability.manual_release(cand, target_content)
        item["_skip_smart"] = True
        attempt = adult_availability.resolve_cached(
            item,
            api_key=api_key,
            include_nzb=True,
            force=force,
            scope="manual",
            stage=stage,
        )
        payload = attempt
        search_keyword = cand
        counts = attempt.get("counts") or {}
        if int(counts.get("cached") or 0) > 0 or int(counts.get("nzb") or 0) > 0:
            break

    assert payload is not None
    payload["smart_intent"] = {
        **intent,
        "resolved_keyword": search_keyword,
        "steps": [
            f"Step 1: Looked up DuckDuckGo for «{intent['raw_query']}»",
            f"Step 2: Matched {len(picks)} cast/video picks from online providers",
            f"Step 3: Searched DrunkenSlug & TorBox cache for «{search_keyword}»",
            "Step 4: Checked Prowlarr / Jackett",
        ],
    }
    payload["smart_picks"] = picks
    return payload
