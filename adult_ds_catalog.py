"""Persistent DrunkenSlug catalogue for the Adults Media Finder.

Selecting a registry site used to spend one DrunkenSlug API call per page view
and could only show the studio's registry logo on every card. DrunkenSlug
publishes a public thumbnail for every release under a stable path::

    https://drunkenslug.com/details/<guid>
    https://drunkenslug.com/covers/sample/<guid>_thumb.jpg

This module keeps the release rows (title, size, date, grabs, opaque guid) in
the local database, derives both URLs from the guid, and serves pages straight
from SQLite. Syncs are append-only: a refresh adds new releases and never
deletes older rows, so each site's catalogue grows over time. A sync only runs
when a site has no rows yet or when the user presses the update button; the
key itself never leaves the server and no site domain is contacted.
"""

from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urljoin

import database_manager as db

CATALOG_BASE = "https://drunkenslug.com"
CATALOG_COVER_PATH = "covers/sample/{guid}_thumb.jpg"
CATALOG_DETAILS_PATH = "details/{guid}"
CATALOG_PAGE_SIZE = 100
CATALOG_DEFAULT_PAGES = 1
CATALOG_REFRESH_PAGES = 2
CATALOG_MAX_PAGES = 5
CATALOG_TTL_HOURS = 24 * 7
CATALOG_MAX_ITEMS = CATALOG_PAGE_SIZE * CATALOG_MAX_PAGES

# Standard auto-add contract for the DrunkenSlug surfaces: a sent NZB is
# tracked by the TorBox monitor and imported into the English Adult Library
# shelf once the usenet download completes. The notice travels in every
# DrunkenSlug response so browse, catalogue, availability, and detail sheets
# state the same promise.
AUTO_ADD_STATE: Dict[str, Any] = {
    "enabled": True,
    "category": "english_adult",
    "note": (
        "Releases sent to TorBox from DrunkenSlug are tracked automatically and "
        "imported into the English Adult Library shelf once the download completes."
    ),
}


def auto_add_state() -> Dict[str, Any]:
    return dict(AUTO_ADD_STATE)

_GUID_RE = re.compile(r"^[A-Za-z0-9._~-]{1,200}$")
_SYNC_LOCK = threading.Lock()
_SYNC_STATE: Dict[str, Any] = {
    "running": False,
    "started_at": "",
    "finished_at": "",
    "pages": 0,
    "sites": 0,
    "stored": 0,
    "error": "",
}


def is_safe_guid(value: Any) -> bool:
    """True for an opaque DrunkenSlug release hash that can be put in a URL."""
    return bool(_GUID_RE.fullmatch(str(value or "").strip()))


def cover_url_for_guid(guid: Any) -> str:
    """Public release thumbnail; readable without a DrunkenSlug login."""
    key = str(guid or "").strip()
    if not is_safe_guid(key):
        return ""
    return urljoin(
        CATALOG_BASE,
        CATALOG_COVER_PATH.format(guid=key),
    )


def release_url_for_guid(guid: Any) -> str:
    """Public release page for a DrunkenSlug guid."""
    key = str(guid or "").strip()
    if not is_safe_guid(key):
        return ""
    return urljoin(CATALOG_BASE, CATALOG_DETAILS_PATH.format(guid=key))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _published(value: Any) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        return ""
    try:
        from email.utils import parsedate_to_datetime

        stamp = parsedate_to_datetime(text)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return stamp.astimezone(timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError, OverflowError):
        return text[:80]


def _settings_key() -> str:
    from discovery_support import sanitize_api_key

    try:
        settings = db.get_settings() or {}
    except Exception:
        settings = {}
    return sanitize_api_key(settings.get("drunkenslug_api_key"))


def _site_keyword(site_id: Any) -> Tuple[Dict[str, Any], str]:
    import adult_registry

    site = adult_registry.get_site(str(site_id or "").strip().lower())
    if site is None:
        raise ValueError("Site is not in the Adults Media Finder registry.")
    keyword = adult_registry.ds_keyword(site)
    if not keyword:
        raise ValueError("This site has no DrunkenSlug keyword.")
    return site, keyword


def _as_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _row_item(
    site: Dict[str, Any],
    guid: str,
    *,
    title: str = "",
    published: str = "",
    size_bytes: int = 0,
    category: str = "",
    grabs: Optional[int] = None,
    release_url: str = "",
    cover_url: str = "",
) -> Dict[str, Any]:
    """Shape one catalogue row exactly like a live DrunkenSlug Finder card."""
    import adult_registry

    label = str(site.get("label") or "DrunkenSlug")
    content = str(site.get("content") or "english_adult")
    date = published[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", published) else ""
    cover = cover_url or cover_url_for_guid(guid)
    release = release_url or release_url_for_guid(guid)
    return {
        "id": f"drunkenslug:{guid}",
        "title": title,
        "kind": "usenet",
        "source_kind": "drunkenslug",
        "media_type": "adult",
        "content": content,
        "provider": label,
        "site": label,
        "site_id": str(site.get("id") or ""),
        "source": "DrunkenSlug",
        "indexer": "drunkenslug",
        "indexer_label": "DrunkenSlug",
        "nzb_indexer": "drunkenslug",
        "nzb_item_id": guid,
        "hash": "",
        "file_size": int(size_bytes or 0),
        "size": int(size_bytes or 0),
        "size_bytes": int(size_bytes or 0),
        "published": published,
        "date": date,
        "category": category[:80],
        "grabs": grabs,
        "release_url": release,
        "query": adult_registry.ds_keyword(site),
        "cover_url": cover,
        "poster_url": cover,
        "poster": (
            {"url": cover, "source": "drunkenslug", "status": "found"}
            if cover
            else {"url": "", "source": "none", "status": "missing"}
        ),
        "catalog": True,
    }


def catalog_state(site_id: Any) -> Dict[str, Any]:
    """One site's sync state, or an empty state when it was never synced."""
    key = str(site_id or "").strip().lower()
    try:
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM ds_catalog_state WHERE site_id = ?", (key,)
            ).fetchone()
    except Exception:
        row = None
    if not row:
        return {
            "site_id": key,
            "item_count": 0,
            "last_sync_at": "",
            "last_error": "",
            "pages_fetched": 0,
            "created_at": "",
            "synced": False,
            "stale": True,
        }
    data = dict(row)
    last = str(data.get("last_sync_at") or "")
    return {
        "site_id": key,
        "item_count": _as_int(data.get("item_count")),
        "last_sync_at": last,
        "last_error": str(data.get("last_error") or ""),
        "pages_fetched": _as_int(data.get("pages_fetched")),
        "created_at": str(data.get("created_at") or ""),
        "synced": bool(last),
        "stale": _is_stale(last),
    }


def _is_stale(last_sync_at: str) -> bool:
    if not last_sync_at:
        return True
    try:
        stamp = datetime.fromisoformat(last_sync_at)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        age = datetime.now(timezone.utc) - stamp
        return age.total_seconds() >= CATALOG_TTL_HOURS * 3600
    except (TypeError, ValueError):
        return True


def _save_state(
    site_id: str,
    *,
    item_count: int,
    last_sync_at: str,
    last_error: str,
    pages_fetched: int,
) -> None:
    created = catalog_state(site_id).get("created_at") or last_sync_at or _now()
    with db.get_connection() as conn:
        conn.execute(
            """INSERT INTO ds_catalog_state
                   (site_id, item_count, last_sync_at, last_error, pages_fetched, created_at)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(site_id) DO UPDATE SET
                   item_count=excluded.item_count,
                   last_sync_at=excluded.last_sync_at,
                   last_error=excluded.last_error,
                   pages_fetched=excluded.pages_fetched,
                   created_at=CASE
                       WHEN COALESCE(ds_catalog_state.created_at, '') <> ''
                       THEN ds_catalog_state.created_at
                       ELSE excluded.created_at
                   END""",
            (
                site_id,
                int(item_count),
                last_sync_at,
                last_error[:400],
                int(pages_fetched),
                created,
            ),
        )


def _store_rows(
    site: Dict[str, Any], rows: Iterable[Dict[str, Any]]
) -> Tuple[int, int]:
    """Append or refresh the site's rows; returns ``(total, added)``."""
    site_id = str(site.get("id") or "")

    clean: List[Dict[str, Any]] = []
    seen = set()
    for row in rows:
        guid = str(row.get("nzb_item_id") or "").strip()
        title = " ".join(str(row.get("title") or "").split())[:400]
        if not is_safe_guid(guid) or not title or guid in seen:
            continue
        seen.add(guid)
        published = _published(row.get("published"))
        clean.append(
            {
                "guid": guid,
                "title": title,
                "published": published,
                "size_bytes": _as_int(row.get("file_size") or row.get("size")),
                "category": str(row.get("category") or "XXX")[:80],
                "grabs": row.get("grabs"),
                "release_url": release_url_for_guid(guid),
                "cover_url": cover_url_for_guid(guid),
            }
        )

    now = _now()
    with db.get_connection() as conn:
        before = int(
            conn.execute(
                "SELECT COUNT(*) FROM ds_catalog_items WHERE site_id = ?", (site_id,)
            ).fetchone()[0]
            or 0
        )
        if clean:
            conn.executemany(
                """INSERT INTO ds_catalog_items
                       (site_id, guid, title, release_url, cover_url, category,
                        size_bytes, published, grabs, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(site_id, guid) DO UPDATE SET
                       title=excluded.title,
                       release_url=excluded.release_url,
                       cover_url=excluded.cover_url,
                       category=excluded.category,
                       size_bytes=excluded.size_bytes,
                       published=excluded.published,
                       grabs=excluded.grabs,
                       updated_at=excluded.updated_at""",
                [
                    (
                        site_id,
                        row["guid"],
                        row["title"],
                        row["release_url"],
                        row["cover_url"],
                        row["category"],
                        row["size_bytes"],
                        row["published"],
                        row["grabs"],
                        now,
                        now,
                    )
                    for row in clean
                ],
            )
        # Append-only: a sync never deletes older releases, so the catalogue
        # grows every time a site publishes something new.
        count = int(
            conn.execute(
                "SELECT COUNT(*) FROM ds_catalog_items WHERE site_id = ?", (site_id,)
            ).fetchone()[0]
            or 0
        )
    return count, max(0, count - before)


def sync_site(
    site_id: Any,
    *,
    pages: Any = CATALOG_DEFAULT_PAGES,
    api_key: str = "",
) -> Dict[str, Any]:
    """Fetch a site's latest releases from DrunkenSlug and append new rows.

    Only the registry keyword is sent; the browser never chooses it. One page
    is 100 results (the public Newznab cap), so a single site sync costs one
    API call by default. An explicit refresh may ask for up to five pages.
    Rows are never deleted: re-running a sync only adds new releases, so the
    site catalogue grows over time.
    """
    site, keyword = _site_keyword(site_id)
    page_count = max(1, min(_as_int(pages) or 1, CATALOG_MAX_PAGES))
    key = api_key or _settings_key()
    result: Dict[str, Any] = {
        "ok": False,
        "configured": bool(key),
        "site_id": str(site.get("id") or ""),
        "keyword": keyword,
        "pages": page_count,
        "fetched": 0,
        "stored": 0,
        "added": 0,
        "error": "",
    }
    if not key:
        result["error"] = (
            "Fill in the DrunkenSlug API key in Settings to load this site catalog."
        )
        return result

    import discovery_indexers as disc_idx

    fetched: List[Dict[str, Any]] = []
    error = ""
    done_pages = 0
    for page in range(page_count):
        try:
            batch = disc_idx.search_drunkenslug(
                keyword,
                category="english_adult",
                limit=CATALOG_PAGE_SIZE,
                offset=page * CATALOG_PAGE_SIZE,
                sort="age",
                api_key=key,
            )
        except Exception as exc:  # network/key errors must not wipe the catalog
            error = str(exc)[:400]
            break
        fetched.extend(batch)
        done_pages += 1
        if len(batch) < CATALOG_PAGE_SIZE:
            break

    if not error:
        stored, added = _store_rows(site, fetched)
        _save_state(
            str(site.get("id") or ""),
            item_count=stored,
            last_sync_at=_now(),
            last_error="",
            pages_fetched=done_pages,
        )
        result.update(
            ok=True,
            fetched=len(fetched),
            stored=stored,
            added=added,
        )
    else:
        # Keep the previous rows and report the failure; the UI can still show
        # the last successful catalogue instead of an empty grid.
        state = catalog_state(site.get("id"))
        _save_state(
            str(site.get("id") or ""),
            item_count=state["item_count"],
            last_sync_at=state["last_sync_at"] or "",
            last_error=error,
            pages_fetched=state["pages_fetched"],
        )
        result["error"] = error
    return result


def sync_all(*, pages: Any = CATALOG_DEFAULT_PAGES) -> Dict[str, Any]:
    """Sync every registry site once (used by the background task)."""
    import adult_registry

    if not _SYNC_LOCK.acquire(blocking=False):
        return {
            "ok": False,
            "error": "DrunkenSlug catalog sync is already running.",
            "sites": 0,
            "stored": 0,
        }
    _SYNC_STATE.update(
        {
            "running": True,
            "started_at": _now(),
            "finished_at": "",
            "pages": _as_int(pages) or 1,
            "sites": 0,
            "stored": 0,
            "added": 0,
            "error": "",
        }
    )
    total_sites = 0
    total_stored = 0
    total_added = 0
    errors: List[str] = []
    try:
        key = _settings_key()
        if not key:
            _SYNC_STATE["error"] = "DrunkenSlug API key is not set."
            return {
                "ok": False,
                "configured": False,
                "error": _SYNC_STATE["error"],
                "sites": 0,
                "stored": 0,
                "added": 0,
            }
        from task_state import TASK_MGR
        for site_index, site in enumerate(adult_registry.SITES, start=1):
            TASK_MGR.raise_if_cancelled()
            TASK_MGR.update(total=len(adult_registry.SITES), current=site_index - 1,
                            message=f"Syncing {site['id']} ({site_index}/{len(adult_registry.SITES)})...")
            result = sync_site(site["id"], pages=pages, api_key=key)
            total_sites += 1
            total_stored += _as_int(result.get("stored"))
            total_added += _as_int(result.get("added"))
            _SYNC_STATE["sites"] = total_sites
            _SYNC_STATE["stored"] = total_stored
            _SYNC_STATE["added"] = total_added
            if not result.get("ok") and result.get("error"):
                errors.append(f"{site['id']}: {result['error']}")
            # Be polite: 67 sites is still a small burst for an unlimited key.
            time.sleep(0.05)
        _SYNC_STATE["error"] = errors[0] if errors else ""
        _SYNC_STATE["finished_at"] = _now()
        return {
            "ok": not errors,
            "configured": True,
            "sites": total_sites,
            "stored": total_stored,
            "added": total_added,
            "errors": errors[:10],
            "error": errors[0] if errors else "",
        }
    finally:
        _SYNC_STATE["running"] = False
        _SYNC_LOCK.release()


def sync_status() -> Dict[str, Any]:
    return dict(_SYNC_STATE)


def _query_rows(
    site_id: str,
    *,
    query: str,
    page: int,
    per_page: int,
    order: str,
) -> Tuple[List[Dict[str, Any]], int]:
    order_key = str(order or "newest").lower()
    if order_key in {"size", "largest"}:
        order_sql = "size_bytes DESC, published DESC"
    elif order_key in {"grabs", "popular"}:
        order_sql = "grabs DESC, published DESC"
    else:
        order_sql = "published DESC, updated_at DESC"
    where = "site_id = ?"
    params: List[Any] = [site_id]
    text = " ".join(str(query or "").split())[:120]
    if text:
        escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where += " AND title LIKE ? ESCAPE '\\'"
        params.append(f"%{escaped}%")
    offset = (max(1, page) - 1) * max(1, per_page)
    with db.get_connection() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) FROM ds_catalog_items WHERE {where}", params
        ).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM ds_catalog_items WHERE {where}"
            f" ORDER BY {order_sql} LIMIT ? OFFSET ?",
            (*params, max(1, per_page), offset),
        ).fetchall()
    return [dict(row) for row in rows], int(total or 0)


def _row_to_item(site: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
    return _row_item(
        site,
        str(row.get("guid") or ""),
        title=str(row.get("title") or ""),
        published=str(row.get("published") or ""),
        size_bytes=_as_int(row.get("size_bytes")),
        category=str(row.get("category") or ""),
        grabs=row.get("grabs"),
        release_url=str(row.get("release_url") or ""),
        cover_url=str(row.get("cover_url") or ""),
    )


def catalog_payload(
    *,
    site_id: Any = "",
    query: Any = "",
    page: Any = 1,
    per_page: Any = 40,
    order: Any = "newest",
    sync: bool = False,
    refresh: bool = False,
) -> Dict[str, Any]:
    """Serve one registry site's cached catalogue, optionally syncing first."""
    import adult_registry

    try:
        site, keyword = _site_keyword(site_id)
    except ValueError as exc:
        return {
            "ok": False,
            "configured": True,
            "items": [],
            "error": str(exc),
            "auto_add": auto_add_state(),
        }
    key = str(site.get("id") or "")
    try:
        current_page = max(1, int(page))
    except (TypeError, ValueError):
        current_page = 1
    try:
        page_size = max(1, min(int(per_page), CATALOG_PAGE_SIZE))
    except (TypeError, ValueError):
        page_size = 40
    state = catalog_state(key)
    configured = bool(_settings_key())
    sync_note = ""
    if sync and configured and (refresh or not state["synced"]):
        result = sync_site(
            key,
            pages=CATALOG_REFRESH_PAGES if refresh else CATALOG_DEFAULT_PAGES,
        )
        sync_note = str(result.get("error") or "")
        state = catalog_state(key)
    rows, total = _query_rows(
        key,
        query=str(query or ""),
        page=current_page,
        per_page=page_size,
        order=str(order or "newest"),
    )
    items = [_row_to_item(site, row) for row in rows]
    offset = (current_page - 1) * page_size
    public = adult_registry.site_public(site)
    return {
        "ok": True,
        "configured": configured,
        "items": items,
        "page": current_page,
        "per_page": page_size,
        "offset": offset,
        "total": total,
        "has_more": offset + len(items) < total,
        "site": public,
        "site_id": key,
        "site_label": public.get("label") or "",
        "query": keyword if not str(query or "").strip() else str(query),
        "state": state,
        "created_at": state.get("created_at") or "",
        "last_sync_at": state.get("last_sync_at") or "",
        "needs_sync": not state["synced"] and configured,
        "stale": state["stale"],
        "message": (
            "Fill in the DrunkenSlug API key in Settings to load this site catalog."
            if not configured
            else ""
        ),
        "hint": (
            "This site catalog has not been loaded yet. Press Refresh catalog to fetch the "
            "100 latest releases from DrunkenSlug."
            if not state["synced"] and configured
            else ""
        ),
        "sync_note": sync_note[:240],
        "auto_add": auto_add_state(),
    }


def item_by_guid(guid: Any) -> Optional[Dict[str, Any]]:
    """Find a cached catalogue item by opaque guid (for the detail sheet)."""
    import adult_registry

    key = str(guid or "").strip()
    if not is_safe_guid(key):
        return None
    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM ds_catalog_items WHERE guid = ? LIMIT 1", (key,)
        ).fetchone()
    if not row:
        return None
    data = dict(row)
    site = adult_registry.get_site(str(data.get("site_id") or ""))
    if site is None:
        return None
    return _row_to_item(site, data)


def summary_by_site() -> Dict[str, Dict[str, Any]]:
    """Aggregate counts and a cover per site for the registry grid."""
    out: Dict[str, Dict[str, Any]] = {}
    try:
        with db.get_connection() as conn:
            rows = conn.execute(
                """SELECT site_id, COUNT(*) AS item_count,
                          MAX(cover_url) AS cover_url
                   FROM ds_catalog_items
                   GROUP BY site_id"""
            ).fetchall()
            states = {
                str(row["site_id"]): dict(row)
                for row in conn.execute("SELECT * FROM ds_catalog_state").fetchall()
            }
    except Exception:
        return out
    for row in rows:
        data = dict(row)
        site_id = str(data.get("site_id") or "")
        state = states.get(site_id, {})
        out[site_id] = {
            "catalog_count": _as_int(data.get("item_count")),
            "catalog_cover": str(data.get("cover_url") or ""),
            "catalog_synced_at": str(state.get("last_sync_at") or ""),
            "catalog_created_at": str(state.get("created_at") or ""),
        }
    for site_id, state in states.items():
        out.setdefault(
            site_id,
            {
                "catalog_count": _as_int(state.get("item_count")),
                "catalog_cover": "",
                "catalog_synced_at": str(state.get("last_sync_at") or ""),
                "catalog_created_at": str(state.get("created_at") or ""),
            },
        )
    return out


def overview() -> Dict[str, Any]:
    """Catalogue-wide totals for the Finder header (no upstream call)."""
    import adult_registry

    try:
        with db.get_connection() as conn:
            total = int(
                conn.execute("SELECT COUNT(*) FROM ds_catalog_items").fetchone()[0] or 0
            )
            sites_with_items = int(
                conn.execute(
                    "SELECT COUNT(DISTINCT site_id) FROM ds_catalog_items"
                ).fetchone()[0]
                or 0
            )
            row = conn.execute(
                "SELECT MIN(NULLIF(created_at, '')) AS created_at,"
                " MAX(NULLIF(last_sync_at, '')) AS last_sync_at"
                " FROM ds_catalog_state"
            ).fetchone()
            state = dict(row) if row else {}
    except Exception:
        return {
            "total_items": 0,
            "sites_with_items": 0,
            "sites_total": len(adult_registry.SITES),
            "created_at": "",
            "last_sync_at": "",
        }
    return {
        "total_items": total,
        "sites_with_items": sites_with_items,
        "sites_total": len(adult_registry.SITES),
        "created_at": str(state.get("created_at") or ""),
        "last_sync_at": str(state.get("last_sync_at") or ""),
    }
