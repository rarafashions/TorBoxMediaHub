"""Read-only Phase 5 reconciliation for existing JAV Local metadata."""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict

import database_manager as db
import metadata_engine


_SCALAR_LIMIT = 500
_LIST_LIMIT = 50
_LIST_ITEM_LIMIT = 200


def _read_only_connection(path: str) -> sqlite3.Connection:
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def _clean_scalar(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return None
    cleaned = str(value).strip()
    if not cleaned or len(cleaned) > _SCALAR_LIMIT:
        return None
    return cleaned


def _field_status(row: sqlite3.Row, field: str) -> str:
    value = row[field]
    if value is None or (isinstance(value, str) and not value.strip()):
        return "missing"
    if field in ("title", "studio", "director"):
        cleaned = _clean_scalar(value)
        return "valid" if cleaned else "invalid"
    if field == "release_date":
        raw = _clean_scalar(value)
        if not raw:
            return "invalid"
        try:
            parsed = date.fromisoformat(raw)
        except ValueError:
            return "invalid"
        return "valid" if parsed.isoformat() == raw else "invalid"
    if field == "year":
        try:
            year = int(value)
        except (TypeError, ValueError, OverflowError):
            return "invalid"
        return "valid" if 1888 <= year <= datetime.now().year + 2 else "invalid"
    if field == "runtime":
        try:
            runtime = int(value)
        except (TypeError, ValueError, OverflowError):
            return "invalid"
        return "valid" if runtime > 0 else "missing" if runtime == 0 else "invalid"
    if field in ("actresses_json", "genres_json"):
        try:
            parsed = json.loads(value) if isinstance(value, str) else value
        except (TypeError, ValueError):
            return "invalid"
        if not isinstance(parsed, list):
            return "invalid"
        unique = []
        seen = set()
        for item in parsed:
            cleaned = _clean_scalar(item)
            if not cleaned:
                return "invalid"
            key = cleaned.casefold()
            if key not in seen:
                seen.add(key)
                unique.append(cleaned)
        if not unique:
            return "missing"
        if len(unique) > _LIST_LIMIT or any(len(item) > _LIST_ITEM_LIMIT for item in unique):
            return "invalid"
        return "valid"
    if field == "rating":
        try:
            rating = float(value)
        except (TypeError, ValueError, OverflowError):
            return "invalid"
        if not math.isfinite(rating):
            return "invalid"
        return "missing" if rating == 0 else "valid"
    return "invalid"


def run_jav_local_catalog_dry_run(database_path: str | None = None) -> Dict[str, Any]:
    """Report exact-code matches and field/cover candidates without writing any data.

    The connection is SQLite read-only and query-only. The report intentionally omits metadata
    values, source URLs, poster URLs, magnets, samples, and raw provider payloads.
    """
    path = database_path or db.DB_PATH
    conn = _read_only_connection(path)
    try:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
                "('jav_local_catalog', 'catalog_items', 'catalog_identifiers')"
            )
        }
        if tables != {"jav_local_catalog", "catalog_items", "catalog_identifiers"}:
            return {"ok": False, "error": "Required local catalog tables are unavailable."}

        identifiers = {}
        for row in conn.execute(
            """SELECT ci.id, ident.value
                 FROM catalog_identifiers ident
                 JOIN catalog_items ci ON ci.id = ident.catalog_item_id
                WHERE ident.namespace = 'jav_code'
                  AND ci.domain = 'jav' AND ci.media_type = 'release'
                ORDER BY ci.id, ident.id"""
        ):
            identifiers.setdefault(str(row["value"]).strip().upper(), row["id"])

        source_rows = conn.execute(
            """SELECT code_id, title, release_date, year, runtime, studio, director,
                      actresses_json, genres_json, rating, poster_url, fetched_at
                 FROM jav_local_catalog ORDER BY code_id"""
        ).fetchall()
        result = {
            "ok": True,
            "source_rows": len(source_rows),
            "valid_jav_codes": 0,
            "matched_items": 0,
            "unmatched_codes": [],
            "invalid_codes": 0,
            "invalid_source_timestamps": 0,
            "field_counts": {
                field: {"valid": 0, "missing": 0, "invalid": 0}
                for field in (
                    "title", "release_date", "year", "runtime", "studio", "director",
                    "actresses", "genres", "rating",
                )
            },
            "cover_candidate_count": 0,
            "matches": [],
        }
        seen_codes = set()
        for row in source_rows:
            source_code = str(row["code_id"] or "").strip()
            normalized = metadata_engine.extract_jav_code(
                source_code, allow_generic_fallback=False
            )
            if not normalized or normalized != source_code.upper():
                result["invalid_codes"] += 1
                continue
            if normalized in seen_codes:
                result["invalid_codes"] += 1
                continue
            seen_codes.add(normalized)
            result["valid_jav_codes"] += 1
            item_id = identifiers.get(normalized)
            if item_id is None:
                result["unmatched_codes"].append(normalized)
                continue
            result["matched_items"] += 1
            try:
                if not str(row["fetched_at"] or "").strip():
                    raise ValueError("missing observation time")
                datetime.fromisoformat(str(row["fetched_at"]).replace("Z", "+00:00"))
            except (TypeError, ValueError):
                result["invalid_source_timestamps"] += 1
                result["matches"].append(
                    {
                        "code_id": normalized,
                        "catalog_item_id": item_id,
                        "source_timestamp_valid": False,
                        "cover_candidate": False,
                    }
                )
                continue

            field_map = {
                "title": "title",
                "release_date": "release_date",
                "year": "year",
                "runtime": "runtime",
                "studio": "studio",
                "director": "director",
                "actresses": "actresses_json",
                "genres": "genres_json",
                "rating": "rating",
            }
            for output_field, source_field in field_map.items():
                status = _field_status(row, source_field)
                result["field_counts"][output_field][status] += 1
            cover_candidate = bool(str(row["poster_url"] or "").strip())
            if cover_candidate:
                result["cover_candidate_count"] += 1
            result["matches"].append(
                {
                    "code_id": normalized,
                    "catalog_item_id": item_id,
                    "source_timestamp_valid": True,
                    "cover_candidate": cover_candidate,
                }
            )
        return result
    finally:
        conn.close()
