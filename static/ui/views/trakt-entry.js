/* Trakt view module (migrated from gui-v6.js with full parity). */
import { discoveryStatusNode } from "../core/discovery-index.js";
import { coverAttrs, coverUrlFrom } from "../core/cover.js";
import { foldableInfo } from "../core/discovery/catalog.js";
import { skeletonGrid } from "../core/v6-ui.js";
import { subRow, videoCard } from "../core/video-card.js";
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
    t.searchError = "Enter at least 2 characters to search Trakt.";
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
  const category = item.category || (item.media_type === "tv" ? "tv_show" : "general_movie");
  const decorated = { ...item, category };
  const open = () => openDiscoverDetail(decorated);
  const statusNode = (ctx.discoveryStatusNode || discoveryStatusNode)(decorated, {
    baseClass: "v6-badge",
    iconOnly: true,
    hideNot: false,
  });
  return videoCard(decorated, {
    title: item.title,
    variant: "poster",
    fallbackText: item.title,
    initials,
    cover: coverAttrs(coverUrlFrom(item, ["poster_url"])),
    badges: [
      Number(item.rating) > 0
        ? el("span", { class: "v6-badge v6-badge--star", text: `★ ${Number(item.rating).toFixed(1)}` })
        : el("span", { class: "v6-badge", text: item.media_type === "tv" ? "Series" : "Movie" }),
      statusNode,
    ],
    cardClass: "v6-card v6-card--poster",
    onOpen: open,
    onKeydown: (event) => { if (event.key === "Enter") open(); },
    bodyNodes: [
      subRow([
        item.media_type === "tv" ? "Series" : "Movie",
        item.year ? String(item.year) : "",
        item.genres && item.genres.length ? item.genres.slice(0, 2).join(", ") : null,
      ]),
    ],
  });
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
    class: "v6-card v6-card--list", tabindex: "0", role: "button",
    onclick: () => loadList(list.user, list.slug),
    onkeydown: (e) => { if (e.key === "Enter") loadList(list.user, list.slug); },
  }, el("div", { class: "v6-card__body" },
    el("h3", { class: "v6-card__title", text: list.name }),
    el("div", { class: "v6-card__sub" },
      el("span", { text: list.user ? `@${list.user}` : "" }),
      list.item_count != null ? el("span", { text: `${numberLabel(list.item_count)} ${Number(list.item_count) === 1 ? "item" : "items"}` }) : null
    ),
    list.description ? el("p", { class: "v6-panel__note", text: list.description }) : null
  ));
  const connect = (button) => runAsyncAction(button, async () => {
    const data = await api("/api/trakt/device/start", jsonBody({}));
    if (data?.authorize_url) {
      window.open(data.authorize_url, "_blank", "noopener");
      toast("Finish authorization on the Trakt page, then return to this tab.");
    }
  }, { busyText: "Opening..." }).catch((e) => toast(e.message));
  const syncWatched = (button) => runAsyncAction(button, async () => {
    const data = await api("/api/trakt/sync", jsonBody({ scope: "watched" }));
    const parts = [`${data.submitted || 0} items sent`, `${data.added || 0} new`, `${data.existing || 0} already there`];
    if (data.not_found) parts.push(`${data.not_found} unknown to Trakt`);
    if (data.skipped) {
      const reasons = [];
      if (data.skipped_no_id) reasons.push(`${data.skipped_no_id} without a TMDb ID`);
      if (data.skipped_no_episode) reasons.push(`${data.skipped_no_episode} without an episode number`);
      parts.push(`${data.skipped} skipped${reasons.length ? ` (${reasons.join(", ")})` : ""}`);
    }
    toast(data.submitted
      ? `Sync complete: ${parts.join(", ")}.`
      : `No watched items to send. ${parts.join(", ")}.`);
  }, { busyText: "Syncing..." }).catch((e) => toast(e.message || "Trakt sync failed."));
  const syncWatchedTwoWay = (button) => runAsyncAction(button, async () => {
    const data = await api("/api/trakt/sync", jsonBody({ scope: "two_way" }));
    const skipped = data.skipped ? ` · ${data.skipped} local items skipped` : "";
    toast(`Two-way sync complete: ${data.submitted || 0} items sent, ${data.pulled || 0} Library items marked watched${skipped}.`);
  }, { busyText: "Syncing both ways..." }).catch((e) => toast(e.message || "Trakt sync failed."));
  const disconnect = async (button) => {
    if (!await confirmDialog({ title: "Disconnect Trakt", message: "Disconnect Trakt? The token will be removed from the server.", confirmLabel: "Disconnect" })) return;
    try {
      await runAsyncAction(button, async () => {
        await api("/api/trakt/disconnect", jsonBody({}));
        Object.assign(t, { items: [], loadedTab: "", cache: { recommended: null, watchlist: null, liked: null }, listItems: [], listSlug: "" });
        await loadTraktStatus(ctx);
        toast("Trakt disconnected.");
        render();
      }, { busyText: "Disconnecting..." });
    } catch (e) { toast(e.message); }
  };
  const feedCount = (key) => Array.isArray(t.cache[key]) ? t.cache[key].length : "—";
  host.append(el("section", { class: "v6-trakt-hero" },
    el("div", { class: "v6-trakt-hero__copy" },
      el("span", { class: "v6-trakt-hero__eyebrow", text: "TRAKT · WATCH HISTORY" }),
      el("h1", { class: "v6-trakt-hero__title", text: "Your watch world" }),
      el("p", { class: "v6-trakt-hero__note", text: "Find your next watch, manage your watchlist, and bring your watch history into the Library." })
    ),
    el("div", { class: "v6-trakt-hero__side" },
      el("span", { class: "v6-trakt-status" + (t.status.connected ? "" : " v6-trakt-status--off"), text: t.status.username ? `● @${t.status.username}` : "● Not connected" }),
      t.status.connected ? el("div", { class: "v6-trakt-hero__actions" },
        el("button", { class: "v6-btn v6-btn--primary", type: "button", text: "Sync watched", title: "Send items marked watched in the Library to Trakt history.", onclick: (e) => syncWatched(e.currentTarget) }),
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Two-way sync", title: "Send Library watched items to Trakt and pull Trakt history into the Library.", onclick: (e) => syncWatchedTwoWay(e.currentTarget) }),
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Reload", onclick: (e) => runAsyncAction(e.currentTarget, () => load(true), { busyText: "Loading..." }) }),
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Disconnect", onclick: (e) => disconnect(e.currentTarget) })
      ) : null
    )
  ));
  if (!t.status.connected) { const needs = !t.status.configured; host.append(el("div", { class: "v6-panel v6-panel--cta" }, el("h2", { class: "v6-panel__title", text: "Connect a Trakt account" }), el("p", { class: "v6-panel__note", text: needs ? "Save your Trakt Client ID in Settings > API connections first. Then connect an account to load recommendations, watchlists, and liked lists." : "Sign in with your Trakt account to load recommendations, watchlists, and liked lists as feeds in this app." }), el("div", { class: "v6-inline" }, needs ? el("button", { class: "v6-btn", type: "button", text: "Open settings", onclick: () => (typeof ctx.openSettingsSection === "function" ? ctx.openSettingsSection("connections") : showView("settings")) }) : el("button", { class: "v6-btn v6-btn--primary", type: "button", text: "Connect Trakt", onclick: (e) => connect(e.currentTarget) }), el("button", { class: "v6-btn", type: "button", text: "Check status", onclick: async (e) => { await runAsyncAction(e.currentTarget, async () => { await loadTraktStatus(ctx); render(); }, { busyText: "Checking..." }); } })))); return; }
  const searchInput = el("input", {
    class: "v6-input", type: "search", value: t.searchQuery,
    placeholder: "Search Trakt movies or series...", "aria-label": "Search Trakt",
    oninput: (e) => { t.searchQuery = e.currentTarget.value; },
    onkeydown: (e) => { if (e.key === "Enter") searchTrakt(ctx); },
  });
  const searchType = el("select", {
    class: "v6-select", value: t.searchType, "aria-label": "Trakt media type",
    onchange: (e) => { t.searchType = e.currentTarget.value; },
  }, el("option", { value: "movie", text: "Movie" }), el("option", { value: "show", text: "Series" }));
  const searchButton = el("button", { class: "v6-btn v6-btn--primary", type: "button", text: t.searchLoading ? "Searching..." : "Search", disabled: t.searchLoading, onclick: () => searchTrakt(ctx) });
  const clearSearchBtn = (t.searchQuery || t.searchItems.length || t.searchError)
    ? el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Clear",
      onclick: () => { t.searchQuery = ""; t.searchItems = []; t.searchError = ""; render(); },
    })
    : null;
  host.append(el("div", { class: "v6-discover-toolbar v6-trakt-toolbar" },
    el("div", { class: "v6-trakt-search__row" }, searchInput, searchType, searchButton),
    clearSearchBtn
  ));
  if (t.searchLoading) {
    host.append(
      el("div", { class: "tmh-discover-loading", role: "status", "aria-live": "polite" },
        el("span", { class: "v6-spinner", "aria-hidden": "true" }),
        el("span", { text: "Searching Trakt..." })
      ),
      skeletonGrid(6, false)
    );
  } else if (t.searchError) {
    host.append(el("p", { class: "v6-error", text: t.searchError }));
  } else if (t.searchItems.length) {
    host.append(
      el("div", { class: "tmh-discover-metabar" },
        el("p", { class: "v6-discover-meta tmh-tabular", text: `${numberLabel(t.searchItems.length)} Trakt search results` }),
        foldableInfo("Info", ["Click any poster to inspect metadata and search TorBox / NZB sources."])
      ),
      el("div", { class: "v6-grid v6-grid--trakt v6-grid--discovery v6-trakt-search__results" }, ...t.searchItems.map((item) => card({ el, openDiscoverDetail, initials, discoveryStatusNode: ctx.discoveryStatusNode }, item)))
    );
  }
  const switchTraktTab = (nextKey, focusTab = false) => {
    if (t.tab !== nextKey) {
      t.tab = nextKey;
      t.listItems = [];
      t.listSlug = "";
      load(false);
    }
    if (focusTab) {
      requestAnimationFrame(() => {
        const activeBtn = summaryTabs.querySelector(`[data-trakt-tab="${nextKey}"]`);
        if (activeBtn) activeBtn.focus();
      });
    }
  };
  const summaryTabs = el("div", {
    class: "v6-trakt-summary",
    role: "tablist",
    "aria-label": "Trakt feeds",
    onkeydown: (event) => {
      const buttons = Array.from(summaryTabs.querySelectorAll('[role="tab"]'));
      const index = buttons.indexOf(document.activeElement);
      if (index < 0 || !buttons.length) return;
      let next = null;
      if (event.key === "ArrowRight") next = (index + 1) % buttons.length;
      else if (event.key === "ArrowLeft") next = (index - 1 + buttons.length) % buttons.length;
      else if (event.key === "Home") next = 0;
      else if (event.key === "End") next = buttons.length - 1;
      if (next == null) return;
      event.preventDefault();
      const targetKey = buttons[next].dataset.traktTab;
      if (targetKey) switchTraktTab(targetKey, true);
    },
  },
    el("button", { class: "v6-trakt-summary__item" + (t.tab === "recommended" ? " is-active" : ""), type: "button", role: "tab", tabindex: t.tab === "recommended" ? "0" : "-1", dataset: { traktTab: "recommended" }, "aria-selected": t.tab === "recommended" ? "true" : "false", onclick: () => switchTraktTab("recommended") }, el("span", { text: "Recommendations" }), el("strong", { class: "tmh-tabular", text: String(feedCount("recommended")) })),
    el("button", { class: "v6-trakt-summary__item" + (t.tab === "watchlist" ? " is-active" : ""), type: "button", role: "tab", tabindex: t.tab === "watchlist" ? "0" : "-1", dataset: { traktTab: "watchlist" }, "aria-selected": t.tab === "watchlist" ? "true" : "false", onclick: () => switchTraktTab("watchlist") }, el("span", { text: "Watchlist" }), el("strong", { class: "tmh-tabular", text: String(feedCount("watchlist")) })),
    el("button", { class: "v6-trakt-summary__item" + (t.tab === "liked" ? " is-active" : ""), type: "button", role: "tab", tabindex: t.tab === "liked" ? "0" : "-1", dataset: { traktTab: "liked" }, "aria-selected": t.tab === "liked" ? "true" : "false", onclick: () => switchTraktTab("liked") }, el("span", { text: "Liked lists" }), el("strong", { class: "tmh-tabular", text: String(feedCount("liked")) }))
  );
  host.append(summaryTabs);
  if (t.error) {
    host.append(emptyState("Could not load the Trakt feed", t.error, [
      el("button", {
        class: "v6-btn", type: "button", text: "Try again",
        onclick: (event) => runAsyncAction(
          event.currentTarget,
          () => load(true),
          { busyText: "Loading..." },
        ),
      }),
    ]));
    return;
  }
  if (t.loading && !t.items.length) {
    host.append(
      el("div", { class: "tmh-discover-loading", role: "status", "aria-live": "polite" },
        el("span", { class: "v6-spinner", "aria-hidden": "true" }),
        el("span", { text: "Loading Trakt feed..." })
      ),
      skeletonGrid(6, false)
    );
    return;
  }
  if (t.tab === "liked") {
    if (!t.items.length) { host.append(emptyState("No liked lists yet", "Like a list on Trakt to see it here.")); return; }
    if (t.listSlug) {
      host.append(el("div", { class: "tmh-discover-metabar" },
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "\u2190 All lists",
          onclick: () => { t.listSlug = ""; t.listItems = []; render(); },
        }),
        t.listLoading
          ? el("span", { class: "v6-panel__note", text: "Loading items..." })
          : el("p", { class: "v6-discover-meta tmh-tabular", text: `${numberLabel(t.listItems.length)} items in list` }),
        foldableInfo("Info", ["Titles from this Trakt list show 3-state Library status icons (In / Was / Not in Library)."])
      ));
      if (t.listError) host.append(emptyState("Could not load list items", t.listError, [
        el("button", {
          class: "v6-btn", type: "button", text: "Try again",
          onclick: (event) => runAsyncAction(
            event.currentTarget,
            () => loadList(t.listUser, t.listSlug),
            { busyText: "Loading..." },
          ),
        }),
      ]));
      else if (t.listLoading) host.append(skeletonGrid(6, false));
      else if (!t.listItems.length) host.append(emptyState("Empty list", "This list has no movies or series yet."));
      else host.append(el("div", { class: "v6-grid v6-grid--trakt v6-grid--discovery" }, ...t.listItems.map((item) => card({ el, openDiscoverDetail, initials, discoveryStatusNode: ctx.discoveryStatusNode }, item))));
      return;
    }
    host.append(
      el("div", { class: "tmh-discover-metabar" },
        el("p", { class: "v6-discover-meta tmh-tabular", text: `${numberLabel(t.items.length)} liked lists` }),
        foldableInfo("Info", ["Open any Trakt list to browse its movies and series with Library status badges."])
      ),
      el("div", { class: "v6-grid v6-grid--lists" }, ...t.items.map(listCard))
    );
    return;
  }
  if (!t.items.length) { host.append(emptyState(t.tab === "watchlist" ? "Watchlist is empty" : "No recommendations yet", "Add titles on Trakt or watch more so recommendations appear.")); return; }
  host.append(
    el("div", { class: "tmh-discover-metabar" },
      el("p", { class: "v6-discover-meta tmh-tabular", text: `${numberLabel(t.items.length)} ${t.tab === "watchlist" ? "watchlist" : "recommended"} titles` }),
      foldableInfo("Info", ["Click any poster to open the full detail modal with Cached TorBox, Uncached torrents, and Usenet / NZB sources."])
    ),
    el("div", { class: "v6-grid v6-grid--trakt v6-grid--discovery" }, ...t.items.map((item) => card({ el, openDiscoverDetail, initials, discoveryStatusNode: ctx.discoveryStatusNode }, item)))
  );
}
