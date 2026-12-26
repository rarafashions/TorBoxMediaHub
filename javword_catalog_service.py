"""Local JAV Metadata Catalog backed by javword.com (/en/v/<CODE_ID>)."""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

import database_manager as db

JAVWORD_BASE = "https://javword.com"
_JAV_CODE_RE = re.compile(r"\b([A-Z]{2,6}-\d{2,5})\b")
_HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_jav_catalog_schema() -> None:
    """Create jav_local_catalog table in torbox_media_hub.db if missing."""
    with db.get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS jav_local_catalog (
                code_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                release_date TEXT NOT NULL DEFAULT '',
                year INTEGER,
                runtime INTEGER NOT NULL DEFAULT 0,
                studio TEXT NOT NULL DEFAULT '',
                director TEXT NOT NULL DEFAULT '',
                actresses_json TEXT NOT NULL DEFAULT '[]',
                genres_json TEXT NOT NULL DEFAULT '[]',
                poster_url TEXT NOT NULL DEFAULT '',
                samples_json TEXT NOT NULL DEFAULT '[]',
                magnets_json TEXT NOT NULL DEFAULT '[]',
                rating REAL,
                has_sub INTEGER NOT NULL DEFAULT 0,
                source_url TEXT NOT NULL DEFAULT '',
                fetched_at TEXT NOT NULL
            )
            """
        )
        cols = {r[1] for r in conn.execute("PRAGMA table_info(jav_local_catalog)").fetchall()}
        if "magnets_json" not in cols:
            conn.execute("ALTER TABLE jav_local_catalog ADD COLUMN magnets_json TEXT NOT NULL DEFAULT '[]'")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS jav_catalog_misses (
                code_id TEXT PRIMARY KEY,
                http_status INTEGER NOT NULL DEFAULT 404,
                checked_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


def _record_miss(code_upper: str, http_status: int = 404) -> None:
    """Remember that JavWord has no page for this code so batches skip it."""
    with db.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO jav_catalog_misses (code_id, http_status, checked_at)
            VALUES (?, ?, ?)
            ON CONFLICT(code_id) DO UPDATE SET http_status = excluded.http_status, checked_at = excluded.checked_at
            """,
            (code_upper, int(http_status), _now_iso()),
        )
        conn.commit()


def _load_miss_codes(max_age_days: int = 30) -> set:
    """Codes confirmed missing (404) recently; older entries are retried."""
    cutoff = datetime.now(timezone.utc).timestamp() - max_age_days * 86400
    out: set = set()
    with db.get_connection() as conn:
        for r in conn.execute("SELECT code_id, checked_at FROM jav_catalog_misses").fetchall():
            try:
                ts = datetime.fromisoformat(str(r["checked_at"])).timestamp()
            except Exception:
                ts = 0
            if ts >= cutoff:
                out.add(str(r["code_id"]).upper())
    return out


def _row_to_meta_dict(row: Any, *, source_tag: str = "javword_local") -> Dict[str, Any]:
    d = dict(row)
    code_upper = str(d.get("code_id") or "").upper().strip()
    actresses = db._safe_json_loads(d.get("actresses_json"), [])
    genres = db._safe_json_loads(d.get("genres_json"), [])
    samples = db._safe_json_loads(d.get("samples_json"), [])
    magnets = db._safe_json_loads(d.get("magnets_json"), [])
    title = str(d.get("title") or code_upper).strip()
    poster_url = str(d.get("poster_url") or "").strip()
    return {
        "code_id": code_upper,
        "title": title,
        "series_title": title,
        "original_title": title,
        "year": d.get("year"),
        "release_date": d.get("release_date") or None,
        "runtime": int(d.get("runtime") or 0),
        "studio": d.get("studio") or None,
        "director": d.get("director") or None,
        "plot": f"JAV Release {code_upper}" + (f" starring {', '.join(actresses)}" if actresses else ""),
        "content_category": "jav",
        "is_adult": 1,
        "has_metadata": 1,
        "metadata_source": source_tag,
        "poster_url": poster_url,
        "samples": samples,
        "magnets": magnets,
        "actresses": actresses,
        "genres": genres or ["JAV"],
        "rating": float(d.get("rating") or 0.0),
        "_lookup": {
            "provider": source_tag,
            "status": "metadata_found",
            "poster_available": bool(poster_url),
        },
    }


def get_local_jav_metadata(code_id: str) -> Optional[Dict[str, Any]]:
    """Return cached metadata from jav_local_catalog if present."""
    code_upper = str(code_id or "").upper().strip()
    if not code_upper:
        return None
    ensure_jav_catalog_schema()
    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM jav_local_catalog WHERE code_id = ?",
            (code_upper,),
        ).fetchone()
    if row is None:
        return None
    return _row_to_meta_dict(row, source_tag="javword_local")


def _parse_javword_magnets(soup: BeautifulSoup) -> List[Dict[str, Any]]:
    """Extract magnet links with quality (4K/FHD/HD/SD), size, bitrate, seeds, and source."""
    magnets: List[Dict[str, Any]] = []
    seen_btih: set[str] = set()
    for tr in soup.find_all("tr"):
        mag_a = tr.find("a", href=lambda x: x and str(x).startswith("magnet:"))
        if not mag_a:
            continue
        magnet_uri = str(mag_a["href"]).strip()
        btih_m = re.search(r"xt=urn:btih:([a-zA-Z0-9]+)", magnet_uri, re.IGNORECASE)
        btih = btih_m.group(1).lower() if btih_m else ""
        dedupe_key = btih or magnet_uri
        if dedupe_key in seen_btih:
            continue
        seen_btih.add(dedupe_key)

        tds = [re.sub(r"\s+", " ", td.get_text(" ", strip=True)).strip() for td in tr.find_all("td")]
        col0 = tds[0] if len(tds) > 0 else ""
        col1 = tds[1] if len(tds) > 1 else ""
        col2 = tds[2] if len(tds) > 2 else ""

        qual_m = re.match(r"^(4K|FHD|HD|SD|LTX)\b", col0, re.IGNORECASE)
        quality = qual_m.group(1).upper() if qual_m else (
            "4K" if "2160p" in col0.lower() or "4k" in col0.lower()
            else ("FHD" if "1080p" in col0.lower() else ("HD" if "720p" in col0.lower() else ""))
        )
        release_name = re.sub(r"^(?:4K|FHD|HD|SD|LTX)\s+", "", col0, flags=re.IGNORECASE)
        release_name = re.sub(r"\s*BTIH:\s*[a-fA-F0-9]+.*$", "", release_name).strip()

        size_m = re.search(r"(\d+(?:\.\d+)?\s*(?:GB|MB|TB))", col1, re.IGNORECASE)
        size = size_m.group(1) if size_m else ""
        br_m = re.search(r"(\d+(?:\.\d+)?\s*Mbps)", col1, re.IGNORECASE)
        bitrate = br_m.group(1) if br_m else ""

        seeds_m = re.search(r"(\d+)\s*seeds?", col2, re.IGNORECASE)
        seeds = int(seeds_m.group(1)) if seeds_m else 0
        source = re.sub(r"^[▲\s]*\d+\s*seeds?\s*", "", col2, flags=re.IGNORECASE).strip()

        has_sub = bool(re.search(r"\b(?:SUB|SUBTITLED|ENG\s*SUB)\b", col0, re.IGNORECASE))

        magnets.append({
            "quality": quality or "SD",
            "release_name": release_name,
            "btih": btih,
            "size": size,
            "bitrate": bitrate,
            "seeds": seeds,
            "source": source,
            "has_sub": has_sub,
            "magnet": magnet_uri,
        })

    magnets.sort(key=lambda m: m.get("seeds") or 0, reverse=True)
    return magnets


def _parse_javword_movie_html(code_upper: str, html: str, source_url: str) -> Optional[Dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.find("h1")
    title = re.sub(r"\s+", " ", h1.get_text(" ", strip=True)).strip() if h1 else ""
    if not title or "page not found" in title.lower():
        return None

    poster_url = ""
    og = soup.find("meta", property="og:image")
    if og and og.get("content"):
        poster_url = str(og["content"]).strip()
    if not poster_url:
        for img in soup.find_all("img"):
            src = str(img.get("src") or img.get("data-src") or "").strip()
            if f"/works/{code_upper}/" in src and "cover" in src.lower():
                poster_url = urljoin(JAVWORD_BASE, src)
                break

    samples: List[str] = []
    for img in soup.find_all("img"):
        src = str(img.get("src") or img.get("data-src") or "").strip()
        if f"/works/{code_upper}/sample" in src:
            full = urljoin(JAVWORD_BASE, src)
            if full not in samples:
                samples.append(full)

    actresses = list(
        dict.fromkeys(
            re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
            for a in soup.find_all("a", href=True)
            if "/en/a/" in a["href"] and a.get_text(strip=True)
        )
    )
    genres = list(
        dict.fromkeys(
            re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
            for a in soup.find_all("a", href=True)
            if any(k in a["href"] for k in ("/en/g/", "/en/t/", "/genre", "/tag"))
            and a.get_text(strip=True)
        )
    )

    page_text = soup.get_text(" ", strip=True)
    rel_date = ""
    m_date = re.search(r"Release Date\s*[:\s]+(\d{4}-\d{2}-\d{2})", page_text, re.IGNORECASE)
    if m_date:
        rel_date = m_date.group(1)
    year = int(rel_date[:4]) if len(rel_date) >= 4 and rel_date[:4].isdigit() else None

    runtime = 0
    m_rt = re.search(r"Runtime\s*[:\s]+(\d+)\s*min", page_text, re.IGNORECASE)
    if m_rt:
        runtime = int(m_rt.group(1))

    studio = ""
    m_label = re.search(r"Label\s+([A-Za-z0-9 .&'_-]{2,40}?)(?:\s+User|\s+Release|\s+Runtime|\s+Director|$)", page_text)
    if m_label:
        studio = m_label.group(1).strip()

    director = ""
    m_dir = re.search(r"Director\s+(?:🎬\s*)?([^\s|][^|]{1,35}?)(?:\s+Studio|\s+Label|\s+Release|\s+Runtime|$)", page_text)
    if m_dir:
        director = m_dir.group(1).strip()

    rating = None
    m_rat = re.search(r"★\s*(\d+(?:\.\d+)?)", page_text)
    if m_rat:
        try:
            rating = float(m_rat.group(1))
        except ValueError:
            rating = None

    has_sub = 1 if re.search(r"\bSUB\b", page_text[:1200]) else 0
    magnets = _parse_javword_magnets(soup)

    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if rel_date and rel_date > today_str and not magnets:
        # Unreleased future title (e.g. 2027 preorder) with no magnets yet: skip caching.
        return None

    return {
        "code_id": code_upper,
        "title": title,
        "release_date": rel_date,
        "year": year,
        "runtime": runtime,
        "studio": studio,
        "director": director,
        "actresses": actresses,
        "genres": genres,
        "poster_url": poster_url,
        "samples": samples[:10],
        "magnets": magnets,
        "rating": rating,
        "has_sub": has_sub,
        "source_url": source_url,
    }


def upsert_jav_catalog_entry(entry: Dict[str, Any]) -> None:
    ensure_jav_catalog_schema()
    code_upper = str(entry.get("code_id") or "").upper().strip()
    if not code_upper:
        return
    with db.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO jav_local_catalog (
                code_id, title, release_date, year, runtime, studio, director,
                actresses_json, genres_json, poster_url, samples_json, magnets_json, rating,
                has_sub, source_url, fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(code_id) DO UPDATE SET
                title = COALESCE(NULLIF(excluded.title, ''), jav_local_catalog.title),
                release_date = COALESCE(NULLIF(excluded.release_date, ''), jav_local_catalog.release_date),
                year = COALESCE(excluded.year, jav_local_catalog.year),
                runtime = CASE WHEN excluded.runtime > 0 THEN excluded.runtime ELSE jav_local_catalog.runtime END,
                studio = COALESCE(NULLIF(excluded.studio, ''), jav_local_catalog.studio),
                director = COALESCE(NULLIF(excluded.director, ''), jav_local_catalog.director),
                actresses_json = CASE WHEN excluded.actresses_json != '[]' THEN excluded.actresses_json ELSE jav_local_catalog.actresses_json END,
                genres_json = CASE WHEN excluded.genres_json != '[]' THEN excluded.genres_json ELSE jav_local_catalog.genres_json END,
                poster_url = COALESCE(NULLIF(excluded.poster_url, ''), jav_local_catalog.poster_url),
                samples_json = CASE WHEN excluded.samples_json != '[]' THEN excluded.samples_json ELSE jav_local_catalog.samples_json END,
                magnets_json = CASE WHEN excluded.magnets_json != '[]' THEN excluded.magnets_json ELSE jav_local_catalog.magnets_json END,
                rating = COALESCE(excluded.rating, jav_local_catalog.rating),
                has_sub = MAX(jav_local_catalog.has_sub, excluded.has_sub),
                source_url = COALESCE(NULLIF(excluded.source_url, ''), jav_local_catalog.source_url),
                fetched_at = excluded.fetched_at
            """,
            (
                code_upper,
                str(entry.get("title") or code_upper).strip(),
                str(entry.get("release_date") or "").strip(),
                entry.get("year"),
                int(entry.get("runtime") or 0),
                str(entry.get("studio") or "").strip(),
                str(entry.get("director") or "").strip(),
                json.dumps(entry.get("actresses") or [], ensure_ascii=False),
                json.dumps(entry.get("genres") or [], ensure_ascii=False),
                str(entry.get("poster_url") or "").strip(),
                json.dumps(entry.get("samples") or [], ensure_ascii=False),
                json.dumps(entry.get("magnets") or [], ensure_ascii=False),
                entry.get("rating"),
                1 if entry.get("has_sub") else 0,
                str(entry.get("source_url") or "").strip(),
                _now_iso(),
            ),
        )
        conn.commit()


def fetch_and_cache_javword_movie(
    code_id: str,
    *,
    force: bool = False,
    source_url: str = "",
) -> Optional[Dict[str, Any]]:
    """Lookup code_id in jav_local_catalog first, else scrape javword.com/en/v/<CODE_ID> and cache."""
    code_upper = str(code_id or "").upper().strip()
    if not code_upper:
        return None
    if not force:
        cached = get_local_jav_metadata(code_upper)
        if cached is not None:
            return cached

    urls = []
    clean_src = str(source_url or "").strip()
    if clean_src.startswith("http"):
        urls.append(clean_src)
    default_url = f"{JAVWORD_BASE}/en/v/{code_upper}"
    if default_url not in urls:
        urls.append(default_url)

    saw_404 = False
    had_error = False
    for url in urls:
        try:
            resp = requests.get(url, headers=_HTTP_HEADERS, timeout=20)
            if resp.status_code == 404:
                saw_404 = True
                continue
            if resp.status_code != 200:
                had_error = True
                continue
            parsed = _parse_javword_movie_html(code_upper, resp.text, url)
            if not parsed:
                continue
            upsert_jav_catalog_entry(parsed)
            return get_local_jav_metadata(code_upper)
        except Exception:
            had_error = True
            continue
    # Only a clean 404 (no network/server errors) counts as "not on JavWord".
    if saw_404 and not had_error:
        try:
            _record_miss(code_upper, 404)
        except Exception:
            pass
    return None


def sync_phase_a_from_library_and_popular(
    *,
    library_limit: int = 80,
    popular_artists_limit: int = 10,
    per_artist_works_limit: int = 8,
    delay_s: float = 0.35,
) -> Dict[str, Any]:
    """Phase A: Build local JAV catalog from Library items and top popular JAV artists."""
    import artists_service as artists_svc

    ensure_jav_catalog_schema()
    artists_svc.ensure_artists_schema()

    with db.get_connection() as conn:
        existing_codes = {
            r[0] for r in conn.execute("SELECT code_id FROM jav_local_catalog").fetchall()
        }
        lib_rows = conn.execute(
            """
            SELECT code_id, title, file_name
            FROM media_items
            WHERE content_category = 'jav'
               OR (is_adult = 1 AND code_id IS NOT NULL AND code_id != '')
            ORDER BY id DESC
            """
        ).fetchall()
        top_artists = conn.execute(
            """
            SELECT id, name
            FROM artists
            WHERE category = 'adult' AND sub_type = 'jav' AND profile_url != ''
            ORDER BY media_count DESC, works_count DESC, id ASC
            LIMIT ?
            """,
            (max(1, int(popular_artists_limit)),),
        ).fetchall()

    lib_codes: List[str] = []
    seen_codes: set[str] = set()
    for r in lib_rows:
        cid = str(r["code_id"] or "").strip().upper()
        m = _JAV_CODE_RE.search(f"{cid} {r['title'] or ''} {r['file_name'] or ''}".upper())
        code = m.group(1) if m else cid
        if code and code not in existing_codes and code not in seen_codes:
            seen_codes.add(code)
            lib_codes.append(code)

    artist_codes: List[str] = []
    for ar in top_artists:
        detail = artists_svc.get_artist_detail(int(ar["id"]), fetch_if_empty=True)
        for w in (detail.get("works") or [])[:per_artist_works_limit]:
            code = str(w.get("release_code") or "").strip().upper()
            if code and code not in existing_codes and code not in seen_codes:
                seen_codes.add(code)
                artist_codes.append(code)

    targets = lib_codes[:library_limit] + artist_codes
    cached_ok = 0
    not_found = 0
    for code in targets:
        res = fetch_and_cache_javword_movie(code, force=False)
        if res:
            cached_ok += 1
        else:
            not_found += 1
        if delay_s > 0:
            time.sleep(delay_s)

    with db.get_connection() as conn:
        total_local = conn.execute("SELECT COUNT(*) FROM jav_local_catalog").fetchone()[0]

    return {
        "ok": True,
        "attempted": len(targets),
        "library_candidates": len(lib_codes[:library_limit]),
        "artist_candidates": len(artist_codes),
        "cached_ok": cached_ok,
        "not_found": not_found,
        "total_local_catalog": total_local,
    }


def sync_phase_b_from_artist_works(
    *,
    max_items: int = 80,
    refresh_empty_magnets: bool = True,
    delay_s: float = 0.35,
) -> Dict[str, Any]:
    """Phase B: Populate jav_local_catalog (including magnet links) from artist_works & existing entries."""
    ensure_jav_catalog_schema()
    targets: List[Tuple[str, bool]] = []  # (code_id, force_refresh)
    seen: set[str] = set()

    miss_codes = _load_miss_codes()
    with db.get_connection() as conn:
        if refresh_empty_magnets:
            empty_mag_rows = conn.execute(
                "SELECT code_id FROM jav_local_catalog WHERE magnets_json IS NULL OR magnets_json = '[]' LIMIT ?",
                (max(1, int(max_items) // 2),),
            ).fetchall()
            for r in empty_mag_rows:
                code = str(r["code_id"] or "").strip().upper()
                if code and code not in seen and code not in miss_codes:
                    seen.add(code)
                    targets.append((code, True))

        existing = {r[0] for r in conn.execute("SELECT code_id FROM jav_local_catalog").fetchall()}
        work_rows = conn.execute(
            """
            SELECT DISTINCT aw.release_code
            FROM artist_works aw
            JOIN artists a ON a.id = aw.artist_id
            WHERE aw.release_code IS NOT NULL AND aw.release_code != ''
              AND UPPER(aw.release_code) NOT IN (SELECT code_id FROM jav_local_catalog)
            ORDER BY a.media_count DESC, a.works_count DESC, aw.id ASC
            LIMIT ?
            """,
            (max(1, int(max_items) * 3),),
        ).fetchall()
        for wr in work_rows:
            if len(targets) >= max_items:
                break
            code = str(wr["release_code"] or "").strip().upper()
            if code and code not in existing and code not in seen and code not in miss_codes:
                seen.add(code)
                targets.append((code, False))

    cached_ok = 0
    magnets_found = 0
    not_found = 0
    for code, force_flag in targets:
        res = fetch_and_cache_javword_movie(code, force=force_flag)
        if res:
            cached_ok += 1
            if res.get("magnets"):
                magnets_found += 1
        else:
            not_found += 1
        if delay_s > 0:
            time.sleep(delay_s)

    with db.get_connection() as conn:
        total_local = conn.execute("SELECT COUNT(*) FROM jav_local_catalog").fetchone()[0]
        total_with_magnets = conn.execute(
            "SELECT COUNT(*) FROM jav_local_catalog WHERE magnets_json IS NOT NULL AND magnets_json != '[]'"
        ).fetchone()[0]

    return {
        "ok": True,
        "attempted": len(targets),
        "cached_ok": cached_ok,
        "magnets_found": magnets_found,
        "not_found": not_found,
        "total_local_catalog": total_local,
        "total_with_magnets": total_with_magnets,
    }


def expand_popular_jav_artist_works(
    *,
    max_artists: int = 10,
    delay_s: float = 0.35,
) -> Dict[str, Any]:
    """Fetch JavWord filmographies (/en/a/<id>) for top JAV artists not yet synced to artist_works."""
    import artists_service as artists_svc

    ensure_jav_catalog_schema()
    artists_svc.ensure_artists_schema()

    with db.get_connection() as conn:
        rows = conn.execute(
            """
            SELECT a.id, a.name
            FROM artists a
            WHERE a.category = 'adult'
              AND a.sub_type = 'jav'
              AND a.profile_url != ''
              AND a.id NOT IN (
                  SELECT DISTINCT artist_id FROM artist_works WHERE source_name = 'javword'
              )
            ORDER BY a.media_count DESC, a.works_count DESC, a.id ASC
            LIMIT ?
            """,
            (max(1, int(max_artists)),),
        ).fetchall()

    synced_artists = 0
    total_works = 0
    for r in rows:
        det = artists_svc.get_artist_detail(int(r["id"]), fetch_if_empty=True)
        if det.get("ok"):
            synced_artists += 1
            total_works += len(det.get("works") or [])
        if delay_s > 0:
            time.sleep(delay_s)

    return {
        "ok": True,
        "artists_processed": synced_artists,
        "works_collected": total_works,
    }
