"""Default batch targets skip needs_review/uncategorized rows; explicit ids bypass."""

import unittest
from unittest.mock import patch

import library_workers


class _FakeTaskManager:
    def __init__(self):
        self.updates = []
        self.finished = []

    def update(self, **kwargs):
        self.updates.append(kwargs)

    def finish(self, message):
        self.finished.append(message)

    def cancellation_requested(self):
        return False


ITEMS = [
    {"id": 1, "file_name": "One.mkv", "classification_status": "classified", "content_category": "general_movie"},
    {"id": 2, "file_name": "Two.mkv", "classification_status": "manually_classified", "content_category": "tv_show"},
    {"id": 3, "file_name": "Three.mkv", "classification_status": "needs_review", "content_category": "general_movie"},
    {"id": 4, "file_name": "Four.mkv", "classification_status": "classified", "content_category": "uncategorized"},
    {"id": 5, "file_name": "Five.mkv", "classification_status": "pending", "content_category": "general_movie"},
]


class BatchTargetingTests(unittest.TestCase):
    def test_global_enrich_skips_needs_review_and_uncategorized(self):
        task = _FakeTaskManager()
        with patch.object(library_workers.db, "query_media_items", return_value=list(ITEMS)), \
                patch.object(library_workers, "_enrich_ids_internal", return_value=3) as enrich, \
                patch("artists_service.sync_artists_safe"), \
                patch.object(library_workers, "TASK_MGR", task):
            library_workers._batch_enrich_worker(force=False, media_ids=None)
        enrich.assert_called_once_with([1, 2, 5], force=False)

    def test_explicit_enrich_ids_bypass_category_gate(self):
        task = _FakeTaskManager()
        with patch.object(library_workers.db, "query_media_items") as query, \
                patch.object(library_workers, "_enrich_ids_internal", return_value=2) as enrich, \
                patch("artists_service.sync_artists_safe"), \
                patch.object(library_workers, "TASK_MGR", task):
            library_workers._batch_enrich_worker(force=False, media_ids=[3, 4])
        query.assert_not_called()
        enrich.assert_called_once_with([3, 4], force=False)

    def test_global_subtitle_batch_skips_needs_review_and_uncategorized(self):
        task = _FakeTaskManager()
        fetched = []

        def fake_fetch(item, language, **kwargs):
            fetched.append(int(item["id"]))
            return None

        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(library_workers.db, "get_settings", return_value={}), \
                patch.object(
                    library_workers.db,
                    "get_subtitle_preferences",
                    return_value={"indonesian_enabled": False},
                ), \
                patch.object(library_workers.db, "query_media_items", return_value=list(ITEMS)), \
                patch.object(library_workers.db, "verify_subtitle_files"), \
                patch.object(library_workers.db, "get_media_subtitles", return_value=[]), \
                patch.object(library_workers.db, "get_subtitle_language_stats",
                             return_value={"ready": 0, "complete": 0}), \
                patch.object(library_workers.db, "record_media_process_event"), \
                patch.object(library_workers.dual_subs, "filter_usable_subtitle_tracks",
                             return_value=[]), \
                patch.object(library_workers.dual_subs, "plan_missing_languages",
                             return_value=["en"]), \
                patch.object(library_workers.dual_subs, "subtitle_status",
                             return_value="Missing English"), \
                patch.object(library_workers.dual_subs, "scan_item_subtitles",
                             return_value=[]), \
                patch.object(library_workers.sub_eng, "fetch_subtitle_for_language",
                             side_effect=fake_fetch):
            result = library_workers._execute_subtitle_batch(media_ids=None)

        self.assertEqual(sorted(fetched), [1, 2, 5])
        self.assertEqual(result["processed"], 3)

    def test_scoped_subtitle_batch_skips_needs_review_and_uncategorized(self):
        task = _FakeTaskManager()
        fetched = []

        def fake_fetch(item, language, **kwargs):
            fetched.append(int(item["id"]))
            return None

        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(library_workers.db, "get_settings", return_value={}), \
                patch.object(
                    library_workers.db,
                    "get_subtitle_preferences",
                    return_value={"indonesian_enabled": False},
                ), \
                patch.object(library_workers.db, "query_media_items") as query, \
                patch.object(
                    library_workers.db,
                    "get_media_items_by_ids",
                    return_value=list(ITEMS),
                ) as lookup, \
                patch.object(library_workers.db, "verify_subtitle_files"), \
                patch.object(library_workers.db, "get_media_subtitles", return_value=[]), \
                patch.object(library_workers.db, "get_subtitle_language_stats",
                             return_value={"ready": 0, "complete": 0}), \
                patch.object(library_workers.db, "record_media_process_event"), \
                patch.object(library_workers.dual_subs, "filter_usable_subtitle_tracks",
                             return_value=[]), \
                patch.object(library_workers.dual_subs, "plan_missing_languages",
                             return_value=["en"]), \
                patch.object(library_workers.dual_subs, "subtitle_status",
                             return_value="Missing English"), \
                patch.object(library_workers.dual_subs, "scan_item_subtitles",
                             return_value=[]), \
                patch.object(library_workers.sub_eng, "fetch_subtitle_for_language",
                             side_effect=fake_fetch):
            result = library_workers._execute_subtitle_batch(media_ids=[1, 2, 3, 4, 5])

        query.assert_not_called()
        lookup.assert_called_once_with([1, 2, 3, 4, 5])
        self.assertEqual(sorted(fetched), [1, 2, 5])
        self.assertEqual(result["processed"], 3)
        self.assertEqual(result["ineligible_skipped"], 2)

    def test_scoped_subtitle_batch_only_ineligible_ids_starts_no_work(self):
        task = _FakeTaskManager()
        no_fetch = []
        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(library_workers.db, "get_settings", return_value={}), \
                patch.object(
                    library_workers.db,
                    "get_subtitle_preferences",
                    return_value={"indonesian_enabled": False},
                ), \
                patch.object(
                    library_workers.db,
                    "get_media_items_by_ids",
                    return_value=[ITEMS[2], ITEMS[3]],
                ) as lookup, \
                patch.object(library_workers.db, "verify_subtitle_files") as verify, \
                patch.object(library_workers.sub_eng, "fetch_subtitle_for_language",
                             side_effect=lambda *a, **k: no_fetch.append(True)):
            result = library_workers._execute_subtitle_batch(media_ids=[3, 4])
        lookup.assert_called_once_with([3, 4])
        verify.assert_not_called()
        self.assertEqual(no_fetch, [])
        self.assertEqual(result["processed"], 0)
        self.assertEqual(result["ineligible_skipped"], 2)
        self.assertIn("needs_review/uncategorized", result["summary"])


if __name__ == "__main__":
    unittest.main()
