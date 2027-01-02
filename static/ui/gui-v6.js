import { toast as sharedToast, progressBar as sharedProgressBar, skeletonGrid as sharedSkeletonGrid, skeletonReleaseList as sharedSkeletonReleaseList } from "./core/v6-ui.js";
import { coverAttrs, coverSrc, coverUrlFrom } from "./core/cover.js";
import { canSendWebdl } from "./core/media-contract.js";
import {
  catalogProvenanceErrorMessage,
  catalogReferenceDecision,
  renderCatalogProvenance,
} from "./core/catalog-provenance.js";
import { badgeRow, coverImage, fallbackNode, releaseCard, subLine, videoCard } from "./core/video-card.js";
import { foldableInfo, providerNote, renderCatalog } from "./core/discovery/catalog.js";
import { coverSearchNode, detailHead, detailInfo, detailPoster, detailSection, detailTagRow, detailTabs, sourceTabs, setDetailCover } from "./core/discovery/detail.js";
import { downloadRequest } from "./core/discovery/download.js";
import { renderSeriesView, openSeriesDetailView } from "./views/series-entry.js";
import { taskDisplay, renderDownloadsView, loadDownloadsView, hasActiveDownloadsWork } from "./views/downloads-entry.js";
import { renderSettingsView } from "./views/settings-entry.js";
import { loadIntelligenceView, renderIntelligenceView } from "./views/intelligence-entry.js";
import { renderStatsView } from "./views/stats-entry.js";
import { renderPlaylistsView } from "./views/playlists-entry.js";
import { renderTraktView, cancelTraktRequests } from "./views/trakt-entry.js";
import { renderHomeView, renderHomeContent, bookmark, journal, savedTitles } from "./views/home-entry.js";
import { renderLibraryView } from "./views/library-entry.js";
import { createClassificationTools } from "./views/classification-tools.js";
import { durationText, renderLibraryCard, renderLibraryContent } from "./views/library-grid.js";
import { renderLibraryFilters } from "./views/home-library-components.js";
import { cancelHomeRequests } from "./views/home-rails.js";
import { renderRoxxyView } from "./views/roxxy-native-entry.js";
import { loadNewsFeed, renderNewsView, resetNewsCategory } from "./views/news-entry.js";
import {
  finderManualNode as renderFinderManual,
  finderAvailabilityPanel as renderFinderAvailabilityPanel,
  finderSendSource as sendFinderSource,
  runManualAvailability as runFinderManualAvailability,
} from "./views/finder-manual.js";
import {
  renderBulkBar as renderBulkBarModule,
  renderSubtitleAuditPanel as renderSubtitleAuditPanelModule,
  startSubtitleAudit as startSubtitleAuditModule,
  loadSubtitleAuditResults as loadSubtitleAuditResultsModule,
  toggleSelectPage as toggleSelectPageModule,
  toggleSelectFiltered as toggleSelectFilteredModule,
  bulkPlay as bulkPlayModule,
  bulkSetWatched as bulkSetWatchedModule,
  bulkAddToPlaylist as bulkAddToPlaylistModule,
  bulkCreatePlaylist as bulkCreatePlaylistModule,
} from "./views/library-actions.js";
import { sourceFactsNode, sourceLinkNode, groupedSourceNodes, sourceGroupKey, capabilityNote } from "./components/source-display.js";
import { libraryStatusNode, withLibraryState, LIBRARY_STATES } from "./components/library-status.js";
import { libraryStatusMeta, operationStatusLabel, operationStatusTone, removalReasonLabel, statusToneClass, subtitleKindMeta, subtitleProviderStateText } from "./core/status.js";
import { runAsyncAction } from "./components/async-action.js";
import { createV6ApiClient } from "./core/v6-api-client.js";
import { setTaskTransport } from "./core/task-client.js";
import { dsBrowseAddedIds, dsBrowseJump, dsCardCoverNote, dsCoverErrorFallback, dsCoverPlan, dsSiblingCoverLabel, dsSiblingDetailItem, dsUploadCount } from "./core/ds-browse.js";
import {
  normalizeRoxxyManifest,
  roxxyCatalogKey as sharedRoxxyCatalogKey,
  roxxySupportsSearch as sharedRoxxySupportsSearch,
  roxxyRequiredGenre as sharedRoxxyRequiredGenre,
  roxxyFileSizeBytes as sharedRoxxyFileSizeBytes,
  sortRoxxyItems as sharedSortRoxxyItems,
} from "./views/roxxy-catalog.js";
import {
  roxxyDownloadMeta as sharedRoxxyDownloadMeta,
  roxxyPlayableSubtitles as sharedRoxxyPlayableSubtitles,
  playbackUrlShape as sharedPlaybackUrlShape,
  playbackKind as sharedPlaybackKind,
} from "./views/roxxy-playback.js";

/* ==========================================================================
   TorBox Media Hub — GUI v6 Modern Cinema Catalog (Zero-CDN)
   --------------------------------------------------------------------------
   Contract rules:
   - Every /api/... path in this file must exist in app.py. The test
     tests/test_gui_v6_contract.py parses these literals and asserts it.
   - Views render from state; event listeners are bound once in boot().
   - No CDN, no framework, no build step.
   ========================================================================== */
(function () {
  "use strict";

  const PAGE_SIZE = 36;
  const SERIES_CATEGORIES = new Set(["tv_show", "anime", "donghua"]);
  const CAT_LABELS = {
    all: "All",
    general_movie: "Movie",
    tv_show: "TV series",
    anime: "Anime",
    donghua: "Donghua",
    jav: "JAV",
    indo: "Indo",
    indo_movie: "Indo movie",
    english_adult: "English adult",
    uncategorized: "Uncategorized",
  };
  // Cover-reveal policy for GUI v6 cards: adult/regional categories keep the
  // cover hidden until hover or keyboard focus.  Mainstream movies, series,
  // anime, donghua (and Indonesian movies, which are not adult content) keep
  // the poster visible at rest.  Roxxy applies the same rule by source key.
  const HOVER_REVEAL_CATEGORIES = new Set(["jav", "english_adult", "indo"]);
  const HOVER_REVEAL_ROXXY_SOURCES = new Set(["jav", "english_adult", "onlyfans"]);
  const VIEWS = new Set([
    "home", "library", "yourvideos", "discover", "news", "trakt", "series", "roxxy", "playlists",
    "downloads", "intelligence", "stats", "settings",
  ]);
  // Views that render discovery candidates with an IN/WAS/NOT IN LIBRARY badge.
  // Those badges match against the whole catalog, so the catalog is drained
  // before they are trusted (see the drain in `showView`).
  const BADGE_VIEWS = new Set(["home", "discover", "trakt"]);
  // Path routing: every view is a real URL so menu items can be opened in a
  // new browser tab (right click / middle click / Ctrl+click) and bookmarked.
  // The server registers the same paths in routes_pages.py.
  const VIEW_ROUTES = Object.freeze({
    home: "/",
    library: "/library",
    yourvideos: "/yourvideos",
    series: "/series",
    discover: "/discover",
    news: "/news",
    trakt: "/trakt",
    roxxy: "/feed-video",
    playlists: "/playlists",
    downloads: "/downloads",
    intelligence: "/intelligence",
    stats: "/stats",
    settings: "/settings",
  });
  const DISCOVER_TABS = new Set([
    "mainstream", "movies", "adult", "feeds", "finder", "selected",
    "drunkenslug", "indo", "manual",
  ]);
  const VIEW_TITLES = Object.freeze({
    home: "Home",
    library: "Catalog",
    yourvideos: "Your videos",
    series: "Series",
    discover: "Discovery",
    news: "News",
    trakt: "Trakt",
    roxxy: "Video feeds",
    playlists: "Playlists",
    downloads: "Downloads",
    intelligence: "Intelligence",
    stats: "Statistics",
    settings: "Settings",
  });
  const TASKS = {
    sync: { path: "/api/tasks/sync-torbox", label: "Sync TorBox Cloud" },
    scan: { path: "/api/tasks/scan-local", label: "Scan local folders" },
    retryCloud: { path: "/api/tasks/retry-cloud-inspection", label: "Retry cloud inspection" },
    classify: { path: "/api/tasks/naming-classification", label: "Reclassify pending" },
    enrich: { path: "/api/tasks/batch-enrich", label: "Enrich metadata" },
    enrichFilmAdult: { path: "/api/tasks/batch-enrich-film-adult", label: "Enrich film-adult" },
    gradualEnrich: { path: "/api/tasks/gradual-reenrich", label: "Re-enrich gradually" },
    dsCatalog: { path: "/api/tasks/sync-drunkenslug-catalog", label: "Sync DrunkenSlug catalog" },
    selectedKeywords: { path: "/api/tasks/sync-selected-keywords", label: "Sync Selected keywords" },
    subtitle: { path: "/api/tasks/batch-subtitle", label: "Search subtitles" },
  };
  const QUALITY_TOKENS = [
    [/\b(2160p|4k|uhd)\b/i, 2160],
    [/\b(1440p|qhd)\b/i, 1440],
    [/\b(1080p|fhd|fullhd)\b/i, 1080],
    [/\b(720p)\b/i, 720],
    [/\b(576p|540p)\b/i, 576],
    [/\b(480p|sd)\b/i, 480],
    [/\b(360p)\b/i, 360],
  ];
  const QUALITY_LABEL = {
    2160: "4K", 1440: "1440p", 1080: "1080p", 720: "720p",
    576: "576p", 480: "480p", 360: "360p",
  };
  const PLAYER_LABELS = { vlc: "VLC", mpv: "MPV", custom: "Custom Player" };
  // Shared with GUI v2 so an 18+ confirmation carries across both surfaces.
  const ADULT_GATE_KEY = "tbh_adult_v2_gate";
  const ADULT_STATUS_LABEL = {
    ok: "active",
    cooldown: "temporary cooldown",
    blocked: "blocked",
    search_only: "search only",
    disabled: "disabled",
    mode_unsupported: "mode unsupported",
  };
  // Registry-site search orders understood by adult_site_search.  Relevance is
  // the default because most public site searches are relevance-ranked.
  const FINDER_ORDERS = [
    ["relevance", "Relevant"],
    ["recent", "Newest"],
    ["popular", "Popular"],
  ];
  // Roxxy addons and the Library category each one writes on import.  The
  // server re-derives the category from `_roxxySource`, so this map exists for
  // the submission payloads and for readable UI labels.
  const ROXXY_SOURCES = [
    { key: "jav", label: "JAV", category: "jav" },
    { key: "english_adult", label: "English Adult", category: "english_adult" },
    { key: "onlyfans", label: "OnlyFans", category: "english_adult" },
    { key: "indo_movie", label: "Indonesia Movies", category: "indo_movie" },
    { key: "donghua", label: "Donghua", category: "donghua" },
  ];
  const ROXXY_SOURCE_LABELS = Object.fromEntries(ROXXY_SOURCES.map((s) => [s.key, s.label]));
  const ROXXY_CATEGORY = Object.fromEntries(ROXXY_SOURCES.map((s) => [s.key, s.category]));
  const ROXXY_PAGE_SIZE = 100;
  // The same localStorage key as the standalone /roxxy page keeps the filter,
  // tab and sort choices stable across reloads on both surfaces.
  const ROXXY_UI_STATE_KEY = "tbh.roxxy.ui.v1";
  const ROXXY_SORTS = new Set(["default", "recent", "size", "title", "year", "rating"]);
  const ROXXY_SORT_OPTIONS = [
    ["default", "Source order"],
    ["recent", "Newest"],
    ["size", "Largest size"],
    ["title", "Title A-Z"],
    ["year", "Newest year"],
    ["rating", "Highest rating"],
  ];
  const ROXXY_CANCELABLE = new Set(["queued", "downloading", "starting", "running"]);
  let roxxyPersistTimer = 0;
  const SECRET_FIELDS = [
    { draft: "torbox", setting: "torbox_api_key", flag: "has_torbox_api_key", label: "TorBox API Key", hint: "Required for Sync Cloud, cache checks, and streaming.", docs: "https://torbox.app/settings?section=account", docsLabel: "TorBox Settings" },
    { draft: "tpdb", setting: "tpdb_api_key", flag: "has_tpdb_api_key", label: "ThePornDB API Key", hint: "Optional for English Adult and JAV metadata.", docs: "https://theporndb.net/user/api-tokens", docsLabel: "ThePornDB API Tokens" },
    { draft: "stashdb", setting: "stashdb_api_key", flag: "has_stashdb_api_key", label: "StashDB API Key", hint: "Optional English Adult fallback after ThePornDB (stash-box GraphQL).", docs: "https://guidelines.stashdb.org/docs/faq_getting-started/stashdb/accessing-stashdb/", docsLabel: "Accessing StashDB" },
    { draft: "drunkenslug", setting: "drunkenslug_api_key", flag: "has_drunkenslug_api_key", label: "DrunkenSlug API Key", hint: "Main NZB indexer for Adults Media Finder. Test runs a real search, then reads caps for XXX (6000) categories.", docs: "https://drunkenslug.com/apihelp", docsLabel: "DrunkenSlug API Help" },
    { draft: "nzbgeek", setting: "nzbgeek_api_key", flag: "has_nzbgeek_api_key", label: "NZBGeek API Key", hint: "Optional premium NZB indexer for new episodes. Test with the Test button to read caps and XXX categories.", docs: "https://nzbgeek.info", docsLabel: "NZBGeek" },
    { draft: "nzbfinder", setting: "nzbfinder_api_key", flag: "has_nzbfinder_api_key", label: "NZBFinder API Key", hint: "Optional. Only works with a premium NZBFinder account; free-account keys are rejected.", docs: "https://nzbfinder.ws", docsLabel: "NZBFinder" },
    { draft: "newznab", setting: "newznab_api_key", flag: "has_newznab_api_key", label: "Newznab API Key", hint: "Optional. Paired with the Newznab/Jackett URL in the Indexer panel; Test connection also reports XXX categories.", urlDraft: "newznabUrl", docs: "https://github.com/Jackett/Jackett", docsLabel: "Jackett" },
    { draft: "prowlarr", setting: "prowlarr_api_key", flag: "has_prowlarr_api_key", label: "Prowlarr API Key", hint: "Optional. Prowlarr bridges torrents and NZB; Test connection reads the indexer list and XXX categories.", urlDraft: "prowlarrUrl", docs: "https://prowlarr.com", docsLabel: "Prowlarr" },
    { draft: "opensubtitles", setting: "opensubtitles_api_key", flag: "has_opensubtitles_api_key", label: "OpenSubtitles API Key", hint: "Optional fallback for EN/ID subtitles.", docs: "https://www.opensubtitles.com/consumers", docsLabel: "OpenSubtitles" },
    { draft: "subdl", setting: "subdl_api_key", flag: "has_subdl_api_key", label: "SubDL API Key", hint: "Optional. Recommended for EN/ID subtitles, adult/alternative releases, and non-English titles (e.g. Czech).", docs: "https://subdl.com/panel/api", docsLabel: "SubDL" },
    { draft: "trakt", setting: "trakt_client_id", flag: "has_trakt_client_id", label: "Trakt Client ID", hint: `Created at app.trakt.tv/settings/apps. Register the Redirect URI ${window.location.origin}/api/trakt/callback. No Client Secret (PKCE).`, docs: "https://app.trakt.tv/settings/apps", docsLabel: "Trakt Apps" },
  ];

  // Tautan dokumentasi tempat pengguna membuat API key masing-masing provider.
  const TMDB_DOCS_URL = "https://www.themoviedb.org/settings/api";

  const state = {
    view: "home",
    q: "",
    cat: "all",
    page: 1,
    bootLoading: false,
    bootError: "",
    items: [],
    marks: [],
    // Server-side catalog totals. state.items holds only the first page(s) of
    // the catalog, so display aggregates must come from these counters.
    catalogTotal: 0,
    catalogLoaded: 0,
    catalogHasMore: false,
    catalogLoading: false,
    playlists: [],
    stats: null,
    env: null,
    setup: null,
    settingsSection: "",
    task: null,
    taskTimer: null,
    taskLabel: "",
    homeTop: { loading: false, loaded: false, error: "", region: "US", sections: [] },
    taste: { loading: false, loaded: false, error: "", profile: null, controller: null },
    smart: {
      profile: null, loading: false, error: "",
      home: { loading: false, loaded: false, error: "", message: "", rails: [] },
    },
    discover: {
      tab: "mainstream",
      dsSub: "finder",
      cat: "general_movie", feed: "trending", q: "", hideLibrary: false,
      items: [], loading: false, loaded: false, offset: 0, hasMore: false, error: "",
      pending: false, loadKey: "",
      adult: {
        approved: false,
        providers: [], modes: [], providersLoading: false,
        provider: "all", mode: "popular", q: "",
        items: [], warnings: [], loading: false, loaded: false, error: "",
        page: 1, hasMore: false, loadedKey: "", pending: false,
        healthOpen: false, healthBusy: "",
      },
      drunkenslug: {
        approved: false,
        q: "", draft: "", order: "newest",
        items: [], page: 1, hasMore: false, loading: false, loadingPage: 0,
        loadingAction: "", pending: null, error: "", errorPage: 0, hint: "",
        message: "", configured: null, loadedKey: "",
        status: null, statusLoading: false, statusLoaded: false, statusError: "",
        statusOpen: null,
        total: 0, coveredPages: 0, fromCache: false, stale: false,
        expired: false, scopeHasMore: true, lastFetched: "",
        lastScanAt: "", nextPage: 0, pageFetchedAt: "", newIds: new Set(),
      },
      finder: {
        approved: false,
        sites: [], contentLabels: {}, kindLabels: {},
        sitesLoading: false, sitesLoaded: false, sitesError: "",
        siteId: "", siteIds: [], content: "all", q: "",
        order: "relevance",
        items: [], loading: false, loaded: false, error: "",
        configured: null, message: "", page: 1, hasMore: false,
        manualSites: [], warnings: [], siteReport: [],
        loadedKey: "", pending: false,
        catalogMode: false, catalogSyncing: false, catalogState: null,
        catalogOverview: null,
        manual: {
          q: "", content: "all", open: false, loading: false, error: "",
          data: null, stage2: null, sent: new Set(), sending: "", requestKey: "",
        },
      },
      selected: {
        approved: false,
        cards: [], loading: false, loaded: false, error: "", total: 0, note: "",
        cardId: "", keyword: "", label: "", coverUrl: "",
        order: "relevance",
        items: [], loadingResults: false, resultsLoaded: false, resultsError: "",
        configured: null, message: "", hint: "", page: 1, hasMore: false,
        loadedKey: "", pending: false,
        catalogOverview: null, catalogState: null, refreshCatalog: false,
      },
      indo: {
        items: [], warnings: [], loading: false, loaded: false, error: "",
        page: 1, hasMore: false, loadedKey: "", pending: false,
        sort: "relevance", q: "", queries: [], feeders: null,
        intent: null, expansion: null, duplicates: 0,
        smartMessage: "", sites: "", siteOptions: [], autoAdd: null,
        catalog: {
          site: "", cat: "", page: 1, items: [], loading: false, loaded: false,
          error: "", hasMore: false, key: "", label: "", open: false,
        },
        paste: { url: "", loading: false, error: "", item: null, sending: false, result: "" },
      },
      feeds: {
        feedId: "best_all_time",
        defs: [], defsLoaded: false, defsLoading: false, defsError: "",
        preferences: null, hasSignals: false,
        items: [], warnings: [], providers: [],
        loading: false, loaded: false, loadedKey: "", error: "",
        message: "", needsPreferences: false, hasMore: false, pending: "",
        page: 1,
        movieSearch: {
          q: "", loading: false, loaded: false, results: [],
          providers: [], warnings: [], error: "", message: "", open: false,
        },
      },
      curated: {
        main: "general_movies", sub: "",
        mains: [], mainsLoaded: false, mainsLoading: false, mainsError: "",
        items: [], providers: [], loading: false, loadingMore: false,
        loadedKey: "", error: "", message: "", builtAt: "",
        hasMore: false, crawl: { page: 0, total_pages: 0, complete: true }, paged: false,
        filters: { q: "", yearFrom: "", yearTo: "", ratingMin: "", genre: "", genreMode: "or", director: "", cast: "", durationMin: "", durationMax: "", metadata: "all", sort: "rank" },
        page: 1, serverPaged: false, resultTotal: 0, resultPages: 0,
      },
    },
    downloads: {
      loading: false, lastLoaded: 0, watch: null, task: null,
      queue: [], library: [], error: "", timer: null, snapshotKey: "",
      refreshExisting: false,
    },
    seriesCat: "all",
    seriesQuery: "",
    seriesGaps: false,
    news: {
      category: "general",
      type: "all",
      q: "",
      articles: [],
      picks: [],
      keywords: [],
      sources: [],
      lastSync: null,
      needsRefresh: false,
      refreshing: false,
      refreshTaskId: "",
      autoRefreshCategory: "",
      loading: false,
      loaded: false,
      loadedKey: "",
      error: "",
    },
    trakt: {
      status: { configured: false, connected: false, username: "", expires_at: 0 },
      tab: "recommended",
      items: [],
      searchQuery: "",
      searchType: "movie",
      searchItems: [],
      searchLoading: false,
      searchError: "",
      searchController: null,
      loading: false,
      loadedTab: "",
      cache: { recommended: null, watchlist: null, liked: null },
      error: "",
      listUser: "",
      listSlug: "",
      listItems: [],
      listLoading: false,
      listError: "",
    },
    library: {
      sort: "newest",
      filters: {
        scope: "all", source: "all", quality: "all", watched: "all",
        sub: "all", meta: "all", poster: "all", review: "all", subq: "all",
        genre: "", director: "", cast: "",
      },
      selectMode: false,
      selection: new Set(),
      pageIds: [],
      playlistTarget: "",
      newPlaylistName: "",
      busy: "",
      peopleFacets: {},
      peopleFacetTotal: -1,
      audit: { summary: null, results: [], byId: {}, busy: false, error: "" },
    },
    intelligence: { data: null, loading: false, loadedAt: 0, error: "", deletions: null, deletionsError: "" },
    settings: {
      data: null, loading: false, saving: false, busy: "", error: "",
      player: "vlc", playerPaths: { vlc: "", mpv: "", custom: "" },
      customArgs: "", localPaths: "", indonesian: false,
      downloadPath: "", downloadDefault: "",
      keyDrafts: { torbox: "", tpdb: "", nzbgeek: "", nzbfinder: "", newznab: "", prowlarr: "", opensubtitles: "" },
      indexerDrafts: { newznabUrl: "", prowlarrUrl: "" },
      tmdbDraft: "",
      indexerHealth: { busy: false, rows: [], error: "", checkedAt: 0 },
      coverHealth: { busy: false, sweepBusy: false, sweepStopBusy: false, data: null, error: "", checkedAt: 0 },
      egress: { busy: false, data: null, error: "", checkedAt: 0 },
    },
    roxxy: {
      loaded: false, loading: false, error: "",
      sources: [], catalogs: [],
      source: "english_adult", catalogKey: "", genre: "", query: "",
      searchAll: false, sort: "default",
      items: [], skip: 0, hasMore: false, pageLoading: false,
      searchState: null, requestId: 0,
      providerTypes: null,
    },
  };

  /* ------------------------------- Utilities ------------------------------ */

  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v === null || v === undefined || v === false) continue;
        if (k === "text") node.textContent = String(v);
        else if (k === "class") node.className = String(v);
        else if (k === "dataset" && typeof v === "object") Object.assign(node.dataset, v);
        else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
        else if (v === true) node.setAttribute(k, "");
        else node.setAttribute(k, String(v));
      }
    }
    for (const c of children) {
      if (c !== null && c !== undefined && c !== false) node.append(c);
    }
    return node;
  }

  function isRenderable(value) {
    return value !== null && value !== undefined && value !== false;
  }

  // Direct DOM writes convert null/undefined into the literal text "null".
  // Always mount optional children through these two helpers.
  function appendAll(host, ...children) {
    host.append(...children.filter(isRenderable));
  }

  function mountAll(host, ...children) {
    host.replaceChildren(...children.filter(isRenderable));
  }

  let pendingApi = 0;
  let pendingVisibleApi = 0;
  const clickBusyButtons = new Set();
  let clickCandidates = [];
  let heroCarouselDestroy = null;
  let heroSlideIndex = 0;
  let baseTitle = document.title;
  let apiClient = null;

  function updateActivityTitle(status) {
    const task = status || state.task || {};
    const download = state.downloads && state.downloads.task;
    const active = task && (task.running || task.status === "running" || task.status === "downloading")
      ? task : (download && (download.running || download.status === "downloading") ? download : null);
    const value = active ? Number(active.progress ?? active.percent ?? active.percentage) : NaN;
    const label = Number.isFinite(value) ? ` ${Math.round(Math.max(0, Math.min(100, value)))}%` : "";
    document.title = pendingApi > 0 ? `◌${label} ${baseTitle}` : (active ? `▶${label} ${baseTitle}` : baseTitle);
  }

  // Remember the button that started a request burst so its own ring can spin.
  // Clicks that do not issue a request (tabs, modal openers) simply expire.
  document.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target.closest("button") : null;
    if (!target) return;
    clickCandidates.push(target);
    setTimeout(() => {
      clickCandidates = clickCandidates.filter((button) => button !== target);
    }, 1500);
  }, true);

  function clearClickBusyButtons() {
    clickBusyButtons.forEach((button) => {
      button.classList.remove("is-busy");
      button.removeAttribute("aria-busy");
    });
    clickBusyButtons.clear();
  }

  function markClickBusyButton() {
    const button = clickCandidates[clickCandidates.length - 1];
    if (!button || !button.isConnected) return;
    button.classList.add("is-busy");
    button.setAttribute("aria-busy", "true");
    clickBusyButtons.add(button);
  }

  // Explicit per-command spinner. Handlers can call setButtonBusy(btn, true)
  // before an await and setButtonBusy(btn, false) in their finally block.
  function setButtonBusy(button, busy) {
    if (!button || !button.classList) return;
    if (busy) {
      button.classList.add("is-busy");
      button.setAttribute("aria-busy", "true");
    } else {
      button.classList.remove("is-busy");
      button.removeAttribute("aria-busy");
    }
  }

  function setApiBusy(delta, silent) {
    const before = pendingApi;
    pendingApi = Math.max(0, pendingApi + delta);
    if (!silent) {
      pendingVisibleApi = Math.max(0, pendingVisibleApi + delta);
    }
    const busy = pendingVisibleApi > 0;
    document.documentElement.classList.toggle("is-api-busy", busy);
    if (busy) {
      if (before === 0) markClickBusyButton();
    } else {
      clearClickBusyButtons();
      clickCandidates = [];
    }
    updateActivityTitle();
  }

  apiClient = createV6ApiClient({
    onBusy: setApiBusy,
    onActivity: updateActivityTitle,
  });
  const rawApi = apiClient.api;
  const DOWNLOAD_SUBMIT_RE = /^\/api\/(?:download\/submit|torbox\/add|local-download\/start|webdl\/submit|adult\/link|adult\/local-download)/i;
  async function api(path, options) {
    const method = String((options && options.method) || "GET").toUpperCase();
    const isDownloadSubmit = method === "POST" && DOWNLOAD_SUBMIT_RE.test(String(path || ""));
    if (isDownloadSubmit) {
      state.downloads.liveSending = true;
      state.downloads.liveDismissed = false;
      renderLiveDownloadMonitor();
    }
    try {
      const data = await rawApi(path, options);
      if (isDownloadSubmit && data && data.ok !== false) {
        state.downloads.liveRecent = {
          title: (data.title || data.name || "Download queued"),
          at: Date.now(),
        };
        triggerDownloadMonitor();
      }
      return data;
    } finally {
      if (isDownloadSubmit) {
        state.downloads.liveSending = false;
        renderLiveDownloadMonitor();
      }
    }
  }

  function jsonBody(obj) {
    return { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(obj || {}) };
  }

  setTaskTransport((path, options) => api(path, options));

  const toast = sharedToast;
  // Shared module contracts: v6-toast-host, "aria-live": "polite", v6-toast--${tone}, role: "progressbar".
  // function skeletonGrid() and function confirmDialog() now live in core/v6-ui.js.

  function numberLabel(value) {
    const n = Number(value) || 0;
    return n.toLocaleString("en-GB");
  }

  function formatBytes(b) {
    const n = Number(b) || 0;
    if (n <= 0) return "";
    const u = ["B", "KB", "MB", "GB", "TB"];
    let i = 0; let v = n;
    while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
    return `${v.toFixed(v >= 10 || i === 0 ? 0 : 1)} ${u[i]}`;
  }

  function pct(value, total) {
    const d = Number(total) || 0;
    if (d <= 0) return 0;
    return Math.min(100, Math.max(0, (Number(value) || 0) / d * 100));
  }

  function normalizeProgress(value) {
    const n = Number(value) || 0;
    return n <= 1 ? n * 100 : n;
  }

  function initials(text) {
    return String(text || "TM").replace(/[^\p{L}\p{N}\s]/gu, " ").trim().split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0] || "").join("").toUpperCase() || "TM";
  }

  function posterUrl(item) {
    if (!item || item.id == null) return "";
    // Library covers come from the server-side poster cache, exactly like GUI
    // v2. Hotlinking TMDb/AniList from the catalog would leak the viewer's IP
    // and break on hotlink-protected CDNs.
    if (!item.has_poster) return "";
    const version = item.updated_at || "";
    return `/api/media/${item.id}/poster${version ? `?v=${encodeURIComponent(version)}` : ""}`;
  }

  /* Discovery badges mirror GUI v2: match a discovery row against Library
     entries first, then against removed-title tombstones. Canonical TMDb /
     AniList IDs win; title+year is the fallback signal. */
  let discoveryLibraryCache = { items: null, count: -1, byCategory: null };
  let discoveryTombstoneCache = { marks: null, count: -1, byCategory: null };

  function normalizeMatchText(value) {
    return String(value || "")
      .normalize("NFKC")
      .toLowerCase()
      .replace(/[._-]+/g, " ")
      .replace(/[^\p{L}\p{N}\s]/gu, " ")
      .replace(/\s+/g, " ")
      .trim();
  }

  function buildDiscoveryIndex(rows) {
    const byCategory = new Map();
    for (const row of rows) {
      const category = String(row.content_category || "").toLowerCase();
      if (!category) continue;
      let bucket = byCategory.get(category);
      if (!bucket) {
        bucket = { tmdb: new Map(), anilist: new Map(), code: new Map(), exact: new Map(), rows: [] };
        byCategory.set(category, bucket);
      }
      const tmdb = String(row.tmdb_id || "").trim();
      if (tmdb) bucket.tmdb.set(tmdb, (bucket.tmdb.get(tmdb) || 0) + 1);
      const anilist = String(row.anilist_id || "").trim();
      if (anilist) bucket.anilist.set(anilist, (bucket.anilist.get(anilist) || 0) + 1);
      const code = String(row.code_id || row.jav_code || row.movie_code || row.code || "").trim().toUpperCase();
      if (code) bucket.code.set(code, (bucket.code.get(code) || 0) + 1);
      const norm = normalizeMatchText(
        row.title || row.original_title || row.normalized_title || row.series_title || row.file_name
      );
      const year = String(row.year || "").trim();
      if (!norm && !tmdb && !anilist && !code) continue;
      if (norm) bucket.exact.set(`${norm}|${year}`, (bucket.exact.get(`${norm}|${year}`) || 0) + 1);
      bucket.rows.push({
        id: row.id != null ? row.id : null,
        norm, year, code, tmdb, anilist,
        deleted_at: row.deleted_at || "",
        delete_reason: row.delete_reason || "",
        title: row.title || row.file_name || "",
      });
    }
    return byCategory;
  }

  // `state.items` is grown in place by catalog paging, so identity alone would
  // pin the index to the first page forever. The row count is part of the key.
  function discoveryLibraryIndex() {
    const items = Array.isArray(state.items) ? state.items : [];
    if (discoveryLibraryCache.items === items && discoveryLibraryCache.count === items.length) {
      return discoveryLibraryCache.byCategory;
    }
    discoveryLibraryCache = { items, count: items.length, byCategory: buildDiscoveryIndex(items) };
    return discoveryLibraryCache.byCategory;
  }

  function discoveryTombstoneIndex() {
    const marks = Array.isArray(state.marks) ? state.marks : [];
    if (discoveryTombstoneCache.marks === marks && discoveryTombstoneCache.count === marks.length) {
      return discoveryTombstoneCache.byCategory;
    }
    discoveryTombstoneCache = { marks, count: marks.length, byCategory: buildDiscoveryIndex(marks) };
    return discoveryTombstoneCache.byCategory;
  }

  function matchDiscoveryBucket(bucket, item, options) {
    const allowContainment = !options || options.allowContainment !== false;
    if (!bucket || !item) return { count: 0 };
    const result = (rows, count) => {
      const latest = rows
        .filter((row) => row.deleted_at)
        .sort((a, b) => String(b.deleted_at).localeCompare(String(a.deleted_at)))[0];
      // D-21b: the first live row carries the media id, so a Discovery card that
      // already exists in the Library can offer "Putar" without a second lookup.
      const live = rows.find((row) => row && row.id != null && !row.deleted_at) || null;
      return {
        count,
        media_id: live ? live.id : null,
        title: live ? live.title || "" : "",
        deleted_at: latest ? latest.deleted_at : "",
        delete_reason: latest ? latest.delete_reason : "",
      };
    };
    const tmdb = String(item.tmdb_id || "").trim();
    if (tmdb && bucket.tmdb.has(tmdb)) {
      return result(bucket.rows.filter((row) => row.tmdb === tmdb), bucket.tmdb.get(tmdb));
    }
    const anilist = String(item.anilist_id || "").trim();
    if (anilist && bucket.anilist.has(anilist)) {
      return result(bucket.rows.filter((row) => row.anilist === anilist), bucket.anilist.get(anilist));
    }
    const code = String(item.code_id || item.jav_code || item.movie_code || item.code || "").trim().toUpperCase();
    if (code && bucket.code.has(code)) {
      return result(bucket.rows.filter((row) => row.code === code), bucket.code.get(code));
    }
    const norm = normalizeMatchText(item.title || item.original_title || "");
    if (!norm) return { count: 0 };
    const year = String(item.year || "").trim();
    const direct = bucket.exact.get(`${norm}|${year}`);
    if (direct) {
      return result(bucket.rows.filter((row) => row.norm === norm && row.year === year), direct);
    }
    // Tombstones never use loose substring containment (see discovery-index.js).
    if (!allowContainment) return { count: 0 };
    const matchedRows = [];
    const isAdult = String(item.category || "").toLowerCase() === "english_adult";
    for (const row of bucket.rows) {
      if (!row.norm) continue;
      if (row.norm === norm) {
        if (isAdult || !year || !row.year || row.year === year) matchedRows.push(row);
        continue;
      }
      const shorter = norm.length <= row.norm.length ? norm : row.norm;
      const longer = shorter === norm ? row.norm : norm;
      if (shorter.length < 4 || !longer.includes(shorter)) continue;
      if (shorter.split(" ").length < 2 && shorter.length < 8) continue;
      if (!isAdult && year && row.year && year !== row.year) continue;
      matchedRows.push(row);
    }
    return result(matchedRows, matchedRows.length);
  }

  // A live row can sit under a different content category than the discovery
  // item. A tombstone must never win over a live row that exists anywhere, so
  // check every category bucket before falling back to history (see
  // core/discovery-index.js for the shared twin).
  function discoveryGlobalLibraryMatch(item) {
    if (!item) return { count: 0 };
    const category = String(item.category || "").toLowerCase();
    const direct = category
      ? matchDiscoveryBucket(discoveryLibraryIndex().get(category), item)
      : { count: 0 };
    if (direct.count) return direct;
    for (const bucket of discoveryLibraryIndex().values()) {
      const match = matchDiscoveryBucket(bucket, item);
      if (match.count) return match;
    }
    return { count: 0 };
  }

  function discoveryDateLabel(value) {
    if (!value) return "";
    const date = new Date(String(value).replace(" ", "T"));
    return Number.isNaN(date.getTime())
      ? String(value)
      : date.toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
  }

  function discoveryRemovalReason(reason) {
    return removalReasonLabel(reason);
  }

  function discoveryInLibrary(item) {
    if (!item) return false;
    if (discoveryAnnotatedState(item) === LIBRARY_STATES.IN) return true;
    const category = String(item.category || "").toLowerCase();
    if (!category) return false;
    return discoveryGlobalLibraryMatch(item).count > 0;
  }

  // A server-annotated row states its own Library state (Fase 13 E2). The local
  // index stays the fallback for negatives: it knows `tmdb_id`/series matches
  // the server's title-scoped matcher does not, so it can still find a positive
  // the annotation missed, never the other way around.
  function discoveryAnnotatedState(item) {
    const value = String((item && item.library_state) || "").toLowerCase();
    return Object.values(LIBRARY_STATES).includes(value) ? value : "";
  }

  function discoveryBadgeNode(item, opts) {
    if (!item) return null;
    const category = String(item.category || "").toLowerCase();
    if (!category) return null;
    const options = { baseClass: "v6-badge", ...(opts || {}) };
    const annotated = discoveryAnnotatedState(item);
    if (annotated === LIBRARY_STATES.IN || annotated === LIBRARY_STATES.WAS) {
      return libraryStatusNode(item, options);
    }
    const library = discoveryGlobalLibraryMatch(item);
    if (library.count) {
      return libraryStatusNode(withLibraryState(item, LIBRARY_STATES.IN), {
        ...options,
        count: library.count,
      });
    }
    const removed = matchDiscoveryBucket(discoveryTombstoneIndex().get(category), item, { allowContainment: false });
    if (removed.count) {
      return libraryStatusNode(withLibraryState(item, LIBRARY_STATES.WAS, { was_library_match: removed }), {
        ...options,
        count: removed.count,
        date: removed.deleted_at,
        reason: removed.delete_reason,
      });
    }
    return libraryStatusNode(withLibraryState(item, LIBRARY_STATES.NOT), options);
  }

  // Status variant for surfaces outside this controller (Trakt). It reads the
  // same complete indexes as `discoveryBadgeNode`, so every discovery page
  // agrees on IN / WAS / NOT IN LIBRARY. The shared core module cannot be used
  // here: it reads `core/state.js`, which this controller does not populate.
  function discoveryStatusNode(item, opts) {
    const options = opts || {};
    const annotated = discoveryAnnotatedState(item);
    if (annotated === LIBRARY_STATES.IN || annotated === LIBRARY_STATES.WAS) {
      return libraryStatusNode(item, options);
    }
    const lib = discoveryGlobalLibraryMatch(item);
    if (lib.count) {
      return libraryStatusNode(withLibraryState(item, LIBRARY_STATES.IN), { ...options, count: lib.count });
    }
    const category = String((item && item.category) || "").toLowerCase();
    const removed = category
      ? matchDiscoveryBucket(discoveryTombstoneIndex().get(category), item, { allowContainment: false })
      : { count: 0 };
    if (removed.count) {
      return libraryStatusNode(
        withLibraryState(item, LIBRARY_STATES.WAS, { was_library_match: removed }),
        { ...options, count: removed.count, date: removed.deleted_at, reason: removed.delete_reason }
      );
    }
    return libraryStatusNode(withLibraryState(item, LIBRARY_STATES.NOT), options);
  }

  const progressBar = sharedProgressBar;

  // Status vocabulary across surfaces: every operation state renders through
  // core/status.js so a "pending" job keeps the word PENDING but shares the
  // queued tone, and unknown states fall back to the neutral idle pill.
  function pill(status) {
    const tone = statusToneClass("v6-pill", operationStatusTone(status)) || "v6-pill--idle";
    return el("span", { class: `v6-pill ${tone}`, text: operationStatusLabel(status) });
  }

  // Per-stage checklist for downloads and background imports. The server sends
  // an ordered ``stages`` array (metadata, cover, subtitle, completed…) with a
  // status per entry, so the user can see "Meta berhasil · Subtitles berhasil ·
  // Auto-add completed" instead of one line that only shows the latest step.
  const STAGE_LABEL = {
    download: "File", import: "Import", importing: "Import",
    metadata: "Metadata", classification: "Category", cover: "Cover",
    subtitle: "Subtitles", auto_add: "Auto-add", completed: "Library",
    skipped: "Skipped", queued: "Queued",
  };
  const STAGE_STATUS_CLASS = {
    ok: "ok", completed: "ok", success: "ok",
    warn: "warn", missing: "warn", skipped: "warn",
    failed: "fail", error: "fail",
    run: "run", running: "run", pending: "run", queued: "run",
  };

  function stageChips(stages) {
    const rows = Array.isArray(stages) ? stages.filter((row) => row && row.stage) : [];
    if (!rows.length) return null;
    return el("div", { class: "v6-stage-chips" }, ...rows.map((row) => {
      const status = String(row.status || "ok").toLowerCase();
      const cls = STAGE_STATUS_CLASS[status] || "";
      const mark = cls === "ok" ? " ✓" : cls === "fail" ? " ✕" : cls === "warn" ? " !" : "";
      const label = (STAGE_LABEL[row.stage] || row.stage) + mark;
      return el("span", {
        class: `v6-stage-chip${cls ? ` v6-stage-chip--${cls}` : ""}`,
        text: label,
        title: row.message || label,
      });
    }));
  }

  function videoQuality(item) {
    const name = `${item.file_name || ""} ${item.title || ""}`;
    for (const [re, value] of QUALITY_TOKENS) if (re.test(name)) return value;
    return 0;
  }

  function qualityLabel(item) {
    return QUALITY_LABEL[videoQuality(item)] || "";
  }

  function truthyFlag(value) {
    return value === true || value === 1 || value === "1";
  }

  // Same buckets as GUI v2 so a saved filter keeps its meaning across views.
  function qualityBucket(item) {
    const value = videoQuality(item);
    if (!value) return "unknown";
    if (value >= 2160) return "2160";
    if (value >= 1440) return "1440";
    if (value >= 1080) return "1080";
    if (value >= 720) return "720";
    return "sd";
  }

  function entryUpdated(item) {
    return String(item.updated_at || item.created_at || "");
  }

  function entryStar(item) {
    return Number(item.rating_star) || 0;
  }

  function entrySize(item) {
    return Number(item.file_size) || 0;
  }

  function entryProgress(item) {
    const pos = Number(item.watch_position_sec) || 0;
    const dur = Number(item.watch_duration_sec) || 0;
    return dur > 0 ? Math.min(1, pos / dur) : 0;
  }

  // Detail dialogs (media, discovery, finder) stack a poster plus nine curation
  // panels; at the default 860px they forced a long scroll. A detail body gets a
  // wider shell so the panels can sit in two columns.
  function isDetailBody(bodyEl) {
    if (!bodyEl || !bodyEl.classList) return false;
    if (bodyEl.classList.contains("v6-detail") || bodyEl.classList.contains("v6-modal__detail")) return true;
    return Boolean(bodyEl.querySelector && bodyEl.querySelector(".v6-detail__head"));
  }

  const modalStack = [];

  // The page scroll lock is shared with the Your Videos detail drawer through
  // a single reference-counted owner (static/ui/core/scroll-lock.js). Writing
  // `body.style.overflow` straight from each overlay let one restore a stale
  // `hidden` value and leave the page without a scrollbar.
  function lockPageScroll() {
    if (window.TorBoxScrollLock) window.TorBoxScrollLock.lock();
    else document.body.style.overflow = "hidden";
  }

  function unlockPageScroll() {
    if (window.TorBoxScrollLock) window.TorBoxScrollLock.unlock();
    else document.body.style.overflow = "";
  }

  // The detail sheet reuses the item's own artwork as a soft backdrop, the way
  // a streaming app lets the key art continue behind the title. Only the first
  // image in the body is used, and only for wide (detail) sheets.
  function modalArtUrl(bodyEl) {
    if (!bodyEl || !bodyEl.querySelector) return "";
    const img = bodyEl.querySelector(
      ".v6-detail__poster img, .v6-card__media img, .v6-poster-card__media img, img"
    );
    if (!img) return "";
    const raw = img.getAttribute("src") || img.currentSrc || "";
    return String(raw).replace(/["\\]/g, "");
  }

  function openModal(title, bodyEl, onClose) {
    const previouslyFocused = document.activeElement;
    const backdrop = el("div", { class: "v6-modal-backdrop" });
    const closeBtn = el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Close", "aria-label": "Close dialog" });
    const wide = isDetailBody(bodyEl);
    const modal = el(
      "div",
      {
        class: wide ? "v6-modal v6-modal--wide" : "v6-modal",
        role: "dialog", "aria-modal": "true",
        "aria-label": String(title || "Dialog"), tabindex: "-1",
      },
      el("div", { class: "v6-modal__head" }, el("h2", { class: "v6-modal__title", text: title }), closeBtn),
      bodyEl
    );
    if (wide) {
      if (bodyEl.classList.contains("film-sheet")) {
        modal.classList.add("film-modal");
        modal.querySelector(".v6-modal__title").textContent=state.view==="home"?"Film details":"Library  /  Details";
      }
      const art = bodyEl.classList.contains("film-protected") ? "" : modalArtUrl(bodyEl);
      if (art) {
        modal.classList.add("v6-modal--art");
        modal.style.setProperty("--v6-hero-art", `url("${art}")`);
        modal.prepend(el("div", { class: "v6-modal__art", "aria-hidden": "true" }));
      }
    }
    const focusable = () => Array.from(modal.querySelectorAll(
      'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
    )).filter((node) => node.offsetParent !== null);
    let closed = false;
    const close = () => {
      if (closed) return;
      closed = true;
      const stackIndex = modalStack.findIndex((entry) => entry.backdrop === backdrop);
      if (stackIndex >= 0) modalStack.splice(stackIndex, 1);
      document.removeEventListener("keydown", onKey);
      backdrop.removeEventListener("keydown", onKey);
      try {
        if (onClose) onClose();
      } finally {
        backdrop.remove();
        // Each sheet takes exactly one lock on open, so releasing exactly one
        // here keeps the shared counter balanced. Nested sheets and the Your
        // Videos drawer therefore cannot leave the page stuck.
        unlockPageScroll();
        if (previouslyFocused && typeof previouslyFocused.focus === "function") {
          previouslyFocused.focus();
        }
      }
    };
    const onKey = (event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        if (modalStack[modalStack.length - 1]?.backdrop === backdrop) close();
        return;
      }
      if (event.key !== "Tab") return;
      const list = focusable();
      if (!list.length) {
        event.preventDefault();
        modal.focus();
        return;
      }
      const first = list[0];
      const last = list[list.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    closeBtn.addEventListener("click", close);
    backdrop.addEventListener("keydown", onKey);
    backdrop.addEventListener("click", (e) => { if (e.target === backdrop) close(); });
    lockPageScroll();
    backdrop.append(modal);
    document.body.append(backdrop);
    modalStack.push({ backdrop, modal, close });
    (focusable()[0] || modal).focus();
    return { close, modal };
  }

  function emptyState(title, note, actions) {
    return el("div", { class: "v6-empty" },
      el("p", { class: "v6-empty__title", text: title }),
      note ? el("p", { class: "v6-empty__note", text: note }) : null,
      actions ? el("div", { class: "v6-empty__actions" }, ...actions.filter(Boolean)) : null
    );
  }

  const skeletonGrid = sharedSkeletonGrid;
  const skeletonReleaseList = sharedSkeletonReleaseList;

  function confirmDialog(options) {
    const opts = options || {};
    return new Promise((resolve) => {
      let settled = false;
      let dialog = null;
      const finish = (value) => {
        if (settled) return;
        settled = true;
        if (dialog) dialog.close();
        resolve(value);
      };
      const body = el("div", null,
        el("p", { class: "v6-panel__note", style: "margin:0 0 16px;white-space:pre-line;line-height:1.55", text: opts.message || "" }),
        opts.option || null,
        el("div", { class: "v6-inline", style: "justify-content:flex-end" },
          el("button", { class: "v6-btn v6-btn--sm", type: "button", text: opts.cancelLabel || "Cancel", onclick: () => finish(false) }),
          el("button", {
            class: "v6-btn v6-btn--sm " + (opts.danger === false ? "v6-btn--primary" : "v6-btn--danger"),
            type: "button",
            text: opts.confirmLabel || "Continue",
            onclick: () => finish(true),
          })
        )
      );
      dialog = openModal(opts.title || "Confirm", body, () => {
        if (!settled) {
          settled = true;
          resolve(false);
        }
      });
    });
  }

  function panel(title, actions, body, countText) {
    return el("section", { class: "v6-panel" },
      el("div", { class: "v6-panel__head" },
        el("h2", { class: "v6-panel__title", text: title }),
        countText ? el("span", { class: "v6-panel__count", text: countText }) : null,
        el("span", { style: "flex:1 1 auto" }),
        ...(actions || []).filter(Boolean)
      ),
      el("div", { class: "v6-panel__body" }, body)
    );
  }

  function row(title, sub, trailing) {
    return el("div", { class: "v6-row" },
      el("div", { class: "v6-row__main" },
        el("span", { class: "v6-row__title", text: title || "Untitled" }),
        sub ? el("span", { class: "v6-row__sub", text: sub }) : null
      ),
      trailing ? el("div", { class: "v6-row__actions" }, ...(Array.isArray(trailing) ? trailing : [trailing])) : null
    );
  }

  function pathForView(view, tab) {
    if (view === "discover" && tab && tab !== "mainstream" && DISCOVER_TABS.has(tab)) {
      return `${VIEW_ROUTES.discover}/${tab}`;
    }
    if (view === "news") {
      const cat = state.news && state.news.category === "adult" ? "adult" : "general";
      return `${VIEW_ROUTES.news}/${cat}`;
    }
    return VIEW_ROUTES[view] || "/";
  }

  // Library filters are user-generated slices, so they live in the hash while
  // the view keeps its real path: /library#genre=Sci-Fi&director=Denis+Villeneuve.
  // A reload, bookmark, or shared link therefore restores the exact slice.
  const LIBRARY_HASH_KEYS = ["genre", "director", "cast"];

  function libraryFiltersFromHash(hash) {
    const raw = String(hash || "").replace(/^#/, "");
    // Legacy #/library bookmarks are paths, not filter queries.
    if (!raw || raw.startsWith("/")) return {};
    let params;
    try {
      params = new URLSearchParams(raw);
    } catch (_) {
      return {};
    }
    const filters = {};
    for (const key of LIBRARY_HASH_KEYS) {
      const value = String(params.get(key) || "").trim();
      if (value) filters[key] = value.slice(0, 200);
    }
    return filters;
  }

  function libraryFilterHash() {
    const filters = state.library.filters;
    const params = new URLSearchParams();
    for (const key of LIBRARY_HASH_KEYS) {
      const value = String(filters[key] || "").trim();
      if (value) params.set(key, value);
    }
    const query = params.toString();
    return query ? `#${query}` : "";
  }

  function applyLibraryFilterHash(filters) {
    const next = filters || {};
    for (const key of LIBRARY_HASH_KEYS) {
      state.library.filters[key] = String(next[key] || "");
    }
  }

  // DrunkenSlug keeps its page and sort in the hash (query string after #), so
  // a refresh or Back returns to the same slice without putting a search
  // keyword in the URL. `#ds_page=2&ds_order=size`.
  const DS_BROWSE_MAX_PAGE = 40;

  function discoverDsRouteFromHash(hash) {
    const raw = String(hash || "").replace(/^#/, "");
    if (!raw || raw.startsWith("/")) return { order: "", page: 1 };
    let params;
    try {
      params = new URLSearchParams(raw);
    } catch (_) {
      return { order: "", page: 1 };
    }
    const order = String(params.get("ds_order") || "").trim().toLowerCase();
    const page = Number.parseInt(String(params.get("ds_page") || ""), 10);
    return {
      order: FINDER_BROWSE_ORDERS.some(([id]) => id === order) ? order : "",
      page: Number.isFinite(page) && page > 1 ? Math.min(page, DS_BROWSE_MAX_PAGE) : 1,
    };
  }

  function discoverDsHash(view, tab) {
    if (view !== "discover" || tab !== "drunkenslug") return "";
    const b = state.discover.drunkenslug;
    const params = new URLSearchParams();
    if (b.order && b.order !== "newest") params.set("ds_order", b.order);
    if (Number(b.page) > 1) {
      params.set("ds_page", String(Math.min(Number(b.page), DS_BROWSE_MAX_PAGE)));
    }
    const query = params.toString();
    return query ? `#${query}` : "";
  }

  function syncDiscoverDsHash() {
    if (state.view !== "discover" || state.discover.tab !== "drunkenslug") return;
    syncRoute("discover", "drunkenslug", "replace");
  }

  function applyDiscoverDsRoute(route) {
    const b = state.discover.drunkenslug;
    const next = route || {};
    const order = next.order || "newest";
    const page = Math.max(1, Math.min(Number(next.page) || 1, DS_BROWSE_MAX_PAGE));
    // Back to a tab whose state still matches the link (items kept in memory)
    // must not throw those items away.
    if (b.order === order && b.page === page && (b.items.length || b.loading)) return;
    b.order = order;
    b.page = page;
    b.loadedKey = "";
    b.items = [];
    b.hasMore = false;
    b.total = 0;
    b.coveredPages = 0;
    b.fromCache = false;
    b.stale = false;
    b.expired = false;
    b.error = "";
    b.hint = "";
    b.message = "";
    b.scopeHasMore = true;
    b.lastFetched = "";
    b.lastScanAt = "";
    b.nextPage = 0;
    b.pageFetchedAt = "";
    b.newIds = new Set();
  }

  // Filter tweaks replace the current entry instead of pushing one per
  // keystroke, so Back still returns to the panel that opened the slice.
  function syncLibraryFilterHash() {
    if (state.view !== "library") return;
    const target = pathForView("library", "") + libraryFilterHash();
    if (location.pathname + location.hash === target) return;
    try {
      history.replaceState({ view: "library", tab: "" }, "", target);
    } catch (_) { /* file:// or old browser */ }
  }

  function routeFromLocation() {
    let path = location.pathname || "/";
    try {
      path = decodeURIComponent(path);
    } catch (_) { /* keep the raw path */ }
    const segments = path.split("/").filter(Boolean).map((part) => part.toLowerCase());
    const first = segments[0] || "";
    const known = !segments.length || first === "gui-v6" || Object.prototype.hasOwnProperty.call(VIEW_ROUTES, first);
    let view = known && first !== "gui-v6" && first ? first : "home";
    let tab = "";
    if (view === "discover") {
      tab = segments[1] && DISCOVER_TABS.has(segments[1]) ? segments[1] : "mainstream";
    }
    if (view === "news") {
      tab = segments[1] === "adult" ? "adult" : "general";
    }
    // Legacy bookmarks used #/view paths; honour them when no path is present.
    const hashParts = String(location.hash || "").replace(/^#\/?/, "").split("/");
    if (!segments.length && location.hash) {
      const hashView = String(hashParts[0] || "").trim().toLowerCase();
      if (VIEWS.has(hashView)) {
        view = hashView;
        if (view === "discover") {
          const hashTab = String(hashParts[1] || "").trim().toLowerCase();
          tab = DISCOVER_TABS.has(hashTab) ? hashTab : "mainstream";
        }
      }
    }
    return {
      view,
      tab,
      known,
      alias: first === "gui-v6",
      filters: view === "library" ? libraryFiltersFromHash(location.hash) : {},
      ds: view === "discover"
        ? discoverDsRouteFromHash(location.hash)
        : { order: "", page: 1 },
    };
  }

  function syncRoute(view, tab, mode) {
    if (mode === "none") return;
    const hash = view === "library"
      ? libraryFilterHash()
      : discoverDsHash(view, tab);
    const target = pathForView(view, tab) + hash;
    if (location.pathname + location.hash === target) return;
    try {
      const method = mode === "replace" ? "replaceState" : "pushState";
      history[method]({ view, tab: tab || "" }, "", target);
    } catch (_) { /* file:// or old browser */ }
  }

  function syncDocumentTitle(view) {
    const label = VIEW_TITLES[view] || VIEW_TITLES.home;
    baseTitle = `${label} - TorBox Media Hub`;
    updateActivityTitle();
  }

  function showView(view, options) {
    const opts = options || {};
    if (!VIEWS.has(view)) view = "home";
    const previousView = state.view;
    if(view==="home" && state.view!=="home"){
      state.smart.home.loaded=false;
      const input=document.getElementById("v6-search-input");
      if(input) input.value="";
    }
    if(state.view==="home" && view==="library"){
      const input=document.getElementById("v6-search-input");
      if(input) input.value=state.q;
    }
    state.view = view;
    state.page = 1;
    // Returning to Home re-reads the taste profile so a watch or rating made
    // elsewhere is reflected without a full page reload.
    if (view === "home" && previousView !== "home" && state.taste.loaded) {
      state.taste.loaded = false;
      state.taste.error = "";
    }
    if (view !== "yourvideos" && yvDrawerClose) yvDrawerClose();
    if (view !== "downloads") stopDownloadsPoll();
    if (view === "series") {
      // Series filters titles locally, so the header search must show the
      // series query instead of the global one.
      const input = document.getElementById("v6-search-input");
      if (input) input.value = state.seriesQuery || "";
    } else if (view !== "home" && view !== "library") {
      const input = document.getElementById("v6-search-input");
      if (input) input.value = state.q;
    }
    syncRoute(view, view === "discover" ? state.discover.tab : "", opts.history || "push");
    syncDocumentTitle(view);
    render();
    if (view === "library") {
      refreshBootstrap(false).then((ok) => {
        if (ok && state.view === "library") render();
      });
    }
    if (view === "downloads" && !state.downloads.loading) loadDownloads();
    if (view === "series" || BADGE_VIEWS.has(view)) {
      // Series grouping needs every episode, and discovery badges match a
      // candidate against Library rows anywhere in the catalog. Draining the
      // remaining pages once (then re-rendering) keeps a title that exists
      // beyond the first 250 rows from falling through to its tombstone and
      // showing "WAS IN LIBRARY" while it is still present.
      ensureFullCatalog().then(() => { if (state.view === view) render(); });
    }
    if (view === "trakt") {
      loadTraktStatus().then(() => {
        if (traktConnected()) loadTraktFeed(false);
        else if (state.view === "trakt") render();
      });
    }
    if (view === "news") {
      loadNewsFeed(newsContext(), false);
    }
  }

  /* ------------------------------ Data loading ---------------------------- */

  async function refreshBootstrap(showError) {
    // Legacy contract: api("/api/bootstrap?playlist_scope=all"); compact page adds limit.
    try {
      const data = await api("/api/bootstrap?playlist_scope=all&limit=250");
      state.bootError = "";
      state.items = Array.isArray(data.items) ? data.items : [];
      state.smart.home.loaded=false;
      // The catalog is paginated: `items` is only the first page. Keep the
      // server-side total so displays never report the page length as the size
      // of the whole catalog.
      const serverTotal = Number(data.total);
      state.catalogTotal = Number.isFinite(serverTotal) && serverTotal >= 0
        ? serverTotal
        : state.items.length;
      state.catalogHasMore = Boolean(data.has_more);
      state.catalogLoaded = state.items.length;
      state.marks = Array.isArray(data.marks) ? data.marks : [];
      state.playlists = Array.isArray(data.playlists) ? data.playlists : [];
      state.stats = data.stats || null;
      state.env = data.env || null;
      state.setup = data.setup || null;
      if (data.task) state.task = data.task;
      updateActivityTitle();
      syncTaskChip();
      if (state.task && state.task.running) startTaskWatch();
      return true;
    } catch (err) {
      state.bootError = err.message || "Failed to contact the server.";
      if (showError) toast(state.bootError, "error");
      return false;
    }
  }

  function activeTaskList(task) {
    const source = task && task.tasks;
    return Array.isArray(source) ? source : (task && task.running ? [task] : []);
  }

  // ST-5: mirror the backend per-item conflict sets so matching actions are
  // visibly disabled while a batch/inventory task owns the same domain.
  const PER_ITEM_CONFLICT_TYPES = Object.freeze({
    enrich: new Set(["batch_enrich", "batch_enrich_film_adult", "gradual_reenrich", "sync_torbox", "scan_local", "auto_import_torbox"]),
    subtitle: new Set(["batch_subtitle", "sync_torbox", "scan_local", "auto_import_torbox"]),
    task: null,
  });

  function activeTaskConflict(kind) {
    const active = activeTaskList(state.task);
    if (!active.length) return null;
    const types = PER_ITEM_CONFLICT_TYPES[kind];
    if (!types) {
      return active.find((task) => task && task.task_type && !String(task.task_type).startsWith("news_")) || null;
    }
    return active.find((task) => task && types.has(String(task.task_type || ""))) || null;
  }

  function conflictGuardProps(kind, props) {
    const guarded = Object.assign({}, props || {});
    const task = kind ? activeTaskConflict(kind) : null;
    if (!task) return guarded;
    const label = task.label || task.task_type || "background task";
    guarded.disabled = true;
    guarded["aria-disabled"] = "true";
    guarded["data-blocked-by"] = String(task.task_type || "");
    guarded.title = `Wait for '${label}' to finish.`;
    return guarded;
  }

  function adoptConflictTask(err, fallbackLabel) {
    const data = (err && err.data) || {};
    const active = (err && err.activeTask) || data.active_task || data.task || null;
    if (!active || !active.task_id) return false;
    const label = active.label || active.task_type || fallbackLabel || "Background task";
    adoptTask(active, label);
    toast(`Already running: ${label}`, "warn");
    state.downloads.lastLoaded = 0;
    showView("downloads");
    loadDownloads();
    return true;
  }

  function processStageGuard(stage) {
    if (stage === "subtitle") return "subtitle";
    if (stage === "metadata") return "enrich";
    if (stage === "classification") return "task";
    return "";
  }

  async function refreshAfterTask(finishedTask) {
    const type = String((finishedTask && finishedTask.task_type) || "");
    const quiet = type.startsWith("news_");
    if (!quiet) {
      const failed = /fail|error|gagal/i.test(String(finishedTask.message || ""));
      const cancelled = String(finishedTask.status || "") === "cancelled";
      const label = finishedTask.label || state.taskLabel || "Background task";
      toast(
        cancelled ? (finishedTask.message || `${label} cancelled.`) : (failed
          ? (finishedTask.message || `${label} failed.`)
          : `${label} finished`),
        cancelled ? "warn" : (failed ? "error" : "ok")
      );
      state.taskLabel = "";
    }
    if (type === "subtitle_quality_audit") {
      await loadSubtitleAuditResults();
    }
    if (type === "sync_ds_catalog") {
      const finder = state.discover.finder;
      finder.sitesLoaded = false;
      finder.loadedKey = "";
      if (state.view === "discover") await loadFinderRegistry(true);
    }
    if (type === "sync_selected_keywords") {
      const sel = state.discover.selected;
      sel.loaded = false;
      sel.loadedKey = "";
      sel.resultsLoaded = false;
      if (state.view === "discover" && sel.approved) {
        await loadSelectedCards(true);
        if (sel.cardId) loadSelectedSearch(true);
      }
    }
    if (type.startsWith("news_")) {
      if (state.view === "news") await loadNewsFeed(newsContext(), true);
      return;
    }
    if (type === "promo_ads_scan") {
      if (state.view === "intelligence") await loadIntelligenceView(intelligenceContext(), true);
      return;
    }
    if (state.view === "downloads") loadDownloads();
    else if (state.downloads.lastLoaded) loadDownloads();
    await refreshBootstrap(false);
    if (["home", "library", "series", "stats"].includes(state.view)) render();
    else if (state.view === "yourvideos" && window.TorBoxYourVideos) window.TorBoxYourVideos.refresh(yvViewContext());
  }

  function startTaskWatch() {
    stopTaskWatch();
    const seen = state.taskSeen instanceof Map ? state.taskSeen : new Map();
    state.taskSeen = seen;
    state.taskTimer = setInterval(async () => {
      // Mirrors GUI v2: a hidden tab stops polling until it becomes visible
      // again, so the background task never blocks on an unused client.
      if (document.hidden) return;
      try {
        const data = await api("/api/tasks");
        state.task = data.task || null;
        if (data.stats) state.stats = data.stats;
        const active = activeTaskList(state.task);
        const recent = Array.isArray(state.task && state.task.recent) ? state.task.recent : [];
        const activeIds = new Set(active.map((item) => item.task_id).filter(Boolean));
        const finished = [];
        for (const [taskId, previous] of seen) {
          if (activeIds.has(taskId)) continue;
          finished.push(recent.find((row) => row.task_id === taskId) || previous);
        }
        state.taskSeen = new Map(active.map((item) => [item.task_id, item]));
        syncTaskChip();
        for (const item of finished) await refreshAfterTask(item);
        if (!active.length) {
          stopTaskWatch();
          syncTaskChip();
        } else if (state.view === "downloads") {
          render();
        }
        updateActivityTitle(state.task);
        if (finished.length) syncTaskChip();
      } catch (_) {
        stopTaskWatch();
      }
    }, 1500);
  }

  function stopTaskWatch() {
    if (state.taskTimer) {
      clearInterval(state.taskTimer);
      state.taskTimer = null;
    }
  }

  let taskStarting = false;

  function syncTaskChip() {
    const busy = taskStarting || Boolean(state.task && state.task.running);
    for (const id of ["v6-sync-btn", "v6-scan-btn"]) {
      const button = document.getElementById(id);
      if (button) {
        button.disabled = busy;
        button.title = busy ? "Wait for the current task to finish" : (id === "v6-sync-btn" ? "Sync TorBox Cloud" : "Scan local folders");
      }
    }
    const chip = document.getElementById("v6-task-chip");
    if (!chip) return;
    const task = state.task;
    const activeTasks = Array.isArray(task && task.tasks) && task.tasks.length
      ? task.tasks
      : (task && task.running ? [task] : []);
    const running = activeTasks.length > 0;
    chip.hidden = !running;
    if (!running) return;
    if (activeTasks.length > 1) {
      chip.textContent = `${activeTasks.length} tasks running`;
      chip.title = "Open the Task Monitor to see all running tasks";
      chip.setAttribute("aria-label", `${activeTasks.length} background tasks running. Open Task Monitor.`);
      return;
    }
    const { current, total, label, detail } = taskDisplay(task);
    const percent = total ? Math.round(pct(current, total)) : 0;
    const progress = total > 0 ? (task.stage ? Math.min(99, percent) : percent) + "% " : "";
    chip.textContent = progress + label;
    chip.title = detail;
    chip.setAttribute("aria-label", progress + detail + ". Open Download monitor.");
  }

  function openSettingsSection(section) {
    state.settingsSection = section || "";
    showView("settings");
  }

  async function runTask(kind, options) {
    const task = TASKS[kind];
    if (!task || taskStarting) return;
    if (state.task && state.task.running) {
      const active = activeTaskList(state.task)[0] || state.task;
      if (!adoptConflictTask({ activeTask: active }, task.label)) {
        toast("Another task is still running. Wait for it to finish.", "warn");
      }
      return;
    }
    if (state.setup) {
      if (kind === "sync" && !state.setup.has_torbox_api_key) {
        toast("Add your TorBox API key in Settings first.", "warn");
        openSettingsSection("connections");
        return;
      }
      if (kind === "scan" && !(state.setup.local_folders_count > 0)) {
        toast("Add at least one local folder in Settings first.", "warn");
        openSettingsSection("folders");
        return;
      }
    }
    taskStarting = true;
    syncTaskChip();
    try {
      const payload = {};
      if (kind === "sync") {
        payload.check_subtitles = true;
        payload.refresh_existing = Boolean(options && options.refresh_existing);
      }
      const data = await api(task.path, jsonBody(payload));
      state.task = data.task || state.task;
      state.taskLabel = task.label;
      syncTaskChip();
      startTaskWatch();
      toast(`${task.label} started`, "ok");
      state.downloads.lastLoaded = 0;
      showView("downloads");
      loadDownloads();
    } catch (err) {
      if (!adoptConflictTask(err, task.label)) toast(err.message, "error");
    } finally {
      taskStarting = false;
      syncTaskChip();
    }
  }

  /* ------------------------------ Detail modal ---------------------------- */

  async function playExternal(item, player) {
    try {
      const body = player ? { player } : {};
      const res = await api(`/api/media/${item.id}/play`, jsonBody(body));
      toast(res.message || "Opening in the external player...");
    } catch (err) {
      toast(err.message);
      // A missing VLC/MPV is common on fresh installs; do not leave the user
      // at a dead end when the browser can still play the stream.
      if (await confirmDialog({
        title: "External player failed",
        message: `${err.message}\n\nOpen the web player in your browser now?`,
        confirmLabel: "Open web player",
        danger: false,
      })) {
        openBrowserPlayer(item);
      }
    }
  }

  async function openBrowserPlayer(item) {
    let info;
    try {
      info = await api(`/api/media/${item.id}/web-stream-url`);
    } catch (err) {
      toast(err.message);
      return;
    }
    const video = el("video", {
      controls: true, autoplay: true, playsinline: true,
      style: "width:100%;max-height:68vh;background:#000;border-radius:12px;",
    });
    const builtIn = Array.isArray(info.built_in_subtitles) ? info.built_in_subtitles : [];
    const tracks = [...builtIn, ...(info.subtitles || [])];
    const available = tracks.filter((track) => track.supported !== false);
    available.forEach((tr) => {
      const track = el("track", { kind: "subtitles", srclang: tr.language || "und", label: tr.label, src: tr.vtt_url });
      track.addEventListener("error", () => toast("This subtitle could not be loaded. Try an external player.", "warn"));
      video.append(track);
    });
    const subtitleSelect = el("select", { class: "v6-input", "aria-label": "Subtitles" },
      el("option", { value: "", text: "Subtitles off" }));
    tracks.forEach((track) => {
      const supported = track.supported !== false;
      subtitleSelect.append(el("option", { value: supported ? String(available.indexOf(track)) : "",
        disabled: !supported, text: track.label + (supported ? "" : " · Use external player") }));
    });
    subtitleSelect.addEventListener("change", () => {
      const selected = subtitleSelect.value;
      Array.from(video.textTracks || []).forEach((track, index) => {
        track.mode = selected !== "" && Number(selected) === index ? "showing" : "disabled";
      });
    });
    // Tracks must be attached before the source so the browser loads them.
    video.src = info.url;
    const resume = info.is_watched ? 0 : Number(info.watch_position_sec || 0);
    if (resume > 5) {
      video.addEventListener("loadedmetadata", () => {
        if (video.duration && resume < video.duration - 10) video.currentTime = resume;
      }, { once: true });
    }
    const PROGRESS_SAVE_INTERVAL_MS = 20000;
    const PROGRESS_MIN_DELTA_SEC = 5;
    let lastSave = 0;
    let lastSavedPosition = -1;
    let closing = false;
    const progressPayload = () => ({
      position_sec: Math.floor(video.currentTime || 0),
      duration_sec: Math.floor(video.duration || 0),
    });
    const save = (force, final) => {
      const payload = progressPayload();
      const now = Date.now();
      if (
        !force
        && (now - lastSave < PROGRESS_SAVE_INTERVAL_MS
          || (lastSavedPosition >= 0
            && Math.abs(payload.position_sec - lastSavedPosition) < PROGRESS_MIN_DELTA_SEC))
      ) return;
      lastSave = now;
      lastSavedPosition = payload.position_sec;
      if(final && payload.position_sec<1 && !video.ended) return;
      if(final && state.view==="home"){
        api(`/api/media/${item.id}/progress`, {...jsonBody(payload),keepalive:true})
          .then(()=>{if(state.view==="home") loadSmartHome();}).catch(()=>{});
        return;
      }
      if (final && typeof navigator.sendBeacon === "function") {
        const body = new Blob([JSON.stringify(payload)], { type: "application/json" });
        if (navigator.sendBeacon(`/api/media/${item.id}/progress`, body)) return;
      }
      api(`/api/media/${item.id}/progress`, jsonBody(payload)).catch(() => {});
    };
    video.addEventListener("timeupdate", () => save(false));
    video.addEventListener("pause", () => { if (!closing) save(true); });
    video.addEventListener("ended", () => { if (!closing) save(true); });
    const note = el("p", { style: "color:var(--v6-text-muted);font-size:var(--v6-text-xs);margin-top:10px", text: "If the browser does not support MKV/HEVC codecs, use the VLC/MPV player tab." });
    const fallback = el("div", { class: "v6-inline", style: "margin-top:10px" },
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Try VLC/MPV",
        onclick: () => playExternal(item),
      })
    );
    video.addEventListener("error", () => {
      note.textContent = "The browser cannot play this source (codec or network). Try VLC/MPV or download the file.";
    });
    video.addEventListener("stalled", () => {
      if (!video.readyState) note.textContent = "The stream is responding slowly. Wait a moment or try VLC/MPV.";
    });
    openModal(item.title || item.file_name, el("div", null, video,
      tracks.length ? el("label", { class: "v6-inline" }, "Subtitles", subtitleSelect) : null,
      note, fallback), () => {
      if (!closing) {
        closing = true;
        save(true, true);
      }
      video.pause();
      video.removeAttribute("src");
      video.load();
    });
  }

  function subtitleLanguagesFor(item) {
    const list = Array.isArray(item.subtitle_languages) ? item.subtitle_languages.filter(Boolean) : [];
    if (item.subtitle_lang && !list.includes(item.subtitle_lang)) list.push(item.subtitle_lang);
    return list;
  }

  function subtitleSummary(item) {
    const tracks = Array.isArray(item.subtitle_tracks) ? item.subtitle_tracks.filter(Boolean) : [];
    if (tracks.length) {
      const byLanguage = new Map();
      tracks.forEach((track) => {
        const lang = String(track.language || "").toUpperCase();
        if (!lang) return;
        const kinds = byLanguage.get(lang) || [];
        const short = subtitleKindMeta(track.kind).short;
        if (!kinds.includes(short)) kinds.push(short);
        byLanguage.set(lang, kinds);
      });
      if (byLanguage.size) {
        const label = [...byLanguage.entries()].map(([lang, kinds]) => `${lang} (${kinds.join("/")})`);
        return `Subtitles available: ${label.join(", ")}`;
      }
    }
    const languages = subtitleLanguagesFor(item);
    if (languages.length) {
      return `Subtitles available: ${languages.map((lang) => String(lang).toUpperCase()).join(", ")}`;
    }
    return item.has_subtitle ? "Subtitles available (language not recorded)." : "No subtitles detected.";
  }

  // Only external files can be rewritten in place; embedded tracks belong to the video.
  function subtitleShiftRow(item, onDone) {
    const shiftable = (Array.isArray(item.subtitle_tracks) ? item.subtitle_tracks : [])
      .filter((track) => track && track.source === "external" && (track.language === "en" || track.language === "id"));
    if (!shiftable.length) return null;
    const seen = new Set();
    const select = el("select", { class: "v6-input", "aria-label": "Subtitle language to shift" });
    shiftable.forEach((track) => {
      if (seen.has(track.language)) return;
      seen.add(track.language);
      select.append(el("option", {
        value: track.language,
        text: `${String(track.language).toUpperCase()} · ${subtitleKindMeta(track.kind).label}`,
      }));
    });
    const note = el("p", { class: "v6-panel__note", text: "Shift the timing when subtitles run too early or too late. One .bak backup is kept." });
    const shift = (offset, button) => runAsyncAction(button, async () => {
      const res = await api(`/api/media/${item.id}/subtitle/${select.value}/shift`, jsonBody({ offset_ms: offset }));
      const signed = `${res.offset_ms > 0 ? "+" : ""}${res.offset_ms}`;
      note.textContent = `Timing for ${String(res.language).toUpperCase()} shifted ${signed} ms. .bak backup: ${res.backup ? "yes" : "no"}. Reload the player to apply.`;
      toast(`Timing for ${String(res.language).toUpperCase()} shifted ${signed} ms`);
      if (typeof onDone === "function") onDone(res);
    }, { busyText: "Shifting..." }).catch((err) => {
      note.textContent = err.message;
    });
    return el("div", null, note,
      el("div", { class: "v6-inline" },
        select,
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "−0.5 s",
          title: "Move subtitles 500 ms earlier",
          onclick: (e) => shift(-500, e.currentTarget),
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "+0.5 s",
          title: "Move subtitles 500 ms later",
          onclick: (e) => shift(500, e.currentTarget),
        })
      )
    );
  }

  async function findSubtitle(item, language, button) {
    try {
      return await runAsyncAction(button, async () => {
        const r = await api(`/api/media/${item.id}/subtitle/${language}`, jsonBody({}));
        const languages = subtitleLanguagesFor(item);
        if (!languages.includes(language)) languages.push(language);
        item.has_subtitle = 1;
        item.subtitle_languages = languages;
        if (!item.subtitle_lang) item.subtitle_lang = language;
        if (r.item) Object.assign(item, r.item);
        const trackCount = Array.isArray(r.tracks) ? r.tracks.length : 0;
        toast(r.already_available
          ? `Subtitle ${language.toUpperCase()} already available${trackCount ? ` (${trackCount} track)` : ""}`
          : `Subtitle ${language.toUpperCase()} found`);
        return true;
      }, { busyText: "Searching..." });
    } catch (err) {
      if (adoptConflictTask(err)) return false;
      // Fase 11.11: a failed lookup names the provider problem when there is one
      // (jeda setelah limit / error), so "tidak ditemukan" is not the only story.
      const providers = Array.isArray(err && err.data && err.data.providers) ? err.data.providers : [];
      const degraded = providers
        .filter((provider) => provider && provider.status && provider.status !== "ok")
        .map(subtitleProviderStateText)
        .join(" · ");
      toast(degraded ? `${err.message} Provider status: ${degraded}.` : err.message);
      return false;
    }
  }

  const AUDIT_STATUS_LABEL = {
    healthy: "Healthy", warning: "Needs review", invalid: "Problems",
    not_applicable: "Embedded", not_available: "No subtitle",
  };

  const AUDIT_BADGE_TEXT = {
    healthy: "SUBQ OK", warning: "SUBQ CHECK", invalid: "SUBQ BAD",
    not_applicable: "SUBQ EMB", not_available: "SUBQ N/A",
  };

  const PROCESS_STAGE_LABEL = {
    download: "File available / download", auto_add: "Auto-add to Library",
    metadata: "Metadata", classification: "Classification", cover: "Cover", subtitle: "Subtitle",
  };

  function renderAuditResult(host, result) {
    if (!result) {
      host.replaceChildren(el("p", { class: "v6-panel__note", text: "Audit result unavailable." }));
      return;
    }
    const tracks = Array.isArray(result.tracks) ? result.tracks : [];
    const nodes = [el("p", { class: "v6-panel__note", text: `Status: ${AUDIT_STATUS_LABEL[result.status] || result.status || "-"} · ${numberLabel(tracks.length)} track` })];
    tracks.forEach((track) => {
      const issues = Array.isArray(track.issues) && track.issues.length ? ` · ${numberLabel(track.issues.length)} notes` : "";
      nodes.push(el("p", {
        class: "v6-panel__note",
        text: `${String(track.language || "?").toUpperCase()} · ${track.source === "embedded" ? "embedded" : "file"} · ${AUDIT_STATUS_LABEL[track.status] || track.status || "-"}${issues}`,
      }));
    });
    host.replaceChildren(...nodes);
  }

  async function retryProcessStage(item, stage, language, onRefresh) {
    if (stage === "metadata") {
      await api(`/api/media/${item.id}/enrich`, jsonBody({}));
    } else if (stage === "cover") {
      await api(`/api/media/${item.id}/poster/retry`, jsonBody({}));
    } else if (stage === "subtitle") {
      if (!language) {
        toast("Subtitle language not recorded; choose Find EN or ID subtitle above.");
        return;
      }
      await api(`/api/media/${item.id}/subtitle/${language}`, jsonBody({}));
    } else if (stage === "classification") {
      const data = await api("/api/tasks/naming-classification", jsonBody({}));
      adoptTask(data, "Reclassify pending");
    }
    await refreshBootstrap(false);
    if (onRefresh) await onRefresh();
    toast("Retry started");
  }

  function renderProcessHistory(host, events, item, onRefresh) {
    if (!events.length) {
      host.replaceChildren(el("p", { class: "v6-panel__note", text: "No process history for this item yet." }));
      return;
    }
    host.replaceChildren(...events.slice().reverse().map((event) => {
      const status = String(event.status || "info").toLowerCase();
      const retryable = ["metadata", "cover", "subtitle", "classification"].includes(event.stage)
        && ["failed", "missing", "needs_review", "pending"].includes(status);
      const trailing = el("div", { class: "v6-inline" }, pill(status));
      if (retryable) {
        const language = String(event.language || "").toLowerCase();
        const guard = processStageGuard(event.stage);
        if (event.stage === "subtitle" && !["en", "id"].includes(language)) {
          trailing.append(
            el("button", conflictGuardProps(guard, {
              class: "v6-btn v6-btn--sm", type: "button", text: "Find EN",
              onclick: (e) => runStageRetry(item, event.stage, "en", onRefresh, e.currentTarget),
            })),
            el("button", conflictGuardProps(guard, {
              class: "v6-btn v6-btn--sm", type: "button", text: "Find ID",
              onclick: (e) => runStageRetry(item, event.stage, "id", onRefresh, e.currentTarget),
            }))
          );
        } else {
          trailing.append(el("button", conflictGuardProps(guard, {
            class: "v6-btn v6-btn--sm", type: "button", text: "Try again",
            onclick: (e) => runStageRetry(item, event.stage, language, onRefresh, e.currentTarget),
          })));
        }
      }
      return row(
        PROCESS_STAGE_LABEL[event.stage] || event.stage || "Process",
        [event.message, event.source ? `Source: ${event.source}` : "", event.created_at || ""].filter(Boolean).join(" · "),
        trailing
      );
    }));
  }

  function runStageRetry(item, stage, language, onRefresh, button) {
    const run = async () => {
      await retryProcessStage(item, stage, language, onRefresh);
    };
    const done = button ? runAsyncAction(button, run, { busyText: "Processing..." }) : run();
    return done.catch((err) => {
      if (!adoptConflictTask(err)) toast(err.message);
    });
  }

  function renderClassificationHistory(host, history) {
    const rows = Array.isArray(history) ? history : [];
    if (!rows.length) {
      host.replaceChildren(el("p", { class: "v6-panel__note", text: "No classification history for this item yet." }));
      return;
    }
    host.replaceChildren(...rows.map((entry) => row(
      `${CAT_LABELS[entry.previous_category] || entry.previous_category || "?"} → ${CAT_LABELS[entry.new_category] || entry.new_category || "?"}`,
      [entry.created_at || "", entry.note || ""].filter(Boolean).join(" · "),
      el("span", { class: "v6-panel__note", text: entry.changed_by || "system" })
    )));
  }

  function renderClassificationPreview(host, result) {
    const detected = result.detected_category || "needs_review";
    const confidence = result.category_confidence != null
      ? `${Math.round(Number(result.category_confidence) * 100)}% confident`
      : "";
    const signals = Array.isArray(result.signals) ? result.signals : [];
    const warnings = Array.isArray(result.warnings) ? result.warnings : [];
    host.replaceChildren(
      el("p", { class: "v6-panel__note", text: `Recommendation: ${CAT_LABELS[detected] || "Needs review"}${confidence ? ` (${confidence})` : ""}` }),
      el("p", { class: "v6-panel__note", text: signals.length ? `Signals: ${signals.join(", ")}` : "No strong signals." }),
      el("p", { class: "v6-panel__note", text: warnings.length ? `Warnings: ${warnings.join("; ")}` : "No warnings." })
    );
  }

  function ratingStars(item, onSaved) {
    const row = el("div", { class: "v6-stars", role: "group", "aria-label": "Star rating" });
    const current = Number(item.rating_star) || 0;
    for (let i = 1; i <= 5; i += 1) {
      const star = el("button", {
        class: "v6-star" + (i <= current ? " is-on" : ""),
        type: "button", "aria-label": `${i} ${i === 1 ? "star" : "stars"}`, text: "★",
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          const res = await api(`/api/media/${item.id}/rating`, jsonBody({ rating_star: i }));
          Object.assign(item, res.item || {});
          [...row.children].forEach((child, idx) => child.classList.toggle("is-on", idx < i));
          toast(`Rating ${i} ${i === 1 ? "star" : "stars"} saved`);
          if (onSaved) onSaved(i);
        }, { busyText: "Saving..." }).catch((err) => toast(err.message)),
      });
      row.append(star);
    }
    return row;
  }

  function relatedCard(item, opener) {
    const title = item.title || item.file_name || "Untitled";
    const image = coverUrlFrom(item);
    const media = el("div", { class: "v6-related-card__media" }, fallbackNode(title, initials));
    const img = coverImage(coverAttrs(image), { onError: (node) => node.remove() });
    if (img) media.append(img);
    // Same three-state badge as every other video card, but only when the row
    // actually carries a Library signal: a related row that never had one must
    // not claim "Belum di Library" over its own thumbnail.
    const state = String(item.library_state || "").toLowerCase();
    const hasLibraryState = Boolean(
      item.in_library || item.was_in_library
      || state === "in_library" || state === "was_in_library"
    );
    const badges = hasLibraryState
      ? badgeRow([libraryStatusNode(item, { baseClass: "v6-badge" })], "v6-related-card__badges")
      : null;
    const card = el("article", {
      class: "v6-related-card",
      tabindex: "0",
      role: "button",
      "aria-label": `Open ${title}`,
      onclick: () => opener(item),
      onkeydown: (event) => {
        if (event.target !== event.currentTarget) return;
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        opener(item);
      },
    },
      media,
      el("div", { class: "v6-related-card__body" },
        el("span", { class: "v6-related-card__title", text: title }),
        el("span", {
          class: "v6-related-card__reason",
          text: item.related_reason || item.smart_reason || item.site || "",
        }),
        badges
      )
    );
    return card;
  }

  function relatedGrid(items, opener) {
    const rows = Array.isArray(items) ? items : [];
    if (!rows.length) return null;
    return el("div", { class: "v6-related-grid" }, ...rows.map((item) => relatedCard(item, opener)));
  }

  /* Rich detail (cast photos, TMDb rating, age rating, trailer) is rendered
     only for the mainstream shelves so JAV/adult cards stay compact. */
  function isRichDetailItem(item) {
    return ["general_movie", "tv_show"].includes(String(item.content_category || ""));
  }

  function ageChipClass(value) {
    const v = String(value || "").toUpperCase();
    if (/^(R|NC-17|TV-MA|18\+|21\+|X18)/.test(v)) return "v6-agechip v6-agechip--mature";
    if (/(13|14|PG-13|TV-14)/.test(v)) return "v6-agechip v6-agechip--teen";
    return "v6-agechip";
  }

  function castRowBlock(item) {
    if (!isRichDetailItem(item)) return null;
    const cast = (Array.isArray(item.cast) ? item.cast : []).filter((p) => p && typeof p === "object" && p.name);
    if (!cast.length) return null;
    const cards = cast.slice(0, 10).map((p, idx) => {
      const avatar = el("div", { class: "v6-cast__avatar" },
        el("span", { class: "v6-cast__initials", text: initials(p.name) }));
      if (p.profile_url) {
        const img = el("img", {
          src: `/api/media/${item.id}/cast-photo/${idx}`,
          alt: p.name, loading: "lazy", decoding: "async",
        });
        img.addEventListener("error", () => img.remove());
        avatar.append(img);
      }
      return el("button", {class:"v6-cast credit-link",type:"button",title:"Find other titles with "+p.name,onclick:()=>personTitles(p.name,"cast")}, avatar,
        el("p", { class: "v6-cast__name", text: p.name }),
        el("p", { class: "v6-cast__role", text: p.character || " " }));
    });
    return el("section", { class: "v6-castrow" }, ...cards);
  }

  function trailerKeyValid(key) {
    return /^[A-Za-z0-9_-]{6,20}$/.test(String(key || ""));
  }

  function openTrailerModal(item) {
    const key = String(item.trailer_key || "");
    if (!trailerKeyValid(key)) {
      toast("Invalid trailer key.");
      return;
    }
    const frame = el("iframe", {
      src: `https://www.youtube-nocookie.com/embed/${key}?autoplay=1&rel=0`,
      title: item.trailer_name || "Trailer",
      allow: "autoplay; encrypted-media; picture-in-picture",
      allowfullscreen: "allowfullscreen",
      referrerpolicy: "strict-origin-when-cross-origin",
      loading: "eager",
    });
    const note = el("p", { class: "v6-panel__note", style: "margin-top:10px",
      text: "Trailer loaded from YouTube (third-party player)." });
    const link = el("a", {
      class: "v6-btn v6-btn--sm", text: "Open on YouTube",
      href: `https://www.youtube.com/watch?v=${key}`,
      target: "_blank", rel: "noopener noreferrer",
    });
    openModal(item.trailer_name || `Trailer — ${item.title || item.file_name}`,
      el("div", { class: "v6-trailer" }, frame, note, el("div", { class: "v6-inline" }, link)));
  }

  async function openMediaDetail(item) {
    let mediaDetailItem = null;
    try {
      const detail = await api(`/api/media/${item.id}`);
      if (detail && detail.item) {
        mediaDetailItem = detail.item;
        item = { ...item, ...detail.item };
      }
    } catch (_) {
      // Compact bootstrap record remains usable when detail request fails.
    }
    const catalogReference = state.view === "library" && mediaDetailItem
      ? catalogReferenceDecision(item)
      : { kind: "none" };
    let catalogProvenanceHost = null;
    if (catalogReference.kind === "legacy") {
      catalogProvenanceHost = el("section", { class: "v6-tool", "data-catalog-provenance": "legacy" },
        el("h3", { class: "v6-tool__title", text: "Local catalog provenance" }),
        el("p", { class: "v6-panel__note", text: "Provenance details unavailable from this server version." }));
    } else if (catalogReference.kind === "lookup") {
      catalogProvenanceHost = el("section", { class: "v6-tool", "data-catalog-provenance": "loading" },
        el("h3", { class: "v6-tool__title", text: "Local catalog provenance" }),
        el("p", { class: "v6-panel__note", text: "Loading local provenance…" }));
    }
    let modal = null;
    const pUrl = posterUrl(item);
    const poster = detailPoster({
      url: pUrl,
      title: item.title || item.file_name,
      initials,
      style: "aspect-ratio:2/3;width:100%",
      onError: () => {
        // The server records the failure so the next poster retry knows which
        // cached file the browser could not render.
        api(`/api/media/${item.id}/poster/load-error`, { method: "POST" }).catch(() => {});
      },
    });

    const reopen = () => {
      if (modal) modal.close();
      openMediaDetail(item);
    };

    const cc=el("span",{text:subtitleSummary(item)});
    const subtitleLine = el("p", { class: "v6-panel__note", text: subtitleSummary(item) });
    const subtitleExtras = el("div");
    const paintSubtitleExtras = () => {
      const row = subtitleShiftRow(item, paintSubtitleLineSafe);
      subtitleExtras.replaceChildren(...(row ? [row] : []));
    };
    const paintSubtitleLineSafe = () => { cc.textContent = subtitleLine.textContent = subtitleSummary(item); };
    const paintSubtitleLine = () => { paintSubtitleLineSafe(); paintSubtitleExtras(); };
    paintSubtitleExtras();

    const torboxStatusLine = el("p", { class: "v6-panel__note", hidden: true });
    let torboxButton = null;
    if (item.source_type === "cloud" && item.torbox_item_id) {
      torboxButton = el("button", {
        class: "v6-btn", type: "button", text: "Status TorBox",
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          torboxStatusLine.hidden = false;
          torboxStatusLine.textContent = "Checking TorBox status...";
          const data = await api("/api/torbox/watch-status?consume_imported=0");
          const key = `${item.torbox_kind || "torrent"}:${item.torbox_item_id}`;
          const entries = [
            ...(Array.isArray(data.active) ? data.active : []),
            ...(Array.isArray(data.syncing) ? data.syncing : []),
            ...(Array.isArray(data.newly_imported) ? data.newly_imported : []),
          ];
          const match = entries.find((entry) => entry.key === key
            || `${entry.kind || ""}:${entry.item_id || ""}` === key);
          torboxStatusLine.textContent = match
            ? `${match.library_message || match.download_state || match.library_stage || "Active"}${match.progress != null ? ` · ${Number(match.progress).toFixed(1)}%` : ""}`
            : "No active tasks in the monitor. This item is stored as a TorBox Cloud source.";
        }, { busyText: "Checking..." }).catch((err) => {
          torboxStatusLine.textContent = `Could not read TorBox status: ${err.message}`;
        }),
      });
    }

    const watchedButton = el("button", {
        class: "v6-btn", type: "button", text: truthyFlag(item.is_watched) ? "Watched" : "Mark watched",
        onclick: async (e) => {
          const btn = e.currentTarget;
          const next = truthyFlag(item.is_watched) ? 0 : 1;
          try {
            await api(`/api/media/${item.id}/watched`, jsonBody({ is_watched: next }));
            item.is_watched = next;
            const record=state.items.find(row=>Number(row.id)===Number(item.id));
            if(record) record.is_watched=next;
            refreshPosition();
            if(state.view==="library") render();
            if(state.view==="home") loadSmartHome();
            btn.textContent = next ? "Watched" : "Mark watched";
            toast(next ? "Marked as watched" : "Marked as unwatched");
          } catch (err) { toast(err.message); }
        },
      });
    const subtitleActions = el("div",{class:"film-buttons"},
      el("button", conflictGuardProps("subtitle", {
        class: "v6-btn", type: "button", text: "Find ID subtitle",
        onclick: async (e) => {
          if (await findSubtitle(item, "id", e.currentTarget)) paintSubtitleLine();
        },
      })),
      el("button", conflictGuardProps("subtitle", {
        class: "v6-btn", type: "button", text: "Find EN subtitle",
        onclick: async (e) => {
          if (await findSubtitle(item, "en", e.currentTarget)) paintSubtitleLine();
        },
      })),
    );
    const actions = el(
      "div",
      { style: "display:flex;flex-wrap:wrap;gap:8px;margin-top:14px" },
      el("button", conflictGuardProps("enrich", {
        class: "v6-btn", type: "button", text: "Enrich metadata",
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          const res = await api(`/api/media/${item.id}/enrich`, jsonBody({}));
          Object.assign(item, res.item || {});
          toast("Metadata updated");
          reopen();
        }, { busyText: "Processing..." }).catch((err) => {
          if (!adoptConflictTask(err, "Enrich metadata")) toast(err.message, "error");
        }),
      })),
      el("button", {
        class: "v6-btn", type: "button", text: "Search releases / Upgrade",
        onclick: () => openReleaseSearch(item, {
          category: item.content_category || state.discover.cat,
          query: item.series_title || item.title || item.file_name || "",
          season: item.season_num || 1,
          episode: item.episode_num || null,
          replaceMediaId: item.id,
        }),
      })
    );
    if (torboxButton) actions.append(torboxButton);

    // One tab per playback route, so the sheet states every option once
    // instead of stacking a row of player buttons that all do the same thing.
    const playerTabs = detailTabs([
      {
        id: "html",
        label: "Direct play (HTML)",
        node: el("div", { class: "v6-tabs-stack" },
          el("p", {
            class: "v6-panel__note",
            text: "Play directly in the browser HTML player with the subtitles already available. Watch progress is still saved.",
          }),
          el("button", {
            class: "v6-btn v6-btn--primary", type: "button", text: "Play in browser",
            onclick: () => openBrowserPlayer(item),
          })
        ),
      },
      {
        id: "mpv",
        label: "MPV",
        node: el("div", { class: "v6-tabs-stack" },
          el("p", { class: "v6-panel__note", text: "Open this file in MPV on this computer. Subtitles follow what is stored in the Library." }),
          el("button", {
            class: "v6-btn", type: "button", text: "Play in MPV",
            onclick: () => playExternal(item, "mpv"),
          })
        ),
      },
      {
        id: "vlc",
        label: "VLC",
        node: el("div", { class: "v6-tabs-stack" },
          el("p", { class: "v6-panel__note", text: "Open this file in VLC on this computer, including when VLC is the default player." }),
          el("button", {
            class: "v6-btn", type: "button", text: "Play in VLC",
            onclick: () => playExternal(item, "vlc"),
          })
        ),
      },
      {
        id: "m3u",
        label: "M3U",
        node: el("div", { class: "v6-tabs-stack" },
          el("p", { class: "v6-panel__note", text: "Download this item's M3U playlist for a remote player or mobile app on the same network." }),
          el("a", {
            class: "v6-btn v6-btn--sm", href: `/api/media/${item.id}/remote-m3u`, text: "Download remote M3U",
            title: "Download this item's M3U playlist for a remote/mobile player",
          })
        ),
      },
    ], { ariaLabel: "How to play this item" });

    const facts = [];
    if (item.year) facts.push(String(item.year));
    if (item.content_category) facts.push(CAT_LABELS[item.content_category] || item.content_category);
    if (item.file_size) facts.push(formatBytes(item.file_size));
    if (item.source_type) facts.push(item.source_type === "cloud" ? "TorBox Cloud" : "Local");
    if (item.rating) facts.push(`★ ${item.rating}`);
    const code = item.code_id || item.jav_code || item.movie_code;
    if (code) facts.push(String(code));
    if (item.quality) facts.push(String(item.quality));
    if (item.studio) facts.push(String(item.studio));
    if (item.director) facts.push(String(item.director));
    if (item.parent_name) facts.push(`Folder: ${item.parent_name}`);
    if (item.metadata_source) facts.push(`Meta: ${item.metadata_source}`);
    if (item.subtitle_path) facts.push(`Sub: ${item.subtitle_path}`);
    if (item.poster_status) facts.push(`Poster: ${item.poster_status}`);

    /* Curation tools: cover management, subtitle audit, process history. */
    const posterInput = el("input", {
      class: "v6-input", type: "url", placeholder: "Manual poster URL (https://...)",
      "aria-label": "Manual poster URL",
    });
    const auditHost = el("div", { class: "v6-tool__result" });
    const historyHost = el("div", { class: "v6-tool__result" });

    const coverTool = el("section", { class: "v6-tool" },
      el("h3", { class: "v6-tool__title", text: "Cover" }),
      el("div", { class: "v6-inline" },
        posterInput,
        el("button", {
          class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Save poster",
          onclick: async (e) => {
            const url = posterInput.value.trim();
            if (!url) { toast("Enter a poster URL first."); return; }
            runAsyncAction(e.currentTarget, async () => {
              const res = await api(`/api/media/${item.id}/poster/manual`, jsonBody({ poster_url: url }));
              Object.assign(item, res.item || {});
              toast("Manual poster saved");
              reopen();
            }, { busyText: "Saving..." }).catch((err) => toast(err.message));
          },
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Find cover",
          onclick: (e) => runAsyncAction(e.currentTarget, async () => {
            const res = await api(`/api/media/${item.id}/poster/retry`, jsonBody({}));
            Object.assign(item, res.item || {});
            if (res.ok) {
              toast("Cover loaded");
              reopen();
            } else {
              toast((res.result && res.result.poster_error) || "Cover not found");
            }
          }, { busyText: "Searching..." }).catch((err) => toast(err.message)),
        }),
        item.poster_is_manual ? el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Automatic poster",
          onclick: (e) => runAsyncAction(e.currentTarget, async () => {
            const res = await api(`/api/media/${item.id}/poster/automatic`, jsonBody({}));
            Object.assign(item, res.item || {});
            toast(res.ok ? "Automatic poster restored" : ((res.result && res.result.poster_error) || "Automatic poster not found"));
            reopen();
          }, { busyText: "Processing..." }).catch((err) => toast(err.message)),
        }) : null
      )
    );

    const subtitleTool = el("section", { class: "v6-tool" },
      el("h3", { class: "v6-tool__title", text: "Subtitle audit" }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Audit subtitles",
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          const data = await api("/api/subtitle-quality/audit", jsonBody({ media_ids: [item.id] }));
          renderAuditResult(auditHost, (data.results || [])[0]);
        }, { busyText: "Auditing..." }).catch((err) => toast(err.message)),
      }),
      auditHost
    );

    const refreshHistory = async () => {
      historyHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Loading process history..." }));
      try {
        const data = await api(`/api/media/${item.id}/process-history`);
        renderProcessHistory(historyHost, data.events || [], item, refreshHistory);
      } catch (err) {
        historyHost.replaceChildren(el("p", { class: "v6-panel__note", text: err.message }));
      }
    };

    const historyTool = el("section", { class: "v6-tool v6-tool--wide" },
      el("h3", { class: "v6-tool__title", text: "Process history" }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Refresh history",
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          await refreshHistory();
        }, { busyText: "Loading..." }),
      }),
      historyHost
    );

    const metadataField = (label, key, placeholder) => {
      const input = el("input", {
        class: "v6-input", type: "text", placeholder: placeholder || "",
        value: item[key] == null ? "" : String(item[key]),
        "aria-label": label,
      });
      return { input, node: settingsField(label, input) };
    };
    const metaTitle = metadataField("Title", "title");
    const metaSeries = metadataField("Series", "series_title");
    const metaSeason = metadataField("Season", "season_num");
    const metaEpisode = metadataField("Episode", "episode_num");
    const metaCode = metadataField("Code", "code_id");
    const metaYear = metadataField("Year", "year");
    const metaRuntime = metadataField("Runtime (minutes)", "runtime");
    const metaStudio = metadataField("Studio", "studio");
    const metaCategory = selectInput(
      Object.entries(CAT_LABELS).filter(([key]) => key !== "all"),
      item.content_category || "uncategorized", () => {}, "Category"
    );
    const metaPlot = el("textarea", {
      class: "v6-input v6-input--area", rows: 3, "aria-label": "Synopsis",
    }, item.plot || "");

    const metadataTool = el("section", { class: "v6-tool v6-tool--wide" },
      el("h3", { class: "v6-tool__title", text: "Edit metadata" }),
      el("div", { class: "v6-curate" },
        metaTitle.node, metaSeries.node, settingsField("Category", metaCategory),
        metaSeason.node, metaEpisode.node, metaCode.node, metaYear.node,
        metaRuntime.node, metaStudio.node,
        el("div", { class: "v6-curate__full" }, settingsField("Synopsis", metaPlot))
      ),
      el("div", { class: "v6-inline" },
        el("button", {
          class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Save metadata",
          onclick: (e) => runAsyncAction(e.currentTarget, async () => {
            const res = await api(`/api/media/${item.id}/manual`, jsonBody({
              title: metaTitle.input.value.trim(),
              series_title: metaSeries.input.value.trim(),
              content_category: metaCategory.value,
              season_num: metaSeason.input.value.trim(),
              episode_num: metaEpisode.input.value.trim(),
              code_id: metaCode.input.value.trim(),
              year: metaYear.input.value.trim(),
              runtime: metaRuntime.input.value.trim(),
              studio: metaStudio.input.value.trim(),
              plot: metaPlot.value.trim(),
            }));
            Object.assign(item, res.item || {});
            toast("Metadata saved");
            reopen();
          }, { busyText: "Saving..." }).catch((err) => toast(err.message)),
        })
      )
    );

    const classNormalized = el("input", {
      class: "v6-input", type: "text",
      value: item.title || item.series_title || item.file_name || "",
      "aria-label": "Normalized title",
    });
    const classCategory = selectInput(
      Object.entries(CAT_LABELS).filter(([key]) => key !== "all" && key !== "uncategorized"),
      item.content_category && item.content_category !== "uncategorized" ? item.content_category : "general_movie",
      () => {},
      "Classification category"
    );
    const classLock = el("input", {
      type: "checkbox",
      checked: item.classification_locked == null ? true : Boolean(Number(item.classification_locked)),
      "aria-label": "Classification lock",
    });
    const classPreview = el("div", { class: "v6-tool__result" });

    const classificationTool = el("section", { class: "v6-tool" },
      el("h3", { class: "v6-tool__title", text: "Manual classification" }),
      el("div", { class: "v6-curate" },
        settingsField("Normalized title", classNormalized),
        settingsField("Category", classCategory)
      ),
      el("label", { class: "v6-toggle-row" },
        classLock,
        el("span", { text: "Lock classification (do not overwrite automatically)" })
      ),
      classPreview,
      el("div", { class: "v6-inline" },
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Preview",
          onclick: (e) => runAsyncAction(e.currentTarget, async () => {
            classPreview.replaceChildren(el("p", { class: "v6-panel__note", text: "Running classification..." }));
            const data = await api(`/api/media/${item.id}/classification/preview`, jsonBody({
              normalized_title: classNormalized.value.trim(),
            }));
            const result = data.result || {};
            renderClassificationPreview(classPreview, result);
            if (result.detected_category && CAT_LABELS[result.detected_category]) {
              classCategory.value = result.detected_category;
            }
          }, { busyText: "Processing..." }).catch((err) => {
            classPreview.replaceChildren(el("p", { class: "v6-panel__note", text: `Preview failed: ${err.message}` }));
          }),
        }),
        el("button", {
          class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Save classification",
          onclick: (e) => runAsyncAction(e.currentTarget, async () => {
            const res = await api(`/api/media/${item.id}/classification/apply`, jsonBody({
              category: classCategory.value,
              normalized_title: classNormalized.value.trim(),
              lock: classLock.checked,
              note: "Manual confirmation from GUI v6",
            }));
            Object.assign(item, res.item || {});
            toast(`Category saved: ${CAT_LABELS[classCategory.value] || classCategory.value}`);
            reopen();
          }, { busyText: "Saving..." }).catch((err) => toast(err.message)),
        })
      )
    );

    const classHistoryHost = el("div", { class: "v6-tool__result" });
    const classificationHistoryTool = el("section", { class: "v6-tool" },
      el("h3", { class: "v6-tool__title", text: "Classification history" }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Load history",
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          classHistoryHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Loading history..." }));
          const data = await api(`/api/media/${item.id}/classification/history`);
          renderClassificationHistory(classHistoryHost, data.history || []);
        }, { busyText: "Loading..." }).catch((err) => {
          classHistoryHost.replaceChildren(el("p", { class: "v6-panel__note", text: err.message }));
        }),
      }),
      classHistoryHost
    );

    const playlistToolHost = el("div");
    const mountPlaylistTool = () => {
      const mine = state.playlists.filter((pl) =>
        (Array.isArray(pl.items) ? pl.items : []).some((entry) => Number(entry.id) === Number(item.id))
      );
      const available = state.playlists.filter((pl) => !mine.some((entry) => Number(entry.id) === Number(pl.id)));
      const nodes = [];
      if (mine.length) {
        nodes.push(el("div", { class: "v6-tagrow" }, ...mine.map((pl) => el("span", { class: "v6-tag" },
          el("span", { text: pl.name || "Playlist" }),
          el("button", {
            class: "v6-tag__x", type: "button", text: "×",
            "aria-label": `Remove from ${pl.name || "playlist"}`,
            onclick: (e) => runAsyncAction(e.currentTarget, async () => {
              await api(`/api/playlists/${pl.id}/items/${item.id}`, { method: "DELETE" });
              await refreshBootstrap(false);
              toast(`Removed from "${pl.name || "playlist"}"`);
              mountPlaylistTool();
            }).catch((err) => toast(err.message)),
          })
        ))));
      } else {
        nodes.push(el("p", { class: "v6-panel__note", text: "This item is not in any playlist yet." }));
      }
      if (available.length) {
        const select = selectInput(
          available.map((pl) => [String(pl.id), pl.name || "Untitled"]),
          String(available[0].id), () => {}, "Destination playlist"
        );
        nodes.push(el("div", { class: "v6-inline" },
          select,
          el("button", {
            class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Add",
            onclick: async (e) => {
              const target = Number(select.value);
              if (!target) { toast("Choose a destination playlist first."); return; }
              runAsyncAction(e.currentTarget, async () => {
                const res = await api(`/api/playlists/${target}/items`, jsonBody({ media_ids: [item.id] }));
                adoptTask(res, "Adding item to playlist");
                await refreshBootstrap(false);
                toast("Item added to playlist");
                mountPlaylistTool();
              }, { busyText: "Adding..." }).catch((err) => {
                if (!adoptConflictTask(err, "Adding item to playlist")) toast(err.message);
              });
            },
          })
        ));
      } else if (mine.length) {
        nodes.push(el("p", { class: "v6-panel__note", text: "This item is already in every playlist." }));
      }
      nodes.push(el("div", { class: "v6-inline" },
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "New playlist",
          onclick: async () => {
            const name = window.prompt("New playlist name:", `${item.title || "Item"} playlist`);
            if (!name || !name.trim()) return;
            try {
              const res = await api("/api/playlists", jsonBody({ name: name.trim(), media_ids: [item.id] }));
              adoptTask(res, `Creating playlist ${name.trim()}`);
              await refreshBootstrap(false);
              toast(`Playlist "${name.trim()}" is being created`);
              mountPlaylistTool();
            } catch (err) {
              if (!adoptConflictTask(err, `Creating playlist ${name.trim()}`)) toast(err.message);
            }
          },
        })
      ));
      playlistToolHost.replaceChildren(...nodes);
    };
    const playlistTool = el("section", { class: "v6-tool" },
      el("h3", { class: "v6-tool__title", text: "Playlist" }),
      playlistToolHost
    );
    mountPlaylistTool();

    const dangerTool = el("section", { class: "v6-tool v6-tool--danger" },
      el("h3", { class: "v6-tool__title", text: "Delete permanently" }),
      el("p", { class: "v6-panel__note", text: "Deletes the file from local storage/TorBox Cloud together with its database row." }),
      el("button", {
        class: "v6-btn v6-btn--sm v6-btn--danger", type: "button", text: "Delete item",
        onclick: async (e) => {
          if (!await confirmDialog({
            title: "Delete permanently",
            message: `Delete "${item.title || item.file_name}" permanently?`,
            confirmLabel: "Delete permanently",
          })) return;
          runAsyncAction(e.currentTarget, async () => {
            const res = await api(`/api/media/${item.id}/delete-physical`, jsonBody({ delete_local: true, delete_remote: true }));
            toast(res.message || "Item deleted permanently");
            if (modal) modal.close();
            await refreshBootstrap(false);
            render();
          }, { busyText: "Deleting..." }).catch((err) => toast(err.message));
        },
      })
    );

    const relatedHost = el("div", { class: "v6-tool__result" });
    let relatedLoaded = false;
    const relatedTool = el("section", { class: "v6-tool v6-tool--wide" },
      el("h3", { class: "v6-tool__title", text: "Related videos" }),
      el("p", {
        class: "v6-panel__note",
        text: "Based on genre, cast, studio, and catalog metadata. Catalog results are metadata links only; nothing is downloaded automatically.",
      }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Find related videos",
        onclick: (e) => {
          const btn = e.currentTarget;
          return runAsyncAction(btn, async () => {
            relatedHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Searching for related videos..." }));
            const data = await api(`/api/media/${item.id}/related?limit=8`);
            const library = Array.isArray(data.library) ? data.library : [];
            const sections = [];
            if (library.length) {
              sections.push(
                el("p", { class: "v6-panel__note", text: "From Library" }),
                relatedGrid(library, (row) => {
                  if (modal) modal.close();
                  openMediaDetail(row);
                })
              );
            }
            if (!sections.length) {
              sections.push(el("p", {
                class: "v6-panel__note",
                text: "No related videos matched yet. Add genres, cast, or studio to this item's metadata for better results.",
              }));
            }
            relatedLoaded = true;
            btn.textContent = "Reload related videos";
            relatedHost.replaceChildren(...sections);
          }).catch((err) => {
            relatedHost.replaceChildren(el("p", { class: "v6-panel__note", text: err.message }));
          });
        },
      }),
      relatedHost
    );

    const rich = isRichDetailItem(item);
    const title = item.title || item.file_name || "Untitled";
    const restricted = HOVER_REVEAL_CATEGORIES.has(String(item.content_category || "").toLowerCase()) || truthyFlag(item.is_adult);
    const headline = el("div", {class:"film-headline"});
    const source = item.source_type === "cloud" ? "TorBox Cloud" : item.source_type === "local" ? "Local" : "";
    const metadata = [item.year, durationText(item.runtime), item.age_rating, item.quality || qualityLabel(item)].filter(Boolean);
    const score = Number(item.rating);
    const progress = entryProgress(item);
    const resumable = Number(item.watch_position_sec)>5 && Number(item.watch_duration_sec)>Number(item.watch_position_sec)+10;
    const play = el("button",{class:"v6-btn v6-btn--primary film-play",type:"button",
      text:"Play in browser", onclick:()=>openBrowserPlayer(item)});
    const trailer = rich && trailerKeyValid(item.trailer_key) ? el("button",{
      class:"v6-btn",type:"button",text:"Play trailer",onclick:()=>openTrailerModal(item)}) : null;
    const genres = Array.isArray(item.genres) ? item.genres.filter(Boolean) : [];
    const players = el("div",{class:"film-buttons"},play,trailer,bookmark({el,toast,state},item),watchedButton);
    // Keep the exact title for details, search, and playback. Only shorten the visible heading.
    function expandableText(text,tag,className,max,label) {
      const block=el("div",{class:className+"-block"});
      const chars=Array.from(text);
      const short=chars.length>max ? chars.slice(0,max-8).join("").replace(/\s+\S{0,16}$/u,"")+"…" : text;
      const size=tag==="h2" ? (chars.length>54 ? " is-long" : chars.length>26 ? " is-medium" : "") : "";
      const content=el(tag,{class:className+size,text:short,"aria-label":tag==="h2" ? text : null});
      block.append(content);
      if(short!==text) block.append(el("button",{class:"film-expand",type:"button",text:label,"aria-expanded":"false",
        onclick:e=>{
          const button=e.currentTarget;
          const expanded=button.getAttribute("aria-expanded")!=="true";
          content.textContent=expanded ? text : short;
          button.setAttribute("aria-expanded",String(expanded));
          button.textContent=expanded ? "Show less" : label;
          if(!expanded) block.scrollIntoView({block:"nearest"});
        }}));
      return block;
    }
    const titleBlock=expandableText(title,"h2","film-name",90,"Show full title");
    titleBlock.classList.add("film-title-block");

    headline.append(
      el("div",{class:"film-kicker",text:[CAT_LABELS[item.content_category],source].filter(Boolean).join("  /  ")}),
      titleBlock,
      el("div",{class:"film-line"},
        Number.isFinite(score) && score>0 ? el("strong",{title:"Metadata rating",text:"★ "+score.toFixed(1)+"/10 · Metadata"}) : null,
        ...metadata.map(value=>el("span",{text:value}))),
      el("div",{class:"film-availability"},
        cc,
        item.file_size ? el("span",{text:formatBytes(item.file_size)}) : null),
      players,
      el("div",{class:"film-rating"},el("span",{text:"Your rating (1–5)"}),ratingStars(item,()=>{
        const record=state.items.find(x=>Number(x.id)===Number(item.id));
        if(record)record.rating_star=item.rating_star;
        if(state.view==="home") loadSmartHome();
        else if(state.library.sort==="rating")render();
      }))
    );
    function refreshPosition() {
      const resume = resumable && !truthyFlag(item.is_watched);
      play.textContent = resume ? "Resume in browser" : truthyFlag(item.is_watched) ? "Watch again" : "Play in browser";
      const position = headline.querySelector(".film-position");
      if (position) position.hidden = !resume;
    }
    if (resumable) {
      const label=Math.ceil((item.watch_duration_sec-item.watch_position_sec)/60)+" min left";
      players.before(el("div",{class:"film-position"},
        el("progress",{max:1,value:progress,"aria-label":"Watch progress"}),label));
    }
    refreshPosition();
    const synopsis = el("div",{class:"film-overview"},
      item.plot ? expandableText(String(item.plot),"p","film-story",320,"Read full synopsis") :
        el("p",{class:"film-director",text:state.view==="home"?"No synopsis available.":"No synopsis yet. Open Manage to review the metadata."}),
      item.director ? el("div",{class:"film-director"},"Directed by ",el("button",{class:"credit-link",type:"button",text:item.director,onclick:()=>personTitles(item.director,"director")})) : null,
      catalogProvenanceHost,
      ...(Array.isArray(item.built_in_metadata) ? item.built_in_metadata : []).map((metadata) =>
        el("section", { class: "v6-tool" },
          el("h3", { class: "v6-tool__title", text: "Supplied metadata" }),
          el("dl", { class: "film-credits" },
            ...[["Title", metadata.title], ["Year", metadata.year], ["Synopsis", metadata.plot],
                ["Director", metadata.director], ["Genre", metadata.genre], ["Studio", metadata.studio],
                ["Notes", metadata.notes]]
              .filter(([, value]) => value)
              .flatMap(([label, value]) => [el("dt", { text: label }), el("dd", { text: value })])
          )
        )),
      journal(el,item,toast),
      castRowBlock(item),
      el("dl",{class:"film-credits"},...[
        ["Original title",item.original_title!==title && item.original_title],
        ["Series",item.series_title!==title && item.series_title],
        ["Season",item.season_num ?? ""],["Episode",item.episode_num ?? ""],
        ["Studio",item.studio],["Released",item.release_date],["Genres",genres.join(", ")],
        ["Featuring",!rich && Array.isArray(item.actresses) && item.actresses.join(", ")],
        ...(state.view==="home" ? [] : [
          ["File",item.file_name],["Size",item.file_size && formatBytes(item.file_size)],
          ["Media ID",code],["Folder",item.parent_name]
        ]),
      ].filter(([,v])=>v || v===0).flatMap(([name,value])=>[el("dt",{text:name}),el("dd",{text:value})]))
    );
    const management=el("div",{class:"film-management"},
      el("p",{class:"v6-panel__note",text:facts.join(" · ")}), actions,torboxStatusLine,
      el("div",{class:"v6-detail-tools"},metadataTool,coverTool,classificationTool,classificationHistoryTool,historyTool),
      el("details",{class:"film-danger"},el("summary",{text:"Permanent deletion"}),dangerTool));
    const subPanel=el("div",{class:"film-subtitles"},subtitleLine,subtitleExtras,subtitleActions,subtitleTool);
    const guide = (text,node)=>el("div",{},el("p",{class:"film-help",text}),node);
    const tabs=detailTabs([
      {id:"overview",label:"Overview",node:synopsis},
      ...(catalogProvenanceHost ? [{id:"catalog-provenance",label:"Catalog data",node:catalogProvenanceHost}] : []),
      {id:"players",label:"Players",node:guide("Choose a player for this video. Desktop players need to be installed on the server computer.",playerTabs)},
      {id:"subtitles",label:"Subtitles",node:guide("Check available tracks, find subtitles or adjust timing for this video.",subPanel)},
      {id:"playlists",label:"Playlists",node:guide("Add this video to an existing playlist or start a new one.",playlistTool)},
      {id:"related",label:"Related",node:relatedTool},
      ...(state.view==="home" ? [] : [{id:"manage",label:"Manage",node:guide("Edit the cover, metadata or category here. Permanent file deletion is a separate action below.",management)}])
    ],{ariaLabel:"Film details",className:"film-tabs"});
    if(restricted && pUrl){
      poster.classList.add("film-private");
      poster.tabIndex=0;
      poster.setAttribute("aria-label","Focus to reveal artwork");
    }
    if(!pUrl){
      const blank=poster.querySelector(".v6-card__fallback");
      if(blank) blank.replaceChildren(el("strong",{text:code || initials(title)}),el("span",{text:"No cover"}));
    }
    const sheet=el("div",{class:"v6-modal__detail film-sheet"+(restricted?" film-protected":"")},
      el("div",{class:"film-feature"},poster,headline),tabs);
    modal=openModal(title,sheet);
    if (catalogReference.kind === "lookup" && catalogProvenanceHost) {
      api(`/api/catalog/items/${catalogReference.catalogItemId}`)
        .then((response) => {
          const section = response && response.item
            ? renderCatalogProvenance(el, response.item)
            : renderCatalogProvenance(el, null);
          catalogProvenanceHost.replaceWith(section);
        })
        .catch((error) => {
          catalogProvenanceHost.replaceChildren(
            el("h3", { class: "v6-tool__title", text: "Local catalog provenance" }),
            el("p", {
              class: "v6-panel__note",
              text: catalogProvenanceErrorMessage(error && error.status),
            })
          );
          catalogProvenanceHost.dataset.catalogProvenance = "error";
        });
    }
    if(state.view!=="home") refreshHistory();
  }


  /* --------------------------- Catalog & series --------------------------- */

  function mediaCard(item, selectable) {
    return renderLibraryCard(libraryContext(), item, selectable);
  }

  // Library rows store TMDb cast as objects and adult/imported titles as
  // plain names; a cast deep-link must match either shape.
  function libraryCastNames(item) {
    const names = [];
    for (const source of [item && item.cast, item && item.actresses]) {
      for (const entry of Array.isArray(source) ? source : []) {
        const name = typeof entry === "string"
          ? entry
          : (entry && typeof entry === "object" ? entry.name : "");
        const clean = String(name || "").trim();
        if (clean) names.push(clean);
      }
    }
    return names;
  }

  function passesLibraryFilters(item) {
    const f = state.library.filters;
    if (state.cat !== "all" && item.content_category !== state.cat) return false;

    // Taste chips deep-link here with one exact genre; fold case so "sci-fi"
    // from one metadata provider still matches "Sci-Fi".
    if (f.genre) {
      const wanted = String(f.genre).trim().toLowerCase();
      const genres = Array.isArray(item.genres) ? item.genres : [];
      if (!genres.some((genre) => String(genre || "").trim().toLowerCase() === wanted)) return false;
    }

    // Directors and cast are free-text filters: typing a surname is enough,
    // and a chip click passes the exact billing name.
    if (f.director) {
      const wanted = String(f.director).trim().toLowerCase();
      if (wanted && !String(item.director || "").toLowerCase().includes(wanted)) return false;
    }
    if (f.cast) {
      const wanted = String(f.cast).trim().toLowerCase();
      if (wanted && !libraryCastNames(item).some((name) => name.toLowerCase().includes(wanted))) return false;
    }

    const q = state.q.trim().toLowerCase();
    if (q) {
      const extras = [
        ...(Array.isArray(item.genres) ? item.genres : []),
        ...(Array.isArray(item.cast) ? item.cast.map(p=>p?.name || "") : []),
        item.original_title || "",
        ...(Array.isArray(item.actresses) ? item.actresses : []),
        item.studio || "",
        item.director || "",
      ].join(" ");
      const hay = `${item.title || ""} ${item.file_name || ""} ${item.code_id || ""} ${item.series_title || ""} ${extras}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }

    if (f.scope === "unassigned" && truthyFlag(item.in_playlist)) return false;
    if (f.scope === "assigned" && !truthyFlag(item.in_playlist)) return false;
    if (f.source !== "all" && item.source_type !== f.source) return false;
    if (f.quality !== "all" && qualityBucket(item) !== f.quality) return false;
    if (f.watched === "watched" && !truthyFlag(item.is_watched)) return false;
    if (f.watched === "unwatched" && truthyFlag(item.is_watched)) return false;
    if (f.sub === "has" && !truthyFlag(item.has_subtitle)) return false;
    if (f.sub === "none" && truthyFlag(item.has_subtitle)) return false;
    if (f.meta === "has" && !truthyFlag(item.has_metadata)) return false;
    if (f.meta === "none" && truthyFlag(item.has_metadata)) return false;
    if (f.poster === "has" && !truthyFlag(item.has_poster)) return false;
    if (f.poster === "missing" && truthyFlag(item.has_poster)) return false;

    const classification = String(item.classification_status || "");
    if (f.review === "attention" && classification !== "needs_review" && classification !== "pending" && item.content_category !== "uncategorized") return false;
    if (f.review === "needs_review" && classification !== "needs_review") return false;
    if (f.review === "classified" && classification !== "classified") return false;
    if (f.review === "manual" && classification !== "manually_classified") return false;
    if (f.review === "pending" && classification && classification !== "pending") return false;

    if (f.subq !== "all") {
      const audit = state.library.audit.byId[Number(item.id)];
      const status = audit ? audit.status : "not_available";
      if (status !== f.subq) return false;
    }
    return true;
  }

  function sortLibraryItems(items) {
    const list = items.slice();
    const titleOf = (x) => String(x.title || x.file_name || "").toLowerCase();
    switch (state.library.sort) {
      case "oldest":
        return list.sort((a, b) => entryUpdated(a).localeCompare(entryUpdated(b)));
      case "title":
        return list.sort((a, b) => titleOf(a).localeCompare(titleOf(b), "id"));
      case "rating":
        return list.sort((a, b) => entryStar(b) - entryStar(a) || titleOf(a).localeCompare(titleOf(b), "id"));
      case "rated":
        return list.sort((a, b) => (Number(b.rating) || 0) - (Number(a.rating) || 0) || titleOf(a).localeCompare(titleOf(b), "id"));
      case "runtime":
        return list.sort((a, b) => (Number(b.runtime) || 0) - (Number(a.runtime) || 0));
      case "year":
        return list.sort((a, b) => (Number(b.year) || 0) - (Number(a.year) || 0));
      case "size":
        return list.sort((a, b) => entrySize(b) - entrySize(a));
      case "progress":
        return list.sort((a, b) => entryProgress(b) - entryProgress(a));
      case "newest":
      default:
        return list.sort((a, b) => entryUpdated(b).localeCompare(entryUpdated(a)));
    }
  }

  function filteredItems() {
    return sortLibraryItems(state.items.filter(passesLibraryFilters));
  }

  /* ---------------------- Catalog totals (paginated) ---------------------- */

  // `/api/bootstrap` is paginated: state.items holds only the pages fetched so
  // far. Headline numbers (total, cloud, watched, subtitle coverage, poster
  // coverage) therefore come from the server aggregates in state.stats, and
  // only fall back to counting loaded rows when the server sent no stats.
  const CATEGORY_STAT_KEYS = {
    general_movie: "general_count",
    tv_show: "series_count",
    anime: "anime_count",
    donghua: "donghua_count",
    jav: "jav_count",
    indo: "indo_count",
    indo_movie: "indo_movie_count",
    english_adult: "english_adult_count",
    uncategorized: "uncategorized_count",
  };

  function serverHas(key) {
    const stats = state.stats;
    return Boolean(stats) && stats[key] !== undefined && stats[key] !== null;
  }

  function localCount(pred) {
    let n = 0;
    for (const item of state.items) if (pred(item)) n += 1;
    return n;
  }

  function catalogTotals() {
    const count = (key, fallback) => (serverHas(key) ? Number(state.stats[key]) || 0 : fallback());
    const catCount = (cat) => {
      const key = CATEGORY_STAT_KEYS[cat];
      return key ? count(key, () => localCount((x) => (x.content_category || "uncategorized") === cat)) : 0;
    };
    const total = count("total", () => state.items.length);
    const movieCount = catCount("general_movie") + catCount("indo_movie");
    const seriesCount = catCount("tv_show") + catCount("anime") + catCount("donghua");
    const adultCount = catCount("jav") + catCount("english_adult");
    const indoCount = catCount("indo") + catCount("indo_movie");
    return {
      fromServer: serverHas("total"),
      total,
      // `loaded` is how many rows the browser actually has; `total` is the
      // whole catalog. Never present `loaded` as the catalog size.
      loaded: state.items.length,
      hasMore: state.catalogHasMore,
      cloud: count("cloud_count", () => localCount((x) => x.source_type === "cloud")),
      local: count("local_count", () => localCount((x) => x.source_type === "local")),
      movie: movieCount,
      series: seriesCount,
      adult: adultCount,
      indo: indoCount,
      watched: count("watched_count", () => localCount((x) => truthyFlag(x.is_watched))),
      hasMeta: count("has_metadata_count", () => localCount((x) => truthyFlag(x.has_metadata))),
      hasSub: count("has_subtitle_count", () => localCount((x) => truthyFlag(x.has_subtitle))),
      hasPoster: count("has_poster_count", () => localCount((x) => truthyFlag(x.has_poster))),
      uncategorized: count("uncategorized_count", () => localCount((x) => !x.content_category || x.content_category === "uncategorized")),
    };
  }

  function catalogCategoryCounts() {
    const out = {};
    for (const cat of Object.keys(CATEGORY_STAT_KEYS)) {
      const key = CATEGORY_STAT_KEYS[cat];
      const value = serverHas(key)
        ? Number(state.stats[key]) || 0
        : localCount((x) => (x.content_category || "uncategorized") === cat);
      if (value > 0) out[cat] = value;
    }
    return out;
  }

  // True when any Library filter narrows the loaded rows. The category chip is
  // part of that set: a category view must report the category size, not the
  // whole catalog.
  function hasActiveLibraryFilters() {
    const f = state.library.filters;
    return Boolean(
      String(state.q || "").trim()
      || (state.cat && state.cat !== "all")
      || (f.scope && f.scope !== "all")
      || (f.source && f.source !== "all")
      || (f.quality && f.quality !== "all")
      || (f.watched && f.watched !== "all")
      || (f.sub && f.sub !== "all")
      || (f.subq && f.subq !== "all")
      || (f.meta && f.meta !== "all")
      || (f.poster && f.poster !== "all")
      || (f.review && f.review !== "all")
      || (f.genre && f.genre !== "all")
      || Boolean(String(f.director || "").trim())
      || Boolean(String(f.cast || "").trim())
    );
  }

  // Appends the next catalog page. Filters are applied client-side, so extra
  // pages simply extend state.items and the Library grid grows with them.
  async function loadMoreCatalog() {
    if (state.catalogLoading || !state.catalogHasMore) return;
    state.catalogLoading = true;
    render();
    try {
      const offset = state.items.length;
      const data = await api(`/api/bootstrap?playlist_scope=all&limit=250&offset=${offset}`);
      const incoming = Array.isArray(data.items) ? data.items : [];
      const seen = new Set(state.items.map((x) => Number(x.id)));
      for (const item of incoming) {
        const id = Number(item.id);
        if (seen.has(id)) continue;
        seen.add(id);
        state.items.push(item);
      }
      if (Number.isFinite(Number(data.total))) state.catalogTotal = Number(data.total);
      state.catalogHasMore = Boolean(data.has_more) && incoming.length > 0;
      state.catalogLoaded = state.items.length;
      if (data.stats) state.stats = data.stats;
    } catch (err) {
      toast(err.message);
    } finally {
      state.catalogLoading = false;
      render();
    }
  }

  // Views that group or aggregate client-side (Series) need the whole catalog,
  // not just the first page. This drains the remaining pages once, then renders.
  let catalogDrain = null;
  async function ensureFullCatalog() {
    if (!state.catalogHasMore) return;
    if (catalogDrain) return catalogDrain;
    state.catalogLoading = true;
    catalogDrain = (async () => {
      try {
        let guard = 0;
        while (state.catalogHasMore && guard < 40) {
          guard += 1;
          const offset = state.items.length;
          const data = await api(`/api/bootstrap?playlist_scope=all&limit=250&offset=${offset}`);
          const incoming = Array.isArray(data.items) ? data.items : [];
          const seen = new Set(state.items.map((x) => Number(x.id)));
          let added = 0;
          for (const item of incoming) {
            const id = Number(item.id);
            if (seen.has(id)) continue;
            seen.add(id);
            state.items.push(item);
            added += 1;
          }
          if (Number.isFinite(Number(data.total))) state.catalogTotal = Number(data.total);
          state.catalogHasMore = Boolean(data.has_more) && incoming.length > 0 && added > 0;
          state.catalogLoaded = state.items.length;
          if (data.stats) state.stats = data.stats;
        }
      } catch (err) {
        toast(err.message);
      } finally {
        state.catalogLoading = false;
        catalogDrain = null;
      }
    })();
    return catalogDrain;
  }

  function goLibrary(opts) {
    const options = opts || {};
    state.view = "library";
    state.page = 1;
    if (options.cat !== undefined) state.cat = options.cat;
    if (options.sort) state.library.sort = options.sort;
    if (options.filters) Object.assign(state.library.filters, options.filters);
    // Push, not replace: Back returns to the panel that opened this slice, and
    // the hash keeps the exact filters across a reload or shared link.
    syncRoute("library", "", "push");
    render();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function openLibraryGap(kind) {
    const filter = kind === "metadata" ? "meta" : kind === "poster" ? "poster" : "";
    if (!filter) return;
    state.q = "";
    state.library.sort = "newest";
    state.library.filtersOpen = true;
    Object.assign(state.library.filters, {
      scope: "all", source: "all", quality: "all", watched: "all", sub: "all",
      meta: "all", poster: "all", review: "all", subq: "all",
      genre: "", director: "", cast: "",
    });
    state.library.filters[filter] = filter === "meta" ? "none" : "missing";
    state.library.selection.clear();
    goLibrary({ cat: "all" });
  }

  /* ---------------------- Smart Engine (local preferences) ---------------- */

  async function loadSmartProfile(force) {
    const smart = state.smart;
    if (smart.loading) return;
    if (!force && smart.profile) return;
    smart.loading = true;
    smart.error = "";
    try {
      const data = force
        ? await api("/api/smart/profile?force=1")
        : await api("/api/smart/profile");
      smart.profile = data;
    } catch (err) {
      smart.error = err.message;
    } finally {
      smart.loading = false;
      if (state.view === "home" || state.view === "discover") render();
    }
  }

  async function loadSmartHome() {
    const home = state.smart.home;
    if (home.loading) return;
    home.loading = true;
    home.error = "";
    const controller = new AbortController();
    home.controller = controller;
    try {
      const saved=savedTitles();
      const data=await api("/api/smart/home?limit=14&viewing=1",{
        ...(saved.length ? jsonBody({saved}) : {}), signal: controller.signal
      });
      if(controller.signal.aborted) return;
      home.viewing=data.viewing||null;
      home.savedRows=[...(home.viewing?.saved||[]),...(home.savedRows||[]).filter(x=>!saved.includes(String(x.id)+"|"+(x.created_at||"")))];
      home.rails = Array.isArray(data.rails) ? data.rails : [];
      home.message = String(data.message || "");
      if (data.profile) state.smart.profile = data.profile;
      home.loaded = true;
    } catch (err) {
      // A cancelled request on navigation must not surface as an error.
      if (!err.cancelled && err.code !== "cancelled") {
        home.error = err.message;
        home.loaded = true;
        home.rails = [];
      }
    } finally {
      if (home.controller === controller) home.controller = null;
      home.loading = false;
      if (state.view === "home") render();
    }
  }

  function ensureSmartProfile() {
    if (!state.smart.profile && !state.smart.loading) loadSmartProfile(false);
  }

  /* ------------------------- Local taste profile --------------------------- */

  // The recommendation engine already serves an on-demand taste summary from
  // watched and highly rated titles. Home shows it once per visit so the
  // "For you" rails have a visible, honest explanation.
  async function loadTasteProfile(force) {
    const taste = state.taste;
    if (taste.loading) return;
    if (!force && taste.loaded) return;
    taste.loading = true;
    taste.error = "";
    const controller = new AbortController();
    taste.controller = controller;
    try {
      const data = await api("/api/recommendations/taste-profile", { signal: controller.signal });
      taste.profile = data.profile || null;
      taste.loaded = true;
    } catch (err) {
      // A cancelled request on navigation must not surface as an error.
      if (!err.cancelled && err.code !== "cancelled") {
        taste.error = err.message;
        taste.loaded = true;
      }
    } finally {
      if (taste.controller === controller) taste.controller = null;
      taste.loading = false;
      if (state.view === "home" || state.view === "intelligence") render();
    }
  }

  /* -------------------------- Reference home rails -------------------------- */

  async function loadHomeTop10() {
    const top = state.homeTop;
    if (top.loading) return;
    top.loading = true;
    top.error = "";
    const controller = new AbortController();
    top.controller = controller;
    try {
      const data = await api(`/api/discover/top10?region=${encodeURIComponent(top.region || "US")}`, { method: "POST", signal: controller.signal });
      top.region = data.region || top.region || "US";
      top.sections = Array.isArray(data.sections) ? data.sections : [];
      top.loaded = true;
    } catch (err) {
      if (!err.cancelled && err.code !== "cancelled") {
        top.error = err.message;
        top.sections = [];
        top.loaded = true;
      }
    } finally {
      if (top.controller === controller) top.controller = null;
      top.loading = false;
      if (state.view === "home") render();
    }
  }

  function renderHome(host) {
    // Native entry owns the home render; the controller only captures the
    // hero teardown so the SPA render loop can destroy the RAF cycle.
    heroCarouselDestroy = renderHomeContent(host, homeContext());
  }

  function selectInput(options, value, onChange, ariaLabel) {
    const select = el("select", { class: "v6-input", "aria-label": ariaLabel || "" },
      ...options.map(([key, label]) => el("option", { value: key, text: label, selected: key === value }))
    );
    select.addEventListener("change", () => onChange(select.value));
    return select;
  }

  function filterField(label, control) {
    return el("label", { class: "v6-filter" },
      el("span", { class: "v6-filter__label", text: label }),
      control
    );
  }

  function adoptTask(data, label) {
    const task = data && data.task ? data.task : data;
    if (!task || !task.task_id) return;
    state.task = task;
    state.taskLabel = label || task.label || "Background task";
    syncTaskChip();
    startTaskWatch();
  }

  /* Library bulk actions and subtitle audit now live in
     views/library-actions.js; the controller only injects its context. */
  function libraryActionsContext() {
    return {
      state, el, api, jsonBody, refreshBootstrap, render, toast, numberLabel,
      runAsyncAction, adoptTask, adoptConflictTask, filteredItems, selectInput, row, panel,
      AUDIT_STATUS_LABEL, openClassificationTools,
    };
  }

  let classificationOpening = false;
  let classificationWriteOwner = null;
  async function openClassificationTools() {
    if (classificationOpening) return;
    classificationOpening = true;
    try {
      await api("/api/classification/learned-rules/preview", { ...jsonBody({ limit: 1 }), retry: false });
    } catch (_) {
      toast("Classification tools are unavailable on the running server. Check the backend and restart after deployment.", "error");
      return;
    } finally { classificationOpening = false; }
    const owner = Symbol("classification");
    let tools = null;
    tools = createClassificationTools({
      el, api, jsonBody, confirmDialog,
      selectedIds: () => Array.from(state.library.selection),
      beforeWrite: async () => {
        if (classificationWriteOwner && classificationWriteOwner !== owner) {
          const error = new Error("Classification already running"); error.classificationBusy = true; throw error;
        }
        const data = await api("/api/tasks", { retry: false });
        const active = Array.isArray(data.tasks) ? data.tasks : [];
        if (active.some((task) => task && !String(task.task_type || "").startsWith("news_"))) {
          const error = new Error("A Library task is running"); error.classificationBusy = true; throw error;
        }
        if (classificationWriteOwner && classificationWriteOwner !== owner) {
          const error = new Error("Classification already running"); error.classificationBusy = true; throw error;
        }
        classificationWriteOwner = owner;
      },
      afterWrite: () => { if (classificationWriteOwner === owner) classificationWriteOwner = null; },
      onResult: (message) => toast(message, "info"),
      onUpdated: async (summary) => {
        summary.updated_ids.forEach((id) => state.library.selection.delete(Number(id)));
        if (!await refreshBootstrap(false)) throw new Error("Could not reload the Library.");
        if (state.catalogHasMore) await ensureFullCatalog();
        if (state.view === "library") render();
        if (state.catalogHasMore) throw new Error("Library refresh incomplete.");
      },
    });
    openModal("Classification & learned rules", tools.node, () => tools.dispose());
  }

  function bulkSetWatched(value, btn) {
    return bulkSetWatchedModule(libraryActionsContext(), value, btn);
  }

  function bulkAddToPlaylist(btn) {
    return bulkAddToPlaylistModule(libraryActionsContext(), btn);
  }

  function bulkCreatePlaylist(btn) {
    return bulkCreatePlaylistModule(libraryActionsContext(), btn);
  }

  function bulkPlay(btn) {
    return bulkPlayModule(libraryActionsContext(), btn);
  }

  function toggleSelectFiltered() {
    toggleSelectFilteredModule(libraryActionsContext());
  }

  function toggleSelectPage() {
    toggleSelectPageModule(libraryActionsContext());
  }

  function bulkBar() {
    return renderBulkBarModule(libraryActionsContext());
  }

  function loadSubtitleAuditResults() {
    return loadSubtitleAuditResultsModule(libraryActionsContext());
  }

  function startSubtitleAudit() {
    return startSubtitleAuditModule(libraryActionsContext());
  }

  function subtitleAuditPanel() {
    return renderSubtitleAuditPanelModule(libraryActionsContext());
  }

  function renderLibrary(host) {
    return renderLibraryContent(host, libraryContext());
  }

  /* ------------------------------ Your Videos ----------------------------- */
  // The view itself lives in static/your-videos/ (fragment + controller) so it
  // can be iterated on independently of this monolith. This block only builds
  // the context the controller needs: catalog rows, posters, and the player /
  // playlist bridges that already exist here. Curation actions stay in Katalog.

  let yvDrawerClose = null;

  function yvViewContext() {
    return {
      items: state.items,
      playlists: state.playlists,
      query: state.q,
      posterUrl,
      remoteM3u: (item) => `/api/media/${item.id}/remote-m3u`,
      openMediaDetail,
      openSeriesDetail: (group) => openSeriesDetailView(seriesContext(), group),
      playBrowser: (item) => openBrowserPlayer(item),
      playExternal: (item, player) => playExternal(item, player),
      setWatched: async (item, next) => {
        await api(`/api/media/${item.id}/watched`, jsonBody({ is_watched: next }));
        item.is_watched = next;
      },
      openPlaylist: (item) => openYvPlaylistPicker(item),
      createPlaylist: async (name, ids) => {
        const res = await api("/api/playlists", jsonBody({ name, media_ids: ids }));
        adoptTask(res, `Creating playlist ${name}`);
        await refreshBootstrap(false);
      },
      runAsyncAction,
      sync: () => runTask("sync"),
      scan: () => runTask("scan"),
      toast,
      onSearch: (value) => {
        state.q = String(value || "");
        const global = document.getElementById("v6-search-input");
        if (global) global.value = state.q;
      },
      isActive: () => state.view === "yourvideos",
    };
  }

  function openYvPlaylistPicker(item) {
    const mine = state.playlists.filter((pl) =>
      (Array.isArray(pl.items) ? pl.items : []).some((entry) => Number(entry.id) === Number(item.id))
    );
    const available = state.playlists.filter((pl) => !mine.some((m) => Number(m.id) === Number(pl.id)));
    const body = el("div");
    if (mine.length) {
      body.append(el("p", { class: "v6-panel__note", text: `Already in: ${mine.map((pl) => pl.name || "playlist").join(", ")}` }));
    }
    if (available.length) {
      const select = selectInput(
        available.map((pl) => [String(pl.id), pl.name || "Untitled"]),
        String(available[0].id), () => {}, "Destination playlist"
      );
      body.append(el("div", { class: "v6-inline" },
        select,
        el("button", {
          class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Add",
          onclick: (e) => runAsyncAction(e.currentTarget, async () => {
            const res = await api(`/api/playlists/${Number(select.value)}/items`, jsonBody({ media_ids: [item.id] }));
            adoptTask(res, "Adding item to playlist");
            await refreshBootstrap(false);
            toast("Item added to playlist");
            modal.close();
          }, { busyText: "Adding..." }).catch((err) => {
            if (!adoptConflictTask(err, "Adding item to playlist")) toast(err.message);
          }),
        })
      ));
    } else if (!mine.length) {
      body.append(el("p", { class: "v6-panel__note", text: "No playlists yet. Create one below." }));
    }
    body.append(el("div", { class: "v6-inline", style: "margin-top:10px" },
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "New playlist",
        onclick: async () => {
          const name = window.prompt("New playlist name:", `${item.title || "Video"} playlist`);
          if (!name || !name.trim()) return;
          try {
            const res = await api("/api/playlists", jsonBody({ name: name.trim(), media_ids: [item.id] }));
            adoptTask(res, `Creating playlist ${name.trim()}`);
            await refreshBootstrap(false);
            toast(`Playlist "${name.trim()}" is being created`);
            modal.close();
          } catch (err) {
            if (!adoptConflictTask(err, `Creating playlist ${name.trim()}`)) toast(err.message);
          }
        },
      })
    ));
    const modal = openModal("Add to playlist", body);
  }

  function renderYourVideos(host) {
    if (!window.TorBoxYourVideos) {
      host.append(emptyState(
        "The Your Videos module did not load",
        "Reload the page to load the video library view.",
        [el("button", {
          class: "v6-btn v6-btn--primary", type: "button", text: "Reload",
          onclick: () => window.location.reload(),
        })]
      ));
      return;
    }
    const wrap = el("div", { class: "v6-yv-host" });
    host.append(wrap);
    window.TorBoxYourVideos.mount(wrap, yvViewContext());
    yvDrawerClose = () => window.TorBoxYourVideos.closeOverlays();
  }

  /* -------------------------------- Trakt -------------------------------- */

  const TRAKT_FEEDS = [
    ["recommended", "Recommended"],
    ["watchlist", "Watchlist"],
    ["liked", "Liked Lists"],
  ];

  function traktConnected() {
    return Boolean(state.trakt.status && state.trakt.status.connected);
  }

  async function loadTraktStatus() {
    try {
      const data = await api("/api/trakt/status");
      state.trakt.status = {
        configured: Boolean(data.configured),
        connected: Boolean(data.connected),
        username: data.username || "",
        expires_at: Number(data.expires_at) || 0,
      };
    } catch (err) {
      state.trakt.status = { configured: false, connected: false, username: "", expires_at: 0 };
    }
  }

  async function loadTraktFeed(force) {
    const t = state.trakt;
    if (!traktConnected()) return;
    const tab = t.tab;
    // Each tab is cached independently: switching to a tab that already has
    // cached items re-renders instantly; a never-loaded tab always fetches,
    // otherwise the chip appears stuck on the previous tab's content.
    if (!force && Array.isArray(t.cache[tab])) {
      t.items = t.cache[tab];
      t.error = "";
      t.listSlug = "";
      t.listItems = [];
      render();
      return;
    }
    t.loading = true;
    t.error = "";
    t.items = [];
    t.listSlug = "";
    t.listItems = [];
    render();
    try {
      const limit = tab === "liked" ? 100 : 60;
      const data = await api(`/api/trakt/feeds?feed=${encodeURIComponent(tab)}&limit=${limit}`);
      if (t.tab !== tab) return;
      t.items = Array.isArray(data.results) ? data.results : [];
      t.cache[tab] = t.items;
      t.loadedTab = tab;
    } catch (err) {
      if (t.tab !== tab) return;
      t.items = [];
      t.error = err.message;
    } finally {
      if (t.tab === tab) {
        t.loading = false;
        render();
      }
    }
  }

  /* Trakt rendering migrated to views/trakt-entry.js. */
  function renderTrakt(host) {
    return renderTraktView(host, traktContext());
  }

  /* ------------------------------- Discovery ------------------------------ */

  async function loadDiscover(reset) {
    const d = state.discover;
    if (d.loading) {
      // A category/feed/query change landed mid-flight; reload once it settles.
      d.pending = true;
      return;
    }
    // Capture the request identity so a stale response cannot overwrite a newer
    // selection after the user switched category, feed, or query mid-flight.
    const key = `${d.cat}|${d.feed}|${String(d.q || "").trim()}|${reset ? "1" : "0"}`;
    d.loadKey = key;
    d.loading = true;
    d.error = "";
    if (reset) { d.items = []; d.offset = 0; d.hasMore = false; }
    render();
    try {
      const params = new URLSearchParams({
        category: d.cat,
        feed: d.feed,
        query: d.q,
        limit: "40",
        offset: String(d.offset),
      });
      const data = await api(`/api/discover?${params.toString()}`, { method: "POST" });
      if (d.loadKey !== key) return;
      const rows = Array.isArray(data.results) ? data.results : [];
      d.sourceNotice = String(data.source_notice || "");
      d.items = reset ? rows : d.items.concat(rows);
      d.hasMore = Boolean(data.has_more);
      d.loaded = true;
      d.offset = d.items.length;
    } catch (err) {
      if (d.loadKey !== key) return;
      d.error = err.message;
      if (reset) d.items = [];
      d.loaded = true;
    } finally {
      d.loading = false;
      if (d.pending) {
        d.pending = false;
        loadDiscover(true);
        return;
      }
      render();
    }
  }

  function providerStatusNote(states) {
    if (!Array.isArray(states) || !states.length) return null;
    const parts = states.map((entry) => {
      const status = String(entry.status || "");
      const retry = Number(entry.retry_after_seconds || entry.cooldown_seconds || 0);
      const quota = entry.limit_note ? ` ${entry.limit_note}` : "";
      let label;
      if (status === "results") {
        const indexers = entry.key === "prowlarr" && Number(entry.indexer_count) > 0
          ? ` from ${numberLabel(entry.indexer_count)} indexers`
          : "";
        label = `results (${numberLabel(entry.count || 0)}${indexers})`;
      }
      else if (status === "no_results") label = "no results";
      else if (status === "cooldown") label = `skipped, ${numberLabel(retry)}s cooldown`;
      else if (status === "rate_limited") label = `rate limit reached${quota}${retry ? `, wait ${numberLabel(retry)}s` : ""}`;
      else if (status === "auth_error") label = "key rejected";
      else if (status === "blocked") label = `access blocked${entry.http_status ? ` (HTTP ${entry.http_status})` : ""}`;
      else if (status === "incomplete_config") label = "set URL and API key";
      else if (status === "unavailable_requires_pro") label = "requires TorBox Pro";
      else if (status === "http_error") label = `HTTP error ${entry.http_status || "?"}`;
      else if (entry.http_status === 401 || entry.http_status === 403) label = `key rejected (HTTP ${entry.http_status})`;
      else if (status === "request_error") label = "not responding";
      else label = `error${entry.http_status ? ` HTTP ${entry.http_status}` : ""}`;
      return `${entry.provider || "source"}: ${label}`;
    });
    return el("p", { class: "v6-panel__note", text: `Source status: ${parts.join(" · ")}` });
  }

  function parseReleaseMeta(rawTitle, release) {
    const text = String(rawTitle || "");
    const badges = [];
    let resBucket = "other";
    let packKind = "other";

    if (release.cached === true) badges.push({ text: "⚡ CACHED", tone: "cached" });
    else if (release.kind === "usenet") badges.push({ text: "NZB", tone: "nzb" });
    else if (release.cached == null) badges.push({ text: "CACHE ?", tone: "warn" });
    else badges.push({ text: "TORRENT", tone: "muted" });

    const suspicious = text.match(/\.(exe|scr|bat|cmd|lnk|msi|vbs|ps1|zipx)$/i);
    if (suspicious) {
      badges.push({ text: `⚠ Suspicious (.${suspicious[1].toLowerCase()})`, tone: "danger" });
    }

    if (/\b(2160p|4k|uhd)\b/i.test(text)) {
      resBucket = "4k";
      badges.push({ text: "4K", tone: "4k" });
    } else if (/\b(1080p|fhd)\b/i.test(text)) {
      resBucket = "1080p";
      badges.push({ text: "1080p", tone: "hd" });
    } else if (/\b720p\b/i.test(text)) {
      resBucket = "720p";
      badges.push({ text: "720p", tone: "sd" });
    } else if (/\b(480p|576p)\b/i.test(text)) {
      badges.push({ text: "SD", tone: "muted" });
    }

    const epMatch = text.match(/\b(S\d{1,2}E\d{1,3})\b/i);
    const packMatch = !epMatch && text.match(/\b(S\d{1,2})\b(?!E)/i);
    if (epMatch) {
      packKind = "episode";
      badges.push({ text: epMatch[1].toUpperCase(), tone: "ep" });
    } else if (packMatch || /\b(complete\s*series|season\s*\d+\s*complete|full\s*season)\b/i.test(text)) {
      packKind = "pack";
      badges.push({ text: packMatch ? `${packMatch[1].toUpperCase()} Pack` : "Season Pack", tone: "pack" });
    }

    if (/\b(cam|hdcam|hdts|telesync|workprint)\b/i.test(text)) {
      badges.push({ text: "CAM / TS", tone: "warn" });
    } else if (/\bremux\b/i.test(text)) {
      badges.push({ text: "REMUX", tone: "accent" });
    } else if (/\b(blu-?ray|bdrip|brrip)\b/i.test(text)) {
      badges.push({ text: "BluRay", tone: "subtle" });
    } else if (/\bweb-?dl\b/i.test(text)) {
      badges.push({ text: "WEB-DL", tone: "subtle" });
    } else if (/\bwebrip\b/i.test(text)) {
      badges.push({ text: "WEBRip", tone: "subtle" });
    }

    if (/\b(dv|dovi|dolby\.?vision)\b/i.test(text)) badges.push({ text: "DV", tone: "subtle" });
    else if (/\bhdr(10\+?)?\b/i.test(text)) badges.push({ text: "HDR", tone: "subtle" });

    if (/\b(x265|h\.?265|hevc)\b/i.test(text)) badges.push({ text: "HEVC", tone: "subtle" });

    if (release && release.has_subtitle_files) {
      badges.push({ text: "+ .SRT", tone: "cached" });
    }
    const subTags = [];
    if (/\b(esubs?|eng\.?subs?|english\.?subs?)\b/i.test(text)) subTags.push("ESub");
    else if (/\b(hardsub|hc)\b/i.test(text)) subTags.push("Hardsub");
    else if (/\b(softsub)\b/i.test(text)) subTags.push("Softsub");
    else if (/\b(multi-?subs?|subs?)\b/i.test(text)) subTags.push("SUBS");
    if (/\b(sdh|cc)\b/i.test(text)) subTags.push("SDH");
    const langs = [];
    if (/\b(ENG|ENGLISH)\b/i.test(text)) langs.push("ENG");
    if (/\b(IND|INDO|IDN|INDONESIAN)\b/i.test(text) || /(?:^|[\s.\-_\[])ID(?:$|[\s.\-_\]])/.test(text)) langs.push("ID");
    if (/\b(ITA|ITALIAN)\b/i.test(text)) langs.push("ITA");
    if (/\b(MULTI|DUAL(?:[\s._-]?AUDIO)?)\b/i.test(text)) langs.push("MULTI");
    if (subTags.length || langs.length) {
      const parts = [];
      if (subTags.length) parts.push(subTags.join("/"));
      if (langs.length) parts.push(langs.join("/"));
      badges.push({ text: `SUB: ${parts.join(" · ")}`, tone: "subtle" });
    }

    // Break dense dot/underscore runs cleanly so mobile never truncates mid-token.
    const displayTitle = text.replace(/[._]+/g, " ").replace(/\s{2,}/g, " ").trim() || "Release";
    return { badges, resBucket, packKind, displayTitle, suspicious: Boolean(suspicious) };
  }

  function buildReleaseBucket(bucketRows, renderCard, { isSeries = false } = {}) {
    let activeRes = "all";
    let activePack = "all";
    const cardEntries = bucketRows.map((rel) => {
      const node = renderCard(rel);
      return { node, res: node.dataset.res || "other", pack: node.dataset.pack || "other" };
    });
    const listNode = el("div", { class: "tmh-release-scroll" }, ...cardEntries.map((c) => c.node));
    const emptyFilterNote = el("p", { class: "v6-panel__empty", hidden: true, text: "No releases match this filter." });
    listNode.append(emptyFilterNote);

    const resCounts = { "4k": 0, "1080p": 0, "720p": 0 };
    const packCounts = { pack: 0, episode: 0 };
    cardEntries.forEach((c) => {
      if (resCounts[c.res] != null) resCounts[c.res] += 1;
      if (packCounts[c.pack] != null) packCounts[c.pack] += 1;
    });

    const applyFilters = (bar) => {
      let shown = 0;
      cardEntries.forEach((c) => {
        const okRes = activeRes === "all" || c.res === activeRes;
        const okPack = activePack === "all" || c.pack === activePack;
        const vis = okRes && okPack;
        c.node.hidden = !vis;
        if (vis) shown += 1;
      });
      emptyFilterNote.hidden = shown > 0;
      bar.querySelectorAll("[data-res-filter]").forEach((btn) => {
        btn.classList.toggle("is-active", btn.dataset.resFilter === activeRes);
      });
      bar.querySelectorAll("[data-pack-filter]").forEach((btn) => {
        btn.classList.toggle("is-active", btn.dataset.packFilter === activePack);
      });
    };

    const filterChips = [];
    const availableRes = ["4k", "1080p", "720p"].filter((k) => resCounts[k] > 0);
    if (availableRes.length > 1 || (availableRes.length === 1 && resCounts[availableRes[0]] < cardEntries.length)) {
      const resLabels = { all: "All qualities", "4k": `4K (${resCounts["4k"]})`, "1080p": `1080p (${resCounts["1080p"]})`, "720p": `720p (${resCounts["720p"]})` };
      ["all", ...availableRes].forEach((key) => {
        filterChips.push(el("button", {
          type: "button",
          class: "tmh-rel-filter" + (key === "all" ? " is-active" : ""),
          dataset: { resFilter: key },
          text: resLabels[key],
          onclick: (e) => { activeRes = key; applyFilters(e.currentTarget.closest(".tmh-release-filters")); },
        }));
      });
    }
    if (isSeries && packCounts.pack > 0 && packCounts.episode > 0) {
      if (filterChips.length) filterChips.push(el("span", { class: "tmh-rel-filter__sep", "aria-hidden": "true" }));
      [["all", "All types"], ["pack", `Season packs (${packCounts.pack})`], ["episode", `Episodes (${packCounts.episode})`]].forEach(([key, lbl]) => {
        filterChips.push(el("button", {
          type: "button",
          class: "tmh-rel-filter" + (key === "all" ? " is-active" : ""),
          dataset: { packFilter: key },
          text: lbl,
          onclick: (e) => { activePack = key; applyFilters(e.currentTarget.closest(".tmh-release-filters")); },
        }));
      });
    }

    const filterBar = filterChips.length ? el("div", { class: "tmh-release-filters" }, ...filterChips) : null;
    return el("div", { class: "tmh-release-bucket" }, filterBar, listNode);
  }

  function releaseRowNode(release, item, opts, modal) {
    const category = opts.category || state.discover.cat;
    const season = Number(opts.season) || 1;
    const episode = opts.episode != null && opts.episode !== "" ? Number(opts.episode) : null;
    const replaceMediaId = Number(opts.replaceMediaId) || null;
    const metadataSource = ["anime", "donghua"].includes(String(category).toLowerCase()) ? "anilist" : "reference";
    // The import pipeline (D1/D2/D3) seeds classification and covers from this
    // hint; without it the download lands as an uncategorized row.
    const metadata = {
      name: item.title || "",
      description: item.overview || item.plot || "",
      poster: item.poster_source || item.poster_url || "",
      year: item.year || null,
      rating: Number(item.rating) || 0,
      genres: Array.isArray(item.genres) ? item.genres : [],
      tmdb_id: item.tmdb_id || null,
      anilist_id: item.anilist_id || null,
      _metadataSource: metadataSource,
    };
    const rawTitle = release.title || "Release";
    const parsed = parseReleaseMeta(rawTitle, release);

    const sendButton = el("button", {
      class: "v6-btn v6-btn--sm" + (release.cached ? " v6-btn--primary" : ""),
      type: "button",
      text: release.kind === "usenet" ? "Send NZB" : (release.cached ? "Add cached" : "Download TorBox"),
      onclick: (e) => runAsyncAction(e.currentTarget, async () => {
        const releaseKind = release.kind === "usenet" ? "usenet" : "torrent";
        const request = downloadRequest(releaseKind, {
          magnet: release.magnet,
          nzbUrl: release.nzb_url,
          nzbIndexer: release.nzb_indexer,
          nzbItemId: release.nzb_item_id,
          cacheMode: release.cached ? "cached" : "uncached",
          title: rawTitle,
          category,
          metadata,
          posterUrl: item.poster_source || item.poster_url || "",
          seriesTitle: SERIES_CATEGORIES.has(category) ? (item.series_title || item.title) : "",
          season,
          episode: Number(release.episode) || episode || null,
          replaceMediaId,
          deleteRemoteOnReplace: true,
        });
        await api(request.endpoint, jsonBody(request.body));
        toast(replaceMediaId
          ? "Quality upgrade sent to TorBox. The old version is deleted once the import finishes."
          : "Sent to TorBox Cloud. Auto-import to the Library is running.");
        modal.close();
      }, { busyText: "Sending..." }).catch((err) => toast(err.message)),
    });

    const actions = [];
    if (release.kind === "usenet" && release.nzb_indexer === "drunkenslug" && release.nzb_item_id) {
      const checkButton = el("button", {
        class: "v6-btn v6-btn--sm",
        type: "button",
        text: "Check cache",
        onclick: (e) => {
          const button = e.currentTarget;
          return runAsyncAction(button, async () => {
            const params = new URLSearchParams({
              indexer: "drunkenslug",
              id: release.nzb_item_id,
              title: rawTitle,
            });
            const data = await api(`/api/discovery/nzb/cache-status?${params.toString()}`);
            if (data.configured === false) {
              button.textContent = "TorBox key needed";
              button.title = data.message || "Add the TorBox API key in Settings to check the Usenet cache.";
            } else if (data.checked) {
              button.textContent = data.cached ? "Cached in TorBox" : "Not cached yet";
              button.title = data.message || "";
              if (data.cached) {
                const parentCard = button.closest(".tmh-release-card");
                if (parentCard) parentCard.classList.add("is-cached");
                sendButton.classList.add("v6-btn--primary");
              }
            } else {
              button.textContent = "Cache unknown";
              button.title = `TorBox cache status could not be verified${data.reason ? ` (${data.reason})` : ""}.`;
            }
            button.disabled = true;
          }, { busyText: "Checking..." }).catch((err) => {
            toast(`Cache check failed: ${err.message}`);
          });
        },
      });
      actions.push(checkButton);
    }
    actions.push(sendButton);

    const sizeText = formatBytes(release.size || release.file_size);
    const seedCount = release.seeders != null ? Number(release.seeders) : null;
    const factNodes = [];
    if (release.source) factNodes.push(el("span", { class: "tmh-rel-fact tmh-rel-fact--src", text: release.source }));
    if (seedCount != null && !Number.isNaN(seedCount)) {
      factNodes.push(el("span", {
        class: "tmh-rel-fact" + (seedCount >= 20 ? " tmh-rel-fact--healthy" : ""),
        text: `Seeds: ${numberLabel(seedCount)}`,
      }));
    }
    if (sizeText) factNodes.push(el("span", { class: "tmh-rel-fact", text: sizeText }));

    const card = el("div", {
      class: "tmh-release-card" + (release.cached === true ? " is-cached" : "") + (parsed.suspicious ? " is-suspicious" : ""),
      dataset: { res: parsed.resBucket, pack: parsed.packKind },
    },
      el("div", { class: "tmh-release-card__main" },
        el("div", { class: "tmh-release-card__badges" },
          ...parsed.badges.map((b) => el("span", { class: `tmh-rel-pill tmh-rel-pill--${b.tone}`, text: b.text }))
        ),
        el("div", { class: "tmh-release-card__title", text: parsed.displayTitle, title: rawTitle }),
        factNodes.length ? el("div", { class: "tmh-release-card__facts" }, ...factNodes) : null
      ),
      el("div", { class: "tmh-release-card__actions" }, ...actions)
    );
    return card;
  }

  async function runReleaseSearch(item, opts, host, note, modal) {
    const category = opts.category || state.discover.cat;
    const season = Number(opts.season) || 1;
    const episode = opts.episode != null && opts.episode !== "" ? Number(opts.episode) : null;
    const query = opts.query || item.search_query || item.series_title || item.title || "";
    const body = {
      query,
      category,
      tmdb_id: item.tmdb_id || null,
      imdb_id: item.imdb_id || null,
      year: item.year || null,
      season: SERIES_CATEGORIES.has(category) ? season : null,
      episode: SERIES_CATEGORIES.has(category) ? episode : null,
    };
    const collected = [];
    const seen = new Set();
    const statuses = [];
    const notices = [];
    let cacheCheckOk = null;
    const providerErrors = [];
    const rowKey = (row) => `${row.kind || "torrent"}|${row.hash || row.nzb_item_id || row.title || ""}`;
    const mergeData = (data) => {
      const rows = Array.isArray(data.results) ? data.results : [];
      rows.forEach((row) => {
        const key = rowKey(row);
        if (seen.has(key)) return;
        seen.add(key);
        collected.push(row);
      });
      (data.provider_status || []).forEach((entry) => statuses.push(entry));
      (data.provider_notices || []).forEach((message) => {
        if (!notices.includes(message)) notices.push(message);
      });
      (data.provider_errors || []).forEach((entry) => providerErrors.push(entry));
      if (data.cache_check_ok === false) cacheCheckOk = false;
      else if (data.cache_check_ok === true && cacheCheckOk !== false) cacheCheckOk = true;
    };
    const resolutionScore = (release) => {
      const text = String(release.title || "").toLowerCase();
      if (text.includes("2160p") || text.includes("4k")) return 0;
      if (text.includes("1080p") || text.includes("fhd")) return 1;
      if (text.includes("720p")) return 2;
      return 3;
    };
    let activeSourceTab = "";
    const rankedRows = () => collected.slice().sort((a, b) => (
      (a.cached === true ? 0 : 1) - (b.cached === true ? 0 : 1)
      || resolutionScore(a) - resolutionScore(b)
      || (Number(b.seeders) || 0) - (Number(a.seeders) || 0)
      || (a.kind === "torrent" ? 0 : 1) - (b.kind === "torrent" ? 0 : 1)
    ));
    const fetchStage = (stage) => api("/api/discover/search-cache", {
      ...jsonBody({ ...body, stage }),
      signal: opts.signal || undefined,
      timeout: 0,
      retry: false,
    });
    const render = (pendingSecondStage) => {
      const rows = rankedRows();
      const statusNote = providerStatusNote(statuses);
      const noticeNodes = notices.map((message) => el("p", { class: "v6-panel__note", text: message }));
      const extraInfoNodes = [statusNote, ...noticeNodes].filter(Boolean);
      const foldedStatus = extraInfoNodes.length
        ? foldableInfo("Indexer status", extraInfoNodes, { align: "start" })
        : null;
      if (!rows.length) {
        const names = Array.from(new Set(providerErrors.map((entry) => entry.provider).filter(Boolean)));
        host.replaceChildren(
          el("p", {
            class: "v6-panel__empty",
            text: names.length
              ? `No releases yet. Some sources did not respond: ${names.join(", ")}.`
              : "No related releases from the available indexers right now.",
          }),
          ...(pendingSecondStage ? [el("p", { class: "v6-panel__note v6-inline", role: "status", "aria-live": "polite" },
            el("span", { class: "v6-spinner", "aria-hidden": "true" }),
            el("span", { text: "Still searching Prowlarr/Newznab..." }))] : []),
          ...(foldedStatus ? [foldedStatus] : [])
        );
        return;
      }
      const cachedCount = rows.filter((release) => release.cached === true).length;
      const summary = el("p", {
        class: "v6-panel__note tmh-release-summary",
        text: `${numberLabel(cachedCount)} cached · ${numberLabel(rows.length)} releases found${rows.some((release) => release.cached == null) ? " · some cache statuses unknown" : ""}${pendingSecondStage ? " · searching Prowlarr/Newznab..." : ""}.`,
      });
      const cacheNotice = cacheCheckOk === false
        ? el("p", { class: "v6-panel__note", text: "The TorBox cache status could not be verified; choices will be sent as uncached." })
        : null;
      const allInfo = [cacheNotice, ...extraInfoNodes].filter(Boolean);
      const foldedMeta = allInfo.length
        ? foldableInfo("Indexer status", allInfo)
        : null;

      // Group into flat, scannable tabs instead of 4-layer nested <details> boxes.
      const isSeriesCat = SERIES_CATEGORIES.has(category);
      const buildTabBucket = (bucketRows) => buildReleaseBucket(
        bucketRows,
        (rel) => releaseRowNode(rel, item, { ...opts, category, season, episode }, modal),
        { isSeries: isSeriesCat }
      );

      const cachedBucket = rows.filter((r) => r.kind !== "usenet" && r.cached === true);
      const uncachedBucket = rows.filter((r) => r.kind !== "usenet" && r.cached !== true);
      const nzbBucket = rows.filter((r) => r.kind === "usenet");

      const sourceTabList = [];
      if (cachedBucket.length) {
        sourceTabList.push({ id: "cached", label: "Cached TorBox", count: cachedBucket.length, node: buildTabBucket(cachedBucket) });
      }
      if (uncachedBucket.length) {
        sourceTabList.push({ id: "torrents", label: "Uncached torrents", count: uncachedBucket.length, node: buildTabBucket(uncachedBucket) });
      }
      if (nzbBucket.length) {
        sourceTabList.push({ id: "nzb", label: "Usenet / NZB", count: nzbBucket.length, node: buildTabBucket(nzbBucket) });
      }

      const tabsNode = sourceTabList.length > 1
        ? sourceTabs(sourceTabList, {
          ariaLabel: "Download sources",
          active: activeSourceTab,
          scroll: false,
          onSelect: (id) => { activeSourceTab = id; },
        })
        : (sourceTabList[0] ? sourceTabList[0].node : null);

      host.replaceChildren(
        el("div", { class: "tmh-release-bar" }, summary, foldedMeta),
        tabsNode
      );
    };

    host.replaceChildren(el("p", {
      class: "v6-panel__note v6-inline",
      role: "status",
      "aria-live": "polite",
    },
      el("span", { class: "v6-spinner", "aria-hidden": "true" }),
      el("span", { text: "Searching public indexers and checking the TorBox cache..." })
    ));
    if (note) note.textContent = "Cache check is running.";
    try {
      mergeData(await fetchStage("fast"));
      render(true);
      if (note) note.textContent = "Public indexer results are shown. Prowlarr/Newznab follows.";
    } catch (err) {
      if (err && (err.cancelled || err.name === "AbortError")) {
        host.replaceChildren(el("p", { class: "v6-panel__note", text: "Search cancelled." }));
        if (note) note.textContent = "Search cancelled.";
        return;
      }
      host.replaceChildren(el("p", { class: "v6-panel__empty", text: `Search failed: ${err.message}` }));
      if (note) note.textContent = "Release search failed. Try again.";
      return;
    }

    // Second stage: one cold Prowlarr search costs 8-28 s, so it never blocks
    // the first screen. Cancelling the dialog keeps the public results.
    try {
      mergeData(await fetchStage("configured"));
      render(false);
      if (note) note.textContent = collected.length
        ? "Pick a CACHED release for instant import, or UNCACHED to download in TorBox first."
        : "No releases for this title/season/episode combination.";
    } catch (err) {
      if (err && (err.cancelled || err.name === "AbortError")) return;
      render(false);
      host.prepend(el("p", {
        class: "v6-panel__note",
        text: `Prowlarr/Newznab could not be reached (${err.message}). Public indexer results are still shown.`,
      }));
      if (note) note.textContent = "Public indexer results shown; Prowlarr/Newznab could not be reached.";
    }
  }

  function openReleaseSearch(item, opts) {
    const options = opts || {};
    let controller = new AbortController();
    const host = el("div", null, el("p", { class: "v6-panel__note", text: "Searching Torrent & NZB releases..." }));
    const cancel = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Cancel",
      onclick: () => controller.abort(),
    });
    const box = el("div", null, el("div", { class: "v6-inline" }, cancel), host);
    const modal = openModal(item.title || "Release", box);
    runReleaseSearch(item, { ...options, signal: controller.signal }, host, null, modal)
      .finally(() => {
        cancel.disabled = true;
        controller = null;
      });
  }

  function openDiscoverDetail(item) {
    const category = item.category || state.discover.cat;
    const isSeries = SERIES_CATEGORIES.has(category);
    const seasonInput = isSeries
      ? el("input", { class: "v6-input", type: "number", min: "1", value: "1", "aria-label": "Season" })
      : null;
    const episodeInput = isSeries
      ? el("input", { class: "v6-input", type: "number", min: "1", placeholder: "Optional", "aria-label": "Episode" })
      : null;

    const poster = detailPoster({
      url: coverUrlFrom(item),
      title: item.title,
      initials,
      style: "aspect-ratio:2/3",
      fallbackHidden: true,
    });

    const badges = detailTagRow([
      el("span", { class: "v6-tag tmh-tag--cat", text: CAT_LABELS[category] || "Media" }),
      item.year ? el("span", { class: "v6-tag", text: String(item.year) }) : null,
      Number(item.rating) > 0 ? el("span", { class: "v6-tag tmh-tag--rating", text: `★ ${Number(item.rating).toFixed(1)}` }) : null,
      item.episodes ? el("span", { class: "v6-tag", text: `${numberLabel(item.episodes)} episodes` }) : null,
      discoveryBadgeNode(item, { showIcon: true }),
    ]);

    const genreList = Array.isArray(item.genres) ? item.genres.filter(Boolean).slice(0, 5) : [];
    const genreRow = genreList.length
      ? el("div", { class: "tmh-discover-detail__genres" }, ...genreList.map((g) => el("span", { class: "tmh-genre-pill", text: String(g) })))
      : null;

    const rawSynopsis = String(item.overview || item.plot || "").trim();
    const cleanedSynopsis = rawSynopsis.length === 240 && !/[.!?…)"']$/.test(rawSynopsis)
      ? `${rawSynopsis.replace(/\s+\S*$/, "")}…`
      : rawSynopsis;
    const synopsisText = cleanedSynopsis || "No synopsis yet from the catalog source.";
    const longSynopsis = cleanedSynopsis.length > 260;
    const synopsisP = el("p", {
      class: "tmh-discover-detail__synopsis" + (longSynopsis ? " is-clamped" : ""),
      text: synopsisText,
    });
    let synopsisBlock = synopsisP;
    if (longSynopsis) {
      const expandBtn = el("button", {
        type: "button",
        class: "tmh-synopsis-toggle",
        text: "Show full synopsis",
        "aria-expanded": "false",
        onclick: () => {
          const expanded = !synopsisP.classList.toggle("is-clamped");
          expandBtn.textContent = expanded ? "Show less" : "Show full synopsis";
          expandBtn.setAttribute("aria-expanded", String(expanded));
        },
      });
      synopsisBlock = el("div", { class: "tmh-discover-detail__story" }, synopsisP, expandBtn);
    }

    const searchHost = el("div", { class: "v6-tool__result" });
    const note = el("p", { class: "v6-panel__note", text: "CACHED releases import instantly. UNCACHED can still be sent, but TorBox downloads first before importing to the Library." });
    // D-21: a row that already exists in the Library must be watchable from the
    // sheet. The local index keeps the media id for the matching live row, so
    // "Putar" does not need a second lookup or a trip to the Library view.
    const libraryMatch = discoveryGlobalLibraryMatch(item);
    const libraryMedia = libraryMatch.media_id
      ? { id: libraryMatch.media_id, title: item.title || "" }
      : null;
    let searchController = null;
    const cancelButton = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Cancel",
      hidden: true,
      onclick: () => {
        if (searchController) searchController.abort();
      },
    });
    // Auto-load is the Discovery standard: opening a title starts the source
    // search immediately, and the button is only a retry for a failed/empty
    // pass. The user never has to press "Cari rilis" to see availability.
    const runSearch = async (trigger) => {
      if (searchController) searchController.abort();
      const controller = new AbortController();
      searchController = controller;
      cancelButton.hidden = false;
      const task = () => runReleaseSearch(item, {
        category,
        season: isSeries ? Number(seasonInput.value) || 1 : 1,
        episode: isSeries && episodeInput.value ? Number(episodeInput.value) : null,
        signal: controller.signal,
      }, searchHost, note, modal);
      try {
        if (trigger) await runAsyncAction(trigger, task, { busyText: "Searching..." });
        else await task();
      } finally {
        if (searchController === controller) {
          cancelButton.hidden = true;
          searchController = null;
        }
      }
    };
    const searchButton = el("button", {
      class: libraryMedia ? "v6-btn" : "v6-btn v6-btn--primary", type: "button", text: "Search releases",
      onclick: (e) => runSearch(e.currentTarget),
    });

    const heroActions = el("div", { class: "v6-inline tmh-discover-detail__actions" },
      libraryMedia
        ? el("button", {
          class: "v6-btn v6-btn--primary", type: "button", text: "Watch",
          onclick: () => {
            modal.close();
            openBrowserPlayer(libraryMedia);
          },
        })
        : null,
      libraryMedia
        ? el("button", {
          class: "v6-btn", type: "button", text: "Watch VLC/MPV",
          onclick: () => {
            modal.close();
            playExternal(libraryMedia);
          },
        })
        : null,
      libraryMedia ? el("button", { class: "v6-btn", type: "button", text: "Library details",
        onclick: () => { modal.close(); openMediaDetail(libraryMedia); } }) : null,
      coverSearchFor(item)
    );

    const movieQueryLabel = [item.search_query || item.title || "Title", item.year || ""].filter(Boolean).join(" · ");
    const queryToolbar = el("div", { class: "tmh-source-querybar" },
      isSeries ? el("div", { class: "tmh-source-querybar__inputs" },
        settingsField("Season", seasonInput),
        settingsField("Episode", episodeInput)
      ) : el("div", { class: "tmh-source-querybar__target" },
        el("span", { class: "tmh-source-querybar__kicker", text: "Release query" }),
        el("span", { class: "tmh-source-querybar__query", text: movieQueryLabel })
      ),
      el("div", { class: "tmh-source-querybar__btns" },
        searchButton,
        cancelButton
      )
    );

    const body = el("div", { class: "v6-detail tmh-discover-detail" },
      detailHead(poster, detailInfo([
        badges,
        genreRow,
        synopsisBlock,
        heroActions,
      ])),
      detailSection("Send to TorBox Cloud", [queryToolbar, searchHost], {
        tag: "div",
        actions: [foldableInfo("Release info", [note])],
      })
    );
    const modal = openModal(item.title || "Untitled", body, () => {
      if (searchController) searchController.abort();
    });
    runSearch(null);
  }

  function initChannelTabScroller(tabs) {
    const wrap = tabs.closest(".v6-channel-tabs-wrap");
    if (!wrap) return;
    const prev = wrap.querySelector(".v6-channel-scroll--prev");
    const next = wrap.querySelector(".v6-channel-scroll--next");
    if (!prev || !next) return;
    const step = () => Math.max(140, Math.round(tabs.clientWidth * 0.7));
    const smooth = !(window.matchMedia
      && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
    const sync = () => {
      const max = Math.max(0, tabs.scrollWidth - tabs.clientWidth);
      const scrollable = max > 4;
      wrap.classList.toggle("is-scrollable", scrollable);
      prev.disabled = !scrollable || tabs.scrollLeft <= 1;
      next.disabled = !scrollable || tabs.scrollLeft >= max - 1;
    };
    const go = (direction) => {
      const delta = direction * step();
      if (typeof tabs.scrollBy === "function") {
        tabs.scrollBy({ left: delta, behavior: smooth ? "smooth" : "auto" });
      } else {
        tabs.scrollLeft += delta;
      }
    };
    prev.addEventListener("click", () => go(-1));
    next.addEventListener("click", () => go(1));
    tabs.addEventListener("scroll", sync, { passive: true });
    if (typeof ResizeObserver === "function") {
      const observer = new ResizeObserver(sync);
      observer.observe(tabs);
    }
    // A re-render starts at scrollLeft 0; keep the open channel in view when
    // the user picked one from the far end of the row.
    const active = tabs.querySelector(".v6-channel-tab.is-active");
    if (active) {
      const activeLeft = active.offsetLeft - tabs.offsetLeft;
      if (activeLeft > tabs.clientWidth - active.offsetWidth) {
        tabs.scrollLeft = Math.max(0, activeLeft - (tabs.clientWidth - active.offsetWidth) / 2);
      }
    }
    sync();
  }

  function renderDiscover(host) {
    const d = state.discover;
    if (d.tab !== "mainstream") cancelDiscoverSearch();
    // No page-head here: the top nav already names this view, so the channel
    // tabs double as the view header and keep the poster grid above the fold.
    // These are navigation links, not a tab widget: role=tab promises a
    // tabpanel and roving tabindex that this row never had.
    const tabsWrap = el("div", { class: "v6-channel-tabs-wrap" });
    const tabs = el("nav", {
      class: "v6-channel-tabs", id: "v6-channel-tabs",
      "aria-label": "Discovery channels",
      onkeydown: (event) => {
        const buttons = Array.from(tabs.querySelectorAll("button.v6-channel-tab"));
        const index = buttons.indexOf(document.activeElement);
        if (index < 0 || !buttons.length) return;
        let next = null;
        if (event.key === "ArrowRight") next = (index + 1) % buttons.length;
        else if (event.key === "ArrowLeft") next = (index - 1 + buttons.length) % buttons.length;
        else if (event.key === "Home") next = 0;
        else if (event.key === "End") next = buttons.length - 1;
        if (next == null) return;
        event.preventDefault();
        buttons[next].focus();
      },
    });
    [["mainstream", "Movies & series"], ["movies", "Curated films"], ["adult", "English adult 18+"], ["feeds", "Discovery feeds 18+"], ["drunkenslug", "DrunkenSlug"], ["indo", "Smart Indo Finder"], ["manual", "Manual finder"]].forEach(([key, label]) => {
      const active = d.tab === key || (key === "drunkenslug" && (d.tab === "finder" || d.tab === "selected"));
      const isAdultTab = ["adult", "feeds", "drunkenslug", "indo"].includes(key);
      tabs.append(el("button", {
        class: "v6-channel-tab" + (active ? " is-active" : ""),
        type: "button", text: label,
        "aria-current": active ? "page" : null,
        "data-adult-channel": isAdultTab ? "1" : null,
        onclick: () => switchDiscoverTab(key),
      }));
    });
    const scrollPrev = el("button", {
      class: "v6-channel-scroll v6-channel-scroll--prev", type: "button",
      "aria-label": "Scroll channels left", "aria-controls": "v6-channel-tabs",
      text: "\u2039",
    });
    const scrollNext = el("button", {
      class: "v6-channel-scroll v6-channel-scroll--next", type: "button",
      "aria-label": "Scroll channels right", "aria-controls": "v6-channel-tabs",
      text: "\u203A",
    });
    tabsWrap.append(scrollPrev, tabs, scrollNext);
    host.append(
      el("h1", { class: "v6-sr-only", text: "Discovery" }),
      tabsWrap,
      el("h2", { class: "v6-sr-only", text: "Discovery results" })
    );
    initChannelTabScroller(tabs);
    if (d.tab === "adult") {
      renderAdultDiscover(host);
      return;
    }
    if (d.tab === "feeds") {
      renderFeeds(host);
      return;
    }
    if (d.tab === "movies") {
      renderMovies(host);
      return;
    }
    if (d.tab === "finder" || d.tab === "selected" || d.tab === "drunkenslug") {
      renderDrunkenSlugHub(host);
      return;
    }
    if (d.tab === "indo") {
      renderIndoFinder(host);
      return;
    }
    if (d.tab === "manual") {
      renderFinderManualTab(host);
      return;
    }
    renderMainstreamDiscover(host);
  }

  function primeDiscoverTab(tab) {
    const d = state.discover;
    if (!DISCOVER_TABS.has(tab) || tab === "mainstream") return;
    if (tab === "movies") {
      if (!d.adult.approved) d.adult.approved = adultGateApproved();
      loadCuratedFeeds(false);
      return;
    }
    const a = d.adult;
    if (!a.approved) a.approved = adultGateApproved();
    if (!a.approved) return;
    if (tab === "feeds") {
      ensureFeeds(false);
      return;
    }
    if (tab === "indo") {
      ensureIndoFinder(false);
      return;
    }
    if (tab === "finder") {
      d.dsSub = "finder";
      ensureFinder(false);
      return;
    }
    if (tab === "selected") {
      d.dsSub = "selected";
      ensureSelected(false);
      return;
    }
    if (tab === "manual") return;
    if (tab === "drunkenslug") {
      if (d.dsSub === "selected") ensureSelected(false);
      else if (d.dsSub === "finder") ensureFinder(false);
      return;
    }
    if (!a.loaded && !a.loading && !a.providersLoading) ensureAdultDiscover(false);
  }

  function switchDiscoverTab(tab, options) {
    const d = state.discover;
    if (tab === "finder" || tab === "selected") {
      d.dsSub = tab;
      tab = "drunkenslug";
    }
    if (d.tab === tab) return;
    d.tab = DISCOVER_TABS.has(tab) ? tab : "mainstream";
    if (state.view === "discover") {
      syncRoute("discover", d.tab, (options && options.history) || "push");
    }
    render();
    primeDiscoverTab(d.tab);
  }

  /* The controls above the search (type/order groups) share one band so a
     phone gets three toolbar rows instead of four: the band scrolls sideways
     instead of wrapping each group onto its own row (D-05b budget at 390px).
     On a wide screen the band is an ordinary flex row and changes nothing. */
  function toolbarLead(...nodes) {
    return el("div", { class: "v6-toolbar__lead" }, ...nodes.filter(Boolean));
  }

  /* Shared Discovery search capsule (icon + input + clear + submit). Film &
     Serial, Film Kurasi, and the movie search tool all use this shape so a
     search box is identical wherever it appears in the Discovery hub. The
     icon must carry an explicit size: a viewBox-only <svg> expands to the
     whole capsule and leaves the text input a few pixels wide. */
  function discoverySearchCapsule(spec) {
    const opts = spec || {};
    const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    icon.setAttribute("viewBox", "0 0 24 24");
    icon.setAttribute("width", "16");
    icon.setAttribute("height", "16");
    icon.setAttribute("fill", "none");
    icon.setAttribute("stroke", "currentColor");
    icon.setAttribute("stroke-width", "2.2");
    icon.setAttribute("aria-hidden", "true");
    icon.setAttribute("class", "v6-discover-search__icon");
    const circle = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    circle.setAttribute("cx", "11");
    circle.setAttribute("cy", "11");
    circle.setAttribute("r", "7");
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", "m21 21-4.3-4.3");
    icon.append(circle, path);

    const value = String(opts.value || "");
    const clear = el("button", {
      class: "v6-discover-search__clear", type: "button", text: "\u00D7",
      title: "Clear search", "aria-label": "Clear search", hidden: !value,
    });
    const input = el("input", {
      type: "search", value, class: "v6-discover-search__input",
      placeholder: opts.placeholder || "Search titles...",
      "aria-label": opts.label || "Search titles",
      oninput: (e) => {
        clear.hidden = !e.target.value;
        if (typeof opts.onInput === "function") opts.onInput(e.target.value);
      },
    });
    clear.addEventListener("click", () => {
      input.value = "";
      clear.hidden = true;
      input.focus();
      if (typeof opts.onClear === "function") opts.onClear();
    });
    const submit = el("button", {
      class: "v6-discover-search__submit", type: "submit",
      text: opts.submitText || "Search", disabled: Boolean(opts.disabled),
    });
    const form = el("form", {
      class: "v6-discover-search" + (opts.wide ? " v6-discover-search--wide" : ""),
      role: "search",
      onsubmit: (e) => {
        e.preventDefault();
        if (typeof opts.onSearch === "function") opts.onSearch(input.value.trim());
      },
    }, icon, input, clear, submit);
    return { form, input, clear, submit };
  }

  /* Live typing is debounced so a five-letter title costs one request, not
     five. The status node lives outside the view so a repaint cannot remove
     the region mid-announcement. */
  const DISCOVER_SEARCH_DEBOUNCE_MS = 320;
  let discoverSearchTimer = 0;
  let discoverLiveNode = null;

  function cancelDiscoverSearch() {
    if (!discoverSearchTimer) return;
    clearTimeout(discoverSearchTimer);
    discoverSearchTimer = 0;
  }

  function announceDiscover(message) {
    if (!message) return;
    if (!discoverLiveNode || !discoverLiveNode.isConnected) {
      discoverLiveNode = el("p", {
        class: "v6-sr-only", role: "status", "aria-live": "polite", "aria-atomic": "true",
      });
      document.body.append(discoverLiveNode);
    }
    if (discoverLiveNode.textContent !== message) discoverLiveNode.textContent = message;
  }

  function renderMainstreamDiscover(host) {
    const d = state.discover;
    if (!d.loaded && !d.loading) { loadDiscover(true); return; }

    const cats = [["general_movie", "Movies"], ["tv_show", "TV shows"], ["anime", "Anime"], ["donghua", "Donghua"]];
    const feeds = [["trending", "Trending"], ["popular", "Popular"], ["top_rated", "Top rated"]];

    // One glass toolbar holds every control so the page shows a single filter
    // row above the grid instead of five stacked pill rows.
    const catBar = el("div", { class: "v6-segmented", role: "group", "aria-label": "Media type" });
    cats.forEach(([k, lbl]) => catBar.append(el("button", {
      class: "v6-segmented__btn" + (d.cat === k ? " is-active" : ""),
      type: "button", text: lbl,
      "aria-pressed": d.cat === k ? "true" : "false",
      onclick: () => {
        cancelDiscoverSearch();
        d.cat = k;
        loadDiscover(true);
      },
    })));

    const feedSelect = el("select", {
      class: "v6-sort__select", "aria-label": "Discovery result order",
      onchange: (e) => {
        cancelDiscoverSearch();
        d.feed = e.target.value;
        d.q = "";
        loadDiscover(true);
      },
    }, ...feeds.map(([k, lbl]) => el("option", {
      value: k, selected: d.feed === k, text: lbl,
    })));
    const feedBar = el("label", { class: "v6-sort" },
      el("span", { class: "v6-sort__label", text: "Sort" }),
      feedSelect,
      el("span", { class: "v6-sort__caret", "aria-hidden": "true", text: "\u25BE" })
    );

    const search = discoverySearchCapsule({
      value: d.q,
      label: "Search Discovery titles",
      onInput: (raw) => {
        cancelDiscoverSearch();
        const next = String(raw || "").trim();
        const applied = String(d.q || "").trim();
        const pending = next !== applied;
        search.form.classList.toggle("is-pending", pending);
        search.form.setAttribute("aria-busy", pending ? "true" : "false");
        if (!pending) return;
        discoverSearchTimer = setTimeout(() => {
          discoverSearchTimer = 0;
          if (!search.form.isConnected) return;
          search.form.classList.remove("is-pending");
          search.form.setAttribute("aria-busy", "false");
          d.q = next;
          announceDiscover(next ? `Searching for "${next}"...` : "Loading Discovery titles...");
          loadDiscover(true);
        }, DISCOVER_SEARCH_DEBOUNCE_MS);
      },
      onSearch: (q) => {
        cancelDiscoverSearch();
        search.form.classList.remove("is-pending");
        search.form.setAttribute("aria-busy", "false");
        d.q = q;
        if (q) recordDiscoverSearch(q);
        loadDiscover(true);
      },
      onClear: () => {
        cancelDiscoverSearch();
        search.form.classList.remove("is-pending");
        search.form.setAttribute("aria-busy", "false");
        if (d.q) { d.q = ""; recordDiscoverSearch(""); loadDiscover(true); }
      },
    });

    const hideChip = el("button", {
      class: "v6-filter-toggle" + (d.hideLibrary ? " is-active" : ""),
      type: "button", role: "switch",
      "aria-checked": d.hideLibrary ? "true" : "false",
      title: "Hide titles already in your Library",
      onclick: () => { d.hideLibrary = !d.hideLibrary; render(); },
    },
      el("span", { class: "v6-filter-toggle__dot", "aria-hidden": "true" }),
      el("span", { text: "Hide in Library" })
    );

    const toolbar = el("div", { class: "v6-discover-toolbar" },
      toolbarLead(
        catBar,
        el("span", { class: "v6-toolbar__divider", "aria-hidden": "true" }),
        feedBar
      ),
      el("span", { class: "v6-toolbar__divider", "aria-hidden": "true" }),
      search.form,
      el("span", { class: "v6-toolbar__divider", "aria-hidden": "true" }),
      hideChip
    );
    host.append(toolbar);
    if (d.sourceNotice) host.append(el("p", { class: "v6-panel__note", text: d.sourceNotice }));

    const visible = d.hideLibrary ? d.items.filter((it) => !discoveryInLibrary(it)) : d.items;
    const hiddenCount = d.items.length - visible.length;
    const catLabel = (cats.find(([k]) => k === d.cat) || [d.cat, "Movies"])[1];
    const feedLabel = (feeds.find(([k]) => k === d.feed) || [d.feed, "Trending"])[1];
    const context = d.q ? `Search: "${d.q}"` : `${catLabel} \u00B7 ${feedLabel}`;
    const metaText = d.items.length
      ? `${numberLabel(visible.length)} titles \u00B7 ${context}${hiddenCount > 0 ? ` \u00B7 ${numberLabel(hiddenCount)} hidden from Library` : ""}`
      : "";
    const empty = d.items.length
      ? {
        title: "Every title is already in your Library",
        body: "Turn off the filter or load more to see new candidates.",
        actions: [
          el("button", { class: "v6-btn", type: "button", text: "Load more", disabled: d.loading, onclick: () => loadDiscover(false) }),
        ],
      }
      : {
        title: "No results yet",
        body: "Try another keyword or change the category.",
      };
    const sourceName = ["anime", "donghua"].includes(d.cat) ? "AniList" : "Rotten Tomatoes";
    const infoNode = foldableInfo("Info", [
      `${catLabel} uses ${sourceName} catalog metadata. Click any poster to view details and automatically search available TorBox releases.`,
      "Use Hide in Library to focus on titles you have not added yet. Series, Anime, and Donghua support Season and Episode selection inside the detail sheet.",
    ]);
    const introBar = el("div", { class: "tmh-discover-metabar" },
      metaText ? el("p", { class: "v6-discover-meta", text: metaText }) : el("span", { style: "flex:1 1 auto" }),
      infoNode
    );
    renderCatalog(host, {
      emptyState,
      error: d.error,
      errorTitle: "Discovery could not load",
      errorActions: [
        el("button", { class: "v6-btn v6-btn--primary", type: "button", text: "Open settings", onclick: () => openSettingsSection("connections") }),
        el("button", { class: "v6-btn", type: "button", text: "Try again", onclick: () => loadDiscover(true) }),
      ],
      loading: d.loading,
      loadingText: "Loading Discovery catalog...",
      items: visible,
      intro: introBar,
      empty,
      hasMore: Boolean(d.hasMore),
      moreWhenEmpty: true,
      moreVariant: "pagination",
      moreLabel: "Load more",
      moreLoading: d.loading,
      onMore: () => loadDiscover(false),
      renderItem: (it) => videoCard(it, {
        title: it.title,
        variant: "poster",
        fallbackText: it.title,
        initials,
        cover: coverAttrs(coverUrlFrom(it)),
        badges: [
          // The active type tab already names the category ("Movies", "TV shows", ...).
          // Print it only when a search row differs from the active category id.
          CAT_LABELS[it.category] && it.category !== d.cat
            ? el("span", { class: "v6-badge", text: CAT_LABELS[it.category] })
            : null,
          discoveryRatingBadge(it),
          discoveryBadgeNode(it, { iconOnly: true, hideNot: false }),
        ],
        onOpen: () => openDiscoverDetail(it),
        bodyNodes: [
          // Catalogue entries carry a year but no runtime or age rating; the
          // episode count belongs to the detail sheet.
          discoveryFactLine([it.year ? String(it.year) : ""]),
        ],
      }),
    });
    if (metaText && !d.loading) announceDiscover(metaText);
  }

  /* --------------------------- Adult Discovery ---------------------------- */

  function adultGateApproved() {
    try {
      return localStorage.getItem(ADULT_GATE_KEY) === "1";
    } catch (_) {
      return false;
    }
  }

  function approveAdultGate() {
    try {
      localStorage.setItem(ADULT_GATE_KEY, "1");
    } catch (_) {
      /* Mode privat: konfirmasi berlaku untuk sesi ini saja. */
    }
    state.discover.adult.approved = true;
    state.discover.finder.approved = true;
    render();
    if (state.view === "roxxy") {
      loadRoxxyCatalog(true);
      return;
    }
    if (state.discover.tab === "movies") {
      const c = state.discover.curated;
      if (c.sub) loadCuratedItems(c.sub, false);
      return;
    }
    if (state.discover.tab === "feeds") {
      ensureFeeds(true);
      return;
    }
    if (state.discover.tab === "finder") ensureFinder(true);
    else if (state.discover.tab === "indo") ensureIndoFinder(true);
    else if (state.discover.tab === "drunkenslug") return;
    else ensureAdultDiscover(true);
  }

  function approveAdultSeriesGate() {
    // Series view only needs the confirmation flag; it must not trigger an
    // adult discovery request just because the shared gate button did.
    try {
      localStorage.setItem(ADULT_GATE_KEY, "1");
    } catch (_) {
      /* Mode privat: konfirmasi berlaku untuk sesi ini saja. */
    }
    state.discover.adult.approved = true;
    state.discover.finder.approved = true;
    render();
  }

  function revokeAdultGate() {
    try {
      localStorage.removeItem(ADULT_GATE_KEY);
    } catch (_) {
      /* Mode privat: konfirmasi hanya hidup selama sesi. */
    }
    state.discover.adult.approved = false;
    state.discover.adult.loaded = false;
    state.discover.adult.items = [];
    state.discover.finder.approved = false;
    state.discover.indo.approved = false;
    state.discover.feeds.items = [];
    state.discover.feeds.loaded = false;
    state.discover.feeds.loadedKey = "";
    state.discover.feeds.page = 1;
    state.discover.feeds.hasMore = false;
    if (HOVER_REVEAL_ROXXY_SOURCES.has(state.roxxy.source)) {
      state.roxxy.items = [];
      state.roxxy.searchState = null;
    }
    render();
    toast("18+ mode hidden.");
  }

  function adultGateExitButton() {
    return el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Hide 18+",
      "aria-pressed": "true",
      title: "Remove the 18+ confirmation in this browser and hide adult content.",
      onclick: revokeAdultGate,
    });
  }

  function durationLabel(seconds) {
    const total = Math.round(Number(seconds) || 0);
    if (total <= 0) return "";
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    if (h > 0) return `${h}h ${m}m`;
    if (m > 0) return `${m}m ${s}s`;
    return `${s}s`;
  }

  function adultFileSize(item) {
    const value = Number((item && (item.file_size != null ? item.file_size : item.size_bytes)) || 0);
    return value > 0 ? formatBytes(value) : "";
  }

  function sortAdultItemsBySize(items) {
    return items
      .map((item, index) => ({ item, index, size: Number(item.file_size || item.size_bytes) || 0 }))
      .sort((a, b) => (b.size - a.size) || (a.size ? 0 : b.size ? 1 : 0) || (a.index - b.index))
      .map((entry) => entry.item);
  }

  async function loadAdultProviders() {
    const a = state.discover.adult;
    const data = await api("/api/adult/providers");
    a.providers = Array.isArray(data.providers) ? data.providers : [];
    a.modes = Array.isArray(data.modes) && data.modes.length
      ? data.modes
      : [
        { id: "popular", label: "Popular" },
        { id: "new", label: "New" },
        { id: "top_rated", label: "Top rated" },
      ];
    if (!["all", "free_nzb", "free_torrent"].includes(a.provider)) {
      const spec = a.providers.find((p) => p.id === a.provider);
      if (!spec || spec.active === false) a.provider = "all";
    }
  }

  function adultProviderModes(providerId) {
    const a = state.discover.adult;
    if (providerId === "free_nzb") {
      return [{ id: "newest", label: "Newest" }, { id: "size", label: "Largest size" }];
    }
    if (providerId === "free_torrent") return [];
    if (providerId === "all") return a.modes;
    const spec = a.providers.find((p) => p.id === providerId);
    const supported = spec && Array.isArray(spec.modes) ? spec.modes : [];
    const modes = a.modes.filter((m) => supported.includes(m.id));
    return modes.length ? modes : a.modes.slice(0, 1);
  }

  function ensureAdultDiscover(force) {
    const a = state.discover.adult;
    if (!a.approved) a.approved = adultGateApproved();
    if (!a.approved) return;
    if (!a.providers.length) {
      if (a.providersLoading) return;
      a.providersLoading = true;
      a.error = "";
      render();
      loadAdultProviders()
        .then(() => {
          a.providersLoading = false;
          if (!a.providers.length) {
            a.error = "No adult catalog source is active yet. Use free NZB/Torrent or paste a page link.";
            render();
            return;
          }
          loadAdultFeed(force);
        })
        .catch((err) => {
          a.providersLoading = false;
          a.error = err.message;
          render();
        });
      return;
    }
    loadAdultFeed(force);
  }

  async function loadAdultFeed(force, append) {
    const a = state.discover.adult;
    if (!a.approved) return;
    if (a.loading) {
      // A provider/mode change landed mid-flight; reload once it settles.
      a.pending = true;
      return;
    }
    const q = a.q.trim();
    const page = append ? a.page + 1 : 1;
    const key = `${a.provider}|${a.mode}|${q}|${page}`;
    const routeKey = `${a.provider}|${a.mode}|${page}`;
    const freeSource = ["free_nzb", "free_torrent"].includes(a.provider);
    // Sorting by size only makes sense when the active provider actually
    // offers that mode; every other mode keeps the server's own order.
    const sizeSort = a.mode === "size"
      && adultProviderModes(a.provider).some((m) => m.id === "size");
    const spec = a.provider === "all" ? null : a.providers.find((p) => p.id === a.provider);
    const searchOnly = Boolean(spec && spec.search && Array.isArray(spec.modes) && spec.modes.length === 0);
    if ((freeSource || searchOnly) && !q) {
      a.items = [];
      a.warnings = [];
      a.hasMore = false;
      a.error = "";
      a.page = 1;
      a.loadedKey = key;
      a.loaded = true;
      render();
      return;
    }
    if (!force && !append && a.loadedKey === key && a.loaded) {
      render();
      return;
    }
    a.loading = true;
    a.error = "";
    a.page = page;
    render();
    try {
      let data;
      if (a.provider === "free_nzb") {
        const params = new URLSearchParams({ q, sort: a.mode === "size" ? "size" : "newest" });
        data = await api(`/api/adult/nzb/search?${params.toString()}`);
      } else if (a.provider === "free_torrent") {
        data = await api(`/api/adult/nzb/torrents?q=${encodeURIComponent(q)}`);
      } else if (q) {
        const params = new URLSearchParams({ q, page: String(page) });
        if (a.provider !== "all") params.set("providers", a.provider);
        data = await api(`/api/adult/search?${params.toString()}`);
      } else {
        const params = new URLSearchParams({ provider: a.provider, mode: a.mode, page: String(page) });
        data = await api(`/api/adult/feed?${params.toString()}`);
      }
      const rows = Array.isArray(data.items) ? data.items : [];
      if (routeKey !== `${a.provider}|${a.mode}|${page}`) return;
      const combined = append ? a.items.concat(rows) : rows;
      a.items = sizeSort ? sortAdultItemsBySize(combined) : combined;
      a.warnings = freeSource
        ? (Array.isArray(data.providers)
          ? data.providers
            .filter((p) => p.status === "error")
            .map((p) => ({ message: `${p.label || p.provider || p.id}: ${p.error || "not responding"}` }))
          : [])
        : (Array.isArray(data.warnings) ? data.warnings : []);
      a.hasMore = freeSource ? false : Boolean(data.has_more);
      a.loadedKey = key;
      a.loaded = true;
      if (a.healthOpen) {
        loadAdultProviders().then(() => render()).catch(() => {});
      }
    } catch (err) {
      if (routeKey !== `${a.provider}|${a.mode}|${page}`) return;
      if (!append) {
        a.items = [];
        a.warnings = [];
      } else {
        a.page = page - 1;
      }
      a.error = err.message;
    } finally {
      a.loading = false;
      if (a.pending) {
        a.pending = false;
        loadAdultFeed(true);
        return;
      }
      render();
    }
  }

  function runAdultSearch() {
    const a = state.discover.adult;
    if (a.q.trim() && a.q.trim().length < 2) {
      toast("The keyword needs at least 2 characters.");
      return;
    }
    a.loadedKey = "";
    loadAdultFeed(true);
  }

  function adultGateNode(title) {
    return el("div", { class: "v6-gate" },
      el("span", { class: "v6-gate__badge", text: "18+" }),
      el("h2", { class: "v6-gate__title", text: title || "English Adult Discovery" }),
      el("p", {
        class: "v6-gate__text",
        text: "This section contains an adult catalog from public sources. Confirm that you are 18 years or older to continue.",
      }),
      el("button", {
        class: "v6-btn v6-btn--primary", type: "button",
        text: "I'm 18+ — show catalog",
        onclick: approveAdultGate,
      })
    );
  }

  function adultEmptyText(a) {
    if (a.provider === "free_nzb") return "Enter a title or release code to search NZB. Video feeds are not available on this source.";
    if (a.provider === "free_torrent") return "Enter a title or release code to search torrents from several indexers.";
    const spec = a.provider === "all" ? null : a.providers.find((p) => p.id === a.provider);
    if (spec && spec.search && Array.isArray(spec.modes) && spec.modes.length === 0) {
      return "This source only supports search. Type a keyword with at least 2 characters.";
    }
    return "Try another source, mode, or a shorter keyword.";
  }

  function adultHealthDot(status) {
    if (status === "ok") return "v6-healthrow__dot--ok";
    if (status === "cooldown" || status === "search_only") return "v6-healthrow__dot--warn";
    if (status === "blocked" || status === "disabled") return "v6-healthrow__dot--off";
    return "v6-healthrow__dot--warn";
  }

  function adultHealthRank(p) {
    if (p.status === "cooldown") return 0;
    if (p.status === "blocked" && p.switchable) return 0;
    if (p.user_disabled) return 3;
    if (p.active === false) return 2;
    return 1;
  }

  function adultHealthRow(a, p) {
    const label = p.user_disabled
      ? "disabled"
      : (ADULT_STATUS_LABEL[p.status] || p.status || "");
    const wait = Number(p.cooldown_seconds) > 0
      ? ` · ${Math.ceil(Number(p.cooldown_seconds) / 60)} min`
      : "";
    const rate = p.success_rate == null ? "—" : `${p.success_rate}%`;
    const latency = Number(p.last_latency_ms) > 0 ? `${numberLabel(p.last_latency_ms)} ms` : "—";
    const parts = [
      `success ${rate}`,
      `latency ${latency}`,
      Number(p.samples) ? `${numberLabel(p.samples)} samples` : null,
      Number(p.failures) ? `${numberLabel(p.failures)} consecutive failures` : null,
      p.last_error ? `error ${p.last_error}` : null,
      p.webdl === "ok" ? "WebDL" : p.webdl === "conditional" ? "WebDL?" : null,
    ].filter(Boolean);
    const toggle = p.switchable
      ? el("button", {
        class: "v6-btn v6-btn--sm",
        type: "button",
        text: p.user_disabled ? "Enable" : "Disable",
        "aria-pressed": p.user_disabled ? "true" : "false",
        disabled: a.healthBusy === p.id,
        onclick: () => toggleAdultProvider(p),
      })
      : null;
    return el("div", { class: "v6-healthrow" },
      el("div", { class: "v6-healthrow__head" },
        el("span", { class: "v6-healthrow__dot " + adultHealthDot(p.status) }),
        el("span", { class: "v6-healthrow__label", text: p.label || p.id }),
        el("span", { class: "v6-tag", text: label + wait })
      ),
      el("span", { class: "v6-healthrow__meta", text: parts.join(" · ") }),
      toggle
    );
  }

  function adultHealthPanel(a) {
    const active = a.providers.filter((p) => p.active).length;
    const attention = a.providers.filter((p) => p.status === "cooldown"
      || (p.status === "blocked" && p.switchable)).length;
    const off = a.providers.filter((p) => p.user_disabled).length;
    const rows = a.providers
      .slice()
      .sort((left, right) => adultHealthRank(left) - adultHealthRank(right)
        || String(left.label || left.id).localeCompare(String(right.label || right.id), "id"));
    const head = el("div", { class: "v6-health__head" },
      el("div", { class: "v6-inline" },
        el("h3", { class: "v6-tool__title", text: "Source health" }),
        el("span", { class: "v6-panel__note", text: `${active} active · ${attention} need attention · ${off} disabled` })
      ),
      el("div", { class: "v6-inline" },
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button",
          text: a.healthBusy === "refresh" ? "Loading..." : "Refresh",
          disabled: a.healthBusy === "refresh",
          onclick: () => refreshAdultHealth(),
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button",
          text: a.healthOpen ? "Close" : "Open",
          "aria-expanded": a.healthOpen ? "true" : "false",
          onclick: () => {
            a.healthOpen = !a.healthOpen;
            render();
            if (a.healthOpen) refreshAdultHealth();
          },
        })
      )
    );
    const body = a.healthOpen
      ? el("div", { class: "v6-healthgrid" },
        ...rows.map((p) => adultHealthRow(a, p)),
        el("p", {
          class: "v6-panel__note",
          text: "Metrics are computed from real catalog requests. Disabled sources are excluded from automatic feeds/searches until enabled again.",
        })
      )
      : null;
    return el("section", { class: "v6-tool v6-health" }, head, body);
  }

  async function refreshAdultHealth() {
    const a = state.discover.adult;
    if (a.healthBusy) return;
    a.healthBusy = "refresh";
    render();
    try {
      await loadAdultProviders();
    } catch (err) {
      toast(err.message);
    } finally {
      a.healthBusy = "";
      render();
    }
  }

  async function toggleAdultProvider(provider) {
    const a = state.discover.adult;
    if (a.healthBusy) return;
    const turningOn = Boolean(provider.user_disabled);
    a.healthBusy = provider.id;
    render();
    let changed = false;
    try {
      await api(`/api/adult/providers/${encodeURIComponent(provider.id)}/toggle`,
        jsonBody({ enabled: turningOn }));
      await loadAdultProviders();
      if (a.provider === provider.id && !turningOn) a.provider = "all";
      a.loadedKey = "";
      changed = true;
      toast(`${provider.label || provider.id} ${turningOn ? "enabled" : "disabled"}.`);
    } catch (err) {
      toast(err.message);
    } finally {
      a.healthBusy = "";
      render();
      if (changed) loadAdultFeed(true);
    }
  }

  function renderAdultDiscover(host) {
    const a = state.discover.adult;
    if (!a.approved) a.approved = adultGateApproved();
    if (!a.approved) {
      host.append(adultGateNode());
      return;
    }
    if (!a.providers.length) {
      if (a.error) {
        host.append(emptyState("Adult sources unavailable", a.error, [
          el("button", {
            class: "v6-btn", type: "button", text: "Try again",
            onclick: () => ensureAdultDiscover(true),
          }),
        ]));
        return;
      }
      host.append(el("p", { class: "v6-panel__empty", text: "Loading adult catalog sources..." }));
      return;
    }

    const providerOptions = [["all", "All sources"]];
    a.providers.forEach((p) => {
      if (!p.enabled || p.active === false) return;
      const status = ADULT_STATUS_LABEL[p.status] || p.status || "";
      providerOptions.push([p.id, `${p.label || p.id}${status ? ` (${status})` : ""}`]);
    });
    providerOptions.push(["free_nzb", "Free NZB · TorBox Usenet"]);
    providerOptions.push(["free_torrent", "Free torrent · TorBox"]);

    // One glass toolbar, the same shape as Film & Serial and Film Kurasi:
    // provider dropdown, mode segments, the compact search capsule, and the
    // 18+ exit action at the right. Everything above the grid stays one row.
    const providerSelect = selectInput(providerOptions, a.provider, (value) => {
      a.provider = value;
      const modes = adultProviderModes(value);
      const modeIds = modes.map((m) => m.id);
      if (!modeIds.includes(a.mode)) a.mode = modeIds[0] || "popular";
      if (value === "free_nzb" || value === "free_torrent") a.mode = value === "free_nzb" ? "newest" : "popular";
      a.loadedKey = "";
      loadAdultFeed(true);
    }, "Adult catalog source");
    providerSelect.className = "v6-sort__select";
    const providerBar = el("label", { class: "v6-sort v6-sort--provider" },
      el("span", { class: "v6-sort__label", text: "Source" }),
      providerSelect,
      el("span", { class: "v6-sort__caret", "aria-hidden": "true", text: "\u25BE" })
    );

    const modes = adultProviderModes(a.provider);
    let modeBar = null;
    if (modes.length) {
      modeBar = el("div", { class: "v6-segmented", role: "group", "aria-label": "Adult catalog mode" });
      modes.forEach((mode) => {
        const active = a.mode === mode.id;
        modeBar.append(el("button", {
          class: "v6-segmented__btn" + (active ? " is-active" : ""),
          type: "button", text: mode.label,
          "aria-pressed": active ? "true" : "false",
          onclick: () => {
            a.mode = mode.id;
            if (a.provider !== "free_nzb") a.q = "";
            a.loadedKey = "";
            loadAdultFeed(true);
          },
        }));
      });
    }

    const search = discoverySearchCapsule({
      value: a.q,
      placeholder: a.provider === "free_nzb"
        ? "Search NZB releases..."
        : a.provider === "free_torrent"
          ? "Search English Adult torrents..."
          : "Search titles on adult sources...",
      label: "Search the English Adult catalog",
      onSearch: (q) => { a.q = q; runAdultSearch(); },
      onClear: () => { a.q = ""; a.loadedKey = ""; loadAdultFeed(true); },
    });
    // Keep the query live while typing, matching the previous adult behaviour.
    search.input.addEventListener("input", () => { a.q = search.input.value; });

    const toolbar = el("div", { class: "v6-discover-toolbar" },
      toolbarLead(
        providerBar,
        el("span", { class: "v6-toolbar__divider", "aria-hidden": "true" }),
        modeBar,
        modeBar ? el("span", { class: "v6-toolbar__divider", "aria-hidden": "true" }) : null
      ),
      search.form,
      el("span", { style: "flex:1 1 auto" }),
      adultGateExitButton()
    );
    host.append(toolbar);

    const providerLabel = (providerOptions.find(([key]) => key === a.provider) || ["", "All sources"])[1];
    const modeLabel = modes.find((mode) => mode.id === a.mode);
    const metaParts = [];
    if (a.items.length) metaParts.push(`${numberLabel(a.items.length)} ${a.items.length === 1 ? "item" : "items"}`);
    metaParts.push(providerLabel);
    if (modeLabel) metaParts.push(modeLabel.label);
    if (a.provider === "free_torrent") metaParts.push("sorted by seeds");
    if (a.q) metaParts.push(`Search "${a.q}"`);
    host.append(el("div", { class: "tmh-discover-metabar" },
      el("p", { class: "v6-discover-meta", text: metaParts.join(" \u00B7 ") }),
      foldableInfo("Info", [
        "English Adult 18+ aggregates configured adult catalog providers plus Free NZB and Free Torrent sources.",
        "Hover or focus any poster to reveal artwork. Click a card to inspect stream sources, WebDL, TorBox cache, or NZB.",
      ])
    ));

    const manual = a.providers.filter((p) => p.manual);
    if (manual.length) {
      // Manual links are a fallback for blocked sources, not a control row:
      // fold them so the first poster keeps its place above the fold.
      host.append(el("details", { class: "v6-warning-fold v6-manual-sources" },
        el("summary", { text: `${numberLabel(manual.length)} manual source${manual.length === 1 ? "" : "s"}` }),
        el("div", { class: "v6-warning-fold__body v6-inline" },
          ...manual.map((p) => el("button", {
            class: "v6-btn v6-btn--sm", type: "button",
            text: `Paste link ${p.label || p.id}`,
            onclick: () => openAdultManualLink(p),
          }))
        )
      ));
    }
    appendAll(host, adultHealthPanel(a));
    if (a.warnings.length) {
      // Collapsed by default: ten provider warnings above the grid used to
      // push the first cards below the fold.
      host.append(el("details", { class: "v6-warning-fold" },
        el("summary", { text: `${numberLabel(a.warnings.length)} source warning${a.warnings.length === 1 ? "" : "s"}` }),
        el("div", { class: "v6-warning-fold__body" },
          ...a.warnings.slice(0, 10).map((warn) => el("p", {
            class: "v6-panel__note", text: warn && warn.message ? warn.message : String(warn),
          }))
        )
      ));
    }

    if (a.error && !a.items.length) {
      host.append(emptyState("Could not load the adult catalog", a.error, [
        el("button", {
          class: "v6-btn", type: "button", text: "Try again",
          onclick: () => loadAdultFeed(true),
        }),
      ]));
      return;
    }
    if (a.error) {
      host.append(el("p", {
        class: "v6-panel__note",
        text: `Could not load the next page: ${a.error}`,
      }));
    }
    if (a.loading && !a.items.length) {
      host.append(
        el("div", { class: "tmh-discover-loading", role: "status", "aria-live": "polite" },
          el("span", { class: "v6-spinner", "aria-hidden": "true" }),
          el("span", { text: "Loading the adult catalog..." })
        ),
        el("div", { class: "v6-grid v6-grid--discovery tmh-discover-skeleton", "aria-hidden": "true" },
          ...Array.from({ length: 6 }, () =>
            el("div", { class: "tmh-discover-skeleton__card" },
              el("div", { class: "tmh-discover-skeleton__poster" }),
              el("div", { class: "tmh-discover-skeleton__line" })
            )
          )
        )
      );
      return;
    }
    if (!a.items.length) {
      host.append(emptyState("No items yet", adultEmptyText(a)));
      return;
    }

    const grid = el("div", { class: "v6-grid v6-grid--discovery" });
    a.items.forEach((item) => grid.append(adultCard(item)));
    host.append(grid);
    if (a.hasMore) {
      host.append(el("div", { class: "v6-pagination" },
        el("button", {
          class: "v6-btn", type: "button",
          text: a.loading ? "Loading..." : "Load more",
          disabled: a.loading,
          onclick: () => loadAdultFeed(false, true),
        })
      ));
    }
  }

  /* ----------------------- Discovery card standard ------------------------- */
  /* UI-DESIGN D-21. Every Discovery Hub card shows the same two things around
   * the artwork: at most two poster badges - the rating and the shared Library
   * verdict - and one fact line under the title: "year | duration | age".
   * Source labels, WebDL capability, quality, size, views, seeds, Tomat, ids,
   * and ranker reasons all belong to the detail sheet, so the poster is never
   * buried under a wall of pills and no card repeats the active tab's label. */
  function discoveryRatingBadge(item) {
    const score = Number(item.rating);
    return score > 0
      ? el("span", { class: "v6-badge", text: `★ ${score.toFixed(1)}` })
      : null;
  }

  function discoveryCardBadges(item) {
    return [
      discoveryRatingBadge(item),
      // Show all three Library states (In / Was / Not in Library) as compact icons on cover grids.
      libraryStatusNode(item, { baseClass: "v6-badge", iconOnly: true, hideNot: false }),
    ];
  }

  function discoveryFactLine(parts) {
    return subLine(parts, " | ");
  }

  function adultCard(item) {
    const title = item.title || "Untitled";
    const open = () => {
      if (item.kind === "usenet") openAdultNzbItem(item);
      else if (item.kind === "torrent") openAdultTorrentItem(item);
      else openAdultProviderDetail(item);
    };
    return videoCard(item, {
      title,
      fallbackText: title,
      initials,
      variant: "poster",
      cover: coverAttrs(coverUrlFrom(item)),
      badges: discoveryCardBadges(item),
      badgesClass: "v6-card__badges v6-card__badges--adult",
      cardClass: "v6-card v6-card--adult v6-card--hover-cover",
      ariaLabel: `Open ${title}`,
      titleAttr: `Open ${title}`,
      onOpen: open,
      bodyNodes: [
        // Adult sources publish no year and carry no per-item age rating; the
        // tab itself is the 18+ statement, so the line degrades to duration.
        discoveryFactLine([durationLabel(item.duration_sec)]),
      ],
    });
  }

  /* ------------------------- Adults Media Finder -------------------------- */

  function ensureFinder(force) {
    const f = state.discover.finder;
    if (!f.approved) f.approved = adultGateApproved();
    if (!f.approved) return;
    loadFinderRegistry(force);
  }

  async function loadFinderRegistry(force) {
    const f = state.discover.finder;
    if (f.sitesLoading) return;
    if (!force && f.sitesLoaded) return;
    f.sitesLoading = true;
    f.sitesError = "";
    render();
    try {
      const data = await api("/api/adult/registry");
      f.sites = Array.isArray(data.items) ? data.items : [];
      f.contentLabels = data.content_labels && typeof data.content_labels === "object"
        ? data.content_labels
        : {};
      f.kindLabels = data.kind_labels && typeof data.kind_labels === "object"
        ? data.kind_labels
        : {};
      f.catalogOverview = data.catalog && typeof data.catalog === "object"
        ? data.catalog
        : null;
      f.sitesLoaded = true;
    } catch (err) {
      f.sitesError = err.message;
    } finally {
      f.sitesLoading = false;
      render();
    }
  }

  function finderVisibleSites() {
    const f = state.discover.finder;
    if (f.content === "all") return f.sites;
    return f.sites.filter((site) => site.content === f.content);
  }

  function finderContentLabel(content) {
    const labels = state.discover.finder.contentLabels || {};
    if (labels[content]) return labels[content];
    if (content === "jav") return "JAV";
    if (content === "english_adult") return "English Adult";
    return "All";
  }

  function setFinderContent(value) {
    const f = state.discover.finder;
    f.content = ["all", "english_adult", "jav"].includes(value) ? value : "all";
    if (f.siteId) {
      const site = f.sites.find((row) => row.id === f.siteId);
      if (!site || (f.content !== "all" && site.content !== f.content)) f.siteId = "";
    }
    f.siteIds = (f.siteIds || []).filter((siteId) => {
      const site = f.sites.find((row) => row.id === siteId);
      return site && (f.content === "all" || site.content === f.content);
    });
    f.siteId = f.siteIds.length === 1 ? f.siteIds[0] : "";
    f.items = [];
    f.error = "";
    f.message = "";
    f.manualSites = [];
    f.warnings = [];
    f.siteReport = [];
    f.dsMode = false;
    f.dsQuery = "";
    f.hint = "";
    f.catalogMode = false;
    f.catalogState = null;
    f.page = 1;
    f.hasMore = false;
    f.loaded = false;
    f.loadedKey = "";
    if (f.siteId || f.q.trim()) loadFinderSearch(true);
    else render();
  }

  function selectFinderSite(site) {
    const f = state.discover.finder;
    f.siteId = site.id;
    f.siteIds = [site.id];
    f.q = "";
    f.items = [];
    f.error = "";
    f.message = "";
    f.manualSites = [];
    f.warnings = [];
    f.siteReport = [];
    f.dsMode = false;
    f.dsQuery = "";
    f.hint = "";
    f.catalogMode = false;
    f.catalogState = null;
    f.page = 1;
    f.hasMore = false;
    f.loaded = false;
    f.loadedKey = "";
    loadFinderSearch(true);
  }

  function resetFinder() {
    const f = state.discover.finder;
    f.siteId = "";
    f.siteIds = [];
    f.q = "";
    f.items = [];
    f.error = "";
    f.message = "";
    f.manualSites = [];
    f.warnings = [];
    f.siteReport = [];
    f.dsMode = false;
    f.dsQuery = "";
    f.hint = "";
    f.catalogMode = false;
    f.catalogState = null;
    f.page = 1;
    f.hasMore = false;
    f.loaded = false;
    f.loadedKey = "";
    render();
  }

  /* ----------------------- Selected Adults Media -------------------------- */
  /* Registry-style keyword cards: each card names one predefined keyword and
   * opening it searches DrunkenSlug by that exact keyword (no registry site,
   * no site domain). Setup mirrors Adults Media Finder: 18+ gate, card grid
   * first, then the DrunkenSlug NZB result grid with the shared detail sheet. */

  function ensureSelected(force) {
    const s = state.discover.selected;
    if (!s.approved) s.approved = adultGateApproved();
    if (!s.approved) return;
    loadSelectedCards(force);
  }

  async function loadSelectedCards(force) {
    const s = state.discover.selected;
    if (s.loading) return;
    if (!force && s.loaded) return;
    s.loading = true;
    s.error = "";
    render();
    try {
      const data = await api("/api/adult/selected");
      s.cards = Array.isArray(data.items) ? data.items : [];
      s.total = Number(data.total) || s.cards.length;
      s.note = String(data.note || "");
      s.catalogOverview = data.catalog && typeof data.catalog === "object" ? data.catalog : null;
      s.loaded = true;
    } catch (err) {
      s.error = err.message;
    } finally {
      s.loading = false;
      render();
    }
  }

  function selectSelectedKeyword(card) {
    const s = state.discover.selected;
    s.cardId = String(card.id || "");
    s.keyword = String(card.keyword || card.label || "");
    s.label = String(card.label || card.keyword || "");
    s.coverUrl = /^https:\/\//i.test(String(card.cover_url || "")) ? String(card.cover_url) : "";
    s.items = [];
    s.resultsError = "";
    s.resultsLoaded = false;
    s.error = "";
    s.message = "";
    s.hint = "";
    s.page = 1;
    s.hasMore = false;
    s.loadedKey = "";
    loadSelectedSearch(true);
  }

  function resetSelected() {
    const s = state.discover.selected;
    s.cardId = "";
    s.keyword = "";
    s.label = "";
    s.coverUrl = "";
    s.items = [];
    s.resultsError = "";
    s.resultsLoaded = false;
    s.message = "";
    s.hint = "";
    s.page = 1;
    s.hasMore = false;
    s.loadedKey = "";
    render();
  }

  function setSelectedOrder(value) {
    const s = state.discover.selected;
    if (s.order === value || !FINDER_ORDERS.some((entry) => entry[0] === value)) return;
    s.order = value;
    s.loadedKey = "";
    if (s.keyword.trim()) loadSelectedSearch(true);
    else render();
  }

  async function refreshSelectedCatalog() {
    const s = state.discover.selected;
    if (!s.cardId || s.loadingResults) return;
    s.loadedKey = "";
    s.refreshCatalog = true;
    loadSelectedSearch(true);
  }

  async function loadSelectedSearch(force, append) {
    const s = state.discover.selected;
    const keyword = s.keyword.trim();
    if (!keyword) {
      s.items = [];
      s.resultsLoaded = true;
      s.hasMore = false;
      render();
      return;
    }
    if (s.loadingResults) {
      s.pending = true;
      return;
    }
    const page = append ? s.page + 1 : 1;
    const key = `${s.cardId}|${s.order}|${page}`;
    if (!force && !append && s.loadedKey === key && s.resultsLoaded) {
      render();
      return;
    }
    const catalogOrder = s.order === "popular" ? "grabs" : "newest";
    const keyNow = () => `${s.cardId}|${s.order}|${s.page}`;
    s.loadingResults = true;
    s.resultsError = "";
    s.page = page;
    render();
    try {
      const params = new URLSearchParams({
        card: s.cardId,
        page: String(page),
        per_page: "40",
        order: catalogOrder,
      });
      // First page fills an empty/stale card once; "Load more" and order
      // switches stay database-only. "Refresh releases" forces a refresh.
      if (!append) params.set("sync", "1");
      if (!append && s.refreshCatalog) params.set("refresh", "1");
      s.refreshCatalog = false;
      const data = await api(`/api/adult/selected/catalog?${params.toString()}`);
      if (key !== keyNow()) return;
      if (data.ok === false) {
        if (append) s.page = page - 1;
        else s.items = [];
        s.resultsError = String(data.error || data.message || "Could not load the keyword catalog.");
        s.hint = String(data.hint || "");
        return;
      }
      const rows = Array.isArray(data.items) ? data.items : [];
      const merged = append ? s.items.concat(rows) : rows;
      const seen = new Set();
      s.items = merged.filter((row) => {
        const id = row.id || row.nzb_item_id || row.title;
        if (!id || seen.has(id)) return false;
        seen.add(id);
        return true;
      });
      s.catalogState = data.state && typeof data.state === "object" ? data.state : null;
      s.configured = data.configured !== false;
      s.hint = String(data.hint || "");
      s.message = String(data.message || data.sync_note || "");
      s.hasMore = Boolean(data.has_more);
      s.loadedKey = key;
      s.resultsLoaded = true;
    } catch (err) {
      s.refreshCatalog = false;
      if (key !== keyNow()) return;
      if (append) s.page = page - 1;
      else s.items = [];
      s.resultsError = err.message;
    } finally {
      s.loadingResults = false;
      if (s.pending) {
        s.pending = false;
        loadSelectedSearch(true);
        return;
      }
      render();
    }
  }

  function selectedKeywordCard(card) {
    const cover = /^https?:\/\//i.test(String(card.cover_url || "")) ? String(card.cover_url) : "";
    const isLogo = /google\.com\/s2\/favicons|\/favicon\/|-logo\.png/i.test(cover);
    const label = String(card.label || card.keyword || "?");
    const media = el("span", { class: "v6-registry-card__media" + (isLogo ? " is-logo" : "") },
      el("span", { class: "tmh-selected-art" },
        el("span", { class: "tmh-selected-art__badge", text: isLogo ? "Studio" : "Theme" }),
        el("span", { class: "tmh-selected-art__title", text: label })
      )
    );
    if (cover) {
      const img = el("img", {
        ...coverAttrs(cover), alt: "", loading: "lazy", decoding: "async",
        referrerpolicy: "no-referrer",
      });
      img.addEventListener("error", () => {
        img.remove();
        media.classList.remove("is-logo");
      });
      media.append(img);
    }
    const count = Number(card.catalog_count) || 0;
    const synced = String(card.catalog_synced_at || "")
      ? discoveryDateLabel(String(card.catalog_synced_at).slice(0, 10))
      : "";
    return el("button", {
      class: "v6-registry-card",
      type: "button",
      title: `Open cataloged releases for "${card.keyword || card.label}"`,
      onclick: () => selectSelectedKeyword(card),
    },
      media,
      el("span", { class: "v6-registry-card__label", text: card.label }),
      el("span", {
        class: "v6-registry-card__meta",
        text: "DrunkenSlug keyword",
      }),
      el("span", {
        class: "v6-registry-card__domain",
        text: card.keyword && card.keyword !== card.label ? `Search: ${card.keyword}` : "",
      }),
      el("span", {
        class: "v6-tag" + (count ? " v6-tag--ok" : ""),
        text: `${numberLabel(count)} cataloged release${count === 1 ? "" : "s"}`,
      }),
      synced
        ? el("span", {
          class: "v6-registry-card__source",
          text: `Updated ${synced}`,
        })
        : null
    );
  }

  const DRUNKENSLUG_SUBTABS = [
    ["finder", "Adults Media Finder"],
    ["selected", "Selected Adults Media"],
    ["browse", "New Release DSG"],
  ];

  function renderDrunkenSlugHub(host) {
    const d = state.discover;
    if (d.tab === "finder" || d.tab === "selected") {
      d.dsSub = d.tab;
      d.tab = "drunkenslug";
    }
    const activeSub = DRUNKENSLUG_SUBTABS.some(([k]) => k === d.dsSub) ? d.dsSub : "finder";
    d.dsSub = activeSub;
    const subTabs = el("nav", {
      class: "v6-channel-tabs v6-channel-tabs--sub",
      "aria-label": "DrunkenSlug sub-channels",
      onkeydown: (event) => {
        const buttons = Array.from(subTabs.querySelectorAll("button.v6-channel-tab"));
        const index = buttons.indexOf(document.activeElement);
        if (index < 0 || !buttons.length) return;
        let next = null;
        if (event.key === "ArrowRight") next = (index + 1) % buttons.length;
        else if (event.key === "ArrowLeft") next = (index - 1 + buttons.length) % buttons.length;
        else if (event.key === "Home") next = 0;
        else if (event.key === "End") next = buttons.length - 1;
        if (next == null) return;
        event.preventDefault();
        buttons[next].focus();
      },
    });
    DRUNKENSLUG_SUBTABS.forEach(([key, label]) => {
      const active = activeSub === key;
      subTabs.append(el("button", {
        class: "v6-channel-tab" + (active ? " is-active" : ""),
        type: "button",
        text: label,
        "aria-current": active ? "page" : null,
        onclick: () => {
          if (d.dsSub === key) return;
          d.dsSub = key;
          render();
          if (key === "finder") ensureFinder(false);
          else if (key === "selected") ensureSelected(false);
        },
      }));
    });
    const section = el("section", { class: "v6-tool v6-tool--flush" }, subTabs);
    if (activeSub === "selected") renderSelected(section);
    else if (activeSub === "browse") renderDrunkenSlug(section);
    else renderFinder(section);
    host.append(section);
  }

  function renderSelected(host) {
    const s = state.discover.selected;
    if (!s.approved) s.approved = adultGateApproved();
    if (!s.approved) {
      host.append(adultGateNode("Selected Adults Media"));
      return;
    }
    if (!s.loaded) {
      if (s.error) {
        host.append(emptyState("Could not load keyword cards", s.error, [
          el("button", {
            class: "v6-btn", type: "button", text: "Try again",
            onclick: () => loadSelectedCards(true),
          }),
        ]));
        return;
      }
      if (s.loading) {
        host.append(
          el("div", { class: "tmh-discover-loading", role: "status", "aria-live": "polite" },
            el("span", { class: "v6-spinner", "aria-hidden": "true" }),
            el("span", { text: "Loading keyword cards..." })
          ),
          skeletonReleaseList(6)
        );
        return;
      }
      loadSelectedCards(false);
      return;
    }
    if (!s.cardId) {
      const catalogBusy = Boolean(state.task && state.task.running);
      const overview = s.catalogOverview || null;
      const catalogCreated = overview && overview.created_at
        ? discoveryDateLabel(String(overview.created_at).slice(0, 10))
        : "";
      const catalogSynced = overview && overview.last_sync_at
        ? discoveryDateLabel(String(overview.last_sync_at).slice(0, 10))
        : "";
      const metaParts = [];
      if (overview) {
        metaParts.push(
          `Catalog: ${numberLabel(overview.total_items || 0)} releases across `
          + `${numberLabel(overview.cards_with_items || 0)}/${numberLabel(overview.cards_total || s.cards.length)} keywords`
        );
        if (catalogCreated) metaParts.push(`table created ${catalogCreated}`);
        if (catalogSynced) metaParts.push(`last updated ${catalogSynced}`);
      } else {
        metaParts.push(`${numberLabel(s.cards.length)} keyword card${s.cards.length === 1 ? "" : "s"}`);
      }
      host.append(
        el("div", { class: "v6-discover-toolbar" },
          el("span", { class: "v6-panel__note", text: `${numberLabel(s.cards.length)} keyword card${s.cards.length === 1 ? "" : "s"}` }),
          el("span", { style: "flex:1 1 auto" }),
          el("button", {
            class: "v6-btn v6-btn--sm", type: "button",
            text: catalogBusy ? "Updating keywords..." : "Update keywords",
            disabled: catalogBusy,
            title: "Fetch the latest releases from DrunkenSlug for every keyword card (one API call per keyword). Older releases stay saved.",
            onclick: () => runTask("selectedKeywords"),
          }),
          adultGateExitButton()
        ),
        el("div", { class: "tmh-discover-metabar" },
          el("p", { class: "v6-discover-meta", text: metaParts.join(" \u00B7 ") }),
          foldableInfo("Info", [
            "Selected Adults Media groups curated keyword cards backed by DrunkenSlug NZB (category XXX 6000).",
            "Searches go through DrunkenSlug NZB; site domains are not contacted.",
          ])
        )
      );
      if (!s.cards.length) {
        host.append(emptyState("No cards yet", "The keyword list is not available yet."));
        return;
      }
      const registry = el("div", { class: "v6-registry" });
      s.cards.forEach((card) => registry.append(selectedKeywordCard(card)));
      host.append(registry);
      return;
    }

    if (!s.resultsLoaded && !s.loadingResults && !s.resultsError) {
      loadSelectedSearch(true);
      return;
    }

    const orderSelect = selectInput(
      FINDER_ORDERS, s.order, setSelectedOrder,
      "Sort Selected Adults Media results",
    );
    orderSelect.className = "v6-sort__select";
    const orderBar = el("label", { class: "v6-sort" },
      el("span", { class: "v6-sort__label", text: "Sort" }),
      orderSelect,
      el("span", { class: "v6-sort__caret", "aria-hidden": "true", text: "\u25BE" })
    );

    host.append(
      el("div", { class: "v6-discover-toolbar" },
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Back to cards",
          onclick: resetSelected,
        }),
        orderBar,
        el("span", { style: "flex:1 1 auto" }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Refresh releases",
          disabled: s.loadingResults,
          onclick: refreshSelectedCatalog,
        })
      ),
      el("div", { class: "tmh-discover-metabar" },
        el("p", { class: "v6-discover-meta", text: `${s.label || s.keyword} · ${numberLabel(s.items.length)} releases` }),
        foldableInfo("Info", [
          `Cataloged releases from DrunkenSlug NZB (category XXX 6000) for keyword "${s.keyword}".`,
          "If fewer than 100 releases, the query is loosened automatically. No requests are made to site domains.",
        ])
      )
    );
    if (s.message) host.append(el("p", { class: "v6-panel__note", text: s.message }));
    if (s.configured === false) {
      host.append(el("div", { class: "v6-inline" },
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Open Settings",
          onclick: () => showView("settings"),
        })
      ));
    }
    if (s.resultsError) {
      host.append(emptyState("Could not load search", s.resultsError, [
        el("button", {
          class: "v6-btn", type: "button", text: "Try again",
          onclick: () => loadSelectedSearch(true),
        }),
      ]));
      return;
    }
    if (s.loadingResults && !s.items.length) {
      host.append(skeletonReleaseList(6));
      return;
    }
    if (!s.items.length) {
      host.append(emptyState(
        "No DrunkenSlug releases yet",
        s.hint || (s.configured === false
          ? "Fill in the DrunkenSlug API key in Settings to search releases for this keyword."
          : "Try another sort or open a different keyword card.")
      ));
      return;
    }
    const grid = el("div", { class: "v6-grid v6-grid--discovery" });
    s.items.forEach((item) => grid.append(finderNzbCard(item)));
    host.append(grid);
    if (s.hasMore) {
      host.append(el("div", { class: "v6-pagination" },
        el("button", {
          class: "v6-btn", type: "button",
          text: s.loadingResults ? "Loading..." : "Load more",
          disabled: s.loadingResults,
          onclick: () => loadSelectedSearch(false, true),
        })
      ));
    }
  }

  function setFinderOrder(value) {
    const f = state.discover.finder;
    if (f.order === value || !FINDER_ORDERS.some((entry) => entry[0] === value)) return;
    f.order = value;
    f.loadedKey = "";
    if (f.siteId || f.q.trim()) loadFinderSearch(true);
    else render();
  }

  function runFinderSearch() {
    const f = state.discover.finder;
    const query = f.q.trim();
    const selected = f.siteIds || (f.siteId ? [f.siteId] : []);
    if (!query && !selected.length) {
      toast("Pick a site or enter a keyword.");
      return;
    }
    if (!query && selected.length > 1) {
      toast("Pick one site or enter a keyword to search several sites.");
      return;
    }
    if (query && query.length < 2) {
      toast("Enter a keyword with at least 2 characters.");
      return;
    }
    f.loadedKey = "";
    loadFinderSearch(true);
  }

  async function loadFinderSearch(force, append) {
    const f = state.discover.finder;
    const query = f.q.trim();
    const selectedSiteIds = (f.siteIds && f.siteIds.length)
      ? f.siteIds
      : (f.siteId ? [f.siteId] : []);
    if (!query && !selectedSiteIds.length) {
      f.items = [];
      f.error = "";
      f.message = "";
      f.dsMode = false;
      f.hint = "";
      f.loaded = true;
      f.hasMore = false;
      render();
      return;
    }
    if (f.loading) {
      f.pending = true;
      return;
    }
    const page = append ? f.page + 1 : 1;
    const key = `${selectedSiteIds.join(",")}|${f.content}|${f.order}|${query}|${page}`;
    if (!force && !append && f.loadedKey === key && f.loaded) {
      render();
      return;
    }
    // Every registry site is backed by DrunkenSlug, never by its own page.
    // A single site uses its server-side keyword; several sites are sent as a
    // list and merged by the server; a free keyword with no site selected is a
    // DrunkenSlug category search as well. The legacy site-domain path remains
    // only for a site whose registry entry is not nzb_ready.
    const selectedSites = selectedSiteIds
      .map((id) => (f.sites || []).find((site) => site.id === id))
      .filter(Boolean);
    const allSelectedReady = selectedSiteIds.length > 0
      && selectedSites.length === selectedSiteIds.length
      && selectedSites.every((site) => site.nzb_ready);
    const useDs = selectedSiteIds.length === 0 ? true : allSelectedReady;
    const keyNow = () => `${selectedSiteIds.join(",")}|${f.content}|${f.order}|${f.q.trim()}|${page}`;
    // A single site without a typed query reads the curated catalogue in
    // SQLite (real DrunkenSlug release covers) instead of spending an API call
    // per page view. A typed query or several sites still searches live.
    const catalogMode = useDs && !query && selectedSiteIds.length === 1;
    f.loading = true;
    f.error = "";
    f.page = page;
    f.catalogMode = catalogMode;
    render();
    try {
      let url;
      if (catalogMode) {
        const catParams = new URLSearchParams({
          site: selectedSiteIds[0],
          page: String(page),
          per_page: "40",
          order: f.order === "popular" ? "grabs" : "newest",
        });
        // First page asks the server to fill an empty/stale catalogue once;
        // "Muat lebih banyak" and order switches stay database-only.
        if (!append) catParams.set("sync", "1");
        url = `/api/discovery/drunkenslug/catalog?${catParams.toString()}`;
      } else if (useDs) {
        const dsOrder = f.order === "recent" ? "newest" : f.order === "popular" ? "grabs" : "relevance";
        const dsParams = new URLSearchParams({
          page: String(page),
          per_page: "40",
          order: dsOrder,
        });
        if (selectedSiteIds.length === 1) dsParams.set("site", selectedSiteIds[0]);
        else if (selectedSiteIds.length > 1) dsParams.set("sites", selectedSiteIds.join(","));
        if (query) dsParams.set("q", query);
        url = `/api/discovery/drunkenslug/browse?${dsParams.toString()}`;
      } else {
        const params = new URLSearchParams({
          page: String(page),
          per_page: "40",
          order: f.order,
        });
        if (query) params.set("q", query);
        if (selectedSiteIds.length > 1) params.set("sites", selectedSiteIds.join(","));
        else if (selectedSiteIds.length === 1) params.set("site", selectedSiteIds[0]);
        else if (f.content !== "all") params.set("content", f.content);
        url = `/api/adult/finder/search?${params.toString()}`;
      }
      const data = await api(url);
      if (key !== keyNow()) return;
      if (data.ok === false) {
        if (append) f.page = page - 1;
        else f.items = [];
        f.dsMode = useDs;
        f.hint = String(data.hint || "");
        f.error = String(data.error || data.message || "DrunkenSlug search failed.");
        return;
      }
      const rows = Array.isArray(data.items) ? data.items : [];
      if (catalogMode) {
        const merged = append ? f.items.concat(rows) : rows;
        const seen = new Set();
        f.items = merged.filter((row) => {
          const id = row.id || row.nzb_item_id || row.title;
          if (!id || seen.has(id)) return false;
          seen.add(id);
          return true;
        });
        f.manualSites = [];
        f.warnings = [];
        f.siteReport = [];
        f.catalogState = data.state && typeof data.state === "object" ? data.state : null;
        f.catalogSyncing = false;
      } else if (useDs) {
        // DrunkenSlug pages can overlap; dedupe by item id when appending so
        // "Muat lebih banyak" never repeats a release.
        const merged = append ? f.items.concat(rows) : rows;
        const seen = new Set();
        f.items = merged.filter((row) => {
          const id = row.id || row.nzb_item_id || row.title;
          if (!id || seen.has(id)) return false;
          seen.add(id);
          return true;
        });
        f.manualSites = [];
        f.warnings = [];
        f.siteReport = [];
        f.catalogState = null;
      } else {
        f.items = append ? f.items.concat(rows) : rows;
        f.manualSites = Array.isArray(data.manual_sites) ? data.manual_sites : [];
        f.warnings = Array.isArray(data.warnings) ? data.warnings : [];
        f.siteReport = Array.isArray(data.sites) ? data.sites : [];
        f.catalogState = null;
      }
      f.dsMode = useDs;
      f.dsQuery = useDs ? String(data.query || "") : "";
      f.hint = String(data.hint || "");
      f.hasMore = Boolean(data.has_more);
      f.configured = data.configured !== false;
      f.message = String(data.message || data.sync_note || data.note || "");
      f.loadedKey = key;
      f.loaded = true;
    } catch (err) {
      if (key !== keyNow()) return;
      if (append) f.page = page - 1;
      else f.items = [];
      f.dsMode = useDs;
      f.error = err.message;
    } finally {
      f.loading = false;
      if (f.pending) {
        f.pending = false;
        loadFinderSearch(true);
        return;
      }
      render();
    }
  }

  // Explicit refresh for the cached site catalogue. The grid itself is
  // database-only; this button is the one place that spends fresh API calls.
  async function refreshFinderCatalog() {
    const f = state.discover.finder;
    const siteId = f.siteId || (f.siteIds || [])[0] || "";
    if (!siteId || f.catalogSyncing || f.loading) return;
    f.catalogSyncing = true;
    render();
    try {
      const params = new URLSearchParams({
        site: siteId,
        page: "1",
        per_page: "40",
        order: f.order === "popular" ? "grabs" : "newest",
        sync: "1",
        refresh: "1",
      });
      const data = await api(`/api/discovery/drunkenslug/catalog?${params.toString()}`);
      if (data.ok === false) {
        toast(String(data.error || "Could not refresh the DrunkenSlug catalog."), "error");
      } else {
        const label = data.site_label || siteId;
        const count = Number((data.state || {}).item_count) || 0;
        toast(`Catalog ${label} updated (${numberLabel(count)} release${count === 1 ? "" : "s"}).`, "ok");
      }
      f.loadedKey = "";
      f.catalogSyncing = false;
      await loadFinderSearch(true);
    } catch (err) {
      toast(err.message, "error");
    } finally {
      f.catalogSyncing = false;
      render();
    }
  }

  // Browse DrunkenSlug is its own Discovery tab. It pages 50 at a time and keeps
  // its own state so switching Discovery tabs and coming back restores the
  // results; the Adults Media Finder no longer duplicates this control.
  const FINDER_BROWSE_PER_PAGE = 50;
  const FINDER_BROWSE_ORDERS = [
    ["newest", "Newest"],
    ["size", "Largest"],
    ["grabs", "Most grabbed"],
  ];

  function resetFinderBrowseResults() {
    const b = state.discover.drunkenslug;
    b.page = 1;
    b.loadedKey = "";
    b.items = [];
    b.hasMore = false;
    b.total = 0;
    b.coveredPages = 0;
    b.fromCache = false;
    b.stale = false;
    b.expired = false;
    b.error = "";
    b.errorPage = 0;
    b.hint = "";
    b.message = "";
    b.scopeHasMore = true;
    b.lastFetched = "";
    b.lastScanAt = "";
    b.nextPage = 0;
    b.pageFetchedAt = "";
    b.newIds = new Set();
  }

  function setFinderBrowseOrder(value) {
    const b = state.discover.drunkenslug;
    if (!FINDER_BROWSE_ORDERS.some((entry) => entry[0] === value) || b.order === value) return;
    b.order = value;
    resetFinderBrowseResults();
    syncDiscoverDsHash();
    loadFinderBrowse(true, 1);
  }

  async function loadFinderBrowse(force, page, refresh, action) {
    const b = state.discover.drunkenslug;
    const target = Math.max(1, Math.min(Number(page) || 1, DS_BROWSE_MAX_PAGE));
    const act = action || "";
    if (b.loading) {
      b.pending = {
        force: force !== false,
        page: target,
        refresh: Boolean(refresh),
        action: act,
      };
      return;
    }
    // One request reads one saved page. `refresh` is Fetch new releases and
    // `action === "older"` is Fetch older: the server asks DrunkenSlug for page
    // 1 or the next unsaved page, while Previous, Next, Refresh and searches
    // only read the saved table. Paging never spends an API call, so Next stops
    // at the last saved page.
    const query = b.q.trim();
    const older = act === "older";
    const jumping = act.endsWith("-jump");
    // Keep the first visible release as a page anchor: the live DrunkenSlug
    // feed inserts rows above the saved table, so the same page number can
    // point at a different release after a fetch.
    const prevPage = Math.max(1, Number(b.page) || 1);
    const anchorGuid = act === "update" && prevPage > 1 && b.items.length
      ? String(b.items[0].nzb_item_id || "")
      : "";
    const key = `${query}|${b.order}|${target}`;
    const isCurrent = () => key === `${b.q.trim()}|${b.order}|${target}`;
    if (!force && !refresh && !older && b.loadedKey === key && b.items.length) {
      render();
      return;
    }
    b.loading = true;
    b.loadingPage = target;
    b.loadingAction = act;
    b.error = "";
    b.errorPage = 0;
    if (!jumping) b.message = "";
    render();
    try {
      const params = new URLSearchParams({
        page: String(target),
        per_page: String(FINDER_BROWSE_PER_PAGE),
        order: b.order,
      });
      if (query) params.set("q", query);
      if (refresh) params.set("refresh", "1");
      if (older) params.set("older", "1");
      if (anchorGuid) params.set("anchor", anchorGuid);
      const data = await api(`/api/discovery/drunkenslug/browse?${params.toString()}`);
      if (!isCurrent()) return;
      if (data.ok === false) {
        b.error = String(data.error || data.message || "Could not browse DrunkenSlug.");
        b.errorPage = target;
        return;
      }
      const rows = Array.isArray(data.items) ? data.items : [];
      b.total = Number(data.total) || b.total;
      b.coveredPages = Number(data.covered_pages) || b.coveredPages;
      if (data.scope_has_more != null) b.scopeHasMore = data.scope_has_more === true;
      b.lastFetched = String(data.last_fetched || b.lastFetched || "");
      b.lastScanAt = String(data.last_scan_at || "");
      b.pageFetchedAt = String(data.page_fetched_at || "");
      b.nextPage = Number(data.next_page) || 0;
      b.fromCache = data.from_cache === true;
      b.stale = data.stale === true;
      b.expired = data.expired === true;
      b.configured = data.configured !== false;
      b.hint = String(data.hint || "");
      if (!jumping) b.message = String(data.message || "");
      const added = Number(data.added) || 0;
      const fetchedPage = Number(data.fetched_page) || 0;
      const anchorPage = Number(data.anchor_page) || 0;
      if (!(b.newIds instanceof Set)) b.newIds = new Set();
      dsBrowseAddedIds(data.added_ids).forEach((id) => b.newIds.add(id));
      if (!rows.length && target > 1) {
        // A link past the saved rows falls back to the last page; paging never
        // fetches, so the grid is not reloaded in a loop.
        b.hasMore = false;
        b.message = "No more releases are available.";
        if (!b.items.length) {
          const lastPage = Math.max(
            1,
            Math.min(
              DS_BROWSE_MAX_PAGE,
              Math.ceil((Number(b.total) || 0) / FINDER_BROWSE_PER_PAGE) || 1
            )
          );
          b.page = lastPage;
          b.loadedKey = "";
          if (!b.pending) {
            b.pending = { force: true, page: lastPage, refresh: false, action: "page" };
          }
          return;
        }
        b.loadedKey = key;
        syncDiscoverDsHash();
        return;
      }
      b.items = rows;
      b.page = target;
      b.hasMore = Boolean(data.has_more);
      if (!b.total) {
        b.total = (target - 1) * FINDER_BROWSE_PER_PAGE + rows.length;
      }
      b.loadedKey = key;
      if (act === "update" || act === "older") {
        const noun = added === 1 ? "release" : "releases";
        if (act === "update") {
          if (b.stale) {
            b.message = "Could not fetch new releases; showing the saved copy.";
          } else if (added > 0) {
            b.message = `Fetched ${numberLabel(added)} new ${noun} from DrunkenSlug.`;
          } else if (!b.scopeHasMore) {
            b.message = "No newer releases on DrunkenSlug; all saved pages are up to date.";
          } else {
            b.message = "No newer releases on DrunkenSlug.";
          }
        } else if (b.stale) {
          b.message = "Could not fetch older releases; showing the saved copy.";
        } else if (added > 0) {
          b.message = `Fetched ${numberLabel(added)} more ${noun} from DrunkenSlug page ${numberLabel(fetchedPage)}.`;
        } else if (b.coveredPages >= DS_BROWSE_MAX_PAGE) {
          b.message = `All ${numberLabel(DS_BROWSE_MAX_PAGE)} DrunkenSlug pages are already saved.`;
        } else if (!b.nextPage) {
          b.message = "No more older releases on DrunkenSlug.";
        } else {
          b.message = `DrunkenSlug page ${numberLabel(fetchedPage || b.nextPage - 1)} only had releases already saved.`;
        }
        // Fetch new releases grows page 1 but the release that was at the top
        // of the grid is still saved; follow its new page so the view stays
        // on the same rows while DrunkenSlug keeps publishing. Fetch older
        // appends at the end of the saved table; show that tail page instead
        // of treating the API scan page as a saved page.
        const jump = dsBrowseJump({
          action: act,
          prevPage,
          target,
          anchorPage,
          added,
          stale: b.stale,
          total: b.total,
          perPage: FINDER_BROWSE_PER_PAGE,
          maxPage: DS_BROWSE_MAX_PAGE,
        });
        if (jump) {
          b.pending = {
            force: true,
            page: jump.page,
            refresh: false,
            action: jump.action,
          };
          return;
        }
      }
      syncDiscoverDsHash();
    } catch (err) {
      if (!isCurrent()) return;
      b.error = err.message;
      b.errorPage = target;
    } finally {
      b.loading = false;
      b.loadingPage = 0;
      b.loadingAction = "";
      const pending = b.pending;
      b.pending = null;
      if (pending) {
        loadFinderBrowse(pending.force, pending.page, pending.refresh, pending.action);
        return;
      }
      render();
    }
  }

  function scrollFinderBrowseTop() {
    const node = document.querySelector(".v6-finder-browse");
    if (!node || typeof node.scrollIntoView !== "function") return;
    const reduceMotion = window.matchMedia
      ? window.matchMedia("(prefers-reduced-motion: reduce)").matches
      : false;
    node.scrollIntoView({ block: "start", behavior: reduceMotion ? "auto" : "smooth" });
  }

  function goFinderBrowsePage(page) {
    const b = state.discover.drunkenslug;
    const target = Math.max(1, Math.min(Number(page) || 1, DS_BROWSE_MAX_PAGE));
    if (target === b.page || b.loading) return;
    loadFinderBrowse(false, target, false, "page").then(scrollFinderBrowseTop);
  }

  function goFinderBrowseFirstPage() {
    const b = state.discover.drunkenslug;
    if (b.loading) return;
    loadFinderBrowse(true, 1, false, "refresh").then(scrollFinderBrowseTop);
  }

  function finderBrowseNode() {
    const b = state.discover.drunkenslug;
    const wrap = el("section", { class: "v6-finder-browse" });
    const search = discoverySearchCapsule({
      value: b.draft != null ? b.draft : b.q,
      label: "Search DrunkenSlug releases",
      placeholder: "Keyword (optional): studio, performer, or title...",
      submitText: b.loading ? "Searching..." : "Search",
      disabled: b.loading,
      onSearch: (q) => {
        b.q = q;
        b.draft = q;
        resetFinderBrowseResults();
        syncDiscoverDsHash();
        loadFinderBrowse(true, 1);
      },
      onClear: () => {
        const hadQuery = Boolean(b.q.trim());
        b.q = "";
        b.draft = "";
        resetFinderBrowseResults();
        syncDiscoverDsHash();
        if (hadQuery) loadFinderBrowse(true, 1);
        else render();
      },
    });
    search.input.addEventListener("input", () => { b.draft = search.input.value; });
    const orderSelect = selectInput(
      FINDER_BROWSE_ORDERS, b.order, setFinderBrowseOrder,
      "Sort DrunkenSlug browse results",
    );
    orderSelect.className = "v6-sort__select";
    const orderBar = el("label", { class: "v6-sort" },
      el("span", { class: "v6-sort__label", text: "Sort" }),
      orderSelect,
      el("span", { class: "v6-sort__caret", "aria-hidden": "true", text: "\u25BE" })
    );
    const offset = (Math.max(1, b.page) - 1) * FINDER_BROWSE_PER_PAGE;
    const savedTotal = Math.max(Number(b.total) || 0, offset + b.items.length);
    const totalPages = Math.min(
      DS_BROWSE_MAX_PAGE,
      Math.max(1, Math.ceil(savedTotal / FINDER_BROWSE_PER_PAGE))
    );
    // Next pages through the saved table and stops at its last page; only
    // Fetch new releases and Fetch older ask DrunkenSlug for more releases.
    // The API scan page is separate from the saved page: Fetch older advances
    // one API page each time, so new releases only add duplicates, not gaps.
    const canNext = b.page < totalPages;
    const updating = b.loadingAction === "update";
    const fetchingOlder = b.loadingAction === "older";
    const olderEnabled = Number(b.nextPage) > 0;
    wrap.append(
      el("div", { class: "v6-discover-toolbar" },
        toolbarLead(orderBar),
        el("span", { class: "v6-toolbar__divider", "aria-hidden": "true" }),
        search.form,
        el("span", { style: "flex:1 1 auto" }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button",
          text: b.loadingAction === "refresh" ? "Loading..." : "Refresh",
          disabled: b.loading,
          title: "Reload the saved releases and go back to page 1 without calling DrunkenSlug.",
          onclick: () => goFinderBrowseFirstPage(),
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button",
          text: fetchingOlder
            ? `Fetching page ${numberLabel(b.nextPage || 1)}...`
            : "Fetch older",
          disabled: b.loading || !olderEnabled,
          title: olderEnabled
            ? `Fetch older page ${numberLabel(b.nextPage)} from the DrunkenSlug API and save it.`
            : "No older DrunkenSlug pages are available for this search.",
          onclick: () => loadFinderBrowse(true, 1, false, "older"),
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button",
          text: updating ? "Fetching page 1..." : "Fetch new releases",
          disabled: b.loading,
          title: "Fetch new releases from the DrunkenSlug API and save them.",
          onclick: () => loadFinderBrowse(true, 1, true, "update"),
        }),
        adultGateExitButton()
      )
    );
    const metaParts = [];
    if (b.items.length) {
      const first = offset + 1;
      const last = offset + b.items.length;
      metaParts.push(
        `Showing ${numberLabel(first)}\u2013${numberLabel(last)} of ${numberLabel(savedTotal)} releases`
      );
    } else if (savedTotal) {
      metaParts.push(`${numberLabel(savedTotal)} releases saved`);
    }
    metaParts.push(
      totalPages > 1
        ? `Page ${numberLabel(b.page)} of ${numberLabel(totalPages)}`
        : `Page ${numberLabel(b.page)}`
    );
    if (!b.loading && b.nextPage > 0 && b.page >= totalPages) {
      metaParts.push("more available via Fetch older");
    }
    metaParts.push((FINDER_BROWSE_ORDERS.find(([id]) => id === b.order) || [b.order, b.order])[1]);
    if (b.loading) {
      metaParts.push(`Loading page ${numberLabel(b.loadingPage || b.page)}...`);
    } else if (b.stale) {
      metaParts.push("update failed, showing saved copy");
    } else if (b.lastFetched && b.expired) {
      metaParts.push("stale saved copy");
    } else if (b.lastFetched) {
      metaParts.push("fresh");
    }
    if (b.lastFetched) metaParts.push(`Updated ${discoveryDateLabel(b.lastFetched)}`);
    if (b.lastScanAt) metaParts.push(`Older pages fetched ${discoveryDateLabel(b.lastScanAt)}`);
    if (b.pageFetchedAt && b.page > 1) {
      metaParts.push(`Page fetched ${discoveryDateLabel(b.pageFetchedAt)}`);
    }
    if (b.scopeHasMore && Number(b.coveredPages) >= DS_BROWSE_MAX_PAGE) {
      metaParts.push("archive window full, narrow the search");
    }
    wrap.append(
      el("div", { class: "tmh-discover-metabar" },
        el("p", { class: "v6-discover-meta", text: metaParts.join(" \u00B7 ") }),
        el("div", { class: "v6-inline" },
          foldableInfo("API key & caps", [dsStatusNode()]),
          foldableInfo("Info", [
            "New Release DSG saves DrunkenSlug XXX 6000 releases in SQLite (up to 40 pages). Previous/Next pages locally; Fetch older and Fetch new releases query the DrunkenSlug API.",
          ])
        )
      )
    );
    if (b.message) wrap.append(el("p", { class: "v6-panel__note", text: b.message }));
    if (b.configured === false) {
      wrap.append(el("div", { class: "v6-inline" },
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Open Settings",
          onclick: () => showView("settings"),
        })
      ));
    }
    if (b.error && !b.items.length) {
      const retryPage = b.errorPage || b.page;
      wrap.append(emptyState("Could not browse DrunkenSlug", b.error, [
        el("button", {
          class: "v6-btn", type: "button", text: "Try again",
          onclick: () => loadFinderBrowse(true, retryPage),
        }),
      ]));
      return wrap;
    }
    if (b.error) {
      wrap.append(el("p", {
        class: "v6-panel__note",
        text: `Could not load page ${numberLabel(b.errorPage || b.page)}: ${b.error}`,
      }));
    }
    if (b.loading) {
      wrap.append(skeletonReleaseList(6));
      return wrap;
    }
    if (!b.items.length) {
      wrap.append(emptyState(
        "No DrunkenSlug releases yet",
        b.hint || "Try another keyword or a different sort."
      ));
      return wrap;
    }
    const grid = el("div", { class: "v6-grid v6-grid--discovery" });
    const freshIds = b.newIds instanceof Set ? b.newIds : new Set();
    b.items.forEach((item) => grid.append(
      finderNzbCard(item, {
        markNew: freshIds.has(String(item.nzb_item_id || "")),
      })
    ));
    wrap.append(grid);
    if (totalPages > 1 || b.page > 1 || b.scopeHasMore) {
      wrap.append(el("div", { class: "v6-pagination" },
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Previous",
          disabled: b.loading || b.page <= 1,
          onclick: () => goFinderBrowsePage(b.page - 1),
        }),
        el("span", {
          class: "v6-pagination__info",
          text: `Page ${numberLabel(b.page)} of ${numberLabel(totalPages)} \u00B7 ${numberLabel(b.items.length)} on this page`,
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Next",
          disabled: b.loading || !canNext,
          onclick: () => goFinderBrowsePage(b.page + 1),
        })
      ));
    }
    return wrap;
  }

  // Fase 6: the DrunkenSlug Discovery tab is a standalone browse surface: its
  // own key/caps status box, search, order, paging, and results grid.
  const DS_ACCOUNT_URL = "https://drunkenslug.com";

  async function loadDsStatus(force) {
    const ds = state.discover.drunkenslug;
    if (ds.statusLoading) return;
    if (!force && ds.statusLoaded) return;
    ds.statusLoading = true;
    ds.statusError = "";
    render();
    try {
      const data = await api("/api/discovery/drunkenslug/status");
      ds.status = data && typeof data === "object" ? data : {};
      ds.statusLoaded = true;
    } catch (err) {
      ds.statusError = err.message;
    } finally {
      ds.statusLoading = false;
      render();
    }
  }

  function dsStatusNode() {
    const ds = state.discover.drunkenslug;
    const status = ds.status || {};
    const configured = status.configured === true;
    const keyText = configured
      ? `Stored \u00B7 ${numberLabel(Number(status.key_length) || 0)} characters`
      : "Not saved yet";
    const facts = [];
    if (status.server) facts.push(`Server ${status.server}`);
    if (status.version) facts.push(`version ${status.version}`);
    if (status.xxx_categories === true) facts.push("category XXX 6000 available");
    else if (status.xxx_categories === false) facts.push("category XXX 6000 not detected");
    const limit = Number(status.limit) > 0 ? Number(status.limit) : Number(status.max_results) || 0;
    if (limit) facts.push(`limit ${numberLabel(limit)} results per request`);
    const actions = [
      el("a", {
        class: "v6-key-link", href: DS_ACCOUNT_URL, target: "_blank",
        rel: "noopener noreferrer", text: "Buy/manage account \u2197",
      }),
    ];
    const capsError = ds.statusError || status.caps_error;
    // The key box is reference material, not an everyday control: it folds to
    // one muted line so the toolbar and the release grid stay above the fold.
    // A missing key or a failed caps read opens it so the fix is visible.
    const openDefault = !configured || Boolean(capsError);
    const open = ds.statusOpen == null ? openDefault : Boolean(ds.statusOpen);
    const summaryParts = [
      "DrunkenSlug API status",
      configured ? keyText : (capsError ? "Status unavailable" : keyText),
    ];
    if (status.server) summaryParts.push(status.server);
    return el("details", {
      class: "v6-warning-fold v6-ds-fold",
      open,
      ontoggle: (event) => {
        if (event && event.target) ds.statusOpen = Boolean(event.target.open);
      },
    },
      el("summary", { text: summaryParts.join(" \u00B7 ") }),
      el("div", { class: "v6-warning-fold__body" },
        el("section", { class: "v6-ds-status" },
          el("div", { class: "v6-key-field__top" },
            el("h3", { class: "v6-panel__title", text: "DrunkenSlug API key status" }),
            el("span", { class: "v6-tag" + (configured ? " v6-tag--ok" : ""), text: keyText }),
            el("span", { style: "flex:1 1 auto" }),
            ...actions
          ),
          ds.statusLoading && !ds.status
            ? el("p", { class: "v6-panel__note", text: "Reading DrunkenSlug caps..." })
            : null,
          facts.length
            ? el("p", { class: "v6-panel__note", text: facts.join(" \u00B7 ") })
            : null,
          capsError
            ? el("div", { class: "v6-inline" },
              el("span", { class: "v6-panel__note", text: `Could not read DrunkenSlug caps: ${capsError}` }),
              el("button", {
                class: "v6-btn v6-btn--sm", type: "button", text: "Try again",
                disabled: ds.statusLoading,
                onclick: () => loadDsStatus(true),
              })
            )
            : null,
          el("p", {
            class: "v6-panel__note v6-ds-status__note",
            text: "Read via the DrunkenSlug category 6000 (XXX) API; no requests are made to site domains.",
          })
        )
      )
    );
  }

  function renderDrunkenSlug(host) {
    const ds = state.discover.drunkenslug;
    if (!ds.approved) ds.approved = adultGateApproved();
    if (!ds.approved) {
      host.append(adultGateNode("DrunkenSlug"));
      return;
    }
    // A load paints the next frame itself, so this pass returns instead of
    // appending twice when render() is re-entered from the loader.
    if (!ds.statusLoaded && !ds.statusLoading && !ds.statusError) {
      loadDsStatus(false);
      return;
    }
    if (!ds.loadedKey && !ds.items.length && !ds.loading && !ds.error) {
      loadFinderBrowse(true, ds.page || 1);
      return;
    }
    host.append(finderBrowseNode());
  }

  function finderRegistryCard(site, active) {
    const cover = /^https:\/\//i.test(String(site.cover_url || "")) ? site.cover_url : "";
    const isFavicon = /google\.com\/s2\/favicons|\/favicon\//i.test(cover);
    const initialSpan = el("span", { class: "v6-registry-card__initial", text: initials(site.label || "?") });
    const media = el("span", {
      class: "v6-registry-card__media is-logo" + (isFavicon ? " is-favicon" : ""),
    }, initialSpan);
    if (cover) {
      const img = el("img", {
        ...coverAttrs(cover), alt: "", loading: "lazy", decoding: "async",
        referrerpolicy: "no-referrer",
      });
      img.addEventListener("load", () => {
        if (!img.naturalWidth || img.naturalWidth <= 2) {
          img.remove();
          initialSpan.hidden = false;
          media.classList.remove("is-logo", "is-favicon");
          return;
        }
        initialSpan.hidden = true;
      });
      img.addEventListener("error", () => {
        img.remove();
        initialSpan.hidden = false;
        media.classList.remove("is-logo", "is-favicon");
      });
      media.append(img);
    }
    const labelNorm = String(site.label || "").trim().toLowerCase();
    const metaParts = [];
    if (site.network && String(site.network).trim().toLowerCase() !== labelNorm) {
      metaParts.push(site.network);
    }
    if (site.content_label) metaParts.push(site.content_label);
    const footerPill = site.catalog_count
      ? el("span", {
        class: "v6-tag v6-tag--ok tmh-tabular",
        text: `${numberLabel(site.catalog_count)} release${Number(site.catalog_count) === 1 ? "" : "s"}`,
      })
      : site.nzb_ready
        ? el("span", { class: "v6-tag v6-tag--ok", text: "DrunkenSlug search" })
        : site.search_ready
          ? el("span", { class: "v6-tag v6-tag--ok", text: "Public search" })
          : el("span", { class: "v6-tag", text: "Open manually" });
    return el("button", {
      class: "v6-registry-card" + (active ? " is-active" : ""),
      type: "button",
      "aria-pressed": active ? "true" : "false",
      dataset: site.source_capability ? { capability: site.source_capability } : null,
      title: [site.label, (site.domains || [])[0], site.source_label, site.source_note || site.note].filter(Boolean).join(" · "),
      onclick: () => selectFinderSite(site),
    },
      media,
      el("span", { class: "v6-registry-card__label", text: site.label }),
      metaParts.length
        ? el("span", { class: "v6-registry-card__meta", text: metaParts.join(" · ") })
        : null,
      el("span", { class: "v6-tagrow" }, footerPill)
    );
  }

  function finderLibraryBadge(item, showMissing) {
    const inLibrary = Boolean(item && item.in_library);
    const wasInLibrary = !inLibrary && Boolean(item && item.was_in_library);
    if (!inLibrary && !wasInLibrary && showMissing === false) return null;
    const matched = inLibrary ? (item.library_match || {}) : {};
    const wasMatched = wasInLibrary ? (item.was_library_match || {}) : {};
    const date = roxxyHistoryDate(wasMatched.deleted_at);
    return libraryStatusNode({
      ...item,
      library_state: inLibrary ? "in_library" : wasInLibrary ? "was_in_library" : "not_in_library",
      library_match: matched,
      was_library_match: wasMatched,
    }, {
      baseClass: "v6-tag",
      date,
      reason: wasMatched.delete_reason,
      title: inLibrary ? (matched.title || matched.file_name || "") : "",
    });
  }

  function finderCard(item) {
    const title = item.title || "Untitled";
    return videoCard(item, {
      title,
      fallbackText: title,
      initials,
      variant: "poster",
      cover: coverAttrs(coverUrlFrom(item)),
      badges: discoveryCardBadges(item),
      badgesClass: "v6-card__badges v6-card__badges--adult",
      cardClass: "v6-card v6-card--adult v6-card--hover-cover",
      ariaLabel: `Open metadata for ${title}`,
      titleAttr: `Open metadata for ${title}`,
      onOpen: () => openFinderDetail(item),
      bodyNodes: [
        // Performers, date, id, site, and the provider verdict live in the
        // detail sheet; the card keeps the duration fact only.
        discoveryFactLine([durationLabel(item.duration_sec)]),
      ],
    });
  }

  function finderManualContext() {
    return {
      state, render, el, numberLabel, finderContentLabel, api, toast,
      jsonBody, confirmDialog, formatBytes, sourceFactsNode, sourceLinkNode,
      parseReleaseMeta, progressBar,
    };
  }

  function finderNzbFacts(item) {
    const parts = [];
    if (item.size_bytes) parts.push(formatBytes(item.size_bytes));
    if (item.date) parts.push(discoveryDateLabel(item.date));
    if (item.category) parts.push(item.category);
    parts.push(item.indexer_label || "DrunkenSlug");
    return parts.filter(Boolean);
  }

  function finderNzbCard(item, options) {
    const opts = options || {};
    const title = item.title || "Untitled";
    const coverPlan = dsCoverPlan(item);
    const coverItem = coverPlan.url ? Object.assign({}, item, { cover_url: coverPlan.url }) : item;
    const badges = [
      el("span", { class: "v6-badge", text: "DS" }),
      ...discoveryCardBadges(item),
    ];
    if (opts.markNew) {
      badges.unshift(el("span", { class: "v6-badge v6-badge--new", text: "New" }));
    }
    const coverNote = dsCardCoverNote(item);
    const bodyNodes = [
      discoveryFactLine([
        item.size_bytes ? formatBytes(item.size_bytes) : "",
        item.date ? discoveryDateLabel(item.date) : "",
        item.indexer_label || "DrunkenSlug",
      ]),
    ];
    if (coverNote) {
      bodyNodes.push(el("p", { class: "v6-panel__note v6-ds-card-note", text: coverNote }));
    }
    return videoCard(item, {
      title,
      fallbackText: title,
      initials,
      variant: "poster",
      cover: coverAttrs(coverUrlFrom(coverItem)),
      badges,
      badgesClass: "v6-card__badges v6-card__badges--adult",
      cardClass: "v6-card v6-card--adult v6-card--hover-cover",
      ariaLabel: `Open DrunkenSlug release ${title}`,
      titleAttr: `Open DrunkenSlug release ${title}`,
      onOpen: () => openDsFinderDetail(item),
      bodyNodes,
    });
  }

  function openDsFinderDetail(item) {
    const title = item.title || "DrunkenSlug release";
    const guid = String(item.nzb_item_id || "").trim();
    const box = el("div", { class: "v6-detail tmh-discover-detail tmh-discover-detail--ds" });
    const av = { sending: "", sent: new Set(), repaint: null, retryingCover: false };
    const status = { loading: true, error: "", data: null };
    let alive = true;
    let timer = null;
    let polls = 0;
    // A poll repaints the sheet; remember the open source tab so a 15 s status
    // refresh never throws the reader back to the first tab.
    let activeSourceTab = "nzb";

    const stopPolling = () => {
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
    };
    // A sent NZB only becomes playable once TorBox finishes; the panel re-reads
    // its own status every 5 s (max 60 tries) and stops as soon as a URL
    // exists or the sheet is closed. No player button is ever invented.
    const schedule = () => {
      stopPolling();
      if (!alive || !status.data || status.data.play_url) return;
      const pending = Boolean(status.data.download) || av.sent.size > 0;
      if (!pending || polls >= 60) return;
      polls += 1;
      timer = setTimeout(() => {
        timer = null;
        if (alive) load();
      }, 5000);
    };
    const load = async () => {
      if (!guid) {
        status.loading = false;
        status.error = "This release has no usable DrunkenSlug ID.";
        paint();
        return;
      }
      try {
        const data = await api(`/api/adult/drunkenslug/sources?guid=${encodeURIComponent(guid)}`);
        if (!alive) return;
        status.data = data;
        status.error = "";
      } catch (err) {
        if (!alive) return;
        status.error = err.message;
      } finally {
        if (!alive) return;
        status.loading = false;
        paint();
        schedule();
      }
    };
    const sendNzb = async () => {
      await finderSendSource(item, "", av, item, paint);
      if (!alive || !av.sent.size) return;
      activeSourceTab = "torbox";
      polls = 0;
      status.loading = true;
      paint();
      load();
    };
    const paint = () => {
      if (!alive) return;
      const modalHost = box.closest(".v6-modal");
      const restoreFocus = Boolean(document.activeElement && box.contains(document.activeElement));
      const data = status.data;
      const cache = (data && data.cache) || {};
      const download = (data && data.download) || null;
      const playUrl = String((data && data.play_url) || "");
      // The grid card carries the fallback plan; the sources payload carries
      // the same plan plus the sibling list and, when this release's own sample
      // is a known 404, the effective sibling poster.
      const coverItem = Object.assign({}, item, (data && data.item) || {});
      const cover = dsCoverPlan(coverItem);
      const coverNote = el("p", { class: "v6-panel__note v6-ds-cover-note" });
      const setCoverNote = (text) => {
        coverNote.textContent = text;
        coverNote.hidden = !text;
      };
      setCoverNote(cover.note);
      let usedFallback = cover.usedFallback;
      let poster = null;
      poster = detailPoster({
        url: cover.url,
        title,
        initials,
        style: "aspect-ratio:2/3",
        onError: () => {
          const next = dsCoverErrorFallback(cover, usedFallback);
          usedFallback = next.usedFallback;
          if (next.url) setDetailCover(poster, next.url);
          setCoverNote(next.note);
        },
      });
      const siblings = Array.isArray(coverItem.upload_siblings) ? coverItem.upload_siblings : [];
      const uploadCount = dsUploadCount(siblings, coverItem.upload_sibling_count);
      const uploadsNode = siblings.length
        ? el("details", { class: "v6-ds-uploads" },
          el("summary", { text: `${numberLabel(uploadCount)} uploads` }),
          el("div", { class: "v6-ds-uploads__list" },
            ...siblings.map((sibling) => {
              const seed = dsSiblingDetailItem(sibling);
              const coverLabel = dsSiblingCoverLabel(sibling.cover_status);
              const facts = [
                sibling.size_bytes ? formatBytes(sibling.size_bytes) : "",
                sibling.published ? discoveryDateLabel(sibling.published) : "",
                sibling.grabs != null ? `${numberLabel(sibling.grabs)} grab` : "",
              ].filter(Boolean).join(" \u00B7 ");
              const body = [
                el("strong", { class: "v6-ds-uploads__title", text: sibling.title || "Untitled" }),
                el("span", { class: "v6-ds-uploads__meta" },
                  coverLabel
                    ? el("span", {
                      class: "v6-ds-uploads__cover",
                      dataset: { cover: String(sibling.cover_status || "unknown") },
                      text: coverLabel,
                    })
                    : null,
                  facts ? el("span", { class: "v6-panel__note", text: facts }) : null
                ),
              ];
              // Each sibling is its own release; the row opens that release's
              // sheet instead of merging both uploads into one card.
              return seed
                ? el("button", {
                  class: "v6-ds-uploads__row v6-ds-uploads__row--open",
                  type: "button",
                  "aria-label": `Open ${sibling.title || "this upload"}`,
                  onclick: () => openDsFinderDetail(seed),
                }, ...body)
                : el("div", { class: "v6-ds-uploads__row" }, ...body);
            })
          )
        )
        : null;
      const retryCover = async () => {
        if (!guid || av.retryingCover) return;
        av.retryingCover = true;
        paint();
        try {
          const result = await api("/api/adult/drunkenslug/cover/retry", jsonBody({ guid }));
          if (!alive) return;
          if (result && result.item && status.data) {
            status.data = Object.assign({}, status.data, { item: result.item });
            paint();
          } else {
            await load();
          }
          toast(
            result && result.cached
              ? "Cover loaded."
              : "DrunkenSlug still has no thumbnail for this release."
          );
        } catch (err) {
          if (alive) toast(err.message || "Cover retry failed.");
        } finally {
          av.retryingCover = false;
          if (alive) paint();
        }
      };
      const coverRetry = cover.missing
        ? el("div", { class: "v6-inline" },
          el("button", {
            class: "v6-btn v6-btn--sm",
            type: "button",
            text: av.retryingCover ? "Trying..." : "Try cover again",
            disabled: Boolean(av.retryingCover),
            onclick: retryCover,
          })
        )
        : null;
      const releasePageBtn = /^https:\/\//i.test(String(item.release_url || ""))
        ? el("a", {
          class: "v6-btn v6-btn--sm",
          href: item.release_url,
          target: "_blank",
          rel: "noopener noreferrer",
          text: "Open DrunkenSlug release page",
        })
        : null;
      const info = detailInfo([
        detailTagRow([
          el("span", { class: "v6-tag tmh-tag--cat", text: "DrunkenSlug" }),
          item.date ? el("span", { class: "v6-tag", text: discoveryDateLabel(item.date) }) : null,
          item.size_bytes ? el("span", { class: "v6-tag", text: formatBytes(item.size_bytes) }) : null,
          item.category ? el("span", { class: "v6-tag", text: item.category }) : null,
          item.grabs != null
            ? el("span", { class: "v6-tag", text: `${numberLabel(item.grabs)} grab` })
            : null,
          finderLibraryBadge(coverItem),
        ]),
        coverNote,
        coverRetry,
        uploadsNode,
        el("div", { class: "v6-inline tmh-discover-detail__actions" },
          releasePageBtn,
          foldableInfo("Release details", [
            "Metadata comes from the DrunkenSlug release name. The cover uses the public DrunkenSlug thumbnail; no synopsis or page is fetched from tube domains.",
          ], { align: "start" })
        ),
      ]);

      const sent = av.sent.size > 0;
      const send = el("button", {
        class: "v6-btn v6-btn--primary",
        type: "button",
        text: sent ? "Sent to TorBox" : av.sending ? "Sending..." : "Send NZB to TorBox",
        disabled: sent || Boolean(av.sending),
        onclick: sendNzb,
      });
      const facts = [
        item.published ? `Published ${discoveryDateLabel(item.published)}` : "",
        item.size_bytes ? formatBytes(item.size_bytes) : "",
        "Usenet",
      ].filter(Boolean).join(" · ");
      const parsedDs = parseReleaseMeta(item.title || "DrunkenSlug release", { cached: Boolean(cache.cached), kind: "usenet" });
      const dsRow = el("div", {
        class: "tmh-release-card" + (cache.cached ? " is-cached" : "") + (parsedDs.suspicious ? " is-suspicious" : ""),
      },
        el("div", { class: "tmh-release-card__main" },
          el("div", { class: "tmh-release-card__badges" },
            ...parsedDs.badges.map((b) => el("span", { class: `tmh-rel-pill tmh-rel-pill--${b.tone}`, text: b.text }))
          ),
          el("div", { class: "tmh-release-card__title", text: parsedDs.displayTitle, title: item.title || "DrunkenSlug release" }),
          facts ? el("div", { class: "tmh-release-card__facts" }, el("span", { class: "tmh-rel-fact", text: facts })) : null
        ),
        el("div", { class: "tmh-release-card__actions" }, send)
      );
      const dsGroup = el("section", { class: "v6-availability__group" },
        el("div", { class: "v6-availability__group-head" },
          el("h4", { class: "v6-availability__group-title", text: "1 · DrunkenSlug NZB" }),
          el("span", { class: "v6-panel__note", text: "NZB file from your DrunkenSlug account, sent as Usenet to TorBox." })
        ),
        dsRow
      );

      let cacheNote = "Checking TorBox cache...";
      if (data && data.configured === false) {
        cacheNote = "The TorBox API key is not set in Settings, so cache status cannot be checked yet.";
      } else if (data && cache.checked) {
        cacheNote = cache.cached
          ? "The same NZB is already in the TorBox Usenet cache; sending usually completes almost instantly."
          : "This NZB is not in the TorBox cache yet. TorBox will download it from Usenet after the NZB is sent.";
      } else if (data && cache.reason) {
        cacheNote = `TorBox cache status could not be verified (${cache.reason}).`;
      } else if (status.error && !data) {
        cacheNote = status.error;
      }
      const downloadParts = download
        ? [
          download.download_state || download.library_stage || "processing",
          Number.isFinite(Number(download.progress)) && Number(download.progress) >= 0
            ? `${Math.round(normalizeProgress(Number(download.progress)))}%`
            : "",
          download.finished ? "done" : "",
        ].filter(Boolean)
        : [];
      const check = el("button", {
        class: "v6-btn v6-btn--sm",
        type: "button",
        text: status.loading ? "Checking..." : "Check status",
        disabled: status.loading,
        onclick: () => {
          polls = 0;
          status.loading = true;
          paint();
          load();
        },
      });
      const cachedSend = cache.cached && !sent
        ? el("button", {
          class: "v6-btn v6-btn--sm v6-btn--primary",
          type: "button",
          text: "Send cached",
          disabled: Boolean(av.sending),
          onclick: sendNzb,
        })
        : null;
      const progressPct = download && Number.isFinite(Number(download.progress)) && Number(download.progress) >= 0
        ? Math.max(0, Math.min(100, Math.round(normalizeProgress(Number(download.progress)))))
        : null;
      const trackingActive = !playUrl && (Boolean(download) || sent);
      const cachedGroup = el("section", { class: "v6-availability__group" },
        el("div", { class: "v6-availability__group-head" },
          el("h4", { class: "v6-availability__group-title", text: "2 · Cached TorBox" }),
          el("span", { class: "v6-panel__note", text: cache.cached ? "Available in the TorBox Usenet cache." : "Not in the TorBox cache yet." })
        ),
        el("div", { class: "v6-availability__row" },
          el("div", { class: "v6-availability__copy" },
            el("strong", {
              class: "v6-availability__title",
              text: download
                ? (download.title || title)
                : (sent ? "Sent to TorBox · checking progress..." : (cache.cached ? "Ready to send from cache" : "Waiting for TorBox")),
            }),
            el("span", { class: "v6-panel__note", text: cacheNote }),
            downloadParts.length
              ? el("span", { class: "v6-panel__note", text: `TorBox: ${downloadParts.join(" · ")}` })
              : null,
            trackingActive && progressPct != null ? progressBar(progressPct) : null
          ),
          el("div", { class: "v6-inline" }, cachedSend, check)
        ),
        playUrl
          ? roxxyPlayerBar({ url: playUrl }, { name: title }, [])
          : el("p", {
            class: "v6-panel__note",
            text: trackingActive
              ? "Auto-checking TorBox progress every 5s. Web / VLC / MPV buttons appear automatically once ready."
              : "Web / VLC / MPV buttons activate once the release is sent to TorBox and finishes processing.",
          })
      );

      const autoAddNote = (data && data.auto_add && data.auto_add.note)
        ? String(data.auto_add.note)
        : "Releases sent to TorBox from DrunkenSlug are tracked automatically and imported into the English Adult Library shelf once the download completes.";
      box.replaceChildren(
        detailHead(poster, info),
        detailSection("Send to TorBox Cloud", [
          sourceTabs([
            { id: "nzb", label: "DrunkenSlug NZB", node: dsGroup },
            { id: "torbox", label: "Cached TorBox", node: cachedGroup },
          ], {
            ariaLabel: "DrunkenSlug download sources",
            active: activeSourceTab,
            onSelect: (id) => { activeSourceTab = id; },
          }),
          el("p", { class: "v6-panel__note v6-ds-status", text: autoAddNote }),
        ], {
          actions: foldableInfo("Release info", [
            "Finder sources are DrunkenSlug NZB and cached TorBox only. Uncached torrents are not shown here, and no requests are made to tube site domains.",
          ]),
        })
      );
      if (restoreFocus && !box.contains(document.activeElement)) {
        // Rebuilding the sheet removed the control that had focus. Keep the
        // keyboard inside the dialog instead of dropping it to <body>, where
        // Escape and the Tab trap no longer reach the sheet.
        if (modalHost && typeof modalHost.focus === "function") modalHost.focus();
      }
    };
    av.repaint = paint;
    paint();
    load();
    openModal(title, box, () => {
      alive = false;
      stopPolling();
    });
  }

  function finderAvailabilityPanel(av) {
    // The Adults Media Finder is a two-source surface (DrunkenSlug NZB and
    // cached TorBox); the manual Finder keeps its wider indexer panel.
    return renderFinderAvailabilityPanel(
      { ...finderManualContext(), finderOnly: true },
      av
    );
  }

  function finderSendSource(row, mode, av, release, repaint) {
    return sendFinderSource(finderManualContext(), row, mode, av, release, repaint);
  }

  function runManualAvailability(force) {
    return runFinderManualAvailability(finderManualContext(), force);
  }

  function finderManualNode() {
    return renderFinderManual(finderManualContext());
  }

  function finderRelatedPanel(merged, ctx) {
    const rows = Array.isArray(ctx.related) ? ctx.related : [];
    const repaint = () => { if (typeof ctx.paint === "function") ctx.paint(); };
    return el("section", { class: "v6-tool" },
      el("h3", { class: "v6-tool__title", text: "Related videos" }),
      el("p", {
        class: "v6-panel__note",
        text: ctx.relatedNote
          || "Other videos from the same site in this search session.",
      }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button",
        text: ctx.relatedLoading
          ? "Loading related videos..."
          : (ctx.relatedLoaded ? "Reload related videos" : "Find related videos"),
        disabled: ctx.relatedLoading,
        onclick: async () => {
          if (ctx.relatedLoading) return;
          ctx.relatedLoading = true;
          ctx.relatedError = "";
          repaint();
          try {
            const data = await ctx.loadRelated(8);
            if (!ctx.alive) return;
            ctx.related = Array.isArray(data.items) ? data.items : [];
            ctx.relatedLoaded = true;
            ctx.relatedError = String(data.message || data.note || "");
          } catch (err) {
            if (!ctx.alive) return;
            ctx.relatedError = err.message;
          } finally {
            if (ctx.alive) {
              ctx.relatedLoading = false;
              repaint();
            }
          }
        },
      }),
      ctx.relatedError ? el("p", { class: "v6-panel__note", text: ctx.relatedError }) : null,
      relatedGrid(rows, (row) => {
        if (ctx.modal) ctx.modal.close();
        openFinderDetail(row);
      })
    );
  }

  function paintFinderDetail(host, item, detail, error, availability, sources, ctx) {
    const merged = Object.assign({}, item, detail || {});
    const title = merged.title || "Untitled";
    const poster = detailPoster({
      // The card cover (thumb first) wins over the release page image.
      url: coverUrlFrom(merged),
      title,
      initials,
    });

    const tags = [...new Set(
      (Array.isArray(merged.tags) ? merged.tags : []).map((tag) => String(tag).trim()).filter(Boolean)
    )];
    const performers = Array.isArray(merged.performers) ? merged.performers.filter(Boolean) : [];
    const duration = durationLabel(merged.duration_sec);

    const info = detailInfo([
      el("h2", { class: "v6-detail__title", style: "margin:0", text: title }),
      detailTagRow([
        finderLibraryBadge(merged),
        merged.site ? el("span", { class: "v6-tag", text: merged.site }) : null,
        merged.network && merged.network !== merged.site
          ? el("span", { class: "v6-tag", text: merged.network })
          : null,
        merged.date ? el("span", { class: "v6-tag", text: merged.date }) : null,
        duration ? el("span", { class: "v6-tag", text: duration }) : null,
        Number(merged.rating) > 0
          ? el("span", { class: "v6-tag", text: `★ ${Number(merged.rating).toFixed(1)}` })
          : null,
        merged.external_id ? el("span", { class: "v6-tag", text: merged.external_id }) : null,
      ]),
      performers.length
        ? el("p", { class: "v6-panel__note", text: `Performers: ${performers.slice(0, 8).join(", ")}` })
        : null,
      merged.description
        ? el("p", { class: "v6-hero__plot", text: merged.description })
        : (detail
          ? el("p", { class: "v6-panel__note", text: ctx.sinopsisNote || "No synopsis available on the release page." })
          : null),
      tags.length
        ? detailTagRow(tags.slice(0, 10))
        : null,
      coverSearchFor(merged, { adult: true }),
    ]);

    const pageUrl = String(merged.url || "").trim();
    if (/^https:\/\//i.test(pageUrl)) {
      info.append(el("a", {
        class: "v6-btn v6-btn--sm",
        href: pageUrl,
        target: "_blank",
        rel: "noopener noreferrer",
        text: "Open release page",
      }));
    }

    const notes = el("div", { style: "display:grid;gap:8px" },
      el("p", {
        class: "v6-panel__note",
        text: ctx.metadataNote
          || "Metadata comes from the official release page. Posters and page links stay with their source; videos are not played from here.",
      }),
      error ? el("p", { class: "v6-panel__note", text: `Details incomplete: ${error}` }) : null,
      !detail && !error
        ? el("p", { class: "v6-panel__note", text: "Loading metadata details..." })
        : null
    );
    host.replaceChildren(
      detailHead(poster, info),
      notes,
      finderRelatedPanel(merged, ctx),
      finderAvailabilityPanel(availability)
    );
  }

  function openFinderDetail(item) {
    // A DrunkenSlug card has no site release page at all; its two sources are
    // the NZB itself and TorBox's cache, so it opens its own sheet.
    if (item && item.source_kind === "drunkenslug") {
      openDsFinderDetail(item);
      return;
    }
    if (!item || item.source_kind !== "registry_site" || !item.page_url) {
      toast("This release has no site page to open.");
      return;
    }
    openSiteFinderDetail(item);
  }

  function openSiteFinderDetail(item) {
    const qs = `site=${encodeURIComponent(item.provider)}&url=${encodeURIComponent(item.page_url)}`;
    const box = el("div", { class: "v6-detail" });
    const ctx = {
      alive: true, detail: null, detailError: "",
      related: [], relatedLoaded: false, relatedLoading: false, relatedError: "",
      modal: null, paint: null,
      metadataNote: "Metadata (cover, synopsis, duration) is read from the official site release page. TorBox WebDL only downloads from that page; no login or paywall is bypassed.",
      sinopsisNote: "The release page does not include a public synopsis.",
      relatedNote: "More videos from the same site in this search session.",
      loadRelated: async (limit) => {
        const data = await api(`/api/adult/finder/related?site=${encodeURIComponent(item.provider)}&url=${encodeURIComponent(item.page_url)}&limit=${limit}`);
        if (!data.items || !data.items.length) {
          throw new Error(data.note || "No other videos in this search session yet. Run another search to fill it.");
        }
        return data;
      },
    };
    const av = {
      loading: false, sending: "", error: "", data: null,
      sent: new Set(), onCheck: null, onSend: null,
      label: `TorBox availability · ${item.title || "release"}`,
    };
    const paint = () => {
      if (!ctx.alive) return;
      // Fase 5: the Finder shows the DrunkenSlug NZB rows and cached TorBox
      // only; the local yt-dlp/aria2c panel is not part of this surface.
      paintFinderDetail(box, item, ctx.detail, ctx.detailError, av, null, ctx);
    };
    ctx.paint = paint;
    av.onCheck = async (force = false) => {
      if (av.loading || av.sending) return;
      av.loading = true;
      av.error = "";
      paint();
      try {
        const data = await api(`/api/adult/finder/availability?${qs}&force=${force ? "1" : "0"}`);
        if (!ctx.alive) return;
        av.data = data;
      } catch (err) {
        if (!ctx.alive) return;
        av.error = err.message;
      } finally {
        if (ctx.alive) {
          av.loading = false;
          paint();
        }
      }
    };
    av.onSend = (row, mode) => finderSendSource(row, mode, av, ctx.detail || item, paint);
    paint();
    ctx.modal = openModal(item.title || "Release metadata", box, () => { ctx.alive = false; });
    // Auto-load the two Finder sources (DrunkenSlug NZB + cached TorBox) on
    // open, matching every other Discovery detail sheet.
    av.onCheck(false);
    (async () => {
      try {
        const data = await api(`/api/adult/finder/release?${qs}`);
        if (!ctx.alive) return;
        ctx.detail = {
          title: data.title || (data.item && data.item.title) || item.title || "",
          description: data.description || "",
          // The card cover wins; a release page can omit og:image or point at
          // a hotlink-protected variant, which would blank the sheet.
          poster_url: coverUrlFrom(item) || data.poster_url || "",
          duration_sec: data.duration_sec || 0,
        };
        ctx.detailError = "";
      } catch (err) {
        if (!ctx.alive) return;
        ctx.detailError = err.message;
      }
      paint();
    })();
  }

  function renderFinder(host) {
    const f = state.discover.finder;
    if (!f.approved) f.approved = adultGateApproved();
    if (!f.approved) {
      host.append(adultGateNode("Adults Media Finder"));
      return;
    }
    if (!f.sitesLoaded) {
      if (f.sitesError) {
        host.append(emptyState("Could not load the registry", f.sitesError, [
          el("button", {
            class: "v6-btn", type: "button", text: "Try again",
            onclick: () => loadFinderRegistry(true),
          }),
        ]));
        return;
      }
      if (f.sitesLoading) {
        host.append(
          el("div", { class: "tmh-discover-loading", role: "status", "aria-live": "polite" },
            el("span", { class: "v6-spinner", "aria-hidden": "true" }),
            el("span", { text: "Loading the site registry..." })
          ),
          skeletonReleaseList(6)
        );
        return;
      }
      loadFinderRegistry(false);
      return;
    }

    const catalogBusy = Boolean(state.task && state.task.running);
    const overview = f.catalogOverview || null;
    const catalogCreated = overview && overview.created_at
      ? discoveryDateLabel(String(overview.created_at).slice(0, 10))
      : "";
    const catalogSynced = overview && overview.last_sync_at
      ? discoveryDateLabel(String(overview.last_sync_at).slice(0, 10))
      : "";

    const visibleSites = finderVisibleSites();
    f.siteIds = (f.siteIds || []).filter((siteId) => visibleSites.some((site) => site.id === siteId));
    f.siteId = f.siteIds.length === 1 ? f.siteIds[0] : "";

    // One glass toolbar, the same hierarchy as Film & Serial and Smart Indo
    // Finder: type, site, order, and search above the fold, with the catalogue
    // actions and the 18+ exit at the end. Nothing else pushes the grid down.
    const contentBar = el("div", {
      class: "v6-segmented", role: "group", "aria-label": "Content type",
    });
    [["all", "All"], ["english_adult", finderContentLabel("english_adult")], ["jav", finderContentLabel("jav")]]
      .forEach(([key, label]) => {
        contentBar.append(el("button", {
          class: "v6-segmented__btn" + (f.content === key ? " is-active" : ""),
          type: "button", text: label,
          "aria-pressed": f.content === key ? "true" : "false",
          onclick: () => setFinderContent(key),
        }));
      });

    const siteOptions = [
      ["", `All sites (${numberLabel(visibleSites.length)})`],
      ...visibleSites.map((site) => [
        site.id,
        site.catalog_count ? `${site.label} (${numberLabel(site.catalog_count)})` : site.label,
      ]),
    ];
    const siteSelect = selectInput(
      siteOptions,
      f.siteId || "",
      (val) => {
        const nextId = String(val || "");
        f.siteIds = nextId ? [nextId] : [];
        f.siteId = nextId;
        f.items = [];
        f.loadedKey = "";
        f.loaded = false;
        f.error = "";
        f.dsMode = false;
        f.dsQuery = "";
        f.hint = "";
        f.catalogMode = false;
        f.catalogState = null;
        if (f.q.trim() || f.siteIds.length === 1) loadFinderSearch(true);
        else render();
      },
      "Select website",
    );
    siteSelect.className = "v6-sort__select";
    const sitePicker = el("label", { class: "v6-sort v6-finder-site-picker" },
      el("span", { class: "v6-sort__label", text: "Site" }),
      siteSelect,
      el("span", { class: "v6-sort__caret", "aria-hidden": "true", text: "\u25BE" })
    );

    const search = discoverySearchCapsule({
      value: f.q,
      label: "Search adult metadata",
      placeholder: "Search title, scene code, or performer...",
      submitText: f.loading ? "Searching..." : "Search",
      disabled: f.loading,
      onSearch: (q) => { f.q = q; runFinderSearch(); },
      onClear: () => { f.q = ""; f.loadedKey = ""; render(); },
    });
    search.input.addEventListener("input", () => { f.q = search.input.value; });

    const orderSelect = selectInput(
      FINDER_ORDERS, f.order, setFinderOrder,
      "Sort Adults Media Finder results",
    );
    orderSelect.className = "v6-sort__select";
    const orderBar = el("label", { class: "v6-sort" },
      el("span", { class: "v6-sort__label", text: "Sort" }),
      orderSelect,
      el("span", { class: "v6-sort__caret", "aria-hidden": "true", text: "\u25BE" })
    );

    host.append(el("div", { class: "v6-discover-toolbar" },
      toolbarLead(
        contentBar,
        el("span", { class: "v6-toolbar__divider", "aria-hidden": "true" }),
        sitePicker
      ),
      el("span", { class: "v6-toolbar__divider", "aria-hidden": "true" }),
      orderBar,
      el("span", { class: "v6-toolbar__divider", "aria-hidden": "true" }),
      search.form,
      (f.q.trim() || f.siteIds.length)
        ? el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Reset",
          title: "Clear the search and site selection.",
          onclick: resetFinder,
        })
        : null,
      el("span", { style: "flex:1 1 auto" }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button",
        text: catalogBusy ? "Updating catalog..." : "Update catalog for 67 sites",
        disabled: catalogBusy,
        title: "Fetch the latest releases from DrunkenSlug for every registry site (one API call per site keyword). Older releases stay saved.",
        onclick: () => runTask("dsCatalog"),
      }),
      adultGateExitButton()
    ));

    const metaParts = [];
    if (overview) {
      metaParts.push(
        `Catalog: ${numberLabel(overview.total_items || 0)} releases across `
        + `${numberLabel(overview.sites_with_items || 0)}/${numberLabel(overview.sites_total || f.sites.length)} sites`
      );
      if (catalogCreated) metaParts.push(`table created ${catalogCreated}`);
      if (catalogSynced) metaParts.push(`last updated ${catalogSynced}`);
    } else {
      metaParts.push(`${numberLabel(f.sites.length)} registry sites`);
    }
    host.append(el("div", { class: "tmh-discover-metabar" },
      el("p", { class: "v6-discover-meta", text: metaParts.join(" \u00B7 ") }),
      foldableInfo("Info", [
        "Adults Media Finder searches go through DrunkenSlug NZB (category XXX 6000); site domains are not contacted.",
        "Pick one site to browse its catalog or enter a keyword.",
      ])
    ));

    const activeSite = f.siteId ? f.sites.find((site) => site.id === f.siteId) : null;
    const searching = Boolean(activeSite || f.siteIds.length || f.q.trim());
    if (!searching) {
      if (!visibleSites.length) {
        host.append(emptyState("No sites in this filter", "Pick another content type."));
        return;
      }
      host.append(
        el("div", { class: "v6-section-head" },
          el("h3", { class: "v6-section-title", text: "Site registry" }),
          el("span", { class: "v6-panel__note", text: `${numberLabel(visibleSites.length)} site${visibleSites.length === 1 ? "" : "s"} shown` })
        )
      );
      const registry = el("div", { class: "v6-registry" });
      visibleSites.forEach((site) => registry.append(finderRegistryCard(site, false)));
      host.append(registry);
      return;
    }
    if (!f.q.trim() && f.siteIds.length !== 1) {
      host.append(emptyState(
        "Enter a keyword",
        f.siteIds.length > 1
          ? "Searching several sites at once needs a keyword. Pick one site to browse its videos without a keyword."
          : "Pick one site to browse its videos, or enter a title, scene code, or performer."
      ));
      return;
    }

    host.append(
      el("div", { class: "v6-section-head" },
        el("h3", {
          class: "v6-section-title",
          text: activeSite
            ? (f.catalogMode
              ? `${activeSite.label} · DrunkenSlug catalog`
              : f.dsMode ? `${activeSite.label} · DrunkenSlug` : activeSite.label)
            : f.dsMode
              ? ((f.siteIds || []).length > 1
                ? `DrunkenSlug · ${f.siteIds.length} site${f.siteIds.length === 1 ? "" : "s"}`
                : "DrunkenSlug · free search")
              : "Site search results",
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Back to registry",
          onclick: resetFinder,
        }),
        f.catalogMode
          ? el("button", {
            class: "v6-btn v6-btn--sm", type: "button",
            text: f.catalogSyncing ? "Updating catalog..." : "Refresh catalog",
            disabled: f.catalogSyncing || f.loading,
            onclick: refreshFinderCatalog,
          })
          : null
      )
    );
    if (activeSite) {
      const siteCover = /^https:\/\//i.test(String(activeSite.cover_url || ""))
        ? String(activeSite.cover_url)
        : "";
      const siteIsFavicon = /google\.com\/s2\/favicons|\/favicon\//i.test(siteCover);
      const siteInitial = el("span", {
        class: "v6-registry-card__initial",
        text: initials(activeSite.label || "?"),
      });
      const siteCoverNode = el("div", {
        class: "v6-finder-cover" + (siteIsFavicon ? " is-favicon" : ""),
        "aria-hidden": "true",
      }, siteInitial);
      if (siteCover) {
        const img = el("img", {
          ...coverAttrs(siteCover), alt: "", loading: "lazy", decoding: "async",
          referrerpolicy: "no-referrer",
        });
        img.addEventListener("load", () => { siteInitial.hidden = true; });
        img.addEventListener("error", () => {
          img.remove();
          siteInitial.hidden = false;
        });
        siteCoverNode.append(img);
      }
      const heroMeta = [activeSite.network, activeSite.content_label, (activeSite.domains || [])[0]]
        .filter(Boolean).join(" · ");
      const heroNotes = [];
      let heroSummary = heroMeta;
      if (f.catalogMode) {
        const state = f.catalogState || {};
        const count = Number(state.item_count) || f.items.length;
        const created = String(state.created_at || "").slice(0, 10);
        const synced = String(state.last_sync_at || "").slice(0, 10);
        heroSummary = [
          heroMeta,
          `${numberLabel(count)} saved release${Number(count) === 1 ? "" : "s"}`,
          synced ? `updated ${discoveryDateLabel(synced)}` : "",
        ].filter(Boolean).join(" · ");
        heroNotes.push(
          `Saved catalog: ${numberLabel(count)} release${Number(count) === 1 ? "" : "s"}`
            + `${created ? ` · created ${discoveryDateLabel(created)}` : ""}`
            + `${synced ? ` · updated ${discoveryDateLabel(synced)}` : ""}`
            + ". Release covers come from DrunkenSlug public thumbnails; site pages are not contacted. New releases are appended without removing older ones."
        );
      } else if (f.dsMode) {
        heroNotes.push(
          `Releases are searched via DrunkenSlug NZB (category XXX 6000)${f.dsQuery ? `, keyword "${f.dsQuery}"` : ""}. No requests are made to site domains.`
        );
      }
      host.append(el("div", { class: "tmh-finder-site-hero" },
        siteCoverNode,
        el("div", { class: "tmh-finder-site-hero__body" },
          el("div", { class: "tmh-finder-site-hero__title", text: activeSite.label }),
          heroSummary ? el("p", { class: "v6-panel__note", text: heroSummary }) : null,
          f.message ? el("p", { class: "v6-panel__note", text: f.message }) : null,
          heroNotes.length ? foldableInfo("Catalog info", heroNotes) : null
        )
      ));
      if (!f.catalogMode && !f.dsMode) {
        if (activeSite.source_label) {
          host.append(el("p", {
            class: "v6-panel__note v6-finder-advice"
              + (activeSite.source_capability === "direct_full" ? " is-direct" : ""),
            text: `Possible source: ${activeSite.source_label}. ${activeSite.source_note || ""}`.trim(),
          }));
        }
        if (activeSite.note) {
          host.append(el("p", { class: "v6-panel__note", text: activeSite.note }));
        }
      }
    } else if (f.dsMode) {
      const labels = (f.siteIds || [])
        .map((id) => ((f.sites || []).find((site) => site.id === id) || {}).label || id)
        .filter(Boolean);
      host.append(el("p", {
        class: "v6-panel__note",
        text: `Releases are searched via DrunkenSlug NZB (category XXX 6000)${labels.length > 1 ? ` for ${labels.join(", ")}` : ""}${f.dsQuery ? `, keyword "${f.dsQuery}"` : ""}. No requests are made to site domains.`,
      }));
    }
    if (f.message) {
      host.append(el("p", { class: "v6-panel__note", text: f.message }));
    }
    if (f.dsMode && f.configured === false) {
      host.append(el("div", { class: "v6-inline" },
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Open Settings",
          onclick: () => showView("settings"),
        })
      ));
    }
    if (Array.isArray(f.warnings) && f.warnings.length) {
      f.warnings.slice(0, 3).forEach((warning) => {
        if (warning && warning.message) {
          host.append(el("p", { class: "v6-panel__note", text: warning.message }));
        }
      });
    }
    if (Array.isArray(f.siteReport) && f.siteReport.length) {
      const ok = f.siteReport.filter((site) => site.status === "ok").length;
      host.append(el("p", {
        class: "v6-panel__note",
        text: `Site search: ${ok}/${f.siteReport.length} sites returned results.`,
      }));
    }
    if (Array.isArray(f.manualSites) && f.manualSites.length) {
      const links = el("div", { class: "v6-chips" });
      f.manualSites.forEach((site) => {
        const url = /^https:\/\//i.test(String(site.site_url || "")) ? site.site_url : "";
        if (!url) return;
        links.append(el("a", {
          class: "v6-btn v6-btn--sm",
          href: url,
          target: "_blank",
          rel: "noopener noreferrer",
          text: `Open ${site.label || "site"}`,
        }));
      });
      host.append(
        el("p", {
          class: "v6-panel__note",
          text: "This site does not expose publicly readable search results. Open the official site to search manually; automated search will not show fake results.",
        }),
        links
      );
    }
    if (f.error) {
      host.append(emptyState("Could not load search", f.error, [
        el("button", {
          class: "v6-btn", type: "button", text: "Try again",
          onclick: () => loadFinderSearch(true),
        }),
      ]));
      return;
    }
    if (f.loading && !f.items.length) {
      host.append(f.dsMode
        ? skeletonReleaseList(6)
        : el("p", {
            class: "v6-panel__empty",
            text: "Searching the official site...",
          }));
      return;
    }
    if (!f.items.length) {
      if (f.dsMode) {
        host.append(emptyState(
          "No DrunkenSlug releases yet",
          f.hint || (f.configured === false
            ? "Fill in the DrunkenSlug API key in Settings to search releases for this site."
            : "Try another keyword or pick a different site.")
        ));
        return;
      }
      host.append(emptyState(
        f.manualSites.length ? "Manual search" : "No results yet",
        f.manualSites.length
          ? "This site does not provide public search results; open the official site via the link above."
          : "Try another keyword, change sites, or pick a different content type."
      ));
      return;
    }

    const grid = el("div", { class: "v6-grid v6-grid--discovery" });
    f.items.forEach((item) => grid.append(f.dsMode ? finderNzbCard(item) : finderCard(item)));
    host.append(grid);
    if (f.hasMore) {
      host.append(el("div", { class: "v6-pagination" },
        el("button", {
          class: "v6-btn", type: "button",
          text: f.loading ? "Loading..." : "Load more",
          disabled: f.loading,
          onclick: () => loadFinderSearch(false, true),
        })
      ));
    }
  }

  function renderFinderManualTab(host) {
    const f = state.discover.finder;
    if (!f.approved) f.approved = adultGateApproved();
    if (!f.approved) {
      host.append(adultGateNode("Manual finder"));
      return;
    }
    f.manual.open = true;
    host.append(
      el("div", { class: "v6-section-head" },
        el("h2", { class: "v6-section-title", text: "Manual finder" }),
        el("span", { style: "flex:1 1 auto" }),
        adultGateExitButton()
      ),
      finderManualNode()
    );
  }

  function ensureIndoFinder(force) {
    const d = state.discover;
    if (!d.adult.approved) d.adult.approved = adultGateApproved();
    if (!d.adult.approved) return;
    loadIndoFinder(force);
  }

  async function loadIndoFinder(force, append) {
    const d = state.discover;
    const f = d.indo;
    if (!d.adult.approved) return;
    if (f.loading) {
      f.pending = true;
      return;
    }
    const q = f.q.trim();
    const page = append ? f.page + 1 : 1;
    const key = `${f.sort}|${q}|${page}`;
    if (!force && !append && f.loadedKey === key && f.loaded) {
      render();
      return;
    }
    f.loading = true;
    f.error = "";
    f.page = page;
    render();
    try {
      const params = new URLSearchParams({ sort: f.sort, page: String(page) });
      if (q) params.set("q", q);
      if (f.sites) params.set("sites", f.sites);
      const data = await api(`/api/adult/indo-finder?${params.toString()}`);
      if (key !== `${f.sort}|${f.q.trim()}|${page}`) return;
      const rows = Array.isArray(data.items) ? data.items : [];
      f.items = append ? f.items.concat(rows) : rows;
      f.warnings = Array.isArray(data.warnings) ? data.warnings : [];
      f.queries = Array.isArray(data.queries) ? data.queries : [];
      f.intent = data.intent && typeof data.intent === "object" ? data.intent : null;
      f.expansion = data.expansion && typeof data.expansion === "object" ? data.expansion : null;
      f.duplicates = Number(data.duplicates_merged || 0);
      f.feeders = data.feeders || null;
      f.autoAdd = data.auto_add && typeof data.auto_add === "object" ? data.auto_add : null;
      f.siteOptions = data.feeders && Array.isArray(data.feeders.sites)
        ? data.feeders.sites
        : (Array.isArray(data.sites) && data.sites.length
          ? data.sites
          : f.siteOptions);
      f.smartMessage = String(data.smart_message || "");
      f.hasMore = Boolean(data.has_more);
      f.loadedKey = key;
      f.loaded = true;
    } catch (err) {
      if (key !== `${f.sort}|${f.q.trim()}|${page}`) return;
      if (!append) {
        f.items = [];
        f.warnings = [];
        f.intent = null;
        f.expansion = null;
        f.duplicates = 0;
      } else {
        f.page = page - 1;
      }
      f.error = err.message;
    } finally {
      f.loading = false;
      if (f.pending) {
        f.pending = false;
        loadIndoFinder(true);
        return;
      }
      render();
    }
  }

  function runIndoSearch() {
    const f = state.discover.indo;
    if (f.q.trim() && f.q.trim().length < 2) {
      toast("Enter at least 2 characters.");
      return;
    }
    f.loadedKey = "";
    loadIndoFinder(true);
  }

  function indoFeederNode(feeders) {
    if (!feeders) return null;
    const sites = Array.isArray(feeders.sites) ? feeders.sites : [];
    if (!sites.length) return null;
    return el("details", { class: "v6-indo-feeders" },
      el("summary", { text: `Search sources: ${sites.length} Indonesian video sites` }),
      el("p", {
        class: "v6-panel__note",
        text: "Indonesian video sites only · English Adult has its own tab. No English Adult site is contacted from this page.",
      }),
      el("p", {
        class: "v6-panel__note",
        text: feeders.note || "Smart Indo Finder is isolated to registered Indo sites; English Adult has its own tab.",
      }),
      el("p", {
        class: "v6-panel__note",
        text: `Sites: ${sites.map((entry) => entry.label || entry.id).join(", ")}`,
      })
    );
  }

  function indoAutoAddNote(f) {
    const note = (f.autoAdd && f.autoAdd.note)
      || "Every local download from Smart Indo Finder is added to the Library under the Indo category.";
    return el("p", {
      class: "v6-panel__note",
      text: `Auto-add: ${note}`,
    });
  }

  // Search intelligence and warnings are useful but each line used to push the
  // poster grid further down. They now share one folded panel above the grid.
  function indoInfoFold(f) {
    const notes = [];
    if (Array.isArray(f.queries) && f.queries.length) {
      notes.push(`Keywords ${f.q.trim() ? "custom" : "automatic"}: ${f.queries.join(", ")}`);
    }
    if (f.duplicates > 0) {
      notes.push(`${numberLabel(f.duplicates)} cross-source duplicate${f.duplicates === 1 ? "" : "s"} merged into one card.`);
    }
    if (f.smartMessage) notes.push(f.smartMessage);
    if (Array.isArray(f.warnings)) {
      f.warnings.slice(0, 6).forEach((warning) => {
        notes.push(warning && warning.message ? warning.message : String(warning));
      });
    }
    const intent = indoIntentNode(f.intent, f.expansion);
    if (!notes.length && !intent) return null;
    return el("details", { class: "v6-warning-fold v6-indo-info" },
      el("summary", {
        text: `Search info${notes.length ? ` · ${numberLabel(notes.length)} note${notes.length === 1 ? "" : "s"}` : ""}`,
      }),
      el("div", { class: "v6-warning-fold__body" },
        ...notes.map((text) => el("p", { class: "v6-panel__note", text })),
        indoAutoAddNote(f),
        intent
      )
    );
  }

  function indoIntentNode(intent, expansion) {
    const parts = [];
    if (intent && intent.has_intent) {
      if (intent.year) parts.push(`Year ${intent.year}`);
      if (intent.quality && intent.quality.label) parts.push(`Quality ${intent.quality.label}`);
      if (intent.duration && intent.duration.label) parts.push(`Duration ${intent.duration.label}`);
      (Array.isArray(intent.genres) ? intent.genres : []).forEach((genre) => {
        if (genre && genre.label) parts.push(`Genre ${genre.label}`);
      });
      if (intent.actress && intent.actress.name) parts.push(`Performer ${intent.actress.name}`);
    }
    const summary = expansion && expansion.summary ? String(expansion.summary) : "";
    if (!parts.length && !summary) return null;
    const node = el("div", { class: "v6-indo-intent" });
    if (parts.length) {
      node.append(
        el("p", { class: "v6-panel__note", text: "Search intent detected" }),
        el("div", { class: "v6-chips v6-chips--static" },
          ...parts.map((text) => el("span", { class: "v6-chip v6-chip--static", text })))
      );
    }
    if (summary) {
      node.append(el("p", { class: "v6-panel__note", text: `Keyword expansion: ${summary}` }));
    }
    return node;
  }

  function indoPasteNode(f) {
    const p = f.paste || (f.paste = { url: "", loading: false, error: "", item: null, sending: false, result: "" });
    const input = el("input", {
      class: "v6-input", type: "url", value: p.url,
      placeholder: "https://… .ts · .m3u8 · .mp4 · hoster page",
      "aria-label": "Paste a direct video link (.ts, .m3u8, .mp4) or a hoster page",
    });
    input.addEventListener("input", () => { p.url = input.value; });
    const note = el("p", { class: "v6-panel__note" });
    const resultBox = el("div", { class: "v6-indo-paste__result" });

    const setNote = (text) => { note.textContent = text; };
    setNote("The server reads that page once (public HTTPS only) for the title, cover, and hoster support. WebDL is only offered when the host is registered with TorBox; otherwise use a local download.");

    const resolveBtn = el("button", {
      class: "v6-btn v6-btn--primary", type: "button", text: "Check link",
    });
    const sendBtn = el("button", {
      class: "v6-btn", type: "button", text: "Send to TorBox WebDL", disabled: true,
    });
    const localBtn = el("button", {
      class: "v6-btn", type: "button", text: "Download locally → MP4", disabled: true,
    });

    const renderItem = (item) => {
      resultBox.replaceChildren();
      if (!item) {
        sendBtn.disabled = true;
        localBtn.disabled = true;
        return;
      }
      const hosterLabel = item.hoster || item.site_label || "Link";
      const supported = Boolean(item.hoster_supported);
      const badges = el("div", { class: "v6-chips v6-chips--static" },
        el("span", { class: "v6-chip v6-chip--static", text: hosterLabel }),
        el("span", {
          class: "v6-chip v6-chip--static",
          text: supported ? "TorBox host supported" : "Hoster not verified",
        })
      );
      const noteText = String(item.note || "").trim();
      resultBox.append(videoCard(item, {
        title: item.title || hosterLabel,
        variant: "poster",
        fallbackText: item.title || hosterLabel,
        initials,
        cover: coverAttrs(coverUrlFrom(item)),
        cardClass: "v6-card v6-card--adult",
        ariaLabel: item.title || hosterLabel,
        bodyNodes: [
          badges,
          item.page_url ? el("a", {
            class: "v6-btn v6-btn--sm", href: item.page_url, target: "_blank",
            rel: "noopener noreferrer", text: "Open page",
          }) : null,
          noteText ? el("p", { class: "v6-panel__note", text: noteText }) : null,
        ],
      }));
      // WebDL is only offered for a host TorBox actually lists; other links
      // stay playable/downloadable locally.
      sendBtn.hidden = !supported;
      sendBtn.disabled = !supported || !item.page_url;
      const isMedia = item.link_kind === "media";
      localBtn.disabled = !isMedia || !item.page_url;
      localBtn.title = isMedia
        ? "Download this media file (aria2c/yt-dlp). HLS .m3u8 already lands as MP4; conversion only runs when the result is not MP4."
        : "Local download is only for direct .ts/.m3u8/.mp4 links.";
    };

    resolveBtn.addEventListener("click", async (event) => {
      const url = input.value.trim();
      if (!url) {
        p.error = "Paste a link first.";
        setNote(p.error);
        return;
      }
      p.url = url;
      p.error = "";
      setNote("Reading the page...");
      try {
        await runAsyncAction(event.currentTarget, async () => {
          const data = await api("/api/adult/link/resolve", jsonBody({ url }));
          p.item = data.item || null;
          const supported = Boolean(p.item && p.item.hoster_supported);
          setNote(data.item && data.item.note
            ? data.item.note
            : supported
              ? "Link read. This host is supported by TorBox WebDL; you can also download locally."
              : "Link read. This host is not supported by TorBox WebDL; use a local download, the player, or open the page.");
          renderItem(p.item);
        }, { busyText: "Checking..." });
      } catch (err) {
        p.item = null;
        p.error = err.message || "The link could not be read.";
        setNote(p.error);
        renderItem(null);
      }
    });

    sendBtn.addEventListener("click", async (event) => {
      if (!p.item || !p.item.page_url) return;
      try {
        await runAsyncAction(event.currentTarget, async () => {
          const request = downloadRequest("webdl_link", {
            url: p.item.page_url,
            title: p.item.title,
            category: p.item.category || "indo",
            sourceKey: "indo",
            metadata: p.item.metadata || undefined,
            subtitles: Array.isArray(p.item.subtitles) ? p.item.subtitles : undefined,
            posterUrl: p.item.poster_url,
          });
          const data = await api(request.endpoint, jsonBody(request.body));
          setNote(data.message || "Link sent to TorBox WebDL; monitoring is active.");
          toast(data.message || "Link sent to TorBox WebDL.");
        }, { busyText: "Sending..." });
      } catch (err) {
        setNote(`Could not send: ${err.message}`);
        toast(`WebDL failed: ${err.message}`);
      }
    });

    localBtn.addEventListener("click", async (event) => {
      if (!p.item || !p.item.page_url || p.item.link_kind !== "media") return;
      const mediaUrl = p.item.page_url;
      try {
        await runAsyncAction(event.currentTarget, async () => {
          const request = downloadRequest("local", {
            stream: { url: mediaUrl, name: p.item.title || "Indo site" },
            sourceKey: "indo",
            meta: {
              name: p.item.title || "Indo site",
              description: p.item.description || "",
              poster: p.item.poster_url || "",
              _metadataSource: "roxxy",
            },
            convertMp4: true,
          });
          const data = await api(request.endpoint, jsonBody(request.body));
          const jobTitle = (data.job && data.job.title) || p.item.title || "Indo site";
          const engine = (data.inspection && data.inspection.engine) || "automatic";
          setNote(`Local download started (${engine}). HLS is saved directly as MP4; conversion only when needed.`);
          toast(`Local download started: ${jobTitle}.`);
        }, { busyText: "Starting download..." });
      } catch (err) {
        setNote(`Could not start the download: ${err.message}`);
        toast(`Download failed: ${err.message}`);
      }
    });

    renderItem(p.item);

    return el("details", { class: "v6-indo-paste" },
      el("summary", { text: "Paste a link: Facebook · hoster · direct URL" }),
      el("div", { class: "v6-indo-paste__body" },
        el("label", { class: "v6-field" },
          el("span", { class: "v6-field__label", text: "Video or hoster link" }),
          input
        ),
        el("div", { class: "v6-inline" }, resolveBtn, sendBtn, localBtn),
        note,
        resultBox
      )
    );
  }

  function indoCatalogBar(f) {
    const sites = Array.isArray(f.siteOptions) ? f.siteOptions : [];
    if (!sites.length) return null;
    const c = f.catalog;

    const siteOptions = [["", "All sites"]];
    sites.forEach((site) => {
      const count = Array.isArray(site.categories) ? site.categories.length : 0;
      siteOptions.push([site.id, count ? `${site.label} · ${count} ${count === 1 ? "category" : "categories"}` : site.label]);
    });
    const siteSelect = selectInput(siteOptions, c.site, (value) => {
      c.site = value;
      c.cat = "";
      c.items = [];
      c.loaded = false;
      c.key = "";
      c.error = "";
      f.sites = value;          // keep the keyword search narrowed to this site
      f.loadedKey = "";
      const site = sites.find((row) => row.id === value);
      const first = site && Array.isArray(site.categories) && site.categories[0];
      if (first) {
        loadIndoCategory(first.id, true);
      } else {
        loadIndoFinder(true);
      }
    }, "Indo site catalog");
    const site = sites.find((row) => row.id === c.site);
    const cats = site && Array.isArray(site.categories) ? site.categories : [];
    const catSelect = selectInput(
      cats.length
        ? cats.map((cat) => [cat.id, cat.label])
        : [["", "No categories"]],
      c.cat, (value) => {
        if (!value) return;
        loadIndoCategory(value, true);
      }, "Indo site category"
    );
    catSelect.disabled = !cats.length;

    siteSelect.className = "v6-sort__select";
    catSelect.className = "v6-sort__select";
    const siteBar = el("label", { class: "v6-sort" },
      el("span", { class: "v6-sort__label", text: "Catalog site" }),
      siteSelect,
      el("span", { class: "v6-sort__caret", "aria-hidden": "true", text: "\u25BE" })
    );
    const catBar = el("label", { class: "v6-sort" },
      el("span", { class: "v6-sort__label", text: "Category" }),
      catSelect,
      el("span", { class: "v6-sort__caret", "aria-hidden": "true", text: "\u25BE" })
    );

    return el("div", {
      class: "v6-discover-toolbar v6-indo-catalog-bar",
    },
      toolbarLead(siteBar, catBar),
      el("span", { style: "flex:1 1 auto" }),
      el("span", {
        class: "v6-panel__note",
        text: `${numberLabel(sites.length)} Indo site${sites.length === 1 ? "" : "s"}`,
      })
    );
  }

  async function loadIndoCategory(categoryId, reset) {
    const f = state.discover.indo;
    const c = f.catalog;
    if (!c.site || !categoryId) return;
    const page = reset ? 1 : c.page + 1;
    const key = `${c.site}|${categoryId}|${page}`;
    if (c.loading) return;
    c.cat = categoryId;
    c.page = page;
    c.loading = true;
    c.error = "";
    if (reset) {
      c.items = [];
      c.loaded = false;
    }
    const site = (f.siteOptions || []).find((row) => row.id === c.site);
    const cat = site && Array.isArray(site.categories)
      ? site.categories.find((row) => row.id === categoryId)
      : null;
    c.label = cat ? `${site.label} · ${cat.label}` : (site ? site.label : "Catalog");
    render();
    try {
      const params = new URLSearchParams({
        site: c.site, category: categoryId, page: String(page),
      });
      const data = await api(`/api/adult/indo-site/category?${params.toString()}`);
      if (`${c.site}|${c.cat}|${page}` !== `${c.site}|${categoryId}|${page}`) return;
      const rows = Array.isArray(data.items) ? data.items : [];
      c.items = reset ? rows : c.items.concat(rows);
      c.hasMore = Boolean(data.has_more);
      c.key = key;
      c.loaded = true;
      if (Array.isArray(data.warnings) && data.warnings.length) {
        c.error = data.warnings[0].message || "";
      }
    } catch (err) {
      c.error = err.message || "Could not load the category.";
      if (!reset) c.page = page - 1;
    } finally {
      c.loading = false;
      render();
    }
  }

  function indoCatalogSection(f) {
    const c = f.catalog;
    if (!c.site || !c.cat) return null;
    const node = el("div", { class: "v6-indo-catalog" });
    node.append(el("div", { class: "v6-section-head" },
      el("h3", { class: "v6-section-title", text: `Catalog · ${c.label}` }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Close catalog",
        onclick: () => {
          c.cat = "";
          c.items = [];
          c.loaded = false;
          c.error = "";
          render();
        },
      })
    ));
    if (c.error) {
      node.append(el("p", { class: "v6-panel__note", text: c.error }));
    }
    if (c.loading && !c.items.length) {
      node.append(el("p", { class: "v6-panel__empty", text: "Loading site categories..." }));
      return node;
    }
    if (!c.items.length) {
      node.append(emptyState(
        "This category returned no cards",
        "The site may be shrinking the category page. Try another category or keyword."
      ));
      return node;
    }
    node.append(el("p", {
      class: "v6-panel__note",
      text: `${numberLabel(c.items.length)} card${c.items.length === 1 ? "" : "s"}${c.hasMore ? " · more pages available" : ""}.`,
    }));
    const grid = el("div", { class: "v6-grid v6-grid--discovery" });
    c.items.forEach((item) => grid.append(indoCard(item)));
    node.append(grid);
    if (c.hasMore) {
      node.append(el("div", { class: "v6-pagination" },
        el("button", {
          class: "v6-btn", type: "button",
          text: c.loading ? "Loading..." : "Load more",
          disabled: c.loading,
          onclick: () => loadIndoCategory(c.cat, false),
        })
      ));
    }
    return node;
  }

  function renderIndoFinder(host) {
    const d = state.discover;
    const f = d.indo;
    if (!d.adult.approved) d.adult.approved = adultGateApproved();
    if (!d.adult.approved) {
      host.append(adultGateNode("Smart Indo Finder"));
      return;
    }
    ensureSmartProfile();

    // Standard Discovery hierarchy: one glass toolbar (sort + search capsule +
    // the 18+ exit) and one muted meta strip, then the grid. Every secondary
    // surface — catalog browser, source list, paste-link tool, keyword intent,
    // warnings, and the auto-add note — folds into <details>, so posters sit
    // above the fold instead of a wall of note lines.
    const sortOptions = [
      ["relevance", "Relevance"], ["smart", "For you"], ["duration", "Duration"],
      ["size", "Size"], ["quality", "Quality"],
    ];
    const sortSelect = selectInput(sortOptions, f.sort, (value) => {
      if (f.sort === value) return;
      f.sort = value;
      f.loadedKey = "";
      loadIndoFinder(true);
    }, "Sort Indo results");
    sortSelect.className = "v6-sort__select";
    const sortBar = el("label", { class: "v6-sort" },
      el("span", { class: "v6-sort__label", text: "Sort" }),
      sortSelect,
      el("span", { class: "v6-sort__caret", "aria-hidden": "true", text: "\u25BE" })
    );

    const search = discoverySearchCapsule({
      value: f.q,
      placeholder: "Optional Indo keyword (e.g. indonesian, janda)",
      label: "Smart Indo Finder keyword",
      submitText: f.loading ? "Searching..." : "Search",
      disabled: f.loading,
      onSearch: (q) => { f.q = q; runIndoSearch(); },
      onClear: () => { f.q = ""; f.loadedKey = ""; loadIndoFinder(true); },
    });
    search.input.addEventListener("input", () => { f.q = search.input.value; });

    host.append(el("div", { class: "v6-discover-toolbar" },
      sortBar,
      el("span", { class: "v6-toolbar__divider", "aria-hidden": "true" }),
      search.form,
      el("span", { style: "flex:1 1 auto" }),
      adultGateExitButton()
    ));

    const siteCount = Array.isArray(f.siteOptions) ? f.siteOptions.length : 0;
    const sortLabel = (sortOptions.find(([id]) => id === f.sort) || ["", "Relevance"])[1];
    const metaParts = [];
    if (f.items.length) metaParts.push(`${numberLabel(f.items.length)} Indo result${f.items.length === 1 ? "" : "s"}`);
    metaParts.push(`Sort: ${sortLabel}`);
    if (f.q.trim()) metaParts.push(`Search "${f.q.trim()}"`);
    else if (f.queries.length) metaParts.push(`${numberLabel(f.queries.length)} automatic keyword${f.queries.length === 1 ? "" : "s"}`);
    if (siteCount) metaParts.push(`${numberLabel(siteCount)} Indo site${siteCount === 1 ? "" : "s"}`);
    if (f.hasMore) metaParts.push("more pages available");
    host.append(el("p", { class: "v6-discover-meta", text: metaParts.join(" \u00B7 ") }));

    const catalogBar = indoCatalogBar(f);
    if (catalogBar) host.append(catalogBar);
    const catalogSection = indoCatalogSection(f);
    if (catalogSection) host.append(catalogSection);
    host.append(indoPasteNode(f));
    appendAll(host, indoFeederNode(f.feeders), indoInfoFold(f));

    // When a catalog category is open, the keyword grid below would only
    // duplicate the listing that already sits under the dropdowns.
    if (f.catalog.site && f.catalog.cat) return;

    if (f.error && !f.items.length) {
      host.append(emptyState("Smart Indo Finder could not load", f.error, [
        el("button", {
          class: "v6-btn", type: "button", text: "Try again",
          onclick: () => loadIndoFinder(true),
        }),
      ]));
      return;
    }
    if (f.error) {
      host.append(el("p", { class: "v6-panel__note", text: `Could not load the next page: ${f.error}` }));
    }
    if (f.loading && !f.items.length) {
      host.append(el("p", { class: "v6-panel__empty", text: "Searching and filtering Indo results..." }));
      return;
    }
    if (!f.items.length) {
      host.append(emptyState(
        "No Indo results yet",
        "Try another keyword or sort order. Only results that pass the Indo classification are shown."
      ));
      return;
    }

    const grid = el("div", { class: "v6-grid v6-grid--discovery" });
    f.items.forEach((item) => grid.append(indoCard(item)));
    host.append(grid);
    if (f.hasMore) {
      host.append(el("div", { class: "v6-pagination" },
        el("button", {
          class: "v6-btn", type: "button",
          text: f.loading ? "Loading..." : "Load more",
          disabled: f.loading,
          onclick: () => loadIndoFinder(false, true),
        })
      ));
    }
  }

  function indoCard(item) {
    const title = item.title || "Untitled";
    // D-21: rating + Library verdict, plus the "Dead link" state when the HEAD
    // probe found a dead page. Source, quality, size, views, and the ranker's
    // reasons belong to the detail sheet.
    const mediaBadges = discoveryCardBadges(item);
    if (item.dead_link) {
      mediaBadges.push(el("span", {
        class: "v6-badge v6-badge--danger",
        text: "Dead link",
        title: "The HEAD check marked this release page unavailable (404/410).",
      }));
    }

    const open = () => {
      if (item.kind === "usenet") openAdultNzbItem(item);
      else if (item.kind === "torrent") openAdultTorrentItem(item);
      else openAdultProviderDetail(item);
    };
    return videoCard(item, {
      title,
      fallbackText: title,
      initials,
      variant: "poster",
      cover: coverAttrs(coverUrlFrom(item)),
      badges: mediaBadges,
      badgesClass: "v6-card__badges v6-card__badges--adult",
      cardClass: "v6-card v6-card--adult v6-card--hover-cover",
      ariaLabel: `Open ${title}`,
      titleAttr: `Open ${title}`,
      onOpen: open,
      bodyNodes: [
        discoveryFactLine([durationLabel(item.duration_sec)]),
      ],
    });
  }

  function openAdultManualLink(provider) {
    const input = el("input", {
      class: "v6-input", type: "url",
      placeholder: `https://… ${provider.label || provider.id} page`,
      "aria-label": "Adult page URL",
    });
    const note = el("p", {
      class: "v6-panel__note",
      text: "The page is not downloaded now. TorBox WebDL fetches the page link when you send it.",
    });
    const box = el("div", { class: "v6-settings" },
      el("label", { class: "v6-field" },
        el("span", { class: "v6-field__label", text: "Video page URL" }),
        input
      ),
      note
    );
    const modal = openModal(`Manual link ${provider.label || provider.id}`, box);
    box.append(el("div", { class: "v6-inline" },
      el("button", {
        class: "v6-btn v6-btn--primary", type: "button", text: "Check link",
         onclick: async (event) => {
           const btn = event.currentTarget;
          const url = input.value.trim();
          if (!url) {
            toast("Paste the page URL first.");
            return;
          }
           note.textContent = "Checking the link...";
           try {
             await runAsyncAction(btn, async () => {
               const data = await api("/api/adult/link", jsonBody({ url }));
               modal.close();
               openAdultProviderDetail(data.item);
             }, { busyText: "Checking..." });
           } catch (err) {
             note.textContent = err.message;
           }
        },
      })
    ));
  }

  function openIndoSiteDetail(item) {
    const box = el("div", { class: "v6-detail tmh-discover-detail tmh-discover-detail--ds" });
    const ctx = { alive: true };
    const modal = openModal(item.title || "Indo site", box, () => { ctx.alive = false; });
    box.append(el("p", {
      class: "v6-panel__note v6-inline",
      role: "status",
      "aria-live": "polite",
    },
      el("span", { class: "v6-spinner", "aria-hidden": "true" }),
      el("span", { text: "Reading details and direct media URLs from the site page..." })
    ));
    const site = String(item.provider || "");
    (async () => {
      let detail = null;
      let streamData = null;
      let streamError = "";
      const params = new URLSearchParams({ site, url: item.page_url || "" });
      try {
        detail = await api(`/api/adult/indo-site/detail?${params.toString()}`);
      } catch (_) {
        detail = null;
      }
      try {
        if (item.direct_media === false) {
          streamError = "This site does not publish direct media URLs on its release page.";
          streamData = { streams: [], warnings: [], webdl: item.webdl || "" };
        } else {
          streamData = await api(`/api/adult/indo-site/streams?${params.toString()}`);
        }
      } catch (err) {
        streamError = err.message || "The page does not load any direct media URL.";
      }
      if (!ctx.alive) return;
      const merged = Object.assign({}, item, detail ? {
        title: detail.title || item.title,
        // Keep the cover the card already showed. A detail page often omits
        // og:image or points at a hotlink-protected variant; preferring it here
        // blanked the poster and then saved no cover at auto-add.
        poster_url: coverUrlFrom(item) || detail.poster_url || "",
        thumb: coverUrlFrom(item) || detail.poster_url || "",
        description: detail.description || item.description,
        duration_sec: detail.duration_sec || item.duration_sec,
        note: detail.note || "",
        in_library: Boolean(detail ? detail.in_library : item.in_library),
        was_in_library: detail ? Boolean(detail.was_in_library) : Boolean(item.was_in_library),
        library_state: (detail && detail.library_state) || item.library_state,
        library_match: (detail && detail.library_match) || item.library_match,
        was_library_match: (detail && detail.was_library_match) || item.was_library_match,
      } : {});
      // No `_roxxySource` here: the local pipeline classifies the title itself,
      // and the Indo keyword classifier is what files these releases as Indo.
      const downloadMeta = {
        name: merged.title || "Indo site",
        description: String(merged.description || "").trim(),
        poster: coverUrlFrom(merged),
        runtime: Math.round(Number(merged.duration_sec || 0) / 60) || 0,
        _metadataSource: "roxxy",
      };
      paintIndoSiteDetail(box, modal, merged, streamData, streamError, downloadMeta, ctx);
    })();
  }

  function paintIndoSiteDetail(host, modal, item, streamData, streamError, downloadMeta, ctx) {
    const description = String(item.description || "").trim();
    const duration = durationLabel(item.duration_sec);
    // D-21: quality, size, and the ranker's match reasons left the card; the
    // detail sheet is where they stay readable.
    const shownReasons = (Array.isArray(item.finder_reasons) ? item.finder_reasons : [])
      .filter((reason) => !/^relevansi\b/i.test(String(reason)));

    const poster = detailPoster({
      url: coverUrlFrom(item),
      title: item.title,
      initials,
      style: "aspect-ratio:2/3",
    });

    // A "Situs Indo" page is never a TorBox source: no download tag, no send
    // button. Only the release page, the player, and local downloads remain.
    const makePageLink = () => (item.page_url ? el("a", {
      class: "v6-btn v6-btn--sm",
      href: item.page_url,
      target: "_blank",
      rel: "noopener noreferrer",
      text: "Release page",
    }) : null);

    const info = detailInfo([
      detailTagRow([
        el("span", { class: "v6-tag tmh-tag--cat", text: "Indo" }),
        el("span", { class: "v6-tag", text: item.site_label || item.provider || "Indo site" }),
        finderLibraryBadge(item),
        duration ? el("span", { class: "v6-tag", text: duration }) : null,
        item.quality ? el("span", { class: "v6-tag", text: String(item.quality) }) : null,
        adultFileSize(item) ? el("span", { class: "v6-tag", text: adultFileSize(item) }) : null,
        Number(item.views) > 0 ? el("span", { class: "v6-tag", text: `${numberLabel(item.views)} view${Number(item.views) === 1 ? "" : "s"}` }) : null,
        Number(item.finder_score) > 0
          ? el("span", {
            class: "v6-tag",
            text: `Score ${Number(item.finder_score).toFixed(2)}`,
            title: Array.isArray(item.finder_reasons) && item.finder_reasons.length
              ? item.finder_reasons.join(" · ")
              : "Match score from smart search.",
          })
          : null,
      ]),
      description
        ? el("p", { class: "tmh-discover-detail__synopsis", text: description })
        : el("p", { class: "v6-panel__note", text: "No synopsis is published on this page." }),
      shownReasons.length
        ? el("p", { class: "v6-panel__note", text: `Matches because: ${shownReasons.join(" · ")}` })
        : null,
      el("div", { class: "v6-inline tmh-discover-detail__actions" },
        makePageLink(),
        coverSearchFor(item, { adult: true, category: "indo" }),
        foldableInfo("Page & local downloads", [
          "An Indo site is a web page; hosted TorBox does not download it. The local download below saves the file to the Library under the Indo category, or open the release page.",
        ], { align: "start" })
      ),
    ]);

    const streamSection = adultStreamSection(
      streamData && Array.isArray(streamData.streams) ? streamData.streams : [],
      streamData && Array.isArray(streamData.warnings) ? streamData.warnings : [],
      streamError,
      downloadMeta,
      ctx,
      // No external subtitles for Indo pages, but an explicit (empty) list
      // turns on the per-source player bar (Web/VLC/MPV) for direct media.
      [],
      []
    );
    host.replaceChildren(
      detailHead(poster, info),
      streamSection
    );
  }

  function openAdultProviderDetail(item) {
    if (item.source_kind === "indo_site") {
      openIndoSiteDetail(item);
      return;
    }
    const box = el("div", { class: "v6-detail tmh-discover-detail tmh-discover-detail--ds" });
    const ctx = { alive: true };
    const modal = openModal(item.title || "English Adult", box, () => { ctx.alive = false; });
    box.append(el("p", {
      class: "v6-panel__note v6-inline",
      role: "status",
      "aria-live": "polite",
    },
      el("span", { class: "v6-spinner", "aria-hidden": "true" }),
      el("span", { text: "Reading details and download sources from the provider page..." })
    ));

    const manual = item.source_kind === "manual" || item.title_is_placeholder;
    (async () => {
      let detail = null;
      let streamData = null;
      let streamError = "";
      try {
        detail = manual
          ? await api(`/api/adult/detail?url=${encodeURIComponent(item.page_url)}`)
          : await api(`/api/adult/detail?provider=${encodeURIComponent(item.provider)}&id=${encodeURIComponent(item.provider_id)}`);
      } catch (_) {
        if (!manual && item.page_url) {
          try {
            detail = await api(`/api/adult/detail?url=${encodeURIComponent(item.page_url)}`);
          } catch (_) {
            detail = null;
          }
        }
      }
      try {
        streamData = manual
          ? await api("/api/adult/streams", jsonBody({ url: item.page_url }))
          : await api("/api/adult/streams", jsonBody({ provider: item.provider, id: item.provider_id }));
      } catch (err) {
        if (!manual && item.page_url) {
          try {
            streamData = await api("/api/adult/streams", jsonBody({ url: item.page_url }));
          } catch (retryErr) {
            streamError = retryErr.message || err.message || "Could not read the provider page.";
          }
        } else {
          streamError = err.message || "Could not read the provider page.";
        }
      }
      if (!ctx.alive) return;
      paintAdultDetail(box, modal, item, detail, streamData, streamError, ctx);
    })();
  }

  function adultMeta(merged, tpdb, page) {
    const tags = [...(Array.isArray(merged.tags) ? merged.tags : []), ...(Array.isArray(tpdb.tags) ? tpdb.tags : [])]
      .map((tag) => String(tag).trim())
      .filter(Boolean);
    const uniqueTags = [...new Set(tags)];
    // The card and the detail sheet must agree, and the same URL is what the
    // import hint stores, so prefer the catalogue cover before page metadata.
    const poster = String(merged.thumb || merged.poster_url || page.poster || tpdb.poster_url || "").trim();
    return {
      name: tpdb.title || page.title || merged.title || "English Adult",
      description: String(page.description || tpdb.plot || uniqueTags.join(", ")).trim(),
      studio: tpdb.studio || "",
      year: tpdb.year || 0,
      runtime: Math.round(Number(merged.duration_sec || page.duration_sec || 0) / 60) || 0,
      poster,
      genres: uniqueTags,
      cast: Array.isArray(tpdb.performers) ? tpdb.performers : [],
      imdbRating: Number(tpdb.rating || 0) || 0,
      _roxxySource: "english_adult",
    };
  }

  function adultWebdlRequest(merged, tpdb, page) {
    const metadata = adultMeta(merged, tpdb, page);
    metadata._metadataSource = "adult_provider";
    return downloadRequest("webdl", {
      url: merged.page_url,
      title: merged.title,
      sourceKey: "adult_feed",
      metadata,
      subtitles: Array.isArray(merged.subtitles) ? merged.subtitles : (Array.isArray(page.subtitles) ? page.subtitles : undefined),
      seriesTitle: merged.series_title || undefined,
      posterUrl: metadata.poster,
    });
  }

  function adultDownloadMeta(merged, tpdb, page) {
    const metadata = adultMeta(merged, tpdb, page);
    return Object.assign({ id: String(merged.provider_id || "") }, metadata, { _metadataSource: "adult_provider" });
  }

  function paintAdultDetail(host, modal, item, detail, streamData, streamError, ctx) {
    const merged = Object.assign({}, item, (detail && detail.item) || {});
    const page = (streamData && streamData.page_meta) || {};
    const tpdb = detail && detail.tpdb && detail.tpdb.status === "found" ? detail.tpdb : {};
    const inLibrary = detail && Array.isArray(detail.in_library) ? detail.in_library : [];
    const wasInLibrary = detail && Array.isArray(detail.was_in_library) ? detail.was_in_library : [];
    const tags = [...(Array.isArray(merged.tags) ? merged.tags : []), ...(Array.isArray(tpdb.tags) ? tpdb.tags : [])]
      .map((tag) => String(tag).trim())
      .filter(Boolean);
    const uniqueTags = [...new Set(tags)];
    const description = String(page.description || tpdb.plot || merged.description || "").trim();
    const duration = durationLabel(merged.duration_sec || page.duration_sec);

    const poster = detailPoster({
      // Same order as adultCard, so the sheet never replaces a working card
      // cover with an og:image the host may block.
      url: coverUrlFrom(merged) || page.poster,
      title: merged.title,
      initials,
    });

    const libraryNote = el("p", {
      class: "v6-panel__note",
      text: inLibrary.length
        ? `Already in the Library (${inLibrary.length}): ${inLibrary.map((it) => it.title || it.id).join(" · ")}`
        : wasInLibrary.length
          ? `Was in the Library${wasInLibrary[0].deleted_at ? ` since ${wasInLibrary[0].deleted_at}` : ""}. Download it again to add it back.`
          : "No similar title in the English Adult Library category yet.",
    });

    const webdlState = String(merged.webdl || "").toLowerCase();
    const canWebdl = canSendWebdl(merged);
    // D-21: the card keeps only the rating and the Library verdict, so the
    // facts it used to stack under the title (size, torrent sources, seeds,
    // peers, leech, ratio, publish date) are listed here.
    const cardFacts = [];
    const adultSize = adultFileSize(merged);
    if (adultSize) cardFacts.push(adultSize);
    if (merged.kind === "torrent") {
      const sources = (Array.isArray(merged.sources) ? merged.sources : [merged.source])
        .filter(Boolean).join(" + ");
      if (sources) cardFacts.push(sources);
      cardFacts.push(`Seeds ${merged.seeders == null ? "—" : numberLabel(merged.seeders)}`);
      cardFacts.push(`Peers ${merged.peers == null ? "—" : numberLabel(merged.peers)}`);
      cardFacts.push(`Leech ${merged.leechers == null ? "—" : numberLabel(merged.leechers)}`);
      if (merged.health_ratio != null) cardFacts.push(`Ratio ${merged.health_ratio}`);
    }
    if (merged.kind === "usenet" && merged.published) cardFacts.push(String(merged.published));
    const webdlTag = webdlState === "ok"
      ? el("span", { class: "v6-tag v6-tag--ok", text: "WebDL supported" })
      : webdlState === "conditional"
        ? el("span", { class: "v6-tag v6-tag--warn", text: "WebDL uncertain" })
        : null;
    const pageLink = merged.page_url ? el("a", {
      class: "v6-btn v6-btn--sm",
      href: merged.page_url,
      target: "_blank",
      rel: "noopener noreferrer",
      text: "Open release page",
    }) : null;

    const descP = el("p", {
      class: description
        ? ("tmh-discover-detail__synopsis" + (description.length > 260 ? " is-clamped" : ""))
        : "v6-panel__note",
      text: description || "Synopsis is not available from the provider page yet.",
    });
    let descBlock = descP;
    if (description.length > 260) {
      const toggleBtn = el("button", {
        type: "button",
        class: "tmh-synopsis-toggle",
        text: "Show full synopsis",
        "aria-expanded": "false",
        onclick: () => {
          const expanded = !descP.classList.toggle("is-clamped");
          toggleBtn.textContent = expanded ? "Show less" : "Show full synopsis";
          toggleBtn.setAttribute("aria-expanded", String(expanded));
        },
      });
      descBlock = el("div", { class: "tmh-discover-detail__story" }, descP, toggleBtn);
    }
    const detailInfoNotes = [
      libraryNote,
      cardFacts.length ? el("p", { class: "v6-panel__note", text: cardFacts.join(" | ") }) : null,
    ].filter(Boolean);
    const info = detailInfo([
      detailTagRow([
        el("span", { class: "v6-tag tmh-tag--cat", text: merged.site_label || merged.provider || "Adult" }),
        duration ? el("span", { class: "v6-tag", text: duration }) : null,
        Number(merged.rating) > 0 ? el("span", { class: "v6-tag tmh-tag--rating", text: `★ ${Number(merged.rating).toFixed(1)}` }) : null,
        merged.views ? el("span", { class: "v6-tag", text: `${numberLabel(merged.views)} views` }) : null,
        webdlTag,
        discoveryBadgeNode(merged, { showIcon: true }),
      ]),
      uniqueTags.length
        ? el("div", { class: "tmh-discover-detail__genres" }, ...uniqueTags.slice(0, 8).map((t) => el("span", { class: "tmh-genre-pill", text: t })))
        : null,
      descBlock,
      el("div", { class: "v6-inline tmh-discover-detail__actions" },
        coverSearchFor(merged, { adult: true }),
        detailInfoNotes.length ? foldableInfo("Release details", detailInfoNotes, { align: "start" }) : null
      ),
    ]);

    // The WebDL action only exists for a supported host. An unsupported page
    // is explained once, on its source card (`capabilityNote`), not here.
    const note = el("p", {
      class: "v6-panel__note",
      text: canWebdl
        ? "The page link is sent to TorBox WebDL; the monitor imports it into the Library as English Adult. WebDL limit: 100 GB per link."
        : "Use the source cards below to play or download the file, or open the release page.",
    });
    const webdlButton = canWebdl ? el("button", {
      class: "v6-btn v6-btn--primary", type: "button",
      text: "Save to TorBox Cloud (WebDL)",
    }) : null;
    if (webdlButton) webdlButton.addEventListener("click", async (event) => {
      try {
        await runAsyncAction(event.currentTarget, async () => {
          const request = adultWebdlRequest(merged, tpdb, page);
          const data = await api(request.endpoint, jsonBody(request.body));
          note.textContent = `${data.message || "Sent to TorBox WebDL."}${data.tracked_id ? ` (monitor #${data.tracked_id})` : ""}`;
          toast(data.message || "Link sent to TorBox WebDL.");
          modal.close();
        }, { busyText: "Sending..." });
      } catch (err) {
        note.textContent = `Could not send: ${err.message}`;
        toast(`Could not send: ${err.message}`);
      }
    });

    const statusHost = el("div");
    const statusButton = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Check download status",
      onclick: (event) => runAsyncAction(
        event.currentTarget,
        () => refreshAdultStatus(statusHost, merged.title || ""),
        { busyText: "Loading..." },
      ),
    });

    const saveSection = el("section", { class: "v6-tool" },
      el("h3", { class: "v6-tool__title", text: "Save to Library" }),
      el("div", { class: "v6-inline" }, webdlButton, pageLink),
      note
    );
    const statusSection = el("section", { class: "v6-tool" },
      el("h3", { class: "v6-tool__title", text: "Download status" }),
      el("div", { class: "v6-inline" }, statusButton),
      statusHost
    );
    const streamSection = adultStreamSection(
      streamData && Array.isArray(streamData.streams) ? streamData.streams : [],
      streamData && Array.isArray(streamData.warnings) ? streamData.warnings : [],
      streamError,
      adultDownloadMeta(merged, tpdb, page),
      ctx
    );

    host.replaceChildren(
      detailHead(poster, info),
      detailTabs([
        { id: "sumber", label: "Sources", node: streamSection },
        {
          id: "simpan",
          label: "Save & status",
          node: el("div", { class: "v6-tabs-stack" }, saveSection, statusSection),
        },
      ], { ariaLabel: "Sources and download status" })
    );
  }

  async function refreshAdultStatus(host, title) {
    host.replaceChildren(el("p", { class: "v6-panel__note", text: "Loading download status..." }));
    try {
      const params = new URLSearchParams({ title: String(title || "").trim() });
      const [torbox, local] = await Promise.all([
        api(`/api/adult/download-status?${params.toString()}`),
        api("/api/adult/local-status"),
      ]);
      const rows = [];
      [["active", "Active"], ["syncing", "Syncing"], ["imported", "Newly imported"]].forEach(([key, label]) => {
        (Array.isArray(torbox[key]) ? torbox[key] : []).forEach((job) => {
          const progress = Number(job.progress);
          rows.push(row(
            job.title || label,
            [label, job.download_state || job.library_stage || "", Number.isFinite(progress) && progress > 0 ? `${Math.round(normalizeProgress(progress))}%` : ""].filter(Boolean).join(" · "),
            pill(job.download_state || job.library_stage || "queued")
          ));
        });
      });
      const wanted = String(title || "").trim().toLowerCase();
      (Array.isArray(local.jobs) ? local.jobs : []).forEach((job) => {
        const jobTitle = String(job.title || "").toLowerCase();
        if (wanted && jobTitle && !jobTitle.includes(wanted) && !wanted.includes(jobTitle)) return;
        const progress = Number(job.progress);
        rows.push(row(
          job.title || "Local download",
          [`Local ${job.engine || ""}`, job.message || "", Number.isFinite(progress) ? `${Math.round(normalizeProgress(progress))}%` : ""].filter(Boolean).join(" · "),
          pill(job.status || "queued")
        ));
      });
      host.replaceChildren(...(rows.length
        ? rows
        : [el("p", { class: "v6-panel__note", text: "No active downloads for this title." })]));
    } catch (err) {
      host.replaceChildren(el("p", { class: "v6-panel__note", text: err.message }));
    }
  }

  function adultStreamSection(streams, warnings, streamError, downloadMeta, ctx, subtitles, playerSubtitles) {
    const list = el("div", { class: "v6-streams" });
    const warnHost = el("div");
    const subtitleList = Array.isArray(subtitles) ? subtitles : [];
    let running = false;

    const refreshButton = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Analyze again",
      disabled: !streams.length,
      onclick: () => mountStreams(),
    });

    const mountStreams = () => {
      if (running) return;
      list.replaceChildren();
      if (!streams.length) {
        list.append(el("p", {
          class: "v6-panel__note",
          text: streamError
            ? `Stream source unavailable: ${streamError}. WebDL above still works.`
            : "No direct stream source from the provider page. WebDL above still works.",
        }));
        return;
      }
      list.append(el("p", {
        class: "v6-panel__note",
        text: "Every source is analyzed automatically: cached TorBox, Torrent/NZB to TorBox, or local download with yt-dlp/aria2c.",
      }));
      const queue = [];
       const entries = streams.map((stream, index) => {
         const entry = adultStreamCard(stream, index, downloadMeta, ctx, subtitleList, playerSubtitles);
         queue.push(entry.analyze);
         return { stream, entry };
       });
       const order = ["direct", "torrent", "nzb", "local"];
       const labels = {
         direct: "Direct link",
         torrent: "Torrent",
         nzb: "NZB",
         local: "yt-dlp / aria2c",
       };
       const buckets = new Map();
       entries.forEach(({ stream, entry }) => {
         let key = sourceGroupKey(stream);
         if (key === "torrent-cached" || key === "torrent-uncached") key = "torrent";
         if (!labels[key]) key = "direct";
         if (!buckets.has(key)) buckets.set(key, []);
         buckets.get(key).push(entry.card);
       });
       const tabs = order
         .filter((key) => (buckets.get(key) || []).length)
         .map((key) => ({
           id: key,
           label: labels[key],
           count: buckets.get(key).length,
           node: el("div", { class: "v6-tabs-stack" }, ...buckets.get(key)),
         }));
       const tabbed = sourceTabs(tabs, { ariaLabel: "Download sources" });
       if (tabbed) list.append(tabbed);
      running = true;
      refreshButton.disabled = true;
      Promise.resolve(runAdultStreamAnalyses(queue, ctx)).finally(() => {
        running = false;
        if (ctx.alive) refreshButton.disabled = false;
      });
    };

    warnings.slice(0, 3).forEach((warn) => {
      warnHost.append(el("p", {
        class: "v6-panel__note",
        text: warn && warn.message ? warn.message : String(warn),
      }));
    });

    mountStreams();

    return el("section", { class: "v6-tool" },
      el("div", { class: "v6-section-head" },
        el("h3", { class: "v6-tool__title", text: "Send to TorBox Cloud" }),
        el("span", { class: "v6-panel__note", text: streams.length ? `${numberLabel(streams.length)} source${streams.length === 1 ? "" : "s"}` : "" }),
        el("span", { style: "flex:1 1 auto" }),
        foldableInfo("Release info", [
          "Every source is analyzed automatically: cached TorBox, Torrent/NZB to TorBox, or local download with yt-dlp/aria2c.",
          "Sent items are automatically imported into the English Adult Library shelf.",
        ]),
        refreshButton
      ),
      list,
      warnHost
    );
  }

  function adultStreamCard(stream, index, downloadMeta, ctx, subtitles, playerSubtitles) {
    const routeTag = el("span", {
      class: "v6-tag",
      text: stream.route_hint === "yt_dlp_candidate"
        ? "yt-dlp"
        : stream.route_hint === "torbox" || stream.route_hint === "torbox_magnet" || stream.route_hint === "torbox_usenet"
          ? "TorBox"
          : "aria2c",
    });
    const filename = (stream.behaviorHints && stream.behaviorHints.filename) || stream.filename || "File name follows the server";
    const status = el("p", { class: "v6-stream__status", text: "Waiting for analysis..." });
    const analysisHost = el("div", { class: "v6-stream__analysis" });

    const card = el("div", { class: "v6-stream tmh-release-card" },
      el("div", { class: "v6-stream__head tmh-release-card__main" },
        el("div", { class: "tmh-release-card__badges" },
          stream.quality ? el("span", { class: "tmh-rel-pill tmh-rel-pill--res", text: String(stream.quality) }) : null,
          stream.content_label && stream.source !== "trailer"
            ? el("span", {
              class: "tmh-rel-pill " + (stream.is_full ? "tmh-rel-pill--ok" : "tmh-rel-pill--info"),
              text: stream.content_label,
            })
            : null,
          el("span", { class: "tmh-rel-pill tmh-rel-pill--info", text: routeTag.textContent }),
          routeTag
        ),
        el("p", { class: "v6-stream__name tmh-release-card__title", text: stream.name || `Source ${index + 1}` }),
        el("p", { class: "v6-stream__file tmh-release-card__facts", text: filename })
      ),
      status,
      analysisHost
    );
    if (playerSubtitles) card.append(roxxyPlayerBar(stream, downloadMeta, playerSubtitles));

    return {
      card,
      analyze: () => analyzeAdultStream(stream, analysisHost, status, routeTag, downloadMeta, ctx, subtitles),
    };
  }

  function runAdultStreamAnalyses(queue, ctx) {
    const jobs = queue.slice();
    const workers = [];
    // At most three provider inspections at once, matching the v2 flow.
    for (let i = 0; i < Math.min(3, jobs.length); i += 1) {
      workers.push((async () => {
        while (jobs.length && ctx.alive) {
          const job = jobs.shift();
          if (!job) return;
          await job();
        }
      })());
    }
    return Promise.allSettled(workers);
  }

  async function analyzeAdultStream(stream, host, status, routeTag, downloadMeta, ctx, subtitles) {
    host.replaceChildren(el("p", { class: "v6-panel__note", text: "Analyzing the URL and stream type..." }));
    let analysis = null;
    try {
      const data = await api("/api/roxxy/analyze", jsonBody({ stream }));
      analysis = data.analysis || {};
    } catch (err) {
      if (!ctx.alive) return;
      status.className = "v6-stream__status is-error";
      status.textContent = "Analysis failed";
      host.replaceChildren(el("p", { class: "v6-panel__note", text: `Analysis failed: ${err.message}` }));
      return;
    }
    if (!ctx.alive) return;

    const size = analysis.content_length ? formatBytes(analysis.content_length) : "";
    const metaBits = [analysis.quality, size].filter(Boolean).join(" · ");
    const engine = String(analysis.engine || "manual").replace("pending_http_inspection", "HTTP");
    if (engine) routeTag.textContent = engine;

    const resolved = Boolean(analysis.resolved);
    status.className = "v6-stream__status " + (resolved ? "is-ok" : "is-warn");
    status.textContent = resolved ? "Source ready to download" : "Pick a source manually";

    if (analysis.magnet) {
      try {
        const cache = await api("/api/roxxy/torbox-cache-check", jsonBody({ magnet: analysis.magnet }));
        analysis.cache_status = cache.cached === true;
      } catch (_) {
        analysis.cache_status = null;
      }
    }
    if (!ctx.alive) return;

    const nodes = [el("p", {
      class: "v6-stream__engine",
      text: `Route: ${engine}${metaBits ? ` · ${metaBits}` : ""}`,
    })];
    nodes.push(
      sourceFactsNode(analysis.source_card || analysis, { bytesLabel: formatBytes, numberLabel }),
      sourceLinkNode(analysis.source_card || analysis),
      el("p", { class: "v6-panel__note", text: capabilityNote(analysis.source_card || analysis) })
    );
    if (analysis.reason) nodes.push(el("p", { class: "v6-stream__reason", text: analysis.reason }));
    if (analysis.magnet) {
      nodes.push(el("p", {
        class: "v6-panel__note",
        text: analysis.cache_status === true
          ? "Torrent is cached in TorBox."
          : analysis.cache_status === false
            ? "Torrent is not cached yet; the uncached option will download it through TorBox."
            : "Cache status could not be checked; the cached option is disabled.",
      }));
    }
    if (analysis.inspect_error) {
      nodes.push(el("p", { class: "v6-panel__note", text: analysis.inspect_error }));
    }

    const options = Array.isArray(analysis.options) ? analysis.options : [];
    if (options.length) {
      const actions = el("div", { class: "v6-stream__actions" });
      for (const option of options) {
        const cachedUnavailable = option.engine === "torbox" && option.kind === "torrent"
          && option.mode === "cached" && analysis.cache_status !== true;
        const disabled = Boolean(option.disabled) || cachedUnavailable;
        const button = el("button", {
          class: "v6-btn v6-btn--sm" + (disabled ? "" : option.recommended ? " v6-btn--primary" : ""),
          type: "button",
          text: option.label || option.engine || "Download",
        });
        if (disabled) {
          button.disabled = true;
          button.title = cachedUnavailable
            ? "Torrent is not cached yet or cache status is unavailable."
            : (option.disabled_reason || "This route is not available yet.");
        } else {
          button.addEventListener("click", () => {
            if (option.engine === "torbox") {
              sendAdultStreamToTorbox(stream, analysis, option, button, downloadMeta, ctx, subtitles);
            } else {
              startAdultStreamLocal(stream, option.engine, button, downloadMeta, ctx, subtitles);
            }
          });
        }
        actions.append(button);
      }
      nodes.push(actions);
    } else {
      nodes.push(el("p", { class: "v6-panel__note", text: "No automatic download route for this source." }));
    }
    host.replaceChildren(...nodes);
  }

  async function sendAdultStreamToTorbox(stream, analysis, option, button, downloadMeta, ctx, subtitles) {
    const label = button.textContent;
    const kind = option.kind === "usenet" ? "usenet" : "torrent";
    const subtitleList = Array.isArray(subtitles) ? subtitles : [];
    // The click is the consent: no confirmation modal is shown before a send.
    // The server derives the Library category from the source key; the client
    // no longer keeps a second category table.
    try {
      await runAsyncAction(button, async () => {
        const request = downloadRequest(kind, {
          magnet: kind === "torrent" ? analysis.magnet || "" : "",
          nzbUrl: kind === "usenet" ? analysis.nzb_url || stream.url || "" : "",
          cacheMode: kind === "torrent" && option.mode === "cached" ? "cached" : "uncached",
          title: downloadMeta.name || "Roxxy",
          expectedFilename: analysis.suggested_filename
            || (stream.behaviorHints && stream.behaviorHints.filename)
            || "",
          posterUrl: downloadMeta.poster || "",
          metadata: downloadMeta,
          subtitles: subtitleList,
          sourceKey: downloadMeta._roxxySource || "english_adult",
          deleteRemoteOnReplace: true,
        });
        const data = await api(request.endpoint, jsonBody(request.body));
        if (!ctx.alive) return;
        toast(data.message || `Sent to TorBox (${option.label || kind}).`);
      }, { busyText: "Sending..." });
    } catch (err) {
      if (!ctx.alive) return;
      toast(`Could not send to TorBox: ${err.message}`);
    }
  }

  async function startAdultStreamLocal(stream, engine, button, downloadMeta, ctx, subtitles) {
    const label = engine === "aria2c" ? "aria2c" : "yt-dlp";
    // The click is the consent: no confirmation modal before a local download.
    if (!ctx.alive) return;
    try {
      await runAsyncAction(button, async () => {
        const request = downloadRequest("local", {
          stream,
          sourceKey: downloadMeta._roxxySource || "english_adult",
          meta: downloadMeta,
          subtitles: Array.isArray(subtitles) ? subtitles : [],
          engine: label,
        });
        const data = await api(request.endpoint, jsonBody(request.body));
        if (!ctx.alive) return;
        toast(`Local download started: ${(data.job && data.job.title) || downloadMeta.name || "Roxxy"}.`);
      }, { busyText: "Starting..." });
    } catch (err) {
      if (!ctx.alive) return;
      toast(`Could not start the local download: ${err.message}`);
    }
  }

  function openAdultNzbItem(item) {
    const box = el("div", { class: "v6-detail tmh-discover-detail tmh-discover-detail--ds" });
    const modal = openModal(item.title || "NZB result", box);
    const metadata = {
      name: item.title || "English Adult NZB",
      description: `Source indexer: ${item.indexer_label || item.indexer || "Free NZB"}`,
      _metadataSource: "adult_nzb",
    };
    const note = el("p", {
      class: "v6-panel__note",
      text: "The NZB is fetched from the indexer and sent as a file to TorBox Usenet. TorBox handles the download and processing.",
    });
    const submit = el("button", {
      class: "v6-btn v6-btn--primary", type: "button", text: "Send NZB to TorBox",
    });
    submit.addEventListener("click", async (event) => {
      try {
        await runAsyncAction(event.currentTarget, async () => {
          const request = downloadRequest("usenet", {
            nzbIndexer: item.indexer,
            nzbItemId: item.nzb_item_id,
            title: item.title || "English Adult NZB",
            sourceKey: "adult_feed",
            metadata,
          });
          const data = await api(request.endpoint, jsonBody(request.body));
          note.textContent = data.message || "NZB sent to TorBox Usenet.";
          toast(data.message || "NZB sent to TorBox.");
          modal.close();
        }, { busyText: "Sending NZB..." });
      } catch (err) {
        const extra = err.data || {};
        const premium = Boolean(extra.premium) || /premium|401|403/i.test(String(err.message || ""));
        const hint = premium
          ? "The NZBFinder API key only works on a premium account."
          : "Try again, pick another indexer, or use the alternative torrent sources below.";
        note.textContent = `Send failed: ${err.message} ${hint}`;
        toast(`NZB send failed: ${hint}`);
        submit.textContent = "Try again";
      }
    });

    const torrentHost = el("div", { class: "v6-tool__result" });
    const torrentButton = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Find torrent sources",
    });
    torrentButton.addEventListener("click", async (event) => {
      torrentHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Searching free indexers..." }));
      try {
        await runAsyncAction(event.currentTarget, async () => {
          const data = await api(`/api/adult/nzb/torrents?q=${encodeURIComponent(item.title || "")}`);
          renderAdultTorrentResults(torrentHost, data, metadata, modal);
        }, { busyText: "Searching torrents..." });
      } catch (err) {
        torrentHost.replaceChildren(el("p", { class: "v6-panel__note", text: `Torrent search failed: ${err.message}` }));
      }
    });

    box.append(
      detailTagRow([
        el("span", { class: "v6-tag tmh-tag--cat", text: item.indexer_label || "NZB Indexer" }),
        adultFileSize(item) ? el("span", { class: "v6-tag", text: adultFileSize(item) }) : null,
        item.published ? el("span", { class: "v6-tag", text: String(item.published) }) : null,
      ]),
      detailSection("Send to TorBox Cloud", [
        note,
        el("div", { class: "v6-inline tmh-discover-detail__actions" }, submit, torrentButton),
        torrentHost,
      ], {
        actions: foldableInfo("Release info", [
          "Download source: NZB Usenet. Alternative torrent sources search SolidTorrents, APIBay, and Sukebei.",
        ]),
      })
    );
  }

  function renderAdultTorrentResults(host, data, metadata, modal) {
    const providers = Array.isArray(data.providers) ? data.providers : [];
    const statusText = providers.map((entry) => {
      const label = entry.status === "results"
        ? `${entry.count} result${entry.count === 1 ? "" : "s"}`
        : entry.status === "no_results"
          ? "no results"
          : `error${entry.error ? ` (${entry.error})` : ""}`;
      return `${entry.provider}: ${label}`;
    }).join(" · ");
    const rows = Array.isArray(data.items) ? data.items : [];
    if (!rows.length) {
      host.replaceChildren(
        el("p", { class: "v6-panel__note", text: "No matching torrent sources found." }),
        ...(statusText ? [el("p", { class: "v6-panel__note", text: statusText })] : [])
      );
      return;
    }
    const renderTorrentCard = (torrent) => {
      const rawTitle = torrent.title || "Torrent";
      const parsed = parseReleaseMeta(rawTitle, { cached: false, kind: "torrent" });
      const send = el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Download TorBox",
        onclick: async (event) => {
          runAsyncAction(event.currentTarget, async () => {
            const sources = (torrent.sources || [torrent.source]).filter(Boolean).join(", ");
            const torrentMetadata = {
              ...metadata,
              name: metadata.name || rawTitle || "English Adult",
              description: `Torrent indexer: ${sources || "Indexer"}`,
              _metadataSource: "adult_nzb",
            };
            const request = downloadRequest("torrent", {
              magnet: torrent.magnet,
              cacheMode: "uncached",
              title: rawTitle || metadata.name || "English Adult torrent",
              sourceKey: "adult_feed",
              metadata: torrentMetadata,
            });
            const result = await api(request.endpoint, jsonBody(request.body));
            toast(result.message || "Torrent sent to TorBox Cloud.");
            modal.close();
          }, { busyText: "Sending..." }).catch((err) => toast(`Torrent send failed: ${err.message}`));
        },
      });
      const seedCount = torrent.seeders != null ? Number(torrent.seeders) : null;
      const srcName = Array.isArray(torrent.sources) ? torrent.sources.join(" + ") : (torrent.source || "Indexer");
      const factNodes = [
        el("span", { class: "tmh-rel-fact tmh-rel-fact--src", text: srcName }),
        seedCount != null && !Number.isNaN(seedCount)
          ? el("span", { class: "tmh-rel-fact" + (seedCount >= 20 ? " tmh-rel-fact--healthy" : ""), text: `Seeds: ${numberLabel(seedCount)}` })
          : null,
        torrent.leechers != null ? el("span", { class: "tmh-rel-fact", text: `Leech: ${numberLabel(torrent.leechers)}` }) : null,
        torrent.size_bytes ? el("span", { class: "tmh-rel-fact", text: formatBytes(torrent.size_bytes) }) : null,
      ].filter(Boolean);
      return el("div", {
        class: "tmh-release-card" + (parsed.suspicious ? " is-suspicious" : ""),
        dataset: { res: parsed.resBucket, pack: parsed.packKind },
      },
        el("div", { class: "tmh-release-card__main" },
          el("div", { class: "tmh-release-card__badges" },
            ...parsed.badges.map((b) => el("span", { class: `tmh-rel-pill tmh-rel-pill--${b.tone}`, text: b.text }))
          ),
          el("div", { class: "tmh-release-card__title", text: parsed.displayTitle, title: rawTitle }),
          el("div", { class: "tmh-release-card__facts" }, ...factNodes)
        ),
        el("div", { class: "tmh-release-card__actions" }, send)
      );
    };
    const bar = el("div", { class: "tmh-release-bar" },
      el("p", { class: "v6-panel__note tmh-release-summary", text: `${rows.length} source${rows.length === 1 ? "" : "s"}, sorted by seeds.` }),
      statusText ? foldableInfo("Indexer status", [statusText]) : null
    );
    host.replaceChildren(bar, buildReleaseBucket(rows, renderTorrentCard));
  }

  function openAdultTorrentItem(item) {
    const sources = (item.sources || [item.source]).filter(Boolean).join(" + ") || "Torrent indexer";
    const metadata = {
      name: item.title || "English Adult torrent",
      description: `Torrent indexer: ${sources}`,
      _metadataSource: "adult_nzb",
    };
    const box = el("div", { class: "v6-detail tmh-discover-detail tmh-discover-detail--ds" });
    const modal = openModal(item.title || "English Adult torrent", box);
    const values = [
      item.size_bytes ? `Size: ${formatBytes(item.size_bytes)}` : "Size: unavailable",
      `Seeds: ${item.seeders == null ? "Unavailable" : numberLabel(item.seeders)}`,
      `Peers: ${item.peers == null ? "Unavailable" : numberLabel(item.peers)}`,
      `Leech: ${item.leechers == null ? "Unavailable" : numberLabel(item.leechers)}`,
      ...(item.health_ratio != null ? [`Seeds/leechers ratio: ${item.health_ratio}`] : []),
    ];
    const send = el("button", {
      class: "v6-btn v6-btn--primary", type: "button", text: "Send torrent to TorBox",
    });
    send.addEventListener("click", async () => {
      runAsyncAction(send, async () => {
        const request = downloadRequest("torrent", {
          magnet: item.magnet,
          cacheMode: "uncached",
          title: item.title || "English Adult torrent",
          sourceKey: "adult_feed",
          metadata,
        });
        const result = await api(request.endpoint, jsonBody(request.body));
        toast(result.message || "Torrent sent to TorBox Cloud.");
        modal.close();
      }, { busyText: "Sending..." }).catch((err) => toast(`Torrent send failed: ${err.message}`));
    });
    box.append(
      el("p", { class: "v6-panel__note", text: `${sources} · Torrent uncached` }),
      el("p", { class: "v6-panel__note", text: values.join(" · ") }),
      el("p", { class: "v6-panel__note", text: "Swarm numbers come from the indexer and can change once TorBox connects to the torrent." }),
      el("div", { class: "v6-inline" }, send)
    );
  }

  /* --------------------------- Discovery Feeds 18+ ------------------------- */

  // The Rotten Tomatoes movie list has its own id; "sexiest_all_time" belongs
  // to the Film Kurasi adult curation and must not select this feed.
  const MOVIE_FEED_ID = "rt_sexiest_all_time";

  const FEED_FALLBACKS = [
    {
      id: "best_all_time",
      title: "Best Porn Movies all the time",
      subtitle: "Highest rating from the public catalog, then view count.",
    },
    {
      id: "rt_sexiest_all_time",
      title: "Sexiest Movies of all time",
      subtitle: "Mainstream films curated by Rotten Tomatoes - Hollywood, Netflix, Prime Video, HBO - with covers, synopsis, and trailer.",
    },
    {
      id: "for_you",
      title: "Adults Videos Based on preferences",
      subtitle: "Personalised from favourite studios, genres, and performers in the Library.",
    },
  ];

  function feedDefinitions() {
    const f = state.discover.feeds;
    return f.defs.length ? f.defs : FEED_FALLBACKS;
  }

  function feedDefinition(feedId) {
    return feedDefinitions().find((row) => row.id === feedId) || FEED_FALLBACKS[0];
  }

  async function loadFeedDefinitions(force) {
    const f = state.discover.feeds;
    if (f.defsLoading) return;
    if (f.defsLoaded && !force) return;
    f.defsLoading = true;
    f.defsError = "";
    try {
      const data = await api("/api/adult/feeds");
      f.defs = Array.isArray(data.feeds) ? data.feeds : [];
      f.preferences = data.preferences || null;
      f.hasSignals = Boolean(data.has_signals);
      f.defsLoaded = true;
    } catch (err) {
      f.defsError = err.message || "The feed could not load.";
    } finally {
      f.defsLoading = false;
      if (feedsSurfaceActive()) render();
    }
  }

  async function loadFeedItems(feedId, force, append) {
    const f = state.discover.feeds;
    const id = feedDefinition(feedId).id;
    // Guard: sudah termuat?  Jangan fetch ulang hanya karena render() berjalan
    // lagi (renderFeeds memanggil ensureFeeds di setiap render).  Tanpa guard
    // ini fetch selesai -> render() -> fetch lagi -> ~20 req/s.
    if (!force && !append && f.loaded && f.loadedKey === id) return;
    if (f.loading && f.pending === id && !force) return;
    const page = append ? (f.page || 1) + 1 : 1;
    f.feedId = id;
    f.pending = id;
    f.loading = true;
    f.error = "";
    if (!append && (force || f.loadedKey !== id)) {
      f.items = [];
      f.loaded = false;
      f.needsPreferences = false;
      f.message = "";
    }
    if (!append) f.page = 1;
    if (feedsSurfaceActive()) render();
    try {
      const params = new URLSearchParams();
      if (force) params.set("force", "1");
      if (page > 1) params.set("page", String(page));
      const qs = params.toString();
      const data = await api(`/api/adult/feeds/${encodeURIComponent(id)}${qs ? "?" + qs : ""}`, { method: "POST" });
      if (f.feedId !== id) return;
      const rows = Array.isArray(data.items) ? data.items : [];
      if (append) {
        const seen = new Set(f.items.map((row) => row && row.id));
        f.items = f.items.concat(rows.filter((row) => row && !seen.has(row.id)));
      } else {
        f.items = rows;
      }
      f.warnings = Array.isArray(data.warnings) ? data.warnings : [];
      f.providers = Array.isArray(data.providers) ? data.providers : [];
      f.message = String(data.message || "");
      f.needsPreferences = Boolean(data.needs_preferences);
      f.hasMore = Boolean(data.has_more);
      f.page = page;
      f.loaded = true;
      f.loadedKey = id;
    } catch (err) {
      if (f.feedId !== id) return;
      if (!append) {
        f.error = err.message || "The feed could not load.";
        f.items = [];
      }
    } finally {
      if (f.feedId === id) {
        f.loading = false;
        f.pending = "";
      }
      if (feedsSurfaceActive()) render();
    }
  }

  function feedsSurfaceActive() {
    return state.view === "discover"
      && (state.discover.tab === "feeds" || state.discover.tab === "movies");
  }

  function isMovieFeedId(feedId) {
    return String(feedId || "") === MOVIE_FEED_ID;
  }

  function visibleFeedDefinitions(movieMode) {
    return feedDefinitions().filter((row) => isMovieFeedId(row.id) === Boolean(movieMode));
  }

  function ensureFeeds(force) {
    if (!adultGateApproved()) {
      state.discover.feeds.defsLoaded = false;
      return;
    }
    loadFeedDefinitions(false);
    loadFeedItems(state.discover.feeds.feedId, force);
  }

  function selectFeed(feedId) {
    const f = state.discover.feeds;
    if (f.feedId === feedId && f.loaded) return;
    f.feedId = feedId;
    f.loadedKey = "";
    loadFeedItems(feedId, true);
  }

  function renderFeeds(host, movieMode) {
    const f = state.discover.feeds;
    const movie = Boolean(movieMode);
    if (!movie && !adultGateApproved()) {
      host.append(adultGateNode("Discovery feeds 18+"));
      return;
    }
    if (movie) {
      if (f.feedId !== MOVIE_FEED_ID) { f.feedId = MOVIE_FEED_ID; f.loadedKey = ""; }
      if (!f.defsLoaded && !f.defsLoading && !f.defsError) loadFeedDefinitions(false);
      if (!f.loading && !f.error && f.loadedKey !== MOVIE_FEED_ID) {
        queueMicrotask(() => loadFeedItems(MOVIE_FEED_ID, false));
      }
    } else {
      if (isMovieFeedId(f.feedId)) { f.feedId = "best_all_time"; f.loadedKey = ""; }
      queueMicrotask(() => ensureFeeds(false));
    }

    const feedBar = el("div", { class: "v6-segmented", role: "group", "aria-label": "Discovery feeds" });
    visibleFeedDefinitions(movie).forEach((definition) => {
      const active = f.feedId === definition.id;
      feedBar.append(el("button", {
        class: "v6-segmented__btn" + (active ? " is-active" : ""),
        type: "button", text: definition.title,
        "aria-pressed": active ? "true" : "false",
        onclick: () => selectFeed(definition.id),
      }));
    });
    const toolbar = el("div", { class: "v6-discover-toolbar" },
      feedBar,
      el("span", { style: "flex:1 1 auto" }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button",
        text: f.loading ? "Refreshing..." : "Refresh feed",
        disabled: f.loading,
        onclick: () => loadFeedItems(f.feedId, true),
      }),
      movie ? null : adultGateExitButton()
    );
    host.append(toolbar);

    const active = feedDefinition(f.feedId);
    const visibleItems = f.needsPreferences ? [] : f.items;
    const metaParts = [];
    if (visibleItems.length) metaParts.push(`${numberLabel(visibleItems.length)} ${visibleItems.length === 1 ? "item" : "items"}`);
    if (active && active.title) metaParts.push(active.title);
    const infoLines = [
      active && active.subtitle ? String(active.subtitle) : "",
      movie
        ? "Mainstream films curated by Rotten Tomatoes - Hollywood, Netflix, Prime Video, HBO."
        : "18+ · public catalog with automatic TorBox, NZB, and direct source checks.",
    ].filter(Boolean);
    const introBar = el("div", { class: "tmh-discover-metabar" },
      metaParts.length
        ? el("p", { class: "v6-discover-meta", text: metaParts.join(" \u00B7 ") })
        : el("span", { style: "flex:1 1 auto" }),
      foldableInfo("Info", infoLines)
    );
    renderCatalog(host, {
      emptyState,
      intro: introBar,
      error: f.defsError || f.error,
      errorTitle: f.defsError ? "The feed could not load" : "Feed failed to load",
      errorActions: [
        f.defsError
          ? el("button", { class: "v6-btn", type: "button", text: "Try again", onclick: () => loadFeedDefinitions(true) })
          : el("button", { class: "v6-btn", type: "button", text: "Try again", onclick: () => loadFeedItems(f.feedId, true) }),
      ],
      loading: f.loading,
      loadingText: "Loading public feed...",
      items: f.needsPreferences ? [] : f.items,
      empty: f.needsPreferences
        ? {
          title: "Preferences not available",
          body: f.message || "Watch or import adult videos into the Library so this feed can be personalised.",
          actions: [
            el("button", {
              class: "v6-btn v6-btn--primary", type: "button", text: "Open Adults Media Finder",
              onclick: () => switchDiscoverTab("finder"),
            }),
          ],
        }
        : {
          title: "No items",
          body: f.message || "The public catalog returned no results for this feed.",
          actions: [
            el("button", { class: "v6-btn", type: "button", text: "Try again", onclick: () => loadFeedItems(f.feedId, true) }),
          ],
        },
      message: f.needsPreferences ? "" : f.message,
      renderItem: (item) => feedCard(item),
      hasMore: Boolean(f.hasMore && f.items.length && !f.needsPreferences),
      moreLabel: "Load more",
      moreLoading: f.loading,
      onMore: () => loadFeedItems(f.feedId, false, true),
      providers: f.providers,
    });
  }

  function renderMovies(host) {
    // The movie search is a secondary tool on this tab: folded so the curated
    // sub-tabs, toolbar, and meta strip stay the only rows above the grid.
    const s = state.discover.feeds.movieSearch;
    const panel = el("details", {
      class: "v6-warning-fold v6-movie-search",
      open: Boolean(s.open),
      ontoggle: (e) => { s.open = e.target.open; },
    }, el("summary", { text: "Movie search" }));
    const body = el("div", { class: "v6-warning-fold__body" });
    panel.append(body);
    movieSearchPanel(body);
    host.append(panel);
    renderCuratedFeeds(host);
  }

  function curatedMain(mains, mainId) {
    return (mains || []).find((row) => row && row.id === mainId) || null;
  }

  function curatedSubDefinition(subId) {
    const c = state.discover.curated;
    for (const main of c.mains || []) {
      const sub = (main.subs || []).find((row) => row.id === subId);
      if (sub) return sub;
    }
    return null;
  }

  function curatedSubAdult(sub) {
    return Boolean(sub && (sub.gate === true || sub.category === "english_adult"));
  }

  function curatedApproved() {
    return Boolean(state.discover.adult.approved) || adultGateApproved();
  }

  function renderCuratedFeeds(host) {
    const c = state.discover.curated;
    if (!c.mainsLoaded && !c.mainsLoading && !c.mainsError) loadCuratedFeeds(false);

    const activeMain = curatedMain(c.mains, c.main);
    const activeSub = ((activeMain && activeMain.subs) || []).find((row) => row.id === c.sub) || ((activeMain && activeMain.subs) || [])[0];
    // Film Kurasi borrows the Film & Serial hierarchy: underlined main
    // categories, then one glass toolbar (segmented sub-categories + refresh
    // actions) and a muted meta strip. No duplicate page head.
    const section = el("section", { class: "v6-tool v6-tool--flush" });

    if (c.mainsError) {
      section.append(el("p", { class: "v6-panel__note", text: c.mainsError }));
      host.append(section);
      return;
    }
    if (!c.mains.length) {
      section.append(el("p", { class: "v6-panel__empty", text: "Loading curated list..." }));
      host.append(section);
      return;
    }

    // Main categories (General Movies / Sexiest Movies of all time) are
    // underlined sub-tabs, the same primitive as the channel tabs above.
    const mainTabs = el("nav", {
      class: "v6-channel-tabs v6-channel-tabs--sub", "aria-label": "Curated movie categories",
    });
    c.mains.forEach((main) => {
      const active = c.main === main.id;
      mainTabs.append(el("button", {
        class: "v6-channel-tab" + (active ? " is-active" : ""), type: "button",
        text: main.title, title: main.subtitle || "",
        "aria-current": active ? "page" : null,
        onclick: () => selectCuratedMain(main.id),
      }));
    });
    section.append(mainTabs);

    const subs = (activeMain && activeMain.subs) || [];
    const toolbar = el("div", { class: "v6-discover-toolbar" });
    if (subs.length) {
      const subBar = el("div", { class: "v6-segmented", role: "group", "aria-label": "Curated film sub-categories" });
      subs.forEach((sub) => {
        const active = c.sub === sub.id;
        subBar.append(el("button", {
          class: "v6-segmented__btn" + (active ? " is-active" : ""), type: "button",
          text: sub.title, title: `${sub.label} - ${sub.item_count || 0} films`,
          "aria-pressed": active ? "true" : "false",
          onclick: () => selectCuratedSub(sub.id),
        }));
      });
      toolbar.append(subBar);
    }
    toolbar.append(el("span", { style: "flex:1 1 auto" }));
    toolbar.append(el("button", {
      class: "v6-btn v6-btn--sm", type: "button",
      text: (c.loading || c.loadingMore) ? "Loading..." : "Refresh feed",
      disabled: c.loading || c.loadingMore || !c.sub,
      onclick: () => loadCuratedItems(c.sub, true),
    }));
    if (c.sub === "sexiest_porn_db" && activeSub && activeSub.crawl_complete) {
      toolbar.append(el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Enrich catalog metadata",
        disabled: c.loading || c.loadingMore,
        onclick: () => runTask("enrichFilmAdult", "Enrich film-adult"),
      }));
    }
    section.append(toolbar);

    if (activeSub) {
      const parts = [];
      const count = (c.serverPaged && c.resultTotal) ? c.resultTotal : activeSub.item_count;
      if (count) parts.push(`${numberLabel(count)} films`);
      if (c.serverPaged && c.resultPages > 1) parts.push(`page ${c.page}/${c.resultPages}`);
      // Source, crawl progress, errors and paging notes fold into one Info
      // disclosure so no explanatory line prints above the grid.
      const infoLines = [];
      if (activeSub.label) infoLines.push(`Source: ${activeSub.label}.`);
      if (activeSub.paged || activeSub.crawl_total_pages) {
        const cp = activeSub.crawl_page || 0;
        const ct = activeSub.crawl_total_pages || 0;
        if (ct) infoLines.push(`Crawl page ${cp}/${ct}${activeSub.crawl_complete ? " complete" : ""}.`);
      }
      if (activeSub.last_error) infoLines.push(String(activeSub.last_error));
      infoLines.push(c.serverPaged
        ? "The next page is read from the local catalog, with no new crawl."
        : "The next batch is fetched from the original source and stored permanently in the local catalog.");
      if (activeMain && activeMain.subtitle) infoLines.push(String(activeMain.subtitle));
      section.append(el("div", { class: "tmh-discover-metabar" },
        parts.length
          ? el("p", { class: "v6-discover-meta", text: parts.join(" \u00B7 ") })
          : el("span", { style: "flex:1 1 auto" }),
        foldableInfo(activeSub.last_error ? "Info (1 warning)" : "Info", infoLines)
      ));
    }

    // The adult curation (Sexiest Movies of all time) carries the same 18+ gate
    // as the adult tabs; the mainstream main chip stays open.
    if (activeSub && curatedSubAdult(activeSub) && !curatedApproved()) {
      section.append(adultGateNode("Curated films 18+"));
      host.append(section);
      return;
    }

    renderCatalog(section, {
      emptyState,
      error: c.error,
      errorTitle: "Curated feed failed to load",
      errorActions: [
        el("button", { class: "v6-btn", type: "button", text: "Try again", onclick: () => loadCuratedItems(c.sub, true) }),
      ],
      loading: c.loading,
      loadingText: "Loading films from curated sites...",
      filters: c.sub === "sexiest_porn_db" ? curatedFilterPanel(c) : null,
      items: c.items,
      empty: (() => {
        const hasFilters = curatedFiltersActive(c);
        return {
          title: hasFilters ? "No films match" : "No films",
          body: c.message || (hasFilters
            ? "Loosen the filters or reset them to see the full catalog."
            : "The curated source returned no films for this sub-category."),
          actions: [
            el("button", {
              class: "v6-btn", type: "button",
              text: hasFilters ? "Reset filters" : "Try again",
              onclick: () => (hasFilters ? curatedResetFilters(c) : loadCuratedItems(c.sub, true)),
            }),
          ],
        };
      })(),
      message: c.message,
      renderItem: (item) => feedCard(item),
      hasMore: Boolean(c.hasMore),
      moreLabel: c.serverPaged ? "Load next page" : "Load more films",
      moreLoadingText: "Loading the next batch...",
      moreLoading: c.loadingMore,
      onMore: () => loadCuratedItems(c.sub, false, true),
      providers: c.providers,
    });
    host.append(section);
  }

  function curatedSurfaceActive() {
    return state.view === "discover" && state.discover.tab === "movies";
  }

  function selectCuratedMain(mainId) {
    const c = state.discover.curated;
    if (c.main === mainId) return;
    c.main = mainId;
    c.items = [];
    c.loadedKey = "";
    c.error = "";
    c.message = "";
    const main = curatedMain(c.mains, mainId);
    const first = main && main.subs && main.subs.length ? main.subs[0].id : "";
    c.sub = first;
    if (first) loadCuratedItems(first, false);
    if (curatedSurfaceActive()) render();
  }

  const CURATED_FILTER_DEFAULTS = { q: "", yearFrom: "", yearTo: "", ratingMin: "", genre: "", genreMode: "or", director: "", cast: "", durationMin: "", durationMax: "", metadata: "all", sort: "rank" };

  function curatedFiltersActive(c) {
    const cf = (c && c.filters) || {};
    return !!(
      cf.q || cf.ratingMin || cf.yearFrom || cf.yearTo || cf.genre ||
      cf.director || cf.cast || cf.durationMin || cf.durationMax ||
      (cf.metadata && cf.metadata !== "all") ||
      (cf.sort && cf.sort !== "rank")
    );
  }

  function curatedResetFilters(c) {
    c.filters = { ...CURATED_FILTER_DEFAULTS };
    c.loadedKey = "";
    c.page = 1;
    loadCuratedItems(c.sub, false, false);
  }

  const CURATED_PRESETS = [
    { id: "critic", label: "Critic Picks", apply: { ratingMin: "7", metadata: "complete", sort: "rating_desc" } },
    { id: "gems", label: "Hidden Gems", apply: { ratingMin: "6", sort: "rating_desc" } },
    { id: "longform", label: "Long-form Cinema", apply: { durationMin: "3600", sort: "duration_desc" } },
    { id: "vintage", label: "Vintage Archive", apply: { yearTo: "1999", sort: "year_desc" } },
    { id: "fresh", label: "Fresh Discoveries", apply: { yearFrom: "2020", sort: "rating_desc" } },
    { id: "cleanup", label: "Database Cleanup", apply: { metadata: "incomplete", sort: "metadata_desc" } },
  ];

  function curatedFilterPanel(c) {
    if (!c.filters) c.filters = { ...CURATED_FILTER_DEFAULTS };
    const cf = c.filters;
    const applyFilters = () => { c.loadedKey = ""; c.page = 1; loadCuratedItems(c.sub, false, false); };
    const setPreset = (preset) => {
      c.filters = { ...CURATED_FILTER_DEFAULTS, ...preset.apply };
      applyFilters();
    };
    const field = (label, node) => el("div", { class: "v6-filter" }, el("span", { class: "v6-filter__label", text: label }), node);
    const bar = el("div", { class: "v6-curated-filterbar" });
    const presets = el("div", { class: "v6-chips v6-chips--static v6-curated-presets" },
      ...CURATED_PRESETS.map((preset) => {
        const matches = Object.keys(preset.apply).every((k) => cf[k] === preset.apply[k]);
        return el("button", {
          class: "v6-chip" + (matches ? " is-active" : ""),
          type: "button", text: preset.label,
          onclick: () => (matches ? curatedResetFilters(c) : setPreset(preset)),
        });
      }),
      el("button", { class: "v6-chip", type: "button", text: "Reset", onclick: () => curatedResetFilters(c) })
    );
    bar.append(presets);

    const panel = el("div", { class: "v6-filters v6-curated-filters" },
      field("Catalog search", el("input", { class: "v6-input", type: "search", placeholder: "Title, director, cast, genre", value: cf.q, oninput: (e) => { cf.q = e.target.value; }, onkeydown: (e) => { if (e.key === "Enter") applyFilters(); } })),
      field("Minimum rating", el("select", { class: "v6-select", value: cf.ratingMin, onchange: (e) => { cf.ratingMin = e.target.value; applyFilters(); } },
        el("option", { value: "", text: "All ratings" }), el("option", { value: "5", text: "Rating \u2265 5" }), el("option", { value: "6", text: "Rating \u2265 6" }), el("option", { value: "7", text: "Rating \u2265 7" }), el("option", { value: "8", text: "Rating \u2265 8" }), el("option", { value: "9", text: "Rating \u2265 9" }))),
      field("Year from", el("input", { class: "v6-input", type: "number", min: "1900", max: "2100", placeholder: "e.g. 1990", value: cf.yearFrom, onchange: (e) => { cf.yearFrom = e.target.value; applyFilters(); } })),
      field("Year to", el("input", { class: "v6-input", type: "number", min: "1900", max: "2100", placeholder: "e.g. 2026", value: cf.yearTo, onchange: (e) => { cf.yearTo = e.target.value; applyFilters(); } })),
      field("Genre", el("input", { class: "v6-input", type: "text", placeholder: "Separate with commas", value: cf.genre, onchange: (e) => { cf.genre = e.target.value; applyFilters(); } })),
      field("Genre mode", el("select", { class: "v6-select", value: cf.genreMode, onchange: (e) => { cf.genreMode = e.target.value; applyFilters(); } },
        el("option", { value: "or", text: "Either" }), el("option", { value: "and", text: "All" }))),
      field("Director", el("input", { class: "v6-input", type: "text", placeholder: "e.g. Michel Ricaud", value: cf.director, oninput: (e) => { cf.director = e.target.value; }, onkeydown: (e) => { if (e.key === "Enter") applyFilters(); } })),
      field("Cast", el("input", { class: "v6-input", type: "text", placeholder: "e.g. Rocco Siffredi", value: cf.cast, oninput: (e) => { cf.cast = e.target.value; }, onkeydown: (e) => { if (e.key === "Enter") applyFilters(); } })),
      field("Duration min (seconds)", el("input", { class: "v6-input", type: "number", min: "0", placeholder: "e.g. 3600", value: cf.durationMin, onchange: (e) => { cf.durationMin = e.target.value; applyFilters(); } })),
      field("Duration max (seconds)", el("input", { class: "v6-input", type: "number", min: "0", placeholder: "e.g. 7200", value: cf.durationMax, onchange: (e) => { cf.durationMax = e.target.value; applyFilters(); } })),
      field("Metadata", el("select", { class: "v6-select", value: cf.metadata, onchange: (e) => { cf.metadata = e.target.value; applyFilters(); } },
        el("option", { value: "all", text: "Any" }), el("option", { value: "complete", text: "Complete" }), el("option", { value: "incomplete", text: "Incomplete" }), el("option", { value: "poster", text: "Has cover" }), el("option", { value: "no_poster", text: "No cover" }))),
      field("Sort", el("select", { class: "v6-select", value: cf.sort, onchange: (e) => { cf.sort = e.target.value; applyFilters(); } },
        el("option", { value: "rank", text: "Catalog order" }), el("option", { value: "recommended", text: "Recommended (rating + metadata)" }), el("option", { value: "rating_desc", text: "Highest rating" }), el("option", { value: "rating_asc", text: "Lowest rating" }), el("option", { value: "year_desc", text: "Newest" }), el("option", { value: "year_asc", text: "Oldest" }), el("option", { value: "title_asc", text: "Title A-Z" }), el("option", { value: "title_desc", text: "Title Z-A" }), el("option", { value: "duration_desc", text: "Longest duration" }), el("option", { value: "duration_asc", text: "Shortest duration" }), el("option", { value: "added_desc", text: "Recently added" }), el("option", { value: "metadata_desc", text: "Most complete metadata" })))
    );
    bar.append(panel);

    const active = [];
    if (cf.q) active.push(`Search: ${cf.q}`);
    if (cf.ratingMin) active.push(`Rating \u2265 ${cf.ratingMin}`);
    if (cf.yearFrom) active.push(`From ${cf.yearFrom}`);
    if (cf.yearTo) active.push(`To ${cf.yearTo}`);
    if (cf.genre) active.push(`Genre: ${cf.genre} (${cf.genreMode === "and" ? "all" : "either"})`);
    if (cf.director) active.push(`Director: ${cf.director}`);
    if (cf.cast) active.push(`Cast: ${cf.cast}`);
    if (cf.durationMin) active.push(`Duration \u2265 ${cf.durationMin}s`);
    if (cf.durationMax) active.push(`Duration \u2264 ${cf.durationMax}s`);
    if (cf.metadata && cf.metadata !== "all") active.push(({
      complete: "Metadata complete", incomplete: "Metadata incomplete", poster: "Has cover", no_poster: "No cover",
    })[cf.metadata] || cf.metadata);
    if (cf.sort && cf.sort !== "rank") active.push(`Sort: ${({ rating_desc: "rating", rating_asc: "rating+", year_desc: "newest", year_asc: "oldest", title_asc: "title A-Z", title_desc: "title Z-A", duration_desc: "duration", duration_asc: "duration+", recommended: "recommended", added_desc: "new", metadata_desc: "metadata" })[cf.sort] || cf.sort}`);
    // Display standard: the dense filter form folds away by default; the
    // active filters stay visible as chips beside the Filters trigger.
    const fold = el("details", {
      class: "tmh-filter-fold",
      open: Boolean(c.filtersOpen),
      ontoggle: (e) => { c.filtersOpen = e.target.open; },
    },
      el("summary", { class: "tmh-filter-fold__trigger" },
        el("span", { text: "Filters" }),
        active.length ? el("span", { class: "tmh-filter-fold__count", text: String(active.length) }) : null,
        el("span", { class: "tmh-info-fold__chev", "aria-hidden": "true", text: "\u25BE" })
      ),
      el("div", { class: "tmh-filter-fold__body" }, bar)
    );
    return el("div", { class: "tmh-filter-wrap" },
      fold,
      active.length
        ? el("div", { class: "tmh-filter-active" }, ...active.map((label) => el("span", { class: "tmh-filter-active__chip", text: label })))
        : null
    );
  }

function selectCuratedSub(subId) {
    const c = state.discover.curated;
    if (c.sub === subId && c.loadedKey === subId) return;
    c.sub = subId;
    c.loadedKey = "";
    c.items = [];
    c.error = "";
    c.message = "";
    loadCuratedItems(subId, false);
  }

  async function loadCuratedFeeds(force) {
    const c = state.discover.curated;
    if (c.mainsLoading) return;
    if (c.mainsLoaded && !force) return;
    c.mainsLoading = true;
    c.mainsError = "";
    try {
      const data = await api("/api/curated/feeds");
      c.mains = Array.isArray(data.mains) ? data.mains : [];
      c.mainsLoaded = true;
      const main = curatedMain(c.mains, c.main) || c.mains[0];
      if (main) {
        c.main = main.id;
        const sub = (main.subs || []).find((row) => row.id === c.sub) || (main.subs || [])[0];
        c.sub = sub ? sub.id : "";
        if (c.sub) loadCuratedItems(c.sub, false);
      }
    } catch (err) {
      c.mainsError = err.message || "The curated list could not load.";
    } finally {
      c.mainsLoading = false;
      if (curatedSurfaceActive()) render();
    }
  }

  async function loadCuratedItems(subId, force, more) {
    const c = state.discover.curated;
    if (!subId) return;
    // Never fetch adult curation before the gate is confirmed.
    if (curatedSubAdult(curatedSubDefinition(subId)) && !curatedApproved()) {
      c.items = [];
      c.loadedKey = "";
      if (curatedSurfaceActive()) render();
      return;
    }
    if (more) {
      if (c.loading || c.loadingMore || !c.hasMore) return;
    } else if (c.loading && c.loadedKey === subId && !force) {
      return;
    }
    c.sub = subId;
    // Server-paged catalog results use ?page=; crawl batches keep ?more=1.
    const nextPage = more && c.serverPaged ? (c.page || 1) + 1 : 1;
    if (more) {
      c.loadingMore = true;
    } else {
      c.loading = true;
    }
    c.error = "";
    if (!more && (force || c.loadedKey !== subId)) {
      c.items = [];
      c.message = "";
    }
    if (curatedSurfaceActive()) render();
    try {
      const params = [];
      if (force) params.push("force=1");
      // D-21: one display holds 40 cards; the endpoint default is 48.
      params.push("per_page=40");
      if (more && !c.serverPaged) params.push("more=1");
      if (more && c.serverPaged) params.push(`page=${encodeURIComponent(nextPage)}`);
      const cf = c.filters || {};
      if (cf.q) params.push(`q=${encodeURIComponent(cf.q)}`);
      if (cf.yearFrom) params.push(`year_from=${encodeURIComponent(cf.yearFrom)}`);
      if (cf.yearTo) params.push(`year_to=${encodeURIComponent(cf.yearTo)}`);
      if (cf.ratingMin) params.push(`rating_min=${encodeURIComponent(cf.ratingMin)}`);
      if (cf.genre) params.push(`genre=${encodeURIComponent(cf.genre)}`);
      if (cf.genreMode) params.push(`genre_mode=${encodeURIComponent(cf.genreMode)}`);
      if (cf.durationMin) params.push(`duration_min=${encodeURIComponent(cf.durationMin)}`);
      if (cf.durationMax) params.push(`duration_max=${encodeURIComponent(cf.durationMax)}`);
      if (cf.director) params.push(`director=${encodeURIComponent(cf.director)}`);
      if (cf.cast) params.push(`cast=${encodeURIComponent(cf.cast)}`);
      if (cf.metadata && cf.metadata !== "all") params.push(`metadata=${encodeURIComponent(cf.metadata)}`);
      if (cf.sort && cf.sort !== "rank") params.push(`sort=${encodeURIComponent(cf.sort)}`);
      const qs = params.length ? `?${params.join("&")}` : "";
      const data = await api(`/api/curated/feeds/${encodeURIComponent(subId)}${qs}`, { method: "POST" });
      if (c.sub !== subId) return;
      const incoming = (Array.isArray(data.items) ? data.items : [])
        .map((row) => (row && typeof row === "object" ? { ...row, curated: true } : row));
      c.items = more ? c.items.concat(incoming) : incoming;
      c.providers = Array.isArray(data.providers) ? data.providers : [];
      c.message = String(data.message || "");
      c.builtAt = (data.cache_state && data.cache_state.built_at) || "";
      const res = data.result || {};
      c.page = res.page || nextPage;
      c.serverPaged = !!res.paginated;
      c.resultTotal = res.total || 0;
      c.resultPages = res.total_pages || 0;
      c.hasMore = !!data.has_more || (c.serverPaged && !!res.has_more);
      c.paged = !!((data.feed && data.feed.paged));
      c.crawl = data.crawl || { page: 0, total_pages: 0, complete: !c.hasMore };
      c.loadedKey = subId;
      // Refresh the stored counts for the sub-category label.
      const main = curatedMain(c.mains, c.main);
      const sub = main && (main.subs || []).find((row) => row.id === subId);
      if (sub) {
        sub.item_count = c.resultTotal || c.items.length;
        sub.crawl_page = c.crawl.page;
        sub.crawl_total_pages = c.crawl.total_pages;
        sub.crawl_complete = c.crawl.complete;
      }
    } catch (err) {
      if (c.sub !== subId) return;
      c.error = err.message || "The curated feed could not load.";
      if (!more) c.items = [];
    } finally {
      if (c.sub === subId) {
        c.loading = false;
        c.loadingMore = false;
      }
      if (curatedSurfaceActive()) render();
    }
  }

  function movieSearchPanel(host) {
    const s = state.discover.feeds.movieSearch;
    const section = el("section", { class: "v6-tool v6-tool--flush" });
    const search = discoverySearchCapsule({
      value: s.q,
      placeholder: "Movie title, e.g. Body Heat...",
      label: "Movie search keyword",
      submitText: s.loading ? "Searching..." : "Search films",
      disabled: s.loading,
      wide: true,
      onSearch: (q) => runMovieSearch(q),
    });
    const searchWarnings = (s.warnings || []).slice(0, 3)
      .filter(Boolean)
      .map((warn) => warn.message || String(warn));
    section.append(el("div", { class: "v6-discover-toolbar" },
      search.form,
      foldableInfo(searchWarnings.length ? `Info (${searchWarnings.length})` : "Info", [
        "Search Rotten Tomatoes, then check Cached TorBox, uncached torrents, and NZB per film.",
        ...searchWarnings,
      ])
    ));

    if (s.error) {
      section.append(el("p", { class: "v6-panel__note", text: s.error }));
    }
    if (s.loaded && !s.results.length && !s.error) {
      section.append(el("p", {
        class: "v6-panel__empty",
        text: s.message || "No results from Rotten Tomatoes.",
      }));
    }
    if (s.results.length) {
      const failedNote = providerNote(s.providers);
      if (failedNote) section.append(failedNote);
      const grid = el("div", { class: "v6-grid v6-grid--discovery" });
      s.results.forEach((row) => {
        grid.append(feedCard({
          ...row,
          feed: "movie_search",
          media_type: "movie",
          site_label: (row.sources || []).includes("tmdb") ? "TMDb" : "Rotten Tomatoes",
        }));
      });
      section.append(grid);
    }
    host.append(section);
  }

  async function runMovieSearch(query) {
    const s = state.discover.feeds.movieSearch;
    const q = String(query || "").trim();
    if (q.length < 2) {
      s.error = "The search keyword needs at least 2 characters.";
      render();
      return;
    }
    s.q = q;
    s.loading = true;
    s.error = "";
    s.message = "";
    render();
    try {
      const data = await api(`/api/movies/search?q=${encodeURIComponent(q)}`, { method: "POST" });
      // Reject a stale response if the user submitted a different query
      // before this one returned.
      if (s.q !== q) return;
      s.results = Array.isArray(data.results) ? data.results : [];
      s.providers = Array.isArray(data.providers) ? data.providers : [];
      s.warnings = Array.isArray(data.warnings) ? data.warnings : [];
      s.message = String(data.message || "");
      s.loaded = true;
    } catch (err) {
      if (s.q !== q) return;
      s.error = err.message || "Movie search failed.";
      s.results = [];
    } finally {
      s.loading = false;
      if (state.view === "discover" && state.discover.tab === "movies") render();
    }
  }

  // Covers from DNS-hijacked catalogue hosts are served through the local
  // poster proxy (the server resolves them via DoH + a pinned address), so an
  // ISP block page cannot black out the grid.

  // "Cari cover" sends only the fields the server needs; the resolver repeats
  // the documented fallback order and validates every candidate itself.
  function coverSearchFor(item, { adult = false, category = "" } = {}) {
    const payload = {
      title: item.title || item.name || "",
      year: item.year || null,
      category: category || item.category || "",
      jav_code: item.jav_code || item.code || item.external_id || "",
      site: item.site || item.provider || item.network || "",
      poster_url: item.poster_url || "",
      thumb: item.thumb || "",
      background_url: item.background_url || "",
      poster: item.poster && typeof item.poster === "object" ? item.poster : null,
      page_meta: item.page_meta || null,
      tpdb: item.tpdb || null,
      is_adult: adult ? 1 : 0,
    };
    return coverSearchNode(payload, {
      request: (data) => api("/api/discovery/cover/resolve", jsonBody({ item: data })),
    });
  }

  function feedCard(item) {
    const title = item.title || "Untitled";
    const isMovie = item.media_type === "movie";
    // Display standard: hover-reveal cover is reserved for adult content. A
    // general curated film shows its poster at rest like Movies & series.
    const revealCover = !isMovie || String(item.category || "").toLowerCase() === "english_adult";
    return videoCard(item, {
      title,
      fallbackText: title,
      initials,
      variant: "poster",
      cover: coverAttrs(coverUrlFrom(item)),
      badges: discoveryCardBadges(item),
      badgesClass: revealCover ? "v6-card__badges v6-card__badges--adult" : "v6-card__badges",
      cardClass: revealCover ? "v6-card v6-card--adult v6-card--hover-cover" : "v6-card",
      ariaLabel: `Check sources for ${title}`,
      titleAttr: `Check sources for ${title}`,
      onOpen: () => openFeedItem(item),
      bodyNodes: [
        // Curated films carry the full year | duration | age set; adult feeds
        // have no year and no per-item age rating, so their line is duration.
        discoveryFactLine([
          isMovie && item.year ? String(item.year) : "",
          durationLabel(item.duration_sec),
          item.age_rating ? String(item.age_rating) : "",
        ]),
      ],
    });
  }

  function feedDownloadMeta(item) {
    const isMovie = item.media_type === "movie";
    const category = item.category === "english_adult" ? "english_adult" : "general_movie";
    const base = {
      name: item.title || "Discovery Feed",
      description: item.overview || item.plot || (isMovie
        ? `Curated film: ${item.title || ""}${item.year ? ` (${item.year})` : ""}`.trim()
        : `Discovery Feed: ${item.site_label || item.provider || "public source"}`),
      poster: /^https:\/\//i.test(String(item.thumb || item.poster_url || ""))
        ? String(item.thumb || item.poster_url)
        : "",
      year: item.year || null,
      rating: Number(item.rating) || 0,
      genres: Array.isArray(item.genres) ? item.genres : [],
      tmdb_id: item.tmdb_id || null,
      external_id: item.id || "",
    };
    if (isMovie && category === "general_movie") {
      // A curated movie stays in the general_movie category; sending the adult
      // selector here would mis-file it into English Adult.
      return { ...base, _metadataSource: "reference", category: "general_movie" };
    }
    return { ...base, _roxxySource: "english_adult", _metadataSource: "adult_feed", category: "english_adult" };
  }

  function openFeedItem(item) {
    const box = el("div", { class: "v6-detail tmh-discover-detail tmh-discover-detail--ds" });
    const ctx = { alive: true };
    const modal = openModal(item.title || "Discovery Feed", box, () => { ctx.alive = false; });
    const meta = feedDownloadMeta(item);
    const isMovie = item.media_type === "movie";
    const poster = detailPoster({
      url: coverUrlFrom(item),
      title: item.title,
      initials,
    });
    const info = detailInfo([
      detailTagRow([
        el("span", { class: "v6-tag tmh-tag--cat", text: item.site_label || item.provider || (isMovie ? "Movie" : "Adult") }),
        isMovie && item.year ? el("span", { class: "v6-tag", text: String(item.year) }) : null,
        isMovie && Number(item.tomato_score) > 0 ? el("span", { class: "v6-tag tmh-tag--rating", text: `Tomat ${Number(item.tomato_score)}%` }) : null,
        Number(item.rating) > 0 ? el("span", { class: "v6-tag tmh-tag--rating", text: `★ ${Number(item.rating).toFixed(1)}` }) : null,
        item.views ? el("span", { class: "v6-tag", text: `${numberLabel(item.views)} views` }) : null,
        durationLabel(item.duration_sec) ? el("span", { class: "v6-tag", text: durationLabel(item.duration_sec) }) : null,
        discoveryBadgeNode(item, { showIcon: true }),
      ]),
      el("div", { class: "v6-inline tmh-discover-detail__actions" },
        coverSearchFor(item, { adult: !isMovie })
      ),
    ]);
    ctx.infoEl = info;
    ctx.actionsEl = info.querySelector(".tmh-discover-detail__actions");
    ctx.isMovie = isMovie;
    const sourceHost = el("div");
    sourceHost.append(detailSection("Send to TorBox Cloud", [
      el("p", {
        class: "v6-panel__note v6-inline",
        role: "status",
        "aria-live": "polite",
      },
        el("span", { class: "v6-spinner", "aria-hidden": "true" }),
        el("span", { text: "Analysing sources... Results appear per section as they arrive." })
      ),
    ], {
      actions: foldableInfo("Release info", [
        isMovie
          ? "When opened, TMH checks Cached TorBox, uncached torrents, and NZB; available cover and synopsis come from the reference source."
          : "When opened, TMH checks Cached TorBox, uncached torrents, NZB, and yt-dlp/aria2c sources from the original page.",
        "CACHED releases import instantly. UNCACHED can still be sent, but TorBox downloads first before importing to the Library.",
      ]),
    }));
    // Curated films get the local similar/next-to-watch panels. paintFeedItem
    // re-renders the sheet body, so it receives the host through ctx and keeps
    // the already painted recommendation sections in place.
    const recoHost = item.curated ? el("div", { class: "v6-recs" }) : null;
    if (recoHost) ctx.recoHost = recoHost;
    box.append(detailHead(poster, info), sourceHost, ...(recoHost ? [recoHost] : []));

    (async () => {
      try {
        const data = item.feed === "movie_search"
          ? await api("/api/movies/search/sources", jsonBody({
            tmdb_id: item.tmdb_id || 0,
            title: item.title || "",
            year: item.year || 0,
            nzb: true,
          }))
          : item.curated
            ? await api(`/api/curated/feeds/${encodeURIComponent(item.feed)}/${encodeURIComponent(item.id)}/sources`, { method: "POST" })
            : await api(`/api/adult/feeds/${encodeURIComponent(item.feed || state.discover.feeds.feedId)}/${encodeURIComponent(item.id)}/sources`, { method: "POST" });
        if (!ctx.alive) return;
        paintFeedItem(box, sourceHost, data, meta, ctx, modal);
      } catch (err) {
        if (!ctx.alive) return;
        sourceHost.replaceChildren(el("p", {
          class: "v6-panel__note",
          text: `Source check failed: ${err.message} Try again in a moment.`,
        }));
      }
    })();

    if (recoHost) loadFeedRecommendations(recoHost, item);
  }

  function feedRecommendationRow(row) {
    const title = String(row.title || "Untitled");
    const facts = [];
    if (row.year) facts.push(String(row.year));
    if (Number(row.rating) > 0) facts.push(`Rating ${Number(row.rating).toFixed(1)}`);
    if (row.watched) facts.push("Watched");
    else if (row.in_library) facts.push("In your Library");
    const reasons = Array.isArray(row.reasons) ? row.reasons.filter(Boolean) : [];
    const sub = [facts.join(" | "), reasons.join(" | ")].filter(Boolean).join(" | ");
    const score = Math.max(0, Math.min(100, Math.round(Number(row.score) || 0)));
    const button = el("button", { class: "v6-recs__row", type: "button" },
      el("span", { class: "v6-recs__main" },
        el("span", { class: "v6-recs__title", text: title }),
        sub ? el("span", { class: "v6-recs__sub", text: sub }) : null
      ),
      el("span", { class: "v6-recs__score", text: `${score}% match` })
    );
    button.addEventListener("click", () => openFeedItem({
      ...row,
      curated: true,
      feed: row.feed,
      id: row.id,
      media_type: "movie",
    }));
    return button;
  }

  function feedRecommendationSection(title, note, rows) {
    const list = (Array.isArray(rows) ? rows : []).map(feedRecommendationRow);
    if (!list.length) return null;
    return detailSection(title, [
      note ? el("p", { class: "v6-panel__note", text: note }) : null,
      el("div", { class: "v6-rowlist" }, ...list),
    ]);
  }

  async function loadFeedRecommendations(host, item) {
    const feed = encodeURIComponent(item.feed || "");
    const key = encodeURIComponent(item.id || "");
    if (!feed || !key) return;
    host.append(el("p", { class: "v6-panel__note", text: "Loading similar films and next-to-watch picks..." }));
    const empty = { items: [] };
    const [similar, next] = await Promise.all([
      api(`/api/curated/feeds/${feed}/${key}/similar?limit=6`).catch(() => empty),
      api(`/api/curated/feeds/${feed}/next-to-watch?limit=6`).catch(() => empty),
    ]);
    if (!host.isConnected) return;
    const seedId = String(item.id || "");
    const similarRows = (Array.isArray(similar.items) ? similar.items : [])
      .filter((row) => String(row.id || "") !== seedId);
    const nextRows = (Array.isArray(next.items) ? next.items : [])
      .filter((row) => String(row.id || "") !== seedId);
    const tasteSummary = next.taste && next.taste.summary ? String(next.taste.summary) : "";
    const sections = [
      feedRecommendationSection(
        "Similar films",
        "Ranked by shared genre, director, cast, year, and rating in the stored catalog.",
        similarRows
      ),
      feedRecommendationSection(
        "Next to watch",
        tasteSummary || "Unwatched films from the catalog, ordered by your local taste profile.",
        nextRows
      ),
    ].filter(Boolean);
    if (!sections.length) {
      host.replaceChildren(el("p", {
        class: "v6-panel__note",
        text: "Similar films and next-to-watch picks appear once the catalog has more unwatched titles.",
      }));
      return;
    }
    host.replaceChildren(...sections);
  }

  function paintFeedItem(host, sourceHost, data, meta, ctx, modal) {
    const availability = data.availability || {};
    const torrents = availability.torrents || {};
    const counts = availability.counts || {};
    const sections = [];

    if (data.media_type === "movie") {
      const posterUrl = /^https:\/\//i.test(coverUrlFrom(data)) ? coverUrlFrom(data) : "";
      const posterBox = host.querySelector(".v6-detail__poster");
      if (posterUrl && posterBox) {
        setDetailCover(posterBox, posterUrl, { removeFallback: true });
      }
    }

    // The list row may ship without a cover while source resolution returns one
    // (TMDB poster, provider thumb). Carry the resolved cover into the download
    // metadata, otherwise the modal shows a cover but the import hint and the
    // Library item lose it.
    const resolvedPoster = coverUrlFrom(data);
    if (/^https:\/\//i.test(resolvedPoster)) meta.poster = resolvedPoster;
    if (data.title) meta.name = data.title;
    if (data.year) meta.year = data.year;
    if (data.tmdb_id) meta.tmdb_id = data.tmdb_id;
    if (data.overview) meta.description = data.overview;
    if (Number(data.rating) > 0) meta.rating = Number(data.rating);
    if (Array.isArray(data.genres) && data.genres.length) meta.genres = data.genres;
    if (data.director) meta.director = data.director;
    if (Array.isArray(data.cast) && data.cast.length) meta.cast = data.cast;

    const linkNodes = (Array.isArray(data.links) ? data.links : [])
      .filter((row) => row && /^https?:\/\//i.test(String(row.url || "")))
      .slice(0, 4)
      .map((row) => el("a", {
        class: "v6-btn v6-btn--sm",
        href: String(row.url),
        target: "_blank",
        rel: "noopener noreferrer",
        text: String(row.label || "Open page"),
      }));
    if (/^https?:\/\//i.test(String(data.trailer_url || ""))) {
      linkNodes.push(el("a", {
        class: "v6-btn v6-btn--sm",
        href: String(data.trailer_url),
        target: "_blank",
        rel: "noopener noreferrer",
        text: `Trailer${data.trailer_name ? `: ${data.trailer_name}` : ""}`,
      }));
    }
    if (!linkNodes.length && data.original_url) {
      linkNodes.push(el("a", {
        class: "v6-btn v6-btn--sm",
        href: data.original_url,
        target: "_blank",
        rel: "noopener noreferrer",
        text: "Open original page",
      }));
    }

    const statusNotes = [];
    if (data.media_type === "movie") {
      if (ctx && ctx.infoEl && !ctx.heroEnriched) {
        ctx.heroEnriched = true;
        const credits = [];
        if (data.director) credits.push(`Director: ${data.director}`);
        if (data.cast && data.cast.length) credits.push(`Cast: ${data.cast.slice(0, 4).join(", ")}`);
        if (credits.length) {
          ctx.infoEl.insertBefore(el("p", { class: "v6-panel__note", text: credits.join(" · ") }), ctx.actionsEl || null);
        }
        if (data.overview) {
          const rawOv = String(data.overview || "").trim();
          const cleanOv = rawOv.length === 240 && !/[.!?…)"']$/.test(rawOv)
            ? `${rawOv.replace(/\s+\S*$/, "")}…`
            : rawOv;
          const longOv = cleanOv.length > 260;
          const ovP = el("p", {
            class: "tmh-discover-detail__synopsis" + (longOv ? " is-clamped" : ""),
            text: cleanOv,
          });
          let ovBlock = ovP;
          if (longOv) {
            const ovBtn = el("button", {
              type: "button",
              class: "tmh-synopsis-toggle",
              text: "Show full synopsis",
              "aria-expanded": "false",
              onclick: () => {
                const expanded = !ovP.classList.toggle("is-clamped");
                ovBtn.textContent = expanded ? "Show less" : "Show full synopsis";
                ovBtn.setAttribute("aria-expanded", String(expanded));
              },
            });
            ovBlock = el("div", { class: "tmh-discover-detail__story" }, ovP, ovBtn);
          }
          ctx.infoEl.insertBefore(ovBlock, ctx.actionsEl || null);
        }
      }
      const metadataStatus = data.metadata_status || {};
      if (metadataStatus.tmdb && !["ok", "not_used"].includes(metadataStatus.tmdb)) {
        statusNotes.push(el("p", {
          class: "v6-panel__note",
          text: metadataStatus.tmdb === "unconfigured"
            ? "TMDB API Key is not set; TMDB cover, synopsis, and trailer are not available."
            : "TMDB metadata was not found for this film; Rotten Tomatoes data is still used.",
        }));
      }
    }

    const canWebdl = canSendWebdl(data);
    const webdlButton = canWebdl ? el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Save to TorBox Cloud (WebDL)",
    }) : null;
    if (webdlButton) {
      webdlButton.addEventListener("click", () => {
        runAsyncAction(webdlButton, async () => {
          const request = downloadRequest("webdl", {
            sourceKey: "adult_feed",
            feedId: data.feed || state.discover.feeds.feedId,
            itemId: data.id,
            subtitles: Array.isArray(data.subtitles) ? data.subtitles : undefined,
            expectedFilename: data.expected_filename || undefined,
            seriesTitle: data.series_title || undefined,
            season: data.season,
            episode: data.episode,
          });
          const result = await api(request.endpoint, jsonBody(request.body));
          toast(result.message || "Link sent to TorBox WebDL.");
          modal.close();
        }, { busyText: "Sending..." }).catch((err) => toast(`Failed to send WebDL: ${err.message}`));
      });
    }
    if (ctx && ctx.actionsEl && (linkNodes.length || webdlButton)) {
      ctx.actionsEl.append(...linkNodes, ...(webdlButton ? [webdlButton] : []));
    }

    const cachedRows = (Array.isArray(torrents.cached) ? torrents.cached : []).slice(0, 25)
      .map((row) => ({ ...row, _source_kind: "torrent-cached" }));
    const uncachedRows = (Array.isArray(torrents.uncached) ? torrents.uncached : []).slice(0, 25)
      .map((row) => ({ ...row, _source_kind: "torrent-uncached" }));
    const unknownRows = (Array.isArray(torrents.unknown) ? torrents.unknown : []).slice(0, 15)
      .map((row) => ({ ...row, _source_kind: "torrent-unknown" }));
    const nzbRows = (Array.isArray(availability.nzb) ? availability.nzb : []).slice(0, 25)
      .map((row) => ({ ...row, _source_kind: "nzb" }));
    const streams = (Array.isArray(data.streams) ? data.streams : []).slice(0, 12)
      .map((stream) => ({
        ...stream,
        _source_kind: /yt[_-]?dl|aria/i.test(String(stream.route_hint || "")) ? "local" : "direct",
      }));
    const directRows = streams.filter((s) => s._source_kind === "direct");
    const localRows = streams.filter((s) => s._source_kind === "local");
    const uncachedAll = [...uncachedRows, ...unknownRows];

    if (availability.ok) {
      const dsCount = Number(counts.drunkenslug || 0);
      const otherCount = counts.nzb_other != null ? Number(counts.nzb_other || 0) : Number(counts.nzb || 0);
      statusNotes.push(el("p", {
        class: "v6-panel__note",
        text: `Cached: ${numberLabel(counts.cached || 0)} · Uncached: ${numberLabel(counts.uncached || 0)} · NZB: ${numberLabel(otherCount)}${dsCount ? ` · DrunkenSlug: ${numberLabel(dsCount)}` : ""}.`,
      }));
    } else if (availability.error) {
      statusNotes.push(el("p", {
        class: "v6-panel__note",
        text: `TorBox/NZB availability could not be checked yet: ${availability.error}`,
      }));
    }
    (data.stream_warnings || []).slice(0, 3).forEach((warn) => {
      if (!warn) return;
      statusNotes.push(el("p", { class: "v6-panel__note", text: warn.message || String(warn) }));
    });

    const totalFound = cachedRows.length + uncachedAll.length + nzbRows.length + directRows.length + localRows.length;
    const summaryText = totalFound
      ? `${numberLabel(cachedRows.length)} cached · ${numberLabel(totalFound)} releases found${unknownRows.length ? " · some cache statuses unknown" : ""}.`
      : "No download sources found from the available indexers.";
    const foldedMeta = statusNotes.length ? foldableInfo("Indexer status", statusNotes) : null;
    sections.push(el("div", { class: "tmh-release-bar" },
      el("p", { class: "v6-panel__note tmh-release-summary", text: summaryText }),
      foldedMeta
    ));

    const feedTabs = [];
    if (cachedRows.length) {
      feedTabs.push({
        id: "cached",
        label: "Cached TorBox",
        count: cachedRows.length,
        node: buildReleaseBucket(cachedRows, (row) => feedSourceRow(row, "cached", meta, modal)),
      });
    }
    if (uncachedAll.length) {
      feedTabs.push({
        id: "torrents",
        label: "Uncached torrents",
        count: uncachedAll.length,
        node: buildReleaseBucket(uncachedAll, (row) => feedSourceRow(
          row,
          row._source_kind === "torrent-unknown" ? "unknown" : "uncached",
          meta,
          modal
        )),
      });
    }
    if (nzbRows.length) {
      feedTabs.push({
        id: "nzb",
        label: "Usenet / NZB",
        count: nzbRows.length,
        node: buildReleaseBucket(nzbRows, (row) => feedSourceRow(row, "usenet", meta, modal)),
      });
    }
    if (directRows.length) {
      feedTabs.push({
        id: "direct",
        label: "Direct link",
        count: directRows.length,
        node: el("div", { class: "tmh-release-scroll" }, ...directRows.map((s) => feedStreamNode(s, meta))),
      });
    }
    if (localRows.length) {
      feedTabs.push({
        id: "local",
        label: "yt-dlp / aria2c",
        count: localRows.length,
        node: el("div", { class: "tmh-release-scroll" }, ...localRows.map((s) => feedStreamNode(s, meta))),
      });
    }
    const feedTabNode = feedTabs.length > 1
      ? sourceTabs(feedTabs, { ariaLabel: "Download sources", scroll: false })
      : (feedTabs[0] ? feedTabs[0].node : el("p", { class: "v6-panel__empty", text: "No cached torrents, uncached torrents, or NZB sources found for this title." }));
    if (feedTabNode) sections.push(feedTabNode);

    const releaseNotes = [
      ctx && ctx.isMovie
        ? "When opened, TMH checks Cached TorBox, uncached torrents, and NZB; available cover and synopsis come from the reference source."
        : "When opened, TMH checks Cached TorBox, uncached torrents, NZB, and yt-dlp/aria2c sources from the original page.",
      "CACHED releases import instantly. UNCACHED can still be sent, but TorBox downloads first before importing to the Library.",
      (data.auto_add && data.auto_add.note) || "Auto-add to the Library is active once the download finishes.",
    ];
    sourceHost.replaceChildren(
      detailSection("Send to TorBox Cloud", sections, {
        actions: foldableInfo("Release info", releaseNotes),
      })
    );
  }

  function feedSourceRow(row, kind, meta, modal) {
    const rawTitle = row.title || meta.name || "Release";
    const relMeta = {
      cached: kind === "cached" ? true : (kind === "unknown" ? null : false),
      kind: kind === "usenet" ? "usenet" : "torrent",
    };
    const parsed = parseReleaseMeta(rawTitle, relMeta);
    const button = el("button", {
      class: "v6-btn v6-btn--sm" + (kind === "cached" ? " v6-btn--primary" : ""),
      type: "button",
      text: kind === "usenet" ? "Send NZB" : (kind === "cached" ? "Add cached" : "Download TorBox"),
    });
    button.addEventListener("click", async (event) => {
      const metadata = {
        ...meta,
        ...(row.metadata && typeof row.metadata === "object" ? row.metadata : {}),
        name: meta.name || row.title || "Release",
      };
      try {
        await runAsyncAction(event.currentTarget, async () => {
          const request = downloadRequest(kind === "usenet" ? "usenet" : "torrent", {
            magnet: row.magnet,
            nzbIndexer: row.indexer,
            nzbItemId: row.nzb_item_id,
            cacheMode: kind === "cached" ? "cached" : "uncached",
            title: row.title || meta.name,
            category: row.category || meta.category || "english_adult",
            sourceKey: row.source_key || meta.source_key || "adult_feed",
            metadata,
            subtitles: Array.isArray(row.subtitles) ? row.subtitles : (Array.isArray(meta.subtitles) ? meta.subtitles : undefined),
            posterUrl: kind === "usenet" ? "" : (row.poster_url || row.poster || meta.poster),
            seriesTitle: row.series_title || meta.series_title || undefined,
          });
          const result = await api(request.endpoint, jsonBody(request.body));
          toast(result.message || "Sent to TorBox Cloud. Auto-import to the Library is running.");
          if (modal) modal.close();
        }, { busyText: "Sending..." });
      } catch (err) {
        const extra = err.data || {};
        const hint = extra.premium
          ? " The NZBFinder API key only works on premium accounts."
          : (extra.hint ? ` ${extra.hint}` : "");
        toast(`Failed to send: ${err.message}${hint}`);
      }
    });

    const sourceLabel = kind === "usenet"
      ? (row.indexer_label || row.indexer || "NZB")
      : (Array.isArray(row.sources) && row.sources.length ? row.sources.join(" + ") : (row.source || ""));
    const seedCount = row.seeders != null ? Number(row.seeders) : null;
    const sizeText = formatBytes(row.size_bytes || row.size || row.file_size);
    const factNodes = [];
    if (sourceLabel) factNodes.push(el("span", { class: "tmh-rel-fact tmh-rel-fact--src", text: sourceLabel }));
    if (seedCount != null && !Number.isNaN(seedCount)) {
      factNodes.push(el("span", {
        class: "tmh-rel-fact" + (seedCount >= 20 ? " tmh-rel-fact--healthy" : ""),
        text: `Seeds: ${numberLabel(seedCount)}`,
      }));
    }
    if (row.published) factNodes.push(el("span", { class: "tmh-rel-fact", text: String(row.published) }));
    if (sizeText) factNodes.push(el("span", { class: "tmh-rel-fact", text: sizeText }));

    const link = sourceLinkNode(row);
    return el("div", {
      class: "tmh-release-card" + (kind === "cached" ? " is-cached" : "") + (parsed.suspicious ? " is-suspicious" : ""),
      dataset: { res: parsed.resBucket, pack: parsed.packKind },
    },
      el("div", { class: "tmh-release-card__main" },
        el("div", { class: "tmh-release-card__badges" },
          ...parsed.badges.map((b) => el("span", { class: `tmh-rel-pill tmh-rel-pill--${b.tone}`, text: b.text }))
        ),
        el("div", { class: "tmh-release-card__title", text: parsed.displayTitle, title: rawTitle }),
        factNodes.length ? el("div", { class: "tmh-release-card__facts" }, ...factNodes) : null,
        link ? el("div", { class: "tmh-release-card__facts" }, link) : null
      ),
      el("div", { class: "tmh-release-card__actions" }, button)
    );
  }

  function feedStreamNode(stream, meta) {
    const tag = stream.route_hint === "yt_dlp_candidate" ? "yt-dlp" : "aria2c";
    const file = (stream.behaviorHints && stream.behaviorHints.filename) || stream.filename || "";
    const card = stream.source_card || stream;
    const sendStatus = el("p", { class: "v6-panel__note" });
    const sendButton = card.webdl_supported
      ? el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Send to TorBox" })
      : null;
    if (sendButton) {
      sendButton.addEventListener("click", async (event) => {
        try {
          await runAsyncAction(event.currentTarget, async () => {
            const request = downloadRequest("webdl_hoster", {
              url: card.original_url || stream.url,
              title: stream.name || meta.name || "Direct Link",
              sourceKey: stream.source_key || meta.source_key || "adult_feed",
              category: meta.category || "english_adult",
              metadata: stream.metadata && typeof stream.metadata === "object" ? stream.metadata : meta,
              subtitles: Array.isArray(stream.subtitles) ? stream.subtitles : (Array.isArray(meta.subtitles) ? meta.subtitles : undefined),
              posterUrl: stream.poster_url || stream.poster || meta.poster,
              seriesTitle: stream.series_title || meta.series_title || undefined,
            });
            const result = await api(request.endpoint, jsonBody(request.body));
            sendStatus.textContent = result.message || "Direct Link sent to TorBox. Progress is tracked in the download status.";
            sendButton.disabled = true;
            sendButton.textContent = "Sent";
          }, { busyText: "Sending..." });
        } catch (err) {
          sendStatus.textContent = `Failed to send to TorBox: ${err.message}`;
        }
      });
    }
    return el("div", { class: "v6-stream" },
      el("div", { class: "v6-stream__head" },
        el("p", { class: "v6-stream__name", text: stream.name || "Direct source" }),
        el("div", { class: "v6-tagrow" },
          stream.quality ? el("span", { class: "v6-tag", text: String(stream.quality) }) : null,
          el("span", { class: "v6-tag", text: tag })
        )
      ),
      file ? el("p", { class: "v6-stream__file", text: file }) : null,
      sourceFactsNode(stream, { bytesLabel: formatBytes, numberLabel }),
      sourceLinkNode(stream),
      el("p", { class: "v6-panel__note", text: capabilityNote(stream) }),
      el("div", { class: "v6-inline" }, sendButton),
      sendStatus,
      roxxyPlayerBar(stream, meta, [])
    );
  }

  /* Series rendering migrated to views/series-entry.js. */
  function renderSeries(host) {
    return renderSeriesView(host, seriesContext());
  }

  /* Playlists rendering migrated to views/playlists-entry.js. */
  function renderPlaylists(host) {
    return renderPlaylistsView(host, playlistsContext());
  }

  /* ------------------------------- Downloads ------------------------------ */

  function renderLiveDownloadMonitor() {
    let host = document.getElementById("tmh-live-dl-bar");
    const queue = Array.isArray(state.downloads && state.downloads.queue) ? state.downloads.queue : [];
    const activeJobs = queue.filter((j) => {
      const st = String(j && (j.status || j.download_state || j.state) || "").toLowerCase();
      return st && !["completed", "done", "imported", "failed", "error", "skipped"].includes(st);
    });
    const recent = state.downloads && state.downloads.liveRecent;
    const recentFresh = recent && (Date.now() - Number(recent.at || 0) < 25000);
    const activeTask = state.task && state.task.running ? state.task : null;
    const visible = state.view !== "downloads"
      && !state.downloads.liveDismissed
      && (state.downloads.liveSending || activeJobs.length > 0 || Boolean(activeTask) || recentFresh);
    if (!visible) {
      if (host) host.remove();
      return;
    }
    if (!host) {
      host = el("aside", { id: "tmh-live-dl-bar", class: "tmh-live-dl-bar", "aria-live": "polite" });
      document.body.append(host);
    }
    const rows = [];
    if (state.downloads.liveSending) {
      rows.push(el("div", { class: "tmh-live-dl-bar__row" },
        el("span", { class: "v6-spinner", "aria-hidden": "true" }),
        el("div", { class: "tmh-live-dl-bar__copy" },
          el("strong", { text: "Sending to TorBox / Downloader..." }),
          el("span", { class: "v6-panel__note", text: "Registering download job" })
        )
      ));
    }
    activeJobs.slice(0, 2).forEach((job) => {
      const rawPct = Number(job.progress ?? job.percent ?? job.percentage ?? 0);
      const pctVal = Number.isFinite(rawPct) ? Math.round(normalizeProgress(rawPct)) : 0;
      const stLabel = operationStatusLabel(job.status || job.download_state || "downloading");
      rows.push(el("div", { class: "tmh-live-dl-bar__row" },
        el("span", { class: "v6-spinner", "aria-hidden": "true" }),
        el("div", { class: "tmh-live-dl-bar__copy" },
          el("strong", { text: job.title || job.name || "Active download" }),
          el("span", { class: "v6-panel__note tmh-tabular", text: `${stLabel} · ${pctVal}%` }),
          progressBar(pctVal)
        )
      ));
    });
    if (!activeJobs.length && activeTask) {
      rows.push(el("div", { class: "tmh-live-dl-bar__row" },
        el("span", { class: "v6-spinner", "aria-hidden": "true" }),
        el("div", { class: "tmh-live-dl-bar__copy" },
          el("strong", { text: activeTask.label || activeTask.name || "Background import" }),
          el("span", { class: "v6-panel__note", text: activeTask.message || "Processing..." })
        )
      ));
    }
    if (!state.downloads.liveSending && !activeJobs.length && !activeTask && recentFresh) {
      rows.push(el("div", { class: "tmh-live-dl-bar__row" },
        el("span", { class: "v6-badge v6-badge--ok", text: "✓" }),
        el("div", { class: "tmh-live-dl-bar__copy" },
          el("strong", { text: recent.title || "Download queued" }),
          el("span", { class: "v6-panel__note", text: "Active in Downloads monitor" })
        )
      ));
    }
    host.replaceChildren(
      el("div", { class: "tmh-live-dl-bar__head" },
        el("span", { class: "tmh-live-dl-bar__title", text: "Download monitor" }),
        el("div", { class: "v6-inline" },
          el("button", {
            class: "v6-btn v6-btn--sm", type: "button", text: "Downloads ↗",
            onclick: () => { state.downloads.liveDismissed = true; renderLiveDownloadMonitor(); showView("downloads"); },
          }),
          el("button", {
            class: "v6-btn v6-btn--sm", type: "button", text: "×", "aria-label": "Hide monitor",
            onclick: () => { state.downloads.liveDismissed = true; renderLiveDownloadMonitor(); },
          })
        )
      ),
      ...rows
    );
  }

  async function loadDownloads() {
    const res = await loadDownloadsView({
      state, api, syncTaskChip, startTaskWatch, render,
      startDownloadsPoll, stopDownloadsPoll,
    });
    renderLiveDownloadMonitor();
    return res;
  }

  function triggerDownloadMonitor() {
    renderLiveDownloadMonitor();
    loadDownloads().then(() => {
      renderLiveDownloadMonitor();
      if (hasActiveDownloadsWork(state.downloads, state.task)) {
        startDownloadsPoll();
      }
    }).catch(() => {});
  }

  function startDownloadsPoll() {
    if (state.downloads.timer) return;
    state.downloads.timer = setInterval(async () => {
      if (!hasActiveDownloadsWork(state.downloads, state.task)) {
        stopDownloadsPoll();
        renderLiveDownloadMonitor();
        await refreshBootstrap(false);
        render();
        return;
      }
      if (document.hidden) return;
      loadDownloads();
    }, 5000);
  }

  function stopDownloadsPoll() {
    if (state.downloads.timer) {
      clearInterval(state.downloads.timer);
      state.downloads.timer = null;
    }
  }

  /* Downloads rendering migrated to views/downloads-entry.js. */
  function renderDownloads(host) {
    return renderDownloadsView(host, downloadsContext());
  }

  /* ----------------------------- Intelligence ----------------------------- */

  /* Intelligence rendering migrated to views/intelligence-entry.js. */
  function renderIntelligence(host) {
    return renderIntelligenceView(host, intelligenceContext());
  }

  /* -------------------------------- Stats --------------------------------- */

  function statTile(value, label, note) {
    return el("div", { class: "v6-stat" },
      el("span", { class: "v6-stat__value", text: String(value) }),
      el("span", { class: "v6-stat__label", text: label }),
      note ? el("span", { class: "v6-stat__note", text: note }) : null
    );
  }

  /* --------------------------- Dashboard helpers -------------------------- */
  // Halaman operasional (Unduhan, Intelligence, Pengaturan) memakai satu
  // layar: judul ringkas + tiga kolom yang masing-masing menggulir sendiri.

  function dashHead(title, sub, actions) {
    return el("div", { class: "v6-dash__head v6-page-header" },
      el("h1", { class: "v6-dash__title", text: title }),
      sub ? el("p", { class: "v6-dash__sub", text: sub }) : el("span", { style: "flex:1 1 auto" }),
      ...(actions || []).filter(Boolean)
    );
  }

  function dashGrid(...cols) {
    return el("div", { class: "v6-dash__grid" }, ...cols.filter(Boolean));
  }

  function dashCol(...children) {
    return el("div", { class: "v6-dash__col" }, ...children.filter(Boolean));
  }

  function dashWrap(...children) {
    return el("section", { class: "v6-dash" }, ...children.filter(Boolean));
  }

  function miniStat(value, label, note) {
    return el("div", { class: "v6-mini-stat" },
      el("span", { class: "v6-mini-stat__value", text: String(value) }),
      el("span", { class: "v6-mini-stat__label", text: label }),
      note ? el("span", { class: "v6-mini-stat__note", text: note }) : null
    );
  }

  function miniStats(...tiles) {
    return el("div", { class: "v6-mini-stats" }, ...tiles.filter(Boolean));
  }

  /* Stats rendering migrated to views/stats-entry.js. */
  function renderStats(host) {
    return renderStatsView(host, statsContext());
  }

  /* ------------------------------- Settings ------------------------------- */

  function applySettingsData(data) {
    const s = state.settings;
    const cfg = data.settings || {};
    const defaults = data.default_paths || {};
    s.data = data;
    s.player = ["vlc", "mpv", "custom"].includes(cfg.media_player) ? cfg.media_player : "vlc";
    s.playerPaths = {
      vlc: cfg.vlc_path || defaults.vlc || "",
      mpv: cfg.mpv_path || defaults.mpv || "",
      custom: cfg.custom_player_path || "",
    };
    s.customArgs = cfg.custom_player_args || "";
    let paths = [];
    try { paths = JSON.parse(cfg.local_scan_paths || "[]"); } catch (_) { paths = []; }
    s.localPaths = Array.isArray(paths) ? paths.join("\n") : "";
    s.indonesian = Boolean((data.subtitle_preferences || {}).indonesian_enabled);
    s.downloadDefault = data.default_download_path || "";
    // Empty means "use the server default"; keeping the raw value avoids
    // persisting a default path that may not exist yet on Docker/headless.
    s.downloadPath = cfg.local_download_path || cfg.roxxy_download_path || "";
    s.keyDrafts = { torbox: "", tpdb: "", nzbgeek: "", nzbfinder: "", newznab: "", prowlarr: "", opensubtitles: "", trakt: "" };
    s.indexerDrafts = {
      newznabUrl: cfg.newznab_url || "",
      prowlarrUrl: cfg.prowlarr_url || "",
    };
    s.tmdbDraft = "";
    s.error = "";
  }

  function addLocalScanPath(path) {
    if (!path) return;
    const s = state.settings;
    const lines = s.localPaths.split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
    if (lines.includes(path)) {
      toast("Folder already in the list.");
      return;
    }
    lines.push(path);
    s.localPaths = lines.join("\n");
    render();
    toast(`Folder added: ${path}`);
  }

  function openFsBrowser(mode, onPick) {
    const box = el("div");
    const pathLabel = el("p", { class: "v6-panel__note", text: "Loading..." });
    const listHost = el("div", { class: "v6-rowlist" });
    let currentPath = "";
    let selectButton = null;

    const pick = (path) => {
      if (!path) return;
      onPick(path);
      modal.close();
    };

    const load = async (path) => {
      listHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Loading..." }));
      try {
        const params = new URLSearchParams({
          mode: mode === "dir" ? "dir" : "file",
          path: path || "",
        });
        const data = await api(`/api/system/list-fs?${params.toString()}`);
        currentPath = data.current_path || "";
        pathLabel.textContent = currentPath || "Select a drive or folder.";
        const rows = [];
        if (data.parent_path) {
          rows.push(row("..", data.parent_path, el("button", {
            class: "v6-btn v6-btn--sm", type: "button", text: "Up",
            onclick: () => load(data.parent_path),
          })));
        }
        (Array.isArray(data.entries) ? data.entries : []).forEach((entry) => {
          rows.push(row(
            entry.name,
            entry.is_dir ? "Folder" : "File",
            entry.is_dir
              ? el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Open", onclick: () => load(entry.path) })
              : el("button", { class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Select", onclick: () => pick(entry.path) })
          ));
        });
        listHost.replaceChildren(...(rows.length
          ? rows
          : [el("p", { class: "v6-panel__empty", text: "No selectable entries in this folder." })]));
        if (selectButton) selectButton.disabled = !currentPath;
      } catch (err) {
        listHost.replaceChildren(el("p", { class: "v6-panel__empty", text: err.message }));
      }
    };

    selectButton = mode === "dir"
      ? el("button", { class: "v6-btn v6-btn--primary", type: "button", text: "Select this folder", onclick: () => pick(currentPath) })
      : null;
    const modal = openModal(
      mode === "dir" ? "Select a media folder" : "Select a player executable",
      el("div", null, pathLabel, selectButton ? el("div", { class: "v6-inline" }, selectButton) : null, listHost)
    );
    load("");
  }

  async function browsePlayerPath() {
    const s = state.settings;
    try {
      const data = await api("/api/system/browse-file", jsonBody({ title: `Select ${PLAYER_LABELS[s.player]} executable` }));
      if (data.path) {
        s.playerPaths[s.player] = data.path;
        render();
        toast("Player path selected");
      }
    } catch (err) {
      toast("System dialog unavailable; opening the server browser.");
      openFsBrowser("file", (path) => {
        s.playerPaths[s.player] = path;
        render();
        toast(`Player path selected: ${path}`);
      });
    }
  }

  async function browseLocalFolder() {
    try {
      const data = await api("/api/system/browse-folder", jsonBody({}));
      if (data.path) addLocalScanPath(data.path);
    } catch (err) {
      toast("System dialog unavailable; opening the server browser.");
      openFsBrowser("dir", (path) => addLocalScanPath(path));
    }
  }

  function settingsField(label, control, hint) {
    return el("label", { class: "v6-field" },
      el("span", { class: "v6-field__label", text: label }),
      control,
      hint ? el("span", { class: "v6-field__hint", text: hint }) : null
    );
  }

  /* Settings rendering migrated to views/settings-entry.js. */
  function renderSettings(host) {
    return renderSettingsView(host, settingsContext());
  }

  /* -------------------------------- Roxxy --------------------------------- */

  function roxxySourceInfo(key) {
    return state.roxxy.sources.find((item) => item.key === key)
      || { key, label: ROXXY_SOURCE_LABELS[key] || key, configured: false, catalog_count: 0 };
  }

  // Stays a named helper (Fase 13 E5): the Roxxy WebDL form reads it to send
  // an explicit Library `category`, not just a label. Deleting it would move
  // the mapping table into the click handler.
  function roxxyCategoryForSource(source) {
    return ROXXY_CATEGORY[String(source || "").toLowerCase()] || "";
  }

  function roxxyCatalogKey(catalog) {
    return sharedRoxxyCatalogKey(catalog);
  }

  function roxxyItemKey(item) {
    return `${item._roxxySource || ""}:${item._roxxyType || ""}:${item.id}`;
  }

  function roxxySourceNeedsGate(key) {
    return HOVER_REVEAL_ROXXY_SOURCES.has(key) && !adultGateApproved();
  }

  function roxxyActiveCatalogs() {
    const source = state.roxxy.source;
    return state.roxxy.catalogs.filter((catalog) => (catalog.source || "english_adult") === source);
  }

  function roxxyCatalogByKey(key) {
    return state.roxxy.catalogs.find((catalog) => roxxyCatalogKey(catalog) === key) || null;
  }

  function roxxyCatalogExtras(catalog) {
    const extra = catalog && catalog.extra;
    return Array.isArray(extra) ? extra : (extra ? [extra] : []);
  }

  function roxxyCatalogExtra(catalog, name) {
    return roxxyCatalogExtras(catalog).find((entry) => entry && entry.name === name) || null;
  }

  function roxxySupportsSearch(catalog) {
    return sharedRoxxySupportsSearch(catalog);
  }

  function roxxyGenreInfo(catalog) {
    const extra = roxxyCatalogExtra(catalog, "genre");
    const options = extra && Array.isArray(extra.options) ? extra.options.filter(Boolean) : [];
    return { options, required: Boolean(extra && extra.isRequired) };
  }

  function roxxyRequiredGenre(catalog) {
    return sharedRoxxyRequiredGenre(catalog);
  }

  function roxxyEnsureSelection() {
    const r = state.roxxy;
    const active = roxxyActiveCatalogs();
    if (!active.some((catalog) => roxxyCatalogKey(catalog) === r.catalogKey)) {
      r.catalogKey = active.length ? roxxyCatalogKey(active[0]) : "";
      r.genre = active.length ? roxxyRequiredGenre(active[0]) : "";
    } else if (!r.genre) {
      r.genre = roxxyRequiredGenre(roxxyCatalogByKey(r.catalogKey));
    }
    roxxyNormalizeGenre();
  }

  function roxxyNormalizeGenre() {
    const r = state.roxxy;
    const info = roxxyGenreInfo(roxxyCatalogByKey(r.catalogKey));
    if (info.required) {
      if (!info.options.includes(r.genre)) r.genre = info.options[0] || "";
    } else if (r.genre && !info.options.includes(r.genre)) {
      // A saved genre can belong to the previously selected catalog.
      r.genre = "";
    }
  }

  function restoreRoxxyUiState() {
    let saved = null;
    try {
      saved = JSON.parse(localStorage.getItem(ROXXY_UI_STATE_KEY) || "null");
    } catch (_) {
      saved = null;
    }
    if (!saved || typeof saved !== "object") return;
    const r = state.roxxy;
    if (typeof saved.source === "string") r.source = saved.source;
    if (typeof saved.catalogKey === "string") r.catalogKey = saved.catalogKey;
    if (typeof saved.genre === "string") r.genre = saved.genre;
    if (typeof saved.query === "string") r.query = saved.query;
    if (typeof saved.searchAll === "boolean") r.searchAll = saved.searchAll;
    if (ROXXY_SORTS.has(saved.sort)) r.sort = saved.sort;
  }

  function persistRoxxyUiState() {
    const r = state.roxxy;
    try {
      localStorage.setItem(ROXXY_UI_STATE_KEY, JSON.stringify({
        source: r.source,
        catalogKey: r.catalogKey,
        genre: r.genre,
        query: r.query,
        searchAll: r.searchAll,
        sort: r.sort,
      }));
    } catch (_) {
      // localStorage may be disabled; the view still works without persistence.
    }
  }

  function roxxyQuery(source) {
    return source ? `?source=${encodeURIComponent(source)}` : "";
  }

  function roxxyFileSizeBytes(item) {
    return sharedRoxxyFileSizeBytes(item);
  }

  function roxxyCardYear(item) {
    const match = String((item && (item.year || item.releaseInfo || item.released)) || "").match(/\b(?:19|20)\d{2}\b/);
    return match ? match[0] : "";
  }

  function roxxyCardReleaseTs(item) {
    const raw = String((item && (item.released || item.release_date || item.released_at || item.year || item.releaseInfo)) || "").trim();
    if (!raw) return 0;
    const parsed = Date.parse(raw.replace(" ", "T"));
    if (Number.isFinite(parsed)) return parsed;
    const year = raw.match(/\b(?:19|20)\d{2}\b/);
    return year ? Number(year[0]) : 0;
  }

  function roxxyCardRuntime(item) {
    const raw = String((item && (item.runtime || item.duration)) || "").trim();
    if (!raw) return "";
    const minutes = Number(raw);
    if (Number.isFinite(minutes) && minutes > 0) {
      if (minutes >= 60) return `${Math.floor(minutes / 60)}j ${minutes % 60 ? `${minutes % 60}m` : ""}`.trim();
      return `${minutes}m`;
    }
    return raw.slice(0, 24);
  }

  function roxxyCardRating(item) {
    const value = Number((item && (item.imdbRating || item.rating || item.vote_average)) || 0);
    return Number.isFinite(value) && value > 0 ? value.toFixed(1) : "";
  }

  function roxxySortedItems(items) {
    return sharedSortRoxxyItems(items, state.roxxy.sort);
  }

  function roxxyHistoryDate(value) {
    if (!value) return "";
    const date = new Date(String(value).replace(" ", "T"));
    return Number.isNaN(date.getTime())
      ? String(value)
      : date.toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
  }

  function roxxyHistoryReason(reason) {
    return removalReasonLabel(reason);
  }

  async function loadRoxxyManifest(force) {
    const r = state.roxxy;
    if (r.loading) return;
    r.loading = true;
    r.error = "";
    render();
    try {
      const data = await api("/api/roxxy/manifest");
      const manifest = normalizeRoxxyManifest(data, ROXXY_SOURCES);
      r.catalogs = manifest.catalogs;
      r.sources = manifest.sources.map((source) => Object.assign({}, source, {
        label: source.label || ROXXY_SOURCE_LABELS[source.key] || source.key,
      }));
      const selected = r.sources.find((source) => source.key === r.source && source.configured);
      if (!selected) {
        const first = r.sources.find((source) => source.configured);
        if (first) r.source = first.key;
      }
      roxxyEnsureSelection();
      r.loaded = true;
    } catch (err) {
      r.error = err.message;
      r.loaded = true;
    } finally {
      r.loading = false;
    }
    render();
    if (!state.roxxy.error && !roxxySourceNeedsGate(state.roxxy.source) && roxxyActiveCatalogs().length) {
      await loadRoxxyCatalog(true);
    }
  }

  function selectRoxxySource(key) {
    const r = state.roxxy;
    if (!r.sources.some((source) => source.key === key)) return;
    r.source = key;
    r.items = [];
    r.skip = 0;
    r.hasMore = false;
    r.searchState = null;
    r.error = "";
    r.requestId += 1;
    roxxyEnsureSelection();
    persistRoxxyUiState();
    if (!roxxySourceNeedsGate(key) && roxxySourceInfo(key).configured && roxxyActiveCatalogs().length) {
      loadRoxxyCatalog(true);
    } else {
      render();
    }
  }

  function selectRoxxyCatalog(key) {
    const r = state.roxxy;
    r.catalogKey = key;
    const catalog = roxxyCatalogByKey(key);
    r.genre = catalog ? roxxyRequiredGenre(catalog) : "";
    r.items = [];
    r.skip = 0;
    r.hasMore = false;
    r.searchState = null;
    r.error = "";
    r.requestId += 1;
    persistRoxxyUiState();
    if (catalog) loadRoxxyCatalog(true);
    else render();
  }

  function selectRoxxyGenre(value) {
    const r = state.roxxy;
    // GUI v2 leaves all-catalog search when a genre is picked; otherwise the
    // genre control looks active but the request ignores it.
    if (r.searchAll) r.searchAll = false;
    r.genre = value;
    r.items = [];
    r.skip = 0;
    r.hasMore = false;
    r.searchState = null;
    r.error = "";
    r.requestId += 1;
    persistRoxxyUiState();
    loadRoxxyCatalog(true);
  }

  function runRoxxySearch() {
    const r = state.roxxy;
    const input = document.getElementById("v6-roxxy-query");
    if (input) r.query = input.value.trim();
    if (r.query.length >= 2) recordRoxxySearch(r.query);
    r.items = [];
    r.skip = 0;
    r.hasMore = false;
    r.searchState = null;
    r.error = "";
    r.requestId += 1;
    persistRoxxyUiState();
    loadRoxxyCatalog(true);
  }

  function recordSearch(keyword, source) {
    const clean = String(keyword || "").trim().replace(/\s+/g, " ");
    if (clean.length < 2) return;
    fetch("/api/library-intelligence/searches", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ keyword: clean, source }),
    }).catch(() => {});
  }

  function recordRoxxySearch(keyword) {
    recordSearch(keyword, "roxxy");
  }

  function recordDiscoverSearch(keyword) {
    recordSearch(keyword, "discovery");
  }

  async function fetchRoxxyCatalog(catalog, skip, query, genre) {
    const params = new URLSearchParams();
    params.set("skip", String(skip));
    params.set("source", catalog.source || "english_adult");
    if (query && roxxySupportsSearch(catalog)) params.set("search", query);
    if (genre) params.set("genre", genre);
    const data = await api(`/api/roxxy/catalog/${encodeURIComponent(catalog.type)}/${encodeURIComponent(catalog.id)}?${params.toString()}`);
    return (Array.isArray(data.metas) ? data.metas : []).map((item) => Object.assign({}, item, {
      _roxxyType: catalog.type,
      _roxxySource: catalog.source || "english_adult",
      _roxxyCatalogId: String(catalog.id),
      _roxxyCatalogName: catalog.name || String(catalog.id),
    }));
  }

  async function loadRoxxyCatalog(reset) {
    const r = state.roxxy;
    if (r.pageLoading && !reset) return;
    if (roxxySourceNeedsGate(r.source)) {
      r.pageLoading = false;
      render();
      return;
    }
    const active = roxxyActiveCatalogs();
    if (!active.length) {
      r.pageLoading = false;
      render();
      return;
    }
    const allMode = Boolean(r.searchAll && r.query);
    if (!allMode && !r.catalogKey) {
      render();
      return;
    }
    if (reset) {
      r.items = [];
      r.skip = 0;
      r.hasMore = false;
      r.searchState = null;
    }
    const requestId = ++r.requestId;
    r.pageLoading = true;
    r.error = "";
    render();

    try {
      if (allMode) {
        const searchable = active.filter(roxxySupportsSearch);
        if (!searchable.length) {
          r.error = "This addon has no catalog with search support yet.";
          return;
        }
        if (!r.searchState) {
          r.searchState = {};
          searchable.forEach((catalog) => {
            r.searchState[roxxyCatalogKey(catalog)] = { skip: 0, exhausted: false, count: 0, error: "" };
          });
        }
        let failures = 0;
        const tasks = [];
        for (const catalog of searchable) {
          const status = r.searchState[roxxyCatalogKey(catalog)];
          if (!status || status.exhausted) continue;
          tasks.push((async () => {
            try {
              const items = await fetchRoxxyCatalog(
                catalog, status.skip, r.query, roxxyRequiredGenre(catalog),
              );
              if (requestId !== state.roxxy.requestId) return;
              const seen = new Set(state.roxxy.items.map(roxxyItemKey));
              const fresh = [];
              for (const item of items) {
                const key = roxxyItemKey(item);
                if (seen.has(key)) continue;
                seen.add(key);
                fresh.push(item);
                state.roxxy.items.push(item);
              }
              status.skip += items.length;
              status.count += fresh.length;
              status.error = "";
              status.exhausted = items.length < ROXXY_PAGE_SIZE
                || (items.length === ROXXY_PAGE_SIZE && fresh.length === 0);
            } catch (err) {
              if (requestId !== state.roxxy.requestId) return;
              // A slow or broken catalog must never hide the sources that did
              // answer, so each result is painted as soon as it arrives.
              status.error = err.message || "no response";
              status.exhausted = true;
              failures += 1;
            } finally {
              if (requestId === state.roxxy.requestId) render();
            }
          })());
        }
        await Promise.all(tasks);
        if (requestId !== r.requestId) return;
        if (failures) {
          r.error = `${failures} catalogs failed to load; results from other catalogs are still shown.`;
        }
        r.hasMore = Object.values(r.searchState || {}).some((status) => !status.exhausted);
      } else {
        const catalog = roxxyCatalogByKey(r.catalogKey);
        if (!catalog) return;
        const items = await fetchRoxxyCatalog(catalog, r.skip, r.query, r.genre);
        if (requestId !== r.requestId) return;
        r.items = reset ? items : r.items.concat(items);
        r.skip += items.length;
        r.hasMore = items.length === ROXXY_PAGE_SIZE;
      }
    } catch (err) {
      if (requestId === r.requestId) r.error = err.message;
    } finally {
      if (requestId === r.requestId) {
        r.pageLoading = false;
        render();
      }
    }
  }

  function roxxyFacts(item) {
    const episodes = Array.isArray(item.videos) ? item.videos.length : Number(item.episodes || 0);
    return [
      roxxyCardYear(item),
      roxxyCardRuntime(item),
      roxxyCardRating(item) ? `★ ${roxxyCardRating(item)}` : "",
      roxxyFileSizeBytes(item) ? formatBytes(roxxyFileSizeBytes(item)) : "",
      episodes > 0 ? `${episodes} episode` : "",
    ].filter(Boolean);
  }

  function roxxySynopsis(item, limit) {
    const text = String(item.description || item.plot || "").replace(/\s+/g, " ").trim();
    if (!text) return "";
    if (text.length <= limit) return text;
    const clipped = text.slice(0, limit + 1);
    const boundary = clipped.lastIndexOf(" ");
    return `${clipped.slice(0, boundary > limit * 0.65 ? boundary : limit).trimEnd()}…`;
  }

  function roxxyGridKeydown(event) {
    if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"].includes(event.key)) return;
    const card = event.target && event.target.closest ? event.target.closest(".v6-poster-card") : null;
    if (!card) return;
    const grid = card.parentElement;
    if (!grid) return;
    const cards = Array.from(grid.children).filter((node) => node.classList.contains("v6-poster-card"));
    if (cards.length < 2) return;
    const index = cards.indexOf(card);
    if (index < 0) return;
    // Group cards by their rendered row so arrows follow the responsive grid.
    const rows = [];
    cards.forEach((node) => {
      const top = Math.round(node.getBoundingClientRect().top);
      let row = rows[rows.length - 1];
      if (!row || row.top !== top) {
        row = { top, nodes: [] };
        rows.push(row);
      }
      row.nodes.push(node);
    });
    const rowIndex = rows.findIndex((row) => row.nodes.includes(card));
    if (rowIndex < 0) return;
    const column = rows[rowIndex].nodes.indexOf(card);
    let target = null;
    if (event.key === "Home") target = cards[0];
    else if (event.key === "End") target = cards[cards.length - 1];
    else if (event.key === "ArrowLeft") target = rows[rowIndex].nodes[Math.max(0, column - 1)];
    else if (event.key === "ArrowRight") target = rows[rowIndex].nodes[Math.min(rows[rowIndex].nodes.length - 1, column + 1)];
    else if (event.key === "ArrowUp" && rowIndex > 0) {
      target = rows[rowIndex - 1].nodes[Math.min(column, rows[rowIndex - 1].nodes.length - 1)];
    } else if (event.key === "ArrowDown" && rowIndex < rows.length - 1) {
      target = rows[rowIndex + 1].nodes[Math.min(column, rows[rowIndex + 1].nodes.length - 1)];
    }
    if (!target || target === card) return;
    event.preventDefault();
    target.focus();
    if (typeof target.scrollIntoView === "function") {
      target.scrollIntoView({ block: "nearest", inline: "nearest" });
    }
  }

  function roxxyPosterCard(item, index) {
    const title = item.name || "Untitled";
    const sourceKey = String(item._roxxySource || state.roxxy.source || "english_adult").toLowerCase();
    const sourceLabel = item._roxxyCatalogName || ROXXY_SOURCE_LABELS[sourceKey] || sourceKey;
    const poster = /^https:\/\//i.test(String(item.poster || "")) ? String(item.poster) : "";
    const facts = roxxyFacts(item);
    const genres = Array.isArray(item.genres) ? item.genres.filter(Boolean).slice(0, 2).join(" · ") : "";
    const synopsis = roxxySynopsis(item, 190);
    const history = item.was_library_match || {};
    const historyDate = roxxyHistoryDate(history.deleted_at);
    const historyTitle = `${roxxyHistoryReason(history.delete_reason)}${historyDate ? ` · ${historyDate}` : ""}`;

    const media = el("div", { class: "v6-poster-card__media" }, fallbackNode(title, initials));
    const img = coverImage(coverAttrs(poster));
    if (img) media.append(img);

    const badges = el("div", { class: "v6-poster-card__badges" },
      el("span", { class: "v6-badge", text: item.jav_code || item.id || "Video" }),
      el("span", { class: "v6-badge v6-poster-card__source", text: sourceLabel })
    );
    badges.append(libraryStatusNode(item, { baseClass: "v6-badge", className: "v6-poster-card__library" }));
    media.append(
      badges,
      el("div", { class: "v6-poster-card__play", "aria-hidden": "true" }),
      el("div", { class: "v6-poster-card__titlewrap" },
        el("span", { class: "v6-poster-card__title", text: title })
      )
    );

    const body = el("div", { class: "v6-poster-card__body" },
      facts.length
        ? el("div", { class: "v6-poster-card__facts" }, ...facts.map((fact) => el("span", {
          class: "v6-poster-card__fact" + (fact.startsWith("★") ? " is-rating" : ""),
          text: fact,
        })))
        : null,
      genres ? el("span", { class: "v6-poster-card__genres", text: genres }) : null,
      el("span", { class: "v6-poster-card__synopsis", text: synopsis || "Click to view metadata and video sources." })
    );

    const revealCover = HOVER_REVEAL_ROXXY_SOURCES.has(sourceKey);
    return el("button", {
      class: "v6-poster-card" + (revealCover ? "" : " v6-poster-card--cover-static"),
      type: "button",
      "aria-label": `Open details for ${title}`,
      title: `Open ${title}`,
      onclick: () => openRoxxyMeta(item, index),
    }, media, body);
  }

  function roxxyLibraryBadge(meta) {
    const inLibrary = Boolean(meta.in_library);
    const matched = inLibrary ? (meta.library_match || {}) : {};
    const wasMatched = !inLibrary && meta.was_in_library ? (meta.was_library_match || {}) : {};
    return libraryStatusNode(meta, {
      baseClass: "v6-tag",
      count: Number(meta.library_count || 0),
      reason: wasMatched.delete_reason,
      title: inLibrary ? (matched.title || matched.file_name || "") : "",
    });
  }

  function roxxyDownloadMeta(meta, episode) {
    return sharedRoxxyDownloadMeta(meta, episode);
  }

  function roxxyPlayableSubtitles(subtitles) {
    return sharedRoxxyPlayableSubtitles(subtitles);
  }

  let hlsScriptPromise = null;

  function playbackUrlShape(raw) {
    return sharedPlaybackUrlShape(raw);
  }

  function playbackKind(result, stream) {
    return sharedPlaybackKind(result, stream);
  }

  function ensureHlsLibrary() {
    if (window.Hls) return Promise.resolve(window.Hls);
    if (!hlsScriptPromise) {
      hlsScriptPromise = new Promise((resolve, reject) => {
        const script = document.createElement("script");
        script.src = "/static/ui/vendor/hls.min.js";
        script.async = true;
        script.onload = () => {
          if (window.Hls) resolve(window.Hls);
          else reject(new Error("The hls.js asset did not load its library."));
        };
        script.onerror = () => {
          hlsScriptPromise = null;
          reject(new Error("The hls.js asset failed to load."));
        };
        document.head.append(script);
      });
    }
    return hlsScriptPromise;
  }

  function openRoxxyWebPlayer(result, fallbackTitle, stream) {
    const title = result.title || fallbackTitle || "Roxxy";
    const video = el("video", {
      class: "v6-player-video",
      controls: true,
      autoplay: true,
      playsinline: true,
      "aria-label": `Web player ${title}`,
    });
    const tracks = Array.isArray(result.subtitles)
      ? result.subtitles.filter((track) => track && track.src)
      : [];
    tracks.forEach((track, index) => {
      video.append(el("track", {
        kind: "subtitles",
        srclang: String(track.language || ""),
        label: String(track.label || track.language || `Subtitle ${index + 1}`),
        src: track.src,
        default: index === 0,
      }));
    });
    const kind = playbackKind(result, stream);
    const hlsPreferred = Boolean(result.url) && (kind === "hls" || kind === "unknown");
    const nativeHls = Boolean(video.canPlayType("application/vnd.apple.mpegurl"));
    let hls = null;
    const subtitleSelect = tracks.length
      ? el("select", {
        class: "v6-input",
        "aria-label": "Choose a web player subtitle",
      },
      el("option", { value: "", text: "No subtitle" }),
      ...tracks.map((track, index) => el("option", {
        value: String(index),
        text: track.label || track.language || `Subtitle ${index + 1}`,
      })))
      : null;
    if (subtitleSelect) subtitleSelect.value = "0";
    const applySubtitle = () => {
      const list = video.textTracks || [];
      for (let index = 0; index < list.length; index += 1) {
        const active = Boolean(subtitleSelect) && subtitleSelect.value === String(index);
        list[index].mode = active ? "showing" : "disabled";
      }
    };
    if (subtitleSelect) {
      subtitleSelect.addEventListener("change", applySubtitle);
      video.addEventListener("loadedmetadata", applySubtitle, { once: true });
      video.addEventListener("loadeddata", applySubtitle, { once: true });
    }
    const playNote = el("p", {
      class: "v6-panel__note",
      text: hlsPreferred
        ? (kind === "hls"
          ? "HLS stream detected; preparing hls.js for the browser."
          : "Stream type unknown; trying hls.js first.")
        : "",
    });
    const note = el("p", {
      class: "v6-panel__note",
      text: "Subtitles are proxied and converted to WebVTT by the server. If the browser does not support MKV/HEVC codecs or HLS, use the VLC/MPV buttons on the source card.",
    });
    const body = el("div", { class: "v6-player" },
      video,
      subtitleSelect
        ? el("div", { class: "v6-player__controls" },
          el("span", { class: "v6-panel__note", text: "Subtitle" }),
          subtitleSelect)
        : null,
      playNote,
      note
    );
    const modal = openModal(title, body, () => {
      if (hls) {
        try { hls.destroy(); } catch (_) { /* HLS instance may already be detached */ }
        hls = null;
      }
      try { video.pause(); } catch (_) { /* player may already be detached */ }
      video.removeAttribute("src");
      try { video.load(); } catch (_) { /* ignore teardown failures */ }
    });
    if (subtitleSelect) applySubtitle();
    const playNative = (message) => {
      if (hls) {
        try { hls.destroy(); } catch (_) { /* HLS instance may already be detached */ }
        hls = null;
      }
      video.src = result.url;
      try { video.load(); } catch (_) { /* loaded by play() when supported */ }
      const playing = video.play();
      if (playing && typeof playing.catch === "function") playing.catch(() => {});
      if (message) playNote.textContent = message;
    };
    if (hlsPreferred) {
      ensureHlsLibrary()
        .then((Hls) => {
          if (!Hls || typeof Hls.isSupported !== "function" || !Hls.isSupported()) {
            if (kind === "unknown" || nativeHls) {
              playNative("hls.js is not supported by the browser; trying the native player.");
              return;
            }
            throw new Error("this browser does not support Media Source Extensions.");
          }
          let manifestParsed = false;
          let fellBack = false;
          hls = new Hls({ enableWorker: true });
          hls.on(Hls.Events.ERROR, (_event, data) => {
            if (!data || !data.fatal) return;
            if (kind === "unknown" && !manifestParsed && !fellBack) {
              fellBack = true;
              playNative("This source is not an HLS manifest; switching to the native video player.");
              return;
            }
            playNote.textContent = "HLS failed to play in the browser. Use VLC/MPV or download from the source card.";
            toast("HLS failed to play in the browser. Try VLC/MPV.");
          });
          hls.on(Hls.Events.MANIFEST_PARSED, () => {
            manifestParsed = true;
            const playing = video.play();
            if (playing && typeof playing.catch === "function") playing.catch(() => {});
          });
          hls.loadSource(result.url);
          hls.attachMedia(video);
          playNote.textContent = "HLS stream is playing through hls.js.";
        })
        .catch((err) => {
          if (kind === "unknown") {
            playNative(`HLS unavailable (${err.message}); switching to the native player.`);
            return;
          }
          playNote.textContent = `HLS could not play in the browser: ${err.message} Use VLC/MPV or download locally.`;
        });
    } else if (result.url) {
      playNative("");
    }
    return modal;
  }

  async function launchRoxxyPlayer(stream, mode, downloadMeta, subtitles, subtitleLang, status, allowFallback) {
    const url = String((stream && stream.url) || "").trim();
    if (!/^https?:\/\//i.test(url)) {
      if (status) status.textContent = "This source is not a direct player URL.";
      return;
    }
    const title = (downloadMeta && downloadMeta.name) || (stream && stream.name) || "Feed Video";
    if (status) status.textContent = `Preparing the ${String(mode).toUpperCase()} player...`;
    // Indo-site CDNs send no CORS headers, so the inline player must read the
    // same-origin proxy. VLC/MPV fetch the CDN directly and need no proxy.
    const proxyUrl = String((stream && stream.proxy_url) || "").trim();
    if (mode === "web" && proxyUrl) {
      // Detect from the full stream card: the proxy string hides the real
      // target, so the is_hls flag and the original URL decide the kind.
      const kind = playbackKind(null, stream);
      openRoxxyWebPlayer({
        ok: true,
        mode: "web",
        url: proxyUrl,
        is_hls: kind === "hls" ? true : (kind === "progressive" ? false : null),
        title,
        subtitles: [],
      }, title, stream);
      if (status) status.textContent = "";
      return;
    }
    try {
      const result = await api("/api/roxxy/player/play", jsonBody({
        mode,
        url,
        title,
        subtitles: roxxyPlayableSubtitles(subtitles),
        subtitle_lang: subtitleLang || "",
      }));
      if (mode === "web") {
        openRoxxyWebPlayer(result, title, stream);
        if (status) status.textContent = "";
      } else if (status) {
        status.textContent = result.message || "Player opened.";
      }
    } catch (err) {
      // VLC/MPV may be missing or blocked while the browser player still
      // works, so fall back once instead of stopping at an error message.
      if (mode !== "web" && allowFallback !== false) {
        if (status) status.textContent = `${String(mode).toUpperCase()} player failed (${err.message}). Switching to the web player...`;
        toast(`${String(mode).toUpperCase()} player failed; trying the web player.`);
        return launchRoxxyPlayer(stream, "web", downloadMeta, subtitles, subtitleLang, status, false);
      }
      if (status) status.textContent = `Player failed: ${err.message} Use a local download or try another source.`;
      toast(`Player failed: ${err.message}`);
    }
  }

  function roxxyPlayerBar(stream, downloadMeta, subtitles) {
    const wrapper = el("div", { class: "v6-roxxy-player-wrap" });
    const url = String((stream && stream.url) || "").trim();
    if (!/^https?:\/\//i.test(url)) {
      wrapper.append(el("span", {
        class: "v6-panel__note",
        text: "Direct play is not available for this source; use the download route.",
      }));
      return wrapper;
    }
    const tracks = roxxyPlayableSubtitles(subtitles);
    const subtitleSelect = tracks.length
      ? el("select", {
        class: "v6-input v6-roxxy-player__select",
        "aria-label": "Subtitle for the player",
      },
      el("option", { value: "", text: "Automatic subtitle" }),
      ...tracks.map((track) => el("option", {
        value: track.lang,
        text: track.label || track.lang,
      })))
      : null;
    const status = el("p", { class: "v6-roxxy-player__status" });
    const buttons = [
      el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "▶ Web", title: "Play in the web player with subtitles" }),
      el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "VLC", title: "Open in VLC" }),
      el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "MPV", title: "Open in MPV" }),
    ];
    let busy = false;
    const run = async (mode, trigger) => {
      if (busy) return;
      busy = true;
      buttons.forEach((button) => { button.disabled = true; });
      try {
        await runAsyncAction(trigger, () => launchRoxxyPlayer(
          stream,
          mode,
          downloadMeta,
          subtitles,
          subtitleSelect ? subtitleSelect.value : "",
          status,
        ), { busyText: mode === "web" ? "Opening..." : `Running ${mode.toUpperCase()}...` });
      } finally {
        busy = false;
        buttons.forEach((button) => { if (button.isConnected) button.disabled = false; });
      }
    };
    buttons[0].addEventListener("click", (event) => run("web", event.currentTarget));
    buttons[1].addEventListener("click", (event) => run("vlc", event.currentTarget));
    buttons[2].addEventListener("click", (event) => run("mpv", event.currentTarget));
    wrapper.append(
      el("div", { class: "v6-roxxy-player" }, ...buttons, subtitleSelect || null),
      status
    );
    return wrapper;
  }

  function roxxyStreamSection(streams, subtitles, streamError, downloadMeta, ctx, label) {
    const nodes = [adultStreamSection(streams, [], streamError, downloadMeta, ctx, subtitles, subtitles)];
    const names = (Array.isArray(subtitles) ? subtitles : [])
      .map((entry) => entry.lang || entry.langName || "")
      .filter(Boolean);
    if (names.length) {
      nodes.push(el("p", {
        class: "v6-panel__note",
        text: `Subtitle ${label ? `${label}: ` : ""}${names.join(", ")}`,
      }));
    }
    return nodes;
  }

  function roxxySeriesPanel(meta, ctx, loadStreams) {
    const series = meta.series;
    const panel = el("section", { class: "v6-tool" });
    const title = el("div", { class: "v6-inline" },
      el("h3", { class: "v6-tool__title", text: `Episodes (${numberLabel(series.episode_count || 0)})` }),
      Number(series.library_count || 0) > 0
        ? el("span", { class: "v6-panel__note", text: `${numberLabel(series.library_count)} in Library` })
        : null
    );
    let activeEpisode = null;
    let activeSeason = null;
    const episodeList = el("div", { class: "v6-episode-list" });
    const seasonPicker = el("label", { class: "v6-filter" },
      el("span", { class: "v6-filter__label", text: "Season" }),
      el("select", { class: "v6-input", "aria-label": "Episode season" })
    );
    const seasonSelect = seasonPicker.querySelector("select");
    const seasonInfo = meta.series.seasons || [];
    seasonSelect.replaceChildren(...seasonInfo.map((group) => el("option", {
      value: String(group.season),
      text: seasonInfo.length > 1 ? `Season ${group.season}` : (meta.name || "Season 1"),
    })));
    const current = el("p", { class: "v6-panel__note" });

    const paintEpisodes = (group) => {
      activeSeason = group;
      seasonSelect.value = String(group.season);
      episodeList.replaceChildren(...group.episodes.map((episode) => {
        const button = el("button", {
          class: "v6-episode" + (activeEpisode && activeEpisode.id === episode.id ? " is-active" : ""),
          type: "button",
          "aria-pressed": activeEpisode && activeEpisode.id === episode.id ? "true" : "false",
          onclick: () => selectEpisode(episode),
        },
          el("span", { class: "v6-episode__label", text: episode.label || "E?" }),
          el("span", { class: "v6-episode__title", text: episode.display_title || episode.title || "Untitled episode" }),
          episode.in_library
            ? el("span", { class: "v6-episode__flag is-ok", text: "✓", title: "Episode already in Library" })
            : episode.was_in_library
              ? el("span", { class: "v6-episode__flag is-warn", text: "↺", title: "Episode was in Library" })
              : null
        );
        return button;
      }));
    };

    const selectEpisode = async (episode) => {
      const group = seasonInfo.find((entry) => entry.episodes.some((item) => item.id === episode.id));
      if (group) paintEpisodes(group);
      activeEpisode = episode;
      const episodeWithSeason = Object.assign({}, episode, {
        season_group: group ? group.season : (activeSeason && activeSeason.season),
      });
      current.textContent = `Selected: ${episode.label || "episode"} · ${episode.in_library ? "in Library" : "not in Library"}`;
      paintEpisodes(group || activeSeason);
      await loadStreams(episodeWithSeason, roxxyDownloadMeta(meta, episodeWithSeason));
    };

    seasonSelect.addEventListener("change", () => {
      const group = seasonInfo.find((entry) => String(entry.season) === seasonSelect.value);
      if (!group) return;
      paintEpisodes(group);
      const newest = group.episodes[group.episodes.length - 1];
      if (newest) selectEpisode(newest);
    });

    const defaultEpisode = (() => {
      for (const group of seasonInfo) {
        const episode = group.episodes.find((item) => item.id === series.default_episode_id);
        if (episode) return { episode, group };
      }
      const group = seasonInfo[seasonInfo.length - 1];
      return group && group.episodes.length
        ? { episode: group.episodes[group.episodes.length - 1], group }
        : null;
    })();

    panel.append(el("div", { class: "v6-section-head" }, title), seasonPicker, current, episodeList);
    if (defaultEpisode) {
      paintEpisodes(defaultEpisode.group);
      selectEpisode(defaultEpisode.episode);
    }
    return panel;
  }

  async function ensureRoxxyProviderTypes() {
    const r = state.roxxy;
    if (Array.isArray(r.providerTypes)) return r.providerTypes;
    const data = await api("/api/torbox/webdl/info");
    r.providerTypes = (Array.isArray(data.providers) ? data.providers : [])
      .map((provider) => String(provider.id || "").toLowerCase())
      .filter(Boolean);
    return r.providerTypes;
  }

  function openRoxxyMeta(item, index) {
    const box = el("div", { class: "v6-detail" });
    const ctx = { alive: true, controllers: new Set() };
    const request = (url, options) => {
      const controller = new AbortController();
      ctx.controllers.add(controller);
      return api(url, Object.assign({}, options || {}, { signal: controller.signal }))
        .finally(() => ctx.controllers.delete(controller));
    };
    ctx.request = request;
    const modal = openModal(item.name || "Roxxy", box, () => {
      ctx.alive = false;
      if (ctx.timer) clearInterval(ctx.timer);
      ctx.controllers.forEach((controller) => controller.abort());
      ctx.controllers.clear();
    });
    box.append(el("p", { class: "v6-panel__note", text: "Loading metadata and video sources..." }));

    (async () => {
      const type = item._roxxyType || "movie";
      const source = item._roxxySource || state.roxxy.source || "english_adult";
      try {
        const data = await request(`/api/roxxy/meta/${encodeURIComponent(type)}/${encodeURIComponent(item.id)}${roxxyQuery(source)}`);
        if (!ctx.alive) return;
        const meta = Object.assign({}, data.meta || item, {
          _roxxyType: type,
          _roxxySource: source,
          _roxxyCatalogId: item._roxxyCatalogId || "",
        });
        paintRoxxyMeta(box, modal, meta, ctx);
      } catch (err) {
        if (!ctx.alive) return;
        box.replaceChildren(
          el("p", { class: "v6-panel__note", text: `Metadata failed to load: ${err.message}` }),
          el("button", {
            class: "v6-btn v6-btn--sm", type: "button", text: "Close",
            onclick: () => modal.close(),
          })
        );
      }
    })();
  }

  function paintRoxxyMeta(host, modal, meta, ctx) {
    const source = String(meta._roxxySource || state.roxxy.source || "");
    const sourceLabel = ROXXY_SOURCE_LABELS[source] || source || "Roxxy";
    const category = roxxyCategoryForSource(source);
    const description = String(meta.description || "").trim();
    const runtime = typeof meta.runtime === "number"
      ? roxxyCardRuntime({ runtime: meta.runtime })
      : String(meta.runtime || "");

    const poster = detailPoster({
      url: meta.poster,
      title: meta.name,
      initials,
    });

    const tags = detailTagRow([
      el("span", { class: "v6-tag", text: sourceLabel }),
      meta.jav_code ? el("span", { class: "v6-tag", text: meta.jav_code }) : null,
      roxxyCardYear(meta) ? el("span", { class: "v6-tag", text: roxxyCardYear(meta) }) : null,
      runtime ? el("span", { class: "v6-tag", text: runtime }) : null,
      meta.studio ? el("span", { class: "v6-tag", text: meta.studio }) : null,
      roxxyLibraryBadge(meta),
    ]);
    const info = detailInfo([
      tags,
      el("h2", { class: "v6-detail__title", text: meta.name || "Untitled" }),
      description
        ? el("p", { class: "v6-hero__plot", text: description })
        : el("p", { class: "v6-panel__note", text: "Synopsis not available yet." }),
      Array.isArray(meta.genres) && meta.genres.length
        ? detailTagRow(meta.genres.filter(Boolean).slice(0, 8))
        : null,
      coverSearchFor(meta, { adult: true }),
    ]);

    const webdlHost = el("div");
    const streamHost = el("div", { class: "v6-roxxy-stream" });
    const streamState = { subtitles: [] };

    const torboxLine = el("p", { class: "v6-panel__note", text: "Checking TorBox status..." });
    const torboxPanel = el("section", { class: "v6-tool" },
      el("div", { class: "v6-section-head" },
        el("h3", { class: "v6-tool__title", text: "Status TorBox" }),
        el("span", { style: "flex:1 1 auto" }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Open Downloads",
          onclick: () => { modal.close(); showView("downloads"); },
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Reload details",
          onclick: () => {
            modal.close();
            openRoxxyMeta(Object.assign({}, meta), 0);
          },
        })
      ),
      torboxLine
    );

    const refreshTorboxStatus = async () => {
      if (!ctx.alive) return;
      try {
        const data = await ctx.request("/api/torbox/watch-status?consume_imported=0");
        if (!ctx.alive) return;
        const active = Array.isArray(data.active) ? data.active : [];
        const syncing = Array.isArray(data.syncing) ? data.syncing : [];
        const pending = active.concat(syncing);
        if (!pending.length) {
          torboxLine.textContent = "No active TorBox downloads. Newly sent items appear here automatically.";
          return;
        }
        const latest = pending[0];
        const progress = latest.progress != null ? ` · ${Math.round(normalizeProgress(latest.progress))}%` : "";
        const stage = latest.library_message || latest.library_stage || latest.download_state || "active";
        torboxLine.textContent = `${numberLabel(pending.length)} active jobs · ${latest.title || "TorBox item"} · ${stage}${progress}`;
      } catch (err) {
        if (!ctx.alive) return;
        torboxLine.textContent = `TorBox status could not be read: ${err.message}`;
      }
    };
    refreshTorboxStatus();
    ctx.timer = setInterval(refreshTorboxStatus, 5000);

    // DrunkenSlug NZB sits beside the addon streams: the same indexer the
    // Adults Media Finder uses, but the browser only ever receives opaque
    // release ids. The panel searches with the Roxxy title (or episode) and
    // keeps the Library category the addon selector declares.
    const dsHost = el("div");
    const dsState = {
      key: "",
      loading: false,
      error: "",
      data: null,
      meta: null,
      active: null,
      status: null,
      sending: "",
      sent: new Set(),
    };

    const drunkenslugQuery = (downloadMeta) => {
      const raw = source === "jav" && meta.jav_code
        ? meta.jav_code
        : String((downloadMeta && downloadMeta.series_title) || meta.name || "");
      return raw.replace(/\s+/g, " ").trim();
    };

    const drunkenslugRowNode = (row) => {
      const sent = dsState.sent.has(row.nzb_item_id);
      const facts = [
        row.size_bytes ? formatBytes(row.size_bytes) : "",
        row.published ? `Published ${discoveryDateLabel(row.published)}` : "",
        "Usenet",
      ].filter(Boolean).join(" · ");
      const send = el("button", {
        class: "v6-btn v6-btn--sm" + (sent ? "" : " v6-btn--primary"),
        type: "button",
        text: sent ? "Sent to TorBox" : "Send NZB to TorBox",
        disabled: sent || Boolean(dsState.sending),
        onclick: (event) => sendDrunkenslugRow(row, event.currentTarget),
      });
      return el("div", { class: "v6-availability__row" },
        el("div", { class: "v6-availability__copy" },
          el("strong", { class: "v6-availability__title", text: row.title || "DrunkenSlug release" }),
          el("span", { class: "v6-panel__note", text: facts })
        ),
        el("div", { class: "v6-inline" }, send)
      );
    };

    const drunkenslugStatusNode = () => {
      const status = dsState.status;
      if (!status) return null;
      const cache = status.cache || {};
      const download = status.download || null;
      const playUrl = String(status.play_url || "");
      let cacheNote = "Checking TorBox status...";
      if (status.configured === false) {
        cacheNote = "The TorBox API key is not set in Settings, so cache status cannot be checked yet.";
      } else if (cache.checked) {
        cacheNote = cache.cached
          ? "The same NZB is already in the TorBox Usenet cache; sending usually completes almost instantly."
          : "This NZB is not in the TorBox cache yet. TorBox will download it from Usenet after the NZB is sent.";
      } else if (cache.reason) {
        cacheNote = `TorBox cache status could not be verified (${cache.reason}).`;
      }
      const parts = download
        ? [
          download.download_state || download.library_stage || "processing",
          Number.isFinite(Number(download.progress)) && Number(download.progress) >= 0
            ? `${Math.round(normalizeProgress(Number(download.progress)))}%`
            : "",
          download.finished ? "done" : "",
        ].filter(Boolean)
        : [];
      const activeTitle = (dsState.active && dsState.active.title) || meta.name || "DrunkenSlug release";
      const check = el("button", {
        class: "v6-btn v6-btn--sm",
        type: "button",
        text: "Check status",
        onclick: (event) => runAsyncAction(
          event.currentTarget,
          () => checkDrunkenslugStatus(dsState.active),
          { busyText: "Checking..." },
        ),
      });
      return el("div", { class: "v6-availability__group" },
        el("div", { class: "v6-availability__group-head" },
          el("h4", { class: "v6-availability__group-title", text: "Cached TorBox" }),
          el("span", {
            class: "v6-panel__note",
            text: cache.cached ? "Available in the TorBox Usenet cache." : "Waiting for TorBox",
          })
        ),
        el("div", { class: "v6-availability__row" },
          el("div", { class: "v6-availability__copy" },
            el("strong", {
              class: "v6-availability__title",
              text: download ? (download.title || activeTitle) : (cache.cached ? "Ready to send from cache" : "Waiting for TorBox"),
            }),
            el("span", { class: "v6-panel__note", text: cacheNote }),
            parts.length
              ? el("span", { class: "v6-panel__note", text: `TorBox: ${parts.join(" · ")}` })
              : null
          ),
          el("div", { class: "v6-inline" }, check)
        ),
        playUrl
          ? roxxyPlayerBar({ url: playUrl }, { name: activeTitle }, [])
          : el("p", {
            class: "v6-panel__note",
            text: download
              ? "Web, VLC, and MPV buttons appear automatically once TorBox finishes this download."
              : "Web, VLC, and MPV buttons activate once the release finishes in TorBox.",
          })
      );
    };

    const renderDrunkenslugPanel = () => {
      const data = dsState.data;
      const rows = data && Array.isArray(data.rows) ? data.rows : [];
      const parts = [
        el("div", { class: "v6-section-head" },
          el("h3", { class: "v6-tool__title", text: "DrunkenSlug NZB" }),
          el("span", {
            class: "v6-panel__note",
            text: dsState.loading ? "Searching..." : rows.length ? `${numberLabel(rows.length)} release${rows.length === 1 ? "" : "s"}` : "",
          }),
          el("span", { style: "flex:1 1 auto" }),
          el("button", {
            class: "v6-btn v6-btn--sm",
            type: "button",
            text: "Search again",
            disabled: dsState.loading,
            onclick: () => loadDrunkenslug(dsState.meta, true),
          })
        ),
      ];
      if (dsState.loading && !data) {
        parts.push(el("p", { class: "v6-panel__note", text: "Searching DrunkenSlug NZB..." }));
      } else if (dsState.error) {
        parts.push(el("p", { class: "v6-panel__note", text: `DrunkenSlug search failed: ${dsState.error}` }));
      } else if (data) {
        if (data.configured === false) {
          parts.push(el("p", {
            class: "v6-panel__note",
            text: data.message || "DrunkenSlug is not configured. Add the API key in Settings → API keys.",
          }));
        } else if (!rows.length) {
          parts.push(el("p", {
            class: "v6-panel__note",
            text: data.message || "No DrunkenSlug releases matched this title.",
          }));
        } else {
          const facts = [
            data.query ? `Query "${data.query}"` : "",
            data.season ? `season ${data.season}` : "",
            data.episode ? `episode ${data.episode}` : "",
          ].filter(Boolean).join(" · ");
          if (facts) {
            parts.push(el("p", { class: "v6-panel__note", text: `DrunkenSlug NZB results (${facts}).` }));
          }
          parts.push(...rows.slice(0, 8).map(drunkenslugRowNode));
          if (rows.length > 8) {
            parts.push(el("p", {
              class: "v6-panel__note",
              text: `${numberLabel(rows.length - 8)} more releases are not shown; narrow the title to refine the search.`,
            }));
          }
          parts.push(el("p", {
            class: "v6-panel__note",
            text: "NZB files are fetched server-side with your DrunkenSlug account; the API key never reaches the browser.",
          }));
        }
      }
      const statusNode = drunkenslugStatusNode();
      if (statusNode) parts.push(statusNode);
      dsHost.replaceChildren(el("section", { class: "v6-tool" }, ...parts));
    };

    const checkDrunkenslugStatus = async (row) => {
      if (!row || !row.nzb_item_id) return;
      dsState.active = row;
      const params = new URLSearchParams({ guid: row.nzb_item_id, source });
      try {
        const data = await ctx.request(`/api/roxxy/drunkenslug/sources?${params.toString()}`);
        if (!ctx.alive) return;
        dsState.status = data;
      } catch (err) {
        if (!ctx.alive) return;
        dsState.status = {
          ok: false,
          configured: true,
          cache: { checked: false, cached: false, reason: err.message },
          download: null,
          play_url: "",
        };
      }
      renderDrunkenslugPanel();
    };

    const sendDrunkenslugRow = async (row, trigger) => {
      if (!row || dsState.sending) return;
      dsState.sending = row.nzb_item_id;
      renderDrunkenslugPanel();
      const downloadMeta = dsState.meta || {};
      const seriesTitle = downloadMeta.series_title || "";
      const season = downloadMeta.season_num != null ? Number(downloadMeta.season_num) : null;
      const episode = downloadMeta.episode_num != null ? Number(downloadMeta.episode_num) : null;
      const metadata = {
        name: seriesTitle || meta.name || "",
        description: String(meta.description || "").trim(),
        poster: meta.poster || "",
        _roxxySource: source,
        _metadataSource: "drunkenslug",
      };
      if (meta.jav_code) metadata.jav_code = meta.jav_code;
      const request = downloadRequest("usenet", {
        nzbIndexer: row.nzb_indexer,
        nzbItemId: row.nzb_item_id,
        title: row.title || meta.name || "Roxxy release",
        category,
        sourceKey: source,
        metadata,
        posterUrl: meta.poster || "",
        seriesTitle,
        season,
        episode,
      });
      try {
        await runAsyncAction(trigger, async () => {
          await api(request.endpoint, jsonBody(request.body));
          dsState.sent.add(row.nzb_item_id);
          dsState.active = row;
          dsState.status = null;
          toast("Sent to TorBox Cloud. Auto-import to the Library is running.");
        }, { busyText: "Sending..." });
        renderDrunkenslugPanel();
        await checkDrunkenslugStatus(row);
      } catch (err) {
        toast(`Failed to send to TorBox: ${err.message}`);
      } finally {
        dsState.sending = "";
        if (ctx.alive) renderDrunkenslugPanel();
      }
    };

    const loadDrunkenslug = async (downloadMeta, force = false) => {
      const query = drunkenslugQuery(downloadMeta);
      const season = downloadMeta && downloadMeta.season_num != null ? Number(downloadMeta.season_num) : null;
      const episode = downloadMeta && downloadMeta.episode_num != null ? Number(downloadMeta.episode_num) : null;
      const key = `${query}|${season || 0}|${episode || 0}`;
      dsState.meta = downloadMeta || null;
      if (!query || query.length < 2) {
        dsState.key = key;
        dsState.loading = false;
        dsState.error = "";
        dsState.data = {
          ok: true,
          configured: true,
          rows: [],
          message: "This title is too short to search DrunkenSlug NZB.",
        };
        renderDrunkenslugPanel();
        return;
      }
      if (!force && dsState.key === key && (dsState.loading || dsState.data)) return;
      dsState.key = key;
      dsState.loading = true;
      dsState.error = "";
      dsState.data = null;
      dsState.active = null;
      dsState.status = null;
      renderDrunkenslugPanel();
      const params = new URLSearchParams({ q: query, source });
      if (season) params.set("season", String(season));
      if (episode) params.set("episode", String(episode));
      try {
        const data = await ctx.request(`/api/roxxy/drunkenslug/search?${params.toString()}`);
        if (!ctx.alive || dsState.key !== key) return;
        dsState.data = data;
      } catch (err) {
        if (!ctx.alive || dsState.key !== key) return;
        dsState.error = err.message || "The DrunkenSlug search failed.";
      } finally {
        if (ctx.alive && dsState.key === key) {
          dsState.loading = false;
          renderDrunkenslugPanel();
        }
      }
    };

    const loadStreams = async (target, downloadMeta, sectionLabel) => {
      streamState.currentDownloadMeta = downloadMeta;
      loadDrunkenslug(downloadMeta);
      streamHost.replaceChildren(el("p", { class: "v6-panel__note", text: `Loading ${sectionLabel || ""} sources...` }));
      try {
        const data = await ctx.request(`/api/roxxy/streams/${encodeURIComponent(target._roxxyType || meta._roxxyType)}/${encodeURIComponent(target.id)}${roxxyQuery(source)}`);
        if (!ctx.alive) return;
        streamState.subtitles = Array.isArray(data.subtitles) ? data.subtitles : [];
        const nodes = roxxyStreamSection(
          Array.isArray(data.streams) ? data.streams : [],
          streamState.subtitles,
          "",
          downloadMeta,
          ctx,
          sectionLabel,
        );
        streamHost.replaceChildren(...nodes);
      } catch (err) {
        if (!ctx.alive) return;
        // The addon can time out on a cold stream scrape; let the user retry
        // without closing and reopening the detail.
        streamHost.replaceChildren(
          el("p", { class: "v6-panel__note", text: `Stream sources failed to load: ${err.message}` }),
          el("button", {
            class: "v6-btn v6-btn--sm", type: "button", text: "Try again",
            onclick: (event) => runAsyncAction(
              event.currentTarget,
              () => loadStreams(target, downloadMeta, sectionLabel),
              { busyText: "Loading..." },
            ),
          })
        );
      }
    };

    const seriesPanel = meta.series && Array.isArray(meta.series.seasons) && meta.series.seasons.length
      ? roxxySeriesPanel(meta, ctx, loadStreams)
      : null;

    if (!seriesPanel) {
      loadStreams(meta, roxxyDownloadMeta(meta, null), "title");
    }

    mountAll(host,
      detailHead(poster, info),
      torboxPanel,
      seriesPanel,
      dsHost,
      webdlHost,
      streamHost
    );

    ensureRoxxyProviderTypes().then((providers) => {
      if (!ctx.alive) return;
      const provider = String(meta._roxxyType || "").toLowerCase();
      if (!providers.includes(provider)) return;
      const submit = el("button", {
        class: "v6-btn v6-btn--primary", type: "button",
        text: "Save to TorBox Cloud (WebDL)",
      });
      const note = el("p", {
        class: "v6-panel__note",
        text: "TorBox downloads the provider page at the best quality, with no local file. WebDL limit: 100 GB per link.",
      });
      submit.addEventListener("click", async () => {
        const target = seriesPanel ? streamState.currentDownloadMeta : null;
        const downloadMeta = target || roxxyDownloadMeta(meta, null);
        try {
          await runAsyncAction(submit, async () => {
            const request = downloadRequest("webdl_hoster", {
              provider,
              providerId: downloadMeta.id,
              title: downloadMeta.name || meta.name || "Roxxy",
              // The server re-downloads the cover, so this must be the raw
              // HTTPS URL, never the local proxy path used for display.
              posterUrl: meta.poster,
              metadata: downloadMeta,
              subtitles: streamState.subtitles,
              category,
            });
            const data = await api(request.endpoint, jsonBody(request.body));
            note.textContent = data.message || "Page sent to TorBox WebDL.";
            toast(data.message || "Page sent to TorBox WebDL.");
            modal.close();
          }, { busyText: "Sending..." });
        } catch (err) {
          note.textContent = `Failed to send: ${err.message}`;
          toast(`Failed to send: ${err.message}`);
        }
      });
      webdlHost.replaceChildren(
        el("section", { class: "v6-tool" },
          el("h3", { class: "v6-tool__title", text: "TorBox WebDL" }),
          el("div", { class: "v6-inline" }, submit),
          note
        )
      );
    }).catch(() => { /* WebDL optional; stream actions remain usable. */ });
  }

  function openWebdlSubmit() {
    const urlInput = el("input", {
      class: "v6-input", type: "url", placeholder: "https://hoster or provider page...",
      "aria-label": "WebDL link",
    });
    const titleInput = el("input", {
      class: "v6-input", type: "text", placeholder: "Title (optional)",
      "aria-label": "WebDL title",
    });
    const coverage = el("p", { class: "v6-panel__note", text: "Loading the TorBox hoster list..." });
    const result = el("p", { class: "v6-panel__note" });
    const submit = el("button", {
      class: "v6-btn v6-btn--primary", type: "button", text: "Send to TorBox WebDL",
    });

    const modal = openModal("WebDL from a link", el("div", { class: "v6-settings" },
      el("p", {
        class: "v6-panel__note",
        text: "Paste a page or hoster link supported by TorBox. TorBox downloads the best file from that page; limit 100 GB per link.",
      }),
      settingsField("Link", urlInput),
      settingsField("Title", titleInput),
      coverage,
      el("div", { class: "v6-inline" }, submit),
      result
    ));

    api("/api/torbox/webdl/info").then((info) => {
      const count = Number(info.hoster_count || 0);
      const names = (Array.isArray(info.hosters) ? info.hosters : []).slice(0, 12);
      const limits = info.limits || {};
      coverage.textContent = [
        count ? `${numberLabel(count)} hosters supported${names.length ? `: ${names.join(", ")}${count > names.length ? ", ..." : ""}` : ""}` : "Hoster list not available yet.",
        limits.submit_per_hour ? `Limit ${numberLabel(limits.submit_per_hour)} submissions/hour` : "",
        limits.max_download_gb ? `max ${numberLabel(limits.max_download_gb)} GB` : "",
        info.warning || "",
      ].filter(Boolean).join(" · ");
    }).catch((err) => {
      coverage.textContent = `Hoster info failed to load: ${err.message}. Sending can still be tried.`;
    });

    submit.addEventListener("click", async (event) => {
      const url = urlInput.value.trim();
      if (!url) {
        result.textContent = "A link is required.";
        urlInput.focus();
        return;
      }
      result.textContent = "Sending the link to TorBox...";
      try {
        await runAsyncAction(event.currentTarget, async () => {
          const request = downloadRequest("webdl_hoster", {
            url,
            title: titleInput.value.trim(),
          });
          const data = await api(request.endpoint, jsonBody(request.body));
          result.textContent = data.message || "Link sent to TorBox WebDL. The download is monitored automatically.";
          toast(data.message || "Link sent to TorBox WebDL.");
          setTimeout(() => modal.close(), 900);
        }, { busyText: "Sending..." });
      } catch (err) {
        result.textContent = `Failed to send: ${err.message}`;
        toast(`WebDL failed: ${err.message}`);
      }
    });
  }

  function openRoxxySettings() {
    const box = el("div", { class: "v6-settings" });
    const modal = openModal("Roxxy settings", box);
    box.append(el("p", { class: "v6-panel__note", text: "Loading the Feed Video configuration..." }));

    const renderForm = (data) => {
      const inputs = {};
      const fieldset = el("section", { class: "v6-tool" },
        el("h3", { class: "v6-tool__title", text: "Manifest per addon" }),
        el("p", { class: "v6-panel__note", text: "Tokens are stored on the server and not shown again. Fill in only the addons you want to change." })
      );
      ROXXY_SOURCES.forEach((source) => {
        const info = (data.manifests || {})[source.key] || {};
        const input = el("input", {
          class: "v6-input", type: "password", autocomplete: "off",
          placeholder: info.configured ? info.display || "Connected" : "https://hub.roxxy-tech.com/.../manifest.json",
          "aria-label": `Manifest ${source.label}`,
        });
        inputs[source.key] = input;
        fieldset.append(el("label", { class: "v6-field" },
          el("span", { class: "v6-field__label", text: source.label }),
          input,
          el("span", { class: "v6-panel__note", text: info.configured ? `Connected: ${info.display || "manifest"}` : "Not configured." })
        ));
      });

      const folderNote = el("p", {
        class: "v6-panel__note",
        text: `Local download folder (yt-dlp/aria2c): ${data.download_path || "-"}. Set it on the Settings page.`,
      });
      const openFolderSettings = el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Open Settings",
        onclick: () => {
          modal.close();
          showView("settings");
        },
      });
      const note = el("p", { class: "v6-panel__note", text: "Changes apply after Save is pressed." });
      const save = el("button", { class: "v6-btn v6-btn--primary", type: "button", text: "Save configuration" });
      save.addEventListener("click", async (event) => {
        const manifests = {};
        ROXXY_SOURCES.forEach((source) => {
          const value = (inputs[source.key].value || "").trim();
          if (value) manifests[source.key] = value;
        });
        try {
          await runAsyncAction(event.currentTarget, async () => {
            const result = await api("/api/roxxy/config", jsonBody({ manifests }));
            note.textContent = result.message || "Roxxy configuration saved.";
            toast(result.message || "Roxxy configuration saved.");
            modal.close();
            state.roxxy.loaded = false;
            state.roxxy.items = [];
            state.roxxy.catalogs = [];
            state.roxxy.sources = [];
            loadRoxxyManifest(true);
          }, { busyText: "Saving..." });
        } catch (err) {
          note.textContent = `Failed to save: ${err.message}`;
        }
      });

      box.replaceChildren(
        fieldset,
        el("div", null, folderNote, openFolderSettings),
        el("div", { class: "v6-inline" }, save),
        note
      );
    };

    api("/api/roxxy/config")
      .then(renderForm)
      .catch((err) => {
        box.replaceChildren(el("p", { class: "v6-panel__note", text: `Configuration failed to load: ${err.message}` }));
      });
  }

  function renderRoxxy(host) {
    const r = state.roxxy;
    if (!r.loaded && !r.loading) queueMicrotask(() => loadRoxxyManifest());
    host.append(el("div", { class: "v6-section-head v6-page-header" },
      el("div", null,
        el("h1", { class: "v6-section-title", text: "Roxxy" }),
        el("p", { class: "v6-panel__note", text: "Feed Video, catalogs, and download sources in one native view." })
      ),
      el("span", { style: "flex:1 1 auto" }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "WebDL from a link",
        onclick: openWebdlSubmit,
      }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Roxxy settings",
        onclick: openRoxxySettings,
      }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button",
        text: r.loading ? "Loading..." : "Refresh catalog",
        disabled: r.loading,
        onclick: () => loadRoxxyManifest(true),
      }),
      HOVER_REVEAL_ROXXY_SOURCES.has(r.source) ? adultGateExitButton() : null
    ));

    if (r.loading && !r.sources.length) {
      host.append(el("p", { class: "v6-panel__empty", text: "Loading the Feed Video manifest..." }));
      return;
    }
    if (!r.loading && !r.sources.some((source) => source.configured)) {
      host.append(emptyState(
        "Roxxy is not configured yet",
        "Add at least one Feed Video addon Manifest URL, then refresh the catalog.",
        [el("button", {
          class: "v6-btn v6-btn--primary", type: "button", text: "Open Roxxy settings",
          onclick: openRoxxySettings,
        })]
      ));
      return;
    }
    if (r.error && !r.catalogs.length) {
      host.append(emptyState("Roxxy catalog could not load", r.error, [
        el("button", {
          class: "v6-btn", type: "button", text: "Try again",
          onclick: () => loadRoxxyManifest(true),
        }),
      ]));
      return;
    }

    const sourceOptions = ROXXY_SOURCES.map((source) => {
      const info = roxxySourceInfo(source.key);
      return [source.key, `${source.label}${info.configured ? ` (${numberLabel(info.catalog_count || 0)} catalogs)` : " — not configured"}`];
    });
    const catalogOptions = roxxyActiveCatalogs().map((catalog) => [
      roxxyCatalogKey(catalog),
      `${catalog.type} · ${catalog.name || catalog.id}`,
    ]);
    const catalogSelect = selectInput(
      catalogOptions.length ? catalogOptions : [["", "No catalogs"]],
      r.catalogKey,
      selectRoxxyCatalog,
      "Roxxy catalog",
    );
    catalogSelect.disabled = !catalogOptions.length;

    const currentCatalog = roxxyCatalogByKey(r.catalogKey);
    const genre = roxxyGenreInfo(currentCatalog);
    const genreSelect = genre.options.length
      ? selectInput(
        (genre.required ? [] : [["", "All genres"]]).concat(genre.options.map((option) => [option, option])),
        r.genre,
        selectRoxxyGenre,
        "Roxxy genre",
      )
      : null;
    if (genreSelect && r.searchAll && r.query) {
      genreSelect.disabled = true;
      genreSelect.title = "Genre is not used when searching all catalogs.";
    }

    const query = el("input", {
      class: "v6-input", id: "v6-roxxy-query", type: "search",
      value: r.query, placeholder: "Search a code or title...",
      "aria-label": "Search the Roxxy catalog",
      oninput: (event) => {
        r.query = event.target.value;
        clearTimeout(roxxyPersistTimer);
        roxxyPersistTimer = setTimeout(persistRoxxyUiState, 300);
      },
    });
    query.addEventListener("keydown", (event) => {
      if (event.key !== "Enter") return;
      event.preventDefault();
      runRoxxySearch();
    });
    const allBox = el("input", {
      type: "checkbox", checked: r.searchAll,
      onchange: (event) => {
        r.searchAll = event.target.checked;
        r.searchState = null;
        persistRoxxyUiState();
        render();
      },
    });
    const toolbar = el("div", { class: "v6-roxxy-toolbar" },
      filterField("Source", selectInput(sourceOptions, r.source, selectRoxxySource, "Roxxy source")),
      filterField("Catalog", catalogSelect),
      genreSelect ? filterField("Genre", genreSelect) : null,
      filterField("Sort", selectInput(
        ROXXY_SORT_OPTIONS,
        r.sort,
        (value) => { r.sort = value; persistRoxxyUiState(); render(); },
        "Sort Roxxy results",
      )),
      el("div", { class: "v6-roxxy-search" },
        query,
        el("button", {
          class: "v6-btn v6-btn--primary", type: "button", text: "Search",
          onclick: runRoxxySearch,
        })
      ),
      el("label", { class: "v6-toggle-row v6-roxxy-all" },
        allBox,
        el("span", { text: "Search all catalogs for this addon" })
      )
    );
    host.append(toolbar);

    if (roxxySourceNeedsGate(r.source)) {
      host.append(adultGateNode("Feed Video 18+"));
      return;
    }

    const errSources = r.sources.filter((source) => source.error);
    if (errSources.length) {
      host.append(el("div", { class: "v6-rowlist" },
        ...errSources.map((source) => row(
          source.label || source.key,
          source.error,
          pill("failed")
        ))
      ));
    }

    const noteRow = el("div", { class: "v6-roxxy-status" },
      el("span", { class: "v6-panel__count", text: `${numberLabel(r.items.length)} ${r.items.length === 1 ? "title" : "titles"}` }),
      r.pageLoading ? el("span", { class: "v6-panel__note", text: "Loading in stages..." }) : null,
      r.error ? el("span", { class: "v6-panel__note", text: r.error }) : null,
      el("span", { style: "flex:1 1 auto" }),
      r.pageLoading ? el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Stop",
        title: "Stop loading; results already shown stay visible.",
        onclick: () => {
          r.requestId += 1;
          r.pageLoading = false;
          render();
        },
      }) : null,
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Reload results",
        disabled: r.pageLoading || !r.catalogKey,
        onclick: () => loadRoxxyCatalog(true),
      })
    );
    host.append(noteRow);

    const searchAllActive = Boolean(r.searchAll && r.query);
    if (searchAllActive && r.searchState) {
      const entries = Object.entries(r.searchState);
      const done = entries.filter(([, status]) => status.exhausted).length;
      const failed = entries.filter(([, status]) => status.error).length;
      const detail = entries.map(([key, status]) => {
        const catalog = roxxyCatalogByKey(key);
        const label = catalog ? (catalog.name || catalog.id) : key;
        return `${label}: ${numberLabel(status.count || 0)}${status.error ? " (failed)" : ""}`;
      }).join(" · ");
      host.append(el("p", {
        class: "v6-panel__note",
        text: `Search across all catalogs: ${done}/${entries.length} done${failed ? ` · ${failed} failed` : ""} · ${detail}`,
      }));
    }

    if (r.pageLoading && !r.items.length) {
      host.append(el("p", { class: "v6-panel__empty", text: "Loading the Roxxy catalog..." }));
      return;
    }
    if (!r.items.length) {
      host.append(emptyState(
        r.error ? "Catalog could not load" : "No results yet",
        r.error || (r.searchAll && r.query
          ? "No titles match in catalogs that support search."
          : "Pick a catalog, set a genre, then press Search. Posters appear when a card is hovered or focused with the keyboard."),
        [el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Reload",
          onclick: () => loadRoxxyCatalog(true),
        })]
      ));
      return;
    }

    const grid = el("div", { class: "v6-roxxy-grid" });
    roxxySortedItems(r.items).forEach((item) => grid.append(roxxyPosterCard(item)));
    grid.addEventListener("keydown", roxxyGridKeydown);
    host.append(grid);
    if (r.hasMore) {
      host.append(el("div", { class: "v6-pagination" },
        el("button", {
          class: "v6-btn", type: "button",
          text: r.pageLoading ? "Loading..." : "Load 100 more",
          disabled: r.pageLoading,
          onclick: () => loadRoxxyCatalog(false),
        })
      ));
    }
  }

  /* ------------------------------- Rendering ------------------------------ */

  /* ---------------- Migrated view contexts (shared primitives) ---------------- */

  // Each migrated view receives an explicit context object built from the
  // controller's shared state and primitives. Keep the surface explicit so a
  // module cannot silently reach back into controller scope.
  function seriesContext() {
    return {
      state, api, el, emptyState, jsonBody, mountAll, toast, openModal,
      posterUrl, numberLabel, pct, pill, row, formatBytes, initials,
      qualityLabel, truthyFlag, render, openBrowserPlayer, playExternal, runAsyncAction,
      openMediaDetail, confirmDialog, refreshBootstrap, adoptTask, adoptConflictTask,
      conflictGuardProps,
      CAT_LABELS, SERIES_CATEGORIES,
      adultSeriesApproved: adultGateApproved(),
      approveAdultSeriesGate,
    };
  }

  function downloadsContext() {
    return {
      state, api, el, jsonBody, render, toast, panel, row, pill,
      progressBar, numberLabel, pct, formatBytes, normalizeProgress,
      syncTaskChip, startTaskWatch, runTask, loadDownloads, showView, setButtonBusy, runAsyncAction, stageChips,
      stageChips, TASKS, ROXXY_CANCELABLE, confirmDialog,
      dashWrap, dashHead, dashGrid, dashCol, miniStats, miniStat,
    };
  }

  function settingsContext() {
    return {
      state, api, el, jsonBody, render, toast, panel, row, numberLabel,
      openModal, confirmDialog, refreshBootstrap, settingsField, runAsyncAction,
      dashWrap, dashHead, dashGrid, dashCol,
      SECRET_FIELDS, PLAYER_LABELS, TMDB_DOCS_URL,
    };
  }

  function intelligenceContext() {
    return {
      state, api, jsonBody, el, render, toast, panel, row, pill, emptyState,
      numberLabel, formatBytes, confirmDialog, openMediaDetail, loadTasteProfile, goLibrary, refreshBootstrap,
      discoveryDateLabel, discoveryRemovalReason, recordSearch, showView, runAsyncAction, runTask,
      dashWrap, dashHead, dashGrid, dashCol, miniStats, miniStat,
    };
  }

  function statsContext() {
    return {
      state, api, el, jsonBody, toast, render, row, panel, pill,
      progressBar, numberLabel, pct, posterUrl, runAsyncAction,
      refreshBootstrap, runTask, SERIES_CATEGORIES, CAT_LABELS, formatBytes,
      catalogTotals, catalogCategoryCounts, openLibraryGap,
    };
  }

  function playlistsContext() {
    return {
      state, api, el, jsonBody, toast, render, row, emptyState, pill, showView,
      numberLabel, confirmDialog, openModal, refreshBootstrap, runAsyncAction,
      formatBytes, CAT_LABELS, posterUrl, initials, HOVER_REVEAL_CATEGORIES,
    };
  }

  function traktContext() {
    return {
      state, api, el, jsonBody, render, toast, emptyState, numberLabel,
      confirmDialog, openDiscoverDetail, showView, openSettingsSection, initials, runAsyncAction,
      discoveryStatusNode,
    };
  }

  function homeContext() {
    return {
      state, el, renderHome, appendAll, render, skeletonGrid, emptyState,
      refreshBootstrap, loadHomeTop10, loadSmartHome, loadTasteProfile, runAsyncAction,
      catalogTotals, catalogCategoryCounts, CAT_LABELS, numberLabel, pct, posterUrl,
      entryUpdated, entryStar, truthyFlag, goLibrary, showView, openSettingsSection, runTask,
      mediaCard, initials, discoveryBadgeNode, openDiscoverDetail,
      HOVER_REVEAL_CATEGORIES, openBrowserPlayer, openMediaDetail,
      openSeriesDetail: (group) => openSeriesDetailView(seriesContext(), group),
      toast, discoveryGlobalLibraryMatch,
      getSlideIndex: () => heroSlideIndex,
      setSlideIndex: (index) => { heroSlideIndex = index; },
    };
  }

  function libraryContext() {
    return {
      state, el, appendAll, renderLibrary, render, skeletonGrid, emptyState,
      bulkBar, subtitleAuditPanel, startSubtitleAudit, filterField, selectInput,
      filteredItems, hasActiveLibraryFilters, catalogTotals, numberLabel, pct,
      statTile, CAT_LABELS, PAGE_SIZE, runAsyncAction, renderLibraryFilters, showView, openSettingsSection,
      posterUrl, initials, api, openMediaDetail,
      openSeriesDetail: (group) => openSeriesDetailView(seriesContext(), group),
      refreshBootstrap, loadMoreCatalog, qualityLabel, truthyFlag,
      ensureFullCatalog, runTask, openClassificationTools,
      AUDIT_BADGE_TEXT, AUDIT_STATUS_LABEL, HOVER_REVEAL_CATEGORIES,
    };
  }

  function roxxyContext() {
    return { renderRoxxy };
  }

  /* A background load re-renders #v6-main from state. The Discovery search
     fields are effectively uncontrolled until submit, so wiping the host used
     to drop focus, the caret, and any text typed since the last state update
     (the Film Kurasi wide search lost focus about a second after opening).
     Capture the focused field, then put focus back on its equivalent in the
     new DOM. */
  const FOCUS_FIELDS = "input, textarea, select, [contenteditable='true']";

  function fieldShape(node) {
    return [
      node.tagName,
      String(node.type || ""),
      node.id || "",
      node.getAttribute("placeholder") || "",
      node.getAttribute("aria-label") || "",
      String(node.className || ""),
    ].join("\u0001");
  }

  function captureFocus(host) {
    const active = document.activeElement;
    if (!active || !host.contains(active) || !active.matches(FOCUS_FIELDS)) return null;
    const shape = fieldShape(active);
    const peers = Array.from(host.querySelectorAll(FOCUS_FIELDS))
      .filter((node) => fieldShape(node) === shape);
    const info = {
      shape,
      index: peers.indexOf(active),
      value: "value" in active ? String(active.value || "") : "",
      start: null,
      end: null,
    };
    try {
      info.start = active.selectionStart;
      info.end = active.selectionEnd;
    } catch (err) {
      // Selects and contenteditable do not expose a text selection; focus is
      // still restored, the caret is not.
    }
    return info;
  }

  function restoreFocus(host, info) {
    if (!info) return;
    const peers = Array.from(host.querySelectorAll(FOCUS_FIELDS))
      .filter((node) => fieldShape(node) === info.shape);
    const target = peers[info.index] || peers[0];
    if (target) {
      // Only text entry keeps uncommitted input. A select or a checkbox is
      // rebuilt from state and must show the value the user just chose.
      const textEntry = target.tagName === "TEXTAREA"
        || target.isContentEditable
        || (target.tagName === "INPUT" && !["checkbox", "radio", "file"].includes(target.type));
      if (textEntry && "value" in target && String(target.value || "") !== info.value) {
        target.value = info.value;
      }
      target.focus({ preventScroll: true });
    }
    // The guard from render() made this repaint paint at the focused width
    // without replaying the 200px transition; settle it now and release the
    // guard so normal interactions still animate.
    void host.offsetWidth;
    host.classList.remove("v6-focus-restored");
    if (!target || info.start == null || typeof target.setSelectionRange !== "function") return;
    try {
      const max = String(target.value || "").length;
      const end = info.end == null ? info.start : info.end;
      target.setSelectionRange(Math.min(info.start, max), Math.min(end, max));
    } catch (err) {
      // Inputs without selection support keep focus only.
    }
  }

  function systemViewShell(currentView) {
    const views = [
      ["downloads", "Dashboard", "M3 12h4l3-7 4 14 3-7h4"],
      ["intelligence", "Intelligence", "M12 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2 2-6z"],
      ["stats", "Statistics", "M4 20V10m6 10V4m6 16v-7m4 7H2"],
      ["settings", "Settings", "M4 7h9m5 0h2M4 17h2m5 0h9M13 7a2 2 0 1 0 4 0 2 2 0 0 0-4 0zM6 17a2 2 0 1 0 4 0 2 2 0 0 0-4 0z"],
    ];
    const nav = el("nav", { class: "tmh-system-nav", "aria-label": "System navigation" },
      el("div", { class: "tmh-system-nav__heading" },
        el("span", { class: "tmh-system-nav__mark", "aria-hidden": "true", text: "◈" }),
        el("span", null, el("strong", { text: "System" }), el("small", { text: "Your library, in focus" }))),
      el("span", { class: "tmh-system-nav__label", text: "Overview" }));
    views.forEach(([view, label, path]) => {
      if (view === "settings") nav.append(el("span", { class: "tmh-system-nav__label tmh-system-nav__manage", text: "Manage" }));
      const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      svg.setAttribute("viewBox", "0 0 24 24");
      svg.setAttribute("aria-hidden", "true");
      const shape = document.createElementNS("http://www.w3.org/2000/svg", "path");
      shape.setAttribute("d", path);
      svg.append(shape);
      const link = el("a", {
        class: "tmh-system-nav__link" + (currentView === view ? " is-active" : ""),
        href: pathForView(view),
        "aria-current": currentView === view ? "page" : null,
        onclick: (event) => {
          if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
          event.preventDefault();
          showView(view);
        },
      }, svg, el("span", { text: label }));
      nav.append(link);
    });
    const content = el("div", { class: "tmh-system-content tmh-system-content--" + currentView });
    return { shell: el("div", { class: "tmh-system-shell" }, nav, content), content };
  }

  function newsContext() {
    return {
      state,
      el,
      api,
      jsonBody,
      toast,
      render,
      runAsyncAction,
      openModal,
      adultGateApproved,
      renderAdultGatePanel: (message) => adultGateNode(message || "Adults 18+ News"),
      syncNewsRoute: (cat) => syncRoute("news", cat, "push"),
      openCatalogSearch: (query) => {
        state.q = String(query || "").trim();
        const input = document.getElementById("v6-search-input");
        if (input) input.value = state.q;
        showView("library");
      },
      runDiscoveryQuery: (query, category) => {
        const q = String(query || "").trim();
        if (q) {
          api("/api/news/agent/signal", jsonBody({
            category: category === "adult" ? "adult" : "general",
            event_type: "send_to_finder",
            target_key: q,
            label: q,
          })).catch(() => {});
        }
        if (category === "adult") {
          state.discover.tab = "manual";
          state.discover.finder.manual.open = true;
          state.discover.finder.manual.q = q;
          state.discover.finder.manual.requestKey = "";
          showView("discover");
          if (q.length >= 2) runManualAvailability(false);
        } else {
          state.discover.tab = "mainstream";
          state.discover.cat = "general_movie";
          state.discover.q = q;
          showView("discover");
          if (q) loadDiscover(true);
        }
      },
    };
  }

  function renderNews(host) { return renderNewsView(host, newsContext()); }

  function render() {
    // Every Library filter mutation funnels through render(), so the hash stays
    // in sync without each control having to remember the URL contract.
    syncLibraryFilterHash();
    // The home hero owns a requestAnimationFrame loop; tear it down before the
    // viewport is replaced so SPA navigation cannot leak an animation frame.
    if (heroCarouselDestroy) heroCarouselDestroy();
    document.querySelectorAll("[data-v6-view]").forEach((btn) => {
      const active = btn.getAttribute("data-v6-view") === state.view;
      btn.classList.toggle("is-active", active);
      if (active) btn.setAttribute("aria-current", "page");
      else btn.removeAttribute("aria-current");
    });
    document.querySelectorAll(".v6-nav__group").forEach((group) => {
      group.classList.toggle("is-active", Boolean(group.querySelector("[data-v6-view].is-active")));
    });
    closeHeaderMenu();
    document.body.classList.toggle("viewing-home",state.view==="home");
    const headerQuery=document.getElementById("v6-search-input");
    if(headerQuery) headerQuery.placeholder=state.view==="home"?"Search titles, directors, cast…":"Search...";
    const host = document.getElementById("v6-main");
    if (!host) return;
    if (state.view !== "yourvideos" && window.TorBoxYourVideos?.cancelPendingRequests) {
      window.TorBoxYourVideos.cancelPendingRequests();
    }
    if (state.view !== "trakt") cancelTraktRequests(state);
    if (state.view !== "home") cancelHomeRequests(state);
    const focusInfo = captureFocus(host);
    // Keep the rebuilt field from replaying the capsule's width transition;
    // restoreFocus() releases the guard once the new width is settled.
    if (focusInfo) host.classList.add("v6-focus-restored");
    host.replaceChildren();
    let viewHost = host;
    if (["downloads", "intelligence", "stats", "settings"].includes(state.view)) {
      const system = systemViewShell(state.view);
      host.append(system.shell);
      viewHost = system.content;
    }

    if (state.view === "home") renderHomeView(host, homeContext());
    else if (state.view === "library") renderLibraryView(host, libraryContext());
    else if (state.view === "yourvideos") renderYourVideos(host);
    else if (state.view === "discover") renderDiscover(host);
    else if (state.view === "news") renderNews(host);
    else if (state.view === "trakt") renderTrakt(host);
    else if (state.view === "series") renderSeries(host);
    else if (state.view === "roxxy") renderRoxxyView(host, roxxyContext());
    else if (state.view === "playlists") renderPlaylists(host);
    else if (state.view === "downloads") renderDownloads(viewHost);
    else if (state.view === "intelligence") renderIntelligence(viewHost);
    else if (state.view === "stats") renderStats(viewHost);
    else if (state.view === "settings") renderSettings(viewHost);
    if (["downloads", "intelligence", "stats"].includes(state.view) && viewHost.firstElementChild) {
      const label = {downloads: "Dashboard", intelligence: "Intelligence", stats: "Statistics"}[state.view];
      viewHost.prepend(el("div", {class: "tmh-system-breadcrumb", "aria-label": "Current location"},
        el("span", {text: "System"}), el("span", {"aria-hidden": "true", text: "/"}), el("span", {text: label})));
    }
    restoreFocus(host, focusInfo);
    syncTaskChip();
  }

  /* --------------------------------- Boot --------------------------------- */

  // Your Videos is mounted below the sticky header and sizes its own sidebar
  // and utility bar against it. Publish the measured height as a CSS variable
  // so the sticky offsets stay correct when the header wraps on narrow screens.
  function syncHeaderHeight() {
    const header = document.querySelector(".v6-header");
    const height = header ? Math.round(header.getBoundingClientRect().height) : 0;
    document.documentElement.style.setProperty("--v6-header-h", `${height}px`);
  }

  // Top-level nav: Home, Catalog, Discovery, System, Settings. Catalog and
  // Discovery are links plus a caret that opens their sub-views; System has no
  // page of its own, so its button opens Download monitor, Intelligence, and
  // Statistics. On a phone the pill is hidden and Menu shows the same
  // navigation as one sheet with every group expanded.
  const HEADER_PHONE = "(max-width: 640px)";

  function navPanelTrigger(panelId) {
    return document.querySelector(`[aria-controls="${panelId}"]`);
  }

  function setNavPanel(panel, open) {
    if (!panel) return;
    panel.hidden = !open;
    const trigger = navPanelTrigger(panel.id);
    if (trigger) trigger.setAttribute("aria-expanded", open ? "true" : "false");
  }

  function closeNavPanels(except) {
    document.querySelectorAll(".v6-menu-panel").forEach((panel) => {
      if (panel === except || panel.hidden) return;
      setNavPanel(panel, false);
    });
  }

  function closeHeaderMenu() {
    const header = document.querySelector(".v6-header");
    const btn = document.getElementById("v6-more-btn");
    if (header && header.classList.contains("is-menu-open")) {
      header.classList.remove("is-menu-open");
    }
    if (btn) btn.setAttribute("aria-expanded", "false");
    closeNavPanels();
  }

  function setHeaderMenu(open) {
    const header = document.querySelector(".v6-header");
    const btn = document.getElementById("v6-more-btn");
    if (!header || !btn) return;
    header.classList.toggle("is-menu-open", open);
    btn.setAttribute("aria-expanded", open ? "true" : "false");
    // The sheet lists every destination, so all groups are open inside it and
    // closed again when it closes.
    document.querySelectorAll(".v6-menu-panel").forEach((panel) => setNavPanel(panel, open));
  }

  function setHeaderSearch(open) {
    const header = document.querySelector(".v6-header");
    const toggle = document.getElementById("v6-search-toggle");
    const input = document.getElementById("v6-search-input");
    if (!header) return;
    header.classList.toggle("is-searching", open);
    if (toggle) toggle.setAttribute("aria-expanded", open ? "true" : "false");
    if (!input) return;
    if (open) input.focus({ preventScroll: true });
    else input.blur();
  }

  // Search from the sofa without navigating to the management grid.
  function homeFinder(input){
    const panel=el("section",{id:"home-finder","aria-label":"Matching titles",hidden:true});
    const search=input.closest(".v6-search");
    search.append(panel);
    let pending=null;
    function dismiss(){
      pending?.abort();
      pending=null;
      panel.hidden=true;
      panel.replaceChildren();
    }
    function all(){
      const q=input.value.trim();
      if(!q) return;
      dismiss();
      state.q=q;
      showView("library");
    }
    async function find(){
      dismiss();
      const q=input.value.trim();
      if(state.view!=="home" || !q || document.activeElement!==input) return;
      const task=new AbortController();
      pending=task;
      panel.hidden=false;
      panel.append(el("p",{role:"status",text:"Searching your videos…"}));
      try{
        const data=await api("/api/media?compact=1&playlist_scope=all&limit=6&search="+encodeURIComponent(q),{signal:task.signal,silent:true});
        if(task!==pending || state.view!=="home") return;
        panel.replaceChildren();
        const rows=data.items||[];
        if(!rows.length) panel.append(el("p",{role:"status",text:"No matches. Try a title, director or actor."}));
        for(const row of rows){
          const name=row.title||row.file_name||"Untitled";
          const img=!HOVER_REVEAL_CATEGORIES.has(row.content_category)&&!truthyFlag(row.is_adult)&&posterUrl(row);
          panel.append(el("button",{type:"button",onclick:()=>{
            dismiss();input.value="";setHeaderSearch(false);openMediaDetail(row);
          }},img?el("img",{src:img,alt:""}):el("b",{text:initials(name)}),
            el("span",{},el("strong",{text:name}),el("small",{text:[CAT_LABELS[row.content_category],row.year,durationText(row.runtime)].filter(Boolean).join(" · ")}))));
        }
        if(rows.length) panel.append(el("button",{class:"find-more",type:"button",text:"Search in Catalog →",onclick:all}));
      }catch(err){
        if(task===pending) panel.replaceChildren(el("p",{text:"Search unavailable. Try again."}));
      }
    }
    input.addEventListener("input",dismiss);
    input.addEventListener("focus",()=>{if(panel.hidden)find();});
    search.addEventListener("focusout",e=>{if(!search.contains(e.relatedTarget)) dismiss();});
    document.addEventListener("pointerdown",e=>{if(!search.contains(e.target)) dismiss();});
    search.addEventListener("keydown",e=>{
      if(state.view!=="home") return;
      const buttons=Array.from(panel.querySelectorAll("button"));
      const current=buttons.indexOf(document.activeElement);
      if(e.key==="Escape"&&!panel.hidden){e.stopPropagation();e.preventDefault();input.focus();dismiss();return;}
      if(e.key==="Enter" && e.target===input && !e.isComposing){e.preventDefault();buttons.length?buttons[0].click():all();return;}
      if(["ArrowDown","ArrowUp"].includes(e.key)&&buttons.length){
        e.preventDefault();
        const next=current+(e.key==="ArrowDown"?1:-1);
        if(next<0) input.focus();else buttons[Math.min(next,buttons.length-1)].focus();
      }
    });
    return find;
  }

  async function personTitles(name,field) {
    const body=el("div",{class:"person-titles"},el("p",{text:"Looking for films…"}));
    const dialog=openModal("In your library · "+name,body);
    try{
      const data=await api("/api/media?compact=1&playlist_scope=all&limit=40&"+field+"="+encodeURIComponent(name));
      body.replaceChildren();
      if(!data.items?.length) body.append(el("p",{text:"No matching credits in your library."}));
      for(const row of data.items||[]){
        body.append(el("button",{type:"button",onclick:()=>{dialog.close();openMediaDetail(row);}},
          el("strong",{text:row.title||row.file_name}),el("small",{text:[row.year,durationText(row.runtime)].filter(Boolean).join(" · ")})));
      }
      if(data.has_more) body.append(el("p",{text:"Showing 40 results. Search Your Videos for more."}));
    }catch {body.replaceChildren(el("p",{text:"Could not load matching titles."}));}
  }

  function initHeaderShell() {
    const header = document.querySelector(".v6-header");
    const btn = document.getElementById("v6-more-btn");
    const toggle = document.getElementById("v6-search-toggle");
    const cancel = document.getElementById("v6-search-cancel");
    const input = document.getElementById("v6-search-input");
    if (header && btn && btn.dataset.shellBound !== "1") {
      btn.dataset.shellBound = "1";
      btn.addEventListener("click", () => {
        setHeaderMenu(!header.classList.contains("is-menu-open"));
      });
    }
    if (header && header.dataset.navBound !== "1") {
      header.dataset.navBound = "1";
      header.dataset.shellBound = "1";
      header.querySelectorAll("[data-nav-toggle]").forEach((trigger) => {
        trigger.addEventListener("click", () => {
          const panel = document.getElementById(trigger.getAttribute("aria-controls"));
          if (!panel) return;
          const open = panel.hidden;
          closeNavPanels(panel);
          setNavPanel(panel, open);
        });
      });
      // A click anywhere outside an open panel, its group, or the phone sheet
      // closes it, like a native popover.
      document.addEventListener("click", (event) => {
        const target = event.target instanceof Element ? event.target : null;
        if (!target) return;
        if (header.classList.contains("is-menu-open")) {
          if (target.closest(".v6-nav") || target.closest("#v6-more-btn")) return;
          closeHeaderMenu();
          return;
        }
        if (target.closest(".v6-nav__group")) return;
        closeNavPanels();
      });
    }
    if (toggle && input && toggle.dataset.shellBound !== "1") {
      toggle.dataset.shellBound = "1";
      toggle.addEventListener("click", () => {
        if (!header) return;
        if (header.classList.contains("is-searching")) {
          setHeaderSearch(false);
          return;
        }
        // On a phone the icon expands the row into a full-width field; on a
        // pointer device the field is already visible, so it only takes focus.
        if (window.matchMedia(HEADER_PHONE).matches) setHeaderSearch(true);
        else input.focus({ preventScroll: true });
      });
      if (cancel) cancel.addEventListener("click", () => setHeaderSearch(false));
    }
  }

  // One shared "back to top" affordance for every view. It stays hidden until
  // the page is scrolled past the hero, so it never covers content at the top,
  // and respects reduced-motion (jump instead of smooth scroll).
  function initBackToTop() {
    if (document.querySelector(".v6-to-top")) return;
    const ns = "http://www.w3.org/2000/svg";
    const icon = document.createElementNS(ns, "svg");
    icon.setAttribute("viewBox", "0 0 24 24");
    icon.setAttribute("fill", "none");
    icon.setAttribute("stroke", "currentColor");
    icon.setAttribute("stroke-width", "2.2");
    icon.setAttribute("stroke-linecap", "round");
    icon.setAttribute("stroke-linejoin", "round");
    icon.setAttribute("aria-hidden", "true");
    icon.setAttribute("class", "btn__svg");
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", "M12 19V5m0 0-6 6m6-6 6 6");
    icon.append(path);
    const reduceMotion = window.matchMedia
      ? window.matchMedia("(prefers-reduced-motion: reduce)").matches
      : false;
    const button = el("button", {
      class: "v6-to-top",
      type: "button",
      "aria-label": "Back to top",
      title: "Back to top",
      onclick: () => {
        window.scrollTo({ top: 0, behavior: reduceMotion ? "auto" : "smooth" });
        // Dashboard views scroll an inner `.v6-dash`, not the window.
        for (const dash of document.querySelectorAll(".v6-dash")) {
          if (reduceMotion) dash.scrollTop = 0;
          else dash.scrollTo({ top: 0, behavior: "smooth" });
        }
      },
    }, icon);
    document.body.append(button);
    let ticking = false;
    const update = () => {
      ticking = false;
      const dashScrolled = Array.from(document.querySelectorAll(".v6-dash"))
        .some((node) => node.scrollTop > 200);
      const visible = window.scrollY > 600 || dashScrolled;
      button.classList.toggle("is-visible", visible);
      button.hidden = !visible;
      button.setAttribute("aria-hidden", visible ? "false" : "true");
    };
    // Scroll events do not bubble, so listen in the capture phase to also hear
    // the dashboard's inner scroller.
    document.addEventListener("scroll", () => {
      if (ticking) return;
      ticking = true;
      window.requestAnimationFrame(update);
    }, { capture: true, passive: true });
    update();
  }

  async function boot() {
    // Shared primitives load from native ES module; controller remains here during migration.
    const updateNetworkState = () => {
      document.documentElement.classList.toggle("is-offline", navigator.onLine === false);
      if (navigator.onLine === false) toast("Offline: network connection unavailable.", "warn");
      else if (document.documentElement.classList.contains("is-offline")) toast("Network connection restored.", "ok");
    };
    window.addEventListener("offline", updateNetworkState);
    window.addEventListener("online", updateNetworkState);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) updateActivityTitle(state.task);
      else if (state.task && state.task.running) document.title = `▶ ${baseTitle}`;
    });
    updateNetworkState();
    updateActivityTitle();
    restoreRoxxyUiState();
    syncHeaderHeight();
    initBackToTop();
    initHeaderShell();
    window.addEventListener("resize", syncHeaderHeight);
    // Menu items are real links, so right click / middle click / Ctrl+click
    // open them in a new tab. Plain left clicks stay in-app via the router.
    document.addEventListener("click", (event) => {
      if (event.defaultPrevented || event.button !== 0) return;
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const target = event.target instanceof Element
        ? event.target.closest("a[data-v6-view], a[data-v6-home], a[data-news-cat]")
        : null;
      if (!target || target.hasAttribute("download") || target.target === "_blank") return;
      if (target.origin && target.origin !== location.origin) return;
      event.preventDefault();
      const newsCat = target.getAttribute("data-news-cat");
      const targetView = newsCat ? "news" : (target.getAttribute("data-v6-view") || "home");
      if (newsCat) resetNewsCategory(state, newsCat === "adult" ? "adult" : "general");
      showView(targetView);
    });
    const taskChip = document.getElementById("v6-task-chip");
    if (taskChip) taskChip.addEventListener("click", () => showView("downloads"));

    let searchTimer = null;
    const searchInput = document.getElementById("v6-search-input");
    if (searchInput) {
      const findHome=homeFinder(searchInput);
      const applyHeaderSearch = () => {
        if(state.view==="home"){findHome();return;}
        state.q = searchInput.value;
        if (state.view === "series") {
          // Series owns a local title filter; searching must not bounce the
          // viewer into the Library grid.
          state.seriesQuery = searchInput.value;
          render();
          return;
        }
        if (state.q.trim() && state.view !== "library" && state.view !== "yourvideos") {
          showView("library");
        } else if (state.view === "yourvideos" && window.TorBoxYourVideos) {
          // The Your Videos module owns its own search field; re-rendering the
          // whole view on each keystroke would reset its filter state.
          window.TorBoxYourVideos.setSearch(state.q);
        } else {
          state.page = 1;
          render();
        }
      };
      searchInput.addEventListener("input", () => {
        clearTimeout(searchTimer);
        const view=state.view;
        searchTimer = setTimeout(()=>{if(view===state.view) applyHeaderSearch();}, 250);
      });
    }
    const syncBtn = document.getElementById("v6-sync-btn");
    if (syncBtn) syncBtn.addEventListener("click", () => runTask("sync"));
    const scanBtn = document.getElementById("v6-scan-btn");
    if (scanBtn) scanBtn.addEventListener("click", () => runTask("scan"));

    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        // Shell surfaces close first, then the search field clears itself.
        const header = document.querySelector(".v6-header");
        const openPanel = [...document.querySelectorAll(".v6-menu-panel")].find((p) => !p.hidden);
        const menuOpen = Boolean(header && header.classList.contains("is-menu-open"));
        if (openPanel || menuOpen) {
          const trigger = openPanel
            ? navPanelTrigger(openPanel.id)
            : document.getElementById("v6-more-btn");
          closeHeaderMenu();
          if (trigger) trigger.focus({ preventScroll: true });
          return;
        }
        if (document.querySelector(".v6-header.is-searching") && event.target !== searchInput) {
          setHeaderSearch(false);
          return;
        }
      }
      if (event.key === "Escape" && searchInput && event.target === searchInput) {
        clearTimeout(searchTimer);
        searchInput.value = "";
        state.q = "";
        if (state.view === "series") state.seriesQuery = "";
        if (state.view === "yourvideos" && window.TorBoxYourVideos) {
          window.TorBoxYourVideos.setSearch("");
        } else {
          state.page = 1;
          render();
        }
        searchInput.blur();
        return;
      }
      if (event.defaultPrevented || event.key !== "/") return;
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      const target = event.target;
      if (target && (
        target.tagName === "INPUT" || target.tagName === "TEXTAREA"
        || target.tagName === "SELECT" || target.isContentEditable
      )) return;
      if (state.view === "yourvideos") {
        const yvInput = document.getElementById("yv-search-input");
        if (!yvInput) return;
        event.preventDefault();
        yvInput.focus();
        yvInput.select();
        return;
      }
      if (state.view === "roxxy") {
        const input = document.getElementById("v6-roxxy-query");
        if (!input) return;
        event.preventDefault();
        input.focus();
        input.select();
        return;
      }
      if (searchInput) {
        event.preventDefault();
        // On a phone the field is collapsed to an icon, so open it first.
        if (window.matchMedia(HEADER_PHONE).matches) setHeaderSearch(true);
        searchInput.focus();
        searchInput.select();
      }
    });

    // Resolve the view from the URL path (e.g. /library, /discover/selected).
    // Legacy #/view bookmarks still work and are rewritten to a real path.
    const initialRoute = routeFromLocation();
    state.view = initialRoute.view;
    if (state.view === "library") applyLibraryFilterHash(initialRoute.filters);
    if (state.view === "discover") {
      state.discover.tab = initialRoute.tab || "mainstream";
      if (state.discover.tab === "drunkenslug") applyDiscoverDsRoute(initialRoute.ds);
    }
    if (state.view === "news") {
      state.news.category = initialRoute.tab === "adult" ? "adult" : "general";
    }
    if (!location.search && !initialRoute.alias) {
      syncRoute(state.view, state.discover.tab, "replace");
    }
    syncDocumentTitle(state.view);
    window.addEventListener("popstate", () => {
      const route = routeFromLocation();
      if (route.view === "library") applyLibraryFilterHash(route.filters);
      if (route.view === "discover") {
        state.discover.tab = route.tab || "mainstream";
        if (state.discover.tab === "drunkenslug") applyDiscoverDsRoute(route.ds);
      }
      if (route.view === "news") resetNewsCategory(state, route.tab === "adult" ? "adult" : "general");
      showView(route.view, { history: "none" });
      if (route.view === "discover") primeDiscoverTab(state.discover.tab);
    });

    state.bootLoading = true;
    render();
    await refreshBootstrap(true);
    state.bootLoading = false;
    if (state.view === "series" || BADGE_VIEWS.has(state.view)) await ensureFullCatalog();
    await loadTraktStatus();
    render();
    if (state.view === "discover") primeDiscoverTab(state.discover.tab);
    if (state.view === "news") loadNewsFeed(newsContext(), false);
    handleTraktReturn();
    handleFinderQueryParams();
    if (state.view === "downloads" && hasActiveDownloadsWork(state.downloads, state.task)) startDownloadsPoll();
    if (state.view === "trakt" && traktConnected()) loadTraktFeed(true);
  }

  function handleTraktReturn() {
    let params;
    try {
      params = new URLSearchParams(location.search);
    } catch (_) {
      return;
    }
    const flag = params.get("trakt");
    if (!flag) return;
    if (flag === "connected") {
      toast("Trakt account connected.");
      state.trakt.loadedTab = "";
      state.trakt.cache = { recommended: null, watchlist: null, liked: null };
      state.trakt.tab = "recommended";
      showView("trakt");
    } else if (flag === "error") {
      const reason = params.get("reason") || "";
      const text = reason === "denied"
        ? "Trakt authorization was cancelled."
        : reason === "state"
          ? "The Trakt session expired. Try connecting again."
          : "Could not connect to Trakt. Try again.";
      toast(text);
      loadTraktStatus().then(() => render());
    }
    // Drop the query string so a refresh does not repeat the toast.
    try {
      history.replaceState(null, "", location.pathname + location.hash);
    } catch (_) { /* ignore */ }
  }

  function handleFinderQueryParams() {
    let params;
    try {
      params = new URLSearchParams(location.search);
    } catch (_) {
      return;
    }
    const q = (params.get("finder_q") || "").trim();
    const mode = (params.get("finder_mode") || "").trim().toLowerCase();
    if (!q && !mode) return;
    if (mode === "manual") {
      state.discover.tab = "manual";
      state.discover.finder.manual.open = true;
      state.discover.finder.manual.q = q;
      state.discover.finder.manual.requestKey = "";
      showView("discover");
      if (q.length >= 2) runManualAvailability(false);
    } else if (q) {
      state.discover.tab = "mainstream";
      state.discover.cat = "general_movie";
      state.discover.q = q;
      showView("discover");
      loadDiscover(true);
    }
    try {
      history.replaceState(null, "", location.pathname + location.hash);
    } catch (_) { /* ignore */ }
  }

  // gui-v6.js is injected as a module after DOMContentLoaded has fired, so the
  // listener alone would never run. Start now when the DOM is already parsed.
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot, { once: true });
  } else {
    boot();
  }
})();
