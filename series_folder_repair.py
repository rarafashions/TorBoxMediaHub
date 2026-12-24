"""Explicit, transaction-scoped repair for user-confirmed adult source folders.

No endpoint or startup hook invokes this module. Callers must preview, arrange
an appropriate verified backup, and explicitly select IDs before applying it.
"""
import sqlite3
import json
import hashlib
import database_manager as db
import metadata_engine as meta

def preview(conn):
    conn.row_factory = sqlite3.Row
    rows = conn.execute("""SELECT id, parent_name, content_category, metadata_source,
        classification_locked, classification_status, classification_method,
        title_is_manual, poster_is_manual, poster_source, tmdb_id, anilist_id,
        updated_at, local_poster_path, poster_url
        FROM media_items""").fetchall()
    out = []
    for row in rows:
        r = dict(row)
        source = meta._known_adult_site_rip_parent(r['parent_name'] or '')
        if not source:
            continue
        protected = bool(r['classification_locked'] or r['title_is_manual']
            or str(r['classification_status'] or '').lower() == 'manually_classified'
            or str(r['classification_method'] or '').lower() == 'manual'
            or r['content_category'] in ('jav', 'indo', 'indo_movie'))
        out.append({'id': r['id'], 'source': source, 'protected': protected,
                    'needs_category': r['content_category'] != 'english_adult',
                    'reset_tmdb': str(r['metadata_source'] or '').lower() == 'tmdb',
                    'preserve_poster': bool(r['poster_is_manual']) or str(r['poster_source'] or '').lower() != 'tmdb',
                    'revision': [r['updated_at'], r['tmdb_id'], r['anilist_id'],
                                 r['local_poster_path'], r['poster_url']]})
    return out

def apply_selected(conn, selected_ids):
    """Apply a previewed selection in the caller's transaction; never commit."""
    ids = {int(item) for item in selected_ids}
    candidates = {row['id']: row for row in preview(conn)}
    if any(i not in candidates or candidates[i]['protected'] for i in ids):
        raise ValueError('Selection includes protected or unsupported items.')
    counts = {'classified': 0, 'metadata_reset': 0, 'poster_reset': 0}
    for item_id in sorted(ids):
        row = candidates[item_id]
        if row['needs_category']:
            conn.execute("UPDATE media_items SET content_category='english_adult', is_adult=1 WHERE id=?", (item_id,))
            counts['classified'] += 1
        if row['reset_tmdb']:
            conn.execute("""UPDATE media_items SET title=file_name, normalized_title=NULL,
                original_title=NULL, year=NULL, release_date=NULL, studio=NULL, director=NULL,
                plot=NULL, tmdb_id=NULL, anilist_id=NULL, has_metadata=0, metadata_source='none',
                samples_json='[]', actresses_json='[]', genres_json='[]', cast_json='[]',
                age_rating=NULL, trailer_key=NULL, trailer_name=NULL, rating=0
                WHERE id=?""", (item_id,))
            counts['metadata_reset'] += 1
            if not row['preserve_poster']:
                conn.execute("""UPDATE media_items SET poster_url=NULL, local_poster_path=NULL,
                    poster_status='not_checked', poster_error=NULL, poster_source=NULL,
                    poster_checked_at=NULL WHERE id=?""", (item_id,))
                counts['poster_reset'] += 1
    # Group selected cloud parent videos only, without touching unrelated rows.
    marks = ",".join("?" for _ in ids)
    groups = {}
    if ids:
        for raw in conn.execute(f"SELECT * FROM media_items WHERE id IN ({marks})", tuple(ids)):
            item = dict(raw)
            if item.get("source_type") == "cloud" and item.get("torbox_kind") and item.get("torbox_item_id"):
                folder = db.cloud_series_folder(item.get("cloud_relative_path"))
                groups.setdefault((item["torbox_kind"], item["torbox_item_id"], folder), []).append(item)
    counts["grouped"] = 0
    parent_folders = {}
    for kind, ident, folder in groups:
        parent_folders.setdefault((kind, ident), set()).add(folder)
    for (kind, ident, folder), videos in groups.items():
        if len(videos) < db._PACK_MIN_FILES or any(int(item.get("title_is_manual") or 0) for item in videos):
            continue
        if folder and len(parent_folders[(kind, ident)]) > 1:
            parts = str(videos[0].get("cloud_relative_path") or "").replace(chr(92), "/").strip("/").split("/")
            raw_title = parts[len(folder.split("/")) - 1]
        else:
            raw_title = videos[0].get("parent_name") or ""
        title = db._pack_series_title(raw_title)
        if not title:
            continue
        numbers = db._pack_episode_numbers(videos)
        for item in videos:
            number = numbers[item["id"]]
            conn.execute("UPDATE media_items SET series_title=?, season_num=1, episode_num=? WHERE id=?",
                         (title, number, item["id"]))
            counts["grouped"] += 1
    return counts


def preview_grouped(conn):
    rows = preview(conn)
    grouped = {}
    for row in rows:
        group = grouped.setdefault(row["source"], {"source": row["source"], "ids": [],
            "protected": 0, "category_changes": 0, "metadata_resets": 0, "poster_resets": 0})
        if row["protected"]:
            group["protected"] += 1
            continue
        group["ids"].append(row["id"])
        group["category_changes"] += int(row["needs_category"])
        group["metadata_resets"] += int(row["reset_tmdb"])
        group["poster_resets"] += int(row["reset_tmdb"] and not row["preserve_poster"])
    for group in grouped.values():
        selected = [r for r in rows if r["id"] in set(group["ids"])]
        encoded = json.dumps(selected, sort_keys=True, separators=(",", ":")).encode("utf8")
        group["fingerprint"] = hashlib.sha256(encoded).hexdigest()
    return list(grouped.values())
