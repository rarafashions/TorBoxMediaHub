"""Canonical series identity, series_meta, specials, and fix/merge/split."""

import os
import tempfile
import unittest
from unittest.mock import patch

import app as app_module
import database_manager as db
import media_payloads
import routes_discovery


def _insert_media(unique_key, **overrides):
    values = {
        "unique_key": unique_key,
        "file_name": overrides.get("file_name", f"{unique_key}.mkv"),
        "title": overrides.get("title", unique_key),
        "content_category": overrides.get("content_category", "tv_show"),
        "series_title": overrides.get("series_title", "Fixture"),
        "season_num": overrides.get("season_num", 1),
        "episode_num": overrides.get("episode_num", 1),
        "normalized_title": overrides.get("normalized_title", "Fixture"),
        "created_at": "2026-01-01T00:00:00",
        "updated_at": "2026-01-01T00:00:00",
    }
    optional = (
        "classification_locked", "title_is_manual", "metadata_source",
        "plot", "genres_json", "cast_json", "studio", "director", "year",
        "release_date", "rating", "runtime", "tmdb_id", "anilist_id",
        "torbox_kind", "torbox_item_id", "has_subtitle", "subtitle_path",
        "subtitle_lang", "parent_name", "source_type",
    )
    for key in optional:
        if key in overrides:
            values[key] = overrides[key]
    columns = ", ".join(values.keys())
    placeholders = ", ".join("?" for _ in values)
    with db.get_connection() as conn:
        cur = conn.execute(
            f"INSERT INTO media_items ({columns}) VALUES ({placeholders})",
            tuple(values.values()),
        )
        conn.commit()
        return int(cur.lastrowid)


class SeriesIdentityTestCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_paths = {
            "DB_DIR": db.DB_DIR, "DB_PATH": db.DB_PATH, "BACKUP_DIR": db.BACKUP_DIR,
            "CACHE_DIR": db.CACHE_DIR, "PLAYLIST_DIR": db.PLAYLIST_DIR,
            "STATIC_DIR": db.STATIC_DIR,
        }
        db.DB_DIR = os.path.join(self.temp_dir.name, "database")
        db.DB_PATH = os.path.join(db.DB_DIR, "test.db")
        db.BACKUP_DIR = os.path.join(self.temp_dir.name, "backups")
        db.CACHE_DIR = os.path.join(self.temp_dir.name, "cache")
        db.PLAYLIST_DIR = os.path.join(self.temp_dir.name, "playlists")
        db.STATIC_DIR = os.path.join(self.temp_dir.name, "static")
        db.init_db()
        self.client = app_module.app.test_client()

    def tearDown(self):
        for name, value in self.old_paths.items():
            setattr(db, name, value)
        self.temp_dir.cleanup()


class SeriesKeyUnitTests(SeriesIdentityTestCase):
    def test_provider_id_wins_over_title_and_category_is_always_scoped(self):
        self.assertEqual(
            db.series_identity_key("tv_show", "Dark", tmdb_id=123),
            "tv_show:tmdb:123",
        )
        self.assertEqual(
            db.series_identity_key("anime", "Dark", anilist_id="77"),
            "anime:anilist:77",
        )
        self.assertEqual(
            db.series_identity_key("tv_show", "  The   Dark  "),
            "tv_show:title:the dark",
        )
        self.assertEqual(db.series_identity_key("", "Dark"), "")
        self.assertNotEqual(
            db.series_identity_key("tv_show", "Dark"),
            db.series_identity_key("anime", "Dark"),
        )

    def test_serialized_and_public_rows_expose_the_canonical_key(self):
        media_id = _insert_media(
            "public-key", content_category="anime", series_title="Public",
            anilist_id=909,
        )
        row = db.get_media_item(media_id)
        self.assertEqual(row["series_key"], "anime:anilist:909")
        public = media_payloads._public_item(row)
        self.assertEqual(public["series_key"], "anime:anilist:909")
        self.assertTrue(public["series_source_key"])

    def test_same_title_different_category_is_not_resolved_together(self):
        _insert_media(
            "shared-tv", content_category="tv_show", series_title="Shared Title",
            season_num=1, episode_num=1,
        )
        _insert_media(
            "shared-anime", content_category="anime", series_title="Shared Title",
            season_num=1, episode_num=1,
        )
        tv_items, _, _ = routes_discovery._resolve_series_group_items(
            "Shared Title", "tv_show", series_key="tv_show:title:shared title",
        )
        anime_items, _, _ = routes_discovery._resolve_series_group_items(
            "Shared Title", "anime", series_key="anime:title:shared title",
        )
        self.assertEqual([item["content_category"] for item in tv_items], ["tv_show"])
        self.assertEqual([item["content_category"] for item in anime_items], ["anime"])


class SeriesMetaTests(SeriesIdentityTestCase):
    def test_series_meta_migration_is_idempotent(self):
        db.migrate_series_meta_schema()
        db.migrate_series_meta_schema()
        with db.get_connection() as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM schema_migrations WHERE migration_id = ?",
                (db.SERIES_META_MIGRATION_ID,),
            ).fetchone()[0]
            tables = {
                row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
        self.assertEqual(count, 1)
        self.assertIn("series_meta", tables)
        self.assertTrue(db._series_meta_migration_already_applied())

    def test_upsert_get_delete_series_meta_round_trip(self):
        saved = db.upsert_series_meta(
            "anime", "anime:anilist:5", display_title="Official title",
            aliases="Alt One, Alt Two", year="2021", poster_url="https://img/x.jpg",
            plot="Plot", genres=["Action", "Drama"], cast=["Lead"],
            studio="Studio", tmdb_id=55, anilist_id=5,
        )
        self.assertEqual(saved["display_title"], "Official title")
        self.assertEqual(saved["aliases"], ["Alt One", "Alt Two"])
        self.assertEqual(saved["year"], 2021)
        self.assertEqual(saved["genres"], ["Action", "Drama"])
        refreshed = db.upsert_series_meta(
            "anime", "anime:anilist:5", plot=None, clear_fields=["year"],
        )
        self.assertEqual(refreshed["display_title"], "Official title")
        self.assertEqual(refreshed["plot"], "Plot")
        self.assertIsNone(refreshed["year"])
        self.assertTrue(db.delete_series_meta("ANIME", "anime:anilist:5"))
        self.assertIsNone(db.get_series_meta("anime", "anime:anilist:5"))

    def test_reset_and_erase_clear_series_meta(self):
        db.upsert_series_meta("tv_show", "tv_show:tmdb:1", display_title="One")
        db.reset_all_metadata()
        self.assertIsNone(db.get_series_meta("tv_show", "tv_show:tmdb:1"))

        db.upsert_series_meta("tv_show", "tv_show:tmdb:2", display_title="Two")
        db.erase_all_media_data()
        self.assertIsNone(db.get_series_meta("tv_show", "tv_show:tmdb:2"))

    def test_renaming_title_keyed_rows_moves_the_series_meta_key(self):
        _insert_media("rename-a", series_title="Old Title", episode_num=1)
        _insert_media("rename-b", series_title="Old Title", episode_num=2)
        db.upsert_series_meta(
            "tv_show", "tv_show:title:old title", display_title="Old Title",
        )
        response = self.client.post("/api/series/manage", json={
            "action": "rename_series", "series_title": "Old Title",
            "category": "tv_show", "new_series_title": "New Title",
        })
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["series"]["series_key"], "tv_show:title:new title")
        self.assertIsNone(db.get_series_meta("tv_show", "tv_show:title:old title"))
        self.assertEqual(
            db.get_series_meta("tv_show", "tv_show:title:new title")["display_title"],
            "New Title",
        )
        with db.get_connection() as conn:
            rows = conn.execute(
                "SELECT series_title FROM media_items ORDER BY id"
            ).fetchall()
        self.assertEqual([row["series_title"] for row in rows], ["New Title", "New Title"])

    def test_renaming_provider_keyed_rows_keeps_the_provider_key(self):
        _insert_media("provider-a", series_title="Provider Old", tmdb_id=4321, episode_num=1)
        db.upsert_series_meta(
            "tv_show", "tv_show:tmdb:4321", display_title="Provider Old",
            tmdb_id=4321,
        )
        payload = self.client.post("/api/series/manage", json={
            "action": "rename_series", "series_title": "Provider Old",
            "category": "tv_show", "new_series_title": "Provider New",
        }).get_json()
        self.assertEqual(payload["series"]["series_key"], "tv_show:tmdb:4321")
        meta = db.get_series_meta("tv_show", "tv_show:tmdb:4321")
        self.assertEqual(meta["display_title"], "Provider New")


class AnimeSpecialsTests(SeriesIdentityTestCase):
    def _seed_specials(self):
        for episode in (1, 3):
            _insert_media(
                f"specials-s1-{episode}", series_title="Specials Fixture",
                season_num=1, episode_num=episode,
            )
        for episode in (1, 2):
            _insert_media(
                f"specials-s0-{episode}", series_title="Specials Fixture",
                season_num=0, episode_num=episode,
            )
        db.save_cached_series_seasons(
            "tv_show:specials fixture", "tv_show",
            [{"season_number": 1, "name": "Season 1", "episode_count": 3, "source": "tmdb"}],
            external_id="123",
        )

    def test_specials_are_a_separate_bucket_and_never_count_as_missing(self):
        self._seed_specials()
        payload = self.client.get(
            "/api/series/episodes-status?series_title=Specials Fixture&category=tv_show"
        ).get_json()
        self.assertEqual(payload["active_season"], 1)
        self.assertEqual(payload["missing_episodes"], [2])
        self.assertEqual(payload["specials_count"], 2)
        self.assertFalse(payload["is_specials"])
        specials_season = next(s for s in payload["seasons"] if s["season_number"] == 0)
        self.assertEqual(specials_season["name"], "Specials")
        self.assertEqual(
            [item["episode_num"] for item in payload["items"]], [1, 3],
        )

    def test_requesting_season_zero_returns_only_specials_without_missing(self):
        self._seed_specials()
        payload = self.client.get(
            "/api/series/episodes-status?series_title=Specials Fixture"
            "&category=tv_show&season=0"
        ).get_json()
        self.assertTrue(payload["is_specials"])
        self.assertEqual(payload["active_season"], 0)
        self.assertEqual(payload["official_episode_count"], 0)
        self.assertEqual(payload["missing_episodes"], [])
        self.assertEqual(payload["official_episode_count"], 0)
        self.assertTrue(payload["is_complete"])
        self.assertEqual(
            [item["episode_num"] for item in payload["items"]], [1, 2],
        )

    def test_absolute_numbering_merges_all_seasons(self):
        _insert_media("absolute-1", series_title="Absolute", episode_num=1)
        _insert_media("absolute-2", series_title="Absolute", season_num=2, episode_num=2)
        payload = self.client.get(
            "/api/series/episodes-status?series_title=Absolute"
            "&category=tv_show&numbering=absolute"
        ).get_json()
        self.assertEqual(payload["numbering"], "absolute")
        self.assertEqual(len(payload["items"]), 2)
        self.assertEqual(payload["official_episode_count"], 0)


class FixMatchTests(SeriesIdentityTestCase):
    def test_match_candidates_route_forwards_provider_search(self):
        candidate = {
            "provider": "anilist", "provider_id": "123", "title": "Fixture",
            "year": 2020, "format": "TV", "episodes": 12, "score": 0.9,
        }
        with patch.object(
            routes_discovery.meta_eng, "search_series_matches",
            return_value=[candidate],
        ) as search:
            response = self.client.get(
                "/api/series/match-candidates?series_title=Fixture"
                "&category=anime&limit=3"
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["items"], [candidate])
        search.assert_called_once()
        _, kwargs = search.call_args
        self.assertEqual(kwargs["limit"], 3)

        bad = self.client.get(
            "/api/series/match-candidates?series_title=Fixture&category=movie"
        )
        self.assertEqual(bad.status_code, 400)

    def test_fix_match_updates_episode_ids_and_series_meta_only(self):
        ids = [
            _insert_media(
                f"fix-{episode}", content_category="anime",
                series_title="Fix Fixture", episode_num=episode,
                plot="Episode plot", metadata_source="local",
            )
            for episode in (1, 2)
        ]
        response = self.client.post("/api/series/manage", json={
            "action": "fix_match", "series_title": "Fix Fixture", "category": "anime",
            "provider": "anilist", "provider_id": 321, "display_title": "Official Fix",
            "year": 2022,
        })
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["updated"], 2)
        self.assertEqual(payload["series"]["series_key"], "anime:anilist:321")
        self.assertEqual(payload["match"]["provider_id"], 321)
        for media_id in ids:
            row = db.get_media_item(media_id)
            self.assertEqual(int(row["anilist_id"]), 321)
            self.assertIsNone(row["tmdb_id"])
            self.assertEqual(row["plot"], "Episode plot")
        meta = db.get_series_meta("anime", "anime:anilist:321")
        self.assertEqual(meta["display_title"], "Official Fix")
        self.assertEqual(meta["year"], 2022)

        status = self.client.get(
            "/api/series/episodes-status?series_key=anime:anilist:321&category=anime"
        ).get_json()
        self.assertEqual(status["overview"]["display_title"], "Official Fix")
        self.assertEqual(status["overview"]["provider_id"], 321)
        self.assertEqual(len(status["items"]), 2)

    def test_fix_match_rejects_provider_category_mismatch(self):
        _insert_media("mismatch", content_category="tv_show", series_title="Mismatch")
        response = self.client.post("/api/series/manage", json={
            "action": "fix_match", "series_title": "Mismatch", "category": "tv_show",
            "provider": "anilist", "provider_id": 1,
        })
        self.assertEqual(response.status_code, 400)


class MergeSplitTests(SeriesIdentityTestCase):
    def test_merge_moves_rows_and_keeps_the_target_key(self):
        _insert_media("merge-source", series_title="Merge Source", episode_num=1)
        _insert_media(
            "merge-target-1", series_title="Merge Target", tmdb_id=88, episode_num=1,
        )
        _insert_media(
            "merge-target-2", series_title="Merge Target", tmdb_id=88, episode_num=2,
        )
        payload = self.client.post("/api/series/manage", json={
            "action": "merge_series", "series_title": "Merge Source",
            "category": "tv_show", "target_series_title": "Merge Target",
            "target_category": "tv_show",
        }).get_json()
        self.assertEqual(payload["updated"], 1)
        self.assertEqual(payload["series"]["series_title"], "Merge Target")
        self.assertEqual(payload["series"]["series_key"], "tv_show:tmdb:88")
        with db.get_connection() as conn:
            rows = conn.execute(
                "SELECT series_title, tmdb_id FROM media_items ORDER BY id"
            ).fetchall()
        self.assertEqual([row["series_title"] for row in rows], ["Merge Target"] * 3)
        self.assertEqual([row["tmdb_id"] for row in rows], [88, 88, 88])
        self.assertIsNotNone(db.get_series_meta("tv_show", "tv_show:tmdb:88"))

    def test_split_moves_selected_rows_to_a_new_title_key(self):
        for episode in (1, 2, 3):
            _insert_media(
                f"split-{episode}", series_title="Split Source",
                tmdb_id=99, episode_num=episode,
            )
        target = db.query_media_items(category="tv_show", playlist_scope="all")
        selected = [int(target[0]["id"])]
        payload = self.client.post("/api/series/manage", json={
            "action": "split_series", "series_title": "Split Source",
            "category": "tv_show", "media_ids": selected,
            "new_series_title": "Split Result", "new_category": "anime",
        }).get_json()
        self.assertEqual(payload["updated"], 1)
        self.assertEqual(payload["split"]["series_key"], "anime:title:split result")
        split_row = db.get_media_item(selected[0])
        self.assertEqual(split_row["series_title"], "Split Result")
        self.assertEqual(split_row["content_category"], "anime")
        self.assertIsNone(split_row["tmdb_id"])
        self.assertEqual(
            len([
                row for row in db.query_media_items(category="tv_show", playlist_scope="all")
                if row["series_title"] == "Split Source"
            ]),
            2,
        )
        self.assertIsNotNone(db.get_series_meta("anime", "anime:title:split result"))

    def test_split_requires_a_non_empty_selection_that_leaves_rows_behind(self):
        for episode in (1, 2):
            _insert_media(f"split-guard-{episode}", series_title="Guard", episode_num=episode)
        rows = db.query_media_items(category="tv_show", playlist_scope="all")
        all_ids = [int(row["id"]) for row in rows]
        for body, status in (
            ({"media_ids": [], "new_series_title": "X"}, 400),
            ({"media_ids": all_ids, "new_series_title": "X"}, 400),
            ({"media_ids": [str(all_ids[0])], "new_series_title": "X"}, 400),
        ):
            with self.subTest(body=body):
                response = self.client.post("/api/series/manage", json={
                    "action": "split_series", "series_title": "Guard",
                    "category": "tv_show", **body,
                })
                self.assertEqual(response.status_code, status)


if __name__ == "__main__":
    unittest.main()
