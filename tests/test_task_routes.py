"""Task API routes: list, detail, result retention, specific cancel."""

import unittest
from pathlib import Path
from unittest.mock import patch

import app as app_module
import library_workers
import routes_playlists
import routes_tasks
from task_state import BackgroundTaskManager, HEAVY_TASK_TYPES, TASK_LABELS, task_label

ROOT = Path(__file__).resolve().parents[1]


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

    def test_append_playlist_task_type_matches_spawned_job(self):
        with patch.object(routes_playlists, "TASK_MGR", self.mgr), patch.object(
            routes_playlists.db,
            "get_playlist_by_id",
            return_value={"id": 7, "name": "Favorites", "items": []},
        ), patch.object(routes_playlists.job_registry, "spawn") as spawn:
            response = self.client.post("/api/playlists/7/items", json={"media_ids": [1, 2]})
        self.assertEqual(response.status_code, 200)
        task = response.get_json()["task"]
        self.assertEqual(task["task_type"], "append_playlist")
        self.assertEqual(task["label"], "Add to playlist")
        spawn.assert_called_once()
        self.assertEqual(spawn.call_args.args[0], "append_playlist")
        self.assertIn("append_playlist", HEAVY_TASK_TYPES)
        self.assertNotIn("update_playlist", HEAVY_TASK_TYPES)

    def test_legacy_cancel_accepts_task_id_in_body(self):
        task_id = self._start("batch_enrich", "First")
        with patch.object(routes_tasks, "TASK_MGR", self.mgr):
            response = self.client.post("/api/tasks/cancel", json={"task_id": task_id})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.mgr.get_task(task_id)["cancel_requested"])

    def test_gradual_reenrich_validates_payload_and_starts_task(self):
        manager = BackgroundTaskManager()
        bad_cases = (
            ({"chunk_size": "abc"}, 400),
            ({"chunk_size": 0}, 400),
            ({"chunk_size": 101}, 400),
            ({"pause_seconds": -1}, 400),
            ({"pause_seconds": 601}, 400),
        )
        for body, status in bad_cases:
            with self.subTest(body=body):
                with patch.object(routes_tasks, "TASK_MGR", manager), patch.object(
                    routes_tasks.job_registry, "spawn"
                ) as spawn:
                    response = self.client.post("/api/tasks/gradual-reenrich", json=body)
                self.assertEqual(response.status_code, status)
                self.assertFalse(response.get_json()["ok"])
                spawn.assert_not_called()
        with patch.object(routes_tasks, "TASK_MGR", manager), patch.object(
            routes_tasks.job_registry, "spawn"
        ) as spawn:
            response = self.client.post(
                "/api/tasks/gradual-reenrich", json={"chunk_size": 15, "pause_seconds": 30}
            )
        self.assertEqual(response.status_code, 200)
        task = response.get_json()["task"]
        self.assertEqual(task["task_type"], "gradual_reenrich")
        self.assertEqual(task["label"], "Re-enrich gradually")
        self.assertTrue(task["cancellable"])
        spawn.assert_called_once()
        self.assertEqual(spawn.call_args.args[0], "gradual_reenrich")
        self.assertEqual(spawn.call_args.args[2], (15, 30))

    def test_gradual_reenrich_defaults_use_worker_constants(self):
        manager = BackgroundTaskManager()
        with patch.object(routes_tasks, "TASK_MGR", manager), patch.object(
            routes_tasks.job_registry, "spawn"
        ) as spawn:
            response = self.client.post("/api/tasks/gradual-reenrich", json={})
        self.assertEqual(response.status_code, 200)
        spawn.assert_called_once()
        self.assertEqual(
            spawn.call_args.args[2],
            (
                library_workers.GRADUAL_REENRICH_DEFAULT_CHUNK,
                library_workers.GRADUAL_REENRICH_DEFAULT_PAUSE,
            ),
        )

    def test_gradual_reenrich_is_heavy_single_flight(self):
        self._start("scan_local")
        with patch.object(routes_tasks, "TASK_MGR", self.mgr):
            response = self.client.post("/api/tasks/gradual-reenrich", json={})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["active_task"]["task_type"], "scan_local")

    def test_task_start_conflicts_include_active_task(self):
        self._start("sync_torbox")
        for path, payload in (
            ("/api/tasks/naming-classification", {}),
            ("/api/tasks/classify-pending", {}),
            ("/api/tasks/scan-local", {}),
            ("/api/tasks/batch-enrich", {}),
            ("/api/tasks/gradual-reenrich", {}),
            ("/api/tasks/batch-subtitle", {}),
            ("/api/tasks/retry-cloud-inspection", {}),
            ("/api/tasks/poster-audit", {}),
        ):
            with patch.object(routes_tasks, "TASK_MGR", self.mgr):
                response = self.client.post(path, json=payload)
            self.assertEqual(response.status_code, 409, path)
            self.assertEqual(
                response.get_json()["active_task"]["task_type"],
                "sync_torbox",
                path,
            )

    def test_playlist_conflicts_include_active_task(self):
        self._start("batch_enrich")
        with patch.object(routes_playlists, "TASK_MGR", self.mgr), patch.object(
            routes_playlists.db,
            "get_playlist_by_id",
            return_value={"id": 7, "name": "Favorites", "items": []},
        ):
            response = self.client.post("/api/playlists/7/items", json={"media_ids": [1]})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["active_task"]["task_type"], "batch_enrich")

    def test_library_maintenance_guard_conflict_includes_active_task_key(self):
        import routes_admin
        with patch.object(routes_admin, "_MAINTENANCE_ACTIVE", True):
            response = self.client.post("/api/settings", json={})
        self.assertEqual(response.status_code, 409)
        self.assertIn("active_task", response.get_json())

    def test_canonical_and_legacy_status_payloads_match(self):
        task_id = self._start("news_refresh", "Refresh")
        with patch.object(routes_tasks, "TASK_MGR", self.mgr), patch.object(
            routes_tasks, "_task_telemetry_stats", return_value={"total": 1}
        ):
            canonical = self.client.get("/api/tasks").get_json()
            legacy = self.client.get("/api/task/status").get_json()
        self.assertTrue(canonical["ok"])
        self.assertTrue(legacy["ok"])
        self.assertEqual(canonical["task"]["task_id"], task_id)
        self.assertEqual(legacy["task"]["task_id"], task_id)
        self.assertEqual(canonical["stats"], {"total": 1})
        self.assertEqual(legacy["stats"], canonical["stats"])
        self.assertEqual(
            [(row["task_id"], row["task_type"]) for row in canonical["tasks"]],
            [(row["task_id"], row["task_type"]) for row in legacy["tasks"]],
        )
        self.assertEqual(
            [row["task_id"] for row in canonical["recent"]],
            [row["task_id"] for row in legacy["recent"]],
        )
        self.assertEqual(
            [row["name"] for row in canonical["jobs"]["jobs"]],
            [row["name"] for row in legacy["jobs"]["jobs"]],
        )
        self.assertEqual(
            [(row["task_id"], row["task_type"]) for row in legacy["task"]["tasks"]],
            [(row["task_id"], row["task_type"]) for row in legacy["tasks"]],
        )

    def test_canonical_task_routes_use_catalog_labels(self):
        cases = (
            ("/api/tasks/sync-torbox", {}),
            ("/api/tasks/retry-cloud-inspection", {}),
            ("/api/tasks/scan-local", {}),
            ("/api/tasks/naming-classification", {}),
            ("/api/tasks/classify-pending", {}),
            ("/api/tasks/batch-enrich", {}),
            ("/api/tasks/batch-enrich-film-adult", {}),
            ("/api/tasks/gradual-reenrich", {}),
            ("/api/tasks/batch-subtitle", {}),
            ("/api/tasks/sync-drunkenslug-catalog", {}),
            ("/api/tasks/sync-selected-keywords", {}),
            ("/api/tasks/poster-audit", {}),
        )
        for path, body in cases:
            with self.subTest(path=path):
                manager = BackgroundTaskManager()
                with patch.object(routes_tasks, "TASK_MGR", manager), patch.object(
                    routes_tasks.job_registry, "spawn"
                ) as spawn:
                    response = self.client.post(path, json=body)
                self.assertEqual(response.status_code, 200)
                task = response.get_json()["task"]
                expected = TASK_LABELS[task["task_type"]]
                self.assertEqual(task["label"], expected)
                self.assertEqual(expected, task_label(task["task_type"]))
                spawn.assert_called_once()
                self.assertEqual(spawn.call_args.args[0], task["task_type"])
                self.assertEqual(spawn.call_args.kwargs.get("label"), expected)

    def test_legacy_classify_alias_starts_canonical_naming_task(self):
        manager = BackgroundTaskManager()
        with patch.object(routes_tasks, "TASK_MGR", manager), patch.object(
            routes_tasks.job_registry, "spawn"
        ) as spawn:
            response = self.client.post("/api/tasks/classify-pending", json={})
        self.assertEqual(response.status_code, 200)
        task = response.get_json()["task"]
        self.assertEqual(task["task_type"], "naming_classification")
        self.assertEqual(task["label"], "Reclassify pending")
        self.assertEqual(spawn.call_args.args[0], "naming_classification")
        self.assertIs(
            spawn.call_args.args[1],
            routes_tasks._naming_classification_worker,
        )

    def test_worker_caught_errors_mark_task_failed(self):
        # TB-02: workers that catch their own exceptions must finish as
        # "failed" instead of "completed" with a warning message.
        def run_inline(name, target, args=(), kwargs=None, *, label=""):
            return target(*tuple(args or ()), **dict(kwargs or {}))

        cases = (
            ("/api/tasks/batch-enrich-film-adult", "curated_films", "bulk_enrich_film_adult",
             RuntimeError("film catalog down")),
            ("/api/tasks/sync-drunkenslug-catalog", "adult_ds_catalog", "sync_all",
             {"ok": False, "error": "rate limited"}),
        )
        for path, module_name, function_name, outcome in cases:
            with self.subTest(path=path):
                manager = BackgroundTaskManager()
                module = getattr(routes_tasks, module_name)
                side_effect = outcome if isinstance(outcome, Exception) else None
                return_value = None if side_effect else outcome
                with patch.object(routes_tasks, "TASK_MGR", manager), patch.object(
                    routes_tasks.job_registry, "spawn", side_effect=run_inline
                ), patch.object(
                    module, function_name, side_effect=side_effect, return_value=return_value
                ):
                    response = self.client.post(path, json={})
                self.assertEqual(response.status_code, 200)
                recent = manager.recent_tasks()
                self.assertTrue(recent)
                self.assertEqual(recent[0]["status"], "failed")
                self.assertIn("failed", recent[0]["message"].lower())


class TaskApiContractTests(unittest.TestCase):
    def test_gui_task_buttons_use_canonical_labels(self):
        js = (ROOT / "static" / "ui" / "gui-v6.js").read_text(encoding="utf-8")
        for path, task_type in {
            "/api/tasks/sync-torbox": "sync_torbox",
            "/api/tasks/scan-local": "scan_local",
            "/api/tasks/retry-cloud-inspection": "retry_builtin_cloud",
            "/api/tasks/naming-classification": "naming_classification",
            "/api/tasks/batch-enrich": "batch_enrich",
            "/api/tasks/batch-enrich-film-adult": "batch_enrich_film_adult",
            "/api/tasks/gradual-reenrich": "gradual_reenrich",
            "/api/tasks/sync-drunkenslug-catalog": "sync_ds_catalog",
            "/api/tasks/sync-selected-keywords": "sync_selected_keywords",
            "/api/tasks/batch-subtitle": "batch_subtitle",
        }.items():
            with self.subTest(path=path):
                self.assertIn(
                    f'path: "{path}", label: "{TASK_LABELS[task_type]}"',
                    js,
                )

    def test_gui_polls_canonical_task_endpoints(self):
        gui = (ROOT / "static" / "ui" / "gui-v6.js").read_text(encoding="utf-8")
        downloads = (ROOT / "static" / "ui" / "views" / "downloads-entry.js").read_text(
            encoding="utf-8"
        )
        self.assertIn('api("/api/tasks")', gui)
        self.assertNotIn('api("/api/task/status")', gui)
        self.assertIn('api("/api/tasks")', downloads)
        self.assertNotIn('"/api/task/status"', downloads)
        self.assertNotIn('"/api/tasks/cancel"', downloads)


if __name__ == "__main__":
    unittest.main()
