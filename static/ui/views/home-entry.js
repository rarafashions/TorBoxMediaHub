/* Home view module owns home rendering contract and funnel composition. */
import { renderHomeHero } from "./home-hero.js";
import { renderHomeExplore } from "./home-library-components.js";
import { renderHomeRail, renderSmartHome, renderHomeTop10, cancelHomeRequests } from "./home-rails.js";

export const HOME_VIEW = Object.freeze({ name: "home", fallback: "gui-v6.js", status: "native" });
export { renderHomeExplore, renderHomeHero, renderHomeRail, renderSmartHome, renderHomeTop10, cancelHomeRequests };

export function renderHomeContent(host, ctx) {
  const {
    state, el, appendAll, render, skeletonGrid, emptyState,
    refreshBootstrap, loadHomeTop10, loadSmartHome, runAsyncAction,
    posterUrl, truthyFlag, entryUpdated, entryStar, goLibrary, runTask,
  } = ctx;

  if (state.bootLoading && !state.items.length) {
    host.append(skeletonGrid(6, true));
    return null;
  }
  if (!state.items.length && state.bootError) {
    host.append(emptyState(
      "Katalog gagal dimuat",
      state.bootError,
      [el("button", {
        class: "v6-btn v6-btn--primary", type: "button", text: "Coba lagi",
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
          }, { busyText: "Memuat..." });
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
      "Katalog masih kosong",
      "Sinkronkan TorBox Cloud atau pindai folder lokal untuk mulai membangun katalog.",
      [
        el("button", { class: "v6-btn v6-btn--primary", type: "button", text: "Sinkronkan Cloud", onclick: () => runTask("sync") }),
        el("button", { class: "v6-btn", type: "button", text: "Pindai Lokal", onclick: () => runTask("scan") }),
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
  appendAll(host, renderHomeRail(ctx, "Lanjutkan Menonton", resume, () => goLibrary({ sort: "progress" })));

  // Smart personal rails.
  appendAll(host, renderSmartHome(ctx));

  // Newly added.
  appendAll(host, renderHomeRail(ctx, "Baru Ditambahkan", recent.slice(0, 14), () => goLibrary({ sort: "newest" })));

  // Highest rated — only when ratings exist.
  const rated = state.items
    .filter((x) => entryStar(x) > 0)
    .sort((a, b) => entryStar(b) - entryStar(a))
    .slice(0, 14);
  appendAll(host, renderHomeRail(ctx, "Rating Tertinggi", rated, () => goLibrary({ sort: "rating" })));

  // One compact category hub; the full catalogue remains in the Katalog tab.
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
