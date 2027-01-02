"""Read-only local-first catalog API."""

import json

from flask import Blueprint, jsonify, request

import database_manager as db
import download_sources_service as source_store

bp = Blueprint("catalog", __name__)

_DOMAINS = {"general", "jav", "english_adult"}
_CATEGORIES = {"general_movie", "tv_show", "anime", "donghua", "jav", "english_adult"}
_MAX_PER_PAGE = 100

# Read-contract bounds and closed vocabularies. These mirror the Phase 5 schema
# CHECK constraints; the endpoint only reads already-stored values.
_METADATA_FIELD_KEYS = (
    "title",
    "release_date",
    "year",
    "runtime",
    "studio",
    "director",
    "actresses",
    "genres",
    "rating",
)
_ASSET_STATES = (
    "candidate",
    "found",
    "missing",
    "invalid_url",
    "invalid_image",
    "unreachable",
    "load_error",
    "unsupported",
)
_MAX_METADATA_VALUES_PER_FIELD = 25
_MAX_ASSET_ITEMS = 50


def _metadata_block(conn, item_id: int):
    """Stored metadata observations grouped per field with explicit resolution.

    Resolution vocabulary (per field and item):
    - ``missing``: no observation row for the item (item level only; absent
      fields are listed in ``missing_fields``).
    - ``single_source``: the field has exactly one distinct stored value (the
      contributing providers are listed in each value's ``provider_keys``).
    - ``conflict``: the field has two or more distinct stored values, whether
      they come from one provider over time or several providers.
    Item status is ``missing`` with no rows, ``conflict`` if any field
    conflicts, otherwise ``single_source``.
    """
    rows = conn.execute(
        """SELECT field_key, normalized_value,
                  GROUP_CONCAT(DISTINCT provider_key) AS provider_keys,
                  COUNT(*) AS observation_count,
                  MIN(first_observed_at) AS first_observed_at,
                  MAX(last_observed_at) AS last_observed_at
             FROM catalog_metadata_observations
            WHERE catalog_item_id = ?
            GROUP BY field_key, normalized_value
            ORDER BY field_key, last_observed_at DESC, normalized_value""",
        (item_id,),
    ).fetchall()
    total_observations = conn.execute(
        "SELECT COUNT(*) FROM catalog_metadata_observations WHERE catalog_item_id = ?",
        (item_id,),
    ).fetchone()[0]

    by_field = {}
    for row in rows:
        by_field.setdefault(str(row["field_key"]), []).append(
            {
                "value": row["normalized_value"],
                "provider_keys": sorted(
                    part for part in str(row["provider_keys"] or "").split(",") if part
                ),
                "observation_count": int(row["observation_count"] or 0),
                "first_observed_at": row["first_observed_at"],
                "last_observed_at": row["last_observed_at"],
            }
        )

    fields = []
    item_truncated = False
    item_status = "single_source"
    for field_key in _METADATA_FIELD_KEYS:
        values = by_field.get(field_key)
        if not values:
            continue
        status = "single_source" if len(values) == 1 else "conflict"
        if status == "conflict":
            item_status = "conflict"
        truncated = len(values) > _MAX_METADATA_VALUES_PER_FIELD
        if truncated:
            item_truncated = True
            values = values[:_MAX_METADATA_VALUES_PER_FIELD]
        fields.append(
            {
                "field_key": field_key,
                "status": status,
                "values": values,
                "truncated": truncated,
            }
        )
    if not fields:
        item_status = "missing"
    return {
        "status": item_status,
        "fields": fields,
        "missing_fields": [key for key in _METADATA_FIELD_KEYS if key not in by_field],
        "total_observations": int(total_observations or 0),
        "truncated": item_truncated,
    }


def _assets_block(conn, item_id: int):
    """Stored cover asset states only; never paths, hashes, or references."""
    rows = conn.execute(
        """SELECT asset_kind, provider_key, state, mime_type, byte_size,
                  verified_at, updated_at,
                  CASE WHEN relative_path IS NOT NULL THEN 1 ELSE 0 END AS has_local_file
             FROM catalog_assets
            WHERE catalog_item_id = ?
            ORDER BY updated_at DESC, id DESC""",
        (item_id,),
    ).fetchall()
    counts = {state: 0 for state in _ASSET_STATES}
    for row in rows:
        state = str(row["state"] or "")
        if state in counts:
            counts[state] += 1
    items = [
        {
            "asset_kind": row["asset_kind"],
            "provider_key": row["provider_key"],
            "state": row["state"],
            "mime_type": row["mime_type"],
            "byte_size": row["byte_size"],
            "verified_at": row["verified_at"],
            "updated_at": row["updated_at"],
            "has_local_file": bool(row["has_local_file"]),
        }
        for row in rows[:_MAX_ASSET_ITEMS]
    ]
    return {
        "items": items,
        "total": len(rows),
        "counts": counts,
        "truncated": len(rows) > _MAX_ASSET_ITEMS,
    }


def _error(message: str, status: int):
    return jsonify({"ok": False, "error": message}), status


def _parse_positive_int(name: str, default: int, maximum: int | None = None):
    raw = request.args.get(name)
    if raw is None:
        return default, None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None, f"'{name}' must be an integer."
    if value < 1 or (maximum is not None and value > maximum):
        return None, f"'{name}' is outside the allowed range."
    return value, None


def _identity_key(source_kind, identity_kind, identity_scope, release_identity):
    return (str(source_kind or ""), str(identity_kind or ""), str(identity_scope or ""), str(release_identity or ""))


def _unknown_counts():
    return {"cached": 0, "uncached": 0, "unknown": 0}


def _cache_counts_for_item(item_id, sources_by_item, states):
    counts = _unknown_counts()
    identities = sources_by_item.get(item_id, {})
    for identity in identities.values():
        state = str((states.get(identity) or {}).get("state") or "unknown")
        if state not in counts:
            state = "unknown"
        counts[state] += 1
    return counts


@bp.get("/api/catalog/items")
def list_catalog_items():
    """List durable catalog items without provider/cache side effects."""
    domain = (request.args.get("domain") or "").strip().lower()
    category = (request.args.get("category") or "").strip().lower()
    query = (request.args.get("q") or "").strip()
    if domain and domain not in _DOMAINS:
        return _error("Invalid catalog domain.", 400)
    if category and category not in _CATEGORIES:
        return _error("Invalid catalog category.", 400)
    if len(query) > 200:
        return _error("Search query is too long.", 400)
    page, error = _parse_positive_int("page", 1)
    if error:
        return _error(error, 400)
    per_page, error = _parse_positive_int("per_page", 24, _MAX_PER_PAGE)
    if error:
        return _error(error, 400)

    where = []
    params = []
    if domain:
        where.append("ci.domain = ?")
        params.append(domain)
    if category:
        where.append("EXISTS (SELECT 1 FROM catalog_source_links csl WHERE csl.catalog_item_id = ci.id AND csl.category = ?)")
        params.append(category)
    if query:
        escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        where.append("(ci.canonical_title LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM catalog_identifiers qi WHERE qi.catalog_item_id = ci.id AND qi.value LIKE ? ESCAPE '\\'))")
        params.extend((pattern, pattern))
    clause = " WHERE " + " AND ".join(where) if where else ""
    offset = (page - 1) * per_page

    sources_by_item = {}
    try:
        with db.get_connection() as conn:
            total = conn.execute("SELECT COUNT(*) FROM catalog_items ci" + clause, params).fetchone()[0]
            rows = conn.execute(
                """SELECT ci.id, ci.domain, ci.media_type, ci.canonical_title,
                          (SELECT json_object('namespace', qi.namespace, 'value', qi.value)
                             FROM catalog_identifiers qi
                            WHERE qi.catalog_item_id = ci.id AND qi.is_primary = 1
                            ORDER BY qi.id LIMIT 1) AS primary_identifier,
                          (SELECT COUNT(DISTINCT csl.source_id)
                             FROM catalog_source_links csl WHERE csl.catalog_item_id = ci.id) AS source_count,
                          ci.updated_at
                     FROM catalog_items ci""" + clause + " ORDER BY ci.id DESC LIMIT ? OFFSET ?",
                [*params, per_page, offset],
            ).fetchall()
            item_ids = [int(row["id"]) for row in rows]
            if item_ids:
                placeholders = ",".join("?" for _ in item_ids)
                source_rows = conn.execute(
                    f"""SELECT DISTINCT csl.catalog_item_id, cs.id AS source_id,
                               cs.source_kind, cs.identity_kind, cs.identity_scope,
                               cs.release_identity
                          FROM catalog_source_links csl
                          JOIN catalog_sources cs ON cs.id = csl.source_id
                         WHERE csl.catalog_item_id IN ({placeholders})""",
                    item_ids,
                ).fetchall()
                for source_row in source_rows:
                    identity = _identity_key(
                        source_row["source_kind"],
                        source_row["identity_kind"],
                        source_row["identity_scope"],
                        source_row["release_identity"],
                    )
                    sources_by_item.setdefault(int(source_row["catalog_item_id"]), {})[
                        int(source_row["source_id"])
                    ] = identity
    except Exception:
        return _error("Catalog data is unavailable.", 500)

    states = source_store.lookup_catalog_cache_states(
        [identity for sources in sources_by_item.values() for identity in sources.values()]
    )
    items = []
    for row in rows:
        item = dict(row)
        if item.get("primary_identifier"):
            try:
                item["primary_identifier"] = json.loads(item["primary_identifier"])
            except (TypeError, ValueError):
                item["primary_identifier"] = None
        else:
            item["primary_identifier"] = None
        item["cache_counts"] = _cache_counts_for_item(
            int(item["id"]), sources_by_item, states
        )
        items.append(item)
    return jsonify({"ok": True, "items": items, "page": page, "per_page": per_page, "total": total})


@bp.get("/api/catalog/items/<int:item_id>")
def get_catalog_item(item_id: int):
    """Return durable identity/provenance with account-scoped cache freshness."""
    sources_by_item = {}
    metadata = None
    assets = None
    try:
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT id, domain, media_type, canonical_title, updated_at FROM catalog_items WHERE id = ?",
                (item_id,),
            ).fetchone()
            if row is None:
                return _error("Catalog item not found.", 404)
            identifiers = conn.execute(
                "SELECT namespace, value, is_primary FROM catalog_identifiers WHERE catalog_item_id = ? ORDER BY is_primary DESC, id",
                (item_id,),
            ).fetchall()
            sources = conn.execute(
                """SELECT csl.source_id, cs.source_kind, cs.identity_kind,
                          cs.identity_scope, cs.release_identity,
                          csl.category, csl.link_method,
                          COALESCE((SELECT json_group_array(provider_key) FROM (
                              SELECT DISTINCT cso.provider_key FROM catalog_source_observations cso
                               WHERE cso.source_id = csl.source_id AND cso.category = csl.category
                               ORDER BY cso.provider_key
                          )), '[]') AS provider_keys_json
                     FROM catalog_source_links csl
                     JOIN catalog_sources cs ON cs.id = csl.source_id
                    WHERE csl.catalog_item_id = ?
                    ORDER BY csl.source_id, csl.category""",
                (item_id,),
            ).fetchall()
            for source in sources:
                identity = _identity_key(
                    source["source_kind"],
                    source["identity_kind"],
                    source["identity_scope"],
                    source["release_identity"],
                )
                sources_by_item.setdefault(item_id, {})[int(source["source_id"])] = identity
            metadata = _metadata_block(conn, item_id)
            assets = _assets_block(conn, item_id)
    except Exception:
        return _error("Catalog data is unavailable.", 500)

    states = source_store.lookup_catalog_cache_states(
        [identity for sources in sources_by_item.values() for identity in sources.values()]
    )
    source_items = []
    for source in sources:
        value = dict(source)
        value["provider_keys"] = json.loads(value.pop("provider_keys_json") or "[]")
        value.pop("release_identity", None)
        value.pop("identity_scope", None)
        value.pop("source_id_internal", None)
        identity = _identity_key(
            source["source_kind"],
            source["identity_kind"],
            source["identity_scope"],
            source["release_identity"],
        )
        value["cache"] = states.get(identity) or {
            "state": "unknown",
            "checked_at": "",
            "stale": True,
            "check_outcome": "",
            "message": "",
        }
        source_items.append(value)
    item = dict(row)
    item["identifiers"] = [
        {"namespace": identifier["namespace"], "value": identifier["value"], "is_primary": bool(identifier["is_primary"])}
        for identifier in identifiers
    ]
    item["sources"] = source_items
    item["cache_counts"] = _cache_counts_for_item(item_id, sources_by_item, states)
    item["metadata"] = metadata
    item["assets"] = assets
    return jsonify({"ok": True, "item": item})
