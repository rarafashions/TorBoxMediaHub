"""Route handlers for the playlists surface."""

from flask import Blueprint, Response, jsonify, request
from player_detection import launch_android_intent as _launch_android_intent, launch_player_process as _launch_player_process, resolve_player_binary as _resolve_player_binary
from task_state import TASK_MGR, task_label
import database_manager as db
import dual_subtitle_engine as dual_subs
import job_registry
import os
import shlex

bp = Blueprint("playlists", __name__)


@bp.route("/api/playlists", methods=["GET", "POST"])
def api_playlists():
    if request.method == "GET":
        return jsonify({"ok": True, "playlists": _public_playlists(db.get_all_playlists()), "stats": db.get_telemetry_stats()})

    payload = request.get_json(silent=True) or {}
    name = (payload.get("name") or "").strip()
    media_ids = [int(x) for x in (payload.get("media_ids") or [])]
    if not name:
        return jsonify({"ok": False, "error": "Playlist name is required."}), 400
    if not media_ids:
        return jsonify({"ok": False, "error": "Select at least 1 media item for the playlist."}), 400

    if not TASK_MGR.start("create_playlist", f"Preparing playlist '{name}' ({len(media_ids)} videos)..."):
        return jsonify({
            "ok": False,
            "error": "Another task is in progress. Please wait until 100% completed.",
            "active_task": TASK_MGR.status(),
        }), 409

    job_registry.spawn(
        "create_playlist", _create_playlist_worker, (name, media_ids),
        label=task_label("create_playlist"),
    )
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/playlists/<int:playlist_id>/items", methods=["POST"])
def api_playlist_add_items(playlist_id: int):
    payload = request.get_json(silent=True) or {}
    media_ids = [int(x) for x in (payload.get("media_ids") or [])]
    if not media_ids:
        return jsonify({"ok": False, "error": "Select at least 1 media item."}), 400
    pl = db.get_playlist_by_id(playlist_id)
    if not pl:
        return jsonify({"ok": False, "error": "Playlist not found."}), 404

    if not TASK_MGR.start(
        "append_playlist",
        f"Adding {len(media_ids)} videos to playlist '{pl['name']}'...",
        label=task_label("append_playlist"),
    ):
        return jsonify({
            "ok": False,
            "error": "Another task is in progress. Please wait until 100% completed.",
            "active_task": TASK_MGR.status(),
        }), 409

    job_registry.spawn(
        "append_playlist", _append_playlist_worker, (playlist_id, media_ids),
        label=task_label("append_playlist"),
    )
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/playlists/<int:playlist_id>/items/<int:media_id>", methods=["DELETE"])
def api_playlist_remove_item(playlist_id: int, media_id: int):
    db.remove_item_from_playlist(playlist_id, media_id)
    pl = db.get_playlist_by_id(playlist_id)
    if pl:
        _generate_m3u_file(pl["name"], pl["items"], existing_file_path=pl["file_path"])
    return jsonify({"ok": True, "playlist": _public_playlist(pl), "playlists": _public_playlists(db.get_all_playlists()), "stats": db.get_telemetry_stats()})


MAX_PLAYLIST_PHYSICAL_DELETE_BATCH = 200


@bp.route("/api/playlists/<int:playlist_id>/delete-physical", methods=["POST"])
def api_playlist_delete_physical(playlist_id: int):
    """Delete physical files for selected items of one playlist.

    GUI v6 owns this bulk action. It only accepts media ids that are currently
    members of the playlist, so a playlist screen cannot wipe unrelated Library
    rows. Each storage toggle is scoped to the matching source: Local Disk for
    ``source_type=local`` and TorBox Cloud for ``source_type=cloud``. Items whose
    storage was not selected are skipped and keep their Library row.
    """
    pl = db.get_playlist_by_id(playlist_id)
    if not pl:
        return jsonify({"ok": False, "error": "Playlist not found."}), 404

    payload = request.get_json(silent=True) or {}
    try:
        media_ids = list(dict.fromkeys(int(x) for x in (payload.get("media_ids") or [])))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "media_ids must be a list of media IDs."}), 400
    media_ids = [media_id for media_id in media_ids if media_id > 0]
    if not media_ids:
        return jsonify({"ok": False, "error": "Select at least 1 playlist item."}), 400
    if len(media_ids) > MAX_PLAYLIST_PHYSICAL_DELETE_BATCH:
        return jsonify({
            "ok": False,
            "error": f"Up to {MAX_PLAYLIST_PHYSICAL_DELETE_BATCH} items per physical delete request.",
        }), 400

    delete_local = bool(payload.get("delete_local", True))
    delete_remote = bool(payload.get("delete_remote", True))
    if not delete_local and not delete_remote:
        return jsonify({"ok": False, "error": "Select Local Disk, TorBox Cloud, or both."}), 400

    members = {
        int(item["id"]): item
        for item in (pl.get("items") or [])
        if item.get("id") is not None
    }
    results = []
    for media_id in media_ids:
        member = members.get(media_id)
        if member is None:
            error = "Item is not a member of this playlist; the file was not touched."
            db.record_media_deletion_event(
                {"id": media_id},
                "skipped",
                playlist_id=playlist_id,
                error=error,
            )
            results.append({
                "media_id": media_id,
                "ok": False,
                "skipped": True,
                "error": error,
            })
            continue

        source_type = str(member.get("source_type") or "").strip().lower()
        if source_type == "local" and not delete_local:
            error = "Local item skipped because the Local Disk option was not selected."
            db.record_media_deletion_event(
                member,
                "skipped",
                playlist_id=playlist_id,
                requested_remote=bool(delete_remote),
                error=error,
            )
            results.append({
                "media_id": media_id,
                "title": member.get("title") or member.get("file_name"),
                "ok": False,
                "skipped": True,
                "error": error,
            })
            continue
        if source_type == "cloud" and not delete_remote:
            error = "TorBox item skipped because the TorBox Cloud option was not selected."
            db.record_media_deletion_event(
                member,
                "skipped",
                playlist_id=playlist_id,
                requested_local=bool(delete_local),
                error=error,
            )
            results.append({
                "media_id": media_id,
                "title": member.get("title") or member.get("file_name"),
                "ok": False,
                "skipped": True,
                "error": error,
            })
            continue

        result = delete_media_physical(
            media_id,
            delete_local=delete_local,
            delete_remote=delete_remote,
            require_physical=True,
            playlist_id=playlist_id,
        )
        result.pop("status_code", None)
        results.append(result)

    deleted = [item for item in results if item.get("ok")]
    skipped = [item for item in results if item.get("skipped")]
    failed = [item for item in results if not item.get("ok") and not item.get("skipped")]

    fresh = db.get_playlist_by_id(playlist_id)
    m3u_regenerated = False
    m3u_error = ""
    if deleted and fresh and fresh.get("file_path"):
        try:
            _generate_m3u_file(fresh["name"], fresh.get("items") or [], existing_file_path=fresh["file_path"])
            m3u_regenerated = True
        except Exception as exc:
            m3u_error = f"M3U playlist failed to update: {exc}"

    if deleted and not failed:
        message = (
            f"{len(deleted)} file permanently deleted."
            if len(deleted) == 1
            else f"{len(deleted)} files permanently deleted."
        )
    elif deleted:
        message = f"{len(deleted)} files permanently deleted, {len(failed)} failed."
    else:
        message = "No files were deleted."

    return jsonify({
        # The request itself was processed. Per-item outcomes live in
        # deleted_count / skipped_count / failed_count and ``results`` so the
        # client can show mixed success without treating the whole batch as an
        # HTTP failure.
        "ok": True,
        "partial": bool(failed or skipped),
        "message": message,
        "playlist_id": playlist_id,
        "requested_count": len(media_ids),
        "deleted_count": len(deleted),
        "skipped_count": len(skipped),
        "failed_count": len(failed),
        "results": results,
        "m3u_regenerated": m3u_regenerated,
        "m3u_error": m3u_error,
        "playlist": _public_playlist(fresh),
        "playlists": _public_playlists(db.get_all_playlists()),
        "stats": db.get_telemetry_stats(),
    })


@bp.route("/api/playlists/<int:playlist_id>", methods=["DELETE"])
def api_playlist_delete(playlist_id: int):
    db.delete_playlist_record(playlist_id)
    return jsonify({"ok": True, "playlists": _public_playlists(db.get_all_playlists()), "stats": db.get_telemetry_stats()})


@bp.route("/api/playlists/<int:playlist_id>/download", methods=["GET"])
def api_playlist_download_remote(playlist_id: int):
    """Generates a remote/LAN-compatible .m3u playlist with HTTP URLs for mobile/remote devices."""
    pl = db.get_playlist_by_id(playlist_id)
    if not pl:
        return ("Playlist not found", 404)
    base_url = request.host_url.rstrip("/")
    content, _ = _generate_m3u_content(pl["name"], pl["items"], remote_base_url=base_url)
    return Response(
        content,
        mimetype="audio/x-mpegurl",
        headers={
            "Content-Disposition": f'attachment; filename="{pl["file_name"]}"',
            "Cache-Control": "no-store",
        },
    )


@bp.route("/api/playlists/<int:playlist_id>/play", methods=["POST"])
def api_playlist_play(playlist_id: int):
    pl = db.get_playlist_by_id(playlist_id)
    if not pl:
        return jsonify({"ok": False, "error": "Playlist not found."}), 404

    settings = db.get_settings()
    player_type, player_label, bin_path, extra_args = _resolve_player_binary(settings)
    if not bin_path:
        return jsonify({"ok": False, "error": f"{player_label} not found. Configure or Auto-Detect in Settings."}), 400

    runtime_playlist_path = _resolve_runtime_playlist_path(pl)
    if not _is_m3u_file_fresh(runtime_playlist_path):
        _generate_m3u_file(pl["name"], pl["items"], existing_file_path=runtime_playlist_path)

    if bin_path.startswith("android://"):
        base_url = request.host_url.rstrip("/")
        pl_url = f"{base_url}/api/playlists/{playlist_id}/download"
        ok, msg = _launch_android_intent(pl_url, bin_path)
        return (jsonify({"ok": True, "message": msg}) if ok else (jsonify({"ok": False, "error": msg}), 500))

    cmd = [bin_path]
    if extra_args:
        try:
            cmd.extend(shlex.split(extra_args, posix=(os.name != "nt")))
        except Exception:
            cmd.extend(extra_args.split())

    lower_bin = os.path.basename(bin_path).lower()
    is_mpv_like = player_type == "mpv" or "mpv" in lower_bin or "iina" in lower_bin or "celluloid" in lower_bin

    if is_mpv_like:
        entries = _read_m3u_media_entries(runtime_playlist_path)
        items = pl.get("items") or []
        tracks_by_media = {int(item["id"]): _get_playback_subtitle_tracks(item)
                           for item in items if item.get("id") is not None}
        cmd.extend(dual_subs.mpv_playlist_arguments(entries, tracks_by_media))
    else:
        cmd.append(runtime_playlist_path)

    try:
        _launch_player_process(cmd)
        return jsonify({"ok": True, "message": f"Playlist '{pl['name']}' parsed & launched in {player_label}."})
    except Exception as exc:
        return jsonify({"ok": False, "error": f"Failed to play playlist in {player_label}: {exc}"}), 500
