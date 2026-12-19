"""Pure tests for the shared download-source priority module."""
import json
import pathlib
import unittest

import source_priority

ROOT = pathlib.Path(__file__).resolve().parents[1]


class PriorityOrderTests(unittest.TestCase):
    def test_canonical_order_matches_the_product_decision(self):
        self.assertEqual(
            source_priority.PRIORITY_IDS,
            (
                "drunkenslug",
                "torbox_cached",
                "torrent_uncached",
                "nzb_other",
                "prowlarr",
                "ytdlp",
                "aria2c",
            ),
        )
        self.assertEqual(source_priority.rank_of("drunkenslug"), 1)
        self.assertEqual(source_priority.rank_of("aria2c"), 7)
        self.assertEqual(source_priority.rank_of("nope"), 0)

    def test_webdl_vocabulary_matches_the_client_contract(self):
        self.assertEqual(source_priority.webdl_state("ok"), "ok")
        self.assertEqual(source_priority.webdl_state("conditional"), "conditional")
        self.assertEqual(source_priority.webdl_state(True), "ok")
        self.assertEqual(source_priority.webdl_state(False), "unsupported")
        self.assertEqual(source_priority.webdl_state("supported"), "ok")
        self.assertEqual(source_priority.webdl_state(None), "unknown")
        self.assertTrue(source_priority.webdl_supported("ok"))
        self.assertTrue(source_priority.webdl_supported("conditional"))
        self.assertFalse(source_priority.webdl_supported("unknown"))

    def test_client_priority_list_matches_the_server(self):
        # The Finder panel keeps its own literal list; it must never drift.
        script = (ROOT / "static" / "ui" / "views" / "finder-manual.js").read_text(
            encoding="utf-8"
        )
        start = script.index("export const SOURCE_PRIORITY = [")
        block = script[start : script.index("];", start)]
        pairs = []
        for line in block.splitlines():
            line = line.strip()
            if not line.startswith("["):
                continue
            pair = json.loads(line.rstrip(","))
            pairs.append(tuple(pair))
        self.assertEqual(tuple(pairs), source_priority.PRIORITY)


class BucketTests(unittest.TestCase):
    def test_usenet_rows_split_by_indexer(self):
        ds = {"kind": "usenet", "indexer": "drunkenslug", "nzb_item_id": "a" * 40}
        geek = {"kind": "usenet", "indexer": "nzbgeek", "nzb_item_id": "b" * 40}
        prowlarr = {"kind": "usenet", "indexer": "prowlarr", "nzb_item_id": "/api/x"}
        self.assertEqual(source_priority.bucket_for(ds), "drunkenslug")
        self.assertEqual(source_priority.bucket_for(geek), "nzb_other")
        self.assertEqual(source_priority.bucket_for(prowlarr), "prowlarr")
        # An id without ``kind`` is still usenet when it carries no magnet.
        self.assertEqual(
            source_priority.bucket_for({"indexer": "drunkenslug", "nzb_item_id": "c"}),
            "drunkenslug",
        )

    def test_torrent_rows_split_by_cache_state(self):
        self.assertEqual(
            source_priority.bucket_for({"kind": "torrent", "hash": "a" * 40, "cached": True}),
            "torbox_cached",
        )
        self.assertEqual(
            source_priority.bucket_for({"kind": "torrent", "hash": "b" * 40, "cached": False}),
            "torrent_uncached",
        )
        # An unverified cache state is sent as uncached, never as cached.
        self.assertEqual(
            source_priority.bucket_for({"kind": "torrent", "hash": "c" * 40, "cached": None}),
            "torrent_uncached",
        )

    def test_local_engines_and_explicit_bucket(self):
        self.assertEqual(
            source_priority.bucket_for({"route_hint": "yt_dlp_candidate"}), "ytdlp"
        )
        self.assertEqual(
            source_priority.bucket_for({"route_hint": "aria2_candidate"}), "aria2c"
        )
        self.assertEqual(source_priority.bucket_for({"engine": "aria2"}), "aria2c")
        self.assertEqual(
            source_priority.bucket_for({"bucket": "torbox_cached", "kind": "torrent"}),
            "torbox_cached",
        )
        self.assertEqual(source_priority.bucket_for({"kind": "webdl"}), "")
        self.assertEqual(source_priority.bucket_for(None), "")

    def test_rank_rows_sorts_and_keeps_order_inside_a_bucket(self):
        rows = [
            {"id": "other", "kind": "usenet", "indexer": "nzbgeek", "nzb_item_id": "1"},
            {"id": "uncached", "kind": "torrent", "hash": "a", "cached": False},
            {"id": "ds2", "kind": "usenet", "indexer": "drunkenslug", "nzb_item_id": "2"},
            {"id": "ds1", "kind": "usenet", "indexer": "drunkenslug", "nzb_item_id": "1"},
            {"id": "cached", "kind": "torrent", "hash": "b", "cached": True},
            {"id": "mystery"},
        ]
        self.assertEqual(
            [row["id"] for row in source_priority.rank_rows(rows)],
            ["ds2", "ds1", "cached", "uncached", "other", "mystery"],
        )

    def test_split_nzb_keeps_only_nzb_rows(self):
        rows = [
            {"indexer": "drunkenslug", "nzb_item_id": "a", "kind": "usenet"},
            {"indexer": "nzbgeek", "nzb_item_id": "b", "kind": "usenet"},
            {"indexer": "prowlarr", "nzb_item_id": "/api/c", "kind": "usenet"},
            {"hash": "d", "kind": "torrent", "cached": True},
        ]
        split = source_priority.split_nzb(rows)
        self.assertEqual([row["nzb_item_id"] for row in split["drunkenslug"]], ["a"])
        self.assertEqual(
            [row["nzb_item_id"] for row in split["nzb_other"]], ["b", "/api/c"]
        )


class RecommendedOrderTests(unittest.TestCase):
    def test_full_legend_has_seven_ranked_buckets(self):
        order = source_priority.recommended_order()
        self.assertEqual([row["id"] for row in order], list(source_priority.PRIORITY_IDS))
        self.assertEqual([row["rank"] for row in order], list(range(1, 8)))
        self.assertTrue(all(row["available"] is False for row in order))

    def test_legacy_count_keys_are_mapped(self):
        order = source_priority.recommended_order(
            {"cached": 2, "nzb": 3, "uncached": 1, "local_full": 4}
        )
        counts = {row["id"]: row["count"] for row in order}
        self.assertEqual(counts["torbox_cached"], 2)
        self.assertEqual(counts["nzb_other"], 3)
        self.assertEqual(counts["torrent_uncached"], 1)
        self.assertEqual(counts["ytdlp"], 4)

    def test_include_empty_false_drops_zero_buckets(self):
        order = source_priority.recommended_order(
            {"drunkenslug": 2, "torbox_cached": 1}, include_empty=False
        )
        self.assertEqual([row["id"] for row in order], ["drunkenslug", "torbox_cached"])

    def test_drunken_slug_outranks_cached_torbox(self):
        order = source_priority.recommended_order(
            {"drunkenslug": 1, "torbox_cached": 9}
        )
        self.assertEqual(order[0]["id"], "drunkenslug")
        self.assertEqual(order[1]["id"], "torbox_cached")


if __name__ == "__main__":
    unittest.main()
