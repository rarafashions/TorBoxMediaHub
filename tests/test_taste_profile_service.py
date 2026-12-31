import os
import tempfile
import unittest

import database_manager as db
import smart_news_db as smart_db
import taste_profile_service as taste_svc


class TasteProfileServiceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db_dir = db.DB_DIR
        self._old_db_path = db.DB_PATH
        db.DB_DIR = self._tmp.name
        db.DB_PATH = os.path.join(self._tmp.name, "media.db")
        db.init_db()
        smart_db.init_smart_db()

    def tearDown(self):
        db.DB_DIR = self._old_db_dir
        db.DB_PATH = self._old_db_path
        self._tmp.cleanup()

    def test_build_and_score_taste_profile(self):
        with db.get_connection() as conn:
            conn.execute(
                """
                INSERT INTO media_items (
                    unique_key, file_name, title, year, director, genres_json,
                    is_adult, is_watched, rating_star, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))
                """,
                ("u1", "Inception.mkv", "Inception", 2010, "Christopher Nolan", '["Sci-Fi", "Thriller"]', 0, 1, 5),
            )
            conn.commit()

        taste_svc.record_event("general", "ai_prompt", "mind-bending sci-fi", label="Mind-bending sci-fi")
        profile_rec = taste_svc.build_taste_profile("general", force=True)
        self.assertGreaterEqual(profile_rec["signals_count"], 2)
        genres = [g["name"] for g in profile_rec["profile"]["top_genres"]]
        self.assertIn("Sci-Fi", genres)

        scored = taste_svc.score_pick_for_taste(
            {"title": "Tenet", "year": 2020, "genres": ["Sci-Fi", "Thriller"], "keywords": ["mind-bending"]},
            profile_rec,
        )
        self.assertIsNotNone(scored["taste_score"])
        self.assertGreaterEqual(scored["taste_score"], 75)
        self.assertIn("Sci-Fi", scored["taste_reason"])

        smart_db.reset_taste_data("general")
        self.assertIsNone(smart_db.get_taste_profile("general"))

    def test_explicit_feedback_replaces_previous_choice_and_changes_taste_score(self):
        like_key = taste_svc.pick_feedback_target_key("general", "Fixture Space Opera", 2024)
        same_key = taste_svc.pick_feedback_target_key("general", "  FIXTURE   SPACE OPERA ", 2024)
        self.assertEqual(like_key, same_key)
        adult_key = taste_svc.pick_feedback_target_key("adult", "Fixture Space Opera", 2024)
        self.assertNotEqual(like_key, adult_key)
        self.assertEqual(
            taste_svc.pick_feedback_target_key("general", "x" * 200 + " one", 2024),
            taste_svc.pick_feedback_target_key("general", "x" * 200 + " two", 2024),
        )
        self.assertEqual(
            taste_svc.pick_feedback_target_key("general", "Fixture", "unknown"),
            taste_svc.pick_feedback_target_key("general", "Fixture", None),
        )

        smart_db.set_pick_feedback("general", like_key, "like", label="Fixture Space Opera", metadata={"genres": ["Sci-Fi"]})
        liked_profile = taste_svc.build_taste_profile("general", force=True)
        liked = taste_svc.score_pick_for_taste(
            {"title": "Fixture Space Opera II", "genres": ["Sci-Fi"]}, liked_profile
        )
        self.assertIn("Sci-Fi", liked["taste_reason"])

        smart_db.set_pick_feedback("general", like_key, "dislike", label="Fixture Space Opera", metadata={"genres": ["Sci-Fi"]})
        disliked_profile = taste_svc.build_taste_profile("general", force=True)
        disliked = taste_svc.score_pick_for_taste(
            {"title": "Fixture Space Opera II", "genres": ["Sci-Fi"]}, disliked_profile
        )
        self.assertIn("Sci-Fi", disliked_profile["profile"]["avoid_genres"])
        self.assertLess(disliked["taste_score"], liked["taste_score"])
        self.assertIn("avoided", disliked["taste_reason"])
        self.assertEqual(smart_db.get_pick_feedback("general", [like_key]), {like_key: "dislike"})

        smart_db.set_pick_feedback("general", like_key, "clear")
        self.assertEqual(smart_db.get_pick_feedback("general", [like_key]), {})
        self.assertIsNone(smart_db.get_taste_profile("general"))


if __name__ == "__main__":
    unittest.main()
