"""Fase 12.2 contract: one cover resolver and one video card builder.

Static checks (the suite has no browser harness) that every video card surface
renders through `core/video-card.js`, that no surface re-implements the media
markup, and that `core/cover.js` owns the proxy/fallback policy.
"""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "static" / "ui"

CARD_SURFACES = (
    UI / "gui-v6.js",
    UI / "views" / "library-grid.js",
    UI / "views" / "home-rails.js",
    UI / "views" / "trakt-entry.js",
    UI / "views" / "series-entry.js",
)


class VideoCardContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.card = (UI / "core" / "video-card.js").read_text(encoding="utf-8")
        cls.cover = (UI / "core" / "cover.js").read_text(encoding="utf-8")
        cls.app = (UI / "gui-v6.js").read_text(encoding="utf-8")

    def test_builder_exports_one_entry_point(self):
        for needle in (
            "export function videoCard(",
            "export function fallbackNode(",
            "export function badgeRow(",
            "export function coverImage(",
            "export function subLine(",
            "export function subRow(",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.card)

    def test_builder_owns_slot_order_and_accessibility(self):
        # media (fallback -> cover -> badges -> extras) then title then body.
        order = [
            "media.append(s.fallback || fallbackNode(",
            "const img = coverImage(",
            "for (const node of s.mediaPre || []) {",
            "if (badges) media.append(badges);",
            "s.titleNode || el(\"h3\"",
        ]
        positions = [self.card.index(needle) for needle in order]
        self.assertEqual(positions, sorted(positions), "card slot order must stay fixed")
        for needle in (
            'role: s.role === undefined ? "button" : s.role',
            "if (s.guardTarget && event.target !== event.currentTarget) return;",
            'event.key !== "Enter" && event.key !== " "',
            "img.remove();",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.card)

    def test_card_title_is_reachable_when_clamped(self):
        # #31: several grids clamp the title to two lines, so the full text has
        # to stay reachable through the `title` attribute.
        self.assertIn('text: title, title })', self.card)

    def test_failed_cover_becomes_a_labelled_placeholder(self):
        # UX-15: a 404 cover reads as "no artwork yet", not an empty tile.
        for needle in (
            "export function markCoverMissing(",
            'media.classList.add("is-cover-missing")',
            'text: "Poster not available yet"',
            "markCoverMissing(media);",
            "onError(img, media);",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.card)

    def test_every_video_surface_uses_the_builder(self):
        for path in CARD_SURFACES:
            text = path.read_text(encoding="utf-8")
            with self.subTest(surface=path.name):
                self.assertIn("videoCard(", text)
                self.assertNotIn('class: "v6-card__media"', text)

    def test_discovery_cards_carry_one_shared_library_badge(self):
        # D-21: one badge row per Discovery card, built by one helper, so the
        # rating and the three-state Library verdict cannot drift per surface.
        # The verdict is an icon and the default "not in library" state is not
        # painted at all. finderLibraryBadge stays for detail sheets only.
        helper = self.app.split("function discoveryCardBadges(", 1)[1].split("\n  function ", 1)[0]
        self.assertIn("discoveryRatingBadge(item)", helper)
        self.assertIn('iconOnly: true', helper)
        self.assertIn('hideNot: false', helper)
        self.assertIn('baseClass: "v6-badge"', helper)
        for name in ("function adultCard(", "function feedCard(", "function finderCard(", "function indoCard("):
            block = self.app.split(name, 1)[1].split("\n  function ", 1)[0]
            with self.subTest(card=name):
                self.assertIn(
                    "discoveryCardBadges(item)",
                    block,
                    f"{name} must render the shared badge helper",
                )
                self.assertNotIn("finderLibraryBadge(", block)
                # The release page belongs to the detail sheet, not the card.
                self.assertNotIn('text: "Release page"', block)
                # Same card and badge classes, so adult/feed/finder/indo cards share one look;
                # feedCard applies hover-reveal only to adult items, keeping general movies visible at rest.
                self.assertIn('"v6-card__badges v6-card__badges--adult"', block)
                self.assertIn('"v6-card v6-card--adult v6-card--hover-cover"', block)

    def test_library_card_keeps_selection_and_poster_report(self):
        library = (UI / "views" / "library-grid.js").read_text(encoding="utf-8")
        block = library.split("export function renderLibraryCard(", 1)[1]
        for needle in (
            'mediaClass: "v6-card__media" + (selectable ? " is-selectable" : "")',
            "poster/load-error",
            "toggleSelection()",
            "role: selectable ? null : \"button\"",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, block)


class CatalogContractTests(unittest.TestCase):
    """Fase 12.3 (D2): one catalog tail for every Discovery tab."""

    @classmethod
    def setUpClass(cls):
        cls.catalog = (UI / "core" / "discovery" / "catalog.js").read_text(encoding="utf-8")
        cls.app = (UI / "gui-v6.js").read_text(encoding="utf-8")

    def test_catalog_module_is_the_single_tail(self):
        for needle in (
            "export function renderCatalog(",
            "export function providerNote(",
            'class: "v6-grid v6-grid--discovery"',
            'class: "v6-pagination"',
            "host.append(emptyState(s.errorTitle",
            "host.append(emptyState(s.empty.title",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.catalog)

    def test_order_is_error_loading_intro_filters_grid_more_providers(self):
        order = [
            "if (s.error) {",
            "if (s.loading && !items.length) {",
            "if (s.filters) host.append(s.filters);",
            'const grid = el("div", { class: "v6-grid v6-grid--discovery" });',
            "if (s.hasMore) host.append(moreBlock(s));",
            "const providers = providerNote(s.providers);",
        ]
        positions = [self.catalog.index(needle) for needle in order]
        self.assertEqual(positions, sorted(positions), "catalog order must stay fixed")

    def test_three_discovery_catalogs_delegate(self):
        for name in ("function renderMainstreamDiscover(host)", "function renderFeeds(host, movieMode)", "function renderCuratedFeeds(host)"):
            block = self.app.split(name, 1)[1].split("\n  function ", 1)[0]
            with self.subTest(catalog=name):
                self.assertIn("renderCatalog(", block)
                self.assertNotIn('class: "v6-grid"', block)

    def test_discovery_and_feed_paging_stay_identical(self):
        discover = self.app.split("function renderMainstreamDiscover(host)", 1)[1].split("\n  function ", 1)[0]
        self.assertIn('moreVariant: "pagination"', discover)
        self.assertIn("moreWhenEmpty: true", discover)
        self.assertIn('moreLabel: "Load more"', discover)
        feeds = self.app.split("function renderFeeds(host, movieMode)", 1)[1].split("\n  function ", 1)[0]
        self.assertIn("providers: f.providers", feeds)
        curated = self.app.split("function renderCuratedFeeds(host)", 1)[1].split("\n  function ", 1)[0]
        self.assertIn('moreLabel: c.serverPaged ? "Load next page" : "Load more films"', curated)
        self.assertIn("providers: c.providers", curated)


class CoverResolverContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cover = (UI / "core" / "cover.js").read_text(encoding="utf-8")
        cls.posters = (UI / "core" / "posters.js").read_text(encoding="utf-8")

    def test_cover_module_owns_proxy_and_variants(self):
        for needle in (
            'import { posterAttributes, CARD_SIZES } from "./posters.js";',
            "export function coverUrlFrom(",
            "export function coverAttrs(",
            "export function coverSrc(",
            "export function resolveCover(",
            'return `${PROXY_PATH}?url=${encodeURIComponent(raw)}`;',
            "if (attrs.srcset) return attrs;",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.cover)

    def test_documented_fallback_order(self):
        for needle in (
            '"poster.url"',
            '"poster_source"',
            '"thumb"',
            '"poster_url"',
            '"background_url"',
            '"page_meta.poster"',
            '"tpdb.poster_url"',
        ):
            with self.subTest(key=needle):
                self.assertIn(needle, self.cover)
        order = [
            self.cover.index('"poster.url"'),
            self.cover.index('"poster_source"'),
            self.cover.index('"thumb"'),
            self.cover.index('"background_url"'),
            self.cover.index('"page_meta.poster"'),
            self.cover.index('"tpdb.poster_url"'),
        ]
        self.assertEqual(order, sorted(order))

    def test_status_three_states(self):
        self.assertIn('return { url: value, source: ctx.source || sourceLabel(key), status: "found" };', self.cover)
        self.assertIn('return { url: "", source: "none", status: "pending" };', self.cover)
        self.assertIn('return { url: "", source: "none", status: "missing" };', self.cover)


class CoverProxySweepTests(unittest.TestCase):
    """Fase 12.10 (D8): no raw external cover outside the shared proxy."""

    @classmethod
    def setUpClass(cls):
        cls.app = (UI / "gui-v6.js").read_text(encoding="utf-8")
        cls.download = (UI / "core" / "discovery" / "download.js").read_text(encoding="utf-8")

    def block(self, start, end):
        return self.app.split(start, 1)[1].split(end, 1)[0]

    def test_discovery_surfaces_share_one_cover_order(self):
        # Every Discovery card and detail painter asks `coverUrlFrom` for the
        # documented default order; a hand-written key list is how a card lost
        # its cover when the provider used the other key.
        import re

        self.assertNotRegex(
            self.app,
            r"coverUrlFrom\(\s*[A-Za-z_][A-Za-z0-9_.]*\s*,\s*\[",
            "pass no key list to coverUrlFrom so all surfaces read one order",
        )
        for name in (
            "function adultCard(",
            "function feedCard(",
            "function finderCard(",
            "function indoCard(",
            "function openDiscoverDetail(",
            "function paintAdultDetail(",
            "function paintFinderDetail(",
            "function paintIndoSiteDetail(",
            "function openFeedItem(",
        ):
            block = self.app.split(name, 1)[1].split("\n  function ", 1)[0]
            with self.subTest(surface=name):
                self.assertIn("coverUrlFrom(", block)

    def test_registry_and_banner_covers_use_the_proxy(self):
        registry = self.block("function finderRegistryCard(", "\n  function finderCard(")
        self.assertIn("...coverAttrs(cover)", registry)
        self.assertNotIn("src: cover,", registry)
        banner = self.block('if (activeSite) {', "host.append(el(\"p\", {\n        class: \"v6-panel__note\",\n        text: [activeSite.network")
        self.assertIn("...coverAttrs(siteCover)", banner)

    def test_roxxy_poster_and_related_cards_use_the_proxy(self):
        roxxy = self.block("function roxxyPosterCard(", "\n  function roxxyLibraryBadge(")
        self.assertIn("coverImage(coverAttrs(poster))", roxxy)
        self.assertNotIn("src: poster,", roxxy)
        self.assertIn('libraryStatusNode(item, { baseClass: "v6-badge"', roxxy)
        related = self.block("function relatedCard(", "\n  function relatedGrid(")
        self.assertIn("coverUrlFrom(item)", related)
        self.assertIn("coverImage(coverAttrs(image)", related)
        self.assertIn('libraryStatusNode(item, { baseClass: "v6-badge" })', related)

    def test_roxxy_webdl_sends_the_raw_cover_not_the_proxy_path(self):
        block = self.block('submit.addEventListener("click", async () => {', "note.textContent = data.message")
        # Fase 13 E3: the call site hands the raw provider URL to the shared
        # builder; only `downloadablePoster()` decides HTTPS/HTTP.
        self.assertIn("posterUrl: meta.poster,", block)
        self.assertIn("downloadRequest(\"webdl_hoster\", {", block)
        self.assertNotIn("poster_url: posterValue", block)
        self.assertNotIn("function proxiedImage(", self.app)
        self.assertIn("const poster = downloadablePoster(spec.posterUrl);", self.download)
        self.assertIn('return /^https:\\/\\//i.test(raw) ? raw : "";', self.download)


class DiscoveryLibraryAnnotationTests(unittest.TestCase):
    """Fase 13 E2: a server-annotated `library_state` is read before the index."""

    @classmethod
    def setUpClass(cls):
        cls.app = (UI / "gui-v6.js").read_text(encoding="utf-8")

    def test_badge_builders_read_the_annotation_first(self):
        for name in ("function discoveryBadgeNode(", "function discoveryStatusNode("):
            block = self.app.split(name, 1)[1].split("\n  function ", 1)[0]
            with self.subTest(surface=name):
                self.assertIn("discoveryAnnotatedState(item)", block)
                self.assertLess(
                    block.index("discoveryAnnotatedState(item)"),
                    block.index("discoveryGlobalLibraryMatch(item)"),
                    "the server annotation must win over the local index",
                )

    def test_only_known_states_are_trusted(self):
        block = self.app.split("function discoveryAnnotatedState(", 1)[1].split("\n  function ", 1)[0]
        self.assertIn("Object.values(LIBRARY_STATES).includes(value)", block)
        self.assertIn('String((item && item.library_state) || "").toLowerCase()', block)

    def test_hide_library_filter_honours_the_annotation(self):
        block = self.app.split("function discoveryInLibrary(", 1)[1].split("\n  function ", 1)[0]
        self.assertIn("discoveryAnnotatedState(item) === LIBRARY_STATES.IN", block)


class DiscoveryCardDisplayContractTests(unittest.TestCase):
    """D-21a/b: the Library verdict is an icon and a Library item can be played."""

    @classmethod
    def setUpClass(cls):
        cls.app = (UI / "gui-v6.js").read_text(encoding="utf-8")
        cls.status = (UI / "components" / "library-status.js").read_text(encoding="utf-8")
        cls.css = (UI / "gui-v6.css").read_text(encoding="utf-8")

    def test_negative_library_state_is_not_painted_on_cards(self):
        # All three Library states (In / Was / Not in Library) render as compact
        # icons on Discovery cover grids so users can tell status without opening details.
        for name in ("function adultCard(", "function feedCard(", "function finderCard(", "function indoCard("):
            block = self.app.split(name, 1)[1].split("\n  function ", 1)[0]
            with self.subTest(card=name):
                self.assertIn("discoveryCardBadges(item)", block)
        helper = self.app.split("function discoveryCardBadges(", 1)[1].split("\n  function ", 1)[0]
        self.assertIn("iconOnly: true", helper)
        self.assertIn("hideNot: false", helper)
        mainstream = self.app.split("function renderMainstreamDiscover(host) {", 1)[1].split(
            "\n  function ", 1
        )[0]
        self.assertIn("discoveryBadgeNode(it, { iconOnly: true, hideNot: false })", mainstream)

    def test_library_status_icon_keeps_the_label_accessible(self):
        self.assertIn("ICON.bookmarkCheck", self.status)
        self.assertIn("ICON.bookmark", self.status)
        self.assertIn("ICON.history", self.status)
        self.assertIn("family}--icon", self.status)
        self.assertIn('role: "img"', self.status)
        self.assertIn('"aria-label": aria', self.status)
        self.assertIn("options.hideNot && !meta.tone", self.status)
        self.assertIn(".v6-badge--icon", self.css)

    def test_discovery_sheet_plays_a_library_item(self):
        sheet = self.app.split("function openDiscoverDetail(item) {", 1)[1].split(
            "\n  function renderDiscover", 1
        )[0]
        self.assertIn("discoveryGlobalLibraryMatch(item)", sheet)
        self.assertIn("libraryMatch.media_id", sheet)
        self.assertIn('text: "Watch"', sheet)
        self.assertIn("openBrowserPlayer(libraryMedia)", sheet)
        self.assertIn("playExternal(libraryMedia)", sheet)
        # Search is the primary action only when there is nothing to play.
        self.assertIn('class: libraryMedia ? "v6-btn" : "v6-btn v6-btn--primary"', sheet)
        # Download controls live inside the Send to TorBox Cloud query bar.
        self.assertIn('class: "tmh-source-querybar"', sheet)

    def test_discovery_release_sources_use_tabs_and_structured_cards(self):
        bucket_block = self.app.split("function buildReleaseBucket(", 1)[1].split(
            "\n  function releaseRowNode(", 1
        )[0]
        self.assertIn('class: "tmh-release-scroll"', bucket_block)
        self.assertIn('class: "tmh-release-filters"', bucket_block)
        search_block = self.app.split("async function runReleaseSearch(", 1)[1].split(
            "\n  function openDiscoverDetail(", 1
        )[0]
        self.assertIn("sourceTabs(sourceTabList, {", search_block)
        self.assertIn('ariaLabel: "Download sources"', search_block)
        self.assertIn("onSelect: (id) => { activeSourceTab = id; }", search_block)
        self.assertIn("buildReleaseBucket(", search_block)
        self.assertNotIn("groupedSourceNodes(", search_block)
        row_block = self.app.split("function releaseRowNode(", 1)[1].split(
            "\n  async function runReleaseSearch(", 1
        )[0]
        self.assertIn("parseReleaseMeta(rawTitle, release)", row_block)
        self.assertIn('class: "tmh-release-card"', row_block)
        feed_block = self.app.split("function paintFeedItem(", 1)[1].split(
            "\n  function feedSourceRow(", 1
        )[0]
        self.assertIn("buildReleaseBucket(", feed_block)
        self.assertIn('label: "Cached TorBox"', feed_block)
        self.assertIn('label: "Uncached torrents"', feed_block)
        self.assertIn('label: "Usenet / NZB"', feed_block)

    def test_every_discovery_source_list_uses_the_shared_scrolling_tabs(self):
        detail = (UI / "core" / "discovery" / "detail.js").read_text(encoding="utf-8")
        self.assertIn("export function sourceTabs(", detail)
        self.assertIn('class: "tmh-source-scroll"', detail)
        for needle in (
            'sourceTabs(tabs, { ariaLabel: "Download sources" })',
            'sourceTabs(feedTabs, { ariaLabel: "Download sources", scroll: false })',
            'ariaLabel: "DrunkenSlug download sources"',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.app)
        self.assertIn("sourceTabs([", self.app)
        css = (UI / "discovery-blue.css").read_text(encoding="utf-8")
        self.assertIn(".v6-modal:has(.tmh-source-tabs)", css)
        modal_rule = css.split(".v6-modal:has(.tmh-discover-detail){", 1)[1].split("}", 1)[0]
        self.assertNotIn("overflow:hidden", modal_rule.replace("overflow-x:hidden", ""))

    def test_index_keeps_the_media_id_for_playback(self):
        for source in (self.app, (UI / "core" / "discovery-index.js").read_text(encoding="utf-8")):
            with self.subTest(twin=source[:24]):
                build = source.split("function buildDiscoveryIndex(", 1)[1].split(
                    "\nfunction discoveryLibraryIndex", 1
                )[0]
                self.assertIn("id: row.id != null ? row.id : null", build)
                self.assertIn("media_id: live ? live.id : null", source)


if __name__ == "__main__":
    unittest.main()
