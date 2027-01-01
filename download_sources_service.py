"""Persistent download-source observations for AI Curator and Release Radar.

Implements the core persistence and provider-identity contract from
CR-2026-12-29-PERSISTENT-DOWNLOAD-SOURCES (see docs/dev-handoff.md):

- Records live in ``smart_app.db`` (table ``download_sources``) and are keyed
  by an opaque server-side ``source_id``; the UI never receives provider URLs,
  tokens or API keys.
- Only validated durable identifiers are stored as ``release_identity``:
  a normalized torrent infohash or a validated DrunkenSlug GUID. Prowlarr NZB
  references use a short-lived in-memory token and are kept as
  ``historical_only`` rows without a durable identity.
- Category-scoped associations (``download_source_links``) map a source record
  to a stable pick/watch/release key inside a named scope (for example an AI
  Curator pick or a Release Radar watch). Title-only matching is never used.
- Availability checks are separate from ``last_observed_at`` and never extend
  the 90-day retention window. Failed checks never prove a source is gone and
  never overwrite the last successful state; staleness reflects the freshness of
  the last successful availability, not the latest failed retry.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import os
import re
import sqlite3
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional

import database_manager as db
import smart_news_db as smart_db

RETENTION_DAYS = 90
MAX_LOOKUP_IDS = 200
MAX_UPSERT_BATCH = 200
MAX_REFRESH_BATCH = 25
PRUNE_BATCH = 500
FRESH_SUCCESS_SECONDS = 240

ALLOWED_CATEGORIES = frozenset(
    str(cat) for cat in db.VALID_CATEGORIES if str(cat) != "uncategorized"
)
_SOURCE_KINDS = frozenset({"torrent", "nzb"})
_KIND_ALIASES = {"torrent": "torrent", "usenet": "nzb", "nzb": "nzb"}
_HEX40_RE = re.compile(r"^[a-f0-9]{40}$")
_BASE32_RE = re.compile(r"^[a-z2-7]{32}$")
_MAGNET_HASH_RE = re.compile(r"urn:btih:([a-fA-F0-9]{40}|[a-zA-Z2-7]{32})", re.IGNORECASE)
_PROVIDER_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,39}$")
_DS_GUID_RE = re.compile(r"^[A-Za-z0-9._~-]{1,200}$")
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_ASSOCIATION_KEY_RE = re.compile(r"^[A-Za-z0-9_.:|-]{1,200}$")


class DownloadSourceError(ValueError):
    """Invalid category, identifier or batch passed to the public API."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = int(status)


def _now(now: Optional[datetime] = None) -> datetime:
    return now if now is not None else datetime.now()


def _iso(value: Optional[datetime]) -> str:
    return "" if value is None else value.isoformat(timespec="seconds")


def _cutoff(now: Optional[datetime] = None) -> str:
    return _iso(_now(now) - timedelta(days=RETENTION_DAYS))


def normalize_category(value: Any) -> str:
    category = str(value or "").strip().lower()
    if category not in ALLOWED_CATEGORIES:
        raise DownloadSourceError(
            f"Invalid category. Expected one of: {', '.join(sorted(ALLOWED_CATEGORIES))}."
        )
    return category


def normalize_infohash(value: Any) -> str:
    """Normalize a 40-hex or 32-char base32 infohash (or a magnet link) to hex."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    if raw.lower().startswith("magnet:"):
        match = _MAGNET_HASH_RE.search(raw)
        raw = match.group(1) if match else ""
    raw = raw.strip().lower()
    if _HEX40_RE.fullmatch(raw):
        return raw
    if _BASE32_RE.fullmatch(raw):
        try:
            decoded = base64.b32decode(raw.upper())
        except (binascii.Error, ValueError):
            return ""
        hex_value = decoded.hex()
        if _HEX40_RE.fullmatch(hex_value):
            return hex_value
    return ""


def _normalize_provider(value: Any) -> str:
    provider = str(value or "").strip().lower()
    if not _PROVIDER_RE.fullmatch(provider):
        raise DownloadSourceError("Invalid provider_key.")
    return provider


def _clean_title(value: Any) -> str:
    return " ".join(str(value or "").split())[:400]


def _clean_indexer(value: Any) -> str:
    return " ".join(str(value or "").split())[:100]


def _size_bytes(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def _validate_association(scope_value: Any, key_value: Any) -> tuple:
    scope = str(scope_value or "").strip().lower()
    key = str(key_value or "").strip()
    if not scope and not key:
        return ("", "")
    if not scope or not key:
        raise DownloadSourceError(
            "association_scope and association_key must be provided together."
        )
    if not _PROVIDER_RE.fullmatch(scope):
        raise DownloadSourceError("Invalid association_scope.")
    if not _ASSOCIATION_KEY_RE.fullmatch(key):
        raise DownloadSourceError("Invalid association_key.")
    return (scope, key)


def _source_id(
    category: str,
    provider_key: str,
    source_kind: str,
    identity_kind: str,
    release_identity: str,
    fallback_fingerprint: str,
) -> str:
    identity = release_identity or fallback_fingerprint
    raw = f"{category}|{provider_key}|{source_kind}|{identity_kind}|{identity}"
    return "ds_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def build_source_record(
    category: Any,
    raw: Any,
    *,
    observed_at: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Validate one observed source record and return the whitelisted row.

    Only explicitly named fields are read; URL/token/credential fields passed
    by a caller are ignored and never persisted.
    """
    clean_category = normalize_category(category)
    if not isinstance(raw, dict):
        raise DownloadSourceError("Each source record must be an object.")
    provider_key = _normalize_provider(raw.get("provider_key") or raw.get("provider") or "")
    source_kind = _KIND_ALIASES.get(
        str(raw.get("source_kind") or raw.get("kind") or "").strip().lower(), ""
    )
    if source_kind not in _SOURCE_KINDS:
        raise DownloadSourceError("Source kind must be 'torrent' or 'nzb'.")
    display_title = _clean_title(raw.get("display_title") or raw.get("title") or "")
    if not display_title:
        raise DownloadSourceError("display_title is required.")
    size_bytes = _size_bytes(raw.get("size_bytes") if "size_bytes" in raw else raw.get("size"))
    provider_indexer = _clean_indexer(
        raw.get("provider_indexer") or raw.get("indexer") or ""
    )
    association_scope, association_key = _validate_association(
        raw.get("association_scope"), raw.get("association_key")
    )

    identity_kind = ""
    release_identity = ""
    historical_only = 0
    availability_state = "unknown"

    if source_kind == "torrent":
        infohash = (
            normalize_infohash(raw.get("release_identity"))
            or normalize_infohash(raw.get("hash"))
            or normalize_infohash(raw.get("infohash"))
            or normalize_infohash(raw.get("info_hash"))
            or normalize_infohash(raw.get("magnet"))
        )
        if not infohash:
            raise DownloadSourceError("Torrent source needs a valid infohash.")
        identity_kind = "infohash"
        release_identity = infohash
    else:
        nzb_indexer = str(raw.get("nzb_indexer") or "").strip().lower()
        provider_key = provider_key or (nzb_indexer if nzb_indexer else "unknown")
        guid = str(raw.get("nzb_item_id") or raw.get("release_identity") or "").strip()
        if provider_key == "drunkenslug" or nzb_indexer == "drunkenslug":
            if not _DS_GUID_RE.fullmatch(guid):
                raise DownloadSourceError("DrunkenSlug NZB source needs a validated GUID.")
            provider_key = "drunkenslug"
            identity_kind = "drunkenslug_guid"
            release_identity = guid
            # Indexer observation is the only availability fact we can claim;
            # TorBox cache status is never inferred for NZB releases.
            availability_state = "present"
        elif provider_key == "prowlarr" or nzb_indexer == "prowlarr":
            # Prowlarr NZB references use a temporary in-memory token; there is
            # no durable identity, so keep display metadata as historical-only.
            provider_key = "prowlarr"
            historical_only = 1
        else:
            # No stable provider item id contract implemented yet.
            historical_only = 1

    observed = _iso(_now(observed_at))
    # Historical-only records have no durable identity; their fallback source id
    # must include the category-scoped association so two picks with identical
    # metadata never share one row. Durable records ignore the fallback because
    # release_identity is always set.
    fallback = "|".join(
        [
            display_title.lower(),
            provider_indexer.lower(),
            str(size_bytes if size_bytes is not None else ""),
            association_scope,
            association_key,
        ]
    )
    source_id = _source_id(
        clean_category,
        provider_key,
        source_kind,
        identity_kind,
        release_identity,
        fallback,
    )
    return {
        "source_id": source_id,
        "category": clean_category,
        "provider_key": provider_key,
        "source_kind": source_kind,
        "identity_kind": identity_kind,
        "release_identity": release_identity,
        "display_title": display_title,
        "size_bytes": size_bytes,
        "provider_indexer": provider_indexer,
        "historical_only": historical_only,
        "association_scope": association_scope,
        "association_key": association_key,
        "first_observed_at": observed,
        "last_observed_at": observed,
        "availability_state": availability_state,
        "availability_checked_at": observed if availability_state == "present" else "",
        "availability_message": "",
        "last_check_outcome": "",
        "last_check_at": "",
        "last_check_message": "",
        "created_at": observed,
        "updated_at": observed,
    }


def upsert_download_sources(
    category: Any,
    records: Any,
    *,
    observed_at: Optional[datetime] = None,
    conn: Any = None,
) -> Dict[str, Any]:
    """Validate and upsert a bounded batch of source observations.

    Returns ``{saved, skipped, errors, results}``; ``results`` carries one
    ``{index, status, source_id}`` entry per input record so callers can
    propagate assigned IDs to picks/watch payloads.
    """
    clean_category = normalize_category(category)
    if not isinstance(records, list):
        raise DownloadSourceError("records must be a list.")
    if len(records) > MAX_UPSERT_BATCH:
        raise DownloadSourceError(f"At most {MAX_UPSERT_BATCH} source records per batch.")
    rows_by_id: Dict[str, Dict[str, Any]] = {}
    links: Dict[tuple, tuple] = {}
    results: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    for index, raw in enumerate(records):
        try:
            record = build_source_record(clean_category, raw, observed_at=observed_at)
        except DownloadSourceError as exc:
            error = {"index": index, "error": str(exc)}
            errors.append(error)
            results.append({"index": index, "status": "error", "error": str(exc)})
            continue
        rows_by_id[record["source_id"]] = record
        scope = record.get("association_scope") or ""
        key = record.get("association_key") or ""
        if scope and key:
            link_key = (record["source_id"], scope, key)
            links[link_key] = (
                record["source_id"],
                clean_category,
                scope,
                key,
                record["created_at"],
            )
        results.append(
            {"index": index, "status": "saved", "source_id": record["source_id"]}
        )
    rows = list(rows_by_id.values())
    if rows:
        # Schema creation/migration is a controlled write boundary here, never
        # in read-only lookup paths.
        smart_db.init_smart_db()
        own = conn is None
        ctx = smart_db.get_connection() if own else contextlib.nullcontext(conn)
        with ctx as active:
            active_scope = smart_db.get_or_create_torbox_cache_scope(active)
            for row in rows:
                active.execute(
                    """INSERT INTO download_sources (
                         source_id, category, provider_key, source_kind, identity_kind,
                         release_identity, display_title, size_bytes, provider_indexer,
                         historical_only, first_observed_at, last_observed_at,
                         availability_state, availability_checked_at, availability_message,
                         last_check_outcome, last_check_at, last_check_message,
                         availability_scope_id, created_at, updated_at
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(source_id) DO UPDATE SET
                         category=excluded.category,
                         provider_key=excluded.provider_key,
                         source_kind=excluded.source_kind,
                         identity_kind=excluded.identity_kind,
                         release_identity=excluded.release_identity,
                         display_title=excluded.display_title,
                         size_bytes=COALESCE(excluded.size_bytes, download_sources.size_bytes),
                         provider_indexer=CASE WHEN excluded.provider_indexer != ''
                           THEN excluded.provider_indexer ELSE download_sources.provider_indexer END,
                         historical_only=excluded.historical_only,
                         last_observed_at=excluded.last_observed_at,
                         availability_state=CASE WHEN excluded.availability_state='present'
                           THEN 'present' ELSE download_sources.availability_state END,
                         availability_checked_at=CASE WHEN excluded.availability_state='present'
                           THEN excluded.availability_checked_at
                           ELSE download_sources.availability_checked_at END,
                         updated_at=excluded.updated_at""",
                    (
                        row["source_id"],
                        row["category"],
                        row["provider_key"],
                        row["source_kind"],
                        row["identity_kind"],
                        row["release_identity"],
                        row["display_title"],
                        row["size_bytes"],
                        row["provider_indexer"],
                        int(row["historical_only"]),
                        row["first_observed_at"],
                        row["last_observed_at"],
                        row["availability_state"],
                        row["availability_checked_at"],
                        row["availability_message"],
                        row["last_check_outcome"],
                        row["last_check_at"],
                        row["last_check_message"],
                        active_scope,
                        row["created_at"],
                        row["updated_at"],
                    ),
                )
            for link in links.values():
                active.execute(
                    """INSERT OR IGNORE INTO download_source_links (
                         source_id, category, association_scope, association_key, created_at
                       ) VALUES (?, ?, ?, ?, ?)""",
                    link,
                )
            if own:
                active.commit()
    saved = sum(1 for item in results if item.get("status") == "saved")
    return {
        "saved": saved,
        "skipped": len(errors),
        "errors": errors,
        "results": results,
    }


def upsert_download_sources_chunked(
    category: Any,
    records: Any,
    *,
    observed_at: Optional[datetime] = None,
    chunk_size: int = MAX_UPSERT_BATCH,
) -> Dict[str, Any]:
    """Upsert an arbitrary-size observation list in bounded batches.

    Each chunk keeps its own partial/error results; callers can log safe
    diagnostics instead of dropping an oversized batch silently.
    """
    clean_category = normalize_category(category)
    if not isinstance(records, list):
        raise DownloadSourceError("records must be a list.")
    try:
        size = max(1, min(int(chunk_size or MAX_UPSERT_BATCH), MAX_UPSERT_BATCH))
    except (TypeError, ValueError):
        size = MAX_UPSERT_BATCH
    saved = skipped = chunks = 0
    errors: List[Dict[str, Any]] = []
    results: List[Dict[str, Any]] = []
    for offset in range(0, len(records), size):
        part = upsert_download_sources(
            clean_category, records[offset:offset + size], observed_at=observed_at
        )
        chunks += 1
        saved += int(part.get("saved") or 0)
        skipped += int(part.get("skipped") or 0)
        for error in part.get("errors") or []:
            errors.append(
                {"index": offset + int(error.get("index") or 0), "error": error.get("error") or ""}
            )
        for item in part.get("results") or []:
            entry = dict(item)
            entry["index"] = offset + int(entry.get("index") or 0)
            results.append(entry)
    return {
        "saved": saved,
        "skipped": skipped,
        "errors": errors,
        "results": results,
        "chunks": chunks,
    }


def _candidate_provider_key(raw: Dict[str, Any]) -> str:
    for field in ("provider_key", "nzb_indexer", "indexer", "source"):
        value = str(raw.get(field) or "").strip().lower()
        if not value:
            continue
        if value == "prowlarr" or "prowlarr" in value:
            return "prowlarr"
        if "drunkenslug" in value:
            return "drunkenslug"
        first = re.split(r"[,\s]+", value)[0].strip()
        normalized = re.sub(r"[^a-z0-9_.-]+", "_", first).strip("_.-")[:40]
        if normalized and re.match(r"^[a-z0-9]", normalized):
            return normalized
    return "unknown"


def observe_search_results(
    category: Any,
    candidates: Any,
    *,
    association_scope: Any = "",
    association_key: Any = "",
    observed_at: Optional[datetime] = None,
    limit: int = 100,
) -> Dict[str, Any]:
    """Persist validated source rows returned by a staged search.

    Handles the shared Discovery ``search-cache`` torrent/NZB row shape and the
    adult availability row shape. Rows without a usable identity are skipped;
    callers must pass only candidates whose category is trustworthy.
    """
    clean_category = normalize_category(category)
    scope, key = _validate_association(association_scope, association_key)
    if not isinstance(candidates, list):
        return {"saved": 0, "skipped": 0, "errors": [], "results": [], "chunks": 0}
    try:
        cap = max(1, min(int(limit or 100), MAX_UPSERT_BATCH))
    except (TypeError, ValueError):
        cap = 100
    records: List[Dict[str, Any]] = []
    for raw in candidates[:cap]:
        if not isinstance(raw, dict):
            continue
        kind = str(raw.get("kind") or "").strip().lower()
        hash_value = raw.get("hash") or raw.get("infohash") or raw.get("info_hash") or ""
        magnet = str(raw.get("magnet") or "")
        is_torrent = kind == "torrent" or (not kind and bool(hash_value or magnet))
        is_nzb = kind in ("usenet", "nzb")
        if not is_torrent and not is_nzb:
            continue
        title = raw.get("title") or raw.get("display_title") or raw.get("name") or ""
        size_value = raw.get("size_bytes") if raw.get("size_bytes") is not None else raw.get("size")
        if is_torrent:
            provider = _candidate_provider_key(
                {
                    "provider_key": raw.get("provider_key"),
                    "indexer": raw.get("prowlarr_indexer") or raw.get("indexer"),
                    "source": raw.get("source"),
                }
            )
            record = {
                "provider_key": provider,
                "source_kind": "torrent",
                "hash": hash_value,
                "magnet": magnet,
                "display_title": title,
                "size_bytes": size_value,
                "provider_indexer": (
                    raw.get("prowlarr_indexer") or raw.get("indexer") or raw.get("source") or ""
                ),
            }
        else:
            nzb_indexer = str(raw.get("nzb_indexer") or raw.get("indexer") or "").strip().lower()
            if nzb_indexer == "drunkenslug" or "drunkenslug" in str(raw.get("source") or "").lower():
                provider = "drunkenslug"
            elif nzb_indexer == "prowlarr" or "prowlarr" in str(raw.get("source") or "").lower():
                provider = "prowlarr"
            else:
                provider = _candidate_provider_key(
                    {"indexer": nzb_indexer, "source": raw.get("source")}
                )
            record = {
                "provider_key": provider,
                "source_kind": "nzb",
                "nzb_indexer": nzb_indexer or provider,
                "nzb_item_id": raw.get("nzb_item_id") or "",
                "display_title": title,
                "size_bytes": size_value,
                "provider_indexer": (
                    raw.get("indexer") or raw.get("source") or raw.get("nzb_indexer") or ""
                ),
            }
        if scope and key:
            record["association_scope"] = scope
            record["association_key"] = key
        records.append(record)
    return upsert_download_sources_chunked(
        clean_category, records, observed_at=observed_at
    )


def _parse_iso(value: Any) -> Optional[datetime]:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _is_stale(row: Dict[str, Any], now: datetime) -> bool:
    """Freshness of the last successful availability (retry state excluded).

    A failed or unsupported check never makes an old/unknown availability look
    fresh; callers show the latest check outcome separately.
    """
    checked = _parse_iso(row.get("availability_checked_at"))
    if checked is None:
        return True
    return (now - checked).total_seconds() > FRESH_SUCCESS_SECONDS


def _public_row(
    row: Dict[str, Any], now: datetime, active_scope: str = ""
) -> Dict[str, Any]:
    state = str(row.get("availability_state") or "unknown")
    checked_at = row.get("availability_checked_at") or ""
    checked_message = row.get("availability_message") or ""
    last_check_outcome = row.get("last_check_outcome") or ""
    last_check_at = row.get("last_check_at") or ""
    last_check_message = row.get("last_check_message") or ""
    if state in ("cached", "uncached") and (
        not active_scope
        or str(row.get("availability_scope_id") or "") != active_scope
    ):
        # Legacy or previous-credential verdicts are never current cache facts.
        state = "unknown"
        checked_at = ""
        checked_message = ""
        last_check_outcome = ""
        last_check_at = ""
        last_check_message = ""
    return {
        "source_id": row["source_id"],
        "category": row["category"],
        "provider_key": row["provider_key"],
        "source_kind": row["source_kind"],
        "identity_kind": row["identity_kind"],
        "release_identity": row["release_identity"],
        "display_title": row["display_title"],
        "size_bytes": row["size_bytes"],
        "provider_indexer": row["provider_indexer"],
        "historical_only": bool(row["historical_only"]),
        "first_observed_at": row["first_observed_at"],
        "last_observed_at": row["last_observed_at"],
        "availability_state": state,
        "availability_checked_at": checked_at,
        "availability_message": checked_message,
        "last_check_outcome": last_check_outcome,
        "last_check_at": last_check_at,
        "last_check_message": last_check_message,
        "stale": _is_stale(
            {"availability_checked_at": checked_at}, now
        ),
    }


def _normalize_identity_filter(identity: Any) -> Optional[tuple]:
    """Return ``(identity_kind, release_identity)`` for an identity filter."""
    text = str(identity or "").strip()
    if not text:
        return None
    low = text.lower()
    if low.startswith("infohash:"):
        infohash = normalize_infohash(text.split(":", 1)[1])
        if not infohash:
            raise DownloadSourceError("Invalid infohash identity.")
        return ("infohash", infohash)
    if low.startswith("drunkenslug_guid:") or low.startswith("drunkenslug:"):
        guid = text.split(":", 1)[1].strip()
        if not _DS_GUID_RE.fullmatch(guid):
            raise DownloadSourceError("Invalid DrunkenSlug GUID identity.")
        return ("drunkenslug_guid", guid)
    infohash = normalize_infohash(text)
    if infohash:
        return ("infohash", infohash)
    raise DownloadSourceError(
        "identity must be 'infohash:<hash>' or 'drunkenslug_guid:<guid>'."
    )


def _open_readonly_connection() -> Optional[sqlite3.Connection]:
    """Open smart_app.db in SQLite read-only mode without creating/migrating."""
    path = os.path.join(db.DB_DIR, "smart_app.db")
    if not os.path.isfile(path):
        return None
    uri = (
        "file:"
        + path.replace("\\", "/").replace("?", "%3f").replace("#", "%23")
        + "?mode=ro"
    )
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=15.0)
    except sqlite3.Error:
        return None
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=15000")
    except sqlite3.Error:
        pass
    return conn


def lookup_download_sources(
    category: Any,
    *,
    ids: Any = None,
    identity: Any = None,
    association_scope: Any = None,
    association_key: Any = None,
    limit: Any = None,
    now: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """Read-only lookup of retained source records.

    Product Owner direction (2026-12-29): retained records are kept
    indefinitely by default and lookup does not exclude records older than 90
    days; deletion is a separate explicit user action. Never calls providers,
    starts tasks, creates schema or writes migrations.
    """
    clean_category = normalize_category(category)
    clean_ids: List[str] = []
    if ids is not None:
        if not isinstance(ids, list):
            raise DownloadSourceError("ids must be a list.")
        if len(ids) > MAX_LOOKUP_IDS:
            raise DownloadSourceError(f"At most {MAX_LOOKUP_IDS} ids per lookup.")
        for raw_id in ids:
            value = str(raw_id or "").strip()
            if not value or not _SAFE_ID_RE.fullmatch(value):
                raise DownloadSourceError("Each id must be a valid source id.")
            if value not in clean_ids:
                clean_ids.append(value)
        if not clean_ids:
            # An explicit empty selection must not become a category-wide list.
            return []
    identity_filter = _normalize_identity_filter(identity)
    scope, key = _validate_association(association_scope, association_key)
    try:
        effective_limit = int(limit) if limit is not None else MAX_LOOKUP_IDS
    except (TypeError, ValueError):
        raise DownloadSourceError("limit must be a number.")
    if effective_limit < 1 or effective_limit > MAX_LOOKUP_IDS:
        raise DownloadSourceError(f"limit must be between 1 and {MAX_LOOKUP_IDS}.")

    reference_now = _now(now)
    conn = _open_readonly_connection()
    if conn is None:
        return []
    try:
        tables = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name IN ('download_sources', 'download_source_links')"
            ).fetchall()
        }
        if "download_sources" not in tables:
            return []
        active_scope = smart_db.read_torbox_cache_scope(conn)
        if scope and "download_source_links" not in tables:
            return []
        sql = ["SELECT ds.* FROM download_sources ds"]
        params: List[Any] = []
        if scope:
            sql.append(
                "JOIN download_source_links l "
                "ON l.source_id = ds.source_id AND l.category = ds.category"
            )
        sql.append("WHERE ds.category = ?")
        params.append(clean_category)
        if scope:
            sql.append("AND l.association_scope = ? AND l.association_key = ?")
            params.extend([scope, key])
        if clean_ids:
            placeholders = ",".join("?" for _ in clean_ids)
            sql.append(f"AND ds.source_id IN ({placeholders})")
            params.extend(clean_ids)
        if identity_filter:
            sql.append("AND ds.identity_kind = ? AND ds.release_identity = ?")
            params.extend(identity_filter)
        sql.append("ORDER BY ds.last_observed_at DESC LIMIT ?")
        params.append(effective_limit)
        rows = conn.execute(" ".join(sql), params).fetchall()
    except sqlite3.Error as exc:
        raise DownloadSourceError(
            "Download source store could not be read.", 503
        ) from exc
    finally:
        conn.close()
    return [
        _public_row(dict(row), reference_now, active_scope) for row in rows
    ]


def prune_download_sources(
    *,
    now: Optional[datetime] = None,
    batch: int = PRUNE_BATCH,
) -> int:
    """Delete up to ``batch`` expired source records and their links atomically.

    Selects a bounded set of expired source IDs first and deletes
    ``download_source_links`` and ``download_sources`` rows only for exactly
    those IDs inside one immediate transaction, so records beyond the batch
    keep their links and concurrent observations of fresh rows are untouched.
    """
    try:
        effective_batch = max(1, min(int(batch or PRUNE_BATCH), PRUNE_BATCH))
    except (TypeError, ValueError):
        effective_batch = PRUNE_BATCH
    smart_db.init_smart_db()
    cutoff = _cutoff(now)
    with smart_db.get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            id_rows = conn.execute(
                """SELECT source_id FROM download_sources
                   WHERE last_observed_at < ?
                   ORDER BY last_observed_at ASC, source_id ASC LIMIT ?""",
                (cutoff, effective_batch),
            ).fetchall()
            source_ids = [str(row[0]) for row in id_rows]
            if not source_ids:
                conn.commit()
                return 0
            placeholders = ",".join("?" for _ in source_ids)
            conn.execute(
                f"DELETE FROM download_source_links WHERE source_id IN ({placeholders})",
                source_ids,
            )
            cursor = conn.execute(
                f"DELETE FROM download_sources WHERE source_id IN ({placeholders})",
                source_ids,
            )
            conn.commit()
            return int(cursor.rowcount or 0)
        except BaseException:
            conn.rollback()
            raise


def download_source_storage_stats(*, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Read-only storage summary for the source-storage dashboard.

    Does not create/migrate the DB, call providers or start tasks, and exposes
    no URLs/tokens. Reports retained totals, the 90-day split used by the
    explicit cleanup action, provider breakdown, oldest/newest observations and
    the smart_app.db file size (not a table-size estimate).
    """
    reference_now = _now(now)
    cutoff = _iso(reference_now - timedelta(days=RETENTION_DAYS))
    path = os.path.join(db.DB_DIR, "smart_app.db")
    try:
        database_size_bytes = os.path.getsize(path) if os.path.isfile(path) else 0
    except OSError:
        database_size_bytes = 0
    summary: Dict[str, Any] = {
        "ok": True,
        "total_sources": 0,
        "recent_sources": 0,
        "expired_sources": 0,
        "database_size_bytes": int(database_size_bytes),
        "oldest_observed_at": "",
        "newest_observed_at": "",
        "providers": [],
    }
    conn = _open_readonly_connection()
    if conn is None:
        return summary
    try:
        tables = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name='download_sources'"
            ).fetchall()
        }
        if "download_sources" not in tables:
            return summary
        totals = conn.execute(
            """SELECT COUNT(*) AS total,
                      COALESCE(SUM(CASE WHEN last_observed_at >= ? THEN 1 ELSE 0 END), 0) AS recent,
                      COALESCE(SUM(CASE WHEN last_observed_at < ? THEN 1 ELSE 0 END), 0) AS expired,
                      COALESCE(MIN(last_observed_at), '') AS oldest,
                      COALESCE(MAX(last_observed_at), '') AS newest
               FROM download_sources""",
            (cutoff, cutoff),
        ).fetchone()
        summary.update(
            {
                "total_sources": int(totals["total"] or 0),
                "recent_sources": int(totals["recent"] or 0),
                "expired_sources": int(totals["expired"] or 0),
                "oldest_observed_at": str(totals["oldest"] or ""),
                "newest_observed_at": str(totals["newest"] or ""),
            }
        )
        providers = conn.execute(
            """SELECT provider_key, COUNT(*) AS total,
                      COALESCE(SUM(CASE WHEN last_observed_at < ? THEN 1 ELSE 0 END), 0) AS expired
               FROM download_sources
               GROUP BY provider_key
               ORDER BY total DESC, provider_key ASC""",
            (cutoff,),
        ).fetchall()
        summary["providers"] = [
            {
                "provider": str(row["provider_key"]),
                "total": int(row["total"] or 0),
                "expired": int(row["expired"] or 0),
            }
            for row in providers
        ]
    except sqlite3.Error as exc:
        raise DownloadSourceError(
            "Download source store could not be read.", 503
        ) from exc
    finally:
        conn.close()
    return summary


def _create_source_cleanup_backup() -> str:
    """Create and verify an online smart_app.db backup before deleting rows."""
    os.makedirs(db.BACKUP_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    filename = f"smart_app_backup_pre_source_cleanup_{stamp}.db"
    path = os.path.join(db.BACKUP_DIR, filename)
    if not smart_db.backup_to(path):
        raise RuntimeError("Smart App backup failed; cleanup aborted.")
    verify = sqlite3.connect(path)
    try:
        row = verify.execute("PRAGMA integrity_check;").fetchone()
    finally:
        verify.close()
    if not row or str(row[0]).lower() != "ok":
        raise RuntimeError("Smart App backup integrity check failed; cleanup aborted.")
    return filename


def cleanup_expired_download_sources(
    *,
    now: Optional[datetime] = None,
    batch: int = PRUNE_BATCH,
    raise_if_cancelled: Optional[Callable[[], None]] = None,
    progress: Optional[Callable[[int, int, str], None]] = None,
    create_backup: bool = True,
) -> Dict[str, Any]:
    """Explicit user-initiated deletion of sources observed more than 90 days ago.

    Records are retained indefinitely unless this explicit action runs. A
    verified Smart App online backup is created before any deletion when there
    is expired data; deletion proceeds in bounded committed batches and stops
    between batches on cancellation, keeping already-deleted batches.
    """
    reference_now = _now(now)
    expired_total = int(
        download_source_storage_stats(now=reference_now).get("expired_sources") or 0
    )
    if expired_total <= 0:
        return {"ok": True, "deleted": 0, "remaining": 0, "backup": ""}
    backup_file = _create_source_cleanup_backup() if create_backup else ""
    deleted = 0
    while True:
        if raise_if_cancelled is not None:
            raise_if_cancelled()
        count = prune_download_sources(now=reference_now, batch=batch)
        if count <= 0:
            break
        deleted += count
        if progress is not None:
            progress(deleted, expired_total, f"Deleting source records older than 90 days ({deleted}/{expired_total})...")
    remaining = int(
        download_source_storage_stats(now=reference_now).get("expired_sources") or 0
    )
    return {
        "ok": True,
        "deleted": deleted,
        "remaining": remaining,
        "backup": backup_file,
    }


def run_cleanup_task(batch: int = PRUNE_BATCH) -> Dict[str, Any]:
    """Worker entry used by the explicit ``news_source_cleanup`` task."""
    from task_state import TASK_MGR

    TASK_MGR.update(
        stage="Cleanup sources",
        current=0,
        total=0,
        message="Preparing verified Smart App backup...",
    )

    def progress(current: int, total: int, message: str) -> None:
        TASK_MGR.update(current=current, total=total, message=message)

    summary = cleanup_expired_download_sources(
        batch=batch,
        raise_if_cancelled=TASK_MGR.raise_if_cancelled,
        progress=progress,
    )
    TASK_MGR.update(
        current=int(summary.get("deleted") or 0),
        total=int(summary.get("deleted") or 0) + int(summary.get("remaining") or 0),
        message=(
            f"Source cleanup finished: {summary.get('deleted', 0)} deleted, "
            f"{summary.get('remaining', 0)} remaining."
        ),
    )
    return {"task": "news_source_cleanup", **summary}


def normalize_source_ids(source_ids: Any, *, limit: int = MAX_REFRESH_BATCH) -> List[str]:
    """Validate an optional batch of source ids for lookup/refresh."""
    if not isinstance(source_ids, list):
        raise DownloadSourceError("source_ids must be a list.")
    clean_ids: List[str] = []
    for raw_id in source_ids:
        value = str(raw_id or "").strip()
        if not value or not _SAFE_ID_RE.fullmatch(value):
            raise DownloadSourceError("Each source_id must be a valid source id.")
        if value not in clean_ids:
            clean_ids.append(value)
    if not clean_ids:
        raise DownloadSourceError("At least one source_id is required.")
    if len(clean_ids) > limit:
        raise DownloadSourceError(f"At most {limit} sources per refresh.")
    return clean_ids


def refresh_download_sources(
    category: Any,
    source_ids: Any,
    *,
    now: Optional[datetime] = None,
    raise_if_cancelled: Optional[Callable[[], None]] = None,
    progress: Optional[Callable[[int, int, str], None]] = None,
) -> Dict[str, Any]:
    """Refresh availability for a bounded batch of saved sources.

    Torrent rows use the existing TorBox hash check on this explicit action.
    NZB rows never report TorBox cache status; their availability stays at the
    last indexer observation and the refresh records an explicit unsupported
    outcome. Failed checks never erase the last successful availability state.
    """
    clean_category = normalize_category(category)
    clean_ids = normalize_source_ids(source_ids, limit=MAX_REFRESH_BATCH)

    smart_db.init_smart_db()
    active_scope = smart_db.get_or_create_torbox_cache_scope()
    reference_now = _now(now)
    now_iso = _iso(reference_now)
    placeholders = ",".join("?" for _ in clean_ids)
    with smart_db.get_connection() as conn:
        found_rows = conn.execute(
            f"""SELECT * FROM download_sources
                WHERE category = ? AND source_id IN ({placeholders})""",
            [clean_category, *clean_ids],
        ).fetchall()
    rows_by_id = {str(row["source_id"]): dict(row) for row in found_rows}

    if raise_if_cancelled is not None:
        raise_if_cancelled()

    torrent_rows = [
        rows_by_id[sid]
        for sid in clean_ids
        if sid in rows_by_id
        and rows_by_id[sid]["source_kind"] == "torrent"
        and rows_by_id[sid]["identity_kind"] == "infohash"
        and rows_by_id[sid]["release_identity"]
    ]
    hashes = [str(row["release_identity"]) for row in torrent_rows]
    check_ok = False
    cached_hashes: set = set()
    check_message = ""
    if hashes:
        api_key = str((db.get_settings() or {}).get("torbox_api_key") or "").strip()
        if not api_key:
            check_ok = False
            check_message = "TorBox API Key is not configured in Settings."
        else:
            import torbox_api

            diagnostics: Dict[str, Any] = {}
            try:
                cached_hashes = torbox_api._check_torbox_cached_hashes(
                    api_key, "torrent", hashes[:25], diagnostics=diagnostics
                )
            except Exception as exc:
                diagnostics = {"ok": False, "reason": type(exc).__name__}
                cached_hashes = set()
            check_ok = bool(diagnostics.get("ok"))
            if not check_ok:
                reason = str(diagnostics.get("reason") or "").strip()
                status = diagnostics.get("http_status")
                check_message = (
                    f"TorBox cache check failed ({reason})."
                    if reason
                    else (
                        f"TorBox cache check failed (HTTP {status})."
                        if status
                        else "TorBox cache check failed."
                    )
                )

    results: List[Dict[str, Any]] = []
    total = len(clean_ids)
    for position, sid in enumerate(clean_ids, start=1):
        if raise_if_cancelled is not None:
            raise_if_cancelled()
        if progress is not None:
            progress(position - 1, total, f"Refreshing saved source {position}/{total}...")
        row = rows_by_id.get(sid)
        if row is None:
            results.append(
                {
                    "source_id": sid,
                    "found": False,
                    "error": "Source record not found or expired.",
                }
            )
            continue
        if row["source_kind"] == "torrent" and row["identity_kind"] == "infohash":
            row_scope = str(row.get("availability_scope_id") or "")
            if check_ok:
                state = "cached" if str(row["release_identity"]) in cached_hashes else "uncached"
                row.update(
                    {
                        "availability_state": state,
                        "availability_checked_at": now_iso,
                        "availability_message": "",
                        "last_check_outcome": "ok",
                        "last_check_at": now_iso,
                        "last_check_message": "",
                        "updated_at": now_iso,
                        "availability_scope_id": active_scope,
                    }
                )
            else:
                # Failure keeps the last successful state and records only the
                # latest check outcome; never report a failed check as uncached.
                if row_scope != active_scope:
                    # A verdict from an earlier credential generation is not a
                    # last success for the current account and must not return.
                    row.update(
                        {
                            "availability_state": "unknown",
                            "availability_checked_at": "",
                            "availability_message": "",
                            "availability_scope_id": active_scope,
                        }
                    )
                row.update(
                    {
                        "last_check_outcome": "error",
                        "last_check_at": now_iso,
                        "last_check_message": check_message,
                        "updated_at": now_iso,
                    }
                )
        else:
            # NZB: availability is the last indexer observation; a saved record
            # cannot be re-resolved automatically and never implies TorBox cache.
            row.update(
                {
                    "last_check_outcome": "unsupported",
                    "last_check_at": now_iso,
                    "last_check_message": (
                        "NZB availability is not re-resolved automatically; "
                        "run a new search to confirm presence."
                    ),
                    "availability_scope_id": active_scope,
                    "updated_at": now_iso,
                }
            )
        results.append(
            {
                "source_id": sid,
                "found": True,
                "source_kind": row["source_kind"],
                "provider_key": row["provider_key"],
                "historical_only": bool(row["historical_only"]),
                "availability_state": row["availability_state"],
                "availability_checked_at": row["availability_checked_at"],
                "availability_message": row["availability_message"],
                "last_check_outcome": row["last_check_outcome"],
                "last_check_at": row["last_check_at"],
                "last_check_message": row["last_check_message"],
                "stale": _is_stale(row, reference_now),
            }
        )

    updated_rows = [rows_by_id[sid] for sid in clean_ids if sid in rows_by_id]
    if updated_rows:
        with smart_db.get_connection() as conn:
            for row in updated_rows:
                conn.execute(
                    """UPDATE download_sources SET
                         availability_state = ?,
                         availability_checked_at = ?,
                         availability_message = ?,
                         last_check_outcome = ?,
                         last_check_at = ?,
                         last_check_message = ?,
                         availability_scope_id = ?,
                         updated_at = ?
                       WHERE source_id = ? AND category = ?""",
                    (
                        row["availability_state"],
                        row["availability_checked_at"],
                        row["availability_message"],
                        row["last_check_outcome"],
                        row["last_check_at"],
                        row["last_check_message"],
                        row["availability_scope_id"],
                        row["updated_at"],
                        row["source_id"],
                        clean_category,
                    ),
                )
            conn.commit()
    if progress is not None:
        progress(total, total, "Saved source refresh finished.")
    return {
        "ok": True,
        "category": clean_category,
        "checked": len(updated_rows),
        "not_found": sum(1 for item in results if not item.get("found")),
        "results": results,
    }


def run_refresh_task(category: str, source_ids: List[str]) -> Dict[str, Any]:
    """Worker entry used by the ``news_source_refresh`` task."""
    from task_state import TASK_MGR

    total = len(source_ids) if isinstance(source_ids, list) else 0
    TASK_MGR.update(
        stage="Refresh sources",
        current=0,
        total=total,
        message="Refreshing saved download sources...",
    )

    def progress(current: int, count: int, message: str) -> None:
        TASK_MGR.update(current=current, total=count, message=message)

    summary = refresh_download_sources(
        category,
        source_ids,
        raise_if_cancelled=TASK_MGR.raise_if_cancelled,
        progress=progress,
    )
    TASK_MGR.update(
        current=summary.get("checked", 0),
        total=total,
        message="Saved source refresh finished.",
    )
    return summary


def _safe_cache_message(value: Any) -> str:
    text = " ".join(str(value or "").split())
    return text[:200]


def _unknown_cache(check_outcome: str = "", message: str = "") -> Dict[str, Any]:
    return {
        "state": "unknown",
        "checked_at": "",
        "stale": True,
        "check_outcome": check_outcome,
        "message": _safe_cache_message(message),
    }


def lookup_catalog_cache_states(
    identities: Any,
    *,
    now: Optional[datetime] = None,
) -> Dict[tuple, Dict[str, Any]]:
    """Return current account-scoped cache verdicts for durable catalog sources.

    ``identities`` is an iterable of dicts with ``source_kind``, ``identity_kind``,
    ``identity_scope``, and ``release_identity``. The result is keyed by that
    four-tuple. This is read-only: it never initializes/migrates Smart DB and
    never calls a provider. Missing, legacy, previous-generation, or NZB rows
    resolve to ``unknown``; old cached/uncached values are never returned.
    """
    keys: List[tuple] = []
    for raw in identities or []:
        if isinstance(raw, dict):
            key = (
                str(raw.get("source_kind") or ""),
                str(raw.get("identity_kind") or ""),
                str(raw.get("identity_scope") or ""),
                str(raw.get("release_identity") or ""),
            )
        elif isinstance(raw, (tuple, list)) and len(raw) == 4:
            key = (str(raw[0] or ""), str(raw[1] or ""), str(raw[2] or ""), str(raw[3] or ""))
        else:
            continue
        if key not in keys:
            keys.append(key)
    result = {key: _unknown_cache() for key in keys}
    torrent_hashes: Dict[str, set] = {}
    for key in keys:
        source_kind, identity_kind, identity_scope, raw_identity = key
        if (
            source_kind == "torrent"
            and identity_kind == "infohash"
            and identity_scope == "global"
        ):
            infohash = normalize_infohash(raw_identity)
            if infohash:
                torrent_hashes.setdefault(infohash, set()).add(key)
        elif source_kind == "nzb":
            result[key] = _unknown_cache(
                "unsupported", "NZB availability is not a TorBox cache verdict."
            )
    if not torrent_hashes:
        return result

    reference_now = _now(now)
    conn = _open_readonly_connection()
    if conn is None:
        return result
    try:
        tables = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name IN ('download_sources', 'operational_account_scopes')"
            ).fetchall()
        }
        if not {"download_sources", "operational_account_scopes"}.issubset(tables):
            return result
        columns = {
            str(row[1])
            for row in conn.execute("PRAGMA table_info(download_sources)").fetchall()
        }
        if "availability_scope_id" not in columns:
            return result
        active_scope = smart_db.read_torbox_cache_scope(conn)
        if not active_scope:
            return result
        hashes = list(torrent_hashes)
        best: Dict[str, Dict[str, Any]] = {}
        conflicts = set()
        for offset in range(0, len(hashes), 500):
            chunk = hashes[offset:offset + 500]
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"""SELECT source_id, release_identity, availability_state,
                           availability_checked_at, availability_message,
                           last_check_outcome, last_check_at, last_check_message
                      FROM download_sources
                     WHERE identity_kind = 'infohash'
                       AND release_identity IN ({placeholders})
                       AND availability_scope_id = ?
                       AND availability_state IN ('cached', 'uncached')""",
                [*chunk, active_scope],
            ).fetchall()
            for raw_row in rows:
                row = dict(raw_row)
                identity = str(row["release_identity"])
                checked_at = str(row["availability_checked_at"] or "")
                state = str(row["availability_state"])
                current = best.get(identity)
                if current is None or checked_at > str(current["availability_checked_at"] or ""):
                    best[identity] = row
                    conflicts.discard(identity)
                elif checked_at == str(current["availability_checked_at"] or ""):
                    if state != str(current["availability_state"]):
                        conflicts.add(identity)
        for infohash, row in best.items():
            if infohash in conflicts:
                for key in torrent_hashes.get(infohash, set()):
                    result[key] = _unknown_cache(
                        "error", "Conflicting current cache checks; re-check before using cached-only send."
                    )
                continue
            cache = {
                "state": row["availability_state"],
                "checked_at": row["availability_checked_at"] or "",
                "stale": _is_stale(row, reference_now),
                "check_outcome": row["last_check_outcome"] or "",
                "message": _safe_cache_message(
                    row["last_check_message"] or row["availability_message"] or ""
                ),
            }
            for key in torrent_hashes.get(infohash, set()):
                result[key] = cache
        return result
    except sqlite3.Error:
        return result
    finally:
        conn.close()


def check_local_magnet_cache(
    category: Any,
    code: Any,
    items: Any,
    *,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Explicit POST action: observe JAV Local magnets and check TorBox cache.

    Operational observations only. No durable catalog row/link is created and no
    raw magnet is persisted or returned. Provider failures stay ``unknown``.
    """
    clean_category = normalize_category(category)
    if clean_category != "jav":
        raise DownloadSourceError("JAV Local cache checks require category 'jav'.")
    if not isinstance(items, list) or not items:
        raise DownloadSourceError("items must be a non-empty list.")
    if len(items) > MAX_REFRESH_BATCH:
        raise DownloadSourceError(
            f"At most {MAX_REFRESH_BATCH} JAV Local magnet sources per check."
        )
    clean_code = str(code or "").strip()
    if clean_code and not _ASSOCIATION_KEY_RE.fullmatch(clean_code):
        raise DownloadSourceError("Invalid JAV release code for local source association.")

    records: List[Dict[str, Any]] = []
    for raw in items:
        if not isinstance(raw, dict):
            raise DownloadSourceError("Each cache-check item must be an object.")
        record = dict(raw)
        record["provider_key"] = "javword_local"
        record["source_kind"] = "torrent"
        record.setdefault(
            "display_title",
            str(raw.get("title") or clean_code or "JAV Local release").strip(),
        )
        if clean_code:
            record["association_scope"] = "jav_local_code"
            record["association_key"] = clean_code
        records.append(record)

    observed_at = _now(now)
    observed = upsert_download_sources(
        clean_category, records, observed_at=observed_at
    )
    by_index = {
        int(item["index"]): item for item in (observed.get("results") or [])
    }
    source_ids: List[str] = []
    for index in range(len(records)):
        entry = by_index.get(index) or {}
        source_id = str(entry.get("source_id") or "")
        if entry.get("status") == "saved" and source_id and source_id not in source_ids:
            source_ids.append(source_id)
    refreshed = (
        refresh_download_sources(clean_category, source_ids, now=now)
        if source_ids
        else {"results": []}
    )
    refresh_by_id = {
        str(row["source_id"]): row for row in (refreshed.get("results") or [])
    }
    results: List[Dict[str, Any]] = []
    counts = {"cached": 0, "uncached": 0, "unknown": 0}
    for index in range(len(records)):
        entry = by_index.get(index) or {}
        source_id = str(entry.get("source_id") or "")
        row = refresh_by_id.get(source_id) if entry.get("status") == "saved" else None
        if row and row.get("found"):
            state = str(row.get("availability_state") or "unknown")
            if state not in ("cached", "uncached"):
                state = "unknown"
            safe = {
                "state": state,
                "checked_at": row.get("availability_checked_at") or "",
                "stale": bool(row.get("stale", True)),
                "check_outcome": row.get("last_check_outcome") or "",
                "message": _safe_cache_message(
                    row.get("last_check_message")
                    or row.get("availability_message")
                    or entry.get("error")
                    or ""
                ),
            }
        else:
            safe = _unknown_cache(
                "error", entry.get("error") or "Source cache was not checked."
            )
        counts[safe["state"]] = counts.get(safe["state"], 0) + 1
        results.append({"index": index, **safe})
    return {
        "ok": True,
        "category": clean_category,
        "checked": len(source_ids),
        "cache_counts": counts,
        "results": results,
    }
