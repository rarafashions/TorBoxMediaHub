"""Cross-site write protection for the unauthenticated local server."""

from urllib.parse import urlparse

from flask import jsonify, request

MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def guard_cross_site_writes():
    """Reject browser-initiated writes whose Origin/Referer is not this app.

    The server has no login flow, so a page on any site could otherwise POST to
    127.0.0.1:5050 with the user's browser. Requests without Origin/Referer
    (curl, scripts, the desktop launcher) are left alone on purpose.
    """
    if request.method not in MUTATING_METHODS:
        return None
    site = request.headers.get("Sec-Fetch-Site")
    if site and site not in {"same-origin", "none"}:
        return jsonify({"ok": False, "error": "Cross-site request blocked."}), 403
    source = request.headers.get("Origin") or request.headers.get("Referer") or ""
    if not source:
        return None
    expected = urlparse(request.url_root).netloc.lower()
    if urlparse(source).netloc.lower() != expected:
        return jsonify({"ok": False, "error": "Cross-site request blocked."}), 403
    return None