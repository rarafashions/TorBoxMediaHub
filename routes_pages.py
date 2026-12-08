"""Route handlers for the pages surface."""

from flask import Blueprint, redirect, render_template, request, url_for

bp = Blueprint("pages", __name__)


@bp.route("/")
def index():
    """Wajah utama: GUI v6. Deep link lama /?discover=1 tetap diarahkan ke UI lama."""
    if request.args.get("discover"):
        return redirect(url_for("pages.index", **request.args))
    return render_template("home_v6.html", app_version=APP_VERSION)


@bp.route("/v2")
@bp.route("/gui-preview")
@bp.route("/gui-preview-2")
@bp.route("/gui-v5")
def retired_ui_alias():
    """Retired UI surfaces redirect to stable GUI v6."""
    return redirect(url_for("pages.index"), code=301)


@bp.route("/gui-v6")
def index_gui_v6():
    """Alias /gui-v6 untuk bookmark; GUI v6 kini juga default di /."""
    return render_template("home_v6.html", app_version=APP_VERSION)


@bp.route("/legacy")
def index_legacy():
    """UI lama: Discovery Hub, kurasi massal, dan antrean Needs Review."""
    return render_template("index.html", app_version=APP_VERSION)
