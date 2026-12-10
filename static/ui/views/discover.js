/* TorBox Media Hub - module: views/discover.js (dipisah dari home.js) */
import { compactSynopsis } from "../components/card.js";
import { sourceFactsNode, sourceLinkNode, groupedSourceNodes, capabilityNote } from "../components/source-display.js";
import { chipRow, field, selectNode } from "../components/controls.js";
import { api, jsonBody, toast } from "../core/api.js";
import { ADULT_GATE_KEY, ADULT_STATUS_LABEL, DISCOVER_CATEGORIES, DISCOVER_FEEDS, SERIES_CATEGORIES } from "../core/constants.js";
import { discoverLibraryMatch, discoverTombstoneMatch, discoveryBadgeNode, discoveryStatusNode, formatLibraryDate, libraryBadgeNode, libraryHistoryReason, wasLibraryBadgeNode } from "../core/discovery-index.js";
import { ICON, el } from "../core/dom.js";
import { bytesLabel, catLabel, categoryBadgeTone, initials, numberLabel } from "../core/format.js";
import { confirmDialog, openModal } from "../core/modal.js";
import { render, setView, viewHead } from "../core/router.js";
import { state } from "../core/state.js";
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
      /* mode privat: cukup untuk sesi ini */
    }
    state.discover.adultApproved = true;
    render();
    ensureAdultDiscover(true);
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

function discoverTabButton(tab, label) {
    const active = state.discover.tab === tab;
    return el("button", {
      class: "discover-tab" + (active ? " is-active" : ""),
      type: "button",
      role: "tab",
      "aria-selected": active ? "true" : "false",
      text: label,
      onclick: () => switchDiscoverTab(tab),
    });
  }

function switchDiscoverTab(tab) {
    const d = state.discover;
    if (d.tab === tab) return;
    d.tab = tab;
    render();
    if (tab === "mainstream") ensureDiscoverFeed();
    else if (adultGateApproved()) {
      d.adultApproved = true;
      ensureAdultDiscover();
    }
  }

function discoverChips(label, items) {
    const row = chipRow({ label, items });
    row.classList.add("chips--inline");
    return row;
  }

function discoverCategoryChips() {
    const d = state.discover;
    return discoverChips(
      "Kategori Discovery",
      DISCOVER_CATEGORIES.map((c) => ({
        label: c.label,
        active: d.category === c.id,
        onclick: () => {
          d.category = c.id;
          d.loadedKey = "";
          d.items = [];
          d.hasMore = false;
          ensureDiscoverFeed(true);
        },
      }))
    );
  }

function discoverFeedChips() {
    const d = state.discover;
    return discoverChips(
      "Urutan feed",
      DISCOVER_FEEDS.map((f) => ({
        label: f.label,
        active: !d.q && d.feed === f.id,
        onclick: () => {
          d.feed = f.id;
          d.q = "";
          d.loadedKey = "";
          d.items = [];
          d.hasMore = false;
          ensureDiscoverFeed(true);
        },
      }))
    );
  }

function adultModeChips() {
    const d = state.discover;
    const nzbSearch = d.adultProvider === "free_nzb";
    const modes = nzbSearch
      ? [{ id: "newest", label: "Terbaru" }, { id: "size", label: "Ukuran Terbesar" }]
      : (d.adultModes.length ? d.adultModes : [{ id: "popular", label: "Populer" }]);
    return discoverChips(
      nzbSearch ? "Urutan hasil NZB" : "Urutan katalog adult",
      modes.map((m) => ({
        label: m.label,
        active: (nzbSearch || !d.adultQ) && d.adultMode === m.id,
        onclick: () => {
          d.adultMode = m.id;
          if (!nzbSearch) d.adultQ = "";
          d.adultLoadedKey = "";
          loadAdultFeed(true);
        },
      }))
    );
  }

function discoveryFileSize(item) {
    const keys = ["file_size", "filesize", "fileSize", "video_size", "videoSize", "size"];
    for (const key of keys) {
      const value = item && item[key];
      if (typeof value === "number" && Number.isFinite(value) && value > 0) return value;
      const match = String(value || "").match(/([\d.,]+)\s*(bytes?|[KMGT]i?B)?\b/i);
      if (!match) continue;
      const amount = Number(match[1].replace(/,/g, ""));
      const unit = (match[2] || "").toLowerCase();
      const power = { "": 0, b: 0, byte: 0, bytes: 0, kb: 1, kib: 1, mb: 2, mib: 2, gb: 3, gib: 3, tb: 4, tib: 4 }[unit];
      if (Number.isFinite(amount) && power !== undefined && amount > 0) return amount * (1024 ** power);
    }
    return 0;
  }

function sortAdultItemsByFileSize(items) {
    return items.map((item, index) => ({ item, index, size: discoveryFileSize(item) }))
      .sort((a, b) => (b.size - a.size) || (a.size ? 0 : b.size ? 1 : 0) || (a.index - b.index))
      .map((entry) => entry.item);
  }

function discoveryFileSizeLabel(value) {
    const size = Number(value) || 0;
    if (size <= 0) return "Ukuran tidak tersedia";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let amount = size;
    let unit = 0;
    while (amount >= 1024 && unit < units.length - 1) {
      amount /= 1024;
      unit += 1;
    }
    return `${amount.toFixed(unit ? 1 : 0)} ${units[unit]}`;
  }

function discoverStatusNode() {
    const d = state.discover;
    let text = "";
    let cls = "discover-status";
    if (d.tab === "adult") {
      if (!d.adultApproved) return null;
      if (d.adultLoading) text = "Memuat katalog adult...";
      else if (d.adultError) {
        text = `Gagal memuat: ${d.adultError}`;
        cls += " is-error";
      } else {
        text = `${numberLabel(d.adultItems.length)} item · ${
          d.adultQ ? `pencarian "${d.adultQ}"` : d.adultProvider === "free_nzb" ? "pencarian NZB" : "feed katalog"
        }`;
      }
    } else if (d.loading) {
      text = "Memuat katalog Discovery...";
    } else if (d.error) {
      text = `Gagal memuat: ${d.error}`;
      cls += " is-error";
    } else {
      const categoryLabel =
        (DISCOVER_CATEGORIES.find((c) => c.id === d.category) || {}).label || d.category;
      text = `${numberLabel(d.items.length)} judul · ${categoryLabel}${d.q ? ` · "${d.q}"` : ""}`;
    }
    if (!text) return null;
    return el("span", { class: cls, text, title: text });
  }

function renderDiscover() {
    const d = state.discover;
    const refresh = el("button", {
      class: "btn btn--ghost btn--sm",
      type: "button",
      html: `${ICON.refresh}<span>Segarkan</span>`,
      onclick: () => {
        if (d.tab === "adult") ensureAdultDiscover(true);
        else ensureDiscoverFeed(true);
      },
    });

    const tabs = el(
      "div",
      { class: "discover-tabs", role: "tablist", "aria-label": "Sumber Discovery" },
      discoverTabButton("mainstream", "Film & Serial"),
      discoverTabButton("adult", "English Adult 18+")
    );

    const toolbar = el(
      "div",
      { class: "discover-toolbar" },
      tabs,
      d.tab === "adult"
        ? d.adultApproved
          ? adultModeChips()
          : null
        : [discoverCategoryChips(), discoverFeedChips()],
      discoverStatusNode()
    );

    const discoverDescription = document.body.classList.contains("v3-app")
      ? "Jelajahi katalog publik dan kirim pilihan ke TorBox Cloud."
      : "Cari judul baru dari sumber publik, lalu kirim ke TorBox Cloud. Item yang selesai diimpor otomatis masuk Library.";
    const head = viewHead("Discovery", discoverDescription, [refresh]);
    const content = d.tab === "adult" ? renderAdultDiscover() : renderMainstreamDiscover();
    if (!document.body.classList.contains("v3-app")) {
      return el("section", { class: "view" }, head, toolbar, content);
    }
    const searchControls = content.querySelector(":scope > .discover-search, :scope > .discover-controls__row");
    if (searchControls) searchControls.remove();
    const referralPromo = el(
      "a",
      {
        class: "v3-discover-promo",
        href: "https://bit.ly/TorBox7DaysAdditions",
        target: "_blank",
        rel: "noopener noreferrer",
        title: "Buka penawaran TorBox melalui tautan referral",
      },
      el("span", { class: "v3-discover-promo__eyebrow", text: "TORBOX CLOUD" }),
      el("strong", { text: "Tambahkan 7 hari TorBox" }),
      el("span", { text: "Dukung pengembangan hub ini · Lihat penawaran →" })
    );
    const searchAndPromo = el("div", { class: "v3-discover-search-promo" }, searchControls, referralPromo);
    return el("section", { class: "view" },
      el("div", { class: "v3-sticky-controls v3-sticky-controls--discover" }, head, toolbar, searchAndPromo),
      content);
  }

function ensureDiscoverFeed(force) {
    const d = state.discover;
    const key = `${d.category}|${d.feed}|${d.q}`;
    if (!force && d.loadedKey === key) {
      render();
      return;
    }
    loadDiscoverFeed(force);
  }

function ensureDiscoveryView() {
    if (state.view !== "discover") return;
    const d = state.discover;
    if (d.tab === "adult") {
      if (!adultGateApproved()) return;
      d.adultApproved = true;
      if (!d.adultItems.length && !d.adultLoading) ensureAdultDiscover();
      return;
    }
    if (!d.loadedKey && !d.loading) ensureDiscoverFeed();
  }

async function loadDiscoverFeed(force, append = false) {
    const d = state.discover;
    if (d.loading && append) return;
    const key = `${d.category}|${d.feed}|${d.q}`;
    if (!force && !append && d.loadedKey === key) {
      render();
      return;
    }
    const requestId = ++d.requestId;
    if (!append) {
      d.items = [];
      d.hasMore = false;
    }
    d.loading = true;
    d.error = "";
    render();
    try {
      const params = new URLSearchParams({
        category: d.category,
        feed: d.q ? "search" : d.feed,
        limit: "50",
        offset: String(append ? d.items.length : 0),
      });
      if (d.q) params.set("query", d.q);
      const data = await api(`/api/discover?${params}`);
      if (requestId !== d.requestId) return;
      const incoming = Array.isArray(data.results) ? data.results : [];
      if (append) {
        const seen = new Set(d.items.map((item) => String(item.id || `${item.title}|${item.year}`)));
        d.items.push(...incoming.filter((item) => {
          const id = String(item.id || `${item.title}|${item.year}`);
          if (seen.has(id)) return false;
          seen.add(id);
          return true;
        }));
      } else {
        d.items = incoming;
      }
      d.hasMore = Boolean(data.has_more) && incoming.length > 0;
      d.loadedKey = key;
    } catch (err) {
      if (requestId !== d.requestId) return;
      if (!append) d.items = [];
      d.error = err.message;
      if (!append) d.hasMore = false;
    } finally {
      if (requestId === d.requestId) {
        d.loading = false;
        render();
      }
    }
  }

function discoverCard(item) {
    const visualPreview2 = document.body.classList.contains("v4-preview");
    const title = item.title || "Tanpa judul";
    const frame = el("div", { class: "card__frame" });
    frame.append(el("div", { class: "card__fallback", text: initials(title), "aria-hidden": "true" }));
    if (item.poster_url) {
      const img = el("img", {
        class: "card__img",
        alt: "",
        loading: "lazy",
        decoding: "async",
        referrerpolicy: "no-referrer",
        src: item.poster_url,
      });
      img.addEventListener("load", () => img.classList.add("is-loaded"));
      img.addEventListener("error", () => img.remove());
      frame.append(img);
    }

    const badges = el("div", { class: "card__badges" });
    if (item.category) {
      badges.append(el("span", { class: `card__badge card__badge--cat card__badge--cat-${categoryBadgeTone(item.category)}`, text: catLabel(item.category) }));
    }
    if (Number(item.rating) > 0) {
      badges.append(el("span", { class: "card__badge", text: `★ ${Number(item.rating).toFixed(1)}` }));
    }
    if (badges.childElementCount) frame.append(badges);

    frame.append(discoveryStatusNode(item));

    const subParts = [];
    if (item.year) subParts.push(String(item.year));
    if (item.episodes) subParts.push(`${item.episodes} EP`);

    return el(
      "button",
      {
        class: "card",
        type: "button",
        "aria-label": `Buka rilis ${title}`,
        onclick: () => openDiscoverItem(item),
      },
      frame,
      el(
        "div",
        { class: "card__body" },
        el("p", { class: "card__title clamp-2", text: title }),
        visualPreview2 ? el("p", { class: "card__sub", text: subParts.join(" · ") || "Discovery" }) : (subParts.length ? el("p", { class: "card__sub", text: subParts.join(" · ") }) : null),
        visualPreview2 ? el("p", {
          class: "card__synopsis",
          text: compactSynopsis(item.overview || item.description || "Sinopsis belum tersedia", 190),
        }) : null
      )
    );
  }

function renderMainstreamDiscover() {
    const d = state.discover;

    const input = el("input", {
      class: "input",
      type: "search",
      value: d.q,
      placeholder: "Cari judul film, serial, atau anime...",
      "aria-label": "Cari di Discovery",
    });
    input.addEventListener("input", () => {
      d.q = input.value;
    });
    input.addEventListener("keydown", (ev) => {
      if (ev.key !== "Enter") return;
      ev.preventDefault();
      d.loadedKey = "";
      ensureDiscoverFeed(true);
    });

    const clearBtn = d.q
      ? el("button", {
          class: "btn btn--ghost btn--sm",
          type: "button",
          text: "Reset",
          onclick: () => {
            d.q = "";
            d.loadedKey = "";
            ensureDiscoverFeed(true);
          },
        })
      : null;

    const searchRow = el(
      "div",
      { class: "discover-search" },
      input,
      el("button", {
        class: "btn btn--primary",
        type: "button",
        html: `${ICON.search}<span>Cari</span>`,
        onclick: () => {
          d.loadedKey = "";
          ensureDiscoverFeed(true);
        },
      }),
      clearBtn
    );

    const grid = el("div", { class: "lib-grid" });
    if (d.loading && !d.items.length) {
      grid.append(
        el(
          "div",
          { class: "search-panel", style: "grid-column:1/-1" },
          el("p", { class: "search-panel__note", text: "Mengambil feed dari sumber publik..." })
        )
      );
    } else if (!d.items.length) {
      const missingKey = /TMDb API Key/i.test(d.error || "");
      grid.append(
        el(
          "div",
          { class: "empty", style: "grid-column:1/-1" },
          el("p", { class: "empty__title", text: d.error ? "Katalog tidak tersedia" : "Tidak ada hasil" }),
          el("p", {
            text: d.error
              ? d.error
              : "Coba kategori lain, urutan feed lain, atau kata kunci yang lebih pendek.",
          }),
          missingKey
            ? el(
                "div",
                { style: "margin-top:14px" },
                el("button", {
                  class: "btn btn--light",
                  type: "button",
                  text: "Buka Pengaturan",
                  onclick: () => setView("settings"),
                })
              )
            : null
        )
      );
    } else {
      for (const item of d.items) grid.append(discoverCard(item));
    }

    if (d.hasMore) {
      grid.append(el(
        "div",
        { class: "disc-loadmore" },
        el("button", {
          class: "btn btn--ghost",
          type: "button",
          text: d.loading ? "Memuat..." : "Muat 50 judul lagi",
          disabled: d.loading ? true : null,
          onclick: () => loadDiscoverFeed(false, true),
        })
      ));
    }

    return el("div", { class: "discovery" }, searchRow, grid);
  }

function openDiscoverItem(item) {
    const isSeries = SERIES_CATEGORIES.has(item.category);
    const seasonInput = isSeries
      ? el("input", { class: "input", type: "number", min: "1", value: "1", "aria-label": "Season" })
      : null;
    const episodeInput = isSeries
      ? el("input", {
          class: "input",
          type: "number",
          min: "1",
          placeholder: "Episode (opsional)",
          "aria-label": "Episode",
        })
      : null;

    const results = el("div", { class: "disc-releases" });
    results.append(
      el("p", {
        class: "search-panel__note",
        text: "Tekan Cari rilis untuk memeriksa indexer dan status cache TorBox.",
      })
    );
    const note = el("p", {
      class: "search-panel__note",
      text: "Rilis CACHED siap instan. UNCACHED tetap bisa dikirim, tetapi TorBox mengunduh lebih dulu sebelum impor ke Library.",
    });

    const metaLine = [item.year, Number(item.rating) > 0 ? `★ ${Number(item.rating).toFixed(1)}` : "", catLabel(item.category)]
      .filter(Boolean)
      .join(" · ");
    const discoverBadge = discoveryBadgeNode(item, { tag: true });

    const poster = el(
      "div",
      { class: "disc-detail__poster" },
      el("div", { class: "card__fallback", text: initials(item.title), "aria-hidden": "true" })
    );
    if (item.poster_url) {
      const img = el("img", {
        alt: "",
        referrerpolicy: "no-referrer",
        src: item.poster_url,
      });
      img.addEventListener("error", () => img.remove());
      poster.append(img);
    }

    let searchController = null;
    const cancelButton = el("button", {
      class: "btn btn--ghost btn--sm",
      type: "button",
      text: "Batal",
      hidden: true,
      onclick: () => searchController?.abort(),
    });
    const controls = el(
      "div",
      { class: "discover-search" },
      isSeries ? field("Season", seasonInput) : null,
      isSeries ? field("Episode", episodeInput) : null,
      el("button", {
        class: "btn btn--primary",
        type: "button",
        html: `${ICON.search}<span>Cari rilis</span>`,
        onclick: (ev) => {
          const btn = ev.currentTarget;
          const season = isSeries ? Number(seasonInput.value) || 1 : 1;
          const episode = isSeries && episodeInput.value ? Number(episodeInput.value) : null;
          searchController = new AbortController();
          cancelButton.hidden = false;
          runDiscoverReleaseSearch(item, { season, episode, signal: searchController.signal }, results, note, btn, modal)
            .finally(() => {
              cancelButton.hidden = true;
              searchController = null;
            });
        },
      }),
      cancelButton
    );

    const modal = openModal({
      title: item.title || "Tanpa judul",
      subtitle: metaLine,
      wide: true,
      body: el(
        "div",
        { class: "disc-detail" },
        el(
          "div",
          { class: "disc-detail__head" },
          poster,
          el(
            "div",
            { class: "disc-detail__info" },
            item.overview
              ? el("p", { class: "detail__plot", text: item.overview })
              : el("p", { class: "search-panel__note", text: "Belum ada sinopsis dari sumber katalog." }),
            el(
              "div",
              { class: "tagrow" },
              discoverBadge,
              ...(item.year ? [el("span", { class: "tag", text: String(item.year) })] : []),
              ...(Number(item.rating) > 0
                ? [el("span", { class: "tag", text: `★ ${Number(item.rating).toFixed(1)}` })]
                : []),
              ...(item.episodes ? [el("span", { class: "tag", text: `${item.episodes} episode` })] : [])
            )
          )
        ),
        el(
          "div",
          { class: "sheet__section" },
          el("h3", { class: "sheet__label", text: "Kirim ke TorBox Cloud" }),
          controls,
          results,
          note
        )
      ),
    });
  }

async function runDiscoverReleaseSearch(item, opts, host, note, button, modal) {
    const label = button ? button.innerHTML : "";
    if (button) {
      button.disabled = true;
      button.innerHTML = `${ICON.refresh}<span>Mencari...</span>`;
    }
    host.replaceChildren(
      el("div", { class: "search-panel" }, el("p", { class: "search-panel__note", text: "Mencari rilis di indexer dan memeriksa cache TorBox..." }))
    );
    try {
      const data = await api(
        "/api/discover/search-cache",
         {
           ...jsonBody({
          query: item.search_query || item.title,
          category: item.category,
          tmdb_id: item.tmdb_id || null,
          year: item.year || null,
          season: SERIES_CATEGORIES.has(item.category) ? opts.season : null,
          episode: SERIES_CATEGORIES.has(item.category) ? opts.episode : null,
           }),
           signal: opts.signal || undefined,
         }
       );
      const rows = Array.isArray(data.results) ? data.results : [];
      const providerStates = Array.isArray(data.provider_status) ? data.provider_status : [];
      const providerStateNote = providerStates.length
        ? el("p", {
            class: "search-panel__note disc-stream__note",
            text: "Status sumber: " + providerStates.map((entry) => {
              const state = entry.status === "results" ? `ada hasil (${entry.count || 0})`
                : entry.status === "no_results" ? "tidak ada hasil"
                : entry.status === "cooldown" ? `jeda (${entry.cooldown_seconds || 0}d)`
                : entry.status === "unavailable_requires_pro" ? "khusus TorBox Pro"
                : `gangguan${entry.http_status ? ` HTTP ${entry.http_status}` : ""}`;
              return `${entry.provider}: ${state}`;
            }).join(" · "),
          })
        : null;
      if (!rows.length) {
        const noRows = el("p", {
          class: "search-panel__note",
          text: data.provider_errors && data.provider_errors.length
            ? `Belum ada rilis. Sebagian sumber tidak merespons: ${data.provider_errors.map((entry) => entry.provider).filter(Boolean).join(", ")}.`
            : "Tidak ada rilis terkait dari indexer yang tersedia saat ini.",
        });
        const notices = (data.provider_notices || []).map((message) =>
          el("p", { class: "search-panel__note disc-stream__note", text: message })
        );
        host.replaceChildren(noRows, ...(providerStateNote ? [providerStateNote] : []), ...notices);
        return;
      }
      const summary = el("p", {
        class: "search-panel__note",
        text: `${numberLabel(data.cached_count || 0)} CACHED / ${numberLabel(rows.length)} rilis ditemukan${rows.some((rel) => rel.cached == null) ? " · sebagian status cache tidak diketahui" : ""}.`,
      });
      const notices = (data.provider_notices || []).map((message) =>
        el("p", { class: "search-panel__note disc-stream__note", text: message })
      );
      const cacheNotice = data.cache_check_ok === false
        ? el("p", { class: "search-panel__note disc-stream__note", text: "Status cache TorBox tidak dapat diverifikasi; pilihan akan dikirim sebagai uncached." })
        : null;
       host.replaceChildren(
         summary,
         ...(providerStateNote ? [providerStateNote] : []),
         ...notices,
         ...(cacheNotice ? [cacheNotice] : []),
         ...groupedSourceNodes(rows, (rel) => discoverReleaseRow(rel, item, opts, modal))
       );
      if (note) note.textContent = "Pilih rilis CACHED untuk impor instan, atau UNCACHED untuk unduh di TorBox lebih dulu.";
    } catch (err) {
      host.replaceChildren(el("p", {
        class: "search-panel__note",
        text: err?.name === "AbortError" ? "Pencarian dibatalkan." : `Gagal mencari rilis: ${err.message}`,
      }));
    } finally {
      if (button) {
        button.disabled = false;
        button.innerHTML = label || `${ICON.search}<span>Cari rilis</span>`;
      }
    }
  }

function discoverReleaseRow(rel, item, opts, modal) {
    const cached = rel.cached === true;
    const cacheUnknown = rel.cached == null;
    const cacheLabel = rel.kind === "usenet"
      ? "NZB"
      : cached ? "CACHED" : cacheUnknown ? "CACHE UNKNOWN" : "UNCACHED";
    const sourceLabel = Array.isArray(rel.sources) && rel.sources.length
      ? rel.sources.join(" + ")
      : (rel.source ? String(rel.source) : "");
    const sizeText = bytesLabel(rel.size || rel.size_bytes || rel.file_size);
    const seedText = rel.seeders != null ? `Seed: ${numberLabel(rel.seeders)}` : "";
    const row = el(
      "div",
      { class: "disc-release" },
      el(
        "div",
        { class: "disc-release__main" },
        el(
          "div",
          { class: "tagrow" },
          el("span", { class: "tag " + (cached ? "tag--ok" : "tag--warn"), text: cacheLabel }),
          rel.kind ? el("span", { class: "tag", text: String(rel.kind) }) : null,
          sourceLabel ? el("span", { class: "tag", text: sourceLabel }) : null,
          seedText ? el("span", { class: "tag", text: seedText }) : null,
          sizeText ? el("span", { class: "tag", text: sizeText }) : null
        ),
        el("p", { class: "disc-release__title", text: rel.title || "" })
        , sourceFactsNode(rel, { bytesLabel, numberLabel })
        , sourceLinkNode(rel)
        , el("p", { class: "search-panel__note", text: capabilityNote(rel) })
      )
    );
    const add = el("button", {
      class: "btn " + (cached ? "btn--primary" : "btn--ghost") + " btn--sm",
      type: "button",
      text: rel.kind === "usenet" ? "Kirim NZB" : cached ? "Tambah cached" : "Unduh via TorBox",
    });
    add.addEventListener("click", async () => {
      add.disabled = true;
      add.textContent = "Mengirim...";
      const metadataSource = ["anime", "donghua"].includes(String(item.category || "").toLowerCase())
        ? "anilist"
        : "tmdb";
      const metadata = {
        name: item.title || "",
        description: item.overview || "",
        poster: item.poster_url || "",
        year: item.year || null,
        rating: Number(item.rating) || 0,
        genres: Array.isArray(item.genres) ? item.genres : [],
        tmdb_id: item.tmdb_id || null,
        anilist_id: item.anilist_id || null,
        _metadataSource: metadataSource,
      };
      try {
        await api(
          "/api/torbox/add-cached",
          jsonBody({
            ...rel,
            series_title: SERIES_CATEGORIES.has(item.category) ? item.title : "",
            category: item.category,
            season: SERIES_CATEGORIES.has(item.category) ? opts.season : 1,
            poster_url: item.poster_url || "",
            metadata,
            cache_mode: cached ? "cached" : "uncached",
            delete_remote_on_replace: true,
          })
        );
        toast("Dikirim ke TorBox Cloud. Auto-import ke Library berjalan.", "ok");
        if (modal) modal.close();
      } catch (err) {
        add.disabled = false;
        add.textContent = "Tambahkan";
        toast(err.message, "error");
      }
    });
    row.append(add);
    return row;
  }

function ensureAdultDiscover(force) {
    const d = state.discover;
    if (!d.adultApproved) d.adultApproved = adultGateApproved();
    if (!d.adultApproved) return;
    if (!d.adultProviders.length) {
      loadAdultProviders().then(() => loadAdultFeed(force));
      return;
    }
    loadAdultFeed(force);
  }

async function loadAdultProviders() {
    const d = state.discover;
    try {
      const data = await api("/api/adult/providers");
      d.adultProviders = Array.isArray(data.providers) ? data.providers : [];
      d.adultModes = Array.isArray(data.modes) && data.modes.length
        ? data.modes
        : [
            { id: "popular", label: "Populer" },
            { id: "new", label: "Terbaru" },
            { id: "top_rated", label: "Rating Tinggi" },
          ];
    } catch (err) {
      d.adultError = err.message;
    }
  }

async function loadAdultFeed(force, append) {
    const d = state.discover;
    if (!d.adultApproved || d.adultLoading) return;
    const q = d.adultQ.trim();
    const page = append ? d.adultPage + 1 : 1;
    const key = `${d.adultProvider}|${d.adultMode}|${q}|${page}`;
    if (!force && !append && d.adultLoadedKey === key && d.adultItems.length) {
      render();
      return;
    }
    if (["free_nzb", "free_torrent"].includes(d.adultProvider) && !q) {
      d.adultItems = [];
      d.adultWarnings = [];
      d.adultHasMore = false;
      d.adultError = "";
      d.adultPage = 1;
      d.adultLoadedKey = key;
      render();
      return;
    }
    d.adultLoading = true;
    d.adultError = "";
    d.adultPage = page;
    render();
    try {
      let data;
      if (d.adultProvider === "free_nzb") {
        const params = new URLSearchParams({ q, sort: d.adultMode === "size" ? "size" : "newest" });
        data = await api(`/api/adult/nzb/search?${params}`);
      } else if (d.adultProvider === "free_torrent") {
        data = await api(`/api/adult/nzb/torrents?q=${encodeURIComponent(q)}`);
      } else if (q) {
        const params = new URLSearchParams({ q, page: String(page) });
        if (d.adultProvider !== "all") params.set("providers", d.adultProvider);
        data = await api(`/api/adult/search?${params}`);
      } else {
        const params = new URLSearchParams({
          provider: d.adultProvider,
          mode: d.adultMode,
          page: String(page),
        });
        data = await api(`/api/adult/feed?${params}`);
      }
      const items = Array.isArray(data.items) ? data.items : [];
      const combinedItems = append ? d.adultItems.concat(items) : items;
      d.adultItems = ["free_nzb", "free_torrent"].includes(d.adultProvider) && d.adultMode !== "size"
        ? combinedItems
        : sortAdultItemsByFileSize(combinedItems);
      d.adultWarnings = ["free_nzb", "free_torrent"].includes(d.adultProvider)
        ? (Array.isArray(data.providers) ? data.providers.filter((p) => p.status === "error").map((p) => ({ message: `${p.label || p.provider || p.id}: ${p.error || "tidak merespons"}` })) : [])
        : (Array.isArray(data.warnings) ? data.warnings : []);
      d.adultHasMore = ["free_nzb", "free_torrent"].includes(d.adultProvider) ? false : Boolean(data.has_more);
      d.adultLoadedKey = key;
    } catch (err) {
      if (!append) {
        d.adultItems = [];
        d.adultWarnings = [];
      } else {
        d.adultPage = page - 1;
      }
      d.adultError = err.message;
    } finally {
      d.adultLoading = false;
      render();
    }
  }

function renderAdultDiscover() {
    const d = state.discover;
    if (!d.adultApproved) {
      return el(
        "div",
        { class: "disc-gate" },
        el("span", { class: "disc-gate__badge", text: "18+" }),
        el("h2", { class: "disc-gate__title", text: "English Adult Discovery" }),
        el("p", {
          class: "disc-gate__text",
          text: "Bagian ini memuat katalog dewasa dari sumber publik. Konfirmasi bahwa Anda berusia 18 tahun atau lebih untuk melanjutkan.",
        }),
        el("button", {
          class: "btn btn--primary",
          type: "button",
          text: "Saya 18+ — tampilkan katalog",
          onclick: () => approveAdultGate(),
        })
      );
    }

    const providerOptions = [{ value: "all", label: "Semua sumber" }];
    for (const p of d.adultProviders) {
      if (!p.enabled) continue;
      const status = ADULT_STATUS_LABEL[p.status] || p.status || "";
      providerOptions.push({ value: p.id, label: `${p.label || p.id}${status ? ` (${status})` : ""}` });
    }
    providerOptions.push({ value: "free_nzb", label: "NZB Gratis · Usenet TorBox" });
    providerOptions.push({ value: "free_torrent", label: "Torrent Gratis · TorBox" });

    const providerSelect = selectNode(providerOptions, d.adultProvider, (value) => {
      d.adultProvider = value;
      d.adultMode = ["free_nzb", "free_torrent"].includes(value) ? "newest" : "popular";
      d.adultLoadedKey = "";
      loadAdultFeed(true);
    });

    const input = el("input", {
      class: "input",
      type: "search",
      value: d.adultQ,
      placeholder: d.adultProvider === "free_nzb"
        ? "Cari rilis NZB..."
        : d.adultProvider === "free_torrent"
          ? "Cari torrent English Adult..."
          : "Cari judul di sumber adult...",
      "aria-label": "Cari di katalog English Adult",
    });
    input.addEventListener("input", () => {
      d.adultQ = input.value;
    });
    input.addEventListener("keydown", (ev) => {
      if (ev.key !== "Enter") return;
      ev.preventDefault();
      runAdultSearch();
    });

    const searchRow = el(
      "div",
      { class: "discover-search" },
      input,
      el("button", {
        class: "btn btn--primary",
        type: "button",
        html: `${ICON.search}<span>Cari</span>`,
        onclick: () => runAdultSearch(),
      }),
      d.adultQ
        ? el("button", {
            class: "btn btn--ghost btn--sm",
            type: "button",
            text: "Reset",
            onclick: () => {
              d.adultQ = "";
              d.adultLoadedKey = "";
              loadAdultFeed(true);
            },
          })
        : null
    );

    const warnings = el("div", { class: "disc-warnings" });
    if (d.adultWarnings.length) {
      for (const warn of d.adultWarnings.slice(0, 10)) {
        warnings.append(el("p", { class: "search-panel__note", text: warn.message || String(warn) }));
      }
    }

    const controls = el(
      "div",
      { class: "discover-controls__row" },
      field("Sumber", providerSelect),
      searchRow
    );

    const grid = el("div", { class: "lib-grid disc-adult-grid" });
    if (!d.adultItems.length && !d.adultLoading) {
      grid.append(
        el(
          "div",
          { class: "empty", style: "grid-column:1/-1" },
          el("p", { class: "empty__title", text: d.adultError ? "Katalog tidak tersedia" : "Tidak ada item" }),
          el("p", {
            text: d.adultError
              ? d.adultError
              : d.adultProvider === "free_nzb"
                ? "Masukkan judul atau kode rilis untuk mencari NZB. Feed video tidak tersedia pada sumber ini."
                : d.adultProvider === "free_torrent"
                  ? "Masukkan judul atau kode rilis untuk mencari torrent dari beberapa indexer."
                : "Coba sumber lain, mode lain, atau kata kunci yang lebih pendek.",
          })
        )
      );
    } else {
      d.adultItems.forEach((item, index) => grid.append(adultDiscoverCard(item, index)));
    }

    const loadMore = d.adultHasMore
      ? el(
          "div",
          { class: "disc-loadmore" },
          el("button", {
            class: "btn btn--ghost",
            type: "button",
            text: d.adultLoading ? "Memuat..." : "Muat lebih banyak",
            disabled: d.adultLoading ? true : null,
            onclick: () => loadAdultFeed(false, true),
          })
        )
      : null;

    return el("div", { class: "discovery discovery--adult" }, controls, warnings, grid, loadMore);
  }

function runAdultSearch() {
    const d = state.discover;
    const q = d.adultQ.trim();
    if (q && q.length < 2) {
      toast("Kata kunci minimal 2 karakter.", "error");
      return;
    }
    d.adultLoadedKey = "";
    loadAdultFeed(true);
  }

function adultDiscoverCard(item, index) {
    const title = item.title || "Tanpa judul";
    const frame = el("div", { class: "card__frame" });
    frame.append(el("div", { class: "card__fallback", text: initials(title), "aria-hidden": "true" }));
    const thumb = /^https?:\/\//i.test(String(item.thumb || "")) ? String(item.thumb) : "";
    if (thumb) {
      const img = el("img", {
        class: "card__img",
        alt: "",
        loading: "lazy",
        decoding: "async",
        referrerpolicy: "no-referrer",
        src: thumb,
      });
      img.addEventListener("load", () => img.classList.add("is-loaded"));
      img.addEventListener("error", () => img.remove());
      frame.append(img);
    }

    const badges = el("div", { class: "card__badges" });
    badges.append(
      el("span", { class: "card__badge card__badge--cat card__badge--cat-adult", text: item.site_label || item.provider || "Adult" })
    );
    if (item.kind === "usenet" && item.file_size) {
      badges.append(el("span", { class: "card__badge", text: discoveryFileSizeLabel(item.file_size) }));
    }
    if (item.kind === "torrent") {
      badges.append(el("span", { class: "card__badge", text: (item.sources || [item.source]).filter(Boolean).join(" + ") || "Torrent" }));
      if (item.size_bytes) {
        badges.append(el("span", { class: "card__badge", text: discoveryFileSizeLabel(item.size_bytes) }));
      }
    }
    if (item.duration_sec) {
      badges.append(el("span", { class: "card__badge", text: durationLabel(item.duration_sec) }));
    }
    frame.append(badges);

    const libBadge = discoveryBadgeNode(
      Object.assign({}, item, { category: "english_adult" })
    );
    if (libBadge) frame.append(libBadge);

    const subParts = [];
    if (Number(item.rating) > 0) subParts.push(`★ ${Number(item.rating).toFixed(1)}`);
    if (item.views) subParts.push(`${numberLabel(item.views)} tayangan`);
    if (item.kind === "torrent") {
      subParts.push(`Seeds ${item.seeders == null ? "—" : numberLabel(item.seeders)}`);
      subParts.push(`Peers ${item.peers == null ? "—" : numberLabel(item.peers)}`);
      subParts.push(`Leech ${item.leechers == null ? "—" : numberLabel(item.leechers)}`);
      if (item.size_bytes) subParts.push(discoveryFileSizeLabel(item.size_bytes));
    }

    return el(
      "button",
      {
        class: "card disc-video-card",
        type: "button",
        "aria-label": `Buka ${title}`,
        dataset: { index: String(index) },
        onclick: () => item.kind === "usenet"
          ? openAdultNzbItem(item)
          : item.kind === "torrent"
            ? openAdultTorrentItem(item)
            : openAdultDiscoverItem(item),
      },
      frame,
      el(
        "div",
        { class: "card__body" },
        el("p", { class: "card__title clamp-2", text: title }),
        subParts.length ? el("p", { class: "card__sub", text: subParts.join(" · ") }) : null
      )
    );
  }

function openAdultDiscoverItem(item) {
    const host = el("div", { class: "disc-detail" });
    const metaLine = [item.site_label || item.provider, durationLabel(item.duration_sec)].filter(Boolean).join(" · ");
    // Stream analysis keeps running after the sheet closes; the flag stops
    // pending callbacks from writing into a detached sheet.
    const ctx = { alive: true };
    const modal = openModal({
      title: item.title || "English Adult",
      subtitle: metaLine,
      wide: true,
      body: host,
      onClose: () => {
        ctx.alive = false;
      },
    });
    host.append(
      el(
        "div",
        { class: "search-panel" },
        el("p", {
          class: "search-panel__note",
          text: "Membaca cover, sinopsis, durasi, dan sumber unduhan dari halaman provider...",
        })
      )
    );

    (async () => {
      let detail = null;
      let streamData = null;
      let streamError = "";
      try {
        detail = await api(
          `/api/adult/detail?provider=${encodeURIComponent(item.provider)}&id=${encodeURIComponent(item.provider_id)}`
        );
      } catch (_) {
        detail = null;
      }
      try {
        streamData = await api(
          "/api/adult/streams",
          jsonBody({ provider: item.provider, id: item.provider_id })
        );
      } catch (err) {
        streamData = null;
        streamError = err.message || "Gagal membaca halaman provider.";
      }
      if (!ctx.alive) return;
      paintAdultDiscoverDetail(host, modal, item, detail, streamData, streamError, ctx);
    })();
  }

function openAdultNzbItem(item) {
    const host = el("div", { class: "disc-detail" });
    const metadata = {
      name: item.title || "English Adult NZB",
      description: `Index sumber: ${item.indexer_label || item.indexer || "NZB Gratis"}`,
      _metadataSource: "adult_nzb",
    };
    const note = el("p", {
      class: "search-panel__note",
      text: "NZB akan diambil dari indexer lalu dikirim sebagai file ke TorBox Usenet. TorBox yang menangani proses unduh dan pemrosesan hasilnya.",
    });
    const submit = el("button", {
      class: "btn btn--primary",
      type: "button",
      html: `${ICON.download}<span>Kirim NZB ke TorBox</span>`,
    });
    const torrentSearch = el("button", {
      class: "btn btn--ghost",
      type: "button",
      html: `${ICON.search}<span>Cari sumber torrent</span>`,
    });
    const torrentNote = el("p", {
      class: "search-panel__note",
      text: "Cari hash torrent dari SolidTorrents, APIBay, dan Sukebei. Seeds dan leechers mengikuti laporan indexer; peers ditampilkan sebagai jumlah seeds + leechers.",
    });
    const torrentResults = el("div", { class: "search-panel" });
    const modal = openModal({
      title: item.title || "Hasil NZB",
      subtitle: [item.indexer_label || "NZB Indexer", discoveryFileSizeLabel(item.file_size), item.published].filter(Boolean).join(" · "),
      wide: true,
      body: host,
    });
    host.replaceChildren(
      el("div", { class: "search-panel" },
        el("p", { class: "search-panel__note", text: "Sumber unduhan: NZB Usenet. Tidak ada unduhan lokal atau WebDL pada hasil ini." }),
        note,
        submit,
        el("hr"),
        el("h3", { class: "sheet__label", text: "Sumber torrent alternatif" }),
        torrentNote,
        torrentSearch,
        torrentResults
      )
    );
    torrentSearch.addEventListener("click", async () => {
      torrentSearch.disabled = true;
      torrentSearch.innerHTML = `${ICON.refresh}<span>Mencari torrent...</span>`;
      torrentResults.replaceChildren(el("p", { class: "search-panel__note", text: "Mencari di indexer gratis..." }));
      try {
        const data = await api(`/api/adult/nzb/torrents?q=${encodeURIComponent(item.title || "")}`);
        const providers = Array.isArray(data.providers) ? data.providers : [];
        const statusText = providers.map((entry) => {
          const label = entry.status === "results" ? `${entry.count} hasil` : entry.status === "no_results" ? "tanpa hasil" : `gangguan${entry.error ? ` (${entry.error})` : ""}`;
          return `${entry.provider}: ${label}`;
        }).join(" · ");
        const rows = Array.isArray(data.items) ? data.items : [];
        if (!rows.length) {
          torrentResults.replaceChildren(
            el("p", { class: "search-panel__note", text: "Tidak ditemukan sumber torrent yang cocok." }),
            ...(statusText ? [el("p", { class: "search-panel__note", text: statusText })] : [])
          );
          return;
        }
        const summary = el("p", { class: "search-panel__note", text: `${rows.length} sumber, diurutkan menurut seeds terbanyak lalu rasio seeds/leechers.` });
        const providerStatus = statusText ? el("p", { class: "search-panel__note", text: statusText }) : null;
        torrentResults.replaceChildren(summary, ...(providerStatus ? [providerStatus] : []), ...rows.map((torrent) => {
          const counts = [
            `Seeds ${torrent.seeders == null ? "—" : numberLabel(torrent.seeders)}`,
            `Peers ${torrent.peers == null ? "—" : numberLabel(torrent.peers)}`,
            `Leech ${torrent.leechers == null ? "—" : numberLabel(torrent.leechers)}`,
            ...(torrent.health_ratio != null ? [`Rasio ${torrent.health_ratio}`] : []),
          ].join(" · ");
          const addTorrent = el("button", { class: "btn btn--ghost btn--sm", type: "button", text: "Kirim torrent" });
          const row = el("div", { class: "disc-release" },
            el("div", { class: "disc-release__main" },
              el("div", { class: "tagrow" },
                el("span", { class: "tag", text: Array.isArray(torrent.sources) ? torrent.sources.join(" + ") : torrent.source || "Indexer" }),
                el("span", { class: "tag", text: counts })
              ),
              el("p", { class: "disc-release__title", text: torrent.title || "Torrent" })
            ),
            addTorrent
          );
          addTorrent.addEventListener("click", async () => {
            const confirmed = await confirmDialog({
              title: "Kirim torrent ke TorBox?",
              message: `TorBox akan mengambil “${torrent.title || item.title}” sebagai torrent uncached. Ketersediaan aktual swarm bisa berbeda dari angka indexer.`,
              confirmLabel: "Kirim ke TorBox",
              danger: false,
            });
            if (!confirmed) return;
            addTorrent.disabled = true;
            addTorrent.textContent = "Mengirim...";
            try {
              const torrentMetadata = { ...metadata, name: torrent.title || item.title || "English Adult", description: `Torrent indexer: ${(torrent.sources || [torrent.source]).filter(Boolean).join(", ")}`, _metadataSource: "adult_nzb" };
              const result = await api("/api/torbox/add-cached", jsonBody({
                kind: "torrent", cache_mode: "uncached", magnet: torrent.magnet,
                title: torrent.title || item.title || "English Adult torrent",
                category: "english_adult", metadata: torrentMetadata,
              }));
              toast(result.message || "Torrent dikirim ke TorBox Cloud.", "ok");
              modal.close();
            } catch (err) {
              addTorrent.disabled = false;
              addTorrent.textContent = "Kirim torrent";
              toast(`Pengiriman torrent gagal: ${err.message}`, "error");
            }
          });
          return row;
        }));
      } catch (err) {
        torrentResults.replaceChildren(el("p", { class: "search-panel__note", text: `Pencarian torrent gagal: ${err.message}` }));
      } finally {
        torrentSearch.disabled = false;
        torrentSearch.innerHTML = `${ICON.search}<span>Cari sumber torrent</span>`;
      }
    });
    submit.addEventListener("click", async () => {
      const ok = await confirmDialog({
        title: "Kirim NZB ke TorBox?",
        message: `TorBox akan memproses rilis “${item.title || "English Adult"}” dari ${item.indexer_label || item.indexer}.`,
        confirmLabel: "Kirim ke TorBox",
        danger: false,
      });
      if (!ok) return;
      submit.disabled = true;
      submit.textContent = "Mengirim NZB...";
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
        toast(data.message || "NZB terkirim ke TorBox.", "ok");
        modal.close();
      } catch (err) {
        note.textContent = `Pengiriman gagal: ${err.message}`;
        toast(`Pengiriman NZB gagal: ${err.message}`, "error");
      } finally {
        submit.disabled = false;
        submit.innerHTML = `${ICON.download}<span>Kirim NZB ke TorBox</span>`;
      }
    });
  }

function openAdultTorrentItem(item) {
    const host = el("div", { class: "disc-detail" });
    const sources = (item.sources || [item.source]).filter(Boolean).join(" + ") || "Indexer torrent";
    const metadata = {
      name: item.title || "English Adult torrent",
      description: `Torrent indexer: ${sources}`,
      _metadataSource: "adult_nzb",
    };
    const status = el("p", {
      class: "search-panel__note",
      text: "Angka swarm berasal dari indexer dan dapat berubah ketika TorBox terhubung ke torrent.",
    });
    const send = el("button", {
      class: "btn btn--primary",
      type: "button",
      html: `${ICON.download}<span>Kirim torrent ke TorBox</span>`,
    });
    const values = [
      ...(item.size_bytes ? [`Ukuran: ${discoveryFileSizeLabel(item.size_bytes)}`] : ["Ukuran: tidak tersedia"]),
      `Seeds: ${item.seeders == null ? "Tidak tersedia" : numberLabel(item.seeders)}`,
      `Peers: ${item.peers == null ? "Tidak tersedia" : numberLabel(item.peers)}`,
      `Leech: ${item.leechers == null ? "Tidak tersedia" : numberLabel(item.leechers)}`,
      ...(item.health_ratio != null ? [`Rasio seeds/leechers: ${item.health_ratio}`] : []),
    ];
    const modal = openModal({
      title: item.title || "Torrent English Adult",
      subtitle: `${sources} · Torrent uncached`,
      wide: true,
      body: host,
    });
    host.replaceChildren(
      el("div", { class: "search-panel" },
        el("p", { class: "search-panel__note", text: values.join(" · ") }),
        status,
        send
      )
    );
    send.addEventListener("click", async () => {
      const ok = await confirmDialog({
        title: "Kirim torrent ke TorBox?",
        message: `TorBox akan mengunduh “${item.title || "English Adult"}” sebagai torrent uncached.`,
        confirmLabel: "Kirim ke TorBox",
        danger: false,
      });
      if (!ok) return;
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
        toast(result.message || "Torrent dikirim ke TorBox Cloud.", "ok");
        modal.close();
      } catch (err) {
        send.disabled = false;
        send.innerHTML = `${ICON.download}<span>Kirim torrent ke TorBox</span>`;
        toast(`Pengiriman torrent gagal: ${err.message}`, "error");
      }
    });
  }

function paintAdultDiscoverDetail(host, modal, item, detail, streamData, streamError, ctx) {
    const merged = Object.assign({}, item, (detail && detail.item) || {});
    const page = (streamData && streamData.page_meta) || {};
    const tpdb = detail && detail.tpdb && detail.tpdb.status === "found" ? detail.tpdb : {};
    const inLibrary = detail && Array.isArray(detail.in_library) ? detail.in_library : [];
    const wasInLibrary = detail && Array.isArray(detail.was_in_library) ? detail.was_in_library : [];
    const localLibraryMatch = discoverLibraryMatch({
      category: "english_adult",
      title: merged.title || "",
      year: merged.year || page.year || 0,
    });
    const libraryCount = inLibrary.length || localLibraryMatch.count;
    const localTombstoneMatch = discoverTombstoneMatch({
      category: "english_adult",
      title: merged.title || "",
      year: merged.year || page.year || 0,
    });
    const wasCount = wasInLibrary.length || (libraryCount ? 0 : localTombstoneMatch.count);
    const libraryBadge = libraryCount
      ? libraryBadgeNode(libraryCount, { tag: true })
      : wasLibraryBadgeNode(wasCount, { tag: true }, wasInLibrary[0] || localTombstoneMatch);
    const tags = [...(Array.isArray(merged.tags) ? merged.tags : []), ...(Array.isArray(tpdb.tags) ? tpdb.tags : [])]
      .map((t) => String(t).trim())
      .filter(Boolean);
    const uniqueTags = [...new Set(tags)];
    const posterUrlValue = String(page.poster || merged.poster || merged.thumb || "").trim();
    const description = String(page.description || tpdb.plot || merged.description || "").trim();
    const duration = durationLabel(merged.duration_sec || page.duration_sec);

    const poster = el(
      "div",
      { class: "disc-detail__poster disc-detail__poster--video" },
      el("div", { class: "card__fallback", text: initials(merged.title), "aria-hidden": "true" })
    );
    if (/^https?:\/\//i.test(posterUrlValue)) {
      const img = el("img", { alt: "", referrerpolicy: "no-referrer", src: posterUrlValue });
      img.addEventListener("error", () => img.remove());
      poster.append(img);
    }

    const note = el("p", {
      class: "search-panel__note",
      text: "Link halaman dikirim ke TorBox WebDL; monitor akan mengimpor ke Library sebagai English Adult. Batas WebDL: 100 GB per tautan.",
    });

    const submit = el("button", {
      class: "btn btn--primary",
      type: "button",
      html: `${ICON.download}<span>Simpan ke TorBox Cloud (WebDL)</span>`,
    });
    submit.addEventListener("click", async () => {
      submit.disabled = true;
      submit.textContent = "Mengirim...";
      try {
        const payload = adultWebdlPayload(merged, tpdb, page);
        const data = await api("/api/adult/webdl", jsonBody(payload));
        note.textContent = `${data.message || "Terkirim ke TorBox WebDL."}${data.tracked_id ? ` (monitor #${data.tracked_id})` : ""}`;
        toast(data.message || "Link dikirim ke TorBox WebDL.", "ok");
        modal.close();
      } catch (err) {
        note.textContent = `Gagal mengirim: ${err.message}`;
        toast(`Gagal mengirim: ${err.message}`, "error");
      } finally {
        submit.disabled = false;
        submit.innerHTML = `${ICON.download}<span>Simpan ke TorBox Cloud (WebDL)</span>`;
      }
    });

    host.replaceChildren(
      el(
        "div",
        { class: "disc-detail__head" },
        poster,
        el(
          "div",
          { class: "disc-detail__info" },
          el("h3", { class: "disc-detail__title", text: merged.title || "Tanpa judul" }),
          el(
            "div",
            { class: "tagrow" },
            libraryBadge,
            el("span", { class: "tag", text: merged.site_label || merged.provider || "Adult" }),
            duration ? el("span", { class: "tag", text: duration }) : null,
            Number(merged.rating) > 0 ? el("span", { class: "tag", text: `★ ${Number(merged.rating).toFixed(1)}` }) : null,
            merged.views ? el("span", { class: "tag", text: `${numberLabel(merged.views)} tayangan` }) : null
          ),
          description
            ? el("p", { class: "detail__plot", text: description })
            : el("p", { class: "search-panel__note", text: "Sinopsis belum tersedia dari halaman provider." }),
          uniqueTags.length
            ? el("div", { class: "tagrow" }, ...uniqueTags.slice(0, 8).map((t) => el("span", { class: "tag", text: t })))
            : null,
          el("p", {
            class: "search-panel__note",
            text: inLibrary.length
              ? `Sudah ada di Library (${inLibrary.length}): ${inLibrary.map((it) => it.title || it.id).join(" · ")}`
              : libraryCount
              ? `Sudah ada di Library (${libraryCount}) berdasarkan kecocokan judul.`
              : wasInLibrary.length || wasCount
              ? `Pernah ada di Library${(wasInLibrary[0] || localTombstoneMatch).deleted_at ? ` sejak ${formatLibraryDate((wasInLibrary[0] || localTombstoneMatch).deleted_at)}` : ""} (${libraryHistoryReason((wasInLibrary[0] || localTombstoneMatch).delete_reason)}). Unduh lagi untuk memasukkannya kembali.`
              : "Belum ada judul serupa di Library kategori English Adult.",
          })
        )
      ),
      el(
        "div",
        { class: "sheet__section" },
        el("h3", { class: "sheet__label", text: "Simpan ke Library" }),
        el("div", { class: "disc-detail__actions" }, submit),
        note
      ),
      adultStreamSection(
        (streamData && Array.isArray(streamData.streams) ? streamData.streams : []),
        (streamData && Array.isArray(streamData.warnings) ? streamData.warnings : []),
        streamError,
        adultDownloadMeta(merged, tpdb, page),
        ctx
      )
    );
  }

function adultStreamSection(streams, warnings, streamError, downloadMeta, ctx) {
    const list = el("div", { class: "disc-streams" });
    const queue = [];
    const head = el(
      "div",
      { class: "disc-streams__head" },
      el("h3", { class: "sheet__label", text: "Sumber unduhan" }),
      el("span", {
        class: "disc-streams__count",
        text: streams.length ? `${numberLabel(streams.length)} sumber` : "",
      })
    );

    if (!streams.length) {
      list.append(
        el("p", {
          class: "search-panel__note",
          text: streamError
            ? `Sumber stream tidak tersedia: ${streamError}. WebDL di atas tetap bisa dipakai.`
            : "Tidak ada sumber stream langsung dari halaman provider. WebDL di atas tetap bisa dipakai.",
        })
      );
    } else {
      list.append(
        el("p", {
          class: "search-panel__note",
          text: "Setiap sumber dianalisis otomatis: Cached TorBox, Torrent ke TorBox, NZB ke TorBox, atau unduh lokal dengan yt-dlp/aria2c.",
        })
      );
      streams.forEach((stream, index) => {
        const entry = adultStreamCard(stream, index, downloadMeta, ctx);
        list.append(entry.card);
        queue.push(entry.analyze);
      });
      runAdultStreamAnalyses(queue, ctx);
    }

    for (const warn of warnings.slice(0, 3)) {
      list.append(
        el("p", {
          class: "search-panel__note disc-stream__note",
          text: warn && warn.message ? warn.message : String(warn),
        })
      );
    }

    return el("div", { class: "sheet__section" }, head, list);
  }

function adultStreamCard(stream, index, downloadMeta, ctx) {
    const routeTag = el("span", {
      class: "tag",
      text:
        stream.route_hint === "yt_dlp_candidate"
          ? "yt-dlp"
          : stream.route_hint === "torbox" || stream.route_hint === "torbox_usenet"
          ? "TorBox"
          : "aria2c",
    });
    const filename =
      (stream.behaviorHints && stream.behaviorHints.filename) || stream.filename || "Nama file mengikuti server";
    const status = el("p", { class: "disc-stream__status", text: "Menunggu analisis..." });
    const analysisHost = el("div", { class: "disc-stream__analysis" });

    const card = el(
      "div",
      { class: "disc-stream" },
      el(
        "div",
        { class: "disc-stream__head" },
        el("p", { class: "disc-stream__name", text: stream.name || `Sumber ${index + 1}` }),
        el(
          "div",
          { class: "tagrow" },
          stream.quality ? el("span", { class: "tag", text: String(stream.quality) }) : null,
          routeTag
        )
      ),
      el("p", { class: "disc-stream__file", text: filename }),
      status,
      analysisHost
    );

    return { card, analyze: () => analyzeAdultStream(stream, analysisHost, status, routeTag, downloadMeta, ctx) };
  }

function runAdultStreamAnalyses(queue, ctx) {
    const jobs = queue.slice();
    const workers = [];
    // At most three provider inspections at once, matching the legacy flow.
    for (let i = 0; i < Math.min(3, jobs.length); i += 1) {
      workers.push(
        (async () => {
          while (jobs.length && ctx.alive) {
            const job = jobs.shift();
            if (!job) return;
            await job();
          }
        })()
      );
    }
    return Promise.allSettled(workers);
  }

async function analyzeAdultStream(stream, host, status, routeTag, downloadMeta, ctx) {
    host.replaceChildren(el("p", { class: "search-panel__note", text: "Menganalisis URL dan tipe stream..." }));
    let analysis = null;
    try {
      const data = await api("/api/roxxy/analyze", jsonBody({ stream }));
      analysis = data.analysis || {};
    } catch (err) {
      if (!ctx.alive) return;
      status.className = "disc-stream__status is-error";
      status.textContent = "Analisis gagal";
      host.replaceChildren(el("p", { class: "search-panel__note", text: `Analisis gagal: ${err.message}` }));
      return;
    }
    if (!ctx.alive) return;

    const size = analysis.content_length ? bytesLabel(analysis.content_length) : "";
    const metaBits = [analysis.quality, size].filter(Boolean).join(" · ");
    const engine = String(analysis.engine || "manual").replace("pending_http_inspection", "HTTP");
    if (engine) routeTag.textContent = engine;

    const resolved = Boolean(analysis.resolved);
    status.className = "disc-stream__status " + (resolved ? "is-ok" : "is-warn");
    status.textContent = resolved ? "Sumber siap diunduh" : "Pilih sumber secara manual";

    if (analysis.magnet) {
      try {
        const cache = await api("/api/roxxy/torbox-cache-check", jsonBody({ magnet: analysis.magnet }));
        analysis.cache_status = cache.cached === true;
      } catch (_) {
        analysis.cache_status = null;
      }
    }

    const nodes = [el("p", { class: "disc-stream__engine", text: `Rute: ${engine}${metaBits ? ` · ${metaBits}` : ""}` })];
    if (analysis.reason) nodes.push(el("p", { class: "disc-stream__reason", text: analysis.reason }));
    if (analysis.magnet) {
      nodes.push(el("p", {
        class: "search-panel__note",
        text: analysis.cache_status === true
          ? "Torrent ter-cache di TorBox."
          : analysis.cache_status === false
          ? "Torrent belum ter-cache; opsi uncached akan mengunduhnya melalui TorBox."
          : "Status cache tidak dapat diperiksa; opsi cached dinonaktifkan.",
      }));
    }
    if (analysis.inspect_error) {
      nodes.push(el("p", { class: "search-panel__note", text: analysis.inspect_error }));
    }

    const options = Array.isArray(analysis.options) ? analysis.options : [];
    if (options.length) {
      const actions = el("div", { class: "disc-stream__actions" });
      for (const option of options) {
        const cachedUnavailable = option.engine === "torbox" && option.kind === "torrent"
          && option.mode === "cached" && analysis.cache_status !== true;
        const disabled = Boolean(option.disabled) || cachedUnavailable;
        const button = el("button", {
          class: "btn btn--sm " + (disabled ? "btn--ghost" : option.recommended ? "btn--primary" : "btn--ghost"),
          type: "button",
          text: option.label || option.engine || "Unduh",
        });
        if (disabled) {
          button.disabled = true;
          button.title = cachedUnavailable
            ? "Torrent belum ter-cache atau status cache tidak tersedia."
            : option.disabled_reason || "Rute ini belum tersedia.";
        } else {
          button.addEventListener("click", () => {
            if (option.engine === "torbox") {
              sendAdultStreamToTorbox(stream, analysis, option, button, downloadMeta, ctx);
            } else {
              startAdultStreamLocal(stream, option.engine, button, downloadMeta, ctx);
            }
          });
        }
        actions.append(button);
      }
      nodes.push(actions);
    } else {
      nodes.push(el("p", { class: "search-panel__note", text: "Tidak ada rute unduhan otomatis untuk sumber ini." }));
    }
    host.replaceChildren(...nodes);
  }

async function sendAdultStreamToTorbox(stream, analysis, option, button, downloadMeta, ctx) {
    const label = button.textContent;
    button.disabled = true;
    button.textContent = "Mengirim...";
    const kind = option.kind === "usenet" ? "usenet" : "torrent";
    const payload = {
      kind,
      magnet: kind === "torrent" ? analysis.magnet || "" : "",
      nzb_url: kind === "usenet" ? analysis.nzb_url || stream.url || "" : "",
      cache_mode: kind === "torrent" && option.mode === "cached" ? "cached" : "uncached",
      title: downloadMeta.name || "English Adult",
      expected_filename:
        analysis.suggested_filename || (stream.behaviorHints && stream.behaviorHints.filename) || "",
      poster_url: /^https?:\/\//i.test(downloadMeta.poster || "") ? downloadMeta.poster : "",
      metadata: downloadMeta,
      category: "english_adult",
      delete_remote_on_replace: true,
    };
    try {
      const data = await api("/api/torbox/add-cached", jsonBody(payload));
      if (!ctx.alive) return;
      toast(data.message || `Dikirim ke TorBox (${option.label || kind}).`, "ok");
    } catch (err) {
      if (!ctx.alive) return;
      toast(`Gagal mengirim ke TorBox: ${err.message}`, "error");
    } finally {
      if (ctx.alive) {
        button.disabled = false;
        button.textContent = label;
      }
    }
  }

async function startAdultStreamLocal(stream, engine, button, downloadMeta, ctx) {
    const label = engine === "aria2c" ? "aria2c" : "yt-dlp";
    const ok = await confirmDialog({
      title: `Unduh dengan ${label}`,
      message: `Mulai unduhan lokal "${downloadMeta.name || "English Adult"}" memakai ${label}? File disimpan ke folder unduhan di Pengaturan.`,
      confirmLabel: `Mulai ${label}`,
      danger: false,
    });
    if (!ok || !ctx.alive) return;
    const original = button.textContent;
    button.disabled = true;
    button.textContent = "Memulai...";
    try {
      const data = await api(
        "/api/roxxy/local/start",
        jsonBody({
          stream,
          meta: downloadMeta,
          subtitles: [],
          download_path: "",
          engine: label,
        })
      );
      if (!ctx.alive) return;
      toast(`Unduhan lokal dimulai: ${(data.job && data.job.title) || downloadMeta.name || "English Adult"}.`, "ok");
    } catch (err) {
      if (!ctx.alive) return;
      toast(`Gagal memulai unduhan lokal: ${err.message}`, "error");
    } finally {
      if (ctx.alive) {
        button.disabled = false;
        button.textContent = original;
      }
    }
  }

function adultDownloadMeta(merged, tpdb, page) {
    const metadata = adultWebdlPayload(merged, tpdb, page).metadata;
    return Object.assign({ id: String(merged.provider_id || "") }, metadata, { _metadataSource: "adult_provider" });
  }

function adultWebdlPayload(merged, tpdb, page) {
    const tags = [...(Array.isArray(merged.tags) ? merged.tags : []), ...(Array.isArray(tpdb.tags) ? tpdb.tags : [])]
      .map((t) => String(t).trim())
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
    if (/^https?:\/\//i.test(poster)) payload.poster_url = poster;
    return payload;
  }
export { adultDiscoverCard, adultDownloadMeta, adultGateApproved, adultModeChips, adultStreamCard, adultStreamSection, adultWebdlPayload, analyzeAdultStream, approveAdultGate, discoverCard, discoverCategoryChips, discoverChips, discoverFeedChips, discoverReleaseRow, discoverStatusNode, discoverTabButton, discoveryFileSize, discoveryFileSizeLabel, durationLabel, ensureAdultDiscover, ensureDiscoverFeed, ensureDiscoveryView, loadAdultFeed, loadAdultProviders, loadDiscoverFeed, openAdultDiscoverItem, openAdultNzbItem, openAdultTorrentItem, openDiscoverItem, paintAdultDiscoverDetail, renderAdultDiscover, renderDiscover, renderMainstreamDiscover, runAdultSearch, runAdultStreamAnalyses, runDiscoverReleaseSearch, sendAdultStreamToTorbox, sortAdultItemsByFileSize, startAdultStreamLocal, switchDiscoverTab };
