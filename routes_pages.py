"""Route handlers for the pages surface."""

from flask import Blueprint, render_template

bp = Blueprint("pages", __name__)


@bp.route("/")
def index():
    """GUI v6 default; discovery deep links stay on this shell."""
    return render_template("home_v6.html", app_version=APP_VERSION)


@bp.route("/gui-v6")
def index_gui_v6():
    """Alias /gui-v6 untuk bookmark; GUI v6 kini juga default di /."""
    return render_template("home_v6.html", app_version=APP_VERSION)