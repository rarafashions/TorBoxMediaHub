import unittest
import threading
from unittest.mock import patch
import metadata_engine as meta
import library_workers
from task_state import BackgroundTaskManager

class EnrichmentSafetyTests(unittest.TestCase):
    @patch.object(meta, 'download_poster_image_result', return_value={'local_poster_path': None, 'poster_status': 'missing', 'poster_error': 'No URL'})
    @patch.object(meta, '_fetch_tmdb_metadata', return_value=None)
    def test_general_collection_folder_not_queried_as_movie(self, lookup, poster):
        item={'unique_key':'scene-1','file_name':'A particular video scene 1080p.mp4','parent_name':'Sports','title':'A particular video scene 1080p.mp4','content_category':'uncategorized'}
        result=meta.enrich_media_item(item,{'tmdb_api_key':'test'})
        self.assertTrue(lookup.called)
        self.assertNotIn('Sports', [call.args[0] for call in lookup.call_args_list])
        self.assertEqual(result.get('has_metadata'),0)

    @patch.object(meta, 'download_poster_image_result', return_value={'local_poster_path': None, 'poster_status': 'missing', 'poster_error': 'No URL'})
    @patch.object(meta, '_fetch_tmdb_metadata', return_value=None)
    def test_movies_folder_not_used_as_fallback(self, lookup, poster):
        item={'unique_key':'scene-2','file_name':'A different video scene.mp4','parent_name':'Movies','content_category':'uncategorized'}
        meta.enrich_media_item(item,{'tmdb_api_key':'test'})
        self.assertNotIn('Movies', [call.args[0] for call in lookup.call_args_list])

    @patch.object(meta, "download_poster_image_result", return_value={"local_poster_path": None, "poster_status": "missing"})
    @patch.object(meta, "_fetch_tmdb_metadata", return_value=None)
    def test_generic_filename_and_parent_do_not_become_a_provider_query(self, lookup, poster):
        item = {"unique_key": "generic", "file_name": "video.mp4", "parent_name": "Movies", "content_category": "uncategorized"}
        result = meta.enrich_media_item(item, {"tmdb_api_key": "test"})
        lookup.assert_not_called()
        self.assertEqual(result["has_metadata"], 0)
        self.assertEqual(result["content_category"], "uncategorized")

    def test_numbered_adult_scene_uses_parent_title_and_keeps_studio(self):
        parsed = meta.parse_release_structure("01.mp4", "A Sample Story [Pure Taboo] (2023) HD 2160p Split Scenes")
        self.assertEqual(parsed["clean_series_title"], "A Sample Story")
        self.assertEqual(parsed["adult_info"]["studio"].lower(), "pure taboo")
        self.assertEqual(parsed["year"], 2023)

    def test_adult_title_removes_hyphenated_technical_tag(self):
        parsed = meta.parse_release_structure("sample-release-vol.1-720p.mp4", "Sample Release [Pure Taboo] 2024 WEB-DL 720p")
        self.assertNotIn("720p", parsed["clean_series_title"].lower())

    def test_adult_title_removes_dvdrip_and_codec(self):
        parsed = meta.parse_release_structure("Example.Title.1966.DVDRip.x264-NOGRP.mkv", "Example Title [Pure Taboo]")
        self.assertNotIn("dvdrip", parsed["clean_series_title"].lower())
        self.assertNotIn("x264", parsed["clean_series_title"].lower())

    def test_cancellation_stops_queued_metadata_without_saving_results(self):
        manager = BackgroundTaskManager()
        self.assertTrue(manager.start("batch_enrich", "Starting"))
        started = threading.Event()
        release = threading.Event()
        calls = []
        def enrich(item, settings, preserve_category=True):
            calls.append(item["id"])
            started.set()
            release.wait(5)
            return {"title": "Example", "has_metadata": 1}
        def get_item(mid):
            return {"id": mid, "unique_key": str(mid), "file_name": f"{mid}.mkv", "content_category": "uncategorized"}
        with patch.object(library_workers, "TASK_MGR", manager), patch.object(library_workers.db, "get_settings", return_value={}), patch.object(library_workers.db, "get_media_item", side_effect=get_item), patch.object(library_workers, "_attach_cloud_stream_for_probe", side_effect=lambda item, settings: item), patch.object(library_workers.meta_eng, "enrich_media_item", side_effect=enrich), patch.object(library_workers.meta_eng, "apply_enrichment_category_guard", side_effect=lambda item, result: result), patch.object(library_workers.db, "upsert_media_item") as save:
            worker = threading.Thread(target=library_workers._enrich_ids_internal, args=(list(range(1, 21)), True))
            worker.start()
            self.assertTrue(started.wait(5))
            self.assertTrue(manager.request_cancel())
            release.set()
            worker.join(10)
            self.assertFalse(worker.is_alive())
            save.assert_not_called()
            self.assertLess(len(calls), 20)
        self.assertTrue(manager.status()["cancel_requested"])
        manager.finish("Stopped")
        self.assertFalse(manager.request_cancel())
        self.assertTrue(manager.start("library_maintenance", "Maintenance"))
        self.assertFalse(manager.request_cancel())
        self.assertFalse(manager.status()["cancel_requested"])

    def test_mass_enrich_uses_atomic_poster_guard(self):
        item={'id':1,'unique_key':'x','file_name':'x.mkv','content_category':'uncategorized'}
        result={'title':'X','has_metadata':1,'metadata_source':'tmdb','poster_url':'https://example.org/new.jpg','local_poster_path':'new.jpg','poster_status':'found'}
        with patch.object(library_workers.db,'get_settings',return_value={}), patch.object(library_workers.db,'get_media_item',return_value=item), patch.object(library_workers,'_attach_cloud_stream_for_probe',return_value=item), patch.object(library_workers.meta_eng,'enrich_media_item',return_value=result), patch.object(library_workers.meta_eng,'apply_enrichment_category_guard',side_effect=lambda i,r:r), patch.object(library_workers.db,'upsert_media_item',return_value=1) as save, patch.object(library_workers.db,'update_media_poster_state') as poster:
            self.assertEqual(library_workers._enrich_ids_internal([1],force=True),1)
        self.assertNotIn('poster_url', save.call_args.args[0])
        self.assertNotIn('local_poster_path', save.call_args.args[0])
        self.assertTrue(poster.call_args.kwargs['only_if_missing'])
        self.assertTrue(poster.call_args.kwargs['replace_unusable'])
        self.assertEqual(poster.call_args.kwargs['poster_url'],'https://example.org/new.jpg')

if __name__ == '__main__': unittest.main()
