"""Route handlers for the Smart App News & Reference Curation surface."""

from flask import Blueprint, jsonify, request

import smart_news_service as news_svc

bp = Blueprint("news", __name__)


@bp.route("/api/news/feed", methods=["GET"])
def api_news_feed():
    category = str(request.args.get("category") or "general").strip().lower()
    article_type = str(request.args.get("type") or "all").strip().lower()
    query = str(request.args.get("q") or "").strip()
    payload = news_svc.get_news_payload(category, article_type=article_type, query=query)
    return jsonify({"ok": True, **payload})


@bp.route("/api/news/refresh", methods=["POST"])
def api_news_refresh():
    data = request.get_json(silent=True) or {}
    category = str(data.get("category") or "all").strip().lower()
    result = news_svc.refresh_news_feed(category)
    return jsonify(result)


@bp.route("/api/news/explore", methods=["POST"])
def api_news_explore():
    import taste_profile_service as taste_svc

    data = request.get_json(silent=True) or {}
    category = str(data.get("category") or "general").strip().lower()
    query = str(data.get("query") or "").strip()
    label = str(data.get("label") or "").strip()
    keyword_key = str(data.get("keyword_key") or "").strip()
    refresh = bool(data.get("refresh"))
    if query or label:
        taste_svc.record_event(category, "topic_open", keyword_key or query, label=label or query, weight=1.0)
    result = news_svc.explore_topic(
        category, query, label=label, keyword_key=keyword_key, refresh=refresh
    )
    return jsonify(result)


@bp.route("/api/news/agent/chat", methods=["POST"])
def api_news_agent_chat():
    import news_ai_agent as agent

    data = request.get_json(silent=True) or {}
    category = str(data.get("category") or "general").strip().lower()
    prompt = str(data.get("prompt") or "").strip()
    messages = data.get("messages") if isinstance(data.get("messages"), list) else []
    use_taste = bool(data.get("use_taste", False))
    result = agent.chat_narrow_down(category, prompt, messages=messages, use_taste=use_taste)
    return jsonify(result)


@bp.route("/api/news/agent/ask", methods=["POST"])
def api_news_agent_ask():
    import news_ai_agent as agent

    data = request.get_json(silent=True) or {}
    category = str(data.get("category") or "general").strip().lower()
    prompt = str(data.get("prompt") or "").strip()
    use_playwright = bool(data.get("use_playwright", True))
    exclude_in_library = bool(data.get("exclude_in_library", False))
    refresh = bool(data.get("refresh", False))
    use_taste = bool(data.get("use_taste", False))
    approved_plan = data.get("approved_plan") if isinstance(data.get("approved_plan"), dict) else None
    result = agent.ask_news_agent(
        category,
        prompt,
        use_playwright=use_playwright,
        exclude_in_library=exclude_in_library,
        refresh=refresh,
        approved_plan=approved_plan,
        use_taste=use_taste,
    )
    return jsonify(result)


@bp.route("/api/news/agent/for-you", methods=["GET"])
def api_news_agent_for_you():
    import news_ai_agent as agent

    category = str(request.args.get("category") or "general").strip().lower()
    limit = int(request.args.get("limit") or 10)
    return jsonify(agent.get_personalized_picks(category, limit=limit))


@bp.route("/api/news/agent/taste/refresh", methods=["POST"])
def api_news_agent_taste_refresh():
    import news_ai_agent as agent

    data = request.get_json(silent=True) or {}
    category = str(data.get("category") or "general").strip().lower()
    return jsonify(agent.get_personalized_picks(category, refresh_taste=True))


@bp.route("/api/news/agent/taste/reset", methods=["POST"])
def api_news_agent_taste_reset():
    import smart_news_db as smart_db

    data = request.get_json(silent=True) or {}
    category = str(data.get("category") or "").strip().lower()
    smart_db.reset_taste_data(category if category in ("general", "adult") else None)
    return jsonify({"ok": True, "message": "Learned taste profile reset."})


@bp.route("/api/news/agent/signal", methods=["POST"])
def api_news_agent_signal():
    import taste_profile_service as taste_svc

    data = request.get_json(silent=True) or {}
    category = str(data.get("category") or "general").strip().lower()
    event_type = str(data.get("event_type") or "send_to_finder").strip()
    target_key = str(data.get("target_key") or "").strip()
    label = str(data.get("label") or "").strip()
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
    category = str(data.get("category") or "general").strip().lower()
    label = str(data.get("label") or data.get("prompt") or "").strip()
    prompt = str(data.get("prompt") or label).strip()
    if not prompt:
        return jsonify({"ok": False, "error": "Topic prompt is required."}), 400
    plan = data.get("plan") if isinstance(data.get("plan"), dict) else None
    seen_titles = data.get("seen_titles") if isinstance(data.get("seen_titles"), list) else []
    return jsonify(agent.follow_topic(category, label, prompt, plan=plan, seen_titles=seen_titles))


@bp.route("/api/news/agent/watches/<watch_key>", methods=["DELETE"])
def api_news_agent_watch_delete(watch_key: str):
    import smart_news_db as smart_db

    deleted = smart_db.delete_topic_watch(watch_key)
    return jsonify({"ok": True, "deleted": deleted})


@bp.route("/api/news/agent/watches/check", methods=["POST"])
def api_news_agent_watches_check():
    import news_ai_agent as agent

    data = request.get_json(silent=True) or {}
    category = str(data.get("category") or "").strip().lower()
    return jsonify(agent.check_followed_topics(category if category in ("general", "adult") else None))


@bp.route("/api/news/agent/availability", methods=["POST"])
def api_news_agent_availability():
    import news_ai_agent as agent

    data = request.get_json(silent=True) or {}
    category = str(data.get("category") or "general").strip().lower()
    titles = data.get("titles") if isinstance(data.get("titles"), list) else []
    return jsonify(agent.check_picks_availability(category, titles))
