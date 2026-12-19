import { toast as sharedToast, progressBar as sharedProgressBar, skeletonGrid as sharedSkeletonGrid } from "./core/v6-ui.js";
import { coverAttrs, coverSrc, coverUrlFrom } from "./core/cover.js";
import { canSendWebdl } from "./core/media-contract.js";
import { badgeRow, coverImage, fallbackNode, subLine, videoCard } from "./core/video-card.js";
import { renderCatalog } from "./core/discovery/catalog.js";
import { coverSearchNode, detailHead, detailInfo, detailPoster, detailSection, detailTagRow, setDetailCover } from "./core/discovery/detail.js";
import { downloadRequest } from "./core/discovery/download.js";
import { renderSeriesView } from "./views/series-entry.js";
import { renderDownloadsView, loadDownloadsView, hasActiveDownloadsWork } from "./views/downloads-entry.js";
import { renderSettingsView } from "./views/settings-entry.js";
import { renderIntelligenceView } from "./views/intelligence-entry.js";
import { renderStatsView } from "./views/stats-entry.js";
import { renderPlaylistsView } from "./views/playlists-entry.js";
import { renderTraktView, cancelTraktRequests } from "./views/trakt-entry.js";
import { renderHomeView, renderHomeContent } from "./views/home-entry.js";
import { renderLibraryView } from "./views/library-entry.js";
import { renderLibraryCard, renderLibraryContent } from "./views/library-grid.js";
import { renderLibraryFilters } from "./views/home-library-components.js";
import { cancelHomeRequests } from "./views/home-rails.js";
import { renderRoxxyView } from "./views/roxxy-native-entry.js";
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
import { sourceFactsNode, sourceLinkNode, groupedSourceNodes, capabilityNote } from "./components/source-display.js";
import { libraryStatusNode, withLibraryState, LIBRARY_STATES } from "./components/library-status.js";
import { libraryStatusMeta, operationStatusLabel, operationStatusTone, removalReasonLabel, statusToneClass, subtitleKindMeta, subtitleProviderStateText } from "./core/status.js";
import { runAsyncAction } from "./components/async-action.js";
import { createV6ApiClient } from "./core/v6-api-client.js";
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
    all: "Semua",
    general_movie: "Film",
    tv_show: "Serial TV",
    anime: "Anime",
    donghua: "Donghua",
    jav: "JAV",
    indo: "Indo",
    indo_movie: "Film Indo",
    english_adult: "English Adult",
    uncategorized: "Belum Kategori",
  };
  // Cover-reveal policy for GUI v6 cards: adult/regional categories keep the
  // cover hidden until hover or keyboard focus.  Mainstream movies, series,
  // anime, donghua (and Indonesian movies, which are not adult content) keep
  // the poster visible at rest.  Roxxy applies the same rule by source key.
  const HOVER_REVEAL_CATEGORIES = new Set(["jav", "english_adult", "indo"]);
  const HOVER_REVEAL_ROXXY_SOURCES = new Set(["jav", "english_adult", "onlyfans"]);
  const VIEWS = new Set([
    "home", "library", "yourvideos", "discover", "trakt", "series", "roxxy", "playlists",
    "downloads", "intelligence", "stats", "settings",
  ]);
  // Views that render discovery candidates with an IN/WAS/NOT IN LIBRARY badge.
  // Those badges match against the whole catalog, so the catalog is drained
  // before they are trusted (see the drain in `showView`).
  const BADGE_VIEWS = new Set(["home", "discover", "trakt"]);
  const TASKS = {
    sync: { path: "/api/tasks/sync-torbox", label: "Sinkronisasi TorBox Cloud" },
    scan: { path: "/api/tasks/scan-local", label: "Pemindaian folder lokal" },
    classify: { path: "/api/tasks/classify-pending", label: "Klasifikasi ulang" },
    enrich: { path: "/api/tasks/batch-enrich", label: "Enrich metadata" },
    enrichFilmAdult: { path: "/api/tasks/batch-enrich-film-adult", label: "Enrich film-adult" },
    subtitle: { path: "/api/tasks/batch-subtitle", label: "Pencarian subtitle" },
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
    ok: "aktif",
    cooldown: "jeda sementara",
    blocked: "terblokir",
    search_only: "hanya pencarian",
    disabled: "nonaktif",
    mode_unsupported: "mode tidak didukung",
  };
  // Registry-site search orders understood by adult_site_search.  Relevance is
  // the default because most public site searches are relevance-ranked.
  const FINDER_ORDERS = [
    ["relevance", "Relevan"],
    ["recent", "Terbaru"],
    ["popular", "Populer"],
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
    ["default", "Urutan sumber"],
    ["recent", "Terbaru"],
    ["size", "Ukuran terbesar"],
    ["title", "Judul A-Z"],
    ["year", "Tahun terbaru"],
    ["rating", "Rating tertinggi"],
  ];
  const ROXXY_CANCELABLE = new Set(["queued", "downloading", "starting", "running"]);
  let roxxyPersistTimer = 0;
  const SECRET_FIELDS = [
    { draft: "torbox", setting: "torbox_api_key", flag: "has_torbox_api_key", label: "TorBox API Key", hint: "Wajib untuk Sync Cloud, cache check, dan streaming.", docs: "https://torbox.app/settings?section=account", docsLabel: "TorBox Settings" },
    { draft: "tpdb", setting: "tpdb_api_key", flag: "has_tpdb_api_key", label: "ThePornDB API Key", hint: "Opsional untuk metadata English Adult dan JAV.", docs: "https://theporndb.net/user/api-tokens", docsLabel: "ThePornDB API Tokens" },
    { draft: "drunkenslug", setting: "drunkenslug_api_key", flag: "has_drunkenslug_api_key", label: "DrunkenSlug API Key", hint: "Indexer NZB utama untuk Adults Media Finder. Uji memanggil pencarian nyata, lalu membaca caps untuk kategori XXX (6000).", docs: "https://drunkenslug.com/apihelp", docsLabel: "DrunkenSlug API Help" },
    { draft: "nzbgeek", setting: "nzbgeek_api_key", flag: "has_nzbgeek_api_key", label: "NZBGeek API Key", hint: "Opsional, indexer NZB premium untuk episode baru. Uji dengan tombol Uji untuk membaca caps dan kategori XXX.", docs: "https://nzbgeek.info", docsLabel: "NZBGeek" },
    { draft: "nzbfinder", setting: "nzbfinder_api_key", flag: "has_nzbfinder_api_key", label: "NZBFinder API Key", hint: "Opsional. Hanya berfungsi pada akun NZBFinder premium; key akun gratis akan ditolak.", docs: "https://nzbfinder.ws", docsLabel: "NZBFinder" },
    { draft: "newznab", setting: "newznab_api_key", flag: "has_newznab_api_key", label: "Newznab API Key", hint: "Opsional. Dipasangkan dengan URL Newznab/Jackett di panel Indexer; Tes koneksi juga melaporkan kategori XXX.", urlDraft: "newznabUrl", docs: "https://github.com/Jackett/Jackett", docsLabel: "Jackett" },
    { draft: "prowlarr", setting: "prowlarr_api_key", flag: "has_prowlarr_api_key", label: "Prowlarr API Key", hint: "Opsional. Prowlarr menjembatani torrent dan NZB; Tes koneksi membaca daftar indexer dan kategori XXX.", urlDraft: "prowlarrUrl", docs: "https://prowlarr.com", docsLabel: "Prowlarr" },
    { draft: "opensubtitles", setting: "opensubtitles_api_key", flag: "has_opensubtitles_api_key", label: "OpenSubtitles API Key", hint: "Opsional, fallback subtitle EN/ID." },
    { draft: "trakt", setting: "trakt_client_id", flag: "has_trakt_client_id", label: "Trakt Client ID", hint: "Dibuat di app.trakt.tv/settings/apps. Daftarkan Redirect URI http://127.0.0.1:5050/api/trakt/callback. Tanpa Client Secret (PKCE).", docs: "https://app.trakt.tv/settings/apps", docsLabel: "Trakt Apps" },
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
    task: null,
    taskTimer: null,
    taskLabel: "",
    homeTop: { loading: false, loaded: false, error: "", region: "US", sections: [] },
    smart: {
      profile: null, loading: false, error: "",
      home: { loading: false, loaded: false, error: "", message: "", rails: [] },
    },
    discover: {
      tab: "mainstream",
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
        active: false,
        q: "", order: "newest",
        items: [], page: 1, hasMore: false, loading: false, pending: false,
        error: "", hint: "", message: "", configured: null, loadedKey: "",
        status: null, statusLoading: false, statusLoaded: false, statusError: "",
      },
      finder: {
        approved: false,
        sites: [], contentLabels: {}, kindLabels: {},
        sitesLoading: false, sitesLoaded: false, sitesError: "",
        siteId: "", siteIds: [], content: "all", q: "",
        order: "relevance",
        smart: true, smartApplied: false,
        items: [], loading: false, loaded: false, error: "",
        configured: null, message: "", page: 1, hasMore: false,
        manualSites: [], warnings: [], siteReport: [],
        loadedKey: "", pending: false,
        manual: {
          q: "", content: "all", open: false, loading: false, error: "",
          data: null, stage2: null, sent: new Set(), sending: "", requestKey: "",
        },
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
    },
    seriesCat: "all",
    seriesQuery: "",
    seriesGaps: false,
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
      },
      selectMode: false,
      selection: new Set(),
      pageIds: [],
      playlistTarget: "",
      newPlaylistName: "",
      busy: "",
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
      coverHealth: { busy: false, data: null, error: "", checkedAt: 0 },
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
  let busyIndicator = null;
  const clickBusyButtons = new Set();
  let clickCandidates = [];
  let heroCarouselDestroy = null;
  let heroSlideIndex = 0;
  const baseTitle = document.title;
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

  function ensureBusyIndicator() {
    if (busyIndicator && busyIndicator.isConnected) return busyIndicator;
    busyIndicator = el("div", {
      class: "v6-busy-indicator", role: "status", "aria-live": "polite",
      "aria-label": "Permintaan sedang diproses",
    },
      el("span", { class: "v6-spinner", "aria-hidden": "true" }),
      el("span", { text: "Memproses…" }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Batal pencarian",
        title: "Batalkan operasi pencarian atau analisis yang sedang berjalan",
        onclick: () => {
          if (apiClient) apiClient.cancelCancellable();
        },
      })
    );
    document.body.append(busyIndicator);
    return busyIndicator;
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
      ensureBusyIndicator();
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
  const { api } = apiClient;

  function jsonBody(obj) {
    return { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(obj || {}) };
  }

  const toast = sharedToast;
  // Shared module contracts: v6-toast-host, "aria-live": "polite", v6-toast--${tone}, role: "progressbar".
  // function skeletonGrid() and function confirmDialog() now live in core/v6-ui.js.

  function numberLabel(value) {
    const n = Number(value) || 0;
    return n.toLocaleString("id-ID");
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
    return String(text || "TM").trim().split(/\s+/).slice(0, 2).map((w) => w[0] || "").join("").toUpperCase() || "TM";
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
      : date.toLocaleString("id-ID", { dateStyle: "medium", timeStyle: "short" });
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
    download: "File", import: "Impor", importing: "Impor",
    metadata: "Meta", classification: "Kategori", cover: "Cover",
    subtitle: "Subtitles", auto_add: "Auto-add", completed: "Library",
    skipped: "Dilewati", queued: "Antre",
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
    const closeBtn = el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Tutup", "aria-label": "Tutup dialog" });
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
      const art = modalArtUrl(bodyEl);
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
    return { close };
  }

  function emptyState(title, note, actions) {
    return el("div", { class: "v6-empty" },
      el("p", { class: "v6-empty__title", text: title }),
      note ? el("p", { class: "v6-empty__note", text: note }) : null,
      actions ? el("div", { class: "v6-empty__actions" }, ...actions.filter(Boolean)) : null
    );
  }

  const skeletonGrid = sharedSkeletonGrid;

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
        el("div", { class: "v6-inline", style: "justify-content:flex-end" },
          el("button", { class: "v6-btn v6-btn--sm", type: "button", text: opts.cancelLabel || "Batal", onclick: () => finish(false) }),
          el("button", {
            class: "v6-btn v6-btn--sm " + (opts.danger === false ? "v6-btn--primary" : "v6-btn--danger"),
            type: "button",
            text: opts.confirmLabel || "Lanjutkan",
            onclick: () => finish(true),
          })
        )
      );
      dialog = openModal(opts.title || "Konfirmasi", body, () => {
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
        el("span", { class: "v6-row__title", text: title || "Tanpa judul" }),
        sub ? el("span", { class: "v6-row__sub", text: sub }) : null
      ),
      trailing ? el("div", { class: "v6-row__actions" }, ...(Array.isArray(trailing) ? trailing : [trailing])) : null
    );
  }

  function showView(view) {
    if (!VIEWS.has(view)) view = "home";
    state.view = view;
    state.page = 1;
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
    try {
      history.replaceState(null, "", `#/${view}`);
    } catch (_) { /* file:// or old browser */ }
    render();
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
  }

  /* ------------------------------ Data loading ---------------------------- */

  async function refreshBootstrap(showError) {
    // Legacy contract: api("/api/bootstrap?playlist_scope=all"); compact page adds limit.
    try {
      const data = await api("/api/bootstrap?playlist_scope=all&limit=250");
      state.bootError = "";
      state.items = Array.isArray(data.items) ? data.items : [];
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
      if (data.task) state.task = data.task;
      updateActivityTitle();
      syncTaskChip();
      if (state.task && state.task.running) startTaskWatch();
      return true;
    } catch (err) {
      state.bootError = err.message || "Gagal menghubungi server.";
      if (showError) toast(state.bootError, "error");
      return false;
    }
  }

  function startTaskWatch() {
    stopTaskWatch();
    state.taskTimer = setInterval(async () => {
      // Mirrors GUI v2: a hidden tab stops polling until it becomes visible
      // again, so the background task never blocks on an unused client.
      if (document.hidden) return;
      try {
        const data = await api("/api/task/status");
        state.task = data.task || null;
        if (data.stats) state.stats = data.stats;
        syncTaskChip();
        if (!state.task || !state.task.running) {
          stopTaskWatch();
          const finishedTask = state.task || {};
          const label = state.taskLabel || "Tugas latar";
          state.taskLabel = "";
          const failed = /fail|error|gagal/i.test(String(finishedTask.message || ""));
          toast(
            failed ? (finishedTask.message || `${label} gagal.`) : `${label} selesai`,
            failed ? "error" : "ok"
          );
          syncTaskChip();
          await refreshBootstrap(false);
          if (finishedTask.task_type === "subtitle_quality_audit") {
            await loadSubtitleAuditResults();
          }
          if (state.view === "downloads") loadDownloads();
          else if (state.downloads.lastLoaded) loadDownloads();
          if (["home", "library", "series", "stats"].includes(state.view)) render();
          else if (state.view === "yourvideos" && window.TorBoxYourVideos) window.TorBoxYourVideos.refresh(yvViewContext());
        } else if (state.view === "downloads") {
          render();
        }
        updateActivityTitle(state.task);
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

  function syncTaskChip() {
    const chip = document.getElementById("v6-task-chip");
    if (!chip) return;
    const task = state.task;
    const running = Boolean(task && task.running);
    chip.hidden = !running;
    if (!running) return;
    const total = Number(task.total) || 0;
    const current = Number(task.current) || 0;
    const p = total > 0 ? `${Math.round(pct(current, total))}%` : "";
    const label = task.message || task.task_type || "Tugas berjalan";
    chip.textContent = `${label}${p ? ` · ${p}` : ""}`;
    chip.title = label;
  }

  async function runTask(kind) {
    const task = TASKS[kind];
    if (!task) return;
    if (state.task && state.task.running) {
      toast("Tugas lain masih berjalan. Tunggu sampai selesai.", "warn");
      return;
    }
    try {
      const data = await api(task.path, jsonBody({ auto_enrich: false }));
      state.task = data.task || state.task;
      state.taskLabel = task.label;
      syncTaskChip();
      startTaskWatch();
      toast(`${task.label} dimulai`, "ok");
      state.downloads.lastLoaded = 0;
      if (state.view === "downloads") loadDownloads();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  /* ------------------------------ Detail modal ---------------------------- */

  async function playExternal(item, player) {
    try {
      const body = player ? { player } : {};
      const res = await api(`/api/media/${item.id}/play`, jsonBody(body));
      toast(res.message || "Memutar di pemutar eksternal...");
    } catch (err) {
      toast(err.message);
      // A missing VLC/MPV is common on fresh installs; do not leave the user
      // at a dead end when the browser can still play the stream.
      if (await confirmDialog({
        title: "Pemutar eksternal gagal",
        message: `${err.message}\n\nBuka pemutar Web di browser sekarang?`,
        confirmLabel: "Buka pemutar Web",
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
    (info.subtitles || []).forEach((tr, idx) => {
      video.append(el("track", { kind: "subtitles", srclang: tr.language, label: tr.label, src: tr.vtt_url, default: idx === 0 }));
    });
    // Tracks must be attached before the source so the browser loads them.
    video.src = info.url;
    const resume = Number(info.watch_position_sec || 0);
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
      if (final && typeof navigator.sendBeacon === "function") {
        const body = new Blob([JSON.stringify(payload)], { type: "application/json" });
        if (navigator.sendBeacon(`/api/media/${item.id}/progress`, body)) return;
      }
      api(`/api/media/${item.id}/progress`, jsonBody(payload)).catch(() => {});
    };
    video.addEventListener("timeupdate", () => save(false));
    video.addEventListener("pause", () => { if (!closing) save(true); });
    video.addEventListener("ended", () => { if (!closing) save(true); });
    const note = el("p", { style: "color:var(--v6-text-muted);font-size:var(--v6-text-xs);margin-top:10px", text: "Jika codec MKV/HEVC tidak didukung browser, gunakan tombol Putar VLC/MPV." });
    const fallback = el("div", { class: "v6-inline", style: "margin-top:10px" },
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Coba VLC/MPV",
        onclick: () => playExternal(item),
      })
    );
    video.addEventListener("error", () => {
      note.textContent = "Browser tidak dapat memutar sumber ini (codec atau jaringan). Coba VLC/MPV atau unduh filenya.";
    });
    video.addEventListener("stalled", () => {
      if (!video.readyState) note.textContent = "Stream lambat merespons. Tunggu sebentar atau coba VLC/MPV.";
    });
    openModal(item.title || item.file_name, el("div", null, video, note, fallback), () => {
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
        return `Subtitle tersedia: ${label.join(", ")}`;
      }
    }
    const languages = subtitleLanguagesFor(item);
    if (languages.length) {
      return `Subtitle tersedia: ${languages.map((lang) => String(lang).toUpperCase()).join(", ")}`;
    }
    return item.has_subtitle ? "Subtitle tersedia (bahasa belum tercatat)." : "Belum ada subtitle terdeteksi.";
  }

  // Only external files can be rewritten in place; embedded tracks belong to the video.
  function subtitleShiftRow(item, onDone) {
    const shiftable = (Array.isArray(item.subtitle_tracks) ? item.subtitle_tracks : [])
      .filter((track) => track && track.source === "external" && (track.language === "en" || track.language === "id"));
    if (!shiftable.length) return null;
    const seen = new Set();
    const select = el("select", { class: "v6-input", "aria-label": "Bahasa subtitle yang digeser" });
    shiftable.forEach((track) => {
      if (seen.has(track.language)) return;
      seen.add(track.language);
      select.append(el("option", {
        value: track.language,
        text: `${String(track.language).toUpperCase()} · ${subtitleKindMeta(track.kind).label}`,
      }));
    });
    const note = el("p", { class: "v6-panel__note", text: "Geser timing bila subtitle terlalu cepat atau lambat. Satu cadangan .bak disimpan." });
    const shift = (offset, button) => runAsyncAction(button, async () => {
      const res = await api(`/api/media/${item.id}/subtitle/${select.value}/shift`, jsonBody({ offset_ms: offset }));
      const signed = `${res.offset_ms > 0 ? "+" : ""}${res.offset_ms}`;
      note.textContent = `Timing ${String(res.language).toUpperCase()} digeser ${signed} ms. Cadangan .bak: ${res.backup ? "ya" : "tidak"}. Muat ulang pemutar agar berlaku.`;
      toast(`Timing ${String(res.language).toUpperCase()} digeser ${signed} ms`);
      if (typeof onDone === "function") onDone(res);
    }, { busyText: "Menggeser..." }).catch((err) => {
      note.textContent = err.message;
    });
    return el("div", null, note,
      el("div", { class: "v6-inline" },
        select,
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "−0,5 dtk",
          title: "Majukan subtitle 500 ms",
          onclick: (e) => shift(-500, e.currentTarget),
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "+0,5 dtk",
          title: "Mundurkan subtitle 500 ms",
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
          ? `Subtitle ${language.toUpperCase()} sudah tersedia${trackCount ? ` (${trackCount} track)` : ""}`
          : `Subtitle ${language.toUpperCase()} ditemukan`);
        return true;
      }, { busyText: "Mencari..." });
    } catch (err) {
      // Fase 11.11: a failed lookup names the provider problem when there is one
      // (jeda setelah limit / error), so "tidak ditemukan" is not the only story.
      const providers = Array.isArray(err && err.data && err.data.providers) ? err.data.providers : [];
      const degraded = providers
        .filter((provider) => provider && provider.status && provider.status !== "ok")
        .map(subtitleProviderStateText)
        .join(" · ");
      toast(degraded ? `${err.message} Status provider: ${degraded}.` : err.message);
      return false;
    }
  }

  const AUDIT_STATUS_LABEL = {
    healthy: "Sehat", warning: "Perlu dicek", invalid: "Bermasalah",
    not_applicable: "Embedded", not_available: "Belum ada subtitle",
  };

  const AUDIT_BADGE_TEXT = {
    healthy: "SUBQ OK", warning: "SUBQ CEK", invalid: "SUBQ BAD",
    not_applicable: "SUBQ EMB", not_available: "SUBQ N/A",
  };

  const PROCESS_STAGE_LABEL = {
    download: "File tersedia / unduhan", auto_add: "Auto-add ke Library",
    metadata: "Metadata", classification: "Klasifikasi", cover: "Cover", subtitle: "Subtitle",
  };

  function renderAuditResult(host, result) {
    if (!result) {
      host.replaceChildren(el("p", { class: "v6-panel__note", text: "Hasil audit tidak tersedia." }));
      return;
    }
    const tracks = Array.isArray(result.tracks) ? result.tracks : [];
    const nodes = [el("p", { class: "v6-panel__note", text: `Status: ${AUDIT_STATUS_LABEL[result.status] || result.status || "-"} · ${numberLabel(tracks.length)} track` })];
    tracks.forEach((track) => {
      const issues = Array.isArray(track.issues) && track.issues.length ? ` · ${numberLabel(track.issues.length)} catatan` : "";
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
        toast("Bahasa subtitle tidak tercatat; pilih Cari Sub EN atau ID di atas.");
        return;
      }
      await api(`/api/media/${item.id}/subtitle/${language}`, jsonBody({}));
    } else if (stage === "classification") {
      const data = await api("/api/tasks/classify-pending", jsonBody({}));
      adoptTask(data, "Klasifikasi ulang");
    }
    await refreshBootstrap(false);
    if (onRefresh) await onRefresh();
    toast("Percobaan ulang dijalankan");
  }

  function renderProcessHistory(host, events, item, onRefresh) {
    if (!events.length) {
      host.replaceChildren(el("p", { class: "v6-panel__note", text: "Belum ada riwayat proses untuk item ini." }));
      return;
    }
    host.replaceChildren(...events.slice().reverse().map((event) => {
      const status = String(event.status || "info").toLowerCase();
      const retryable = ["metadata", "cover", "subtitle", "classification"].includes(event.stage)
        && ["failed", "missing", "needs_review", "pending"].includes(status);
      const trailing = el("div", { class: "v6-inline" }, pill(status));
      if (retryable) {
        const language = String(event.language || "").toLowerCase();
        if (event.stage === "subtitle" && !["en", "id"].includes(language)) {
          trailing.append(
            el("button", {
              class: "v6-btn v6-btn--sm", type: "button", text: "Cari EN",
              onclick: (e) => runStageRetry(item, event.stage, "en", onRefresh, e.currentTarget),
            }),
            el("button", {
              class: "v6-btn v6-btn--sm", type: "button", text: "Cari ID",
              onclick: (e) => runStageRetry(item, event.stage, "id", onRefresh, e.currentTarget),
            })
          );
        } else {
          trailing.append(el("button", {
            class: "v6-btn v6-btn--sm", type: "button", text: "Coba lagi",
            onclick: (e) => runStageRetry(item, event.stage, language, onRefresh, e.currentTarget),
          }));
        }
      }
      return row(
        PROCESS_STAGE_LABEL[event.stage] || event.stage || "Proses",
        [event.message, event.source ? `Sumber: ${event.source}` : "", event.created_at || ""].filter(Boolean).join(" · "),
        trailing
      );
    }));
  }

  function runStageRetry(item, stage, language, onRefresh, button) {
    const run = async () => {
      await retryProcessStage(item, stage, language, onRefresh);
    };
    const done = button ? runAsyncAction(button, run, { busyText: "Memproses..." }) : run();
    return done.catch((err) => toast(err.message));
  }

  function renderClassificationHistory(host, history) {
    const rows = Array.isArray(history) ? history : [];
    if (!rows.length) {
      host.replaceChildren(el("p", { class: "v6-panel__note", text: "Belum ada riwayat klasifikasi untuk item ini." }));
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
      ? `${Math.round(Number(result.category_confidence) * 100)}% yakin`
      : "";
    const signals = Array.isArray(result.signals) ? result.signals : [];
    const warnings = Array.isArray(result.warnings) ? result.warnings : [];
    host.replaceChildren(
      el("p", { class: "v6-panel__note", text: `Rekomendasi: ${CAT_LABELS[detected] || "Perlu tinjauan"}${confidence ? ` (${confidence})` : ""}` }),
      el("p", { class: "v6-panel__note", text: signals.length ? `Sinyal: ${signals.join(", ")}` : "Tidak ada sinyal kuat." }),
      el("p", { class: "v6-panel__note", text: warnings.length ? `Peringatan: ${warnings.join("; ")}` : "Tanpa peringatan." })
    );
  }

  function ratingStars(item, onSaved) {
    const row = el("div", { class: "v6-stars", role: "group", "aria-label": "Rating bintang" });
    const current = Number(item.rating_star) || 0;
    for (let i = 1; i <= 5; i += 1) {
      const star = el("button", {
        class: "v6-star" + (i <= current ? " is-on" : ""),
        type: "button", "aria-label": `${i} bintang`, text: "★",
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          const res = await api(`/api/media/${item.id}/rating`, jsonBody({ rating_star: i }));
          Object.assign(item, res.item || {});
          [...row.children].forEach((child, idx) => child.classList.toggle("is-on", idx < i));
          toast(`Rating ${i} bintang disimpan`);
          if (onSaved) onSaved(i);
        }, { busyText: "Menyimpan..." }).catch((err) => toast(err.message)),
      });
      row.append(star);
    }
    return row;
  }

  function relatedCard(item, opener) {
    const title = item.title || item.file_name || "Tanpa judul";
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
      "aria-label": `Buka ${title}`,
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
      return el("div", { class: "v6-cast" }, avatar,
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
      toast("Kunci trailer tidak valid.");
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
      text: "Trailer dimuat dari YouTube (pemutar pihak ketiga)." });
    const link = el("a", {
      class: "v6-btn v6-btn--sm", text: "Buka di YouTube",
      href: `https://www.youtube.com/watch?v=${key}`,
      target: "_blank", rel: "noopener noreferrer",
    });
    openModal(item.trailer_name || `Trailer — ${item.title || item.file_name}`,
      el("div", { class: "v6-trailer" }, frame, note, el("div", { class: "v6-inline" }, link)));
  }

  async function openMediaDetail(item) {
    try {
      const detail = await api(`/api/media/${item.id}`);
      if (detail && detail.item) item = { ...item, ...detail.item };
    } catch (_) {
      // Compact bootstrap record remains usable when detail request fails.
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

    const subtitleLine = el("p", { class: "v6-panel__note", text: subtitleSummary(item) });
    const subtitleExtras = el("div");
    const paintSubtitleExtras = () => {
      const row = subtitleShiftRow(item, paintSubtitleLineSafe);
      subtitleExtras.replaceChildren(...(row ? [row] : []));
    };
    const paintSubtitleLineSafe = () => { subtitleLine.textContent = subtitleSummary(item); };
    const paintSubtitleLine = () => { paintSubtitleLineSafe(); paintSubtitleExtras(); };
    paintSubtitleExtras();

    const torboxStatusLine = el("p", { class: "v6-panel__note", hidden: true });
    let torboxButton = null;
    if (item.source_type === "cloud" && item.torbox_item_id) {
      torboxButton = el("button", {
        class: "v6-btn", type: "button", text: "Status TorBox",
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          torboxStatusLine.hidden = false;
          torboxStatusLine.textContent = "Memeriksa status TorBox...";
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
            ? `${match.library_message || match.download_state || match.library_stage || "Aktif"}${match.progress != null ? ` · ${Number(match.progress).toFixed(1)}%` : ""}`
            : "Tidak ada tugas aktif di monitor. Item ini tersimpan sebagai sumber TorBox Cloud.";
        }, { busyText: "Memeriksa..." }).catch((err) => {
          torboxStatusLine.textContent = `Status TorBox gagal dibaca: ${err.message}`;
        }),
      });
    }

    const actions = el(
      "div",
      { style: "display:flex;flex-wrap:wrap;gap:8px;margin-top:14px" },
      el("button", { class: "v6-btn v6-btn--primary", type: "button", text: "Putar VLC/MPV", onclick: () => playExternal(item) }),
      el("button", { class: "v6-btn", type: "button", text: "Putar di Browser", onclick: () => openBrowserPlayer(item) }),
      el("button", {
        class: "v6-btn", type: "button", text: item.is_watched ? "Sudah Ditonton" : "Tandai Ditonton",
        onclick: async (e) => {
          const btn = e.currentTarget;
          const next = item.is_watched ? 0 : 1;
          try {
            await api(`/api/media/${item.id}/watched`, jsonBody({ is_watched: next }));
            item.is_watched = next;
            btn.textContent = next ? "Sudah Ditonton" : "Tandai Ditonton";
            toast(next ? "Ditandai sudah ditonton" : "Ditandai belum ditonton");
          } catch (err) { toast(err.message); }
        },
      }),
      el("button", {
        class: "v6-btn", type: "button", text: "Cari Sub ID",
        onclick: async (e) => {
          if (await findSubtitle(item, "id", e.currentTarget)) paintSubtitleLine();
        },
      }),
      el("button", {
        class: "v6-btn", type: "button", text: "Cari Sub EN",
        onclick: async (e) => {
          if (await findSubtitle(item, "en", e.currentTarget)) paintSubtitleLine();
        },
      }),
      el("button", {
        class: "v6-btn", type: "button", text: "Enrich Meta",
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          const res = await api(`/api/media/${item.id}/enrich`, jsonBody({}));
          Object.assign(item, res.item || {});
          toast("Metadata diperbarui");
          reopen();
        }, { busyText: "Memproses..." }).catch((err) => toast(err.message)),
      }),
      el("button", {
        class: "v6-btn", type: "button", text: "Cari Rilis / Upgrade",
        onclick: () => openReleaseSearch(item, {
          category: item.content_category || state.discover.cat,
          query: item.series_title || item.title || item.file_name || "",
          season: item.season_num || 1,
          episode: item.episode_num || null,
          replaceMediaId: item.id,
        }),
      }),
      el("a", {
        class: "v6-btn", href: `/api/media/${item.id}/remote-m3u`, text: "M3U Remote",
        title: "Unduh playlist M3U item ini untuk pemutar remote/mobile",
      })
    );
    if (torboxButton) actions.append(torboxButton);

    const facts = [];
    if (item.year) facts.push(String(item.year));
    if (item.content_category) facts.push(CAT_LABELS[item.content_category] || item.content_category);
    if (item.file_size) facts.push(formatBytes(item.file_size));
    if (item.source_type) facts.push(item.source_type === "cloud" ? "TorBox Cloud" : "Lokal");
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
      class: "v6-input", type: "url", placeholder: "URL poster manual (https://...)",
      "aria-label": "URL poster manual",
    });
    const auditHost = el("div", { class: "v6-tool__result" });
    const historyHost = el("div", { class: "v6-tool__result" });

    const coverTool = el("section", { class: "v6-tool" },
      el("h3", { class: "v6-tool__title", text: "Cover" }),
      el("div", { class: "v6-inline" },
        posterInput,
        el("button", {
          class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Simpan poster",
          onclick: async (e) => {
            const url = posterInput.value.trim();
            if (!url) { toast("Isi URL poster lebih dulu."); return; }
            runAsyncAction(e.currentTarget, async () => {
              const res = await api(`/api/media/${item.id}/poster/manual`, jsonBody({ poster_url: url }));
              Object.assign(item, res.item || {});
              toast("Poster manual disimpan");
              reopen();
            }, { busyText: "Menyimpan..." }).catch((err) => toast(err.message));
          },
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Cari cover",
          onclick: (e) => runAsyncAction(e.currentTarget, async () => {
            const res = await api(`/api/media/${item.id}/poster/retry`, jsonBody({}));
            Object.assign(item, res.item || {});
            if (res.ok) {
              toast("Cover berhasil dimuat");
              reopen();
            } else {
              toast((res.result && res.result.poster_error) || "Cover tidak ditemukan");
            }
          }, { busyText: "Mencari..." }).catch((err) => toast(err.message)),
        }),
        item.poster_is_manual ? el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Poster otomatis",
          onclick: (e) => runAsyncAction(e.currentTarget, async () => {
            const res = await api(`/api/media/${item.id}/poster/automatic`, jsonBody({}));
            Object.assign(item, res.item || {});
            toast(res.ok ? "Poster otomatis dipulihkan" : ((res.result && res.result.poster_error) || "Poster otomatis tidak ditemukan"));
            reopen();
          }, { busyText: "Memproses..." }).catch((err) => toast(err.message)),
        }) : null
      )
    );

    const subtitleTool = el("section", { class: "v6-tool" },
      el("h3", { class: "v6-tool__title", text: "Audit subtitle" }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Audit subtitle",
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          const data = await api("/api/subtitle-quality/audit", jsonBody({ media_ids: [item.id] }));
          renderAuditResult(auditHost, (data.results || [])[0]);
        }, { busyText: "Mengaudit..." }).catch((err) => toast(err.message)),
      }),
      auditHost
    );

    const refreshHistory = async () => {
      historyHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Memuat riwayat proses..." }));
      try {
        const data = await api(`/api/media/${item.id}/process-history`);
        renderProcessHistory(historyHost, data.events || [], item, refreshHistory);
      } catch (err) {
        historyHost.replaceChildren(el("p", { class: "v6-panel__note", text: err.message }));
      }
    };

    const historyTool = el("section", { class: "v6-tool v6-tool--wide" },
      el("h3", { class: "v6-tool__title", text: "Riwayat proses" }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Segarkan riwayat",
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          await refreshHistory();
        }, { busyText: "Memuat..." }),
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
    const metaTitle = metadataField("Judul", "title");
    const metaSeries = metadataField("Serial", "series_title");
    const metaSeason = metadataField("Season", "season_num");
    const metaEpisode = metadataField("Episode", "episode_num");
    const metaCode = metadataField("Kode", "code_id");
    const metaYear = metadataField("Tahun", "year");
    const metaRuntime = metadataField("Durasi (menit)", "runtime");
    const metaStudio = metadataField("Studio", "studio");
    const metaCategory = selectInput(
      Object.entries(CAT_LABELS).filter(([key]) => key !== "all"),
      item.content_category || "uncategorized", () => {}, "Kategori"
    );
    const metaPlot = el("textarea", {
      class: "v6-input v6-input--area", rows: 3, "aria-label": "Sinopsis",
    }, item.plot || "");

    const metadataTool = el("section", { class: "v6-tool v6-tool--wide" },
      el("h3", { class: "v6-tool__title", text: "Edit metadata" }),
      el("div", { class: "v6-curate" },
        metaTitle.node, metaSeries.node, settingsField("Kategori", metaCategory),
        metaSeason.node, metaEpisode.node, metaCode.node, metaYear.node,
        metaRuntime.node, metaStudio.node,
        el("div", { class: "v6-curate__full" }, settingsField("Sinopsis", metaPlot))
      ),
      el("div", { class: "v6-inline" },
        el("button", {
          class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Simpan metadata",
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
            toast("Metadata disimpan");
            reopen();
          }, { busyText: "Menyimpan..." }).catch((err) => toast(err.message)),
        })
      )
    );

    const classNormalized = el("input", {
      class: "v6-input", type: "text",
      value: item.title || item.series_title || item.file_name || "",
      "aria-label": "Judul ternormalisasi",
    });
    const classCategory = selectInput(
      Object.entries(CAT_LABELS).filter(([key]) => key !== "all" && key !== "uncategorized"),
      item.content_category && item.content_category !== "uncategorized" ? item.content_category : "general_movie",
      () => {},
      "Kategori klasifikasi"
    );
    const classLock = el("input", {
      type: "checkbox",
      checked: item.classification_locked == null ? true : Boolean(Number(item.classification_locked)),
      "aria-label": "Kunci klasifikasi",
    });
    const classPreview = el("div", { class: "v6-tool__result" });

    const classificationTool = el("section", { class: "v6-tool" },
      el("h3", { class: "v6-tool__title", text: "Klasifikasi manual" }),
      el("div", { class: "v6-inline" }, classNormalized, classCategory),
      el("label", { class: "v6-toggle-row" },
        classLock,
        el("span", { text: "Kunci klasifikasi (jangan ditimpa otomatis)" })
      ),
      classPreview,
      el("div", { class: "v6-inline" },
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Pratinjau",
          onclick: (e) => runAsyncAction(e.currentTarget, async () => {
            classPreview.replaceChildren(el("p", { class: "v6-panel__note", text: "Menjalankan klasifikasi..." }));
            const data = await api(`/api/media/${item.id}/classification/preview`, jsonBody({
              normalized_title: classNormalized.value.trim(),
            }));
            const result = data.result || {};
            renderClassificationPreview(classPreview, result);
            if (result.detected_category && CAT_LABELS[result.detected_category]) {
              classCategory.value = result.detected_category;
            }
          }, { busyText: "Memproses..." }).catch((err) => {
            classPreview.replaceChildren(el("p", { class: "v6-panel__note", text: `Gagal pratinjau: ${err.message}` }));
          }),
        }),
        el("button", {
          class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Simpan klasifikasi",
          onclick: (e) => runAsyncAction(e.currentTarget, async () => {
            const res = await api(`/api/media/${item.id}/classification/apply`, jsonBody({
              category: classCategory.value,
              normalized_title: classNormalized.value.trim(),
              lock: classLock.checked,
              note: "Manual confirmation from GUI v6",
            }));
            Object.assign(item, res.item || {});
            toast(`Kategori disimpan: ${CAT_LABELS[classCategory.value] || classCategory.value}`);
            reopen();
          }, { busyText: "Menyimpan..." }).catch((err) => toast(err.message)),
        })
      )
    );

    const classHistoryHost = el("div", { class: "v6-tool__result" });
    const classificationHistoryTool = el("section", { class: "v6-tool" },
      el("h3", { class: "v6-tool__title", text: "Riwayat klasifikasi" }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Muat riwayat",
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          classHistoryHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Memuat riwayat..." }));
          const data = await api(`/api/media/${item.id}/classification/history`);
          renderClassificationHistory(classHistoryHost, data.history || []);
        }, { busyText: "Memuat..." }).catch((err) => {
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
            "aria-label": `Hapus dari ${pl.name || "playlist"}`,
            onclick: (e) => runAsyncAction(e.currentTarget, async () => {
              await api(`/api/playlists/${pl.id}/items/${item.id}`, { method: "DELETE" });
              await refreshBootstrap(false);
              toast(`Dihapus dari "${pl.name || "playlist"}"`);
              mountPlaylistTool();
            }).catch((err) => toast(err.message)),
          })
        ))));
      } else {
        nodes.push(el("p", { class: "v6-panel__note", text: "Item ini belum ada di playlist mana pun." }));
      }
      if (available.length) {
        const select = selectInput(
          available.map((pl) => [String(pl.id), pl.name || "Tanpa Nama"]),
          String(available[0].id), () => {}, "Playlist tujuan"
        );
        nodes.push(el("div", { class: "v6-inline" },
          select,
          el("button", {
            class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Tambahkan",
            onclick: async (e) => {
              const target = Number(select.value);
              if (!target) { toast("Pilih playlist tujuan lebih dulu."); return; }
              runAsyncAction(e.currentTarget, async () => {
                const res = await api(`/api/playlists/${target}/items`, jsonBody({ media_ids: [item.id] }));
                adoptTask(res, "Menambah item ke playlist");
                await refreshBootstrap(false);
                toast("Item ditambahkan ke playlist");
                mountPlaylistTool();
              }, { busyText: "Menambah..." }).catch((err) => toast(err.message));
            },
          })
        ));
      } else if (mine.length) {
        nodes.push(el("p", { class: "v6-panel__note", text: "Item ini sudah ada di semua playlist." }));
      }
      nodes.push(el("div", { class: "v6-inline" },
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Playlist baru",
          onclick: async () => {
            const name = window.prompt("Nama playlist baru:", `${item.title || "Item"} playlist`);
            if (!name || !name.trim()) return;
            try {
              const res = await api("/api/playlists", jsonBody({ name: name.trim(), media_ids: [item.id] }));
              adoptTask(res, `Membuat playlist ${name.trim()}`);
              await refreshBootstrap(false);
              toast(`Playlist "${name.trim()}" sedang dibuat`);
              mountPlaylistTool();
            } catch (err) {
              toast(err.message);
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
    if (state.playlists.length) mountPlaylistTool();

    const dangerTool = el("section", { class: "v6-tool v6-tool--danger" },
      el("h3", { class: "v6-tool__title", text: "Hapus permanen" }),
      el("p", { class: "v6-panel__note", text: "Menghapus file dari penyimpanan lokal/TorBox Cloud sekaligus baris database." }),
      el("button", {
        class: "v6-btn v6-btn--sm v6-btn--danger", type: "button", text: "Hapus item",
        onclick: async (e) => {
          if (!await confirmDialog({
            title: "Hapus permanen",
            message: `Hapus permanen "${item.title || item.file_name}"?`,
            confirmLabel: "Hapus permanen",
          })) return;
          runAsyncAction(e.currentTarget, async () => {
            const res = await api(`/api/media/${item.id}/delete-physical`, jsonBody({ delete_local: true, delete_remote: true }));
            toast(res.message || "Item dihapus permanen");
            if (modal) modal.close();
            await refreshBootstrap(false);
            render();
          }, { busyText: "Menghapus..." }).catch((err) => toast(err.message));
        },
      })
    );

    const relatedHost = el("div", { class: "v6-tool__result" });
    let relatedLoaded = false;
    const relatedTool = el("section", { class: "v6-tool v6-tool--wide" },
      el("h3", { class: "v6-tool__title", text: "Video terkait" }),
      el("p", {
        class: "v6-panel__note",
        text: "Berdasarkan genre, pemain, studio, dan metadata katalog. Hasil katalog hanya tautan metadata; tidak ada unduhan otomatis.",
      }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Temukan video terkait",
        onclick: (e) => {
          const btn = e.currentTarget;
          return runAsyncAction(btn, async () => {
            relatedHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Mencari video terkait..." }));
            const data = await api(`/api/media/${item.id}/related?limit=8`);
            const library = Array.isArray(data.library) ? data.library : [];
            const sections = [];
            if (library.length) {
              sections.push(
                el("p", { class: "v6-panel__note", text: "Dari Library" }),
                relatedGrid(library, (row) => {
                  if (modal) modal.close();
                  openMediaDetail(row);
                })
              );
            }
            if (!sections.length) {
              sections.push(el("p", {
                class: "v6-panel__note",
                text: "Belum ada video terkait yang cocok. Tambahkan genre, pemain, atau studio pada metadata item untuk hasil yang lebih baik.",
              }));
            }
            relatedLoaded = true;
            btn.textContent = "Muat ulang video terkait";
            relatedHost.replaceChildren(...sections);
          }).catch((err) => {
            relatedHost.replaceChildren(el("p", { class: "v6-panel__note", text: err.message }));
          });
        },
      }),
      relatedHost
    );

    const tools = el("div", { class: "v6-detail-tools" },
      metadataTool, classificationTool, classificationHistoryTool, playlistTool,
      coverTool, subtitleTool, historyTool, relatedTool, dangerTool
    );

    const rich = isRichDetailItem(item);
    const trailerButton = rich && trailerKeyValid(item.trailer_key)
      ? el("button", {
        class: "v6-btn v6-btn--primary", type: "button", text: "Putar Trailer",
        onclick: () => openTrailerModal(item),
      })
      : null;
    if (trailerButton) actions.prepend(trailerButton);

    const richMeta = rich
      ? el("div", { class: "v6-richmeta" },
        item.rating
          ? el("span", { class: "v6-tmdbbadge", title: "Rating TMDB" },
            el("span", { class: "v6-tmdbbadge__star", text: "★" }),
            el("span", { text: Number(item.rating).toFixed(1) }),
            el("span", { class: "v6-tmdbbadge__label", text: "TMDB" }))
          : null,
        item.age_rating
          ? el("span", { class: ageChipClass(item.age_rating), text: item.age_rating })
          : null)
      : null;

    const castBlock = castRowBlock(item);

    const info = el(
      "div",
      null,
      el("p", { style: "color:var(--v6-text-muted);font-size:var(--v6-text-sm);margin:0 0 8px;overflow-wrap:anywhere", text: facts.join(" · ") }),
      richMeta,
      ratingStars(item, () => { if (state.library.sort === "rating") render(); }),
      el("p", { style: "font-size:var(--v6-text-base);line-height:var(--v6-leading);color:#cbd5e1", text: item.plot || "Belum ada sinopsis." }),
      castBlock,
      (Array.isArray(item.genres) && item.genres.length) || (!rich && Array.isArray(item.actresses) && item.actresses.length)
        ? el("div", { class: "v6-tagrow" },
          ...(Array.isArray(item.genres) ? item.genres : []).filter(Boolean).slice(0, 8)
            .map((genre) => el("span", { class: "v6-tag", text: genre })),
          ...(rich ? [] : (Array.isArray(item.actresses) ? item.actresses : [])).filter(Boolean).slice(0, 8)
            .map((name) => el("span", { class: "v6-tag", text: name }))
        )
        : null,
      subtitleLine,
      subtitleExtras,
      torboxButton ? torboxStatusLine : null,
      actions,
      tools
    );
    modal = openModal(item.title || item.file_name, el("div", { class: "v6-modal__detail" }, poster, info));
    refreshHistory();
  }

  /* --------------------------- Catalog & series --------------------------- */

  function mediaCard(item, selectable) {
    return renderLibraryCard(libraryContext(), item, selectable);
  }

  function passesLibraryFilters(item) {
    const f = state.library.filters;
    if (state.cat !== "all" && item.content_category !== state.cat) return false;

    const q = state.q.trim().toLowerCase();
    if (q) {
      const extras = [
        ...(Array.isArray(item.genres) ? item.genres : []),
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
    try { history.replaceState(null, "", "#/library"); } catch (_) { /* private mode */ }
    render();
    window.scrollTo({ top: 0, behavior: "smooth" });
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
      const f = state.discover.finder;
      if (!smart.error && smartAdultFavorites()
        && (f.siteId || f.q.trim()) && f.smart && !f.smartApplied && !f.loading) {
        f.loadedKey = "";
        loadFinderSearch(true);
      }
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
      const data = await api("/api/smart/home?limit=12", { signal: controller.signal });
      home.rails = Array.isArray(data.rails) ? data.rails : [];
      home.message = String(data.message || "");
      if (data.profile) state.smart.profile = data.profile;
      home.loaded = true;
    } catch (err) {
      // A cancelled request on navigation must not surface as an error.
      if (!err.cancelled && err.code !== "cancelled") {
        home.error = err.message;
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

  function smartAdultFavorites() {
    const profile = state.smart.profile;
    const favorites = profile && profile.adult_favorites;
    return favorites && favorites.has_signals ? favorites : null;
  }

  /* -------------------------- TMDb Top 10 home rails ----------------------- */

  async function loadHomeTop10() {
    const top = state.homeTop;
    if (top.loading) return;
    top.loading = true;
    top.error = "";
    const controller = new AbortController();
    top.controller = controller;
    if (state.view === "home") render();
    try {
      const data = await api(`/api/discover/top10?region=${encodeURIComponent(top.region || "US")}`, { signal: controller.signal });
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
    if (!data || !data.task) return;
    state.task = data.task;
    state.taskLabel = label || "Tugas latar";
    syncTaskChip();
    startTaskWatch();
  }

  /* Library bulk actions and subtitle audit now live in
     views/library-actions.js; the controller only injects its context. */
  function libraryActionsContext() {
    return {
      state, el, api, jsonBody, refreshBootstrap, render, toast, numberLabel,
      runAsyncAction, adoptTask, filteredItems, selectInput, row, panel,
      AUDIT_STATUS_LABEL,
    };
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
      playBrowser: (item) => openBrowserPlayer(item),
      playExternal: (item, player) => playExternal(item, player),
      setWatched: async (item, next) => {
        await api(`/api/media/${item.id}/watched`, jsonBody({ is_watched: next }));
        item.is_watched = next;
      },
      openPlaylist: (item) => openYvPlaylistPicker(item),
      createPlaylist: async (name, ids) => {
        const res = await api("/api/playlists", jsonBody({ name, media_ids: ids }));
        adoptTask(res, `Membuat playlist ${name}`);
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
      body.append(el("p", { class: "v6-panel__note", text: `Sudah ada di: ${mine.map((pl) => pl.name || "playlist").join(", ")}` }));
    }
    if (available.length) {
      const select = selectInput(
        available.map((pl) => [String(pl.id), pl.name || "Tanpa Nama"]),
        String(available[0].id), () => {}, "Playlist tujuan"
      );
      body.append(el("div", { class: "v6-inline" },
        select,
        el("button", {
          class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Tambahkan",
          onclick: (e) => runAsyncAction(e.currentTarget, async () => {
            const res = await api(`/api/playlists/${Number(select.value)}/items`, jsonBody({ media_ids: [item.id] }));
            adoptTask(res, "Menambah item ke playlist");
            await refreshBootstrap(false);
            toast("Item ditambahkan ke playlist");
            modal.close();
          }, { busyText: "Menambah..." }).catch((err) => toast(err.message)),
        })
      ));
    } else if (!mine.length) {
      body.append(el("p", { class: "v6-panel__note", text: "Belum ada playlist. Buat satu di bawah." }));
    }
    body.append(el("div", { class: "v6-inline", style: "margin-top:10px" },
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Playlist baru",
        onclick: async () => {
          const name = window.prompt("Nama playlist baru:", `${item.title || "Video"} playlist`);
          if (!name || !name.trim()) return;
          try {
            const res = await api("/api/playlists", jsonBody({ name: name.trim(), media_ids: [item.id] }));
            adoptTask(res, `Membuat playlist ${name.trim()}`);
            await refreshBootstrap(false);
            toast(`Playlist "${name.trim()}" sedang dibuat`);
            modal.close();
          } catch (err) { toast(err.message); }
        },
      })
    ));
    const modal = openModal("Tambah ke Playlist", body);
  }

  function renderYourVideos(host) {
    if (!window.TorBoxYourVideos) {
      host.append(emptyState(
        "Modul Your Videos belum termuat",
        "Muat ulang halaman untuk memuat tampilan pustaka video.",
        [el("button", {
          class: "v6-btn v6-btn--primary", type: "button", text: "Muat ulang",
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
      const data = await api(`/api/discover?${params.toString()}`);
      if (d.loadKey !== key) return;
      const rows = Array.isArray(data.results) ? data.results : [];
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
          ? ` dari ${numberLabel(entry.indexer_count)} indexer`
          : "";
        label = `ada hasil (${numberLabel(entry.count || 0)}${indexers})`;
      }
      else if (status === "no_results") label = "tidak ada hasil";
      else if (status === "cooldown") label = `dilewati, jeda ${numberLabel(retry)}d`;
      else if (status === "rate_limited") label = `limit tercapai${quota}${retry ? `, tunggu ${numberLabel(retry)}d` : ""}`;
      else if (status === "auth_error") label = "key ditolak";
      else if (status === "blocked") label = `akses diblokir${entry.http_status ? ` (HTTP ${entry.http_status})` : ""}`;
      else if (status === "incomplete_config") label = "atur URL dan API key";
      else if (status === "unavailable_requires_pro") label = "khusus TorBox Pro";
      else if (status === "http_error") label = `gangguan HTTP ${entry.http_status || "?"}`;
      else if (entry.http_status === 401 || entry.http_status === 403) label = `key ditolak (HTTP ${entry.http_status})`;
      else if (status === "request_error") label = "tidak merespons";
      else label = `gangguan${entry.http_status ? ` HTTP ${entry.http_status}` : ""}`;
      return `${entry.provider || "sumber"}: ${label}`;
    });
    return el("p", { class: "v6-panel__note", text: `Status sumber: ${parts.join(" · ")}` });
  }

  function releaseRowNode(release, item, opts, modal) {
    const category = opts.category || state.discover.cat;
    const season = Number(opts.season) || 1;
    const episode = opts.episode != null && opts.episode !== "" ? Number(opts.episode) : null;
    const replaceMediaId = Number(opts.replaceMediaId) || null;
    const metadataSource = ["anime", "donghua"].includes(String(category).toLowerCase()) ? "anilist" : "tmdb";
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
    const cacheLabel = release.cached === true ? "CACHED" : (release.cached == null ? "CACHE ?" : (release.kind || "").toUpperCase());
    return row(
      release.title || "Rilis",
      [cacheLabel, release.source, release.seeders != null ? `Seed: ${numberLabel(release.seeders)}` : "", formatBytes(release.size || release.file_size)].filter(Boolean).join(" · "),
      el("button", {
        class: "v6-btn v6-btn--sm" + (release.cached ? " v6-btn--primary" : ""),
        type: "button",
        text: release.kind === "usenet" ? "Kirim NZB" : (release.cached ? "Tambah Cached" : "Unduh TorBox"),
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          const releaseKind = release.kind === "usenet" ? "usenet" : "torrent";
          const request = downloadRequest(releaseKind, {
            magnet: release.magnet,
            nzbUrl: release.nzb_url,
            nzbIndexer: release.nzb_indexer,
            nzbItemId: release.nzb_item_id,
            cacheMode: release.cached ? "cached" : "uncached",
            title: release.title || "Rilis",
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
            ? "Upgrade kualitas dikirim ke TorBox. Versi lama dihapus setelah import selesai."
            : "Dikirim ke TorBox Cloud. Auto-import ke Library berjalan.");
          modal.close();
        }, { busyText: "Mengirim..." }).catch((err) => toast(err.message)),
      })
    );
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
      if (!rows.length) {
        const names = Array.from(new Set(providerErrors.map((entry) => entry.provider).filter(Boolean)));
        host.replaceChildren(
          el("p", {
            class: "v6-panel__empty",
            text: names.length
              ? `Belum ada rilis. Sebagian sumber tidak merespons: ${names.join(", ")}.`
              : "Tidak ada rilis terkait dari indexer yang tersedia saat ini.",
          }),
          ...(pendingSecondStage ? [el("p", { class: "v6-panel__note", text: "Masih mencari di Prowlarr/Newznab..." })] : []),
          ...(statusNote ? [statusNote] : []),
          ...noticeNodes
        );
        return;
      }
      const cachedCount = rows.filter((release) => release.cached === true).length;
      const summary = el("p", {
        class: "v6-panel__note",
        text: `${numberLabel(cachedCount)} cached / ${numberLabel(rows.length)} rilis ditemukan${rows.some((release) => release.cached == null) ? " · sebagian status cache tidak diketahui" : ""}${pendingSecondStage ? " · mencari Prowlarr/Newznab" : ""}.`,
      });
      const cacheNotice = cacheCheckOk === false
        ? el("p", { class: "v6-panel__note", text: "Status cache TorBox tidak dapat diverifikasi; pilihan akan dikirim sebagai uncached." })
        : null;
      host.replaceChildren(
        summary,
        ...(statusNote ? [statusNote] : []),
        ...noticeNodes,
        ...(cacheNotice ? [cacheNotice] : []),
        ...groupedSourceNodes(rows.slice(0, 40), (release) => releaseRowNode(
          release, item, { ...opts, category, season, episode }, modal
        ))
      );
    };

    host.replaceChildren(el("p", {
      class: "v6-panel__note",
      text: "Mencari rilis di indexer publik dan memeriksa cache TorBox...",
    }));
    if (note) note.textContent = "Pemeriksaan cache sedang berjalan.";
    try {
      mergeData(await fetchStage("fast"));
      render(true);
      if (note) note.textContent = "Hasil indexer publik tampil. Prowlarr/Newznab menyusul.";
    } catch (err) {
      if (err && (err.cancelled || err.name === "AbortError")) {
        host.replaceChildren(el("p", { class: "v6-panel__note", text: "Pencarian dibatalkan." }));
        if (note) note.textContent = "Pencarian dibatalkan.";
        return;
      }
      host.replaceChildren(el("p", { class: "v6-panel__empty", text: `Gagal mencari rilis: ${err.message}` }));
      if (note) note.textContent = "Pencarian rilis gagal. Coba lagi.";
      return;
    }

    // Second stage: one cold Prowlarr search costs 8-28 s, so it never blocks
    // the first screen. Cancelling the dialog keeps the public results.
    try {
      mergeData(await fetchStage("configured"));
      render(false);
      if (note) note.textContent = collected.length
        ? "Pilih rilis CACHED untuk impor instan, atau UNCACHED untuk unduh di TorBox lebih dulu."
        : "Tidak ada rilis untuk kombinasi judul/season/episode ini.";
    } catch (err) {
      if (err && (err.cancelled || err.name === "AbortError")) return;
      render(false);
      host.prepend(el("p", {
        class: "v6-panel__note",
        text: `Prowlarr/Newznab tidak dapat dihubungi (${err.message}). Hasil indexer publik tetap ditampilkan.`,
      }));
      if (note) note.textContent = "Hasil indexer publik tampil; Prowlarr/Newznab gagal dihubungi.";
    }
  }

  function openReleaseSearch(item, opts) {
    const options = opts || {};
    let controller = new AbortController();
    const host = el("div", null, el("p", { class: "v6-panel__note", text: "Mencari rilis Torrent & NZB..." }));
    const cancel = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Batal",
      onclick: () => controller.abort(),
    });
    const box = el("div", null, el("div", { class: "v6-inline" }, cancel), host);
    const modal = openModal(item.title || "Rilis", box);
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
      ? el("input", { class: "v6-input", type: "number", min: "1", placeholder: "Episode (opsional)", "aria-label": "Episode" })
      : null;

    const poster = detailPoster({
      url: coverUrlFrom(item),
      title: item.title,
      initials,
      style: "aspect-ratio:2/3",
      fallbackHidden: true,
    });

    const badges = detailTagRow([
      el("span", { class: "v6-tag", text: CAT_LABELS[category] || "Media" }),
      item.year ? el("span", { class: "v6-tag", text: String(item.year) }) : null,
      Number(item.rating) > 0 ? el("span", { class: "v6-tag", text: `★ ${Number(item.rating).toFixed(1)}` }) : null,
      item.episodes ? el("span", { class: "v6-tag", text: `${numberLabel(item.episodes)} episode` }) : null,
      discoveryBadgeNode(item),
    ]);

    const searchHost = el("div", { class: "v6-tool__result" });
    const note = el("p", { class: "v6-panel__note", text: "Rilis CACHED siap instan. UNCACHED tetap bisa dikirim, tetapi TorBox mengunduh lebih dulu sebelum impor ke Library." });
    // D-21: a row that already exists in the Library must be watchable from the
    // sheet. The local index keeps the media id for the matching live row, so
    // "Putar" does not need a second lookup or a trip to the Library view.
    const libraryMatch = discoveryGlobalLibraryMatch(item);
    const libraryMedia = libraryMatch.media_id
      ? { id: libraryMatch.media_id, title: item.title || "" }
      : null;
    let searchController = null;
    const cancelButton = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Batal",
      hidden: true,
      onclick: () => {
        if (searchController) searchController.abort();
      },
    });
    const searchButton = el("button", {
      class: libraryMedia ? "v6-btn" : "v6-btn v6-btn--primary", type: "button", text: "Cari rilis",
      onclick: async (e) => {
         searchController = new AbortController();
         cancelButton.hidden = false;
         try {
          await runAsyncAction(e.currentTarget, async () => {
            await runReleaseSearch(item, {
              category,
              season: isSeries ? Number(seasonInput.value) || 1 : 1,
              episode: isSeries && episodeInput.value ? Number(episodeInput.value) : null,
              signal: searchController.signal,
            }, searchHost, note, modal);
          }, { busyText: "Mencari..." });
         } finally {
           cancelButton.hidden = true;
           searchController = null;
         }
      },
    });

    const body = el("div", { class: "v6-detail" },
      detailHead(poster, detailInfo([
        el("p", { style: "font-size:var(--v6-text-base);line-height:var(--v6-leading);color:#cbd5e1;margin:0", text: item.overview || item.plot || "Belum ada sinopsis dari sumber katalog." }),
        badges,
        isSeries ? el("div", { class: "v6-inline" },
          settingsField("Season", seasonInput),
          settingsField("Episode", episodeInput)
        ) : null,
        coverSearchFor(item),
        el("div", { class: "v6-inline" },
          libraryMedia
            ? el("button", {
              class: "v6-btn v6-btn--primary", type: "button", text: "Putar",
              onclick: () => {
                modal.close();
                openBrowserPlayer(libraryMedia);
              },
            })
            : null,
          libraryMedia
            ? el("button", {
              class: "v6-btn", type: "button", text: "Putar VLC/MPV",
              onclick: () => {
                modal.close();
                playExternal(libraryMedia);
              },
            })
            : null,
          searchButton,
          cancelButton
        ),
      ])),
      detailSection("Kirim ke TorBox Cloud", [searchHost, note], { tag: "div" })
    );
    const modal = openModal(item.title || "Tanpa judul", body);
  }

  function renderDiscover(host) {
    const d = state.discover;
    // No page-head here: the top nav already names this view, so the channel
    // tabs double as the view header and keep the poster grid above the fold.
    const tabs = el("div", { class: "v6-channel-tabs", role: "tablist", "aria-label": "Sumber Discovery" });
    [["mainstream", "Film & Serial"], ["movies", "Film Kurasi"], ["adult", "English Adult 18+"], ["feeds", "Discovery Feeds 18+"], ["finder", "Adults Media Finder"], ["drunkenslug", "DrunkenSlug"], ["indo", "Smart Indo Finder"], ["manual", "Finder Manual"]].forEach(([key, label]) => {
      const active = d.tab === key;
      tabs.append(el("button", {
        class: "v6-channel-tab" + (active ? " is-active" : ""),
        type: "button", role: "tab", text: label,
        "aria-selected": active ? "true" : "false",
        onclick: () => switchDiscoverTab(key),
      }));
    });
    host.append(tabs);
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
    if (d.tab === "finder") {
      renderFinder(host);
      return;
    }
    if (d.tab === "drunkenslug") {
      renderDrunkenSlug(host);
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

  function switchDiscoverTab(tab) {
    const d = state.discover;
    if (d.tab === tab) return;
    d.tab = ["adult", "feeds", "movies", "finder", "drunkenslug", "indo", "manual"].includes(tab) ? tab : "mainstream";
    render();
    if (d.tab === "mainstream") return;
    if (d.tab === "movies") {
      if (!d.adult.approved) d.adult.approved = adultGateApproved();
      loadCuratedFeeds(false);
      return;
    }
    const a = d.adult;
    if (!a.approved) a.approved = adultGateApproved();
    if (!a.approved) return;
    if (d.tab === "feeds") {
      ensureFeeds(false);
      return;
    }
    if (d.tab === "indo") {
      ensureIndoFinder(false);
      return;
    }
    if (d.tab === "finder") {
      ensureFinder(false);
      return;
    }
    if (d.tab === "manual") return;
    if (d.tab === "drunkenslug") return;
    if (!a.loaded && !a.loading && !a.providersLoading) ensureAdultDiscover(false);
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
      title: "Hapus pencarian", "aria-label": "Hapus pencarian", hidden: !value,
    });
    const input = el("input", {
      type: "search", value, class: "v6-discover-search__input",
      placeholder: opts.placeholder || "Cari judul...",
      "aria-label": opts.label || "Cari judul",
      oninput: (e) => { clear.hidden = !e.target.value; },
    });
    clear.addEventListener("click", () => {
      input.value = "";
      clear.hidden = true;
      input.focus();
      if (typeof opts.onClear === "function") opts.onClear();
    });
    const submit = el("button", {
      class: "v6-discover-search__submit", type: "submit",
      text: opts.submitText || "Cari", disabled: Boolean(opts.disabled),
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

  function renderMainstreamDiscover(host) {
    const d = state.discover;
    if (!d.loaded && !d.loading) { loadDiscover(true); return; }

    const cats = [["general_movie", "Film"], ["tv_show", "Serial TV"], ["anime", "Anime"], ["donghua", "Donghua"]];
    const feeds = [["trending", "Trending"], ["popular", "Popular"], ["top_rated", "Rating Tertinggi"]];

    // One glass toolbar holds every control so the page shows a single filter
    // row above the grid instead of five stacked pill rows.
    const catBar = el("div", { class: "v6-segmented", role: "group", "aria-label": "Tipe media" });
    cats.forEach(([k, lbl]) => catBar.append(el("button", {
      class: "v6-segmented__btn" + (d.cat === k ? " is-active" : ""),
      type: "button", text: lbl,
      "aria-pressed": d.cat === k ? "true" : "false",
      onclick: () => { d.cat = k; loadDiscover(true); },
    })));

    const feedSelect = el("select", {
      class: "v6-sort__select", "aria-label": "Urutan hasil Discovery",
      onchange: (e) => { d.feed = e.target.value; d.q = ""; loadDiscover(true); },
    }, ...feeds.map(([k, lbl]) => el("option", {
      value: k, selected: d.feed === k, text: lbl,
    })));
    const feedBar = el("label", { class: "v6-sort" },
      el("span", { class: "v6-sort__label", text: "Urut" }),
      feedSelect,
      el("span", { class: "v6-sort__caret", "aria-hidden": "true", text: "\u25BE" })
    );

    const search = discoverySearchCapsule({
      value: d.q,
      label: "Cari judul Discovery",
      onSearch: (q) => { d.q = q; recordDiscoverSearch(q); loadDiscover(true); },
      onClear: () => { if (d.q) { d.q = ""; recordDiscoverSearch(""); loadDiscover(true); } },
    });

    const hideChip = el("button", {
      class: "v6-filter-toggle" + (d.hideLibrary ? " is-active" : ""),
      type: "button", role: "switch",
      "aria-checked": d.hideLibrary ? "true" : "false",
      title: "Sembunyikan judul yang sudah ada di Library",
      onclick: () => { d.hideLibrary = !d.hideLibrary; render(); },
    },
      el("span", { class: "v6-filter-toggle__dot", "aria-hidden": "true" }),
      el("span", { text: "Sembunyikan di Library" })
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

    const visible = d.hideLibrary ? d.items.filter((it) => !discoveryInLibrary(it)) : d.items;
    const hiddenCount = d.items.length - visible.length;
    const catLabel = (cats.find(([k]) => k === d.cat) || [d.cat, "Film"])[1];
    const feedLabel = (feeds.find(([k]) => k === d.feed) || [d.feed, "Trending"])[1];
    const context = d.q ? `Cari "${d.q}"` : `${catLabel} \u00B7 ${feedLabel}`;
    const metaText = d.items.length
      ? `${numberLabel(visible.length)} judul \u00B7 ${context}${hiddenCount > 0 ? ` \u00B7 ${numberLabel(hiddenCount)} di Library disembunyikan` : ""}`
      : "";
    const empty = d.items.length
      ? {
        title: "Semua judul sudah ada di Library",
        body: "Matikan filter atau muat lebih banyak untuk melihat kandidat baru.",
        actions: [
          el("button", { class: "v6-btn", type: "button", text: "Muat lebih banyak", disabled: d.loading, onclick: () => loadDiscover(false) }),
        ],
      }
      : {
        title: "Belum ada hasil",
        body: "Coba kata kunci lain atau ganti kategori.",
      };
    renderCatalog(host, {
      emptyState,
      error: d.error,
      errorTitle: "Discovery tidak dapat dimuat",
      errorActions: [
        el("button", { class: "v6-btn", type: "button", text: "Coba lagi", onclick: () => loadDiscover(true) }),
      ],
      loading: d.loading,
      loadingText: "Memuat katalog Discovery...",
      items: visible,
      intro: metaText ? el("p", { class: "v6-discover-meta", text: metaText }) : null,
      empty,
      hasMore: Boolean(d.hasMore),
      moreWhenEmpty: true,
      moreVariant: "pagination",
      moreLabel: "Muat lebih banyak",
      moreLoading: d.loading,
      onMore: () => loadDiscover(false),
      renderItem: (it) => videoCard(it, {
        title: it.title,
        fallbackText: it.title,
        initials,
        cover: coverAttrs(coverUrlFrom(it)),
        badges: [
          // The active type tab already names the category ("Film", "Serial
          // TV", ...). Print it only when a search row differs from the tab.
          CAT_LABELS[it.category] && CAT_LABELS[it.category] !== catLabel
            ? el("span", { class: "v6-badge", text: CAT_LABELS[it.category] })
            : null,
          discoveryRatingBadge(it),
          discoveryBadgeNode(it, { iconOnly: true, hideNot: true }),
        ],
        onOpen: () => openDiscoverDetail(it),
        bodyNodes: [
          // Catalogue entries carry a year but no runtime or age rating; the
          // episode count belongs to the detail sheet.
          discoveryFactLine([it.year ? String(it.year) : ""]),
        ],
      }),
    });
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
    toast("Mode 18+ disembunyikan.");
  }

  function adultGateExitButton() {
    return el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Sembunyikan 18+",
      title: "Hapus konfirmasi 18+ di browser ini dan sembunyikan konten dewasa.",
      onclick: revokeAdultGate,
    });
  }

  function durationLabel(seconds) {
    const total = Math.round(Number(seconds) || 0);
    if (total <= 0) return "";
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    if (h > 0) return `${h}j ${m}m`;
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
        { id: "popular", label: "Populer" },
        { id: "new", label: "Terbaru" },
        { id: "top_rated", label: "Rating Tinggi" },
      ];
    if (!["all", "free_nzb", "free_torrent"].includes(a.provider)) {
      const spec = a.providers.find((p) => p.id === a.provider);
      if (!spec || spec.active === false) a.provider = "all";
    }
  }

  function adultProviderModes(providerId) {
    const a = state.discover.adult;
    if (providerId === "free_nzb") {
      return [{ id: "newest", label: "Terbaru" }, { id: "size", label: "Ukuran Terbesar" }];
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
            a.error = "Belum ada sumber katalog adult yang aktif. Gunakan NZB/Torrent gratis atau tempel link halaman.";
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
            .map((p) => ({ message: `${p.label || p.provider || p.id}: ${p.error || "tidak merespons"}` }))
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
      toast("Kata kunci minimal 2 karakter.");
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
        text: "Bagian ini memuat katalog dewasa dari sumber publik. Konfirmasi bahwa Anda berusia 18 tahun atau lebih untuk melanjutkan.",
      }),
      el("button", {
        class: "v6-btn v6-btn--primary", type: "button",
        text: "Saya 18+ — tampilkan katalog",
        onclick: approveAdultGate,
      })
    );
  }

  function adultEmptyText(a) {
    if (a.provider === "free_nzb") return "Masukkan judul atau kode rilis untuk mencari NZB. Feed video tidak tersedia pada sumber ini.";
    if (a.provider === "free_torrent") return "Masukkan judul atau kode rilis untuk mencari torrent dari beberapa indexer.";
    const spec = a.provider === "all" ? null : a.providers.find((p) => p.id === a.provider);
    if (spec && spec.search && Array.isArray(spec.modes) && spec.modes.length === 0) {
      return "Sumber ini hanya mendukung pencarian. Ketik kata kunci minimal 2 karakter.";
    }
    return "Coba sumber lain, mode lain, atau kata kunci yang lebih pendek.";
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
      ? "dinonaktifkan"
      : (ADULT_STATUS_LABEL[p.status] || p.status || "");
    const wait = Number(p.cooldown_seconds) > 0
      ? ` · ${Math.ceil(Number(p.cooldown_seconds) / 60)} mnt`
      : "";
    const rate = p.success_rate == null ? "—" : `${p.success_rate}%`;
    const latency = Number(p.last_latency_ms) > 0 ? `${numberLabel(p.last_latency_ms)} ms` : "—";
    const parts = [
      `berhasil ${rate}`,
      `latensi ${latency}`,
      Number(p.samples) ? `${numberLabel(p.samples)} sampel` : null,
      Number(p.failures) ? `${numberLabel(p.failures)} gagal beruntun` : null,
      p.last_error ? `error ${p.last_error}` : null,
      p.webdl === "ok" ? "WebDL" : p.webdl === "conditional" ? "WebDL?" : null,
    ].filter(Boolean);
    const toggle = p.switchable
      ? el("button", {
        class: "v6-btn v6-btn--sm",
        type: "button",
        text: p.user_disabled ? "Aktifkan" : "Nonaktifkan",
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
        el("h3", { class: "v6-tool__title", text: "Kesehatan sumber" }),
        el("span", { class: "v6-panel__note", text: `${active} aktif · ${attention} bermasalah · ${off} nonaktif` })
      ),
      el("div", { class: "v6-inline" },
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button",
          text: a.healthBusy === "refresh" ? "Memuat..." : "Segarkan",
          disabled: a.healthBusy === "refresh",
          onclick: () => refreshAdultHealth(),
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button",
          text: a.healthOpen ? "Tutup" : "Buka",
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
          text: "Metrik dihitung dari permintaan katalog nyata. Sumber yang dinonaktifkan tidak lagi diikutkan pada feed/pencarian otomatis sampai diaktifkan kembali.",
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
      toast(`${provider.label || provider.id} ${turningOn ? "diaktifkan" : "dinonaktifkan"}.`);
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
        host.append(emptyState("Sumber adult tidak tersedia", a.error, [
          el("button", {
            class: "v6-btn", type: "button", text: "Coba lagi",
            onclick: () => ensureAdultDiscover(true),
          }),
        ]));
        return;
      }
      host.append(el("p", { class: "v6-panel__empty", text: "Memuat sumber katalog adult..." }));
      return;
    }

    const providerOptions = [["all", "Semua sumber"]];
    a.providers.forEach((p) => {
      if (!p.enabled || p.active === false) return;
      const status = ADULT_STATUS_LABEL[p.status] || p.status || "";
      providerOptions.push([p.id, `${p.label || p.id}${status ? ` (${status})` : ""}`]);
    });
    providerOptions.push(["free_nzb", "NZB Gratis · Usenet TorBox"]);
    providerOptions.push(["free_torrent", "Torrent Gratis · TorBox"]);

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
    }, "Sumber katalog adult");
    providerSelect.className = "v6-sort__select";
    const providerBar = el("label", { class: "v6-sort v6-sort--provider" },
      el("span", { class: "v6-sort__label", text: "Sumber" }),
      providerSelect,
      el("span", { class: "v6-sort__caret", "aria-hidden": "true", text: "\u25BE" })
    );

    const modes = adultProviderModes(a.provider);
    let modeBar = null;
    if (modes.length) {
      modeBar = el("div", { class: "v6-segmented", role: "group", "aria-label": "Mode katalog adult" });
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
        ? "Cari rilis NZB..."
        : a.provider === "free_torrent"
          ? "Cari torrent English Adult..."
          : "Cari judul di sumber adult...",
      label: "Cari di katalog English Adult",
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

    const providerLabel = (providerOptions.find(([key]) => key === a.provider) || ["", "Semua sumber"])[1];
    const modeLabel = modes.find((mode) => mode.id === a.mode);
    const metaParts = [];
    if (a.items.length) metaParts.push(`${numberLabel(a.items.length)} item`);
    metaParts.push(providerLabel);
    if (modeLabel) metaParts.push(modeLabel.label);
    if (a.provider === "free_torrent") metaParts.push("urut seeds");
    if (a.q) metaParts.push(`Cari "${a.q}"`);
    host.append(el("p", { class: "v6-discover-meta", text: metaParts.join(" \u00B7 ") }));

    const manual = a.providers.filter((p) => p.manual);
    if (manual.length) {
      // Manual links are a fallback for blocked sources, not a control row:
      // fold them so the first poster keeps its place above the fold.
      host.append(el("details", { class: "v6-warning-fold v6-manual-sources" },
        el("summary", { text: `${numberLabel(manual.length)} sumber manual` }),
        el("div", { class: "v6-warning-fold__body v6-inline" },
          ...manual.map((p) => el("button", {
            class: "v6-btn v6-btn--sm", type: "button",
            text: `Tempel link ${p.label || p.id}`,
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
        el("summary", { text: `${numberLabel(a.warnings.length)} peringatan sumber` }),
        el("div", { class: "v6-warning-fold__body" },
          ...a.warnings.slice(0, 10).map((warn) => el("p", {
            class: "v6-panel__note", text: warn && warn.message ? warn.message : String(warn),
          }))
        )
      ));
    }

    if (a.error && !a.items.length) {
      host.append(emptyState("Katalog adult tidak dapat dimuat", a.error, [
        el("button", {
          class: "v6-btn", type: "button", text: "Coba lagi",
          onclick: () => loadAdultFeed(true),
        }),
      ]));
      return;
    }
    if (a.error) {
      host.append(el("p", {
        class: "v6-panel__note",
        text: `Halaman berikutnya gagal dimuat: ${a.error}`,
      }));
    }
    if (a.loading && !a.items.length) {
      host.append(el("p", { class: "v6-panel__empty", text: "Memuat katalog adult..." }));
      return;
    }
    if (!a.items.length) {
      host.append(emptyState("Tidak ada item", adultEmptyText(a)));
      return;
    }

    const grid = el("div", { class: "v6-grid v6-grid--discovery" });
    a.items.forEach((item) => grid.append(adultCard(item)));
    host.append(grid);
    if (a.hasMore) {
      host.append(el("div", { class: "v6-pagination" },
        el("button", {
          class: "v6-btn", type: "button",
          text: a.loading ? "Memuat..." : "Muat lebih banyak",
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
      // D-21a: silent when the item is not in the Library, one icon when it is.
      libraryStatusNode(item, { baseClass: "v6-badge", iconOnly: true, hideNot: true }),
    ];
  }

  function discoveryFactLine(parts) {
    return subLine(parts, " | ");
  }

  function adultCard(item) {
    const title = item.title || "Tanpa judul";
    const open = () => {
      if (item.kind === "usenet") openAdultNzbItem(item);
      else if (item.kind === "torrent") openAdultTorrentItem(item);
      else openAdultProviderDetail(item);
    };
    return videoCard(item, {
      title,
      fallbackText: title,
      initials,
      cover: coverAttrs(coverUrlFrom(item)),
      badges: discoveryCardBadges(item),
      badgesClass: "v6-card__badges v6-card__badges--adult",
      cardClass: "v6-card v6-card--adult v6-card--hover-cover",
      ariaLabel: `Buka ${title}`,
      titleAttr: `Buka ${title}`,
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
    return "Semua";
  }

  function setFinderContent(value) {
    const f = state.discover.finder;
    state.discover.drunkenslug.active = false;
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
    f.page = 1;
    f.hasMore = false;
    f.loaded = false;
    f.loadedKey = "";
    if (f.siteId || f.q.trim()) loadFinderSearch(true);
    else render();
  }

  function selectFinderSite(site) {
    const f = state.discover.finder;
    state.discover.drunkenslug.active = false;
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
    f.page = 1;
    f.hasMore = false;
    f.loaded = false;
    f.loadedKey = "";
    loadFinderSearch(true);
  }

  function resetFinder() {
    const f = state.discover.finder;
    state.discover.drunkenslug.active = false;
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
    f.page = 1;
    f.hasMore = false;
    f.loaded = false;
    f.loadedKey = "";
    render();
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
      toast("Pilih situs atau masukkan kata kunci.");
      return;
    }
    if (!query && selected.length > 1) {
      toast("Pilih satu situs atau masukkan kata kunci untuk beberapa situs.");
      return;
    }
    if (query && query.length < 2) {
      toast("Kata kunci minimal 2 karakter.");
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
    const smartFlag = f.smart && smartAdultFavorites() ? "1" : "0";
    const key = `${selectedSiteIds.join(",")}|${f.content}|${f.order}|${smartFlag}|${query}|${page}`;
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
    const keyNow = () => `${selectedSiteIds.join(",")}|${f.content}|${f.order}|${f.smart && smartAdultFavorites() ? "1" : "0"}|${f.q.trim()}|${page}`;
    f.loading = true;
    f.error = "";
    f.page = page;
    render();
    try {
      let url;
      if (useDs) {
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
        if (smartFlag === "1") params.set("smart", "1");
        url = `/api/adult/finder/search?${params.toString()}`;
      }
      const data = await api(url);
      if (key !== keyNow()) return;
      if (data.ok === false) {
        if (append) f.page = page - 1;
        else f.items = [];
        f.dsMode = useDs;
        f.hint = String(data.hint || "");
        f.error = String(data.error || data.message || "Pencarian DrunkenSlug gagal.");
        return;
      }
      const rows = Array.isArray(data.items) ? data.items : [];
      if (useDs) {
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
        f.smartApplied = false;
      } else {
        f.items = append ? f.items.concat(rows) : rows;
        f.smartApplied = Boolean(data.smart_applied);
        f.manualSites = Array.isArray(data.manual_sites) ? data.manual_sites : [];
        f.warnings = Array.isArray(data.warnings) ? data.warnings : [];
        f.siteReport = Array.isArray(data.sites) ? data.sites : [];
      }
      f.dsMode = useDs;
      f.dsQuery = useDs ? String(data.query || "") : "";
      f.hint = String(data.hint || "");
      f.hasMore = Boolean(data.has_more);
      f.configured = data.configured !== false;
      f.message = String(data.message || data.note || "");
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

  // Fase 4: the Browse DrunkenSlug chip is a free category browse, separate
  // from the registry-site search. It pages 50 at a time and keeps its own
  // state so switching Discovery tabs and coming back restores the results.
  const FINDER_BROWSE_PER_PAGE = 50;
  const FINDER_BROWSE_ORDERS = [
    ["newest", "Terbaru"],
    ["size", "Terbesar"],
    ["grabs", "Paling banyak diambil"],
  ];

  function setFinderBrowse(active) {
    const ds = state.discover.drunkenslug;
    ds.active = Boolean(active);
    if (!ds.active) {
      render();
      return;
    }
    if (!ds.items.length && !ds.loading && !ds.error) loadFinderBrowse(true);
    else render();
  }

  function setFinderBrowseOrder(value) {
    const b = state.discover.drunkenslug;
    if (!FINDER_BROWSE_ORDERS.some((entry) => entry[0] === value) || b.order === value) return;
    b.order = value;
    b.page = 1;
    b.loadedKey = "";
    b.items = [];
    loadFinderBrowse(true);
  }

  async function loadFinderBrowse(force, append) {
    const b = state.discover.drunkenslug;
    if (b.loading) {
      b.pending = true;
      return;
    }
    const page = append ? b.page + 1 : 1;
    const query = b.q.trim();
    const key = `${query}|${b.order}|${page}`;
    if (!force && !append && b.loadedKey === key && b.items.length) {
      render();
      return;
    }
    b.loading = true;
    b.error = "";
    b.page = page;
    render();
    try {
      const params = new URLSearchParams({
        page: String(page),
        per_page: String(FINDER_BROWSE_PER_PAGE),
        order: b.order,
      });
      if (query) params.set("q", query);
      const data = await api(`/api/discovery/drunkenslug/browse?${params.toString()}`);
      if (key !== `${b.q.trim()}|${b.order}|${page}`) return;
      if (data.ok === false) {
        if (append) b.page = page - 1;
        else b.items = [];
        b.error = String(data.error || data.message || "Browse DrunkenSlug gagal.");
        return;
      }
      const rows = Array.isArray(data.items) ? data.items : [];
      const merged = append ? b.items.concat(rows) : rows;
      const seen = new Set();
      b.items = merged.filter((row) => {
        const id = row.id || row.nzb_item_id || row.title;
        if (!id || seen.has(id)) return false;
        seen.add(id);
        return true;
      });
      b.hasMore = Boolean(data.has_more);
      b.configured = data.configured !== false;
      b.hint = String(data.hint || "");
      b.message = String(data.message || "");
      b.loadedKey = key;
    } catch (err) {
      if (key !== `${b.q.trim()}|${b.order}|${page}`) return;
      if (append) b.page = page - 1;
      else b.items = [];
      b.error = err.message;
    } finally {
      b.loading = false;
      if (b.pending) {
        b.pending = false;
        loadFinderBrowse(true);
        return;
      }
      render();
    }
  }

  function finderBrowseNode() {
    const b = state.discover.drunkenslug;
    const wrap = el("section", { class: "v6-finder-browse" });
    const input = el("input", {
      class: "v6-input", type: "search", value: b.q,
      placeholder: "Kata kunci (opsional): studio, performer, atau judul...",
      "aria-label": "Kata kunci Browse DrunkenSlug",
    });
    input.addEventListener("input", () => { b.q = input.value; });
    const form = el("form", {
      class: "v6-searchbar",
      onsubmit: (event) => {
        event.preventDefault();
        b.q = input.value;
        b.page = 1;
        b.loadedKey = "";
        b.items = [];
        loadFinderBrowse(true);
      },
    },
      input,
      el("button", {
        class: "v6-btn v6-btn--primary", type: "submit",
        text: b.loading ? "Mencari..." : "Cari di DrunkenSlug",
        disabled: b.loading,
      })
    );
    const orderSelect = el("select", {
      class: "v6-sort__select", "aria-label": "Urutan Browse DrunkenSlug",
      onchange: (event) => setFinderBrowseOrder(event.target.value),
    }, ...FINDER_BROWSE_ORDERS.map(([id, label]) => el("option", {
      value: id, selected: b.order === id, text: label,
    })));
    const orderRow = el("label", { class: "v6-sort" },
      el("span", { class: "v6-sort__label", text: "Urut" }),
      orderSelect,
      el("span", { class: "v6-sort__caret", "aria-hidden": "true", text: "\u25BE" })
    );
    const offset = Math.max(0, (b.page - 1) * FINDER_BROWSE_PER_PAGE);
    wrap.append(
      el("div", { class: "v6-finder-browse__controls" },
        form,
        orderRow
      ),
      el("p", { class: "v6-panel__note v6-finder-browse__status" },
        el("span", { text: "Browse DrunkenSlug · XXX 6000" }),
        el("span", { text: " · " }),
        el("span", {
          text: `Halaman ${numberLabel(b.page)} · offset ${numberLabel(offset)}`,
        }),
        el("span", { text: " · " }),
        el("span", { text: "Sumber: API kategori 6000 (XXX), 50 per halaman." })
      )
    );
    if (b.message) wrap.append(el("p", { class: "v6-panel__note", text: b.message }));
    if (b.configured === false) {
      wrap.append(el("div", { class: "v6-inline" },
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Buka Pengaturan",
          onclick: () => showView("settings"),
        })
      ));
    }
    if (b.error) {
      wrap.append(emptyState("Browse DrunkenSlug gagal", b.error, [
        el("button", { class: "v6-btn", type: "button", text: "Coba lagi", onclick: () => loadFinderBrowse(true) }),
      ]));
      return wrap;
    }
    if (b.loading && !b.items.length) {
      wrap.append(el("p", { class: "v6-panel__empty", text: "Memuat rilis DrunkenSlug..." }));
      return wrap;
    }
    if (!b.items.length) {
      wrap.append(emptyState(
        "Belum ada rilis DrunkenSlug",
        b.hint || "Coba kata kunci lain atau urutan berbeda."
      ));
      return wrap;
    }
    const grid = el("div", { class: "v6-grid v6-grid--discovery" });
    b.items.forEach((item) => grid.append(finderNzbCard(item)));
    wrap.append(grid);
    if (b.hasMore) {
      wrap.append(el("div", { class: "v6-pagination" },
        el("button", {
          class: "v6-btn", type: "button",
          text: b.loading ? "Memuat..." : "Muat 50 lagi",
          disabled: b.loading,
          onclick: () => loadFinderBrowse(false, true),
        })
      ));
    }
    return wrap;
  }

  // Fase 6: the DrunkenSlug Discovery tab and the Finder's Browse DrunkenSlug
  // chip share one state object, so a search started in one surface is intact
  // when the other paints. The tab adds only the key status box and account
  // link; the results grid, paging, and order controls stay identical.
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
      ? `Tersimpan · ${numberLabel(Number(status.key_length) || 0)} karakter`
      : "Belum tersimpan";
    const facts = [];
    if (status.server) facts.push(`Server ${status.server}`);
    if (status.version) facts.push(`versi ${status.version}`);
    if (status.xxx_categories === true) facts.push("kategori XXX 6000 tersedia");
    else if (status.xxx_categories === false) facts.push("kategori XXX 6000 tidak terdeteksi");
    const limit = Number(status.limit) > 0 ? Number(status.limit) : Number(status.max_results) || 0;
    if (limit) facts.push(`batas ${numberLabel(limit)} hasil per permintaan`);
    const actions = [
      el("a", {
        class: "v6-key-link", href: DS_ACCOUNT_URL, target: "_blank",
        rel: "noopener noreferrer", text: "Beli/kelola akun \u2197",
      }),
    ];
    const capsError = ds.statusError || status.caps_error;
    return el("section", { class: "v6-smart-prefs v6-ds-status" },
      el("div", { class: "v6-key-field__top" },
        el("h3", { class: "v6-panel__title", text: "Status API key DrunkenSlug" }),
        el("span", { class: "v6-tag" + (configured ? " v6-tag--ok" : ""), text: keyText }),
        el("span", { style: "flex:1 1 auto" }),
        ...actions
      ),
      ds.statusLoading && !ds.status
        ? el("p", { class: "v6-panel__note", text: "Membaca caps DrunkenSlug..." })
        : null,
      facts.length
        ? el("p", { class: "v6-panel__note", text: facts.join(" · ") })
        : null,
      capsError
        ? el("div", { class: "v6-inline" },
          el("span", { class: "v6-panel__note", text: `Caps DrunkenSlug tidak terbaca: ${capsError}` }),
          el("button", {
            class: "v6-btn v6-btn--sm", type: "button", text: "Coba lagi",
            disabled: ds.statusLoading,
            onclick: () => loadDsStatus(true),
          })
        )
        : null,
      el("p", {
        class: "v6-panel__note v6-ds-status__note",
        text: "Dibaca lewat API DrunkenSlug kategori 6000 (XXX); tidak ada request ke domain situs.",
      })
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
      loadFinderBrowse(true);
      return;
    }
    host.append(
      el("div", { class: "v6-section-head v6-ds-head" },
        el("h2", { class: "v6-section-title", text: "Rilis DrunkenSlug" }),
        el("span", {
          class: "v6-panel__note",
          text: "Indexer NZB utama · kategori 6000 (XXX) · 50 per halaman",
        }),
        el("span", { style: "flex:1 1 auto" }),
        adultGateExitButton()
      ),
      dsStatusNode(),
      finderBrowseNode()
    );
  }

  function finderRegistryCard(site, active) {
    const tags = Array.isArray(site.tags) ? site.tags.slice(0, 3) : [];
    const cover = /^https:\/\//i.test(String(site.cover_url || "")) ? site.cover_url : "";
    const media = el("span", { class: "v6-registry-card__media" },
      el("span", { class: "v6-registry-card__initial", text: initials(site.label || "?") })
    );
    if (cover) {
      const img = el("img", {
        ...coverAttrs(cover), alt: "", loading: "lazy", decoding: "async",
        referrerpolicy: "no-referrer",
      });
      img.addEventListener("error", () => img.remove());
      media.append(img);
    }
    return el("button", {
      class: "v6-registry-card" + (active ? " is-active" : ""),
      type: "button",
      "aria-pressed": active ? "true" : "false",
      title: site.source_note || site.note || `Buka ${site.label}`,
      onclick: () => selectFinderSite(site),
    },
      media,
      el("span", { class: "v6-registry-card__label", text: site.label }),
      el("span", {
        class: "v6-registry-card__meta",
        text: [site.network, site.content_label, site.kind_label].filter(Boolean).join(" · "),
      }),
      el("span", {
        class: "v6-registry-card__domain",
        text: Array.isArray(site.domains) && site.domains.length ? site.domains[0] : "",
      }),
      site.nzb_ready
        ? el("span", { class: "v6-tag v6-tag--ok", text: "Pencarian DrunkenSlug" })
        : site.search_ready
          ? el("span", { class: "v6-tag v6-tag--ok", text: "Pencarian publik" })
          : el("span", { class: "v6-tag", text: "Buka manual" }),
      site.source_label
        ? el("span", {
          class: "v6-registry-card__source"
            + (site.source_capability === "direct_full" ? " is-direct" : ""),
          text: site.source_label,
        })
        : null,
      tags.length
        ? el("span", { class: "v6-tagrow" },
          ...tags.map((tag) => el("span", { class: "v6-tag", text: tag })))
        : null,
      site.note ? el("span", { class: "v6-registry-card__note", text: site.note }) : null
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
    const title = item.title || "Tanpa judul";
    return videoCard(item, {
      title,
      fallbackText: title,
      initials,
      cover: coverAttrs(coverUrlFrom(item)),
      badges: discoveryCardBadges(item),
      badgesClass: "v6-card__badges v6-card__badges--adult",
      cardClass: "v6-card v6-card--adult v6-card--hover-cover",
      ariaLabel: `Buka metadata ${title}`,
      titleAttr: `Buka metadata ${title}`,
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

  function finderNzbCard(item) {
    const title = item.title || "Tanpa judul";
    return videoCard(item, {
      title,
      fallbackText: title,
      initials,
      cover: coverAttrs(coverUrlFrom(item)),
      badges: [
        el("span", { class: "v6-badge", text: "DS" }),
        ...discoveryCardBadges(item),
      ],
      badgesClass: "v6-card__badges v6-card__badges--adult",
      cardClass: "v6-card v6-card--adult v6-card--hover-cover",
      ariaLabel: `Buka rilis DrunkenSlug ${title}`,
      titleAttr: `Buka rilis DrunkenSlug ${title}`,
      onOpen: () => openDsFinderDetail(item),
      bodyNodes: [
        discoveryFactLine(finderNzbFacts(item)),
      ],
    });
  }

  function openDsFinderDetail(item) {
    const title = item.title || "Rilis DrunkenSlug";
    const guid = String(item.nzb_item_id || "").trim();
    const box = el("div", { class: "v6-detail" });
    const av = { sending: "", sent: new Set(), repaint: null };
    const status = { loading: true, error: "", data: null };
    let alive = true;
    let timer = null;
    let polls = 0;

    const stopPolling = () => {
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
    };
    // A sent NZB only becomes playable once TorBox finishes; the panel re-reads
    // its own status every 15 s (max 20 tries) and stops as soon as a URL
    // exists or the sheet is closed. No player button is ever invented.
    const schedule = () => {
      stopPolling();
      if (!alive || !status.data || status.data.play_url) return;
      const pending = Boolean(status.data.download) || av.sent.size > 0;
      if (!pending || polls >= 20) return;
      polls += 1;
      timer = setTimeout(() => {
        timer = null;
        if (alive) load();
      }, 15000);
    };
    const load = async () => {
      if (!guid) {
        status.loading = false;
        status.error = "Rilis ini tidak membawa ID DrunkenSlug yang bisa dipakai.";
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
      polls = 0;
      status.loading = true;
      paint();
      load();
    };
    const paint = () => {
      if (!alive) return;
      const data = status.data;
      const cache = (data && data.cache) || {};
      const download = (data && data.download) || null;
      const playUrl = String((data && data.play_url) || "");
      const poster = detailPoster({ url: coverUrlFrom(item), title, initials });
      const info = detailInfo([
        el("h2", { class: "v6-detail__title", style: "margin:0", text: title }),
        detailTagRow([
          finderLibraryBadge(item),
          el("span", { class: "v6-tag", text: "DrunkenSlug" }),
          item.date ? el("span", { class: "v6-tag", text: discoveryDateLabel(item.date) }) : null,
          item.size_bytes ? el("span", { class: "v6-tag", text: formatBytes(item.size_bytes) }) : null,
          item.category ? el("span", { class: "v6-tag", text: item.category }) : null,
          item.grabs != null
            ? el("span", { class: "v6-tag", text: `${numberLabel(item.grabs)} grab` })
            : null,
        ]),
        el("p", {
          class: "v6-panel__note",
          text: "Metadata berasal dari nama rilis DrunkenSlug. Tidak ada sinopsis, poster, atau halaman yang diambil dari domain tube.",
        }),
      ]);
      if (/^https:\/\//i.test(String(item.release_url || ""))) {
        info.append(el("a", {
          class: "v6-btn v6-btn--sm",
          href: item.release_url,
          target: "_blank",
          rel: "noopener noreferrer",
          text: "Buka halaman rilis DrunkenSlug",
        }));
      }

      const sent = av.sent.size > 0;
      const send = el("button", {
        class: "v6-btn v6-btn--primary",
        type: "button",
        text: sent ? "Terkirim ke TorBox" : av.sending ? "Mengirim..." : "Kirim NZB ke TorBox",
        disabled: sent || Boolean(av.sending),
        onclick: sendNzb,
      });
      const facts = [
        item.published ? `Diterbitkan ${discoveryDateLabel(item.published)}` : "",
        item.size_bytes ? formatBytes(item.size_bytes) : "",
        "Usenet",
      ].filter(Boolean).join(" · ");
      const dsRow = el("div", { class: "v6-availability__row" },
        el("div", { class: "v6-availability__copy" },
          el("strong", { class: "v6-availability__title", text: item.title || "Rilis DrunkenSlug" }),
          el("span", { class: "v6-panel__note", text: facts })
        ),
        el("div", { class: "v6-inline" }, send)
      );
      const dsGroup = el("section", { class: "v6-availability__group" },
        el("div", { class: "v6-availability__group-head" },
          el("h4", { class: "v6-availability__group-title", text: "1 · DrunkenSlug NZB" }),
          el("span", { class: "v6-panel__note", text: "File NZB dari akun DrunkenSlug Anda, dikirim sebagai Usenet ke TorBox." })
        ),
        dsRow
      );

      let cacheNote = "Memeriksa cache TorBox...";
      if (data && data.configured === false) {
        cacheNote = "TorBox API Key belum diatur di Settings, jadi status cache belum bisa diperiksa.";
      } else if (data && cache.checked) {
        cacheNote = cache.cached
          ? "NZB yang sama sudah ada di cache Usenet TorBox; pengiriman biasanya selesai hampir instan."
          : "NZB ini belum ada di cache TorBox. TorBox akan mengunduh dari Usenet setelah NZB dikirim.";
      } else if (data && cache.reason) {
        cacheNote = `Status cache TorBox belum bisa diverifikasi (${cache.reason}).`;
      } else if (status.error && !data) {
        cacheNote = status.error;
      }
      const downloadParts = download
        ? [
          download.download_state || download.library_stage || "diproses",
          Number.isFinite(Number(download.progress)) && Number(download.progress) >= 0
            ? `${Math.round(normalizeProgress(Number(download.progress)))}%`
            : "",
          download.finished ? "selesai" : "",
        ].filter(Boolean)
        : [];
      const check = el("button", {
        class: "v6-btn v6-btn--sm",
        type: "button",
        text: status.loading ? "Memeriksa..." : "Cek status",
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
          text: "Kirim cached",
          disabled: Boolean(av.sending),
          onclick: sendNzb,
        })
        : null;
      const cachedGroup = el("section", { class: "v6-availability__group" },
        el("div", { class: "v6-availability__group-head" },
          el("h4", { class: "v6-availability__group-title", text: "2 · Cached TorBox" }),
          el("span", { class: "v6-panel__note", text: cache.cached ? "Tersedia di cache Usenet TorBox." : "Belum tersedia di cache TorBox." })
        ),
        el("div", { class: "v6-availability__row" },
          el("div", { class: "v6-availability__copy" },
            el("strong", {
              class: "v6-availability__title",
              text: download
                ? (download.title || title)
                : (cache.cached ? "Siap dikirim dari cache" : "Menunggu TorBox"),
            }),
            el("span", { class: "v6-panel__note", text: cacheNote }),
            downloadParts.length
              ? el("span", { class: "v6-panel__note", text: `TorBox: ${downloadParts.join(" · ")}` })
              : null
          ),
          el("div", { class: "v6-inline" }, cachedSend, check)
        ),
        playUrl
          ? roxxyPlayerBar({ url: playUrl }, { name: title }, [])
          : el("p", {
            class: "v6-panel__note",
            text: download
              ? "Tombol Web / VLC / MPV muncul otomatis setelah TorBox menyelesaikan unduhan ini."
              : "Tombol Web / VLC / MPV aktif setelah rilis dikirim ke TorBox dan selesai diproses.",
          })
      );

      box.replaceChildren(
        detailHead(poster, info),
        el("p", {
          class: "v6-panel__note",
          text: "Sumber Finder hanya DrunkenSlug NZB dan cached TorBox. Torrent uncached tidak ditampilkan di sini, dan tidak ada request ke domain situs tube.",
        }),
        detailSection("Sumber unduhan", [dsGroup, cachedGroup])
      );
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
      el("h3", { class: "v6-tool__title", text: "Video terkait" }),
      el("p", {
        class: "v6-panel__note",
        text: ctx.relatedNote
          || "Video lain dari situs yang sama pada hasil pencarian ini.",
      }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button",
        text: ctx.relatedLoading
          ? "Memuat video terkait..."
          : (ctx.relatedLoaded ? "Muat ulang video terkait" : "Temukan video terkait"),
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
    const title = merged.title || "Tanpa judul";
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
        ? el("p", { class: "v6-panel__note", text: `Pemain: ${performers.slice(0, 8).join(", ")}` })
        : null,
      merged.description
        ? el("p", { class: "v6-hero__plot", text: merged.description })
        : (detail
          ? el("p", { class: "v6-panel__note", text: ctx.sinopsisNote || "Sinopsis belum tersedia di halaman rilis." })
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
        text: "Buka halaman rilis",
      }));
    }

    const notes = el("div", { style: "display:grid;gap:8px" },
      el("p", {
        class: "v6-panel__note",
        text: ctx.metadataNote
          || "Metadata dari halaman rilis resmi. Poster dan tautan halaman tetap milik sumbernya; video tidak diputar dari sini.",
      }),
      error ? el("p", { class: "v6-panel__note", text: `Detail belum lengkap: ${error}` }) : null,
      !detail && !error
        ? el("p", { class: "v6-panel__note", text: "Memuat detail metadata..." })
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
      toast("Rilis ini tidak punya halaman situs yang bisa dibuka.");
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
      metadataNote: "Metadata (cover, sinopsis, durasi) dibaca dari halaman rilis situs resmi. TorBox WebDL hanya mengunduh dari halaman itu; tidak ada login atau paywall yang dilewati.",
      sinopsisNote: "Halaman rilis tidak memuat sinopsis publik.",
      relatedNote: "Video lain dari situs yang sama pada hasil pencarian ini.",
      loadRelated: async (limit) => {
        const data = await api(`/api/adult/finder/related?site=${encodeURIComponent(item.provider)}&url=${encodeURIComponent(item.page_url)}&limit=${limit}`);
        if (!data.items || !data.items.length) {
          throw new Error(data.note || "Belum ada video lain di sesi pencarian ini. Jalankan pencarian lain untuk mengisi.");
        }
        return data;
      },
    };
    const av = {
      loading: false, sending: "", error: "", data: null,
      sent: new Set(), onCheck: null, onSend: null,
      label: `Ketersediaan TorBox · ${item.title || "rilis"}`,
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
    ctx.modal = openModal(item.title || "Metadata rilis", box, () => { ctx.alive = false; });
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

  function finderSmartNode() {
    const f = state.discover.finder;
    const favorites = smartAdultFavorites();
    if (!favorites) return null;
    const toggle = () => {
      f.smart = !f.smart;
      f.loadedKey = "";
      if (f.siteId || f.q.trim()) loadFinderSearch(true);
      else render();
    };
    const rows = [];

    const siteChips = el("div", { class: "v6-chips" });
    (favorites.sites || []).slice(0, 5).forEach((site) => {
      siteChips.append(el("button", {
        class: "v6-chip" + (f.siteId === site.id ? " is-active" : ""),
        type: "button", text: site.label,
        title: site.reason || "Studio favorit",
        "aria-pressed": f.siteId === site.id ? "true" : "false",
        onclick: () => {
          const fullSite = f.sites.find((row) => row.id === site.id);
          if (!fullSite) return;
          if (f.siteId === site.id) resetFinder();
          else selectFinderSite(fullSite);
        },
      }));
    });
    if (siteChips.children.length) {
      rows.push(el("div", { class: "v6-smart-prefs__row" },
        el("span", { class: "v6-filter__label", text: "Studio" }), siteChips));
    }

    const tagChips = el("div", { class: "v6-chips" });
    (favorites.tags || []).slice(0, 6).forEach((tag) => {
      const name = String(tag.name || "");
      if (!name) return;
      tagChips.append(el("button", {
        class: "v6-chip", type: "button", text: name,
        title: `Cari rilis dengan tag ${name}`,
        onclick: () => {
          f.q = name;
          f.loadedKey = "";
          runFinderSearch();
        },
      }));
    });
    if (tagChips.children.length) {
      rows.push(el("div", { class: "v6-smart-prefs__row" },
        el("span", { class: "v6-filter__label", text: "Tag" }), tagChips));
    }

    const keywordChips = el("div", { class: "v6-chips" });
    (favorites.keywords || []).slice(0, 4).forEach((row) => {
      const name = String(row.name || "");
      if (!name) return;
      keywordChips.append(el("button", {
        class: "v6-chip", type: "button", text: name,
        title: "Kata kunci dari riwayat pencarian",
        onclick: () => {
          f.q = name;
          f.loadedKey = "";
          runFinderSearch();
        },
      }));
    });
    if (keywordChips.children.length) {
      rows.push(el("div", { class: "v6-smart-prefs__row" },
        el("span", { class: "v6-filter__label", text: "Pencarian" }), keywordChips));
    }

    return el("section", { class: "v6-smart-prefs" },
      el("div", { class: "v6-section-head" },
        el("h3", { class: "v6-section-title", text: "Untuk Anda" }),
        el("span", { class: "v6-panel__note", text: "Preferensi dari library, rating, pencarian, dan klasifikasi manual." }),
        el("button", {
          class: "v6-chip" + (f.smart ? " is-active" : ""),
          type: "button", text: `Personalisasi ${f.smart ? "aktif" : "nonaktif"}`,
          "aria-pressed": f.smart ? "true" : "false",
          onclick: toggle,
        })
      ),
      ...rows
    );
  }

  function renderFinder(host) {
    const f = state.discover.finder;
    const browseMode = Boolean(state.discover.drunkenslug.active);
    if (!f.approved) f.approved = adultGateApproved();
    if (!f.approved) {
      host.append(adultGateNode("Adults Media Finder"));
      return;
    }
    ensureSmartProfile();
    if (!f.sitesLoaded) {
      if (f.sitesError) {
        host.append(emptyState("Registry tidak dapat dimuat", f.sitesError, [
          el("button", {
            class: "v6-btn", type: "button", text: "Coba lagi",
            onclick: () => loadFinderRegistry(true),
          }),
        ]));
        return;
      }
      if (f.sitesLoading) {
        host.append(el("p", { class: "v6-panel__empty", text: "Memuat registry situs..." }));
        return;
      }
      loadFinderRegistry(false);
      return;
    }

    host.append(
      el("div", { class: "v6-section-head" },
        el("h2", { class: "v6-section-title", text: "Adults Media Finder" }),
        el("span", {
          class: "v6-panel__note",
          text: `${numberLabel(f.sites.length)} situs · pencarian lewat DrunkenSlug NZB`,
        }),
        el("span", { style: "flex:1 1 auto" }),
        adultGateExitButton()
      ),
      el("p", {
        class: "v6-panel__note",
        text: "Registry studio, jaringan, platform, dan situs tube untuk mencari judul, kode, atau performer. Memilih situs mencari rilisnya di DrunkenSlug dengan nama merek situs; halaman situs tidak dihubungi. Ketersediaan TorBox dicek lewat indexer publik tanpa mengunduh media.",
      })
    );

    appendAll(host, finderSmartNode());

    const finderQueryInput = el("input", {
      class: "v6-input", type: "search", value: f.q,
      placeholder: "Cari judul, kode adegan, atau performer...",
      "aria-label": "Cari metadata adult",
    });
    finderQueryInput.addEventListener("input", () => { f.q = finderQueryInput.value; });
    const form = el("form", {
      class: "v6-searchbar",
      onsubmit: (event) => {
        event.preventDefault();
        f.q = finderQueryInput.value;
        runFinderSearch();
      },
    },
      finderQueryInput,
      el("button", { class: "v6-btn v6-btn--primary", type: "submit", text: "Cari di DrunkenSlug" }),
      (f.q || f.siteId || (f.siteIds || []).length)
        ? el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Reset",
          onclick: resetFinder,
        })
        : null
    );
    if (!browseMode) host.append(form);

    const contentRow = el("div", { class: "v6-chips" });
    [["all", "Semua"], ["english_adult", finderContentLabel("english_adult")], ["jav", finderContentLabel("jav")]]
      .forEach(([key, label]) => {
        contentRow.append(el("button", {
          class: "v6-chip" + (!browseMode && f.content === key ? " is-active" : ""),
          type: "button", text: label,
          "aria-pressed": !browseMode && f.content === key ? "true" : "false",
          onclick: () => setFinderContent(key),
        }));
      });
    contentRow.append(el("button", {
      class: "v6-chip" + (browseMode ? " is-active" : ""),
      type: "button", text: "Browse DrunkenSlug",
      "aria-pressed": browseMode ? "true" : "false",
      onclick: () => setFinderBrowse(true),
    }));

    if (browseMode) {
      host.append(
        el("div", { class: "v6-filter", style: "margin-bottom:14px" },
          el("span", { class: "v6-filter__label", text: "Jenis konten" }),
          contentRow
        ),
        finderBrowseNode()
      );
      return;
    }

    const visibleSites = finderVisibleSites();
    f.siteIds = (f.siteIds || []).filter((siteId) => visibleSites.some((site) => site.id === siteId));
    f.siteId = f.siteIds.length === 1 ? f.siteIds[0] : "";
    const selectedLabels = visibleSites
      .filter((site) => f.siteIds.includes(site.id))
      .map((site) => site.label);
    const sitePicker = el("details", { class: "v6-finder-site-picker" },
      el("summary", {
        text: f.siteIds.length
          ? `${f.siteIds.length} situs dipilih`
          : "Pilih situs (opsional)",
      }),
      el("div", { class: "v6-finder-site-picker__body" },
        ...visibleSites.map((site) => {
          const checked = f.siteIds.includes(site.id);
          const checkbox = el("input", {
            type: "checkbox", value: site.id, checked,
            "aria-label": site.label,
          });
          checkbox.addEventListener("change", () => {
            const next = new Set(f.siteIds);
            if (checkbox.checked) next.add(site.id);
            else next.delete(site.id);
            f.siteIds = Array.from(next);
            f.siteId = f.siteIds.length === 1 ? f.siteIds[0] : "";
            f.items = [];
            f.loadedKey = "";
            f.loaded = false;
            f.error = "";
            f.dsMode = false;
            f.dsQuery = "";
            f.hint = "";
            // One site browses DrunkenSlug with its registry keyword; more
            // than one still needs a query so a multi-site search stays one
            // page of DrunkenSlug calls.
            if (f.q.trim() || f.siteIds.length === 1) loadFinderSearch(true);
            else render();
          });
          return el("label", { class: "v6-finder-site-picker__option" },
            checkbox,
            el("span", {}, el("strong", { text: site.label }), el("small", { text: site.network || site.kind_label || "" }))
          );
        })
      )
    );

    host.append(
      el("div", {
        class: "v6-inline",
        style: "gap:12px;flex-wrap:wrap;align-items:flex-end;margin-bottom:14px",
      },
        el("div", { class: "v6-filter" },
          el("span", { class: "v6-filter__label", text: `Situs${selectedLabels.length ? `: ${selectedLabels.slice(0, 2).join(", ")}` : ""}` }),
          sitePicker
        ),
        el("div", { class: "v6-filter" },
          el("span", { class: "v6-filter__label", text: "Jenis konten" }),
          contentRow
        )
      )
    );

    const activeSite = f.siteId ? f.sites.find((site) => site.id === f.siteId) : null;
    const searching = Boolean(activeSite || (f.siteIds || []).length || f.q.trim());
    if (!searching) {
      if (!visibleSites.length) {
        host.append(emptyState("Tidak ada situs pada filter ini", "Pilih jenis konten lain."));
        return;
      }
      host.append(
        el("div", { class: "v6-section-head" },
          el("h3", { class: "v6-section-title", text: "Registry situs" }),
          el("span", { class: "v6-panel__note", text: `${numberLabel(visibleSites.length)} situs ditampilkan` })
        )
      );
      const registry = el("div", { class: "v6-registry" });
      visibleSites.forEach((site) => registry.append(finderRegistryCard(site, false)));
      host.append(registry);
      return;
    }
    if (!f.q.trim() && (f.siteIds || []).length !== 1) {
      host.append(emptyState(
        "Masukkan kata kunci",
        (f.siteIds || []).length > 1
          ? "Pencarian beberapa situs sekaligus butuh kata kunci. Pilih satu situs untuk melihat daftar videonya tanpa kata kunci."
          : "Pilih satu situs untuk melihat daftar videonya, atau masukkan judul, kode adegan, atau performer."
      ));
      return;
    }

    const orderRow = el("div", {
      class: "v6-chips", role: "group", "aria-label": "Urutkan hasil metadata",
    });
    FINDER_ORDERS.forEach(([id, label]) => {
      orderRow.append(el("button", {
        class: "v6-chip" + (f.order === id ? " is-active" : ""),
        type: "button", text: label,
        "aria-pressed": f.order === id ? "true" : "false",
        onclick: () => setFinderOrder(id),
      }));
    });
    host.append(el("div", { class: "v6-filter", style: "margin-bottom:14px" },
      el("span", { class: "v6-filter__label", text: "Urutan" }),
      orderRow
    ));

    host.append(
      el("div", { class: "v6-section-head" },
        el("h3", {
          class: "v6-section-title",
          text: activeSite
            ? (f.dsMode ? `${activeSite.label} · DrunkenSlug` : activeSite.label)
            : f.dsMode
              ? ((f.siteIds || []).length > 1
                ? `DrunkenSlug · ${f.siteIds.length} situs`
                : "DrunkenSlug · pencarian bebas")
              : "Hasil pencarian situs",
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Kembali ke registry",
          onclick: resetFinder,
        })
      )
    );
    if (activeSite) {
      const siteCover = /^https:\/\//i.test(String(activeSite.cover_url || ""))
        ? String(activeSite.cover_url)
        : "";
      const siteCoverNode = el("div", {
        class: "v6-finder-cover",
        "aria-hidden": "true",
      },
        el("span", {
          class: "v6-registry-card__initial",
          text: initials(activeSite.label || "?"),
        })
      );
      if (siteCover) {
        const img = el("img", {
          ...coverAttrs(siteCover), alt: "", loading: "lazy", decoding: "async",
          referrerpolicy: "no-referrer",
        });
        img.addEventListener("error", () => img.remove());
        siteCoverNode.append(img);
      }
      host.append(siteCoverNode);
      host.append(el("p", {
        class: "v6-panel__note",
        text: [activeSite.network, activeSite.content_label, (activeSite.domains || [])[0]]
          .filter(Boolean).join(" · "),
      }));
      if (f.dsMode) {
        host.append(el("p", {
          class: "v6-panel__note",
          text: `Rilis dicari lewat DrunkenSlug NZB (kategori XXX 6000)${f.dsQuery ? `, kata kunci "${f.dsQuery}"` : ""}. Tidak ada request ke domain situs.`,
        }));
      } else {
        if (activeSite.source_label) {
          host.append(el("p", {
            class: "v6-panel__note v6-finder-advice"
              + (activeSite.source_capability === "direct_full" ? " is-direct" : ""),
            text: `Sumber yang mungkin: ${activeSite.source_label}. ${activeSite.source_note || ""}`.trim(),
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
        text: `Rilis dicari lewat DrunkenSlug NZB (kategori XXX 6000)${labels.length > 1 ? ` untuk ${labels.join(", ")}` : ""}${f.dsQuery ? `, kata kunci "${f.dsQuery}"` : ""}. Tidak ada request ke domain situs.`,
      }));
    }
    if (f.message) {
      host.append(el("p", { class: "v6-panel__note", text: f.message }));
    }
    if (f.dsMode && f.configured === false) {
      host.append(el("div", { class: "v6-inline" },
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Buka Pengaturan",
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
        text: `Pencarian situs: ${ok}/${f.siteReport.length} situs mengembalikan hasil.`,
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
          text: `Buka ${site.label || "situs"}`,
        }));
      });
      host.append(
        el("p", {
          class: "v6-panel__note",
          text: "Situs ini tidak membuka hasil pencarian publik yang bisa dibaca langsung. Buka situs resmi untuk mencari manual; pencarian otomatis tidak akan menampilkan hasil palsu.",
        }),
        links
      );
    }
    if (f.smartApplied) {
      host.append(el("p", {
        class: "v6-panel__note",
        text: "Hasil diurutkan sesuai preferensi lokal Anda. Matikan Personalisasi untuk memakai urutan situs.",
      }));
    }

    if (f.error) {
      host.append(emptyState("Pencarian tidak dapat dimuat", f.error, [
        el("button", {
          class: "v6-btn", type: "button", text: "Coba lagi",
          onclick: () => loadFinderSearch(true),
        }),
      ]));
      return;
    }
    if (f.loading && !f.items.length) {
      host.append(el("p", {
        class: "v6-panel__empty",
        text: f.dsMode ? "Mencari rilis di DrunkenSlug..." : "Mencari di situs resmi...",
      }));
      return;
    }
    if (!f.items.length) {
      if (f.dsMode) {
        host.append(emptyState(
          "Belum ada rilis DrunkenSlug",
          f.hint || (f.configured === false
            ? "Isi API key DrunkenSlug di Pengaturan untuk mencari rilis situs ini."
            : "Coba kata kunci lain atau pilih situs berbeda.")
        ));
        return;
      }
      host.append(emptyState(
        f.manualSites.length ? "Pencarian manual" : "Belum ada hasil",
        f.manualSites.length
          ? "Situs ini tidak menyediakan hasil pencarian publik; buka situs resmi lewat tautan di atas."
          : "Coba kata kunci lain, ganti situs, atau pilih jenis konten berbeda."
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
          text: f.loading ? "Memuat..." : "Muat lebih banyak",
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
      host.append(adultGateNode("Finder Manual"));
      return;
    }
    f.manual.open = true;
    host.append(
      el("div", { class: "v6-section-head" },
        el("h2", { class: "v6-section-title", text: "Finder Manual" }),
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
      toast("Kata kunci minimal 2 karakter.");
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
      el("summary", { text: `Sumber pencarian: ${sites.length} situs video Indonesia` }),
      el("p", {
        class: "v6-panel__note",
        text: "Khusus situs video Indonesia · English Adult ada di tabnya sendiri. Tidak ada situs English Adult yang dihubungi dari halaman ini.",
      }),
      el("p", {
        class: "v6-panel__note",
        text: feeders.note || "Smart Indo Finder diisolasi ke situs Indo terdaftar; English Adult punya tab sendiri.",
      }),
      el("p", {
        class: "v6-panel__note",
        text: `Situs: ${sites.map((entry) => entry.label || entry.id).join(", ")}`,
      })
    );
  }

  function indoAutoAddNote(f) {
    const note = (f.autoAdd && f.autoAdd.note)
      || "Setiap unduhan lokal dari Smart Indo Finder otomatis masuk Library dengan kategori Indo.";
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
      notes.push(`Kata kunci ${f.q.trim() ? "khusus" : "otomatis"}: ${f.queries.join(", ")}`);
    }
    if (f.duplicates > 0) {
      notes.push(`${numberLabel(f.duplicates)} duplikat lintas sumber digabung ke satu kartu.`);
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
        text: `Info pencarian${notes.length ? ` · ${numberLabel(notes.length)} catatan` : ""}`,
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
      if (intent.year) parts.push(`Tahun ${intent.year}`);
      if (intent.quality && intent.quality.label) parts.push(`Kualitas ${intent.quality.label}`);
      if (intent.duration && intent.duration.label) parts.push(`Durasi ${intent.duration.label}`);
      (Array.isArray(intent.genres) ? intent.genres : []).forEach((genre) => {
        if (genre && genre.label) parts.push(`Genre ${genre.label}`);
      });
      if (intent.actress && intent.actress.name) parts.push(`Aktris ${intent.actress.name}`);
    }
    const summary = expansion && expansion.summary ? String(expansion.summary) : "";
    if (!parts.length && !summary) return null;
    const node = el("div", { class: "v6-indo-intent" });
    if (parts.length) {
      node.append(
        el("p", { class: "v6-panel__note", text: "Intent pencarian terdeteksi" }),
        el("div", { class: "v6-chips v6-chips--static" },
          ...parts.map((text) => el("span", { class: "v6-chip v6-chip--static", text })))
      );
    }
    if (summary) {
      node.append(el("p", { class: "v6-panel__note", text: `Ekspansi kata kunci: ${summary}` }));
    }
    return node;
  }

  function indoPasteNode(f) {
    const p = f.paste || (f.paste = { url: "", loading: false, error: "", item: null, sending: false, result: "" });
    const input = el("input", {
      class: "v6-input", type: "url", value: p.url,
      placeholder: "https://… .ts · .m3u8 · .mp4 · halaman hoster",
      "aria-label": "Tempel tautan video langsung (.ts, .m3u8, .mp4) atau halaman hoster",
    });
    input.addEventListener("input", () => { p.url = input.value; });
    const note = el("p", { class: "v6-panel__note" });
    const resultBox = el("div", { class: "v6-indo-paste__result" });

    const setNote = (text) => { note.textContent = text; };
    setNote("Server membaca halaman itu sekali (HTTPS publik saja) untuk judul, kover, dan dukungan hoster. WebDL hanya ditawarkan bila host terdaftar di TorBox; selain itu gunakan unduhan lokal.");

    const resolveBtn = el("button", {
      class: "v6-btn v6-btn--primary", type: "button", text: "Periksa tautan",
    });
    const sendBtn = el("button", {
      class: "v6-btn", type: "button", text: "Kirim ke TorBox WebDL", disabled: true,
    });
    const localBtn = el("button", {
      class: "v6-btn", type: "button", text: "Unduh lokal → MP4", disabled: true,
    });

    const renderItem = (item) => {
      resultBox.replaceChildren();
      if (!item) {
        sendBtn.disabled = true;
        localBtn.disabled = true;
        return;
      }
      const hosterLabel = item.hoster || item.site_label || "Tautan";
      const supported = Boolean(item.hoster_supported);
      const badges = el("div", { class: "v6-chips v6-chips--static" },
        el("span", { class: "v6-chip v6-chip--static", text: hosterLabel }),
        el("span", {
          class: "v6-chip v6-chip--static",
          text: supported ? "Hoster TorBox didukung" : "Hoster belum terverifikasi",
        })
      );
      const noteText = String(item.note || "").trim();
      resultBox.append(videoCard(item, {
        title: item.title || hosterLabel,
        fallbackText: item.title || hosterLabel,
        initials,
        cover: coverAttrs(coverUrlFrom(item)),
        cardClass: "v6-card v6-card--adult",
        ariaLabel: item.title || hosterLabel,
        bodyNodes: [
          badges,
          item.page_url ? el("a", {
            class: "v6-btn v6-btn--sm", href: item.page_url, target: "_blank",
            rel: "noopener noreferrer", text: "Buka halaman",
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
        ? "Unduh berkas media ini (aria2c/yt-dlp). HLS .m3u8 sudah mendarat sebagai MP4; konversi hanya dijalankan bila hasilnya bukan MP4."
        : "Unduh lokal hanya untuk tautan .ts/.m3u8/.mp4 langsung.";
    };

    resolveBtn.addEventListener("click", async (event) => {
      const url = input.value.trim();
      if (!url) {
        p.error = "Tempel tautan terlebih dahulu.";
        setNote(p.error);
        return;
      }
      p.url = url;
      p.error = "";
      setNote("Membaca halaman...");
      try {
        await runAsyncAction(event.currentTarget, async () => {
          const data = await api("/api/adult/link/resolve", jsonBody({ url }));
          p.item = data.item || null;
          const supported = Boolean(p.item && p.item.hoster_supported);
          setNote(data.item && data.item.note
            ? data.item.note
            : supported
              ? "Tautan dibaca. Host ini didukung TorBox WebDL; Anda juga bisa mengunduh lokal."
              : "Tautan dibaca. Host ini tidak didukung TorBox WebDL; gunakan unduhan lokal, pemutar, atau buka halaman.");
          renderItem(p.item);
        }, { busyText: "Memeriksa..." });
      } catch (err) {
        p.item = null;
        p.error = err.message || "Tautan tidak dapat dibaca.";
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
            sourceKey: "indo",
            posterUrl: p.item.poster_url,
          });
          const data = await api(request.endpoint, jsonBody(request.body));
          setNote(data.message || "Tautan dikirim ke TorBox WebDL; pemantauan aktif.");
          toast(data.message || "Tautan dikirim ke TorBox WebDL.");
        }, { busyText: "Mengirim..." });
      } catch (err) {
        setNote(`Gagal mengirim: ${err.message}`);
        toast(`WebDL gagal: ${err.message}`);
      }
    });

    localBtn.addEventListener("click", async (event) => {
      if (!p.item || !p.item.page_url || p.item.link_kind !== "media") return;
      const mediaUrl = p.item.page_url;
      try {
        await runAsyncAction(event.currentTarget, async () => {
          const request = downloadRequest("local", {
            stream: { url: mediaUrl, name: p.item.title || "Situs Indo" },
            sourceKey: "indo",
            meta: {
              name: p.item.title || "Situs Indo",
              description: p.item.description || "",
              poster: p.item.poster_url || "",
              _metadataSource: "roxxy",
            },
            convertMp4: true,
          });
          const data = await api(request.endpoint, jsonBody(request.body));
          const jobTitle = (data.job && data.job.title) || p.item.title || "Situs Indo";
          const engine = (data.inspection && data.inspection.engine) || "otomatis";
          setNote(`Unduhan lokal dimulai (${engine}). HLS disimpan langsung sebagai MP4; konversi hanya bila perlu.`);
          toast(`Unduhan lokal dimulai: ${jobTitle}.`);
        }, { busyText: "Memulai unduhan..." });
      } catch (err) {
        setNote(`Gagal memulai unduhan: ${err.message}`);
        toast(`Unduhan gagal: ${err.message}`);
      }
    });

    renderItem(p.item);

    return el("details", { class: "v6-indo-paste" },
      el("summary", { text: "Tempel tautan Facebook · hoster · direct URL" }),
      el("div", { class: "v6-indo-paste__body" },
        el("label", { class: "v6-field" },
          el("span", { class: "v6-field__label", text: "Tautan video atau hoster" }),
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

    const siteOptions = [["", "Semua situs"]];
    sites.forEach((site) => {
      const count = Array.isArray(site.categories) ? site.categories.length : 0;
      siteOptions.push([site.id, count ? `${site.label} · ${count} kategori` : site.label]);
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
    }, "Katalog situs Indo");
    const site = sites.find((row) => row.id === c.site);
    const cats = site && Array.isArray(site.categories) ? site.categories : [];
    const catSelect = selectInput(
      cats.length
        ? cats.map((cat) => [cat.id, cat.label])
        : [["", "Tidak ada kategori"]],
      c.cat, (value) => {
        if (!value) return;
        loadIndoCategory(value, true);
      }, "Kategori situs Indo"
    );
    catSelect.disabled = !cats.length;

    return el("details", {
      class: "v6-warning-fold v6-indo-catalog-bar",
      // A selection re-renders the tab, so the open state is stored on the
      // catalog slice instead of being reset with the DOM node.
      open: Boolean(c.open),
      ontoggle: (event) => { c.open = event.currentTarget.open; },
    },
      el("summary", { text: `Katalog situs Indo · ${numberLabel(sites.length)} situs` }),
      el("div", {
        class: "v6-warning-fold__body v6-inline",
        style: "gap:12px;flex-wrap:wrap;align-items:flex-end",
      },
        filterField("Situs katalog", siteSelect),
        filterField("Kategori", catSelect)
      )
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
    c.label = cat ? `${site.label} · ${cat.label}` : (site ? site.label : "Katalog");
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
      c.error = err.message || "Kategori gagal dimuat.";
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
      el("h3", { class: "v6-section-title", text: `Katalog · ${c.label}` }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Tutup katalog",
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
      node.append(el("p", { class: "v6-panel__empty", text: "Memuat kategori situs..." }));
      return node;
    }
    if (!c.items.length) {
      node.append(emptyState(
        "Kategori ini tidak mengembalikan kartu",
        "Situs mungkin sedang mengecilkan halaman kategori. Coba kategori lain atau kata kunci."
      ));
      return node;
    }
    node.append(el("p", {
      class: "v6-panel__note",
      text: `${numberLabel(c.items.length)} kartu${c.hasMore ? " · masih ada halaman berikutnya" : ""}.`,
    }));
    const grid = el("div", { class: "v6-grid v6-grid--discovery" });
    c.items.forEach((item) => grid.append(indoCard(item)));
    node.append(grid);
    if (c.hasMore) {
      node.append(el("div", { class: "v6-pagination" },
        el("button", {
          class: "v6-btn", type: "button",
          text: c.loading ? "Memuat..." : "Muat lebih banyak",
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
      ["relevance", "Relevan"], ["smart", "Untuk Anda"], ["duration", "Durasi"],
      ["size", "Ukuran"], ["quality", "Kualitas"],
    ];
    const sortSelect = selectInput(sortOptions, f.sort, (value) => {
      if (f.sort === value) return;
      f.sort = value;
      f.loadedKey = "";
      loadIndoFinder(true);
    }, "Urutkan hasil Indo");
    sortSelect.className = "v6-sort__select";
    const sortBar = el("label", { class: "v6-sort" },
      el("span", { class: "v6-sort__label", text: "Urut" }),
      sortSelect,
      el("span", { class: "v6-sort__caret", "aria-hidden": "true", text: "\u25BE" })
    );

    const search = discoverySearchCapsule({
      value: f.q,
      placeholder: "Kata kunci Indo opsional (mis. indonesian, janda)",
      label: "Kata kunci Smart Indo Finder",
      submitText: f.loading ? "Mencari..." : "Cari",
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
    const sortLabel = (sortOptions.find(([id]) => id === f.sort) || ["", "Relevan"])[1];
    const metaParts = [];
    if (f.items.length) metaParts.push(`${numberLabel(f.items.length)} hasil Indo`);
    metaParts.push(`Urut ${sortLabel}`);
    if (f.q.trim()) metaParts.push(`Cari \u201C${f.q.trim()}\u201D`);
    else if (f.queries.length) metaParts.push(`${numberLabel(f.queries.length)} kata kunci otomatis`);
    if (siteCount) metaParts.push(`${numberLabel(siteCount)} situs Indo`);
    if (f.hasMore) metaParts.push("masih ada halaman berikutnya");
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
      host.append(emptyState("Smart Indo Finder tidak dapat dimuat", f.error, [
        el("button", {
          class: "v6-btn", type: "button", text: "Coba lagi",
          onclick: () => loadIndoFinder(true),
        }),
      ]));
      return;
    }
    if (f.error) {
      host.append(el("p", { class: "v6-panel__note", text: `Halaman berikutnya gagal dimuat: ${f.error}` }));
    }
    if (f.loading && !f.items.length) {
      host.append(el("p", { class: "v6-panel__empty", text: "Mencari dan memfilter hasil Indo..." }));
      return;
    }
    if (!f.items.length) {
      host.append(emptyState(
        "Belum ada hasil Indo",
        "Coba kata kunci lain atau urutan berbeda. Hanya hasil yang lolos klasifikasi Indo yang ditampilkan."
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
          text: f.loading ? "Memuat..." : "Muat lebih banyak",
          disabled: f.loading,
          onclick: () => loadIndoFinder(false, true),
        })
      ));
    }
  }

  function indoCard(item) {
    const title = item.title || "Tanpa judul";
    // D-21: rating + Library verdict, plus the "Link mati" state when the HEAD
    // probe found a dead page. Source, quality, size, views, and the ranker's
    // reasons belong to the detail sheet.
    const mediaBadges = discoveryCardBadges(item);
    if (item.dead_link) {
      mediaBadges.push(el("span", {
        class: "v6-badge v6-badge--danger",
        text: "Link mati",
        title: "Pemeriksaan HEAD menandai halaman rilis ini tidak tersedia (404/410).",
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
      cover: coverAttrs(coverUrlFrom(item)),
      badges: mediaBadges,
      badgesClass: "v6-card__badges v6-card__badges--adult",
      cardClass: "v6-card v6-card--adult v6-card--hover-cover",
      ariaLabel: `Buka ${title}`,
      titleAttr: `Buka ${title}`,
      onOpen: open,
      bodyNodes: [
        discoveryFactLine([durationLabel(item.duration_sec)]),
      ],
    });
  }

  function openAdultManualLink(provider) {
    const input = el("input", {
      class: "v6-input", type: "url",
      placeholder: `https://… halaman ${provider.label || provider.id}`,
      "aria-label": "URL halaman adult",
    });
    const note = el("p", {
      class: "v6-panel__note",
      text: "Halaman tidak diunduh sekarang. TorBox WebDL mengambil link halaman saat Anda mengirimkannya.",
    });
    const box = el("div", { class: "v6-settings" },
      el("label", { class: "v6-field" },
        el("span", { class: "v6-field__label", text: "URL halaman video" }),
        input
      ),
      note
    );
    const modal = openModal(`Link manual ${provider.label || provider.id}`, box);
    box.append(el("div", { class: "v6-inline" },
      el("button", {
        class: "v6-btn v6-btn--primary", type: "button", text: "Periksa link",
         onclick: async (event) => {
           const btn = event.currentTarget;
          const url = input.value.trim();
          if (!url) {
            toast("Tempel URL halaman terlebih dahulu.");
            return;
          }
           note.textContent = "Memeriksa link...";
           try {
             await runAsyncAction(btn, async () => {
               const data = await api("/api/adult/link", jsonBody({ url }));
               modal.close();
               openAdultProviderDetail(data.item);
             }, { busyText: "Memeriksa..." });
           } catch (err) {
             note.textContent = err.message;
           }
        },
      })
    ));
  }

  function openIndoSiteDetail(item) {
    const box = el("div", { class: "v6-detail" });
    const ctx = { alive: true };
    const modal = openModal(item.title || "Situs Indo", box, () => { ctx.alive = false; });
    box.append(el("p", {
      class: "v6-panel__note",
      text: "Membaca detail dan URL media langsung dari halaman situs...",
    }));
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
          streamError = "Situs ini tidak memublikasikan URL media langsung di halaman rilisnya.";
          streamData = { streams: [], warnings: [], webdl: item.webdl || "" };
        } else {
          streamData = await api(`/api/adult/indo-site/streams?${params.toString()}`);
        }
      } catch (err) {
        streamError = err.message || "Halaman tidak memuat URL media langsung.";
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
        name: merged.title || "Situs Indo",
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
    });

    // A "Situs Indo" page is never a TorBox source: no download tag, no send
    // button. Only the release page, the player, and local downloads remain.
    const pageLink = item.page_url ? el("a", {
      class: "v6-btn v6-btn--sm",
      href: item.page_url,
      target: "_blank",
      rel: "noopener noreferrer",
      text: "Halaman rilis",
    }) : null;

    const info = detailInfo([
      detailTagRow([
        el("span", { class: "v6-tag", text: item.site_label || item.provider || "Situs Indo" }),
        el("span", { class: "v6-tag v6-tag--ok", text: "Indo" }),
        finderLibraryBadge(item),
        duration ? el("span", { class: "v6-tag", text: duration }) : null,
        item.quality ? el("span", { class: "v6-tag", text: String(item.quality) }) : null,
        adultFileSize(item) ? el("span", { class: "v6-tag", text: adultFileSize(item) }) : null,
        Number(item.views) > 0 ? el("span", { class: "v6-tag", text: `${numberLabel(item.views)} tayangan` }) : null,
        // The hybrid ranker score lives here, not on the poster: a viewer
        // reading a card does not need "Skor 0.43", but the detail sheet is
        // where the number and its reasons are worth showing.
        Number(item.finder_score) > 0
          ? el("span", {
            class: "v6-tag",
            text: `Skor ${Number(item.finder_score).toFixed(2)}`,
            title: Array.isArray(item.finder_reasons) && item.finder_reasons.length
              ? item.finder_reasons.join(" · ")
              : "Skor kecocokan dari pencarian pintar.",
          })
          : null,
      ]),
      description
        ? el("p", { class: "v6-hero__plot", text: description })
        : el("p", { class: "v6-panel__note", text: "Sinopsis tidak dipublikasikan di halaman ini." }),
      shownReasons.length
        ? el("p", { class: "v6-panel__note", text: `Cocok karena: ${shownReasons.join(" · ")}` })
        : null,
      coverSearchFor(item, { adult: true, category: "indo" }),
    ]);

    const note = el("p", {
      class: "v6-panel__note",
      text: "Situs Indo adalah halaman web; TorBox hosted tidak mengunduhnya. Unduhan lokal di bawah menyimpan berkasnya ke Library kategori Indo, atau buka halaman rilis.",
    });

    host.replaceChildren(
      detailHead(poster, info),
      el("section", { class: "v6-tool" },
        el("h3", { class: "v6-tool__title", text: "Halaman dan unduhan lokal" }),
        el("div", { class: "v6-inline" }, pageLink),
        note
      ),
      adultStreamSection(
        streamData && Array.isArray(streamData.streams) ? streamData.streams : [],
        streamData && Array.isArray(streamData.warnings) ? streamData.warnings : [],
        streamError,
        downloadMeta,
        ctx,
        // No external subtitles for Indo pages, but an explicit (empty) list
        // turns on the per-source player bar (Web/VLC/MPV) for direct media.
        [],
        []
      )
    );
  }

  function openAdultProviderDetail(item) {
    if (item.source_kind === "indo_site") {
      openIndoSiteDetail(item);
      return;
    }
    const box = el("div", { class: "v6-detail" });
    const ctx = { alive: true };
    const modal = openModal(item.title || "English Adult", box, () => { ctx.alive = false; });
    box.append(el("p", {
      class: "v6-panel__note",
      text: "Membaca detail dan sumber unduhan dari halaman provider...",
    }));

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
            streamError = retryErr.message || err.message || "Gagal membaca halaman provider.";
          }
        } else {
          streamError = err.message || "Gagal membaca halaman provider.";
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
    return downloadRequest("webdl", {
      url: merged.page_url,
      title: merged.title,
      sourceKey: "adult_feed",
      metadata,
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
        ? `Sudah ada di Library (${inLibrary.length}): ${inLibrary.map((it) => it.title || it.id).join(" · ")}`
        : wasInLibrary.length
          ? `Pernah ada di Library${wasInLibrary[0].deleted_at ? ` sejak ${wasInLibrary[0].deleted_at}` : ""}. Unduh lagi untuk memasukkannya kembali.`
          : "Belum ada judul serupa di Library kategori English Adult.",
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
      if (merged.health_ratio != null) cardFacts.push(`Rasio ${merged.health_ratio}`);
    }
    if (merged.kind === "usenet" && merged.published) cardFacts.push(String(merged.published));
    const webdlTag = webdlState === "ok"
      ? el("span", { class: "v6-tag v6-tag--ok", text: "WebDL didukung" })
      : webdlState === "conditional"
        ? el("span", { class: "v6-tag v6-tag--warn", text: "WebDL belum pasti" })
        : null;
    const pageLink = merged.page_url ? el("a", {
      class: "v6-btn v6-btn--sm",
      href: merged.page_url,
      target: "_blank",
      rel: "noopener noreferrer",
      text: "Halaman rilis",
    }) : null;

    const info = detailInfo([
      detailTagRow([
        el("span", { class: "v6-tag", text: merged.site_label || merged.provider || "Adult" }),
        duration ? el("span", { class: "v6-tag", text: duration }) : null,
        Number(merged.rating) > 0 ? el("span", { class: "v6-tag", text: `★ ${Number(merged.rating).toFixed(1)}` }) : null,
        merged.views ? el("span", { class: "v6-tag", text: `${numberLabel(merged.views)} tayangan` }) : null,
        webdlTag,
      ]),
      description
        ? el("p", { class: "v6-hero__plot", text: description })
        : el("p", { class: "v6-panel__note", text: "Sinopsis belum tersedia dari halaman provider." }),
      // D-21: the card keeps only the rating and the Library verdict, so the
      // facts it used to stack under the title (size, torrent sources, seeds,
      // peers, leech, ratio, publish date) are listed here.
      cardFacts.length
        ? el("p", { class: "v6-panel__note", text: cardFacts.join(" | ") })
        : null,
      uniqueTags.length
        ? detailTagRow(uniqueTags.slice(0, 8))
        : null,
      libraryNote,
      coverSearchFor(merged, { adult: true }),
    ]);

    // The WebDL action only exists for a supported host. An unsupported page
    // is explained once, on its source card (`capabilityNote`), not here.
    const note = el("p", {
      class: "v6-panel__note",
      text: canWebdl
        ? "Link halaman dikirim ke TorBox WebDL; monitor mengimpor ke Library sebagai English Adult. Batas WebDL: 100 GB per tautan."
        : "Gunakan kartu sumber di bawah untuk memutar atau mengunduh berkas, atau buka halaman rilis.",
    });
    const webdlButton = canWebdl ? el("button", {
      class: "v6-btn v6-btn--primary", type: "button",
      text: "Simpan ke TorBox Cloud (WebDL)",
    }) : null;
    if (webdlButton) webdlButton.addEventListener("click", async (event) => {
      try {
        await runAsyncAction(event.currentTarget, async () => {
          const request = adultWebdlRequest(merged, tpdb, page);
          const data = await api(request.endpoint, jsonBody(request.body));
          note.textContent = `${data.message || "Terkirim ke TorBox WebDL."}${data.tracked_id ? ` (monitor #${data.tracked_id})` : ""}`;
          toast(data.message || "Link dikirim ke TorBox WebDL.");
          modal.close();
        }, { busyText: "Mengirim..." });
      } catch (err) {
        note.textContent = `Gagal mengirim: ${err.message}`;
        toast(`Gagal mengirim: ${err.message}`);
      }
    });

    const statusHost = el("div");
    const statusButton = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Cek status unduhan",
      onclick: (event) => runAsyncAction(
        event.currentTarget,
        () => refreshAdultStatus(statusHost, merged.title || ""),
        { busyText: "Memuat..." },
      ),
    });

    host.replaceChildren(
      detailHead(poster, info),
      el("section", { class: "v6-tool" },
        el("h3", { class: "v6-tool__title", text: "Simpan ke Library" }),
        el("div", { class: "v6-inline" }, webdlButton, pageLink),
        note
      ),
      adultStreamSection(
        streamData && Array.isArray(streamData.streams) ? streamData.streams : [],
        streamData && Array.isArray(streamData.warnings) ? streamData.warnings : [],
        streamError,
        adultDownloadMeta(merged, tpdb, page),
        ctx
      ),
      el("section", { class: "v6-tool" },
        el("h3", { class: "v6-tool__title", text: "Status unduhan" }),
        el("div", { class: "v6-inline" }, statusButton),
        statusHost
      )
    );
  }

  async function refreshAdultStatus(host, title) {
    host.replaceChildren(el("p", { class: "v6-panel__note", text: "Memuat status unduhan..." }));
    try {
      const params = new URLSearchParams({ title: String(title || "").trim() });
      const [torbox, local] = await Promise.all([
        api(`/api/adult/download-status?${params.toString()}`),
        api("/api/adult/local-status"),
      ]);
      const rows = [];
      [["active", "Aktif"], ["syncing", "Sinkron"], ["imported", "Baru diimpor"]].forEach(([key, label]) => {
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
          job.title || "Unduhan lokal",
          [`Lokal ${job.engine || ""}`, job.message || "", Number.isFinite(progress) ? `${Math.round(normalizeProgress(progress))}%` : ""].filter(Boolean).join(" · "),
          pill(job.status || "queued")
        ));
      });
      host.replaceChildren(...(rows.length
        ? rows
        : [el("p", { class: "v6-panel__note", text: "Tidak ada unduhan aktif untuk judul ini." })]));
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
      class: "v6-btn v6-btn--sm", type: "button", text: "Analisis ulang",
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
            ? `Sumber stream tidak tersedia: ${streamError}. WebDL di atas tetap bisa dipakai.`
            : "Tidak ada sumber stream langsung dari halaman provider. WebDL di atas tetap bisa dipakai.",
        }));
        return;
      }
      list.append(el("p", {
        class: "v6-panel__note",
        text: "Setiap sumber dianalisis otomatis: Cached TorBox, Torrent/NZB ke TorBox, atau unduh lokal dengan yt-dlp/aria2c.",
      }));
      const queue = [];
       const entries = streams.map((stream, index) => {
         const entry = adultStreamCard(stream, index, downloadMeta, ctx, subtitleList, playerSubtitles);
         queue.push(entry.analyze);
         return { stream, entry };
       });
       list.append(...groupedSourceNodes(entries.map(({ stream }) => stream), (stream) => {
         const entry = entries.find((item) => item.stream === stream);
         return entry ? entry.entry.card : null;
       }));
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
        el("h3", { class: "v6-tool__title", text: "Sumber unduhan" }),
        el("span", { class: "v6-panel__note", text: streams.length ? `${numberLabel(streams.length)} sumber` : "" }),
        el("span", { style: "flex:1 1 auto" }),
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
    const filename = (stream.behaviorHints && stream.behaviorHints.filename) || stream.filename || "Nama file mengikuti server";
    const status = el("p", { class: "v6-stream__status", text: "Menunggu analisis..." });
    const analysisHost = el("div", { class: "v6-stream__analysis" });

    const card = el("div", { class: "v6-stream" },
      el("div", { class: "v6-stream__head" },
        el("p", { class: "v6-stream__name", text: stream.name || `Sumber ${index + 1}` }),
        el("div", { class: "v6-tagrow" },
          stream.quality ? el("span", { class: "v6-tag", text: String(stream.quality) }) : null,
          stream.content_label && stream.source !== "trailer"
            ? el("span", {
              class: "v6-tag" + (stream.is_full ? " v6-tag--ok" : ""),
              text: stream.content_label,
            })
            : null,
          routeTag
        )
      ),
      el("p", { class: "v6-stream__file", text: filename }),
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
    host.replaceChildren(el("p", { class: "v6-panel__note", text: "Menganalisis URL dan tipe stream..." }));
    let analysis = null;
    try {
      const data = await api("/api/roxxy/analyze", jsonBody({ stream }));
      analysis = data.analysis || {};
    } catch (err) {
      if (!ctx.alive) return;
      status.className = "v6-stream__status is-error";
      status.textContent = "Analisis gagal";
      host.replaceChildren(el("p", { class: "v6-panel__note", text: `Analisis gagal: ${err.message}` }));
      return;
    }
    if (!ctx.alive) return;

    const size = analysis.content_length ? formatBytes(analysis.content_length) : "";
    const metaBits = [analysis.quality, size].filter(Boolean).join(" · ");
    const engine = String(analysis.engine || "manual").replace("pending_http_inspection", "HTTP");
    if (engine) routeTag.textContent = engine;

    const resolved = Boolean(analysis.resolved);
    status.className = "v6-stream__status " + (resolved ? "is-ok" : "is-warn");
    status.textContent = resolved ? "Sumber siap diunduh" : "Pilih sumber secara manual";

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
      text: `Rute: ${engine}${metaBits ? ` · ${metaBits}` : ""}`,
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
          ? "Torrent ter-cache di TorBox."
          : analysis.cache_status === false
            ? "Torrent belum ter-cache; opsi uncached akan mengunduhnya melalui TorBox."
            : "Status cache tidak dapat diperiksa; opsi cached dinonaktifkan.",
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
          text: option.label || option.engine || "Unduh",
        });
        if (disabled) {
          button.disabled = true;
          button.title = cachedUnavailable
            ? "Torrent belum ter-cache atau status cache tidak tersedia."
            : (option.disabled_reason || "Rute ini belum tersedia.");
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
      nodes.push(el("p", { class: "v6-panel__note", text: "Tidak ada rute unduhan otomatis untuk sumber ini." }));
    }
    host.replaceChildren(...nodes);
  }

  async function confirmIfInLibrary(downloadMeta, actionLabel) {
    const meta = downloadMeta || {};
    if (!meta.in_library) return true;
    const match = meta.library_match || {};
    const label = match.title || match.file_name || meta.name || "Judul ini";
    return confirmDialog({
      title: "Sudah ada di Library",
      message: `${label} sudah ada di Library.${
        match.file_name && match.file_name !== label ? ` File: ${match.file_name}.` : ""
      } Tetap ${actionLabel || "kirim"}?`,
      confirmLabel: "Lanjutkan",
      danger: false,
    });
  }

  async function sendAdultStreamToTorbox(stream, analysis, option, button, downloadMeta, ctx, subtitles) {
    const label = button.textContent;
    const kind = option.kind === "usenet" ? "usenet" : "torrent";
    const subtitleList = Array.isArray(subtitles) ? subtitles : [];
    if (!await confirmIfInLibrary(downloadMeta, "kirim ke TorBox")) return;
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
        toast(data.message || `Dikirim ke TorBox (${option.label || kind}).`);
      }, { busyText: "Mengirim..." });
    } catch (err) {
      if (!ctx.alive) return;
      toast(`Gagal mengirim ke TorBox: ${err.message}`);
    }
  }

  async function startAdultStreamLocal(stream, engine, button, downloadMeta, ctx, subtitles) {
    const label = engine === "aria2c" ? "aria2c" : "yt-dlp";
    if (!await confirmIfInLibrary(downloadMeta, "unduh lokal")) return;
    if (!await confirmDialog({
      title: "Unduhan lokal",
      message: `Mulai unduhan lokal "${downloadMeta.name || "Roxxy"}" memakai ${label}? File disimpan ke folder unduhan di Pengaturan.`,
      confirmLabel: "Mulai unduh",
      danger: false,
    })) return;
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
        toast(`Unduhan lokal dimulai: ${(data.job && data.job.title) || downloadMeta.name || "Roxxy"}.`);
      }, { busyText: "Memulai..." });
    } catch (err) {
      if (!ctx.alive) return;
      toast(`Gagal memulai unduhan lokal: ${err.message}`);
    }
  }

  function openAdultNzbItem(item) {
    const box = el("div", { class: "v6-settings" });
    const modal = openModal(item.title || "Hasil NZB", box);
    const metadata = {
      name: item.title || "English Adult NZB",
      description: `Index sumber: ${item.indexer_label || item.indexer || "NZB Gratis"}`,
      _metadataSource: "adult_nzb",
    };
    const note = el("p", {
      class: "v6-panel__note",
      text: "NZB diambil dari indexer lalu dikirim sebagai file ke TorBox Usenet. TorBox menangani proses unduh dan pemrosesan hasilnya.",
    });
    const submit = el("button", {
      class: "v6-btn v6-btn--primary", type: "button", text: "Kirim NZB ke TorBox",
    });
    submit.addEventListener("click", async (event) => {
      if (!await confirmDialog({
        title: "Kirim NZB",
        message: `Kirim NZB "${item.title || "English Adult"}" ke TorBox?`,
        confirmLabel: "Kirim NZB",
        danger: false,
      })) return;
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
          note.textContent = data.message || "NZB terkirim ke TorBox Usenet.";
          toast(data.message || "NZB terkirim ke TorBox.");
          modal.close();
        }, { busyText: "Mengirim NZB..." });
      } catch (err) {
        const extra = err.data || {};
        const premium = Boolean(extra.premium) || /premium|401|403/i.test(String(err.message || ""));
        const hint = premium
          ? "API key NZBFinder hanya berfungsi pada akun premium."
          : "Coba lagi, pilih indexer lain, atau gunakan sumber torrent alternatif di bawah.";
        note.textContent = `Pengiriman gagal: ${err.message} ${hint}`;
        toast(`Pengiriman NZB gagal: ${hint}`);
        submit.textContent = "Coba lagi";
      }
    });

    const torrentHost = el("div", { class: "v6-tool__result" });
    const torrentButton = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Cari sumber torrent",
    });
    torrentButton.addEventListener("click", async (event) => {
      torrentHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Mencari di indexer gratis..." }));
      try {
        await runAsyncAction(event.currentTarget, async () => {
          const data = await api(`/api/adult/nzb/torrents?q=${encodeURIComponent(item.title || "")}`);
          renderAdultTorrentResults(torrentHost, data, metadata, modal);
        }, { busyText: "Mencari torrent..." });
      } catch (err) {
        torrentHost.replaceChildren(el("p", { class: "v6-panel__note", text: `Pencarian torrent gagal: ${err.message}` }));
      }
    });

    box.append(
      el("p", { class: "v6-panel__note", text: [item.indexer_label || "NZB Indexer", adultFileSize(item), item.published].filter(Boolean).join(" · ") }),
      el("p", { class: "v6-panel__note", text: "Sumber unduhan: NZB Usenet. Tidak ada unduhan lokal atau WebDL pada hasil ini." }),
      note,
      el("div", { class: "v6-inline" }, submit),
      el("h3", { class: "v6-tool__title", text: "Sumber torrent alternatif" }),
      el("p", { class: "v6-panel__note", text: "Cari hash torrent dari SolidTorrents, APIBay, dan Sukebei. Seeds dan leechers mengikuti laporan indexer." }),
      torrentButton,
      torrentHost
    );
  }

  function renderAdultTorrentResults(host, data, metadata, modal) {
    const providers = Array.isArray(data.providers) ? data.providers : [];
    const statusText = providers.map((entry) => {
      const label = entry.status === "results"
        ? `${entry.count} hasil`
        : entry.status === "no_results"
          ? "tanpa hasil"
          : `gangguan${entry.error ? ` (${entry.error})` : ""}`;
      return `${entry.provider}: ${label}`;
    }).join(" · ");
    const rows = Array.isArray(data.items) ? data.items : [];
    if (!rows.length) {
      host.replaceChildren(
        el("p", { class: "v6-panel__note", text: "Tidak ditemukan sumber torrent yang cocok." }),
        ...(statusText ? [el("p", { class: "v6-panel__note", text: statusText })] : [])
      );
      return;
    }
    const nodes = [
      el("p", { class: "v6-panel__note", text: `${rows.length} sumber, diurutkan menurut seeds terbanyak lalu rasio seeds/leechers.` }),
    ];
    if (statusText) nodes.push(el("p", { class: "v6-panel__note", text: statusText }));
    rows.forEach((torrent) => {
      const counts = [
        `Seeds ${torrent.seeders == null ? "—" : numberLabel(torrent.seeders)}`,
        `Peers ${torrent.peers == null ? "—" : numberLabel(torrent.peers)}`,
        `Leech ${torrent.leechers == null ? "—" : numberLabel(torrent.leechers)}`,
        ...(torrent.health_ratio != null ? [`Rasio ${torrent.health_ratio}`] : []),
      ].join(" · ");
      const send = el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Kirim torrent",
        onclick: async (event) => {
          if (!await confirmDialog({
            title: "Kirim torrent",
            message: `TorBox akan mengambil "${torrent.title || "English Adult"}" sebagai torrent uncached. Ketersediaan swarm bisa berbeda dari angka indexer.`,
            confirmLabel: "Kirim torrent",
            danger: false,
          })) return;
          runAsyncAction(event.currentTarget, async () => {
            const sources = (torrent.sources || [torrent.source]).filter(Boolean).join(", ");
            const torrentMetadata = {
              ...metadata,
              name: torrent.title || metadata.name || "English Adult",
              description: `Torrent indexer: ${sources || "Indexer"}`,
              _metadataSource: "adult_nzb",
            };
            const request = downloadRequest("torrent", {
              magnet: torrent.magnet,
              cacheMode: "uncached",
              title: torrent.title || metadata.name || "English Adult torrent",
              sourceKey: "adult_feed",
              metadata: torrentMetadata,
            });
            const result = await api(request.endpoint, jsonBody(request.body));
            toast(result.message || "Torrent dikirim ke TorBox Cloud.");
            modal.close();
          }, { busyText: "Mengirim..." }).catch((err) => toast(`Pengiriman torrent gagal: ${err.message}`));
        },
      });
      nodes.push(row(
        torrent.title || "Torrent",
        [Array.isArray(torrent.sources) ? torrent.sources.join(" + ") : torrent.source || "Indexer", counts].filter(Boolean).join(" · "),
        send
      ));
    });
    host.replaceChildren(...nodes);
  }

  function openAdultTorrentItem(item) {
    const sources = (item.sources || [item.source]).filter(Boolean).join(" + ") || "Indexer torrent";
    const metadata = {
      name: item.title || "English Adult torrent",
      description: `Torrent indexer: ${sources}`,
      _metadataSource: "adult_nzb",
    };
    const box = el("div", { class: "v6-settings" });
    const modal = openModal(item.title || "Torrent English Adult", box);
    const values = [
      item.size_bytes ? `Ukuran: ${formatBytes(item.size_bytes)}` : "Ukuran: tidak tersedia",
      `Seeds: ${item.seeders == null ? "Tidak tersedia" : numberLabel(item.seeders)}`,
      `Peers: ${item.peers == null ? "Tidak tersedia" : numberLabel(item.peers)}`,
      `Leech: ${item.leechers == null ? "Tidak tersedia" : numberLabel(item.leechers)}`,
      ...(item.health_ratio != null ? [`Rasio seeds/leechers: ${item.health_ratio}`] : []),
    ];
    const send = el("button", {
      class: "v6-btn v6-btn--primary", type: "button", text: "Kirim torrent ke TorBox",
    });
    send.addEventListener("click", async () => {
      if (!await confirmDialog({
        title: "Kirim torrent",
        message: `TorBox akan mengunduh "${item.title || "English Adult"}" sebagai torrent uncached.`,
        confirmLabel: "Kirim torrent",
        danger: false,
      })) return;
      runAsyncAction(send, async () => {
        const request = downloadRequest("torrent", {
          magnet: item.magnet,
          cacheMode: "uncached",
          title: item.title || "English Adult torrent",
          sourceKey: "adult_feed",
          metadata,
        });
        const result = await api(request.endpoint, jsonBody(request.body));
        toast(result.message || "Torrent dikirim ke TorBox Cloud.");
        modal.close();
      }, { busyText: "Mengirim..." }).catch((err) => toast(`Pengiriman torrent gagal: ${err.message}`));
    });
    box.append(
      el("p", { class: "v6-panel__note", text: `${sources} · Torrent uncached` }),
      el("p", { class: "v6-panel__note", text: values.join(" · ") }),
      el("p", { class: "v6-panel__note", text: "Angka swarm berasal dari indexer dan dapat berubah ketika TorBox terhubung ke torrent." }),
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
      subtitle: "Rating tertinggi dari katalog publik, lalu jumlah tayangan.",
    },
    {
      id: "rt_sexiest_all_time",
      title: "Sexiest Movies of all time",
      subtitle: "Film umum pilihan Rotten Tomatoes - Hollywood, Netflix, Prime Video, HBO - dengan cover, sinopsis, dan trailer.",
    },
    {
      id: "for_you",
      title: "Adults Videos Based on preferences",
      subtitle: "Dipersonalisasi dari studio, genre, dan pemain favorit di Library.",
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
      f.defsError = err.message || "Feed tidak dapat dimuat.";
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
      const data = await api(`/api/adult/feeds/${encodeURIComponent(id)}${qs ? "?" + qs : ""}`);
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
        f.error = err.message || "Feed tidak dapat dimuat.";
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
      host.append(adultGateNode("Discovery Feeds 18+"));
      return;
    }
    if (movie) {
      if (f.feedId !== MOVIE_FEED_ID) { f.feedId = MOVIE_FEED_ID; f.loadedKey = ""; }
      if (!f.defsLoaded && !f.defsLoading && !f.defsError) loadFeedDefinitions(false);
      if (!f.loading && !f.error && f.loadedKey !== MOVIE_FEED_ID) {
        loadFeedItems(MOVIE_FEED_ID, false);
      }
    } else {
      if (isMovieFeedId(f.feedId)) { f.feedId = "best_all_time"; f.loadedKey = ""; }
      ensureFeeds(false);
    }

    const header = el("div", { class: "v6-section-head" },
      el("h2", { class: "v6-section-title", text: movie ? "Film Kurasi" : "Discovery Feeds" }),
      el("span", {
        class: "v6-panel__note",
        text: movie
          ? "Film umum kurasi Rotten Tomatoes - Hollywood, Netflix, Prime Video, HBO"
          : "18+ - katalog publik dengan pemeriksaan sumber otomatis",
      }),
      el("span", { style: "flex:1 1 auto" }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button",
        text: f.loading ? "Memuat..." : "Segarkan feed",
        disabled: f.loading,
        onclick: () => loadFeedItems(f.feedId, true),
      }),
      movie ? null : adultGateExitButton()
    );
    host.append(header);

    const chips = el("div", { class: "v6-chips", role: "tablist", "aria-label": "Discovery Feed" });
    visibleFeedDefinitions(movie).forEach((definition) => {
      const active = f.feedId === definition.id;
      chips.append(el("button", {
        class: "v6-chip" + (active ? " is-active" : ""),
        type: "button", role: "tab", text: definition.title,
        "aria-selected": active ? "true" : "false",
        onclick: () => selectFeed(definition.id),
      }));
    });
    host.append(chips);

    const active = feedDefinition(f.feedId);
    renderCatalog(host, {
      emptyState,
      intro: el("p", { class: "v6-panel__note", text: active.subtitle || "" }),
      error: f.defsError || f.error,
      errorTitle: f.defsError ? "Feed tidak dapat dimuat" : "Feed gagal dimuat",
      errorActions: [
        f.defsError
          ? el("button", { class: "v6-btn", type: "button", text: "Coba lagi", onclick: () => loadFeedDefinitions(true) })
          : el("button", { class: "v6-btn", type: "button", text: "Coba lagi", onclick: () => loadFeedItems(f.feedId, true) }),
      ],
      loading: f.loading,
      loadingText: "Memuat feed dari katalog publik...",
      items: f.needsPreferences ? [] : f.items,
      empty: f.needsPreferences
        ? {
          title: "Preferensi belum tersedia",
          body: f.message || "Tonton atau impor video dewasa ke Library agar feed ini dapat dipersonalisasi.",
          actions: [
            el("button", {
              class: "v6-btn v6-btn--primary", type: "button", text: "Buka Adults Media Finder",
              onclick: () => switchDiscoverTab("finder"),
            }),
          ],
        }
        : {
          title: "Tidak ada item",
          body: f.message || "Katalog publik tidak mengembalikan hasil untuk feed ini.",
          actions: [
            el("button", { class: "v6-btn", type: "button", text: "Coba lagi", onclick: () => loadFeedItems(f.feedId, true) }),
          ],
        },
      message: f.needsPreferences ? "" : f.message,
      renderItem: (item) => feedCard(item),
      hasMore: Boolean(f.hasMore && f.items.length && !f.needsPreferences),
      moreLabel: "Muat lebih banyak",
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
    }, el("summary", { text: "Mesin Pencari Film" }));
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
      section.append(el("p", { class: "v6-panel__empty", text: "Memuat daftar kurasi..." }));
      host.append(section);
      return;
    }

    // Main categories (General Movies / Sexiest Movies of all time) are
    // underlined sub-tabs, the same primitive as the channel tabs above.
    const mainTabs = el("div", {
      class: "v6-channel-tabs v6-channel-tabs--sub", role: "tablist", "aria-label": "Kategori Film Kurasi",
    });
    c.mains.forEach((main) => {
      const active = c.main === main.id;
      mainTabs.append(el("button", {
        class: "v6-channel-tab" + (active ? " is-active" : ""), type: "button", role: "tab",
        text: main.title, title: main.subtitle || "", "aria-selected": active ? "true" : "false",
        onclick: () => selectCuratedMain(main.id),
      }));
    });
    section.append(mainTabs);

    const subs = (activeMain && activeMain.subs) || [];
    const toolbar = el("div", { class: "v6-discover-toolbar" });
    if (subs.length) {
      const subBar = el("div", { class: "v6-segmented", role: "group", "aria-label": "Sub-kategori Film Kurasi" });
      subs.forEach((sub) => {
        const active = c.sub === sub.id;
        subBar.append(el("button", {
          class: "v6-segmented__btn" + (active ? " is-active" : ""), type: "button",
          text: sub.title, title: `${sub.label} - ${sub.item_count || 0} film`,
          "aria-pressed": active ? "true" : "false",
          onclick: () => selectCuratedSub(sub.id),
        }));
      });
      toolbar.append(subBar);
    }
    toolbar.append(el("span", { style: "flex:1 1 auto" }));
    toolbar.append(el("button", {
      class: "v6-btn v6-btn--sm", type: "button",
      text: (c.loading || c.loadingMore) ? "Memuat..." : "Segarkan feed",
      disabled: c.loading || c.loadingMore || !c.sub,
      onclick: () => loadCuratedItems(c.sub, true),
    }));
    if (c.sub === "sexiest_porn_db" && activeSub && activeSub.crawl_complete) {
      toolbar.append(el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Enrich metadata katalog",
        disabled: c.loading || c.loadingMore,
        onclick: () => runTask("enrichFilmAdult", "Enrich film-adult"),
      }));
    }
    section.append(toolbar);

    if (activeSub) {
      const parts = [];
      const count = (c.serverPaged && c.resultTotal) ? c.resultTotal : activeSub.item_count;
      if (count) parts.push(`${numberLabel(count)} film`);
      if (activeSub.label) parts.push(activeSub.label);
      if (activeSub.paged || activeSub.crawl_total_pages) {
        const cp = activeSub.crawl_page || 0;
        const ct = activeSub.crawl_total_pages || 0;
        if (ct) parts.push(`crawl halaman ${cp}/${ct}` + (activeSub.crawl_complete ? " selesai" : ""));
      }
      if (c.serverPaged && c.resultPages > 1) parts.push(`halaman ${c.page}/${c.resultPages}`);
      if (activeSub.last_error) parts.push(activeSub.last_error);
      if (parts.length) {
        section.append(el("p", { class: "v6-discover-meta", text: parts.join(" \u00B7 ") }));
      }
    }

    // The adult curation (Sexiest Movies of all time) carries the same 18+ gate
    // as the adult tabs; the mainstream main chip stays open.
    if (activeSub && curatedSubAdult(activeSub) && !curatedApproved()) {
      section.append(adultGateNode("Film Kurasi 18+"));
      host.append(section);
      return;
    }

    renderCatalog(section, {
      emptyState,
      error: c.error,
      errorTitle: "Feed kurasi gagal dimuat",
      errorActions: [
        el("button", { class: "v6-btn", type: "button", text: "Coba lagi", onclick: () => loadCuratedItems(c.sub, true) }),
      ],
      loading: c.loading,
      loadingText: "Mengambil daftar film dari situs kurasi...",
      filters: c.sub === "sexiest_porn_db" ? curatedFilterPanel(c) : null,
      items: c.items,
      empty: (() => {
        const hasFilters = curatedFiltersActive(c);
        return {
          title: hasFilters ? "Tidak ada film yang cocok" : "Tidak ada film",
          body: c.message || (hasFilters
            ? "Coba longgarkan filter atau reset untuk melihat katalog penuh."
            : "Sumber kurasi tidak mengembalikan film untuk sub-kategori ini."),
          actions: [
            el("button", {
              class: "v6-btn", type: "button",
              text: hasFilters ? "Reset filter" : "Coba lagi",
              onclick: () => (hasFilters ? curatedResetFilters(c) : loadCuratedItems(c.sub, true)),
            }),
          ],
        };
      })(),
      message: c.message,
      renderItem: (item) => feedCard(item),
      hasMore: Boolean(c.hasMore),
      moreLabel: c.serverPaged ? "Muat halaman berikutnya" : "Muat lebih banyak film",
      moreLoadingText: "Mengambil batch berikutnya...",
      moreLoading: c.loadingMore,
      moreNote: c.serverPaged
        ? "Halaman berikutnya dibaca dari katalog lokal, tanpa crawl baru."
        : "Batch berikutnya diambil dari sumber asli dan disimpan permanen di katalog lokal.",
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
      field("Pencarian katalog", el("input", { class: "v6-input", type: "search", placeholder: "Judul, sutradara, cast, genre", value: cf.q, oninput: (e) => { cf.q = e.target.value; }, onkeydown: (e) => { if (e.key === "Enter") applyFilters(); } })),
      field("Rating minimum", el("select", { class: "v6-select", value: cf.ratingMin, onchange: (e) => { cf.ratingMin = e.target.value; applyFilters(); } },
        el("option", { value: "", text: "Semua rating" }), el("option", { value: "5", text: "Rating \u2265 5" }), el("option", { value: "6", text: "Rating \u2265 6" }), el("option", { value: "7", text: "Rating \u2265 7" }), el("option", { value: "8", text: "Rating \u2265 8" }), el("option", { value: "9", text: "Rating \u2265 9" }))),
      field("Tahun dari", el("input", { class: "v6-input", type: "number", min: "1900", max: "2100", placeholder: "mis. 1990", value: cf.yearFrom, onchange: (e) => { cf.yearFrom = e.target.value; applyFilters(); } })),
      field("Tahun sampai", el("input", { class: "v6-input", type: "number", min: "1900", max: "2100", placeholder: "mis. 2026", value: cf.yearTo, onchange: (e) => { cf.yearTo = e.target.value; applyFilters(); } })),
      field("Genre", el("input", { class: "v6-input", type: "text", placeholder: "Pisahkan dengan koma", value: cf.genre, onchange: (e) => { cf.genre = e.target.value; applyFilters(); } })),
      field("Mode genre", el("select", { class: "v6-select", value: cf.genreMode, onchange: (e) => { cf.genreMode = e.target.value; applyFilters(); } },
        el("option", { value: "or", text: "Salah satu" }), el("option", { value: "and", text: "Semua" }))),
      field("Sutradara", el("input", { class: "v6-input", type: "text", placeholder: "mis. Michel Ricaud", value: cf.director, oninput: (e) => { cf.director = e.target.value; }, onkeydown: (e) => { if (e.key === "Enter") applyFilters(); } })),
      field("Cast", el("input", { class: "v6-input", type: "text", placeholder: "mis. Rocco Siffredi", value: cf.cast, oninput: (e) => { cf.cast = e.target.value; }, onkeydown: (e) => { if (e.key === "Enter") applyFilters(); } })),
      field("Durasi min (detik)", el("input", { class: "v6-input", type: "number", min: "0", placeholder: "mis. 3600", value: cf.durationMin, onchange: (e) => { cf.durationMin = e.target.value; applyFilters(); } })),
      field("Durasi maks (detik)", el("input", { class: "v6-input", type: "number", min: "0", placeholder: "mis. 7200", value: cf.durationMax, onchange: (e) => { cf.durationMax = e.target.value; applyFilters(); } })),
      field("Metadata", el("select", { class: "v6-select", value: cf.metadata, onchange: (e) => { cf.metadata = e.target.value; applyFilters(); } },
        el("option", { value: "all", text: "Semua" }), el("option", { value: "complete", text: "Lengkap" }), el("option", { value: "incomplete", text: "Belum lengkap" }), el("option", { value: "poster", text: "Ada cover" }), el("option", { value: "no_poster", text: "Tanpa cover" }))),
      field("Urutkan", el("select", { class: "v6-select", value: cf.sort, onchange: (e) => { cf.sort = e.target.value; applyFilters(); } },
        el("option", { value: "rank", text: "Urutan katalog" }), el("option", { value: "recommended", text: "Rekomendasi (rating + metadata)" }), el("option", { value: "rating_desc", text: "Rating tertinggi" }), el("option", { value: "rating_asc", text: "Rating terendah" }), el("option", { value: "year_desc", text: "Terbaru" }), el("option", { value: "year_asc", text: "Terlama" }), el("option", { value: "title_asc", text: "Judul A-Z" }), el("option", { value: "title_desc", text: "Judul Z-A" }), el("option", { value: "duration_desc", text: "Durasi terpanjang" }), el("option", { value: "duration_asc", text: "Durasi terpendek" }), el("option", { value: "added_desc", text: "Baru ditambahkan" }), el("option", { value: "metadata_desc", text: "Metadata terlengkap" })))
    );
    bar.append(panel);

    const active = [];
    if (cf.q) active.push(`Cari: ${cf.q}`);
    if (cf.ratingMin) active.push(`Rating \u2265 ${cf.ratingMin}`);
    if (cf.yearFrom) active.push(`Dari ${cf.yearFrom}`);
    if (cf.yearTo) active.push(`Sampai ${cf.yearTo}`);
    if (cf.genre) active.push(`Genre: ${cf.genre} (${cf.genreMode === "and" ? "semua" : "salah satu"})`);
    if (cf.director) active.push(`Sutradara: ${cf.director}`);
    if (cf.cast) active.push(`Cast: ${cf.cast}`);
    if (cf.durationMin) active.push(`Durasi \u2265 ${cf.durationMin}s`);
    if (cf.durationMax) active.push(`Durasi \u2264 ${cf.durationMax}s`);
    if (cf.metadata && cf.metadata !== "all") active.push(({
      complete: "Metadata lengkap", incomplete: "Metadata belum lengkap", poster: "Ada cover", no_poster: "Tanpa cover",
    })[cf.metadata] || cf.metadata);
    if (cf.sort && cf.sort !== "rank") active.push(`Urut: ${({ rating_desc: "rating", rating_asc: "rating+", year_desc: "terbaru", year_asc: "terlama", title_asc: "judul A-Z", title_desc: "judul Z-A", duration_desc: "durasi", duration_asc: "durasi+", recommended: "rekomendasi", added_desc: "baru", metadata_desc: "metadata" })[cf.sort] || cf.sort}`);
    if (active.length) bar.append(el("div", { class: "v6-chips" }, ...active.map((label) => el("span", { class: "v6-chip is-active", text: label }))));
    return bar;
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
      c.mainsError = err.message || "Daftar kurasi tidak dapat dimuat.";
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
      const data = await api(`/api/curated/feeds/${encodeURIComponent(subId)}${qs}`);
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
      c.error = err.message || "Feed kurasi tidak dapat dimuat.";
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
    const section = el("section", { class: "v6-tool" },
      el("h2", { class: "v6-section-title", text: "Mesin Pencari Film" }),
      el("p", {
        class: "v6-panel__note",
        text: "Cari judul di TMDb dan Rotten Tomatoes, lalu periksa Cached TorBox, torrent uncached, dan NZB per film.",
      })
    );
    const search = discoverySearchCapsule({
      value: s.q,
      placeholder: "Judul film, mis. Body Heat...",
      label: "Kata kunci pencarian film",
      submitText: s.loading ? "Mencari..." : "Cari film",
      disabled: s.loading,
      wide: true,
      onSearch: (q) => runMovieSearch(q),
    });
    section.append(el("div", { class: "v6-discover-toolbar" }, search.form));

    if (s.error) {
      section.append(el("p", { class: "v6-panel__note", text: s.error }));
    }
    (s.warnings || []).slice(0, 3).forEach((warn) => {
      if (!warn) return;
      section.append(el("p", { class: "v6-panel__note", text: warn.message || String(warn) }));
    });
    if (s.loaded && !s.results.length && !s.error) {
      section.append(el("p", {
        class: "v6-panel__empty",
        text: s.message || "Tidak ada hasil dari TMDb maupun Rotten Tomatoes.",
      }));
    }
    if (s.results.length) {
      const failed = (s.providers || []).filter((row) => row && row.status && row.status !== "ok");
      if (failed.length) {
        section.append(el("p", {
          class: "v6-panel__note",
          text: `Sebagian mesin pencari tidak dapat dimuat: ${failed.map((row) => `${row.label || row.id} (${row.status})`).join(", ")}.`,
        }));
      }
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
      s.error = "Kata kunci pencarian minimal 2 karakter.";
      render();
      return;
    }
    s.q = q;
    s.loading = true;
    s.error = "";
    s.message = "";
    render();
    try {
      const data = await api(`/api/movies/search?q=${encodeURIComponent(q)}`);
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
      s.error = err.message || "Pencarian film gagal.";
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
    const title = item.title || "Tanpa judul";
    const isMovie = item.media_type === "movie";
    return videoCard(item, {
      title,
      fallbackText: title,
      initials,
      cover: coverAttrs(coverUrlFrom(item)),
      badges: discoveryCardBadges(item),
      badgesClass: "v6-card__badges v6-card__badges--adult",
      cardClass: "v6-card v6-card--adult v6-card--hover-cover",
      ariaLabel: `Cek sumber untuk ${title}`,
      titleAttr: `Cek sumber untuk ${title}`,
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
      description: isMovie
        ? `Film kurasi: ${item.title || ""}${item.year ? ` (${item.year})` : ""}`.trim()
        : `Discovery Feed: ${item.site_label || item.provider || "sumber publik"}`,
      poster: /^https:\/\//i.test(String(item.thumb || item.poster_url || ""))
        ? String(item.thumb || item.poster_url)
        : "",
      external_id: item.id || "",
    };
    if (isMovie && category === "general_movie") {
      // A curated movie stays in the general_movie category; sending the adult
      // selector here would mis-file it into English Adult.
      return { ...base, _metadataSource: "tmdb", category: "general_movie" };
    }
    return { ...base, _roxxySource: "english_adult", _metadataSource: "adult_feed", category: "english_adult" };
  }

  function openFeedItem(item) {
    const box = el("div", { class: "v6-detail" });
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
        el("span", { class: "v6-tag", text: item.site_label || item.provider || (isMovie ? "Film" : "Adult") }),
        isMovie && item.year ? el("span", { class: "v6-tag", text: String(item.year) }) : null,
        isMovie && Number(item.tomato_score) > 0 ? el("span", { class: "v6-tag", text: `Tomat ${Number(item.tomato_score)}%` }) : null,
        Number(item.rating) > 0 ? el("span", { class: "v6-tag", text: `Rating ${Number(item.rating).toFixed(1)}` }) : null,
        item.views ? el("span", { class: "v6-tag", text: `${numberLabel(item.views)} tayangan` }) : null,
        durationLabel(item.duration_sec) ? el("span", { class: "v6-tag", text: durationLabel(item.duration_sec) }) : null,
      ]),
      el("p", {
        class: "v6-panel__note",
        text: isMovie
          ? "Saat dibuka, TMH memeriksa Cached TorBox, torrent uncached, dan NZB; cover, sinopsis, serta trailer diambil dari TMDB."
          : "Saat dibuka, TMH memeriksa Cached TorBox, torrent uncached, NZB, serta sumber yt-dlp/aria2c dari halaman asli.",
      }),
      coverSearchFor(item, { adult: !isMovie }),
    ]);
    const sourceHost = el("div");
    sourceHost.append(el("p", { class: "v6-panel__note", text: "Menganalisis sumber... Hasil langsung muncul per bagian." }));
    box.append(detailHead(poster, info), sourceHost);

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
            ? await api(`/api/curated/feeds/${encodeURIComponent(item.feed)}/${encodeURIComponent(item.id)}/sources`)
            : await api(`/api/adult/feeds/${encodeURIComponent(item.feed || state.discover.feeds.feedId)}/${encodeURIComponent(item.id)}/sources`);
        if (!ctx.alive) return;
        paintFeedItem(box, sourceHost, data, meta, ctx, modal);
      } catch (err) {
        if (!ctx.alive) return;
        sourceHost.replaceChildren(el("p", {
          class: "v6-panel__note",
          text: `Pemeriksaan sumber gagal: ${err.message} Coba lagi beberapa saat.`,
        }));
      }
    })();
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

    const linkNodes = (Array.isArray(data.links) ? data.links : [])
      .filter((row) => row && /^https?:\/\//i.test(String(row.url || "")))
      .slice(0, 4)
      .map((row) => el("a", {
        class: "v6-btn v6-btn--sm",
        href: String(row.url),
        target: "_blank",
        rel: "noopener noreferrer",
        text: String(row.label || "Buka halaman"),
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
        text: "Buka halaman asli",
      }));
    }

    if (data.media_type === "movie") {
      const facts = [];
      if (data.year) facts.push(String(data.year));
      if (Number(data.tomato_score) > 0) facts.push(`Tomatometer ${Number(data.tomato_score)}%`);
      if (Number(data.rating) > 0) facts.push(`${data.rating_source || "TMDB"} ${Number(data.rating).toFixed(1)}`);
      if (data.director) facts.push(`Sutradara ${data.director}`);
      if (data.cast && data.cast.length) facts.push(`Pemain ${data.cast.slice(0, 4).join(", ")}`);
      if (facts.length) {
        sections.push(el("p", { class: "v6-panel__note", text: facts.join(" | ") }));
      }
      if (data.overview) {
        sections.push(el("p", { class: "v6-panel__note", text: data.overview }));
      }
      const metadataStatus = data.metadata_status || {};
      if (metadataStatus.tmdb && metadataStatus.tmdb !== "ok") {
        sections.push(el("p", {
          class: "v6-panel__note",
          text: metadataStatus.tmdb === "unconfigured"
            ? "TMDB API Key belum diatur; cover, sinopsis, dan trailer TMDB tidak tersedia."
            : "Metadata TMDB belum ditemukan untuk film ini; data Rotten Tomatoes tetap dipakai.",
        }));
      }
    }

    if (availability.ok) {
      const dsCount = Number(counts.drunkenslug || 0);
      const otherCount = counts.nzb_other != null ? Number(counts.nzb_other || 0) : Number(counts.nzb || 0);
      sections.push(el("p", {
        class: "v6-panel__note",
        text: `Torrent cached: ${numberLabel(counts.cached || 0)} | Uncached: ${numberLabel(counts.uncached || 0)}`
          + ` | NZB lain: ${numberLabel(otherCount)}`
          + (dsCount ? ` | DrunkenSlug: ${numberLabel(dsCount)}` : "")
          + ".",
      }));
    } else if (availability.error) {
      sections.push(el("p", {
        class: "v6-panel__note",
        text: `Ketersediaan TorBox/NZB belum dapat diperiksa: ${availability.error}`,
      }));
    }

    const cachedRows = (Array.isArray(torrents.cached) ? torrents.cached : []).slice(0, 6)
      .map((row) => ({ ...row, _source_kind: "torrent-cached" }));
    const uncachedRows = (Array.isArray(torrents.uncached) ? torrents.uncached : []).slice(0, 6)
      .map((row) => ({ ...row, _source_kind: "torrent-uncached" }));
    const unknownRows = (Array.isArray(torrents.unknown) ? torrents.unknown : []).slice(0, 4)
      .map((row) => ({ ...row, _source_kind: "torrent-uncached" }));
    const nzbRows = (Array.isArray(availability.nzb) ? availability.nzb : []).slice(0, 6)
      .map((row) => ({ ...row, _source_kind: "nzb" }));
    const streams = (Array.isArray(data.streams) ? data.streams : []).slice(0, 8)
      .map((stream) => ({
        ...stream,
        _source_kind: /yt[_-]?dl|aria/i.test(String(stream.route_hint || "")) ? "local" : "direct",
      }));
    const sourceRows = [...streams, ...cachedRows, ...uncachedRows, ...unknownRows, ...nzbRows];
    sections.push(...groupedSourceNodes(sourceRows, (source) => {
      if (source._source_kind === "direct" || source._source_kind === "local") return feedStreamNode(source, meta);
      const kind = source._source_kind === "nzb" ? "usenet"
        : source._source_kind === "torrent-cached" ? "cached" : "uncached";
      return feedSourceRow(source, kind, meta, modal);
    }));
    (data.stream_warnings || []).slice(0, 3).forEach((warn) => {
      if (!warn) return;
      sections.push(el("p", { class: "v6-panel__note", text: warn.message || String(warn) }));
    });

    const canWebdl = canSendWebdl(data);
    const webdlButton = canWebdl ? el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Simpan ke TorBox Cloud (WebDL)",
    }) : null;
    if (webdlButton) {
      webdlButton.addEventListener("click", () => {
        runAsyncAction(webdlButton, async () => {
          const feedId = encodeURIComponent(data.feed || state.discover.feeds.feedId);
          const result = await api(
            `/api/adult/feeds/${feedId}/${encodeURIComponent(data.id)}/webdl`,
            jsonBody({})
          );
          toast(result.message || "Link dikirim ke TorBox WebDL.");
          modal.close();
        }, { busyText: "Mengirim..." }).catch((err) => toast(`Gagal mengirim WebDL: ${err.message}`));
      });
    }

    sections.push(el("div", { class: "v6-inline" }, ...linkNodes, webdlButton));
    sections.push(el("p", { class: "v6-panel__note", text: (data.auto_add && data.auto_add.note) || "Auto-add ke Library aktif setelah unduhan selesai." }));

    host.replaceChildren(
      el("section", { class: "v6-tool" },
        el("h3", { class: "v6-tool__title", text: "Ketersediaan sumber" }),
        ...sections
      )
    );
    sourceHost.replaceChildren();
  }

  function feedSourceRow(row, kind, meta, modal) {
    const label = kind === "usenet"
      ? (row.indexer_label || row.indexer || "NZB")
      : kind === "cached"
        ? "Torrent cached"
        : kind === "unknown"
          ? "Torrent (cache tidak pasti)"
          : "Torrent uncached";
    const details = [];
    if (kind === "usenet") {
      if (row.published) details.push(String(row.published));
      if (row.size_bytes) details.push(formatBytes(row.size_bytes));
    } else {
      if (row.seeders != null) details.push(`Seeds ${numberLabel(row.seeders)}`);
      if (row.leechers != null) details.push(`Leech ${numberLabel(row.leechers)}`);
      if (row.size_bytes) details.push(formatBytes(row.size_bytes));
      if (row.sources && row.sources.length) details.push(row.sources.join(" + "));
    }
    const status = el("p", { class: "v6-panel__note" });
    const button = el("button", {
      class: "v6-btn v6-btn--sm v6-btn--primary", type: "button",
      text: kind === "usenet" ? "Kirim NZB" : (kind === "cached" ? "Kirim cached" : "Kirim uncached"),
    });
      button.addEventListener("click", async (event) => {
        const action = kind === "usenet"
        ? "mengirim NZB ke TorBox Usenet"
        : (kind === "cached" ? "mengirim torrent cached ke TorBox" : "mengirim torrent uncached ke TorBox");
      if (!await confirmDialog({
        title: "Konfirmasi kirim",
        message: `Lanjut ${action} untuk "${row.title || meta.name || "video ini"}"?`,
        confirmLabel: "Lanjutkan",
        danger: false,
      })) return;
      const metadata = {
        ...meta,
        name: row.title || meta.name,
        description: row.title ? `Discovery Feed: ${row.title}` : meta.description,
      };
      try {
        await runAsyncAction(event.currentTarget, async () => {
          const request = downloadRequest(kind === "usenet" ? "usenet" : "torrent", {
            magnet: row.magnet,
            nzbIndexer: row.indexer,
            nzbItemId: row.nzb_item_id,
            cacheMode: kind === "cached" ? "cached" : "uncached",
            title: row.title || meta.name,
            category: meta.category || "english_adult",
            sourceKey: "adult_feed",
            metadata,
            posterUrl: kind === "usenet" ? "" : meta.poster,
          });
          const result = await api(request.endpoint, jsonBody(request.body));
          status.textContent = `${result.message || "Dikirim ke TorBox."} Auto-add ke Library berjalan setelah unduhan selesai.`;
          toast(result.message || "Dikirim ke TorBox.");
        }, { busyText: "Mengirim..." });
      } catch (err) {
        const extra = err.data || {};
        const hint = extra.premium
          ? " API key NZBFinder hanya berfungsi pada akun premium."
          : (extra.hint ? ` ${extra.hint}` : "");
        status.textContent = `Gagal: ${err.message}${hint}`;
        toast(`Gagal mengirim: ${err.message}`);
      }
    });
    return el("div", { class: "v6-stream" },
      el("div", { class: "v6-stream__head" },
        el("p", { class: "v6-stream__name", text: row.title || label }),
        el("div", { class: "v6-tagrow" }, el("span", { class: "v6-tag", text: label }))
      ),
      details.length ? el("p", { class: "v6-stream__file", text: details.join(" | ") }) : null,
      sourceFactsNode(row, { bytesLabel: formatBytes, numberLabel }),
      sourceLinkNode(row),
      el("div", { class: "v6-inline" }, button),
      status
    );
  }

  function feedStreamNode(stream, meta) {
    const tag = stream.route_hint === "yt_dlp_candidate" ? "yt-dlp" : "aria2c";
    const file = (stream.behaviorHints && stream.behaviorHints.filename) || stream.filename || "";
    const card = stream.source_card || stream;
    const sendStatus = el("p", { class: "v6-panel__note" });
    const sendButton = card.webdl_supported
      ? el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Kirim ke TorBox" })
      : null;
    if (sendButton) {
      sendButton.addEventListener("click", async (event) => {
        try {
          await runAsyncAction(event.currentTarget, async () => {
            const request = downloadRequest("webdl_hoster", {
              url: card.original_url || stream.url,
              title: stream.name || meta.name || "Direct Link",
              sourceKey: "adult_feed",
            });
            const result = await api(request.endpoint, jsonBody(request.body));
            sendStatus.textContent = result.message || "Direct Link dikirim ke TorBox. Progress dipantau di status unduhan.";
            sendButton.disabled = true;
            sendButton.textContent = "Terkirim";
          }, { busyText: "Mengirim..." });
        } catch (err) {
          sendStatus.textContent = `Gagal mengirim ke TorBox: ${err.message}`;
        }
      });
    }
    return el("div", { class: "v6-stream" },
      el("div", { class: "v6-stream__head" },
        el("p", { class: "v6-stream__name", text: stream.name || "Sumber langsung" }),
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

  async function loadDownloads() {
    return loadDownloadsView({
      state, api, syncTaskChip, startTaskWatch, render,
      startDownloadsPoll, stopDownloadsPoll,
    });
  }

  function startDownloadsPoll() {
    if (state.downloads.timer) return;
    state.downloads.timer = setInterval(() => {
      if (state.view !== "downloads" || !hasActiveDownloadsWork(state.downloads, state.task)) {
        stopDownloadsPoll();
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
      toast("Folder sudah ada di daftar.");
      return;
    }
    lines.push(path);
    s.localPaths = lines.join("\n");
    render();
    toast(`Folder ditambahkan: ${path}`);
  }

  function openFsBrowser(mode, onPick) {
    const box = el("div");
    const pathLabel = el("p", { class: "v6-panel__note", text: "Memuat..." });
    const listHost = el("div", { class: "v6-rowlist" });
    let currentPath = "";
    let selectButton = null;

    const pick = (path) => {
      if (!path) return;
      onPick(path);
      modal.close();
    };

    const load = async (path) => {
      listHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Memuat..." }));
      try {
        const params = new URLSearchParams({
          mode: mode === "dir" ? "dir" : "file",
          path: path || "",
        });
        const data = await api(`/api/system/list-fs?${params.toString()}`);
        currentPath = data.current_path || "";
        pathLabel.textContent = currentPath || "Pilih drive atau folder.";
        const rows = [];
        if (data.parent_path) {
          rows.push(row("..", data.parent_path, el("button", {
            class: "v6-btn v6-btn--sm", type: "button", text: "Naik",
            onclick: () => load(data.parent_path),
          })));
        }
        (Array.isArray(data.entries) ? data.entries : []).forEach((entry) => {
          rows.push(row(
            entry.name,
            entry.is_dir ? "Folder" : "File",
            entry.is_dir
              ? el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Buka", onclick: () => load(entry.path) })
              : el("button", { class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Pilih", onclick: () => pick(entry.path) })
          ));
        });
        listHost.replaceChildren(...(rows.length
          ? rows
          : [el("p", { class: "v6-panel__empty", text: "Tidak ada entri yang dapat dipilih di folder ini." })]));
        if (selectButton) selectButton.disabled = !currentPath;
      } catch (err) {
        listHost.replaceChildren(el("p", { class: "v6-panel__empty", text: err.message }));
      }
    };

    selectButton = mode === "dir"
      ? el("button", { class: "v6-btn v6-btn--primary", type: "button", text: "Pilih folder ini", onclick: () => pick(currentPath) })
      : null;
    const modal = openModal(
      mode === "dir" ? "Pilih folder media" : "Pilih executable player",
      el("div", null, pathLabel, selectButton ? el("div", { class: "v6-inline" }, selectButton) : null, listHost)
    );
    load("");
  }

  async function browsePlayerPath() {
    const s = state.settings;
    try {
      const data = await api("/api/system/browse-file", jsonBody({ title: `Pilih executable ${PLAYER_LABELS[s.player]}` }));
      if (data.path) {
        s.playerPaths[s.player] = data.path;
        render();
        toast("Path player dipilih");
      }
    } catch (err) {
      toast("Dialog sistem tidak tersedia; membuka browser server.");
      openFsBrowser("file", (path) => {
        s.playerPaths[s.player] = path;
        render();
        toast(`Path player dipilih: ${path}`);
      });
    }
  }

  async function browseLocalFolder() {
    try {
      const data = await api("/api/system/browse-folder", jsonBody({}));
      if (data.path) addLocalScanPath(data.path);
    } catch (err) {
      toast("Dialog sistem tidak tersedia; membuka browser server.");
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

  // Satu kunci API: label, status tersimpan, input, uji, dan tautan resmi
  // tempat key dibuat. Tautan selalu tab baru dengan rel aman.
  function keyFieldNode(opts) {
    const { label, input, config, hint, testButton, docsUrl, docsLabel } = opts;
    const saved = config && config.flag ? Boolean(config.cfg[config.flag]) : false;
    const stateText = config && config.cfg
      ? secretStatusText(config.cfg, config.setting, config.flag)
      : "";
    return el("div", { class: "v6-key-field" },
      el("div", { class: "v6-key-field__top" },
        el("span", { class: "v6-key-field__label", text: label }),
        el("span", { class: "v6-key-state" + (saved ? " v6-key-state--ok" : ""), text: stateText || "Belum tersimpan" }),
        el("span", { style: "flex:1 1 auto" }),
        docsUrl
          ? el("a", {
            class: "v6-key-link", href: docsUrl, target: "_blank",
            rel: "noopener noreferrer", title: `Buka halaman ${docsLabel || "dokumentasi"} di tab baru`,
            text: `${docsLabel || "Dapatkan key"} \u2197`,
          })
          : null
      ),
      el("div", { class: "v6-inline" }, input, testButton),
      hint ? el("span", { class: "v6-field__hint", text: hint }) : null
    );
  }

  function settingsPanel(title, note, children, actions) {
    return panel(title, actions, el("div", { class: "v6-settings" },
      note ? el("p", { class: "v6-panel__note", text: note }) : null,
      ...children.filter(Boolean)
    ));
  }

  function keyTestButton(setting, valueOf, hasSaved, urlOf) {
    return el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Uji",
      title: "Validasi key ini ke provider",
      onclick: async (e) => {
        const value = String(valueOf() || "").trim();
        if (!value && !hasSaved) {
          toast("Isi key baru dulu untuk diuji.");
          return;
        }
        runAsyncAction(e.currentTarget, async () => {
          const probePayload = { setting, value };
          if (urlOf) probePayload.url = String(urlOf() || "").trim();
          const data = await api("/api/settings/test-key", jsonBody(probePayload));
          const shapeNote = data.key_shape
            ? ` Bentuk: ${data.key_shape}, ${data.key_length} karakter${data.cleaned ? " (input dibersihkan dulu)" : ""}.`
            : "";
          if (data.valid === true) toast((data.message || "Key valid.") + shapeNote);
          else if (data.valid === false) toast((data.message || "Key ditolak.") + shapeNote);
          else toast((data.message || "Key belum dapat dipastikan.") + shapeNote);
        }, { busyText: "Menguji..." }).catch((err) => toast(err.message));
      },
    });
  }

  function secretStatusText(cfg, setting, flag) {
    if (!cfg[flag]) return "Belum tersimpan";
    const len = Number(cfg[`${setting}_length`] || 0);
    return len > 0 ? `Tersimpan · ${numberLabel(len)} karakter` : "Tersimpan";
  }

  const INDEXER_STATUS_LABELS = {
    ok: "Sehat",
    idle: "Belum diuji",
    cooldown: "Jeda",
    rate_limited: "Limit tercapai",
    blocked: "Akses diblokir",
    auth_error: "Key ditolak",
    degraded: "Sebagian gagal",
    error: "Bermasalah",
    unconfigured: "Belum diatur",
  };

  function indexerHealthDot(status) {
    if (status === "ok") return "v6-healthrow__dot--ok";
    if (status === "unconfigured") return "v6-healthrow__dot--off";
    if (status === "auth_error" || status === "error") return "v6-healthrow__dot--off";
    return "v6-healthrow__dot--warn";
  }

  function indexerHealthText(row) {
    const parts = [row.kind === "nzb" ? "NZB" : "Torrent"];
    if (row.premium) parts.push("premium");
    if (row.configured) {
      if (row.success_rate != null && row.samples) parts.push(`sukses ${numberLabel(row.success_rate)}%`);
      if (row.last_latency_ms) parts.push(`${numberLabel(row.last_latency_ms)} ms`);
      if (row.limit_note) parts.push(`kuota ${row.limit_note}`);
      if (row.cooldown_seconds) parts.push(`jeda ${numberLabel(row.cooldown_seconds)} dtk`);
      if (row.cooldown_seconds && row.paused_until) {
        const until = new Date(row.paused_until);
        if (!Number.isNaN(until.getTime())) {
          parts.push(`sampai ${until.toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit" })}`);
        }
      }
    } else {
      const missing = Array.isArray(row.missing_labels)
        ? row.missing_labels
        : (Array.isArray(row.missing) ? row.missing : []);
      if (missing.length) parts.push(`butuh ${missing.join(", ")}`);
    }
    return parts.join(" · ");
  }

  function indexerHealthRowNode(row) {
    const status = String(row.status || "");
    return el("div", { class: "v6-healthrow" },
      el("div", { class: "v6-healthrow__head" },
        el("span", { class: "v6-healthrow__dot " + indexerHealthDot(status) }),
        el("span", { class: "v6-healthrow__label", text: row.label || row.id || "indexer" }),
        el("span", { class: "v6-healthrow__meta", text: INDEXER_STATUS_LABELS[status] || status })
      ),
      el("span", { class: "v6-healthrow__meta", text: indexerHealthText(row) }),
      row.last_error
        ? el("span", { class: "v6-healthrow__meta", text: `Terakhir: ${row.last_error}` })
        : null
    );
  }

  async function refreshIndexerHealth() {
    const h = state.settings.indexerHealth;
    if (h.busy) return;
    h.busy = true;
    h.error = "";
    render();
    try {
      const data = await api("/api/discover/providers");
      h.rows = Array.isArray(data.providers) ? data.providers : [];
      h.checkedAt = Date.now();
    } catch (err) {
      h.error = err.message;
    } finally {
      h.busy = false;
      if (state.view === "settings") render();
    }
  }

  function indexerHealthPanel() {
    const h = state.settings.indexerHealth;
    const rows = Array.isArray(h.rows) ? h.rows : [];
    const issues = rows.filter((r) => ["auth_error", "blocked", "rate_limited", "error", "degraded", "cooldown"].includes(r.status)).length;
    const note = h.error
      ? h.error
      : rows.length
        ? `${numberLabel(rows.length)} indexer diperiksa · ${numberLabel(issues)} perlu perhatian.`
        : "Status belum dimuat.";
    const body = rows.length
      ? el("div", { class: "v6-rowlist" }, ...rows.map(indexerHealthRowNode))
      : el("p", { class: "v6-panel__note", text: h.busy ? "Memeriksa indexer..." : "Klik Periksa untuk membaca kesehatan indexer." });
    return settingsPanel(
      "Kesehatan indexer",
      `${note} Status dihitung dari pencarian nyata; indexer yang belum pernah dipakai tampil \"Belum diuji\".`,
      [body],
      [el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: h.busy ? "Memeriksa..." : "Periksa",
        disabled: h.busy, onclick: () => refreshIndexerHealth(),
      })]
    );
  }

  async function runDbAction(path, label, confirmText, payload) {
    const s = state.settings;
    if (s.busy || s.saving || !s.data) return;
    if (confirmText && !await confirmDialog({
      title: label || "Konfirmasi",
      message: confirmText,
      confirmLabel: "Lanjutkan",
    })) return;
    s.busy = label;
    render();
    try {
      const data = await api(path, jsonBody(payload || {}));
      if (Array.isArray(data.backups)) s.data.backups = data.backups;
      if (path === "/api/db/erase-all") {
        state.q = "";
        const input = document.getElementById("v6-search-input");
        if (input) input.value = "";
      }
      if (path !== "/api/db/backup") await refreshBootstrap(false);
      toast(`${label} selesai`);
    } catch (err) {
      toast(err.message);
    } finally {
      s.busy = "";
      if (state.view === "settings") render();
    }
  }

  function settingsDbPanel() {
    const s = state.settings;
    const backups = Array.isArray((s.data || {}).backups) ? s.data.backups : [];
    const busy = Boolean(s.busy);
    const backupRows = backups.slice(0, 12).map((backup) => row(
      backup.file_name || "-",
      `${backup.created_at || "-"} · ${numberLabel(Math.round(Number(backup.size_kb) || 0))} KB`,
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Restore",
        disabled: busy,
        onclick: () => runDbAction(
          "/api/db/restore", "Restore database",
          `Database aktif akan diganti dengan ${backup.file_name}. Backup otomatis dibuat lebih dulu.`,
          { file_name: backup.file_name }
        ),
      })
    ));
    return settingsPanel(
      "Database & cache",
      busy ? `Operasi berjalan: ${busy}` : "Backup membuat salinan aman; restore mengganti database aktif setelah membuat backup otomatis.",
      [
        el("div", { class: "v6-chips" },
          el("button", {
            class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Backup database",
            disabled: busy, onclick: () => runDbAction("/api/db/backup", "Backup database"),
          }),
          el("button", {
            class: "v6-btn v6-btn--sm", type: "button", text: "Maintenance & cleanup",
            disabled: busy, onclick: () => runDbAction("/api/db/maintenance", "Maintenance"),
          }),
          el("button", {
            class: "v6-btn v6-btn--sm", type: "button", text: "Reset metadata & poster",
            disabled: busy,
            onclick: () => runDbAction("/api/db/reset-metadata", "Reset metadata",
              "Metadata hasil enrich dan cache poster akan dihapus. File media dan playlist tetap aman."),
          }),
          el("button", {
            class: "v6-btn v6-btn--sm v6-btn--danger", type: "button", text: "Hapus semua data media",
            disabled: busy,
            onclick: () => runDbAction("/api/db/erase-all", "Hapus data media",
              "Semua item, playlist, dan cache di database ini dihapus. API key tetap disimpan. Tindakan ini tidak bisa dibatalkan."),
          })
        ),
        backupRows.length
          ? el("div", { class: "v6-rowlist" }, ...backupRows)
          : el("p", { class: "v6-panel__empty", text: "Belum ada backup database." }),
        el("p", { class: "v6-panel__note", text: `Tersimpan: ${numberLabel(backups.length)} backup.` }),
      ]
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
      : date.toLocaleString("id-ID", { dateStyle: "medium", timeStyle: "short" });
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
          r.error = "Addon ini belum memiliki katalog dengan dukungan pencarian.";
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
              status.error = err.message || "tidak merespons";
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
          r.error = `${failures} katalog gagal dimuat; hasil katalog lain tetap ditampilkan.`;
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
    const title = item.name || "Tanpa judul";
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
      el("span", { class: "v6-poster-card__synopsis", text: synopsis || "Klik untuk melihat metadata dan sumber video." })
    );

    const revealCover = HOVER_REVEAL_ROXXY_SOURCES.has(sourceKey);
    return el("button", {
      class: "v6-poster-card" + (revealCover ? "" : " v6-poster-card--cover-static"),
      type: "button",
      "aria-label": `Buka detail ${title}`,
      title: `Buka ${title}`,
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
          else reject(new Error("Aset hls.js tidak memuat pustaka."));
        };
        script.onerror = () => {
          hlsScriptPromise = null;
          reject(new Error("Aset hls.js gagal dimuat."));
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
      "aria-label": `Pemutar web ${title}`,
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
        "aria-label": "Pilih subtitle pemutar web",
      },
      el("option", { value: "", text: "Tanpa subtitle" }),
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
          ? "Stream HLS terdeteksi; menyiapkan hls.js untuk browser."
          : "Jenis stream belum pasti; mencoba hls.js lebih dahulu.")
        : "",
    });
    const note = el("p", {
      class: "v6-panel__note",
      text: "Subtitle diproksi dan dikonversi ke WebVTT oleh server. Jika codec MKV/HEVC atau HLS tidak didukung browser, gunakan tombol VLC/MPV di kartu sumber.",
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
              playNative("hls.js tidak didukung browser; mencoba pemutar asli.");
              return;
            }
            throw new Error("browser ini tidak mendukung Media Source Extensions.");
          }
          let manifestParsed = false;
          let fellBack = false;
          hls = new Hls({ enableWorker: true });
          hls.on(Hls.Events.ERROR, (_event, data) => {
            if (!data || !data.fatal) return;
            if (kind === "unknown" && !manifestParsed && !fellBack) {
              fellBack = true;
              playNative("Sumber ini bukan manifest HLS; dialihkan ke pemutar video asli.");
              return;
            }
            playNote.textContent = "HLS gagal diputar di Web. Gunakan VLC/MPV atau unduh lewat kartu sumber.";
            toast("HLS gagal diputar di Web. Coba VLC/MPV.");
          });
          hls.on(Hls.Events.MANIFEST_PARSED, () => {
            manifestParsed = true;
            const playing = video.play();
            if (playing && typeof playing.catch === "function") playing.catch(() => {});
          });
          hls.loadSource(result.url);
          hls.attachMedia(video);
          playNote.textContent = "Stream HLS diputar lewat hls.js.";
        })
        .catch((err) => {
          if (kind === "unknown") {
            playNative(`HLS tidak tersedia (${err.message}); dialihkan ke pemutar asli.`);
            return;
          }
          playNote.textContent = `HLS tidak dapat diputar di Web: ${err.message} Gunakan VLC/MPV atau unduh lokal.`;
        });
    } else if (result.url) {
      playNative("");
    }
    return modal;
  }

  async function launchRoxxyPlayer(stream, mode, downloadMeta, subtitles, subtitleLang, status, allowFallback) {
    const url = String((stream && stream.url) || "").trim();
    if (!/^https?:\/\//i.test(url)) {
      if (status) status.textContent = "Sumber ini bukan URL pemutar langsung.";
      return;
    }
    const title = (downloadMeta && downloadMeta.name) || (stream && stream.name) || "Feed Video";
    if (status) status.textContent = `Menyiapkan pemutar ${String(mode).toUpperCase()}...`;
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
        status.textContent = result.message || "Pemutar dibuka.";
      }
    } catch (err) {
      // VLC/MPV may be missing or blocked while the browser player still
      // works, so fall back once instead of stopping at an error message.
      if (mode !== "web" && allowFallback !== false) {
        if (status) status.textContent = `Pemutar ${String(mode).toUpperCase()} gagal (${err.message}). Beralih ke pemutar Web...`;
        toast(`Pemutar ${String(mode).toUpperCase()} gagal; mencoba pemutar Web.`);
        return launchRoxxyPlayer(stream, "web", downloadMeta, subtitles, subtitleLang, status, false);
      }
      if (status) status.textContent = `Pemutar gagal: ${err.message} Gunakan unduhan lokal atau coba sumber lain.`;
      toast(`Pemutar gagal: ${err.message}`);
    }
  }

  function roxxyPlayerBar(stream, downloadMeta, subtitles) {
    const wrapper = el("div", { class: "v6-roxxy-player-wrap" });
    const url = String((stream && stream.url) || "").trim();
    if (!/^https?:\/\//i.test(url)) {
      wrapper.append(el("span", {
        class: "v6-panel__note",
        text: "Pemutar langsung tidak tersedia untuk sumber ini; gunakan rute unduhan.",
      }));
      return wrapper;
    }
    const tracks = roxxyPlayableSubtitles(subtitles);
    const subtitleSelect = tracks.length
      ? el("select", {
        class: "v6-input v6-roxxy-player__select",
        "aria-label": "Subtitle untuk pemutar",
      },
      el("option", { value: "", text: "Subtitle otomatis" }),
      ...tracks.map((track) => el("option", {
        value: track.lang,
        text: track.label || track.lang,
      })))
      : null;
    const status = el("p", { class: "v6-roxxy-player__status" });
    const buttons = [
      el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "▶ Web", title: "Putar di pemutar web dengan subtitle" }),
      el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "VLC", title: "Buka di VLC" }),
      el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "MPV", title: "Buka di MPV" }),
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
        ), { busyText: mode === "web" ? "Membuka..." : `Menjalankan ${mode.toUpperCase()}...` });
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
      el("h3", { class: "v6-tool__title", text: `Episode (${numberLabel(series.episode_count || 0)})` }),
      Number(series.library_count || 0) > 0
        ? el("span", { class: "v6-panel__note", text: `${numberLabel(series.library_count)} sudah ada di Library` })
        : null
    );
    let activeEpisode = null;
    let activeSeason = null;
    const episodeList = el("div", { class: "v6-episode-list" });
    const seasonPicker = el("label", { class: "v6-filter" },
      el("span", { class: "v6-filter__label", text: "Season" }),
      el("select", { class: "v6-input", "aria-label": "Musim episode" })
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
          el("span", { class: "v6-episode__title", text: episode.display_title || episode.title || "Tanpa judul episode" }),
          episode.in_library
            ? el("span", { class: "v6-episode__flag is-ok", text: "✓", title: "Episode sudah ada di Library" })
            : episode.was_in_library
              ? el("span", { class: "v6-episode__flag is-warn", text: "↺", title: "Episode pernah ada di Library" })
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
      current.textContent = `Dipilih: ${episode.label || "episode"} · ${episode.in_library ? "sudah ada di Library" : "belum ada di Library"}`;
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
    box.append(el("p", { class: "v6-panel__note", text: "Memuat metadata dan sumber video..." }));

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
          el("p", { class: "v6-panel__note", text: `Metadata gagal dimuat: ${err.message}` }),
          el("button", {
            class: "v6-btn v6-btn--sm", type: "button", text: "Tutup",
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
      el("h2", { class: "v6-detail__title", text: meta.name || "Tanpa judul" }),
      description
        ? el("p", { class: "v6-hero__plot", text: description })
        : el("p", { class: "v6-panel__note", text: "Sinopsis belum tersedia." }),
      Array.isArray(meta.genres) && meta.genres.length
        ? detailTagRow(meta.genres.filter(Boolean).slice(0, 8))
        : null,
      coverSearchFor(meta, { adult: true }),
    ]);

    const webdlHost = el("div");
    const streamHost = el("div", { class: "v6-roxxy-stream" });
    const streamState = { subtitles: [] };

    const torboxLine = el("p", { class: "v6-panel__note", text: "Memeriksa status TorBox..." });
    const torboxPanel = el("section", { class: "v6-tool" },
      el("div", { class: "v6-section-head" },
        el("h3", { class: "v6-tool__title", text: "Status TorBox" }),
        el("span", { style: "flex:1 1 auto" }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Buka Unduhan",
          onclick: () => { modal.close(); showView("downloads"); },
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Muat ulang detail",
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
          torboxLine.textContent = "Tidak ada unduhan TorBox aktif. Item yang baru dikirim akan muncul di sini otomatis.";
          return;
        }
        const latest = pending[0];
        const progress = latest.progress != null ? ` · ${Math.round(normalizeProgress(latest.progress))}%` : "";
        const stage = latest.library_message || latest.library_stage || latest.download_state || "aktif";
        torboxLine.textContent = `${numberLabel(pending.length)} tugas aktif · ${latest.title || "TorBox item"} · ${stage}${progress}`;
      } catch (err) {
        if (!ctx.alive) return;
        torboxLine.textContent = `Status TorBox tidak dapat dibaca: ${err.message}`;
      }
    };
    refreshTorboxStatus();
    ctx.timer = setInterval(refreshTorboxStatus, 5000);

    const loadStreams = async (target, downloadMeta, sectionLabel) => {
      streamState.currentDownloadMeta = downloadMeta;
      streamHost.replaceChildren(el("p", { class: "v6-panel__note", text: `Memuat sumber ${sectionLabel || ""}...` }));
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
          el("p", { class: "v6-panel__note", text: `Sumber stream gagal dimuat: ${err.message}` }),
          el("button", {
            class: "v6-btn v6-btn--sm", type: "button", text: "Coba lagi",
            onclick: (event) => runAsyncAction(
              event.currentTarget,
              () => loadStreams(target, downloadMeta, sectionLabel),
              { busyText: "Memuat..." },
            ),
          })
        );
      }
    };

    const seriesPanel = meta.series && Array.isArray(meta.series.seasons) && meta.series.seasons.length
      ? roxxySeriesPanel(meta, ctx, loadStreams)
      : null;

    if (!seriesPanel) {
      loadStreams(meta, roxxyDownloadMeta(meta, null), "judul");
    }

    mountAll(host,
      detailHead(poster, info),
      torboxPanel,
      seriesPanel,
      webdlHost,
      streamHost
    );

    ensureRoxxyProviderTypes().then((providers) => {
      if (!ctx.alive) return;
      const provider = String(meta._roxxyType || "").toLowerCase();
      if (!providers.includes(provider)) return;
      const submit = el("button", {
        class: "v6-btn v6-btn--primary", type: "button",
        text: "Simpan ke TorBox Cloud (WebDL)",
      });
      const note = el("p", {
        class: "v6-panel__note",
        text: "TorBox mengunduh halaman provider dengan kualitas terbaik, tanpa file lokal. Batas WebDL: 100 GB per tautan.",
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
            note.textContent = data.message || "Halaman dikirim ke TorBox WebDL.";
            toast(data.message || "Halaman dikirim ke TorBox WebDL.");
            modal.close();
          }, { busyText: "Mengirim..." });
        } catch (err) {
          note.textContent = `Gagal mengirim: ${err.message}`;
          toast(`Gagal mengirim: ${err.message}`);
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
      class: "v6-input", type: "url", placeholder: "https://hoster atau halaman provider...",
      "aria-label": "Tautan WebDL",
    });
    const titleInput = el("input", {
      class: "v6-input", type: "text", placeholder: "Judul (opsional)",
      "aria-label": "Judul WebDL",
    });
    const coverage = el("p", { class: "v6-panel__note", text: "Memuat daftar hoster TorBox..." });
    const result = el("p", { class: "v6-panel__note" });
    const submit = el("button", {
      class: "v6-btn v6-btn--primary", type: "button", text: "Kirim ke TorBox WebDL",
    });

    const modal = openModal("WebDL dari tautan", el("div", { class: "v6-settings" },
      el("p", {
        class: "v6-panel__note",
        text: "Tempel tautan halaman atau hoster yang didukung TorBox. TorBox mengunduh file terbaik dari halaman itu; batas 100 GB per tautan.",
      }),
      settingsField("Tautan", urlInput),
      settingsField("Judul", titleInput),
      coverage,
      el("div", { class: "v6-inline" }, submit),
      result
    ));

    api("/api/torbox/webdl/info").then((info) => {
      const count = Number(info.hoster_count || 0);
      const names = (Array.isArray(info.hosters) ? info.hosters : []).slice(0, 12);
      const limits = info.limits || {};
      coverage.textContent = [
        count ? `${numberLabel(count)} hoster didukung${names.length ? `: ${names.join(", ")}${count > names.length ? ", ..." : ""}` : ""}` : "Daftar hoster belum tersedia.",
        limits.submit_per_hour ? `Batas ${numberLabel(limits.submit_per_hour)} kiriman/jam` : "",
        limits.max_download_gb ? `maks ${numberLabel(limits.max_download_gb)} GB` : "",
        info.warning || "",
      ].filter(Boolean).join(" · ");
    }).catch((err) => {
      coverage.textContent = `Info hoster gagal dimuat: ${err.message}. Kiriman tetap dapat dicoba.`;
    });

    submit.addEventListener("click", async (event) => {
      const url = urlInput.value.trim();
      if (!url) {
        result.textContent = "Tautan wajib diisi.";
        urlInput.focus();
        return;
      }
      result.textContent = "Mengirim tautan ke TorBox...";
      try {
        await runAsyncAction(event.currentTarget, async () => {
          const request = downloadRequest("webdl_hoster", {
            url,
            title: titleInput.value.trim(),
          });
          const data = await api(request.endpoint, jsonBody(request.body));
          result.textContent = data.message || "Tautan dikirim ke TorBox WebDL. Unduhan dipantau otomatis.";
          toast(data.message || "Tautan dikirim ke TorBox WebDL.");
          setTimeout(() => modal.close(), 900);
        }, { busyText: "Mengirim..." });
      } catch (err) {
        result.textContent = `Gagal mengirim: ${err.message}`;
        toast(`WebDL gagal: ${err.message}`);
      }
    });
  }

  function openRoxxySettings() {
    const box = el("div", { class: "v6-settings" });
    const modal = openModal("Pengaturan Roxxy", box);
    box.append(el("p", { class: "v6-panel__note", text: "Memuat konfigurasi Feed Video..." }));

    const renderForm = (data) => {
      const inputs = {};
      const fieldset = el("section", { class: "v6-tool" },
        el("h3", { class: "v6-tool__title", text: "Manifest per addon" }),
        el("p", { class: "v6-panel__note", text: "Token disimpan di server dan tidak ditampilkan kembali. Isi hanya addon yang ingin diubah." })
      );
      ROXXY_SOURCES.forEach((source) => {
        const info = (data.manifests || {})[source.key] || {};
        const input = el("input", {
          class: "v6-input", type: "password", autocomplete: "off",
          placeholder: info.configured ? info.display || "Tersambung" : "https://hub.roxxy-tech.com/.../manifest.json",
          "aria-label": `Manifest ${source.label}`,
        });
        inputs[source.key] = input;
        fieldset.append(el("label", { class: "v6-field" },
          el("span", { class: "v6-field__label", text: source.label }),
          input,
          el("span", { class: "v6-panel__note", text: info.configured ? `Tersambung: ${info.display || "manifest"}` : "Belum diatur." })
        ));
      });

      const folderNote = el("p", {
        class: "v6-panel__note",
        text: `Folder unduhan lokal (yt-dlp/aria2c): ${data.download_path || "-"}. Atur di halaman Pengaturan.`,
      });
      const openFolderSettings = el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Buka Pengaturan",
        onclick: () => {
          modal.close();
          showView("settings");
        },
      });
      const note = el("p", { class: "v6-panel__note", text: "Perubahan berlaku setelah Simpan ditekan." });
      const save = el("button", { class: "v6-btn v6-btn--primary", type: "button", text: "Simpan konfigurasi" });
      save.addEventListener("click", async (event) => {
        const manifests = {};
        ROXXY_SOURCES.forEach((source) => {
          const value = (inputs[source.key].value || "").trim();
          if (value) manifests[source.key] = value;
        });
        try {
          await runAsyncAction(event.currentTarget, async () => {
            const result = await api("/api/roxxy/config", jsonBody({ manifests }));
            note.textContent = result.message || "Konfigurasi Roxxy disimpan.";
            toast(result.message || "Konfigurasi Roxxy disimpan.");
            modal.close();
            state.roxxy.loaded = false;
            state.roxxy.items = [];
            state.roxxy.catalogs = [];
            state.roxxy.sources = [];
            loadRoxxyManifest(true);
          }, { busyText: "Menyimpan..." });
        } catch (err) {
          note.textContent = `Gagal menyimpan: ${err.message}`;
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
        box.replaceChildren(el("p", { class: "v6-panel__note", text: `Konfigurasi gagal dimuat: ${err.message}` }));
      });
  }

  function renderRoxxy(host) {
    const r = state.roxxy;
    if (!r.loaded && !r.loading) loadRoxxyManifest();
    host.append(el("div", { class: "v6-section-head v6-page-header" },
      el("div", null,
        el("h2", { class: "v6-section-title", text: "Roxxy" }),
        el("p", { class: "v6-panel__note", text: "Feed Video, katalog, dan sumber unduhan dalam satu tampilan native." })
      ),
      el("span", { style: "flex:1 1 auto" }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "WebDL dari tautan",
        onclick: openWebdlSubmit,
      }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Pengaturan Roxxy",
        onclick: openRoxxySettings,
      }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button",
        text: r.loading ? "Memuat..." : "Segarkan katalog",
        disabled: r.loading,
        onclick: () => loadRoxxyManifest(true),
      }),
      HOVER_REVEAL_ROXXY_SOURCES.has(r.source) ? adultGateExitButton() : null
    ));

    if (r.loading && !r.sources.length) {
      host.append(el("p", { class: "v6-panel__empty", text: "Memuat manifest Feed Video..." }));
      return;
    }
    if (!r.loading && !r.sources.some((source) => source.configured)) {
      host.append(emptyState(
        "Roxxy belum dikonfigurasi",
        "Tambahkan minimal satu Manifest URL addon Feed Video, lalu segarkan katalog.",
        [el("button", {
          class: "v6-btn v6-btn--primary", type: "button", text: "Buka Pengaturan Roxxy",
          onclick: openRoxxySettings,
        })]
      ));
      return;
    }
    if (r.error && !r.catalogs.length) {
      host.append(emptyState("Katalog Roxxy tidak dapat dimuat", r.error, [
        el("button", {
          class: "v6-btn", type: "button", text: "Coba lagi",
          onclick: () => loadRoxxyManifest(true),
        }),
      ]));
      return;
    }

    const sourceOptions = ROXXY_SOURCES.map((source) => {
      const info = roxxySourceInfo(source.key);
      return [source.key, `${source.label}${info.configured ? ` (${numberLabel(info.catalog_count || 0)} katalog)` : " — belum diatur"}`];
    });
    const catalogOptions = roxxyActiveCatalogs().map((catalog) => [
      roxxyCatalogKey(catalog),
      `${catalog.type} · ${catalog.name || catalog.id}`,
    ]);
    const catalogSelect = selectInput(
      catalogOptions.length ? catalogOptions : [["", "Tidak ada katalog"]],
      r.catalogKey,
      selectRoxxyCatalog,
      "Katalog Roxxy",
    );
    catalogSelect.disabled = !catalogOptions.length;

    const currentCatalog = roxxyCatalogByKey(r.catalogKey);
    const genre = roxxyGenreInfo(currentCatalog);
    const genreSelect = genre.options.length
      ? selectInput(
        (genre.required ? [] : [["", "Semua Genre"]]).concat(genre.options.map((option) => [option, option])),
        r.genre,
        selectRoxxyGenre,
        "Genre Roxxy",
      )
      : null;
    if (genreSelect && r.searchAll && r.query) {
      genreSelect.disabled = true;
      genreSelect.title = "Genre tidak dipakai saat mencari di semua katalog.";
    }

    const query = el("input", {
      class: "v6-input", id: "v6-roxxy-query", type: "search",
      value: r.query, placeholder: "Cari kode atau judul...",
      "aria-label": "Cari di katalog Roxxy",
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
      filterField("Sumber", selectInput(sourceOptions, r.source, selectRoxxySource, "Sumber Roxxy")),
      filterField("Katalog", catalogSelect),
      genreSelect ? filterField("Genre", genreSelect) : null,
      filterField("Urutan", selectInput(
        ROXXY_SORT_OPTIONS,
        r.sort,
        (value) => { r.sort = value; persistRoxxyUiState(); render(); },
        "Urutkan hasil Roxxy",
      )),
      el("div", { class: "v6-roxxy-search" },
        query,
        el("button", {
          class: "v6-btn v6-btn--primary", type: "button", text: "Cari",
          onclick: runRoxxySearch,
        })
      ),
      el("label", { class: "v6-toggle-row v6-roxxy-all" },
        allBox,
        el("span", { text: "Cari semua katalog addon ini" })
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
      el("span", { class: "v6-panel__count", text: `${numberLabel(r.items.length)} judul` }),
      r.pageLoading ? el("span", { class: "v6-panel__note", text: "Memuat bertahap..." }) : null,
      r.error ? el("span", { class: "v6-panel__note", text: r.error }) : null,
      el("span", { style: "flex:1 1 auto" }),
      r.pageLoading ? el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Hentikan",
        title: "Hentikan pemuatan; hasil yang sudah muncul tetap ditampilkan.",
        onclick: () => {
          r.requestId += 1;
          r.pageLoading = false;
          render();
        },
      }) : null,
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Muat ulang hasil",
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
        return `${label}: ${numberLabel(status.count || 0)}${status.error ? " (gagal)" : ""}`;
      }).join(" · ");
      host.append(el("p", {
        class: "v6-panel__note",
        text: `Pencarian semua katalog: ${done}/${entries.length} selesai${failed ? ` · ${failed} gagal` : ""} · ${detail}`,
      }));
    }

    if (r.pageLoading && !r.items.length) {
      host.append(el("p", { class: "v6-panel__empty", text: "Memuat katalog Roxxy..." }));
      return;
    }
    if (!r.items.length) {
      host.append(emptyState(
        r.error ? "Katalog tidak dapat dimuat" : "Belum ada hasil",
        r.error || (r.searchAll && r.query
          ? "Tidak ada judul yang cocok di katalog yang mendukung pencarian."
          : "Pilih katalog, atur genre, lalu tekan Cari. Poster muncul saat kartu di-hover atau difokuskan dengan keyboard."),
        [el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Muat ulang",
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
          text: r.pageLoading ? "Memuat..." : "Muat 100 lagi",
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
      CAT_LABELS, SERIES_CATEGORIES,
      adultSeriesApproved: adultGateApproved(),
      approveAdultSeriesGate,
    };
  }

  function downloadsContext() {
    return {
      state, api, el, jsonBody, render, toast, panel, row, pill,
      progressBar, numberLabel, pct, formatBytes, normalizeProgress,
      syncTaskChip, startTaskWatch, runTask, loadDownloads, setButtonBusy, runAsyncAction, stageChips,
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
      state, api, el, render, toast, panel, row, pill, emptyState,
      numberLabel, confirmDialog, openMediaDetail,
      discoveryDateLabel, discoveryRemovalReason, recordSearch, showView, runAsyncAction,
      dashWrap, dashHead, dashGrid, dashCol, miniStats, miniStat,
    };
  }

  function statsContext() {
    return {
      state, api, el, jsonBody, toast, render, row, panel, pill,
      statTile, progressBar, numberLabel, pct, posterUrl, runAsyncAction,
      refreshBootstrap, runTask, SERIES_CATEGORIES, CAT_LABELS, formatBytes,
      catalogTotals, catalogCategoryCounts,
    };
  }

  function playlistsContext() {
    return {
      state, api, el, jsonBody, toast, render, row, emptyState, pill,
      numberLabel, confirmDialog, openModal, refreshBootstrap, runAsyncAction,
      formatBytes, CAT_LABELS,
    };
  }

  function traktContext() {
    return {
      state, api, el, jsonBody, render, toast, emptyState, numberLabel,
      confirmDialog, openDiscoverDetail, showView, initials, runAsyncAction,
      discoveryStatusNode,
    };
  }

  function homeContext() {
    return {
      state, el, renderHome, appendAll, render, skeletonGrid, emptyState,
      refreshBootstrap, loadHomeTop10, loadSmartHome, runAsyncAction,
      catalogTotals, catalogCategoryCounts, CAT_LABELS, numberLabel, pct, posterUrl,
      entryUpdated, entryStar, truthyFlag, goLibrary, showView, runTask,
      mediaCard, initials, discoveryBadgeNode, openDiscoverDetail,
      getSlideIndex: () => heroSlideIndex,
      setSlideIndex: (index) => { heroSlideIndex = index; },
    };
  }

  function libraryContext() {
    return {
      state, el, appendAll, renderLibrary, render, skeletonGrid, emptyState,
      bulkBar, subtitleAuditPanel, startSubtitleAudit, filterField, selectInput,
      filteredItems, hasActiveLibraryFilters, catalogTotals, numberLabel, pct,
      statTile, CAT_LABELS, PAGE_SIZE, runAsyncAction, renderLibraryFilters,
      posterUrl, initials, api, openMediaDetail, refreshBootstrap, loadMoreCatalog,
      ensureFullCatalog, runTask,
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

  function render() {
    // The home hero owns a requestAnimationFrame loop; tear it down before the
    // viewport is replaced so SPA navigation cannot leak an animation frame.
    if (heroCarouselDestroy) heroCarouselDestroy();
    document.querySelectorAll("[data-v6-view]").forEach((btn) => {
      const active = btn.getAttribute("data-v6-view") === state.view;
      btn.classList.toggle("is-active", active);
      if (active) btn.setAttribute("aria-current", "page");
      else btn.removeAttribute("aria-current");
    });
    scrollNavToActive();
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

    if (state.view === "home") renderHomeView(host, homeContext());
    else if (state.view === "library") renderLibraryView(host, libraryContext());
    else if (state.view === "yourvideos") renderYourVideos(host);
    else if (state.view === "discover") renderDiscover(host);
    else if (state.view === "trakt") renderTrakt(host);
    else if (state.view === "series") renderSeries(host);
    else if (state.view === "roxxy") renderRoxxyView(host, roxxyContext());
    else if (state.view === "playlists") renderPlaylists(host);
    else if (state.view === "downloads") renderDownloads(host);
    else if (state.view === "intelligence") renderIntelligence(host);
    else if (state.view === "stats") renderStats(host);
    else if (state.view === "settings") renderSettings(host);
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

  // The twelve view tabs are wider than the middle header cell below ~1750px,
  // and D-18 forbids a second header row. The rail scrolls sideways, so: expose
  // the hidden side with an edge fade, and keep the active tab in view so
  // "Statistik"/"Pengaturan" never sit off-screen once selected.
  function navOverflowState() {
    const nav = document.querySelector(".v6-nav");
    if (!nav) return;
    const max = nav.scrollWidth - nav.clientWidth;
    const start = nav.scrollLeft > 2;
    const end = nav.scrollLeft < max - 2;
    nav.classList.toggle("is-overflow-start", start);
    nav.classList.toggle("is-overflow-end", end);
    nav.classList.toggle("is-overflow-both", start && end);
  }

  function scrollNavToActive() {
    const nav = document.querySelector(".v6-nav");
    const active = nav && nav.querySelector(".v6-nav__btn.is-active");
    if (!nav || !active) return;
    const max = nav.scrollWidth - nav.clientWidth;
    if (max <= 2) return;
    const navRect = nav.getBoundingClientRect();
    const itemRect = active.getBoundingClientRect();
    if (itemRect.left >= navRect.left + 4 && itemRect.right <= navRect.right - 4) return;
    const delta = (itemRect.left - navRect.left) - (nav.clientWidth - itemRect.width) / 2;
    nav.scrollLeft = Math.max(0, Math.min(max, nav.scrollLeft + delta));
    navOverflowState();
  }

  function initNavOverflow() {
    const nav = document.querySelector(".v6-nav");
    if (!nav || nav.dataset.overflowBound === "1") return;
    nav.dataset.overflowBound = "1";
    nav.addEventListener("scroll", navOverflowState, { passive: true });
    if (typeof ResizeObserver === "function") new ResizeObserver(navOverflowState).observe(nav);
    navOverflowState();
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
      "aria-label": "Kembali ke atas",
      title: "Kembali ke atas",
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
      button.classList.toggle("is-visible", window.scrollY > 600 || dashScrolled);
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
      if (navigator.onLine === false) toast("Offline: koneksi jaringan tidak tersedia.", "warn");
      else if (document.documentElement.classList.contains("is-offline")) toast("Koneksi jaringan kembali.", "ok");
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
    initNavOverflow();
    window.addEventListener("resize", syncHeaderHeight);
    document.querySelectorAll("[data-v6-view]").forEach((btn) => {
      btn.addEventListener("click", () => showView(btn.getAttribute("data-v6-view") || "home"));
    });
    const taskChip = document.getElementById("v6-task-chip");
    if (taskChip) taskChip.addEventListener("click", () => showView("downloads"));

    let searchTimer = null;
    const searchInput = document.getElementById("v6-search-input");
    if (searchInput) {
      const applyHeaderSearch = () => {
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
        searchTimer = setTimeout(applyHeaderSearch, 250);
      });
    }
    const syncBtn = document.getElementById("v6-sync-btn");
    if (syncBtn) syncBtn.addEventListener("click", () => runTask("sync"));
    const scanBtn = document.getElementById("v6-scan-btn");
    if (scanBtn) scanBtn.addEventListener("click", () => runTask("scan"));

    document.addEventListener("keydown", (event) => {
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
        searchInput.focus();
        searchInput.select();
      }
    });

    const initial = String(location.hash || "").replace(/^#\/?/, "").trim();
    if (initial && VIEWS.has(initial)) state.view = initial;
    window.addEventListener("hashchange", () => {
      const view = String(location.hash || "").replace(/^#\/?/, "").trim();
      if (VIEWS.has(view) && view !== state.view) showView(view);
    });

    state.bootLoading = true;
    render();
    await refreshBootstrap(true);
    state.bootLoading = false;
    if (state.view === "series" || BADGE_VIEWS.has(state.view)) await ensureFullCatalog();
    await loadTraktStatus();
    render();
    handleTraktReturn();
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
      toast("Akun Trakt berhasil terhubung.");
      state.trakt.loadedTab = "";
      state.trakt.cache = { recommended: null, watchlist: null, liked: null };
      state.trakt.tab = "recommended";
      showView("trakt");
    } else if (flag === "error") {
      const reason = params.get("reason") || "";
      const text = reason === "denied"
        ? "Izin Trakt dibatalkan."
        : reason === "state"
          ? "Sesi Trakt kedaluwarsa. Coba hubungkan lagi."
          : "Koneksi Trakt gagal. Coba hubungkan lagi.";
      toast(text);
      loadTraktStatus().then(() => render());
    }
    // Drop the query string so a refresh does not repeat the toast.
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
