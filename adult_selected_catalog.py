"""Persistent per-keyword DrunkenSlug catalogue for Selected Adults Media.

Each keyword card used to spend one DrunkenSlug API call every time it was
opened and never kept the result. This module mirrors the Adults Media Finder
catalogue: the release rows live in SQLite, the card cover is derived from the
public DrunkenSlug ``/covers/sample/<guid>_thumb.jpg`` path, and a sync is
append-only, so pressing "Update keywords" adds new releases without deleting
older ones.

Rows are keyed by the card id from :mod:`adult_selected`, never by a site
domain, and only the card's server-side keyword is sent to DrunkenSlug. A
sparse keyword (fewer than 100 rows) is loosened automatically: filler words
are dropped, then its main single words are searched, until the 100-row page
cap is filled or the variants run out.
"""

from __future__ import annotations

import re
import threading
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

import adult_ds_catalog
import adult_selected
import database_manager as db

PAGE_SIZE = 100
DEFAULT_PAGES = 1
REFRESH_PAGES = 2
MAX_PAGES = 5
TTL_HOURS = 24 * 7

# When a keyword returns fewer than this many unique rows in one sync, the
# remaining quota is filled with progressively looser queries. 100 is the
# public Newznab page cap, so "fewer than 100" is the natural threshold.
TARGET_RESULTS = 100
MAX_RELAXED_QUERIES = 3

# Filler words dropped first when loosening a multi-word keyword. Only the
# sparse fallback uses this list; the original keyword is always tried first.
_RELAX_DROP = {
    "a", "an", "and", "at", "by", "for", "in", "of", "on", "the", "to", "with",
    "my", "me", "your", "you",
    "coaching", "haul", "network", "photo", "photography", "try",
    "video", "videos",
}

_SYNC_LOCK = threading.Lock()
_SYNC_STATE: Dict[str, Any] = {
    "running": False,
    "started_at": "",
    "finished_at": "",
    "pages": 0,
    "cards": 0,
    "keywords": 0,
    "stored": 0,
    "added": 0,
    "error": "",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _as_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _published(value: Any) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        return ""
    try:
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


def auto_add_state() -> Dict[str, Any]:
    return adult_ds_catalog.auto_add_state()


def _card(card_id: Any) -> Dict[str, Any]:
    card = adult_selected.get_card(card_id)
    if card is None:
        raise ValueError("Keyword card not found in Selected Adults Media.")
    return card


def _row_item(
    card: Dict[str, Any],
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
    label = str(card.get("label") or "Selected Adults Media")
    guid_text = str(guid or "")
    date = published[:10] if len(published) >= 10 else ""
    cover = cover_url or adult_ds_catalog.cover_url_for_guid(guid_text)
    release = release_url or adult_ds_catalog.release_url_for_guid(guid_text)
    return {
        "id": f"drunkenslug:{guid_text}",
        "title": title,
        "kind": "usenet",
        "source_kind": "drunkenslug",
        "media_type": "adult",
        "content": "english_adult",
        "provider": label,
        "site": label,
        "site_id": str(card.get("id") or ""),
        "source": "DrunkenSlug",
        "indexer": "drunkenslug",
        "indexer_label": "DrunkenSlug",
        "nzb_indexer": "drunkenslug",
        "nzb_item_id": guid_text,
        "hash": "",
        "file_size": int(size_bytes or 0),
        "size": int(size_bytes or 0),
        "size_bytes": int(size_bytes or 0),
        "published": published,
        "date": date,
        "category": str(category or "")[:80],
        "grabs": grabs,
        "release_url": release,
        "query": str(card.get("keyword") or ""),
        "cover_url": cover,
        "poster_url": cover,
        "poster": (
            {"url": cover, "source": "drunkenslug", "status": "found"}
            if cover
            else {"url": "", "source": "none", "status": "missing"}
        ),
        "catalog": True,
    }


def catalog_state(card_id: Any) -> Dict[str, Any]:
    """One card's sync state, or an empty state when it was never synced."""
    key = str(card_id or "").strip().lower()
    try:
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM ds_selected_state WHERE card_id = ?", (key,)
            ).fetchone()
    except Exception:
        row = None
    if not row:
        return {
            "card_id": key,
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
        "card_id": key,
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
        return age.total_seconds() >= TTL_HOURS * 3600
    except (TypeError, ValueError):
        return True


def _save_state(
    card_id: str,
    *,
    item_count: int,
    last_sync_at: str,
    last_error: str,
    pages_fetched: int,
) -> None:
    created = catalog_state(card_id).get("created_at") or last_sync_at or _now()
    with db.get_connection() as conn:
        conn.execute(
            """INSERT INTO ds_selected_state
                   (card_id, item_count, last_sync_at, last_error, pages_fetched, created_at)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(card_id) DO UPDATE SET
                   item_count=excluded.item_count,
                   last_sync_at=excluded.last_sync_at,
                   last_error=excluded.last_error,
                   pages_fetched=excluded.pages_fetched,
                   created_at=CASE
                       WHEN COALESCE(ds_selected_state.created_at, '') <> ''
                       THEN ds_selected_state.created_at
                       ELSE excluded.created_at
                   END""",
            (
                card_id,
                int(item_count),
                last_sync_at,
                last_error[:400],
                int(pages_fetched),
                created,
            ),
        )


def _store_rows(
    card: Dict[str, Any], rows: Iterable[Dict[str, Any]]
) -> Tuple[int, int]:
    """Append or refresh the card's rows; returns ``(total, added)``."""
    card_id = str(card.get("id") or "")

    clean: List[Dict[str, Any]] = []
    seen = set()
    for row in rows:
        guid = str(row.get("nzb_item_id") or "").strip()
        title = " ".join(str(row.get("title") or "").split())[:400]
        if not adult_ds_catalog.is_safe_guid(guid) or not title or guid in seen:
            continue
        seen.add(guid)
        clean.append(
            {
                "guid": guid,
                "title": title,
                "published": _published(row.get("published")),
                "size_bytes": _as_int(row.get("file_size") or row.get("size")),
                "category": str(row.get("category") or "XXX")[:80],
                "grabs": row.get("grabs"),
                "release_url": adult_ds_catalog.release_url_for_guid(guid),
                "cover_url": adult_ds_catalog.cover_url_for_guid(guid),
            }
        )

    now = _now()
    with db.get_connection() as conn:
        before = int(
            conn.execute(
                "SELECT COUNT(*) FROM ds_selected_items WHERE card_id = ?", (card_id,)
            ).fetchone()[0]
            or 0
        )
        if clean:
            conn.executemany(
                """INSERT INTO ds_selected_items
                       (card_id, guid, title, release_url, cover_url, category,
                        size_bytes, published, grabs, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(card_id, guid) DO UPDATE SET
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
                        card_id,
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
        # Append-only: a sync never deletes older releases.
        count = int(
            conn.execute(
                "SELECT COUNT(*) FROM ds_selected_items WHERE card_id = ?", (card_id,)
            ).fetchone()[0]
            or 0
        )
    return count, max(0, count - before)


def _relaxed_queries(keyword: Any) -> List[str]:
    """Progressively looser DrunkenSlug queries for a sparse keyword.

    The exact keyword is always tried first by :func:`sync_card`. Only when it
    yields fewer than :data:`TARGET_RESULTS` releases do we drop filler words
    (``try-on``, ``haul``, ``photography``, ``network`` ...) and finally search
    the most distinctive single words. Variants are deduplicated against the
    original query and capped at :data:`MAX_RELAXED_QUERIES`.
    """
    text = " ".join(str(keyword or "").split())
    if not text:
        return []
    cleaned = " ".join(re.sub(r"[^\w\s]+", " ", text).replace("_", " ").split())
    tokens = [tok for tok in cleaned.split() if len(tok) >= 2]
    if not tokens:
        return []
    significant = [tok for tok in tokens if tok.lower() not in _RELAX_DROP]
    if not significant:
        significant = tokens
    candidates: List[str] = []
    if len(significant) < len(tokens):
        phrase = " ".join(significant)
        if len(phrase) >= 2:
            candidates.append(phrase)
    seen_tokens: set[str] = set()
    unique_tokens: List[str] = []
    for tok in significant:
        low = tok.lower()
        if low not in seen_tokens:
            seen_tokens.add(low)
            unique_tokens.append(tok)
    # Longest words first; Python's stable sort keeps the original order for
    # equal lengths (e.g. "Apollo" before "Flux").
    for tok in sorted(unique_tokens, key=lambda value: -len(value)):
        candidates.append(tok)
    out: List[str] = []
    seen: set[str] = {cleaned.lower()}
    for candidate in candidates:
        clean = " ".join(candidate.split())[:160]
        low = clean.lower()
        if len(clean) < 2 or low in seen:
            continue
        seen.add(low)
        out.append(clean)
    return out[:MAX_RELAXED_QUERIES]


def sync_card(
    card_id: Any,
    *,
    pages: Any = DEFAULT_PAGES,
    api_key: str = "",
) -> Dict[str, Any]:
    """Fetch a card's latest releases from DrunkenSlug and append new rows.

    One page is 100 results (the public Newznab cap). Rows are never deleted:
    re-running a sync only adds new releases.
    """
    try:
        card = _card(card_id)
    except ValueError as exc:
        return {
            "ok": False,
            "configured": False,
            "card_id": str(card_id or ""),
            "keyword": "",
            "pages": 0,
            "fetched": 0,
            "stored": 0,
            "added": 0,
            "queries": [],
            "relaxed": 0,
            "error": str(exc),
        }
    page_count = max(1, min(_as_int(pages) or 1, MAX_PAGES))
    key = api_key or _settings_key()
    result: Dict[str, Any] = {
        "ok": False,
        "configured": bool(key),
        "card_id": str(card.get("id") or ""),
        "keyword": str(card.get("keyword") or ""),
        "pages": page_count,
        "fetched": 0,
        "stored": 0,
        "added": 0,
        "queries": [],
        "relaxed": 0,
        "error": "",
    }
    if not key:
        result["error"] = (
            "Fill in the DrunkenSlug API key in Settings to load this keyword catalog."
        )
        return result

    import discovery_indexers as disc_idx

    keyword = str(card.get("keyword") or "")
    fetched_by_guid: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    queries: List[str] = []
    relaxed_calls = 0
    error = ""
    done_pages = 0

    def collect(batch: Iterable[Dict[str, Any]]) -> None:
        for row in batch:
            guid = str(row.get("nzb_item_id") or "").strip()
            if not guid or guid in fetched_by_guid:
                continue
            fetched_by_guid[guid] = row
            order.append(guid)

    for page in range(page_count):
        queries.append(keyword)
        try:
            batch = disc_idx.search_drunkenslug(
                keyword,
                category="english_adult",
                limit=PAGE_SIZE,
                offset=page * PAGE_SIZE,
                sort="age",
                api_key=key,
            )
        except Exception as exc:  # network/key errors must not wipe the catalog
            error = str(exc)[:400]
            break
        collect(batch)
        done_pages += 1
        if len(batch) < PAGE_SIZE:
            break

    # Sparse keyword: fewer than 100 unique rows came back, so ask Broader
    # queries (filler words dropped, then the main single words). Each variant
    # only requests the number of rows still missing, and a variant error is
    # ignored so the rows already fetched are still stored.
    if not error and len(fetched_by_guid) < TARGET_RESULTS:
        for variant in _relaxed_queries(keyword):
            if len(fetched_by_guid) >= TARGET_RESULTS:
                break
            remaining = max(1, TARGET_RESULTS - len(fetched_by_guid))
            queries.append(variant)
            try:
                batch = disc_idx.search_drunkenslug(
                    variant,
                    category="english_adult",
                    limit=min(PAGE_SIZE, remaining),
                    offset=0,
                    sort="age",
                    api_key=key,
                )
            except Exception:
                break
            relaxed_calls += 1
            collect(batch)

    fetched = [fetched_by_guid[guid] for guid in order]
    card_key = str(card.get("id") or "")
    if not error:
        stored, added = _store_rows(card, fetched)
        _save_state(
            card_key,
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
            queries=queries,
            relaxed=relaxed_calls,
        )
    else:
        state = catalog_state(card_key)
        _save_state(
            card_key,
            item_count=state["item_count"],
            last_sync_at=state["last_sync_at"] or "",
            last_error=error,
            pages_fetched=state["pages_fetched"],
        )
        result["error"] = error
    return result


def sync_all(*, pages: Any = DEFAULT_PAGES) -> Dict[str, Any]:
    """Sync every keyword card once (used by the Update keywords task)."""
    if not _SYNC_LOCK.acquire(blocking=False):
        return {
            "ok": False,
            "error": "Selected Adults Media keyword sync is already running.",
            "cards": 0,
            "stored": 0,
            "added": 0,
        }
    _SYNC_STATE.update(
        {
            "running": True,
            "started_at": _now(),
            "finished_at": "",
            "pages": _as_int(pages) or 1,
            "cards": 0,
            "keywords": 0,
            "stored": 0,
            "added": 0,
            "error": "",
        }
    )
    total_cards = 0
    total_stored = 0
    total_added = 0
    errors: List[str] = []
    seen_keywords: set[str] = set()
    try:
        key = _settings_key()
        if not key:
            _SYNC_STATE["error"] = "DrunkenSlug API key is not set."
            return {
                "ok": False,
                "configured": False,
                "error": _SYNC_STATE["error"],
                "cards": 0,
                "stored": 0,
                "added": 0,
            }
        from task_state import TASK_MGR
        for card_index, card in enumerate(adult_selected.SELECTED_KEYWORDS, start=1):
            TASK_MGR.raise_if_cancelled()
            TASK_MGR.update(total=len(adult_selected.SELECTED_KEYWORDS), current=card_index - 1,
                            message=f"Syncing keyword {card['id']} ({card_index}/{len(adult_selected.SELECTED_KEYWORDS)})...")
            result = sync_card(card["id"], pages=pages, api_key=key)
            total_cards += 1
            total_stored += _as_int(result.get("stored"))
            total_added += _as_int(result.get("added"))
            _SYNC_STATE["cards"] = total_cards
            _SYNC_STATE["stored"] = total_stored
            _SYNC_STATE["added"] = total_added
            keyword = str(card.get("keyword") or "").strip().lower()
            if keyword and keyword not in seen_keywords:
                seen_keywords.add(keyword)
                _SYNC_STATE["keywords"] = len(seen_keywords)
            if not result.get("ok") and result.get("error"):
                errors.append(f"{card['id']}: {result['error']}")
        _SYNC_STATE["error"] = errors[0] if errors else ""
        _SYNC_STATE["finished_at"] = _now()
        return {
            "ok": not errors,
            "configured": True,
            "cards": total_cards,
            "keywords": len(seen_keywords),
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
    card_id: str,
    *,
    query: str = "",
    page: int,
    per_page: int,
    order: str,
) -> Tuple[List[Dict[str, Any]], int]:
    order_key = str(order or "newest").strip().lower()
    if order_key in {"size", "largest"}:
        order_sql = "size_bytes DESC, published DESC"
    elif order_key in {"grabs", "popular"}:
        order_sql = "grabs DESC, published DESC"
    else:
        order_sql = "published DESC, updated_at DESC"
    where = "card_id = ?"
    params: List[Any] = [card_id]
    text = " ".join(str(query or "").split())[:120]
    if text:
        escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where += " AND title LIKE ? ESCAPE '\\'"
        params.append(f"%{escaped}%")
    offset = (max(1, page) - 1) * max(1, per_page)
    with db.get_connection() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) FROM ds_selected_items WHERE {where}", params
        ).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM ds_selected_items WHERE {where}"
            f" ORDER BY {order_sql} LIMIT ? OFFSET ?",
            (*params, max(1, per_page), offset),
        ).fetchall()
    return [dict(row) for row in rows], int(total or 0)


def _row_to_item(card: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
    return _row_item(
        card,
        str(row.get("guid") or ""),
        title=str(row.get("title") or ""),
        published=str(row.get("published") or ""),
        size_bytes=_as_int(row.get("size_bytes")),
        category=str(row.get("category") or ""),
        grabs=row.get("grabs"),
        release_url=str(row.get("release_url") or ""),
        cover_url=str(row.get("cover_url") or ""),
    )


def card_payload(
    *,
    card_id: Any = "",
    query: Any = "",
    page: Any = 1,
    per_page: Any = 40,
    order: Any = "newest",
    sync: bool = False,
    refresh: bool = False,
) -> Dict[str, Any]:
    """Serve one keyword card's cached catalogue, optionally syncing first."""
    try:
        card = _card(card_id)
    except ValueError as exc:
        return {
            "ok": False,
            "configured": True,
            "items": [],
            "error": str(exc),
            "auto_add": auto_add_state(),
        }
    key = str(card.get("id") or "")
    try:
        current_page = max(1, int(page))
    except (TypeError, ValueError):
        current_page = 1
    try:
        page_size = max(1, min(int(per_page), PAGE_SIZE))
    except (TypeError, ValueError):
        page_size = 40
    state = catalog_state(key)
    configured = bool(_settings_key())
    sync_note = ""
    if sync and configured and (refresh or not state["synced"]):
        result = sync_card(
            key,
            pages=REFRESH_PAGES if refresh else DEFAULT_PAGES,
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
    items = [_row_to_item(card, row) for row in rows]
    offset = (current_page - 1) * page_size
    return {
        "ok": True,
        "configured": configured,
        "items": items,
        "page": current_page,
        "per_page": page_size,
        "offset": offset,
        "total": total,
        "has_more": offset + len(items) < total,
        "card": {
            "id": key,
            "label": card.get("label") or "",
            "keyword": card.get("keyword") or "",
        },
        "card_id": key,
        "card_label": card.get("label") or "",
        "query": str(card.get("keyword") or ""),
        "state": state,
        "created_at": state.get("created_at") or "",
        "last_sync_at": state.get("last_sync_at") or "",
        "needs_sync": not state["synced"] and configured,
        "stale": state["stale"],
        "message": (
            "Fill in the DrunkenSlug API key in Settings to load this keyword catalog."
            if not configured
            else ""
        ),
        "hint": (
            "This keyword catalog has not been loaded yet. Press Refresh releases to "
            "fetch up to 100 latest releases from DrunkenSlug; if fewer than 100 "
            "results, the keyword is loosened automatically."
            if not state["synced"] and configured
            else ""
        ),
        "sync_note": sync_note[:240],
        "auto_add": auto_add_state(),
    }


def item_by_guid(guid: Any) -> Optional[Dict[str, Any]]:
    """Find a cached keyword-catalogue item by opaque guid (detail sheet)."""
    key = str(guid or "").strip()
    if not adult_ds_catalog.is_safe_guid(key):
        return None
    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM ds_selected_items WHERE guid = ? LIMIT 1", (key,)
        ).fetchone()
    if not row:
        return None
    data = dict(row)
    card = adult_selected.get_card(str(data.get("card_id") or ""))
    if card is None:
        return None
    return _row_to_item(card, data)


def summary_by_card() -> Dict[str, Dict[str, Any]]:
    """Aggregate counts and the last sync per keyword card for the grid."""
    out: Dict[str, Dict[str, Any]] = {}
    try:
        with db.get_connection() as conn:
            rows = conn.execute(
                """SELECT card_id, COUNT(*) AS item_count,
                          MAX(cover_url) AS cover_url
                   FROM ds_selected_items
                   GROUP BY card_id"""
            ).fetchall()
            states = {
                str(row["card_id"]): dict(row)
                for row in conn.execute("SELECT * FROM ds_selected_state").fetchall()
            }
    except Exception:
        return out
    for row in rows:
        data = dict(row)
        card_id = str(data.get("card_id") or "")
        state = states.get(card_id, {})
        out[card_id] = {
            "catalog_count": _as_int(data.get("item_count")),
            "catalog_cover": str(data.get("cover_url") or ""),
            "catalog_synced_at": str(state.get("last_sync_at") or ""),
            "catalog_created_at": str(state.get("created_at") or ""),
        }
    for card_id, state in states.items():
        out.setdefault(
            card_id,
            {
                "catalog_count": _as_int(state.get("item_count")),
                "catalog_cover": "",
                "catalog_synced_at": str(state.get("last_sync_at") or ""),
                "catalog_created_at": str(state.get("created_at") or ""),
            },
        )
    return out


def overview() -> Dict[str, Any]:
    """Catalogue-wide totals for the Selected header (no upstream call)."""
    try:
        with db.get_connection() as conn:
            total = int(
                conn.execute("SELECT COUNT(*) FROM ds_selected_items").fetchone()[0] or 0
            )
            cards_with_items = int(
                conn.execute(
                    "SELECT COUNT(DISTINCT card_id) FROM ds_selected_items"
                ).fetchone()[0]
                or 0
            )
            row = conn.execute(
                "SELECT MIN(NULLIF(created_at, '')) AS created_at,"
                " MAX(NULLIF(last_sync_at, '')) AS last_sync_at"
                " FROM ds_selected_state"
            ).fetchone()
            state = dict(row) if row else {}
    except Exception:
        return {
            "total_items": 0,
            "cards_with_items": 0,
            "cards_total": len(adult_selected.SELECTED_KEYWORDS),
            "created_at": "",
            "last_sync_at": "",
        }
    return {
        "total_items": total,
        "cards_with_items": cards_with_items,
        "cards_total": len(adult_selected.SELECTED_KEYWORDS),
        "created_at": str(state.get("created_at") or ""),
        "last_sync_at": str(state.get("last_sync_at") or ""),
    }
