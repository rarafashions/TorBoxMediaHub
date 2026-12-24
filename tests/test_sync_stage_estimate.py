import unittest
from unittest.mock import patch

from task_state import BackgroundTaskManager


class SyncStageEstimateTests(unittest.TestCase):
    def test_estimate_requires_progress_and_resets_between_stages(self):
        with patch("task_state.monotonic") as clock:
            clock.return_value = 100
            task = BackgroundTaskManager()
            task.start("sync_torbox", "Starting")
            task.update(stage="Details", current=0, total=100)
            self.assertIsNone(task.status()["stage_remaining_seconds"])
            clock.return_value = 120
            task.update(current=10)
            self.assertEqual(task.status()["stage_remaining_seconds"], 180)
            clock.return_value = 151
            self.assertIsNone(task.status()["stage_remaining_seconds"])
            task.update(stage="Finalizing", current=0, total=0)
            self.assertIsNone(task.status()["stage_remaining_seconds"])

    def test_batch_subtitle_eta_is_estimated_and_stale_updates_are_unknown(self):
        with patch("task_state.monotonic") as clock:
            clock.return_value = 100
            task = BackgroundTaskManager()
            task.start("batch_subtitle", "Starting", total=100)
            clock.return_value = 120
            task.update(current=10)
            self.assertEqual(task.status()["stage_remaining_seconds"], 180)
            self.assertEqual(task.status()["stage"], "Searching subtitles")
            clock.return_value = 151
            self.assertIsNone(task.status()["stage_remaining_seconds"])
            task.finish("Done")
            self.assertEqual(task.status()["current"], 10)
            self.assertIsNone(task.status()["stage_remaining_seconds"])

    def test_small_sample_and_finished_task_have_no_estimate(self):
        with patch("task_state.monotonic") as clock:
            clock.return_value = 1
            task = BackgroundTaskManager()
            task.start("sync_torbox", "Starting")
            task.update(stage="Import", current=4, total=20)
            clock.return_value = 30
            self.assertIsNone(task.status()["stage_remaining_seconds"])
            task.finish("Done")
            self.assertIsNone(task.status()["stage_remaining_seconds"])


if __name__ == "__main__":
    unittest.main()
