"""Route handlers for the pages surface."""

from flask import Blueprint, abort, render_template

bp = Blueprint("pages", __name__)

# Every GUI v6 view has its own path so it can be bookmarked, shared, and
# opened in a new browser tab. The client router reads the same table; keep
# both lists in sync (tests/test_gui_v6_contract.py asserts the pair).
VIEW_PATHS = (
    "library",
    "yourvideos",
    "series",
    "discover",
    "news",
    "trakt",
    "feed-video",
    "playlists",
    "downloads",
    "intelligence",
    "stats",
    "settings",
)

# Sub-tabs of the Discovery hub that are addressable as /discover/<tab>.
DISCOVER_TABS = (
    "mainstream",
    "movies",
    "adult",
    "feeds",
    "finder",
    "selected",
    "drunkenslug",
    "indo",
    "manual",
)


def _shell():
    return render_template("home_v6.html", app_version=APP_VERSION)


@bp.route("/")
def index():
    """GUI v6 default; discovery deep links stay on this shell."""
    return _shell()


@bp.route("/gui-v6")
def index_gui_v6():
    """Alias /gui-v6 untuk bookmark; GUI v6 kini juga default di /."""
    return _shell()


@bp.route("/<view>")
def view_shell(view):
    """Serve the SPA shell for a known view path (e.g. /library, /downloads)."""
    if view not in VIEW_PATHS:
        abort(404)
    return _shell()


@bp.route("/discover/<tab>")
def discover_shell(tab):
    """Serve the SPA shell for a deep-linked Discovery tab."""
    if tab not in DISCOVER_TABS:
        abort(404)
    return _shell()


@bp.route("/news/<category>")
def news_shell(category):
    """Serve the SPA shell for /news/general and /news/adult."""
    if category not in ("general", "adult"):
        abort(404)
    return _shell()
