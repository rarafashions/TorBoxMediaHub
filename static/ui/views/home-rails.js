/* Home rail renderers.
 *
 * The controller still owns loading state and API calls, while this module
 * owns the DOM contract for smart rails, regular rails, and TMDb Top 10 rails.
 */

import { coverAttrs, coverUrlFrom } from "../core/cover.js";
import { subRow, videoCard } from "../core/video-card.js";

export function renderHomeRail(ctx, title, items, onMore) {
  const { el, mediaCard } = ctx;
  if (!Array.isArray(items) || !items.length) return null;
  return el("section", { class: "v6-rail-section" },
    el("div", { class: "v6-section-head" },
      el("h2", { class: "v6-section-title", text: title }),
      onMore
        ? el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "See all", onclick: onMore })
        : null
    ),
    el("div", { class: "v6-rail" }, ...items.map((item) => mediaCard(item)))
  );
}

function renderSmartRail(ctx, rail) {
  const { el, mediaCard } = ctx;
  const items = Array.isArray(rail && rail.items) ? rail.items : [];
  if (!items.length) return null;
  return el("section", { class: "v6-rail-section v6-rail-section--smart" },
    el("div", { class: "v6-section-head" },
      el("h2", { class: "v6-section-title", text: rail.title || "For you" }),
      el("span", { class: "v6-panel__note", text: rail.note || "Local Smart Engine" })
    ),
    el("div", { class: "v6-rail" }, ...items.map((item) => mediaCard(item)))
  );
}

export function cancelHomeRequests(state) {
  const smartHome = state && state.smart && state.smart.home;
  if (smartHome && smartHome.controller) {
    smartHome.controller.abort();
    smartHome.controller = null;
  }
  const top = state && state.homeTop;
  if (top && top.controller) {
    top.controller.abort();
    top.controller = null;
  }
  const taste = state && state.taste;
  if (taste && taste.controller) {
    taste.controller.abort();
    taste.controller = null;
  }
}

function tasteGroup(el, label, entries, getName, numberLabel) {
  const list = (Array.isArray(entries) ? entries : [])
    .filter((entry) => entry && String(getName(entry) || "").trim())
    .slice(0, 5);
  if (!list.length) return null;
  return el("div", { class: "v6-taste__group" },
    el("span", { class: "v6-taste__label", text: label }),
    el("div", { class: "v6-taste__chips" },
      ...list.map((entry) => el("span", { class: "v6-taste__chip" },
        el("span", { class: "v6-taste__chip-name", text: String(getName(entry)) }),
        el("span", { class: "v6-taste__chip-count", text: numberLabel(entry.count) })
      ))
    )
  );
}

export function renderTasteProfile(ctx) {
  const { state, el, numberLabel, loadTasteProfile, runAsyncAction, showView } = ctx;
  const taste = state && state.taste;
  if (!taste) return null;

  const actionButton = (label, busyText) => el("button", {
    class: "v6-btn v6-btn--sm", type: "button", text: label,
    onclick: async (e) => {
      const btn = e.currentTarget;
      const run = async () => {
        if (typeof loadTasteProfile === "function") await loadTasteProfile(true);
      };
      if (typeof runAsyncAction === "function") {
        await runAsyncAction(btn, run, { busyText });
      } else {
        await run();
      }
    },
  });

  if (taste.error) {
    return el("section", { class: "v6-taste v6-taste--error", "aria-labelledby": "v6-taste-title" },
      el("div", { class: "v6-section-head" },
        el("h2", { class: "v6-section-title", id: "v6-taste-title", text: "Your taste" }),
        actionButton("Try again", "Loading...")
      ),
      el("p", { class: "v6-panel__note", text: `Taste profile could not load: ${taste.error}` })
    );
  }

  const profile = taste.profile;
  if (!profile) {
    if (!taste.loading) return null;
    return el("section", { class: "v6-taste", "aria-labelledby": "v6-taste-title" },
      el("div", { class: "v6-section-head" },
        el("h2", { class: "v6-section-title", id: "v6-taste-title", text: "Your taste" })
      ),
      el("p", { class: "v6-panel__empty", text: "Loading taste profile..." })
    );
  }

  const basis = profile.basis || {};
  const hasBasis = Number(basis.titles || 0) > 0;
  const summary = String(profile.summary || "").trim();
  const groups = [
    tasteGroup(el, "Top genres", profile.top_genres, (entry) => entry.name, numberLabel),
    tasteGroup(el, "Top directors", profile.top_directors, (entry) => entry.name, numberLabel),
    tasteGroup(el, "Top cast", profile.top_cast, (entry) => entry.name, numberLabel),
    tasteGroup(el, "Favorite categories", profile.favorite_categories,
      (entry) => entry.label || entry.id, numberLabel),
  ].filter(Boolean);

  const actions = hasBasis
    ? el("div", { class: "v6-taste__actions" },
        el("span", { class: "v6-panel__note", text: "Local taste profile" }),
        actionButton("Refresh", "Refreshing...")
      )
    : el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Open library",
        onclick: () => showView("library"),
      });

  return el("section", { class: "v6-taste", "aria-labelledby": "v6-taste-title" },
    el("div", { class: "v6-section-head" },
      el("h2", { class: "v6-section-title", id: "v6-taste-title", text: "Your taste" }),
      actions
    ),
    el("div", { class: "v6-taste__panel" },
      summary ? el("p", { class: "v6-taste__summary", text: summary }) : null,
      groups.length ? el("div", { class: "v6-taste__groups" }, ...groups) : null
    )
  );
}

export function renderSmartHome(ctx) {
  const { state, el, loadSmartHome, runAsyncAction } = ctx;
  const home = state.smart.home;
  if (home.error) {
    return el("section", { class: "v6-rail-section v6-rail-section--smart" },
      el("div", { class: "v6-section-head" },
        el("h2", { class: "v6-section-title", text: "For you" }),
        typeof loadSmartHome === "function"
          ? el("button", {
              class: "v6-btn v6-btn--sm", type: "button", text: "Try again",
              onclick: async (e) => {
                const btn = e.currentTarget;
                const retry = async () => {
                  home.loaded = false;
                  home.error = "";
                  await loadSmartHome();
                };
                if (typeof runAsyncAction === "function") {
                  await runAsyncAction(btn, retry, { busyText: "Loading..." });
                } else {
                  await retry();
                }
              },
            })
          : null
      ),
      el("p", { class: "v6-panel__note", text: `Smart Engine could not load: ${home.error}` })
    );
  }
  const rails = (home.rails || []).map((rail) => renderSmartRail(ctx, rail)).filter(Boolean);
  if (rails.length) return el("div", { class: "v6-home-smart" }, ...rails);
  return home.loading
    ? el("p", { class: "v6-panel__empty", text: "Loading Smart Engine recommendations..." })
    : null;
}

function renderTop10Card(ctx, item, rank) {
  const { el, initials, discoveryBadgeNode, openDiscoverDetail } = ctx;
  const category = item.category || "general_movie";
  const decorated = { ...item, category };
  const open = () => openDiscoverDetail(item);
  return videoCard(decorated, {
    title: item.title || "Untitled",
    variant: "poster",
    fallbackText: item.title || "?",
    initials,
    cover: coverAttrs(coverUrlFrom(item, ["poster_url"])),
    badges: [
      el("span", { class: "v6-badge v6-badge--rank", text: `#${rank}` }),
      el("span", { class: "v6-badge", text: item.media_type === "tv" ? "TV series" : "Movie" }),
      discoveryBadgeNode(decorated),
    ],
    cardClass: "v6-card v6-card--top10",
    ariaLabel: `Top ${rank}: ${item.title || "title"}`,
    onOpen: open,
    guardTarget: true,
    bodyNodes: [
      subRow([
        item.year ? String(item.year) : "",
        Number(item.rating) > 0
          ? `★ ${Number(item.rating).toFixed(1)}`
          : (item.provider_name || "TMDb"),
      ]),
    ],
  });
}

function renderTop10Rail(ctx, section) {
  const { el } = ctx;
  const items = Array.isArray(section.items) ? section.items : [];
  if (!items.length) return null;
  return el("section", { class: "v6-rail-section v6-rail-section--top10" },
    el("div", { class: "v6-section-head" },
      el("h2", { class: "v6-section-title", text: section.title || "Top 10" }),
      el("span", { class: "v6-panel__note", text: section.note || "TMDb" })
    ),
    el("div", { class: "v6-rail" },
      ...items.map((item, index) => renderTop10Card(ctx, item, index + 1))
    )
  );
}

export function renderHomeTop10(ctx) {
  const { state, el, showView, loadHomeTop10, runAsyncAction } = ctx;
  const top = state.homeTop;
  if (top.error) {
    return el("section", { class: "v6-rail-section v6-rail-section--top10" },
      el("div", { class: "v6-section-head" },
        el("h2", { class: "v6-section-title", text: "Top 10 TMDb" }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Settings",
          onclick: () => showView("settings"),
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Try again",
          onclick: async (e) => {
            const btn = e.currentTarget;
            const retry = async () => {
              top.loaded = false;
              top.error = "";
              await loadHomeTop10();
            };
            if (typeof runAsyncAction === "function") {
              await runAsyncAction(btn, retry, { busyText: "Loading..." });
            } else {
              await retry();
            }
          },
        })
      ),
      el("p", { class: "v6-panel__note", text: `Top 10 could not load: ${top.error}` })
    );
  }
  if (!top.sections.length) {
    return top.loading
      ? el("p", { class: "v6-panel__empty", text: "Loading Top 10 TMDb..." })
      : null;
  }
  const rails = top.sections.map((section) => renderTop10Rail(ctx, section)).filter(Boolean);
  return rails.length ? el("div", { class: "v6-home-top10" }, ...rails) : null;
}
