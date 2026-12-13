import unittest
from unittest.mock import patch
from urllib.parse import urlparse

import indo_sites


def _soup(markup):
    from bs4 import BeautifulSoup

    return BeautifulSoup(markup, "html.parser")


VIDEO_CARD_HTML = """
<article class="video-card group">
  <div class="video-card__thumbnail">
    <a class="video-card__link" aria-label="Brondong Selingkuh Dengan Tante" href="/video/brondong-selingkuh-dengan-tante">
      <img class="video-card__image" src="https://cdn.example.com/t.webp" alt="alt">
    </a>
  </div>
  <div class="video-card__stats">
    <div class="video-card__stat-item" data-icon="eye"><span class="text-xs">18.7k</span></div>
    <div class="video-card__stat-item" data-icon="clock"><span class="text-xs">10m 47s</span></div>
  </div>
</article>
"""

WP_LOOP_HTML = """
<article class="loop-video thumb-block post-1 tag-selingkuh tag-tante" data-main-thumb="https://cdn.example.com/main.jpg">
  <a href="https://drbokep18.org/video1/judul-satu/" title="Judul Satu Lengkap">
    <div class="post-thumbnail"><img src="https://cdn.example.com/one.jpg"></div>
    <span class="duration">01:10</span>
    <header class="entry-header"><span>Judul Satu Lengkap</span></header>
  </a>
</article>
"""

WP_THUMB_HTML = """
<article class="thumb-block post-29064">
  <a href="https://bokepking.cam/hijabers-selingkuh/" title="Hijabers Selingkuh">
    <div class="post-thumbnail">
      <img data-src="https://vdn.bokepking.cam/a.webp" src="https://bokepking.cam/px.gif">
      <div class="duration">01:20</div>
    </div>
    <header class="entry-header"><span class="title">Hijabers Selingkuh</span></header>
  </a>
</article>
"""

KB_CARD_HTML = """
<a aria-label="Video" class="group" href="/view/hijabers-selingkuh/" title="Video">
  <div class="videos-card-wrapper">
    <img class="lazy" data-src="https://assets.kingbokep.video/thumbs/a.webp">
    <div class="video-card-badge video-card-badge-duration"><div>01:20</div></div>
  </div>
  <span class="video-card-title">Hijabers <mark>Selingkuh</mark></span>
</a>
"""

PORNONE_HTML = """<a class="popbop videocard" href="https://pornone.com/public/indonesia/279830569/">
  <div class="thumbcont">
    <span class="hdcont"><span class="durlabel">03:01</span></span>
    <img class="imgvideo thumbimg" src="https://th-eu4.pornone.com/t/69/279830569/d34.jpg" alt="Indonesia">
  </div>
  <div class="videoinfo"><div class="videotitle">Indonesia</div>
    <div class="author"><span>by <span class="font-semibold">Momss69</span></span></div>
  </div>
</a>
"""


PASARBOKEP_HTML = """
<a class="group block" href="/watch/2284/bokep-indo-judul-uji">
  <div class="relative rounded-lg overflow-hidden aspect-video">
    <picture><img src="/images/videos/2/2284.webp" alt="Bokep Indo Jatah Malam Tante"/></picture>
    <div class="absolute bottom-2 left-2">16:11</div>
  </div>
  <h3 class="mt-2 text-sm line-clamp-2">Bokep Indo Jatah Malam Tante</h3>
  <div class="flex items-center gap-2 text-[11px]">
    <span class="flex items-center gap-0.5" title="Total Views">2K</span>
    <span class="flex items-center gap-0.5" title="Total Likes">141</span>
  </div>
</a>
"""

NEXT_WATCH_HTML = """
<a class="group" href="/watch/10649/judul-pinay-lengkap">
  <div class="relative aspect-video rounded-lg overflow-hidden">
    <img alt="Judul Pinay Lengkap" loading="lazy" src="/images/videos/3/10649.webp"/>
    <div class="absolute bottom-2 right-2">3:45</div>
  </div>
  <h3 class="mt-2 text-sm line-clamp-2">Judul Pinay Leng...</h3>
  <div class="flex items-center gap-2 text-[11px]">
    <span title="Total Views">15K</span>
  </div>
</a>
"""

SEBOKEP_VIDEO_CARD = """
<article class="thumb-block full-width post-30377 post type-post status-publish">
  <a href="https://www.sebokep.com/judul-sebokep-30377/" title="Judul Sebokep Trailer">
    <div class="post-thumbnail video-with-trailer">
      <video class="wpst-trailer" loop="" muted="" poster="//vid-media-1.drstream.cc/files/349-poster.jpg">
        <source src="//www.sebokep.com/wp-content/uploads/2026/11/349-preview.mp4" type="video/mp4"/>
      </video>
      <span class="duration">08:31</span>
    </div>
    <header class="entry-header"><span class="title">Judul Sebokep Trailer</span></header>
  </a>
</article>
"""

SEBOKEP_IMG_CARD = """
<article class="thumb-block full-width post-29456 post type-post status-publish">
  <a href="https://www.sebokep.com/judul-sebokep-29456/" title="Judul Sebokep Gambar">
    <div class="post-thumbnail">
      <img data-src="https://www.sebokep.com/wp-content/uploads/2025/10/poster.jpg"
           alt="Judul Sebokep Gambar" src="https://www.sebokep.com/px.gif">
      <span class="duration">11:04</span>
    </div>
    <header class="entry-header"><span class="title">Judul Sebokep Gambar</span></header>
  </a>
</article>
"""


class RegistryTests(unittest.TestCase):
    def test_every_site_has_a_verified_parser(self):
        for site in indo_sites.SITES:
            with self.subTest(site=site["id"]):
                self.assertIn(site["parser"], indo_sites._PARSERS)
                self.assertTrue(site["domains"])
                self.assertEqual(len(site["search"]), 2)
                self.assertTrue(site["search"][0].startswith("https://"))

    def test_only_verified_sites_are_enabled(self):
        ids = {site["id"] for site in indo_sites.enabled_sites()}
        self.assertEqual(
            ids,
            {
                "websitebokep", "indoav", "drbokep18", "bokepmontok",
                "bokepking", "kingbokep", "pornone", "pasarbokep",
                "kayatan", "lootedpinay", "sebokep",
            },
        )

    def test_resolve_sites_reports_unknown(self):
        sites, warnings = indo_sites.resolve_sites("pornone,membara.xyz")
        self.assertEqual([site["id"] for site in sites], ["pornone"])
        self.assertEqual(warnings[0]["code"], "unknown_site")

    def test_page_url_pages_the_query(self):
        site = indo_sites.SITE_BY_ID["drbokep18"]
        self.assertEqual(
            indo_sites._page_url(site, "janda montok", 1),
            "https://drbokep18.org/?s=janda%20montok",
        )
        self.assertEqual(
            indo_sites._page_url(site, "janda montok", 3),
            "https://drbokep18.org/page/3/?s=janda%20montok",
        )

    def test_pornone_page_url_uses_query_param(self):
        site = indo_sites.SITE_BY_ID["pornone"]
        self.assertEqual(
            indo_sites._page_url(site, "indonesia", 2),
            "https://pornone.com/search?q=indonesia&page=2",
        )

    def test_pasarbokep_page_url_uses_videos_query(self):
        site = indo_sites.SITE_BY_ID["pasarbokep"]
        self.assertEqual(
            indo_sites._page_url(site, "indonesia", 1),
            "https://www.pasarbokep.co/videos?q=indonesia",
        )
        self.assertEqual(
            indo_sites._page_url(site, "indonesia", 2),
            "https://www.pasarbokep.co/videos?q=indonesia&page=2",
        )

    def test_next_watch_sites_page_their_search(self):
        for site_id, host in (("kayatan", "kayatan.vip"),
                              ("lootedpinay", "lootedpinay.ph")):
            with self.subTest(site=site_id):
                site = indo_sites.SITE_BY_ID[site_id]
                self.assertEqual(
                    indo_sites._page_url(site, "indonesia", 1),
                    f"https://{host}/search?q=indonesia",
                )
                self.assertEqual(
                    indo_sites._page_url(site, "indonesia", 2),
                    f"https://{host}/search?q=indonesia&page=2",
                )

    def test_sebokep_page_url_uses_theme_paging(self):
        site = indo_sites.SITE_BY_ID["sebokep"]
        self.assertEqual(
            indo_sites._page_url(site, "bokep indo", 1),
            "https://www.sebokep.com/?s=bokep%20indo",
        )
        self.assertEqual(
            indo_sites._page_url(site, "bokep indo", 3),
            "https://www.sebokep.com/page/3/?s=bokep%20indo",
        )


class ParserTests(unittest.TestCase):
    def _site(self, site_id):
        return indo_sites.SITE_BY_ID[site_id]

    def test_video_card_parser(self):
        rows = indo_sites._parse_video_card(_soup(VIDEO_CARD_HTML), self._site("websitebokep"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "Brondong Selingkuh Dengan Tante")
        self.assertEqual(rows[0]["href"], "/video/brondong-selingkuh-dengan-tante")
        self.assertEqual(rows[0]["duration"], "10m 47s")

    def test_wp_loop_parser_reads_tags_and_duration(self):
        rows = indo_sites._parse_wp_loop(_soup(WP_LOOP_HTML), self._site("drbokep18"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "Judul Satu Lengkap")
        self.assertEqual(rows[0]["duration"], "01:10")
        self.assertIn("selingkuh", rows[0]["tags"])

    def test_wp_thumb_parser_uses_lazy_src(self):
        rows = indo_sites._parse_wp_thumb(_soup(WP_THUMB_HTML), self._site("bokepking"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["thumb"], "https://vdn.bokepking.cam/a.webp")

    def test_kb_card_parser_joins_mark_text(self):
        rows = indo_sites._parse_kb_card(_soup(KB_CARD_HTML), self._site("kingbokep"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "Hijabers Selingkuh")
        self.assertEqual(rows[0]["duration"], "01:20")

    def test_pornone_parser(self):
        rows = indo_sites._parse_pornone(_soup(PORNONE_HTML), self._site("pornone"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "Indonesia")
        self.assertEqual(rows[0]["duration"], "03:01")

    def test_pasarbokep_parser_reads_grid_card(self):
        rows = indo_sites._parse_pasarbokep(
            _soup(PASARBOKEP_HTML), self._site("pasarbokep")
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["href"], "/watch/2284/bokep-indo-judul-uji")
        self.assertEqual(rows[0]["title"], "Bokep Indo Jatah Malam Tante")
        self.assertEqual(rows[0]["duration"], "16:11")
        self.assertEqual(rows[0]["views"], "2K")
        # Site-relative thumbnails are resolved against the site's own host.
        self.assertEqual(
            rows[0]["thumb"], "https://www.pasarbokep.co/images/videos/2/2284.webp"
        )

    def test_next_watch_parser_reads_grid_card(self):
        for site_id, host in (("kayatan", "www.kayatan.vip"),
                              ("lootedpinay", "www.lootedpinay.ph")):
            with self.subTest(site=site_id):
                rows = indo_sites._parse_next_watch(
                    _soup(NEXT_WATCH_HTML), self._site(site_id)
                )
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["href"], "/watch/10649/judul-pinay-lengkap")
                # The clipped <h3> is superseded by the full <img alt>.
                self.assertEqual(rows[0]["title"], "Judul Pinay Lengkap")
                self.assertEqual(rows[0]["duration"], "3:45")
                self.assertEqual(rows[0]["views"], "15K")
                self.assertEqual(
                    rows[0]["thumb"], f"https://{host}/images/videos/3/10649.webp"
                )

    def test_sebokep_parser_reads_video_poster_and_lazy_img(self):
        site = self._site("sebokep")
        rows = indo_sites._parse_sebokep(
            _soup(SEBOKEP_VIDEO_CARD + SEBOKEP_IMG_CARD), site
        )
        self.assertEqual(len(rows), 2)
        trailer, image = rows
        # Trailer cards keep the poster on the <video> element.
        self.assertEqual(trailer["title"], "Judul Sebokep Trailer")
        self.assertEqual(trailer["thumb"], "//vid-media-1.drstream.cc/files/349-poster.jpg")
        self.assertEqual(trailer["duration"], "08:31")
        # Image cards read the lazy data-src exactly like wp_thumb.
        self.assertEqual(image["title"], "Judul Sebokep Gambar")
        self.assertEqual(
            image["thumb"],
            "https://www.sebokep.com/wp-content/uploads/2025/10/poster.jpg",
        )
        self.assertEqual(image["duration"], "11:04")
        # The protocol-relative poster is normalised to https by the item step.
        item = indo_sites._item(site, trailer)
        self.assertEqual(
            item["poster_url"], "https://vid-media-1.drstream.cc/files/349-poster.jpg"
        )


class ItemTests(unittest.TestCase):
    def test_item_is_https_and_owned_by_site(self):
        site = indo_sites.SITE_BY_ID["websitebokep"]
        item = indo_sites._item(site, {
            "href": "/video/judul-uji",
            "title": "Judul Uji",
            "thumb": "https://cdn.example.com/t.webp",
            "duration": "6m 53s",
            "views": "18.7k",
        })
        self.assertIsNotNone(item)
        self.assertEqual(item["page_url"], "https://www.websitebokep.com/video/judul-uji")
        self.assertEqual(item["content"], "indo")
        self.assertEqual(item["duration_sec"], 413)
        self.assertEqual(item["views"], 18700)
        self.assertEqual(item["provider"], "websitebokep")
        # Site pages are never a TorBox source (Fase 12.9 D7).
        self.assertEqual(item["source_kind"], "indo_site")
        self.assertEqual(item["webdl"], "unsupported")
        self.assertFalse(item["webdl_supported"])

    def test_foreign_host_href_is_rejected(self):
        site = indo_sites.SITE_BY_ID["websitebokep"]
        item = indo_sites._item(site, {
            "href": "https://evil.example.com/video/x",
            "title": "Judul",
        })
        self.assertIsNone(item)

    def test_parse_count_units(self):
        self.assertEqual(indo_sites._parse_count("241"), 241)
        self.assertEqual(indo_sites._parse_count("12.2K"), 12200)
        self.assertEqual(indo_sites._parse_count("1,5 jt"), 1500)
        self.assertEqual(indo_sites._parse_count(""), 0)


class SearchTests(unittest.TestCase):
    def setUp(self):
        indo_sites.reset_state_for_tests()

    def _fake_fetch(self, markup):
        def _fetch(url, site):
            return {"ok": True, "text": markup}
        return _fetch

    def test_search_merges_two_sites_round_robin(self):
        pages = {
            "https://www.websitebokep.com/cari?kata-kunci=uji": VIDEO_CARD_HTML,
            "https://www.indoav.com/cari?kata-kunci=uji": VIDEO_CARD_HTML,
        }

        def fake_fetch(url, site):
            return {"ok": True, "text": pages.get(url, VIDEO_CARD_HTML)}

        with patch.object(indo_sites.base, "_fetch", side_effect=fake_fetch):
            payload = indo_sites.search("uji", "websitebokep,indoav", 1)

        self.assertTrue(payload["ok"])
        self.assertEqual(len(payload["items"]), 2)
        providers = {item["provider"] for item in payload["items"]}
        self.assertEqual(providers, {"websitebokep", "indoav"})
        self.assertEqual(len(payload["sites"]), 2)

    def test_failed_site_reports_status_without_failing_request(self):
        def fake_fetch(url, site):
            if "drbokep18" in url:
                return {"ok": False, "code": "timeout"}
            return {"ok": True, "text": VIDEO_CARD_HTML}

        with patch.object(indo_sites.base, "_fetch", side_effect=fake_fetch):
            payload = indo_sites.search("uji", "websitebokep,drbokep18", 1)

        self.assertTrue(payload["ok"])
        self.assertEqual(len(payload["items"]), 1)
        report = {row["id"]: row for row in payload["sites"]}
        self.assertEqual(report["drbokep18"]["status"], "error")
        self.assertTrue(payload["warnings"])

    def test_short_query_is_rejected(self):
        with self.assertRaises(indo_sites.SiteError):
            indo_sites.search("a", "", 1)

    def test_result_is_cached(self):
        with patch.object(indo_sites.base, "_fetch", side_effect=self._fake_fetch(VIDEO_CARD_HTML)) as mocked:
            indo_sites.search("uji", "websitebokep", 1)
            indo_sites.search("uji", "websitebokep", 1)
        self.assertEqual(mocked.call_count, 1)


class OwnershipTests(unittest.TestCase):
    def test_page_belongs_to_site(self):
        self.assertTrue(
            indo_sites.page_belongs_to_site(
                "pornone", "https://pornone.com/public/indonesia/279830569/"
            )
        )
        self.assertTrue(
            indo_sites.page_belongs_to_site(
                "websitebokep", "https://www.websitebokep.com/video/judul"
            )
        )

    def test_page_foreign_host_is_rejected(self):
        self.assertFalse(
            indo_sites.page_belongs_to_site("pornone", "https://evil.example.com/x")
        )
        self.assertFalse(
            indo_sites.page_belongs_to_site("pornone", "http://pornone.com/x")
        )
        self.assertFalse(
            indo_sites.page_belongs_to_site("pornone", "https://127.0.0.1/x")
        )

    def test_site_for_host(self):
        self.assertEqual(indo_sites.site_for_host("www.indoav.com"), "indoav")
        self.assertEqual(indo_sites.site_for_host("unknown.example"), "")


class DetailTests(unittest.TestCase):
    def setUp(self):
        indo_sites.reset_state_for_tests()

    def test_detail_reads_page_metadata(self):
        markup = (
            '<html><head><meta property="og:title" content="Judul Halaman">'
            '<meta property="og:image" content="https://cdn.example.com/p.jpg">'
            '<meta property="og:description" content="Deskripsi">'
            '<meta property="og:video:duration" content="PT3M1S">'
            "</head></html>"
        )
        with unittest.mock.patch.object(
            indo_sites.base, "_fetch", return_value={"ok": True, "text": markup}
        ):
            payload = indo_sites.detail(
                "websitebokep", "https://www.websitebokep.com/video/judul"
            )
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["title"], "Judul Halaman")
        self.assertEqual(payload["poster_url"], "https://cdn.example.com/p.jpg")
        self.assertEqual(payload["duration_sec"], 181)
        # Site pages are not TorBox-hosted downloads (Fase 12.9 D7).
        self.assertEqual(payload["webdl"], "unsupported")

    def test_detail_rejects_foreign_url(self):
        with self.assertRaises(indo_sites.SiteError):
            indo_sites.detail("websitebokep", "https://evil.example.com/x")

    def test_detail_reports_fetch_failure(self):
        with unittest.mock.patch.object(
            indo_sites.base, "_fetch", return_value={"ok": False, "code": "timeout"}
        ):
            with self.assertRaises(indo_sites.SiteError):
                indo_sites.detail("drbokep18", "https://drbokep18.org/video1/x/")


class CategoryTests(unittest.TestCase):
    """Each site publishes its own browse categories for the catalog dropdown."""

    def setUp(self):
        indo_sites.reset_state_for_tests()

    def test_public_payload_exposes_categories_without_urls(self):
        for site in indo_sites.SITES:
            with self.subTest(site=site["id"]):
                public = indo_sites.site_public(site)
                for cat in public["categories"]:
                    self.assertEqual(set(cat), {"id", "label"})

    def test_user_supplied_categories_are_registered(self):
        expected = {
            "websitebokep": ["terbaru", "banyak-dilihat", "durasi-panjang"],
            "indoav": ["terbaru", "banyak-dilihat", "durasi-panjang"],
            "bokepking": ["latest", "popular", "longest"],
            "kingbokep": ["indonesia", "scandal", "jilbab"],
            "pornone": ["terbaru", "trending", "durasi-panjang",
                        "czech", "beauty", "erotic", "full-movie"],
            "pasarbokep": ["indo", "trending", "hijab", "jilbab", "cindo"],
            "sebokep": ["indo", "perawan", "jilbab", "sma", "trending"],
        }
        for site_id, ids in expected.items():
            with self.subTest(site=site_id):
                site = indo_sites.SITE_BY_ID[site_id]
                self.assertEqual([c["id"] for c in site["categories"]], ids)

    def test_site_without_categories_falls_back_to_its_landing_page(self):
        site = dict(indo_sites.SITE_BY_ID["drbokep18"])
        site.pop("categories", None)
        cats = indo_sites.categories_for(site)
        self.assertEqual(len(cats), 1)
        self.assertEqual(cats[0]["url"], "https://drbokep18.org/")

    def test_category_url_uses_the_second_page_template(self):
        self.assertEqual(
            indo_sites.category_url(indo_sites.SITE_BY_ID["sebokep"], "jilbab", 1),
            "https://www.sebokep.com/tag/bokep-jilbab/",
        )
        self.assertEqual(
            indo_sites.category_url(indo_sites.SITE_BY_ID["sebokep"], "jilbab", 3),
            "https://www.sebokep.com/tag/bokep-jilbab/page/3/",
        )
        self.assertEqual(
            indo_sites.category_url(indo_sites.SITE_BY_ID["pasarbokep"], "cindo", 2),
            "https://www.pasarbokep.co/category/bokep-chinese-hd?page=2",
        )
        self.assertEqual(
            indo_sites.category_url(indo_sites.SITE_BY_ID["pornone"], "beauty", 2),
            "https://pornone.com/beautiful/rating/2/",
        )

    def test_category_url_rejects_unknown_ids(self):
        site = indo_sites.SITE_BY_ID["sebokep"]
        self.assertIsNone(indo_sites.category_url(site, "tidak-ada", 1))
        self.assertIsNone(indo_sites.category_url(site, "", 1))

    def test_browse_category_parses_the_listing(self):
        site = indo_sites.SITE_BY_ID["pasarbokep"]
        cards = PASARBOKEP_HTML

        def fake_fetch(url, site_arg):
            self.assertEqual(url, "https://www.pasarbokep.co/category/bokep-indo")
            return {"ok": True, "text": cards}

        with patch.object(indo_sites.base, "_fetch", side_effect=fake_fetch):
            payload = indo_sites.browse_category("pasarbokep", "indo", 1)

        self.assertTrue(payload["ok"])
        self.assertEqual(payload["category"], "indo")
        self.assertEqual(payload["site"]["id"], "pasarbokep")
        self.assertEqual(len(payload["items"]), 1)
        self.assertEqual(payload["items"][0]["provider"], "pasarbokep")
        self.assertEqual(payload["sites"][0]["status"], "ok")

    def test_browse_category_reports_site_failure(self):
        with patch.object(
            indo_sites.base, "_fetch", return_value={"ok": False, "code": "timeout"}
        ):
            payload = indo_sites.browse_category("sebokep", "indo", 1)
        self.assertEqual(payload["items"], [])
        self.assertEqual(payload["sites"][0]["status"], "error")
        self.assertTrue(payload["warnings"])

    def test_browse_category_rejects_unknown_site(self):
        with self.assertRaises(indo_sites.SiteError):
            indo_sites.browse_category("bukan-situs", "indo", 1)

    def test_browse_category_rejects_unknown_category(self):
        with self.assertRaises(indo_sites.SiteError):
            indo_sites.browse_category("sebokep", "tidak-ada", 1)


class CategoryRouteTests(unittest.TestCase):
    def setUp(self):
        import app as app_module

        self.client = app_module.app.test_client()
        indo_sites.reset_state_for_tests()

    def test_route_requires_a_registered_category(self):
        response = self.client.get(
            "/api/adult/indo-site/category?site=sebokep&category=../etc"
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.get_json()["ok"])

    def test_route_returns_the_listing(self):
        markup = '<html><body></body></html>'
        with patch.object(
            indo_sites.base, "_fetch", return_value={"ok": True, "text": markup}
        ):
            response = self.client.get(
                "/api/adult/indo-site/category?site=sebokep&category=indo"
            )
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["site"]["label"], "Sebokep")


class DetailRouteTests(unittest.TestCase):
    def setUp(self):
        import app as app_module
        import routes_adult

        self.client = app_module.app.test_client()
        indo_sites.reset_state_for_tests()
        routes_adult._reset_manual_rate_limit()

    def test_route_requires_registered_site(self):
        response = self.client.get(
            "/api/adult/indo-site/detail?site=pornone&url=https://evil.example.com/x"
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.get_json()["ok"])

    def test_route_returns_payload(self):
        import unittest.mock as mock

        markup = '<html><head><meta property="og:title" content="X"></head></html>'
        with mock.patch.object(
            indo_sites.base, "_fetch", return_value={"ok": True, "text": markup}
        ):
            response = self.client.get(
                "/api/adult/indo-site/detail?site=pornone&url=https://pornone.com/public/indonesia/1/"
            )
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["site"]["id"], "pornone")


if __name__ == "__main__":
    unittest.main()
