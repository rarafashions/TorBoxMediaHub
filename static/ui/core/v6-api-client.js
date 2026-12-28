/* Shared GUI v6 API client.
 *
 * The client owns request execution and delegates UI side effects to the
 * controller through callbacks. This keeps timeout/retry/cancellation policy
 * and response normalization out of the monolithic renderer.
 */
import {
  requestTimeoutMs,
  requestIsCancellable,
  requestMayRetry,
  apiTimeoutLabel,
} from "./v6-request-policy.js";

export function createV6ApiClient({ onBusy = () => {}, onActivity = () => {} } = {}) {
  const cancellableRequests = new Set();

  const cancelCancellable = () => {
    cancellableRequests.forEach((controller) => controller.abort());
  };

  const api = async (url, opts) => {
    const options = opts || {};
    if (typeof navigator !== "undefined" && navigator.onLine === false) {
      throw new Error("No network connection. Check your internet connection and try again.");
    }
    const { timeout: _timeout, retry: _retry, ...init } = options;
    const timeoutMs = requestTimeoutMs(url, options);
    const attempts = requestMayRetry(options) ? 2 : 1;
    let response = null;
    let lastError = null;

    for (let attempt = 1; attempt <= attempts; attempt += 1) {
      onBusy(1);
      try {
        const externalSignal = options.signal || null;
        const controller = externalSignal ? null : new AbortController();
        const cancellable = Boolean(controller && requestIsCancellable(url, options));
        if (cancellable) cancellableRequests.add(controller);
        let timedOut = false;
        const timer = timeoutMs > 0 && !externalSignal
          ? setTimeout(() => {
            timedOut = true;
            controller.abort();
          }, timeoutMs)
          : null;
        try {
          response = await fetch(url, {
            ...init,
            signal: externalSignal || controller.signal,
          });
        } catch (error) {
          if (externalSignal && externalSignal.aborted) {
            lastError = new Error("Request cancelled.");
            lastError.cancelled = true;
            lastError.code = "cancelled";
            lastError.operationState = "cancelled";
          } else if (controller && controller.signal.aborted && !timedOut) {
            lastError = new Error("Request cancelled.");
            lastError.cancelled = true;
            lastError.code = "cancelled";
            lastError.operationState = "cancelled";
          } else if (typeof navigator !== "undefined" && navigator.onLine === false) {
            lastError = new Error("Connection lost. Check your network and try again.");
            lastError.code = "offline";
            lastError.operationState = "failed";
          } else if (timedOut) {
            const seconds = Math.max(1, Math.round(timeoutMs / 1000));
            const tries = attempts > 1 ? ` after ${attempts} attempts` : "";
            lastError = new Error(
              `${apiTimeoutLabel(url)} did not respond within ${seconds} seconds${tries}. ` +
              "Check the connection, then try again."
            );
            lastError.timedOut = true;
            lastError.code = "timeout";
            lastError.operationState = "failed";
          } else {
            lastError = new Error(
              `Failed to reach the server: ${(error && error.message) || "request failed"}`
            );
            lastError.code = "network_error";
            lastError.operationState = "failed";
          }
          lastError.attempts = attempt;
        } finally {
          clearTimeout(timer);
          if (cancellable) cancellableRequests.delete(controller);
        }
      } finally {
        onBusy(-1);
        onActivity();
      }
      if (response) break;
      if (lastError && lastError.cancelled) break;
      if (attempt < attempts) await new Promise((resolve) => setTimeout(resolve, 500));
    }

    if (!response) throw lastError || new Error("Request failed.");
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok === false) {
      const error = new Error(data.error || `HTTP ${response.status}`);
      error.status = response.status;
      error.data = data;
      error.code = "http_error";
      error.operationState = "failed";
      if (response.status === 409) {
        error.conflict = true;
        error.activeTask = data.active_task || data.task || null;
      }
      throw error;
    }
    return data;
  };

  return Object.freeze({ api, cancelCancellable, cancellableRequests });
}
