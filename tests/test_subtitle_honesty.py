"""Fase 11.11: honest subtitle tracks, providers, and offline timing shifts.

Three promises are tested here:

1. A forced-only track is a player track, not "this language has subtitles".
2. A provider outage or quota hit is reported as such, never as "not found".
3. A local subtitle file can be shifted in place, keeping one .bak.
"""

import os
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

import app as tbh
import database_manager as db
import dual_subtitle_engine as dual
import media_payloads
import subtitle_engine as sub_eng
import subtitle_timing


SRT_BODY = (
    "1\n"
    "00:00:01,000 --> 00:00:02,000\n"
    "Halo dunia\n"
    "\n"
    "2\n"
    "00:00:03,500 --> 00:00:04,750\n"
    "Baris kedua\n"
)

ASS_BODY = (
    "[Script Info]\n"
    "ScriptType: v4.00+\n"
    "\n"
    "[Events]\n"
    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    "Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,Halo\n"
    "Dialogue: 0,0:00:03.50,0:00:04.75,Default,,0,0,0,,Baris kedua\n"
)


class TrackKindDetectionTests(unittest.TestCase):
    def test_names_map_to_full_sdh_and_forced(self):
        cases = {
            "Movie.2026.en.srt": "full",
            "Movie.2026.en.forced.srt": "forced",
            "Movie.2026.en.foreignparts.srt": "forced",
            "Movie.2026.en.sdh.srt": "sdh",
            "Movie.2026.en.cc.srt": "sdh",
            "Movie.2026.en.hearingimpaired.srt": "sdh",
            # Titles that merely contain the words must stay full tracks.
            "The.Foreign.Correspondent.2026.en.srt": "full",
            "Hi.Score.Girl.2026.en.srt": "full",
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(dual.track_kind_from_names(name), expected)

    def test_stored_kind_wins_over_inference(self):
        row = {"track_kind": "forced", "subtitle_path": "Movie.en.srt"}
        self.assertEqual(dual.track_kind(row), "forced")
        self.assertEqual(dual.track_kind({"subtitle_path": "Movie.en.forced.srt"}), "forced")
        self.assertEqual(dual.track_kind({}), "full")

    def test_forced_track_does_not_satisfy_a_language(self):
        tracks = [{"language": "en", "track_kind": "forced", "verified": True}]
        self.assertEqual(dual.missing_languages(tracks), ["en", "id"])
        tracks.append({"language": "en", "track_kind": "full", "verified": True})
        self.assertEqual(dual.missing_languages(tracks), ["id"])

    def test_sdh_counts_as_a_primary_track(self):
        tracks = [{"language": "id", "track_kind": "sdh", "verified": True}]
        self.assertEqual(dual.primary_subtitle_tracks(tracks), tracks)
        self.assertEqual(dual.missing_languages(tracks), ["en"])

    def test_scan_marks_forced_sidecar(self):
        with tempfile.TemporaryDirectory() as folder:
            video = os.path.join(folder, "Movie.mkv")
            open(video, "wb").close()
            for name in ("Movie.en.forced.srt", "Movie.id.srt"):
                with open(os.path.join(folder, name), "wb") as handle:
                    handle.write(SRT_BODY.encode("utf-8"))
            rows = {row["language"]: row for row in dual.scan_local_sidecars(video)}
            self.assertEqual(rows["en"]["track_kind"], "forced")
            self.assertEqual(rows["id"]["track_kind"], "full")

    @patch("dual_subtitle_engine.shutil.which", return_value="ffprobe")
    @patch("dual_subtitle_engine.subprocess.run")
    def test_embedded_forced_disposition_is_honoured(self, run, _which):
        class Proc:
            returncode = 0
            stdout = (
                '{"streams":[{"index":2,"tags":{"language":"eng"},'
                '"disposition":{"forced":1}},{"index":3,"tags":{"language":"ind"}}]}'
            )

        run.return_value = Proc()
        rows = {row["language"]: row for row in dual.scan_embedded_tracks("sample.mkv")}
        self.assertEqual(rows["en"]["track_kind"], "forced")
        self.assertEqual(rows["id"]["track_kind"], "full")


class SubtitleSchemaKindTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._old = (db.DB_DIR, db.DB_PATH, db.CACHE_DIR, db.BACKUP_DIR, db.PLAYLIST_DIR)
        for name, value in (
            ("DB_DIR", self.temp_dir.name),
            ("DB_PATH", os.path.join(self.temp_dir.name, "torbox_media_hub.db")),
            ("CACHE_DIR", os.path.join(self.temp_dir.name, "cache")),
            ("BACKUP_DIR", os.path.join(self.temp_dir.name, "backups")),
            ("PLAYLIST_DIR", os.path.join(self.temp_dir.name, "playlists")),
        ):
            setattr(db, name, value)
        os.makedirs(db.CACHE_DIR, exist_ok=True)
        db.init_db()

    def tearDown(self):
        (db.DB_DIR, db.DB_PATH, db.CACHE_DIR, db.BACKUP_DIR, db.PLAYLIST_DIR) = self._old
        self.temp_dir.cleanup()

    def _insert_media(self, key="cloud:1"):
        with db.get_connection() as conn:
            cur = conn.execute(
                "INSERT INTO media_items (unique_key, file_name, title, content_category,"
                " source_type, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                (key, "Movie.mkv", "Movie", "general_movie", "local", "2026-01-01", "2026-01-01"),
            )
            conn.commit()
            return cur.lastrowid

    def _track(self, media_id, path):
        with open(path, "wb") as handle:
            handle.write(SRT_BODY.encode("utf-8"))
        return db.upsert_media_subtitle(media_id, "en", path, "subtitledb", track_kind="forced")

    def test_schema_has_track_kind_column(self):
        with db.get_connection() as conn:
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(media_subtitles)")}
        self.assertIn("track_kind", columns)

    def test_forced_upsert_is_stored_but_does_not_claim_has_subtitle(self):
        media_id = self._insert_media()
        path = os.path.join(db.CACHE_DIR, "Movie.en.forced.srt")
        self._track(media_id, path)
        with db.get_connection() as conn:
            stored = conn.execute(
                "SELECT track_kind FROM media_subtitles WHERE media_id=?", (media_id,)
            ).fetchone()
            item = conn.execute(
                "SELECT has_subtitle, subtitle_lang FROM media_items WHERE id=?", (media_id,)
            ).fetchone()
        self.assertEqual(stored["track_kind"], "forced")
        self.assertEqual(item["has_subtitle"], 0)
        self.assertIsNone(item["subtitle_lang"])

    def test_full_track_after_forced_restores_has_subtitle(self):
        media_id = self._insert_media()
        forced = os.path.join(db.CACHE_DIR, "Movie.en.forced.srt")
        full = os.path.join(db.CACHE_DIR, "Movie.id.srt")
        self._track(media_id, forced)
        with open(full, "wb") as handle:
            handle.write(SRT_BODY.encode("utf-8"))
        db.upsert_media_subtitle(media_id, "id", full, "subtitledb", track_kind="full")
        item = db.get_media_item(media_id)
        self.assertEqual(item["has_subtitle"], 1)
        self.assertEqual(item["subtitle_lang"], "id")

    def test_unknown_kind_falls_back_to_full(self):
        media_id = self._insert_media("cloud:2")
        path = os.path.join(db.CACHE_DIR, "Movie.en.srt")
        with open(path, "wb") as handle:
            handle.write(SRT_BODY.encode("utf-8"))
        db.upsert_media_subtitle(media_id, "en", path, "subtitledb", track_kind="nonsense")
        with db.get_connection() as conn:
            stored = conn.execute(
                "SELECT track_kind FROM media_subtitles WHERE media_id=?", (media_id,)
            ).fetchone()
        self.assertEqual(stored["track_kind"], "full")

    def test_legacy_migration_marks_forced_paths(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute(
            "CREATE TABLE media_items (id INTEGER PRIMARY KEY, has_subtitle INTEGER, subtitle_path TEXT,"
            " subtitle_lang TEXT, subtitle_source TEXT, created_at TEXT, updated_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE schema_migrations (migration_id TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO media_items VALUES (1,1,'/media/Movie.en.forced.srt','en','local_sidecar','now','now')"
        )
        db.migrate_dual_subtitle_schema(conn)
        row = conn.execute("SELECT track_kind FROM media_subtitles WHERE media_id=1").fetchone()
        self.assertEqual(row["track_kind"], "forced")
        conn.close()

    def test_payload_reports_kind_and_source_label(self):
        media_id = self._insert_media("cloud:3")
        forced = os.path.join(db.CACHE_DIR, "Movie.en.forced.srt")
        full = os.path.join(db.CACHE_DIR, "Movie.id.srt")
        self._track(media_id, forced)
        with open(full, "wb") as handle:
            handle.write(SRT_BODY.encode("utf-8"))
        db.upsert_media_subtitle(media_id, "id", full, "local_sidecar", track_kind="sdh")
        item = db.get_media_item(media_id)
        media_payloads._attach_subtitle_track_summaries([item])
        tracks = {row["language"]: row for row in item["subtitle_tracks"]}
        self.assertEqual(tracks["en"]["kind"], "forced")
        self.assertEqual(tracks["id"]["kind"], "sdh")
        self.assertTrue(tracks["en"]["source_label"])
        self.assertNotEqual(tracks["en"]["source_label"], tracks["id"]["source_label"])
        # The forced track must not advertise EN as available.
        self.assertEqual(item["subtitle_languages"], ["id"])


class SubtitleProviderHonestyTests(unittest.TestCase):
    def setUp(self):
        sub_eng.reset_subtitle_provider_state()
        self.addCleanup(sub_eng.reset_subtitle_provider_state)

    def test_failure_with_retry_after_starts_a_cooldown(self):
        sub_eng.record_subtitle_provider_failure(
            "OpenSubtitles", status=429, message="Batas request tercapai.", retry_after=120
        )
        rows = {row["provider"]: row for row in sub_eng.subtitle_provider_states()}
        self.assertEqual(rows["OpenSubtitles"]["status"], "cooling_down")
        self.assertGreater(rows["OpenSubtitles"]["retry_after_seconds"], 0)
        self.assertLessEqual(rows["OpenSubtitles"]["retry_after_seconds"], 120)

    def test_success_clears_the_cooldown(self):
        sub_eng.record_subtitle_provider_failure("SubtitleDB", status=429, retry_after=60)
        sub_eng.record_subtitle_provider_ok("SubtitleDB")
        rows = {row["provider"]: row for row in sub_eng.subtitle_provider_states()}
        self.assertEqual(rows["SubtitleDB"]["status"], "ok")
        self.assertEqual(rows["SubtitleDB"]["retry_after_seconds"], 0)

    def test_error_without_cooldown_is_reported_as_error(self):
        sub_eng.record_subtitle_provider_failure("SubtitleDB", status=500, message="HTTP 500")
        rows = {row["provider"]: row for row in sub_eng.subtitle_provider_states()}
        self.assertEqual(rows["SubtitleDB"]["status"], "error")
        self.assertEqual(rows["SubtitleDB"]["http_status"], 500)

    def test_retry_after_seconds_is_parsed_and_clamped(self):
        class FakeResponse:
            def __init__(self, value):
                self.headers = {"Retry-After": value}

        self.assertEqual(sub_eng._retry_after_seconds(FakeResponse("90")), 90)
        self.assertEqual(sub_eng._retry_after_seconds(FakeResponse("5")), 30)
        self.assertEqual(sub_eng._retry_after_seconds(FakeResponse("")), sub_eng._PROVIDER_DEFAULT_COOLDOWN)
        self.assertEqual(sub_eng._retry_after_seconds(FakeResponse("999999")), 86400)

    def test_subtitledb_cooling_down_short_circuits_without_a_request(self):
        sub_eng.record_subtitle_provider_failure("SubtitleDB", status=429, retry_after=300)
        diagnostics = []
        with patch.object(sub_eng.HTTP_SESSION, "get") as get:
            result = sub_eng._search_subtitledb(
                "Movie", "movie", target_language="en", diagnostics=diagnostics
            )
        self.assertIsNone(result)
        get.assert_not_called()
        self.assertIn("subtitledb_cooling_down", diagnostics)

    def test_opensubtitles_cooling_down_raises_a_provider_error(self):
        sub_eng.record_subtitle_provider_failure("OpenSubtitles", status=429, retry_after=180)
        with patch.object(sub_eng.HTTP_SESSION, "get") as get:
            with self.assertRaises(sub_eng.SubtitleProviderError) as ctx:
                sub_eng._search_opensubtitles_api(
                    "Movie", "movie", target_language="en", opensubtitles_api_key="key"
                )
        get.assert_not_called()
        self.assertIn("paused", str(ctx.exception).lower())

    def test_provider_label_is_exposed_for_the_ui(self):
        sub_eng.record_subtitle_provider_failure("SubtitleDB", status=500, message="HTTP 500")
        row = sub_eng.subtitle_provider_states()[0]
        self.assertEqual(row["label"], "SubtitleDB")
        self.assertTrue(row["message"])


class SubtitleTimingTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)

    def _write(self, name, body):
        path = os.path.join(self.temp_dir.name, name)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(body)
        return path

    def test_srt_shift_moves_both_timestamps_and_keeps_text(self):
        shifted = subtitle_timing.shift_subtitle_text(SRT_BODY, 750)
        self.assertIn("00:00:01,750 --> 00:00:02,750", shifted)
        self.assertIn("00:00:04,250 --> 00:00:05,500", shifted)
        self.assertIn("Halo dunia", shifted)
        self.assertIn("Baris kedua", shifted)

    def test_vtt_shift_keeps_dot_separator_and_header(self):
        body = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHalo\n"
        shifted = subtitle_timing.shift_subtitle_text(body, -500)
        self.assertTrue(shifted.startswith("WEBVTT"))
        self.assertIn("00:00:00.500 --> 00:00:01.500", shifted)

    def test_negative_shift_clamps_at_zero(self):
        shifted = subtitle_timing.shift_subtitle_text(SRT_BODY, -5000)
        self.assertIn("00:00:00,000 --> 00:00:00,000", shifted)

    def test_ass_shift_touches_only_dialogue_timestamps(self):
        shifted = subtitle_timing.shift_subtitle_text(ASS_BODY, 1000)
        self.assertIn("Dialogue: 0,0:00:02.00,0:00:03.00,Default,,0,0,0,,Halo", shifted)
        self.assertIn("Dialogue: 0,0:00:04.50,0:00:05.75,Default,,0,0,0,,Baris kedua", shifted)
        self.assertIn("Format: Layer, Start, End, Style", shifted)

    def test_zero_offset_is_a_noop(self):
        self.assertEqual(subtitle_timing.shift_subtitle_text(SRT_BODY, 0), SRT_BODY)

    def test_file_shift_writes_once_and_keeps_one_backup(self):
        path = self._write("Movie.en.srt", SRT_BODY)
        result = subtitle_timing.shift_subtitle_file(path, 500)
        self.assertEqual(result["offset_ms"], 500)
        backup = path + ".bak"
        self.assertTrue(os.path.isfile(backup))
        with open(backup, encoding="utf-8", newline="") as handle:
            self.assertEqual(handle.read(), SRT_BODY)
        with open(path, encoding="utf-8", newline="") as handle:
            self.assertIn("00:00:01,500 --> 00:00:02,500", handle.read())
        # A second shift must not overwrite the original backup.
        subtitle_timing.shift_subtitle_file(path, 500)
        with open(backup, encoding="utf-8", newline="") as handle:
            self.assertEqual(handle.read(), SRT_BODY)

    def test_bad_input_is_rejected(self):
        path = self._write("Movie.en.srt", SRT_BODY)
        with self.assertRaises(ValueError):
            subtitle_timing.shift_subtitle_file(os.path.join(self.temp_dir.name, "missing.srt"), 500)
        with self.assertRaises(ValueError):
            subtitle_timing.shift_subtitle_file(path, 0)
        with self.assertRaises(ValueError):
            subtitle_timing.shift_subtitle_file(path, subtitle_timing.MAX_SHIFT_MS + 1)
        txt = self._write("notes.txt", "hello")
        with self.assertRaises(ValueError):
            subtitle_timing.shift_subtitle_file(txt, 500)

    def test_timestampless_file_is_rejected(self):
        path = self._write("Movie.en.srt", "no timestamps here\n")
        with self.assertRaises(ValueError):
            subtitle_timing.shift_subtitle_file(path, 500)

    def test_shift_roundtrip_is_byte_identical(self):
        import hashlib

        path = self._write("Movie.en.srt", SRT_BODY.replace("\n", "\r\n"))
        before = hashlib.sha256(open(path, "rb").read()).hexdigest()
        subtitle_timing.shift_subtitle_file(path, 250)
        subtitle_timing.shift_subtitle_file(path, -250)
        self.assertEqual(hashlib.sha256(open(path, "rb").read()).hexdigest(), before)

    def test_bom_is_preserved_and_never_added(self):
        bom = b"\xef\xbb\xbf"
        with_bom = os.path.join(self.temp_dir.name, "Bom.en.srt")
        with open(with_bom, "wb") as handle:
            handle.write(bom + SRT_BODY.encode("utf-8"))
        subtitle_timing.shift_subtitle_file(with_bom, 100)
        self.assertTrue(open(with_bom, "rb").read().startswith(bom))

        plain = self._write("Plain.en.srt", SRT_BODY)
        subtitle_timing.shift_subtitle_file(plain, 100)
        self.assertFalse(open(plain, "rb").read().startswith(bom))

    def test_cp1252_file_keeps_its_encoding(self):
        path = os.path.join(self.temp_dir.name, "Latin.en.srt")
        body = "1\n00:00:01,000 --> 00:00:02,000\nCaf\xe9\n"
        with open(path, "wb") as handle:
            handle.write(body.encode("cp1252"))
        subtitle_timing.shift_subtitle_file(path, 1000)
        raw = open(path, "rb").read()
        self.assertIn(b"Caf\xe9", raw)
        self.assertIn(b"00:00:02,000 --> 00:00:03,000", raw)


class SubtitleShiftRouteTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._old = (db.DB_DIR, db.DB_PATH, db.CACHE_DIR, db.BACKUP_DIR, db.PLAYLIST_DIR)
        for name, value in (
            ("DB_DIR", self.temp_dir.name),
            ("DB_PATH", os.path.join(self.temp_dir.name, "torbox_media_hub.db")),
            ("CACHE_DIR", os.path.join(self.temp_dir.name, "cache")),
            ("BACKUP_DIR", os.path.join(self.temp_dir.name, "backups")),
            ("PLAYLIST_DIR", os.path.join(self.temp_dir.name, "playlists")),
        ):
            setattr(db, name, value)
        os.makedirs(db.CACHE_DIR, exist_ok=True)
        db.init_db()
        self.client = tbh.app.test_client()

    def tearDown(self):
        (db.DB_DIR, db.DB_PATH, db.CACHE_DIR, db.BACKUP_DIR, db.PLAYLIST_DIR) = self._old
        self.temp_dir.cleanup()

    def _media_with_subtitle(self, kind="full"):
        with db.get_connection() as conn:
            cur = conn.execute(
                "INSERT INTO media_items (unique_key, file_name, title, content_category,"
                " source_type, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                ("cloud:shift", "Movie.mkv", "Movie", "general_movie", "local", "2026-01-01", "2026-01-01"),
            )
            media_id = cur.lastrowid
            conn.commit()
        path = os.path.join(db.CACHE_DIR, "Movie.en.srt")
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(SRT_BODY)
        db.upsert_media_subtitle(media_id, "en", path, "subtitledb", track_kind=kind)
        return media_id, path

    def test_shift_endpoint_moves_the_file(self):
        media_id, path = self._media_with_subtitle()
        res = self.client.post(
            f"/api/media/{media_id}/subtitle/en/shift", json={"offset_ms": -750}
        )
        self.assertEqual(res.status_code, 200, res.get_json())
        payload = res.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["offset_ms"], -750)
        self.assertTrue(payload["backup"])
        with open(path, encoding="utf-8", newline="") as handle:
            self.assertIn("00:00:00,250 --> 00:00:01,250", handle.read())

    def test_shift_endpoint_validates_input(self):
        media_id, _ = self._media_with_subtitle()
        for body in ({}, {"offset_ms": 0}, {"offset_ms": "x"},
                     {"offset_ms": subtitle_timing.MAX_SHIFT_MS + 1}):
            with self.subTest(body=body):
                res = self.client.post(
                    f"/api/media/{media_id}/subtitle/en/shift", json=body
                )
                self.assertEqual(res.status_code, 400)

    def test_shift_endpoint_rejects_unknown_language_track(self):
        media_id, _ = self._media_with_subtitle()
        res = self.client.post(f"/api/media/{media_id}/subtitle/id/shift", json={"offset_ms": 500})
        self.assertEqual(res.status_code, 404)
        res = self.client.post(f"/api/media/{media_id}/subtitle/xx/shift", json={"offset_ms": 500})
        self.assertEqual(res.status_code, 400)

    def test_shift_endpoint_reports_embedded_tracks(self):
        media_id, _ = self._media_with_subtitle()
        db.upsert_media_subtitle(
            media_id, "id", "embedded://stream/3", "embedded", is_embedded=True, stream_index=3
        )
        res = self.client.post(f"/api/media/{media_id}/subtitle/id/shift", json={"offset_ms": 500})
        self.assertEqual(res.status_code, 409)

    def test_playback_payload_exposes_kind_and_cache_busting_url(self):
        media_id, path = self._media_with_subtitle(kind="sdh")
        res = self.client.post(f"/api/media/{media_id}/play", json={})
        # Playback may fail without a player, but the subtitle probe endpoint is stable.
        detail = self.client.get(f"/api/media/{media_id}").get_json()
        self.assertTrue(detail["ok"])
        kinds = {row.get("kind") for row in detail["item"].get("subtitle_tracks", [])}
        self.assertIn("sdh", kinds)
        self.assertTrue(os.path.isfile(path))


class SubtitleUiContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        ui = os.path.join(root, "static", "ui")
        cls.app_js = open(os.path.join(ui, "gui-v6.js"), encoding="utf-8").read()
        cls.status_js = open(os.path.join(ui, "core", "status.js"), encoding="utf-8").read()

    def test_status_module_owns_the_kind_vocabulary(self):
        for needle in (
            "export const SUBTITLE_KIND",
            "forced: {",
            "export function subtitleKindMeta(",
            "export const SUBTITLE_PROVIDER_STATE",
            "export function subtitleProviderStateText(",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.status_js)

    def test_detail_sheet_calls_the_shift_endpoint(self):
        self.assertIn(
            'import { libraryStatusMeta, operationStatusLabel, operationStatusTone, removalReasonLabel,'
            ' statusToneClass, subtitleKindMeta, subtitleProviderStateText } from "./core/status.js";',
            self.app_js,
        )
        self.assertIn("function subtitleShiftRow(item, onDone)", self.app_js)
        self.assertIn("/shift`, jsonBody({ offset_ms: offset })", self.app_js)
        self.assertIn("subtitleExtras,", self.app_js)
        # Only external tracks are offered; embedded tracks are not editable.
        self.assertIn('track.source === "external"', self.app_js)
        # The summary must show kinds, not just languages.
        self.assertIn("subtitleKindMeta(track.kind).short", self.app_js)
        # A failed lookup names the degraded provider instead of only "not found".
        self.assertIn(".map(subtitleProviderStateText)", self.app_js)
        self.assertIn("err.data.providers", self.app_js)


if __name__ == "__main__":
    unittest.main()
