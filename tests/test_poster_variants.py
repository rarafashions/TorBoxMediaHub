"""Fase 11.8: poster width variants and the bounded poster cache."""
import os
import tempfile
import time
import unittest

import app as tbh
import routes_discovery

TMDB = "https://image.tmdb.org/t/p/w500/poster.jpg"


class PosterWidthVariantTests(unittest.TestCase):
    def test_tmdb_path_is_rewritten(self):
        for width in ("w185", "w342", "w500", "w780", "original"):
            with self.subTest(width=width):
                self.assertEqual(
                    routes_discovery._poster_width_variant(TMDB, width),
                    f"https://image.tmdb.org/t/p/{width}/poster.jpg",
                )

    def test_query_and_fragment_survive(self):
        url = "https://image.tmdb.org/t/p/w342/poster.jpg?tag=1"
        self.assertEqual(
            routes_discovery._poster_width_variant(url, "w185"),
            "https://image.tmdb.org/t/p/w185/poster.jpg?tag=1",
        )

    def test_other_hosts_are_untouched(self):
        for url in (
            "https://walter.trakt.tv/images/movies/1/poster.jpg",
            "https://s4.anilist.co/file/anilistcdn/media/anime/cover/large/1.jpg",
            "https://image.tmdb.org/other/w500/poster.jpg",
        ):
            with self.subTest(url=url):
                self.assertEqual(routes_discovery._poster_width_variant(url, "w185"), url)

    def test_unknown_size_segment_is_untouched(self):
        url = "https://image.tmdb.org/t/p/h632/poster.jpg"
        self.assertEqual(routes_discovery._poster_width_variant(url, "w185"), url)

    def test_empty_width_is_a_noop(self):
        self.assertEqual(routes_discovery._poster_width_variant(TMDB, ""), TMDB)


class PosterProxyWidthParamTests(unittest.TestCase):
    def setUp(self):
        self.client = tbh.app.test_client()

    def test_unknown_width_hint_is_rejected_before_fetching(self):
        res = self.client.get(
            "/api/discover/poster-proxy?url=https%3A%2F%2Fimage.tmdb.org%2Ft%2Fp%2Fw500%2Fposter.jpg&w=huge"
        )
        self.assertEqual(res.status_code, 400)

    def test_width_hint_keeps_the_public_guard(self):
        # Loopback is blocked regardless of the width hint.
        res = self.client.get("/api/discover/poster-proxy?url=http%3A%2F%2F127.0.0.1%2Fa.jpg&w=w185")
        self.assertEqual(res.status_code, 403)


class PosterCachePruneTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache_dir = self.tmp.name
        self._saved = (
            routes_discovery._POSTER_CACHE_MAX_FILES,
            routes_discovery._POSTER_CACHE_TARGET_FILES,
            routes_discovery._POSTER_CACHE_LAST_PRUNE,
        )
        routes_discovery._POSTER_CACHE_MAX_FILES = 4
        routes_discovery._POSTER_CACHE_TARGET_FILES = 2
        routes_discovery._POSTER_CACHE_LAST_PRUNE = 0.0
        self.addCleanup(self._restore)

    def _restore(self):
        (
            routes_discovery._POSTER_CACHE_MAX_FILES,
            routes_discovery._POSTER_CACHE_TARGET_FILES,
            routes_discovery._POSTER_CACHE_LAST_PRUNE,
        ) = self._saved

    def _seed(self, count):
        now = time.time()
        for index in range(count):
            path = os.path.join(self.cache_dir, f"p{index}.jpg")
            with open(path, "wb") as handle:
                handle.write(b"x" * 300)
            # Older index = older file, so the newest survive.
            os.utime(path, (now - 1000 + index, now - 1000 + index))

    def test_prune_trims_to_target_and_keeps_newest(self):
        self._seed(6)
        routes_discovery._prune_poster_cache(self.cache_dir)
        remaining = sorted(os.listdir(self.cache_dir))
        self.assertEqual(len(remaining), 2)
        self.assertEqual(remaining, ["p4.jpg", "p5.jpg"])

    def test_prune_is_throttled(self):
        self._seed(6)
        routes_discovery._prune_poster_cache(self.cache_dir)
        before = len(os.listdir(self.cache_dir))
        routes_discovery._prune_poster_cache(self.cache_dir)
        self.assertEqual(len(os.listdir(self.cache_dir)), before)

    def test_cache_below_limit_is_untouched(self):
        self._seed(3)
        routes_discovery._prune_poster_cache(self.cache_dir)
        self.assertEqual(len(os.listdir(self.cache_dir)), 3)


class PosterSrcsetContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pathlib import Path

        root = Path(__file__).resolve().parent.parent
        cls.ui = root / "static" / "ui"
        cls.posters = (cls.ui / "core" / "posters.js").read_text(encoding="utf-8")
        cls.app = (cls.ui / "gui-v6.js").read_text(encoding="utf-8")

    def test_shared_module_defines_widths_and_srcset(self):
        for needle in (
            "export const POSTER_WIDTHS = [185, 342, 500];",
            "export function posterVariant(",
            "export function posterAttributes(",
            "srcset: variants.map(",
            "export const CARD_SIZES =",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.posters)

    def test_app_builds_attrs_and_uses_them_for_cards(self):
        cover = (self.ui / "core" / "cover.js").read_text(encoding="utf-8")
        self.assertIn('import { posterAttributes, CARD_SIZES } from "./posters.js";', cover)
        self.assertIn('import { coverAttrs, coverSrc, coverUrlFrom } from "./core/cover.js";', self.app)
        self.assertIn("function posterAttrs(url) {", self.app)
        self.assertIn("return coverAttrs(url);", self.app)
        self.assertGreaterEqual(self.app.count("posterAttrs("), 7)

    def test_detail_poster_stays_high_resolution(self):
        # Detail sheets keep one high-res source (no small srcset) and share the
        # proxy-aware poster builder from `core/discovery/detail.js`.
        detail = (self.ui / "core" / "discovery" / "detail.js").read_text(encoding="utf-8")
        self.assertIn("export function detailPoster(", detail)
        self.assertIn("const src = coverSrc(spec.url);", detail)
        self.assertIn(
            'url: coverUrlFrom(item, ["poster_url", "thumb", "background_url"])',
            self.app,
        )
        self.assertIn('style: "aspect-ratio:2/3"', self.app)


if __name__ == "__main__":
    unittest.main()
