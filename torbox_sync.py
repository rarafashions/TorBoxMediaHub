"""TorBox cloud inventory sync: import completed files into the Library."""

import logging
import os
from typing import Any, Dict, List, Optional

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
)
from library_workers import _enrich_ids_internal, _is_video_file
from roxxy_download_engine import attach_provided_subtitles, cache_library_poster
from roxxy_module import invalidate_library_index, source_category
from task_state import TASK_MGR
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
    detail = ", ".join(extensions[:5]) if extensions else "tanpa ekstensi"
    title = (parent_title or "").strip() or "item TorBox"
    if ".exe" in extensions:
        return f"Tidak diimpor: hanya ada file executable (.exe), bukan video - {title}."
    return f"Tidak diimpor: tidak ada file video didukung ({detail}) - {title}."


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
            "file_size": fsize,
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
    for entry in pending:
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


def _sync_torbox_cloud_worker(
    auto_enrich: bool = False,
    incremental_entries: Optional[List[Dict[str, Any]]] = None,
    _run_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Import completed video files from TorBox Torrents, Usenet and Web Downloads."""
    settings = db.get_settings()
    api_key = (settings.get("torbox_api_key") or "").strip()
    if not api_key:
        run_id = db.sync_run_start(incremental=bool(incremental_entries))
        db.sync_run_finish(
            run_id, "failed",
            errors=["TorBox API Key is not configured in Settings."],
            summary="Failed: TorBox API Key is not configured in Settings.",
        )
        TASK_MGR.finish("Failed: TorBox API Key is not configured in Settings.")
        return {"skipped": {}}

    run_id = _run_id or db.sync_run_start(incremental=bool(incremental_entries))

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
                    f"Melanjutkan sync dari checkpoint: {len(staged)} file video"
                    " yang sudah ditemukan dimuat ulang."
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
                log_line=f"{kind}: daftar sudah lengkap di checkpoint; tidak diambil ulang."
            )
            continue
        offset = max(0, checkpoint_offset)
        if offset:
            TASK_MGR.update(
                log_line=f"{kind}: melanjutkan pengambilan daftar dari offset {offset}."
            )
        page_num = 0
        while page_num < max_pages:
            page_num += 1
            TASK_MGR.update(
                message=(
                    f"Fetching {kind} list from TorBox Cloud (page {page_num},"
                    f" {len(discovered)} video ditemukan)..."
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
        if not valid_incremental:
            TASK_MGR.update(
                log_line="Incremental auto-add snapshot incomplete; falling back to full sync."
            )
            return _sync_torbox_cloud_worker(auto_enrich=auto_enrich, _run_id=run_id)
        else:
            TASK_MGR.update(
                message=f"Incremental auto-add: {len(discovered)} completed video file(s)..."
            )

    if skipped_items:
        for skip_key, skip_info in skipped_items.items():
            TORBOX_MONITOR.set_library_progress(skip_key, "skipped", skip_info["message"])
        TASK_MGR.update(
            log_line=(
                f"Melewati {len(skipped_items)} item tanpa file video didukung: "
                + "; ".join(info["title"] for info in skipped_items.values())[:300]
            )
        )

    TASK_MGR.update(
        total=len(discovered),
        current=0,
        message=f"Saving {len(discovered)} completed video files to database..."
    )
    tracked_keys = {f"{entry['kind']}:{entry['item_id']}" for entry in discovered}
    if tracked_keys:
        TORBOX_MONITOR.set_library_progress(
            tracked_keys, "importing", "Mengimpor ke Library TorBox Media Hub…"
        )
    new_or_updated_ids: List[int] = []
    poster_updates: List[Any] = []
    if discovered:
        with db.get_connection() as conn:
            for entry in discovered:
                ukey = f"torbox:{entry['kind']}:{entry['item_id']}:{entry['file_id']}"
                existing = conn.execute(
                    "SELECT id FROM media_items WHERE unique_key = ?",
                    (ukey,),
                ).fetchone()
                entry["is_new_import"] = existing is None
        # Network work happens before the write transaction is opened.
        _resolve_import_posters(discovered)
    with db.get_connection() as conn:
        for idx, entry in enumerate(discovered, start=1):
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
            hint_fields = _import_hint_media_payload(entry.get("hint_metadata") or {})
            if hint_fields:
                media_payload.update(hint_fields)
            _apply_series_hint(media_payload, entry.get("series_hint"))
            mid = db.upsert_media_item(media_payload, conn=conn)
            if entry.get("poster_state"):
                poster_updates.append((mid, dict(entry["poster_state"]), entry.get("poster_url") or ""))
            new_or_updated_ids.append(mid)
            if idx % 25 == 0 or idx == len(discovered):
                TASK_MGR.update(current=idx, message=f"Syncing Cloud ({idx}/{len(discovered)})...")
        conn.commit()

    # Poster state lives in its own transaction: the row above must be committed
    # before the poster writer can see it.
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
            )
        except Exception as poster_exc:
            logger.warning(
                "Import poster promise failed: media_id=%s error=%s",
                mid, type(poster_exc).__name__,
            )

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
        message=f"Archiving {len(missing_cloud_ids)} cloud Library item(s) missing from TorBox..."
    )
    archived_missing_cloud = db.archive_media_items(
        missing_cloud_ids, reason="missing_cloud_file"
    )
    if archived_missing_cloud:
        invalidate_library_index()

    # Re-classify imported items with the file name and parent folder available.
    # The add-time hint only sees the provider title, so this second pass can
    # recover regional evidence that is stored on the TorBox entry itself.
    for mid, entry in zip(new_or_updated_ids, discovered):
        hint_metadata = entry.get("hint_metadata") or {}
        declared_category = source_category(hint_metadata.get("_roxxySource") or "")
        if declared_category:
            current_item = db.get_media_item(mid) or {"id": mid}
            saved_item = _apply_roxxy_manifest_provenance(current_item, hint_metadata)
            entry["content_category"] = saved_item.get("content_category") or declared_category
            continue
        if not hint_metadata:
            continue
        verdict = _classify_import_hint(
            hint_metadata,
            entry.get("file_name") or "",
            entry.get("parent_name") or "",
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
            )
        except PermissionError:
            continue
        if saved_item and saved_item.get("content_category"):
            entry["content_category"] = saved_item["content_category"]

    if auto_enrich and new_or_updated_ids:
        non_indo_ids = [mid for mid, entry in zip(new_or_updated_ids, discovered)
                        if (entry.get("content_category") or "") != "indo"]
        if non_indo_ids:
            _enrich_ids_internal(non_indo_ids, force=False)

    # Apply provided covers/subtitles and perform the per-item subtitle check for
    # newly imported videos. The bulk Enrich and Fetch Subtitles buttons remain
    # explicit user actions; this path never re-enriches the existing library.
    provided_targets = [
        (mid, entry) for mid, entry in zip(new_or_updated_ids, discovered)
        if entry.get("is_new_import")
    ]
    if provided_targets:
        finalized: Dict[str, str] = {}
        settings = db.get_settings()
        subtitle_prefs = db.get_subtitle_preferences()
        torbox_sub_index: Optional[Dict[str, Any]] = None
        for mid, entry in provided_targets:
            key = f"{entry['kind']}:{entry['item_id']}"
            source_label = entry.get("origin") or "Import TorBox"
            item = None
            try:
                item = db.get_media_item(mid) or {}
            except Exception:
                item = {}
            metadata_source = str(item.get("metadata_source") or entry.get("metadata_source") or "")
            category = str(item.get("content_category") or entry.get("content_category") or "")
            _report_library_stage(
                mid, key,
                "metadata",
                f"Metadata {metadata_source.upper()} tersimpan." if metadata_source else "Metadata belum tersedia; Enrich Meta bisa dijalankan manual.",
                "ok" if metadata_source else "warn",
            )
            logger.info(
                "Auto-import metadata: media_id=%s origin=%s category=%s metadata_source=%s hints=%s",
                mid, source_label, category or "uncategorized", metadata_source or "none",
                "yes" if entry.get("hint_metadata") else "no",
            )
            if entry.get("hint_metadata"):
                _report_library_stage(
                    mid, key, "classification",
                    f"Kategori: {category or 'belum ditentukan'}.",
                    "ok" if category else "warn",
                )
            if item.get("poster_url"):
                _report_library_stage(
                    mid, key, "cover",
                    f"Menyimpan cover {metadata_source.upper() or source_label}…",
                    "run",
                )
                try:
                    cache_library_poster(mid, item)
                except Exception as poster_exc:
                    logger.warning("Auto-import poster failed: media_id=%s error=%s", mid, type(poster_exc).__name__)
            cover_ok = bool((db.get_media_item(mid) or {}).get("local_poster_path"))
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
                "Cover tersimpan." if cover_ok else "Cover belum tersedia.",
                "ok" if cover_ok else "warn",
            )
            subtitle_note = ""
            if entry.get("hint_subtitles"):
                if category == "indo":
                    subtitle_note = "subtitle Indonesia dilewati"
                else:
                    try:
                        langs = attach_provided_subtitles(mid, item or {}, entry["hint_subtitles"])
                        subtitle_note = (
                            "subtitle Roxxy: " + "+".join(sorted(set(langs)))
                            if langs else "subtitle Roxxy tidak tersedia"
                        )
                    except Exception as sub_exc:
                        logger.warning("Auto-import Roxxy subtitles failed: media_id=%s error=%s", mid, type(sub_exc).__name__)
                        subtitle_note = "subtitle gagal diproses"
            if category not in ("indo", "indo_movie"):
                _report_library_stage(
                    mid, key, "subtitle",
                    "Memeriksa subtitle tertanam dan melengkapi EN/ID yang belum ada…",
                    "run",
                )
                try:
                    item = db.get_media_item(mid) or item or {}
                    if item.get("source_type") == "cloud" and settings.get("torbox_api_key") and torbox_sub_index is None:
                        torbox_sub_index = sub_eng.build_torbox_subtitle_index(settings["torbox_api_key"])
                    sub_result = _process_import_subtitles(
                        mid,
                        item,
                        settings,
                        indonesian_enabled=subtitle_prefs.get("indonesian_enabled", True),
                        torbox_sub_index=torbox_sub_index,
                    )
                    subtitle_note = sub_result.get("message") or subtitle_note or "subtitle belum ditemukan"
                except Exception as sub_exc:
                    logger.warning("Auto-import subtitle processing failed: media_id=%s error=%s", mid, type(sub_exc).__name__)
                    subtitle_note = "pemeriksaan subtitle gagal; dapat dicoba lewat Fetch Subtitles"
            elif category == "indo":
                subtitle_note = "subtitle dilewati (konten Indo)"
            elif category == "indo_movie" and not subtitle_note:
                subtitle_note = "subtitle mengikuti manifest Roxxy"
            item = db.get_media_item(mid) or item or {}
            subtitle_rows = db.get_media_subtitles(mid)
            subtitle_languages = sorted({str(row.get("language") or "") for row in subtitle_rows if row.get("language")})
            if subtitle_languages:
                subtitle_note = "subtitle: " + "+".join(language.upper() for language in subtitle_languages)
            elif not subtitle_note:
                subtitle_note = "subtitle belum ditemukan"
            _report_library_stage(
                mid, key, "subtitle",
                "Subtitle " + "+".join(language.upper() for language in subtitle_languages) + " berhasil."
                if subtitle_languages else subtitle_note,
                "ok" if subtitle_languages else "warn",
            )
            import_notes = [
                f"sumber: {source_label}",
                f"metadata: {metadata_source or 'belum ada'}",
                "cover tersimpan" if cover_ok else "cover belum tersedia",
                subtitle_note,
            ]
            finalized[key] = subtitle_note
            _report_library_stage(
                mid, key,
                "auto_add",
                "Library terdaftar · " + " · ".join(import_notes) + ".",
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
                    "Library terdaftar (tanpa subtitle tambahan).",
                    "ok",
                )

    summary = (
        f"TorBox sync completed: {len(discovered)} video files processed "
        f"(Torrent {source_counts['torrent']}, Usenet {source_counts['usenet']}, "
        f"WebDL {source_counts['webdl']}); "
        f"{archived_missing_cloud} missing Library item(s) archived to history."
    )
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
        discovered=len(discovered),
        source_counts=source_counts,
        skipped=len(skipped_items),
        archived=archived_missing_cloud,
        resumed=resumed_from_checkpoint,
        errors=errors,
        summary=summary,
    )
    TASK_MGR.finish(summary)
    return {"skipped": skipped_items}
