"""Destructive media actions and external player launching."""

import os
import shlex
from typing import Any, Dict, List, Optional, Tuple

import database_manager as db
import dual_subtitle_engine as dual_subs
import metadata_engine as meta_eng
from flask import request
from media_payloads import _get_playback_subtitle_tracks
from playlist_service import _generate_m3u_file, _read_m3u_media_entries
from player_detection import (
    launch_android_intent as _launch_android_intent,
    launch_player_process as _launch_player_process,
    resolve_player_binary as _resolve_player_binary,
)
from roxxy_module import invalidate_library_index
from torbox_api import TORBOX_API_BASE, _request_torbox_stream_url




SUBTITLE_EXTENSIONS = (".srt", ".ass", ".ssa", ".vtt", ".sub")


def delete_media_physical(
    media_id: int,
    delete_local: bool = True,
    delete_remote: bool = True,
    require_physical: bool = True,
    playlist_id: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Safely deletes a media item from SQLite, removes local video + sidecar subtitles from disk,
    and deletes the corresponding torrent/usenet item from TorBox Cloud (with multi-file pack protection).
    """
    item = db.get_media_item(media_id)
    if not item:
        return {"ok": False, "status_code": 404, "error": "Media not found."}

    source_type = str(item.get("source_type") or "").strip().lower()
    report: Dict[str, Any] = {
        "ok": False,
        "media_id": media_id,
        "title": item.get("title") or item.get("file_name"),
        "source_type": source_type,
        "local_deleted": False,
        "local_already_missing": False,
        "remote_deleted": False,
        "remote_already_missing": False,
        "remote_skipped_reason": "",
        "warnings": [],
    }

    def _audit(status: str, *, error: str = "", tombstone_failed: bool = False) -> None:
        """Record the outcome so Intelligence can report it after the dialog closes."""
        db.record_media_deletion_event(
            item,
            status,
            playlist_id=playlist_id,
            requested_local=bool(delete_local and source_type == "local"),
            requested_remote=bool(delete_remote and source_type == "cloud"),
            local_deleted=bool(report["local_deleted"]),
            remote_deleted=bool(report["remote_deleted"] or report["remote_already_missing"]),
            tombstoned=bool(report.get("tombstoned")),
            tombstone_failed=tombstone_failed,
            error=error,
        )

    # Delete the source first. If the physical operation fails, retain the
    # Library row and all of its metadata so the user can retry safely.
    if require_physical and source_type == "local" and not delete_local:
        report["error"] = "Local file deletion was not requested; Library record kept."
        _audit("failed", error=report["error"])
        return report
    if require_physical and source_type == "cloud" and not delete_remote:
        report["error"] = "TorBox Cloud deletion was not requested; Library record kept."
        _audit("failed", error=report["error"])
        return report
    if require_physical and source_type not in {"local", "cloud"}:
        report["error"] = f"Unknown media source ({source_type or 'empty'}); Library record kept."
        _audit("failed", error=report["error"])
        return report
    if source_type == "local" and delete_local:
        fp = item.get("file_path") or ""
        if not fp:
            report["error"] = "Local file path is empty; Library record kept."
            _audit("failed", error=report["error"])
            return report
        if os.path.isfile(fp):
            try:
                os.remove(fp)
                report["local_deleted"] = True
            except Exception as exc:
                report["error"] = f"Failed to delete the local file; Library record kept: {exc}"
                _audit("failed", error=report["error"])
                return report
        elif os.path.exists(fp):
            report["error"] = "Local media path is not a file; Library record kept."
            _audit("failed", error=report["error"])
            return report
        else:
            # A moved or previously removed file has no physical source left.
            report["local_already_missing"] = True

    elif source_type == "cloud" and delete_remote:
        torbox_item_id = str(item.get("torbox_item_id") or "").strip()
        torbox_kind = str(item.get("torbox_kind") or "torrent").strip().lower()
        if not torbox_item_id:
            report["error"] = "TorBox item ID is not available; Library record kept."
            _audit("failed", error=report["error"])
            return report
        if torbox_kind not in {"torrent", "usenet", "webdl"}:
            report["error"] = f"Unknown TorBox item type ({torbox_kind}); Library record kept."
            _audit("failed", error=report["error"])
            return report

        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM media_items WHERE torbox_item_id = ? AND torbox_kind = ? AND id != ?",
                (torbox_item_id, torbox_kind, media_id),
            ).fetchone()
            sibling_count = int(row["cnt"]) if row else 0
        if sibling_count > 0:
            report["remote_skipped_reason"] = (
                f"TorBox pack #{torbox_item_id} is used by {sibling_count} other episodes; "
                "the item and Library record are kept so the other episodes are not deleted too."
            )
            report["error"] = report["remote_skipped_reason"]
            _audit("failed", error=report["error"])
            return report

        api_key = (db.get_settings().get("torbox_api_key") or "").strip()
        if not api_key:
            report["error"] = "TorBox API key is not set; Library record kept."
            _audit("failed", error=report["error"])
            return report

        headers = {"Authorization": f"Bearer {api_key}"}
        endpoint_by_kind = {
            "usenet": ("usenet/controlusenetdownload", "usenet_id"),
            "webdl": ("webdl/controlwebdownload", "webdl_id"),
            "torrent": ("torrents/controltorrent", "torrent_id"),
        }
        endpoint, id_field = endpoint_by_kind[torbox_kind]
        try:
            resp = meta_eng.HTTP_SESSION.post(
                f"{TORBOX_API_BASE}/{endpoint}",
                headers=headers,
                json={
                    id_field: int(torbox_item_id) if torbox_item_id.isdigit() else torbox_item_id,
                    "operation": "delete",
                },
                timeout=15,
            )
            if resp.status_code in (200, 201, 204):
                report["remote_deleted"] = True
            elif resp.status_code == 404:
                # Makes a retry safe if TorBox deleted the item but a prior
                # process stopped before writing the local tombstone.
                report["remote_already_missing"] = True
            else:
                report["error"] = (
                    f"TorBox rejected the delete (HTTP {resp.status_code}); "
                    f"Library record kept. {resp.text[:160]}"
                )
                _audit("failed", error=report["error"])
                return report
        except Exception as exc:
            report["error"] = f"TorBox delete request failed; Library record kept: {exc}"
            _audit("failed", error=report["error"])
            return report

    # Create the durable history before removing the catalog row. If identity
    # cannot be recorded, keep the row so the title is not lost from Library.
    if source_type == "local" and report["local_already_missing"]:
        tombstone_reason = "missing_local_file"
    elif report["local_deleted"] or report["remote_deleted"] or report["remote_already_missing"]:
        tombstone_reason = "physical_delete"
    else:
        tombstone_reason = "record_delete"
    report["tombstoned"] = bool(db.add_media_tombstone(item, reason=tombstone_reason))
    if not report["tombstoned"]:
        report["error"] = "Failed to save tombstone history; Library record kept."
        _audit("failed", error=report["error"], tombstone_failed=True)
        return report

    # Remove matching local sidecars and cached details only after the source
    # deletion and tombstone have both succeeded.
    if source_type == "local" and delete_local and item.get("file_path"):
        fp = item["file_path"]
        base_no_ext = os.path.splitext(fp)[0]
        parent_dir = os.path.dirname(fp)
        base_name = os.path.basename(base_no_ext).lower()
        if os.path.isdir(parent_dir):
            try:
                for fn in os.listdir(parent_dir):
                    fn_lower = fn.lower()
                    if fn_lower.endswith(SUBTITLE_EXTENSIONS) and (
                        fn_lower.startswith(base_name + ".")
                        or any(fn_lower == base_name + ext for ext in SUBTITLE_EXTENSIONS)
                    ):
                        try:
                            os.remove(os.path.join(parent_dir, fn))
                        except OSError as exc:
                            report["warnings"].append(f"Subtitle sidecar was not deleted ({fn}): {exc}")
            except OSError as exc:
                report["warnings"].append(f"Failed to read the subtitle sidecar folder: {exc}")

    for path_key, label in (("subtitle_path", "subtitle cache"), ("local_poster_path", "poster cache")):
        cache_path = str(item.get(path_key) or "")
        if not cache_path or cache_path.startswith("embedded://") or not os.path.isfile(cache_path):
            continue
        try:
            data_root = os.path.abspath(db.DATA_DIR)
            abs_path = os.path.abspath(cache_path)
            if os.path.commonpath((data_root, abs_path)) == data_root:
                os.remove(abs_path)
        except (OSError, ValueError) as exc:
            report["warnings"].append(f"Failed to delete {label}: {exc}")

    # Delete the Library row only after physical removal and durable history.
    try:
        with db.get_connection() as conn:
            conn.execute("DELETE FROM playlist_items WHERE media_id = ?", (media_id,))
            conn.execute("DELETE FROM media_items WHERE id = ?", (media_id,))
            conn.commit()
    except Exception as exc:
        report["error"] = f"File deleted and history saved, but the Library record could not be cleaned up: {exc}"
        _audit("failed", error=report["error"])
        return report

    report["ok"] = True
    report["message"] = "File deleted and history saved."
    if report["local_already_missing"]:
        report["message"] = "Local file was already missing; history saved."
    elif report["remote_already_missing"]:
        report["message"] = "TorBox item was already missing; history saved."

    _audit("deleted")
    invalidate_library_index()
    return report


def _launch_items_in_player(
    items: List[Dict[str, Any]],
    label_title: str,
    player_override: str = "",
) -> Tuple[bool, str, int]:
    """Launches 1 or more media items in the configured or requested player.

    ``player_override`` accepts ``"vlc"`` or ``"mpv"`` so a caller can offer
    explicit per-launch choices without changing the saved setting. Any other
    value keeps the configured player.
    """
    if not items:
        return False, "No playable items found.", 400

    settings = db.get_settings()
    override = (player_override or "").strip().lower()
    if override in ("vlc", "mpv"):
        settings = dict(settings)
        settings["media_player"] = override
    player_type, player_label, bin_path, extra_args = _resolve_player_binary(settings)
    if not bin_path:
        return False, f"{player_label} executable not found. Configure or Auto-Detect in Settings.", 400

    if len(items) == 1:
        item = items[0]
        target = item.get("file_path") if item.get("source_type") == "local" else item.get("stream_url")
        if (
            item.get("source_type") == "cloud"
            and settings.get("torbox_api_key")
            and item.get("torbox_item_id")
        ):
            fid_val = str(item.get("torbox_file_id")) if item.get("torbox_file_id") not in (None, "") else "0"
            fresh_url = _request_torbox_stream_url(
                settings["torbox_api_key"],
                item.get("torbox_kind") or "torrent",
                str(item["torbox_item_id"]),
                fid_val,
            )
            if fresh_url:
                target = fresh_url
                db.upsert_media_item({"unique_key": item["unique_key"], "file_name": item["file_name"], "stream_url": fresh_url})

        if not target:
            return False, "Media stream URL/path is unavailable.", 400

        subtitle_tracks = _get_playback_subtitle_tracks(item)
        # Load only the language missing from embedded tracks; if neither is embedded, load both.
        primary_external = dual_subs.vlc_playback_track(subtitle_tracks)
        sp = primary_external.get("subtitle_path") if primary_external else ""
        has_ext_sub = bool(sp)

        if bin_path.startswith("android://"):
            base_url = request.host_url.rstrip("/")
            android_target = (
                f"{base_url}/api/media/{item['id']}/stream"
                if item.get("source_type") == "local"
                else target
            )
            sub_http = (f"{base_url}/api/media/{item['id']}/subtitle-file/{primary_external.get('language', 'en')}"
                        if has_ext_sub and primary_external else None)
            ok, msg = _launch_android_intent(android_target, bin_path, sub_url=sub_http)
            return ok, msg, (200 if ok else 500)

        cmd = [bin_path]
        if extra_args:
            try:
                cmd.extend(shlex.split(extra_args, posix=(os.name != "nt")))
            except Exception:
                cmd.extend(extra_args.split())

        lower_bin = os.path.basename(bin_path).lower()
        is_mpv_like = player_type == "mpv" or "mpv" in lower_bin or "iina" in lower_bin or "celluloid" in lower_bin
        is_vlc_like = player_type == "vlc" or "vlc" in lower_bin
        is_mpc_like = "mpc-hc" in lower_bin or "mpc-be" in lower_bin
        is_pot_like = "potplayer" in lower_bin

        if is_mpv_like:
            # mpv supports multiple external subtitle tracks; selectable via its subtitle menu/hotkeys.
            cmd.extend(dual_subs.mpv_subtitle_arguments(subtitle_tracks))
        elif has_ext_sub:
            # VLC and common DirectShow players accept one explicit external subtitle on launch.
            # Prefer English; Indonesian remains available when English is absent. Embedded tracks
            # in the video remain selectable natively inside these players.
            if is_vlc_like:
                cmd.append(f"--sub-file={sp}")
            elif is_mpc_like or is_pot_like:
                cmd.extend(["/sub", sp])

        cmd.append(target)
        try:
            _launch_player_process(cmd)
            return True, f"Playing '{label_title}' in {player_label}.", 200
        except Exception as exc:
            return False, f"Failed to launch {player_label}: {exc}", 500

    os.makedirs(db.CACHE_DIR, exist_ok=True)
    temp_m3u = os.path.join(db.CACHE_DIR, "active_season_queue.m3u")
    _generate_m3u_file(label_title, items, existing_file_path=temp_m3u)

    if bin_path.startswith("android://"):
        return False, "Multi-episode direct intent is not supported on Android; save as Playlist first.", 400

    cmd = [bin_path]
    if extra_args:
        try:
            cmd.extend(shlex.split(extra_args, posix=(os.name != "nt")))
        except Exception:
            cmd.extend(extra_args.split())
    lower_bin = os.path.basename(bin_path).lower()
    is_mpv_like = player_type == "mpv" or "mpv" in lower_bin or "iina" in lower_bin or "celluloid" in lower_bin
    if is_mpv_like:
        entries = _read_m3u_media_entries(temp_m3u)
        tracks_by_media = {int(item["id"]): _get_playback_subtitle_tracks(item)
                           for item in items if item.get("id") is not None}
        cmd.extend(dual_subs.mpv_playlist_arguments(entries, tracks_by_media))
    else:
        cmd.append(temp_m3u)
    try:
        _launch_player_process(cmd)
        return True, f"Playing '{label_title}' ({len(items)} episodes) in {player_label}.", 200
    except Exception as exc:
        return False, f"Failed to launch {player_label}: {exc}", 500


def _promo_scan_roots() -> List[str]:
    import json

    try:
        roots = json.loads(db.get_settings().get("local_scan_paths") or "[]")
    except (TypeError, ValueError):
        return []
    return [str(root) for root in roots if str(root or "").strip()]


def _promo_path_allowed(path: str) -> bool:
    """Only touch local files inside a folder the user registered for scanning."""
    candidate = os.path.normcase(os.path.abspath(os.path.normpath(path)))
    for root in _promo_scan_roots():
        normalized_root = os.path.normcase(os.path.abspath(os.path.normpath(root)))
        try:
            if os.path.commonpath((candidate, normalized_root)) == normalized_root:
                return True
        except ValueError:
            continue
    return False


def _promo_reverify_reason(cand: Dict[str, Any], source_type: str) -> str:
    """Re-run promo detection so a stale false positive is never deleted."""
    from promo_ad_detector import detect_promo_ad_video

    file_name = str(cand.get("file_name") or "")
    file_size = int(cand.get("file_size") or 0)
    parent_name = str(cand.get("parent_name") or "")
    sibling_max = 0
    if source_type == "cloud":
        torbox_item_id = str(cand.get("torbox_item_id") or "").strip()
        torbox_kind = str(cand.get("torbox_kind") or "").strip().lower()
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT MAX(file_size) AS max_size FROM media_items "
                "WHERE torbox_item_id = ? AND torbox_kind = ?",
                (torbox_item_id, torbox_kind),
            ).fetchone()
        sibling_max = int((row["max_size"] if row else 0) or 0)
    else:
        directory = os.path.dirname(str(cand.get("file_path") or ""))
        if directory:
            prefix = os.path.normcase(directory) + os.sep
            with db.get_connection() as conn:
                rows = conn.execute(
                    "SELECT file_path, file_size FROM media_items WHERE source_type = 'local'"
                ).fetchall()
            for row in rows:
                sibling_path = os.path.normcase(str(row["file_path"] or ""))
                if sibling_path.startswith(prefix):
                    sibling_max = max(sibling_max, int(row["file_size"] or 0))
    return detect_promo_ad_video(
        file_name, file_size=file_size, parent_name=parent_name, sibling_max_size=sibling_max
    ) or ""


def delete_promo_ad_candidate_physical(candidate_id: int) -> Dict[str, Any]:
    """Delete a quarantined promo/ad file from Local Disk or TorBox Cloud.

    Destructive actions are fail-closed: a missing identity, an unknown kind, an
    unregistered local path, or a candidate that no longer matches the detector
    is refused and the row is kept so the user can Dismiss it instead.
    """
    cand = db.get_promo_ad_candidate(candidate_id)
    if not cand:
        return {"ok": False, "candidate_id": candidate_id, "error": "Candidate not found."}

    source_type = str(cand.get("source_type") or "").strip().lower()
    report: Dict[str, Any] = {
        "ok": False,
        "candidate_id": candidate_id,
        "file_name": cand.get("file_name") or "",
        "source_type": source_type,
        "local_deleted": False,
        "remote_deleted": False,
        "note": "",
    }

    if source_type not in {"local", "cloud"}:
        report["error"] = "Unsupported candidate source; the row was kept. Use Dismiss instead."
        return report

    if not _promo_reverify_reason(cand, source_type):
        report["error"] = (
            "This file no longer matches promo/ad detection; the row was kept. Use Dismiss instead."
        )
        return report

    if source_type == "local":
        fp = str(cand.get("file_path") or "").strip()
        if fp:
            if not _promo_path_allowed(fp):
                report["error"] = (
                    "Local file is outside the folders registered in Settings; "
                    "it was not deleted. Use Dismiss instead."
                )
                return report
            if os.path.isfile(fp):
                try:
                    os.remove(fp)
                    report["local_deleted"] = True
                except Exception as exc:
                    report["error"] = f"Failed to delete local file: {exc}"
                    return report
            else:
                report["note"] = "Local file already missing on disk."
        else:
            report["note"] = "Local file already missing on disk."
        db.delete_promo_ad_candidate_row(candidate_id)
        report["ok"] = True
        return report

    torbox_item_id = str(cand.get("torbox_item_id") or "").strip()
    torbox_kind = str(cand.get("torbox_kind") or "").strip().lower()
    if not torbox_item_id:
        report["error"] = "TorBox item id is missing; the row was kept. Use Dismiss instead."
        return report
    if torbox_kind not in {"torrent", "usenet", "webdl"}:
        report["error"] = (
            "TorBox item kind is unknown; the row was kept. Use Dismiss instead."
        )
        return report
    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM media_items WHERE torbox_item_id = ? AND torbox_kind = ?",
            (torbox_item_id, torbox_kind),
        ).fetchone()
        sibling_count = int(row["cnt"]) if row else 0
    if sibling_count > 0:
        report["note"] = (
            f"Removed from hub; TorBox pack #{torbox_item_id} has {sibling_count} "
            "main video(s) and was retained on TorBox."
        )
        db.delete_promo_ad_candidate_row(candidate_id)
        report["ok"] = True
        return report

    api_key = (db.get_settings().get("torbox_api_key") or "").strip()
    if not api_key:
        report["error"] = (
            "TorBox API key is not configured; nothing was deleted. Use Dismiss instead."
        )
        return report
    headers = {"Authorization": f"Bearer {api_key}"}
    endpoint_by_kind = {
        "usenet": ("usenet/controlusenetdownload", "usenet_id"),
        "webdl": ("webdl/controlwebdownload", "webdl_id"),
        "torrent": ("torrents/controltorrent", "torrent_id"),
    }
    endpoint, id_field = endpoint_by_kind[torbox_kind]
    try:
        resp = meta_eng.HTTP_SESSION.post(
            f"{TORBOX_API_BASE}/{endpoint}",
            headers=headers,
            json={
                id_field: int(torbox_item_id) if torbox_item_id.isdigit() else torbox_item_id,
                "operation": "delete",
            },
            timeout=15,
        )
        if resp.status_code in (200, 201, 204, 404):
            report["remote_deleted"] = resp.status_code != 404
        else:
            report["error"] = f"TorBox delete failed (HTTP {resp.status_code})."
            return report
    except Exception as exc:
        report["error"] = f"TorBox delete request failed: {exc}"
        return report
    db.delete_promo_ad_candidate_row(candidate_id)
    report["ok"] = True
    return report
