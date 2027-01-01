"""Dedicated Smart App SQLite database (smart_app.db) for News, Curated Picks, and Keywords."""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import sqlite3
from datetime import datetime
from typing import Any, Dict, Iterator, List, Optional

import database_manager as db

PHASE4_SMART_MIGRATION_VERSION = 6
TORBOX_CACHE_SCOPE_NAME = "torbox"
TORBOX_CACHE_SCOPE_PREFIX = "torbox_"


class SmartDbMigrationError(RuntimeError):
    """A Smart DB migration could not obtain its required verified backup."""


def get_smart_db_path() -> str:
    """Resolve smart_app.db inside the active database directory (supports TBH_DATA_DIR & tests)."""
    os.makedirs(db.DB_DIR, exist_ok=True)
    return os.path.join(db.DB_DIR, "smart_app.db")


@contextlib.contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(get_smart_db_path(), timeout=30.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=15000")
        conn.execute("PRAGMA foreign_keys=ON")
        yield conn
    finally:
        conn.close()


def _safe_json_loads(raw: Any, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def escape_like(value: Any) -> str:
    """Escape LIKE wildcards so a literal user query cannot match every row."""
    text = str(value or "")
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _like_contains(value: Any) -> str:
    return f"%{escape_like(value)}%"


def _meta_set(conn: sqlite3.Connection, key: str, value: str) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    conn.execute(
        """INSERT INTO smart_meta (key, value, updated_at) VALUES (?, ?, ?)
           ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
        (str(key), str(value), now),
    )


def get_meta(key: str, default: str = "") -> str:
    init_smart_db()
    with get_connection() as conn:
        row = conn.execute("SELECT value FROM smart_meta WHERE key = ?", (str(key),)).fetchone()
    return str(row["value"]) if row else str(default)


def set_meta(key: str, value: str, *, conn: Optional[sqlite3.Connection] = None) -> None:
    init_smart_db()
    own = conn is None
    ctx = get_connection() if own else contextlib.nullcontext(conn)
    with ctx as active:
        _meta_set(active, key, value)
        if own:
            active.commit()


def init_smart_db() -> None:
    """Create Smart App tables if they do not exist."""
    _ensure_phase4_migration_backup()
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS smart_sources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_key TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                category TEXT NOT NULL CHECK(category IN ('general', 'adult')),
                base_url TEXT NOT NULL,
                source_type TEXT NOT NULL DEFAULT 'editorial',
                description TEXT DEFAULT '',
                enabled INTEGER DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS smart_news_articles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                article_key TEXT UNIQUE NOT NULL,
                category TEXT NOT NULL CHECK(category IN ('general', 'adult')),
                article_type TEXT NOT NULL DEFAULT 'recommendation',
                title TEXT NOT NULL,
                subtitle TEXT DEFAULT '',
                summary TEXT DEFAULT '',
                body_text TEXT DEFAULT '',
                source_name TEXT DEFAULT '',
                source_url TEXT DEFAULT '',
                cover_url TEXT DEFAULT '',
                badge_label TEXT DEFAULT '',
                published_at TEXT DEFAULT '',
                featured INTEGER DEFAULT 0,
                tags_json TEXT DEFAULT '[]',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS smart_curated_picks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                pick_key TEXT UNIQUE NOT NULL,
                category TEXT NOT NULL CHECK(category IN ('general', 'adult')),
                article_id INTEGER REFERENCES smart_news_articles(id) ON DELETE SET NULL,
                title TEXT NOT NULL,
                year INTEGER,
                score_label TEXT DEFAULT '',
                award_status TEXT DEFAULT '',
                genres_json TEXT DEFAULT '[]',
                keywords_json TEXT DEFAULT '[]',
                poster_url TEXT DEFAULT '',
                source_name TEXT DEFAULT '',
                source_url TEXT DEFAULT '',
                rank_order INTEGER DEFAULT 0,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS smart_keywords (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                keyword_key TEXT UNIQUE NOT NULL,
                category TEXT NOT NULL CHECK(category IN ('general', 'adult')),
                intent_group TEXT NOT NULL DEFAULT 'mood',
                label TEXT NOT NULL,
                search_query TEXT NOT NULL,
                popularity_score INTEGER DEFAULT 50,
                source_hint TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS smart_sync_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL,
                status TEXT NOT NULL,
                sources_checked INTEGER DEFAULT 0,
                articles_upserted INTEGER DEFAULT 0,
                picks_upserted INTEGER DEFAULT 0,
                note TEXT DEFAULT '',
                started_at TEXT NOT NULL,
                finished_at TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS user_behavior_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL CHECK(category IN ('general', 'adult')),
                event_type TEXT NOT NULL,
                target_key TEXT NOT NULL DEFAULT '',
                label TEXT DEFAULT '',
                metadata_json TEXT DEFAULT '{}',
                weight REAL DEFAULT 1.0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS user_taste_profile (
                category TEXT PRIMARY KEY CHECK(category IN ('general', 'adult')),
                profile_json TEXT NOT NULL DEFAULT '{}',
                summary_text TEXT DEFAULT '',
                signals_count INTEGER DEFAULT 0,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS smart_scrape_cache (
                cache_key TEXT PRIMARY KEY,
                category TEXT NOT NULL CHECK(category IN ('general', 'adult')),
                source_name TEXT NOT NULL DEFAULT '',
                payload_json TEXT NOT NULL DEFAULT '{}',
                scraper_tier TEXT NOT NULL DEFAULT 'tier1',
                status TEXT NOT NULL DEFAULT 'ok',
                expires_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS smart_topic_watches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                watch_key TEXT UNIQUE NOT NULL,
                category TEXT NOT NULL CHECK(category IN ('general', 'adult')),
                label TEXT NOT NULL,
                prompt TEXT NOT NULL,
                plan_json TEXT NOT NULL DEFAULT '{}',
                seen_titles_json TEXT NOT NULL DEFAULT '[]',
                last_count INTEGER DEFAULT 0,
                new_count INTEGER DEFAULT 0,
                new_titles_json TEXT NOT NULL DEFAULT '[]',
                last_checked_at TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS download_sources (
                source_id TEXT PRIMARY KEY,
                category TEXT NOT NULL,
                provider_key TEXT NOT NULL,
                source_kind TEXT NOT NULL CHECK(source_kind IN ('torrent', 'nzb')),
                identity_kind TEXT NOT NULL DEFAULT '',
                release_identity TEXT NOT NULL DEFAULT '',
                display_title TEXT NOT NULL DEFAULT '',
                size_bytes INTEGER,
                provider_indexer TEXT NOT NULL DEFAULT '',
                historical_only INTEGER NOT NULL DEFAULT 0,
                first_observed_at TEXT NOT NULL,
                last_observed_at TEXT NOT NULL,
                availability_state TEXT NOT NULL DEFAULT 'unknown'
                    CHECK(availability_state IN ('unknown', 'cached', 'uncached', 'present')),
                availability_checked_at TEXT NOT NULL DEFAULT '',
                availability_message TEXT NOT NULL DEFAULT '',
                last_check_outcome TEXT NOT NULL DEFAULT '',
                last_check_at TEXT NOT NULL DEFAULT '',
                last_check_message TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_smart_articles_cat ON smart_news_articles(category, featured DESC, published_at DESC);
            CREATE INDEX IF NOT EXISTS idx_smart_picks_cat ON smart_curated_picks(category, rank_order ASC);
            CREATE INDEX IF NOT EXISTS idx_smart_keywords_cat ON smart_keywords(category, popularity_score DESC);
            CREATE INDEX IF NOT EXISTS idx_behavior_cat_time ON user_behavior_events(category, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_download_sources_cat_observed
                ON download_sources(category, last_observed_at);
            CREATE INDEX IF NOT EXISTS idx_download_sources_identity
                ON download_sources(category, identity_kind, release_identity);

            CREATE TABLE IF NOT EXISTS download_source_links (
                source_id TEXT NOT NULL,
                category TEXT NOT NULL,
                association_scope TEXT NOT NULL,
                association_key TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (source_id, category, association_scope, association_key)
            );
            CREATE INDEX IF NOT EXISTS idx_download_source_links_lookup
                ON download_source_links(category, association_scope, association_key);

            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS smart_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );
            """
        )
        _apply_smart_migrations(conn)
        conn.commit()


def _apply_smart_migrations(conn: sqlite3.Connection) -> None:
    """Record applied Smart App schema versions idempotently."""
    now = datetime.now().isoformat(timespec="seconds")
    migrations = [
        (1, "smart_app_initial"),
        (2, "smart_app_pruning_indexes"),
        (3, "smart_topic_watches_new_titles"),
        (4, "download_sources"),
        (5, "smart_news_feeder_results"),
        (PHASE4_SMART_MIGRATION_VERSION, "operational_account_cache_scope"),
    ]
    applied = {
        int(row[0])
        for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
    }
    if 2 not in applied:
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_smart_picks_cat_updated "
            "ON smart_curated_picks(category, updated_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_smart_scrape_cache_expires "
            "ON smart_scrape_cache(expires_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_smart_sync_runs_cat_finished "
            "ON smart_sync_runs(category, finished_at)"
        )
    if 3 not in applied:
        cols = {
            str(r[1])
            for r in conn.execute("PRAGMA table_info(smart_topic_watches)").fetchall()
        }
        if "new_titles_json" not in cols:
            conn.execute(
                "ALTER TABLE smart_topic_watches ADD COLUMN new_titles_json TEXT NOT NULL DEFAULT '[]'"
            )
    if 4 not in applied:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS download_sources (
                source_id TEXT PRIMARY KEY,
                category TEXT NOT NULL,
                provider_key TEXT NOT NULL,
                source_kind TEXT NOT NULL CHECK(source_kind IN ('torrent', 'nzb')),
                identity_kind TEXT NOT NULL DEFAULT '',
                release_identity TEXT NOT NULL DEFAULT '',
                display_title TEXT NOT NULL DEFAULT '',
                size_bytes INTEGER,
                provider_indexer TEXT NOT NULL DEFAULT '',
                historical_only INTEGER NOT NULL DEFAULT 0,
                first_observed_at TEXT NOT NULL,
                last_observed_at TEXT NOT NULL,
                availability_state TEXT NOT NULL DEFAULT 'unknown'
                    CHECK(availability_state IN ('unknown', 'cached', 'uncached', 'present')),
                availability_checked_at TEXT NOT NULL DEFAULT '',
                availability_message TEXT NOT NULL DEFAULT '',
                last_check_outcome TEXT NOT NULL DEFAULT '',
                last_check_at TEXT NOT NULL DEFAULT '',
                last_check_message TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_download_sources_cat_observed "
            "ON download_sources(category, last_observed_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_download_sources_identity "
            "ON download_sources(category, identity_kind, release_identity)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS download_source_links (
                source_id TEXT NOT NULL,
                category TEXT NOT NULL,
                association_scope TEXT NOT NULL,
                association_key TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (source_id, category, association_scope, association_key)
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_download_source_links_lookup "
            "ON download_source_links(category, association_scope, association_key)"
        )
    if 5 not in applied:
        cols = {
            str(r[1])
            for r in conn.execute("PRAGMA table_info(smart_sync_runs)").fetchall()
        }
        if "feeder_results_json" not in cols:
            conn.execute(
                "ALTER TABLE smart_sync_runs ADD COLUMN "
                "feeder_results_json TEXT NOT NULL DEFAULT '[]'"
            )
    if PHASE4_SMART_MIGRATION_VERSION not in applied:
        # A new opaque generation, never derived from the TorBox credential.
        scope_id = _new_cache_scope_id()
        conn.execute(
            """CREATE TABLE IF NOT EXISTS operational_account_scopes (
                 scope_name TEXT PRIMARY KEY,
                 scope_id TEXT NOT NULL UNIQUE,
                 created_at TEXT NOT NULL,
                 rotated_at TEXT NOT NULL DEFAULT '',
                 rotation_reason TEXT NOT NULL DEFAULT ''
               )"""
        )
        conn.execute(
            """INSERT OR IGNORE INTO operational_account_scopes
                 (scope_name, scope_id, created_at, rotated_at, rotation_reason)
               VALUES (?, ?, ?, '', '')""",
            (TORBOX_CACHE_SCOPE_NAME, scope_id, now),
        )
        active_scope = read_torbox_cache_scope(conn) or scope_id
        source_columns = {
            str(row[1])
            for row in conn.execute("PRAGMA table_info(download_sources)").fetchall()
        }
        if "availability_scope_id" not in source_columns:
            conn.execute(
                "ALTER TABLE download_sources ADD COLUMN "
                "availability_scope_id TEXT NOT NULL DEFAULT ''"
            )
        # Previous-generation and legacy verdicts are not current. Indexer
        # presence (present) is not a TorBox cache verdict and is preserved.
        conn.execute(
            """UPDATE download_sources SET
                 availability_scope_id = ?,
                 availability_state = CASE
                   WHEN availability_state IN ('cached', 'uncached') THEN 'unknown'
                   ELSE availability_state END,
                 availability_checked_at = CASE
                   WHEN availability_state IN ('cached', 'uncached') THEN ''
                   ELSE availability_checked_at END,
                 availability_message = CASE
                   WHEN availability_state IN ('cached', 'uncached') THEN ''
                   ELSE availability_message END
               WHERE availability_scope_id = '' OR availability_scope_id <> ?""",
            (active_scope, active_scope),
        )
    for version, name in migrations:
        if version in applied:
            continue
        conn.execute(
            "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
            (version, name, now),
        )
    current = int(conn.execute("PRAGMA user_version").fetchone()[0] or 0)
    target = max(current, migrations[-1][0])
    if target != current:
        conn.execute(f"PRAGMA user_version = {int(target)}")


def _new_cache_scope_id() -> str:
    return TORBOX_CACHE_SCOPE_PREFIX + secrets.token_hex(16)


def read_torbox_cache_scope(conn: sqlite3.Connection) -> str:
    """Read the active opaque TorBox cache generation without migrating."""
    try:
        row = conn.execute(
            "SELECT scope_id FROM operational_account_scopes WHERE scope_name = ?",
            (TORBOX_CACHE_SCOPE_NAME,),
        ).fetchone()
    except sqlite3.Error:
        return ""
    if not row:
        return ""
    return str(row[0] if isinstance(row, (tuple, list)) else row["scope_id"] or "")


def get_or_create_torbox_cache_scope(conn: Optional[sqlite3.Connection] = None) -> str:
    """Return the active scope, creating a fresh generation only at a write boundary."""
    if conn is None:
        init_smart_db()
        with get_connection() as active:
            scope_id = get_or_create_torbox_cache_scope(active)
            active.commit()
            return scope_id
    now = datetime.now().isoformat(timespec="seconds")
    current = read_torbox_cache_scope(conn)
    if current:
        return current
    existing = conn.execute(
        "SELECT 1 FROM operational_account_scopes WHERE scope_name = ?",
        (TORBOX_CACHE_SCOPE_NAME,),
    ).fetchone()
    scope_id = _new_cache_scope_id()
    if existing:
        conn.execute(
            "UPDATE operational_account_scopes SET scope_id = ?, rotated_at = ?, "
            "rotation_reason = ? WHERE scope_name = ?",
            (scope_id, now, "scope_missing", TORBOX_CACHE_SCOPE_NAME),
        )
    else:
        conn.execute(
            "INSERT INTO operational_account_scopes "
            "(scope_name, scope_id, created_at, rotated_at, rotation_reason) "
            "VALUES (?, ?, ?, ?, ?)",
            (TORBOX_CACHE_SCOPE_NAME, scope_id, now, now, "scope_missing"),
        )
    return scope_id


def rotate_torbox_cache_scope(
    reason: str = "torbox_credential_changed",
    *,
    conn: Optional[sqlite3.Connection] = None,
) -> str:
    """Install a new opaque generation and invalidate every old cache verdict.

    Callers must run this when the TorBox credential changes. No key material,
    digest, or reversible value is stored; the new id is random.
    """
    if conn is None:
        init_smart_db()
        with get_connection() as active:
            scope_id = rotate_torbox_cache_scope(reason, conn=active)
            active.commit()
            return scope_id
    current = read_torbox_cache_scope(conn)
    new_scope = _new_cache_scope_id()
    while new_scope == current:
        new_scope = _new_cache_scope_id()
    now = datetime.now().isoformat(timespec="seconds")
    if current:
        conn.execute(
            "UPDATE operational_account_scopes SET scope_id = ?, rotated_at = ?, "
            "rotation_reason = ? WHERE scope_name = ?",
            (new_scope, now, str(reason or "")[:120], TORBOX_CACHE_SCOPE_NAME),
        )
    else:
        conn.execute(
            "INSERT INTO operational_account_scopes "
            "(scope_name, scope_id, created_at, rotated_at, rotation_reason) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(scope_name) DO UPDATE SET scope_id = excluded.scope_id, "
            "rotated_at = excluded.rotated_at, rotation_reason = excluded.rotation_reason",
            (TORBOX_CACHE_SCOPE_NAME, new_scope, now, now, str(reason or "")[:120]),
        )
    # Cache verdicts and their check diagnostics belong to the old credential
    # generation. Presence (NZB/indexer) is not a credential-scoped verdict.
    conn.execute(
        """UPDATE download_sources SET
             availability_scope_id = ?,
             availability_state = CASE
               WHEN availability_state IN ('cached', 'uncached') THEN 'unknown'
               ELSE availability_state END,
             availability_checked_at = CASE
               WHEN availability_state IN ('cached', 'uncached') THEN ''
               ELSE availability_checked_at END,
             availability_message = CASE
               WHEN availability_state IN ('cached', 'uncached') THEN ''
               ELSE availability_message END,
             last_check_outcome = CASE
               WHEN availability_state IN ('cached', 'uncached') THEN ''
               ELSE last_check_outcome END,
             last_check_at = CASE
               WHEN availability_state IN ('cached', 'uncached') THEN ''
               ELSE last_check_at END,
             last_check_message = CASE
               WHEN availability_state IN ('cached', 'uncached') THEN ''
               ELSE last_check_message END
           WHERE availability_scope_id = '' OR availability_scope_id <> ?""",
        (new_scope, new_scope),
    )
    return new_scope


def _table_row_count(conn: sqlite3.Connection, table: str) -> int:
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone()
    if not exists:
        return 0
    return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] or 0)


def _phase4_migration_backup_needed() -> bool:
    path = get_smart_db_path()
    if not os.path.isfile(path):
        return False
    probe = None
    try:
        probe = sqlite3.connect(path, timeout=30)
        tables = {
            str(row[0])
            for row in probe.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        if "download_sources" not in tables:
            return False
        if "schema_migrations" not in tables:
            return True
        row = probe.execute(
            "SELECT 1 FROM schema_migrations WHERE version = ?",
            (PHASE4_SMART_MIGRATION_VERSION,),
        ).fetchone()
        return row is None
    except sqlite3.Error as exc:
        raise SmartDbMigrationError(
            "Smart DB could not be inspected before its Phase 4 migration."
        ) from exc
    finally:
        if probe is not None:
            probe.close()


def _write_verified_phase4_backup() -> str:
    """Write and verify a consistent pre-migration snapshot; raise on failure."""
    path = get_smart_db_path()
    os.makedirs(db.BACKUP_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    target = os.path.join(
        db.BACKUP_DIR, f"smart_app_backup_pre_phase4_catalog_{stamp}.db"
    )
    counter = 2
    while os.path.exists(target):
        target = os.path.join(
            db.BACKUP_DIR, f"smart_app_backup_pre_phase4_catalog_{stamp}_{counter}.db"
        )
        counter += 1
    source = None
    dest = None
    check = None
    succeeded = False
    try:
        source = sqlite3.connect(path, timeout=30)
        dest = sqlite3.connect(target, timeout=30)
        source.backup(dest)
        source_tables = [
            "download_sources",
            "download_source_links",
            "smart_curated_picks",
        ]
        expected = {table: _table_row_count(source, table) for table in source_tables}
        dest.commit()
        dest.close()
        dest = None
        check = sqlite3.connect(target, timeout=30)
        integrity = check.execute("PRAGMA integrity_check;").fetchone()
        if not integrity or str(integrity[0]).lower() != "ok":
            raise SmartDbMigrationError(
                "Smart DB pre-migration backup failed integrity verification."
            )
        actual = {table: _table_row_count(check, table) for table in source_tables}
        if actual != expected:
            raise SmartDbMigrationError(
                "Smart DB pre-migration backup row counts do not match the source."
            )
        check.close()
        check = None
        succeeded = True
        return target
    except SmartDbMigrationError:
        raise
    except Exception as exc:
        raise SmartDbMigrationError(
            "Smart DB pre-migration backup failed; the Phase 4 migration was not applied."
        ) from exc
    finally:
        for conn in (check, dest, source):
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
        if not succeeded:
            try:
                if os.path.isfile(target):
                    os.remove(target)
            except OSError:
                pass


def _ensure_phase4_migration_backup() -> None:
    """Fail closed if a pre-existing Smart DB needs version 6 but cannot be backed up."""
    if not _phase4_migration_backup_needed():
        return
    try:
        _write_verified_phase4_backup()
    except SmartDbMigrationError:
        raise
    except Exception as exc:
        raise SmartDbMigrationError(
            "Smart DB pre-migration backup failed; the Phase 4 migration was not applied."
        ) from exc


def backup_to(path: str) -> bool:
    """Write a consistent snapshot of smart_app.db to ``path`` using SQLite backup API."""
    init_smart_db()
    target = str(path or "").strip()
    if not target:
        return False
    os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
    with get_connection() as conn:
        dest = sqlite3.connect(target)
        try:
            conn.backup(dest)
        finally:
            dest.close()
    return True


def restore_from(path: str) -> bool:
    """Replace smart_app.db with a verified snapshot from ``path``."""
    src_path = str(path or "").strip()
    if not src_path or not os.path.isfile(src_path):
        return False
    source = None
    try:
        source = sqlite3.connect(src_path, timeout=30)
        integrity = source.execute("PRAGMA integrity_check;").fetchone()
        if not integrity or str(integrity[0]).lower() != "ok":
            return False
        init_smart_db()
        with get_connection() as conn:
            source.backup(conn)
        init_smart_db()
        return True
    except Exception:
        return False
    finally:
        if source is not None:
            try:
                source.close()
            except Exception:
                pass


def erase_private_data() -> Dict[str, int]:
    """Clear user-private News AI data while keeping editorial articles and picks."""
    init_smart_db()
    with get_connection() as conn:
        counts = {
            "behavior_events": conn.execute("DELETE FROM user_behavior_events").rowcount,
            "taste_profiles": conn.execute("DELETE FROM user_taste_profile").rowcount,
            "topic_watches": conn.execute("DELETE FROM smart_topic_watches").rowcount,
            "scrape_cache": conn.execute("DELETE FROM smart_scrape_cache").rowcount,
            "topic_picks": conn.execute(
                "DELETE FROM smart_curated_picks WHERE pick_key LIKE 'topic\\_%' ESCAPE '\\'"
            ).rowcount,
        }
        conn.commit()
    return counts


def prune_smart_data(
    *,
    retention_days: int = 180,
    keep_sync_runs: int = 50,
    keep_topic_picks_days: int = 14,
) -> Dict[str, int]:
    """Remove stale Smart App rows while keeping editorial seed content intact."""
    from datetime import timedelta

    init_smart_db()
    now_dt = datetime.now()
    now = now_dt.isoformat(timespec="seconds")
    events_cutoff = (now_dt - timedelta(days=max(1, int(retention_days)))).isoformat(timespec="seconds")
    picks_cutoff = (now_dt - timedelta(days=max(1, int(keep_topic_picks_days)))).isoformat(timespec="seconds")
    keep_runs = max(1, int(keep_sync_runs))
    with get_connection() as conn:
        counts = {
            "behavior_events": conn.execute(
                "DELETE FROM user_behavior_events WHERE created_at < ?", (events_cutoff,)
            ).rowcount,
            "scrape_cache": conn.execute(
                "DELETE FROM smart_scrape_cache WHERE expires_at != '' AND expires_at < ?", (now,)
            ).rowcount,
            "sync_runs": conn.execute(
                """DELETE FROM smart_sync_runs
                   WHERE id NOT IN (SELECT id FROM smart_sync_runs ORDER BY id DESC LIMIT ?)""",
                (keep_runs,),
            ).rowcount,
            "topic_picks": conn.execute(
                "DELETE FROM smart_curated_picks "
                "WHERE pick_key LIKE 'topic\\_%' ESCAPE '\\' AND updated_at < ?",
                (picks_cutoff,),
            ).rowcount,
        }
        conn.commit()
    return counts


def delete_trending_picks_except(keep_keys: List[str], *, conn: Optional[sqlite3.Connection] = None) -> int:
    """Drop TMDB trending picks that disappeared from the latest live fetch."""
    own = conn is None
    ctx = get_connection() if own else contextlib.nullcontext(conn)
    with ctx as active:
        existing = [
            str(row["pick_key"])
            for row in active.execute(
                "SELECT pick_key FROM smart_curated_picks "
                "WHERE pick_key LIKE 'tmdb\\_trend\\_%' ESCAPE '\\'"
            ).fetchall()
        ]
        keep = {str(k) for k in (keep_keys or [])}
        stale = [key for key in existing if key not in keep]
        for key in stale:
            active.execute("DELETE FROM smart_curated_picks WHERE pick_key = ?", (key,))
        if own:
            active.commit()
        return len(stale)


def upsert_source(source: Dict[str, Any], *, conn: Optional[sqlite3.Connection] = None) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    own = conn is None
    ctx = get_connection() if own else contextlib.nullcontext(conn)
    with ctx as active:
        active.execute(
            """INSERT INTO smart_sources (source_key, name, category, base_url, source_type, description, enabled, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(source_key) DO UPDATE SET
                 name=excluded.name, category=excluded.category, base_url=excluded.base_url,
                 source_type=excluded.source_type, description=excluded.description,
                 enabled=excluded.enabled""",
            (
                source["source_key"],
                source["name"],
                source["category"],
                source["base_url"],
                source.get("source_type", "editorial"),
                source.get("description", ""),
                int(source.get("enabled", 1)),
                now,
            ),
        )
        if own:
            active.commit()


def upsert_article(article: Dict[str, Any], *, conn: Optional[sqlite3.Connection] = None) -> int:
    now = datetime.now().isoformat(timespec="seconds")
    own = conn is None
    ctx = get_connection() if own else contextlib.nullcontext(conn)
    with ctx as active:
        active.execute(
            """INSERT INTO smart_news_articles (
                 article_key, category, article_type, title, subtitle, summary, body_text,
                 source_name, source_url, cover_url, badge_label, published_at, featured, tags_json, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(article_key) DO UPDATE SET
                 category=excluded.category, article_type=excluded.article_type,
                 title=excluded.title, subtitle=excluded.subtitle, summary=excluded.summary,
                 body_text=excluded.body_text, source_name=excluded.source_name,
                 source_url=excluded.source_url,
                 cover_url=COALESCE(NULLIF(excluded.cover_url, ''), smart_news_articles.cover_url),
                 badge_label=excluded.badge_label, published_at=excluded.published_at,
                 featured=excluded.featured, tags_json=excluded.tags_json, updated_at=excluded.updated_at""",
            (
                article["article_key"],
                article["category"],
                article.get("article_type", "recommendation"),
                article["title"],
                article.get("subtitle", ""),
                article.get("summary", ""),
                article.get("body_text", ""),
                article.get("source_name", ""),
                article.get("source_url", ""),
                article.get("cover_url", ""),
                article.get("badge_label", ""),
                article.get("published_at", now[:10]),
                int(article.get("featured", 0)),
                json.dumps(article.get("tags") or []),
                now,
            ),
        )
        row = active.execute(
            "SELECT id FROM smart_news_articles WHERE article_key = ?",
            (article["article_key"],),
        ).fetchone()
        if own:
            active.commit()
        return int(row["id"]) if row else 0


def upsert_pick(pick: Dict[str, Any], *, conn: Optional[sqlite3.Connection] = None) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    own = conn is None
    ctx = get_connection() if own else contextlib.nullcontext(conn)
    with ctx as active:
        active.execute(
            """INSERT INTO smart_curated_picks (
                 pick_key, category, article_id, title, year, score_label, award_status,
                 genres_json, keywords_json, poster_url, source_name, source_url, rank_order, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(pick_key) DO UPDATE SET
                 category=excluded.category,
                 article_id=COALESCE(excluded.article_id, smart_curated_picks.article_id),
                 title=excluded.title, year=COALESCE(excluded.year, smart_curated_picks.year),
                 score_label=excluded.score_label, award_status=excluded.award_status,
                 genres_json=excluded.genres_json, keywords_json=excluded.keywords_json,
                 poster_url=COALESCE(NULLIF(excluded.poster_url, ''), smart_curated_picks.poster_url),
                 source_name=excluded.source_name, source_url=excluded.source_url,
                 rank_order=excluded.rank_order, updated_at=excluded.updated_at""",
            (
                pick["pick_key"],
                pick["category"],
                pick.get("article_id"),
                pick["title"],
                pick.get("year"),
                pick.get("score_label", ""),
                pick.get("award_status", ""),
                json.dumps(pick.get("genres") or []),
                json.dumps(pick.get("keywords") or []),
                pick.get("poster_url", ""),
                pick.get("source_name", ""),
                pick.get("source_url", ""),
                int(pick.get("rank_order", 0)),
                now,
            ),
        )
        if own:
            active.commit()


def upsert_keyword(kw: Dict[str, Any], *, conn: Optional[sqlite3.Connection] = None) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    own = conn is None
    ctx = get_connection() if own else contextlib.nullcontext(conn)
    with ctx as active:
        active.execute(
            """INSERT INTO smart_keywords (
                 keyword_key, category, intent_group, label, search_query, popularity_score, source_hint, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(keyword_key) DO UPDATE SET
                 category=excluded.category, intent_group=excluded.intent_group,
                 label=excluded.label, search_query=excluded.search_query,
                 popularity_score=excluded.popularity_score, source_hint=excluded.source_hint,
                 updated_at=excluded.updated_at""",
            (
                kw["keyword_key"],
                kw["category"],
                kw.get("intent_group", "mood"),
                kw["label"],
                kw["search_query"],
                int(kw.get("popularity_score", 50)),
                kw.get("source_hint", ""),
                now,
            ),
        )
        if own:
            active.commit()


def record_sync_run(
    category: str,
    status: str,
    *,
    sources_checked: int = 0,
    articles_upserted: int = 0,
    picks_upserted: int = 0,
    note: str = "",
    feeder_results: Optional[List[Dict[str, Any]]] = None,
) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO smart_sync_runs
               (category, status, sources_checked, articles_upserted, picks_upserted, note,
                started_at, finished_at, feeder_results_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                category,
                status,
                sources_checked,
                articles_upserted,
                picks_upserted,
                note,
                now,
                now,
                json.dumps(feeder_results or [], ensure_ascii=False),
            ),
        )
        conn.commit()


def get_news_feed(category: str, *, article_type: str = "all", query: str = "") -> Dict[str, Any]:
    """Return editorial articles, curated picks, keywords, and sources for general or adult."""
    cat = "adult" if str(category or "").strip().lower() == "adult" else "general"
    atype = str(article_type or "all").strip().lower()
    q = str(query or "").strip().lower()

    init_smart_db()
    with get_connection() as conn:
        art_sql = "SELECT * FROM smart_news_articles WHERE category = ?"
        params: List[Any] = [cat]
        if atype and atype != "all":
            art_sql += " AND article_type = ?"
            params.append(atype)
        if q:
            art_sql += (
                " AND (LOWER(title) LIKE ? ESCAPE '\\' OR LOWER(summary) LIKE ? ESCAPE '\\'"
                " OR LOWER(source_name) LIKE ? ESCAPE '\\' OR LOWER(tags_json) LIKE ? ESCAPE '\\')"
            )
            like = _like_contains(q)
            params.extend([like, like, like, like])
        art_sql += " ORDER BY featured DESC, published_at DESC, id DESC"
        articles = []
        seen_article_titles = set()
        for row in conn.execute(art_sql, params).fetchall():
            d = dict(row)
            norm_title = str(d.get("title") or "").strip().lower()
            if norm_title:
                if norm_title in seen_article_titles:
                    continue
                seen_article_titles.add(norm_title)
            d["tags"] = _safe_json_loads(d.pop("tags_json", "[]"), [])
            articles.append(d)

        pick_sql = "SELECT * FROM smart_curated_picks WHERE category = ?"
        pick_params: List[Any] = [cat]
        if q:
            pick_sql += (
                " AND (LOWER(title) LIKE ? ESCAPE '\\' OR LOWER(genres_json) LIKE ? ESCAPE '\\'"
                " OR LOWER(keywords_json) LIKE ? ESCAPE '\\' OR LOWER(source_name) LIKE ? ESCAPE '\\')"
            )
            like = _like_contains(q)
            pick_params.extend([like, like, like, like])
        pick_sql += " ORDER BY rank_order ASC, id DESC LIMIT 240"
        picks = []
        seen_pick_idx: Dict[str, int] = {}
        for row in conn.execute(pick_sql, pick_params).fetchall():
            d = dict(row)
            d["genres"] = _safe_json_loads(d.pop("genres_json", "[]"), [])
            d["keywords"] = _safe_json_loads(d.pop("keywords_json", "[]"), [])
            norm_title = str(d.get("title") or "").strip().lower()
            if norm_title and norm_title in seen_pick_idx:
                existing = picks[seen_pick_idx[norm_title]]
                if not existing.get("poster_url") and d.get("poster_url"):
                    existing["poster_url"] = d["poster_url"]
                if not existing.get("article_id") and d.get("article_id"):
                    existing["article_id"] = d["article_id"]
                continue
            if len(picks) >= 60:
                continue
            if norm_title:
                seen_pick_idx[norm_title] = len(picks)
            picks.append(d)

        keywords = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM smart_keywords WHERE category = ? ORDER BY popularity_score DESC, id ASC",
                (cat,),
            ).fetchall()
        ]
        sources = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM smart_sources WHERE category = ? AND enabled = 1 ORDER BY id ASC",
                (cat,),
            ).fetchall()
        ]
        sync_rows = conn.execute(
            "SELECT * FROM smart_sync_runs WHERE category IN (?, 'all') ORDER BY id DESC LIMIT 50",
            (cat,),
        ).fetchall()

    last_sync = dict(sync_rows[0]) if sync_rows else None
    feeder_health: Dict[str, Dict[str, Any]] = {}
    for run in sync_rows:
        run_time = str(run["finished_at"] or run["started_at"] or "")
        raw_results = _safe_json_loads(run["feeder_results_json"], [])
        if not isinstance(raw_results, list):
            continue
        for result in raw_results:
            if not isinstance(result, dict):
                continue
            feeder_key = str(result.get("key") or result.get("url") or result.get("name") or "").strip()
            if not feeder_key:
                continue
            health = feeder_health.setdefault(
                feeder_key,
                {
                    "key": feeder_key,
                    "name": str(result.get("name") or feeder_key),
                    "url": str(result.get("url") or ""),
                    "last_status": str(result.get("status") or "unknown"),
                    "last_checked_at": run_time,
                    "last_success_at": "",
                    "last_error": "",
                    "items_last_run": int(result.get("items_upserted") or 0),
                },
            )
            if not health["last_success_at"] and result.get("status") in ("success", "updated", "no_new_items"):
                health["last_success_at"] = run_time
            if not health["last_error"] and result.get("status") in (
                "error", "blocked", "rate_limited", "invalid_xml", "empty", "no_items", "not_configured"
            ):
                health["last_error"] = str(result.get("message") or result.get("status") or "")[:240]

    if last_sync is not None:
        last_sync["feeders"] = _safe_json_loads(last_sync.pop("feeder_results_json", "[]"), [])

    return {
        "category": cat,
        "articles": articles,
        "picks": picks,
        "keywords": keywords,
        "sources": sources,
        "last_sync": last_sync,
        "feeder_health": list(feeder_health.values()),
    }


def record_behavior_event(
    category: str,
    event_type: str,
    target_key: str,
    *,
    label: str = "",
    metadata: Optional[Dict[str, Any]] = None,
    weight: float = 1.0,
) -> None:
    init_smart_db()
    cat = "adult" if str(category or "").lower() == "adult" else "general"
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO user_behavior_events (
                category, event_type, target_key, label, metadata_json, weight, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cat,
                str(event_type or "").strip()[:80],
                str(target_key or "").strip()[:240],
                str(label or "").strip()[:240],
                json.dumps(metadata or {}),
                float(weight),
                now,
            ),
        )
        conn.commit()


def list_behavior_events(category: str, *, limit: int = 150) -> List[Dict[str, Any]]:
    init_smart_db()
    cat = "adult" if str(category or "").lower() == "adult" else "general"
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT * FROM user_behavior_events
            WHERE category = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (cat, max(1, int(limit))),
        ).fetchall()
    out: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["metadata"] = _safe_json_loads(item.pop("metadata_json", "{}"), {})
        out.append(item)
    return out


def set_pick_feedback(
    category: str,
    target_key: str,
    feedback: str,
    *,
    label: str = "",
    metadata: Optional[Dict[str, Any]] = None,
) -> None:
    """Replace or clear a user's explicit taste feedback for one category-scoped pick."""
    init_smart_db()
    cat = "adult" if str(category or "").lower() == "adult" else "general"
    key = str(target_key or "").strip()[:240]
    value = str(feedback or "").strip().lower()
    if not key or value not in ("like", "dislike", "clear"):
        raise ValueError("Invalid pick feedback.")
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        conn.execute(
            """DELETE FROM user_behavior_events
               WHERE category = ? AND target_key = ?
                 AND event_type IN ('pick_like', 'pick_dislike')""",
            (cat, key),
        )
        if value != "clear":
            conn.execute(
                """INSERT INTO user_behavior_events
                   (category, event_type, target_key, label, metadata_json, weight, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (cat, "pick_like" if value == "like" else "pick_dislike", key,
                 str(label or "").strip()[:240], json.dumps(metadata or {}), 3.0, now),
            )
        # The cached profile is derived data. Remove only this category's cache row;
        # retain all behavior events and user-authored feedback.
        conn.execute("DELETE FROM user_taste_profile WHERE category = ?", (cat,))
        conn.commit()


def get_pick_feedback(category: str, target_keys: List[str]) -> Dict[str, str]:
    init_smart_db()
    cat = "adult" if str(category or "").lower() == "adult" else "general"
    keys = list(dict.fromkeys(str(key or "").strip()[:240] for key in target_keys if str(key or "").strip()))
    if not keys:
        return {}
    result: Dict[str, str] = {}
    with get_connection() as conn:
        for start in range(0, len(keys), 400):
            batch = keys[start:start + 400]
            placeholders = ",".join("?" for _ in batch)
            rows = conn.execute(
                f"""SELECT target_key, event_type FROM user_behavior_events
                    WHERE category = ? AND target_key IN ({placeholders})
                      AND event_type IN ('pick_like', 'pick_dislike')
                    ORDER BY id DESC""",
                (cat, *batch),
            ).fetchall()
            for row in rows:
                key = str(row["target_key"] or "")
                if key not in result:
                    result[key] = "like" if row["event_type"] == "pick_like" else "dislike"
    return result


def upsert_taste_profile(
    category: str,
    profile: Dict[str, Any],
    summary_text: str,
    signals_count: int,
) -> None:
    init_smart_db()
    cat = "adult" if str(category or "").lower() == "adult" else "general"
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO user_taste_profile (
                category, profile_json, summary_text, signals_count, updated_at
            ) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(category) DO UPDATE SET
                profile_json = excluded.profile_json,
                summary_text = excluded.summary_text,
                signals_count = excluded.signals_count,
                updated_at = excluded.updated_at
            """,
            (cat, json.dumps(profile or {}), str(summary_text or ""), int(signals_count), now),
        )
        conn.commit()


def get_taste_profile(category: str) -> Optional[Dict[str, Any]]:
    init_smart_db()
    cat = "adult" if str(category or "").lower() == "adult" else "general"
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM user_taste_profile WHERE category = ?",
            (cat,),
        ).fetchone()
    if not row:
        return None
    item = dict(row)
    item["profile"] = _safe_json_loads(item.pop("profile_json", "{}"), {})
    return item


def reset_taste_data(category: Optional[str] = None) -> None:
    init_smart_db()
    with get_connection() as conn:
        if category in ("general", "adult"):
            conn.execute("DELETE FROM user_behavior_events WHERE category = ?", (category,))
            conn.execute("DELETE FROM user_taste_profile WHERE category = ?", (category,))
        else:
            conn.execute("DELETE FROM user_behavior_events")
            conn.execute("DELETE FROM user_taste_profile")
        conn.commit()


def get_scrape_cache(cache_key: str, *, conn: Optional[sqlite3.Connection] = None) -> Optional[Dict[str, Any]]:
    own = conn is None
    if own:
        init_smart_db()
    ctx = get_connection() if own else contextlib.nullcontext(conn)
    with ctx as active:
        row = active.execute(
            "SELECT * FROM smart_scrape_cache WHERE cache_key = ?",
            (str(cache_key),),
        ).fetchone()
    if not row:
        return None
    item = dict(row)
    try:
        if datetime.fromisoformat(str(item["expires_at"])) < datetime.now():
            return None
    except Exception:
        return None
    item["payload"] = _safe_json_loads(item.pop("payload_json", "{}"), {})
    return item


def set_scrape_cache(
    cache_key: str,
    category: str,
    source_name: str,
    payload: Dict[str, Any],
    *,
    scraper_tier: str = "tier1",
    status: str = "ok",
    ttl_minutes: int = 180,
    conn: Optional[sqlite3.Connection] = None,
) -> None:
    from datetime import timedelta

    own = conn is None
    if own:
        init_smart_db()
    cat = "adult" if str(category or "").lower() == "adult" else "general"
    now_dt = datetime.now()
    now = now_dt.isoformat(timespec="seconds")
    expires = (now_dt + timedelta(minutes=max(1, int(ttl_minutes)))).isoformat(timespec="seconds")
    ctx = get_connection() if own else contextlib.nullcontext(conn)
    with ctx as active:
        active.execute(
            """
            INSERT INTO smart_scrape_cache (
                cache_key, category, source_name, payload_json, scraper_tier, status, expires_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                category = excluded.category,
                source_name = excluded.source_name,
                payload_json = excluded.payload_json,
                scraper_tier = excluded.scraper_tier,
                status = excluded.status,
                expires_at = excluded.expires_at,
                updated_at = excluded.updated_at
            """,
            (
                str(cache_key),
                cat,
                str(source_name or ""),
                json.dumps(payload or {}),
                str(scraper_tier or "tier1"),
                str(status or "ok"),
                expires,
                now,
            ),
        )
        if own:
            active.commit()



def upsert_topic_watch(
    watch_key: str,
    category: str,
    label: str,
    prompt: str,
    *,
    plan: Optional[Dict[str, Any]] = None,
    seen_titles: Optional[List[str]] = None,
    last_count: int = 0,
    new_count: int = 0,
    new_titles: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    init_smart_db()
    cat = "adult" if str(category or "").lower() == "adult" else "general"
    # Subsecond precision keeps oldest-first checks fair even for quick retries.
    now = datetime.now().isoformat(timespec="microseconds")
    clean_new_titles = list(new_titles or [])[:12]
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO smart_topic_watches (
                watch_key, category, label, prompt, plan_json, seen_titles_json,
                last_count, new_count, new_titles_json, last_checked_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(watch_key) DO UPDATE SET
                label = excluded.label,
                prompt = excluded.prompt,
                plan_json = excluded.plan_json,
                seen_titles_json = excluded.seen_titles_json,
                last_count = excluded.last_count,
                new_count = excluded.new_count,
                new_titles_json = excluded.new_titles_json,
                last_checked_at = excluded.last_checked_at
            """,
            (
                str(watch_key),
                cat,
                str(label or prompt)[:140],
                str(prompt or label)[:300],
                json.dumps(plan or {}),
                json.dumps(list(seen_titles or [])[:150]),
                int(last_count),
                int(new_count),
                json.dumps(clean_new_titles),
                now,
                now,
            ),
        )
        conn.commit()
    return {
        "watch_key": watch_key,
        "category": cat,
        "label": label,
        "prompt": prompt,
        "last_count": last_count,
        "new_count": new_count,
        "new_titles": clean_new_titles,
        "last_checked_at": now,
    }


def list_topic_watches(category: Optional[str] = None) -> List[Dict[str, Any]]:
    init_smart_db()
    with get_connection() as conn:
        if category in ("general", "adult"):
            rows = conn.execute(
                "SELECT * FROM smart_topic_watches WHERE category = ? ORDER BY new_count DESC, id DESC",
                (category,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM smart_topic_watches ORDER BY new_count DESC, id DESC"
            ).fetchall()
    out: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["plan"] = _safe_json_loads(item.pop("plan_json", "{}"), {})
        item["seen_titles"] = _safe_json_loads(item.pop("seen_titles_json", "[]"), [])
        item["new_titles"] = _safe_json_loads(item.pop("new_titles_json", "[]"), [])
        out.append(item)
    return out


def ack_topic_watch(watch_key: str) -> bool:
    init_smart_db()
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE smart_topic_watches SET new_count = 0, new_titles_json = '[]' WHERE watch_key = ?",
            (str(watch_key),),
        )
        conn.commit()
        return cur.rowcount > 0


def delete_topic_watch(watch_key: str) -> bool:
    init_smart_db()
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM smart_topic_watches WHERE watch_key = ?", (str(watch_key),))
        conn.commit()
        return cur.rowcount > 0
