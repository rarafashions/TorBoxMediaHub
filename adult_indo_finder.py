"""Smart Indo Finder: the Indo-only discovery surface.

The finder is deliberately isolated from the English Adult tab: its feed and
its search fan out only to the curated Indonesian sites in :mod:`indo_sites`.
English Adult providers keep their own tab, so they are not queried here at
all and no result can leak between the two surfaces.

1. Plan the query: a custom query is expanded/intent-parsed by
   :mod:`adult_smart_finder`; without one the Indo defaults are used.
2. Search every registered Indo site concurrently and merge the cards.
3. Every card is Indo by provenance (the sites only publish Indonesian
   releases); ``classify_indo()`` stays as a bonus signal.
4. Derive a best-effort resolution label from the title/tags and sort by
   relevance, duration, file size, or quality.

Feeds therefore come from the same seven sites the search uses; the payload
says so explicitly so the UI can explain the isolation.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Sequence, Tuple

import adult_smart_finder as smart
import indo_sites
import smart_engine
from indo_keyword_engine import DEFAULT_KEYWORDS, classify_indo, normalize_text

SORTS: Tuple[Tuple[str, str], ...] = (
    ("relevance", "Relevan"),
    ("smart", "Untuk Anda"),
    ("duration", "Durasi"),
    ("size", "Ukuran"),
    ("quality", "Kualitas"),
)
_SORT_IDS = frozenset(item for item, _label in SORTS)

MIN_QUERY_LEN = 2
MAX_QUERY_LEN = 120
MAX_ITEMS = indo_sites.MAX_ITEMS
MAX_ALSO_ON = 6
MAX_MERGE_ITEMS = 600

# Both phrases come from ``indo_keyword_engine.DEFAULT_KEYWORDS``.  "bokep"
# gives high-precision regional results on the tube sites; "indonesian" widens
# recall while staying specific enough for the title-clue relaxation below.
DEFAULT_QUERIES: Tuple[str, ...] = ("bokep", "indonesian")

_KEYWORD_PHRASES = frozenset(
    phrase
    for group in DEFAULT_KEYWORDS.values()
    for phrase in group
)

_QUALITY_PATTERNS: Tuple[Tuple[str, int, re.Pattern], ...] = (
    ("4K", 4, re.compile(r"(?:\b4k\b|\b2160p\b|\buhd\b)", re.IGNORECASE)),
    ("1080p", 3, re.compile(r"(?:\b1080p\b|\bfhd\b|\bfull\s*hd\b)", re.IGNORECASE)),
    ("720p", 2, re.compile(r"\b720p\b", re.IGNORECASE)),
    ("HD", 1, re.compile(r"\bhd\b", re.IGNORECASE)),
    ("SD", 0, re.compile(r"(?:\bsd\b|\b480p\b|\b360p\b)", re.IGNORECASE)),
)


class IndoFinderError(ValueError):
    """Raised for an invalid Smart Indo Finder request."""


def _clean_query(value: Any) -> str:
    return " ".join(str(value or "").split())[:MAX_QUERY_LEN]


def _normalise_page(value: Any) -> int:
    try:
        page = int(value)
    except (TypeError, ValueError):
        page = 1
    return max(1, min(indo_sites.MAX_PAGE, page))


def _normalise_sort(value: Any) -> str:
    sort = str(value or "relevance").strip().lower()
    if sort not in _SORT_IDS:
        labels = ", ".join(item for item, _label in SORTS)
        raise IndoFinderError(f"Urutan tidak dikenal. Pilih: {labels}.")
    return sort


def _query_matches_engine(query: str) -> bool:
    """True when the query contains a phrase from the Indo keyword dictionary."""
    text = f" {normalize_text(query)} "
    return any(
        f" {normalize_text(phrase)} " in text
        for phrase in _KEYWORD_PHRASES
    )


def _profile() -> Optional[Dict[str, Any]]:
    try:
        profile = smart_engine.get_profile()
    except Exception:
        return None
    return profile if isinstance(profile, dict) else None


def _known_performers(profile: Optional[Dict[str, Any]]) -> Tuple[str, ...]:
    adult = (profile or {}).get("adult") or {}
    names = [
        str(row.get("name") or "").strip()
        for row in adult.get("favorite_performers") or []
        if isinstance(row, dict)
    ]
    return tuple(name for name in names if name)


def _query_plan(raw_query: Any, profile: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Expand a custom query and parse its intent, or use the Indo defaults."""
    custom = _clean_query(raw_query)
    if not custom:
        return {
            "queries": DEFAULT_QUERIES,
            "custom": "",
            "allow_relaxed": True,
            "intent": smart.parse_intent(""),
            "expansion": smart.expand_queries(""),
            "terms": (),
        }
    if len(custom) < MIN_QUERY_LEN:
        raise IndoFinderError(f"Kata kunci minimal {MIN_QUERY_LEN} karakter.")

    intent = smart.parse_intent(custom, _known_performers(profile))
    base = str(intent.get("search_query") or "").strip() or custom
    expansion = smart.expand_queries(base)
    queries: Tuple[str, ...] = tuple(expansion.get("queries") or (base,))
    allow_relaxed = any(_query_matches_engine(query) for query in queries)
    terms = tuple(
        dict.fromkeys(
            token
            for query in queries
            for token in normalize_text(query).split()
            if len(token) >= 2
        )
    )
    return {
        "queries": queries,
        "custom": custom,
        "allow_relaxed": allow_relaxed,
        "intent": intent,
        "expansion": expansion,
        "terms": terms,
    }


def _run_site_search(query: str, site_filter: str, page: int) -> Dict[str, Any]:
    try:
        return indo_sites.search(query, site_filter, page)
    except indo_sites.SiteError as exc:
        # An invalid site filter is a request error, not a site failure.
        raise IndoFinderError(str(exc)) from exc


def _collect_sites(
    queries: Sequence[str], site_filter: Any, page: int
) -> Dict[str, Any]:
    """Search the registered Indonesian sites once per query, concurrently.

    Every English Adult provider is skipped on purpose: this finder is the
    Indo-only surface and the English tab owns the provider fan-out.
    """
    query_list = [str(query or "").strip() for query in queries]
    query_list = list(dict.fromkeys(query for query in query_list if query))
    warnings: List[Dict[str, str]] = []
    payloads: Dict[str, Dict[str, Any]] = {}
    request_errors = 0
    workers = min(2, len(query_list)) or 1
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(_run_site_search, query, str(site_filter or ""), page): query
            for query in query_list
        }
        for future in as_completed(futures):
            query = futures[future]
            try:
                payloads[query] = future.result()
            except IndoFinderError:
                raise
            except Exception as exc:  # transport failure for one keyword only
                request_errors += 1
                payloads[query] = {"items": [], "sites": [], "warnings": [], "has_more": False}
                warnings.append(
                    {
                        "provider": "indo_sites",
                        "code": "query_failed",
                        "message": f"Kata kunci '{query}' gagal dimuat: {exc}",
                    }
                )

    rows: List[Tuple[str, Dict[str, Any]]] = []
    site_reports: Dict[str, Dict[str, Any]] = {}
    has_more = False
    for query in query_list:
        payload = payloads.get(query) or {}
        for item in (payload.get("items") or []):
            if isinstance(item, dict):
                rows.append((query, item))
        for site in (payload.get("sites") or []):
            site_id = str(site.get("id") or "")
            if site_id and site_id not in site_reports:
                site_reports[site_id] = site
        warnings.extend(
            row
            for row in (payload.get("warnings") or [])
            if isinstance(row, dict)
        )
        has_more = has_more or bool(payload.get("has_more"))
    return {
        "rows": rows,
        "sites": list(site_reports.values()),
        "warnings": warnings,
        "has_more": has_more,
        "request_errors": request_errors,
        "requests": len(query_list),
    }


def _safe_site_page(item: Dict[str, Any]) -> str:
    """Allowlist a release page against the Indo site registry (https only)."""
    url = str(item.get("page_url") or "").strip()
    if not url or len(url) > 2048:
        return ""
    if not indo_sites.page_belongs_to_site(item.get("provider"), url):
        return ""
    return url.split("#", 1)[0]


def _identity(item: Dict[str, Any]) -> Tuple[str, str]:
    provider = str(item.get("provider") or "")
    provider_id = str(item.get("provider_id") or "")
    if provider_id:
        return provider, provider_id
    return provider, str(item.get("page_url") or "").strip().casefold()


def _dedupe(collected: Sequence[Tuple[str, Dict[str, Any]]]) -> List[Tuple[str, Dict[str, Any]]]:
    """Round-robin the seed pages, then keep the first copy of each page."""
    by_query: List[List[Tuple[str, Dict[str, Any]]]] = []
    for query in dict.fromkeys(query for query, _item in collected):
        by_query.append([(q, item) for q, item in collected if q == query])
    merged: List[Tuple[str, Dict[str, Any]]] = []
    seen = set()
    index = 0
    while any(index < len(rows) for rows in by_query):
        for rows in by_query:
            if index >= len(rows):
                continue
            query, item = rows[index]
            identity = _identity(item)
            if identity in seen:
                continue
            seen.add(identity)
            merged.append((query, item))
        index += 1
    return merged


def _quality(item: Dict[str, Any]) -> Tuple[str, int]:
    explicit = str(item.get("quality") or "").strip()
    if explicit:
        upper = explicit.upper()
        if "4K" in upper or "2160" in upper or "UHD" in upper:
            return "4K", 4
        if "1080" in upper or "FHD" in upper:
            return "1080p", 3
        if "720" in upper:
            return "720p", 2
        if upper == "HD":
            return "HD", 1
        if upper == "SD" or "480" in upper or "360" in upper:
            return "SD", 0
    tags = item.get("tags") if isinstance(item.get("tags"), (list, tuple)) else []
    text = " ".join([str(item.get("title") or "")] + [str(tag or "") for tag in tags])
    for label, rank, pattern in _QUALITY_PATTERNS:
        if pattern.search(text):
            return label, rank
    return "", -1


def _match(item: Dict[str, Any], allow_relaxed: bool) -> Optional[Dict[str, Any]]:
    # A card that came from a curated Indonesian site is Indo by provenance:
    # the site itself only publishes Indonesian releases, so the classifier is
    # a bonus rather than a gate.  The provenance is recorded so the UI can
    # explain why the row is here.
    if item.get("source_kind") == "indo_site":
        verdict = classify_indo(item)
        verdict["is_indo"] = True
        verdict["category"] = "indo"
        # Provenance wins: the site only publishes Indonesian releases.  The
        # classifier stays visible as supporting evidence, never as the reason.
        verdict["finder_reason"] = "situs-indo"
        if verdict.get("is_indo") and verdict.get("matched_fields"):
            verdict["classifier_reason"] = str(verdict.get("reason") or "")
        verdict["finder_site"] = str(item.get("site_label") or item.get("site") or "")
        return verdict
    verdict = classify_indo(item)
    if verdict.get("is_indo"):
        verdict["finder_reason"] = "classifier"
        return verdict
    if not allow_relaxed or float(verdict.get("score") or 0) < 1:
        return None
    # The auto queries are Indo terms, so a title carrying a regional clue is
    # accepted even when it is only one supporting term (for example
    # "Beautiful Indonesian").  Tags alone are intentionally not enough.
    title_hits = [
        phrase
        for phrase, fields in (verdict.get("matched_fields") or {}).items()
        if "title" in fields and phrase in _KEYWORD_PHRASES
    ]
    if not title_hits:
        return None
    verdict["is_indo"] = True
    verdict["category"] = "indo"
    verdict["finder_reason"] = f"judul:{title_hits[0]}"
    verdict["finder_relaxed"] = True
    return verdict


def _decorate(
    collected: Sequence[Tuple[str, Dict[str, Any]]], allow_relaxed: bool
) -> Tuple[List[Dict[str, Any]], int]:
    matched: List[Dict[str, Any]] = []
    for query, raw in collected:
        verdict = _match(raw, allow_relaxed)
        if not verdict:
            continue
        quality, quality_rank = _quality(raw)
        item = dict(raw)
        # A site page is never a TorBox source, even if a raw provider row
        # still advertises WebDL (Fase 12.9 D7).
        if item.get("source_kind") == "indo_site":
            item["webdl"] = "unsupported"
            item["webdl_supported"] = False
        item["category"] = "indo"
        item["indo_match"] = verdict
        item["indo_finder"] = {
            "query": query,
            "reason": verdict.get("finder_reason") or "classifier",
            "relaxed": bool(verdict.get("finder_relaxed")),
        }
        if quality:
            item["quality"] = quality
        item["quality_rank"] = quality_rank
        matched.append(item)
    return matched, len(collected)


def _copy_rank(item: Dict[str, Any]) -> Tuple[int, int, float]:
    """Prefer the copy that is most likely downloadable, then quality and score."""
    # Site pages are never a TorBox source, whatever the site registry says.
    webdl = "" if item.get("source_kind") == "indo_site" else str(item.get("webdl") or "").lower()
    availability = {"ok": 3, "conditional": 2}.get(webdl, 0)
    return (
        availability,
        int(item.get("quality_rank") or -1),
        float(item.get("finder_score") or 0),
    )


def _source_summary(item: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "provider": str(item.get("provider") or ""),
        "provider_id": str(item.get("provider_id") or ""),
        "site_label": str(item.get("site_label") or item.get("provider_label") or item.get("provider") or ""),
        "page_url": str(item.get("page_url") or ""),
        "source_kind": str(item.get("source_kind") or ""),
        "webdl": "unsupported" if item.get("source_kind") == "indo_site" else str(item.get("webdl") or ""),
        "webdl_supported": bool(item.get("webdl_supported")),
        "quality": str(item.get("quality") or ""),
        "quality_rank": int(item.get("quality_rank") or -1),
        "duration_sec": int(item.get("duration_sec") or 0),
        "finder_score": round(float(item.get("finder_score") or 0), 3),
        "provider_status": str(item.get("provider_status") or ""),
    }


def _title_meta(item: Dict[str, Any]) -> Dict[str, Any]:
    tokens = frozenset(smart.canonical_title(item.get("title")).split())
    return {
        "tokens": tokens,
        "numbers": frozenset(token for token in tokens if token.isdigit()),
        "duration": int(item.get("duration_sec") or 0),
        "thumb": smart.thumb_key(item.get("thumb")),
    }


def _possible_duplicate(meta: Dict[str, Any], group: Dict[str, Any]) -> bool:
    if meta["numbers"] != group["numbers"]:
        return False
    if meta["duration"] and group["duration"]:
        if abs(meta["duration"] - group["duration"]) > 8:
            return False
    if meta["thumb"] and meta["thumb"] == group["thumb"]:
        return True
    inter = len(meta["tokens"] & group["tokens"])
    if inter < 2:
        return False
    shortest = min(len(meta["tokens"]), len(group["tokens"]))
    return shortest > 0 and inter / shortest >= 0.6


def _merge_duplicates(
    items: Sequence[Dict[str, Any]]
) -> Tuple[List[Dict[str, Any]], int]:
    """Collapse the same release across providers into one card with ``also_on``."""
    groups: List[Dict[str, Any]] = []
    for item in list(items)[:MAX_MERGE_ITEMS]:
        meta = _title_meta(item)
        provider = str(item.get("provider") or "")
        placed = False
        for group in groups:
            if provider and provider == group["provider"]:
                continue
            if not _possible_duplicate(meta, group):
                continue
            if not smart.same_release(item, group["anchor"]):
                continue
            group["members"].append(item)
            placed = True
            break
        if not placed:
            groups.append(
                {
                    "anchor": item,
                    "provider": provider,
                    "members": [item],
                    **meta,
                }
            )

    merged: List[Dict[str, Any]] = []
    duplicates = 0
    for group in groups:
        ordered = sorted(group["members"], key=_copy_rank, reverse=True)
        representative = ordered[0]
        others = ordered[1:]
        if others:
            representative["also_on"] = [
                _source_summary(item) for item in others[:MAX_ALSO_ON]
            ]
            representative["duplicate_count"] = len(others)
            duplicates += len(others)
        merged.append(representative)
    # Anything beyond the merge window is still a valid result, just not paired.
    merged.extend(list(items)[MAX_MERGE_ITEMS:])
    return merged, duplicates


def _hybrid_order(items: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    indexed = list(enumerate(items))
    indexed.sort(
        key=lambda entry: (-float(entry[1].get("finder_score") or 0), entry[0])
    )
    return [item for _index, item in indexed]


def _sort_items(
    items: Sequence[Dict[str, Any]],
    sort: str,
    profile: Optional[Dict[str, Any]] = None,
) -> Tuple[List[Dict[str, Any]], bool, str]:
    """Order scored items; ``relevance`` is the hybrid score, not provider order."""
    if sort == "smart":
        adult = (profile or {}).get("adult") or {}
        if profile and int(adult.get("count") or 0) > 0:
            ordered = smart_engine.rank_catalog_items(_hybrid_order(items), profile)
            return ordered, True, ""
        return (
            _hybrid_order(items),
            False,
            "Belum cukup sinyal dewasa untuk personalisasi; hasil diurutkan relevan.",
        )

    indexed = list(enumerate(items))
    if sort == "duration":
        key = lambda entry: (
            0 if int(entry[1].get("duration_sec") or 0) > 0 else 1,
            -int(entry[1].get("duration_sec") or 0),
            -float(entry[1].get("finder_score") or 0),
            entry[0],
        )
    elif sort == "size":
        key = lambda entry: (
            0 if int(entry[1].get("file_size") or entry[1].get("size_bytes") or 0) > 0 else 1,
            -int(entry[1].get("file_size") or entry[1].get("size_bytes") or 0),
            -float(entry[1].get("finder_score") or 0),
            entry[0],
        )
    elif sort == "quality":
        key = lambda entry: (
            0 if int(entry[1].get("quality_rank") or -1) >= 0 else 1,
            -int(entry[1].get("quality_rank") or -1),
            -float(entry[1].get("finder_score") or 0),
            -int(entry[1].get("duration_sec") or 0),
            entry[0],
        )
    else:
        key = lambda entry: (-float(entry[1].get("finder_score") or 0), entry[0])
    return [item for _index, item in sorted(indexed, key=key)], False, ""


def _merge_warnings(
    extra: Sequence[Dict[str, str]]
) -> List[Dict[str, str]]:
    merged: List[Dict[str, str]] = []
    seen = set()
    for row in extra:
        if not isinstance(row, dict):
            continue
        identity = (
            str(row.get("provider") or ""),
            str(row.get("code") or ""),
            str(row.get("message") or ""),
        )
        if identity in seen:
            continue
        seen.add(identity)
        merged.append(dict(row))
    return merged


def feeders_payload() -> Dict[str, Any]:
    """Describe the seven Indo sites that feed and receive this search.

    English Adult providers are intentionally absent: they belong to their own
    tab and are never queried by Smart Indo Finder.
    """
    snapshot = indo_sites.sites_payload()
    return {
        "sites": snapshot["sites"],
        "count": snapshot["count"],
        "note": (
            "Smart Indo Finder diisolasi ke situs video Indonesia terdaftar. "
            "English Adult memiliki tab pencariannya sendiri."
        ),
    }


def find(
    query: Any = "",
    page: Any = 1,
    sort: Any = "relevance",
    check_links: bool = False,
    site_filter: Any = "",
) -> Dict[str, Any]:
    """Return Indo-only results from the seven registered Indonesian sites."""
    sort_key = _normalise_sort(sort)
    page_number = _normalise_page(page)
    custom = _clean_query(query)
    if custom and len(custom) < MIN_QUERY_LEN:
        raise IndoFinderError(f"Kata kunci minimal {MIN_QUERY_LEN} karakter.")
    profile = _profile() if sort_key == "smart" or custom else None
    plan = _query_plan(query, profile)
    queries = plan["queries"]
    intent = plan["intent"]
    expansion = plan["expansion"]

    site_payload = _collect_sites(queries, site_filter, page_number)
    site_warnings = list(site_payload.get("warnings") or [])
    collected = list(site_payload.get("rows") or [])
    # Per-site failures stay in ``warnings`` and never abort the whole finder;
    # only a transport failure of every requested keyword is fatal.
    if (
        not collected
        and site_payload.get("requests")
        and int(site_payload.get("request_errors") or 0) >= int(site_payload["requests"])
    ):
        raise IndoFinderError(site_warnings[0]["message"] if site_warnings else "Situs Indo tidak merespons.")

    merged = _dedupe(collected)
    matched, available = _decorate(merged, plan["allow_relaxed"])

    kept: List[Dict[str, Any]] = []
    for item in matched:
        fits, _details = smart.fits_intent(item, intent)
        if fits:
            kept.append(item)

    scored = [
        smart.score_item(
            dict(item),
            plan["terms"],
            intent,
            None,
        )
        for item in kept
    ]
    collapsed, duplicates_merged = _merge_duplicates(scored)
    ordered, smart_applied, smart_message = _sort_items(collapsed, sort_key, profile)

    if check_links and ordered:
        originals = {_identity(item): item for item in collapsed}
        targets = [
            originals[_identity(row)]
            for row in ordered[: smart.LINK_PROBE_LIMIT]
            if _identity(row) in originals
        ]
        smart.probe_links(targets, url_safe=_safe_site_page)
        ordered, smart_applied, smart_message = _sort_items(collapsed, sort_key, profile)

    items = ordered[:MAX_ITEMS]
    site_reports = list(site_payload.get("sites") or [])
    has_more = bool(site_payload.get("has_more"))

    return {
        "ok": True,
        "items": items,
        "page": page_number,
        "has_more": has_more,
        "query": plan["custom"],
        "queries": list(queries),
        "intent": intent,
        "expansion": expansion,
        "sort": sort_key,
        "sorts": [{"id": item, "label": label} for item, label in SORTS],
        "smart_applied": smart_applied,
        "smart_message": smart_message,
        "sites": site_reports,
        "warnings": _merge_warnings(site_warnings),
        "feeders": feeders_payload(),
        "available": available,
        "filtered_out": max(0, available - len(kept)),
        "duplicates_merged": duplicates_merged,
        "link_check": bool(check_links),
        "truncated": len(collapsed) > len(items),
        "page_limit": indo_sites.MAX_PAGE,
        "cache_ttl_seconds": indo_sites.CACHE_TTL_SECONDS,
        "source": "indo_site",
        "auto_add": {
            "enabled": True,
            "category": "indo",
            "note": (
                "Unduhan dari Smart Indo Finder otomatis ditambahkan ke Library "
                "dengan kategori Indo."
            ),
        },
    }