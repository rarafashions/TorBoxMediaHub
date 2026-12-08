/* TorBox Media Hub - module: core/router.js (dipisah dari home.js) */
import { api, jsonBody, logError } from "./api.js";
import { readItem } from "./catalog.js";
import { $, ICON, el, main } from "./dom.js";
import { closeAllModals, closeModal, modalStack } from "./modal.js";
import { VIEWS } from "./registry.js";
import { state, ui } from "./state.js";
import { loadAll } from "./store.js";
import { runTask } from "./tasks.js";
import { clearSelection } from "../selection.js";
import { closeDetail, openDetail } from "../views/detail.js";
import { ensureDiscoveryView } from "../views/discover.js";
import { loadDownloads, startDownloadsPoll, stopDownloadsPoll } from "../views/downloads.js";
function resetFilters() {
    state.filters = {
      cat: "all",
      scope: "all",
      source: "all",
      quality: "all",
      watched: "all",
      sub: "all",
      meta: "all",
      poster: "all",
      review: "all",
      sort: "newest",
      grouped: true,
    };
    state.limit = 60;
    clearSelection();
    render();
  }

function goLibrary(patch) {
    const next = {
      cat: "all",
      scope: "all",
      source: "all",
      quality: "all",
      watched: "all",
      sub: "all",
      meta: "all",
      poster: "all",
      review: "all",
      sort: "newest",
      grouped: true,
    };
    Object.assign(next, patch || {});
    state.filters = next;
    state.selectMode = false;
    clearSelection();
    setView("library");
  }

function renderSkeleton() {
    const root = main();
    if (!root) return;
    root.replaceChildren(
      el("div", { class: "billboard" }, el("div", { class: "billboard__scrim" })),
      ...[0, 1].map(() =>
        el(
          "section",
          { class: "rail" },
          el("div", { class: "rail__head" }, el("div", { class: "skeleton", style: "width:180px;height:18px" })),
          el(
            "div",
            { class: "rail__track" },
            ...Array.from({ length: 7 }, () => el("div", { class: "skeleton skeleton--poster" }))
          )
        )
      )
    );
  }

function renderError(message) {
    const root = main();
    if (!root) return;
    root.replaceChildren(
      el(
        "section",
        { class: "view" },
        el(
          "div",
          { class: "empty", style: "margin-top:6vh" },
          el("p", { class: "empty__title", text: "Katalog gagal dimuat" }),
          el("p", { text: message || "Terjadi kesalahan tak terduga." }),
          el("button", {
            class: "btn btn--ghost",
            style: "margin-top:18px",
            html: `${ICON.refresh}<span>Coba lagi</span>`,
            onclick: () => loadAll(),
          })
        )
      )
    );
  }

function renderEmptyCatalog() {
    return el(
      "section",
      { class: "view" },
      el(
        "div",
        { class: "empty", style: "margin-top:6vh" },
        el("p", { class: "empty__title", text: "Library masih kosong" }),
        el("p", {
          text: "Tambahkan media dari Discovery, Video Feeds, atau sinkronkan TorBox Cloud untuk mulai membangun katalog.",
        }),
        el(
          "div",
          { style: "margin-top:20px;display:flex;gap:10px;justify-content:center;flex-wrap:wrap" },
          el("a", { class: "btn btn--light", href: "#/discover", text: "Buka Discovery" }),
          el("a", { class: "btn btn--ghost", href: "/roxxy", text: "Buka Video Feeds" }),
          el("button", {
            class: "btn btn--ghost",
            type: "button",
            html: `${ICON.refresh}<span>Sinkronkan TorBox</span>`,
            onclick: () => runTask("sync", "Sinkronisasi TorBox"),
          })
        )
      )
    );
  }

function renderWithHead(view, head, body) {
    return el("section", { class: "view" }, head, body);
  }

function viewHead(title, sub, actions) {
    return el(
      "div",
      { class: "view__head" },
      el(
        "div",
        { class: "view__heading" },
        el("h1", { class: "view__title", text: title }),
        sub ? el("p", { class: "view__sub", text: sub }) : null
      ),
      el("div", { class: "view__actions" }, ...(actions || []))
    );
  }

function updateFilters(patch) {
    Object.assign(state.filters, patch);
    state.limit = 60;
    render();
  }

/* ---------------------------- Root render ----------------------------- */

  function render() {
    const root = main();
    if (!root) return;
    if (state.loading) {
      renderSkeleton();
      return;
    }
    const standalone = state.view === "settings" || state.view === "discover" || state.view === "intelligence" || state.view === "roxxy";
    if (state.error && !state.items.length && !standalone) {
      renderError(state.error);
      return;
    }
    if (!state.items.length && !standalone) {
      root.replaceChildren(renderEmptyCatalog());
      syncNav();
      return;
    }

    const viewFn = VIEWS[state.view] || VIEWS.home;
    root.replaceChildren(viewFn());
    ui.bulkbarNode = root.querySelector(".bulkbar");
    syncNav();
  }

function syncNav() {
    for (const btn of document.querySelectorAll("[data-view]")) {
      const active = btn.dataset.view === state.view;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    }
    const badge = $("#v2-version");
    if (badge && state.version) badge.textContent = state.version;
  }

/* ------------------------------ Routing ------------------------------- */

  function viewFromHash() {
    const match = String(location.hash || "").match(/^#\/([a-z]+)/);
    if (match && VIEWS[match[1]]) return match[1];
    return "home";
  }

function setView(view) {
    if (!VIEWS[view]) view = "home";
    state.view = view;
    state.limit = 60;
    closeAllModals();
    for (const panel of document.querySelectorAll(".detail")) panel.remove();
    state.detailId = null;
    document.body.style.overflow = "";
    state.selectMode = false;
    clearSelection();
    if (state.view !== "downloads") stopDownloadsPoll();
    if (location.hash !== `#/${view}`) {
      history.pushState({ view }, "", `#/${view}`);
    }
    render();
    window.scrollTo({ top: 0, behavior: "auto" });
    if (view === "downloads") {
      if (!state.downloads.lastLoaded || Date.now() - state.downloads.lastLoaded > 15000) loadDownloads();
      startDownloadsPoll();
    }
    ensureDiscoveryView();
  }

function openFromHash() {
    const match = String(location.hash || "").match(/^#media-(\d+)/);
    if (!match || !state.items.length) return;
    if (document.querySelector(".detail")) return;
    const item = readItem(match[1]);
    if (item) openDetail(item.id, { push: false });
  }

function onHashChange() {
    const match = String(location.hash || "").match(/^#media-(\d+)/);
    let closedDetail = false;
    if (!match && document.querySelector(".detail")) {
      for (const panel of document.querySelectorAll(".detail")) panel.remove();
      state.detailId = null;
      closedDetail = true;
      if (!modalStack.length) document.body.style.overflow = "";
    }
    if (match) {
      if (state.items.length) {
        const item = readItem(match[1]);
        if (item && !document.querySelector(".detail--single")) openDetail(item.id, { push: false });
      }
      return;
    }
    const view = viewFromHash();
    if (view !== state.view) {
      state.view = view;
      state.limit = 60;
      if (view !== "downloads") stopDownloadsPoll();
      render();
      window.scrollTo({ top: 0, behavior: "auto" });
      if (view === "downloads") {
        loadDownloads();
        startDownloadsPoll();
      }
      ensureDiscoveryView();
    } else if (closedDetail) {
      render();
    }
  }

/* ------------------------------- Navbar -------------------------------- */

  function initNavbar() {
    const nav = $(".topnav");
    if (nav) {
      const onScroll = () => nav.classList.toggle("is-scrolled", window.scrollY > 24);
      window.addEventListener("scroll", onScroll, { passive: true });
      onScroll();
      if (document.body.classList.contains("v3-app")) {
        const syncNavHeight = () => {
          document.documentElement.style.setProperty("--v3-nav-height", `${Math.ceil(nav.getBoundingClientRect().height)}px`);
        };
        syncNavHeight();
        if (window.ResizeObserver) new ResizeObserver(syncNavHeight).observe(nav);
        else window.addEventListener("resize", syncNavHeight, { passive: true });
      }
    }

    const chip = $("#v2-task-chip");
    if (chip) chip.addEventListener("click", () => setView("downloads"));

    for (const btn of document.querySelectorAll("[data-view]")) {
      btn.addEventListener("click", (ev) => {
        if (btn.tagName === "A") {
          // Preserve native link behavior for middle click, Ctrl/Cmd-click,
          // Shift-click and the browser's context-menu "open in new tab".
          if (ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
          ev.preventDefault();
        }
        setView(btn.dataset.view);
      });
    }

    const input = $("#v2-search");
    if (input) {
      let timer = null;
      input.addEventListener("input", () => {
        clearTimeout(timer);
        timer = setTimeout(() => {
          const next = input.value.trim();
          if (next === state.q) return;
          const searchSource = state.view === "discover" ? "discovery" : "library";
          state.q = next.toLowerCase();
          state.limit = 60;
          if (next.length >= 2) {
            api("/api/library-intelligence/searches", jsonBody({ keyword: next, source: searchSource }))
              .catch((err) => logError(err));
          }
          if (next && ["home", "downloads", "stats", "playlists", "roxxy"].includes(state.view)) {
            state.view = "library";
            if (location.hash !== "#/library") history.pushState({ view: "library" }, "", "#/library");
          }
          render();
          if (next) {
            window.scrollTo({ top: 0, behavior: "auto" });
          }
        }, 260);
      });
      input.addEventListener("keydown", (ev) => {
        if (ev.key === "Escape") {
          input.value = "";
          state.q = "";
          render();
          input.blur();
        }
      });
    }

    document.addEventListener("keydown", (ev) => {
      if (ev.key === "/" && !ev.ctrlKey && !ev.metaKey && !ev.altKey) {
        const tag = (document.activeElement && document.activeElement.tagName) || "";
        if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
        ev.preventDefault();
        const search = $("#v2-search");
        if (search) search.focus();
      }
    });

    document.addEventListener("click", (ev) => {
      const panels = document.querySelectorAll(".detail");
      const panel = panels[panels.length - 1];
      if (!panel) return;
      if (ev.target === panel) closeDetail();
    });

    document.addEventListener("keydown", (ev) => {
      if (ev.key !== "Escape") return;
      // Modal paling atas ditutup lebih dulu, baru panel detail.
      if (modalStack.length) {
        closeModal(modalStack[modalStack.length - 1].overlay);
        return;
      }
      if (document.querySelector(".detail")) closeDetail();
    });

    window.addEventListener("popstate", onHashChange);
    window.addEventListener("hashchange", onHashChange);
  }
export { goLibrary, initNavbar, onHashChange, openFromHash, render, renderEmptyCatalog, renderError, renderSkeleton, renderWithHead, resetFilters, setView, syncNav, updateFilters, viewFromHash, viewHead };