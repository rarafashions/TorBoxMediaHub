/* TorBox Media Hub - module: views/home.js (dipisah dari home.js) */
import { buildRail, quickTile, statTile } from "../components/card.js";
import { computedCounts, entryCategory, entryStar, entryTitle, entryUpdated, entryWatched, groupSeries, isEpisodeItem, mixedEntries, posterUrl } from "../core/catalog.js";
import { CATEGORY_ORDER } from "../core/constants.js";
import { ICON, el } from "../core/dom.js";
import { catLabel, numberLabel, pct, runtimeLabel } from "../core/format.js";
import { playItem } from "../core/playback.js";
import { goLibrary, renderEmptyCatalog, setView } from "../core/router.js";
import { state } from "../core/state.js";
import { openDetail, openSeries } from "./detail.js";
/* -------------------------------- Home -------------------------------- */

  function pickHero(entries) {
    const withPoster = entries.filter((entry) => {
      const item = entry.kind === "series" ? entry.posterItem : entry;
      return Boolean(item && item.has_poster);
    });
    const pool = withPoster.length ? withPoster : entries.slice();
    if (!pool.length) return null;
    return pool.slice().sort((a, b) => {
      const sa = entryStar(a) * 2 + Number(a.rating || 0);
      const sb = entryStar(b) * 2 + Number(b.rating || 0);
      if (sb !== sa) return sb - sa;
      return entryUpdated(b).localeCompare(entryUpdated(a));
    })[0];
  }

function renderBillboard(entry) {
    const isSeries = entry.kind === "series";
    const item = isSeries ? entry.posterItem : entry;
    if (!item) return null;

    const metaTexts = isSeries
      ? [
          entry.year,
          entry.seasons.size ? `${entry.seasons.size} Season` : "",
          entry.items.length ? `${entry.items.length} Episode` : "",
          catLabel(entry.category),
        ]
      : [item.year, runtimeLabel(item.runtime), catLabel(item.content_category)];
    const meta = metaTexts.filter(Boolean).map((t) => el("span", { text: t }));

    const metaRow = el("div", { class: "billboard__meta" });
    meta.forEach((node, i) => {
      if (i > 0) metaRow.append(el("span", { class: "dot", "aria-hidden": "true" }));
      metaRow.append(node);
    });
    if (entryStar(entry)) {
      metaRow.append(el("span", { class: "dot", "aria-hidden": "true" }));
      metaRow.append(el("span", { class: "billboard__score", text: `★ ${entryStar(entry)}/5` }));
    }

    // A series hero does not get a "Putar Episode" action: autoplaying an
    // arbitrary episode adds no value. One compact action opens the episode
    // list, which keeps the page view wider and the next step explicit.
    const primary = isSeries
      ? el("button", {
          class: "btn btn--light",
          html: `${ICON.list}<span>Lihat Episode</span>`,
          onclick: () => openSeries(entry),
        })
      : el("button", {
          class: "btn btn--light",
          html: `${ICON.play}<span>Putar</span>`,
          onclick: () => playItem(item),
        });

    const secondary = isSeries
      ? null
      : el("button", {
          class: "btn btn--ghost",
          html: `${ICON.plus}<span>Detail</span>`,
          onclick: () => openDetail(item.id),
        });

    return el(
      "section",
      { class: "billboard", "aria-label": "Sorotan utama" },
      el("div", {
        class: "billboard__art",
        style: item.has_poster ? `background-image:url('${posterUrl(item)}')` : "",
      }),
      el("div", { class: "billboard__scrim" }),
      el(
        "div",
        { class: "billboard__content" },
        el("span", { class: "billboard__eyebrow", text: "Sorotan" }),
        el("h1", { class: "billboard__title", text: entryTitle(entry) }),
        metaRow,
        (isSeries ? entry.plot : item.plot)
          ? el("p", { class: "billboard__plot clamp-3", text: isSeries ? entry.plot : item.plot })
          : null,
        el("div", { class: "billboard__actions" }, ...[primary, secondary].filter(Boolean))
      )
    );
  }

function renderHome() {
    if (!state.items.length) return renderEmptyCatalog();

    const entries = mixedEntries(state.items);
    const hero = pickHero(entries);
    const counts = computedCounts();
    const sections = [];

    if (hero) sections.push(renderBillboard(hero));

    sections.push(
      el(
        "div",
        { class: "stat-strip" },
        statTile(numberLabel(counts.total), "Total item", `${numberLabel(counts.cloud)} cloud · ${numberLabel(counts.local)} lokal`, () => setView("stats")),
        statTile(numberLabel(counts.watched), "Sudah ditonton", `${numberLabel(counts.total - counts.watched)} belum`, () => goLibrary({ watched: "watched" })),
        statTile(numberLabel(counts.sub), "Punya subtitle", `${Math.round(pct(counts.subEligible, Math.max(1, counts.subEligibleTotal)))}% item non-adult`, () => goLibrary({ sub: "has" })),
        statTile(numberLabel(state.playlists.length), "Playlist", "Kelola dan putar berurutan", () => setView("playlists"))
      ),
      el(
        "div",
        { class: "quick-grid" },
        quickTile(ICON.folder, "Library lengkap", "Filter kategori, sumber, subtitle, dan status tonton", () => setView("library")),
        quickTile(ICON.tv, "Serial & episode", `${numberLabel(dfSeriesCount())} serial terdeteksi`, () => setView("series")),
        quickTile(ICON.list, "Playlist", "Buat, tambah, unduh M3U, atau putar", () => setView("playlists")),
        quickTile(ICON.download, "Pusat unduhan", "Antrean lokal, TorBox, dan tugas latar", () => setView("downloads")),
        quickTile(ICON.search, "Discovery", "Film, serial, anime, donghua + English Adult 18+", () => setView("discover")),
        quickTile(ICON.spark, "Video Feeds", "Katalog Roxxy dan unduhan lokal", null, "/roxxy")
      )
    );

    const recent = entries.slice().sort((a, b) => entryUpdated(b).localeCompare(entryUpdated(a)));
    sections.push(buildRail("Baru Ditambahkan", recent.slice(0, 20), { onMore: () => goLibrary({ sort: "newest" }) }));

    const unwatched = recent.filter((entry) => !entryWatched(entry));
    sections.push(
      buildRail("Belum Ditonton", unwatched.slice(0, 20), { onMore: () => goLibrary({ watched: "unwatched" }) })
    );

    const rated = entries
      .filter((entry) => entryStar(entry) > 0)
      .sort((a, b) => entryStar(b) - entryStar(a))
      .slice(0, 10);
    sections.push(buildRail("Rating Tertinggi", rated, { ranked: true, onMore: () => goLibrary({ sort: "rating" }) }));

    const byCat = {};
    for (const entry of entries) {
      const cat = entryCategory(entry) || "uncategorized";
      (byCat[cat] = byCat[cat] || []).push(entry);
    }
    const catKeys = [
      ...CATEGORY_ORDER.filter((c) => byCat[c] && byCat[c].length),
      ...Object.keys(byCat).filter((c) => !CATEGORY_ORDER.includes(c)),
    ];
    for (const cat of catKeys) {
      sections.push(
        buildRail(catLabel(cat), byCat[cat].slice(0, 20), { onMore: () => goLibrary({ cat }) })
      );
    }

    return el("div", { class: "view view--flush" }, ...sections.filter(Boolean));
  }

function dfSeriesCount() {
    return groupSeries(state.items.filter(isEpisodeItem)).length;
  }
export { dfSeriesCount, pickHero, renderBillboard, renderHome };