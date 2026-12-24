"""Bounded loopback range relay for one remote embedded-cover extraction."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock, Thread
from urllib.parse import urljoin
import re
import secrets

import requests


def _is_public(url):
    import metadata_engine
    return metadata_engine._poster_url_is_public(url)[0]


@contextmanager
def cover_range_proxy(url, max_total_bytes=64 * 1024 * 1024, max_requests=12):
    """Relay only this URL; validate every redirect and bound the total bytes.

    The signed source URL stays in memory and is never sent to FFmpeg or logs.
    A random local path prevents a generic public proxy from being exposed.
    """
    if not _is_public(url):
        raise ValueError("Cloud cover URL is not public")
    token = secrets.token_urlsafe(24)
    state = {"remaining": max(0, int(max_total_bytes)), "requests": 0}
    lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            if not secrets.compare_digest(self.path, "/" + token):
                self.send_error(404)
                return
            requested = self.headers.get("Range", "")
            if requested and not re.fullmatch(r"bytes=[0-9]{1,19}-[0-9]{0,19}", requested):
                self.send_error(416)
                return
            with lock:
                if state["requests"] >= max_requests or state["remaining"] <= 0:
                    self.send_error(429)
                    return
                state["requests"] += 1
            response = None
            sent_headers = False
            try:
                current = url
                for _ in range(5):
                    if not _is_public(current):
                        raise ValueError("Blocked cloud redirect")
                    response = requests.get(current, headers={"Range": requested} if requested else {},
                                            stream=True, timeout=(5, 12), allow_redirects=False)
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("Location")
                        response.close()
                        response = None
                        if not location:
                            raise ValueError("Missing redirect")
                        current = urljoin(current, location)
                        continue
                    break
                if response is None or response.status_code not in (200, 206):
                    self.send_error(502)
                    return
                self.send_response(response.status_code)
                for name in ("Content-Length", "Content-Range", "Content-Type", "Accept-Ranges"):
                    value = response.headers.get(name)
                    if value and len(value) < 512 and "\r" not in value and "\n" not in value:
                        self.send_header(name, value)
                self.end_headers()
                sent_headers = True
                for chunk in response.iter_content(65536):
                    if not chunk:
                        continue
                    with lock:
                        permitted = min(len(chunk), state["remaining"])
                        state["remaining"] -= permitted
                    if permitted:
                        self.wfile.write(chunk[:permitted])
                    if permitted < len(chunk):
                        break
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:
                if not sent_headers:
                    try:
                        self.send_error(502)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
            finally:
                if response is not None:
                    response.close()
                self.close_connection = True

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/{token}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
