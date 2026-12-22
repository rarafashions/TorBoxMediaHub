/* Shared taste-profile fragments for Home and Library Intelligence.
 *
 * The controller owns the request and state; these builders only turn one
 * payload into the compact Home strip and the fuller Intelligence panel.
 */

export function tasteRuntimeLabel(seconds) {
  const total = Math.round(Number(seconds) || 0);
  if (total <= 0) return "";
  const minutes = Math.round(total / 60);
  if (minutes <= 0) return "";
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (hours > 0 && rest > 0) return `${hours}h ${rest}m`;
  if (hours > 0) return `${hours}h`;
  return `${rest}m`;
}

function countLabel(ctx, value) {
  if (ctx && typeof ctx.numberLabel === "function") return ctx.numberLabel(value);
  return String(value);
}

// One taste chip opens one Library slice. Genre, director, and cast are
// mutually exclusive deep links, so each jump clears the other identity
// filters and a stale previous click never hides the new result.
export function tasteLibraryLink(goLibrary, kind, entry) {
  if (typeof goLibrary !== "function" || !entry) return;
  if (kind === "category") {
    goLibrary({ cat: entry.id, filters: { genre: "", director: "", cast: "" } });
    return;
  }
  const name = String(entry.name || "").trim();
  if (!name) return;
  if (kind === "genre") {
    goLibrary({ cat: "all", filters: { genre: name, director: "", cast: "" } });
  } else if (kind === "director") {
    goLibrary({ cat: "all", filters: { genre: "", director: name, cast: "" } });
  } else if (kind === "cast") {
    goLibrary({ cat: "all", filters: { genre: "", cast: name, director: "" } });
  }
}

// Basis counts and averages come straight from the endpoint, so the panel
// never re-derives a number the recommendation engine already computed.
export function tasteFactsNode(ctx, profile) {
  const { el } = ctx;
  const basis = (profile && profile.basis) || {};
  const facts = [];
  const add = (value, label) => {
    if (value !== "" && value !== null && value !== undefined) {
      facts.push({ value: String(value), label });
    }
  };
  if (Number(basis.titles) > 0) add(countLabel(ctx, basis.titles), "titles");
  if (Number(basis.watched) > 0) add(countLabel(ctx, basis.watched), "watched");
  if (Number(basis.high_rated) > 0) add(countLabel(ctx, basis.high_rated), "high rated");
  const average = Number(profile && profile.avg_rating) || 0;
  if (average > 0) add(average.toFixed(1), "average rating");
  const runtime = tasteRuntimeLabel(profile && profile.typical_runtime_sec);
  if (runtime) add(runtime, "typical runtime");
  if (!facts.length) return null;
  return el("div", { class: "v6-taste__facts" },
    ...facts.map((fact) => el("span", { class: "v6-taste__fact" },
      el("strong", { text: fact.value }),
      el("span", { text: fact.label })
    ))
  );
}

export function tasteChipsNode(ctx, label, entries, options) {
  const { el } = ctx;
  const opts = options || {};
  const getName = typeof opts.getName === "function" ? opts.getName : (entry) => entry && entry.name;
  const limit = Number.isFinite(opts.limit) ? Number(opts.limit) : 5;
  const onSelect = typeof opts.onSelect === "function" ? opts.onSelect : null;
  const list = (Array.isArray(entries) ? entries : [])
    .filter((entry) => entry && String(getName(entry) || "").trim())
    .slice(0, limit);
  if (!list.length) return null;
  return el("div", { class: "v6-taste__group" },
    el("span", { class: "v6-taste__label", text: label }),
    el("div", { class: "v6-taste__chips" },
      ...list.map((entry) => {
        const name = String(getName(entry));
        const children = [
          el("span", { class: "v6-taste__chip-name", text: name }),
          el("span", { class: "v6-taste__chip-count", text: countLabel(ctx, entry.count) }),
        ];
        if (!onSelect) return el("span", { class: "v6-taste__chip" }, ...children);
        return el("button", {
          class: "v6-taste__chip v6-taste__chip--link",
          type: "button",
          title: `Show ${name} in Library`,
          "aria-label": `Show ${name} in Library`,
          onclick: () => onSelect(entry),
        }, ...children);
      })
    )
  );
}

export function tasteBarsNode(ctx, label, entries, options) {
  const { el } = ctx;
  const opts = options || {};
  const getName = typeof opts.getName === "function"
    ? opts.getName
    : (entry) => entry && (entry.label || entry.name);
  const onSelect = typeof opts.onSelect === "function" ? opts.onSelect : null;
  const list = (Array.isArray(entries) ? entries : [])
    .filter((entry) => entry && String(getName(entry) || "").trim() && Number(entry.count) > 0);
  if (!list.length) return null;
  const max = Math.max(...list.map((entry) => Number(entry.count) || 0));
  const rows = list.map((entry) => {
    const name = String(getName(entry));
    const count = Number(entry.count) || 0;
    const width = max > 0 ? Math.max(4, Math.round(count / max * 100)) : 0;
    const children = [
      el("span", { class: "v6-taste__bar-head" },
        el("span", { class: "v6-taste__bar-label", text: name }),
        el("span", { class: "v6-taste__bar-count", text: countLabel(ctx, count) })
      ),
      el("span", { class: "v6-taste__bar-track", "aria-hidden": "true" },
        el("span", { class: "v6-taste__bar-fill", style: `width:${width}%` })
      ),
    ];
    if (!onSelect) return el("div", { class: "v6-taste__bar" }, ...children);
    return el("button", {
      class: "v6-taste__bar v6-taste__bar--link",
      type: "button",
      title: `Show ${name} in Library`,
      "aria-label": `Show ${name} in Library`,
      onclick: () => onSelect(entry),
    }, ...children);
  });
  return el("div", { class: "v6-taste__group" },
    el("span", { class: "v6-taste__label", text: label }),
    el("div", { class: "v6-taste__bars" }, ...rows)
  );
}

export function tasteActionButton(ctx, label, busyText) {
  const { el, loadTasteProfile, runAsyncAction } = ctx;
  return el("button", {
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
}
