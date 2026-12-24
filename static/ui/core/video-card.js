/* Shared video card builder (Fase 12.2).
 *
 * Every video card in the app renders through this module: Home rails, Top 10,
 * Katalog/Your Videos, Series-independent grids, Trakt, Discovery (Film &
 * Serial, Film Kurasi, English Adult, Feeds 18+, Finder, Indo) and the paste
 * result. A surface supplies a spec instead of copying markup, so cover
 * fallbacks, badge order, accessibility, and the poster proxy stay identical
 * everywhere.
 *
 * Slot order is fixed: media (cover + fallback + badges + progress) → title →
 * body parts supplied by the spec. Specs decide *which* badges/actions appear,
 * never the structure.
 */

import { el } from "./dom.js";
import { initials as defaultInitials } from "./format.js";

/** Initials fallback shown when a cover is missing or fails to load. */
export function fallbackNode(text, initialsFn) {
  const render = typeof initialsFn === "function" ? initialsFn : defaultInitials;
  return el("div", { class: "v6-card__fallback", "aria-hidden": "true", text: render(text) });
}

/** Badge row for a card's media area. */
export function badgeRow(nodes, className) {
  const list = (nodes || []).filter(Boolean);
  if (!list.length) return null;
  return el("div", { class: className || "v6-card__badges" }, ...list);
}

/**
 * `<img>` for card covers. Attributes come from `coverAttrs()`/`coverSrc()`, so
 * proxying and width variants are already decided. One `error` listener: the
 * image is removed (the fallback is already beneath it) and the surface may
 * report the failure.
 */
export function coverImage(attrs, { onError } = {}) {
  const source = attrs || {};
  if (!source.src) return null;
  const img = el("img", {
    ...source,
    alt: "",
    loading: "lazy",
    decoding: "async",
    referrerpolicy: "no-referrer",
  });
  img.addEventListener("error", () => {
    const media = img.parentElement;
    markCoverMissing(media);
    img.remove();
    if (typeof onError === "function") onError(img, media);
  });
  return img;
}

/** Joined metadata line (`·` by default, `|` for feeds). */
export function subLine(parts, separator = " · ") {
  const list = (parts || []).filter((part) => part != null && part !== "");
  if (!list.length) return null;
  return el("div", { class: "v6-card__sub" }, el("span", { text: list.join(separator) }));
}

/**
 * A cover that never loads leaves the faint monogram behind. Record the state
 * on the media box and give it a caption, so a 404 reads as "no artwork yet"
 * instead of an empty or broken tile (UX-15).
 */
export function markCoverMissing(media) {
  if (!media || media.classList.contains("is-cover-missing")) return;
  media.classList.add("is-cover-missing");
  const fallback = media.querySelector(":scope > .v6-card__fallback");
  if (fallback) {
    fallback.append(el("span", {
      class: "v6-card__fallback__label",
      text: "Poster not available yet",
    }));
  }
}

/** Metadata line with one `<span>` per value (Library/Katalog style). */
export function subRow(values) {
  const spans = (values || [])
    .filter((value) => value != null && String(value).trim() !== "")
    .map((value) => el("span", { text: value }));
  return spans.length ? el("div", { class: "v6-card__sub" }, ...spans) : null;
}

/**
 * Build one video card.
 *
 * spec:
 *  title, fallbackText, initials
 *  fallback         replaces the monogram node (series uses a titled tile)
 *  cover            attrs from coverAttrs(); omit for no cover
 *  onCoverError(img, media)
 *  mediaClass       default "v6-card__media"
 *  badges           node[] rendered in one badge row, or a prebuilt node
 *  badgesClass      default "v6-card__badges"
 *  mediaPre         node[] between the cover and the badge row (scrim, overlay)
 *  mediaNodes       node[] after badges (progress, selection checkbox, ...)
 *  cardClass        default "v6-card"
 *  variant          adds `v6-card--<variant>` (poster, landscape, release)
 *  tabindex, role, ariaLabel, titleAttr, dataset
 *  onOpen, onKeydown  default keyboard handler opens on Enter/Space
 *  guardTarget      ignore keys that bubbled from a child control
 *  bodyClass        default "v6-card__body"
 *  titleClass       default "v6-card__title"
 *  titleNode        replaces the default <h3>
 *  bodyNodes        node[] after the title
 */
export function videoCard(item, spec = {}) {
  const row = item || {};
  const s = spec;
  const title = s.title != null ? s.title : (row.title || "Untitled");
  const aria = s.ariaLabel || title;

  const media = el("div", { class: s.mediaClass || "v6-card__media" });
  media.append(s.fallback || fallbackNode(
    s.fallbackText != null ? s.fallbackText : title,
    s.initials,
  ));
  const img = coverImage(s.cover, { onError: s.onCoverError });
  if (img) media.append(img);
  for (const node of s.mediaPre || []) {
    if (node) media.append(node);
  }

  const badges = Array.isArray(s.badges) ? badgeRow(s.badges, s.badgesClass) : (s.badges || null);
  if (badges) media.append(badges);
  for (const node of s.mediaNodes || []) {
    if (node) media.append(node);
  }

  const open = typeof s.onOpen === "function" ? s.onOpen : null;
  const onKeydown = s.onKeydown || (open ? (event) => {
    if (s.guardTarget && event.target !== event.currentTarget) return;
    if (event.key !== "Enter" && event.key !== " ") return;
    event.preventDefault();
    open();
  } : null);

  const body = el("div", { class: s.bodyClass || "v6-card__body" },
    // The title is clamped in several grids; the attribute keeps the full text
    // reachable on hover without adding a visible second line.
    s.titleNode || el("h3", { class: s.titleClass || "v6-card__title", text: title, title }),
    ...(s.bodyNodes || []).filter(Boolean)
  );

  // Variants are additive: a surface keeps its own extra classes (adult,
  // hover-cover, is-selected) and the builder appends the shared one.
  const variantClass = s.variant ? ` v6-card--${String(s.variant).trim()}` : "";
  const props = {
    class: (s.cardClass || "v6-card") + variantClass,
    tabindex: s.tabindex === undefined ? "0" : s.tabindex,
    role: s.role === undefined ? "button" : s.role,
    "aria-label": aria,
    onclick: open || undefined,
    onkeydown: onKeydown || undefined,
  };
  if (s.titleAttr !== undefined) props.title = s.titleAttr;
  if (s.dataset) props.dataset = s.dataset;
  return el("article", props, media, body);
}

/**
 * Release row for indexer results (DrunkenSlug, Adults Media Finder,
 * Selected Adults Media).
 *
 * A poster grid reads badly for NZB releases: the artwork is often absent or
 * an identical provider thumbnail, and a long `AdultTime.20.08.19.Scene.Name`
 * title is clipped to the same few words on every card. The release variant
 * keeps the same media → title → body slot order as every other card, but the
 * media is a small monogram tile and the body carries the full release name
 * (two lines) plus a real action row, so rows are distinguishable and the
 * buttons are reachable on a phone.
 *
 * spec (in addition to the videoCard fields):
 *  facts            string[] rendered as one `|`-separated line
 *  actions          node[] rendered in a row that never triggers onOpen
 */
export function releaseCard(item, spec = {}) {
  const s = spec || {};
  const row = item || {};
  const title = s.title != null ? s.title : (row.title || "Untitled");
  const facts = (s.facts || []).filter((fact) => fact != null && fact !== "");
  const actions = (s.actions || []).filter(Boolean);

  const bodyNodes = [];
  if (facts.length) {
    bodyNodes.push(el(
      "div",
      { class: "v6-card__facts" },
      ...facts.map((fact) => el("span", { text: fact })),
    ));
  }
  if (actions.length) {
    bodyNodes.push(el(
      "div",
      { class: "v6-card__actions", onclick: (event) => event.stopPropagation() },
      ...actions,
    ));
  }
  bodyNodes.push(...(s.bodyNodes || []).filter(Boolean));

  return videoCard(row, {
    title,
    fallbackText: s.fallbackText != null ? s.fallbackText : title,
    initials: s.initials,
    mediaClass: "v6-card__media v6-card__media--release",
    badges: s.badges || null,
    badgesClass: "v6-card__badges v6-card__badges--release",
    cardClass: s.cardClass || "v6-card",
    variant: "release",
    ariaLabel: s.ariaLabel || `Open ${title}`,
    titleAttr: s.titleAttr || title,
    titleClass: "v6-card__title v6-card__title--release",
    tabindex: s.tabindex,
    dataset: s.dataset,
    onOpen: s.onOpen,
    guardTarget: true,
    bodyNodes,
  });
}
