/* Shared cover resolution (Fase 12.2 / 12.10).
 *
 * One place decides where a poster comes from and how the browser loads it:
 *
 * - `coverUrlFrom(item, keys)` picks the first usable URL from a provider's
 *   keys, so a feed's `thumb`, a site search's `poster_url`, and a detail's
 *   `page_meta.poster` are read by the same code instead of per-surface order.
 * - `coverAttrs(url)` returns `<img>` attributes: TMDb keeps its width
 *   variants, every other host is served through `/api/discover/poster-proxy`
 *   because the user's ISP blocks the adult/site hosts directly.
 * - `resolveCover(item)` reports the three-state cover status the Discovery
 *   contract needs (`found` / `pending` / `missing`) so an import worker can
 *   retry a missing cover later.
 */

import { posterAttributes, CARD_SIZES } from "./posters.js";

const PROXY_PATH = "/api/discover/poster-proxy";
const TMDB_HOST = "image.tmdb.org";

/** Documented fallback order for Discovery items that use the shared shape. */
export const DEFAULT_COVER_KEYS = Object.freeze([
  "poster.url",
  "poster_source",
  "thumb",
  "poster_url",
  "background_url",
  "page_meta.poster",
  "tpdb.poster_url",
]);

function pick(item, key) {
  let value = item;
  for (const part of String(key).split(".")) {
    if (value == null || typeof value !== "object") return "";
    value = value[part];
  }
  return typeof value === "string" ? value.trim() : "";
}

export function isProxied(url) {
  return String(url || "").trim().startsWith(PROXY_PATH);
}

function isTmdb(url) {
  try {
    return new URL(url).hostname.toLowerCase() === TMDB_HOST;
  } catch {
    return false;
  }
}

/** Wrap an absolute URL in the server-side poster proxy. */
export function proxyCover(url) {
  const raw = String(url || "").trim();
  if (!raw) return "";
  if (isProxied(raw)) return raw;
  if (!/^https?:\/\//i.test(raw)) return "";
  return `${PROXY_PATH}?url=${encodeURIComponent(raw)}`;
}

/** First usable cover URL among `keys`, or "" when the item has none. */
export function coverUrlFrom(item, keys) {
  for (const key of keys || DEFAULT_COVER_KEYS) {
    const value = pick(item, key);
    if (!value) continue;
    if (isProxied(value) || /^https?:\/\//i.test(value)) return value;
  }
  return "";
}

/**
 * Card cover attributes. TMDb artwork keeps `srcset` and loads directly;
 * every other host goes through the proxy. A source with no width variants
 * still gets a proxied `src`.
 */
export function coverAttrs(url, { sizes = CARD_SIZES } = {}) {
  const raw = String(url || "").trim();
  if (!raw) return {};
  const attrs = posterAttributes(raw, { sizes });
  if (attrs.srcset) return attrs;
  return { src: proxyCover(raw) };
}

/** Full-resolution cover `src` for detail sheets (no `srcset`). */
export function coverSrc(url) {
  const raw = String(url || "").trim();
  if (!raw) return "";
  if (isProxied(raw) || raw.startsWith("/")) return raw;
  return isTmdb(raw) ? raw : proxyCover(raw);
}

function sourceLabel(key) {
  if (key.startsWith("tpdb.")) return "tpdb";
  if (key.includes("tmdb")) return "tmdb";
  if (key.includes("anilist")) return "anilist";
  if (key.includes("site") || key.includes("cover_url")) return "site";
  return "page";
}

/**
 * Cover status for the Discovery contract.
 * `{ url, source, status }` with status `found`, `pending` (server knows a
 * cover is still being fetched), or `missing` (render initials).
 */
export function resolveCover(item, ctx = {}) {
  const keys = ctx.keys || DEFAULT_COVER_KEYS;
  for (const key of keys) {
    const value = pick(item, key);
    if (!value) continue;
    if (!isProxied(value) && !/^https?:\/\//i.test(value)) continue;
    return { url: value, source: ctx.source || sourceLabel(key), status: "found" };
  }
  const declared = String((item && item.poster && item.poster.status) || "").toLowerCase();
  if (declared === "pending") return { url: "", source: "none", status: "pending" };
  return { url: "", source: "none", status: "missing" };
}
