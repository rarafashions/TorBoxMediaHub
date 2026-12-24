"""Persistent DrunkenSlug releases for the Browse DrunkenSlug surface.

The Browse tab used to spend one Newznab API call per 50 releases on every
page view and kept the last cards in ``cache/drunkenslug_items.json``. The
release rows now live in SQLite (``ds_browse_items``) and are append-only:
opening the tab again renders the saved page without contacting the indexer,
Previous/Next only page through the saved rows, Fetch new releases asks
DrunkenSlug for page 1, Fetch older appends the next unsaved page, and an older
release is never deleted when a fetch adds newer ones.

DrunkenSlug publishes a free thumbnail for every release::

    https://drunkenslug.com/covers/sample/<guid>_thumb.jpg

That path needs no account and no API key, so the cover worker fetches it
directly and stores it in the same ``cache/discover_posters`` directory as the
poster proxy. The browser then hits the cached proxy file instead of making a
second network request.
"""

from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse

import requests

import adult_ds_catalog
import database_manager as db

# A saved copy in this range is reported as fresh; older rows stay readable and
# only Fetch new releases or Fetch older spends an API call.
BROWSE_TTL_SECONDS = 15 * 60
# Mirror of the server route's page cap: Fetch older never extends past page 40.
# Forty pages of 50 releases is a 2,000-release archive window; evidence from the
# live scope (6 pages after weeks of use) says the depth is plenty, so storage
# growth is bounded by rotating whole scopes (BROWSE_MAX_SCOPES) and by trimming
# any scope that somehow exceeds its window instead of raising this depth.
BROWSE_MAX_PAGES = 40
# Keyword searches and three sort orders create one scope each. Keep the most
# recently synced scopes so the table cannot grow without bound.
BROWSE_MAX_SCOPES = 24
BROWSE_SCOPE_MAX_AGE_DAYS = 90

COVER_CACHE_MAX_FILES = 1500
COVER_CACHE_TARGET_FILES = 1200
COVER_CACHE_PRUNE_INTERVAL = 1800
COVER_MAX_BYTES = 8 * 1024 * 1024
COVER_TIMEOUT = (4, 8)
# DrunkenSlug answers 404 for uploads it never matched to a thumbnail. Remember
# that answer for a week so the poster proxy and the warming queue stop asking,
# then try again in case the site generates the sample later.
COVER_MISSING_TTL_SECONDS = 7 * 24 * 60 * 60
# A re-uploaded title can appear several times in one scope; the detail sheet
# lists a few alternatives, not every duplicate forever.
UPLOAD_SIBLING_LIMIT = 3
# A 404 entry only matters while its release is around; headers older than a
# month are rotated out with the scope prune instead of lingering forever.
COVER_STATUS_MAX_AGE_DAYS = 30
# The active scope is swept once per cooldown for rows that never had a cover
# check, so a repeated page view does not re-scan the same scope every time.
COVER_BACKFILL_COOLDOWN_SECONDS = 10 * 60
# "Try all missing covers" walks saved uncached covers one at a time with a
# pause between requests, so a manual sweep never floods DrunkenSlug. Five
# unreachable answers in a row pause the sweep instead of hammering the host.
COVER_SWEEP_DELAY_SECONDS = 0.75
COVER_SWEEP_MAX_FAILURES = 5
# A batch click retries the highest-priority covers first. Unchecked covers
# come before covers with a fresh 404, so a long list shrinks predictably.
COVER_SWEEP_BATCH_SIZE = 25
COVER_SWEEP_BATCH_MAX = 100

_COVER_QUEUE: "queue.Queue[str]" = queue.Queue(maxsize=256)
_COVER_PENDING: set[str] = set()
_COVER_LOCK = threading.Lock()
_COVER_THREAD: Optional[threading.Thread] = None
_COVER_LAST_PRUNE = 0.0
_COVER_BACKFILL_SEEN: Dict[str, float] = {}
_COVER_SWEEP_LOCK = threading.Lock()
_COVER_SWEEP_STOP = threading.Event()
_COVER_SWEEP: Dict[str, Any] = {
    "running": False,
    "stop_requested": False,
    "total": 0,
    "done": 0,
    "cached": 0,
    "missing": 0,
    "failed": 0,
    # A batch click covers ``batch`` covers and leaves ``remaining`` for a
    # later click; a full sweep reports zero for both.
    "batch": 0,
    "remaining": 0,
    "started_at": "",
    "finished_at": "",
    "error": "",
}
_COVER_SWEEP_THREAD: Optional[threading.Thread] = None
_COVER_HTTP = requests.Session()
_COVER_HTTP.headers.update({
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
})

_META_FIELDS = (
    "kind",
    "source_kind",
    "media_type",
    "content",
    "provider",
    "site",
    "site_id",
    "source",
    "indexer",
    "indexer_label",
    "nzb_indexer",
    "hash",
    "query",
    "poster",
)

_UPSERT_ITEM_SQL = """INSERT INTO ds_browse_items
       (scope, guid, title, release_url, cover_url, category, size_bytes,
        published, grabs, meta, created_at, updated_at)
       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
       ON CONFLICT(scope, guid) DO UPDATE SET
           title=excluded.title,
           release_url=excluded.release_url,
           cover_url=excluded.cover_url,
           category=excluded.category,
           size_bytes=excluded.size_bytes,
           published=CASE WHEN excluded.published<>'' THEN excluded.published
                          ELSE ds_browse_items.published END,
           grabs=COALESCE(excluded.grabs, ds_browse_items.grabs),
           meta=excluded.meta,
           updated_at=excluded.updated_at"""

_UPSERT_STATE_SQL = """INSERT INTO ds_browse_state
       (scope, item_count, last_sync_at, last_error, pages_fetched,
        last_has_more, created_at, new_sync_at, page_sync)
       VALUES (?,?,?,?,?,?,?,?,?)
       ON CONFLICT(scope) DO UPDATE SET
           item_count=excluded.item_count,
           last_sync_at=COALESCE(excluded.last_sync_at, ds_browse_state.last_sync_at),
           last_error=excluded.last_error,
           pages_fetched=MAX(ds_browse_state.pages_fetched, excluded.pages_fetched),
           last_has_more=excluded.last_has_more,
           new_sync_at=CASE WHEN COALESCE(excluded.new_sync_at, '')<>''
                            THEN excluded.new_sync_at
                            ELSE ds_browse_state.new_sync_at END,
           page_sync=CASE WHEN excluded.page_sync NOT IN ('', '{}')
                          THEN excluded.page_sync
                          ELSE ds_browse_state.page_sync END,
           created_at=CASE WHEN ds_browse_state.created_at<>''
                           THEN ds_browse_state.created_at
                           ELSE excluded.created_at END"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def scope_for(
    *,
    site_ids: Iterable[Any] = (),
    query: Any = "",
    order: Any = "newest",
    per_page: Any = 50,
) -> str:
    """Stable key for one browse feed (sort + page size + sites + keyword)."""
    ids = ",".join(sorted({
        str(value or "").strip().lower()
        for value in site_ids or ()
        if str(value or "").strip()
    }))
    text = " ".join(str(query or "").split())[:160].lower()
    try:
        size = max(1, int(per_page))
    except (TypeError, ValueError):
        size = 50
    sort = str(order or "newest").strip().lower() or "newest"
    return f"{sort}|{size}|{ids}|{text}"


def _as_int(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _as_grabs(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return None


def _safe_https(value: Any) -> str:
    text = str(value or "").strip()
    if not text.startswith("https://") or len(text) > 600:
        return ""
    try:
        parsed = urlparse(text)
    except ValueError:
        return ""
    if parsed.scheme != "https" or not parsed.hostname:
        return ""
    return text


def _clean_item(item: Dict[str, Any], now: str) -> Optional[Dict[str, Any]]:
    """Shape one Browse card for the table; invalid rows are skipped."""
    if not isinstance(item, dict):
        return None
    guid = str(item.get("nzb_item_id") or "").strip()
    if not adult_ds_catalog.is_safe_guid(guid):
        return None
    title = " ".join(str(item.get("title") or "").split())[:400]
    if not title:
        return None
    release_url = adult_ds_catalog.release_url_for_guid(guid)
    cover_url = adult_ds_catalog.cover_url_for_guid(guid)
    if not cover_url:
        cover_url = _safe_https(item.get("cover_url"))
    poster = item.get("poster")
    if not isinstance(poster, dict) or str(poster.get("url") or "") != cover_url:
        poster = {
            "url": cover_url,
            "source": (
                "drunkenslug" if "drunkenslug.com" in cover_url
                else "site" if cover_url else "none"
            ),
            "status": "found" if cover_url else "missing",
        }
    meta: Dict[str, Any] = {}
    for field in _META_FIELDS:
        if field == "poster":
            meta[field] = poster
            continue
        value = item.get(field)
        if value not in (None, ""):
            meta[field] = value
    return {
        "guid": guid,
        "title": title,
        "release_url": release_url,
        "cover_url": cover_url,
        "category": str(item.get("category") or "XXX")[:80],
        "size_bytes": _as_int(
            item.get("size_bytes") or item.get("file_size") or item.get("size")
        ),
        "published": str(item.get("published") or "").strip()[:80],
        "grabs": _as_grabs(item.get("grabs")),
        "meta": json.dumps(meta, ensure_ascii=False, separators=(",", ":")),
        "created_at": now,
        "updated_at": now,
    }


def _scope_count(conn: Any, scope: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS total FROM ds_browse_items WHERE scope = ?", (scope,)
    ).fetchone()
    return int(row["total"] or 0) if row else 0


def _existing_guids(conn: Any, scope: str, guids: List[str]) -> set[str]:
    found: set[str] = set()
    for start in range(0, len(guids), 400):
        chunk = guids[start:start + 400]
        placeholders = ", ".join("?" for _ in chunk)
        rows = conn.execute(
            "SELECT guid FROM ds_browse_items "
            f"WHERE scope = ? AND guid IN ({placeholders})",
            (scope, *chunk),
        ).fetchall()
        found.update(str(row["guid"]) for row in rows)
    return found


def _trim_scope(conn: Any, scope: str, max_rows: int) -> int:
    """Drop the oldest rows when a scope somehow exceeds its archive window.

    The 40-page cap already keeps a scope at or below its window, so this is a
    safety net for rows written by an older build or a different page size. The
    newest releases by published date survive so the visible pages stay intact.
    """
    limit = max(1, int(max_rows))
    total = _scope_count(conn, scope)
    excess = total - limit
    if excess <= 0:
        return 0
    conn.execute(
        "DELETE FROM ds_browse_items WHERE id IN ("
        "SELECT id FROM ds_browse_items WHERE scope = ? "
        "ORDER BY published ASC, id ASC LIMIT ?)",
        (scope, excess),
    )
    return excess


def _stamp_age_seconds(stamp: Any) -> Optional[float]:
    """Seconds since an ISO timestamp, or None when it cannot be read."""
    text = str(stamp or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return max(0.0, (datetime.now(timezone.utc) - parsed).total_seconds())


def _stamp_age_days(stamp: Any, now: datetime) -> Optional[float]:
    """Return how old an ISO timestamp is in days, or None when unreadable."""
    text = str(stamp or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return max(0.0, (now - parsed).total_seconds() / 86400.0)


def prune_cover_status(
    conn: Optional[Any] = None,
    *,
    max_age_days: int = COVER_STATUS_MAX_AGE_DAYS,
) -> int:
    """Drop negative cover entries older than the retention window."""
    days = max(1, int(max_age_days))
    cutoff = (
        datetime.now(timezone.utc) - timedelta(days=days)
    ).isoformat(timespec="seconds")
    own_conn = conn is None
    if own_conn:
        conn = db.get_connection()
    try:
        cursor = conn.execute(
            "DELETE FROM ds_cover_status WHERE checked_at < ?", (cutoff,)
        )
        removed = max(0, int(cursor.rowcount or 0))
        if own_conn:
            conn.commit()
        return removed
    except Exception:
        return 0
    finally:
        if own_conn:
            conn.close()


def prune_scopes(
    conn: Optional[Any] = None,
    *,
    keep: Any = "",
    max_scopes: int = BROWSE_MAX_SCOPES,
    max_age_days: int = BROWSE_SCOPE_MAX_AGE_DAYS,
) -> Dict[str, int]:
    """Rotate out the least recently synced browse scopes.

    Each keyword, sort order, or page size is its own scope. Instead of raising
    the page cap, old scopes are rotated away: scopes older than
    ``max_age_days`` and any scope past the newest ``max_scopes`` lose both
    their rows and their coverage row. The scope being fetched is never pruned.
    The same sweep drops negative cover entries past their 30-day retention.
    """
    keep_key = str(keep or "").strip()
    own_conn = conn is None
    if own_conn:
        conn = db.get_connection()
    dropped: List[str] = []
    cover_removed = 0
    try:
        rows = conn.execute(
            "SELECT scope, last_sync_at, created_at FROM ds_browse_state "
            "ORDER BY COALESCE(NULLIF(last_sync_at, ''), created_at) DESC, "
            "scope ASC"
        ).fetchall()
        now = datetime.now(timezone.utc)
        kept = 0
        for row in rows:
            key = str(row["scope"] or "")
            if not key or key == keep_key:
                continue
            stamp = row["last_sync_at"] or row["created_at"]
            age = _stamp_age_days(stamp, now)
            too_old = age is not None and age > max(1, int(max_age_days))
            if too_old or kept >= max(1, int(max_scopes)):
                dropped.append(key)
                continue
            kept += 1
        for key in dropped:
            conn.execute("DELETE FROM ds_browse_items WHERE scope = ?", (key,))
            conn.execute("DELETE FROM ds_browse_state WHERE scope = ?", (key,))
        cover_removed = prune_cover_status(conn)
        if own_conn:
            conn.commit()
    finally:
        if own_conn:
            conn.close()
    return {
        "pruned": len(dropped),
        "scopes": dropped,
        "cover_removed": cover_removed,
    }


def _write_state(
    conn: Any,
    scope: str,
    item_count: int,
    *,
    page: Optional[int],
    has_more: Optional[bool],
    synced: bool,
    error: str,
) -> None:
    existing = conn.execute(
        "SELECT * FROM ds_browse_state WHERE scope = ?", (scope,)
    ).fetchone()
    previous = dict(existing) if existing else {}
    pages = max(
        int(previous.get("pages_fetched") or 0),
        max(0, int(page or 0)),
    )
    if has_more is None:
        keep_more = int(previous.get("last_has_more") or 0)
    elif page is not None and int(page) < int(previous.get("pages_fetched") or 0):
        # Re-reading an earlier page says nothing about the deepest page, so a
        # finished feed stays finished instead of claiming more pages exist.
        keep_more = int(previous.get("last_has_more") or 0)
    else:
        keep_more = int(bool(has_more))
    now = _now()
    last_sync = now if synced else previous.get("last_sync_at")
    new_sync = str(previous.get("new_sync_at") or "")
    page_sync = _page_sync_map(previous.get("page_sync"))
    if synced and page is not None:
        page_number = max(1, int(page))
        page_sync[str(page_number)] = now
        if page_number == 1:
            # Only a page-1 check keeps the newest copy fresh; an older scan
            # must not reset the age shown in the tab.
            new_sync = now
        page_sync = {
            key: value
            for key, value in page_sync.items()
            if 1 <= int(key) <= BROWSE_MAX_PAGES
        }
    created = str(previous.get("created_at") or "") or now
    conn.execute(
        _UPSERT_STATE_SQL,
        (
            scope,
            item_count,
            last_sync,
            str(error or "")[:400],
            pages,
            keep_more,
            created,
            new_sync,
            json.dumps(page_sync, separators=(",", ":")) if page_sync else "{}",
        ),
    )


def _page_sync_map(value: Any) -> Dict[str, str]:
    """Load the per-API-page fetch timestamps stored as compact JSON."""
    try:
        loaded = json.loads(str(value or "{}"))
    except (TypeError, ValueError):
        return {}
    if not isinstance(loaded, dict):
        return {}
    return {
        str(page): str(stamp)
        for page, stamp in loaded.items()
        if str(page).isdigit() and str(stamp)
    }


def store_items(
    scope: Any,
    items: Iterable[Dict[str, Any]],
    *,
    page: Optional[int] = None,
    has_more: Optional[bool] = None,
    synced: bool = True,
    error: str = "",
    per_page: int = 50,
) -> Dict[str, Any]:
    """Append/refresh the scope rows and return ``{stored, added, added_ids, scope}``."""
    key = str(scope or "").strip()
    if not key:
        return {"stored": 0, "added": 0, "added_ids": [], "scope": ""}
    now = _now()
    clean: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for item in items or ():
        row = _clean_item(item, now)
        if not row or row["guid"] in seen:
            continue
        seen.add(row["guid"])
        clean.append(row)
    with db.get_connection() as conn:
        existing = _existing_guids(conn, key, [row["guid"] for row in clean])
        added_ids = [row["guid"] for row in clean if row["guid"] not in existing]
        added = len(added_ids)
        if clean:
            conn.executemany(
                _UPSERT_ITEM_SQL,
                [
                    (
                        key,
                        row["guid"],
                        row["title"],
                        row["release_url"],
                        row["cover_url"],
                        row["category"],
                        row["size_bytes"],
                        row["published"],
                        row["grabs"],
                        row["meta"],
                        row["created_at"],
                        row["updated_at"],
                    )
                    for row in clean
                ],
            )
        count = _scope_count(conn, key)
        window = BROWSE_MAX_PAGES * max(1, int(per_page or 50))
        if _trim_scope(conn, key, window):
            count = _scope_count(conn, key)
        _write_state(
            conn,
            key,
            count,
            page=page,
            has_more=has_more,
            synced=synced,
            error=error,
        )
        prune_scopes(conn, keep=key)
    if clean:
        _enqueue_covers(row["cover_url"] for row in clean)
    return {
        "stored": count,
        "added": added,
        "added_ids": added_ids,
        "scope": key,
    }


def _set_error(scope: str, message: str) -> None:
    """Record a fetch failure without dropping the rows already saved."""
    try:
        with db.get_connection() as conn:
            count = _scope_count(conn, scope)
            _write_state(
                conn,
                scope,
                count,
                page=None,
                has_more=None,
                synced=False,
                error=message,
            )
    except Exception:
        pass


def scope_state(scope: Any) -> Dict[str, Any]:
    """Return the saved coverage for one browse scope (empty when unknown)."""
    key = str(scope or "").strip()
    if not key:
        return {}
    try:
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM ds_browse_state WHERE scope = ?", (key,)
            ).fetchone()
            count = _scope_count(conn, key)
    except Exception:
        return {}
    state = dict(row) if row else {}
    state["item_count"] = count
    return state


def _is_stale(stamp: Any, ttl_seconds: int) -> bool:
    text = str(stamp or "").strip()
    if not text:
        return True
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - parsed).total_seconds() > ttl_seconds
    except (TypeError, ValueError, OverflowError):
        return True


def _order_sql(order: Any) -> str:
    key = str(order or "newest").strip().lower()
    if key == "size":
        return "size_bytes DESC, id DESC"
    if key == "grabs":
        return "COALESCE(grabs, -1) DESC, id DESC"
    return "published DESC, id DESC"


def _row_to_item(row: Any) -> Dict[str, Any]:
    meta: Dict[str, Any] = {}
    try:
        loaded = json.loads(row["meta"] or "{}")
        if isinstance(loaded, dict):
            meta = loaded
    except (TypeError, ValueError):
        meta = {}
    guid = str(row["guid"] or "")
    cover = str(row["cover_url"] or "")
    published = str(row["published"] or "")
    size = int(row["size_bytes"] or 0)
    poster = meta.get("poster")
    if not isinstance(poster, dict) or str(poster.get("url") or "") != cover:
        poster = {
            "url": cover,
            "source": (
                "drunkenslug" if "drunkenslug.com" in cover
                else "site" if cover else "none"
            ),
            "status": "found" if cover else "missing",
        }
    return {
        "id": f"drunkenslug:{guid}",
        "title": str(row["title"] or ""),
        "kind": str(meta.get("kind") or "usenet"),
        "source_kind": str(meta.get("source_kind") or "drunkenslug"),
        "media_type": str(meta.get("media_type") or "adult"),
        "content": str(meta.get("content") or "english_adult"),
        "provider": str(meta.get("provider") or "DrunkenSlug"),
        "site": str(meta.get("site") or meta.get("provider") or "DrunkenSlug"),
        "site_id": str(meta.get("site_id") or ""),
        "source": str(meta.get("source") or "DrunkenSlug"),
        "indexer": str(meta.get("indexer") or "drunkenslug"),
        "indexer_label": str(meta.get("indexer_label") or "DrunkenSlug"),
        "nzb_indexer": str(meta.get("nzb_indexer") or "drunkenslug"),
        "nzb_item_id": guid,
        "hash": str(meta.get("hash") or ""),
        "file_size": size,
        "size": size,
        "size_bytes": size,
        "published": published,
        "date": (
            published[:10]
            if re.match(r"^\d{4}-\d{2}-\d{2}", published)
            else ""
        ),
        "category": str(row["category"] or ""),
        "grabs": row["grabs"],
        "release_url": str(row["release_url"] or ""),
        "query": str(meta.get("query") or ""),
        "cover_url": cover,
        "poster_url": cover,
        "poster": poster,
    }


def read_page(scope: Any, *, page: int, per_page: int, order: Any) -> List[Dict[str, Any]]:
    """Read one saved page from SQLite, newest/largest/most-grabbed first."""
    key = str(scope or "").strip()
    if not key:
        return []
    size = max(1, int(per_page or 50))
    current = max(1, int(page or 1))
    offset = (current - 1) * size
    with db.get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM ds_browse_items WHERE scope = ? "
            f"ORDER BY {_order_sql(order)} LIMIT ? OFFSET ?",
            (key, size, offset),
        ).fetchall()
    return [_row_to_item(row) for row in rows]


def page_fetched_at(scope: Any, *, page: int, per_page: int, order: Any) -> str:
    """Return the latest fetch time among the rows shown on one saved page.

    ``page_sync`` tracks API scan pages, but saved pages and API pages drift
    apart when the live feed grows. The rows themselves carry ``updated_at``
    from every upsert, so the newest stamp on the page is the honest answer to
    "when was this page last fetched" for whichever page the tab is viewing.
    """
    key = str(scope or "").strip()
    if not key:
        return ""
    size = max(1, int(per_page or 50))
    current = max(1, int(page or 1))
    offset = (current - 1) * size
    try:
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT MAX(updated_at) AS stamp FROM ("
                "SELECT updated_at FROM ds_browse_items WHERE scope = ? "
                f"ORDER BY {_order_sql(order)} LIMIT ? OFFSET ?)",
                (key, size, offset),
            ).fetchone()
    except Exception:
        return ""
    return str(row["stamp"] or "") if row else ""


def page_of_guid(scope: Any, guid: Any, *, per_page: int, order: Any) -> int:
    """Return the 1-based saved page that holds a release GUID (0 if unknown).

    The saved table is sorted independently from DrunkenSlug's live feed, so a
    new release can push every page down. The tab keeps its place by asking for
    the page of the release that was at the top of the grid instead of trusting
    the page number.
    """
    key = str(scope or "").strip()
    target = str(guid or "").strip()
    if not key or not adult_ds_catalog.is_safe_guid(target):
        return 0
    size = max(1, int(per_page or 50))
    try:
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT id, published, size_bytes, grabs FROM ds_browse_items "
                "WHERE scope = ? AND guid = ?",
                (key, target),
            ).fetchone()
            if row is None:
                return 0
            order_key = str(order or "newest").strip().lower()
            if order_key == "size":
                before = conn.execute(
                    "SELECT COUNT(*) AS total FROM ds_browse_items "
                    "WHERE scope = ? AND "
                    "(size_bytes > ? OR (size_bytes = ? AND id > ?))",
                    (key, row["size_bytes"], row["size_bytes"], row["id"]),
                ).fetchone()
            elif order_key == "grabs":
                grabs = int(row["grabs"]) if row["grabs"] is not None else -1
                before = conn.execute(
                    "SELECT COUNT(*) AS total FROM ds_browse_items "
                    "WHERE scope = ? AND "
                    "(COALESCE(grabs, -1) > ? OR "
                    "(COALESCE(grabs, -1) = ? AND id > ?))",
                    (key, grabs, grabs, row["id"]),
                ).fetchone()
            else:
                before = conn.execute(
                    "SELECT COUNT(*) AS total FROM ds_browse_items "
                    "WHERE scope = ? AND "
                    "(published > ? OR (published = ? AND id > ?))",
                    (key, row["published"], row["published"], row["id"]),
                ).fetchone()
    except Exception:
        return 0
    return int(before["total"] or 0) // size + 1


def browse_feed(
    scope: Any,
    *,
    page: int,
    per_page: int,
    order: Any,
    fetch: Callable[[int], List[Dict[str, Any]]],
    ttl_seconds: int = BROWSE_TTL_SECONDS,
    refresh: bool = False,
    older: bool = False,
    anchor: Any = "",
) -> Dict[str, Any]:
    """Serve one saved page; only an empty feed or a fetch button calls the API.

    ``fetch(page_number)`` must return the DrunkenSlug rows for that API page.
    Previous/Next read SQLite only, so pagination stops at the last saved page
    and never spends an API call. ``refresh`` (Fetch new releases) fetches API
    page 1; ``older`` (Fetch older) sweeps the next API page by number, so new
    releases that push older rows down only create harmless duplicates instead
    of leaving gaps. ``anchor`` is the GUID that was at the top of the grid;
    ``anchor_page`` reports which saved page holds it after the fetch, letting
    the tab keep its place while the live feed grows. A network failure keeps
    the previous rows and reports ``stale`` instead of emptying the surface;
    ``expired`` marks the page-1 copy older than ``ttl_seconds``.
    """
    key = str(scope or "").strip()
    size = max(1, int(per_page or 50))
    current = max(1, int(page or 1))
    state = scope_state(key)
    covered = int(state.get("pages_fetched") or 0)
    saved_total = int(state.get("item_count") or 0)
    scope_has_more = bool(state.get("last_has_more"))
    target_page = 0
    if saved_total == 0:
        target_page = 1
    elif older:
        if covered < 1:
            target_page = 1
        elif scope_has_more and covered < BROWSE_MAX_PAGES:
            # The depth stop is deliberate: 40 saved pages is the archive
            # window. Rotation happens at scope level (prune_scopes) instead of
            # scanning deeper and dropping rows the user is about to read.
            target_page = covered + 1
    elif refresh:
        target_page = 1

    fetched_pages: List[int] = []
    fetched_page = 0
    added = 0
    added_ids: List[str] = []
    last_error = ""
    if target_page:
        try:
            rows = fetch(target_page) or []
        except Exception as exc:
            last_error = str(exc)[:400]
            _set_error(key, last_error)
        else:
            full = len(rows) >= size
            stored = store_items(
                key,
                rows,
                page=target_page,
                has_more=full,
                synced=True,
                error="",
                per_page=size,
            )
            added = int(stored.get("added") or 0)
            added_ids = list(stored.get("added_ids") or [])
            fetched_pages.append(target_page)
            fetched_page = target_page

    items = read_page(key, page=current, per_page=size, order=order)
    if not items and last_error:
        raise RuntimeError(last_error)
    if items:
        items = attach_cover_plans(key, items)
        # Fill the negative cache for rows whose cover was never checked, off
        # the request's critical path: the worker only queues URLs.
        backfill_scope_covers(key)
    state = scope_state(key)
    total = int(state.get("item_count") or 0)
    covered = max(covered, int(state.get("pages_fetched") or 0))
    scope_has_more = bool(state.get("last_has_more"))
    end = (current - 1) * size + len(items)
    if not items:
        has_more = False
    elif total > end:
        has_more = True
    elif current >= covered:
        has_more = scope_has_more
    else:
        has_more = False
    # Page 1 is the freshness stamp; older scans get their own per-page stamp.
    new_stamp = str(state.get("new_sync_at") or state.get("last_sync_at") or "")
    sync_map = _page_sync_map(state.get("page_sync"))
    last_scan_at = sync_map.get(str(covered), "") if covered > 1 else ""
    next_page = (
        covered + 1
        if total > 0 and scope_has_more and covered < BROWSE_MAX_PAGES
        else 0
    )
    return {
        "items": items,
        "has_more": has_more,
        "total": total,
        "covered_pages": covered,
        "fetched_pages": len(fetched_pages),
        "fetched_page": fetched_page,
        "added": added,
        "scope_has_more": scope_has_more,
        "next_page": next_page,
        "last_fetched": new_stamp,
        "last_scan_at": last_scan_at,
        "page_fetched_at": (
            page_fetched_at(key, page=current, per_page=size, order=order)
            if items
            else ""
        ),
        "added_ids": added_ids,
        "anchor_page": (
            page_of_guid(key, anchor, per_page=size, order=order) if anchor else 0
        ),
        "expired": _is_stale(new_stamp, ttl_seconds),
        "from_cache": len(fetched_pages) == 0,
        "stale": bool(last_error),
        "error": last_error if items else "",
    }


def item_by_guid(guid: Any) -> Optional[Dict[str, Any]]:
    """Rebuild one saved Browse card by its opaque release hash."""
    key = str(guid or "").strip()
    if not adult_ds_catalog.is_safe_guid(key):
        return None
    try:
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM ds_browse_items WHERE guid = ? "
                "ORDER BY updated_at DESC, id DESC LIMIT 1",
                (key,),
            ).fetchone()
    except Exception:
        return None
    if not row:
        return None
    item = _row_to_item(row)
    attach_cover_plans(str(row["scope"] or ""), [item], detail=True)
    return item


def clear_cache() -> None:
    """Delete the saved Browse rows (tests and explicit cache resets)."""
    try:
        with db.get_connection() as conn:
            conn.execute("DELETE FROM ds_browse_items")
            conn.execute("DELETE FROM ds_browse_state")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Public DrunkenSlug cover cache


def cover_warm_enabled() -> bool:
    """Cover warming is on in production and off in the offline test suite."""
    value = os.environ.get("TBH_DS_COVER_WARM")
    if value is None:
        # Even when a runner imports modules outside the tests package bootstrap
        # (so the env default is missing), pytest must never fetch a real cover.
        return "PYTEST_CURRENT_TEST" not in os.environ
    return value.strip().lower() not in {"0", "false", "no", "off"}


def _is_drunkenslug_cover(url: Any) -> bool:
    text = str(url or "").strip()
    if not text.startswith("https://"):
        return False
    try:
        host = (urlparse(text).hostname or "").lower()
    except ValueError:
        return False
    return host == "drunkenslug.com" or host.endswith(".drunkenslug.com")


def _cover_cache_dir() -> str:
    return os.path.join(db.CACHE_DIR, "discover_posters")


def _cover_hash(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]


def _cached_cover_path(url: str) -> str:
    """Existing proxy-cache file for ``url``, or "" when it is not cached."""
    if not _is_drunkenslug_cover(url):
        return ""
    cache_dir = _cover_cache_dir()
    digest = _cover_hash(url)
    for ext in (".jpg", ".webp", ".png"):
        path = os.path.join(cache_dir, f"{digest}{ext}")
        try:
            if os.path.isfile(path) and os.path.getsize(path) > 256:
                return path
        except OSError:
            continue
    return ""


def _prune_cover_cache(cache_dir: str) -> None:
    """Keep the shared poster cache bounded; newest files win."""
    global _COVER_LAST_PRUNE
    now = time.time()
    with _COVER_LOCK:
        if now - _COVER_LAST_PRUNE < COVER_CACHE_PRUNE_INTERVAL:
            return
        _COVER_LAST_PRUNE = now
    try:
        entries = [
            (entry.stat().st_mtime, entry.path)
            for entry in os.scandir(cache_dir)
            if entry.is_file()
        ]
    except OSError:
        return
    if len(entries) <= COVER_CACHE_MAX_FILES:
        return
    entries.sort()
    for _mtime, path in entries[: len(entries) - COVER_CACHE_TARGET_FILES]:
        try:
            os.remove(path)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Cover status cache and re-upload matching
#
# DrunkenSlug only generates the public thumbnail for one upload of a title:
# a scene-style dotted name (``FNS.288.1080p``) gets a sample while the plain
# code name (``FNS-288``) answers 404 with a placeholder JPEG. Two rules keep
# those uploads separate rows (never merged) while letting the detail sheet
# borrow the working artwork of its sibling upload.

_JAV_CODE_RE = re.compile(r"^([A-Za-z]{2,10})[-._ ]?(\d{2,5})(?![0-9])")
_FC2_CODE_RE = re.compile(
    r"^FC2[-._ ]?PPV[-._ ]?(\d{5,8})(?![0-9])", re.IGNORECASE
)
_COVER_GUID_RE = re.compile(r"/covers/sample/([A-Za-z0-9]+)_thumb\.jpg$", re.IGNORECASE)
# ``Site.26.12.22.Scene`` puts a release date right after the site name; the
# two-digit year must not be mistaken for a production code.
_DATE_TAIL_RE = re.compile(r"^[.\-_ ]\d{1,2}[.\-_ ]\d{1,2}(?![0-9])")
_RESOLUTION_TOKEN_RE = re.compile(r"^\d{3,4}p$")
_RESOLUTION_NUMBERS = {
    "144", "240", "360", "480", "540", "576", "720", "1080", "1440", "2160", "4320",
}
_NON_CODE_PREFIXES = {
    "the", "this", "that", "my", "our", "your", "his", "her", "new", "full",
    "hd", "uhd", "fhd", "vol", "part", "ep", "episode", "season", "sample",
    "movie", "film", "video", "scene", "xxx", "uncensored", "censored",
}
_TITLE_NOISE = {
    "1080p", "720p", "2160p", "480p", "540p", "576p", "1440p", "4k", "8k",
    "x264", "x265", "h264", "h265", "hevc", "avc", "aac", "web", "webrip",
    "webdl", "hdtv", "bluray", "bdrip", "mp4", "mkv", "avi", "xxx",
    "uncensored", "censored", "leak", "leaked",
}


def _is_year_token(token: str) -> bool:
    return len(token) == 4 and token.isdigit() and token[:2] in {"19", "20"}


def upload_code(title: Any) -> str:
    """Return the canonical production code at the start of a release name.

    FC2 uploads keep their ``FC2-PPV-<id>`` identity; every other scene code is
    reduced to ``PREFIX-NUMBER``. Resolution numbers (``1080``) and years
    (``2024``) are rejected so ordinary titles cannot pose as a code.
    """
    text = " ".join(str(title or "").split())
    if not text:
        return ""
    fc2 = _FC2_CODE_RE.match(text)
    if fc2:
        return f"FC2-PPV-{fc2.group(1)}"
    match = _JAV_CODE_RE.match(text)
    if not match:
        return ""
    prefix, number = match.group(1), match.group(2)
    if prefix.lower() in _NON_CODE_PREFIXES:
        return ""
    if number in _RESOLUTION_NUMBERS or _is_year_token(number):
        return ""
    if _DATE_TAIL_RE.match(text[match.end():]):
        return ""
    return f"{prefix.upper()}-{number}"


def upload_title_key(title: Any) -> str:
    """Every meaningful title token, or "" when the title is too short.

    The full token sequence is the strict form: resolution, container, studio
    date and part markers drop out, so two encodes of one scene pair up while
    unrelated uploads from the same poster (``ABMEA JHO A TTP All Natural
    MILF`` versus ``... Real Amateur Homemade 8``) never share a key. Four
    tokens remain the floor because shorter titles collide too easily.
    """
    text = re.sub(r"[^a-z0-9]+", " ", str(title or "").lower())
    tokens = [
        token
        for token in text.split()
        if token
        and token not in _TITLE_NOISE
        and not token.isdigit()
        and not _RESOLUTION_TOKEN_RE.match(token)
    ]
    return " ".join(tokens) if len(tokens) >= 4 else ""


def upload_identity(title: Any) -> Tuple[str, str]:
    """Return ``(code, title_key)`` used to pair re-uploads of one release."""
    return upload_code(title), upload_title_key(title)


def is_upload_sibling(left: Tuple[str, str], right: Tuple[str, str]) -> bool:
    """True when two rows are re-uploads of the same release.

    A production code is authoritative: two different codes never pair even if
    their scene text overlaps. Title pairing only applies when a code is
    missing and both titles reach the four-token floor.
    """
    code_left, title_left = left
    code_right, title_right = right
    if code_left and code_right:
        return code_left == code_right
    if title_left and title_right:
        return title_left == title_right
    return False


def _cover_guid_from_url(url: Any) -> str:
    """Release GUID embedded in a public DrunkenSlug cover URL, or ""."""
    text = str(url or "").strip()
    if not _is_drunkenslug_cover(text):
        return ""
    try:
        path = urlparse(text).path or ""
    except ValueError:
        return ""
    match = _COVER_GUID_RE.search(path)
    if not match:
        return ""
    return match.group(1) if adult_ds_catalog.is_safe_guid(match.group(1)) else ""


def cover_missing(guid: Any) -> bool:
    """True when DrunkenSlug recently answered 404 for this release cover."""
    key = str(guid or "").strip()
    if not key or not adult_ds_catalog.is_safe_guid(key):
        return False
    try:
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT checked_at FROM ds_cover_status "
                "WHERE guid = ? AND status = 'missing'",
                (key,),
            ).fetchone()
            if not row:
                return False
            age = _stamp_age_seconds(row["checked_at"])
            if age is None or age > COVER_MISSING_TTL_SECONDS:
                conn.execute("DELETE FROM ds_cover_status WHERE guid = ?", (key,))
                return False
            return True
    except Exception:
        return False


def _cover_missing_tries(guid: Any) -> int:
    """Fresh 404 count for one release, or 0 when no fresh entry exists.

    Manual sweeps and single retries forget the old answer so the TTL cannot
    block a fresh request. They pass this value back through ``_cache_cover``
    so a second 404 still counts as repeated and the sweep can rank it below
    a cover that was only checked once.
    """
    key = str(guid or "").strip()
    if not key or not adult_ds_catalog.is_safe_guid(key):
        return 0
    try:
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT checked_at, tries FROM ds_cover_status "
                "WHERE guid = ? AND status = 'missing'",
                (key,),
            ).fetchone()
    except Exception:
        return 0
    if not row:
        return 0
    age = _stamp_age_seconds(row["checked_at"])
    if age is None or age > COVER_MISSING_TTL_SECONDS:
        return 0
    return max(0, int(row["tries"] or 0))


def mark_cover_missing(guid: Any, *, previous_tries: int = 0) -> None:
    """Remember a 404 for one release cover until the weekly TTL expires."""
    key = str(guid or "").strip()
    if not key or not adult_ds_catalog.is_safe_guid(key):
        return
    try:
        carried = max(0, int(previous_tries))
    except (TypeError, ValueError):
        carried = 0
    try:
        with db.get_connection() as conn:
            conn.execute(
                "INSERT INTO ds_cover_status (guid, status, checked_at, tries) "
                "VALUES (?, 'missing', ?, ?) "
                "ON CONFLICT(guid) DO UPDATE SET "
                "status = 'missing', checked_at = excluded.checked_at, "
                "tries = ds_cover_status.tries + 1",
                (key, _now(), max(1, carried + 1)),
            )
    except Exception:
        pass


def clear_cover_missing(guid: Any) -> None:
    """Forget a negative cover entry after a successful fetch."""
    key = str(guid or "").strip()
    if not key or not adult_ds_catalog.is_safe_guid(key):
        return
    try:
        with db.get_connection() as conn:
            conn.execute("DELETE FROM ds_cover_status WHERE guid = ?", (key,))
    except Exception:
        pass


def mark_cover_missing_for_url(url: Any) -> None:
    guid = _cover_guid_from_url(url)
    if guid:
        mark_cover_missing(guid)


def clear_cover_missing_for_url(url: Any) -> None:
    guid = _cover_guid_from_url(url)
    if guid:
        clear_cover_missing(guid)


def _missing_cover_guids(
    conn: Any, guids: List[str], *, prune_expired: bool = True
) -> set[str]:
    keys = [
        key for key in {str(value or "").strip() for value in guids}
        if key and adult_ds_catalog.is_safe_guid(key)
    ]
    if not keys:
        return set()
    found: set[str] = set()
    expired: List[str] = []
    for start in range(0, len(keys), 400):
        chunk = keys[start:start + 400]
        placeholders = ", ".join("?" for _ in chunk)
        rows = conn.execute(
            "SELECT guid, checked_at FROM ds_cover_status "
            f"WHERE status = 'missing' AND guid IN ({placeholders})",
            tuple(chunk),
        ).fetchall()
        for row in rows:
            age = _stamp_age_seconds(row["checked_at"])
            if age is not None and age <= COVER_MISSING_TTL_SECONDS:
                found.add(str(row["guid"]))
            else:
                expired.append(str(row["guid"]))
    if prune_expired:
        for guid in expired:
            conn.execute("DELETE FROM ds_cover_status WHERE guid = ?", (guid,))
    return found


def cover_status_counts(conn: Optional[Any] = None) -> Dict[str, int]:
    """Saved-row cover counts for the Settings cover health panel.

    ``cached`` counts distinct DrunkenSlug covers the proxy cache already holds.
    ``missing`` counts saved covers that have no cache file yet, split into
    ``unchecked`` (no fresh 404 record) and ``not_found`` (DrunkenSlug answered
    404 within the weekly TTL). ``rows`` is the total distinct covers across
    saved Browse scopes.
    """
    own_conn = conn is None
    if own_conn:
        conn = db.get_connection()
    counts = {
        "rows": 0,
        "cached": 0,
        "missing": 0,
        "unchecked": 0,
        "not_found": 0,
    }
    try:
        rows = conn.execute(
            "SELECT DISTINCT guid, cover_url FROM ds_browse_items "
            "WHERE cover_url <> ''"
        ).fetchall()
        guid_by_url: Dict[str, str] = {}
        for row in rows:
            guid = str(row["guid"] or "").strip()
            url = str(row["cover_url"] or "").strip()
            if guid and url:
                guid_by_url.setdefault(url, guid)
        urls = set(guid_by_url)
        counts["rows"] = len(urls)
        cached_hashes: set[str] = set()
        try:
            with os.scandir(_cover_cache_dir()) as entries:
                for entry in entries:
                    name = str(entry.name or "")
                    stem, dot, ext = name.rpartition(".")
                    if not dot or ext.lower() not in {"jpg", "webp", "png"}:
                        continue
                    if len(stem) != 24:
                        continue
                    try:
                        if entry.is_file() and entry.stat().st_size > 256:
                            cached_hashes.add(stem)
                    except OSError:
                        continue
        except OSError:
            cached_hashes = set()
        counts["cached"] = sum(
            1 for url in urls
            if _is_drunkenslug_cover(url) and _cover_hash(url) in cached_hashes
        )
        missing_urls = {
            url for url in urls
            if not (_is_drunkenslug_cover(url) and _cover_hash(url) in cached_hashes)
        }
        counts["missing"] = len(missing_urls)
        # A read-only health check must not delete expired 404 rows; pruning
        # stays in the worker path. An expired record simply counts as unchecked.
        known_404 = _missing_cover_guids(
            conn, list(guid_by_url.values()), prune_expired=False
        )
        counts["not_found"] = sum(
            1 for url in missing_urls
            if guid_by_url.get(url) in known_404
        )
        counts["unchecked"] = max(0, counts["missing"] - counts["not_found"])
    except Exception:
        pass
    finally:
        if own_conn:
            conn.close()
    return counts


def cover_health_snapshot() -> Dict[str, Any]:
    """Settings cover health: saved-row counts plus the manual sweep state."""
    counts: Dict[str, Any] = dict(cover_status_counts())
    counts["batch_size"] = COVER_SWEEP_BATCH_SIZE
    counts["sweep"] = cover_sweep_state()
    return counts


def _poster_for_cover(url: str) -> Dict[str, Any]:
    return {
        "url": url,
        "source": (
            "drunkenslug" if "drunkenslug.com" in url
            else "site" if url else "none"
        ),
        "status": "found" if url else "missing",
    }


def _sibling_detail_row(
    candidate: Dict[str, Any],
    cover_cached: Callable[[str, Any], bool],
    cover_absent: Callable[[str], bool],
) -> Dict[str, Any]:
    """One clickable alternate upload with a cover-state marker.

    ``cover_status`` is ``cached`` when its public sample is already in the
    proxy cache, ``missing`` when DrunkenSlug answered 404 recently, and
    ``unknown`` when the worker has not checked it yet.
    """
    guid = str(candidate["guid"])
    cover_url = str(candidate.get("cover_url") or "")
    cached = bool(cover_url) and cover_cached(guid, cover_url)
    state = "cached" if cached else ("missing" if cover_absent(guid) else "unknown")
    poster = _poster_for_cover(cover_url)
    if state == "missing":
        poster["status"] = "missing"
    return {
        "id": f"drunkenslug:{guid}",
        "nzb_item_id": guid,
        "title": str(candidate["title"] or ""),
        "size_bytes": int(candidate["size_bytes"] or 0),
        "file_size": int(candidate["size_bytes"] or 0),
        "published": str(candidate["published"] or ""),
        "grabs": candidate["grabs"],
        "category": str(candidate.get("category") or ""),
        "release_url": adult_ds_catalog.release_url_for_guid(guid),
        "cover_url": cover_url,
        "poster_url": cover_url,
        "cover_status": state,
        "poster_missing": state == "missing",
        "poster": poster,
    }


def attach_cover_plans(
    scope: Any,
    items: List[Dict[str, Any]],
    *,
    detail: bool = False,
) -> List[Dict[str, Any]]:
    """Attach sibling-upload data and the cached fallback cover to items.

    The saved rows keep both uploads separate. For each item this looks up
    other rows in the same scope that are re-uploads of the same release and
    whose DrunkenSlug cover is already in the proxy cache. ``fallback_cover_url``
    is offered only when the item's own cover is not cached (or is known 404),
    so a working cover is never replaced. In detail mode the effective
    ``poster`` switches to the sibling artwork and carries the
    ``drunkenslug-sibling`` source; ``upload_siblings`` lists the alternatives
    with each sibling's cover state so the sheet can show which one has cover.
    """
    key = str(scope or "").strip()
    if not key or not items:
        return items
    try:
        with db.get_connection() as conn:
            rows = [
                dict(row)
                for row in conn.execute(
                    "SELECT guid, title, size_bytes, published, grabs, cover_url, category "
                    "FROM ds_browse_items WHERE scope = ?",
                    (key,),
                ).fetchall()
            ]
            missing = _missing_cover_guids(
                conn, [str(item.get("nzb_item_id") or "") for item in items]
            )
    except Exception:
        return items
    by_guid = {str(row["guid"]): row for row in rows}
    identities: Dict[str, Tuple[str, str]] = {}
    verified: Dict[str, bool] = {}
    sibling_missing: Dict[str, bool] = {}

    def identity_for(guid: str, title: Any) -> Tuple[str, str]:
        if guid not in identities:
            identities[guid] = upload_identity(title)
        return identities[guid]

    def cover_cached(guid: str, url: Any) -> bool:
        if guid not in verified:
            try:
                verified[guid] = bool(_cached_cover_path(str(url or "")))
            except Exception:
                verified[guid] = False
        return verified[guid]

    def sibling_cover_absent(guid: str) -> bool:
        # ``missing`` only covers the items asked for, so a sibling outside the
        # current page pays one indexed lookup the first time it is shown.
        if guid not in sibling_missing:
            sibling_missing[guid] = guid in missing or cover_missing(guid)
        return sibling_missing[guid]

    for item in items:
        guid = str(item.get("nzb_item_id") or "").strip()
        row = by_guid.get(guid) or {}
        title = item.get("title") or row.get("title") or ""
        target = identity_for(guid, title)
        matches = [
            candidate
            for candidate in rows
            if str(candidate["guid"]) != guid
            and is_upload_sibling(
                target, identity_for(str(candidate["guid"]), candidate["title"])
            )
        ]
        matches.sort(
            key=lambda candidate: (
                candidate["grabs"] if candidate["grabs"] is not None else -1,
                str(candidate["published"] or ""),
                str(candidate["guid"]),
            ),
            reverse=True,
        )
        main_url = str(item.get("cover_url") or row.get("cover_url") or "")
        main_cached = cover_cached(guid, main_url) if main_url else False
        main_missing = (not main_cached) and (guid in missing)
        fallback = ""
        if not main_cached:
            for candidate in matches:
                candidate_url = str(candidate.get("cover_url") or "")
                if candidate_url and cover_cached(
                    str(candidate["guid"]), candidate_url
                ):
                    fallback = candidate_url
                    break
        item["poster_missing"] = bool(main_missing)
        item["upload_sibling_count"] = len(matches)
        if fallback:
            item["fallback_cover_url"] = fallback
        else:
            item.pop("fallback_cover_url", None)
        poster = item.get("poster")
        if not isinstance(poster, dict):
            poster = _poster_for_cover(main_url)
        else:
            poster = dict(poster)
        if main_missing:
            poster["status"] = "missing"
        if detail:
            item["upload_siblings"] = [
                _sibling_detail_row(candidate, cover_cached, sibling_cover_absent)
                for candidate in matches[:UPLOAD_SIBLING_LIMIT]
            ]
            if main_missing and fallback:
                poster = {
                    "url": fallback,
                    "source": "drunkenslug-sibling",
                    "status": "found",
                }
        item["poster"] = poster
    return items


def detail_cover_plan(item: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Return a detail copy of ``item`` with cover fallback and siblings."""
    if not isinstance(item, dict):
        return item
    guid = str(item.get("nzb_item_id") or "").strip()
    if not guid or not adult_ds_catalog.is_safe_guid(guid):
        return item
    try:
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT scope FROM ds_browse_items WHERE guid = ? "
                "ORDER BY updated_at DESC, id DESC LIMIT 1",
                (guid,),
            ).fetchone()
    except Exception:
        row = None
    if not row:
        return item
    copy = dict(item)
    attach_cover_plans(str(row["scope"] or ""), [copy], detail=True)
    return copy


def _cache_cover(url: Any, *, previous_tries: int = 0) -> str:
    """Fetch one public DrunkenSlug cover without an API key; return its path.

    ``previous_tries`` only carries the cleared 404 count from a manual retry
    so a repeated 404 keeps its priority history.
    """
    text = str(url or "").strip()
    if not _is_drunkenslug_cover(text):
        return ""
    guid = _cover_guid_from_url(text)
    if guid and cover_missing(guid):
        # A recent 404 is final until the weekly TTL expires; retrying it on
        # every page would waste a request for a placeholder that cannot render.
        return ""
    cached = _cached_cover_path(text)
    if cached:
        return cached
    cache_dir = _cover_cache_dir()
    try:
        os.makedirs(cache_dir, exist_ok=True)
    except OSError:
        return ""
    response = None
    try:
        response = _COVER_HTTP.get(
            text,
            timeout=COVER_TIMEOUT,
            stream=True,
            allow_redirects=False,
        )
        if response.status_code != 200:
            if response.status_code == 404 and guid:
                mark_cover_missing(guid, previous_tries=previous_tries)
            return ""
        content_type = (response.headers.get("Content-Type") or "image/jpeg").lower()
        if "image" not in content_type and "octet-stream" not in content_type:
            return ""
        ext = ".webp" if "webp" in content_type else (
            ".png" if "png" in content_type else ".jpg"
        )
        chunks: List[bytes] = []
        total = 0
        for chunk in response.iter_content(65536):
            if not chunk:
                continue
            total += len(chunk)
            if total > COVER_MAX_BYTES:
                return ""
            chunks.append(chunk)
        data = b"".join(chunks)
        if len(data) < 256:
            return ""
        path = os.path.join(cache_dir, f"{_cover_hash(text)}{ext}")
        temp_path = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(temp_path, "wb") as handle:
            handle.write(data)
        os.replace(temp_path, path)
        if guid:
            clear_cover_missing(guid)
        _prune_cover_cache(cache_dir)
        return path
    except (requests.RequestException, OSError, ValueError):
        return ""
    finally:
        if response is not None:
            try:
                response.close()
            except Exception:
                pass


def retry_cover(guid: Any) -> Dict[str, Any]:
    """Forget one negative cover entry and fetch that release cover again.

    The detail sheet calls this while its missing-thumbnail note is visible.
    The URL is rebuilt from the saved GUID, so the browser never chooses what
    the server fetches. A working sample clears the negative entry and lands
    in the shared proxy cache; a second 404 records a fresh weekly entry.
    """
    key = str(guid or "").strip()
    if not key or not adult_ds_catalog.is_safe_guid(key):
        return {"ok": False, "error": "Unknown DrunkenSlug release."}
    previous_tries = _cover_missing_tries(key)
    clear_cover_missing(key)
    url = adult_ds_catalog.cover_url_for_guid(key)
    cached = bool(url) and bool(
        _cache_cover(url, previous_tries=previous_tries)
    )
    result: Dict[str, Any] = {
        "ok": True,
        "guid": key,
        "cached": cached,
        "poster_missing": bool(not cached and cover_missing(key)),
    }
    item = item_by_guid(key)
    if item:
        result["item"] = item
    return result


def cover_sweep_state() -> Dict[str, Any]:
    """Snapshot of the manual cover sweep; counts only, never URLs or paths."""
    with _COVER_SWEEP_LOCK:
        return dict(_COVER_SWEEP)


def _saved_uncached_covers() -> List[Tuple[str, str]]:
    """Saved rows whose public cover has no cache file yet, priority first.

    Rows are ordered by how many fresh 404 answers they already have: covers
    never checked come first, then covers that answered 404 once, and covers
    with more 404 answers later. Equal priority keeps the newest-first order,
    so a batch click does not start with the same repeated 404 rows forever.
    """
    try:
        with db.get_connection() as conn:
            rows = conn.execute(
                "SELECT guid, cover_url FROM ds_browse_items "
                "WHERE cover_url <> '' "
                "ORDER BY published DESC, id DESC"
            ).fetchall()
            status_rows = conn.execute(
                "SELECT guid, checked_at, tries FROM ds_cover_status "
                "WHERE status = 'missing'"
            ).fetchall()
    except Exception:
        return []
    # 0 means never checked (or the old 404 expired); a fresh 404 contributes
    # its count, so more repeated misses rank further down the sweep.
    priority: Dict[str, int] = {}
    for status in status_rows:
        key = str(status["guid"] or "").strip()
        if not key or not adult_ds_catalog.is_safe_guid(key):
            continue
        age = _stamp_age_seconds(status["checked_at"])
        if age is None or age > COVER_MISSING_TTL_SECONDS:
            continue
        priority[key] = max(1, int(status["tries"] or 0))
    seen: set[str] = set()
    result: List[Tuple[str, str]] = []
    for row in rows:
        guid = str(row["guid"] or "").strip()
        url = str(row["cover_url"] or "").strip()
        if not guid or not adult_ds_catalog.is_safe_guid(guid):
            continue
        if not url or url in seen or not _is_drunkenslug_cover(url):
            continue
        if _cached_cover_path(url):
            continue
        seen.add(url)
        result.append((guid, url))
    result.sort(key=lambda pair: priority.get(pair[0], 0))
    return result


def _run_cover_sweep(rows: List[Tuple[str, str]]) -> None:
    """Retry one list of saved covers sequentially, pacing every request."""
    consecutive_failures = 0
    error = ""
    try:
        for index, (guid, url) in enumerate(rows):
            # Stopping is cooperative: the caller asks after the in-flight
            # request, so no worker thread is ever killed mid-fetch.
            if _COVER_SWEEP_STOP.is_set():
                error = "The cover sweep was stopped."
                break
            if not cover_warm_enabled():
                error = "Cover warming is off in this run."
                break
            # A manual sweep overrides the weekly 404 cache, so forget the old
            # answer just before the fresh request. The previous count travels
            # into the fresh 404 so repeated misses keep their low priority.
            previous_tries = _cover_missing_tries(guid)
            clear_cover_missing(guid)
            path = _cache_cover(url, previous_tries=previous_tries)
            cached = bool(path)
            missing = bool(not cached and cover_missing(guid))
            with _COVER_SWEEP_LOCK:
                _COVER_SWEEP["done"] = int(_COVER_SWEEP["done"]) + 1
                counter = "cached" if cached else ("missing" if missing else "failed")
                _COVER_SWEEP[counter] = int(_COVER_SWEEP[counter]) + 1
            if cached or missing:
                consecutive_failures = 0
            else:
                consecutive_failures += 1
                if consecutive_failures >= max(1, int(COVER_SWEEP_MAX_FAILURES)):
                    error = "DrunkenSlug stopped answering; the cover sweep paused."
                    break
            if index + 1 < len(rows):
                delay = max(0.0, float(COVER_SWEEP_DELAY_SECONDS))
                if delay and _COVER_SWEEP_STOP.wait(delay):
                    error = "The cover sweep was stopped."
                    break
    except Exception:
        error = "The cover sweep stopped before finishing."
    finally:
        with _COVER_SWEEP_LOCK:
            _COVER_SWEEP["running"] = False
            _COVER_SWEEP["stop_requested"] = False
            _COVER_SWEEP["finished_at"] = _now()
            _COVER_SWEEP["error"] = error


def start_cover_sweep(limit: Optional[int] = None) -> Dict[str, Any]:
    """Start, or report, the paced retry of uncached saved covers.

    Without ``limit`` every saved uncached cover is queued. With ``limit``
    only the first covers in priority order are queued, so a batch click
    retries unchecked covers before covers that already answered 404. Only
    one sweep runs at a time; a second request joins the running one instead
    of starting a parallel fetch loop. The caller gets counts only, and the
    Settings panel polls the additive cover health payload for progress, so
    no URL leaves the server.
    """
    global _COVER_SWEEP_THREAD
    if not cover_warm_enabled():
        return {"ok": False, "error": "Cover warming is off in this run."}
    all_rows = _saved_uncached_covers()
    batch_size = 0
    if limit is not None:
        try:
            requested = int(limit)
        except (TypeError, ValueError):
            requested = 0
        batch_size = max(1, min(requested, int(COVER_SWEEP_BATCH_MAX)))
        rows = all_rows[:batch_size]
    else:
        rows = all_rows
    thread: Optional[threading.Thread] = None
    with _COVER_SWEEP_LOCK:
        if _COVER_SWEEP["running"]:
            return {
                "ok": True,
                "started": False,
                "total": int(_COVER_SWEEP["total"]),
                "sweep": dict(_COVER_SWEEP),
            }
        _COVER_SWEEP_STOP.clear()
        _COVER_SWEEP.update(
            {
                "running": bool(rows),
                "stop_requested": False,
                "total": len(rows),
                "done": 0,
                "cached": 0,
                "missing": 0,
                "failed": 0,
                "batch": len(rows) if limit is not None else 0,
                "remaining": max(0, len(all_rows) - len(rows)),
                "started_at": _now() if rows else "",
                "finished_at": "" if rows else _now(),
                "error": "",
            }
        )
        if rows:
            thread = threading.Thread(
                target=_run_cover_sweep,
                args=(rows,),
                name="tbh-ds-cover-sweep",
                daemon=True,
            )
            _COVER_SWEEP_THREAD = thread
        state = dict(_COVER_SWEEP)
    if thread is not None:
        thread.start()
    return {
        "ok": True,
        "started": thread is not None,
        "total": len(rows),
        "sweep": state,
    }


def stop_cover_sweep() -> Dict[str, Any]:
    """Ask the running manual cover sweep to stop after the current request.

    The flag is cooperative: the worker checks it before the next cover and
    while waiting out the pace delay, so an in-flight HTTP request finishes
    cleanly and no thread or database connection is abandoned.
    """
    with _COVER_SWEEP_LOCK:
        running = bool(_COVER_SWEEP["running"])
        if running:
            _COVER_SWEEP["stop_requested"] = True
            _COVER_SWEEP_STOP.set()
        state = dict(_COVER_SWEEP)
    return {"ok": True, "stopped": running, "sweep": state}


def _cover_worker() -> None:
    while True:
        url = _COVER_QUEUE.get()
        try:
            _cache_cover(url)
        except Exception:
            pass
        finally:
            with _COVER_LOCK:
                _COVER_PENDING.discard(url)
            _COVER_QUEUE.task_done()


def _start_cover_worker() -> None:
    global _COVER_THREAD
    with _COVER_LOCK:
        if _COVER_THREAD is not None and _COVER_THREAD.is_alive():
            return
        thread = threading.Thread(
            target=_cover_worker, name="tbh-ds-cover-cache", daemon=True
        )
        thread.start()
        _COVER_THREAD = thread


def _enqueue_covers(urls: Iterable[Any], *, assume_checked: bool = False) -> None:
    """Queue public covers that the poster proxy has not cached yet.

    ``assume_checked`` is for a caller that already filtered cached and
    negative entries (the scope backfill), so it only pays the URL guard.
    """
    if not cover_warm_enabled():
        return
    queued = False
    for raw in urls or ():
        url = str(raw or "").strip()
        if not _is_drunkenslug_cover(url):
            continue
        if not assume_checked:
            if _cached_cover_path(url):
                continue
            guid = _cover_guid_from_url(url)
            if guid and cover_missing(guid):
                continue
        with _COVER_LOCK:
            if url in _COVER_PENDING:
                continue
            _COVER_PENDING.add(url)
        try:
            _COVER_QUEUE.put_nowait(url)
            queued = True
        except queue.Full:
            with _COVER_LOCK:
                _COVER_PENDING.discard(url)
            break
    if queued:
        _start_cover_worker()


def backfill_scope_covers(scope: Any) -> int:
    """Queue uncached saved covers of one scope once per cooldown.

    Fetching a page warms only the covers in that fetch, so rows saved by an
    older build can sit unchecked in SQLite. This light sweep hands every row
    that has neither a cached cover nor a fresh negative entry to the existing
    cover worker, so the 404 cache fills in and ``poster_missing`` is accurate
    on the first paint of later page views. The sweep makes no network call
    on the request path and repeats at most once per cooldown per scope.
    """
    key = str(scope or "").strip()
    if not key or not cover_warm_enabled():
        return 0
    now = time.time()
    with _COVER_LOCK:
        last = _COVER_BACKFILL_SEEN.get(key)
        if last is not None and now - last < COVER_BACKFILL_COOLDOWN_SECONDS:
            return 0
        _COVER_BACKFILL_SEEN[key] = now
        if len(_COVER_BACKFILL_SEEN) > 64:
            for name, stamp in list(_COVER_BACKFILL_SEEN.items()):
                if now - stamp >= COVER_BACKFILL_COOLDOWN_SECONDS:
                    _COVER_BACKFILL_SEEN.pop(name, None)
    try:
        with db.get_connection() as conn:
            rows = conn.execute(
                "SELECT guid, cover_url FROM ds_browse_items "
                "WHERE scope = ? AND cover_url <> '' "
                "ORDER BY published DESC, id DESC",
                (key,),
            ).fetchall()
            missing = _missing_cover_guids(
                conn, [str(row["guid"] or "") for row in rows]
            )
    except Exception:
        return 0
    urls: List[str] = []
    for row in rows:
        guid = str(row["guid"] or "")
        url = str(row["cover_url"] or "")
        if guid in missing or not _is_drunkenslug_cover(url):
            continue
        if _cached_cover_path(url):
            continue
        urls.append(url)
    if urls:
        _enqueue_covers(urls, assume_checked=True)
    return len(urls)
