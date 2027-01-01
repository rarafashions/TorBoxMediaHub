"""Series-scoped payloads, manage actions, and cache-first season data."""

import os
import tempfile
import unittest
from unittest.mock import patch

import app as app_module
import database_manager as db
import metadata_engine as meta_eng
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


class SeriesRouteTestCase(unittest.TestCase):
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


class EpisodesStatusPayloadTests(SeriesRouteTestCase):
    def _seed_series(self, title="Fixture", count=3, **overrides):
        ids = []
        for episode in range(1, count + 1):
            values = {
                "title": f"{title} E{episode:02d}",
                "file_name": f"{title}.S01E{episode:02d}.mkv",
                "episode_num": episode,
            }
            values.update(overrides)
            ids.append(_insert_media(f"{title}-{episode}", series_title=title, **values))
        return ids

    def test_cached_seasons_are_returned_without_a_provider_lookup(self):
        ids = self._seed_series(
            plot="A local plot", genres_json='["Drama", "Mystery"]',
            cast_json='[{"name": "Lead Actor"}]', studio="Fixture Studio",
            director="Fixture Director", year=2020, release_date="2020-01-02",
            rating=8.1, runtime=52, metadata_source="tmdb", tmdb_id="1234",
        )
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET has_subtitle = 1, subtitle_path = ? WHERE id = ?",
                ("C:/subs/Fixture.en.srt", ids[1]),
            )
            conn.commit()
        db.save_cached_series_seasons(
            "tv_show:fixture", "tv_show",
            [{"season_number": 1, "name": "Season 1", "episode_count": 4, "source": "tmdb"}],
            external_id="1234",
        )
        with patch.object(routes_discovery.meta_eng, "fetch_official_series_seasons") as fetch, \
                patch.object(routes_discovery, "_attach_subtitle_track_summaries"):
            response = self.client.get(
                "/api/series/episodes-status?series_title=Fixture&category=tv_show&season=1"
            )
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["season_source"], "tmdb")
        self.assertEqual(payload["provider"], "tmdb")
        self.assertTrue(payload["season_cache_updated_at"])
        self.assertEqual(payload["official_episode_count"], 4)
        self.assertEqual(payload["missing_episodes"], [4])
        overview = payload["overview"]
        self.assertEqual(overview["plot"], "A local plot")
        self.assertEqual(overview["genres"], ["Drama", "Mystery"])
        self.assertEqual(overview["cast"], ["Lead Actor"])
        self.assertEqual(overview["studio"], "Fixture Studio")
        self.assertEqual(overview["director"], "Fixture Director")
        self.assertEqual(overview["provider"], "tmdb")
        self.assertEqual(int(overview["tmdb_id"]), 1234)
        stats = payload["subtitle_stats"]
        self.assertEqual(stats["total"], 3)
        self.assertEqual(stats["missing"], 2)
        self.assertEqual(stats["by_language"]["other"], 1)
        self.assertEqual(stats["by_season"]["1"]["total"], 3)
        fetch.assert_not_called()

    def test_refresh_one_updates_the_cache_and_season_source(self):
        self._seed_series(title="Refreshing")
        fresh = [{"season_number": 1, "name": "Season 1", "episode_count": 5, "source": "anilist"}]
        with patch.object(
            routes_discovery.meta_eng, "fetch_official_series_seasons",
            return_value=("anilist-9", fresh),
        ) as fetch, patch.object(routes_discovery, "_attach_subtitle_track_summaries"):
            response = self.client.get(
                "/api/series/episodes-status?series_title=Refreshing&category=tv_show"
                "&season=1&refresh=1"
            )
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["season_source"], "anilist")
        self.assertEqual(payload["official_episode_count"], 5)
        self.assertEqual(payload["missing_episodes"], [4, 5])
        fetch.assert_called_once()
        cached = db.get_cached_series_seasons("tv_show:refreshing")
        self.assertEqual(cached["external_id"], "anilist-9")
        self.assertEqual(cached["seasons"][0]["episode_count"], 5)

    def test_missing_cache_uses_library_data_without_fetching(self):
        self._seed_series(title="Local Only")
        with patch.object(routes_discovery.meta_eng, "fetch_official_series_seasons") as fetch, \
                patch.object(routes_discovery, "_attach_subtitle_track_summaries"):
            response = self.client.get(
                "/api/series/episodes-status?series_title=Local Only&category=tv_show&season=1"
            )
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["season_source"], "library")
        self.assertEqual(payload["expected_total"], 3)
        fetch.assert_not_called()

    def test_pack_rows_are_filtered_to_the_series_parents(self):
        self._seed_series(
            title="Packed", count=2, torbox_kind="torrent", torbox_item_id="777",
            source_type="cloud",
        )
        audit = {
            "pack_key": "torrent:777", "torbox_kind": "torrent",
            "torbox_item_id": "777", "parent_name": "Packed site rip",
            "series_title": "Packed", "video_files": 12,
            "decision": "grouped", "reason": "auto", "updated_at": "2026-01-03",
        }
        setting = {
            "pack_key": "torrent:777", "numbering_mode": "manual",
            "series_title": "Packed Override", "episode_start": 101,
        }
        with patch.object(routes_discovery.db, "pack_audit_rows", return_value=[audit]), \
                patch.object(routes_discovery.db, "pack_settings_list", return_value=[setting]), \
                patch.object(
                    routes_discovery.db,
                    "pack_lock_summaries",
                    return_value={
                        "torrent:777": {
                            "video_files": 12,
                            "classification_locked_files": 4,
                            "manual_title_files": 1,
                        }
                    },
                ), \
                patch.object(routes_discovery, "_attach_subtitle_track_summaries"):
            response = self.client.get(
                "/api/series/episodes-status?series_title=Packed&category=tv_show&season=1"
            )
        packs = response.get_json()["packs"]
        self.assertEqual(len(packs), 1)
        self.assertEqual(packs[0]["pack_key"], "torrent:777")
        self.assertEqual(packs[0]["mode"], "manual")
        self.assertEqual(packs[0]["series_title"], "Packed Override")
        self.assertTrue(packs[0]["overridden"])
        self.assertEqual(packs[0]["classification_locked_files"], 4)
        self.assertEqual(packs[0]["manual_title_files"], 1)


class SeriesManageRouteTests(SeriesRouteTestCase):
    def _seed(self, **overrides):
        return [
            _insert_media(
                f"Fixture-{episode}", title=f"Original title {episode}",
                episode_num=episode, normalized_title="Original normal", **overrides,
            )
            for episode in range(1, 4)
        ]

    def test_rename_series_only_updates_the_grouping_title(self):
        ids = self._seed()
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET title_is_manual = 1, metadata_source = 'manual',"
                " plot = 'Manual plot' WHERE id = ?",
                (ids[0],),
            )
            conn.commit()
        response = self.client.post("/api/series/manage", json={
            "action": "rename_series", "series_title": "Fixture",
            "category": "tv_show", "new_series_title": "Renamed Fixture",
        })
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["updated"], 3)
        self.assertEqual(payload["series"]["series_title"], "Renamed Fixture")
        row = db.get_media_item(ids[0])
        self.assertEqual(row["series_title"], "Renamed Fixture")
        self.assertEqual(row["title"], "Original title 1")
        self.assertEqual(row["normalized_title"], "Original normal")
        self.assertEqual(row["title_is_manual"], 1)
        self.assertEqual(row["plot"], "Manual plot")

    def test_manage_validates_action_scope_and_new_title(self):
        self._seed()
        cases = (
            ({"action": "unknown", "series_title": "Fixture", "category": "tv_show"}, 400),
            ({"action": "rename_series", "series_title": "Fixture", "category": "tv_show"}, 400),
            ({"action": "rename_series", "series_title": "Fixture", "category": "nope",
              "new_series_title": "Next"}, 400),
            ({"action": "rename_series", "series_title": "Missing", "category": "tv_show",
              "new_series_title": "Next"}, 404),
        )
        for body, status in cases:
            with self.subTest(body=body):
                response = self.client.post("/api/series/manage", json=body)
                self.assertEqual(response.status_code, status)

    def test_set_category_honours_classification_lock(self):
        ids = self._seed()
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET classification_locked = 1 WHERE id = ?", (ids[1],),
            )
            conn.commit()
        response = self.client.post("/api/series/manage", json={
            "action": "set_category", "series_title": "Fixture",
            "category": "tv_show", "new_category": "anime", "lock": True,
        })
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["updated"], 2)
        self.assertEqual(payload["skipped"], 1)
        self.assertEqual(payload["skipped_ids"], [ids[1]])
        self.assertEqual(db.get_media_item(ids[1])["content_category"], "tv_show")
        self.assertEqual(db.get_media_item(ids[0])["content_category"], "anime")
        self.assertEqual(db.get_media_item(ids[0])["classification_locked"], 1)

        # The locked episode stayed in tv_show; forcing its own group overrides the lock.
        forced = self.client.post("/api/series/manage", json={
            "action": "set_category", "series_title": "Fixture",
            "category": "tv_show", "new_category": "donghua", "force": True, "lock": False,
        }).get_json()
        self.assertEqual(forced["updated"], 1)
        self.assertEqual(forced["skipped"], 0)
        self.assertEqual(db.get_media_item(ids[1])["content_category"], "donghua")
        self.assertEqual(db.get_media_item(ids[1])["classification_locked"], 0)

    def test_set_category_learns_rules_by_default(self):
        ids = self._seed(studio="Fixture Studio")
        response = self.client.post("/api/series/manage", json={
            "action": "set_category", "series_title": "Fixture",
            "category": "tv_show", "new_category": "anime",
        })
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["updated"], 3)
        rules = db.get_learned_classification_rules()
        self.assertTrue(any(
            rule["rule_type"] == "studio"
            and rule["pattern"] == "fixture studio"
            and rule["category"] == "anime"
            for rule in rules
        ))
        self.assertTrue(all(
            db.get_media_item(mid)["classification_status"] == "manually_classified"
            for mid in ids
        ))

    def test_set_category_can_opt_out_of_learning(self):
        self._seed(studio="Fixture Studio")
        response = self.client.post("/api/series/manage", json={
            "action": "set_category", "series_title": "Fixture",
            "category": "tv_show", "new_category": "anime", "learn": False,
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["updated"], 3)
        self.assertEqual(db.get_learned_classification_rules(), [])

    def test_set_category_rejects_invalid_target_and_flag_types(self):
        self._seed()
        for body in (
            {"action": "set_category", "series_title": "Fixture", "category": "tv_show",
             "new_category": "uncategorized"},
            {"action": "set_category", "series_title": "Fixture", "category": "tv_show",
             "new_category": "anime", "force": "yes"},
        ):
            with self.subTest(body=body):
                response = self.client.post("/api/series/manage", json=body)
                self.assertEqual(response.status_code, 400)

    def test_set_poster_reports_partial_failures_and_manual_lock(self):
        ids = self._seed()
        poster_file = os.path.join(self.temp_dir.name, "series.jpg")
        with open(poster_file, "wb") as handle:
            handle.write(b"\xff\xd8\xff" + b"x" * 256)
        calls = []

        def _update(media_id, **kwargs):
            calls.append((media_id, kwargs))
            return media_id != ids[1]

        with patch.object(
            routes_discovery.meta_eng, "download_poster_image_result",
            return_value={"local_poster_path": poster_file, "poster_status": "found",
                          "poster_error": None},
        ) as download, patch.object(db, "update_media_poster_state", side_effect=_update):
            response = self.client.post("/api/series/manage", json={
                "action": "set_poster", "series_title": "Fixture", "category": "tv_show",
                "poster_url": "https://images.example/fixture.jpg",
            })
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["updated"], 2)
        self.assertEqual(payload["failed"], 1)
        self.assertEqual(payload["failed_ids"], [ids[1]])
        self.assertFalse(payload["ok"])
        download.assert_called_once()
        self.assertEqual(len(calls), 3)
        for _, kwargs in calls:
            self.assertEqual(kwargs["status"], "manual")
            self.assertTrue(kwargs["is_manual"])
            self.assertTrue(kwargs["allow_manual_overwrite"])

    def test_set_poster_rejects_unsafe_urls_before_downloading(self):
        self._seed()
        with patch.object(routes_discovery.meta_eng, "download_poster_image_result") as download:
            for url in ("ftp://images.example/a.jpg", "file:///etc/passwd", ""):
                with self.subTest(url=url):
                    response = self.client.post("/api/series/manage", json={
                        "action": "set_poster", "series_title": "Fixture",
                        "category": "tv_show", "poster_url": url,
                    })
                    self.assertEqual(response.status_code, 400)
        download.assert_not_called()

    def test_split_pack_targets_the_exact_pack_and_reconsolidates(self):
        self._seed(
            torbox_kind="torrent", torbox_item_id="777", source_type="cloud",
        )
        audit = {
            "pack_key": "torrent:777:folder:abc", "torbox_kind": "torrent",
            "torbox_item_id": "777", "parent_name": "Fixture site rip",
            "series_title": "Fixture", "video_files": 9,
            "decision": "grouped", "reason": "auto", "updated_at": "2026-01-03",
        }
        setting = {
            "pack_key": "torrent:777:folder:abc", "numbering_mode": "manual",
            "series_title": "Fixture Override", "episode_start": 5,
        }
        with patch.object(routes_discovery.db, "pack_audit_rows", return_value=[audit]), \
                patch.object(routes_discovery.db, "pack_settings_list", return_value=[setting]), \
                patch.object(routes_discovery.db, "pack_settings_set") as pack_set, \
                patch.object(routes_discovery.db, "consolidate_series_groups", return_value=4):
            response = self.client.post("/api/series/manage", json={
                "action": "split_pack", "series_title": "Fixture", "category": "tv_show",
                "pack_key": "torrent:777:folder:abc",
            })
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["updated"], 4)
        self.assertEqual(payload["failed"], 0)
        pack_set.assert_called_once_with(
            "torrent", "777", "off", "Fixture Override", 5,
            pack_key_value="torrent:777:folder:abc",
        )

    def test_split_pack_rejects_unknown_packs(self):
        self._seed(torbox_kind="torrent", torbox_item_id="777", source_type="cloud")
        with patch.object(routes_discovery.db, "pack_audit_rows", return_value=[]), \
                patch.object(routes_discovery.db, "pack_settings_list", return_value=[]), \
                patch.object(routes_discovery.db, "pack_settings_set") as pack_set:
            response = self.client.post("/api/series/manage", json={
                "action": "split_pack", "series_title": "Fixture", "category": "tv_show",
                "pack_key": "torrent:999",
            })
        self.assertEqual(response.status_code, 404)
        pack_set.assert_not_called()

    def test_remove_grouping_clears_fields_without_deleting_rows(self):
        ids = self._seed()
        response = self.client.post("/api/series/manage", json={
            "action": "remove_grouping", "series_title": "Fixture", "category": "tv_show",
        })
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["updated"], 3)
        with db.get_connection() as conn:
            rows = conn.execute(
                "SELECT id, series_title, season_num, episode_num FROM media_items"
                " ORDER BY id"
            ).fetchall()
        self.assertEqual(len(rows), 3)
        for row in rows:
            self.assertIn(int(row["id"]), ids)
            self.assertIsNone(row["series_title"])
            self.assertIsNone(row["season_num"])
            self.assertIsNone(row["episode_num"])


if __name__ == "__main__":
    unittest.main()
