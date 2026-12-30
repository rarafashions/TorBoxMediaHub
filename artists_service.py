"""Relational Artists / Performers service (Library backfill + JavWord JAV scraper)."""

from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

import database_manager as db

JAVWORD_BASE = "https://javword.com"
_JAV_CODE_RE = re.compile(r"\b([A-Z]{2,6}-\d{2,5})\b")
_JUNK_ARTIST_RE = re.compile(
    r"^(?:all idols|most favorited|teen|twenties|milf|mature|big tits|big ass|loli|"
    r".*\bjav actresses\b.*|unknown|various|n/?a|none|actress|cast)$",
    flags=re.IGNORECASE,
)
_SIDEBAR_POLLUTED_NAMES = {
    "michi kitamura",
    "sana matsunaga",
    "sana imanaga",
    "mikana mii",
    "tsubaki hanai",
}
_HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_name(name: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s-]", " ", str(name or "").strip().lower())).strip()


def _artist_key(category: str, name: str) -> str:
    cat = "adult" if str(category or "").lower() == "adult" else "general"
    return f"{cat}:{_normalize_name(name)}"


def ensure_artists_schema() -> None:
    """Create artists and artist_works tables in torbox_media_hub.db if missing."""
    with db.get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS artists (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                artist_key TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                normalized_name TEXT NOT NULL,
                alt_names_json TEXT NOT NULL DEFAULT '[]',
                category TEXT NOT NULL DEFAULT 'general',
                sub_type TEXT NOT NULL DEFAULT '',
                gender TEXT NOT NULL DEFAULT '',
                source_name TEXT NOT NULL DEFAULT 'library',
                external_id TEXT NOT NULL DEFAULT '',
                profile_url TEXT NOT NULL DEFAULT '',
                avatar_url TEXT NOT NULL DEFAULT '',
                bio_meta_json TEXT NOT NULL DEFAULT '{}',
                media_count INTEGER NOT NULL DEFAULT 0,
                works_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_artists_cat_name ON artists(category, normalized_name)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_artists_ext ON artists(source_name, external_id)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS artist_works (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                artist_id INTEGER NOT NULL,
                work_key TEXT NOT NULL,
                release_code TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL,
                year INTEGER,
                poster_url TEXT NOT NULL DEFAULT '',
                rating REAL,
                has_sub INTEGER NOT NULL DEFAULT 0,
                source_url TEXT NOT NULL DEFAULT '',
                media_id INTEGER,
                source_name TEXT NOT NULL DEFAULT 'library',
                updated_at TEXT NOT NULL,
                UNIQUE(artist_id, work_key)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_artist_works_artist ON artist_works(artist_id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_artist_works_code ON artist_works(release_code)"
        )
        conn.commit()


def _is_junk_artist_name(name: str) -> bool:
    clean = re.sub(r"\s+", " ", str(name or "").strip())
    if len(clean) < 2 or len(clean) > 80:
        return True
    if _JUNK_ARTIST_RE.match(clean):
        return True
    return False


def _clean_person_entries(raw_list: List[Any], title_blob: str = "") -> List[Tuple[str, str]]:
    """Extract (name, avatar_url) pairs from strings or {name, profile_url} dicts, filtering junk."""
    parsed: List[Tuple[str, str]] = []
    for x in (raw_list or []):
        if isinstance(x, dict):
            nm = re.sub(r"\s+", " ", str(x.get("name") or "").strip())
            av = str(x.get("profile_url") or x.get("avatar_url") or x.get("image") or "").strip()
            if nm:
                parsed.append((nm, av))
        else:
            nm = re.sub(r"\s+", " ", str(x or "").strip())
            if nm and not nm.startswith("{"):
                parsed.append((nm, ""))

    has_polluted_tags = any(_JUNK_ARTIST_RE.match(nm) for nm, _ in parsed)
    title_low = str(title_blob or "").lower()
    cleaned: List[Tuple[str, str]] = []
    seen: set[str] = set()
    for name, av in parsed:
        if _is_junk_artist_name(name):
            continue
        low = name.lower()
        if has_polluted_tags and low in _SIDEBAR_POLLUTED_NAMES and low not in title_low:
            continue
        if low in seen:
            continue
        seen.add(low)
        cleaned.append((name, av))
    return cleaned


def _find_matching_artist_row(conn: Any, cat: str, norm: str) -> Any:
    key = f"{cat}:{norm}"
    row = conn.execute(
        "SELECT id, alt_names_json, sub_type, gender, source_name, external_id, profile_url, avatar_url, bio_meta_json, works_count FROM artists WHERE artist_key = ?",
        (key,),
    ).fetchone()
    if row is not None or cat != "adult":
        return row
    tokens = [t for t in norm.split() if t]
    if len(tokens) == 2:
        candidates = (f"{cat}:{tokens[0]}{tokens[1]}", f"{cat}:{tokens[1]}{tokens[0]}")
        for cand_key in candidates:
            hit = conn.execute(
                "SELECT id, alt_names_json, sub_type, gender, source_name, external_id, profile_url, avatar_url, bio_meta_json, works_count FROM artists WHERE artist_key = ?",
                (cand_key,),
            ).fetchone()
            if hit is not None:
                return hit
    return None


def _upsert_artist(
    conn: Any,
    *,
    name: str,
    category: str,
    sub_type: str = "",
    gender: str = "",
    source_name: str = "library",
    external_id: str = "",
    profile_url: str = "",
    avatar_url: str = "",
    alt_names: Optional[List[str]] = None,
    bio_meta: Optional[Dict[str, Any]] = None,
    works_count: Optional[int] = None,
) -> Optional[int]:
    clean_name = re.sub(r"\s+", " ", str(name or "").strip())
    norm = _normalize_name(clean_name)
    if not clean_name or not norm or _is_junk_artist_name(clean_name):
        return None
    cat = "adult" if str(category or "").lower() == "adult" else "general"
    key = f"{cat}:{norm}"
    now = _now_iso()

    row = _find_matching_artist_row(conn, cat, norm)
    if row is None:
        conn.execute(
            """
            INSERT INTO artists (
                artist_key, name, normalized_name, alt_names_json, category, sub_type,
                gender, source_name, external_id, profile_url, avatar_url, bio_meta_json,
                media_count, works_count, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
            """,
            (
                key,
                clean_name,
                norm,
                json.dumps(alt_names or [], ensure_ascii=False),
                cat,
                sub_type or "",
                gender or "",
                source_name or "library",
                external_id or "",
                profile_url or "",
                avatar_url or "",
                json.dumps(bio_meta or {}, ensure_ascii=False),
                int(works_count or 0),
                now,
                now,
            ),
        )
        return int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])

    artist_id = int(row["id"])
    merged_alts = db._safe_json_loads(row["alt_names_json"], [])
    for alt in (alt_names or []):
        a = str(alt or "").strip()
        if a and a not in merged_alts:
            merged_alts.append(a)
    merged_bio = db._safe_json_loads(row["bio_meta_json"], {})
    if isinstance(bio_meta, dict):
        merged_bio.update({k: v for k, v in bio_meta.items() if v not in (None, "")})

    conn.execute(
        """
        UPDATE artists SET
            alt_names_json = ?,
            sub_type = ?,
            gender = ?,
            source_name = ?,
            external_id = ?,
            profile_url = ?,
            avatar_url = ?,
            bio_meta_json = ?,
            works_count = ?,
            updated_at = ?
        WHERE id = ?
        """,
        (
            json.dumps(merged_alts, ensure_ascii=False),
            sub_type or row["sub_type"] or "",
            gender or row["gender"] or "",
            source_name if external_id else (row["source_name"] or source_name),
            external_id or row["external_id"] or "",
            profile_url or row["profile_url"] or "",
            avatar_url or row["avatar_url"] or "",
            json.dumps(merged_bio, ensure_ascii=False),
            max(int(row["works_count"] or 0), int(works_count or 0)),
            now,
            artist_id,
        ),
    )
    return artist_id


def _upsert_work(
    conn: Any,
    artist_id: int,
    *,
    title: str,
    release_code: str = "",
    year: Optional[int] = None,
    poster_url: str = "",
    rating: Optional[float] = None,
    has_sub: bool = False,
    source_url: str = "",
    media_id: Optional[int] = None,
    source_name: str = "library",
) -> None:
    clean_title = re.sub(r"\s+", " ", str(title or "").strip())
    if not clean_title:
        return
    code = str(release_code or "").strip().upper()
    work_key = code or _normalize_name(clean_title)
    if not work_key:
        return
    now = _now_iso()
    conn.execute(
        """
        INSERT INTO artist_works (
            artist_id, work_key, release_code, title, year, poster_url,
            rating, has_sub, source_url, media_id, source_name, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(artist_id, work_key) DO UPDATE SET
            title = COALESCE(NULLIF(excluded.title, ''), artist_works.title),
            year = COALESCE(excluded.year, artist_works.year),
            poster_url = COALESCE(NULLIF(excluded.poster_url, ''), artist_works.poster_url),
            rating = COALESCE(excluded.rating, artist_works.rating),
            has_sub = MAX(artist_works.has_sub, excluded.has_sub),
            source_url = COALESCE(NULLIF(excluded.source_url, ''), artist_works.source_url),
            media_id = COALESCE(excluded.media_id, artist_works.media_id),
            updated_at = excluded.updated_at
        """,
        (
            artist_id,
            work_key,
            code,
            clean_title,
            year,
            poster_url or "",
            rating,
            1 if has_sub else 0,
            source_url or "",
            media_id,
            source_name or "library",
            now,
        ),
    )


def _refresh_media_counts(conn: Any) -> None:
    conn.execute(
        """
        UPDATE artists
        SET media_count = (
            SELECT COUNT(*) FROM artist_works
            WHERE artist_works.artist_id = artists.id AND artist_works.media_id IS NOT NULL
        )
        """
    )


def sync_artists_from_library() -> Dict[str, Any]:
    """Backfill artists and artist_works from media_items, keeping general vs adult separate."""
    ensure_artists_schema()
    general_seen: set[int] = set()
    adult_seen: set[int] = set()
    works_linked = 0

    with db.get_connection() as conn:
        # Rebuild library-sourced links cleanly so stale/polluted counts never linger.
        conn.execute("DELETE FROM artist_works WHERE source_name = 'library'")
        conn.execute("UPDATE artist_works SET media_id = NULL WHERE source_name != 'library'")

        rows = conn.execute(
            """
            SELECT id, title, file_name, code_id, content_category, is_adult, year, poster_url,
                   director, actresses_json, cast_json
            FROM media_items
            """
        ).fetchall()

        for row in rows:
            media_id = int(row["id"])
            cat_raw = str(row["content_category"] or "").strip().lower()
            is_adult = bool(row["is_adult"]) or cat_raw in ("adult", "jav", "indo")
            artist_cat = "adult" if is_adult else "general"
            title = str(row["title"] or row["file_name"] or "").strip()
            code_id_val = str(row["code_id"] or "").strip().upper()
            code_match = _JAV_CODE_RE.search(f"{code_id_val} {title} {row['file_name'] or ''}".upper())
            release_code = code_match.group(1) if code_match else code_id_val
            sub_type_default = (
                "jav" if (cat_raw == "jav" or release_code)
                else ("indo" if cat_raw == "indo" else ("western" if is_adult else "actor"))
            )

            actresses = _clean_person_entries(
                db._safe_json_loads(row["actresses_json"], []),
                f"{title} {row['file_name'] or ''}",
            )
            cast_list = _clean_person_entries(
                db._safe_json_loads(row["cast_json"], []),
                f"{title} {row['file_name'] or ''}",
            )

            people: List[Tuple[str, str, str, str]] = []
            for name, av in actresses:
                people.append((name, av, artist_cat, sub_type_default))
            for name, av in cast_list:
                people.append((name, av, artist_cat, sub_type_default))
            director_raw = str(row["director"] or "").strip()
            if director_raw:
                for dname in re.split(r"[,;/]", director_raw):
                    if dname.strip():
                        people.append((dname.strip(), "", artist_cat, "director" if not is_adult else sub_type_default))

            for person_name, person_avatar, p_cat, p_sub in people:
                aid = _upsert_artist(
                    conn,
                    name=person_name,
                    category=p_cat,
                    sub_type=p_sub,
                    avatar_url=person_avatar,
                    source_name="library",
                )
                if aid is None:
                    continue
                if p_cat == "adult":
                    adult_seen.add(aid)
                else:
                    general_seen.add(aid)
                _upsert_work(
                    conn,
                    aid,
                    title=title,
                    release_code=release_code,
                    year=row["year"],
                    poster_url=str(row["poster_url"] or ""),
                    media_id=media_id,
                    source_name="library",
                )
                works_linked += 1

        conn.execute(
            """
            DELETE FROM artists
            WHERE source_name = 'library'
              AND id NOT IN (SELECT DISTINCT artist_id FROM artist_works)
            """
        )
        _refresh_media_counts(conn)
        conn.commit()

    return {
        "ok": True,
        "general_artists": len(general_seen),
        "adult_artists": len(adult_seen),
        "works_linked": works_linked,
    }


def _parse_javword_actor_card(anchor: Any) -> Optional[Dict[str, Any]]:
    href = str(anchor.get("href") or "").strip()
    m = re.search(r"/en/a/(\d+)", href)
    if not m:
        return None
    ext_id = m.group(1)
    img = anchor.find("img")
    avatar_url = ""
    if img:
        avatar_url = str(img.get("src") or img.get("data-src") or "").strip()
        if avatar_url and not avatar_url.startswith("http"):
            avatar_url = urljoin(JAVWORD_BASE, avatar_url)

    raw_text = re.sub(r"\s+", " ", anchor.get_text(" ", strip=True)).strip()
    # Example: "Kawakitasaika 河北彩花（河北彩伽） かわきたさいか H Cup 149 cm 39 works"
    works_match = re.search(r"(\d+)\s+works?\b", raw_text, flags=re.IGNORECASE)
    works_count = int(works_match.group(1)) if works_match else 0
    height_match = re.search(r"\b(\d{3})\s*cm\b", raw_text, flags=re.IGNORECASE)
    height_cm = int(height_match.group(1)) if height_match else None
    cup_match = re.search(r"\b([A-Z])\s*Cup\b", raw_text, flags=re.IGNORECASE)
    cup = cup_match.group(1).upper() if cup_match else ""

    cleaned = re.sub(r"\b\d+\s+works?\b", "", raw_text, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b\d{3}\s*cm\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b[A-Z]\s*Cup\b", "", cleaned, flags=re.IGNORECASE).strip()

    tokens = cleaned.split()
    name = tokens[0] if tokens else (img.get("alt") if img else "") or f"JAV-{ext_id}"
    alt_names = [t for t in tokens[1:] if t]

    return {
        "external_id": ext_id,
        "name": name,
        "alt_names": alt_names,
        "profile_url": urljoin(JAVWORD_BASE, href),
        "avatar_url": avatar_url,
        "works_count": works_count,
        "bio_meta": {
            "cup": cup,
            "height_cm": height_cm,
            "works_count": works_count,
        },
    }


def scrape_javword_actors(
    *,
    start_page: int = 1,
    max_pages: int = 3,
    gender: str = "female",
) -> Dict[str, Any]:
    """Scrape paginated JAV actor directory from javword.com into artists table."""
    ensure_artists_schema()
    scraped = 0
    pages_fetched = 0
    next_page: Optional[int] = max(1, int(start_page or 1))
    limit_pages = max(1, min(int(max_pages or 3), 25))
    errors: List[str] = []

    with db.get_connection() as conn:
        while next_page is not None and pages_fetched < limit_pages:
            url = f"{JAVWORD_BASE}/en/actors?gender={gender}&page={next_page}"
            resp = None
            last_err = ""
            for attempt in range(2):
                try:
                    resp = requests.get(url, headers=_HTTP_HEADERS, timeout=30)
                    if resp.status_code == 200:
                        break
                    last_err = f"HTTP {resp.status_code}"
                except Exception as exc:
                    last_err = str(exc)
                time.sleep(1.5 * (attempt + 1))
            if resp is None or resp.status_code != 200:
                errors.append(f"Page {next_page}: {last_err}")
                break

            soup = BeautifulSoup(resp.text, "html.parser")
            anchors = [a for a in soup.find_all("a", href=True) if "/en/a/" in a["href"]]
            if not anchors:
                break

            seen_ids: set[str] = set()
            for anchor in anchors:
                parsed = _parse_javword_actor_card(anchor)
                if not parsed or parsed["external_id"] in seen_ids:
                    continue
                seen_ids.add(parsed["external_id"])
                _upsert_artist(
                    conn,
                    name=parsed["name"],
                    category="adult",
                    sub_type="jav",
                    gender=gender,
                    source_name="javword",
                    external_id=parsed["external_id"],
                    profile_url=parsed["profile_url"],
                    avatar_url=parsed["avatar_url"],
                    alt_names=parsed["alt_names"],
                    bio_meta=parsed["bio_meta"],
                    works_count=parsed["works_count"],
                )
                scraped += 1

            pages_fetched += 1
            # Follow pagination link for next page if present
            has_next = any(
                f"page={next_page + 1}" in str(a.get("href") or "")
                for a in soup.find_all("a", href=True)
            )
            next_page = (next_page + 1) if has_next else None

        conn.commit()

    return {
        "ok": len(errors) == 0 or scraped > 0,
        "pages_fetched": pages_fetched,
        "actors_upserted": scraped,
        "has_more": next_page is not None,
        "next_page": next_page,
        "errors": errors,
    }


def scrape_javword_actor_detail(artist_id: int) -> Dict[str, Any]:
    """Fetch an actor's JavWord profile page (/en/a/<id>) and persist all movie works."""
    ensure_artists_schema()
    with db.get_connection() as conn:
        row = conn.execute("SELECT * FROM artists WHERE id = ?", (artist_id,)).fetchone()
        if row is None:
            return {"ok": False, "error": "Artist not found."}
        profile_url = str(row["profile_url"] or "").strip()
        if not profile_url and row["external_id"]:
            profile_url = f"{JAVWORD_BASE}/en/a/{row['external_id']}"
        if not profile_url:
            return {"ok": False, "error": "Artist has no JavWord profile URL."}

        resp = requests.get(profile_url, headers=_HTTP_HEADERS, timeout=20)
        if resp.status_code != 200:
            return {"ok": False, "error": f"JavWord returned HTTP {resp.status_code}"}

        soup = BeautifulSoup(resp.text, "html.parser")
        movie_links = [
            a for a in soup.find_all("a", href=True)
            if any(p in a["href"] for p in ("/en/v/", "/en/m/", "/en/d/"))
        ]

        # Preload library release codes for instant in_library matching
        lib_rows = conn.execute(
            "SELECT id, code_id, title, file_name FROM media_items WHERE is_adult = 1 OR content_category IN ('adult','jav','indo')"
        ).fetchall()
        lib_by_code: Dict[str, int] = {}
        for lr in lib_rows:
            cid = str(lr["code_id"] or "").strip().upper()
            m = _JAV_CODE_RE.search(f"{cid} {lr['title'] or ''} {lr['file_name'] or ''}".upper())
            if m:
                lib_by_code[m.group(1)] = int(lr["id"])
            elif cid:
                lib_by_code[cid] = int(lr["id"])

        added = 0
        seen_codes: set[str] = set()
        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        for a in movie_links:
            href = str(a["href"]).strip()
            code_m = _JAV_CODE_RE.search(href.upper()) or _JAV_CODE_RE.search(a.get_text(" ", strip=True).upper())
            code = code_m.group(1) if code_m else ""
            dedupe_key = code or href
            if dedupe_key in seen_codes:
                continue
            seen_codes.add(dedupe_key)

            raw = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
            # Skip unreleased preorder entries or future release dates (> today)
            if re.match(r"^Preorder\b", raw, re.IGNORECASE):
                continue
            date_m = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", raw)
            if date_m and date_m.group(1) > today_str:
                continue
            has_sub = bool(re.search(r"\bSUB\b", raw))
            rating_m = re.search(r"★\s*(\d+(?:\.\d+)?)", raw)
            rating = float(rating_m.group(1)) if rating_m else None

            title = raw
            if code and code in title.upper():
                idx = title.upper().find(code)
                title = title[idx + len(code):].strip(" -:")
            title = title or code or "Untitled"

            img = a.find("img")
            poster_url = ""
            if img:
                poster_url = str(img.get("src") or img.get("data-src") or "").strip()
                if poster_url and not poster_url.startswith("http"):
                    poster_url = urljoin(JAVWORD_BASE, poster_url)

            _upsert_work(
                conn,
                artist_id,
                title=title,
                release_code=code,
                poster_url=poster_url,
                rating=rating,
                has_sub=has_sub,
                source_url=urljoin(JAVWORD_BASE, href),
                media_id=lib_by_code.get(code) if code else None,
                source_name="javword",
            )
            added += 1

        if added:
            conn.execute(
                "UPDATE artists SET works_count = MAX(works_count, ?), updated_at = ? WHERE id = ?",
                (added, _now_iso(), artist_id),
            )
        conn.execute(
            """
            DELETE FROM artists
            WHERE source_name = 'library'
              AND id NOT IN (SELECT DISTINCT artist_id FROM artist_works)
            """
        )
        _refresh_media_counts(conn)
        conn.commit()

    return {"ok": True, "artist_id": artist_id, "works_synced": added}


AWARD_RECOGNIZED_ARTISTS = {
    "angela white", "blake blossom", "vanna bardot", "maitland ward", "anna claire clouds",
    "emily willis", "gianna dior", "autumn falls", "kenzie reeves", "kira noir",
    "yua mikami", "remu suzumori", "aika yumeno", "ayaka kawakita", "shoko takahashi",
    "minami aizawa", "tsukasa aoi", "arisa shinozaki", "sakura momo", "kanna seto",
    "christopher nolan", "bong joon-ho", "denis villeneuve", "park chan-wook",
    "akira kurosawa", "sean baker", "justine triet", "brady corbet",
    "joko anwar", "yandy laurens", "kamila andini", "edwin",
    "mikha tambayong", "reza rahadian", "marissa anita", "diana nasution",
    "mikey madison", "adrien brody", "ralph fiennes", "nicole kidman",
}


def _classify_artist_spotlight(row: Dict[str, Any]) -> Tuple[str, str]:
    """Return (spotlight_tag, spotlight_label) for a performer/artist row."""
    norm = str(row.get("normalized_name") or _normalize_name(str(row.get("name") or ""))).strip().lower()
    media_cnt = int(row.get("media_count") or 0)
    works_cnt = int(row.get("works_count") or 0)
    pop = int(row.get("popularity_score") or 0)
    if norm in AWARD_RECOGNIZED_ARTISTS:
        return "award_winner", "Award Winner"
    if media_cnt > 0:
        return "in_library", "Top in Library"
    if pop >= 80 or works_cnt >= 10:
        return "top_week", "Top of the Week"
    return "fan_favorite", "Fan Favorite"


def sync_artists_safe() -> None:
    """Non-blocking wrapper to refresh artists from Library after enrich/import."""
    try:
        sync_artists_from_library()
    except Exception:
        pass


def sync_selected_artist_from_library(artist_id: int) -> Dict[str, Any]:
    """Reconcile Library-derived works for one explicitly selected artist."""
    ensure_artists_schema()
    with db.get_connection() as conn:
        artist = conn.execute("SELECT * FROM artists WHERE id = ?", (artist_id,)).fetchone()
        if not artist:
            return {"ok": False, "error": "Artist not found."}
        aliases = db._safe_json_loads(artist["alt_names_json"], [])
        names = {_normalize_name(artist["name"])}
        names.update(_normalize_name(name) for name in aliases if isinstance(name, str))
        names.discard("")
        category = str(artist["category"] or "general")
        matches: List[Dict[str, Any]] = []
        rows = conn.execute(
            "SELECT id, title, file_name, code_id, content_category, is_adult, year, poster_url, "
            "director, actresses_json, cast_json FROM media_items"
        )
        for row in rows:
            cat = str(row["content_category"] or "").strip().lower()
            adult = bool(row["is_adult"]) or cat in ("adult", "jav", "indo")
            if ("adult" if adult else "general") != category:
                continue
            title = str(row["title"] or row["file_name"] or "").strip()
            people = _clean_person_entries(db._safe_json_loads(row["actresses_json"], []), title)
            people += _clean_person_entries(db._safe_json_loads(row["cast_json"], []), title)
            people += [(name.strip(), "") for name in re.split(r"[,;/]", str(row["director"] or "")) if name.strip()]
            if not any(_normalize_name(name) in names for name, _ in people):
                continue
            raw_code = str(row["code_id"] or "").strip().upper()
            found = _JAV_CODE_RE.search(f"{raw_code} {title} {row['file_name'] or ''}".upper())
            code = found.group(1) if found else raw_code
            work_key = code or _normalize_name(title)
            if work_key:
                matches.append({"id": int(row["id"]), "title": title, "code": code,
                                "work_key": work_key, "year": row["year"], "poster_url": row["poster_url"] or ""})

        # Only derived Library rows for this artist are rebuilt. External or
        # manually maintained works and their metadata are never deleted.
        conn.execute("DELETE FROM artist_works WHERE artist_id = ? AND source_name = 'library'", (artist_id,))
        linked = 0
        for item in matches:
            existing = conn.execute("SELECT source_name, media_id FROM artist_works WHERE artist_id = ? AND work_key = ?",
                                    (artist_id, item["work_key"])).fetchone()
            if existing and existing["source_name"] != "library":
                if existing["media_id"] is None:
                    conn.execute("UPDATE artist_works SET media_id = ? WHERE artist_id = ? AND work_key = ? AND media_id IS NULL",
                                 (item["id"], artist_id, item["work_key"]))
                    linked += 1
                continue
            _upsert_work(conn, artist_id, title=item["title"], release_code=item["code"], year=item["year"],
                         poster_url=item["poster_url"], media_id=item["id"], source_name="library")
            linked += 1
        conn.execute("UPDATE artists SET media_count = (SELECT COUNT(*) FROM artist_works WHERE artist_id = ? AND media_id IS NOT NULL) WHERE id = ?",
                     (artist_id, artist_id))
        conn.commit()
    return {"ok": True, "artist_id": artist_id, "works_synced": linked}


def list_artists(
    *,
    category: str = "",
    sub_type: str = "",
    q: str = "",
    spotlight: str = "",
    limit: int = 80,
    offset: int = 0,
) -> Dict[str, Any]:
    ensure_artists_schema()
    where: List[str] = []
    params: List[Any] = []
    if category in ("general", "adult"):
        where.append("category = ?")
        params.append(category)
    if sub_type:
        where.append("sub_type = ?")
        params.append(sub_type)
    if q:
        q_clean = re.sub(r"\s+", " ", q.strip().lower())
        q_tokens = [t for t in q_clean.split() if t]
        like = f"%{q_clean}%"
        if len(q_tokens) == 2:
            c1 = f"%{q_tokens[0]}{q_tokens[1]}%"
            c2 = f"%{q_tokens[1]}{q_tokens[0]}%"
            where.append("(normalized_name LIKE ? OR normalized_name LIKE ? OR normalized_name LIKE ? OR LOWER(alt_names_json) LIKE ?)")
            params.extend([like, c1, c2, like])
        else:
            where.append("(normalized_name LIKE ? OR LOWER(alt_names_json) LIKE ?)")
            params.extend([like, like])

    sql_where = ("WHERE " + " AND ".join(where)) if where else ""
    spot = str(spotlight or "").strip().lower()
    with db.get_connection() as conn:
        all_rows = conn.execute(
            f"""
            SELECT * FROM artists
            {sql_where}
            ORDER BY media_count DESC, (CASE WHEN length(avatar_url) > 0 THEN 0 ELSE 1 END) ASC, works_count DESC, name ASC
            """,
            params,
        ).fetchall()

    enriched_rows: List[Dict[str, Any]] = []
    spotlight_counts = {"all": 0, "top_week": 0, "award_winner": 0, "fan_favorite": 0, "in_library": 0}
    for r in all_rows:
        d = dict(r)
        d["alt_names"] = db._safe_json_loads(d.pop("alt_names_json", "[]"), [])
        d["bio_meta"] = db._safe_json_loads(d.pop("bio_meta_json", "{}"), {})
        s_tag, s_label = _classify_artist_spotlight(d)
        d["spotlight_tag"] = s_tag
        d["spotlight_label"] = s_label
        spotlight_counts["all"] += 1
        if s_tag in spotlight_counts:
            spotlight_counts[s_tag] += 1
        # Award winners and in-library artists also qualify for Top of the Week when they have strong works/popularity.
        if s_tag != "top_week" and (int(d.get("works_count") or 0) >= 8 or int(d.get("popularity_score") or 0) >= 80):
            spotlight_counts["top_week"] += 1
        enriched_rows.append(d)

    if spot in ("award_winner", "in_library", "fan_favorite"):
        filtered = [d for d in enriched_rows if d["spotlight_tag"] == spot]
    elif spot == "top_week":
        filtered = [
            d for d in enriched_rows
            if d["spotlight_tag"] == "top_week"
            or int(d.get("works_count") or 0) >= 8
            or int(d.get("popularity_score") or 0) >= 80
        ]
        filtered.sort(
            key=lambda d: (
                1 if d.get("avatar_url") else 0,
                int(d.get("works_count") or 0),
                int(d.get("popularity_score") or 0),
                int(d.get("media_count") or 0),
            ),
            reverse=True,
        )
    else:
        filtered = enriched_rows

    safe_limit = max(1, min(int(limit), 200))
    safe_offset = max(0, int(offset))
    page_items = filtered[safe_offset : safe_offset + safe_limit]
    return {
        "ok": True,
        "total": len(filtered),
        "spotlight": spot or "all",
        "spotlight_counts": spotlight_counts,
        "artists": page_items,
    }


def get_artist_detail(artist_id: int, *, fetch_if_empty: bool = True) -> Dict[str, Any]:
    ensure_artists_schema()
    with db.get_connection() as conn:
        row = conn.execute("SELECT * FROM artists WHERE id = ?", (artist_id,)).fetchone()
        if row is None:
            return {"ok": False, "error": "Artist not found."}
        works = conn.execute(
            "SELECT * FROM artist_works WHERE artist_id = ? ORDER BY media_id IS NULL, year DESC, id ASC",
            (artist_id,),
        ).fetchall()

    has_javword = any(w["source_name"] == "javword" for w in works)
    if fetch_if_empty and not has_javword and row["profile_url"]:
        scrape_javword_actor_detail(artist_id)
        with db.get_connection() as conn:
            row = conn.execute("SELECT * FROM artists WHERE id = ?", (artist_id,)).fetchone() or row
            works = conn.execute(
                "SELECT * FROM artist_works WHERE artist_id = ? ORDER BY media_id IS NULL, year DESC, id ASC",
                (artist_id,),
            ).fetchall()

    works_out: List[Dict[str, Any]] = []
    codes = [str(w["release_code"] or "").strip().upper() for w in works if w["release_code"]]
    catalog_by_code: Dict[str, Dict[str, Any]] = {}
    if codes:
        try:
            import javword_catalog_service as jw_cat

            jw_cat.ensure_jav_catalog_schema()
            placeholders = ",".join("?" for _ in codes)
            with db.get_connection() as conn:
                crows = conn.execute(
                    f"SELECT code_id, poster_url, magnets_json FROM jav_local_catalog WHERE code_id IN ({placeholders})",
                    codes,
                ).fetchall()
            for cr in crows:
                catalog_by_code[str(cr["code_id"]).upper()] = {
                    "poster_url": str(cr["poster_url"] or ""),
                    "magnets": db._safe_json_loads(cr["magnets_json"], []),
                }
        except Exception:
            pass

    for w in works:
        wd = dict(w)
        code_u = str(wd.get("release_code") or "").strip().upper()
        cat_info = catalog_by_code.get(code_u) or {}
        if not wd.get("poster_url") and cat_info.get("poster_url"):
            wd["poster_url"] = cat_info["poster_url"]
        wd["magnets"] = cat_info.get("magnets") or []
        works_out.append(wd)

    artist = dict(row)
    artist["alt_names"] = db._safe_json_loads(artist.pop("alt_names_json", "[]"), [])
    artist["bio_meta"] = db._safe_json_loads(artist.pop("bio_meta_json", "{}"), {})
    return {
        "ok": True,
        "artist": artist,
        "works": works_out,
    }


def get_javword_work_magnets(
    code_id: str,
    *,
    source_url: str = "",
    refresh: bool = False,
) -> Dict[str, Any]:
    """Fetch/return cached magnet links for a JAV release code from javword.com."""
    import javword_catalog_service as jw_cat

    code_upper = str(code_id or "").strip().upper()
    if not code_upper:
        return {"ok": False, "error": "Release code is required.", "magnets": []}
    res = jw_cat.fetch_and_cache_javword_movie(code_upper, force=refresh, source_url=source_url)
    if not res:
        return {
            "ok": True,
            "code_id": code_upper,
            "magnets": [],
            "message": f"No magnet links found on JavWord for {code_upper}. Try 'Find in Manual Finder'.",
        }
    magnets = res.get("magnets") or []
    if not magnets and not refresh:
        res = jw_cat.fetch_and_cache_javword_movie(code_upper, force=True, source_url=source_url) or res
        magnets = res.get("magnets") or []
    return {
        "ok": True,
        "code_id": code_upper,
        "title": res.get("title") or code_upper,
        "poster_url": res.get("poster_url") or "",
        "magnets": magnets,
        "message": "" if magnets else f"No magnet links listed on JavWord for {code_upper}. Try 'Find in Manual Finder'.",
    }


def _fetch_tmdb_person_avatar(name: str, api_key: str) -> str:
    if not api_key or not name:
        return ""
    try:
        resp = requests.get(
            "https://api.themoviedb.org/3/search/person",
            params={"api_key": api_key, "query": name, "include_adult": "false"},
            timeout=12,
        )
        if resp.status_code != 200:
            return ""
        results = (resp.json() or {}).get("results") or []
        for item in results:
            path = str((item or {}).get("profile_path") or "").strip()
            if path:
                return f"https://image.tmdb.org/t/p/w342{path}"
    except Exception:
        return ""
    return ""


def _fetch_tpdb_performer_avatar(name: str, api_key: str) -> str:
    if not api_key or not name:
        return ""
    try:
        resp = requests.get(
            "https://api.theporndb.net/performers",
            headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
            params={"q": name, "per_page": 3},
            timeout=12,
        )
        if resp.status_code != 200:
            return ""
        data = (resp.json() or {}).get("data") or []
        for item in data:
            if not isinstance(item, dict):
                continue
            for key in ("image", "poster", "thumbnail"):
                val = str(item.get(key) or "").strip()
                if val.startswith("http"):
                    return val
    except Exception:
        return ""
    return ""


def enrich_artist_avatars(*, category: str = "", sub_type: str = "", limit: int = 600) -> Dict[str, Any]:
    """Fetch real profile photos from TMDB (general) and ThePornDB (adult) for artists missing avatars."""
    ensure_artists_schema()
    settings = db.get_settings()
    tmdb_key = str(settings.get("tmdb_api_key") or "").strip()
    tpdb_key = str(settings.get("tpdb_api_key") or "").strip()

    where = ["(avatar_url IS NULL OR avatar_url = '')"]
    params: List[Any] = []
    if category in ("general", "adult"):
        where.append("category = ?")
        params.append(category)
    if sub_type:
        where.append("sub_type = ?")
        params.append(sub_type)

    with db.get_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT id, name, category, sub_type
            FROM artists
            WHERE {' AND '.join(where)}
            ORDER BY media_count DESC, works_count DESC, id ASC
            LIMIT ?
            """,
            [*params, max(1, min(int(limit), 1000))],
        ).fetchall()

    targets = [dict(r) for r in rows]
    if not targets:
        return {"ok": True, "checked": 0, "updated": 0}

    def _resolve(item: Dict[str, Any]) -> Tuple[int, str]:
        if item["category"] == "general":
            return item["id"], _fetch_tmdb_person_avatar(item["name"], tmdb_key)
        return item["id"], _fetch_tpdb_performer_avatar(item["name"], tpdb_key)

    updates: List[Tuple[str, str, int]] = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(_resolve, t) for t in targets]
        for fut in as_completed(futures):
            try:
                aid, url = fut.result()
                if url:
                    updates.append((url, _now_iso(), aid))
            except Exception:
                pass

    if updates:
        with db.get_connection() as conn:
            conn.executemany(
                "UPDATE artists SET avatar_url = ?, updated_at = ? WHERE id = ?",
                updates,
            )
            conn.commit()

    return {"ok": True, "checked": len(targets), "updated": len(updates)}
