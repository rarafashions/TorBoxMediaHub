"""Pack curation endpoints: contract and validation."""

import unittest
from unittest.mock import patch

import app as tbh
import routes_system
import routes_tasks

AUDIT_ROW = {
    "pack_key": "torrent:171130916",
    "torbox_kind": "torrent",
    "torbox_item_id": "171130916",
    "parent_name": "Massage Czech site rip",
    "series_title": "Massage Czech",
    "video_files": 122,
    "decision": "grouped",
    "reason": "auto",
    "updated_at": "2026-12-14T20:00:00",
}
SETTING = {
    "pack_key": "torrent:171130916",
    "numbering_mode": "manual",
    "series_title": "Massage Files",
    "episode_start": 101,
}


class PackRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = tbh.app.test_client()

    def test_list_merges_audit_and_override(self):
        with patch.object(routes_system.db, "pack_audit_rows", return_value=[dict(AUDIT_ROW)]), \
                patch.object(routes_system.db, "pack_settings_list", return_value=[dict(SETTING)]), \
                patch.object(
                    routes_system.db,
                    "pack_lock_summaries",
                    return_value={
                        "torrent:171130916": {
                            "video_files": 122,
                            "classification_locked_files": 2,
                            "manual_title_files": 1,
                        }
                    },
                ):
            response = self.client.get("/api/packs")
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["ok"])
        item = body["items"][0]
        self.assertEqual(item["mode"], "manual")
        self.assertEqual(item["series_title"], "Massage Files")
        self.assertEqual(item["episode_start"], 101)
        self.assertTrue(item["overridden"])
        self.assertEqual(item["classification_locked_files"], 2)
        self.assertEqual(item["manual_title_files"], 1)

    def test_update_rejects_unknown_mode(self):
        response = self.client.post(
            "/api/packs/update",
            json={"kind": "torrent", "item_id": "1", "mode": "shuffle"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.get_json()["ok"])

    def test_update_persists_and_reconsolidates(self):
        with patch.object(routes_system.db, "pack_settings_set") as set_mock, \
                patch.object(routes_system.db, "consolidate_series_groups", return_value=3), \
                patch.object(routes_system.db, "pack_audit_rows", return_value=[dict(AUDIT_ROW)]), \
                patch.object(routes_system.db, "pack_settings_list", return_value=[dict(SETTING)]), \
                patch.object(routes_system.db, "pack_lock_summaries", return_value={}):
            response = self.client.post(
                "/api/packs/update",
                json={
                    "kind": "torrent", "item_id": "171130916", "mode": "manual",
                    "series_title": "Massage Files", "episode_start": 101,
                },
            )
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        set_mock.assert_called_once_with(
            "torrent", "171130916", "manual", "Massage Files", 101
        )
        self.assertEqual(response.get_json()["updated_rows"], 3)

    def test_update_locked_pack_requires_force_then_unlocks_it(self):
        lock_info = {
            "torrent:171130916": {
                "video_files": 122,
                "classification_locked_files": 4,
                "manual_title_files": 0,
            }
        }
        with patch.object(routes_system.db, "pack_lock_summaries", return_value=lock_info), \
                patch.object(routes_system.db, "pack_settings_set") as set_mock, \
                patch.object(routes_system.db, "unlock_pack_classification_locks", return_value=4) as unlock_mock, \
                patch.object(routes_system.db, "consolidate_series_groups", return_value=2), \
                patch.object(routes_system.db, "pack_audit_rows", return_value=[dict(AUDIT_ROW)]), \
                patch.object(routes_system.db, "pack_settings_list", return_value=[dict(SETTING)]):
            denied = self.client.post(
                "/api/packs/update",
                json={"kind": "torrent", "item_id": "171130916", "mode": "manual"},
            )
            self.assertEqual(denied.status_code, 409)
            self.assertEqual(denied.get_json()["classification_locked_files"], 4)
            set_mock.assert_not_called()
            unlock_mock.assert_not_called()
            allowed = self.client.post(
                "/api/packs/update",
                json={
                    "kind": "torrent", "item_id": "171130916", "mode": "manual",
                    "pack_key": "torrent:171130916", "force": True,
                },
            )
        self.assertEqual(allowed.status_code, 200, allowed.get_data(as_text=True))
        self.assertEqual(allowed.get_json()["unlocked_files"], 4)
        unlock_mock.assert_called_once_with("torrent", "171130916")
        set_mock.assert_called_once_with(
            "torrent", "171130916", "manual", "", 1,
            pack_key_value="torrent:171130916",
        )

    def test_update_refuses_manual_title_protected_pack(self):
        lock_info = {
            "torrent:171130916": {
                "video_files": 122,
                "classification_locked_files": 0,
                "manual_title_files": 1,
            }
        }
        with patch.object(routes_system.db, "pack_lock_summaries", return_value=lock_info), \
                patch.object(routes_system.db, "pack_settings_set") as set_mock:
            response = self.client.post(
                "/api/packs/update",
                json={"kind": "torrent", "item_id": "171130916", "mode": "auto", "force": True},
            )
        self.assertEqual(response.status_code, 409)
        self.assertIn("manually edited titles", response.get_json()["error"])
        set_mock.assert_not_called()

    def test_reset_deletes_override(self):
        with patch.object(routes_system.db, "pack_settings_delete", return_value=True), \
                patch.object(routes_system.db, "consolidate_series_groups", return_value=1):
            response = self.client.post(
                "/api/packs/reset",
                json={"kind": "torrent", "item_id": "171130916"},
            )
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertTrue(body["removed"])

    def test_update_requires_identity(self):
        response = self.client.post("/api/packs/update", json={"mode": "auto"})
        self.assertEqual(response.status_code, 400)


class SyncReportRouteTests(unittest.TestCase):
    def test_reports_returns_runs(self):
        client = tbh.app.test_client()
        with patch.object(
            routes_tasks.db, "sync_run_list",
            return_value=[{"id": 1, "status": "completed", "discovered": 5}],
        ):
            response = client.get("/api/sync/reports")
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["runs"][0]["status"], "completed")


if __name__ == "__main__":
    unittest.main()
