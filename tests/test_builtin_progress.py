import unittest
from task_state import BackgroundTaskManager


class BuiltinProgressTests(unittest.TestCase):
    def test_outcomes_are_real_and_snapshot_survives_completion(self):
        manager = BackgroundTaskManager()
        manager.start("scan_local", "Scanning")
        manager.begin_builtin_progress(3)
        manager.record_builtin_inspection({"status": "complete", "metadata": {"title": "Demo"},
                                           "artwork": [{"source": "embedded"}],
                                           "subtitles": [{"source": "embedded"}]})
        manager.record_builtin_inspection({"status": "complete", "metadata_sidecars": [
            {"status": "unavailable"}], "artwork": [], "subtitles": []})
        manager.record_builtin_inspection({"status": "failed", "artwork": [], "subtitles": []})
        manager.finish("Done")
        values = manager.status()["builtin_progress"]
        self.assertEqual(values["cover"], {"total": 3, "checked": 3, "found": 1, "not_found": 1, "failed": 1})
        self.assertEqual(values["metadata"], {"total": 3, "checked": 3, "found": 1, "not_found": 0, "failed": 2})
        self.assertEqual(values["subtitles"], {"total": 3, "checked": 3, "found": 1, "not_found": 1, "failed": 1})
        values["cover"]["found"] = 999
        self.assertEqual(manager.status()["builtin_progress"]["cover"]["found"], 1)
        manager.start("sync_torbox", "New task")
        self.assertIsNone(manager.status()["builtin_progress"])

    def test_nfo_metadata_and_zero_total_are_handled(self):
        manager = BackgroundTaskManager()
        manager.begin_builtin_progress(1)
        manager.record_builtin_inspection({"status": "complete", "metadata_sidecars": [
            {"status": "complete", "metadata": {"title": "Sample"}}]})
        self.assertEqual(manager.status()["builtin_progress"]["metadata"]["found"], 1)
        self.assertEqual(manager.status()["builtin_progress"]["cover"]["not_found"], 1)
        manager.record_builtin_inspection({"status": "complete"})
        self.assertEqual(manager.status()["builtin_progress"]["cover"]["checked"], 1)


if __name__ == "__main__":
    unittest.main()
