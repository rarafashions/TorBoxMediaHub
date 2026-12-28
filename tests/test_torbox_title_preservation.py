"""Cloud inventory must preserve a previously normalized title."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database_manager as db
import torbox_sync as sync
from task_state import TASK_MGR


class CloudTitlePreservationTests(unittest.TestCase):
    def test_existing_title_survives_incremental_inventory(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            changes = {
                "DB_DIR": str(path / "database"),
                "DB_PATH": str(path / "database" / "torbox_media_hub.db"),
                "BACKUP_DIR": str(path / "backups"),
                "CACHE_DIR": str(path / "cache"),
                "PLAYLIST_DIR": str(path / "playlists"),
            }
            with patch.multiple(db, **changes):
                db.init_db()
                with db.get_connection() as conn:
                    conn.execute("INSERT INTO settings(key,value) VALUES('torbox_api_key','synthetic')")
                    conn.execute("""INSERT INTO media_items
                        (unique_key,source_type,torbox_kind,torbox_item_id,torbox_file_id,parent_name,
                         file_name,title,content_category,has_metadata,metadata_source,created_at,updated_at)
                        VALUES('torbox:torrent:123:7','cloud','torrent','123','7','Fixture',
                               'source.file.mp4','Previously normalized title','uncategorized',0,
                               'filename_parser','2026','2026')""")
                    conn.commit()
                parent = {"id": 123, "name": "Fixture", "download_finished": True,
                          "download_present": True, "files": [
                              {"id": 7, "short_name": "source.file.mp4",
                               "name": "Fixture/source.file.mp4", "size": 123}]}
                self.assertTrue(TASK_MGR.start("sync_torbox", "test"))
                try:
                    with patch.object(sync.sub_eng, "_get_torbox_temp_stream_url", return_value=None), \
                         patch.object(sync.builtin, "inspect_cloud",
                                      return_value=({"status": "complete", "subtitles": [], "artwork": []}, None)):
                        # ST-4 only bypasses the already-imported no-op when
                        # the monitor explicitly replaces an item; this keeps
                        # the existing-row upsert path under test.
                        sync._sync_torbox_cloud_worker([
                            {"kind": "torrent", "item_id": "123", "_remote": parent,
                             "replace_media_id": 1}], False, True)
                    with db.get_connection() as conn:
                        row = conn.execute(
                            "SELECT title,cloud_relative_path FROM media_items WHERE unique_key=?",
                            ("torbox:torrent:123:7",)).fetchone()
                    self.assertEqual(tuple(row), ("Previously normalized title", "Fixture/source.file.mp4"))
                finally:
                    if TASK_MGR.status().get("running"):
                        TASK_MGR.finish("test finished")


if __name__ == "__main__":
    unittest.main()
