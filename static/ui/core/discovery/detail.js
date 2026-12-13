/* Shared Discovery detail shell (Fase 12.4 / D3).
 *
 * Seven detail sheets used to copy the same poster markup: a
 * `.v6-detail__poster` wrapper, an initials fallback, an `<img>` that removes
 * itself on error, and a raw `src` that bypassed the cover proxy. This module
 * owns that markup so detail covers follow the same policy as cards:
 * TMDb direct, every other host through `/api/discover/poster-proxy`.
 *
 * Callers keep their own metadata rows and actions; `detailPoster`,
 * `detailHead`, `detailTagRow`, and `detailSection` only remove the copy.
 */

import { el } from "../dom.js";
import { coverSrc } from "../cover.js";

function defaultInitials(text) {
  const words = String(text || "").trim().split(/\s+/).filter(Boolean);
  if (!words.length) return "TM";
  return words.slice(0, 2).map((word) => word[0]).join("").toUpperCase();
}

/**
 * spec:
 *  url            cover URL (remote, proxied, or a local `/api/...` path)
 *  title          used for the initials fallback
 *  initials       per-surface initials function; defaults to the shell's
 *  style          extra inline style on the poster box
 *  fallbackHidden hide the initials from assistive tech
 *  alt            img alt (defaults to "")
 *  onError(img)   extra handler after the image removes itself
 */
export function detailPoster(spec = {}) {
  const initials = spec.initials ? spec.initials(spec.title) : defaultInitials(spec.title);
  const poster = el("div", {
    class: "v6-detail__poster",
    style: spec.style,
  },
    el("div", {
      class: "v6-card__fallback",
      text: initials,
      "aria-hidden": spec.fallbackHidden ? "true" : null,
    })
  );
  const src = coverSrc(spec.url);
  if (!src) return poster;
  const img = el("img", {
    src,
    alt: spec.alt || "",
    loading: "lazy",
    decoding: "async",
    referrerpolicy: "no-referrer",
  });
  img.addEventListener("error", () => {
    img.remove();
    if (spec.onError) spec.onError(img);
  });
  poster.append(img);
  return poster;
}

/** Late cover update for a detail sheet whose source resolved after opening. */
export function setDetailCover(poster, url, { removeFallback = false } = {}) {
  const src = coverSrc(url);
  if (!src || !poster) return null;
  let img = poster.querySelector("img");
  if (img) {
    img.src = src;
  } else {
    img = el("img", {
      src, alt: "", loading: "lazy", decoding: "async", referrerpolicy: "no-referrer",
    });
    img.addEventListener("error", () => img.remove());
    poster.append(img);
  }
  if (removeFallback) {
    const fallback = poster.querySelector(".v6-card__fallback");
    if (fallback) fallback.remove();
  }
  return img;
}

/** `.v6-detail__head` with a poster and its info column. */
export function detailHead(poster, info) {
  return el("div", { class: "v6-detail__head" }, poster, info);
}

/**
 * One tag row. Entries may be strings (rendered as `.v6-tag`) or ready nodes
 * (badges, links) so each surface keeps its own badge components.
 */
export function detailTagRow(entries) {
  const nodes = (entries || [])
    .filter(Boolean)
    .map((entry) => (typeof entry === "string" ? el("span", { class: "v6-tag", text: entry }) : entry));
  return el("div", { class: "v6-tagrow" }, ...nodes);
}

/** `.v6-detail` info column; `nodes` are appended in caller order. */
export function detailInfo(nodes) {
  return el("div", { class: "v6-detail__info" }, ...(nodes || []).filter(Boolean));
}

/** `.v6-tool` section with a title and body nodes. */
export function detailSection(title, nodes, { actions, tag = "section" } = {}) {
  return el(tag, { class: "v6-tool" },
    actions
      ? el("div", { class: "v6-section-head" },
        el("h3", { class: "v6-tool__title", text: title }),
        el("span", { style: "flex:1 1 auto" }),
        ...(Array.isArray(actions) ? actions : [actions])
      )
      : el("h3", { class: "v6-tool__title", text: title }),
    ...(nodes || []).filter(Boolean)
  );
}

/**
 * "Cari cover" control for a detail sheet.
 *
 * The shell does not call the API itself: `request(item)` returns
 * `{url, source, status}` so each surface can decide which item shape it
 * sends. A found cover is applied through `setDetailCover`, which keeps the
 * TMDb-direct / proxy-everything-else policy.
 */
export function coverSearchNode(item, { request, onResolved, label = "Cari cover" } = {}) {
  const status = el("span", { class: "v6-panel__note" });
  const button = el("button", {
    class: "v6-btn v6-btn--sm", type: "button", text: label,
  });
  button.addEventListener("click", async () => {
    if (button.disabled) return;
    button.disabled = true;
    status.textContent = "Mencari cover...";
    try {
      const data = await request(item);
      if (data && data.url) {
        const poster = button.closest(".v6-detail")?.querySelector(".v6-detail__poster");
        if (poster) setDetailCover(poster, data.url, { removeFallback: true });
        status.textContent = `Cover ditemukan (${data.source || "sumber"}).`;
        if (onResolved) onResolved(data);
      } else {
        status.textContent = "Tidak ada cover baru yang ditemukan.";
      }
    } catch (err) {
      status.textContent = `Gagal mencari cover: ${err.message}`;
    } finally {
      button.disabled = false;
    }
  });
  return el("div", { class: "v6-inline" }, button, status);
}
