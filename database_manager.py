import hashlib
import json
import logging
import os
import platform
import posixpath
import sys

import platform_support
import re
import sqlite3
import time
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

LOGGER = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _resolve_data_dir(environ=None, test_mode=None) -> str:
    """Resolve the data directory.

    Precedence:
    1. explicit ``TBH_DATA_DIR`` (developer intent, CI runners);
    2. an automatic throwaway directory when running under a test runner —
       a stray ``DELETE`` in a test must never touch the live database, no
       matter which test module imported this file first;
    3. the project root (production default).

    Exposed as a function so tests can verify the policy without mutating
    module globals.
    """
    environ = os.environ if environ is None else environ
    override = environ.get("TBH_DATA_DIR")
    if override:
        return os.path.abspath(override)
    if test_mode is None:
        test_mode = "unittest" in sys.modules or "pytest" in sys.modules
    if test_mode:
        import tempfile

        return tempfile.mkdtemp(prefix="tbh-tests-")
    return BASE_DIR


DATA_DIR = _resolve_data_dir()

DB_DIR = os.path.join(DATA_DIR, "database")
BACKUP_DIR = os.path.join(DATA_DIR, "backups")
CACHE_DIR = os.path.join(DATA_DIR, "cache")
PLAYLIST_DIR = os.path.join(DATA_DIR, "playlists")
STATIC_DIR = os.path.join(BASE_DIR, "static")
DB_PATH = os.path.join(DB_DIR, "torbox_media_hub.db")

VALID_CATEGORIES = {
    "uncategorized",
    "jav",
    "english_adult",
    "indo",
    "indo_movie",
    "general_movie",
    "tv_show",
    "anime",
    "donghua",
}


VALID_CLASSIFICATION_STATUSES = {
    "pending",
    "classified",
    "needs_review",
    "manually_classified",
}
CLASSIFICATION_MIGRATION_ID = "tbh_v1_2_phase2_classification_schema"
POSTER_MIGRATION_ID = "tbh_v1_2_phase4_poster_reliability"
TITLE_OVERRIDE_MIGRATION_ID = "tbh_v1_2_manual_title_override"
DUAL_SUBTITLE_MIGRATION_ID = "tbh_v1_2_phase6b_dual_subtitles"
TORBOX_HINT_MIGRATION_ID = "tbh_v1_3d4_torbox_hint_metadata"
CLASSIFIER_VERSION_MIGRATION_ID = "tbh_v1_3d5_multicat5_indo"
RICH_DETAIL_MIGRATION_ID = "tbh_v1_12_8_rich_media_detail"
CURATED_FILMS_MIGRATION_ID = "tbh_v1_5_curated_films_feed"
DS_CATALOG_MIGRATION_ID = "tbh_v1_9_drunkenslug_catalog"
SELECTED_CATALOG_MIGRATION_ID = "tbh_v1_9_selected_keywords_catalog"
DS_BROWSE_MIGRATION_ID = "tbh_v1_11_drunkenslug_browse"
SERIES_META_MIGRATION_ID = "tbh_v1_13_series_meta"
SERIES_IDENTITY_MIGRATION_ID = "tbh_v2_1_series_meta_title_keys"
LOCAL_FIRST_CATALOG_MIGRATION_ID = "tbh_v2_2_local_first_catalog_phase3"
LOCAL_FIRST_CATALOG_PHASE5_MIGRATION_ID = "tbh_v2_3_local_first_catalog_phase5_metadata_assets"
VALID_POSTER_STATUSES = {"not_checked", "found", "missing", "invalid_url", "invalid_image", "unreachable", "load_error", "manual"}

# Categories whose metadata and artwork are supplied only by their own Discovery
# Hub source or video feed, never by an external metadata provider (Product
# Owner decision 2027-01-02; AGENTS.md §1.2.3). A metadata/cover gap here is a
# source-only limitation with manual fill, not provider-actionable work.
SOURCE_SUPPLIED_CATEGORIES = ("indo", "indo_movie")


def _source_supplied_metadata_message(category: str) -> str:
    """Honest event message for a source-supplied category that has no metadata."""
    if str(category or "").strip().lower() == "indo_movie":
        return "IndonesiaMovies metadata is kept from Roxxy; missing fields are filled manually."
    return (
        "Indo metadata is supplied only by Discovery Hub sources and video feeds; "
        "missing fields are filled manually."
    )


def detect_runtime_os() -> str:
    """Detects the current runtime OS, including Android/Termux."""
    return platform_support.detect_runtime_os()


def get_default_player_paths() -> Dict[str, str]:
    """Return discovered player paths, falling back to conventional install paths."""
    os_name = detect_runtime_os()
    if os_name == "android":
        return {"vlc": "android://org.videolan.vlc", "mpv": "android://is.xyz.mpv", "custom": "android://auto"}
    defaults = {
        "vlc": platform_support.resolve_executable("vlc") or (r"C:\Program Files\VideoLAN\VLC\vlc.exe" if os_name == "windows" else ("/Applications/VLC.app/Contents/MacOS/VLC" if os_name == "darwin" else "/usr/bin/vlc")),
        "mpv": platform_support.resolve_executable("mpv") or (r"C:\Program Files\mpv\mpv.exe" if os_name == "windows" else ("/opt/homebrew/bin/mpv" if os_name == "darwin" else "/usr/bin/mpv")),
        "custom": "",
    }
    if os_name == "windows":
        defaults.update({"potplayer": r"C:\Program Files\DAUM\PotPlayer\PotPlayerMini64.exe", "mpchc": r"C:\Program Files\MPC-HC\mpc-hc64.exe"})
    if os_name == "darwin":
        defaults["iina"] = "/Applications/IINA.app/Contents/MacOS/iina-cli"
    return defaults


def get_default_download_dir() -> str:
    """Return the conventional local download directory for yt-dlp/aria2c."""
    configured = (os.environ.get("TBH_DOWNLOAD_DIR") or "").strip()
    if configured:
        return os.path.abspath(os.path.expanduser(os.path.expandvars(configured)))
    return os.path.join(os.path.expanduser("~"), "Downloads", "TorBox Media Hub")


_DEFAULT_PATHS = get_default_player_paths()

DEFAULT_SETTINGS: Dict[str, str] = {
    "torbox_api_key": "",
    "tmdb_api_key": "",
    # TMDb metadata language (opt-in localized titles); default preserves en-US.
    "tmdb_language": "en-US",
    "tpdb_api_key": "",
    # StashDB (stash-box GraphQL) is the primary English Adult metadata provider
    # with ThePornDB as fallback (and a JAV fallback); optional, empty default
    # keeps installs provider-free.
    "stashdb_api_key": "",
    "drunkenslug_api_key": "",
    "nzbgeek_api_key": "",
    "newznab_url": "",
    "newznab_api_key": "",
    "prowlarr_url": "",
    "prowlarr_api_key": "",
    "nzbfinder_api_key": "",
    "opensubtitles_api_key": "",
    "subdl_api_key": "",
    "local_scan_paths": "[]",
    "local_download_path": "",
    # Legacy Roxxy slot; kept writable so old pages and the shared setting stay aligned.
    "roxxy_download_path": "",
    "media_player": "vlc",
    "vlc_path": _DEFAULT_PATHS.get("vlc", ""),
    "mpv_path": _DEFAULT_PATHS.get("mpv", ""),
    "custom_player_path": "",
    "custom_player_args": "",
    # JSON list of adult provider keys the user switched off in Discovery Hub.
    "adult_disabled_providers": "[]",
    # Trakt identity.  The client id is public in an authorize URL but is kept
    # server-side for consistency; tokens are written only by trakt_client and
    # are intentionally absent from DEFAULT_SETTINGS so save_settings() can
    # never persist a token from a browser payload.
    "trakt_client_id": "",
    "trakt_redirect_uri": "",
    # Smart News AI Agent LLM configuration.
    "ai_provider": "disabled",
    "ai_gemini_api_key": "",
    "ai_gemini_model": "gemini-3.5-flash-lite",
    "ai_openai_api_key": "",
    "ai_openai_model": "gpt-4o-mini",
    "ai_openai_base_url": "https://api.openai.com/v1",
    "ai_ollama_url": "http://127.0.0.1:11434",
    "ai_ollama_model": "llama3.2",
}


def derive_series_title(raw_title: str) -> str:
    """Normalizes a title into its base series title without episode/season suffixes."""
    import title_policy
    cleaned = title_policy.clean_title(raw_title or "")
    t = cleaned or os.path.splitext(raw_title or "")[0]
    t = re.sub(r"(?i)\s+\bpart\s*\d+\b.*$", "", t)
    t = re.sub(r"(?i)\s+\b(?:season\s*\d+|\d+(?:st|nd|rd|th)\s+season)\b.*$", "", t)
    t = re.sub(r"\s+", " ", t).strip(" -_")
    return t or (raw_title or "Untitled Series")


# A TorBox parent (site rip / season pack) that expands to several video files
# loses the pack name when each file becomes its own Library row. These helpers
# group such packs under the parent title so the Series surface can show them.
_PACK_MIN_FILES = 3
_PACK_VIDEO_EXTENSIONS = (
    ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".ts", ".m2ts",
)
_PACK_SXXE_RE = re.compile(
    r"(?i)(?:^|[\s._\-\[\(])S\d{1,2}[\s._-]*E\d{1,4}(?:$|[\s._\-\]\)])"
)
_PACK_NXN_RE = re.compile(
    r"(?i)(?:^|[\s._\-\[\(])\d{1,2}x\d{1,4}(?:$|[\s._\-\]\)])"
)
_PACK_EPISODE_PREFIX_RE = re.compile(r"^\s*(\d{1,4})(?:\D|$)")
_PACK_SCENE_RE = re.compile(
    r"(?i)(?:^|[\s._\-\[\(])scene[\s._-]*(\d{1,4})(?=$|[\s._\-\]\)])"
)
_PACK_SITE_RIP_RE = re.compile(
    r"(?i)\b(?:sites?\s*[-_. ]?rip|videos?\s*[-_. ]?pack|\d+\s+(?:movies?|films?|videos?|parts?))\b"
)
_PACK_PART_RE = re.compile(
    r"(?i)(?:^|[\s._-])(\d{1,3})[\s._-]+part[\s._-]+(\d{1,3})(?:$|[\s._-])"
)
_PACK_SPLIT_SCENES_RE = re.compile(r"(?i)\bsplit\s*[-_. ]*scenes?\b")
_PACK_QUALITY_SPLIT_RE = re.compile(
    r"(?i)(?:^|\s)(?:"
    r"1080p|720p|2160p|480p|4K|WEB-?DL|WEBRip|BluRay|BDRip|DVDRip|HDRip|"
    r"x264|x265|H264|H265|HEVC|10bit|AAC|AC3|DTS|FLAC"
    r")(?:$|\s)"
)
_PACK_GENERIC_TITLES = frozenset({
    "downloads", "download", "movies", "movie", "films", "film", "videos",
    "video", "media", "library", "sports", "uncategorized", "torrents",
    "other", "new folder", "temp",
})


def _pack_row_is_locked(item: Dict[str, Any]) -> bool:
    """Manual title or classification lock: pack grouping must not touch the row."""
    return bool(
        int(item.get("title_is_manual") or 0)
        or int(item.get("classification_locked") or 0)
    )


def _pack_normalize_name(raw: str) -> str:
    """Turn ``a+b.c_d`` into ``a b c d`` for marker matching and titles."""
    return re.sub(r"[+._]+", " ", str(raw or ""))


def _pack_is_site_rip(raw_parent: str) -> bool:
    return bool(_PACK_SITE_RIP_RE.search(_pack_normalize_name(raw_parent)))


def _pack_is_split_scenes(raw_parent: str) -> bool:
    return bool(_PACK_SPLIT_SCENES_RE.search(_pack_normalize_name(raw_parent)))


def _is_protected_adult_pack_item(item: Dict[str, Any], pack_ids: set) -> bool:
    """True for grouped packs and clearly-adult site-rip parent rows.

    Pack numbering must not be read as TV episode evidence, and a sibling
    master must not propagate ``tv_show`` back onto an adult site-rip pack.
    """
    if int(item.get("id") or 0) in pack_ids:
        return True
    parent = str(item.get("parent_name") or "")
    if not _pack_is_site_rip(parent):
        return False
    import metadata_engine as meta_eng

    return bool(meta_eng._known_adult_site_rip_parent(parent))


def _pack_series_title(raw_parent: str) -> str:
    """Turn a TorBox parent name into a usable base series title (rule 5.3).

    Returns an empty string for opaque hashes, generic folder names and
    too-short names so an unhelpful parent never becomes a fake series. A
    trailing release year is dropped only when a quality token follows it;
    a bare trailing year stays part of the title.
    """
    raw = str(raw_parent or "").strip()
    if not raw:
        return ""
    compact = re.sub(r"[^0-9A-Za-z]", "", raw)
    if len(compact) >= 24 and re.fullmatch(r"[0-9a-fA-F]{24,}", compact):
        return ""
    import title_policy
    # Pack parents use +, ., _ as separators; normalize them before the title
    # policy runs so years/quality tokens sit on real token boundaries.
    normalized = _pack_normalize_name(raw)
    # Drop pack labels first so a year before them becomes a real trailing year.
    precleaned = re.sub(
        r"(?i)\b(?:full[\s._-]*)?(?:sites?[\s._-]*rip|videos?[\s._-]*pack)\b",
        " ", normalized,
    )
    precleaned = re.sub(r"(?i)\b\d+\s+(?:movies?|films?|videos?)\b", " ", precleaned)
    precleaned = re.sub(r"(?i)\bcurrent\s+as\s+of\b.*$", " ", precleaned)
    precleaned = re.sub(r"\s+", " ", precleaned).strip()
    trailing_year = re.search(r"(?:^|\s)((?:19|20)\d{2})$", precleaned)
    title = title_policy.clean_title(precleaned, keep_brackets=False)
    title = re.sub(r"@\S+", " ", title)
    title = re.sub(r"\s+", " ", title).strip(" -_@")
    if trailing_year and title and not title.endswith(trailing_year.group(1)):
        title = f"{title} {trailing_year.group(1)}"
    if (
        len(title) < 2
        or title.isdigit()
        or title.casefold() in _PACK_GENERIC_TITLES
    ):
        return ""
    return title[:300]


def _pack_leading_numbers(video_items: List[Dict[str, Any]]) -> Dict[int, int]:
    """Return 1..N from leading file numbers, or ``{}`` when they are not exactly that."""
    numbers: Dict[int, int] = {}
    seen = set()
    for item in video_items:
        stem = os.path.splitext(str(item.get("file_name") or ""))[0]
        match = _PACK_EPISODE_PREFIX_RE.match(stem)
        if not match:
            return {}
        value = int(match.group(1))
        if value <= 0 or value in seen:
            return {}
        seen.add(value)
        numbers[item["id"]] = value
    if set(numbers.values()) != set(range(1, len(video_items) + 1)):
        return {}
    return numbers


def _pack_part_numbers(video_items: List[Dict[str, Any]]) -> Dict[int, int]:
    """Assign sequential numbers when every file follows ``<name>-<N>-part-<M>``."""
    parsed = []
    for item in video_items:
        stem = os.path.splitext(str(item.get("file_name") or ""))[0]
        match = _PACK_PART_RE.search(stem)
        if not match:
            return {}
        parsed.append((int(match.group(1)), int(match.group(2)), stem.lower(), item["id"]))
    parsed.sort()
    return {item_id: index for index, (_, _, _, item_id) in enumerate(parsed, start=1)}


def _pack_episode_numbers(video_items: List[Dict[str, Any]]) -> Dict[int, int]:
    """Auto numbering priority: 1..N leading numbers, Scene N, part pattern, order."""
    numbers = _pack_leading_numbers(video_items)
    if len(numbers) == len(video_items):
        return numbers
    scene_numbers = _pack_scene_numbers(video_items)
    if len(scene_numbers) == len(video_items):
        return scene_numbers
    part_numbers = _pack_part_numbers(video_items)
    if len(part_numbers) == len(video_items):
        return part_numbers
    ordered = sorted(video_items, key=lambda it: str(it.get("file_name") or "").lower())
    return {item["id"]: index for index, item in enumerate(ordered, start=1)}


def _pack_scene_numbers(video_items: List[Dict[str, Any]]) -> Dict[int, int]:
    """Numbers from an explicit "Scene N" marker, or ``{}`` when not every row has one."""
    numbers: Dict[int, int] = {}
    seen = set()
    for item in video_items:
        stem = os.path.splitext(str(item.get("file_name") or ""))[0]
        match = _PACK_SCENE_RE.search(stem)
        if not match:
            return {}
        value = int(match.group(1))
        if value <= 0 or value in seen:
            return {}
        seen.add(value)
        numbers[item["id"]] = value
    return numbers


def _pack_scene_title(video_items: List[Dict[str, Any]]) -> str:
    """Title shared by a split-scene pack, e.g. "Team Skeet - Daughter Swap 19".

    The parent name of these releases is mostly tags (studio, year, quality,
    SPLIT SCENES), so the common prefix of the file names is the readable part.
    """
    prefixes = []
    for item in video_items:
        stem = os.path.splitext(str(item.get("file_name") or ""))[0]
        match = _PACK_SCENE_RE.search(stem)
        if not match:
            return ""
        prefixes.append(stem[: match.start()])
    try:
        shared = os.path.commonpath(prefixes)
    except ValueError:
        shared = ""
    title = re.sub(r"\s+", " ", shared).strip(" -_.")
    title = _PACK_QUALITY_SPLIT_RE.split(title)[0].strip(" -_.")
    import title_policy
    title = title_policy.clean_title(title)
    return title if len(title) >= 2 else ""


_PACK_ELIGIBLE_CATEGORIES = {"english_adult", "general_movie", "uncategorized"}
_PACK_MODES = {"auto", "sequential", "manual", "off"}


def pack_key(kind: Any, item_id: Any) -> str:
    """Stable key for a TorBox parent across syncs and restarts."""
    return f"{str(kind or '').strip().lower()}:{str(item_id or '').strip()}"


def _pack_table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone() is not None


def _pack_settings_map(conn: sqlite3.Connection) -> Dict[str, Dict[str, Any]]:
    if not _pack_table_exists(conn, "pack_settings"):
        return {}
    return {
        row["pack_key"]: dict(row)
        for row in conn.execute("SELECT * FROM pack_settings")
    }


def _pack_numbers_for_mode(
    videos: List[Dict[str, Any]], mode: str, episode_start: int
) -> Dict[int, int]:
    if mode == "auto":
        return _pack_episode_numbers(videos)
    ordered = sorted(videos, key=lambda it: str(it.get("file_name") or "").lower())
    start = 1 if mode == "sequential" else max(1, int(episode_start or 1))
    scene = _pack_scene_numbers(videos)
    if len(scene) == len(videos):
        # "Scene 10" sorts before "Scene 2"; keep the explicit mark.
        return {item_id: start + value - 1 for item_id, value in scene.items()}
    return {item["id"]: start + index for index, item in enumerate(ordered)}


def _pack_replace_audit(
    conn: sqlite3.Connection, rows: List[Dict[str, Any]]
) -> None:
    """Record the last decision for every candidate pack (one row per parent)."""
    if not _pack_table_exists(conn, "pack_audit"):
        return
    now = datetime.now().isoformat(timespec="seconds")
    conn.execute("DELETE FROM pack_audit")
    for row in rows:
        conn.execute(
            "INSERT OR REPLACE INTO pack_audit ("
            "pack_key, torbox_kind, torbox_item_id, parent_name, series_title,"
            " video_files, decision, reason, updated_at"
            ") VALUES (?,?,?,?,?,?,?,?,?)",
            (
                row["pack_key"], row.get("torbox_kind"), row.get("torbox_item_id"),
                row.get("parent_name") or "", row.get("series_title") or "",
                int(row.get("video_files") or 0), row.get("decision") or "skipped",
                row.get("reason") or "", now,
            ),
        )


def cloud_series_folder(path: Any) -> str:
    """Normalize a cloud video path; retain a marked parent above episode folders."""
    parts = str(path or "").replace(chr(92), "/").strip("/").split("/")
    if len(parts) < 2 or any(part in ("", ".", "..") for part in parts):
        return ""
    folder = parts[:-1]
    if len(folder) > 1 and re.fullmatch(r"(?i)(?:episodes?|scenes?|season[ ._-]*\d+)", folder[-1]):
        folder.pop()
    return "/".join(folder).lower()


def adult_series_source_key(item: Dict[str, Any]) -> str:
    """Return a stable marked mother-folder identity, or empty if unknown."""
    if item.get("source_type") == "cloud":
        kind = str(item.get("torbox_kind") or "").strip().lower()
        ident = str(item.get("torbox_item_id") or "").strip()
        folder = cloud_series_folder(item.get("cloud_relative_path"))
        marked = _pack_is_site_rip(item.get("parent_name") or "") or _pack_is_site_rip(posixpath.basename(folder))
        if kind and ident and marked:
            return f"cloud:{kind}:{ident}:{folder}" if folder else f"cloud:{kind}:{ident}"
    if item.get("source_type") == "local" and item.get("file_path"):
        folder = os.path.normcase(os.path.abspath(os.path.dirname(item["file_path"])))
        if not _pack_is_site_rip(os.path.basename(folder)):
            folder = os.path.dirname(folder)
        if folder and _pack_is_site_rip(os.path.basename(folder)):
            return "local:" + folder
    return ""


def _apply_local_folder_series_grouping(conn: sqlite3.Connection, items: List[Dict[str, Any]]) -> Tuple[int, set]:
    """Group marked local pack folders by their full path, not basename (rule 5.3)."""
    folders: Dict[str, List[Dict[str, Any]]] = {}
    for item in items:
        if item.get("source_type") != "local":
            continue
        if str(item.get("content_category") or "") not in _PACK_ELIGIBLE_CATEGORIES:
            continue
        path = str(item.get("file_path") or "")
        if not path or os.path.splitext(path)[1].lower() not in _PACK_VIDEO_EXTENSIONS:
            continue
        folder = os.path.normcase(os.path.abspath(os.path.dirname(path)))
        if not _pack_is_site_rip(os.path.basename(folder)):
            folder = os.path.dirname(folder)
        if not folder or not _pack_is_site_rip(os.path.basename(folder)):
            continue
        folders.setdefault(folder, []).append(item)
    updated = 0
    touched: set = set()
    for folder, videos in folders.items():
        if len(videos) < _PACK_MIN_FILES or any(int(v.get("title_is_manual") or 0) or int(v.get("classification_locked") or 0) for v in videos):
            continue
        raw_folder = os.path.dirname(str(videos[0].get("file_path") or ""))
        if not _pack_is_site_rip(os.path.basename(raw_folder)):
            raw_folder = os.path.dirname(raw_folder)
        title = _pack_series_title(os.path.basename(raw_folder or folder))
        if not title:
            continue
        numbers = _pack_episode_numbers(videos)
        for item in videos:
            episode = numbers[item["id"]]
            touched.add(item["id"])
            new_title = _pack_generic_file_title(item, title)
            if (
                item.get("series_title") == title
                and item.get("season_num") == 1
                and item.get("episode_num") == episode
                and (not new_title or (item.get("title") or "") == new_title)
            ):
                continue
            if new_title:
                conn.execute(
                    "UPDATE media_items SET series_title = ?, season_num = 1,"
                    " episode_num = ?, title = ? WHERE id = ?",
                    (title, episode, new_title, item["id"]),
                )
                item["title"] = new_title
            else:
                conn.execute(
                    "UPDATE media_items SET series_title = ?, season_num = 1, episode_num = ? WHERE id = ?",
                    (title, episode, item["id"]),
                )
            item.update(series_title=title, season_num=1, episode_num=episode)
            updated += 1
    return updated, touched


def _pack_generic_file_title(item: Dict[str, Any], series_title: str) -> str:
    """Return ``series_title`` for a bare-number file (``01.mp4``), else ``""``.

    Rule 5.3: a file title is kept when informative; when the file is only a
    number, the pack title is the display title instead of ``001``.
    """
    file_name = str(item.get("file_name") or "").strip()
    stem = os.path.splitext(os.path.basename(file_name))[0].strip()
    if not re.fullmatch(r"\d{1,4}", stem):
        return ""
    current = str(item.get("title") or "").strip()
    if current and current.casefold() not in {stem.casefold(), file_name.casefold()}:
        return ""
    return series_title


def _pack_bare_number_stem(item: Dict[str, Any]) -> str:
    stem = os.path.splitext(os.path.basename(str(item.get("file_name") or "")))[0].strip()
    return stem if re.fullmatch(r"\d{1,4}", stem) else ""


def _apply_pack_series_grouping(
    conn: sqlite3.Connection, items: List[Dict[str, Any]]
) -> Tuple[int, set]:
    """Group multi-file TorBox parents into one series (idempotent).

    Only finished cloud parents in a category that has no external episode
    catalogue (adult site rips, leftover movie rows) with at least
    ``_PACK_MIN_FILES`` video files qualify. A parent qualifies only when it is
    branded a site rip or its files are numbered 1..N, so a single film split
    into scenes is never shown as a fake series **unless the user forces a
    numbering mode** for that parent. A ``split scenes`` parent whose files
    carry unique 1..N leading numbers (001.mp4, 002.mp4...) qualifies like any
    other numbered pack; Scene-word files without leading numbers stay skipped.
    Mainstream ``tv_show``/``anime``/
    ``donghua`` packs are left to their own SxxExx consolidation, and JAV/Indo
    code packs are skipped because a code is one title, not a series. Packs that
    already expose SxxExx/NxNN keep their parsed episode numbers. Auto numbering
    follows rule 5.3 (SxxExx/NxNN, 1..N leading numbers, Scene N, part pattern,
    then filename order for unnumbered site rips). A bare-number file
    (``01.mp4``) takes the pack title; informative per-file titles are kept.
    Rows with ``title_is_manual`` or ``classification_locked`` are never
    renumbered, and a pack containing one is skipped. Category is left alone so
    adult packs keep their adult category and gate.

    ``pack_settings`` can override a parent: ``auto`` (default), ``sequential``
    (1..N, or the explicit "Scene N" mark when every file has one), ``manual``
    (``episode_start``..N), or ``off`` (never group). Every candidate decision
    is written to ``pack_audit`` for the Settings panel.

    Returns ``(updated_rows, touched_ids)`` so the caller can keep the assigned
    series title instead of re-deriving it from the file name.
    """
    settings = _pack_settings_map(conn)
    parents: Dict[tuple, List[Dict[str, Any]]] = {}
    for item in items:
        if str(item.get("source_type") or "") != "cloud":
            continue
        if str(item.get("content_category") or "") not in _PACK_ELIGIBLE_CATEGORIES:
            continue
        kind = str(item.get("torbox_kind") or "").strip().lower()
        parent_id = str(item.get("torbox_item_id") or "").strip()
        if not kind or not parent_id:
            continue
        parents.setdefault((kind, parent_id), []).append(item)

    updated = 0
    touched: set = set()
    audit_rows: List[Dict[str, Any]] = []
    previous_decisions: Dict[str, str] = {}
    if _pack_table_exists(conn, "pack_audit"):
        previous_decisions = {
            row["pack_key"]: row["decision"]
            for row in conn.execute("SELECT pack_key, decision FROM pack_audit")
        }
    expanded_parents = {}
    for (kind, parent_id), group in parents.items():
        known = {cloud_series_folder(item.get("cloud_relative_path")) for item in group}
        known.discard("")
        # Do not silently combine known and unknown folders within a parent.
        if len(known) > 1 or (known and any(not cloud_series_folder(item.get("cloud_relative_path")) for item in group)):
            for folder in sorted(known):
                expanded_parents[(kind, parent_id, folder)] = [
                    item for item in group if cloud_series_folder(item.get("cloud_relative_path")) == folder]
            unknown = [item for item in group if not cloud_series_folder(item.get("cloud_relative_path"))]
            if unknown:
                expanded_parents[(kind, parent_id, "")] = unknown
        else:
            expanded_parents[(kind, parent_id, "")] = group
    for (kind, parent_id, folder), group in expanded_parents.items():
        videos = [
            item for item in group
            if os.path.splitext(str(item.get("file_name") or ""))[1].lower()
            in _PACK_VIDEO_EXTENSIONS
        ]
        if len(videos) < _PACK_MIN_FILES:
            continue
        parent_key = pack_key(kind, parent_id)
        key = parent_key + (":folder:" + hashlib.sha256(folder.encode("utf8")).hexdigest()[:16] if folder else "")
        source_parent_raw = str(videos[0].get("parent_name") or "")
        if folder:
            raw_parts = str(videos[0].get("cloud_relative_path") or "").replace(chr(92), "/").strip("/").split("/")
            parent_raw = raw_parts[len(folder.split("/")) - 1]
        else:
            parent_raw = source_parent_raw
        decision = {
            "pack_key": key,
            "torbox_kind": kind,
            "torbox_item_id": parent_id,
            "parent_name": parent_raw,
            "video_files": len(videos),
            "decision": "skipped",
            "reason": "",
        }
        settings_row = settings.get(key) or (settings.get(parent_key) if not folder else {}) or {}
        mode = str(settings_row.get("numbering_mode") or "auto").strip().lower()
        if mode not in _PACK_MODES:
            mode = "auto"

        if mode == "off":
            # Explicit user choice: undo a grouping this pass applied earlier.
            # Rows that already lost their episode numbers (Stage A derived
            # only a title) are left alone so the pass stays idempotent.
            for item in videos:
                if _pack_row_is_locked(item):
                    continue
                if (
                    item.get("season_num") is None
                    and item.get("episode_num") is None
                ):
                    continue
                bare_stem = _pack_bare_number_stem(item)
                current_title = str(item.get("title") or "").strip()
                restore_title = (
                    bare_stem
                    if bare_stem and current_title == str(item.get("series_title") or "").strip()
                    else ""
                )
                if restore_title:
                    conn.execute(
                        "UPDATE media_items SET series_title = NULL, season_num = NULL,"
                        " episode_num = NULL, title = ? WHERE id = ?",
                        (restore_title, item["id"]),
                    )
                    item["title"] = restore_title
                else:
                    conn.execute(
                        "UPDATE media_items SET series_title = NULL, season_num = NULL,"
                        " episode_num = NULL WHERE id = ?",
                        (item["id"],),
                    )
                item["series_title"] = None
                item["season_num"] = None
                item["episode_num"] = None
                updated += 1
            decision["reason"] = "off"
            audit_rows.append(decision)
            continue

        if any(int(item.get("title_is_manual") or 0) for item in videos):
            decision["reason"] = "manual_title"
            audit_rows.append(decision)
            continue
        if any(int(item.get("classification_locked") or 0) for item in videos):
            decision["reason"] = "classification_locked"
            audit_rows.append(decision)
            continue
        if (
            mode == "auto"
            and _pack_is_split_scenes(parent_raw)
            and not _pack_leading_numbers(videos)
        ):
            # A split film stays one title unless its files show a real
            # collection order (001.mp4, 002.mp4...). Numbered split-scene
            # packs of 3+ files are grouped below; Scene-word files without
            # leading numbers remain skipped, and the user may force a mode.
            # When the override is removed again, undo the grouping this pass
            # applied so Reset really resets.
            if previous_decisions.get(key) == "grouped":
                for item in videos:
                    if _pack_row_is_locked(item):
                        continue
                    if (
                        item.get("series_title") is None
                        and item.get("season_num") is None
                        and item.get("episode_num") is None
                    ):
                        continue
                    conn.execute(
                        "UPDATE media_items SET series_title = NULL,"
                        " season_num = NULL, episode_num = NULL WHERE id = ?",
                        (item["id"],),
                    )
                    item["series_title"] = None
                    item["season_num"] = None
                    item["episode_num"] = None
                    updated += 1
            decision["reason"] = "split_scenes"
            audit_rows.append(decision)
            continue
        if any(
            _PACK_SXXE_RE.search(
                f"{item.get('parent_name') or ''} {item.get('file_name') or ''}"
            )
            or _PACK_NXN_RE.search(
                f"{item.get('parent_name') or ''} {item.get('file_name') or ''}"
            )
            for item in videos
        ):
            decision["reason"] = "sxxe"
            audit_rows.append(decision)
            continue

        # A pack needs evidence that it is a collection and not one film cut
        # into parts: either the parent is a site rip, or every file starts
        # with a unique number (001.mp4, 002.mp4...). Unnumbered, unbranded
        # multi-file parents (clip compilations, split scenes without a label)
        # stay as individual rows. An explicit manual title or mode counts as
        # user intent and bypasses the evidence gate.
        leading = _pack_leading_numbers(videos)
        if mode == "auto" and not leading and not (_pack_is_site_rip(parent_raw) or _pack_is_site_rip(source_parent_raw)):
            decision["reason"] = "no_evidence"
            audit_rows.append(decision)
            continue

        title = str(settings_row.get("series_title") or "").strip()
        if not title:
            if _pack_is_split_scenes(parent_raw):
                title = _pack_scene_title(videos) or _pack_series_title(parent_raw)
            else:
                title = _pack_series_title(parent_raw)
        if not title:
            decision["reason"] = "no_title"
            audit_rows.append(decision)
            continue

        numbers = _pack_numbers_for_mode(
            videos, mode, int(settings_row.get("episode_start") or 1)
        )
        # Supplied folder art is selected during inspection by source path.
        # Never copy an arbitrary episode or external-provider poster to siblings.
        for item in videos:
            episode = numbers.get(item["id"])
            if episode is None:
                continue
            touched.add(item["id"])
            new_title = _pack_generic_file_title(item, title)
            if (
                (item.get("series_title") or "") == title
                and item.get("season_num") == 1
                and item.get("episode_num") == episode
                and (not new_title or (item.get("title") or "") == new_title)
            ):
                pass
            elif new_title:
                conn.execute(
                    "UPDATE media_items SET series_title = ?, season_num = 1,"
                    " episode_num = ?, title = ? WHERE id = ?",
                    (title, episode, new_title, item["id"]),
                )
                item["series_title"] = title
                item["season_num"] = 1
                item["episode_num"] = episode
                item["title"] = new_title
                updated += 1
            else:
                conn.execute(
                    "UPDATE media_items SET series_title = ?, season_num = 1,"
                    " episode_num = ? WHERE id = ?",
                    (title, episode, item["id"]),
                )
                item["series_title"] = title
                item["season_num"] = 1
                item["episode_num"] = episode
                updated += 1

        decision["series_title"] = title
        decision["decision"] = "grouped"
        decision["reason"] = mode
        audit_rows.append(decision)

    _pack_replace_audit(conn, audit_rows)
    return updated, touched


def _adult_site_rip_tv_pack_groups(
    conn: sqlite3.Connection,
) -> List[Dict[str, Any]]:
    """Return tv_show packs whose parent is a known adult site rip.

    A group is eligible only when it has at least the normal pack minimum of
    video files and no row carries a manual title/classification lock. Rows
    outside the eligible group are never touched.
    """
    import metadata_engine as meta_eng

    rows = conn.execute(
        """SELECT id, torbox_kind, torbox_item_id, parent_name, file_name,
                  content_category, classification_method, classification_status,
                  classification_locked, title_is_manual
             FROM media_items
            WHERE content_category = 'tv_show'"""
    ).fetchall()
    grouped: Dict[tuple, List[Dict[str, Any]]] = {}
    for raw in rows:
        row = dict(raw)
        parent = str(row.get("parent_name") or "").strip()
        kind = str(row.get("torbox_kind") or "").strip().lower()
        item_id = str(row.get("torbox_item_id") or "").strip()
        if not parent or not kind or not item_id:
            continue
        if os.path.splitext(str(row.get("file_name") or ""))[1].lower() not in _PACK_VIDEO_EXTENSIONS:
            continue
        if not _pack_is_site_rip(parent):
            continue
        if not meta_eng._known_adult_site_rip_parent(parent):
            continue
        grouped.setdefault((kind, item_id, parent), []).append(row)

    candidates: List[Dict[str, Any]] = []
    for (kind, item_id, parent), group in grouped.items():
        if len(group) < _PACK_MIN_FILES:
            continue
        blocked = any(
            int(row.get("classification_locked") or 0)
            or int(row.get("title_is_manual") or 0)
            or str(row.get("classification_status") or "").lower() == "manually_classified"
            or str(row.get("classification_method") or "").lower() == "manual"
            for row in group
        )
        if blocked:
            continue
        candidates.append(
            {
                "pack_key": pack_key(kind, item_id),
                "torbox_kind": kind,
                "torbox_item_id": item_id,
                "parent_name": parent,
                "video_files": len(group),
                "ids": [int(row["id"]) for row in group],
                "rows": group,
            }
        )
    candidates.sort(key=lambda entry: (entry["pack_key"], entry["parent_name"]))
    return candidates


def repair_adult_site_rip_pack_series(
    *,
    apply: bool = False,
    conn: Optional[sqlite3.Connection] = None,
) -> Dict[str, Any]:
    """Dry-run or repair tv_show rows belonging to known adult site-rip packs.

    The repair re-runs the canonical classifier for every row, requires an
    ``english_adult`` verdict, persists the classification through the normal
    history/audit path, then reconsolidates series/pack numbering. It never
    overrides a manual title, manual classification, or classification lock.
    """
    own_conn = conn is None
    if own_conn:
        conn = get_connection()
    try:
        groups = _adult_site_rip_tv_pack_groups(conn)
        report: Dict[str, Any] = {
            "ok": True,
            "dry_run": not apply,
            "groups": [
                {
                    "pack_key": group["pack_key"],
                    "parent_name": group["parent_name"],
                    "video_files": group["video_files"],
                    "candidate_ids": group["ids"],
                }
                for group in groups
            ],
            "candidate_rows": sum(group["video_files"] for group in groups),
            "reclassified": 0,
            "consolidated_rows": 0,
            "classification_methods": sorted(
                {
                    str(row.get("classification_method") or "")
                    for group in groups
                    for row in group["rows"]
                }
            ),
            "classifier_skipped": [],
        }
        if not apply:
            return report

        import classification_engine as class_eng

        applied_ids: List[int] = []
        for group in groups:
            results = []
            group_skipped = []
            for row in group["rows"]:
                result = class_eng.classify_media(
                    str(row.get("file_name") or ""),
                    parent_name=str(row.get("parent_name") or ""),
                )
                if result.get("detected_category") != "english_adult":
                    group_skipped.append(
                        {
                            "id": int(row["id"]),
                            "category": result.get("detected_category"),
                            "method": result.get("classification_method"),
                        }
                    )
                results.append((row, result))
            if group_skipped:
                # Never partially repair a pack whose canonical verdict no
                # longer supports English Adult; leave the whole group intact.
                report["classifier_skipped"].extend(group_skipped)
                continue
            for row, result in results:
                saved = save_classification_result(
                    int(row["id"]),
                    result,
                    changed_by="repair_adult_site_rip_pack",
                    note="Reclassify misclassified adult site-rip pack as English Adult",
                    apply_title=False,
                    conn=conn,
                )
                if saved:
                    applied_ids.append(int(row["id"]))
            report["reclassified"] = len(applied_ids)
        if applied_ids:
            report["consolidated_rows"] = int(consolidate_series_groups(conn) or 0)
        if own_conn:
            conn.commit()
        return report
    except Exception:
        if own_conn:
            conn.rollback()
        raise
    finally:
        if own_conn:
            conn.close()


def pack_audit_rows(limit: int = 300) -> List[Dict[str, Any]]:
    """Last consolidation decision per candidate TorBox pack."""
    with get_connection() as conn:
        if not _pack_table_exists(conn, "pack_audit"):
            return []
        rows = conn.execute(
            "SELECT * FROM pack_audit ORDER BY video_files DESC, parent_name COLLATE NOCASE"
            " LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    return [dict(row) for row in rows]


def pack_settings_list() -> List[Dict[str, Any]]:
    with get_connection() as conn:
        if not _pack_table_exists(conn, "pack_settings"):
            return []
        rows = conn.execute("SELECT * FROM pack_settings ORDER BY pack_key").fetchall()
    return [dict(row) for row in rows]


def pack_settings_get(kind: Any, item_id: Any) -> Dict[str, Any]:
    key = pack_key(kind, item_id)
    with get_connection() as conn:
        if not _pack_table_exists(conn, "pack_settings"):
            return {}
        row = conn.execute(
            "SELECT * FROM pack_settings WHERE pack_key = ?", (key,)
        ).fetchone()
    return dict(row) if row else {}


def pack_settings_set(
    kind: Any,
    item_id: Any,
    numbering_mode: str = "auto",
    series_title: str = "",
    episode_start: int = 1,
    pack_key_value: Optional[str] = None,
) -> Dict[str, Any]:
    """Persist a per-pack curation choice. ``auto`` removes the override.

    ``pack_key_value`` targets an exact (possibly folder-expanded) audit key
    such as ``torrent:123:folder:abc`` instead of the base parent key.
    """
    kind_value = str(kind or "").strip().lower()
    item_value = str(item_id or "").strip()
    if not kind_value or not item_value:
        raise ValueError("kind and item_id are required.")
    mode = str(numbering_mode or "auto").strip().lower()
    if mode not in _PACK_MODES:
        raise ValueError("numbering_mode must be auto, sequential, manual or off.")
    title = str(series_title or "").strip()[:300]
    start = int(episode_start or 1)
    if start < 1:
        start = 1
    base_key = pack_key(kind_value, item_value)
    key = base_key
    if pack_key_value is not None:
        candidate = str(pack_key_value or "").strip()
        if candidate != base_key and not candidate.startswith(base_key + ":"):
            raise ValueError("pack_key does not belong to this TorBox parent.")
        key = candidate
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        if mode == "auto" and not title and start == 1:
            conn.execute("DELETE FROM pack_settings WHERE pack_key = ?", (key,))
        else:
            conn.execute(
                "INSERT INTO pack_settings (pack_key, numbering_mode, series_title,"
                " episode_start, updated_at) VALUES (?,?,?,?,?)"
                " ON CONFLICT(pack_key) DO UPDATE SET numbering_mode = excluded.numbering_mode,"
                " series_title = excluded.series_title,"
                " episode_start = excluded.episode_start, updated_at = excluded.updated_at",
                (key, mode, title, start, now),
            )
        conn.commit()
        if key != base_key:
            row = conn.execute(
                "SELECT * FROM pack_settings WHERE pack_key = ?", (key,),
            ).fetchone()
            return dict(row) if row else {}
    return pack_settings_get(kind_value, item_value)


def pack_settings_delete(
    kind: Any,
    item_id: Any,
    *,
    pack_key_value: Optional[str] = None,
) -> bool:
    base_key = pack_key(kind, item_id)
    key = base_key
    if pack_key_value is not None:
        candidate = str(pack_key_value or "").strip()
        if candidate != base_key and not candidate.startswith(base_key + ":"):
            raise ValueError("pack_key does not belong to this TorBox parent.")
        key = candidate
    with get_connection() as conn:
        if not _pack_table_exists(conn, "pack_settings"):
            return False
        cur = conn.execute("DELETE FROM pack_settings WHERE pack_key = ?", (key,))
        conn.commit()
        return cur.rowcount > 0


def pack_lock_summaries() -> Dict[str, Dict[str, int]]:
    """Per-parent pack lock counts, distinguishing manually edited titles.

    Counts only eligible pack video rows (the same population used by
    ``_apply_pack_series_grouping``); a manually classified JAV child of an
    adult pack is not counted as a pack lock.
    """
    with get_connection() as conn:
        rows = conn.execute(
            """SELECT torbox_kind, torbox_item_id, file_name, content_category,
                      classification_locked, title_is_manual
                 FROM media_items
                WHERE torbox_kind IS NOT NULL AND torbox_item_id IS NOT NULL"""
        ).fetchall()
    summaries: Dict[str, Dict[str, int]] = {}
    for raw in rows:
        row = dict(raw)
        kind = str(row.get("torbox_kind") or "").strip().lower()
        item_id = str(row.get("torbox_item_id") or "").strip()
        if not kind or not item_id:
            continue
        if str(row.get("content_category") or "") not in _PACK_ELIGIBLE_CATEGORIES:
            continue
        if os.path.splitext(str(row.get("file_name") or ""))[1].lower() not in _PACK_VIDEO_EXTENSIONS:
            continue
        entry = summaries.setdefault(
            pack_key(kind, item_id),
            {"video_files": 0, "classification_locked_files": 0, "manual_title_files": 0},
        )
        entry["video_files"] += 1
        if int(row.get("classification_locked") or 0):
            entry["classification_locked_files"] += 1
        if int(row.get("title_is_manual") or 0):
            entry["manual_title_files"] += 1
    return summaries


def unlock_pack_classification_locks(
    kind: Any,
    item_id: Any,
    *,
    changed_by: str = "pack_override",
    note: str = "Pack grouping override unlocked classification",
) -> int:
    """Clear classification locks for eligible video rows under one pack.

    Only ``classification_locked`` is cleared; manually edited titles remain
    protected. Each row gets a normal classification-history entry so the
    override is auditable. Returns the number of unlocked rows.
    """
    kind_value = str(kind or "").strip().lower()
    item_value = str(item_id or "").strip()
    if not kind_value or not item_value:
        raise ValueError("kind and item_id are required.")
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        rows = conn.execute(
            """SELECT * FROM media_items
                WHERE torbox_kind = ? AND torbox_item_id = ?
                  AND classification_locked = 1""",
            (kind_value, item_value),
        ).fetchall()
        unlocked = 0
        for raw in rows:
            row = dict(raw)
            if str(row.get("content_category") or "") not in _PACK_ELIGIBLE_CATEGORIES:
                continue
            if os.path.splitext(str(row.get("file_name") or ""))[1].lower() not in _PACK_VIDEO_EXTENSIONS:
                continue
            conn.execute(
                "UPDATE media_items SET classification_locked = 0, updated_at = ? WHERE id = ?",
                (now, int(row["id"])),
            )
            conn.execute(
                """INSERT INTO media_classification_history (
                    media_id, previous_category, new_category,
                    previous_normalized_title, new_normalized_title,
                    previous_status, new_status, previous_locked, new_locked,
                    classification_method, category_confidence, signals_json,
                    changed_by, note, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, 0, ?, ?, ?, ?, ?, ?)""",
                (
                    int(row["id"]),
                    row.get("content_category"),
                    row.get("content_category"),
                    row.get("normalized_title"),
                    row.get("normalized_title"),
                    row.get("classification_status"),
                    row.get("classification_status"),
                    row.get("classification_method"),
                    row.get("category_confidence"),
                    row.get("classification_signals_json") or "[]",
                    str(changed_by or "pack_override")[:80],
                    str(note or "Pack grouping override")[:300],
                    now,
                ),
            )
            unlocked += 1
        conn.commit()
    return unlocked


SYNC_RESUME_TTL_SEC = 3600
SYNC_PENDING_TTL_SEC = 6 * 3600


def sync_checkpoint_get(kind: str, ttl_sec: int = SYNC_RESUME_TTL_SEC) -> Optional[Dict[str, Any]]:
    """Return a fresh checkpoint for a provider kind, or ``None``."""
    with get_connection() as conn:
        if not _pack_table_exists(conn, "sync_checkpoints"):
            return None
        row = conn.execute(
            "SELECT * FROM sync_checkpoints WHERE kind = ?", (kind,)
        ).fetchone()
    if not row:
        return None
    try:
        stamp = datetime.fromisoformat(row["updated_at"])
    except (TypeError, ValueError):
        return None
    if (datetime.now() - stamp).total_seconds() > max(1, int(ttl_sec)):
        return None
    return dict(row)


def sync_checkpoint_save(kind: str, offset: int) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        if not _pack_table_exists(conn, "sync_checkpoints"):
            return
        conn.execute(
            "INSERT INTO sync_checkpoints (kind, offset, updated_at) VALUES (?,?,?)"
            " ON CONFLICT(kind) DO UPDATE SET offset = excluded.offset,"
            " updated_at = excluded.updated_at",
            (kind, max(-1, int(offset)), now),
        )
        conn.commit()


def sync_checkpoint_done(kind: str) -> None:
    """Mark a provider list fully fetched so a resume skips re-reading it."""
    sync_checkpoint_save(kind, -1)


def sync_checkpoint_clear() -> None:
    with get_connection() as conn:
        if _pack_table_exists(conn, "sync_checkpoints"):
            conn.execute("DELETE FROM sync_checkpoints")
        if _pack_table_exists(conn, "sync_pending_entries"):
            conn.execute("DELETE FROM sync_pending_entries")
        conn.commit()


def sync_pending_save(entries: List[Dict[str, Any]]) -> None:
    """Stage discovered entries so a restarted sync can resume importing them."""
    if not entries:
        return
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        if not _pack_table_exists(conn, "sync_pending_entries"):
            return
        for entry in entries:
            key = f"{entry.get('kind')}:{entry.get('item_id')}:{entry.get('file_id')}"
            payload = json.dumps(entry, default=str)
            conn.execute(
                "INSERT OR REPLACE INTO sync_pending_entries"
                " (unique_key, payload_json, created_at) VALUES (?,?,?)",
                (key, payload, now),
            )
        conn.commit()


def sync_pending_load(ttl_sec: int = SYNC_PENDING_TTL_SEC) -> List[Dict[str, Any]]:
    with get_connection() as conn:
        if not _pack_table_exists(conn, "sync_pending_entries"):
            return []
        rows = conn.execute(
            "SELECT payload_json, created_at FROM sync_pending_entries"
            " ORDER BY unique_key"
        ).fetchall()
    now = datetime.now()
    entries: List[Dict[str, Any]] = []
    for row in rows:
        try:
            created = datetime.fromisoformat(row["created_at"])
        except (TypeError, ValueError):
            continue
        if (now - created).total_seconds() > max(1, int(ttl_sec)):
            continue
        try:
            payload = json.loads(row["payload_json"])
        except (TypeError, ValueError):
            continue
        if isinstance(payload, dict):
            entries.append(payload)
    return entries


def sync_run_start(incremental: bool = False) -> int:
    """Open a run row so the last sync outcome survives a page reload."""
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        if not _pack_table_exists(conn, "sync_runs"):
            return 0
        # A run still marked running belongs to a crashed process.
        conn.execute(
            "UPDATE sync_runs SET status = 'interrupted', finished_at = ?"
            " WHERE status = 'running'",
            (now,),
        )
        cur = conn.execute(
            "INSERT INTO sync_runs (started_at, status, incremental) VALUES (?, 'running', ?)",
            (now, 1 if incremental else 0),
        )
        conn.commit()
        return int(cur.lastrowid or 0)


def sync_run_finish(
    run_id: int,
    status: str,
    discovered: int = 0,
    source_counts: Optional[Dict[str, int]] = None,
    skipped: int = 0,
    archived: int = 0,
    resumed: bool = False,
    errors: Optional[List[str]] = None,
    summary: str = "",
) -> None:
    if not run_id:
        return
    counts = source_counts or {}
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        if not _pack_table_exists(conn, "sync_runs"):
            return
        conn.execute(
            "UPDATE sync_runs SET finished_at = ?, status = ?, discovered = ?,"
            " torrent_files = ?, usenet_files = ?, webdl_files = ?, skipped = ?,"
            " archived = ?, resumed = ?, errors_json = ?, summary = ? WHERE id = ?",
            (
                now, str(status or "completed"), max(0, int(discovered)),
                int(counts.get("torrent") or 0), int(counts.get("usenet") or 0),
                int(counts.get("webdl") or 0), max(0, int(skipped)),
                max(0, int(archived)), 1 if resumed else 0,
                json.dumps(list(errors or [])[:20]), str(summary or "")[:2000],
                int(run_id),
            ),
        )
        conn.commit()


def sync_run_list(limit: int = 15) -> List[Dict[str, Any]]:
    with get_connection() as conn:
        if not _pack_table_exists(conn, "sync_runs"):
            return []
        rows = conn.execute(
            "SELECT * FROM sync_runs ORDER BY id DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    out: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        try:
            item["errors"] = json.loads(item.pop("errors_json", "[]") or "[]")
        except (TypeError, ValueError):
            item["errors"] = []
        out.append(item)
    return out


STARTUP_BACKUP_MAX_AGE_DAYS = 7


def _latest_backup_age_days() -> Optional[float]:
    if not os.path.isdir(BACKUP_DIR):
        return None
    newest = None
    for name in os.listdir(BACKUP_DIR):
        if not name.endswith(".db"):
            continue
        path = os.path.join(BACKUP_DIR, name)
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            continue
        if newest is None or mtime > newest:
            newest = mtime
    if newest is None:
        return None
    return (time.time() - newest) / 86400.0


def ensure_startup_safety() -> Dict[str, Any]:
    """Quick-check the DB and keep a rolling weekly backup.

    Runs before migrations so a latent corruption is reported with a clear
    message instead of surfacing as a random SQL error later.
    """
    result: Dict[str, Any] = {"checked": False, "backup_file": None}
    if not os.path.isfile(DB_PATH):
        return result
    probe = sqlite3.connect(DB_PATH, timeout=30)
    try:
        row = probe.execute("PRAGMA quick_check").fetchone()
        status = str(row[0] if row else "unknown")
    except sqlite3.DatabaseError as exc:
        raise RuntimeError(
            f"Database cannot be opened or is corrupt ({exc}). Restore a backup"
            " from the backups folder before starting the app again."
        ) from exc
    finally:
        probe.close()
    result["checked"] = True
    result["integrity"] = status
    if status.lower() != "ok":
        raise RuntimeError(
            f"Database quick_check failed ({status}). Restore a backup from the"
            " backups folder before starting the app again."
        )
    age = _latest_backup_age_days()
    result["backup_age_days"] = None if age is None else round(age, 2)
    if age is None or age > STARTUP_BACKUP_MAX_AGE_DAYS:
        result["backup_file"] = create_db_backup().get("backup_file")
    return result


class ClosingSQLiteConnection(sqlite3.Connection):
    """SQLite connection that also closes when used as a context manager.

    sqlite3.Connection.__exit__ commits or rolls back, but does not close the
    connection. Closing here prevents Windows file locks from surviving a
    ``with get_connection()`` block while preserving normal transaction rules.
    """

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def get_connection() -> sqlite3.Connection:
    """Open SQLite connection with predictable lock and corruption safeguards."""
    os.makedirs(DB_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30, factory=ClosingSQLiteConnection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000;")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 30000;")
    return conn


def is_retryable_sqlite_error(error: BaseException) -> bool:
    """Identify transient SQLite contention, never hide schema errors."""
    message = str(error).lower()
    return isinstance(error, sqlite3.OperationalError) and any(
        marker in message for marker in ("database is locked", "database is busy", "unable to open database")
    )


def run_with_sqlite_retry(operation, attempts: int = 3):
    """Run short DB operation with bounded backoff for transient lock errors."""
    last_error = None
    for attempt in range(max(1, attempts)):
        try:
            return operation()
        except sqlite3.OperationalError as error:
            last_error = error
            if not is_retryable_sqlite_error(error) or attempt + 1 >= attempts:
                raise
            time.sleep((0.1, 0.3, 0.8)[min(attempt, 2)])
    raise last_error


def _classifier_version() -> str:
    """Return the active classifier revision without a module-level import cycle."""
    try:
        from classification_engine import CLASSIFIER_VERSION

        return CLASSIFIER_VERSION
    except Exception:
        return "d2-multicat-10"


def _run_vacuum_standalone() -> None:
    """Runs VACUUM on an isolated autocommit connection outside active transactions."""
    if not os.path.exists(DB_PATH):
        return
    vconn = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    try:
        vconn.execute("PRAGMA busy_timeout = 30000;")
        vconn.execute("VACUUM;")
    finally:
        vconn.close()


def consolidate_series_groups(conn: Optional[sqlite3.Connection] = None) -> int:
    """
    Menyatukan seluruh episode yang berasal dari serial yang sama berdasarkan:
    1. Ekstraksi ulang SxxExx / NxNN dari file_name & parent_name
    2. tmdb_id / anilist_id yang sama
    3. Prefix judul serial kanonik (misal 'House of the Dragon 3x03 ...' -> 'House of the Dragon')
    4. Memastikan item episodik tidak tertinggal di kategori 'general_movie' atau 'uncategorized'
    """
    own_conn = conn is None
    if own_conn:
        conn = get_connection()

    updated_rows = 0
    try:
        rows = conn.execute("SELECT * FROM media_items").fetchall()
        items = [dict(r) for r in rows]

        # Langkah 0: paket site rip / season pack dari satu TorBox parent yang
        # tidak punya pola SxxExx tetap harus punya judul seri dan nomor episode.
        updated_rows, pack_ids = _apply_pack_series_grouping(conn, items)
        local_updated, local_ids = _apply_local_folder_series_grouping(conn, items)
        updated_rows += local_updated
        pack_ids.update(local_ids)

        # Langkah A: Perbaiki item episodik yang salah kategori atau belum punya season/episode/series_title bersih
        import metadata_engine as meta_eng
        for it in items:
            raw_name = f"{it.get('parent_name') or ''} {it.get('file_name') or ''}".strip()
            m_sxe = re.search(r"(?i)(?:^|[\s._\-\[\(])S(\d{1,2})[\s._-]*E(\d{1,4})(?:$|[\s._\-\]\)])", raw_name)
            m_nxn = re.search(r"(?i)(?:^|[\s._\-\[\(])(\d{1,2})x(\d{1,4})(?:$|[\s._\-\]\)])", raw_name)
            # "Episode 4" / "Ep. 4" / "E04" states the same thing as SxxExx and
            # NxNN, just spelled out; adult reality packs use it almost
            # exclusively. Without it every file stays unnumbered and the whole
            # pack is hidden by the Series view's adult three-episode rule.
            m_ep = re.search(
                r"(?i)(?:^|[\s._\-\[\(])(?:Episode|Ep|E)[\s._-]*(\d{1,4})(?:$|[\s._\-\]\)])",
                raw_name,
            )

            new_s = it.get("season_num")
            new_e = it.get("episode_num")
            if m_sxe:
                new_s = new_s if new_s is not None else int(m_sxe.group(1))
                new_e = new_e if new_e is not None else int(m_sxe.group(2))
            elif m_nxn:
                new_s = new_s if new_s is not None else int(m_nxn.group(1))
                new_e = new_e if new_e is not None else int(m_nxn.group(2))
            elif m_ep:
                new_s = new_s if new_s is not None else 1
                new_e = new_e if new_e is not None else int(m_ep.group(1))
            elif meta_eng._is_strong_anime_signal(raw_name) or meta_eng._is_strong_donghua_signal(raw_name):
                ext_s, ext_e = meta_eng._extract_season_episode(it.get("file_name") or "")
                if ext_e is not None:
                    new_s = new_s if new_s is not None else (ext_s or 1)
                    new_e = new_e if new_e is not None else ext_e

            cur_st = (it.get("series_title") or "").strip()
            if it["id"] in pack_ids:
                # A pack title came from the parent name, not from the file
                # name. Re-deriving it here would undo the grouping on every
                # start, so keep the assigned title and only fix the category.
                clean_st = cur_st
            else:
                clean_st = derive_series_title(cur_st or it.get("title") or it.get("file_name") or "")

            new_cat = it.get("content_category")
            if (
                not _is_protected_adult_pack_item(it, pack_ids)
                and (new_s is not None or new_e is not None)
                and new_cat in ("general_movie", "uncategorized")
            ):
                if meta_eng._is_strong_donghua_signal(raw_name):
                    new_cat = "donghua"
                elif meta_eng._is_strong_anime_signal(raw_name):
                    new_cat = "anime"
                else:
                    new_cat = "tv_show"

            if (
                new_s != it.get("season_num")
                or new_e != it.get("episode_num")
                or clean_st != cur_st
                or new_cat != it.get("content_category")
            ):
                conn.execute(
                    """
                    UPDATE media_items
                    SET season_num = ?, episode_num = ?, series_title = ?, content_category = ?
                    WHERE id = ?
                    """,
                    (new_s, new_e, clean_st, new_cat, it["id"]),
                )
                it["season_num"] = new_s
                it["episode_num"] = new_e
                it["series_title"] = clean_st
                it["content_category"] = new_cat
                updated_rows += 1

        # Langkah B: Kumpulkan master canonical series berdasarkan tmdb_id, anilist_id, dan judul terpendek yang bersih
        by_ext_id: Dict[str, Dict[str, Any]] = {}
        canonical_titles: List[Dict[str, Any]] = []

        for it in items:
            if it.get("content_category") not in ("tv_show", "anime", "donghua"):
                continue
            ext_key = None
            if it.get("tmdb_id"):
                ext_key = f"tmdb:{it['tmdb_id']}"
            elif it.get("anilist_id"):
                ext_key = f"anilist:{it['anilist_id']}"

            if ext_key:
                cur_master = by_ext_id.get(ext_key)
                if not cur_master or (it.get("local_poster_path") and not cur_master.get("local_poster_path")):
                    by_ext_id[ext_key] = it

            st = (it.get("series_title") or "").strip()
            if st and len(st) >= 3:
                canonical_titles.append(it)

        canonical_titles.sort(
            key=lambda x: (
                0 if (x.get("tmdb_id") or x.get("anilist_id")) else 1,
                0 if x.get("local_poster_path") else 1,
                len((x.get("series_title") or "").strip()),
            )
        )

        # Langkah C: Satukan semua episode yang cocok ke master serialnya
        for it in items:
            if it.get("content_category") not in ("tv_show", "anime", "donghua", "general_movie", "uncategorized"):
                continue

            master = None
            if it.get("tmdb_id") and f"tmdb:{it['tmdb_id']}" in by_ext_id:
                master = by_ext_id[f"tmdb:{it['tmdb_id']}"]
            elif it.get("anilist_id") and f"anilist:{it['anilist_id']}" in by_ext_id:
                master = by_ext_id[f"anilist:{it['anilist_id']}"]
            else:
                st_low = (it.get("series_title") or "").strip().lower()
                for cand in canonical_titles:
                    c_low = (cand.get("series_title") or "").strip().lower()
                    if not c_low:
                        continue
                    if st_low == c_low:
                        master = cand
                        break
                    if st_low.startswith(c_low + " ") or st_low.startswith(c_low + "-"):
                        master = cand
                        break

            if (
                master
                and _is_protected_adult_pack_item(it, pack_ids)
                and master["content_category"] != it.get("content_category")
            ):
                # Do not let a same-titled TV master pull an adult site-rip
                # pack out of its category during consolidation.
                master = None

            if master:
                target_st = master["series_title"]
                target_cat = master["content_category"]
                target_tmdb = it.get("tmdb_id") or master.get("tmdb_id")
                target_ani = it.get("anilist_id") or master.get("anilist_id")
                target_poster = it.get("local_poster_path") or master.get("local_poster_path")
                target_poster_url = it.get("poster_url") or master.get("poster_url")

                if (
                    it.get("series_title") != target_st
                    or it.get("content_category") != target_cat
                    or it.get("tmdb_id") != target_tmdb
                    or it.get("anilist_id") != target_ani
                    or (not it.get("local_poster_path") and target_poster)
                ):
                    conn.execute(
                        """
                        UPDATE media_items
                        SET series_title = ?,
                            content_category = ?,
                            tmdb_id = ?,
                            anilist_id = ?,
                            local_poster_path = COALESCE(local_poster_path, ?),
                            poster_url = COALESCE(poster_url, ?)
                        WHERE id = ?
                        """,
                        (target_st, target_cat, target_tmdb, target_ani, target_poster, target_poster_url, it["id"]),
                    )
                    updated_rows += 1

        if own_conn:
            conn.commit()
    finally:
        if own_conn:
            conn.close()
    return updated_rows


def _classification_migration_already_applied() -> bool:
    """Return True for a new/empty DB or when the Phase 2 migration is recorded."""
    if not os.path.isfile(DB_PATH):
        return True
    probe = sqlite3.connect(DB_PATH, timeout=30)
    try:
        media_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'media_items'"
        ).fetchone()
        if not media_table:
            return True
        migrations_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
        ).fetchone()
        if not migrations_table:
            return False
        return probe.execute(
            "SELECT 1 FROM schema_migrations WHERE migration_id = ?",
            (CLASSIFICATION_MIGRATION_ID,),
        ).fetchone() is not None
    finally:
        probe.close()


def _poster_migration_already_applied() -> bool:
    """Return True when the Phase 4 poster reliability migration is recorded."""
    if not os.path.isfile(DB_PATH):
        return True
    probe = sqlite3.connect(DB_PATH, timeout=30)
    try:
        media_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'media_items'"
        ).fetchone()
        if not media_table:
            return True
        migrations_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
        ).fetchone()
        if not migrations_table:
            return False
        return probe.execute(
            "SELECT 1 FROM schema_migrations WHERE migration_id = ?",
            (POSTER_MIGRATION_ID,),
        ).fetchone() is not None
    finally:
        probe.close()


def _title_override_migration_already_applied() -> bool:
    """Return True when the manual-title override migration is recorded."""
    if not os.path.isfile(DB_PATH):
        return True
    probe = sqlite3.connect(DB_PATH, timeout=30)
    try:
        media_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'media_items'"
        ).fetchone()
        if not media_table:
            return True
        migrations_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
        ).fetchone()
        if not migrations_table:
            return False
        return probe.execute(
            "SELECT 1 FROM schema_migrations WHERE migration_id = ?",
            (TITLE_OVERRIDE_MIGRATION_ID,),
        ).fetchone() is not None
    finally:
        probe.close()


def _torbox_hint_metadata_migration_already_applied() -> bool:
    """Return True when the TorBox import-hint metadata column is recorded."""
    if not os.path.isfile(DB_PATH):
        return True
    probe = sqlite3.connect(DB_PATH, timeout=30)
    try:
        hint_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'torbox_import_hints'"
        ).fetchone()
        if not hint_table:
            return False
        migrations_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
        ).fetchone()
        if not migrations_table:
            return False
        return probe.execute(
            "SELECT 1 FROM schema_migrations WHERE migration_id = ?",
            (TORBOX_HINT_MIGRATION_ID,),
        ).fetchone() is not None
    finally:
        probe.close()


def _rich_detail_migration_already_applied() -> bool:
    """Return True when the rich-detail (cast/age/trailer) columns are recorded."""
    if not os.path.isfile(DB_PATH):
        return True
    probe = sqlite3.connect(DB_PATH, timeout=30)
    try:
        media_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'media_items'"
        ).fetchone()
        if not media_table:
            return True
        migrations_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
        ).fetchone()
        if not migrations_table:
            return False
        return probe.execute(
            "SELECT 1 FROM schema_migrations WHERE migration_id = ?",
            (RICH_DETAIL_MIGRATION_ID,),
        ).fetchone() is not None
    finally:
        probe.close()


def _curated_films_migration_already_applied() -> bool:
    """Return True when the curated-films feed table migration is recorded.

    A fresh database (no curated_films table yet) counts as applied so a new
    install does not force a backup; only an existing database that has the
    table without the migration row (or vice versa) triggers the backup guard.
    """
    if not os.path.isfile(DB_PATH):
        return True
    probe = sqlite3.connect(DB_PATH, timeout=30)
    try:
        curated_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'curated_films'"
        ).fetchone()
        migrations_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
        ).fetchone()
        if not curated_table and not migrations_table:
            return True
        if not migrations_table:
            return False
        recorded = probe.execute(
            "SELECT 1 FROM schema_migrations WHERE migration_id = ?",
            (CURATED_FILMS_MIGRATION_ID,),
        ).fetchone() is not None
        if recorded:
            return True
        # A database that already ran older migrations but never the curated one
        # still needs a pre-migration backup, same as every earlier migration.
        return False
    finally:
        probe.close()


def _ds_catalog_migration_already_applied() -> bool:
    """Return True when the DrunkenSlug Finder catalogue migration is recorded."""
    if not os.path.isfile(DB_PATH):
        return True
    probe = sqlite3.connect(DB_PATH, timeout=30)
    try:
        catalog_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ds_catalog_items'"
        ).fetchone()
        migrations_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
        ).fetchone()
        if not catalog_table and not migrations_table:
            return True
        if not migrations_table:
            return False
        return probe.execute(
            "SELECT 1 FROM schema_migrations WHERE migration_id = ?",
            (DS_CATALOG_MIGRATION_ID,),
        ).fetchone() is not None
    finally:
        probe.close()


def _ds_browse_migration_already_applied() -> bool:
    """Return True when the DrunkenSlug Browse release table is recorded."""
    if not os.path.isfile(DB_PATH):
        return True
    probe = sqlite3.connect(DB_PATH, timeout=30)
    try:
        browse_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ds_browse_items'"
        ).fetchone()
        migrations_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
        ).fetchone()
        if not browse_table and not migrations_table:
            return True
        if not migrations_table:
            return False
        return probe.execute(
            "SELECT 1 FROM schema_migrations WHERE migration_id = ?",
            (DS_BROWSE_MIGRATION_ID,),
        ).fetchone() is not None
    finally:
        probe.close()


def _selected_catalog_migration_already_applied() -> bool:
    """Return True when the Selected Adults Media keyword catalogue is recorded."""
    if not os.path.isfile(DB_PATH):
        return True
    probe = sqlite3.connect(DB_PATH, timeout=30)
    try:
        catalog_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ds_selected_items'"
        ).fetchone()
        migrations_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
        ).fetchone()
        if not catalog_table and not migrations_table:
            return True
        if not migrations_table:
            return False
        return probe.execute(
            "SELECT 1 FROM schema_migrations WHERE migration_id = ?",
            (SELECTED_CATALOG_MIGRATION_ID,),
        ).fetchone() is not None
    finally:
        probe.close()


def _series_meta_migration_already_applied() -> bool:
    """Return True when the series_meta table migration is recorded."""
    if not os.path.isfile(DB_PATH):
        return True
    probe = sqlite3.connect(DB_PATH, timeout=30)
    try:
        meta_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'series_meta'"
        ).fetchone()
        migrations_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
        ).fetchone()
        if not meta_table and not migrations_table:
            return True
        if not migrations_table:
            return False
        return probe.execute(
            "SELECT 1 FROM schema_migrations WHERE migration_id = ?",
            (SERIES_META_MIGRATION_ID,),
        ).fetchone() is not None
    finally:
        probe.close()


def _local_first_catalog_migration_already_applied() -> bool:
    """Return True when the schema-only local catalog migration is recorded."""
    if not os.path.isfile(DB_PATH):
        return True
    probe = sqlite3.connect(DB_PATH, timeout=30)
    try:
        media_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='media_items'"
        ).fetchone()
        migration_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        if not media_table and not migration_table:
            return True
        if not migration_table:
            return False
        return probe.execute(
            "SELECT 1 FROM schema_migrations WHERE migration_id = ?",
            (LOCAL_FIRST_CATALOG_MIGRATION_ID,),
        ).fetchone() is not None
    finally:
        probe.close()


def _local_first_catalog_phase5_migration_already_applied() -> bool:
    """Return True when the additive Phase 5 catalog metadata/assets DDL is recorded."""
    if not os.path.isfile(DB_PATH):
        return True
    probe = sqlite3.connect(DB_PATH, timeout=30)
    try:
        catalog_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='catalog_items'"
        ).fetchone()
        migration_table = probe.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        if not catalog_table and not migration_table:
            return True
        if not migration_table:
            return False
        return probe.execute(
            "SELECT 1 FROM schema_migrations WHERE migration_id = ?",
            (LOCAL_FIRST_CATALOG_PHASE5_MIGRATION_ID,),
        ).fetchone() is not None
    finally:
        probe.close()


def _cloud_relative_path_migration_already_applied() -> bool:
    if not os.path.isfile(DB_PATH):
        return True
    probe = sqlite3.connect(DB_PATH)
    try:
        table = probe.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='media_items'").fetchone()
        if not table:
            return True
        return any(row[1] == "cloud_relative_path" for row in probe.execute("PRAGMA table_info(media_items)"))
    finally:
        probe.close()


def init_db() -> None:
    os.makedirs(DB_DIR, exist_ok=True)
    os.makedirs(BACKUP_DIR, exist_ok=True)
    os.makedirs(CACHE_DIR, exist_ok=True)
    os.makedirs(PLAYLIST_DIR, exist_ok=True)
    os.makedirs(STATIC_DIR, exist_ok=True)

    # Integrity check + rolling weekly backup before any schema mutation.
    ensure_startup_safety()

    # Back up an existing v1.1 database before the first schema mutation.
    if not (
        _classification_migration_already_applied()
        and _poster_migration_already_applied()
        and _title_override_migration_already_applied()
        and _torbox_hint_metadata_migration_already_applied()
        and _rich_detail_migration_already_applied()
        and _curated_films_migration_already_applied()
        and _ds_catalog_migration_already_applied()
        and _ds_browse_migration_already_applied()
        and _selected_catalog_migration_already_applied()
        and _cloud_relative_path_migration_already_applied()
        and _series_meta_migration_already_applied()
        and _local_first_catalog_migration_already_applied()
        and _local_first_catalog_phase5_migration_already_applied()
    ):
        backup_result = create_db_backup()
        if not backup_result or not backup_result.get("backup_file"):
            raise RuntimeError("Schema migration aborted: pre-migration database backup failed.")

    with get_connection() as conn:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS media_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                unique_key TEXT UNIQUE NOT NULL,
                source_type TEXT NOT NULL DEFAULT 'cloud',
                torbox_kind TEXT,
                torbox_item_id TEXT,
                torbox_file_id TEXT,
                parent_name TEXT,
                cloud_relative_path TEXT,
                file_name TEXT NOT NULL,
                file_path TEXT,
                stream_url TEXT,
                file_size INTEGER DEFAULT 0,
                code_id TEXT,
                title TEXT NOT NULL,
                series_title TEXT,
                original_title TEXT,
                year INTEGER,
                release_date TEXT,
                runtime INTEGER DEFAULT 0,
                studio TEXT,
                director TEXT,
                plot TEXT,
                content_category TEXT NOT NULL DEFAULT 'uncategorized',
                season_num INTEGER,
                episode_num INTEGER,
                tmdb_id INTEGER,
                anilist_id INTEGER,
                is_adult INTEGER DEFAULT 0,
                has_metadata INTEGER DEFAULT 0,
                metadata_source TEXT DEFAULT 'none',
                poster_url TEXT,
                local_poster_path TEXT,
                samples_json TEXT DEFAULT '[]',
                actresses_json TEXT DEFAULT '[]',
                genres_json TEXT DEFAULT '[]',
                cast_json TEXT DEFAULT '[]',
                age_rating TEXT,
                trailer_key TEXT,
                trailer_name TEXT,
                rating REAL DEFAULT 0.0,
                rating_star INTEGER DEFAULT 0,
                is_watched INTEGER DEFAULT 0,
                has_subtitle INTEGER DEFAULT 0,
                subtitle_path TEXT,
                subtitle_lang TEXT,
                subtitle_source TEXT DEFAULT 'none',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS series_season_cache (
                series_key TEXT PRIMARY KEY,
                category TEXT NOT NULL,
                external_id TEXT,
                seasons_json TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS series_meta (
                category TEXT NOT NULL,
                series_key TEXT NOT NULL,
                display_title TEXT,
                aliases_json TEXT NOT NULL DEFAULT '[]',
                year INTEGER,
                poster_url TEXT,
                plot TEXT,
                genres_json TEXT NOT NULL DEFAULT '[]',
                cast_json TEXT NOT NULL DEFAULT '[]',
                studio TEXT,
                tmdb_id INTEGER,
                anilist_id INTEGER,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (category, series_key)
            );

            CREATE TABLE IF NOT EXISTS playlists (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                file_name TEXT NOT NULL,
                file_path TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS playlist_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                playlist_id INTEGER NOT NULL,
                media_id INTEGER NOT NULL,
                sort_order INTEGER DEFAULT 0,
                added_at TEXT NOT NULL,
                UNIQUE(playlist_id, media_id),
                FOREIGN KEY (playlist_id) REFERENCES playlists(id) ON DELETE CASCADE,
                FOREIGN KEY (media_id) REFERENCES media_items(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS library_search_history (
                keyword_key TEXT PRIMARY KEY,
                keyword TEXT NOT NULL,
                search_count INTEGER NOT NULL DEFAULT 1,
                first_searched_at TEXT NOT NULL,
                last_searched_at TEXT NOT NULL,
                last_source TEXT NOT NULL DEFAULT 'library'
            );

            CREATE TABLE IF NOT EXISTS media_process_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                media_id INTEGER NOT NULL,
                stage TEXT NOT NULL,
                status TEXT NOT NULL,
                message TEXT NOT NULL DEFAULT '',
                source TEXT,
                language TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (media_id) REFERENCES media_items(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_media_process_events_media
                ON media_process_events(media_id, created_at, id);

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS torbox_import_hints (
                torbox_kind TEXT NOT NULL,
                torbox_item_id TEXT NOT NULL,
                content_category TEXT NOT NULL DEFAULT 'uncategorized',
                poster_url TEXT,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (torbox_kind, torbox_item_id)
            );

            CREATE TABLE IF NOT EXISTS pack_settings (
                pack_key TEXT PRIMARY KEY,
                numbering_mode TEXT NOT NULL DEFAULT 'auto',
                series_title TEXT,
                episode_start INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS pack_audit (
                pack_key TEXT PRIMARY KEY,
                torbox_kind TEXT,
                torbox_item_id TEXT,
                parent_name TEXT,
                series_title TEXT,
                video_files INTEGER NOT NULL DEFAULT 0,
                decision TEXT NOT NULL DEFAULT 'skipped',
                reason TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sync_checkpoints (
                kind TEXT PRIMARY KEY,
                offset INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sync_pending_entries (
                unique_key TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sync_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                status TEXT NOT NULL DEFAULT 'running',
                discovered INTEGER NOT NULL DEFAULT 0,
                torrent_files INTEGER NOT NULL DEFAULT 0,
                usenet_files INTEGER NOT NULL DEFAULT 0,
                webdl_files INTEGER NOT NULL DEFAULT 0,
                skipped INTEGER NOT NULL DEFAULT 0,
                archived INTEGER NOT NULL DEFAULT 0,
                resumed INTEGER NOT NULL DEFAULT 0,
                incremental INTEGER NOT NULL DEFAULT 0,
                errors_json TEXT NOT NULL DEFAULT '[]',
                summary TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS promo_ad_candidates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                unique_key TEXT UNIQUE NOT NULL,
                source_type TEXT NOT NULL,
                torbox_kind TEXT,
                torbox_item_id TEXT,
                torbox_file_id TEXT,
                parent_name TEXT,
                file_name TEXT NOT NULL,
                file_path TEXT,
                file_size INTEGER NOT NULL DEFAULT 0,
                reason TEXT NOT NULL DEFAULT '',
                dismissed INTEGER NOT NULL DEFAULT 0,
                detected_at TEXT NOT NULL,
                last_seen_at TEXT
            );

            CREATE TABLE IF NOT EXISTS roxxy_library_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_key TEXT NOT NULL UNIQUE,
                download_job_id TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL DEFAULT 'queued',
                priority INTEGER NOT NULL DEFAULT 100,
                file_path TEXT NOT NULL,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                stream_json TEXT NOT NULL DEFAULT '{}',
                file_size INTEGER NOT NULL DEFAULT 0,
                validation_json TEXT NOT NULL DEFAULT '{}',
                attempts INTEGER NOT NULL DEFAULT 0,
                error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT
            );

            CREATE TABLE IF NOT EXISTS media_tombstones (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                identity_key TEXT NOT NULL UNIQUE,
                title TEXT,
                file_name TEXT,
                code_id TEXT,
                series_title TEXT,
                season_num INTEGER,
                episode_num INTEGER,
                year INTEGER,
                tmdb_id INTEGER,
                anilist_id INTEGER,
                content_category TEXT,
                torbox_kind TEXT,
                torbox_item_id TEXT,
                unique_key TEXT,
                delete_reason TEXT,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                deleted_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS media_deletion_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                media_id INTEGER,
                title TEXT,
                file_name TEXT,
                source_type TEXT,
                torbox_kind TEXT,
                playlist_id INTEGER,
                action TEXT NOT NULL DEFAULT 'physical_delete',
                status TEXT NOT NULL DEFAULT 'failed',
                requested_local INTEGER NOT NULL DEFAULT 0,
                requested_remote INTEGER NOT NULL DEFAULT 0,
                local_deleted INTEGER NOT NULL DEFAULT 0,
                remote_deleted INTEGER NOT NULL DEFAULT 0,
                tombstoned INTEGER NOT NULL DEFAULT 0,
                tombstone_failed INTEGER NOT NULL DEFAULT 0,
                error TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS classification_learned_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                rule_type TEXT NOT NULL,
                pattern TEXT NOT NULL,
                category TEXT NOT NULL,
                hit_count INTEGER NOT NULL DEFAULT 1,
                source_title TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(rule_type, pattern)
            );

            CREATE INDEX IF NOT EXISTS idx_media_category ON media_items(content_category);
            CREATE INDEX IF NOT EXISTS idx_media_has_meta ON media_items(has_metadata);
            CREATE INDEX IF NOT EXISTS idx_media_has_sub ON media_items(has_subtitle);
            CREATE INDEX IF NOT EXISTS idx_tombstones_deleted_at ON media_tombstones(deleted_at);
            CREATE INDEX IF NOT EXISTS idx_tombstones_category ON media_tombstones(content_category);
            CREATE INDEX IF NOT EXISTS idx_deletion_events_created ON media_deletion_events(created_at);
            CREATE INDEX IF NOT EXISTS idx_deletion_events_status ON media_deletion_events(status);
            """
        )
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(media_items)").fetchall()]
        if "parent_name" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN parent_name TEXT;")
        if "cloud_relative_path" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN cloud_relative_path TEXT;")
        if "series_title" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN series_title TEXT;")
        if "tmdb_id" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN tmdb_id INTEGER;")
        if "anilist_id" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN anilist_id INTEGER;")
        if "watch_position_sec" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN watch_position_sec INTEGER DEFAULT 0;")
        if "watch_duration_sec" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN watch_duration_sec INTEGER DEFAULT 0;")
        if "last_watched_at" not in cols:
            conn.execute("ALTER TABLE media_items ADD COLUMN last_watched_at TEXT;")

        tombstone_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(media_tombstones)").fetchall()
        }
        if "metadata_json" not in tombstone_cols:
            conn.execute(
                "ALTER TABLE media_tombstones ADD COLUMN metadata_json TEXT NOT NULL DEFAULT '{}'"
            )

        deletion_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(media_deletion_events)").fetchall()
        }
        if "tombstone_failed" not in deletion_cols:
            conn.execute(
                "ALTER TABLE media_deletion_events ADD COLUMN tombstone_failed INTEGER NOT NULL DEFAULT 0"
            )

        # Additive, idempotent migration. Existing content_category values are not rewritten.
        migrate_classification_schema(conn)
        migrate_poster_schema(conn)
        migrate_manual_title_override_schema(conn)
        migrate_dual_subtitle_schema(conn)
        conn.execute("""CREATE TABLE IF NOT EXISTS media_builtin_inspection (
            media_id INTEGER PRIMARY KEY REFERENCES media_items(id) ON DELETE CASCADE,
            inspected_at TEXT NOT NULL, result_json TEXT NOT NULL
        )""")
        migrate_torbox_import_hint_schema(conn)
        migrate_rich_detail_schema(conn)
        migrate_curated_films_schema(conn)
        migrate_ds_catalog_schema(conn)
        migrate_ds_browse_schema(conn)
        migrate_selected_catalog_schema(conn)
        migrate_ds_browse_schema(conn)
        migrate_series_meta_schema(conn)
        migrate_series_meta_identity_keys(conn)
        migrate_local_first_catalog_schema(conn)
        migrate_local_first_catalog_phase5_schema(conn)
        migrate_promo_ad_schema(conn)

        conn.execute("CREATE INDEX IF NOT EXISTS idx_media_series_title ON media_items(series_title);")

        # Konsolidasi & perbaiki seluruh grouping serial yang sudah ada di DB
        consolidate_series_groups(conn)
        conn.commit()


def migrate_promo_ad_schema(conn: Optional[sqlite3.Connection] = None) -> None:
    """Add last_seen_at and lookup indexes to promo_ad_candidates once."""
    own_conn = conn is None
    if own_conn:
        conn = get_connection()
    try:
        cols = {
            r["name"]
            for r in conn.execute("PRAGMA table_info(promo_ad_candidates)").fetchall()
        }
        if cols and "last_seen_at" not in cols:
            conn.execute("ALTER TABLE promo_ad_candidates ADD COLUMN last_seen_at TEXT")
            conn.execute(
                "UPDATE promo_ad_candidates SET last_seen_at = detected_at "
                "WHERE last_seen_at IS NULL"
            )
        if cols:
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_promo_ads_dismissed_seen "
                "ON promo_ad_candidates(dismissed, last_seen_at)"
            )
            conn.execute(
                "INSERT OR IGNORE INTO schema_migrations(migration_id, applied_at) VALUES(?, ?)",
                (
                    "tbh_v1_3d5_promo_last_seen",
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            conn.commit()
    finally:
        if own_conn:
            conn.close()


def migrate_classification_schema(conn: Optional[sqlite3.Connection] = None) -> None:
    """Apply the additive Phase 2 classification schema exactly once and safely.

    Existing category values and media rows are deliberately left untouched.
    A savepoint keeps the migration atomic and also permits use inside init_db().
    """
    own_conn = conn is None
    if own_conn:
        conn = get_connection()

    savepoint = "tbh_classification_schema_migration"
    try:
        conn.execute(f"SAVEPOINT {savepoint}")
        table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'media_items'"
        ).fetchone()
        if not table:
            raise RuntimeError("Cannot migrate classification schema: media_items table is missing.")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                migration_id TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL
            )
            """
        )

        columns = {r["name"] for r in conn.execute("PRAGMA table_info(media_items)").fetchall()}
        additions = [
            ("normalized_title", "TEXT"),
            ("classification_status", "TEXT NOT NULL DEFAULT 'pending'"),
            ("classification_method", "TEXT"),
            ("category_confidence", "REAL"),
            ("classification_signals_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("classification_locked", "INTEGER NOT NULL DEFAULT 0"),
            ("classification_updated_at", "TEXT"),
            ("classifier_version", "TEXT"),
        ]
        for name, declaration in additions:
            if name not in columns:
                conn.execute(f"ALTER TABLE media_items ADD COLUMN {name} {declaration}")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS media_classification_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                media_id INTEGER NOT NULL,
                previous_category TEXT,
                new_category TEXT,
                previous_normalized_title TEXT,
                new_normalized_title TEXT,
                previous_status TEXT,
                new_status TEXT,
                previous_locked INTEGER,
                new_locked INTEGER,
                classification_method TEXT,
                category_confidence REAL,
                signals_json TEXT NOT NULL DEFAULT '[]',
                changed_by TEXT NOT NULL DEFAULT 'system',
                note TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (media_id) REFERENCES media_items(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_classification_status "
            "ON media_items(classification_status, classification_locked)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_classifier_version "
            "ON media_items(classifier_version, content_category)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_classification_history_media "
            "ON media_classification_history(media_id, id DESC)"
        )
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (migration_id, applied_at) VALUES (?, ?)",
            (CLASSIFICATION_MIGRATION_ID, datetime.now().isoformat(timespec="seconds")),
        )
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (migration_id, applied_at) VALUES (?, ?)",
            (CLASSIFIER_VERSION_MIGRATION_ID, datetime.now().isoformat(timespec="seconds")),
        )
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        if own_conn:
            conn.commit()
    except Exception:
        try:
            conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        except Exception:
            pass
        if own_conn:
            conn.rollback()
        raise
    finally:
        if own_conn:
            conn.close()



def migrate_poster_schema(conn: Optional[sqlite3.Connection] = None) -> None:
    """Add poster diagnostics fields without rewriting existing metadata or image files."""
    own_conn = conn is None
    if own_conn:
        conn = get_connection()
    savepoint = "tbh_poster_reliability_migration"
    try:
        conn.execute(f"SAVEPOINT {savepoint}")
        table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'media_items'"
        ).fetchone()
        if not table:
            raise RuntimeError("Cannot migrate poster schema: media_items table is missing.")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS schema_migrations (
                migration_id TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL
            )"""
        )
        columns = {r["name"] for r in conn.execute("PRAGMA table_info(media_items)").fetchall()}
        additions = [
            ("poster_status", "TEXT NOT NULL DEFAULT 'not_checked'"),
            ("poster_checked_at", "TEXT"),
            ("poster_error", "TEXT"),
            ("poster_source", "TEXT"),
            ("poster_is_manual", "INTEGER NOT NULL DEFAULT 0"),
        ]
        for name, declaration in additions:
            if name not in columns:
                conn.execute(f"ALTER TABLE media_items ADD COLUMN {name} {declaration}")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_media_poster_status ON media_items(poster_status, poster_is_manual)"
        )
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (migration_id, applied_at) VALUES (?, ?)",
            (POSTER_MIGRATION_ID, datetime.now().isoformat(timespec="seconds")),
        )
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        if own_conn:
            conn.commit()
    except Exception:
        try:
            conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        except Exception:
            pass
        if own_conn:
            conn.rollback()
        raise
    finally:
        if own_conn:
            conn.close()


def migrate_manual_title_override_schema(conn: Optional[sqlite3.Connection] = None) -> None:
    """Add a durable lock for user-edited media titles and repair prior manual edits.

    Existing rows are only backfilled when metadata_source='manual', which is the
    marker written by the existing Save Changes workflow. Other rows are untouched.
    """
    own_conn = conn is None
    if own_conn:
        conn = get_connection()
    savepoint = "tbh_manual_title_override_migration"
    try:
        conn.execute(f"SAVEPOINT {savepoint}")
        table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'media_items'"
        ).fetchone()
        if not table:
            raise RuntimeError("Cannot migrate manual title override: media_items table is missing.")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS schema_migrations (
                migration_id TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL
            )"""
        )
        already_applied = conn.execute(
            "SELECT 1 FROM schema_migrations WHERE migration_id = ?",
            (TITLE_OVERRIDE_MIGRATION_ID,),
        ).fetchone()
        if already_applied:
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            if own_conn:
                conn.commit()
            return
        columns = {r["name"] for r in conn.execute("PRAGMA table_info(media_items)").fetchall()}
        if "normalized_title" not in columns:
            conn.execute("ALTER TABLE media_items ADD COLUMN normalized_title TEXT")
        if "title_is_manual" not in columns:
            conn.execute("ALTER TABLE media_items ADD COLUMN title_is_manual INTEGER NOT NULL DEFAULT 0")

        # Repair the exact legacy failure mode: Save Changes wrote title/series_title
        # and metadata_source='manual', but left normalized_title stale.
        conn.execute(
            """UPDATE media_items
               SET normalized_title = CASE
                   WHEN content_category IN ('tv_show', 'anime', 'donghua')
                       THEN COALESCE(NULLIF(TRIM(series_title), ''), title)
                   ELSE title
               END,
               title_is_manual = 1
               WHERE metadata_source = 'manual'
                 AND title IS NOT NULL AND TRIM(title) <> ''"""
        )
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (migration_id, applied_at) VALUES (?, ?)",
            (TITLE_OVERRIDE_MIGRATION_ID, datetime.now().isoformat(timespec="seconds")),
        )
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        if own_conn:
            conn.commit()
    except Exception:
        try:
            conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        except Exception:
            pass
        if own_conn:
            conn.rollback()
        raise
    finally:
        if own_conn:
            conn.close()


def update_media_poster_state(
    media_id: int,
    *,
    poster_url: Optional[str] = None,
    local_poster_path: Optional[str] = None,
    status: str = "not_checked",
    error: Optional[str] = None,
    source: Optional[str] = None,
    is_manual: Optional[bool] = None,
    allow_manual_overwrite: bool = False,
    replace_url: bool = False,
    only_if_missing: bool = False,
    replace_unusable: bool = False,
    conn: Optional[sqlite3.Connection] = None,
) -> bool:
    """Persist poster-only state. Manual selections are protected from automated updates.

    When ``only_if_missing`` is set, an existing manual poster or valid local
    cover is preserved. ``replace_unusable`` additionally lets automatic
    enrichment replace a stale/broken auto poster URL or missing local file
    when the incoming result carries a valid local cover image. A stale browser
    ``load_error`` is cleared only when a confirmed incoming cover arrives and
    the valid cached file is newer than that error.
    """
    status = str(status or "not_checked").strip().lower()
    if status not in VALID_POSTER_STATUSES:
        raise ValueError(f"Invalid poster status: {status}")
    now = datetime.now().isoformat(timespec="seconds")
    own_conn = conn is None
    active_conn = get_connection() if own_conn else conn
    try:
        if only_if_missing and own_conn:
            active_conn.execute("BEGIN IMMEDIATE")
        row = active_conn.execute(
            "SELECT poster_is_manual, local_poster_path, poster_url, poster_status, "
            "poster_checked_at, poster_source FROM media_items WHERE id = ?", (media_id,)
        ).fetchone()
        if not row:
            return False
        currently_manual = bool(row["poster_is_manual"])
        if only_if_missing:
            cached_valid = _is_valid_poster_file(row["local_poster_path"])
            existing_usable = currently_manual or cached_valid
            incoming_usable = (
                status in ("found", "manual")
                and _is_valid_poster_file(local_poster_path)
            )
            replace_broken = bool(
                replace_unusable
                and not existing_usable
                and incoming_usable
            )
            has_existing_choice = bool(
                row["local_poster_path"] or row["poster_url"] or currently_manual
            )
            if has_existing_choice and not replace_broken:
                # Consolidation may have just shared a cached cover before this
                # guarded write. Reflect only a valid local image, without changing
                # the chosen path, URL, or manual choice. A prior browser load error
                # is kept unless a confirmed incoming cover supersedes it with a
                # cached file written after that error was recorded.
                if not currently_manual and cached_valid:
                    if row["poster_status"] in ("not_checked", "missing"):
                        active_conn.execute("UPDATE media_items SET poster_status='found', poster_error=NULL, "
                                     "poster_source=COALESCE(poster_source,'existing_cache') WHERE id=?", (media_id,))
                    elif (
                        row["poster_status"] == "load_error"
                        and incoming_usable
                        and (
                            _poster_cache_newer_than_checked_at(
                                row["local_poster_path"], row["poster_checked_at"]
                            )
                            or _poster_cache_newer_than_checked_at(
                                local_poster_path, row["poster_checked_at"]
                            )
                        )
                    ):
                        healed_source = (
                            (source or "").strip()
                            or row["poster_source"]
                            or "existing_cache"
                        )
                        active_conn.execute(
                            "UPDATE media_items SET poster_status='found', poster_error=NULL, "
                            "poster_checked_at=?, poster_source=? WHERE id=?",
                            (now, healed_source, media_id),
                        )
                if own_conn:
                    active_conn.commit()
                return False
        if currently_manual and not allow_manual_overwrite and is_manual is not True:
            # A client-side load error may be recorded without changing the chosen image/source.
            if status == "load_error":
                active_conn.execute(
                    "UPDATE media_items SET poster_status = ?, poster_error = ?, poster_checked_at = ? WHERE id = ?",
                    (status, error, now, media_id),
                )
                if own_conn:
                    active_conn.commit()
            return True
        active_conn.execute(
            """UPDATE media_items SET
                poster_url = CASE WHEN ? = 1 THEN ? ELSE COALESCE(?, poster_url) END,
                local_poster_path = COALESCE(?, local_poster_path),
                poster_status = ?, poster_checked_at = ?, poster_error = ?, poster_source = ?,
                poster_is_manual = COALESCE(?, poster_is_manual),
                updated_at = ?
               WHERE id = ?""",
            (
                1 if replace_url else 0,
                poster_url,
                poster_url,
                local_poster_path,
                status,
                now,
                error,
                source,
                (1 if is_manual else 0) if is_manual is not None else None,
                now,
                media_id,
            ),
        )
        poster_event_status = "completed" if status in ("found", "manual") else "failed" if status in ("missing", "invalid_url", "invalid_image", "unreachable", "load_error", "unavailable") else "processing"
        record_media_process_event(
            media_id, "cover", poster_event_status,
            error or (f"Cover {status.replace('_', ' ')}."),
            source=source or "",
            conn=active_conn,
        )
        if own_conn:
            active_conn.commit()
    finally:
        if own_conn:
            active_conn.close()
    return True


def clear_manual_poster_selection(media_id: int) -> bool:
    """Release a manual poster lock so future metadata enrichment may choose a poster."""
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        cur = conn.execute(
            """UPDATE media_items SET poster_url = NULL, local_poster_path = NULL,
               poster_is_manual = 0, poster_status = 'not_checked', poster_checked_at = ?,
               poster_error = NULL, poster_source = NULL, updated_at = ? WHERE id = ?""",
            (now, now, media_id),
        )
        return cur.rowcount > 0


POSTER_AUDIT_LOAD_ERROR = "Cached poster file is missing or invalid."


def reconcile_stale_poster_paths(
    dry_run: bool = True,
    *,
    batch_size: int = 200,
    should_cancel: Optional[Callable[[], Any]] = None,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> Dict[str, Any]:
    """Validate cached poster files for ``found``/``manual`` rows.

    Deterministic, local-only and provider-free. A row whose stored
    ``local_poster_path`` is missing or is not a valid cached image is moved to
    ``load_error``. Only ``poster_status``, ``poster_error`` and
    ``poster_checked_at`` change; ``poster_url``, ``local_poster_path``,
    ``poster_source``, ``poster_is_manual`` and ``updated_at`` stay untouched
    so manual selections and retry inputs are preserved. ``dry_run`` validates
    and counts stale candidates without writing. Rows already in any status
    other than ``found``/``manual`` (or with an empty path) are skipped.
    """
    summary: Dict[str, Any] = {
        "dry_run": bool(dry_run),
        "scanned": 0,
        "valid": 0,
        "stale": 0,
        "repaired": 0,
        "skipped": 0,
        "stale_found": 0,
        "stale_manual": 0,
    }
    limit = max(1, int(batch_size or 1))
    with get_connection() as conn:
        total = int(
            conn.execute(
                "SELECT COUNT(*) FROM media_items "
                "WHERE poster_status IN ('found', 'manual') "
                "AND COALESCE(local_poster_path, '') <> ''"
            ).fetchone()[0]
            or 0
        )
        last_id = 0
        while True:
            rows = conn.execute(
                "SELECT id, poster_status, local_poster_path FROM media_items "
                "WHERE poster_status IN ('found', 'manual') "
                "AND COALESCE(local_poster_path, '') <> '' AND id > ? "
                "ORDER BY id ASC LIMIT ?",
                (last_id, limit),
            ).fetchall()
            if not rows:
                break
            changed_in_batch = 0
            try:
                for row in rows:
                    if should_cancel is not None:
                        should_cancel()
                    media_id = int(row["id"])
                    last_id = media_id
                    status = str(row["poster_status"] or "")
                    path = str(row["local_poster_path"] or "")
                    summary["scanned"] += 1
                    if _is_valid_poster_file(path):
                        summary["valid"] += 1
                    else:
                        summary["stale"] += 1
                        if status == "manual":
                            summary["stale_manual"] += 1
                        elif status == "found":
                            summary["stale_found"] += 1
                        if not dry_run:
                            current = conn.execute(
                                "SELECT poster_status, local_poster_path FROM media_items WHERE id = ?",
                                (media_id,),
                            ).fetchone()
                            if (
                                current is None
                                or str(current["poster_status"] or "") != status
                                or str(current["local_poster_path"] or "") != path
                                or _is_valid_poster_file(path)
                            ):
                                summary["skipped"] += 1
                            else:
                                now = datetime.now().isoformat(timespec="seconds")
                                cur = conn.execute(
                                    "UPDATE media_items SET poster_status = 'load_error', "
                                    "poster_error = ?, poster_checked_at = ? "
                                    "WHERE id = ? AND poster_status = ? AND local_poster_path = ?",
                                    (POSTER_AUDIT_LOAD_ERROR, now, media_id, status, path),
                                )
                                if cur.rowcount > 0:
                                    summary["repaired"] += 1
                                    changed_in_batch += 1
                                else:
                                    summary["skipped"] += 1
                    if on_progress is not None:
                        on_progress(summary["scanned"], total)
            except BaseException:
                if not dry_run:
                    conn.rollback()
                raise
            if changed_in_batch:
                conn.commit()
    return summary


def _classification_json(value: Any) -> str:
    try:
        return json.dumps(value if value is not None else [], ensure_ascii=False)
    except (TypeError, ValueError):
        return "[]"


def record_media_process_event(
    media_id: int,
    stage: str,
    status: str,
    message: str = "",
    *,
    source: str = "",
    language: str = "",
    conn: Optional[sqlite3.Connection] = None,
) -> None:
    """Append a bounded, user-safe event to a media item's processing timeline."""
    safe_stage = str(stage or "").strip().lower()[:32]
    safe_status = str(status or "info").strip().lower()[:24]
    if not safe_stage or not safe_status:
        return
    lang = str(language or "").strip().lower()
    if lang not in ("en", "id"):
        lang = ""
    own_conn = conn is None
    if own_conn:
        conn = get_connection()
    try:
        try:
            conn.execute(
                """INSERT INTO media_process_events
                   (media_id,stage,status,message,source,language,created_at)
                   VALUES(?,?,?,?,?,?,?)""",
                (int(media_id), safe_stage, safe_status, str(message or "")[:500],
                 str(source or "")[:80] or None, lang or None,
                 datetime.now().isoformat(timespec="seconds")),
            )
        except sqlite3.OperationalError:
            # A pre-migration database snapshot may not have the timeline
            # table yet; logging a stage must never break the operation.
            return
        if own_conn:
            conn.commit()
    finally:
        if own_conn:
            conn.close()


def get_latest_subtitle_failure(media_id: int, language: str) -> Optional[Dict[str, Any]]:
    """Latest persisted subtitle search failure/missing event for one language.

    Used by the batch worker for retry backoff (SUB-02). Returns ``None`` when
    no such event exists or the timeline table is unavailable.
    """
    lang = str(language or "").strip().lower()
    if lang not in ("en", "id"):
        return None
    try:
        with get_connection() as conn:
            row = conn.execute(
                """SELECT stage,status,message,source,language,created_at
                   FROM media_process_events
                   WHERE media_id=? AND stage='subtitle' AND language=?
                     AND status IN ('missing','failed','deferred')
                   ORDER BY id DESC LIMIT 1""",
                (int(media_id), lang),
            ).fetchone()
        return dict(row) if row else None
    except (sqlite3.OperationalError, sqlite3.DatabaseError):
        return None


def get_media_process_history(media_id: int) -> List[Dict[str, Any]]:
    """Return persisted processing events, with current-state fallback for older items."""
    with get_connection() as conn:
        media = conn.execute("SELECT * FROM media_items WHERE id=?", (int(media_id),)).fetchone()
        if not media:
            return []
        item = dict(media)
        events = [dict(row) for row in conn.execute(
            "SELECT stage,status,message,source,language,created_at FROM media_process_events WHERE media_id=? ORDER BY created_at,id",
            (int(media_id),),
        ).fetchall()]
        classifications = [dict(row) for row in conn.execute(
            "SELECT new_category,new_status,classification_method,changed_by,note,created_at "
            "FROM media_classification_history WHERE media_id=? ORDER BY created_at,id",
            (int(media_id),),
        ).fetchall()]
        subtitles = [dict(row) for row in conn.execute(
            "SELECT language,subtitle_source,is_embedded,created_at,updated_at "
            "FROM media_subtitles WHERE media_id=? AND verified=1 ORDER BY created_at",
            (int(media_id),),
        ).fetchall()] if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='media_subtitles'").fetchone() else []

    stages = {event.get("stage") for event in events}
    created = item.get("created_at") or ""
    if "download" not in stages:
        source_type = "TorBox Cloud" if item.get("source_type") == "cloud" else "local file"
        events.append({"stage": "download", "status": "completed", "message": f"Media available from {source_type}.", "source": item.get("source_type"), "created_at": created})
    if "auto_add" not in stages:
        events.append({"stage": "auto_add", "status": "completed", "message": "Item recorded in Library.", "source": item.get("source_type"), "created_at": created})
    if not any(e.get("stage") == "metadata" for e in events):
        has_metadata = bool(item.get("has_metadata"))
        category = str(item.get("content_category") or "").strip().lower()
        if has_metadata:
            metadata_message = "Metadata available."
        elif category in SOURCE_SUPPLIED_CATEGORIES:
            metadata_message = _source_supplied_metadata_message(category)
        else:
            metadata_message = "Metadata not available yet."
        events.append({"stage": "metadata", "status": "completed" if has_metadata else "missing",
                       "message": metadata_message,
                       "source": item.get("metadata_source"), "created_at": ""})
    if not any(e.get("stage") == "cover" for e in events):
        cover_status = item.get("poster_status") or ("found" if item.get("local_poster_path") else "missing")
        events.append({"stage": "cover", "status": "completed" if cover_status in ("found", "manual") else "failed" if cover_status in ("missing", "invalid_url", "invalid_image", "unreachable", "load_error", "unavailable") else "pending",
                       "message": item.get("poster_error") or ("Cover available." if item.get("has_poster") else "Cover not available yet."),
                       "source": item.get("poster_source") or "", "created_at": item.get("poster_checked_at") or ""})
    if not classifications and not any(e.get("stage") == "classification" for e in events) and item.get("classification_status"):
        events.append({"stage": "classification", "status": item.get("classification_status"),
                       "message": f"Category: {item.get('content_category') or 'not determined'}.",
                       "source": item.get("classification_method") or "", "created_at": item.get("classification_updated_at") or ""})

    for row in classifications:
        events.append({"stage": "classification", "status": row.get("new_status") or "completed",
                       "message": row.get("note") or f"Classification category: {row.get('new_category') or 'needs review'}.",
                       "source": row.get("changed_by") or row.get("classification_method") or "", "created_at": row.get("created_at") or ""})
    for row in subtitles:
        if any(e.get("stage") == "subtitle" and e.get("language") == row.get("language") and e.get("status") == "completed" for e in events):
            continue
        events.append({"stage": "subtitle", "status": "completed",
                       "message": f"Subtitle {str(row.get('language') or '').upper()} available" + (" (embedded)." if row.get("is_embedded") else "."),
                       "source": row.get("subtitle_source") or "", "language": row.get("language"),
                       "created_at": row.get("updated_at") or row.get("created_at") or created})
    if not subtitles and not any(e.get("stage") == "subtitle" for e in events) and not item.get("has_subtitle") and item.get("content_category") not in ("indo", "indo_movie"):
        events.append({"stage": "subtitle", "status": "missing", "message": "No EN/ID subtitles recorded yet.", "source": "", "created_at": ""})
    return sorted(events, key=lambda e: (str(e.get("created_at") or ""), int(e.get("id") or 0)))


def save_classification_result(
    media_id: int,
    result: Dict[str, Any],
    *,
    changed_by: str = "classifier",
    note: Optional[str] = None,
    force: bool = False,
    apply_category: bool = True,
    apply_title: bool = True,
    conn: Optional[sqlite3.Connection] = None,
) -> Optional[Dict[str, Any]]:
    """Persist a classifier result; Needs Review never overwrites the current category.

    ``apply_category=False`` records the verdict (status, method, confidence,
    signals, version) while keeping the stored category — used when a row's
    category is authoritative (manifest lock, provider metadata) but its
    classification status was never written. ``apply_title=False`` keeps the
    stored search title, so a provider-canonical title is not replaced by a
    filename guess.

    Pass ``conn`` to reuse a caller-managed transaction (the caller commits).
    Manual classifications are only overwritten when ``force=True``.
    """
    status = str(result.get("classification_status") or "").strip().lower()
    if status not in ("classified", "needs_review"):
        raise ValueError("Classifier status must be 'classified' or 'needs_review'.")

    category = result.get("detected_category")
    if status == "classified" and category not in VALID_CATEGORIES - {"uncategorized"}:
        raise ValueError("A classified result must contain a valid detected_category.")
    if status == "needs_review":
        category = None

    normalized_title = (result.get("normalized_title") or "").strip() or None
    method = (result.get("classification_method") or "classifier").strip()
    confidence = result.get("category_confidence")
    confidence = float(confidence) if confidence is not None else None
    signals_json = _classification_json(result.get("signals", []))
    version = str(result.get("classifier_version") or "").strip() or _classifier_version()
    now = datetime.now().isoformat(timespec="seconds")

    own_conn = conn is None
    if own_conn:
        conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM media_items WHERE id = ?", (media_id,)).fetchone()
        if not row:
            return None
        old = dict(row)
        if int(old.get("classification_locked") or 0) and not force:
            raise PermissionError("This media classification is locked for manual review.")
        if old.get("classification_status") == "manually_classified" and not force:
            raise PermissionError("This media classification is manual; pass force=True to override.")

        new_category = (
            category if (category is not None and apply_category) else old["content_category"]
        )
        # A classified verdict may never be stored against an empty bucket: an
        # uncategorized stored category is provisional, not authoritative.
        if (
            status == "classified"
            and category is not None
            and not apply_category
            and str(old.get("content_category") or "uncategorized").strip() in ("", "uncategorized")
        ):
            new_category = category
        new_title = normalized_title if apply_title else old.get("normalized_title")
        new_status = status
        conn.execute(
            """UPDATE media_items SET
                normalized_title = ?,
                content_category = ?,
                is_adult = ?,
                classification_status = ?,
                classification_method = ?,
                category_confidence = ?,
                classification_signals_json = ?,
                classifier_version = ?,
                classification_updated_at = ?,
                updated_at = ?
            WHERE id = ?""",
            (new_title, new_category,
             int(new_category in ("jav", "english_adult", "indo")), new_status, method, confidence,
             signals_json, version, now, now, media_id),
        )
        changed = (
            old.get("content_category") != new_category
            or old.get("normalized_title") != new_title
            or old.get("classification_status") != new_status
            or old.get("classification_method") != method
            or old.get("category_confidence") != confidence
            or old.get("classification_signals_json", "[]") != signals_json
        )
        if changed:
            conn.execute(
                """INSERT INTO media_classification_history (
                    media_id, previous_category, new_category,
                    previous_normalized_title, new_normalized_title,
                    previous_status, new_status, previous_locked, new_locked,
                    classification_method, category_confidence, signals_json,
                    changed_by, note, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (media_id, old.get("content_category"), new_category,
                 old.get("normalized_title"), new_title,
                 old.get("classification_status"), new_status,
                 int(old.get("classification_locked") or 0),
                 int(old.get("classification_locked") or 0),
                 method, confidence, signals_json, changed_by, note, now),
            )
        if own_conn:
            conn.commit()
    finally:
        if own_conn:
            conn.close()
    return get_media_item(media_id)


def apply_manual_classification(
    media_id: int,
    *,
    category: str,
    normalized_title: str,
    note: Optional[str] = None,
    lock: bool = True,
) -> Optional[Dict[str, Any]]:
    """Apply a user-confirmed category and optionally lock it against auto-classification."""
    if category not in VALID_CATEGORIES - {"uncategorized"}:
        raise ValueError("Manual classification requires a supported content category.")
    clean_title = (normalized_title or "").strip()
    if not clean_title:
        raise ValueError("A normalized title is required for manual classification.")

    now = datetime.now().isoformat(timespec="seconds")
    signals_json = _classification_json(["manual_user_override"])
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM media_items WHERE id = ?", (media_id,)).fetchone()
        if not row:
            return None
        old = dict(row)
        conn.execute(
            """UPDATE media_items SET
                normalized_title = ?, content_category = ?, is_adult = ?,
                classification_status = 'manually_classified',
                classification_method = 'manual', category_confidence = 1.0,
                classification_signals_json = ?, classification_locked = ?,
                classification_updated_at = ?, updated_at = ?
            WHERE id = ?""",
            (clean_title, category, int(category in ("jav", "english_adult", "indo")),
             signals_json, 1 if lock else 0, now, now, media_id),
        )
        conn.execute(
            """INSERT INTO media_classification_history (
                media_id, previous_category, new_category,
                previous_normalized_title, new_normalized_title,
                previous_status, new_status, previous_locked, new_locked,
                classification_method, category_confidence, signals_json,
                changed_by, note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'manual', 1.0, ?, 'user', ?, ?)""",
            (media_id, old.get("content_category"), category,
             old.get("normalized_title"), clean_title,
             old.get("classification_status"), "manually_classified",
             int(old.get("classification_locked") or 0), 1 if lock else 0,
             signals_json, note, now),
        )
        conn.commit()
    return get_media_item(media_id)


def set_classification_lock(media_id: int, locked: bool) -> Optional[Dict[str, Any]]:
    """Lock or unlock a record; the change is included in classification history."""
    now = datetime.now().isoformat(timespec="seconds")
    new_locked = 1 if locked else 0
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM media_items WHERE id = ?", (media_id,)).fetchone()
        if not row:
            return None
        old = dict(row)
        old_locked = int(old.get("classification_locked") or 0)
        if old_locked != new_locked:
            conn.execute(
                "UPDATE media_items SET classification_locked = ?, updated_at = ? WHERE id = ?",
                (new_locked, now, media_id),
            )
            conn.execute(
                """INSERT INTO media_classification_history (
                    media_id, previous_category, new_category,
                    previous_normalized_title, new_normalized_title,
                    previous_status, new_status, previous_locked, new_locked,
                    classification_method, category_confidence, signals_json,
                    changed_by, note, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'user', ?, ?)""",
                (media_id, old.get("content_category"), old.get("content_category"),
                 old.get("normalized_title"), old.get("normalized_title"),
                 old.get("classification_status"), old.get("classification_status"),
                 old_locked, new_locked, old.get("classification_method"),
                 old.get("category_confidence"), old.get("classification_signals_json") or "[]",
                 "classification lock changed", now),
            )
        conn.commit()
    return get_media_item(media_id)


def get_classification_history(media_id: int, limit: int = 50) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 500))
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM media_classification_history WHERE media_id = ? ORDER BY id DESC LIMIT ?",
            (media_id, safe_limit),
        ).fetchall()
    result = [dict(r) for r in rows]
    for item in result:
        item["signals"] = _safe_json_loads(item.get("signals_json"), [])
    return result


def _learn_classification_rules_detailed(
    item: Dict[str, Any], category: str
) -> List[Dict[str, Any]]:
    """Persist durable local rules from one manual classification and return them."""
    if category not in VALID_CATEGORIES - {"uncategorized"}:
        return []
    import classification_engine as class_eng
    candidates = class_eng.extract_learned_rule_candidates(
        item.get("file_name") or "",
        item.get("parent_name") or "",
        normalized_title=item.get("normalized_title") or item.get("title") or "",
        metadata={"studio": item.get("studio") or "", "code_id": item.get("code_id") or ""},
        target_category=category,
    )
    if not candidates:
        return []
    now = datetime.now().isoformat(timespec="seconds")
    source_title = str(item.get("title") or item.get("file_name") or "")[:200]
    learned: List[Dict[str, Any]] = []
    with get_connection() as conn:
        for rule_type, pattern in candidates:
            conn.execute(
                """INSERT INTO classification_learned_rules
                   (rule_type, pattern, category, hit_count, source_title, created_at, updated_at)
                   VALUES (?, ?, ?, 1, ?, ?, ?)
                   ON CONFLICT(rule_type, pattern) DO UPDATE SET
                       category = excluded.category,
                       hit_count = CASE
                           WHEN classification_learned_rules.category = excluded.category
                           THEN classification_learned_rules.hit_count + 1
                           ELSE 1
                       END,
                       source_title = excluded.source_title,
                       updated_at = excluded.updated_at""",
                (rule_type, pattern, category, source_title, now, now),
            )
            learned.append({"rule_type": rule_type, "pattern": pattern, "category": category})
        conn.commit()
    return learned


def learn_classification_rules_from_item(item: Dict[str, Any], category: str) -> int:
    """Persist durable local rules (folder/studio/code prefix) from a manual classification."""
    return len(_learn_classification_rules_detailed(item, category))


def sync_learned_classification_rules_from_manual() -> Dict[str, Any]:
    """Backfill learned rules from every currently manual classification.

    Manual classification learns rules from the fields available at that moment.
    Metadata enrichment can add a studio/code afterwards, and some manual paths
    (for example series category edits) may have skipped learning. This pass is
    idempotent: rules already present with the same category keep their
    ``hit_count`` and timestamps, missing rules are inserted, and a pattern whose
    category differs follows the latest manual classification. It only writes
    ``classification_learned_rules``; media rows and history are untouched.
    """
    import classification_engine as class_eng

    now = datetime.now().isoformat(timespec="seconds")
    scanned = 0
    rows_with_candidates = 0
    rows_without_candidates = 0
    desired: Dict[Tuple[str, str], Dict[str, Any]] = {}
    with get_connection() as conn:
        rows = conn.execute(
            """SELECT * FROM media_items
               WHERE classification_status = 'manually_classified'
                 AND content_category IN (
                     'jav', 'english_adult', 'indo', 'indo_movie',
                     'anime', 'donghua', 'tv_show', 'general_movie'
                 )
               ORDER BY COALESCE(classification_updated_at, updated_at, created_at, '') ASC, id ASC"""
        ).fetchall()
        existing = {
            (str(r["rule_type"]), str(r["pattern"])): dict(r)
            for r in conn.execute(
                """SELECT id, rule_type, pattern, category, hit_count,
                          source_title, created_at, updated_at
                   FROM classification_learned_rules"""
            ).fetchall()
        }
        for row in rows:
            scanned += 1
            item = dict(row)
            category = str(item.get("content_category") or "").strip().lower()
            candidates = class_eng.extract_learned_rule_candidates(
                item.get("file_name") or "",
                item.get("parent_name") or "",
                normalized_title=(
                    item.get("normalized_title") or item.get("title") or ""
                ),
                metadata={
                    "studio": item.get("studio") or "",
                    "code_id": item.get("code_id") or "",
                },
                target_category=category,
            )
            if not candidates:
                rows_without_candidates += 1
                continue
            rows_with_candidates += 1
            source_title = str(item.get("title") or item.get("file_name") or "")[:200]
            for rule_type, pattern in candidates:
                desired[(rule_type, pattern)] = {
                    "rule_type": rule_type,
                    "pattern": pattern,
                    "category": category,
                    "source_title": source_title,
                }

        added: List[Dict[str, Any]] = []
        updated: List[Dict[str, Any]] = []
        unchanged = 0
        for key, rule in desired.items():
            current = existing.get(key)
            if current is None:
                conn.execute(
                    """INSERT INTO classification_learned_rules
                       (rule_type, pattern, category, hit_count, source_title, created_at, updated_at)
                       VALUES (?, ?, ?, 1, ?, ?, ?)""",
                    (rule["rule_type"], rule["pattern"], rule["category"],
                     rule["source_title"], now, now),
                )
                added.append(rule)
                continue
            if str(current.get("category") or "").lower() != rule["category"]:
                conn.execute(
                    """UPDATE classification_learned_rules
                       SET category = ?, hit_count = 1, source_title = ?, updated_at = ?
                       WHERE id = ?""",
                    (rule["category"], rule["source_title"], now, int(current["id"])),
                )
                updated.append({**rule, "previous_category": current.get("category")})
                continue
            unchanged += 1
        conn.commit()

    return {
        "scanned": scanned,
        "rows_with_candidates": rows_with_candidates,
        "rows_without_candidates": rows_without_candidates,
        "rules_added": len(added),
        "rules_updated": len(updated),
        "rules_unchanged": unchanged,
        "added_rules": added,
        "updated_rules": updated,
    }


BULK_CLASSIFICATION_MAX_BATCH = 500


def bulk_apply_manual_classification(
    media_ids: List[int],
    *,
    category: str,
    note: Optional[str] = None,
    lock: bool = True,
    learn: bool = True,
    include_locked: bool = False,
) -> Dict[str, Any]:
    """Apply one user-confirmed category to many rows without provider calls.

    Each row is its own committed unit: a failure on one row is reported in
    ``failed`` and the remaining selected rows still run, so the client can
    show exactly what succeeded. ``requested_count`` always equals ``updated``
    + ``skipped`` + ``failed_count``. A row whose classification was saved but
    whose learned-rule pass failed stays in ``updated_ids`` and is also listed
    in ``learning_failed_ids``. Locked rows are skipped unless
    ``include_locked`` is true; rows already manually classified into the same
    category are skipped so repeated batches do not duplicate history or
    inflate learned-rule hit counts.
    """
    clean_category = str(category or "").strip().lower()
    if clean_category not in VALID_CATEGORIES - {"uncategorized"}:
        raise ValueError("Bulk classification requires a supported content category.")
    ordered_ids: List[int] = []
    seen = set()
    for raw in media_ids or []:
        try:
            mid = int(raw)
        except (TypeError, ValueError):
            raise ValueError("media_ids must contain integers.")
        if mid <= 0:
            raise ValueError("media_ids must contain positive integers.")
        if mid in seen:
            continue
        seen.add(mid)
        ordered_ids.append(mid)
    if not ordered_ids:
        raise ValueError("Select at least one item to classify.")
    if len(ordered_ids) > BULK_CLASSIFICATION_MAX_BATCH:
        raise ValueError(
            f"Bulk classification supports at most {BULK_CLASSIFICATION_MAX_BATCH} items per request."
        )

    clean_note = str(note or "").strip()[:500] or "Bulk manual classification"
    updated_ids: List[int] = []
    failed: List[Dict[str, Any]] = []
    learning_failed_ids: List[int] = []
    skipped_locked = 0
    skipped_not_found = 0
    skipped_already_classified = 0
    learned_rules_added = 0
    learned_rules: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for mid in ordered_ids:
        try:
            item = get_media_item(mid)
        except Exception as exc:
            LOGGER.warning("Bulk classification lookup failed for media_id=%s (%s)", mid, type(exc).__name__)
            failed.append({"id": mid, "stage": "lookup", "error": type(exc).__name__})
            continue
        if not item:
            skipped_not_found += 1
            continue
        if not include_locked and int(item.get("classification_locked") or 0):
            skipped_locked += 1
            continue
        if (
            str(item.get("content_category") or "") == clean_category
            and str(item.get("classification_status") or "") == "manually_classified"
        ):
            skipped_already_classified += 1
            continue
        normalized_title = str(item.get("normalized_title") or "").strip()
        if not normalized_title:
            normalized_title = str(item.get("title") or "").strip()
        if not normalized_title:
            normalized_title = os.path.splitext(
                os.path.basename(str(item.get("file_name") or ""))
            )[0].strip()
        if not normalized_title:
            normalized_title = str(item.get("file_name") or "").strip() or f"item-{mid}"
        try:
            updated = apply_manual_classification(
                mid,
                category=clean_category,
                normalized_title=normalized_title,
                note=clean_note,
                lock=lock,
            )
        except Exception as exc:
            LOGGER.warning("Bulk classification failed for media_id=%s (%s)", mid, type(exc).__name__)
            failed.append({"id": mid, "stage": "classify", "error": type(exc).__name__})
            continue
        if not updated:
            skipped_not_found += 1
            continue
        updated_ids.append(mid)
        if learn:
            try:
                persisted = _learn_classification_rules_detailed(updated, clean_category)
            except Exception as exc:
                LOGGER.warning("Bulk classification rule learning failed for media_id=%s (%s)", mid, type(exc).__name__)
                learning_failed_ids.append(mid)
                continue
            learned_rules_added += len(persisted)
            for rule in persisted:
                learned_rules[(rule["rule_type"], rule["pattern"])] = rule

    return {
        "category": clean_category,
        "requested_count": len(ordered_ids),
        "updated": len(updated_ids),
        "skipped": skipped_locked + skipped_not_found + skipped_already_classified,
        "skipped_locked": skipped_locked,
        "skipped_not_found": skipped_not_found,
        "skipped_already_classified": skipped_already_classified,
        "failed": failed,
        "failed_count": len(failed),
        "learning_failed_ids": learning_failed_ids,
        "learning_failed_count": len(learning_failed_ids),
        "partial": bool(failed or learning_failed_ids),
        "updated_ids": updated_ids,
        "learned_rules_added": learned_rules_added,
        "learned_rules": list(learned_rules.values()),
    }


def get_learned_rule_preview_candidates(limit: int = 500) -> List[Dict[str, Any]]:
    """Rows a learned-rule preview may inspect: unlocked and still unresolved."""
    safe_limit = max(1, min(int(limit), 2000))
    with get_connection() as conn:
        rows = conn.execute(
            """SELECT * FROM media_items
               WHERE classification_locked = 0
                 AND COALESCE(classification_status, '') <> 'manually_classified'
                 AND (content_category = 'uncategorized'
                      OR classification_status IN ('needs_review', 'pending'))
               ORDER BY id ASC LIMIT ?""",
            (safe_limit,),
        ).fetchall()
        pl_map = _get_media_playlist_map(conn)
    return [serialize_row(r, pl_map) for r in rows]


def get_learned_classification_rules(limit: int = 500) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 2000))
    with get_connection() as conn:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='classification_learned_rules'"
        ).fetchone()
        if not exists:
            return []
        rows = conn.execute(
            """SELECT id, rule_type, pattern, category, hit_count, source_title, created_at, updated_at
               FROM classification_learned_rules
               ORDER BY hit_count DESC, updated_at DESC
               LIMIT ?""",
            (safe_limit,),
        ).fetchall()
    return [dict(r) for r in rows]



def delete_learned_classification_rule(rule_id: int) -> bool:
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM classification_learned_rules WHERE id = ?", (int(rule_id),))
        conn.commit()
        return cur.rowcount > 0


def update_watch_progress(
    media_id: int,
    position_sec: int,
    duration_sec: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """Persist playback position and auto-mark watched at >=90% completion."""
    pos = max(0, int(position_sec or 0))
    dur = max(0, int(duration_sec or 0)) if duration_sec is not None else None
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        row = conn.execute("SELECT id, watch_duration_sec, is_watched FROM media_items WHERE id = ?", (int(media_id),)).fetchone()
        if not row:
            return None
        effective_dur = dur if (dur is not None and dur > 0) else int(row["watch_duration_sec"] or 0)
        auto_watched = int(row["is_watched"] or 0)
        if effective_dur > 0 and (pos / effective_dur) >= 0.90:
            auto_watched = 1
        conn.execute(
            """UPDATE media_items
               SET watch_position_sec = ?,
                   watch_duration_sec = ?,
                   last_watched_at = ?,
                   is_watched = ?,
                   updated_at = ?
               WHERE id = ?""",
            (pos, effective_dur, now, auto_watched, now, int(media_id)),
        )
        conn.commit()
    return get_media_item(int(media_id))


def get_classification_queue(status: str = "needs_review", limit: int = 100, offset: int = 0) -> List[Dict[str, Any]]:
    if status not in VALID_CLASSIFICATION_STATUSES:
        raise ValueError("Unsupported classification status.")
    safe_limit = max(1, min(int(limit), 500))
    safe_offset = max(0, int(offset))
    with get_connection() as conn:
        rows = conn.execute(
            """SELECT * FROM media_items
               WHERE classification_status = ? AND classification_locked = 0
               ORDER BY classification_updated_at ASC, id ASC
               LIMIT ? OFFSET ?""",
            (status, safe_limit, safe_offset),
        ).fetchall()
        pl_map = _get_media_playlist_map(conn)
    return [serialize_row(r, pl_map) for r in rows]


def get_pending_classification_candidates(limit: int = 500) -> List[Dict[str, Any]]:
    """Return only pending, uncategorized records; legacy categorized media are excluded."""
    safe_limit = max(1, min(int(limit), 5000))
    with get_connection() as conn:
        rows = conn.execute(
            """SELECT * FROM media_items
               WHERE classification_status = 'pending'
                 AND classification_locked = 0
                 AND content_category = 'uncategorized'
               ORDER BY id ASC LIMIT ?""",
            (safe_limit,),
        ).fetchall()
        pl_map = _get_media_playlist_map(conn)
    return [serialize_row(r, pl_map) for r in rows]


# Batch reclassification records a verdict for every candidate. Which categories
# may actually move is decided in app._reclassification_category_change_allowed():
# provisional buckets accept a verdict, adult surfaces can be recovered, the
# episodic family can be refined, and manifest-locked categories never move.


def get_reclassify_candidates(limit: int = 5000) -> List[Dict[str, Any]]:
    """Return locked-free rows that need a verdict recorded.

    Includes rows whose stored verdict predates the active classifier, every
    row still in ``pending`` (a pending status means the category was written
    by an import/enrich path that never recorded the classifier verdict), and
    any ``classified`` row left in ``uncategorized`` so an inconsistent legacy
    verdict is re-evaluated on the next pass.
    """
    safe_limit = max(1, min(int(limit), 5000))
    version = _classifier_version()
    with get_connection() as conn:
        rows = conn.execute(
            """SELECT * FROM media_items
               WHERE classification_locked = 0
                 AND classification_status IN ('pending', 'classified', 'needs_review')
                 AND (
                     COALESCE(classifier_version, '') <> ?
                     OR classification_status = 'pending'
                     OR (
                         classification_status = 'classified'
                         AND COALESCE(content_category, 'uncategorized') = 'uncategorized'
                     )
                 )
               ORDER BY id ASC LIMIT ?""",
            (version, safe_limit),
        ).fetchall()
        pl_map = _get_media_playlist_map(conn)
    return [serialize_row(r, pl_map) for r in rows]


def count_needs_reclassify() -> int:
    """Count locked-free rows that do not carry a verdict from the active classifier."""
    version = _classifier_version()
    with get_connection() as conn:
        row = conn.execute(
            """SELECT COUNT(*) AS cnt FROM media_items
               WHERE classification_locked = 0
                 AND classification_status IN ('pending', 'classified', 'needs_review')
                 AND (COALESCE(classifier_version, '') <> ? OR classification_status = 'pending')""",
            (version,),
        ).fetchone()
    return int(row["cnt"] or 0) if row else 0


def mark_classifier_version(media_id: int, version: Optional[str] = None) -> bool:
    """Stamp the active classifier revision without changing category or status.

    This records only the revision; a row left in ``pending`` still returns from
    ``get_reclassify_candidates()`` because a missing verdict is the signal that
    matters. Callers should prefer ``save_classification_result()`.
    """
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE media_items SET classifier_version = ?, updated_at = ? WHERE id = ?",
            ((version or _classifier_version()), now, int(media_id)),
        )
        return cur.rowcount > 0


def get_cached_series_seasons(series_key: str) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM series_season_cache WHERE series_key = ?", (series_key,)).fetchone()
    if not row:
        return None
    d = dict(row)
    d["seasons"] = _safe_json_loads(d.get("seasons_json"), [])
    return d


def save_cached_series_seasons(
    series_key: str,
    category: str,
    seasons: List[Dict[str, Any]],
    external_id: Optional[str] = None,
) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO series_season_cache (series_key, category, external_id, seasons_json, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(series_key) DO UPDATE SET
                category = excluded.category,
                external_id = COALESCE(excluded.external_id, series_season_cache.external_id),
                seasons_json = excluded.seasons_json,
                updated_at = excluded.updated_at
            """,
            (series_key, category, external_id, json.dumps(seasons), now),
        )
        conn.commit()


def delete_cached_series_seasons(series_key: str) -> bool:
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM series_season_cache WHERE series_key = ?", (str(series_key),))
        conn.commit()
        return cur.rowcount > 0


def _series_meta_int(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Series metadata numeric field must be an integer.") from exc
    return number if number > 0 else None


def _series_meta_list(value: Any) -> List[str]:
    if isinstance(value, (list, tuple)):
        entries = value
    elif isinstance(value, str):
        entries = value.split(",")
    else:
        entries = []
    out: List[str] = []
    for entry in entries:
        clean = " ".join(str(entry or "").split()).strip()
        if clean and clean not in out:
            out.append(clean)
    return out


def get_series_meta(category: Any, series_key: Any) -> Optional[Dict[str, Any]]:
    """Return the display-only series_meta row for ``(category, series_key)``."""
    clean_category = str(category or "").strip().lower()
    clean_key = str(series_key or "").strip()
    if not clean_category or not clean_key:
        return None
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM series_meta WHERE category = ? AND series_key = ?",
            (clean_category, clean_key),
        ).fetchone()
        prefix = f"{clean_category}:title:"
        if not row and clean_key.startswith(prefix):
            # Rule N8 changed title-key folding; resolve pre-N8 display rows
            # without rewriting (or deleting) stored keys.
            target = clean_key[len(prefix):]
            candidates = conn.execute(
                "SELECT * FROM series_meta WHERE category = ? AND series_key LIKE ?",
                (clean_category, prefix + "%"),
            ).fetchall()
            for candidate in candidates:
                legacy_title = str(candidate["series_key"] or "")[len(prefix):]
                if normalize_series_identity_title(legacy_title) == target:
                    row = candidate
                    break
    if not row:
        return None
    data = dict(row)
    data["aliases"] = _safe_json_loads(data.pop("aliases_json", None), [])
    data["genres"] = _safe_json_loads(data.pop("genres_json", None), [])
    data["cast"] = _safe_json_loads(data.pop("cast_json", None), [])
    return data


def upsert_series_meta(
    category: Any,
    series_key: Any,
    *,
    display_title: Any = None,
    aliases: Any = None,
    year: Any = None,
    poster_url: Any = None,
    plot: Any = None,
    genres: Any = None,
    cast: Any = None,
    studio: Any = None,
    tmdb_id: Any = None,
    anilist_id: Any = None,
    clear_fields: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """Create or partially update a series_meta row without touching episodes."""
    clean_category = str(category or "").strip().lower()
    clean_key = str(series_key or "").strip()
    if not clean_category or not clean_key:
        return None
    existing = get_series_meta(clean_category, clean_key) or {}
    clear = set(clear_fields or [])
    provided = {
        "display_title": display_title,
        "aliases": aliases,
        "year": year,
        "poster_url": poster_url,
        "plot": plot,
        "genres": genres,
        "cast": cast,
        "studio": studio,
        "tmdb_id": tmdb_id,
        "anilist_id": anilist_id,
    }
    merged: Dict[str, Any] = {
        "display_title": existing.get("display_title") or "",
        "aliases": existing.get("aliases") or [],
        "year": existing.get("year"),
        "poster_url": existing.get("poster_url") or "",
        "plot": existing.get("plot") or "",
        "genres": existing.get("genres") or [],
        "cast": existing.get("cast") or [],
        "studio": existing.get("studio") or "",
        "tmdb_id": existing.get("tmdb_id"),
        "anilist_id": existing.get("anilist_id"),
    }
    for field in clear:
        if field in ("display_title", "poster_url", "plot", "studio"):
            merged[field] = ""
        elif field in ("aliases", "genres", "cast"):
            merged[field] = []
        elif field in ("year", "tmdb_id", "anilist_id"):
            merged[field] = None

    def _clean_text(value: Any) -> str:
        return " ".join(str(value or "").split()).strip()

    if display_title is not None:
        merged["display_title"] = _clean_text(display_title)
    if aliases is not None:
        merged["aliases"] = _series_meta_list(aliases)
    if year is not None:
        merged["year"] = _series_meta_int(year)
    if poster_url is not None:
        merged["poster_url"] = _clean_text(poster_url)
    if plot is not None:
        merged["plot"] = str(plot).strip()
    if genres is not None:
        merged["genres"] = _series_meta_list(genres)
    if cast is not None:
        merged["cast"] = _series_meta_list(cast)
    if studio is not None:
        merged["studio"] = _clean_text(studio)
    if tmdb_id is not None:
        merged["tmdb_id"] = _series_meta_int(tmdb_id)
    if anilist_id is not None:
        merged["anilist_id"] = _series_meta_int(anilist_id)
    if not any(value is not None for value in provided.values()) and not clear:
        return existing or None
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO series_meta
                 (category, series_key, display_title, aliases_json, year,
                  poster_url, plot, genres_json, cast_json, studio,
                  tmdb_id, anilist_id, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(category, series_key) DO UPDATE SET
                 display_title = excluded.display_title,
                 aliases_json = excluded.aliases_json,
                 year = excluded.year,
                 poster_url = excluded.poster_url,
                 plot = excluded.plot,
                 genres_json = excluded.genres_json,
                 cast_json = excluded.cast_json,
                 studio = excluded.studio,
                 tmdb_id = excluded.tmdb_id,
                 anilist_id = excluded.anilist_id,
                 updated_at = excluded.updated_at""",
            (
                clean_category, clean_key, merged["display_title"] or None,
                json.dumps(merged["aliases"], ensure_ascii=False),
                merged["year"], merged["poster_url"] or None, merged["plot"] or None,
                json.dumps(merged["genres"], ensure_ascii=False),
                json.dumps(merged["cast"], ensure_ascii=False),
                merged["studio"] or None, merged["tmdb_id"], merged["anilist_id"], now,
            ),
        )
        conn.commit()
    return get_series_meta(clean_category, clean_key)


def merge_series_meta_aliases(category: Any, series_key: Any, aliases: Any, limit: int = 20) -> Optional[Dict[str, Any]]:
    """Merge provider aliases into ``series_meta.aliases_json`` without dropping existing ones."""
    clean_category = str(category or "").strip().lower()
    clean_key = str(series_key or "").strip()
    if not clean_category or not clean_key:
        return None
    existing = get_series_meta(clean_category, clean_key) or {}
    merged: List[str] = []
    seen: set = set()
    for raw in list(existing.get("aliases") or []) + (list(aliases) if isinstance(aliases, (list, tuple, set)) else []):
        text = " ".join(str(raw or "").split()).strip()
        if not text or len(text) > 300:
            continue
        folded = text.casefold()
        if folded in seen:
            continue
        seen.add(folded)
        merged.append(text)
        if len(merged) >= max(1, int(limit or 20)):
            break
    if merged == list(existing.get("aliases") or []):
        return existing or None
    return upsert_series_meta(clean_category, clean_key, aliases=merged)


def delete_series_meta(category: Any, series_key: Any) -> bool:
    clean_category = str(category or "").strip().lower()
    clean_key = str(series_key or "").strip()
    if not clean_category or not clean_key:
        return False
    with get_connection() as conn:
        keys = [clean_key]
        prefix = f"{clean_category}:title:"
        if clean_key.startswith(prefix):
            # Keep old pre-N8 title rows from lingering after rename/delete.
            target = clean_key[len(prefix):]
            for candidate in conn.execute(
                "SELECT series_key FROM series_meta WHERE category = ? AND series_key LIKE ?",
                (clean_category, prefix + "%"),
            ).fetchall():
                legacy_key = str(candidate["series_key"] or "")
                if (
                    legacy_key != clean_key
                    and normalize_series_identity_title(legacy_key[len(prefix):]) == target
                ):
                    keys.append(legacy_key)
        deleted = 0
        for key in keys:
            cur = conn.execute(
                "DELETE FROM series_meta WHERE category = ? AND series_key = ?",
                (clean_category, key),
            )
            deleted += cur.rowcount
        conn.commit()
        return deleted > 0


def _is_path_from_other_os(path_val: str, current_os: str) -> bool:
    p = (path_val or "").strip()
    if not p:
        return False
    if current_os != "windows" and (len(p) >= 2 and p[1] == ":" or "\\" in p):
        return True
    if current_os == "windows" and (p.startswith("/") or p.startswith("android://")):
        return True
    if current_os != "android" and p.startswith("android://"):
        return True
    return False


def get_settings() -> Dict[str, str]:
    with get_connection() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    current_os = detect_runtime_os()
    os_defaults = get_default_player_paths()

    defaults = dict(DEFAULT_SETTINGS)
    defaults.update({
        "vlc_path": os_defaults.get("vlc", ""),
        "mpv_path": os_defaults.get("mpv", ""),
    })
    result = dict(defaults)
    for r in rows:
        result[r["key"]] = r["value"]

    if os.environ.get("TORBOX_API_KEY") and not result.get("torbox_api_key"):
        result["torbox_api_key"] = os.environ["TORBOX_API_KEY"].strip()
    if os.environ.get("TMDB_API_KEY") and not result.get("tmdb_api_key"):
        result["tmdb_api_key"] = os.environ["TMDB_API_KEY"].strip()
    if os.environ.get("TPDB_API_KEY") and not result.get("tpdb_api_key"):
        result["tpdb_api_key"] = os.environ["TPDB_API_KEY"].strip()
    if os.environ.get("STASHDB_API_KEY") and not result.get("stashdb_api_key"):
        result["stashdb_api_key"] = os.environ["STASHDB_API_KEY"].strip()
    if os.environ.get("DRUNKENSLUG_API_KEY") and not result.get("drunkenslug_api_key"):
        result["drunkenslug_api_key"] = os.environ["DRUNKENSLUG_API_KEY"].strip()
    if os.environ.get("NZBGEEK_API_KEY") and not result.get("nzbgeek_api_key"):
        result["nzbgeek_api_key"] = os.environ["NZBGEEK_API_KEY"].strip()
    if os.environ.get("NEWZNAB_API_KEY") and not result.get("newznab_api_key"):
        result["newznab_api_key"] = os.environ["NEWZNAB_API_KEY"].strip()
    if os.environ.get("PROWLARR_API_KEY") and not result.get("prowlarr_api_key"):
        result["prowlarr_api_key"] = os.environ["PROWLARR_API_KEY"].strip()
    if os.environ.get("NZBFINDER_API_KEY") and not result.get("nzbfinder_api_key"):
        result["nzbfinder_api_key"] = os.environ["NZBFINDER_API_KEY"].strip()
    if os.environ.get("OPENSUBTITLES_API_KEY") and not result.get("opensubtitles_api_key"):
        result["opensubtitles_api_key"] = os.environ["OPENSUBTITLES_API_KEY"].strip()
    if os.environ.get("SUBDL_API_KEY") and not result.get("subdl_api_key"):
        result["subdl_api_key"] = os.environ["SUBDL_API_KEY"].strip()

    if not (result.get("media_player") or "").strip():
        result["media_player"] = "vlc"

    if not (result.get("vlc_path") or "").strip() or _is_path_from_other_os(result["vlc_path"], current_os):
        result["vlc_path"] = defaults["vlc_path"]
    if not (result.get("mpv_path") or "").strip() or _is_path_from_other_os(result["mpv_path"], current_os):
        result["mpv_path"] = defaults["mpv_path"]
    if _is_path_from_other_os(result.get("custom_player_path", ""), current_os):
        result["custom_player_path"] = ""

    return result


def get_local_download_path() -> str:
    """Effective local yt-dlp/aria2c destination shared by Roxxy and Discovery Hub."""
    settings = get_settings()
    return (
        (settings.get("local_download_path") or "").strip()
        or (settings.get("roxxy_download_path") or "").strip()
        or get_default_download_dir()
    )


SECRET_SETTING_KEYS = (
    "torbox_api_key",
    "tmdb_api_key",
    "tpdb_api_key",
    "stashdb_api_key",
    "drunkenslug_api_key",
    "nzbgeek_api_key",
    "newznab_api_key",
    "prowlarr_api_key",
    "nzbfinder_api_key",
    "opensubtitles_api_key",
    "subdl_api_key",
    "trakt_client_id",
    "ai_gemini_api_key",
    "ai_openai_api_key",
)

# Manifest URLs carry the addon token in the path. They stay in the database and
# are read by the server; any payload sent to the browser shows a masked form.
MANIFEST_SETTING_KEYS = (
    "roxxy_manifest_url",
    "roxxy_extra_manifest_url",
    "roxxy_manifest_url_jav",
    "roxxy_manifest_url_english_adult",
    "roxxy_manifest_url_onlyfans",
    "roxxy_manifest_url_indo_movie",
    "roxxy_manifest_url_donghua",
)


def _mask_manifest_url(val: str) -> str:
    """Keep scheme/host and the file name, hide the token path segment."""
    s = (val or "").strip()
    if not s:
        return ""
    try:
        parsed = urlsplit(s)
    except ValueError:
        return "••••manifest"
    if not parsed.scheme or not parsed.netloc:
        return "••••manifest"
    name = parsed.path.rstrip("/").rsplit("/", 1)[-1] or "manifest.json"
    return f"{parsed.scheme}://{parsed.netloc}/…/{name}"


def _mask_secret(val: str) -> str:
    s = (val or "").strip()
    if not s:
        return ""
    if len(s) <= 4:
        return "••••"
    return f"{'•' * 8}{s[-4:]}"


def get_masked_settings() -> Dict[str, Any]:
    raw = get_settings()
    masked: Dict[str, Any] = dict(raw)
    for k in SECRET_SETTING_KEYS:
        secret_val = raw.get(k) or ""
        masked[f"has_{k}"] = bool(secret_val.strip())
        masked[f"{k}_length"] = len((secret_val or "").strip())
        masked[k] = _mask_secret(secret_val)
    for k in MANIFEST_SETTING_KEYS:
        if k in masked:
            masked[k] = _mask_manifest_url(raw.get(k) or "")
    return masked


FIRST_RUN_BOOTSTRAP_SETTING = "first_run_library_bootstrap_completed"


def is_first_run_library_bootstrap_completed() -> bool:
    """Whether the one-time initial-library enrich + subtitle pass finished.

    The marker is stored in the settings table (without entering
    ``DEFAULT_SETTINGS`` so ``save_settings`` can never overwrite it). A fresh
    install has no row; after the first successful inventory follow-on the row
    is written so later inventories only process newly discovered videos.
    """
    try:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = ?",
                (FIRST_RUN_BOOTSTRAP_SETTING,),
            ).fetchone()
    except sqlite3.OperationalError:
        return False
    if not row:
        return False
    return bool(str(row["value"] or "").strip())


def mark_first_run_library_bootstrap_completed() -> None:
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (FIRST_RUN_BOOTSTRAP_SETTING, now),
        )
        conn.commit()


CLASSIFIER_VERSION_APPLIED_SETTING = "classifier_version_applied"


def get_classifier_version_applied() -> str:
    """Classifier revision whose automatic upgrade pass already completed.

    Stored outside ``DEFAULT_SETTINGS`` so normal settings saves never clear
    it. An empty value means the automatic upgrade pass has not finished yet;
    the next application startup retries it.
    """
    try:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = ?",
                (CLASSIFIER_VERSION_APPLIED_SETTING,),
            ).fetchone()
    except sqlite3.OperationalError:
        return ""
    if not row:
        return ""
    return str(row["value"] or "").strip()


def mark_classifier_version_applied(version: Optional[str] = None) -> None:
    value = str(version or _classifier_version()).strip()
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (CLASSIFIER_VERSION_APPLIED_SETTING, value),
        )
        conn.commit()


INVENTORY_FOLLOWUP_PENDING_SETTING = "inventory_followup_pending_ids"


def get_inventory_followup_pending_ids() -> List[int]:
    """New outside-app ids whose automatic inventory follow-on is still pending.

    Stored outside ``DEFAULT_SETTINGS`` so normal settings saves never clear it.
    A cancelled or failed inventory leaves the ids here; the next successful
    inventory retries them before the queue is cleared.
    """
    try:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = ?",
                (INVENTORY_FOLLOWUP_PENDING_SETTING,),
            ).fetchone()
    except sqlite3.OperationalError:
        return []
    if not row:
        return []
    try:
        raw = json.loads(str(row["value"] or "[]"))
    except (TypeError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    pending: List[int] = []
    for value in raw:
        try:
            media_id = int(value)
        except (TypeError, ValueError):
            continue
        if media_id > 0 and media_id not in pending:
            pending.append(media_id)
    return pending


def add_inventory_followup_pending_ids(media_ids: List[int]) -> int:
    pending = get_inventory_followup_pending_ids()
    seen = set(pending)
    for value in media_ids or []:
        try:
            media_id = int(value)
        except (TypeError, ValueError):
            continue
        if media_id > 0 and media_id not in seen:
            pending.append(media_id)
            seen.add(media_id)
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (INVENTORY_FOLLOWUP_PENDING_SETTING, json.dumps(pending)),
        )
        conn.commit()
    return len(pending)


def clear_inventory_followup_pending_ids() -> None:
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM settings WHERE key = ?",
            (INVENTORY_FOLLOWUP_PENDING_SETTING,),
        )
        conn.commit()


def save_settings(payload: Dict[str, Any]) -> Dict[str, Any]:
    with get_connection() as conn:
        old_key_row = conn.execute(
            "SELECT value FROM settings WHERE key = 'torbox_api_key'"
        ).fetchone()
        old_torbox_key = str(old_key_row[0] or "") if old_key_row else ""
        rotate_cache_scope = False
        for k, v in payload.items():
            if k not in DEFAULT_SETTINGS:
                continue
            val_str = json.dumps(v) if isinstance(v, (list, dict)) else str(v if v is not None else "")
            if k in SECRET_SETTING_KEYS:
                cleaned = val_str.strip()
                if not cleaned or "•" in cleaned:
                    continue
            if k == "torbox_api_key" and cleaned != old_torbox_key:
                rotate_cache_scope = True
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (k, val_str),
            )
        if rotate_cache_scope:
            smart_path = os.path.join(DB_DIR, "smart_app.db")
            if os.path.isfile(smart_path):
                import smart_news_db as smart_db

                # Rotation runs before the settings commit. If the Smart DB
                # cannot rotate, the credential change is rolled back (fail
                # closed) rather than leaving old account cache current.
                smart_db.rotate_torbox_cache_scope("torbox_api_key_changed")
        conn.commit()
    return get_masked_settings()


def _safe_json_loads(raw: Optional[str], fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except Exception:
        return fallback


def _is_valid_poster_file(path: Optional[str]) -> bool:
    if not path or not os.path.isfile(path):
        return False
    try:
        if os.path.getsize(path) <= 1500:
            return False
        with open(path, "rb") as image_file:
            header = image_file.read(16)
        return (
            header.startswith(b"\xff\xd8\xff")
            or header.startswith(b"\x89PNG\r\n\x1a\n")
            or (len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP")
        )
    except OSError:
        return False


def _poster_cache_newer_than_checked_at(path: Optional[str], checked_at: Optional[str]) -> bool:
    """True when a valid cached poster file was written after the last load error."""
    if not path:
        return False
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return False
    if not checked_at:
        return True
    try:
        checked_ts = datetime.fromisoformat(str(checked_at)).timestamp()
    except (TypeError, ValueError):
        return True
    return mtime >= checked_ts


def normalize_series_identity_title(value: Any) -> str:
    """Fold a series title for the fallback identity key only (rule N8)."""
    import title_policy
    return title_policy.fold_identity_title(str(value or ""))


def series_identity_key(
    category: Any,
    series_title: Any,
    tmdb_id: Any = None,
    anilist_id: Any = None,
) -> str:
    """Return the canonical category-scoped series identity.

    A provider ID is authoritative because it survives retitles; a title is
    only the fallback used by library-only and adult pack rows. The category is
    always part of the key, so the same show cannot merge across TV/anime.
    """
    clean_category = str(category or "").strip().lower()
    if not clean_category:
        return ""
    tmdb_value = str(tmdb_id).strip() if tmdb_id not in (None, "") else ""
    if tmdb_value.isdigit() and int(tmdb_value) > 0:
        return f"{clean_category}:tmdb:{int(tmdb_value)}"
    anilist_value = str(anilist_id).strip() if anilist_id not in (None, "") else ""
    if anilist_value.isdigit() and int(anilist_value) > 0:
        return f"{clean_category}:anilist:{int(anilist_value)}"
    title = normalize_series_identity_title(series_title)
    return f"{clean_category}:title:{title}" if title else ""


def series_key_for_row(row: Dict[str, Any]) -> str:
    """Compute the canonical key for a serialized or raw media row."""
    return series_identity_key(
        row.get("content_category"),
        row.get("series_title") or row.get("title") or row.get("file_name"),
        row.get("tmdb_id"),
        row.get("anilist_id"),
    )


def serialize_row(row: sqlite3.Row, playlist_map: Optional[Dict[int, List[str]]] = None) -> Dict[str, Any]:
    d = dict(row)
    if not d.get("series_title"):
        d["series_title"] = derive_series_title(d.get("title") or d.get("file_name") or "")
    d["series_key"] = series_key_for_row(d)
    d["samples"] = _safe_json_loads(d.get("samples_json"), [])
    d["actresses"] = _safe_json_loads(d.get("actresses_json"), [])
    d["genres"] = _safe_json_loads(d.get("genres_json"), [])
    d["cast"] = _safe_json_loads(d.get("cast_json"), [])
    d["has_poster"] = _is_valid_poster_file(d.get("local_poster_path"))
    d["poster_status"] = d.get("poster_status") or "not_checked"
    if d["has_poster"] and d["poster_status"] == "not_checked":
        d["poster_status"] = "manual" if d.get("poster_is_manual") else "found"
    elif not d["has_poster"] and d["poster_status"] in ("found", "manual"):
        d["poster_status"] = "load_error"
        d["poster_error"] = d.get("poster_error") or "Cached poster file is missing or invalid."
    pls = (playlist_map or {}).get(d["id"], [])
    d["playlist_names"] = pls
    d["in_playlist"] = len(pls) > 0
    return d


def _get_media_playlist_map(conn: sqlite3.Connection) -> Dict[int, List[str]]:
    rows = conn.execute(
        """
        SELECT pi.media_id, p.name
        FROM playlist_items pi
        JOIN playlists p ON p.id = pi.playlist_id
        ORDER BY p.name ASC
        """
    ).fetchall()
    mp: Dict[int, List[str]] = {}
    for r in rows:
        mp.setdefault(int(r["media_id"]), []).append(r["name"])
    return mp



def save_torbox_import_hint(kind: str, item_id: str, category: str, poster_url: str = "",
                            metadata: Optional[Dict[str, Any]] = None) -> None:
    """Persist Discovery/Roxxy category, poster and metadata hints until import."""
    if not kind or not item_id:
        return
    safe_category = category if category in VALID_CATEGORIES else "uncategorized"
    try:
        serialized = json.dumps(metadata or {}, ensure_ascii=False)
    except (TypeError, ValueError):
        serialized = "{}"
    if len(serialized) > 200_000:
        serialized = "{}"
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO torbox_import_hints
                 (torbox_kind, torbox_item_id, content_category, poster_url, metadata_json)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(torbox_kind, torbox_item_id) DO UPDATE SET
                 content_category=excluded.content_category,
                 poster_url=COALESCE(excluded.poster_url, torbox_import_hints.poster_url),
                 metadata_json=CASE
                   WHEN excluded.metadata_json IS NULL OR excluded.metadata_json='{}'
                   THEN torbox_import_hints.metadata_json
                   ELSE excluded.metadata_json END""",
            (str(kind), str(item_id), safe_category, poster_url or None, serialized),
        )
        conn.commit()


def get_torbox_import_hint(kind: str, item_id: str) -> Dict[str, Any]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT content_category, poster_url, metadata_json FROM torbox_import_hints "
            "WHERE torbox_kind=? AND torbox_item_id=?",
            (str(kind), str(item_id)),
        ).fetchone()
    if not row:
        return {}
    hint = dict(row)
    try:
        hint["metadata"] = json.loads(hint.pop("metadata_json", None) or "{}")
    except Exception:
        hint["metadata"] = {}
    return hint


def enqueue_roxxy_library_task(download_job_id: str, file_path: str,
                                metadata: Dict[str, Any], stream: Dict[str, Any]) -> int:
    """Persist a completed Roxxy download for serialized post-download processing."""
    import hashlib
    now = datetime.now().isoformat(timespec="seconds")
    normalized_path = os.path.normcase(os.path.abspath(file_path))
    task_key = hashlib.sha256(normalized_path.encode("utf-8", errors="replace")).hexdigest()
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO roxxy_library_tasks
               (task_key,download_job_id,status,file_path,metadata_json,stream_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?)
               ON CONFLICT(task_key) DO UPDATE SET
                 metadata_json=CASE WHEN roxxy_library_tasks.status IN ('failed','validated') THEN excluded.metadata_json ELSE roxxy_library_tasks.metadata_json END,
                 stream_json=CASE WHEN roxxy_library_tasks.status IN ('failed','validated') THEN excluded.stream_json ELSE roxxy_library_tasks.stream_json END,
                 updated_at=excluded.updated_at""",
            (task_key, str(download_job_id), "queued", normalized_path,
             json.dumps(metadata or {}, ensure_ascii=False), json.dumps(stream or {}, ensure_ascii=False), now, now),
        )
        row = conn.execute("SELECT id FROM roxxy_library_tasks WHERE task_key=?", (task_key,)).fetchone()
        return int(row["id"])


def recover_roxxy_library_tasks() -> int:
    """Recover interrupted D1 validation and D3 registration work after restart."""
    now = datetime.now().isoformat(timespec="seconds")
    recovered = 0
    with get_connection() as conn:
        cur = conn.execute(
            """UPDATE roxxy_library_tasks SET status='queued',
               error='Recovered after application restart', updated_at=?
               WHERE status='validating'""",
            (now,),
        )
        recovered += int(cur.rowcount or 0)
        cur = conn.execute(
            """UPDATE roxxy_library_tasks SET status='identified',
               error='D3 registration recovered after application restart', updated_at=?
               WHERE status='registering'""",
            (now,),
        )
        recovered += int(cur.rowcount or 0)
        return recovered


def claim_roxxy_registration_task() -> Optional[Dict[str, Any]]:
    """Atomically claim one D2-identified task for idempotent D3 Library registration."""
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """SELECT * FROM roxxy_library_tasks
               WHERE status='identified'
               ORDER BY priority ASC, id ASC LIMIT 1"""
        ).fetchone()
        if not row:
            conn.commit()
            return None
        conn.execute(
            """UPDATE roxxy_library_tasks SET status='registering',
               attempts=attempts+1, error=NULL, updated_at=? WHERE id=?""",
            (now, row["id"]),
        )
        task = dict(row)
        task["status"] = "registering"
        task["attempts"] = int(task.get("attempts") or 0) + 1
        conn.commit()
    for key in ("metadata_json", "stream_json", "validation_json"):
        try:
            task[key.replace("_json", "")] = json.loads(task.get(key) or "{}")
        except Exception:
            task[key.replace("_json", "")] = {}
    return task


def promote_roxxy_validated_tasks_for_identification() -> int:
    """Queue tasks not yet processed by the current D2 classifier revision.

    Only tasks whose downloaded file still exists are re-queued. Re-identifying a
    record whose file was moved or deleted would turn a healthy entry into a
    failed task, so those rows keep their previous verdict.
    """
    now = datetime.now().isoformat(timespec="seconds")
    classifier_version = _classifier_version()
    promoted = 0
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, status, file_path, validation_json FROM roxxy_library_tasks "
            "WHERE status IN ('validated','identified','needs_review','duplicate')"
        ).fetchall()
        for row in rows:
            try:
                payload = json.loads(row["validation_json"] or "{}")
            except Exception:
                payload = {}
            identification = payload.get("d2_identification") or {}
            if identification.get("classifier_version") == classifier_version:
                continue
            path = str(row["file_path"] or "")
            if not path or not os.path.exists(path):
                continue
            conn.execute(
                "UPDATE roxxy_library_tasks SET status='queued', error=NULL, updated_at=? WHERE id=?",
                (now, int(row["id"])),
            )
            promoted += 1
    return promoted


def claim_roxxy_library_task() -> Optional[Dict[str, Any]]:
    """Atomically claim the oldest queued/retryable task."""
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """SELECT * FROM roxxy_library_tasks
               WHERE status IN ('queued','retry')
               ORDER BY priority ASC, id ASC LIMIT 1"""
        ).fetchone()
        if not row:
            conn.commit()
            return None
        conn.execute(
            """UPDATE roxxy_library_tasks SET status='validating', attempts=attempts+1,
               error=NULL, updated_at=? WHERE id=?""", (now, row["id"])
        )
        task = dict(row)
        task["status"] = "validating"
        task["attempts"] = int(task.get("attempts") or 0) + 1
        conn.commit()
    for key in ("metadata_json", "stream_json", "validation_json"):
        try:
            task[key.replace("_json", "")] = json.loads(task.get(key) or "{}")
        except Exception:
            task[key.replace("_json", "")] = {}
    return task


def update_roxxy_library_task(task_id: int, status: str, file_size: int = 0,
                              validation: Optional[Dict[str, Any]] = None,
                              error: Optional[str] = None) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    completed = now if status in ("validated", "completed", "failed", "duplicate", "needs_review") else None
    with get_connection() as conn:
        conn.execute(
            """UPDATE roxxy_library_tasks SET status=?, file_size=?,
               validation_json=?, error=?, updated_at=?, completed_at=COALESCE(?,completed_at)
               WHERE id=?""",
            (status, int(file_size or 0), json.dumps(validation or {}, ensure_ascii=False),
             (str(error)[:500] if error else None), now, completed, int(task_id)),
        )


def list_roxxy_library_tasks(limit: int = 100) -> List[Dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM roxxy_library_tasks ORDER BY id DESC LIMIT ?",
            (max(1, min(int(limit), 500)),),
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        for key in ("metadata_json", "stream_json", "validation_json"):
            try:
                item[key.replace("_json", "")] = json.loads(item.get(key) or "{}")
            except Exception:
                item[key.replace("_json", "")] = {}
        item.pop("metadata_json", None)
        item.pop("stream_json", None)
        result.append(item)
    return result


def upsert_media_item(data: Dict[str, Any], conn: Optional[sqlite3.Connection] = None) -> int:
    now = datetime.now().isoformat(timespec="seconds")
    unique_key = data["unique_key"]
    force_meta = bool(data.get("_force_meta", False))

    own_conn = conn is None
    if own_conn:
        conn = get_connection()

    try:
        existing = conn.execute("SELECT * FROM media_items WHERE unique_key = ?", (unique_key,)).fetchone()
        if existing:
            ex = dict(existing)
            preserve_existing = (not force_meta) and (
                ex.get("has_metadata") == 1 or ex.get("content_category") != "uncategorized"
            )

            if preserve_existing:
                code_id = ex["code_id"]
                title = ex["title"]
                normalized_title_val = (
                    ex.get("normalized_title")
                    if int(ex.get("title_is_manual") or 0) or (ex.get("normalized_title") or "").strip()
                    else ((data.get("normalized_title") or "").strip() or None)
                )
                series_title = ex.get("series_title") or derive_series_title(ex["title"])
                original_title = ex["original_title"]
                year = ex["year"]
                release_date = ex["release_date"]
                runtime = ex["runtime"] if int(ex.get("runtime") or 0) > 0 else int(data.get("runtime") or 0)
                studio = ex["studio"]
                director = ex["director"]
                plot = ex["plot"]
                content_category = ex["content_category"]
                season_num = ex["season_num"]
                episode_num = ex["episode_num"]
                tmdb_id = ex.get("tmdb_id")
                anilist_id = ex.get("anilist_id")
                is_adult = ex["is_adult"]
                has_metadata = ex["has_metadata"]
                metadata_source = ex["metadata_source"]
                poster_url = ex["poster_url"]
                local_poster_path = ex["local_poster_path"]
                samples_json = ex["samples_json"]
                actresses_json = ex["actresses_json"]
                genres_json = ex["genres_json"]
                cast_json = ex["cast_json"]
                age_rating = ex["age_rating"]
                trailer_key = ex["trailer_key"]
                trailer_name = ex["trailer_name"]
                rating = ex["rating"]
            else:
                code_id = data.get("code_id") if data.get("code_id") is not None else ex["code_id"]
                # A user-edited title is authoritative even when metadata is force-refreshed.
                # Provider fields (plot, poster, runtime, IDs, etc.) may still be refreshed.
                if force_meta and int(ex.get("title_is_manual") or 0):
                    title = ex["title"]
                    normalized_title_val = ex.get("normalized_title")
                    series_title = ex.get("series_title") or derive_series_title(title)
                else:
                    title = data.get("title") or ex["title"]
                    incoming_norm = (data.get("normalized_title") or "").strip()
                    normalized_title_val = (
                        ex.get("normalized_title")
                        if int(ex.get("title_is_manual") or 0)
                        else (incoming_norm or ex.get("normalized_title"))
                    )
                    series_title = (
                        data.get("series_title")
                        or ex.get("series_title")
                        or derive_series_title(title)
                    )
                original_title = data.get("original_title") if data.get("original_title") is not None else ex["original_title"]
                year = data.get("year") if data.get("year") is not None else ex["year"]
                release_date = data.get("release_date") if data.get("release_date") is not None else ex["release_date"]
                incoming_rt = int(data.get("runtime") or 0)
                runtime = incoming_rt if incoming_rt > 0 else int(ex.get("runtime") or 0)
                studio = data.get("studio") if data.get("studio") is not None else ex["studio"]
                director = data.get("director") if data.get("director") is not None else ex["director"]
                plot = data.get("plot") if data.get("plot") is not None else ex["plot"]
                cat_cand = data.get("content_category") or ex["content_category"] or "uncategorized"
                content_category = cat_cand if cat_cand in VALID_CATEGORIES else "uncategorized"
                season_num = data.get("season_num") if data.get("season_num") is not None else ex["season_num"]
                episode_num = data.get("episode_num") if data.get("episode_num") is not None else ex["episode_num"]
                tmdb_id = data.get("tmdb_id") if data.get("tmdb_id") is not None else ex.get("tmdb_id")
                anilist_id = data.get("anilist_id") if data.get("anilist_id") is not None else ex.get("anilist_id")
                is_adult = int(
                    data.get("is_adult")
                    if data.get("is_adult") is not None
                    else (1 if content_category in ("jav", "english_adult", "indo") else ex["is_adult"])
                )
                has_metadata = int(data.get("has_metadata", ex["has_metadata"]))
                metadata_source = data.get("metadata_source") or ex["metadata_source"]
                if int(ex.get("poster_is_manual") or 0):
                    poster_url = ex.get("poster_url")
                    local_poster_path = ex.get("local_poster_path")
                else:
                    poster_url = data.get("poster_url") if data.get("poster_url") is not None else ex["poster_url"]
                    local_poster_path = data.get("local_poster_path") if data.get("local_poster_path") is not None else ex["local_poster_path"]
                samples_json = json.dumps(data.get("samples", [])) if "samples" in data else ex["samples_json"]
                actresses_json = json.dumps(data.get("actresses", [])) if "actresses" in data else ex["actresses_json"]
                genres_json = json.dumps(data.get("genres", [])) if "genres" in data else ex["genres_json"]
                rating = float(data.get("rating") if data.get("rating") is not None else ex["rating"])
                # Rich-detail fields: absent keys keep the stored value so a
                # partial refresh (poster retry, manual edit) never erases
                # cast/age/trailer data gathered by an earlier enrichment.
                cast_json = json.dumps(data.get("cast", [])) if data.get("cast") else ex["cast_json"]
                age_rating = (data.get("age_rating") or ex["age_rating"]) if (data.get("age_rating") or ex["age_rating"]) else None
                trailer_key = data.get("trailer_key") if data.get("trailer_key") is not None else ex["trailer_key"]
                trailer_name = data.get("trailer_name") if data.get("trailer_name") is not None else ex["trailer_name"]

            has_sub = int(data.get("has_subtitle", 0)) or int(ex.get("has_subtitle", 0))
            sub_path = data.get("subtitle_path") or ex.get("subtitle_path")
            sub_lang = data.get("subtitle_lang") or ex.get("subtitle_lang")
            sub_src = data.get("subtitle_source") if data.get("subtitle_path") else ex.get("subtitle_source", "none")

            conn.execute(
                """
                UPDATE media_items SET
                    source_type = ?,
                    torbox_kind = COALESCE(?, torbox_kind),
                    torbox_item_id = COALESCE(?, torbox_item_id),
                    torbox_file_id = COALESCE(?, torbox_file_id),
                    parent_name = COALESCE(?, parent_name),
                    file_name = ?,
                    file_path = COALESCE(?, file_path),
                    stream_url = COALESCE(?, stream_url),
                    file_size = CASE WHEN ? > 0 THEN ? ELSE file_size END,
                    code_id = ?,
                    title = ?,
                    normalized_title = ?,
                    series_title = ?,
                    original_title = ?,
                    year = ?,
                    release_date = ?,
                    runtime = ?,
                    studio = ?,
                    director = ?,
                    plot = ?,
                    content_category = ?,
                    season_num = ?,
                    episode_num = ?,
                    tmdb_id = ?,
                    anilist_id = ?,
                    is_adult = ?,
                    has_metadata = ?,
                    metadata_source = ?,
                    poster_url = ?,
                    local_poster_path = ?,
                    samples_json = ?,
                    actresses_json = ?,
                    genres_json = ?,
                    cast_json = ?,
                    age_rating = ?,
                    trailer_key = ?,
                    trailer_name = ?,
                    rating = ?,
                    has_subtitle = ?,
                    subtitle_path = ?,
                    subtitle_lang = ?,
                    subtitle_source = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    data.get("source_type", ex["source_type"]),
                    data.get("torbox_kind"),
                    data.get("torbox_item_id"),
                    data.get("torbox_file_id"),
                    data.get("parent_name"),
                    data.get("file_name", ex["file_name"]),
                    data.get("file_path"),
                    data.get("stream_url"),
                    int(data.get("file_size") or 0),
                    int(data.get("file_size") or 0),
                    code_id,
                    title,
                    normalized_title_val,
                    series_title,
                    original_title,
                    year,
                    release_date,
                    int(runtime or 0),
                    studio,
                    director,
                    plot,
                    content_category,
                    season_num,
                    episode_num,
                    tmdb_id,
                    anilist_id,
                    is_adult,
                    has_metadata,
                    metadata_source,
                    poster_url,
                    local_poster_path,
                    samples_json,
                    actresses_json,
                    genres_json,
                    cast_json,
                    age_rating,
                    trailer_key,
                    trailer_name,
                    float(rating or 0.0),
                    has_sub,
                    sub_path,
                    sub_lang,
                    sub_src,
                    now,
                    ex["id"],
                ),
            )
            consolidate_series_groups(conn)
            if bool(data.get("_force_meta")) or (not int(ex.get("has_metadata") or 0) and int(data.get("has_metadata") or 0)):
                lookup = data.get("_lookup") or {}
                lookup_status = lookup.get("status")
                has_metadata = bool(int(data.get("has_metadata") or 0))
                unavailable = lookup_status in ("provider_unavailable", "rate_limited")
                event_status = "completed" if has_metadata else ("failed" if unavailable else "missing")
                if has_metadata:
                    event_message = "Metadata updated successfully."
                elif unavailable:
                    event_message = "Metadata provider was unavailable; retry later."
                elif str(content_category or "").strip().lower() in SOURCE_SUPPLIED_CATEGORIES:
                    event_message = _source_supplied_metadata_message(
                        str(content_category or "").strip().lower()
                    )
                elif lookup_status in ("classified", "kept"):
                    # A local classifier verdict or kept source category, not a
                    # provider query; do not report it as a provider no-match.
                    event_message = "Metadata not available yet."
                else:
                    event_message = "Provider found no metadata."
                record_media_process_event(
                    int(ex["id"]), "metadata", event_status, event_message,
                    source=(lookup.get("provider") if unavailable else data.get("metadata_source")) or "", conn=conn,
                )
            if own_conn:
                conn.commit()
            return int(ex["id"])

        cat_insert = data.get("content_category") or "uncategorized"
        if cat_insert not in VALID_CATEGORIES:
            cat_insert = "uncategorized"

        title_ins = data.get("title") or data["file_name"]
        norm_title_ins = (data.get("normalized_title") or "").strip() or None
        series_title_ins = data.get("series_title") or derive_series_title(title_ins)

        cur = conn.execute(
            """
            INSERT INTO media_items (
                unique_key, source_type, torbox_kind, torbox_item_id, torbox_file_id,
                parent_name, file_name, file_path, stream_url, file_size, code_id, title, normalized_title, series_title, original_title,
                year, release_date, runtime, studio, director, plot, content_category,
                season_num, episode_num, tmdb_id, anilist_id, is_adult, has_metadata, metadata_source,
                poster_url, local_poster_path, samples_json, actresses_json, genres_json,
                cast_json, age_rating, trailer_key, trailer_name,
                rating, rating_star, is_watched, has_subtitle, subtitle_path, subtitle_lang,
                subtitle_source, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, ?, ?, ?)
            """,
            (
                unique_key,
                data.get("source_type", "cloud"),
                data.get("torbox_kind"),
                data.get("torbox_item_id"),
                data.get("torbox_file_id"),
                data.get("parent_name"),
                data["file_name"],
                data.get("file_path"),
                data.get("stream_url"),
                int(data.get("file_size") or 0),
                data.get("code_id"),
                title_ins,
                norm_title_ins,
                series_title_ins,
                data.get("original_title"),
                data.get("year"),
                data.get("release_date"),
                int(data.get("runtime") or 0),
                data.get("studio"),
                data.get("director"),
                data.get("plot"),
                cat_insert,
                data.get("season_num"),
                data.get("episode_num"),
                data.get("tmdb_id"),
                data.get("anilist_id"),
                int(
                    data.get("is_adult")
                    if data.get("is_adult") is not None
                    else cat_insert in ("jav", "english_adult", "indo")
                ),
                int(data.get("has_metadata", 0)),
                data.get("metadata_source", "none"),
                data.get("poster_url"),
                data.get("local_poster_path"),
                json.dumps(data.get("samples", [])),
                json.dumps(data.get("actresses", [])),
                json.dumps(data.get("genres", [])),
                json.dumps(data.get("cast", [])),
                data.get("age_rating"),
                data.get("trailer_key"),
                data.get("trailer_name"),
                float(data.get("rating") or 0.0),
                int(data.get("has_subtitle", 0)),
                data.get("subtitle_path"),
                data.get("subtitle_lang"),
                data.get("subtitle_source", "none"),
                now,
                now,
            ),
        )
        new_id = int(cur.lastrowid)
        source_type = data.get("source_type", "cloud")
        source_label = "TorBox Cloud" if source_type == "cloud" else "local file"
        record_media_process_event(new_id, "download", "completed", f"Media available from {source_label}.", source=source_type, conn=conn)
        record_media_process_event(new_id, "auto_add", "completed", "Item added to Library.", source=source_type, conn=conn)
        if int(data.get("has_metadata") or 0):
            record_media_process_event(new_id, "metadata", "completed", "Source metadata saved during auto-add.", source=data.get("metadata_source") or "", conn=conn)
        else:
            record_media_process_event(new_id, "metadata", "missing", "Metadata not available during auto-add.", source=data.get("metadata_source") or "", conn=conn)
        consolidate_series_groups(conn)
        if own_conn:
            conn.commit()
        return new_id
    finally:
        if own_conn:
            conn.close()


def get_catalog_identifier_ref(namespace: str, value: str) -> Optional[Dict[str, Any]]:
    """Read-only exact lookup of a durable catalog identity by namespace and value."""
    ns = str(namespace or "").strip()
    val = str(value or "").strip()
    if not ns or not val:
        return None
    try:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT catalog_item_id, namespace, value FROM catalog_identifiers "
                "WHERE namespace = ? AND value = ? ORDER BY id LIMIT 1",
                (ns, val),
            ).fetchone()
            if not row:
                return None
            return {
                "catalog_item_id": int(row["catalog_item_id"]),
                "namespace": str(row["namespace"]),
                "value": str(row["value"]),
            }
    except sqlite3.OperationalError as exc:
        # Older databases without catalog tables still render media detail.
        if "no such table" in str(exc).lower():
            return None
        raise


def get_media_item(media_id: int) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM media_items WHERE id = ?", (media_id,)).fetchone()
        if not row:
            return None
        pl_map = _get_media_playlist_map(conn)
    return serialize_row(row, pl_map)


def get_media_item_by_unique_key(unique_key: str) -> Optional[Dict[str, Any]]:
    """Look up a media row by its stable import key (used by /stream redirects)."""
    key = str(unique_key or "").strip()
    if not key:
        return None
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM media_items WHERE unique_key = ?", (key,)).fetchone()
        if not row:
            return None
        pl_map = _get_media_playlist_map(conn)
    return serialize_row(row, pl_map)


def record_library_search(keyword: str, source: str = "library") -> None:
    clean = " ".join(str(keyword or "").split())[:160]
    if len(clean) < 2:
        return
    key = clean.casefold()
    now = datetime.now().isoformat(timespec="seconds")
    source_key = " ".join(str(source or "library").split())[:32] or "library"
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO library_search_history
               (keyword_key, keyword, search_count, first_searched_at, last_searched_at, last_source)
               VALUES (?, ?, 1, ?, ?, ?)
               ON CONFLICT(keyword_key) DO UPDATE SET
                 keyword=excluded.keyword,
                 search_count=library_search_history.search_count + 1,
                 last_searched_at=excluded.last_searched_at,
                 last_source=excluded.last_source""",
            (key, clean, now, now, source_key),
        )
        conn.commit()


def get_library_search_history(limit: int = 50) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(50, int(limit or 50)))
    with get_connection() as conn:
        rows = conn.execute(
            """SELECT keyword, search_count, first_searched_at, last_searched_at, last_source
               FROM library_search_history
               ORDER BY search_count DESC, last_searched_at DESC, keyword COLLATE NOCASE ASC
               LIMIT ?""",
            (safe_limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def clear_library_search_history() -> int:
    with get_connection() as conn:
        row = conn.execute("SELECT COUNT(*) AS total FROM library_search_history").fetchone()
        conn.execute("DELETE FROM library_search_history")
        conn.commit()
    return int(row["total"] or 0) if row else 0


def verify_subtitle_files() -> int:
    cleared = 0
    with get_connection() as conn:
        rows = conn.execute("SELECT id, subtitle_path FROM media_items WHERE has_subtitle = 1").fetchall()
        for r in rows:
            sp = r["subtitle_path"] or ""
            if sp.startswith("embedded://"):
                continue
            if not sp or not os.path.isfile(sp) or os.path.getsize(sp) < 20:
                conn.execute(
                    """
                    UPDATE media_items SET
                        has_subtitle = 0,
                        subtitle_path = NULL,
                        subtitle_lang = NULL,
                        subtitle_source = 'none'
                    WHERE id = ?
                    """,
                    (r["id"],),
                )
                cleared += 1
        conn.commit()
    return cleared


VALID_MEDIA_SORTS = {
    "newest", "oldest", "title_asc", "title_desc", "year_desc", "year_asc",
    "rating_desc", "rating_asc", "star_desc", "size_desc",
    "runtime_desc", "runtime_asc", "metadata_desc",
}
VALID_MEDIA_METADATA = {"all", "complete", "incomplete", "poster", "no_poster"}
VALID_GENRE_MODES = {"or", "and"}


def _build_media_item_filters(
    search: str = "",
    source: str = "all",
    meta_status: str = "all",
    sub_status: str = "all",
    category: str = "all",
    watched_status: str = "all",
    genre: str = "",
    genre_mode: str = "or",
    playlist_scope: str = "all",
    only_unassigned: bool = False,
    missing_subtitle_only: bool = False,
    classification_status: str = "all",
    year_from: int = 0,
    year_to: int = 0,
    rating_min: float = 0.0,
    director: str = "",
    cast: str = "",
    duration_min: int = 0,
    duration_max: int = 0,
    metadata: str = "all",
) -> Tuple[List[str], List[Any]]:
    """Shared WHERE clause builder so list queries and counts never drift apart.

    ``duration_min``/``duration_max`` are in **minutes** (matching the
    ``runtime`` column), not seconds.
    """
    clauses = ["1=1"]
    params: List[Any] = []

    effective_scope = "unassigned" if only_unassigned else playlist_scope
    if effective_scope == "unassigned":
        clauses.append("id NOT IN (SELECT media_id FROM playlist_items)")
    elif effective_scope == "assigned":
        clauses.append("id IN (SELECT media_id FROM playlist_items)")

    if missing_subtitle_only:
        clauses.append("(has_subtitle = 0 OR subtitle_path IS NULL OR subtitle_path = '')")

    if search:
        like = f"%{search.strip()}%"
        clauses.append(
            "(title LIKE ? OR series_title LIKE ? OR original_title LIKE ? OR code_id LIKE ?"
            " OR file_name LIKE ? OR parent_name LIKE ? OR actresses_json LIKE ? OR cast_json LIKE ?"
            " OR director LIKE ? OR studio LIKE ? OR genres_json LIKE ?)"
        )
        params.extend([like] * 11)

    # Genre multi-select with OR/AND.  Legacy single-value callers keep working
    # because a single term under "or" reduces to the same substring match.
    genre_terms = [g.strip() for g in (genre or "").split(",") if g.strip()]
    if genre_terms:
        like_terms = [f"%{g}%" for g in genre_terms]
        if genre_mode == "and":
            genre_clause = " AND ".join("genres_json LIKE ?" for _ in genre_terms)
        else:
            genre_clause = " OR ".join("genres_json LIKE ?" for _ in genre_terms)
        clauses.append(f"({genre_clause})")
        params.extend(like_terms)

    if source in ("cloud", "local"):
        clauses.append("source_type = ?")
        params.append(source)

    if meta_status == "has":
        clauses.append("has_metadata = 1")
    elif meta_status == "missing":
        clauses.append("has_metadata = 0")

    if sub_status == "has":
        clauses.append("has_subtitle = 1")
    elif sub_status == "missing":
        clauses.append("has_subtitle = 0")

    # The "indo" category groups ``indo`` and ``indo_movie`` together so the
    # Your Videos sidebar entry matches both at once.
    if category == "indo":
        clauses.append("content_category IN ('indo', 'indo_movie')")
    elif category in VALID_CATEGORIES:
        clauses.append("content_category = ?")
        params.append(category)

    if watched_status == "watched":
        clauses.append("is_watched = 1")
    elif watched_status == "unwatched":
        clauses.append("is_watched = 0")
    elif watched_status == "in_progress":
        clauses.append(
            "is_watched = 0 AND COALESCE(watch_position_sec, 0) > 0 "
            "AND COALESCE(watch_duration_sec, 0) > 0"
        )

    if classification_status in VALID_CLASSIFICATION_STATUSES:
        clauses.append("classification_status = ?")
        params.append(classification_status)

    if year_from:
        clauses.append("year >= ?")
        params.append(int(year_from))
    if year_to:
        clauses.append("year <= ?")
        params.append(int(year_to))
    if rating_min:
        clauses.append("COALESCE(rating, 0) >= ?")
        params.append(float(rating_min))
    if duration_min:
        clauses.append("COALESCE(runtime, 0) >= ?")
        params.append(int(duration_min))
    if duration_max:
        clauses.append("COALESCE(runtime, 0) <= ?")
        params.append(int(duration_max))
    if director.strip():
        clauses.append("director <> '' AND director LIKE ?")
        params.append(f"%{director.strip()}%")
    if cast.strip():
        clauses.append("(actresses_json LIKE ? OR cast_json LIKE ?)")
        like_cast = f"%{cast.strip()}%"
        params.extend([like_cast, like_cast])

    if metadata == "complete":
        clauses.append(
            "has_metadata = 1 AND plot <> '' AND director <> '' "
            "AND genres_json NOT IN ('[]', '') AND runtime > 0 "
            "AND COALESCE(local_poster_path, '') <> ''"
        )
    elif metadata == "incomplete":
        clauses.append(
            "NOT (has_metadata = 1 AND plot <> '' AND director <> '' "
            "AND genres_json NOT IN ('[]', '') AND runtime > 0 "
            "AND COALESCE(local_poster_path, '') <> '')"
        )
    elif metadata == "poster":
        clauses.append("COALESCE(local_poster_path, '') <> ''")
    elif metadata == "no_poster":
        clauses.append("COALESCE(local_poster_path, '') = ''")

    return clauses, params


def query_media_items(
    search: str = "",
    source: str = "all",
    meta_status: str = "all",
    sub_status: str = "all",
    category: str = "all",
    watched_status: str = "all",
    genre: str = "",
    genre_mode: str = "or",
    sort_by: str = "newest",
    playlist_scope: str = "all",
    only_unassigned: bool = False,
    needs_enrichment: bool = False,
    missing_subtitle_only: bool = False,
    classification_status: str = "all",
    year_from: int = 0,
    year_to: int = 0,
    rating_min: float = 0.0,
    director: str = "",
    cast: str = "",
    duration_min: int = 0,
    duration_max: int = 0,
    metadata: str = "all",
    limit: Optional[int] = None,
    offset: int = 0,
) -> List[Dict[str, Any]]:
    """Return media rows; pass ``limit`` to page the result set.

    ``needs_enrichment`` filters in Python, so pagination is applied after that
    filter to keep each page full instead of returning SQL-limited short pages.
    """
    clauses, params = _build_media_item_filters(
        search=search,
        source=source,
        meta_status=meta_status,
        sub_status=sub_status,
        category=category,
        watched_status=watched_status,
        genre=genre,
        genre_mode=genre_mode,
        playlist_scope=playlist_scope,
        only_unassigned=only_unassigned,
        missing_subtitle_only=missing_subtitle_only,
        classification_status=classification_status,
        year_from=year_from,
        year_to=year_to,
        rating_min=rating_min,
        director=director,
        cast=cast,
        duration_min=duration_min,
        duration_max=duration_max,
        metadata=metadata,
    )

    sort_map = {
        "newest": "updated_at DESC, id DESC",
        "oldest": "updated_at ASC, id ASC",
        "title_asc": "COALESCE(series_title, title) COLLATE NOCASE ASC, COALESCE(season_num, 1) ASC, COALESCE(episode_num, 0) ASC, title COLLATE NOCASE ASC",
        "title_desc": "COALESCE(series_title, title) COLLATE NOCASE DESC, title COLLATE NOCASE DESC",
        "year_desc": "COALESCE(year, 0) DESC, title COLLATE NOCASE ASC",
        "year_asc": "COALESCE(year, 0) ASC, title COLLATE NOCASE ASC",
        "rating_desc": "COALESCE(rating, 0) DESC, COALESCE(rating_star, 0) DESC, title COLLATE NOCASE ASC",
        "rating_asc": "COALESCE(rating, 0) ASC, title COLLATE NOCASE ASC",
        "star_desc": "COALESCE(rating_star, 0) DESC, COALESCE(rating, 0) DESC",
        "size_desc": "COALESCE(file_size, 0) DESC, id DESC",
        "runtime_desc": "COALESCE(runtime, 0) DESC, id DESC",
        "runtime_asc": "COALESCE(runtime, 0) ASC, id ASC",
        "metadata_desc": (
            "((has_metadata = 1) + (COALESCE(plot, '') <> '') + (COALESCE(director, '') <> '') "
            "+ (COALESCE(genres_json, '') NOT IN ('', '[]')) + (COALESCE(runtime, 0) > 0) "
            "+ (COALESCE(local_poster_path, '') <> '')) DESC, COALESCE(rating, 0) DESC, "
            "title COLLATE NOCASE ASC"
        ),
    }
    order_clause = sort_map.get(sort_by, "updated_at DESC, id DESC")

    page_size = None
    if limit is not None:
        page_size = max(0, int(limit))
    page_offset = max(0, int(offset or 0))
    apply_sql_window = page_size is not None and not needs_enrichment

    sql = f"""
        SELECT * FROM media_items
        WHERE {' AND '.join(clauses)}
        ORDER BY {order_clause}
    """
    sql_params = list(params)
    if apply_sql_window:
        sql += " LIMIT ? OFFSET ?"
        sql_params.extend([page_size, page_offset])

    with get_connection() as conn:
        rows = conn.execute(sql, sql_params).fetchall()
        pl_map = _get_media_playlist_map(conn)

    items = [serialize_row(r, pl_map) for r in rows]
    if needs_enrichment:
        items = [
            it
            for it in items
            if it.get("has_metadata") != 1
            or it.get("content_category") == "uncategorized"
            or (not it.get("has_poster") and not int(it.get("poster_is_manual") or 0))
            or int(it.get("runtime") or 0) <= 0
        ]
        if page_size is not None:
            items = items[page_offset:page_offset + page_size]
    return items


def count_media_items(
    search: str = "",
    source: str = "all",
    meta_status: str = "all",
    sub_status: str = "all",
    category: str = "all",
    watched_status: str = "all",
    genre: str = "",
    genre_mode: str = "or",
    playlist_scope: str = "all",
    only_unassigned: bool = False,
    missing_subtitle_only: bool = False,
    classification_status: str = "all",
    year_from: int = 0,
    year_to: int = 0,
    rating_min: float = 0.0,
    director: str = "",
    cast: str = "",
    duration_min: int = 0,
    duration_max: int = 0,
    metadata: str = "all",
) -> int:
    """Count media rows matching the same filters used by ``query_media_items``."""
    clauses, params = _build_media_item_filters(
        search=search,
        source=source,
        meta_status=meta_status,
        sub_status=sub_status,
        category=category,
        watched_status=watched_status,
        genre=genre,
        genre_mode=genre_mode,
        playlist_scope=playlist_scope,
        only_unassigned=only_unassigned,
        missing_subtitle_only=missing_subtitle_only,
        classification_status=classification_status,
        year_from=year_from,
        year_to=year_to,
        rating_min=rating_min,
        director=director,
        cast=cast,
        duration_min=duration_min,
        duration_max=duration_max,
        metadata=metadata,
    )
    sql = f"SELECT COUNT(*) FROM media_items WHERE {' AND '.join(clauses)}"
    with get_connection() as conn:
        row = conn.execute(sql, params).fetchone()
    return int(row[0] if row else 0)


def get_media_person_facets(
    category: str = "all", limit: Optional[int] = None
) -> Dict[str, List[Dict[str, Any]]]:
    """Unique director/cast names and their catalog row counts for Library hints.

    Cast merges TMDb objects in ``cast_json`` with legacy plain strings in
    ``actresses_json``. Names are de-duplicated case-insensitively per row, so a
    title never counts the same person twice, and oversized/blank values are
    dropped to match the browser-side suggestion rules.

    ``limit`` keeps only the most frequent names per list, with ties broken by
    name, so a category with hundreds of one-off cast can return a small
    payload. The kept names stay in the same alphabetical order as the
    unlimited payload; the Library autocomplete ranks them again by count.
    """
    clauses, params = _build_media_item_filters(
        category=str(category or "all"), playlist_scope="all"
    )
    sql = (
        "SELECT director, cast_json, actresses_json FROM media_items "
        f"WHERE {' AND '.join(clauses)} ORDER BY id"
    )
    with get_connection() as conn:
        rows = conn.execute(sql, params).fetchall()

    directors: Dict[str, Dict[str, Any]] = {}
    cast_people: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        _add_person_facet(directors, row[0])
        row_seen = set()
        for raw in (row[1], row[2]):
            entries = _safe_json_loads(raw, [])
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if isinstance(entry, str):
                    name = entry
                elif isinstance(entry, dict):
                    name = entry.get("name")
                else:
                    continue
                _add_person_facet(cast_people, name, row_seen)
    return {
        "director": _facet_people(directors, limit),
        "cast": _facet_people(cast_people, limit),
    }


def _add_person_facet(
    bucket: Dict[str, Dict[str, Any]], raw: Any, seen: Optional[set] = None
) -> None:
    name = str(raw or "").strip()
    if not name or len(name) > 120:
        return
    key = name.casefold()
    if seen is not None:
        if key in seen:
            return
        seen.add(key)
    entry = bucket.get(key)
    if entry is None:
        bucket[key] = {"name": name, "count": 1}
    else:
        entry["count"] += 1


def _facet_people(
    bucket: Dict[str, Dict[str, Any]], limit: Optional[int] = None
) -> List[Dict[str, Any]]:
    entries = sorted(
        bucket.values(), key=lambda entry: (entry["name"].casefold(), entry["name"])
    )
    if limit is None or limit >= len(entries):
        return entries
    if limit <= 0:
        return []
    kept = sorted(
        entries,
        key=lambda entry: (-entry["count"], entry["name"].casefold(), entry["name"]),
    )[:limit]
    return sorted(
        kept, key=lambda entry: (entry["name"].casefold(), entry["name"])
    )


def query_media_items_for_recommendations(
    category: str = "", *, limit: int = 2000
) -> List[Dict[str, Any]]:
    """Read-only Library rows used by the local recommendation engine.

    Returns fully serialized rows (parsed genres/cast, poster flags) without
    touching the playlist join or any filter builder, so a recommendation read
    can never mutate a row or start an enrichment pass.
    """
    sql = "SELECT * FROM media_items"
    params: List[Any] = []
    if category:
        sql += " WHERE content_category = ?"
        params.append(str(category))
    sql += " ORDER BY id ASC"
    if limit is not None:
        sql += " LIMIT ?"
        params.append(max(0, int(limit)))
    with get_connection() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [serialize_row(row) for row in rows]


def get_media_items_by_ids(media_ids: List[int]) -> List[Dict[str, Any]]:
    """Fetch serialized rows for a bounded id list while preserving input order."""
    clean: List[int] = []
    seen = set()
    for value in media_ids or []:
        try:
            mid = int(value)
        except (TypeError, ValueError):
            continue
        if mid <= 0 or mid in seen:
            continue
        seen.add(mid)
        clean.append(mid)
    if not clean:
        return []
    placeholders = ",".join("?" for _ in clean)
    with get_connection() as conn:
        rows = conn.execute(
            f"SELECT * FROM media_items WHERE id IN ({placeholders})", clean
        ).fetchall()
        pl_map = _get_media_playlist_map(conn)
    by_id = {int(row["id"]): serialize_row(row, pl_map) for row in rows}
    return [by_id[mid] for mid in clean if mid in by_id]


def update_media_series_title(media_id: int, series_title: str) -> bool:
    """Set the grouping title only; episode title and manual metadata stay intact."""
    clean = " ".join(str(series_title or "").split()).strip()
    if not clean:
        return False
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE media_items SET series_title = ?, updated_at = ? WHERE id = ?",
            (clean, now, int(media_id)),
        )
        conn.commit()
        return cur.rowcount > 0


def update_media_series_assignment(
    media_id: int,
    series_title: str,
    content_category: Optional[str] = None,
    tmdb_id: Any = None,
    anilist_id: Any = None,
) -> bool:
    """Move one row to a series group and align its provider identity.

    ``tmdb_id``/``anilist_id`` are written as given (``None`` clears them) so
    merge/split can intentionally switch between provider-keyed and
    title-keyed identities without touching episode title or manual metadata.
    """
    clean = " ".join(str(series_title or "").split()).strip()
    if not clean:
        return False
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        if content_category:
            cur = conn.execute(
                "UPDATE media_items SET series_title = ?, content_category = ?,"
                " tmdb_id = ?, anilist_id = ?, updated_at = ? WHERE id = ?",
                (clean, str(content_category), tmdb_id, anilist_id, now, int(media_id)),
            )
        else:
            cur = conn.execute(
                "UPDATE media_items SET series_title = ?, tmdb_id = ?, anilist_id = ?,"
                " updated_at = ? WHERE id = ?",
                (clean, tmdb_id, anilist_id, now, int(media_id)),
            )
        conn.commit()
        return cur.rowcount > 0


def update_media_provider_id(media_id: int, provider: str, provider_id: Any) -> bool:
    """Set one provider ID column (``tmdb_id``/``anilist_id``) on a media row."""
    column = {"tmdb": "tmdb_id", "tmdb_id": "tmdb_id", "anilist": "anilist_id", "anilist_id": "anilist_id"}.get(
        str(provider or "").strip().lower()
    )
    if not column:
        raise ValueError("Unsupported series provider.")
    try:
        number = int(provider_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("provider_id must be a positive integer.") from exc
    if number <= 0:
        raise ValueError("provider_id must be a positive integer.")
    other_column = "anilist_id" if column == "tmdb_id" else "tmdb_id"
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        cur = conn.execute(
            f"UPDATE media_items SET {column} = ?, {other_column} = NULL, updated_at = ? WHERE id = ?",
            (number, now, int(media_id)),
        )
        conn.commit()
        return cur.rowcount > 0


def clear_media_grouping(media_id: int) -> bool:
    """Clear series grouping fields without deleting the media row or file."""
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE media_items SET series_title = NULL, season_num = NULL,"
            " episode_num = NULL, updated_at = ? WHERE id = ?",
            (now, int(media_id)),
        )
        conn.commit()
        return cur.rowcount > 0


def update_media_manual(media_id: int, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    now = datetime.now().isoformat(timespec="seconds")
    cat = payload.get("content_category") or "general_movie"
    if cat not in VALID_CATEGORIES:
        cat = "general_movie"
    is_adult = 1 if cat in ("jav", "english_adult", "indo") else 0
    year_val = int(payload["year"]) if str(payload.get("year") or "").strip().isdigit() else None
    runtime_raw = str(payload.get("runtime") or "").strip()
    runtime_val = int(runtime_raw) if runtime_raw.isdigit() else 0
    title_val = (payload.get("title") or "").strip() or "Untitled"
    series_title_val = (payload.get("series_title") or "").strip() or derive_series_title(title_val)

    # Use the series title for episodic catalogues and the media title for films/adult titles.
    metadata_search_title = (
        series_title_val if cat in ("tv_show", "anime", "donghua") else title_val
    )

    season_raw = str(payload.get("season_num") if payload.get("season_num") is not None else "").strip()
    season_val = int(season_raw) if season_raw.isdigit() else None
    ep_raw = str(payload.get("episode_num") if payload.get("episode_num") is not None else "").strip()
    ep_val = int(ep_raw) if ep_raw.isdigit() else None

    with get_connection() as conn:
        conn.execute(
            """UPDATE media_items SET
                title = ?,
                series_title = ?,
                normalized_title = ?,
                title_is_manual = 1,
                code_id = ?,
                content_category = ?,
                season_num = COALESCE(?, season_num),
                episode_num = COALESCE(?, episode_num),
                is_adult = ?,
                year = ?,
                runtime = ?,
                studio = ?,
                plot = ?,
                has_metadata = 1,
                metadata_source = 'manual',
                updated_at = ?
            WHERE id = ?
            """,
            (
                title_val,
                series_title_val,
                metadata_search_title,
                (payload.get("code_id") or "").strip() or None,
                cat,
                season_val,
                ep_val,
                is_adult,
                year_val,
                runtime_val,
                (payload.get("studio") or "").strip() or None,
                (payload.get("plot") or "").strip() or None,
                now,
                media_id,
            ),
        )
        conn.commit()
    return get_media_item(media_id)


def update_media_watched(media_id: int, is_watched: int) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        conn.execute(
            "UPDATE media_items SET is_watched = ?, updated_at = ? WHERE id = ?",
            (1 if int(is_watched) else 0, now, media_id),
        )
        conn.commit()


def update_media_rating(media_id: int, rating_star: int) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    star = max(0, min(5, int(rating_star)))
    with get_connection() as conn:
        conn.execute(
            "UPDATE media_items SET rating_star = ?, updated_at = ? WHERE id = ?",
            (star, now, media_id),
        )
        conn.commit()


def update_media_subtitle(media_id: int, sub_path: str, sub_lang: str, sub_source: str) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    # Fase 11.11: a forced-only path still counts as a player track, but it is
    # not "this language has subtitles", so `has_subtitle` stays honest.
    forced_only = ".forced." in str(sub_path or "").lower()
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE media_items SET
                has_subtitle = ?,
                subtitle_path = ?,
                subtitle_lang = ?,
                subtitle_source = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (0 if forced_only else 1, sub_path, sub_lang, sub_source, now, media_id),
        )
        normalized_lang = str(sub_lang or "en").lower()
        record_media_process_event(
            media_id, "subtitle", "completed",
            f"Subtitle {normalized_lang.upper()} available.", source=sub_source,
            language=normalized_lang, conn=conn,
        )
        conn.commit()



def migrate_torbox_import_hint_schema(conn: Optional[sqlite3.Connection] = None) -> None:
    """Add the metadata JSON column used by Roxxy-to-TorBox import hints."""
    own_conn = conn is None
    if own_conn:
        conn = get_connection()
    savepoint = "tbh_torbox_hint_metadata_migration"
    try:
        conn.execute(f"SAVEPOINT {savepoint}")
        columns = {
            r["name"] for r in conn.execute("PRAGMA table_info(torbox_import_hints)").fetchall()
        }
        if "metadata_json" not in columns:
            conn.execute(
                "ALTER TABLE torbox_import_hints ADD COLUMN metadata_json TEXT NOT NULL DEFAULT '{}'"
            )
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations(migration_id,applied_at) VALUES(?,?)",
            (TORBOX_HINT_MIGRATION_ID, datetime.now().isoformat(timespec="seconds")),
        )
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        if own_conn:
            conn.commit()
    except Exception:
        conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        raise
    finally:
        if own_conn:
            conn.close()


def migrate_rich_detail_schema(conn: Optional[sqlite3.Connection] = None) -> None:
    """Add optional rich-detail columns (cast, age rating, trailer) to media_items.

    All columns are nullable so existing rows keep rendering unchanged; no
    data is rewritten and the migration is idempotent.
    """
    own_conn = conn is None
    if own_conn:
        conn = get_connection()
    savepoint = "tbh_rich_detail_migration"
    try:
        conn.execute(f"SAVEPOINT {savepoint}")
        columns = {r["name"] for r in conn.execute("PRAGMA table_info(media_items)").fetchall()}
        additions = [
            ("cast_json", "TEXT DEFAULT '[]'"),
            ("age_rating", "TEXT"),
            ("trailer_key", "TEXT"),
            ("trailer_name", "TEXT"),
        ]
        for name, declaration in additions:
            if name not in columns:
                conn.execute(f"ALTER TABLE media_items ADD COLUMN {name} {declaration}")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations(migration_id,applied_at) VALUES(?,?)",
            (RICH_DETAIL_MIGRATION_ID, datetime.now().isoformat(timespec="seconds")),
        )
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        if own_conn:
            conn.commit()
    except Exception:
        conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        raise
    finally:
        if own_conn:
            conn.close()


def migrate_curated_films_schema(conn: Optional[sqlite3.Connection] = None) -> None:
    """Create the curated-films feed tables for the Film Kurasi Discovery tab.

    Two tables, both additive and idempotent:

    * ``curated_films`` - one row per movie scraped/parsed from a curated source
      site (Letterboxd, taste.io, Rotten Tomatoes, thelordofporn, film-adult).
      Metadata (cover, director, actors, actresses, age rating, rating, genre)
      is kept so the row can be used to resolve a download without re-scraping.
    * ``curated_feed_state`` - one row per sub-category holding the last build
      timestamp and the provider status, so the on-demand builder can decide
      whether the cached feed is still fresh (TTL) without touching the network.
    """
    own_conn = conn is None
    if own_conn:
        conn = get_connection()
    savepoint = "tbh_curated_films_migration"
    try:
        conn.execute(f"SAVEPOINT {savepoint}")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS curated_films (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                film_key TEXT NOT NULL UNIQUE,
                sub_category TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT '',
                source_url TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL,
                year INTEGER DEFAULT 0,
                rank INTEGER DEFAULT 0,
                poster_url TEXT DEFAULT '',
                overview TEXT DEFAULT '',
                director TEXT DEFAULT '',
                cast_json TEXT NOT NULL DEFAULT '[]',
                actresses_json TEXT NOT NULL DEFAULT '[]',
                genres_json TEXT NOT NULL DEFAULT '[]',
                rating REAL DEFAULT 0.0,
                rating_source TEXT DEFAULT '',
                age_rating TEXT DEFAULT '',
                duration_sec INTEGER DEFAULT 0,
                media_type TEXT NOT NULL DEFAULT 'movie',
                category TEXT NOT NULL DEFAULT 'general_movie',
                metadata_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_curated_films_sub "
            "ON curated_films(sub_category, rank, title)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_curated_films_source "
            "ON curated_films(source, updated_at)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS curated_feed_state (
                sub_category TEXT PRIMARY KEY,
                provider_status TEXT NOT NULL DEFAULT '{}',
                item_count INTEGER NOT NULL DEFAULT 0,
                built_at TEXT,
                last_error TEXT DEFAULT '',
                crawl_page INTEGER NOT NULL DEFAULT 0,
                crawl_total_pages INTEGER NOT NULL DEFAULT 0,
                crawl_complete INTEGER NOT NULL DEFAULT 0,
                crawl_note TEXT DEFAULT ''
            )"""
        )
        # Additive upgrade for databases created before the incremental crawl
        # cursor existed: a paged source (film-adult movies, 400+ pages) is
        # crawled page by page, so its position must survive restarts.
        state_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(curated_feed_state)").fetchall()
        }
        for name, declaration in (
            ("crawl_page", "INTEGER NOT NULL DEFAULT 0"),
            ("crawl_total_pages", "INTEGER NOT NULL DEFAULT 0"),
            ("crawl_complete", "INTEGER NOT NULL DEFAULT 0"),
            ("crawl_note", "TEXT DEFAULT ''"),
        ):
            if name not in state_cols:
                conn.execute(f"ALTER TABLE curated_feed_state ADD COLUMN {name} {declaration}")
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations(migration_id,applied_at) VALUES(?,?)",
            (CURATED_FILMS_MIGRATION_ID, datetime.now().isoformat(timespec="seconds")),
        )
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        if own_conn:
            conn.commit()
    except Exception:
        conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        raise
    finally:
        if own_conn:
            conn.close()


def migrate_ds_catalog_schema(conn: Optional[sqlite3.Connection] = None) -> None:
    """Create the DrunkenSlug Finder catalogue tables (additive, idempotent).

    Two tables, both additive and idempotent:

    * ``ds_catalog_items`` - one row per release per registry site. Rows keep
      only the opaque release hash and derive the public details/cover URL from
      it, so the Adults Media Finder can render real release art from its own
      database without spending a DrunkenSlug API call on every page view.
      Syncs only append/refresh rows; old releases are never deleted.
    * ``ds_catalog_state`` - one row per site holding the first-sync date
      (``created_at``), the last sync timestamp, row count and last error, so the
      UI can show when the catalogue was created and refreshed.
    """
    own_conn = conn is None
    if own_conn:
        conn = get_connection()
    savepoint = "tbh_ds_catalog_migration"
    try:
        conn.execute(f"SAVEPOINT {savepoint}")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS ds_catalog_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                site_id TEXT NOT NULL,
                guid TEXT NOT NULL,
                title TEXT NOT NULL,
                release_url TEXT NOT NULL DEFAULT '',
                cover_url TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT '',
                size_bytes INTEGER NOT NULL DEFAULT 0,
                published TEXT NOT NULL DEFAULT '',
                grabs INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(site_id, guid)
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ds_catalog_site "
            "ON ds_catalog_items(site_id, published DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ds_catalog_guid "
            "ON ds_catalog_items(guid)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS ds_catalog_state (
                site_id TEXT PRIMARY KEY,
                item_count INTEGER NOT NULL DEFAULT 0,
                last_sync_at TEXT,
                last_error TEXT DEFAULT '',
                pages_fetched INTEGER NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT ''
            )"""
        )
        state_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(ds_catalog_state)").fetchall()
        }
        if "created_at" not in state_cols:
            conn.execute(
                "ALTER TABLE ds_catalog_state ADD COLUMN created_at TEXT DEFAULT ''"
            )
            conn.execute(
                "UPDATE ds_catalog_state SET created_at = COALESCE("
                "NULLIF(created_at, ''), last_sync_at, '') WHERE created_at = ''"
            )
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations(migration_id,applied_at) VALUES(?,?)",
            (DS_CATALOG_MIGRATION_ID, datetime.now().isoformat(timespec="seconds")),
        )
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        if own_conn:
            conn.commit()
    except Exception:
        conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        raise
    finally:
        if own_conn:
            conn.close()


def migrate_selected_catalog_schema(conn: Optional[sqlite3.Connection] = None) -> None:
    """Create the per-keyword catalogue for Selected Adults Media.

    Same shape and append-only behaviour as :func:`migrate_ds_catalog_schema`,
    keyed by keyword card id instead of registry site id. ``ds_selected_items``
    keeps one row per release per card and ``ds_selected_state`` keeps the
    first-sync date, last sync, row count and last error for the card grid.
    """
    own_conn = conn is None
    if own_conn:
        conn = get_connection()
    savepoint = "tbh_selected_catalog_migration"
    try:
        conn.execute(f"SAVEPOINT {savepoint}")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS ds_selected_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                card_id TEXT NOT NULL,
                guid TEXT NOT NULL,
                title TEXT NOT NULL,
                release_url TEXT NOT NULL DEFAULT '',
                cover_url TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT '',
                size_bytes INTEGER NOT NULL DEFAULT 0,
                published TEXT NOT NULL DEFAULT '',
                grabs INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(card_id, guid)
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ds_selected_card "
            "ON ds_selected_items(card_id, published DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ds_selected_guid "
            "ON ds_selected_items(guid)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS ds_selected_state (
                card_id TEXT PRIMARY KEY,
                item_count INTEGER NOT NULL DEFAULT 0,
                last_sync_at TEXT,
                last_error TEXT DEFAULT '',
                pages_fetched INTEGER NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT ''
            )"""
        )
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations(migration_id,applied_at) VALUES(?,?)",
            (SELECTED_CATALOG_MIGRATION_ID, datetime.now().isoformat(timespec="seconds")),
        )
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        if own_conn:
            conn.commit()
    except Exception:
        conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        raise
    finally:
        if own_conn:
            conn.close()


def migrate_series_meta_schema(conn: Optional[sqlite3.Connection] = None) -> None:
    """Create the display-only series_meta table (additive, idempotent)."""
    own_conn = conn is None
    if own_conn:
        conn = get_connection()
    savepoint = "tbh_series_meta_migration"
    try:
        conn.execute(f"SAVEPOINT {savepoint}")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS schema_migrations (
                migration_id TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS series_meta (
                category TEXT NOT NULL,
                series_key TEXT NOT NULL,
                display_title TEXT,
                aliases_json TEXT NOT NULL DEFAULT '[]',
                year INTEGER,
                poster_url TEXT,
                plot TEXT,
                genres_json TEXT NOT NULL DEFAULT '[]',
                cast_json TEXT NOT NULL DEFAULT '[]',
                studio TEXT,
                tmdb_id INTEGER,
                anilist_id INTEGER,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (category, series_key)
            )"""
        )
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (migration_id, applied_at) VALUES (?, ?)",
            (SERIES_META_MIGRATION_ID, datetime.now().isoformat(timespec="seconds")),
        )
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        if own_conn:
            conn.commit()
    except Exception:
        try:
            conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        except Exception:
            pass
        if own_conn:
            conn.rollback()
        raise
    finally:
        if own_conn:
            conn.close()


def migrate_local_first_catalog_schema(conn: Optional[sqlite3.Connection] = None) -> None:
    """Create the approved five-table local catalog foundation, without backfill."""
    own_conn = conn is None
    if own_conn:
        conn = get_connection()
    savepoint = "tbh_local_first_catalog_phase3"
    try:
        conn.execute(f"SAVEPOINT {savepoint}")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS schema_migrations (
                migration_id TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS catalog_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                domain TEXT NOT NULL CHECK (domain IN ('general', 'jav', 'english_adult')),
                media_type TEXT NOT NULL CHECK (media_type IN ('release')),
                canonical_title TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_catalog_items_domain "
            "ON catalog_items(domain, media_type, id)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS catalog_identifiers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                catalog_item_id INTEGER NOT NULL
                    REFERENCES catalog_items(id) ON DELETE CASCADE,
                namespace TEXT NOT NULL,
                value TEXT NOT NULL CHECK (value <> ''),
                is_primary INTEGER NOT NULL DEFAULT 0 CHECK (is_primary IN (0, 1)),
                created_at TEXT NOT NULL,
                UNIQUE (namespace, value)
            )"""
        )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_catalog_identifiers_primary "
            "ON catalog_identifiers(catalog_item_id) WHERE is_primary = 1"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_catalog_identifiers_item "
            "ON catalog_identifiers(catalog_item_id)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS catalog_sources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_kind TEXT NOT NULL CHECK (source_kind IN ('torrent', 'nzb')),
                identity_kind TEXT NOT NULL CHECK (identity_kind IN ('infohash', 'nzb_guid')),
                identity_scope TEXT NOT NULL CHECK (identity_scope <> ''),
                release_identity TEXT NOT NULL CHECK (release_identity <> ''),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (source_kind, identity_kind, identity_scope, release_identity),
                CHECK (
                    (source_kind = 'torrent' AND identity_kind = 'infohash' AND identity_scope = 'global')
                    OR
                    (source_kind = 'nzb' AND identity_kind = 'nzb_guid' AND identity_scope = 'drunkenslug')
                )
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_catalog_sources_identity "
            "ON catalog_sources(identity_kind, identity_scope, release_identity)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS catalog_source_observations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id INTEGER NOT NULL REFERENCES catalog_sources(id),
                provider_key TEXT NOT NULL CHECK (provider_key <> ''),
                category TEXT NOT NULL CHECK (category IN (
                    'general_movie', 'tv_show', 'anime', 'donghua', 'jav', 'english_adult'
                )),
                association_scope TEXT NOT NULL,
                association_key TEXT NOT NULL,
                first_observed_at TEXT NOT NULL,
                last_observed_at TEXT NOT NULL,
                UNIQUE (source_id, provider_key, category, association_scope, association_key)
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_catalog_source_observations_lookup "
            "ON catalog_source_observations(association_scope, association_key, category)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS catalog_source_links (
                catalog_item_id INTEGER NOT NULL REFERENCES catalog_items(id) ON DELETE CASCADE,
                source_id INTEGER NOT NULL REFERENCES catalog_sources(id),
                category TEXT NOT NULL CHECK (category IN (
                    'general_movie', 'tv_show', 'anime', 'donghua', 'jav', 'english_adult'
                )),
                link_method TEXT NOT NULL CHECK (link_method <> ''),
                created_at TEXT NOT NULL,
                PRIMARY KEY (catalog_item_id, source_id, category)
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_catalog_source_links_source "
            "ON catalog_source_links(source_id)"
        )
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (migration_id, applied_at) VALUES (?, ?)",
            (LOCAL_FIRST_CATALOG_MIGRATION_ID, datetime.now().isoformat(timespec="seconds")),
        )
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        if own_conn:
            conn.commit()
    except Exception:
        try:
            conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        except Exception:
            pass
        if own_conn:
            conn.rollback()
        raise
    finally:
        if own_conn:
            conn.close()


def migrate_local_first_catalog_phase5_schema(conn: Optional[sqlite3.Connection] = None) -> None:
    """Create Phase 5 field-observation and safe cover-candidate tables only.

    This migration deliberately performs no population/backfill and stores no source URL.
    """
    own_conn = conn is None
    if own_conn:
        conn = get_connection()
    savepoint = "tbh_local_first_catalog_phase5"
    try:
        conn.execute(f"SAVEPOINT {savepoint}")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS schema_migrations (
                migration_id TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS catalog_metadata_observations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                catalog_item_id INTEGER NOT NULL
                    REFERENCES catalog_items(id) ON DELETE CASCADE,
                field_key TEXT NOT NULL CHECK (field_key IN (
                    'title', 'release_date', 'year', 'runtime', 'studio',
                    'director', 'actresses', 'genres', 'rating'
                )),
                provider_key TEXT NOT NULL CHECK (provider_key = 'javword_local'),
                normalized_value TEXT NOT NULL
                    CHECK (normalized_value <> '' AND length(normalized_value) <= 8000),
                value_hash TEXT NOT NULL
                    CHECK (length(value_hash) = 64 AND value_hash NOT GLOB '*[^0-9a-f]*'),
                first_observed_at TEXT NOT NULL,
                last_observed_at TEXT NOT NULL,
                recorded_at TEXT NOT NULL,
                UNIQUE (catalog_item_id, field_key, provider_key, value_hash)
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_catalog_metadata_resolver "
            "ON catalog_metadata_observations(catalog_item_id, field_key, provider_key, last_observed_at)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS catalog_assets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                catalog_item_id INTEGER NOT NULL
                    REFERENCES catalog_items(id) ON DELETE CASCADE,
                asset_kind TEXT NOT NULL CHECK (asset_kind = 'cover'),
                provider_key TEXT NOT NULL CHECK (provider_key = 'javword_local'),
                reference_kind TEXT NOT NULL CHECK (reference_kind = 'local_catalog_code'),
                reference_value TEXT NOT NULL CHECK (reference_value <> ''),
                state TEXT NOT NULL CHECK (state IN (
                    'candidate', 'found', 'missing', 'invalid_url', 'invalid_image',
                    'unreachable', 'load_error', 'unsupported'
                )),
                relative_path TEXT,
                content_sha256 TEXT,
                mime_type TEXT,
                byte_size INTEGER,
                verified_at TEXT,
                last_accessed_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (catalog_item_id, asset_kind, provider_key, reference_kind, reference_value),
                CHECK (
                    relative_path IS NULL OR (
                        relative_path <> '' AND relative_path NOT LIKE '/%' AND
                        relative_path NOT LIKE '%..%' AND instr(relative_path, char(92)) = 0 AND
                        instr(relative_path, ':') = 0 AND instr(relative_path, '//') = 0
                    )
                ),
                CHECK (
                    content_sha256 IS NULL OR (
                        length(content_sha256) = 64 AND content_sha256 NOT GLOB '*[^0-9a-f]*'
                    )
                ),
                CHECK (byte_size IS NULL OR byte_size > 0),
                CHECK (
                    state <> 'found' OR (
                        relative_path IS NOT NULL AND content_sha256 IS NOT NULL AND
                        mime_type IN ('image/jpeg', 'image/png', 'image/webp') AND
                        byte_size IS NOT NULL AND verified_at IS NOT NULL
                    )
                )
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_catalog_assets_item_state "
            "ON catalog_assets(catalog_item_id, state, asset_kind)"
        )
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (migration_id, applied_at) VALUES (?, ?)",
            (LOCAL_FIRST_CATALOG_PHASE5_MIGRATION_ID, datetime.now().isoformat(timespec="seconds")),
        )
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        if own_conn:
            conn.commit()
    except Exception:
        try:
            conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        except Exception:
            pass
        if own_conn:
            conn.rollback()
        raise
    finally:
        if own_conn:
            conn.close()


def _merge_series_meta_rows(first: Dict[str, Any], second: Dict[str, Any]) -> Dict[str, Any]:
    """Merge two display rows that collapse into one N8 title key.

    The newer row (by ``updated_at``) wins scalar conflicts; missing fields and
    aliases are filled from the older row. Both display titles are kept: the
    winner as ``display_title``, the other as an alias.
    """
    primary = dict(first or {})
    secondary = dict(second or {})
    if str(secondary.get("updated_at") or "") > str(primary.get("updated_at") or ""):
        primary, secondary = secondary, primary
    merged = dict(primary)
    aliases: List[str] = []
    for source in (primary, secondary):
        for alias in _series_meta_list(_safe_json_loads(source.get("aliases_json"), [])):
            if alias not in aliases:
                aliases.append(alias)
    primary_title = str(primary.get("display_title") or "").strip()
    secondary_title = str(secondary.get("display_title") or "").strip()
    if secondary_title and secondary_title != primary_title and secondary_title not in aliases:
        aliases.append(secondary_title)
    for field in ("display_title", "year", "poster_url", "plot", "studio", "tmdb_id", "anilist_id"):
        if merged.get(field) in (None, "") and secondary.get(field) not in (None, ""):
            merged[field] = secondary.get(field)
    for field in ("genres", "cast"):
        source_field = field + "_json"
        if not _series_meta_list(_safe_json_loads(merged.get(source_field), [])):
            if _series_meta_list(_safe_json_loads(secondary.get(source_field), [])):
                merged[source_field] = secondary.get(source_field)
    merged["aliases_json"] = json.dumps(aliases)
    merged["updated_at"] = datetime.now().isoformat(timespec="seconds")
    return merged


def migrate_series_meta_identity_keys(conn: Optional[sqlite3.Connection] = None) -> int:
    """Re-key pre-N8 ``series_meta`` title rows to the folded identity key.

    Only stored ``<category>:title:<title>`` keys change; provider-ID keys are
    untouched. Rows that collapse into one key are merged without dropping
    display data. Recorded once in ``schema_migrations``; returns rows moved.
    """
    own_conn = conn is None
    if own_conn:
        conn = get_connection()
    savepoint = "tbh_series_meta_identity_migration"
    try:
        conn.execute(f"SAVEPOINT {savepoint}")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS schema_migrations (
                migration_id TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS series_meta (
                category TEXT NOT NULL,
                series_key TEXT NOT NULL,
                display_title TEXT,
                aliases_json TEXT NOT NULL DEFAULT '[]',
                year INTEGER,
                poster_url TEXT,
                plot TEXT,
                genres_json TEXT NOT NULL DEFAULT '[]',
                cast_json TEXT NOT NULL DEFAULT '[]',
                studio TEXT,
                tmdb_id INTEGER,
                anilist_id INTEGER,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (category, series_key)
            )"""
        )
        already = conn.execute(
            "SELECT 1 FROM schema_migrations WHERE migration_id = ?",
            (SERIES_IDENTITY_MIGRATION_ID,),
        ).fetchone()
        if already:
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            if own_conn:
                conn.commit()
            return 0
        moved = 0
        rows = conn.execute("SELECT * FROM series_meta").fetchall()
        for row in rows:
            data = dict(row)
            category = str(data.get("category") or "").strip().lower()
            old_key = str(data.get("series_key") or "").strip()
            prefix, marker, legacy_title = old_key.partition(":title:")
            if not marker or prefix != category:
                continue
            folded = normalize_series_identity_title(legacy_title)
            if not folded:
                continue
            new_key = f"{category}:title:{folded}"
            if new_key == old_key:
                continue
            existing = conn.execute(
                "SELECT * FROM series_meta WHERE category = ? AND series_key = ?",
                (category, new_key),
            ).fetchone()
            if existing:
                merged = _merge_series_meta_rows(dict(existing), data)
                conn.execute(
                    "DELETE FROM series_meta WHERE category = ? AND series_key IN (?, ?)",
                    (category, old_key, new_key),
                )
                conn.execute(
                    """INSERT INTO series_meta
                       (category, series_key, display_title, aliases_json, year, poster_url, plot,
                        genres_json, cast_json, studio, tmdb_id, anilist_id, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        category, new_key, merged.get("display_title"),
                        merged.get("aliases_json") or "[]", merged.get("year"),
                        merged.get("poster_url"), merged.get("plot"),
                        merged.get("genres_json") or "[]", merged.get("cast_json") or "[]",
                        merged.get("studio"), merged.get("tmdb_id"),
                        merged.get("anilist_id"), merged.get("updated_at") or datetime.now().isoformat(timespec="seconds"),
                    ),
                )
            else:
                conn.execute(
                    "UPDATE series_meta SET series_key = ? WHERE category = ? AND series_key = ?",
                    (new_key, category, old_key),
                )
            moved += 1
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (migration_id, applied_at) VALUES (?, ?)",
            (SERIES_IDENTITY_MIGRATION_ID, datetime.now().isoformat(timespec="seconds")),
        )
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        if own_conn:
            conn.commit()
        return moved
    except Exception:
        try:
            conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        except Exception:
            pass
        if own_conn:
            conn.rollback()
        raise
    finally:
        if own_conn:
            conn.close()


def migrate_ds_browse_schema(conn: Optional[sqlite3.Connection] = None) -> None:
    """Create the DrunkenSlug Browse release table (additive, idempotent).

    The Browse DrunkenSlug surface used to spend one Newznab API call per 50
    releases on every page view and kept the cards in a small JSON file. The
    release rows now live in SQLite:

    * ``ds_browse_items`` keeps one row per release per browse scope. It stores
      the release name, the public release page, the public cover URL, and a
      JSON ``meta`` blob (site label, provider, grabs, poster source), so a
      cached page renders without contacting DrunkenSlug and a detail sheet can
      rebuild the card after a restart.
    * ``ds_browse_state`` keeps the append-only coverage of each scope: row
      count, the highest API scan page fetched, the last sync timestamp and
      whether the last fetched page was full, so "Load more" only spends an API
      call for a page that is not in the table yet. ``new_sync_at`` remembers
      the last page-1 check and ``page_sync`` maps each scanned API page to its
      fetch timestamp, so Fetch older never makes the page-1 copy look fresh.
    * ``ds_cover_status`` remembers releases whose public DrunkenSlug cover
      answered 404, so the cover worker stops retrying a missing sample until
      the weekly TTL expires and the detail sheet can explain the gap.
    """
    own_conn = conn is None
    if own_conn:
        conn = get_connection()
    savepoint = "tbh_ds_browse_migration"
    try:
        conn.execute(f"SAVEPOINT {savepoint}")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS ds_browse_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scope TEXT NOT NULL,
                guid TEXT NOT NULL,
                title TEXT NOT NULL,
                release_url TEXT NOT NULL DEFAULT '',
                cover_url TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT '',
                size_bytes INTEGER NOT NULL DEFAULT 0,
                published TEXT NOT NULL DEFAULT '',
                grabs INTEGER,
                meta TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(scope, guid)
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ds_browse_scope "
            "ON ds_browse_items(scope, published DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ds_browse_guid "
            "ON ds_browse_items(guid)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS ds_browse_state (
                scope TEXT PRIMARY KEY,
                item_count INTEGER NOT NULL DEFAULT 0,
                last_sync_at TEXT,
                last_error TEXT DEFAULT '',
                pages_fetched INTEGER NOT NULL DEFAULT 0,
                last_has_more INTEGER NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT '',
                new_sync_at TEXT DEFAULT '',
                page_sync TEXT NOT NULL DEFAULT '{}'
            )"""
        )
        # DrunkenSlug answers 404 for uploads it never matched to a thumbnail.
        # The Browse tab remembers that answer per release for a week so the
        # cover worker and the poster proxy stop asking, then tries again in
        # case DrunkenSlug generates the sample later.
        conn.execute(
            """CREATE TABLE IF NOT EXISTS ds_cover_status (
                guid TEXT PRIMARY KEY,
                status TEXT NOT NULL DEFAULT 'missing',
                checked_at TEXT NOT NULL,
                tries INTEGER NOT NULL DEFAULT 1
            )"""
        )
        # Older databases already have the state table without the per-page
        # columns; add them in place so a live upgrade keeps its saved rows.
        existing_state = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(ds_browse_state)").fetchall()
        }
        if "new_sync_at" not in existing_state:
            conn.execute(
                "ALTER TABLE ds_browse_state ADD COLUMN new_sync_at TEXT DEFAULT ''"
            )
        if "page_sync" not in existing_state:
            conn.execute(
                "ALTER TABLE ds_browse_state ADD COLUMN page_sync TEXT NOT NULL DEFAULT '{}'"
            )
        # A live row's last sync was a page-1 check before per-page tracking
        # existed; seed the new column so Fetch older cannot refresh that stamp.
        conn.execute(
            "UPDATE ds_browse_state SET new_sync_at = COALESCE(last_sync_at, '') "
            "WHERE COALESCE(new_sync_at, '') = ''"
        )
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations(migration_id,applied_at) VALUES(?,?)",
            (DS_BROWSE_MIGRATION_ID, datetime.now().isoformat(timespec="seconds")),
        )
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        if own_conn:
            conn.commit()
    except Exception:
        conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        raise
    finally:
        if own_conn:
            conn.close()


_CURATED_INSERT_SQL = """INSERT INTO curated_films
       (film_key, sub_category, source, source_url, title, year, rank,
        poster_url, overview, director, cast_json, actresses_json,
        genres_json, rating, rating_source, age_rating, duration_sec,
        media_type, category, metadata_json, created_at, updated_at)
       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"""

# Append mode must not reset the rank of an already-stored row, so re-seeing
# the same film_key only refreshes its mutable metadata.
_CURATED_UPSERT_SQL = """INSERT INTO curated_films
       (film_key, sub_category, source, source_url, title, year, rank,
        poster_url, overview, director, cast_json, actresses_json,
        genres_json, rating, rating_source, age_rating, duration_sec,
        media_type, category, metadata_json, created_at, updated_at)
       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
       ON CONFLICT(film_key) DO UPDATE SET
           title=excluded.title,
           year=excluded.year,
           poster_url=excluded.poster_url,
           overview=CASE WHEN excluded.overview<>'' THEN excluded.overview ELSE curated_films.overview END,
           director=CASE WHEN excluded.director<>'' THEN excluded.director ELSE curated_films.director END,
           cast_json=CASE WHEN excluded.cast_json<>'[]' THEN excluded.cast_json ELSE curated_films.cast_json END,
           actresses_json=CASE WHEN excluded.actresses_json<>'[]' THEN excluded.actresses_json ELSE curated_films.actresses_json END,
           genres_json=CASE WHEN excluded.genres_json<>'[]' THEN excluded.genres_json ELSE curated_films.genres_json END,
           rating=CASE WHEN excluded.rating>0 THEN excluded.rating ELSE curated_films.rating END,
           rating_source=CASE WHEN excluded.rating_source<>'' THEN excluded.rating_source ELSE curated_films.rating_source END,
           age_rating=CASE WHEN excluded.age_rating<>'' THEN excluded.age_rating ELSE curated_films.age_rating END,
           duration_sec=CASE WHEN excluded.duration_sec>0 THEN excluded.duration_sec ELSE curated_films.duration_sec END,
           metadata_json=CASE WHEN excluded.metadata_json<>'{}' THEN excluded.metadata_json ELSE curated_films.metadata_json END,
           updated_at=excluded.updated_at"""


def _curated_row_payloads(
    sub_category: str, rows: List[Dict[str, Any]], now: str
) -> List[tuple]:
    payloads: List[tuple] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        film_key = str(row.get("film_key") or "").strip()
        title = str(row.get("title") or "").strip()
        if not film_key or not title:
            continue
        payloads.append(
            (
                film_key,
                sub_category,
                str(row.get("source") or "")[:120],
                str(row.get("source_url") or "")[:2048],
                title[:400],
                int(row.get("year") or 0),
                int(row.get("rank") or 0),
                str(row.get("poster_url") or "")[:2048],
                str(row.get("overview") or "")[:4000],
                str(row.get("director") or "")[:400],
                json.dumps(list(row.get("cast") or [])[:24], ensure_ascii=False),
                json.dumps(list(row.get("actresses") or [])[:24], ensure_ascii=False),
                json.dumps(list(row.get("genres") or [])[:16], ensure_ascii=False),
                float(row.get("rating") or 0.0),
                str(row.get("rating_source") or "")[:40],
                str(row.get("age_rating") or "")[:40],
                int(row.get("duration_sec") or 0),
                str(row.get("media_type") or "movie")[:32],
                str(row.get("category") or "general_movie")[:40],
                json.dumps(row.get("metadata") or {}, ensure_ascii=False),
                now,
                now,
            )
        )
    return payloads


def _write_curated_state(
    conn: sqlite3.Connection,
    sub_category: str,
    provider_status: Dict[str, Any],
    item_count: int,
    now: str,
) -> None:
    conn.execute(
        """INSERT INTO curated_feed_state
           (sub_category, provider_status, item_count, built_at, last_error)
           VALUES (?,?,?,?,'')
           ON CONFLICT(sub_category) DO UPDATE SET
               provider_status=excluded.provider_status,
               item_count=excluded.item_count,
               built_at=excluded.built_at,
               last_error=''""",
        (
            sub_category,
            json.dumps(provider_status or {}, ensure_ascii=False),
            int(item_count),
            now,
        ),
    )


def replace_curated_films(
    sub_category: str,
    rows: List[Dict[str, Any]],
    provider_status: Dict[str, Any],
    conn: Optional[sqlite3.Connection] = None,
    *,
    crawl_page: Optional[int] = None,
    crawl_total_pages: Optional[int] = None,
    crawl_complete: Optional[bool] = None,
    crawl_note: Optional[str] = None,
) -> int:
    """Atomically replace every film row for one sub-category.

    Called by the builder after a full scrape of a sub-category's sources.
    Rows are inserted in a single transaction; the feed_state row records the
    build time so the on-demand TTL check can skip a rebuild while fresh.
    A paged source also persists its crawl cursor here so a restart resumes
    from the right page instead of re-scraping from the top.
    """
    now = datetime.now().isoformat(timespec="seconds")
    own_conn = conn is None
    if own_conn:
        conn = get_connection()
    try:
        conn.execute("SAVEPOINT tbh_replace_curated_films")
        conn.execute(
            "DELETE FROM curated_films WHERE sub_category = ?", (sub_category,)
        )
        payloads = _curated_row_payloads(sub_category, rows, now)
        if payloads:
            conn.executemany(_CURATED_INSERT_SQL, payloads)
        _write_curated_state(conn, sub_category, provider_status, len(payloads), now)
        _update_crawl_state(
            conn, sub_category, crawl_page, crawl_total_pages, crawl_complete, crawl_note
        )
        conn.execute("RELEASE SAVEPOINT tbh_replace_curated_films")
        if own_conn:
            conn.commit()
        return len(payloads)
    except Exception:
        conn.execute("ROLLBACK TO SAVEPOINT tbh_replace_curated_films")
        conn.execute("RELEASE SAVEPOINT tbh_replace_curated_films")
        raise
    finally:
        if own_conn:
            conn.close()


def append_curated_films(
    sub_category: str,
    rows: List[Dict[str, Any]],
    provider_status: Dict[str, Any],
    conn: Optional[sqlite3.Connection] = None,
    *,
    crawl_page: Optional[int] = None,
    crawl_total_pages: Optional[int] = None,
    crawl_complete: Optional[bool] = None,
    crawl_note: Optional[str] = None,
) -> int:
    """Insert/refresh the films of one crawl batch without deleting the rest.

    Used by the incremental film-adult crawl: each request adds a few pages of
    movies while earlier pages stay in the database.  Re-seeing an existing
    ``film_key`` only refreshes its metadata, so the stored catalog keeps
    growing (offline cache) and never loses films that dropped off a page.
    """
    now = datetime.now().isoformat(timespec="seconds")
    own_conn = conn is None
    if own_conn:
        conn = get_connection()
    try:
        conn.execute("SAVEPOINT tbh_append_curated_films")
        payloads = _curated_row_payloads(sub_category, rows, now)
        if payloads:
            conn.executemany(_CURATED_UPSERT_SQL, payloads)
        total = conn.execute(
            "SELECT COUNT(*) AS n FROM curated_films WHERE sub_category = ?",
            (sub_category,),
        ).fetchone()
        item_count = int(total["n"]) if total else 0
        _write_curated_state(conn, sub_category, provider_status, item_count, now)
        _update_crawl_state(
            conn, sub_category, crawl_page, crawl_total_pages, crawl_complete, crawl_note
        )
        conn.execute("RELEASE SAVEPOINT tbh_append_curated_films")
        if own_conn:
            conn.commit()
        return item_count
    except Exception:
        conn.execute("ROLLBACK TO SAVEPOINT tbh_append_curated_films")
        conn.execute("RELEASE SAVEPOINT tbh_append_curated_films")
        raise
    finally:
        if own_conn:
            conn.close()


def _update_crawl_state(
    conn: sqlite3.Connection,
    sub_category: str,
    crawl_page: Optional[int],
    crawl_total_pages: Optional[int],
    crawl_complete: Optional[bool],
    crawl_note: Optional[str],
) -> None:
    sets: List[str] = []
    params: List[Any] = []
    if crawl_page is not None:
        sets.append("crawl_page = ?")
        params.append(int(max(crawl_page, 0)))
    if crawl_total_pages is not None:
        sets.append("crawl_total_pages = ?")
        params.append(int(max(crawl_total_pages, 0)))
    if crawl_complete is not None:
        sets.append("crawl_complete = ?")
        params.append(1 if crawl_complete else 0)
    if crawl_note is not None:
        sets.append("crawl_note = ?")
        params.append(str(crawl_note)[:500])
    if not sets:
        return
    params.append(sub_category)
    conn.execute(
        f"UPDATE curated_feed_state SET {', '.join(sets)} WHERE sub_category = ?",
        params,
    )


def mark_curated_feed_error(
    sub_category: str, message: str
) -> None:
    """Record a build failure without discarding the previously stored rows."""
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO curated_feed_state
               (sub_category, provider_status, item_count, built_at, last_error)
               VALUES (?,'{}',0,?,?)
               ON CONFLICT(sub_category) DO UPDATE SET last_error=excluded.last_error""",
            (sub_category, now, str(message or "")[:500]),
        )
        conn.commit()


def get_curated_feed_state(sub_category: str) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM curated_feed_state WHERE sub_category = ?",
            (sub_category,),
        ).fetchone()
        return dict(row) if row else None


def _curated_catalog_filters(
    *,
    search: str = "",
    year_from: int = 0,
    year_to: int = 0,
    rating_min: float = 0.0,
    genre: str = "",
    genre_mode: str = "or",
    duration_min: int = 0,
    duration_max: int = 0,
    metadata: str = "all",
    director: str = "",
    cast: str = "",
) -> Tuple[List[str], List[Any]]:
    """Build WHERE clauses + params shared by the curated query and counter."""
    clauses: List[str] = []
    params: List[Any] = []
    clean = str(search or "").strip()
    if clean:
        clauses.append("(title LIKE ? OR overview LIKE ? OR director LIKE ? OR cast_json LIKE ? OR genres_json LIKE ?)")
        params.extend([f"%{clean}%"] * 5)
    if year_from:
        clauses.append("year >= ?")
        params.append(int(year_from))
    if year_to:
        clauses.append("year <= ?")
        params.append(int(year_to))
    if rating_min:
        clauses.append("rating >= ?")
        params.append(float(rating_min))
    if duration_min:
        clauses.append("duration_sec >= ?")
        params.append(int(duration_min))
    if duration_max:
        clauses.append("duration_sec <= ?")
        params.append(int(duration_max))
    director_clean = str(director or "").strip()
    if director_clean:
        clauses.append("director LIKE ?")
        params.append(f"%{director_clean}%")
    cast_clean = str(cast or "").strip()
    if cast_clean:
        clauses.append("cast_json LIKE ?")
        params.append(f"%{cast_clean}%")
    genres = [g.strip().casefold() for g in str(genre or "").split(",") if g.strip()]
    if genres:
        joiner = " AND " if str(genre_mode).lower() == "and" else " OR "
        clauses.append("(" + joiner.join("lower(genres_json) LIKE ?" for _ in genres) + ")")
        params.extend(f"%{value}%" for value in genres)
    if metadata == "complete":
        clauses.append(
            "overview <> '' AND director <> '' AND cast_json <> '[]' AND genres_json <> '[]' "
            "AND duration_sec > 0 AND poster_url <> ''"
        )
    elif metadata == "incomplete":
        clauses.append(
            "(overview = '' OR director = '' OR cast_json = '[]' OR genres_json = '[]' "
            "OR duration_sec = 0 OR poster_url = '')"
        )
    elif metadata == "poster":
        clauses.append("poster_url <> ''")
    elif metadata == "no_poster":
        clauses.append("poster_url = ''")
    return clauses, params


_CURATED_SORTS = {
    "rank": "(rank = 0), rank ASC, title COLLATE NOCASE ASC",
    "rating_desc": "rating DESC, year DESC, title COLLATE NOCASE ASC",
    "rating_asc": "rating ASC, year DESC, title COLLATE NOCASE ASC",
    "year_desc": "year DESC, title COLLATE NOCASE ASC",
    "year_asc": "year ASC, title COLLATE NOCASE ASC",
    "title_asc": "title COLLATE NOCASE ASC",
    "title_desc": "title COLLATE NOCASE DESC",
    "duration_desc": "duration_sec DESC, title COLLATE NOCASE ASC",
    "duration_asc": "duration_sec ASC, title COLLATE NOCASE ASC",
    "added_desc": "created_at DESC, title COLLATE NOCASE ASC",
    "metadata_desc": (
        "((overview <> '') + (director <> '') + (cast_json <> '[]') + (genres_json <> '[]') "
        "+ (duration_sec > 0) + (poster_url <> '')) DESC, rating DESC, year DESC, "
        "title COLLATE NOCASE ASC"
    ),
    "recommended": (
        "rating DESC, "
        "((overview <> '') + (director <> '') + (cast_json <> '[]') + (genres_json <> '[]') "
        "+ (duration_sec > 0) + (poster_url <> '')) DESC, year DESC, title COLLATE NOCASE ASC"
    ),
}


def count_curated_films(
    sub_category: str,
    *,
    search: str = "",
    year_from: int = 0,
    year_to: int = 0,
    rating_min: float = 0.0,
    genre: str = "",
    genre_mode: str = "or",
    duration_min: int = 0,
    duration_max: int = 0,
    metadata: str = "all",
    director: str = "",
    cast: str = "",
) -> int:
    """Count curated rows matching the same catalog filters as ``query_curated_films``."""
    clauses, params = _curated_catalog_filters(
        search=search,
        year_from=year_from,
        year_to=year_to,
        rating_min=rating_min,
        genre=genre,
        genre_mode=genre_mode,
        duration_min=duration_min,
        duration_max=duration_max,
        metadata=metadata,
        director=director,
        cast=cast,
    )
    sql = "SELECT COUNT(*) FROM curated_films WHERE sub_category = ?"
    for clause in clauses:
        sql += " AND " + clause
    with get_connection() as conn:
        row = conn.execute(sql, [sub_category] + params).fetchone()
    return int(row[0] if row else 0)


def query_curated_films(
    sub_category: str,
    *,
    limit: Optional[int] = None,
    offset: int = 0,
    search: str = "",
    year_from: int = 0,
    year_to: int = 0,
    rating_min: float = 0.0,
    genre: str = "",
    genre_mode: str = "or",
    duration_min: int = 0,
    duration_max: int = 0,
    metadata: str = "all",
    director: str = "",
    cast: str = "",
    sort_by: str = "rank",
) -> List[Dict[str, Any]]:
    """Return curated rows using safe, read-only catalog filters."""
    clauses, params = _curated_catalog_filters(
        search=search,
        year_from=year_from,
        year_to=year_to,
        rating_min=rating_min,
        genre=genre,
        genre_mode=genre_mode,
        duration_min=duration_min,
        duration_max=duration_max,
        metadata=metadata,
        director=director,
        cast=cast,
    )
    sql = "SELECT * FROM curated_films WHERE sub_category = ?"
    for clause in clauses:
        sql += " AND " + clause
    sql += " ORDER BY " + _CURATED_SORTS.get(sort_by, _CURATED_SORTS["rank"])
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"
        params.extend([int(limit), int(max(offset, 0))])
    with get_connection() as conn:
        rows = conn.execute(sql, [sub_category] + params).fetchall()
    return [_curated_row_to_dict(row) for row in rows]


def query_curated_films_by_category(
    category: str, *, limit: int = 800
) -> List[Dict[str, Any]]:
    """Read-only rows of one catalog category for local recommendations.

    The recommendation engine compares a seed film with the whole Porn DB or
    Film Kurasi category rather than one sub-category page, so it cannot reuse
    ``query_curated_films``. Nothing is written and no crawl is triggered.
    """
    sql = "SELECT * FROM curated_films WHERE category = ? ORDER BY id ASC"
    params: List[Any] = [str(category or "")]
    if limit is not None:
        sql += " LIMIT ?"
        params.append(max(0, int(limit)))
    with get_connection() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_curated_row_to_dict(row) for row in rows]


def _curated_row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    """Parse one stored curated row into the API-facing dict shape."""
    item = dict(row)
    for key in ("cast_json", "actresses_json", "genres_json", "metadata_json"):
        default = "{}" if key == "metadata_json" else "[]"
        try:
            item[key[:-5] if key.endswith("_json") else key] = json.loads(
                item.pop(key, None) or default
            )
        except (TypeError, ValueError):
            item[key[:-5] if key.endswith("_json") else key] = (
                {} if key == "metadata_json" else []
            )
    return item


def get_curated_film(sub_category: str, film_key: str) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM curated_films WHERE sub_category = ? AND film_key = ?",
            (sub_category, film_key),
        ).fetchone()
    if not row:
        return None
    return _curated_row_to_dict(row)


def update_curated_film_metadata(
    sub_category: str, film_key: str, patch: Dict[str, Any]
) -> None:
    """Merge lazily-fetched detail fields into one stored curated film row.

    Used when a user opens a title whose list page did not expose director,
    cast, duration or overview (film-adult detail pages).  Only allowlisted
    columns are written; the row is never re-identified.
    """
    if not isinstance(patch, dict) or not patch:
        return
    columns: List[str] = []
    params: List[Any] = []
    # Enrichment is fill-only: source data must never erase a value already
    # captured from a catalogue page, source resolver, or manual edit.
    if "overview" in patch and patch.get("overview"):
        columns.append("overview = CASE WHEN overview = '' THEN ? ELSE overview END")
        params.append(str(patch.get("overview"))[:4000])
    if "director" in patch and patch.get("director"):
        columns.append("director = CASE WHEN director = '' THEN ? ELSE director END")
        params.append(str(patch.get("director"))[:400])
    if "cast" in patch and patch.get("cast"):
        columns.append("cast_json = CASE WHEN cast_json IN ('', '[]') THEN ? ELSE cast_json END")
        params.append(json.dumps(list(patch.get("cast"))[:24], ensure_ascii=False))
    if "genres" in patch and patch.get("genres"):
        columns.append("genres_json = CASE WHEN genres_json IN ('', '[]') THEN ? ELSE genres_json END")
        params.append(json.dumps(list(patch.get("genres"))[:16], ensure_ascii=False))
    if "duration_sec" in patch and int(patch.get("duration_sec") or 0) > 0:
        columns.append("duration_sec = CASE WHEN duration_sec = 0 THEN ? ELSE duration_sec END")
        params.append(int(patch.get("duration_sec")))
    if "rating" in patch and float(patch.get("rating") or 0.0) > 0:
        columns.append("rating = CASE WHEN rating = 0 THEN ? ELSE rating END")
        params.append(float(patch.get("rating")))
    if "age_rating" in patch and patch.get("age_rating"):
        columns.append("age_rating = CASE WHEN age_rating = '' THEN ? ELSE age_rating END")
        params.append(str(patch.get("age_rating"))[:40])
    if not columns:
        return
    columns.append("updated_at = ?")
    params.append(datetime.now().isoformat(timespec="seconds"))
    params.extend([sub_category, film_key])
    with get_connection() as conn:
        conn.execute(
            f"UPDATE curated_films SET {', '.join(columns)} "
            "WHERE sub_category = ? AND film_key = ?",
            params,
        )
        conn.commit()


def migrate_dual_subtitle_schema(conn: Optional[sqlite3.Connection] = None) -> None:
    """Add non-destructive per-language subtitle storage and migrate legacy slots."""
    own_conn = conn is None
    if own_conn:
        conn = get_connection()
    savepoint = "tbh_phase6b_dual_subtitle_migration"
    try:
        conn.execute(f"SAVEPOINT {savepoint}")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS media_subtitles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                media_id INTEGER NOT NULL,
                language TEXT NOT NULL CHECK(language IN ('en','id')),
                subtitle_path TEXT NOT NULL,
                subtitle_source TEXT NOT NULL DEFAULT 'unknown',
                is_embedded INTEGER NOT NULL DEFAULT 0,
                stream_index INTEGER,
                verified INTEGER NOT NULL DEFAULT 1,
                track_kind TEXT NOT NULL DEFAULT 'full',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(media_id, language),
                FOREIGN KEY(media_id) REFERENCES media_items(id) ON DELETE CASCADE
            )"""
        )
        subtitle_columns = {r["name"] for r in conn.execute("PRAGMA table_info(media_subtitles)").fetchall()}
        if "track_kind" not in subtitle_columns:
            # Fase 11.11: existing rows were all treated as full; keep that default.
            conn.execute("ALTER TABLE media_subtitles ADD COLUMN track_kind TEXT NOT NULL DEFAULT 'full'")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_media_subtitles_media ON media_subtitles(media_id)")
        # Expand-only: retain additional track kinds without rewriting the
        # legacy per-language table or touching existing choices.
        conn.execute("""CREATE TABLE IF NOT EXISTS media_subtitle_variants (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            media_id INTEGER NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
            language TEXT NOT NULL CHECK(language IN ('en','id')),
            subtitle_path TEXT NOT NULL,
            subtitle_source TEXT NOT NULL DEFAULT 'unknown',
            is_embedded INTEGER NOT NULL DEFAULT 0,
            stream_index INTEGER,
            verified INTEGER NOT NULL DEFAULT 1,
            track_kind TEXT NOT NULL DEFAULT 'forced',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(media_id,language,track_kind,subtitle_path)
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_subtitle_variants_media ON media_subtitle_variants(media_id)")
        conn.execute("""CREATE TABLE IF NOT EXISTS subtitle_preferences (
            key TEXT PRIMARY KEY, value TEXT NOT NULL
        )""")
        conn.execute("INSERT OR IGNORE INTO subtitle_preferences(key,value) VALUES('english_required','1')")
        conn.execute("INSERT OR IGNORE INTO subtitle_preferences(key,value) VALUES('indonesian_enabled','1')")
        conn.execute(
            """INSERT OR IGNORE INTO media_subtitles
               (media_id,language,subtitle_path,subtitle_source,is_embedded,verified,track_kind,created_at,updated_at)
               SELECT id, CASE WHEN lower(COALESCE(subtitle_lang,'')) IN ('id','ind','indonesian') THEN 'id' ELSE 'en' END,
                      subtitle_path, COALESCE(NULLIF(subtitle_source,''),'legacy'),
                      CASE WHEN subtitle_path LIKE 'embedded://%' THEN 1 ELSE 0 END, 1,
                      CASE WHEN lower(subtitle_path) LIKE '%.forced.%' THEN 'forced' ELSE 'full' END,
                      COALESCE(created_at,?), COALESCE(updated_at,?)
               FROM media_items WHERE has_subtitle=1 AND subtitle_path IS NOT NULL AND TRIM(subtitle_path)<>''""",
            (datetime.now().isoformat(timespec="seconds"), datetime.now().isoformat(timespec="seconds")),
        )
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations(migration_id,applied_at) VALUES(?,?)",
            (DUAL_SUBTITLE_MIGRATION_ID, datetime.now().isoformat(timespec="seconds")),
        )
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        if own_conn:
            conn.commit()
    except Exception:
        conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        raise
    finally:
        if own_conn:
            conn.close()


def upsert_media_subtitle(media_id: int, language: str, subtitle_path: str, source: str,
                          is_embedded: bool = False, stream_index: Optional[int] = None,
                          verified: bool = True, track_kind: str = "full",
                          preserve_existing: bool = False) -> None:
    lang = (language or '').lower()
    if lang not in ('en','id'):
        raise ValueError("Only English ('en') and Indonesian ('id') subtitles are supported.")
    kind = (track_kind or "full").lower()
    if kind not in ("full", "sdh", "forced"):
        kind = "full"
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT * FROM media_subtitles WHERE media_id=? AND language=?", (media_id, lang)
        ).fetchone()
        if existing and existing["subtitle_path"] == subtitle_path and (existing["track_kind"] or "full") == kind:
            return
        if existing and ((existing["track_kind"] or "full") == kind or
                         ((existing["track_kind"] or "full") != "forced" and kind != "forced")):
            conn.execute("""INSERT OR IGNORE INTO media_subtitle_variants
                (media_id,language,subtitle_path,subtitle_source,is_embedded,stream_index,verified,track_kind,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (media_id,lang,subtitle_path,source,int(is_embedded),stream_index,int(verified),kind,now,now))
            conn.commit()
            return
        if existing and (existing["track_kind"] or "full") != kind:
            old_kind = (existing["track_kind"] or "full")
            if kind == "forced" and old_kind in ("full", "sdh"):
                variant = (media_id, lang, subtitle_path, source, int(is_embedded), stream_index, int(verified), kind, now, now)
                keep_primary = True
            elif old_kind == "forced" and kind in ("full", "sdh"):
                variant = tuple(existing[k] for k in ("media_id", "language", "subtitle_path", "subtitle_source", "is_embedded", "stream_index", "verified", "track_kind", "created_at", "updated_at"))
                keep_primary = False
            else:
                variant = None
                keep_primary = False
            if variant:
                conn.execute("""INSERT OR IGNORE INTO media_subtitle_variants
                    (media_id,language,subtitle_path,subtitle_source,is_embedded,stream_index,verified,track_kind,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?)""", variant)
            if keep_primary:
                conn.commit()
                return
        conn.execute(
            """INSERT INTO media_subtitles(media_id,language,subtitle_path,subtitle_source,is_embedded,stream_index,verified,track_kind,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(media_id,language) DO UPDATE SET subtitle_path=excluded.subtitle_path,
               subtitle_source=excluded.subtitle_source,is_embedded=excluded.is_embedded,
               stream_index=excluded.stream_index,verified=excluded.verified,
               track_kind=excluded.track_kind,updated_at=excluded.updated_at""",
            (media_id,lang,subtitle_path,source,int(is_embedded),stream_index,int(verified),kind,now,now),
        )
        # A forced-only track is not "this language has subtitles"; SDH is.
        rows = conn.execute(
            "SELECT language FROM media_subtitles WHERE media_id=? AND verified=1 AND COALESCE(track_kind,'full')<>'forced'",
            (media_id,),
        ).fetchall()
        langs = {r['language'] for r in rows}
        # Only a primary track may advertise a legacy single subtitle; a
        # forced-only library must keep subtitle_path empty so the player does
        # not auto-load a track that covers a few foreign lines.
        legacy = (
            conn.execute(
                "SELECT language,subtitle_path,subtitle_source FROM media_subtitles WHERE media_id=? AND verified=1 "
                "AND COALESCE(track_kind,'full')<>'forced' "
                "ORDER BY CASE language WHEN 'en' THEN 0 ELSE 1 END LIMIT 1",
                (media_id,),
            ).fetchone()
            if langs
            else None
        )
        conn.execute(
            """UPDATE media_items SET
                has_subtitle=CASE WHEN has_subtitle=1 AND COALESCE(subtitle_path,'')<>'' THEN has_subtitle ELSE ? END,
                subtitle_path=CASE WHEN has_subtitle=1 AND COALESCE(subtitle_path,'')<>'' THEN subtitle_path ELSE ? END,
                subtitle_lang=CASE WHEN has_subtitle=1 AND COALESCE(subtitle_path,'')<>'' THEN subtitle_lang ELSE ? END,
                subtitle_source=CASE WHEN has_subtitle=1 AND COALESCE(subtitle_path,'')<>'' THEN subtitle_source ELSE ? END,
                updated_at=? WHERE id=?""",
            (int(bool(langs)), legacy['subtitle_path'] if legacy else None, legacy['language'] if legacy else None, legacy['subtitle_source'] if legacy else 'none', now, media_id),
        )
        kind_note = " (forced)" if kind == "forced" else (" (SDH)" if kind == "sdh" else "")
        record_media_process_event(
            media_id, "subtitle", "completed" if verified else "pending",
            f"Subtitle {lang.upper()} available{kind_note}" + (" (embedded)." if is_embedded else "."),
            source=source, language=lang, conn=conn,
        )
        conn.commit()


def get_media_subtitles(media_id: int) -> List[Dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute("SELECT * FROM media_subtitles WHERE media_id=? AND verified=1 ORDER BY CASE language WHEN 'en' THEN 0 ELSE 1 END", (media_id,)).fetchall()
        variants = conn.execute("SELECT * FROM media_subtitle_variants WHERE media_id=? AND verified=1 ORDER BY CASE language WHEN 'en' THEN 0 ELSE 1 END, id", (media_id,)).fetchall()
        return [dict(r) for r in rows] + [{**dict(r), "variant_id": r["id"]} for r in variants]



def get_media_subtitle_variant(media_id: int, variant_id: int) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM media_subtitle_variants WHERE media_id=? AND id=? AND verified=1", (media_id, variant_id)).fetchone()
        return dict(row) if row else None


def get_subtitle_preferences() -> Dict[str, bool]:
    """Read Phase 6B language preferences; English is always required."""
    with get_connection() as conn:
        rows = conn.execute("SELECT key,value FROM subtitle_preferences").fetchall()
    values = {r["key"]: r["value"] for r in rows}
    return {"english_required": True, "indonesian_enabled": values.get("indonesian_enabled", "1") == "1"}


def save_subtitle_preferences(indonesian_enabled: bool) -> Dict[str, bool]:
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        conn.execute("INSERT INTO subtitle_preferences(key,value) VALUES('english_required','1') ON CONFLICT(key) DO UPDATE SET value='1'")
        conn.execute("INSERT INTO subtitle_preferences(key,value) VALUES('indonesian_enabled',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", ("1" if indonesian_enabled else "0",))
        conn.commit()
    return get_subtitle_preferences()


def get_subtitle_language_stats(indonesian_enabled: Optional[bool] = None) -> Dict[str, int]:
    prefs = get_subtitle_preferences()
    if indonesian_enabled is None:
        indonesian_enabled = prefs["indonesian_enabled"]
    with get_connection() as conn:
        rows = conn.execute("""SELECT m.id,
            MAX(CASE WHEN s.language='en' AND s.verified=1 AND COALESCE(s.track_kind,'full')<>'forced' THEN 1 ELSE 0 END) AS has_en,
            MAX(CASE WHEN s.language='id' AND s.verified=1 AND COALESCE(s.track_kind,'full')<>'forced' THEN 1 ELSE 0 END) AS has_id
            FROM media_items m LEFT JOIN media_subtitles s ON s.media_id=m.id GROUP BY m.id""").fetchall()
    stats = {"complete":0,"ready":0,"partial":0,"not_ready":0}
    for row in rows:
        en, ident = bool(row["has_en"]), bool(row["has_id"])
        if not en:
            stats["partial" if ident else "not_ready"] += 1
        elif indonesian_enabled and not ident:
            stats["ready"] += 1
        elif indonesian_enabled and ident:
            stats["complete"] += 1
        else:
            stats["ready"] += 1
    return stats

def get_telemetry_stats() -> Dict[str, Any]:
    version = _classifier_version()
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN id NOT IN (SELECT media_id FROM playlist_items) THEN 1 ELSE 0 END) AS available_for_playlist_count,
                SUM(CASE WHEN id IN (SELECT media_id FROM playlist_items) THEN 1 ELSE 0 END) AS assigned_to_playlist_count,
                SUM(CASE WHEN source_type = 'cloud' THEN 1 ELSE 0 END) AS cloud_count,
                SUM(CASE WHEN source_type = 'local' THEN 1 ELSE 0 END) AS local_count,
                SUM(CASE WHEN has_metadata = 1 THEN 1 ELSE 0 END) AS has_metadata_count,
                SUM(CASE WHEN has_metadata = 0 THEN 1 ELSE 0 END) AS missing_metadata_count,
                SUM(CASE WHEN has_metadata = 0
                          AND COALESCE(content_category, '') IN ('indo', 'indo_movie')
                    THEN 1 ELSE 0 END) AS missing_metadata_source_only_count,
                SUM(CASE WHEN has_metadata = 0
                          AND COALESCE(content_category, '') NOT IN ('indo', 'indo_movie', '', 'needs_review', 'uncategorized')
                          AND COALESCE(classification_status, '') NOT IN ('needs_review', 'uncategorized')
                    THEN 1 ELSE 0 END) AS missing_metadata_actionable_count,
                SUM(CASE WHEN has_metadata = 0
                          AND COALESCE(content_category, '') NOT IN ('indo', 'indo_movie')
                          AND (COALESCE(content_category, '') IN ('', 'needs_review', 'uncategorized')
                               OR COALESCE(classification_status, '') IN ('needs_review', 'uncategorized'))
                    THEN 1 ELSE 0 END) AS missing_metadata_unclassified_count,
                SUM(CASE WHEN has_subtitle = 1 THEN 1 ELSE 0 END) AS has_subtitle_count,
                SUM(CASE WHEN has_subtitle = 0 THEN 1 ELSE 0 END) AS missing_subtitle_count,
                SUM(CASE WHEN content_category = 'uncategorized' THEN 1 ELSE 0 END) AS uncategorized_count,
                SUM(CASE WHEN poster_status IN ('found', 'manual') THEN 1 ELSE 0 END) AS has_poster_count,
                SUM(CASE WHEN COALESCE(poster_status, '') NOT IN ('found', 'manual')
                    THEN 1 ELSE 0 END) AS missing_poster_count,
                SUM(CASE WHEN COALESCE(poster_status, '') NOT IN ('found', 'manual')
                          AND COALESCE(content_category, '') IN ('indo', 'indo_movie')
                    THEN 1 ELSE 0 END) AS missing_poster_source_only_count,
                SUM(CASE WHEN COALESCE(poster_status, '') NOT IN ('found', 'manual')
                          AND COALESCE(content_category, '') NOT IN ('indo', 'indo_movie', '', 'needs_review', 'uncategorized')
                          AND COALESCE(classification_status, '') NOT IN ('needs_review', 'uncategorized')
                    THEN 1 ELSE 0 END) AS missing_poster_actionable_count,
                SUM(CASE WHEN COALESCE(poster_status, '') NOT IN ('found', 'manual')
                          AND COALESCE(content_category, '') NOT IN ('indo', 'indo_movie')
                          AND (COALESCE(content_category, '') IN ('', 'needs_review', 'uncategorized')
                               OR COALESCE(classification_status, '') IN ('needs_review', 'uncategorized'))
                    THEN 1 ELSE 0 END) AS missing_poster_unclassified_count,
                SUM(CASE WHEN content_category = 'indo' THEN 1 ELSE 0 END) AS indo_count,
                SUM(CASE WHEN content_category = 'jav' THEN 1 ELSE 0 END) AS jav_count,
                SUM(CASE WHEN content_category = 'english_adult' THEN 1 ELSE 0 END) AS english_adult_count,
                SUM(CASE WHEN content_category = 'general_movie' THEN 1 ELSE 0 END) AS general_count,
                SUM(CASE WHEN content_category = 'tv_show' THEN 1 ELSE 0 END) AS series_count,
                SUM(CASE WHEN content_category = 'anime' THEN 1 ELSE 0 END) AS anime_count,
                SUM(CASE WHEN content_category = 'donghua' THEN 1 ELSE 0 END) AS donghua_count,
                SUM(CASE WHEN content_category = 'indo_movie' THEN 1 ELSE 0 END) AS indo_movie_count,
                SUM(CASE WHEN is_watched = 1 THEN 1 ELSE 0 END) AS watched_count,
                SUM(CASE WHEN classification_status = 'pending' THEN 1 ELSE 0 END) AS classification_pending_count,
                SUM(CASE WHEN classification_status = 'classified' THEN 1 ELSE 0 END) AS classification_classified_count,
                SUM(CASE WHEN classification_status = 'needs_review' THEN 1 ELSE 0 END) AS classification_needs_review_count,
                SUM(CASE WHEN classification_status = 'manually_classified' THEN 1 ELSE 0 END) AS classification_manual_count,
                SUM(CASE WHEN classification_locked = 0
                          AND classification_status IN ('pending', 'classified', 'needs_review')
                          AND (COALESCE(classifier_version, '') <> ? OR classification_status = 'pending')
                    THEN 1 ELSE 0 END) AS needs_reclassify_count
            FROM media_items
            """,
            (version,),
        ).fetchone()
        pl_count = conn.execute("SELECT COUNT(*) AS cnt FROM playlists").fetchone()["cnt"]

    db_size_kb = round(os.path.getsize(DB_PATH) / 1024, 1) if os.path.exists(DB_PATH) else 0
    d = {k: (row[k] or 0) for k in row.keys()}
    d["playlists_count"] = pl_count or 0
    d["db_size_kb"] = db_size_kb
    return d


def create_playlist_record(name: str, file_name: str, file_path: str, media_ids: List[int]) -> Dict[str, Any]:
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO playlists (name, file_name, file_path, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            (name, file_name, file_path, now, now),
        )
        pl_id = int(cur.lastrowid)
        for idx, mid in enumerate(media_ids):
            conn.execute(
                "INSERT OR IGNORE INTO playlist_items (playlist_id, media_id, sort_order, added_at) VALUES (?, ?, ?, ?)",
                (pl_id, int(mid), idx, now),
            )
        conn.commit()
    return get_playlist_by_id(pl_id)


def add_items_to_playlist(playlist_id: int, media_ids: List[int]) -> Optional[Dict[str, Any]]:
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        pl = conn.execute("SELECT * FROM playlists WHERE id = ?", (playlist_id,)).fetchone()
        if not pl:
            return None
        max_order = conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) AS mx FROM playlist_items WHERE playlist_id = ?",
            (playlist_id,),
        ).fetchone()["mx"]
        for offset, mid in enumerate(media_ids, start=1):
            conn.execute(
                "INSERT OR IGNORE INTO playlist_items (playlist_id, media_id, sort_order, added_at) VALUES (?, ?, ?, ?)",
                (playlist_id, int(mid), max_order + offset, now),
            )
        conn.execute("UPDATE playlists SET updated_at = ? WHERE id = ?", (now, playlist_id))
        conn.commit()
    return get_playlist_by_id(playlist_id)


def remove_item_from_playlist(playlist_id: int, media_id: int) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM playlist_items WHERE playlist_id = ? AND media_id = ?",
            (playlist_id, media_id),
        )
        conn.execute("UPDATE playlists SET updated_at = ? WHERE id = ?", (now, playlist_id))
        conn.commit()


def delete_playlist_record(playlist_id: int) -> None:
    with get_connection() as conn:
        row = conn.execute("SELECT file_path FROM playlists WHERE id = ?", (playlist_id,)).fetchone()
        if row and row["file_path"] and os.path.exists(row["file_path"]):
            try:
                os.remove(row["file_path"])
            except Exception:
                pass
        conn.execute("DELETE FROM playlists WHERE id = ?", (playlist_id,))
        conn.commit()


def get_playlist_by_id(playlist_id: int) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        pl = conn.execute("SELECT * FROM playlists WHERE id = ?", (playlist_id,)).fetchone()
        if not pl:
            return None
        items = conn.execute(
            """
            SELECT m.* FROM media_items m
            JOIN playlist_items pi ON pi.media_id = m.id
            WHERE pi.playlist_id = ?
            ORDER BY pi.sort_order ASC, pi.id ASC
            """,
            (playlist_id,),
        ).fetchall()
        pl_map = _get_media_playlist_map(conn)
    d = dict(pl)
    d["items"] = [serialize_row(r, pl_map) for r in items]
    d["item_count"] = len(d["items"])
    return d


def get_all_playlists() -> List[Dict[str, Any]]:
    with get_connection() as conn:
        pls = conn.execute("SELECT id FROM playlists ORDER BY updated_at DESC, id DESC").fetchall()
    return [p for p in (get_playlist_by_id(r["id"]) for r in pls) if p]


def create_db_backup() -> Dict[str, Any]:
    os.makedirs(BACKUP_DIR, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    fname = f"torbox_hub_backup_{ts}.db"
    counter = 2
    while os.path.exists(os.path.join(BACKUP_DIR, fname)):
        fname = f"torbox_hub_backup_{ts}_{counter}.db"
        counter += 1
    dest = os.path.join(BACKUP_DIR, fname)
    with get_connection() as conn:
        bconn = sqlite3.connect(dest)
        conn.backup(bconn)
        bconn.close()
    main_check = None
    try:
        main_check = sqlite3.connect(dest, timeout=30)
        integrity = main_check.execute("PRAGMA integrity_check;").fetchone()
        if not integrity or str(integrity[0]).lower() != "ok":
            raise RuntimeError("Main database backup failed integrity verification.")
    except Exception:
        try:
            os.remove(dest)
        except OSError:
            pass
        raise
    finally:
        if main_check is not None:
            try:
                main_check.close()
            except Exception:
                pass
    smart_sidecar = ""
    smart_db_path = os.path.join(DB_DIR, "smart_app.db")
    if os.path.isfile(smart_db_path):
        try:
            import smart_news_db as smart_db

            candidate = dest[:-3] + ".smart.db" if dest.endswith(".db") else dest + ".smart.db"
            if not smart_db.backup_to(candidate):
                raise RuntimeError("Smart App database backup failed.")
            smart_check = sqlite3.connect(candidate, timeout=30)
            try:
                integrity = smart_check.execute("PRAGMA integrity_check;").fetchone()
                if not integrity or str(integrity[0]).lower() != "ok":
                    raise RuntimeError("Smart App database backup failed integrity verification.")
            finally:
                smart_check.close()
            smart_sidecar = candidate
        except Exception as exc:
            for leftover in (dest, dest[:-3] + ".smart.db"):
                try:
                    if os.path.isfile(leftover):
                        os.remove(leftover)
                except OSError:
                    pass
            raise RuntimeError(
                "Backup aborted: the Smart App database sidecar could not be verified."
            ) from exc
    result = {
        "backup_file": fname,
        "size_kb": round(os.path.getsize(dest) / 1024, 1),
        "has_smart": bool(smart_sidecar),
    }
    if smart_sidecar:
        result["smart_size_kb"] = round(os.path.getsize(smart_sidecar) / 1024, 1)
    return result


def list_db_backups() -> List[Dict[str, Any]]:
    os.makedirs(BACKUP_DIR, exist_ok=True)
    result = []
    for f in sorted(os.listdir(BACKUP_DIR), reverse=True):
        if f.endswith(".db") and not f.endswith(".smart.db"):
            fp = os.path.join(BACKUP_DIR, f)
            st = os.stat(fp)
            smart_sidecar = os.path.join(BACKUP_DIR, f[:-3] + ".smart.db")
            has_smart = os.path.isfile(smart_sidecar)
            entry = {
                "file_name": f,
                "created_at": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                "size_kb": round(st.st_size / 1024, 1),
                "has_smart": has_smart,
            }
            if has_smart:
                entry["smart_size_kb"] = round(os.path.getsize(smart_sidecar) / 1024, 1)
            result.append(entry)
    return result


def restore_db_backup(file_name: str) -> bool:
    return bool(restore_db_backup_with_report(file_name).get("ok"))


def restore_db_backup_with_report(file_name: str) -> Dict[str, Any]:
    """Restore a backup and report whether its Smart sidecar was present/restored."""
    safe_name = os.path.basename(file_name or "").strip()
    report: Dict[str, Any] = {
        "ok": False,
        "has_smart": False,
        "smart_restored": False,
        "smart_untouched": False,
        "error": "",
    }
    if not safe_name or not safe_name.endswith(".db") or safe_name.endswith(".smart.db"):
        report["error"] = "Invalid backup file name."
        return report
    src = os.path.join(BACKUP_DIR, safe_name)
    if not os.path.isfile(src):
        report["error"] = "Backup file was not found."
        return report
    smart_sidecar = os.path.join(BACKUP_DIR, safe_name[:-3] + ".smart.db")
    has_smart = os.path.isfile(smart_sidecar)
    report["has_smart"] = has_smart
    smart_exists = os.path.isfile(os.path.join(DB_DIR, "smart_app.db"))
    if not has_smart and smart_exists:
        # Phase 4 fail-closed rule: never restore a main-only snapshot over a
        # live Smart DB when its paired sidecar is absent.
        report["smart_untouched"] = True
        report["error"] = (
            "Backup has no Smart App sidecar; restore aborted to avoid a mismatched pair."
        )
        return report
    if has_smart:
        smart_check = None
        try:
            smart_check = sqlite3.connect(smart_sidecar, timeout=30)
            integrity = smart_check.execute("PRAGMA integrity_check;").fetchone()
            if not integrity or str(integrity[0]).lower() != "ok":
                report["error"] = "Smart App sidecar failed integrity verification."
                return report
        except Exception:
            report["error"] = "Smart App sidecar could not be verified."
            return report
        finally:
            if smart_check is not None:
                try:
                    smart_check.close()
                except Exception:
                    pass
    src_conn = None
    try:
        src_conn = sqlite3.connect(src, timeout=30)
        integrity = src_conn.execute("PRAGMA integrity_check;").fetchone()
        if not integrity or str(integrity[0]).lower() != "ok":
            report["error"] = "Main backup failed integrity verification."
            return report
        if os.path.exists(DB_PATH):
            backup = create_db_backup()
            if not backup or not backup.get("backup_file"):
                report["error"] = "Pre-restore backup failed; restore aborted."
                return report
        with get_connection() as dst_conn:
            src_conn.backup(dst_conn)
        if has_smart:
            import smart_news_db as smart_db

            if not smart_db.restore_from(smart_sidecar):
                report["error"] = "Smart App sidecar restore failed."
                return report
            report["smart_restored"] = True
        else:
            report["smart_untouched"] = True
        report["ok"] = True
        return report
    except Exception:
        report["error"] = "Database restore failed."
        return report
    finally:
        if src_conn is not None:
            try:
                src_conn.close()
            except Exception:
                pass


def run_db_maintenance() -> Dict[str, Any]:
    removed_local = 0
    cleared_subs = verify_subtitle_files()
    with get_connection() as conn:
        local_rows = conn.execute(
            "SELECT * FROM media_items WHERE source_type = 'local'"
        ).fetchall()
        for r in local_rows:
            fp = r["file_path"]
            parent_dir = os.path.dirname(os.path.abspath(fp)) if fp else ""
            if fp and os.path.isdir(parent_dir) and not os.path.exists(fp):
                # A DB row whose file vanished is treated as a removal so the
                # catalog badge can say "WAS IN LIBRARY" instead of forgetting it.
                # A missing parent folder may be an unavailable drive, so do not
                # infer that its contents were deleted.
                if _insert_media_tombstone(conn, dict(r), reason="missing_local_file"):
                    conn.execute("DELETE FROM playlist_items WHERE media_id = ?", (r["id"],))
                    removed_local += conn.execute(
                        "DELETE FROM media_items WHERE id = ?", (r["id"],)
                    ).rowcount
        pruned_tombstones = _prune_media_tombstones(conn)
        conn.execute("DELETE FROM playlist_items WHERE media_id NOT IN (SELECT id FROM media_items)")
        consolidated = consolidate_series_groups(conn)
        conn.commit()

    _run_vacuum_standalone()
    return {
        "removed_missing_local_files": removed_local,
        "cleared_missing_subtitles": cleared_subs,
        "consolidated_series_items": consolidated,
        "pruned_tombstones": pruned_tombstones,
    }


def _clear_cache_folders(clear_subtitles: bool = False) -> int:
    removed_files = 0
    subfolders = ["posters", "samples"] + (["subtitles"] if clear_subtitles else [])
    for sub in subfolders:
        target_dir = os.path.join(CACHE_DIR, sub)
        if not os.path.isdir(target_dir):
            continue
        for fn in os.listdir(target_dir):
            if fn == ".gitkeep":
                continue
            fp = os.path.join(target_dir, fn)
            if os.path.isfile(fp):
                try:
                    os.remove(fp)
                    removed_files += 1
                except OSError:
                    pass
    return removed_files


def reset_all_metadata() -> Dict[str, Any]:
    # Mandatory verified backup before mass metadata reset — fail closed.
    backup = create_db_backup()
    if not backup or not backup.get("backup_file"):
        raise RuntimeError("Pre-reset backup failed; metadata reset aborted.")
    now = datetime.now().isoformat(timespec="seconds")
    # Only reset rows whose metadata came from a known automated provider.
    # Manual / user-curated / discovery-sourced rows and locked items are
    # left untouched.
    _RESETTABLE_SOURCES = (
        "tmdb", "tvmaze", "anilist", "theporndb", "theporndb_jav",
        "stashdb", "javdatabase", "jav_provider", "adult_provider", "adult_scene_parser",
        "filename_parser", "jav_code_parser", "anime_parser",
        "indo_keyword_classifier", "unmatched_adult_fallback",
        "provider_match_repair", "tmdb_unavailable",
    )
    marks = ",".join("?" for _ in _RESETTABLE_SOURCES)
    with get_connection() as conn:
        cur = conn.execute(
            f"""
            UPDATE media_items SET
                title = file_name,
                series_title = NULL,
                code_id = NULL,
                original_title = NULL,
                year = NULL,
                release_date = NULL,
                runtime = 0,
                studio = NULL,
                director = NULL,
                plot = NULL,
                content_category = 'uncategorized',
                season_num = NULL,
                episode_num = NULL,
                tmdb_id = NULL,
                anilist_id = NULL,
                is_adult = 0,
                poster_url = CASE WHEN poster_is_manual=1 OR poster_source='built_in'
                                  THEN poster_url ELSE NULL END,
                local_poster_path = CASE WHEN poster_is_manual=1 OR poster_source='built_in'
                                         THEN local_poster_path ELSE NULL END,
                samples_json = '[]',
                actresses_json = '[]',
                genres_json = '[]',
                rating = 0.0,
                has_metadata = 0,
                metadata_source = 'none',
                updated_at = ?
            WHERE lower(coalesce(metadata_source,'none')) IN ({marks})
              AND coalesce(title_is_manual,0)=0
              AND coalesce(classification_locked,0)=0
            """,
            (now, *_RESETTABLE_SOURCES),
        )
        affected = cur.rowcount
        conn.execute("DELETE FROM series_season_cache")
        conn.execute("DELETE FROM series_meta")
        conn.commit()
    try:
        import smart_news_db as smart_db

        smart_db.reset_taste_data()
    except Exception:
        pass
    cleared_cache = _clear_cache_folders(clear_subtitles=False)
    verify_subtitle_files()
    return {"reset_items": affected, "cleared_cache_files": cleared_cache, "backup": backup}


def erase_all_media_data() -> Dict[str, Any]:
    # Mandatory verified backup before full data wipe — fail closed.
    backup = create_db_backup()
    if not backup or not backup.get("backup_file"):
        raise RuntimeError("Pre-erase backup failed; erase aborted.")
    with get_connection() as conn:
        deleted_media = conn.execute("DELETE FROM media_items").rowcount
        deleted_playlists = conn.execute("DELETE FROM playlists").rowcount
        # A full erase is a deliberate reset, not a removal of individual
        # titles, so the "WAS IN LIBRARY" history is cleared as well.
        deleted_tombstones = conn.execute("DELETE FROM media_tombstones").rowcount
        conn.execute("DELETE FROM series_season_cache")
        conn.execute("DELETE FROM series_meta")
        conn.execute(
            "DELETE FROM sqlite_sequence WHERE name IN "
            "('media_items', 'playlists', 'playlist_items', 'media_tombstones')"
        )
        conn.commit()

    _run_vacuum_standalone()

    smart_data_cleared: Dict[str, int] = {}
    try:
        import smart_news_db as smart_db

        smart_data_cleared = smart_db.erase_private_data()
    except Exception:
        smart_data_cleared = {}

    cleared_cache = _clear_cache_folders(clear_subtitles=True)
    if os.path.isdir(PLAYLIST_DIR):
        for fn in os.listdir(PLAYLIST_DIR):
            if fn.endswith(".m3u"):
                try:
                    os.remove(os.path.join(PLAYLIST_DIR, fn))
                except OSError:
                    pass

    return {
        "deleted_media": deleted_media,
        "deleted_playlists": deleted_playlists,
        "deleted_tombstones": deleted_tombstones,
        "cleared_cache_files": cleared_cache,
        "smart_data_cleared": smart_data_cleared,
        "backup": backup,
    }

def delete_media_record_and_cache(media_id: int) -> Optional[Dict[str, Any]]:
    """
    Menghapus record media dari database (beserta relasi playlist_items via ON DELETE CASCADE)
    serta membersihkan file cache poster dan subtitle terkait.
    Mengembalikan dict data item sebelum dihapus agar caller (app.py) bisa menghapus file fisiknya.
    """
    item = get_media_item(media_id)
    if not item:
        return None

    # 1. Hapus cache poster lokal jika ada
    poster_path = item.get("local_poster_path")
    if poster_path and os.path.isfile(poster_path):
        try:
            os.remove(poster_path)
        except OSError:
            pass

    # 2. Hapus cache subtitle lokal (hanya jika berada di dalam folder CACHE_DIR/subtitles)
    sub_path = item.get("subtitle_path") or ""
    sub_cache_dir = os.path.abspath(os.path.join(CACHE_DIR, "subtitles"))
    if sub_path and not sub_path.startswith("embedded://"):
        abs_sub = os.path.abspath(sub_path)
        if abs_sub.startswith(sub_cache_dir) and os.path.isfile(abs_sub):
            try:
                os.remove(abs_sub)
            except OSError:
                pass

    # 3. Hapus dari SQLite (playlist_items otomatis terhapus karena ON DELETE CASCADE)
    with get_connection() as conn:
        _insert_media_tombstone(conn, item, reason="record_delete")
        _prune_media_tombstones(conn)
        conn.execute("DELETE FROM media_items WHERE id = ?", (media_id,))
        conn.commit()

    return item


# --- Media tombstones -------------------------------------------------------
# Deleting a title used to erase every trace of it, so the catalog badge fell
# straight back to "NOT IN LIBRARY". A tombstone keeps just enough identity
# (title, file name, code, series/season/episode) to show "WAS IN LIBRARY"
# without retaining the stream URL or the media row itself.
# Tombstones are the durable record that a title was previously in the user's
# library. Keep them indefinitely so Discovery/Roxxy can continue showing that
# history after the source file is removed.

_TOMBSTONE_VIDEO_SUFFIXES = {
    ".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v", ".ts", ".wmv",
    ".mpg", ".mpeg", ".flv",
}


def _tombstone_match_key(value: Any) -> str:
    """Fold a title or file name into a comparison key, mirroring Roxxy."""
    text = str(value or "").strip()
    stem, extension = os.path.splitext(text)
    if extension.casefold() in _TOMBSTONE_VIDEO_SUFFIXES:
        text = stem
    text = re.sub(r"[^0-9a-z]+", " ", text.casefold())
    key = " ".join(text.split())
    if len(key) < 6 or not any(ch.isalpha() for ch in key):
        return ""
    return key


def _tombstone_int(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _tombstone_hash_key(*parts: Any) -> str:
    """Stable hash for items whose title/file name is too short to match.

    A tiny title like "Joey" or "Binor" used to yield an empty identity, so the
    tombstone insert silently failed after the physical file was already gone.
    Hashing the unique key keeps the history durable without weakening catalog
    matching, which still uses the human-readable keys above.
    """
    raw = "\x1f".join(str(part or "").strip().casefold() for part in parts)
    if not raw.replace("\x1f", "").strip():
        return ""
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def _media_tombstone_identity(item: Dict[str, Any]) -> str:
    """Stable key so re-deleting the same title refreshes one row, not many."""
    code = str(item.get("code_id") or "").strip().upper()
    if code:
        return f"code:{code}"
    title_key = _tombstone_match_key(item.get("title"))
    file_key = _tombstone_match_key(item.get("file_name"))
    series_key = _tombstone_match_key(item.get("series_title"))
    season = _tombstone_int(item.get("season_num"))
    episode = _tombstone_int(item.get("episode_num"))
    if season is not None and episode is not None:
        base = series_key or title_key or file_key
        if base:
            return f"episode:{base}|s{season}|e{episode}"
    key = title_key or file_key
    if key:
        return f"title:{key}"
    unique_key = str(item.get("unique_key") or "").strip()
    if unique_key:
        return f"unique:{_tombstone_hash_key(unique_key)}"
    digest = _tombstone_hash_key(
        item.get("title"),
        item.get("file_name"),
        item.get("series_title"),
        item.get("source_type"),
        item.get("torbox_kind"),
        item.get("torbox_item_id"),
    )
    return f"hash:{digest}" if digest else ""


def _insert_media_tombstone(
    conn: sqlite3.Connection, item: Dict[str, Any], reason: str = "deleted"
) -> int:
    if not isinstance(item, dict):
        return 0
    identity = _media_tombstone_identity(item)
    if not identity:
        return 0
    now = datetime.now().isoformat(timespec="seconds")
    metadata_fields = (
        "source_type", "original_title", "release_date", "runtime", "studio",
        "director", "plot", "is_adult", "has_metadata", "metadata_source",
        "poster_url", "samples_json", "actresses_json", "genres_json", "rating",
        "rating_star", "is_watched", "has_subtitle", "subtitle_lang",
        "subtitle_source",
    )
    metadata_snapshot = {
        field: item.get(field)
        for field in metadata_fields
        if field in item and item.get(field) is not None
    }
    metadata_json = json.dumps(metadata_snapshot, ensure_ascii=False, default=str)
    conn.execute(
        """
        INSERT INTO media_tombstones (
            identity_key, title, file_name, code_id, series_title, season_num,
            episode_num, year, tmdb_id, anilist_id, content_category,
            torbox_kind, torbox_item_id, unique_key, delete_reason, metadata_json, deleted_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(identity_key) DO UPDATE SET
            title = excluded.title,
            file_name = excluded.file_name,
            code_id = excluded.code_id,
            series_title = excluded.series_title,
            season_num = excluded.season_num,
            episode_num = excluded.episode_num,
            year = excluded.year,
            tmdb_id = excluded.tmdb_id,
            anilist_id = excluded.anilist_id,
            content_category = excluded.content_category,
            torbox_kind = excluded.torbox_kind,
            torbox_item_id = excluded.torbox_item_id,
            unique_key = excluded.unique_key,
            delete_reason = excluded.delete_reason,
            metadata_json = excluded.metadata_json,
            deleted_at = excluded.deleted_at
        """,
        (
            identity,
            item.get("title"),
            item.get("file_name"),
            str(item.get("code_id") or "").strip().upper() or None,
            item.get("series_title"),
            _tombstone_int(item.get("season_num")),
            _tombstone_int(item.get("episode_num")),
            _tombstone_int(item.get("year")),
            _tombstone_int(item.get("tmdb_id")),
            _tombstone_int(item.get("anilist_id")),
            item.get("content_category"),
            item.get("torbox_kind"),
            str(item.get("torbox_item_id") or "").strip() or None,
            item.get("unique_key"),
            str(reason or "deleted"),
            metadata_json,
            now,
        ),
    )
    return 1


def _prune_media_tombstones(conn: sqlite3.Connection) -> int:
    """Keep prior-library history indefinitely; return zero for legacy callers."""
    return 0


def add_media_tombstone(item: Dict[str, Any], reason: str = "deleted") -> int:
    """Remember a removed title so catalog badges can show "WAS IN LIBRARY"."""
    identity = _media_tombstone_identity(item) if isinstance(item, dict) else ""
    if not identity:
        LOGGER.warning(
            "Tombstone could not be saved: empty identity (media_id=%s title=%r file=%r).",
            (item or {}).get("id") if isinstance(item, dict) else None,
            (item or {}).get("title") if isinstance(item, dict) else None,
            (item or {}).get("file_name") if isinstance(item, dict) else None,
        )
        return 0
    last_error: Optional[BaseException] = None
    # A background sync can hold a write lock longer than busy_timeout. Retry
    # briefly instead of losing the history after the source file is gone.
    for attempt, delay in enumerate((0.0, 0.25, 0.75), start=1):
        if delay:
            time.sleep(delay)
        try:
            with get_connection() as conn:
                inserted = _insert_media_tombstone(conn, item, reason)
                _prune_media_tombstones(conn)
                conn.commit()
            return inserted
        except sqlite3.OperationalError as exc:
            last_error = exc
            LOGGER.warning(
                "Tombstone save failed (attempt %s/3, media_id=%s): %s",
                attempt,
                item.get("id"),
                exc,
            )
    LOGGER.error(
        "Tombstone still failed after 3 attempts (media_id=%s): %s",
        item.get("id"),
        last_error,
    )
    return 0


_DELETION_EVENT_FIELDS = (
    "id, media_id, title, file_name, source_type, torbox_kind, playlist_id, "
    "action, status, requested_local, requested_remote, local_deleted, "
    "remote_deleted, tombstoned, tombstone_failed, error, created_at"
)
_DELETION_STATUSES = {"deleted", "skipped", "failed"}


def _optional_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def record_media_deletion_event(
    item: Optional[Dict[str, Any]],
    status: str,
    *,
    media_id: Optional[int] = None,
    playlist_id: Optional[int] = None,
    action: str = "physical_delete",
    requested_local: bool = False,
    requested_remote: bool = False,
    local_deleted: bool = False,
    remote_deleted: bool = False,
    tombstoned: bool = False,
    tombstone_failed: bool = False,
    error: str = "",
) -> int:
    """Append one durable outcome of a deletion attempt.

    Batch results used to live only in the HTTP response, so a failed tombstone
    left no trace after the dialog closed. This audit row is best-effort: the
    deletion itself must never be aborted because reporting is unavailable.
    """
    data = item if isinstance(item, dict) else {}
    resolved_id = media_id if media_id is not None else _optional_int(data.get("id"))
    normalized = str(status or "").strip().lower()
    if normalized not in _DELETION_STATUSES:
        normalized = "failed"
    title = str(data.get("title") or data.get("file_name") or "").strip()
    file_name = str(data.get("file_name") or "").strip()
    source = str(data.get("source_type") or "").strip().lower()
    kind = str(data.get("torbox_kind") or "").strip().lower()
    message = str(error or "").strip()[:500] or None
    try:
        with get_connection() as conn:
            conn.execute(
                """
                INSERT INTO media_deletion_events (
                    media_id, title, file_name, source_type, torbox_kind, playlist_id,
                    action, status, requested_local, requested_remote, local_deleted,
                    remote_deleted, tombstoned, tombstone_failed, error, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    resolved_id,
                    title[:300] or None,
                    file_name[:300] or None,
                    source[:20] or None,
                    kind[:20] or None,
                    _optional_int(playlist_id),
                    str(action or "physical_delete")[:40],
                    normalized,
                    1 if requested_local else 0,
                    1 if requested_remote else 0,
                    1 if local_deleted else 0,
                    1 if remote_deleted else 0,
                    1 if tombstoned else 0,
                    1 if tombstone_failed else 0,
                    message,
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            conn.commit()
        return 1
    except sqlite3.Error as exc:
        LOGGER.warning(
            "Deletion audit failed to save (media_id=%s, status=%s): %s",
            resolved_id,
            normalized,
            exc,
        )
        return 0


def query_media_deletion_events(
    limit: int = 50,
    status: str = "",
    source_type: str = "",
    date_from: str = "",
) -> List[Dict[str, Any]]:
    """Newest-first deletion audit rows, optionally filtered."""
    try:
        cap = max(1, min(500, int(limit)))
    except (TypeError, ValueError):
        cap = 50
    clauses = ["1=1"]
    params: List[Any] = []
    normalized = str(status or "").strip().lower()
    if normalized in _DELETION_STATUSES:
        clauses.append("status = ?")
        params.append(normalized)
    source = str(source_type or "").strip().lower()
    if source in {"local", "cloud"}:
        clauses.append("source_type = ?")
        params.append(source)
    since = str(date_from or "").strip()
    if since:
        clauses.append("created_at >= ?")
        params.append(since)
    params.append(cap)
    try:
        with get_connection() as conn:
            rows = conn.execute(
                f"SELECT {_DELETION_EVENT_FIELDS} FROM media_deletion_events "
                f"WHERE {' AND '.join(clauses)} ORDER BY id DESC LIMIT ?",
                tuple(params),
            ).fetchall()
    except sqlite3.Error:
        return []
    return [dict(r) for r in rows]



def get_media_deletion_report(days: int = 7, limit: int = 30) -> Dict[str, Any]:
    """Aggregate deletion audit rows for the Intelligence report."""
    try:
        window_days = max(1, min(365, int(days or 7)))
    except (TypeError, ValueError):
        window_days = 7
    try:
        cap = max(1, min(200, int(limit)))
    except (TypeError, ValueError):
        cap = 30
    since = (datetime.now() - timedelta(days=window_days)).isoformat(timespec="seconds")
    counts = {"deleted": 0, "skipped": 0, "failed": 0, "tombstone_failed": 0}
    by_source: List[Dict[str, Any]] = []
    daily: List[Dict[str, Any]] = []
    recent: List[Dict[str, Any]] = []
    tombstone_failures: List[Dict[str, Any]] = []
    tombstone_recent: List[Dict[str, Any]] = []
    tombstone_total = 0
    tombstone_latest = ""
    all_time_total = 0
    try:
        with get_connection() as conn:
            for row in conn.execute(
                "SELECT status, COUNT(*) AS total FROM media_deletion_events "
                "WHERE created_at >= ? GROUP BY status",
                (since,),
            ):
                if row["status"] in counts:
                    counts[row["status"]] = int(row["total"] or 0)
            failed_row = conn.execute(
                "SELECT COUNT(*) FROM media_deletion_events "
                "WHERE created_at >= ? AND tombstone_failed = 1",
                (since,),
            ).fetchone()
            counts["tombstone_failed"] = int(failed_row[0] or 0) if failed_row else 0

            source_map: Dict[str, Dict[str, Any]] = {}
            for row in conn.execute(
                "SELECT COALESCE(NULLIF(source_type, ''), 'unknown') AS source, "
                "status, COUNT(*) AS total FROM media_deletion_events "
                "WHERE created_at >= ? GROUP BY source, status",
                (since,),
            ):
                key = str(row["source"] or "unknown")
                bucket = source_map.setdefault(
                    key,
                    {"source": key, "total": 0, "deleted": 0, "skipped": 0, "failed": 0},
                )
                value = int(row["total"] or 0)
                bucket["total"] += value
                if row["status"] in _DELETION_STATUSES:
                    bucket[row["status"]] += value
            by_source = sorted(
                source_map.values(), key=lambda entry: (-entry["total"], entry["source"])
            )

            daily_map: Dict[str, Dict[str, Any]] = {}
            for row in conn.execute(
                "SELECT substr(created_at, 1, 10) AS day, status, COUNT(*) AS total "
                "FROM media_deletion_events WHERE created_at >= ? "
                "GROUP BY day, status ORDER BY day DESC",
                (since,),
            ):
                day = str(row["day"] or "")
                bucket = daily_map.setdefault(
                    day, {"date": day, "deleted": 0, "skipped": 0, "failed": 0}
                )
                if row["status"] in _DELETION_STATUSES:
                    bucket[row["status"]] = int(row["total"] or 0)
            daily = sorted(daily_map.values(), key=lambda entry: entry["date"], reverse=True)

            recent = [
                dict(row)
                for row in conn.execute(
                    f"SELECT {_DELETION_EVENT_FIELDS} FROM media_deletion_events "
                    "WHERE created_at >= ? ORDER BY id DESC LIMIT ?",
                    (since, cap),
                ).fetchall()
            ]
            tombstone_failures = [
                dict(row)
                for row in conn.execute(
                    f"SELECT {_DELETION_EVENT_FIELDS} FROM media_deletion_events "
                    "WHERE created_at >= ? AND tombstone_failed = 1 "
                    "ORDER BY id DESC LIMIT 10",
                    (since,),
                ).fetchall()
            ]

            row = conn.execute(
                "SELECT COUNT(*) AS total, MAX(deleted_at) AS latest FROM media_tombstones"
            ).fetchone()
            if row:
                tombstone_total = int(row["total"] or 0)
                tombstone_latest = str(row["latest"] or "")
            for row in conn.execute(
                "SELECT title, file_name, content_category, delete_reason, deleted_at, "
                "metadata_json FROM media_tombstones ORDER BY deleted_at DESC, id DESC LIMIT 10"
            ).fetchall():
                entry = dict(row)
                snapshot = entry.pop("metadata_json", "") or ""
                source = ""
                if snapshot:
                    try:
                        parsed = json.loads(snapshot)
                        if isinstance(parsed, dict):
                            source = str(parsed.get("source_type") or "")
                    except (TypeError, ValueError):
                        source = ""
                entry["source_type"] = source
                tombstone_recent.append(entry)
            all_time_total = int(
                conn.execute("SELECT COUNT(*) FROM media_deletion_events").fetchone()[0] or 0
            )
    except sqlite3.Error:
        # Pre-audit snapshots may not have the table yet; the view stays empty.
        pass
    return {
        "window_days": window_days,
        "since": since,
        "totals": {
            "total": counts["deleted"] + counts["skipped"] + counts["failed"],
            **counts,
        },
        "all_time_total": all_time_total,
        "by_source": by_source,
        "daily": daily,
        "recent": recent,
        "tombstone_failures": tombstone_failures,
        "tombstones": {"total": tombstone_total, "latest_at": tombstone_latest},
        "tombstone_recent": tombstone_recent,
    }


def archive_media_items(media_ids: List[int], reason: str) -> int:
    """Move Library rows to durable tombstones in one transaction."""
    ids: List[int] = []
    for raw_id in media_ids or []:
        try:
            media_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        if media_id > 0 and media_id not in ids:
            ids.append(media_id)
    if not ids:
        return 0

    archived = 0
    with get_connection() as conn:
        for media_id in ids:
            row = conn.execute("SELECT * FROM media_items WHERE id = ?", (media_id,)).fetchone()
            if not row or not _insert_media_tombstone(conn, dict(row), reason=reason):
                continue
            conn.execute("DELETE FROM playlist_items WHERE media_id = ?", (media_id,))
            archived += conn.execute(
                "DELETE FROM media_items WHERE id = ?", (media_id,)
            ).rowcount
        conn.commit()
    return archived


_TOMBSTONE_PUBLIC_FIELDS = (
    "title, file_name, code_id, series_title, season_num, episode_num, year, "
    "tmdb_id, anilist_id, content_category, delete_reason, deleted_at"
)


def get_media_tombstone_marks(limit: Optional[int] = None) -> List[Dict[str, Any]]:
    """Removed-title marks for the browser catalog matcher (no URLs/secrets)."""
    cap = max(1, int(limit)) if limit is not None else None
    try:
        with get_connection() as conn:
            query = f"SELECT {_TOMBSTONE_PUBLIC_FIELDS} FROM media_tombstones ORDER BY id DESC"
            if cap is not None:
                query += " LIMIT ?"
                rows = conn.execute(query, (cap,)).fetchall()
            else:
                rows = conn.execute(query).fetchall()
    except sqlite3.OperationalError:
        return []
    return [dict(r) for r in rows]



def query_media_tombstones(
    search: str = "", category: str = "", limit: int = 20
) -> List[Dict[str, Any]]:
    """Title search over removed items, used for the adult detail hint."""
    clauses = ["1=1"]
    params: List[Any] = []
    term = str(search or "").strip()
    if term:
        like = f"%{term}%"
        clauses.append("(title LIKE ? OR file_name LIKE ? OR series_title LIKE ?)")
        params.extend([like, like, like])
    if category and category != "all":
        clauses.append("content_category = ?")
        params.append(category)
    cap = max(1, min(int(limit), 200))
    params.append(cap)
    try:
        with get_connection() as conn:
            rows = conn.execute(
                f"""
                SELECT {_TOMBSTONE_PUBLIC_FIELDS}
                FROM media_tombstones
                WHERE {' AND '.join(clauses)}
                ORDER BY id DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
    except sqlite3.OperationalError:
        return []
    return [dict(r) for r in rows]


def upsert_promo_ad_candidate(
    entry: Dict[str, Any],
    reason: str,
    conn: Optional[sqlite3.Connection] = None,
) -> int:
    """Record a detected promo/ad video without adding it to media_items.

    A previously dismissed row stays dismissed. Only a changed size or reason
    rewrites the stored detection fields; ``last_seen_at`` tracks every scan.
    """
    own_conn = conn is None
    if own_conn:
        conn = get_connection()
    now = datetime.now().isoformat(timespec="seconds")
    uk = str(entry.get("unique_key") or "").strip()
    if not uk:
        uk = f"{entry.get('source_type') or 'unknown'}:{entry.get('file_path') or entry.get('file_name') or now}"
    incoming_size = int(entry.get("file_size") or 0)
    incoming_reason = str(reason or "Bundled promo/ad video")
    try:
        conn.execute(
            """
            INSERT INTO promo_ad_candidates (
                unique_key, source_type, torbox_kind, torbox_item_id, torbox_file_id,
                parent_name, file_name, file_path, file_size, reason, dismissed, detected_at,
                last_seen_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            ON CONFLICT(unique_key) DO UPDATE SET
                file_size = CASE WHEN promo_ad_candidates.file_size <> excluded.file_size
                                 THEN excluded.file_size ELSE promo_ad_candidates.file_size END,
                reason = CASE WHEN promo_ad_candidates.reason <> excluded.reason
                              THEN excluded.reason ELSE promo_ad_candidates.reason END,
                parent_name = COALESCE(NULLIF(excluded.parent_name, ''), promo_ad_candidates.parent_name),
                file_path = COALESCE(NULLIF(excluded.file_path, ''), promo_ad_candidates.file_path),
                last_seen_at = excluded.last_seen_at
            """,
            (
                uk,
                str(entry.get("source_type") or "cloud"),
                entry.get("torbox_kind"),
                str(entry.get("torbox_item_id")) if entry.get("torbox_item_id") is not None else None,
                str(entry.get("torbox_file_id")) if entry.get("torbox_file_id") is not None else None,
                entry.get("parent_name") or "",
                entry.get("file_name") or "promo.mp4",
                entry.get("file_path") or "",
                incoming_size,
                incoming_reason,
                now,
                now,
            ),
        )
        row = conn.execute("SELECT id FROM promo_ad_candidates WHERE unique_key = ?", (uk,)).fetchone()
        if own_conn:
            conn.commit()
        return int(row[0]) if row else 0
    finally:
        if own_conn:
            conn.close()


def list_promo_ad_candidates(include_dismissed: bool = False) -> List[Dict[str, Any]]:
    """Return promo/ad video candidates queued for Intelligence cleanup."""
    clause = "" if include_dismissed else "WHERE dismissed = 0"
    try:
        with get_connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM promo_ad_candidates {clause} ORDER BY id DESC"
            ).fetchall()
        return [dict(r) for r in rows]
    except sqlite3.OperationalError:
        return []


def get_promo_ad_candidate(candidate_id: int) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM promo_ad_candidates WHERE id = ?", (int(candidate_id),)
        ).fetchone()
    return dict(row) if row else None


def delete_promo_ad_candidate_row(candidate_id: int) -> None:
    with get_connection() as conn:
        conn.execute("DELETE FROM promo_ad_candidates WHERE id = ?", (int(candidate_id),))
        conn.commit()


def dismiss_promo_ad_candidate(candidate_id: int) -> bool:
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE promo_ad_candidates SET dismissed = 1 WHERE id = ?", (int(candidate_id),)
        )
        conn.commit()
        return cur.rowcount > 0


def scan_existing_media_for_promo_ads() -> Dict[str, Any]:
    """Move any existing promo/ad rows from media_items into promo_ad_candidates."""
    from promo_ad_detector import detect_promo_ad_video
    from task_state import TASK_MGR

    moved = 0
    with get_connection() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT id, unique_key, source_type, torbox_kind, torbox_item_id, torbox_file_id, "
                "parent_name, file_name, file_path, file_size FROM media_items"
            ).fetchall()
        ]
        max_by_group: Dict[str, int] = {}
        for row in rows:
            gkey = (
                f"{row.get('torbox_kind')}:{row.get('torbox_item_id')}"
                if row.get("torbox_item_id")
                else f"local:{os.path.dirname(str(row.get('file_path') or ''))}"
            )
            sz = int(row.get("file_size") or 0)
            if sz > max_by_group.get(gkey, 0):
                max_by_group[gkey] = sz

        for row in rows:
            TASK_MGR.raise_if_cancelled()
            gkey = (
                f"{row.get('torbox_kind')}:{row.get('torbox_item_id')}"
                if row.get("torbox_item_id")
                else f"local:{os.path.dirname(str(row.get('file_path') or ''))}"
            )
            reason = detect_promo_ad_video(
                row.get("file_name") or "",
                file_size=int(row.get("file_size") or 0),
                parent_name=row.get("parent_name") or "",
                sibling_max_size=max_by_group.get(gkey, 0),
            )
            if not reason:
                continue
            upsert_promo_ad_candidate(row, reason, conn=conn)
            conn.execute("DELETE FROM media_items WHERE id = ?", (row["id"],))
            moved += 1
        conn.commit()
    return {"moved": moved, "candidates": list_promo_ad_candidates()}
