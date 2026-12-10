import { toast as sharedToast, progressBar as sharedProgressBar, skeletonGrid as sharedSkeletonGrid } from "./core/v6-ui.js";
import { renderSeriesView } from "./views/series-entry.js";
import { renderDownloadsView } from "./views/downloads-entry.js";
import { renderSettingsView } from "./views/settings-entry.js";
import { renderIntelligenceView } from "./views/intelligence-entry.js";
import { renderStatsView } from "./views/stats-entry.js";
import { renderPlaylistsView } from "./views/playlists-entry.js";
import { renderTraktView } from "./views/trakt-entry.js";
import { sourceFactsNode, sourceLinkNode, groupedSourceNodes, capabilityNote } from "./components/source-display.js";
import { libraryStatusNode } from "./components/library-status.js";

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
    { draft: "nzbgeek", setting: "nzbgeek_api_key", flag: "has_nzbgeek_api_key", label: "NZBGeek API Key", hint: "Opsional, indexer NZB premium untuk episode baru." },
    { draft: "nzbfinder", setting: "nzbfinder_api_key", flag: "has_nzbfinder_api_key", label: "NZBFinder API Key", hint: "Opsional. Hanya berfungsi pada akun NZBFinder premium; key akun gratis akan ditolak." },
    { draft: "newznab", setting: "newznab_api_key", flag: "has_newznab_api_key", label: "Newznab API Key", hint: "Opsional. Dipasangkan dengan URL Newznab/Jackett di panel Indexer.", urlDraft: "newznabUrl" },
    { draft: "prowlarr", setting: "prowlarr_api_key", flag: "has_prowlarr_api_key", label: "Prowlarr API Key", hint: "Opsional. Prowlarr menjembatani torrent dan NZB.", urlDraft: "prowlarrUrl" },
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
      adult: {
        approved: false,
        providers: [], modes: [], providersLoading: false,
        provider: "all", mode: "popular", q: "",
        items: [], warnings: [], loading: false, loaded: false, error: "",
        page: 1, hasMore: false, loadedKey: "", pending: false,
        healthOpen: false, healthBusy: "",
      },
      finder: {
        approved: false,
        sites: [], contentLabels: {}, kindLabels: {},
        sitesLoading: false, sitesLoaded: false, sitesError: "",
        siteId: "", content: "all", q: "",
        order: "relevance",
        smart: true, smartApplied: false,
        items: [], loading: false, loaded: false, error: "",
        configured: null, message: "", page: 1, hasMore: false,
        manualSites: [], warnings: [], siteReport: [],
        loadedKey: "", pending: false,
        manual: {
          q: "", content: "all", open: false, loading: false, error: "",
          data: null, sent: new Set(), sending: "", requestKey: "",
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
          error: "", hasMore: false, key: "", label: "",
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
          providers: [], warnings: [], error: "", message: "",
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
      queue: [], library: [], error: "", timer: null,
    },
    seriesCat: "all",
    seriesQuery: "",
    seriesGaps: false,
    trakt: {
      status: { configured: false, connected: false, username: "", expires_at: 0 },
      tab: "recommended",
      items: [],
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
  const cancellableRequests = new Set();
  const clickBusyButtons = new Set();
  let clickCandidates = [];
  const baseTitle = document.title;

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
          cancellableRequests.forEach((controller) => controller.abort());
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

  // Per-endpoint request budgets. A catalogue crawl or provider scrape can take
  // a minute; a status poll must never. ``opts.timeout`` (ms) overrides a rule.
  const DEFAULT_REQUEST_TIMEOUT_MS = 20000;
  const REQUEST_TIMEOUT_RULES = [
    [/^\/api\/(bootstrap|status|task\/status|torbox\/watch-status|torbox\/status|roxxy\/local\/queue|roxxy\/library-queue|roxxy\/local-status|adult\/download-status)/, 12000],
    [/^\/api\/media\/[^/]+\/(enrich|subtitle|classification|poster\/retry)/, 90000],
    [/^\/api\/media\/[^/]+\/poster(?:\?|$)/, 25000],
    [/^\/api\/(subtitle-quality|tasks\/classify-pending)/, 120000],
    [/^\/api\/curated\/feeds/, 120000],
    [/^\/api\/(adult|roxxy)/, 60000],
    [/^\/api\/(discover|movies|trakt)/, 25000],
    [/^\/api\/(torbox|webdl)/, 45000],
    [/^\/api\/(media|playlists|settings)/, 20000],
  ];

  function requestTimeoutMs(url, opts) {
    if (opts && opts.timeout === 0) return 0;
    if (opts && Number(opts.timeout) > 0) return Number(opts.timeout);
    const path = String(url || "");
    if (
      /^\/api\/(discover|series|adult|curated|roxxy)\//.test(path)
      && !/\/(webdl|local\/start|player\/play|add-cached|providers\/[^/]+\/toggle)/.test(path)
    ) return 0;
    for (const [pattern, ms] of REQUEST_TIMEOUT_RULES) {
      if (pattern.test(path)) return ms;
    }
    return DEFAULT_REQUEST_TIMEOUT_MS;
  }

  function requestIsCancellable(url, opts) {
    if (opts && opts.cancellable === false) return false;
    if (opts && opts.cancellable === true) return true;
    const path = String(url || "");
    const method = String((opts && opts.method) || "GET").toUpperCase();
    if (!/^\/api\/(discover|series|adult|curated|roxxy)\//.test(path)) return false;
    if (method === "GET") return true;
    return /search|episode-search|availability|sources|analy|streams|feeds/.test(path);
  }

  function requestMayRetry(opts) {
    if (opts && typeof opts.retry === "boolean") return opts.retry;
    // Mutations are never auto-retried: a timeout may still have been applied
    // server-side, and a second POST can duplicate the side effect. GET/HEAD
    // reads are safe to repeat once.
    const method = String((opts && opts.method) || "GET").toUpperCase();
    return method === "GET" || method === "HEAD";
  }

  function apiTimeoutLabel(url) {
    const path = String(url || "");
    if (/\/poster/.test(path)) return "Server gambar";
    if (/curated/.test(path)) return "Kurasi katalog";
    if (/adult|roxxy/.test(path)) return "Sumber media";
    if (/enrich|subtitle/.test(path)) return "Proses metadata/subtitle";
    if (/torbox|webdl/.test(path)) return "TorBox";
    return "Server";
  }

  async function api(url, opts) {
    const options = opts || {};
    if (typeof navigator !== "undefined" && navigator.onLine === false) {
      throw new Error("Tidak ada koneksi jaringan. Periksa koneksi internet lalu coba lagi.");
    }
    const { timeout: _timeout, retry: _retry, ...init } = options;
    const timeoutMs = requestTimeoutMs(url, options);
    const attempts = requestMayRetry(options) ? 2 : 1;
    let res = null;
    let lastError = null;
    for (let attempt = 1; attempt <= attempts; attempt += 1) {
      setApiBusy(1);
      try {
        const externalSignal = options.signal || null;
        const controller = externalSignal ? null : new AbortController();
        const cancellable = Boolean(controller && requestIsCancellable(url, options));
        if (cancellable) cancellableRequests.add(controller);
        let timedOut = false;
        const timer = timeoutMs > 0 && !externalSignal
          ? setTimeout(() => { timedOut = true; controller.abort(); }, timeoutMs)
          : null;
        try {
          res = await fetch(url, { ...init, signal: externalSignal || controller.signal });
        } catch (error) {
          if (externalSignal && externalSignal.aborted) {
            lastError = new Error("Pencarian dibatalkan.");
            lastError.cancelled = true;
          } else if (typeof navigator !== "undefined" && navigator.onLine === false) {
            lastError = new Error("Koneksi terputus. Periksa jaringan lalu coba lagi.");
          } else if (timedOut) {
            const seconds = Math.max(1, Math.round(timeoutMs / 1000));
            const tries = attempts > 1 ? ` setelah ${attempts} percobaan` : "";
            lastError = new Error(
              `${apiTimeoutLabel(url)} tidak merespons dalam ${seconds} detik${tries}. ` +
              "Periksa koneksi, lalu coba lagi."
            );
            lastError.timedOut = true;
          } else {
            lastError = new Error(
              `Jaringan gagal menghubungi server: ${(error && error.message) || "permintaan gagal"}`
            );
          }
          lastError.attempts = attempt;
        } finally {
          clearTimeout(timer);
          if (cancellable) cancellableRequests.delete(controller);
        }
      } finally {
        setApiBusy(-1);
      }
      if (res) break;
      if (attempt < attempts) {
        // One short backoff before the single automatic retry.
        await new Promise((resolve) => setTimeout(resolve, 500));
      }
    }
    if (!res) throw lastError || new Error("Permintaan gagal.");
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data.ok === false) {
      const err = new Error(data.error || `HTTP ${res.status}`);
      // Keep the structured payload so action handlers can show a precise,
      // actionable hint (for example a premium indexer requirement).
      err.status = res.status;
      err.data = data;
      throw err;
    }
    return data;
  }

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
  let discoveryLibraryCache = { items: null, byCategory: null };
  let discoveryTombstoneCache = { marks: null, byCategory: null };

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
        norm, year, code, tmdb, anilist,
        deleted_at: row.deleted_at || "",
        delete_reason: row.delete_reason || "",
      });
    }
    return byCategory;
  }

  function discoveryLibraryIndex() {
    const items = Array.isArray(state.items) ? state.items : [];
    if (discoveryLibraryCache.items === items) return discoveryLibraryCache.byCategory;
    discoveryLibraryCache = { items, byCategory: buildDiscoveryIndex(items) };
    return discoveryLibraryCache.byCategory;
  }

  function discoveryTombstoneIndex() {
    const marks = Array.isArray(state.marks) ? state.marks : [];
    if (discoveryTombstoneCache.marks === marks) return discoveryTombstoneCache.byCategory;
    discoveryTombstoneCache = { marks, byCategory: buildDiscoveryIndex(marks) };
    return discoveryTombstoneCache.byCategory;
  }

  function matchDiscoveryBucket(bucket, item) {
    if (!bucket || !item) return { count: 0 };
    const result = (rows, count) => {
      const latest = rows
        .filter((row) => row.deleted_at)
        .sort((a, b) => String(b.deleted_at).localeCompare(String(a.deleted_at)))[0];
      return {
        count,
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

  function discoveryDateLabel(value) {
    if (!value) return "";
    const date = new Date(String(value).replace(" ", "T"));
    return Number.isNaN(date.getTime())
      ? String(value)
      : date.toLocaleString("id-ID", { dateStyle: "medium", timeStyle: "short" });
  }

  function discoveryRemovalReason(reason) {
    if (reason === "physical_delete") return "file dihapus";
    if (reason === "missing_local_file") return "file lokal hilang atau mungkin dipindahkan";
    if (reason === "missing_cloud_file") return "file sudah tidak ada di TorBox Cloud";
    if (reason === "record_delete") return "record dihapus dari Library";
    return "pernah ada di Library";
  }

  function discoveryInLibrary(item) {
    if (!item) return false;
    const category = String(item.category || "").toLowerCase();
    if (!category) return false;
    return matchDiscoveryBucket(discoveryLibraryIndex().get(category), item).count > 0;
  }

  function discoveryBadgeNode(item) {
    if (!item) return null;
    const category = String(item.category || "").toLowerCase();
    if (!category) return null;
    const library = matchDiscoveryBucket(discoveryLibraryIndex().get(category), item);
    if (library.count) {
      return el("span", {
        class: "v6-badge v6-badge--ok",
        text: `IN LIBRARY${library.count > 1 ? ` (${library.count})` : ""}`,
        title: `Sudah ada di Library${library.count > 1 ? ` (${library.count} item)` : ""}`,
      });
    }
    const removed = matchDiscoveryBucket(discoveryTombstoneIndex().get(category), item);
    if (removed.count) {
      const date = discoveryDateLabel(removed.deleted_at);
      return el("span", {
        class: "v6-badge v6-badge--was",
        text: `WAS IN LIBRARY${removed.count > 1 ? ` (${removed.count})` : ""}${date ? ` · ${date}` : ""}`,
        title: `${discoveryRemovalReason(removed.delete_reason)}${date ? ` · ${date}` : ""}`,
      });
    }
    return el("span", {
      class: "v6-badge",
      text: "NOT IN LIBRARY",
      title: "Belum ada judul serupa di Library",
    });
  }

  const progressBar = sharedProgressBar;

  // Status vocabulary across surfaces: queued/running/downloading/starting in
  // flight, completed/ok/failed/cancelled terminal. Unknown statuses fall back
  // to the neutral idle pill instead of silently collapsing into it.
  const PILL_CLASS = {
    queued: "queued", downloading: "downloading", running: "running", starting: "starting",
    completed: "completed", ok: "ok", failed: "failed",
    cancelled: "cancelled", canceled: "cancelled", skipped: "skipped", deleted: "deleted",
    missing: "queued", pending: "queued", needs_review: "queued", info: "idle",
  };

  function pill(status) {
    const normalized = String(status || "idle").toLowerCase();
    const cls = PILL_CLASS[normalized] || "idle";
    return el("span", { class: `v6-pill v6-pill--${cls}`, text: normalized.toUpperCase() });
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

  function openModal(title, bodyEl, onClose) {
    const previouslyFocused = document.activeElement;
    const previousOverflow = document.body.style.overflow;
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
      el("div", { class: "v6-modal__head" }, el("h2", { style: "margin:0;font-size:18px", text: title }), closeBtn),
      bodyEl
    );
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
      if (onClose) onClose();
      backdrop.remove();
      document.body.style.overflow = previousOverflow;
      if (previouslyFocused && typeof previouslyFocused.focus === "function") {
        previouslyFocused.focus();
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
    document.body.style.overflow = "hidden";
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
    if (view === "downloads") startDownloadsPoll();
    if (view === "series") {
      // Series grouping needs the whole catalog: drain remaining pages once,
      // then re-render so all series and episodes are accounted for.
      ensureFullCatalog().then(() => { if (state.view === "series") render(); });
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
    let lastSave = 0;
    const save = (force) => {
      if (!force && Date.now() - lastSave < 10000) return;
      lastSave = Date.now();
      api(`/api/media/${item.id}/progress`, jsonBody({ position_sec: Math.floor(video.currentTime || 0), duration_sec: Math.floor(video.duration || 0) })).catch(() => {});
    };
    video.addEventListener("timeupdate", () => save(false));
    video.addEventListener("pause", () => save(true));
    video.addEventListener("ended", () => save(true));
    const note = el("p", { style: "color:var(--v6-text-muted);font-size:12px;margin-top:10px", text: "Jika codec MKV/HEVC tidak didukung browser, gunakan tombol Putar VLC/MPV." });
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
    openModal(item.title || item.file_name, el("div", null, video, note, fallback), () => { save(true); video.pause(); video.removeAttribute("src"); video.load(); });
  }

  function subtitleLanguagesFor(item) {
    const list = Array.isArray(item.subtitle_languages) ? item.subtitle_languages.filter(Boolean) : [];
    if (item.subtitle_lang && !list.includes(item.subtitle_lang)) list.push(item.subtitle_lang);
    return list;
  }

  function subtitleSummary(item) {
    const languages = subtitleLanguagesFor(item);
    if (languages.length) {
      return `Subtitle tersedia: ${languages.map((lang) => String(lang).toUpperCase()).join(", ")}`;
    }
    return item.has_subtitle ? "Subtitle tersedia (bahasa belum tercatat)." : "Belum ada subtitle terdeteksi.";
  }

  async function findSubtitle(item, language, button) {
    button.disabled = true;
    try {
      const r = await api(`/api/media/${item.id}/subtitle/${language}`, jsonBody({}));
      const languages = subtitleLanguagesFor(item);
      if (!languages.includes(language)) languages.push(language);
      item.has_subtitle = 1;
      item.subtitle_languages = languages;
      if (!item.subtitle_lang) item.subtitle_lang = language;
      const trackCount = Array.isArray(r.tracks) ? r.tracks.length : 0;
      toast(r.already_available
        ? `Subtitle ${language.toUpperCase()} sudah tersedia${trackCount ? ` (${trackCount} track)` : ""}`
        : `Subtitle ${language.toUpperCase()} ditemukan`);
      return true;
    } catch (err) {
      toast(err.message);
      return false;
    } finally {
      button.disabled = false;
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

  async function runStageRetry(item, stage, language, onRefresh, button) {
    if (button) button.disabled = true;
    try {
      await retryProcessStage(item, stage, language, onRefresh);
    } catch (err) {
      toast(err.message);
    } finally {
      if (button) button.disabled = false;
    }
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
        onclick: async (e) => {
          const btn = e.currentTarget;
          btn.disabled = true;
          try {
            const res = await api(`/api/media/${item.id}/rating`, jsonBody({ rating_star: i }));
            Object.assign(item, res.item || {});
            [...row.children].forEach((child, idx) => child.classList.toggle("is-on", idx < i));
            toast(`Rating ${i} bintang disimpan`);
            if (onSaved) onSaved(i);
          } catch (err) {
            toast(err.message);
          } finally {
            btn.disabled = false;
          }
        },
      });
      row.append(star);
    }
    return row;
  }

  function relatedCard(item, opener) {
    const title = item.title || item.file_name || "Tanpa judul";
    const image = /^https:\/\//i.test(String(item.poster_url || ""))
      ? String(item.poster_url)
      : posterUrl(item);
    const media = el("div", { class: "v6-related-card__media" },
      el("div", { class: "v6-card__fallback", text: initials(title) })
    );
    if (image) {
      const img = el("img", { src: image, alt: "", loading: "lazy", decoding: "async", referrerpolicy: "no-referrer" });
      img.addEventListener("error", () => img.remove());
      media.append(img);
    }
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
        })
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
    const poster = el("div", { class: "v6-detail__poster", style: "aspect-ratio:2/3;width:100%" },
      el("div", { class: "v6-card__fallback", text: initials(item.title || item.file_name) })
    );
    if (pUrl) {
      const img = el("img", { src: pUrl, alt: "", loading: "lazy", decoding: "async" });
      img.addEventListener("error", () => {
        img.remove();
        if (img.dataset.posterReported) return;
        img.dataset.posterReported = "1";
        // The server records the failure so the next poster retry knows which
        // cached file the browser could not render.
        api(`/api/media/${item.id}/poster/load-error`, { method: "POST" }).catch(() => {});
      });
      poster.append(img);
    }

    const reopen = () => {
      if (modal) modal.close();
      openMediaDetail(item);
    };

    const subtitleLine = el("p", { class: "v6-panel__note", text: subtitleSummary(item) });
    const paintSubtitleLine = () => { subtitleLine.textContent = subtitleSummary(item); };

    const torboxStatusLine = el("p", { class: "v6-panel__note", hidden: true });
    let torboxButton = null;
    if (item.source_type === "cloud" && item.torbox_item_id) {
      torboxButton = el("button", {
        class: "v6-btn", type: "button", text: "Status TorBox",
        onclick: async (e) => {
          const btn = e.currentTarget;
          btn.disabled = true;
          torboxStatusLine.hidden = false;
          torboxStatusLine.textContent = "Memeriksa status TorBox...";
          try {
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
          } catch (err) {
            torboxStatusLine.textContent = `Status TorBox gagal dibaca: ${err.message}`;
          } finally {
            btn.disabled = false;
          }
        },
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
        onclick: async (e) => {
          const btn = e.currentTarget;
          btn.disabled = true;
          try {
            const res = await api(`/api/media/${item.id}/enrich`, jsonBody({}));
            Object.assign(item, res.item || {});
            toast("Metadata diperbarui");
            reopen();
          } catch (err) {
            toast(err.message);
          } finally {
            btn.disabled = false;
          }
        },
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
            const btn = e.currentTarget;
            const url = posterInput.value.trim();
            if (!url) { toast("Isi URL poster lebih dulu."); return; }
            btn.disabled = true;
            try {
              const res = await api(`/api/media/${item.id}/poster/manual`, jsonBody({ poster_url: url }));
              Object.assign(item, res.item || {});
              toast("Poster manual disimpan");
              reopen();
            } catch (err) {
              toast(err.message);
            } finally {
              btn.disabled = false;
            }
          },
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Cari cover",
          onclick: async (e) => {
            const btn = e.currentTarget;
            btn.disabled = true;
            try {
              const res = await api(`/api/media/${item.id}/poster/retry`, jsonBody({}));
              Object.assign(item, res.item || {});
              if (res.ok) {
                toast("Cover berhasil dimuat");
                reopen();
              } else {
                toast((res.result && res.result.poster_error) || "Cover tidak ditemukan");
              }
            } catch (err) {
              toast(err.message);
            } finally {
              btn.disabled = false;
            }
          },
        }),
        item.poster_is_manual ? el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Poster otomatis",
          onclick: async (e) => {
            const btn = e.currentTarget;
            btn.disabled = true;
            try {
              const res = await api(`/api/media/${item.id}/poster/automatic`, jsonBody({}));
              Object.assign(item, res.item || {});
              toast(res.ok ? "Poster otomatis dipulihkan" : ((res.result && res.result.poster_error) || "Poster otomatis tidak ditemukan"));
              reopen();
            } catch (err) {
              toast(err.message);
            } finally {
              btn.disabled = false;
            }
          },
        }) : null
      )
    );

    const subtitleTool = el("section", { class: "v6-tool" },
      el("h3", { class: "v6-tool__title", text: "Audit subtitle" }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Audit subtitle",
        onclick: async (e) => {
          const btn = e.currentTarget;
          btn.disabled = true;
          try {
            const data = await api("/api/subtitle-quality/audit", jsonBody({ media_ids: [item.id] }));
            renderAuditResult(auditHost, (data.results || [])[0]);
          } catch (err) {
            toast(err.message);
          } finally {
            btn.disabled = false;
          }
        },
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
        onclick: async (e) => {
          const btn = e.currentTarget;
          btn.disabled = true;
          try {
            await refreshHistory();
          } finally {
            btn.disabled = false;
          }
        },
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
          onclick: async (e) => {
            const btn = e.currentTarget;
            btn.disabled = true;
            try {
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
            } catch (err) {
              toast(err.message);
            } finally {
              btn.disabled = false;
            }
          },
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
          onclick: async (e) => {
            const btn = e.currentTarget;
            btn.disabled = true;
            classPreview.replaceChildren(el("p", { class: "v6-panel__note", text: "Menjalankan klasifikasi..." }));
            try {
              const data = await api(`/api/media/${item.id}/classification/preview`, jsonBody({
                normalized_title: classNormalized.value.trim(),
              }));
              const result = data.result || {};
              renderClassificationPreview(classPreview, result);
              if (result.detected_category && CAT_LABELS[result.detected_category]) {
                classCategory.value = result.detected_category;
              }
            } catch (err) {
              classPreview.replaceChildren(el("p", { class: "v6-panel__note", text: `Gagal pratinjau: ${err.message}` }));
            } finally {
              btn.disabled = false;
            }
          },
        }),
        el("button", {
          class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Simpan klasifikasi",
          onclick: async (e) => {
            const btn = e.currentTarget;
            btn.disabled = true;
            try {
              const res = await api(`/api/media/${item.id}/classification/apply`, jsonBody({
                category: classCategory.value,
                normalized_title: classNormalized.value.trim(),
                lock: classLock.checked,
                note: "Manual confirmation from GUI v6",
              }));
              Object.assign(item, res.item || {});
              toast(`Kategori disimpan: ${CAT_LABELS[classCategory.value] || classCategory.value}`);
              reopen();
            } catch (err) {
              toast(err.message);
            } finally {
              btn.disabled = false;
            }
          },
        })
      )
    );

    const classHistoryHost = el("div", { class: "v6-tool__result" });
    const classificationHistoryTool = el("section", { class: "v6-tool" },
      el("h3", { class: "v6-tool__title", text: "Riwayat klasifikasi" }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Muat riwayat",
        onclick: async (e) => {
          const btn = e.currentTarget;
          btn.disabled = true;
          classHistoryHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Memuat riwayat..." }));
          try {
            const data = await api(`/api/media/${item.id}/classification/history`);
            renderClassificationHistory(classHistoryHost, data.history || []);
          } catch (err) {
            classHistoryHost.replaceChildren(el("p", { class: "v6-panel__note", text: err.message }));
          } finally {
            btn.disabled = false;
          }
        },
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
            onclick: async (e) => {
              const btn = e.currentTarget;
              btn.disabled = true;
              try {
                await api(`/api/playlists/${pl.id}/items/${item.id}`, { method: "DELETE" });
                await refreshBootstrap(false);
                toast(`Dihapus dari "${pl.name || "playlist"}"`);
                mountPlaylistTool();
              } catch (err) {
                toast(err.message);
                btn.disabled = false;
              }
            },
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
              const btn = e.currentTarget;
              btn.disabled = true;
              try {
                const res = await api(`/api/playlists/${target}/items`, jsonBody({ media_ids: [item.id] }));
                adoptTask(res, "Menambah item ke playlist");
                await refreshBootstrap(false);
                toast("Item ditambahkan ke playlist");
                mountPlaylistTool();
              } catch (err) {
                toast(err.message);
                btn.disabled = false;
              }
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
          const btn = e.currentTarget;
          if (!await confirmDialog({
            title: "Hapus permanen",
            message: `Hapus permanen "${item.title || item.file_name}"?`,
            confirmLabel: "Hapus permanen",
          })) return;
          btn.disabled = true;
          try {
            const res = await api(`/api/media/${item.id}/delete-physical`, jsonBody({ delete_local: true, delete_remote: true }));
            toast(res.message || "Item dihapus permanen");
            if (modal) modal.close();
            await refreshBootstrap(false);
            render();
          } catch (err) {
            toast(err.message);
            btn.disabled = false;
          }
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
        onclick: async (e) => {
          const btn = e.currentTarget;
          btn.disabled = true;
          relatedHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Mencari video terkait..." }));
          try {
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
          } catch (err) {
            relatedHost.replaceChildren(el("p", { class: "v6-panel__note", text: err.message }));
          } finally {
            btn.disabled = false;
          }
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
      el("p", { style: "color:var(--v6-text-muted);font-size:13px;margin:0 0 8px", text: facts.join(" · ") }),
      richMeta,
      ratingStars(item, () => { if (state.library.sort === "rating") render(); }),
      el("p", { style: "font-size:13.5px;line-height:1.55;color:#cbd5e1", text: item.plot || "Belum ada sinopsis." }),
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
      torboxButton ? torboxStatusLine : null,
      actions,
      tools
    );
    modal = openModal(item.title || item.file_name, el("div", { class: "v6-modal__detail" }, poster, info));
    refreshHistory();
  }

  /* --------------------------- Catalog & series --------------------------- */

  function mediaCard(item, selectable) {
    const pUrl = posterUrl(item);
    const media = el("div", { class: "v6-card__media" });
    if (pUrl) {
      const img = el("img", { src: pUrl, alt: "", loading: "lazy", decoding: "async" });
      img.addEventListener("error", () => {
        img.remove();
        media.append(el("div", { class: "v6-card__fallback", text: initials(item.title || item.file_name) }));
        if (!img.dataset.posterReported && item.id) {
          img.dataset.posterReported = "1";
          api(`/api/media/${item.id}/poster/load-error`, { method: "POST" }).catch(() => {});
        }
      });
      media.append(img);
    } else {
      media.append(el("div", { class: "v6-card__fallback", text: initials(item.title || item.file_name) }));
    }
    const badges = el("div", { class: "v6-card__badges" },
      el("span", { class: "v6-badge", text: CAT_LABELS[item.content_category] || "Media" })
    );
    if (item.has_subtitle) badges.append(el("span", { class: "v6-badge v6-badge--ok", text: "SUB" }));
    const audit = state.library.audit.byId[Number(item.id)];
    if (audit) {
      const tone = audit.status === "healthy" ? "v6-badge--ok"
        : audit.status === "invalid" ? "v6-badge--danger" : "v6-badge--warn";
      badges.append(el("span", {
        class: `v6-badge ${tone}`,
        text: AUDIT_BADGE_TEXT[audit.status] || "SUBQ",
        title: AUDIT_STATUS_LABEL[audit.status] || audit.status || "",
      }));
    }
    media.append(badges);
    media.append(libraryStatusNode(item, { baseClass: "v6-badge" }));
    const pos = Number(item.watch_position_sec || 0);
    const dur = Number(item.watch_duration_sec || 0);
    if (pos > 0 && dur > 0) {
      media.append(el("div", { class: "v6-card__progress" }, el("span", { style: `width:${pct(pos, dur)}%` })));
    }

    // Bulk selection lives on the card media; the card body still opens the
    // detail modal unless select mode is active.
    const idNum = Number(item.id);
    let toggleSelection = null;
    if (selectable) {
      media.classList.add("is-selectable");
      const box = el("input", {
        type: "checkbox", class: "v6-card__select",
        checked: state.library.selection.has(idNum),
        "aria-label": `Pilih ${item.title || item.file_name || "media"}`,
      });
      toggleSelection = () => {
        box.checked = !box.checked;
        box.dispatchEvent(new Event("change"));
      };
      box.addEventListener("click", (e) => e.stopPropagation());
      box.addEventListener("change", () => {
        if (box.checked) state.library.selection.add(idNum);
        else state.library.selection.delete(idNum);
        // Re-render so the bulk action buttons enable as soon as one card is picked.
        render();
      });
      media.append(box);
    }

    const activateCard = () => {
      if (state.library.selectMode && selectable && toggleSelection) toggleSelection();
      else openMediaDetail(item);
    };
    const revealCover = HOVER_REVEAL_CATEGORIES.has(String(item.content_category || "").toLowerCase());
    const card = el(
      "article",
      {
        class: "v6-card"
          + (revealCover ? " v6-card--hover-cover" : "")
          + (selectable && state.library.selection.has(idNum) ? " is-selected" : ""),
        tabindex: "0",
        role: selectable ? null : "button",
        "aria-label": item.title || item.file_name || "Media",
        onclick: activateCard,
        onkeydown: (event) => {
          if (event.target !== card) return;
          if (event.key !== "Enter" && event.key !== " ") return;
          event.preventDefault();
          activateCard();
        },
      },
      media,
      el("div", { class: "v6-card__body" },
        el("h3", { class: "v6-card__title", text: item.title || item.file_name }),
        el("div", { class: "v6-card__sub" },
          el("span", { text: item.year ? String(item.year) : "" }),
          el("span", { text: item.source_type === "cloud" ? "TorBox" : "Lokal" })
        ),
        item.smart_reason
          ? el("span", { class: "v6-card__reason", text: item.smart_reason, title: item.smart_reason })
          : null
      )
    );
    return card;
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

  function renderPagination(host, totalItems) {
    const totalPages = Math.max(1, Math.ceil(totalItems / PAGE_SIZE));
    if (state.page > totalPages) state.page = totalPages;
    host.append(el("div", { class: "v6-pagination" },
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Sebelumnya",
        disabled: state.page <= 1,
        onclick: () => { state.page--; render(); window.scrollTo({ top: 0, behavior: "smooth" }); },
      }),
      el("span", {
        class: "v6-pagination__info",
        text: state.catalogHasMore && !hasActiveLibraryFilters()
          ? `Halaman ${state.page} dari ${totalPages} · ${numberLabel(totalItems)} dari ${numberLabel(state.catalogTotal)} item`
          : `Halaman ${state.page} dari ${totalPages} · ${numberLabel(totalItems)} item`,
      }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Berikutnya",
        disabled: state.page >= totalPages,
        onclick: () => { state.page++; render(); window.scrollTo({ top: 0, behavior: "smooth" }); },
      })
    ));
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
    try {
      const data = await api("/api/smart/home?limit=12");
      home.rails = Array.isArray(data.rails) ? data.rails : [];
      home.message = String(data.message || "");
      if (data.profile) state.smart.profile = data.profile;
      home.loaded = true;
    } catch (err) {
      home.error = err.message;
      home.rails = [];
    } finally {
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

  function smartRailNode(rail) {
    const items = Array.isArray(rail && rail.items) ? rail.items : [];
    if (!items.length) return null;
    return el("section", { class: "v6-rail-section v6-rail-section--smart" },
      el("div", { class: "v6-section-head" },
        el("h2", { class: "v6-section-title", text: rail.title || "Untuk Anda" }),
        el("span", { class: "v6-panel__note", text: rail.note || "Smart Engine lokal" })
      ),
      el("div", { class: "v6-rail" }, ...items.map((item) => mediaCard(item)))
    );
  }

  function smartHomeNode() {
    const home = state.smart.home;
    if (home.error) {
      return el("p", { class: "v6-panel__note", text: `Smart Engine belum dapat dimuat: ${home.error}` });
    }
    const rails = (home.rails || []).map(smartRailNode).filter(Boolean);
    return rails.length ? el("div", { class: "v6-home-smart" }, ...rails) : null;
  }

  /* -------------------------- TMDb Top 10 home rails ----------------------- */

  async function loadHomeTop10() {
    const top = state.homeTop;
    if (top.loading) return;
    top.loading = true;
    top.error = "";
    if (state.view === "home") render();
    try {
      const data = await api(`/api/discover/top10?region=${encodeURIComponent(top.region || "US")}`);
      top.region = data.region || top.region || "US";
      top.sections = Array.isArray(data.sections) ? data.sections : [];
      top.loaded = true;
    } catch (err) {
      top.error = err.message;
      top.sections = [];
      top.loaded = true;
    } finally {
      top.loading = false;
      if (state.view === "home") render();
    }
  }

  function top10Card(item, rank) {
    const media = el("div", { class: "v6-card__media" });
    const fallback = () => media.append(el("div", {
      class: "v6-card__fallback",
      text: initials(item.title || "?"),
    }));
    if (item.poster_url) {
      const img = el("img", {
        src: item.poster_url, alt: "", loading: "lazy", decoding: "async", referrerpolicy: "no-referrer",
      });
      img.addEventListener("error", () => { img.remove(); fallback(); });
      media.append(img);
    } else {
      fallback();
    }
    media.append(el("div", { class: "v6-card__badges" },
      el("span", { class: "v6-badge v6-badge--rank", text: `#${rank}` }),
      el("span", { class: "v6-badge", text: item.media_type === "tv" ? "Serial" : "Film" }),
      discoveryBadgeNode({ ...item, category: item.category || "general_movie" })
    ));

    const open = () => openDiscoverDetail(item);
    return el("article", {
      class: "v6-card v6-card--top10",
      tabindex: "0",
      role: "button",
      "aria-label": `Top ${rank}: ${item.title || "judul"}`,
      onclick: open,
      onkeydown: (event) => {
        if (event.target !== event.currentTarget) return;
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        open();
      },
    },
      media,
      el("div", { class: "v6-card__body" },
        el("h3", { class: "v6-card__title", text: item.title || "Tanpa judul" }),
        el("div", { class: "v6-card__sub" },
          el("span", { text: item.year ? String(item.year) : "" }),
          Number(item.rating) > 0
            ? el("span", { text: `★ ${Number(item.rating).toFixed(1)}` })
            : el("span", { text: item.provider_name || "TMDb" })
        )
      )
    );
  }

  function top10Rail(section) {
    const items = Array.isArray(section.items) ? section.items : [];
    if (!items.length) return null;
    return el("section", { class: "v6-rail-section v6-rail-section--top10" },
      el("div", { class: "v6-section-head" },
        el("h2", { class: "v6-section-title", text: section.title || "Top 10" }),
        el("span", { class: "v6-panel__note", text: section.note || "TMDb" })
      ),
      el("div", { class: "v6-rail" }, ...items.map((item, index) => top10Card(item, index + 1)))
    );
  }

  function homeTop10Node() {
    const top = state.homeTop;
    if (top.error) {
      return el("section", { class: "v6-rail-section v6-rail-section--top10" },
        el("div", { class: "v6-section-head" },
          el("h2", { class: "v6-section-title", text: "Top 10 TMDb" }),
          el("button", {
            class: "v6-btn v6-btn--sm", type: "button", text: "Pengaturan",
            onclick: () => showView("settings"),
          }),
          el("button", {
            class: "v6-btn v6-btn--sm", type: "button", text: "Coba lagi",
            onclick: () => {
              top.loaded = false;
              top.error = "";
              loadHomeTop10();
            },
          })
        ),
        el("p", { class: "v6-panel__note", text: `Top 10 belum dapat dimuat: ${top.error}` })
      );
    }
    if (!top.sections.length) {
      return top.loading
        ? el("p", { class: "v6-panel__empty", text: "Memuat Top 10 TMDb..." })
        : null;
    }
    const rails = top.sections.map(top10Rail).filter(Boolean);
    return rails.length ? el("div", { class: "v6-home-top10" }, ...rails) : null;
  }

  function homeRail(title, items, onMore) {
    if (!items.length) return null;
    return el("section", { class: "v6-rail-section" },
      el("div", { class: "v6-section-head" },
        el("h2", { class: "v6-section-title", text: title }),
        onMore ? el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Lihat semua", onclick: onMore }) : null
      ),
      el("div", { class: "v6-rail" }, ...items.map((item) => mediaCard(item)))
    );
  }

  function featuredSeriesFor(item) {
    if (!item || !SERIES_CATEGORIES.has(item.content_category)) return null;
    const title = String(item.series_title || "").trim();
    if (!title) return null;
    return seriesGroups().find((group) => group.title.toLowerCase() === title.toLowerCase()) || null;
  }


  /* ----------------------------- Hero Carousel ----------------------------- */

  // Cinematic 3-slide hero. Auto-advance is driven by requestAnimationFrame so
  // the timer and the progress fill can never drift apart, and pause/resume is
  // a single flag. render() tears the carousel down before every repaint, so
  // leaving #/home can never leak a RAF loop.
  const HERO_SLIDE_MS = 6000;
  let heroCarouselDestroy = null;
  // Home re-renders on background data loads; remember the visible slide so a
  // refresh does not bounce the viewer back to slide 1.
  let heroSlideIndex = 0;

  function heroSlides() {
    const t = catalogTotals();
    const total = t.total;
    const cloud = t.cloud;
    const subs = t.hasSub;
    return [
      {
        theme: "tmh",
        accent: "#00a8e1",
        image: "https://images.unsplash.com/photo-1489599849927-2ee91cede3ba?auto=format&fit=crop&w=1920&q=80",
        badge: "TORBOX MEDIA HUB • ZERO-DOWNLOAD STREAMING",
        stats: [
          ["Katalog", numberLabel(total)],
          ["Cloud", numberLabel(cloud)],
          ["Lokal", numberLabel(total - cloud)],
          ["Subtitle", numberLabel(subs)],
        ],
        title: "Streaming cloud-to-local, tanpa unduh dan tanpa menunggu.",
        copy: "TMH memutar media langsung dari TorBox Cloud lewat API streaming — nol unduhan dan nol duplikasi penyimpanan. Subtitle terlacak otomatis, progres tonton tersimpan, Trakt mengisi rekomendasi, dan playlist .m3u siap diputar di VLC maupun MPV.",
        points: ["Direct API Streaming", "Subtitle Otomatis", "Integrasi Trakt", "Playlist .m3u · VLC & MPV"],
        actions: [
          { label: "Buka Library", primary: true, view: "library" },
          { label: "Pengaturan", view: "settings" },
        ],
        note: "Self-hosted · Seluruh kredensial tetap tersimpan di server Anda",
      },
      {
        theme: "torbox",
        accent: "#22d3ee",
        image: "https://images.unsplash.com/photo-1558494949-ef010cbdcc31?auto=format&fit=crop&w=1920&q=80",
        badge: "TORBOX CLOUD • +7 DAYS BONUS",
        stats: [["Cache", "Instant"], ["Torrent", "Server-side"], ["Usenet", "Supported"], ["Bandwidth", "Unlimited"]],
        title: "Mesin di balik streaming instan Anda.",
        copy: "TorBox Cloud mengunduh torrent dan usenet di sisi server, lalu menyajikannya ke TMH sebagai cache yang siap streaming dalam hitungan detik. Penyimpanan lokal tetap lega, tidak perlu VPN, dan tidak ada seeding yang membebani koneksi rumah.",
        points: ["Cached Torrents", "Usenet Ready", "Tanpa Beban Lokal", "Tanpa VPN"],
        actions: [
          { label: "Klaim +7 Days Bonus", primary: true, href: "https://bit.ly/TorBox7DaysAdditions" },
          { label: "Buat Akun TorBox", href: "https://bit.ly/TorBox7DaysAdditions" },
        ],
        note: "Tautan afiliasi · Akun dan langganan TorBox diperlukan untuk fitur terkait",
      },
      {
        theme: "roxxy",
        accent: "#f472b6",
        image: "https://images.unsplash.com/photo-1522869635100-9f4c5e86aa37?auto=format&fit=crop&w=1920&q=80",
        badge: "ROXXY HUB • CURATED VIDEO FEEDS",
        stats: [["Feeds", "18+"], ["Katalog", "Kurasi"], ["Sumber", "Multi"], ["Alur", "Cloud / Lokal"]],
        title: "Kurasi video feed tanpa batas, mulus dengan pemutar Anda.",
        copy: "Roxxy Hub menghadirkan feed video terkurasi — JAV, English Adult, OnlyFans, Donghua, hingga film Indonesia — langsung di dalam TMH. Pilih sumber, tinjau detail, lalu lanjutkan ke alur unduhan atau pemutaran yang Anda pakai sehari-hari.",
        points: ["Multiple Feeds", "Smart Curation", "Discovery Terintegrasi", "Cloud atau Lokal"],
        actions: [
          { label: "Jelajahi Roxxy Feeds", primary: true, href: "https://bit.ly/VideoFeeds" },
          { label: "Buka di TMH", view: "roxxy" },
        ],
        note: "Tautan afiliasi · Ketersediaan katalog bergantung pada Roxxy dan sumbernya",
      },
    ];
  }

  function renderHomeHero(host) {
    const slides = heroSlides();
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    const root = el("section", {
      class: "v6-hcar",
      "aria-label": "Sorotan TorBox Media Hub",
      "aria-roledescription": "carousel",
    });
    const viewport = el("div", { class: "v6-hcar__viewport" });
    const panels = [];
    const dots = [];
    const dotFills = [];
    let active = 0;
    let elapsed = 0;
    let paused = false;
    let destroyed = false;
    let rafId = 0;
    let lastTs = 0;

    function slidePanel(slide, index) {
      const media = el("div", { class: "v6-hcar__media", "aria-hidden": "true" },
        el("img", {
          class: "v6-hcar__img",
          src: slide.image,
          alt: "",
          loading: index === 0 ? "eager" : "lazy",
          decoding: "async",
          referrerpolicy: "no-referrer",
          onerror: (event) => { event.currentTarget.style.display = "none"; },
        }),
        el("div", { class: "v6-hcar__scrim" })
      );

      const actions = el("div", { class: "v6-hcar__actions" });
      slide.actions.forEach((action) => {
        const link = action.href
          ? el("a", {
              class: "v6-hcar__cta" + (action.primary ? " v6-hcar__cta--primary" : ""),
              href: action.href,
              target: "_blank",
              rel: "noopener noreferrer sponsored",
              text: action.label,
            })
          : el("button", {
              class: "v6-hcar__cta" + (action.primary ? " v6-hcar__cta--primary" : ""),
              type: "button",
              text: action.label,
              onclick: () => showView(action.view),
            });
        actions.append(link);
      });

      return el("article", {
        class: "v6-hcar__slide",
        role: "group",
        "aria-roledescription": "slide",
        "aria-label": `${index + 1} dari ${slides.length} — ${slide.badge}`,
      },
        media,
        el("div", { class: "v6-hcar__content" },
          el("span", { class: "v6-hcar__badge", text: slide.badge }),
          el("h1", { class: "v6-hcar__title", text: slide.title }),
          el("p", { class: "v6-hcar__copy", text: slide.copy }),
          el("div", { class: "v6-hcar__stats" },
            ...slide.stats.map(([label, value]) =>
              el("span", { class: "v6-hcar__stat" },
                el("em", { text: value }),
                el("span", { text: label })
              )
            )
          ),
          el("div", { class: "v6-hcar__points" },
            ...slide.points.map((point) => el("span", { class: "v6-hcar__point", text: point }))
          ),
          actions,
          el("p", { class: "v6-hcar__note", text: slide.note })
        )
      );
    }

    slides.forEach((slide, index) => {
      const panel = slidePanel(slide, index);
      panel.dataset.theme = slide.theme;
      panel.style.setProperty("--hc-accent", slide.accent);
      panels.push(panel);
      viewport.append(panel);
    });
    root.append(viewport);

    /* ------------------------------ Controls ------------------------------ */

    const prevBtn = el("button", {
      class: "v6-hcar__nav v6-hcar__nav--prev", type: "button",
      "aria-label": "Slide sebelumnya", text: "‹",
      onclick: () => go(active - 1),
    });
    const nextBtn = el("button", {
      class: "v6-hcar__nav v6-hcar__nav--next", type: "button",
      "aria-label": "Slide berikutnya", text: "›",
      onclick: () => go(active + 1),
    });

    const dotRow = el("div", { class: "v6-hcar__dots", role: "tablist", "aria-label": "Pilih slide" });
    slides.forEach((slide, index) => {
      const fill = el("span", { class: "v6-hcar__dot-fill" });
      const dot = el("button", {
        class: "v6-hcar__dot", type: "button", role: "tab",
        "aria-label": `Tampilkan slide ${index + 1}: ${slide.badge}`,
        onclick: () => go(index),
      }, fill);
      dots.push(dot);
      dotFills.push(fill);
      dotRow.append(dot);
    });

    root.append(prevBtn, nextBtn, dotRow);

    /* ------------------------------- Playing ------------------------------ */

    function paintProgress(progress) {
      const fill = dotFills[active];
      if (fill) fill.style.transform = `scaleX(${Math.max(0, Math.min(1, progress))})`;
    }

    function go(index, fromTimer) {
      active = (index + slides.length) % slides.length;
      panels.forEach((panel, i) => {
        const on = i === active;
        panel.classList.toggle("is-active", on);
        panel.setAttribute("aria-hidden", on ? "false" : "true");
      });
      dots.forEach((dot, i) => {
        const on = i === active;
        dot.classList.toggle("is-active", on);
        dot.setAttribute("aria-current", on ? "true" : "false");
      });
      dotFills.forEach((fill, i) => {
        if (i !== active) fill.style.transform = "scaleX(0)";
      });
      root.style.setProperty("--hc-accent", slides[active].accent);
      heroSlideIndex = active;
      // A manual jump restarts the cycle; the timer reset is implicit.
      if (!fromTimer) elapsed = 0;
      paintProgress(elapsed / HERO_SLIDE_MS);
    }

    function tick(ts) {
      if (destroyed) return;
      if (!root.isConnected) { destroy(); return; }
      if (!lastTs) lastTs = ts;
      const delta = Math.min(ts - lastTs, 250); // clamp after tab wake-ups
      lastTs = ts;
      if (!paused && !reduceMotion) {
        elapsed += delta;
        if (elapsed >= HERO_SLIDE_MS) {
          elapsed = 0;
          go(active + 1, true);
        }
      }
      paintProgress(elapsed / HERO_SLIDE_MS);
      rafId = window.requestAnimationFrame(tick);
    }

    function setPaused(value) {
      paused = value;
      root.classList.toggle("is-paused", value);
    }

    function destroy() {
      if (destroyed) return;
      destroyed = true;
      if (rafId) window.cancelAnimationFrame(rafId);
      rafId = 0;
      document.removeEventListener("visibilitychange", onVisibility);
      if (heroCarouselDestroy === teardown) heroCarouselDestroy = null;
    }

    root.addEventListener("mouseenter", () => setPaused(true));
    root.addEventListener("mouseleave", () => setPaused(false));
    root.addEventListener("focusin", () => setPaused(true));
    root.addEventListener("focusout", (event) => {
      if (!root.contains(event.relatedTarget)) setPaused(false);
    });
    root.addEventListener("keydown", (event) => {
      if (event.key === "ArrowLeft") { event.preventDefault(); go(active - 1); }
      if (event.key === "ArrowRight") { event.preventDefault(); go(active + 1); }
    });

    // Touch swipe for tablets and phones.
    let touchX = 0;
    let touchY = 0;
    root.addEventListener("touchstart", (event) => {
      const touch = event.changedTouches[0];
      touchX = touch.clientX;
      touchY = touch.clientY;
      setPaused(true);
    }, { passive: true });
    root.addEventListener("touchend", (event) => {
      const touch = event.changedTouches[0];
      const dx = touch.clientX - touchX;
      const dy = touch.clientY - touchY;
      if (Math.abs(dx) > 44 && Math.abs(dx) > Math.abs(dy)) {
        go(active + (dx < 0 ? 1 : -1));
      }
      setPaused(false);
    }, { passive: true });

    const onVisibility = () => setPaused(document.hidden);
    document.addEventListener("visibilitychange", onVisibility);

    function teardown() {
      destroy();
    }

    go(heroSlideIndex % slides.length);
    host.append(root);
    heroCarouselDestroy = teardown;
    if (!reduceMotion) rafId = window.requestAnimationFrame(tick);
  }

  function homeExploreHub() {
    const t = catalogTotals();
    const total = t.total;
    const cloud = t.cloud;
    const local = t.local;
    const watched = t.watched;
    const withSub = t.hasSub;

    const statChip = (value, label, note, onclick) => el("button", {
      class: "v6-chip v6-chip--stat", type: "button", onclick,
      "aria-label": `${label}: ${value}${note ? `, ${note}` : ""}`,
    },
      el("span", { class: "v6-chip__value", text: String(value) }),
      el("span", { class: "v6-chip__meta" },
        el("span", { class: "v6-chip__label", text: label }),
        note ? el("span", { class: "v6-chip__note", text: note }) : null
      )
    );

    const catOrder = ["general_movie", "tv_show", "anime", "donghua", "jav", "indo", "indo_movie", "english_adult", "uncategorized"];
    const catCounts = catalogCategoryCounts();
    const cats = catOrder
      .map((cat) => ({ cat, count: catCounts[cat] || 0 }))
      .filter((c) => c.count > 0);
    const catTile = ({ cat, count }) => el("button", {
      class: "v6-cat-card", type: "button", onclick: () => goLibrary({ cat }),
      "aria-label": `${CAT_LABELS[cat] || cat}, ${numberLabel(count)} item`,
    },
      el("span", { class: "v6-cat-card__label", text: CAT_LABELS[cat] || cat }),
      el("span", { class: "v6-cat-card__right" },
        el("span", { class: "v6-cat-card__count", text: numberLabel(count) }),
        el("span", { class: "v6-cat-card__arrow", "aria-hidden": "true", text: "→" })
      )
    );

    return el("section", { class: "v6-home-explore" },
      el("div", { class: "v6-section-head" },
        el("h2", { class: "v6-section-title", text: "Jelajah Katalog" }),
        el("span", { class: "v6-panel__note", text: "Pilih kategori untuk membuka hasil yang sudah difilter." })
      ),
      el("div", { class: "v6-home-statstrip" },
        statChip(numberLabel(total), "Total item", `${numberLabel(cloud)} cloud · ${numberLabel(local)} lokal`, () => showView("stats")),
        statChip(numberLabel(watched), "Sudah ditonton", `${numberLabel(total - watched)} belum`, () => goLibrary({ filters: { watched: "watched" } })),
        statChip(numberLabel(withSub), "Punya subtitle", `${Math.round(pct(withSub, Math.max(1, total)))}% katalog`, () => goLibrary({ filters: { sub: "has" } })),
        statChip(numberLabel(state.playlists.length), "Playlist", "Kelola & putar", () => showView("playlists"))
      ),
      cats.length ? el("div", { class: "v6-home-catgrid" }, ...cats.map(catTile)) : null
    );
  }

  function renderHome(host) {
    if (state.bootLoading && !state.items.length) {
      host.append(skeletonGrid(6, true));
      return;
    }
    if (!state.items.length && state.bootError) {
      host.append(emptyState(
        "Katalog gagal dimuat",
        state.bootError,
        [el("button", {
          class: "v6-btn v6-btn--primary", type: "button", text: "Coba lagi",
          onclick: async (e) => {
            const btn = e.currentTarget;
            btn.disabled = true;
            state.bootLoading = true;
            render();
            await refreshBootstrap(true);
            state.bootLoading = false;
            render();
          },
        })]
      ));
      return;
    }
    renderHomeHero(host);
    if (!state.homeTop.loaded && !state.homeTop.loading) loadHomeTop10();
    if (!state.smart.home.loaded && !state.smart.home.loading) loadSmartHome();
    const featured = state.items.find((x) => !truthyFlag(x.is_watched) && posterUrl(x)) || state.items[0];
    if (!featured) {
      host.append(emptyState(
        "Katalog masih kosong",
        "Sinkronkan TorBox Cloud atau pindai folder lokal untuk mulai membangun katalog.",
        [
          el("button", { class: "v6-btn v6-btn--primary", type: "button", text: "Sync Cloud", onclick: () => runTask("sync") }),
          el("button", { class: "v6-btn", type: "button", text: "Scan Lokal", onclick: () => runTask("scan") }),
        ]
      ));
      appendAll(host, homeTop10Node());
      return;
    }

    const recent = state.items.slice().sort((a, b) => entryUpdated(b).localeCompare(entryUpdated(a)));

    // Continue watching — the most actionable rail, right under the hero.
    const resume = recent
      .filter((x) => Number(x.watch_position_sec || 0) > 5 && !truthyFlag(x.is_watched))
      .slice(0, 14);
    appendAll(host, homeRail("Lanjutkan Menonton", resume, () => goLibrary({ sort: "progress" })));

    // Smart personal rails.
    appendAll(host, smartHomeNode());

    // Newly added.
    appendAll(host, homeRail("Baru Ditambahkan", recent.slice(0, 14), () => goLibrary({ sort: "newest" })));

    // Highest rated — only when ratings exist.
    const rated = state.items
      .filter((x) => entryStar(x) > 0)
      .sort((a, b) => entryStar(b) - entryStar(a))
      .slice(0, 14);
    appendAll(host, homeRail("Rating Tertinggi", rated, () => goLibrary({ sort: "rating" })));

    // One compact category hub; the full catalogue remains in the Katalog tab.
    appendAll(host, homeExploreHub());

    // Top 10 TMDb — discovery content closes the page.
    appendAll(host, homeTop10Node());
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

  function selectedItems() {
    return state.items.filter((item) => state.library.selection.has(Number(item.id)));
  }

  function adoptTask(data, label) {
    if (!data || !data.task) return;
    state.task = data.task;
    state.taskLabel = label || "Tugas latar";
    syncTaskChip();
    startTaskWatch();
  }

  async function bulkSetWatched(value) {
    const items = selectedItems();
    if (!items.length || state.library.busy) return;
    state.library.busy = value ? "watched" : "unwatched";
    render();
    const results = await Promise.allSettled(items.map((item) =>
      api(`/api/media/${item.id}/watched`, jsonBody({ is_watched: value })).then(() => {
        item.is_watched = value;
      })
    ));
    state.library.busy = "";
    const failed = results.filter((r) => r.status === "rejected").length;
    state.library.selection.clear();
    await refreshBootstrap(false);
    render();
    toast(failed
      ? `${numberLabel(items.length - failed)} item diperbarui, ${numberLabel(failed)} gagal.`
      : `${numberLabel(items.length)} item diperbarui.`);
  }

  async function bulkAddToPlaylist() {
    const target = Number(state.library.playlistTarget);
    const ids = Array.from(state.library.selection);
    if (!target) { toast("Pilih playlist tujuan lebih dulu."); return; }
    if (!ids.length || state.library.busy) return;
    const playlist = state.playlists.find((pl) => Number(pl.id) === target);
    state.library.busy = "playlist";
    render();
    try {
      const data = await api(`/api/playlists/${target}/items`, jsonBody({ media_ids: ids }));
      adoptTask(data, `Menambah item ke playlist ${playlist ? playlist.name : target}`);
      state.library.selection.clear();
      toast(`Ditambahkan ke playlist ${playlist ? playlist.name : target}`);
    } catch (err) {
      toast(err.message);
    } finally {
      state.library.busy = "";
      render();
    }
  }

  async function bulkCreatePlaylist() {
    const name = String(state.library.newPlaylistName || "").trim();
    const ids = Array.from(state.library.selection);
    if (!name) { toast("Isi nama playlist baru lebih dulu."); return; }
    if (!ids.length || state.library.busy) return;
    state.library.busy = "playlist";
    render();
    try {
      const data = await api("/api/playlists", jsonBody({ name, media_ids: ids }));
      adoptTask(data, `Membuat playlist ${name}`);
      state.library.newPlaylistName = "";
      state.library.selection.clear();
      toast(`Playlist "${name}" sedang dibuat`);
    } catch (err) {
      toast(err.message);
    } finally {
      state.library.busy = "";
      render();
    }
  }

  async function bulkPlay() {
    const items = selectedItems();
    if (!items.length || state.library.busy) return;
    state.library.busy = "play";
    render();
    try {
      const data = await api("/api/media/play-batch", jsonBody({
        media_ids: items.map((item) => item.id),
        label: "Pilihan Library",
      }));
      toast(data.message || `${numberLabel(items.length)} item dikirim ke player`);
    } catch (err) {
      toast(err.message);
    } finally {
      state.library.busy = "";
      render();
    }
  }

  function toggleSelectFiltered() {
    const ids = filteredItems().map((item) => Number(item.id)).filter((id) => id > 0);
    if (!ids.length) return;
    const allSelected = ids.every((id) => state.library.selection.has(id));
    ids.forEach((id) => {
      if (allSelected) state.library.selection.delete(id);
      else state.library.selection.add(id);
    });
    toast(allSelected
      ? `Pilihan ${numberLabel(ids.length)} item dibersihkan`
      : `${numberLabel(ids.length)} item pada hasil filter dipilih`);
    render();
  }

  function toggleSelectPage() {
    const ids = state.library.pageIds || [];
    if (!ids.length) return;
    const allSelected = ids.every((id) => state.library.selection.has(id));
    ids.forEach((id) => {
      if (allSelected) state.library.selection.delete(id);
      else state.library.selection.add(id);
    });
    render();
  }

  function bulkBar() {
    const busy = Boolean(state.library.busy);
    const count = state.library.selection.size;
    const playlistOptions = [["", "Pilih playlist tujuan..."], ...state.playlists.map((pl) => [String(pl.id), pl.name || "Tanpa Nama"])];
    const nameInput = el("input", {
      class: "v6-input", type: "text", placeholder: "Nama playlist baru",
      value: state.library.newPlaylistName || "",
      "aria-label": "Nama playlist baru",
      oninput: (e) => { state.library.newPlaylistName = e.target.value; },
    });
    return el("div", { class: "v6-bulkbar" + (count ? "" : " is-empty"), id: "v6-bulkbar" },
      el("div", { class: "v6-bulkbar__head" },
        el("strong", { id: "v6-bulk-count", text: `${numberLabel(count)} dipilih` }),
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Pilih semua di halaman", disabled: busy, onclick: toggleSelectPage }),
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Pilih semua hasil filter", disabled: busy, onclick: toggleSelectFiltered }),
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Bersihkan", disabled: busy || !count, onclick: () => { state.library.selection.clear(); render(); } })
      ),
      el("div", { class: "v6-bulkbar__actions" },
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Putar terpilih", disabled: busy || !count, onclick: bulkPlay }),
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Tandai ditonton", disabled: busy || !count, onclick: () => bulkSetWatched(1) }),
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Tandai belum ditonton", disabled: busy || !count, onclick: () => bulkSetWatched(0) }),
        el("div", { class: "v6-inline" },
          selectInput(playlistOptions, state.library.playlistTarget, (v) => { state.library.playlistTarget = v; }, "Playlist tujuan"),
          el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Tambahkan", disabled: busy || !count, onclick: bulkAddToPlaylist })
        ),
        el("div", { class: "v6-inline" },
          nameInput,
          el("button", { class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Buat playlist", disabled: busy || !count, onclick: bulkCreatePlaylist })
        )
      )
    );
  }

  function libraryFilterBar() {
    const f = state.library.filters;
    const update = (patch) => {
      Object.assign(f, patch);
      state.page = 1;
      state.library.selection.clear();
      render();
    };
    return el("div", { class: "v6-filters" },
      filterField("Urutkan", selectInput([
        ["newest", "Terbaru"], ["oldest", "Terlama"], ["title", "Judul A-Z"],
        ["rating", "Rating bintang"], ["rated", "Rating metadata"], ["runtime", "Durasi terpanjang"],
        ["year", "Tahun"], ["size", "Ukuran terbesar"],
        ["progress", "Progres menonton"],
      ], state.library.sort, (v) => { state.library.sort = v; state.page = 1; render(); }, "Urutkan katalog")),
      filterField("Sumber", selectInput([
        ["all", "Semua sumber"], ["cloud", "TorBox Cloud"], ["local", "Lokal"],
      ], f.source, (v) => update({ source: v }), "Filter sumber")),
      filterField("Kualitas", selectInput([
        ["all", "Semua kualitas"], ["2160", "4K / 2160p"], ["1440", "1440p"],
        ["1080", "1080p"], ["720", "720p"], ["sd", "SD (≤576p)"], ["unknown", "Tanpa info"],
      ], f.quality, (v) => update({ quality: v }), "Filter kualitas")),
      filterField("Status tonton", selectInput([
        ["all", "Semua"], ["unwatched", "Belum ditonton"], ["watched", "Sudah ditonton"],
      ], f.watched, (v) => update({ watched: v }), "Filter status tonton")),
      filterField("Subtitle", selectInput([
        ["all", "Semua"], ["has", "Ada subtitle"], ["none", "Tanpa subtitle"],
      ], f.sub, (v) => update({ sub: v }), "Filter subtitle")),
      filterField("Kualitas subtitle", selectInput([
        ["all", "Semua"], ["healthy", "Sehat"], ["warning", "Perlu dicek"],
        ["invalid", "Bermasalah"], ["not_applicable", "Embedded"],
        ["not_available", "Belum diaudit"],
      ], f.subq, (v) => update({ subq: v }), "Filter kualitas subtitle")),
      filterField("Metadata", selectInput([
        ["all", "Semua"], ["has", "Sudah ada"], ["none", "Belum ada"],
      ], f.meta, (v) => update({ meta: v }), "Filter metadata")),
      filterField("Cover", selectInput([
        ["all", "Semua"], ["has", "Ada cover"], ["missing", "Tanpa cover"],
      ], f.poster, (v) => update({ poster: v }), "Filter cover")),
      filterField("Klasifikasi", selectInput([
        ["all", "Semua"], ["classified", "Terklasifikasi"], ["needs_review", "Perlu tinjauan"],
        ["manual", "Manual"], ["pending", "Belum tercatat"],
      ], f.review, (v) => update({ review: v }), "Filter klasifikasi")),
      filterField("Playlist", selectInput([
        ["all", "Semua item"], ["unassigned", "Belum di playlist"], ["assigned", "Sudah di playlist"],
      ], f.scope, (v) => update({ scope: v }), "Filter playlist"))
    );
  }

  async function loadSubtitleAuditResults() {
    const audit = state.library.audit;
    try {
      const data = await api("/api/subtitle-quality/audit-visible/results");
      const results = Array.isArray(data.results) ? data.results : [];
      const byId = {};
      results.forEach((result) => { byId[Number(result.media_id)] = result; });
      audit.results = results;
      audit.byId = byId;
      audit.summary = data.summary || null;
      audit.error = "";
      audit.busy = false;
      if (state.view === "library") render();
    } catch (err) {
      audit.error = err.message;
      audit.busy = false;
      if (state.view === "library") render();
    }
  }

  async function startSubtitleAudit() {
    const audit = state.library.audit;
    if (audit.busy) return;
    if (state.task && state.task.running) {
      toast("Tugas lain masih berjalan. Tunggu sampai selesai.");
      return;
    }
    const ids = filteredItems().slice(0, 500).map((item) => Number(item.id)).filter((id) => id > 0);
    if (!ids.length) {
      toast("Tidak ada item yang terlihat untuk diaudit.");
      return;
    }
    audit.busy = true;
    audit.error = "";
    render();
    try {
      const data = await api("/api/subtitle-quality/audit-visible", jsonBody({ media_ids: ids }));
      adoptTask(data, "Audit subtitle terlihat");
      toast(`${numberLabel(ids.length)} item masuk antrean audit subtitle.`);
    } catch (err) {
      audit.busy = false;
      toast(err.message);
      render();
    }
  }

  function subtitleAuditPanel() {
    const audit = state.library.audit;
    if (audit.error) {
      return el("p", { class: "v6-panel__note", text: `Audit subtitle gagal dimuat: ${audit.error}` });
    }
    if (!audit.summary) return null;
    const counts = audit.summary.counts || {};
    const flagged = audit.results
      .filter((result) => result.status === "warning" || result.status === "invalid")
      .slice(0, 12);
    const body = [
      el("p", {
        class: "v6-panel__note",
        text: `Audit: ${numberLabel(audit.summary.audited || 0)} media · ${numberLabel(counts.healthy || 0)} sehat · ${numberLabel(counts.warning || 0)} perlu dicek · ${numberLabel(counts.invalid || 0)} bermasalah · ${numberLabel(counts.not_applicable || 0)} embedded · ${numberLabel(counts.not_available || 0)} tanpa track.`,
      }),
      el("p", {
        class: "v6-panel__note",
        text: `Flag DB: ${numberLabel(audit.summary.db_has_subtitle_count || 0)} · media dengan track terverifikasi: ${numberLabel(audit.summary.verified_track_media_count || 0)} · selisih: ${numberLabel(audit.summary.db_flag_without_verified_tracks || 0)} flag-only, ${numberLabel(audit.summary.verified_tracks_without_db_flag || 0)} track-only.`,
      }),
    ];
    if (flagged.length) {
      body.push(el("div", { class: "v6-rowlist" }, ...flagged.map((result) => {
        const tracks = Array.isArray(result.tracks) ? result.tracks : [];
        const detail = tracks.map((track) => `${String(track.language || "?").toUpperCase()}: ${AUDIT_STATUS_LABEL[track.status] || track.status || "-"}`).join(" · ") || "Tidak ada track";
        return row(
          result.title || `Media ${result.media_id}`,
          detail,
          el("span", { class: "v6-panel__note", text: AUDIT_STATUS_LABEL[result.status] || result.status || "-" })
        );
      })));
    }
    return panel("Audit subtitle terlihat", [], el("div", null, ...body), `${numberLabel(audit.summary.audited || 0)} media`);
  }

  function renderLibrary(host) {
    if (state.bootLoading && !state.items.length) {
      host.append(skeletonGrid(12, false));
      return;
    }
    if (!state.items.length && state.bootError) {
      host.append(emptyState(
        "Katalog gagal dimuat",
        state.bootError,
        [el("button", {
          class: "v6-btn v6-btn--primary", type: "button", text: "Coba lagi",
          onclick: async (e) => {
            const btn = e.currentTarget;
            btn.disabled = true;
            state.bootLoading = true;
            render();
            await refreshBootstrap(true);
            state.bootLoading = false;
            render();
          },
        })]
      ));
      return;
    }
    const chips = el("div", { class: "v6-chips" });
    for (const [k, label] of Object.entries(CAT_LABELS)) {
      chips.append(el("button", {
        class: "v6-chip" + (state.cat === k ? " is-active" : ""),
        type: "button", text: label,
        onclick: () => { state.cat = k; state.page = 1; state.library.selection.clear(); render(); },
      }));
    }
    const knownIds = new Set(state.items.map((item) => Number(item.id)));
    for (const id of Array.from(state.library.selection)) {
      if (!knownIds.has(id)) state.library.selection.delete(id);
    }

    const t = catalogTotals();
    const total = t.total;
    const withMeta = t.hasMeta;
    const withSub = t.hasSub;
    const movieCount = t.movie;
    const seriesCount = t.series;
    const adultCount = t.adult;
    const indoCount = t.indo;
    const watchedCount = t.watched;
    const uncategorizedCount = t.uncategorized;
    host.append(el("div", { class: "v6-stat-grid" },
      statTile(numberLabel(total), "Total katalog", `${numberLabel(movieCount)} film · ${numberLabel(seriesCount)} serial`),
      statTile(numberLabel(withMeta), "Metadata lengkap", `${numberLabel(Math.max(0, total - withMeta))} belum`),
      statTile(numberLabel(withSub), "Subtitle siap", `${Math.round(pct(withSub, Math.max(1, total)))}% katalog`),
      statTile(numberLabel(adultCount), "JAV & Adult", `${numberLabel(indoCount)} Indonesia`),
      statTile(numberLabel(watchedCount), "Sudah ditonton", `${numberLabel(Math.max(0, total - watchedCount))} belum`),
      statTile(numberLabel(uncategorizedCount), "Belum terkategori", "Perlu klasifikasi ulang")
    ));

    const list = filteredItems();
    const start = (state.page - 1) * PAGE_SIZE;
    const pageItems = list.slice(start, start + PAGE_SIZE);
    state.library.pageIds = pageItems.map((item) => Number(item.id));

    // Header count: when filters narrow the loaded rows, show that count (it is
    // an exact client-side filter). With no extra filters active and only part
    // of the catalog loaded, show the server total so the header never reads
    // smaller than the library actually is.
    const filteredHeaderCount = state.catalogHasMore && !hasActiveLibraryFilters()
      ? state.catalogTotal
      : list.length;

    appendAll(host,
      el("div", { class: "v6-section-head" },
        el("h2", { class: "v6-section-title", text: `Katalog (${numberLabel(filteredHeaderCount)})` }),
        state.catalogHasMore
          ? el("span", {
              class: "v6-panel__note",
              text: `${numberLabel(state.items.length)} dari ${numberLabel(state.catalogTotal)} item dimuat`,
            })
          : null,
        state.q ? el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Hapus pencarian", onclick: () => { state.q = ""; const input = document.getElementById("v6-search-input"); if (input) input.value = ""; state.page = 1; render(); } }) : null,
        el("button", {
          class: "v6-btn v6-btn--sm" + (state.library.selectMode ? " v6-btn--primary" : ""),
          type: "button",
          text: state.library.selectMode ? "Selesai pilih" : "Pilih item",
          onclick: () => {
            state.library.selectMode = !state.library.selectMode;
            if (!state.library.selectMode) state.library.selection.clear();
            render();
          },
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button",
          text: state.library.audit.busy ? "Mengaudit..." : "Audit subtitle",
          disabled: state.library.audit.busy,
          onclick: () => startSubtitleAudit(),
        })
      ),
      chips,
      libraryFilterBar(),
      subtitleAuditPanel(),
      state.library.selectMode ? bulkBar() : null,
      pageItems.length
        ? el("div", { class: "v6-grid" }, ...pageItems.map((item) => mediaCard(item, state.library.selectMode)))
        : emptyState("Tidak ada item yang cocok", "Ubah kata kunci atau kombinasi filter."),
      list.length ? el("div") : null
    );
    if (list.length) renderPagination(host, list.length);
    if (state.catalogHasMore) {
      host.append(el("div", { class: "v6-load-more" },
        el("button", {
          class: "v6-btn", type: "button",
          text: state.catalogLoading ? "Memuat..." : `Muat lebih banyak (${numberLabel(state.catalogTotal - state.items.length)} item)`,
          disabled: state.catalogLoading,
          onclick: () => loadMoreCatalog(),
        })
      ));
    }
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
          onclick: async (e) => {
            const btn = e.currentTarget;
            btn.disabled = true;
            try {
              const res = await api(`/api/playlists/${Number(select.value)}/items`, jsonBody({ media_ids: [item.id] }));
              adoptTask(res, "Menambah item ke playlist");
              await refreshBootstrap(false);
              toast("Item ditambahkan ke playlist");
              modal.close();
            } catch (err) { toast(err.message); btn.disabled = false; }
          },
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

  async function connectTrakt() {
    try {
      const data = await api("/api/trakt/device/start", jsonBody({}));
      if (data && data.authorize_url) {
        window.open(data.authorize_url, "_blank", "noopener");
        toast("Selesaikan izin di halaman Trakt, lalu kembali ke tab ini.");
      }
    } catch (err) {
      toast(err.message);
    }
  }

  async function disconnectTrakt() {
    if (!await confirmDialog({
      title: "Putuskan Trakt",
      message: "Putuskan koneksi Trakt? Token akan dihapus dari server.",
      confirmLabel: "Putuskan",
    })) return;
    try {
      await api("/api/trakt/disconnect", jsonBody({}));
      state.trakt.items = [];
      state.trakt.loadedTab = "";
      state.trakt.cache = { recommended: null, watchlist: null, liked: null };
      state.trakt.listItems = [];
      state.trakt.listSlug = "";
      await loadTraktStatus();
      toast("Koneksi Trakt diputuskan.");
      render();
    } catch (err) {
      toast(err.message);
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

  async function loadTraktList(user, slug) {
    const t = state.trakt;
    t.listUser = user;
    t.listSlug = slug;
    t.listItems = [];
    t.listError = "";
    t.listLoading = true;
    render();
    try {
      const qs = new URLSearchParams({ user, slug, limit: "100" });
      const data = await api(`/api/trakt/list?${qs.toString()}`);
      t.listItems = Array.isArray(data.results) ? data.results : [];
    } catch (err) {
      t.listError = err.message;
    } finally {
      t.listLoading = false;
      render();
    }
  }

  function traktCardNode(item) {
    const media = el("div", { class: "v6-card__media" },
      el("div", { class: "v6-card__fallback", text: initials(item.title) })
    );
    if (item.poster_url) {
      const img = el("img", { src: item.poster_url, alt: "", referrerpolicy: "no-referrer", loading: "lazy", decoding: "async" });
      img.addEventListener("error", () => img.remove());
      media.append(img);
    }
    media.append(el("div", { class: "v6-card__badges" },
      el("span", { class: "v6-badge", text: item.media_type === "tv" ? "Serial" : "Film" }),
      Number(item.rating) > 0 ? el("span", { class: "v6-badge", text: `★ ${Number(item.rating).toFixed(1)}` }) : null,
      discoveryBadgeNode({ ...item, category: item.category || "general_movie" })
    ));
    return el("article", {
      class: "v6-card",
      tabindex: "0",
      onclick: () => openDiscoverDetail({ ...item, category: item.category || "general_movie" }),
      onkeydown: (e) => { if (e.key === "Enter") openDiscoverDetail({ ...item, category: item.category || "general_movie" }); },
    },
      media,
      el("div", { class: "v6-card__body" },
        el("h3", { class: "v6-card__title", text: item.title }),
        el("div", { class: "v6-card__sub" },
          el("span", { text: item.year ? String(item.year) : "" }),
          item.genres && item.genres.length ? el("span", { text: item.genres.slice(0, 2).join(", ") }) : null
        )
      )
    );
  }

  function traktListCardNode(list) {
    return el("article", {
      class: "v6-card v6-card--list",
      tabindex: "0",
      onclick: () => loadTraktList(list.user, list.slug),
      onkeydown: (e) => { if (e.key === "Enter") loadTraktList(list.user, list.slug); },
    },
      el("div", { class: "v6-card__body" },
        el("h3", { class: "v6-card__title", text: list.name }),
        el("div", { class: "v6-card__sub" },
          el("span", { text: list.user ? `@${list.user}` : "" }),
          list.item_count != null ? el("span", { text: `${numberLabel(list.item_count)} item` }) : null
        ),
        list.description ? el("p", { class: "v6-panel__note", text: list.description }) : null
      )
    );
  }

  /* Trakt rendering migrated to views/trakt-entry.js. */
  function renderTrakt(host) {
    return renderTraktView(host, traktContext());
  }

  /* ------------------------------- Discovery ------------------------------ */

  async function loadDiscover(reset) {
    const d = state.discover;
    if (d.loading) return;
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
      const rows = Array.isArray(data.results) ? data.results : [];
      d.items = reset ? rows : d.items.concat(rows);
      d.hasMore = Boolean(data.has_more);
      d.loaded = true;
      d.offset = d.items.length;
    } catch (err) {
      d.error = err.message;
      if (reset) d.items = [];
      d.loaded = true;
    } finally {
      d.loading = false;
      render();
    }
  }

  function providerStatusNote(states) {
    if (!Array.isArray(states) || !states.length) return null;
    const parts = states.map((entry) => {
      const status = String(entry.status || "");
      const label = status === "results"
        ? `ada hasil (${numberLabel(entry.count || 0)})`
        : status === "no_results"
          ? "tidak ada hasil"
          : status === "cooldown"
            ? `jeda (${numberLabel(entry.cooldown_seconds || 0)}d)`
            : status === "incomplete_config"
              ? "atur URL dan API key"
              : status === "unavailable_requires_pro"
                ? "khusus TorBox Pro"
                : entry.http_status === 401 || entry.http_status === 403
                  ? `key ditolak (HTTP ${entry.http_status})`
                  : `gangguan${entry.http_status ? ` HTTP ${entry.http_status}` : ""}`;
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
        onclick: async (e) => {
          const btn = e.currentTarget;
          btn.disabled = true;
          try {
            await api("/api/torbox/add-cached", jsonBody({
              ...release,
              series_title: SERIES_CATEGORIES.has(category) ? (item.series_title || item.title) : "",
              category,
              season,
              episode: Number(release.episode) || episode || null,
              poster_url: item.poster_source || item.poster_url || "",
              metadata,
              cache_mode: release.cached ? "cached" : "uncached",
              delete_remote_on_replace: true,
              replace_media_id: replaceMediaId,
            }));
            toast(replaceMediaId
              ? "Upgrade kualitas dikirim ke TorBox. Versi lama dihapus setelah import selesai."
              : "Dikirim ke TorBox Cloud. Auto-import ke Library berjalan.");
            modal.close();
          } catch (err) {
            toast(err.message);
          } finally {
            btn.disabled = false;
          }
        },
      })
    );
  }

  async function runReleaseSearch(item, opts, host, note, modal) {
    const category = opts.category || state.discover.cat;
    const season = Number(opts.season) || 1;
    const episode = opts.episode != null && opts.episode !== "" ? Number(opts.episode) : null;
    const query = opts.query || item.search_query || item.series_title || item.title || "";
    host.replaceChildren(el("p", {
      class: "v6-panel__note",
      text: "Mencari rilis di indexer dan memeriksa cache TorBox...",
    }));
    if (note) note.textContent = "Pemeriksaan cache sedang berjalan.";
    try {
      const data = await api("/api/discover/search-cache", {
        ...jsonBody({
        query,
        category,
        tmdb_id: item.tmdb_id || null,
        imdb_id: item.imdb_id || null,
        year: item.year || null,
        season: SERIES_CATEGORIES.has(category) ? season : null,
        episode: SERIES_CATEGORIES.has(category) ? episode : null,
        }),
        signal: opts.signal || undefined,
        timeout: 0,
        retry: false,
      });
      const rows = Array.isArray(data.results) ? data.results : [];
      const statusNote = providerStatusNote(data.provider_status);
      const notices = (data.provider_notices || []).map((message) => el("p", { class: "v6-panel__note", text: message }));
      if (!rows.length) {
        const providerErrors = Array.isArray(data.provider_errors) ? data.provider_errors : [];
        host.replaceChildren(
          el("p", {
            class: "v6-panel__empty",
            text: providerErrors.length
              ? `Belum ada rilis. Sebagian sumber tidak merespons: ${providerErrors.map((entry) => entry.provider).filter(Boolean).join(", ")}.`
              : "Tidak ada rilis terkait dari indexer yang tersedia saat ini.",
          }),
          ...(statusNote ? [statusNote] : []),
          ...notices
        );
        if (note) note.textContent = "Tidak ada rilis untuk kombinasi judul/season/episode ini.";
        return;
      }
      const summary = el("p", {
        class: "v6-panel__note",
        text: `${numberLabel(data.cached_count || 0)} cached / ${numberLabel(rows.length)} rilis ditemukan${rows.some((release) => release.cached == null) ? " · sebagian status cache tidak diketahui" : ""}.`,
      });
      const cacheNotice = data.cache_check_ok === false
        ? el("p", { class: "v6-panel__note", text: "Status cache TorBox tidak dapat diverifikasi; pilihan akan dikirim sebagai uncached." })
        : null;
      host.replaceChildren(
        summary,
        ...(statusNote ? [statusNote] : []),
        ...notices,
        ...(cacheNotice ? [cacheNotice] : []),
         ...groupedSourceNodes(rows.slice(0, 30), (release) => releaseRowNode(
           release, item, { ...opts, category, season, episode }, modal
         ))
      );
      if (note) note.textContent = "Pilih rilis CACHED untuk impor instan, atau UNCACHED untuk unduh di TorBox lebih dulu.";
    } catch (err) {
      if (err && (err.cancelled || err.name === "AbortError")) {
        host.replaceChildren(el("p", { class: "v6-panel__note", text: "Pencarian dibatalkan." }));
        if (note) note.textContent = "Pencarian dibatalkan.";
        return;
      }
      host.replaceChildren(el("p", { class: "v6-panel__empty", text: `Gagal mencari rilis: ${err.message}` }));
      if (note) note.textContent = "Pencarian rilis gagal. Coba lagi.";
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

    const poster = el("div", { class: "v6-detail__poster", style: "aspect-ratio:2/3" },
      el("div", { class: "v6-card__fallback", text: initials(item.title), "aria-hidden": "true" })
    );
    if (item.poster_url) {
      const img = el("img", { src: item.poster_url, alt: "", referrerpolicy: "no-referrer", loading: "lazy", decoding: "async" });
      img.addEventListener("error", () => img.remove());
      poster.append(img);
    }

    const badges = el("div", { class: "v6-tagrow" },
      el("span", { class: "v6-tag", text: CAT_LABELS[category] || "Media" }),
      item.year ? el("span", { class: "v6-tag", text: String(item.year) }) : null,
      Number(item.rating) > 0 ? el("span", { class: "v6-tag", text: `★ ${Number(item.rating).toFixed(1)}` }) : null,
      item.episodes ? el("span", { class: "v6-tag", text: `${numberLabel(item.episodes)} episode` }) : null,
      discoveryBadgeNode(item)
    );

    const searchHost = el("div", { class: "v6-tool__result" });
    const note = el("p", { class: "v6-panel__note", text: "Rilis CACHED siap instan. UNCACHED tetap bisa dikirim, tetapi TorBox mengunduh lebih dulu sebelum impor ke Library." });
    let searchController = null;
    const cancelButton = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Batal",
      hidden: true,
      onclick: () => {
        if (searchController) searchController.abort();
      },
    });
    const searchButton = el("button", {
      class: "v6-btn v6-btn--primary", type: "button", text: "Cari rilis",
      onclick: async (e) => {
        const btn = e.currentTarget;
         btn.disabled = true;
         searchController = new AbortController();
         cancelButton.hidden = false;
         try {
          await runReleaseSearch(item, {
            category,
            season: isSeries ? Number(seasonInput.value) || 1 : 1,
             episode: isSeries && episodeInput.value ? Number(episodeInput.value) : null,
             signal: searchController.signal,
           }, searchHost, note, modal);
         } finally {
           btn.disabled = false;
           cancelButton.hidden = true;
           searchController = null;
         }
      },
    });

    const body = el("div", { class: "v6-detail" },
      el("div", { class: "v6-detail__head" },
        poster,
        el("div", { class: "v6-detail__info" },
          el("p", { style: "font-size:13.5px;line-height:1.55;color:#cbd5e1;margin:0", text: item.overview || item.plot || "Belum ada sinopsis dari sumber katalog." }),
          badges,
          isSeries ? el("div", { class: "v6-inline" },
            settingsField("Season", seasonInput),
            settingsField("Episode", episodeInput)
          ) : null,
           el("div", { class: "v6-inline" }, searchButton, cancelButton)
        )
      ),
      el("div", { class: "v6-tool" },
        el("h3", { class: "v6-tool__title", text: "Kirim ke TorBox Cloud" }),
        searchHost,
        note
      )
    );
    const modal = openModal(item.title || "Tanpa judul", body);
  }

  function renderDiscover(host) {
    const d = state.discover;
    const tabs = el("div", { class: "v6-chips", role: "tablist", "aria-label": "Sumber Discovery" });
    [["mainstream", "Film & Serial"], ["movies", "Film Kurasi"], ["adult", "English Adult 18+"], ["feeds", "Discovery Feeds 18+"], ["finder", "Adults Media Finder"], ["indo", "Smart Indo Finder"]].forEach(([key, label]) => {
      const active = d.tab === key;
      tabs.append(el("button", {
        class: "v6-chip" + (active ? " is-active" : ""),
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
    if (d.tab === "indo") {
      renderIndoFinder(host);
      return;
    }
    renderMainstreamDiscover(host);
  }

  function switchDiscoverTab(tab) {
    const d = state.discover;
    if (d.tab === tab) return;
    d.tab = ["adult", "feeds", "movies", "finder", "indo"].includes(tab) ? tab : "mainstream";
    render();
    if (d.tab === "mainstream") return;
    if (d.tab === "movies") {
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
    if (!a.loaded && !a.loading && !a.providersLoading) ensureAdultDiscover(false);
  }

  function renderMainstreamDiscover(host) {
    const d = state.discover;
    if (!d.loaded && !d.loading) { loadDiscover(true); return; }

    const cats = [["general_movie", "Film"], ["tv_show", "Serial TV"], ["anime", "Anime"], ["donghua", "Donghua"]];
    const feeds = [["trending", "Trending"], ["popular", "Popular"], ["top_rated", "Rating Tertinggi"]];
    const catBar = el("div", { class: "v6-chips" });
    cats.forEach(([k, lbl]) => catBar.append(el("button", {
      class: "v6-chip" + (d.cat === k ? " is-active" : ""), type: "button", text: lbl,
      onclick: () => { d.cat = k; loadDiscover(true); },
    })));
    const feedBar = el("div", { class: "v6-chips" });
    feeds.forEach(([k, lbl]) => feedBar.append(el("button", {
      class: "v6-chip" + (d.feed === k && !d.q ? " is-active" : ""), type: "button", text: lbl,
      onclick: () => { d.feed = k; d.q = ""; loadDiscover(true); },
    })));

    const qInput = el("input", {
      type: "search", value: d.q, placeholder: "Cari judul di TMDb / AniList...",
      class: "v6-input", style: "flex:1;min-width:220px",
    });
    const searchForm = el("form", {
      style: "display:flex;gap:8px;margin-bottom:18px",
      onsubmit: (e) => { e.preventDefault(); d.q = qInput.value.trim(); recordDiscoverSearch(d.q); loadDiscover(true); },
    }, qInput, el("button", { class: "v6-btn v6-btn--primary", type: "submit", text: "Cari" }));

    const hideBox = el("input", {
      type: "checkbox", checked: d.hideLibrary,
      onchange: (e) => { d.hideLibrary = e.target.checked; render(); },
    });

    const header = el("div", { class: "v6-section-head" },
      el("h2", { class: "v6-section-title", text: "Discovery" }),
      el("label", { class: "v6-toggle-row" }, hideBox, el("span", { text: "Sembunyikan yang sudah di Library" })),
      d.loading ? el("span", { class: "v6-panel__note", text: "Memuat..." }) : null
    );

    host.append(header, catBar, feedBar, searchForm);
    if (d.error) {
      host.append(emptyState("Discovery tidak dapat dimuat", d.error, [
        el("button", { class: "v6-btn", type: "button", text: "Coba lagi", onclick: () => loadDiscover(true) }),
      ]));
      return;
    }
    if (d.loading && !d.items.length) {
      host.append(el("p", { class: "v6-panel__empty", text: "Memuat katalog Discovery..." }));
      return;
    }
    if (!d.items.length) {
      host.append(emptyState("Belum ada hasil", "Coba kata kunci lain atau ganti kategori."));
      return;
    }

    const visible = d.hideLibrary ? d.items.filter((it) => !discoveryInLibrary(it)) : d.items;
    host.append(el("p", {
      class: "v6-panel__note",
      text: d.hideLibrary
        ? `${numberLabel(visible.length)} dari ${numberLabel(d.items.length)} judul ditampilkan (yang sudah ada di Library disembunyikan).`
        : `${numberLabel(visible.length)} judul ditampilkan.`,
    }));
    if (!visible.length) {
      host.append(emptyState(
        "Semua judul sudah ada di Library",
        "Matikan filter atau muat lebih banyak untuk melihat kandidat baru.",
        [el("button", { class: "v6-btn", type: "button", text: "Muat lebih banyak", disabled: d.loading, onclick: () => loadDiscover(false) })]
      ));
    } else {
      const grid = el("div", { class: "v6-grid" });
      visible.forEach((it) => {
        const media = el("div", { class: "v6-card__media" },
          it.poster_url
            ? el("img", { src: it.poster_url, alt: "", loading: "lazy", decoding: "async" })
            : el("div", { class: "v6-card__fallback", text: initials(it.title) })
        );
        media.append(el("div", { class: "v6-card__badges" },
          el("span", { class: "v6-badge", text: CAT_LABELS[it.category] || "Media" }),
          it.rating ? el("span", { class: "v6-badge", text: `★ ${it.rating}` }) : null,
          discoveryBadgeNode(it)
        ));
        grid.append(el("article", {
          class: "v6-card",
          onclick: () => openDiscoverDetail(it),
        },
          media,
          el("div", { class: "v6-card__body" },
            el("h3", { class: "v6-card__title", text: it.title }),
            el("div", { class: "v6-card__sub" },
              el("span", { text: it.year ? String(it.year) : "" }),
              el("span", { text: it.episodes ? `${it.episodes} eps` : "" })
            )
          )
        ));
      });
      host.append(grid);
    }
    if (d.hasMore) {
      host.append(el("div", { class: "v6-pagination" },
        el("button", {
          class: "v6-btn", type: "button", text: d.loading ? "Memuat..." : "Muat lebih banyak",
          disabled: d.loading,
          onclick: () => loadDiscover(false),
        })
      ));
    }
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
    if (state.discover.tab === "feeds") {
      ensureFeeds(true);
      return;
    }
    if (state.discover.tab === "finder") ensureFinder(true);
    else if (state.discover.tab === "indo") ensureIndoFinder(true);
    else ensureAdultDiscover(true);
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
      a.items = freeSource && a.mode !== "size" ? combined : sortAdultItemsBySize(combined);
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

    const providerSelect = selectInput(providerOptions, a.provider, (value) => {
      a.provider = value;
      const modes = adultProviderModes(value);
      const modeIds = modes.map((m) => m.id);
      if (!modeIds.includes(a.mode)) a.mode = modeIds[0] || "popular";
      if (value === "free_nzb" || value === "free_torrent") a.mode = value === "free_nzb" ? "newest" : "popular";
      a.loadedKey = "";
      loadAdultFeed(true);
    }, "Sumber katalog adult");

    const adultQuery = el("input", {
      class: "v6-input", type: "search", value: a.q,
      placeholder: a.provider === "free_nzb"
        ? "Cari rilis NZB..."
        : a.provider === "free_torrent"
          ? "Cari torrent English Adult..."
          : "Cari judul di sumber adult...",
      "aria-label": "Cari di katalog English Adult",
    });
    adultQuery.addEventListener("input", () => { a.q = adultQuery.value; });
    adultQuery.addEventListener("keydown", (event) => {
      if (event.key !== "Enter") return;
      event.preventDefault();
      runAdultSearch();
    });

    const searchRow = el("div", { class: "v6-inline", style: "flex:1 1 320px" },
      adultQuery,
      el("button", { class: "v6-btn v6-btn--primary", type: "button", text: "Cari", onclick: () => runAdultSearch() }),
      a.q
        ? el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Reset",
          onclick: () => { a.q = ""; a.loadedKey = ""; loadAdultFeed(true); },
        })
        : null
    );

    const controls = el("div", { class: "v6-inline", style: "margin-bottom:14px;align-items:flex-end" },
      el("div", { style: "flex:0 1 260px" }, filterField("Sumber", providerSelect)),
      searchRow
    );

    const modeNode = a.provider === "free_torrent"
      ? el("p", { class: "v6-panel__note", text: "Hasil torrent diurutkan menurut seeds lalu rasio seeds/leechers." })
      : (() => {
        const modes = adultProviderModes(a.provider);
        const row = el("div", { class: "v6-chips" });
        modes.forEach((mode) => {
          row.append(el("button", {
            class: "v6-chip" + (a.mode === mode.id ? " is-active" : ""),
            type: "button", text: mode.label,
            onclick: () => {
              a.mode = mode.id;
              if (a.provider !== "free_nzb") a.q = "";
              a.loadedKey = "";
              loadAdultFeed(true);
            },
          }));
        });
        return row;
      })();

    const manual = a.providers.filter((p) => p.manual);
    const manualRow = manual.length
      ? el("div", { class: "v6-inline", style: "margin-bottom:14px" },
        el("span", { class: "v6-panel__note", text: "Sumber yang memblokir otomatis:" }),
        ...manual.map((p) => el("button", {
          class: "v6-btn v6-btn--sm", type: "button",
          text: `Tempel link ${p.label || p.id}`,
          onclick: () => openAdultManualLink(p),
        }))
      )
      : null;

    appendAll(host, controls, modeNode, manualRow);
    host.append(el("div", { class: "v6-inline", style: "justify-content:flex-end;margin-bottom:10px" },
      adultGateExitButton()
    ));
    appendAll(host, adultHealthPanel(a));
    if (a.warnings.length) {
      host.append(el("div", { style: "display:grid;gap:6px;margin-bottom:14px" },
        ...a.warnings.slice(0, 10).map((warn) => el("p", {
          class: "v6-panel__note", text: warn && warn.message ? warn.message : String(warn),
        }))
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

    const grid = el("div", { class: "v6-grid" });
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

  function adultWebdlBadge(item) {
    const status = String(item.webdl || "").toLowerCase();
    if (status === "ok") {
      return el("span", {
        class: "v6-badge v6-badge--ok", text: "WebDL",
        title: item.webdl_note || "Didukung TorBox WebDL.",
      });
    }
    if (status === "conditional") {
      return el("span", {
        class: "v6-badge v6-badge--warn", text: "WebDL?",
        title: item.webdl_note || "Dukungan TorBox WebDL belum pasti.",
      });
    }
    if (status === "unsupported") {
      return el("span", {
        class: "v6-badge", text: "Tanpa WebDL",
        title: item.webdl_note || "Belum didukung TorBox WebDL.",
      });
    }
    return null;
  }

  function adultCard(item) {
    const title = item.title || "Tanpa judul";
    const thumb = proxiedImage(item.thumb || item.poster_url || "");
    const media = el("div", { class: "v6-card__media" },
      el("div", { class: "v6-card__fallback", text: initials(title) })
    );
    if (thumb) {
      const img = el("img", {
        src: thumb, alt: "", loading: "lazy", decoding: "async",
        referrerpolicy: "no-referrer",
      });
      img.addEventListener("error", () => img.remove());
      media.append(img);
    }

    const badges = el("div", { class: "v6-card__badges v6-card__badges--adult" });
    badges.append(el("span", { class: "v6-badge", text: item.site_label || item.provider || "Adult" }));
    const webdlBadge = adultWebdlBadge(item);
    if (webdlBadge) badges.append(webdlBadge);
    if (item.kind === "torrent") {
      const sources = (Array.isArray(item.sources) ? item.sources : [item.source]).filter(Boolean).join(" + ");
      badges.append(el("span", { class: "v6-badge", text: sources || "Torrent" }));
    }
    const size = adultFileSize(item);
    if (size) badges.append(el("span", { class: "v6-badge", text: size }));
    const duration = durationLabel(item.duration_sec);
    if (duration) badges.append(el("span", { class: "v6-badge", text: duration }));
    media.append(badges);
    badges.append(libraryStatusNode(item, { baseClass: "v6-badge" }));

    const sub = [];
    if (Number(item.rating) > 0) sub.push(`★ ${Number(item.rating).toFixed(1)}`);
    if (item.views) sub.push(`${numberLabel(item.views)} tayangan`);
    if (item.kind === "torrent") {
      sub.push(`Seeds ${item.seeders == null ? "—" : numberLabel(item.seeders)}`);
      sub.push(`Peers ${item.peers == null ? "—" : numberLabel(item.peers)}`);
      sub.push(`Leech ${item.leechers == null ? "—" : numberLabel(item.leechers)}`);
      if (item.health_ratio != null) sub.push(`Rasio ${item.health_ratio}`);
    }
    if (item.kind === "usenet" && item.published) sub.push(item.published);

    const open = () => {
      if (item.kind === "usenet") openAdultNzbItem(item);
      else if (item.kind === "torrent") openAdultTorrentItem(item);
      else openAdultProviderDetail(item);
    };
    const webdl = String(item.webdl || (item.webdl_supported ? "ok" : "")).toLowerCase();
    const canSend = item.page_url && (webdl === "ok" || webdl === "conditional");
    const releaseLink = item.page_url ? el("a", {
      class: "v6-btn v6-btn--sm",
      href: item.page_url,
      target: "_blank",
      rel: "noopener noreferrer",
      text: "Halaman rilis",
      onclick: (event) => event.stopPropagation(),
      onkeydown: (event) => event.stopPropagation(),
    }) : null;
    const send = async (event) => {
      event.stopPropagation();
      if (!canSend) return;
      try {
        const endpoint = item.source_kind === "indo_site"
          ? "/api/adult/link/webdl"
          : "/api/adult/webdl";
        const body = item.source_kind === "indo_site"
          ? jsonBody({ url: item.page_url, title, category: "indo" })
          : jsonBody({ url: item.page_url, title });
        const data = await api(endpoint, body);
        if (data && data.message) toast(data.message);
      } catch (err) {
        toast(err.message || "Gagal mengirim ke TorBox.");
      }
    };
    return el("article", {
      class: "v6-card v6-card--adult v6-card--hover-cover",
      tabindex: "0",
      role: "button",
      "aria-label": `Buka ${title}`,
      title: `Buka ${title}`,
      onclick: open,
      onkeydown: (event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        open();
      },
    },
      media,
      el("div", { class: "v6-card__body" },
        el("h3", { class: "v6-card__title", text: title }),
        sub.length ? el("div", { class: "v6-card__sub" }, el("span", { text: sub.join(" · ") })) : null,
        releaseLink,
        canSend ? el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Send to TorBox",
          onclick: send,
          onkeydown: (event) => event.stopPropagation(),
        }) : null
      )
    );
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
    f.content = ["all", "english_adult", "jav"].includes(value) ? value : "all";
    if (f.siteId) {
      const site = f.sites.find((row) => row.id === f.siteId);
      if (!site || (f.content !== "all" && site.content !== f.content)) f.siteId = "";
    }
    f.items = [];
    f.error = "";
    f.message = "";
    f.manualSites = [];
    f.warnings = [];
    f.siteReport = [];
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
    f.q = "";
    f.items = [];
    f.error = "";
    f.message = "";
    f.manualSites = [];
    f.warnings = [];
    f.siteReport = [];
    f.page = 1;
    f.hasMore = false;
    f.loaded = false;
    f.loadedKey = "";
    loadFinderSearch(true);
  }

  function resetFinder() {
    const f = state.discover.finder;
    f.siteId = "";
    f.q = "";
    f.items = [];
    f.error = "";
    f.message = "";
    f.manualSites = [];
    f.warnings = [];
    f.siteReport = [];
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
    if (!query && !f.siteId) {
      toast("Pilih situs atau masukkan kata kunci.");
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
    if (!query && !f.siteId) {
      f.items = [];
      f.error = "";
      f.message = "";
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
    const key = `${f.siteId}|${f.content}|${f.order}|${smartFlag}|${query}|${page}`;
    if (!force && !append && f.loadedKey === key && f.loaded) {
      render();
      return;
    }
    f.loading = true;
    f.error = "";
    f.page = page;
    render();
    try {
      const params = new URLSearchParams({
        page: String(page),
        per_page: "24",
        order: f.order,
      });
      if (query) params.set("q", query);
      if (f.siteId) params.set("site", f.siteId);
      else if (f.content !== "all") params.set("content", f.content);
      if (smartFlag === "1") params.set("smart", "1");
      const data = await api(`/api/adult/finder/search?${params.toString()}`);
      if (key !== `${f.siteId}|${f.content}|${f.order}|${f.smart && smartAdultFavorites() ? "1" : "0"}|${f.q.trim()}|${page}`) return;
      const rows = Array.isArray(data.items) ? data.items : [];
      f.items = append ? f.items.concat(rows) : rows;
      f.hasMore = Boolean(data.has_more);
      f.configured = data.configured !== false;
      f.smartApplied = Boolean(data.smart_applied);
      f.manualSites = Array.isArray(data.manual_sites) ? data.manual_sites : [];
      f.warnings = Array.isArray(data.warnings) ? data.warnings : [];
      f.siteReport = Array.isArray(data.sites) ? data.sites : [];
      f.message = String(data.message || data.note || "");
      f.loadedKey = key;
      f.loaded = true;
    } catch (err) {
      if (key !== `${f.siteId}|${f.content}|${f.order}|${f.smart && smartAdultFavorites() ? "1" : "0"}|${f.q.trim()}|${page}`) return;
      if (append) f.page = page - 1;
      else f.items = [];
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

  function finderRegistryCard(site, active) {
    const tags = Array.isArray(site.tags) ? site.tags.slice(0, 3) : [];
    const cover = /^https:\/\//i.test(String(site.cover_url || "")) ? site.cover_url : "";
    const media = el("span", { class: "v6-registry-card__media" },
      el("span", { class: "v6-registry-card__initial", text: initials(site.label || "?") })
    );
    if (cover) {
      const img = el("img", {
        src: cover, alt: "", loading: "lazy", decoding: "async",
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
      site.search_ready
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
    });
  }

  function finderCard(item) {
    const title = item.title || "Tanpa judul";
    const posterValue = proxiedImage(item.poster_url || item.background_url || "");
    const media = el("div", { class: "v6-card__media" },
      el("div", { class: "v6-card__fallback", text: initials(title) })
    );
    if (posterValue) {
      const img = el("img", {
        src: posterValue, alt: "", loading: "lazy", decoding: "async",
        referrerpolicy: "no-referrer",
      });
      img.addEventListener("error", () => img.remove());
      media.append(img);
    }
    const badges = el("div", { class: "v6-card__badges v6-card__badges--adult" },
      el("span", { class: "v6-badge", text: item.site || "Adult" }),
      item.external_id ? el("span", { class: "v6-badge", text: item.external_id }) : null,
      item.date ? el("span", { class: "v6-badge", text: item.date }) : null,
      adultWebdlBadge(item)
    );
    media.append(badges);

    const sub = [];
    if (Array.isArray(item.performers) && item.performers.length) {
      sub.push(item.performers.slice(0, 3).join(", "));
    }
    const duration = durationLabel(item.duration_sec);
    if (duration) sub.push(duration);
    if (Number(item.rating) > 0) sub.push(`★ ${Number(item.rating).toFixed(1)}`);

    const open = () => openFinderDetail(item);
    const releaseLink = item.url ? el("a", {
      class: "v6-btn v6-btn--sm",
      href: item.url,
      target: "_blank",
      rel: "noopener noreferrer",
      text: "Halaman rilis",
      onclick: (event) => event.stopPropagation(),
      onkeydown: (event) => event.stopPropagation(),
    }) : null;
    const webdl = String(item.webdl || (item.webdl_supported ? "ok" : "")).toLowerCase();
    const canSend = item.page_url && (webdl === "ok" || webdl === "conditional");
    const send = async (event) => {
      event.stopPropagation();
      if (!canSend) return;
      try {
        const data = await api("/api/adult/webdl", jsonBody({ url: item.page_url, title }));
        if (data && data.message) toast(data.message);
      } catch (err) {
        toast(err.message || "Gagal mengirim ke TorBox.");
      }
    };
    return el("article", {
      class: "v6-card v6-card--adult v6-card--hover-cover",
      tabindex: "0",
      role: "button",
      "aria-label": `Buka metadata ${title}`,
      title: `Buka metadata ${title}`,
      onclick: open,
      onkeydown: (event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        open();
      },
    },
      media,
      el("div", { class: "v6-card__body" },
        el("h3", { class: "v6-card__title", text: title }),
        el("div", { class: "v6-tagrow" }, finderLibraryBadge(item)),
        releaseLink,
        canSend ? el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Send to TorBox",
          onclick: send,
          onkeydown: (event) => event.stopPropagation(),
        }) : null,
        sub.length ? el("div", { class: "v6-card__sub" }, el("span", { text: sub.join(" · ") })) : null
      )
    );
  }

  function finderAvailabilityMeta(row) {
    const parts = [];
    if (Array.isArray(row.sources) && row.sources.length) parts.push(row.sources.join(", "));
    else if (row.indexer_label) parts.push(row.indexer_label);
    if (row.size_bytes) parts.push(formatBytes(row.size_bytes));
    if (row.seeders != null) parts.push(`Seed ${numberLabel(row.seeders)}`);
    if (row.leechers != null) parts.push(`Leech ${numberLabel(row.leechers)}`);
    if (row.published) parts.push(String(row.published).slice(0, 10));
    return parts.join(" · ");
  }

  function finderAvailabilityRow(row, mode, av) {
    const key = `${row.kind}:${row.hash}:${mode}`;
    const sent = av.sent.has(key);
    const sending = av.sending === key;
    const label = sent
      ? "Terkirim"
      : sending
        ? "Mengirim..."
        : row.kind === "usenet"
          ? "Kirim NZB"
          : mode === "cached" ? "Kirim cached" : "Kirim uncached";
    return el("div", { class: "v6-availability__row" },
      el("div", { class: "v6-availability__copy" },
        el("strong", { class: "v6-availability__title", text: row.title || "Sumber" }),
        el("span", { class: "v6-panel__note", text: finderAvailabilityMeta(row) }),
        sourceFactsNode(row, { bytesLabel: formatBytes, numberLabel }),
        sourceLinkNode(row)
      ),
      el("button", {
        class: "v6-btn v6-btn--sm" + (mode === "cached" && !sent ? " v6-btn--primary" : ""),
        type: "button",
        text: label,
        disabled: sent || Boolean(av.sending),
        onclick: () => av.onSend(row, mode),
      })
    );
  }

  function finderAvailabilityGroup(title, note, rows, mode, av) {
    if (!Array.isArray(rows) || !rows.length) return null;
    return el("section", { class: "v6-availability__group" },
      el("div", { class: "v6-availability__group-head" },
        el("h4", { class: "v6-availability__group-title", text: `${title} (${numberLabel(rows.length)})` }),
        note ? el("span", { class: "v6-panel__note", text: note }) : null
      ),
      ...rows.map((row) => finderAvailabilityRow(row, mode, av))
    );
  }

  function finderAvailabilityPanel(av) {
    const box = el("section", { class: "v6-availability" },
      el("div", { class: "v6-section-head" },
        el("h3", { class: "v6-section-title", text: av.label || "Ketersediaan TorBox" }),
        av.data ? el("span", {
          class: "v6-panel__note",
          text: av.data.cache_state && av.data.cache_state.hit
            ? `cache · ${numberLabel(av.data.cache_state.age_seconds || 0)} dtk`
            : `${numberLabel(av.data.elapsed_ms || 0)} ms`,
        }) : null
      )
    );
    if (av.loading) {
      box.append(el("p", {
        class: "v6-panel__note",
        text: "Mencari indexer publik lalu memeriksa status cache TorBox...",
      }));
      return box;
    }
    if (av.error) {
      box.append(
        el("p", { class: "v6-panel__note", text: av.error }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Coba lagi",
          onclick: () => av.onCheck(false),
        })
      );
      return box;
    }
    if (!av.data) {
      box.append(
        el("p", {
          class: "v6-panel__note",
          text: "Cari sumber di indexer torrent/NZB publik dan cek cache TorBox. Metadata dan cover dibaca dari halaman rilis; tidak ada media yang diunduh dari sini.",
        }),
        el("button", {
          class: "v6-btn v6-btn--primary", type: "button",
          text: "Cek ketersediaan TorBox", onclick: () => av.onCheck(false),
        })
      );
      return box;
    }

    const data = av.data;
    const counts = data.counts || {};
    const chips = [
      ["Cached", counts.cached || 0],
      ["Uncached", counts.uncached || 0],
      ...(counts.unknown ? [["Unknown", counts.unknown]] : []),
      ["NZB", counts.nzb || 0],
    ];
    box.append(el("div", { class: "v6-tagrow" },
      ...chips.map(([label, value]) => el("span", {
        class: "v6-tag", text: `${label}: ${numberLabel(value)}`,
      }))
    ));
    const order = Array.isArray(data.recommended_order) ? data.recommended_order : [];
    if (order.length) {
      box.append(el("p", {
        class: "v6-panel__note",
        text: "Urutan rekomendasi sumber: "
          + order
            .slice()
            .sort((a, b) => (a.rank || 0) - (b.rank || 0))
            .map((row) => `${numberLabel(row.rank || 0)}. ${row.label || row.id}`
              + (typeof row.count === "number" ? ` (${numberLabel(row.count)})` : ""))
            .join(" → ")
          + ". Trailer/sampel tidak dihitung sebagai video penuh.",
      }));
    }
    if (data.cache && data.cache.ok === false) {
      box.append(el("p", {
        class: "v6-panel__note",
        text: `Status cache TorBox tidak dapat diverifikasi${data.cache.http_status ? ` (HTTP ${data.cache.http_status})` : ""}. Torrent tetap bisa dikirim sebagai uncached.`,
      }));
    } else if (data.cache && data.cache.checked) {
      box.append(el("p", {
        class: "v6-panel__note",
        text: `${numberLabel(data.cache.cached)} dari ${numberLabel(data.cache.checked)} torrent cocok sudah cached di TorBox.`,
      }));
    }
    if (data.cache_state && data.cache_state.hit) {
      box.append(el("p", {
        class: "v6-panel__note",
        text: `Hasil dari cache lokal (${numberLabel(data.cache_state.age_seconds || 0)} detik). Tekan Periksa ulang untuk status terbaru.`,
      }));
    }
    if (data.message) box.append(el("p", { class: "v6-panel__note", text: data.message }));

    const groups = [
      finderAvailabilityGroup("1 · Cached di TorBox", "Paling cepat: langsung tersedia di akun TorBox.", data.torrents.cached, "cached", av),
      finderAvailabilityGroup("2 · NZB lengkap", "Usenet lewat TorBox; file NZB diambil dari indexer.", data.nzb, "nzb", av),
      finderAvailabilityGroup("3 · Torrent uncached", "TorBox akan mengunduh dari swarm.", data.torrents.uncached, "uncached", av),
      finderAvailabilityGroup("Status cache tidak diketahui", "Kirim sebagai uncached bila ingin tetap mencoba.", data.torrents.unknown, "uncached", av),
    ].filter(Boolean);
    if (groups.length) box.append(...groups);
    else {
      box.append(el("p", {
        class: "v6-panel__note",
        text: "Tidak ada sumber yang cocok di indexer publik. Coba periksa ulang beberapa saat lagi.",
      }));
    }
    box.append(el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Periksa ulang",
      disabled: Boolean(av.sending), onclick: () => av.onCheck(true),
    }));
    return box;
  }

  async function finderSendSource(row, mode, av, release, repaint) {
    if (!row || av.sending) return;
    const detail = release || {};
    const kind = row.kind === "usenet" ? "usenet" : "torrent";
    const label = kind === "usenet" ? "NZB" : mode === "cached" ? "cached" : "uncached";
    if (!await confirmDialog({
      title: "Kirim ke TorBox",
      message: `Kirim "${row.title || detail.title || "rilis"}" ke TorBox sebagai ${label}?`,
      confirmLabel: "Kirim",
      danger: false,
    })) return;
    const key = `${row.kind}:${row.hash}:${mode}`;
    av.sending = key;
    repaint();
    try {
      const payload = {
        kind,
        cache_mode: mode === "cached" ? "cached" : "uncached",
        title: row.title || detail.title || "Adults Media Finder",
        category: detail.category === "jav" || detail.metadata_endpoint === "jav" ? "jav" : "english_adult",
        poster_url: detail.poster_url || detail.thumb || "",
        delete_remote_on_replace: true,
      };
      if (kind === "usenet") {
        payload.nzb_indexer = row.indexer;
        payload.nzb_item_id = row.nzb_item_id;
      } else {
        payload.magnet = row.magnet;
      }
      const data = await api("/api/torbox/add-cached", jsonBody(payload));
      av.sent.add(key);
      toast(data.message || "Dikirim ke TorBox Cloud.");
    } catch (err) {
      const extra = err.data || {};
      const hint = extra.premium
        ? "Key NZBFinder hanya aktif untuk akun premium."
        : kind === "usenet"
          ? "Coba sumber NZB lain atau torrent alternatif di daftar."
          : "Coba magnet lain atau periksa status TorBox.";
      toast(`Gagal mengirim ke TorBox: ${err.message} ${hint}`);
    } finally {
      av.sending = "";
      repaint();
    }
  }

  async function runManualAvailability(force) {
    const m = state.discover.finder.manual;
    const q = m.q.trim();
    if (q.length < 2) {
      toast("Kata kunci minimal 2 karakter.");
      return;
    }
    if (m.loading) return;
    const key = `${q}|${m.content}`;
    if (m.requestKey !== key) {
      m.sent = new Set();
      m.data = null;
    }
    m.requestKey = key;
    m.loading = true;
    m.error = "";
    render();
    try {
      const params = new URLSearchParams({ q, content: m.content });
      if (force) params.set("force", "1");
      const data = await api(`/api/adult/availability/search?${params.toString()}`);
      if (m.requestKey !== key) return;
      m.data = data;
    } catch (err) {
      if (m.requestKey !== key) return;
      m.error = err.message;
    } finally {
      m.loading = false;
      render();
    }
  }

  function finderManualNode() {
    const f = state.discover.finder;
    const m = f.manual;
    const details = el("details", {
      class: "v6-manual",
      open: m.open ? true : null,
    });
    details.addEventListener("toggle", () => { m.open = details.open; });
    const summary = el("summary", { class: "v6-manual__summary" },
      el("span", { text: "Cek ketersediaan langsung" }),
      m.data
        ? el("span", {
          class: "v6-panel__note",
          text: ` · ${numberLabel((m.data.counts || {}).cached || 0)} cached`,
        })
        : null
    );
    const body = el("div", { class: "v6-manual__body" });
    const input = el("input", {
      class: "v6-input", type: "search", value: m.q,
      placeholder: "Judul rilis atau kode JAV, mis. MIDV-123",
      "aria-label": "Kata kunci ketersediaan TorBox",
      style: "flex:1 1 260px",
    });
    input.addEventListener("input", () => {
      m.q = input.value;
      if (m.loading) m.requestKey = "";
    });
    const contentRow = el("div", { class: "v6-chips" });
    [["all", "Semua"], ["english_adult", finderContentLabel("english_adult")], ["jav", finderContentLabel("jav")]]
      .forEach(([key, label]) => {
        contentRow.append(el("button", {
          class: "v6-chip" + (m.content === key ? " is-active" : ""),
          type: "button", text: label,
          "aria-pressed": m.content === key ? "true" : "false",
          onclick: () => {
            m.content = key;
            m.data = null;
            m.error = "";
            m.requestKey = "";
            render();
          },
        }));
      });
    const form = el("form", {
      class: "v6-manual__form",
      onsubmit: (event) => {
        event.preventDefault();
        m.q = input.value;
        runManualAvailability(false);
      },
    },
      input,
      el("button", {
        class: "v6-btn v6-btn--primary", type: "submit",
        text: m.loading ? "Mencari..." : "Cek ketersediaan",
        disabled: m.loading,
      })
    );
    body.append(
      el("p", {
        class: "v6-panel__note",
        text: "Untuk judul atau kode yang tidak ada di katalog. Hanya teks pencarian; URL tidak diterima. Hasil cached/uncached/NZB bisa langsung dikirim ke TorBox.",
      }),
      form,
      el("div", { class: "v6-filter" },
        el("span", { class: "v6-filter__label", text: "Jenis konten" }),
        contentRow
      )
    );
    const av = {
      loading: m.loading, sending: m.sending, error: m.error, data: m.data,
      sent: m.sent,
      label: m.data && m.data.query ? `Ketersediaan TorBox · ${m.data.query}` : "Ketersediaan TorBox",
      onCheck: (force) => runManualAvailability(Boolean(force)),
      onSend: (row, mode) => finderSendSource(row, mode, av, (m.data && m.data.release) || {}, render),
    };
    if (m.loading || m.error || m.data) body.append(finderAvailabilityPanel(av));
    details.append(summary, body);
    return details;
  }

  function finderDownloadMeta(merged) {
    const category = String(merged.metadata_endpoint || "").toLowerCase() === "jav"
      ? "jav"
      : "english_adult";
    return {
      name: merged.title || "Adults Media Finder",
      description: String(merged.description || "").trim(),
      studio: merged.site || merged.network || "",
      year: Number(merged.year || 0) || 0,
      poster: /^https:\/\//i.test(String(merged.poster_url || merged.thumb || ""))
        ? String(merged.poster_url || merged.thumb)
        : "",
      genres: Array.isArray(merged.tags) ? merged.tags : [],
      cast: Array.isArray(merged.performers) ? merged.performers : [],
      jav_code: category === "jav" ? String(merged.external_id || "") : "",
      _roxxySource: category,
      _metadataSource: "adult_registry",
    };
  }

  function finderSourcePanel(src, merged, ctx, onLoad) {
    const data = src.data;
    const streams = data && Array.isArray(data.streams) ? data.streams : [];
    const capability = data ? String(data.capability || "metadata") : "";
    const capabilityLabel = {
      "trailer+page": "Trailer + halaman resmi",
      "trailer": "Trailer/sampel",
      "page": "Halaman resmi",
      "metadata": "Tanpa sumber langsung",
      "full+page": "Video penuh + trailer",
      "full": "Video penuh",
      "sample+page": "Halaman hanya sampel",
    }[capability] || "";

    const head = el("div", { class: "v6-section-head" },
      el("h3", { class: "v6-tool__title", text: "Sumber lokal (yt-dlp/aria2c)" }),
      capabilityLabel ? el("span", { class: "v6-tag", text: capabilityLabel }) : null,
      data && data.verified_full
        ? el("span", { class: "v6-tag v6-tag--ok", text: "Video penuh terverifikasi" })
        : data
          ? el("span", {
            class: "v6-tag",
            text: data.sample_count && !data.full_count
              ? "Hanya trailer/sampel"
              : "Video penuh belum terverifikasi",
          })
          : null,
      el("span", { style: "flex:1 1 auto" }),
      data
        ? el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Periksa ulang",
          disabled: src.loading || src.pageLoading,
          onclick: () => onLoad(Boolean(src.pageLoaded), true),
        })
        : null
    );

    const body = el("div", { style: "display:grid;gap:8px" },
      el("p", {
        class: "v6-panel__note",
        text: "Urutan sumber penuh: TorBox cached, NZB lengkap, torrent uncached, lalu video penuh dari halaman resmi. Trailer/sampel tidak dihitung sebagai rilisan penuh. Tidak login dan tidak membuka paywall.",
      })
    );
    if (data && data.site_advice && data.site_advice.note) {
      body.append(el("p", {
        class: "v6-panel__note",
        text: `${data.site_advice.label}: ${data.site_advice.note}`,
      }));
    }

    if (src.loading && !data) {
      body.append(el("p", { class: "v6-panel__note", text: "Membaca trailer/sampel resmi..." }));
    }
    if (src.error) {
      body.append(el("p", { class: "v6-panel__note", text: `Sumber lokal belum lengkap: ${src.error}` }));
    }
    if (data) {
      if (data.cache_state && data.cache_state.hit) {
        body.append(el("p", {
          class: "v6-panel__note",
          text: `Hasil dari cache lokal (${numberLabel(data.cache_state.age_seconds || 0)} detik).`,
        }));
      }
      const warnings = Array.isArray(data.warnings) ? data.warnings : [];
      warnings.slice(0, 3).forEach((warning) => {
        if (warning && warning.message) {
          body.append(el("p", { class: "v6-panel__note", text: warning.message }));
        }
      });
      if (streams.length) {
        body.append(adultStreamSection(streams, [], "", finderDownloadMeta(merged), ctx));
      } else if (!warnings.length) {
        body.append(el("p", {
          class: "v6-panel__note",
          text: data.page_allowed
            ? "Belum ada trailer/sampel. Analisis halaman resmi untuk mencari stream via yt-dlp."
            : "Situs ini tidak menyediakan trailer/sampel langsung di metadata.",
        }));
      }
      if (data.page_allowed && data.probe && data.probe.ytdlp_available === false) {
        body.append(el("p", {
          class: "v6-panel__note",
          text: "yt-dlp tidak ditemukan di server; trailer/sampel tetap bisa diunduh dengan aria2c.",
        }));
      }
    }

    const actions = el("div", { class: "v6-source__actions" });
    if (!data && !src.loading) {
      actions.append(el("button", {
        class: "v6-btn v6-btn--primary", type: "button", text: "Muat sumber lokal",
        onclick: () => onLoad(false, false),
      }));
    }
    if (data && data.page_allowed && !src.pageLoaded) {
      actions.append(el("button", {
        class: "v6-btn v6-btn--primary", type: "button",
        text: src.pageLoading ? "Menganalisis halaman..." : "Analisis halaman (yt-dlp)",
        disabled: src.pageLoading || src.loading,
        onclick: () => onLoad(true, false),
      }));
    }
    if (actions.childNodes.length) body.append(actions);

    return el("section", { class: "v6-tool v6-source" }, head, body);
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
    const posterValue = proxiedImage(merged.poster_url || merged.background_url || "");
    const poster = el("div", { class: "v6-detail__poster" },
      el("div", { class: "v6-card__fallback", text: initials(title) })
    );
    if (posterValue) {
      const img = el("img", { src: posterValue, alt: "", loading: "lazy", decoding: "async", referrerpolicy: "no-referrer" });
      img.addEventListener("error", () => img.remove());
      poster.append(img);
    }

    const tags = [...new Set(
      (Array.isArray(merged.tags) ? merged.tags : []).map((tag) => String(tag).trim()).filter(Boolean)
    )];
    const performers = Array.isArray(merged.performers) ? merged.performers.filter(Boolean) : [];
    const duration = durationLabel(merged.duration_sec);

    const info = el("div", { class: "v6-detail__info" },
      el("h2", { style: "margin:0;font-size:20px;line-height:1.35", text: title }),
      el("div", { class: "v6-tagrow" },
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
        merged.external_id ? el("span", { class: "v6-tag", text: merged.external_id }) : null
      ),
      performers.length
        ? el("p", { class: "v6-panel__note", text: `Pemain: ${performers.slice(0, 8).join(", ")}` })
        : null,
      merged.description
        ? el("p", { class: "v6-hero__plot", text: merged.description })
        : (detail
          ? el("p", { class: "v6-panel__note", text: ctx.sinopsisNote || "Sinopsis belum tersedia di halaman rilis." })
          : null),
      tags.length
        ? el("div", { class: "v6-tagrow" },
          ...tags.slice(0, 10).map((tag) => el("span", { class: "v6-tag", text: tag })))
        : null
    );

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
      el("div", { class: "v6-detail__head" }, poster, info),
      notes,
      finderRelatedPanel(merged, ctx),
      finderAvailabilityPanel(availability),
      finderSourcePanel(sources, merged, ctx, (probe, force) => {
        if (sources.onLoad) sources.onLoad(probe, force);
      })
    );
  }

  function openFinderDetail(item) {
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
    const src = {
      loading: false, pageLoading: false, error: "", data: null,
      baseLoaded: false, pageLoaded: false, onLoad: null,
    };
    const loadFinderSources = async (probe, force) => {
      const modeKey = probe ? "pageLoading" : "loading";
      if (src[modeKey]) return;
      src[modeKey] = true;
      src.error = "";
      paint();
      try {
        const data = await api(`/api/adult/finder/sources?${qs}&probe=${probe ? "1" : "0"}&force=${force ? "1" : "0"}`);
        if (!ctx.alive) return;
        src.data = data;
        src.error = "";
        if (probe) src.pageLoaded = true;
        else src.baseLoaded = true;
      } catch (err) {
        if (!ctx.alive) return;
        src.error = err.message;
      } finally {
        if (ctx.alive) {
          src[modeKey] = false;
          paint();
        }
      }
    };
    src.onLoad = loadFinderSources;
    const paint = () => {
      if (!ctx.alive) return;
      paintFinderDetail(box, item, ctx.detail, ctx.detailError, av, src, ctx);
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
    loadFinderSources(false, false);
    ctx.modal = openModal(item.title || "Metadata rilis", box, () => { ctx.alive = false; });
    (async () => {
      try {
        const data = await api(`/api/adult/finder/release?${qs}`);
        if (!ctx.alive) return;
        ctx.detail = {
          title: data.title || (data.item && data.item.title) || item.title || "",
          description: data.description || "",
          poster_url: data.poster_url || "",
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
        host.append(el("p", { class: "v6-panel__empty", text: "Memuat registry 50 situs..." }));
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
          text: `${numberLabel(f.sites.length)} situs · pencarian dari halaman resmi`,
        }),
        el("span", { style: "flex:1 1 auto" }),
        adultGateExitButton()
      ),
      el("p", {
        class: "v6-panel__note",
        text: "Registry studio dan jaringan untuk mencari judul, kode, atau performer. Hasil dibaca langsung dari halaman pencarian situs resmi; ketersediaan TorBox dicek lewat indexer publik tanpa mengunduh media.",
      })
    );

    host.append(finderManualNode());
    appendAll(host, finderSmartNode());

    const finderQueryInput = el("input", {
      class: "v6-input", type: "search", value: f.q,
      placeholder: "Cari judul, kode adegan, atau performer...",
      "aria-label": "Cari metadata adult",
      style: "flex:1 1 280px",
    });
    finderQueryInput.addEventListener("input", () => { f.q = finderQueryInput.value; });
    const form = el("form", {
      style: "display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px",
      onsubmit: (event) => {
        event.preventDefault();
        f.q = finderQueryInput.value;
        runFinderSearch();
      },
    },
      finderQueryInput,
      el("button", { class: "v6-btn v6-btn--primary", type: "submit", text: "Cari di situs" }),
      (f.q || f.siteId)
        ? el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Reset",
          onclick: resetFinder,
        })
        : null
    );
    host.append(form);

    const contentRow = el("div", { class: "v6-chips" });
    [["all", "Semua"], ["english_adult", finderContentLabel("english_adult")], ["jav", finderContentLabel("jav")]]
      .forEach(([key, label]) => {
        contentRow.append(el("button", {
          class: "v6-chip" + (f.content === key ? " is-active" : ""),
          type: "button", text: label,
          "aria-pressed": f.content === key ? "true" : "false",
          onclick: () => setFinderContent(key),
        }));
      });

    const visibleSites = finderVisibleSites();
    const siteOptions = [["", "Semua situs"]];
    visibleSites.forEach((site) => {
      siteOptions.push([site.id, `${site.label} · ${site.network || site.kind_label}`]);
    });
    if (f.siteId && !visibleSites.some((site) => site.id === f.siteId)) f.siteId = "";
    const siteSelect = selectInput(siteOptions, f.siteId, (value) => {
      if (!value) {
        resetFinder();
        return;
      }
      const site = f.sites.find((row) => row.id === value);
      if (site) selectFinderSite(site);
    }, "Filter situs registry");

    host.append(
      el("div", {
        class: "v6-inline",
        style: "gap:12px;flex-wrap:wrap;align-items:flex-end;margin-bottom:14px",
      },
        filterField("Situs", siteSelect),
        el("div", { class: "v6-filter" },
          el("span", { class: "v6-filter__label", text: "Jenis konten" }),
          contentRow
        )
      )
    );

    const activeSite = f.siteId ? f.sites.find((site) => site.id === f.siteId) : null;
    const searching = Boolean(activeSite || f.q.trim());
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
          text: activeSite ? activeSite.label : "Hasil pencarian situs",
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
          src: siteCover, alt: "", loading: "lazy", decoding: "async",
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
    if (f.message) {
      host.append(el("p", { class: "v6-panel__note", text: f.message }));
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
      host.append(el("p", { class: "v6-panel__empty", text: "Mencari di situs resmi..." }));
      return;
    }
    if (!f.items.length) {
      host.append(emptyState(
        f.manualSites.length ? "Pencarian manual" : "Belum ada hasil",
        f.manualSites.length
          ? "Situs ini tidak menyediakan hasil pencarian publik; buka situs resmi lewat tautan di atas."
          : "Coba kata kunci lain, ganti situs, atau pilih jenis konten berbeda."
      ));
      return;
    }

    const grid = el("div", { class: "v6-grid" });
    f.items.forEach((item) => grid.append(finderCard(item)));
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
      || "Setiap unduhan/WebDL dari Smart Indo Finder otomatis masuk Library dengan kategori Indo.";
    return el("p", {
      class: "v6-panel__note",
      text: `Auto-add: ${note}`,
    });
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
    setNote("Server membaca halaman itu sekali (HTTPS publik saja) untuk judul, kover, dan dukungan hoster. Browser tidak mengambil halaman pihak ketiga.");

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
      const media = el("div", { class: "v6-card__media" },
        el("div", { class: "v6-card__fallback", text: initials(item.title || hosterLabel) })
      );
      if (item.poster_url) {
        const img = el("img", {
          src: item.poster_url, alt: "", loading: "lazy", decoding: "async",
          referrerpolicy: "no-referrer",
        });
        img.addEventListener("error", () => img.remove());
        media.append(img);
      }
      const noteText = String(item.note || "").trim();
      resultBox.append(el("article", { class: "v6-card v6-card--adult" },
        media,
        el("div", { class: "v6-card__body" },
          el("h3", { class: "v6-card__title", text: item.title || hosterLabel }),
          badges,
          item.page_url ? el("a", {
            class: "v6-btn v6-btn--sm", href: item.page_url, target: "_blank",
            rel: "noopener noreferrer", text: "Buka halaman",
          }) : null,
          noteText ? el("p", { class: "v6-panel__note", text: noteText }) : null
        )
      ));
      sendBtn.disabled = !item.page_url;
      const isMedia = item.link_kind === "media";
      localBtn.disabled = !isMedia || !item.page_url;
      localBtn.title = isMedia
        ? "Unduh berkas media ini (aria2c/yt-dlp). HLS .m3u8 sudah mendarat sebagai MP4; konversi hanya dijalankan bila hasilnya bukan MP4."
        : "Unduh lokal hanya untuk tautan .ts/.m3u8/.mp4 langsung.";
    };

    resolveBtn.addEventListener("click", async () => {
      const url = input.value.trim();
      if (!url) {
        p.error = "Tempel tautan terlebih dahulu.";
        setNote(p.error);
        return;
      }
      p.url = url;
      resolveBtn.disabled = true;
      resolveBtn.textContent = "Memeriksa...";
      p.error = "";
      setNote("Membaca halaman...");
      try {
        const data = await api("/api/adult/link/resolve", jsonBody({ url }));
        p.item = data.item || null;
        setNote(data.item && data.item.note
          ? data.item.note
          : "Tautan dibaca. Kirim ke TorBox WebDL bila hoster didukung.");
        renderItem(p.item);
      } catch (err) {
        p.item = null;
        p.error = err.message || "Tautan tidak dapat dibaca.";
        setNote(p.error);
        renderItem(null);
      } finally {
        resolveBtn.disabled = false;
        resolveBtn.textContent = "Periksa tautan";
      }
    });

    sendBtn.addEventListener("click", async () => {
      if (!p.item || !p.item.page_url) return;
      sendBtn.disabled = true;
      sendBtn.textContent = "Mengirim...";
      try {
        const data = await api("/api/adult/link/webdl", jsonBody({
          url: p.item.page_url, title: p.item.title, poster_url: p.item.poster_url,
        }));
        setNote(data.message || "Tautan dikirim ke TorBox WebDL; pemantauan aktif.");
        toast(data.message || "Tautan dikirim ke TorBox WebDL.");
      } catch (err) {
        setNote(`Gagal mengirim: ${err.message}`);
        toast(`WebDL gagal: ${err.message}`);
      } finally {
        sendBtn.disabled = !p.item || !p.item.page_url;
        sendBtn.textContent = "Kirim ke TorBox WebDL";
      }
    });

    localBtn.addEventListener("click", async () => {
      if (!p.item || !p.item.page_url || p.item.link_kind !== "media") return;
      const mediaUrl = p.item.page_url;
      localBtn.disabled = true;
      localBtn.textContent = "Memulai unduhan...";
      try {
        const data = await api("/api/roxxy/local/start", jsonBody({
          stream: { url: mediaUrl, name: p.item.title || "Situs Indo" },
          meta: {
            name: p.item.title || "Situs Indo",
            description: p.item.description || "",
            poster: p.item.poster_url || "",
            _metadataSource: "roxxy",
          },
          convert_mp4: true,
        }));
        const jobTitle = (data.job && data.job.title) || p.item.title || "Situs Indo";
        const engine = (data.inspection && data.inspection.engine) || "otomatis";
        setNote(`Unduhan lokal dimulai (${engine}). HLS disimpan langsung sebagai MP4; konversi hanya bila perlu.`);
        toast(`Unduhan lokal dimulai: ${jobTitle}.`);
      } catch (err) {
        setNote(`Gagal memulai unduhan: ${err.message}`);
        toast(`Unduhan gagal: ${err.message}`);
      } finally {
        localBtn.disabled = !p.item || !p.item.page_url;
        localBtn.textContent = "Unduh lokal → MP4";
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

    return el("div", {
      class: "v6-inline",
      style: "gap:12px;flex-wrap:wrap;align-items:flex-end;margin:0 0 14px",
    },
      filterField("Katalog situs Indo", siteSelect),
      filterField("Kategori", catSelect)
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
    const grid = el("div", { class: "v6-grid" });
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

    host.append(el("div", { class: "v6-section-head" },
      el("h2", { class: "v6-section-title", text: "Smart Indo Finder" }),
      el("span", {
        class: "v6-panel__note",
        text: "Khusus situs video Indonesia · English Adult ada di tabnya sendiri",
      }),
      el("span", { style: "flex:1 1 auto" }),
      adultGateExitButton()
    ));

    const siteCount = Array.isArray(f.siteOptions) ? f.siteOptions.length : 0;
    host.append(el("p", {
      class: "v6-panel__note",
      text: siteCount
        ? `Feed dan pencarian hanya membaca ${siteCount} situs Indo terdaftar. Tidak ada situs English Adult yang dihubungi dari halaman ini.`
        : "Feed dan pencarian hanya membaca situs video Indonesia terdaftar; English Adult punya tab sendiri.",
    }));

    const sortBar = el("div", { class: "v6-chips", role: "group", "aria-label": "Urutkan hasil Indo" });
    [["relevance", "Relevan"], ["smart", "Untuk Anda"], ["duration", "Durasi"], ["size", "Ukuran"], ["quality", "Kualitas"]].forEach(([id, label]) => {
      sortBar.append(el("button", {
        class: "v6-chip" + (f.sort === id ? " is-active" : ""),
        type: "button", text: label,
        "aria-pressed": f.sort === id ? "true" : "false",
        onclick: () => {
          if (f.sort === id) return;
          f.sort = id;
          f.loadedKey = "";
          loadIndoFinder(true);
        },
      }));
    });
    host.append(sortBar);

    const queryInput = el("input", {
      class: "v6-input", type: "search", value: f.q,
      placeholder: "Kata kunci Indo opsional (mis. indonesian, bokep, janda)",
      "aria-label": "Kata kunci Smart Indo Finder",
    });
    queryInput.addEventListener("input", () => { f.q = queryInput.value; });
    const searchForm = el("form", {
      style: "display:flex;gap:8px;margin:14px 0",
      onsubmit: (event) => {
        event.preventDefault();
        f.q = queryInput.value.trim();
        runIndoSearch();
      },
    },
      queryInput,
      el("button", { class: "v6-btn v6-btn--primary", type: "submit", text: "Cari" }),
      f.q.trim()
        ? el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Reset",
          onclick: () => { f.q = ""; f.loadedKey = ""; loadIndoFinder(true); },
        })
        : null
    );
    host.append(searchForm, indoFeederNode(f.feeders));
    const catalogBar = indoCatalogBar(f);
    if (catalogBar) host.append(catalogBar);
    const catalogSection = indoCatalogSection(f);
    if (catalogSection) host.append(catalogSection);
    host.append(indoPasteNode(f));
    host.append(indoAutoAddNote(f));

    const keywordNote = f.queries.length
      ? `Kata kunci ${f.q.trim() ? "khusus" : "otomatis"}: ${f.queries.join(", ")}`
      : "";
    if (keywordNote) host.append(el("p", { class: "v6-panel__note", text: keywordNote }));
    const intentNode = indoIntentNode(f.intent, f.expansion);
    if (intentNode) host.append(intentNode);
    if (f.duplicates > 0) {
      host.append(el("p", {
        class: "v6-panel__note",
        text: `${numberLabel(f.duplicates)} duplikat lintas sumber digabung ke satu kartu.`,
      }));
    }
    if (f.smartMessage) {
      host.append(el("p", { class: "v6-panel__note", text: f.smartMessage }));
    }

    if (f.warnings.length) {
      host.append(el("div", { style: "display:grid;gap:6px;margin:10px 0" },
        ...f.warnings.slice(0, 6).map((warning) => el("p", {
          class: "v6-panel__note",
          text: warning && warning.message ? warning.message : String(warning),
        }))
      ));
    }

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

    host.append(el("p", {
      class: "v6-panel__note",
      text: `${numberLabel(f.items.length)} hasil Indo${f.hasMore ? " · masih ada halaman berikutnya" : ""}.`,
    }));
    const grid = el("div", { class: "v6-grid" });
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
    const thumb = proxiedImage(item.thumb || item.poster_url || "");
    const media = el("div", { class: "v6-card__media" },
      el("div", { class: "v6-card__fallback", text: initials(title) })
    );
    if (thumb) {
      const img = el("img", {
        src: thumb, alt: "", loading: "lazy", decoding: "async",
        referrerpolicy: "no-referrer",
      });
      img.addEventListener("error", () => img.remove());
      media.append(img);
    }

    const badges = el("div", { class: "v6-card__badges v6-card__badges--adult" });
    badges.append(el("span", { class: "v6-badge", text: item.site_label || item.provider || "Adult" }));
    badges.append(el("span", { class: "v6-badge v6-badge--ok", text: "Indo" }));
    if (item.source_kind === "indo_site") {
      badges.append(el("span", { class: "v6-badge", text: "Situs Indo" }));
    }
    const indoWebdlBadge = adultWebdlBadge(item);
    if (indoWebdlBadge) badges.append(indoWebdlBadge);
    if (item.quality) badges.append(el("span", { class: "v6-badge", text: String(item.quality) }));
    if (Number(item.finder_score) > 0) {
      const score = Number(item.finder_score).toFixed(2);
      const detail = Array.isArray(item.finder_reasons) ? item.finder_reasons.join(" · ") : "";
      badges.append(el("span", {
        class: "v6-badge v6-badge--rank",
        text: `Skor ${score}`,
        title: detail || `Skor hybrid ${score}`,
      }));
    }
    if (item.dead_link) {
      badges.append(el("span", {
        class: "v6-badge v6-badge--danger",
        text: "Link mati",
        title: "Pemeriksaan HEAD menandai halaman rilis ini tidak tersedia (404/410).",
      }));
    }
    badges.append(libraryStatusNode(item, { baseClass: "v6-badge" }));
    const duration = durationLabel(item.duration_sec);
    if (duration) badges.append(el("span", { class: "v6-badge", text: duration }));
    const size = adultFileSize(item);
    if (size) badges.append(el("span", { class: "v6-badge", text: size }));
    media.append(badges);

    const sub = [];
    const libraryBadge = finderLibraryBadge(item, false);
    if (Number(item.rating) > 0) sub.push(`★ ${Number(item.rating).toFixed(1)}`);
    if (item.views) sub.push(`${numberLabel(item.views)} tayangan`);
    if (item.indo_finder && item.indo_finder.relaxed) sub.push("cocok dari judul");

    const open = () => {
      if (item.kind === "usenet") openAdultNzbItem(item);
      else if (item.kind === "torrent") openAdultTorrentItem(item);
      else openAdultProviderDetail(item);
    };
    const webdl = String(item.webdl || (item.webdl_supported ? "ok" : "")).toLowerCase();
    const canSend = item.page_url && (webdl === "ok" || webdl === "conditional");
    const releaseLink = item.page_url ? el("a", {
      class: "v6-btn v6-btn--sm",
      href: item.page_url,
      target: "_blank",
      rel: "noopener noreferrer",
      text: "Halaman rilis",
      onclick: (event) => event.stopPropagation(),
      onkeydown: (event) => event.stopPropagation(),
    }) : null;
    const send = async (event) => {
      event.stopPropagation();
      if (!canSend) return;
      try {
        const endpoint = item.source_kind === "indo_site"
          ? "/api/adult/link/webdl"
          : "/api/adult/webdl";
        const body = item.source_kind === "indo_site"
          ? jsonBody({ url: item.page_url, title, category: "indo" })
          : jsonBody({ url: item.page_url, title });
        const data = await api(endpoint, body);
        if (data && data.message) toast(data.message);
      } catch (err) {
        toast(err.message || "Gagal mengirim ke TorBox.");
      }
    };
    const reasons = Array.isArray(item.finder_reasons) ? item.finder_reasons : [];
    const reasonLine = reasons.length
      ? el("p", {
        class: "v6-card__reason",
        text: reasons.slice(0, 3).join(" · "),
        title: reasons.join(" · "),
      })
      : null;
    const also = Array.isArray(item.also_on) ? item.also_on : [];
    let alsoRow = null;
    if (also.length) {
      const shown = also.slice(0, 3);
      const extra = Number(item.duplicate_count || 0) - shown.length;
      alsoRow = el("div", { class: "v6-card__also" },
        el("span", { class: "v6-card__also-label", text: "Juga di:" }),
        ...shown.map((entry) => {
          const label = entry.site_label || entry.provider || "sumber";
          const meta = [entry.quality, entry.webdl === "ok" ? "WebDL" : entry.webdl]
            .filter(Boolean).join(" · ");
          return el("a", {
            class: "v6-card__also-link",
            href: entry.page_url || "#",
            target: "_blank",
            rel: "noopener noreferrer",
            text: label,
            title: `${meta || "kualitas belum diketahui"} · skor ${Number(entry.finder_score || 0).toFixed(2)}`,
            onclick: (event) => event.stopPropagation(),
            onkeydown: (event) => event.stopPropagation(),
          });
        }),
        extra > 0 ? el("span", { class: "v6-card__also-label", text: `+${extra}` }) : null
      );
    }
    return el("article", {
      class: "v6-card v6-card--adult v6-card--hover-cover",
      tabindex: "0",
      role: "button",
      "aria-label": `Buka ${title}`,
      title: `Buka ${title}`,
      onclick: open,
      onkeydown: (event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        open();
      },
    },
      media,
      el("div", { class: "v6-card__body" },
        el("h3", { class: "v6-card__title", text: title }),
        libraryBadge ? el("div", { class: "v6-tagrow" }, libraryBadge) : null,
        sub.length ? el("div", { class: "v6-card__sub" }, el("span", { text: sub.join(" · ") })) : null,
        reasonLine,
        alsoRow,
        releaseLink,
        canSend ? el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Send to TorBox",
          onclick: send,
          onkeydown: (event) => event.stopPropagation(),
        }) : null
      )
    );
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
          btn.disabled = true;
          btn.textContent = "Memeriksa...";
          note.textContent = "Memeriksa link...";
          try {
            const data = await api("/api/adult/link", jsonBody({ url }));
            modal.close();
            openAdultProviderDetail(data.item);
          } catch (err) {
            note.textContent = err.message;
            btn.disabled = false;
            btn.textContent = "Periksa link";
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
        poster_url: detail.poster_url || item.poster_url,
        thumb: detail.poster_url || item.thumb,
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
        poster: merged.poster_url || merged.thumb || "",
        runtime: Math.round(Number(merged.duration_sec || 0) / 60) || 0,
        _metadataSource: "roxxy",
      };
      paintIndoSiteDetail(box, modal, merged, streamData, streamError, downloadMeta, ctx);
    })();
  }

  function paintIndoSiteDetail(host, modal, item, streamData, streamError, downloadMeta, ctx) {
    const posterValue = proxiedImage(item.poster_url || item.thumb || "");
    const description = String(item.description || "").trim();
    const duration = durationLabel(item.duration_sec);

    const poster = el("div", { class: "v6-detail__poster" },
      el("div", { class: "v6-card__fallback", text: initials(item.title) })
    );
    if (/^https:\/\//i.test(posterValue)) {
      const img = el("img", { src: posterValue, alt: "", loading: "lazy", decoding: "async", referrerpolicy: "no-referrer" });
      img.addEventListener("error", () => img.remove());
      poster.append(img);
    }

    const webdlState = String(streamData && streamData.webdl || item.webdl || "").toLowerCase();
    const canWebdl = webdlState !== "unsupported";
    const webdlTag = webdlState === "ok"
      ? el("span", { class: "v6-tag v6-tag--ok", text: "WebDL didukung" })
      : webdlState === "conditional"
        ? el("span", { class: "v6-tag v6-tag--warn", text: "WebDL belum pasti" })
        : webdlState === "unsupported"
          ? el("span", { class: "v6-tag", text: "Tanpa WebDL" })
          : null;
    const pageLink = item.page_url ? el("a", {
      class: "v6-btn v6-btn--sm",
      href: item.page_url,
      target: "_blank",
      rel: "noopener noreferrer",
      text: "Halaman rilis",
    }) : null;

    const info = el("div", { class: "v6-detail__info" },
      el("div", { class: "v6-tagrow" },
        el("span", { class: "v6-tag", text: item.site_label || item.provider || "Situs Indo" }),
        el("span", { class: "v6-tag v6-tag--ok", text: "Indo" }),
        finderLibraryBadge(item, false),
        duration ? el("span", { class: "v6-tag", text: duration }) : null,
        Number(item.views) > 0 ? el("span", { class: "v6-tag", text: `${numberLabel(item.views)} tayangan` }) : null,
        webdlTag
      ),
      description
        ? el("p", { class: "v6-hero__plot", text: description })
        : el("p", { class: "v6-panel__note", text: "Sinopsis tidak dipublikasikan di halaman ini." })
    );

    const note = el("p", {
      class: "v6-panel__note",
      text: canWebdl
        ? "Halaman rilis dikirim ke TorBox WebDL; monitor mengimpor ke Library kategori Indo."
        : "Situs ini belum terdaftar sebagai hoster TorBox WebDL. Gunakan URL media langsung di bawah.",
    });
    const webdlButton = el("button", {
      class: "v6-btn v6-btn--primary", type: "button",
      text: canWebdl ? "Simpan ke TorBox Cloud (WebDL)" : "WebDL tidak tersedia",
      disabled: !canWebdl,
    });
    webdlButton.addEventListener("click", async () => {
      webdlButton.disabled = true;
      webdlButton.textContent = "Mengirim...";
      try {
        const data = await api("/api/adult/link/webdl", jsonBody({
          url: item.page_url, title: item.title, poster_url: posterValue, category: "indo",
        }));
        note.textContent = data.message || "Terkirim ke TorBox WebDL.";
        toast(data.message || "Link dikirim ke TorBox WebDL.");
        modal.close();
      } catch (err) {
        note.textContent = `Gagal mengirim: ${err.message}`;
        toast(`Gagal mengirim: ${err.message}`);
      } finally {
        webdlButton.disabled = false;
        webdlButton.textContent = canWebdl ? "Simpan ke TorBox Cloud (WebDL)" : "WebDL tidak tersedia";
      }
    });

    host.replaceChildren(
      el("div", { class: "v6-detail__head" }, poster, info),
      el("section", { class: "v6-tool" },
        el("h3", { class: "v6-tool__title", text: "Simpan ke Library" }),
        el("div", { class: "v6-inline" }, webdlButton, pageLink),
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

  function adultWebdlPayload(merged, tpdb, page) {
    const tags = [...(Array.isArray(merged.tags) ? merged.tags : []), ...(Array.isArray(tpdb.tags) ? tpdb.tags : [])]
      .map((tag) => String(tag).trim())
      .filter(Boolean);
    const uniqueTags = [...new Set(tags)];
    const poster = String(page.poster || merged.poster || merged.thumb || "").trim();
    const metadata = {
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
    const payload = { url: merged.page_url, title: merged.title, metadata };
    if (/^https:\/\//i.test(poster)) payload.poster_url = poster;
    return payload;
  }

  function adultDownloadMeta(merged, tpdb, page) {
    const metadata = adultWebdlPayload(merged, tpdb, page).metadata;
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
    const posterValue = proxiedImage(page.poster || merged.poster || merged.thumb || "");
    const description = String(page.description || tpdb.plot || merged.description || "").trim();
    const duration = durationLabel(merged.duration_sec || page.duration_sec);

    const poster = el("div", { class: "v6-detail__poster" },
      el("div", { class: "v6-card__fallback", text: initials(merged.title) })
    );
    if (posterValue) {
      const img = el("img", { src: posterValue, alt: "", loading: "lazy", decoding: "async", referrerpolicy: "no-referrer" });
      img.addEventListener("error", () => img.remove());
      poster.append(img);
    }

    const libraryNote = el("p", {
      class: "v6-panel__note",
      text: inLibrary.length
        ? `Sudah ada di Library (${inLibrary.length}): ${inLibrary.map((it) => it.title || it.id).join(" · ")}`
        : wasInLibrary.length
          ? `Pernah ada di Library${wasInLibrary[0].deleted_at ? ` sejak ${wasInLibrary[0].deleted_at}` : ""}. Unduh lagi untuk memasukkannya kembali.`
          : "Belum ada judul serupa di Library kategori English Adult.",
    });

    const webdlState = String(merged.webdl || "").toLowerCase();
    const canWebdl = !webdlState || webdlState === "ok" || webdlState === "conditional";
    const webdlTag = webdlState === "ok"
      ? el("span", { class: "v6-tag v6-tag--ok", text: "WebDL didukung" })
      : webdlState === "conditional"
        ? el("span", { class: "v6-tag v6-tag--warn", text: "WebDL belum pasti" })
        : webdlState === "unsupported"
          ? el("span", { class: "v6-tag", text: "Tanpa WebDL" })
          : null;
    const pageLink = merged.page_url ? el("a", {
      class: "v6-btn v6-btn--sm",
      href: merged.page_url,
      target: "_blank",
      rel: "noopener noreferrer",
      text: "Halaman rilis",
    }) : null;

    const info = el("div", { class: "v6-detail__info" },
      el("div", { class: "v6-tagrow" },
        el("span", { class: "v6-tag", text: merged.site_label || merged.provider || "Adult" }),
        duration ? el("span", { class: "v6-tag", text: duration }) : null,
        Number(merged.rating) > 0 ? el("span", { class: "v6-tag", text: `★ ${Number(merged.rating).toFixed(1)}` }) : null,
        merged.views ? el("span", { class: "v6-tag", text: `${numberLabel(merged.views)} tayangan` }) : null,
        webdlTag
      ),
      description
        ? el("p", { class: "v6-hero__plot", text: description })
        : el("p", { class: "v6-panel__note", text: "Sinopsis belum tersedia dari halaman provider." }),
      uniqueTags.length
        ? el("div", { class: "v6-tagrow" }, ...uniqueTags.slice(0, 8).map((tag) => el("span", { class: "v6-tag", text: tag })))
        : null,
      libraryNote
    );

    const note = el("p", {
      class: "v6-panel__note",
      text: canWebdl
        ? "Link halaman dikirim ke TorBox WebDL; monitor mengimpor ke Library sebagai English Adult. Batas WebDL: 100 GB per tautan."
        : "Situs ini belum terdaftar sebagai hoster TorBox WebDL. Anda tetap dapat membuka halaman rilis atau mencoba sumber lain.",
    });
    const webdlButton = el("button", {
      class: "v6-btn v6-btn--primary", type: "button",
      text: canWebdl ? "Simpan ke TorBox Cloud (WebDL)" : "WebDL tidak tersedia",
      disabled: !canWebdl,
    });
    webdlButton.addEventListener("click", async () => {
      webdlButton.disabled = true;
      webdlButton.textContent = "Mengirim...";
      try {
        const data = await api("/api/adult/webdl", jsonBody(adultWebdlPayload(merged, tpdb, page)));
        note.textContent = `${data.message || "Terkirim ke TorBox WebDL."}${data.tracked_id ? ` (monitor #${data.tracked_id})` : ""}`;
        toast(data.message || "Link dikirim ke TorBox WebDL.");
        modal.close();
      } catch (err) {
        note.textContent = `Gagal mengirim: ${err.message}`;
        toast(`Gagal mengirim: ${err.message}`);
      } finally {
        webdlButton.disabled = false;
        webdlButton.textContent = "Simpan ke TorBox Cloud (WebDL)";
      }
    });

    const statusHost = el("div");
    const statusButton = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Cek status unduhan",
      onclick: () => refreshAdultStatus(statusHost, merged.title || ""),
    });

    host.replaceChildren(
      el("div", { class: "v6-detail__head" }, poster, info),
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
    button.disabled = true;
    button.textContent = "Mengirim...";
    // Roxxy payloads carry their addon source; adult provider results default
    // to English Adult. The server still re-derives the category from metadata.
    const category = roxxyCategoryForSource(downloadMeta._roxxySource) || "english_adult";
    try {
      const data = await api("/api/torbox/add-cached", jsonBody({
        kind,
        magnet: kind === "torrent" ? analysis.magnet || "" : "",
        nzb_url: kind === "usenet" ? analysis.nzb_url || stream.url || "" : "",
        cache_mode: kind === "torrent" && option.mode === "cached" ? "cached" : "uncached",
        title: downloadMeta.name || "Roxxy",
        expected_filename: analysis.suggested_filename
          || (stream.behaviorHints && stream.behaviorHints.filename)
          || "",
        poster_url: /^https:\/\//i.test(downloadMeta.poster || "") ? downloadMeta.poster : "",
        metadata: downloadMeta,
        subtitles: subtitleList,
        category,
        delete_remote_on_replace: true,
      }));
      if (!ctx.alive) return;
      toast(data.message || `Dikirim ke TorBox (${option.label || kind}).`);
    } catch (err) {
      if (!ctx.alive) return;
      toast(`Gagal mengirim ke TorBox: ${err.message}`);
    } finally {
      if (ctx.alive) {
        button.disabled = false;
        button.textContent = label;
      }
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
    const original = button.textContent;
    button.disabled = true;
    button.textContent = "Memulai...";
    try {
      const data = await api("/api/roxxy/local/start", jsonBody({
        stream,
        meta: downloadMeta,
        subtitles: Array.isArray(subtitles) ? subtitles : [],
        engine: label,
      }));
      if (!ctx.alive) return;
      toast(`Unduhan lokal dimulai: ${(data.job && data.job.title) || downloadMeta.name || "Roxxy"}.`);
    } catch (err) {
      if (!ctx.alive) return;
      toast(`Gagal memulai unduhan lokal: ${err.message}`);
    } finally {
      if (ctx.alive) {
        button.disabled = false;
        button.textContent = original;
      }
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
    submit.addEventListener("click", async () => {
      if (!await confirmDialog({
        title: "Kirim NZB",
        message: `Kirim NZB "${item.title || "English Adult"}" ke TorBox?`,
        confirmLabel: "Kirim NZB",
        danger: false,
      })) return;
      submit.disabled = true;
      submit.textContent = "Mengirim NZB...";
      let failed = false;
      try {
        const data = await api("/api/torbox/add-cached", jsonBody({
          kind: "usenet",
          cache_mode: "uncached",
          nzb_indexer: item.indexer,
          nzb_item_id: item.nzb_item_id,
          title: item.title || "English Adult NZB",
          category: "english_adult",
          metadata,
        }));
        note.textContent = data.message || "NZB terkirim ke TorBox Usenet.";
        toast(data.message || "NZB terkirim ke TorBox.");
        modal.close();
      } catch (err) {
        failed = true;
        const extra = err.data || {};
        const premium = Boolean(extra.premium) || /premium|401|403/i.test(String(err.message || ""));
        const hint = premium
          ? "API key NZBFinder hanya berfungsi pada akun premium."
          : "Coba lagi, pilih indexer lain, atau gunakan sumber torrent alternatif di bawah.";
        note.textContent = `Pengiriman gagal: ${err.message} ${hint}`;
        toast(`Pengiriman NZB gagal: ${hint}`);
      } finally {
        submit.disabled = false;
        submit.textContent = failed ? "Coba lagi" : "Kirim NZB ke TorBox";
      }
    });

    const torrentHost = el("div", { class: "v6-tool__result" });
    const torrentButton = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Cari sumber torrent",
    });
    torrentButton.addEventListener("click", async () => {
      const btn = torrentButton;
      btn.disabled = true;
      btn.textContent = "Mencari torrent...";
      torrentHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Mencari di indexer gratis..." }));
      try {
        const data = await api(`/api/adult/nzb/torrents?q=${encodeURIComponent(item.title || "")}`);
        renderAdultTorrentResults(torrentHost, data, metadata, modal);
      } catch (err) {
        torrentHost.replaceChildren(el("p", { class: "v6-panel__note", text: `Pencarian torrent gagal: ${err.message}` }));
      } finally {
        btn.disabled = false;
        btn.textContent = "Cari sumber torrent";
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
          const btn = event.currentTarget;
          if (!await confirmDialog({
            title: "Kirim torrent",
            message: `TorBox akan mengambil "${torrent.title || "English Adult"}" sebagai torrent uncached. Ketersediaan swarm bisa berbeda dari angka indexer.`,
            confirmLabel: "Kirim torrent",
            danger: false,
          })) return;
          btn.disabled = true;
          btn.textContent = "Mengirim...";
          try {
            const sources = (torrent.sources || [torrent.source]).filter(Boolean).join(", ");
            const torrentMetadata = {
              ...metadata,
              name: torrent.title || metadata.name || "English Adult",
              description: `Torrent indexer: ${sources || "Indexer"}`,
              _metadataSource: "adult_nzb",
            };
            const result = await api("/api/torbox/add-cached", jsonBody({
              kind: "torrent",
              cache_mode: "uncached",
              magnet: torrent.magnet,
              title: torrent.title || metadata.name || "English Adult torrent",
              category: "english_adult",
              metadata: torrentMetadata,
            }));
            toast(result.message || "Torrent dikirim ke TorBox Cloud.");
            modal.close();
          } catch (err) {
            btn.disabled = false;
            btn.textContent = "Kirim torrent";
            toast(`Pengiriman torrent gagal: ${err.message}`);
          }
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
      send.disabled = true;
      send.textContent = "Mengirim torrent...";
      try {
        const result = await api("/api/torbox/add-cached", jsonBody({
          kind: "torrent",
          cache_mode: "uncached",
          magnet: item.magnet,
          title: item.title || "English Adult torrent",
          category: "english_adult",
          metadata,
        }));
        toast(result.message || "Torrent dikirim ke TorBox Cloud.");
        modal.close();
      } catch (err) {
        send.disabled = false;
        send.textContent = "Kirim torrent ke TorBox";
        toast(`Pengiriman torrent gagal: ${err.message}`);
      }
    });
    box.append(
      el("p", { class: "v6-panel__note", text: `${sources} · Torrent uncached` }),
      el("p", { class: "v6-panel__note", text: values.join(" · ") }),
      el("p", { class: "v6-panel__note", text: "Angka swarm berasal dari indexer dan dapat berubah ketika TorBox terhubung ke torrent." }),
      el("div", { class: "v6-inline" }, send)
    );
  }

  /* --------------------------- Discovery Feeds 18+ ------------------------- */

  const MOVIE_FEED_ID = "sexiest_all_time";

  const FEED_FALLBACKS = [
    {
      id: "best_all_time",
      title: "Best Porn Movies all the time",
      subtitle: "Rating tertinggi dari katalog publik, lalu jumlah tayangan.",
    },
    {
      id: "sexiest_all_time",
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
    host.append(el("p", { class: "v6-panel__note", text: active.subtitle || "" }));

    if (f.defsError) {
      host.append(emptyState("Feed tidak dapat dimuat", f.defsError, [
        el("button", { class: "v6-btn", type: "button", text: "Coba lagi", onclick: () => loadFeedDefinitions(true) }),
      ]));
      return;
    }
    if (f.error) {
      host.append(emptyState("Feed gagal dimuat", f.error, [
        el("button", { class: "v6-btn", type: "button", text: "Coba lagi", onclick: () => loadFeedItems(f.feedId, true) }),
      ]));
      return;
    }
    if (f.loading && !f.items.length) {
      host.append(el("p", { class: "v6-panel__empty", text: "Memuat feed dari katalog publik..." }));
      return;
    }
    if (f.needsPreferences) {
      host.append(emptyState(
        "Preferensi belum tersedia",
        f.message || "Tonton atau impor video dewasa ke Library agar feed ini dapat dipersonalisasi.",
        [
          el("button", {
            class: "v6-btn v6-btn--primary", type: "button", text: "Buka Adults Media Finder",
            onclick: () => switchDiscoverTab("finder"),
          }),
        ]
      ));
      return;
    }
    if (!f.items.length) {
      host.append(emptyState(
        "Tidak ada item",
        f.message || "Katalog publik tidak mengembalikan hasil untuk feed ini.",
        [el("button", { class: "v6-btn", type: "button", text: "Coba lagi", onclick: () => loadFeedItems(f.feedId, true) })]
      ));
      return;
    }

    if (f.message) host.append(el("p", { class: "v6-panel__note", text: f.message }));
    const grid = el("div", { class: "v6-grid" });
    f.items.forEach((item) => grid.append(feedCard(item)));
    host.append(grid);

    if (f.hasMore && f.items.length) {
      host.append(el("div", { class: "v6-panel__empty", style: "text-align:center" },
        el("button", {
          class: "v6-btn", type: "button",
          text: f.loading ? "Memuat..." : "Muat lebih banyak",
          disabled: f.loading,
          onclick: () => loadFeedItems(f.feedId, false, true),
        })
      ));
    }

    const failed = f.providers.filter((row) => row && row.status && row.status !== "ok");
    if (failed.length) {
      host.append(el("p", {
        class: "v6-panel__note",
        text: `Sebagian sumber tidak dapat dimuat: ${failed.map((row) => `${row.label || row.id || "sumber"} (${row.status})`).join(", ")}.`,
      }));
    }
  }

  function renderMovies(host) {
    movieSearchPanel(host);
    renderCuratedFeeds(host);
  }

  function curatedMain(mains, mainId) {
    return (mains || []).find((row) => row && row.id === mainId) || null;
  }

  function renderCuratedFeeds(host) {
    const c = state.discover.curated;
    if (!c.mainsLoaded && !c.mainsLoading && !c.mainsError) loadCuratedFeeds(false);

    const activeMain = curatedMain(c.mains, c.main);
    const activeSub = ((activeMain && activeMain.subs) || []).find((row) => row.id === c.sub) || ((activeMain && activeMain.subs) || [])[0];
    const section = el("section", { class: "v6-tool" },
      el("div", { class: "v6-section-head" },
        el("h2", { class: "v6-section-title", text: "Film Kurasi" }),
        el("span", {
          class: "v6-panel__note",
          text: activeMain ? activeMain.subtitle : "Feed film dari situs kurasi terpilih.",
        }),
        el("span", { style: "flex:1 1 auto" }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button",
          text: (c.loading || c.loadingMore) ? "Memuat..." : "Segarkan feed",
          disabled: c.loading || c.loadingMore || !c.sub,
          onclick: () => loadCuratedItems(c.sub, true),
        }),
        c.sub === "sexiest_porn_db" && activeSub && activeSub.crawl_complete ? el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Enrich metadata katalog",
          disabled: c.loading || c.loadingMore,
          onclick: () => runTask("enrichFilmAdult", "Enrich film-adult"),
        }) : null
      )
    );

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

    // Chip 1: main categories (General Movies / Sexiest Movies of all time).
    const mainChips = el("div", { class: "v6-chips", role: "tablist", "aria-label": "Kategori Film Kurasi" });
    c.mains.forEach((main) => {
      const active = c.main === main.id;
      mainChips.append(el("button", {
        class: "v6-chip" + (active ? " is-active" : ""), type: "button", role: "tab",
        text: main.title, "aria-selected": active ? "true" : "false",
        onclick: () => selectCuratedMain(main.id),
      }));
    });
    section.append(mainChips);

    // Chip 2: sub-categories of the active main category.
    const subs = (activeMain && activeMain.subs) || [];
    if (subs.length) {
      const subChips = el("div", { class: "v6-chips", role: "tablist", "aria-label": "Sub-kategori Film Kurasi" });
      subs.forEach((sub) => {
        const active = c.sub === sub.id;
        subChips.append(el("button", {
          class: "v6-chip" + (active ? " is-active" : ""), type: "button", role: "tab",
          text: sub.title, "aria-selected": active ? "true" : "false",
          title: `${sub.label} - ${sub.item_count || 0} film`,
          onclick: () => selectCuratedSub(sub.id),
        }));
      });
      section.append(subChips);
    }

    if (activeSub) {
      const parts = [activeSub.label];
      if (activeSub.item_count) parts.push(`${numberLabel(activeSub.item_count)} film`);
      if (activeSub.paged || activeSub.crawl_total_pages) {
        const cp = activeSub.crawl_page || 0;
        const ct = activeSub.crawl_total_pages || 0;
        if (ct) parts.push(`crawl halaman ${cp}/${ct}` + (activeSub.crawl_complete ? " selesai" : ""));
      }
      section.append(el("p", {
        class: "v6-panel__note",
        text: parts.join(" - ") + (activeSub.last_error ? ` (${activeSub.last_error})` : ""),
      }));
    }

    if (c.error) {
      section.append(emptyState("Feed kurasi gagal dimuat", c.error, [
        el("button", { class: "v6-btn", type: "button", text: "Coba lagi", onclick: () => loadCuratedItems(c.sub, true) }),
      ]));
      host.append(section);
      return;
    }
    if (c.loading && !c.items.length) {
      section.append(el("p", { class: "v6-panel__empty", text: "Mengambil daftar film dari situs kurasi..." }));
      host.append(section);
      return;
    }
    if (c.sub === "sexiest_porn_db") {
      section.append(curatedFilterPanel(c));
    }
    if (c.loading && !c.items.length) {
      section.append(el("p", { class: "v6-panel__empty", text: "Mengambil daftar film dari situs kurasi..." }));
      host.append(section);
      return;
    }
    if (!c.items.length) {
      const hasFilters = curatedFiltersActive(c);
      section.append(emptyState(
        hasFilters ? "Tidak ada film yang cocok" : "Tidak ada film",
        c.message || (hasFilters
          ? "Coba longgarkan filter atau reset untuk melihat katalog penuh."
          : "Sumber kurasi tidak mengembalikan film untuk sub-kategori ini."),
        [el("button", {
          class: "v6-btn", type: "button",
          text: hasFilters ? "Reset filter" : "Coba lagi",
          onclick: () => (hasFilters ? curatedResetFilters(c) : loadCuratedItems(c.sub, true)),
        })]
      ));
      host.append(section);
      return;
    }

    if (c.message) {
      section.append(el("p", { class: "v6-panel__note", text: c.message }));
    }
    const grid = el("div", { class: "v6-grid" });
    c.items.forEach((item) => grid.append(feedCard(item)));
    section.append(grid);

    if (c.serverPaged && c.resultTotal) {
      section.append(el("p", {
        class: "v6-panel__note",
        text: `${numberLabel(c.items.length)} dari ${numberLabel(c.resultTotal)} film` +
          (c.resultPages > 1 ? ` - halaman ${c.page}/${c.resultPages}` : ""),
      }));
    }
    if (c.hasMore) {
      section.append(el("div", { class: "v6-panel__empty", style: "text-align:center" },
        el("button", {
          class: "v6-btn", type: "button",
          text: c.loadingMore ? "Mengambil batch berikutnya..." : (c.serverPaged ? "Muat halaman berikutnya" : "Muat lebih banyak film"),
          disabled: c.loadingMore,
          onclick: () => loadCuratedItems(c.sub, false, true),
        }),
        el("p", {
          class: "v6-panel__note",
          style: "margin-top:6px",
          text: c.serverPaged
            ? "Halaman berikutnya dibaca dari katalog lokal, tanpa crawl baru."
            : "Batch berikutnya diambil dari sumber asli dan disimpan permanen di katalog lokal.",
        })
      ));
    }

    const failed = (c.providers || []).filter((row) => row && row.status && row.status !== "ok");
    if (failed.length) {
      section.append(el("p", {
        class: "v6-panel__note",
        text: `Sebagian sumber tidak dapat dimuat: ${failed.map((row) => `${row.label || row.id || "sumber"} (${row.status})`).join(", ")}.`,
      }));
    }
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
    const input = el("input", {
      type: "search", class: "v6-input", value: s.q,
      placeholder: "Judul film, mis. Body Heat...", style: "flex:1;min-width:220px",
      "aria-label": "Kata kunci pencarian film",
    });
    const button = el("button", {
      class: "v6-btn v6-btn--primary", type: "button",
      text: s.loading ? "Mencari..." : "Cari film", disabled: s.loading,
    });
    const submit = () => runMovieSearch(input.value);
    button.addEventListener("click", submit);
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") { event.preventDefault(); submit(); }
    });
    section.append(el("div", { class: "v6-inline" }, input, button));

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
      const grid = el("div", { class: "v6-grid" });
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
      s.results = Array.isArray(data.results) ? data.results : [];
      s.providers = Array.isArray(data.providers) ? data.providers : [];
      s.warnings = Array.isArray(data.warnings) ? data.warnings : [];
      s.message = String(data.message || "");
      s.loaded = true;
    } catch (err) {
      s.error = err.message || "Pencarian film gagal.";
      s.results = [];
    } finally {
      s.loading = false;
      if (state.view === "discover" && state.discover.tab === "movies") render();
    }
  }

  // Covers from DNS-hijacked catalogue hosts are served through the local
  // poster proxy (the server resolves them via DoH + a pinned address), so an
  // ISP block page cannot black out the grid. Everything else stays hotlinked.
  function displayImageUrl(url) {
    const raw = String(url || "").trim();
    if (!raw) return "";
    if (/^https:\/\/film-adult\.video\//i.test(raw)) {
      return `/api/discover/poster-proxy?url=${encodeURIComponent(raw)}`;
    }
    return raw;
  }

  // Adult and Indo thumbnails live on tube/scraper hosts whose DNS the ISP
  // sinkholes just as aggressively as the catalogue; route every cover on
  // those surfaces through the local proxy so the grid never goes dark.
  function proxiedImage(url) {
    const raw = String(url || "").trim();
    if (!/^https?:\/\//i.test(raw)) return "";
    return `/api/discover/poster-proxy?url=${encodeURIComponent(raw)}`;
  }

  function feedCard(item) {
    const title = item.title || "Tanpa judul";
    const thumb = displayImageUrl(
      /^https:\/\//i.test(String(item.thumb || item.poster_url || ""))
        ? String(item.thumb || item.poster_url)
        : ""
    );
    const media = el("div", { class: "v6-card__media" },
      el("div", { class: "v6-card__fallback", text: initials(title) })
    );
    if (thumb) {
      const img = el("img", {
        src: thumb, alt: "", loading: "lazy", decoding: "async",
        referrerpolicy: "no-referrer",
      });
      img.addEventListener("error", () => img.remove());
      media.append(img);
    }
    const isMovie = item.media_type === "movie";
    const badges = el("div", { class: "v6-card__badges v6-card__badges--adult" },
      el("span", { class: "v6-badge", text: item.site_label || item.provider || (isMovie ? "Film" : "Adult") })
    );
    const duration = durationLabel(item.duration_sec);
    if (duration) badges.append(el("span", { class: "v6-badge", text: duration }));
    if (isMovie && Number(item.tomato_score) > 0) {
      badges.append(el("span", { class: "v6-badge", text: `Tomat ${Number(item.tomato_score)}%` }));
    }
    badges.append(libraryStatusNode(item, { baseClass: "v6-badge" }));
    media.append(badges);

    const sub = [];
    if (isMovie && item.year) sub.push(String(item.year));
    if (Number(item.rating) > 0) sub.push(`Rating ${Number(item.rating).toFixed(1)}`);
    if (item.views) sub.push(`${numberLabel(item.views)} tayangan`);
    if (item.published) sub.push(String(item.published));

    return el("article", {
      class: "v6-card v6-card--adult v6-card--hover-cover",
      tabindex: "0",
      role: "button",
      "aria-label": `Cek sumber untuk ${title}`,
      title: `Cek sumber untuk ${title}`,
      onclick: () => openFeedItem(item),
      onkeydown: (event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        openFeedItem(item);
      },
    },
      media,
      el("div", { class: "v6-card__body" },
        el("h3", { class: "v6-card__title", text: title }),
        sub.length ? el("div", { class: "v6-card__sub" }, el("span", { text: sub.join(" | ") })) : null
      )
    );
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
    const posterValue = displayImageUrl(
      /^https:\/\//i.test(String(item.thumb || item.poster_url || ""))
        ? String(item.thumb || item.poster_url)
        : ""
    );
    const poster = el("div", { class: "v6-detail__poster" },
      el("div", { class: "v6-card__fallback", text: initials(item.title) })
    );
    if (posterValue) {
      const img = el("img", {
        src: posterValue, alt: "", loading: "lazy", decoding: "async",
        referrerpolicy: "no-referrer",
      });
      img.addEventListener("error", () => img.remove());
      poster.append(img);
    }
    const info = el("div", { class: "v6-detail__info" },
      el("div", { class: "v6-tagrow" },
        el("span", { class: "v6-tag", text: item.site_label || item.provider || (isMovie ? "Film" : "Adult") }),
        isMovie && item.year ? el("span", { class: "v6-tag", text: String(item.year) }) : null,
        isMovie && Number(item.tomato_score) > 0 ? el("span", { class: "v6-tag", text: `Tomat ${Number(item.tomato_score)}%` }) : null,
        Number(item.rating) > 0 ? el("span", { class: "v6-tag", text: `Rating ${Number(item.rating).toFixed(1)}` }) : null,
        item.views ? el("span", { class: "v6-tag", text: `${numberLabel(item.views)} tayangan` }) : null,
        durationLabel(item.duration_sec) ? el("span", { class: "v6-tag", text: durationLabel(item.duration_sec) }) : null
      ),
      el("p", {
        class: "v6-panel__note",
        text: isMovie
          ? "Saat dibuka, TMH memeriksa Cached TorBox, torrent uncached, dan NZB; cover, sinopsis, serta trailer diambil dari TMDB."
          : "Saat dibuka, TMH memeriksa Cached TorBox, torrent uncached, NZB, serta sumber yt-dlp/aria2c dari halaman asli.",
      })
    );
    const sourceHost = el("div");
    sourceHost.append(el("p", { class: "v6-panel__note", text: "Menganalisis sumber... Hasil langsung muncul per bagian." }));
    box.append(el("div", { class: "v6-detail__head" }, poster, info), sourceHost);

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
      const posterUrl = /^https:\/\//i.test(String(data.poster_url || ""))
        ? String(data.poster_url)
        : "";
      const posterBox = host.querySelector(".v6-detail__poster");
      if (posterUrl && posterBox) {
        const existing = posterBox.querySelector("img");
        if (existing) {
          existing.src = posterUrl;
        } else {
          const img = el("img", {
            src: posterUrl, alt: "", loading: "lazy", decoding: "async",
            referrerpolicy: "no-referrer",
          });
          img.addEventListener("error", () => img.remove());
          posterBox.append(img);
        }
        const fallback = posterBox.querySelector(".v6-card__fallback");
        if (fallback) fallback.remove();
      }
    }

    // The list row may ship without a cover while source resolution returns one
    // (TMDB poster, provider thumb). Carry the resolved cover into the download
    // metadata, otherwise the modal shows a cover but the import hint and the
    // Library item lose it.
    const resolvedPoster = String(data.poster_url || data.thumb || "");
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
      sections.push(el("p", {
        class: "v6-panel__note",
        text: `Torrent cached: ${numberLabel(counts.cached || 0)} | Uncached: ${numberLabel(counts.uncached || 0)} | NZB: ${numberLabel(counts.nzb || 0)}.`,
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

    const webdlState = String(data.webdl || "").toLowerCase();
    const canWebdl = !webdlState || webdlState === "ok" || webdlState === "conditional";
    const webdlButton = canWebdl ? el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Simpan ke TorBox Cloud (WebDL)",
    }) : null;
    if (webdlButton) {
      webdlButton.addEventListener("click", async () => {
        webdlButton.disabled = true;
        webdlButton.textContent = "Mengirim...";
        try {
          const feedId = encodeURIComponent(data.feed || state.discover.feeds.feedId);
          const result = await api(
            `/api/adult/feeds/${feedId}/${encodeURIComponent(data.id)}/webdl`,
            jsonBody({})
          );
          toast(result.message || "Link dikirim ke TorBox WebDL.");
          modal.close();
        } catch (err) {
          toast(`Gagal mengirim WebDL: ${err.message}`);
          webdlButton.disabled = false;
          webdlButton.textContent = "Simpan ke TorBox Cloud (WebDL)";
        }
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
    button.addEventListener("click", async () => {
      const action = kind === "usenet"
        ? "mengirim NZB ke TorBox Usenet"
        : (kind === "cached" ? "mengirim torrent cached ke TorBox" : "mengirim torrent uncached ke TorBox");
      if (!await confirmDialog({
        title: "Konfirmasi kirim",
        message: `Lanjut ${action} untuk "${row.title || meta.name || "video ini"}"?`,
        confirmLabel: "Lanjutkan",
        danger: false,
      })) return;
      button.disabled = true;
      button.textContent = "Mengirim...";
      const metadata = {
        ...meta,
        name: row.title || meta.name,
        description: row.title ? `Discovery Feed: ${row.title}` : meta.description,
      };
      try {
        const payload = kind === "usenet"
          ? {
            kind: "usenet", cache_mode: "uncached",
            nzb_indexer: row.indexer, nzb_item_id: row.nzb_item_id,
            title: row.title || meta.name, category: meta.category || "english_adult", metadata,
          }
          : {
            kind: "torrent", cache_mode: kind === "cached" ? "cached" : "uncached",
            magnet: row.magnet, title: row.title || meta.name, category: meta.category || "english_adult",
            metadata, poster_url: /^https:\/\//i.test(String(meta.poster || "")) ? meta.poster : "",
          };
        const result = await api("/api/torbox/add-cached", jsonBody(payload));
        status.textContent = `${result.message || "Dikirim ke TorBox."} Auto-add ke Library berjalan setelah unduhan selesai.`;
        toast(result.message || "Dikirim ke TorBox.");
      } catch (err) {
        const extra = err.data || {};
        const hint = extra.premium
          ? " API key NZBFinder hanya berfungsi pada akun premium."
          : (extra.hint ? ` ${extra.hint}` : "");
        status.textContent = `Gagal: ${err.message}${hint}`;
        toast(`Gagal mengirim: ${err.message}`);
        button.disabled = false;
        button.textContent = kind === "usenet" ? "Kirim NZB" : (kind === "cached" ? "Kirim cached" : "Kirim uncached");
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
      sendButton.addEventListener("click", async () => {
        sendButton.disabled = true;
        sendButton.textContent = "Mengirim...";
        try {
          const result = await api("/api/torbox/webdl/add", jsonBody({
            url: card.original_url || stream.url,
            title: stream.name || meta.name || "Direct Link",
          }));
          sendStatus.textContent = result.message || "Direct Link dikirim ke TorBox. Progress dipantau di status unduhan.";
          sendButton.textContent = "Terkirim";
        } catch (err) {
          sendStatus.textContent = `Gagal mengirim ke TorBox: ${err.message}`;
          sendButton.disabled = false;
          sendButton.textContent = "Kirim ke TorBox";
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

  /* -------------------------------- Series -------------------------------- */

  function seriesGroups() {
    const map = new Map();
    for (const item of state.items) {
      if (!SERIES_CATEGORIES.has(item.content_category)) continue;
      if (!String(item.series_title || "").trim() && item.episode_num == null) continue;
      const key = String(item.series_title || item.title || item.file_name || "").trim().toLowerCase();
      if (!key) continue;
      let group = map.get(key);
      if (!group) {
        group = {
          key,
          title: String(item.series_title || item.title || item.file_name || "Tanpa Judul").trim(),
          category: item.content_category,
          items: [],
          seasons: new Map(),
          watched: 0,
          total: 0,
          missing: 0,
          seasonCount: 0,
          episodeCount: 0,
          posterItem: null,
          year: item.year || null,
        };
        map.set(key, group);
      }
      group.items.push(item);
      group.total += 1;
      if (Number(item.is_watched || 0)) group.watched += 1;
      if (!group.posterItem && posterUrl(item)) group.posterItem = item;
      if (!group.year && item.year) group.year = item.year;

      const sn = Number(item.season_num || 1);
      let season = group.seasons.get(sn);
      if (!season) {
        season = { season: sn, episodes: new Set(), items: [], watched: 0 };
        group.seasons.set(sn, season);
      }
      season.items.push(item);
      const epNum = Number(item.episode_num);
      if (item.episode_num != null && Number.isFinite(epNum)) season.episodes.add(epNum);
      if (Number(item.is_watched || 0)) season.watched += 1;
    }

    // Post-pass: per season, episodes 1..max that are absent are detectable
    // gaps in the library. Episodes beyond max are unknowable without the
    // provider, so the detail panel (episodes-status API) owns official totals.
    for (const group of map.values()) {
      let missing = 0;
      for (const season of group.seasons.values()) {
        const nums = Array.from(season.episodes).sort((a, b) => a - b);
        const max = nums.length ? nums[nums.length - 1] : 0;
        const present = new Set(nums);
        season.missing = [];
        for (let ep = 1; ep <= max; ep++) {
          if (!present.has(ep)) season.missing.push(ep);
        }
        season.total = max;
        missing += season.missing.length;
      }
      group.missing = missing;
      group.seasonCount = group.seasons.size;
      group.episodeCount = Array.from(group.seasons.values())
        .reduce((sum, season) => sum + season.total, 0);
    }

    return Array.from(map.values()).sort((a, b) => a.title.localeCompare(b.title));
  }

  function seriesGroupStatus(group) {
    if (!group) return "unknown";
    return group.missing > 0 ? "missing" : group.episodeCount > 0 ? "complete" : "partial";
  }

  function seriesStatusLabel(status, missing) {
    if (status === "missing") return `${numberLabel(missing)} episode hilang`;
    if (status === "complete") return "Episode berurutan";
    return "Nomor episode tidak diketahui";
  }

  function renderSeriesDownloads(host, data) {
    const rows = [];
    [["active", "Aktif", data.active], ["syncing", "Import", data.syncing], ["imported", "Baru diimpor", data.newly_imported]]
      .forEach(([, label, list]) => {
        (Array.isArray(list) ? list : []).forEach((job) => {
          const progress = Number(job.progress);
          rows.push(row(
            job.title || job.name || label,
            [
              label,
              job.download_state || job.library_message || job.library_stage || "",
              Number.isFinite(progress) && progress > 0 && progress <= 1 ? `${Math.round(progress * 100)}%` : "",
            ].filter(Boolean).join(" · "),
            pill(job.library_stage === "skipped" || job.skipped ? "failed" : (job.download_state || job.library_stage || "idle"))
          ));
        });
      });
    host.replaceChildren(...(rows.length
      ? rows
      : [el("p", { class: "v6-panel__note", text: "Tidak ada unduhan aktif untuk serial ini." })]));
  }

  function renderEpisodeResults(host, data, group, season, onSent) {
    const groups = (data.episodes || []).filter((entry) => (entry.candidates || []).length);
    const torboxReady = Boolean(data.torbox && data.torbox.configured);
    const notes = Array.isArray(data.notes) ? data.notes : [];
    const nodes = [el("p", {
      class: "v6-panel__note",
      text: `${numberLabel(data.cached_count || 0)} cached / ${numberLabel(data.total_checked || 0)} rilis · ${numberLabel(data.elapsed_ms || 0)} ms${notes.length ? ` · ${notes.join(" ")}` : ""}`,
    })];
    if (!groups.length) {
      nodes.push(el("p", {
        class: "v6-panel__empty",
        text: data.total_checked
          ? "Tidak ada rilis magnet/NZB yang cocok untuk episode ini."
          : "Tidak ada rilis ditemukan. Torrent publik bisa sedang sepi; NZB premium (NZBGeek) membantu untuk episode baru.",
      }));
      host.replaceChildren(...nodes);
      return;
    }
    groups.forEach((entry) => {
      const label = entry.episode ? `Episode ${String(entry.episode).padStart(2, "0")}` : (entry.label || "Paket season");
      nodes.push(el("div", { class: "v6-section-head" },
        el("h3", { class: "v6-tool__title", text: label }),
        el("span", { class: "v6-panel__note", text: `${numberLabel(entry.candidates.length)} rilis · ${numberLabel(entry.cached_count || 0)} cached` })
      ));
      entry.candidates.slice(0, 8).forEach((release) => {
        const cacheLabel = release.cached === true ? "CACHED" : release.cached === false ? "UNCACHED" : "CACHE ?";
        nodes.push(row(
          release.title || "Rilis",
          [cacheLabel, release.source, release.seeders != null ? `Seed: ${numberLabel(release.seeders)}` : "", formatBytes(release.size)].filter(Boolean).join(" · "),
          el("button", {
            class: "v6-btn v6-btn--sm" + (release.cached ? " v6-btn--primary" : ""),
            type: "button",
            text: "+ TorBox",
            disabled: !torboxReady,
            title: torboxReady ? "" : "TorBox API key belum diatur",
            onclick: async (e) => {
              const btn = e.currentTarget;
              btn.disabled = true;
              btn.textContent = "Mengirim...";
              try {
                const res = await api("/api/torbox/add-cached", jsonBody({
                  kind: release.kind || "torrent",
                  magnet: release.magnet || "",
                  nzb_url: release.nzb_url || "",
                  nzb_indexer: release.nzb_indexer || "",
                  nzb_item_id: release.nzb_item_id || "",
                  title: release.title || "",
                  series_title: group.title,
                  category: group.category || "tv_show",
                  cache_mode: release.kind === "usenet" ? "uncached" : (release.cached === true ? "cached" : "uncached"),
                  season: Number(season) || 1,
                  episode: Number(release.episode) || null,
                }));
                toast(res.message || "Rilis ditambahkan ke TorBox");
                btn.textContent = "Terkirim";
                if (onSent) onSent();
              } catch (err) {
                toast(err.message);
                btn.disabled = false;
                btn.textContent = "+ TorBox";
              }
            },
          })
        ));
      });
    });
    host.replaceChildren(...nodes);
  }

  function renderSeriesCacheResults(host, data, group, season, onSent) {
    const rows = Array.isArray(data.results) ? data.results : [];
    const nodes = [el("p", {
      class: "v6-panel__note",
      text: `${numberLabel(data.cached_count || 0)} cached / ${numberLabel(data.total_checked || 0)} diperiksa · ${data.is_pro ? "TorBox Pro (Torrent + Usenet)" : "TorBox Standard (Torrent)"}`,
    })];
    if (!rows.length) {
      nodes.push(el("p", { class: "v6-panel__empty", text: "Tidak ada rilis yang cocok di indexer publik untuk episode yang belum ada." }));
      host.replaceChildren(...nodes);
      return;
    }
    rows.forEach((release) => {
      nodes.push(row(
        release.title || "Rilis",
        [
          release.cached ? "CACHED" : "UNCACHED",
          release.kind || "",
          release.source || "",
          release.episode ? `E${String(release.episode).padStart(2, "0")}` : "",
          formatBytes(release.size),
        ].filter(Boolean).join(" · "),
        el("button", {
          class: "v6-btn v6-btn--sm" + (release.cached ? " v6-btn--primary" : ""),
          type: "button",
          text: "+ TorBox",
          onclick: async (e) => {
            const btn = e.currentTarget;
            btn.disabled = true;
            btn.textContent = "Mengirim...";
            try {
              const res = await api("/api/torbox/add-cached", jsonBody({
                kind: release.kind || "torrent",
                magnet: release.magnet || "",
                nzb_url: release.nzb_url || "",
                nzb_indexer: release.nzb_indexer || "",
                nzb_item_id: release.nzb_item_id || "",
                hash: release.hash || "",
                title: release.title || "",
                size: release.size || null,
                source: release.source || "",
                series_title: group.title,
                category: group.category || "tv_show",
                season: Number(season) || 1,
                episode: Number(release.episode) || null,
                cache_mode: release.kind === "usenet" ? "uncached" : (release.cached ? "cached" : "uncached"),
              }));
              toast(res.message || "Rilis ditambahkan ke TorBox");
              btn.textContent = "Terkirim";
              if (onSent) onSent();
            } catch (err) {
              toast(err.message);
              btn.disabled = false;
              btn.textContent = "+ TorBox";
            }
          },
        })
      ));
    });
    host.replaceChildren(...nodes);
  }

  async function openSeriesDetail(group) {
    const box = el("div", null, el("p", { class: "v6-panel__empty", text: "Memuat episode..." }));
    const ctx = { alive: true, pollTimer: null, lastImported: 0, refreshing: false, loadToken: 0 };
    const modal = openModal(group.title, box, () => {
      ctx.alive = false;
      if (ctx.pollTimer) clearInterval(ctx.pollTimer);
    });

    async function load(season) {
      const token = ++ctx.loadToken;
      if (ctx.pollTimer) {
        clearInterval(ctx.pollTimer);
        ctx.pollTimer = null;
      }
      const params = new URLSearchParams({ series_title: group.title, category: group.category });
      if (season) params.set("season", String(season));
      try {
        const data = await api(`/api/series/episodes-status?${params.toString()}`);
        if (!ctx.alive || token !== ctx.loadToken) return;
        const seasonList = Array.isArray(data.seasons) ? data.seasons : [];
        const activeSeasonNum = Number(data.active_season) || 1;
        const activeSeasonInfo = seasonList.find((s) => Number(s.season_number) === activeSeasonNum) || null;
        const officialTotal = Number(data.expected_total) || Number(data.official_episode_count) || 0;
        const presentCount = Array.isArray(data.present_episodes) ? data.present_episodes.length : (data.items || []).length;
        const missing = Array.isArray(data.missing_episodes) ? data.missing_episodes : [];
        const seasonComplete = Boolean(data.is_complete);
        const seasonTotalForBar = officialTotal || Math.max(presentCount, 1);

        const seasonBar = el("div", {
          class: "v6-sd-seasons", role: "tablist", "aria-label": "Pilih season",
        });
        seasonList.forEach((s) => {
          const sn = Number(s.season_number || 1);
          const isActive = sn === activeSeasonNum;
          const official = Number(s.episode_count) || 0;
          const presentHere = (data.items || []).length;
          seasonBar.append(el("button", {
            class: "v6-sd-season" + (isActive ? " is-active" : ""),
            type: "button", role: "tab", "aria-selected": isActive ? "true" : "false",
            onclick: () => load(sn),
          },
            el("span", { class: "v6-sd-season__name", text: s.name || `Season ${sn}` }),
            el("span", {
              class: "v6-sd-season__count",
              text: official ? `${numberLabel(official)} ep` : isActive ? `${numberLabel(presentHere)} ep` : "",
            })
          ));
        });

        const completeness = el("div", { class: "v6-sd-hero" },
          el("div", { class: "v6-sd-hero__poster" },
            posterUrl(group.posterItem)
              ? el("img", { src: posterUrl(group.posterItem), alt: "", loading: "lazy", decoding: "async" })
              : el("div", { class: "v6-card__fallback", text: initials(group.title) })
          ),
          el("div", { class: "v6-sd-hero__info" },
            el("p", { class: "v6-sd-hero__eyebrow", text: CAT_LABELS[group.category] || "Serial" }),
            el("h3", { class: "v6-sd-hero__title", text: group.title }),
            el("p", {
              class: "v6-sd-hero__meta",
              text: [
                group.year ? String(group.year) : "",
                `${numberLabel(seasonList.length)} season`,
                `${numberLabel(group.total)} episode di library`,
              ].filter(Boolean).join(" \u00B7 "),
            }),
            el("div", { class: "v6-sd-hero__bar" },
              el("div", { class: "v6-sd-hero__track" },
                el("span", { style: `width:${pct(presentCount, seasonTotalForBar)}%` })
              ),
              el("span", {
                class: "v6-sd-hero__bar-label",
                text: officialTotal
                  ? `${numberLabel(presentCount)}/${numberLabel(officialTotal)} episode`
                  : `${numberLabel(presentCount)} episode`,
              })
            ),
            el("div", { class: "v6-sd-hero__pills" },
              el("span", {
                class: "v6-sd-pill " + (seasonComplete ? "v6-sd-pill--ok" : "v6-sd-pill--warn"),
                text: seasonComplete ? "Season lengkap" : missing.length
                  ? `${numberLabel(missing.length)} episode hilang`
                  : "Status episode belum lengkap",
              }),
              activeSeasonInfo && activeSeasonInfo.source
                ? el("span", { class: "v6-sd-pill", text: `Sumber: ${activeSeasonInfo.source}` })
                : null,
              data.tmdb_id ? el("span", { class: "v6-sd-pill", text: `TMDb ${data.tmdb_id}` }) : null,
              data.anilist_id ? el("span", { class: "v6-sd-pill", text: `AniList ${data.anilist_id}` }) : null
            )
          )
        );

        const episodeRows = (data.items || []).map((ep) => {
          const tag = episodeTag(ep);
          const watched = truthyFlag(ep.is_watched);
          const pos = Number(ep.watch_position_sec || 0);
          const dur = Number(ep.watch_duration_sec || 0);
          const progress = dur > 0 ? pct(pos, dur) : 0;
          const subs = Array.isArray(ep.subtitle_languages) ? ep.subtitle_languages : [];
          const quality = qualityLabel(ep);

          return el("article", { class: "v6-ep" + (watched ? " is-watched" : "") },
            el("div", { class: "v6-ep__num", "aria-hidden": "true", text: tag || "\u2022" }),
            el("div", { class: "v6-ep__main" },
              el("div", { class: "v6-ep__head" },
                el("h4", { class: "v6-ep__title", text: ep.title || ep.file_name || "Episode" }),
                el("span", { class: "v6-ep__tag", text: tag })
              ),
              el("div", { class: "v6-ep__badges" },
                quality ? el("span", { class: "v6-badge", text: quality }) : null,
                subs.length ? el("span", { class: "v6-badge v6-badge--ok", text: `SUB ${subs.join("/").toUpperCase()}` }) : null,
                watched ? el("span", { class: "v6-badge v6-badge--ok", text: "DITONTON" }) : null,
                progress > 0 ? el("span", { class: "v6-badge v6-badge--warn", text: `${Math.round(progress)}%` }) : null
              ),
              progress > 0 && !watched
                ? el("div", { class: "v6-ep__bar" }, el("span", { style: `width:${progress}%` }))
                : null
            ),
            el("div", { class: "v6-ep__actions" },
              el("button", {
                class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Putar",
                onclick: () => playExternal(ep),
              }),
              el("button", {
                class: "v6-btn v6-btn--sm", type: "button", text: "Browser",
                onclick: () => openBrowserPlayer(ep),
              }),
              el("button", {
                class: "v6-btn v6-btn--sm", type: "button", text: watched ? "Batal" : "Tonton",
                onclick: async () => {
                  const next = watched ? 0 : 1;
                  try {
                    await api(`/api/media/${ep.id}/watched`, jsonBody({ is_watched: next }));
                    await load(data.active_season);
                  } catch (err) { toast(err.message); }
                },
              })
            )
          );
        });

        const allIds = (data.items || []).map((ep) => ep.id);
        const searchHost = el("div", { class: "v6-tool__result" });
        const cacheHost = el("div", { class: "v6-tool__result" });
        const statusHost = el("div", { class: "v6-tool__result" });
        const seasonNumber = () => Number(season) || Number(data.active_season) || 1;
        const refreshDownloads = async (options) => {
          const opts = options || {};
          if (!ctx.alive || ctx.refreshing) return;
          ctx.refreshing = true;
          if (!opts.silent) {
            statusHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Memuat status unduhan..." }));
          }
          try {
            const query = new URLSearchParams({
              series_title: group.title,
              season: String(seasonNumber()),
            });
            const res = await api(`/api/series/download-status?${query.toString()}`);
            if (!ctx.alive) return;
            renderSeriesDownloads(statusHost, res);
            const imported = Array.isArray(res.newly_imported) ? res.newly_imported.length : 0;
            if (imported !== ctx.lastImported) {
              ctx.lastImported = imported;
              if (imported) {
                toast("Episode baru diimpor ke Library; daftar episode dimuat ulang.");
                load(seasonNumber());
              }
            }
          } catch (err) {
            if (!ctx.alive) return;
            if (!opts.silent) {
              statusHost.replaceChildren(el("p", { class: "v6-panel__note", text: err.message }));
            }
          } finally {
            ctx.refreshing = false;
          }
        };
        const startDownloadPoll = () => {
          if (!ctx.alive || ctx.pollTimer) return;
          ctx.pollTimer = setInterval(() => {
            // The series panel mirrors GUI v2: poll only while visible, and let
            // imported episodes refresh the list instead of staying stale.
            if (!document.hidden) refreshDownloads({ silent: true });
          }, 5000);
        };
        const downloadTool = el("details", { class: "v6-sd-details" },
          el("summary", { class: "v6-sd-details__summary", text: "Status unduhan & episode hilang" }),
          el("div", { class: "v6-sd-details__body" },
            el("div", { class: "v6-inline" },
              el("button", {
                class: "v6-btn v6-btn--sm", type: "button", text: "Cek status unduhan",
                onclick: () => refreshDownloads({ silent: false }),
              }),
              el("span", { class: "v6-panel__note", text: "Diperbarui otomatis tiap 5 detik selama panel terbuka." })
            ),
            statusHost,
            missing.length
              ? el("p", { class: "v6-panel__note", text: `Episode belum ada: ${missing.join(", ")}` })
              : null,
            missing.length
              ? el("div", { class: "v6-inline" },
                el("button", {
                  class: "v6-btn v6-btn--sm v6-btn--primary", type: "button",
                  text: `Cari ${missing.length} episode hilang`,
                  onclick: async (e) => {
                    const btn = e.currentTarget;
                    const controller = new AbortController();
                    const cancel = el("button", {
                      class: "v6-btn v6-btn--sm", type: "button", text: "Batal",
                      onclick: () => controller.abort(),
                    });
                    btn.parentElement?.append(cancel);
                    btn.disabled = true;
                    searchHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Mencari TorBox cache, indexer, dan Roxxy..." }));
                    try {
                      const res = await api("/api/series/episode-search", {
                        ...jsonBody({
                        series_title: group.title,
                        category: group.category || "tv_show",
                        season: Number(data.active_season) || 1,
                        episodes: missing,
                        tmdb_id: data.tmdb_id || null,
                        }),
                        signal: controller.signal,
                      });
                      renderEpisodeResults(searchHost, res, group, Number(data.active_season) || 1, refreshDownloads);
                    } catch (err) {
                      searchHost.replaceChildren(el("p", {
                        class: "v6-panel__empty",
                        text: err?.cancelled || err?.name === "AbortError" ? "Pencarian dibatalkan." : err.message,
                      }));
                    } finally {
                      btn.disabled = false;
                      cancel.remove();
                    }
                  },
                }),
                el("button", {
                  class: "v6-btn v6-btn--sm", type: "button", text: "Cek cache TorBox",
                  onclick: async (e) => {
                    const btn = e.currentTarget;
                    btn.disabled = true;
                    cacheHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Memeriksa cache TorBox dan indexer publik..." }));
                    try {
                      const res = await api("/api/series/check-torbox-cache", jsonBody({
                        series_title: group.title,
                        category: group.category || "tv_show",
                        season: Number(data.active_season) || 1,
                        missing_episodes: missing,
                        tmdb_id: data.tmdb_id || null,
                      }));
                      renderSeriesCacheResults(cacheHost, res, group, Number(data.active_season) || 1, refreshDownloads);
                    } catch (err) {
                      cacheHost.replaceChildren(el("p", { class: "v6-panel__empty", text: err.message }));
                    } finally {
                      btn.disabled = false;
                    }
                  },
                })
              )
              : null,
            searchHost,
            cacheHost
          )
        );

        mountAll(box,
          completeness,
          seasonBar,
          seasonBar.children.length ? null : el("p", { class: "v6-panel__note", text: data.status_message || "" }),
          allIds.length
            ? el("div", { class: "v6-sd-bulk" },
              el("button", {
                class: "v6-btn v6-btn--primary", type: "button", text: "Putar semua episode season ini",
                onclick: async () => {
                  try {
                    const res = await api("/api/media/play-batch", jsonBody({ media_ids: allIds, label: `${group.title} S${data.active_season}` }));
                    toast(res.message || "Season dikirim ke player");
                  } catch (err) { toast(err.message); }
                },
              }),
              el("button", {
                class: "v6-btn", type: "button", text: "Tandai season ditonton",
                onclick: async (e) => {
                  const btn = e.currentTarget;
                  btn.disabled = true;
                  try {
                    const results = await Promise.allSettled(
                      allIds.map((id) => api(`/api/media/${id}/watched`, jsonBody({ is_watched: 1 })))
                    );
                    const failed = results.filter((entry) => entry.status === "rejected").length;
                    toast(failed
                      ? `${numberLabel(allIds.length - failed)} episode ditandai, ${numberLabel(failed)} gagal.`
                      : `${numberLabel(allIds.length)} episode ditandai sudah ditonton.`);
                    await load(seasonNumber());
                  } catch (err) {
                    toast(err.message);
                    btn.disabled = false;
                  }
                },
              })
            )
            : null,
          episodeRows.length
            ? el("div", { class: "v6-ep-list" }, ...episodeRows)
            : el("p", { class: "v6-panel__empty", text: "Tidak ada episode pada season ini." }),
          downloadTool
        );
        refreshDownloads();
        startDownloadPoll();
      } catch (err) {
        box.replaceChildren(el("p", { class: "v6-panel__empty", text: err.message }));
      }
    }

    load();
  }

  function seriesProgressItem(group) {
    // The card's "continue" affordance points at the episode the viewer last
    // touched, mirroring Prime Video's resume chip.
    let best = null;
    for (const item of group.items) {
      const pos = Number(item.watch_position_sec || 0);
      if (pos <= 5 || truthyFlag(item.is_watched)) continue;
      if (!best || pos > Number(best.watch_position_sec || 0)) best = item;
    }
    return best;
  }

  function episodeTag(item) {
    if (item.episode_num == null) return "";
    const episode = Number(item.episode_num);
    if (!Number.isFinite(episode) || episode <= 0) return "";
    const season = Number(item.season_num) || 1;
    return `S${String(season).padStart(2, "0")}E${String(episode).padStart(2, "0")}`;
  }

  function seriesCard(group) {
    const status = seriesGroupStatus(group);
    const pUrl = group.posterItem ? posterUrl(group.posterItem) : "";
    const progress = pct(group.watched, Math.max(1, group.total));
    const resumeItem = seriesProgressItem(group);

    const media = el("div", { class: "v6-serie__media" });
    if (pUrl) {
      const img = el("img", { src: pUrl, alt: "", loading: "lazy", decoding: "async" });
      img.addEventListener("error", () => {
        img.remove();
        media.prepend(el("div", { class: "v6-card__fallback", text: initials(group.title) }));
      });
      media.append(img);
    } else {
      media.append(el("div", { class: "v6-card__fallback", text: initials(group.title) }));
    }

    media.append(el("div", { class: "v6-serie__scrim", "aria-hidden": "true" }));

    media.append(el("div", { class: "v6-serie__badges" },
      el("span", { class: "v6-badge", text: CAT_LABELS[group.category] || "Serial" }),
      el("span", {
        class: "v6-badge " + (status === "missing" ? "v6-badge--warn" : status === "complete" ? "v6-badge--ok" : ""),
        text: status === "missing" ? `${numberLabel(group.missing)} HILANG` : status === "complete" ? "LENGKAP" : "TANPA EPISODE",
      })
    ));

    media.append(el("div", { class: "v6-serie__hover" },
      el("span", { class: "v6-serie__play", "aria-hidden": "true", text: "\u25B6" }),
      el("span", {
        class: "v6-serie__hover-label",
        text: resumeItem ? `Lanjut ${episodeTag(resumeItem)}` : "Lihat episode",
      })
    ));

    if (group.total > 0) {
      media.append(el("div", { class: "v6-serie__progress" },
        el("span", { style: `width:${progress}%` })
      ));
    }

    const metaLine = [
      group.year ? String(group.year) : "",
      `${numberLabel(group.seasonCount)} season`,
      `${numberLabel(group.episodeCount)} episode`,
    ].filter(Boolean).join(" \u00B7 ");

    return el("article", {
      class: "v6-card v6-serie",
      tabindex: "0",
      role: "button",
      "aria-label": `${group.title} — ${metaLine}, ${seriesStatusLabel(status, group.missing)}`,
      onclick: () => openSeriesDetail(group),
      onkeydown: (event) => {
        if (event.target !== event.currentTarget) return;
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        openSeriesDetail(group);
      },
    },
      media,
      el("div", { class: "v6-serie__body" },
        el("h3", { class: "v6-serie__title", title: group.title, text: group.title }),
        el("p", { class: "v6-serie__meta", text: metaLine }),
        el("div", { class: "v6-serie__foot" },
          el("span", {
            class: "v6-serie__status v6-serie__status--" + status,
            text: status === "missing"
              ? `${numberLabel(group.missing)} episode hilang`
              : status === "complete" ? "Lengkap 1-" + numberLabel(group.episodeCount) : "Tanpa nomor episode",
          }),
          el("span", {
            class: "v6-serie__watched",
            text: `${numberLabel(group.watched)}/${numberLabel(group.total)}`,
            title: `${numberLabel(group.watched)} dari ${numberLabel(group.total)} episode ditandai ditonton`,
          })
        )
      )
    );
  }

  /* Series rendering migrated to views/series-entry.js. */
  function renderSeries(host) {
    return renderSeriesView(host, seriesContext());
  }

  /* ------------------------------- Playlists ------------------------------ */

  function playlistStorageLabel(item) {
    const source = String(item.source_type || "").toLowerCase();
    if (source === "local") return "Local Disk";
    if (source === "cloud") {
      const kind = String(item.torbox_kind || "torrent").toLowerCase();
      if (kind === "usenet") return "TorBox Usenet";
      if (kind === "webdl") return "TorBox WebDL";
      return "TorBox Torrent";
    }
    return "Sumber tidak dikenal";
  }

  function openPlaylistManager(pl) {
    const box = el("div", { class: "v6-playlist-manager" });
    const modal = openModal(pl.name || "Playlist", box);
    let items = Array.isArray(pl.items) ? pl.items.slice() : [];
    let selection = new Set();
    let busy = false;

    const listHost = el("div", { class: "v6-rowlist v6-playlist-items" });
    const resultHost = el("div");

    const sourceCount = (kind) => items.filter((item) => {
      const source = String(item.source_type || "").toLowerCase();
      return kind === "local" ? source === "local" : source === "cloud";
    }).length;

    const localBox = el("input", { type: "checkbox", checked: true, "aria-label": "Hapus file fisik di Local Disk" });
    const remoteBox = el("input", { type: "checkbox", checked: true, "aria-label": "Hapus file fisik di TorBox Cloud" });
    const localLabel = el("span");
    const remoteLabel = el("span");
    const selectAllBtn = el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Pilih semua" });
    const selectionNote = el("span", { class: "v6-panel__count" });
    const deleteBtn = el("button", {
      class: "v6-btn v6-btn--sm v6-btn--danger", type: "button", text: "Hapus file terpilih",
    });

    const selectedItems = () => items.filter((item) => selection.has(Number(item.id)));

    const syncToolbar = () => {
      const selected = selectedItems().length;
      const allSelected = items.length > 0 && selected === items.length;
      selectionNote.textContent = `${numberLabel(selected)} dari ${numberLabel(items.length)} dipilih`;
      selectAllBtn.textContent = allSelected ? "Bersihkan pilihan" : "Pilih semua";
      selectAllBtn.disabled = busy || items.length === 0;
      localBox.disabled = busy;
      remoteBox.disabled = busy;
      deleteBtn.disabled = busy || selected === 0;
      deleteBtn.textContent = busy ? "Menghapus..." : "Hapus file terpilih";
      localLabel.textContent = `Local Disk (${numberLabel(sourceCount("local"))})`;
      remoteLabel.textContent = `TorBox Cloud (${numberLabel(sourceCount("cloud"))})`;
    };

    const renderList = () => {
      if (!items.length) {
        listHost.replaceChildren(el("p", { class: "v6-panel__empty", text: "Playlist ini belum berisi item." }));
        syncToolbar();
        return;
      }
      listHost.replaceChildren(...items.map((item) => {
        const idNum = Number(item.id);
        const select = el("input", {
          type: "checkbox",
          class: "v6-row__check",
          checked: selection.has(idNum),
          "aria-label": `Pilih ${item.title || item.file_name || "media"}`,
          onchange: (e) => {
            if (e.currentTarget.checked) selection.add(idNum);
            else selection.delete(idNum);
            syncToolbar();
          },
        });
        const removeBtn = el("button", {
          class: "v6-btn v6-btn--sm v6-btn--danger", type: "button", text: "Keluarkan",
          onclick: async (e) => {
            const btn = e.currentTarget;
            btn.disabled = true;
            try {
              await api(`/api/playlists/${pl.id}/items/${item.id}`, { method: "DELETE" });
              toast("Item dikeluarkan dari playlist tanpa menghapus file fisik");
              selection.delete(idNum);
              await reloadItems();
              renderList();
              render();
            } catch (err) {
              toast(err.message);
              btn.disabled = false;
            }
          },
        });
        return row(
          item.title || item.file_name || `Media ${item.id}`,
          [
            CAT_LABELS[item.content_category] || "",
            item.year ? String(item.year) : "",
            formatBytes(item.file_size),
            playlistStorageLabel(item),
          ].filter(Boolean).join(" · "),
          [
            el("label", { class: "v6-check", title: "Pilih untuk hapus file fisik" }, select),
            removeBtn,
          ]
        );
      }));
      syncToolbar();
    };

    const reloadItems = async () => {
      await refreshBootstrap(false);
      const fresh = state.playlists.find((p) => Number(p.id) === Number(pl.id));
      items = fresh && Array.isArray(fresh.items) ? fresh.items.slice() : [];
      const live = new Set(items.map((item) => Number(item.id)));
      selection = new Set([...selection].filter((id) => live.has(id)));
    };

    const renderDeleteResults = (data) => {
      const results = Array.isArray(data.results) ? data.results : [];
      const skipped = results.filter((entry) => !entry.ok && entry.skipped);
      const failed = results.filter((entry) => !entry.ok && !entry.skipped);
      const parts = [`${numberLabel(Number(data.deleted_count) || 0)} dihapus`];
      if (skipped.length) parts.push(`${numberLabel(skipped.length)} dilewati`);
      if (failed.length) parts.push(`${numberLabel(failed.length)} gagal`);
      const notes = [`Hasil hapus fisik: ${parts.join(" · ")}.`];
      if (data.m3u_regenerated) notes.push("M3U playlist sudah diperbarui.");
      if (data.m3u_error) notes.push(data.m3u_error);
      resultHost.replaceChildren(
        el("p", { class: "v6-panel__note", text: notes.join(" ") }),
        ...(skipped.length || failed.length
          ? [el("div", { class: "v6-rowlist" },
            ...skipped.concat(failed).map((entry) => row(
              entry.title || `Media ${entry.media_id}`,
              entry.error || entry.remote_skipped_reason || "Tidak dihapus.",
              pill(entry.skipped ? "idle" : "failed")
            ))
          )]
          : [])
      );
    };

    selectAllBtn.addEventListener("click", () => {
      const allSelected = items.length > 0 && items.every((item) => selection.has(Number(item.id)));
      if (allSelected) selection.clear();
      else items.forEach((item) => selection.add(Number(item.id)));
      renderList();
    });

    deleteBtn.addEventListener("click", async () => {
      if (busy) return;
      const chosen = selectedItems();
      if (!chosen.length) return;
      const isLocal = (item) => String(item.source_type || "").toLowerCase() === "local";
      const isCloud = (item) => String(item.source_type || "").toLowerCase() === "cloud";
      const selectedLocal = chosen.filter(isLocal).length;
      const selectedCloud = chosen.filter(isCloud).length;
      const scopes = [];
      if (localBox.checked && selectedLocal) scopes.push(`Local Disk (${numberLabel(selectedLocal)} item)`);
      if (remoteBox.checked && selectedCloud) scopes.push(`TorBox Cloud (${numberLabel(selectedCloud)} item)`);
      if (!scopes.length) {
        toast("Item terpilih tidak cocok dengan lokasi penyimpanan yang dipilih.");
        return;
      }
      const preview = chosen.slice(0, 3)
        .map((item) => item.title || item.file_name || `Media ${item.id}`)
        .join(", ");
      const more = chosen.length > 3 ? `, +${numberLabel(chosen.length - 3)} lainnya` : "";
      if (!await confirmDialog({
        title: "Hapus file fisik playlist",
        message:
          `Hapus permanen file fisik untuk ${numberLabel(chosen.length)} item playlist?\n` +
          `Target: ${scopes.join(" + ")}.\n` +
          `${preview}${more}\n\n` +
          "File pada penyimpanan terpilih dan record Library akan dihapus. Tindakan ini tidak bisa dibatalkan.",
        confirmLabel: "Hapus permanen",
      })) return;

      busy = true;
      box.classList.add("is-busy");
      resultHost.replaceChildren();
      syncToolbar();
      try {
        const data = await api(`/api/playlists/${pl.id}/delete-physical`, jsonBody({
          media_ids: chosen.map((item) => Number(item.id)),
          delete_local: localBox.checked,
          delete_remote: remoteBox.checked,
        }));
        renderDeleteResults(data);
        await reloadItems();
        const failing = new Set(
          (Array.isArray(data.results) ? data.results : [])
            .filter((entry) => !entry.ok && !entry.skipped)
            .map((entry) => Number(entry.media_id))
        );
        selection = new Set(items
          .map((item) => Number(item.id))
          .filter((id) => failing.has(id)));
        renderList();
        render();
        toast(data.message || "Hapus fisik selesai.");
      } catch (err) {
        toast(err.message);
      } finally {
        busy = false;
        box.classList.remove("is-busy");
        syncToolbar();
      }
    });

    box.append(
      el("div", { class: "v6-playlist-toolbar" },
        selectAllBtn,
        selectionNote,
        el("span", { style: "flex:1 1 auto" }),
        el("label", { class: "v6-check" }, localBox, localLabel),
        el("label", { class: "v6-check" }, remoteBox, remoteLabel),
        deleteBtn
      ),
      el("p", { class: "v6-panel__note", text: "Pilih item lalu tentukan target hapus fisik. Item dari Local Disk hanya terpengaruh opsi Local Disk, item TorBox hanya terpengaruh opsi TorBox Cloud." }),
      resultHost,
      listHost
    );

    renderList();
    return modal;
  }

  /* Playlists rendering migrated to views/playlists-entry.js. */
  function renderPlaylists(host) {
    return renderPlaylistsView(host, playlistsContext());
  }

  /* ------------------------------- Downloads ------------------------------ */

  async function loadDownloads() {
    if (state.downloads.loading) return;
    state.downloads.loading = true;
    const jobs = await Promise.allSettled([
      api("/api/torbox/watch-status?consume_imported=0"),
      api("/api/task/status"),
      api("/api/roxxy/local/queue"),
      api("/api/roxxy/library-queue"),
    ]);
    const [watch, task, queue, library] = jobs;
    if (watch.status === "fulfilled") state.downloads.watch = watch.value;
    if (task.status === "fulfilled") {
      state.downloads.task = task.value.task || null;
      if (task.value.task) state.task = task.value.task;
      syncTaskChip();
      if (state.task && state.task.running) startTaskWatch();
    }
    if (queue.status === "fulfilled") state.downloads.queue = queue.value.jobs || [];
    if (library.status === "fulfilled") state.downloads.library = library.value.tasks || [];
    const failures = jobs.filter((x) => x.status === "rejected");
    state.downloads.error = failures.length
      ? (failures.length === jobs.length ? "Gagal memuat status unduhan." : `${failures.length} sumber status gagal dimuat.`)
      : "";
    state.downloads.loading = false;
    state.downloads.lastLoaded = Date.now();
    if (state.view === "downloads") render();
  }

  function startDownloadsPoll() {
    stopDownloadsPoll();
    state.downloads.timer = setInterval(() => {
      if (state.view !== "downloads") { stopDownloadsPoll(); return; }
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

  function torboxPanel() {
    const data = state.downloads.watch;
    const active = data && Array.isArray(data.active) ? data.active : [];
    const syncing = data && Array.isArray(data.syncing) ? data.syncing : [];
    const imported = data && Array.isArray(data.newly_imported) ? data.newly_imported : [];
    const rows = [];
    for (const item of active) {
      rows.push(row(
        item.title || "TorBox item",
        [item.source_label, item.category, (item.kind || "").toUpperCase(), item.download_state || "queued"].filter(Boolean).join(" · "),
        el("div", { class: "v6-row__meter" },
          progressBar(normalizeProgress(item.progress)),
          el("span", { class: "v6-meterline__val", text: `${Math.round(normalizeProgress(item.progress))}%` })
        )
      ));
    }
    for (const item of syncing) {
      rows.push(row(
        item.title || "TorBox item",
        [item.source_label, item.category, item.library_stage || "import", item.library_message || "Menyiapkan Library..."].filter(Boolean).join(" · "),
        pill("downloading")
      ));
    }
    for (const item of imported) {
      rows.push(row(
        item.title || "Item baru",
        [item.source_label, item.category, item.library_message || "Baru diimpor ke Library"].filter(Boolean).join(" · "),
        item.library_stage === "skipped" || item.skipped ? pill("failed") : pill("completed")
      ));
    }
    return panel(
      "TorBox Cloud",
      [],
      rows.length ? el("div", { class: "v6-rowlist" }, ...rows) : el("p", { class: "v6-panel__empty", text: "Tidak ada unduhan TorBox yang dipantau saat ini." }),
      `${numberLabel(data ? data.active_count || 0 : 0)} aktif`
    );
  }

  function localQueuePanel() {
    const jobs = Array.isArray(state.downloads.queue) ? state.downloads.queue : [];
    const activeJobs = jobs.filter((job) => ["queued", "downloading", "starting"].includes(String(job.status || "").toLowerCase()));
    const failedJobs = jobs.filter((job) => String(job.status || "").toLowerCase() === "failed");
    const rows = jobs.map((job) => {
      const status = String(job.status || "idle").toLowerCase();
      const attempts = Number(job.attempts) || 0;
      const progress = normalizeProgress(job.progress);
      const trailing = el("div", { class: "v6-row__meter" },
        pill(status),
        status === "downloading" || (progress > 0 && progress < 100)
          ? el("div", { class: "v6-meterline" },
            progressBar(progress),
            el("span", { class: "v6-meterline__val", text: `${Math.round(progress)}%` })
          )
          : null,
        ROXXY_CANCELABLE.has(status)
          ? el("button", {
            class: "v6-btn v6-btn--sm", type: "button", text: "Batal",
            onclick: async (e) => {
              const btn = e.currentTarget;
              if (!await confirmDialog({
                title: "Batalkan unduhan",
                message: "Batalkan unduhan ini? Proses downloader dihentikan.",
                confirmLabel: "Batalkan unduhan",
              })) return;
              btn.disabled = true;
              try {
                await api(`/api/roxxy/local/cancel/${encodeURIComponent(job.id)}`, jsonBody({}));
                toast("Download dibatalkan.");
                loadDownloads();
              } catch (err) {
                toast(`Gagal membatalkan: ${err.message}`);
                btn.disabled = false;
              }
            },
          })
          : null,
        status === "failed" && attempts < 3
          ? el("button", {
            class: "v6-btn v6-btn--sm", type: "button",
            text: attempts ? `Coba ulang (${attempts}/3)` : "Coba ulang",
            onclick: async (e) => {
              const btn = e.currentTarget;
              btn.disabled = true;
              try {
                await api(`/api/roxxy/local/retry/${job.id}`, jsonBody({}));
                toast("Download dicoba ulang");
                loadDownloads();
              } catch (err) {
                toast(err.message);
                btn.disabled = false;
              }
            },
          })
          : null,
        status === "failed" && attempts >= 3
          ? el("span", { class: "v6-panel__note", text: "Batas 3 percobaan" })
          : null
      );
      return row(
        job.title || job.filename || "Unduhan lokal",
        [
          job.filename,
          job.engine_active || job.engine,
          job.message,
          attempts ? `Percobaan ${attempts}/3` : "",
          job.library_status ? `Library: ${job.library_status}` : "",
          job.library_message || "",
        ].filter(Boolean).join(" · "),
        trailing
      );
    });
    return panel(
      "Unduhan lokal",
      [el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Bersihkan riwayat",
        disabled: !jobs.length,
        onclick: async () => {
          if (!await confirmDialog({
            title: "Bersihkan riwayat",
            message: "Bersihkan riwayat unduhan lokal yang sudah selesai? Job aktif tetap dipertahankan.",
            confirmLabel: "Bersihkan",
            danger: false,
          })) return;
          try {
            const data = await api("/api/roxxy/local/clear", jsonBody({}));
            toast(`Riwayat dibersihkan (${data.removed || 0} job)`);
            loadDownloads();
          } catch (err) { toast(err.message); }
        },
      })],
      rows.length ? el("div", { class: "v6-rowlist" }, ...rows) : el("p", { class: "v6-panel__empty", text: "Belum ada unduhan lokal di sesi ini." }),
      `${numberLabel(activeJobs.length)} aktif · ${numberLabel(failedJobs.length)} gagal · ${numberLabel(jobs.length)} job`
    );
  }

  function libraryQueuePanel() {
    const tasks = Array.isArray(state.downloads.library) ? state.downloads.library : [];
    const rows = tasks.slice(0, 12).map((task) => row(
      task.title || task.file_name || "Tugas Library",
      [task.jav_code || task.code_id || "", formatBytes(task.file_size), task.message || task.error_message || ""].filter(Boolean).join(" · "),
      pill(task.status || "idle")
    ));
    return panel(
      "Antrean Library (D1/D2/D3)",
      [],
      rows.length ? el("div", { class: "v6-rowlist" }, ...rows) : el("p", { class: "v6-panel__empty", text: "Belum ada tugas Library." }),
      `${numberLabel(tasks.length)} tugas`
    );
  }

  /* Downloads rendering migrated to views/downloads-entry.js. */
  function renderDownloads(host) {
    return renderDownloadsView(host, downloadsContext());
  }

  /* ----------------------------- Intelligence ----------------------------- */

  async function loadIntelligence(force) {
    const intel = state.intelligence;
    if (intel.loading || (!force && intel.data && Date.now() - intel.loadedAt < 30000)) return;
    intel.loading = true;
    intel.error = "";
    render();
    const [main, deletions] = await Promise.allSettled([
      api("/api/library-intelligence"),
      api("/api/library-intelligence/deletions?days=7&limit=30"),
    ]);
    if (main.status === "fulfilled") {
      intel.data = main.value;
    } else {
      intel.error = (main.reason && main.reason.message) || "Gagal memuat Library Intelligence.";
    }
    if (deletions.status === "fulfilled") {
      intel.deletions = deletions.value;
      intel.deletionsError = "";
    } else {
      intel.deletionsError = (deletions.reason && deletions.reason.message) || "Gagal memuat laporan penghapusan.";
    }
    intel.loadedAt = Date.now();
    intel.loading = false;
    render();
  }

  function openLibrarySearch(keyword) {
    state.q = String(keyword || "").trim();
    state.cat = "all";
    recordSearch(state.q, "library");
    const input = document.getElementById("v6-search-input");
    if (input) input.value = state.q;
    showView("library");
  }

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
    return el("div", { class: "v6-dash__head" },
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

  async function loadSettings(force) {
    const s = state.settings;
    if (s.loading || (s.data && !force)) return;
    s.loading = true;
    s.error = "";
    render();
    try {
      applySettingsData(await api("/api/settings"));
    } catch (err) {
      s.error = err.message;
    } finally {
      s.loading = false;
      if (state.view === "settings") render();
    }
  }

  async function saveSettings() {
    const s = state.settings;
    if (s.saving || !s.data) return;
    const defaults = s.data.default_paths || {};
    const payload = {
      local_scan_paths: s.localPaths.split(/\r?\n/).map((x) => x.trim()).filter(Boolean),
      local_download_path: (s.downloadPath || "").trim(),
      media_player: s.player,
      vlc_path: s.playerPaths.vlc || defaults.vlc || "",
      mpv_path: s.playerPaths.mpv || defaults.mpv || "",
      custom_player_path: s.playerPaths.custom || "",
      custom_player_args: (s.customArgs || "").trim(),
      indonesian_enabled: s.indonesian,
      newznab_url: (s.indexerDrafts.newznabUrl || "").trim(),
      prowlarr_url: (s.indexerDrafts.prowlarrUrl || "").trim(),
    };
    for (const field of SECRET_FIELDS) {
      const value = (s.keyDrafts[field.draft] || "").trim();
      if (value) payload[field.setting] = value;
    }
    const tmdbDraft = String(s.tmdbDraft || "").trim();
    if (tmdbDraft) payload.tmdb_api_key = tmdbDraft;

    s.saving = true;
    render();
    try {
      const saved = await api("/api/settings", jsonBody(payload));
      applySettingsData(await api("/api/settings"));
      if (saved.repair_hint) toast(saved.repair_hint);
      else if (saved.warnings && saved.warnings.length) toast(saved.warnings[0]);
      else toast("Pengaturan disimpan");
      await refreshBootstrap(false);
    } catch (err) {
      toast(err.message);
    } finally {
      s.saving = false;
      if (state.view === "settings") render();
    }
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
        const btn = e.currentTarget;
        const value = String(valueOf() || "").trim();
        if (!value && !hasSaved) {
          toast("Isi key baru dulu untuk diuji.");
          return;
        }
        btn.disabled = true;
        try {
          const probePayload = { setting, value };
          if (urlOf) probePayload.url = String(urlOf() || "").trim();
          const data = await api("/api/settings/test-key", jsonBody(probePayload));
          const shapeNote = data.key_shape
            ? ` Bentuk: ${data.key_shape}, ${data.key_length} karakter${data.cleaned ? " (input dibersihkan dulu)" : ""}.`
            : "";
          if (data.valid === true) toast((data.message || "Key valid.") + shapeNote);
          else if (data.valid === false) toast((data.message || "Key ditolak.") + shapeNote);
          else toast((data.message || "Key belum dapat dipastikan.") + shapeNote);
        } catch (err) {
          toast(err.message);
        } finally {
          btn.disabled = false;
        }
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
      if (row.cooldown_seconds) parts.push(`jeda ${numberLabel(row.cooldown_seconds)} dtk`);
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
    const issues = rows.filter((r) => ["auth_error", "error", "degraded", "cooldown"].includes(r.status)).length;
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

  function roxxyCategoryForSource(source) {
    return ROXXY_CATEGORY[String(source || "").toLowerCase()] || "";
  }

  function roxxyCatalogKey(catalog) {
    return `${catalog.source || "english_adult"}:${catalog.type}:${catalog.id}`;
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
    return Boolean(roxxyCatalogExtra(catalog, "search"));
  }

  function roxxyGenreInfo(catalog) {
    const extra = roxxyCatalogExtra(catalog, "genre");
    const options = extra && Array.isArray(extra.options) ? extra.options.filter(Boolean) : [];
    return { options, required: Boolean(extra && extra.isRequired) };
  }

  function roxxyRequiredGenre(catalog) {
    const info = roxxyGenreInfo(catalog);
    return info.required ? (info.options[0] || "") : "";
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
    const hints = (item && item.behaviorHints) || {};
    const values = [
      item && item.file_size, item && item.filesize, item && item.fileSize,
      item && item.video_size, item && item.videoSize, item && item.size,
      hints.videoSize, hints.fileSize,
    ];
    for (const value of values) {
      if (typeof value === "number" && Number.isFinite(value) && value > 0) return value;
      const match = String(value || "").match(/([\d.,]+)\s*(bytes?|[KMGT]i?B)?\b/i);
      if (!match) continue;
      const amount = Number(match[1].replace(/,/g, ""));
      const unit = (match[2] || "").toLowerCase();
      const power = { "": 0, b: 0, byte: 0, bytes: 0, kb: 1, kib: 1, mb: 2, mib: 2, gb: 3, gib: 3, tb: 4, tib: 4 }[unit];
      if (Number.isFinite(amount) && power !== undefined && amount > 0) return amount * (1024 ** power);
    }
    const description = String((item && item.description) || "");
    const described = description.match(/(?:file\s*)?size\s*[:：]\s*([\d.,]+\s*(?:bytes?|[KMGT]i?B))/i);
    if (described) return roxxyFileSizeBytes({ size: described[1] });
    return 0;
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
    const list = items.slice();
    switch (state.roxxy.sort) {
      case "recent":
        return list.sort((a, b) =>
          (roxxyCardReleaseTs(b) - roxxyCardReleaseTs(a))
          || (roxxyFileSizeBytes(b) - roxxyFileSizeBytes(a)));
      case "size":
        return list.sort((a, b) =>
          (roxxyFileSizeBytes(b) - roxxyFileSizeBytes(a))
          || (roxxyCardReleaseTs(b) - roxxyCardReleaseTs(a))
          || String(a.name || "").localeCompare(String(b.name || ""), "id"));
      case "title":
        return list.sort((a, b) => String(a.name || "").localeCompare(String(b.name || ""), "id"));
      case "year":
        return list.sort((a, b) => (Number(roxxyCardYear(b)) || 0) - (Number(roxxyCardYear(a)) || 0));
      case "rating":
        return list.sort((a, b) => (Number(roxxyCardRating(b)) || 0) - (Number(roxxyCardRating(a)) || 0));
      default:
        return list;
    }
  }

  function roxxyHistoryDate(value) {
    if (!value) return "";
    const date = new Date(String(value).replace(" ", "T"));
    return Number.isNaN(date.getTime())
      ? String(value)
      : date.toLocaleString("id-ID", { dateStyle: "medium", timeStyle: "short" });
  }

  function roxxyHistoryReason(reason) {
    if (reason === "physical_delete") return "file dihapus";
    if (reason === "missing_local_file") return "file lokal hilang atau mungkin dipindahkan";
    if (reason === "missing_cloud_file") return "file sudah tidak ada di TorBox Cloud";
    if (reason === "record_delete") return "record dihapus dari Library";
    return "pernah ada di Library";
  }

  async function loadRoxxyManifest(force) {
    const r = state.roxxy;
    if (r.loading) return;
    r.loading = true;
    r.error = "";
    render();
    try {
      const data = await api("/api/roxxy/manifest");
      r.catalogs = Array.isArray(data.catalogs) ? data.catalogs : [];
      const received = Array.isArray(data.sources) && data.sources.length
        ? data.sources
        : ROXXY_SOURCES.map((source) => ({ key: source.key, label: source.label, configured: false, catalog_count: 0 }));
      r.sources = received.map((source) => Object.assign({}, source, {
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

    const media = el("div", { class: "v6-poster-card__media" });
    if (poster) {
      const img = el("img", { src: poster, alt: "", loading: "lazy", decoding: "async", referrerpolicy: "no-referrer" });
      img.addEventListener("error", () => {
        img.remove();
        media.prepend(el("div", { class: "v6-poster-card__fallback", text: initials(title) }));
      });
      media.append(img);
    } else {
      media.append(el("div", { class: "v6-poster-card__fallback", text: initials(title) }));
    }

    const badges = el("div", { class: "v6-poster-card__badges" },
      el("span", { class: "v6-badge", text: item.jav_code || item.id || "Video" }),
      el("span", { class: "v6-badge v6-poster-card__source", text: sourceLabel })
    );
    badges.append(libraryStatusNode(item, { className: "v6-poster-card__library" }));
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
    const wasInLibrary = !inLibrary && Boolean(meta.was_in_library);
    const matched = inLibrary ? (meta.library_match || {}) : {};
    const wasMatched = wasInLibrary ? (meta.was_library_match || {}) : {};
    const date = roxxyHistoryDate(wasMatched.deleted_at);
    return el("span", {
      class: "v6-tag " + (inLibrary ? "v6-tag--ok" : wasInLibrary ? "v6-tag--warn" : ""),
      text: inLibrary
        ? "✓ IN LIBRARY"
        : wasInLibrary ? `WAS IN LIBRARY${date ? ` · ${date}` : ""}` : "NOT IN LIBRARY",
      title: inLibrary
        ? `Sudah ada di Library: ${matched.title || matched.file_name || "item"}`
        : wasInLibrary
          ? `${roxxyHistoryReason(wasMatched.delete_reason)}${date ? ` (${date})` : ""}`
          : "Belum ada di Library",
    });
  }

  function roxxyDownloadMeta(meta, episode) {
    if (!meta) return {};
    if (!episode) return Object.assign({}, meta);
    const seriesName = meta.name || "";
    const label = episode.label || (episode.episode ? `E${episode.episode}` : "");
    const name = [seriesName, label, episode.display_title || ""].filter(Boolean).join(" - ");
    const base = Object.assign({}, meta);
    delete base.videos;
    delete base.series;
    delete base.links;
    return Object.assign(base, {
      name,
      title: name,
      series_title: seriesName,
      season_num: episode.season_group,
      episode_num: episode.episode,
      episode_title: episode.title || "",
      episode_id: episode.id,
      id: episode.id,
      in_library: Boolean(episode.in_library),
      library_match: episode.library_match || null,
    });
  }

  function roxxyPlayableSubtitles(subtitles) {
    const tracks = [];
    const seen = new Set();
    (Array.isArray(subtitles) ? subtitles : []).forEach((entry) => {
      if (!entry) return;
      const url = String(entry.url || entry.vtt_url || entry.subtitle_url || "").trim();
      const rawLang = String(entry.lang || entry.language || entry.langName || entry.name || "").trim();
      const language = rawLang.toLowerCase();
      if (!url || !language || seen.has(language)) return;
      seen.add(language);
      tracks.push({
        url,
        lang: language,
        label: String(entry.label || entry.name || rawLang || language).slice(0, 64),
      });
    });
    return tracks;
  }

  let hlsScriptPromise = null;

  function playbackUrlShape(raw) {
    let url = String(raw || "");
    // Indo-site proxy URLs carry the real media target percent-encoded in
    // the ``url`` query param, so the raw proxy string hides the extension
    // (``.mp4%3Flang%3Den`` never matches the plain-extension regexes). Only
    // that one same-origin route is unwrapped; foreign links are left alone.
    if (!url.includes("/api/adult/indo-site/stream?")) return url;
    const match = url.match(/[?&]url=([^&]+)/i);
    if (match) {
      try { url = decodeURIComponent(match[1]); } catch (_) { /* keep proxy form */ }
    }
    return url;
  }

  function playbackKind(result, stream) {
    if (result && result.is_hls === true) return "hls";
    if (result && result.is_hls === false && !result.hls_unknown) return "progressive";
    if (stream && stream.is_hls === true) return "hls";
    if (stream && stream.is_hls === false) return "progressive";
    const url = playbackUrlShape((result && result.url) || (stream && stream.url) || "");
    if (/\.m3u8(?:[?#]|$)/i.test(url)) return "hls";
    if (/\.(?:mp4|m4v|webm|mov|mkv|avi|wmv|flv|mpd)(?:[?#]|$)/i.test(url)) return "progressive";
    const label = String((stream && (stream.name || stream.title)) || "");
    if (/\bhls\b/i.test(label)) return "hls";
    return "unknown";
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
    const title = (downloadMeta && downloadMeta.name) || (stream && stream.name) || "Video Feeds";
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
    const run = async (mode) => {
      if (busy) return;
      busy = true;
      buttons.forEach((button) => { button.disabled = true; });
      try {
        await launchRoxxyPlayer(
          stream,
          mode,
          downloadMeta,
          subtitles,
          subtitleSelect ? subtitleSelect.value : "",
          status,
        );
      } finally {
        busy = false;
        buttons.forEach((button) => { if (button.isConnected) button.disabled = false; });
      }
    };
    buttons[0].addEventListener("click", () => run("web"));
    buttons[1].addEventListener("click", () => run("vlc"));
    buttons[2].addEventListener("click", () => run("mpv"));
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
    const ctx = { alive: true };
    const modal = openModal(item.name || "Roxxy", box, () => {
      ctx.alive = false;
      if (ctx.timer) clearInterval(ctx.timer);
    });
    box.append(el("p", { class: "v6-panel__note", text: "Memuat metadata dan sumber video..." }));

    (async () => {
      const type = item._roxxyType || "movie";
      const source = item._roxxySource || state.roxxy.source || "english_adult";
      try {
        const data = await api(`/api/roxxy/meta/${encodeURIComponent(type)}/${encodeURIComponent(item.id)}${roxxyQuery(source)}`);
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
    const posterValue = proxiedImage(meta.poster || "");
    const description = String(meta.description || "").trim();
    const runtime = typeof meta.runtime === "number"
      ? roxxyCardRuntime({ runtime: meta.runtime })
      : String(meta.runtime || "");

    const poster = el("div", { class: "v6-detail__poster" },
      el("div", { class: "v6-card__fallback", text: initials(meta.name) })
    );
    if (posterValue) {
      const img = el("img", { src: posterValue, alt: "", loading: "lazy", decoding: "async", referrerpolicy: "no-referrer" });
      img.addEventListener("error", () => img.remove());
      poster.append(img);
    }

    const tags = el("div", { class: "v6-tagrow" },
      el("span", { class: "v6-tag", text: sourceLabel }),
      meta.jav_code ? el("span", { class: "v6-tag", text: meta.jav_code }) : null,
      roxxyCardYear(meta) ? el("span", { class: "v6-tag", text: roxxyCardYear(meta) }) : null,
      runtime ? el("span", { class: "v6-tag", text: runtime }) : null,
      meta.studio ? el("span", { class: "v6-tag", text: meta.studio }) : null,
      roxxyLibraryBadge(meta)
    );
    const info = el("div", { class: "v6-detail__info" },
      tags,
      el("h2", { class: "v6-detail__title", text: meta.name || "Tanpa judul" }),
      description
        ? el("p", { class: "v6-hero__plot", text: description })
        : el("p", { class: "v6-panel__note", text: "Sinopsis belum tersedia." }),
      Array.isArray(meta.genres) && meta.genres.length
        ? el("div", { class: "v6-tagrow" },
          ...meta.genres.filter(Boolean).slice(0, 8).map((genre) => el("span", { class: "v6-tag", text: genre })))
        : null
    );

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
        const data = await api("/api/torbox/watch-status?consume_imported=0");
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
        const data = await api(`/api/roxxy/streams/${encodeURIComponent(target._roxxyType || meta._roxxyType)}/${encodeURIComponent(target.id)}${roxxyQuery(source)}`);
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
            onclick: () => loadStreams(target, downloadMeta, sectionLabel),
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
      el("div", { class: "v6-detail__head" }, poster, info),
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
        submit.disabled = true;
        submit.textContent = "Mengirim...";
        try {
          const data = await api("/api/torbox/webdl/add", jsonBody({
            provider,
            provider_id: downloadMeta.id,
            title: downloadMeta.name || meta.name || "Roxxy",
            poster_url: posterValue,
            metadata: downloadMeta,
            subtitles: streamState.subtitles,
            category,
          }));
          note.textContent = data.message || "Halaman dikirim ke TorBox WebDL.";
          toast(data.message || "Halaman dikirim ke TorBox WebDL.");
          modal.close();
        } catch (err) {
          note.textContent = `Gagal mengirim: ${err.message}`;
          toast(`Gagal mengirim: ${err.message}`);
        } finally {
          submit.disabled = false;
          submit.textContent = "Simpan ke TorBox Cloud (WebDL)";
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

    submit.addEventListener("click", async () => {
      const url = urlInput.value.trim();
      if (!url) {
        result.textContent = "Tautan wajib diisi.";
        urlInput.focus();
        return;
      }
      submit.disabled = true;
      submit.textContent = "Mengirim...";
      result.textContent = "Mengirim tautan ke TorBox...";
      try {
        const data = await api("/api/torbox/webdl/add", jsonBody({
          url,
          title: titleInput.value.trim(),
          category: "",
        }));
        result.textContent = data.message || "Tautan dikirim ke TorBox WebDL. Unduhan dipantau otomatis.";
        toast(data.message || "Tautan dikirim ke TorBox WebDL.");
        setTimeout(() => modal.close(), 900);
      } catch (err) {
        result.textContent = `Gagal mengirim: ${err.message}`;
        toast(`WebDL gagal: ${err.message}`);
      } finally {
        submit.disabled = false;
        submit.textContent = "Kirim ke TorBox WebDL";
      }
    });
  }

  function openRoxxySettings() {
    const box = el("div", { class: "v6-settings" });
    const modal = openModal("Pengaturan Roxxy", box);
    box.append(el("p", { class: "v6-panel__note", text: "Memuat konfigurasi Video Feeds..." }));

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
      save.addEventListener("click", async () => {
        const manifests = {};
        ROXXY_SOURCES.forEach((source) => {
          const value = (inputs[source.key].value || "").trim();
          if (value) manifests[source.key] = value;
        });
        save.disabled = true;
        save.textContent = "Menyimpan...";
        try {
          const result = await api("/api/roxxy/config", jsonBody({ manifests }));
          note.textContent = result.message || "Konfigurasi Roxxy disimpan.";
          toast(result.message || "Konfigurasi Roxxy disimpan.");
          modal.close();
          state.roxxy.loaded = false;
          state.roxxy.items = [];
          state.roxxy.catalogs = [];
          state.roxxy.sources = [];
          loadRoxxyManifest(true);
        } catch (err) {
          note.textContent = `Gagal menyimpan: ${err.message}`;
        } finally {
          save.disabled = false;
          save.textContent = "Simpan konfigurasi";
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
    host.append(el("div", { class: "v6-section-head" },
      el("div", null,
        el("h2", { class: "v6-section-title", text: "Roxxy" }),
        el("p", { class: "v6-panel__note", text: "Video Feeds, katalog, dan sumber unduhan dalam satu tampilan native." })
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
      host.append(el("p", { class: "v6-panel__empty", text: "Memuat manifest Video Feeds..." }));
      return;
    }
    if (!r.loading && !r.sources.some((source) => source.configured)) {
      host.append(emptyState(
        "Roxxy belum dikonfigurasi",
        "Tambahkan minimal satu Manifest URL addon Video Feeds, lalu segarkan katalog.",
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
      host.append(adultGateNode("Video Feeds 18+"));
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
      qualityLabel, truthyFlag, render, openBrowserPlayer, playExternal,
      CAT_LABELS, SERIES_CATEGORIES,
    };
  }

  function downloadsContext() {
    return {
      state, api, el, jsonBody, render, toast, panel, row, pill,
      progressBar, numberLabel, pct, formatBytes, normalizeProgress,
      syncTaskChip, startTaskWatch, runTask, loadDownloads, setButtonBusy,
      stageChips, TASKS, ROXXY_CANCELABLE, confirmDialog,
      dashWrap, dashHead, dashGrid, dashCol, miniStats, miniStat,
    };
  }

  function settingsContext() {
    return {
      state, api, el, jsonBody, render, toast, panel, row, numberLabel,
      openModal, confirmDialog, refreshBootstrap, settingsField,
      dashWrap, dashHead, dashGrid, dashCol,
      SECRET_FIELDS, PLAYER_LABELS, TMDB_DOCS_URL,
    };
  }

  function intelligenceContext() {
    return {
      state, api, el, render, toast, panel, row, pill, emptyState,
      numberLabel, confirmDialog, openMediaDetail,
      discoveryDateLabel, discoveryRemovalReason, recordSearch, showView,
      dashWrap, dashHead, dashGrid, dashCol, miniStats, miniStat,
    };
  }

  function statsContext() {
    return {
      state, api, el, jsonBody, toast, render, row, panel, pill,
      statTile, progressBar, numberLabel, pct, posterUrl,
      refreshBootstrap, runTask, SERIES_CATEGORIES, CAT_LABELS,
      catalogTotals, catalogCategoryCounts,
    };
  }

  function playlistsContext() {
    return {
      state, api, el, jsonBody, toast, render, row, emptyState, pill,
      numberLabel, confirmDialog, openModal, refreshBootstrap,
      formatBytes, CAT_LABELS,
    };
  }

  function traktContext() {
    return {
      state, api, el, jsonBody, render, toast, emptyState, numberLabel,
      confirmDialog, openDiscoverDetail, showView, initials,
    };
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
    const host = document.getElementById("v6-main");
    if (!host) return;
    host.replaceChildren();

    if (state.view === "home") renderHome(host);
    else if (state.view === "library") renderLibrary(host);
    else if (state.view === "yourvideos") renderYourVideos(host);
    else if (state.view === "discover") renderDiscover(host);
    else if (state.view === "trakt") renderTrakt(host);
    else if (state.view === "series") renderSeries(host);
    else if (state.view === "roxxy") renderRoxxy(host);
    else if (state.view === "playlists") renderPlaylists(host);
    else if (state.view === "downloads") renderDownloads(host);
    else if (state.view === "intelligence") renderIntelligence(host);
    else if (state.view === "stats") renderStats(host);
    else if (state.view === "settings") renderSettings(host);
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
    if (state.view === "series") await ensureFullCatalog();
    await loadTraktStatus();
    render();
    handleTraktReturn();
    if (state.view === "downloads") startDownloadsPoll();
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
