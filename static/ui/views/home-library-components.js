/* Shared Home and Library view fragments.
 *
 * These fragments are intentionally dependency-injected. They can move out of
 * gui-v6.js without importing controller state or creating a second state
 * store.
 */

import { ICON } from "../core/dom.js";

// Suggestion order for the Library person filters: the names carried by the
// most titles lead, because long cast lists (JAV, Indonesian adult) repeat the
// same people across dozens of rows and the alphabetical head of that list is
// mostly noise. Ties and entries without a count keep locale order so the list
// stays deterministic. Node behaviour tests cover ranking, shape handling,
// trimming, and case-insensitive dedupe.
function rankPeople(people) {
  return [...people.values()]
    .sort((a, b) => (b.count - a.count) || a.name.localeCompare(b.name));
}

// Pure suggestion rules for the Library person filters: TMDb cast objects and
// legacy plain-name rows merge into one name list with a per-title count, and a
// category view only suggests people who appear in it. A person is counted once
// per row even when cast_json and actresses_json both carry them, matching the
// server facet counts.
export function libraryPeopleEntries(items, key, category) {
  const people = new Map();
  const push = (raw, rowSeen) => {
    const name = String(raw == null ? "" : raw).trim();
    const lower = name.toLowerCase();
    if (!name || name.length > 120 || rowSeen.has(lower)) return;
    rowSeen.add(lower);
    const entry = people.get(lower);
    if (entry) entry.count += 1;
    else people.set(lower, { name, count: 1 });
  };
  const pushCast = (item, rowSeen) => {
    for (const source of [item.cast, item.actresses]) {
      for (const entry of Array.isArray(source) ? source : []) {
        const name = typeof entry === "string"
          ? entry
          : (entry && typeof entry === "object" ? entry.name : "");
        push(name, rowSeen);
      }
    }
  };
  for (const item of Array.isArray(items) ? items : []) {
    if (!item || typeof item !== "object") continue;
    if (category && category !== "all" && item.content_category !== category) continue;
    const rowSeen = new Set();
    if (key === "director") push(item.director, rowSeen);
    else pushCast(item, rowSeen);
  }
  return rankPeople(people);
}

// The name-only view stays the stable contract for callers and tests.
export function libraryPeopleNames(items, key, category) {
  return libraryPeopleEntries(items, key, category).map((entry) => entry.name);
}

// Server facets carry `{name, count}` entries; accept plain strings too so a
// cached or mocked payload cannot break the datalist. Duplicate spellings keep
// the highest count, and invalid/negative counts rank as zero.
export function peopleFacetEntries(people, key) {
  const entries = people && Array.isArray(people[key]) ? people[key] : [];
  const ranked = new Map();
  for (const entry of entries) {
    const raw = typeof entry === "string"
      ? entry
      : (entry && typeof entry === "object" ? entry.name : "");
    const name = String(raw == null ? "" : raw).trim();
    const lower = name.toLowerCase();
    if (!name || name.length > 120) continue;
    const rawCount = entry && typeof entry === "object" ? Number(entry.count) : 0;
    const count = Number.isFinite(rawCount) && rawCount > 0 ? rawCount : 0;
    const seen = ranked.get(lower);
    if (seen) seen.count = Math.max(seen.count, count);
    else ranked.set(lower, { name, count });
  }
  return rankPeople(ranked);
}

export function peopleFacetNames(people, key) {
  return peopleFacetEntries(people, key).map((entry) => entry.name);
}

// Datalist labels surface the title count before the user commits to a name, so
// a person carried by a dozen titles reads differently from a one-off. Single
// titles stay plain: most of the catalog is one-title people, and "(1)" on
// hundreds of options is noise rather than a useful signal.
export function peopleOptionLabel(entry) {
  const name = String(entry && entry.name != null ? entry.name : "").trim();
  const count = Number(entry && entry.count);
  return Number.isFinite(count) && count > 1 ? `${name} (${count})` : name;
}

// A capped facet list can drop the name the filter is currently set to (a
// one-off director or guest actor in a large category), so the active value is
// appended to keep the datalist aligned with the input. It carries no count and
// therefore sits after the ranked suggestions.
export function withActivePerson(entries, active) {
  const list = Array.isArray(entries) ? entries : [];
  const name = String(active == null ? "" : active).trim();
  if (!name || name.length > 120) return list;
  const lower = name.toLowerCase();
  if (list.some((entry) => String((entry && entry.name) || "").toLowerCase() === lower)) {
    return list;
  }
  return [...list, { name, count: 0 }];
}

// Fetches are keyed by category + catalog total; a shared module map keeps a
// repaint from firing a second request while the first one is still in flight.
// The server keeps at most PEOPLE_FACET_LIMIT names per list, choosing the most
// frequent first, so categories with hundreds of one-off cast stay light.
const PEOPLE_FACET_LIMIT = 100;
const PEOPLE_FACET_REQUESTS = new Map();

export function renderHomeExplore(ctx) {
  const {
    state, el, catalogTotals, catalogCategoryCounts, CAT_LABELS,
    numberLabel, pct, goLibrary, showView,
  } = ctx;
  const totals = catalogTotals();
  const statChip = (value, label, note, onclick) => el("button", {
    class: "v6-chip v6-chip--stat", type: "button", onclick,
    "aria-label": `${label}: ${value}${note ? `, ${note}` : ""}`,
  },
    el("span", { class: "v6-chip__value", text: String(value) }),
    el("span", { class: "v6-chip__meta" },
      el("span", { class: "v6-chip__label", text: label }),
      note ? el("span", { class: "v6-chip__note", text: note }) : null
    )
  );
  const catOrder = ["general_movie", "tv_show", "anime", "donghua", "jav", "indo", "indo_movie", "english_adult", "uncategorized"];
  const catCounts = catalogCategoryCounts();
  const cats = catOrder.map((cat) => ({ cat, count: catCounts[cat] || 0 })).filter((c) => c.count > 0);
  const catTile = ({ cat, count }) => el("button", {
    class: "v6-cat-card", type: "button", onclick: () => goLibrary({ cat }),
    "aria-label": `${CAT_LABELS[cat] || cat}, ${numberLabel(count)} items`,
  },
    el("span", { class: "v6-cat-card__label", text: CAT_LABELS[cat] || cat }),
    el("span", { class: "v6-cat-card__right" },
      el("span", { class: "v6-cat-card__count", text: numberLabel(count) }),
      el("span", { class: "v6-cat-card__arrow", "aria-hidden": "true", text: "→" })
    )
  );
  return el("section", { class: "v6-home-explore" },
    el("div", { class: "v6-section-head" },
      el("h2", { class: "v6-section-title", text: "Explore your catalog" }),
      el("span", { class: "v6-panel__note", text: "Pick a category to open pre-filtered results." })
    ),
    el("div", { class: "v6-home-statstrip" },
      statChip(numberLabel(totals.total), "Total items", `${numberLabel(totals.cloud)} cloud · ${numberLabel(totals.local)} local`, () => showView("stats")),
      statChip(numberLabel(totals.watched), "Watched", `${numberLabel(totals.total - totals.watched)} unwatched`, () => goLibrary({ filters: { watched: "watched" } })),
      statChip(numberLabel(totals.hasSub), "With subtitles", `${Math.round(pct(totals.hasSub, Math.max(1, totals.total)))}% of catalog`, () => goLibrary({ filters: { sub: "has" } })),
      statChip(numberLabel(state.playlists.length), "Playlists", "Manage & play", () => showView("playlists"))
    ),
    cats.length ? el("div", { class: "v6-home-catgrid" }, ...cats.map(catTile)) : null
  );
}

export function renderLibraryFilters(ctx) {
  const { state, el, filterField, selectInput, render, api } = ctx;
  const f = state.library.filters;
  const update = (patch) => {
    Object.assign(f, patch);
    state.page = 1;
    state.library.selection.clear();
    render();
  };
  const selectedGenre = String(f.genre || "").trim();
  const genreNames = [];
  const seenGenre = new Set();
  for (const item of state.items) {
    const genres = Array.isArray(item.genres) ? item.genres : [];
    for (const raw of genres) {
      const name = String(raw || "").trim();
      const key = name.toLowerCase();
      if (!name || seenGenre.has(key)) continue;
      seenGenre.add(key);
      genreNames.push(name);
    }
  }
  genreNames.sort((a, b) => a.localeCompare(b));
  // Keep a deep-linked genre visible even while the remaining catalog pages
  // are still being fetched for the filter.
  if (selectedGenre && !seenGenre.has(selectedGenre.toLowerCase())) {
    genreNames.unshift(selectedGenre);
  }
  const genreOptions = [["", "All genres"], ...genreNames.map((name) => [name, name])];

  // Director and cast have too many distinct names for a select, so they stay
  // free text with a native datalist of catalog names: typing only updates
  // state so a re-render cannot steal focus mid-word, and Enter or leaving the
  // field applies the filter. Suggestions come from /api/media/facets (one
  // cheap request per category, capped to the most frequent names) so the whole
  // catalog is covered without paging every row into the browser; loaded rows
  // are only the first-paint fallback. Names are ranked by title count and
  // repeating people carry that count in the option label, so the dropdown
  // shows popularity before a pick.
  const cacheTotal = Number(state.catalogTotal) || 0;
  if (!state.library.peopleFacets || state.library.peopleFacetTotal !== cacheTotal) {
    state.library.peopleFacets = {};
    state.library.peopleFacetTotal = cacheTotal;
  }
  const peopleCache = state.library.peopleFacets;
  const facetKey = state.cat || "all";
  const cachedPeople = () => peopleCache[facetKey] || null;
  const peopleOptions = (key) => {
    const facet = cachedPeople();
    const entries = facet
      ? peopleFacetEntries(facet, key)
      : libraryPeopleEntries(state.items, key, state.cat);
    return withActivePerson(entries, f[key]);
  };
  const peopleLists = {
    director: el("datalist", { id: "v6-director-options" }),
    cast: el("datalist", { id: "v6-cast-options" }),
  };
  const fillPeopleList = (list, key) => {
    if (!list) return;
    list.replaceChildren(...peopleOptions(key).map((entry) => el("option", {
      value: entry.name,
      label: peopleOptionLabel(entry),
    })));
  };
  const fillPeopleLists = () => {
    for (const key of Object.keys(peopleLists)) fillPeopleList(peopleLists[key], key);
  };
  // The fetch can finish after a filter edit re-rendered the panel, so refresh
  // whichever datalists are live now instead of the detached ones.
  const refreshPeopleLists = () => {
    fillPeopleList(document.getElementById("v6-director-options"), "director");
    fillPeopleList(document.getElementById("v6-cast-options"), "cast");
  };
  fillPeopleLists();

  const place = `${facetKey}|${cacheTotal}`;
  if (!cachedPeople() && typeof api === "function" && !PEOPLE_FACET_REQUESTS.has(place)) {
    const query = new URLSearchParams({
      people: "1",
      limit: String(PEOPLE_FACET_LIMIT),
    });
    if (facetKey !== "all") query.set("category", facetKey);
    const request = api(`/api/media/facets?${query.toString()}`)
      .then((data) => {
        const people = data && data.people;
        if (!people || typeof people !== "object") return;
        if (state.library.peopleFacets !== peopleCache) return;
        peopleCache[facetKey] = {
          director: Array.isArray(people.director) ? people.director : [],
          cast: Array.isArray(people.cast) ? people.cast : [],
        };
        if (state.view === "library" && state.cat === facetKey) refreshPeopleLists();
      })
      .catch(() => {})
      .finally(() => { PEOPLE_FACET_REQUESTS.delete(place); });
    PEOPLE_FACET_REQUESTS.set(place, request);
  }

  const textFilter = (key, label, placeholder) => filterField(label, el("input", {
    class: "v6-input",
    type: "search",
    placeholder,
    "aria-label": placeholder,
    list: `v6-${key}-options`,
    autocomplete: "off",
    value: f[key] || "",
    oninput: (e) => { f[key] = e.target.value; },
    onchange: (e) => update({ [key]: e.target.value }),
    onkeydown: (e) => {
      if (e.key !== "Enter") return;
      e.preventDefault();
      update({ [key]: e.currentTarget.value });
    },
  }));

  const panel = el("div", { class: "v6-filters", id: "v6-library-filters" },
    filterField("Category", selectInput(Object.entries(ctx.CAT_LABELS), state.cat, (v) => {
      state.cat = v;
      update({});
    }, "Filter category")),
    filterField("Sort", selectInput([
      ["newest", "Newest"], ["oldest", "Oldest"], ["title", "Title A-Z"],
      ["rating", "Star rating"], ["rated", "Metadata rating"], ["runtime", "Longest duration"],
      ["year", "Year"], ["size", "Largest size"], ["progress", "Watch progress"],
    ], state.library.sort, (v) => { state.library.sort = v; state.page = 1; render(); }, "Sort catalog")),
    filterField("Source", selectInput([["all", "All sources"], ["cloud", "TorBox Cloud"], ["local", "Local"]], f.source, (v) => update({ source: v }), "Filter source")),
    filterField("Quality", selectInput([["all", "All qualities"], ["2160", "4K / 2160p"], ["1440", "1440p"], ["1080", "1080p"], ["720", "720p"], ["sd", "SD (≤576p)"], ["unknown", "No info"]], f.quality, (v) => update({ quality: v }), "Filter quality")),
    filterField("Watch status", selectInput([["all", "All"], ["unwatched", "Unwatched"], ["watched", "Watched"]], f.watched, (v) => update({ watched: v }), "Filter watch status")),
    filterField("Subtitles", selectInput([["all", "All"], ["has", "Has subtitles"], ["none", "No subtitles"]], f.sub, (v) => update({ sub: v }), "Filter subtitles")),
    filterField("Subtitle quality", selectInput([["all", "All"], ["healthy", "Healthy"], ["warning", "Needs check"], ["invalid", "Broken"], ["not_applicable", "Embedded"], ["not_available", "Not audited"]], f.subq, (v) => update({ subq: v }), "Filter subtitle quality")),
    filterField("Metadata", selectInput([["all", "All"], ["has", "Present"], ["none", "Missing"]], f.meta, (v) => update({ meta: v }), "Filter metadata")),
    filterField("Cover", selectInput([["all", "All"], ["has", "Has cover"], ["missing", "No cover"]], f.poster, (v) => update({ poster: v }), "Filter cover")),
    filterField("Classification", selectInput([["all", "All"], ["attention", "Needs attention"], ["classified", "Classified"], ["needs_review", "Needs review"], ["manual", "Manual"], ["pending", "Not recorded"]], f.review, (v) => update({ review: v }), "Filter classification")),
    filterField("Playlist", selectInput([["all", "All items"], ["unassigned", "Not in a playlist"], ["assigned", "In a playlist"]], f.scope, (v) => update({ scope: v }), "Filter playlist")),
    filterField("Genre", selectInput(genreOptions, f.genre || "", (v) => update({ genre: v }), "Filter genre")),
    textFilter("director", "Director", "Any director"),
    textFilter("cast", "Cast", "Any cast")
  );
  // A datalist is never painted, so it can sit beside the fields without
  // touching the filter grid layout.
  panel.append(peopleLists.director, peopleLists.cast);

  const primary = el("div", {class:"film-primary"});
  for (const selector of ["Filter category","Sort catalog","Filter source","Filter watch status"]) {
    primary.append(panel.querySelector('[aria-label="'+selector+'"]').closest("label"));
  }
  if (typeof state.library.filtersOpen !== "boolean") {
    state.library.filtersOpen = Object.entries(f).some(([key, value]) => !["source", "watched"].includes(key) && Boolean(value) && value !== "all");
  }
  const activeCount = Number(state.cat !== "all") + Number(state.library.sort !== "newest") + Object.values(f).filter((v) => v && v !== "all").length;

  // Toggling in place keeps keyboard focus; the flag survives a re-render.
  const toggle = el("button", {
    class: "v6-btn v6-btn--sm v6-filters-toggle" + (state.library.filtersOpen ? " is-open" : ""),
    type: "button",
    "aria-expanded": state.library.filtersOpen ? "true" : "false",
    "aria-controls": "v6-library-filters",
    onclick: (event) => {
      const btn = event.currentTarget;
      const wrap = btn.closest(".v6-filters-wrap");
      if (!wrap) return;
      const open = wrap.classList.contains("is-collapsed");
      state.library.filtersOpen = open;
      wrap.classList.toggle("is-collapsed", !open);
      btn.classList.toggle("is-open", open);
      btn.setAttribute("aria-expanded", open ? "true" : "false");
    },
  },
    el("span", { class: "v6-filters-icon", html: ICON.filter }),
    el("span", { text: "More filters" }),
    activeCount
      ? el("span", {
        class: "v6-filters-count", text: String(activeCount),
        "aria-label": `${activeCount} active filters`,
      })
      : null,
    el("span", { class: "v6-filters-chevron", html: ICON.chevD })
  );

  return el("div", {
    class: "v6-filters-wrap film-filters" + (state.library.filtersOpen ? "" : " is-collapsed"),
  }, primary, el("div", { class: "v6-filters-head" }, toggle,
    el("button", {class:"v6-btn v6-btn--sm tmh-reset", type:"button", text:"Reset", title:"Reset filters and sorting",
      onclick: () => {
        state.cat = "all";
        state.library.sort = "newest";
        update(Object.fromEntries(Object.keys(f).map(key => [key, "all"])));
      }
    })), panel);
}
