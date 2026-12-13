"""Shared download contract and status aggregation.

The acquisition backends remain separate on purpose:
TorBox owns torrent/Usenet/WebDL jobs, while the local engine owns yt-dlp and
aria2c processes. This module standardizes the request envelope and the public
status shape without moving network or process work into a new unsafe thread.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from typing import Any, Dict, List, Optional


DOWNLOAD_SOURCE_TYPES = {"torrent", "usenet", "webdl", "direct"}
DOWNLOAD_CATEGORIES = {
    "indo", "jav", "english_adult", "tv_show", "anime", "donghua",
    "general_movie", "indo_movie", "uncategorized", "",
}
POSTER_PROMISE_STATUSES = {"found", "pending", "missing"}

_HTTP_URL_RE = re.compile(r"^https?://", re.I)
_HTTPS_URL_RE = re.compile(r"^https://", re.I)
_QUALITY_RE = re.compile(r"(?<!\d)(2160p|1440p|1080p|720p|576p|480p|4k|8k|uhd|fhd|hd|sd)(?![a-z0-9])", re.I)


class DownloadRequestError(ValueError):
    """A client supplied a malformed unified download request."""


def canonicalize_request(
    payload: Any,
    *,
    source_type: str,
    surface: str = "",
) -> Dict[str, Any]:
    """Validate and return the common request envelope.

    The original payload fields are retained for compatibility with existing
    adapters. ``download_request`` is an internal field and must not be echoed
    to clients because it can contain signed URLs or provider page URLs.
    """
    if not isinstance(payload, dict):
        raise DownloadRequestError("Download payload harus berupa object.")
    source = str(source_type or "").strip().lower()
    if source not in DOWNLOAD_SOURCE_TYPES:
        raise DownloadRequestError("Jenis sumber download tidak didukung.")

    title = str(payload.get("title") or payload.get("name") or "").strip()
    if len(title) > 300:
        raise DownloadRequestError("Judul download terlalu panjang.")
    category = str(payload.get("category") or "").strip().lower()
    if category not in DOWNLOAD_CATEGORIES:
        category = "uncategorized"

    metadata = payload.get("metadata")
    if metadata is None:
        metadata = {}
    if not isinstance(metadata, dict):
        raise DownloadRequestError("Metadata download harus berupa object.")
    subtitles = payload.get("subtitles")
    if subtitles is None:
        subtitles = []
    if not isinstance(subtitles, list):
        raise DownloadRequestError("Daftar subtitle download harus berupa array.")
    if len(subtitles) > 20:
        subtitles = subtitles[:20]

    expected = str(payload.get("expected_filename") or "").strip()
    if len(expected) > 240:
        raise DownloadRequestError("Nama file target terlalu panjang.")

    envelope = {
        "source_type": source,
        "surface": str(surface or "").strip().lower()[:40],
        "title": title[:300],
        "category": category,
        "metadata": copy.deepcopy(metadata),
        "subtitles": copy.deepcopy(subtitles),
        "series_title": str(payload.get("series_title") or "").strip()[:300],
        "season": _bounded_int(payload.get("season"), 1, 200, default=1),
        "episode": _bounded_int(payload.get("episode"), 1, 10000, default=None),
        "expected_filename": expected[:240],
        "poster": poster_promise(payload),
    }
    identity = {
        "source_type": source,
        "title": envelope["title"],
        "series_title": envelope["series_title"],
        "season": envelope["season"],
        "episode": envelope["episode"],
        "expected_filename": envelope["expected_filename"],
        "source_ref": _source_reference(payload, source),
    }
    envelope["request_key"] = hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:24]
    return envelope


def _bounded_int(value: Any, minimum: int, maximum: int, *, default: Optional[int]) -> Optional[int]:
    if value in (None, ""):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if minimum <= number <= maximum else default


def _source_reference(payload: Dict[str, Any], source: str) -> str:
    if source == "torrent":
        return str(payload.get("magnet") or "").strip()[:2048]
    if source == "usenet":
        return str(payload.get("nzb_url") or "").strip()[:2048]
    if source == "webdl":
        return str(payload.get("url") or "").strip()[:2048]
    stream = payload.get("stream")
    if isinstance(stream, dict):
        return str(stream.get("url") or "").strip()[:2048]
    return ""


def poster_promise(payload: Any) -> Dict[str, Any]:
    """Describe the cover a download promises to the Library.

    Mirrors the client rule: only an absolute HTTPS URL is forwarded, because
    the server downloads the image itself (a proxied ``/api/...`` path is not a
    source). An empty URL becomes ``pending`` so the import worker resolves it
    once instead of silently importing a coverless row.
    """
    data = payload if isinstance(payload, dict) else {}
    metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    url = ""
    for candidate in (data.get("poster_url"), metadata.get("poster")):
        value = str(candidate or "").strip()
        if value and _HTTPS_URL_RE.match(value):
            url = value[:2048]
            break
    source = str(
        data.get("poster_source")
        or metadata.get("_metadataSource")
        or metadata.get("_roxxySource")
        or ""
    ).strip()[:40]
    return {"url": url, "source": source, "status": "found" if url else "pending"}


def normalize_poster_promise(value: Any) -> Dict[str, Any]:
    """Coerce an incoming promise (client or older hint) into the shared shape."""
    promise = value if isinstance(value, dict) else {}
    url = str(promise.get("url") or "").strip()
    if not _HTTPS_URL_RE.match(url):
        url = ""
    status = str(promise.get("status") or "").strip().lower()
    if status not in POSTER_PROMISE_STATUSES:
        status = "found" if url else "pending"
    return {
        "url": url[:2048],
        "source": str(promise.get("source") or "").strip()[:40],
        "status": status,
    }


def attach_request_envelope(
    payload: Any,
    *,
    source_type: str,
    surface: str = "",
) -> Dict[str, Any]:
    """Return a legacy-compatible payload carrying the canonical request."""
    result = dict(payload) if isinstance(payload, dict) else {}
    envelope = canonicalize_request(result, source_type=source_type, surface=surface)
    result["_download_request"] = envelope
    # Adapters read the promise from the legacy payload: the import hint keeps
    # it so a missing cover is recorded instead of silently dropped.
    result["poster"] = envelope["poster"]
    if not result.get("title") and envelope["title"]:
        result["title"] = envelope["title"]
    if not result.get("category") or result.get("category") == "uncategorized":
        result["category"] = envelope["category"]
    return result


def standardize_source(
    raw: Any,
    *,
    channel: str = "",
    subtitles: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Build the safe source-card contract shared by Discovery, Series and Roxxy.

    ``original_url`` deliberately means a public source/indexer URL. Magnet,
    NZB download URLs, signed TorBox URLs, and provider credentials are not
    copied into the display contract.
    """
    source = dict(raw) if isinstance(raw, dict) else {}
    kind = str(source.get("kind") or source.get("source_type") or "direct").lower()
    if kind in {"usenet", "nzb"}:
        kind = "usenet"
    elif kind in {"torrent", "magnet"}:
        kind = "torrent"
    elif kind not in {"direct", "webdl"}:
        kind = "direct"

    title = str(source.get("title") or source.get("name") or source.get("description") or "Source").strip()
    filename = (
        source.get("filename")
        or (source.get("behaviorHints") or {}).get("filename")
        or source.get("suggested_filename")
        or ""
    )
    filename = str(filename).strip()[:300]
    size = _positive_int(source.get("size_bytes") or source.get("size") or source.get("file_size"))
    seeders = _optional_int(source.get("seeders"))
    leechers = _optional_int(source.get("leechers"))
    peers = _optional_int(source.get("peers"))
    if peers is None and seeders is not None and leechers is not None:
        peers = seeders + leechers
    ratio = source.get("health_ratio")
    if ratio is None and seeders is not None and leechers is not None:
        ratio = round(seeders / max(1, leechers), 2)

    original = source.get("original_url") or source.get("source_url") or source.get("page_url")
    if not original and kind in {"torrent", "direct", "webdl"}:
        original = source.get("url")
    original_url = _safe_public_url(original)
    source_names = source.get("sources")
    if not isinstance(source_names, list):
        source_names = [source.get("source") or source.get("indexer_label") or source.get("provider")]
    source_names = [str(item).strip()[:80] for item in source_names if str(item or "").strip()][:8]
    quality = str(source.get("quality") or "").strip()
    if not quality:
        match = _QUALITY_RE.search(title)
        quality = match.group(1).upper() if match else ""
    subtitle_rows = subtitles if subtitles is not None else source.get("subtitles")
    if not isinstance(subtitle_rows, list):
        subtitle_rows = []
    subtitle_languages = []
    for row in subtitle_rows[:32]:
        if isinstance(row, dict):
            language = row.get("language") or row.get("lang") or row.get("langName") or row.get("label")
        else:
            language = row
        language = str(language or "").strip()
        if language and language not in subtitle_languages:
            subtitle_languages.append(language[:32])

    tracker_urls = _magnet_trackers(source.get("magnet"))
    cache_value = source.get("cached")
    cache_state = "cached" if cache_value is True else "uncached" if cache_value is False else "unknown"
    webdl_supported = source.get("webdl_supported")
    if webdl_supported is None:
        webdl_supported = str(source.get("webdl") or "").lower() in {"ok", "conditional"}
    webdl_supported = bool(webdl_supported)
    browser = kind in {"direct", "webdl"} and bool(_safe_public_url(source.get("url") or original))
    reasons = {}
    if not browser:
        reasons["browser"] = "Sumber torrent/NZB harus dikirim ke TorBox sebelum dapat diputar."
    if not source.get("torbox_direct_url"):
        reasons["direct_link_to_torbox"] = (
            "Host tidak didukung TorBox WebDL."
            if kind in {"direct", "webdl"} and not webdl_supported
            else "Link stream TorBox dibuat setelah item selesai diproses/import."
        )
    capabilities = {
        "browser": browser,
        "mpv": browser,
        "vlc": browser,
        "torbox": kind in {"torrent", "usenet", "webdl"},
        "direct_link_to_torbox": bool(source.get("torbox_direct_url")) or webdl_supported,
        "local_ytdlp": kind in {"direct", "webdl"},
        "local_aria2c": kind in {"direct", "webdl"},
    }
    return {
        "id": str(source.get("hash") or source.get("nzb_item_id") or source.get("id") or "")[:128],
        "channel": str(channel or "").strip()[:40],
        "type": kind,
        "label": _source_label(kind, source_names),
        "provider": source_names[0] if source_names else "",
        "providers": source_names,
        "title": title[:400],
        "filename": filename,
        "size_bytes": size,
        "quality": quality[:32],
        "subtitle_languages": subtitle_languages,
        "original_url": original_url,
        "cache_state": cache_state,
        "seeders": seeders,
        "leechers": leechers,
        "peers": peers,
        "health_ratio": ratio,
        "trackers": tracker_urls,
        "tracker_count": len(tracker_urls),
        "capabilities": capabilities,
        "capability_reasons": reasons,
        "webdl_supported": webdl_supported,
        "webdl_note": str(source.get("webdl_note") or "").strip()[:240],
    }


def _optional_int(value: Any) -> Optional[int]:
    try:
        if value in (None, ""):
            return None
        return max(0, int(value))
    except (TypeError, ValueError):
        return None


def _positive_int(value: Any) -> Optional[int]:
    number = _optional_int(value)
    return number if number and number > 0 else None


def _safe_public_url(value: Any) -> str:
    text = str(value or "").strip()
    if not _HTTP_URL_RE.match(text):
        return ""
    try:
        parsed = urlparse(text)
        if not parsed.hostname or parsed.username or parsed.password:
            return ""
        # Do not send signatures/tokens to a source card. The URL is still
        # useful as a public indexer/page link when it has no auth query.
        sensitive = {"sig", "signature", "token", "auth", "apikey", "api_key", "expires", "exp"}
        query = [(key, val) for key, val in parse_qsl(parsed.query, keep_blank_values=True)
                 if key.lower() not in sensitive]
        return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", urlencode(query), ""))[:2048]
    except Exception:
        return ""


def _magnet_trackers(value: Any) -> List[str]:
    text = str(value or "").strip()
    if not text.lower().startswith("magnet:?"):
        return []
    return list(dict.fromkeys(
        item for key, item in parse_qsl(urlparse(text).query, keep_blank_values=True)
        if key.lower() == "tr" and item
    ))[:32]


def _source_label(kind: str, providers: List[str]) -> str:
    if kind == "torrent":
        return " + ".join(providers) if providers else "Torrent indexer"
    if kind == "usenet":
        return providers[0] if providers else "NZB indexer"
    if kind == "webdl":
        return providers[0] if providers else "TorBox WebDL"
    return providers[0] if providers else "Direct link"


def status_snapshot() -> Dict[str, Any]:
    """Aggregate TorBox monitor and local-engine jobs into one safe shape."""
    rows: List[Dict[str, Any]] = []
    try:
        from torbox_monitor import TORBOX_MONITOR

        torbox = TORBOX_MONITOR.status(consume_imported=False)
    except Exception:
        torbox = {"active": [], "syncing": [], "newly_imported": []}

    for raw in torbox.get("active") or []:
        rows.append(_torbox_row(raw, "downloading"))
    for raw in torbox.get("syncing") or []:
        rows.append(_torbox_row(raw, "importing"))
    for raw in torbox.get("newly_imported") or []:
        rows.append(_torbox_row(raw, "completed"))

    try:
        import roxxy_download_engine as local_engine

        with local_engine._lock:
            local_jobs = [dict(job) for job in local_engine._jobs.values()]
    except Exception:
        local_jobs = []
    for raw in local_jobs:
        rows.append(_local_row(raw))

    rows.sort(key=lambda row: str(row.get("updated_at") or row.get("created_at") or ""), reverse=True)
    counts: Dict[str, int] = {}
    for row in rows:
        status = str(row.get("status") or "unknown")
        counts[status] = counts.get(status, 0) + 1
    return {
        "ok": True,
        "jobs": rows[:100],
        "total": len(rows),
        "counts": counts,
        "backends": {
            "torbox": sum(1 for row in rows if row["backend"] == "torbox"),
            "local": sum(1 for row in rows if row["backend"] == "local"),
        },
    }


def _torbox_row(raw: Dict[str, Any], status: str) -> Dict[str, Any]:
    return {
        "id": str(raw.get("key") or ""),
        "backend": "torbox",
        "source_type": str(raw.get("kind") or "torrent"),
        "surface": str(raw.get("source_label") or raw.get("category") or ""),
        "title": str(raw.get("title") or raw.get("parent_name") or ""),
        "status": status,
        "progress": raw.get("progress", 0),
        "message": str(raw.get("library_message") or raw.get("download_state") or ""),
        "created_at": raw.get("added_at") or raw.get("created_at"),
        "updated_at": raw.get("updated_at") or raw.get("imported_at"),
        "stages": raw.get("stages") or [],
    }


def _local_row(raw: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": str(raw.get("id") or ""),
        "backend": "local",
        "source_type": "direct",
        "surface": str((raw.get("meta_snapshot") or {}).get("_roxxySource") or "roxxy"),
        "title": str(raw.get("title") or raw.get("filename") or ""),
        "status": str(raw.get("status") or "unknown"),
        "progress": raw.get("progress", 0),
        "message": str(raw.get("message") or ""),
        "created_at": raw.get("created_at"),
        "updated_at": raw.get("updated_at"),
        "stages": raw.get("stages") or [],
        "engine": str(raw.get("engine_active") or raw.get("engine") or ""),
    }
