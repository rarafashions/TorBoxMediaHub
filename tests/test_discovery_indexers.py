"""Tests for expanded free public Torrent & NZB Discovery indexers."""
import base64
import hashlib
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import adult_ds_browse
import adult_nzb_discovery as adult_nzb
import adult_registry
import adult_torrent_discovery as adult_torrent
import app as app_module
import database_manager as db
import discovery_indexers as disc_idx
import discovery_support
import routes_admin
import routes_adult
import routes_discovery
import search_providers
import settings_service
import torbox_api

HASH_1 = "a" * 40
HASH_2 = "b" * 40
HASH_3 = "c" * 40

SUBSPLEASE_RSS = b"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:subsplease="https://subsplease.org/rss"><channel>
<item>
  <title>[SubsPlease] Dark - 01 (1080p) [ABCD1234].mkv</title>
  <link>magnet:?xt=urn:btih:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa&amp;dn=Dark</link>
  <guid isPermaLink="false">aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa</guid>
  <pubDate>Tue, 01 Dec 2026 12:00:00 +0000</pubDate>
  <subsplease:size>1.4 GiB</subsplease:size>
</item>
<item>
  <title>[SubsPlease] Other Show - 05 (1080p) [EFGH5678].mkv</title>
  <guid isPermaLink="false">bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb</guid>
  <subsplease:size>700 MiB</subsplease:size>
</item>
</channel></rss>"""


class _FakeResp:
    def __init__(self, *, status_code=200, json_data=None, content=b"", headers=None):
        self.status_code = status_code
        self._json = json_data
        if content:
            self.content = content
        elif json_data is not None:
            import json as _json

            self.content = _json.dumps(json_data).encode("utf-8")
        else:
            self.content = b""
        self.headers = headers or {}
        self.is_redirect = status_code in (301, 302, 303, 307, 308)
        self.is_permanent_redirect = status_code in (301, 308)

    def json(self):
        return self._json

    def iter_content(self, _chunk_size=65536):
        if self.content:
            yield self.content

    def close(self):
        return None


class DiscoveryIndexerAdaptersTests(unittest.TestCase):
    def setUp(self):
        disc_idx.reset_breakers()
        disc_idx.reset_subsplease_cache()
        disc_idx.clear_prowlarr_cache()

    def test_subsplease_rss_parses_guid_hash_and_size(self):
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(content=SUBSPLEASE_RSS)) as get:
            items = disc_idx.search_subsplease_feed("Dark")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source"], "SubsPlease")
        self.assertEqual(items[0]["hash"], HASH_1)
        self.assertEqual(items[0]["size"], int(1.4 * 1024 ** 3))
        self.assertIn(HASH_1, items[0]["magnet"])
        self.assertTrue(items[0]["published"].startswith("Tue, 01 Dec 2026"))
        self.assertEqual(get.call_count, 1)

    def test_subsplease_feed_is_cached_and_rejects_unrelated_titles(self):
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(content=SUBSPLEASE_RSS)) as get:
            first = disc_idx.search_subsplease_feed("Other Show")
            second = disc_idx.search_subsplease_feed("Dark")
            missing = disc_idx.search_subsplease_feed("Missing Series")
        self.assertEqual([row["hash"] for row in first], [HASH_2])
        self.assertEqual([row["hash"] for row in second], [HASH_1])
        self.assertEqual(missing, [])
        self.assertEqual(get.call_count, 1)

    def test_knaben_parses_hits_and_category(self):
        payload = {
            "hits": [{
                "title": "Dune Part Two 2024 1080p BluRay",
                "hash": HASH_1,
                "magnetUrl": f"magnet:?xt=urn:btih:{HASH_1}&dn=Dune",
                "bytes": 2147483648,
                "seeders": 120,
                "peers": 15,
            }]
        }
        with patch.object(disc_idx.HTTP, "post", return_value=_FakeResp(json_data=payload)) as post:
            items = disc_idx.search_knaben_torrents("Dune Part Two", category="general_movie")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source"], "Knaben")
        self.assertEqual(items[0]["seeders"], 120)
        self.assertEqual(items[0]["size"], 2147483648)
        self.assertEqual(post.call_args.kwargs["json"]["categories"], [3000000])

    def test_torrentscsv_parses_rows(self):
        payload = {
            "torrents": [{
                "name": "Example Movie 2025 1080p WEB-DL",
                "infohash": HASH_2,
                "size_bytes": 1500000000,
                "seeders": 44,
                "leechers": 6,
            }]
        }
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)):
            items = disc_idx.search_torrentscsv_torrents("Example Movie")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source"], "TorrentsCSV")
        self.assertEqual(items[0]["hash"], HASH_2)
        self.assertEqual(items[0]["peers"], 50)

    def test_animetosho_supports_both_torrent_and_nzb(self):
        feed = [{
            "title": "[SubsPlease] Frieren - 01 (1080p).mkv",
            "info_hash": HASH_3,
            "magnet_uri": f"magnet:?xt=urn:btih:{HASH_3}&dn=Frieren",
            "nzb_url": "https://animetosho.org/storage/nzbs/12345.nzb",
            "seeders": 85,
            "leechers": 5,
            "total_size": 1400000000,
            "timestamp": 1700000000,
        }]
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=feed)):
            torrents = disc_idx.search_animetosho_feed("Frieren", only_nzb=False)
            nzbs = disc_idx.search_animetosho_feed("Frieren", only_nzb=True)
        self.assertEqual(len(torrents), 1)
        self.assertEqual(torrents[0]["source"], "AnimeTosho")
        self.assertEqual(torrents[0]["seeders"], 85)
        self.assertEqual(len(nzbs), 1)
        self.assertEqual(nzbs[0]["kind"], "usenet")
        self.assertEqual(nzbs[0]["indexer"], "animetosho")
        self.assertEqual(nzbs[0]["nzb_url"], "https://animetosho.org/storage/nzbs/12345.nzb")

    def test_comet_parses_stream_infohash(self):
        payload = {"streams": [{"infoHash": HASH_1, "title": "Movie.2025.2160p.WEB\n👤 33 💾 8.5 GB"}]}
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)):
            items = disc_idx.search_comet_stremio("tt1234567", media_type="movie")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source"], "Comet")
        self.assertEqual(items[0]["seeders"], 33)

    def test_comet_uses_torbox_config_path_without_leaking_key_in_result(self):
        payload = {"streams": [{"infoHash": HASH_1, "title": "Movie.2025.1080p.WEB"}]}
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)) as get:
            items = disc_idx.search_comet_stremio(
                "tt1234567", media_type="movie", torbox_api_key="secret-key"
            )
        requested_url = get.call_args.args[0]
        self.assertIn("/stream/movie/tt1234567.json", requested_url)
        self.assertNotIn("secret-key", requested_url)
        self.assertNotIn("secret-key", repr(items))
        config_b64 = requested_url.split("comet.elfhosted.com/", 1)[1].split("/stream", 1)[0]
        config = json.loads(base64.b64decode(config_b64).decode("utf-8"))
        self.assertEqual(config["debridServices"][0]["service"], "torbox")
        self.assertEqual(config["debridServices"][0]["apiKey"], "secret-key")

    def test_nzbking_html_parser_and_safe_download(self):
        html = b"""
        <table>
          <tr>
            <td><strong>Example.Show.S01E01.1080p.WEB-DL</strong></td>
            <td>1.25 GB</td>
            <td><a href="/nzb/abc123/">NZB</a></td>
          </tr>
        </table>
        """
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(content=html)):
            items = disc_idx.search_nzbking_html("Example Show")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["indexer"], "nzbking")
        self.assertEqual(items[0]["nzb_url"], "https://nzbking.com/nzb/abc123/")
        self.assertGreater(items[0]["file_size"], 1024 ** 3)

        nzb_body = b'<?xml version="1.0"?><nzb xmlns="http://www.newzbin.com/DTD/2003/nzb"></nzb>'
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(content=nzb_body)):
            fname, raw = disc_idx.download_public_nzb("nzbking", "https://nzbking.com/nzb/abc123/")
        self.assertTrue(fname.endswith(".nzb"))
        self.assertIn(b"<nzb", raw)

        with self.assertRaises(ValueError):
            disc_idx.download_public_nzb("nzbking", "https://evil.example/a.nzb")

    def test_internet_archive_uses_btih_and_skips_untorrented_items(self):
        payload = {
            "response": {
                "numFound": 3,
                "docs": [
                    {
                        "identifier": "NightOfTheLivingDead1968",
                        "title": "Night of the Living Dead",
                        "year": 1968,
                        "btih": HASH_1,
                        "item_size": 900000000,
                    },
                    {"identifier": "NoTorrent", "title": "Streaming only item"},
                    {
                        "identifier": "Duplicate",
                        "title": "Same infohash",
                        "btih": HASH_1.upper(),
                    },
                ],
            }
        }
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)) as get:
            items = disc_idx.search_internet_archive_torrents("Night of the Living Dead: 1968", limit=10)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source"], "Internet Archive")
        self.assertEqual(items[0]["hash"], HASH_1)
        self.assertIn(HASH_1, items[0]["magnet"])
        self.assertEqual(items[0]["size"], 900000000)
        self.assertIn("(1968)", items[0]["title"])
        self.assertEqual(items[0]["url"], "https://archive.org/details/NightOfTheLivingDead1968")
        params = get.call_args.kwargs["params"]
        self.assertEqual(dict(params)["output"], "json")
        self.assertTrue(dict(params)["q"].startswith("title:("))
        self.assertIn("mediatype:(movies)", dict(params)["q"])
        self.assertIn(("sort[]", "downloads desc"), params)

    def test_merge_and_circuit_breaker(self):
        merged = disc_idx.merge_torrent_candidates([
            {"kind": "torrent", "hash": HASH_1, "title": "Movie", "source": "TPB", "seeders": 10, "leechers": 2, "size": 500},
            {"kind": "torrent", "hash": HASH_1, "title": "Movie", "source": "Knaben", "seeders": 45, "leechers": 5, "size": 700},
        ])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["sources"], ["TPB", "Knaben"])
        self.assertEqual(merged[0]["seeders"], 45)
        self.assertEqual(merged[0]["size"], 700)

        def broken():
            raise RuntimeError("boom")

        for _ in range(disc_idx._BREAKER_THRESHOLD):
            disc_idx.run_provider_jobs([("broken_p", "Broken", broken)])
        _items, diag = disc_idx.run_provider_jobs([("broken_p", "Broken", broken)])
        self.assertEqual(diag[0]["status"], "cooldown")


    def test_newznab_parses_torrent_and_usenet_items(self):
        payload = {"channel": {"item": [
            {
                "title": "Dune Part Two 2024 1080p",
                "link": "https://indexer.example/api?t=get&id=usenet1&apikey=secret",
                "guid": "usenet1",
                "pubDate": "Tue, 01 Dec 2026 12:00:00 +0000",
                "size": 123,
                "attr": [{"@attributes": {"name": "size", "value": "1500"}}],
            },
            {
                "title": "Dune Part Two 2024 1080p TORRENT",
                "link": "https://indexer.example/details/1",
                "guid": "torrent1",
                "attr": [
                    {"@attributes": {"name": "magneturl", "value": f"magnet:?xt=urn:btih:{HASH_1}"}},
                    {"@attributes": {"name": "seeders", "value": "40"}},
                    {"@attributes": {"name": "peers", "value": "4"}},
                    {"@attributes": {"name": "size", "value": "2000"}},
                ],
            },
        ]}}
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)) as get:
            rows = disc_idx.search_newznab(
                "Dune Part Two",
                category="general_movie",
                base_url="http://127.0.0.1:9117/api/v2.0/indexers/all/results/torznab",
                api_key="server-key",
                want="auto",
            )
        by_kind = {row["kind"]: row for row in rows}
        self.assertIn("torrent", by_kind)
        self.assertIn("usenet", by_kind)
        self.assertEqual(by_kind["torrent"]["hash"], HASH_1)
        self.assertEqual(by_kind["torrent"]["seeders"], 40)
        self.assertEqual(by_kind["usenet"]["indexer"], "newznab")
        self.assertEqual(by_kind["usenet"]["nzb_item_id"], "usenet1")
        self.assertEqual(by_kind["usenet"]["nzb_url"], "")
        self.assertNotIn("secret", str(by_kind["usenet"]))
        params = get.call_args.kwargs["params"]
        self.assertEqual(params["apikey"], "server-key")
        self.assertEqual(params["cat"], "2000")
        self.assertEqual(get.call_args.kwargs["timeout"], disc_idx._CONFIGURED_TIMEOUT)

    def test_prowlarr_parses_torrents_and_strips_nzb_credentials(self):
        payload = [
            {
                "title": "Film 2025 1080p",
                "protocol": "torrent",
                "infoHash": HASH_2,
                "seeders": 30,
                "leechers": 5,
                "size": 900,
                "publishDate": "2026-12-01T00:00:00Z",
            },
            {
                "title": "Film 2025 1080p NZB",
                "protocol": "usenet",
                "size": 1000,
                "downloadUrl": "http://localhost:9696/api/v1/indexer/3/download?link=abc&file=x.nzb&apikey=SECRET",
            },
        ]
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)) as get:
            rows = disc_idx.search_prowlarr(
                "Film 2025", base_url="http://127.0.0.1:9696", api_key="pk", want="auto"
            )
        torrent = next(row for row in rows if row["kind"] == "torrent")
        usenet = next(row for row in rows if row["kind"] == "usenet")
        self.assertEqual(torrent["hash"], HASH_2)
        self.assertEqual(usenet["indexer"], "prowlarr")
        self.assertTrue(usenet["nzb_item_id"].startswith("/api/v1/indexer/3/download?"))
        self.assertNotIn("apikey", usenet["nzb_item_id"].lower())
        self.assertNotIn("SECRET", usenet["nzb_item_id"])
        self.assertEqual(usenet["nzb_url"], "")
        self.assertEqual(get.call_args.kwargs["headers"]["X-Api-Key"], "pk")
        self.assertEqual(get.call_args.kwargs["timeout"], disc_idx._CONFIGURED_TIMEOUT)

    def test_prowlarr_scans_past_download_only_torrent_releases(self):
        # Prowlarr merges every indexer, and some trackers return torrent rows
        # with a download URL but no infohash. Those unusable rows must not
        # consume the result cap and hide the usable rows sorted behind them.
        filler = [
            {
                "title": f"Download only filler {i}",
                "protocol": "torrent",
                "downloadUrl": f"http://localhost:9696/api/v1/indexer/3/download?link={i}&apikey=SECRET",
            }
            for i in range(45)
        ]
        payload = filler + [
            {"title": "Usable 1080p", "protocol": "torrent", "infoHash": HASH_1, "seeders": 7}
        ]
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)):
            rows = disc_idx.search_prowlarr(
                "Dorm Party",
                category="english_adult",
                limit=40,
                base_url="http://127.0.0.1:9696",
                api_key="pk",
                want="torrent",
            )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["hash"], HASH_1)
        self.assertNotIn("SECRET", str(rows[0]))

    def test_prowlarr_cache_avoids_repeating_an_identical_search(self):
        payload = [
            {"title": "Film 2025 1080p", "protocol": "torrent", "infoHash": HASH_1, "seeders": 12},
        ]
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)) as get:
            first = disc_idx.search_prowlarr(
                "Film 2025", base_url="http://127.0.0.1:9696", api_key="pk", want="torrent"
            )
            second = disc_idx.search_prowlarr(
                "film 2025", base_url="http://127.0.0.1:9696", api_key="pk", want="torrent"
            )
        self.assertEqual(get.call_count, 1)
        self.assertFalse(first.stats["cached"])
        self.assertTrue(second.stats["cached"])
        self.assertEqual(second[0]["hash"], HASH_1)
        # Callers decorate rows (cached flag, source card), so the cache must not
        # leak a decorated dict back into the next response.
        second[0]["cached"] = True
        third = disc_idx.search_prowlarr(
            "Film 2025", base_url="http://127.0.0.1:9696", api_key="pk", want="torrent"
        )
        self.assertNotIn("cached", third[0])

    def test_prowlarr_cache_shares_one_response_between_torrent_and_nzb_wants(self):
        payload = [
            {"title": "Film 2025 1080p", "protocol": "torrent", "infoHash": HASH_1, "seeders": 12},
            {
                "title": "Film 2025 1080p NZB",
                "protocol": "usenet",
                "downloadUrl": "http://localhost:9696/api/v1/indexer/3/download?link=abc&file=x.nzb&apikey=SECRET",
            },
        ]
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)) as get:
            torrents = disc_idx.search_prowlarr(
                "Film 2025", base_url="http://127.0.0.1:9696", api_key="pk", want="torrent"
            )
            nzb = disc_idx.search_prowlarr(
                "Film 2025", base_url="http://127.0.0.1:9696", api_key="pk", want="nzb"
            )
            torrents_again = disc_idx.search_prowlarr(
                "Film 2025", base_url="http://127.0.0.1:9696", api_key="pk", want="torrent"
            )
        # Both wants read the same upstream response; filtering happens locally.
        self.assertEqual(get.call_count, 1)
        self.assertFalse(torrents.stats["cached"])
        self.assertTrue(nzb.stats["cached"])
        self.assertTrue(torrents_again.stats["cached"])
        self.assertEqual([row["kind"] for row in torrents], ["torrent"])
        self.assertEqual([row["kind"] for row in nzb], ["usenet"])
        self.assertEqual([row["kind"] for row in torrents_again], ["torrent"])
        self.assertEqual(torrents[0]["hash"], HASH_1)
        self.assertTrue(nzb[0]["nzb_item_id"].startswith("/api/v1/indexer/3/download?"))

    def test_prowlarr_cache_coalesces_concurrent_torrent_and_nzb_wants(self):
        import time
        from concurrent.futures import ThreadPoolExecutor

        payload = [
            {"title": "Film 2025 1080p", "protocol": "torrent", "infoHash": HASH_1, "seeders": 12},
            {
                "title": "Film 2025 1080p NZB",
                "protocol": "usenet",
                "downloadUrl": "http://localhost:9696/api/v1/indexer/3/download?link=abc&file=x.nzb&apikey=SECRET",
            },
        ]

        def slow_get(*_args, **_kwargs):
            # Hold the first caller inside the HTTP step long enough for the
            # second want to arrive while it is still in flight.
            time.sleep(0.15)
            return _FakeResp(json_data=payload)

        with patch.object(disc_idx.HTTP, "get", side_effect=slow_get) as get:
            with ThreadPoolExecutor(max_workers=2) as pool:
                torrent_future = pool.submit(
                    disc_idx.search_prowlarr, "Film 2025",
                    base_url="http://127.0.0.1:9696", api_key="pk", want="torrent",
                )
                nzb_future = pool.submit(
                    disc_idx.search_prowlarr, "Film 2025",
                    base_url="http://127.0.0.1:9696", api_key="pk", want="nzb",
                )
                torrents = torrent_future.result()
                nzb = nzb_future.result()
        self.assertEqual(get.call_count, 1)
        self.assertEqual([row["kind"] for row in torrents], ["torrent"])
        self.assertEqual([row["kind"] for row in nzb], ["usenet"])

    def test_prowlarr_sends_structured_newznab_search_params(self):
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=[])) as get:
            disc_idx.search_prowlarr(
                "Breaking Bad", category="tv_show", base_url="http://127.0.0.1:9696",
                api_key="pk", want="torrent", season=1, episode=2,
            )
            tv_params = dict(get.call_args.kwargs["params"])
            disc_idx.search_prowlarr(
                "Big Buck Bunny", category="general_movie", base_url="http://127.0.0.1:9696",
                api_key="pk", want="torrent", year=2008,
            )
            movie_params = dict(get.call_args.kwargs["params"])
            disc_idx.search_prowlarr(
                "Sousou no Frieren", category="anime", base_url="http://127.0.0.1:9696",
                api_key="pk", want="torrent", season=1, episode=3,
            )
            anime_params = dict(get.call_args.kwargs["params"])
        self.assertEqual(tv_params["type"], "tvsearch")
        self.assertEqual(tv_params["season"], 1)
        self.assertEqual(tv_params["ep"], 2)
        self.assertEqual(tv_params["categories"], disc_idx._PROWLARR_CAT_MAP["tv_show"])
        self.assertEqual(movie_params["type"], "movie")
        self.assertEqual(movie_params["year"], 2008)
        # Anime releases use "Show - 03" naming, so a seasonal filter would miss them.
        self.assertEqual(anime_params["type"], "search")
        self.assertNotIn("season", anime_params)

    def test_prowlarr_ranks_torrents_by_seeders_and_reports_indexers(self):
        payload = [
            {"title": "Dead 1080p", "protocol": "torrent", "infoHash": HASH_1, "seeders": 0, "indexer": "Slow"},
            {"title": "Healthy 1080p", "protocol": "torrent", "infoHash": HASH_2, "seeders": 240, "indexer": "Fast"},
            {"title": "NZB release", "protocol": "usenet", "indexer": "Usenet",
             "downloadUrl": "http://localhost:9696/api/v1/indexer/3/download?link=abc&file=x.nzb&apikey=SECRET"},
        ]
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)):
            rows = disc_idx.search_prowlarr(
                "Dorm Party", category="english_adult", base_url="http://127.0.0.1:9696",
                api_key="pk", want="auto",
            )
        self.assertEqual([row["hash"] for row in rows if row["kind"] == "torrent"], [HASH_2, HASH_1])
        self.assertEqual(rows[-1]["kind"], "usenet")
        self.assertEqual(rows.stats["raw_by_indexer"], {"Slow": 1, "Fast": 1, "Usenet": 1})
        self.assertEqual(rows.stats["indexers"], {"Fast": 1, "Slow": 1, "Usenet": 1})
        self.assertEqual(rows.stats["indexer_count"], 3)

    def test_newznab_scans_past_torrent_items_without_infohash(self):
        filler = [
            {
                "title": f"Torrent filler {i}",
                "link": f"https://indexer.example/details/{i}",
                "enclosure": {
                    "@attributes": {
                        "url": f"https://indexer.example/dl/{i}.torrent",
                        "type": "application/x-bittorrent",
                    }
                },
            }
            for i in range(45)
        ]
        payload = {
            "channel": {
                "item": filler
                + [
                    {
                        "title": "Usenet late 1080p",
                        "link": "https://indexer.example/api?t=get&id=usenet-late&apikey=secret",
                    }
                ]
            }
        }
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)):
            rows = disc_idx.search_newznab(
                "Dorm Party",
                category="english_adult",
                limit=40,
                base_url="https://indexer.example/api",
                api_key="server-key",
                want="nzb",
            )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["nzb_item_id"], "usenet-late")
        self.assertNotIn("secret", str(rows[0]))

    def test_1337x_parses_search_table_and_detail_magnet(self):
        search_html = b"""
        <table class="table-list"><tbody><tr>
          <td class="name"><a class="icon"></a><a href="/torrent/123/film-2025/">Film 2025 1080p</a></td>
          <td class="seeds">55</td><td class="leeches">5</td><td class="size">1.5 GB</td>
        </tr></tbody></table>"""
        detail_html = b'<a href="magnet:?xt=urn:btih:' + HASH_3.encode() + b'&dn=Film">Magnet</a>'
        with patch.object(
            disc_idx.HTTP,
            "get",
            side_effect=[_FakeResp(content=search_html), _FakeResp(content=detail_html)],
        ) as get:
            rows = disc_idx.search_1337x_torrents("Film 2025")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "1337x")
        self.assertEqual(rows[0]["hash"], HASH_3)
        self.assertEqual(rows[0]["seeders"], 55)
        self.assertEqual(get.call_count, 2)

    def test_anidex_parses_rss_infohash(self):
        rss = (
            b'<rss xmlns:nyaa="https://nyaa.si/x"><channel><item>'
            b"<title>Frieren - 01 (1080p)</title>"
            b"<link>https://anidex.info/torrent/1</link>"
            b"<pubDate>Tue, 01 Dec 2026 12:00:00 +0000</pubDate>"
            b"<nyaa:infoHash>" + HASH_1.encode() + b"</nyaa:infoHash>"
            b"<nyaa:seeders>12</nyaa:seeders>"
            b"<nyaa:leechers>2</nyaa:leechers>"
            b"<nyaa:size>1.2 GiB</nyaa:size>"
            b"</item></channel></rss>"
        )
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(content=rss)):
            rows = disc_idx.search_anidex_torrents("Frieren")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "AniDex")
        self.assertEqual(rows[0]["hash"], HASH_1)
        self.assertEqual(rows[0]["seeders"], 12)
        self.assertEqual(rows[0]["size"], int(1.2 * 1024 ** 3))

    def test_btdigg_parses_results_and_flags_rate_limit(self):
        html = (
            b'<div class="one_result">'
            b'<div class="torrent_name"><a href="/abc">Film 2025</a></div>'
            b'<div class="torrent_magnet"><a href="magnet:?xt=urn:btih:' + HASH_2.encode() + b'&dn=x">magnet</a></div>'
            b'<span class="torrent_size">2.5 GB</span>'
            b"</div>"
        )
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(content=html)):
            rows = disc_idx.search_btdigg_torrents("Film 2025")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "BTDigg")
        self.assertEqual(rows[0]["hash"], HASH_2)
        self.assertGreater(rows[0]["size"], 2 * 1024 ** 3)

        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(content=b"<h1>Too Many Requests</h1>")):
            with self.assertRaises(RuntimeError):
                disc_idx.search_btdigg_torrents("Film 2025")

    def test_nzbfinder_rss_parses_item_id_without_key(self):
        rss = (
            b'<?xml version="1.0" encoding="utf-8"?>'
            b'<rss version="2.0" xmlns:newznab="http://www.newznab.com/DTD/2010/feeds/attributes/">'
            b"<channel><item>"
            b"<title>Dune Part Two 2024 1080p NZB</title>"
            b"<link>https://nzbfinder.ws/api?t=get&amp;id=abc123&amp;apikey=SECRET</link>"
            b"<guid>abc123</guid>"
            b"<pubDate>Tue, 01 Dec 2026 12:00:00 +0000</pubDate>"
            b'<newznab:attr name="size" value="1500"/>'
            b"</item></channel></rss>"
        )
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(content=rss)) as get:
            rows = disc_idx.search_nzbfinder("Dune Part Two", api_key="server-key", want="nzb")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["indexer"], "nzbfinder")
        self.assertEqual(rows[0]["nzb_item_id"], "abc123")
        self.assertEqual(rows[0]["nzb_url"], "")
        self.assertNotIn("SECRET", str(rows[0]))
        params = get.call_args.kwargs["params"]
        self.assertEqual(params["apikey"], "server-key")
        self.assertEqual(params["t"], "search")

    def test_nzbfinder_download_uses_configured_base(self):
        nzb_body = b'<?xml version="1.0"?><nzb xmlns="http://www.newzbin.com/DTD/2003/nzb"></nzb>'
        with patch.object(disc_idx, "configured_credentials", return_value=("https://nzbfinder.ws", "server-key")), \
                patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(content=nzb_body)) as get:
            filename, body = disc_idx.download_public_nzb("nzbfinder", "abc123")
        self.assertTrue(filename.endswith(".nzb"))
        self.assertIn(b"<nzb", body)
        params = get.call_args.kwargs["params"]
        self.assertIn(("apikey", "server-key"), params)
        self.assertIn(("id", "abc123"), params)

    def test_sanitize_api_key_removes_paste_artifacts(self):
        key = "0123456789abcdef0123456789abcdef"
        self.assertEqual(discovery_support.sanitize_api_key(key), key)
        self.assertEqual(discovery_support.sanitize_api_key(f"  '{key}'  "), key)
        self.assertEqual(discovery_support.sanitize_api_key(f"apikey={key}"), key)
        self.assertEqual(
            discovery_support.sanitize_api_key(
                f"https://nzbfinder.ws/api?t=search&apikey={key}&q=x"
            ),
            key,
        )
        self.assertEqual(
            discovery_support.sanitize_api_key(key[:16] + "\u200b" + key[16:]), key
        )

    def test_nzbfinder_probe_reports_credential_hint(self):
        import settings_service

        class _Resp:
            status_code = 401

        with patch.object(settings_service.meta_eng.HTTP_SESSION, "get", return_value=_Resp()):
            result = settings_service._probe_api_key("nzbfinder_api_key", "deadbeef")
        self.assertFalse(result["valid"])
        self.assertIn("Spotweb", result["message"])

    def test_provider_health_reports_configuration_and_rejected_key(self):
        disc_idx.reset_breakers()
        settings = {
            "nzbfinder_api_key": "nfk",
            "newznab_url": "http://127.0.0.1:9117/torznab",
            "newznab_api_key": "",
            "prowlarr_url": "",
            "prowlarr_api_key": "",
        }
        try:
            disc_idx._record_provider_fail("nzbfinder", "HTTP 401 Incorrect user credentials", 25)
            disc_idx._record_provider_fail("nzbindex", "HTTP 500 internal error", 10)
            with patch.object(disc_idx, "_configured_settings", return_value=settings):
                payload = disc_idx.provider_health_payload()
            rows = {row["id"]: row for row in payload["providers"]}
            self.assertEqual(payload["ok"], True)
            self.assertEqual(rows["nzbfinder"]["status"], "auth_error")
            self.assertTrue(rows["nzbfinder"]["configured"])
            self.assertTrue(rows["nzbfinder"]["premium"])
            self.assertEqual(rows["newznab"]["status"], "unconfigured")
            self.assertIn("newznab_api_key", rows["newznab"]["missing"])
            self.assertIn("API key Newznab", rows["newznab"]["missing_labels"])
            self.assertEqual(rows["nzbindex"]["status"], "error")
            self.assertEqual(rows["nzbindex"]["last_http_status"], 500)
            # A rejected credential is not retried on every search.
            disc_idx._record_provider_fail("nzbfinder", "HTTP 401", 5)
            disc_idx._record_provider_fail("nzbfinder", "HTTP 401", 5)
            self.assertGreaterEqual(disc_idx._breaker_remaining("nzbfinder"), 800)
        finally:
            disc_idx.reset_breakers()

    def test_nzb_search_flags_incomplete_configured_indexer(self):
        settings = {"newznab_url": "http://127.0.0.1:9117/torznab", "newznab_api_key": ""}
        diagnostics = []
        with patch.object(search_providers.db, "get_settings", return_value=settings), \
                patch.object(disc_idx, "run_provider_jobs", return_value=([], [])):
            search_providers._search_public_nzb_candidates(
                "Show", season_num=1, missing_episodes=[1], category="tv_show",
                diagnostics=diagnostics,
            )
        incomplete = [d for d in diagnostics if d.get("status") == "incomplete_config"]
        self.assertEqual([d["key"] for d in incomplete], ["newznab"])
        self.assertIn("API key Newznab", incomplete[0]["message"])

    def test_nzbfinder_search_explains_premium_rejection(self):
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(status_code=401)):
            with self.assertRaises(ValueError) as ctx:
                disc_idx.search_nzbfinder("matrix", api_key="nfk")
        self.assertIn("premium", str(ctx.exception))

    def test_configured_nzb_download_uses_settings_and_blocks_foreign_redirect(self):
        nzb_body = b'<?xml version="1.0"?><nzb xmlns="http://www.newzbin.com/DTD/2003/nzb"></nzb>'
        with patch.object(disc_idx, "configured_credentials", return_value=("http://127.0.0.1:9696", "pk")), \
                patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(content=nzb_body)) as get:
            filename, body = disc_idx.download_public_nzb("newznab", "abc123")
        self.assertTrue(filename.endswith(".nzb"))
        self.assertIn(b"<nzb", body)
        params = get.call_args.kwargs["params"]
        self.assertIn(("t", "get"), params)
        self.assertIn(("apikey", "pk"), params)
        self.assertIn(("id", "abc123"), params)

        redirect = _FakeResp(status_code=302, headers={"Location": "https://evil.example/x.nzb"})
        with patch.object(disc_idx, "configured_credentials", return_value=("http://127.0.0.1:9696", "pk")), \
                patch.object(disc_idx.HTTP, "get", return_value=redirect):
            with self.assertRaises(ValueError):
                disc_idx.download_public_nzb("newznab", "abc123")

        with patch.object(disc_idx, "configured_credentials", return_value=("", "")):
            with self.assertRaises(ValueError):
                disc_idx.download_public_nzb("prowlarr", "/api/v1/indexer/1/download?link=x")

    def test_indexer_url_normalization_rejects_credentials_and_queries(self):
        normalized, err = discovery_support.normalize_indexer_base_url("http://127.0.0.1:9696/")
        self.assertEqual(normalized, "http://127.0.0.1:9696")
        self.assertEqual(err, "")
        for bad in ("http://user:pass@host:9696", "file:///tmp/indexer", "http://host/api?x=1"):
            normalized, err = discovery_support.normalize_indexer_base_url(bad)
            self.assertEqual(normalized, "")
            self.assertTrue(err)

    def test_episode_candidate_accepts_configured_nzb_without_url(self):
        cand = search_providers._episode_release_candidate(
            "usenet",
            "Newznab",
            "Show S01E01 1080p",
            episode=1,
            nzb_indexer="newznab",
            nzb_item_id="abc123",
        )
        self.assertIsNotNone(cand)
        self.assertEqual(cand["nzb_indexer"], "newznab")
        self.assertEqual(cand["nzb_item_id"], "abc123")
        self.assertEqual(cand["nzb_url"], "")

    def test_nzb_candidates_add_configured_indexer_jobs(self):
        settings = {
            "newznab_url": "http://127.0.0.1:9117/torznab",
            "newznab_api_key": "nk",
            "prowlarr_url": "http://127.0.0.1:9696",
            "prowlarr_api_key": "pk",
            "nzbfinder_api_key": "nfk",
            "nzbgeek_api_key": "",
        }
        nz_row = {
            "kind": "usenet", "source": "Newznab", "indexer": "newznab",
            "title": "Show S01E01 1080p", "nzb_indexer": "newznab", "nzb_item_id": "id1",
        }
        pr_row = {
            "kind": "usenet", "source": "Prowlarr", "indexer": "prowlarr",
            "title": "Show S01E01 720p", "nzb_indexer": "prowlarr",
            "nzb_item_id": "/api/v1/indexer/1/download?link=x",
        }
        nzf_row = {
            "kind": "usenet", "source": "NZBFinder", "indexer": "nzbfinder",
            "title": "Show S01E01 2160p", "nzb_indexer": "nzbfinder",
            "nzb_item_id": "nf1",
        }
        with patch.object(search_providers.db, "get_settings", return_value=settings), \
                patch.object(disc_idx, "search_nzbindex_rss", return_value=[]), \
                patch.object(disc_idx, "search_binsearch_html", return_value=[]), \
                patch.object(disc_idx, "search_nzbking_html", return_value=[]), \
                patch.object(disc_idx, "search_newznab", return_value=[dict(nz_row)]) as nz, \
                patch.object(disc_idx, "search_prowlarr", return_value=[dict(pr_row)]) as pr, \
                patch.object(disc_idx, "search_nzbfinder", return_value=[dict(nzf_row)]) as nzf:
            rows = search_providers._search_public_nzb_candidates(
                "Show", season_num=1, missing_episodes=[1], category="tv_show"
            )
        self.assertEqual(len(rows), 3)
        self.assertEqual(nz.call_args.kwargs["base_url"], settings["newznab_url"])
        self.assertEqual(nz.call_args.kwargs["want"], "nzb")
        self.assertEqual(pr.call_args.kwargs["api_key"], "pk")
        self.assertEqual(pr.call_args.kwargs["want"], "nzb")
        self.assertEqual(nzf.call_args.kwargs["api_key"], "nfk")
        self.assertEqual(nzf.call_args.kwargs["want"], "nzb")

    def test_nzb_candidates_add_drunkenslug_for_series_and_movies(self):
        ds_row = {
            "kind": "usenet", "source": "DrunkenSlug", "indexer": "drunkenslug",
            "title": "Show S01E01 1080p", "nzb_indexer": "drunkenslug",
            "nzb_item_id": "ds-abc123", "file_size": 900,
        }
        settings = {"drunkenslug_api_key": "dsk-123"}
        with patch.object(search_providers.db, "get_settings", return_value=settings), \
                patch.object(disc_idx, "search_nzbindex_rss", return_value=[]), \
                patch.object(disc_idx, "search_binsearch_html", return_value=[]), \
                patch.object(disc_idx, "search_nzbking_html", return_value=[]), \
                patch.object(disc_idx, "search_drunkenslug", return_value=[dict(ds_row)]) as ds:
            rows = search_providers._search_public_nzb_candidates(
                "Show", season_num=1, missing_episodes=[1], category="tv_show"
            )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["nzb_indexer"], "drunkenslug")
        self.assertEqual(rows[0]["nzb_item_id"], "ds-abc123")
        self.assertEqual(ds.call_args.args[0], "Show")
        self.assertEqual(ds.call_args.kwargs["api_key"], "dsk-123")
        self.assertEqual(ds.call_args.kwargs["category"], "tv_show")
        self.assertEqual(ds.call_args.kwargs["search_type"], "tvsearch")
        self.assertEqual(ds.call_args.kwargs["season"], 1)
        self.assertEqual(ds.call_args.kwargs["episode"], 1)

        with patch.object(search_providers.db, "get_settings", return_value=settings), \
                patch.object(disc_idx, "search_nzbindex_rss", return_value=[]), \
                patch.object(disc_idx, "search_binsearch_html", return_value=[]), \
                patch.object(disc_idx, "search_nzbking_html", return_value=[]), \
                patch.object(disc_idx, "search_drunkenslug", return_value=[]) as ds:
            search_providers._search_public_nzb_candidates(
                "Film 2025", category="general_movie"
            )
        self.assertEqual(ds.call_args.kwargs["category"], "general_movie")
        self.assertEqual(ds.call_args.kwargs["search_type"], "movie")
        self.assertEqual(ds.call_args.kwargs["api_key"], "dsk-123")

    def test_drunkenslug_episode_candidates_match_the_requested_episode(self):
        rows = [
            {"title": "Show S01E01 1080p", "source": "DrunkenSlug", "indexer": "drunkenslug",
             "nzb_indexer": "drunkenslug", "nzb_item_id": "one", "file_size": 100},
            {"title": "Show S01E02 1080p", "source": "DrunkenSlug", "indexer": "drunkenslug",
             "nzb_indexer": "drunkenslug", "nzb_item_id": "two", "file_size": 200},
            {"title": "Other Show S01E02 1080p", "source": "DrunkenSlug", "indexer": "drunkenslug",
             "nzb_indexer": "drunkenslug", "nzb_item_id": "three", "file_size": 300},
        ]
        with patch.object(disc_idx, "search_drunkenslug", return_value=rows) as ds:
            found = search_providers._drunkenslug_episode_candidates("Show", 1, 2, "dsk-123")
        self.assertEqual([row["nzb_item_id"] for row in found], ["two"])
        self.assertEqual(found[0]["source"], "DrunkenSlug")
        self.assertEqual(found[0]["nzb_indexer"], "drunkenslug")
        self.assertEqual(found[0]["episode"], 2)
        self.assertEqual(ds.call_args.kwargs["api_key"], "dsk-123")
        self.assertEqual(ds.call_args.kwargs["search_type"], "tvsearch")
        self.assertEqual(ds.call_args.kwargs["season"], 1)
        self.assertEqual(ds.call_args.kwargs["episode"], 2)


    def test_adult_nzb_includes_configured_nzbfinder(self):
        rows = [{
            "kind": "usenet", "indexer": "nzbfinder", "indexer_label": "NZBFinder",
            "title": "Scene 2026 1080p", "nzb_item_id": "nf1",
            "file_size": 123, "published": "Tue, 01 Dec 2026 12:00:00 +0000",
        }]
        searcher = lambda q, s: {"items": rows, "status": "ok"}
        with patch.object(adult_nzb, "_SEARCHERS", {}), \
                patch.object(adult_nzb, "_configured_searchers", return_value={"nzbfinder": searcher}):
            payload = adult_nzb.search("Scene 2026")
        self.assertTrue(payload["ok"])
        self.assertEqual(len(payload["items"]), 1)
        provider = {p["id"]: p for p in payload["providers"]}
        self.assertEqual(provider["nzbfinder"]["status"], "results")
        self.assertEqual(provider["nzbfinder"]["count"], 1)

    def test_adult_nzb_configured_searchers_respect_settings(self):
        settings = {
            "nzbfinder_api_key": "nfk",
            "newznab_url": "http://127.0.0.1:9117/torznab",
            "newznab_api_key": "nk",
            "prowlarr_url": "",
            "prowlarr_api_key": "",
        }
        with patch("database_manager.get_settings", return_value=settings):
            searchers = adult_nzb._configured_searchers()
        self.assertEqual(set(searchers), {"nzbfinder", "newznab"})
        with patch.object(disc_idx, "search_nzbfinder", return_value=[]) as nzf:
            searchers["nzbfinder"]("scene", "newest")
        self.assertEqual(nzf.call_args.kwargs["api_key"], "nfk")
        self.assertEqual(nzf.call_args.kwargs["want"], "nzb")
        with patch.object(disc_idx, "search_newznab", return_value=[]) as nz:
            searchers["newznab"]("scene", "newest")
        self.assertEqual(nz.call_args.kwargs["base_url"], "http://127.0.0.1:9117/torznab")
        self.assertEqual(nz.call_args.kwargs["want"], "nzb")


class DiscoveryEndpointsIntegrationTests(unittest.TestCase):
    def setUp(self):
        disc_idx.reset_breakers()
        disc_idx.clear_prowlarr_cache()
        self.client = app_module.app.test_client()

    def test_discover_search_cache_includes_expanded_torrent_and_nzb_sources(self):
        settings = {"torbox_api_key": "tb-key", "tmdb_api_key": "", "nzbgeek_api_key": "gk-key"}
        t_cands = [
            {"kind": "torrent", "hash": HASH_1, "title": "Film 2025 1080p", "source": "Knaben", "sources": ["Knaben", "TorrentsCSV"], "magnet": f"magnet:?xt=urn:btih:{HASH_1}", "seeders": 50},
        ]
        n_cands = [
            {"kind": "usenet", "hash": "d" * 32, "title": "Film 2025 1080p NZB", "source": "Binsearch", "indexer": "binsearch", "nzb_indexer": "binsearch", "nzb_item_id": "bs-1", "nzb_url": "https://binsearch.info/nzb?bs-1=on"},
        ]
        with patch.object(app_module.db, "get_settings", return_value=settings), \
                patch.object(routes_discovery, "_get_torbox_user_info", return_value={"is_pro": True, "plan": 2}), \
                patch.object(routes_discovery, "_search_universal_torrent_candidates", return_value=t_cands), \
                patch.object(routes_discovery, "_search_public_nzb_candidates", return_value=n_cands) as nzb_mock, \
                patch.object(routes_discovery, "_check_torbox_cached_hashes", return_value={HASH_1}):
            resp = self.client.post("/api/discover/search-cache", json={"query": "Film 2025", "category": "general_movie"})
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(nzb_mock.call_args.kwargs["nzbgeek_api_key"], "gk-key")
        self.assertEqual(data["cached_count"], 1)
        self.assertEqual(len(data["results"]), 2)

    def test_adult_searchers_include_knaben_and_nzbking(self):
        self.assertIn("Knaben", adult_torrent._SEARCHERS)
        self.assertIn("1337x", adult_torrent._SEARCHERS)
        self.assertIn("BTDigg", adult_torrent._SEARCHERS)
        self.assertIn("TorrentsCSV", adult_torrent._SEARCHERS)
        self.assertIn("nzbking", adult_nzb._SEARCHERS)

    def test_settings_save_accepts_nzbfinder_key_without_probe(self):
        captured = {}

        def _save(payload):
            captured.update(payload)
            return {}

        with patch.object(routes_admin.db, "save_settings", side_effect=_save), \
                patch.object(routes_admin.db, "get_subtitle_preferences", return_value={}), \
                patch.object(routes_admin, "_probe_api_key", side_effect=AssertionError("must not probe")):
            resp = self.client.post(
                "/api/settings", json={"nzbfinder_api_key": " apikey=ABCDEF123456 "}
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(captured.get("nzbfinder_api_key"), "ABCDEF123456")

    def test_discover_providers_endpoint_reports_health_without_secrets(self):
        payload = {
            "ok": True,
            "providers": [
                {"id": "nzbfinder", "label": "NZBFinder", "status": "auth_error",
                 "configured": True, "premium": True, "missing": []},
            ],
            "issues": 1,
        }
        with patch.object(routes_discovery.disc_idx, "provider_health_payload", return_value=payload):
            resp = self.client.get("/api/discover/providers")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["providers"][0]["status"], "auth_error")
        self.assertNotIn("nfk", str(data))

    def test_configured_nzb_download_explains_auth_and_rate_limits(self):
        with patch.object(disc_idx, "configured_credentials", return_value=("https://indexer.example", "pk")), \
                patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(status_code=401)):
            with self.assertRaises(disc_idx.NzbDownloadError) as ctx:
                disc_idx.download_public_nzb("newznab", "abc123")
        self.assertIn("API key", str(ctx.exception))
        self.assertFalse(ctx.exception.premium)

        with patch.object(disc_idx, "configured_credentials", return_value=("https://nzbfinder.ws", "nfk")), \
                patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(status_code=401)):
            with self.assertRaises(disc_idx.NzbDownloadError) as ctx:
                disc_idx.download_public_nzb("nzbfinder", "abc123")
        self.assertTrue(ctx.exception.premium)
        self.assertIn("premium", str(ctx.exception))

        with patch.object(disc_idx, "configured_credentials", return_value=("https://indexer.example", "pk")), \
                patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(status_code=429)):
            with self.assertRaises(disc_idx.NzbDownloadError) as ctx:
                disc_idx.download_public_nzb("newznab", "abc123")
        self.assertIn("429", str(ctx.exception))


class AdultProviderWiringTests(unittest.TestCase):
    """Configured and public provider wiring for the adult finder paths."""

    def setUp(self):
        disc_idx.reset_breakers()
        adult_torrent._CACHE.clear()
        adult_nzb._CACHE.clear()

    def tearDown(self):
        adult_torrent._CACHE.clear()
        adult_nzb._CACHE.clear()

    def test_adult_torrent_configured_searchers_respect_settings(self):
        settings = {
            "prowlarr_url": "http://127.0.0.1:9696",
            "prowlarr_api_key": "pk",
            "newznab_url": "http://127.0.0.1:9117/torznab",
            "newznab_api_key": "nk",
        }
        with patch("database_manager.get_settings", return_value=settings):
            searchers = adult_torrent._configured_searchers()
        self.assertEqual(set(searchers), {"Prowlarr", "Newznab"})
        with patch.object(disc_idx, "search_prowlarr", return_value=[]) as pr:
            searchers["Prowlarr"]("Scene 2026")
        self.assertEqual(pr.call_args.kwargs["want"], "torrent")
        self.assertEqual(pr.call_args.kwargs["category"], "english_adult")
        self.assertEqual(pr.call_args.kwargs["api_key"], "pk")
        with patch.object(disc_idx, "search_newznab", return_value=[]) as nz:
            searchers["Newznab"]("Scene 2026")
        self.assertEqual(nz.call_args.kwargs["want"], "torrent")
        self.assertEqual(nz.call_args.kwargs["base_url"], settings["newznab_url"])

    def test_adult_torrent_configured_searchers_skip_incomplete_settings(self):
        with patch("database_manager.get_settings", return_value={"prowlarr_url": "", "newznab_api_key": ""}):
            searchers = adult_torrent._configured_searchers()
        self.assertEqual(searchers, {})

    def test_adult_torrent_search_merges_configured_provider(self):
        row = {
            "kind": "torrent", "hash": HASH_1, "title": "Scene 2026 1080p",
            "magnet": f"magnet:?xt=urn:btih:{HASH_1}", "source": "Prowlarr",
            "seeders": 7, "leechers": 1, "peers": 8, "size_bytes": 1234,
            "size": 1234, "health_ratio": 7.0,
        }
        searcher = lambda query: {"items": [dict(row)], "status": "ok"}
        with patch.object(adult_torrent, "_SEARCHERS", {}), \
                patch.object(adult_torrent, "_configured_searchers", return_value={"Prowlarr": searcher}):
            payload = adult_torrent.search("Scene 2026")
        self.assertTrue(payload["ok"])
        self.assertEqual(len(payload["items"]), 1)
        self.assertEqual(payload["items"][0]["sources"], ["Prowlarr"])
        provider = {p["provider"]: p for p in payload["providers"]}
        self.assertEqual(provider["Prowlarr"]["status"], "results")
        self.assertEqual(provider["Prowlarr"]["count"], 1)

    def test_adult_torrent_stage_local_skips_configured_providers(self):
        searcher = lambda query: {"items": [], "status": "ok"}
        with patch.object(adult_torrent, "_SEARCHERS", {"Public": searcher}), \
                patch.object(adult_torrent, "_configured_searchers",
                             return_value={"Prowlarr": searcher}) as configured:
            payload = adult_torrent.search("Scene 2026", stage="local")
        configured.assert_called_once()
        self.assertEqual([row["provider"] for row in payload["providers"]], ["Public"])
        self.assertIn(("scene 2026", "local"), adult_torrent._CACHE)

    def test_adult_torrent_stage_configured_only_queries_prowlarr(self):
        public = lambda query: {"items": [], "status": "ok"}
        configured = lambda query: {"items": [], "status": "ok"}
        with patch.object(adult_torrent, "_SEARCHERS", {"Public": public}), \
                patch.object(adult_torrent, "_configured_searchers",
                             return_value={"Prowlarr": configured, "Newznab": configured}):
            payload = adult_torrent.search("Scene 2026", stage="configured")
        self.assertEqual(
            sorted(row["provider"] for row in payload["providers"]),
            ["Newznab", "Prowlarr"],
        )
        self.assertIn(("scene 2026", "configured"), adult_torrent._CACHE)

    def test_adult_torrent_configured_stage_indexers(self):
        with patch.object(adult_torrent, "_configured_searchers",
                          return_value={"Prowlarr": None, "Newznab": None}):
            self.assertEqual(
                adult_torrent.configured_stage_indexers(), ["newznab", "prowlarr"]
            )
        with patch.object(adult_torrent, "_configured_searchers", return_value={}):
            self.assertEqual(adult_torrent.configured_stage_indexers(), [])

    def test_adult_nzb_stage_local_keeps_direct_indexers(self):
        searcher = lambda query, sort: {"items": [], "status": "ok"}
        configured = {"nzbgeek": searcher, "prowlarr": searcher, "newznab": searcher}
        with patch.object(adult_nzb, "_SEARCHERS", {}), \
                patch.object(adult_nzb, "_configured_searchers", return_value=configured):
            payload = adult_nzb.search("Scene 2026", stage="local")
        self.assertEqual([row["id"] for row in payload["providers"]], ["nzbgeek"])

    def test_adult_nzb_stage_configured_only_queries_prowlarr_and_newznab(self):
        searcher = lambda query, sort: {"items": [], "status": "ok"}
        configured = {"nzbgeek": searcher, "prowlarr": searcher, "newznab": searcher}
        with patch.object(adult_nzb, "_SEARCHERS", {}), \
                patch.object(adult_nzb, "_configured_searchers", return_value=configured):
            payload = adult_nzb.search("Scene 2026", stage="configured")
        self.assertEqual(
            sorted(row["id"] for row in payload["providers"]), ["newznab", "prowlarr"]
        )
        with patch.object(adult_nzb, "_configured_searchers", return_value=configured):
            self.assertEqual(
                adult_nzb.configured_stage_indexers(), ["newznab", "prowlarr"]
            )

    def test_adult_nzb_configured_searchers_include_nzbgeek(self):
        settings = {"nzbgeek_api_key": " gk "}
        with patch("database_manager.get_settings", return_value=settings):
            searchers = adult_nzb._configured_searchers()
        self.assertIn("nzbgeek", searchers)
        with patch.object(disc_idx, "search_nzbgeek", return_value=[]) as gk:
            searchers["nzbgeek"]("scene", "newest")
        self.assertEqual(gk.call_args.kwargs["api_key"], "gk")
        self.assertEqual(gk.call_args.kwargs["category"], "english_adult")

    def test_search_nzbgeek_extracts_opaque_item_id(self):
        payload = {
            "channel": {
                "item": [{
                    "title": "Scene 2026 1080p",
                    "link": "https://api.nzbgeek.info/api?t=get&id=abc123&apikey=SECRET",
                    "pubDate": "Tue, 01 Dec 2026 12:00:00 +0000",
                    "size": 2048,
                }]
            }
        }
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)):
            rows = disc_idx.search_nzbgeek("Scene 2026", category="english_adult", api_key="SECRET")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["indexer"], "nzbgeek")
        self.assertEqual(row["nzb_item_id"], "abc123")
        self.assertEqual(row["nzb_url"], "")
        self.assertNotIn("SECRET", json.dumps(row))

    def test_download_configured_nzb_nzbgeek(self):
        nzb = b'<?xml version="1.0"?><nzb xmlns="http://www.newzbin.com/DTD/2003/nzb"></nzb>'
        with patch.object(disc_idx, "configured_credentials", return_value=(disc_idx._NZBGEEK_BASE, "gk")), \
                patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(content=nzb)) as get:
            filename, body = disc_idx.download_public_nzb("nzbgeek", "abc123")
        self.assertTrue(filename.startswith("nzbgeek-"))
        self.assertEqual(body, nzb)
        params = dict(get.call_args.kwargs.get("params") or [])
        self.assertEqual(params.get("t"), "get")
        self.assertEqual(params.get("id"), "abc123")
        self.assertEqual(params.get("apikey"), "gk")

    def test_download_nzbgeek_follows_same_site_redirect(self):
        nzb = b'<?xml version="1.0"?><nzb xmlns="http://www.newzbin.com/DTD/2003/nzb"></nzb>'
        redirect = _FakeResp(status_code=302, headers={"Location": "https://api.nzbgeek.info/api/get/abc123?apikey=gk"})
        with patch.object(disc_idx, "configured_credentials", return_value=(disc_idx._NZBGEEK_BASE, "gk")), \
                patch.object(disc_idx.HTTP, "get", side_effect=[redirect, _FakeResp(content=nzb)]):
            filename, body = disc_idx.download_public_nzb("nzbgeek", "abc123")
        self.assertTrue(filename.startswith("nzbgeek-"))
        self.assertEqual(body, nzb)

    def test_download_nzbgeek_rejects_offsite_redirect(self):
        redirect = _FakeResp(status_code=302, headers={"Location": "https://evil.example/leak.nzb"})
        with patch.object(disc_idx, "configured_credentials", return_value=(disc_idx._NZBGEEK_BASE, "gk")), \
                patch.object(disc_idx.HTTP, "get", return_value=redirect):
            with self.assertRaises(disc_idx.NzbDownloadError):
                disc_idx.download_public_nzb("nzbgeek", "abc123")


class DrunkenSlugIndexerTests(unittest.TestCase):
    """DrunkenSlug is a standard Newznab indexer with an opaque item id."""

    def setUp(self):
        disc_idx.reset_breakers()

    def test_search_parses_newznab_json_and_hides_api_key(self):
        payload = {"channel": {"item": [{
            "title": "Pornhub 2026 1080p WEB-DL",
            "link": "https://drunkenslug.com/api?t=get&id=ds-abc123&apikey=SECRETVALUE",
            "guid": "ds-abc123",
            "pubDate": "Tue, 01 Dec 2026 12:00:00 +0000",
            "size": "2147483648",
            "category": "HD",
            "attr": [
                {"@attributes": {"name": "size", "value": "2147483648"}},
                {"@attributes": {"name": "grabs", "value": "41"}},
            ],
        }]}}
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)) as get:
            rows = disc_idx.search_drunkenslug(
                "pornhub", api_key="server-key", limit=50, offset=50
            )
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["indexer"], "drunkenslug")
        self.assertEqual(row["indexer_label"], "DrunkenSlug")
        self.assertEqual(row["nzb_item_id"], "ds-abc123")
        self.assertEqual(row["nzb_url"], "")
        self.assertEqual(row["file_size"], 2147483648)
        self.assertEqual(row["grabs"], 41)
        self.assertEqual(row["category"], "HD")
        self.assertNotIn("SECRETVALUE", str(rows))
        params = get.call_args.kwargs["params"]
        self.assertEqual(params["t"], "search")
        self.assertEqual(params["q"], "pornhub")
        self.assertEqual(params["cat"], "6000")
        self.assertEqual(params["limit"], 50)
        self.assertEqual(params["offset"], 50)
        self.assertEqual(params["apikey"], "server-key")
        self.assertTrue(get.call_args.args[0].endswith("/api"))

    def test_search_supports_movie_and_tvsearch_queries(self):
        payload = {"channel": {"item": []}}
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)) as get:
            disc_idx.search_drunkenslug(
                "Film 2025", category="general_movie", api_key="server-key", search_type="movie"
            )
        params = get.call_args.kwargs["params"]
        self.assertEqual(params["t"], "movie")
        self.assertEqual(params["cat"], "2000")
        self.assertEqual(params["q"], "Film 2025")
        self.assertNotIn("season", params)

        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)) as get:
            disc_idx.search_drunkenslug(
                "Secret Show", category="tv_show", api_key="server-key",
                search_type="tvsearch", season=2, episode=5, limit=20,
            )
        params = get.call_args.kwargs["params"]
        self.assertEqual(params["t"], "tvsearch")
        self.assertEqual(params["cat"], "5000")
        self.assertEqual(params["q"], "Secret Show")
        self.assertEqual(params["season"], 2)
        self.assertEqual(params["ep"], 5)
        self.assertEqual(params["limit"], 20)

        # An empty query never becomes a tvsearch request; it browses the category.
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)) as get:
            disc_idx.search_drunkenslug(
                "", category="anime", api_key="server-key", search_type="tvsearch", season=1
            )
        params = get.call_args.kwargs["params"]
        self.assertEqual(params["t"], "search")
        self.assertEqual(params["cat"], "5070")
        self.assertNotIn("season", params)
        self.assertNotIn("ep", params)

    def test_search_without_query_browses_category(self):
        payload = {"channel": {"item": []}}
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)) as get:
            rows = disc_idx.search_drunkenslug("", api_key="server-key", limit=100)
        self.assertEqual(rows, [])
        params = get.call_args.kwargs["params"]
        self.assertNotIn("q", params)
        self.assertNotIn("offset", params)
        self.assertEqual(params["cat"], "6000")

    def test_search_explicit_category_ids_become_a_comma_filter(self):
        payload = {"channel": {"item": []}}
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)) as get:
            disc_idx.search_drunkenslug(
                "",
                api_key="server-key",
                category_ids=["6010", "6030", "6040", "6045", "6070"],
            )
        params = get.call_args.kwargs["params"]
        self.assertEqual(params["cat"], "6010,6030,6040,6045,6070")

    def test_search_category_ids_dedupe_and_ignore_non_numeric_values(self):
        payload = {"channel": {"item": []}}
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)) as get:
            disc_idx.search_drunkenslug(
                "", api_key="server-key", category_ids=["bogus", "6010", 6010, "6060"]
            )
        params = get.call_args.kwargs["params"]
        self.assertEqual(params["cat"], "6010,6060")
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)) as get:
            disc_idx.search_drunkenslug("", api_key="server-key", category_ids=["bogus"])
        self.assertEqual(get.call_args.kwargs["params"]["cat"], "6000")

    def test_search_falls_back_to_rss_and_limits_to_hundred(self):
        rss = (
            b'<?xml version="1.0" encoding="utf-8"?>'
            b'<rss version="2.0" xmlns:newznab="http://www.newznab.com/DTD/2010/feeds/attributes/">'
            b"<channel><item>"
            b"<title>Brazzers Scene 2026 1080p</title>"
            b"<link>https://drunkenslug.com/api?t=get&amp;id=rss-1&amp;apikey=SECRET</link>"
            b"<pubDate>Tue, 01 Dec 2026 12:00:00 +0000</pubDate>"
            b'<newznab:attr name="size" value="1500"/>'
            b"</item></channel></rss>"
        )
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(content=rss)) as get:
            rows = disc_idx.search_drunkenslug("brazzers", api_key="server-key", limit=500)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["nzb_item_id"], "rss-1")
        self.assertNotIn("SECRET", str(rows))
        self.assertEqual(get.call_args.kwargs["params"]["limit"], 100)

    def test_search_without_key_returns_empty_and_rejection_explains_key(self):
        self.assertEqual(disc_idx.search_drunkenslug("pornhub", api_key=""), [])
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(status_code=403)):
            with self.assertRaises(ValueError) as ctx:
                disc_idx.search_drunkenslug("pornhub", api_key="bad-key")
        self.assertIn("apihelp", str(ctx.exception))

    def test_search_reads_drunkenslug_real_json_shape(self):
        # Live DrunkenSlug emits top-level ``item``, ``newznab:attr`` with
        # ``_name``/``_value``, a ``guid`` object and a token-bearing getnzb link.
        payload = {
            "newznab:response": {"_offset": "0", "_total": "16706"},
            "item": [{
                "newznab:attr": [
                    {"_name": "category", "_value": "6040"},
                    {"_name": "size", "_value": "748474617"},
                    {"_name": "grabs", "_value": "118"},
                    {"_name": "group", "_value": "alt.binaries.erotica.erotica"},
                ],
                "title": "PornHub.Carla.Cute.1080p",
                "guid": {
                    "_isPermaLink": "true",
                    "text": "https://drunkenslug.com/details/b07530215a12117e4d6f84c2a730e4770f16fa2a",
                },
                "link": "https://drunkenslug.com/getnzb/b07530215a12117e4d6f84c2a730e4770f16fa2a.nzb&i=154435&r=ACCOUNTTOKEN",
                "pubDate": "Tue, 15 Dec 2026 02:02:02 +0000",
                "category": "XXX > HD",
                "enclosure": {
                    "_url": "https://drunkenslug.com/getnzb/x.nzb&i=154435&r=ACCOUNTTOKEN",
                    "_length": "748474617",
                    "_type": "application/x-nzb",
                },
            }],
        }
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)):
            rows = disc_idx.search_drunkenslug("pornhub", api_key="server-key", limit=5)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["nzb_item_id"], "b07530215a12117e4d6f84c2a730e4770f16fa2a")
        self.assertEqual(row["file_size"], 748474617)
        self.assertEqual(row["grabs"], 118)
        self.assertEqual(row["category"], "XXX > HD")
        self.assertEqual(row["published"], "Tue, 15 Dec 2026 02:02:02 +0000")
        self.assertEqual(row["nzb_indexer"], "drunkenslug")
        self.assertNotIn("ACCOUNTTOKEN", str(rows))

    def test_search_reads_xml_error_body_sent_with_http_200(self):
        error_body = (
            b'<?xml version="1.0" encoding="UTF-8"?>\n'
            b'<error code="403" description="Incorrect user credentials (wrong API key)"/>\n'
        )
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(content=error_body)):
            with self.assertRaises(ValueError) as ctx:
                disc_idx.search_drunkenslug("pornhub", api_key="deadbeef")
        self.assertIn("apihelp", str(ctx.exception))
        rate_body = b'<error code="429" description="Daily limit reached apikey=SECRET"/>'
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(content=rate_body)):
            with self.assertRaises(RuntimeError) as ctx:
                disc_idx.search_drunkenslug("pornhub", api_key="deadbeef")
        self.assertIn("429", str(ctx.exception))
        self.assertNotIn("SECRET", str(ctx.exception))

    def test_configured_credentials_reads_drunkenslug_setting(self):
        with patch.object(disc_idx, "_configured_settings", return_value={"drunkenslug_api_key": "  dsk-123  "}):
            base, key = disc_idx.configured_credentials("drunkenslug")
        self.assertEqual(base, disc_idx._DRUNKENSLUG_BASE)
        self.assertEqual(key, "dsk-123")
        with patch.object(disc_idx, "_configured_settings", return_value={}):
            base, key = disc_idx.configured_credentials("drunkenslug")
        self.assertTrue(base)
        self.assertEqual(key, "")

    def test_download_uses_get_and_blocks_foreign_redirect(self):
        nzb_body = b'<?xml version="1.0"?><nzb xmlns="http://www.newzbin.com/DTD/2003/nzb"></nzb>'
        with patch.object(disc_idx, "configured_credentials", return_value=(disc_idx._DRUNKENSLUG_BASE, "server-key")), \
                patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(content=nzb_body)) as get:
            filename, body = disc_idx.download_public_nzb("drunkenslug", "ds-abc123")
        self.assertTrue(filename.startswith("drunkenslug-"))
        self.assertIn(b"<nzb", body)
        params = get.call_args.kwargs["params"]
        self.assertIn(("t", "get"), params)
        self.assertIn(("id", "ds-abc123"), params)
        self.assertIn(("apikey", "server-key"), params)

        redirect = _FakeResp(status_code=302, headers={"Location": "https://evil.example/leak.nzb"})
        with patch.object(disc_idx, "configured_credentials", return_value=(disc_idx._DRUNKENSLUG_BASE, "server-key")), \
                patch.object(disc_idx.HTTP, "get", return_value=redirect):
            with self.assertRaises(disc_idx.NzbDownloadError):
                disc_idx.download_public_nzb("drunkenslug", "ds-abc123")

    def test_adult_nzb_searchers_prefer_drunkenslug(self):
        settings = {"drunkenslug_api_key": "dsk-123"}
        with patch("database_manager.get_settings", return_value=settings):
            searchers = adult_nzb._configured_searchers()
        self.assertEqual(list(searchers), ["drunkenslug"])
        with patch.object(disc_idx, "search_drunkenslug", return_value=[]) as ds:
            searchers["drunkenslug"]("pornhub", "newest")
        self.assertEqual(ds.call_args.kwargs["api_key"], "dsk-123")
        self.assertEqual(ds.call_args.kwargs["category"], "english_adult")
        with patch.object(disc_idx, "download_public_nzb", return_value=("x.nzb", b"<nzb/>")) as dl:
            adult_nzb.download_nzb("drunkenslug", "ds-abc123")
        dl.assert_called_once_with("drunkenslug", "ds-abc123")


class DrunkenSlugBrowseTests(unittest.TestCase):
    """Fase 3/5: selecting any registry site searches DrunkenSlug, never the site."""

    @classmethod
    def setUpClass(cls):
        cls._cache_tmp = tempfile.TemporaryDirectory()
        cls._saved_cache_dir = db.CACHE_DIR
        db.CACHE_DIR = cls._cache_tmp.name
        adult_nzb.reset_drunkenslug_item_cache(disk=True)

    @classmethod
    def tearDownClass(cls):
        db.CACHE_DIR = cls._saved_cache_dir
        adult_nzb.reset_drunkenslug_item_cache(disk=True)
        cls._cache_tmp.cleanup()

    _ROWS = [{
        "kind": "usenet", "hash": "abc", "title": "Pornhub 23.01.01 Scene 1080p",
        "source": "DrunkenSlug", "indexer": "drunkenslug",
        "indexer_label": "DrunkenSlug", "nzb_indexer": "drunkenslug",
        "nzb_item_id": "deadbeef", "file_size": 2048,
        "published": "2023-01-01T00:00:00+00:00", "category": "XXX",
    }]

    def _browse(self, **kwargs):
        with patch("database_manager.get_settings", return_value={"drunkenslug_api_key": "k" * 32}), \
                patch.object(disc_idx, "search_drunkenslug", return_value=list(self._ROWS)) as spy:
            payload = adult_nzb.browse_drunkenslug(**kwargs)
        return payload, spy

    def setUp(self):
        # Every test starts from an empty Browse table so the first request is
        # the one that spends an indexer call.
        adult_ds_browse.clear_cache()
        adult_nzb.reset_drunkenslug_item_cache(disk=True)

    def test_site_keyword_comes_from_registry(self):
        payload, spy = self._browse(site_id="pornhub", page=2, per_page=40, order="newest")
        self.assertEqual(spy.call_args.args[0], "Pornhub")
        self.assertEqual(spy.call_args.kwargs["offset"], 40)
        self.assertEqual(spy.call_args.kwargs["sort"], "age")
        self.assertEqual(payload["query"], "Pornhub")
        item = payload["items"][0]
        self.assertEqual(item["indexer"], "drunkenslug")
        self.assertEqual(item["nzb_item_id"], "deadbeef")
        self.assertEqual(item["release_url"], "https://drunkenslug.com/details/deadbeef")
        self.assertNotIn("k" * 32, str(payload))

    def test_free_query_is_used_only_without_a_site(self):
        payload, spy = self._browse(query="brazzers", order="relevance")
        self.assertEqual(spy.call_args.args[0], "brazzers")
        self.assertEqual(spy.call_args.kwargs["sort"], "")

    def test_studio_site_uses_its_verified_brand_keyword(self):
        payload, spy = self._browse(site_id="brazzers")
        self.assertEqual(spy.call_args.args[0], "Brazzers")
        self.assertEqual(payload["query"], "Brazzers")
        self.assertEqual(payload["site_label"], "Brazzers")

    def test_typed_keyword_narrows_the_site_scope(self):
        # A typed keyword stays inside the selected site instead of escaping
        # to a category-wide search.
        payload, spy = self._browse(site_id="evilangel", query="anal")
        self.assertEqual(spy.call_args.args[0], "Evil Angel anal")
        self.assertEqual(payload["query"], "Evil Angel anal")

    def test_site_results_carry_the_release_thumbnail(self):
        payload, _ = self._browse(site_id="pornhub")
        item = payload["items"][0]
        expected = "https://drunkenslug.com/covers/sample/deadbeef_thumb.jpg"
        self.assertEqual(item["cover_url"], expected)
        self.assertEqual(item["poster_url"], expected)
        self.assertEqual(item["poster"]["status"], "found")
        self.assertEqual(item["poster"]["source"], "drunkenslug")

    def test_free_browse_cover_follows_the_release_guid(self):
        title = "Evil.Angel.Bella.Rolland.1080p"
        rows = [dict(self._ROWS[0], title=title)]
        with patch(
            "database_manager.get_settings",
            return_value={"drunkenslug_api_key": "k" * 32},
        ), patch.object(disc_idx, "search_drunkenslug", return_value=rows):
            payload = adult_nzb.browse_drunkenslug(query="", per_page=50)
        item = payload["items"][0]
        expected = "https://drunkenslug.com/covers/sample/deadbeef_thumb.jpg"
        self.assertEqual(item["cover_url"], expected)
        self.assertEqual(item["poster"]["status"], "found")

    def test_free_browse_without_a_known_studio_still_gets_the_thumbnail(self):
        rows = [dict(self._ROWS[0], title="Unknown Studio Scene 1080p")]
        with patch(
            "database_manager.get_settings",
            return_value={"drunkenslug_api_key": "k" * 32},
        ), patch.object(disc_idx, "search_drunkenslug", return_value=rows):
            payload = adult_nzb.browse_drunkenslug(query="", per_page=50)
        item = payload["items"][0]
        self.assertEqual(
            item["cover_url"],
            "https://drunkenslug.com/covers/sample/deadbeef_thumb.jpg",
        )
        self.assertEqual(item["poster"]["status"], "found")

    def test_missing_key_returns_settings_call_to_action(self):
        with patch("database_manager.get_settings", return_value={}):
            payload = adult_nzb.browse_drunkenslug(site_id="pornhub")
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["configured"])
        self.assertEqual(payload["items"], [])
        self.assertIn("Settings", payload["message"])

    def test_unknown_site_and_single_character_are_rejected(self):
        payload = adult_nzb.browse_drunkenslug(site_id="not-a-site")
        self.assertFalse(payload["ok"])
        self.assertIn("registry", payload["error"])
        payload = adult_nzb.browse_drunkenslug(query="x")
        self.assertFalse(payload["ok"])
        self.assertIn("2 characters", payload["error"])

    def test_empty_query_browses_the_category(self):
        payload, spy = self._browse(query="", page=1, per_page=50, order="newest")
        self.assertTrue(payload["ok"])
        self.assertEqual(spy.call_args.args[0], "")
        self.assertEqual(spy.call_args.kwargs["offset"], 0)
        self.assertEqual(spy.call_args.kwargs["sort"], "age")

    def test_new_and_older_fetches_use_the_approved_xxx_subcategories(self):
        calls = []

        def fake_search(keyword, **kwargs):
            start = int(kwargs.get("offset") or 0)
            calls.append(dict(kwargs))
            return [
                dict(
                    self._ROWS[0],
                    nzb_item_id=f"cat-{start + index}",
                    hash=f"cat-{start + index}",
                    title=f"Release {start + index}",
                )
                for index in range(50)
            ]

        with patch(
            "database_manager.get_settings",
            return_value={"drunkenslug_api_key": "k" * 32},
        ), patch.object(disc_idx, "search_drunkenslug", side_effect=fake_search):
            adult_nzb.browse_drunkenslug(query="", per_page=50, order="newest")
            adult_nzb.browse_drunkenslug(
                query="", per_page=50, order="newest", refresh=True
            )
            adult_nzb.browse_drunkenslug(
                query="", per_page=50, order="newest", older=True
            )
        self.assertEqual([call["offset"] for call in calls], [0, 0, 50])
        self.assertEqual(
            adult_nzb._DS_BROWSE_CATEGORY_IDS,
            ("6010", "6030", "6040", "6045", "6070"),
        )
        for call in calls:
            self.assertEqual(call["category"], "english_adult")
            self.assertEqual(call["category_ids"], adult_nzb._DS_BROWSE_CATEGORY_IDS)

    def test_site_search_keeps_the_parent_category(self):
        _, spy = self._browse(site_id="pornhub")
        self.assertIsNone(spy.call_args.kwargs["category_ids"])

    def test_deep_page_without_saved_rows_fetches_only_page_one(self):
        # Paging never fetches past the saved table: a cold page 3 reads the
        # saved rows (none) after the empty feed fetches page 1.
        rows = [
            dict(self._ROWS[0], nzb_item_id=f"page1-{i}", title=f"Page 1 item {i}")
            for i in range(50)
        ]
        with patch(
            "database_manager.get_settings",
            return_value={"drunkenslug_api_key": "k" * 32},
        ), patch.object(disc_idx, "search_drunkenslug", return_value=rows) as spy:
            payload = adult_nzb.browse_drunkenslug(
                query="", page=3, per_page=50, order="size"
            )
        self.assertEqual(spy.call_count, 1)
        self.assertEqual(spy.call_args.kwargs["offset"], 0)
        self.assertEqual(spy.call_args.kwargs["sort"], "size")
        self.assertEqual(payload["items"], [])
        self.assertEqual(payload["total"], 50)
        self.assertEqual(payload["page"], 3)
        self.assertEqual(payload["offset"], 100)
        self.assertEqual(payload["per_page"], 50)

    def test_route_pages_fifty_rows_and_reports_has_more(self):
        def fake_search(keyword, **kwargs):
            start = int(kwargs.get("offset") or 0)
            return [
                dict(
                    self._ROWS[0],
                    nzb_item_id=f"h{start + index}",
                    hash=f"h{start + index}",
                    title=f"Release {start + index}",
                )
                for index in range(50)
            ]

        client = app_module.app.test_client()
        with patch("database_manager.get_settings", return_value={"drunkenslug_api_key": "k" * 32}), \
                patch.object(disc_idx, "search_drunkenslug", side_effect=fake_search) as spy:
            res = client.get("/api/discovery/drunkenslug/browse?page=1&per_page=50&order=size")
        data = res.get_json()
        self.assertEqual(spy.call_args.kwargs["offset"], 0)
        self.assertEqual(spy.call_args.kwargs["limit"], 50)
        self.assertEqual(len(data["items"]), 50)
        self.assertTrue(data["has_more"])
        self.assertEqual(data["page"], 1)
        self.assertEqual(data["offset"], 0)
        self.assertEqual(data["fetched_page"], 1)

    def test_route_returns_catalog_envelope_without_secret(self):
        client = app_module.app.test_client()
        with patch("database_manager.get_settings", return_value={"drunkenslug_api_key": "k" * 32}), \
                patch.object(disc_idx, "search_drunkenslug", return_value=list(self._ROWS)):
            res = client.get("/api/discovery/drunkenslug/browse?site=pornhub&per_page=40")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(data["items"][0]["id"], "drunkenslug:deadbeef")
        self.assertEqual(data["site_label"], "Pornhub")
        self.assertNotIn("k" * 32, res.get_data(as_text=True))

    def test_multiple_sites_merge_one_keyword_each(self):
        rows = {
            "Pornhub": [dict(self._ROWS[0], nzb_item_id="ph1", title="Pornhub scene 1080p")],
            "Brazzers": [dict(self._ROWS[0], nzb_item_id="br1", title="Brazzers scene 1080p")],
        }
        calls = []

        def fake_search(keyword, **kwargs):
            calls.append(keyword)
            return list(rows.get(keyword, []))

        with patch(
            "database_manager.get_settings",
            return_value={"drunkenslug_api_key": "k" * 32},
        ), patch.object(disc_idx, "search_drunkenslug", side_effect=fake_search):
            payload = adult_nzb.browse_drunkenslug(
                sites="pornhub,brazzers", per_page=10
            )
        self.assertTrue(payload["ok"])
        self.assertEqual(calls, ["Pornhub", "Brazzers"])
        self.assertEqual([item["nzb_item_id"] for item in payload["items"]], ["ph1", "br1"])
        self.assertEqual(payload["items"][1]["site"], "Brazzers")
        expected_cover = "https://drunkenslug.com/covers/sample/br1_thumb.jpg"
        self.assertEqual(payload["items"][1]["cover_url"], expected_cover)
        self.assertEqual(payload["site_label"], "Pornhub, Brazzers")
        self.assertEqual(len(payload["sites"]), 2)
        self.assertIsNone(payload["site"])
        self.assertNotIn("k" * 32, str(payload))

    def test_multiple_sites_share_the_typed_keyword(self):
        calls = []

        def fake_search(keyword, **kwargs):
            calls.append(keyword)
            return []

        with patch(
            "database_manager.get_settings",
            return_value={"drunkenslug_api_key": "k" * 32},
        ), patch.object(disc_idx, "search_drunkenslug", side_effect=fake_search):
            payload = adult_nzb.browse_drunkenslug(
                sites="pornhub,brazzers", query="office", per_page=10
            )
        self.assertEqual(calls, ["Pornhub office", "Brazzers office"])
        self.assertEqual(payload["query"], "office")
        self.assertIn("2 selected sites", payload["hint"])

    def test_multiple_sites_are_capped_and_validated(self):
        too_many = ",".join(
            str(site["id"]) for site in adult_registry.SITES[:9]
        )
        payload = adult_nzb.browse_drunkenslug(sites=too_many)
        self.assertFalse(payload["ok"])
        self.assertIn("At most 8 sites", payload["error"])
        payload = adult_nzb.browse_drunkenslug(sites="pornhub,not-a-site")
        self.assertFalse(payload["ok"])
        self.assertIn("registry", payload["error"])

    def test_route_passes_multiple_sites_to_the_indexer(self):
        client = app_module.app.test_client()
        with patch(
            "database_manager.get_settings",
            return_value={"drunkenslug_api_key": "k" * 32},
        ), patch.object(
            disc_idx, "search_drunkenslug", return_value=list(self._ROWS)
        ) as spy:
            res = client.get(
                "/api/discovery/drunkenslug/browse?sites=pornhub,brazzers&per_page=40"
            )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(spy.call_count, 2)
        self.assertEqual(
            [call.args[0] for call in spy.call_args_list], ["Pornhub", "Brazzers"]
        )


class DrunkenSlugSourceTests(unittest.TestCase):
    """Fase 5: a DS release offers only the NZB row and cached TorBox."""

    _ROW = {
        "kind": "usenet", "hash": "abc", "title": "Release 1080p",
        "source": "DrunkenSlug", "indexer": "drunkenslug",
        "indexer_label": "DrunkenSlug", "nzb_indexer": "drunkenslug",
        "nzb_item_id": "guidFase5", "file_size": 2048,
        "published": "2023-01-01T00:00:00+00:00", "category": "XXX",
    }

    @classmethod
    def setUpClass(cls):
        cls._cache_tmp = tempfile.TemporaryDirectory()
        cls._saved_cache_dir = db.CACHE_DIR
        db.CACHE_DIR = cls._cache_tmp.name
        adult_nzb.reset_drunkenslug_item_cache(disk=True)

    @classmethod
    def tearDownClass(cls):
        db.CACHE_DIR = cls._saved_cache_dir
        adult_nzb.reset_drunkenslug_item_cache(disk=True)
        cls._cache_tmp.cleanup()

    def setUp(self):
        routes_adult._reset_ds_source_rate_limit()
        # The durable Browse table replaces the old JSON card cache; clear it
        # so every test's first browse is a real indexer call.
        adult_ds_browse.clear_cache()
        adult_nzb.reset_drunkenslug_item_cache(disk=True)

    def _browse(self, guid="guidFase5", title="Release 1080p"):
        row = dict(self._ROW, nzb_item_id=guid, title=title)
        with patch("database_manager.get_settings", return_value={"drunkenslug_api_key": "k" * 32}), \
                patch.object(disc_idx, "search_drunkenslug", return_value=[row]):
            return adult_nzb.browse_drunkenslug(query="", per_page=50)["items"][0]

    def test_browse_remembers_cards_for_the_detail_sheet(self):
        self._browse()
        item = adult_nzb.drunkenslug_item("guidFase5")
        self.assertIsNotNone(item)
        self.assertEqual(item["title"], "Release 1080p")
        self.assertIsNone(adult_nzb.drunkenslug_item("tidak-pernah-dibrowse"))
        # Only opaque ids are accepted; a path or token is never looked up.
        self.assertIsNone(adult_nzb.drunkenslug_item("../../etc/passwd"))

    def test_cards_survive_a_restart_through_the_database(self):
        self._browse(guid="guidRestart", title="Still open 1080p")
        adult_nzb.reset_drunkenslug_item_cache(disk=False)
        item = adult_nzb.drunkenslug_item("guidRestart")
        self.assertIsNotNone(item)
        self.assertEqual(item["title"], "Still open 1080p")

    def test_browse_no_longer_writes_the_legacy_json_file(self):
        self._browse(guid="guidLegacy", title="No legacy file 1080p")
        cache_file = os.path.join(db.CACHE_DIR, adult_nzb._DS_ITEMS_FILE)
        self.assertFalse(os.path.exists(cache_file))

    def test_cache_state_hashes_the_nzb_file(self):
        item = self._browse(guid="guidHash", title="Hash me 1080p")
        body = b"<nzb><file/></nzb>"
        digest = hashlib.md5(body).hexdigest()
        calls = []

        def fake_check(api_key, kind, hashes, diagnostics=None):
            calls.append((api_key, kind, hashes))
            if diagnostics is not None:
                diagnostics.update({"ok": True, "http_status": 200})
            return {digest}

        with patch.object(
            torbox_api, "find_usenet_by_title", return_value=None
        ), patch.object(
            disc_idx, "_download_configured_nzb", return_value=("x.nzb", body)
        ), patch("torbox_api._check_torbox_cached_hashes", side_effect=fake_check):
            state = adult_nzb.drunkenslug_cache_state(item, "t" * 36)
        self.assertTrue(state["checked"])
        self.assertTrue(state["cached"])
        self.assertEqual(state["hash"], digest)
        self.assertEqual(state["matched_by"], "hash")
        self.assertEqual(calls[0][1], "usenet")

    def test_title_match_finds_cache_without_an_nzb_download(self):
        item = self._browse(guid="guidTitle", title="Title match 1080p")
        with patch.object(
            torbox_api,
            "find_usenet_by_title",
            return_value={"id": "usenet-9", "name": "Title match 1080p", "download_state": "completed"},
        ) as lookup, patch.object(
            disc_idx, "_download_configured_nzb", side_effect=AssertionError("NZB fetched")
        ), patch(
            "torbox_api._check_torbox_cached_hashes", side_effect=AssertionError("Hash checked")
        ):
            state = adult_nzb.drunkenslug_cache_state(item, "t" * 36)
        self.assertEqual(lookup.call_args.args[1], "Title match 1080p")
        self.assertTrue(state["checked"])
        self.assertTrue(state["cached"])
        self.assertEqual(state["matched_by"], "title")
        self.assertEqual(state["usenet_id"], "usenet-9")
        self.assertEqual(state["hash"], "")

    def test_unknown_cache_state_is_not_reported_as_uncached(self):
        item = self._browse(guid="guidNoKey", title="No key 1080p")
        state = adult_nzb.drunkenslug_cache_state(item, "")
        self.assertFalse(state["cached"])
        self.assertFalse(state["checked"])
        self.assertEqual(state["reason"], "missing_api_key")

    def test_route_returns_two_sources_and_a_play_url(self):
        self._browse(guid="guidRoute", title="Route release 1080p")
        client = app_module.app.test_client()
        monitor = {
            "active": [{
                "kind": "usenet", "item_id": "42", "title": "Route release 1080p",
                "progress": 1.0, "download_state": "completed", "finished": True,
                "category": "english_adult",
            }],
            "syncing": [], "newly_imported": [],
        }
        with patch(
            "database_manager.get_settings",
            return_value={"torbox_api_key": "t" * 36},
        ), patch.object(
            torbox_api, "find_usenet_by_title", return_value=None
        ), patch.object(
            disc_idx, "_download_configured_nzb",
            return_value=("x.nzb", b"<nzb/>"),
        ), patch(
            "torbox_api._check_torbox_cached_hashes",
            side_effect=lambda key, kind, hashes, diagnostics=None: (
                diagnostics.update({"ok": True, "http_status": 200}) if diagnostics is not None else None
            ) or set(),
        ), patch.object(
            routes_adult.TORBOX_MONITOR, "status", return_value=monitor
        ), patch.object(
            routes_adult.torbox_api, "usenet_stream_url",
            return_value="https://cdn.example/stream.mp4",
        ):
            res = client.get("/api/adult/drunkenslug/sources?guid=guidRoute")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual([src["id"] for src in data["sources"]], ["drunkenslug", "torbox_cached"])
        self.assertEqual(data["item"]["nzb_item_id"], "guidRoute")
        self.assertFalse(data["cache"]["cached"])
        self.assertTrue(data["cache"]["checked"])
        self.assertEqual(data["play_url"], "https://cdn.example/stream.mp4")
        self.assertEqual(data["download"]["item_id"], "42")
        self.assertTrue(data["auto_add"]["enabled"])
        self.assertEqual(data["auto_add"]["category"], "english_adult")
        self.assertNotIn("t" * 36, res.get_data(as_text=True))

    def test_route_exposes_a_title_matched_torbox_item(self):
        self._browse(guid="guidTitleRoute", title="Cached release 1080p")
        client = app_module.app.test_client()
        monitor = {"active": [], "syncing": [], "newly_imported": []}
        with patch(
            "database_manager.get_settings",
            return_value={"torbox_api_key": "t" * 36},
        ), patch.object(
            torbox_api,
            "find_usenet_by_title",
            return_value={
                "id": "77",
                "name": "Cached release 1080p",
                "download_state": "completed",
            },
        ), patch.object(
            routes_adult.TORBOX_MONITOR, "status", return_value=monitor
        ), patch.object(
            routes_adult.torbox_api,
            "usenet_stream_url",
            return_value="https://cdn.example/title.mp4",
        ) as stream:
            res = client.get("/api/adult/drunkenslug/sources?guid=guidTitleRoute")
        data = res.get_json()
        self.assertEqual(res.status_code, 200)
        self.assertTrue(data["cache"]["cached"])
        self.assertEqual(data["cache"]["matched_by"], "title")
        self.assertEqual(data["download"]["item_id"], "77")
        self.assertEqual(data["download"]["matched"], "title")
        self.assertEqual(data["play_url"], "https://cdn.example/title.mp4")
        self.assertEqual(stream.call_args.args[1], "77")

    def test_route_rejects_an_unknown_release(self):
        client = app_module.app.test_client()
        res = client.get("/api/adult/drunkenslug/sources?guid=missing")
        self.assertEqual(res.status_code, 404)
        self.assertFalse(res.get_json()["ok"])

    def test_repeated_checks_are_rate_limited(self):
        self._browse(guid="guidRate", title="Rate release 1080p")
        client = app_module.app.test_client()
        with patch.object(routes_adult, "DS_SOURCE_RATE_LIMIT", 1), patch(
            "database_manager.get_settings", return_value={}
        ):
            first = client.get("/api/adult/drunkenslug/sources?guid=guidRate")
            second = client.get("/api/adult/drunkenslug/sources?guid=guidRate")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 429)
        self.assertFalse(second.get_json()["ok"])


class UsenetPlayUrlTests(unittest.TestCase):
    """Fase 5: no player button without a completed TorBox file."""

    def test_largest_video_file_wins(self):
        files = [
            {"id": 1, "name": "sample.nfo", "size": 100},
            {"id": 2, "name": "movie.mkv", "size": 900},
            {"id": 3, "name": "extra.mp4", "size": 300},
        ]
        self.assertEqual(torbox_api._pick_usenet_stream_file(files), "2")

    def test_non_video_files_get_no_player(self):
        self.assertEqual(
            torbox_api._pick_usenet_stream_file([{"id": 4, "name": "readme.txt"}]), ""
        )
        # A single-payload NZB is exposed as file id 0 by TorBox.
        self.assertEqual(torbox_api._pick_usenet_stream_file([]), "0")

    def test_stream_url_waits_for_the_completed_state(self):
        class _Resp:
            status_code = 200

            def json(self):
                return {
                    "data": {
                        "download_state": "downloading",
                        "files": [{"id": 7, "name": "a.mp4", "size": 5}],
                    }
                }

        with patch.object(
            torbox_api.meta_eng.HTTP_SESSION, "get", return_value=_Resp()
        ):
            self.assertEqual(torbox_api.usenet_stream_url("k" * 36, "42"), "")

    def test_completed_download_resolves_the_video_file(self):
        class _Resp:
            status_code = 200

            def json(self):
                return {
                    "data": {
                        "download_state": "completed",
                        "files": [{"id": 7, "name": "a.mp4", "size": 5}],
                    }
                }

        with patch.object(
            torbox_api.meta_eng.HTTP_SESSION, "get", return_value=_Resp()
        ), patch.object(
            torbox_api,
            "_request_torbox_stream_url",
            return_value="https://cdn.example/a.mp4",
        ) as request:
            url = torbox_api.usenet_stream_url("k" * 36, "42")
        self.assertEqual(url, "https://cdn.example/a.mp4")
        self.assertEqual(request.call_args.args[3], "7")

    def test_title_match_prefers_completed_rows(self):
        rows = [
            {"id": 1, "name": "Some.Release.1080p.x265-GRP.mkv", "download_state": "downloading"},
            {"id": 2, "name": "Some.Release.1080p.x265-GRP", "download_state": "completed"},
            {"id": 3, "name": "Completely.Other.mkv", "download_state": "completed"},
        ]
        row = torbox_api.match_usenet_row(rows, "Some.Release.1080p.x265-GRP")
        self.assertEqual(row["id"], 2)
        self.assertIsNone(torbox_api.match_usenet_row(rows, "ab"))

    def test_find_usenet_by_title_queries_mylist(self):
        class _Resp:
            status_code = 200

            def json(self):
                return {
                    "data": [
                        {"id": 5, "name": "Cached.Release.1080p.mkv", "download_state": "completed", "files": []}
                    ]
                }

        diagnostics = {}
        with patch.object(
            torbox_api.meta_eng.HTTP_SESSION, "get", return_value=_Resp()
        ) as request:
            row = torbox_api.find_usenet_by_title(
                "k" * 36, "Cached.Release.1080p", diagnostics=diagnostics
            )
        self.assertEqual(row["id"], "5")
        self.assertEqual(row["download_state"], "completed")
        self.assertTrue(diagnostics["ok"])
        self.assertIn("usenet/mylist", request.call_args.args[0])


class IndexerConnectionProbeTests(unittest.TestCase):
    """The Settings test button must separate "connected" from "has XXX"."""

    class _Resp:
        def __init__(self, status_code=200, *, text="", payload=None):
            self.status_code = status_code
            self.text = text
            self._payload = payload

        def json(self):
            if self._payload is None:
                raise ValueError("no json body")
            return self._payload

    def _probe(self, setting, responses, **kwargs):
        with patch.object(
            settings_service.meta_eng.HTTP_SESSION, "get", side_effect=responses
        ):
            return settings_service._probe_api_key(setting, "production-key", **kwargs)

    def test_nzbgeek_caps_reports_xxx_categories(self):
        payload = {"categories": {"category": [{"id": "2000"}, {"id": "6000"}]}}
        result = self._probe("nzbgeek_api_key", [self._Resp(payload=payload)])
        self.assertTrue(result["valid"])
        self.assertTrue(result["xxx_categories"])
        self.assertEqual(result["categories_count"], 2)
        self.assertIn("XXX categories detected", result["message"])

    def test_nzbgeek_caps_without_xxx_warns(self):
        payload = {"categories": {"category": [{"id": "2000"}, {"id": "5000"}]}}
        result = self._probe("nzbgeek_api_key", [self._Resp(payload=payload)])
        self.assertTrue(result["valid"])
        self.assertFalse(result["xxx_categories"])
        self.assertIn("add an XXX indexer", result["message"])

    def test_nzbgeek_rejected_key_mentions_premium(self):
        result = self._probe("nzbgeek_api_key", [self._Resp(status_code=401)])
        self.assertFalse(result["valid"])
        self.assertIn("premium", result["message"])

    def test_drunkenslug_caps_reports_xxx_categories(self):
        payload = {"categories": {"category": [{"_id": "6000"}, {"_id": "6040"}]}}
        result = self._probe(
            "drunkenslug_api_key",
            [self._Resp(payload={}), self._Resp(payload=payload)],
        )
        self.assertTrue(result["valid"])
        self.assertTrue(result["xxx_categories"])
        self.assertEqual(result["categories_count"], 2)
        self.assertIn("XXX categories detected", result["message"])

    def test_drunkenslug_rejected_key_points_to_apihelp(self):
        body = '<error code="403" description="Incorrect user credentials"/>'
        result = self._probe("drunkenslug_api_key", [self._Resp(text=body)])
        self.assertFalse(result["valid"])
        self.assertIn("apihelp", result["message"])

    def test_drunkenslug_probe_searches_before_trusting_caps(self):
        # caps alone is public and accepts any key, so the probe must search.
        calls = []

        def _get(url, params=None, **kwargs):
            calls.append(dict(params or {}))
            return self._Resp(payload={"channel": {"item": []}})

        with patch.object(settings_service.meta_eng.HTTP_SESSION, "get", side_effect=_get):
            result = settings_service._probe_api_key("drunkenslug_api_key", "production-key")
        self.assertTrue(result["valid"])
        self.assertEqual(calls[0]["t"], "search")
        self.assertIn("search test", result["message"])

    def test_newznab_probe_reads_xxx_from_caps_xml(self):
        caps = (
            "<caps><categories>"
            '<category id="2000" name="Movies"/>'
            '<category id="6000" name="XXX"/>'
            "</categories></caps>"
        )
        result = self._probe(
            "newznab_api_key",
            [self._Resp(text=caps)],
            url="http://127.0.0.1:9117/api/v2.0/indexers/all/results/torznab",
        )
        self.assertTrue(result["valid"])
        self.assertTrue(result["xxx_categories"])
        self.assertEqual(result["categories_count"], 2)

    def test_newznab_probe_reports_missing_xxx(self):
        caps = '<caps><categories><category id="2000" name="Movies"/></categories></caps>'
        result = self._probe(
            "newznab_api_key", [self._Resp(text=caps)], url="https://indexer.example/api"
        )
        self.assertTrue(result["valid"])
        self.assertFalse(result["xxx_categories"])

    def test_prowlarr_probe_counts_indexers_and_xxx(self):
        indexers = [
            {"id": 1, "name": "Tracker", "capabilities": {"categories": [{"id": 2000}, {"id": 6000}]}},
            {"id": 2, "name": "Other", "capabilities": {"categories": [{"id": 5000}]}},
        ]
        result = self._probe(
            "prowlarr_api_key",
            [self._Resp(payload={"version": "1"}), self._Resp(payload=indexers)],
            url="http://127.0.0.1:9696",
        )
        self.assertTrue(result["valid"])
        self.assertEqual(result["indexer_count"], 2)
        self.assertTrue(result["xxx_categories"])
        self.assertIn("2 indexers registered", result["message"])

    def test_test_key_endpoint_forwards_category_flags(self):
        client = app_module.app.test_client()
        caps = "<caps><categories><category id=\"6000\" name=\"XXX\"/></categories></caps>"
        with patch.object(
            settings_service.meta_eng.HTTP_SESSION, "get", return_value=self._Resp(text=caps)
        ):
            body = client.post(
                "/api/settings/test-key",
                json={
                    "setting": "newznab_api_key",
                    "value": "k" * 32,
                    "url": "https://indexer.example/api",
                },
            ).get_json()
        self.assertTrue(body["ok"])
        self.assertTrue(body["valid"])
        self.assertTrue(body["xxx_categories"])
        self.assertEqual(body["categories_count"], 1)
        self.assertNotIn("k" * 32, json.dumps(body))


class ManualFinderStageSplitTests(unittest.TestCase):
    """The manual Finder shows public indexers first, then configured endpoints."""

    SETTINGS = {
        "torbox_api_key": "tb-key",
        "tmdb_api_key": "",
        "newznab_url": "http://127.0.0.1:9117/torznab",
        "newznab_api_key": "nk",
        "prowlarr_url": "http://127.0.0.1:9696",
        "prowlarr_api_key": "pk",
        "nzbfinder_api_key": "",
        "nzbgeek_api_key": "",
    }

    def setUp(self):
        disc_idx.reset_breakers()
        disc_idx.clear_prowlarr_cache()

    def _job_keys(self, **kwargs):
        captured = []

        def _fake_run(jobs, **_kw):
            captured.extend(job[0] for job in list(jobs))
            return [], []

        with patch.object(search_providers.db, "get_settings", return_value=dict(self.SETTINGS)), \
                patch.object(search_providers, "_search_public_torrent_candidates", return_value=[]), \
                patch.object(search_providers.disc_idx, "run_provider_jobs", side_effect=_fake_run):
            search_providers._search_universal_torrent_candidates(
                "Film 2025", category="general_movie", year=2005, **kwargs
            )
        return captured

    def test_public_stage_skips_the_slow_configured_endpoints(self):
        keys = self._job_keys(include_configured=False)
        self.assertIn("tpb_movie", keys)
        self.assertNotIn("prowlarr", keys)
        self.assertNotIn("newznab", keys)

    def test_configured_stage_runs_only_the_configured_endpoints(self):
        keys = self._job_keys(configured_only=True)
        self.assertEqual(sorted(keys), ["newznab", "prowlarr"])

    def test_full_search_still_runs_every_source(self):
        keys = self._job_keys()
        self.assertIn("prowlarr", keys)
        self.assertIn("newznab", keys)
        self.assertIn("tpb_movie", keys)

    def _nzb_job_keys(self, **kwargs):
        captured = []
        settings = {**self.SETTINGS, "drunkenslug_api_key": "dsk-123"}

        def _fake_run(jobs, **_kw):
            captured.extend(job[0] for job in list(jobs))
            return [], []

        with patch.object(search_providers.db, "get_settings", return_value=settings), \
                patch.object(search_providers.disc_idx, "run_provider_jobs", side_effect=_fake_run):
            search_providers._search_public_nzb_candidates(
                "Film 2025", category="general_movie", **kwargs
            )
        return captured

    def test_nzb_stage_split_runs_drunkenslug_only_when_configured(self):
        public = self._nzb_job_keys(include_configured=False)
        self.assertIn("nzbindex", public)
        self.assertNotIn("drunkenslug", public)
        configured = self._nzb_job_keys(configured_only=True)
        self.assertEqual(configured, ["newznab", "prowlarr", "drunkenslug"])
        full = self._nzb_job_keys()
        self.assertIn("drunkenslug", full)
        self.assertIn("nzbindex", full)

    def test_search_cache_endpoint_forwards_the_stage_flag(self):
        self.client = app_module.app.test_client()
        settings = {"torbox_api_key": "tb-key", "tmdb_api_key": ""}
        with patch.object(app_module.db, "get_settings", return_value=settings), \
                patch.object(routes_discovery, "_get_torbox_user_info", return_value={"is_pro": False, "plan": 0}), \
                patch.object(routes_discovery, "_search_universal_torrent_candidates", return_value=[]) as uni, \
                patch.object(routes_discovery, "_search_public_nzb_candidates", return_value=[]):
            resp = self.client.post(
                "/api/discover/search-cache",
                json={"query": "Film 2025", "category": "general_movie", "stage": "fast"},
            )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(uni.call_args.kwargs["include_configured"])
        self.assertFalse(uni.call_args.kwargs["configured_only"])
        self.assertEqual(resp.get_json()["stage"], "fast")


class DrunkenSlugStatusTests(unittest.TestCase):
    """Fase 6: the DrunkenSlug tab describes caps without leaking the key."""

    CAPS_XML = (
        "<caps>"
        '<server title="DrunkenSlug" version="0.8.21" strapline="example"/>'
        '<limits max="100" default="50"/>'
        "<categories>"
        '<category id="2000" name="Movies"/>'
        '<category id="6000" name="XXX"/>'
        "</categories>"
        "</caps>"
    )

    def setUp(self):
        disc_idx.reset_drunkenslug_caps()

    def tearDown(self):
        disc_idx.reset_drunkenslug_caps()

    def test_caps_xml_reports_server_version_limit_and_xxx(self):
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(content=self.CAPS_XML.encode("utf-8"))):
            caps = disc_idx.drunkenslug_caps()
        self.assertTrue(caps["ok"])
        self.assertEqual(caps["server"], "DrunkenSlug")
        self.assertEqual(caps["version"], "0.8.21")
        self.assertEqual(caps["limit"], 100)
        self.assertTrue(caps["xxx"])

    def test_caps_json_is_parsed_too(self):
        payload = {
            "caps": {
                "server": {"title": "DrunkenSlug", "version": "0.8.22"},
                "limits": {"max": 100},
                "categories": {"category": [{"id": "6000"}, {"id": "2000"}]},
            }
        }
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)):
            caps = disc_idx.drunkenslug_caps(force=True)
        self.assertEqual(caps["version"], "0.8.22")
        self.assertEqual(caps["limit"], 100)
        self.assertTrue(caps["xxx"])

    def test_caps_reads_the_live_drunkenslug_underscore_shape(self):
        # DrunkenSlug answers JSON with underscore-prefixed attributes:
        # _strapline/_title, _appversion, _max.
        payload = {
            "caps": {
                "server": {
                    "_appversion": "0.8.21.0",
                    "_version": "0.1",
                    "_title": "DS",
                    "_strapline": "DrunkenSlug",
                },
                "limits": {"_max": "100", "_default": "100"},
                "categories": {"category": [{"_id": "6000"}, {"_id": "2000"}]},
            }
        }
        with patch.object(disc_idx.HTTP, "get", return_value=_FakeResp(json_data=payload)):
            caps = disc_idx.drunkenslug_caps(force=True)
        self.assertTrue(caps["ok"])
        self.assertEqual(caps["server"], "DrunkenSlug")
        self.assertEqual(caps["version"], "0.8.21.0")
        self.assertEqual(caps["limit"], 100)
        self.assertTrue(caps["xxx"])

    def test_caps_are_cached_between_renders(self):
        with patch.object(
            disc_idx.HTTP, "get", return_value=_FakeResp(content=self.CAPS_XML.encode("utf-8"))
        ) as get:
            disc_idx.drunkenslug_caps()
            disc_idx.drunkenslug_caps()
        self.assertEqual(get.call_count, 1)

    def test_caps_failure_is_graceful(self):
        with patch.object(disc_idx.HTTP, "get", side_effect=OSError("offline")):
            caps = disc_idx.drunkenslug_caps()
        self.assertFalse(caps["ok"])
        self.assertEqual(caps["server"], "")
        self.assertIn("DrunkenSlug caps", caps["error"])

    def test_status_reports_stored_key_and_caps_without_the_key(self):
        client = app_module.app.test_client()
        key = "k" * 32
        with patch("database_manager.get_settings", return_value={"drunkenslug_api_key": key}), \
                patch.object(
                    disc_idx.HTTP, "get",
                    return_value=_FakeResp(content=self.CAPS_XML.encode("utf-8")),
                ):
            res = client.get("/api/discovery/drunkenslug/status")
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertTrue(body["ok"])
        self.assertTrue(body["configured"])
        self.assertEqual(body["key_length"], len(key))
        self.assertEqual(body["server"], "DrunkenSlug")
        self.assertEqual(body["version"], "0.8.21")
        self.assertEqual(body["limit"], 100)
        self.assertTrue(body["xxx_categories"])
        self.assertEqual(body["max_results"], 100)
        self.assertEqual(body["account_url"], "https://drunkenslug.com")
        self.assertNotIn(key, res.get_data(as_text=True))

    def test_status_still_shows_caps_without_a_key(self):
        client = app_module.app.test_client()
        with patch("database_manager.get_settings", return_value={}), \
                patch.object(
                    disc_idx.HTTP, "get",
                    return_value=_FakeResp(content=self.CAPS_XML.encode("utf-8")),
                ):
            body = client.get("/api/discovery/drunkenslug/status").get_json()
        self.assertFalse(body["configured"])
        self.assertEqual(body["server"], "DrunkenSlug")
        self.assertTrue(body["xxx_categories"])


if __name__ == "__main__":
    unittest.main()
