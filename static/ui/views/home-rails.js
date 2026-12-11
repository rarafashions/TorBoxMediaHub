/* Home rail renderers.
 *
 * The controller still owns loading state and API calls, while this module
 * owns the DOM contract for smart rails, regular rails, and TMDb Top 10 rails.
 */

export function renderHomeRail(ctx, title, items, onMore) {
  const { el, mediaCard } = ctx;
  if (!Array.isArray(items) || !items.length) return null;
  return el("section", { class: "v6-rail-section" },
    el("div", { class: "v6-section-head" },
      el("h2", { class: "v6-section-title", text: title }),
      onMore
        ? el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Lihat semua", onclick: onMore })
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
      el("h2", { class: "v6-section-title", text: rail.title || "Untuk Anda" }),
      el("span", { class: "v6-panel__note", text: rail.note || "Smart Engine lokal" })
    ),
    el("div", { class: "v6-rail" }, ...items.map((item) => mediaCard(item)))
  );
}

export function renderSmartHome(ctx) {
  const { state, el } = ctx;
  const home = state.smart.home;
  if (home.error) {
    return el("p", {
      class: "v6-panel__note",
      text: `Smart Engine belum dapat dimuat: ${home.error}`,
    });
  }
  const rails = (home.rails || []).map((rail) => renderSmartRail(ctx, rail)).filter(Boolean);
  return rails.length ? el("div", { class: "v6-home-smart" }, ...rails) : null;
}

function renderTop10Card(ctx, item, rank) {
  const { el, initials, discoveryBadgeNode, openDiscoverDetail } = ctx;
  const media = el("div", { class: "v6-card__media" });
  const fallback = () => media.append(el("div", {
    class: "v6-card__fallback",
    text: initials(item.title || "?"),
  }));
  if (item.poster_url) {
    const img = el("img", {
      src: item.poster_url, alt: "", loading: "lazy", decoding: "async", referrerpolicy: "no-referrer",
    });
    img.addEventListener("error", () => { img.remove(); fallback(); });
    media.append(img);
  } else {
    fallback();
  }
  media.append(el("div", { class: "v6-card__badges" },
    el("span", { class: "v6-badge v6-badge--rank", text: `#${rank}` }),
    el("span", { class: "v6-badge", text: item.media_type === "tv" ? "Serial" : "Film" }),
    discoveryBadgeNode({ ...item, category: item.category || "general_movie" })
  ));

  const open = () => openDiscoverDetail(item);
  return el("article", {
    class: "v6-card v6-card--top10",
    tabindex: "0",
    role: "button",
    "aria-label": `Top ${rank}: ${item.title || "judul"}`,
    onclick: open,
    onkeydown: (event) => {
      if (event.target !== event.currentTarget) return;
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      open();
    },
  },
    media,
    el("div", { class: "v6-card__body" },
      el("h3", { class: "v6-card__title", text: item.title || "Tanpa judul" }),
      el("div", { class: "v6-card__sub" },
        el("span", { text: item.year ? String(item.year) : "" }),
        Number(item.rating) > 0
          ? el("span", { text: `★ ${Number(item.rating).toFixed(1)}` })
          : el("span", { text: item.provider_name || "TMDb" })
      )
    )
  );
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
  const { state, el, showView, loadHomeTop10 } = ctx;
  const top = state.homeTop;
  if (top.error) {
    return el("section", { class: "v6-rail-section v6-rail-section--top10" },
      el("div", { class: "v6-section-head" },
        el("h2", { class: "v6-section-title", text: "Top 10 TMDb" }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Pengaturan",
          onclick: () => showView("settings"),
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Coba lagi",
          onclick: () => {
            top.loaded = false;
            top.error = "";
            loadHomeTop10();
          },
        })
      ),
      el("p", { class: "v6-panel__note", text: `Top 10 belum dapat dimuat: ${top.error}` })
    );
  }
  if (!top.sections.length) {
    return top.loading
      ? el("p", { class: "v6-panel__empty", text: "Memuat Top 10 TMDb..." })
      : null;
  }
  const rails = top.sections.map((section) => renderTop10Rail(ctx, section)).filter(Boolean);
  return rails.length ? el("div", { class: "v6-home-top10" }, ...rails) : null;
}
