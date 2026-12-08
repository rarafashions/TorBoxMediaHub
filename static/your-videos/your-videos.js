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
  const SORT_KEYS = new Set(["recent", "title", "year", "rating", "size"]);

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
  let documentBound = false;
  let previousOverflow = "";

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

  /* --------------------------- Filtering & sorting ------------------------ */

  function getFilteredItems() {
    const query = state.search.trim().toLowerCase();
    const list = state.items.filter((item) => {
      if (!matchesCategory(item, state.category)) return false;
      if (state.source !== "all" && item.source_type !== state.source) return false;
      if (state.quality !== "all" && extractQuality(item) !== state.quality) return false;

      const watched = isWatched(item);
      const progress = getProgressPercent(item);
      if (state.watchStatus === "watched" && !watched) return false;
      if (state.watchStatus === "unwatched" && (watched || progress > 0)) return false;
      if (state.watchStatus === "in_progress" && (watched || progress <= 0)) return false;

      if (query) {
        const cast = Array.isArray(item.actresses) ? item.actresses.join(" ") : (item.actors || "");
        const haystack = [item.title, item.file_name, cast, item.studio, item.code_id]
          .filter(Boolean).join(" ").toLowerCase();
        if (!haystack.includes(query)) return false;
      }
      return true;
    });

    const titleOf = (x) => String(x.title || x.file_name || "").toLowerCase();
    list.sort((a, b) => {
      switch (state.sort) {
        case "title":
          return titleOf(a).localeCompare(titleOf(b), "id");
        case "year":
          return (Number(b.year) || 0) - (Number(a.year) || 0) || titleOf(a).localeCompare(titleOf(b), "id");
        case "rating":
          return (Number(b.rating) || Number(b.rating_star) || 0) - (Number(a.rating) || Number(a.rating_star) || 0)
            || titleOf(a).localeCompare(titleOf(b), "id");
        case "size":
          return (Number(b.file_size) || 0) - (Number(a.file_size) || 0);
        default:
          return String(b.updated_at || b.created_at || b.id)
            .localeCompare(String(a.updated_at || a.created_at || a.id));
      }
    });
    return list;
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
    if (dom.totalBadge) dom.totalBadge.textContent = state.items.length;
    if (!dom.app) return;
    dom.app.querySelectorAll("[data-cat-count]").forEach((node) => {
      node.textContent = state.items.filter((item) => matchesCategory(item, node.getAttribute("data-cat-count"))).length;
    });
  }

  function chipLabel(key) {
    if (key === "category") {
      const labels = {
        all: "All", general_movie: "Movies", tv_show: "TV Shows", anime: "Anime",
        donghua: "Donghua", indo: "Indonesian", english_adult: "Specialized / 18+", jav: "JAV",
      };
      return labels[state.category] || state.category;
    }
    if (key === "source") return state.source === "cloud" ? "Cloud" : "Local";
    if (key === "quality") return state.quality;
    if (key === "watchStatus") return state.watchStatus.replace("_", " ");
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
      <button type="button" class="yv-btn yv-btn--ghost" data-action="reset-filters">Reset All</button>
    `;
  }

  function heroCardHtml(item) {
    const progress = getProgressPercent(item);
    const poster = posterFor(item);
    const title = item.title || item.file_name || "Tanpa judul";
    return `
      <article class="yv-hero-card" role="listitem">
        ${poster ? `<img class="yv-hero-card__bg" src="${escapeHtml(poster)}" alt="" loading="lazy">` : ""}
        <div class="yv-hero-card__scrim"></div>
        <div class="yv-hero-card__content">
          <div class="yv-hero-card__pills">
            <span class="yv-badge">${item.source_type === "cloud" ? "☁️ Cloud" : "💾 Local"}</span>
            ${extractQuality(item) ? `<span class="yv-badge">${escapeHtml(extractQuality(item))}</span>` : ""}
            ${subtitleBadge(item) ? `<span class="yv-badge">${escapeHtml(subtitleBadge(item))}</span>` : ""}
          </div>
          <h3 class="yv-hero-card__title">${escapeHtml(title)}</h3>
          <p class="yv-hero-card__meta">${escapeHtml(
            [item.year, formatRuntime(item), progress > 0 ? `${progress}% ditonton` : "Siap diputar"]
              .filter(Boolean).join(" • ")
          )}</p>
          <div class="yv-hero-card__actions">
            <button type="button" class="yv-btn yv-btn--primary" data-action="play" data-id="${item.id}">▶ Play</button>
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
    if (heading) heading.textContent = inProgress.length ? "Lanjutkan Menonton" : "Sorotan Terbaru";
    dom.spotlightTrack.innerHTML = featured.map(heroCardHtml).join("");
  }

  function cardHtml(item) {
    const quality = extractQuality(item);
    const runtime = formatRuntime(item);
    const rating = Number(item.rating) || Number(item.rating_star) || 0;
    const sub = subtitleBadge(item);
    const watched = isWatched(item);
    const needsReview = String(item.classification_status || "") === "needs_review";
    const selected = state.selectedIds.has(Number(item.id));
    const blur = HOVER_BLUR_CATEGORIES.has(String(item.content_category || "").toLowerCase());
    const poster = posterFor(item);
    const title = item.title || item.file_name || "Tanpa judul";
    const meta = [item.year, runtime, rating > 0 ? `★ ${rating.toFixed(1)}` : ""]
      .filter(Boolean).join(" • ") || (item.content_category || "");

    return `
      <article class="yv-card${blur ? " yv-card--adult-blur" : ""}" role="listitem" tabindex="0"
               data-action="detail" data-id="${item.id}" aria-label="${escapeHtml(title)}">
        <div class="yv-card__media">
          ${state.bulkMode ? `<input type="checkbox" class="yv-card__select-box" data-select-id="${item.id}"${selected ? " checked" : ""} aria-label="Pilih ${escapeHtml(title)}">` : ""}
          ${poster
            ? `<img class="yv-card__poster" src="${escapeHtml(poster)}" alt="${escapeHtml(title)}" loading="lazy" decoding="async" data-title="${escapeHtml(title)}">`
            : `<div class="yv-card__monogram">${escapeHtml(title)}</div>`}
          <div class="yv-card__tl">
            <span class="yv-badge">${item.source_type === "cloud" ? "☁️ Cloud" : "💾 Local"}</span>
            ${quality ? `<span class="yv-badge">${quality}</span>` : ""}
          </div>
          <div class="yv-card__tr">
            ${sub ? `<span class="yv-badge">${escapeHtml(sub)}</span>` : ""}
            ${watched ? '<span class="yv-badge yv-badge--emerald">✓</span>' : ""}
          </div>
          <div class="yv-card__bl">
            ${needsReview
              ? '<span class="yv-badge yv-badge--amber">NEEDS REVIEW</span>'
              : '<span class="yv-badge yv-badge--emerald">IN LIBRARY</span>'}
          </div>
          <div class="yv-card__overlay">
            <div class="yv-card__quick-row">
              <button type="button" class="yv-card__play-cta" data-action="play" data-id="${item.id}">▶ Play Now</button>
              <button type="button" class="yv-card__mini-btn" data-action="vlc" data-id="${item.id}" title="Putar dengan VLC" aria-label="Putar dengan VLC">V</button>
              <button type="button" class="yv-card__mini-btn" data-action="mpv" data-id="${item.id}" title="Putar dengan MPV" aria-label="Putar dengan MPV">M</button>
              <button type="button" class="yv-card__mini-btn" data-action="detail" data-id="${item.id}" title="Detail" aria-label="Detail">ⓘ</button>
            </div>
          </div>
        </div>
        <div class="yv-card__footer">
          <h3 class="yv-card__title">${escapeHtml(title)}</h3>
          <p class="yv-card__meta">${escapeHtml(meta)}</p>
        </div>
        <div class="yv-card__list-actions">
          <button type="button" class="yv-btn yv-btn--primary" data-action="play" data-id="${item.id}">▶ Play</button>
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
    const filtered = getFilteredItems();
    renderActiveChips();
    renderSpotlight(filtered);

    dom.gridStatus.textContent = `Menampilkan ${filtered.length} dari ${state.items.length} video`;
    dom.posterGrid.classList.toggle("is-list-view", state.layout === "list");

    if (!filtered.length) {
      dom.posterGrid.innerHTML = `
        <div style="grid-column:1/-1;padding:56px 20px;text-align:center;color:var(--yv-text-secondary);">
          ${state.items.length
            ? "Tidak ada video yang cocok dengan filter saat ini. Ubah filter atau kata kunci pencarian."
            : "Belum ada video di pustaka. Sinkronkan TorBox Cloud atau pindai folder lokal untuk memulai."}
          <div class="yv-hero-card__actions" style="justify-content:center;margin-top:16px;">
            <button type="button" class="yv-btn yv-btn--primary" data-action="sync">Sinkronkan Cloud</button>
            <button type="button" class="yv-btn yv-btn--glass" data-action="scan">Pindai Lokal</button>
          </div>
        </div>
      `;
      return;
    }

    dom.posterGrid.innerHTML = filtered.slice(0, 200).map(cardHtml).join("");
  }

  function syncBulkBar() {
    if (!dom.bulkBar) return;
    dom.bulkBar.hidden = !state.bulkMode;
    if (dom.bulkCount) dom.bulkCount.textContent = `${state.selectedIds.size} dipilih`;
    if (dom.bulkToggle) dom.bulkToggle.setAttribute("aria-pressed", String(state.bulkMode));
    const toggleLabel = dom.bulkToggle ? dom.bulkToggle.querySelector("span") : null;
    if (toggleLabel) toggleLabel.textContent = state.bulkMode ? "Selesai" : "Pilih Beberapa";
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

    return `
      <div class="yv-drawer__hero">
        ${poster ? `<img class="yv-drawer__hero-img" src="${escapeHtml(poster)}" alt="">` : ""}
        <div class="yv-drawer__hero-fade"></div>
      </div>
      <div class="yv-drawer__content">
        <div class="yv-drawer__header">
          ${poster
            ? `<img class="yv-drawer__thumb" src="${escapeHtml(poster)}" alt="${escapeHtml(item.title || item.file_name || "")}">`
            : `<div class="yv-drawer__thumb yv-card__monogram">${escapeHtml(item.title || item.file_name || "Video")}</div>`}
          <div>
            <h2 id="yv-drawer-title" class="yv-drawer__title">${escapeHtml(item.title || item.file_name || "Tanpa judul")}</h2>
            <p class="yv-card__meta">${escapeHtml([item.year, runtime, item.studio].filter(Boolean).join(" • "))}</p>
          </div>
        </div>
        <div class="yv-drawer__pills">
          <span class="yv-badge">${item.source_type === "cloud" ? "☁️ TorBox Cloud" : "💾 Disk Lokal"}</span>
          ${quality ? `<span class="yv-badge">${quality}</span>` : ""}
          ${formatBytes(item.file_size) ? `<span class="yv-badge">${formatBytes(item.file_size)}</span>` : ""}
          ${subtitleBadge(item) ? `<span class="yv-badge">${escapeHtml(subtitleBadge(item))}</span>` : ""}
          <span class="yv-badge ${item.classification_status === "needs_review" ? "yv-badge--amber" : "yv-badge--emerald"}">
            ${item.classification_status === "needs_review" ? "NEEDS REVIEW" : "IN LIBRARY"}
          </span>
          ${progress > 0 ? `<span class="yv-badge">${progress}% ditonton</span>` : ""}
        </div>
        <p class="yv-drawer__synopsis">${escapeHtml(item.plot || "Belum ada sinopsis untuk item ini.")}</p>
        <div class="yv-drawer__actions">
          <button type="button" class="yv-btn yv-btn--primary" data-action="play" data-id="${item.id}">▶ Putar di Browser</button>
          <button type="button" class="yv-btn yv-btn--glass" data-action="vlc" data-id="${item.id}" title="Putar dengan VLC">VLC</button>
          <button type="button" class="yv-btn yv-btn--glass" data-action="mpv" data-id="${item.id}" title="Putar dengan MPV">MPV</button>
          <button type="button" class="yv-btn yv-btn--glass" data-action="watched" data-id="${item.id}">${watched ? "✓ Belum Ditonton" : "✓ Tandai Ditonton"}</button>
          <button type="button" class="yv-btn yv-btn--glass" data-action="playlist" data-id="${item.id}">+ Playlist</button>
          <a class="yv-btn yv-btn--glass" href="${escapeHtml(ctx && ctx.remoteM3u ? ctx.remoteM3u(item) : "")}" download>Remote M3U</a>
        </div>
        <div class="yv-drawer__meta-grid">
          <div class="yv-drawer__meta-item"><span>Kategori</span>${escapeHtml(item.content_category || "—")}</div>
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

  function openDetailDrawer(id) {
    const item = findItem(id);
    if (!item || !dom.drawerBody) return;
    state.activeDetailId = Number(item.id);
    dom.drawerBody.innerHTML = drawerHtml(item);
    dom.drawerOverlay.hidden = false;
    dom.drawer.hidden = false;
    if (!previousOverflow) previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const closeBtn = root.querySelector("#yv-drawer-close");
    if (closeBtn) closeBtn.focus();
  }

  function closeDetailDrawer() {
    state.activeDetailId = null;
    if (dom.drawerOverlay) dom.drawerOverlay.hidden = true;
    if (dom.drawer) dom.drawer.hidden = true;
    if (previousOverflow) {
      document.body.style.overflow = previousOverflow;
      previousOverflow = "";
    }
  }

  /* ------------------------------ API actions ----------------------------- */

  async function handleAction(action, id) {
    const item = id ? findItem(id) : null;

    if (action === "detail") {
      openDetailDrawer(id);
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
        await ctx.setWatched(item, next);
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
      ctx.sync();
      return;
    }
    if (action === "scan") {
      ctx.scan();
      return;
    }
    if (action === "reset-filters") {
      state.category = "all";
      state.source = "all";
      state.quality = "all";
      state.watchStatus = "all";
      state.search = "";
      if (dom.searchInput) dom.searchInput.value = "";
      ctx.onSearch("");
      syncFilterUI();
      renderGrid();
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
        } else {
          state[key] = "all";
        }
        syncFilterUI();
        renderGrid();
        return;
      }

      const category = event.target.closest("[data-category]");
      if (category) {
        state.category = category.getAttribute("data-category");
        syncFilterUI();
        closeSidebarDrawer();
        renderGrid();
        return;
      }

      const pill = event.target.closest("[data-filter] [data-value]");
      if (pill) {
        const group = pill.closest("[data-filter]");
        state[group.getAttribute("data-filter")] = pill.getAttribute("data-value");
        syncFilterUI();
        renderGrid();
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
      handleAction(actionEl.getAttribute("data-action"), actionEl.getAttribute("data-id"));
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
        renderGrid();
      }
    });

    dom.app.addEventListener("keydown", (event) => {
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
          renderGrid();
        }, 150);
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
        const results = await Promise.allSettled(selected.map((item) => ctx.setWatched(item, 1)));
        state.selectedIds.clear();
        state.bulkMode = false;
        syncBulkBar();
        renderGrid();
        const failed = results.filter((result) => result.status === "rejected").length;
        ctx.toast(failed
          ? `${selected.length - failed} diperbarui, ${failed} gagal.`
          : `${selected.length} video ditandai ditonton.`);
      });
    }
    if (dom.bulkPlaylist) {
      dom.bulkPlaylist.addEventListener("click", async () => {
        const ids = state.items
          .filter((item) => state.selectedIds.has(Number(item.id)))
          .map((item) => Number(item.id));
        if (!ids.length) return;
        const name = window.prompt("Nama playlist baru:", "My Videos");
        if (!name || !name.trim()) return;
        try {
          await ctx.createPlaylist(name.trim(), ids);
          state.selectedIds.clear();
          state.bulkMode = false;
          syncBulkBar();
          renderGrid();
          ctx.toast(`Playlist "${name.trim()}" sedang dibuat`);
        } catch (err) {
          ctx.toast(err.message);
        }
      });
    }

    if (dom.sidebarOpen) dom.sidebarOpen.addEventListener("click", openSidebarDrawer);
    if (dom.sidebarClose) dom.sidebarClose.addEventListener("click", closeSidebarDrawer);
    if (dom.backdrop) dom.backdrop.addEventListener("click", closeSidebarDrawer);
    if (dom.drawerClose) dom.drawerClose.addEventListener("click", closeDetailDrawer);
    if (dom.drawerOverlay) dom.drawerOverlay.addEventListener("click", closeDetailDrawer);
    if (dom.syncBtn) dom.syncBtn.addEventListener("click", () => ctx.sync());
  }

  function openSidebarDrawer() {
    if (!dom.sidebar) return;
    dom.sidebar.classList.add("is-open");
    if (dom.backdrop) dom.backdrop.hidden = false;
    if (dom.sidebarOpen) dom.sidebarOpen.setAttribute("aria-expanded", "true");
  }

  function closeSidebarDrawer() {
    if (!dom.sidebar) return;
    dom.sidebar.classList.remove("is-open");
    if (dom.backdrop) dom.backdrop.hidden = true;
    if (dom.sidebarOpen) dom.sidebarOpen.setAttribute("aria-expanded", "false");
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
        <p style="margin:0 0 14px;">Tampilan Your Videos gagal dimuat (${escapeHtml(message)}).</p>
        <button type="button" class="yv-btn yv-btn--primary" data-action="retry-mount">Coba Lagi</button>
      </div>
    `;
  }

  function mount(host, context) {
    const token = ++mountToken;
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

    loadFragment().then((html) => {
      if (token !== mountToken || !root || !root.isConnected) return;
      if (ctx.isActive && !ctx.isActive()) return;
      root.innerHTML = html;
      cacheDom();
      bindRoot();
      if (dom.searchInput && dom.searchInput.value !== state.search) dom.searchInput.value = state.search;
      syncFilterUI();
      renderAll();
    }).catch((error) => {
      if (token !== mountToken || !root) return;
      root.innerHTML = `<section id="yv-app" class="yv-shell"><main class="yv-main">${errorNode(error.message)}</main></section>`;
      cacheDom();
      bindRoot();
    });
  }

  function retryMount() {
    if (lastContext && root) mount(root, lastContext);
  }

  function refresh(context) {
    if (context) {
      ctx = context;
      lastContext = ctx;
      if (typeof ctx.query === "string") state.search = ctx.query;
    }
    state.items = Array.isArray(ctx && ctx.items) ? ctx.items : [];
    state.playlists = Array.isArray(ctx && ctx.playlists) ? ctx.playlists : [];
    if (dom.app && dom.app.isConnected) {
      if (dom.searchInput && dom.searchInput.value !== state.search) {
        dom.searchInput.value = state.search;
      }
      renderAll();
    } else if (root) {
      mount(root, ctx);
    }
  }

  function closeOverlays(silent) {
    state.activeDetailId = null;
    if (dom.drawerOverlay) dom.drawerOverlay.hidden = true;
    if (dom.drawer) dom.drawer.hidden = true;
    if (dom.sidebar) dom.sidebar.classList.remove("is-open");
    if (dom.backdrop) dom.backdrop.hidden = true;
    if (previousOverflow) {
      document.body.style.overflow = previousOverflow;
      previousOverflow = "";
    }
    if (!silent && dom.sidebarOpen) dom.sidebarOpen.setAttribute("aria-expanded", "false");
  }

  function setSearch(value) {
    state.search = String(value || "");
    if (dom.searchInput && dom.searchInput.value !== state.search) dom.searchInput.value = state.search;
    if (dom.app) renderGrid();
  }

  window.TorBoxYourVideos = {
    mount,
    refresh,
    closeOverlays,
    setSearch,
    retryMount,
  };

  // A fragment load failure renders its own retry button; wire it through the
  // same delegated listener without exposing a second entry point.
  document.addEventListener("click", (event) => {
    const retry = event.target.closest('[data-action="retry-mount"]');
    if (retry) retryMount();
  });
})();
