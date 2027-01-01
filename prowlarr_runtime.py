"""Best-effort startup for a locally installed Prowlarr instance."""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, Optional


_DEFAULT_EXE_PATHS = (
    r"C:\ProgramData\Prowlarr\bin\Prowlarr.Console.exe",
    r"C:\ProgramData\Prowlarr\bin\Prowlarr.exe",
    r"C:\Program Files\Prowlarr\bin\Prowlarr.Console.exe",
    r"C:\Program Files\Prowlarr\bin\Prowlarr.exe",
    r"C:\Program Files (x86)\Prowlarr\bin\Prowlarr.Console.exe",
    r"C:\Program Files (x86)\Prowlarr\bin\Prowlarr.exe",
)


def _local_ping_url(base_url: Any) -> Optional[str]:
    """Return a loopback Prowlarr ping URL; never auto-start a remote host."""
    try:
        parsed = urllib.parse.urlsplit(str(base_url or "").strip())
        host = (parsed.hostname or "").lower()
        if parsed.scheme not in ("http", "https") or host not in ("127.0.0.1", "localhost", "::1"):
            return None
        if parsed.username or parsed.password or not parsed.netloc:
            return None
        prefix = parsed.path.rstrip("/")
        return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, f"{prefix}/ping", "", ""))
    except (TypeError, ValueError):
        return None


def _is_ready(ping_url: str, timeout: float = 1.5) -> bool:
    request = urllib.request.Request(ping_url, headers={"User-Agent": "TorBoxMediaHub/2.0"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status == 200
    except (OSError, urllib.error.URLError, ValueError):
        return False


def _find_executable() -> Optional[str]:
    override = os.environ.get("TBH_PROWLARR_EXE", "").strip()
    candidates = (override,) if override else _DEFAULT_EXE_PATHS
    return next((path for path in candidates if path and os.path.isfile(path)), None)


def _can_write_directory(path: str) -> bool:
    """Check effective Windows ACL access, which ``os.access`` can misreport."""
    try:
        with tempfile.NamedTemporaryFile(prefix=".tbh-prowlarr-check-", dir=path):
            pass
        return True
    except OSError:
        return False


def ensure_local_prowlarr_running(
    settings: Dict[str, Any],
    logger: Any,
    *,
    platform: Optional[str] = None,
    popen: Callable[..., Any] = subprocess.Popen,
    sleep: Callable[[float], None] = time.sleep,
    startup_timeout: float = 15.0,
) -> str:
    """Start installed local Prowlarr when configured and not already healthy.

    Returns a short status label for logs. Does not start remote Prowlarr hosts,
    modify Windows service configuration, or run any indexer searches.
    """
    platform = platform or os.name
    if platform != "nt":
        return "unsupported-platform"
    base_url = settings.get("prowlarr_url") or ""
    api_key = settings.get("prowlarr_api_key") or ""
    if not str(base_url).strip() or not str(api_key).strip():
        return "unconfigured"
    ping_url = _local_ping_url(base_url)
    if ping_url is None:
        return "remote-or-invalid-url"
    if _is_ready(ping_url):
        return "already-running"

    # Prefer the installed Windows service when available. Prowlarr's service
    # account owns ProgramData in typical installer setups; TMH must not try to
    # start a second standalone process against the same database.
    try:
        service_query = subprocess.run(
            ["sc.exe", "query", "Prowlarr"], capture_output=True, text=True, timeout=5
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("Could not inspect the Prowlarr Windows service: %s", exc)
        return "service-check-failed"
    if service_query.returncode == 0:
        try:
            start_result = subprocess.run(
                ["sc.exe", "start", "Prowlarr"], capture_output=True, text=True, timeout=10
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.warning("Could not start the Prowlarr Windows service: %s", exc)
            return "service-start-failed"
        deadline = time.monotonic() + max(0.0, startup_timeout)
        while time.monotonic() < deadline:
            if _is_ready(ping_url):
                logger.info("Started the Prowlarr Windows service; configured lookup endpoint is ready.")
                return "service-started"
            sleep(0.5)
        detail = (start_result.stderr or start_result.stdout or "").strip()
        logger.warning("Prowlarr service did not become ready%s", f": {detail[:240]}" if detail else ".")
        return "service-start-failed"

    executable = _find_executable()
    if not executable:
        logger.warning("Prowlarr is configured at a local URL but no local executable was found.")
        return "executable-not-found"

    install_dir = os.path.dirname(os.path.dirname(executable))
    if not _can_write_directory(install_dir):
        logger.warning(
            "Prowlarr is installed but no Windows service is registered and its data directory is not writable by TMH."
        )
        return "service-required"
    creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    startupinfo = None
    if hasattr(subprocess, "STARTUPINFO"):
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = 0
    try:
        process = popen(
            [executable, "/nobrowser", f"/data={install_dir}"],
            cwd=os.path.dirname(executable),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=creationflags,
            startupinfo=startupinfo,
        )
    except OSError as exc:
        logger.warning("Could not start local Prowlarr: %s", exc)
        return "start-failed"

    deadline = time.monotonic() + max(0.0, startup_timeout)
    while time.monotonic() < deadline:
        if _is_ready(ping_url):
            logger.info("Started local Prowlarr; configured lookup endpoint is ready.")
            return "started"
        if process.poll() is not None:
            break
        sleep(0.5)
    if process.poll() is None:
        process.terminate()
    logger.warning("Local Prowlarr did not become ready; stopped the process started by TMH.")
    return "start-timeout"
