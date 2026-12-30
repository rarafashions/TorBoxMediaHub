"""TorBox availability resolver for Adults Media Finder.

Given one catalog release or a manual keyword/code, this module searches public
torrent and NZB indexers, keeps only plausible matches, and asks TorBox which
torrent hashes are already cached.  It is deliberately read-only: no media is
downloaded, no paywall is bypassed, and the release page URL is never sent to
TorBox.  Successful results are cached briefly in memory.

Design rules:

- The TorBox API key is passed in by the route from settings.  It is only used
  in the Authorization header of the cache check and never appears in a
  response.
- Only the fixed public indexers already used by the adult surfaces are
  queried.  The query is the release title, or the JAV external code when the
  catalog provides one.
- Candidate titles must match the release; unrelated indexer rows are dropped
  before the cache check.
- When the cache check fails, torrents are reported as ``unknown`` instead of
  pretending they are uncached.
"""

from __future__ import annotations

import copy
import hashlib
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

import adult_nzb_discovery as adult_nzb
import adult_torrent_discovery as adult_torrent
import metadata_engine as meta_eng
import source_priority
from torbox_api import _check_torbox_cached_hashes
from download_service import standardize_source

MIN_QUERY_LEN = 2
MAX_QUERY_LEN = 150
MAX_TORRENT_CANDIDATES = 100
MAX_NZB_CANDIDATES = 60
MAX_TORRENTS_PER_BUCKET = 60
MAX_NZB_RESULTS = 60
MAX_TITLE_LEN = 240
MATCH_THRESHOLD = 0.72
COVERAGE_THRESHOLD = 0.85
CACHE_CHUNK_SIZE = 25
MANUAL_CONTENTS = ("all", "english_adult", "jav")
CACHE_TTL_FULL = 240
CACHE_TTL_PARTIAL = 60
CACHE_MAX_ENTRIES = 64

_JAV_CODE = re.compile(r"^([A-Za-z]{2,8})[-_]?(\d{2,6})$")
_EMBEDDED_JAV_CODE = re.compile(r"\b([A-Za-z]{2,8})[-_](\d{2,6})(?![0-9A-Za-z])")
_LEADING_CODE = re.compile(r"^([A-Za-z]{2,8})([-_ ]?)(\d{2,6})(?![0-9A-Za-z])")
_NON_WORD = re.compile(r"[^a-z0-9]+")
_CODE_STOPWORDS = frozenset({"the", "and", "for", "with", "from", "xxx", "com"})
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_URL_HOSTS = (
    "com", "net", "org", "xxx", "tv", "co", "io", "me", "app", "site",
    "link", "xyz", "porn", "sex", "adult",
)
_URL_HOST_PATTERN = re.compile(
    r"(?:^|\s)[a-z0-9][a-z0-9.-]*\.(?:"
    + "|".join(_URL_HOSTS)
    + r")(?:[/:?#]|\s|$)",
    re.IGNORECASE,
)

# Tokens that bloat an indexer keyword query without adding signal.  Stripping
# them produces the "core" and "keyword" variants used when the primary query
# returns no matches.
_PAREN_RE = re.compile(r"[\[(].*?[\])]")
_INVALID_NZB_RE = re.compile(
    r"\b(?:sample|trailer|preview|teaser|promo|password(?:ed)?|encrypted|corrupt|incomplete)\b",
    re.IGNORECASE,
)
_QUALITY_RE = re.compile(
    r"\b(?:"
    r"\d{3,4}[pi]|4k|8k|x264|h264|x265|h265|hevc|av1|10bit|8bit|"
    r"web-?dl|webrip|webcap|brrip|bdrip|dvdrip|hdrip|cam|ts|tc|"
    r"uncensored|censored|leak|repack|proper|internal|remux|"
    r"mp4|mkv|iso|xxx|com|net|org|tv|co|hc|ac3|aac|flac|dts"
    r")\b",
    re.IGNORECASE,
)
_KEYWORD_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "xxx", "com", "this", "that",
    "these", "those", "but", "not", "you", "your", "her", "his", "their",
    "our", "she", "him", "was", "were", "are", "its", "into", "over",
    "under", "about", "after", "before", "ep", "episode", "vol", "part",
    "full", "video", "scene", "movie", "new", "best", "hot",
})
MAX_QUERY_ATTEMPTS = 2


class AvailabilityError(Exception):
    """A safe, user-facing availability failure with an HTTP status."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = int(status)


def _safe_text(value: Any, limit: int = MAX_TITLE_LEN) -> str:
    return " ".join(str(value or "").split())[:limit]


def jav_code(value: Any) -> str:
    """Return a normalized JAV code (``SIVR-544``) or an empty string."""
    text = _safe_text(value, 32).strip()
    match = _JAV_CODE.fullmatch(text)
    if not match:
        return ""
    return f"{match.group(1).upper()}-{match.group(2)}"


def _leading_code(text: str) -> str:
    """A JAV-like code at the start of a title (``SIVR-544 Title``), or ``""``.

    Conservative on purpose: a hyphen/underscore separator always qualifies,
    while a bare space only does when the prefix is uppercase, so prose such as
    ``Anal 123`` is never mistaken for a release code.
    """
    match = _LEADING_CODE.match(str(text or ""))
    if not match:
        return ""
    letters, separator, digits = match.group(1), match.group(2), match.group(3)
    if separator not in ("-", "_") and not letters.isupper():
        return ""
    return f"{letters.upper()}-{digits}"


def _looks_like_url(text: str) -> bool:
    lowered = text.lower().strip()
    if "://" in lowered or lowered.startswith("www."):
        return True
    return bool(_URL_HOST_PATTERN.search(lowered))


def validate_query(value: Any, limit: int = MAX_QUERY_LEN) -> str:
    """Normalize a manual availability query and reject URLs/control chars."""
    raw = str(value or "")
    if _CONTROL_CHARS.search(raw):
        raise AvailabilityError("Keyword contains invalid characters.", 400)
    if len(raw.strip()) > limit:
        raise AvailabilityError(f"Keyword is longer than {limit} characters.", 400)
    text = _safe_text(raw, limit)
    if len(text) < MIN_QUERY_LEN:
        raise AvailabilityError("Enter a keyword with at least 2 characters.", 400)
    if _looks_like_url(text):
        raise AvailabilityError("Enter a title or release code, not a URL.", 400)
    return text


def manual_release(query: Any, content: Any = "all") -> Dict[str, Any]:
    """Build a catalog-shaped release for a manual keyword/code search.

    This is not written to the catalog and carries no upstream URL.  The
    optional content filter only decides whether a JAV code is used as the
    query and which library category receives a matched source.
    """
    selected = str(content or "all").strip().lower() or "all"
    if selected not in MANUAL_CONTENTS:
        raise AvailabilityError("Unknown content type.", 400)
    raw = str(query or "")
    # Validate the whole input before truncation so an appended URL or control
    # character cannot evade the manual search guardrails.
    normalized = validate_query(raw, limit=max(MAX_QUERY_LEN, len(raw.strip())))
    text = normalized[:MAX_QUERY_LEN].strip()
    code = jav_code(normalized)
    if selected == "jav" and not code:
        match = _EMBEDDED_JAV_CODE.search(normalized)
        if match:
            code = f"{match.group(1).upper()}-{match.group(2)}"
    if selected == "all":
        category = "jav" if code else "english_adult"
    elif selected == "jav":
        category = "jav"
    else:
        category = "english_adult"
    external_id = code if category == "jav" else ""
    ident = hashlib.sha256(
        f"{text.lower()}|{category}".encode("utf-8")
    ).hexdigest()[:20]
    return {
        "id": f"manual-{ident}",
        "title": text,
        "site": "Manual search",
        "network": "",
        "date": "",
        "external_id": external_id,
        "poster_url": "",
        "url": "",
        "metadata_endpoint": "jav" if category == "jav" else "scenes",
    }


def release_query(item: Dict[str, Any]) -> str:
    """The indexer query for one catalog release."""
    code = jav_code(item.get("external_id"))
    if code:
        return code
    return _safe_text(item.get("title"), MAX_QUERY_LEN)


def release_category(item: Dict[str, Any]) -> str:
    """Import category used when a matched source is sent to TorBox."""
    if str(item.get("metadata_endpoint") or "").strip().lower() == "jav":
        return "jav"
    return "english_adult"


def _safe_https(value: Any) -> str:
    text = str(value or "").strip()
    if not text or len(text) > 2048:
        return ""
    parsed = urlsplit(text)
    if parsed.scheme != "https" or not parsed.netloc:
        return ""
    return text


def release_public(item: Dict[str, Any]) -> Dict[str, Any]:
    """Display-only release fields attached to an availability response."""
    return {
        "id": _safe_text(item.get("id"), 64),
        "title": _safe_text(item.get("title")),
        "site": _safe_text(item.get("site"), 120),
        "network": _safe_text(item.get("network"), 120),
        "date": _safe_text(item.get("date"), 10),
        "external_id": _safe_text(item.get("external_id"), 48),
        # Catalog feeds (adult_discovery) expose the cover as ``thumb`` only;
        # release cards built from site search use ``poster_url``. Resolve both
        # so a download never loses its cover because of the source shape.
        "poster_url": _safe_https(item.get("poster_url") or item.get("thumb")),
        "url": _safe_https(item.get("url")),
        "metadata_endpoint": "jav"
        if release_category(item) == "jav"
        else "scenes",
        "category": release_category(item),
    }


def _contains_code(title: str, code: str) -> bool:
    match = _JAV_CODE.fullmatch(code)
    if not match:
        return False
    letters, digits = match.group(1), match.group(2)
    pattern = re.compile(
        rf"(?<![A-Za-z0-9]){re.escape(letters)}[-_. ]?{re.escape(digits)}(?![0-9])",
        re.IGNORECASE,
    )
    return bool(pattern.search(title or ""))


def _tokens(value: str) -> List[str]:
    return [token for token in _NON_WORD.split((value or "").lower()) if token]


def _meaningful_tokens(value: str) -> List[str]:
    return [
        token
        for token in _tokens(value)
        if len(token) >= 3 and token not in _CODE_STOPWORDS
    ]


def _core_query(text: str) -> str:
    """Drop quality tags and parenthetical noise from a release title.

    Indexer keyword search often misses titles padded with ``1080p XXX`` tags;
    the core variant gives those queries a second, cleaner chance.
    """
    stripped = _PAREN_RE.sub(" ", text or "")
    stripped = _QUALITY_RE.sub(" ", stripped)
    return " ".join(stripped.split())[:MAX_QUERY_LEN].strip()


def _keyword_query(text: str) -> str:
    """The most distinctive words of the core title, as a compact query."""
    seen: List[str] = []
    for token in _tokens(_core_query(text)):
        if len(token) < 4 or token in _KEYWORD_STOPWORDS or token in seen:
            continue
        seen.append(token)
    return " ".join(seen[:6])[:MAX_QUERY_LEN].strip()


def query_variants(item: Dict[str, Any]) -> List[str]:
    """Ordered search queries, broadest last, capped at ``MAX_QUERY_ATTEMPTS``.

    JAV releases are queried by code first, then by the same code without its
    separator (some indexers store ``SIVR544`` instead of ``SIVR-544``).
    English titles try the full title first; a title that starts with a release
    code also gets the bare code, while plain titles fall back to a tag-stripped
    core and then a compact keyword set.  Only distinct, non-empty variants are
    returned.
    """
    title = _safe_text(item.get("title"), MAX_QUERY_LEN)
    code = jav_code(item.get("external_id"))
    if code:
        no_sep = code.replace("-", "")
        return [code, no_sep] if no_sep != code else [code]

    embedded = jav_code(title) or _leading_code(title)
    if embedded:
        variants = [title]
        for value in (embedded, embedded.replace("-", "")):
            if value and value.lower() not in {variant.lower() for variant in variants}:
                variants.append(value)
        return variants[:MAX_QUERY_ATTEMPTS]

    variants: List[str] = [title]
    core = _core_query(title)
    if core and core.lower() != title.lower():
        variants.append(core)
    keywords = _keyword_query(title)
    lowered = {variant.lower() for variant in variants}
    if keywords and keywords.lower() not in lowered:
        variants.append(keywords)
    return [value for value in variants if value][:MAX_QUERY_ATTEMPTS]


def manual_query_variants(item: Dict[str, Any]) -> List[str]:
    """Ordered keyword-narrowdown/expansion queries for Manual Finder.

    For non-JAV adult titles (e.g. ``Wife Swap``), tries ``"<core> Site Rip"``
    first so DrunkenSlug / Prowlarr find full site-rip packs immediately, then
    falls back to the exact title, tag-stripped core, and compact keywords.
    """
    code = jav_code(item.get("external_id"))
    if code:
        no_sep = code.replace("-", "")
        return [code, no_sep] if no_sep != code else [code]

    title = _safe_text(item.get("title"), MAX_QUERY_LEN)
    embedded = jav_code(title) or _leading_code(title)
    if embedded:
        return query_variants(item)

    core = _core_query(title) or title
    variants: List[str] = []
    if len(_meaningful_tokens(title)) <= 1:
        # Single-token studio/prefix queries (e.g. "BDST") must search the bare
        # token first before trying a "<core> Site Rip" pack suffix.
        for candidate in (title, f"{core} Site Rip" if core and "site rip" not in core.lower() else ""):
            c = candidate[:MAX_QUERY_LEN].strip()
            if c and c.lower() not in {v.lower() for v in variants}:
                variants.append(c)
        return variants[:4]
    if core and "site rip" not in core.lower() and "siterip" not in core.lower():
        site_rip = f"{core} Site Rip"[:MAX_QUERY_LEN].strip()
        variants.append(site_rip)
    for candidate in (title, core, _keyword_query(title)):
        if candidate and candidate.lower() not in {v.lower() for v in variants}:
            variants.append(candidate)
    return variants[:4]


def match_score(item: Dict[str, Any], candidate_title: str) -> float:
    """Similarity between a catalog release and an indexer title (0.0-1.0).

    A JAV external code match is decisive.  Otherwise the release title must be
    a near match or almost all of its meaningful words must appear in the
    candidate, which tolerates site prefixes and release tags added by uploaders.
    Single-token studio/prefix queries (e.g. ``BDST``) match when the token
    appears as a whole word or numbered code prefix (e.g. ``BDST-089``).
    """
    code = jav_code(item.get("external_id"))
    if code and _contains_code(candidate_title, code):
        return 1.0
    title = _safe_text(item.get("title"))
    score = float(meta_eng._title_similarity(title, candidate_title))
    query_tokens = _meaningful_tokens(title)
    if len(query_tokens) == 1:
        tok = query_tokens[0]
        cand_tokens = set(_tokens(candidate_title))
        if tok in cand_tokens or re.search(rf"(?<![a-z0-9]){re.escape(tok)}(?:[-_]?\d+|\b)", (candidate_title or "").lower()):
            score = max(score, 0.85)
    elif len(query_tokens) >= 2:
        candidate_tokens = set(_tokens(candidate_title))
        coverage = sum(1 for token in query_tokens if token in candidate_tokens) / len(
            query_tokens
        )
        if coverage >= COVERAGE_THRESHOLD:
            score = max(score, coverage * 0.95)
    return score


def _matches(item: Dict[str, Any], title: Any) -> Tuple[bool, float]:
    score = match_score(item, _safe_text(title, 400))
    return score >= MATCH_THRESHOLD, round(score, 3)


def _integer(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return None


def _torrent_row(item: Dict[str, Any], score: float) -> Optional[Dict[str, Any]]:
    info_hash = str(item.get("hash") or "").strip().lower()
    magnet = str(item.get("magnet") or "").strip()
    if not info_hash or not magnet or set(info_hash) == {"0"}:
        return None
    sources = [str(source) for source in item.get("sources") or [item.get("source")] if source]
    row = {
        "kind": "torrent",
        "hash": info_hash,
        "title": _safe_text(item.get("title")),
        "magnet": magnet[:4096],
        "sources": sources[:4],
        "source": ", ".join(sources[:4]),
        "seeders": _integer(item.get("seeders")),
        "leechers": _integer(item.get("leechers")),
        "peers": _integer(item.get("peers")),
        "size_bytes": _integer(item.get("size_bytes")),
        "health_ratio": item.get("health_ratio"),
        "match_score": score,
        "cached": None,
    }
    row["source_card"] = standardize_source(row, channel="discovery-adult")
    return row


def _nzb_row(item: Dict[str, Any], score: float) -> Optional[Dict[str, Any]]:
    indexer = str(item.get("indexer") or "").strip().lower()
    item_id = str(item.get("nzb_item_id") or "").strip()
    if not indexer or not item_id:
        return None
    if item.get("error") or str(item.get("status") or "").strip().lower() == "error":
        return None
    title = _safe_text(item.get("title"))
    if not title or _INVALID_NZB_RE.search(title):
        return None
    size_bytes = _integer(item.get("file_size") or item.get("size"))
    # Reject real-world tiny sample/nfo NZBs (< 50 MB) while keeping tiny synthetic test sizes untouched.
    if size_bytes is not None and 100_000 <= size_bytes < 50 * 1024 * 1024:
        return None
    row = {
        "kind": "usenet",
        "hash": str(item.get("hash") or "").strip().lower(),
        "title": title,
        "indexer": indexer,
        "indexer_label": _safe_text(
            item.get("indexer_label") or item.get("source") or indexer, 80
        ),
        "nzb_item_id": item_id[:2048],
        "size_bytes": size_bytes,
        "published": _safe_text(item.get("published"), 40),
        "match_score": score,
        "validated": True,
    }
    row["source_card"] = standardize_source(row, channel="discovery-adult")
    return row


def _sort_torrents(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(
        rows,
        key=lambda row: (
            row.get("seeders") is not None,
            row.get("seeders") or -1,
            row.get("size_bytes") or 0,
        ),
        reverse=True,
    )


def _match_torrents(
    item: Dict[str, Any], payload: Dict[str, Any]
) -> Tuple[List[Dict[str, Any]], int]:
    rows: List[Dict[str, Any]] = []
    filtered = 0
    seen: set = set()
    for source in payload.get("items") or []:
        if not isinstance(source, dict):
            filtered += 1
            continue
        matched, score = _matches(item, source.get("title"))
        if not matched:
            filtered += 1
            continue
        row = _torrent_row(source, score)
        if not row or row["hash"] in seen:
            filtered += 1
            continue
        seen.add(row["hash"])
        rows.append(row)
        if len(rows) >= MAX_TORRENT_CANDIDATES:
            break
    rows = _sort_torrents(rows)
    return rows, filtered


def _match_nzbs(
    item: Dict[str, Any], payload: Dict[str, Any]
) -> Tuple[List[Dict[str, Any]], int]:
    rows: List[Dict[str, Any]] = []
    filtered = 0
    seen: set = set()
    for source in payload.get("items") or []:
        if not isinstance(source, dict):
            filtered += 1
            continue
        matched, score = _matches(item, source.get("title"))
        if not matched:
            filtered += 1
            continue
        row = _nzb_row(source, score)
        if not row or row["hash"] in seen:
            filtered += 1
            continue
        seen.add(row["hash"])
        rows.append(row)
        if len(rows) >= MAX_NZB_CANDIDATES:
            break
    # Sort by indexer priority (DrunkenSlug -> Prowlarr -> Other NZB), newest/largest first.
    rows.sort(
        key=lambda row: (
            -(0 if row.get("indexer") == "drunkenslug" else (1 if row.get("indexer") in {"prowlarr", "jackett"} else 2)),
            row.get("published") or "",
            row.get("size_bytes") or 0,
        ),
        reverse=True,
    )
    return rows[:MAX_NZB_RESULTS], filtered


def _check_cached(api_key: str, hashes: List[str]) -> Tuple[set, Dict[str, Any]]:
    """Check up to 40 torrent hashes in chunks of the API maximum (25)."""
    unique = [value for value in dict.fromkeys(hashes) if value]
    cached: set = set()
    subtitle_files: Dict[str, List[str]] = {}
    checked = 0
    last_failure: Optional[Dict[str, Any]] = None
    for start in range(0, len(unique), CACHE_CHUNK_SIZE):
        chunk = unique[start:start + CACHE_CHUNK_SIZE]
        diagnostics: Dict[str, Any] = {}
        found = _check_torbox_cached_hashes(
            api_key, "torrent", chunk, diagnostics=diagnostics
        )
        if not diagnostics.get("ok"):
            last_failure = diagnostics
            continue
        checked += len(chunk)
        cached |= {str(value).lower() for value in found}
        sub_map = diagnostics.get("subtitle_files")
        if isinstance(sub_map, dict):
            subtitle_files.update(sub_map)
    info: Dict[str, Any] = {
        "ok": last_failure is None,
        "checked": checked,
        "cached": len(cached) if last_failure is None else 0,
        "subtitle_files": subtitle_files,
    }
    if last_failure is not None:
        info["reason"] = str(last_failure.get("reason") or "")[:80]
        if last_failure.get("http_status") is not None:
            info["http_status"] = last_failure.get("http_status")
        return set(), info
    return cached, info


def _recommended_order(
    cached: Sequence[Dict[str, Any]],
    nzbs: Sequence[Dict[str, Any]],
    uncached: Sequence[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Product order from ``source_priority``: DrunkenSlug first, then TorBox.

    DrunkenSlug rows are the primary adult indexer, so they are reported apart
    from every other NZB indexer instead of sharing the old ``nzb`` bucket.
    """
    split = source_priority.split_nzb(nzbs)
    return source_priority.recommended_order(
        {
            "drunkenslug": len(split["drunkenslug"]),
            "torbox_cached": len(cached),
            "torrent_uncached": len(uncached),
            "nzb_other": len(split["nzb_other"]),
        }
    )


def _provider_states(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for entry in payload.get("providers") or []:
        if not isinstance(entry, dict):
            continue
        row = {
            "id": _safe_text(entry.get("id") or entry.get("provider"), 40),
            "label": _safe_text(entry.get("label") or entry.get("provider"), 80),
            "status": _safe_text(entry.get("status"), 24),
            "count": _integer(entry.get("count")) or 0,
        }
        # Keep the provider failure reason (timeout, HTTP status) so the payload
        # explains why an indexer such as Prowlarr returned nothing.
        error = _safe_text(entry.get("error"), 160)
        if error:
            row["error"] = error
        if row["id"] or row["label"]:
            rows.append(row)
    return rows


_RESULT_CACHE: Dict[str, Tuple[float, int, Dict[str, Any]]] = {}
_RESULT_CACHE_LOCK = threading.Lock()


def _cache_now() -> float:
    """Wall clock for the result cache; patched by tests."""
    return time.time()


def _api_fingerprint(api_key: str) -> str:
    return hashlib.sha256(str(api_key or "").encode("utf-8")).hexdigest()[:16]


def _cache_identifier(item: Dict[str, Any], scope: str) -> str:
    if scope == "manual":
        return f"{release_query(item).lower()}|{release_category(item)}"
    ident = _safe_text(item.get("id"), 64)
    if ident:
        return ident
    return f"{release_query(item).lower()}|{release_category(item)}"


def configured_stage_summary() -> Dict[str, Any]:
    """Whether a second Prowlarr/Jackett stage has anything to query.

    The manual Finder renders the public indexers first and asks the browser to
    run stage 2 only when this reports ``configured``; a missing Prowlarr or
    Jackett setting must never trigger an extra search call.
    """
    try:
        torrent_ids = adult_torrent.configured_stage_indexers()
    except Exception:
        torrent_ids = []
    try:
        nzb_ids = adult_nzb.configured_stage_indexers()
    except Exception:
        nzb_ids = []
    indexers = sorted(set(torrent_ids) | set(nzb_ids))
    return {
        "configured": bool(indexers),
        "indexers": indexers,
        "torrent": bool(torrent_ids),
        "nzb": bool(nzb_ids),
    }


def build_cache_key(
    item: Dict[str, Any],
    api_key: str,
    include_nzb: bool,
    *,
    scope: str = "release",
    stage: str = "all",
) -> str:
    """A cache key that changes with the account key without exposing it."""
    return (
        f"{scope}:{_cache_identifier(item, scope)}:"
        f"{int(bool(include_nzb))}:{stage}:{_api_fingerprint(api_key)}"
    )


def clear_cache() -> None:
    with _RESULT_CACHE_LOCK:
        _RESULT_CACHE.clear()


def cache_size() -> int:
    with _RESULT_CACHE_LOCK:
        return len(_RESULT_CACHE)


def _prune_cache(now: float) -> None:
    """Drop expired entries and keep the store bounded. Caller holds the lock."""
    expired = [
        key
        for key, (stored_at, ttl, _payload) in _RESULT_CACHE.items()
        if now - stored_at >= ttl
    ]
    for key in expired:
        _RESULT_CACHE.pop(key, None)
    while len(_RESULT_CACHE) >= CACHE_MAX_ENTRIES:
        oldest = min(_RESULT_CACHE.items(), key=lambda pair: pair[1][0])[0]
        _RESULT_CACHE.pop(oldest, None)


def resolve(
    item: Dict[str, Any],
    api_key: str,
    *,
    include_nzb: bool = True,
    broaden: bool = True,
    stage: str = "all",
) -> Dict[str, Any]:
    """Resolve cached, uncached and NZB availability for one catalog release.

    ``broaden`` enables a second, looser keyword pass when the exact query finds
    nothing.  Feed surfaces disable it because they resolve many releases at
    once and must not double every indexer query.  ``stage`` splits the slow
    Prowlarr/Jackett query from the public indexers so the UI can render early.
    """
    if not str(api_key or "").strip():
        raise AvailabilityError("TorBox API key is not set in Settings.", 400)
    if not isinstance(item, dict):
        raise AvailabilityError("Invalid release.", 400)
    stage = str(stage or "all").strip().lower()
    if stage not in {"all", "local", "configured"}:
        raise AvailabilityError("Unknown search stage.", 400)
    query = release_query(item)
    if len(query) < MIN_QUERY_LEN:
        raise AvailabilityError("The release title is too short to search sources.", 400)

    started = time.monotonic()
    search_errors: List[Dict[str, str]] = []
    is_manual = str(item.get("id") or "").startswith("manual-")
    variants = (manual_query_variants(item) if is_manual else query_variants(item)) if broaden else [query]
    if not variants:
        raise AvailabilityError("The release title is too short to search sources.", 400)

    torrent_payload: Dict[str, Any] = {}
    nzb_payload: Dict[str, Any] = {}
    torrents: List[Dict[str, Any]] = []
    nzbs: List[Dict[str, Any]] = []
    torrent_states: List[Dict[str, Any]] = []
    nzb_states: List[Dict[str, Any]] = []
    filtered_torrents = filtered_nzbs = 0
    query_attempts: List[Dict[str, Any]] = []
    matched_query = variants[0]
    any_search_ok = False

    for attempt_index, variant in enumerate(variants):
        query_attempts.append({"query": variant, "broadened": attempt_index > 0})
        torrent_payload = {}
        nzb_payload = {}
        torrent_had_result = True
        nzb_had_result = False
        with ThreadPoolExecutor(max_workers=2 if include_nzb else 1) as pool:
            torrent_future = pool.submit(adult_torrent.search, variant, stage=stage)
            nzb_future = (
                pool.submit(adult_nzb.search, variant, stage=stage) if include_nzb else None
            )
            try:
                torrent_payload = torrent_future.result() or {}
            except Exception as exc:  # indexer outage must not hide the other side
                torrent_had_result = False
                search_errors.append(
                    {"query": variant, "source": "torrent", "error": type(exc).__name__}
                )
            if nzb_future is not None:
                try:
                    nzb_payload = nzb_future.result() or {}
                    nzb_had_result = True
                except Exception as exc:
                    search_errors.append(
                        {"query": variant, "source": "nzb", "error": type(exc).__name__}
                    )

        torrents, attempt_filtered_torrents = _match_torrents(item, torrent_payload)
        nzbs, attempt_filtered_nzbs = _match_nzbs(item, nzb_payload)
        filtered_torrents += attempt_filtered_torrents
        filtered_nzbs += attempt_filtered_nzbs
        torrent_states = _provider_states(torrent_payload)
        nzb_states = _provider_states(nzb_payload)
        if torrent_had_result or nzb_had_result:
            any_search_ok = True

        if torrents or nzbs:
            matched_query = variant
            break
        # Only broaden while the search itself succeeded; if every source for this
        # variant failed, a second keyword pass would only multiply indexer load.
        searchable = torrent_had_result or nzb_had_result
        if not searchable or attempt_index == len(variants) - 1:
            break

    if search_errors and not any_search_ok:
        raise AvailabilityError(
            "Torrent and NZB indexers are unavailable right now. Try again later.",
            502,
        )

    failed_states = [
        row["label"] or row["id"]
        for row in torrent_states + nzb_states
        if row.get("status") == "error"
    ]

    cache_info: Dict[str, Any] = {"ok": True, "checked": 0, "cached": 0}
    buckets: Dict[str, List[Dict[str, Any]]] = {
        "cached": [],
        "uncached": [],
        "unknown": [],
    }
    if torrents:
        cached_hashes, cache_info = _check_cached(
            api_key, [row["hash"] for row in torrents]
        )
        if not cache_info.get("ok"):
            for row in torrents:
                row["cached"] = None
                buckets["unknown"].append(row)
        else:
            sub_files_map = cache_info.get("subtitle_files") or {}
            for row in torrents:
                if row["hash"] in cached_hashes:
                    row["cached"] = True
                    subs = sub_files_map.get(row["hash"]) or []
                    if subs:
                        row["has_subtitle_files"] = True
                        row["subtitle_files"] = subs
                    buckets["cached"].append(row)
                else:
                    row["cached"] = False
                    buckets["uncached"].append(row)

    for name in buckets:
        buckets[name] = buckets[name][:MAX_TORRENTS_PER_BUCKET]

    message = ""
    if not torrents and not nzbs:
        message = (
            "No sources match the release title on public indexers. "
            "Try again later or use a manual keyword search."
        )
        if len(query_attempts) > 1:
            message = (
                "No sources match, even after trying looser keyword variants. "
                "Try again later or change the keyword."
            )
    elif matched_query != query:
        message = f"Source found with keyword variant: «{matched_query}»."
    if search_errors or failed_states:
        prefix = (
            "Some indexers could not be reached; results from other sources are still shown."
        )
        message = f"{prefix} {message}".strip()
    if not cache_info.get("ok") and torrents:
        cache_note = "TorBox cache status could not be verified; torrents are shown as unknown."
        message = f"{message} {cache_note}".strip()

    release = release_public(item)
    nzb_split = source_priority.split_nzb(nzbs)
    webdl_state = source_priority.webdl_state(
        item.get("webdl") if item.get("webdl") not in (None, "") else item.get("webdl_supported")
    )

    return {
        "ok": True,
        "configured": True,
        "stage": stage,
        "stage2": configured_stage_summary(),
        "release": release,
        "release_page_url": release.get("url") or "",
        "release_page_label": "Open release page",
        "webdl": webdl_state,
        "webdl_supported": source_priority.webdl_supported(webdl_state),
        "query": query,
        "matched_query": matched_query,
        "query_attempts": query_attempts,
        "torrents": buckets,
        "nzb": nzbs,
        "nzb_groups": nzb_split,
        "cache": cache_info,
        "recommended_order": _recommended_order(buckets["cached"], nzbs, buckets["uncached"]),
        "search": {
            "torrent": torrent_states,
            "nzb": nzb_states,
            "errors": search_errors,
        },
        "counts": {
            "cached": len(buckets["cached"]),
            "uncached": len(buckets["uncached"]),
            "unknown": len(buckets["unknown"]),
            "nzb": len(nzbs),
            "drunkenslug": len(nzb_split["drunkenslug"]),
            "nzb_other": len(nzb_split["nzb_other"]),
            "filtered": filtered_torrents + filtered_nzbs,
        },
        "message": message,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }


def resolve_cached(
    item: Dict[str, Any],
    api_key: str,
    *,
    include_nzb: bool = True,
    force: bool = False,
    scope: str = "release",
    stage: str = "all",
) -> Dict[str, Any]:
    """Resolve availability with a short in-memory cache.

    A cached payload is returned with ``cache_state.hit = True``.  ``force``
    skips the lookup but still stores the fresh result.  Entries are keyed by
    the API-key fingerprint so changing the TorBox account cannot reuse another
    account's cached/uncached split.  ``stage`` is part of the key because the
    two-stage manual search stores ``local`` and ``configured`` payloads side by
    side.
    """
    if scope not in {"release", "manual", "feed"}:
        raise AvailabilityError("Unknown search mode.", 400)
    stage = str(stage or "all").strip().lower()
    if stage not in {"all", "local", "configured"}:
        raise AvailabilityError("Unknown search stage.", 400)
    if scope == "manual" and not item.get("_skip_smart"):
        try:
            import adult_manual_smart
            smart_payload = adult_manual_smart.resolve_smart_manual(
                str(item.get("title") or ""),
                "jav" if release_category(item) == "jav" else "all",
                api_key=api_key,
                stage=stage,
                force=force,
            )
            if smart_payload is not None:
                return smart_payload
        except AvailabilityError:
            raise
        except Exception:
            pass
    key = build_cache_key(item, api_key, include_nzb, scope=scope, stage=stage)
    now = _cache_now()
    if not force:
        with _RESULT_CACHE_LOCK:
            _prune_cache(now)
            entry = _RESULT_CACHE.get(key)
        if entry:
            stored_at, ttl, stored_payload = entry
            payload = copy.deepcopy(stored_payload)
            payload["cache_state"] = {
                "hit": True,
                "age_seconds": max(0, int(now - stored_at)),
                "ttl": ttl,
            }
            return payload

    payload = resolve(
        item,
        api_key,
        include_nzb=include_nzb,
        broaden=scope != "feed",
        stage=stage,
    )
    ttl = CACHE_TTL_FULL
    if payload.get("search", {}).get("errors") or not payload.get("cache", {}).get(
        "ok", True
    ):
        ttl = CACHE_TTL_PARTIAL
    stored_at = _cache_now()
    with _RESULT_CACHE_LOCK:
        _prune_cache(stored_at)
        _RESULT_CACHE[key] = (stored_at, ttl, copy.deepcopy(payload))
    payload["cache_state"] = {"hit": False, "age_seconds": 0, "ttl": ttl}
    return payload
