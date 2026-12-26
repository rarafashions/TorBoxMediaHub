"""Scoped batch task routes and workers (media_ids validation and subset execution)."""

import unittest
from unittest.mock import patch

import app as app_module
import library_workers
import routes_tasks


class ScopedBatchTaskRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = app_module.app.test_client()

    def _post(self, path, body, found_items=None, start_return=True):
        with patch.object(routes_tasks.db, "get_media_items_by_ids", return_value=found_items or []) as lookup, \
                patch.object(routes_tasks.TASK_MGR, "start", return_value=start_return) as start, \
                patch.object(routes_tasks.TASK_MGR, "status",
                             return_value={"task_type": "batch_enrich", "running": True}), \
                patch.object(routes_tasks.job_registry, "spawn") as spawn:
            response = self.client.post(path, json=body)
        return response, lookup, start, spawn

    def test_invalid_media_ids_are_rejected_for_both_tasks(self):
        invalid_cases = (
            "not-a-list",
            [],
            [0],
            [-3],
            [True],
            [1.5],
            ["abc"],
            ["2"],
            [None],
            list(range(1, routes_tasks.MAX_BATCH_MEDIA_IDS + 2)),
        )
        for path in ("/api/tasks/batch-enrich", "/api/tasks/batch-subtitle"):
            for media_ids in invalid_cases:
                with self.subTest(path=path, media_ids=media_ids if not isinstance(media_ids, list) or len(media_ids) < 8 else "too-many"):
                    response, lookup, start, spawn = self._post(path, {"media_ids": media_ids})
                    self.assertEqual(response.status_code, 400)
                    self.assertFalse(response.get_json()["ok"])
                    lookup.assert_not_called()
                    start.assert_not_called()
                    spawn.assert_not_called()

    def test_non_object_json_bodies_are_rejected(self):
        for path in ("/api/tasks/batch-enrich", "/api/tasks/batch-subtitle"):
            with self.subTest(path=path):
                response, lookup, start, spawn = self._post(path, [1, 2])
                self.assertEqual(response.status_code, 400)
                lookup.assert_not_called()
                start.assert_not_called()
                spawn.assert_not_called()

    def test_unknown_media_ids_return_404_without_starting_a_task(self):
        for path in ("/api/tasks/batch-enrich", "/api/tasks/batch-subtitle"):
            with self.subTest(path=path):
                response, lookup, start, spawn = self._post(path, {"media_ids": [9, 10]})
                self.assertEqual(response.status_code, 404)
                lookup.assert_called_once_with([9, 10])
                start.assert_not_called()
                spawn.assert_not_called()

    def test_partial_unknown_ids_run_only_found_items_and_report_ignored(self):
        response, lookup, start, spawn = self._post(
            "/api/tasks/batch-enrich",
            {"media_ids": [2, 9, 2, 5], "force": True},
            found_items=[{"id": 2}, {"id": 5}],
        )
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["media_ids"], [2, 5])
        self.assertEqual(payload["ignored_media_ids"], [9])
        self.assertEqual(payload["task"]["task_type"], "batch_enrich")
        lookup.assert_called_once_with([2, 9, 5])
        start.assert_called_once()
        spawn.assert_called_once_with(
            "batch_enrich", library_workers._batch_enrich_worker, (True, [2, 5]),
            label="Metadata enrichment",
        )

    def test_batch_subtitle_accepts_scoped_ids_and_returns_the_task(self):
        response, lookup, start, spawn = self._post(
            "/api/tasks/batch-subtitle",
            {"media_ids": [4]},
            found_items=[{"id": 4}],
        )
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["media_ids"], [4])
        self.assertEqual(payload["ignored_media_ids"], [])
        self.assertIn("task", payload)
        spawn.assert_called_once_with(
            "batch_subtitle", library_workers._batch_subtitle_worker, ([4],),
            label="Batch subtitle search",
        )

    def test_global_task_still_works_without_media_ids(self):
        response, lookup, start, spawn = self._post(
            "/api/tasks/batch-enrich", {"force": False},
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("media_ids", response.get_json())
        lookup.assert_not_called()
        spawn.assert_called_once_with(
            "batch_enrich", library_workers._batch_enrich_worker, (False, None),
            label="Metadata enrichment",
        )

    def test_running_task_rejects_a_second_scoped_request(self):
        response, _, start, spawn = self._post(
            "/api/tasks/batch-enrich",
            {"media_ids": [2]},
            found_items=[{"id": 2}],
            start_return=False,
        )
        self.assertEqual(response.status_code, 409)
        spawn.assert_not_called()


class ScopedBatchWorkerTests(unittest.TestCase):
    def test_scoped_enrich_worker_uses_only_the_selected_ids(self):
        with patch.object(library_workers.db, "query_media_items") as query, \
                patch.object(library_workers, "_enrich_ids_internal", return_value=2) as enrich, \
                patch.object(library_workers.TASK_MGR, "cancellation_requested", return_value=False), \
                patch.object(library_workers.TASK_MGR, "finish"):
            library_workers._batch_enrich_worker(force=True, media_ids=[4, 7])
        query.assert_not_called()
        enrich.assert_called_once_with([4, 7], force=True)

    def test_scoped_subtitle_worker_reads_the_selected_subset(self):
        with patch.object(library_workers.db, "get_settings", return_value={}), \
                patch.object(library_workers.db, "get_subtitle_preferences",
                             return_value={"indonesian_enabled": False}), \
                patch.object(library_workers.db, "query_media_items") as query, \
                patch.object(library_workers.db, "get_media_items_by_ids",
                             return_value=[{"id": 5, "content_category": "indo"}]) as lookup, \
                patch.object(library_workers.TASK_MGR, "finish") as finish:
            library_workers._batch_subtitle_worker(media_ids=[5])
        query.assert_not_called()
        lookup.assert_called_once_with([5])
        finish.assert_called_once()


if __name__ == "__main__":
    unittest.main()
