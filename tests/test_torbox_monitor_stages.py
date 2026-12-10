"""Per-stage import progress surfaced to the Downloads view.

``set_library_progress`` used to overwrite a single (stage, message) pair, so the
UI could only ever show the latest step. It now keeps an ordered ``stages`` list
with a status per entry so the Downloads view can render a checklist such as
"Meta ✓ · Subtitles ✓ · Library ✓".
"""

import unittest
from unittest.mock import MagicMock, patch

import torbox_monitor
import torbox_sync


class _Response:
    def __init__(self, data, status_code=200):
        self.status_code = status_code
        self._data = data

    def json(self):
        return {"data": self._data}


def _monitor_with_entry(key="torrent:1"):
    monitor = torbox_monitor.TorboxDownloadMonitor()
    monitor.syncing_items.append({"key": key, "title": "Sample", "stages": []})
    return monitor, key


class StageHistoryTests(unittest.TestCase):
    def test_stages_accumulate_in_order(self):
        monitor, key = _monitor_with_entry()
        monitor.set_library_progress(key, "metadata", "Metadata TPDB tersimpan.", "ok")
        monitor.set_library_progress(key, "subtitle", "Subtitle EN+ID berhasil.", "ok")
        monitor.set_library_progress(key, "completed", "Library terdaftar.", "ok")

        entry = monitor.syncing_items[0]
        self.assertEqual([row["stage"] for row in entry["stages"]], ["metadata", "subtitle", "completed"])
        self.assertEqual(entry["stages"][0]["status"], "ok")
        self.assertEqual(entry["library_stage"], "completed")
        self.assertEqual(entry["library_message"], "Library terdaftar.")

    def test_repeated_stage_replaces_in_place(self):
        monitor, key = _monitor_with_entry()
        monitor.set_library_progress(key, "cover", "Menyimpan cover…", "run")
        monitor.set_library_progress(key, "metadata", "Metadata ok.", "ok")
        monitor.set_library_progress(key, "cover", "Cover tersimpan.", "ok")

        stages = monitor.syncing_items[0]["stages"]
        self.assertEqual([row["stage"] for row in stages], ["cover", "metadata"])
        self.assertEqual(stages[0]["status"], "ok")
        self.assertEqual(stages[0]["message"], "Cover tersimpan.")

    def test_status_defaults_to_ok(self):
        monitor, key = _monitor_with_entry()
        monitor.set_library_progress(key, "metadata", "Metadata tersimpan.")
        self.assertEqual(monitor.syncing_items[0]["stages"][0]["status"], "ok")

    def test_unknown_key_is_ignored(self):
        monitor, _ = _monitor_with_entry()
        monitor.set_library_progress("torrent:999", "metadata", "x", "ok")
        self.assertEqual(monitor.syncing_items[0]["stages"], [])

    def test_iterable_of_keys_updates_every_entry(self):
        monitor = torbox_monitor.TorboxDownloadMonitor()
        monitor.syncing_items.extend(
            [{"key": "torrent:1", "stages": []}, {"key": "torrent:2", "stages": []}]
        )
        monitor.set_library_progress(["torrent:1", "torrent:2"], "completed", "Library terdaftar.", "ok")
        for entry in monitor.syncing_items:
            self.assertEqual(entry["stages"][0]["stage"], "completed")

    def test_sync_stage_is_published_to_monitor_and_persistent_history(self):
        monitor, key = _monitor_with_entry()
        with patch.object(torbox_sync, "TORBOX_MONITOR", monitor), \
                patch.object(torbox_sync.db, "record_media_process_event") as record:
            torbox_sync._report_library_stage(
                42, key, "auto_add", "Auto-add completed.", "ok"
            )
        self.assertEqual(monitor.syncing_items[0]["stages"][0]["stage"], "auto_add")
        record.assert_called_once_with(
            42, "auto_add", "ok", "Auto-add completed.", source="torbox"
        )

    def test_monitored_state_uses_per_item_endpoint(self):
        response = _Response({
            "id": 42,
            "download_finished": True,
            "download_present": True,
        })
        http_get = MagicMock(return_value=response)
        with patch.object(torbox_monitor.meta_eng.HTTP_SESSION, "get", http_get):
            state = torbox_monitor._fetch_monitored_states(
                {"torrent:42": {"kind": "torrent"}},
                {"Authorization": "Bearer test"},
            )

        self.assertTrue(state["torrent:42"]["download_finished"])
        http_get.assert_called_once()
        self.assertEqual(http_get.call_args.kwargs["params"]["id"], "42")

    def test_monitored_state_falls_back_to_list_after_item_error(self):
        http_get = MagicMock(side_effect=[
            _Response({"error": "unsupported"}, status_code=400),
            _Response([{
                "id": 42,
                "download_finished": True,
                "download_present": True,
            }]),
        ])
        with patch.object(torbox_monitor.meta_eng.HTTP_SESSION, "get", http_get):
            state = torbox_monitor._fetch_monitored_states(
                {"torrent:42": {"kind": "torrent"}},
                {"Authorization": "Bearer test"},
            )

        self.assertTrue(state["torrent:42"]["download_finished"])
        self.assertEqual(http_get.call_count, 2)
        self.assertNotIn("id", http_get.call_args_list[1].kwargs["params"])


if __name__ == "__main__":
    unittest.main()
