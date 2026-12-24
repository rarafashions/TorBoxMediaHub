import json
import os
import tempfile
import unittest
import uuid
from unittest.mock import patch

import builtin_retry
import database_manager as db
from task_state import BackgroundTaskManager


class RetryProgressIntegrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="tbh-retry-progress-")
        self.addCleanup(temporary.cleanup)
        root = temporary.name
        paths = patch.multiple(
            db,
            DATA_DIR=root,
            DB_DIR=os.path.join(root, "database"),
            DB_PATH=os.path.join(root, "database", "torbox_media_hub.db"),
            CACHE_DIR=os.path.join(root, "cache"),
            BACKUP_DIR=os.path.join(root, "backups"),
            PLAYLIST_DIR=os.path.join(root, "playlists"),
        )
        paths.start()
        self.addCleanup(paths.stop)
        db.init_db()

    def test_mixed_probe_and_nfo_retry_count_only_checked_categories(self):
        prefix = uuid.uuid4().hex
        prior = [
            {"status": "failed", "metadata_sidecars": [], "subtitles": [], "artwork": []},
            {"status": "complete", "metadata_sidecars": [{"file_id": "7", "status": "unavailable"}],
             "subtitles": [], "artwork": []},
        ]
        with db.get_connection() as conn:
            for i, inspection in enumerate(prior):
                cursor = conn.execute(
                    "INSERT INTO media_items(unique_key,source_type,file_name,title,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                    (prefix+str(i), "cloud", "fixture.mkv", "fixture", "2026", "2026"))
                conn.execute("INSERT INTO media_builtin_inspection VALUES(?,?,?)", (cursor.lastrowid, "2026", json.dumps(inspection)))
            conn.commit()
        task = BackgroundTaskManager()
        task.start("sync_torbox", "Retrying")
        recovered = {"status": "complete", "metadata": {"title": "Example"}, "subtitles": [], "artwork": []}
        with patch.object(builtin_retry, "TASK_MGR", task), \
             patch.object(db, "get_settings", return_value={"torbox_api_key": "fixture"}), \
             patch.object(builtin_retry.builtin, "inspect_cloud", return_value=(recovered, "fixture")), \
             patch.object(builtin_retry.builtin, "fetch_torbox_file", return_value=b"<movie><title>Example</title></movie>"), \
             patch.object(builtin_retry.builtin, "cache_supplied_artwork", return_value=False):
            builtin_retry.retry_failed_cloud_inspections()
        progress = task.status()["builtin_progress"]
        self.assertFalse(task.status()["running"])
        self.assertEqual(progress["cover"]["total"], 1)
        self.assertEqual(progress["cover"]["checked"], 1)
        self.assertEqual(progress["subtitles"]["total"], 1)
        self.assertEqual(progress["metadata"]["total"], 2)
        self.assertEqual(progress["metadata"]["checked"], 2)
        self.assertEqual(progress["metadata"]["found"], 2)


if __name__ == "__main__":
    unittest.main()
