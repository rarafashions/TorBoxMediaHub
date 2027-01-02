"""Background workers for local scanning, classification, enrichment, and subtitles."""

import json
import logging
import os
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import classification_engine as class_eng
import database_manager as db
import dual_subtitle_engine as dual_subs
import builtin_inspection as builtin
import job_registry
import metadata_engine as meta_eng
import subtitle_engine as sub_eng
from import_policy import (
    _JAV_FILENAME_ONLY_SOURCES,
    _guard_adult_reclassification,
    _preserve_evidence_backed_category,
    _reclassification_category_change_allowed,
    _unmatched_movie_should_be_adult,
    normalize_media_entry_payload,
)
from roxxy_module import invalidate_library_index
from task_state import TASK_MGR, TaskCancelled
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


def _scan_protected_roots() -> List[str]:
    roots: List[str] = []
    for value in (db.DATA_DIR, db.DB_DIR, db.CACHE_DIR, db.BACKUP_DIR, db.PLAYLIST_DIR):
        normalized = _normalized_local_path(value)
        if normalized and normalized not in roots:
            roots.append(normalized)
    return roots


def _scan_root_conflict_reason(normalized_path: str, protected_roots: List[str]) -> str:
    """Return why a normalized scan root is unsafe, or ``""`` when allowed."""
    if not normalized_path:
        return "empty path"
    _drive, rest = os.path.splitdrive(normalized_path)
    if not rest.strip("\\/"):
        return "drive root is not allowed"
    for protected in protected_roots:
        try:
            common = os.path.commonpath((normalized_path, protected))
        except ValueError:
            continue
        if common == normalized_path:
            return "internal app data/cache/backups folder"
        if common == protected:
            return "inside internal app data/cache/backups folder"
    return ""


def _normalize_scan_roots(paths: Any) -> Tuple[List[str], List[str]]:
    """Normalize, dedupe and validate configured local scan roots.

    Accepts only existing absolute directories that are not a drive root and do
    not overlap the app's internal data/cache/backups folders. Returns
    ``(valid_dirs, warnings)``.
    """
    raw_paths = paths if isinstance(paths, list) else []
    protected_roots = _scan_protected_roots()
    valid_dirs: List[str] = []
    warnings: List[str] = []
    seen: set = set()
    for raw_path in raw_paths:
        if not isinstance(raw_path, str):
            continue
        text = raw_path.strip()
        if not text:
            continue
        normalized = os.path.abspath(os.path.normpath(os.path.expanduser(text)))
        conflict = _scan_root_conflict_reason(normalized, protected_roots)
        if conflict:
            warnings.append(f"Configured folder rejected ({conflict}).")
            continue
        if not os.path.isdir(normalized):
            warnings.append(
                f"Configured folder unavailable; skipped reconciliation: {text}"
            )
            continue
        key = os.path.normcase(normalized)
        if key in seen:
            continue
        seen.add(key)
        valid_dirs.append(normalized)
    return valid_dirs, warnings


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


def _scan_local_folders_worker(preserve_missing: bool = False) -> Dict[str, Any]:
    settings = db.get_settings()
    try:
        paths = json.loads(settings.get("local_scan_paths") or "[]")
    except Exception:
        paths = []

    valid_dirs, scan_warnings = _normalize_scan_roots(paths)
    if not valid_dirs:
        message = "No available local folders configured; Library entries were preserved."
        if scan_warnings:
            message += " Warnings: " + " | ".join(scan_warnings[:3])
        TASK_MGR.finish(message)
        return {
            "task": "scan_local",
            "processed": 0,
            "new": 0,
            "warnings": scan_warnings[:5],
            "summary": message,
        }

    found_files: List[str] = []
    completed_roots: List[str] = []
    for root_dir in valid_dirs:
        TASK_MGR.update(message=f"Scanning directory: {root_dir}")
        walk_errors: List[str] = []

        def record_walk_error(exc: OSError) -> None:
            walk_errors.append(str(exc))

        for dirpath, _, filenames in os.walk(root_dir, onerror=record_walk_error):
            TASK_MGR.raise_if_cancelled()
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
    new_ids: List[int] = []
    observed_paths: set[str] = set()

    # Probe in a bounded pool before opening the database write transaction.
    TASK_MGR.update(stage="Inspecting local files", current=0, total=len(found_files),
                    message="Checking built-in metadata, artwork and subtitles...")
    TASK_MGR.begin_builtin_progress(len(found_files))
    existing_local_map: Dict[str, Dict[str, Any]] = {}
    with db.get_connection() as conn:
        for row in conn.execute(
            "SELECT m.unique_key, m.id, m.file_size, m.runtime, m.subtitle_path, "
            "bi.result_json AS builtin_result_json "
            "FROM media_items m "
            "LEFT JOIN media_builtin_inspection bi ON bi.media_id = m.id "
            "WHERE m.source_type = 'local'"
        ).fetchall():
            existing_local_map[str(row["unique_key"] or "")] = dict(row)

    def _has_complete_builtin(existing_row: Optional[Dict[str, Any]]) -> bool:
        if not existing_row or not existing_row.get("builtin_result_json"):
            return False
        try:
            parsed = json.loads(existing_row["builtin_result_json"])
            return isinstance(parsed, dict) and parsed.get("status") == "complete"
        except Exception:
            return False

    def inspect_local(path):
        norm_p = os.path.normpath(path)
        ukey = f"local:{norm_p.lower()}"
        existing_row = existing_local_map.get(ukey)
        try:
            fsize = os.path.getsize(norm_p)
        except OSError:
            fsize = 0
        if (
            existing_row
            and fsize > 0
            and int(existing_row.get("file_size") or 0) == fsize
            and (int(existing_row.get("runtime") or 0) > 0 or _has_complete_builtin(existing_row))
        ):
            return {
                "status": "complete",
                "duration_seconds": int(existing_row.get("runtime") or 0) * 60,
                "streams": [],
                "subtitles": [],
                "artwork": [],
                "metadata": {},
                "skipped_unchanged": True,
            }
        probe = builtin.inspect_target(path)
        supplied = builtin.supplied_files(os.path.basename(path), builtin.local_files(path))
        probe["metadata_sidecars"] = [
            {"source": "local_sidecar", "path": row["path"], "name": row["name"],
             **builtin.read_nfo(row["path"])} for row in supplied["metadata"]]
        probe.setdefault("subtitles", []).extend(
            {"source": "local_sidecar", "path": row["path"], "name": row["name"]}
            for row in supplied["subtitles"])
        probe.setdefault("artwork", []).extend(
            {"source": "local_sidecar", "path": row["path"], "name": row["name"]}
            for row in supplied["artwork"])
        return probe
    TASK_MGR.raise_if_cancelled()
    executor = ThreadPoolExecutor(max_workers=4)
    futures = [executor.submit(inspect_local, fp) for fp in found_files]
    probe_results = []
    try:
        for done, fut in enumerate(futures, start=1):
            TASK_MGR.raise_if_cancelled()
            probe = fut.result()
            probe_results.append(probe)
            TASK_MGR.record_builtin_inspection(probe)
            TASK_MGR.update(current=done)
    except BaseException:
        for pending in futures:
            pending.cancel()
        executor.shutdown(wait=False, cancel_futures=True)
        raise
    else:
        executor.shutdown(wait=True)
    inspections = {}
    with db.get_connection() as conn:
        for idx, (fp, probe) in enumerate(zip(found_files, probe_results), start=1):
            if idx % 25 == 1:
                TASK_MGR.raise_if_cancelled()
            norm_p = os.path.normpath(fp)
            if not os.path.isfile(norm_p):
                continue
            fn = os.path.basename(norm_p)
            parent_dir = os.path.basename(os.path.dirname(norm_p))
            try:
                fsize = os.path.getsize(norm_p)
            except OSError:
                fsize = 0

            probed_runtime = int((probe.get("duration_seconds") or 0) / 60)
            sidecar = sub_eng.find_local_sidecar_subtitle(norm_p)
            payload = normalize_media_entry_payload(
                {
                    "unique_key": f"local:{norm_p.lower()}",
                    "source_type": "local",
                    "parent_name": parent_dir,
                    "file_name": fn,
                    "file_path": norm_p,
                    "file_size": fsize,
                    "runtime": probed_runtime,
                    "title": fn,
                },
                is_new=True,
            )
            existing = existing_local_map.get(payload["unique_key"])
            if sidecar and not (existing and existing.get("subtitle_path")):
                payload["has_subtitle"] = 1
                payload["subtitle_path"] = sidecar[0]
                payload["subtitle_lang"] = sidecar[1]
                payload["subtitle_source"] = "local_sidecar"

            from promo_ad_detector import detect_promo_ad_video

            promo_reason = detect_promo_ad_video(fn, file_size=fsize, parent_name=parent_dir)
            if promo_reason:
                db.upsert_promo_ad_candidate(
                    {
                        "unique_key": f"local:{norm_p.lower()}",
                        "source_type": "local",
                        "parent_name": parent_dir,
                        "file_name": fn,
                        "file_path": norm_p,
                        "file_size": fsize,
                    },
                    promo_reason,
                    conn=conn,
                )
                continue

            mid = db.upsert_media_item(payload, conn=conn)
            ids.append(mid)
            if not existing:
                new_ids.append(mid)
            inspections[mid] = probe
            observed_paths.add(_normalized_local_path(norm_p))
            if idx % 25 == 0 or idx == len(found_files):
                TASK_MGR.update(current=idx, message=f"Local Scan ({idx}/{len(found_files)}): {fn}")
        conn.commit()

    # Remember new local videos outside the app until their automatic
    # enrich -> subtitle follow-on completes. If this inventory is cancelled or
    # fails before the follow-on, the next inventory retries these rows instead
    # of treating them as unchanged and losing the one-time provider work.
    if new_ids:
        try:
            db.add_inventory_followup_pending_ids(new_ids)
        except Exception as exc:
            logger.warning("Could not queue new videos for automatic follow-on: %s", type(exc).__name__)
            scan_warnings.append("New videos could not be queued for automatic enrichment.")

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

    TASK_MGR.update(message=("Preserving missing local library items..." if preserve_missing else
                             f"Archiving {len(missing_local_ids)} missing local Library item(s)..."))
    archived_missing_local = 0 if preserve_missing else db.archive_media_items(
        missing_local_ids, reason="missing_local_file"
    )
    if archived_missing_local:
        invalidate_library_index()

    # Probe supplied media ONLY for new or changed files after committing the
    # inventory. Existing unchanged items are skipped so Scan local stays fast
    # and does not duplicate Enrich metadata / Search subtitles.
    inspect_ids = [
        mid for mid in ids
        if not (inspections.get(mid) or {}).get("skipped_unchanged")
    ]
    TASK_MGR.update(stage="Saving inspection results", current=0, total=len(inspect_ids),
                    message="Saving built-in inspection results for new or changed files...")
    for done, mid in enumerate(inspect_ids, start=1):
        item = db.get_media_item(mid) or {}
        try:
            probe = inspections.get(mid, {"status": "failed"})
            if not probe.get("skipped_unchanged"):
                builtin.save_result(mid, probe)
                if probe.get("status") != "complete":
                    scan_warnings.append("Some media could not be inspected.")
            existing_kinds = {(row["language"], dual_subs.track_kind(row), row.get("subtitle_path")) for row in db.get_media_subtitles(mid) if row.get("verified")}
            tracks = dual_subs.scan_local_sidecars(item.get("file_path") or "") + builtin.compatible_tracks(probe)
            for track in tracks:
                identity = (track["language"], dual_subs.track_kind(track), track.get("subtitle_path"))
                if identity in existing_kinds:
                    continue
                db.upsert_media_subtitle(
                    mid, track["language"], track["subtitle_path"], track["subtitle_source"],
                    is_embedded=track.get("is_embedded", False),
                    stream_index=track.get("stream_index"), verified=True,
                    track_kind=track.get("track_kind", "full"), preserve_existing=True,
                )
                existing_kinds.add(identity)
        except Exception as exc:
            logger.warning("Local subtitle inspection failed for media %s: %s", mid, type(exc).__name__)
            scan_warnings.append("Some supplied subtitles could not be inspected.")
        if item.get("file_path") and not item.get("has_poster"):
            builtin.cache_supplied_artwork(mid, item, probe, item["file_path"])
        # Only accept a nearby image whose name identifies this video, or a
        # conventional folder poster. Keep existing user selections untouched.
        path = item.get("file_path") or ""
        if path and not (db.get_media_item(mid) or {}).get("has_poster") and not item.get("poster_is_manual"):
            stem = os.path.splitext(path)[0]
            folder = os.path.dirname(path)
            candidates = [stem + ext for ext in (".jpg", ".jpeg", ".png", ".webp")]
            candidates += [os.path.join(folder, name + ext) for name in ("poster", "folder", "cover")
                           for ext in (".jpg", ".jpeg", ".png", ".webp")]
            poster = next((candidate for candidate in candidates if db._is_valid_poster_file(candidate)), None)
            if poster:
                db.update_media_poster_state(mid, local_poster_path=poster, status="found", source="local")
        TASK_MGR.update(current=done)

    skipped_probe_count = sum(1 for probe in inspections.values() if probe.get("skipped_unchanged"))
    skipped_note = f" ({skipped_probe_count} unchanged skipped)" if skipped_probe_count else ""
    classification_note = ""
    auto_note = ""
    classification_ok = False
    classification_summary: Dict[str, Any] = {}
    auto_result: Dict[str, Any] = {}
    if not TASK_MGR.cancellation_requested():
        try:
            classification = _run_classification_pass()
            classification_ok = True
            classification_summary = dict(classification)
            classification_note = (
                f" {classification['classified']} classified, "
                f"{classification['review']} needs review."
            )
        except Exception as exc:
            logger.warning("Local scan classification failed: %s", type(exc).__name__)
            scan_warnings.append("Some videos could not be classified.")
    if classification_ok and not TASK_MGR.cancellation_requested():
        auto_result = _inventory_post_enrichment(new_ids) or {}
        if auto_result.get("summary"):
            auto_note = " " + str(auto_result["summary"])
    summary = (
        f"Local scan completed: {len(ids)} files processed{skipped_note}; "
        f"{archived_missing_local} missing Library item(s) archived to history."
        f"{classification_note}{auto_note}"
    )
    if scan_warnings:
        summary += " Warnings: " + " | ".join(scan_warnings[:3])
    TASK_MGR.finish(summary)
    return {
        "task": "scan_local",
        "processed": len(ids),
        "new": len(new_ids),
        "unchanged_skipped": skipped_probe_count,
        "archived": archived_missing_local,
        "classification": classification_summary,
        "follow_up": auto_result or None,
        "warnings": scan_warnings[:5],
        "cancelled": bool(TASK_MGR.cancellation_requested()),
        "summary": summary,
    }


def _run_classification_pass() -> Dict[str, int]:
    """Record classifier verdicts for pending/stale rows without finishing the task.

    This is the provider-free Naming & Classification phase shared by the
    explicit ``naming_classification`` task (legacy alias ``classify_pending``)
    and by inventory workers.
    """
    candidates = db.get_reclassify_candidates(limit=5000)
    learned_rules = db.get_learned_classification_rules(limit=500)
    total = len(candidates)
    TASK_MGR.update(total=total, current=0, message=f"Reclassifying {total} items...")
    classified_count = 0
    review_count = 0
    skipped_count = 0
    for idx, item in enumerate(candidates, start=1):
        if TASK_MGR.cancellation_requested() is True:
            break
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
                            "JAV without a verified production code; category kept for review."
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
                    "No TMDb match and no Indo/JAV signal; categorized as English Adult."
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
    try:
        db.consolidate_series_groups()
    except Exception:
        pass
    return {
        "total": total,
        "classified": classified_count,
        "review": review_count,
        "skipped": skipped_count,
    }


def _naming_classification_worker() -> Dict[str, Any]:
    """Record a classifier verdict for rows whose category has no stored one.

    Import/enrich paths write ``content_category`` without touching the
    classification status, which left hundreds of rows permanently "pending".
    This pass persists the verdict for every candidate and only moves a category
    when the evidence is provable (see ``_reclassification_category_change_allowed``).
    """
    try:
        result = _run_classification_pass()
        message = (
            f"Classification completed: {result['classified']} classified, "
            f"{result['review']} needs review, {result['skipped']} skipped."
        )
        TASK_MGR.finish(message)
        return {"task": "naming_classification", **result, "summary": message}
    except Exception as exc:
        TASK_MGR.fail(f"Classification failed: {exc}")
        return {"task": "naming_classification", "ok": False, "error": str(exc)}


# Legacy compatibility alias for callers/tests importing the old worker name.
_classify_pending_worker = _naming_classification_worker


def _classifier_upgrade_reclassify_worker() -> Dict[str, Any]:
    """Apply the active classifier to stale rows once per classifier revision.

    The pass is the same deterministic, local-only, provider-free
    ``_run_classification_pass`` used by inventories and the explicit
    Reclassify Pending task. The persisted marker is written only after a
    completed, non-cancelled pass so an interrupted upgrade retries on the next
    startup.
    """
    version = str(getattr(class_eng, "CLASSIFIER_VERSION", "") or "")
    try:
        result = _run_classification_pass()
        if TASK_MGR.cancellation_requested():
            message = (
                "Classifier upgrade reclassification stopped: "
                f"{result['classified']} classified, {result['review']} needs review; "
                "it will retry on the next startup."
            )
            TASK_MGR.finish(message)
            return {
                "task": "naming_classification", **result,
                "summary": message, "cancelled": True,
            }
        if int(result.get("skipped") or 0) > 0:
            message = (
                "Classifier upgrade reclassification incomplete: "
                f"{result['skipped']} item(s) skipped; it will retry on the next startup."
            )
            TASK_MGR.finish(message)
            return {"task": "naming_classification", **result, "summary": message}
        if version:
            db.mark_classifier_version_applied(version)
        message = (
            f"Classifier {version} applied: {result['classified']} classified, "
            f"{result['review']} needs review, {result['skipped']} skipped."
        )
        TASK_MGR.finish(message)
        return {"task": "naming_classification", **result, "summary": message}
    except Exception as exc:
        TASK_MGR.fail(f"Classifier upgrade reclassification failed: {exc}")
        return {"task": "naming_classification", "ok": False, "error": str(exc)}


def maybe_start_classifier_upgrade_reclassification() -> bool:
    """Start one automatic local reclassification after a classifier upgrade.

    Called once at application startup. Returns False when the persisted marker
    already matches the active classifier, when no row needs reclassification
    (the marker is recorded immediately), or when another background task is
    already active (the next startup retries). Returns True when the
    single-flight ``naming_classification`` task was started.
    """
    version = str(getattr(class_eng, "CLASSIFIER_VERSION", "") or "")
    if not version:
        return False
    if db.get_classifier_version_applied() == version:
        return False
    if db.count_needs_reclassify() <= 0:
        db.mark_classifier_version_applied(version)
        return False
    if not TASK_MGR.start(
        "naming_classification",
        f"Classifier updated to {version}: reclassifying the library...",
    ):
        return False
    try:
        job_registry.spawn(
            "classifier-upgrade-reclassify",
            _classifier_upgrade_reclassify_worker,
            label="Classifier upgrade reclassification",
        )
    except Exception:
        TASK_MGR.fail("Failed to start the classifier upgrade reclassification.")
        return False
    return True


class _EnrichCount(int):
    """Enriched-item count returned by ``_enrich_ids_internal``.

    Behaves as the legacy ``int`` return value while carrying batch deferral
    stats (rate-limit deferrals) for callers that format the task summary.
    """

    def __new__(cls, value: int, stats: Optional[Dict[str, Any]] = None):
        obj = super().__new__(cls, int(value))
        obj.stats = dict(stats or {})
        return obj


def _enrich_ids_internal(media_ids: List[int], force: bool = False) -> int:
    settings = db.get_settings()
    items_to_process: List[Dict[str, Any]] = []

    for mid in media_ids:
        if TASK_MGR.cancellation_requested():
            break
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
    deferred_count = 0
    deferred_providers: List[str] = []
    deferred_retry_after = 0
    rate_limit_logged = False
    enriched_sources: Dict[str, int] = {}

    def _note_deferral(provider: str, retry_after: int) -> Optional[str]:
        nonlocal deferred_count, deferred_retry_after, rate_limit_logged
        deferred_count += 1
        label = str(provider or "metadata")
        if label not in deferred_providers:
            deferred_providers.append(label)
        retry_after = max(1, int(retry_after or 0))
        if retry_after > deferred_retry_after:
            deferred_retry_after = retry_after
        if not rate_limit_logged:
            rate_limit_logged = True
            # Persistent backend evidence of the provider circuit opening; never
            # log media titles, filenames, search text, or secret key values.
            logger.warning(
                "Metadata enrichment rate limited by %s (HTTP 429); deferring "
                "remaining lookups for retry after %s seconds.",
                label, retry_after,
            )
            return (
                f"{label} rate limit reached; remaining lookups deferred for "
                f"retry after {retry_after} seconds."
            )
        return None

    def _worker(
        it: Dict[str, Any],
    ) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], Optional[str], Optional[Dict[str, Any]]]:
        try:
            # Do not burn an item (or record a false provider failure) while the
            # shared provider circuit is already cooling down after a 429.
            cooldown = meta_eng.provider_cooldown_for_item(it, settings)
            if cooldown:
                return it, None, None, cooldown
            probe_ready_item = _attach_cloud_stream_for_probe(it, settings)
            res = meta_eng.enrich_media_item(probe_ready_item, settings, preserve_category=True)
            # Discovery/Roxxy categories are authoritative; a metadata pass may
            # fill poster/runtime but must not re-file the item.
            res = meta_eng.apply_enrichment_category_guard(it, res)
            return it, res, None, None
        except Exception as e:
            return it, None, str(e), None

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(_worker, it) for it in items_to_process]
        for fut in as_completed(futures):
            if TASK_MGR.cancellation_requested():
                for pending in futures:
                    pending.cancel()
                break
            completed += 1
            it, enriched, err, deferred = fut.result()
            if deferred:
                log_line = _note_deferral(
                    str(deferred.get("provider") or ""),
                    int(deferred.get("retry_after_seconds") or 0),
                )
                TASK_MGR.update(
                    current=completed,
                    message=f"Enriching metadata ({completed}/{total}).",
                    log_line=log_line,
                )
                continue
            if enriched:
                lookup = enriched.get("_lookup") or {}
                throttled = [
                    d for d in list(lookup.get("attempts") or []) + list(lookup.get("diagnostics") or [])
                    if isinstance(d, dict) and d.get("status") == "rate_limited"
                ]
                if throttled and str(lookup.get("status") or "") in ("provider_unavailable", "rate_limited"):
                    # The lookup never completed because the provider was
                    # throttled. Defer without saving a placeholder or recording
                    # a failed metadata event; the next run retries the item.
                    retry_after = max(
                        int(d.get("retry_after_seconds") or 0) for d in throttled
                    ) or 60
                    log_line = _note_deferral(str(lookup.get("provider") or ""), retry_after)
                    TASK_MGR.update(
                        current=completed,
                        message=f"Enriching metadata ({completed}/{total}).",
                        log_line=log_line,
                    )
                    continue
                enriched["unique_key"] = it["unique_key"]
                enriched["file_name"] = it["file_name"]
                enriched["_force_meta"] = True
                # The metadata write must not replace a previously supplied or
                # manually selected image. Save a new image only through the
                # transactional poster guard, after the metadata update; a stale
                # or broken auto poster may be replaced when a valid new local
                # cover was downloaded.
                poster_url = enriched.pop("poster_url", None)
                poster_path = enriched.pop("local_poster_path", None)
                media_id = db.upsert_media_item(enriched)
                meta_eng.persist_enrichment_aliases(enriched)
                if enriched.get("poster_status"):
                    db.update_media_poster_state(
                        media_id,
                        poster_url=poster_url,
                        local_poster_path=poster_path,
                        status=enriched.get("poster_status"),
                        error=enriched.get("poster_error"),
                        source=enriched.get("poster_source") or enriched.get("metadata_source"),
                        only_if_missing=True,
                        replace_unusable=True,
                    )
                enriched_count += 1
                source_name = str(
                    enriched.get("metadata_source") or lookup.get("provider") or "unknown"
                )
                enriched_sources[source_name] = enriched_sources.get(source_name, 0) + 1
                report_lookup = (
                    lookup.get("status") not in ("metadata_found",)
                    or enriched.get("poster_status") != "found"
                )
                if report_lookup:
                    diagnostic_summary = ",".join(
                        ":".join(
                            str(d.get(key) or "")
                            for key in ("provider", "endpoint", "status", "http_status")
                            if d.get(key) not in (None, "")
                        )
                        for d in (lookup.get("diagnostics") or [])
                        if d.get("provider") in ("theporndb", "theporndb_jav", "stashdb")
                    )
                    # Keep persistent backend diagnostics useful without logging
                    # media titles, search text, or secret key values.
                    logger.info(
                        "Metadata lookup result: media_id=%s category=%s provider=%s "
                        "status=%s poster=%s provider_attempts=%s",
                        it.get("id"),
                        enriched.get("content_category") or "",
                        lookup.get("provider") or "",
                        lookup.get("status") or "",
                        enriched.get("poster_status") or "",
                        diagnostic_summary or "none",
                    )
                attempts = lookup.get("attempts") or lookup.get("diagnostics") or []
                throttled_enriched = [d for d in attempts if d.get("status") == "rate_limited"]
                if throttled_enriched:
                    retry_after = max(int(d.get("retry_after_seconds") or 0) for d in throttled_enriched)
                    throttled_provider = str(
                        throttled_enriched[0].get("provider")
                        or lookup.get("provider")
                        or ""
                    )
                    throttled_label = {
                        "theporndb": "ThePornDB",
                        "theporndb_jav": "ThePornDB",
                        "stashdb": "StashDB",
                        "tmdb": "TMDb",
                        "anilist": "AniList",
                        "tvmaze": "TVMaze",
                    }.get(throttled_provider, throttled_provider or "Metadata provider")
                    log_line = f"{throttled_label} rate limit reached; retry affected items after {retry_after} seconds."
                elif report_lookup:
                    log_line = (f"Metadata lookup {lookup.get('status')} via {lookup.get('provider')}; "
                                f"poster={lookup.get('poster_status') or enriched.get('poster_status') or '-'}")
                else:
                    log_line = None
                TASK_MGR.update(
                    current=completed,
                    message=f"Enriching metadata ({completed}/{total}).",
                    log_line=log_line,
                )
            else:
                db.record_media_process_event(
                    int(it["id"]), "metadata", "failed",
                    f"Metadata enrichment failed ({type(err).__name__}).",
                    source="metadata_provider",
                )
                TASK_MGR.update(
                    current=completed,
                    log_line=f"Failed to enrich {it['file_name']}: {err}",
                )

    if deferred_count:
        logger.info(
            "Metadata enrichment deferred %d/%d item(s): %s rate limit active; "
            "retry after %d seconds.",
            deferred_count, total, ",".join(deferred_providers) or "provider",
            deferred_retry_after,
        )
    return _EnrichCount(enriched_count, {
        "enriched": enriched_count,
        "total": total,
        "completed": completed,
        "deferred": deferred_count,
        "providers": tuple(deferred_providers),
        "retry_after_seconds": deferred_retry_after,
        "sources": dict(enriched_sources),
    })


GRADUAL_REENRICH_DEFAULT_CHUNK = 50
GRADUAL_REENRICH_DEFAULT_PAUSE = 90
GRADUAL_REENRICH_MAX_ROUNDS = 12


def _sleep_interruptible(seconds: int) -> bool:
    """Sleep up to ``seconds`` in small slices; False when cancellation hit."""
    end = time.monotonic() + max(0, int(seconds or 0))
    while True:
        if TASK_MGR.cancellation_requested():
            return False
        remaining = end - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(2.0, remaining))


def _media_still_needs_enrichment(media_id: int) -> bool:
    item = db.get_media_item(int(media_id))
    if not item:
        return False
    return not (
        item.get("has_metadata") == 1
        and str(item.get("content_category") or "").strip().lower() not in ("", "uncategorized")
        and (item.get("has_poster") or int(item.get("poster_is_manual") or 0))
        and int(item.get("runtime") or 0) > 0
    )


def _gradual_reenrich_worker(
    chunk_size: int = GRADUAL_REENRICH_DEFAULT_CHUNK,
    pause_seconds: int = GRADUAL_REENRICH_DEFAULT_PAUSE,
) -> Dict[str, Any]:
    """Re-enrich the pending backlog in small, cooldown-aware paced chunks.

    Rate-limited metadata lookups are deferred, not failed; this worker walks
    the same default targets as ``batch_enrich`` but waits for the shared
    ThePornDB circuit to clear (plus a fixed pause) between chunks so a large
    backlog can be retried without provoking another 429 burst. Cancellation
    stops after the current chunk; saved changes remain.
    """
    chunk_size = max(1, min(int(chunk_size or GRADUAL_REENRICH_DEFAULT_CHUNK), 100))
    pause_seconds = max(0, min(int(pause_seconds if pause_seconds is not None else GRADUAL_REENRICH_DEFAULT_PAUSE), 600))
    settings = db.get_settings()
    targets = [
        int(item["id"])
        for item in db.query_media_items(needs_enrichment=True)
        if _batch_target_eligible(item)
    ]
    total = len(targets)
    if not total:
        message = "No media items need metadata enrichment."
        TASK_MGR.finish(message)
        return {
            "task": "gradual_reenrich", "processed": 0, "total": 0, "rounds": 0,
            "deferred": 0, "remaining": 0, "cancelled": False, "summary": message,
        }
    TASK_MGR.update(
        total=total, current=0,
        message=f"Gradual re-enrichment prepared for {total} item(s) ({chunk_size}/chunk).",
    )
    queue = deque(targets)
    enriched_total = 0
    deferred_total = 0
    attempted = 0
    rounds = 0
    cancelled = False
    while queue and rounds < GRADUAL_REENRICH_MAX_ROUNDS:
        if TASK_MGR.cancellation_requested():
            cancelled = True
            break
        rounds += 1
        chunk = [queue.popleft() for _ in range(min(chunk_size, len(queue)))]
        count = _enrich_ids_internal(chunk, force=False)
        stats = getattr(count, "stats", None) or {}
        deferred = int(stats.get("deferred") or 0)
        deferred_total += deferred
        enriched_total += int(count)
        attempted += len(chunk)
        if deferred:
            # Best-effort: at most ``deferred`` items of this chunk never got a
            # real lookup because the circuit was cooling down. Re-queue that
            # many still-pending ids so a later round in this run retries them.
            still_pending = [mid for mid in chunk if _media_still_needs_enrichment(mid)]
            queue.extend(still_pending[:deferred])
        source_counts = stats.get("sources") or {}
        round_detail = [
            f"{name}={count}"
            for name, count in sorted(
                source_counts.items(), key=lambda kv: (-kv[1], kv[0])
            )
        ]
        if deferred:
            round_detail.append(f"{deferred} deferred")
        round_log = f"Round {rounds}: chunk of {len(chunk)} finished"
        if round_detail:
            round_log += f" ({'; '.join(round_detail)})"
        TASK_MGR.update(
            current=min(attempted, total),
            message=(
                f"Gradual re-enrichment: {attempted}/{total} attempted, "
                f"{enriched_total} enriched, {deferred_total} deferred."
            ),
            log_line=round_log,
        )
        if not queue:
            break
        if TASK_MGR.cancellation_requested():
            cancelled = True
            break
        if rounds >= GRADUAL_REENRICH_MAX_ROUNDS:
            # No further round will run in this pass; do not sleep through a
            # trailing pause after the round cap has been reached.
            break
        if meta_eng.adult_fallback_available(settings):
            # One configured adult provider can serve the backlog while the
            # other circuit recovers, so keep the configured pause.
            wait = pause_seconds
        else:
            wait = max(
                pause_seconds,
                meta_eng.adult_provider_ready_wait_seconds(settings) + 15,
            )
        if wait > 0:
            logger.info("Gradual re-enrichment: waiting %d second(s) before the next chunk.", wait)
            if not _sleep_interruptible(wait):
                cancelled = True
                break
    remaining = len(queue)
    if cancelled:
        message = (
            f"Gradual re-enrichment stopped: {attempted}/{total} item(s) attempted, "
            f"{enriched_total} enriched; saved changes remain."
        )
    elif remaining:
        message = (
            f"Gradual re-enrichment finished {rounds} round(s): {enriched_total}/{total} enriched, "
            f"{remaining} item(s) still pending (run again or let the next inventory retry)."
        )
    else:
        message = (
            f"Gradual re-enrichment finished: {enriched_total}/{total} item(s) enriched across {rounds} round(s)."
        )
    TASK_MGR.finish(message)
    return {
        "task": "gradual_reenrich", "processed": enriched_total, "total": total,
        "rounds": rounds, "deferred": deferred_total, "remaining": remaining,
        "cancelled": cancelled, "summary": message,
    }


def _batch_target_eligible(item: Dict[str, Any]) -> bool:
    """Batch targets skip needs_review/uncategorized rows.

    Metadata enrichment may bypass this gate for explicit ``media_ids`` chosen
    by the caller. The subtitle batch applies this gate to both default and
    explicit scoped targets (TMH_TASK_STANDARDS 5.8). Rows with a concrete
    category from an import path (status ``pending``) remain eligible for
    backward compatibility.
    """
    status = str(item.get("classification_status") or "").strip().lower()
    if status in ("needs_review", "uncategorized"):
        return False
    category = str(item.get("content_category") or "").strip().lower()
    return bool(category and category not in ("needs_review", "uncategorized"))


def _batch_enrich_worker(force: bool = False, media_ids: Optional[List[int]] = None) -> Dict[str, Any]:
    if media_ids is None:
        targets = [
            item
            for item in db.query_media_items(needs_enrichment=not force)
            if _batch_target_eligible(item)
        ]
        if not targets:
            message = "All media already have complete metadata, posters & duration."
            TASK_MGR.finish(message)
            return {
                "task": "batch_enrich", "processed": 0, "total": 0,
                "cancelled": False, "force": bool(force), "summary": message,
            }
        ids = [t["id"] for t in targets]
    else:
        ids = [int(mid) for mid in media_ids]
        if not ids:
            message = "No selected media items were provided for metadata enrichment."
            TASK_MGR.finish(message)
            return {
                "task": "batch_enrich", "processed": 0, "total": 0,
                "cancelled": False, "force": bool(force), "summary": message,
            }
    count = _enrich_ids_internal(ids, force=force)
    stats = getattr(count, "stats", None) or {}
    deferred = int(stats.get("deferred") or 0)
    retry_after = int(stats.get("retry_after_seconds") or 0)
    providers = [str(p) for p in (stats.get("providers") or []) if p]
    source_summary = ", ".join(
        f"{name}={count}"
        for name, count in sorted(
            (stats.get("sources") or {}).items(), key=lambda kv: (-kv[1], kv[0])
        )
    )
    source_suffix = f" ({source_summary})" if source_summary else ""
    cancelled = bool(TASK_MGR.cancellation_requested())
    if cancelled:
        message = f"Metadata enrichment stopped: {count}/{len(ids)} selected items processed. Saved changes remain in the library."
    elif deferred:
        provider_label = ", ".join(providers) or "Metadata provider"
        wait = f" Retry the remaining items after {retry_after} seconds." if retry_after > 0 else ""
        message = (
            f"Metadata enrichment finished: {count}/{len(ids)} selected items processed{source_suffix}; "
            f"{deferred} deferred because {provider_label} is rate limiting requests.{wait}"
        )
    else:
        message = f"Metadata enrichment finished: {count}/{len(ids)} selected items processed{source_suffix}. Some may have no match; review the task log."
    TASK_MGR.finish(message)
    result = {
        "task": "batch_enrich",
        "processed": int(count),
        "total": len(ids),
        "cancelled": cancelled,
        "force": bool(force),
        "summary": message,
    }
    if deferred:
        result["deferred"] = deferred
        result["retry_after_seconds"] = retry_after
    return result


def _subtitle_failure_kind(event: Dict[str, Any]) -> str:
    status = str((event or {}).get("status") or "").strip().lower()
    message = str((event or {}).get("message") or "").strip().lower()
    if status in ("failed", "deferred") or any(
        token in message
        for token in (
            "provider_unavailable",
            "provider_error",
            "rate_limit",
            "rate limit",
            "cooling",
            "http_error",
            "request_error",
            "unavailable",
        )
    ):
        return "provider"
    return "no_match"


def _subtitle_failure_backoff_seconds(event: Dict[str, Any]) -> int:
    if _subtitle_failure_kind(event) == "provider":
        return int(sub_eng.SUBTITLE_PROVIDER_FAILURE_BACKOFF_SECONDS)
    return int(sub_eng.SUBTITLE_NO_MATCH_BACKOFF_SECONDS)


def _subtitle_recent_failure(media_id: int, language: str) -> Optional[Tuple[str, int]]:
    """Return (failure kind, remaining backoff seconds) for a recent failure.

    Provider failures are treated as deferred retries; genuine no-matches are
    skipped within their longer backoff window without blocking first-run
    completion.
    """
    try:
        event = db.get_latest_subtitle_failure(int(media_id), language)
    except Exception:
        return None
    if not event:
        return None
    try:
        created = datetime.fromisoformat(str(event.get("created_at") or ""))
    except (TypeError, ValueError):
        return None
    now = datetime.now(created.tzinfo) if created.tzinfo else datetime.now()
    age = (now - created).total_seconds()
    window = _subtitle_failure_backoff_seconds(event)
    if age >= window:
        return None
    return _subtitle_failure_kind(event), max(1, int(window - max(0.0, age)))


def _execute_subtitle_batch(media_ids: Optional[List[int]] = None) -> Dict[str, Any]:
    """Language-aware subtitle batch: scan first, fetch only missing targets.

    Returns a summary dict without finishing the shared task, so inventory
    workers can run it as an automatic follow-on phase inside their own task.
    """
    result: Dict[str, Any] = {
        "summary": "", "processed": 0, "downloaded": 0,
        "total": 0, "indo_skipped": 0, "cancelled": False,
        "deferred": 0, "deferred_media_ids": [],
        "retry_after_seconds": 0, "skipped_recent_failures": 0,
        "ineligible_skipped": 0,
    }
    settings = db.get_settings()
    prefs = db.get_subtitle_preferences()
    indonesian_enabled = prefs["indonesian_enabled"]
    ineligible_skipped = 0
    if media_ids is None:
        all_targets = db.query_media_items(missing_subtitle_only=False)
        all_targets = [item for item in all_targets if _batch_target_eligible(item)]
    else:
        requested_targets = db.get_media_items_by_ids([int(mid) for mid in media_ids])
        all_targets = [item for item in requested_targets if _batch_target_eligible(item)]
        ineligible_skipped = max(0, len(requested_targets) - len(all_targets))
    result["ineligible_skipped"] = ineligible_skipped
    if not all_targets:
        if ineligible_skipped:
            result["summary"] = (
                f"Subtitle processing skipped: {ineligible_skipped} selected item(s) are "
                "needs_review/uncategorized or have no confirmed category."
            )
        else:
            result["summary"] = "No media items available for subtitle processing."
        return result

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
    result["indo_skipped"] = indo_skipped
    if not targets:
        result["summary"] = (
            f"Subtitle processing skipped: all {indo_skipped} media items are category Indo/IndonesiaMovies; "
            "subtitle search is disabled for these categories."
        )
        return result

    if TASK_MGR.cancellation_requested():
        result["cancelled"] = True
        result["summary"] = "Subtitle search cancelled before start; no changes were made."
        return result
    db.verify_subtitle_files()
    total = len(targets)
    result["total"] = total
    TASK_MGR.update(
        total=total, current=0,
        message=f"Checking subtitles for {total} eligible items; skipped {indo_skipped} Indo/IndonesiaMovies items..."
    )
    torbox_key = (settings.get("torbox_api_key") or "").strip()
    opensubtitles_key = (settings.get("opensubtitles_api_key") or "").strip()
    subdl_key = (settings.get("subdl_api_key") or "").strip()
    processed = found_count = downloaded_count = 0
    deferred_count = 0
    deferred_media_ids: List[int] = []
    deferred_retry_after = 0
    skipped_recent_failures = 0
    cloud_targets = any(item.get("source_type") == "cloud" for item in targets)
    torbox_sub_index = sub_eng.build_torbox_subtitle_index(torbox_key) if torbox_key and cloud_targets else None
    progress_lock = threading.Lock()
    batch_task_id = (
        TASK_MGR.bound_task_id()
        if callable(getattr(TASK_MGR, "bound_task_id", None))
        else None
    )

    def _process_subtitle_target(item: Dict[str, Any]) -> None:
        nonlocal processed, found_count, downloaded_count
        nonlocal deferred_count, deferred_retry_after, skipped_recent_failures
        if TASK_MGR.cancellation_requested():
            return
        media_id = int(item["id"])
        local_found = 0
        local_downloaded = 0
        local_deferred = False
        local_retry_after = 0
        local_skipped_recent = 0
        msg = ""
        log_msg = ""
        try:
            known = db.get_media_subtitles(media_id)

            # Phase 7.1 reliability guard: skip already-complete media before
            # running FFprobe or contacting any subtitle provider.
            usable_known = dual_subs.filter_usable_subtitle_tracks(known, db.CACHE_DIR)
            missing = dual_subs.plan_missing_languages(
                usable_known, indonesian_enabled=indonesian_enabled
            )
            if not missing:
                status = dual_subs.subtitle_status(
                    usable_known, indonesian_enabled=indonesian_enabled
                )
                msg = f"{item['file_name']} [{status}]"
                log_msg = f"SKIPPED: {item['file_name']} | required subtitles already available; no scan or fetch needed"
            else:
                # Scan embedded/sidecar inventory only when at least one required
                # language is missing. This preserves the Phase 6B.8 discovery path
                # without repeatedly probing already-complete items.
                local_tracks = dual_subs.scan_item_subtitles(item, torbox_api_key=torbox_key)
                if TASK_MGR.cancellation_requested():
                    return
                for local_track in local_tracks:
                    if TASK_MGR.cancellation_requested():
                        return
                    if not any(row.get("language") == local_track["language"] and row.get("subtitle_path") == local_track["subtitle_path"] and dual_subs.track_kind(row) == dual_subs.track_kind(local_track) for row in known):
                        db.upsert_media_subtitle(media_id, local_track["language"], local_track["subtitle_path"],
                            local_track.get("subtitle_source", "local"),
                            is_embedded=bool(local_track.get("is_embedded")),
                            stream_index=local_track.get("stream_index"), verified=True,
                            track_kind=local_track.get("track_kind") or dual_subs.track_kind(local_track))
                        known = db.get_media_subtitles(media_id)

                known = dual_subs.filter_usable_subtitle_tracks(known, db.CACHE_DIR)
                missing = dual_subs.plan_missing_languages(known, indonesian_enabled=indonesian_enabled)
                failure_reasons = []
                for language in missing:
                    if TASK_MGR.cancellation_requested():
                        break
                    recent_failure = _subtitle_recent_failure(media_id, language)
                    if recent_failure:
                        # SUB-02: avoid re-querying every batch for the same
                        # recent failure. Provider failures stay deferred until
                        # their short backoff expires; genuine no-matches are
                        # skipped for the longer no-match window without
                        # blocking first-run completion. Per-item searches
                        # remain explicit and are not throttled by this check.
                        failure_kind, remaining_backoff = recent_failure
                        if failure_kind == "provider":
                            local_deferred = True
                            failure_reasons.append("provider_unavailable_backoff")
                            local_retry_after = max(local_retry_after, int(remaining_backoff))
                            break
                        local_skipped_recent += 1
                        failure_reasons.append("recent_failure_backoff")
                        continue
                    diagnostics = []
                    try:
                        result = sub_eng.fetch_subtitle_for_language(
                            item, language, torbox_api_key=torbox_key, torbox_sub_index=torbox_sub_index,
                            opensubtitles_api_key=opensubtitles_key,
                            subdl_api_key=subdl_key,
                            available_tracks=known,
                            diagnostics=diagnostics,
                        )
                    except sub_eng.SubtitleProviderError:
                        # SUB-01: provider outage/cooldown is not a genuine
                        # no-match. Keep the item retryable and record a
                        # distinct failed event instead of "missing".
                        if TASK_MGR.cancellation_requested():
                            break
                        local_deferred = True
                        failure_reasons.append("provider_unavailable")
                        retry_after = max(
                            (
                                int(row.get("retry_after_seconds") or 0)
                                for row in sub_eng.subtitle_provider_states()
                            ),
                            default=0,
                        )
                        local_retry_after = max(local_retry_after, retry_after)
                        db.record_media_process_event(
                            media_id, "subtitle", "failed",
                            f"Subtitle provider unavailable for {language.upper()}. Reason: provider_unavailable.",
                            language=language,
                        )
                        break
                    if TASK_MGR.cancellation_requested():
                        break
                    if result and result.get("subtitle_path") and result.get("subtitle_lang") == language:
                        db.upsert_media_subtitle(media_id, language, result["subtitle_path"],
                            result.get("subtitle_source") or "auto",
                            is_embedded=bool(result.get("is_embedded", False)),
                            stream_index=result.get("stream_index"), verified=True,
                            track_kind=result.get("track_kind") or dual_subs.track_kind(result))
                        known = dual_subs.filter_usable_subtitle_tracks(db.get_media_subtitles(media_id), db.CACHE_DIR)
                        local_downloaded += 1
                    else:
                        failure_reasons.extend(diagnostics)
                        db.record_media_process_event(
                            media_id, "subtitle", "missing",
                            (
                                f"Subtitle {language.upper()} not found. "
                                f"Reason: {', '.join(sorted(set(diagnostics))) or 'provider_no_match'}."
                            ),
                            language=language,
                        )
                status = dual_subs.subtitle_status(known, indonesian_enabled=indonesian_enabled)
                if status in ("Ready", "Complete"):
                    local_found = 1
                msg = f"{item['file_name']} [{status}]"
                log_msg = (
                    f"{status}: {item['file_name']} | missing searched: "
                    f"{','.join(missing) or 'none'}"
                    + (
                        f" | reasons: {','.join(sorted(set(failure_reasons)))}"
                        if failure_reasons else ""
                    )
                )
        except Exception as exc:
            if TASK_MGR.cancellation_requested():
                return
            db.record_media_process_event(
                media_id, "subtitle", "failed",
                f"Subtitle check failed ({type(exc).__name__}).",
            )
            msg = f"Subtitle error: {item['file_name']}"
            log_msg = f"ERROR: {item['file_name']}: {exc}"

        if TASK_MGR.cancellation_requested():
            return
        with progress_lock:
            if TASK_MGR.cancellation_requested():
                return
            processed += 1
            found_count += local_found
            downloaded_count += local_downloaded
            skipped_recent_failures += local_skipped_recent
            if local_deferred:
                deferred_count += 1
                deferred_media_ids.append(media_id)
                deferred_retry_after = max(deferred_retry_after, local_retry_after)
            prefix = f"Dual subtitles ({processed}/{total}): " if not msg.startswith("Subtitle error:") else ""
            TASK_MGR.update(
                current=processed,
                total=total,
                message=f"{prefix}{msg}",
                log_line=log_msg,
            )

    def _run_subtitle_target(item: Dict[str, Any]) -> None:
        # Pool threads are not bound by job_registry. Without this, cancellation
        # checks and TASK_MGR.update resolve to whichever task is newest in the
        # global registry instead of this batch task.
        if batch_task_id and callable(getattr(TASK_MGR, "bind_thread", None)):
            TASK_MGR.bind_thread(batch_task_id)
        try:
            _process_subtitle_target(item)
        finally:
            if batch_task_id and callable(getattr(TASK_MGR, "unbind_thread", None)):
                TASK_MGR.unbind_thread(batch_task_id)

    executor = ThreadPoolExecutor(max_workers=4)
    futures = [executor.submit(_run_subtitle_target, item) for item in targets]
    cancelled_in_loop = False
    try:
        for future in as_completed(futures):
            if TASK_MGR.cancellation_requested():
                cancelled_in_loop = True
                for pending in futures:
                    pending.cancel()
                break
            future.result()
    except BaseException:
        for pending in futures:
            pending.cancel()
        executor.shutdown(wait=True, cancel_futures=True)
        raise
    else:
        if cancelled_in_loop:
            executor.shutdown(wait=True, cancel_futures=True)
        else:
            executor.shutdown(wait=True)

    cancelled_now = TASK_MGR.cancellation_requested()
    stats = (
        {"ready": 0, "complete": 0}
        if cancelled_now
        else db.get_subtitle_language_stats(indonesian_enabled=indonesian_enabled)
    )
    result["processed"] = processed
    result["downloaded"] = downloaded_count
    result["deferred"] = deferred_count
    result["deferred_media_ids"] = sorted(set(deferred_media_ids))
    result["retry_after_seconds"] = deferred_retry_after
    result["skipped_recent_failures"] = skipped_recent_failures
    if cancelled_now or TASK_MGR.cancellation_requested():
        result["cancelled"] = True
        result["summary"] = (
            f"Subtitle search stopped: {processed}/{total} selected items checked; "
            f"downloaded this run: {downloaded_count}. Saved changes remain in the library."
        )
        return result
    summary = (
        f"Dual-language subtitle scan completed. English-ready: {stats['ready'] + stats['complete']}; "
        f"Complete: {stats['complete']}; downloaded this run: {downloaded_count}; "
        f"Indo skipped: {indo_skipped}."
    )
    if ineligible_skipped:
        summary += f" Ineligible skipped: {ineligible_skipped}."
    if deferred_count:
        summary += (
            f" {deferred_count} item(s) deferred because a subtitle provider was unavailable"
            + (f" (retry after {deferred_retry_after}s)." if deferred_retry_after > 0 else ".")
        )
    if skipped_recent_failures:
        summary += f" Skipped {skipped_recent_failures} recent failure(s) within backoff."
    result["summary"] = summary
    return result


def _batch_subtitle_worker(media_ids: Optional[List[int]] = None) -> Dict[str, Any]:
    result = _execute_subtitle_batch(media_ids)
    summary = result.get("summary") or "Subtitle search finished."
    TASK_MGR.finish(summary)
    return {"task": "batch_subtitle", **result, "summary": summary}


def _poster_audit_worker(dry_run: bool = True) -> Dict[str, Any]:
    """Validate cached poster files and flag stale ``found``/``manual`` rows.

    Provider-free and idempotent. Dry run is the default; a real repair only
    runs when the caller explicitly passes ``dry_run=False``. Only
    ``poster_status``, ``poster_error`` and ``poster_checked_at`` change;
    chosen URLs, local paths, sources, manual locks and ``updated_at`` stay
    untouched.
    """
    dry_run = True if dry_run is None else bool(dry_run)
    mode = "dry run" if dry_run else "repair"
    TASK_MGR.update(total=0, current=0, message=f"Poster audit ({mode})...")

    def _progress(scanned: int, total: int) -> None:
        TASK_MGR.update(
            current=scanned,
            total=total,
            message=f"Poster audit ({mode}): {scanned}/{total} checked",
        )

    try:
        summary = db.reconcile_stale_poster_paths(
            dry_run=dry_run,
            should_cancel=TASK_MGR.raise_if_cancelled,
            on_progress=_progress,
        )
        if dry_run:
            message = (
                f"Poster audit dry run completed: {summary['stale']} stale of "
                f"{summary['scanned']} checked; no changes written."
            )
        else:
            message = (
                f"Poster audit completed: {summary['repaired']} repaired, "
                f"{summary['skipped']} skipped of {summary['stale']} stale; "
                f"{summary['scanned']} checked."
            )
        result = {"task": "poster_audit", "ok": True, **summary, "summary": message}
        TASK_MGR.set_result(result)
        TASK_MGR.finish(message)
        return result
    except TaskCancelled:
        TASK_MGR.finish("Poster audit cancelled by user. Saved changes were kept.")
        raise
    except Exception as exc:
        TASK_MGR.fail(f"Poster audit failed: {exc}")
        return {"task": "poster_audit", "ok": False, "error": str(exc)}


def _auto_enrich_eligible(item: Dict[str, Any]) -> bool:
    """Only confirmed categories enter automatic metadata/subtitle follow-ons."""
    status = str(item.get("classification_status") or "").strip().lower()
    category = str(item.get("content_category") or "").strip().lower()
    if status not in ("classified", "manually_classified"):
        return False
    return bool(category and category not in ("uncategorized", "needs_review"))


def _inventory_post_enrichment(new_media_ids: Optional[List[int]] = None) -> Dict[str, Any]:
    """Automatic enrich -> subtitle follow-on after a successful inventory.

    * Fresh install (first-run marker absent): process the initial Library once,
      then persist the marker so this never repeats.
    * Later inventories: process only new videos discovered outside TMH
      (``new_media_ids`` from Scan Local or full Sync Cloud).
    * Auto-added downloads do not call this helper; they only use source hints.

    Runs inside the inventory task lock and only touches confirmed categories,
    preserving manual titles, categories, covers and subtitle choices.
    """
    result: Dict[str, Any] = {
        "first_run": False,
        "enriched": 0,
        "subtitle_processed": 0,
        "subtitle_downloaded": 0,
        "subtitle_deferred": 0,
        "subtitle_retry_after_seconds": 0,
        "completed": False,
        "summary": "",
    }
    try:
        first_run = not db.is_first_run_library_bootstrap_completed()
    except Exception as exc:
        logger.warning(
            "Automatic inventory enrichment skipped; first-run marker unavailable (%s).",
            type(exc).__name__,
        )
        return result
    try:
        pending_ids = db.get_inventory_followup_pending_ids()
    except Exception as exc:
        logger.warning(
            "Automatic inventory enrichment could not read its pending queue (%s).",
            type(exc).__name__,
        )
        pending_ids = []
    try:
        if TASK_MGR.cancellation_requested():
            return result
        if first_run:
            result["first_run"] = True
            enrich_ids = [
                int(item["id"])
                for item in db.query_media_items(needs_enrichment=True)
                if _auto_enrich_eligible(item)
            ]
            subtitle_ids = [
                int(item["id"])
                for item in db.query_media_items()
                if _auto_enrich_eligible(item)
            ]
        else:
            wanted: List[int] = []
            seen = set()
            for raw_id in list(new_media_ids or []) + pending_ids:
                try:
                    media_id = int(raw_id)
                except (TypeError, ValueError):
                    continue
                if media_id > 0 and media_id not in seen:
                    seen.add(media_id)
                    wanted.append(media_id)
            if not wanted:
                if pending_ids:
                    db.clear_inventory_followup_pending_ids()
                result["completed"] = True
                return result
            items = db.get_media_items_by_ids(wanted)
            eligible = [int(item["id"]) for item in items if _auto_enrich_eligible(item)]
            if not eligible:
                if pending_ids:
                    db.clear_inventory_followup_pending_ids()
                result["completed"] = True
                return result
            enrich_ids = eligible
            subtitle_ids = eligible

        deferred_enrich_ids: List[int] = []
        if enrich_ids:
            TASK_MGR.update(
                stage="Enrich metadata",
                total=len(enrich_ids),
                current=0,
                message=(
                    f"First-run library setup: enriching metadata for {len(enrich_ids)} item(s)..."
                    if first_run else
                    f"New videos: enriching metadata for {len(enrich_ids)} item(s)..."
                ),
            )
            enrich_result = _enrich_ids_internal(enrich_ids)
            result["enriched"] = int(enrich_result or 0)
            enrich_stats = getattr(enrich_result, "stats", None) or {}
            if int(enrich_stats.get("deferred") or 0):
                result["enrich_deferred"] = int(enrich_stats.get("deferred") or 0)
                result["enrich_retry_after_seconds"] = int(
                    enrich_stats.get("retry_after_seconds") or 0
                )
                deferred_enrich_ids = list(enrich_ids)

        sub_cancelled = False
        sub_deferred = False
        sub_deferred_ids: List[int] = []
        if subtitle_ids and not TASK_MGR.cancellation_requested():
            TASK_MGR.update(
                stage="Search subtitles",
                total=len(subtitle_ids),
                current=0,
                message=f"Checking subtitles for {len(subtitle_ids)} item(s)...",
            )
            sub_result = _execute_subtitle_batch(subtitle_ids)
            result["subtitle_processed"] = int(sub_result.get("processed") or 0)
            result["subtitle_downloaded"] = int(sub_result.get("downloaded") or 0)
            result["subtitle_deferred"] = int(sub_result.get("deferred") or 0)
            result["subtitle_retry_after_seconds"] = int(
                sub_result.get("retry_after_seconds") or 0
            )
            sub_deferred = bool(result.get("subtitle_deferred"))
            if sub_deferred:
                for raw_id in (sub_result.get("deferred_media_ids") or []):
                    try:
                        media_id = int(raw_id)
                    except (TypeError, ValueError):
                        continue
                    if media_id > 0 and media_id not in sub_deferred_ids:
                        sub_deferred_ids.append(media_id)
                if not sub_deferred_ids:
                    sub_deferred_ids = [int(mid) for mid in subtitle_ids]
            sub_cancelled = bool(sub_result.get("cancelled"))

        cancelled = bool(TASK_MGR.cancellation_requested()) or sub_cancelled
        # A rate-limit/provider-unavailable deferral leaves the chain
        # incomplete: do not mark the first run as bootstrapped and keep the
        # deferred targets queued so the next inventory retries them.
        enrich_deferred = bool(result.get("enrich_deferred"))
        if not cancelled:
            if first_run and not enrich_deferred and not sub_deferred:
                db.mark_first_run_library_bootstrap_completed()
            if enrich_deferred or sub_deferred:
                pending_to_add = list(deferred_enrich_ids)
                for media_id in sub_deferred_ids:
                    if media_id not in pending_to_add:
                        pending_to_add.append(media_id)
                try:
                    if pending_to_add:
                        db.add_inventory_followup_pending_ids(pending_to_add)
                except Exception as exc:
                    logger.warning(
                        "Automatic inventory enrichment deferred items could not be queued (%s).",
                        type(exc).__name__,
                    )
            else:
                try:
                    db.clear_inventory_followup_pending_ids()
                except Exception as exc:
                    logger.warning(
                        "Automatic inventory enrichment finished but its pending queue could not be cleared (%s).",
                        type(exc).__name__,
                    )
        result["completed"] = not cancelled and not enrich_deferred and not sub_deferred
        if not cancelled:
            label = "First-run library setup" if first_run else "New videos"
            parts = [f"{result['enriched']} metadata-enriched"]
            if result.get("enrich_deferred"):
                retry_after = int(result.get("enrich_retry_after_seconds") or 0)
                parts.append(
                    f"{result['enrich_deferred']} deferred for provider rate limit"
                    + (f" (retry after {retry_after}s)" if retry_after > 0 else "")
                )
            if result.get("subtitle_deferred"):
                retry_after = int(result.get("subtitle_retry_after_seconds") or 0)
                parts.append(
                    f"{result['subtitle_deferred']} subtitle-provider deferred"
                    + (f" (retry after {retry_after}s)" if retry_after > 0 else "")
                )
            if subtitle_ids:
                parts.append(
                    f"{result['subtitle_processed']} subtitle-checked, "
                    f"{result['subtitle_downloaded']} subtitle(s) downloaded"
                )
            result["summary"] = f"{label}: " + ", ".join(parts) + "."
            if enrich_deferred or sub_deferred:
                result["summary"] += " Deferred items will be retried on the next inventory."
    except Exception as exc:
        logger.warning("Automatic inventory enrichment failed: %s", type(exc).__name__)
        result["error"] = type(exc).__name__
    return result
