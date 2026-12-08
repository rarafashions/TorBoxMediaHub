"""Route handlers for the webdl surface."""

from flask import Blueprint, jsonify, request
import webdl_resolver as webdl

bp = Blueprint("webdl", __name__)


@bp.route("/api/torbox/webdl/info", methods=["GET"])
def api_torbox_webdl_info():
    """Expose cached hoster coverage and the provider types Roxxy can submit."""
    info = _torbox_webdl_hosters()
    return jsonify(
        {
            "ok": True,
            "hoster_count": len(info["names"]),
            "hosters": info["names"],
            "providers": webdl.supported_providers(),
            "cached_at": int(info["fetched_at"] or 0),
            "warning": info["error"] or "",
            "limits": {
                "submit_per_hour": _WEB_DL_SUBMIT_PER_HOUR,
                "max_download_gb": 100,
            },
        }
    )


@bp.route("/api/torbox/webdl/add", methods=["POST"])
def api_torbox_webdl_add():
    """Submit a public page/hoster link to TorBox WebDL and auto-monitor it."""
    body, status = _webdl_submit(request.get_json(silent=True) or {})
    return jsonify(body), status
