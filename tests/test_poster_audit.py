"""Poster audit task: route contract, safe dry-run default, worker lifecycle."""

import unittest
from unittest.mock import patch

import app as app_module
import library_workers
import routes_tasks
from task_state import (
    BackgroundTaskManager,
    CANCELLABLE_TASK_TYPES,
    HEAVY_TASK_TYPES,
    LIGHT_TASK_TYPES,
    TASK_LABELS,
    TaskCancelled,
    task_label,
)


class PosterAuditRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = app_module.app.test_client()

    def _post(self, body=..., manager=None):
        manager = manager or BackgroundTaskManager()
        with patch.object(routes_tasks, "TASK_MGR", manager), patch.object(
            routes_tasks.job_registry, "spawn"
        ) as spawn:
            if body is ...:
                response = self.client.post("/api/tasks/poster-audit")
            else:
                response = self.client.post("/api/tasks/poster-audit", json=body)
        return response, manager, spawn

    def test_task_catalog_registration(self):
        self.assertIn("poster_audit", HEAVY_TASK_TYPES)
        self.assertIn("poster_audit", CANCELLABLE_TASK_TYPES)
        self.assertNotIn("poster_audit", LIGHT_TASK_TYPES)
        self.assertEqual(TASK_LABELS["poster_audit"], "Poster audit")
        self.assertEqual(task_label("poster_audit"), "Poster audit")

    def test_absent_body_defaults_to_dry_run(self):
        for label, body in (("absent", ...), ("empty", {}), ("dry_run_true", {"dry_run": True})):
            with self.subTest(body=label):
                response, _manager, spawn = self._post(body)
                self.assertEqual(response.status_code, 200)
                payload = response.get_json()
                self.assertTrue(payload["ok"])
                task = payload["task"]
                self.assertEqual(task["task_type"], "poster_audit")
                self.assertEqual(task["label"], "Poster audit")
                self.assertTrue(task["cancellable"])
                spawn.assert_called_once_with(
                    "poster_audit", library_workers._poster_audit_worker, (True,),
                    label="Poster audit",
                )

    def test_repair_requires_explicit_dry_run_false(self):
        response, _manager, spawn = self._post({"dry_run": False})
        self.assertEqual(response.status_code, 200)
        task = response.get_json()["task"]
        self.assertEqual(task["task_type"], "poster_audit")
        self.assertIn("repair", task["message"].lower())
        spawn.assert_called_once_with(
            "poster_audit", library_workers._poster_audit_worker, (False,),
            label="Poster audit",
        )

    def test_invalid_dry_run_values_are_rejected_without_starting(self):
        for body in (
            {"dry_run": "false"}, {"dry_run": "true"}, {"dry_run": 0},
            {"dry_run": 1}, {"dry_run": None}, {"dry_run": []}, {"dry_run": {}},
        ):
            with self.subTest(body=body):
                response, manager, spawn = self._post(body)
                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.get_json()["ok"])
                self.assertFalse(manager.running)
                spawn.assert_not_called()

    def test_non_object_json_body_is_rejected(self):
        for body in ([1, 2], "text", 5):
            with self.subTest(body=body):
                response, manager, spawn = self._post(body)
                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.get_json()["ok"])
                self.assertFalse(manager.running)
                spawn.assert_not_called()

    def test_heavy_lock_conflict_returns_409_with_active_task(self):
        manager = BackgroundTaskManager()
        self.assertTrue(manager.start("scan_local", "Scan"))
        try:
            response, _manager, spawn = self._post({"dry_run": False}, manager=manager)
        finally:
            for task in manager.active_tasks():
                manager.mark_cancelled(task["task_id"])
        self.assertEqual(response.status_code, 409)
        payload = response.get_json()
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["active_task"]["task_type"], "scan_local")
        spawn.assert_not_called()

    def test_duplicate_poster_audit_is_rejected(self):
        manager = BackgroundTaskManager()
        self.assertTrue(manager.start("poster_audit", "Poster audit"))
        try:
            response, _manager, spawn = self._post({}, manager=manager)
        finally:
            for task in manager.active_tasks():
                manager.mark_cancelled(task["task_id"])
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["active_task"]["task_type"], "poster_audit")
        spawn.assert_not_called()

    def test_started_task_is_cancellable_through_the_task_route(self):
        response, manager, _spawn = self._post({})
        task_id = response.get_json()["task"]["task_id"]
        with patch.object(routes_tasks, "TASK_MGR", manager):
            cancel = self.client.post(f"/api/tasks/{task_id}/cancel")
        self.assertEqual(cancel.status_code, 200)
        self.assertTrue(cancel.get_json()["task"]["cancel_requested"])
        for task in manager.active_tasks():
            manager.mark_cancelled(task["task_id"])


class PosterAuditWorkerTests(unittest.TestCase):
    def _start(self, manager):
        self.assertTrue(manager.start("poster_audit", "Poster audit"))
        task_id = manager.active_tasks()[0]["task_id"]
        manager.bind_thread(task_id)
        return task_id

    def test_worker_defaults_to_dry_run_and_reports_progress(self):
        manager = BackgroundTaskManager()
        task_id = self._start(manager)
        summary = {
            "dry_run": True, "scanned": 5, "valid": 4, "stale": 1,
            "repaired": 0, "skipped": 0, "stale_found": 1, "stale_manual": 0,
        }
        snapshots = []

        def fake_reconcile(dry_run=True, *, batch_size=200, should_cancel=None, on_progress=None):
            should_cancel()
            on_progress(1, 2)
            snapshots.append(dict(manager.status()))
            return {**summary, "dry_run": dry_run}

        try:
            with patch.object(library_workers, "TASK_MGR", manager), patch.object(
                library_workers.db, "reconcile_stale_poster_paths",
                side_effect=fake_reconcile,
            ) as reconcile:
                result = library_workers._poster_audit_worker()
        finally:
            manager.unbind_thread(task_id)
        self.assertTrue(reconcile.call_args.kwargs["dry_run"])
        self.assertEqual(snapshots[0]["current"], 1)
        self.assertEqual(snapshots[0]["total"], 2)
        self.assertIn("dry run", snapshots[0]["message"])
        self.assertTrue(result["ok"])
        self.assertEqual(result["task"], "poster_audit")
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["scanned"], 5)
        recent = manager.recent_tasks()[0]
        self.assertEqual(recent["status"], "completed")
        self.assertEqual(recent["result"]["scanned"], 5)
        self.assertIn("no changes written", recent["message"])

    def test_worker_repair_requires_explicit_false(self):
        manager = BackgroundTaskManager()
        task_id = self._start(manager)
        summary = {
            "dry_run": False, "scanned": 3, "valid": 1, "stale": 2,
            "repaired": 2, "skipped": 0, "stale_found": 2, "stale_manual": 0,
        }
        try:
            with patch.object(library_workers, "TASK_MGR", manager), patch.object(
                library_workers.db, "reconcile_stale_poster_paths", return_value=summary
            ) as reconcile:
                result = library_workers._poster_audit_worker(dry_run=False)
        finally:
            manager.unbind_thread(task_id)
        self.assertFalse(reconcile.call_args.kwargs["dry_run"])
        self.assertTrue(result["ok"])
        self.assertFalse(result["dry_run"])
        self.assertEqual(result["repaired"], 2)
        recent = manager.recent_tasks()[0]
        self.assertEqual(recent["status"], "completed")
        self.assertIn("2 repaired", recent["message"])

    def test_worker_failure_marks_task_failed(self):
        manager = BackgroundTaskManager()
        task_id = self._start(manager)
        try:
            with patch.object(library_workers, "TASK_MGR", manager), patch.object(
                library_workers.db, "reconcile_stale_poster_paths",
                side_effect=RuntimeError("db exploded"),
            ):
                result = library_workers._poster_audit_worker(dry_run=False)
        finally:
            manager.unbind_thread(task_id)
        self.assertFalse(result["ok"])
        self.assertIn("db exploded", result["error"])
        recent = manager.recent_tasks()[0]
        self.assertEqual(recent["status"], "failed")
        self.assertIn("Poster audit failed", recent["error"])

    def test_worker_cancellation_marks_task_cancelled(self):
        manager = BackgroundTaskManager()
        task_id = self._start(manager)
        manager.request_cancel(task_id)

        def fake_reconcile(dry_run=True, *, batch_size=200, should_cancel=None, on_progress=None):
            should_cancel()
            return {"dry_run": dry_run}

        try:
            with patch.object(library_workers, "TASK_MGR", manager), patch.object(
                library_workers.db, "reconcile_stale_poster_paths",
                side_effect=fake_reconcile,
            ):
                with self.assertRaises(TaskCancelled):
                    library_workers._poster_audit_worker(dry_run=False)
        finally:
            manager.unbind_thread(task_id)
        recent = manager.recent_tasks()[0]
        self.assertEqual(recent["status"], "cancelled")
        self.assertIn("cancelled by user", recent["message"].lower())


if __name__ == "__main__":
    unittest.main()
