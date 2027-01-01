"""Unified download surface and the shared submit dispatcher.

Submission used to be six endpoints with six payloads; clients picked the
endpoint and also picked the Library category. ``POST /api/download/submit``
now resolves both server-side from ``source_key`` + ``kind`` and delegates to
the very same core functions the old endpoints still expose as shims. Nothing
was removed: a request against an old URL behaves exactly as before.
"""
from flask import Blueprint, jsonify, request

import discovery_sources
import download_service
import download_sources_service

bp = Blueprint("downloads", __name__)

# ``kind`` -> core submit function. The functions are imported lazily so this
# module does not create an import cycle with the route modules.
SUBMIT_KINDS = ("torrent", "usenet", "webdl", "webdl_link", "webdl_hoster", "local")


@bp.route("/api/downloads", methods=["GET"])
def api_downloads():
    return jsonify(download_service.status_snapshot())


def _resolve_kind(payload):
    """Pick a submit kind from the request, defaulting like the client.

    An explicit ``kind`` wins. Without one, a ``source_key`` whose table allows
    WebDL and that carries only a page URL is submitted as WebDL; everything
    else stays a torrent, matching the old default.
    """
    kind = str(payload.get("kind") or "").strip().lower()
    if kind in SUBMIT_KINDS:
        return kind, ""
    if kind == "nzb":
        return "usenet", ""
    if kind and kind != "magnet":
        return "", f"Unknown download kind '{kind}'."
    if kind == "magnet":
        return "torrent", ""

    source = discovery_sources.resolve(payload.get("source_key"))
    if source:
        caps = source.get("capabilities") or {}
        has_page = bool(str(payload.get("url") or "").strip())
        if has_page and caps.get("webdl"):
            return "webdl", ""
        if source.get("category") == "indo" and has_page:
            return "webdl_link", ""
    return "torrent", ""


def dispatch_submit(payload):
    """Route one canonical request to the core submit function."""
    data = discovery_sources.prepare(payload)
    kind, error = _resolve_kind(data)
    if error:
        return {"ok": False, "error": error}, 400

    if kind in {"torrent", "usenet"}:
        import routes_discovery

        data.setdefault("kind", "usenet" if kind == "usenet" else "torrent")
        return routes_discovery._add_cached_payload(data)

    if kind == "webdl":
        import routes_adult

        return routes_adult._adult_webdl_payload(data)

    if kind == "webdl_link":
        import routes_adult

        return routes_adult._link_webdl_payload(data)

    if kind == "webdl_hoster":
        import webdl_service

        return webdl_service._webdl_submit(data)

    # local
    from roxxy_download_engine import _local_start_payload

    return _local_start_payload(data)


@bp.route("/api/download/submit", methods=["POST"])
def api_download_submit():
    """One submission endpoint for every Discovery source.

    The body is the union of the old payloads plus ``source_key`` (and
    optionally ``kind``). The category, gate, and metadata defaults come from
    ``discovery_sources``, so a client no longer has to know them.
    """
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "Download payload must be an object."}), 400
    return dispatch_submit(payload)


@bp.route("/api/download/cache-check", methods=["POST"])
def api_download_cache_check():
    """Explicit JAV Local magnet cache check; never a GET side effect."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "Cache-check payload must be an object."}), 400
    try:
        result = download_sources_service.check_local_magnet_cache(
            payload.get("category"),
            payload.get("code"),
            payload.get("items"),
        )
    except download_sources_service.DownloadSourceError as exc:
        return jsonify({"ok": False, "error": str(exc)}), int(exc.status or 400)
    except Exception:
        return jsonify({"ok": False, "error": "Cache check is unavailable."}), 500
    return jsonify(result)
