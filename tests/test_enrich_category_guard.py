"""Enrichment must not overwrite a category that a source already decided."""

import unittest
from unittest.mock import patch

import library_workers
import metadata_engine as meta


class EnrichCategoryGuardTests(unittest.TestCase):
    def test_classified_general_movie_keeps_source_category(self):
        item = {
            "content_category": "general_movie",
            "classification_status": "classified",
            "classification_method": "title_plus_year",
            "is_adult": 0,
            "metadata_source": "tmdb",
        }
        enriched = {
            "content_category": "indo",
            "is_adult": 1,
            "metadata_source": "indo_keyword_classifier",
            "genres": ["Indo", "Adult"],
        }
        guarded = meta.apply_enrichment_category_guard(item, enriched)
        self.assertEqual(guarded["content_category"], "general_movie")
        self.assertEqual(guarded["is_adult"], 0)
        self.assertEqual(guarded["metadata_source"], "tmdb")
        self.assertNotIn("genres", guarded)

    def test_pending_uncategorized_receives_first_category(self):
        item = {
            "content_category": "uncategorized",
            "classification_status": "pending",
            "is_adult": 0,
            "metadata_source": "none",
        }
        enriched = {
            "content_category": "indo",
            "is_adult": 1,
            "metadata_source": "indo_keyword_classifier",
        }
        guarded = meta.apply_enrichment_category_guard(item, enriched)
        self.assertEqual(guarded["content_category"], "indo")
        self.assertEqual(guarded["is_adult"], 1)

    def test_source_backed_general_movie_is_preserved_even_when_pending(self):
        item = {
            "content_category": "general_movie",
            "classification_status": "pending",
            "is_adult": 0,
            "metadata_source": "tmdb",
        }
        enriched = {"content_category": "jav", "is_adult": 1, "metadata_source": "theporndb_jav"}
        guarded = meta.apply_enrichment_category_guard(item, enriched)
        self.assertEqual(guarded["content_category"], "general_movie")

    def test_preserved_category_discards_a_fallback_re_file(self):
        item = {
            "content_category": "general_movie",
            "classification_status": "classified",
            "is_adult": 0,
            "metadata_source": "tmdb",
        }
        enriched = {
            "content_category": "english_adult",
            "is_adult": 1,
            "metadata_source": "unmatched_adult_fallback",
            "genres": ["Adult"],
        }
        guarded = meta.apply_enrichment_category_guard(item, enriched)
        self.assertEqual(guarded["content_category"], "general_movie")
        self.assertEqual(guarded["is_adult"], 0)
        self.assertEqual(guarded["metadata_source"], "tmdb")
        self.assertNotIn("genres", guarded)

    def test_unmatched_adult_fallback_is_still_refinable(self):
        item = {
            "content_category": "english_adult",
            "classification_status": "classified",
            "is_adult": 1,
            "metadata_source": "unmatched_adult_fallback",
        }
        enriched = {"content_category": "general_movie", "is_adult": 0, "metadata_source": "tmdb"}
        guarded = meta.apply_enrichment_category_guard(item, enriched)
        self.assertEqual(guarded["content_category"], "general_movie")

    def test_manual_lock_preserves_even_uncategorized(self):
        item = {
            "content_category": "uncategorized",
            "classification_status": "manually_classified",
            "classification_locked": 1,
            "is_adult": 0,
        }
        enriched = {"content_category": "indo", "is_adult": 1}
        guarded = meta.apply_enrichment_category_guard(item, enriched)
        self.assertEqual(guarded["content_category"], "uncategorized")

    def test_non_provisional_categories_are_not_refiled(self):
        for category, adult in (
            ("tv_show", 0), ("jav", 1), ("english_adult", 1), ("indo", 1),
            ("donghua", 0), ("indo_movie", 0),
        ):
            with self.subTest(category=category):
                item = {
                    "content_category": category,
                    "classification_status": "classified",
                    "is_adult": adult,
                    "metadata_source": "tmdb",
                }
                enriched = {"content_category": "general_movie", "is_adult": 0}
                guarded = meta.apply_enrichment_category_guard(item, enriched)
                self.assertEqual(guarded["content_category"], category)


class EnrichPreserveCategoryTests(unittest.TestCase):
    def test_uncategorized_row_still_gets_its_first_indo_category(self):
        item = {
            "unique_key": "local:panlok.mp4",
            "file_name": "panlok viral terbaru.mp4",
            "title": "panlok viral terbaru",
            "source_type": "local",
            "content_category": "uncategorized",
            "classification_status": "pending",
            "classification_method": "",
            "is_adult": 0,
            "metadata_source": "none",
            "has_metadata": 0,
            "genres": [],
            "plot": "",
        }
        result = meta.enrich_media_item(item, {}, preserve_category=True)
        self.assertEqual(result["content_category"], "indo")
        self.assertEqual(result.get("metadata_source"), "indo_keyword_classifier")

    def test_authoritative_general_movie_skips_the_indo_shortcut(self):
        item = {
            "unique_key": "local:panlok.mp4",
            "file_name": "panlok viral terbaru.mp4",
            "title": "panlok viral terbaru",
            "source_type": "local",
            "content_category": "general_movie",
            "classification_status": "classified",
            "classification_method": "title_plus_year",
            "is_adult": 0,
            "metadata_source": "tmdb",
            "has_metadata": 1,
            "genres": [],
            "plot": "",
        }
        result = meta.enrich_media_item(item, {}, preserve_category=True)
        self.assertEqual(result["content_category"], "general_movie")
        self.assertNotEqual(
            str(result.get("metadata_source") or "").strip().lower(),
            "indo_keyword_classifier",
        )


class BatchEnrichGuardTests(unittest.TestCase):
    ITEM = {
        "id": 1,
        "unique_key": "local:test.mp4",
        "file_name": "test.mp4",
        "source_type": "local",
        "content_category": "general_movie",
        "classification_status": "classified",
        "is_adult": 0,
        "metadata_source": "tmdb",
    }
    ENRICHED = {
        "title": "test",
        "content_category": "indo",
        "is_adult": 1,
        "metadata_source": "indo_keyword_classifier",
        "genres": ["Indo", "Adult"],
    }

    def _run(self, item, enriched):
        with patch.object(library_workers.db, "get_settings", return_value={}), \
                patch.object(library_workers.db, "get_media_item", return_value=dict(item)), \
                patch.object(library_workers.meta_eng, "enrich_media_item", return_value=dict(enriched)), \
                patch.object(library_workers.db, "upsert_media_item", return_value=1) as upsert, \
                patch.object(library_workers.db, "update_media_poster_state"):
            count = library_workers._enrich_ids_internal([int(item["id"])], force=True)
        self.assertEqual(count, 1)
        return upsert.call_args[0][0]

    def test_batch_enrich_preserves_classified_source_category(self):
        captured = self._run(self.ITEM, self.ENRICHED)
        self.assertEqual(captured["content_category"], "general_movie")
        self.assertEqual(captured["is_adult"], 0)
        self.assertEqual(captured["metadata_source"], "tmdb")
        self.assertNotIn("genres", captured)

    def test_batch_enrich_may_initialize_an_uncategorized_row(self):
        item = dict(self.ITEM, content_category="uncategorized", classification_status="pending", metadata_source="none")
        captured = self._run(item, self.ENRICHED)
        self.assertEqual(captured["content_category"], "indo")
        self.assertEqual(captured["is_adult"], 1)


if __name__ == "__main__":
    unittest.main()