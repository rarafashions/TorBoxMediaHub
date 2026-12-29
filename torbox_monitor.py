"""TorBox download monitor and the in-memory import-hint registry."""

import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import database_manager as db
import job_registry
import metadata_engine as meta_eng
from download_service import normalize_poster_promise
from roxxy_module import invalidate_library_index
from task_state import TASK_MGR, TaskCancelled, task_label
from torbox_api import TORBOX_API_BASE

# TorBox disurvei hanya selama ada item yang dipantau. Sepuluh detik cukup untuk
# menampilkan progres tanpa membanjiri API dengan permintaan tiap 5 detik.
TORBOX_WATCH_POLL_SECONDS = 10
# ST-4: backoff setelah auto-import ditolak lock task atau gagal, supaya monitor
# tidak melakukan requeue + fetch + dispatch berulang setiap poll.
TORBOX_IMPORT_BACKOFF_SECONDS = 30
TORBOX_IMPORT_BACKOFF_MAX_SECONDS = 300
# Recently imported entries stay readable for the series panel (which dedupes by
# key) without growing the in-memory monitor forever.
TORBOX_RECENT_IMPORT_TTL_SECONDS = 900
TORBOX_MONITOR_TIMEOUT_SECONDS = 15


def _auto_import_retry_delay(attempts: int) -> float:
    exponent = max(0, int(attempts) - 1)
    return float(min(TORBOX_IMPORT_BACKOFF_MAX_SECONDS, TORBOX_IMPORT_BACKOFF_SECONDS * (2 ** exponent)))

# Phase 8.4.0: preserve Discovery category and poster across WebDL completion/import.
_TORBOX_IMPORT_HINTS: Dict[str, Dict[str, Any]] = {}
_TORBOX_IMPORT_HINTS_LOCK = threading.Lock()

# The monitor runs inside app.py's import graph but cannot import the app
# module itself. The two app-local collaborators are injected once the module
# has finished defining them.
_sync_worker: Optional[Callable[..., None]] = None
_delete_media_physical: Optional[Callable[..., Dict[str, Any]]] = None


def configure_import_runtime(
    sync_worker: Callable[..., None],
    delete_media_physical: Callable[..., Dict[str, Any]],
) -> None:
    """Wire the app-local import collaborators into the monitor."""
    global _sync_worker, _delete_media_physical
    _sync_worker = sync_worker
    _delete_media_physical = delete_media_physical


def _fetch_monitored_states(
    snapshot: Dict[str, Dict[str, Any]],
    headers: Dict[str, str],
) -> Dict[str, Dict[str, Any]]:
    """Fetch only monitored TorBox parents, with a per-kind list fallback."""
    endpoints = {
        "torrent": "torrents/mylist",
        "usenet": "usenet/mylist",
        "webdl": "webdl/mylist",
    }
    states: Dict[str, Dict[str, Any]] = {}
    watched_by_kind: Dict[str, List[Tuple[str, str]]] = {}
    for key, entry in snapshot.items():
        kind = str(entry.get("kind") or "").strip().lower()
        item_id = key.split(":", 1)[1] if ":" in key else ""
        if kind in endpoints and item_id:
            watched_by_kind.setdefault(kind, []).append((key, item_id))

    for kind, watched in watched_by_kind.items():
        endpoint = f"{TORBOX_API_BASE}/{endpoints[kind]}"
        fallback_to_list = False
        seen_ids = set()
        for key, item_id in watched:
            if item_id in seen_ids:
                continue
            seen_ids.add(item_id)
            try:
                response = meta_eng.HTTP_SESSION.get(
                    endpoint,
                    headers=headers,
                    params={"id": item_id, "bypass_cache": "true"},
                    timeout=TORBOX_MONITOR_TIMEOUT_SECONDS,
                )
                if response.status_code != 200:
                    fallback_to_list = True
                    break
                payload = response.json()
                row = payload.get("data") if isinstance(payload, dict) else None
                if not isinstance(row, dict):
                    # A list response is accepted for compatibility with API
                    # proxies that ignore the id parameter.
                    if isinstance(row, list):
                        row = next(
                            (
                                candidate for candidate in row
                                if isinstance(candidate, dict)
                                and str(candidate.get("id") or "") == item_id
                            ),
                            None,
                        )
                    if not isinstance(row, dict):
                        fallback_to_list = True
                        break
                states[f"{kind}:{item_id}"] = row
            except Exception:
                fallback_to_list = True
                break

        if not fallback_to_list:
            continue
        try:
            response = meta_eng.HTTP_SESSION.get(
                endpoint,
                headers=headers,
                params={"bypass_cache": "true"},
                timeout=TORBOX_MONITOR_TIMEOUT_SECONDS,
            )
            if response.status_code != 200:
                continue
            payload = response.json()
            rows = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(rows, dict):
                rows = [rows]
            if not isinstance(rows, list):
                continue
            wanted = {item_id for _, item_id in watched}
            for row in rows:
                if not isinstance(row, dict):
                    continue
                item_id = str(row.get("id") or "")
                if item_id in wanted:
                    states[f"{kind}:{item_id}"] = row
        except Exception:
            continue
    return states


def _forget_import_hints(keys: Any) -> None:
    """Buang hint in-memory setelah item selesai diimpor atau kedaluwarsa.

    Salinan persisten di DB (``get_torbox_import_hint``) tetap dipakai saat
    impor ulang, jadi menghapus entri ini tidak menghilangkan metadata.
    """
    wanted = {keys} if isinstance(keys, str) else {k for k in (keys or []) if k}
    if not wanted:
        return
    with _TORBOX_IMPORT_HINTS_LOCK:
        for key in wanted:
            _TORBOX_IMPORT_HINTS.pop(key, None)


class TorboxDownloadMonitor:
    """Monitors active TorBox cloud downloads and auto-imports + enriches them once finished."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.watched_items: Dict[str, Dict[str, Any]] = {}
        self.syncing_items: List[Dict[str, Any]] = []
        self.recently_imported: List[Dict[str, Any]] = []
        self._thread_started: bool = False

    def track(
        self,
        kind: str,
        item_id: str,
        title: str,
        series_title: str = "",
        category: str = "",
        season: int = 1,
        replace_media_id: Optional[int] = None,
        delete_remote_on_replace: bool = True,
        poster_url: str = "",
        poster: Optional[Dict[str, Any]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        subtitles: Optional[List[Dict[str, Any]]] = None,
        expected_filename: str = "",
        episode: Optional[int] = None,
        source_label: str = "",
    ) -> None:
        if not item_id:
            return
        key = f"{kind}:{item_id}"
        promise = normalize_poster_promise(poster)
        if not poster_url:
            poster_url = promise["url"]
        hint_payload: Dict[str, Any] = {}
        # The promise travels with the hint so the import worker can resolve a
        # pending cover once, or record why the cover is missing.
        hint_payload["poster"] = dict(promise)
        if isinstance(metadata, dict) and metadata:
            hint_payload["meta"] = metadata
        if isinstance(subtitles, list) and subtitles:
            hint_payload["subtitles"] = subtitles
        if expected_filename:
            hint_payload["expected_filename"] = expected_filename
        # Episode search knows exactly which episode the user asked for. Carry
        # that through the import hint so a single-file download lands on the
        # right episode even when the release name is ambiguous.
        if series_title:
            series_hint: Dict[str, Any] = {"title": series_title}
            try:
                if season:
                    series_hint["season"] = int(season)
                if episode:
                    series_hint["episode"] = int(episode)
            except (TypeError, ValueError):
                pass
            hint_payload["series"] = series_hint
        with self._lock:
            existing = self.watched_items.get(key) or {}
            self.watched_items[key] = {
                "key": key,
                "kind": kind,
                "item_id": str(item_id),
                "title": title or f"{kind} #{item_id}",
                "series_title": series_title,
                "category": category,
                "source_label": source_label or str((metadata or {}).get("_metadataSource") or ""),
                "poster_url": poster_url or "",
                "season": season,
                "episode": int(episode) if episode else None,
                "replace_media_id": int(replace_media_id) if replace_media_id else None,
                "delete_remote_on_replace": bool(delete_remote_on_replace),
                "progress": 0.0,
                "download_state": "queued",
                "finished": False,
                "library_stage": "",
                "library_message": "",
                "stages": [],
                "added_at": time.time(),
                # Keep an active backoff schedule when the same key is tracked
                # again (for example after a requeue) instead of resetting it.
                "next_attempt_at": float(existing.get("next_attempt_at") or 0.0),
                "retry_attempts": int(existing.get("retry_attempts") or 0),
            }
            with _TORBOX_IMPORT_HINTS_LOCK:
                _TORBOX_IMPORT_HINTS[key] = {
                    "content_category": category if category in db.VALID_CATEGORIES else "uncategorized",
                    "poster_url": poster_url or "",
                    "metadata": hint_payload,
                }
            try:
                db.save_torbox_import_hint(kind, str(item_id), category, poster_url, hint_payload)
            except Exception as hint_exc:
                print(f"[TorBoxImportHint] Persistence warning: {hint_exc}")
            if not self._thread_started:
                self._thread_started = True
                threading.Thread(target=self._loop, daemon=True).start()

    def watch_entry_state(self, kind: str, item_id: str) -> Dict[str, Any]:
        """Peek at one monitored entry without mutating the watchlist."""
        key = f"{kind}:{item_id}"
        with self._lock:
            entry = self.watched_items.get(key)
            if entry is None:
                if any(item.get("key") == key for item in self.syncing_items):
                    # Already moved to the auto-import queue: cancel is closed.
                    return {"found": True, "finished": True, "key": key}
                return {"found": False, "finished": False, "key": key}
            finished = bool(entry.get("finished")) or entry.get("library_stage") in (
                "queued",
                "importing",
            )
            return {"found": True, "finished": finished, "key": key}

    def cancel(self, kind: str, item_id: str) -> Dict[str, Any]:
        """Cancel a non-finished monitored TorBox download (user-initiated).

        The monitor row is dropped, the import hint is forgotten, and the entry
        is removed from the syncing list. ``recently_imported`` is not touched:
        the item was never imported, so there is no completion event to report.
        Returns a small status payload so the route can shape the HTTP response.
        """
        key = f"{kind}:{item_id}"
        result: Dict[str, Any] = {"ok": False, "found": False, "finished": False, "key": key}
        with self._lock:
            entry = self.watched_items.get(key)
            if entry is None:
                if any(item.get("key") == key for item in self.syncing_items):
                    result["found"] = True
                    result["finished"] = True
                return result
            result["found"] = True
            if bool(entry.get("finished")) or entry.get("library_stage") in (
                "queued",
                "importing",
            ):
                # Already complete or mid-import: auto-add must continue; the UI
                # disables Cancel in this state, so this is only a safety guard.
                result["finished"] = True
                return result
            del self.watched_items[key]
            result["ok"] = True
            result["entry"] = dict(entry)
        _forget_import_hints(key)
        return result

    def restore_cancelled(self, kind: str, item_id: str, entry: Optional[Dict[str, Any]]) -> bool:
        """Put a cancelled entry back when the TorBox delete did not go through.

        The in-memory hint was already forgotten by ``cancel``; the persistent DB
        copy in ``torbox_import_hints`` is still read by the import collector, so
        the restored entry keeps its category, cover and metadata.
        """
        if not isinstance(entry, dict):
            return False
        key = f"{kind}:{item_id}"
        with self._lock:
            if key in self.watched_items:
                return False
            self.watched_items[key] = entry
        return True

    def set_library_progress(self, keys: Any, stage: str, message: str, status: str = "ok") -> None:
        """Update the import stage shown under a completed cloud download.

        ``stages`` keeps an ordered per-stage history so the Downloads view can
        show a checklist (Meta ✓ · Cover ✓ · Subtitles ✓ · Library ✓) instead of
        a single line that only remembers the latest step. A repeated stage
        replaces its earlier record so an in-progress "run" entry becomes the
        final "ok"/"warn" result in place.
        """
        wanted = {keys} if isinstance(keys, str) else set(keys or [])
        if not wanted:
            return
        with self._lock:
            for entry in self.syncing_items:
                if entry.get("key") in wanted:
                    entry["library_stage"] = stage
                    entry["library_message"] = message
                    stages = entry.setdefault("stages", [])
                    record = {"stage": stage, "message": message, "status": status}
                    for index, existing in enumerate(stages):
                        if existing.get("stage") == stage:
                            stages[index] = record
                            break
                    else:
                        stages.append(record)

    def status(self, consume_imported: bool = True) -> Dict[str, Any]:
        """Snapshot the monitor.

        ``consume_imported=False`` lets a second surface (the series panel) read
        the same completion event without stealing it from the Downloads view.
        Entries are pruned by age so a peek cannot keep them forever.
        """
        now = time.time()
        with self._lock:
            active = list(self.watched_items.values())
            syncing = list(self.syncing_items)
            fresh = [
                entry
                for entry in self.recently_imported
                if now - float(entry.get("imported_at") or 0.0) <= TORBOX_RECENT_IMPORT_TTL_SECONDS
            ]
            self.recently_imported = fresh
            imported = list(fresh)
            if consume_imported:
                self.recently_imported = []
        return {
            "active_count": len(active) + len(syncing),
            "active": active,
            "syncing": syncing,
            "newly_imported": imported,
        }

    def _requeue_completed_entries(
        self,
        completed_entries: List[Dict[str, Any]],
        backoff: bool = False,
    ) -> None:
        """Put completed downloads back in the watch list after a failed start."""
        done_keys = {entry["key"] for entry in completed_entries}
        now = time.time()
        with self._lock:
            for entry in completed_entries:
                clean = {key: value for key, value in entry.items() if key != "_remote"}
                if backoff:
                    attempts = int(clean.get("retry_attempts") or 0) + 1
                    clean["retry_attempts"] = attempts
                    clean["next_attempt_at"] = now + _auto_import_retry_delay(attempts)
                self.watched_items[clean["key"]] = clean
            self.syncing_items = [
                item for item in self.syncing_items if item["key"] not in done_keys
            ]

    def _dispatch_auto_import(self, completed_entries: List[Dict[str, Any]]) -> bool:
        """Start auto-import as a tracked background job without blocking the loop."""
        label = task_label("auto_import_torbox")
        message = f"Auto-importing {len(completed_entries)} completed TorBox download(s)..."
        if not TASK_MGR.start("auto_import_torbox", message, label=label):
            # Never bypass the shared task lock. Re-queue completed items with
            # backoff so they can be imported after the foreground task finishes.
            self._requeue_completed_entries(completed_entries, backoff=True)
            return False
        try:
            job_registry.spawn(
                "auto_import_torbox",
                self._run_auto_import,
                (completed_entries,),
                label=label,
            )
        except Exception as exc:
            TASK_MGR.fail(f"Failed to start automatic import: {exc}")
            self._requeue_completed_entries(completed_entries, backoff=True)
            return False
        return True

    def _run_auto_import(self, completed_entries: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Import completed downloads in the spawned job thread and publish state."""
        imported_successfully = False
        skipped_items: Dict[str, Any] = {}
        done_keys = {entry["key"] for entry in completed_entries}
        try:
            if _sync_worker is None or _delete_media_physical is None:
                raise RuntimeError("TorBox import runtime is not configured.")
            sync_result = _sync_worker(
                incremental_entries=completed_entries,
            ) or {}
            skipped_items = sync_result.get("skipped") or {}
            imported_successfully = True
            for entry in completed_entries:
                rep_id = entry.get("replace_media_id")
                # AA-01: only delete the replaced Library item when this entry
                # was actually imported; a skipped entry must keep the old media.
                if rep_id and entry["key"] not in skipped_items:
                    try:
                        _delete_media_physical(
                            int(rep_id),
                            delete_local=True,
                            delete_remote=bool(entry.get("delete_remote_on_replace", True)),
                            require_physical=False,
                        )
                    except Exception as del_exc:
                        print(
                            f"[TorboxDownloadMonitor] Replace delete error for #{rep_id}: {del_exc}"
                        )
            return {
                "imported": len(completed_entries),
                "skipped": sorted(skipped_items.keys()),
            }
        except TaskCancelled:
            # AA-02: cancellation keeps the completed entries in the watcher
            # (with backoff) so a user-cancelled import is not lost until the
            # next full sync.
            self._requeue_completed_entries(completed_entries, backoff=True)
            raise
        except BaseException:
            # AA-02: a failed auto-import returns the entries to the watcher with
            # backoff instead of dropping them until the next full sync.
            self._requeue_completed_entries(completed_entries, backoff=True)
            raise
        finally:
            if imported_successfully:
                with self._lock:
                    self.syncing_items = [
                        item for item in self.syncing_items if item["key"] not in done_keys
                    ]
                    imported_at = time.time()
                    for imported_entry in completed_entries:
                        imported_entry.pop("_remote", None)
                        skip_info = skipped_items.get(imported_entry["key"]) or {}
                        if skip_info:
                            imported_entry["skipped"] = True
                            imported_entry["library_stage"] = "skipped"
                            imported_entry["library_message"] = (
                                skip_info.get("message")
                                or "No supported video files; not imported into Library."
                            )
                        imported_entry["imported_at"] = imported_at
                    self.recently_imported.extend(completed_entries)
                TASK_MGR.update(
                    message=(
                        f"Auto-import finished: {len(completed_entries)} "
                        "TorBox download(s) processed."
                    )
                )
                # Hint sudah dipakai impor ini; salinan persisten di DB
                # (get_torbox_import_hint) tetap tersedia untuk impor ulang.
                _forget_import_hints(done_keys)
                # Judul yang baru masuk Library harus langsung tampil
                # sebagai IN LIBRARY pada pengecekan badge berikutnya.
                if any(not entry.get("skipped") for entry in completed_entries):
                    invalidate_library_index()
            else:
                with self._lock:
                    self.syncing_items = [
                        item for item in self.syncing_items if item["key"] not in done_keys
                    ]

    def _loop(self) -> None:
        while True:
            time.sleep(TORBOX_WATCH_POLL_SECONDS)
            with self._lock:
                if not self.watched_items:
                    self._thread_started = False
                    return
            if TASK_MGR.has_active_heavy():
                # ST-4: a heavy task owns the shared lock. Do not touch TorBox
                # or retry dispatch every poll; try again after it finishes.
                continue
            with self._lock:
                now = time.time()
                snapshot = {
                    key: entry
                    for key, entry in self.watched_items.items()
                    if float(entry.get("next_attempt_at") or 0.0) <= now
                }
            if not snapshot:
                continue

            settings = db.get_settings()
            api_key = (settings.get("torbox_api_key") or "").strip()
            if not api_key:
                continue

            headers = {"Authorization": f"Bearer {api_key}"}
            torbox_state: Dict[str, Dict[str, Any]] = {}

            torbox_state = _fetch_monitored_states(snapshot, headers)

            completed_entries: List[Dict[str, Any]] = []
            with self._lock:
                for key, entry in list(self.watched_items.items()):
                    # No silent time-based expiry: an entry stays monitored while
                    # it is still alive (or until it finishes, fails with a
                    # terminal TorBox state, or the user cancels it). The old
                    # 6-hour drop made a transient "processing" state look like
                    # a permanent failure even when TorBox later made the files
                    # available.
                    if key not in snapshot:
                        continue

                    remote = torbox_state.get(key)
                    if not remote:
                        continue

                    prog = float(remote.get("progress") or 0.0)
                    state_txt = str(remote.get("download_state") or "downloading")
                    low_state = state_txt.strip().lower()
                    # Only terminal TorBox states are failures. A finished-but-
                    # not-yet-present usenet/torrent item is still being
                    # prepared by TorBox; treating it as failed immediately made
                    # auto-add silently drop valid downloads. The user decides
                    # when to stop waiting via the Cancel action.
                    is_failed = low_state in ("error", "failed", "deleted")
                    is_done = (not is_failed) and bool(remote.get("download_finished")) and (
                        remote.get("download_present") is not False
                    )

                    entry["progress"] = round(prog * 100, 1) if prog <= 1.0 else round(prog, 1)
                    entry["download_state"] = state_txt
                    entry["finished"] = is_done

                    if is_failed:
                        entry["library_stage"] = "failed"
                        entry["library_message"] = (
                            f"TorBox download {low_state}."
                        )
                        entry["imported_at"] = time.time()
                        self.recently_imported.append(dict(entry))
                        del self.watched_items[key]
                        _forget_import_hints(key)
                        continue

                    if is_done:
                        entry["library_stage"] = "queued"
                        entry["library_message"] = "Waiting for Library import…"
                        completed_entry = dict(entry)
                        # Keep the already-fetched parent response private for
                        # the incremental sync worker. It is removed before
                        # the entry is returned by the status API.
                        completed_entry["_remote"] = dict(remote)
                        completed_entries.append(completed_entry)
                        del self.watched_items[key]

                if completed_entries:
                    self.syncing_items.extend(
                        {key: value for key, value in entry.items() if key != "_remote"}
                        for entry in completed_entries
                    )

            if completed_entries:
                # Spawn the import as a tracked job; the monitor loop keeps
                # polling TorBox and never waits for the import to finish.
                self._dispatch_auto_import(completed_entries)


TORBOX_MONITOR = TorboxDownloadMonitor()
