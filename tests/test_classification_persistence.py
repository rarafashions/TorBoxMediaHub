"""Classification verdict persistence: batch reclassification and D3 registration."""
import unittest
from unittest.mock import MagicMock, patch

import app as app_module
import classification_engine as class_eng
import import_policy

class CategoryChangePolicyTests(unittest.TestCase):
    """Every verdict is recorded; only provable category moves are applied."""

    def _allowed(self, old, status="classified", new="tv_show", item=None):
        return app_module._reclassification_category_change_allowed(
            old, {"classification_status": status, "detected_category": new}, item
        )

    def test_uncategorized_rows_accept_any_classified_verdict(self):
        self.assertTrue(self._allowed("uncategorized", new="general_movie"))
        self.assertTrue(self._allowed("", new="jav"))

    def test_uncategorized_row_accepts_verdict_even_when_provider_source(self):
        # An empty bucket is provisional even when a provider was configured.
        self.assertTrue(
            self._allowed("uncategorized", new="general_movie", item={"metadata_source": "tmdb"})
        )
        self.assertTrue(
            self._allowed("", new="anime", item={"metadata_source": "anilist"})
        )

    def test_uncategorized_provider_source_is_still_evidence_backed(self):
        self.assertTrue(
            import_policy._row_category_is_evidence_backed({"metadata_source": "tmdb"})
        )

    def test_needs_review_never_moves_a_category(self):
        self.assertFalse(self._allowed("tv_show", status="needs_review", new="tv_show"))
        self.assertFalse(self._allowed("general_movie", status="needs_review", new="indo"))

    def test_episodic_family_can_be_refined_but_not_demoted(self):
        self.assertTrue(self._allowed("tv_show", new="anime"))
        self.assertTrue(self._allowed("anime", new="donghua"))
        self.assertFalse(self._allowed("tv_show", new="general_movie"))

    def test_general_movie_accepts_episodic_or_adult_verdicts(self):
        self.assertTrue(self._allowed("general_movie", new="tv_show"))
        self.assertTrue(self._allowed("general_movie", new="english_adult"))
        self.assertTrue(self._allowed("general_movie", new="indo"))
        self.assertFalse(self._allowed("general_movie", new="general_movie"))

    def test_manifest_categories_are_never_rewritten_by_the_batch(self):
        self.assertFalse(self._allowed("indo_movie", new="general_movie"))
        self.assertFalse(self._allowed("donghua", new="tv_show"))

    def test_adult_rows_accept_adult_refinements(self):
        self.assertTrue(self._allowed("english_adult", new="indo"))
        # JAV is a sticky manifest category: automatic passes never move it.
        self.assertFalse(self._allowed("jav", new="english_adult"))

    def test_provider_backed_rows_keep_their_category(self):
        tmdb_row = {"metadata_source": "tmdb", "code_id": None}
        self.assertFalse(self._allowed("tv_show", new="anime", item=tmdb_row))
        self.assertFalse(self._allowed("general_movie", new="tv_show", item=tmdb_row))
        self.assertFalse(
            self._allowed("general_movie", new="tv_show", item={"metadata_source": "anilist"})
        )

    def test_adult_evidence_promotes_even_a_provider_backed_row(self):
        tmdb_row = {"metadata_source": "tmdb"}
        self.assertTrue(self._allowed("general_movie", new="indo", item=tmdb_row))
        self.assertTrue(self._allowed("general_movie", new="jav", item=tmdb_row))

    def test_validated_code_pins_a_jav_row(self):
        self.assertFalse(
            self._allowed("jav", new="english_adult", item={"metadata_source": "javdatabase", "code_id": "SNOS-338"})
        )

    def test_english_adult_from_manifest_may_be_promoted_to_indo(self):
        roxxy_row = {"metadata_source": "roxxy"}
        self.assertTrue(self._allowed("english_adult", new="indo", item=roxxy_row))

    def test_indo_keywords_rescue_a_misfiled_english_adult_row(self):
        # The exact user complaint: indentifier keywords present but the row is
        # stored as english_adult. The deterministic Indo verdict must move it.
        for filename, meta in (
            ("lagi selingkuh sama tetangga panlok full 1080p.mp4", None),
            ("Finally Able To Enjoy Beauty Again.mp4",
             {"genres": ["homemade", "bokep indo", "blowjob"]}),
        ):
            with self.subTest(filename=filename):
                verdict = class_eng.classify_media(filename, "", metadata=meta or {})
                self.assertEqual(verdict["detected_category"], "indo", verdict)
                guarded = app_module._guard_adult_reclassification(
                    {"content_category": "english_adult"}, verdict
                )
                self.assertTrue(
                    app_module._reclassification_category_change_allowed(
                        "english_adult", guarded, {"metadata_source": "filename_parser"}
                    ),
                    "Indo evidence must correct an english_adult row",
                )

    def test_correct_english_adult_row_is_not_moved(self):
        # A genuine English Adult row keeps its category: the guard's only job is
        # to stop the classifier from doing harm, never to re-file on its own.
        verdict = class_eng.classify_media(
            "Brazzers - Hot Scene.mp4", "", metadata={"studio": "Brazzers"}
        )
        self.assertEqual(verdict["detected_category"], "english_adult")
        self.assertFalse(
            app_module._reclassification_category_change_allowed(
                "english_adult", verdict, {"metadata_source": "tmdb"}
            )
        )

    def test_weak_indo_clue_leaves_english_adult_alone(self):
        verdict = class_eng.classify_media("Tante malam minggu.mp4", "")
        self.assertNotEqual(verdict["detected_category"], "indo", verdict)
        guarded = app_module._guard_adult_reclassification(
            {"content_category": "english_adult"}, verdict
        )
        self.assertFalse(
            app_module._reclassification_category_change_allowed(
                "english_adult", guarded, {"metadata_source": "filename_parser"}
            )
        )

    def test_explicit_indo_identity_promotes_english_adult_row(self):
        verdict = class_eng.classify_media("Hot Indonesian Girl Scene.mp4", "")
        self.assertEqual(verdict["detected_category"], "indo", verdict)
        self.assertEqual(verdict["classification_method"], "indo_keyword_classifier")
        guarded = app_module._guard_adult_reclassification(
            {"content_category": "english_adult"}, verdict
        )
        self.assertTrue(
            app_module._reclassification_category_change_allowed(
                "english_adult", guarded, {"metadata_source": "filename_parser"}
            ),
            "Explicit Indonesian identity must correct an english_adult row",
        )

    # ── G-1 regression: adult provider evidence blocks demotion ──────────

    def test_adult_provider_row_is_not_demoted_by_thinner_reclassification(self):
        """An english_adult row backed by an adult provider keeps its category
        even when the classifier returns a non-adult verdict from the thinner
        stored fields (e.g. empty studio)."""
        for source in ("adult_scene_parser", "roxxy", "theporndb", "adult_nzb",
                       "drunkenslug", "stashdb"):
            with self.subTest(metadata_source=source):
                item = {"content_category": "english_adult",
                        "metadata_source": source}
                # classifier returns general_movie because stored studio is empty
                result = {"classification_status": "classified",
                          "detected_category": "general_movie",
                          "classification_method": "title_plus_year"}
                guarded = app_module._guard_adult_reclassification(item, result)
                self.assertEqual(guarded["classification_status"], "classified",
                                 f"{source} row must stay classified, got {guarded}")
                self.assertEqual(guarded["detected_category"], "general_movie",
                                 f"{source} row keeps classifier verdict")

    def test_non_evidence_backed_adult_row_still_demoted(self):
        """An english_adult row with no provider evidence (metadata_source='none'
        or 'filename_parser') is still demoted to needs_review when the
        classifier disagrees."""
        for source in ("none", "filename_parser", "", "uncategorized"):
            with self.subTest(metadata_source=source):
                item = {"content_category": "english_adult",
                        "metadata_source": source}
                result = {"classification_status": "classified",
                          "detected_category": "general_movie",
                          "classification_method": "title_plus_year"}
                guarded = app_module._guard_adult_reclassification(item, result)
                self.assertEqual(guarded["classification_status"], "needs_review",
                                 f"{source!r} row must stay needs_review, got {guarded}")
                self.assertIsNone(guarded["detected_category"])

    def test_non_adult_evidence_backed_row_not_affected(self):
        """A general_movie with tmdb source is unrelated — the guard only
        changes behaviour for adult categories.  Non-adult provider rows
        keep their existing preservation path."""
        item = {"content_category": "general_movie", "metadata_source": "tmdb"}
        # classifier returns tv_show — the guard does NOT fire because
        # old_category is not adult
        result = {"classification_status": "classified",
                  "detected_category": "tv_show"}
        guarded = app_module._guard_adult_reclassification(item, result)
        self.assertEqual(guarded["classification_status"], "classified")
        self.assertEqual(guarded["detected_category"], "tv_show")


class EvidenceBackedCategoryTests(unittest.TestCase):
    """A provider category survives a thinner second read."""

    def _preserve(self, old, item, status="needs_review", verdict=None):
        return app_module._preserve_evidence_backed_category(
            old, item, {"classification_status": status, "detected_category": verdict}
        )

    def test_provider_row_gets_a_kept_verdict(self):
        kept = self._preserve("tv_show", {"metadata_source": "tmdb"})
        self.assertEqual(kept["classification_status"], "classified")
        self.assertEqual(kept["detected_category"], "tv_show")
        self.assertEqual(kept["classification_method"], "kept_stored_category")

    def test_agreeing_verdict_is_left_alone(self):
        result = {"classification_status": "classified", "detected_category": "tv_show"}
        self.assertIs(
            app_module._preserve_evidence_backed_category("tv_show", {"metadata_source": "tmdb"}, result),
            result,
        )

    def test_weak_adult_manifest_and_uncategorized_rows_are_untouched(self):
        weak = {"metadata_source": "filename_parser"}
        result = {"classification_status": "needs_review", "detected_category": None}
        for old, item in (
            ("tv_show", weak),
            ("english_adult", {"metadata_source": "theporndb"}),
            ("jav", {"metadata_source": "javdatabase"}),
            ("indo_movie", {"metadata_source": "roxxy"}),
            ("uncategorized", {"metadata_source": "tmdb"}),
        ):
            self.assertIs(
                app_module._preserve_evidence_backed_category(old, item, result), result,
                msg=old,
            )


class ReclassifyWorkerPersistenceTests(unittest.TestCase):
    def _run(self, item, verdict):
        saved = {}

        def fake_save(media_id, result, **kwargs):
            saved["media_id"] = media_id
            saved["result"] = result
            saved["kwargs"] = kwargs
            return {"id": media_id, "classification_status": result.get("classification_status")}

        task = MagicMock()
        with patch.object(app_module.db, "get_reclassify_candidates", return_value=[item]), \
                patch.object(app_module.class_eng, "classify_media", return_value=verdict), \
                patch.object(app_module.db, "save_classification_result", side_effect=fake_save), \
                patch.object(app_module.library_workers, "TASK_MGR", task):
            app_module._classify_pending_worker()
        return saved, task

    def test_status_is_recorded_without_rewriting_provider_metadata(self):
        item = {
            "id": 501, "file_name": "Show.S01E01.1080p.mkv", "parent_name": "Show S01",
            "title": "Canonical Show", "normalized_title": "Canonical Show",
            "content_category": "tv_show", "has_metadata": 1, "title_is_manual": 0,
            "studio": "", "genres": [], "plot": "", "year": 2024,
        }
        verdict = {
            "classification_status": "classified", "detected_category": "general_movie",
            "normalized_title": "Show", "classification_method": "title_plus_year",
            "category_confidence": 82, "signals": [],
        }
        saved, task = self._run(item, verdict)
        self.assertEqual(saved["kwargs"]["apply_category"], False)
        self.assertEqual(saved["kwargs"]["apply_title"], False)
        self.assertEqual(saved["result"]["classification_status"], "classified")
        task.finish.assert_called_once()
        self.assertIn("1 classified", task.finish.call_args.args[0])

    def test_adult_verdict_recovers_a_general_movie_row(self):
        item = {
            "id": 502, "file_name": "Tante di Jakarta 720p.mp4", "parent_name": "",
            "title": "Tante di Jakarta", "normalized_title": None,
            "content_category": "general_movie", "has_metadata": 0, "title_is_manual": 0,
            "studio": "", "genres": [], "plot": "", "year": None,
        }
        verdict = {
            "classification_status": "classified", "detected_category": "indo",
            "normalized_title": "Tante di Jakarta", "classification_method": "indo_keyword_classifier",
            "category_confidence": 88, "signals": ["indo:title"],
        }
        saved, task = self._run(item, verdict)
        self.assertEqual(saved["kwargs"]["apply_category"], True)
        self.assertEqual(saved["kwargs"]["apply_title"], True)
        self.assertEqual(saved["result"]["detected_category"], "indo")

    def test_stored_jav_code_wins_over_a_weaker_adult_verdict(self):
        item = {
            "id": 504, "file_name": "SNOS-338.mkv", "parent_name": "",
            "title": "JAV Title", "normalized_title": None,
            "content_category": "jav", "has_metadata": 1, "title_is_manual": 0,
            "metadata_source": "javdatabase", "code_id": "SNOS-338",
            "studio": "", "genres": [], "plot": "", "year": 2024,
        }
        verdict = {
            "classification_status": "classified", "detected_category": "english_adult",
            "normalized_title": "JAV Title", "classification_method": "explicit_adult_keyword",
            "category_confidence": 90, "signals": [],
        }
        saved, task = self._run(item, verdict)
        self.assertEqual(saved["result"]["detected_category"], "jav")
        self.assertEqual(saved["result"]["classification_method"], "stored_jav_code")
        self.assertEqual(saved["kwargs"]["apply_category"], False)
        self.assertEqual(saved["result"]["classification_status"], "classified")

    def test_jav_without_code_keeps_category_and_flags_review(self):
        item = {
            "id": 505, "file_name": "unknown-release.mkv", "parent_name": "",
            "title": "Unknown JAV", "normalized_title": None,
            "content_category": "jav", "has_metadata": 0, "title_is_manual": 0,
            "metadata_source": "jav_code_parser", "code_id": None,
            "studio": "", "genres": [], "plot": "", "year": None,
        }
        verdict = {
            "classification_status": "classified", "detected_category": "general_movie",
            "normalized_title": "Unknown JAV", "classification_method": "title_plus_year",
            "category_confidence": 82, "signals": [],
        }
        saved, task = self._run(item, verdict)
        self.assertEqual(saved["kwargs"]["apply_category"], False)
        self.assertEqual(saved["result"]["classification_status"], "needs_review")
        self.assertIsNone(saved["result"]["detected_category"])
        self.assertIn("1 needs review", task.finish.call_args.args[0])

    def test_filename_parsed_jav_code_still_needs_verification(self):
        item = {
            "id": 509, "file_name": "IMJO-015.mp4", "parent_name": "",
            "title": "IMJO-015", "normalized_title": "IMJO-015",
            "content_category": "jav", "has_metadata": 0, "title_is_manual": 0,
            "metadata_source": "jav_code_parser", "code_id": "IMJO-015",
            "studio": "", "genres": [], "plot": "", "year": None,
        }
        verdict = {
            "classification_status": "needs_review", "detected_category": None,
            "normalized_title": "IMJO-015", "classification_method": "unverified_code",
            "category_confidence": 0, "signals": [],
        }
        saved, task = self._run(item, verdict)
        self.assertEqual(saved["result"]["classification_status"], "needs_review")
        self.assertEqual(saved["kwargs"]["apply_category"], False)
        self.assertIn("1 needs review", task.finish.call_args.args[0])

    def test_provider_confirmed_code_pins_jav_even_without_a_fresh_verdict(self):
        item = {
            "id": 510, "file_name": "START-672.mp4", "parent_name": "",
            "title": "START-672", "normalized_title": "START-672",
            "content_category": "jav", "has_metadata": 1, "title_is_manual": 0,
            "metadata_source": "javdatabase", "code_id": "START-672",
            "studio": "", "genres": [], "plot": "", "year": 2024,
        }
        verdict = {
            "classification_status": "needs_review", "detected_category": None,
            "normalized_title": "START-672", "classification_method": "no_engine_matched",
            "category_confidence": 0, "signals": [],
        }
        saved, task = self._run(item, verdict)
        self.assertEqual(saved["result"]["classification_status"], "classified")
        self.assertEqual(saved["result"]["detected_category"], "jav")
        self.assertEqual(saved["result"]["classification_method"], "stored_jav_code")
        self.assertEqual(saved["kwargs"]["apply_category"], False)
        self.assertIn("1 classified", task.finish.call_args.args[0])

    def test_provider_row_records_kept_category_instead_of_false_review(self):
        # A TMDb episode keeps its show category even when the stripped file name
        # no longer proves an episode; that must not enter the review queue.
        item = {
            "id": 506, "file_name": "Il Signore degli Anelli 3x01 Marnukh ITA.mkv",
            "parent_name": "", "title": "The Rings of Power", "normalized_title": "The Rings of Power",
            "content_category": "tv_show", "has_metadata": 1, "title_is_manual": 0,
            "metadata_source": "tmdb", "code_id": None,
            "studio": "", "genres": [], "plot": "", "year": 2024,
        }
        verdict = {
            "classification_status": "needs_review", "detected_category": None,
            "normalized_title": "Il Signore degli Anelli", "classification_method": "filename_parser",
            "category_confidence": 40, "signals": [],
        }
        saved, task = self._run(item, verdict)
        self.assertEqual(saved["kwargs"]["apply_category"], False)
        self.assertEqual(saved["kwargs"]["apply_title"], False)
        self.assertEqual(saved["result"]["classification_status"], "classified")
        self.assertEqual(saved["result"]["detected_category"], "tv_show")
        self.assertEqual(saved["result"]["classification_method"], "kept_stored_category")
        self.assertIn("stored_category:tv_show", saved["result"]["signals"])
        self.assertIn("1 classified", task.finish.call_args.args[0])

    def test_provider_row_with_different_verdict_keeps_its_category(self):
        item = {
            "id": 507, "file_name": "Show.S01E01.mkv", "parent_name": "",
            "title": "Show", "normalized_title": "Show",
            "content_category": "tv_show", "has_metadata": 1, "title_is_manual": 0,
            "metadata_source": "anilist", "code_id": None,
            "studio": "", "genres": [], "plot": "", "year": 2023,
        }
        verdict = {
            "classification_status": "classified", "detected_category": "general_movie",
            "normalized_title": "Show", "classification_method": "title_plus_year",
            "category_confidence": 82, "signals": [],
        }
        saved, task = self._run(item, verdict)
        self.assertEqual(saved["kwargs"]["apply_category"], False)
        self.assertEqual(saved["result"]["detected_category"], "tv_show")
        self.assertIn("classifier_verdict:general_movie", saved["result"]["signals"])

    def test_filename_only_row_still_needs_review_when_unprovable(self):
        item = {
            "id": 508, "file_name": "unknown-scene.mp4", "parent_name": "",
            "title": "Unknown Scene", "normalized_title": None,
            "content_category": "general_movie", "has_metadata": 0, "title_is_manual": 0,
            "metadata_source": "filename_parser", "code_id": None,
            "studio": "", "genres": [], "plot": "", "year": None,
        }
        verdict = {
            "classification_status": "needs_review", "detected_category": None,
            "normalized_title": "Unknown Scene", "classification_method": "filename_parser",
            "category_confidence": 30, "signals": [],
        }
        saved, task = self._run(item, verdict)
        self.assertEqual(saved["result"]["classification_status"], "needs_review")
        self.assertIn("1 needs review", task.finish.call_args.args[0])

    def test_unmatched_movie_with_failed_enrichment_becomes_english_adult(self):
        item = {
            "id": 511, "file_name": "Hot Indian Teen Fucks Her Match In Hotel Bed.mp4",
            "parent_name": "", "title": "Hot Indian Teen Fucks Her Match In Hotel Bed",
            "normalized_title": None,
            "content_category": "general_movie", "has_metadata": 0, "title_is_manual": 0,
            "metadata_source": "filename_parser", "code_id": None,
            "poster_status": "missing", "poster_checked_at": "2026-11-27T10:00:00",
            "classification_method": "no_engine_matched",
            "studio": "", "genres": [], "plot": "", "year": None,
        }
        verdict = {
            "classification_status": "needs_review", "detected_category": None,
            "normalized_title": "Hot Indian Teen", "classification_method": "no_engine_matched",
            "category_confidence": 0, "signals": [],
        }
        saved, task = self._run(item, verdict)
        self.assertEqual(saved["kwargs"]["apply_category"], True)
        self.assertEqual(saved["result"]["classification_status"], "classified")
        self.assertEqual(saved["result"]["detected_category"], "english_adult")
        self.assertEqual(saved["result"]["classification_method"], "unmatched_adult_fallback")
        self.assertIn("no_provider_match", saved["result"]["signals"])
        self.assertIn("1 classified", task.finish.call_args.args[0])

    def test_fresh_import_is_not_filed_adult_before_enrichment_runs(self):
        item = {
            "id": 512, "file_name": "Brand New Movie 2026 1080p.mkv", "parent_name": "",
            "title": "Brand New Movie", "normalized_title": None,
            "content_category": "general_movie", "has_metadata": 0, "title_is_manual": 0,
            "metadata_source": "filename_parser", "code_id": None,
            "poster_status": "not_checked", "poster_checked_at": None,
            "classification_method": "title_plus_year",
            "studio": "", "genres": [], "plot": "", "year": 2026,
        }
        verdict = {
            "classification_status": "classified", "detected_category": "general_movie",
            "normalized_title": "Brand New Movie", "classification_method": "title_plus_year",
            "category_confidence": 82, "signals": [],
        }
        saved, task = self._run(item, verdict)
        self.assertNotEqual(saved["result"].get("classification_method"), "unmatched_adult_fallback")
        self.assertNotEqual(saved["result"].get("detected_category"), "english_adult")

    def test_manifest_category_is_kept_and_flagged_for_review(self):
        item = {
            "id": 503, "file_name": "Battle.Through.The.Heavens.E219.mkv", "parent_name": "",
            "title": "BTTH", "normalized_title": None,
            "content_category": "donghua", "has_metadata": 1, "title_is_manual": 0,
            "studio": "", "genres": [], "plot": "", "year": None,
        }
        verdict = {
            "classification_status": "classified", "detected_category": "tv_show",
            "normalized_title": "Battle Through The Heavens",
            "classification_method": "episodic_signal", "category_confidence": 90, "signals": [],
        }
        saved, task = self._run(item, verdict)
        self.assertEqual(saved["kwargs"]["apply_category"], False)
        self.assertEqual(saved["result"]["classification_status"], "needs_review")
        self.assertIsNone(saved["result"]["detected_category"])
        self.assertIn("1 needs review", task.finish.call_args.args[0])


class UnmatchedMovieFallbackTests(unittest.TestCase):
    """General Movie only holds adult scenes when no provider matched."""

    def _item(self, **overrides):
        item = {
            "content_category": "general_movie", "has_metadata": 0, "code_id": None,
            "metadata_source": "filename_parser",
            "poster_checked_at": "2026-11-27T10:00:00",
            "classification_method": "no_engine_matched",
        }
        item.update(overrides)
        return item

    def test_filename_only_movie_after_failed_enrichment_qualifies(self):
        self.assertTrue(app_module._unmatched_movie_should_be_adult(self._item()))

    def test_provider_evidence_disqualifies(self):
        self.assertFalse(app_module._unmatched_movie_should_be_adult(self._item(has_metadata=1)))
        self.assertFalse(app_module._unmatched_movie_should_be_adult(self._item(metadata_source="tmdb")))
        self.assertFalse(app_module._unmatched_movie_should_be_adult(self._item(code_id="ABC-123")))
        self.assertFalse(
            app_module._unmatched_movie_should_be_adult(
                self._item(classification_method="indo_keyword_classifier")
            )
        )

    def test_enrichment_must_have_been_attempted(self):
        self.assertFalse(
            app_module._unmatched_movie_should_be_adult(self._item(poster_checked_at=None))
        )

    def test_only_the_general_movie_bucket_qualifies(self):
        self.assertFalse(
            app_module._unmatched_movie_should_be_adult(self._item(content_category="tv_show"))
        )


if __name__ == "__main__":
    unittest.main()