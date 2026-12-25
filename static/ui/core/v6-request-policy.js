/* Shared request policy for the GUI v6 API client.
 *
 * This module is deliberately DOM-free so views and tests can consume the
 * timeout/retry/cancellation rules without importing the controller.
 */

export const DEFAULT_REQUEST_TIMEOUT_MS = 20000;

export const REQUEST_TIMEOUT_RULES = Object.freeze([
  [/^\/api\/(bootstrap|status|task\/status|torbox\/watch-status|torbox\/status|roxxy\/local\/queue|roxxy\/library-queue|roxxy\/local-status|adult\/download-status)/, 12000],
  // Deterministic user-triggered actions (launching external playlists, pack
  // consolidation, enrichment, subtitle/classification updates, quality audits)
  // must not fail prematurely with a client-side abort while the server is
  // completing real work.
  [/^\/api\/(media\/play-batch|media\/[^/]+\/play|roxxy\/player\/play|download\/submit)(?:\?|$)/, 0],
  [/^\/api\/media\/[^/]+\/(enrich|subtitle|classification|poster\/retry)/, 0],
  [/^\/api\/(subtitle-quality|tasks\/classify-pending|packs|intelligence)/, 0],
  [/^\/api\/media\/[^/]+\/poster(?:\?|$)/, 25000],
  [/^\/api\/curated\/feeds/, 120000],
  [/^\/api\/(adult|roxxy)/, 60000],
  [/^\/api\/(discover|movies|trakt)/, 25000],
  [/^\/api\/(torbox|webdl)/, 45000],
  [/^\/api\/(media|playlists|settings)/, 20000],
]);

export function requestTimeoutMs(url, opts) {
  if (opts && opts.timeout === 0) return 0;
  if (opts && Number(opts.timeout) > 0) return Number(opts.timeout);
  const path = String(url || "");
  for (const [pattern, ms] of REQUEST_TIMEOUT_RULES) {
    if (pattern.test(path)) return ms;
  }
  return DEFAULT_REQUEST_TIMEOUT_MS;
}

export function requestIsCancellable(url, opts) {
  if (opts && opts.cancellable === false) return false;
  if (opts && opts.cancellable === true) return true;
  const path = String(url || "");
  const method = String((opts && opts.method) || "GET").toUpperCase();
  if (!/^\/api\/(discover|series|adult|curated|roxxy)\//.test(path)) return false;
  if (method === "GET") return true;
  return /search|episode-search|availability|sources|analy|streams|feeds/.test(path);
}

export function requestMayRetry(opts) {
  if (opts && typeof opts.retry === "boolean") return opts.retry;
  const method = String((opts && opts.method) || "GET").toUpperCase();
  return method === "GET" || method === "HEAD";
}

export function apiTimeoutLabel(url) {
  const path = String(url || "");
  if (/\/poster/.test(path)) return "Image server";
  if (/curated/.test(path)) return "Catalog curation";
  if (/adult|roxxy/.test(path)) return "Media source";
  if (/enrich|subtitle/.test(path)) return "Metadata/subtitle processing";
  if (/packs/.test(path)) return "Series pack consolidation";
  if (/intelligence/.test(path)) return "Intelligence scan";
  if (/download\/submit|torbox|webdl/.test(path)) return "TorBox";
  return "Server";
}
