"""Offline tests for the Adults Media Finder availability resolver."""

import json
import unittest
from unittest.mock import patch

import adult_availability
import app as tbh
import routes_adult

HASH_A = "a" * 40
HASH_B = "b" * 40
HASH_C = "c" * 40
NZB_HASH = "d" * 32


def _cache_check_ok(_api_key, _kind, _hashes, diagnostics=None):
    if diagnostics is not None:
        diagnostics.update({"ok": True, "http_status": 200})
    return {HASH_A}


def _english_release():
    return {
        "id": "e265ca40-3ed9-4307-b583-e1a50f2346d0",
        "title": "This Is How I Bring Coffee In The Morning",
        "site": "Brazzers",
        "network": "Aylo",
        "date": "2020-10-03",
        "external_id": "4419182",
        "poster_url": "https://cdn.theporndb.net/scene/poster.jpg",
        "url": "https://www.brazzers.com/scene/1/example",
        "metadata_endpoint": "scenes",
    }


def _jav_release():
    return {
        "id": "06b97b3b-517b-4d5c-a39e-dcf3f74a1d32",
        "title": "SIVR-544: A Very Long Japanese Release Title",
        "site": "S1",
        "network": "S1",
        "date": "2026-12-01",
        "external_id": "sivr-544",
        "poster_url": "https://cdn.theporndb.net/jav/poster.jpg",
        "url": "https://s1.example/scene",
        "metadata_endpoint": "jav",
    }


def _torrent(title, info_hash, seeds=10, leech=2, size=1000, source="APIBay"):
    return {
        "kind": "torrent",
        "hash": info_hash,
        "title": title,
        "magnet": f"magnet:?xt=urn:btih:{info_hash}&dn=test",
        "source": source,
        "sources": [source],
        "seeders": seeds,
        "leechers": leech,
        "peers": seeds + leech,
        "size_bytes": size,
        "health_ratio": round(seeds / max(1, leech), 2),
    }


def _nzb(title, item_id="bs-1", indexer="binsearch"):
    return {
        "kind": "usenet",
        "hash": NZB_HASH,
        "title": title,
        "source": "Binsearch",
        "indexer": indexer,
        "indexer_label": "Binsearch",
        "nzb_item_id": item_id,
        "nzb_url": f"https://binsearch.info/nzb?{item_id}=on",
        "file_size": 2048,
        "published": "2026-12-01T10:00:00+00:00",
    }


class QueryTests(unittest.TestCase):
    def test_jav_external_code_becomes_the_query(self):
        self.assertEqual(adult_availability.release_query(_jav_release()), "SIVR-544")

    def test_english_release_uses_its_title(self):
        self.assertEqual(
            adult_availability.release_query(_english_release()),
            "This Is How I Bring Coffee In The Morning",
        )

    def test_external_code_normalization(self):
        self.assertEqual(adult_availability.jav_code("sivr_544"), "SIVR-544")
        self.assertEqual(adult_availability.jav_code("MDVR-453"), "MDVR-453")
        self.assertEqual(adult_availability.jav_code("4419182"), "")

    def test_release_category_follows_the_catalog_endpoint(self):
        self.assertEqual(adult_availability.release_category(_jav_release()), "jav")
        self.assertEqual(
            adult_availability.release_category(_english_release()), "english_adult"
        )


class ConfiguredProwlarrQueryTests(unittest.TestCase):
    def test_configured_provider_receives_jav_code_or_150_character_title(self):
        import adult_torrent_discovery as torrents
        import database_manager as db
        import discovery_indexers
        settings = {"prowlarr_url": "http://127.0.0.1:9696", "prowlarr_api_key": "test"}
        examples = [("JAV release SDMM-120 " + "x" * 180, "jav", "SDMM-120"),
                    ("JUL-808 " + "x" * 200, "jav", "JUL-808"),
                    ("A " + "x" * 180, "english_adult", ("A " + "x" * 180)[:150])]
        for query, category, expected in examples:
            with self.subTest(category=category, expected=expected):
                torrents._CACHE.clear()
                item = adult_availability.manual_release(query, category)
                with patch.object(db, "get_settings", return_value=settings), \
                     patch.object(discovery_indexers, "search_prowlarr", return_value=[]) as prowlarr:
                    result = adult_availability.resolve(item, "test-torbox", include_nzb=False, broaden=False, stage="configured")
                self.assertEqual(result["query"], expected)
                self.assertEqual(prowlarr.call_args.args[0], expected)
                self.assertEqual(prowlarr.call_args.kwargs["want"], "torrent")


class ManualQueryTests(unittest.TestCase):
    def test_jav_code_is_detected_from_manual_query(self):
        item = adult_availability.manual_release(" midv_123 ", "all")
        self.assertEqual(item["title"], "midv_123")
        self.assertEqual(item["external_id"], "MIDV-123")
        self.assertEqual(item["metadata_endpoint"], "jav")
        self.assertEqual(adult_availability.release_category(item), "jav")
        self.assertEqual(adult_availability.release_query(item), "MIDV-123")

    def test_english_title_defaults_to_english_adult(self):
        title = "This Is How I Bring Coffee In The Morning"
        item = adult_availability.manual_release(title)
        self.assertEqual(item["external_id"], "")
        self.assertEqual(adult_availability.release_category(item), "english_adult")
        self.assertEqual(adult_availability.release_query(item), title)

    def test_english_filter_keeps_a_code_as_a_title_query(self):
        item = adult_availability.manual_release("MIDV-123", "english_adult")
        self.assertEqual(item["external_id"], "")
        self.assertEqual(adult_availability.release_category(item), "english_adult")
        self.assertEqual(adult_availability.release_query(item), "MIDV-123")

    def test_manual_release_has_no_upstream_links(self):
        item = adult_availability.manual_release("MIDV-123")
        self.assertEqual(item["poster_url"], "")
        self.assertEqual(item["url"], "")

    def test_urls_and_control_characters_are_rejected(self):
        for value in (
            "https://example.com/scene",
            "www.example.com",
            "example.com/path",
            "bad\x00query",
        ):
            with self.subTest(value=value):
                with self.assertRaises(adult_availability.AvailabilityError) as caught:
                    adult_availability.manual_release(value)
                self.assertEqual(caught.exception.status, 400)

    def test_short_queries_are_rejected_and_long_non_jav_is_truncated(self):
        with self.assertRaises(adult_availability.AvailabilityError):
            adult_availability.manual_release("a")
        for length in (120, 121, 150, 151, 300):
            with self.subTest(length=length):
                item = adult_availability.manual_release("x" * length, "english_adult")
                self.assertEqual(len(adult_availability.release_query(item)), min(length, 150))

    def test_selected_jav_uses_only_embedded_code_even_in_long_title(self):
        for code in ("SDMM-120", "JUL-808"):
            item = adult_availability.manual_release("A " * 90 + code + " long title", "jav")
            self.assertEqual(adult_availability.release_query(item), code)
            self.assertEqual(adult_availability.manual_query_variants(item)[0], code)

    def test_url_and_control_characters_beyond_truncation_are_rejected(self):
        for suffix in (" https://example.com/path", "\x00"):
            with self.subTest(suffix=repr(suffix)):
                with self.assertRaises(adult_availability.AvailabilityError):
                    adult_availability.manual_release("x" * 155 + suffix, "english_adult")

    def test_unknown_content_filter_is_rejected(self):
        with self.assertRaises(adult_availability.AvailabilityError) as caught:
            adult_availability.manual_release("MIDV-123", "movie")
        self.assertEqual(caught.exception.status, 400)


class MatchingTests(unittest.TestCase):
    def test_jav_code_match_accepts_separator_variants(self):
        item = _jav_release()
        for title in ("SIVR_544.1080p", "SIVR 544 [uncensored]", "sivr-544"):
            with self.subTest(title=title):
                matched, score = adult_availability._matches(item, title)
                self.assertTrue(matched)
                self.assertEqual(score, 1.0)

    def test_jav_code_does_not_match_a_longer_number(self):
        matched, score = adult_availability._matches(_jav_release(), "SIVR-5440.1080p")
        self.assertFalse(matched)
        self.assertLess(score, adult_availability.MATCH_THRESHOLD)

    def test_english_title_match_tolerates_site_prefix_and_quality_tags(self):
        item = _english_release()
        matched, _score = adult_availability._matches(
            item,
            "Brazzers - This Is How I Bring Coffee In The Morning 1080p XXX",
        )
        self.assertTrue(matched)

    def test_unrelated_title_is_filtered(self):
        matched, score = adult_availability._matches(
            _english_release(), "An Unrelated Scene With Different Performers 1080p"
        )
        self.assertFalse(matched)
        self.assertLess(score, adult_availability.MATCH_THRESHOLD)

    def test_sentinel_hash_is_dropped(self):
        payload = {
            "items": [
                _torrent("This Is How I Bring Coffee In The Morning 1080p", "0" * 40)
            ]
        }
        rows, filtered = adult_availability._match_torrents(_english_release(), payload)
        self.assertEqual(rows, [])
        self.assertEqual(filtered, 1)

    def test_release_public_only_exposes_https_links(self):
        item = _english_release()
        item["poster_url"] = "http://insecure.example/poster.jpg"
        item["url"] = "javascript:alert(1)"
        public = adult_availability.release_public(item)
        self.assertEqual(public["poster_url"], "")
        self.assertEqual(public["url"], "")

    def test_release_public_falls_back_to_the_thumb_cover(self):
        # Catalog feeds expose the cover as ``thumb`` only. A release built from
        # that shape must still carry its cover into the download payload.
        item = _jav_release()
        item.pop("poster_url", None)
        item["thumb"] = "https://cdn.example/jav-cover.jpg"
        public = adult_availability.release_public(item)
        self.assertEqual(public["poster_url"], "https://cdn.example/jav-cover.jpg")


class BroadeningTests(unittest.TestCase):
    def test_jav_variants_try_the_code_without_separator(self):
        self.assertEqual(
            adult_availability.query_variants(_jav_release()),
            ["SIVR-544", "SIVR544"],
        )

    def test_manual_code_title_broadens_to_the_separatorless_code(self):
        item = adult_availability.manual_release("MIDV-123", "english_adult")
        self.assertEqual(
            adult_availability.query_variants(item), ["MIDV-123", "MIDV123"]
        )

    def test_leading_code_in_a_title_is_tried_second(self):
        item = {
            "title": "SIVR-544 A Very Long Japanese Release Title",
            "external_id": "",
            "metadata_endpoint": "jav",
        }
        self.assertEqual(
            adult_availability.query_variants(item),
            ["SIVR-544 A Very Long Japanese Release Title", "SIVR-544"],
        )

    def test_prose_is_not_mistaken_for_a_release_code(self):
        self.assertEqual(adult_availability._leading_code("Anal 123 Party"), "")
        self.assertEqual(adult_availability._leading_code("SIVR 544 title"), "SIVR-544")

    def test_core_variant_strips_quality_tags_and_brackets(self):
        item = {
            "title": "Brazzers - Coffee Morning [1080p] XXX",
            "external_id": "",
            "metadata_endpoint": "scenes",
        }
        variants = adult_availability.query_variants(item)
        self.assertEqual(variants[0], "Brazzers - Coffee Morning [1080p] XXX")
        self.assertNotIn("1080p", variants[1].lower())
        self.assertNotIn("xxx", variants[1].lower())

    def test_variants_are_capped_and_deduplicated(self):
        item = {
            "title": "Morning Coffee",
            "external_id": "",
            "metadata_endpoint": "scenes",
        }
        variants = adult_availability.query_variants(item)
        self.assertLessEqual(len(variants), adult_availability.MAX_QUERY_ATTEMPTS)
        self.assertEqual(len(variants), len({value.lower() for value in variants}))

    def test_empty_primary_result_is_broadened(self):
        item = _english_release()
        calls = []

        def fake_search(query, stage="all"):
            calls.append(query)
            if query == item["title"]:
                return {"items": [_torrent("Unrelated Scene 1080p", HASH_C)], "providers": []}
            return {
                "items": [
                    _torrent("This Is How I Bring Coffee In The Morning 1080p", HASH_A)
                ],
                "providers": [],
            }

        with patch.object(adult_availability.adult_torrent, "search", side_effect=fake_search), \
             patch.object(adult_availability.adult_nzb, "search", return_value={"items": []}), \
             patch.object(
                 adult_availability,
                 "_check_torbox_cached_hashes",
                 side_effect=_cache_check_ok,
             ):
            payload = adult_availability.resolve(item, "secret")

        self.assertEqual(len(calls), 2)
        self.assertEqual(payload["counts"]["cached"], 1)
        self.assertEqual(payload["matched_query"], calls[1])
        self.assertTrue(payload["query_attempts"][1]["broadened"])
        self.assertFalse(payload["query_attempts"][0]["broadened"])
        self.assertIn("keyword variant", payload["message"])

    def test_matched_rows_expose_a_match_score(self):
        rows, _filtered = adult_availability._match_torrents(
            _english_release(),
            {"items": [_torrent("This Is How I Bring Coffee In The Morning 1080p", HASH_A)]},
        )
        self.assertEqual(len(rows), 1)
        self.assertGreaterEqual(rows[0]["match_score"], adult_availability.MATCH_THRESHOLD)

    def test_no_broadening_when_every_source_fails(self):
        with patch.object(
            adult_availability.adult_torrent, "search", side_effect=RuntimeError("down")
        ) as torrent_search, patch.object(
            adult_availability.adult_nzb, "search", side_effect=RuntimeError("down")
        ) as nzb_search:
            with self.assertRaises(adult_availability.AvailabilityError):
                adult_availability.resolve(_english_release(), "secret")
        self.assertEqual(torrent_search.call_count, 1)
        self.assertEqual(nzb_search.call_count, 1)

    def test_failed_broadening_after_an_empty_first_pass_is_not_an_outage(self):
        item = _english_release()

        def torrent_search(query, stage="all"):
            if query == item["title"]:
                return {"items": [], "providers": []}
            raise RuntimeError("down")

        with patch.object(adult_availability.adult_torrent, "search", side_effect=torrent_search), \
                patch.object(adult_availability.adult_nzb, "search", return_value={"items": []}):
            payload = adult_availability.resolve(item, "secret")

        self.assertTrue(payload["ok"])
        self.assertEqual(len(payload["query_attempts"]), 2)
        self.assertEqual(payload["matched_query"], item["title"])
        self.assertIn("Some indexers", payload["message"])


class ResolveTests(unittest.TestCase):
    def _payload(self, cached=None, failure=None):
        cached = cached if cached is not None else {HASH_A}

        def fake_check(_api_key, _kind, hashes, diagnostics=None):
            if diagnostics is not None:
                if failure:
                    diagnostics.update(failure)
                else:
                    diagnostics.update({"ok": True, "http_status": 200})
            self.assertIn(HASH_A, hashes)
            return cached

        return fake_check

    def test_cached_uncached_and_nzb_are_split(self):
        torrent_payload = {
            "ok": True,
            "items": [
                _torrent("Brazzers - This Is How I Bring Coffee In The Morning 1080p", HASH_A),
                _torrent("This Is How I Bring Coffee In The Morning 720p", HASH_B, seeds=4),
                _torrent("Unrelated Scene 1080p", HASH_C),
            ],
            "providers": [{"provider": "APIBay", "status": "results", "count": 3}],
        }
        nzb_payload = {
            "ok": True,
            "items": [
                _nzb("This Is How I Bring Coffee In The Morning 1080p NZB"),
                _nzb("Unrelated Scene NZB", item_id="bs-2"),
            ],
            "providers": [{"id": "binsearch", "label": "Binsearch", "status": "results", "count": 2}],
        }
        with patch.object(adult_availability.adult_torrent, "search", return_value=torrent_payload), \
             patch.object(adult_availability.adult_nzb, "search", return_value=nzb_payload), \
             patch.object(
                 adult_availability,
                 "_check_torbox_cached_hashes",
                 side_effect=self._payload(),
             ):
            payload = adult_availability.resolve(_english_release(), "secret-torbox-key")

        self.assertTrue(payload["ok"])
        self.assertEqual(payload["counts"]["cached"], 1)
        self.assertEqual(payload["counts"]["uncached"], 1)
        self.assertEqual(payload["counts"]["nzb"], 1)
        self.assertEqual(payload["torrents"]["cached"][0]["hash"], HASH_A)
        self.assertTrue(payload["torrents"]["cached"][0]["cached"])
        self.assertFalse(payload["torrents"]["uncached"][0]["cached"])
        self.assertEqual(payload["torrents"]["uncached"][0]["hash"], HASH_B)
        self.assertEqual(payload["nzb"][0]["nzb_item_id"], "bs-1")
        self.assertNotIn("nzb_url", payload["nzb"][0])
        self.assertEqual(payload["release"]["category"], "english_adult")
        self.assertNotIn("secret-torbox-key", json.dumps(payload))
        self.assertEqual(
            [row["id"] for row in payload["recommended_order"]],
            [
                "drunkenslug",
                "torbox_cached",
                "torrent_uncached",
                "nzb_other",
                "prowlarr",
                "ytdlp",
                "aria2c",
            ],
        )
        self.assertEqual(payload["recommended_order"][1]["count"], 1)
        self.assertEqual(payload["nzb_groups"]["drunkenslug"], [])
        self.assertEqual(len(payload["nzb_groups"]["nzb_other"]), 1)
        self.assertEqual(payload["release_page_url"], _english_release()["url"])
        self.assertIn(payload["webdl"], {"ok", "conditional", "unsupported", "unknown"})

    def test_drunkenslug_nzb_is_reported_apart_from_other_indexers(self):
        torrent_payload = {"items": [], "providers": []}
        ds_row = _nzb(
            "This Is How I Bring Coffee In The Morning 1080p",
            item_id="ds-" + "a" * 32,
            indexer="drunkenslug",
        )
        other_row = _nzb(
            "This Is How I Bring Coffee In The Morning 720p",
            item_id="bs-2",
            indexer="binsearch",
        )
        other_row["hash"] = "c" * 40
        nzb_payload = {"items": [ds_row, other_row], "providers": []}
        with patch.object(adult_availability.adult_torrent, "search", return_value=torrent_payload), \
             patch.object(adult_availability.adult_nzb, "search", return_value=nzb_payload):
            payload = adult_availability.resolve(_english_release(), "secret-torbox-key")

        self.assertEqual(payload["counts"]["nzb"], 2)
        self.assertEqual(payload["counts"]["drunkenslug"], 1)
        self.assertEqual(payload["counts"]["nzb_other"], 1)
        self.assertEqual(len(payload["nzb_groups"]["drunkenslug"]), 1)
        order = {row["id"]: row for row in payload["recommended_order"]}
        self.assertEqual(order["drunkenslug"]["rank"], 1)
        self.assertEqual(order["drunkenslug"]["count"], 1)
        self.assertTrue(order["drunkenslug"]["available"])

    def test_cache_failure_reports_unknown_instead_of_uncached(self):
        torrent_payload = {
            "items": [
                _torrent("This Is How I Bring Coffee In The Morning 1080p", HASH_A),
                _torrent("This Is How I Bring Coffee In The Morning 720p", HASH_B),
            ],
            "providers": [],
        }
        with patch.object(adult_availability.adult_torrent, "search", return_value=torrent_payload), \
             patch.object(adult_availability.adult_nzb, "search", return_value={"items": []}), \
             patch.object(
                 adult_availability,
                 "_check_torbox_cached_hashes",
                 side_effect=self._payload(failure={"ok": False, "http_status": 401}),
             ):
            payload = adult_availability.resolve(_english_release(), "secret-torbox-key")

        self.assertFalse(payload["cache"]["ok"])
        self.assertEqual(payload["counts"]["unknown"], 2)
        self.assertEqual(payload["counts"]["cached"], 0)
        self.assertEqual(payload["counts"]["uncached"], 0)
        self.assertEqual(payload["torrents"]["uncached"], [])
        self.assertIn("could not be verified", payload["message"])

    def test_missing_torbox_key_is_rejected_before_any_search(self):
        with patch.object(adult_availability.adult_torrent, "search") as torrent_search:
            with self.assertRaises(adult_availability.AvailabilityError) as caught:
                adult_availability.resolve(_english_release(), "   ")
        self.assertEqual(caught.exception.status, 400)
        torrent_search.assert_not_called()

    def test_one_indexer_outage_keeps_the_other_results(self):
        nzb_payload = {
            "items": [_nzb("This Is How I Bring Coffee In The Morning NZB")],
            "providers": [],
        }
        with patch.object(
            adult_availability.adult_torrent, "search", side_effect=RuntimeError("down")
        ), patch.object(adult_availability.adult_nzb, "search", return_value=nzb_payload):
            payload = adult_availability.resolve(_english_release(), "secret-torbox-key")

        self.assertTrue(payload["ok"])
        self.assertEqual(payload["counts"]["nzb"], 1)
        self.assertEqual(payload["search"]["errors"][0]["source"], "torrent")
        self.assertIn("Some indexers", payload["message"])

    def test_provider_failure_reason_is_exposed(self):
        torrent_payload = {
            "items": [],
            "providers": [
                {
                    "provider": "Prowlarr",
                    "status": "error",
                    "count": 0,
                    "error": "HTTPConnectionPool(host='127.0.0.1', port=9696): Max retries exceeded",
                }
            ],
        }
        nzb_payload = {
            "items": [_nzb("This Is How I Bring Coffee In The Morning NZB")],
            "providers": [],
        }
        with patch.object(
            adult_availability.adult_torrent, "search", return_value=torrent_payload
        ), patch.object(adult_availability.adult_nzb, "search", return_value=nzb_payload), patch.object(
            adult_availability, "_check_torbox_cached_hashes", side_effect=self._payload()
        ):
            payload = adult_availability.resolve(_english_release(), "secret-torbox-key")

        row = next(r for r in payload["search"]["torrent"] if r["id"] == "Prowlarr")
        self.assertEqual(row["status"], "error")
        self.assertIn("Max retries exceeded", row["error"])

    def test_both_indexers_failing_raises_a_safe_error(self):
        with patch.object(
            adult_availability.adult_torrent, "search", side_effect=RuntimeError("down")
        ), patch.object(
            adult_availability.adult_nzb, "search", side_effect=RuntimeError("down")
        ):
            with self.assertRaises(adult_availability.AvailabilityError) as caught:
                adult_availability.resolve(_english_release(), "secret-torbox-key")
        self.assertEqual(caught.exception.status, 502)
        self.assertNotIn("secret", str(caught.exception))

    def test_duplicate_hashes_are_checked_once(self):
        torrent_payload = {
            "items": [
                _torrent("This Is How I Bring Coffee In The Morning", HASH_A),
                _torrent("This Is How I Bring Coffee In The Morning duplicate", HASH_A),
            ],
            "providers": [],
        }
        with patch.object(adult_availability.adult_torrent, "search", return_value=torrent_payload), \
             patch.object(adult_availability.adult_nzb, "search", return_value={"items": []}), \
             patch.object(
                 adult_availability,
                 "_check_torbox_cached_hashes",
                 side_effect=self._payload(failure={"ok": False, "http_status": 503}),
             ):
            payload = adult_availability.resolve(_english_release(), "secret-torbox-key")
        self.assertEqual(payload["counts"]["unknown"], 1)


class CacheTests(unittest.TestCase):
    def setUp(self):
        adult_availability.clear_cache()

    def tearDown(self):
        adult_availability.clear_cache()

    def _torrent_payload(self):
        return {
            "items": [
                _torrent("This Is How I Bring Coffee In The Morning 1080p", HASH_A)
            ],
            "providers": [],
        }

    def test_second_call_hits_the_cache(self):
        with patch.object(
            adult_availability.adult_torrent,
            "search",
            return_value=self._torrent_payload(),
        ) as search, patch.object(
            adult_availability.adult_nzb, "search", return_value={"items": []}
        ), patch.object(
            adult_availability, "_check_torbox_cached_hashes", side_effect=_cache_check_ok
        ):
            first = adult_availability.resolve_cached(_english_release(), "secret")
            second = adult_availability.resolve_cached(_english_release(), "secret")

        self.assertFalse(first["cache_state"]["hit"])
        self.assertTrue(second["cache_state"]["hit"])
        self.assertGreaterEqual(second["cache_state"]["age_seconds"], 0)
        self.assertEqual(search.call_count, 1)
        self.assertEqual(second["counts"]["cached"], 1)

    def test_force_refreshes_and_keeps_the_new_result(self):
        with patch.object(
            adult_availability.adult_torrent,
            "search",
            return_value=self._torrent_payload(),
        ) as search, patch.object(
            adult_availability.adult_nzb, "search", return_value={"items": []}
        ), patch.object(
            adult_availability, "_check_torbox_cached_hashes", side_effect=_cache_check_ok
        ):
            adult_availability.resolve_cached(_english_release(), "secret")
            forced = adult_availability.resolve_cached(
                _english_release(), "secret", force=True
            )
            after = adult_availability.resolve_cached(_english_release(), "secret")

        self.assertFalse(forced["cache_state"]["hit"])
        self.assertTrue(after["cache_state"]["hit"])
        self.assertEqual(search.call_count, 2)

    def test_expired_entry_is_resolved_again(self):
        clock = {"now": 1000.0}
        with patch.object(
            adult_availability, "_cache_now", side_effect=lambda: clock["now"]
        ), patch.object(
            adult_availability.adult_torrent,
            "search",
            return_value=self._torrent_payload(),
        ) as search, patch.object(
            adult_availability.adult_nzb, "search", return_value={"items": []}
        ), patch.object(
            adult_availability, "_check_torbox_cached_hashes", side_effect=_cache_check_ok
        ):
            first = adult_availability.resolve_cached(_english_release(), "secret")
            clock["now"] += adult_availability.CACHE_TTL_FULL + 1
            second = adult_availability.resolve_cached(_english_release(), "secret")

        self.assertFalse(first["cache_state"]["hit"])
        self.assertFalse(second["cache_state"]["hit"])
        self.assertEqual(search.call_count, 2)

    def test_api_key_change_does_not_reuse_another_account(self):
        with patch.object(
            adult_availability.adult_torrent,
            "search",
            return_value=self._torrent_payload(),
        ) as search, patch.object(
            adult_availability.adult_nzb, "search", return_value={"items": []}
        ), patch.object(
            adult_availability, "_check_torbox_cached_hashes", side_effect=_cache_check_ok
        ):
            adult_availability.resolve_cached(_english_release(), "secret-a")
            adult_availability.resolve_cached(_english_release(), "secret-b")

        self.assertEqual(search.call_count, 2)

    def test_stage_is_part_of_the_cache_key(self):
        item = _english_release()
        local = adult_availability.build_cache_key(item, "secret", True, stage="local")
        configured = adult_availability.build_cache_key(
            item, "secret", True, stage="configured"
        )
        self.assertNotEqual(local, configured)
        self.assertEqual(
            adult_availability.build_cache_key(item, "secret", True),
            adult_availability.build_cache_key(item, "secret", True, stage="all"),
        )

    def test_nzb_flag_is_part_of_the_cache_key(self):
        with patch.object(
            adult_availability.adult_torrent,
            "search",
            return_value=self._torrent_payload(),
        ) as torrent_search, patch.object(
            adult_availability.adult_nzb,
            "search",
            return_value={"items": []},
        ) as nzb_search, patch.object(
            adult_availability, "_check_torbox_cached_hashes", side_effect=_cache_check_ok
        ):
            adult_availability.resolve_cached(
                _english_release(), "secret", include_nzb=True
            )
            adult_availability.resolve_cached(
                _english_release(), "secret", include_nzb=False
            )

        self.assertEqual(torrent_search.call_count, 2)
        self.assertEqual(nzb_search.call_count, 1)

    def test_cache_key_normalizes_manual_queries_and_hides_the_key(self):
        first = adult_availability.build_cache_key(
            adult_availability.manual_release("MIDV-123"),
            "super-secret-key",
            True,
            scope="manual",
        )
        second = adult_availability.build_cache_key(
            adult_availability.manual_release(" midv_123 "),
            "super-secret-key",
            True,
            scope="manual",
        )
        self.assertEqual(first, second)
        self.assertNotIn("super-secret-key", first)

    def test_resolve_passes_stage_to_searchers(self):
        item = _english_release()
        calls = []

        def torrent_search(query, stage="all"):
            calls.append(("torrent", stage))
            return {"items": [_torrent(item["title"], HASH_A)], "providers": []}

        def nzb_search(query, sort="newest", stage="all"):
            calls.append(("nzb", stage))
            return {"items": [], "providers": []}

        with patch.object(
            adult_availability.adult_torrent, "search", side_effect=torrent_search
        ), patch.object(
            adult_availability.adult_nzb, "search", side_effect=nzb_search
        ), patch.object(
            adult_availability, "_check_torbox_cached_hashes", side_effect=_cache_check_ok
        ), patch.object(
            adult_availability,
            "configured_stage_summary",
            return_value={"configured": True, "indexers": ["prowlarr"]},
        ):
            payload = adult_availability.resolve(item, "secret", stage="configured")

        self.assertEqual(payload["stage"], "configured")
        self.assertEqual(payload["stage2"]["indexers"], ["prowlarr"])
        self.assertEqual({stage for _, stage in calls}, {"configured"})

    def test_unknown_stage_is_rejected(self):
        with self.assertRaises(adult_availability.AvailabilityError):
            adult_availability.resolve(_english_release(), "secret", stage="bogus")

    def test_configured_stage_summary_unions_torrent_and_nzb(self):
        with patch.object(
            adult_availability.adult_torrent,
            "configured_stage_indexers",
            return_value=["prowlarr"],
        ), patch.object(
            adult_availability.adult_nzb,
            "configured_stage_indexers",
            return_value=["newznab", "prowlarr"],
        ):
            summary = adult_availability.configured_stage_summary()
        self.assertTrue(summary["configured"])
        self.assertTrue(summary["torrent"])
        self.assertTrue(summary["nzb"])
        self.assertEqual(summary["indexers"], ["newznab", "prowlarr"])

        with patch.object(
            adult_availability.adult_torrent, "configured_stage_indexers", return_value=[]
        ), patch.object(
            adult_availability.adult_nzb, "configured_stage_indexers", return_value=[]
        ):
            empty = adult_availability.configured_stage_summary()
        self.assertFalse(empty["configured"])
        self.assertEqual(empty["indexers"], [])

    def test_feed_scope_skips_broadening(self):
        item = _english_release()
        calls = []

        def fake_search(query, stage="all"):
            calls.append(query)
            return {"items": [], "providers": []}

        with patch.object(adult_availability.adult_torrent, "search", side_effect=fake_search), \
                patch.object(adult_availability.adult_nzb, "search", return_value={"items": []}):
            payload = adult_availability.resolve_cached(item, "secret", scope="feed")

        self.assertEqual(calls, [item["title"]])
        self.assertEqual(payload["query_attempts"], [{"query": item["title"], "broadened": False}])

    def test_cache_store_is_bounded(self):
        base = {"ok": True, "cache": {"ok": True}, "search": {"errors": []}}
        with patch.object(adult_availability, "resolve", return_value=base):
            for index in range(adult_availability.CACHE_MAX_ENTRIES + 5):
                item = adult_availability.manual_release(f"query {index}")
                adult_availability.resolve_cached(item, "secret", scope="manual")
        self.assertLessEqual(
            adult_availability.cache_size(), adult_availability.CACHE_MAX_ENTRIES
        )


class AvailabilityRouteTests(unittest.TestCase):
    RELEASE_ID = "e265ca40-3ed9-4307-b583-e1a50f2346d0"

    def setUp(self):
        routes_adult._reset_manual_rate_limit()

    def test_torbox_key_is_required(self):
        client = tbh.app.test_client()
        with patch(
            "routes_adult.adult_catalog.detail",
            return_value={"ok": True, "configured": True, "item": _english_release()},
        ), patch("routes_adult.db.get_settings", return_value={}):
            response = client.get(
                f"/api/adult/catalog/release/{self.RELEASE_ID}/availability"
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn("TorBox API Key", response.get_json()["error"])

    def test_successful_route_returns_resolver_payload(self):
        client = tbh.app.test_client()
        payload = {"ok": True, "configured": True, "counts": {"cached": 1}}
        with patch(
            "routes_adult.adult_catalog.detail",
            return_value={"ok": True, "configured": True, "item": _english_release()},
        ), patch(
            "routes_adult.db.get_settings", return_value={"torbox_api_key": "secret"}
        ), patch(
            "routes_adult.adult_availability.resolve_cached", return_value=payload
        ) as resolver:
            response = client.get(
                f"/api/adult/catalog/release/{self.RELEASE_ID}/availability"
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["counts"]["cached"], 1)
        resolver.assert_called_once()
        self.assertEqual(resolver.call_args.args[0]["title"], _english_release()["title"])
        self.assertTrue(resolver.call_args.kwargs["include_nzb"])
        self.assertFalse(resolver.call_args.kwargs["force"])
        self.assertEqual(resolver.call_args.kwargs["scope"], "release")

    def test_release_force_flag_is_forwarded(self):
        client = tbh.app.test_client()
        with patch(
            "routes_adult.adult_catalog.detail",
            return_value={"ok": True, "configured": True, "item": _english_release()},
        ), patch(
            "routes_adult.db.get_settings", return_value={"torbox_api_key": "secret"}
        ), patch(
            "routes_adult.adult_availability.resolve_cached", return_value={"ok": True}
        ) as resolver:
            response = client.get(
                f"/api/adult/catalog/release/{self.RELEASE_ID}/availability?force=1&nzb=0"
            )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(resolver.call_args.kwargs["force"])
        self.assertFalse(resolver.call_args.kwargs["include_nzb"])

    def test_manual_route_rejects_urls_before_any_search(self):
        client = tbh.app.test_client()
        with patch(
            "routes_adult.db.get_settings",
            return_value={"torbox_api_key": "secret"},
        ), patch("routes_adult.adult_availability.resolve_cached") as resolver:
            response = client.get(
                "/api/adult/availability/search",
                query_string={"q": "https://example.com/scene"},
            )
        self.assertEqual(response.status_code, 400)
        resolver.assert_not_called()

    def test_manual_route_requires_a_torbox_key(self):
        client = tbh.app.test_client()
        with patch("routes_adult.db.get_settings", return_value={}):
            response = client.get(
                "/api/adult/availability/search",
                query_string={"q": "MIDV-123"},
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn("TorBox API Key", response.get_json()["error"])

    def test_manual_route_uses_a_validated_release(self):
        client = tbh.app.test_client()
        payload = {
            "ok": True,
            "counts": {"cached": 1},
            "release": {"category": "jav"},
        }
        with patch(
            "routes_adult.db.get_settings", return_value={"torbox_api_key": "secret"}
        ), patch(
            "routes_adult.adult_availability.resolve_cached", return_value=payload
        ) as resolver:
            response = client.get(
                "/api/adult/availability/search",
                query_string={
                    "q": "midv_123",
                    "content": "jav",
                    "force": "1",
                    "nzb": "0",
                },
            )
        self.assertEqual(response.status_code, 200)
        item = resolver.call_args.args[0]
        self.assertEqual(item["external_id"], "MIDV-123")
        self.assertEqual(adult_availability.release_category(item), "jav")
        self.assertEqual(item["poster_url"], "")
        self.assertTrue(resolver.call_args.kwargs["force"])
        self.assertFalse(resolver.call_args.kwargs["include_nzb"])
        self.assertEqual(resolver.call_args.kwargs["scope"], "manual")

    def test_manual_route_forwards_stage_and_rejects_unknown(self):
        client = tbh.app.test_client()
        with patch(
            "routes_adult.db.get_settings", return_value={"torbox_api_key": "secret"}
        ), patch(
            "routes_adult.adult_availability.resolve_cached", return_value={"ok": True}
        ) as resolver:
            ok = client.get(
                "/api/adult/availability/search",
                query_string={"q": "MIDV-123", "stage": "configured"},
            )
            bad = client.get(
                "/api/adult/availability/search",
                query_string={"q": "MIDV-123", "stage": "bogus"},
            )
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(resolver.call_args.kwargs["stage"], "configured")
        self.assertEqual(bad.status_code, 400)
        self.assertIn("Unknown search stage", bad.get_json()["error"])

    def test_manual_route_rate_limits_repeated_searches(self):
        client = tbh.app.test_client()
        with patch.object(routes_adult, "MANUAL_RATE_LIMIT", 1), patch(
            "routes_adult.db.get_settings", return_value={"torbox_api_key": "secret"}
        ), patch(
            "routes_adult.adult_availability.resolve_cached", return_value={"ok": True}
        ):
            first = client.get(
                "/api/adult/availability/search",
                query_string={"q": "MIDV-123"},
            )
            second = client.get(
                "/api/adult/availability/search",
                query_string={"q": "MIDV-123"},
            )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 429)
        self.assertIn("Too many", second.get_json()["error"])

    def test_unconfigured_catalog_does_not_require_torbox(self):
        client = tbh.app.test_client()
        with patch(
            "routes_adult.adult_catalog.detail",
            return_value={
                "ok": True,
                "configured": False,
                "item": None,
                "message": "ThePornDB API key is not set in Settings.",
            },
        ), patch("routes_adult.adult_availability.resolve_cached") as resolver:
            response = client.get(
                f"/api/adult/catalog/release/{self.RELEASE_ID}/availability"
            )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.get_json()["configured"])
        resolver.assert_not_called()

    def test_invalid_release_id_is_rejected(self):
        client = tbh.app.test_client()
        response = client.get("/api/adult/catalog/release/not-a-uuid/availability")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.get_json()["ok"])

    def test_single_token_prefix_matches_and_orders_bare_query_first(self):
        import adult_availability as avail

        variants = avail.manual_query_variants({"id": "manual-1", "title": "BDST"})
        self.assertEqual(variants[0], "BDST")
        score = avail.match_score(
            {"id": "manual-1", "title": "BDST"},
            "[FHD] BDST-089 Long Release Title With Tags 1080p",
        )
        self.assertGreaterEqual(score, avail.MATCH_THRESHOLD)


if __name__ == "__main__":
    unittest.main()
