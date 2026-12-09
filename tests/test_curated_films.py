"""Tests for the Film Kurasi curated film feeds.

The scrapers are exercised against trimmed HTML fixtures (real markup shapes
from each site) and the feed builder/DB round-trip stays offline: the network
fetch is patched, so no test touches the internet.
"""

import json
import os
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("TBH_DATA_DIR", tempfile.mkdtemp(prefix="tbh-curated-"))

import curated_films as cf
import database_manager as db


LETTERBOXD_FIXTURE = """
<ul class="poster-list">
<li class="posteritem numbered-list-item" data-item-name="Harakiri (1962)"
    data-item-slug="harakiri" data-item-link="/film/harakiri/"
    data-postered-identifier='{&quot;uid&quot;:&quot;film:43015&quot;}'>
  <img src="https://s.ltrbxd.com/static/img/empty-poster-125.png" />
  <p class="list-number">1</p>
</li>
<li class="posteritem numbered-list-item" data-item-name="12 Angry Men (1957)"
    data-item-slug="12-angry-men" data-item-link="/film/12-angry-men/"
    data-postered-identifier='{&quot;uid&quot;:&quot;film:51700&quot;}'>
  <img src="https://s.ltrbxd.com/static/img/empty-poster-125.png" />
  <p class="list-number">2</p>
</li>
</ul>
"""

TASTE_FIXTURE = """
<script id="__NEXT_DATA__" type="application/json">
{"props":{"pageProps":{"items":[
  {"name":"The Hunger Games","poster":"/apa5G43Hha7kH7wJG0gkkHT7FA9.jpg",
   "slug":"the-hunger-games-2012-ByPdbedQn7z",
   "genre":["Science Fiction","Adventure"],"contentRating":"PG-13",
   "directors":[{"name":"Gary Ross"}],
   "cast":[{"name":"Jennifer Lawrence"},{"name":"Josh Hutcherson"}],
   "external":{"imdb":{"ratingAverage":7.2}},
   "description":"A dystopian society."}
]}}}
</script>
"""

FILM_ADULT_FIXTURE = """
<div id="dle-content">
<a class="poster grid-item d-flex fd-column has-overlay" href="https://film-adult.video/en/6155-machine-gunner.html">
  <div class="poster__img"><img src="/uploads/posts/2024-09/thumbs/machine-gunner.webp" alt="Machine Gunner"></div>
  <div class="poster__desc">
    <h3 class="poster__title ws-nowrap">Machine Gunner</h3>
    <div class="poster__meta"><span class="main_title_new">2023 &bull; HD 1080p</span></div>
    <div class="poster__rating-likes pi-center">7.5</div>
  </div>
</a>
</div>
"""

LORD_FIXTURE = """
<div class="top-slider__slide">
  <div class="top-slider__photo">
    <img data-lazy-src="https://thelordofporn.com/wp-content/uploads/2024/01/Muse.jpeg" alt="Muse">
  </div>
  <div class="top-slider__data">
    <h3 class="top-slider__title"><span class="top-slider__number">#1</span>Muse</h3>
    <div class="top-slider__text">
      <h4><strong>RELEASE:</strong> January 1, 2020</h4>
      <h4><strong>PRODUCER: </strong><a href="#">Production Co</a></h4>
      <h4><strong>CAST:</strong> <a href="#">Gabbie Carter</a>, <a href="#">Adriana Chechik</a></h4>
    </div>
  </div>
</div>
"""


FILM_ADULT_DETAIL_FIXTURE = """
<header>
  <div class="pmovie__poster"><img src="/uploads/posts/2024-09/thumbs/machine-gunner.webp" alt=""></div>
</header>
<ul class="page__subcol-info pmovie__header-list">
  <li><span>Directed by:</span> <a href="#">Ricky Greenwood</a></li>
  <li><span>Genre:</span><a href="#">HD 1080p</a>&sbquo;&ensp;<a href="#">Russian Porn</a></li>
  <li><span>Casting:</span> <a href="#">Kayley Gunner</a>, <a href="#">Kira Noir</a>, <a href="#">Luna Star</a></li>
  <li><span>Duration:</span>03:19:40</li>
</ul>
<div class="page__text full-text clearfix">Black ops soldiers must be willing to get dirty.</div>
<script type="application/ld+json">
{"@graph":[{"@type":"Movie","name":"Machine Gunner","description":"Black ops soldiers."}]}
</script>
"""


class LetterboxdParserTests(unittest.TestCase):
    def test_parses_titles_and_deterministic_poster(self):
        rows = cf._parse_letterboxd_list(LETTERBOXD_FIXTURE)
        self.assertEqual([row["title"] for row in rows], ["Harakiri", "12 Angry Men"])
        self.assertEqual(rows[0]["year"], 1962)
        self.assertEqual(rows[0]["rank"], 1)
        self.assertIn("43015-harakiri", rows[0]["poster_url"])
        self.assertEqual(rows[0]["page_url"], "https://letterboxd.com/film/harakiri/")

    def test_empty_markup_returns_nothing(self):
        self.assertEqual(cf._parse_letterboxd_list("<html>nope</html>"), [])


class TasteParserTests(unittest.TestCase):
    def test_parses_next_data(self):
        rows = cf._parse_taste(TASTE_FIXTURE)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["title"], "The Hunger Games")
        self.assertEqual(row["year"], 2012)
        self.assertEqual(row["director"], "Gary Ross")
        self.assertEqual(row["age_rating"], "PG-13")
        self.assertAlmostEqual(row["rating"], 7.2)
        self.assertTrue(row["poster_url"].startswith("https://image.tmdb.org/t/p/w500/"))

    def test_missing_next_data_is_empty(self):
        self.assertEqual(cf._parse_taste("<html></html>"), [])


class FilmAdultParserTests(unittest.TestCase):
    def test_parses_poster_grid(self):
        rows = cf._parse_film_adult(FILM_ADULT_FIXTURE)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["title"], "Machine Gunner")
        self.assertEqual(row["year"], 2023)
        self.assertEqual(row["provider_id"], "6155")
        self.assertAlmostEqual(row["rating"], 7.5)
        self.assertTrue(row["poster_url"].endswith("machine-gunner.webp"))

    def test_parses_detail_metadata(self):
        patch = cf._parse_film_adult_detail(FILM_ADULT_DETAIL_FIXTURE)
        self.assertEqual(patch["director"], "Ricky Greenwood")
        self.assertEqual(patch["cast"][:2], ["Kayley Gunner", "Kira Noir"])
        self.assertIn("HD 1080p", patch["genres"])
        self.assertEqual(patch["duration_sec"], (3 * 60 + 19) * 60 + 40)
        self.assertTrue(patch["overview"].startswith("Black ops"))


class LordOfPornParserTests(unittest.TestCase):
    def test_parses_slide_cast(self):
        rows = cf._parse_lordofporn(LORD_FIXTURE)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["title"], "Muse")
        self.assertEqual(row["year"], 2020)
        self.assertEqual(row["rank"], 1)
        self.assertEqual(row["cast"][:2], ["Gabbie Carter", "Adriana Chechik"])
        self.assertEqual(row["metadata"]["producer"], "Production Co")


class NormaliseAndPersistTests(unittest.TestCase):
    def setUp(self):
        db.init_db()
        with db.get_connection() as conn:
            conn.execute("DELETE FROM curated_films")
            conn.execute("DELETE FROM curated_feed_state")
            conn.commit()

    def test_normalise_dedupes_and_assigns_keys(self):
        sub = cf.sub_definition("general_scifi")
        rows = cf._normalise_rows(sub, [
            {"title": "Alpha", "year": 2020, "source": "taste"},
            {"title": "Alpha", "year": 2020, "source": "taste"},
            {"title": "Beta", "year": 2021, "source": "taste", "rank": 2},
        ])
        self.assertEqual([row["title"] for row in rows], ["Alpha", "Beta"])
        self.assertTrue(all(row["film_key"] for row in rows))
        self.assertEqual(rows[0]["category"], "general_movie")

    def test_replace_persists_rows_and_state(self):
        sub = cf.sub_definition("sexiest_porn_db")
        rows = cf._normalise_rows(sub, [
            {"title": "Machine Gunner", "year": 2023, "source": "film_adult"},
        ])
        count = db.replace_curated_films(
            sub["id"], rows, {"film_adult": {"id": "film_adult", "status": "ok", "count": 1}}
        )
        self.assertEqual(count, 1)
        self.assertEqual(db.count_curated_films(sub["id"]), 1)
        state = db.get_curated_feed_state(sub["id"])
        self.assertEqual(state["item_count"], 1)
        stored = db.query_curated_films(sub["id"])
        self.assertEqual(stored[0]["title"], "Machine Gunner")
        self.assertEqual(stored[0]["category"], "english_adult")


class FeedPayloadTests(unittest.TestCase):
    def setUp(self):
        db.init_db()
        with db.get_connection() as conn:
            conn.execute("DELETE FROM curated_films")
            conn.execute("DELETE FROM curated_feed_state")
            conn.commit()

    def test_feeds_payload_lists_both_mains(self):
        payload = cf.feeds_payload()
        ids = [row["id"] for row in payload["mains"]]
        self.assertEqual(ids, ["general_movies", "sexiest_all_time"])
        general = payload["mains"][0]
        self.assertEqual(
            [row["id"] for row in general["subs"]],
            ["general_top_500", "general_superhero", "general_scifi"],
        )
        adult = payload["mains"][1]
        self.assertEqual(
            [row["id"] for row in adult["subs"]],
            ["sexiest_soft", "sexiest_hard", "sexiest_porn_db"],
        )

    def test_feed_payload_builds_and_caches(self):
        calls = {"n": 0}

        def fake_fetch(url, timeout=25):
            calls["n"] += 1
            return TASTE_FIXTURE, ""

        with patch.object(cf, "_fetch", fake_fetch):
            first = cf.feed_payload("general_scifi", force=True)
            second = cf.feed_payload("general_scifi")
        self.assertEqual(len(first["items"]), 1)
        self.assertTrue(second["cache_state"]["hit"])
        self.assertEqual(calls["n"], 1)
        item = first["items"][0]
        self.assertEqual(item["category"], "general_movie")
        self.assertEqual(item["feed"], "general_scifi")

    def test_adult_item_carries_english_adult_category(self):
        with patch.object(cf, "_fetch", lambda url, timeout=25: (FILM_ADULT_FIXTURE, "")):
            payload = cf.feed_payload("sexiest_porn_db", force=True)
        self.assertEqual(payload["items"][0]["category"], "english_adult")

    def test_unknown_sub_category_raises_404(self):
        with self.assertRaises(cf.CuratedFeedError) as ctx:
            cf.feed_payload("nope", force=True)
        self.assertEqual(ctx.exception.status, 404)

    def test_empty_sources_record_error(self):
        with patch.object(cf, "_fetch", lambda url, timeout=25: ("", "http_403")):
            with self.assertRaises(cf.CuratedFeedError) as ctx:
                cf.feed_payload("general_superhero", force=True)
        self.assertEqual(ctx.exception.status, 502)


class AdultSourceResolutionTests(unittest.TestCase):
    def setUp(self):
        db.init_db()
        with db.get_connection() as conn:
            conn.execute("DELETE FROM curated_films")
            conn.execute("DELETE FROM curated_feed_state")
            conn.commit()

    def test_adult_sources_without_api_key(self):
        with patch.object(cf, "_fetch", lambda url, timeout=25: (FILM_ADULT_FIXTURE, "")):
            payload = cf.feed_payload("sexiest_porn_db", force=True)
            item = payload["items"][0]
            data = cf.resolve_item_sources("sexiest_porn_db", item["id"], "")
        self.assertEqual(data["category"], "english_adult")
        self.assertFalse(data["availability"]["ok"])
        self.assertIn("TorBox API Key", data["availability"]["error"])

    def test_film_adult_item_enriched_from_detail_page_once(self):
        def fake_fetch(url, timeout=25):
            if "top100" in url or "movies/" in url:
                return FILM_ADULT_FIXTURE, ""
            return FILM_ADULT_DETAIL_FIXTURE, ""

        with patch.object(cf, "_fetch", fake_fetch):
            payload = cf.feed_payload("sexiest_porn_db", force=True)
            item = payload["items"][0]
            data = cf.resolve_item_sources("sexiest_porn_db", item["id"], "")
        self.assertEqual(data["director"], "Ricky Greenwood")
        self.assertEqual(data["cast"][:2], ["Kayley Gunner", "Kira Noir"])
        self.assertEqual(data["duration_sec"], 11980)
        # The patch must be persisted so the next open does not re-fetch.
        stored = db.get_curated_film("sexiest_porn_db", item["id"])
        self.assertEqual(stored["director"], "Ricky Greenwood")


def _film_adult_catalogue_page(page, total_pages):
    """Synthetic film-adult catalogue page with ``FILMADULT_PAGE_ITEMS`` rows."""
    items = []
    for i in range(cf.FILMADULT_PAGE_ITEMS):
        n = (page - 1) * cf.FILMADULT_PAGE_ITEMS + i + 1
        items.append(
            f'<a class="poster grid-item d-flex fd-column" '
            f'href="https://film-adult.video/en/{1000 + n}-movie-{n}.html">'
            f'<img src="/uploads/posts/2024/thumbs/movie-{n}.webp" alt="Movie {n}">'
            f'<h3 class="poster__title ws-nowrap">Movie {n}</h3>'
            f'<div class="poster__meta"><span class="main_title_new">2023 &bull; HD 1080p</span></div>'
            f"</a>"
        )
    nav = "".join(
        f'<a href="https://film-adult.video/en/movies/page/{p}/">{p}</a>'
        for p in range(1, total_pages + 1)
    )
    return (
        f'<div id="dle-content">{"".join(items)}</div>'
        f'<div class="pagination">{nav}</div>'
    )


class PagedCrawlTests(unittest.TestCase):
    TOTAL_PAGES = 20

    def setUp(self):
        db.init_db()
        with db.get_connection() as conn:
            conn.execute("DELETE FROM curated_films")
            conn.execute("DELETE FROM curated_feed_state")
            conn.commit()
        self.calls = []

    def _fake_fetch(self, total_pages=None):
        import re as _re
        total = total_pages or self.TOTAL_PAGES

        def fake(url, timeout=25):
            match = _re.search(r"/page/(\d+)/", url)
            page = int(match.group(1)) if match else 1
            self.calls.append(page)
            return _film_adult_catalogue_page(page, total), ""

        return fake

    def test_first_open_builds_only_first_batch(self):
        with patch.object(cf, "_fetch", self._fake_fetch()):
            payload = cf.feed_payload("sexiest_porn_db")
        self.assertEqual(len(payload["items"]), cf.CRAWL_BATCH_PAGES * cf.FILMADULT_PAGE_ITEMS)
        self.assertTrue(payload["has_more"])
        self.assertEqual(payload["crawl"]["page"], cf.CRAWL_BATCH_PAGES)
        self.assertEqual(payload["crawl"]["total_pages"], self.TOTAL_PAGES)
        self.assertFalse(payload["crawl"]["complete"])
        self.assertEqual(self.calls, list(range(1, cf.CRAWL_BATCH_PAGES + 1)))

    def test_cached_open_does_not_refetch(self):
        with patch.object(cf, "_fetch", self._fake_fetch()):
            cf.feed_payload("sexiest_porn_db")
            self.calls.clear()
            payload = cf.feed_payload("sexiest_porn_db")
        self.assertTrue(payload["cache_state"]["hit"])
        self.assertEqual(self.calls, [])

    def test_more_appends_next_batch_without_refetching_earlier_pages(self):
        with patch.object(cf, "_fetch", self._fake_fetch()):
            first = cf.feed_payload("sexiest_porn_db")
            self.calls.clear()
            second = cf.feed_payload("sexiest_porn_db", more=True)
        first_n = cf.CRAWL_BATCH_PAGES * cf.FILMADULT_PAGE_ITEMS
        self.assertEqual(len(second["items"]), 2 * first_n)
        self.assertEqual(
            self.calls,
            list(range(cf.CRAWL_BATCH_PAGES + 1, 2 * cf.CRAWL_BATCH_PAGES + 1)),
        )
        # No duplicate titles across batches, ranks stay strictly increasing.
        titles = [item["title"] for item in second["items"]]
        self.assertEqual(len(titles), len(set(titles)))
        self.assertEqual(titles[0], "Movie 1")
        self.assertEqual(titles[-1], f"Movie {2 * first_n}")

    def test_crawl_runs_to_completion_then_stops(self):
        with patch.object(cf, "_fetch", self._fake_fetch()):
            cf.feed_payload("sexiest_porn_db")
            payload = None
            guard = 0
            while True:
                payload = cf.feed_payload("sexiest_porn_db", more=True)
                guard += 1
                if not payload["has_more"] or guard > 50:
                    break
        expected = self.TOTAL_PAGES * cf.FILMADULT_PAGE_ITEMS
        self.assertFalse(payload["has_more"])
        self.assertTrue(payload["crawl"]["complete"])
        self.assertEqual(len(payload["items"]), expected)
        # Extra "more" once complete must not touch the network.
        self.calls.clear()
        with patch.object(cf, "_fetch", self._fake_fetch()):
            cf.feed_payload("sexiest_porn_db", more=True)
        self.assertEqual(self.calls, [])

    def test_force_refresh_keeps_accumulated_catalogue(self):
        fake = self._fake_fetch()
        with patch.object(cf, "_fetch", fake):
            cf.feed_payload("sexiest_porn_db")
            cf.feed_payload("sexiest_porn_db", more=True)
            before = db.count_curated_films("sexiest_porn_db")
            self.calls.clear()
            payload = cf.feed_payload("sexiest_porn_db", force=True)
        # Force only re-fetches the first batch (metadata refresh) but the
        # already-crawled films stay in the store.
        self.assertEqual(self.calls, list(range(1, cf.CRAWL_BATCH_PAGES + 1)))
        self.assertEqual(len(payload["items"]), before)
        self.assertEqual(db.count_curated_films("sexiest_porn_db"), before)


class CrawlRateLimitTests(unittest.TestCase):
    """Crawl triggers (``?force=1`` / ``?more=1``) hit the network, so they
    share a per-client rate budget. Cached opens stay unlimited."""

    def setUp(self):
        import routes_curated
        from flask import Flask

        self.routes = routes_curated
        self.routes._reset_rate_limit()
        app = Flask(__name__)
        app.register_blueprint(routes_curated.bp)
        self.client = app.test_client()

    def test_force_requests_are_rate_limited(self):
        with patch.object(self.routes.curated_films, "feed_payload", return_value={"ok": True}) as feed:
            allowed = 0
            for _ in range(self.routes.CRAWL_RATE_LIMIT + 3):
                response = self.client.get("/api/curated/feeds/sexiest_porn_db?force=1")
                if response.status_code == 200:
                    allowed += 1
                else:
                    self.assertEqual(response.status_code, 429)
            self.assertEqual(allowed, self.routes.CRAWL_RATE_LIMIT)
            self.assertEqual(feed.call_count, self.routes.CRAWL_RATE_LIMIT)

    def test_more_and_force_share_the_crawl_budget(self):
        with patch.object(self.routes.curated_films, "feed_payload", return_value={"ok": True}):
            for _ in range(self.routes.CRAWL_RATE_LIMIT):
                response = self.client.get("/api/curated/feeds/sexiest_porn_db?more=1")
                self.assertEqual(response.status_code, 200)
            self.assertEqual(
                self.client.get("/api/curated/feeds/sexiest_porn_db?force=1").status_code,
                429,
            )

    def test_cached_opens_are_unlimited(self):
        self.routes._reset_rate_limit()
        with patch.object(self.routes.curated_films, "feed_payload", return_value={"ok": True}):
            for _ in range(self.routes.CRAWL_RATE_LIMIT + 5):
                self.assertEqual(
                    self.client.get("/api/curated/feeds/sexiest_porn_db").status_code,
                    200,
                )

    def test_rate_buckets_are_pruned(self):
        # Fill the map with many distinct one-off clients past the prune
        # threshold, then one more call must collapse expired buckets.
        self.routes._reset_rate_limit()
        for i in range(self.routes._RATE_PRUNE_THRESHOLD + 4):
            self.routes._rate_allowed("crawl", self.routes.CRAWL_RATE_LIMIT, f"client-{i}")
        self.assertGreater(len(self.routes._rate), self.routes._RATE_PRUNE_THRESHOLD)
        # A fresh call triggers pruning because every bucket is expired (no
        # recent stamps within the window once time advances).
        import time as _time_module
        future = _time_module.time() + self.routes.RATE_WINDOW + 1
        with patch.object(self.routes.time, "time", lambda: future):
            self.routes._rate_allowed("crawl", self.routes.CRAWL_RATE_LIMIT, "prune-trigger")
        self.assertLessEqual(len(self.routes._rate), 1)


if __name__ == "__main__":
    unittest.main()
