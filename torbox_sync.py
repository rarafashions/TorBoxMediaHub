"""TorBox cloud inventory sync: import completed files into the Library."""

import logging
import os
from concurrent.futures import ThreadPoolExecutor
import builtin_inspection as builtin
from typing import Any, Dict, List, Optional

import classification_engine as class_eng
import database_manager as db
import metadata_engine as meta_eng
import subtitle_engine as sub_eng
from import_policy import (
    _apply_roxxy_manifest_provenance,
    _apply_series_hint,
    _classify_import_hint,
    _guard_adult_reclassification,
    _import_hint_media_payload,
    _import_origin_label,
    _process_import_subtitles,
    normalize_media_entry_payload,
)
from library_workers import (
    _inventory_post_enrichment,
    _is_video_file,
    _run_classification_pass,
)
from roxxy_download_engine import attach_provided_subtitles, cache_library_poster
from roxxy_module import invalidate_library_index, source_category
from task_state import TASK_MGR, TaskCancelled
from torbox_api import TORBOX_API_BASE
from torbox_monitor import (
    TORBOX_MONITOR,
    _TORBOX_IMPORT_HINTS,
    _TORBOX_IMPORT_HINTS_LOCK,
)

logger = logging.getLogger("app")


def set_logger(value: logging.Logger) -> None:
    """Use the Flask app logger so console/file routing stays unchanged."""
    global logger
    logger = value


def _report_library_stage(
    media_id: int,
    monitor_key: str,
    stage: str,
    message: str,
    status: str = "ok",
    source: str = "torbox",
) -> None:
    """Publish an import stage to both the live Downloads monitor and history.

    The monitor is ephemeral and powers the live Downloads checklist. The
    process-events table is the durable source used by the media detail
    timeline, so a completed auto-add remains explainable after the monitor
    TTL or an application restart.
    """
    TORBOX_MONITOR.set_library_progress(monitor_key, stage, message, status)
    try:
        db.record_media_process_event(
            int(media_id),
            stage,
            status,
            message,
            source=source,
        )
    except Exception as exc:
        # Progress reporting must never make an otherwise successful import
        # fail. The database helper already handles pre-migration snapshots.
        logger.warning(
            "Could not persist TorBox import stage: media_id=%s stage=%s error=%s",
            media_id,
            stage,
            type(exc).__name__,
        )


def _unsupported_video_message(parent_title: str, files: List[Dict[str, Any]]) -> str:
    """Explain why a completed TorBox entry produced no Library import."""
    extensions: List[str] = []
    for fobj in files:
        if not isinstance(fobj, dict):
            continue
        raw_name = (
            fobj.get("short_name")
            or os.path.basename(fobj.get("name") or fobj.get("filename") or "")
        )
        ext = os.path.splitext(raw_name)[1].lower()
        if ext and ext not in extensions:
            extensions.append(ext)
    detail = ", ".join(extensions[:5]) if extensions else "no extension"
    title = (parent_title or "").strip() or "TorBox item"
    if ".exe" in extensions:
        return f"Not imported: only executable (.exe) files, not video - {title}."
    return f"Not imported: no supported video files ({detail}) - {title}."


def _collect_parent_entries(
    kind: str,
    parent: Dict[str, Any],
    discovered: List[Dict[str, Any]],
    skipped_items: Dict[str, Dict[str, str]],
    source_counts: Dict[str, int],
    remote_inventory: Dict[str, Dict[str, Dict[str, Any]]],
) -> bool:
    """Convert one completed TorBox parent response into import candidates."""
    if not isinstance(parent, dict):
        return False
    raw_pid = parent.get("id") or parent.get("web_id") or parent.get("webdl_id")
    if raw_pid is None:
        return False
    pid = str(raw_pid)
    download_present = parent.get("download_present") is not False
    parent_inventory = remote_inventory[kind].setdefault(
        pid,
        {
            "present": download_present,
            "finished": True,
            "file_inventory_complete": False,
            "file_ids": set(),
        },
    )
    if not download_present:
        parent_inventory["present"] = False
        return True
    parent_inventory["finished"] = (
        parent_inventory["finished"]
        and parent.get("download_finished") is not False
    )
    parent_title = (parent.get("name") or parent.get("title") or "").strip()
    raw_files = parent.get("files")
    files_list = raw_files if isinstance(raw_files, list) else []
    top_level_file = bool(
        not files_list and (parent.get("short_name") or parent.get("name"))
    )
    if top_level_file:
        files_list = [parent]
    video_files = [
        f for f in files_list
        if isinstance(f, dict)
        and _is_video_file(
            f.get("short_name")
            or os.path.basename(f.get("name") or f.get("filename") or "")
        )
    ]
    parent_inventory["file_inventory_complete"] = (
        parent_inventory["file_inventory_complete"]
        or isinstance(raw_files, list)
        or (top_level_file and len(video_files) == 1)
    )
    for video_file in video_files:
        raw_fid = video_file.get("id")
        parent_inventory["file_ids"].add(
            str(raw_fid) if raw_fid is not None else "0"
        )

    if parent.get("download_finished") is False:
        return True
    if files_list and not video_files:
        skip_key = f"{kind}:{pid}"
        skipped_items[skip_key] = {
            "title": parent_title or f"{kind} #{pid}",
            "message": _unsupported_video_message(parent_title, files_list),
        }
        return True
    single_video = len(video_files) == 1
    for fobj in files_list:
        if not isinstance(fobj, dict):
            continue
        raw_name = (
            fobj.get("short_name")
            or os.path.basename(fobj.get("name") or fobj.get("filename") or "")
        )
        if not raw_name or not _is_video_file(raw_name):
            continue
        raw_fid = fobj.get("id")
        fid = str(raw_fid) if raw_fid is not None else "0"
        try:
            fsize = int(fobj.get("size") or fobj.get("size_bytes") or 0)
        except (TypeError, ValueError):
            fsize = 0
        with _TORBOX_IMPORT_HINTS_LOCK:
            import_hint = dict(_TORBOX_IMPORT_HINTS.get(f"{kind}:{pid}") or {})
        if not import_hint:
            try:
                import_hint = db.get_torbox_import_hint(kind, pid)
            except Exception:
                import_hint = {}
        hint_meta = import_hint.get("metadata") or {}
        if not isinstance(hint_meta, dict):
            hint_meta = {}
        series_hint: Dict[str, Any] = {}
        series_meta = hint_meta.get("series") or {}
        if single_video and isinstance(series_meta, dict):
            hint_title = str(series_meta.get("title") or "").strip()
            try:
                hint_season = int(series_meta.get("season") or 0)
                hint_episode = int(series_meta.get("episode") or 0)
            except (TypeError, ValueError):
                hint_season = hint_episode = 0
            if hint_title and hint_season > 0 and hint_episode > 0:
                series_hint = {
                    "title": hint_title[:300],
                    "season": hint_season,
                    "episode": hint_episode,
                }
        discovered.append({
            "kind": kind,
            "item_id": pid,
            "file_id": fid,
            "content_category": import_hint.get("content_category", "uncategorized"),
            "poster_url": import_hint.get("poster_url", ""),
            "poster_promise": hint_meta.get("poster") if isinstance(hint_meta.get("poster"), dict) else {},
            "hint_metadata": hint_meta.get("meta") or {},
            "hint_subtitles": hint_meta.get("subtitles") or [],
            "metadata_source": str((hint_meta.get("meta") or {}).get("_metadataSource") or ""),
            "origin": _import_origin_label(hint_meta.get("meta") or {}, import_hint.get("content_category") or ""),
            "series_hint": series_hint,
            "parent_name": parent_title,
            "file_name": raw_name,
            "relative_path": str(fobj.get("name") or fobj.get("filename") or raw_name),
            "file_size": fsize,
            "supplied_files": [
                {"name": str(f.get("short_name") or f.get("name") or f.get("filename") or ""),
                 "relative_path": str(f.get("name") or f.get("filename") or f.get("short_name") or ""),
                 "file_id": str(f.get("id") if f.get("id") is not None else "0")}
                for f in files_list if isinstance(f, dict)
                and os.path.splitext(str(f.get("short_name") or f.get("name") or f.get("filename") or ""))[1].lower()
                in builtin.SUBTITLE_EXTENSIONS | builtin.ART_EXTENSIONS | builtin.METADATA_EXTENSIONS
            ],
        })
        source_counts[kind] += 1
    return True


def _import_poster_item(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Shape a Discovery import as the shared cover resolver's item input."""
    meta = entry.get("hint_metadata") or {}
    if not isinstance(meta, dict):
        meta = {}
    item: Dict[str, Any] = {
        "title": entry.get("parent_name") or entry.get("file_name") or "",
        "name": entry.get("file_name") or entry.get("parent_name") or "",
        "content_category": entry.get("content_category") or "",
        "category": entry.get("content_category") or "",
        "poster_url": entry.get("poster_url") or "",
        "unique_key": f"torbox:{entry.get('kind')}:{entry.get('item_id')}:{entry.get('file_id')}",
    }
    for key in ("poster_url", "thumb", "background_url", "cover_url", "image", "page_meta", "tpdb"):
        value = meta.get(key)
        if value and not item.get(key):
            item[key] = value
    for key in ("studio", "year", "jav_code", "code", "is_adult", "is_series"):
        if meta.get(key):
            item[key] = meta[key]
    return item


def _resolve_import_posters(discovered: List[Dict[str, Any]]) -> None:
    """Honour the download poster promise before the Library row is written.

    Only new imports with a pending promise (no HTTPS cover at add time) are
    resolved, and only once. The resolver stores the image through the shared
    poster cache. A failure is recorded as ``missing`` with the attempted
    source, so the Library card can retry instead of showing a blank cover with
    no explanation.
    """
    pending = [
        entry for entry in discovered
        if entry.get("is_new_import")
        and not entry.get("poster_url")
        and isinstance(entry.get("poster_promise"), dict)
        and entry["poster_promise"]
        # IndonesiaMovies covers come from Roxxy; an automatic provider lookup
        # must not run for them (same rule as the enrich worker).
        and (entry.get("content_category") or "").lower() not in ("indo", "indo_movie")
    ]
    if not pending:
        return
    settings = db.get_settings()
    for done, entry in enumerate(pending):
        TASK_MGR.update(stage="Covers", current=done, total=len(pending), message="Looking up promised covers...")
        promise = entry.get("poster_promise") or {}
        try:
            result = meta_eng.resolve_cover_url(_import_poster_item(entry), settings)
        except Exception as exc:
            result = {
                "url": "",
                "source": promise.get("source") or "none",
                "status": "missing",
                "error": type(exc).__name__,
            }
        found = str(result.get("status") or "") == "found"
        entry["poster_state"] = {
            "status": "found" if found else "missing",
            "source": str(result.get("source") or promise.get("source") or "none")[:40],
            "error": None if found else str(result.get("error") or "No cover found.")[:240],
            "local_poster_path": result.get("local_poster_path") if found else None,
        }
        if found:
            entry["poster_url"] = result.get("url") or ""


def _cache_import_hint_posters(discovered: List[Dict[str, Any]]) -> None:
    """Download supplied HTTPS cover URLs into the local poster cache for new imports."""
    targets = [
        entry for entry in discovered
        if entry.get("is_new_import")
        and not entry.get("poster_state")
        and str(entry.get("poster_url") or "").startswith(("http://", "https://"))
    ]
    if not targets:
        return
    for done, entry in enumerate(targets, start=1):
        TASK_MGR.update(stage="Covers", current=done - 1, total=len(targets), message="Caching supplied covers...")
        ukey = f"torbox:{entry['kind']}:{entry['item_id']}:{entry['file_id']}"
        source_name = str(entry.get("metadata_source") or "discovery")[:40]
        try:
            result = meta_eng.download_poster_image_result(entry["poster_url"], ukey)
        except Exception as exc:
            result = {"poster_status": "missing", "poster_error": type(exc).__name__}
        found = str(result.get("poster_status") or "") == "found" and bool(result.get("local_poster_path"))
        entry["poster_state"] = {
            "status": "found" if found else "missing",
            "source": source_name,
            "error": None if found else str(result.get("poster_error") or "Cover download failed.")[:240],
            "local_poster_path": result.get("local_poster_path") if found else None,
        }


def _existing_import_is_unchanged(
    entry: Dict[str, Any], row: Optional[Dict[str, Any]]
) -> bool:
    """True when re-importing an existing cloud row would not change it.

    Full Sync Cloud always walks the complete TorBox inventory so Reconcile can
    archive files missing from TorBox. Existing Library rows that
    ``upsert_media_item`` would preserve still do not need a full normalize,
    rewrite and per-row series-consolidation pass when their TorBox identity
    fields and stored path are unchanged.
    """
    if not row:
        return False
    if str(row.get("source_type") or "") != "cloud":
        return False
    preserved = (
        int(row.get("has_metadata") or 0) == 1
        or str(row.get("content_category") or "uncategorized") != "uncategorized"
    )
    if not preserved:
        return False
    for row_key, entry_key in (
        ("torbox_kind", "kind"),
        ("torbox_item_id", "item_id"),
        ("torbox_file_id", "file_id"),
        ("file_name", "file_name"),
        ("parent_name", "parent_name"),
    ):
        if str(row.get(row_key) or "") != str(entry.get(entry_key) or ""):
            return False
    incoming_size = int(entry.get("file_size") or 0)
    if incoming_size > 0 and incoming_size != int(row.get("file_size") or 0):
        return False
    relative_path = str(entry.get("relative_path") or "")
    if ("/" in relative_path or "\\" in relative_path) and relative_path != str(
        row.get("cloud_relative_path") or ""
    ):
        return False
    return True


def _sync_torbox_cloud_worker(
    incremental_entries: Optional[List[Dict[str, Any]]] = None,
    check_subtitles: bool = True,
    preserve_missing: bool = False,
    refresh_existing: bool = False,
) -> Dict[str, Any]:
    run_id = None
    try:
        run_id = db.sync_run_start(incremental=bool(incremental_entries))
        return _run_cloud_sync(
            run_id, incremental_entries, check_subtitles,
            preserve_missing, refresh_existing,
        )
    except TaskCancelled:
        message = "Cloud sync cancelled by user. Changes already saved were kept."
        try:
            if run_id:
                db.sync_run_finish(run_id, "cancelled", summary=message)
        finally:
            if not incremental_entries:
                TASK_MGR.finish(message)
        raise
    except Exception as exc:
        message = f"Cloud sync failed ({type(exc).__name__}). Check the sync report before retrying."
        try:
            if run_id:
                db.sync_run_finish(run_id, "failed", errors=[message], summary=message)
        finally:
            # The monitor owns error cleanup for automatic imports.
            if not incremental_entries:
                TASK_MGR.fail(message)
        raise


def _run_cloud_sync(
    run_id: int,
    incremental_entries: Optional[List[Dict[str, Any]]],
    check_subtitles: bool,
    preserve_missing: bool,
    refresh_existing: bool = False,
) -> Dict[str, Any]:
    """Import completed video files from TorBox Torrents, Usenet and Web Downloads."""
    settings = db.get_settings()
    api_key = (settings.get("torbox_api_key") or "").strip()
    if not api_key:
        db.sync_run_finish(
            run_id, "failed",
            errors=["TorBox API Key is not configured in Settings."],
            summary="Failed: TorBox API Key is not configured in Settings.",
        )
        TASK_MGR.fail("Failed: TorBox API Key is not configured in Settings.")
        return {"skipped": {}}

    TASK_MGR.update(stage="Inventory", message="Reading TorBox inventory...")

    headers = {"Authorization": f"Bearer {api_key}"}
    discovered: List[Dict[str, Any]] = []
    skipped_items: Dict[str, Dict[str, str]] = {}
    source_counts = {"torrent": 0, "usenet": 0, "webdl": 0}
    errors: List[str] = []
    remote_inventory: Dict[str, Dict[str, Dict[str, Any]]] = {
        "torrent": {}, "usenet": {}, "webdl": {},
    }
    source_complete: Dict[str, bool] = {kind: False for kind in remote_inventory}

    # TorBox mylist endpoints support offset/limit. Fetch every page instead of
    # silently relying on the default first page (1000 records).
    sources = (
        ("torrent", "torrents/mylist"),
        ("usenet", "usenet/mylist"),
        ("webdl", "webdl/mylist"),
    )
    page_size = 1000
    max_pages = 100

    # Resume a crashed full sync: staged entries cover the pages already read,
    # checkpoints say which page to continue from. Import remains idempotent, so
    # re-reading a page after a hard stop is safe.
    resumed_from_checkpoint = False
    if not incremental_entries:
        staged = db.sync_pending_load()
        if staged:
            discovered.extend(staged)
            for entry in staged:
                kind_key = str(entry.get("kind") or "")
                if kind_key in source_counts:
                    source_counts[kind_key] += 1
            resumed_from_checkpoint = True
            TASK_MGR.update(
                log_line=(
                    f"Resuming sync from checkpoint: {len(staged)} video files"
                    " already discovered were reloaded."
                )
            )
        for kind_key, _ in sources:
            checkpoint = db.sync_checkpoint_get(kind_key)
            if checkpoint is not None:
                resumed_from_checkpoint = True

    for kind, ep in sources:
        if incremental_entries:
            # The monitor supplied the completed parent snapshots below.
            continue
        checkpoint = db.sync_checkpoint_get(kind)
        checkpoint_offset = int(checkpoint.get("offset") or 0) if checkpoint else 0
        if checkpoint_offset < 0:
            source_complete[kind] = True
            TASK_MGR.update(
                log_line=f"{kind}: list already complete at the checkpoint; not fetched again."
            )
            continue
        offset = max(0, checkpoint_offset)
        if offset:
            TASK_MGR.update(
                log_line=f"{kind}: resuming list fetch from offset {offset}."
            )
        page_num = 0
        while page_num < max_pages:
            TASK_MGR.raise_if_cancelled()
            page_num += 1
            TASK_MGR.update(
                message=(
                    f"Fetching {kind} list from TorBox Cloud (page {page_num},"
                    f" {len(discovered)} videos found)..."
                )
            )
            try:
                resp = meta_eng.HTTP_SESSION.get(
                    f"{TORBOX_API_BASE}/{ep}",
                    headers=headers,
                    params={"bypass_cache": "true", "offset": offset, "limit": page_size},
                    timeout=(8, 30),
                )
                if resp.status_code != 200:
                    detail = ""
                    try:
                        payload_err = resp.json()
                        detail = str(payload_err.get("detail") or payload_err.get("error") or "")
                    except Exception:
                        detail = (resp.text or "")[:180]
                    errors.append(f"{kind}: HTTP {resp.status_code} {detail}".strip())
                    TASK_MGR.update(log_line=f"Warning {kind}: HTTP {resp.status_code} {detail}".strip())
                    break

                payload = resp.json()
                if not isinstance(payload, dict) or "data" not in payload or payload.get("success") is False:
                    errors.append(f"{kind}: invalid or unsuccessful inventory response")
                    TASK_MGR.update(log_line=f"Warning {kind}: inventory response was not confirmed")
                    break
                data_list = payload.get("data")
                if isinstance(data_list, dict):
                    data_list = [data_list]
                if not isinstance(data_list, list):
                    errors.append(f"{kind}: unexpected response data format")
                    TASK_MGR.update(log_line=f"Warning {kind}: unexpected response data format")
                    break

                page_entries: List[Dict[str, Any]] = []
                for parent in data_list:
                    before = len(discovered)
                    _collect_parent_entries(
                        kind,
                        parent,
                        discovered,
                        skipped_items,
                        source_counts,
                        remote_inventory,
                    )
                    page_entries.extend(discovered[before:])
                if page_entries:
                    db.sync_pending_save(page_entries)

                if len(data_list) < page_size:
                    source_complete[kind] = True
                    db.sync_checkpoint_done(kind)
                    break
                offset += page_size
                db.sync_checkpoint_save(kind, offset)
            except Exception as exc:
                errors.append(f"{kind}: {exc}")
                TASK_MGR.update(log_line=f"Connection error ({kind}): {exc}")
                break
        if not source_complete[kind] and page_num >= max_pages:
            errors.append(f"{kind}: pagination limit reached; missing-item reconciliation skipped")

    all_sources_complete_before_resume = all(source_complete.values())
    if resumed_from_checkpoint:
        # A resumed run did not read every page, so it cannot prove that a
        # Library row is absent from TorBox. Never archive on partial evidence.
        for kind_key in source_complete:
            source_complete[kind_key] = False
        seen_entry_keys = set()
        unique_entries: List[Dict[str, Any]] = []
        for entry in discovered:
            entry_key = (
                str(entry.get("kind") or ""),
                str(entry.get("item_id") or ""),
                str(entry.get("file_id") or ""),
            )
            if entry_key in seen_entry_keys:
                continue
            seen_entry_keys.add(entry_key)
            unique_entries.append(entry)
        discovered = unique_entries

    # The monitor already fetched the completed parent response. Reuse it for
    # auto-add instead of downloading every page of every TorBox inventory.
    # This mode deliberately skips reconciliation; the full Sync Cloud action
    # remains responsible for finding external additions and missing files.
    if incremental_entries:
        discovered.clear()
        skipped_items.clear()
        source_counts = {"torrent": 0, "usenet": 0, "webdl": 0}
        remote_inventory = {"torrent": {}, "usenet": {}, "webdl": {}}
        source_complete = {kind: False for kind in remote_inventory}
        valid_incremental = True
        for entry in incremental_entries:
            kind = str(entry.get("kind") or "").strip().lower()
            parent = entry.get("_remote")
            if kind not in remote_inventory or not isinstance(parent, dict):
                valid_incremental = False
                break
            # A completed parent without either an expanded file list or a
            # top-level file cannot be imported safely; let the full sync
            # obtain the authoritative inventory instead.
            parent_name = parent.get("short_name") or parent.get("name") or ""
            if not isinstance(parent.get("files"), list) and not (
                parent.get("short_name")
                or _is_video_file(os.path.basename(str(parent_name)))
            ):
                valid_incremental = False
                break
            before = len(discovered)
            if not _collect_parent_entries(
                kind,
                parent,
                discovered,
                skipped_items,
                source_counts,
                remote_inventory,
            ):
                valid_incremental = False
                break
            for child in discovered[before:]:
                child["replace_media_id"] = entry.get("replace_media_id")
        if not valid_incremental:
            TASK_MGR.update(
                log_line="Incremental auto-add snapshot incomplete; falling back to full sync."
            )
            return _run_cloud_sync(
                run_id, None, check_subtitles, preserve_missing,
                refresh_existing,
            )
        else:
            TASK_MGR.update(
                message=f"Incremental auto-add: {len(discovered)} completed video file(s)..."
            )

    if skipped_items:
        for skip_key, skip_info in skipped_items.items():
            TORBOX_MONITOR.set_library_progress(skip_key, "skipped", skip_info["message"])
        TASK_MGR.update(
            log_line=(
                f"Skipping {len(skipped_items)} items without supported video files: "
                + "; ".join(info["title"] for info in skipped_items.values())[:300]
            )
        )

    # Capture the checked total before incremental no-op entries are filtered out
    # so the summary still reports everything the auto-import inspected.
    checked_count = len(discovered)
    TASK_MGR.update(
        stage="Preparing", total=0, current=0,
        message=f"Checking {checked_count} videos against the library..."
    )
    imported_pairs: List[Any] = []
    poster_updates: List[Any] = []
    already_done_count = 0
    fast_skipped_existing = 0
    if discovered:
        with db.get_connection() as conn:
            for entry in discovered:
                ukey = f"torbox:{entry['kind']}:{entry['item_id']}:{entry['file_id']}"
                existing = conn.execute(
                    "SELECT id, has_metadata, content_category, source_type, torbox_kind, "
                    "torbox_item_id, torbox_file_id, parent_name, file_name, file_size, "
                    "cloud_relative_path FROM media_items WHERE unique_key = ?",
                    (ukey,),
                ).fetchone()
                entry["is_new_import"] = existing is None
                entry["_existing_row"] = (
                    dict(existing)
                    if existing is not None and hasattr(existing, "keys")
                    else None
                )
        if incremental_entries:
            # ST-4: auto-import after a full sync is a no-op for entries already
            # in the Library unless the monitor explicitly replaces an item.
            pending_entries = []
            for entry in discovered:
                if not entry.get("is_new_import") and not entry.get("replace_media_id"):
                    already_done_count += 1
                    TORBOX_MONITOR.set_library_progress(
                        f"{entry['kind']}:{entry['item_id']}",
                        "auto_add",
                        "Already imported by an earlier sync; skipped.",
                        "ok",
                    )
                    continue
                pending_entries.append(entry)
            if already_done_count:
                TASK_MGR.update(
                    log_line=(
                        f"Auto-import skipped {already_done_count} item(s) already in the Library; "
                        "no upsert or provider work was performed."
                    )
                )
            discovered = pending_entries
        elif not refresh_existing:
            # Full Sync Cloud still walks the complete TorBox inventory above so
            # Reconcile can archive missing files, but unchanged existing rows
            # would only be rewritten in place by upsert_media_item (with a full
            # series-consolidation scan per row). Keep new, replaced, drifted and
            # non-preserved rows on the regular Import path.
            pending_entries = []
            for entry in discovered:
                if (
                    not entry.get("is_new_import")
                    and not entry.get("replace_media_id")
                    and _existing_import_is_unchanged(entry, entry.get("_existing_row"))
                ):
                    fast_skipped_existing += 1
                    continue
                pending_entries.append(entry)
            discovered = pending_entries
            if fast_skipped_existing:
                TASK_MGR.update(
                    log_line=(
                        f"Import skipped {fast_skipped_existing} unchanged existing Library "
                        "item(s); no upsert or provider work was performed."
                    )
                )
        for entry in discovered:
            entry.pop("_existing_row", None)
        _cache_import_hint_posters(discovered)
        # External provider cover lookups are reserved for explicit enrichment.
    tracked_keys = {f"{entry['kind']}:{entry['item_id']}" for entry in discovered}
    if tracked_keys:
        TORBOX_MONITOR.set_library_progress(
            tracked_keys, "importing", "Importing to the TorBox Media Hub Library…"
        )
    TASK_MGR.update(stage="Import", current=0, total=len(discovered), message="Saving videos to the library...")
    with db.get_connection() as conn:
        for idx, entry in enumerate(discovered, start=1):
            if idx % 25 == 1:
                TASK_MGR.raise_if_cancelled()
            ukey = f"torbox:{entry['kind']}:{entry['item_id']}:{entry['file_id']}"
            media_payload: Dict[str, Any] = {
                "unique_key": ukey,
                "source_type": "cloud",
                "torbox_kind": entry["kind"],
                "torbox_item_id": entry["item_id"],
                "torbox_file_id": entry["file_id"],
                "parent_name": entry["parent_name"],
                "file_name": entry["file_name"],
                "file_size": entry["file_size"],
                "title": entry["file_name"],
                "content_category": entry.get("content_category") or "uncategorized",
                "poster_url": entry.get("poster_url") or None,
            }
            media_payload = normalize_media_entry_payload(
                media_payload,
                hint_metadata=entry.get("hint_metadata") or {},
                series_hint=entry.get("series_hint"),
                is_new=bool(entry["is_new_import"]),
            )
            from promo_ad_detector import detect_promo_ad_video

            promo_reason = detect_promo_ad_video(
                entry["file_name"],
                file_size=int(entry.get("file_size") or 0),
                parent_name=entry.get("parent_name") or "",
            )
            if promo_reason:
                db.upsert_promo_ad_candidate(media_payload, promo_reason, conn=conn)
                continue

            mid = db.upsert_media_item(media_payload, conn=conn)
            # Backfill only when TorBox supplies a path, without altering the
            # local file path or existing identity.
            relative_path = entry.get("relative_path") or ""
            if "/" in relative_path or chr(92) in relative_path:
                conn.execute("UPDATE media_items SET cloud_relative_path=? WHERE id=?", (relative_path, mid))
            if entry.get("poster_state"):
                poster_updates.append((mid, dict(entry["poster_state"]), entry.get("poster_url") or ""))
            imported_pairs.append((mid, entry))
            if idx % 25 == 0 or idx == len(discovered):
                TASK_MGR.update(current=idx, message="Saving videos to the library...")
            if idx % 100 == 0:
                conn.commit()
        # Re-evaluate grouping after all paths have been recorded.
        db.consolidate_series_groups(conn)
        conn.commit()

    # Full Sync Cloud only: remember new outside-app imports until the automatic
    # enrich -> subtitle follow-on completes. Incremental auto-add never queues
    # or triggers this follow-on. A cancellation below or a failed chain leaves
    # the ids queued for the next full inventory.
    if not incremental_entries:
        pending_new_ids = [
            int(mid) for mid, entry in imported_pairs if entry.get("is_new_import")
        ]
        if pending_new_ids:
            try:
                db.add_inventory_followup_pending_ids(pending_new_ids)
            except Exception as exc:
                logger.warning(
                    "Could not queue new cloud imports for automatic follow-on: %s",
                    type(exc).__name__,
                )
                errors.append("New videos could not be queued for automatic enrichment.")

    TASK_MGR.raise_if_cancelled()
    TASK_MGR.update(stage="Reconcile", message="Checking covers and cloud availability...")
    # Poster state lives in its own transaction: the row above must be committed
    # before the poster writer can see it, but all updates share one commit.
    if poster_updates:
        with db.get_connection() as conn:
            for mid, poster_state, poster_url in poster_updates:
                try:
                    db.update_media_poster_state(
                        mid,
                        poster_url=poster_url or None,
                        local_poster_path=poster_state.get("local_poster_path"),
                        status=poster_state.get("status") or "missing",
                        error=poster_state.get("error"),
                        source=poster_state.get("source") or None,
                        replace_url=bool(poster_state.get("local_poster_path")),
                        conn=conn,
                    )
                except Exception as poster_exc:
                    logger.warning(
                        "Import poster promise failed: media_id=%s error=%s",
                        mid, type(poster_exc).__name__,
                    )
            conn.commit()

    # Reconcile only provider kinds whose complete paginated inventory was
    # fetched successfully. A parent download still in progress is preserved;
    # file-level removal is inferred only from a finished, explicit file list.
    missing_cloud_ids: List[int] = []
    with db.get_connection() as conn:
        cloud_rows = conn.execute(
            "SELECT id, torbox_kind, torbox_item_id, torbox_file_id "
            "FROM media_items WHERE source_type = 'cloud'"
        ).fetchall()
    for row in cloud_rows:
        kind = str(row["torbox_kind"] or "").strip().lower()
        if not source_complete.get(kind):
            continue
        item_id = str(row["torbox_item_id"] or "").strip()
        parent = remote_inventory.get(kind, {}).get(item_id)
        if not parent or not parent.get("present"):
            missing_cloud_ids.append(int(row["id"]))
            continue
        if not parent.get("finished"):
            continue
        if parent.get("file_inventory_complete"):
            file_id = str(row["torbox_file_id"] or "0").strip()
            if file_id not in parent.get("file_ids", set()):
                missing_cloud_ids.append(int(row["id"]))

    TASK_MGR.update(
        message=("Preserving missing cloud library items..." if preserve_missing else
                 f"Archiving {len(missing_cloud_ids)} cloud Library item(s) missing from TorBox...")
    )
    archived_missing_cloud = 0 if preserve_missing else db.archive_media_items(
        missing_cloud_ids, reason="missing_cloud_file"
    )
    if archived_missing_cloud:
        invalidate_library_index()

    # Re-classify newly imported items with the file name and parent folder
    # available. Existing Library rows stay skipped so Sync Cloud remains an
    # inventory operation; ``refresh_existing`` opts into re-inspecting old rows
    # while manual classification locks are still respected.
    new_import_targets = [
        (mid, entry)
        for mid, entry in imported_pairs
        if entry.get("is_new_import")
    ]
    existing_targets = [
        (mid, entry)
        for mid, entry in imported_pairs
        if not entry.get("is_new_import")
    ]
    classify_targets = new_import_targets + (existing_targets if refresh_existing else [])
    TASK_MGR.update(stage="Classify", message="Checking video categories...", total=len(classify_targets))
    learned_rules = db.get_learned_classification_rules(limit=500)
    with db.get_connection() as classify_conn:
        for done, (mid, entry) in enumerate(classify_targets):
            TASK_MGR.update(current=done)
            if done % 25 == 0:
                TASK_MGR.raise_if_cancelled()
            hint_metadata = entry.get("hint_metadata") or {}
            declared_category = source_category(hint_metadata.get("_roxxySource") or "")
            if declared_category:
                # Manifest provenance saves through its own connection. Commit
                # any classification writes still held by the shared
                # connection first, otherwise SQLite blocks that second writer
                # on the same thread's write lock until busy_timeout expires.
                classify_conn.commit()
                current_item = db.get_media_item(mid) or {"id": mid}
                saved_item = _apply_roxxy_manifest_provenance(current_item, hint_metadata)
                entry["content_category"] = saved_item.get("content_category") or declared_category
                continue
            source_cat = str(entry.get("content_category") or "").strip().lower()
            if source_cat in db.VALID_CATEGORIES and source_cat != "uncategorized":
                # Source category from Discovery/addon is authoritative; preserve it
                # instead of letting filename heuristics re-file Donghua/Anime/Movies.
                # Applies per downloaded file, including hints without metadata.
                try:
                    norm = str(hint_metadata.get("name") or "").strip()[:300]
                    verdict = {
                        "classification_status": "classified",
                        "detected_category": source_cat,
                        "normalized_title": norm or (entry.get("file_name") or ""),
                        "classification_method": f"discovery_source_{source_cat}",
                        "category_confidence": 100,
                        "signals": [f"discovery_source:{source_cat}"],
                        "classifier_version": class_eng.CLASSIFIER_VERSION,
                    }
                    saved_item = db.save_classification_result(
                        mid,
                        verdict,
                        changed_by="discovery_source",
                        note=f"Discovery source category ({source_cat}) is authoritative.",
                        conn=classify_conn,
                    )
                    if saved_item and saved_item.get("content_category"):
                        entry["content_category"] = saved_item["content_category"]
                except Exception as exc:
                    logger.warning(
                        "Source category classification failed: media_id=%s category=%s error=%s",
                        mid, source_cat, type(exc).__name__,
                    )
                continue
            # Per downloaded file: no upload hint still receives a deterministic
            # filename/parent classification instead of staying uncategorized.
            verdict = _classify_import_hint(
                hint_metadata,
                entry.get("file_name") or "",
                entry.get("parent_name") or "",
                learned_rules=learned_rules,
            )
            if verdict.get("classification_status") not in ("classified", "needs_review"):
                continue
            verdict = _guard_adult_reclassification(
                {"content_category": entry.get("content_category") or "uncategorized"},
                verdict,
                source=hint_metadata.get("_roxxySource") or "",
            )
            try:
                saved_item = db.save_classification_result(
                    mid,
                    verdict,
                    changed_by="import_auto",
                    note="TorBox import classification",
                    conn=classify_conn,
                )
            except PermissionError:
                continue
            if saved_item and saved_item.get("content_category"):
                entry["content_category"] = saved_item["content_category"]
        classify_conn.commit()


    # Apply provided covers/subtitles and perform the per-item supplied check
    # for newly imported videos, plus old items when ``refresh_existing`` is on.
    # Heavy HTTP stream ffprobe / provider enrichment / subtitle search belong
    # to explicit Retry cloud inspection, Enrich metadata, and Search subtitles.
    provided_targets = classify_targets
    if provided_targets:
        finalized: Dict[str, str] = {}
        settings = db.get_settings()
        subtitle_prefs = db.get_subtitle_preferences()
        torbox_sub_index = {}
        for _, entry in provided_targets:
            files = entry.get("supplied_files") or []
            torbox_sub_index[(entry["kind"], str(entry["item_id"]))] = [
                {"file_name": file["name"], "file_id": file["file_id"]}
                for file in files if os.path.splitext(file["name"])[1].lower() in builtin.SUBTITLE_EXTENSIONS
            ]
        stage = "Inspecting cloud files"
        TASK_MGR.update(stage=stage, current=0, total=len(provided_targets),
                        message="Checking supplied metadata, artwork and subtitles for new videos...")
        TASK_MGR.begin_builtin_progress(len(provided_targets))
        def inspect_cloud(pair):
            mid, entry = pair
            item = db.get_media_item(mid) or {}
            result = {"status": "complete", "streams": [], "subtitles": [], "artwork": [], "metadata": {}}
            supplied = builtin.supplied_files(entry.get("file_name") or "", entry.get("supplied_files") or [], entry.get("relative_path"))
            result["metadata_sidecars"] = []
            for row in supplied["metadata"]:
                content = builtin.fetch_torbox_file(item, row["file_id"], settings.get("torbox_api_key", ""))
                parsed = builtin.parse_nfo_bytes(content) if content is not None else {"status": "unavailable"}
                result["metadata_sidecars"].append(dict(row, source="torbox_sidecar", **parsed))
            result.setdefault("subtitles", []).extend(dict(row, source="torbox_sidecar") for row in supplied["subtitles"])
            result.setdefault("artwork", []).extend(dict(row, source="torbox_sidecar") for row in supplied["artwork"])
            if not item.get("has_poster") and result["artwork"]:
                builtin.cache_supplied_artwork(mid, item, result, None, settings.get("torbox_api_key", ""))
            return result
        pool = ThreadPoolExecutor(max_workers=4)
        futures = [pool.submit(inspect_cloud, pair) for pair in provided_targets]
        try:
            inspections = []
            for done, future in enumerate(futures, start=1):
                TASK_MGR.raise_if_cancelled()
                result = future.result()
                inspections.append(result)
                TASK_MGR.record_builtin_inspection(result)
                TASK_MGR.update(current=done)
        except BaseException:
            for future in futures:
                future.cancel()
            pool.shutdown(wait=False, cancel_futures=True)
            raise
        else:
            pool.shutdown(wait=True)
        TASK_MGR.update(stage="Saving inspection results", current=0, total=len(provided_targets),
                        message="Saving built-in inspection results...")
        for done, ((mid, entry), inspection) in enumerate(zip(provided_targets, inspections)):
            TASK_MGR.update(current=done)
            if done % 25 == 0:
                TASK_MGR.raise_if_cancelled()
            key = f"{entry['kind']}:{entry['item_id']}"
            source_label = entry.get("origin") or "Import TorBox"
            item = None
            try:
                item = db.get_media_item(mid) or {}
            except Exception:
                item = {}
            builtin.save_result(mid, inspection)
            if inspection.get("status") != "complete":
                errors.append("Some cloud media could not be inspected.")
            if any(row.get("status") != "complete" for row in inspection.get("metadata_sidecars", [])):
                errors.append("Some supplied metadata files could not be read.")
            metadata_source = str(item.get("metadata_source") or entry.get("metadata_source") or "")
            category = str(item.get("content_category") or entry.get("content_category") or "")
            _report_library_stage(
                mid, key,
                "metadata",
                ("Metadata from supplied file inspected." if inspection.get("metadata") else
                 (f"Metadata {metadata_source.upper()} saved." if metadata_source else "No supplied metadata found from download source.")),
                "ok" if metadata_source or inspection.get("metadata") else "warn",
            )
            logger.info(
                "Auto-import metadata: media_id=%s origin=%s category=%s metadata_source=%s hints=%s",
                mid, source_label, category or "uncategorized", metadata_source or "none",
                "yes" if entry.get("hint_metadata") else "no",
            )
            _report_library_stage(
                mid, key, "classification",
                f"Category: {category or 'not determined'}.",
                "ok" if category else "warn",
            )
            cover_ok = bool((db.get_media_item(mid) or {}).get("has_poster"))
            if inspection.get("artwork") and not cover_ok:
                errors.append("Some supplied covers could not be displayed.")
            promise = entry.get("poster_promise") if isinstance(entry.get("poster_promise"), dict) else {}
            if not cover_ok and promise.get("url"):
                # The promise named a cover that could not be stored: keep the
                # failure explicit so the Library card can retry it.
                try:
                    db.update_media_poster_state(
                        mid,
                        status="missing",
                        error="Cover promise failed at import.",
                        source=str(promise.get("source") or "") or None,
                    )
                except Exception as poster_exc:
                    logger.warning(
                        "Import poster state failed: media_id=%s error=%s",
                        mid, type(poster_exc).__name__,
                    )
            _report_library_stage(
                mid, key, "cover",
                "Cover found." if cover_ok else "No supplied cover found.",
                "ok" if cover_ok else "warn",
            )
            subtitle_note = ""
            if check_subtitles:
                TASK_MGR.update(message="Library saved. Checking embedded and supplied subtitles...")
                _report_library_stage(
                    mid, key, "subtitle",
                    "Checking embedded and supplied subtitles…",
                    "run",
                )
                try:
                    item = db.get_media_item(mid) or item or {}
                    existing_tracks = [row for row in db.get_media_subtitles(mid) if row.get("verified")]
                    existing_languages = {row["language"] for row in existing_tracks}
                    existing_kinds = {(row["language"], row.get("track_kind") or "full", row.get("subtitle_path")) for row in existing_tracks}
                    for track in builtin.compatible_tracks(inspection):
                        identity = (track["language"], track.get("track_kind") or "full", track.get("subtitle_path"))
                        if identity in existing_kinds:
                            continue
                        db.upsert_media_subtitle(mid, track["language"], track["subtitle_path"], track["subtitle_source"],
                                                 is_embedded=track.get("is_embedded", False),
                                                 stream_index=track.get("stream_index"), verified=True,
                                                 track_kind=track.get("track_kind", "full"), preserve_existing=True)
                        existing_languages.add(track["language"])
                        existing_kinds.add(identity)
                    for language in ("en", "id"):
                        if language in existing_languages:
                            continue
                        found = sub_eng.download_torbox_cloud_subtitle_from_index(item, settings.get("torbox_api_key", ""), torbox_sub_index, language)
                        if found:
                            db.upsert_media_subtitle(mid, language, found[0], "torbox_sidecar",
                                                     verified=True, preserve_existing=True)
                    subtitle_note = "Supplied subtitles checked."
                except Exception as sub_exc:
                    logger.warning("Auto-import subtitle processing failed: media_id=%s error=%s", mid, type(sub_exc).__name__)
                    subtitle_note = "Supplied subtitle check failed."
                    errors.append("Some supplied subtitles could not be inspected.")
            elif category == "indo":
                subtitle_note = "subtitles skipped (Indo content)"
            elif category == "indo_movie":
                subtitle_note = subtitle_note or "subtitles follow the Roxxy manifest"
            elif not subtitle_note:
                subtitle_note = "Source subtitle check skipped."
            item = db.get_media_item(mid) or item or {}
            subtitle_rows = db.get_media_subtitles(mid)
            subtitle_languages = sorted({str(row.get("language") or "") for row in subtitle_rows if row.get("language")})
            if subtitle_languages:
                subtitle_note = "subtitles: " + "+".join(language.upper() for language in subtitle_languages)
            elif not subtitle_note:
                subtitle_note = "subtitles not found yet"
            _report_library_stage(
                mid, key, "subtitle",
                "Subtitle " + "+".join(language.upper() for language in subtitle_languages) + " available."
                if subtitle_languages else subtitle_note,
                "ok" if subtitle_languages else ("warn" if check_subtitles else "skipped"),
            )
            import_notes = [
                f"source: {source_label}",
                f"metadata: {metadata_source or 'none yet'}",
                "cover saved" if cover_ok else "cover not available",
                subtitle_note,
            ]
            finalized[key] = subtitle_note
            _report_library_stage(
                mid, key,
                "auto_add",
                "Registered in Library · " + " · ".join(import_notes) + ".",
                "ok",
            )
        leftover = tracked_keys - set(finalized)
        if leftover:
            for leftover_key in leftover:
                # There is no media id for a leftover monitor key here, so it
                # remains a live-only status; persisted auto_add was already
                # recorded by upsert_media_item for imported rows.
                TORBOX_MONITOR.set_library_progress(
                    leftover_key,
                    "auto_add",
                    "Registered in Library (no extra subtitles).",
                    "ok",
                )

    auto_inventory_note = ""
    # Naming & Classification is deterministic, local-only and provider-free,
    # so every successful inventory runs it, including an incremental Sync
    # Cloud. Only the Enrich Metadata -> Search Subtitles follow-on stays
    # limited to a full sync's newly discovered outside-app imports.
    classification_ok = False
    if not TASK_MGR.cancellation_requested():
        try:
            _run_classification_pass()
            classification_ok = True
        except Exception as exc:
            logger.warning("Cloud sync classification phase failed: %s", type(exc).__name__)
            errors.append("Some videos could not be classified.")
    if (
        classification_ok
        and not incremental_entries
        and not TASK_MGR.cancellation_requested()
    ):
        new_external_ids = [int(mid) for mid, _entry in new_import_targets]
        auto_result = _inventory_post_enrichment(new_external_ids)
        if auto_result.get("summary"):
            auto_inventory_note = " " + str(auto_result["summary"])

    TASK_MGR.update(stage="Finalizing", message="Saving the sync report...")
    new_count = len(new_import_targets)
    existing_count = len(existing_targets) + fast_skipped_existing
    if incremental_entries:
        counts_text = f"{new_count} new, {already_done_count} already imported skipped"
    elif refresh_existing:
        counts_text = f"{new_count} new, {existing_count} existing refreshed"
    else:
        counts_text = f"{new_count} new, {existing_count} existing skipped"
    needs_reclassify_count = db.count_needs_reclassify()
    summary = (
        f"TorBox sync completed: {checked_count} video files checked "
        f"({counts_text}; Torrent {source_counts['torrent']}, Usenet {source_counts['usenet']}, "
        f"WebDL {source_counts['webdl']}); "
        f"{archived_missing_cloud} missing Library item(s) archived to history."
        f"{auto_inventory_note}"
    )
    if needs_reclassify_count:
        TASK_MGR.update(
            log_line=(
                f"{needs_reclassify_count} item(s) need reclassification with the "
                f"active classifier. Run Reclassify pending."
            )
        )
        summary += (
            f" {needs_reclassify_count} item(s) need reclassification; "
            "run Reclassify pending."
        )
    if provided_targets and not check_subtitles:
        summary += " Source subtitle check skipped. Run Search subtitles in Download monitor when ready."
    if resumed_from_checkpoint:
        summary += " Resumed from a previous sync checkpoint."
    if errors:
        summary += " Warnings: " + " | ".join(errors[:3])
    if skipped_items:
        summary += (
            f" {len(skipped_items)} completed item(s) skipped: no supported video file"
            f" ({', '.join(info['title'] for info in list(skipped_items.values())[:3])})."
        )
    if (
        not incremental_entries
        and not errors
        and all_sources_complete_before_resume
    ):
        # Inventory and import both finished; a future sync must start clean.
        db.sync_checkpoint_clear()
    db.sync_run_finish(
        run_id,
        "completed" if not errors else "warning",
        discovered=checked_count,
        source_counts=source_counts,
        skipped=len(skipped_items),
        archived=archived_missing_cloud,
        resumed=resumed_from_checkpoint,
        errors=errors,
        summary=summary,
    )
    TASK_MGR.finish(summary)
    return {
        "skipped": skipped_items,
        "already_done": already_done_count,
        "needs_reclassify_count": needs_reclassify_count,
        "refresh_existing": bool(refresh_existing),
    }
