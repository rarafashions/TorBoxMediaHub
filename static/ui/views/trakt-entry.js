/* Trakt view module (migrated from gui-v6.js with full parity). */
import { discoveryStatusNode } from "../core/discovery-index.js";
export const TRAKT_VIEW = Object.freeze({ name: "trakt", fallback: "gui-v6.js", status: "migrated" });

export function cancelTraktRequests(state) {
  const t = state && state.trakt;
  if (!t) return;
  [t.statusController, t.feedController, t.listController].forEach((controller) => {
    if (controller) controller.abort();
  });
  t.statusController = null;
  t.feedController = null;
  t.listController = null;
  if (t.searchController) t.searchController.abort();
  t.searchController = null;
}

export function loadTraktStatus(ctx) {
  const { state, api } = ctx;
  const t = state.trakt;
  if (t.statusController) t.statusController.abort();
  const controller = new AbortController();
  t.statusController = controller;
  return api("/api/trakt/status", { signal: controller.signal }).then((data) => {
    state.trakt.status = { configured: Boolean(data.configured), connected: Boolean(data.connected), username: data.username || "", expires_at: Number(data.expires_at) || 0 };
  }).catch((err) => {
    if (!controller.signal.aborted) {
      state.trakt.status = { configured: false, connected: false, username: "", expires_at: 0 };
    }
  }).finally(() => {
    if (t.statusController === controller) t.statusController = null;
  });
}

export function loadTraktFeed(ctx, force) {
  const { state, api, render } = ctx; const t = state.trakt;
  if (t.feedController) t.feedController.abort();
  if (!t.status.connected) return Promise.resolve();
  const controller = new AbortController();
  t.feedController = controller;
  const tab = t.tab;
  if (!force && Array.isArray(t.cache[tab])) {
    t.feedController = null;
    t.items = t.cache[tab]; t.error = ""; t.listSlug = ""; t.listItems = []; render(); return Promise.resolve();
  }
  t.loading = true; t.error = ""; t.items = []; t.listSlug = ""; t.listItems = []; render();
  return api(`/api/trakt/feeds?feed=${encodeURIComponent(tab)}&limit=${tab === "liked" ? 100 : 60}`, { signal: controller.signal }).then((data) => {
    if (t.tab !== tab) return; t.items = Array.isArray(data.results) ? data.results : []; t.cache[tab] = t.items; t.loadedTab = tab;
  }).catch((err) => {
    if (controller.signal.aborted) return;
    if (t.tab === tab) { t.items = []; t.error = err.message; }
  }).finally(() => {
    if (t.feedController === controller) t.feedController = null;
    if (t.tab === tab) { t.loading = false; render(); }
  });
}

function searchTrakt(ctx) {
  const { state, api, render } = ctx;
  const t = state.trakt;
  const query = String(t.searchQuery || "").trim();
  if (query.length < 2) {
    t.searchError = "Kata pencarian Trakt minimal 2 karakter.";
    t.searchItems = [];
    render();
    return Promise.resolve();
  }
  if (t.searchController) t.searchController.abort();
  const controller = new AbortController();
  t.searchController = controller;
  t.searchLoading = true;
  t.searchError = "";
  render();
  return api(`/api/trakt/search?q=${encodeURIComponent(query)}&type=${encodeURIComponent(t.searchType)}&limit=30`, { signal: controller.signal })
    .then((data) => { if (!controller.signal.aborted) t.searchItems = Array.isArray(data.results) ? data.results : []; })
    .catch((err) => { if (!controller.signal.aborted) { t.searchItems = []; t.searchError = err.message; } })
    .finally(() => {
      if (t.searchController === controller) t.searchController = null;
      if (!controller.signal.aborted) { t.searchLoading = false; render(); }
    });
}

function card(ctx, item) {
  const { el, openDiscoverDetail, initials } = ctx;
  const media = el("div", { class: "v6-card__media" }, el("div", { class: "v6-card__fallback", text: initials(item.title) }));
  const poster = ctx.posterAttrs ? ctx.posterAttrs(item.poster_url || "") : { src: item.poster_url || "" };
  if (poster.src) { const img = el("img", { ...poster, alt: "", referrerpolicy: "no-referrer", loading: "lazy", decoding: "async" }); img.addEventListener("error", () => img.remove()); media.append(img); }
  media.append(el("div", { class: "v6-card__badges" }, el("span", { class: "v6-badge", text: item.media_type === "tv" ? "Serial" : "Film" }), Number(item.rating) > 0 ? el("span", { class: "v6-badge", text: `★ ${Number(item.rating).toFixed(1)}` }) : null));
  media.append((ctx.discoveryStatusNode || discoveryStatusNode)({ ...item, category: item.category || "general_movie" }, { baseClass: "v6-badge" }));
  const open = () => openDiscoverDetail({ ...item, category: item.category || "general_movie" });
  return el("article", { class: "v6-card", tabindex: "0", onclick: open, onkeydown: (e) => { if (e.key === "Enter") open(); } }, media, el("div", { class: "v6-card__body" }, el("h3", { class: "v6-card__title", text: item.title }), el("div", { class: "v6-card__sub" }, el("span", { text: item.year ? String(item.year) : "" }), item.genres?.length ? el("span", { text: item.genres.slice(0, 2).join(", ") }) : null)));
}

export function renderTraktView(host, ctx) {
  const { state, el, api, jsonBody, toast, render, confirmDialog, showView, emptyState, numberLabel, openDiscoverDetail, initials, runAsyncAction } = ctx;
  const t = state.trakt; const load = (force) => loadTraktFeed(ctx, force);
  const loadList = (user, slug) => {
    if (t.listController) t.listController.abort();
    const controller = new AbortController();
    t.listController = controller;
    Object.assign(t, { listUser: user, listSlug: slug, listItems: [], listError: "", listLoading: true });
    render();
    const qs = new URLSearchParams({ user, slug, limit: "100" });
    return api(`/api/trakt/list?${qs.toString()}`, { signal: controller.signal })
      .then((data) => { t.listItems = Array.isArray(data.results) ? data.results : []; })
      .catch((err) => { if (!controller.signal.aborted) t.listError = err.message; })
      .finally(() => {
        if (t.listController === controller) t.listController = null;
        if (!controller.signal.aborted) { t.listLoading = false; render(); }
      });
  };
  const listCard = (list) => el("article", {
    class: "v6-card v6-card--list", tabindex: "0",
    onclick: () => loadList(list.user, list.slug),
    onkeydown: (e) => { if (e.key === "Enter") loadList(list.user, list.slug); },
  }, el("div", { class: "v6-card__body" },
    el("h3", { class: "v6-card__title", text: list.name }),
    el("div", { class: "v6-card__sub" },
      el("span", { text: list.user ? `@${list.user}` : "" }),
      list.item_count != null ? el("span", { text: `${numberLabel(list.item_count)} item` }) : null
    ),
    list.description ? el("p", { class: "v6-panel__note", text: list.description }) : null
  ));
  const connect = (button) => runAsyncAction(button, async () => {
    const data = await api("/api/trakt/device/start", jsonBody({}));
    if (data?.authorize_url) {
      window.open(data.authorize_url, "_blank", "noopener");
      toast("Selesaikan izin di halaman Trakt, lalu kembali ke tab ini.");
    }
  }, { busyText: "Membuka..." }).catch((e) => toast(e.message));
  const syncWatched = (button) => runAsyncAction(button, async () => {
    const data = await api("/api/trakt/sync", jsonBody({ scope: "watched" }));
    const parts = [`${data.submitted || 0} item dikirim`, `${data.added || 0} baru`, `${data.existing || 0} sudah ada`];
    if (data.not_found) parts.push(`${data.not_found} tidak dikenal Trakt`);
    if (data.skipped) {
      const reasons = [];
      if (data.skipped_no_id) reasons.push(`${data.skipped_no_id} tanpa TMDB ID`);
      if (data.skipped_no_episode) reasons.push(`${data.skipped_no_episode} tanpa nomor episode`);
      parts.push(`${data.skipped} dilewati${reasons.length ? ` (${reasons.join(", ")})` : ""}`);
    }
    toast(data.submitted
      ? `Sinkronisasi selesai: ${parts.join(", ")}.`
      : `Tidak ada item watched yang bisa dikirim. ${parts.join(", ")}.`);
  }, { busyText: "Sinkronisasi..." }).catch((e) => toast(e.message || "Sinkronisasi Trakt gagal."));
  const syncWatchedTwoWay = (button) => runAsyncAction(button, async () => {
    const data = await api("/api/trakt/sync", jsonBody({ scope: "two_way" }));
    const skipped = data.skipped ? ` · ${data.skipped} lokal dilewati` : "";
    toast(`Dua arah selesai: ${data.submitted || 0} item dikirim, ${data.pulled || 0} item Library ditandai watched${skipped}.`);
  }, { busyText: "Sync dua arah..." }).catch((e) => toast(e.message || "Sinkronisasi Trakt gagal."));
  const disconnect = async (button) => {
    if (!await confirmDialog({ title: "Putuskan Trakt", message: "Putuskan koneksi Trakt? Token akan dihapus dari server.", confirmLabel: "Putuskan" })) return;
    try {
      await runAsyncAction(button, async () => {
        await api("/api/trakt/disconnect", jsonBody({}));
        Object.assign(t, { items: [], loadedTab: "", cache: { recommended: null, watchlist: null, liked: null }, listItems: [], listSlug: "" });
        await loadTraktStatus(ctx);
        toast("Koneksi Trakt diputuskan.");
        render();
      }, { busyText: "Memutuskan..." });
    } catch (e) { toast(e.message); }
  };
  const feedCount = (key) => Array.isArray(t.cache[key]) ? t.cache[key].length : "—";
  host.append(el("section", { class: "v6-trakt-hero" },
    el("div", { class: "v6-trakt-hero__copy" },
      el("span", { class: "v6-trakt-hero__eyebrow", text: "TRAKT / CINEMA DASHBOARD" }),
      el("h1", { class: "v6-trakt-hero__title", text: "Your watch universe" }),
      el("p", { class: "v6-trakt-hero__note", text: "Temukan tontonan berikutnya, kelola watchlist, dan bawa riwayat tontonanmu ke Library." })
    ),
    el("div", { class: "v6-trakt-hero__side" },
      el("span", { class: "v6-trakt-status", text: t.status.username ? `● @${t.status.username}` : "● Belum terhubung" }),
      t.status.connected ? el("div", { class: "v6-trakt-hero__actions" },
        el("button", { class: "v6-btn v6-btn--primary", type: "button", text: "Sync watched", onclick: (e) => syncWatched(e.currentTarget) }),
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Sync dua arah", onclick: (e) => syncWatchedTwoWay(e.currentTarget) }),
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Muat ulang", onclick: (e) => runAsyncAction(e.currentTarget, () => load(true), { busyText: "Memuat..." }) }),
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Putuskan", onclick: (e) => disconnect(e.currentTarget) })
      ) : null
    )
  ));
  if (!t.status.connected) { const needs = !t.status.configured; host.append(el("div", { class: "v6-panel v6-panel--cta" }, el("h2", { class: "v6-panel__title", text: "Hubungkan akun Trakt" }), el("p", { class: "v6-panel__note", text: needs ? "Simpan Trakt Client ID di Pengaturan > Trakt terlebih dahulu. Setelah itu hubungkan akun untuk memuat Recommended, Watchlist, dan Liked Lists." : "Masuk dengan akun Trakt untuk memuat Recommended, Watchlist, dan Liked Lists sebagai feed di aplikasi ini." }), el("div", { class: "v6-inline" }, needs ? el("button", { class: "v6-btn", type: "button", text: "Buka Pengaturan", onclick: () => showView("settings") }) : el("button", { class: "v6-btn v6-btn--primary", type: "button", text: "Hubungkan Trakt", onclick: (e) => connect(e.currentTarget) }), el("button", { class: "v6-btn", type: "button", text: "Periksa status", onclick: async (e) => { await runAsyncAction(e.currentTarget, async () => { await loadTraktStatus(ctx); render(); }, { busyText: "Memeriksa..." }); } })))); return; }
  const searchInput = el("input", { class: "v6-input", type: "search", value: t.searchQuery, placeholder: "Judul film atau serial...", "aria-label": "Cari di Trakt", oninput: (e) => { t.searchQuery = e.currentTarget.value; }, onkeydown: (e) => { if (e.key === "Enter") searchTrakt(ctx); } });
  const searchType = el("select", { class: "v6-select", value: t.searchType, "aria-label": "Jenis media Trakt", onchange: (e) => { t.searchType = e.currentTarget.value; } }, el("option", { value: "movie", text: "Film" }), el("option", { value: "show", text: "Serial" }));
  const searchButton = el("button", { class: "v6-btn v6-btn--primary", type: "button", text: "Cari", onclick: () => searchTrakt(ctx) });
  host.append(el("div", { class: "v6-panel v6-trakt-search" },
    el("div", { class: "v6-trakt-search__head" },
      el("div", {},
        el("h2", { class: "v6-panel__title", text: "Cari di Trakt" }),
        el("p", { class: "v6-panel__note", text: "Temukan film atau serial berdasarkan judul." })
      )
    ),
    el("div", { class: "v6-trakt-search__row" }, searchInput, searchType, searchButton),
    t.searchLoading ? el("p", { class: "v6-panel__note", text: "Mencari di Trakt..." }) : null,
    t.searchError ? el("p", { class: "v6-error", text: t.searchError }) : null,
    t.searchItems.length ? el("div", { class: "v6-grid v6-trakt-search__results" }, ...t.searchItems.map((item) => card({ el, openDiscoverDetail, initials }, item))) : null
  ));
  host.append(el("div", { class: "v6-trakt-summary" },
    el("button", { class: "v6-trakt-summary__item" + (t.tab === "recommended" ? " is-active" : ""), type: "button", role: "tab", "aria-selected": t.tab === "recommended" ? "true" : "false", onclick: () => { if (t.tab !== "recommended") { t.tab = "recommended"; t.listItems = []; t.listSlug = ""; load(false); } } }, el("span", { text: "Recommended" }), el("strong", { text: String(feedCount("recommended")) })),
    el("button", { class: "v6-trakt-summary__item" + (t.tab === "watchlist" ? " is-active" : ""), type: "button", role: "tab", "aria-selected": t.tab === "watchlist" ? "true" : "false", onclick: () => { if (t.tab !== "watchlist") { t.tab = "watchlist"; t.listItems = []; t.listSlug = ""; load(false); } } }, el("span", { text: "Watchlist" }), el("strong", { text: String(feedCount("watchlist")) })),
    el("button", { class: "v6-trakt-summary__item" + (t.tab === "liked" ? " is-active" : ""), type: "button", role: "tab", "aria-selected": t.tab === "liked" ? "true" : "false", onclick: () => { if (t.tab !== "liked") { t.tab = "liked"; t.listItems = []; t.listSlug = ""; load(false); } } }, el("span", { text: "Liked Lists" }), el("strong", { text: String(feedCount("liked")) }))
  ));
   if (t.error) {
     host.append(emptyState("Feed Trakt tidak dapat dimuat", t.error, [
       el("button", {
         class: "v6-btn", type: "button", text: "Coba lagi",
         onclick: (event) => runAsyncAction(
           event.currentTarget,
           () => load(true),
           { busyText: "Memuat..." },
         ),
       }),
     ]));
     return;
   }
  if (t.loading && !t.items.length) { host.append(el("p", { class: "v6-panel__empty", text: "Memuat feed Trakt..." })); return; }
  if (t.tab === "liked") {
    if (!t.items.length) { host.append(emptyState("Belum ada daftar yang disukai", "Sukai daftar di Trakt agar muncul di sini.")); return; }
    if (t.listSlug) {
      host.append(el("div", { class: "v6-section-head" },
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "\u2190 Semua daftar",
          onclick: () => { t.listSlug = ""; t.listItems = []; render(); },
        }),
        t.listLoading ? el("span", { class: "v6-panel__note", text: "Memuat item..." }) : null
      ));
       if (t.listError) host.append(emptyState("Item daftar tidak dapat dimuat", t.listError, [
         el("button", {
           class: "v6-btn", type: "button", text: "Coba lagi",
           onclick: (event) => runAsyncAction(
             event.currentTarget,
             () => loadList(t.listUser, t.listSlug),
             { busyText: "Memuat..." },
           ),
         }),
       ]));
      else if (!t.listLoading && !t.listItems.length) host.append(emptyState("Daftar kosong", "Daftar ini belum berisi film atau serial."));
      else if (t.listItems.length) host.append(el("div", { class: "v6-grid" }, ...t.listItems.map((item) => card({ el, openDiscoverDetail, initials }, item))));
      return;
    }
    host.append(el("div", { class: "v6-grid v6-grid--lists" }, ...t.items.map(listCard)));
    return;
  }
  if (!t.items.length) { host.append(emptyState(t.tab === "watchlist" ? "Watchlist kosong" : "Belum ada rekomendasi", "Tambahkan judul di Trakt atau tonton lebih banyak agar rekomendasi muncul.")); return; }
  host.append(el("div", { class: "v6-grid" }, ...t.items.map((item) => card({ el, openDiscoverDetail, initials }, item))));
}
