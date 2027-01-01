"""Contract tests for GUI v6.

GUI v6 is a thin client: every ``/api/...`` literal in ``static/ui/gui-v6.js``
must resolve to a Flask route with a compatible HTTP method.  The first v6
prototype silently called endpoints that never existed
(``/api/discover/catalog``, ``/api/scan/local``, ``/api/sync/torbox``) and used
POST on a GET-only route, so the page rendered but every action failed.

These tests keep the JS, the route table, and the HTML shell in sync without a
browser or a running server.
"""

import re
import unittest
from pathlib import Path

import app as tbh

ROOT = Path(tbh.__file__).resolve().parent
JS_PATH = ROOT / "static" / "ui" / "gui-v6.js"
CSS_PATH = ROOT / "static" / "ui" / "gui-v6.css"
HTML_PATH = ROOT / "templates" / "home_v6.html"

EXPECTED_VIEWS = {
    "home",
    "library",
    "yourvideos",
    "discover",
    "news",
    "trakt",
    "series",
    "roxxy",
    "playlists",
    "downloads",
    "intelligence",
    "stats",
    "settings",
}

# The Series view now has its own header button (right after Your Videos),
# so the nav exposes every view exactly once.
NAV_VIEWS = EXPECTED_VIEWS

# Every view, including Roxxy, owns a dedicated native render function.
VIEW_RENDERERS = {
    "home": "renderHome",
    "library": "renderLibrary",
    "yourvideos": "renderYourVideos",
    "discover": "renderDiscover",
    "news": "renderNews",
    "trakt": "renderTrakt",
    "series": "renderSeries",
    "roxxy": "renderRoxxy",
    "playlists": "renderPlaylists",
    "downloads": "renderDownloads",
    "intelligence": "renderIntelligence",
    "stats": "renderStats",
    "settings": "renderSettings",
}

API_CALL = re.compile(r"\bapi\(")


def _read_call(source: str, start: int):
    """Read one ``api("...", ...)`` call starting just after ``api(``.

    Returns ``(raw_url, method)`` or ``None`` when the first argument is not an
    ``/api/...`` literal.  ``jsonBody(...)`` means POST; an explicit
    ``method: "DELETE"`` wins; otherwise the request is a GET.
    """
    n = len(source)
    i = start
    while i < n and source[i] in " \t\r\n":
        i += 1
    if i >= n or source[i] not in "\"'`":
        return None
    quote = source[i]
    j = i + 1
    while j < n:
        ch = source[j]
        if ch == "\\" and quote != "`":
            j += 2
            continue
        if ch == quote:
            break
        j += 1
    if j >= n:
        return None
    raw = source[i + 1:j]
    if not raw.startswith("/api/"):
        return None

    depth = 1
    k = j + 1
    while k < n and depth:
        ch = source[k]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        k += 1
    tail = source[j + 1:k]
    if "jsonBody(" in tail:
        return raw, "POST"
    explicit = re.search(r"method:\s*[\"']([A-Za-z]+)[\"']", tail)
    if explicit:
        return raw, explicit.group(1).upper()
    return raw, "GET"


def _api_calls(source: str):
    calls = []
    for match in API_CALL.finditer(source):
        call = _read_call(source, match.end())
        if call:
            calls.append(call)
    return calls


def _normalize(path: str) -> str:
    """Strip query strings and replace template expressions with a sample id."""
    path = path.split("?", 1)[0]
    return re.sub(r"\$\{[^{}]*\}", "1", path)


def _rule_regex(rule: str) -> re.Pattern:
    pattern = ""
    for chunk in re.split(r"(<[^>]+>)", rule.rule):
        pattern += r"[^/]+" if chunk.startswith("<") else re.escape(chunk)
    return re.compile("^" + pattern + r"/?$")


class GuiV6ContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = JS_PATH.read_text(encoding="utf-8")
        cls.manual_module = (ROOT / "static" / "ui" / "views" / "finder-manual.js").read_text(encoding="utf-8")
        cls.css = CSS_PATH.read_text(encoding="utf-8")
        cls.discovery_js = (ROOT / "static" / "ui" / "core" / "discovery-index.js").read_text(encoding="utf-8")
        cls.download_js = (ROOT / "static" / "ui" / "core" / "discovery" / "download.js").read_text(encoding="utf-8")
        cls.html = HTML_PATH.read_text(encoding="utf-8")
        cls.calls = _api_calls(cls.js + "\n" + cls.manual_module)
        cls.rules = [(_rule_regex(rule), rule) for rule in tbh.app.url_map.iter_rules()]

    def _allowed_methods(self, path):
        allowed = set()
        for regex, rule in self.rules:
            if regex.match(path):
                allowed |= rule.methods - {"HEAD", "OPTIONS"}
        return allowed

    def test_every_js_api_literal_has_a_route(self):
        paths = {_normalize(raw) for raw, _method in self.calls}
        self.assertGreater(len(paths), 25, "GUI v6 should call a meaningful set of API endpoints")
        missing = sorted(path for path in paths if not self._allowed_methods(path))
        self.assertEqual(missing, [], f"GUI v6 calls routes that do not exist: {missing}")

    def test_every_js_api_call_uses_a_supported_method(self):
        mismatches = []
        for raw, method in self.calls:
            path = _normalize(raw)
            allowed = self._allowed_methods(path)
            if allowed and method not in allowed:
                mismatches.append(f"{method} {raw} (allowed: {sorted(allowed)})")
        self.assertEqual(mismatches, [], f"GUI v6 uses the wrong HTTP verb: {mismatches}")

    def test_known_broken_endpoints_stay_removed(self):
        for dead in (
            "/api/discover/catalog",
            "/api/scan/local",
            "/api/sync/torbox",
            "/subtitles/fetch",
        ):
            self.assertNotIn(dead, self.js)

    def test_documented_endpoint_shapes(self):
        self.assertIn('api(`/api/discover?${params.toString()}`, { method: "POST" })', self.js)
        self.assertIn('"/api/tasks/sync-torbox"', self.js)
        self.assertIn('"/api/tasks/scan-local"', self.js)
        self.assertIn('api("/api/bootstrap?playlist_scope=all")', self.js)
        self.assertIn('api(`/api/media/${item.id}/subtitle/${language}`', self.js)
        self.assertIn('api(`/api/media/${item.id}/poster/retry`', self.js)
        discover_block = self.js.split("async function loadDiscover", 1)[1].split("function openReleaseSearch", 1)[0]
        self.assertNotIn("data.items", discover_block)
        self.assertIn("data.results", discover_block)

    def test_release_search_renders_public_results_before_configured_indexers(self):
        # One cold Prowlarr search costs 8-28 s, so the manual Finder must show
        # the public indexers first and ask for Prowlarr/Newznab second.
        block = self.js.split("async function runReleaseSearch(", 1)[1].split("function openReleaseSearch(", 1)[0]
        self.assertIn('fetchStage("fast")', block)
        self.assertIn('fetchStage("configured")', block)
        self.assertLess(block.index('fetchStage("fast")'), block.index('fetchStage("configured")'))
        self.assertIn("...body, stage", block)
        self.assertIn("Still searching Prowlarr/Newznab", block)
        self.assertIn("Public indexer results are shown", block)

    def test_discover_mainstream_loader_coalesces_and_rejects_stale_writes(self):
        # The mainstream Discover loader must follow the same operation contract
        # as the other Discover loaders (adult/feeds/indo/finder): a
        # category/feed/query change during an in-flight read must queue a
        # reload (never drop the newest request), and a stale response must
        # not overwrite the newer selection.
        block = self.js.split("async function loadDiscover(", 1)[1].split("function providerStatusNote(", 1)[0]
        for needle in (
            "d.pending = true;",
            'const key = `${d.cat}|${d.feed}|',
            "d.loadKey = key;",
            "if (d.loadKey !== key) return;",
            "d.pending = false;",
            "loadDiscover(true);",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, block)
        self.assertNotIn("if (d.loading) return;", block)
        init = self.js.split("discover: {", 1)[1].split("adult: {", 1)[0]
        self.assertIn("pending: false, loadKey: \"\",", init)
        # Movie search also rejects a stale response when the query changed while
        # the previous request was still running.
        movie = self.js.split("async function runMovieSearch(", 1)[1].split("function displayImageUrl(", 1)[0]
        self.assertIn("if (s.q !== q) return;", movie)

    def test_discover_tab_uses_compact_hierarchy(self):
        # Discovery keeps two control rows above the grid: underlined channel
        # tabs, then one glass toolbar (type segmented control, sort, compact
        # search, Library toggle) and a muted meta strip.
        # Channel navigation is a nav with aria-current, not a fake tab widget:
        # role=tab promised tabpanels and roving tabindex the row never had.
        tabs = self.js.split('const tabs = el("nav", {', 1)[1]
        tabs = tabs.split("initChannelTabScroller(tabs);", 1)[0]
        for needle in (
            "v6-channel-tab",
            '"mainstream", "Movies & series"',
            '"manual", "Manual finder"',
            'class: "v6-channel-tabs", id: "v6-channel-tabs"',
            '"aria-label": "Discovery channels"',
            '"aria-current": active ? "page" : null',
            "v6-channel-scroll--prev",
            "v6-channel-scroll--next",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, tabs)
        self.assertNotIn('role: "tab"', tabs)
        self.assertNotIn("aria-selected", tabs)
        self.assertIn("function initChannelTabScroller(tabs)", self.js)
        self.assertIn("wrap.classList.toggle(\"is-scrollable\", scrollable)", self.js)

        mainstream = self.js.split("function renderMainstreamDiscover(host)", 1)[1]
        mainstream = mainstream.split("\n  function ", 1)[0]
        for needle in (
            'class: "v6-discover-toolbar"',
            'class: "v6-segmented"',
            'class: "v6-sort__select"',
            "discoverySearchCapsule(",
            'class: "v6-filter-toggle"',
            'class: "v6-discover-meta"',
            "v6-toolbar__divider",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, mainstream)
        # The shared capsule owns the search markup for Film & Serial, Film
        # Kurasi, and the movie search tool.
        capsule = self.js.split("function discoverySearchCapsule(spec)", 1)[1].split(
            "function renderMainstreamDiscover(host)", 1
        )[0]
        for needle in (
            'class: "v6-discover-search',
            'class: "v6-discover-search__clear"',
            'class: "v6-discover-search__input"',
            'class: "v6-discover-search__submit"',
            # The icon must carry an explicit size: an unsized <svg> with a
            # viewBox took the whole capsule and left the text input 16px wide.
            'setAttribute("width", "16")',
            'setAttribute("height", "16")',
        ):
            with self.subTest(capsule_needle=needle):
                self.assertIn(needle, capsule)
        # The old five-row layout (duplicate head, chip rows, countBeforeText)
        # must not come back.
        for legacy in (
            "catLabelFallback",
            "feedLabelFallback",
            "countBeforeText",
            'class: "v6-toggle-row"',
        ):
            with self.subTest(legacy=legacy):
                self.assertNotIn(legacy, mainstream)

        for css_rule in (
            ".v6-channel-tabs",
            ".v6-channel-tab.is-active",
            ".v6-discover-toolbar",
            ".v6-segmented__btn.is-active",
            ".v6-sort__select",
            ".v6-discover-search:focus-within",
            ".v6-discover-search__input::-webkit-search-cancel-button",
            "align-self: stretch;",
            ".v6-filter-toggle.is-active",
            ".v6-discover-meta",
        ):
            with self.subTest(css_rule=css_rule):
                self.assertIn(css_rule, self.css)
        self.assertIn("background: #131720;", self.css)
        self.assertIn("color: #94a3b8;", self.css)

    def test_parity_features_call_the_v2_endpoints(self):
        # v6 must reproduce the curation and maintenance actions that exist in v2.
        settings_entry = (ROOT / "static" / "ui" / "views" / "settings-entry.js").read_text(encoding="utf-8")
        series_entry = (ROOT / "static" / "ui" / "views" / "series-entry.js").read_text(encoding="utf-8")
        combined_js = self.js + "\n" + settings_entry + "\n" + series_entry + "\n" + self.download_js
        for needle in (
            'api(`/api/media/${item.id}/poster/manual`',
            'api(`/api/media/${item.id}/poster/automatic`',
            'api(`/api/media/${item.id}/rating`',
            'api(`/api/media/${item.id}/manual`',
            'api(`/api/media/${item.id}/classification/preview`',
            'api(`/api/media/${item.id}/classification/apply`',
            'href: `/api/media/${item.id}/remote-m3u`',
            'api("/api/subtitle-quality/audit"',
            'api(`/api/media/${item.id}/process-history`)',
            'api(`/api/media/${item.id}/delete-physical`',
            'api("/api/series/episode-search"',
            'api("/api/settings/test-key"',
            'api("/api/playlists", jsonBody(',
            'api(`/api/playlists/${target}/items`',
            'if (spec.replaceMediaId) body.replace_media_id = spec.replaceMediaId;',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, combined_js)

    def test_settings_indexer_test_connection_and_xxx_guide(self):
        # The Settings test button must send the draft URL with the key and the
        # UI must explain what "connected without XXX categories" means.
        settings_entry = (ROOT / "static" / "ui" / "views" / "settings-entry.js").read_text(encoding="utf-8")
        for needle in (
            "function probeSummary(",
            "function indexerConnectionButton(",
            "Test connection",
            "Prowlarr/Jackett XXX category guide",
            "String(urlOf() || \"\").trim()",
            "if (urlOf) payload.url = url;",
            'api("/api/settings/test-key", jsonBody(payload))',
            "requireUrl: true",
            "data.xxx_categories",
            "data.indexer_count",
            "data.categories_count",
            "6000-6099",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, settings_entry)
        for css_rule in (".v6-settings-guide", ".v6-settings-guide__tips"):
            with self.subTest(css_rule=css_rule):
                self.assertIn(css_rule, self.css)

    def test_adult_discovery_endpoints_and_gate(self):
        # Adult Discovery is a separate surface: it must never be routed through
        # /api/discover, which keeps rejecting the adult categories.
        manual_module = (ROOT / "static" / "ui" / "views" / "finder-manual.js").read_text(encoding="utf-8")
        adult_js = self.js + "\n" + manual_module + "\n" + self.download_js
        for needle in (
            'const ADULT_GATE_KEY = "tbh_adult_v2_gate";',
            'api("/api/adult/providers")',
            'api(`/api/adult/feed?${params.toString()}`)',
            'api(`/api/adult/search?${params.toString()}`)',
            'api(`/api/adult/nzb/search?${params.toString()}`)',
            'api(`/api/adult/nzb/torrents?q=${encodeURIComponent(q)}`)',
            'api("/api/adult/link", jsonBody(',
            'api("/api/adult/streams", jsonBody(',
            'kind: "webdl"',
            'api(`/api/adult/download-status?${params.toString()}`)',
            'api("/api/adult/local-status")',
            'api("/api/adult/registry")',
            '`/api/adult/finder/search?${params.toString()}`',
            '`/api/discovery/drunkenslug/browse?${dsParams.toString()}`',
            'await api(url)',
            'params.set("sites", selectedSiteIds.join(","))',
            "v6-finder-site-picker",
            "siteIds",
            'api(`/api/adult/finder/release?${qs}`)',
            'api(`/api/adult/finder/related?site=${encodeURIComponent(item.provider)}&url=${encodeURIComponent(item.page_url)}&limit=${limit}`)',
            'api(`/api/adult/finder/availability?${qs}&force=${force ? "1" : "0"}`)',
            'api(`/api/adult/drunkenslug/sources?guid=${encodeURIComponent(guid)}`)',
            'api(`/api/adult/availability/search?${stageParams.toString()}`)',
            'stageParams.set("stage", stage)',
            'await loadStage("local")',
            'await loadStage("configured")',
            'api("/api/roxxy/analyze", jsonBody(',
            'api("/api/roxxy/torbox-cache-check", jsonBody(',
            'kind: "local"',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, adult_js)
        for needle in (
            "export function mergeAvailability(",
            "export function finderAvailabilitySubgroup(",
            'finderAvailabilitySubgroup(ctx, "Indexers"',
            'finderAvailabilitySubgroup(ctx, "Prowlarr / Jackett"',
            "Stage 2 running",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, manual_module)
        catalog_module = (ROOT / "static" / "ui" / "views" / "roxxy-catalog.js").read_text(encoding="utf-8")
        for export_name in (
            "normalizeRoxxyManifest",
            "roxxyCatalogKey",
            "roxxySupportsSearch",
            "roxxyRequiredGenre",
            "roxxyFileSizeBytes",
            "sortRoxxyItems",
        ):
            with self.subTest(export_name=export_name):
                self.assertIn(f"export function {export_name}(", catalog_module)
        self.assertIn("normalizeRoxxyManifest(data, ROXXY_SOURCES)", self.js)
        self.assertIn("sharedSortRoxxyItems(items, state.roxxy.sort)", self.js)
        playback_module = (ROOT / "static" / "ui" / "views" / "roxxy-playback.js").read_text(encoding="utf-8")
        for export_name in (
            "roxxyDownloadMeta",
            "roxxyPlayableSubtitles",
            "playbackUrlShape",
            "playbackKind",
        ):
            with self.subTest(playback_export=export_name):
                self.assertIn(f"export function {export_name}(", playback_module)
        self.assertIn("/api/adult/detail?url=", self.js)
        self.assertIn("/api/adult/detail?provider=", self.js)
        self.assertIn("function openSiteFinderDetail(", self.js)
        self.assertIn('item.source_kind !== "registry_site"', self.js)
        self.assertIn("f.manualSites", self.js)
        self.assertIn("data.manual_sites", self.js)
        self.assertIn("metadata_source", self.js)
        self.assertIn("function renderAdultDiscover(", self.js)
        self.assertIn("function renderFinder(", self.js)
        self.assertIn("function finderAvailabilityPanel(", self.js)
        self.assertIn("function finderManualNode(", self.js)
        self.assertIn("function runManualAvailability(", self.js)
        self.assertIn("function finderSendSource(", self.js)
        self.assertNotIn("function finderSourcePanel(", self.js)
        self.assertNotIn("function finderDownloadMeta(", self.js)
        self.assertNotIn("Sumber lokal (yt-dlp/aria2c)", self.js)
        self.assertIn("v6-registry-card__media", self.js)
        self.assertIn("site.cover_url", self.js)
        self.assertIn("v6-finder-cover", self.js)
        self.assertIn(".v6-finder-cover", self.css)
        self.assertIn("site.source_label", self.js)
        self.assertIn("finderRegistryCard", self.js)
        self.assertIn("v6-registry-card__source", self.css)
        self.assertIn("site.source_capability", self.js)
        self.assertIn("recommended_order", adult_js)
        self.assertIn("v6-tag--ok", self.js)
        self.assertIn('if (force) params.set("force", "1");', adult_js)
        self.assertIn("av.data.cache_state && av.data.cache_state.hit", adult_js)
        self.assertIn("v6-manual", self.css)
        self.assertIn(".v6-manual__summary", self.css)
        self.assertIn(".v6-source", self.css)
        self.assertIn("search.form", self.js)
        self.assertIn('if (state.discover.tab === "finder") ensureFinder(true);', self.js)
        self.assertIn("function adultGateNode(", self.js)
        self.assertIn("state.discover.adult.approved", self.js)
        self.assertIn("state.discover.finder", self.js)
        self.assertIn('"Adults Media Finder"', self.js)
        for export_name in (
            "finderAvailabilityPanel",
            "finderManualNode",
        ):
            with self.subTest(manual_export=export_name):
                self.assertIn(f"export function {export_name}(", manual_module)
        self.assertIn("export async function runManualAvailability(", manual_module)
        self.assertIn("export async function finderSendSource(", manual_module)
        # Manual finder surfaces match confidence, the broadening attempts, and
        # in-panel keyword guidance so a user can refine an empty search.
        for needle in (
            "Match ",
            "row.match_score",
            "Keyword attempts:",
            "Keyword & indexer guide",
        ):
            with self.subTest(manual_needle=needle):
                self.assertIn(needle, manual_module)
        for css_rule in (".v6-manual__guide", ".v6-manual__tips"):
            with self.subTest(css_rule=css_rule):
                self.assertIn(css_rule, self.css)
        self.assertIn('from "./views/finder-manual.js"', self.js)
        self.assertNotIn("/api/discover?provider=adult", self.js)
        self.assertNotIn("/api/discover?category=english_adult", self.js)

    def test_finder_panel_follows_the_source_priority(self):
        # The availability panel reads one shared order: DrunkenSlug first, the
        # other NZB indexers apart, and the release page always available.
        for needle in (
            "export const SOURCE_PRIORITY = [",
            '["drunkenslug", "DrunkenSlug"]',
            '["nzb_other", "Other NZB indexers"]',
            "function priorityOrder(",
            "function priorityRank(",
            "function nzbBuckets(",
            "nzb_groups",
            "data.release_page_url",
            "Open release page",
            "· DrunkenSlug",
            "Cached TorBox (",
            "NZB (",
            "Uncached torrents (",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.manual_module)
        # The old three-bucket legend must not come back.
        self.assertNotIn('{ id: "nzb", rank: 2, label: "NZB lengkap"', self.manual_module)
        self.assertNotIn("2 · NZB lengkap", self.manual_module)

    def test_finder_order_controls_stay_wired(self):
        # Finder order chips map to the orders adult_site_search understands;
        # the request must carry the selected value, not a hard-coded default.
        for needle in (
            "const FINDER_ORDERS = [",
            '["relevance", "Relevant"]',
            '["recent", "Newest"]',
            '["popular", "Popular"]',
            "function setFinderOrder(",
            "order: f.order",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        self.assertNotIn("most_relevant", self.js)
        self.assertNotIn("recently_released", self.js)

    def test_finder_content_filter_keeps_registry_list(self):
        # Content chips filter the registry grid; they must not wipe the list,
        # and the per-site search report must live in its own field so Reset
        # cannot turn a populated registry into "Tidak ada situs pada filter ini".
        for name, next_name in (
            ("function setFinderContent(", "function selectFinderSite("),
            ("function selectFinderSite(", "function resetFinder("),
            ("function resetFinder(", "function setFinderOrder("),
        ):
            with self.subTest(function=name):
                start = self.js.index(name)
                body = self.js[start:self.js.index(next_name, start)]
                self.assertNotIn("f.sites = [];", body)
                self.assertIn("f.siteReport = [];", body)
        self.assertIn("f.siteReport = Array.isArray(data.sites) ? data.sites : [];", self.js)
        self.assertIn("${ok}/${f.siteReport.length}", self.js)
        self.assertNotIn("f.sites = Array.isArray(data.sites)", self.js)

    def test_finder_registry_shows_tube_sites_and_dynamic_count(self):
        # Every registry site is searched through DrunkenSlug, so its card
        # carries that badge while the registry count comes from the payload,
        # never a hard-coded "50".
        for needle in (
            "site.nzb_ready",
            '"DrunkenSlug search"',
            '"Public search"',
            "searches go through DrunkenSlug NZB",
            "Site registry",
            "f.sites.length",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        self.assertNotIn("Memuat registry 50 situs", self.js)

    def test_finder_tube_site_uses_drunkenslug_browse(self):
        # Fase 3: a tube site is resolved to its DrunkenSlug keyword server-side
        # and rendered with the DS card/detail frame; the tube domain is never
        # requested and a missing key points at Settings.
        for needle in (
            "/api/discovery/drunkenslug/browse?",
            'dsParams.set("site", selectedSiteIds[0])',
            'dsParams.set("sites", selectedSiteIds.join(","))',
            "const useDs = selectedSiteIds.length === 0 ? true : allSelectedReady;",
            "finderNzbCard",
            "openDsFinderDetail",
            '"Send NZB to TorBox"',
            '"Open Settings"',
            "f.hint",
            "dsOrder",
            "No DrunkenSlug releases yet",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)

    def test_drunkenslug_release_rows_offer_an_on_demand_cache_check(self):
        # DrunkenSlug publishes no file hash, so the mainstream release list
        # asks TorBox per row instead of guessing from the title hash.
        for needle in (
            'api(`/api/discovery/nzb/cache-status?${params.toString()}`)',
            'indexer: "drunkenslug"',
            'text: "Check cache"',
            '"Cached in TorBox"',
            '"Not cached yet"',
            '"TorBox key needed"',
            "actions.push(checkButton);",
            "actions.push(sendButton);",
            'el("div", { class: "tmh-release-card__actions" }, ...actions)',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)

    def test_finder_site_catalog_is_served_from_sqlite(self):
        # A single site without a typed query reads the cached catalogue and
        # shows the real DrunkenSlug release thumbnail; the API is only spent
        # when the cache is empty/stale or the user asks to refresh.
        for needle in (
            "const catalogMode = useDs && !query && selectedSiteIds.length === 1;",
            "/api/discovery/drunkenslug/catalog?",
            'catParams.set("sync", "1")',
            '"Refresh catalog"',
            "function refreshFinderCatalog(",
            'sync: "1"',
            'refresh: "1"',
            "f.catalogState",
            "f.catalogOverview",
            "cataloged release",
            '"Update catalog for 67 sites"',
            "table created",
            "New releases are appended without removing older ones",
            '"dsCatalog"',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)

    def test_selected_adults_media_tab_copies_finder_contract(self):
        # Selected Adults Media mirrors Adults Media Finder: 18+ gate, a
        # registry-style card grid from /api/adult/selected, a keyword-catalogue
        # update task, and a database-backed detail grid per card.
        for needle in (
            '["selected", "Selected Adults Media"]',
            "function renderSelected(",
            'adultGateNode("Selected Adults Media")',
            'api("/api/adult/selected")',
            "state.discover.selected",
            "function selectedKeywordCard(",
            "v6-registry",
            "v6-registry-card",
            "function selectSelectedKeyword(",
            "loadSelectedSearch(true)",
            'card: s.cardId,',
            "/api/adult/selected/catalog?",
            "finderNzbCard(item)",
            "openDsFinderDetail(item)",
            "av.onCheck(false);",
            "ensureSelected(false)",
            '"Update keywords"',
            'runTask("selectedKeywords")',
            "function refreshSelectedCatalog(",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        block = self.js.split("async function loadSelectedSearch(", 1)[1].split(
            "function selectedKeywordCard(", 1
        )[0]
        # The card only sends its id: the keyword lives on the server and no
        # site/domain parameter can be chosen by the browser.
        self.assertNotIn('params.set("site"', block)
        self.assertNotIn('params.set("sites"', block)
        self.assertNotIn("/api/discovery/drunkenslug/browse", block)

    def test_discovery_surfaces_auto_load_sources_and_skip_send_confirm(self):
        # Standard: opening a video starts its source lookup without a click,
        # and sending a source to TorBox has no confirmation modal.
        sheet = self.js.split("function openDiscoverDetail(item) {", 1)[1].split(
            "\n  function renderDiscover", 1
        )[0]
        for needle in ("const runSearch = async (trigger) => {", "runSearch(null);", "signal: controller.signal"):
            with self.subTest(needle=needle):
                self.assertIn(needle, sheet)
        site_sheet = self.js.split("function openSiteFinderDetail(item) {", 1)[1].split(
            "\n  function renderFinder", 1
        )[0]
        self.assertIn("av.onCheck(false);", site_sheet)
        manual_module = (ROOT / "static" / "ui" / "views" / "finder-manual.js").read_text(encoding="utf-8")
        send_body = manual_module.split("export async function finderSendSource(", 1)[1].split(
            "export async function runManualAvailability(", 1
        )[0]
        self.assertNotIn("confirmDialog", send_body)
        self.assertIn('const sourceKey = detail.source_kind === "drunkenslug"', send_body)
        self.assertIn("metadata,", send_body)
        for needle in (
            "const autoAddNote = (data && data.auto_add && data.auto_add.note)",
            "v6-ds-status\", text: autoAddNote",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        self.assertNotIn("confirmIfInLibrary", self.js)

    def test_ds_finder_detail_has_only_nzb_and_cached_torbox(self):
        # Fase 5: the DS sheet shows exactly the NZB row and cached TorBox, and
        # a player bar only when the server has produced a playable URL.
        for needle in (
            "/api/adult/drunkenslug/sources?guid=",
            '"1 · DrunkenSlug NZB"',
            '"2 · Cached TorBox"',
            "Uncached torrents are not shown here",
            "roxxyPlayerBar({ url: playUrl }, { name: title }, [])",
            "Web / VLC / MPV buttons appear automatically",
            "status.data.play_url",
            "item.source_kind === \"drunkenslug\"",
            "finderOnly: true",
            "paintFinderDetail(box, item, ctx.detail, ctx.detailError, av, null, ctx)",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        # Fase 5 drops the local yt-dlp/aria2c section from the Finder detail.
        self.assertNotIn("finderSourcePanel(sources, merged", self.js)
        manual_module = (ROOT / "static" / "ui" / "views" / "finder-manual.js").read_text(encoding="utf-8")
        for needle in (
            "const finderOnly = Boolean(ctx.finderOnly);",
            "finderOnly\n    ? [dsGroup, cachedGroup]",
            "No DrunkenSlug or cached TorBox source matches this release",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, manual_module)

    def test_ds_detail_uses_sibling_cover_and_upload_list_when_thumbnail_is_missing(self):
        # The grid keeps both uploads as separate cards; only the detail sheet
        # borrows the cached cover of a re-upload, marks its source, shows the
        # missing-thumbnail note, offers a retry, and opens each sibling upload.
        pure = (ROOT / "static" / "ui" / "core" / "ds-browse.js").read_text(encoding="utf-8")
        for needle in (
            "fallback_cover_url",
            'String(poster.source || "") === "drunkenslug-sibling"',
            '"Cover from a matching upload."',
            '"No thumbnail on DrunkenSlug."',
            "export function dsCoverPlan",
            "export function dsCoverErrorFallback",
            "export function dsSiblingDetailItem",
            "export function dsSiblingCoverLabel",
            "export function dsUploadCount",
            "export function dsCardCoverNote",
            '"Cover from another upload"',
        ):
            with self.subTest(pure=needle):
                self.assertIn(needle, pure)
        for needle in (
            "dsCoverPlan(coverItem)",
            "dsCoverErrorFallback(cover, usedFallback)",
            "dsSiblingDetailItem(sibling)",
            "dsSiblingCoverLabel(sibling.cover_status)",
            "dsUploadCount(siblings, coverItem.upload_sibling_count)",
            "coverItem.upload_siblings",
            "`${numberLabel(uploadCount)} uploads`",
            "v6-ds-uploads",
            "v6-ds-uploads__row--open",
            "v6-ds-uploads__cover",
            "v6-ds-cover-note",
            "v6-ds-card-note",
            "dsCardCoverNote(item)",
            "openDsFinderDetail(seed)",
            '"Try cover again"',
            "/api/adult/drunkenslug/cover/retry",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        for rule in (
            ".v6-ds-uploads",
            ".v6-ds-cover-note:empty",
            ".v6-ds-card-note",
            ".v6-ds-uploads__row--open",
            ".v6-ds-uploads__cover",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.css)

    def test_finder_does_not_duplicate_browse_drunkenslug(self):
        # Browse DrunkenSlug is its own Discovery tab. The Finder keeps only
        # registry-site search (cached catalogue + live per-site query) and the
        # standalone tab still owns the free 50-per-page category browse.
        for needle in (
            "function finderBrowseNode(",
            "FINDER_BROWSE_PER_PAGE = 50",
            "DS_BROWSE_MAX_PAGE = 40",
            "setFinderBrowseOrder",
            "discoverySearchCapsule({",
            '"Fetch new releases"',
            '"Fetch older"',
            "v6-discover-toolbar",
            "v6-discover-meta",
            "v6-pagination",
            'loadFinderBrowse(true, 1, true, "update")',
            'loadFinderBrowse(true, 1, false, "older")',
            '"Fetching page 1..."',
            "Fetching page ${numberLabel(b.nextPage || 1)}...",
            "dsBrowseJump(",
            "dsBrowseAddedIds(",
            'from "./core/ds-browse.js"',
            "b.nextPage = Number(data.next_page) || 0;",
            'params.set("anchor", anchorGuid)',
            "goFinderBrowsePage",
            "goFinderBrowseFirstPage",
            "ds_page",
            "ds_order",
            "v6-badge v6-badge--new",
            'text: "New"',
            'text: "Previous"',
            'text: "Next"',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        # The browse surface borrows the Discovery toolbar shape: capsule,
        # order, Refresh (back to page 1 from the saved copy), Fetch older and
        # Fetch new releases (the only API fetches), one honest meta line, then
        # page navigation that stops at the last saved page.
        browse = self.js.split("function finderBrowseNode()", 1)[1]
        browse = browse.split("// Fase 6:", 1)[0]
        for needle in (
            "discoverySearchCapsule({",
            '"Fetch new releases"',
            '"Fetch older"',
            '"Refresh"',
            "toolbarLead(orderBar)",
            "v6-discover-meta",
            "v6-pagination",
            "Page ${numberLabel(b.page)} of ${numberLabel(totalPages)}",
            "of ${numberLabel(savedTotal)} releases",
            "const savedTotal = Math.max(Number(b.total) || 0, offset + b.items.length);",
            "const canNext = b.page < totalPages;",
            "const olderEnabled = Number(b.nextPage) > 0;",
            "Updated ${discoveryDateLabel(b.lastFetched)}",
            "Older pages fetched ${discoveryDateLabel(b.lastScanAt)}",
            "Page fetched ${discoveryDateLabel(b.pageFetchedAt)}",
            "archive window full, narrow the search",
            "stale saved copy",
            "update failed, showing saved copy",
            "more available via Fetch older",
            "markNew: freshIds.has",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, browse)
        pure = (ROOT / "static" / "ui" / "core" / "ds-browse.js").read_text(encoding="utf-8")
        for needle in (
            'action: "update-jump"',
            'action: "older-jump"',
            "export function dsBrowseJump",
            "export function dsBrowseAddedIds",
        ):
            with self.subTest(pure=needle):
                self.assertIn(needle, pure)
        self.assertIn(".v6-badge--new", self.css)
        finder = self.js.split("function renderFinder(host)", 1)[1]
        finder = finder.split("function renderFinderManualTab(", 1)[0]
        self.assertNotIn("Browse DrunkenSlug", finder)
        self.assertNotIn("setFinderBrowse", finder)
        self.assertNotIn("browseMode", self.js)
        self.assertNotIn("state.discover.drunkenslug.active", self.js)

    def test_drunkenslug_discovery_tab_is_standalone(self):
        # Merged DrunkenSlug Hub: hosts Adults Media Finder, Selected Adults
        # Media, and New Release DSG under one DrunkenSlug channel tab, while
        # keeping backwards-compatible /discover/finder|selected|drunkenslug routing.
        for needle in (
            '["drunkenslug", "DrunkenSlug"]',
            '["finder", "Adults Media Finder"]',
            '["selected", "Selected Adults Media"]',
            '["browse", "New Release DSG"]',
            "function renderDrunkenSlugHub(",
            "function renderDrunkenSlug(",
            'adultGateNode("DrunkenSlug")',
            'api("/api/discovery/drunkenslug/status")',
            "state.discover.drunkenslug",
            '"Buy/manage account \\u2197"',
            "DrunkenSlug API key status",
            "DrunkenSlug API status",
            "v6-warning-fold v6-ds-fold",
            "category XXX 6000 available",
            "limit ${numberLabel(limit)} results per request",
            "Could not read DrunkenSlug caps",
            "Sort DrunkenSlug browse results",
            'foldableInfo("API key & caps"',
            "finderBrowseNode()",
            "loadFinderBrowse(true,",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        # The tab paints inside its own hub branch and keeps its own
        # state object; there is no second browse state shared with the Finder.
        self.assertNotIn("state.discover.finder.browse", self.js)
        discover = self.js.split("function renderDiscover(host)", 1)[1]
        self.assertIn('if (d.tab === "finder" || d.tab === "selected" || d.tab === "drunkenslug") {', discover)

    def test_finder_control_panel_uses_the_discovery_toolbar(self):
        # Standard TMH hierarchy (Film & Serial / Smart Indo Finder): one glass
        # toolbar above the fold with every control, then one meta strip, then
        # the registry grid or results. No smart_prefs panel and no stacked
        # filter rows.
        finder = self.js.split("function renderFinder(host)", 1)[1]
        finder = finder.split("function renderFinderManualTab(", 1)[0]
        for needle in (
            'el("div", { class: "v6-discover-toolbar" },',
            "toolbarLead(",
            "discoverySearchCapsule({",
            'class: "v6-segmented", role: "group", "aria-label": "Content type"',
            "v6-finder-site-picker",
            "orderBar",
            'el("p", { class: "v6-discover-meta", text: metaParts.join(" \\u00B7 ") })',
            '"Update catalog for 67 sites"',
            "adultGateExitButton()",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, finder)
        self.assertNotIn("finderSmartNode", self.js)
        self.assertNotIn("Personalisasi", finder)
        self.assertNotIn("Untuk Anda", finder)
        self.assertNotIn("v6-smart-prefs", self.js)
        self.assertNotIn("v6-smart-prefs", self.css)

    def test_db_action_paths_have_routes(self):
        settings_entry = (ROOT / "static" / "ui" / "views" / "settings-entry.js").read_text(encoding="utf-8")
        paths = set(re.findall(r'runDbAction\(\s*(?:ctx\s*,\s*)?"([^"]+)"', settings_entry))
        self.assertGreaterEqual(len(paths), 5, "settings should expose backup/restore/maintenance actions")
        for path in sorted(paths):
            with self.subTest(path=path):
                self.assertIn("POST", self._allowed_methods(path))

    def test_inline_asset_links_resolve(self):
        # Direct hrefs (M3U downloads) bypass api(), so verify them separately.
        playlists_entry = (ROOT / "static" / "ui" / "views" / "playlists-entry.js").read_text(encoding="utf-8")
        for raw in set(re.findall(r'href:\s*[`"](/api/[^`"]+)[`"]', self.js + "\n" + playlists_entry)):
            path = _normalize(raw)
            with self.subTest(path=path):
                self.assertIn("GET", self._allowed_methods(path))

    def test_library_parity_controls_are_wired(self):
        self.assertIn("function qualityBucket(", self.js)
        self.assertIn("function bulkBar(", self.js)
        library_actions = (ROOT / "static" / "ui" / "views" / "library-actions.js").read_text(encoding="utf-8")
        library_components = (ROOT / "static" / "ui" / "views" / "home-library-components.js").read_text(encoding="utf-8")
        library_entry = (ROOT / "static" / "ui" / "views" / "library-entry.js").read_text(encoding="utf-8")
        library_grid = (ROOT / "static" / "ui" / "views" / "library-grid.js").read_text(encoding="utf-8")
        self.assertIn("state.library.selection", library_actions)
        self.assertIn("export function renderBulkBar(", library_actions)
        self.assertIn("export async function bulkSetWatched(", library_actions)
        self.assertIn('from "./library-actions.js"', library_entry)
        self.assertIn("export function renderLibraryFilters(", library_components)
        self.assertIn("typeof ctx.renderLibrary", library_entry)
        self.assertIn("return ctx.renderLibrary(host)", library_entry)
        self.assertIn('from "./library-grid.js"', library_entry)
        self.assertIn("renderLibraryFilters(ctx)", library_grid)
        self.assertIn("renderLibraryContent(host, libraryContext())", self.js)
        settings_entry = (ROOT / "static" / "ui" / "views" / "settings-entry.js").read_text(encoding="utf-8")
        self.assertIn("function settingsDbPanel(", settings_entry)
        self.assertIn("Local download folder (yt-dlp/aria2c)", settings_entry)
        self.assertIn('local_download_path: (s.downloadPath || "").trim()', settings_entry)
        self.assertNotIn("download_path: state.roxxy.downloadPath", self.js)

    def test_async_action_helpers_use_shared_lifecycle(self):
        # Detail-modal subtitle search and process-stage retry must go through
        # runAsyncAction() instead of manual button.disabled toggles.
        find_sub = self.js.split("async function findSubtitle(", 1)[1].split("const AUDIT_STATUS_LABEL", 1)[0]
        self.assertIn("runAsyncAction(button", find_sub)
        self.assertNotIn("button.disabled = false", find_sub)
        stage_retry = self.js.split("function runStageRetry(", 1)[1].split("function renderClassificationHistory(", 1)[0]
        self.assertIn("runAsyncAction(button", stage_retry)
        # Settings key validation uses the shared lifecycle too.
        settings_entry = (ROOT / "static" / "ui" / "views" / "settings-entry.js").read_text(encoding="utf-8")
        key_test = settings_entry.split("function keyProbeControl(", 1)[1].split("function keyTestButton(", 1)[0]
        self.assertIn("runAsyncAction(node", key_test)
        self.assertNotIn("node.disabled = true", key_test)

    def test_settings_legacy_implementation_is_gone_from_the_controller(self):
        # The live Settings view owns these helpers; a second copy in the
        # controller made edits land in the wrong file.
        self.assertIn("function settingsField(", self.js)
        self.assertIn("renderSettingsView(host, settingsContext())", self.js)
        for legacy in (
            "function keyFieldNode(",
            "function keyTestButton(",
            "function secretStatusText(",
            "function indexerHealthPanel(",
            "function settingsDbPanel(",
            "function runDbAction(",
        ):
            with self.subTest(legacy=legacy):
                self.assertNotIn(legacy, self.js)

    def test_header_groups_every_view_once(self):
        header = self.html.split("<header", 1)[1].split("</header>", 1)[0]
        nav = header.split('<nav class="v6-nav"', 1)[1].split("</nav>", 1)[0]
        views = re.findall(r'data-v6-view="([^"]+)"', nav)
        # Home, Catalog (Your videos / Series / Playlists), Discovery (Video
        # feeds / Trakt), System (Download monitor / Intelligence / Statistics),
        # Settings. Every destination appears exactly once: the phone sheet
        # reuses the same nav instead of duplicating links.
        self.assertEqual(
            views,
            [
                "home",
                "library", "yourvideos", "series", "playlists",
                "discover", "roxxy", "trakt",
                "news",
                "downloads", "intelligence", "stats",
                "settings",
            ],
        )
        self.assertEqual(set(views), NAV_VIEWS)
        self.assertEqual(len(re.findall(r'data-v6-view="([^"]+)"', header)), len(NAV_VIEWS))
        for group, panel in (("catalog", "catalog"), ("discover", "discovery"), ("news", "news"), ("system", "system")):
            with self.subTest(group=group):
                self.assertIn(f'data-nav-group="{group}"', nav)
                self.assertIn(f'id="v6-menu-{panel}" hidden', nav)
        # Top-level order: Home, Catalog, Discovery, System, Settings.
        order = (
            'data-v6-view="home"', 'data-nav-group="catalog"',
            'data-nav-group="discover"', 'data-nav-group="system"',
            'data-v6-view="settings"',
        )
        indices = [nav.index(token) for token in order]
        self.assertEqual(indices, sorted(indices))
        # The shell never depends on a sideways-scrolling rail any more.
        self.assertNotIn("overflow-x: auto", re.search(r"\.v6-nav \{([^}]*)\}", self.css).group(1))
        self.assertNotIn("initNavOverflow", self.js)

    def test_header_shell_menu_and_phone_search(self):
        self.assertIn('id="v6-more-btn"', self.html)
        self.assertIn('aria-controls="v6-nav"', self.html)
        self.assertIn('id="v6-nav"', self.html)
        self.assertIn('id="v6-menu-catalog" hidden', self.html)
        self.assertIn('data-nav-toggle', self.html)
        self.assertIn("function setHeaderMenu(", self.js)
        self.assertIn("function setNavPanel(", self.js)
        self.assertIn("function initHeaderShell(", self.js)
        self.assertIn("closeHeaderMenu();", self.js)
        self.assertIn('id="v6-search-toggle"', self.html)
        self.assertIn('id="v6-search-cancel"', self.html)
        self.assertIn('class="v6-search" role="search"', self.html)
        self.assertIn("is-searching", self.css)
        self.assertIn("is-searching", self.js)
        # Desktop: the Menu button is hidden and the pill carries the groups.
        self.assertIn(".v6-more {", self.css)
        self.assertIn("display: none;", self.css.split(".v6-more {", 1)[1].split("}", 1)[0])
        # The phone header is a single flex row; the same nav becomes a sheet
        # with every group panel expanded.
        css = self.css
        phone = css.split("@media (max-width: 640px) {", 1)[1]
        self.assertIn(".v6-header {\n    display: flex;", phone)
        self.assertIn(".v6-nav { display: none; }", phone)
        self.assertIn(".v6-header.is-menu-open .v6-nav {", phone)
        self.assertIn(".v6-header.is-menu-open .v6-menu-panel {", phone)

    def test_nav_links_are_real_urls_for_open_in_new_tab(self):
        expected = {
            "home": "/",
            "library": "/library",
            "yourvideos": "/yourvideos",
            "series": "/series",
            "discover": "/discover",
            "news": "/news",
            "trakt": "/trakt",
            "roxxy": "/feed-video",
            "playlists": "/playlists",
            "downloads": "/downloads",
            "intelligence": "/intelligence",
            "stats": "/stats",
            "settings": "/settings",
        }
        header = self.html.split("<header", 1)[1].split("</header>", 1)[0]
        nav = header.split('<nav class="v6-nav"', 1)[1].split("</nav>", 1)[0]
        # Only the dropdown triggers are buttons; every destination is an anchor
        # so middle-click / Ctrl+click opens it in a new tab.
        tags = re.findall(r'<(\w+)\b[^>]*data-v6-view="[^"]+"[^>]*>', header)
        self.assertEqual(set(tags), {"a"}, "navigation must stay real anchors, not buttons")
        self.assertIn('aria-controls="v6-menu-catalog"', nav)
        for view, path in expected.items():
            with self.subTest(view=view):
                tag = re.search(rf'<a\b[^>]*data-v6-view="{view}"[^>]*>', header)
                self.assertIsNotNone(tag)
                self.assertIn(f'href="{path}"', tag.group(0))
        block = self.js.split("const VIEW_ROUTES = Object.freeze({", 1)[1].split("});", 1)[0]
        pairs = dict(re.findall(r'(\w+): "([^"]*)"', block))
        self.assertEqual(pairs, expected)
        self.assertIn('window.addEventListener("popstate"', self.js)
        self.assertIn("history[method]", self.js)
        self.assertIn("function routeFromLocation(", self.js)

    def test_view_paths_serve_the_spa_shell(self):
        client = tbh.app.test_client()
        for path in (
            "/", "/gui-v6", "/library", "/yourvideos", "/series", "/discover",
            "/discover/mainstream", "/discover/selected", "/discover/drunkenslug",
            "/news", "/news/general", "/news/adult",
            "/trakt", "/feed-video", "/playlists", "/downloads", "/intelligence",
            "/stats", "/settings",
        ):
            with self.subTest(path=path):
                response = client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertIn('id="v6-main"', response.get_data(as_text=True))
        for path in ("/library/unknown-extra", "/discover/not-a-tab", "/not-a-view"):
            with self.subTest(path=path):
                self.assertEqual(client.get(path).status_code, 404)

    def test_js_declares_and_renders_every_view(self):
        views_block = self.js.split("const VIEWS = new Set([", 1)[1].split("]);", 1)[0]
        declared = set(re.findall(r'"([a-z]+)"', views_block))
        self.assertEqual(declared, EXPECTED_VIEWS)
        for view, fn in VIEW_RENDERERS.items():
            with self.subTest(view=view):
                self.assertIn(f"function {fn}(", self.js)
                self.assertIn(f'state.view === "{view}"', self.js)

    def test_shell_assets_and_task_chip(self):
        self.assertIn("gui-v6.css", self.html)
        self.assertIn("gui-v6-entry.js", self.html)
        self.assertIn('id="v6-task-chip"', self.html)
        self.assertIn('id="v6-main"', self.html)
        self.assertIn('id="v6-search-input"', self.html)

    def test_gui_v6_migration_entry_and_domains(self):
        entry = (ROOT / "static" / "ui" / "gui-v6-entry.js").read_text(encoding="utf-8")
        domains = (ROOT / "static" / "ui" / "core" / "v6-domains.js").read_text(encoding="utf-8")
        # Only the state domain keeps a shared core module; api/modal/task/
        # playback were collapsed inline into gui-v6.js during Fase 9 and have
        # no separate module file.
        domain_modules = {
            "state": "state.js",
            "library": "library-entry.js",
            "discovery": "discover-entry.js",
            "settings": "settings-entry.js",
            "downloads": "downloads-entry.js",
            "trakt": "trakt-entry.js",
            "home": "home-entry.js",
            "roxxy": "roxxy-native-entry.js",
        }
        core_dir = ROOT / "static" / "ui" / "core"
        views_dir = ROOT / "static" / "ui" / "views"
        for domain, filename in domain_modules.items():
            with self.subTest(domain=domain):
                path = (core_dir if filename.endswith(".js") and domain not in {"library", "discovery", "settings", "downloads", "trakt", "home", "roxxy"} else views_dir) / filename
                self.assertTrue(path.is_file(), f"missing native GUI v6 domain module: {path}")
                self.assertIn(f'"{domain}"', domains)
        downloads_entry = (ROOT / "static" / "ui" / "views" / "downloads-entry.js").read_text(encoding="utf-8")
        settings_entry = (ROOT / "static" / "ui" / "views" / "settings-entry.js").read_text(encoding="utf-8")
        intelligence_entry = (ROOT / "static" / "ui" / "views" / "intelligence-entry.js").read_text(encoding="utf-8")
        stats_entry = (ROOT / "static" / "ui" / "views" / "stats-entry.js").read_text(encoding="utf-8")
        playlists_entry = (ROOT / "static" / "ui" / "views" / "playlists-entry.js").read_text(encoding="utf-8")
        series_entry = (ROOT / "static" / "ui" / "views" / "series-entry.js").read_text(encoding="utf-8")
        library_entry = (ROOT / "static" / "ui" / "views" / "library-entry.js").read_text(encoding="utf-8")
        trakt_entry = (ROOT / "static" / "ui" / "views" / "trakt-entry.js").read_text(encoding="utf-8")
        home_entry = (ROOT / "static" / "ui" / "views" / "home-entry.js").read_text(encoding="utf-8")
        self.assertNotIn("entry placeholder", entry)
        self.assertIn("loadGuiV6Fallback", entry)
        self.assertIn("gui-v6.js", entry)
        for domain in ("state", "api", "modal", "task", "playback", "library", "discovery", "settings", "downloads"):
            with self.subTest(domain=domain):
                self.assertIn(f'"{domain}"', domains)
        self.assertIn('"library"', domains)
        # Migration registry must include current native entries, including Roxxy.
        for view in ("trakt", "home", "roxxy"):
            with self.subTest(view=view):
                self.assertIn(f'"{view}"', domains)
        self.assertIn("export const TRAKT_VIEW", trakt_entry)
        self.assertIn("export function renderTraktView(", trakt_entry)
        self.assertIn("export function cancelTraktRequests(", trakt_entry)
        self.assertIn("new AbortController()", trakt_entry)
        self.assertIn("signal: controller.signal", trakt_entry)
        self.assertIn("statusController", trakt_entry)
        self.assertIn("Could not load list items", trakt_entry)
        self.assertIn("() => load(true)", trakt_entry)
        self.assertIn('busyText: "Loading..."', trakt_entry)
        self.assertIn("/api/trakt/search?", trakt_entry)
        self.assertIn("/api/trakt/sync", trakt_entry)
        # #24 + Fase 4 Slice 5: the Trakt surface is one language (English
        # sentence case). The hero, the two sync buttons and the feed tabs are
        # translated together, and each sync label states its direction.
        self.assertIn('text: "Sync watched"', trakt_entry)
        self.assertIn('text: "Two-way sync"', trakt_entry)
        self.assertIn('text: "Your watch world"', trakt_entry)
        self.assertNotIn("Your watch universe", trakt_entry)
        for legacy in ("Recommended", "Liked Lists", "CINEMA DASHBOARD"):
            with self.subTest(legacy=legacy):
                self.assertNotIn(legacy, trakt_entry)
        for legacy in ("Sinkronkan", "Dunia tontonanmu", "Daftar disukai", "Rekomendasi", "Memuat feed"):
            with self.subTest(legacy_id=legacy):
                self.assertNotIn(legacy, trakt_entry)
        self.assertIn("v6-trakt-summary", trakt_entry)
        self.assertIn('role: "tab"', trakt_entry)
        self.assertNotIn("v6-trakt-feedbar", trakt_entry)
        self.assertIn("v6-trakt-search__row", self.css)
        self.assertIn("display: block", self.css)
        self.assertIn("grid-template-columns: minmax(0, 1fr) 104px 76px", self.css)
        self.assertIn("@media (max-width: 520px)", self.css)
        # #31: seven columns at 1440 squeezed titles to `The Hunger Games:.`.
        # Trakt posters sit on their own ladder (six columns, >=186px) with a
        # two-line clamped title of fixed height, and two columns on a phone.
        self.assertEqual(3, trakt_entry.count("v6-grid v6-grid--trakt"))
        trakt_grid = self.css.split(".v6-grid--trakt {", 1)[1].split("}", 1)[0]
        self.assertIn("minmax(186px, 1fr)", trakt_grid)
        self.assertIn("grid-auto-rows: 1fr;", trakt_grid)
        trakt_title = self.css.split(".v6-grid--trakt .v6-card__title {", 1)[1].split("}", 1)[0]
        self.assertIn("-webkit-line-clamp: 2;", trakt_title)
        self.assertIn("min-height: calc(2 * var(--v6-leading-snug) * 1em);", trakt_title)
        self.assertIn(
            "@media (max-width: 719px) {\n  .v6-grid--trakt { grid-template-columns: repeat(2, minmax(0, 1fr)); }\n}",
            self.css,
        )
        self.assertIn("export const HOME_VIEW", home_entry)
        self.assertIn("export function renderHomeView(", home_entry)
        self.assertIn("export function renderLibraryView(", library_entry)
        self.assertIn("ctx.renderLibrary(host)", library_entry)
        self.assertIn("renderHomeView(host, homeContext())", self.js)
        self.assertIn("renderLibraryView(host, libraryContext())", self.js)
        self.assertIn("function homeContext()", self.js)
        self.assertIn("function libraryContext()", self.js)
        self.assertIn("renderLibrary(host)", self.js)
        self.assertIn("renderRoxxyView(host, roxxyContext())", self.js)
        self.assertIn("export function renderSeriesView(", series_entry)
        self.assertIn("export async function openSeriesDetailView(", series_entry)
        self.assertIn("renderSeriesView(host, seriesContext())", self.js)
        self.assertIn("{ busyText: \"Checking...\" }", series_entry)
        self.assertIn("{ busyText: \"Marking...\" }", series_entry)
        self.assertIn("export async function loadDownloadsView(", downloads_entry)
        self.assertIn("export function renderDownloadsView(", downloads_entry)
        self.assertIn("runAsyncAction", downloads_entry)
        self.assertIn("stageChips(task.stages)", downloads_entry)
        # F16: one launcher per task. The header no longer repeats Enrich and
        # Fetch Subtitles beside the task grid under different labels.
        self.assertIn('text: "Refresh", onclick: () => loadDownloads()', downloads_entry)
        self.assertNotIn("Enrich Meta (massal)", downloads_entry)
        self.assertNotIn("Fetch Subtitles (massal)", downloads_entry)
        for label in ('import: "Import"', 'classification: "Category"', 'skipped: "Skipped"', 'queued: "Queued"'):
            with self.subTest(label=label):
                self.assertIn(label, self.js)
        self.assertIn("renderDownloadsView(host, downloadsContext())", self.js)
        self.assertIn("export async function loadSettingsView(", settings_entry)
        self.assertIn("export async function saveSettingsView(", settings_entry)
        self.assertIn("export function renderSettingsView(", settings_entry)
        self.assertIn("renderSettingsView(host, settingsContext())", self.js)
        self.assertIn("export async function loadIntelligenceView(", intelligence_entry)
        self.assertIn("export function renderIntelligenceView(", intelligence_entry)
        self.assertIn("renderIntelligenceView(host, intelligenceContext())", self.js)
        self.assertIn("export function renderStatsView(", stats_entry)
        self.assertIn("renderStatsView(host, statsContext())", self.js)
        self.assertIn("export function renderPlaylistsView(", playlists_entry)
        self.assertIn("renderPlaylistsView(host, playlistsContext())", self.js)
        self.assertIn('document.readyState === "loading"', self.js)

    def test_native_domain_modules_cover_every_migrated_view(self):
        domains = (ROOT / "static" / "ui" / "core" / "v6-domains.js").read_text(encoding="utf-8")
        view_files = {
            "home": "home-entry.js", "library": "library-entry.js",
            "yourvideos": None, "discover": "discover-entry.js",
            "news": "news-entry.js",
            "trakt": "trakt-entry.js", "series": "series-entry.js",
            "roxxy": "roxxy-native-entry.js", "playlists": "playlists-entry.js",
            "downloads": "downloads-entry.js", "intelligence": "intelligence-entry.js",
            "stats": "stats-entry.js", "settings": "settings-entry.js",
        }
        migrated = re.search(r"migrated:\s*\[([^]]+)\]", domains).group(1)
        migrated = set(re.findall(r'"([^"]+)"', migrated))
        self.assertTrue(migrated.issubset(EXPECTED_VIEWS - {"yourvideos"}))
        self.assertEqual(migrated | {"discover", "home", "library", "roxxy"}, EXPECTED_VIEWS - {"yourvideos"})
        for view, filename in view_files.items():
            if filename is None:
                continue
            with self.subTest(view=view):
                source = (ROOT / "static" / "ui" / "views" / filename).read_text(encoding="utf-8")
                self.assertRegex(source, r"export (?:const|function)")
                expected_status = "native" if view in {"discover", "home", "library", "roxxy"} else "migrated"
                self.assertRegex(source, rf"status:\s*['\"]{expected_status}['\"]")
                self.assertNotIn("<iframe", source.lower())

    def test_native_entry_keeps_fallback_and_discovery_has_no_legacy_bridge(self):
        entry = (ROOT / "static" / "ui" / "gui-v6-entry.js").read_text(encoding="utf-8")
        discover = (ROOT / "static" / "ui" / "views" / "discover-entry.js").read_text(encoding="utf-8")
        self.assertIn("loadGuiV6Fallback", entry)
        self.assertIn("dataset.appVersion", entry)
        self.assertIn("`/static/ui/gui-v6.js${", entry)
        # Never bake a fake version like "fallback": any ?v= URL is cached
        # immutable for a year, which would pin browsers to a stale controller.
        self.assertNotIn('|| "fallback"', entry)
        self.assertNotIn("renderLegacy", discover)
        self.assertNotIn("legacy", discover.lower())
        self.assertNotIn("<iframe", discover.lower())

    def test_home_composition_is_compact_and_actionable(self):
        home_components = (ROOT / "static" / "ui" / "views" / "home-library-components.js").read_text(encoding="utf-8")
        for needle in (
            'text: "Explore your catalog"',
            'class: "v6-home-statstrip"',
            'class: "v6-cat-card"',
            'class: "v6-chip v6-chip--stat"',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, home_components)
        for gone in (
            "function homeStatTile(",
            "function quickTileNode(",
            "v6-quick-grid",
            'class: "v6-home-stats"',
        ):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, self.js)
        home_entry = (ROOT / "static" / "ui" / "views" / "home-entry.js").read_text(encoding="utf-8")
        # Personalized shelves precede the local profile and explore panel.
        funnel = home_entry.split("function renderViewing(ctx,host)", 1)[1]
        order = [
            'add("resume","Continue watching"',
            'shelf(ctx,"tonight"',
            'shelf(ctx,"saved"',
            'add("recent","Recently added"',
            'add("rated","Your highest ratings"',
            "renderHomeTop10(ctx)",
            "renderTasteProfile(ctx)",
            "renderSmartHome(ctx)",
            "renderHomeExplore(ctx)",
        ]
        positions = [funnel.index(token) for token in order]
        self.assertEqual(positions, sorted(positions), "home sections must keep this funnel order")
        # No per-category rail loop on home any more.
        self.assertNotIn("for (const category of categoryOrder)", home_entry)
        self.assertNotIn('homeRail("Belum Ditonton"', home_entry)
        for css_rule in (".v6-home-statstrip", ".v6-home-catgrid", ".v6-cat-card", ".v6-chip--stat"):
            with self.subTest(css_rule=css_rule):
                self.assertIn(css_rule, self.css)
        self.assertNotIn(".v6-quick", self.css)

    def test_home_renders_the_local_taste_profile_panel(self):
        # Film Filters Fase 5: the on-demand taste profile now has a compact
        # Home panel, so the For You rails have a visible explanation.
        for needle in (
            'taste: { loading: false, loaded: false, error: "", profile: null, controller: null }',
            "async function loadTasteProfile(force) {",
            '"/api/recommendations/taste-profile"',
            'if (view === "home" && previousView !== "home" && state.taste.loaded) {',
            "loadTasteProfile, runAsyncAction",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        home_entry = (ROOT / "static" / "ui" / "views" / "home-entry.js").read_text(encoding="utf-8")
        for needle in (
            "renderTasteProfile",
            "loadTasteProfile",
            "appendAll(host, renderTasteProfile(ctx));",
            "if (!state.taste.loaded && !state.taste.loading) loadTasteProfile();",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, home_entry)
        home_rails = (ROOT / "static" / "ui" / "views" / "home-rails.js").read_text(encoding="utf-8")
        for needle in (
            "export function renderTasteProfile(",
            'text: "Your taste"',
            'text: "Local taste profile"',
            '"Top genres"',
            '"Top directors"',
            '"Top cast"',
            '"Favorite categories"',
            "Taste profile could not load",
            "Loading taste profile...",
            '"Open library"',
            "taste.controller.abort();",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, home_rails)
        for css_rule in (
            ".v6-taste",
            ".v6-taste__panel",
            ".v6-taste__summary",
            ".v6-taste__groups",
            ".v6-taste__chip",
            ".v6-taste__chip-count",
        ):
            with self.subTest(css_rule=css_rule):
                self.assertIn(css_rule, self.css)

    def test_home_taste_panel_shows_basis_facts_and_links_to_library(self):
        # The compact Home strip grew basis facts and clickable genre,
        # category, director, and cast chips.
        home_rails = (ROOT / "static" / "ui" / "views" / "home-rails.js").read_text(encoding="utf-8")
        taste_panel = (ROOT / "static" / "ui" / "views" / "taste-panel.js").read_text(encoding="utf-8")
        for needle in (
            'from "./taste-panel.js"',
            "tasteFactsNode(ctx, profile)",
            "onSelect: showGenre",
            "onSelect: showCategory",
            "onSelect: showDirector",
            "onSelect: showCast",
            'tasteLibraryLink(goLibrary, "genre", entry)',
            'tasteLibraryLink(goLibrary, "category", entry)',
            'tasteLibraryLink(goLibrary, "director", entry)',
            'tasteLibraryLink(goLibrary, "cast", entry)',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, home_rails)
        for needle in (
            "export function tasteRuntimeLabel(",
            "export function tasteFactsNode(",
            'class: "v6-taste__facts"',
            '"typical runtime"',
            "export function tasteChipsNode(",
            "v6-taste__chip v6-taste__chip--link",
            '"aria-label": `Show ${name} in Library`',
            "export function tasteBarsNode(",
            "v6-taste__bar-fill",
            "export function tasteLibraryLink(",
            'goLibrary({ cat: entry.id, filters: { genre: "", director: "", cast: "" } })',
            'goLibrary({ cat: "all", filters: { genre: name, director: "", cast: "" } })',
            'goLibrary({ cat: "all", filters: { genre: "", director: name, cast: "" } })',
            'goLibrary({ cat: "all", filters: { genre: "", cast: name, director: "" } })',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, taste_panel)
        for css_rule in (
            ".v6-taste__facts",
            ".v6-taste__fact",
            ".v6-taste__chip--link",
            ".v6-taste__bars",
            ".v6-taste__bar-track",
            ".v6-taste__bar-fill",
        ):
            with self.subTest(css_rule=css_rule):
                self.assertIn(css_rule, self.css)

    def test_library_filters_rows_by_genre_and_removes_the_chip(self):
        # Taste chips deep-link with one exact genre; the Library select and a
        # removable active chip keep that filter visible and reversible.
        for needle in (
            'genre: "", director: "", cast: "",',
            "const wanted = String(f.genre).trim().toLowerCase();",
            'genres.some((genre) => String(genre || "").trim().toLowerCase() === wanted)',
            '|| (f.genre && f.genre !== "all")',
            "function libraryCastNames(item)",
            "if (f.director) {",
            'if (wanted && !String(item.director || "").toLowerCase().includes(wanted)) return false;',
            "if (wanted && !libraryCastNames(item).some((name) => name.toLowerCase().includes(wanted))) return false;",
            'Boolean(String(f.director || "").trim())',
            'Boolean(String(f.cast || "").trim())',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        components = (ROOT / "static" / "ui" / "views" / "home-library-components.js").read_text(encoding="utf-8")
        for needle in (
            "const genreOptions = [[\"\", \"All genres\"], ...genreNames.map((name) => [name, name])];",
            "const textFilter = (key, label, placeholder) => filterField(label, el(\"input\", {",
            'filterField("Genre", selectInput(genreOptions, f.genre || "", (v) => update({ genre: v }), "Filter genre"))',
            'textFilter("director", "Director", "Any director"),',
            'textFilter("cast", "Cast", "Any cast")',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, components)
        grid = (ROOT / "static" / "ui" / "views" / "library-grid.js").read_text(encoding="utf-8")
        for needle in (
            'const activeGenre = String(state.library.filters.genre || "").trim();',
            "text: `Genre: ${activeGenre} ×`",
            '"aria-label": `Clear genre filter ${activeGenre}`',
            'state.library.filters.genre = "";',
            'for (const [key, label] of [["director", "Director"], ["cast", "Cast"]]) {',
            "text: `${label}: ${activePerson} ×`,",
            '"aria-label": `Clear ${label.toLowerCase()} filter ${activePerson}`',
            'state.library.filters[key] = "";',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, grid)

    def test_library_person_filters_suggest_catalog_names(self):
        # Director/cast stay free text, but a native datalist offers the unique
        # names from /api/media/facets so the whole catalog is covered without
        # paging every row into the browser; the names are ranked by title count
        # so recurring people lead long lists and carry that count in the option
        # label, the fetch is capped to the most frequent names, the active
        # filter value is always suggested, the loaded rows are the first-paint
        # fallback, and the fetch is cached per category.
        components = (
            ROOT / "static" / "ui" / "views" / "home-library-components.js"
        ).read_text(encoding="utf-8")
        for needle in (
            "export function libraryPeopleEntries(items, key, category) {",
            "export function libraryPeopleNames(items, key, category) {",
            "for (const source of [item.cast, item.actresses]) {",
            'if (category && category !== "all" && item.content_category !== category) continue;',
            "function rankPeople(people) {",
            ".sort((a, b) => (b.count - a.count) || a.name.localeCompare(b.name))",
            "const rowSeen = new Set();",
            "if (seen) seen.count = Math.max(seen.count, count);",
            "export function peopleFacetEntries(people, key) {",
            "export function peopleFacetNames(people, key) {",
            "export function peopleOptionLabel(entry) {",
            "return Number.isFinite(count) && count > 1 ? `${name} (${count})` : name;",
            "export function withActivePerson(entries, active) {",
            "return [...list, { name, count: 0 }];",
            "const { state, el, filterField, selectInput, render, api } = ctx;",
            "if (!state.library.peopleFacets || state.library.peopleFacetTotal !== cacheTotal) {",
            "state.library.peopleFacets = {};",
            "const facetKey = state.cat || \"all\";",
            "const entries = facet",
            "? peopleFacetEntries(facet, key)",
            ": libraryPeopleEntries(state.items, key, state.cat);",
            "return withActivePerson(entries, f[key]);",
            'director: el("datalist", { id: "v6-director-options" }),',
            'cast: el("datalist", { id: "v6-cast-options" }),',
            "list.replaceChildren(...peopleOptions(key).map((entry) => el(\"option\", {",
            "value: entry.name,",
            "label: peopleOptionLabel(entry),",
            'fillPeopleList(document.getElementById("v6-director-options"), "director");',
            'fillPeopleList(document.getElementById("v6-cast-options"), "cast");',
            'list: `v6-${key}-options`,',
            'autocomplete: "off",',
            "const PEOPLE_FACET_LIMIT = 100;",
            "const query = new URLSearchParams({",
            'people: "1",',
            "limit: String(PEOPLE_FACET_LIMIT),",
            'if (facetKey !== "all") query.set("category", facetKey);',
            "const request = api(`/api/media/facets?${query.toString()}`)",
            "if (state.library.peopleFacets !== peopleCache) return;",
            "peopleCache[facetKey] = {",
            'if (state.view === "library" && state.cat === facetKey) refreshPeopleLists();',
            "PEOPLE_FACET_REQUESTS.has(place)",
            "PEOPLE_FACET_REQUESTS.set(place, request);",
            "panel.append(peopleLists.director, peopleLists.cast);",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, components)
        # Suggestions no longer need to drain the full catalog while typing.
        self.assertNotIn("drainPeopleCatalog", components)
        self.assertNotIn("ensureFullCatalog", components)
        # The module still receives the full-catalog drainer for filter results.
        self.assertIn("ensureFullCatalog, runTask,", self.js)

    def test_library_filter_hash_survives_reload_and_back_returns_to_origin(self):
        # Deep-linked genre/director/cast live in the hash next to the real
        # /library path, so a reload restores the slice and Back returns to the
        # taste panel that opened it instead of walking through filter edits.
        for needle in (
            'const LIBRARY_HASH_KEYS = ["genre", "director", "cast"];',
            "function libraryFiltersFromHash(hash) {",
            "function libraryFilterHash() {",
            "function applyLibraryFilterHash(filters) {",
            "function syncLibraryFilterHash() {",
            'if (!raw || raw.startsWith("/")) return {};',
            'filters: view === "library" ? libraryFiltersFromHash(location.hash) : {},',
            "const target = pathForView(view, tab) + hash;",
            'history.replaceState({ view: "library", tab: "" }, "", target);',
            'syncRoute("library", "", "push");',
            'if (state.view === "library") applyLibraryFilterHash(initialRoute.filters);',
            'if (route.view === "library") applyLibraryFilterHash(route.filters);',
            "syncLibraryFilterHash();",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        # Filter edits replace, deep links push: Back must not walk the edits.
        self.assertNotIn('history.replaceState(null, "", "#/library")', self.js)

    def test_drunkenslug_browse_hash_keeps_page_and_sort_without_the_keyword(self):
        # The DrunkenSlug tab stores only the page and sort in the hash, so a
        # reload or Back restores the same slice while a keyword never lands
        # in the URL.
        for needle in (
            "const DS_BROWSE_MAX_PAGE = 40;",
            "function discoverDsRouteFromHash(hash) {",
            "function discoverDsHash(view, tab) {",
            "function applyDiscoverDsRoute(route) {",
            "function syncDiscoverDsHash() {",
            'params.set("ds_order", b.order)',
            'params.set("ds_page", String(Math.min(Number(b.page), DS_BROWSE_MAX_PAGE)))',
            'if (state.discover.tab === "drunkenslug") applyDiscoverDsRoute(initialRoute.ds);',
            'if (state.discover.tab === "drunkenslug") applyDiscoverDsRoute(route.ds);',
            'syncRoute("discover", "drunkenslug", "replace");',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        ds_hash = self.js.split("function discoverDsHash(view, tab) {", 1)[1]
        ds_hash = ds_hash.split("function syncDiscoverDsHash()", 1)[0]
        self.assertNotIn('params.set("q"', ds_hash)
        self.assertNotIn('params.set("ds_q"', ds_hash)

    def test_intelligence_shows_the_full_taste_profile(self):
        for needle in (
            "loadTasteProfile, goLibrary",
            'if (state.view === "home" || state.view === "intelligence") render();',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        entry = (ROOT / "static" / "ui" / "views" / "intelligence-entry.js").read_text(encoding="utf-8")
        for needle in (
            'from "./taste-panel.js"',
            'panel(\n    "Your taste",',
            'tasteBarsNode(ctx, "Rating mix", tasteProfile.rating_bands',
            'tasteBarsNode(ctx, "Top genres", tasteProfile.top_genres',
            'tasteBarsNode(ctx, "Top directors", tasteProfile.top_directors',
            'tasteChipsNode(ctx, "Top cast", tasteProfile.top_cast',
            'tasteChipsNode(ctx, "Favorite categories", tasteProfile.favorite_categories',
            "onSelect: showDirector",
            "onSelect: showCast",
            "tasteFactsNode(ctx, tasteProfile)",
            "loadTasteProfile();",
            "Loading taste profile...",
            "Taste profile could not load:",
            'tasteLibraryLink(goLibrary, "genre", entry)',
            'tasteLibraryLink(goLibrary, "director", entry)',
            'tasteLibraryLink(goLibrary, "cast", entry)',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, entry)
        for css_rule in (".v6-taste__bars", ".v6-taste__bar-head", ".v6-taste__body"):
            with self.subTest(css_rule=css_rule):
                self.assertIn(css_rule, self.css)

    def test_design_system_is_prime_cyan_and_centred(self):
        # One accent family (Prime Cyan) and one type stack, so the shell does
        # not drift back to the old rose palette or the OS default font.
        for token in (
            "--v6-accent: #00a8e1;",
            "--v6-accent-strong: #22c3f5;",
            "--v6-font:",
            "--v6-font-mono:",
            "--v6-shadow-accent:",
        ):
            with self.subTest(token=token):
                self.assertIn(token, self.css)
        # The retired rose accent must not survive anywhere in the stylesheet.
        for dead in ("#e11d48", "225, 29, 72", "#fda4af", "#ff002d"):
            with self.subTest(dead=dead):
                self.assertNotIn(dead, self.css)
        # Body typography is driven by the token, not a bare system stack.
        body_rule = re.search(r"html, body\.v6-body \{([^}]*)\}", self.css)
        self.assertIsNotNone(body_rule)
        self.assertIn("font-family: var(--v6-font)", body_rule.group(1))
        # The header is a three-cell grid (brand | nav | tools); the nav sits in
        # the flexible middle cell so it stays balanced instead of drifting.
        header_rule = re.search(r"\.v6-header \{([^}]*)\}", self.css)
        self.assertIsNotNone(header_rule)
        self.assertIn(
            "grid-template-columns: auto minmax(0, 1fr) auto",
            header_rule.group(1),
        )
        nav_rule = re.search(r"\.v6-nav \{([^}]*)\}", self.css)
        self.assertIsNotNone(nav_rule)
        self.assertIn("justify-self: center", nav_rule.group(1))
        self.assertNotIn("position: absolute", nav_rule.group(1))
        self.assertNotIn("translateX(-50%)", nav_rule.group(1))
        # The rail is an overflow-x scroller, so the centring must be "safe":
        # plain flex centring puts the leading tabs in negative scroll space
        # where no scrollLeft can reach them and the first links stop working.
        self.assertIn("justify-content: safe center", nav_rule.group(1))

    def test_dashboard_views_are_single_screen_and_keys_link_to_docs(self):
        # Unduhan, Intelligence, and Pengaturan share one 3-column dashboard
        # so the operational data fits without a long page scroll.
        for helper in (
            "function dashHead(",
            "function dashGrid(",
            "function dashCol(",
            "function dashWrap(",
            "function miniStat(",
            "function miniStats(",
        ):
            with self.subTest(helper=helper):
                self.assertIn(helper, self.js)
        downloads_entry = (ROOT / "static" / "ui" / "views" / "downloads-entry.js").read_text(encoding="utf-8")
        settings_entry = (ROOT / "static" / "ui" / "views" / "settings-entry.js").read_text(encoding="utf-8")
        intelligence_entry = (ROOT / "static" / "ui" / "views" / "intelligence-entry.js").read_text(encoding="utf-8")
        for view in ("renderDownloads", "renderIntelligence", "renderSettings"):
            with self.subTest(view=view):
                if view == "renderDownloads":
                    block = downloads_entry.split("export function renderDownloadsView(host, ctx)", 1)[1]
                elif view == "renderSettings":
                    block = settings_entry.split("export function renderSettingsView(host, ctx)", 1)[1]
                elif view == "renderIntelligence":
                    block = intelligence_entry.split("export function renderIntelligenceView(host, ctx)", 1)[1]
                else:
                    block = self.js.split("function %s(host)" % view, 1)[1].split(
                        "/* -------------------------------", 1
                    )[0]
                self.assertIn("dashWrap(", block, "%s must use the dash layout" % view)
                self.assertIn("dashGrid(", block)
        for rule in (".v6-dash {", ".v6-dash__grid", ".v6-dash__col", ".v6-mini-stat"):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.css)
        # Each API key surfaces the official page where it is generated, and
        # every external link opens in a new tab with a safe rel.
        for url in (
            "https://torbox.app/settings?section=account",
            "https://www.themoviedb.org/settings/api",
            "https://theporndb.net/user/api-tokens",
        ):
            with self.subTest(url=url):
                self.assertIn(url, self.js)
        self.assertIn("function keyFieldNode(", settings_entry)
        self.assertIn('target: "_blank"', self.js + "\n" + settings_entry)
        self.assertIn('rel: "noopener noreferrer"', self.js + "\n" + settings_entry)

    def test_detail_modal_is_wide_with_two_column_toolbox(self):
        # The media detail dialog used to be 860px wide with the nine curation
        # panels stacked in one column, so the plot and actions were several
        # scrolls down. Detail bodies now get a wide shell and the panels share
        # a two-column grid.
        self.assertIn("function isDetailBody(", self.js)
        self.assertIn('"v6-modal v6-modal--wide"', self.js)
        self.assertIn('class:"v6-modal__detail film-sheet"', self.js)
        self.assertIn('class:"film-availability"', self.js)
        self.assertIn(".v6-modal--wide {", self.css)
        self.assertIn("width: min(1340px, 100%);", self.css)
        tools = re.search(r"\.v6-detail-tools \{([^}]*)\}", self.css)
        self.assertIsNotNone(tools)
        self.assertIn("grid-template-columns: repeat(2, minmax(0, 1fr));", tools.group(1))
        self.assertIn(".v6-detail-tools > .v6-tool--wide { grid-column: 1 / -1; }", self.css)
        # The wide shell must collapse back to one column on narrow screens.
        # minmax(0, 1fr), not 1fr: a bare 1fr column refuses to shrink below the
        # min-content of a long release name or a cast row, which made the sheet
        # scroll sideways on a phone.
        narrow = re.search(r"@media \(max-width: 780px\) \{(.*?)\n\}", self.css, re.S)
        self.assertIsNotNone(narrow)
        self.assertIn(".v6-detail-tools { grid-template-columns: minmax(0, 1fr); }", narrow.group(1))
        self.assertIn(".v6-modal__detail { grid-template-columns: minmax(0, 1fr); }", narrow.group(1))
        self.assertIn(".v6-detail__head { grid-template-columns: minmax(0, 1fr); }", narrow.group(1))

    def test_dashboard_scrolls_instead_of_clipping(self):
        # The dashboard used to lock its height to the viewport with
        # `overflow: hidden`, so content taller than the screen was clipped and
        # the page had no scrollbar. It now caps height but scrolls.
        dash = re.search(r"\.v6-dash \{([^}]*)\}", self.css)
        self.assertIsNotNone(dash)
        body = dash.group(1)
        self.assertIn("max-height: calc(100dvh", body)
        self.assertIn("overflow-y: auto;", body)
        self.assertNotIn("overflow: hidden;", body)
        self.assertIsNone(re.search(r"(?<!max-)height: calc\(100dvh", body))

    def test_back_to_top_affordance(self):
        self.assertIn("function initBackToTop(", self.js)
        self.assertIn('class: "v6-to-top"', self.js)
        self.assertIn('"aria-label": "Back to top"', self.js)
        self.assertIn("initBackToTop();", self.js)
        self.assertIn(".v6-to-top {", self.css)
        self.assertIn(".v6-to-top.is-visible", self.css)

    def test_downloads_task_buttons_keep_their_labels(self):
        # Eight task launchers in one nowrap chip row shrank to 40px each at
        # 390 and overprinted their labels. They now wrap as a two-column grid.
        downloads_entry = (ROOT / "static" / "ui" / "views" / "downloads-entry.js").read_text(encoding="utf-8")
        self.assertIn('class: "v6-chips v6-chips--tasks"', downloads_entry)
        self.assertIn(".v6-chips > .v6-btn {", self.css)
        self.assertIn(".v6-chips--tasks {", self.css)
        task_block = re.search(r"\.v6-chips--tasks \{([^}]*)\}", self.css)
        self.assertIsNotNone(task_block)
        self.assertIn("grid-template-columns: repeat(2, minmax(0, 1fr));", task_block.group(1))
        for label in ("Reclassify pending", "Sync DrunkenSlug catalog", "Search subtitles"):
            with self.subTest(label=label):
                self.assertIn(label, self.js)

    def test_discover_search_debounces_with_a_live_region(self):
        self.assertIn("const DISCOVER_SEARCH_DEBOUNCE_MS = 320;", self.js)
        self.assertIn("let discoverSearchTimer = 0;", self.js)
        self.assertIn("function cancelDiscoverSearch()", self.js)
        self.assertIn("function announceDiscover(message)", self.js)
        self.assertIn('class: "v6-sr-only", role: "status", "aria-live": "polite", "aria-atomic": "true"', self.js)
        self.assertIn('search.form.classList.toggle("is-pending", pending);', self.js)
        self.assertIn('announceDiscover(metaText);', self.js)
        self.assertIn(".v6-sr-only {", self.css)
        self.assertIn(".v6-discover-search.is-pending {", self.css)

    def test_clamped_chip_wall_fits_touch_rows(self):
        self.assertIn("max-height: 66px;", self.css)
        self.assertIn(".v6-chips--clamp {", self.css)
        self.assertIn("max-height: 86px;", self.css)

    def test_desktop_has_one_scroll_owner(self):
        rule = re.search(
            r"@media \(min-width: 1100px\) \{\s*\.v6-dash \{([^}]*)\}",
            self.css,
        )
        self.assertIsNotNone(rule)
        self.assertIn("max-height: none;", rule.group(1))
        self.assertIn("overflow: visible;", rule.group(1))

    def test_hero_dots_have_a_desktop_hit_area(self):
        dot = re.search(r"\.v6-hcar__dot \{([^}]*)\}", self.css)
        self.assertIsNotNone(dot)
        self.assertIn("height: 32px;", dot.group(1))
        self.assertIn("background: transparent;", dot.group(1))
        bar = re.search(r"\.v6-hcar__dot::before \{([^}]*)\}", self.css)
        self.assertIsNotNone(bar)
        self.assertIn("height: 4px;", bar.group(1))
        hero = (ROOT / "static" / "ui" / "views" / "home-hero.js").read_text(encoding="utf-8")
        self.assertIn('role: "group", "aria-label": "Choose slide"', hero)
        self.assertNotIn('role: "tab"', hero)
        self.assertIn('dot.removeAttribute("aria-current")', hero)

    def test_settings_help_targets_are_not_23px_tall(self):
        link = re.search(r"\.v6-key-link \{([^}]*)\}", self.css)
        self.assertIsNotNone(link)
        self.assertIn("min-height: 32px;", link.group(1))
        summary = re.search(r"\.v6-settings-guide__summary \{([^}]*)\}", self.css)
        self.assertIsNotNone(summary)
        self.assertIn("min-height: 32px;", summary.group(1))
        kv = re.search(r"\.v6-kv a \{([^}]*)\}", self.css)
        self.assertIsNotNone(kv)
        self.assertIn("min-height: 32px;", kv.group(1))

    def test_channel_tabs_scroll_with_named_controls(self):
        for rule in (
            ".v6-channel-tabs-wrap {",
            ".v6-channel-scroll {",
            ".v6-channel-tabs-wrap.is-scrollable .v6-channel-scroll {",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.css)
        for label in ("Scroll channels left", "Scroll channels right"):
            with self.subTest(label=label):
                self.assertIn(f'"aria-label": "{label}"', self.js)
        touch = self.css.split("@media (hover: none), (pointer: coarse), (max-width: 859.98px) {", 1)[1]
        self.assertIn(".v6-channel-scroll {", touch)

    def test_phone_sort_uses_a_native_visible_select(self):
        phone = self.css.split("@media (max-width: 480px) {", 1)[1]
        for needle in (
            ".v6-discover-toolbar .v6-toolbar__lead",
            ".v6-discover-toolbar .v6-sort__select",
            ".v6-discover-toolbar .v6-sort__label",
            "-webkit-appearance: auto;",
            "appearance: auto;",
            "max-width: 128px;",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, phone)

    def test_modal_releases_page_lock_through_shared_counter(self):
        # Capturing body overflow per sheet re-applied `hidden` when stacked
        # sheets closed. A single reference-counted owner now balances every
        # overlay instead of each one writing `body.style.overflow` directly.
        self.assertIn("function lockPageScroll(", self.js)
        self.assertIn("function unlockPageScroll(", self.js)
        self.assertIn("window.TorBoxScrollLock.lock()", self.js)
        self.assertIn("window.TorBoxScrollLock.unlock()", self.js)
        self.assertNotIn("previousOverflow", self.js)
        self.assertNotIn('if (!modalStack.length) document.body.style.overflow = "";', self.js)

    def test_your_videos_drawer_shares_scroll_lock(self):
        # The drawer used to capture `body.style.overflow`. Opening a second
        # detail while the first drawer was open captured the already-`hidden`
        # value and restored it on close, so the page lost its scrollbar. It
        # now takes exactly one shared lock and never re-captures.
        yv = (ROOT / "static" / "your-videos" / "your-videos.js").read_text(encoding="utf-8")
        self.assertNotIn("previousOverflow", yv)
        self.assertIn("let drawerScrollLocked = false;", yv)
        self.assertIn("window.TorBoxScrollLock.lock()", yv)
        self.assertIn("window.TorBoxScrollLock.unlock()", yv)
        self.assertIn("function lockDrawerScroll(", yv)
        self.assertIn("function unlockDrawerScroll(", yv)
        # open: take the lock once; close paths: release once each.
        self.assertGreaterEqual(yv.count("lockDrawerScroll();"), 1)
        self.assertGreaterEqual(yv.count("unlockDrawerScroll();"), 2)

    def test_scroll_lock_is_single_reference_counted_owner(self):
        lock = (ROOT / "static" / "ui" / "core" / "scroll-lock.js").read_text(encoding="utf-8")
        self.assertIn("window.TorBoxScrollLock", lock)
        self.assertIn("locks += 1", lock)
        self.assertIn("locks = Math.max(0, locks - 1)", lock)
        # The page is only released once the last lock is gone.
        self.assertIn('document.body.style.overflow = locks > 0 ? "hidden" : "";', lock)
        # The template must load the lock before any overlay controller.
        lock_tag = "ui/core/scroll-lock.js"
        yv_tag = "your-videos/your-videos.js"
        self.assertIn(lock_tag, self.html)
        self.assertLess(self.html.find(lock_tag), self.html.find(yv_tag))

    def test_library_drains_catalog_before_client_filter_pagination(self):
        # Filters run on loaded rows only, so a category that is sparse in the
        # first 250-row page rendered almost empty until "Muat lebih banyak".
        # Any active filter must drain the remaining pages before paginating.
        grid = (ROOT / "static" / "ui" / "views" / "library-grid.js").read_text(encoding="utf-8")
        self.assertIn("state.catalogHasMore && hasActiveLibraryFilters()", grid)
        self.assertIn("ensureFullCatalog().then(", grid)
        self.assertIn("ensureFullCatalog,", self.js)

    def test_discovery_badge_views_drain_catalog_once(self):
        # Discovery badges match a candidate against Library rows anywhere in
        # the catalog, but `state.items` only holds the first 250-row page at
        # boot. Home/Discover/Trakt must therefore drain before trusting an
        # IN/WAS/NOT verdict, or a present title shows "WAS IN LIBRARY".
        self.assertIn('const BADGE_VIEWS = new Set(["home", "discover", "trakt"]);', self.js)
        self.assertIn('if (view === "series" || BADGE_VIEWS.has(view)) {', self.js)
        self.assertIn('state.view === "series" || BADGE_VIEWS.has(state.view)', self.js)

    def test_discovery_index_cache_tracks_growing_catalog(self):
        # Paging appends to `state.items` in place, so an identity-only cache
        # key kept the badge index pinned to the first page forever.
        self.assertIn("discoveryLibraryCache.count === items.length", self.js)
        self.assertIn("discoveryTombstoneCache.count === marks.length", self.js)
        self.assertIn("libraryIndexCache.count === items.length", self.discovery_js)
        self.assertIn("tombstoneIndexCache.count === marks.length", self.discovery_js)

    def test_home_hero_carousel_contract(self):
        # Home opens with a cosmetic 3-slide carousel: auto-advance every 6s,
        # pause on hover, arrows, dots, swipe, and a RAF loop that must be torn
        # down when the SPA leaves the view.
        hero = (ROOT / "static" / "ui" / "views" / "home-hero.js").read_text(encoding="utf-8")
        for needle in (
            "const HERO_SLIDE_MS = 6000;",
            "export function renderHomeHero(host, ctx)",
            "const slides = heroSlides();",
            "/static/ui/cinematic/promo0.jpg",
            "/static/ui/cinematic/promo1.jpg",
            "/static/ui/cinematic/promo2.jpg",
            "TORBOX CLOUD",
            "ROXXY HUB",
            "https://bit.ly/TorBox7DaysAdditions",
            "https://bit.ly/VideoFeeds",
            'rel: "noopener noreferrer sponsored"',
            "window.requestAnimationFrame(tick)",
            "window.cancelAnimationFrame(rafId)",
            'root.addEventListener("mouseenter", () => setPaused(true))',
            'root.addEventListener("mouseleave", () => setPaused(false))',
            'root.addEventListener("touchstart"',
            'root.addEventListener("touchend"',
            "heroCarouselDestroy",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, hero if needle != "heroCarouselDestroy" else self.js)
        home_entry = (ROOT / "static" / "ui" / "views" / "home-entry.js").read_text(encoding="utf-8")
        self.assertIn("renderHomeHero(host,{...ctx,jump})", home_entry)
        self.assertIn("let heroCarouselDestroy = null;", self.js)
        self.assertIn("let heroSlideIndex = 0;", self.js)
        self.assertIn("heroCarouselDestroy = renderHomeContent(host, homeContext())", self.js)
        # Leaving #/home must destroy the animation loop before repainting.
        render_body = self.js.split("  function render() {", 1)[1]
        self.assertIn("if (heroCarouselDestroy) heroCarouselDestroy();", render_body)
        for css_rule in (
            ".v6-hcar__slide",
            ".v6-hcar__scrim",
            ".v6-hcar__dots",
            ".v6-hcar__dot-fill",
            ".v6-hcar__nav",
            "@keyframes v6-hcar-pulse",
        ):
            with self.subTest(css_rule=css_rule):
                self.assertIn(css_rule, self.css)

    def test_legacy_gui_links_are_removed_from_the_v6_shell(self):
        # GUI v6 is the sole application shell. Retired routes remain only as
        # server-side redirects for bookmarks; they are never exposed in UI.
        shell = self.html
        for href in ('href="/v2"', 'href="/gui-preview-2"', 'href="/gui-v5"', 'href="/legacy"'):
            with self.subTest(href=href):
                self.assertNotIn(href, shell)
        # The nav stays on one row and scrolls horizontally if it overflows.
        self.assertIn("overflow-x: auto", self.css)

    def test_optional_dom_children_never_render_literal_null(self):
        # Element.append(null) and replaceChildren(null) turn into a visible
        # "null" text node. Optional children must go through the safe helpers.
        self.assertIn("function appendAll(", self.js)
        self.assertIn("function mountAll(", self.js)
        self.assertIn("host.append(...children.filter(isRenderable))", self.js)
        self.assertIn("host.replaceChildren(...children.filter(isRenderable))", self.js)
        series_entry = (ROOT / "static" / "ui" / "views" / "series-entry.js").read_text(encoding="utf-8")
        library_grid = (ROOT / "static" / "ui" / "views" / "library-grid.js").read_text(encoding="utf-8")
        home_entry = (ROOT / "static" / "ui" / "views" / "home-entry.js").read_text(encoding="utf-8")
        ui_js = self.js + "\n" + series_entry + "\n" + library_grid + "\n" + home_entry
        for call in (
            "if(resume && duration>0) picture.append(",
            "appendAll(host, renderSmartHome(ctx),",
            'modeBar ? el("span", { class: "v6-toolbar__divider", "aria-hidden": "true" }) : null',
            'appendAll(host,\n    el("div", { class: "v6-section-head v6-page-header film-header" },',
            'mountAll(episodesHost,\n        seasonBar,',
            'mountAll(host,\n      detailHead(poster, info),',
        ):
            with self.subTest(call=call.split("(")[0]):
                self.assertIn(call, ui_js)
        self.assertNotIn("host.append(homeRail(", self.js)

    def test_render_restores_focus_and_caret_in_a_field(self):
        # A background load repaints #v6-main from state; without this a user
        # typing in the Film Kurasi fold lost focus about a second after the
        # fold opened (the wide capsule snapped back from 460px to 380px).
        self.assertIn('const FOCUS_FIELDS = "input, textarea, select, [contenteditable=\'true\']";', self.js)
        self.assertIn("function captureFocus(host) {", self.js)
        self.assertIn("function restoreFocus(host, info) {", self.js)
        self.assertIn("target.focus({ preventScroll: true });", self.js)
        self.assertIn("target.setSelectionRange(", self.js)
        self.assertIn("info.start = active.selectionStart;", self.js)
        self.assertIn("host.classList.remove(\"v6-focus-restored\");", self.js)
        self.assertIn(".v6-focus-restored .v6-discover-search", self.css)
        render_body = self.js.split("  function render() {", 1)[1]
        self.assertIn("const focusInfo = captureFocus(host);", render_body)
        self.assertIn('if (focusInfo) host.classList.add("v6-focus-restored");', render_body)
        self.assertIn("restoreFocus(host, focusInfo);", render_body)
        self.assertLess(
            render_body.index("const focusInfo = captureFocus(host);"),
            render_body.index("host.replaceChildren();"),
            "focus must be captured before the viewport is wiped",
        )
        self.assertLess(
            render_body.index('if (focusInfo) host.classList.add("v6-focus-restored");'),
            render_body.index("host.replaceChildren();"),
            "the transition guard must cover the repaint that rebuilds the field",
        )
        self.assertLess(
            render_body.index("host.replaceChildren();"),
            render_body.index("restoreFocus(host, focusInfo);"),
            "focus must be restored after the new view is painted",
        )

    def test_web_player_progress_uses_throttle_delta_and_beacon_on_close(self):
        for needle in (
            "const PROGRESS_SAVE_INTERVAL_MS = 20000;",
            "const PROGRESS_MIN_DELTA_SEC = 5;",
            "Math.abs(payload.position_sec - lastSavedPosition)",
            "navigator.sendBeacon",
            'type: "application/json"',
            "let closing = false;",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        self.assertNotIn("Date.now() - lastSave < 10000", self.js)

    def test_library_cards_do_not_show_redundant_library_state_badge(self):
        # Katalog and Home's local rails are already Library surfaces. The
        # three-state badge belongs on discovery candidates, not on every row
        # the user is already browsing inside Library.
        library_grid = (ROOT / "static" / "ui" / "views" / "library-grid.js").read_text(encoding="utf-8")
        self.assertNotIn("libraryStatusNode", library_grid)
        self.assertNotIn('library_state: "in_library"', library_grid)
        self.assertIn("renderLibraryCard(libraryContext(), item, selectable)", self.js)

    def test_playlist_physical_delete_is_a_v6_only_bulk_action(self):
        # New destructive playlist work ships in GUI v6 only. The retired v2
        # shell kept its single-item Library action and never received this
        # bulk endpoint.
        playlists_entry = (ROOT / "static" / "ui" / "views" / "playlists-entry.js").read_text(encoding="utf-8")
        for needle in (
            "function playlistStorageLabel(",
            "function openPlaylistManager(",
            "api(`/api/playlists/${pl.id}/delete-physical`, jsonBody({",
            "delete_local: localBox.checked",
            "delete_remote: remoteBox.checked",
            'text: "Delete selected files"',
            "Item removed from the playlist without deleting the physical file",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, playlists_entry)
        # The playlist-item "Remove" action uses the shared async lifecycle,
        # not a manual button.disabled toggle.
        onclicks = playlists_entry.split("onclick")[1:]
        self.assertTrue(any("runAsyncAction(e.currentTarget" in o for o in onclicks))
        self.assertNotIn("btn.disabled", playlists_entry)
        self.assertIn(".v6-playlist-toolbar", self.css)

    def test_intelligence_reports_durable_deletion_outcomes(self):
        # The report is a v6 surface: batch results are ephemeral in the
        # dialog, so Intelligence must read the durable audit rows instead.
        intel_block = (ROOT / "static" / "ui" / "views" / "intelligence-entry.js").read_text(encoding="utf-8")
        for needle in (
            "/api/library-intelligence/deletions?days=7&limit=30",
            'panel("Deletion report"',
            'panel("Recent deletions"',
            'panel("Tombstone failures"',
            'panel("Recent tombstone history"',
            "Files deleted",
            "tombstones failed",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, intel_block)
        self.assertIn(".v6-pill--deleted", self.css)
        self.assertIn(".v6-pill--skipped", self.css)

    def test_roxxy_is_a_native_view_not_an_iframe(self):
        # Match the router dispatch, not any later guard that also mentions the
        # view name, so the assertion stays anchored to the render table.
        self.assertIn('else if (state.view === "roxxy") renderRoxxyView(host, roxxyContext());', self.js)
        self.assertNotIn("<iframe", self.js.lower())
        self.assertNotIn("/roxxy?embed=1", self.js)
        self.assertNotIn("v6-roxxy-frame", self.css)
        for needle in (
            'api("/api/roxxy/manifest")',
            'api("/api/roxxy/config")',
            'api("/api/roxxy/config", jsonBody(',
            'request(`/api/roxxy/meta/',
            'request(`/api/roxxy/streams/',
            'api(`/api/roxxy/catalog/',
            "controllers: new Set()",
            "ctx.request = request",
            "ctx.controllers.forEach((controller) => controller.abort())",
            "new AbortController()",
            'downloadRequest("webdl_hoster", {',
            "runAsyncAction(submit, async () => {",
            'busyText: "Sending..."',
            'busyText: "Loading..."',
            "function renderRoxxy(",
            "function roxxyPosterCard(",
            "function paintRoxxyMeta(",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)

    def test_roxxy_v150_ux_player_cancel_contract(self):
        # Roxxy v1.5.0 parity in GUI v6: persisted filters, recent/size sort,
        # keyboard grid navigation, in-modal web player, VLC/MPV launch and a
        # central cancel action for queued/downloading local jobs.
        for needle in (
            'const ROXXY_UI_STATE_KEY = "tbh.roxxy.ui.v1";',
            "function restoreRoxxyUiState(",
            "function persistRoxxyUiState(",
            "function roxxyGridKeydown(",
            'grid.addEventListener("keydown", roxxyGridKeydown);',
            '["recent", "Newest"]',
            '["size", "Largest size"]',
            "function roxxyPlayableSubtitles(",
            "function roxxyPlayerBar(",
            "runAsyncAction(trigger, () => launchRoxxyPlayer(",
            'busyText: mode === "web" ? "Opening..."',
            'await runAsyncAction(event.currentTarget, async () => {',
            'busyText: "Sending..."',
            'busyText: "Saving..."',
            'submit: "/api/download/submit"',
            'kind: "webdl_link"',
            'kind: "webdl"',
            'kind: "webdl_hoster"',
            'api("/api/adult/link/resolve", jsonBody({ url })',
            'kind: "local"',
            'await runAsyncAction(event.currentTarget, async () => {',
            'api(`/api/adult/nzb/torrents?q=${encodeURIComponent(item.title || "")}`',
            'api("/api/adult/link", jsonBody({ url })',
            '() => refreshAdultStatus(statusHost, merged.title || "")',
            "function openRoxxyWebPlayer(",
            "function playbackKind(",
            "function ensureHlsLibrary(",
            "/static/ui/vendor/hls.min.js",
            "hls.destroy()",
            'api("/api/roxxy/player/play", jsonBody({',
            'await runAsyncAction(button, async () => {',
            "/api/roxxy/local/cancel/${encodeURIComponent(job.id)}",
            'opts.cancelLabel || "Cancel"',
        ):
            downloads_entry = (ROOT / "static" / "ui" / "views" / "downloads-entry.js").read_text(encoding="utf-8")
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js + "\n" + downloads_entry + "\n" + self.download_js)
        playback_module = (ROOT / "static" / "ui" / "views" / "roxxy-playback.js").read_text(encoding="utf-8")
        for needle in ("hls_unknown", "stream && stream.is_hls === false"):
            self.assertIn(needle, playback_module)
        self.assertIn("restoreRoxxyUiState();", self.js)
        for selector in (".v6-roxxy-player", ".v6-player-video", ".v6-pill--cancelled"):
            with self.subTest(selector=selector):
                self.assertIn(selector, self.css)

    def test_roxxy_search_all_paints_incrementally_and_can_stop(self):
        block = self.js.split("async function loadRoxxyCatalog(", 1)[1].split("function roxxyFacts(", 1)[0]
        # Each catalog paints as soon as it answers, and one failure is isolated.
        self.assertIn("status.error = err.message", block)
        self.assertIn("if (requestId === state.roxxy.requestId) render();", block)
        self.assertIn('text: "Stop"', self.js)
        self.assertIn("${failed ? ` · ${failed} failed` : \"\"}", self.js)

    def test_roxxy_player_falls_back_to_web_when_native_fails(self):
        self.assertIn(
            'return launchRoxxyPlayer(stream, "web", downloadMeta, subtitles, subtitleLang, status, false);',
            self.js,
        )
        self.assertIn('text: "Try VLC/MPV"', self.js)

    def test_adult_gate_is_revocable_and_guards_roxxy(self):
        for needle in (
            "function revokeAdultGate(",
            "function adultGateExitButton(",
            "function roxxySourceNeedsGate(",
            'adultGateNode("Feed Video 18+")',
            'localStorage.removeItem(ADULT_GATE_KEY)',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)

    def test_versioned_static_assets_are_cached_immutably(self):
        client = tbh.app.test_client()
        response = client.get(f"/static/ui/gui-v6.js?v={tbh.APP_VERSION}")
        self.assertEqual(response.status_code, 200)
        self.assertIn("immutable", response.headers.get("Cache-Control", ""))
        plain = client.get("/static/ui/gui-v6.js")
        self.assertNotIn("immutable", plain.headers.get("Cache-Control", ""))
        response.close()
        plain.close()

    def test_asset_version_is_content_derived_not_release_static(self):
        # A release-only cache buster (`?v=v1.4`) pins browsers to a stale
        # controller for a year after any JS edit. The version must be derived
        # from the front-end sources and include the release tag.
        self.assertTrue(tbh.ASSET_VERSION.startswith(tbh.APP_VERSION))
        self.assertGreater(len(tbh.ASSET_VERSION), len(tbh.APP_VERSION) + 4)
        self.assertEqual(tbh.ASSET_VERSION, tbh._compute_asset_version(tbh.BASE_DIR))

    def test_app_version_is_a_clean_release_number(self):
        # Versioning rule: APP_VERSION equals the released git tag (vX.Y[.Z]).
        # Internal sync labels (v1.3DT, v1.12.9, ...) must never appear here.
        self.assertRegex(tbh.APP_VERSION, r"^v\d+\.\d+(\.\d+)?$")

    def test_pages_render_the_asset_version_and_are_not_cached(self):
        client = tbh.app.test_client()
        response = client.get("/")
        html = response.get_data(as_text=True)
        self.assertIn(f'data-app-version="{tbh.ASSET_VERSION}"', html)
        self.assertIn(f"gui-v6-entry.js?v={tbh.ASSET_VERSION}", html)
        self.assertIn(f"gui-v6.css?v={tbh.ASSET_VERSION}", html)
        self.assertNotIn("app_version ", html)
        self.assertNotIn("max-age=31536000", response.headers.get("Cache-Control", ""))
        self.assertIn("no-store", response.headers.get("Cache-Control", ""))
        response.close()

    def test_entry_never_requests_an_unversioned_immutable_controller(self):
        entry = (ROOT / "static" / "ui" / "gui-v6-entry.js").read_text(encoding="utf-8")
        self.assertNotIn('"fallback"', entry)
        # When the page stamp is missing the request must stay unversioned so
        # it gets the short-lived cache policy instead of a 1-year immutable.
        self.assertIn('${version ? `?v=${encodeURIComponent(version)}` : ""}', entry)

    def test_changelog_is_maintained_per_change(self):
        # Every change must be recorded in docs/TMH_DEVELOPMENT.md as it
        # happens; its `[Unreleased]` block is the single working trace until
        # the release tag. Historical release blocks stay in the same file.
        # The docs tree is local-only (git-ignored), so CI checks out without
        # it and skips the documentation assertions.
        doc_path = ROOT / "docs" / "TMH_DEVELOPMENT.md"
        if not doc_path.exists():
            self.skipTest("docs/ is not tracked in git; run locally with the docs tree present")
        development = doc_path.read_text(encoding="utf-8")
        self.assertIn("## 5. Changelog aktif", development)
        self.assertIn("[Unreleased]", development)
        self.assertIn("[v1.5]", development)
        self.assertIn("/stream/id/<media_id>", development)

    def test_manual_finder_reference_stays_in_sync(self):
        # The Manual Finder provider/query reference is the source of truth for
        # the adult availability path; keep the key facts present so a provider
        # or broadening change cannot land without updating it.
        doc_path = ROOT / "docs" / "TMH_FEATURE_SPECIFICATIONS.md"
        if not doc_path.exists():
            self.skipTest("docs/ is not tracked in git; run locally with the docs tree present")
        doc = doc_path.read_text(encoding="utf-8")
        for needle in (
            "NZBGeek",
            "1337x",
            "BTDigg",
            "TorrentsCSV",
            "query_variants",
            "MAX_QUERY_ATTEMPTS",
            "match_score",
            "nzbgeek.info",
            "stage2",
            "Stage 2 running",
            "Indexers",
            "P4",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, doc)

    def test_discovery_feeds_offer_three_curated_feeds_and_players(self):
        for needle in (
            'api("/api/adult/feeds")',
            'renderFeeds(host)',
            "function openFeedItem(item)",
            "function feedSourceRow(row, kind, meta, modal)",
            "function feedStreamNode(stream, meta)",
            "Best Porn Movies all the time",
            "Sexiest Movies of all time",
            "Adults Videos Based on preferences",
            "roxxyPlayerBar(stream, meta, [])",
            "/webdl",
            "auto_add",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        self.assertIn('if (d.tab === "feeds")', self.js)
        self.assertIn('moreLabel: "Load more"', self.js)
        self.assertIn("loadFeedItems(f.feedId, false, true)", self.js)

    def test_feed_items_loader_guards_against_refetch_loop(self):
        """A fresh feed must not be refetched on every render.

        ``renderFeeds`` calls ``ensureFeeds`` each render; without a
        ``loadedKey`` guard the loader re-issued the request after every
        response (observed as ~20 req/s on ``best_all_time``).
        """
        body = self.js.split("async function loadFeedItems(feedId, force, append)", 1)[1]
        body = body.split("function feedsSurfaceActive()", 1)[0]
        self.assertIn("if (!force && !append && f.loaded && f.loadedKey === id) return;", body)
        self.assertIn("const data = await api(`/api/adult/feeds/", body)
        self.assertIn('params.set("page", String(page))', body)

    def test_movie_curation_tab_and_search_engine(self):
        for needle in (
            '"movies", "Curated films"',
            "function renderMovies(host)",
            "function movieSearchPanel(host)",
            "Movie search",
            'MOVIE_FEED_ID = "rt_sexiest_all_time"',
            "api(`/api/movies/search?q=",
            '"/api/movies/search/sources"',
            "function feedDownloadMeta(item)",
            "function renderCuratedFeeds(host)",
            'api("/api/curated/feeds")',
            'batch-enrich-film-adult',
            "Enrich catalog metadata",
            "api(`/api/curated/feeds/${encodeURIComponent(subId)}",
            "api(`/api/curated/feeds/${encodeURIComponent(item.feed)}/${encodeURIComponent(item.id)}/sources`, { method: \"POST\" })",
            'curated: true',
            'category === "english_adult" ? "english_adult" : "general_movie"',
            # Paged film-adult catalogue crawls incrementally via "Muat lebih banyak".
            'params.push("more=1")',
            'loadCuratedItems(c.sub, false, true)',
            "Load more films",
            'c.hasMore = !!data.has_more',
            'c.crawl = data.crawl',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        self.assertIn('if (d.tab === "movies")', self.js)
        # The curated mainstream tab must not sit behind the 18+ gate; only the
        # adult sub-categories are gated (inside renderCuratedFeeds).
        movie_render = self.js.split("function renderMovies(host)", 1)[1].split(
            "function curatedMain(", 1
        )[0]
        self.assertIn("renderCuratedFeeds(host)", movie_render)
        self.assertNotIn("adultGateNode", movie_render)

    def test_curated_detail_offers_local_similar_and_next_to_watch_panels(self):
        # Film Filters Fase 5: opening a curated film adds two local panels.
        # Both read stored rows; opening a row opens that film's own sheet.
        for needle in (
            "function loadFeedRecommendations(host, item)",
            "const recoHost = item.curated ? el(\"div\", { class: \"v6-recs\" }) : null;",
            "api(`/api/curated/feeds/${feed}/${key}/similar?limit=6`)",
            "api(`/api/curated/feeds/${feed}/next-to-watch?limit=6`)",
            '"Similar films"',
            '"Next to watch"',
            "Ranked by shared genre, director, cast, year, and rating in the stored catalog.",
            "Similar films and next-to-watch picks appear once the catalog has more unwatched titles.",
            "function feedRecommendationRow(row)",
            'class: "v6-recs__row"',
            "`${score}% match`",
            "box.append(detailHead(poster, info), sourceHost, ...(recoHost ? [recoHost] : []));",
            "curated: true,",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        for css_rule in (".v6-recs", ".v6-recs__row", ".v6-recs__score", ".v6-recs__sub"):
            with self.subTest(css_rule=css_rule):
                self.assertIn(css_rule, self.css)

    def test_film_kurasi_uses_the_standard_discovery_hierarchy(self):
        # Film Kurasi mirrors Film & Serial: underlined main categories, one
        # glass toolbar with the sub-categories as a segmented control plus the
        # refresh actions, then a muted meta strip. The old stacked pill rows
        # and the duplicate "Film Kurasi" head are gone.
        curated = self.js.split("function renderCuratedFeeds(host)", 1)[1].split(
            "function curatedSurfaceActive()", 1
        )[0]
        for needle in (
            'class: "v6-channel-tabs v6-channel-tabs--sub"',
            'class: "v6-channel-tab"',
            'class: "v6-discover-toolbar"',
            'class: "v6-segmented"',
            'class: "v6-segmented__btn',
            'class: "v6-discover-meta"',
            "selectCuratedMain(",
            "selectCuratedSub(",
            "Refresh feed",
            "Enrich catalog metadata",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, curated)
        for legacy in (
            'class: "v6-chips"',
            'class: "v6-chip',
            'text: "Film Kurasi"',
            "v6-section-head",
        ):
            with self.subTest(legacy=legacy):
                self.assertNotIn(legacy, curated)
        for css_rule in (".v6-channel-tabs--sub", ".v6-tool--flush", ".v6-discover-search--wide"):
            with self.subTest(css_rule=css_rule):
                self.assertIn(css_rule, self.css)

        # The movie search tool reuses the same capsule (wide variant) instead of
        # its own full-width input row.
        search = self.js.split("function movieSearchPanel(host)", 1)[1].split(
            "async function runMovieSearch", 1
        )[0]
        self.assertIn("discoverySearchCapsule(", search)
        self.assertIn("wide: true", search)
        self.assertNotIn('class: "v6-inline"', search)

        # It is a secondary tool on Film Kurasi, so the tab folds it into one
        # summary row instead of stacking a third control block above the grid.
        movies = self.js.split("function renderMovies(host)", 1)[1].split(
            "function curatedMain(", 1
        )[0]
        self.assertIn('class: "v6-warning-fold v6-movie-search"', movies)
        self.assertIn('el("summary", { text: "Movie search" })', movies)
        self.assertIn("ontoggle", movies)
        self.assertIn(".v6-movie-search", self.css)

    def test_english_adult_tab_uses_the_standard_toolbar(self):
        # English Adult 18+ follows the same hierarchy: one glass toolbar with
        # the provider dropdown, mode segments, the shared search capsule, and
        # the 18+ exit action, then a muted meta strip. Manual links fold away.
        adult = self.js.split("function renderAdultDiscover(host)", 1)[1].split(
            "function adultCard(item)", 1
        )[0]
        for needle in (
            'class: "v6-discover-toolbar"',
            'class: "v6-sort v6-sort--provider"',
            'class: "v6-segmented"',
            'class: "v6-segmented__btn',
            "discoverySearchCapsule(",
            'class: "v6-discover-meta"',
            "adultGateExitButton()",
            "v6-manual-sources",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, adult)
        for legacy in (
            'class: "v6-chips"',
            'class: "v6-chip',
            "filterField(",
            'class: "v6-inline"',
            'text: "Reset"',
        ):
            with self.subTest(legacy=legacy):
                self.assertNotIn(legacy, adult)
        for css_rule in (".v6-sort--provider", ".v6-manual-sources"):
            with self.subTest(css_rule=css_rule):
                self.assertIn(css_rule, self.css)

    def test_curated_adult_subcategory_carries_the_18_gate(self):
        """Only the adult curation is gated; General Movies stays open."""
        curated = self.js.split("function renderCuratedFeeds(host)", 1)[1].split(
            "function curatedSurfaceActive()", 1
        )[0]
        self.assertIn("curatedSubAdult(activeSub)", curated)
        self.assertIn('adultGateNode("Curated films 18+")', curated)
        gate_at = curated.index("curatedSubAdult(activeSub)")
        self.assertLess(gate_at, curated.index("renderCatalog(section, {"))
        loader = self.js.split("async function loadCuratedItems(subId, force, more)", 1)[1]
        loader = loader.split("\n  async function ", 1)[0]
        self.assertIn("curatedSubAdult(curatedSubDefinition(subId)) && !curatedApproved()", loader)
        self.assertIn("function curatedSubAdult(sub)", self.js)
        self.assertIn('sub && (sub.gate === true || sub.category === "english_adult")', self.js)

    def test_adult_feed_keeps_server_order_unless_size_mode(self):
        """Popular/new/top-rated keep the server order; only "size" sorts."""
        body = self.js.split("async function loadAdultFeed(force, append)", 1)[1]
        body = body.split("function adultEmptyText", 1)[0]
        self.assertIn('const sizeSort = a.mode === "size"', body)
        self.assertIn('adultProviderModes(a.provider).some((m) => m.id === "size")', body)
        self.assertIn("a.items = sizeSort ? sortAdultItemsBySize(combined) : combined;", body)

    def test_discovery_download_metadata_keeps_cover_fallbacks(self):
        # A cover can arrive as ``thumb`` (catalog feeds) or ``poster_url``
        # (site search / detail). The download metadata must resolve both, or
        # the modal shows a cover while the imported Library item loses it.
        manual_module = (ROOT / "static" / "ui" / "views" / "finder-manual.js").read_text(encoding="utf-8")
        discovery_js = self.js + "\n" + manual_module
        for needle in (
            "function feedDownloadMeta(item)",
            "String(item.thumb || item.poster_url || \"\")",
            "detail.poster_url || detail.thumb",
            "meta.poster = resolvedPoster",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, discovery_js)

    def test_curated_covers_route_hijacked_hosts_through_poster_proxy(self):
        """Cover resolution is shared and proxied.

        Porn DB covers live on film-adult.video, so the shared resolver
        (`core/cover.js`) routes every non-TMDb host through the local poster
        proxy (server-side DoH + pinned address); the feed card uses the
        resolver while the import hint keeps the original URL because the
        server downloads it itself.
        """
        cover = (ROOT / "static" / "ui" / "core" / "cover.js").read_text(encoding="utf-8")
        self.assertIn("const PROXY_PATH = \"/api/discover/poster-proxy\";", cover)
        self.assertIn("?url=${encodeURIComponent(raw)}", cover)
        feed_card = self.js.split("function feedCard(item)", 1)[1]
        feed_card = feed_card.split("function feedDownloadMeta", 1)[0]
        self.assertIn("coverUrlFrom(item)", feed_card)
        self.assertIn("coverAttrs(", feed_card)
        open_item = self.js.split("function openFeedItem(item)", 1)[1].split(
            "function paintFeedItem", 1
        )[0]
        self.assertIn("detailPoster(", open_item)
        self.assertNotIn("displayImageUrl(", open_item)
        # Import metadata must keep the real URL for the server-side download.
        download_meta = self.js.split("function feedDownloadMeta(item)", 1)[1].split(
            "function openFeedItem", 1
        )[0]
        self.assertNotIn("displayImageUrl(", download_meta)

    def test_roxxy_posters_reveal_only_on_hover_or_keyboard_focus(self):
        base = re.search(r"\.v6-poster-card__media img\s*\{([^}]*)\}", self.css)
        self.assertIsNotNone(base, "native Roxxy poster image rule is missing")
        self.assertIn("opacity: 0", base.group(1))
        for selector in (
            ".v6-poster-card:hover .v6-poster-card__media img",
            ".v6-poster-card:focus-visible .v6-poster-card__media img",
            ".v6-poster-card:focus-within .v6-poster-card__media img",
        ):
            with self.subTest(selector=selector):
                self.assertIn(selector, self.css)
        self.assertIn(
            'class: "v6-poster-card" + (revealCover ? "" : " v6-poster-card--cover-static")',
            self.js,
        )

    def test_your_videos_view_contract(self):
        # "Your Videos" is a playback-first view: metadata, posters and
        # multi-player launching only. Its controller lives in
        # static/your-videos/ and gui-v6.js keeps only a thin bridge.
        yv_js_path = ROOT / "static" / "your-videos" / "your-videos.js"
        yv_css_path = ROOT / "static" / "your-videos" / "your-videos.css"
        yv_html_path = ROOT / "static" / "your-videos" / "your-videos.html"
        for path in (yv_js_path, yv_css_path, yv_html_path):
            with self.subTest(path=path.name):
                self.assertTrue(path.exists(), f"missing Your Videos asset: {path}")

        yv_js = yv_js_path.read_text(encoding="utf-8")
        yv_css = yv_css_path.read_text(encoding="utf-8")
        yv_html = yv_html_path.read_text(encoding="utf-8")
        parity_doc = ROOT / "docs" / "TMH_FEATURE_SPECIFICATIONS.md"
        parity = parity_doc.read_text(encoding="utf-8") if parity_doc.exists() else ""

        # gui-v6.js keeps the renderer plus the bridges the controller needs.
        for needle in (
            "function renderYourVideos(",
            "function yvViewContext(",
            "function openYvPlaylistPicker(",
            "window.TorBoxYourVideos.mount(",
            "playExternal: (item, player) => playExternal(item, player)",
            "playBrowser: (item) => openBrowserPlayer(item)",
            'api(`/api/media/${item.id}/watched`, jsonBody({ is_watched: next }))',
            "runAsyncAction,",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        self.assertIn('data-v6-view="yourvideos"', self.html)
        # The controller is a separate asset loaded by the shell.
        self.assertIn("your-videos/your-videos.js", self.html)
        self.assertIn("your-videos/your-videos.css", self.html)

        # The module exposes a mount/refresh surface and keeps the same
        # playback-only actions as before.
        for needle in (
            "window.TorBoxYourVideos = {",
            "  function mount(host, context) {",
            "  function refresh(context) {",
            "  function openDetailDrawer(id, trigger) {",
            "  function cardHtml(item) {",
            "  function heroCardHtml(item) {",
            "  function renderSpotlight(items) {",
            "  function renderGrid() {",
            'ctx.playExternal(item, "vlc")',
            'ctx.playExternal(item, "mpv")',
            'const HOVER_BLUR_CATEGORIES = new Set(["indo", "english_adult", "jav"]);',
            "yv-badge--emerald",
            "yv-badge--amber",
            "let itemsController = null;",
            "new AbortController()",
            "signal: controller.signal",
            "cancelPendingRequests",
            "ctx.runAsyncAction",
            'busyText: "Saving..."',
            'busyText: "Starting..."',
            'busyText: "Loading..."',
            "detailFocusReturn",
            "sidebarFocusReturn",
            "focusTarget.focus()",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, yv_js)
        self.assertNotIn("IN LIBRARY", yv_js)
        for needle in (
            'id="yv-app"',
            'id="yv-search-input"',
            "yv-cat-item--reveal",
            'id="yv-poster-grid"',
        ):
            with self.subTest(fragment=needle):
                self.assertIn(needle, yv_html)

        # Curation stays out of the view: no enrich, subtitle search, metadata
        # edit, delete or rating endpoints in either the bridge or the module.
        bridge_start = self.js.index("/* ------------------------------ Your Videos")
        bridge_end = self.js.index("/* -------------------------------- Trakt", bridge_start)
        yv_block = self.js[bridge_start:bridge_end]
        for banned in (
            "/enrich",
            "/subtitle/${language}",
            "/manual",
            "/delete-physical",
            "/rating",
        ):
            with self.subTest(banned=banned):
                self.assertNotIn(banned, yv_block, "Your Videos must stay playback-only")
                self.assertNotIn(banned, yv_js, "Your Videos must stay playback-only")

        # Design-system classes the new layout relies on.
        for css_rule in (
            ".yv-shell",
            ".yv-poster-grid",
            ".yv-card__overlay",
            ".yv-drawer",
            ".yv-spotlight",
            ".yv-cat-item--reveal",
            ".yv-utility-bar",
            ".v6-yv-host",
        ):
            with self.subTest(css_rule=css_rule):
                self.assertIn(css_rule, yv_css)
        for parity_marker in (
            "390px", "768px", "1280px",
            "Browser playback", "VLC/MPV playback",
            "Detail drawer", "Sync Cloud / Scan Lokal",
            "Bulk playlist", "Retry mount",
        ):
            if not parity:
                break
            with self.subTest(parity_marker=parity_marker):
                self.assertIn(parity_marker, parity)
        for css_marker in (
            "@media (max-width: 767px)",
            "@media (max-width: 480px)",
            "grid-template-columns: repeat(2, minmax(0, 1fr));",
            ".yv-drawer__actions",
        ):
            with self.subTest(css_marker=css_marker):
                self.assertIn(css_marker, yv_css)

    def test_your_videos_drawer_offers_similar_and_next_to_watch(self):
        # The drawer keeps the panel local: similar titles and an unwatched
        # queue, both openable without leaving Your Videos. A recommended row
        # that is not on the filtered page is fetched into extraItems.
        yv_js = (ROOT / "static" / "your-videos" / "your-videos.js").read_text(encoding="utf-8")
        yv_css = (ROOT / "static" / "your-videos" / "your-videos.css").read_text(encoding="utf-8")
        for needle in (
            'data-yv-recs',
            "function loadDrawerRecommendations(item)",
            "function renderDrawerRecommendations(container, data, seedId)",
            "fetch(`/api/media/${id}/similar?limit=6`",
            'fetch("/api/media/next-to-watch?limit=7"',
            '<h3 class="yv-recs__heading">Similar titles</h3>',
            '<h3 class="yv-recs__heading">Next to watch</h3>',
            "Ranked by shared genre, director, cast, year, and rating.",
            "Finding similar titles...",
            "state.extraItems",
            'data-action="detail" data-id="${id}"',
            "drawerRecMemo",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, yv_js)
        for css_rule in (".yv-recs", ".yv-recs__row", ".yv-recs__score", ".yv-recs__heading"):
            with self.subTest(css_rule=css_rule):
                self.assertIn(css_rule, yv_css)

    def test_your_videos_bulk_actions_disable_with_no_selection(self):
        # UX-02 (#19): in bulk mode the bar is visible before anything is
        # selected, so its actions must read as unavailable instead of
        # swallowing the click.
        yv_js = (ROOT / "static" / "your-videos" / "your-videos.js").read_text(encoding="utf-8")
        yv_css = (ROOT / "static" / "your-videos" / "your-videos.css").read_text(encoding="utf-8")
        block = yv_js.split("function syncBulkBar()", 1)[1].split("function ", 1)[0]
        self.assertIn("const count = state.selectedIds.size;", block)
        self.assertIn("dom.bulkWatch.disabled = count === 0;", block)
        self.assertIn("dom.bulkPlaylist.disabled = count === 0;", block)
        self.assertIn(".yv-btn:disabled", yv_css)
        self.assertIn("cursor: not-allowed;", yv_css)

    def test_intelligence_tag_wall_stays_reachable_on_a_phone(self):
        # UX-23 / UX-02 (#23): 80 genre chips sat in one hidden-scroll row, so
        # 76 of them had no way in at 390px. Two rows plus an explicit expand
        # control keeps every tag reachable and announces its state. F15 also
        # clamps the wall on desktop so it cannot bury the deletion report.
        entry = (ROOT / "static" / "ui" / "views" / "intelligence-entry.js").read_text(encoding="utf-8")
        for needle in (
            "const clampTags = tags.length > 12;",
            'class: clampTags ? "v6-chips v6-chips--clamp" : "v6-chips",',
            "const tagPanelBody =",
            "v6-chip v6-chip--more",
            '`Show all tags (${numberLabel(tags.length)})`',
            '"aria-controls": "intel-tag-chips"',
            '"aria-expanded": "false"',
            'tagExpand.textContent = expanded ? "Show fewer tags" : expandLabel;',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, entry)
        # The collapsed wall is the base rule, not only a phone override.
        base_clamp = self.css.split(".v6-chips--clamp {", 1)[1].split("}", 1)[0]
        self.assertIn("max-height: 66px;", base_clamp)
        self.assertIn("overflow: hidden;", base_clamp)
        for rule in (".v6-chips--clamp {", ".v6-chips--clamp.is-expanded", "max-height: 66px;"):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.css)

    def test_intelligence_leads_with_the_deletion_report(self):
        # F15: 80 tag chips and long lists came before any report. The deletion
        # report and recent deletions now lead the first column, while the tag
        # wall sits below Top searches in the last column.
        entry = (ROOT / "static" / "ui" / "views" / "intelligence-entry.js").read_text(encoding="utf-8")
        order = [
            'panel("Deletion report"',
            'panel("Recent deletions"',
            'panel("Tombstone failures"',
            'panel("Recent tombstone history"',
            'panel("Related in Library"',
            'panel("Top searches"',
            'panel("Genre tags"',
        ]
        positions = [entry.index(needle) for needle in order]
        self.assertEqual(positions, sorted(positions))
        for needle in ('"Refresh"', '"Clear history"', '"Keywords"', '"Genre tags"'):
            with self.subTest(needle=needle):
                self.assertIn(needle, entry)

    def test_intelligence_command_section_guides_classify_then_re_enrich(self):
        # The Intelligence page leads with a Command section: the uncategorized
        # count and breakdown, a deep link into the uncategorized Library slice,
        # and the ordered Reclassify Pending -> Re-Enrich Pending -> Re-enrich
        # Gradually actions.
        entry = (ROOT / "static" / "ui" / "views" / "intelligence-entry.js").read_text(encoding="utf-8")
        for needle in (
            "function commandPanel(ctx)",
            'return panel(\n    "Command",',
            "commandPanel(ctx),",
            "runTask(kind)",
            '"classify", "tmh-action-primary"',
            '"enrich", "tmh-action-secondary"',
            '"Reclassify Pending"',
            '"Re-Enrich Pending"',
            '"Re-enrich Gradually"',
            '"gradualEnrich"',
            '"View uncategorized"',
            'cat: "uncategorized"',
            "uncategorized_count",
            "needs_reclassify_count",
            "classification_needs_review_count",
            "missing_metadata_count",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, entry)
        context = self.js.split("function intelligenceContext()", 1)[1].split("function statsContext()", 1)[0]
        self.assertIn("runTask", context)
        for css_rule in (".tmh-command__stats", ".tmh-command__steps", ".tmh-command__stat strong"):
            with self.subTest(css_rule=css_rule):
                self.assertIn(css_rule, self.css)

    def test_your_videos_grid_pages_in_40_card_batches(self):
        # UX-10 (#18): the grid rendered a hard 200 cards while the label read
        # "Menampilkan 1120 dari 1120 video", so 920 titles had no way in and
        # the count lied. D-21f: one screenful is 40, "Muat lebih banyak" +40.
        yv_js = (ROOT / "static" / "your-videos" / "your-videos.js").read_text(encoding="utf-8")
        yv_css = (ROOT / "static" / "your-videos" / "your-videos.css").read_text(encoding="utf-8")
        grid_block = yv_js.split("function renderGrid()", 1)[1].split("function syncBulkBar()", 1)[0]
        for needle in (
            "const GRID_PAGE_SIZE = 40;",
            "visibleCount: GRID_PAGE_SIZE,",
            "state.visibleCount = GRID_PAGE_SIZE;",
            "const shown = Math.min(filtered.length, state.visibleCount);",
            "const remaining = filtered.length - shown;",
            "data-action=\"load-more\"",
            "Load more (${remaining} remaining)",
            'if (action === "load-more") {',
            "state.visibleCount += GRID_PAGE_SIZE;",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, yv_js)
        # The label must never claim more than it rendered.
        self.assertIn("`Showing ${shown} of ${serverTotal} videos`", grid_block)
        self.assertIn(
            "`Showing ${shown} of ${filtered.length} results (${serverTotal} videos total)`",
            grid_block,
        )
        # The old silent cap must be gone, not merely bypassed.
        self.assertNotIn("slice(0, 200)", yv_js)
        for rule in (".yv-grid-more {", "grid-column: 1 / -1;"):
            with self.subTest(rule=rule):
                self.assertIn(rule, yv_css)

    def test_your_videos_cards_read_as_titles_and_disambiguate_items(self):
        # UX-08 (#20) + UX-30 (#21): the "Lanjutkan Menonton" rail showed two
        # identical `ABF-398` cards (same title, no size/duration) and the grid
        # printed internal enums plus raw file names as headlines. Cards now
        # share one title/meta builder: friendly category labels, a cleaned
        # title, a clamped headline and size/duration/episode as the differentiator.
        yv_js = (ROOT / "static" / "your-videos" / "your-videos.js").read_text(encoding="utf-8")
        yv_css = (ROOT / "static" / "your-videos" / "your-videos.css").read_text(encoding="utf-8")

        for needle in (
            'general_movie: "Movie"',
            'tv_show: "TV series"',
            'english_adult: "English adult"',
            'jav: "JAV"',
            "function cleanFileTitle(name) {",
            "function displayTitle(item) {",
            "function fileHint(item) {",
            "function categoryLabel(value) {",
            "function episodeLabel(item) {",
            "function cardMeta(item, rating) {",
            "formatBytes(item.file_size || item.size_bytes)",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, yv_js)

        hero_block = yv_js.split("function heroCardHtml(item)", 1)[1].split("function renderSpotlight(", 1)[0]
        card_block = yv_js.split("function cardHtml(item)", 1)[1].split("function renderGrid(", 1)[0]
        drawer_block = yv_js.split("function drawerHtml(item)", 1)[1].split("function openDetailDrawer(", 1)[0]
        # Both surfaces use the shared helpers instead of the raw fields.
        for block in (hero_block, card_block):
            with self.subTest(surface=block[:40]):
                self.assertIn("const title = displayTitle(item);", block)
                self.assertIn("cardMeta(item, rating)", block)
                self.assertNotIn('item.title || item.file_name || "Untitled"', block)
        self.assertIn("escapeHtml(category)", drawer_block)
        self.assertNotIn("escapeHtml(item.content_category", yv_js)

        title_rule = yv_css.split(".yv-hero-card__title {", 1)[1].split("}", 1)[0]
        self.assertIn("-webkit-line-clamp: 2;", title_rule)
        self.assertIn(".yv-card__file {", yv_css)
        self.assertIn(".yv-hero-card__file {", yv_css)

    def test_ui_copy_is_one_language_across_trakt_videos_and_nav(self):
        # UX-24 (#24) + Fase 4 Slice 5: Trakt and Your Videos used to mix
        # Indonesian and English labels. Both are now English sentence case,
        # while Trakt/TorBox stay product terms and the nav stays English.
        trakt_entry = (ROOT / "static" / "ui" / "views" / "trakt-entry.js").read_text(encoding="utf-8")
        yv_js = (ROOT / "static" / "your-videos" / "your-videos.js").read_text(encoding="utf-8")
        yv_html = (ROOT / "static" / "your-videos" / "your-videos.html").read_text(encoding="utf-8")
        shell = (ROOT / "templates" / "home_v6.html").read_text(encoding="utf-8")

        # Trakt: the feed tabs stay a single vocabulary with the page copy.
        for needle in ('text: "Recommendations"', 'text: "Liked lists"', "recommendations, watchlists, and liked lists"):
            with self.subTest(needle=needle):
                self.assertIn(needle, trakt_entry)

        # Your Videos: filter labels, watch states and action verbs in English.
        for needle in (
            'watched: "Watched"',
            'unwatched: "Unwatched"',
            'in_progress: "In progress"',
            'general_movie: "Movies"',
            'tv_show: "TV series"',
            "All videos",
            "Continue watching",
            "Select multiple",
            "Clear all",
            ">\u25b6 Play<",
            ">\u25b6 Play now<",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, yv_js + yv_html)
        for legacy in ("All Videos", "TV Shows", "Select Multiple", "Mark Watched", "Continue Watching", "Recently Added", "Needs Review"):
            with self.subTest(legacy=legacy):
                self.assertNotIn(legacy, yv_js + yv_html)
        for legacy in (
            "Sudah ditonton", "Belum ditonton", "Sedang ditonton", "Lanjutkan menonton",
            "Pilih beberapa", "Hapus semua", "Muat lebih banyak", "Putar di Browser",
            "Tandai ditonton", "Sorotan terbaru", "Video Saya", "Tanpa judul",
        ):
            with self.subTest(legacy_yv=legacy):
                self.assertNotIn(legacy, yv_js + yv_html)

        # The shell nav is the first slice of the English copy migration; the
        # rest of the app is still legacy Indonesian until its own pass.
        for label in (
            ">Home<", ">Catalog<", ">Discovery<", ">Settings<",
            ">Your videos<", ">Series<", ">Playlists<", ">Video feeds<",
            ">Trakt<", ">Download monitor<", ">Intelligence<", ">Statistics<",
            "Sync Cloud", "Scan local",
        ):
            with self.subTest(label=label):
                self.assertIn(label, shell)
        self.assertRegex(shell, r'v6-nav__groupbtn"[^>]*>\s*System\s*<svg')
        for legacy in (
            ">Beranda<", ">Katalog<", ">Jelajahi<", ">Pengaturan<", ">Unduhan<",
            ">Video Saya<", ">Serial<", ">Statistik<", ">Feed Video<",
            ">Sinkronkan Cloud<", ">Pindai Lokal<",
        ):
            with self.subTest(legacy=legacy):
                self.assertNotIn(legacy, shell)

    def test_manual_finder_states_the_rule_once_and_fills_the_panel(self):
        # UX-02/UX-11 (#27): the same rule appeared in the section head, the
        # intro paragraph and the panel note, and the panel stopped at ~540px of
        # a 1200px page. One paragraph + example chips + last searches instead.
        manual_module = (ROOT / "static" / "ui" / "views" / "finder-manual.js").read_text(encoding="utf-8")
        finder_block = self.js.split("function renderFinderManualTab(host) {", 1)[1].split("function ensureIndoFinder", 1)[0]
        self.assertIn('text: "Manual finder"', finder_block)
        self.assertNotIn("Gunakan tab ini untuk judul atau kode", finder_block)
        self.assertNotIn("Cek langsung ketersediaan judul atau kode", finder_block)
        self.assertIn("foldableInfo(\"Keyword & indexer guide\"", manual_module)
        for needle in (
            'const MANUAL_RECENT_KEY = "tbh_manual_recent_v1";',
            'MANUAL_EXAMPLES = ["Wife Swap", "MIDV-123", "Brazzers coffee morning"]',
            "function manualRecentRow(ctx, onPick)",
            "rememberQuery(q);",
            'text: examples ? "Keyword examples" : "Recent searches"',
            "v6-discover-toolbar",
            "tmh-discover-metabar",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, manual_module)
        for rule in (".v6-manual__recent {", ".v6-manual__recent .v6-chip {"):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.css)

    def test_playlist_rows_keep_one_action_line_on_a_phone(self):
        # UX-04 (#28): at 390px every Playlist row stacked Manage/Play/M3U/Delete
        # (~190px) and the technical M3U file name filled the subtitle. The two
        # frequent actions stay inline and the rest move into a menu.
        entry = (ROOT / "static" / "ui" / "views" / "playlists-entry.js").read_text(encoding="utf-8")
        for needle in (
            'class: "v6-row__more"',
            'text: "Download M3U"',
            'text: "Delete playlist"',
            'node.classList.add("v6-row--playlist")',
            "sub.title = fileLabel",
            'numberLabel(count) + (count===1 ? " video" : " videos")',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, entry)
        for legacy in ('text: "M3U"', 'text: "Hapus"', "· ${pl.file_name"):
            with self.subTest(legacy=legacy):
                self.assertNotIn(legacy, entry)
        for rule in (
            ".v6-row__more { position: relative; }",
            ".v6-row__more-menu {",
            ".v6-row--playlist { align-items: center; }",
            ".v6-row--playlist .v6-row__actions { flex-direction: row; align-items: center; }",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.css)

    def test_playlist_rows_show_previews_and_guard_empty_play(self):
        # F18: the bare name list made every playlist look the same, and Play
        # stayed actionable on an empty playlist. Preview thumbs come from the
        # server poster cache; Play is disabled at 0 items.
        entry = (ROOT / "static" / "ui" / "views" / "playlists-entry.js").read_text(encoding="utf-8")
        for needle in (
            "function playlistPreview(ctx, items)",
            'class: "v6-pl-preview"',
            '"aria-hidden": "true"',
            'class: "v6-pl-preview__item"',
            'node.prepend(el("button", {type:"button",class:"collection-cover"',
            "playlistPreview(ctx,items)",
            "disabled: count === 0,",
            'title: count === 0 ? "This playlist is empty" : `Play ${name}`',
            "if (count === 0) return;",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, entry)
        self.assertIn("posterUrl, initials, HOVER_REVEAL_CATEGORIES", self.js)
        for rule in (
            ".v6-pl-preview {",
            ".v6-pl-preview__item {",
            ".v6-pl-preview__item--reveal img {",
            ".v6-pl-preview__item:nth-child(n+2) { display: none; }",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.css)

    def test_series_header_separates_available_episodes_from_gaps(self):
        # UX-09 (#32): "25 serial · 472 episode terdeteksi" beside "798 Episode
        # hilang" read as 1.270 detected + 798 missing. The header now states
        # the ratio of the episode universe the seasons imply.
        series_entry = (ROOT / "static" / "ui" / "views" / "series-entry.js").read_text(encoding="utf-8")
        for needle in (
            "${numberLabel(availableEpisodes)} of ${numberLabel(totalEpisodes)} episodes available",
            "const availableEpisodes = scoped.reduce(",
            "Math.max(g.episodeCount || 0, g.total || 0)",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, series_entry)
        self.assertNotIn("episode terdeteksi", series_entry.split("const head = el(\"div\", { class: \"v6-serie-head\" }", 1)[1].split("host.append(head);", 1)[0])

        # UX-03 (#30): one 358x632 card per row made a 16.7k px page on a phone.
        series_grid = self.css.split(".v6-grid--series {", 1)[1].split("}", 1)[0]
        self.assertIn("minmax(196px, 1fr)", series_grid)
        self.assertIn(
            "@media (max-width: 719px) {\n"
            "  .v6-grid--series { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px 12px; }",
            self.css,
        )
        # A phone has no hover tooltip, so the clamped title carries two lines.
        self.assertIn(
            "@media (max-width: 719px) {\n"
            "  .v6-grid--series { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px 12px; }\n"
            "  .v6-serie__body { padding: 10px 10px 12px; }",
            self.css,
        )
        self.assertIn(".v6-serie__title {\n    display: -webkit-box;", self.css)

    def test_stats_header_groups_actions_and_formats_the_database_size(self):
        # UX-02 (#25): `space-between` spread Refresh / Backup database /
        # Reclassify pending across the whole header. UX-09 (#26): the DB size
        # printed raw `11832 KB` and the coverage panel mixed 48%, 585, 1.057.
        stats_entry = (ROOT / "static" / "ui" / "views" / "stats-entry.js").read_text(encoding="utf-8")
        self.assertIn('class: "v6-page-header__actions"', stats_entry)
        self.assertIn(
            'formatBytes(Number(stats.db_size_kb || 0) * 1024) || "0 B"',
            stats_entry,
        )
        self.assertNotIn(".toFixed(0)} KB", stats_entry)
        self.assertIn('text: "database · SQLite + WAL"', stats_entry)
        self.assertIn('text: "items ready for playlists"', stats_entry)
        for rule in (
            ".v6-page-header__actions {",
            "  margin-left: auto;\n}",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.css)

    def test_stats_leads_with_four_metrics_and_coverage_bars(self):
        # F22: six equal tiles left the lower half empty. Four primary metrics
        # carry share bars, a compact facts strip holds the secondary numbers,
        # and the coverage panel turns readiness into three real bars.
        stats_entry = (ROOT / "static" / "ui" / "views" / "stats-entry.js").read_text(encoding="utf-8")
        for needle in (
            'class: "v6-stat-grid v6-stat-grid--primary"',
            'primaryStat(numberLabel(total), "Total items"',
            'primaryStat(numberLabel(cloud), "TorBox Cloud"',
            'primaryStat(numberLabel(local), "Local Disk"',
            'primaryStat(numberLabel(watched), "Watched"',
            'class: "v6-stat-facts"',
            'panel("Library coverage"',
            'coverageRow("Cover artwork"',
            'coverageRow("Metadata"',
            'coverageRow("Subtitles"',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, stats_entry)
        self.assertNotIn('statTile(', stats_entry)
        for rule in (
            ".v6-stat-grid--primary {",
            ".v6-stat--primary {",
            ".v6-stat__mix {",
            ".v6-stat-facts {",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.css)

    def test_series_view_is_gap_aware_and_prime_style(self):
        # The Series view must expose completeness, not just a poster grid:
        # per-season episode gaps feed a status badge, a hover resume chip and
        # a detail panel with season tabs and per-episode actions.
        series_entry = (ROOT / "static" / "ui" / "views" / "series-entry.js").read_text(encoding="utf-8")
        series_groups = (ROOT / "static" / "ui" / "core" / "series-groups.js").read_text(encoding="utf-8")
        video_card = (ROOT / "static" / "ui" / "core" / "video-card.js").read_text(encoding="utf-8")
        series_js = self.js + "\n" + series_entry + "\n" + series_groups
        for needle in (
            "export function computeSeriesGroups(ctx) {",
            "function seriesGroupStatus(group) {",
            "function seriesCard(ctx, group) {",
            "function episodeTag(item) {",
            "season.missing = [];",
            "group.missing = missing;",
            "group.episodeCount = episodeCount;",
            "const seasonBar = el(\"div\", {",
            "class: \"v6-sd-hero\"",
            "class: \"v6-ep\" + (watched ? \" is-watched\" : \"\")",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, series_js)
        # UX-24 (#22): a group without artwork used to fall back to two faint
        # initials (unreadable for CJK titles). The tile now carries the
        # category and a two-line title, colour-coded per category.
        for needle in (
            "const fallback = pUrl ? null : el(\"div\", {",
            "\"v6-serie__fallback v6-serie__fallback--\"",
            "class: \"v6-serie__fallback-title\", text: group.title",
            "fallback,",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, series_entry)
        self.assertIn("media.append(s.fallback || fallbackNode(", video_card)

        # Series search filters locally instead of bouncing to Library.
        self.assertIn('state.view === "series"', self.js)
        self.assertIn('state.seriesQuery = searchInput.value;', self.js)
        # Discovery keeps its own renderers untouched by the Series rebuild.
        self.assertIn("function renderDiscover(host) {", self.js)

        for css_rule in (
            ".v6-serie-head",
            ".v6-serie__hover",
            ".v6-serie__progress",
            ".v6-serie__status--missing",
            ".v6-sd-hero",
            ".v6-sd-season.is-active",
            ".v6-ep__bar",
            ".v6-chip__count",
        ):
            with self.subTest(css_rule=css_rule):
                self.assertIn(css_rule, self.css)

        self.assertIn('data-v6-view="series"', self.html)
        # Series sits under Catalog between Your videos and Playlists.
        nav = self.html.split('<nav class="v6-nav"', 1)[1].split("</nav>", 1)[0]
        self.assertLess(
            nav.index('data-v6-view="library"'),
            nav.index('data-v6-view="series"'),
        )
        self.assertLess(
            nav.index('data-v6-view="series"'),
            nav.index('data-v6-view="discover"'),
        )
        self.assertLess(
            nav.index('data-v6-view="yourvideos"'),
            nav.index('data-v6-view="series"'),
        )
        self.assertLess(
            nav.index('data-v6-view="series"'),
            nav.index('data-v6-view="playlists"'),
        )

    def test_series_detail_uses_the_shared_wide_tabbed_shell(self):
        # Series detail is a wide film-style sheet with tabs, episode Details
        # links into the single-item sheet, and an explicit series-level Manage
        # tab instead of burying grouping inside each episode.
        series_entry = (ROOT / "static" / "ui" / "views" / "series-entry.js").read_text(encoding="utf-8")
        for needle in (
            'import { detailTabs } from "../core/discovery/detail.js";',
            'class: "v6-modal__detail series-sheet"',
            'const PROTECTED_SERIES_CATEGORIES = new Set(["jav", "english_adult", "indo"]);',
            'openSeriesDetailView(ctx, next, modalCtx.activeTab);',
            '{ id: "episodes", label: "Episodes", count: group.total, node: episodesHost }',
            '{ id: "overview", label: "Overview", node: overviewHost }',
            '{ id: "subtitles", label: "Subtitles", count: group.total, node: subtitlesHost }',
            '{ id: "related", label: "Related", node: relatedHost }',
            '{ id: "playlists", label: "Playlists", node: playlistsHost }',
            '{ id: "manage", label: "Manage", node: manageHost }',
            'modalCtx.activeTab = id;',
            'class: "v6-btn v6-btn--sm", type: "button", text: "Details"',
            'onclick: () => openEpisodeDetails(ep)',
            'role: "group", "aria-label": "Select season"',
            '"aria-pressed": isActive ? "true" : "false"',
            'seriesOverviewPanel(ctx, group, data, openEpisodeDetails, refreshOfficialData)',
            'text: "Series identity"',
            'text: "Grouping & TorBox packs"',
            'api("/api/packs/update"',
            'api("/api/packs/reset"',
            'api("/api/series/manage", jsonBody(',
            'manageAction("rename_series"',
            'manageAction("set_category"',
            'manageAction("set_poster"',
            'manageAction("split_pack"',
            'manageAction("remove_grouping")',
            '"/api/tasks/batch-enrich"',
            '"/api/tasks/batch-subtitle"',
            '{ media_ids: ids, force: forceEnrichInput.checked }',
            'params.set("refresh", "1")',
            'data.subtitle_stats',
            'modalCtx.seriesData.packs',
            'text: "Find missing subtitles"',
            'findButton("Find ID subtitle", "id")',
            'findButton("Find EN subtitle", "en")',
            'text: "Shift timing"',
            'api(`/api/media/${ep.id}/subtitle/${language}`',
            'api(`/api/media/${ep.id}/subtitle/${select.value}/shift`',
            'buildSubtitlesPanel(data)',
            'api(`/api/media/${Number(seed.id)}/related?limit=8`',
            'class: "v6-related-grid"',
            'api(`/api/playlists/${target}/items`',
            'api("/api/playlists", jsonBody(',
            'pendingIds = ids.filter((id) => !row || !row.memberIds.has(id))',
            'text: "Refresh playlists"',
            'text: "New playlist from this scope"',
            'class: "v6-sd-overview__provider v6-tagrow"',
            'renderPlaylistsPanel()',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, series_entry)
        for rule in (
            ".v6-modal__detail.series-sheet { display: block; min-width: 0; }",
            ".v6-sd-pack {",
            ".v6-sd-overview .film-story",
            ".v6-sd-coverage {",
            ".v6-sd-sub {",
            ".v6-sd-sub__actions {",
            ".v6-sd-overview__provider {",
            ".v6-sd-playlist-scope {",
            ".series-sheet .v6-related-grid {",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.css)
        ctx = self.js.split("function seriesContext()", 1)[1].split("}", 1)[0]
        for key in ("openMediaDetail", "confirmDialog", "refreshBootstrap", "adoptTask"):
            with self.subTest(ctx_key=key):
                self.assertIn(key, ctx)
        self.assertIn("return { close, modal };", self.js)
        downloads_entry = (ROOT / "static" / "ui" / "views" / "downloads-entry.js").read_text(encoding="utf-8")
        # Cancel follows the server's per-task capability flag instead of a
        # hard-coded task-type allowlist, and the Task Monitor lists every
        # active task with its own Cancel button.
        for needle in (
            'running && task.cancellable ? el("button"',
            "function buildTaskMonitorPanel(ctx)",
            "item.cancellable && !item.cancel_requested",
            'api(`/api/tasks/${encodeURIComponent(item.task_id)}/cancel`',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, downloads_entry)

    def test_series_stage3_identity_specials_and_manage_actions(self):
        # Stage 3: canonical category-scoped keys, a Specials bucket that never
        # reports missing episodes, and Manage fix-match / merge / split actions.
        series_entry = (ROOT / "static" / "ui" / "views" / "series-entry.js").read_text(encoding="utf-8")
        series_groups = (ROOT / "static" / "ui" / "core" / "series-groups.js").read_text(encoding="utf-8")
        for needle in (
            "export function canonicalSeriesKey(item) {",
            "export function seriesGroupKey(item) {",
            'return base.includes(":title:") ? `${base}:${source}` : base;',
            "if (seasonNumber === 0) {",
            "group.specialsCount = group.seasons.has(0)",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, series_groups)
        for needle in (
            "const numberingToggle",
            'params.set("numbering", "absolute")',
            'params.set("series_key", String(canonicalKey))',
            'manageAction("fix_match"',
            'manageAction("merge_series"',
            'manageAction("split_series"',
            "api(`/api/series/match-candidates?",
            'text: "Fix provider match"',
            'text: "Merge & split series"',
            "seasonLabel(sn)",
            "series_meta",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, series_entry)

    def test_hover_reveal_is_scoped_to_adult_and_indo_categories(self):
        # Adult/regional cards reveal the cover on hover/focus; mainstream
        # categories keep the poster visible at rest.
        library_grid = (ROOT / "static" / "ui" / "views" / "library-grid.js").read_text(encoding="utf-8")
        combined_js = self.js + "\n" + library_grid
        for needle in (
            'const HOVER_REVEAL_CATEGORIES = new Set(["jav", "english_adult", "indo"]);',
            'const HOVER_REVEAL_ROXXY_SOURCES = new Set(["jav", "english_adult", "onlyfans"]);',
            'cardClass: "v6-card v6-card--adult v6-card--hover-cover"',
            'revealCover ? " v6-card--hover-cover" : ""',
            "v6-poster-card--cover-static",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, combined_js)
        self.assertGreaterEqual(
            self.js.count('"v6-card v6-card--adult v6-card--hover-cover"'),
            4,
            "adult provider, feed (when adult), catalog finder and Indo cards must all reveal on hover",
        )
        rule = re.search(
            r"\.v6-poster-card--cover-static \.v6-poster-card__media img,[^{]*\{([^}]*)\}",
            self.css,
        )
        self.assertIsNotNone(rule, "static Roxxy cover rule is missing")
        self.assertIn("opacity: 1", rule.group(1))
        self.assertIn("transform: none", rule.group(1))

    def test_smart_indo_finder_tab_and_hover_cover_contract(self):
        # The third discovery tab uses the Indo keyword engine and keeps covers
        # hidden until hover/focus, matching the Roxxy poster grid.
        for needle in (
            '["indo", "Smart Indo Finder"]',
            '["manual", "Manual finder"]',
            "function renderFinderManualTab(",
            'd.tab === "manual"',
            "function renderIndoFinder(",
            "function indoCard(",
            "function indoFeederNode(",
            "function indoIntentNode(",
            "function indoPasteNode(",
            "function indoCatalogBar(",
            "function indoCatalogSection(",
            "function loadIndoCategory(",
            "function openIndoSiteDetail(",
            "function paintIndoSiteDetail(",
            "/api/adult/indo-finder?",
            "/api/adult/indo-site/category?",
            "/api/adult/indo-site/streams?",
            "stream.proxy_url",
            "/api/adult/link/resolve",
            'downloadRequest("webdl_link"',
            '["relevance", "Relevance"]',
            '["duration", "Duration"]',
            '["size", "Size"]',
            '["quality", "Quality"]',
            "v6-card--hover-cover",
            "v6-indo-feeders",
            "v6-indo-paste",
            "item.finder_score",
            'libraryStatusNode(item, { baseClass: "v6-badge" })',
            "Dead link",
            "Download locally → MP4",
            "if (spec.convertMp4) body.convert_mp4 = true;",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js + "\n" + self.download_js)
        finder_block = self.js.split("function renderFinder(host)", 1)[1].split(
            "function renderFinderManualTab(", 1
        )[0]
        self.assertNotIn("finderManualNode()", finder_block)
        indo_card = self.js.split("function indoCard(item)", 1)[1].split(
            "\n  function openAdultManualLink", 1
        )[0]
        # The release link and the "also available on" list live in the detail
        # sheet; the card stays one title, one fact line, one action.
        self.assertNotIn("Release page", indo_card)
        self.assertNotIn("Juga di:", indo_card)
        self.assertNotIn("also_on", indo_card)
        rule = re.search(r"\.v6-card--hover-cover \.v6-card__media img\s*\{([^}]*)\}", self.css)
        self.assertIsNotNone(rule, "Smart Indo Finder cover rule is missing")
        self.assertIn("opacity: 0", rule.group(1))
        for selector in (
            ".v6-card--hover-cover:hover .v6-card__media img",
            ".v6-card--hover-cover:focus-visible .v6-card__media img",
            ".v6-card--hover-cover:focus-within .v6-card__media img",
        ):
            with self.subTest(selector=selector):
                self.assertIn(selector, self.css)
        self.assertIn("@media (hover: none)", self.css)
        self.assertIn(
            ".v6-card--hover-cover .v6-card__media img { opacity: 1; transform: none; }",
            self.css,
        )

    def test_smart_indo_finder_is_isolated_from_english_adult(self):
        # The Indo tab must not advertise or contact English Adult providers.
        for needle in (
            "function indoAutoAddNote(",
            "f.autoAdd = data.auto_add",
            "Indonesian video sites only",
            "English Adult has its own tab",
            "Search sources: ${sites.length} Indonesian video sites",
            "No English Adult site is contacted",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        for banned in ("Cakupan feeder", "ThePornDude", "feeders.live", "feeders.candidates"):
            with self.subTest(banned=banned):
                self.assertNotIn(banned, self.js)
        self.assertNotRegex(
            self.js,
            r"/api/adult/indo-finder\?[^\"`]*providers=",
            "the isolated finder must not forward a provider filter",
        )
        self.assertIn('return downloadRequest("webdl", {', self.js)
        self.assertNotIn('downloadRequest(indo ? "webdl_link"', self.js)

    def test_smart_indo_finder_uses_the_standard_toolbar(self):
        # Smart Indo Finder mirrors the other Discovery tabs: one glass toolbar
        # (sort select + shared search capsule + 18+ exit), a muted meta strip,
        # then the grid. The per-line note wall is folded into <details>.
        indo = self.js.split("function renderIndoFinder(host)", 1)[1].split(
            "function indoCard(item)", 1
        )[0]
        for needle in (
            'class: "v6-discover-toolbar"',
            'sortSelect.className = "v6-sort__select"',
            "discoverySearchCapsule(",
            'class: "v6-discover-meta"',
            "adultGateExitButton()",
            "indoCatalogBar(f)",
            "indoInfoFold(f)",
            "indoFeederNode(f.feeders)",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, indo)
        for legacy in (
            'class: "v6-chips"',
            'class: "v6-chip',
            'class: "v6-section-head"',
            'class: "v6-searchbar"',
            'text: "Reset"',
            "indoAutoAddNote(",
            "indoIntentNode(",
            "Kata kunci ${",
        ):
            with self.subTest(legacy=legacy):
                self.assertNotIn(legacy, indo)

        fold = self.js.split("function indoInfoFold(f)", 1)[1].split(
            "function indoIntentNode(", 1
        )[0]
        for needle in (
            'class: "v6-warning-fold v6-indo-info"',
            "indoIntentNode(f.intent, f.expansion)",
            "indoAutoAddNote(f)",
            "cross-source duplicate",
            "f.smartMessage",
            "f.warnings",
        ):
            with self.subTest(fold_needle=needle):
                self.assertIn(needle, fold)

        catalog = self.js.split("function indoCatalogBar(f)", 1)[1].split(
            "async function loadIndoCategory(", 1
        )[0]
        self.assertIn('class: "v6-discover-toolbar v6-indo-catalog-bar"', catalog)
        self.assertIn("toolbarLead(siteBar, catBar)", catalog)

        for css_rule in (".v6-indo-catalog-bar", ".v6-indo-info"):
            with self.subTest(css_rule=css_rule):
                self.assertIn(css_rule, self.css)

    def test_indo_site_cards_never_offer_torbox(self):
        """A Smart Indo Finder card is a page/metadata card, never a source."""
        card = self.js.split("function indoCard(item)", 1)[1].split("\n  function ", 1)[0]
        # D-21 removed the send button and the WebDL pill from every card, so
        # an Indo page and an Indo torrent look the same on the poster. The
        # capability decision now lives in the detail sheet only.
        self.assertIn("discoveryCardBadges(item)", card)
        for banned in ("canSendWebdl", "Send to TorBox", "adultWebdlBadge", "WebDL", "webdl_link"):
            with self.subTest(banned=banned):
                self.assertNotIn(banned, card)
        detail = self.js.split("function paintIndoSiteDetail(", 1)[1].split(
            "\n  function openAdultProviderDetail", 1
        )[0]
        self.assertNotIn("WebDL", detail)
        self.assertNotIn("webdlButton", detail)
        self.assertIn('foldableInfo("Page & local downloads"', detail)
        paste = self.js.split("function indoPasteNode(", 1)[1].split("\n  function indoCatalogBar", 1)[0]
        self.assertIn("sendBtn.hidden = !supported;", paste)
        self.assertIn("sendBtn.disabled = !supported || !item.page_url;", paste)

    def test_indo_site_detail_enables_per_source_player_bar(self):
        # The resolvable sites' CDNs send no CORS headers, so each source card
        # in an Indo detail must expose the player bar and route Web playback
        # through the same-origin /api/adult/indo-site/stream proxy.
        for needle in (
            "adultStreamSection(\n      streamData && Array.isArray(streamData.streams)",
            "stream.proxy_url",
            "Indo-site CDNs send no CORS headers",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        # The proxy route must exist and accept GET.
        rules = [
            rule for rule in tbh.app.url_map.iter_rules()
            if rule.rule == "/api/adult/indo-site/stream"
        ]
        self.assertEqual(len(rules), 1)
        self.assertIn("GET", rules[0].methods)

    def test_playback_kind_decodes_the_proxy_url_param(self):
        # PornOne serves progressive MP4 behind a query string, so the proxy
        # URL ends with ``.mp4%3Flang%3Den``. ``playbackKind`` must decode the
        # percent-encoded ``url`` param and the stream card must flag the HLS
        # state explicitly, otherwise an MP4 is misrouted through hls.js and the
        # whole file is downloaded without a Range request before it fails.
        playback_module = (ROOT / "static" / "ui" / "views" / "roxxy-playback.js").read_text(encoding="utf-8")
        self.assertIn("export function playbackUrlShape(", playback_module)
        decode_block = playback_module.split("export function playbackUrlShape(", 1)[1]
        decode_block = decode_block.split("export function playbackKind(", 1)[0]
        self.assertIn("[?&]url=([^&]+)", decode_block)
        self.assertIn("decodeURIComponent", decode_block)
        # An MP4 stream carries an explicit is_hls:false flag and the kind
        # helper short-circuits on it instead of guessing from the proxy form.
        # The shared module is now the sole owner: the retired standalone Roxxy
        # surfaces (roxxy-entry.js / roxxy.html) were removed in Fase 9 Slice F.
        self.assertIn('stream && stream.is_hls === false', playback_module)

    def test_home_top10_rails_use_tmdb_and_are_keyboard_accessible(self):
        # The home hero is followed by four TMDb rails. Cards open the standard
        # Discovery detail flow, so they must keep the same keyboard contract as
        # the rest of GUI v6.
        for needle in (
            "function loadHomeTop10(",
            "/api/discover/top10?region=",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        home_entry = (ROOT / "static" / "ui" / "views" / "home-entry.js").read_text(encoding="utf-8")
        for needle in (
            "renderHomeTop10",
            "renderHomeTop10(ctx)",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, home_entry)
        home_rails = (ROOT / "static" / "ui" / "views" / "home-rails.js").read_text(encoding="utf-8")
        for needle in (
            'cardClass: "v6-card v6-card--top10"',
            'el("span", { class: "v6-badge v6-badge--rank", text: `#${rank}` })',
            "openDiscoverDetail(item)",
            "v6-rail-section--top10",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, home_rails)
        self.assertIn(".v6-badge--rank", self.css)
        # The card builder owns keyboard handling and the article attributes.
        video_card = (ROOT / "static" / "ui" / "core" / "video-card.js").read_text(encoding="utf-8")
        for needle in (
            "export function videoCard(",
            'tabindex: s.tabindex === undefined ? "0" : s.tabindex',
            'role: s.role === undefined ? "button" : s.role',
            'event.key !== "Enter" && event.key !== " "',
            "if (s.guardTarget && event.target !== event.currentTarget) return;",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, video_card)
        card = home_rails.split("function renderTop10Card(", 1)[1].split("function renderTop10Rail(", 1)[0]
        self.assertIn("videoCard(decorated, {", card)
        self.assertIn("guardTarget: true", card)
        # Home rail reads are cancellable on navigation so a stale smart/Top 10
        # response cannot overwrite the shell after the view changes.
        smart_block = self.js.split("async function loadSmartHome(", 1)[1].split("function ensureSmartProfile(", 1)[0]
        self.assertIn("new AbortController()", smart_block)
        self.assertIn("signal: controller.signal", smart_block)
        self.assertNotIn('api("/api/smart/home?limit=12")', smart_block)
        top_block = self.js.split("async function loadHomeTop10(", 1)[1].split("function renderHome(host)", 1)[0]
        self.assertIn("new AbortController()", top_block)
        self.assertIn("signal: controller.signal", top_block)
        self.assertIn('if (state.view !== "home") cancelHomeRequests(state);', self.js)
        self.assertIn('renderHomeTop10, renderTasteProfile, cancelHomeRequests } from "./home-rails.js"', home_entry)

    def test_smart_engine_ui_contract(self):
        # Local affinity rails, Smart Indo sort, and related-video panels stay
        # wired to the v1.4 endpoints; the Adults Media Finder no longer shows
        # the smart_prefs panel or personalization chip.
        for needle in (
            "async function loadSmartProfile(",
            "async function loadSmartHome(",
            "/api/smart/home?limit=14&viewing=1",
            "/api/smart/profile",
            '["smart", "For you"]',
            "function relatedGrid(",
            "Find related videos",
            "/related?limit=8",
            "v6-related-card",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        for removed in (
            "function finderSmartNode(",
            'params.set("smart", "1")',
            "Personalisasi",
            "Preferensi dari library, rating, pencarian, dan klasifikasi manual.",
        ):
            with self.subTest(removed=removed):
                self.assertNotIn(removed, self.js)
        # The smart reason line moved off the Discovery cards in D-21; the
        # Library grid keeps it (`library-grid.js` renders `v6-card__reason`).
        library = (ROOT / "static" / "ui" / "views" / "library-grid.js").read_text(encoding="utf-8")
        self.assertIn('class: "v6-card__reason"', library)
        home_entry = (ROOT / "static" / "ui" / "views" / "home-entry.js").read_text(encoding="utf-8")
        for needle in (
            "renderSmartHome",
            "renderSmartHome(ctx)",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, home_entry)
        for needle in (".v6-ds-status", ".v6-related-card", ".v6-related-card__badges", ".v6-card__reason"):
            with self.subTest(css=needle):
                self.assertIn(needle, self.css)
        card = self.js.split("function relatedCard(", 1)[1].split("function relatedGrid(", 1)[0]
        self.assertIn('tabindex: "0"', card)
        self.assertIn('role: "button"', card)
        self.assertIn('event.key !== "Enter" && event.key !== " "', card)
        self.assertIn("if (modal) modal.close();", self.js)

    def test_task_panel_renders_task_buttons(self):
        # A missing spread turned the task chips into "[object HTMLButtonElement]".
        downloads_entry = (ROOT / "static" / "ui" / "views" / "downloads-entry.js").read_text(encoding="utf-8")
        self.assertIn('[["enrich", "Re-enrich Meta"], ["subtitle", "Find subtitles"]]', downloads_entry)
        self.assertIn('["classify", "enrichFilmAdult", "dsCatalog", "selectedKeywords"]', downloads_entry)
        self.assertIn('el("section", { class: "tmh-monitor-actions"', downloads_entry)
        self.assertNotIn('el("details", { class: "tmh-monitor-actions"', downloads_entry)

    def test_global_action_listeners_are_bound_once(self):
        # The prototype embedded a scanBtn listener inside several render
        # functions, growing duplicate handlers on every click.
        self.assertEqual(self.js.count('getElementById("v6-scan-btn")'), 1)
        self.assertEqual(self.js.count('getElementById("v6-sync-btn")'), 1)
        self.assertEqual(self.js.count("searchInput.addEventListener("), 1)

    def test_detail_curation_and_accessibility_controls(self):
        # Playlist chips, process-history retries, persistent subtitle state, and
        # the dialog keyboard/focus contract are all required v6 parity features.
        settings_entry = (ROOT / "static" / "ui" / "views" / "settings-entry.js").read_text(encoding="utf-8")
        library_grid = (ROOT / "static" / "ui" / "views" / "library-grid.js").read_text(encoding="utf-8")
        combined_js = self.js + "\n" + settings_entry + "\n" + library_grid
        for needle in (
            "function subtitleSummary(",
            "async function findSubtitle(",
            "function retryProcessStage(",
            "function runStageRetry(",
            "const mountPlaylistTool = () => {",
            'role: "dialog"',
            '"aria-modal": "true"',
            'event.key === "Escape"',
            'event.key !== "Tab"',
            "previouslyFocused.focus()",
            "function discoveryInLibrary(",
            "d.hideLibrary",
            "function roxxySortedItems(",
            "source.error",
            "activateCard",
            'tabindex: "0"',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, combined_js)

    def test_async_handlers_capture_the_button_before_awaiting(self):
        # ``event.currentTarget`` is null once an async listener yields, so a
        # handler must copy it into a local before awaiting.  Property writes on
        # ``e.currentTarget`` are the exact failure mode found by the jsdom run.
        # The Home bootError retry handler now lives in the native entry module,
        # so scan the entry alongside the controller.
        home_entry = (ROOT / "static" / "ui" / "views" / "home-entry.js").read_text(encoding="utf-8")
        live_js = self.js + "\n" + home_entry
        self.assertNotIn("e.currentTarget.disabled", live_js)
        self.assertNotIn("e.currentTarget.textContent", live_js)
        self.assertNotIn("finally { e.currentTarget", live_js)
        # Three live async handlers still capture the button before awaiting.
        # (This count dropped from 5+ after the v1.8 Fase 3 dead-code sweep
        # deleted never-called Series/Playlists/Downloads duplicates that the
        # old threshold had been counting. The assertNotIn bug guards above are
        # the real protection; this just confirms the live handlers still use
        # the pattern.)
        self.assertGreaterEqual(live_js.count("= e.currentTarget;"), 3)

    def test_notifications_confirm_and_a11y_regressions_stay_fixed(self):
        self.assertNotIn("window.confirm", self.js)
        for needle in (
            "v6-toast-host",
            '"aria-live": "polite"',
            "v6-toast--${tone}",
            "state.bootError",
            "function skeletonGrid(",
            "function confirmDialog(",
            'role: "progressbar"',
            '"aria-current", "page"',
            "clearTimeout(searchTimer)",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        for css_rule in (".v6-toast-host", ".v6-toast--error", ".v6-skeleton", "@keyframes v6-shimmer"):
            with self.subTest(css_rule=css_rule):
                self.assertIn(css_rule, self.css)


    def test_activity_spinner_timeout_and_stage_chips(self):
        # Section 4 UX: a visible spinner for every async command, per-task
        # request timeouts with one automatic GET retry, the full status
        # vocabulary, and per-stage import chips on the Downloads view.
        downloads_entry = (ROOT / "static" / "ui" / "views" / "downloads-entry.js").read_text(encoding="utf-8")
        for needle in (
            "function setApiBusy(",
            "function setButtonBusy(",
            "AbortController",
            'from "./core/v6-api-client.js"',
            "function stageChips(",
            'from "./core/status.js"',
            "operationStatusTone(status)",
            "operationStatusLabel(status)",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        status_module = (ROOT / "static" / "ui" / "core" / "status.js").read_text(encoding="utf-8")
        for needle in (
            "export const LIBRARY_STATUS",
            "export const OPERATION_STATUS",
            "cancelled: { tone: \"cancelled\"",
            "export function statusToneClass(",
        ):
            with self.subTest(status=needle):
                self.assertIn(needle, status_module)
        request_policy = (ROOT / "static" / "ui" / "core" / "v6-request-policy.js").read_text(encoding="utf-8")
        api_client = (ROOT / "static" / "ui" / "core" / "v6-api-client.js").read_text(encoding="utf-8")
        for needle in (
            "export const DEFAULT_REQUEST_TIMEOUT_MS = 0;",
            "export const REQUEST_TIMEOUT_RULES",
            "export function requestTimeoutMs(",
            "export function requestIsCancellable(",
            "export function requestMayRetry(",
            "export function apiTimeoutLabel(",
            "REQUEST_TIMEOUT_RULES",
            "15000",
        ):
            with self.subTest(policy=needle):
                self.assertIn(needle, request_policy)
        # Real actions must not be bounded by a client-side timeout anymore:
        # only status polling keeps a watchdog rule.
        for removed in (
            "api\\/(media|playlists|settings)",
            "api\\/(adult|roxxy)",
            "api\\/(discover|movies|trakt)",
            "api\\/(torbox|webdl)",
        ):
            with self.subTest(removed=removed):
                self.assertNotIn(removed, request_policy)
        for needle in (
            "export function createV6ApiClient(",
            "cancellableRequests",
            "cancelCancellable",
            'lastError.code = "cancelled"',
            'lastError.code = "timeout"',
            'lastError.code = "network_error"',
            'error.code = "http_error"',
            "if (lastError && lastError.cancelled) break;",
            "const attempts = requestMayRetry(options) ? 2 : 1;",
            "onBusy(1)",
            "onBusy(-1)",
        ):
            with self.subTest(client=needle):
                self.assertIn(needle, api_client)
        async_action = (ROOT / "static" / "ui" / "components" / "async-action.js").read_text(encoding="utf-8")
        for needle in (
            "export function operationStateForError(",
            'publish("queued")',
            'publish("running")',
            'publish("completed")',
            'operationStateForError(error)',
            "dataset.operationState",
        ):
            with self.subTest(operation=needle):
                self.assertIn(needle, async_action)
        # Mutations must never be auto-retried, only reads.
        self.assertIn('return method === "GET" || method === "HEAD";', request_policy)
        self.assertNotIn("&& !/\\/(webdl|local\\/start|player\\/play|add-cached|providers\\/[^/]+\\/toggle)/", request_policy)
        # The Downloads view renders the stage checklist for import items.
        self.assertIn("stageChips(item.stages)", downloads_entry)
        self.assertIn("ROXXY_CANCELABLE, loadDownloads, runAsyncAction,", downloads_entry)
        self.assertIn("runAsyncAction(btn", downloads_entry)
        for css_rule in (
            "@keyframes v6-spin",
            ".v6-busy-indicator",
            "html.is-api-busy .v6-busy-indicator",
            ".v6-btn.is-busy::after",
            ".v6-stage-chip--ok",
            ".v6-stage-chip--run",
        ):
            with self.subTest(css_rule=css_rule):
                self.assertIn(css_rule, self.css)

    def test_task_monitor_client_covers_every_task(self):
        # A6: long actions are watched through task-client, the Task Monitor
        # shows every active task, and the global chip reports the count.
        task_client = (ROOT / "static" / "ui" / "core" / "task-client.js").read_text(encoding="utf-8")
        for needle in (
            "export const TASK_POLL_INTERVAL_MS = 1000;",
            "export function setTaskTransport(",
            "export function taskDetailUrl(",
            "export function taskCancelUrl(",
            "export async function startTask(",
            "export async function cancelTask(",
            "export function watchTask(",
            "export async function runMonitoredTask(",
            'error.code = "cancelled"',
            "error.activeTask = error.data.active_task || error.data.task || null;",
            "resolve(task && task.result !== undefined && task.result !== null ? task.result : task);",
        ):
            with self.subTest(task_client=needle):
                self.assertIn(needle, task_client)
        downloads_entry = (ROOT / "static" / "ui" / "views" / "downloads-entry.js").read_text(encoding="utf-8")
        for needle in (
            "function buildTaskMonitorPanel(ctx)",
            "const active = Array.isArray(task.tasks) && task.tasks.length",
            "const recent = Array.isArray(task.recent) ? task.recent.slice(0, 5) : [];",
            "Array.isArray(item.logs) ? item.logs.slice(-5) : []",
            "Number(item.idle_seconds) || 0",
            "idle >= 30",
            '`/api/tasks/${encodeURIComponent(item.task_id)}/cancel`',
            "Recent tasks",
        ):
            with self.subTest(monitor=needle):
                self.assertIn(needle, downloads_entry)
        for needle in (
            'from "./core/task-client.js";',
            "setTaskTransport((path, options) => api(path, options));",
            "function activeTaskList(task)",
            "async function refreshAfterTask(finishedTask)",
            "state.taskSeen",
            "for (const item of finished) await refreshAfterTask(item);",
            "const data = await api(\"/api/tasks\");",
            "tasks running",
            'type === "promo_ads_scan"',
            'type.startsWith("news_")',
        ):
            with self.subTest(gui=needle):
                self.assertIn(needle, self.js)
        for css_rule in (
            ".tmh-task-monitor__list",
            ".tmh-task-monitor__item",
            ".tmh-task-monitor__idle",
            ".tmh-task-monitor__meta",
            ".tmh-task-monitor__recent",
        ):
            with self.subTest(css_rule=css_rule):
                self.assertIn(css_rule, self.css)

    def test_task_conflict_ui_adoption_and_per_item_guards(self):
        # S12/ST-5: 409 payloads adopt the active task in the Task Monitor and
        # per-item provider actions are visibly disabled during matching work.
        api_client = (ROOT / "static" / "ui" / "core" / "v6-api-client.js").read_text(encoding="utf-8")
        self.assertIn("error.activeTask = data.active_task || data.task || null;", api_client)
        for needle in (
            "function activeTaskConflict(kind)",
            "function conflictGuardProps(kind, props)",
            "function adoptConflictTask(err, fallbackLabel)",
            "function processStageGuard(stage)",
            'if (!adoptConflictTask(err, task.label)) toast(err.message, "error");',
            'conflictGuardProps("subtitle", {',
            'conflictGuardProps("enrich", {',
            'conflictGuardProps(guard, {',
            '"/api/tasks/naming-classification"',
        ):
            with self.subTest(ui=needle):
                self.assertIn(needle, self.js)
        self.assertNotIn("auto_enrich", self.js)
        library_actions = (ROOT / "static" / "ui" / "views" / "library-actions.js").read_text(encoding="utf-8")
        for needle in (
            "adoptConflictTask(err)",
            "adoptConflictTask({ activeTask: state.task })",
        ):
            with self.subTest(library_actions=needle):
                self.assertIn(needle, library_actions)
        series_entry = (ROOT / "static" / "ui" / "views" / "series-entry.js").read_text(encoding="utf-8")
        for needle in (
            'ctx.conflictGuardProps("subtitle", props)',
            "ctx.adoptConflictTask(err",
        ):
            with self.subTest(series_entry=needle):
                self.assertIn(needle, series_entry)

    def test_v6_media_contract_fixture_and_normalization(self):
        contract = (ROOT / "static" / "ui" / "core" / "media-contract.js").read_text(encoding="utf-8")
        for needle in (
            "export const LIBRARY_STATES",
            "export const WATCH_STATES",
            "export const OPERATION_STATES",
            "export function normalizeLibraryState(",
            "export function normalizeWatchState(",
            "export function normalizeOperationState(",
            "export function normalizeMediaContract(",
            "export function mediaContractFixture(",
            "in_library: true",
            "was_in_library: true",
            'operation_state: "running"',
        ):
            with self.subTest(contract=needle):
                self.assertIn(needle, contract)
        library = (ROOT / "static" / "ui" / "components" / "library-status.js").read_text(encoding="utf-8")
        source = (ROOT / "static" / "ui" / "components" / "source-display.js").read_text(encoding="utf-8")
        self.assertIn('from "../core/media-contract.js"', library)
        self.assertIn('from "../core/media-contract.js"', source)

    def test_library_card_grid_and_pagination_extracted_to_module(self):
        library_entry = (ROOT / "static" / "ui" / "views" / "library-entry.js").read_text(encoding="utf-8")
        library_grid = (ROOT / "static" / "ui" / "views" / "library-grid.js").read_text(encoding="utf-8")
        for exported in (
            "renderLibraryCard",
            "renderLibraryGrid",
            "renderLibraryPagination",
            "renderLibraryContent",
            "renderLibraryFilters",
        ):
            with self.subTest(exported=exported):
                self.assertIn(exported, library_entry)
        for needle in (
            "export function renderLibraryCard(",
            "export function renderLibraryPagination(",
            "export function renderLibraryGrid(",
            "export function renderLibraryContent(",
            'class: "v6-grid film-grid"',
            'class: "v6-pagination"',
            "state.library.selectMode",
            "state.library.selection",
            "renderLibraryFilters(ctx)",
            "renderLibraryGrid(ctx, pageItems)",
            "renderLibraryPagination(ctx, host, list.length)",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, library_grid)
        self.assertIn('import { durationText, renderLibraryCard, renderLibraryContent } from "./views/library-grid.js";', self.js)
        self.assertIn("return renderLibraryCard(libraryContext(), item, selectable);", self.js)
        self.assertIn("return renderLibraryContent(host, libraryContext());", self.js)
        ctx = self.js.split("function libraryContext()", 1)[1].split("}", 1)[0]
        for key in (
            "appendAll",
            "posterUrl",
            "initials",
            "openMediaDetail",
            "refreshBootstrap",
            "loadMoreCatalog",
            "runTask",
            "AUDIT_BADGE_TEXT",
            "AUDIT_STATUS_LABEL",
            "HOVER_REVEAL_CATEGORIES",
        ):
            with self.subTest(ctx_key=key):
                self.assertIn(key, ctx)

    def test_library_empty_catalog_matches_home_cta(self):
        # Cross-surface consistency (Fase 3): Home and Library must show the same
        # "sync or scan" call-to-action on a fresh, empty catalog instead of a
        # filter-mismatch message, and both must keep the bootLoading/bootError
        # skeleton + retry contract.
        library_grid = (ROOT / "static" / "ui" / "views" / "library-grid.js").read_text(encoding="utf-8")
        for needle in (
            'if (state.bootLoading && !state.items.length) {',
            'skeletonGrid(12, false)',
            '!state.items.length && state.bootError',
            '"Catalog failed to load"',
            'if (!state.items.length) {',
            '"The catalog is empty"',
            'onclick: () => runTask("sync")',
            'onclick: () => runTask("scan")',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, library_grid)
        # The mismatch-only empty state remains for the non-empty-catalog case.
        self.assertIn('"No matching items"', library_grid)
        home_entry = (ROOT / "static" / "ui" / "views" / "home-entry.js").read_text(encoding="utf-8")
        self.assertIn('"The catalog is empty"', home_entry)
        self.assertIn('onclick: () => runTask("sync")', home_entry)
        self.assertIn('onclick: () => runTask("scan")', home_entry)

    def test_downloads_poll_stops_when_idle_and_skips_unchanged_render(self):
        downloads_entry = (ROOT / "static" / "ui" / "views" / "downloads-entry.js").read_text(encoding="utf-8")
        for needle in (
            "export function hasActiveDownloadsWork(",
            "export function downloadsSnapshotKey(",
            "nextKey !== prevKey",
            "hasActiveDownloadsWork(state.downloads, state.task)",
            "stopDownloadsPoll",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, downloads_entry)
        self.assertIn("loadDownloadsView", self.js)
        self.assertIn("hasActiveDownloadsWork(state.downloads, state.task)", self.js)
        self.assertIn('snapshotKey: ""', self.js)


class CardVariantContractTests(unittest.TestCase):
    """Fase 2: one card system, with poster and release-row variants."""

    @classmethod
    def setUpClass(cls):
        cls.card = (ROOT / "static" / "ui" / "core" / "video-card.js").read_text(encoding="utf-8")
        cls.ui = (ROOT / "static" / "ui" / "core" / "v6-ui.js").read_text(encoding="utf-8")
        cls.app = (ROOT / "static" / "ui" / "gui-v6.js").read_text(encoding="utf-8")
        cls.css = CSS_PATH.read_text(encoding="utf-8")

    def test_release_card_is_built_by_the_shared_builder(self):
        for needle in (
            "export function releaseCard(item, spec = {})",
            "variantClass = s.variant ?",
            "v6-card__media--release",
            "v6-card__title--release",
            "v6-card__facts",
            "v6-card__actions",
            "onclick: (event) => event.stopPropagation()",
            "guardTarget: true",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.card)

    def test_nzb_results_use_adult_hover_cover_grid(self):
        block = self.app.split("function finderNzbCard(", 1)[1].split("\n  function ", 1)[0]
        self.assertIn("videoCard(item, {", block)
        self.assertIn("coverAttrs(coverUrlFrom(coverItem))", block)
        self.assertIn("v6-card--adult v6-card--hover-cover", block)
        self.assertIn("discoveryCardBadges(item)", block)
        self.assertNotIn("releaseCard(item, {", block)

    def test_release_loading_state_uses_matching_skeleton(self):
        self.assertIn("export function skeletonReleaseList(", self.ui)
        self.assertIn('class: "v6-skeleton v6-skeleton--release"', self.ui)
        self.assertIn("skeletonReleaseList(6)", self.app)
        for rule in (
            ".v6-card--poster .v6-card__media {",
            ".v6-card--landscape .v6-card__media {",
            ".v6-release-list {",
            ".v6-card--release {",
            ".v6-card__title--release {",
            ".v6-card__actions {",
            ".v6-skeleton--release {",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.css)

    def test_poster_surfaces_opt_into_the_poster_variant(self):
        for rel in (
            "static/ui/views/library-grid.js",
            "static/ui/views/series-entry.js",
            "static/ui/views/trakt-entry.js",
            "static/ui/views/home-rails.js",
        ):
            text = (ROOT / rel).read_text(encoding="utf-8")
            with self.subTest(surface=rel):
                self.assertIn('variant: "poster"', text)

    def test_secondary_text_token_meets_wcag_aa_on_card_background(self):
        match = re.search(r"--v6-text-dim:\s*(#[0-9a-fA-F]{6});", self.css)
        self.assertIsNotNone(match, "--v6-text-dim must be a hex token")
        for name, hex_value in (("dim", match.group(1)), ("muted", "#93a1b7")):
            with self.subTest(token=name):
                ratio = _contrast_ratio(hex_value, "#141b28")
                self.assertGreaterEqual(ratio, 4.5, f"{name} contrast {ratio:.2f} < 4.5")


class DetailTabsContractTests(unittest.TestCase):
    """Fase 3: every detail sheet groups sources behind one tab pattern."""

    @classmethod
    def setUpClass(cls):
        cls.detail = (ROOT / "static" / "ui" / "core" / "discovery" / "detail.js").read_text(encoding="utf-8")
        cls.app = JS_PATH.read_text(encoding="utf-8")
        cls.css = CSS_PATH.read_text(encoding="utf-8")

    def test_shared_tab_primitive_is_accessible(self):
        for needle in (
            "export function detailTabs(",
            'role: "tablist"',
            '"aria-label": ariaLabel',
            'role: "tab"',
            'role: "tabpanel"',
            '"aria-controls": panelId',
            '"aria-labelledby": tabId',
            'aria-selected',
            "ArrowRight",
            "ArrowLeft",
            '"Home"',
            '"End"',
            "tabindex: \"-1\"",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.detail)

    def test_detail_sheets_use_tabs_instead_of_stacked_sections(self):
        self.assertIn("detailTabs([", self.app)
        for needle in (
            'label: "DrunkenSlug NZB"',
            'label: "Cached TorBox"',
            'label: "Direct play (HTML)"',
            'label: "MPV"',
            'label: "VLC"',
            'local: "yt-dlp / aria2c"',
            'direct: "Direct link"',
            'nzb: "NZB"',
            'torrent: "Torrent"',
        ):
            with self.subTest(label=needle):
                self.assertIn(needle, self.app)

    def test_media_playback_tabs_keep_existing_endpoints(self):
        media_detail = self.app.split("async function openMediaDetail(item)", 1)[1]
        action_row = media_detail.split("const actions = el(", 1)[1].split("const playerTabs = detailTabs([", 1)[0]
        # The old stacked player row is gone; each route lives in its own tab.
        self.assertNotIn("Putar VLC/MPV", action_row)
        self.assertNotIn("Putar di Browser", action_row)
        block = self.app.split("const playerTabs = detailTabs([", 1)[1].split("], { ariaLabel:", 1)[0]
        self.assertIn("/api/media/${item.id}/remote-m3u", block)
        self.assertIn("openBrowserPlayer(item)", block)
        self.assertIn('playExternal(item, "mpv")', block)
        self.assertIn('playExternal(item, "vlc")', block)
        # One entry per route: the M3U link moved out of the action row.
        actions = self.app.split("const actions = el(", 1)[1].split("if (torboxButton)", 1)[0]
        self.assertNotIn("remote-m3u", actions)

    def test_tab_styles_exist_for_desktop_and_mobile(self):
        for rule in (
            ".v6-detail-tabs {",
            ".v6-detail-tabs__list {",
            ".v6-detail-tab {",
            ".v6-detail-tab.is-active {",
            ".v6-detail-tabs__panel[hidden]",
            ".v6-detail-tab__count {",
            ".v6-tabs-stack {",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, self.css)
        mobile = self.css.split("@media (max-width: 700px)", 1)[1]
        self.assertIn(".v6-detail-tab {", mobile)

    def test_tabs_only_render_when_a_panel_exists(self):
        self.assertIn("if (!list.length) return null;", self.detail)
        self.assertIn("if (tabbed) list.append(tabbed);", self.app)


def _contrast_ratio(foreground: str, background: str) -> float:
    def channel(value: int) -> float:
        srgb = value / 255.0
        return srgb / 12.92 if srgb <= 0.03928 else ((srgb + 0.055) / 1.055) ** 2.4

    def luminance(value: str) -> float:
        r, g, b = (int(value[i:i + 2], 16) for i in (1, 3, 5))
        return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)

    light, dark = sorted((luminance(foreground), luminance(background)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


class StatusVocabularyTests(unittest.TestCase):
    """Fase 11.3: one status vocabulary for every surface.

    Before this, four dialects lived apart: LIBRARY_STATES in
    components/library-status.js, pill(), the discovery/audit badge, and the
    Roxxy/Finder category badge. The same state could render with a different
    label, tone, or reason depending on the view.
    """

    @classmethod
    def setUpClass(cls):
        cls.status = (ROOT / "static" / "ui" / "core" / "status.js").read_text(encoding="utf-8")
        cls.js = JS_PATH.read_text(encoding="utf-8")
        cls.discovery = (ROOT / "static" / "ui" / "core" / "discovery-index.js").read_text(encoding="utf-8")
        cls.css = CSS_PATH.read_text(encoding="utf-8")

    @staticmethod
    def _strip_comments(source):
        lines = []
        for line in source.splitlines():
            stripped = line.strip()
            if stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*"):
                continue
            lines.append(line)
        return "\n".join(lines)

    def test_library_literals_live_only_in_the_status_module(self):
        for literal in ("IN LIBRARY", "WAS IN LIBRARY", "NOT IN LIBRARY"):
            with self.subTest(literal=literal):
                self.assertIn(literal, self.status)
                self.assertNotIn(literal, self._strip_comments(self.js))
                self.assertNotIn(literal, self._strip_comments(self.discovery))
        views = (ROOT / "static" / "ui" / "views")
        for path in views.glob("*.js"):
            source = self._strip_comments(path.read_text(encoding="utf-8"))
            for literal in ("IN LIBRARY", "WAS IN LIBRARY", "NOT IN LIBRARY"):
                with self.subTest(file=path.name, literal=literal):
                    self.assertNotIn(literal, source)

    def test_every_library_state_exports_label_tone_icon_hint_and_aria(self):
        block = self.status.split("export const LIBRARY_STATUS")[1].split("export function libraryStatusMeta")[0]
        for key in ("label:", "tone:", "icon:", "hint:", "aria:"):
            with self.subTest(key=key):
                self.assertEqual(block.count(key), 3, f"{key} must exist for all three states")

    def test_render_sites_call_the_shared_builders(self):
        # Discovery badge, Roxxy/Finder badge, and the operation pill all route
        # through the shared vocabulary instead of building their own strings.
        self.assertIn("libraryStatusNode(withLibraryState(item, LIBRARY_STATES.IN), {", self.js)
        self.assertIn('baseClass: "v6-badge"', self.js)
        self.assertIn('baseClass: "v6-tag"', self.js)
        self.assertIn("function roxxyLibraryBadge(meta) {", self.js)
        self.assertIn("libraryStatusNode(meta, {", self.js)
        self.assertIn('const tone = statusToneClass("v6-pill", operationStatusTone(status)) || "v6-pill--idle";', self.js)
        self.assertIn("const meta = libraryStatusMeta(LIBRARY_STATES.IN);", self.discovery)
        self.assertIn("const meta = libraryStatusMeta(LIBRARY_STATES.WAS);", self.discovery)

    def test_removal_reasons_have_one_source(self):
        reason = "Local file is missing or may have moved"
        self.assertIn(reason, self.status)
        self.assertNotIn(reason, self._strip_comments(self.js))
        self.assertNotIn(reason, self._strip_comments(self.discovery))
        self.assertIn("removalReasonLabel", self.js)
        self.assertIn("removalReasonLabel", self.discovery)

    def test_tone_map_covers_the_css_families_it_names(self):
        for selector in (
            "library-status--in",
            "library-status--was",
            "v6-badge--ok",
            "v6-badge--was",
            "v6-tag--ok",
            "v6-tag--warn",
            "v6-pill--cancelled",
        ):
            with self.subTest(selector=selector):
                self.assertIn(selector, self.status)
                self.assertIn(selector, self.css)

    def test_operation_metadata_keeps_aliases_and_unknown_states(self):
        for needle in (
            "pending: \"queued\"",
            "needs_review: \"queued\"",
            "canceled: \"cancelled\"",
            "export function operationStatusTone(",
            "export function operationStatusLabel(",
            "export function auditStatusMeta(",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.status)


class AccessibilityContractTests(unittest.TestCase):
    """Fase 11.6: keyboard and screen-reader affordances are part of the shell."""

    @classmethod
    def setUpClass(cls):
        cls.html = HTML_PATH.read_text(encoding="utf-8")
        cls.css = CSS_PATH.read_text(encoding="utf-8")
        cls.js = JS_PATH.read_text(encoding="utf-8")
        cls.ui = (ROOT / "static" / "ui" / "core" / "v6-ui.js").read_text(encoding="utf-8")
        cls.async_action = (ROOT / "static" / "ui" / "components" / "async-action.js").read_text(encoding="utf-8")

    def test_shell_has_a_skip_link_targeting_main(self):
        for needle in (
            'class="v6-skip"',
            'href="#v6-main"',
            "Skip to main content",
            'id="v6-main"',
            'role="main" tabindex="-1"',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.html)
        self.assertIn(".v6-skip:focus", self.css)
        self.assertIn("#v6-main:focus", self.css)

    def test_nav_and_task_chip_expose_state(self):
        self.assertIn('class="v6-nav" id="v6-nav" aria-label="Main navigation"', self.html)
        self.assertIn('id="v6-more-btn" aria-expanded="false" aria-controls="v6-nav"', self.html)
        self.assertIn('class="v6-nav__caret" aria-expanded="false"', self.html)
        self.assertIn('role="status" aria-live="polite" aria-atomic="true"', self.html)
        self.assertIn('"aria-current", "page"', self.js)
        self.assertIn("btn.removeAttribute(\"aria-current\")", self.js)

    def test_modal_is_labelled_and_traps_focus(self):
        for needle in (
            'role: "dialog", "aria-modal": "true"',
            "const focusable = () =>",
            "previouslyFocused.focus()",
            'if (event.key !== "Tab") return;',
            'event.key === "Escape"',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)
        # The dialog title becomes its accessible name.
        self.assertIn('"aria-label": String(title || "Dialog")', self.js)

    def test_async_results_are_announced(self):
        self.assertIn('role: "status", "aria-live": "polite"', self.ui)
        for needle in ('node.setAttribute("aria-busy", "true")', 'node.removeAttribute("aria-busy")'):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.async_action)

    def test_focus_visible_is_defined_globally(self):
        self.assertIn(":focus-visible {", self.css)
        self.assertIn("outline: 2px solid var(--v6-accent);", self.css)


class PagePrimitiveTests(unittest.TestCase):
    """Fase 11.7: one page-header primitive and grouped Settings."""

    @classmethod
    def setUpClass(cls):
        cls.css = CSS_PATH.read_text(encoding="utf-8")
        cls.js = JS_PATH.read_text(encoding="utf-8")
        cls.settings = (ROOT / "static" / "ui" / "views" / "settings-entry.js").read_text(encoding="utf-8")

    def test_page_header_primitive_is_defined(self):
        for needle in (
            ".v6-page-header {",
            ".v6-page-header::after {",
            "background: linear-gradient(90deg, var(--v6-accent), transparent);",
            ".v6-page-header .v6-section-title {",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.css)

    def test_every_plain_view_uses_the_page_header(self):
        self.assertIn('class: "v6-dash__head v6-page-header"', self.js)
        for view in ("library-grid.js", "stats-entry.js", "playlists-entry.js"):
            source = (ROOT / "static" / "ui" / "views" / view).read_text(encoding="utf-8")
            with self.subTest(view=view):
                self.assertIn("v6-section-head v6-page-header", source)
        # Discovery has no duplicate visible page head; the channel tabs are its
        # header. The sr-only h1/h2 keep heading order accessible without adding
        # a visible page head.
        discover = self.js.split("function renderDiscover(host)", 1)[1].split("\n  function ", 1)[0]
        self.assertNotIn("v6-page-header", discover)
        self.assertIn('el("h1", { class: "v6-sr-only", text: "Discovery" })', discover)
        self.assertIn('class: "v6-section-head v6-page-header"', self.js)

    def test_network_panel_separates_dns_from_the_egress_ip(self):
        # A host resolver (Cloudflare/Quad9) fixes DNS-level blocking but never
        # changes the egress IP, so the panel must not read as "DNS = VPN". The
        # DoH-pin and the picture/media proxies keep their own jobs.
        self.assertIn("A local DNS resolver such as Cloudflare", self.settings)
        self.assertIn("not the egress IP", self.settings)
        self.assertIn("IP/SNI blocking still needs a VPN or full-tunnel proxy", self.settings)
        self.assertIn("Without a tunnel, this egress IP matches your ISP IP.", self.settings)
        self.assertNotIn("Use a full-tunnel VPN, then compare", self.settings)

    def test_settings_groups_are_fieldsets_with_pill_legends(self):
        self.assertIn('el("fieldset", { class: "v6-panel v6-panel--fieldset" }', self.settings)
        self.assertIn('el("legend", { class: "v6-legend", text: title })', self.settings)
        for needle in (".v6-panel--fieldset {", ".v6-legend {", ".v6-panel--fieldset > .v6-legend {"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.css)

    def test_drunkenslug_key_precedes_nzbgeek(self):
        # DrunkenSlug is the primary adult indexer, so its key field must come
        # right before NZBGeek and keep its own draft slot.
        index = self.js.index("setting: \"drunkenslug_api_key\"")
        geek = self.js.index("setting: \"nzbgeek_api_key\"")
        self.assertLess(index, geek)
        self.assertIn('drunkenslug: ""', self.settings)
        self.assertIn("has_drunkenslug_api_key", self.js)

    def test_settings_field_names_are_untouched(self):
        # Grouping must be presentational only: every settings input keeps its
        # existing handlers and drafts.
        for needle in (
            "s.keyDrafts",
            "s.indexerDrafts",
            "s.playerPaths",
            "s.localPaths",
            "s.downloadPath",
            "/api/settings",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.settings)

    def test_tpdb_requirement_is_consistent_in_settings_summary_and_copy(self):
        self.assertIn('required: ["torbox_api_key", "tpdb_api_key"].includes(field.setting)', self.settings)
        self.assertIn('hint: field.setting === "tpdb_api_key" ? "Required for adult/JAV metadata lookup."', self.settings)
        self.assertIn("ThePornDB is required for adult/JAV metadata lookup, but not for other workflows.", self.settings)
        self.assertIn('["ThePornDB", cfg.has_tpdb_api_key]', self.settings)
        self.assertIn('`${requiredCount} / ${requiredProviderKeys.length} saved`', self.settings)
        self.assertNotIn("ThePornDB is optional for adult/JAV metadata", self.settings)


    def test_phone_layout_is_three_toolbar_rows_of_40px_targets(self):
        # D-05/D-20b: on a phone the type/order band scrolls sideways, so the
        # toolbar stays three rows of thumb-sized controls.
        self.assertIn("function toolbarLead(", self.js)
        self.assertGreaterEqual(self.js.count("toolbarLead("), 3)
        for needle in (
            ".v6-toolbar__lead {",
            "@media (max-width: 859.98px)",
            ".v6-toggle-row,",
            "min-width: 40px",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.css)
        # A failed cover turns into a labelled placeholder (UX-15).
        self.assertIn(".is-cover-missing > .v6-card__fallback {", self.css)
        self.assertIn(".v6-card__fallback__label {", self.css)


class ColorTokenTests(unittest.TestCase):
    """Fase 11.9: repeated alpha literals are tokens, not copies."""

    @classmethod
    def setUpClass(cls):
        cls.css = CSS_PATH.read_text(encoding="utf-8")
        cls.tokens = dict(
            re.findall(
                r"(--v6-(?:white|black|accent|sky|emerald|amber|rose)-a\d{3}):\s*(rgba\([^)]*\));",
                cls.css,
            )
        )

    def test_alpha_ramp_exists_for_the_shared_families(self):
        self.assertGreaterEqual(len(self.tokens), 30)
        for family in ("white", "accent", "sky", "emerald", "amber", "rose", "black"):
            with self.subTest(family=family):
                self.assertTrue(any(name.startswith(f"--v6-{family}-a") for name in self.tokens))

    def test_every_ramp_variable_is_defined_once(self):
        for name, value in self.tokens.items():
            with self.subTest(token=name):
                self.assertEqual(self.css.count(f"{name}:"), 1)
                self.assertRegex(value, r"^rgba\(\d", )

    def test_no_undefined_ramp_reference(self):
        used = set(re.findall(r"var\((--v6-(?:white|black|accent|sky|emerald|amber|rose)-a\d{3})\)", self.css))
        missing = used - set(self.tokens)
        self.assertEqual(missing, set())
        self.assertGreaterEqual(len(used), 30)

    def test_ramp_replaced_the_bulk_of_alpha_literals(self):
        # 269 literals before; the repeated ones now reference tokens. The ramp
        # definitions themselves hold one literal each, so subtract them.
        raw = len(re.findall(r"rgba\(", self.css)) - len(self.tokens)
        self.assertLess(raw, 130)


if __name__ == "__main__":
    unittest.main()
