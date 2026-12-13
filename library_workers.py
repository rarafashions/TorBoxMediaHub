"""Background workers for local scanning, classification, enrichment, and subtitles."""

import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Tuple

import classification_engine as class_eng
import database_manager as db
import dual_subtitle_engine as dual_subs
import metadata_engine as meta_eng
import subtitle_engine as sub_eng
from import_policy import (
    _JAV_FILENAME_ONLY_SOURCES,
    _guard_adult_reclassification,
    _preserve_evidence_backed_category,
    _reclassification_category_change_allowed,
    _unmatched_movie_should_be_adult,
)
from roxxy_module import invalidate_library_index
from task_state import TASK_MGR
from torbox_api import _attach_cloud_stream_for_probe

logger = logging.getLogger("app")


def set_logger(value: logging.Logger) -> None:
    """Use the Flask app logger so console/file routing stays unchanged."""
    global logger
    logger = value

VIDEO_EXTENSIONS = (".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".ts", ".m2ts")


def _is_video_file(filename: str) -> bool:
    return os.path.splitext(filename)[1].lower() in VIDEO_EXTENSIONS


def _normalized_local_path(path: Any) -> str:
    raw = str(path or "").strip()
    if not raw:
        return ""
    return os.path.normcase(os.path.abspath(os.path.normpath(raw)))


def _path_is_under_any_root(path: str, roots: List[str]) -> bool:
    candidate = _normalized_local_path(path)
    if not candidate:
        return False
    for root in roots:
        normalized_root = _normalized_local_path(root)
        try:
            if os.path.commonpath((candidate, normalized_root)) == normalized_root:
                return True
        except ValueError:
            continue
    return False


def _scan_local_folders_worker(auto_enrich: bool = False) -> None:
    settings = db.get_settings()
    try:
        paths = json.loads(settings.get("local_scan_paths") or "[]")
    except Exception:
        paths = []

    valid_dirs = [p for p in paths if p and os.path.isdir(p)]
    if not valid_dirs:
        TASK_MGR.finish("No available local folders configured; Library entries were preserved.")
        return

    found_files: List[str] = []
    completed_roots: List[str] = []
    scan_warnings: List[str] = [
        f"Configured folder unavailable; skipped reconciliation: {path}"
        for path in paths if path and not os.path.isdir(path)
    ]
    for root_dir in valid_dirs:
        TASK_MGR.update(message=f"Scanning directory: {root_dir}")
        walk_errors: List[str] = []

        def record_walk_error(exc: OSError) -> None:
            walk_errors.append(str(exc))

        for dirpath, _, filenames in os.walk(root_dir, onerror=record_walk_error):
            for fn in filenames:
                if _is_video_file(fn):
                    found_files.append(os.path.join(dirpath, fn))
        if walk_errors:
            scan_warnings.append(
                f"Folder scan incomplete; entries under {root_dir} were preserved ({walk_errors[0]})."
            )
        else:
            completed_roots.append(_normalized_local_path(root_dir))

    TASK_MGR.update(total=len(found_files), current=0, message=f"Found {len(found_files)} local videos...")
    ids: List[int] = []
    observed_paths: set[str] = set()

    with db.get_connection() as conn:
        for idx, fp in enumerate(found_files, start=1):
            norm_p = os.path.normpath(fp)
            if not os.path.isfile(norm_p):
                continue
            fn = os.path.basename(norm_p)
            parent_dir = os.path.basename(os.path.dirname(norm_p))
            try:
                fsize = os.path.getsize(norm_p)
            except OSError:
                fsize = 0

            probed_runtime = meta_eng.probe_video_duration_minutes(norm_p)
            sidecar = sub_eng.find_local_sidecar_subtitle(norm_p)
            payload: Dict[str, Any] = {
                "unique_key": f"local:{norm_p.lower()}",
                "source_type": "local",
                "parent_name": parent_dir,
                "file_name": fn,
                "file_path": norm_p,
                "file_size": fsize,
                "runtime": probed_runtime,
                "title": fn,
            }
            if sidecar:
                payload["has_subtitle"] = 1
                payload["subtitle_path"] = sidecar[0]
                payload["subtitle_lang"] = sidecar[1]
                payload["subtitle_source"] = "local_sidecar"

            mid = db.upsert_media_item(payload, conn=conn)
            ids.append(mid)
            observed_paths.add(_normalized_local_path(norm_p))
            if idx % 25 == 0 or idx == len(found_files):
                TASK_MGR.update(current=idx, message=f"Local Scan ({idx}/{len(found_files)}): {fn}")
        conn.commit()

    missing_local_ids: List[int] = []
    if completed_roots:
        with db.get_connection() as conn:
            local_rows = conn.execute(
                "SELECT id, file_path FROM media_items WHERE source_type = 'local'"
            ).fetchall()
        for row in local_rows:
            path = row["file_path"] or ""
            normalized = _normalized_local_path(path)
            if (
                normalized
                and normalized not in observed_paths
                and _path_is_under_any_root(path, completed_roots)
            ):
                missing_local_ids.append(int(row["id"]))

    TASK_MGR.update(message=f"Archiving {len(missing_local_ids)} missing local Library item(s)...")
    archived_missing_local = db.archive_media_items(
        missing_local_ids, reason="missing_local_file"
    )
    if archived_missing_local:
        invalidate_library_index()

    if auto_enrich and ids:
        _enrich_ids_internal(ids, force=False)

    summary = (
        f"Local scan completed: {len(ids)} files processed; "
        f"{archived_missing_local} missing Library item(s) archived to history."
    )
    if scan_warnings:
        summary += " Warnings: " + " | ".join(scan_warnings[:3])
    TASK_MGR.finish(summary)


def _classify_pending_worker() -> None:
    """Record a classifier verdict for rows whose category has no stored one.

    Import/enrich paths write ``content_category`` without touching the
    classification status, which left hundreds of rows permanently "pending".
    This pass persists the verdict for every candidate and only moves a category
    when the evidence is provable (see ``_reclassification_category_change_allowed``).
    """
    try:
        candidates = db.get_reclassify_candidates(limit=5000)
        learned_rules = db.get_learned_classification_rules(limit=500)
        total = len(candidates)
        TASK_MGR.update(total=total, current=0, message=f"Reclassifying {total} items...")
        classified_count = 0
        review_count = 0
        skipped_count = 0
        for idx, item in enumerate(candidates, start=1):
            try:
                # media_items stores provider evidence separately; feed it back so
                # a reclassification does not lose studio/genre signals that the
                # original import used.
                metadata = {
                    "name": item.get("title") or "",
                    "studio": item.get("studio") or "",
                    "genres": item.get("genres") or [],
                    "description": item.get("plot") or "",
                    "year": item.get("year") or None,
                    "tmdb_id": item.get("tmdb_id") or None,
                }
                result = class_eng.classify_media(
                    item.get("file_name") or "",
                    item.get("parent_name") or "",
                    normalized_title=item.get("normalized_title") or item.get("title") or None,
                    metadata=metadata,
                    learned_rules=learned_rules,
                )
                old_category = str(item.get("content_category") or "uncategorized")
                stored_code = str(item.get("code_id") or "").strip()
                new_category = result.get("detected_category")
                if old_category == "jav":
                    if item.get("classification_method") == "roxxy_source_jav":
                        result = dict(result)
                        result["classification_status"] = "classified"
                        result["detected_category"] = "jav"
                        result["classification_method"] = "roxxy_source_jav"
                        result["signals"] = list(result.get("signals") or []) + ["roxxy_source:jav"]
                        new_category = "jav"
                    keeps_jav = (
                        result.get("classification_status") == "classified"
                        and new_category == "jav"
                    )
                    if not keeps_jav:
                        # The batch has no metadata provider, so it can neither
                        # confirm nor refute a stored code. A code a provider
                        # already validated is the evidence that put the row on
                        # the JAV surface; a code parsed from the file name alone
                        # still needs a human.
                        code_source = str(item.get("metadata_source") or "").strip().lower()
                        trusted_code = stored_code and code_source not in _JAV_FILENAME_ONLY_SOURCES
                        result = dict(result)
                        if trusted_code:
                            result["classification_status"] = "classified"
                            result["detected_category"] = "jav"
                            result["classification_method"] = "stored_jav_code"
                            result["signals"] = list(result.get("signals") or []) + [
                                f"stored_jav_code:{stored_code}"
                            ]
                        else:
                            result["classification_status"] = "needs_review"
                            result["detected_category"] = None
                            result["warnings"] = list(result.get("warnings") or []) + [
                                "JAV tanpa production code terverifikasi; kategori dipertahankan untuk review."
                            ]
                result = _guard_adult_reclassification(item, result)
                if _unmatched_movie_should_be_adult(item) and (
                    result.get("classification_status") != "classified"
                    or result.get("detected_category") == "general_movie"
                ):
                    # No TMDb match, no JAV code, no Indo signal: the General Movie
                    # bucket was only holding adult scenes that no provider knows.
                    result = dict(result)
                    result["classification_status"] = "classified"
                    result["detected_category"] = "english_adult"
                    result["classification_method"] = "unmatched_adult_fallback"
                    result["signals"] = list(result.get("signals") or []) + [
                        "no_provider_match", "no_indo_signal",
                    ]
                    result["warnings"] = list(result.get("warnings") or []) + [
                        "Tidak ada match TMDb dan tidak ada sinyal Indo/JAV; dikategorikan English Adult."
                    ]
                result = _preserve_evidence_backed_category(old_category, item, result)
                # Record a verdict for every candidate. The category only moves
                # when the bucket was provisional or an adult/episodic verdict is
                # provable; provider-canonical titles are never replaced.
                saved = db.save_classification_result(
                    int(item["id"]), result,
                    changed_by="classifier",
                    note="Batch reclassification",
                    apply_category=_reclassification_category_change_allowed(
                        old_category, result, item
                    ),
                    apply_title=not bool(
                        item.get("has_metadata") or item.get("title_is_manual")
                    ),
                )
                if saved:
                    if saved.get("classification_status") == "classified":
                        classified_count += 1
                    else:
                        review_count += 1
                else:
                    skipped_count += 1
            except PermissionError:
                skipped_count += 1
            except Exception as exc:
                skipped_count += 1
                TASK_MGR.update(log_line=f"Classification error for media #{item.get('id')}: {exc}")
            TASK_MGR.update(
                current=idx,
                message=f"Classifying ({idx}/{total}) — classified {classified_count}, review {review_count}...",
            )
        TASK_MGR.finish(
            f"Classification completed: {classified_count} classified, {review_count} needs review, {skipped_count} skipped."
        )
    except Exception as exc:
        TASK_MGR.finish(f"Classification failed: {exc}")


def _enrich_ids_internal(media_ids: List[int], force: bool = False) -> int:
    settings = db.get_settings()
    items_to_process: List[Dict[str, Any]] = []

    for mid in media_ids:
        item = db.get_media_item(mid)
        if not item:
            continue
        # IndonesiaMovies metadata comes from Roxxy; missing covers/subtitles are
        # filled manually on the media card, never by an automatic provider.
        if not force and (item.get("content_category") or "").lower() == "indo_movie":
            continue
        if (
            not force
            and item.get("has_metadata") == 1
            and item.get("content_category") != "uncategorized"
            and (item.get("has_poster") or int(item.get("poster_is_manual") or 0))
            and int(item.get("runtime") or 0) > 0
        ):
            continue
        items_to_process.append(item)

    total = len(items_to_process)
    TASK_MGR.update(total=total, current=0)
    if total == 0:
        return 0

    enriched_count = 0
    completed = 0

    def _worker(it: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], Optional[str]]:
        try:
            probe_ready_item = _attach_cloud_stream_for_probe(it, settings)
            res = meta_eng.enrich_media_item(probe_ready_item, settings, preserve_category=True)
            # Discovery/Roxxy categories are authoritative; a metadata pass may
            # fill poster/runtime but must not re-file the item.
            res = meta_eng.apply_enrichment_category_guard(it, res)
            return it, res, None
        except Exception as e:
            return it, None, str(e)

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(_worker, it) for it in items_to_process]
        for fut in as_completed(futures):
            completed += 1
            it, enriched, err = fut.result()
            if enriched:
                enriched["unique_key"] = it["unique_key"]
                enriched["file_name"] = it["file_name"]
                enriched["_force_meta"] = True
                media_id = db.upsert_media_item(enriched)
                if enriched.get("poster_status"):
                    db.update_media_poster_state(
                        media_id,
                        poster_url=enriched.get("poster_url"),
                        local_poster_path=enriched.get("local_poster_path"),
                        status=enriched.get("poster_status"),
                        error=enriched.get("poster_error"),
                        source=enriched.get("poster_source") or enriched.get("metadata_source"),
                        replace_url=True,
                    )
                enriched_count += 1
                lookup = enriched.get("_lookup") or {}
                report_lookup = (
                    lookup.get("status") not in ("metadata_found",)
                    or enriched.get("poster_status") != "found"
                )
                if report_lookup:
                    diagnostic_summary = ",".join(
                        ":".join(
                            str(d.get(key) or "")
                            for key in ("endpoint", "status", "http_status")
                            if d.get(key) not in (None, "")
                        )
                        for d in (lookup.get("diagnostics") or [])
                        if d.get("provider") == "theporndb"
                    )
                    # Keep persistent backend diagnostics useful without logging
                    # media titles, search text, or secret key values.
                    logger.info(
                        "Metadata lookup result: media_id=%s category=%s provider=%s "
                        "status=%s poster=%s theporndb_attempts=%s",
                        it.get("id"),
                        enriched.get("content_category") or "",
                        lookup.get("provider") or "",
                        lookup.get("status") or "",
                        enriched.get("poster_status") or "",
                        diagnostic_summary or "none",
                    )
                TASK_MGR.update(
                    current=completed,
                    message=f"Enrich ({completed}/{total}): [{enriched.get('content_category')}] {it['file_name']} — {lookup.get('status', 'processed')}",
                    log_line=(
                        f"Metadata lookup {lookup.get('status')} via {lookup.get('provider')}; "
                        f"poster={lookup.get('poster_status') or enriched.get('poster_status') or '-'}"
                    ) if report_lookup else None,
                )
            else:
                db.record_media_process_event(
                    int(it["id"]), "metadata", "failed",
                    f"Enrich metadata gagal ({type(err).__name__}).",
                    source="metadata_provider",
                )
                TASK_MGR.update(
                    current=completed,
                    log_line=f"Failed to enrich {it['file_name']}: {err}",
                )

    return enriched_count


def _batch_enrich_worker(force: bool = False) -> None:
    targets = db.query_media_items(needs_enrichment=not force)
    if not targets:
        TASK_MGR.finish("All media already have complete metadata, posters & duration.")
        return
    ids = [t["id"] for t in targets]
    count = _enrich_ids_internal(ids, force=force)
    TASK_MGR.finish(f"Enrich Meta completed: {count}/{len(ids)} media items updated.")


def _batch_subtitle_worker() -> None:
    """Language-aware batch retrieval: scan first, fetch only missing targets."""
    settings = db.get_settings()
    prefs = db.get_subtitle_preferences()
    indonesian_enabled = prefs["indonesian_enabled"]
    all_targets = db.query_media_items(missing_subtitle_only=False)
    if not all_targets:
        TASK_MGR.finish("No media items available for subtitle processing.")
        return

    # Indo videos intentionally do not enter any subtitle workflow: no subtitle
    # inventory scan, FFprobe, provider lookup, or download is performed.
    # IndonesiaMovies subtitles come from Roxxy; when missing, the user fetches
    # them manually from the media card instead of an automatic provider.
    skip_categories = {"indo", "indo_movie"}
    indo_skipped = sum(
        1 for item in all_targets
        if (item.get("content_category") or "").lower() in skip_categories
    )
    targets = [
        item for item in all_targets
        if (item.get("content_category") or "").lower() not in skip_categories
    ]
    if not targets:
        TASK_MGR.finish(
            f"Subtitle processing skipped: all {indo_skipped} media items are category Indo/IndonesiaMovies; "
            "subtitle search is disabled for these categories."
        )
        return

    db.verify_subtitle_files()
    total = len(targets)
    TASK_MGR.update(
        total=total, current=0,
        message=f"Checking subtitles for {total} eligible items; skipped {indo_skipped} Indo/IndonesiaMovies items..."
    )
    torbox_key = (settings.get("torbox_api_key") or "").strip()
    opensubtitles_key = (settings.get("opensubtitles_api_key") or "").strip()
    processed = found_count = downloaded_count = 0
    cloud_targets = any(item.get("source_type") == "cloud" for item in targets)
    torbox_sub_index = sub_eng.build_torbox_subtitle_index(torbox_key) if torbox_key and cloud_targets else None

    for item in targets:
        media_id = int(item["id"])
        try:
            known = {r["language"]: r for r in db.get_media_subtitles(media_id)}

            # Phase 7.1 reliability guard: skip already-complete media before
            # running FFprobe or contacting any subtitle provider.
            usable_known = {
                row["language"]: row
                for row in dual_subs.filter_usable_subtitle_tracks(list(known.values()), db.CACHE_DIR)
            }
            missing = dual_subs.plan_missing_languages(
                list(usable_known.values()), indonesian_enabled=indonesian_enabled
            )
            if not missing:
                status = dual_subs.subtitle_status(
                    list(usable_known.values()), indonesian_enabled=indonesian_enabled
                )
                TASK_MGR.update(
                    current=processed + 1, total=total,
                    message=f"Dual subtitles ({processed + 1}/{total}): {item['file_name']} [{status}]",
                    log_line=f"SKIPPED: {item['file_name']} | required subtitles already available; no scan or fetch needed",
                )
                processed += 1
                continue

            # Scan embedded/sidecar inventory only when at least one required
            # language is missing. This preserves the Phase 6B.8 discovery path
            # without repeatedly probing already-complete items.
            for local_track in dual_subs.scan_item_subtitles(item, torbox_api_key=torbox_key):
                if local_track["language"] not in known:
                    db.upsert_media_subtitle(media_id, local_track["language"], local_track["subtitle_path"],
                        local_track.get("subtitle_source", "local"),
                        is_embedded=bool(local_track.get("is_embedded")),
                        stream_index=local_track.get("stream_index"), verified=True,
                        track_kind=local_track.get("track_kind") or dual_subs.track_kind(local_track))
                    known[local_track["language"]] = local_track

            known = {r["language"]: r for r in dual_subs.filter_usable_subtitle_tracks(list(known.values()), db.CACHE_DIR)}
            missing = dual_subs.plan_missing_languages(list(known.values()), indonesian_enabled=indonesian_enabled)
            failure_reasons = []
            for language in missing:
                diagnostics = []
                result = sub_eng.fetch_subtitle_for_language(
                    item, language, torbox_api_key=torbox_key, torbox_sub_index=torbox_sub_index,
                    opensubtitles_api_key=opensubtitles_key,
                    available_tracks=list(known.values()),
                    diagnostics=diagnostics,
                )
                if result and result.get("subtitle_path") and result.get("subtitle_lang") == language:
                    db.upsert_media_subtitle(media_id, language, result["subtitle_path"],
                        result.get("subtitle_source") or "auto",
                        is_embedded=bool(result.get("is_embedded", False)),
                        stream_index=result.get("stream_index"), verified=True,
                        track_kind=result.get("track_kind") or dual_subs.track_kind(result))
                    known[language] = result
                    downloaded_count += 1
                else:
                    failure_reasons.extend(diagnostics)
                    db.record_media_process_event(
                        media_id, "subtitle", "missing",
                        (
                            f"Subtitle {language.upper()} tidak ditemukan. "
                            f"Alasan: {', '.join(sorted(set(diagnostics))) or 'provider_no_match'}."
                        ),
                        language=language,
                    )
            status = dual_subs.subtitle_status(list(known.values()), indonesian_enabled=indonesian_enabled)
            if status in ("Ready", "Complete"):
                found_count += 1
            TASK_MGR.update(current=processed + 1, total=total,
                message=f"Dual subtitles ({processed + 1}/{total}): {item['file_name']} [{status}]",
                log_line=(
                    f"{status}: {item['file_name']} | missing searched: "
                    f"{','.join(missing) or 'none'}"
                    + (
                        f" | reasons: {','.join(sorted(set(failure_reasons)))}"
                        if failure_reasons else ""
                    )
                ))
        except Exception as exc:
            db.record_media_process_event(
                media_id, "subtitle", "failed",
                f"Pemeriksaan subtitle gagal ({type(exc).__name__}).",
            )
            TASK_MGR.update(current=processed + 1, total=total,
                message=f"Subtitle error: {item['file_name']}",
                log_line=f"ERROR: {item['file_name']}: {exc}")
        processed += 1

    stats = db.get_subtitle_language_stats(indonesian_enabled=indonesian_enabled)
    TASK_MGR.finish(
        f"Dual-language subtitle scan completed. English-ready: {stats['ready'] + stats['complete']}; "
        f"Complete: {stats['complete']}; downloaded this run: {downloaded_count}; "
        f"Indo skipped: {indo_skipped}."
    )
