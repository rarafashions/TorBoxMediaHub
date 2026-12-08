"""TorBox download monitor and the in-memory import-hint registry."""

import threading
import time
from typing import Any, Callable, Dict, List, Optional

import database_manager as db
import metadata_engine as meta_eng
from roxxy_module import invalidate_library_index
from task_state import TASK_MGR
from torbox_api import TORBOX_API_BASE

# TorBox disurvei hanya selama ada item yang dipantau. Sepuluh detik cukup untuk
# menampilkan progres tanpa membanjiri API dengan permintaan tiap 5 detik.
TORBOX_WATCH_POLL_SECONDS = 10
# Recently imported entries stay readable for the series panel (which dedupes by
# key) without growing the in-memory monitor forever.
TORBOX_RECENT_IMPORT_TTL_SECONDS = 900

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
        metadata: Optional[Dict[str, Any]] = None,
        subtitles: Optional[List[Dict[str, Any]]] = None,
        expected_filename: str = "",
        episode: Optional[int] = None,
        source_label: str = "",
    ) -> None:
        if not item_id:
            return
        key = f"{kind}:{item_id}"
        hint_payload: Dict[str, Any] = {}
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
                "added_at": time.time(),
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

    def set_library_progress(self, keys: Any, stage: str, message: str) -> None:
        """Update the import stage shown under a completed cloud download."""
        wanted = {keys} if isinstance(keys, str) else set(keys or [])
        if not wanted:
            return
        with self._lock:
            for entry in self.syncing_items:
                if entry.get("key") in wanted:
                    entry["library_stage"] = stage
                    entry["library_message"] = message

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

    def _loop(self) -> None:
        while True:
            time.sleep(TORBOX_WATCH_POLL_SECONDS)
            with self._lock:
                if not self.watched_items:
                    self._thread_started = False
                    return
                snapshot = dict(self.watched_items)

            settings = db.get_settings()
            api_key = (settings.get("torbox_api_key") or "").strip()
            if not api_key:
                continue

            headers = {"Authorization": f"Bearer {api_key}"}
            torbox_state: Dict[str, Dict[str, Any]] = {}

            for kind, ep in (("torrent", "torrents/mylist"), ("usenet", "usenet/mylist"), ("webdl", "webdl/mylist")):
                if not any(v["kind"] == kind for v in snapshot.values()):
                    continue
                try:
                    r = meta_eng.HTTP_SESSION.get(
                        f"{TORBOX_API_BASE}/{ep}",
                        headers=headers,
                        params={"bypass_cache": "true"},
                        timeout=15,
                    )
                    if r.status_code == 200:
                        rows = r.json().get("data") or []
                        if isinstance(rows, dict):
                            rows = [rows]
                        for row in rows:
                            rid = str(row.get("id") or "")
                            if rid:
                                torbox_state[f"{kind}:{rid}"] = row
                except Exception:
                    continue

            completed_entries: List[Dict[str, Any]] = []
            with self._lock:
                for key, entry in list(self.watched_items.items()):
                    if time.time() - entry["added_at"] > 21600:
                        del self.watched_items[key]
                        _forget_import_hints(key)
                        continue

                    remote = torbox_state.get(key)
                    if not remote:
                        continue

                    prog = float(remote.get("progress") or 0.0)
                    state_txt = str(remote.get("download_state") or "downloading")
                    is_done = bool(remote.get("download_finished")) and (
                        remote.get("download_present") is not False
                    )

                    entry["progress"] = round(prog * 100, 1) if prog <= 1.0 else round(prog, 1)
                    entry["download_state"] = state_txt
                    entry["finished"] = is_done

                    if is_done:
                        entry["library_stage"] = "queued"
                        entry["library_message"] = "Menunggu impor ke Library…"
                        completed_entries.append(dict(entry))
                        del self.watched_items[key]

                if completed_entries:
                    self.syncing_items.extend(completed_entries)

            if completed_entries:
                imported_successfully = False
                skipped_items: Dict[str, Any] = {}
                try:
                    for _ in range(60):
                        if not TASK_MGR.running:
                            break
                        time.sleep(2)

                    started = TASK_MGR.start(
                        "auto_import_torbox",
                        f"Auto-importing {len(completed_entries)} completed TorBox download(s)...",
                    )
                    if not started:
                        # Never bypass the shared task lock. Re-queue completed items
                        # so they can be imported after the foreground task finishes.
                        with self._lock:
                            for entry in completed_entries:
                                self.watched_items[entry["key"]] = entry
                        continue

                    try:
                        if _sync_worker is None or _delete_media_physical is None:
                            raise RuntimeError("TorBox import runtime is not configured.")
                        sync_result = _sync_worker(auto_enrich=False) or {}
                        skipped_items = sync_result.get("skipped") or {}
                        imported_successfully = True
                    except Exception as exc:
                        TASK_MGR.finish(f"Auto-import error: {exc}")

                    if imported_successfully:
                        for entry in completed_entries:
                            rep_id = entry.get("replace_media_id")
                            if rep_id:
                                try:
                                    _delete_media_physical(
                                        int(rep_id),
                                        delete_local=True,
                                        delete_remote=bool(entry.get("delete_remote_on_replace", True)),
                                        require_physical=False,
                                    )
                                except Exception as del_exc:
                                    print(f"[TorboxDownloadMonitor] Replace delete error for #{rep_id}: {del_exc}")
                except Exception as exc:
                    print(f"[TorboxDownloadMonitor] Sync error: {exc}")
                finally:
                    done_keys = {e["key"] for e in completed_entries}
                    if imported_successfully:
                        with self._lock:
                            self.syncing_items = [
                                s for s in self.syncing_items if s["key"] not in done_keys
                            ]
                            imported_at = time.time()
                            for imported_entry in completed_entries:
                                skip_info = skipped_items.get(imported_entry["key"]) or {}
                                if skip_info:
                                    imported_entry["skipped"] = True
                                    imported_entry["library_stage"] = "skipped"
                                    imported_entry["library_message"] = (
                                        skip_info.get("message")
                                        or "Tidak ada file video didukung; tidak diimpor ke Library."
                                    )
                                imported_entry["imported_at"] = imported_at
                            self.recently_imported.extend(completed_entries)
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
                                s for s in self.syncing_items if s["key"] not in done_keys
                            ]


TORBOX_MONITOR = TorboxDownloadMonitor()