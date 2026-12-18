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
  /* D-21f: one screenful is 40 cards and "Muat lebih banyak" adds 40. The grid
     used to render a hard 200 of up to 1.120 items while the label claimed
     everything was on screen, so most of the library had no way in. */
  const GRID_PAGE_SIZE = 40;
  const WATCH_LABELS = {
    watched: "Sudah ditonton", unwatched: "Belum ditonton", in_progress: "Sedang ditonton",
  };
  const METADATA_LABELS = {
    complete: "Metadata lengkap", incomplete: "Metadata belum lengkap",
    poster: "Ada cover", no_poster: "Tanpa cover",
  };
  /* #20/#21: card meta used to print the raw `content_category` enum and the
     on-disk file name. These labels keep the internal keys out of the UI, and
     `displayTitle` prefers the parsed title over a file name. */
  const CATEGORY_LABELS = {
    general_movie: "Film umum",
    tv_show: "Serial TV",
    anime: "Anime",
    donghua: "Donghua",
    indo: "Film Indonesia",
    indo_movie: "Film Indonesia",
    english_adult: "English Adult",
    jav: "JAV",
  };
  const VIDEO_EXT_RE = /\.(mkv|mp4|avi|mov|m4v|wmv|flv|webm|ts|mpg|mpeg|m2ts|rmvb|vob|ogv)$/i;
  const EXT_WORD_RE = /\s+(mkv|mp4|avi|mov|m4v|wmv|flv|webm|m2ts|rmvb|vob|ogv)$/i;
  const SITE_PREFIX_RE = /^[a-z0-9][a-z0-9._-]*\.(com|net|org|cc|xyz|tv|me|info|club|vip|io|co|site|link|top)@/i;
  const FILE_NOISE_RE = /\b(2160p|1080p|720p|480p|4k|uhd|hdr10?|10bit|8bit|web[- ]?dl|webrip|bluray|blu[- ]?ray|brrip|bdrip|dvdrip|hdtv|x264|x265|h264|h265|hevc|avc|aac(\d(\.\d)?)?|ac3|dts|ddp?5\.1|proper|repack|uncensored)\b/gi;

  const state = {
    items: [],
    playlists: [],
    category: "all",
    source: "all",
    quality: "all",
    watchStatus: "all",
    search: "",
    sort: "recent",
    layout: "grid",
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
    return cleaned || parsed || "Tanpa judul";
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
    return state.items.find((item) => Number(item.id) === numeric) || null;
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
        if (ctx && typeof ctx.toast === "function") ctx.toast(error.message || "Gagal memuat filter.", "error");
        return;
      }
      state.fetchError = error.message || "Gagal memuat pustaka.";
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
    dom.gridStatus.textContent = "Memuat pustaka video...";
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
        all: "Semua", general_movie: "Film", tv_show: "Serial TV", anime: "Anime",
        donghua: "Donghua", indo: "Indonesia", english_adult: "English Adult", jav: "JAV",
      };
      return labels[state.category] || CATEGORY_LABELS[state.category] || state.category;
    }
    if (key === "source") return state.source === "cloud" ? "Cloud" : "Lokal";
    if (key === "quality") return state.quality;
    if (key === "watchStatus") return WATCH_LABELS[state.watchStatus] || state.watchStatus.replace("_", " ");
    if (key === "ratingMin") return `Rating ≥ ${state.ratingMin}`;
    if (key === "yearFrom") return `Tahun ≥ ${state.yearFrom}`;
    if (key === "yearTo") return `Tahun ≤ ${state.yearTo}`;
    if (key === "genre") return `Genre: ${state.genre} (${state.genreMode === "and" ? "semua" : "salah satu"})`;
    if (key === "director") return `Sutradara: ${state.director}`;
    if (key === "cast") return `Pemain: ${state.cast}`;
    if (key === "durationMin") return `Durasi ≥ ${state.durationMin}m`;
    if (key === "durationMax") return `Durasi ≤ ${state.durationMax}m`;
    if (key === "metadata") return METADATA_LABELS[state.metadata] || state.metadata;
    return "";
  }

  function renderActiveChips() {
    if (!dom.activeChips) return;
    const chips = [];
    if (state.category !== "all") chips.push({ key: "category", label: `Kategori: ${chipLabel("category")}` });
    if (state.source !== "all") chips.push({ key: "source", label: `Sumber: ${chipLabel("source")}` });
    if (state.quality !== "all") chips.push({ key: "quality", label: `Resolusi: ${state.quality}` });
    if (state.watchStatus !== "all") chips.push({ key: "watchStatus", label: `Status: ${chipLabel("watchStatus")}` });
    if (state.search.trim()) chips.push({ key: "search", label: `Pencarian: "${state.search.trim()}"` });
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
          <button type="button" data-clear-filter="${chip.key}" aria-label="Hapus filter ${escapeHtml(chip.label)}">×</button>
        </span>
      `).join("")}
      <button type="button" class="yv-btn yv-btn--ghost" data-action="reset-filters">Hapus semua</button>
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
      progress > 0 ? `${progress}% ditonton` : "Siap diputar",
    ].filter(Boolean).join(" • ");
    return `
      <article class="yv-hero-card" role="listitem">
        ${poster ? `<img class="yv-hero-card__bg" src="${escapeHtml(poster)}" alt="" loading="lazy">` : ""}
        <div class="yv-hero-card__scrim"></div>
        <div class="yv-hero-card__content">
          <div class="yv-hero-card__pills">
            <span class="yv-badge">${item.source_type === "cloud" ? "☁️ Cloud" : "💾 Lokal"}</span>
            ${extractQuality(item) ? `<span class="yv-badge">${escapeHtml(extractQuality(item))}</span>` : ""}
            ${subtitleBadge(item) ? `<span class="yv-badge">${escapeHtml(subtitleBadge(item))}</span>` : ""}
          </div>
          <h3 class="yv-hero-card__title" title="${escapeHtml(title)}">${escapeHtml(title)}</h3>
          <p class="yv-hero-card__meta">${escapeHtml(meta)}</p>
          ${hint ? `<p class="yv-hero-card__file">${escapeHtml(hint)}</p>` : ""}
          <div class="yv-hero-card__actions">
            <button type="button" class="yv-btn yv-btn--primary" data-action="play" data-id="${item.id}">▶ Putar</button>
            <button type="button" class="yv-btn yv-btn--glass" data-action="vlc" data-id="${item.id}" title="Putar dengan VLC">VLC</button>
            <button type="button" class="yv-btn yv-btn--glass" data-action="mpv" data-id="${item.id}" title="Putar dengan MPV">MPV</button>
            <button type="button" class="yv-btn yv-btn--glass" data-action="detail" data-id="${item.id}" title="Detail" aria-label="Detail">ⓘ</button>
          </div>
        </div>
        ${progress > 0 ? `<div class="yv-progress-bar"><div class="yv-progress-bar__fill" style="width:${progress}%"></div></div>` : ""}
      </article>
    `;
  }

  function renderSpotlight(items) {
    if (!dom.spotlightSection) return;
    const inProgress = items.filter((item) => !isWatched(item) && getProgressPercent(item) > 0);
    const featured = inProgress.length ? inProgress.slice(0, 3) : items.slice(0, 3);
    if (!featured.length) {
      dom.spotlightSection.hidden = true;
      return;
    }
    dom.spotlightSection.hidden = false;
    const heading = root.querySelector("#yv-spotlight-heading");
    if (heading) heading.textContent = inProgress.length ? "Lanjutkan menonton" : "Sorotan terbaru";
    dom.spotlightTrack.innerHTML = featured.map(heroCardHtml).join("");
  }

  function cardHtml(item) {
    const quality = extractQuality(item);
    const rating = Number(item.rating) || Number(item.rating_star) || 0;
    const sub = subtitleBadge(item);
    const watched = isWatched(item);
    const needsReview = String(item.classification_status || "") === "needs_review";
    const selected = state.selectedIds.has(Number(item.id));
    const blur = HOVER_BLUR_CATEGORIES.has(String(item.content_category || "").toLowerCase());
    const poster = posterFor(item);
    const title = displayTitle(item);
    const hint = fileHint(item);
    const meta = cardMeta(item, rating) || categoryLabel(item.content_category);

    return `
      <article class="yv-card${blur ? " yv-card--adult-blur" : ""}" role="listitem" tabindex="0"
               data-action="detail" data-id="${item.id}" aria-label="${escapeHtml(title)}">
        <div class="yv-card__media">
          ${state.bulkMode ? `<input type="checkbox" class="yv-card__select-box" data-select-id="${item.id}"${selected ? " checked" : ""} aria-label="Pilih ${escapeHtml(title)}">` : ""}
          ${poster
            ? `<img class="yv-card__poster" src="${escapeHtml(poster)}" alt="${escapeHtml(title)}" loading="lazy" decoding="async" data-title="${escapeHtml(title)}">`
            : `<div class="yv-card__monogram">${escapeHtml(title)}</div>`}
          <div class="yv-card__tl">
            <span class="yv-badge">${item.source_type === "cloud" ? "☁️ Cloud" : "💾 Lokal"}</span>
            ${quality ? `<span class="yv-badge">${quality}</span>` : ""}
          </div>
          <div class="yv-card__tr">
            ${sub ? `<span class="yv-badge">${escapeHtml(sub)}</span>` : ""}
            ${watched ? '<span class="yv-badge yv-badge--emerald">✓</span>' : ""}
          </div>
          ${needsReview
            ? '<div class="yv-card__bl"><span class="yv-badge yv-badge--amber">Perlu tinjauan</span></div>'
            : ""}
          <div class="yv-card__overlay">
            <div class="yv-card__quick-row">
              <button type="button" class="yv-card__play-cta" data-action="play" data-id="${item.id}">▶ Putar sekarang</button>
              <button type="button" class="yv-card__mini-btn" data-action="vlc" data-id="${item.id}" title="Putar dengan VLC" aria-label="Putar dengan VLC">V</button>
              <button type="button" class="yv-card__mini-btn" data-action="mpv" data-id="${item.id}" title="Putar dengan MPV" aria-label="Putar dengan MPV">M</button>
              <button type="button" class="yv-card__mini-btn" data-action="detail" data-id="${item.id}" title="Detail" aria-label="Detail">ⓘ</button>
            </div>
          </div>
        </div>
        <div class="yv-card__footer">
          <h3 class="yv-card__title" title="${escapeHtml(title)}">${escapeHtml(title)}</h3>
          <p class="yv-card__meta">${escapeHtml(meta)}</p>
          ${hint ? `<p class="yv-card__file" title="${escapeHtml(hint)}">${escapeHtml(hint)}</p>` : ""}
        </div>
        <div class="yv-card__list-actions">
          <button type="button" class="yv-btn yv-btn--primary" data-action="play" data-id="${item.id}">▶ Putar</button>
          <button type="button" class="yv-btn yv-btn--glass" data-action="vlc" data-id="${item.id}">VLC</button>
          <button type="button" class="yv-btn yv-btn--glass" data-action="mpv" data-id="${item.id}">MPV</button>
          <button type="button" class="yv-btn yv-btn--glass" data-action="detail" data-id="${item.id}">ⓘ Detail</button>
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
      dom.gridStatus.textContent = "Gagal memuat pustaka.";
      dom.posterGrid.innerHTML = `
        <div style="grid-column:1/-1;padding:56px 20px;text-align:center;color:var(--yv-text-secondary);">
          <p style="margin:0 0 14px;">Pustaka gagal dimuat (${escapeHtml(state.fetchError)}).</p>
          <button type="button" class="yv-btn yv-btn--primary" data-action="reload-items">Coba lagi</button>
        </div>
      `;
      return;
    }
    const filtered = getFilteredItems();
    renderActiveChips();
    renderSpotlight(filtered);

    const serverTotal = Number(state.total) || state.items.length;
    const shown = Math.min(filtered.length, state.visibleCount);
    dom.gridStatus.textContent = filtered.length === state.items.length
      ? `Menampilkan ${shown} dari ${serverTotal} video`
      : `Menampilkan ${shown} dari ${filtered.length} hasil (total ${serverTotal} video)`;
    dom.posterGrid.classList.toggle("is-list-view", state.layout === "list");

    if (!filtered.length) {
      const libraryEmpty = !(state.facets && state.facets.total > 0);
      dom.posterGrid.innerHTML = `
        <div style="grid-column:1/-1;padding:56px 20px;text-align:center;color:var(--yv-text-secondary);">
          ${libraryEmpty
            ? "Belum ada video di pustaka. Sinkronkan TorBox Cloud atau pindai folder lokal untuk memulai."
            : `Tidak ada video yang cocok dengan filter saat ini. <button type="button" class="yv-btn yv-btn--glass" data-action="reset-filters" style="margin-left:8px;">Reset filter</button>`}
          <div class="yv-hero-card__actions" style="justify-content:center;margin-top:16px;">
            <button type="button" class="yv-btn yv-btn--primary" data-action="sync">Sinkronkan Cloud</button>
            <button type="button" class="yv-btn yv-btn--glass" data-action="scan">Pindai Lokal</button>
          </div>
        </div>
      `;
      return;
    }

    const remaining = filtered.length - shown;
    const moreHtml = remaining > 0
      ? `<div class="yv-grid-more"><button type="button" class="yv-btn yv-btn--glass" data-action="load-more">Muat lebih banyak (${remaining} lagi)</button></div>`
      : "";
    dom.posterGrid.innerHTML = filtered.slice(0, shown).map(cardHtml).join("") + moreHtml;
  }

  function syncBulkBar() {
    if (!dom.bulkBar) return;
    dom.bulkBar.hidden = !state.bulkMode;
    const count = state.selectedIds.size;
    if (dom.bulkCount) dom.bulkCount.textContent = `${count} dipilih`;
    // Nothing selected means nothing to act on: a dead click that still looks
    // enabled is the fastest way to lose trust in the bulk flow.
    if (dom.bulkWatch) dom.bulkWatch.disabled = count === 0;
    if (dom.bulkPlaylist) dom.bulkPlaylist.disabled = count === 0;
    if (dom.bulkToggle) dom.bulkToggle.setAttribute("aria-pressed", String(state.bulkMode));
    const toggleLabel = dom.bulkToggle ? dom.bulkToggle.querySelector("span") : null;
    if (toggleLabel) toggleLabel.textContent = state.bulkMode ? "Selesai" : "Pilih beberapa";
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
            <h2 id="yv-drawer-title" class="yv-drawer__title">${escapeHtml(title)}</h2>
            <p class="yv-card__meta">${escapeHtml([item.year, runtime, item.studio].filter(Boolean).join(" • "))}</p>
          </div>
        </div>
        <div class="yv-drawer__pills">
          <span class="yv-badge">${item.source_type === "cloud" ? "☁️ TorBox Cloud" : "💾 Disk Lokal"}</span>
          ${quality ? `<span class="yv-badge">${quality}</span>` : ""}
          ${formatBytes(item.file_size) ? `<span class="yv-badge">${formatBytes(item.file_size)}</span>` : ""}
          ${subtitleBadge(item) ? `<span class="yv-badge">${escapeHtml(subtitleBadge(item))}</span>` : ""}
           ${item.classification_status === "needs_review" ? '<span class="yv-badge yv-badge--amber">Perlu tinjauan</span>' : ""}
          ${progress > 0 ? `<span class="yv-badge">${progress}% ditonton</span>` : ""}
        </div>
        <p class="yv-drawer__synopsis">${escapeHtml(item.plot || "Belum ada sinopsis untuk item ini.")}</p>
        <div class="yv-drawer__actions">
          <button type="button" class="yv-btn yv-btn--primary" data-action="play" data-id="${item.id}">▶ Putar di Browser</button>
          <button type="button" class="yv-btn yv-btn--glass" data-action="vlc" data-id="${item.id}" title="Putar dengan VLC">VLC</button>
          <button type="button" class="yv-btn yv-btn--glass" data-action="mpv" data-id="${item.id}" title="Putar dengan MPV">MPV</button>
          <button type="button" class="yv-btn yv-btn--glass" data-action="watched" data-id="${item.id}">${watched ? "✓ Tandai belum ditonton" : "✓ Tandai ditonton"}</button>
          <button type="button" class="yv-btn yv-btn--glass" data-action="playlist" data-id="${item.id}">+ Playlist</button>
          <a class="yv-btn yv-btn--glass" href="${escapeHtml(ctx && ctx.remoteM3u ? ctx.remoteM3u(item) : "")}" download>Remote M3U</a>
        </div>
        <div class="yv-drawer__meta-grid">
          <div class="yv-drawer__meta-item"><span>Kategori</span>${escapeHtml(category)}</div>
          <div class="yv-drawer__meta-item"><span>Pemeran</span>${escapeHtml(cast)}</div>
          <div class="yv-drawer__meta-item" style="grid-column:1/-1;"><span>Playlist</span>${
            playlists.length
              ? playlists.map((pl) => `<span class="yv-badge">${escapeHtml(pl.name || "Playlist")}</span>`).join(" ")
              : "Belum masuk playlist mana pun."
          }</div>
          <div class="yv-drawer__meta-item" style="grid-column:1/-1;"><span>Nama file</span>${escapeHtml(item.file_name || "—")}</div>
        </div>
      </div>
    `;
  }

  function openDetailDrawer(id, trigger) {
    const item = findItem(id);
    if (!item || !dom.drawerBody) return;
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
    // List rows are compact; fetch the rich detail once per item for the
    // synopsis/cast section without shipping it for the whole library.
    if (!item._detailed) {
      fetch(`/api/media/${item.id}`, { headers: { Accept: "application/json" }, cache: "no-store" })
        .then((response) => (response.ok ? response.json() : null))
        .then((data) => {
          if (!data || !data.item) return;
          Object.assign(item, data.item, { _detailed: true });
          if (state.activeDetailId === Number(item.id)) dom.drawerBody.innerHTML = drawerHtml(item);
        })
        .catch(() => {});
    }
  }

  function closeDetailDrawer() {
    state.activeDetailId = null;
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

    if (action === "detail") {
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
          await ctx.runAsyncAction(trigger, operation, { busyText: "Menyimpan..." });
        } else {
          await operation();
        }
        ctx.toast(next ? "Ditandai sudah ditonton" : "Ditandai belum ditonton");
        renderGrid();
        if (state.activeDetailId === Number(item.id)) openDetailDrawer(item.id);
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
        await ctx.runAsyncAction(trigger, () => ctx.sync(), { busyText: "Memulai..." });
      } else {
        await ctx.sync();
      }
      return;
    }
    if (action === "scan") {
      if (ctx.runAsyncAction && trigger) {
        await ctx.runAsyncAction(trigger, () => ctx.scan(), { busyText: "Memulai..." });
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
    dom.app.querySelectorAll("[data-layout]").forEach((btn) => {
      const active = btn.getAttribute("data-layout") === state.layout;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", String(active));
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

      const layout = event.target.closest("[data-layout]");
      if (layout) {
        state.layout = layout.getAttribute("data-layout");
        syncFilterUI();
        renderGrid();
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
        if (ctx && typeof ctx.toast === "function") ctx.toast(error.message || "Aksi gagal.", "error");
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
            ? `${selected.length - failed} diperbarui, ${failed} gagal.`
            : `${selected.length} video ditandai ditonton.`);
        };
        if (ctx.runAsyncAction) await ctx.runAsyncAction(dom.bulkWatch, operation, { busyText: "Menyimpan..." });
        else await operation();
      });
    }
    if (dom.bulkPlaylist) {
      dom.bulkPlaylist.addEventListener("click", async () => {
        const ids = state.items
          .filter((item) => state.selectedIds.has(Number(item.id)))
          .map((item) => Number(item.id));
        if (!ids.length) return;
        const name = window.prompt("Nama playlist baru:", "Video Saya");
        if (!name || !name.trim()) return;
        const operation = async () => {
          await ctx.createPlaylist(name.trim(), ids);
          state.selectedIds.clear();
          state.bulkMode = false;
          syncBulkBar();
          renderGrid();
          ctx.toast(`Playlist "${name.trim()}" sedang dibuat`);
        };
        try {
          if (ctx.runAsyncAction) {
            await ctx.runAsyncAction(dom.bulkPlaylist, operation, { busyText: "Membuat..." });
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
      if (ctx.runAsyncAction) ctx.runAsyncAction(dom.syncBtn, operation, { busyText: "Memulai..." }).catch((error) => ctx.toast(error.message));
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
        <p style="margin:0 0 14px;">Tampilan Video Saya gagal dimuat (${escapeHtml(message)}).</p>
        <button type="button" class="yv-btn yv-btn--primary" data-action="retry-mount">Coba lagi</button>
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
      return lastContext.runAsyncAction(trigger, operation, { busyText: "Memuat..." });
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
