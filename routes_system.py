"""Route handlers for the system surface."""

import hashlib
import ipaddress
import os
import re
import shlex
import threading
import time
from collections import OrderedDict
from urllib.parse import quote, urljoin, urlparse

import requests
from environment import get_environment_info as _get_environment_info
from flask import Blueprint, Response, jsonify, request
from player_detection import (
    detect_installed_players,
    launch_android_intent,
    launch_player_process,
    resolve_player_binary,
)
import database_manager as db
import dns_pin
import dual_subtitle_engine as dual_subs
import media_payloads as media_payload
import subtitle_engine

bp = Blueprint("system", __name__)


@bp.route("/api/health", methods=["GET"])
def api_health():
    """Report DB and core dependency health without exposing secrets."""
    checks = {}
    try:
        def probe_database():
            with db.get_connection() as conn:
                conn.execute("SELECT 1").fetchone()
                required = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('settings', 'media_items')"
                ).fetchall()
                names = {row[0] for row in required}
                missing = sorted({"settings", "media_items"} - names)
                if missing:
                    raise RuntimeError(f"Incomplete schema: {', '.join(missing)}")
        db.run_with_sqlite_retry(probe_database)
        checks["database"] = {"ok": True}
    except Exception as exc:
        checks["database"] = {"ok": False, "error": str(exc)}
    checks["python"] = {"ok": True}
    healthy = all(value.get("ok") for value in checks.values())
    payload = {"ok": healthy, "checks": checks}
    if not healthy:
        payload["error"] = "One or more dependencies are unhealthy."
    return jsonify(payload), (200 if healthy else 503)


# Outbound identity probe for users who route the whole OS through a VPN
# (full tunnel). It reports the public IP this server actually leaves from plus
# the proxy variables requests honours, so a user can confirm the tunnel covers
# Flask and the download tools - not just the browser. Never returns proxy
# credentials; only scheme/host/port and whether credentials are present.
_EGRESS_IP_ENDPOINTS = (
    "https://api.ipify.org?format=json",
    "https://www.cloudflare.com/cdn-cgi/trace",
)
_EGRESS_TIMEOUT = (3, 5)
_PROXY_ENV_KEYS = (
    "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy",
)


def _proxy_env_summary() -> dict:
    """Summarise configured outbound proxies without leaking credentials."""
    entries = []
    seen = set()
    for key in _PROXY_ENV_KEYS:
        raw = (os.environ.get(key) or "").strip()
        if not raw:
            continue
        parsed = urlparse(raw if "://" in raw else "http://" + raw)
        host = parsed.hostname or ""
        if not host:
            continue
        signature = ((parsed.scheme or "").lower(), host, parsed.port)
        if signature in seen:
            continue
        seen.add(signature)
        entries.append({
            "key": key,
            "scheme": (parsed.scheme or "").lower(),
            "host": host,
            "port": parsed.port,
            "has_credentials": bool(parsed.username or parsed.password),
        })
    no_proxy = (os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or "").strip()
    return {"configured": bool(entries), "entries": entries, "no_proxy": no_proxy}


def _public_ip_lookup() -> tuple:
    """Return ``(ip, error)``; ``ip`` is empty when every probe failed."""
    error = ""
    for url in _EGRESS_IP_ENDPOINTS:
        try:
            response = requests.get(url, timeout=_EGRESS_TIMEOUT)
        except requests.RequestException as exc:
            error = str(exc) or exc.__class__.__name__
            continue
        if response.status_code != 200:
            error = f"HTTP {response.status_code}"
            continue
        ip = ""
        try:
            payload = response.json()
            ip = str((payload or {}).get("ip") or "").strip()
        except ValueError:
            ip = ""
        if not ip:
            for line in (response.text or "").splitlines():
                if line.startswith("ip="):
                    ip = line.split("=", 1)[1].strip()
                    break
        if ip:
            return ip, ""
    return "", error


@bp.route("/api/system/egress", methods=["GET"])
def api_system_egress():
    """Report the server's outbound identity so a full-tunnel VPN can be verified."""
    check_ip = str(request.args.get("ip", "1")).lower() not in {"0", "false", "no"}
    public_ip = ""
    ip_error = ""
    if check_ip:
        public_ip, ip_error = _public_ip_lookup()
    payload = {
        "ok": True,
        "proxy": _proxy_env_summary(),
        "pinned_hosts": sorted(dns_pin.pinned_hosts()),
        "public_ip": public_ip or None,
        "ip_error": ip_error,
        "checked_at": int(time.time()),
    }
    return jsonify(payload)


# Optional comma-separated allowlist for Roxxy player/subtitle hosts. Off by
# default so provider CDN changes cannot silently break playback; when set only
# these hosts (and their subdomains) may be launched or proxied.
_PLAYER_HOST_ALLOWLIST = tuple(
    entry.strip().lower().lstrip("*.").rstrip(".")
    for entry in (os.environ.get("TBH_PLAYER_HOST_ALLOWLIST") or "").split(",")
    if entry.strip()
)
_SUBTITLE_MAX_BYTES = 2 * 1024 * 1024
_SUBTITLE_LIMIT = 8


def _host_is_private(host: str) -> bool:
    """True when a host is loopback/private/reserved and must never be fetched."""
    value = str(host or "").strip().rstrip(".").lower()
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
    if not _PLAYER_HOST_ALLOWLIST:
        return True
    value = str(host or "").strip().rstrip(".").lower()
    return any(value == allowed or value.endswith("." + allowed) for allowed in _PLAYER_HOST_ALLOWLIST)


def _validate_player_url(raw_url) -> str:
    """Validate a player/subtitle URL without performing DNS lookups.

    The browser and the external player fetch these URLs; the local server only
    proxies subtitles. Unsafe schemes, embedded credentials, private/loopback
    hosts, and hosts outside the optional allowlist are rejected.
    """
    text = str(raw_url or "").strip()
    if not text or len(text) > 2048:
        raise ValueError("Player URL is required (maximum 2048 characters).")
    parsed = urlparse(text)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise ValueError("Player URL must use HTTP/HTTPS.")
    if parsed.username or parsed.password:
        raise ValueError("Player URL must not contain credentials.")
    if _host_is_private(parsed.hostname):
        raise ValueError("Player URL points to a local/private network that is not allowed.")
    if not _host_allowed(parsed.hostname):
        raise ValueError("Player URL host is not in the allowlist.")
    return text


def _is_hls_url(url: str) -> bool:
    """True when a player URL looks like an HLS manifest (``.m3u8``)."""
    parsed = urlparse(url)
    return ".m3u8" in f"{parsed.path}?{parsed.query}".lower()


# Roxxy hands out signed, extension-less forwarder URLs. The only reliable way
# to tell an HLS manifest from a progressive MP4 is the response itself, so the
# first web play for such a URL performs one bounded HEAD (with a ranged GET
# fallback for hosts that reject HEAD). Results are cached briefly.
_HLS_PROBE_CACHE: OrderedDict[str, tuple[float, "bool | None"]] = OrderedDict()
_HLS_PROBE_TTL_SECONDS = 300.0
_HLS_PROBE_CACHE_MAX = 128
_HLS_PROBE_LOCK = threading.Lock()
_HLS_PROBE_TIMEOUT = (3, 4)
_HLS_PROBE_PREFIX_BYTES = 1024
_HLS_PROBE_PROGRESSIVE_EXTENSIONS = (
    ".mp4", ".m4v", ".webm", ".mov", ".mkv", ".avi", ".wmv", ".flv", ".mpd",
)


def _is_hls_content_type(value) -> bool:
    """True for the Apple/legacy HLS MIME types used by Roxxy CDNs."""
    return "mpegurl" in str(value or "").lower()


def _probe_hls(url: str) -> "bool | None":
    """Return True for HLS, False for a clear non-HLS media URL, else None.

    ``None`` means the host refused or the answer was inconclusive. The browser
    then treats the URL as an HLS candidate and falls back to native video, so
    a probe failure never makes a playable MP4 unreachable.
    """
    if _is_hls_url(url):
        return True
    path = urlparse(url).path.lower()
    if path.endswith(_HLS_PROBE_PROGRESSIVE_EXTENSIONS):
        return False
    cache_key = hashlib.sha256(url.encode("utf-8")).hexdigest()
    now = time.time()
    with _HLS_PROBE_LOCK:
        cached = _HLS_PROBE_CACHE.get(cache_key)
        if cached and now - cached[0] < _HLS_PROBE_TTL_SECONDS:
            _HLS_PROBE_CACHE.move_to_end(cache_key)
            return cached[1]
    state = _probe_hls_uncached(url)
    with _HLS_PROBE_LOCK:
        _HLS_PROBE_CACHE[cache_key] = (now, state)
        _HLS_PROBE_CACHE.move_to_end(cache_key)
        while len(_HLS_PROBE_CACHE) > _HLS_PROBE_CACHE_MAX:
            _HLS_PROBE_CACHE.popitem(last=False)
    return state


def _probe_hls_uncached(url: str) -> "bool | None":
    """One HEAD hop plus, when needed, a 1 KB ranged GET; never logs the URL."""
    response = None
    try:
        response = requests.head(
            url, allow_redirects=False, timeout=_HLS_PROBE_TIMEOUT
        )
        status = response.status_code
        location = response.headers.get("Location")
        if 300 <= status < 400 and location:
            target = _validate_player_url(urljoin(url, location))
            response.close()
            response = requests.head(
                target, allow_redirects=False, timeout=_HLS_PROBE_TIMEOUT
            )
            url = target
            status = response.status_code
        content_type = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if _is_hls_content_type(content_type):
            return True
        if 200 <= status < 300 and content_type:
            if content_type.startswith("video/") or content_type in {
                "application/octet-stream", "binary/octet-stream",
            }:
                return False
            # An HTML challenge page says nothing about the media itself.
            return None
    except (requests.RequestException, ValueError, OSError):
        return None
    finally:
        if response is not None:
            try:
                response.close()
            except Exception:  # closing a probe response must never raise
                pass

    # Some CDNs reject HEAD but serve the same URL with GET. Read only the
    # first kilobyte; an MP4 `ftyp` box or an `#EXTM3U` header decides it.
    response = None
    try:
        response = requests.get(
            url,
            headers={"Range": f"bytes=0-{_HLS_PROBE_PREFIX_BYTES - 1}"},
            allow_redirects=False,
            stream=True,
            timeout=_HLS_PROBE_TIMEOUT,
        )
        prefix = next(response.iter_content(_HLS_PROBE_PREFIX_BYTES), b"") or b""
        content_type = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if _is_hls_content_type(content_type):
            return True
        if prefix.lstrip(b"\xef\xbb\xbf \t\r\n").upper().startswith(b"#EXTM3U"):
            return True
        if prefix or content_type.startswith("video/"):
            return False
        return None
    except (requests.RequestException, OSError):
        return None
    finally:
        if response is not None:
            try:
                response.close()
            except Exception:  # closing a probe response must never raise
                pass


def _normalize_subtitle_language(value) -> str:
    language = subtitle_engine.normalize_subtitle_language(value)
    if language:
        return language
    tag = re.sub(r"[^a-z0-9-]", "", str(value or "").strip().lower())
    return tag[:16]


def _validated_subtitles(entries) -> list:
    """Keep bounded, public en/id subtitle tracks for playback."""
    if not isinstance(entries, list):
        return []
    tracks = []
    seen = set()
    for entry in entries[:_SUBTITLE_LIMIT]:
        if not isinstance(entry, dict):
            continue
        language = _normalize_subtitle_language(
            entry.get("lang") or entry.get("language") or entry.get("langName") or entry.get("name")
        )
        if language not in ("en", "id") or language in seen:
            continue
        url = str(entry.get("url") or entry.get("vtt_url") or entry.get("subtitle_url") or "").strip()
        if not url or url.startswith("/"):
            continue
        try:
            url = _validate_player_url(url)
        except ValueError:
            continue
        seen.add(language)
        label = str(entry.get("label") or entry.get("name") or language).strip()[:64]
        tracks.append({"url": url, "language": language, "label": label})
    tracks.sort(key=lambda t: 0 if t["language"] == "en" else 1)
    return tracks


def _download_player_subtitles(tracks: list) -> list:
    """Cache external subtitles locally for VLC/MPV; skip failures per track."""
    cached = []
    for track in tracks:
        digest = hashlib.sha256(track["url"].encode("utf-8")).hexdigest()[:12]
        path = subtitle_engine._download_provided_subtitle(
            track["url"], f"player_{digest}_{track['language']}", _SUBTITLE_MAX_BYTES
        )
        if not path:
            continue
        cached.append({
            "language": track["language"],
            "subtitle_path": path,
            "subtitle_lang": track["language"],
            "verified": True,
            "is_embedded": False,
        })
    return cached


def _build_player_command(bin_path: str, player_type: str, extra_args: str,
                          url: str, tracks: list) -> list:
    cmd = [bin_path]
    if extra_args:
        try:
            cmd.extend(shlex.split(extra_args, posix=(os.name != "nt")))
        except Exception:
            cmd.extend(extra_args.split())
    lower_bin = os.path.basename(bin_path).lower()
    is_mpv_like = player_type == "mpv" or "mpv" in lower_bin or "iina" in lower_bin or "celluloid" in lower_bin
    is_vlc_like = player_type == "vlc" or "vlc" in lower_bin
    primary = dual_subs.vlc_playback_track(tracks)
    if is_mpv_like:
        cmd.extend(dual_subs.mpv_subtitle_arguments(tracks))
    elif primary:
        sub_path = primary.get("subtitle_path") or ""
        if is_vlc_like:
            cmd.append(f"--sub-file={sub_path}")
        elif "mpc-hc" in lower_bin or "mpc-be" in lower_bin or "potplayer" in lower_bin:
            cmd.extend(["/sub", sub_path])
        else:
            cmd.append(f"--sub-file={sub_path}")
    cmd.append(url)
    return cmd


@bp.route("/api/players/detect", methods=["GET"])
def api_players_detect():
    players = detect_installed_players()
    return jsonify(
        {
            "ok": True,
            "os_platform": db.detect_runtime_os(),
            "players": players,
            "default_paths": db.get_default_player_paths(),
        }
    )


@bp.route("/api/roxxy/player/play", methods=["POST"])
def api_roxxy_player_play():
    """Launch a Roxxy stream in the configured player or return a web fallback."""
    payload = request.get_json(silent=True) or {}
    mode = str(payload.get("mode") or "auto").strip().lower()
    if mode not in {"auto", "vlc", "mpv", "web"}:
        return jsonify({"ok": False, "error": "Invalid player mode."}), 400
    try:
        url = _validate_player_url(payload.get("url"))
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    title = str(payload.get("title") or "Video Feeds").strip()[:180]
    tracks = _validated_subtitles(payload.get("subtitles"))
    selected = _normalize_subtitle_language(payload.get("subtitle_lang"))
    if selected:
        chosen = [t for t in tracks if t["language"] == selected]
        if chosen:
            tracks = chosen

    if mode == "web":
        # The browser plays the stream and proxies validated subtitle URLs so
        # SRT can be converted to WebVTT for <track> without exposing any
        # arbitrary fetch to the browser.
        hls_state = _probe_hls(url)
        return jsonify({
            "ok": True,
            "mode": "web",
            "url": url,
            "is_hls": bool(hls_state),
            "hls_unknown": hls_state is None,
            "title": title,
            "subtitles": [{
                "language": t["language"],
                "label": t["label"],
                "src": f"/api/roxxy/player/subtitle?url={quote(t['url'], safe='')}",
            } for t in tracks],
        })

    settings = db.get_settings()
    if mode in ("vlc", "mpv"):
        settings["media_player"] = mode
    player_type, player_label, bin_path, extra_args = resolve_player_binary(settings)
    if not bin_path:
        return jsonify({
            "ok": False,
            "error": f"{player_label} not found. Set the player path in Settings or use the web player.",
        }), 400

    if bin_path.startswith("android://"):
        sub_url = tracks[0]["url"] if tracks else None
        ok, message = launch_android_intent(url, bin_path, sub_url=sub_url)
        return jsonify({"ok": bool(ok), "mode": mode, "message": message}), (200 if ok else 500)

    cached_tracks = _download_player_subtitles(tracks)
    cmd = _build_player_command(bin_path, player_type, extra_args, url, cached_tracks)
    try:
        launch_player_process(cmd)
    except Exception as exc:
        return jsonify({"ok": False, "error": f"Failed to open {player_label}: {exc}"}), 500
    return jsonify({
        "ok": True,
        "mode": mode,
        "message": f"Playing '{title}' in {player_label}.",
    })


@bp.route("/api/roxxy/player/subtitle", methods=["GET"])
def api_roxxy_player_subtitle():
    """Proxy one validated external subtitle as WebVTT for the inline player."""
    raw_url = (request.args.get("url") or "").strip()
    try:
        url = _validate_player_url(raw_url)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 403
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    path = subtitle_engine._download_provided_subtitle(url, f"player_web_{digest}", _SUBTITLE_MAX_BYTES)
    if not path:
        return jsonify({"ok": False, "error": "Subtitle could not be fetched from the host."}), 400
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError:
        return jsonify({"ok": False, "error": "Subtitle could not be read."}), 400
    ext = os.path.splitext(path)[1].lower()
    stripped = text.lstrip("\ufeff").lstrip()
    if stripped.upper().startswith("WEBVTT"):
        body = text
    elif ext in (".srt", ".vtt") or "-->" in text:
        body = media_payload._srt_text_to_webvtt(text)
    else:
        return jsonify({"ok": False, "error": "Subtitle format is not supported for the web player."}), 415
    return Response(
        body,
        content_type="text/vtt; charset=utf-8",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@bp.route("/api/system/browse-file", methods=["POST"])
def api_system_browse_file():
    """Opens native OS file picker when GUI is available; returns headless flag otherwise."""
    payload = request.get_json(silent=True) or {}
    title = payload.get("title") or "Select Media Player Executable"
    env_info = _get_environment_info()
    if env_info["is_headless"] or env_info["os_platform"] == "android":
        return jsonify({"ok": False, "headless": True, "error": "Native file dialog unavailable in headless/Android mode."})

    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        if env_info["os_platform"] == "windows":
            ftypes = [("Executable Files", "*.exe;*.bat;*.cmd"), ("All Files", "*.*")]
        elif env_info["os_platform"] == "darwin":
            ftypes = [("Applications & Binaries", "*.app;*"), ("All Files", "*.*")]
        else:
            ftypes = [("All Files", "*")]
        selected = filedialog.askopenfilename(title=title, filetypes=ftypes)
        root.destroy()

        if selected:
            if env_info["os_platform"] == "darwin" and selected.endswith(".app") and os.path.isdir(selected):
                macos_bin_dir = os.path.join(selected, "Contents", "MacOS")
                if os.path.isdir(macos_bin_dir):
                    bins = [f for f in os.listdir(macos_bin_dir) if os.path.isfile(os.path.join(macos_bin_dir, f))]
                    if bins:
                        selected = os.path.join(macos_bin_dir, bins[0])
            return jsonify({"ok": True, "path": os.path.normpath(selected)})
        return jsonify({"ok": True, "path": ""})
    except Exception as exc:
        return jsonify({"ok": False, "headless": True, "error": f"Dialog unavailable: {exc}"})


@bp.route("/api/system/browse-folder", methods=["POST"])
def api_system_browse_folder():
    """Opens native OS folder picker for Local Scan Folders."""
    env_info = _get_environment_info()
    if env_info["is_headless"] or env_info["os_platform"] == "android":
        return jsonify({"ok": False, "headless": True, "error": "Native folder dialog unavailable in headless/Android mode."})

    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        selected = filedialog.askdirectory(title="Select Media Folder to Scan")
        root.destroy()
        return jsonify({"ok": True, "path": os.path.normpath(selected) if selected else ""})
    except Exception as exc:
        return jsonify({"ok": False, "headless": True, "error": f"Dialog unavailable: {exc}"})


@bp.route("/api/system/list-fs", methods=["GET"])
def api_system_list_fs():
    """Fallback server-side filesystem browser for headless servers, Docker, or Android Termux."""
    mode = request.args.get("mode", "file")
    req_path = (request.args.get("path") or "").strip()

    if not req_path:
        if os.name == "nt":
            import string
            drives = [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]
            return jsonify({"ok": True, "current_path": "", "parent_path": "", "entries": [{"name": d, "path": d, "is_dir": True} for d in drives]})
        req_path = os.path.expanduser("~")
        if not os.path.isdir(req_path):
            req_path = "/"

    abs_path = os.path.abspath(req_path)
    if not os.path.isdir(abs_path):
        abs_path = os.path.dirname(abs_path) if os.path.exists(abs_path) else "/"

    parent_path = os.path.dirname(abs_path)
    if parent_path == abs_path:
        parent_path = ""

    entries = []
    try:
        for name in sorted(os.listdir(abs_path), key=lambda x: x.lower()):
            if name.startswith("."):
                continue
            full = os.path.join(abs_path, name)
            is_dir = os.path.isdir(full)
            if mode == "dir" and not is_dir:
                continue
            entries.append({"name": name, "path": full, "is_dir": is_dir})
    except PermissionError:
        return jsonify({"ok": False, "error": f"Permission denied: {abs_path}"}), 403

    return jsonify({"ok": True, "current_path": abs_path, "parent_path": parent_path, "entries": entries})


# --- Series pack curation -------------------------------------------------
# A multi-file TorBox parent (site rip) is grouped automatically, but some
# parents are ambiguous. These endpoints let the user pick the numbering mode,
# rename the series, or split it back into individual movies.

def _pack_rows_payload() -> list:
    settings = {row["pack_key"]: row for row in db.pack_settings_list()}
    locks = db.pack_lock_summaries()
    payload = []
    for row in db.pack_audit_rows():
        key = row.get("pack_key") or ""
        kind = str(row.get("torbox_kind") or "").strip().lower()
        item_id = str(row.get("torbox_item_id") or "").strip()
        lock_info = locks.get(db.pack_key(kind, item_id), {}) if kind and item_id else {}
        setting = settings.get(key) or {}
        payload.append({
            "pack_key": key,
            "kind": kind,
            "item_id": item_id,
            "parent_name": row.get("parent_name") or "",
            "series_title": (
                setting.get("series_title")
                or row.get("series_title")
                or ""
            ),
            "video_files": int(row.get("video_files") or 0),
            "decision": row.get("decision") or "skipped",
            "reason": row.get("reason") or "",
            "mode": setting.get("numbering_mode") or "auto",
            "episode_start": int(setting.get("episode_start") or 1),
            "overridden": bool(setting),
            "classification_locked_files": int(lock_info.get("classification_locked_files") or 0),
            "manual_title_files": int(lock_info.get("manual_title_files") or 0),
            "updated_at": row.get("updated_at") or "",
        })
    return payload


@bp.route("/api/packs", methods=["GET"])
def api_packs_list():
    """Detected packs plus the decision reason from the last consolidation."""
    try:
        return jsonify({"ok": True, "items": _pack_rows_payload()})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@bp.route("/api/packs/update", methods=["POST"])
def api_packs_update():
    """Set numbering mode / title for one TorBox parent and re-consolidate."""
    data = request.get_json(silent=True) or {}
    kind = str(data.get("kind") or "").strip().lower()
    item_id = str(data.get("item_id") or "").strip()
    if not kind or not item_id:
        return jsonify({"ok": False, "error": "kind and item_id are required."}), 400
    mode = str(data.get("mode") or "auto").strip().lower()
    if mode not in ("auto", "sequential", "manual", "off"):
        return jsonify({
            "ok": False,
            "error": "mode must be auto, sequential, manual, or off.",
        }), 400
    title = str(data.get("series_title") or "").strip()
    try:
        start = int(data.get("episode_start") or 1)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "episode_start must be a number."}), 400
    if start < 1:
        return jsonify({"ok": False, "error": "episode_start must be at least 1."}), 400
    raw_force = data.get("force", data.get("override_lock", False))
    if not isinstance(raw_force, bool):
        return jsonify({"ok": False, "error": "force must be true or false."}), 400
    force = bool(raw_force)
    pack_key_arg = str(data.get("pack_key") or "").strip()
    base_key = db.pack_key(kind, item_id)
    if pack_key_arg and pack_key_arg != base_key and not pack_key_arg.startswith(base_key + ":"):
        return jsonify({"ok": False, "error": "pack_key does not belong to this TorBox parent."}), 400
    try:
        lock_info = db.pack_lock_summaries().get(base_key) or {}
    except Exception:
        return jsonify({"ok": False, "error": "Pack lock state is unavailable."}), 500
    locked_files = int(lock_info.get("classification_locked_files") or 0)
    manual_title_files = int(lock_info.get("manual_title_files") or 0)
    if manual_title_files:
        return jsonify({
            "ok": False,
            "error": (
                "This pack contains manually edited titles; "
                "resolve those titles in Series Manage before regrouping."
            ),
        }), 409
    if locked_files and not force:
        return jsonify({
            "ok": False,
            "error": (
                f"This pack has {locked_files} classification-locked file(s). "
                "Enable Override lock to unlock and regroup it."
            ),
            "classification_locked_files": locked_files,
        }), 409
    unlocked = 0
    try:
        if force and locked_files:
            unlocked = db.unlock_pack_classification_locks(kind, item_id)
        if pack_key_arg:
            db.pack_settings_set(
                kind, item_id, mode, title, start, pack_key_value=pack_key_arg
            )
        else:
            db.pack_settings_set(kind, item_id, mode, title, start)
        updated = db.consolidate_series_groups()
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    key = pack_key_arg or base_key
    row = next((r for r in _pack_rows_payload() if r["pack_key"] == key), None)
    message = (
        f"Pack updated ({updated} rows)." if updated
        else "Pack updated; no rows to change."
    )
    if unlocked:
        message += f" {unlocked} classification lock(s) overridden."
    return jsonify({
        "ok": True,
        "message": message,
        "item": row,
        "updated_rows": updated,
        "unlocked_files": unlocked,
    })


@bp.route("/api/packs/reset", methods=["POST"])
def api_packs_reset():
    """Drop an override so automatic detection applies again."""
    data = request.get_json(silent=True) or {}
    kind = str(data.get("kind") or "").strip().lower()
    item_id = str(data.get("item_id") or "").strip()
    if not kind or not item_id:
        return jsonify({"ok": False, "error": "kind and item_id are required."}), 400
    pack_key_arg = str(data.get("pack_key") or "").strip()
    base_key = db.pack_key(kind, item_id)
    if pack_key_arg and pack_key_arg != base_key and not pack_key_arg.startswith(base_key + ":"):
        return jsonify({"ok": False, "error": "pack_key does not belong to this TorBox parent."}), 400
    try:
        if pack_key_arg:
            removed = db.pack_settings_delete(kind, item_id, pack_key_value=pack_key_arg)
        else:
            removed = db.pack_settings_delete(kind, item_id)
        updated = db.consolidate_series_groups()
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    return jsonify({
        "ok": True,
        "removed": removed,
        "updated_rows": updated,
        "message": "Pack override removed; automatic detection is used again."
        if removed else "No override for this pack.",
    })


@bp.route("/api/intelligence/promo-ads", methods=["GET"])
def api_intelligence_promo_ads():
    """List detected promo/ad video candidates excluded from the main catalog."""
    items = db.list_promo_ad_candidates()
    total_bytes = sum(int(row.get("file_size") or 0) for row in items)
    return jsonify({"ok": True, "items": items, "total": len(items), "total_bytes": total_bytes})


@bp.route("/api/intelligence/promo-ads/scan", methods=["POST"])
def api_intelligence_promo_ads_scan():
    """Scan existing catalog rows and quarantine bundled promo/ad videos."""
    import job_registry
    from task_state import TASK_MGR, task_label

    if not TASK_MGR.start("promo_ads_scan", "Starting promo/ad scan...", label=task_label("promo_ads_scan")):
        active = TASK_MGR.active_conflict("promo_ads_scan") or TASK_MGR.status()
        return jsonify({
            "ok": False,
            "error": "Background task 'promo_ads_scan' is already running.",
            "active_task": active,
        }), 409

    def worker():
        result = db.scan_existing_media_for_promo_ads()
        items = result.get("candidates") or []
        total_bytes = sum(int(row.get("file_size") or 0) for row in items)
        TASK_MGR.update(message="Promo/ad scan finished.")
        return {
            "ok": True,
            "moved": int(result.get("moved") or 0),
            "items": items,
            "total": len(items),
            "total_bytes": total_bytes,
        }

    try:
        job_registry.spawn("promo_ads_scan", worker, label=task_label("promo_ads_scan"))
    except Exception:
        TASK_MGR.fail("Failed to start promo/ad scan.")
        raise
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/intelligence/promo-ads/delete", methods=["POST"])
def api_intelligence_promo_ads_delete():
    """Delete selected (individual, partial, or all) promo/ad candidate files."""
    from media_actions import delete_promo_ad_candidate_physical

    data = request.get_json(silent=True) or {}
    raw_ids = data.get("candidate_ids") or []
    ids = []
    for raw in raw_ids:
        try:
            ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    if not ids:
        return jsonify({"ok": False, "error": "Select at least one promo/ad item."}), 400

    results = [delete_promo_ad_candidate_physical(cid) for cid in ids]
    deleted = sum(1 for res in results if res.get("ok"))
    failed = len(results) - deleted
    first_error = next(
        (str(res.get("error") or "") for res in results if not res.get("ok") and res.get("error")),
        "",
    )
    items = db.list_promo_ad_candidates()
    total_bytes = sum(int(row.get("file_size") or 0) for row in items)
    return jsonify({
        "ok": failed == 0,
        "deleted": deleted,
        "failed": failed,
        "error": first_error,
        "results": results,
        "items": items,
        "total": len(items),
        "total_bytes": total_bytes,
    })


@bp.route("/api/intelligence/promo-ads/dismiss", methods=["POST"])
def api_intelligence_promo_ads_dismiss():
    """Dismiss a promo/ad recommendation without deleting the source file."""
    data = request.get_json(silent=True) or {}
    try:
        cid = int(data.get("candidate_id"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "candidate_id is required."}), 400
    ok = db.dismiss_promo_ad_candidate(cid)
    return jsonify({"ok": ok, "items": db.list_promo_ad_candidates()})
