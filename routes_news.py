"""Route handlers for the Smart App News & Reference Curation surface."""

from flask import Blueprint, jsonify, request

import job_registry
import smart_news_service as news_svc
from task_state import TASK_MGR, TaskCancelled, task_label

bp = Blueprint("news", __name__)

MAX_PROMPT_CHARS = 2000
MAX_MESSAGE_CHARS = 2000
MAX_MESSAGES = 20
MAX_APPROVED_TITLES = 200
_NEWS_CATEGORIES = ("general", "adult")
_EVENT_TYPES = ("send_to_finder", "ai_prompt", "topic_open")
_PLAN_TEXT_FIELDS = ("content_hint", "person_name", "search_query", "agent_note")
_CONTENT_HINTS = ("jav", "english_adult", "cinema_archive", "all")


def _clean_category(value, default="general", *, allow_all=False):
    category = str(value or default).strip().lower()
    allowed = set(_NEWS_CATEGORIES) | ({"all"} if allow_all else set())
    return category if category in allowed else default


def _clean_text(value, limit):
    return str(value or "").strip()[:limit]


def _clean_messages(raw):
    if not isinstance(raw, list):
        return []
    messages = []
    selected = raw if len(raw) <= MAX_MESSAGES else [raw[0], *raw[-(MAX_MESSAGES - 1):]]
    for item in selected:
        if not isinstance(item, dict):
            continue
        content = _clean_text(item.get("content"), MAX_MESSAGE_CHARS)
        if not content:
            continue
        role = "assistant" if str(item.get("role") or "").lower() == "assistant" else "user"
        messages.append({"role": role, "content": content})
    return messages


def _clean_approved_plan(raw):
    """Accept only the documented plan fields with bounded, known values."""
    if not isinstance(raw, dict):
        return None
    from news_scraper_engine import SOURCE_TARGET_URLS

    plan = {}
    for key in _PLAN_TEXT_FIELDS:
        if key in raw:
            plan[key] = _clean_text(raw.get(key), 300)
    if "content_hint" in plan and plan["content_hint"] not in _CONTENT_HINTS:
        plan["content_hint"] = "all"
    for key in ("year_min", "year_max"):
        if key not in raw:
            continue
        value = raw.get(key)
        if value is None:
            plan[key] = None
            continue
        if isinstance(value, bool):
            continue
        try:
            year = int(value)
        except (TypeError, ValueError):
            continue
        if 1900 <= year <= 2100:
            plan[key] = year
    sources = raw.get("target_sources")
    if isinstance(sources, list):
        cleaned_sources = []
        for source in sources:
            key = str(source or "").strip().lower()
            if key in SOURCE_TARGET_URLS and key not in cleaned_sources:
                cleaned_sources.append(key)
        plan["target_sources"] = cleaned_sources[:2]
    titles = raw.get("recommended_titles")
    if isinstance(titles, list):
        cleaned_titles = []
        for item in titles[:MAX_APPROVED_TITLES]:
            if not isinstance(item, dict):
                continue
            title = _clean_text(item.get("title"), 300)
            if not title:
                continue
            row = {"title": title}
            year = item.get("year")
            if isinstance(year, (int, str)) and not isinstance(year, bool):
                try:
                    year_int = int(year)
                except (TypeError, ValueError):
                    year_int = None
                if year_int and 1900 <= year_int <= 2100:
                    row["year"] = year_int
            media_type = str(item.get("media_type") or "").strip().lower()
            if media_type in ("movie", "tv"):
                row["media_type"] = media_type
            if item.get("reason"):
                row["reason"] = _clean_text(item.get("reason"), 300)
            cleaned_titles.append(row)
        plan["recommended_titles"] = cleaned_titles
    queries = raw.get("adult_search_queries")
    if isinstance(queries, list):
        plan["adult_search_queries"] = [
            _clean_text(item, 120) for item in queries[:20] if _clean_text(item, 120)
        ]
    return plan


def _start_news_task(task_type, message, worker, *args, **kwargs):
    label = task_label(task_type)
    if not TASK_MGR.start(task_type, message, label=label):
        active = TASK_MGR.active_conflict(task_type) or TASK_MGR.status()
        return jsonify({
            "ok": False,
            "error": f"Background task '{task_type}' is already running.",
            "active_task": active,
        }), 409
    try:
        job_registry.spawn(task_type, worker, args, kwargs=kwargs, label=label)
    except Exception:
        TASK_MGR.fail(f"Failed to start {label.lower()}.")
        raise
    return jsonify({"ok": True, "task": TASK_MGR.status()})


@bp.route("/api/news/feed", methods=["GET"])
def api_news_feed():
    category = _clean_category(request.args.get("category"), "general")
    article_type = str(request.args.get("type") or "all").strip().lower()
    query = _clean_text(request.args.get("q"), 200)
    payload = news_svc.get_news_payload(category, article_type=article_type, query=query)
    import news_scheduler
    payload["daily_refresh"] = news_scheduler.daily_refresh_status()
    return jsonify({"ok": True, **payload})


@bp.route("/api/news/refresh", methods=["POST"])
def api_news_refresh():
    data = request.get_json(silent=True) or {}
    automatic = bool(data.get("automatic"))
    if automatic:
        import news_scheduler
        started = news_scheduler.maybe_start_daily_refresh()
        if started.get("conflict"):
            return jsonify({
                "ok": False,
                "error": "A News refresh is already running.",
                "active_task": started.get("active_task") or TASK_MGR.active_conflict("news_refresh"),
            }), 409
        if started.get("started"):
            return jsonify({"ok": True, "task": TASK_MGR.status()})
        return jsonify({
            "ok": True,
            "task": {
                "result": {
                    "ok": True,
                    "status": "not_due",
                    "note": "The daily News refresh is already complete or was attempted today.",
                }
            },
        })

    category = _clean_category(data.get("category"), "all", allow_all=True)

    def worker():
        import news_scheduler
        try:
            result = news_svc.refresh_news_feed(category)
        except TaskCancelled:
            news_scheduler.record_manual_refresh_result(category, {"ok": False, "status": "cancelled"})
            raise
        except Exception:
            news_scheduler.record_manual_refresh_result(category, {"ok": False, "status": "failed"})
            raise
        news_scheduler.record_manual_refresh_result(category, result)
        return result

    return _start_news_task(
        "news_refresh",
        f"Starting News refresh ({category})...",
        worker,
    )


@bp.route("/api/news/explore", methods=["POST"])
def api_news_explore():
    import taste_profile_service as taste_svc

    data = request.get_json(silent=True) or {}
    category = _clean_category(data.get("category"), "general")
    query = _clean_text(data.get("query"), 500)
    label = _clean_text(data.get("label"), 300)
    keyword_key = _clean_text(data.get("keyword_key"), 120)
    refresh = bool(data.get("refresh"))
    if query or label:
        taste_svc.record_event(category, "topic_open", keyword_key or query, label=label or query, weight=1.0)

    def worker():
        return news_svc.explore_topic(
            category, query, label=label, keyword_key=keyword_key, refresh=refresh
        )

    return _start_news_task(
        "news_explore",
        "Starting topic exploration...",
        worker,
    )


@bp.route("/api/news/agent/chat", methods=["POST"])
def api_news_agent_chat():
    import news_ai_agent as agent

    data = request.get_json(silent=True) or {}
    category = _clean_category(data.get("category"), "general")
    prompt = _clean_text(data.get("prompt"), MAX_PROMPT_CHARS)
    messages = _clean_messages(data.get("messages"))
    use_taste = bool(data.get("use_taste", False))

    def worker():
        return agent.chat_narrow_down(category, prompt, messages=messages, use_taste=use_taste)

    return _start_news_task(
        "news_agent_chat",
        "Preparing AI plan...",
        worker,
    )


@bp.route("/api/news/agent/ask", methods=["POST"])
def api_news_agent_ask():
    import news_ai_agent as agent

    data = request.get_json(silent=True) or {}
    category = _clean_category(data.get("category"), "general")
    prompt = _clean_text(data.get("prompt"), MAX_PROMPT_CHARS)
    use_playwright = bool(data.get("use_playwright", True))
    exclude_in_library = bool(data.get("exclude_in_library", False))
    refresh = bool(data.get("refresh", False))
    use_taste = bool(data.get("use_taste", False))
    approved_plan = None
    if isinstance(data.get("approved_plan"), dict):
        approved_plan = _clean_approved_plan(data.get("approved_plan"))
        if not approved_plan:
            return jsonify({"ok": False, "error": "approved_plan is not valid."}), 400

    def worker():
        result = agent.ask_news_agent(
            category,
            prompt,
            use_playwright=use_playwright,
            exclude_in_library=exclude_in_library,
            refresh=refresh,
            approved_plan=approved_plan,
            use_taste=use_taste,
        )
        return agent.prepare_search_task_result(result)

    return _start_news_task(
        "news_agent_ask",
        "Running AI Curator search...",
        worker,
    )


@bp.route("/api/news/agent/results/<token>", methods=["GET"])
def api_news_agent_result_page(token):
    import news_ai_agent as agent

    try:
        offset = int(request.args.get("offset", "0"))
        page = agent.get_search_result_page(token, offset)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Invalid result offset."}), 400
    if page is None:
        return jsonify({"ok": False, "error": "Search results expired. Run the search again."}), 404
    return jsonify({"ok": True, **page})


@bp.route("/api/news/agent/direct-source/submit", methods=["POST"])
def api_news_agent_direct_source_submit():
    import news_ai_agent as agent
    from download_service import poster_promise
    from routes_downloads import dispatch_submit

    data = request.get_json(silent=True) or {}
    token = str(data.get("source_token") or "").strip()
    source = agent.get_direct_source(token)
    if source is None:
        return jsonify({"ok": False, "error": "Source expired. Search again before sending it to the queue."}), 404
    category = str(data.get("category") or "").strip().lower()
    if category not in ("jav", "english_adult"):
        return jsonify({"ok": False, "error": "Invalid content category."}), 400
    payload = {"kind": "usenet", "cache_mode": "uncached", "nzb_indexer": "prowlarr",
               "nzb_item_id": source["nzb_item_id"], "title": source["title"], "category": category}
    cover = poster_promise({"poster_url": data.get("poster_url")})
    if cover["url"]:
        payload["poster_url"] = cover["url"]
    return dispatch_submit(payload)


@bp.route("/api/news/agent/for-you", methods=["GET"])
def api_news_agent_for_you():
    import news_ai_agent as agent

    category = _clean_category(request.args.get("category"), "general")
    raw_limit = str(request.args.get("limit") or "").strip()
    if raw_limit:
        try:
            limit = int(raw_limit)
        except ValueError:
            return jsonify({"ok": False, "error": "limit must be a number between 1 and 50."}), 400
        if limit < 1 or limit > 50:
            limit = max(1, min(50, limit))
    else:
        limit = 10
    return jsonify(agent.get_personalized_picks(category, limit=limit))


@bp.route("/api/news/agent/taste/refresh", methods=["POST"])
def api_news_agent_taste_refresh():
    import news_ai_agent as agent

    data = request.get_json(silent=True) or {}
    category = _clean_category(data.get("category"), "general")

    def worker():
        return agent.get_personalized_picks(category, refresh_taste=True)

    return _start_news_task(
        "news_taste_refresh",
        "Refreshing taste profile...",
        worker,
    )


@bp.route("/api/news/agent/taste/reset", methods=["POST"])
def api_news_agent_taste_reset():
    import smart_news_db as smart_db

    data = request.get_json(silent=True) or {}
    category = str(data.get("category") or "").strip().lower()
    smart_db.reset_taste_data(category if category in ("general", "adult") else None)
    return jsonify({"ok": True, "message": "Learned taste profile reset."})


@bp.route("/api/news/agent/feedback", methods=["POST"])
def api_news_agent_feedback():
    import taste_profile_service as taste_svc

    data = request.get_json(silent=True) or {}
    category = _clean_category(data.get("category"), "general")
    title = _clean_text(data.get("title"), 200)
    feedback = str(data.get("feedback") or "").strip().lower()
    if not title:
        return jsonify({"ok": False, "error": "A title is required."}), 400
    if feedback not in ("like", "dislike", "clear"):
        return jsonify({"ok": False, "error": "Feedback must be like, dislike, or clear."}), 400
    raw_year = data.get("year")
    year = None
    if raw_year is not None and raw_year != "":
        if isinstance(raw_year, bool):
            return jsonify({"ok": False, "error": "Year must be between 1900 and 2100."}), 400
        try:
            year = int(raw_year)
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "Year must be between 1900 and 2100."}), 400
        if not 1900 <= year <= 2100:
            return jsonify({"ok": False, "error": "Year must be between 1900 and 2100."}), 400
    raw_genres = data.get("genres")
    if raw_genres is not None and not isinstance(raw_genres, list):
        return jsonify({"ok": False, "error": "Genres must be a list."}), 400
    genres = []
    for item in (raw_genres or [])[:10]:
        if isinstance(item, str) and item.strip():
            value = _clean_text(item, 80)
            if value.casefold() not in {g.casefold() for g in genres}:
                genres.append(value)
    key = taste_svc.pick_feedback_target_key(category, title, year)
    import smart_news_db as smart_db
    smart_db.set_pick_feedback(category, key, feedback, label=title, metadata={"genres": genres, "year": year})
    return jsonify({"ok": True, "feedback": None if feedback == "clear" else feedback})


@bp.route("/api/news/agent/signal", methods=["POST"])
def api_news_agent_signal():
    import taste_profile_service as taste_svc

    data = request.get_json(silent=True) or {}
    category = _clean_category(data.get("category"), "general")
    event_type = str(data.get("event_type") or "send_to_finder").strip().lower()
    if event_type not in _EVENT_TYPES:
        return jsonify({"ok": False, "error": "Unsupported event_type."}), 400
    target_key = _clean_text(data.get("target_key"), 300)
    label = _clean_text(data.get("label"), 300)
    if target_key or label:
        taste_svc.record_event(category, event_type, target_key or label, label=label or target_key, weight=1.5)
    return jsonify({"ok": True})



@bp.route("/api/news/agent/watches", methods=["GET", "POST"])
def api_news_agent_watches():
    import news_ai_agent as agent
    import smart_news_db as smart_db

    if request.method == "GET":
        category = str(request.args.get("category") or "").strip().lower()
        return jsonify({
            "ok": True,
            "watches": smart_db.list_topic_watches(category if category in ("general", "adult") else None),
        })

    data = request.get_json(silent=True) or {}
    category = _clean_category(data.get("category"), "general")
    label = _clean_text(data.get("label") or data.get("prompt") or "", 200)
    prompt = _clean_text(data.get("prompt") or label, MAX_PROMPT_CHARS)
    if not prompt:
        return jsonify({"ok": False, "error": "Topic prompt is required."}), 400
    plan = _clean_approved_plan(data.get("plan")) if isinstance(data.get("plan"), dict) else None
    seen_titles = data.get("seen_titles") if isinstance(data.get("seen_titles"), list) else []
    seen_titles = [_clean_text(t, 300) for t in seen_titles[:200] if _clean_text(t, 300)]
    return jsonify(agent.follow_topic(category, label, prompt, plan=plan, seen_titles=seen_titles))


@bp.route("/api/news/agent/watches/<watch_key>", methods=["DELETE"])
def api_news_agent_watch_delete(watch_key: str):
    import smart_news_db as smart_db

    deleted = smart_db.delete_topic_watch(watch_key)
    return jsonify({"ok": True, "deleted": deleted})


@bp.route("/api/news/agent/watches/<watch_key>/ack", methods=["POST"])
def api_news_agent_watch_ack(watch_key: str):
    import smart_news_db as smart_db

    acked = smart_db.ack_topic_watch(watch_key)
    return jsonify({"ok": True, "acked": acked})


@bp.route("/api/news/agent/watches/check", methods=["POST"])
def api_news_agent_watches_check():
    import news_ai_agent as agent

    data = request.get_json(silent=True) or {}
    category = str(data.get("category") or "").strip().lower()
    clean_category = category if category in ("general", "adult") else None
    force = bool(data.get("force", False))
    only_stale = bool(data.get("only_stale", False))

    def worker():
        def progress(current, total, message):
            TASK_MGR.update(current=current, total=total, message=message)

        return agent.check_followed_topics(clean_category, force=force, only_stale=only_stale, progress=progress)

    return _start_news_task(
        "news_agent_watch_check",
        "Checking followed topics...",
        worker,
    )


@bp.route("/api/news/agent/availability", methods=["POST"])
def api_news_agent_availability():
    import news_ai_agent as agent

    data = request.get_json(silent=True) or {}
    category = _clean_category(data.get("category"), "general")
    titles = data.get("titles") if isinstance(data.get("titles"), list) else []
    titles = [_clean_text(t, 300) for t in titles[:200] if _clean_text(t, 300)]
    return jsonify(agent.check_picks_availability(category, titles))


@bp.route("/api/news/download-sources/lookup", methods=["POST"])
def api_news_download_sources_lookup():
    """Read-only lookup of retained download-source observations.

    Never calls providers or starts tasks; expired records are excluded.
    """
    import download_sources_service as sources_svc

    data = request.get_json(silent=True) or {}
    association = data.get("association") if isinstance(data.get("association"), dict) else {}
    scope = data.get("association_scope") or association.get("scope")
    key = data.get("association_key") or association.get("key")
    try:
        rows = sources_svc.lookup_download_sources(
            data.get("category"),
            ids=data.get("ids"),
            identity=data.get("identity"),
            association_scope=scope,
            association_key=key,
            limit=data.get("limit"),
        )
    except sources_svc.DownloadSourceError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status
    return jsonify({"ok": True, "count": len(rows), "sources": rows})


@bp.route("/api/news/download-sources/refresh", methods=["POST"])
def api_news_download_sources_refresh():
    """Explicit availability refresh for saved sources (tracked light task)."""
    import download_sources_service as sources_svc

    data = request.get_json(silent=True) or {}
    try:
        category = sources_svc.normalize_category(data.get("category"))
        clean_ids = sources_svc.normalize_source_ids(
            data.get("source_ids"), limit=sources_svc.MAX_REFRESH_BATCH
        )
    except sources_svc.DownloadSourceError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status

    def worker():
        return sources_svc.run_refresh_task(category, clean_ids)

    return _start_news_task(
        "news_source_refresh",
        "Refreshing saved download sources...",
        worker,
    )


@bp.route("/api/news/download-sources/stats", methods=["GET"])
def api_news_download_sources_stats():
    """Read-only storage summary for the source-storage dashboard.

    Does not migrate the DB, call providers or start tasks.
    """
    import download_sources_service as sources_svc

    try:
        return jsonify(sources_svc.download_source_storage_stats())
    except sources_svc.DownloadSourceError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status


@bp.route("/api/news/download-sources/cleanup", methods=["POST"])
def api_news_download_sources_cleanup():
    """Explicit user-initiated deletion of sources older than 90 days.

    Requires ``{"confirm": true}``; runs as a tracked light task with a
    verified Smart App backup before any deletion. No automatic/scheduled
    deletion exists.
    """
    import download_sources_service as sources_svc

    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict) or data.get("confirm") is not True:
        return jsonify(
            {
                "ok": False,
                "error": "Explicit confirmation (confirm: true) is required for source cleanup.",
            }
        ), 400

    def worker():
        return sources_svc.run_cleanup_task()

    return _start_news_task(
        "news_source_cleanup",
        "Deleting source records older than 90 days...",
        worker,
    )


@bp.route("/api/artists", methods=["GET"])
def api_artists_list():
    import artists_service as artists_svc

    category = str(request.args.get("category") or "").strip().lower()
    sub_type = str(request.args.get("sub_type") or "").strip().lower()
    q = str(request.args.get("q") or "").strip()
    spotlight = str(request.args.get("spotlight") or "").strip().lower()
    limit = request.args.get("limit", default=80, type=int)
    offset = request.args.get("offset", default=0, type=int)
    return jsonify(
        artists_svc.list_artists(
            category=category,
            sub_type=sub_type,
            q=q,
            spotlight=spotlight,
            limit=limit,
            offset=offset,
        )
    )


@bp.route("/api/artists/<int:artist_id>", methods=["GET"])
def api_artist_detail(artist_id: int):
    import artists_service as artists_svc

    res = artists_svc.get_artist_detail(artist_id, fetch_if_empty=True)
    return jsonify(res), (200 if res.get("ok") else 404)


@bp.route("/api/artists/<int:artist_id>/sync-library", methods=["POST"])
def api_artist_sync_selected_library(artist_id: int):
    import artists_service as artists_svc

    result = artists_svc.sync_selected_artist_from_library(artist_id)
    return jsonify(result), (200 if result.get("ok") else 404)


@bp.route("/api/artists/sync-library", methods=["POST"])
def api_artists_sync_library():
    import artists_service as artists_svc

    return jsonify(artists_svc.sync_artists_from_library())


@bp.route("/api/artists/scrape-javword", methods=["POST"])
def api_artists_scrape_javword():
    import artists_service as artists_svc

    data = request.get_json(silent=True) or {}
    start_page = int(data.get("start_page") or 1)
    max_pages = int(data.get("max_pages") or 3)
    gender = str(data.get("gender") or "female").strip().lower() or "female"
    return jsonify(
        artists_svc.scrape_javword_actors(
            start_page=start_page,
            max_pages=max_pages,
            gender=gender,
        )
    )


@bp.route("/api/artists/enrich-avatars", methods=["POST"])
def api_artists_enrich_avatars():
    import artists_service as artists_svc

    data = request.get_json(silent=True) or {}
    category = str(data.get("category") or "").strip().lower()
    limit = int(data.get("limit") or 600)
    return jsonify(artists_svc.enrich_artist_avatars(category=category, limit=limit))


@bp.route("/api/artists/work-magnets", methods=["GET"])
def api_artists_work_magnets():
    import artists_service as artists_svc

    code = str(request.args.get("code") or "").strip()
    source_url = str(request.args.get("source_url") or "").strip()
    refresh = str(request.args.get("refresh") or "").strip().lower() in ("1", "true", "yes")
    res = artists_svc.get_javword_work_magnets(code, source_url=source_url, refresh=refresh)
    return jsonify(res), (200 if res.get("ok") else 400)
