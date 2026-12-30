/* Home rail renderers.
 *
 * The controller still owns loading state and API calls, while this module
 * owns the DOM contract for smart rails, regular rails, and TMDb Top 10 rails.
 */

import { coverAttrs, coverUrlFrom } from "../core/cover.js";
import { subRow, videoCard } from "../core/video-card.js";
import { collapseSeriesRows } from "../core/series-groups.js";
import {
  tasteActionButton, tasteChipsNode, tasteFactsNode, tasteLibraryLink,
} from "./taste-panel.js";

function attachRailNav(ctx, head, rail, label) {
  const { el, observer } = ctx;
  const arrow = (direction) => el("button", {
    type: "button",
    class: "watch-arrow",
    "aria-label": `${direction < 0 ? "Previous" : "Next"} · ${label}`,
    text: direction < 0 ? "‹" : "›",
    onclick: () => rail.scrollBy({
      left: direction * rail.clientWidth * 0.93,
      behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
    }),
  });
  const prev = arrow(-1);
  const next = arrow(1);
  head.append(prev, next);
  const sync = () => {
    const end = rail.scrollWidth - rail.clientWidth;
    prev.hidden = next.hidden = end <= 2;
    prev.disabled = rail.scrollLeft < 2;
    next.disabled = rail.scrollLeft >= end - 2;
  };
  rail.addEventListener("scroll", sync, { passive: true });
  if (ctx.observer) {
    ctx.observer.observe(rail);
  } else if (typeof ResizeObserver === "function") {
    const ro = new ResizeObserver(() => {
      if (!rail.isConnected) {
        ro.disconnect();
        return;
      }
      sync();
    });
    ro.observe(rail);
  }
  rail._sync = sync;
  requestAnimationFrame(sync);
}

export function renderHomeRail(ctx, title, items, onMore) {
  const { el, mediaCard } = ctx;
  const grouped = collapseSeriesRows(items, ctx.state && ctx.state.items, ctx.posterUrl);
  if (!Array.isArray(grouped) || !grouped.length) return null;
  const resume = title === "Continue watching";
  function renderCard(item) {
    const card = mediaCard(item);
    if (resume) {
      const remaining = Number(item.watch_duration_sec) - Number(item.watch_position_sec);
      if (Number.isFinite(remaining) && remaining > 0) {
        card.querySelector(".v6-card__media")?.append(el("span", {
          class: "tmh-remaining", text: Math.ceil(remaining / 60) + " min left",
        }));
      }
    }
    return card;
  }
  const head = el("div", { class: "v6-section-head" },
    el("h2", { class: "v6-section-title", text: title }),
    onMore
      ? el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "See all", onclick: onMore })
      : null
  );
  const rail = el("div", { class: "v6-rail" }, ...grouped.map(renderCard));
  attachRailNav(ctx, head, rail, title);
  return el("section", { class: "v6-rail-section" + (resume ? " tmh-resume" : "") }, head, rail);
}

function renderSmartRail(ctx, rail) {
  const { el, mediaCard } = ctx;
  const rawItems = Array.isArray(rail && rail.items) ? rail.items : [];
  const items = collapseSeriesRows(rawItems, ctx.state && ctx.state.items, ctx.posterUrl);
  if (!items.length) return null;
  const title = rail.title || "For you";
  const head = el("div", { class: "v6-section-head" },
    el("h2", { class: "v6-section-title", text: title }),
    el("span", { class: "v6-panel__note", text: rail.note || "Local Smart Engine" })
  );
  const track = el("div", { class: "v6-rail" }, ...items.map((item) => mediaCard(item)));
  attachRailNav(ctx, head, track, title);
  return el("section", { class: "v6-rail-section v6-rail-section--smart" }, head, track);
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

export function renderTasteProfile(ctx) {
  const { state, el, goLibrary, showView } = ctx;
  const taste = state && state.taste;
  if (!taste) return null;

  const actionButton = (label, busyText) => tasteActionButton(ctx, label, busyText);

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
  const showGenre = (entry) => tasteLibraryLink(goLibrary, "genre", entry);
  const showCategory = (entry) => tasteLibraryLink(goLibrary, "category", entry);
  const showDirector = (entry) => tasteLibraryLink(goLibrary, "director", entry);
  const showCast = (entry) => tasteLibraryLink(goLibrary, "cast", entry);
  const groups = [
    tasteChipsNode(ctx, "Top genres", profile.top_genres, {
      getName: (entry) => entry.name,
      onSelect: showGenre,
      limit: 5,
    }),
    tasteChipsNode(ctx, "Top directors", profile.top_directors, {
      getName: (entry) => entry.name,
      onSelect: showDirector,
      limit: 5,
    }),
    tasteChipsNode(ctx, "Top cast", profile.top_cast, {
      getName: (entry) => entry.name,
      onSelect: showCast,
      limit: 5,
    }),
    tasteChipsNode(ctx, "Favorite categories", profile.favorite_categories, {
      getName: (entry) => entry.label || entry.id,
      onSelect: showCategory,
      limit: 5,
    }),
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
      hasBasis ? tasteFactsNode(ctx, profile) : null,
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
  const open = () => {
    const match=ctx.discoveryGlobalLibraryMatch(decorated);
    const owned=ctx.state.items.find(x=>Number(x.id)===Number(match.media_id));
    if(owned && item.media_type!=="tv" && !ctx.HOVER_REVEAL_CATEGORIES.has(owned.content_category) && !ctx.truthyFlag(owned.is_adult)){
      ctx.openMediaDetail(owned);
    } else openDiscoverDetail(item);
  };
  return videoCard(decorated, {
    title: item.title || "Untitled",
    variant: "poster",
    fallbackText: item.title || "?",
    initials,
    cover: coverAttrs(coverUrlFrom(item, ["poster_url"])),
    badges: el("div", { class: "v6-card__badges v6-card__badges--split" },
      el("div", { class: "v6-card__badges-group" },
        el("span", { class: "v6-badge v6-badge--rank", text: `#${rank}` }),
        el("span", { class: "v6-badge", text: item.media_type === "tv" ? "TV series" : "Movie" }),
      ),
      discoveryBadgeNode(decorated, { iconOnly: true, hideNot: false }),
    ),
    cardClass: "v6-card v6-card--top10",
    ariaLabel: `Top ${rank}: ${item.title || "title"}`,
    onOpen: open,
    guardTarget: true,
    bodyNodes: [
      subRow([
        item.year ? String(item.year) : "",
        Number(item.rating) > 0
          ? `★ ${Number(item.rating).toFixed(1)}`
          : (item.provider_name || item.source_name || "Reference"),
      ]),
    ],
  });
}

function renderTop10Rail(ctx, section) {
  const { el } = ctx;
  const items = Array.isArray(section.items) ? section.items : [];
  const title = section.title || "Top 10";
  const head = el("div", { class: "v6-section-head" },
    el("h2", { class: "v6-section-title", text: title }),
    el("span", { class: "v6-panel__note", text: section.note || "Reference source" })
  );
  if (!items.length) return el("section", { class: "v6-rail-section v6-rail-section--top10" }, head);
  const rail = el("div", { class: "v6-rail" },
    ...items.map((item, index) => renderTop10Card(ctx, item, index + 1))
  );
  attachRailNav(ctx, head, rail, title);
  return el("section", { class: "v6-rail-section v6-rail-section--top10" }, head, rail);
}

export function renderHomeTop10(ctx) {
  const { state, el, showView, loadHomeTop10, runAsyncAction } = ctx;
  const top = state.homeTop;
  if (top.error || !top.sections.length) return null;
  const rails = top.sections.map((section) => renderTop10Rail(ctx, section)).filter(Boolean);
  return rails.length ? el("div", { class: "v6-home-top10" }, ...rails) : null;
}
