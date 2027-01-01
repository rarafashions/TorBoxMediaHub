"""Read-only Phase 5 reconciliation for existing JAV Local metadata."""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict

import database_manager as db
import metadata_engine


_SCALAR_LIMIT = 500
_LIST_LIMIT = 50
_LIST_ITEM_LIMIT = 200
_FIELD_SOURCE_MAP = {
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


def _normalized_field_value(row: sqlite3.Row, field: str) -> tuple[str | None, str]:
    value = row[field]
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, "missing"
    if field in ("title", "studio", "director"):
        cleaned = _clean_scalar(value)
        return (cleaned, "valid") if cleaned else (None, "invalid")
    if field == "release_date":
        raw = _clean_scalar(value)
        if not raw:
            return None, "invalid"
        try:
            parsed = date.fromisoformat(raw)
        except ValueError:
            return None, "invalid"
        return (raw, "valid") if parsed.isoformat() == raw else (None, "invalid")
    if field == "year":
        if isinstance(value, bool) or (isinstance(value, float) and not value.is_integer()):
            return None, "invalid"
        if isinstance(value, str) and not re.fullmatch(r"\+?\d{1,4}", value.strip()):
            return None, "invalid"
        try:
            year = int(value)
        except (TypeError, ValueError, OverflowError):
            return None, "invalid"
        return (str(year), "valid") if 1888 <= year <= datetime.now().year + 2 else (None, "invalid")
    if field == "runtime":
        if isinstance(value, bool) or (isinstance(value, float) and not value.is_integer()):
            return None, "invalid"
        if isinstance(value, str) and not re.fullmatch(r"\+?\d{1,5}", value.strip()):
            return None, "invalid"
        try:
            runtime = int(value)
        except (TypeError, ValueError, OverflowError):
            return None, "invalid"
        if runtime > 0:
            return str(runtime), "valid"
        return (None, "missing") if runtime == 0 else (None, "invalid")
    if field in ("actresses_json", "genres_json"):
        try:
            parsed = json.loads(value) if isinstance(value, str) else value
        except (TypeError, ValueError):
            return None, "invalid"
        if not isinstance(parsed, list):
            return None, "invalid"
        unique = []
        seen = set()
        for item in parsed:
            cleaned = _clean_scalar(item)
            if not cleaned:
                return None, "invalid"
            key = cleaned.casefold()
            if key not in seen:
                seen.add(key)
                unique.append(cleaned)
        if not unique:
            return None, "missing"
        if len(unique) > _LIST_LIMIT or any(len(item) > _LIST_ITEM_LIMIT for item in unique):
            return None, "invalid"
        normalized = json.dumps(unique, ensure_ascii=False, separators=(",", ":"))
        if len(normalized) > 8000:
            return None, "invalid"
        return normalized, "valid"
    if field == "rating":
        try:
            rating = float(value)
        except (TypeError, ValueError, OverflowError):
            return None, "invalid"
        if not math.isfinite(rating):
            return None, "invalid"
        return (format(rating, ".15g"), "valid") if rating != 0 else (None, "missing")
    return None, "invalid"


def _source_observed_at(value: Any) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def _timestamp_sort_key(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _normalized_jav_code(value: Any) -> str | None:
    source_code = str(value or "").strip()
    normalized = metadata_engine.extract_jav_code(
        source_code, allow_generic_fallback=False
    )
    return normalized if normalized and normalized == source_code.upper() else None


def _rejected_jav_code_shape(value: Any) -> str:
    """Return a coarse, non-identifying shape label for parser-rejected source values."""
    source_code = str(value or "").strip()
    if not source_code:
        return "blank"
    if len(source_code) > 32:
        return "over_32_chars"
    if re.fullmatch(r"[A-Za-z]{1,16}[-_ ]?[0-9]{1,12}", source_code):
        return "production_like_parser_rejected"
    if re.search(r"\s", source_code):
        return "contains_whitespace"
    if "_" in source_code:
        return "contains_underscore"
    if not re.search(r"[0-9]", source_code):
        return "no_digits"
    if not re.search(r"[A-Za-z]", source_code):
        return "no_letters"
    if source_code.count("-") > 1:
        return "multiple_hyphens"
    if re.search(r"[^A-Za-z0-9-]", source_code):
        return "other_punctuation"
    return "other_alphanumeric_shape"


def _catalog_jav_identifiers(conn: sqlite3.Connection) -> dict[str, int]:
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
    return identifiers


def _source_rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT code_id, title, release_date, year, runtime, studio, director,
                  actresses_json, genres_json, rating, poster_url, fetched_at
             FROM jav_local_catalog ORDER BY code_id"""
    ).fetchall()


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

        identifiers = _catalog_jav_identifiers(conn)
        source_rows = _source_rows(conn)
        catalog_items_total = conn.execute("SELECT COUNT(*) FROM catalog_items").fetchone()[0]
        catalog_identifiers_total = conn.execute(
            "SELECT COUNT(*) FROM catalog_identifiers"
        ).fetchone()[0]
        jav_catalog_item_count = conn.execute(
            "SELECT COUNT(*) FROM catalog_items WHERE domain='jav' AND media_type='release'"
        ).fetchone()[0]
        jav_code_identifier_count = conn.execute(
            "SELECT COUNT(*) FROM catalog_identifiers WHERE namespace='jav_code'"
        ).fetchone()[0]
        result = {
            "ok": True,
            "catalog_items_total": catalog_items_total,
            "catalog_identifiers_total": catalog_identifiers_total,
            "jav_catalog_item_count": jav_catalog_item_count,
            "jav_code_identifier_count": jav_code_identifier_count,
            "identity_seeded": bool(jav_catalog_item_count or jav_code_identifier_count),
            "source_rows": len(source_rows),
            "valid_jav_codes": 0,
            "matched_items": 0,
            "unmatched_codes": [],
            "invalid_codes": 0,
            "invalid_code_reasons": {
                "no_strict_production_code": 0,
                "noncanonical_storage": 0,
                "duplicate_normalized_code": 0,
            },
            "rejected_code_shapes": {},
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
            normalized = _normalized_jav_code(row["code_id"])
            source_code = str(row["code_id"] or "").strip()
            if not normalized:
                result["invalid_codes"] += 1
                strict_result = metadata_engine.extract_jav_code(
                    source_code, allow_generic_fallback=False
                )
                reason = "noncanonical_storage" if strict_result else "no_strict_production_code"
                result["invalid_code_reasons"][reason] += 1
                if not strict_result:
                    shape = _rejected_jav_code_shape(source_code)
                    result["rejected_code_shapes"][shape] = (
                        result["rejected_code_shapes"].get(shape, 0) + 1
                    )
                continue
            if normalized in seen_codes:
                result["invalid_codes"] += 1
                result["invalid_code_reasons"]["duplicate_normalized_code"] += 1
                continue
            seen_codes.add(normalized)
            result["valid_jav_codes"] += 1
            item_id = identifiers.get(normalized)
            if item_id is None:
                result["unmatched_codes"].append(normalized)
                continue
            result["matched_items"] += 1
            observed_at = _source_observed_at(row["fetched_at"])
            if observed_at is None:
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

            for output_field, source_field in _FIELD_SOURCE_MAP.items():
                _normalized, status = _normalized_field_value(row, source_field)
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


def populate_jav_local_catalog_observations(
    conn: sqlite3.Connection, *, recorded_at: str | None = None
) -> Dict[str, Any]:
    """Persist validated existing JAV Local claims for exact existing catalog identities.

    Callers must pass a writable connection explicitly. This function is not registered as a
    route/task/startup hook and performs no provider, network, DNS, file, or Library operations.
    """
    when_recorded = recorded_at or datetime.now().isoformat(timespec="seconds")
    if _source_observed_at(when_recorded) is None:
        raise ValueError("recorded_at must be a valid ISO timestamp.")
    savepoint = "tbh_phase5_jav_local_population"
    conn.execute(f"SAVEPOINT {savepoint}")
    try:
        identifiers = _catalog_jav_identifiers(conn)
        rows = _source_rows(conn)
        report: Dict[str, Any] = {
            "ok": True,
            "source_rows": len(rows),
            "matched_items": 0,
            "unmatched_codes": [],
            "invalid_codes": 0,
            "invalid_source_timestamps": 0,
            "observations_inserted": 0,
            "observations_refreshed": 0,
            "observations_unchanged": 0,
            "invalid_fields": 0,
            "missing_fields": 0,
            "cover_candidates_inserted": 0,
            "cover_candidates_existing": 0,
        }
        seen_codes = set()
        for row in rows:
            code_id = _normalized_jav_code(row["code_id"])
            if not code_id or code_id in seen_codes:
                report["invalid_codes"] += 1
                continue
            seen_codes.add(code_id)
            item_id = identifiers.get(code_id)
            if item_id is None:
                report["unmatched_codes"].append(code_id)
                continue
            report["matched_items"] += 1
            observed = _source_observed_at(row["fetched_at"])
            if observed is None:
                report["invalid_source_timestamps"] += 1
                continue
            observed_text = observed.isoformat(timespec="seconds")

            for field_key, source_field in _FIELD_SOURCE_MAP.items():
                normalized_value, status = _normalized_field_value(row, source_field)
                if status == "missing":
                    report["missing_fields"] += 1
                    continue
                if status == "invalid" or normalized_value is None:
                    report["invalid_fields"] += 1
                    continue
                value_hash = hashlib.sha256(normalized_value.encode("utf-8")).hexdigest()
                existing = conn.execute(
                    """SELECT id, last_observed_at FROM catalog_metadata_observations
                        WHERE catalog_item_id = ? AND field_key = ? AND provider_key = 'javword_local'
                          AND value_hash = ?""",
                    (item_id, field_key, value_hash),
                ).fetchone()
                if existing is None:
                    conn.execute(
                        """INSERT INTO catalog_metadata_observations
                           (catalog_item_id, field_key, provider_key, normalized_value, value_hash,
                            first_observed_at, last_observed_at, recorded_at)
                           VALUES (?, ?, 'javword_local', ?, ?, ?, ?, ?)""",
                        (item_id, field_key, normalized_value, value_hash, observed_text, observed_text, when_recorded),
                    )
                    report["observations_inserted"] += 1
                else:
                    previous = _source_observed_at(existing["last_observed_at"])
                    observation_is_newer = previous is None or (
                        _timestamp_sort_key(observed) > _timestamp_sort_key(previous)
                    )
                    if observation_is_newer:
                        conn.execute(
                            "UPDATE catalog_metadata_observations SET last_observed_at = ? WHERE id = ?",
                            (observed_text, existing["id"]),
                        )
                        report["observations_refreshed"] += 1
                    else:
                        report["observations_unchanged"] += 1

            if str(row["poster_url"] or "").strip():
                before = conn.total_changes
                conn.execute(
                    """INSERT OR IGNORE INTO catalog_assets
                       (catalog_item_id, asset_kind, provider_key, reference_kind, reference_value,
                        state, created_at, updated_at)
                       VALUES (?, 'cover', 'javword_local', 'local_catalog_code', ?, 'candidate', ?, ?)""",
                    (item_id, code_id, when_recorded, when_recorded),
                )
                if conn.total_changes > before:
                    report["cover_candidates_inserted"] += 1
                else:
                    report["cover_candidates_existing"] += 1

        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        return report
    except Exception:
        try:
            conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        except Exception:
            pass
        raise
