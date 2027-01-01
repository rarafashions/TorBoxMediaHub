"""Explicit JAV identity seed dry-run/apply service for the local-first catalog.

This module has no route, task, startup, scheduler, CLI, provider, network, or Library hooks.
Live database execution is separately gated; tests use disposable databases only.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any, Dict

import metadata_engine
from local_first_catalog_phase5 import _normalized_jav_code, _read_only_connection


_IDENTITY_NAMESPACE = "jav_code"
_BATCH_SAVEPOINT = "tbh_jav_identity_seed_batch"


def _tables_available(conn: sqlite3.Connection) -> bool:
    names = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name IN ('jav_local_catalog','catalog_items','catalog_identifiers')"
        )
    }
    return names == {"jav_local_catalog", "catalog_items", "catalog_identifiers"}


def _source_rows(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    cursor = conn.execute(
        "SELECT code_id, title FROM jav_local_catalog ORDER BY code_id"
    )
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _catalog_state(conn: sqlite3.Connection) -> Dict[str, Any]:
    catalog_items_total = conn.execute("SELECT COUNT(*) FROM catalog_items").fetchone()[0]
    catalog_identifiers_total = conn.execute("SELECT COUNT(*) FROM catalog_identifiers").fetchone()[0]
    jav_catalog_item_count = conn.execute(
        "SELECT COUNT(*) FROM catalog_items WHERE domain='jav' AND media_type='release'"
    ).fetchone()[0]
    jav_code_identifier_count = conn.execute(
        "SELECT COUNT(*) FROM catalog_identifiers WHERE namespace=?", (_IDENTITY_NAMESPACE,)
    ).fetchone()[0]
    return {
        "catalog_items_total": catalog_items_total,
        "catalog_identifiers_total": catalog_identifiers_total,
        "jav_catalog_item_count": jav_catalog_item_count,
        "jav_code_identifier_count": jav_code_identifier_count,
        "identity_seeded": bool(jav_catalog_item_count or jav_code_identifier_count),
    }


def _identity_status(conn: sqlite3.Connection, code: str) -> str:
    rows = conn.execute(
        """SELECT ident.catalog_item_id, ci.domain, ci.media_type
             FROM catalog_identifiers ident
             LEFT JOIN catalog_items ci ON ci.id = ident.catalog_item_id
            WHERE ident.namespace=? AND ident.value=?
            ORDER BY ident.id""",
        (_IDENTITY_NAMESPACE, code),
    ).fetchall()
    if not rows:
        return "would_create"
    if len(rows) != 1:
        return "conflict_multiple_targets"
    if rows[0][1] != "jav" or rows[0][2] != "release":
        return "conflict_wrong_domain_or_type"
    return "existing"


def _classify_sources(
    conn: sqlite3.Connection, rows: list[dict[str, Any]]
) -> tuple[Dict[str, Any], list[tuple[str, str]]]:
    report: Dict[str, Any] = {
        "ok": True,
        "source_rows_scanned": len(rows),
        "strict_valid_rows": 0,
        "distinct_canonical_codes": 0,
        "skipped_invalid_codes": 0,
        "skipped_reasons": {
            "no_strict_production_code": 0,
            "noncanonical_storage": 0,
        },
        "duplicates": 0,
        "would_create": 0,
        "existing": 0,
        "conflicts": 0,
        "conflict_reasons": {
            "multiple_identifier_targets": 0,
            "wrong_domain_or_type": 0,
        },
        "failed": 0,
    }
    accepted: list[tuple[str, str]] = []
    seen: set[str] = set()
    for row in rows:
        raw_code = str(row["code_id"] or "").strip()
        code = _normalized_jav_code(raw_code)
        if not code:
            strict_result = metadata_engine.extract_jav_code(
                raw_code, allow_generic_fallback=False
            )
            reason = "noncanonical_storage" if strict_result else "no_strict_production_code"
            report["skipped_invalid_codes"] += 1
            report["skipped_reasons"][reason] += 1
            continue
        report["strict_valid_rows"] += 1
        if code in seen:
            report["duplicates"] += 1
            continue
        seen.add(code)
        title = str(row["title"] or "").strip()
        accepted.append((code, title or code))
        status = _identity_status(conn, code)
        if status == "would_create":
            report["would_create"] += 1
        elif status == "existing":
            report["existing"] += 1
        else:
            report["conflicts"] += 1
            reason = (
                "multiple_identifier_targets"
                if status == "conflict_multiple_targets"
                else "wrong_domain_or_type"
            )
            report["conflict_reasons"][reason] += 1
    report["distinct_canonical_codes"] = len(seen)
    return report, accepted


def run_jav_local_catalog_identity_seed_dry_run(
    database_path: str | None = None,
) -> Dict[str, Any]:
    """Classify seed candidates using a read-only connection; report counts only."""
    conn = _read_only_connection(database_path)
    try:
        if not _tables_available(conn):
            return {"ok": False, "error": "Required local catalog tables are unavailable."}
        rows = _source_rows(conn)
        report, _accepted = _classify_sources(conn, rows)
        report.update(_catalog_state(conn))
        report["read_only"] = True
        report["writes"] = 0
        return report
    finally:
        conn.close()


def apply_jav_local_catalog_identity_seed(
    conn: sqlite3.Connection, *, recorded_at: str | None = None
) -> Dict[str, Any]:
    """Explicitly seed missing strict JAV identities on a caller-supplied DB connection.

    The caller must use a disposable DB unless a separate live-write gate is approved.
    Existing identifiers and catalog items are never changed or merged.
    """
    if conn.execute("PRAGMA query_only").fetchone()[0]:
        raise ValueError("Identity seed apply requires a writable connection.")
    if not _tables_available(conn):
        return {"ok": False, "error": "Required local catalog tables are unavailable."}
    now = recorded_at or datetime.now().isoformat(timespec="seconds")
    savepoint = _BATCH_SAVEPOINT
    conn.execute(f"SAVEPOINT {savepoint}")
    try:
        rows = _source_rows(conn)
        report, accepted = _classify_sources(conn, rows)
        report["planned_create"] = report["would_create"]
        report["created"] = 0
        for code, title in accepted:
            status = _identity_status(conn, code)
            if status != "would_create":
                continue
            item_savepoint = "tbh_jav_identity_seed_item"
            conn.execute(f"SAVEPOINT {item_savepoint}")
            try:
                cursor = conn.execute(
                    """INSERT INTO catalog_items
                       (domain, media_type, canonical_title, created_at, updated_at)
                       VALUES ('jav', 'release', ?, ?, ?)""",
                    (title, now, now),
                )
                item_id = cursor.lastrowid
                conn.execute(
                    """INSERT INTO catalog_identifiers
                       (catalog_item_id, namespace, value, is_primary, created_at)
                       VALUES (?, 'jav_code', ?, 1, ?)""",
                    (item_id, code, now),
                )
                conn.execute(f"RELEASE SAVEPOINT {item_savepoint}")
                report["created"] += 1
            except sqlite3.Error:
                conn.execute(f"ROLLBACK TO SAVEPOINT {item_savepoint}")
                conn.execute(f"RELEASE SAVEPOINT {item_savepoint}")
                # Recheck to distinguish a concurrent/existing identity from an insert failure.
                status_after_failure = _identity_status(conn, code)
                if status_after_failure == "existing":
                    report["existing"] += 1
                    report["would_create"] -= 1
                elif status_after_failure.startswith("conflict_"):
                    report["conflicts"] += 1
                    reason = (
                        "multiple_identifier_targets"
                        if status_after_failure == "conflict_multiple_targets"
                        else "wrong_domain_or_type"
                    )
                    report["conflict_reasons"][reason] += 1
                else:
                    report["failed"] += 1
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        report["would_create"] = 0
        report["ok"] = report["failed"] == 0
        report.update(_catalog_state(conn))
        report["read_only"] = False
        report["writes"] = report["created"] * 2
        return report
    except Exception:
        conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        raise
