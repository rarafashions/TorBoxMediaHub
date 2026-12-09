"""M3U generation and playlist worker helpers."""

import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import database_manager as db
import dual_subtitle_engine as dual_subs
from media_payloads import _get_item_subtitle_tracks
from task_state import TASK_MGR
from torbox_api import _request_torbox_stream_url




M3U_FRESH_TTL_SECONDS = 1800  # 30 minutes cache for freshly generated playlist M3U


def _resolve_runtime_playlist_path(playlist: Dict[str, Any]) -> str:
    """Relocate a generated playlist file into the current OS playlist directory if needed."""
    stored = str(playlist.get("file_path") or "").strip()
    if stored and os.path.isfile(stored):
        return stored
    file_name = str(playlist.get("file_name") or "").strip()
    if not file_name and stored:
        file_name = stored.replace("\\", "/").rsplit("/", 1)[-1]
    if not file_name:
        file_name = f"playlist_{playlist.get('id', 'unknown')}.m3u"
    os.makedirs(db.PLAYLIST_DIR, exist_ok=True)
    runtime_path = os.path.join(db.PLAYLIST_DIR, os.path.basename(file_name))
    if stored != runtime_path:
        with db.get_connection() as conn:
            conn.execute("UPDATE playlists SET file_path=? WHERE id=?", (runtime_path, playlist.get("id")))
            conn.commit()
        playlist["file_path"] = runtime_path
    return runtime_path


def _read_m3u_media_entries(file_path: str) -> List[Dict[str, Any]]:
    """Read media URI/path lines and their stable media IDs from a generated M3U."""
    entries: List[Dict[str, Any]] = []
    current_media_id: Optional[int] = None
    with open(file_path, "r", encoding="utf-8-sig") as handle:
        for raw in handle:
            line = raw.strip()
            if line.startswith("#TBH-MEDIA-ID:"):
                try:
                    current_media_id = int(line.split(":", 1)[1])
                except (TypeError, ValueError):
                    current_media_id = None
            elif line and not line.startswith("#"):
                entries.append({"media_id": current_media_id, "target": line})
                current_media_id = None
    return entries


def _generate_m3u_content(
    name: str,
    items: List[Dict[str, Any]],
    remote_base_url: Optional[str] = None,
    progress_cb: Optional[Any] = None,
) -> Tuple[str, int]:
    """Generates M3U text concurrently so multi-item cloud playlists resolve rapidly."""
    settings = db.get_settings()
    torbox_key = (settings.get("torbox_api_key") or "").strip()

    total_items = len(items)
    resolved_uris: List[Optional[str]] = [None] * total_items
    fresh_updates: List[Dict[str, Any]] = []
    cloud_jobs: List[Tuple[int, Dict[str, Any]]] = []

    for idx, it in enumerate(items):
        unique_key = str(it.get("unique_key") or "").strip()
        media_id = it.get("id")
        if remote_base_url and media_id is not None:
            # Stable, opaque URL: the redirect resolves local files and fresh
            # TorBox URLs at playback time, so the M3U never expires and never
            # leaks the server's local file path or import key.
            resolved_uris[idx] = f"{remote_base_url.rstrip('/')}/stream/id/{int(media_id)}"
        elif remote_base_url and unique_key:
            # Fallback for rows that somehow lack an id.
            resolved_uris[idx] = f"{remote_base_url.rstrip('/')}/stream/{quote(unique_key, safe='')}"
        elif it.get("source_type") == "local":
            if remote_base_url:
                resolved_uris[idx] = f"{remote_base_url.rstrip('/')}/api/media/{it['id']}/stream"
            else:
                resolved_uris[idx] = it.get("file_path") or ""
        else:
            if torbox_key and it.get("torbox_item_id"):
                cloud_jobs.append((idx, it))
            else:
                resolved_uris[idx] = it.get("stream_url") or ""

    if cloud_jobs:
        completed_cloud = 0
        total_cloud = len(cloud_jobs)

        def _fetch_one(job: Tuple[int, Dict[str, Any]]) -> Tuple[int, Dict[str, Any], Optional[str]]:
            i, item_obj = job
            fid_val = str(item_obj.get("torbox_file_id")) if item_obj.get("torbox_file_id") not in (None, "") else "0"
            url = _request_torbox_stream_url(
                torbox_key,
                item_obj.get("torbox_kind") or "torrent",
                str(item_obj["torbox_item_id"]),
                fid_val,
            )
            return i, item_obj, url

        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [pool.submit(_fetch_one, job) for job in cloud_jobs]
            for fut in as_completed(futures):
                i, item_obj, fresh_url = fut.result()
                completed_cloud += 1
                if fresh_url:
                    resolved_uris[i] = fresh_url
                    fresh_updates.append(
                        {
                            "unique_key": item_obj["unique_key"],
                            "file_name": item_obj["file_name"],
                            "stream_url": fresh_url,
                        }
                    )
                else:
                    resolved_uris[i] = item_obj.get("stream_url") or ""

                if progress_cb:
                    disp = (item_obj.get("title") or item_obj.get("file_name") or "Media")[:55]
                    progress_cb(
                        completed_cloud,
                        total_cloud,
                        f"Preparing stream ({completed_cloud}/{total_cloud}): {disp}...",
                    )

        if fresh_updates:
            with db.get_connection() as conn:
                for upd in fresh_updates:
                    db.upsert_media_item(upd, conn=conn)
                conn.commit()
    elif progress_cb and total_items > 0:
        progress_cb(total_items, total_items, f"Prepared {total_items} local stream(s).")

    lines = ["#EXTM3U", "#TBH-PLAYLIST-VERSION:6B5", f"#PLAYLIST:{name}"]
    skipped_count = 0

    for idx, it in enumerate(items):
        target_uri = resolved_uris[idx] or ""
        if not target_uri:
            skipped_count += 1
            continue

        dur = int((it.get("runtime") or 0) * 60) if it.get("runtime") else -1
        disp_title = it.get("title") or it.get("file_name") or "Media"
        if it.get("code_id"):
            disp_title = f"[{it['code_id']}] {disp_title}"
        elif it.get("season_num") is not None and it.get("episode_num") is not None:
            disp_title = f"{disp_title} - S{int(it['season_num']):02d}E{int(it['episode_num']):02d}"

        lines.append(f"#TBH-MEDIA-ID:{it.get('id', '')}")
        lines.append(f"#EXTINF:{dur},{disp_title}")
        subtitle_rows = _get_item_subtitle_tracks(it)
        vlc_track = dual_subs.vlc_playback_track(subtitle_rows)
        if vlc_track:
            language = vlc_track.get("language") or "en"
            sp = vlc_track.get("subtitle_path") or ""
            if remote_base_url:
                sub_url = f"{remote_base_url.rstrip('/')}/api/media/{it['id']}/subtitle-file/{language}"
                lines.append(f"#EXTVLCOPT:sub-file={sub_url}")
            elif sp and os.path.isfile(sp):
                lines.append(f"#EXTVLCOPT:sub-file={sp}")
        lines.append(target_uri)

    return "\n".join(lines), skipped_count


def _generate_m3u_file(
    name: str,
    items: List[Dict[str, Any]],
    existing_file_path: Optional[str] = None,
    progress_cb: Optional[Any] = None,
) -> str:
    os.makedirs(db.PLAYLIST_DIR, exist_ok=True)
    if existing_file_path:
        out_path = existing_file_path
    else:
        safe_slug = re.sub(r"[^\w\-]+", "_", name.strip()).strip("_") or "playlist"
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = os.path.join(db.PLAYLIST_DIR, f"{safe_slug}_{ts}.m3u")

    content, skipped_count = _generate_m3u_content(name, items, remote_base_url=None, progress_cb=progress_cb)
    if skipped_count > 0:
        TASK_MGR.update(log_line=f"Playlist '{name}': {skipped_count} item(s) skipped due to unavailable stream URL.")

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(content)
    return out_path


def _is_m3u_file_fresh(file_path: Optional[str], ttl_seconds: int = M3U_FRESH_TTL_SECONDS) -> bool:
    if not file_path or not os.path.isfile(file_path):
        return False
    try:
        if os.path.getsize(file_path) < 20:
            return False
        with open(file_path, "r", encoding="utf-8-sig") as handle:
            header = handle.read(512)
        if "#TBH-PLAYLIST-VERSION:6B5" not in header:
            return False
        age = time.time() - os.path.getmtime(file_path)
        return 0 <= age <= ttl_seconds
    except OSError:
        return False


def _create_playlist_worker(name: str, media_ids: List[int]) -> None:
    try:
        items = [it for it in (db.get_media_item(mid) for mid in media_ids) if it]
        if not items:
            TASK_MGR.finish("Failed: No valid media selected.")
            return
        TASK_MGR.update(total=len(items), current=0, message=f"Creating playlist '{name}' ({len(items)} videos)...")

        def _on_step(cur: int, tot: int, msg: str) -> None:
            TASK_MGR.update(current=cur, total=tot, message=msg, log_line=msg)

        m3u_path = _generate_m3u_file(name, items, progress_cb=_on_step)
        db.create_playlist_record(name, os.path.basename(m3u_path), m3u_path, [it["id"] for it in items])
        TASK_MGR.finish(f"Playlist '{name}' ({len(items)} videos) created successfully.")
    except Exception as exc:
        TASK_MGR.finish(f"Error creating playlist: {exc}")


def _append_playlist_worker(playlist_id: int, media_ids: List[int]) -> None:
    try:
        pl = db.add_items_to_playlist(playlist_id, media_ids)
        if not pl:
            TASK_MGR.finish("Failed: Playlist not found.")
            return
        items = pl.get("items") or []
        TASK_MGR.update(total=len(items), current=0, message=f"Updating playlist '{pl['name']}'...")

        def _on_step(cur: int, tot: int, msg: str) -> None:
            TASK_MGR.update(current=cur, total=tot, message=msg, log_line=msg)

        _generate_m3u_file(pl["name"], items, existing_file_path=pl["file_path"], progress_cb=_on_step)
        TASK_MGR.finish(f"Playlist '{pl['name']}' updated successfully ({len(items)} videos).")
    except Exception as exc:
        TASK_MGR.finish(f"Error updating playlist: {exc}")
