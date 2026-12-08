"""Runtime environment description for the bootstrap and settings APIs."""

import os
import platform
import socket
from typing import Any, Dict

import database_manager as db
import platform_support as platform_env


def get_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def get_environment_info() -> Dict[str, Any]:
    os_name = db.detect_runtime_os()
    is_docker = os.path.exists("/.dockerenv") or os.environ.get("TBH_CONTAINER") == "1"
    has_display = (
        os_name == "windows"
        or os_name == "darwin"
        or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    )
    host_bind = os.environ.get("TBH_HOST", "127.0.0.1")
    port_bind = int(os.environ.get("TBH_PORT", "5050"))
    lan_ip = get_lan_ip()
    return {
        "os_platform": os_name,
        "arch": platform.machine(),
        "python_version": platform.python_version(),
        "is_docker": is_docker,
        "is_headless": not has_display and os_name != "android",
        "data_dir": db.DATA_DIR,
        "host": host_bind,
        "port": port_bind,
        "lan_url": f"http://{lan_ip}:{port_bind}",
        "ffprobe_available": bool(platform_env.resolve_executable("ffprobe")),
        "ffmpeg_available": bool(platform_env.resolve_executable("ffmpeg")),
        "mpv_available": bool(platform_env.resolve_executable("mpv")),
    }