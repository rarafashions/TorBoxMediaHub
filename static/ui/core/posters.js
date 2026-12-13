/* Poster width variants (Fase 11.8).
 *
 * One TMDb artwork is published at several widths (`/t/p/w185/…`,
 * `/t/p/w342/…`, `/t/p/w500/…`). The poster proxy accepts a `w` hint and
 * rewrites only `image.tmdb.org` paths; every other host ignores the hint. This
 * module mirrors that rule on the client so `srcset` is emitted only when the
 * source really has variants — no guessed URLs, no extra requests.
 *
 * A caller may hand over either a raw TMDb URL or an already-proxied URL
 * (`/api/discover/poster-proxy?url=…`); the inner URL is what gets resized.
 */

const PROXY_PATH = "/api/discover/poster-proxy";
const TMDB_HOST = "image.tmdb.org";
const TMDB_SIZE_SEGMENT = /^\/t\/p\/(?:w\d+|original)\//;

export const POSTER_WIDTHS = [185, 342, 500];

function innerPosterUrl(url) {
  const raw = String(url || "").trim();
  if (!raw) return "";
  if (!raw.startsWith(PROXY_PATH)) return raw;
  const queryStart = raw.indexOf("?");
  if (queryStart === -1) return "";
  const params = new URLSearchParams(raw.slice(queryStart + 1));
  return params.get("url") || "";
}

function isProxied(url) {
  return String(url || "").trim().startsWith(PROXY_PATH);
}

/** The same TMDb artwork at `width`, or "" when the source has no variants. */
export function posterVariant(url, width) {
  const inner = innerPosterUrl(url);
  if (!inner) return "";
  let parsed;
  try {
    parsed = new URL(inner);
  } catch {
    return "";
  }
  if (parsed.hostname.toLowerCase() !== TMDB_HOST) return "";
  if (!TMDB_SIZE_SEGMENT.test(parsed.pathname)) return "";
  parsed.pathname = parsed.pathname.replace(TMDB_SIZE_SEGMENT, `/t/p/w${width}/`);
  const resized = parsed.toString();
  return isProxied(url) ? `${PROXY_PATH}?url=${encodeURIComponent(resized)}&w=${width}` : resized;
}

/**
 * Attributes for a poster `<img>`: `src` (w342), `srcset` across
 * `POSTER_WIDTHS`, and `sizes` when the surface knows its own width.
 * Falls back to `{ src: url }` for sources without width variants.
 */
export function posterAttributes(url, { widths = POSTER_WIDTHS, sizes = "" } = {}) {
  const raw = String(url || "").trim();
  if (!raw) return {};
  const variants = widths
    .map((width) => [width, posterVariant(raw, width)])
    .filter(([, candidate]) => candidate);
  if (variants.length < 2) return { src: posterVariant(raw, widths[1]) || raw };
  const fallback = variants.find(([width]) => width === 342) || variants[variants.length - 1];
  const attrs = {
    src: fallback[1],
    srcset: variants.map(([width, candidate]) => `${candidate} ${width}w`).join(", "),
  };
  if (sizes) attrs.sizes = sizes;
  return attrs;
}

/** Shared `sizes` for poster grids and rails (cards are ~150–200px wide). */
export const CARD_SIZES = "(max-width: 640px) 42vw, (max-width: 1100px) 22vw, 200px";
