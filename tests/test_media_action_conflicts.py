"""ST-5: per-item media actions must not race matching background work."""

import unittest
from unittest.mock import patch

import app as tbh
import routes_media
from task_state import BackgroundTaskManager


ITEM = {
    "id": 1,
    "unique_key": "torbox:torrent:1:0",
    "file_name": "movie.mp4",
    "title": "Movie",
    "source_type": "cloud",
    "content_category": "general_movie",
    "classification_status": "classified",
}


class MediaActionConflictTests(unittest.TestCase):
    def setUp(self):
        self.mgr = BackgroundTaskManager()
        self.client = tbh.app.test_client()
        self.addCleanup(self._drain)

    def _drain(self):
        for task in self.mgr.active_tasks():
            self.mgr.mark_cancelled(task["task_id"])

    def _start(self, task_type):
        self.assertTrue(self.mgr.start(task_type, "Running"))
        return self.mgr.active_tasks()[0]["task_id"]

    def test_single_enrich_conflicts_with_active_batch_enrich(self):
        self._start("batch_enrich")
        with patch.object(routes_media, "TASK_MGR", self.mgr), \
                patch.object(routes_media.db, "get_media_item", return_value=dict(ITEM)), \
                patch.object(routes_media.meta_eng, "enrich_media_item") as enrich:
            response = self.client.post("/api/media/1/enrich")
        self.assertEqual(response.status_code, 409)
        body = response.get_json()
        self.assertEqual(body["active_task"]["task_type"], "batch_enrich")
        enrich.assert_not_called()

    def test_single_enrich_conflicts_with_running_inventory_task(self):
        self._start("scan_local")
        with patch.object(routes_media, "TASK_MGR", self.mgr), \
                patch.object(routes_media.db, "get_media_item", return_value=dict(ITEM)), \
                patch.object(routes_media.meta_eng, "enrich_media_item") as enrich:
            response = self.client.post("/api/media/1/enrich")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["active_task"]["task_type"], "scan_local")
        enrich.assert_not_called()

    def test_single_subtitle_conflicts_with_active_batch_subtitle(self):
        self._start("batch_subtitle")
        with patch.object(routes_media, "TASK_MGR", self.mgr), \
                patch.object(routes_media.db, "get_media_item", return_value=dict(ITEM)), \
                patch.object(routes_media.sub_eng, "fetch_subtitle_for_language") as fetch:
            response = self.client.post("/api/media/1/subtitle/en")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["active_task"]["task_type"], "batch_subtitle")
        fetch.assert_not_called()

    def test_single_subtitle_without_conflict_still_reaches_the_route(self):
        with patch.object(routes_media, "TASK_MGR", self.mgr), \
                patch.object(
                    routes_media.db,
                    "get_media_item",
                    side_effect=[dict(ITEM), dict(ITEM)],
                ), \
                patch.object(routes_media.db, "get_media_subtitles", return_value=[]), \
                patch.object(routes_media, "_restore_roxxy_manifest_provenance", side_effect=lambda it: it), \
                patch.object(routes_media.sub_eng, "fetch_subtitle_for_language", return_value=None) as fetch, \
                patch.object(routes_media.db, "get_settings", return_value={}), \
                patch.object(routes_media.db, "record_media_process_event"), \
                patch.object(routes_media.sub_eng, "subtitle_provider_states", return_value={}):
            response = self.client.post("/api/media/1/subtitle/en")
        self.assertEqual(response.status_code, 404)
        fetch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
