import json
import unittest
import uuid

import builtin_inspection as inspection
import database_manager as db


class BuiltinRetryPreservationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()

    def setUp(self):
        unique = 'retry-test-' + uuid.uuid4().hex
        with db.get_connection() as conn:
            cursor = conn.execute(
                "INSERT INTO media_items(unique_key,source_type,file_name,title,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                (unique, 'cloud', 'fixture.mkv', 'fixture', '2026', '2026'),
            )
            self.media_id = cursor.lastrowid
            previous = {'status': 'failed', 'reason': 'Media probe failed', 'subtitles': [],
                        'artwork': [], 'metadata_sidecars': [
                            {'source': 'torbox_sidecar', 'file_id': '3', 'status': 'unavailable'}]}
            conn.execute('INSERT INTO media_builtin_inspection VALUES(?,?,?)',
                         (self.media_id, '2026', json.dumps(previous)))
            conn.commit()

    def test_nfo_merge_retains_failed_probe_and_saves_metadata(self):
        updated = inspection.merge_metadata_sidecars(self.media_id, [
            {'file_id': '3', 'status': 'complete', 'metadata': {'title': 'Example'}}
        ])
        result = inspection.read_inventory(self.media_id)
        self.assertTrue(updated)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['metadata_sidecars'][0]['metadata']['title'], 'Example')

    def test_existing_subtitle_is_preserved(self):
        db.upsert_media_subtitle(self.media_id, 'en', 'chosen.srt', 'manual')
        db.upsert_media_subtitle(self.media_id, 'en', 'new.srt', 'local_sidecar', preserve_existing=True)
        self.assertEqual(db.get_media_subtitles(self.media_id)[0]['subtitle_path'], 'chosen.srt')


if __name__ == '__main__':
    unittest.main()
