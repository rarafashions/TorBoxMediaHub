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
    data = request.get_json(silent=True) or {}
    category = str(data.get("category") or "general").strip().lower()
    query = str(data.get("query") or "").strip()
    label = str(data.get("label") or "").strip()
    keyword_key = str(data.get("keyword_key") or "").strip()
    refresh = bool(data.get("refresh"))
    result = news_svc.explore_topic(
        category, query, label=label, keyword_key=keyword_key, refresh=refresh
    )
    return jsonify(result)
