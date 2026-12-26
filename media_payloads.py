"""Serialization helpers for media and playlist payloads."""

import re
import hashlib
from typing import Any, Dict, List

import database_manager as db
import dual_subtitle_engine as dual_subs



def _get_item_subtitle_tracks(item: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Read verified dual-language rows, retaining compatibility with legacy media rows."""
    media_id = item.get("id")
    rows: List[Dict[str, Any]] = []
    if media_id is not None:
        try:
            rows = db.get_media_subtitles(int(media_id))
        except Exception:
            rows = []
    if not rows:
        legacy_path = item.get("subtitle_path") or ""
        legacy_lang = (item.get("subtitle_lang") or "en").lower()
        if legacy_path and legacy_lang in ("en", "id"):
            rows = [{"language": legacy_lang, "subtitle_path": legacy_path,
                     "is_embedded": str(legacy_path).startswith("embedded://"), "verified": True}]
    for row in rows:
        if row.get("subtitle_path") and not str(row.get("subtitle_path")).startswith("embedded://"):
            row["subtitle_path"] = dual_subs.resolve_external_path(row["subtitle_path"], db.CACHE_DIR)
    return rows


def _attach_subtitle_track_summaries(items: List[Dict[str, Any]]) -> None:
    """Attach compact per-language source labels to media-list API records in one DB query."""
    if not items:
        return
    ids = [int(item["id"]) for item in items if item.get("id") is not None]
    grouped: Dict[int, List[Dict[str, Any]]] = {media_id: [] for media_id in ids}
    try:
        placeholders = ",".join("?" for _ in ids)
        with db.get_connection() as conn:
            rows = conn.execute(
                f"SELECT media_id, language, is_embedded, subtitle_path, subtitle_source, track_kind, verified "
                f"FROM media_subtitles "
                f"WHERE media_id IN ({placeholders}) AND verified=1 ORDER BY CASE language WHEN 'en' THEN 0 ELSE 1 END",
                ids,
            ).fetchall()
            variants = conn.execute(
                f"SELECT media_id, language, is_embedded, subtitle_path, subtitle_source, track_kind, verified "
                f"FROM media_subtitle_variants WHERE media_id IN ({placeholders}) AND verified=1", ids
            ).fetchall()
        for row in list(rows) + list(variants):
            grouped.setdefault(int(row["media_id"]), []).append(dict(row))
    except Exception:
        # Older databases/legacy records remain renderable without dual-source badges.
        pass

    for item in items:
        tracks = grouped.get(int(item["id"]), [])
        if not tracks and item.get("has_subtitle") and item.get("subtitle_path"):
            path = item.get("subtitle_path") or ""
            lang = (item.get("subtitle_lang") or "en").lower()
            if lang in ("en", "id"):
                tracks = [{"language": lang, "is_embedded": path.startswith("embedded://"),
                           "subtitle_path": path, "verified": True}]
        tracks = dual_subs.filter_usable_subtitle_tracks(tracks, db.CACHE_DIR)
        for row in tracks:
            row["track_kind"] = dual_subs.track_kind(row)
        primary = dual_subs.primary_subtitle_tracks(tracks)
        languages = sorted({row.get("language") for row in primary if row.get("language") in ("en", "id")},
                           key=lambda value: ("en", "id").index(value))
        item["subtitle_languages"] = languages
        item["subtitle_tracks"] = [
            {"language": row.get("language"),
             "source": "embedded" if row.get("is_embedded") or str(row.get("subtitle_path") or "").startswith("embedded://") else "external",
             "kind": row.get("track_kind") or "full",
             "source_label": dual_subs.subtitle_source_label(row.get("subtitle_source"))}
            for row in tracks if row.get("language") in ("en", "id")
        ]


def _public_item(item, rich=True):
    """Item payload for browser; list payload omits heavy rich metadata."""
    if not item:
        return item
    copy = dict(item)
    if copy.get("content_category") in ("english_adult", "jav", "indo"):
        key = db.adult_series_source_key(copy)
        if key:
            copy["series_source_key"] = hashlib.sha256(key.encode("utf8")).hexdigest()
    elif copy.get("tmdb_id") or copy.get("anilist_id"):
        # Mainstream rows also carry an opaque provider source scope so older
        # clients can distinguish same-title rows without understanding the
        # canonical series_key format.
        source = f"tmdb:{copy['tmdb_id']}" if copy.get("tmdb_id") else f"anilist:{copy['anilist_id']}"
        copy["series_source_key"] = hashlib.sha256(source.encode("utf8")).hexdigest()
    if not copy.get("series_key"):
        copy["series_key"] = db.series_key_for_row(copy)
    copy.pop("stream_url", None)
    if not rich:
        for key in ("plot", "cast", "cast_json", "samples", "samples_json", "actresses", "actresses_json"):
            copy.pop(key, None)
    return copy


def _public_items(items, rich=True):
    return [_public_item(item, rich=rich) for item in items or []]


def _public_playlists(playlists):
    """Playlist payload for the browser: signed stream URLs stay server-side."""
    public = []
    for pl in playlists or []:
        items = []
        for it in pl.get("items") or []:
            item = dict(it)
            item.pop("stream_url", None)
            items.append(item)
        copy = dict(pl)
        copy["items"] = items
        public.append(copy)
    return public


def _public_playlist(playlist):
    if not playlist:
        return playlist
    return _public_playlists([playlist])[0]


def _srt_text_to_webvtt(raw_text: str) -> str:
    text = (raw_text or "").replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    if text.lstrip().startswith("WEBVTT"):
        return text
    converted = re.sub(r"(\d{2}:\d{2}:\d{2}),(\d{3})", r"\1.\2", text)
    return "WEBVTT\n\n" + converted


def _get_playback_subtitle_tracks(item: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return verified per-language tracks, including embedded source metadata."""
    return _get_item_subtitle_tracks(item)
