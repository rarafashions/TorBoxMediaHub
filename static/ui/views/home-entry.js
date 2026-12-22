/* Home view module owns home rendering contract and funnel composition. */
import { renderHomeHero } from "./home-hero.js";
import { renderHomeExplore } from "./home-library-components.js";
import { renderHomeRail, renderSmartHome, renderHomeTop10, renderTasteProfile, cancelHomeRequests } from "./home-rails.js";

export const HOME_VIEW = Object.freeze({ name: "home", fallback: "gui-v6.js", status: "native" });
export { renderHomeExplore, renderHomeHero, renderHomeRail, renderSmartHome, renderHomeTop10, renderTasteProfile, cancelHomeRequests };

export function renderHomeContent(host, ctx) {
  const {
    state, el, appendAll, render, skeletonGrid, emptyState,
    refreshBootstrap, loadHomeTop10, loadSmartHome, loadTasteProfile, runAsyncAction,
    posterUrl, truthyFlag, entryUpdated, entryStar, goLibrary, runTask,
  } = ctx;

  if (state.bootLoading && !state.items.length) {
    host.append(skeletonGrid(6, true));
    return null;
  }
  if (!state.items.length && state.bootError) {
    host.append(emptyState(
      "Catalog failed to load",
      state.bootError,
      [el("button", {
        class: "v6-btn v6-btn--primary", type: "button", text: "Try again",
        onclick: async (e) => {
          const btn = e.currentTarget;
          await runAsyncAction(btn, async () => {
            state.bootLoading = true;
            render();
            try {
              await refreshBootstrap(true);
            } finally {
              state.bootLoading = false;
              render();
            }
          }, { busyText: "Loading..." });
        },
      })]
    ));
    return null;
  }

  const heroDestroy = renderHomeHero(host, ctx);
  if (!state.homeTop.loaded && !state.homeTop.loading) loadHomeTop10();
  if (!state.smart.home.loaded && !state.smart.home.loading) loadSmartHome();

  const featured = state.items.find((x) => !truthyFlag(x.is_watched) && posterUrl(x)) || state.items[0];
  if (!featured) {
    host.append(emptyState(
      "The catalog is empty",
      "Sync TorBox Cloud or scan a local folder to start building your catalog.",
      [
        el("button", { class: "v6-btn v6-btn--primary", type: "button", text: "Sync Cloud", onclick: () => runTask("sync") }),
        el("button", { class: "v6-btn", type: "button", text: "Scan local", onclick: () => runTask("scan") }),
      ]
    ));
    appendAll(host, renderHomeTop10(ctx));
    return heroDestroy;
  }

  const recent = state.items.slice().sort((a, b) => entryUpdated(b).localeCompare(entryUpdated(a)));

  // Continue watching — the most actionable rail, right under the hero.
  const resume = recent
    .filter((x) => Number(x.watch_position_sec || 0) > 5 && !truthyFlag(x.is_watched))
    .slice(0, 14);
  appendAll(host, renderHomeRail(ctx, "Continue watching", resume, () => goLibrary({ sort: "progress" })));

  // Local taste profile — the visible reason behind the For You rails.
  if (!state.taste.loaded && !state.taste.loading) loadTasteProfile();
  appendAll(host, renderTasteProfile(ctx));

  // Smart personal rails.
  appendAll(host, renderSmartHome(ctx));

  // Newly added.
  appendAll(host, renderHomeRail(ctx, "Newly added", recent.slice(0, 14), () => goLibrary({ sort: "newest" })));

  // Highest rated — only when ratings exist.
  const rated = state.items
    .filter((x) => entryStar(x) > 0)
    .sort((a, b) => entryStar(b) - entryStar(a))
    .slice(0, 14);
  appendAll(host, renderHomeRail(ctx, "Highest rated", rated, () => goLibrary({ sort: "rating" })));

  // One compact category hub; the full catalogue remains in the Catalog tab.
  appendAll(host, renderHomeExplore(ctx));

  // Top 10 TMDb — discovery content closes the page.
  appendAll(host, renderHomeTop10(ctx));
  return heroDestroy;
}

export function renderHomeView(host, ctx) {
  if (!ctx || typeof ctx.renderHome !== "function") {
    throw new Error("Home view context missing renderHome");
  }
  return ctx.renderHome(host);
}
