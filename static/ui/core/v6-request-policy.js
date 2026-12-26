/* Shared request policy for the GUI v6 API client.
 *
 * This module is deliberately DOM-free so views and tests can consume the
 * timeout/retry/cancellation rules without importing the controller.
 */

export const DEFAULT_REQUEST_TIMEOUT_MS = 0;

// Real work is never aborted by a client-side timer: long actions finish on
// the server and are cancelled by the user (Task Monitor) or aborted when the
// view is left. Only lightweight status polling keeps a watchdog, so a dead
// server still surfaces as an error instead of hanging the UI forever.
export const REQUEST_TIMEOUT_RULES = Object.freeze([
  [/^\/api\/(bootstrap|status|task\/status|tasks)(?:\?|$)/, 15000],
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
  if (/^\/api\/(bootstrap|status|task\/status|tasks)/.test(path)) return "Server status check";
  return "Server";
}
