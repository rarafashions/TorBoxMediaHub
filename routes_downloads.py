"""Unified download status surface.

Submission routes remain backwards compatible while all clients can consume
one normalized status endpoint.
"""
from flask import Blueprint, jsonify

import download_service

bp = Blueprint("downloads", __name__)


@bp.route("/api/downloads", methods=["GET"])
def api_downloads():
    return jsonify(download_service.status_snapshot())
