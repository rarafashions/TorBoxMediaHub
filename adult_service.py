"""Adult catalog metadata and library matching helpers."""

from typing import Any, Dict, List, Optional

import database_manager as db




def _adult_library_matches(title: str) -> List[Dict[str, Any]]:
    """Items in Library that already carry the same adult title (a hint, not a key)."""
    wanted = " ".join(str(title or "").split()).casefold()
    if len(wanted) < 4:
        return []
    try:
        rows = db.query_media_items(
            search=str(title or "").strip()[:120], category="english_adult"
        )
    except Exception:
        # The badge is a hint; a busy or not-yet-created database must never
        # turn a Finder card into a 500 response.
        return []
    matches: List[Dict[str, Any]] = []
    for row in rows or []:
        candidate = " ".join(
            str(row.get("title") or row.get("file_name") or "").split()
        ).casefold()
        if not candidate:
            continue
        if candidate == wanted or wanted in candidate:
            matches.append(
                {
                    "id": row.get("id"),
                    "title": row.get("title") or row.get("file_name"),
                    "file_name": row.get("file_name") or "",
                }
            )
        if len(matches) >= 5:
            break
    return matches


_LIBRARY_MATCH_FIELDS = ("id", "title", "file_name")
_LIBRARY_HISTORY_FIELDS = ("title", "file_name", "deleted_at", "delete_reason")
_ADULT_LIBRARY_STATES = ("in_library", "was_in_library", "not_in_library")


def _adult_catalog_meta(item: Dict[str, Any]) -> Dict[str, Any]:
    """Shape one catalog release like a Roxxy meta for the badge check.

    JAV releases carry their production code in ``external_id``; for English
    adult releases the normalized title is the only identity available, so the
    shared matcher is allowed to extract a code from the title as it does for
    the Video Feeds catalogs.
    """
    title = str(item.get("title") or "").strip()
    meta: Dict[str, Any] = {
        "id": str(item.get("id") or ""),
        "name": title,
        "title": title,
    }
    if str(item.get("metadata_endpoint") or "").strip().lower() == "jav":
        code = str(item.get("external_id") or "").strip().upper()
        if code:
            meta["jav_code"] = code
    return meta


def _adult_public_match(match: Any, history: bool = False) -> Any:
    if not isinstance(match, dict):
        return None
    fields = _LIBRARY_HISTORY_FIELDS if history else _LIBRARY_MATCH_FIELDS
    return {
        field: match.get(field)
        for field in fields
        if match.get(field) not in (None, "")
    } or None


def annotate_adult_library(items: Any) -> List[Dict[str, Any]]:
    """Attach IN / WAS / NOT IN LIBRARY labels to adult catalog items.

    The Roxxy library index is reused so a badge means the same thing on the
    Adults Media Finder and the Video Feeds catalogs: JAV releases match by
    production code, everything else by a normalized title/file-name key, and
    removed titles are matched against the tombstone index. The index is
    cached for 20 seconds, so one search page costs at most one database read
    instead of one query per card. A badge failure never breaks the catalog.
    """
    if not isinstance(items, list):
        return []
    rows = [row for row in items if isinstance(row, dict)]
    if not rows:
        return []
    try:
        import roxxy_module as roxxy

        index = roxxy._load_library_index()
    except Exception:
        roxxy = None
        index = {}
    for item in rows:
        try:
            state = (
                roxxy._library_state_for_meta(_adult_catalog_meta(item), index)
                if roxxy
                else {"state": "not_in_library", "match": None, "was_match": None}
            )
        except Exception:
            state = {"state": "not_in_library", "match": None, "was_match": None}
        state_name = str(state.get("state") or "")
        if state_name not in _ADULT_LIBRARY_STATES:
            state_name = "not_in_library"
        item["library_state"] = state_name
        item["in_library"] = state_name == "in_library"
        item["was_in_library"] = state_name == "was_in_library"
        item["library_match"] = _adult_public_match(state.get("match"))
        item["was_library_match"] = _adult_public_match(
            state.get("was_match"), history=True
        )
    return rows


def annotate_title_library(items: Any, category: str) -> List[Dict[str, Any]]:
    """Annotate external catalogue cards without merging provider databases."""
    if not isinstance(items, list):
        return []
    try:
        import roxxy_module as roxxy
        index = roxxy._load_library_index()
    except Exception:
        roxxy = None
        index = {}

    def scoped(match: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(match, dict):
            return None
        return match if str(match.get("content_category") or "") == category else None

    result: List[Dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        row = dict(item)
        title = str(row.get("title") or row.get("name") or "").strip()
        live_match = was_match = None
        if roxxy:
            try:
                probe = roxxy._library_state_for_meta({"name": title, "title": title}, index)
                live_match = scoped(probe.get("match"))
                was_match = scoped(probe.get("was_match"))
            except Exception:
                pass
        live = [live_match] if live_match else []
        was = [was_match] if was_match else []
        row["in_library"] = bool(live)
        row["was_in_library"] = bool(was) and not live
        row["library_state"] = "in_library" if live else ("was_in_library" if was else "not_in_library")
        row["library_match"] = _adult_public_match(live[0]) if live else None
        row["was_library_match"] = _adult_public_match(was[0], history=True) if was and not live else None
        row["library_count"] = len(live)
        row["was_library_count"] = len(was) if not live else 0
        result.append(row)
    return result


_INDO_LIBRARY_CATEGORIES = ("indo", "indo_movie")


def _indo_catalog_meta(item: Dict[str, Any]) -> Dict[str, Any]:
    """Identity shape for one Indonesian site card.

    Indo sites publish a human title (and sometimes a provider slug); there is
    no production code to match on, so the shared title index is the only
    reliable signal.
    """
    title = str(item.get("title") or "").strip()
    return {"name": title, "title": title}


def annotate_indo_library(items: Any) -> List[Dict[str, Any]]:
    """Attach IN / WAS IN LIBRARY badges to Smart Indo Finder cards.

    Matching reuses the Roxxy library index (one cached DB read per page) but
    accepts only rows that really belong to the Indonesian shelves, so an
    unrelated movie that shares a title never lights up an Indo card. Tombstone
    hits still prove the title was imported and later removed.
    """
    if not isinstance(items, list):
        return []
    rows = [row for row in items if isinstance(row, dict)]
    if not rows:
        return []
    try:
        import roxxy_module as roxxy

        index = roxxy._load_library_index()
    except Exception:
        roxxy = None
        index = {}

    def _scoped(match: Any) -> Any:
        if not isinstance(match, dict):
            return None
        if str(match.get("content_category") or "") not in _INDO_LIBRARY_CATEGORIES:
            return None
        return match

    for item in rows:
        state = {"state": "not_in_library", "match": None, "was_match": None}
        if roxxy:
            try:
                probe = roxxy._library_state_for_meta(_indo_catalog_meta(item), index)
                live = _scoped(probe.get("match"))
                was = _scoped(probe.get("was_match"))
                state = {
                    "state": "in_library" if live else ("was_in_library" if was else "not_in_library"),
                    "match": live,
                    "was_match": was,
                }
            except Exception:
                pass
        state_name = str(state.get("state") or "")
        if state_name not in _ADULT_LIBRARY_STATES:
            state_name = "not_in_library"
        item["library_state"] = state_name
        item["in_library"] = state_name == "in_library"
        item["was_in_library"] = state_name == "was_in_library"
        item["library_match"] = _adult_public_match(state.get("match"))
        item["was_library_match"] = _adult_public_match(state.get("was_match"), history=True)
    return rows


def _adult_tombstone_matches(title: str) -> List[Dict[str, Any]]:
    """Removed Library items with the same adult title ("WAS IN LIBRARY")."""
    wanted = " ".join(str(title or "").split()).casefold()
    if len(wanted) < 4:
        return []
    try:
        rows = db.query_media_tombstones(
            search=str(title or "").strip()[:120], category="english_adult", limit=20
        )
    except Exception:
        return []
    matches: List[Dict[str, Any]] = []
    for row in rows or []:
        candidate = " ".join(
            str(row.get("title") or row.get("file_name") or "").split()
        ).casefold()
        if not candidate:
            continue
        if candidate == wanted or wanted in candidate:
            matches.append(
                {
                    "title": row.get("title") or row.get("file_name"),
                    "file_name": row.get("file_name") or "",
                    "deleted_at": row.get("deleted_at") or "",
                    "delete_reason": row.get("delete_reason") or "",
                }
            )
        if len(matches) >= 5:
            break
    return matches


_ADULT_DOWNLOAD_FIELDS = (
    "item_id",
    "kind",
    "title",
    "progress",
    "download_state",
    "finished",
    "category",
    "library_stage",
    "library_message",
)


def _adult_download_entries(entries: Any, title: str = "") -> List[Dict[str, Any]]:
    """Adult rows from a monitor snapshot; a title match catches old hints."""
    wanted = " ".join(str(title or "").split()).casefold()
    rows: List[Dict[str, Any]] = []
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        category = str(entry.get("category") or "").strip().lower()
        candidate = " ".join(str(entry.get("title") or "").split()).casefold()
        by_title = (
            bool(wanted)
            and len(wanted) >= 4
            and (wanted in candidate or candidate in wanted)
        )
        if category != "english_adult" and not by_title:
            continue
        row = {field: entry.get(field) for field in _ADULT_DOWNLOAD_FIELDS}
        row["matched"] = "category" if category == "english_adult" else "title"
        rows.append(row)
    return rows


_ADULT_LOCAL_JOB_FIELDS = (
    "id",
    "title",
    "engine",
    "engine_active",
    "status",
    "progress",
    "message",
    "created_at",
    "updated_at",
    "completed_at",
    "library_status",
    "library_message",
    "library_task_id",
)
