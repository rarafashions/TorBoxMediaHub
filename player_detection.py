"""Detection and launch helpers for external media players."""

import os
import shutil
import subprocess
from typing import Any, Dict, List, Optional, Tuple

import database_manager as db
import platform_support as platform_env


def detect_installed_players() -> List[Dict[str, str]]:
    """Scans the current OS for installed media players (VLC, MPV, PotPlayer, MPC-HC, IINA, etc.)."""
    os_name = db.detect_runtime_os()
    found: List[Dict[str, str]] = []
    seen_paths = set()

    def _add(player_type: str, label: str, path: str) -> None:
        if not path:
            return
        norm = path if path.startswith("android://") else os.path.normpath(path)
        if norm.lower() in seen_paths:
            return
        if path.startswith("android://") or os.path.isfile(norm):
            seen_paths.add(norm.lower())
            found.append({"type": player_type, "label": label, "path": norm})

    if os_name == "android":
        _add("vlc", "VLC for Android (Intent)", "android://org.videolan.vlc")
        _add("mpv", "mpv-android (Intent)", "android://is.xyz.mpv")
        _add("custom", "Android System Chooser (Any Player)", "android://auto")
        return found

    if os_name == "windows":
        prog_dirs = [
            os.environ.get("ProgramFiles", r"C:\Program Files"),
            os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs"),
            os.path.join(os.environ.get("USERPROFILE", ""), "scoop", "apps"),
        ]
        candidates = [
            ("vlc", "VLC Media Player", [os.path.join("VideoLAN", "VLC", "vlc.exe"), os.path.join("vlc", "current", "vlc.exe")]),
            ("mpv", "MPV Media Player", [os.path.join("mpv", "mpv.exe"), os.path.join("mpv.net", "mpvnet.exe"), os.path.join("mpv", "current", "mpv.exe")]),
            ("custom", "PotPlayer (64-bit)", [os.path.join("DAUM", "PotPlayer", "PotPlayerMini64.exe"), os.path.join("PotPlayer", "PotPlayerMini64.exe")]),
            ("custom", "MPC-HC (64-bit)", [os.path.join("MPC-HC", "mpc-hc64.exe"), os.path.join("K-Lite Codec Pack", "MPC-HC64", "mpc-hc64.exe")]),
            ("custom", "MPC-BE (64-bit)", [os.path.join("MPC-BE x64", "mpc-be64.exe")]),
            ("custom", "KMPlayer", [os.path.join("KMPlayer 64X", "KMPlayer64.exe"), os.path.join("KMPlayer", "KMPlayer.exe")]),
        ]
        for base in prog_dirs:
            if not base or not os.path.isdir(base):
                continue
            for ptype, label, rels in candidates:
                for rel in rels:
                    _add(ptype, label, os.path.join(base, rel))

        for bin_name, ptype, label in [
            ("vlc.exe", "vlc", "VLC (System PATH)"),
            ("mpv.exe", "mpv", "MPV (System PATH)"),
            ("mpvnet.exe", "custom", "mpv.net (System PATH)"),
            ("PotPlayerMini64.exe", "custom", "PotPlayer (System PATH)"),
            ("mpc-hc64.exe", "custom", "MPC-HC (System PATH)"),
        ]:
            w = shutil.which(bin_name)
            if w:
                _add(ptype, label, w)

    elif os_name == "darwin":
        mac_candidates = [
            ("vlc", "VLC Media Player", "/Applications/VLC.app/Contents/MacOS/VLC"),
            ("vlc", "VLC (User Apps)", os.path.expanduser("~/Applications/VLC.app/Contents/MacOS/VLC")),
            ("mpv", "MPV (Homebrew Apple Silicon)", "/opt/homebrew/bin/mpv"),
            ("mpv", "MPV (Homebrew Intel)", "/usr/local/bin/mpv"),
            ("mpv", "MPV App Bundle", "/Applications/mpv.app/Contents/MacOS/mpv"),
            ("custom", "IINA Media Player", "/Applications/IINA.app/Contents/MacOS/iina-cli"),
            ("custom", "IINA App", "/Applications/IINA.app/Contents/MacOS/IINA"),
            ("custom", "Elmedia Player", "/Applications/Elmedia Player.app/Contents/MacOS/Elmedia Player"),
        ]
        for ptype, label, p in mac_candidates:
            _add(ptype, label, p)
        for bin_name, ptype, label in [("vlc", "vlc", "VLC (PATH)"), ("mpv", "mpv", "MPV (PATH)"), ("iina", "custom", "IINA (PATH)")]:
            w = shutil.which(bin_name)
            if w:
                _add(ptype, label, w)

    else:
        linux_candidates = [
            ("vlc", "VLC Media Player", "/usr/bin/vlc"),
            ("vlc", "VLC (/usr/local)", "/usr/local/bin/vlc"),
            ("vlc", "VLC (Snap)", "/snap/bin/vlc"),
            ("vlc", "VLC (Flatpak)", "/var/lib/flatpak/exports/bin/org.videolan.VLC"),
            ("mpv", "MPV Media Player", "/usr/bin/mpv"),
            ("mpv", "MPV (/usr/local)", "/usr/local/bin/mpv"),
            ("mpv", "MPV (Flatpak)", "/var/lib/flatpak/exports/bin/io.mpv.Mpv"),
            ("custom", "Celluloid (GNOME MPV)", "/usr/bin/celluloid"),
            ("custom", "SMPlayer", "/usr/bin/smplayer"),
            ("custom", "Haruna Media Player", "/usr/bin/haruna"),
        ]
        for ptype, label, p in linux_candidates:
            _add(ptype, label, p)
        for bin_name, ptype, label in [
            ("vlc", "vlc", "VLC (PATH)"),
            ("mpv", "mpv", "MPV (PATH)"),
            ("celluloid", "custom", "Celluloid (PATH)"),
            ("smplayer", "custom", "SMPlayer (PATH)"),
        ]:
            w = shutil.which(bin_name)
            if w:
                _add(ptype, label, w)

    # Generic resolver catches PATH, Homebrew, Scoop, Snap and Flatpak locations.
    for ptype in ("mpv", "vlc"):
        resolved = platform_env.resolve_executable(ptype)
        if resolved:
            _add(ptype, f"{ptype.upper()} (Auto-detected)", resolved)

    return found


def resolve_player_binary(settings: Dict[str, str]) -> Tuple[str, str, Optional[str], str]:
    """Returns (player_type, display_name, executable_path_or_intent, extra_args)."""
    player_type = (settings.get("media_player") or "vlc").strip().lower()
    if player_type not in ("vlc", "mpv", "custom"):
        player_type = "vlc"

    defaults = db.get_default_player_paths()
    extra_args = (settings.get("custom_player_args") or "").strip() if player_type == "custom" else ""

    if player_type == "mpv":
        raw_path = (settings.get("mpv_path") or defaults.get("mpv") or "").strip()
        display_name = "MPV"
    elif player_type == "custom":
        raw_path = (settings.get("custom_player_path") or "").strip()
        base_exe = os.path.splitext(os.path.basename(raw_path))[0] if raw_path else ""
        display_name = base_exe or "Custom Player"
    else:
        raw_path = (settings.get("vlc_path") or defaults.get("vlc") or "").strip()
        display_name = "VLC"

    if raw_path.startswith("android://"):
        return player_type, display_name, raw_path, extra_args

    if raw_path and os.path.isfile(raw_path):
        return player_type, display_name, raw_path, extra_args

    which_bin = platform_env.resolve_executable(
        player_type if player_type in ("vlc", "mpv") else raw_path,
        configured_path=raw_path,
    ) if raw_path or player_type in ("vlc", "mpv") else None
    if which_bin:
        return player_type, display_name, which_bin, extra_args

    return player_type, display_name, None, extra_args


def launch_player_process(cmd: List[str]) -> None:
    kwargs: Dict[str, Any] = {"close_fds": True}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    subprocess.Popen(cmd, **kwargs)


def launch_android_intent(target_uri: str, intent_uri: str, sub_url: Optional[str] = None) -> Tuple[bool, str]:
    pkg = intent_uri.replace("android://", "").strip()
    cmd = ["am", "start", "-a", "android.intent.action.VIEW", "-d", target_uri, "-t", "video/*"]
    if pkg and pkg != "auto":
        cmd.extend(["-p", pkg])
    if sub_url:
        cmd.extend(["--es", "subtitles_location", sub_url])
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
        if proc.returncode == 0:
            return True, f"Sent media intent to Android ({pkg or 'system chooser'})."
        return False, f"Android intent failed: {proc.stderr.strip() or proc.stdout.strip()}"
    except Exception as exc:
        return False, f"Android intent error: {exc}"