"""Route handlers for the adult surface."""

from flask import Blueprint, jsonify, request
from torbox_monitor import TORBOX_MONITOR
from typing import Any, Dict, List
import threading
import time
import adult_availability
import adult_catalog
import adult_discovery as adult_disc
import adult_feeds
import adult_indo_finder as adult_indo
import adult_local_sources
import adult_ds_catalog
import adult_nzb_discovery as adult_nzb
import adult_registry
import adult_selected
import adult_selected_catalog
import adult_site_search
import adult_streams
import adult_torrent_discovery as adult_torrent
from download_service import standardize_source
import database_manager as db
import discovery_catalog as catalog
import discovery_sources as sources
import indo_media
import indo_play
import indo_sites
import link_resolver
import roxxy_download_engine as local_engine
import smart_engine
import torbox_api
import webdl_service

bp = Blueprint("adult", __name__)

# Manual availability search is expensive (public indexers + TorBox cache
# check), so cap it per client.  A local single-user app rarely reaches this;
# the limit mainly stops a script or an accidental click loop.
MANUAL_RATE_LIMIT = 12
MANUAL_RATE_WINDOW = 60.0
_manual_rate: Dict[str, List[float]] = {}
_manual_rate_lock = threading.Lock()

# A page probe spawns yt-dlp and fetches a provider page.  It is much more
# expensive than reading the catalog, so it gets its own smaller quota.
LOCAL_SOURCE_RATE_LIMIT = 10
LOCAL_SOURCE_RATE_WINDOW = 60.0
_local_source_rate: Dict[str, List[float]] = {}
_local_source_rate_lock = threading.Lock()

# The DrunkenSlug detail check may fetch one NZB and call TorBox, and the panel
# polls it while a download runs, so it keeps a separate, roomier quota.
DS_SOURCE_RATE_LIMIT = 20
DS_SOURCE_RATE_WINDOW = 60.0
_ds_source_rate: Dict[str, List[float]] = {}
_ds_source_rate_lock = threading.Lock()


def _reset_manual_rate_limit() -> None:
    with _manual_rate_lock:
        _manual_rate.clear()


def _manual_rate_allowed(client_id: str) -> bool:
    now = time.monotonic()
    with _manual_rate_lock:
        hits = [
            stamp
            for stamp in _manual_rate.get(client_id, [])
            if now - stamp < MANUAL_RATE_WINDOW
        ]
        if len(hits) >= MANUAL_RATE_LIMIT:
            _manual_rate[client_id] = hits
            return False
        hits.append(now)
        _manual_rate[client_id] = hits
        if len(_manual_rate) > 128:
            stale = [
                key
                for key, stamps in _manual_rate.items()
                if not stamps or now - stamps[-1] >= MANUAL_RATE_WINDOW
            ]
            for key in stale:
                _manual_rate.pop(key, None)
        return True


def _reset_local_source_rate_limit() -> None:
    with _local_source_rate_lock:
        _local_source_rate.clear()


def _local_source_rate_allowed(client_id: str) -> bool:
    now = time.monotonic()
    with _local_source_rate_lock:
        hits = [
            stamp
            for stamp in _local_source_rate.get(client_id, [])
            if now - stamp < LOCAL_SOURCE_RATE_WINDOW
        ]
        if len(hits) >= LOCAL_SOURCE_RATE_LIMIT:
            _local_source_rate[client_id] = hits
            return False
        hits.append(now)
        _local_source_rate[client_id] = hits
        if len(_local_source_rate) > 128:
            stale = [
                key
                for key, stamps in _local_source_rate.items()
                if not stamps or now - stamps[-1] >= LOCAL_SOURCE_RATE_WINDOW
            ]
            for key in stale:
                _local_source_rate.pop(key, None)
        return True


def _reset_ds_source_rate_limit() -> None:
    with _ds_source_rate_lock:
        _ds_source_rate.clear()


def _ds_source_rate_allowed(client_id: str) -> bool:
    now = time.monotonic()
    with _ds_source_rate_lock:
        hits = [
            stamp
            for stamp in _ds_source_rate.get(client_id, [])
            if now - stamp < DS_SOURCE_RATE_WINDOW
        ]
        if len(hits) >= DS_SOURCE_RATE_LIMIT:
            _ds_source_rate[client_id] = hits
            return False
        hits.append(now)
        _ds_source_rate[client_id] = hits
        if len(_ds_source_rate) > 128:
            stale = [
                key
                for key, stamps in _ds_source_rate.items()
                if not stamps or now - stamps[-1] >= DS_SOURCE_RATE_WINDOW
            ]
            for key in stale:
                _ds_source_rate.pop(key, None)
        return True


@bp.route("/api/adult/providers", methods=["GET"])
def api_adult_providers():
    return jsonify(adult_disc.providers_payload())


# Every adult Discovery endpoint builds its rows through `discovery_catalog`, so
# the card gets the same `id`, `poster`, `library_state`, and `capabilities` on
# all four adult tabs. Legacy keys are preserved for older clients.
_CATALOG_KEYS = frozenset({
    "ok", "items", "page", "has_more", "providers", "warnings",
    "notices", "auto_add", "cache",
})


def _provider_key(item: Dict[str, Any]) -> str:
    return str(item.get("provider") or item.get("site") or "adult").strip() or "adult"


def _catalog_response(payload: Dict[str, Any], *, source_key: Any) -> Any:
    items = payload.get("items") if isinstance(payload.get("items"), list) else []
    items = catalog.normalize_items(items, source_key=source_key)
    legacy = {key: value for key, value in payload.items() if key not in _CATALOG_KEYS}
    return jsonify(catalog.response(
        items,
        ok=bool(payload.get("ok", True)),
        page=payload.get("page") or 1,
        has_more=bool(payload.get("has_more")),
        providers=list(payload.get("providers") or []),
        warnings=list(payload.get("warnings") or []),
        notices=list(payload.get("notices") or []),
        auto_add=payload.get("auto_add"),
        cache=payload.get("cache"),
        **legacy,
    ))


@bp.route("/api/adult/providers/<provider>/toggle", methods=["POST"])
def api_adult_provider_toggle(provider):
    """Switch one automated provider on/off without touching its catalogue."""
    payload = request.get_json(silent=True) or {}
    enabled = payload.get("enabled")
    if not isinstance(enabled, bool):
        return jsonify({"ok": False, "error": "The enabled value must be a boolean."}), 400
    try:
        row = adult_disc.set_provider_enabled(provider, enabled)
    except adult_disc.AdultDiscoveryError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    return jsonify({"ok": True, "provider": row})


@bp.route("/api/adult/selected", methods=["GET"])
def api_adult_selected():
    """Keyword cards for the Selected Adults Media Discovery tab.

    The card list itself is static (59 predefined keywords). Cached DrunkenSlug
    counts are attached from SQLite, so the grid can show how many releases are
    already local without an upstream call.
    """
    payload = adult_selected.payload()
    try:
        facts = adult_selected_catalog.summary_by_card()
    except Exception:
        facts = {}
    for row in payload.get("items", []):
        row.update(facts.get(str(row.get("id") or ""), {
            "catalog_count": 0,
            "catalog_cover": "",
            "catalog_synced_at": "",
            "catalog_created_at": "",
        }))
    try:
        payload["catalog"] = adult_selected_catalog.overview()
    except Exception:
        payload["catalog"] = {}
    return jsonify(payload)


@bp.route("/api/adult/selected/catalog", methods=["GET"])
def api_adult_selected_catalog():
    """Serve one Selected Adults Media keyword card from SQLite.

    The release rows are cached per keyword card; ``sync=1`` fills an empty or
    stale card (one API call, 100 releases) and ``refresh=1`` forces a two-page
    refresh. The browser sends a card id, never a free-form keyword or a site.
    """
    payload = adult_selected_catalog.card_payload(
        card_id=request.args.get("card") or request.args.get("card_id") or "",
        query=request.args.get("q") or "",
        page=request.args.get("page") or 1,
        per_page=request.args.get("per_page") or 40,
        order=request.args.get("order") or "newest",
        sync=(request.args.get("sync") or "").strip().lower() in {
            "1", "true", "yes", "on",
        },
        refresh=(request.args.get("refresh") or "").strip().lower() in {
            "1", "true", "yes", "on",
        },
    )
    if payload.get("items"):
        payload["items"] = annotate_adult_library(payload["items"])
    return _catalog_response(payload, source_key=_provider_key)


@bp.route("/api/adult/registry", methods=["GET"])
def api_adult_registry():
    """The adults metadata registry; independent of any upstream call."""
    content = (request.args.get("content") or "").strip()
    if content and content not in adult_registry.CONTENT_LABELS:
        return jsonify({"ok": False, "error": "Unknown content type."}), 400
    kind = (request.args.get("kind") or "").strip()
    if kind and kind not in adult_registry.KIND_LABELS:
        return jsonify({"ok": False, "error": "Unknown site type."}), 400
    payload = adult_registry.payload(
        query=request.args.get("q") or "",
        content=content,
        kind=kind,
    )
    # Attach the cached DrunkenSlug catalogue facts so a registry card can show
    # how many releases are already local (never an upstream call).
    try:
        catalog = adult_ds_catalog.summary_by_site()
    except Exception:
        catalog = {}
    for row in payload.get("items", []):
        facts = catalog.get(str(row.get("id") or ""))
        if facts:
            row.update(facts)
    try:
        payload["catalog"] = adult_ds_catalog.overview()
    except Exception:
        payload["catalog"] = {}
    return jsonify(payload)


@bp.route("/api/discovery/drunkenslug/status", methods=["GET"])
def api_discovery_drunkenslug_status():
    """Key state + public caps for the DrunkenSlug Discovery tab.

    The response never contains the key, so the tab can show whether it is
    stored, the caps server/version, XXX support, and the 100-result limit.
    """
    return jsonify(adult_nzb.drunkenslug_status())


@bp.route("/api/discovery/drunkenslug/browse", methods=["GET"])
def api_discovery_drunkenslug_browse():
    """Browse DrunkenSlug for one or more registry sites or a free keyword.

    A registry site's keyword comes from the server (``ds_query``, then its
    verified ThePornDB name); the browser only names the sites, and a typed
    ``q`` narrows that site scope. Several sites send one keyword each and are
    merged server-side. The response never includes the API key or the
    key-bearing download URL, and no site domain is ever contacted.
    """
    _refresh = (request.args.get("refresh") or "").strip().lower() in {
        "1", "true", "yes", "on",
    }
    _older = (request.args.get("older") or "").strip().lower() in {
        "1", "true", "yes", "on",
    }
    payload = adult_nzb.browse_drunkenslug(
        site_id=request.args.get("site") or "",
        sites=request.args.get("sites") or None,
        query=request.args.get("q") or "",
        page=request.args.get("page") or 1,
        per_page=request.args.get("per_page") or adult_nzb._DS_PER_PAGE,
        order=request.args.get("order") or "newest",
        refresh=_refresh,
        older=_older,
        anchor=request.args.get("anchor") or "",
    )
    if payload.get("items"):
        payload["items"] = annotate_adult_library(payload["items"])
    return _catalog_response(payload, source_key=_provider_key)


@bp.route("/api/discovery/drunkenslug/catalog", methods=["GET"])
def api_discovery_drunkenslug_catalog():
    """Serve one registry site's cached DrunkenSlug catalogue.

    The Adults Media Finder no longer calls DrunkenSlug on every page view: the
    release rows live in SQLite and the card cover is derived from the public
    ``/covers/sample/<guid>_thumb.jpg`` path. ``sync=1`` fills an empty or stale
    catalogue (one API call, 100 releases); ``refresh=1`` forces a two-page
    refresh. No key or key-bearing download URL is returned.
    """
    payload = adult_ds_catalog.catalog_payload(
        site_id=request.args.get("site") or request.args.get("site_id") or "",
        query=request.args.get("q") or "",
        page=request.args.get("page") or 1,
        per_page=request.args.get("per_page") or 40,
        order=request.args.get("order") or "newest",
        sync=(request.args.get("sync") or "").strip().lower() in {
            "1", "true", "yes", "on",
        },
        refresh=(request.args.get("refresh") or "").strip().lower() in {
            "1", "true", "yes", "on",
        },
    )
    if payload.get("items"):
        payload["items"] = annotate_adult_library(payload["items"])
    return _catalog_response(payload, source_key=_provider_key)


_DS_PUBLIC_FIELDS = (
    "id",
    "title",
    "nzb_item_id",
    "file_size",
    "size_bytes",
    "published",
    "date",
    "category",
    "grabs",
    "release_url",
    "cover_url",
    "poster_url",
    "poster",
    "fallback_cover_url",
    "poster_missing",
    "upload_sibling_count",
    "upload_siblings",
    "site",
    "site_id",
    "provider",
    "content",
    "kind",
    "source_kind",
)


def _ds_public_item(item: Dict[str, Any]) -> Dict[str, Any]:
    """Fields the DS detail panel needs; the key-bearing NZB URL never leaves."""
    return {
        field: item.get(field)
        for field in _DS_PUBLIC_FIELDS
        if item.get(field) not in (None, "")
    }


@bp.route("/api/adult/drunkenslug/sources", methods=["GET"])
def api_adult_drunkenslug_sources():
    """Sources for one DrunkenSlug card: the NZB itself plus cached TorBox.

    Fase 5 limits the Adults Media Finder to two sources: the DrunkenSlug NZB
    row and TorBox's Usenet cache state for the same file. Torrent rows are not
    rendered here. The browser sends only the opaque release id; the NZB is
    fetched server-side with the stored key, and only a playable TorBox URL (no
    credentials) can leave the server.
    """
    item = adult_nzb.drunkenslug_item(request.args.get("guid") or "")
    if not item:
        return (
            jsonify(
                {
                    "ok": False,
                    "error": "Unknown DrunkenSlug release. Reopen the search results.",
                }
            ),
            404,
        )
    # The Browse rows know their scope, so the detail sheet can borrow the
    # cached thumbnail of a re-upload when this release's own sample is 404.
    try:
        import adult_ds_browse

        item = adult_ds_browse.detail_cover_plan(item) or item
    except Exception:
        pass
    # Each check may fetch the NZB once and call TorBox, so it has its own
    # quota; the panel polls well under it.
    if not _ds_source_rate_allowed(request.remote_addr or "local"):
        return (
            jsonify(
                {
                    "ok": False,
                    "error": "Too many source checks. Try again shortly.",
                }
            ),
            429,
        )
    api_key = str(db.get_settings().get("torbox_api_key") or "").strip()
    cache = (
        adult_nzb.drunkenslug_cache_state(item, api_key)
        if api_key
        else {
            "ok": False,
            "checked": False,
            "cached": False,
            "hash": "",
            "reason": "missing_api_key",
        }
    )
    snapshot = TORBOX_MONITOR.status(consume_imported=False)
    entries = _adult_download_entries(
        (snapshot.get("active") or [])
        + (snapshot.get("syncing") or [])
        + (snapshot.get("newly_imported") or []),
        item.get("title") or "",
    )
    download = next(
        (entry for entry in entries if str(entry.get("kind") or "") == "usenet"),
        None,
    )
    if not download and cache.get("usenet_id"):
        # A release already in the TorBox Usenet list (matched by title) is
        # shown even when this process has no monitor entry for it.
        download = {
            "item_id": cache["usenet_id"],
            "kind": "usenet",
            "title": item.get("title") or "",
            "progress": None,
            "download_state": cache.get("download_state") or "",
            "finished": str(cache.get("download_state") or "").lower() == "completed",
            "category": "english_adult",
            "library_stage": "",
            "library_message": "",
            "matched": "title",
        }
    play_url = ""
    if download and api_key and str(download.get("item_id") or ""):
        play_url = torbox_api.usenet_stream_url(
            api_key, str(download.get("item_id") or "")
        )
    return jsonify(
        {
            "ok": True,
            "configured": bool(api_key),
            "item": _ds_public_item(item),
            "cache": cache,
            "download": download or None,
            "play_url": play_url,
            "auto_add": adult_ds_catalog.auto_add_state(),
            "sources": [
                {
                    "id": "drunkenslug",
                    "label": "DrunkenSlug NZB",
                    "kind": "usenet",
                    "nzb_item_id": item.get("nzb_item_id") or "",
                    "release_url": item.get("release_url") or "",
                },
                {
                    "id": "torbox_cached",
                    "label": "Cached TorBox",
                    "available": bool(cache.get("cached")),
                    "play_ready": bool(play_url),
                },
            ],
            "note": (
                "Finder sources are DrunkenSlug NZB and cached TorBox only. "
                "Uncached torrents are not shown here."
            ),
        }
    )


@bp.route("/api/adult/drunkenslug/cover/retry", methods=["POST"])
def api_adult_drunkenslug_cover_retry():
    """Try one DrunkenSlug release cover again after a cached 404.

    The detail sheet shows this only while its missing-thumbnail note is up.
    The browser sends the opaque release id, never a URL; the server rebuilds
    the public sample path, clears the negative entry, fetches once, and
    returns the refreshed detail plan when the release is saved.
    """
    payload = request.get_json(silent=True) or {}
    guid = str(payload.get("guid") or request.args.get("guid") or "").strip()
    if not guid:
        return (
            jsonify({"ok": False, "error": "A DrunkenSlug release id is required."}),
            400,
        )
    if not _ds_source_rate_allowed(request.remote_addr or "local"):
        return (
            jsonify({"ok": False, "error": "Too many cover retries. Try again shortly."}),
            429,
        )
    import adult_ds_browse

    result = adult_ds_browse.retry_cover(guid)
    if not result.get("ok"):
        return jsonify(result), 404
    item = result.get("item")
    if isinstance(item, dict):
        result["item"] = _ds_public_item(item)
    return jsonify(result)


@bp.route("/api/adult/drunkenslug/cover/retry-all", methods=["POST"])
def api_adult_drunkenslug_cover_retry_all():
    """Start retrying saved covers that are not in the proxy cache yet.

    Without a ``limit`` every saved cover is queued. With ``limit`` (JSON body
    or query string, additive) only that many covers are queued, highest
    priority first. One paced sweep runs at a time server-side; the Settings
    panel polls ``GET /api/discovery/cover/health`` for its count-only
    progress instead of retrying each cover from the browser.
    """
    if not _ds_source_rate_allowed(request.remote_addr or "local"):
        return (
            jsonify({"ok": False, "error": "Too many cover retries. Try again shortly."}),
            429,
        )
    import adult_ds_browse

    payload = request.get_json(silent=True) or {}
    raw_limit = payload.get("limit", request.args.get("limit"))
    limit = None
    if raw_limit not in (None, ""):
        try:
            limit = int(raw_limit)
        except (TypeError, ValueError):
            limit = 0
        if limit < 1:
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": "Batch limit must be a positive whole number.",
                    }
                ),
                400,
            )
    result = (
        adult_ds_browse.start_cover_sweep()
        if limit is None
        else adult_ds_browse.start_cover_sweep(limit=limit)
    )
    if not result.get("ok"):
        return jsonify(result), 409
    return jsonify(result)


@bp.route("/api/adult/drunkenslug/cover/retry-all/stop", methods=["POST"])
def api_adult_drunkenslug_cover_retry_all_stop():
    """Ask the running manual cover sweep to stop cooperatively.

    Not rate limited: a user must always be able to stop a long sweep. The
    worker finishes the in-flight request, then ends before the next cover.
    """
    import adult_ds_browse

    return jsonify(adult_ds_browse.stop_cover_sweep())


@bp.route("/api/adult/catalog/search", methods=["GET"])
def api_adult_catalog_search():
    """Release metadata search; read-only and disabled without a TPDB key."""
    try:
        payload = adult_catalog.search(
            query=request.args.get("q") or "",
            site_id=request.args.get("site") or "",
            content=request.args.get("content") or "all",
            page=request.args.get("page") or 1,
            per_page=request.args.get("per_page") or adult_catalog.MAX_PER_PAGE,
            order=request.args.get("order") or "recently_released",
        )
    except adult_catalog.CatalogError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    if request.args.get("smart") == "1" and payload.get("items"):
        try:
            profile = smart_engine.get_profile()
        except Exception:
            profile = None
        if profile and int((profile.get("adult") or {}).get("count") or 0) > 0:
            payload["items"] = smart_engine.rank_catalog_items(payload["items"], profile)
            payload["smart_applied"] = True
    payload.setdefault("smart_applied", False)
    # Badge state is attached after ranking so the order is untouched and the
    # UI can label every card IN / WAS / NOT IN LIBRARY without extra calls.
    payload["items"] = annotate_adult_library(payload.get("items") or [])
    return jsonify(payload)


@bp.route("/api/adult/catalog/release/<release_id>", methods=["GET"])
def api_adult_catalog_release(release_id):
    """One release detail, fetched by its validated ThePornDB UUID."""
    try:
        payload = adult_catalog.detail(release_id)
    except adult_catalog.CatalogError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    if isinstance(payload.get("item"), dict):
        annotate_adult_library([payload["item"]])
    return jsonify(payload)


@bp.route("/api/adult/catalog/release/<release_id>/related", methods=["GET"])
def api_adult_catalog_release_related(release_id):
    """Related catalog releases by performer, tag or site (metadata only)."""
    try:
        payload = adult_catalog.related(release_id, limit=request.args.get("limit") or 8)
    except adult_catalog.CatalogError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    payload["items"] = annotate_adult_library(payload.get("items") or [])
    return jsonify(payload)


@bp.route("/api/adult/catalog/release/<release_id>/availability", methods=["GET"])
def api_adult_catalog_release_availability(release_id):
    """Torrent cache and NZB availability for one catalog release.

    The release is re-read from the catalog by UUID so the browser cannot turn
    this endpoint into an arbitrary indexer query.  The TorBox key comes from
    settings server-side and is never accepted from the request.
    """
    try:
        detail = adult_catalog.detail(release_id)
    except adult_catalog.CatalogError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    if detail.get("configured") is False or not detail.get("item"):
        return jsonify(
            {
                "ok": True,
                "configured": False,
                "item": None,
                "message": detail.get("message")
                or "ThePornDB API key is not configured in Settings.",
            }
        )

    api_key = str(db.get_settings().get("torbox_api_key") or "").strip()
    if not api_key:
        return (
            jsonify(
                {
                    "ok": False,
                    "configured": True,
                    "error": "TorBox API Key is not configured in Settings.",
                }
            ),
            400,
        )

    item = detail["item"]
    try:
        payload = adult_availability.resolve_cached(
            item,
            api_key=api_key,
            include_nzb=request.args.get("nzb") != "0",
            force=request.args.get("force") == "1",
            scope="release",
        )
    except adult_availability.AvailabilityError as exc:
        return (
            jsonify(
                {
                    "ok": False,
                    "configured": True,
                    "error": str(exc),
                    "release": adult_availability.release_public(item),
                }
            ),
            exc.status,
        )
    return jsonify(payload)


@bp.route("/api/adult/availability/search", methods=["GET", "POST"])
def api_adult_availability_search():
    """Availability for a manual keyword or JAV code.

    The query is plain text, never a URL; the browser cannot ask the server to
    fetch an arbitrary host.  Results use the same cached/uncached/NZB shape as
    the catalog path and never expose an indexer URL.

    POST with a JSON body is the explicit-action contract for provider-querying
    availability searches (TMH_TASK_STANDARDS: read-only GET routes must not
    initiate provider calls). The GET form stays as a legacy compatibility alias
    for existing callers until the UI migrates.
    """
    if request.method == "POST":
        values = request.get_json(silent=True) or {}
        if not isinstance(values, dict):
            return jsonify({"ok": False, "error": "Invalid request body."}), 400
    else:
        values = request.args

    try:
        item = adult_availability.manual_release(
            values.get("q") or "",
            values.get("content") or "all",
        )
    except adult_availability.AvailabilityError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status

    api_key = str(db.get_settings().get("torbox_api_key") or "").strip()
    if not api_key:
        return (
            jsonify(
                {
                    "ok": False,
                    "configured": True,
                    "error": "TorBox API Key is not configured in Settings.",
                }
            ),
            400,
        )
    if not _manual_rate_allowed(request.remote_addr or "local"):
        return (
            jsonify(
                {
                    "ok": False,
                    "error": "Too many availability searches. Try again in a moment.",
                }
            ),
            429,
        )
    stage = str(values.get("stage") or "all").strip().lower()
    if stage not in {"all", "local", "configured"}:
        return jsonify({"ok": False, "error": "Unknown search stage."}), 400
    nzb_raw = values.get("nzb")
    include_nzb = (
        True
        if nzb_raw is None
        else str(nzb_raw).strip().lower() not in ("0", "false", "no", "off")
    )
    force_raw = values.get("force")
    force = (
        False
        if force_raw is None
        else str(force_raw).strip().lower() in ("1", "true", "yes", "on")
    )
    try:
        payload = adult_availability.resolve_cached(
            item,
            api_key=api_key,
            include_nzb=include_nzb,
            force=force,
            scope="manual",
            stage=stage,
        )
    except adult_availability.AvailabilityError as exc:
        return (
            jsonify(
                {
                    "ok": False,
                    "configured": True,
                    "error": str(exc),
                    "release": adult_availability.release_public(item),
                }
            ),
            exc.status,
        )
    # Finder Manual has one release card instead of a catalogue page. It gets
    # the same canonical item shape (poster/status/capabilities) so the card
    # and the download hint read it exactly like the other tabs. `cache` stays
    # the TorBox cache report the manual view already renders.
    release = payload.get("release") if isinstance(payload.get("release"), dict) else {}
    normalized = catalog.normalize_item(
        release, source_key="manual", source_kind="manual"
    )
    payload["release"] = normalized
    payload["items"] = [normalized] if normalized else []
    if request.method == "POST":
        # Explicit POST action may persist validated source observations tied to
        # the manual release (category-scoped association). GET stays read-only.
        try:
            import logging

            import download_sources_service as ds_svc

            association = (
                values.get("association")
                if isinstance(values.get("association"), dict)
                else {}
            )
            scope = str(
                values.get("association_scope") or association.get("scope") or "adult_manual"
            ).strip()
            key = str(
                values.get("association_key") or association.get("key") or item.get("id") or ""
            ).strip()
            buckets = payload.get("torrents") if isinstance(payload.get("torrents"), dict) else {}
            candidates = []
            for bucket in ("cached", "uncached", "unknown"):
                rows = buckets.get(bucket)
                if isinstance(rows, list):
                    candidates.extend(rows)
            if isinstance(payload.get("nzb"), list):
                candidates.extend(payload.get("nzb") or [])
            if candidates and key:
                ds_svc.observe_search_results(
                    adult_availability.release_category(item),
                    candidates,
                    association_scope=scope,
                    association_key=key,
                    limit=100,
                )
        except Exception as exc:
            logging.getLogger("app").warning(
                "Download source observation persistence skipped: %s",
                type(exc).__name__,
            )
    return jsonify(payload)


@bp.route("/api/adult/catalog/release/<release_id>/sources", methods=["GET"])
def api_adult_catalog_release_sources(release_id):
    """Local-engine sources (yt-dlp/aria2c) for one catalog release.

    The browser only supplies the catalog UUID.  The official page URL and the
    trailer come from ThePornDB server-side, so this endpoint can never be used
    to make the server fetch an arbitrary host.
    """
    try:
        detail = adult_catalog.detail(release_id)
    except adult_catalog.CatalogError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    if detail.get("configured") is False:
        return jsonify(
            {
                "ok": True,
                "configured": False,
                "release": None,
                "streams": [],
                "warnings": [],
                "message": detail.get("message")
                or "ThePornDB API key is not configured in Settings.",
            }
        )
    item = detail.get("item")
    if not isinstance(item, dict) or not item.get("id"):
        return jsonify({"ok": False, "error": "Release not found."}), 404

    # Reading the trailer is cheap; only a yt-dlp page probe spawns a process
    # and fetches a third-party page, so only that path is rate limited.
    probe_requested = request.args.get("probe") == "1"
    if probe_requested and not _local_source_rate_allowed(
        request.remote_addr or "local"
    ):
        return (
            jsonify(
                {
                    "ok": False,
                    "error": (
                        "Too many local source analyses. Try again in a moment."
                    ),
                }
            ),
            429,
        )

    try:
        payload = adult_local_sources.sources_for(
            item,
            probe_page=probe_requested,
            force=request.args.get("force") == "1",
        )
    except adult_local_sources.SourceError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    return jsonify(payload)


@bp.route("/api/adult/feed", methods=["GET"])
def api_adult_feed():
    try:
        payload = adult_disc.feed(
            provider=request.args.get("provider") or "all",
            mode=request.args.get("mode") or "popular",
            page=request.args.get("page") or 1,
        )
    except adult_disc.AdultDiscoveryError as exc:
        return jsonify(catalog.failure(str(exc))), exc.status
    # The browse tab never annotated the Library, so every card claimed
    # "not in library"; annotate before the canonical shape is built.
    payload["items"] = annotate_adult_library(payload.get("items") or [])
    return _catalog_response(payload, source_key=_provider_key)


@bp.route("/api/adult/feeds", methods=["GET"])
def api_adult_feeds():
    """The three curated feeds and the local preference summary."""
    return jsonify(adult_feeds.feeds_payload())


@bp.route("/api/adult/feeds/<feed_id>", methods=["GET", "POST"])
def api_adult_feed_items(feed_id):
    """Items for one curated feed.  Feed ids are fixed; ids are re-derived.

    ``?page=N`` (1..20) returns later catalogue pages so the UI can append
    items with "Load more" instead of being capped at one page.
    """
    feed_key = str(feed_id or "").strip().lower()
    if adult_feeds.FEED_ALIASES.get(feed_key, feed_key) == "rt_sexiest_all_time" and request.method == "GET":
        return jsonify({"ok": False, "error": "Use POST to refresh the movie feed."}), 405
    page = adult_feeds._normalise_page(request.args.get("page") or 1)
    try:
        payload = adult_feeds.feed_public_payload(
            feed_id, force=request.args.get("force") == "1", page=page
        )
    except adult_feeds.FeedError as exc:
        return jsonify(catalog.failure(str(exc))), exc.status
    return _catalog_response(payload, source_key=_provider_key)


@bp.route("/api/adult/feeds/<feed_id>/<item_id>/sources", methods=["GET", "POST"])
def api_adult_feed_sources(feed_id, item_id):
    """Check cached/uncached/NZB plus yt-dlp/aria2/direct page streams.

    The browser supplies only the feed id and the stable item id; the page URL
    is re-read from the server-built feed so this cannot become an arbitrary
    fetch.  The TorBox key stays server-side.
    """
    feed_key = str(feed_id or "").strip().lower()
    if adult_feeds.FEED_ALIASES.get(feed_key, feed_key) == "rt_sexiest_all_time" and request.method == "GET":
        return jsonify({"ok": False, "error": "Use POST to check movie sources."}), 405
    if not _local_source_rate_allowed(request.remote_addr or "local"):
        return jsonify({
            "ok": False,
            "error": "Too many feed source analyses. Try again in a moment.",
        }), 429
    api_key = str(db.get_settings().get("torbox_api_key") or "").strip()
    tmdb_key = str(db.get_settings().get("tmdb_api_key") or "").strip()
    try:
        payload = adult_feeds.resolve_sources(
            feed_id,
            item_id,
            api_key,
            include_nzb=request.args.get("nzb") != "0",
            force=request.args.get("force") == "1",
            tmdb_key=tmdb_key,
        )
    except adult_feeds.FeedError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    return jsonify(payload)


@bp.route("/api/adult/feeds/<feed_id>/<item_id>/webdl", methods=["POST"])
def api_adult_feed_webdl(feed_id, item_id):
    """Submit one feed item to TorBox WebDL without accepting a client URL.

    The item is re-derived from the cached feed, so a caller can only submit a
    page that already belongs to a server-built feed.  The provider/name pair
    lets ``webdl_service`` resolve the page URL from the registry instead of
    trusting anything the browser sent.
    """
    try:
        item = adult_feeds.get_item(feed_id, item_id)
    except adult_feeds.FeedError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    title = str(item.get("title") or "").strip()[:200]
    poster_url = str(item.get("thumb") or "").strip()[:2048]
    body, status = _webdl_submit({
        "provider": str(item.get("provider") or ""),
        "provider_id": str(item.get("provider_id") or ""),
        "title": title,
        "category": "english_adult",
        "metadata": {"name": title, "poster": poster_url},
        "poster_url": poster_url,
    })
    body.update({"provider": item.get("provider"), "page_url": item.get("page_url")})
    return jsonify(body), status


@bp.route("/api/adult/search", methods=["GET"])
def api_adult_search():
    try:
        payload = adult_disc.search(
            query=request.args.get("q") or "",
            provider_filter=request.args.get("providers") or "",
            page=request.args.get("page") or 1,
        )
    except adult_disc.AdultDiscoveryError as exc:
        return jsonify(catalog.failure(str(exc))), exc.status
    payload["items"] = annotate_adult_library(payload.get("items") or [])
    return _catalog_response(payload, source_key=_provider_key)


@bp.route("/api/adult/indo-finder", methods=["GET"])
def api_adult_indo_finder():
    """Indo-only results, read from the seven curated Indonesian sites.

    No English Adult provider is queried here: that surface has its own tab.
    ``providers`` is accepted but ignored so older clients keep working.
    """
    links_raw = str(request.args.get("links") or "1").strip().lower()
    check_links = links_raw not in {"0", "false", "off", "no"}
    try:
        sites_raw = str(request.args.get("sites") or "").strip().lower()
        payload = adult_indo.find(
            query=request.args.get("q") or "",
            page=request.args.get("page") or 1,
            sort=request.args.get("sort") or "relevance",
            check_links=check_links,
            site_filter=sites_raw,
        )
    except adult_indo.IndoFinderError as exc:
        return jsonify(catalog.failure(str(exc))), 400
    payload["items"] = annotate_indo_library(payload.get("items") or [])
    return _catalog_response(payload, source_key=_provider_key)


@bp.route("/api/adult/nzb/search", methods=["GET"])
def api_adult_nzb_search():
    try:
        payload = adult_nzb.search(
            query=request.args.get("q") or "",
            sort=request.args.get("sort") or "newest",
        )
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify(payload)


@bp.route("/api/adult/nzb/torrents", methods=["GET"])
def api_adult_nzb_torrents():
    query = request.args.get("q") or ""
    try:
        payload = adult_torrent.search(query)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    # Indexer rows carry no artwork.  This search plane stays independent of
    # ThePornDB; a card gets its cover from its own release page when opened.
    return jsonify(payload)


@bp.route("/api/adult/link", methods=["POST"])
def api_adult_link():
    """Validate a page URL pasted by hand (SpankBang and other blocked sources)."""
    payload = request.get_json(silent=True) or {}
    try:
        return jsonify(adult_disc.link(payload.get("url") or ""))
    except adult_disc.AdultDiscoveryError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status


@bp.route("/api/adult/webdl", methods=["POST"])
def api_adult_webdl():
    """Adapter kept for older clients; the shared dispatcher calls the core."""
    return _adult_webdl_payload(request.get_json(silent=True) or {})


def _adult_webdl_payload(payload: Dict[str, Any]) -> Any:
    """Submit an English Adult page URL to TorBox WebDL.

    The catalogue already carries the real page URL; a URL pasted by hand is
    accepted through the same validation as ``/api/adult/link``. Only the page
    URL is sent, never a media/stream URL.
    """
    payload = dict(payload) if isinstance(payload, dict) else {}
    payload = sources.prepare(payload)
    try:
        item = adult_disc.link(str(payload.get("url") or "").strip())["item"]
    except adult_disc.AdultDiscoveryError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status

    title = str(payload.get("title") or "").strip()[:200] or item["title"]
    metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    metadata = dict(metadata)
    metadata.setdefault("name", title)
    poster_url = str(payload.get("poster_url") or "").strip()[:2048]
    if poster_url:
        metadata["poster"] = poster_url
    body, status = _webdl_submit(
        {
            "url": item["page_url"],
            "title": title,
            "series_title": str(payload.get("series_title") or "").strip()[:200],
            "category": "english_adult",
            "metadata": metadata,
            "poster_url": poster_url,
        }
    )
    body.update({"provider": item["provider"], "page_url": item["page_url"]})
    return jsonify(body), status


@bp.route("/api/adult/link/resolve", methods=["POST"])
def api_adult_link_resolve():
    """Read one pasted public link server-side and report its metadata.

    The browser never fetches the page itself.  The URL is validated against
    private/local destinations, followed for at most three validated hops, and
    only the OpenGraph/JSON-LD fields the page publishes are returned.
    """
    client_id = request.remote_addr or "local"
    if not _manual_rate_allowed(f"link:{client_id}"):
        return (
            jsonify(
                {
                    "ok": False,
                    "error": "Too many links checked. Try again in a moment.",
                }
            ),
            429,
        )
    payload = request.get_json(silent=True) or {}
    try:
        hosters = webdl_service._torbox_webdl_hosters()
    except Exception:
        hosters = {}
    try:
        resolved = link_resolver.resolve(
            payload.get("url") or "",
            hoster_names=list(hosters.get("names") or []),
        )
    except link_resolver.LinkResolveError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    resolved["item"] = link_resolver.to_item(resolved)
    resolved["hoster_coverage"] = len(hosters.get("names") or [])
    return jsonify(resolved)


@bp.route("/api/adult/link/webdl", methods=["POST"])
def api_adult_link_webdl():
    """Adapter kept for older clients; the shared dispatcher calls the core."""
    return _link_webdl_payload(request.get_json(silent=True) or {})


def _link_webdl_payload(payload: Dict[str, Any]) -> Any:
    """Send a pasted page URL to TorBox WebDL after validating it.

    Only the page URL is forwarded; metadata stays a hint for the monitor.
    """
    payload = dict(payload) if isinstance(payload, dict) else {}
    payload = sources.prepare(payload)
    try:
        hosters = webdl_service._torbox_webdl_hosters()
    except Exception:
        hosters = {}
    try:
        resolved = link_resolver.resolve(
            payload.get("url") or "",
            hoster_names=list(hosters.get("names") or []),
        )
    except link_resolver.LinkResolveError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    item = link_resolver.to_item(resolved)
    # A pasted link is only a TorBox candidate when its host is in the hoster
    # list; otherwise refuse explicitly instead of queueing a doomed download.
    if not item.get("hoster_supported"):
        return (
            jsonify(
                {
                    "ok": False,
                    "error": (
                        "This link's host is not supported by TorBox WebDL. "
                        "Use a local download (yt-dlp/aria2c) or open the release page."
                    ),
                }
            ),
            400,
        )
    title = str(payload.get("title") or "").strip()[:200] or item["title"]
    poster_url = str(payload.get("poster_url") or "").strip()[:2048]
    if poster_url and not poster_url.lower().startswith(("http://", "https://")):
        poster_url = ""
    category = str(payload.get("category") or "").strip().lower()
    if category not in {"indo", "english_adult", "jav"}:
        category = "indo"
    body, status = _webdl_submit(
        {
            "url": item["page_url"],
            "title": title,
            "category": category,
            "metadata": {"name": title, "poster": poster_url or item.get("poster_url")},
            "poster_url": poster_url or item.get("poster_url"),
        }
    )
    body.update(
        {
            "provider": "link",
            "page_url": item["page_url"],
            "hoster": item.get("hoster"),
            "hoster_supported": item.get("hoster_supported"),
        }
    )
    return jsonify(body), status


@bp.route("/api/adult/finder/search", methods=["GET"])
def api_adult_finder_search():
    """Search the official registry websites themselves.

    This is the Adults Media Finder search plane: results come from the public
    pages each site publishes, never from ThePornDB.  Sites without a readable
    public search are reported as ``manual_only`` with their official URL.
    """
    try:
        payload = adult_site_search.search(
            query=request.args.get("q") or "",
            site_id=request.args.get("site") or "",
            site_ids=request.args.get("sites") or None,
            content=request.args.get("content") or "all",
            page=request.args.get("page") or 1,
            per_page=request.args.get("per_page") or adult_site_search.MAX_PER_PAGE,
            order=request.args.get("order") or "relevance",
        )
    except adult_site_search.SiteSearchError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    if request.args.get("smart") == "1" and payload.get("items"):
        try:
            profile = smart_engine.get_profile()
        except Exception:
            profile = None
        if profile and int((profile.get("adult") or {}).get("count") or 0) > 0:
            payload["items"] = smart_engine.rank_catalog_items(
                payload["items"], profile
            )
            payload["smart_applied"] = True
    payload.setdefault("smart_applied", False)
    # Badge state is attached after ranking so the order is untouched and the
    # UI can label every card IN / WAS / NOT IN LIBRARY without extra calls.
    payload["items"] = annotate_adult_library(payload.get("items") or [])
    return _catalog_response(payload, source_key=_provider_key)


@bp.route("/api/adult/finder/release", methods=["GET"])
def api_adult_finder_release():
    """One registry-site card plus the metadata its release page publishes."""
    site_id = request.args.get("site") or ""
    page_url = request.args.get("url") or ""
    try:
        payload = adult_site_search.detail(
            site_id, page_url, force=request.args.get("force") == "1"
        )
    except adult_site_search.SiteSearchError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    item = adult_site_search.cached_item(site_id, page_url) or {}
    if item:
        item = annotate_adult_library([item])[0]
    payload["item"] = item
    payload["in_library"] = _adult_library_matches(item.get("title") or "")
    payload["was_in_library"] = _adult_tombstone_matches(item.get("title") or "")
    payload["metadata_source"] = "website"
    return jsonify(payload)


@bp.route("/api/adult/finder/related", methods=["GET"])
def api_adult_finder_related():
    """Other cards the same registry site returned in this session."""
    try:
        payload = adult_site_search.related(
            request.args.get("site") or "",
            request.args.get("url") or "",
            limit=request.args.get("limit") or 8,
        )
    except adult_site_search.SiteSearchError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    payload["items"] = annotate_adult_library(payload.get("items") or [])
    return jsonify(payload)


def _finder_release_payload() -> Dict[str, Any]:
    """Rebuild one Finder card server-side from (site, url).

    The browser never sends titles or metadata JSON: the card comes from the
    in-memory search cache, and only its URL is echoed back.  A card that was
    evicted from the cache is re-read from its own release page.
    """
    site_id = request.args.get("site") or ""
    page_url = request.args.get("url") or ""
    item = adult_site_search.cached_item(site_id, page_url)
    if item:
        return item
    detail = adult_site_search.detail(site_id, page_url)
    site = adult_registry.get_site(site_id) or {}
    return {
        "id": f"{site_id}:{page_url}",
        "provider": site_id,
        "provider_id": "",
        "page_url": detail.get("page_url") or "",
        "url": detail.get("page_url") or "",
        "title": detail.get("title") or "",
        "poster_url": detail.get("poster_url") or "",
        "thumb": detail.get("poster_url") or "",
        "description": detail.get("description") or "",
        "duration_sec": int(detail.get("duration_sec") or 0),
        "site": site.get("label") or site_id,
        "network": site.get("network") or site.get("label") or site_id,
        "content": site.get("content") or "english_adult",
        "metadata_endpoint": "jav" if site.get("content") == "jav" else "scenes",
        "source_kind": "registry_site",
    }


@bp.route("/api/adult/finder/availability", methods=["GET"])
def api_adult_finder_availability():
    """Torrent/NZB availability for one registry-site card."""
    try:
        item = _finder_release_payload()
    except adult_site_search.SiteSearchError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    if not item or not item.get("title"):
        return jsonify({"ok": False, "error": "Release not found."}), 404

    api_key = str(db.get_settings().get("torbox_api_key") or "").strip()
    if not api_key:
        return (
            jsonify(
                {
                    "ok": False,
                    "configured": True,
                    "error": "TorBox API Key is not configured in Settings.",
                }
            ),
            400,
        )
    try:
        payload = adult_availability.resolve_cached(
            item,
            api_key=api_key,
            include_nzb=request.args.get("nzb") != "0",
            force=request.args.get("force") == "1",
            scope="release",
        )
    except adult_availability.AvailabilityError as exc:
        return (
            jsonify(
                {
                    "ok": False,
                    "configured": True,
                    "error": str(exc),
                    "release": adult_availability.release_public(item),
                }
            ),
            exc.status,
        )
    payload["auto_add"] = adult_ds_catalog.auto_add_state()
    return jsonify(payload)


@bp.route("/api/adult/indo-site/category", methods=["GET"])
def api_adult_indo_site_category():
    """One registered site's own category listing (dropdown catalog).

    ``site`` and ``category`` must both exist in the registry, so the browser
    can never turn this into a generic fetcher; the URL is rebuilt server-side.
    """
    site_id = str(request.args.get("site") or "").strip().lower()
    category_id = str(request.args.get("category") or "").strip().lower()
    try:
        payload = indo_sites.browse_category(site_id, category_id, request.args.get("page") or 1)
    except indo_sites.SiteError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    payload["items"] = annotate_indo_library(payload.get("items") or [])
    return jsonify(payload)


@bp.route("/api/adult/indo-site/detail", methods=["GET"])
def api_adult_indo_site_detail():
    """Card detail for one curated Indonesian site page.

    The page URL is rebuilt server-side from ``(site, url)`` and must belong to
    the registered site domains, so this cannot be turned into a generic
    fetcher.  Only the page's own OpenGraph/JSON-LD is read.
    """
    site_id = str(request.args.get("site") or "").strip().lower()
    page_url = str(request.args.get("url") or "").strip()
    try:
        payload = indo_sites.detail(site_id, page_url)
    except indo_sites.SiteError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    payload = annotate_indo_library([payload])[0]
    return jsonify(payload)


@bp.route("/api/adult/indo-site/streams", methods=["GET"])
def api_adult_indo_site_streams():
    """Direct media URLs published by one curated Indonesian site page.

    The ``(site, url)`` pair is validated against the registry before any
    fetch, and the media URL must sit on that site's own media allowlist, so
    the browser cannot aim this endpoint at an arbitrary host.
    """
    site_id = str(request.args.get("site") or "").strip().lower()
    page_url = str(request.args.get("url") or "").strip()
    try:
        payload = indo_media.streams_for(
            site_id, page_url, force=request.args.get("force") == "1"
        )
    except indo_media.MediaError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    for stream in payload.get("streams") or []:
        if isinstance(stream, dict):
            stream["source_card"] = standardize_source(stream, channel="smart-indo-finder")
    return jsonify(payload)


@bp.route("/api/adult/indo-site/stream", methods=["GET"])
def api_adult_indo_site_stream():
    """Proxy one media URL from a curated Indonesian site's own CDN.

    The CDN of most resolvable sites sends no CORS headers, so the browser
    cannot read an HLS manifest or its segments directly.  This endpoint
    streams the bytes through the local server instead and rewrites HLS
    playlists so every segment also flows through here.  The media URL is
    validated against the site's media allowlist first, so the endpoint can
    never be aimed at an arbitrary host.
    """
    site_id = str(request.args.get("site") or "").strip().lower()
    raw_url = str(request.args.get("url") or "").strip()
    try:
        return indo_play.proxy(site_id, raw_url, request.headers.get("Range") or "")
    except indo_play.MediaProxyError as exc:
        return indo_play.error_response(exc)


@bp.route("/api/adult/detail", methods=["GET"])
def api_adult_detail():
    """Card detail read from the provider's own release page.

    The provider's OpenGraph/JSON-LD card is the only metadata source here: it
    exists even for custom videos ThePornDB has never indexed.  When the page
    publishes nothing useful the response says so; ThePornDB is only used by
    Enrich Meta or after a download is added, never on this browse path.
    """
    provider = request.args.get("provider") or ""
    provider_id = request.args.get("id") or request.args.get("provider_id") or ""
    raw_url = (request.args.get("url") or "").strip()
    try:
        if raw_url:
            item = adult_disc.link(raw_url)["item"]
        else:
            item = adult_disc.cached_item(provider, provider_id)
    except adult_disc.AdultDiscoveryError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    if not item:
        return (
            jsonify(
                {
                    "ok": False,
                    "error": "Item is not in the catalog cache. Reopen the catalog or paste the page URL.",
                }
            ),
            404,
        )

    page_meta: Dict[str, Any] = {}
    page_error = ""
    if not item.get("title_is_placeholder"):
        try:
            page_meta = adult_streams.page_metadata_for(
                item, force=request.args.get("force") == "1"
            ).get("page_meta") or {}
        except Exception as exc:
            page_error = _format_meta_error(exc)

    metadata: Dict[str, Any]
    if page_meta.get("title") or page_meta.get("poster") or page_meta.get("description"):
        metadata = {
            "status": "found",
            "source": "website",
            "title": page_meta.get("title") or item.get("title") or "",
            "poster_url": page_meta.get("poster") or "",
            "plot": str(page_meta.get("description") or "")[:600],
            "duration_sec": int(page_meta.get("duration_sec") or 0),
            "performers": [],
            "tags": [],
            "year": 0,
            "studio": "",
            "rating": 0.0,
            "release_date": "",
            "runtime": 0,
        }
        if page_error:
            metadata["page_warning"] = page_error
    elif item.get("title_is_placeholder"):
        metadata = {"status": "skipped", "reason": "Title is still an id."}
    else:
        # The search/discovery plane reads web pages only.  Metadata from
        # ThePornDB is attached later by Enrich Meta or after an add/download,
        # never as a silent fallback on a card the user is browsing.
        metadata = {
            "status": "missing",
            "source": "website",
            "reason": "The release page has no public metadata card.",
        }
        if page_error:
            metadata["page_warning"] = page_error

    return jsonify(
        {
            "ok": True,
            "item": item,
            "tpdb": metadata,
            "in_library": _adult_library_matches(item.get("title") or ""),
            "was_in_library": _adult_tombstone_matches(item.get("title") or ""),
        }
    )


def _format_meta_error(exc: Exception) -> str:
    """Short, safe description of a page-metadata failure for the UI."""
    return str(exc)[:200] if str(exc) else type(exc).__name__


@bp.route("/api/adult/streams", methods=["POST"])
def api_adult_streams():
    """Direct media URLs published by the provider page, for local engines.

    TorBox WebDL never needs this list; it exists so the card modal can offer
    the same ``yt-dlp``/``aria2c`` routes as the Roxxy download center.
    """
    payload = request.get_json(silent=True) or {}
    raw_url = str(payload.get("url") or "").strip()
    provider = str(payload.get("provider") or "").strip()
    provider_id = str(payload.get("id") or payload.get("provider_id") or "").strip()
    try:
        if raw_url:
            item = adult_disc.link(raw_url)["item"]
        else:
            item = adult_disc.cached_item(provider, provider_id)
    except adult_disc.AdultDiscoveryError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    if not item:
        return (
            jsonify(
                {
                    "ok": False,
                    "error": (
                        "Item is not in the catalog cache. Reopen the catalog or "
                        "paste the page URL."
                    ),
                }
            ),
            404,
        )
    try:
        result = adult_streams.streams_for(
            item, force=payload.get("force") is True
        )
    except adult_disc.AdultDiscoveryError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    return jsonify({"ok": True, "item": item, **result})


@bp.route("/api/adult/download-status", methods=["GET"])
def api_adult_download_status():
    """Progress of English Adult cloud downloads without consuming imports.

    ``consume_imported=False`` keeps the completion event available to the
    Downloads view while the adult modal observes the same import.
    """
    title = (request.args.get("title") or "").strip()
    snapshot = TORBOX_MONITOR.status(consume_imported=False)
    active = _adult_download_entries(snapshot.get("active") or [], title)
    syncing = _adult_download_entries(snapshot.get("syncing") or [], title)
    imported = _adult_download_entries(snapshot.get("newly_imported") or [], title)
    return jsonify(
        {
            "ok": True,
            "active": active,
            "syncing": syncing,
            "imported": imported,
            "active_count": len(active) + len(syncing),
        }
    )


@bp.route("/api/adult/local-status", methods=["GET"])
def api_adult_local_status():
    """Local Roxxy jobs that were started from the English Adult modal.

    The download engine keeps one global job map, so the ``_roxxySource`` marker
    stored in the metadata snapshot is what separates adult jobs from Roxxy
    ones. Only display fields leave the engine: URLs, file paths and PIDs stay
    private.
    """
    rows: List[Dict[str, Any]] = []
    with local_engine._lock:
        for job in local_engine._jobs.values():
            meta = job.get("meta_snapshot") or {}
            if str(meta.get("_roxxySource") or "") != "english_adult":
                continue
            rows.append({field: job.get(field) for field in _ADULT_LOCAL_JOB_FIELDS})
    rows.sort(key=lambda row: str(row.get("created_at") or ""), reverse=True)
    return jsonify({"ok": True, "jobs": rows[:20]})
