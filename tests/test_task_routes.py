"""Task API routes: list, detail, result retention, specific cancel."""

import unittest
from unittest.mock import patch

import app as app_module
import routes_tasks
from task_state import BackgroundTaskManager


class TaskRouteTests(unittest.TestCase):
    def setUp(self):
        self.mgr = BackgroundTaskManager()
        self.client = app_module.app.test_client()
        self.addCleanup(self._drain)

    def _drain(self):
        for task in self.mgr.active_tasks():
            self.mgr.mark_cancelled(task["task_id"])

    def _start(self, task_type="news_refresh", message="Refresh"):
        self.assertTrue(self.mgr.start(task_type, message))
        return self.mgr.active_tasks()[0]["task_id"]

    def test_list_and_detail(self):
        task_id = self._start()
        with patch.object(routes_tasks, "TASK_MGR", self.mgr):
            listing = self.client.get("/api/tasks").get_json()
            detail = self.client.get(f"/api/tasks/{task_id}").get_json()
        self.assertTrue(listing["ok"])
        self.assertEqual([t["task_id"] for t in listing["tasks"]], [task_id])
        self.assertEqual(detail["task"]["task_id"], task_id)

    def test_unknown_task_is_404(self):
        with patch.object(routes_tasks, "TASK_MGR", self.mgr):
            self.assertEqual(self.client.get("/api/tasks/missing").status_code, 404)
            self.assertEqual(self.client.post("/api/tasks/missing/cancel").status_code, 404)
            self.assertEqual(self.client.get("/api/tasks/missing/result").status_code, 404)

    def test_result_is_409_while_running_and_200_after_finish(self):
        task_id = self._start()
        with patch.object(routes_tasks, "TASK_MGR", self.mgr):
            self.assertEqual(self.client.get(f"/api/tasks/{task_id}/result").status_code, 409)
            self.mgr.set_result({"answer": 42})
            self.mgr.finish("Done")
            response = self.client.get(f"/api/tasks/{task_id}/result")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["result"], {"answer": 42})

    def test_cancel_specific_task(self):
        task_id = self._start("batch_enrich")
        with patch.object(routes_tasks, "TASK_MGR", self.mgr):
            response = self.client.post(f"/api/tasks/{task_id}/cancel")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["task"]["cancel_requested"])
        self.assertEqual(response.get_json()["task"]["status"], "cancelling")

    def test_cancel_finished_or_non_cancellable_is_409(self):
        task_id = self._start("library_maintenance")
        with patch.object(routes_tasks, "TASK_MGR", self.mgr):
            self.assertEqual(self.client.post(f"/api/tasks/{task_id}/cancel").status_code, 409)
        self.mgr.finish("Done")
        with patch.object(routes_tasks, "TASK_MGR", self.mgr):
            self.assertEqual(self.client.post(f"/api/tasks/{task_id}/cancel").status_code, 409)

    def test_retry_cloud_inspection_records_retry_task_type(self):
        with patch.object(routes_tasks, "TASK_MGR", self.mgr), patch.object(
            routes_tasks.job_registry, "spawn"
        ) as spawn:
            response = self.client.post("/api/tasks/retry-cloud-inspection", json={})
        self.assertEqual(response.status_code, 200)
        task = response.get_json()["task"]
        self.assertEqual(task["task_type"], "retry_builtin_cloud")
        self.assertEqual(task["label"], "Retry cloud inspection")
        self.assertTrue(task["cancellable"])
        spawn.assert_called_once()
        self.assertEqual(spawn.call_args.args[0], "retry_builtin_cloud")
        with patch.object(routes_tasks, "TASK_MGR", self.mgr):
            listing = self.client.get("/api/tasks").get_json()
        self.assertEqual([t["task_type"] for t in listing["tasks"]], ["retry_builtin_cloud"])

    def test_legacy_cancel_accepts_task_id_in_body(self):
        task_id = self._start("batch_enrich", "First")
        with patch.object(routes_tasks, "TASK_MGR", self.mgr):
            response = self.client.post("/api/tasks/cancel", json={"task_id": task_id})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.mgr.get_task(task_id)["cancel_requested"])


if __name__ == "__main__":
    unittest.main()
