/* TorBox Media Hub - module: components/card.js (dipisah dari home.js) */
import { entryCategory, entryIds, entryProgress, entrySeasonCount, entryTitle, entryWatched, entryYear, posterUrl, provenanceLabel, qualityLabel, subtitleBadgeText } from "../core/catalog.js";
import { ICON, el } from "../core/dom.js";
import { catLabel, categoryBadgeTone, initials, runtimeLabel, truthyFlag } from "../core/format.js";
import { state } from "../core/state.js";
import { toggleEntrySelection } from "../selection.js";
import { openDetail, openSeries } from "../views/detail.js";
import { libraryStatusNode } from "./library-status.js";
function cardButton(entry, opts) {
    const options = opts || {};
    const visualPreview2 = document.body.classList.contains("v4-preview");
    const isSeries = entry.kind === "series";
    const item = isSeries ? entry.posterItem : entry;
    if (!item) return null;

    const title = entryTitle(entry);
    const category = entryCategory(entry);
    const seasonCount = entrySeasonCount(entry);
    const selectable = Boolean(options.selectable);
    const ids = entryIds(entry);
    const selected = ids.length > 0 && ids.every((id) => state.selection.has(id));

    const frame = el("div", { class: "card__frame" });
    frame.append(el("div", { class: "card__fallback", text: initials(title), "aria-hidden": "true" }));

    if (item.has_poster) {
      const img = el("img", {
        class: "card__img",
        alt: "",
        loading: "lazy",
        decoding: "async",
        src: posterUrl(item),
      });
      img.addEventListener("load", () => img.classList.add("is-loaded"));
      img.addEventListener("error", () => img.remove());
      frame.append(img);
    }

    const badges = el("div", { class: "card__badges" });
    badges.append(el("span", { class: "card__badge card__badge--subs", text: subtitleBadgeText(entry) }));
    if (category && category !== "uncategorized") {
      badges.append(el("span", { class: `card__badge card__badge--cat card__badge--cat-${categoryBadgeTone(category)}`, text: catLabel(category) }));
    }
    if (isSeries) {
      badges.append(el("span", { class: "card__badge card__badge--series", text: `${seasonCount}S` }));
    }
    if (item.source_type === "local") {
      badges.append(el("span", { class: "card__badge card__badge--local", text: "Lokal" }));
    } else if (item.source_type === "cloud") {
      badges.append(el("span", { class: "card__badge card__badge--cloud", text: "Cloud" }));
    }
    if (badges.childElementCount) frame.append(badges);
    frame.append(libraryStatusNode(item));

    if (selectable && state.selectMode) {
      frame.append(el("span", { class: "card__select", text: selected ? "✓" : "", "aria-hidden": "true" }));
    }

    if (entryWatched(entry)) {
      frame.append(el("span", { class: "card__watched", html: ICON.check, "aria-hidden": "true" }));
    }

    if (isSeries) {
      const progress = entryProgress(entry);
      frame.append(
        el(
          "span",
          { class: "card__progress-label", text: `${entry.watchedCount}/${entry.total} EP` }
        ),
        el(
          "span",
          { class: "card__progress", "aria-hidden": "true" },
          el("span", { class: "card__progress-fill", style: `width:${progress}%` })
        )
      );
    }

    const hoverFacts = isSeries
      ? `${seasonCount} season · ${entry.total} episode`
      : [qualityLabel(item) || null, entryYear(entry) || null, runtimeLabel(item.runtime) || null]
          .filter(Boolean)
          .join(" · ");

    frame.append(
      el(
        "div",
        { class: "card__hoverinfo" },
        el("div", { class: "truncate", style: "font-weight:700;font-size:12.5px", text: title }),
        el("div", { style: "margin-top:3px;font-size:11px;color:var(--text-3)", text: hoverFacts || "—" }),
        item.genres && item.genres.length
          ? el("div", {
              class: "truncate",
              style: "margin-top:5px;font-size:11px;color:var(--text-2)",
              text: item.genres.slice(0, 3).join(" · "),
            })
          : null
      )
    );

    let subText = "";
    if (isSeries) subText = `${entry.total} episode`;
    else if (truthyFlag(item.is_watched)) subText = "Sudah ditonton";
    else subText = [entryYear(entry), qualityLabel(item)].filter(Boolean).join(" · ");

    const body = el(
      "div",
      { class: "card__body" },
      el("p", { class: "card__title clamp-2", text: title }),
      visualPreview2
        ? el("p", { class: "card__sub", text: subText || "Info belum tersedia" })
        : subText ? el("p", { class: "card__sub", text: subText }) : null,
      visualPreview2 && (isSeries ? entry.plot : item.plot || item.description)
        ? el("p", { class: "card__synopsis", text: compactSynopsis(isSeries ? entry.plot : (item.plot || item.description), 190) })
        : visualPreview2 ? el("p", { class: "card__synopsis card__synopsis--empty", text: "Sinopsis belum tersedia" }) : null,
      visualPreview2
        ? el("p", {
            class: "card__sub card__sub--provenance",
            title: provenanceLabel(item.metadata_source) ? `Metadata: ${provenanceLabel(item.metadata_source)}` : provenanceLabel(item.poster_source) ? `Cover: ${provenanceLabel(item.poster_source)}` : "",
            text: provenanceLabel(item.metadata_source) ? `Meta: ${provenanceLabel(item.metadata_source)}` : provenanceLabel(item.poster_source) ? `Cover: ${provenanceLabel(item.poster_source)}` : "",
          })
        : provenanceLabel(item.metadata_source)
          ? el("p", { class: "card__sub card__sub--provenance", title: `Metadata: ${provenanceLabel(item.metadata_source)}`, text: `Meta: ${provenanceLabel(item.metadata_source)}` })
          : provenanceLabel(item.poster_source)
            ? el("p", { class: "card__sub card__sub--provenance", title: `Cover: ${provenanceLabel(item.poster_source)}`, text: `Cover: ${provenanceLabel(item.poster_source)}` })
            : null
    );

    const card = el(
      "button",
      {
        class: "card" + (options.rank ? " card--ranked" : "") + (selected && state.selectMode ? " is-selected" : ""),
        type: "button",
        "aria-label":
          (state.selectMode && selectable ? "Pilih " : isSeries ? "Buka serial " : "Buka detail ") + title,
        "aria-pressed": selectable && state.selectMode ? (selected ? "true" : "false") : null,
        dataset: { ids: ids.join(","), key: isSeries ? `s:${entry.key}` : `i:${entry.id}` },
        onclick: () => {
          if (selectable && state.selectMode) toggleEntrySelection(entry, card);
          else if (isSeries) openSeries(entry);
          else openDetail(item.id);
        },
      },
      options.rank
        ? el("span", { class: "card__rank", text: String(options.rank), "aria-hidden": "true" })
        : null,
      frame,
      body
    );

    return card;
  }

function compactSynopsis(value, limit) {
    const text = String(value || "").replace(/\s+/g, " ").trim();
    if (text.length <= limit) return text;
    const clipped = text.slice(0, limit + 1);
    const wordBoundary = clipped.lastIndexOf(" ");
    return `${clipped.slice(0, wordBoundary > limit * 0.65 ? wordBoundary : limit).trimEnd()}…`;
  }

function railTitle(title, count, onMore) {
    return el(
      "div",
      { class: "rail__head" },
      el("h2", { class: "rail__title", text: title }),
      count ? el("span", { class: "rail__count", text: `${count} judul` }) : null,
      onMore
        ? el("button", {
            class: "rail__more",
            type: "button",
            text: "Lihat semua →",
            onclick: onMore,
          })
        : null
    );
  }

function buildRail(title, entries, opts) {
    const options = opts || {};
    if (!entries.length) return null;

    const track = el("div", { class: "rail__track", role: "list" });
    entries.forEach((entry, idx) => {
      const card = cardButton(entry, { rank: options.ranked ? idx + 1 : 0 });
      if (!card) return;
      card.setAttribute("role", "listitem");
      track.append(card);
    });

    const prev = el("button", {
      class: "rail__arrow rail__arrow--prev",
      type: "button",
      "aria-label": "Geser ke kiri",
      html: ICON.chevL,
      onclick: () => track.scrollBy({ left: -track.clientWidth * 0.8, behavior: "smooth" }),
    });
    const next = el("button", {
      class: "rail__arrow rail__arrow--next",
      type: "button",
      "aria-label": "Geser ke kanan",
      html: ICON.chevR,
      onclick: () => track.scrollBy({ left: track.clientWidth * 0.8, behavior: "smooth" }),
    });

    const syncArrows = () => {
      const max = track.scrollWidth - track.clientWidth - 2;
      prev.disabled = track.scrollLeft <= 2;
      next.disabled = track.scrollLeft >= max;
    };
    track.addEventListener("scroll", syncArrows, { passive: true });
    requestAnimationFrame(syncArrows);

    return el(
      "section",
      { class: "rail", "aria-label": title },
      railTitle(title, entries.length, options.onMore),
      el("div", { class: "rail__viewport" }, prev, track, next)
    );
  }

/* --------------------------- Stat fragments --------------------------- */

  function statTile(value, label, hint, onclick) {
    const props = {
      class: "stat-tile",
      type: onclick ? "button" : null,
      onclick: onclick || null,
    };
    return el(
      onclick ? "button" : "div",
      props,
      el("span", { class: "stat-tile__value", text: String(value) }),
      el("span", { class: "stat-tile__label", text: label }),
      hint ? el("span", { class: "stat-tile__hint", text: hint }) : null
    );
  }

function quickTile(icon, title, sub, onclick, href) {
    const props = { class: "quick" };
    if (href) {
      props.href = href;
      props.target = "_blank";
      props.rel = "noopener";
      return el(
        "a",
        props,
        el("span", { class: "quick__icon", html: icon }),
        el("span", { class: "quick__text" }, el("span", { class: "quick__title", text: title }), el("span", { class: "quick__sub", text: sub }))
      );
    }
    props.type = "button";
    props.onclick = onclick;
    return el(
      "button",
      props,
      el("span", { class: "quick__icon", html: icon }),
      el("span", { class: "quick__text" }, el("span", { class: "quick__title", text: title }), el("span", { class: "quick__sub", text: sub }))
    );
  }
export { buildRail, cardButton, compactSynopsis, quickTile, railTitle, statTile };
