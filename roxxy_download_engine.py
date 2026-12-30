"""Local Roxxy downloader worker (yt-dlp / aria2c).

Runs only user-selected Roxxy streams. Magnet streams remain handled by TorBox.
Queue is process-local in this first Phase C increment; V1.2 database is untouched.
"""
from __future__ import annotations

import os
import re
import json
import time
import shutil
import signal
import ipaddress
import threading
import subprocess
import uuid
import logging
from datetime import datetime
from urllib.parse import urlparse, unquote, quote
from email.message import Message
from typing import Any, Dict, List, Optional

import requests
from flask import Blueprint, jsonify, request
import database_manager as db
import classification_engine
import job_registry
import platform_support
import subtitle_engine
from download_service import DownloadRequestError, canonicalize_request
from genre_labels import normalize_genre_list

localdl_bp = Blueprint("roxxy_localdl", __name__)
logger = logging.getLogger(__name__)
_lock = threading.RLock()
_jobs: Dict[str, Dict[str, Any]] = {}
_workers = threading.Semaphore(3)
_library_worker_started = False
_library_worker_lock = threading.Lock()
_registration_worker_started = False
DEFAULT_PATH = db.get_default_download_dir()
VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".ts", ".m4v", ".mpg", ".mpeg"}
# Formats that remux into MP4 without touching the elementary streams.
_MUX_COPY_EXTS = {".ts", ".m2ts", ".mts", ".mov", ".flv", ".mpg", ".mpeg"}
# A stream-copy remux keeps these codecs verbatim; anything else is re-encoded
# because MP4 cannot legally carry it (MPEG-2 video, MP3 in some profiles...).
_MP4_SAFE_VIDEO = {"h264", "hevc", "h265", "av1", "vp9", "mpeg4"}
_MP4_SAFE_AUDIO = {"aac", "mp3", "ac3", "eac3", "opus", "flac", "alac"}
# Still-image codecs: a "video" made only of these is a JPEG slideshow that no
# player can seek, so it must never be accepted as a finished download.
_IMAGE_VIDEO_CODECS = {"mjpeg", "mjpegb", "png", "gif", "bmp", "webp", "jpegls", "tiff"}
_IMAGE_CONTAINERS = {"jpeg_pipe", "image2", "png_pipe", "webp_pipe", "gif"}
# A converted file shorter than this (when the source length is unknown) is a
# sign the conversion silently failed; the original is then kept instead.
_MIN_PLAUSIBLE_DURATION = 1.0
_HSL_IMAGE_SEGMENT_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
_MANIFEST_PROBE_BYTES = 8192
CONTENT_TYPE_EXTS = {
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/quicktime": ".mov",
    "video/x-matroska": ".mkv",
}
YTDLP_FRAGMENT_CONCURRENCY = 4
ARIA2C_MAX_CONNECTIONS = 4
ARIA2C_MIN_SPLIT_SIZE = "1M"
ARIA2C_MAX_TRIES = 3
ARIA2C_RETRY_WAIT = 2
RETRY_LIMIT = 3
# The download drawer keeps a history of finished jobs, but the in-memory map
# must not grow for the whole lifetime of the server process.
LOCAL_JOB_HISTORY_MAX = 50
_FINISHED_JOB_STATUSES = {"completed", "failed", "cancelled"}


class _JobCancelled(Exception):
    """Raised internally when the user cancels a queued/downloading job."""

    pass
_LIBRARY_PENDING_STATUSES = {
    "queued", "validating", "identified", "registering", "metadata", "classification", "cover", "subtitle",
}
HTTP = requests.Session()
HTTP.headers.update({"User-Agent": "TorBoxMediaHub-Roxxy/1.3", "Accept": "*/*"})

def _safe_filename(value: str) -> str:
    value = unquote(str(value or "")).replace("\x00", "")
    value = re.sub(r'[<>:"/\\\\|?*]', "_", value)
    value = re.sub(r"\s+", " ", value).strip(" .")
    return value[:180] or "VideoFeeds_Download"

def _fallback_name(payload: Dict[str, Any], ext: str = "") -> str:
    meta = payload.get("meta") or {}
    code = str(meta.get("jav_code") or payload.get("jav_code") or "").strip().upper()
    title = str(meta.get("name") or payload.get("title") or "Video Feeds").strip()
    resolution = str(payload.get("resolution") or "")
    if not resolution:
        text = " ".join(str(payload.get(k) or "") for k in ("name", "title", "description"))
        m = re.search(r"\b(2160p|1080p|720p|480p)\b", text, re.I)
        resolution = m.group(1) if m else ""
    base = " - ".join(x for x in (code, title, resolution) if x)
    return _safe_filename(base or "VideoFeeds_Download") + ext

def _content_disposition_name(value: str) -> str:
    if not value:
        return ""
    msg = Message()
    msg["content-disposition"] = value
    try:
        return msg.get_filename() or ""
    except Exception:
        return ""

# Optional comma-separated allowlist for download hosts. Off by default so a
# provider CDN change cannot silently break every stream; when set, only these
# hosts (and their subdomains) may be inspected or downloaded.
_ROXXY_HOST_ALLOWLIST = tuple(
    entry.strip().lower().lstrip("*.").rstrip(".")
    for entry in (os.environ.get("TBH_ROXXY_HOST_ALLOWLIST") or "").split(",")
    if entry.strip()
)


def _host_is_private(host: str) -> bool:
    """True when a host is loopback/private/reserved and must never be fetched."""
    value = (host or "").strip().rstrip(".").lower()
    if not value:
        return True
    if value in {"localhost", "localhost.localdomain"} or value.endswith((".local", ".internal")):
        return True
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    return not address.is_global


def _host_allowed(host: str) -> bool:
    """Apply the optional download allowlist without doing DNS lookups."""
    value = (host or "").strip().rstrip(".").lower()
    if not _ROXXY_HOST_ALLOWLIST:
        return True
    return any(value == allowed or value.endswith("." + allowed) for allowed in _ROXXY_HOST_ALLOWLIST)


def _validate_http_url(url: str) -> str:
    """Validate a client-supplied stream URL without performing DNS lookups.

    The download engine fetches this URL server-side, so private/loopback
    destinations, embedded credentials, and non-HTTP schemes are rejected.
    """
    text = str(url or "").strip()
    if not text:
        raise ValueError("A URL is required.")
    if len(text) > 2048:
        raise ValueError("URL is too long (maximum 2048 characters).")
    p = urlparse(text)
    if p.scheme not in {"http", "https"} or not p.hostname:
        raise ValueError("URL must be HTTP/HTTPS.")
    if p.username or p.password:
        raise ValueError("URLs with embedded credentials are not supported.")
    if _host_is_private(p.hostname):
        raise ValueError("URL points to a local/private network that is not allowed.")
    if not _host_allowed(p.hostname):
        raise ValueError("URL host is not on the download allowlist.")
    return p.geturl()

def _download_denied_roots() -> List[str]:
    """Directories a download must never write into: OS trees, shell autostart
    folders, and the application's own source directory."""
    candidates: List[str] = [
        os.environ.get("SystemRoot") or "",
        os.environ.get("windir") or "",
        os.environ.get("ProgramFiles") or "",
        os.environ.get("ProgramFiles(x86)") or "",
        os.environ.get("ProgramData") or "",
    ]
    appdata = os.environ.get("APPDATA") or ""
    if appdata:
        candidates.append(os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs", "Startup"))
    if os.name == "nt":
        candidates.append(r"C:\Windows")
    else:
        candidates.extend(["/etc", "/bin", "/sbin", "/usr", "/boot", "/var/lib", "/var/spool"])
    candidates.append(os.path.dirname(os.path.abspath(__file__)))

    denied = set()
    for raw in candidates:
        if not raw:
            continue
        normalized = os.path.normcase(os.path.realpath(raw)).rstrip("\\/")
        if normalized:
            denied.add(normalized)
    return sorted(denied)


def _safe_download_dir(raw: Any) -> str:
    """Validate a client-supplied download directory and return its real path.

    The GUI lets the user browse to any folder, so downloads cannot be limited to
    one allowlisted root. Instead this rejects the locations that would turn an
    arbitrary write into code execution: the OS trees, autostart folders, and the
    app's own source directory. Device-namespace prefixes are also refused.
    """
    text = str(raw or "").strip()
    if not text:
        raise ValueError("The destination folder is not set.")
    if text.startswith(("\\\\?\\", "\\\\.\\", "//?/", "//./")):
        raise ValueError("The destination folder is not valid.")
    if not os.path.isabs(text):
        raise ValueError("The destination folder must be an absolute path.")

    real = os.path.realpath(text)
    normalized = os.path.normcase(real).rstrip("\\/")
    for denied in _download_denied_roots():
        if normalized == denied or normalized.startswith(denied + os.sep):
            raise ValueError("The destination folder is in an OS location that is not allowed.")

    parent = os.path.dirname(real) or real
    if not os.path.isdir(real) and not os.path.isdir(parent):
        raise ValueError("The destination folder was not found.")
    return real


def resolve_download_path(settings: Optional[Dict[str, str]] = None) -> str:
    """Return the effective local download folder from server-side settings.

    The browser never supplies this path. Settings are the single source of
    truth so Discovery Hub, Roxxy, and the legacy Roxxy page all write to the
    same validated destination.
    """
    current = settings if settings is not None else db.get_settings()
    return (
        str(current.get("local_download_path") or "").strip()
        or str(current.get("roxxy_download_path") or "").strip()
        or DEFAULT_PATH
    )


def resolve_download_dir(settings: Optional[Dict[str, str]] = None) -> str:
    """Validate and return the effective local download folder."""
    return _safe_download_dir(resolve_download_path(settings))


def _inspect(url: str) -> Dict[str, Any]:
    url = _validate_http_url(url)
    try:
        r = HTTP.head(url, allow_redirects=False, timeout=(8, 15))
        if r.status_code in (405, 501):
            r.close()
            r = HTTP.get(url, headers={"Range": "bytes=0-0"}, allow_redirects=False, stream=True, timeout=(8, 15))
        ctype = (r.headers.get("Content-Type") or "").split(";")[0].lower()
        cd_name = _content_disposition_name(r.headers.get("Content-Disposition", ""))
        length = r.headers.get("Content-Length")
        location = r.headers.get("Location")
        status = r.status_code
        r.close()
        if 300 <= status < 400 and location:
            from urllib.parse import urljoin
            target = _validate_http_url(urljoin(url, location))
            # Inspect one redirect hop only; never recursively follow unknown redirects.
            r2 = HTTP.head(target, allow_redirects=False, timeout=(8, 15))
            ctype = (r2.headers.get("Content-Type") or "").split(";")[0].lower()
            cd_name = _content_disposition_name(r2.headers.get("Content-Disposition", "")) or cd_name
            length = r2.headers.get("Content-Length") or length
            status = r2.status_code
            r2.close()
            url = target
        path = urlparse(url).path.lower()
        ext = os.path.splitext(path)[1]
        name_ext = os.path.splitext(cd_name)[1].lower()
        chosen_ext = name_ext or ext
        if chosen_ext in {".m3u8", ".mpd"} or ctype in {"application/vnd.apple.mpegurl", "application/x-mpegurl", "application/dash+xml"}:
            engine, kind = "yt-dlp", "manifest"
            if _manifest_is_image_slideshow(url):
                # A playlist of still images is a photo slideshow, not a video;
                # downloading it would produce an unplayable file.
                raise RuntimeError(
                    "This link is an image gallery (.m3u8 playlist of JPEGs), "
                    "not a video. There is no media file to download."
                )
        elif chosen_ext == ".mkv" or "matroska" in ctype or "hevc" in cd_name.lower() or "h265" in cd_name.lower():
            engine, kind = "aria2c", "file"
        elif chosen_ext == ".mp4" or ctype in {"video/mp4", "video/webm", "video/quicktime"}:
            # Direct media files are downloaded with aria2c multi-connection;
            # yt-dlp remains the fallback and the only HLS/DASH handler.
            engine, kind = "aria2c", "file"
        elif ctype.startswith("video/") or ctype in {"application/octet-stream", "binary/octet-stream"} or chosen_ext in VIDEO_EXTS:
            engine, kind = "aria2c", "file"
        else:
            engine, kind = "manual", "unknown"
        return {"engine": engine, "kind": kind, "content_type": ctype, "filename": cd_name,
                "extension": chosen_ext, "content_length": int(length) if str(length or "").isdigit() else None,
                "http_status": status, "url": url}
    except requests.RequestException as exc:
        raise RuntimeError("URL inspection failed. Check provider access or whether the URL expired.") from exc

def _set(job_id: str, **changes: Any) -> None:
    with _lock:
        if job_id in _jobs:
            _jobs[job_id].update(changes)
            _jobs[job_id]["updated_at"] = datetime.now().isoformat(timespec="seconds")


def _is_job_cancelled(job_id: str) -> bool:
    with _lock:
        return bool(_jobs.get(job_id, {}).get("cancel_requested"))


def _terminate_process(pid: Any) -> None:
    """Stop a running downloader process tree without blocking the request."""
    try:
        value = int(pid)
    except (TypeError, ValueError):
        return
    try:
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(value)],
                capture_output=True, text=True, timeout=8, creationflags=creationflags,
            )
        else:
            os.kill(value, signal.SIGTERM)
    except Exception:
        # The process may already have exited between the flag and this call.
        pass


def _prune_job_history_locked(keep: int = LOCAL_JOB_HISTORY_MAX) -> int:
    """Drop the oldest finished jobs so the drawer history stays bounded.

    The caller must hold ``_lock``. Active downloads and jobs whose Library task
    is still queued/validating/registering are never removed: the library worker
    and the UI still update those rows.
    """
    finished = [
        (job_id, job)
        for job_id, job in _jobs.items()
        if job.get("status") in _FINISHED_JOB_STATUSES
        and str(job.get("library_status") or "") not in _LIBRARY_PENDING_STATUSES
    ]
    excess = len(finished) - max(0, int(keep))
    if excess <= 0:
        return 0
    finished.sort(key=lambda pair: str(pair[1].get("created_at") or ""))
    for job_id, _job in finished[:excess]:
        _jobs.pop(job_id, None)
    return excess


def _set_job_library(job_id: Any, status: str, message: str) -> None:
    """Mirror the DB Library stage onto the in-memory download card."""
    if not job_id:
        return
    with _lock:
        if job_id in _jobs:
            _jobs[job_id]["library_status"] = status
            _jobs[job_id]["library_message"] = message
            _jobs[job_id]["updated_at"] = datetime.now().isoformat(timespec="seconds")


def _find_completed_file(output_dir: str, requested_filename: str, engine: str, min_mtime: float = 0.0) -> str:
    """Resolve the actual completed output, including yt-dlp's selected extension.

    ``min_mtime`` keeps a job from claiming an older file that merely shares the
    same stem (for example ``Title.mp4`` from a previous download).
    """
    expected = os.path.join(output_dir, requested_filename)
    if os.path.isfile(expected):
        return expected
    stem = os.path.splitext(requested_filename)[0]
    candidates = []
    try:
        for name in os.listdir(output_dir):
            path = os.path.join(output_dir, name)
            if os.path.isfile(path) and (name == requested_filename or name.startswith(stem + ".")):
                if os.path.splitext(name)[1].lower() in VIDEO_EXTS:
                    if min_mtime and os.path.getmtime(path) < min_mtime - 2.0:
                        continue
                    candidates.append(path)
    except OSError:
        return ""
    if not candidates:
        return ""
    return max(candidates, key=lambda p: os.path.getmtime(p))


def _run_tool(job_id: Any, cmd: List[str], message: str) -> tuple:
    """Run one ffmpeg/ffprobe command without a console window.

    Returns ``(exit_code, tail_line)``; the tail is sanitized before it is
    stored on the job card. A short status message is published first so the
    drawer can show what stage the file is in.
    """
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    _set(job_id, message=message)
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
            creationflags=creationflags,
        )
    except OSError as exc:
        return -1, str(exc)
    tail: List[str] = []
    for line in proc.stdout or []:
        line = line.strip()
        if line:
            tail = (tail + [line])[-4:]
    code = proc.wait()
    return code, (tail[-1] if tail else "")


def _probe_streams(path: str) -> List[Dict[str, str]]:
    """Ask ffprobe for the codec names of every stream in the file."""
    ffprobe = platform_support.resolve_executable("ffprobe")
    if not ffprobe or not os.path.isfile(path):
        return []
    cmd = [
        ffprobe, "-v", "error", "-show_entries", "stream=codec_type,codec_name",
        "-of", "json", path,
    ]
    try:
        out = subprocess.run(
            cmd, capture_output=True, text=True, timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    try:
        data = json.loads(out.stdout or "{}")
    except ValueError:
        return []
    return [row for row in (data.get("streams") or []) if isinstance(row, dict)]


def _probe_duration(path: str) -> float:
    """Best-effort duration probe; 0.0 when ffprobe is missing or fails."""
    ffprobe = platform_support.resolve_executable("ffprobe")
    if not ffprobe or not os.path.isfile(path):
        return 0.0
    cmd = [
        ffprobe, "-v", "error", "-show_entries", "format=duration",
        "-of", "default=nw=1:nk=1", path,
    ]
    try:
        out = subprocess.run(
            cmd, capture_output=True, text=True, timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
    except (OSError, subprocess.TimeoutExpired):
        return 0.0
    try:
        return float(str(out.stdout or "").strip() or 0.0)
    except ValueError:
        return 0.0


def _probe_media(path: str) -> Optional[Dict[str, Any]]:
    """Describe a finished file in one ffprobe call.

    Returns ``{"duration", "format", "has_video", "video_codecs", "has_audio"}``
    or ``None`` when ffprobe is missing, cannot run, or cannot parse the file.
    ``None`` means "cannot judge" and must never block a download.
    """
    ffprobe = platform_support.resolve_executable("ffprobe")
    if not ffprobe or not os.path.isfile(path):
        return None
    cmd = [
        ffprobe, "-v", "error",
        "-show_entries", "format=duration,format_name:stream=codec_type,codec_name",
        "-of", "json", path,
    ]
    try:
        out = subprocess.run(
            cmd, capture_output=True, text=True, timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    try:
        data = json.loads(out.stdout or "{}")
    except ValueError:
        return None
    if not isinstance(data, dict) or (not data.get("streams") and not data.get("format")):
        return None
    fmt = data.get("format") if isinstance(data.get("format"), dict) else {}
    streams = [row for row in (data.get("streams") or []) if isinstance(row, dict)]
    videos = [
        str(row.get("codec_name") or "").lower()
        for row in streams if str(row.get("codec_type") or "").lower() == "video"
    ]
    audios = [row for row in streams if str(row.get("codec_type") or "").lower() == "audio"]
    try:
        duration = float(str(fmt.get("duration") or "").strip() or 0.0)
    except ValueError:
        duration = 0.0
    return {
        "duration": duration,
        "format": str(fmt.get("format_name") or "").strip().lower(),
        "has_video": bool(videos),
        "video_codecs": [codec for codec in videos if codec],
        "has_audio": bool(audios),
    }


def _is_playable_video(path: str) -> Optional[bool]:
    """True when the bytes in ``path`` are a real, seekable video file.

    ``False`` means ffprobe answered and the file is not a playable video:
    a raw JPEG slideshow saved as ``.mp4``, a text manifest, a bare image.
    ``None`` means ffprobe could not answer, so the caller keeps the previous
    trust-the-file behaviour instead of guessing.
    """
    info = _probe_media(path)
    if info is None:
        return None
    if not info["has_video"]:
        return False
    # ``format_name`` lists every alias ffprobe knows, e.g. "mov,mp4,m4a".
    families = {part.strip() for part in info["format"].split(",") if part.strip()}
    if families & _IMAGE_CONTAINERS:
        return False
    codecs = info["video_codecs"]
    if codecs and all(codec in _IMAGE_VIDEO_CODECS for codec in codecs):
        return False
    return info["duration"] > 0


def _manifest_is_image_slideshow(url: str) -> bool:
    """True when an HLS playlist lists only still images (a JPEG slideshow).

    Some sites publish ``index.m3u8`` whose segments are ``img0.jpeg`` ...;
    downloading it yields a concatenated JPEG file that no player can open.
    The playlist prefix is read once (a few KB) so the download is refused
    before hundreds of megabytes are wasted.
    """
    try:
        resp = HTTP.get(
            url, headers={"Range": f"bytes=0-{_MANIFEST_PROBE_BYTES - 1}"},
            stream=True, allow_redirects=True, timeout=(6, 12),
        )
    except requests.RequestException:
        return False
    try:
        if resp.status_code >= 400:
            return False
        prefix = next(resp.iter_content(_MANIFEST_PROBE_BYTES), b"") or b""
    except requests.RequestException:
        return False
    finally:
        resp.close()
    extensions = []
    for line in prefix.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        extensions.append(os.path.splitext(urlparse(line).path)[1].lower())
    # A variant playlist points at .m3u8; a video playlist at .ts/.mp4. Only a
    # playlist whose every segment is an image is refused.
    return bool(extensions) and all(ext in _HSL_IMAGE_SEGMENT_EXTS for ext in extensions)


def _mp4_copy_compatible(path: str) -> Optional[bool]:
    """True when every stream is legally remuxable into an MP4 container.

    ``None`` means ffprobe could not answer, so the caller should just try the
    stream copy and see — ffmpeg itself rejects incompatible codecs quickly.
    """
    streams = _probe_streams(path)
    if not streams:
        return None
    for stream in streams:
        codec = str(stream.get("codec_name") or "").lower()
        kind = str(stream.get("codec_type") or "").lower()
        if kind == "video" and codec and codec not in _MP4_SAFE_VIDEO:
            return False
        if kind == "audio" and codec and codec not in _MP4_SAFE_AUDIO:
            return False
    return True


def _remux_to_mp4(job_id: Any, source: str) -> tuple:
    """Convert one downloaded container file to MP4, preferring stream copy.

    Fast path: ``ffmpeg -c copy -movflags +faststart`` — identical quality,
    seconds of work. Fallback: re-encode video to H.264/AAC when the source
    codecs cannot live inside MP4 (MPEG-2 video and friends). The original file
    is only removed after the MP4 validates (duration > 0); on any failure the
    original is kept untouched so nothing is lost.
    """
    ffmpeg = platform_support.resolve_executable("ffmpeg")
    if not ffmpeg:
        return source, "ffmpeg not found; the file stays in its original format."
    stem = os.path.splitext(source)[0]
    target = stem + ".mp4"
    # A file that already ends in .mp4 cannot be remuxed onto itself, so the
    # rebuilt container lands beside it and only replaces it once it validates.
    # This catches a JPEG slideshow or a bare stream that only *looks* like MP4.
    replace_source = os.path.abspath(target) == os.path.abspath(source)
    if replace_source:
        target = stem + ".remux.mp4"
    creationflags = ["-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
    source_duration = _probe_duration(source)

    def _finish(out_path: str, note: str) -> tuple:
        """Accept ``out_path`` only when it is a plausible video, else keep the source.

        The original file is removed only after the conversion produced a real
        video whose duration matches the source (or is at least plausible when
        the source length is unknown).  A truncated re-encode therefore never
        destroys the only copy of the download.
        """
        if not os.path.isfile(out_path) or os.path.getsize(out_path) <= 0:
            return source, note or "MP4 conversion failed; the original file is kept."
        duration = _probe_duration(out_path)
        playable = _is_playable_video(out_path)
        minimum = _MIN_PLAUSIBLE_DURATION
        if source_duration > 0:
            # Stream copy preserves length; a re-encode may drop a little.
            minimum = max(_MIN_PLAUSIBLE_DURATION, source_duration * 0.9)
        if duration <= 0 or duration < minimum or playable is False:
            try:
                if os.path.abspath(out_path) != os.path.abspath(source):
                    os.remove(out_path)
            except OSError:
                pass
            return source, (
                note or "MP4 conversion produced an incomplete file; the original file is kept."
            )
        if replace_source:
            # Swap the validated container back onto the original name.
            try:
                os.remove(source)
                os.replace(out_path, source)
            except OSError:
                return out_path, "MP4 created, but the original name could not be replaced."
            return source, note
        if os.path.abspath(out_path) != os.path.abspath(source):
            try:
                os.remove(source)
            except OSError:
                return source, "MP4 created, but the original file could not be deleted."
        return out_path, note

    copy_cmd = [
        ffmpeg, *creationflags, "-i", source,
        "-map", "0:v:0?", "-map", "0:a:0?",
        "-c", "copy", "-movflags", "+faststart", target,
    ]
    if _mp4_copy_compatible(source) is not False:
        code, tail = _run_tool(job_id, copy_cmd, "Converting to MP4 (stream copy)...")
        if code == 0:
            return _finish(target, "")
        logger.info("Roxxy remux stream copy failed: exit %s: %s", code, tail[:120])

    encode_cmd = [
        ffmpeg, *creationflags, "-i", source,
        "-map", "0:v:0?", "-map", "0:a:0?",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", target,
    ]
    code, tail = _run_tool(job_id, encode_cmd, "Converting to MP4 (re-encode)...")
    if code == 0:
        return _finish(target, "")
    logger.warning("Roxxy MP4 conversion failed: exit %s: %s", code, tail[:120])
    return _finish(target, "MP4 conversion failed; the original file is kept.")


def _ytdlp_command(exe: str, target: str, url: str) -> List[str]:
    template = os.path.splitext(target)[0] + ".%(ext)s"
    cmd = [
        exe, "--newline", "--no-playlist", "--continue", "--part",
        "--concurrent-fragments", str(YTDLP_FRAGMENT_CONCURRENCY),
        "--fragment-retries", "10", "--retries", "10", "--retry-sleep", "2",
        "--socket-timeout", "20", "--throttled-rate", "100K",
    ]
    if platform_support.resolve_executable("ffmpeg"):
        # HLS/DASH is muxed straight into MP4 so a manifest never lands as a
        # raw transport stream in the Library. Without ffmpeg these flags would
        # make yt-dlp fail, so they are only added when the binary exists.
        cmd += ["--merge-output-format", "mp4", "--remux-video", "mp4"]
    cmd += ["--progress-template", "download:%(progress._percent_str)s", "-o", template, url]
    return cmd


def _aria2c_command(exe: str, output_dir: str, filename: str, url: str) -> List[str]:
    return [
        exe, "--continue=true", "--allow-overwrite=false", "--auto-file-renaming=true",
        f"--max-connection-per-server={ARIA2C_MAX_CONNECTIONS}",
        f"--split={ARIA2C_MAX_CONNECTIONS}",
        f"--min-split-size={ARIA2C_MIN_SPLIT_SIZE}",
        "--file-allocation=none",
        f"--max-tries={ARIA2C_MAX_TRIES}",
        f"--retry-wait={ARIA2C_RETRY_WAIT}",
        "--summary-interval=1", "--console-log-level=notice",
        "--dir", output_dir, "--out", filename, url,
    ]


def _engine_command(engine: str, exe: str, target: str, output_dir: str, url: str) -> List[str]:
    if engine == "yt-dlp":
        return _ytdlp_command(exe, target, url)
    if engine == "aria2c":
        # Use the collision-resolved basename, not the requested filename.
        return _aria2c_command(exe, output_dir, os.path.basename(target), url)
    raise RuntimeError("The local engine could not be determined safely.")


def _engine_sequence(engine: str) -> List[str]:
    # Try the selected downloader once, then the other supported downloader.
    # No third automatic attempt is made after both engines fail.
    if engine == "aria2c":
        return ["aria2c", "yt-dlp"]
    if engine == "yt-dlp":
        return ["yt-dlp", "aria2c"]
    return []


def _remove_incomplete_output(target: str) -> None:
    """Drop partial output before switching engines.

    aria2c writes directly to the target file, while yt-dlp would skip an
    existing target it did not create. Removing the partial file and its
    control files prevents a corrupt "completed" download.
    """
    for path in (target, target + ".aria2", target + ".part"):
        try:
            if os.path.isfile(path):
                os.remove(path)
        except OSError:
            pass
    # yt-dlp leaves per-fragment temp files behind when an HLS/DASH download dies.
    directory = os.path.dirname(os.path.abspath(target))
    prefix = os.path.basename(target) + ".part-Frag"
    try:
        for name in os.listdir(directory):
            if name.startswith(prefix):
                os.remove(os.path.join(directory, name))
    except OSError:
        pass


def _sanitize_process_line(line: str) -> str:
    """Return a short, token-free tail line safe to store and show in the GUI."""
    text = re.sub(r"https?://\S+", "<url>", str(line or ""))
    text = re.sub(
        r"([?&](?:token|sig|signature|expires|key|auth|hdnts)=)[^\s&]+",
        r"\1<redacted>", text, flags=re.I,
    )
    return text.strip()[:200]


def _run_download_process(job_id: str, engine: str, cmd: List[str]) -> tuple:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace",
                            bufsize=1, creationflags=creationflags)
    with _lock:
        _jobs[job_id]["pid"] = proc.pid
    tail: List[str] = []
    for line in proc.stdout or []:
        line = line.strip()
        pct = None
        if engine == "yt-dlp":
            m = re.search(r"(\d+(?:\.\d+)?)%", line)
            if m:
                pct = float(m.group(1))
        else:
            m = re.search(r"\((\d+(?:\.\d+)?)%\)", line)
            if m:
                pct = float(m.group(1))
        if pct is not None:
            _set(job_id, progress=max(0.0, min(100.0, pct)))
            continue
        # Keep only a short sanitized tail; never store URL/command.
        safe = _sanitize_process_line(line) if line and not line.startswith(("http://", "https://")) else ""
        if safe:
            tail = (tail + [safe])[-6:]
            _set(job_id, message=safe[:180])
    return proc.wait(), (tail[-1] if tail else "")


def _stream_path(url: str) -> str:
    try:
        return urlparse(str(url or "")).path
    except Exception:
        return ""


def _refresh_stream_url(meta: Dict[str, Any], stream_snapshot: Dict[str, Any]) -> str:
    """Ask Video Feeds for a freshly signed URL for the same stream.

    Signed CDN links expire while a long download is still running, which is
    the main cause of downloads that die half-way. The refresh keeps the same
    stream by comparing the URL path first and the expected filename second.
    """
    meta_type = str(meta.get("_roxxyType") or meta.get("type") or "").strip()
    meta_id = str(meta.get("id") or "").strip()
    if not meta_type or not meta_id:
        return ""
    import roxxy_module  # local import: keeps module startup free of a cycle
    source = str(meta.get("_roxxySource") or "main").strip().lower()
    if source not in roxxy_module.ROXXY_ALL_SOURCES:
        source = "main"
    data = roxxy_module._roxxy_get(
        f"stream/{quote(meta_type, safe='')}/{quote(meta_id, safe=':')}.json",
        source=source,
    )
    streams = data.get("streams") or []
    old_url = str(stream_snapshot.get("url") or "")
    old_path = _stream_path(old_url)
    old_name = str((stream_snapshot.get("behaviorHints") or {}).get("filename") or "").strip().lower()
    candidates = []
    for stream in streams:
        candidate = str(stream.get("url") or "").strip()
        if candidate.startswith(("http://", "https://")):
            candidates.append((stream, candidate))
    for _, candidate in candidates:
        if old_path and _stream_path(candidate) == old_path:
            try:
                return _validate_http_url(candidate)
            except Exception:
                continue
    if old_name:
        for stream, candidate in candidates:
            hints = stream.get("behaviorHints") or {}
            name = str(hints.get("filename") or stream.get("filename") or "").strip().lower()
            if name == old_name:
                try:
                    return _validate_http_url(candidate)
                except Exception:
                    continue
    return ""


def _looks_like_expiry_error(text: str) -> bool:
    """Transient CDN failures worth one fresh-link retry: expiry, 403/410, drops."""
    return bool(re.search(
        r"http error (401|403|410)|expired|forbidden|gone|token|"
        r"unable to download fragment|timeout|timed out|connection (reset|aborted)",
        text or "", re.I,
    ))


def _validate_completed_file(path: str) -> Dict[str, Any]:
    """Lightweight D1 validation: existence, regular file, allowed video extension, stable size."""
    if not path or not os.path.isfile(path):
        raise ValueError("Downloaded file not found.")
    ext = os.path.splitext(path)[1].lower()
    if ext not in VIDEO_EXTS:
        raise ValueError(f"File extension not supported for the Library: {ext or '(no extension)'}")
    first = os.path.getsize(path)
    if first <= 0:
        raise ValueError("The downloaded file is empty.")
    time.sleep(1.0)
    second = os.path.getsize(path)
    if second <= 0 or second != first:
        raise ValueError("File size is not stable yet; validation will be retried.")
    return {"valid": True, "extension": ext, "size": second, "mtime": os.path.getmtime(path)}


def _identify_roxxy_media(
    task: Dict[str, Any],
    validation: Dict[str, Any],
    learned_rules: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """D2: classify the downloaded title and detect a verified JAV duplicate."""
    metadata = task.get("metadata") or {}
    filename = os.path.basename(task.get("file_path") or "")
    title = str(metadata.get("name") or metadata.get("title") or "").strip()
    description = str(metadata.get("description") or "").strip()
    if learned_rules is None:
        try:
            learned_rules = db.get_learned_classification_rules(limit=500)
        except Exception:
            learned_rules = []
    # Roxxy metadata is preferred over the generated local filename; the file
    # name remains available to the classifier as a second signal. Learned user
    # rules apply only when the deterministic engines do not classify it.
    classification = classification_engine.classify_media(
        filename=filename,
        parent_name=description,
        normalized_title=title or os.path.splitext(filename)[0],
        metadata=metadata,
        learned_rules=learned_rules,
    )
    source = str(metadata.get("_roxxySource") or "").strip().lower()
    # Roxxy's selected manifest defines the import category. Generic classifier
    # signals cannot override a dedicated source category.
    import roxxy_module  # local import: keeps module startup free of a cycle
    forced_category = roxxy_module.source_category(source)
    if forced_category:
        classification = dict(classification)
        classification["detected_category"] = forced_category
        classification["classification_status"] = "classified"
        classification["classification_method"] = f"roxxy_source_{source}"
        classification["category_confidence"] = 100
        classification["signals"] = list(classification.get("signals") or []) + [f"roxxy_source:{source}"]
    category = classification.get("detected_category")
    code = str(metadata.get("jav_code") or classification.get("detected_code") or "").strip().upper()
    if category != "jav":
        code = ""

    duplicate = None
    if category == "jav" and code:
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT id, title, file_name, source_type, content_category "
                "FROM media_items WHERE UPPER(REPLACE(REPLACE(COALESCE(code_id,''),' ',''),'_','-'))=? "
                "ORDER BY id DESC LIMIT 1",
                (code.replace(" ", "").replace("_", "-"),),
            ).fetchone()
        duplicate = dict(row) if row else None

    if duplicate:
        status = "duplicate"
    elif classification.get("classification_status") == "classified":
        status = "identified"
    else:
        status = "needs_review"

    result = dict(validation or {})
    result["d2_identification"] = {
        "classifier_version": classification_engine.CLASSIFIER_VERSION,
        "category": category,
        "classification_status": classification.get("classification_status"),
        "classification_method": classification.get("classification_method"),
        "confidence": classification.get("category_confidence"),
        "signals": classification.get("signals") or [],
        "warnings": classification.get("warnings") or [],
        "engine_results": classification.get("engine_results") or [],
        "attributes": classification.get("attributes") or [],
        "code_id": code or None,
        "duplicate": duplicate,
        "subtitle_policy": (
            "skip" if category == "indo"
            else "roxxy_only" if category == "indo_movie"
            else "eligible_if_needed"
        ),
    }
    return {"status": status, "file_size": int(validation.get("size") or task.get("file_size") or 0),
            "validation": result, "code_id": code, "category": category}



def _roxxy_runtime_minutes(value: Any) -> int:
    """Parse Stremio-style runtime strings into the V1.2 minute unit."""
    if isinstance(value, (int, float)):
        return max(0, int(value))
    match = re.search(r"(\d{1,4})", str(value or ""))
    return int(match.group(1)) if match else 0


def _episode_int(value: Any) -> Optional[int]:
    """Positive integer or None; season/episode numbers are optional."""
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _register_roxxy_media(task: Dict[str, Any]) -> Dict[str, Any]:
    """D3: create/update one local Library record using the Roxxy metadata snapshot."""
    metadata = task.get("metadata") or {}
    validation = task.get("validation") or {}
    identification = validation.get("d2_identification") or {}
    category = identification.get("category") or "uncategorized"
    if identification.get("classification_status") != "classified":
        raise ValueError("Task has no valid D2 classification result yet.")
    path = os.path.abspath(task.get("file_path") or "")
    if not os.path.isfile(path):
        raise ValueError("Local file not found during Library registration.")

    filename = os.path.basename(path)
    title = str(metadata.get("name") or metadata.get("title") or os.path.splitext(filename)[0]).strip()
    if not title:
        title = os.path.splitext(filename)[0]
    release = str(metadata.get("releaseInfo") or "").strip()
    year_match = re.search(r"\b(19\d{2}|20\d{2})\b", release)
    try:
        year_value = int(metadata.get("year") or 0) or (int(year_match.group(1)) if year_match else None)
    except (TypeError, ValueError):
        year_value = int(year_match.group(1)) if year_match else None
    genres = metadata.get("genres") or []
    if not isinstance(genres, list):
        genres = [str(genres)]
    genres = normalize_genre_list([str(g) for g in genres if str(g).strip()])
    runtime = _roxxy_runtime_minutes(metadata.get("runtime"))
    try:
        rating = float(metadata.get("imdbRating") or 0) or None
    except (TypeError, ValueError):
        rating = None
    unique_path = os.path.normcase(os.path.abspath(path))
    # A Donghua episode must stay attached to its series so the Library can
    # group it under the right season/episode instead of a loose movie row.
    season_value = _episode_int(metadata.get("season_num"))
    episode_value = _episode_int(metadata.get("episode_num"))
    series_title = str(metadata.get("series_title") or "").strip() or None
    media_data = {
        "unique_key": "local:" + unique_path,
        "source_type": "local",
        "file_name": filename,
        "file_path": path,
        "file_size": int(validation.get("size") or task.get("file_size") or os.path.getsize(path)),
        "code_id": identification.get("code_id") or None,
        "title": title,
        "original_title": str(metadata.get("original_name") or title),
        "year": year_value,
        "runtime": runtime,
        "studio": str(metadata.get("studio") or "").strip() or None,
        "plot": str(metadata.get("description") or "").strip() or None,
        "content_category": category,
        "is_adult": 1 if category in ("jav", "english_adult", "indo") else 0,
        "has_metadata": 1,
        "metadata_source": "roxxy",
        "season_num": season_value,
        "episode_num": episode_value,
        "series_title": series_title,
        "poster_url": metadata.get("poster") or metadata.get("background") or None,
        "genres": genres,
        "rating": rating,
        "has_subtitle": 0,
        "subtitle_source": "none",
    }
    media_id = db.upsert_media_item(media_data)
    cache_library_poster(media_id, media_data)

    # D3 owns the row it just wrote, so the classifier verdict is recorded here
    # instead of being left "pending" for a later batch pass. A locked/manual row
    # keeps its verdict; only the metadata fields above are refreshed.
    search_title = (
        series_title if (season_value or episode_value) and series_title else title
    )
    if category in db.VALID_CATEGORIES and category != "uncategorized":
        try:
            db.save_classification_result(
                media_id,
                {
                    "classification_status": "classified",
                    "detected_category": category,
                    "normalized_title": search_title,
                    "classification_method": identification.get("classification_method")
                    or "roxxy_d2",
                    "category_confidence": identification.get("confidence"),
                    "signals": identification.get("signals") or [],
                    "classifier_version": identification.get("classifier_version"),
                },
                changed_by="roxxy_d3",
                note="Roxxy D3 library registration",
            )
        except PermissionError:
            pass

    return {"media_id": media_id, "unique_key": media_data["unique_key"],
            "title": title, "category": category}


def cache_library_poster(media_id: int, media_data: Dict[str, Any]) -> Optional[str]:
    """Materialize the Roxxy cover so the Library does not depend on a hotlink."""
    poster_url = str(media_data.get("poster_url") or "").strip()
    if not poster_url:
        return None
    try:
        import metadata_engine as meta_engine
        result = meta_engine.download_poster_image_result(
            poster_url, str(media_data.get("unique_key") or media_id)
        )
        local_path = result.get("local_poster_path")
        if not local_path:
            return None
        db.update_media_poster_state(
            media_id,
            poster_url=result.get("poster_url") or poster_url,
            local_poster_path=local_path,
            status=result.get("poster_status") or "found",
            error=result.get("poster_error"),
            source=str(media_data.get("metadata_source") or "roxxy"),
            replace_url=False,
        )
        return local_path
    except Exception:
        return None


def _roxxy_registration_worker() -> None:
    """Serialized D3 worker: register identified downloads and run subtitle fallback."""
    while True:
        try:
            task = db.claim_roxxy_registration_task()
            if not task:
                time.sleep(2.0)
                continue
            validation = task.get("validation") or {}
            job_id = task.get("download_job_id")
            _set_job_library(job_id, "metadata", "Saving Roxxy metadata and cover to the Library…")
            try:
                registered = _register_roxxy_media(task)
                d3 = {
                    "status": "registered",
                    "media_id": registered["media_id"],
                    "unique_key": registered["unique_key"],
                    "title": registered["title"],
                    "category": registered["category"],
                }
                validation["d3_registration"] = d3
                category = registered["category"]
                item = db.get_media_item(registered["media_id"]) or {}
                _set_job_library(job_id, "subtitle", "Checking Roxxy/embedded subtitles and completing EN/ID…")
                attached_langs: List[str] = []
                provided_error = None
                stream_snapshot = task.get("stream") or {}
                provided_subtitles = stream_snapshot.get("_subtitles")
                if not provided_subtitles:
                    provided_subtitles = (task.get("metadata") or {}).get("subtitles") or []
                if category != "indo":
                    try:
                        attached_langs = attach_provided_subtitles(
                            registered["media_id"], item, provided_subtitles
                        )
                    except Exception as sub_exc:
                        provided_error = str(sub_exc)[:180]
                        validation.setdefault("d3_warnings", []).append(
                            "Roxxy subtitle processing failed: " + provided_error
                        )
                subtitle_result = None
                if attached_langs:
                    subtitle_note = "roxxy_" + "+".join(sorted(set(attached_langs)))
                else:
                    subtitle_note = (
                        "skipped_indonesian" if category == "indo"
                        else "roxxy_only" if category == "indo_movie"
                        else "not_found"
                    )
                    if category not in ("indo", "indo_movie"):
                        try:
                            settings = db.get_settings()
                            subtitle_result = subtitle_engine.fetch_subtitle_for_item(
                                item, torbox_api_key=settings.get("torbox_api_key") or "",
                                opensubtitles_api_key=settings.get("opensubtitles_api_key") or "",
                            )
                            if subtitle_result and subtitle_result.get("subtitle_path"):
                                db.upsert_media_subtitle(
                                    registered["media_id"],
                                    subtitle_result.get("subtitle_lang") or "en",
                                    subtitle_result["subtitle_path"],
                                    subtitle_result.get("subtitle_source") or "roxxy_fallback",
                                    is_embedded=bool(subtitle_result.get("is_embedded", False)),
                                    stream_index=subtitle_result.get("stream_index"),
                                    verified=True,
                                    track_kind=subtitle_result.get("track_kind") or "full",
                                )
                                subtitle_note = "found"
                        except Exception as sub_exc:
                            # Subtitle failure must not roll back a valid Library registration.
                            validation.setdefault("d3_warnings", []).append(
                                "Subtitle processing failed: " + str(sub_exc)[:180]
                            )
                            subtitle_note = "error"
                validation["d3_registration"]["subtitle_status"] = subtitle_note
                db.update_roxxy_library_task(
                    task["id"], "completed", int(validation.get("size") or task.get("file_size") or 0),
                    validation, None
                )
                _set_job_library(
                    job_id, "completed",
                    f"Library terdaftar (ID {registered['media_id']}); subtitle: {subtitle_note}."
                )
            except Exception as exc:
                db.update_roxxy_library_task(
                    task["id"], "failed", int(validation.get("size") or task.get("file_size") or 0),
                    validation, "D3 registration failed: " + str(exc)
                )
                _set_job_library(job_id, "failed", str(exc)[:250])
        except Exception:
            time.sleep(3.0)


def attach_provided_subtitles(
    media_id: int, item: Dict[str, Any], provided: Any
) -> List[str]:
    """Persist subtitle tracks already supplied by Roxxy; returns attached languages."""
    langs: List[str] = []
    for track in subtitle_engine.fetch_provided_subtitles(provided, item):
        db.upsert_media_subtitle(
            media_id,
            track["subtitle_lang"],
            track["subtitle_path"],
            track.get("subtitle_source") or "roxxy",
            is_embedded=False,
            verified=True,
            track_kind=track.get("track_kind") or "full",
        )
        langs.append(track["subtitle_lang"])
    return langs


def _library_task_worker() -> None:
    """One serialized worker: validate (D1), then identify/classify (D2)."""
    while True:
        try:
            task = db.claim_roxxy_library_task()
            if not task:
                time.sleep(2.0)
                continue
            try:
                job_id = task.get("download_job_id")
                _set_job_library(job_id, "validating", "Validating the file and identifying the category…")
                result = _validate_completed_file(task["file_path"])
                identified = _identify_roxxy_media(task, result)
                db.update_roxxy_library_task(
                    task["id"], identified["status"], identified["file_size"],
                    identified["validation"],
                    "Duplicate code already exists in Library" if identified["status"] == "duplicate" else None,
                )
                messages = {
                    "identified": "File valid and category identified; ready for Library registration.",
                    "duplicate": "JAV code already exists in the Library; it cannot be created as a duplicate entry.",
                    "needs_review": "File valid, but the category is not convincing enough; manual review needed.",
                }
                _set_job_library(job_id, identified["status"], messages[identified["status"]])
            except Exception as exc:
                db.update_roxxy_library_task(task["id"], "failed", 0, {}, str(exc))
                _set_job_library(task.get("download_job_id"), "failed", str(exc)[:250])
        except Exception:
            time.sleep(3.0)


def start_library_task_worker() -> None:
    """Start exactly one persistent post-download worker per application process."""
    global _library_worker_started
    with _library_worker_lock:
        if _library_worker_started:
            return
        db.recover_roxxy_library_tasks()
        db.promote_roxxy_validated_tasks_for_identification()
        thread = job_registry.spawn(
            "roxxy-library-queue", _library_task_worker, label="Roxxy library queue",
        )
        _library_worker_started = True
        global _registration_worker_started
        if not _registration_worker_started:
            job_registry.spawn(
                "roxxy-library-registration", _roxxy_registration_worker,
                label="Roxxy library registration",
            )
            _registration_worker_started = True


def _run_job(job_id: str, engine: str, url: str, output_dir: str, filename: str,
             resume: bool = False, target_path: str | None = None) -> None:
    with _workers:
        if _is_job_cancelled(job_id):
            _set(job_id, status="cancelled", message="Download cancelled before it started.", pid=None)
            return
        _set(job_id, status="downloading", message="Downloader started.")
        try:
            os.makedirs(output_dir, exist_ok=True)
            target = target_path or os.path.join(output_dir, filename)
            if os.path.dirname(os.path.abspath(target)) != os.path.abspath(output_dir):
                target = os.path.join(output_dir, filename)
            if not resume:
                stem, ext = os.path.splitext(target)
                n = 1
                while os.path.exists(target):
                    target = f"{stem} ({n}){ext}"
                    n += 1
            _set(job_id, target_path=target)
            if resume:
                # A manual retry may reuse a signed URL that has already
                # expired; resolve a fresh link for the same stream.
                try:
                    with _lock:
                        meta_snapshot = dict(_jobs.get(job_id, {}).get("meta_snapshot") or {})
                        stream_snapshot = dict(_jobs.get(job_id, {}).get("stream_snapshot") or {})
                    refreshed = _refresh_stream_url(meta_snapshot, stream_snapshot)
                except Exception:
                    refreshed = ""
                if refreshed:
                    url = refreshed
                    _set(job_id, url=url, message="CDN link refreshed; resuming download.")
            attempted: List[str] = []
            final_engine = engine
            succeeded = False
            last_tail = ""
            last_engine = ""
            plan = _engine_sequence(engine)
            if not plan:
                raise RuntimeError("Local engine is not valid; use yt-dlp or aria2c.")
            for index, current in enumerate(plan):
                if _is_job_cancelled(job_id):
                    raise _JobCancelled()
                exe = shutil.which(current)
                if not exe:
                    attempted.append(f"{current}: not found")
                    logger.warning("Roxxy download %s: %s not found.", job_id, current)
                    _set(job_id, message=f"{current} not found; trying the next engine.")
                    continue
                if index > 0:
                    # Do not let the next engine resume or skip a partial file
                    # produced by the previous engine.
                    _remove_incomplete_output(target)
                    _set(job_id, progress=0.0, message=f"{plan[index - 1]} failed, trying {current}.")
                _set(job_id, engine_active=current)
                last_engine = current
                cmd = _engine_command(current, exe, target, output_dir, url)
                try:
                    exit_code, tail = _run_download_process(job_id, current, cmd)
                except Exception as engine_exc:
                    exit_code = -1
                    tail = _sanitize_process_line(str(engine_exc)) or type(engine_exc).__name__
                if _is_job_cancelled(job_id):
                    raise _JobCancelled()
                if exit_code == 0:
                    final_engine = current
                    succeeded = True
                    logger.info("Roxxy download %s finished with %s.", job_id, current)
                    break
                last_tail = tail or last_tail
                detail = f" — {tail[:90]}" if tail else ""
                attempted.append(f"{current}: exit {exit_code}{detail}")
                logger.warning("Roxxy download %s failed with %s (exit %s): %s",
                               job_id, current, exit_code, tail or "no output detail")
                _set(job_id, message=(f"{current} failed (exit {exit_code}){detail}")[:250])

            if not succeeded and _looks_like_expiry_error(last_tail):
                # Signed CDN links expire while a long download is still
                # running. Ask Video Feeds for a fresh link and retry once
                # with the last engine before giving up.
                try:
                    with _lock:
                        meta_snapshot = dict(_jobs.get(job_id, {}).get("meta_snapshot") or {})
                        stream_snapshot = dict(_jobs.get(job_id, {}).get("stream_snapshot") or {})
                    refreshed = _refresh_stream_url(meta_snapshot, stream_snapshot)
                except Exception as refresh_exc:
                    refreshed = ""
                    attempted.append(f"refresh link: {str(refresh_exc)[:80]}")
                retry_exe = shutil.which(last_engine) if refreshed else None
                if refreshed and retry_exe:
                    _remove_incomplete_output(target)
                    _set(job_id, progress=0.0, engine_active=last_engine,
                         message="The CDN link expired; retrying with a new link.")
                    cmd = _engine_command(last_engine, retry_exe, target, output_dir, refreshed)
                    try:
                        exit_code, tail = _run_download_process(job_id, last_engine, cmd)
                    except Exception as engine_exc:
                        exit_code = -1
                        tail = _sanitize_process_line(str(engine_exc)) or type(engine_exc).__name__
                    if exit_code == 0:
                        final_engine = last_engine
                        succeeded = True
                        logger.info("Roxxy download %s finished with a new link.", job_id)
                    else:
                        detail = f" — {tail[:90]}" if tail else ""
                        attempted.append(f"{last_engine} (new link): exit {exit_code}{detail}")

            if _is_job_cancelled(job_id):
                raise _JobCancelled()

            if not succeeded:
                last_error = attempted[-1] if attempted else "No local downloader is available."
                logger.error("Roxxy download %s stopped after two engines: %s",
                             job_id, "; ".join(attempted) or last_error)
                raise RuntimeError(("; ".join(attempted) or last_error)[:240])

            _set(job_id, status="completed", progress=100.0, message="Download finished.",
                 completed_at=datetime.now().isoformat(timespec="seconds"), engine_active=final_engine)
            with _lock:
                completed_job = dict(_jobs.get(job_id) or {})
            final_path = _find_completed_file(
                output_dir, os.path.basename(target), final_engine,
                float(completed_job.get("started_ts") or 0)
            )
            if final_path:
                # The extension is not proof: a JPEG slideshow ``index.m3u8``
                # downloaded by yt-dlp lands as ``index.mp4`` while its bytes
                # are still raw JPEG. Probe the result, and rebuild the
                # container whenever it is not a playable video or is still a
                # non-MP4 container the job asked to convert.
                if _is_job_cancelled(job_id):
                    raise _JobCancelled()
                extension = os.path.splitext(final_path)[1].lower()
                playable = _is_playable_video(final_path)
                if playable is False:
                    _set(job_id, message="The result file is not a playable video; trying to repair...")
                    try:
                        fixed, fix_note = _remux_to_mp4(job_id, final_path)
                    except Exception as remux_exc:  # conversion must never kill a finished download
                        fixed, fix_note = final_path, f"MP4 conversion failed: {str(remux_exc)[:120]}"
                    if fixed == final_path and _is_playable_video(fixed) is False:
                        raise RuntimeError(
                            "The result file is not a playable video (image playlist or "
                            "broken stream). The download was rejected to keep the Library clean. "
                            + (fix_note or "")
                        )
                    final_path, extension = fixed, os.path.splitext(fixed)[1].lower()
                # A raw transport stream (or other non-MP4 container) is
                # remuxed to MP4 before Library registration. The conversion
                # runs only when the job asked for it or the engine produced a
                # .ts, and the original stays on disk whenever it fails.
                convert = bool(completed_job.get("convert_mp4")
                               or extension in _MUX_COPY_EXTS)
                if convert and extension != ".mp4":
                    if _is_job_cancelled(job_id):
                        raise _JobCancelled()
                    try:
                        remuxed, remux_note = _remux_to_mp4(job_id, final_path)
                    except Exception as remux_exc:  # conversion must never kill a finished download
                        remuxed, remux_note = final_path, f"MP4 conversion failed: {str(remux_exc)[:120]}"
                    if remuxed != final_path:
                        logger.info("Roxxy download %s converted to MP4: %s", job_id, os.path.basename(remuxed))
                        final_path = remuxed
                        _set(job_id, message="Download finished; the file was converted to MP4.")
                    elif remux_note:
                        _set(job_id, message=f"Download finished. {remux_note}")
                task_id = db.enqueue_roxxy_library_task(
                    job_id, final_path,
                    completed_job.get("meta_snapshot") or {},
                    completed_job.get("stream_snapshot") or {},
                )
                _set(job_id, library_task_id=task_id, library_status="queued",
                     message="Download finished. Waiting for Library validation & registration.")
            else:
                _set(job_id, library_status="failed",
                     message="Download finished, but the result file was not found for Library validation.")
        except _JobCancelled:
            _set(job_id, status="cancelled", progress=0.0,
                 message="Download cancelled by the user.", pid=None,
                 completed_at=datetime.now().isoformat(timespec="seconds"))
            logger.info("Roxxy download %s cancelled by the user.", job_id)
        except Exception as exc:
            _set(job_id, status="failed", message=str(exc)[:250])
        finally:
            _set(job_id, pid=None)
            with _lock:
                _prune_job_history_locked()

@localdl_bp.post("/api/roxxy/local/inspect")
def api_local_inspect():
    data = request.get_json(silent=True) or {}
    stream = data.get("stream") or {}
    try:
        info = _inspect(stream.get("url") or "")
        return jsonify({"ok": True, "inspection": {k:v for k,v in info.items() if k != "url"}})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)[:250]}), 400

@localdl_bp.post("/api/roxxy/local/start")
def api_local_start():
    """Adapter kept for older clients; the shared dispatcher calls the core."""
    return _local_start_payload(request.get_json(silent=True) or {})


def _local_start_payload(data: Any) -> Any:
    data = dict(data) if isinstance(data, dict) else {}
    stream = data.get("stream") or {}
    try:
        meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
        canonicalize_request(
            {
                "title": meta.get("name") or meta.get("title") or stream.get("name"),
                "category": meta.get("content_category") or "",
                "metadata": meta,
                "subtitles": data.get("subtitles") or [],
                "stream": stream,
            },
            source_type="direct",
            surface=str(meta.get("_roxxySource") or "roxxy"),
        )
        url = _validate_http_url(stream.get("url") or "")
        info = _inspect(url)
        if info["engine"] not in {"yt-dlp", "aria2c"}:
            return jsonify({"ok": False, "error": "The URL has not been identified as a downloadable media/file."}), 400
        requested_engine = str(data.get("engine") or "").strip().lower()
        engine_name = (
            requested_engine
            if requested_engine in {"yt-dlp", "aria2c"}
            else info["engine"]
        )
        # Folder tujuan hanya berasal dari setting server yang tervalidasi.
        # Payload lama masih boleh membawa download_path, tetapi diabaikan.
        outdir = resolve_download_dir()
        supplied_name = info.get("filename")
        if supplied_name:
            filename = _safe_filename(supplied_name)
        else:
            ext = info.get("extension") or CONTENT_TYPE_EXTS.get(info.get("content_type") or "")
            if not ext:
                ext = ".mp4" if engine_name == "yt-dlp" else ".bin"
            filename = _fallback_name({**data, "name": stream.get("name"), "meta": data.get("meta")}, ext)
        # Explicit MP4 conversion (default on): a .ts download is remuxed to
        # MP4 before Library registration. `convert_mp4: false` keeps the raw
        # container for callers that want the original bytes.
        convert_mp4 = data.get("convert_mp4")
        convert_mp4 = True if convert_mp4 is None else bool(convert_mp4)
        job_id = uuid.uuid4().hex[:12]
        stream_snapshot = dict(stream)
        provided_subs = data.get("subtitles")
        if isinstance(provided_subs, list) and provided_subs:
            stream_snapshot["_subtitles"] = provided_subs[:20]
        job = {"id": job_id, "title": str((data.get("meta") or {}).get("name") or stream.get("name") or filename),
               "filename": filename, "engine": engine_name, "engine_active": engine_name,
               "status": "queued", "progress": 0.0,
               "message": "Waiting for a downloader slot.", "output_dir": outdir,
               "created_at": datetime.now().isoformat(timespec="seconds"), "updated_at": datetime.now().isoformat(timespec="seconds"),
               "completed_at": None, "pid": None, "attempts": 0,
               # Kept in memory only for retry; never serialised to the UI.
               "url": info["url"], "started_ts": time.time(),
               "meta_snapshot": data.get("meta") or {},
               "stream_snapshot": stream_snapshot,
               "convert_mp4": convert_mp4}
        with _lock:
            _jobs[job_id] = job
            _prune_job_history_locked()
        job_registry.spawn(
            f"roxxy-download-{job_id}", _run_job,
            (job_id, engine_name, info["url"], outdir, filename),
            label=f"Roxxy download {filename}",
        )
        return jsonify({"ok": True, "job": {k:v for k,v in job.items() if k not in {"output_dir","pid","url","started_ts"}}, "inspection": {k:v for k,v in info.items() if k not in {"url"}}})
    except DownloadRequestError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)[:250]}), 400

@localdl_bp.get("/api/roxxy/library-queue")
def api_library_queue():
    try:
        tasks = db.list_roxxy_library_tasks(100)
        for task in tasks:
            file_path = task.get("file_path") or ""
            task.pop("file_path", None)
            task.pop("stream", None)
            # Keep only the display metadata needed by the local UI.
            meta = task.get("metadata") or {}
            task["title"] = meta.get("name") or meta.get("title") or os.path.basename(file_path)
            task["file_name"] = os.path.basename(file_path)
            task["jav_code"] = meta.get("jav_code") or meta.get("code") or ""
            validation = task.get("validation") or {}
            task["identification"] = validation.get("d2_identification") or {}
            task["registration"] = validation.get("d3_registration") or {}
            task["d3_warnings"] = validation.get("d3_warnings") or []
            task.pop("metadata", None)
            task.pop("validation", None)
        return jsonify({"ok": True, "tasks": tasks})
    except Exception:
        return jsonify({"ok": False, "error": "The Library queue could not be read."}), 500


@localdl_bp.get("/api/roxxy/local/queue")
def api_local_queue():
    with _lock:
        jobs = [dict(j) for j in _jobs.values()]
    jobs.sort(key=lambda j: j["created_at"], reverse=True)
    for job in jobs:
        job.pop("output_dir", None)
        job.pop("pid", None)
        job.pop("url", None)
        job.pop("started_ts", None)
        job.pop("meta_snapshot", None)
        job.pop("stream_snapshot", None)
        job.pop("target_path", None)
        job.pop("cancel_requested", None)
        job.pop("convert_mp4", None)
    return jsonify({"ok": True, "jobs": jobs})

@localdl_bp.post("/api/roxxy/local/clear")
def api_local_clear():
    """Hapus riwayat download lokal yang sudah selesai atau gagal.

    Download yang masih queued/downloading dan job yang Library-nya masih
    diproses tidak pernah dihapus.
    """
    with _lock:
        removed = _prune_job_history_locked(keep=0)
        remaining = len(_jobs)
    return jsonify({"ok": True, "removed": removed, "jobs": remaining})

@localdl_bp.post("/api/roxxy/local/retry/<job_id>")
def api_local_retry(job_id: str):
    with _lock:
        old = dict(_jobs.get(job_id) or {})
    if not old:
        return jsonify({"ok": False, "error": "Download job not found; restart from the catalog."}), 404
    if old.get("status") != "failed":
        return jsonify({"ok": False, "error": "Only failed downloads can be retried."}), 400
    url = str(old.get("url") or "")
    if not url:
        return jsonify({"ok": False, "error": "The previous session URL is no longer available (the app was restarted). Pick it again from the catalog."}), 409
    attempts = int(old.get("attempts") or 0)
    if attempts >= RETRY_LIMIT:
        return jsonify({"ok": False, "error": f"The retry limit of {RETRY_LIMIT}x has been reached for this file."}), 409
    try:
        # Re-validate: the stored directory may have been tampered with or removed.
        outdir = _safe_download_dir(old.get("output_dir"))
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    with _lock:
        job = _jobs[job_id]
        job.update(
            status="queued", progress=0.0, pid=None, completed_at=None,
            message="Waiting for a downloader slot (retry).",
            engine_active=old.get("engine"),
            library_status=None, library_task_id=None, library_message=None,
            attempts=attempts + 1, started_ts=time.time(),
            updated_at=datetime.now().isoformat(timespec="seconds"),
        )
        snapshot = {k: v for k, v in job.items() if k not in {"output_dir", "pid", "url", "started_ts", "target_path"}}
    job_registry.spawn(
        f"roxxy-download-{job_id}-r{attempts + 1}", _run_job,
        (job_id, old.get("engine"), url, outdir, old.get("filename"), True, old.get("target_path")),
        label=f"Roxxy retry {old.get('filename') or job_id}",
    )
    return jsonify({"ok": True, "job": snapshot})


@localdl_bp.post("/api/roxxy/local/cancel/<job_id>")
def api_local_cancel(job_id: str):
    """Batalkan job queued/downloading dan hentikan proses downloadernya.

    Job yang sudah selesai (termasuk validasi Library) tidak boleh dibatalkan.
    """
    with _lock:
        job = _jobs.get(job_id)
        if not job:
            return jsonify({"ok": False, "error": "Download job not found."}), 404
        if job.get("status") in _FINISHED_JOB_STATUSES:
            return jsonify({"ok": False, "error": "The download job has already finished."}), 400
        pid = job.get("pid")
        job.update(
            status="cancelled",
            message="Download cancelled by the user.",
            cancel_requested=True,
            pid=None,
            completed_at=datetime.now().isoformat(timespec="seconds"),
            updated_at=datetime.now().isoformat(timespec="seconds"),
        )
        snapshot = {
            k: v for k, v in job.items()
            if k not in {"output_dir", "pid", "url", "started_ts", "meta_snapshot", "stream_snapshot", "target_path", "cancel_requested"}
        }
    _terminate_process(pid)
    return jsonify({"ok": True, "job": snapshot})
