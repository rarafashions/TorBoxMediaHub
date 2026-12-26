/**
 * TorBox Media Hub — "Your Videos" View Controller (#/yourvideos)
 * Zero-Framework ES6+ Module • Mounted by gui-v6.js renderYourVideos()
 *
 * The view is playback-first: posters, metadata, a slide-over detail drawer
 * and multi-player launching (browser, VLC, MPV). Curation actions (enrich,
 * subtitle search, metadata edit, delete) intentionally live in the Katalog
 * view, never here.
 */
(() => {
  "use strict";

  const HOVER_BLUR_CATEGORIES = new Set(["indo", "english_adult", "jav"]);
  const CATEGORY_KEYS = [
    "all", "general_movie", "tv_show", "anime", "donghua",
    "indo", "english_adult", "jav",
  ];
  const SORT_KEYS = new Set(["recent", "oldest", "title", "year", "rating", "runtime", "size", "metadata"]);
  const SORT_PARAMS = {
    recent: "newest",
    oldest: "oldest",
    title: "title_asc",
    year: "year_desc",
    rating: "rating_desc",
    runtime: "runtime_desc",
    size: "size_desc",
    metadata: "metadata_desc",
  };
  const ADV_DEFAULTS = {
    yearFrom: "", yearTo: "", ratingMin: "", genre: "", genreMode: "or",
    director: "", cast: "", durationMin: "", durationMax: "", metadata: "all",
  };
  /* D-21f: one screenful is 40 cards and "Load more" adds 40. The grid
     used to render a hard 200 of up to 1.120 items while the label claimed
     everything was on screen, so most of the library had no way in. */
  const GRID_PAGE_SIZE = 40;
  const WATCH_LABELS = {
    watched: "Watched", unwatched: "Unwatched", in_progress: "In progress",
  };
  const METADATA_LABELS = {
    complete: "Metadata complete", incomplete: "Metadata incomplete",
    poster: "Has cover", no_poster: "No cover",
  };
  /* #20/#21: card meta used to print the raw `content_category` enum and the
     on-disk file name. These labels keep the internal keys out of the UI, and
     `displayTitle` prefers the parsed title over a file name. */
  const CATEGORY_LABELS = {
    general_movie: "Movie",
    tv_show: "TV series",
    anime: "Anime",
    donghua: "Donghua",
    indo: "Indo",
    indo_movie: "Indo movie",
    english_adult: "English adult",
    jav: "JAV",
  };
  const VIDEO_EXT_RE = /\.(mkv|mp4|avi|mov|m4v|wmv|flv|webm|ts|mpg|mpeg|m2ts|rmvb|vob|ogv)$/i;
  const EXT_WORD_RE = /\s+(mkv|mp4|avi|mov|m4v|wmv|flv|webm|m2ts|rmvb|vob|ogv)$/i;
  const SITE_PREFIX_RE = /^[a-z0-9][a-z0-9._-]*\.(com|net|org|cc|xyz|tv|me|info|club|vip|io|co|site|link|top)@/i;
  const FILE_NOISE_RE = /\b(2160p|1080p|720p|480p|4k|uhd|hdr10?|10bit|8bit|web[- ]?dl|webrip|bluray|blu[- ]?ray|brrip|bdrip|dvdrip|hdtv|x264|x265|h264|h265|hevc|avc|aac(\d(\.\d)?)?|ac3|dts|ddp?5\.1|proper|repack|uncensored)\b/gi;

  const state = {
    items: [],
    // Rows opened from a recommendation panel may sit outside the current
    // filtered page; they stay here so the drawer and its actions can find
    // them without being injected into the grid.
    extraItems: new Map(),
    playlists: [],
    category: "all",
    source: "all",
    quality: "all",
    watchStatus: "all",
    search: "",
    sort: "recent",

    ...ADV_DEFAULTS,
    visibleCount: GRID_PAGE_SIZE,
    total: 0,
    facets: { total: 0, categories: {} },
    fetchError: "",
    fetchToken: 0,
    bulkMode: false,
    selectedIds: new Set(),
    activeDetailId: null,
    loading: true,
  };

  const dom = {};
  let ctx = null;
  let root = null;
  let lastContext = null;
  let fragmentHtml = null;
  let fragmentPromise = null;
  let mountToken = 0;
  let itemsController = null;
  let detailFocusReturn = null;
  let sidebarFocusReturn = null;
  let documentBound = false;
  // The detail drawer shares one reference-counted page-scroll lock with GUI
  // v6 modals (static/ui/core/scroll-lock.js). A per-drawer capture used to
  // store the already-`hidden` value and restore it on close, leaving the page
  // without a scrollbar.
  let drawerScrollLocked = false;

  function lockDrawerScroll() {
    if (drawerScrollLocked) return;
    drawerScrollLocked = true;
    if (window.TorBoxScrollLock) window.TorBoxScrollLock.lock();
    else document.body.style.overflow = "hidden";
  }

  function unlockDrawerScroll() {
    if (!drawerScrollLocked) return;
    drawerScrollLocked = false;
    if (window.TorBoxScrollLock) window.TorBoxScrollLock.unlock();
    else document.body.style.overflow = "";
  }

  /* ------------------------------- Helpers ------------------------------- */

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function extractQuality(item) {
    const text = `${item.file_name || ""} ${item.title || ""} ${item.quality || ""}`.toLowerCase();
    if (/(2160p|4k|uhd)/.test(text)) return "4K";
    if (/1080p/.test(text)) return "1080p";
    if (/720p/.test(text)) return "720p";
    return "";
  }

  function formatRuntime(item) {
    const mins = Number(item.runtime || 0) || Math.round(Number(item.watch_duration_sec || 0) / 60);
    if (!mins) return "";
    const h = Math.floor(mins / 60);
    const m = mins % 60;
    return h > 0 ? `${h}h ${m}m` : `${m}m`;
  }

  function formatBytes(bytes) {
    const b = Number(bytes || 0);
    if (!b) return "";
    const gb = b / (1024 ** 3);
    return gb >= 1 ? `${gb.toFixed(2)} GB` : `${(b / (1024 ** 2)).toFixed(0)} MB`;
  }

  function categoryLabel(value) {
    const key = String(value || "").trim().toLowerCase();
    if (!key) return "";
    return CATEGORY_LABELS[key] || key.replace(/_/g, " ");
  }

  function stripMediaSuffix(text) {
    let out = String(text || "").split(/[\\/]/).pop() || "";
    while (VIDEO_EXT_RE.test(out)) out = out.replace(VIDEO_EXT_RE, "");
    return out.replace(EXT_WORD_RE, "");
  }

  function cleanFileTitle(name) {
    let text = stripMediaSuffix(name).replace(SITE_PREFIX_RE, "");
    text = text.replace(/\.(?=\S)/g, " ").replace(/_+/g, " ");
    text = text.replace(FILE_NOISE_RE, " ");
    text = text.replace(/[[(]\s*[\])]/g, " ");
    text = text.replace(/\s*[-–—]\s*$/, "").replace(/\s{2,}/g, " ").trim();
    return text;
  }

  /* A stored title can be a bare file name (`Amelie Loren.avi`, `…_720p.mp4`).
     Prefer the parsed title; only fall back to a cleaned file stem, and never
     show the extension or a site prefix as the headline. */
  function displayTitle(item) {
    const parsed = stripMediaSuffix(item.title).trim();
    const file = String(item.file_name || "").trim();
    const base = stripMediaSuffix(file).trim().toLowerCase();
    const sameAsFile = !!parsed && parsed.toLowerCase() === base;
    if (parsed && !sameAsFile) return parsed;
    const cleaned = cleanFileTitle(file);
    return cleaned || parsed || "Untitled";
  }

  /* The raw file name is only a useful sub-line when it says something the
     headline does not: a site prefix, a release tag, a different base name.
     When the title was simply parsed out of the file, repeating it adds noise. */
  function fileHint(item) {
    const file = String(item.file_name || "").trim();
    if (!file) return "";
    const title = displayTitle(item).toLowerCase();
    const cleaned = cleanFileTitle(file).toLowerCase();
    if (!cleaned || cleaned === title) return "";
    return file;
  }

  function episodeLabel(item) {
    const season = Number(item.season_num || item.season || 0);
    const episode = Number(item.episode_num || item.episode || 0);
    if (season > 0 && episode > 0) return `S${season} E${episode}`;
    if (episode > 0) return `E${episode}`;
    if (season > 0) return `S${season}`;
    return "";
  }

  function cardMeta(item, rating) {
    const parts = [
      episodeLabel(item),
      item.year,
      formatRuntime(item),
      formatBytes(item.file_size || item.size_bytes),
      rating > 0 ? `★ ${rating.toFixed(1)}` : "",
    ].filter(Boolean);
    const label = categoryLabel(item.content_category);
    // Rows with sparse metadata (two copies of the same JAV code) still need a
    // readable meta line, and the friendly label replaces the raw enum there.
    if (label && parts.length < 2) parts.unshift(label);
    return parts.join(" • ");
  }

  function getProgressPercent(item) {
    const pos = Number(item.watch_position_sec || 0);
    const dur = Number(item.watch_duration_sec || 0);
    if (dur <= 0 || pos <= 0) return 0;
    return Math.min(100, Math.round((pos / dur) * 100));
  }

  function isWatched(item) {
    return item.is_watched === 1 || item.is_watched === true || item.is_watched === "1";
  }

  function matchesCategory(item, cat) {
    if (!cat || cat === "all") return true;
    const itemCat = String(item.content_category || "").toLowerCase();
    const key = String(cat).toLowerCase();
    if (key === "jav") return itemCat === "jav";
    if (key === "indo") return itemCat === "indo" || itemCat === "indo_movie";
    return itemCat === key;
  }

  function subtitleBadge(item) {
    const langs = Array.isArray(item.subtitle_languages)
      ? item.subtitle_languages.filter(Boolean)
      : [];
    if (langs.length) return `CC ${langs.map((l) => String(l).toUpperCase()).join("/")}`;
    if (item.subtitle_lang) return `CC ${String(item.subtitle_lang).toUpperCase()}`;
    return item.has_subtitle ? "CC" : "";
  }

  function posterFor(item) {
    if (ctx && typeof ctx.posterUrl === "function") return ctx.posterUrl(item) || "";
    return item.has_poster ? `/api/media/${item.id}/poster` : "";
  }

  function findItem(id) {
    const numeric = Number(id);
    return state.items.find((item) => Number(item.id) === numeric)
      || state.extraItems.get(numeric)
      || null;
  }

  function memberPlaylists(item) {
    return state.playlists.filter((pl) =>
      Array.isArray(pl.items) && pl.items.some((entry) => Number(entry.id) === Number(item.id))
    );
  }

  /* --------------------------- Server-side filtering ---------------------- */

  function serverParams() {
    const p = new URLSearchParams();
    p.set("playlist_scope", "all");
    if (state.category !== "all") p.set("category", state.category);
    if (state.source !== "all") p.set("source", state.source);
    const q = state.search.trim();
    if (q) p.set("search", q);
    if (state.yearFrom) p.set("year_from", state.yearFrom);
    if (state.yearTo) p.set("year_to", state.yearTo);
    if (state.ratingMin) p.set("rating_min", state.ratingMin);
    if (String(state.genre || "").trim()) {
      p.set("genre", state.genre.trim());
      p.set("genre_mode", state.genreMode === "and" ? "and" : "or");
    }
    if (String(state.director || "").trim()) p.set("director", state.director.trim());
    if (String(state.cast || "").trim()) p.set("cast", state.cast.trim());
    if (state.durationMin) p.set("duration_min", state.durationMin);
    if (state.durationMax) p.set("duration_max", state.durationMax);
    if (state.metadata !== "all") p.set("metadata", state.metadata);
    p.set("sort_by", SORT_PARAMS[state.sort] || "newest");
    p.set("compact", "1");
    return p;
  }

  async function loadItems() {
    const token = ++state.fetchToken;
    if (itemsController) itemsController.abort();
    itemsController = new AbortController();
    const controller = itemsController;
    state.fetchError = "";
    if (!state.items.length) {
      state.loading = true;
      renderGrid();
    }
    try {
      const response = await fetch(`/api/media?${serverParams().toString()}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
        signal: controller.signal,
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
      if (token !== state.fetchToken) return;
      if (ctx && typeof ctx.isActive === "function" && !ctx.isActive()) return;
      state.items = Array.isArray(data.items) ? data.items : [];
      state.total = Number.isFinite(Number(data.total)) ? Number(data.total) : state.items.length;
      // A new result set starts at the first page again, otherwise a narrow
      // filter would open already scrolled to its very end.
      state.visibleCount = GRID_PAGE_SIZE;
      state.loading = false;
      renderAll();
    } catch (error) {
      if (error && error.name === "AbortError") return;
      if (token !== state.fetchToken) return;
      state.loading = false;
      if (state.items.length) {
        if (ctx && typeof ctx.toast === "function") ctx.toast(error.message || "Could not load the filtered view.", "error");
        return;
      }
      state.fetchError = error.message || "Could not load the library.";
      renderAll();
    }
  }

  async function loadFacets() {
    try {
      const response = await fetch("/api/media/facets", {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) return;
      const data = await response.json();
      state.facets = {
        total: Number(data.total) || 0,
        categories: data.categories || {},
      };
      updateCategoryTelemetry();
    } catch (_) {
      /* facet counts are decorative; a failure must not block the library */
    }
  }

  function facetCount(key) {
    const categories = state.facets.categories || {};
    if (key === "all") return state.facets.total || 0;
    if (key === "indo") return (categories.indo || 0) + (categories.indo_movie || 0);
    return categories[key] || 0;
  }

  /* Only two filters cannot be derived server-side: resolution (from the file
     name) and watch progress. Everything else is filtered by the server. */
  function getFilteredItems() {
    return state.items.filter((item) => {
      if (state.quality !== "all" && extractQuality(item) !== state.quality) return false;
      const watched = isWatched(item);
      const progress = getProgressPercent(item);
      if (state.watchStatus === "watched" && !watched) return false;
      if (state.watchStatus === "unwatched" && (watched || progress > 0)) return false;
      if (state.watchStatus === "in_progress" && (watched || progress <= 0)) return false;
      return true;
    });
  }

  /* ------------------------------ Rendering ------------------------------ */

  function renderSkeletons() {
    if (!dom.posterGrid) return;
    dom.gridStatus.textContent = "Loading video library...";
    dom.posterGrid.innerHTML = Array.from({ length: 12 })
      .map(() => '<div class="yv-skeleton" aria-hidden="true"></div>')
      .join("");
  }

  function updateCategoryTelemetry() {
    if (dom.totalBadge) dom.totalBadge.textContent = state.facets.total || 0;
    if (!dom.app) return;
    dom.app.querySelectorAll("[data-cat-count]").forEach((node) => {
      node.textContent = facetCount(node.getAttribute("data-cat-count"));
    });
  }

  function chipLabel(key) {
    if (key === "category") {
      const labels = {
        all: "All", general_movie: "Movies", tv_show: "TV series", anime: "Anime",
        donghua: "Donghua", indo: "Indonesia", english_adult: "English adult", jav: "JAV",
      };
      return labels[state.category] || CATEGORY_LABELS[state.category] || state.category;
    }
    if (key === "source") return state.source === "cloud" ? "Cloud" : "Local";
    if (key === "quality") return state.quality;
    if (key === "watchStatus") return WATCH_LABELS[state.watchStatus] || state.watchStatus.replace("_", " ");
    if (key === "ratingMin") return `Rating ≥ ${state.ratingMin}`;
    if (key === "yearFrom") return `Year ≥ ${state.yearFrom}`;
    if (key === "yearTo") return `Year ≤ ${state.yearTo}`;
    if (key === "genre") return `Genre: ${state.genre} (${state.genreMode === "and" ? "all" : "any"})`;
    if (key === "director") return `Director: ${state.director}`;
    if (key === "cast") return `Cast: ${state.cast}`;
    if (key === "durationMin") return `Duration ≥ ${state.durationMin}m`;
    if (key === "durationMax") return `Duration ≤ ${state.durationMax}m`;
    if (key === "metadata") return METADATA_LABELS[state.metadata] || state.metadata;
    return "";
  }

  function renderActiveChips() {
    if (!dom.activeChips) return;
    const chips = [];
    if (state.category !== "all") chips.push({ key: "category", label: `Category: ${chipLabel("category")}` });
    if (state.source !== "all") chips.push({ key: "source", label: `Source: ${chipLabel("source")}` });
    if (state.quality !== "all") chips.push({ key: "quality", label: `Resolution: ${state.quality}` });
    if (state.watchStatus !== "all") chips.push({ key: "watchStatus", label: `Status: ${chipLabel("watchStatus")}` });
    if (state.search.trim()) chips.push({ key: "search", label: `Search: "${state.search.trim()}"` });
    ["ratingMin", "yearFrom", "yearTo", "genre", "director", "cast", "durationMin", "durationMax"].forEach((key) => {
      if (state[key]) chips.push({ key, label: chipLabel(key) });
    });
    if (state.metadata !== "all") chips.push({ key: "metadata", label: chipLabel("metadata") });

    if (!chips.length) {
      dom.activeChips.hidden = true;
      dom.activeChips.innerHTML = "";
      return;
    }
    dom.activeChips.hidden = false;
    dom.activeChips.innerHTML = `
      ${chips.map((chip) => `
        <span class="yv-active-chip">
          <span>${escapeHtml(chip.label)}</span>
          <button type="button" data-clear-filter="${chip.key}" aria-label="Remove filter ${escapeHtml(chip.label)}">×</button>
        </span>
      `).join("")}
      <button type="button" class="yv-btn yv-btn--ghost" data-action="reset-filters">Clear all</button>
    `;
  }

  function heroCardHtml(item) {
    const progress = getProgressPercent(item);
    const poster = posterFor(item);
    const rating = Number(item.rating) || Number(item.rating_star) || 0;
    const title = displayTitle(item);
    const hint = fileHint(item);
    const meta = [
      cardMeta(item, rating),
      isWatched(item) ? "Watched" : progress > 0 && progress<100 ? Math.ceil((item.watch_duration_sec-item.watch_position_sec)/60)+" min left" : "",
    ].filter(Boolean).join(" • ");
    return `
      <article class="yv-hero-card" role="listitem">
        ${poster ? `<img class="yv-hero-card__bg" src="${escapeHtml(poster)}" alt="" loading="lazy">` : ""}
        <div class="yv-hero-card__scrim"></div>
        <div class="yv-hero-card__content">
          <div class="yv-hero-card__pills">
            <span class="yv-badge">${item.source_type === "cloud" ? "TorBox" : "Local"}</span>
            ${extractQuality(item) ? `<span class="yv-badge">${escapeHtml(extractQuality(item))}</span>` : ""}
            ${subtitleBadge(item) ? `<span class="yv-badge">${escapeHtml(subtitleBadge(item))}</span>` : ""}
          </div>
          <h3 class="yv-hero-card__title" title="${escapeHtml(title)}">${escapeHtml(title)}</h3>
          <p class="yv-hero-card__meta">${escapeHtml(meta)}</p>
          ${hint ? `<p class="yv-hero-card__file">${escapeHtml(hint)}</p>` : ""}
          <div class="yv-hero-card__actions">
            <button type="button" class="yv-btn yv-btn--primary" data-action="play" data-id="${item.id}">▶ ${!isWatched(item) && progress>0 && progress<100 ? "Resume" : "Play"}</button>
            <button type="button" class="yv-btn yv-btn--glass" data-action="vlc" data-id="${item.id}" title="Play with VLC">VLC</button>
            <button type="button" class="yv-btn yv-btn--glass" data-action="mpv" data-id="${item.id}" title="Play with MPV">MPV</button>
            <button type="button" class="yv-btn yv-btn--glass" data-action="detail" data-id="${item.id}" title="Details" aria-label="Details">ⓘ</button>
          </div>
        </div>
        ${progress > 0 ? `<div class="yv-progress-bar"><div class="yv-progress-bar__fill" style="width:${progress}%"></div></div>` : ""}
      </article>
    `;
  }

  function renderSpotlight(items) {
    if (!dom.spotlightSection) return;
    items=items.filter(x=>!HOVER_BLUR_CATEGORIES.has(String(x.content_category || "").toLowerCase()) && !Number(x.is_adult));
    const inProgress = items.filter((item) => !isWatched(item) && getProgressPercent(item) > 0 && getProgressPercent(item)<100);
    const featured = inProgress.length ? inProgress.slice(0, 3) : items.slice(0, 3);
    if (!featured.length) {
      dom.spotlightSection.hidden = true;
      return;
    }
    dom.spotlightSection.hidden = false;
    const heading = root.querySelector("#yv-spotlight-heading");
    if (heading) heading.textContent = inProgress.length ? "Continue watching" : "From your results";
    dom.spotlightTrack.innerHTML = featured.map(heroCardHtml).join("");
    dom.spotlightTrack.classList.toggle("yv-single",featured.length===1);
  }

  const YV_SERIES_CATS = new Set(["tv_show", "anime", "donghua", "english_adult", "jav", "indo"]);
  const YV_ADULT_CATS = new Set(["english_adult", "jav", "indo"]);
  const yvSeriesGroupsById = new Map();

  function yvSeriesKey(item) {
    const cat = String((item && item.content_category) || "").toLowerCase();
    if (!YV_SERIES_CATS.has(cat)) return "";
    if (!String(item.series_title || "").trim() && item.episode_num == null) return "";
    let base = String(item.series_key || "").trim();
    if (!base) {
      const tmdb = String(item.tmdb_id ?? "").trim();
      const anilist = String(item.anilist_id ?? "").trim();
      if (/^\d+$/.test(tmdb)) base = `${cat}:tmdb:${Number(tmdb)}`;
      else if (/^\d+$/.test(anilist)) base = `${cat}:anilist:${Number(anilist)}`;
      else {
        const title = String(item.series_title || item.title || item.file_name || "").trim().toLowerCase().replace(/\s+/g, " ");
        if (!title) return "";
        base = `${cat}:title:${title}`;
      }
    }
    const source = String(item.series_source_key || "").trim();
    return base.includes(":title:") && source ? `${base}:${source}` : base;
  }

  function collapseSeriesForGrid(items) {
    yvSeriesGroupsById.clear();
    const groups = new Map();
    for (const item of Array.isArray(items) ? items : []) {
      const gk = yvSeriesKey(item);
      if (!gk) continue;
      let g = groups.get(gk);
      if (!g) {
        g = {
          key: String(item.series_title || item.title || item.file_name || "").trim().toLowerCase(),
          title: String(item.series_title || item.title || item.file_name || "Untitled").trim(),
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
          aliases: new Set(),
        };
        groups.set(gk, g);
      }
      g.items.push(item);
      g.total += 1;
      if (isWatched(item)) g.watched += 1;
      if (!g.posterItem && posterFor(item)) g.posterItem = item;
      const rawSeason = item.season_num;
      const parsedSeason = rawSeason == null || String(rawSeason).trim() === "" ? 1 : Number(rawSeason);
      const sn = Number.isFinite(parsedSeason) ? parsedSeason : 1;
      let s = g.seasons.get(sn);
      if (!s) {
        s = { season: sn, episodes: new Set(), items: [], watched: 0, missing: [], total: 0 };
        g.seasons.set(sn, s);
      }
      s.items.push(item);
      const ep = Number(item.episode_num);
      if (item.episode_num != null && Number.isFinite(ep)) s.episodes.add(ep);
      if (isWatched(item)) s.watched += 1;
    }
    const valid = new Map();
    for (const [gk, g] of groups.entries()) {
      const isAdult = YV_ADULT_CATS.has(String(g.category || "").toLowerCase());
      const numbered = g.items.filter((x) => x.episode_num != null).length;
      if (isAdult && (g.items.length < 3 || numbered < 3)) continue;
      if (!isAdult && g.items.length < 2) continue;
      let missing = 0;
      let episodeCount = 0;
      let seasonCount = 0;
      for (const [seasonNumber, s] of g.seasons.entries()) {
        if (seasonNumber === 0) {
          s.missing = [];
          s.total = s.items.length;
          continue;
        }
        const nums = Array.from(s.episodes).sort((a, b) => a - b);
        const max = nums.length ? nums[nums.length - 1] : 0;
        const present = new Set(nums);
        for (let e = 1; e <= max; e++) if (!present.has(e)) s.missing.push(e);
        s.total = max;
        missing += s.missing.length;
        episodeCount += s.total;
        seasonCount += 1;
      }
      g.missing = missing;
      g.seasonCount = seasonCount;
      g.episodeCount = episodeCount;
      valid.set(gk, g);
    }
    const seen = new Set();
    const out = [];
    for (const item of Array.isArray(items) ? items : []) {
      const gk = yvSeriesKey(item);
      const g = gk ? valid.get(gk) : null;
      if (!g) {
        out.push(item);
        continue;
      }
      if (seen.has(g)) continue;
      seen.add(g);
      const rep = g.posterItem || item;
      const merged = { ...rep, _seriesGroup: g };
      yvSeriesGroupsById.set(Number(merged.id), g);
      out.push(merged);
    }
    return out;
  }

  function cardHtml(item) {
    const group = item._seriesGroup || null;
    const quality = group
      ? (group.seasonCount > 1 ? `${group.seasonCount}S · ${group.total} EP` : `${group.total} EP`)
      : extractQuality(item);
    const rating = Number(item.rating) || Number(item.rating_star) || 0;
    const sub = subtitleBadge(item);
    const watched = group ? (group.total > 0 && group.watched >= group.total) : isWatched(item);
    const needsReview = String(item.classification_status || "") === "needs_review";
    const selected = state.selectedIds.has(Number(item.id));
    const blur = HOVER_BLUR_CATEGORIES.has(String(item.content_category || "").toLowerCase());
    const poster = posterFor(item);
    const title = displayTitle(item);
    const shownTitle = group ? group.title : title;
    const hint = group ? "" : fileHint(item);
    const meta = group
      ? [
        group.seasonCount > 1 ? `${group.seasonCount} seasons` : "",
        `${group.episodeCount || group.total} episodes`,
        item.year,
        rating > 0 ? `★ ${rating.toFixed(1)}` : "",
      ].filter(Boolean).join(" • ")
      : (cardMeta(item, rating) || categoryLabel(item.content_category));

    return `
      <article class="yv-card${blur ? " yv-card--adult-blur" : ""}" role="listitem" tabindex="0"
               data-action="detail" data-id="${item.id}" aria-label="${escapeHtml(shownTitle)}">
        <div class="yv-card__media">
          ${state.bulkMode ? `<input type="checkbox" class="yv-card__select-box" data-select-id="${item.id}"${selected ? " checked" : ""} aria-label="Select ${escapeHtml(shownTitle)}">` : ""}
          ${poster
            ? `<img class="yv-card__poster" src="${escapeHtml(poster)}" alt="${escapeHtml(shownTitle)}" loading="lazy" decoding="async" data-title="${escapeHtml(shownTitle)}">`
            : `<div class="yv-card__monogram">${escapeHtml(shownTitle)}</div>`}
          <div class="yv-card__tl">
            <span class="yv-badge">${item.source_type === "cloud" ? "TorBox" : "Local"}</span>
            ${quality ? `<span class="yv-badge">${quality}</span>` : ""}
          </div>
          <div class="yv-card__tr">
            ${sub ? `<span class="yv-badge">${escapeHtml(sub)}</span>` : ""}
            ${watched ? '<span class="yv-badge yv-badge--emerald">✓</span>' : ""}
          </div>
          ${needsReview
            ? '<div class="yv-card__bl"><span class="yv-badge yv-badge--amber">Needs review</span></div>'
            : ""}
          <div class="yv-card__overlay">
            <div class="yv-card__quick-row">
              <button type="button" class="yv-card__play-cta" data-action="play" data-id="${item.id}">▶ Play now</button>
              <button type="button" class="yv-card__mini-btn" data-action="vlc" data-id="${item.id}" title="Play with VLC" aria-label="Play with VLC">V</button>
              <button type="button" class="yv-card__mini-btn" data-action="mpv" data-id="${item.id}" title="Play with MPV" aria-label="Play with MPV">M</button>
              <button type="button" class="yv-card__mini-btn" data-action="detail" data-id="${item.id}" title="Details" aria-label="Details">ⓘ</button>
            </div>
          </div>
        </div>
        <div class="yv-card__footer">
          <h3 class="yv-card__title" title="${escapeHtml(shownTitle)}">${escapeHtml(shownTitle)}</h3>
          <p class="yv-card__meta">${escapeHtml(meta)}</p>
          ${hint ? `<p class="yv-card__file" title="${escapeHtml(hint)}">${escapeHtml(hint)}</p>` : ""}
        </div>
        <div class="yv-card__list-actions">
          <button type="button" class="yv-btn yv-btn--primary" data-action="play" data-id="${item.id}">▶ Play</button>
          <button type="button" class="yv-btn yv-btn--glass" data-action="vlc" data-id="${item.id}">VLC</button>
          <button type="button" class="yv-btn yv-btn--glass" data-action="mpv" data-id="${item.id}">MPV</button>
          <button type="button" class="yv-btn yv-btn--glass" data-action="detail" data-id="${item.id}">ⓘ Details</button>
        </div>
      </article>
    `;
  }

  function renderGrid() {
    if (!dom.posterGrid) return;
    if (state.loading) {
      renderSkeletons();
      return;
    }
    if (state.fetchError) {
      renderActiveChips();
      dom.gridStatus.textContent = "Could not load the library.";
      dom.posterGrid.innerHTML = `
        <div style="grid-column:1/-1;padding:56px 20px;text-align:center;color:var(--yv-text-secondary);">
          <p style="margin:0 0 14px;">The library failed to load (${escapeHtml(state.fetchError)}).</p>
          <button type="button" class="yv-btn yv-btn--primary" data-action="reload-items">Try again</button>
        </div>
      `;
      return;
    }
    const rawFiltered = getFilteredItems();
    const filtered = state.bulkMode ? rawFiltered : collapseSeriesForGrid(rawFiltered);
    renderActiveChips();
    renderSpotlight(filtered);

    const serverTotal = Number(state.total) || state.items.length;
    const shown = Math.min(filtered.length, state.visibleCount);
    dom.gridStatus.textContent = rawFiltered.length === state.items.length
      ? `Showing ${shown} of ${serverTotal} videos`
      : `Showing ${shown} of ${filtered.length} results (${serverTotal} videos total)`;


    if(filtered.length){
      const summary=document.createElement("span");
      summary.className="yv-result-guide";
      summary.textContent=state.bulkMode ? "Check videos to mark them watched or add them to a playlist." : "Open a video for player options, subtitles and file details.";
      dom.gridStatus.append(summary);
    }
    if (!filtered.length) {
      const libraryEmpty = !(state.facets && state.facets.total > 0);
      dom.posterGrid.innerHTML = `
        <div style="grid-column:1/-1;padding:56px 20px;text-align:center;color:var(--yv-text-secondary);">
          ${libraryEmpty
            ? "No videos in the library yet. Sync TorBox Cloud or scan a local folder to get started."
            : `No videos match the current filters. <button type="button" class="yv-btn yv-btn--glass" data-action="reset-filters" style="margin-left:8px;">Reset filters</button>`}
          <div class="yv-hero-card__actions" style="justify-content:center;margin-top:16px;">
            <button type="button" class="yv-btn yv-btn--primary" data-action="sync">Sync Cloud</button>
            <button type="button" class="yv-btn yv-btn--glass" data-action="scan">Scan local</button>
          </div>
        </div>
      `;
      return;
    }

    const remaining = filtered.length - shown;
    const moreHtml = remaining > 0
      ? `<div class="yv-grid-more"><button type="button" class="yv-btn yv-btn--glass" data-action="load-more">Load more (${remaining} remaining)</button></div>`
      : "";
    dom.posterGrid.innerHTML = filtered.slice(0, shown).map(cardHtml).join("") + moreHtml;
  }

  function syncBulkBar() {
    if (!dom.bulkBar) return;
    dom.bulkBar.hidden = !state.bulkMode;
    const count = state.selectedIds.size;
    if (dom.bulkCount) dom.bulkCount.textContent = `${count} selected`;
    // Nothing selected means nothing to act on: a dead click that still looks
    // enabled is the fastest way to lose trust in the bulk flow.
    if (dom.bulkWatch) dom.bulkWatch.disabled = count === 0;
    if (dom.bulkPlaylist) dom.bulkPlaylist.disabled = count === 0;
    if (dom.bulkToggle) dom.bulkToggle.setAttribute("aria-pressed", String(state.bulkMode));
    const toggleLabel = dom.bulkToggle ? dom.bulkToggle.querySelector("span") : null;
    if (toggleLabel) toggleLabel.textContent = state.bulkMode ? "Done" : "Select multiple";
  }

  function renderAll() {
    updateCategoryTelemetry();
    renderActiveChips();
    renderGrid();
    syncBulkBar();
  }

  /* ---------------------------- Detail drawer ---------------------------- */

  function drawerHtml(item) {
    const quality = extractQuality(item);
    const runtime = formatRuntime(item);
    const watched = isWatched(item);
    const cast = Array.isArray(item.actresses) ? item.actresses.join(", ") : (item.actors || "—");
    const poster = posterFor(item);
    const playlists = memberPlaylists(item);
    const progress = getProgressPercent(item);
    const title = displayTitle(item);
    const category = categoryLabel(item.content_category) || "—";

    return `
      <div class="yv-drawer__hero">
        ${poster ? `<img class="yv-drawer__hero-img" src="${escapeHtml(poster)}" alt="">` : ""}
        <div class="yv-drawer__hero-fade"></div>
      </div>
      <div class="yv-drawer__content">
        <div class="yv-drawer__header">
          ${poster
            ? `<img class="yv-drawer__thumb" src="${escapeHtml(poster)}" alt="${escapeHtml(title)}">`
            : `<div class="yv-drawer__thumb yv-card__monogram">${escapeHtml(title)}</div>`}
          <div>
            <h2 id="yv-drawer-title" class="yv-drawer__title">${escapeHtml(Array.from(title).length>90 ? Array.from(title).slice(0,82).join("")+"…" : title)}</h2>
            ${Array.from(title).length>90 ? `<details class="yv-long-title"><summary>Show full title</summary>${escapeHtml(title)}</details>` : ""}
            <p class="yv-card__meta">${escapeHtml([item.year, runtime, item.studio].filter(Boolean).join(" • "))}</p>
          </div>
        </div>
        <div class="yv-drawer__pills">
          <span class="yv-badge">${item.source_type === "cloud" ? "☁️ TorBox Cloud" : "Local disk"}</span>
          ${quality ? `<span class="yv-badge">${quality}</span>` : ""}
          ${formatBytes(item.file_size) ? `<span class="yv-badge">${formatBytes(item.file_size)}</span>` : ""}
          ${subtitleBadge(item) ? `<span class="yv-badge">${escapeHtml(subtitleBadge(item))}</span>` : ""}
           ${item.classification_status === "needs_review" ? '<span class="yv-badge yv-badge--amber">Needs review</span>' : ""}
          ${progress > 0 ? `<span class="yv-badge">${progress}% watched</span>` : ""}
        </div>
        <div class="yv-drawer__actions">
          <button type="button" class="yv-btn yv-btn--glass" data-action="film-sheet" data-id="${item.id}">Film details &amp; notes</button>
          <button type="button" class="yv-btn yv-btn--primary" data-action="play" data-id="${item.id}">▶ Play in browser</button>
          <button type="button" class="yv-btn yv-btn--glass" data-action="vlc" data-id="${item.id}" title="Play with VLC">VLC</button>
          <button type="button" class="yv-btn yv-btn--glass" data-action="mpv" data-id="${item.id}" title="Play with MPV">MPV</button>
          <button type="button" class="yv-btn yv-btn--glass" data-action="watched" data-id="${item.id}">${watched ? "✓ Mark as unwatched" : "✓ Mark as watched"}</button>
          <button type="button" class="yv-btn yv-btn--glass" data-action="playlist" data-id="${item.id}">+ Playlist</button>
          <a class="yv-btn yv-btn--glass" href="${escapeHtml(ctx && ctx.remoteM3u ? ctx.remoteM3u(item) : "")}" download>Remote M3U</a>
        </div>
        <p class="yv-drawer__synopsis">${escapeHtml(item.plot || "No synopsis for this item yet.")}</p>
        <div class="yv-drawer__meta-grid">
          <div class="yv-drawer__meta-item"><span>Category</span>${escapeHtml(category)}</div>
          <div class="yv-drawer__meta-item"><span>Cast</span>${escapeHtml(cast)}</div>
          <div class="yv-drawer__meta-item" style="grid-column:1/-1;"><span>Playlist</span>${
            playlists.length
              ? playlists.map((pl) => `<span class="yv-badge">${escapeHtml(pl.name || "Playlist")}</span>`).join(" ")
              : "Not in any playlist yet."
          }</div>
          <div class="yv-drawer__meta-item" style="grid-column:1/-1;"><span>File name</span>${escapeHtml(item.file_name || "—")}</div>
        </div>
        <section class="yv-recs" data-yv-recs aria-label="Recommendations"></section>
      </div>
    `;
  }

  /* --------------------------- Recommendations --------------------------- */

  let drawerRecToken = 0;
  let drawerRecMemo = { id: null, similar: null, next: null };

  function resetDrawerRecommendations() {
    drawerRecToken += 1;
    drawerRecMemo = { id: null, similar: null, next: null };
  }

  function recommendationRowHtml(row) {
    const id = Number(row.id) || 0;
    const title = displayTitle(row);
    const meta = [
      row.year,
      formatRuntime(row),
      Number(row.rating) > 0 ? `Rating ${Number(row.rating).toFixed(1)}` : "",
    ].filter(Boolean).join(" • ");
    const score = Math.max(0, Math.min(100, Math.round(Number(row.score) || 0)));
    const reasons = Array.isArray(row.reasons) ? row.reasons.filter(Boolean).slice(0, 2).join(" | ") : "";
    const poster = row.has_poster && id ? `/api/media/${id}/poster` : "";
    return `
      <button type="button" class="yv-recs__row" data-action="detail" data-id="${id}">
        ${poster
          ? `<img class="yv-recs__thumb" src="${escapeHtml(poster)}" alt="" loading="lazy">`
          : `<span class="yv-recs__thumb yv-recs__thumb--empty" aria-hidden="true">${escapeHtml(title.slice(0, 1).toUpperCase())}</span>`}
        <span class="yv-recs__copy">
          <span class="yv-recs__title">${escapeHtml(title)}</span>
          ${meta ? `<span class="yv-recs__meta">${escapeHtml(meta)}</span>` : ""}
          ${reasons ? `<span class="yv-recs__reason">${escapeHtml(reasons)}</span>` : ""}
        </span>
        <span class="yv-recs__score" title="Match score">${score}%</span>
      </button>`;
  }

  function renderDrawerRecommendations(container, data, seedId) {
    if (!container) return;
    const similar = ((data.similar && data.similar.items) || [])
      .filter((row) => Number(row.id) !== seedId)
      .slice(0, 6);
    const next = ((data.next && data.next.items) || [])
      .filter((row) => Number(row.id) !== seedId)
      .slice(0, 6);
    const blocks = [];
    if (similar.length) {
      blocks.push(`
        <h3 class="yv-recs__heading">Similar titles</h3>
        <p class="yv-recs__note">Ranked by shared genre, director, cast, year, and rating.</p>
        ${similar.map(recommendationRowHtml).join("")}`);
    }
    if (next.length) {
      const taste = data.next && data.next.taste && data.next.taste.summary
        ? String(data.next.taste.summary)
        : "Unwatched titles ordered by your local taste profile.";
      blocks.push(`
        <h3 class="yv-recs__heading">Next to watch</h3>
        <p class="yv-recs__note">${escapeHtml(taste)}</p>
        ${next.map(recommendationRowHtml).join("")}`);
    }
    if (!blocks.length) {
      container.hidden = true;
      container.innerHTML = "";
      return;
    }
    container.hidden = false;
    container.innerHTML = blocks.join("");
  }

  function loadDrawerRecommendations(item) {
    const container = dom.drawerBody ? dom.drawerBody.querySelector("[data-yv-recs]") : null;
    if (!container || !item) return;
    const id = Number(item.id);
    if (drawerRecMemo.id === id && drawerRecMemo.similar && drawerRecMemo.next) {
      renderDrawerRecommendations(container, drawerRecMemo, id);
      return;
    }
    const token = ++drawerRecToken;
    container.innerHTML = '<p class="yv-recs__note">Finding similar titles...</p>';
    const jsonOrEmpty = (response) => (response.ok ? response.json() : { items: [] });
    Promise.all([
      fetch(`/api/media/${id}/similar?limit=6`, { headers: { Accept: "application/json" }, cache: "no-store" })
        .then(jsonOrEmpty)
        .catch(() => ({ items: [] })),
      fetch("/api/media/next-to-watch?limit=7", { headers: { Accept: "application/json" }, cache: "no-store" })
        .then(jsonOrEmpty)
        .catch(() => ({ items: [] })),
    ]).then(([similar, next]) => {
      if (token !== drawerRecToken || state.activeDetailId !== id) return;
      drawerRecMemo = { id, similar, next };
      const fresh = dom.drawerBody ? dom.drawerBody.querySelector("[data-yv-recs]") : null;
      if (fresh) renderDrawerRecommendations(fresh, drawerRecMemo, id);
    });
  }

  function openDetailDrawer(id, trigger) {
    const item = findItem(id);
    if (!item) {
      // Recommendation rows can point outside the current filtered page; load
      // that one row and open the drawer without touching the grid list.
      const numeric = Number(id);
      if (!numeric) return;
      fetch(`/api/media/${numeric}`, { headers: { Accept: "application/json" }, cache: "no-store" })
        .then((response) => (response.ok ? response.json() : null))
        .then((data) => {
          if (!data || !data.item) return;
          state.extraItems.set(numeric, { ...data.item, _detailed: true });
          openDetailDrawer(numeric, trigger);
        })
        .catch(() => {});
      return;
    }
    if (!dom.drawerBody) return;
    if (!state.activeDetailId) {
      detailFocusReturn = trigger || document.activeElement;
    }
    state.activeDetailId = Number(item.id);
    dom.drawerBody.innerHTML = drawerHtml(item);
    dom.drawerOverlay.hidden = false;
    dom.drawer.hidden = false;
    lockDrawerScroll();
    const closeBtn = root.querySelector("#yv-drawer-close");
    if (closeBtn) closeBtn.focus();
    loadDrawerRecommendations(item);
    // List rows are compact; fetch the rich detail once per item for the
    // synopsis/cast section without shipping it for the whole library.
    if (!item._detailed) {
      fetch(`/api/media/${item.id}`, { headers: { Accept: "application/json" }, cache: "no-store" })
        .then((response) => (response.ok ? response.json() : null))
        .then((data) => {
          if (!data || !data.item) return;
          Object.assign(item, data.item, { _detailed: true });
          if (state.activeDetailId === Number(item.id)) {
            dom.drawerBody.innerHTML = drawerHtml(item);
            loadDrawerRecommendations(item);
          }
        })
        .catch(() => {});
    }
  }

  function closeDetailDrawer() {
    state.activeDetailId = null;
    resetDrawerRecommendations();
    if (dom.drawerOverlay) dom.drawerOverlay.hidden = true;
    if (dom.drawer) dom.drawer.hidden = true;
    unlockDrawerScroll();
    const focusTarget = detailFocusReturn;
    detailFocusReturn = null;
    if (focusTarget && typeof focusTarget.focus === "function" && focusTarget.isConnected) {
      focusTarget.focus();
    }
  }

  /* ------------------------------ API actions ----------------------------- */

  async function handleAction(action, id, trigger) {
    const item = id ? findItem(id) : null;

    if(action==="film-sheet" && item){
      closeDetailDrawer();
      ctx.openMediaDetail(item);
      return;
    }
    if (action === "detail") {
      const group = id ? yvSeriesGroupsById.get(Number(id)) : null;
      if (group && !state.bulkMode && ctx && typeof ctx.openSeriesDetail === "function") {
        ctx.openSeriesDetail(group);
        return;
      }
      openDetailDrawer(id, trigger);
      return;
    }
    if (action === "play" && item) {
      ctx.playBrowser(item);
      return;
    }
    if (action === "vlc" && item) {
      ctx.playExternal(item, "vlc");
      return;
    }
    if (action === "mpv" && item) {
      ctx.playExternal(item, "mpv");
      return;
    }
    if (action === "watched" && item) {
      const next = isWatched(item) ? 0 : 1;
      try {
        const operation = () => ctx.setWatched(item, next);
        if (ctx.runAsyncAction && trigger) {
          await ctx.runAsyncAction(trigger, operation, { busyText: "Saving..." });
        } else {
          await operation();
        }
        ctx.toast(next ? "Marked as watched" : "Marked as unwatched");
        renderGrid();
        if (state.activeDetailId === Number(item.id)) {
          resetDrawerRecommendations();
          openDetailDrawer(item.id);
        }
      } catch (err) {
        ctx.toast(err.message);
      }
      return;
    }
    if (action === "playlist" && item) {
      ctx.openPlaylist(item);
      return;
    }
    if (action === "sync") {
      if (ctx.runAsyncAction && trigger) {
        await ctx.runAsyncAction(trigger, () => ctx.sync(), { busyText: "Starting..." });
      } else {
        await ctx.sync();
      }
      return;
    }
    if (action === "scan") {
      if (ctx.runAsyncAction && trigger) {
        await ctx.runAsyncAction(trigger, () => ctx.scan(), { busyText: "Starting..." });
      } else {
        await ctx.scan();
      }
      return;
    }
    if (action === "load-more") {
      state.visibleCount += GRID_PAGE_SIZE;
      renderGrid();
      // Keep the keyboard in the same place: the button is re-rendered, so the
      // focused node would otherwise vanish and drop focus to <body>.
      const next = dom.posterGrid ? dom.posterGrid.querySelector('[data-action="load-more"]') : null;
      if (next) next.focus();
      return;
    }
    if (action === "reset-filters") {
      state.category = "all";
      state.source = "all";
      state.quality = "all";
      state.watchStatus = "all";
      state.search = "";
      Object.assign(state, ADV_DEFAULTS);
      if (dom.searchInput) dom.searchInput.value = "";
      ctx.onSearch("");
      syncFilterUI();
      loadItems();
      return;
    }
    if (action === "reload-items") {
      loadItems();
      return;
    }
  }

  /* ------------------------------ Filter state ---------------------------- */

  function syncFilterUI() {
    if (!dom.app) return;
    dom.app.querySelectorAll("[data-category]").forEach((node) => {
      const active = String(node.getAttribute("data-category")).toLowerCase() === String(state.category).toLowerCase();
      node.classList.toggle("is-active", active);
      node.setAttribute("aria-selected", String(active));
    });
    dom.app.querySelectorAll("[data-filter]").forEach((group) => {
      const key = group.getAttribute("data-filter");
      group.querySelectorAll("[data-value]").forEach((pill) => {
        pill.classList.toggle("is-active", pill.getAttribute("data-value") === state[key]);
      });
    });
    if (dom.sortSelect) dom.sortSelect.value = SORT_KEYS.has(state.sort) ? state.sort : "recent";
    dom.app.querySelectorAll("[data-adv]").forEach((input) => {
      const key = input.getAttribute("data-adv");
      if (state[key] !== undefined && input.value !== String(state[key])) input.value = state[key];
    });
  }

  /* ---------------------------- Event wiring ----------------------------- */

  function onImageError(event) {
    const img = event.target;
    if (!(img instanceof HTMLImageElement)) return;
    if (img.classList.contains("yv-card__poster")) {
      const monogram = document.createElement("div");
      monogram.className = "yv-card__monogram";
      monogram.textContent = img.dataset.title || "";
      img.replaceWith(monogram);
      return;
    }
    img.style.display = "none";
  }

  function bindRoot() {
    if (!dom.app) return;
    if (!root.dataset.yvBound) {
      root.dataset.yvBound = "1";
      root.addEventListener("error", onImageError, true);
    }

    dom.app.addEventListener("click", (event) => {
      if (event.target.closest("[data-select-id]")) {
        event.stopPropagation();
        return;
      }
      const clear = event.target.closest("[data-clear-filter]");
      if (clear) {
        const key = clear.getAttribute("data-clear-filter");
        if (key === "search") {
          state.search = "";
          if (dom.searchInput) dom.searchInput.value = "";
          ctx.onSearch("");
          syncFilterUI();
          loadItems();
        } else if (Object.prototype.hasOwnProperty.call(ADV_DEFAULTS, key)) {
          state[key] = ADV_DEFAULTS[key];
          syncFilterUI();
          loadItems();
        } else {
          state[key] = "all";
          syncFilterUI();
          if (key === "quality" || key === "watchStatus") {
            state.visibleCount = GRID_PAGE_SIZE;
            renderGrid();
          } else loadItems();
        }
        return;
      }

      const category = event.target.closest("[data-category]");
      if (category) {
        state.category = category.getAttribute("data-category");
        syncFilterUI();
        closeSidebarDrawer();
        loadItems();
        return;
      }

      const pill = event.target.closest("[data-filter] [data-value]");
      if (pill) {
        const group = pill.closest("[data-filter]");
        const key = group.getAttribute("data-filter");
        state[key] = pill.getAttribute("data-value");
        syncFilterUI();
        if (key === "quality" || key === "watchStatus") {
          state.visibleCount = GRID_PAGE_SIZE;
          renderGrid();
        } else loadItems();
        return;
      }

      const actionEl = event.target.closest("[data-action]");
      if (!actionEl) return;
      event.stopPropagation();
      handleAction(
        actionEl.getAttribute("data-action"),
        actionEl.getAttribute("data-id"),
        actionEl,
      ).catch((error) => {
        if (ctx && typeof ctx.toast === "function") ctx.toast(error.message || "Action failed.", "error");
      });
    });

    dom.app.addEventListener("change", (event) => {
      const selectId = event.target.getAttribute("data-select-id");
      if (selectId) {
        const numeric = Number(selectId);
        if (event.target.checked) state.selectedIds.add(numeric);
        else state.selectedIds.delete(numeric);
        syncBulkBar();
        return;
      }
      if (event.target === dom.sortSelect) {
        state.sort = event.target.value;
        loadItems();
        return;
      }
      const advKey = event.target.getAttribute("data-adv");
      if (advKey && Object.prototype.hasOwnProperty.call(ADV_DEFAULTS, advKey)) {
        state[advKey] = event.target.value;
        syncFilterUI();
        loadItems();
      }
    });

    dom.app.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && event.target.closest && event.target.closest("[data-adv]")) {
        // Enter applies the advanced filter immediately (blur fires `change`).
        event.preventDefault();
        event.target.blur();
        return;
      }
      if (event.key !== "Enter" && event.key !== " ") return;
      const card = event.target.closest(".yv-card");
      if (!card || event.target !== card) return;
      event.preventDefault();
      handleAction("detail", card.getAttribute("data-id"));
    });

    if (dom.searchInput) {
      let timer = 0;
      dom.searchInput.addEventListener("input", () => {
        clearTimeout(timer);
        const value = dom.searchInput.value;
        timer = setTimeout(() => {
          state.search = value;
          ctx.onSearch(value);
          loadItems();
        }, 300);
      });
    }

    if (dom.sortSelect) {
      dom.sortSelect.value = SORT_KEYS.has(state.sort) ? state.sort : "recent";
    }

    if (dom.bulkToggle) {
      dom.bulkToggle.addEventListener("click", () => {
        state.bulkMode = !state.bulkMode;
        state.selectedIds.clear();
        syncBulkBar();
        renderGrid();
      });
    }
    if (dom.bulkClear) {
      dom.bulkClear.addEventListener("click", () => {
        state.bulkMode = false;
        state.selectedIds.clear();
        syncBulkBar();
        renderGrid();
      });
    }
    if (dom.bulkWatch) {
      dom.bulkWatch.addEventListener("click", async () => {
        const selected = state.items.filter((item) => state.selectedIds.has(Number(item.id)));
        if (!selected.length) return;
        const operation = async () => {
          const results = await Promise.allSettled(selected.map((item) => ctx.setWatched(item, 1)));
          state.selectedIds.clear();
          state.bulkMode = false;
          syncBulkBar();
          renderGrid();
          const failed = results.filter((result) => result.status === "rejected").length;
          ctx.toast(failed
            ? `${selected.length - failed} updated, ${failed} failed.`
            : `${selected.length} ${selected.length === 1 ? "video" : "videos"} marked as watched.`);
        };
        if (ctx.runAsyncAction) await ctx.runAsyncAction(dom.bulkWatch, operation, { busyText: "Saving..." });
        else await operation();
      });
    }
    if (dom.bulkPlaylist) {
      dom.bulkPlaylist.addEventListener("click", async () => {
        const ids = state.items
          .filter((item) => state.selectedIds.has(Number(item.id)))
          .map((item) => Number(item.id));
        if (!ids.length) return;
        const name = window.prompt("New playlist name:", "Your videos");
        if (!name || !name.trim()) return;
        const operation = async () => {
          await ctx.createPlaylist(name.trim(), ids);
          state.selectedIds.clear();
          state.bulkMode = false;
          syncBulkBar();
          renderGrid();
          ctx.toast(`Playlist "${name.trim()}" is being created`);
        };
        try {
          if (ctx.runAsyncAction) {
            await ctx.runAsyncAction(dom.bulkPlaylist, operation, { busyText: "Creating..." });
          } else {
            await operation();
          }
        } catch (err) {
          ctx.toast(err.message);
        }
      });
    }

    if (dom.sidebarOpen) dom.sidebarOpen.addEventListener("click", () => openSidebarDrawer(dom.sidebarOpen));
    if (dom.sidebarClose) dom.sidebarClose.addEventListener("click", closeSidebarDrawer);
    if (dom.backdrop) dom.backdrop.addEventListener("click", closeSidebarDrawer);
    if (dom.drawerClose) dom.drawerClose.addEventListener("click", closeDetailDrawer);
    if (dom.drawerOverlay) dom.drawerOverlay.addEventListener("click", closeDetailDrawer);
    if (dom.syncBtn) dom.syncBtn.addEventListener("click", () => {
      const operation = () => ctx.sync();
      if (ctx.runAsyncAction) ctx.runAsyncAction(dom.syncBtn, operation, { busyText: "Starting..." }).catch((error) => ctx.toast(error.message));
      else operation().catch((error) => ctx.toast(error.message));
    });
    if (dom.advancedToggle && dom.advancedBody) {
      dom.advancedToggle.addEventListener("click", () => {
        const open = dom.advancedBody.hidden;
        dom.advancedBody.hidden = !open;
        dom.advancedToggle.setAttribute("aria-expanded", String(open));
      });
    }
  }

  function openSidebarDrawer(trigger) {
    if (!dom.sidebar) return;
    sidebarFocusReturn = trigger || document.activeElement;
    dom.sidebar.classList.add("is-open");
    if (dom.backdrop) dom.backdrop.hidden = false;
    if (dom.sidebarOpen) dom.sidebarOpen.setAttribute("aria-expanded", "true");
  }

  function closeSidebarDrawer() {
    if (!dom.sidebar) return;
    dom.sidebar.classList.remove("is-open");
    if (dom.backdrop) dom.backdrop.hidden = true;
    if (dom.sidebarOpen) dom.sidebarOpen.setAttribute("aria-expanded", "false");
    const focusTarget = sidebarFocusReturn;
    sidebarFocusReturn = null;
    if (focusTarget && typeof focusTarget.focus === "function" && focusTarget.isConnected) {
      focusTarget.focus();
    }
  }

  function ensureDocumentListeners() {
    if (documentBound) return;
    documentBound = true;
    document.addEventListener("keydown", (event) => {
      if (!root || !root.isConnected || !document.getElementById("yv-app")) return;
      if (event.key === "Escape") {
        closeDetailDrawer();
        closeSidebarDrawer();
      }
    });
  }

  /* ------------------------------- Mounting ------------------------------- */

  function cacheDom() {
    const scope = root;
    dom.app = scope.querySelector("#yv-app");
    dom.sidebar = scope.querySelector("#yv-sidebar");
    dom.backdrop = scope.querySelector("#yv-backdrop");
    dom.sidebarOpen = scope.querySelector("#yv-sidebar-open");
    dom.sidebarClose = scope.querySelector("#yv-sidebar-close");
    dom.syncBtn = scope.querySelector("#yv-sync-btn");
    dom.totalBadge = scope.querySelector("#yv-total-badge");
    dom.searchInput = scope.querySelector("#yv-search-input");
    dom.activeChips = scope.querySelector("#yv-active-chips");
    dom.bulkToggle = scope.querySelector("#yv-bulk-toggle");
    dom.bulkBar = scope.querySelector("#yv-bulk-bar");
    dom.bulkCount = scope.querySelector("#yv-bulk-count");
    dom.bulkWatch = scope.querySelector("#yv-bulk-watch");
    dom.bulkPlaylist = scope.querySelector("#yv-bulk-playlist");
    dom.bulkClear = scope.querySelector("#yv-bulk-clear");
    dom.sortSelect = scope.querySelector("#yv-sort-select");
    dom.advancedToggle = scope.querySelector("#yv-advanced-toggle");
    dom.advancedBody = scope.querySelector("#yv-advanced-body");
    dom.spotlightSection = scope.querySelector("#yv-spotlight-section");
    dom.spotlightTrack = scope.querySelector("#yv-spotlight-track");
    dom.gridStatus = scope.querySelector("#yv-grid-status");
    dom.posterGrid = scope.querySelector("#yv-poster-grid");
    dom.drawerOverlay = scope.querySelector("#yv-drawer-overlay");
    dom.drawer = scope.querySelector("#yv-detail-drawer");
    dom.drawerClose = scope.querySelector("#yv-drawer-close");
    dom.drawerBody = scope.querySelector("#yv-drawer-body");
  }

  function loadFragment() {
    if (fragmentHtml !== null) return Promise.resolve(fragmentHtml);
    if (!fragmentPromise) {
      fragmentPromise = fetch("/static/your-videos/your-videos.html", { cache: "no-cache" })
        .then((response) => {
          if (!response.ok) throw new Error(`HTTP ${response.status}`);
          return response.text();
        })
        .then((html) => {
          fragmentHtml = html;
          return html;
        })
        .catch((error) => {
          fragmentPromise = null;
          throw error;
        });
    }
    return fragmentPromise;
  }

  function errorNode(message) {
    return `
      <div style="grid-column:1/-1;padding:56px 20px;text-align:center;color:var(--yv-text-secondary);">
        <p style="margin:0 0 14px;">The Your Videos view failed to load (${escapeHtml(message)}).</p>
        <button type="button" class="yv-btn yv-btn--primary" data-action="retry-mount">Try again</button>
      </div>
    `;
  }

  function mount(host, context) {
    const token = ++mountToken;
    if (itemsController) {
      itemsController.abort();
      itemsController = null;
    }
    root = host;
    ctx = context || lastContext || {};
    lastContext = ctx;
    state.items = Array.isArray(ctx.items) ? ctx.items : [];
    state.extraItems.clear();
    state.playlists = Array.isArray(ctx.playlists) ? ctx.playlists : [];
    if (typeof ctx.query === "string") state.search = ctx.query;
    if (ctx.sort && SORT_KEYS.has(ctx.sort)) state.sort = ctx.sort;
    state.loading = false;

    closeOverlays(true);
    ensureDocumentListeners();

    if (!root) return;
    root.innerHTML = '<div class="yv-skeleton" style="grid-column:1/-1;height:120px;" aria-hidden="true"></div>';

    return loadFragment().then((html) => {
      if (token !== mountToken || !root || !root.isConnected) return;
      if (ctx.isActive && !ctx.isActive()) return;
      root.innerHTML = html;
      cacheDom();
      bindRoot();
      if (dom.searchInput && dom.searchInput.value !== state.search) dom.searchInput.value = state.search;
      syncFilterUI();
      renderAll();
      // The bootstrap page is only a placeholder: the full library view is
      // filtered server-side so the result never depends on which bootstrap
      // pages happen to be loaded.
      loadFacets();
      loadItems();
    }).catch((error) => {
      if (token !== mountToken || !root) return;
      root.innerHTML = `<section id="yv-app" class="yv-shell"><main class="yv-main">${errorNode(error.message)}</main></section>`;
      cacheDom();
      bindRoot();
    });
  }

  function retryMount(trigger) {
    if (!lastContext || !root) return Promise.resolve();
    const operation = () => mount(root, lastContext);
    if (lastContext.runAsyncAction && trigger) {
      return lastContext.runAsyncAction(trigger, operation, { busyText: "Loading..." });
    }
    return operation();
  }

  function refresh(context) {
    if (context) {
      ctx = context;
      lastContext = ctx;
      if (typeof ctx.query === "string") state.search = ctx.query;
      state.playlists = Array.isArray(ctx.playlists) ? ctx.playlists : [];
    }
    if (dom.app && dom.app.isConnected) {
      if (dom.searchInput && dom.searchInput.value !== state.search) {
        dom.searchInput.value = state.search;
      }
      loadFacets();
      loadItems();
    } else if (root) {
      mount(root, ctx);
    }
  }

  function closeOverlays(silent) {
    state.activeDetailId = null;
    resetDrawerRecommendations();
    detailFocusReturn = null;
    sidebarFocusReturn = silent ? null : sidebarFocusReturn;
    if (dom.drawerOverlay) dom.drawerOverlay.hidden = true;
    if (dom.drawer) dom.drawer.hidden = true;
    if (dom.sidebar) dom.sidebar.classList.remove("is-open");
    if (dom.backdrop) dom.backdrop.hidden = true;
    unlockDrawerScroll();
    if (!silent && dom.sidebarOpen) dom.sidebarOpen.setAttribute("aria-expanded", "false");
  }

  function cancelPendingRequests() {
    state.fetchToken += 1;
    if (itemsController) {
      itemsController.abort();
      itemsController = null;
    }
  }

  function setSearch(value) {
    const next = String(value || "");
    if (state.search === next) return;
    state.search = next;
    if (dom.searchInput && dom.searchInput.value !== state.search) dom.searchInput.value = state.search;
    if (dom.app) loadItems();
  }

  window.TorBoxYourVideos = {
    mount,
    refresh,
    closeOverlays,
    cancelPendingRequests,
    setSearch,
    retryMount,
  };

  // A fragment load failure renders its own retry button; wire it through the
  // same delegated listener without exposing a second entry point.
  document.addEventListener("click", (event) => {
    const retry = event.target.closest('[data-action="retry-mount"]');
    if (retry) retryMount(retry).catch((error) => {
      if (lastContext && typeof lastContext.toast === "function") lastContext.toast(error.message, "error");
    });
  });
})();
