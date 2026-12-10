import threading
import unittest
from unittest.mock import patch

import download_service


class DownloadServiceTests(unittest.TestCase):
    def test_canonical_request_is_shared_across_backends(self):
        request = download_service.canonicalize_request(
            {
                "magnet": "magnet:?xt=urn:btih:" + ("a" * 40),
                "title": "Example Movie",
                "category": "general_movie",
                "metadata": {"name": "Example Movie"},
                "subtitles": [{"lang": "en"}],
                "season": "2",
                "episode": "4",
            },
            source_type="torrent",
            surface="discovery",
        )
        self.assertEqual(request["source_type"], "torrent")
        self.assertEqual(request["season"], 2)
        self.assertEqual(request["episode"], 4)
        self.assertEqual(len(request["request_key"]), 24)

    def test_invalid_request_does_not_reach_backend(self):
        with self.assertRaises(download_service.DownloadRequestError):
            download_service.canonicalize_request(
                {"title": "Bad", "metadata": []},
                source_type="webdl",
            )

    def test_status_snapshot_normalizes_torbox_and_local_jobs(self):
        torbox_status = {
            "active": [{
                "key": "torrent:10",
                "kind": "torrent",
                "title": "Cloud Movie",
                "progress": 0.5,
                "download_state": "downloading",
            }],
            "syncing": [],
            "newly_imported": [],
        }
        local_job = {
            "id": "local-1",
            "title": "Local Movie",
            "status": "completed",
            "progress": 100,
            "message": "Download selesai.",
            "created_at": "2026-12-10T20:00:00",
            "meta_snapshot": {"_roxxySource": "english_adult"},
            "engine": "yt-dlp",
        }
        with patch("torbox_monitor.TORBOX_MONITOR.status", return_value=torbox_status), \
                patch("roxxy_download_engine._jobs", {"local-1": local_job}), \
                patch("roxxy_download_engine._lock", threading.RLock()):
            result = download_service.status_snapshot()

        self.assertEqual(result["total"], 2)
        self.assertEqual(result["backends"], {"torbox": 1, "local": 1})
        self.assertEqual(
            {row["backend"] for row in result["jobs"]},
            {"torbox", "local"},
        )
        self.assertIn("downloading", result["counts"])
        self.assertIn("completed", result["counts"])

    def test_source_card_has_safe_capabilities_and_swarm_details(self):
        card = download_service.standardize_source(
            {
                "kind": "torrent",
                "hash": "a" * 40,
                "title": "Movie 1080p",
                "source": "Indexer A",
                "sources": ["Indexer A", "Indexer B"],
                "seeders": 10,
                "leechers": 2,
                "magnet": "magnet:?xt=urn:btih:" + ("a" * 40) + "&tr=https%3A%2F%2Fone.example%2Fa&tr=https%3A%2F%2Ftwo.example%2Fb",
                "url": "https://indexer.example/release/1",
                "cached": False,
            },
            channel="discovery",
        )
        self.assertEqual(card["cache_state"], "uncached")
        self.assertEqual(card["peers"], 12)
        self.assertEqual(card["tracker_count"], 2)
        self.assertEqual(card["quality"], "1080P")
        self.assertEqual(card["original_url"], "https://indexer.example/release/1")
        self.assertFalse(card["capabilities"]["browser"])
        self.assertIn("browser", card["capability_reasons"])


if __name__ == "__main__":
    unittest.main()
