"""Small TorBox API helpers shared by imports, discovery, and player surfaces."""

import re
from typing import Any, Dict, List, Optional

import metadata_engine as meta_eng

TORBOX_API_BASE = "https://api.torbox.app/v1/api"


def _request_torbox_stream_url(api_key: str, kind: str, item_id: str, file_id: str) -> Optional[str]:
    endpoint_map = {"torrent": ("torrents", "torrent_id"), "usenet": ("usenet", "usenet_id"), "webdl": ("webdl", "web_id")}
    endpoint, id_param = endpoint_map.get(str(kind or "torrent").lower(), ("torrents", "torrent_id"))
    resolved_file_id = str(file_id).strip() if file_id is not None and str(file_id).strip() != "" else "0"
    try:
        resp = meta_eng.HTTP_SESSION.get(
            f"{TORBOX_API_BASE}/{endpoint}/requestdl",
            headers={"Authorization": f"Bearer {api_key.strip()}"},
            params={
                "token": api_key.strip(),
                id_param: item_id,
                "file_id": resolved_file_id,
                "zip_link": "false",
            },
            timeout=12,
        )
        if resp.status_code == 200:
            url = resp.json().get("data")
            if isinstance(url, str) and url.startswith("http"):
                return url
    except Exception:
        pass
    return None


def _normalize_release_name(value: Any) -> str:
    """Basename without extension, casefolded, punctuation collapsed to spaces."""
    raw = str(value or "").replace("\\", "/").rsplit("/", 1)[-1]
    raw = re.sub(r"\.[A-Za-z0-9]{2,5}$", " ", raw)
    return re.sub(r"[^a-z0-9]+", " ", raw.casefold()).strip()


def match_usenet_row(rows: Any, title: Any) -> Optional[Dict[str, Any]]:
    """Pick the TorBox Usenet row whose name matches one release title.

    TorBox has no NZB hash index, so the Usenet list is matched by release
    name: exact normalized equality or one name containing the other when both
    are long enough to avoid a short-title false positive. Completed rows win
    over active ones.
    """
    wanted = _normalize_release_name(title)
    if len(wanted) < 4 or not isinstance(rows, list):
        return None
    best = None
    for row in rows:
        if not isinstance(row, dict):
            continue
        names = [
            _normalize_release_name(row.get(field))
            for field in ("name", "title", "short_name")
            if row.get(field)
        ]
        matched = False
        for candidate in names:
            if not candidate:
                continue
            if candidate == wanted:
                matched = True
                break
            if len(candidate) >= 8 and len(wanted) >= 8 and (
                wanted in candidate or candidate in wanted
            ):
                matched = True
                break
        if not matched:
            continue
        state = str(row.get("download_state") or row.get("state") or "").lower()
        rank = 0 if state == "completed" else 1
        if best is None or rank < best[0]:
            best = (rank, row)
    return best[1] if best else None


def find_usenet_by_title(
    api_key: str,
    title: Any,
    diagnostics: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Find an existing TorBox Usenet item for a release title.

    The DrunkenSlug detail sheet calls this before fetching and hashing the NZB
    to ask /usenet/checkcached: a title already in the account is cached
    without spending one NZB download just to compute its MD5.
    """
    wanted = _normalize_release_name(title)
    if not api_key or len(wanted) < 4:
        if diagnostics is not None:
            diagnostics.update({"ok": False, "reason": "missing_api_key_or_title"})
        return None
    try:
        response = meta_eng.HTTP_SESSION.get(
            f"{TORBOX_API_BASE}/usenet/mylist",
            headers={"Authorization": f"Bearer {api_key.strip()}"},
            params={"bypass_cache": "true"},
            timeout=12,
        )
        if response.status_code != 200:
            if diagnostics is not None:
                diagnostics.update({"ok": False, "http_status": int(response.status_code)})
            return None
        payload = response.json()
        data = payload.get("data") if isinstance(payload, dict) else payload
        if isinstance(data, dict):
            data = [data]
        if diagnostics is not None:
            diagnostics.update({"ok": True, "http_status": 200})
    except Exception:
        if diagnostics is not None:
            diagnostics.update({"ok": False, "reason": "request_error"})
        return None
    row = match_usenet_row(data if isinstance(data, list) else [], title)
    if not row:
        return None
    files = row.get("files")
    return {
        "id": str(row.get("id") or ""),
        "name": str(row.get("name") or row.get("title") or ""),
        "download_state": str(row.get("download_state") or row.get("state") or ""),
        "download_progress": row.get("download_progress"),
        "files": files if isinstance(files, list) else [],
    }


_VIDEO_EXTENSIONS = (
    ".mp4", ".mkv", ".avi", ".mov", ".m4v", ".ts", ".webm", ".wmv", ".flv",
)


def delete_torbox_cloud_item(
    api_key: str,
    kind: str,
    item_id: str,
) -> Dict[str, Any]:
    """Delete a TorBox cloud item (torrent/usenet/webdl) via the control endpoint.

    Mirrors the delete path used by ``media_actions.delete_media_physical`` for
    cloud sources, so the user-initiated Cancel behaves exactly like deleting a
    source download: ``operation=delete`` on the kind-specific control endpoint.
    Returns a small status dict for the route to shape the HTTP response.
    """
    outcome: Dict[str, Any] = {"ok": False, "deleted": False, "already_missing": False, "error": ""}
    kind = str(kind or "").strip().lower()
    item_id = str(item_id or "").strip()
    if kind not in {"torrent", "usenet", "webdl"}:
        outcome["error"] = f"Unknown TorBox item type ({kind or 'empty'}); nothing deleted."
        return outcome
    if not item_id:
        outcome["error"] = "TorBox item ID is empty; nothing deleted."
        return outcome
    if not api_key:
        outcome["error"] = "TorBox API key is not set."
        return outcome

    endpoint_by_kind = {
        "usenet": ("usenet/controlusenetdownload", "usenet_id"),
        "webdl": ("webdl/controlwebdownload", "webdl_id"),
        "torrent": ("torrents/controltorrent", "torrent_id"),
    }
    endpoint, id_field = endpoint_by_kind[kind]
    headers = {"Authorization": f"Bearer {api_key.strip()}"}
    try:
        resp = meta_eng.HTTP_SESSION.post(
            f"{TORBOX_API_BASE}/{endpoint}",
            headers=headers,
            json={
                id_field: int(item_id) if item_id.isdigit() else item_id,
                "operation": "delete",
            },
            timeout=15,
        )
    except Exception as exc:
        outcome["error"] = f"TorBox delete request failed; nothing changed: {exc}"
        return outcome
    if resp.status_code in (200, 201, 204):
        outcome["ok"] = True
        outcome["deleted"] = True
        return outcome
    if resp.status_code == 404:
        # Safe: a later attempt won't double-delete on retry.
        outcome["ok"] = True
        outcome["already_missing"] = True
        outcome["error"] = "TorBox item was already missing."
        return outcome
    outcome["error"] = (
        f"TorBox rejected the delete (HTTP {resp.status_code}); {resp.text[:160]}"
    )
    return outcome


def _pick_usenet_stream_file(files: Any) -> Optional[str]:
    """Largest video file in a TorBox Usenet entry, or ``""``.

    An empty ``files`` list means the NZB had one payload, which TorBox exposes
    as file id 0. When files exist but none is a video, the caller gets ``""``
    so the UI never offers a player for an archive or subtitle file.
    """
    if not isinstance(files, list) or not files:
        return "0"
    best: Optional[tuple] = None
    for entry in files:
        if not isinstance(entry, dict):
            continue
        file_id = entry.get("id")
        if file_id in (None, ""):
            continue
        name = str(entry.get("name") or entry.get("short_name") or "").lower()
        if not name.endswith(_VIDEO_EXTENSIONS):
            continue
        try:
            size = int(entry.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        if best is None or size > best[0]:
            best = (size, str(file_id))
    return best[1] if best else ""


def usenet_stream_url(api_key: str, usenet_id: str) -> str:
    """Playable URL for a finished TorBox Usenet download, else ``""``.

    Only a server-side item id from the download monitor is accepted; the
    browser never supplies a TorBox id of its own.
    """
    if not api_key or not str(usenet_id or "").strip():
        return ""
    try:
        resp = meta_eng.HTTP_SESSION.get(
            f"{TORBOX_API_BASE}/usenet/mylist",
            headers={"Authorization": f"Bearer {api_key.strip()}"},
            params={"id": str(usenet_id), "bypass_cache": "true"},
            timeout=12,
        )
        if resp.status_code != 200:
            return ""
        data = resp.json().get("data")
        row = data[0] if isinstance(data, list) and data else data
        if not isinstance(row, dict):
            return ""
        state = str(row.get("download_state") or row.get("state") or "").lower()
        if state != "completed":
            return ""
        file_id = _pick_usenet_stream_file(row.get("files"))
        if not file_id:
            return ""
        return _request_torbox_stream_url(api_key, "usenet", str(usenet_id), file_id) or ""
    except Exception:
        return ""


def _attach_cloud_stream_for_probe(item: Dict[str, Any], settings: Dict[str, str]) -> Dict[str, Any]:
    if (
        not int(item.get("runtime") or 0)
        and item.get("source_type") == "cloud"
        and not item.get("stream_url")
        and settings.get("torbox_api_key")
        and item.get("torbox_item_id")
    ):
        fid_val = str(item.get("torbox_file_id")) if item.get("torbox_file_id") not in (None, "") else "0"
        temp_url = _request_torbox_stream_url(
            settings["torbox_api_key"],
            item.get("torbox_kind") or "torrent",
            str(item["torbox_item_id"]),
            fid_val,
        )
        if temp_url:
            cloned = dict(item)
            cloned["stream_url"] = temp_url
            return cloned
    return item


def _get_torbox_user_info(api_key: str) -> Dict[str, Any]:
    """Checks TorBox user plan (0 = Free, >0 = Essential/Standard/Pro) and Usenet support."""
    if not api_key:
        return {"ok": False, "is_pro": False, "plan": 0}
    try:
        resp = meta_eng.HTTP_SESSION.get(
            f"{TORBOX_API_BASE}/user/me",
            headers={"Authorization": f"Bearer {api_key.strip()}"},
            params={"settings": "false"},
            timeout=10,
        )
        if resp.status_code == 200:
            data = resp.json().get("data") or {}
            plan = int(data.get("plan") or 0)
            is_pro = plan == 2 or bool(data.get("is_subscribed") and plan >= 2)
            return {"ok": True, "is_pro": is_pro, "plan": plan, "email": data.get("email") or ""}
    except Exception:
        pass
    return {"ok": False, "is_pro": False, "plan": 0}


_SUBTITLE_FILE_EXTS = (".srt", ".ass", ".ssa", ".vtt", ".sub")


def _check_torbox_cached_hashes(
    api_key: str,
    kind: str,
    hashes: List[str],
    diagnostics: Optional[Dict[str, Any]] = None,
) -> set:
    """Queries TorBox /torrents/checkcached or /usenet/checkcached and returns set of cached hashes."""
    cached = set()
    subtitle_files: Dict[str, List[str]] = {}
    if not api_key or not hashes:
        if diagnostics is not None:
            diagnostics.update({"ok": False, "reason": "missing_api_key_or_candidates"})
        return cached
    endpoint = "torrents/checkcached" if kind == "torrent" else "usenet/checkcached"
    params: Dict[str, str] = {"hash": ",".join(hashes[:25]), "format": "list"}
    if kind == "torrent" and diagnostics is not None:
        params["list_files"] = "true"
    try:
        resp = meta_eng.HTTP_SESSION.get(
            f"{TORBOX_API_BASE}/{endpoint}",
            headers={"Authorization": f"Bearer {api_key.strip()}"},
            params=params,
            timeout=12,
        )
        if resp.status_code == 200:
            try:
                payload = resp.json()
            except Exception:
                if diagnostics is not None:
                    diagnostics.update(
                        {"ok": False, "reason": "invalid_response", "http_status": 200}
                    )
                return cached
            if isinstance(payload, dict) and payload.get("success") is False:
                if diagnostics is not None:
                    diagnostics.update(
                        {"ok": False, "reason": "provider_error", "http_status": 200}
                    )
                return cached
            data = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(data, (list, dict)):
                # An HTTP 200 without a usable data block is not proof that the
                # hashes are uncached; report the check as failed so callers
                # keep the last known state instead of flipping to "uncached".
                if diagnostics is not None:
                    diagnostics.update(
                        {"ok": False, "reason": "invalid_response", "http_status": 200}
                    )
                return cached
            if diagnostics is not None:
                diagnostics.update({"ok": True, "http_status": 200})
            if isinstance(data, list):
                for entry in data:
                    h = (entry.get("hash") or "").lower().strip()
                    if h:
                        cached.add(h)
                        files = entry.get("files") or []
                        if isinstance(files, list):
                            subs = [
                                str(f.get("short_name") or f.get("name") or "").strip()
                                for f in files
                                if isinstance(f, dict)
                                and str(f.get("short_name") or f.get("name") or "").lower().endswith(_SUBTITLE_FILE_EXTS)
                            ]
                            if subs:
                                subtitle_files[h] = subs[:5]
            elif isinstance(data, dict):
                for k, v in data.items():
                    if v:
                        h = k.lower().strip()
                        cached.add(h)
                        if isinstance(v, dict) and isinstance(v.get("files"), list):
                            subs = [
                                str(f.get("short_name") or f.get("name") or "").strip()
                                for f in v["files"]
                                if isinstance(f, dict)
                                and str(f.get("short_name") or f.get("name") or "").lower().endswith(_SUBTITLE_FILE_EXTS)
                            ]
                            if subs:
                                subtitle_files[h] = subs[:5]
            if diagnostics is not None and subtitle_files:
                diagnostics["subtitle_files"] = subtitle_files
        elif diagnostics is not None:
            diagnostics.update({"ok": False, "http_status": int(resp.status_code)})
    except Exception:
        if diagnostics is not None:
            diagnostics.update({"ok": False, "reason": "request_error"})
    return cached