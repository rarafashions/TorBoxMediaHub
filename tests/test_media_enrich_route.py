"""Regression: single-item enrichment must not fail on an undefined logger."""

import unittest
from unittest.mock import patch

import app as tbh
import routes_media


ITEM = {
    "id": 1,
    "unique_key": "torbox:torrent:1:0",
    "file_name": "movie.mp4",
    "title": "Movie",
    "source_type": "cloud",
}


class MediaEnrichRouteTests(unittest.TestCase):
    def test_single_item_enrich_returns_200(self):
        enriched = {"title": "Movie"}
        with patch.object(routes_media.db, "get_media_item", return_value=dict(ITEM)), \
                patch.object(routes_media.db, "get_settings", return_value={"torbox_api_key": ""}), \
                patch.object(routes_media, "_attach_cloud_stream_for_probe", return_value=dict(ITEM)), \
                patch.object(routes_media.meta_eng, "enrich_media_item", return_value=enriched), \
                patch.object(routes_media.db, "upsert_media_item"), \
                patch.object(routes_media.db, "get_telemetry_stats", return_value={}), \
                patch.object(routes_media, "_public_item", return_value=dict(ITEM)):
            response = tbh.app.test_client().post("/api/media/1/enrich")
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))

    def test_single_enrich_preserves_a_source_category(self):
        item = dict(
            ITEM,
            content_category="general_movie",
            classification_status="classified",
            is_adult=0,
            metadata_source="tmdb",
        )
        enriched = {
            "title": "Movie",
            "content_category": "indo",
            "is_adult": 1,
            "metadata_source": "indo_keyword_classifier",
            "genres": ["Indo", "Adult"],
        }
        with patch.object(routes_media.db, "get_media_item", side_effect=[dict(item), dict(item)]), \
                patch.object(routes_media.db, "get_settings", return_value={"torbox_api_key": ""}), \
                patch.object(routes_media, "_attach_cloud_stream_for_probe", return_value=dict(item)), \
                patch.object(routes_media.meta_eng, "enrich_media_item", return_value=dict(enriched)), \
                patch.object(routes_media.db, "upsert_media_item") as upsert, \
                patch.object(routes_media.db, "get_telemetry_stats", return_value={}), \
                patch.object(routes_media, "_public_item", return_value=dict(item)):
            response = tbh.app.test_client().post("/api/media/1/enrich")
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertEqual(upsert.call_args[0][0]["content_category"], "general_movie")
        self.assertEqual(upsert.call_args[0][0]["is_adult"], 0)
        self.assertNotIn("genres", upsert.call_args[0][0])


if __name__ == "__main__":
    unittest.main()