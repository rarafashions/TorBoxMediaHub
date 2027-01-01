import gzip
import hashlib
import io
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import zipfile
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus, urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter

import database_manager as db

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# Subtitle cache lives under the active data dir (TBH_DATA_DIR-aware) so it is
# covered by backup/erase and a read-only code checkout can still write. The
# directory is created lazily only when a subtitle is saved, never at import.
_DEFAULT_SUBTITLE_CACHE_DIR = os.path.join(db.CACHE_DIR, "subtitles")
SUBTITLE_CACHE_DIR = _DEFAULT_SUBTITLE_CACHE_DIR


def subtitle_cache_dir() -> str:
    """Return the active subtitle cache dir.

    Follows ``database_manager.CACHE_DIR`` (``TBH_DATA_DIR``-aware) unless a
    caller explicitly overrides ``SUBTITLE_CACHE_DIR`` for compatibility.
    """
    if SUBTITLE_CACHE_DIR and SUBTITLE_CACHE_DIR != _DEFAULT_SUBTITLE_CACHE_DIR:
        return SUBTITLE_CACHE_DIR
    return os.path.join(db.CACHE_DIR, "subtitles")

SUBTITLE_EXTS = (".srt", ".ass", ".ssa", ".vtt", ".sub")

# SUB-02: keep repeated batch runs from re-querying recent failures. Per-item
# explicit searches are not throttled by these windows.
SUBTITLE_NO_MATCH_BACKOFF_SECONDS = 6 * 60 * 60
SUBTITLE_PROVIDER_FAILURE_BACKOFF_SECONDS = 30 * 60
SUBTITLE_FAILURE_DIAGNOSTICS = frozenset({
    "subtitledb_cooling_down",
    "subtitledb_error",
    "subtitledb_rate_limited",
    "subdl_cooling_down",
    "subdl_error",
    "subdl_rate_limited",
    "subdl_auth_failed",
    "subtitlecat_cooling_down",
    "subtitlecat_error",
    "subtitlecat_rate_limited",
})
SUBTITLECAT_ALLOWED_HOSTS = ("subtitlecat.com",)
SUBDL_ALLOWED_HOSTS = ("subdl.com",)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9,id-ID;q=0.8,id;q=0.7",
}

HTTP_SESSION = requests.Session()
HTTP_SESSION.headers.update(HEADERS)
_adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16, max_retries=1)
HTTP_SESSION.mount("http://", _adapter)
HTTP_SESSION.mount("https://", _adapter)

TORBOX_API_BASE = "https://api.torbox.app/v1/api"
OPENSUBTITLES_API_BASE = "https://api.opensubtitles.com/api/v1"
OPENSUBTITLES_USER_AGENT = "TorBoxMediaHub/1.3"
SUBDL_API_BASE = "https://api.subdl.com/api/v1"
SUBDL_DL_BASE = "https://dl.subdl.com"


class SubtitleProviderError(RuntimeError):
    """A subtitle provider could not be reached or rejected the request."""


LOGGER = logging.getLogger(__name__)

# Fase 11.11 — provider honesty. "Not found" and "provider is down / out of
# quota" used to look identical to the user. A 429 now stores a cooldown, the
# provider is skipped until it expires, and the remaining sources keep working.
_PROVIDER_STATE_LOCK = threading.Lock()
_PROVIDER_STATE: Dict[str, Dict[str, Any]] = {}
_PROVIDER_DEFAULT_COOLDOWN = 900
SUBTITLE_PROVIDER_LABELS = {
    "SubtitleDB": "SubtitleDB",
    "OpenSubtitles": "OpenSubtitles",
    "SubDL": "SubDL",
    "SubtitleCat": "SubtitleCat",
}


def _provider_state(name: str) -> Dict[str, Any]:
    with _PROVIDER_STATE_LOCK:
        return dict(_PROVIDER_STATE.get(name) or {})


def _provider_cooldown_remaining(name: str) -> int:
    state = _provider_state(name)
    return int(max(0, (state.get("cooldown_until") or 0) - time.time()))


def record_subtitle_provider_failure(name: str, *, status: Optional[int] = None,
                                     message: str = "", retry_after: Optional[int] = None) -> None:
    now = time.time()
    cooldown = 0
    if status == 429:
        cooldown = now + (retry_after if retry_after and retry_after > 0 else _PROVIDER_DEFAULT_COOLDOWN)
    with _PROVIDER_STATE_LOCK:
        state = _PROVIDER_STATE.setdefault(name, {})
        state.update({
            "last_error_at": now,
            "last_status": status,
            "last_message": message,
            "cooldown_until": max(state.get("cooldown_until") or 0, cooldown),
        })


def record_subtitle_provider_ok(name: str) -> None:
    with _PROVIDER_STATE_LOCK:
        state = _PROVIDER_STATE.setdefault(name, {})
        state.update({"last_ok_at": time.time(), "last_status": 200,
                      "last_message": "", "cooldown_until": 0})


def subtitle_provider_states() -> List[Dict[str, Any]]:
    """Snapshot for API payloads: label, honest state, and remaining cooldown."""
    now = time.time()
    rows: List[Dict[str, Any]] = []
    with _PROVIDER_STATE_LOCK:
        snapshot = {name: dict(state) for name, state in _PROVIDER_STATE.items()}
    for name, state in snapshot.items():
        remaining = int(max(0, (state.get("cooldown_until") or 0) - now))
        if remaining:
            status = "cooling_down"
        elif state.get("last_status") == 200:
            status = "ok"
        else:
            status = "error"
        rows.append({
            "provider": name,
            "label": SUBTITLE_PROVIDER_LABELS.get(name, name),
            "status": status,
            "retry_after_seconds": remaining,
            "http_status": state.get("last_status"),
            "message": state.get("last_message") or "",
            "last_ok_at": state.get("last_ok_at"),
            "last_error_at": state.get("last_error_at"),
        })
    return sorted(rows, key=lambda row: row["provider"])


def reset_subtitle_provider_state() -> None:
    """Test helper: forget every provider cooldown/error."""
    with _PROVIDER_STATE_LOCK:
        _PROVIDER_STATE.clear()


def _retry_after_seconds(response: Any) -> int:
    """Parse Retry-After (seconds or HTTP date); clamp to a sane cooldown."""
    raw = ""
    try:
        raw = str(response.headers.get("Retry-After") or "").strip()
    except AttributeError:
        raw = ""
    seconds = 0
    if raw.isdigit():
        seconds = int(raw)
    elif raw:
        try:
            from email.utils import parsedate_to_datetime

            target = parsedate_to_datetime(raw)
            seconds = int((target - datetime.now(target.tzinfo)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            seconds = 0
    if seconds <= 0:
        return _PROVIDER_DEFAULT_COOLDOWN
    return max(30, min(seconds, 86400))



def _detect_lang_from_name(name: str) -> Optional[str]:
    """Detect an explicit language marker; ambiguous filenames remain unknown."""
    stem = os.path.splitext(os.path.basename(name or ""))[0].lower()
    tokens = [t for t in re.split(r"[. _\-\[\]()]+", stem) if t]
    aliases = {
        "id": "id", "ind": "id", "indonesian": "id", "indonesia": "id", "bahasa": "id", "id-id": "id",
        "en": "en", "eng": "en", "english": "en", "en-us": "en", "en-gb": "en",
        "ms": "ms", "may": "ms", "malay": "ms", "melayu": "ms",
        "zh": "zh", "chs": "zh", "cht": "zh", "chinese": "zh",
        "ja": "ja", "jpn": "ja", "japanese": "ja",
    }
    for token in reversed(tokens):
        if token in aliases:
            return aliases[token]
    return None


def _extract_ep_tag(name: str) -> Optional[str]:
    """Extracts normalized SxxExx or episode number tag to avoid cross-episode sidecar mismatches."""
    m = re.search(r"(?i)(?:^|[\s._\-\[\(])S(\d{1,2})[\s._-]*E(\d{1,3})(?:$|[\s._\-\]\)])", name or "")
    if m:
        return f"s{int(m.group(1)):02d}e{int(m.group(2)):03d}"
    m_x = re.search(r"(?i)(?:^|[\s._\-\[\(])(\d{1,2})x(\d{1,3})(?:$|[\s._\-\]\)])", name or "")
    if m_x:
        return f"s{int(m_x.group(1)):02d}e{int(m_x.group(2)):03d}"
    m_ep = re.search(r"(?i)(?:^|[\s._\-\[\(])(?:Episode|Ep|E)[\s._-]*(\d{1,3})(?:$|[\s._\-\]\)])", name or "")
    if m_ep:
        return f"e{int(m_ep.group(1)):03d}"
    return None


def _is_valid_subtitle_bytes(raw: bytes) -> bool:
    if not raw or len(raw) < 25:
        return False
    text = raw[:4096].decode("utf-8", errors="ignore").lower()
    if "<html" in text or "<!doctype html" in text:
        return False
    return (
        "-->" in text
        or "[script info]" in text
        or "dialogue:" in text
        or "webvtt" in text
        or bool(re.search(r"\d{2}:\d{2}:\d{2}[,\.]\d{3}", text))
    )


def _cleanup_old_cached_subtitles(dest_base_name: str) -> None:
    safe_base = re.sub(r"[^\w\-.]+", "_", dest_base_name)[:90]
    cache_dir = subtitle_cache_dir()
    for ext in SUBTITLE_EXTS:
        old_fp = os.path.join(cache_dir, f"{safe_base}{ext}")
        if os.path.isfile(old_fp):
            try:
                os.remove(old_fp)
            except OSError:
                pass


def _save_subtitle_bytes(raw: bytes, dest_base_name: str, ext: str = ".srt") -> Optional[str]:
    if not _is_valid_subtitle_bytes(raw):
        return None
    if not ext.startswith("."):
        ext = f".{ext}"
    if ext.lower() not in SUBTITLE_EXTS:
        ext = ".srt"
    safe_base = re.sub(r"[^\w\-.]+", "_", dest_base_name)[:90]
    cache_dir = subtitle_cache_dir()
    os.makedirs(cache_dir, exist_ok=True)
    _cleanup_old_cached_subtitles(safe_base)
    out_path = os.path.join(cache_dir, f"{safe_base}{ext.lower()}")
    with open(out_path, "wb") as f:
        f.write(raw)
    return out_path


def _extract_subtitle_from_zip(raw_zip: bytes, dest_base_name: str, target_language: Optional[str] = None) -> Optional[Tuple[str, str]]:
    limit = int(PROVIDED_SUBTITLE_MAX_BYTES)
    try:
        if len(raw_zip) > limit:
            return None
        with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
            infos = zf.infolist()
            if len(infos) > 1000:
                return None
            candidates = [
                n for n in zf.namelist()
                if not n.endswith("/") and os.path.splitext(n)[1].lower() in SUBTITLE_EXTS
            ]
            if not candidates:
                return None
            if target_language in ("en", "id"):
                detected = {n: _detect_lang_from_name(n) for n in candidates}
                matching = [n for n in candidates if detected[n] == target_language]
                if matching:
                    candidates = matching
                elif any(lang in ("en", "id") for lang in detected.values()):
                    # An explicitly tagged file for the other target language must never pass.
                    return None
                elif len(candidates) != 1:
                    return None
            candidates.sort(
                key=lambda n: (
                    0 if _detect_lang_from_name(n) == "en" else (1 if _detect_lang_from_name(n) == "id" else 2),
                    len(n),
                )
            )
            chosen = candidates[0]
            chosen_info = zf.getinfo(chosen)
            if chosen_info.file_size > limit:
                return None
            ext = os.path.splitext(chosen)[1].lower()
            with zf.open(chosen_info) as member:
                sub_bytes = member.read(limit + 1)
            if len(sub_bytes) > limit:
                return None
            saved = _save_subtitle_bytes(sub_bytes, dest_base_name, ext=ext)
            if saved:
                detected = _detect_lang_from_name(chosen)
                # OpenSubtitles query was already constrained to this language; a single
                # generically named archive member can safely inherit that query language.
                if target_language in ("en", "id") and len(candidates) == 1:
                    detected = target_language
                return saved, detected
    except Exception:
        pass
    return None


def _detect_embedded_subtitle_via_ffprobe(target: str) -> Optional[str]:
    import platform_support

    ffprobe = platform_support.resolve_executable("ffprobe")
    if not target or not ffprobe:
        return None
    cmd = [
        ffprobe,
        "-v", "quiet",
        "-analyzeduration", "1500000",
        "-probesize", "1500000",
        "-print_format", "json",
        "-show_streams",
        "-select_streams", "s",
        target,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=12)
        if proc.returncode != 0 or not proc.stdout:
            return None
        info = json.loads(proc.stdout)
        streams = info.get("streams") or []
        if not streams:
            return None
        langs = []
        for s in streams:
            tags = s.get("tags") or {}
            lang = (tags.get("language") or tags.get("LANGUAGE") or "").strip().lower()
            if lang:
                langs.append(lang)
        if "ind" in langs or "id" in langs:
            return "id"
        if "eng" in langs or "en" in langs:
            return "en"
        return langs[0] if langs else "embedded"
    except Exception:
        return None


def _get_torbox_temp_stream_url(item: Dict[str, Any], torbox_api_key: str) -> Optional[str]:
    kind = str(item.get("torbox_kind") or "torrent").strip().lower()
    pid = str(item.get("torbox_item_id") or "").strip()
    raw_fid = item.get("torbox_file_id")
    fid = str(raw_fid).strip() if raw_fid is not None and str(raw_fid).strip() != "" else "0"

    if not torbox_api_key or not pid:
        return None
    endpoint_map = {
        "torrent": ("torrents", "torrent_id"),
        "usenet": ("usenet", "usenet_id"),
        "webdl": ("webdl", "web_id"),
    }
    endpoint, id_param = endpoint_map.get(kind, endpoint_map["torrent"])
    try:
        resp = HTTP_SESSION.get(
            f"{TORBOX_API_BASE}/{endpoint}/requestdl",
            headers={"Authorization": f"Bearer {torbox_api_key.strip()}"},
            params={
                "token": torbox_api_key.strip(),
                id_param: pid,
                "file_id": fid,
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


def check_embedded_subtitle(item: Dict[str, Any], torbox_api_key: str = "") -> Optional[Tuple[str, str]]:
    tracks = scan_embedded_subtitle_tracks(item, torbox_api_key)
    if not tracks:
        return None
    track = tracks[0]
    return str(track["subtitle_path"]), str(track["language"])


def scan_embedded_subtitle_tracks(
    item: Dict[str, Any], torbox_api_key: str = ""
) -> List[Dict[str, Any]]:
    """Probe local/cloud media and return only embedded English/Indonesian tracks."""
    source = item.get("source_type")
    if source == "local":
        target = str(item.get("file_path") or "").strip()
        if not target or not os.path.isfile(target):
            return []
        path_prefix = f"embedded://{target}"
    elif source == "cloud" and torbox_api_key:
        target = _get_torbox_temp_stream_url(item, torbox_api_key)
        if not target:
            return []
        unique_key = str(item.get("unique_key") or item.get("id") or "cloud")
        path_prefix = f"embedded://torbox/{unique_key}"
    else:
        return []

    try:
        from dual_subtitle_engine import scan_embedded_tracks

        tracks = scan_embedded_tracks(target)
    except Exception as exc:
        LOGGER.warning(
            "Embedded subtitle probe failed (media_id=%s, error=%s)",
            item.get("id"), type(exc).__name__,
        )
        return []
    for track in tracks:
        track["subtitle_path"] = f"{path_prefix}/{track.get('stream_index')}"
        track["subtitle_source"] = "embedded"
        track["is_embedded"] = True
        track["verified"] = True
    return tracks


def find_local_sidecar_subtitle(video_path: Optional[str]) -> Optional[Tuple[str, str]]:
    if not video_path or not os.path.isfile(video_path):
        return None
    folder = os.path.dirname(video_path)
    vid_base = os.path.basename(video_path)
    stem = os.path.splitext(vid_base)[0].lower()
    vid_ep_tag = _extract_ep_tag(stem)
    from subtitle_match_validator import release_name_match_score

    best_match: Optional[Tuple[int, str, str]] = None
    try:
        for fn in os.listdir(folder):
            ext = os.path.splitext(fn)[1].lower()
            if ext not in SUBTITLE_EXTS:
                continue
            full_p = os.path.join(folder, fn)
            if not os.path.isfile(full_p) or os.path.getsize(full_p) < 25:
                continue
            fn_low = fn.lower()
            sub_stem = os.path.splitext(fn_low)[0]

            # If video has an explicit episode tag (e.g., S01E01), enforce exact episode match
            if vid_ep_tag:
                sub_ep_tag = _extract_ep_tag(sub_stem)
                if sub_ep_tag != vid_ep_tag:
                    continue

            name_score, _name_reasons = release_name_match_score(stem, sub_stem)
            exact_stem_match = sub_stem == stem
            contains_stem = stem in sub_stem
            if name_score < 0.30:
                continue

            if exact_stem_match or contains_stem or name_score >= 0.55:
                lang = _detect_lang_from_name(fn)
                lang_prio = 0 if lang == "en" else (1 if lang == "id" else 2)
                match_prio = 0 if exact_stem_match else max(1, int((1.0 - name_score) * 10))
                total_prio = match_prio + lang_prio
                if best_match is None or total_prio < best_match[0]:
                    best_match = (total_prio, full_p, lang)
    except OSError:
        return None

    if best_match:
        return best_match[1], best_match[2]
    return None


def build_torbox_subtitle_index(torbox_api_key: str) -> Dict[Tuple[str, str], List[Dict[str, Any]]]:
    index: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    if not torbox_api_key:
        return index
    headers = {"Authorization": f"Bearer {torbox_api_key.strip()}"}
    endpoints = [
        ("torrent", f"{TORBOX_API_BASE}/torrents/mylist"),
        ("usenet", f"{TORBOX_API_BASE}/usenet/mylist"),
        ("webdl", f"{TORBOX_API_BASE}/webdl/mylist"),
    ]
    for kind, url in endpoints:
        try:
            resp = HTTP_SESSION.get(url, headers=headers, params={"bypass_cache": "true"}, timeout=15)
            if resp.status_code != 200:
                continue
            rows = resp.json().get("data") or []
            if isinstance(rows, dict):
                rows = [rows]
            for parent in rows:
                pid = str(parent.get("id") or "")
                sub_files = []
                for fobj in (parent.get("files") or []):
                    fn = fobj.get("short_name") or fobj.get("name") or ""
                    if os.path.splitext(fn)[1].lower() in SUBTITLE_EXTS:
                        sub_files.append(
                            {
                                "file_id": str(fobj.get("id") if fobj.get("id") is not None else "0"),
                                "file_name": fn,
                            }
                        )
                if pid and sub_files:
                    index[(kind, pid)] = sub_files
        except Exception:
            continue
    return index


def download_torbox_cloud_subtitle_from_index(
    item: Dict[str, Any],
    torbox_api_key: str,
    sub_index: Dict[Tuple[str, str], List[Dict[str, Any]]],
    target_language: Optional[str] = None,
) -> Optional[Tuple[str, str]]:
    if not torbox_api_key or item.get("source_type") != "cloud":
        return None
    if target_language not in (None, "en", "id"):
        return None
    kind = item.get("torbox_kind") or "torrent"
    pid = str(item.get("torbox_item_id") or "")
    candidates = sub_index.get((kind, pid)) or []
    if not candidates:
        return None

    vid_stem = os.path.splitext(item.get("file_name") or "")[0].lower()
    vid_ep_tag = _extract_ep_tag(vid_stem)
    from subtitle_match_validator import release_name_match_score
    scored: List[Tuple[int, Dict[str, Any]]] = []
    for candidate in candidates:
        lang = _detect_lang_from_name(candidate.get("file_name", ""))
        if lang not in ("en", "id"):
            continue
        if target_language and lang != target_language:
            continue
        c_stem = os.path.splitext(candidate.get("file_name") or "")[0].lower()
        c_ep_tag = _extract_ep_tag(c_stem)
        # When the video identifies an episode, do not risk attaching an untagged or
        # differently-tagged subtitle from another episode in the same TorBox item.
        if vid_ep_tag and c_ep_tag != vid_ep_tag:
            continue
        name_score, _name_reasons = release_name_match_score(vid_stem, c_stem)
        if name_score < 0.30:
            continue
        lang_prio = 0 if lang == "en" else 1
        scored.append((int((1.0 - name_score) * 100) + lang_prio, candidate))

    if not scored:
        return None
    scored.sort(key=lambda row: row[0])

    headers = {"Authorization": f"Bearer {torbox_api_key.strip()}"}
    endpoint, id_parameter = {"torrent": ("torrents", "torrent_id"),
                              "usenet": ("usenet", "usenet_id"),
                              "webdl": ("webdl", "web_id")}.get(kind, ("torrents", "torrent_id"))
    req_url = f"{TORBOX_API_BASE}/{endpoint}/requestdl"
    for _priority, chosen in scored:
        chosen_lang = _detect_lang_from_name(chosen.get("file_name", ""))
        if chosen_lang not in ("en", "id") or (target_language and chosen_lang != target_language):
            continue
        try:
            r = HTTP_SESSION.get(
                req_url,
                headers=headers,
                params={
                    "token": torbox_api_key.strip(),
                    id_parameter: pid,
                    "file_id": chosen["file_id"],
                    "zip_link": "false",
                },
                timeout=12,
            )
            if r.status_code != 200:
                continue
            dl_url = r.json().get("data")
            if not dl_url or not isinstance(dl_url, str) or not dl_url.startswith("http"):
                continue
            sub_resp = HTTP_SESSION.get(dl_url, timeout=12)
            try:
                if sub_resp.status_code != 200:
                    continue
                raw = _read_subtitle_response(sub_resp, PROVIDED_SUBTITLE_MAX_BYTES)
            finally:
                try:
                    sub_resp.close()
                except Exception:
                    pass
            if not raw:
                continue
            ext = os.path.splitext(chosen["file_name"])[1].lower() or ".srt"
            digest = hashlib.sha256((item.get("unique_key") or str(item.get("id"))).encode()).hexdigest()[:20]
            saved = _save_subtitle_bytes(raw, f"tb_{digest}_{chosen_lang}", ext=ext)
            if saved and _downloaded_subtitle_passes_audit(saved, chosen_lang):
                return saved, chosen_lang
            if saved and os.path.isfile(saved):
                try:
                    os.remove(saved)
                except OSError:
                    pass
        except Exception:
            continue
    return None


def find_torbox_cloud_subtitle_for_item(
    item: Dict[str, Any], torbox_api_key: str, target_language: Optional[str] = None
) -> Optional[Tuple[str, str]]:
    if not torbox_api_key or item.get("source_type") != "cloud":
        return None
    idx = build_torbox_subtitle_index(torbox_api_key)
    return download_torbox_cloud_subtitle_from_index(item, torbox_api_key, idx, target_language)


def _search_subtitlecat(
    query: str,
    dest_base_name: str,
    target_language: str,
    *,
    require_exact_code: bool = True,
    diagnostics: Optional[List[str]] = None,
) -> Optional[Tuple[str, str]]:
    """Search SubtitleCat by JAV code or adult scene title and download matching language."""
    if not query or target_language not in ("en", "id"):
        return None
    if _provider_cooldown_remaining("SubtitleCat"):
        if diagnostics is not None:
            diagnostics.append("subtitlecat_cooling_down")
        return None
    try:
        url = f"https://www.subtitlecat.com/index.php?search={quote_plus(query)}"
        resp = HTTP_SESSION.get(url, timeout=10)
        if resp.status_code == 429:
            retry_after = _retry_after_seconds(resp)
            record_subtitle_provider_failure(
                "SubtitleCat", status=429, message="Rate limited", retry_after=retry_after,
            )
            if diagnostics is not None:
                diagnostics.append("subtitlecat_rate_limited")
            return None
        if resp.status_code != 200:
            LOGGER.warning("SubtitleCat search returned HTTP %s", resp.status_code)
            record_subtitle_provider_failure(
                "SubtitleCat", status=resp.status_code,
                message=f"HTTP {resp.status_code} while searching.",
            )
            if diagnostics is not None:
                diagnostics.append("subtitlecat_error")
            return None
        record_subtitle_provider_ok("SubtitleCat")
        soup = BeautifulSoup(resp.text, "html.parser")
        target_href = None
        if require_exact_code:
            for anchor in soup.select("table.sub-table tbody tr td a"):
                if query.upper() in anchor.get_text(" ", strip=True).upper():
                    target_href = anchor.get("href")
                    break
        else:
            from subtitle_match_validator import normalized_name_tokens
            expected = normalized_name_tokens(query)
            best_score = 0.0
            for anchor in soup.select("table.sub-table tbody tr td a"):
                actual = normalized_name_tokens(anchor.get_text(" ", strip=True))
                if len(expected) < 2 or len(actual) < 2:
                    continue
                overlap = len(expected & actual)
                ratio = overlap / len(expected)
                if overlap >= 2 and ratio >= 0.5 and ratio > best_score:
                    best_score = ratio
                    target_href = anchor.get("href")
        if not target_href:
            return None
        detail_url = urljoin("https://www.subtitlecat.com/", target_href)
        if not _subtitle_provider_url_is_allowed(detail_url, SUBTITLECAT_ALLOWED_HOSTS):
            return None
        detail_resp = HTTP_SESSION.get(detail_url, timeout=10)
        if detail_resp.status_code == 429:
            retry_after = _retry_after_seconds(detail_resp)
            record_subtitle_provider_failure(
                "SubtitleCat", status=429, message="Rate limited", retry_after=retry_after,
            )
            if diagnostics is not None:
                diagnostics.append("subtitlecat_rate_limited")
            return None
        if detail_resp.status_code != 200:
            LOGGER.warning("SubtitleCat detail returned HTTP %s", detail_resp.status_code)
            record_subtitle_provider_failure(
                "SubtitleCat", status=detail_resp.status_code,
                message=f"HTTP {detail_resp.status_code} while loading subtitle detail.",
            )
            if diagnostics is not None:
                diagnostics.append("subtitlecat_error")
            return None
        detail_soup = BeautifulSoup(detail_resp.text, "html.parser")
        chosen_dl = None
        for link in detail_soup.select("a.green-link"):
            href = link.get("href") or ""
            label = link.get_text(" ", strip=True)
            detected = _detect_lang_from_name(f"{href} {label}")
            if detected == target_language:
                chosen_dl = href
                break
        if not chosen_dl:
            return None
        full_dl = urljoin("https://www.subtitlecat.com/", chosen_dl)
        if not _subtitle_provider_url_is_allowed(full_dl, SUBTITLECAT_ALLOWED_HOSTS):
            return None
        saved = _download_provider_subtitle(
            full_dl,
            f"{dest_base_name}_{target_language}",
            allowed_hosts=SUBTITLECAT_ALLOWED_HOSTS,
            timeout=10,
        )
        if saved and _downloaded_subtitle_passes_audit(saved, target_language):
            return (saved, target_language)
        return None
    except Exception as exc:
        LOGGER.warning("SubtitleCat provider failed (%s)", type(exc).__name__)
        record_subtitle_provider_failure("SubtitleCat", message=type(exc).__name__)
        if diagnostics is not None:
            diagnostics.append("subtitlecat_error")
        return None


def _search_subtitlecat_jav(
    code_id: str, dest_base_name: str, target_language: str,
    *, diagnostics: Optional[List[str]] = None,
) -> Optional[Tuple[str, str]]:
    """Search SubtitleCat by JAV code and download only an explicitly tagged language."""
    return _search_subtitlecat(
        code_id, dest_base_name, target_language,
        require_exact_code=True, diagnostics=diagnostics,
    )


def _downloaded_subtitle_passes_audit(path: str, expected_language: str) -> bool:
    """Validate a downloaded subtitle file; reject invalid, wrong-language or unverifiable files."""
    if not path or not os.path.isfile(path):
        return False
    try:
        import subtitle_quality_audit as audit
        report = audit.audit_subtitle_file(path, expected_language=expected_language)
    except Exception:
        return False
    status = report.get("status")
    issues = set(report.get("issues") or [])
    if status == "invalid":
        try:
            os.remove(path)
        except OSError:
            pass
        return False
    if "probable_language_mismatch" in issues and report.get("language_confidence") in {"medium", "high"}:
        try:
            os.remove(path)
        except OSError:
            pass
        return False
    return True


def _subtitle_title_aliases(item: Dict[str, Any], primary_title: str = "") -> List[str]:
    """Collect provider-safe title variants without sending release noise."""
    values: List[str] = []
    for key in (
        "title", "series_title", "normalized_title", "original_title", "original_name",
        "name", "alternative_title", "aka",
    ):
        value = item.get(key)
        if isinstance(value, (list, tuple, set)):
            values.extend(str(entry).strip() for entry in value)
        elif value:
            values.append(str(value).strip())
    for key in ("alternative_titles", "aliases", "aka_titles"):
        value = item.get(key)
        if isinstance(value, str):
            values.extend(part.strip() for part in re.split(r"[|;/]", value))
        elif isinstance(value, (list, tuple, set)):
            values.extend(str(entry).strip() for entry in value)
    if primary_title:
        values.insert(0, str(primary_title).strip())
    return list(dict.fromkeys(value[:300] for value in values if value))


def _english_adult_query(item: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    """Use the scene release, never a potentially unrelated movie ID or pack title."""
    name = str(item.get("file_name") or "").strip()
    name = re.sub(r"\.(?:mkv|mp4|avi|mov|wmv|flv|webm|m4v|ts|m2ts)$", "", name, flags=re.I)
    title = name.replace(".", " ").replace("_", " ").strip() or str(item.get("title") or "").strip()
    media = dict(item)
    for key in ("tmdb_id", "series_title", "original_title", "original_name", "alternative_titles", "aliases", "aka_titles", "aka", "year"):
        media.pop(key, None)
    media["title"] = title
    return title[:300], media


def _english_adult_release_matches(item: Dict[str, Any], candidate: Dict[str, Any]) -> bool:
    """Fail closed unless a provider release identifies the specific video."""
    from subtitle_match_validator import normalized_name_tokens
    expected = normalized_name_tokens(item.get("file_name") or item.get("title") or "")
    release = candidate.get("MovieReleaseName") or (candidate.get("_file") or {}).get("file_name") or ""
    actual = normalized_name_tokens(release)
    if len(expected) < 2 or len(actual) < 2:
        return False
    overlap = len(expected & actual)
    return overlap / len(expected) >= 0.8 and overlap / len(actual) >= 0.65


def _search_opensubtitles_api(
    query_title: str,
    dest_base_name: str,
    season: Optional[int] = None,
    episode: Optional[int] = None,
    target_language: Optional[str] = None,
    opensubtitles_api_key: str = "",
    item: Optional[Dict[str, Any]] = None,
) -> Optional[Tuple[str, str]]:
    language = normalize_subtitle_language(target_language)
    if language not in ("en", "id"):
        return None
    api_key = str(opensubtitles_api_key or "").strip()
    if not api_key:
        return None
    remaining = _provider_cooldown_remaining("OpenSubtitles")
    if remaining:
        raise SubtitleProviderError(
            f"OpenSubtitles is paused after reaching its limit; try again in {remaining} seconds."
        )

    media = item or {}
    is_episode = season is not None or episode is not None
    params: Dict[str, Any] = {
        "languages": language,
        "type": "episode" if is_episode else "movie",
    }
    tmdb_id = str(media.get("tmdb_id") or "").strip()
    if tmdb_id.isdigit():
        params["parent_tmdb_id" if is_episode else "tmdb_id"] = int(tmdb_id)
    else:
        if query_title:
            params["query"] = str(query_title).strip().lower()
        if not is_episode and media.get("year"):
            try:
                params["year"] = int(media["year"])
            except (TypeError, ValueError):
                pass
    if is_episode:
        if season is not None:
            params["season_number"] = int(season)
        if episode is not None:
            params["episode_number"] = int(episode)
    if not tmdb_id and not query_title:
        return None

    headers = {
        "Api-Key": api_key,
        "User-Agent": OPENSUBTITLES_USER_AGENT,
        "Accept": "application/json",
    }
    try:
        response = HTTP_SESSION.get(
            f"{OPENSUBTITLES_API_BASE}/subtitles",
            headers=headers,
            params=sorted(params.items()),
            timeout=(6, 15),
        )
    except requests.RequestException as exc:
        record_subtitle_provider_failure("OpenSubtitles", message=type(exc).__name__)
        raise SubtitleProviderError("Could not reach OpenSubtitles.") from exc
    if response.status_code in (401, 403):
        record_subtitle_provider_failure("OpenSubtitles", status=response.status_code,
                                         message="API key or request rejected.")
        raise SubtitleProviderError(
            f"OpenSubtitles rejected the API key or request (HTTP {response.status_code})."
        )
    if response.status_code == 429:
        retry_after = _retry_after_seconds(response)
        record_subtitle_provider_failure("OpenSubtitles", status=429,
                                         message="Request limit reached.", retry_after=retry_after)
        raise SubtitleProviderError(
            f"OpenSubtitles request limit reached (HTTP 429). Retrying after {retry_after} seconds."
        )
    if response.status_code != 200:
        record_subtitle_provider_failure("OpenSubtitles", status=response.status_code,
                                         message=f"HTTP {response.status_code} while searching for subtitles.")
        raise SubtitleProviderError(f"OpenSubtitles replied HTTP {response.status_code} while searching for subtitles.")
    try:
        rows = response.json().get("data") or []
    except (ValueError, AttributeError) as exc:
        record_subtitle_provider_failure("OpenSubtitles", status=200, message="Invalid search response.")
        raise SubtitleProviderError("OpenSubtitles returned an invalid search response.") from exc
    record_subtitle_provider_ok("OpenSubtitles")
    if not isinstance(rows, list) or not rows:
        return None

    candidates: List[Dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        attributes = row.get("attributes") or {}
        if normalize_subtitle_language(attributes.get("language")) != language:
            continue
        files = attributes.get("files") or []
        if not files:
            continue
        files = [f for f in files if isinstance(f, dict) and f.get("file_id") is not None]
        if not files:
            continue
        chosen_file = next(
            (f for f in files if str(f.get("file_name") or "").lower().endswith(".srt")),
            files[0],
        )
        feature = attributes.get("feature_details") or {}
        candidates.append({
            "_file": chosen_file,
            "_row": row,
            "SubLanguageID": language,
            "MovieReleaseName": attributes.get("release") or "",
            "MovieName": feature.get("title") or feature.get("movie_name") or "",
            "MovieYear": feature.get("year"),
            "SeriesSeason": feature.get("season_number") or feature.get("season"),
            "SeriesEpisode": feature.get("episode_number") or feature.get("episode"),
        })
    if not candidates:
        return None

    title_aliases = _subtitle_title_aliases(media, query_title)
    try:
        from subtitle_match_validator import rank_candidates

        ranked = rank_candidates(
            candidates,
            title=query_title,
            title_aliases=title_aliases,
            year=media.get("year"),
            season=season,
            episode=episode,
            language=language,
            release_hint=str(media.get("file_name") or ""),
        )
    except Exception as exc:
        LOGGER.warning("OpenSubtitles candidate ranking failed (%s)", type(exc).__name__)
        ranked = [(candidate, {}) for candidate in candidates]
    if not ranked:
        return None

    if str(media.get("content_category") or "").lower() == "english_adult":
        ranked = [entry for entry in ranked if _english_adult_release_matches(media, entry[0])]
        if not ranked:
            return None

    for chosen, _verdict in ranked[:3]:
        chosen_file = chosen["_file"]
        try:
            file_id = int(chosen_file["file_id"])
        except (KeyError, TypeError, ValueError):
            continue
        provider_name = os.path.basename(str(chosen_file.get("file_name") or "subtitle.srt"))
        try:
            download_response = HTTP_SESSION.post(
                f"{OPENSUBTITLES_API_BASE}/download",
                headers=headers,
                json={"file_id": file_id, "sub_format": "srt", "file_name": provider_name},
                timeout=(6, 15),
            )
        except requests.RequestException as exc:
            record_subtitle_provider_failure("OpenSubtitles", message=type(exc).__name__)
            raise SubtitleProviderError("Could not request a download link from OpenSubtitles.") from exc
        if download_response.status_code in (401, 403):
            record_subtitle_provider_failure(
                "OpenSubtitles", status=download_response.status_code,
                message="Download request rejected.",
            )
            raise SubtitleProviderError(
                f"OpenSubtitles rejected the download (HTTP {download_response.status_code})."
            )
        if download_response.status_code == 429:
            retry_after = _retry_after_seconds(download_response)
            record_subtitle_provider_failure(
                "OpenSubtitles", status=429,
                message="Download limit reached.", retry_after=retry_after,
            )
            raise SubtitleProviderError("OpenSubtitles download limit reached (HTTP 429). Try again later.")
        if download_response.status_code != 200:
            record_subtitle_provider_failure(
                "OpenSubtitles", status=download_response.status_code,
                message=f"Download HTTP {download_response.status_code}.",
            )
            raise SubtitleProviderError(
                f"OpenSubtitles replied HTTP {download_response.status_code} while requesting the download."
            )
        try:
            download_link = str(download_response.json().get("link") or "").strip()
        except (ValueError, AttributeError) as exc:
            raise SubtitleProviderError("OpenSubtitles returned an invalid download response.") from exc
        if not download_link:
            continue

        saved = _download_provided_subtitle(
            download_link,
            f"{dest_base_name}_{language}",
            PROVIDED_SUBTITLE_MAX_BYTES,
        )
        if saved and _downloaded_subtitle_passes_audit(saved, language):
            return saved, language
    raise SubtitleProviderError("The OpenSubtitles download link could not be downloaded or failed validation.")


def _search_subtitledb(
    query_title: str,
    dest_base_name: str,
    season: Optional[int] = None,
    episode: Optional[int] = None,
    target_language: Optional[str] = None,
    item: Optional[Dict[str, Any]] = None,
    diagnostics: Optional[List[str]] = None,
) -> Optional[Tuple[str, str]]:
    """Look up and download one EN/ID track through SubtitleDB's keyless lookup API."""
    language = normalize_subtitle_language(target_language)
    if language not in ("en", "id"):
        return None
    remaining = _provider_cooldown_remaining("SubtitleDB")
    if remaining:
        if diagnostics is not None:
            diagnostics.append("subtitledb_cooling_down")
        return None

    media = item or {}
    tmdb_id = str(media.get("tmdb_id") or "").strip()
    is_episode = season is not None or episode is not None
    endpoint = ""
    params: Dict[str, Any] = {"lang": language, "limit": 100, "client": "TorBoxMediaHub"}
    if tmdb_id.isdigit():
        media_type = "tv" if is_episode else "movie"
        endpoint = f"/v1/by-tmdb/{media_type}/{int(tmdb_id)}"
    elif query_title:
        endpoint = "/v1/by-title"
        params["q"] = str(query_title).strip()
    else:
        return None

    if is_episode:
        if season is None or episode is None:
            return None
        endpoint += f"/season/{int(season)}/episode/{int(episode)}"
    lookups = [(endpoint, params)]
    if tmdb_id.isdigit() and query_title:
        fallback_endpoint = "/v1/by-title"
        if is_episode:
            fallback_endpoint += f"/season/{int(season)}/episode/{int(episode)}"
        fallback_params = dict(params)
        fallback_params["q"] = str(query_title).strip()
        lookups.append((fallback_endpoint, fallback_params))

    title: Dict[str, Any] = {}
    rows: List[Dict[str, Any]] = []
    for lookup_endpoint, lookup_params in lookups:
        try:
            response = HTTP_SESSION.get(
                "https://api.thesubtitledb.org" + lookup_endpoint,
                params=lookup_params,
                timeout=(6, 18),
            )
        except requests.RequestException as exc:
            LOGGER.warning("SubtitleDB lookup unavailable (%s)", type(exc).__name__)
            record_subtitle_provider_failure("SubtitleDB", message=type(exc).__name__)
            if diagnostics is not None:
                diagnostics.append("subtitledb_error")
            continue
        if response.status_code in (404, 422):
            continue
        if response.status_code == 429:
            retry_after = _retry_after_seconds(response)
            record_subtitle_provider_failure("SubtitleDB", status=429,
                                             message="Request limit reached.", retry_after=retry_after)
            if diagnostics is not None:
                diagnostics.append("subtitledb_rate_limited")
            continue
        if response.status_code != 200:
            LOGGER.warning("SubtitleDB lookup returned HTTP %s", response.status_code)
            record_subtitle_provider_failure("SubtitleDB", status=response.status_code,
                                             message=f"HTTP {response.status_code} while looking up.")
            if diagnostics is not None:
                diagnostics.append("subtitledb_error")
            continue
        try:
            payload = response.json()
            candidate_title = payload.get("title") or {}
            candidate_rows = ((payload.get("subtitles") or {}).get("items") or [])
        except (ValueError, AttributeError):
            LOGGER.warning("SubtitleDB returned an invalid lookup response")
            record_subtitle_provider_failure("SubtitleDB", status=200, message="Invalid lookup response.")
            if diagnostics is not None:
                diagnostics.append("subtitledb_error")
            continue
        record_subtitle_provider_ok("SubtitleDB")
        if candidate_rows:
            title = candidate_title
            rows = candidate_rows
            break
    if not rows:
        return None

    candidates: List[Dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        row_language = normalize_subtitle_language(row.get("language"))
        ext = "." + str(row.get("format") or "srt").strip().lower().lstrip(".")
        if row_language != language or ext not in SUBTITLE_EXTS:
            continue
        if season is not None and row.get("season") not in (None, season):
            continue
        if episode is not None and row.get("episode") not in (None, episode):
            continue
        candidate = {
            "_row": row,
            "SubLanguageID": language,
            "MovieReleaseName": row.get("release_name") or "",
            "MovieName": title.get("name") or query_title,
            "MovieYear": title.get("year"),
            "SeriesSeason": row.get("season"),
            "SeriesEpisode": row.get("episode"),
        }
        candidates.append(candidate)
    if not candidates:
        return None

    title_aliases = _subtitle_title_aliases(media, query_title)
    try:
        from subtitle_match_validator import rank_candidates

        ranked = rank_candidates(
            candidates,
            title=query_title or title.get("name") or "",
            title_aliases=title_aliases,
            year=media.get("year"),
            season=season,
            episode=episode,
            language=language,
            release_hint=str(media.get("file_name") or ""),
        )
    except Exception as exc:
        LOGGER.warning("SubtitleDB candidate ranking failed (%s)", type(exc).__name__)
        ranked = [(candidate, {}) for candidate in candidates]
    if not ranked:
        return None

    if str(media.get("content_category") or "").lower() == "english_adult":
        ranked = [entry for entry in ranked if _english_adult_release_matches(media, entry[0])]
        if not ranked:
            if diagnostics is not None:
                diagnostics.append("adult_release_match_not_verified")
            return None

    for candidate_entry, _verdict in ranked[:3]:
        chosen = candidate_entry["_row"]
        download_url = str(chosen.get("download_url") or "").strip()
        if not download_url or len(download_url) > 2048:
            continue
        digest = hashlib.sha256(
            str(chosen.get("id") or download_url).encode()
        ).hexdigest()[:12]
        saved = _download_provided_subtitle(
            download_url,
            f"{dest_base_name}_{language}_sdb_{digest}",
            PROVIDED_SUBTITLE_MAX_BYTES,
        )
        if saved and _downloaded_subtitle_passes_audit(saved, language):
            return saved, language
    LOGGER.warning("SubtitleDB subtitle download failed its URL/content checks")
    return None


def _preferred_subtitle_title(item: Dict[str, Any], is_episodic: bool) -> str:
    """Choose the cleanest title query for external subtitle providers."""
    has_canonical = bool(int(item.get("has_metadata") or 0) or int(item.get("title_is_manual") or 0))
    if is_episodic:
        candidates = (
            item.get("series_title"),
            item.get("title") if has_canonical else item.get("normalized_title"),
            item.get("normalized_title") if has_canonical else item.get("title"),
        )
    else:
        candidates = (
            item.get("title") if has_canonical else item.get("normalized_title"),
            item.get("normalized_title") if has_canonical else item.get("title"),
        )
    for cand in candidates:
        text = str(cand or "").strip()
        if text:
            return text
    return meta_eng.clean_search_title(item.get("file_name") or "") or str(item.get("file_name") or "")


def _search_subdl_api(
    query_title: str,
    dest_base_name: str,
    *,
    season: Optional[int] = None,
    episode: Optional[int] = None,
    target_language: str = "en",
    subdl_api_key: str = "",
    item: Optional[Dict[str, Any]] = None,
    diagnostics: Optional[List[str]] = None,
) -> Optional[Tuple[str, str]]:
    """Search SubDL REST API for EN/ID subtitles (including adult and non-English releases)."""
    api_key = str(subdl_api_key or "").strip()
    if not api_key:
        return None
    if _provider_cooldown_remaining("SubDL"):
        if diagnostics is not None:
            diagnostics.append("subdl_cooling_down")
        return None
    lang_code = "EN" if target_language == "en" else "ID"
    media = dict(item or {})
    if query_title and not media.get("title"):
        media["title"] = query_title
    params: Dict[str, Any] = {
        "api_key": api_key,
        "film_name": query_title,
        "languages": lang_code,
        "subs_per_page": 10,
    }
    if season is not None:
        params["season_number"] = int(season)
    if episode is not None:
        params["episode_number"] = int(episode)
    try:
        resp = HTTP_SESSION.get(f"{SUBDL_API_BASE}/subtitles", params=params, timeout=12)
        if resp.status_code == 429:
            record_subtitle_provider_failure("SubDL", status=429, message="Rate limited", retry_after=_retry_after_seconds(resp))
            if diagnostics is not None:
                diagnostics.append("subdl_rate_limited")
            return None
        if resp.status_code in (401, 403):
            record_subtitle_provider_failure("SubDL", status=resp.status_code, message="API key rejected", retry_after=300)
            if diagnostics is not None:
                diagnostics.append("subdl_auth_failed")
            return None
        if resp.status_code >= 500:
            record_subtitle_provider_failure("SubDL", status=resp.status_code, message=f"HTTP {resp.status_code}", retry_after=60)
            if diagnostics is not None:
                diagnostics.append("subdl_error")
            return None
        if resp.status_code != 200:
            LOGGER.warning("SubDL lookup returned HTTP %s", resp.status_code)
            record_subtitle_provider_failure(
                "SubDL", status=resp.status_code,
                message=f"HTTP {resp.status_code} while searching.",
            )
            if diagnostics is not None:
                diagnostics.append("subdl_error")
            return None
        payload = resp.json() if "json" in (resp.headers.get("content-type") or "").lower() else {}
        if payload.get("status") is False:
            return None
        record_subtitle_provider_ok("SubDL")
        subtitles = payload.get("subtitles") or []
        if not isinstance(subtitles, list) or not subtitles:
            return None
        category = str(media.get("content_category") or "").lower()
        for sub in subtitles[:8]:
            if not isinstance(sub, dict):
                continue
            release_name = str(sub.get("release_name") or sub.get("name") or "").strip()
            if category == "english_adult" and not _english_adult_release_matches(media, {"MovieReleaseName": release_name}):
                continue
            sub_url = str(sub.get("url") or "").strip()
            if not sub_url:
                continue
            full_dl = sub_url if sub_url.startswith("http") else urljoin(SUBDL_DL_BASE, sub_url)
            if not _subtitle_provider_url_is_allowed(full_dl, SUBDL_ALLOWED_HOSTS):
                continue
            saved_path = _download_provider_subtitle(
                full_dl,
                f"{dest_base_name}_{target_language}",
                allowed_hosts=SUBDL_ALLOWED_HOSTS,
                target_language=target_language,
                extract_zip=True,
                timeout=15,
            )
            if saved_path and _downloaded_subtitle_passes_audit(saved_path, target_language):
                return saved_path, target_language
            if saved_path and os.path.isfile(saved_path):
                try:
                    os.remove(saved_path)
                except OSError:
                    pass
        return None
    except Exception as exc:
        LOGGER.warning("SubDL provider failed (%s)", type(exc).__name__)
        record_subtitle_provider_failure("SubDL", message=type(exc).__name__)
        if diagnostics is not None:
            diagnostics.append("subdl_error")
        return None


def _search_external_subtitle(
    query_title: str,
    dest_base_name: str,
    *,
    season: Optional[int] = None,
    episode: Optional[int] = None,
    target_language: str,
    item: Optional[Dict[str, Any]] = None,
    opensubtitles_api_key: str = "",
    subdl_api_key: str = "",
    diagnostics: Optional[List[str]] = None,
) -> Optional[Tuple[str, str, str]]:
    """Try SubtitleDB, SubtitleCat (for adult), SubDL, then OpenSubtitles."""
    diag = diagnostics if diagnostics is not None else []
    before_diagnostics = len(diag)

    def _raise_provider_failure_if_needed() -> None:
        failed = sorted(set(diag[before_diagnostics:]) & SUBTITLE_FAILURE_DIAGNOSTICS)
        if failed:
            raise SubtitleProviderError(
                "A subtitle provider is temporarily unavailable; try again later."
            )

    try:
        result = _search_subtitledb(
            query_title, dest_base_name, season=season, episode=episode,
            target_language=target_language, item=item, diagnostics=diag,
        )
    except Exception as exc:
        LOGGER.warning("SubtitleDB provider failed (%s)", type(exc).__name__)
        diag.append("subtitledb_error")
        result = None
    if result:
        return result[0], result[1], "subtitledb"
    if len(diag) == before_diagnostics:
        diag.append("subtitledb_no_match")

    category = str((item or {}).get("content_category") or "").lower()
    if category == "english_adult":
        sc_diag_before = len(diag)
        sc_result = _search_subtitlecat(
            query_title, dest_base_name, target_language=target_language,
            require_exact_code=False, diagnostics=diag,
        )
        if sc_result and sc_result[1] == target_language:
            return sc_result[0], sc_result[1], "subtitlecat"
        if not any(d in SUBTITLE_FAILURE_DIAGNOSTICS for d in diag[sc_diag_before:]):
            diag.append("subtitlecat_no_match")

    if str(subdl_api_key or "").strip():
        subdl_result = _search_subdl_api(
            query_title, dest_base_name, season=season, episode=episode,
            target_language=target_language, subdl_api_key=subdl_api_key,
            item=item, diagnostics=diag,
        )
        if subdl_result:
            return subdl_result[0], subdl_result[1], "subdl"

    if not str(opensubtitles_api_key or "").strip():
        _raise_provider_failure_if_needed()
        return None
    result = _search_opensubtitles_api(
        query_title, dest_base_name, season=season, episode=episode,
        target_language=target_language, opensubtitles_api_key=opensubtitles_api_key,
        item=item,
    )
    if result:
        return result[0], result[1], "opensubtitles"
    _raise_provider_failure_if_needed()
    return None


def _forced_fallback_result(row: Optional[Dict[str, Any]], language: str) -> Optional[Dict[str, Any]]:
    """A forced-only track is better than nothing, but it is labelled as such."""
    if not row:
        return None
    return {"subtitle_path": row.get("subtitle_path"), "subtitle_lang": language,
            "subtitle_source": row.get("subtitle_source", "local"),
            "is_embedded": row.get("is_embedded", False),
            "track_kind": "forced", "stream_index": row.get("stream_index")}


def fetch_subtitle_for_language(
    item: Dict[str, Any],
    language: str,
    torbox_api_key: str = "",
    torbox_sub_index: Optional[Dict[Tuple[str, str], List[Dict[str, Any]]]] = None,
    opensubtitles_api_key: str = "",
    subdl_api_key: str = "",
    available_tracks: Optional[List[Dict[str, Any]]] = None,
    diagnostics: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """Fetch one explicitly requested language, reusing local/Cloud tracks before providers."""
    language = (language or "").strip().lower()
    if language not in ("en", "id"):
        raise ValueError("Language must be 'en' or 'id'.")

    from dual_subtitle_engine import filter_usable_subtitle_tracks, scan_item_subtitles, track_kind_from_names
    if available_tracks is not None:
        tracks = available_tracks
    else:
        tracks = filter_usable_subtitle_tracks(
            scan_item_subtitles(item, torbox_api_key=torbox_api_key), db.CACHE_DIR
        )
    forced_fallback: Optional[Dict[str, Any]] = None
    for row in tracks:
        if row.get("language") != language:
            continue
        kind = str(row.get("track_kind") or "").lower()
        if kind not in ("full", "sdh", "forced"):
            kind = track_kind_from_names(row.get("subtitle_path"), row.get("subtitle_source"))
        if kind == "forced":
            # A forced track only covers foreign dialogue: keep it as a last
            # resort, but still search for a full track.
            forced_fallback = forced_fallback or row
            continue
        return {"subtitle_path": row["subtitle_path"], "subtitle_lang": language,
                "subtitle_source": row.get("subtitle_source", "local"),
                "is_embedded": row.get("is_embedded", False),
                "track_kind": kind,
                "stream_index": row.get("stream_index")}
    if forced_fallback and diagnostics is not None:
        diagnostics.append("only_forced_track_available")
    if diagnostics is not None:
        diagnostics.append("local_or_embedded_not_found")

    category = item.get("content_category") or "uncategorized"
    digest = hashlib.sha256((item.get("unique_key") or str(item.get("id"))).encode()).hexdigest()[:20]
    dest_base = f"sub_{digest}"

    # Cloud subtitle files are checked before external providers. A caller may pass a
    # prebuilt index for batch work; API/manual calls build the index on demand.
    if item.get("source_type") == "cloud" and torbox_api_key:
        if torbox_sub_index is None:
            torbox_sub_index = build_torbox_subtitle_index(torbox_api_key)
        cloud_result = download_torbox_cloud_subtitle_from_index(
            item, torbox_api_key, torbox_sub_index, target_language=language
        )
        if cloud_result and cloud_result[1] == language:
            return {"subtitle_path": cloud_result[0], "subtitle_lang": language,
                    "subtitle_source": "torbox_cloud", "is_embedded": False,
                    "track_kind": track_kind_from_names(cloud_result[0])}
        if diagnostics is not None:
            diagnostics.append("torbox_cloud_subtitle_not_found")

    season = item.get("season_num")
    episode = item.get("episode_num")
    sc_failure = False
    if category == "english_adult":
        title_q, item = _english_adult_query(item)
        season = episode = None
    elif category == "jav":
        code_id = (item.get("code_id") or "").strip()
        if code_id:
            sc_diagnostics = diagnostics if diagnostics is not None else []
            sc_diag_before = len(sc_diagnostics)
            sc_result = _search_subtitlecat_jav(
                code_id, dest_base, target_language=language, diagnostics=sc_diagnostics
            )
            sc_failure = any(
                d in SUBTITLE_FAILURE_DIAGNOSTICS
                for d in sc_diagnostics[sc_diag_before:]
            )
            if sc_result and sc_result[1] == language:
                return {"subtitle_path": sc_result[0], "subtitle_lang": language,
                        "subtitle_source": "subtitlecat", "is_embedded": False,
                        "track_kind": track_kind_from_names(sc_result[0])}
            if diagnostics is not None and not sc_failure:
                diagnostics.append("subtitlecat_no_match")
            # Prefer the stable catalog code to a potentially noisy JAV display title.
            title_q = code_id
        else:
            if diagnostics is not None:
                diagnostics.append("jav_code_missing")
            title_q = item.get("title") or item.get("file_name") or ""
    else:
        title_q = _preferred_subtitle_title(item, season is not None or episode is not None)

    try:
        external_result = _search_external_subtitle(
            title_q, dest_base, season=season, episode=episode,
            target_language=language, item=item,
            opensubtitles_api_key=opensubtitles_api_key,
            subdl_api_key=subdl_api_key,
            diagnostics=diagnostics,
        )
    except SubtitleProviderError:
        if diagnostics is not None:
            diagnostics.append("provider_error")
            if _provider_cooldown_remaining("OpenSubtitles"):
                diagnostics.append("opensubtitles_cooling_down")
        raise
    if external_result and external_result[1] == language:
        return {"subtitle_path": external_result[0], "subtitle_lang": language,
                "subtitle_source": external_result[2], "is_embedded": False,
                "track_kind": track_kind_from_names(external_result[0])}
    if sc_failure:
        if diagnostics is not None:
            diagnostics.append("provider_error")
        raise SubtitleProviderError("A subtitle provider is temporarily unavailable; try again later.")
    if diagnostics is not None:
        diagnostics.append(
            "opensubtitles_api_key_missing"
            if not str(opensubtitles_api_key or "").strip()
            else "provider_no_match"
        )
    return _forced_fallback_result(forced_fallback, language)


_SUBTITLE_LANG_ALIASES = {
    "en": "en", "eng": "en", "english": "en", "en-us": "en", "en-gb": "en",
    "id": "id", "ind": "id", "indonesian": "id", "indonesia": "id", "bahasa": "id", "id-id": "id",
}
_SUBTITLE_CONTENT_TYPE_EXTS = {
    "application/x-subrip": ".srt",
    "text/srt": ".srt",
    "text/vtt": ".vtt",
    "text/x-ssa": ".ssa",
    "text/x-ass": ".ass",
    "application/x-ass": ".ass",
}
PROVIDED_SUBTITLE_MAX_BYTES = 5 * 1024 * 1024
PROVIDED_SUBTITLE_LIMIT = 8
PROVIDED_SUBTITLE_MAX_REDIRECTS = 3


def normalize_subtitle_language(value: Any) -> Optional[str]:
    """Map a provider language tag to the two Library languages (en/id)."""
    text = str(value or "").strip().lower().replace("_", "-")
    if not text:
        return None
    if text in _SUBTITLE_LANG_ALIASES:
        return _SUBTITLE_LANG_ALIASES[text]
    return _SUBTITLE_LANG_ALIASES.get(re.split(r"[-.]", text)[0])


def _provided_subtitle_url_is_public(url: str) -> bool:
    """Reuse the poster SSRF validator for provider-supplied subtitle URLs."""
    try:
        import metadata_engine as meta_engine
        allowed, _reason = meta_engine._poster_url_is_public(url)
        return bool(allowed)
    except Exception:
        return False


def _read_subtitle_response(response: Any, max_bytes: int) -> Optional[bytes]:
    try:
        length = (getattr(response, "headers", {}) or {}).get("Content-Length")
        if length and int(length) > max_bytes:
            return None
    except (TypeError, ValueError):
        pass
    iterator = getattr(response, "iter_content", None)
    if callable(iterator):
        chunks: List[bytes] = []
        total = 0
        for chunk in iterator(chunk_size=64 * 1024):
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                return None
            chunks.append(chunk)
        return b"".join(chunks)
    raw = getattr(response, "content", b"") or b""
    return raw if len(raw) <= max_bytes else None


def _download_provided_subtitle(url: str, dest_base: str, max_bytes: int) -> Optional[str]:
    current = str(url or "").strip()
    for _hop in range(PROVIDED_SUBTITLE_MAX_REDIRECTS + 1):
        if not current or not _provided_subtitle_url_is_public(current):
            return None
        try:
            response = HTTP_SESSION.get(
                current, stream=True, allow_redirects=False, timeout=(6, 15)
            )
        except requests.RequestException:
            return None
        try:
            status = int(getattr(response, "status_code", 0) or 0)
            if status in (301, 302, 303, 307, 308):
                location = (getattr(response, "headers", {}) or {}).get("Location") or ""
                current = urljoin(current, location)
                continue
            if status != 200:
                return None
            content_type = str(
                (getattr(response, "headers", {}) or {}).get("Content-Type") or ""
            ).split(";")[0].strip().lower()
            raw = _read_subtitle_response(response, max_bytes)
        finally:
            try:
                response.close()
            except Exception:
                pass
        if not raw:
            return None
        ext = os.path.splitext(urlparse(current).path)[1].lower()
        if ext not in SUBTITLE_EXTS:
            ext = _SUBTITLE_CONTENT_TYPE_EXTS.get(content_type, ".srt")
        return _save_subtitle_bytes(raw, dest_base, ext)
    return None


def _subtitle_provider_url_is_allowed(url: str, allowed_hosts: Tuple[str, ...]) -> bool:
    """Validate provider-controlled URLs with a host allowlist and public-address guard."""
    try:
        parsed = urlparse(str(url or "").strip())
        if parsed.scheme.lower() not in ("http", "https"):
            return False
        if parsed.username or parsed.password:
            return False
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        if not host:
            return False
        if not any(host == allowed or host.endswith("." + allowed) for allowed in allowed_hosts):
            return False
        return _provided_subtitle_url_is_public(url)
    except Exception:
        return False


def _download_provider_subtitle(
    url: str,
    dest_base: str,
    *,
    allowed_hosts: Tuple[str, ...],
    target_language: Optional[str] = None,
    extract_zip: bool = False,
    ext: str = ".srt",
    timeout: Any = 10,
    max_bytes: int = PROVIDED_SUBTITLE_MAX_BYTES,
) -> Optional[str]:
    """Bounded, SSRF-guarded download for provider-controlled subtitle links."""
    current = str(url or "").strip()
    for _hop in range(PROVIDED_SUBTITLE_MAX_REDIRECTS + 1):
        if not current or not _subtitle_provider_url_is_allowed(current, allowed_hosts):
            return None
        try:
            response = HTTP_SESSION.get(
                current, stream=True, allow_redirects=False, timeout=timeout
            )
        except requests.RequestException:
            return None
        try:
            status = int(getattr(response, "status_code", 0) or 0)
            if status in (301, 302, 303, 307, 308):
                location = (getattr(response, "headers", {}) or {}).get("Location") or ""
                if not location:
                    return None
                current = urljoin(current, location)
                continue
            if status != 200:
                return None
            raw = _read_subtitle_response(response, max_bytes)
        finally:
            try:
                response.close()
            except Exception:
                pass
        if not raw:
            return None
        if extract_zip and raw[:2] == b"PK":
            extracted = _extract_subtitle_from_zip(
                raw, dest_base, target_language=target_language
            )
            if not extracted:
                return None
            saved_path, detected = extracted
            if target_language in ("en", "id") and detected != target_language:
                try:
                    os.remove(saved_path)
                except OSError:
                    pass
                return None
            return saved_path
        return _save_subtitle_bytes(raw, dest_base, ext=ext)
    return None


def fetch_provided_subtitles(
    entries: Any,
    item: Dict[str, Any],
    max_bytes: int = PROVIDED_SUBTITLE_MAX_BYTES,
) -> List[Dict[str, Any]]:
    """Download subtitle tracks supplied by the Roxxy stream response.

    Only English/Indonesian tracks are accepted; the URL is validated per
    redirect hop with the existing poster SSRF guard and capped in size.
    """
    if not isinstance(entries, list):
        return []
    from dual_subtitle_engine import track_kind_from_names
    digest = hashlib.sha256(
        str(item.get("unique_key") or item.get("id") or item.get("file_name") or "").encode()
    ).hexdigest()[:20]
    results: List[Dict[str, Any]] = []
    seen = set()
    for entry in entries[:PROVIDED_SUBTITLE_LIMIT]:
        if not isinstance(entry, dict):
            continue
        language = normalize_subtitle_language(
            entry.get("lang") or entry.get("language") or entry.get("langName") or entry.get("name")
        )
        if language not in ("en", "id") or language in seen:
            continue
        url = str(entry.get("url") or "").strip()
        if not url or len(url) > 2048:
            continue
        path = _download_provided_subtitle(url, f"sub_{digest}_{language}", max_bytes)
        if not path:
            continue
        seen.add(language)
        results.append(
            {
                "subtitle_path": path,
                "subtitle_lang": language,
                "subtitle_source": "roxxy",
                "is_embedded": False,
                "track_kind": track_kind_from_names(path, url),
            }
        )
    return results


def fetch_subtitle_for_item(
    item: Dict[str, Any],
    torbox_api_key: str = "",
    torbox_sub_index: Optional[Dict[Tuple[str, str], List[Dict[str, Any]]]] = None,
    opensubtitles_api_key: str = "",
    subdl_api_key: str = "",
    diagnostics: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    from dual_subtitle_engine import track_kind_from_names
    digest = hashlib.sha256((item.get("unique_key") or str(item.get("id"))).encode()).hexdigest()[:20]
    dest_base = f"sub_{digest}"
    category = item.get("content_category") or "uncategorized"

    # 1. Check local sidecar
    if item.get("source_type") == "local":
        sidecar = find_local_sidecar_subtitle(item.get("file_path"))
        if sidecar and sidecar[1] in ("en", "id"):
            return {"subtitle_path": sidecar[0], "subtitle_lang": sidecar[1], "subtitle_source": "local_sidecar",
                    "track_kind": track_kind_from_names(sidecar[0])}
        if diagnostics is not None:
            diagnostics.append("local_or_embedded_not_found")

    # 2. Check subtitle file inside TorBox Cloud
    if item.get("source_type") == "cloud" and torbox_api_key:
        if torbox_sub_index is not None:
            tb_sub = download_torbox_cloud_subtitle_from_index(item, torbox_api_key, torbox_sub_index)
        else:
            tb_sub = find_torbox_cloud_subtitle_for_item(item, torbox_api_key)
        if tb_sub and tb_sub[1] in ("en", "id"):
            return {"subtitle_path": tb_sub[0], "subtitle_lang": tb_sub[1], "subtitle_source": "torbox_cloud",
                    "track_kind": track_kind_from_names(tb_sub[0])}
        if diagnostics is not None:
            diagnostics.append("torbox_cloud_subtitle_not_found")

    # 3. Check embedded subtitle stream (local file or TorBox Cloud)
    emb = check_embedded_subtitle(item, torbox_api_key=torbox_api_key)
    if emb:
        return {"subtitle_path": emb[0], "subtitle_lang": emb[1], "subtitle_source": "embedded",
                "track_kind": track_kind_from_names(emb[0])}

    season = item.get("season_num")
    episode = item.get("episode_num")

    # Public providers use the individual release for English adult, not a pack or TMDb ID.
    sc_failure = False
    if category == "english_adult":
        title_q, item = _english_adult_query(item)
        season = episode = None
    # 5. JAV -> SubtitleCat, then keyless SubtitleDB, then optional OpenSubtitles
    elif category == "jav":
        code_id = item.get("code_id") or ""
        if code_id:
            sc_diagnostics = diagnostics if diagnostics is not None else []
            sc_diag_before = len(sc_diagnostics)
            sc_res = _search_subtitlecat_jav(
                code_id, dest_base, target_language="en", diagnostics=sc_diagnostics
            )
            if not sc_res:
                sc_res = _search_subtitlecat_jav(
                    code_id, dest_base, target_language="id", diagnostics=sc_diagnostics
                )
            sc_failure = any(
                d in SUBTITLE_FAILURE_DIAGNOSTICS
                for d in sc_diagnostics[sc_diag_before:]
            )
            if sc_res:
                return {"subtitle_path": sc_res[0], "subtitle_lang": sc_res[1], "subtitle_source": "subtitlecat",
                        "track_kind": track_kind_from_names(sc_res[0])}
            if diagnostics is not None and not sc_failure:
                diagnostics.append("subtitlecat_no_match")
            title_q = code_id
        else:
            if diagnostics is not None:
                diagnostics.append("jav_code_missing")
            title_q = item.get("title") or item.get("file_name") or ""
    else:
        # 6. Movie / TV Show / Anime / Donghua
        title_q = _preferred_subtitle_title(item, season is not None or episode is not None)

    external = None
    for target_language in ("en", "id"):
        try:
            external = _search_external_subtitle(
                title_q, dest_base, season=season, episode=episode,
                target_language=target_language, item=item,
                opensubtitles_api_key=opensubtitles_api_key,
                subdl_api_key=subdl_api_key,
                diagnostics=diagnostics,
            )
        except SubtitleProviderError:
            if diagnostics is not None:
                diagnostics.append("provider_error")
            raise
        if external:
            break
    if external:
        return {"subtitle_path": external[0], "subtitle_lang": external[1], "subtitle_source": external[2],
                "track_kind": track_kind_from_names(external[0])}

    if sc_failure:
        if diagnostics is not None:
            diagnostics.append("provider_error")
        raise SubtitleProviderError("A subtitle provider is temporarily unavailable; try again later.")
    if diagnostics is not None:
        diagnostics.append(
            "opensubtitles_api_key_missing"
            if not str(opensubtitles_api_key or "").strip()
            else "provider_no_match"
        )
    return None
