/* Background task client for GUI v6.
 *
 * Long actions run as server-side tasks. This helper starts them, polls the
 * task until it finishes, and cancels them through the task API. It is
 * DOM-free so views can compose progress and Cancel controls themselves.
 */

export const TASK_POLL_INTERVAL_MS = 1000;

let transport = null;

/** Route task requests through the shared API client (busy state, offline check). */
export function setTaskTransport(fn) {
  transport = typeof fn === "function" ? fn : null;
}

function networkError(error, signal) {
  if ((signal && signal.aborted) || (error && (error.cancelled || error.name === "AbortError"))) {
    const cancelled = new Error("Request cancelled.");
    cancelled.cancelled = true;
    cancelled.code = "cancelled";
    cancelled.operationState = "cancelled";
    return cancelled;
  }
  return error instanceof Error ? error : new Error(String(error || "Request failed."));
}

async function requestJson(path, opts = {}) {
  const method = opts.method || "GET";
  const { body, signal } = opts;
  const init = { method };
  if (body !== undefined) {
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(body);
  }
  if (signal) init.signal = signal;
  if (transport) {
    try {
      return await transport(path, init);
    } catch (error) {
      throw networkError(error, signal);
    }
  }
  let response;
  try {
    response = await fetch(path, init);
  } catch (error) {
    throw networkError(error, signal);
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok || data.ok === false) {
    const error = new Error(data.error || `HTTP ${response.status}`);
    error.status = response.status;
    error.data = data;
    error.conflict = response.status === 409;
    error.code = "http_error";
    error.operationState = "failed";
    throw error;
  }
  return data;
}

export function taskDetailUrl(taskId) {
  return `/api/tasks/${encodeURIComponent(String(taskId || ""))}`;
}

export function taskCancelUrl(taskId) {
  return `/api/tasks/${encodeURIComponent(String(taskId || ""))}/cancel`;
}

export async function startTask(path, body = {}, opts = {}) {
  try {
    return await requestJson(path, { method: "POST", body: body || {}, signal: opts.signal });
  } catch (error) {
    if (error && error.status === 409 && error.data) {
      error.activeTask = error.data.active_task || error.data.task || null;
    }
    throw error;
  }
}

export async function cancelTask(taskId, opts = {}) {
  return requestJson(taskCancelUrl(taskId), { method: "POST", body: {}, signal: opts.signal });
}

function isFinished(task) {
  const status = String((task && task.status) || "").toLowerCase();
  return Boolean(task) && task.running !== true && !["queued", "running", "cancelling"].includes(status);
}

/**
 * Poll one task until it finishes. Resolves with ``task.result`` (or the final
 * task when the result is empty). Aborting ``signal`` only stops watching; the
 * server-side task keeps running and remains visible in the Task Monitor.
 */
export function watchTask(taskId, { onUpdate, signal, intervalMs = TASK_POLL_INTERVAL_MS } = {}) {
  return new Promise((resolve, reject) => {
    let timer = null;
    let stopped = false;
    const cleanup = () => {
      stopped = true;
      if (timer) clearTimeout(timer);
      timer = null;
      if (signal && abortHandler) signal.removeEventListener("abort", abortHandler);
    };
    const finish = (task) => {
      cleanup();
      if (onUpdate) onUpdate(task);
      resolve(task && task.result !== undefined && task.result !== null ? task.result : task);
    };
    const abortHandler = () => {
      cleanup();
      const error = new Error("Stopped watching task.");
      error.cancelled = true;
      error.code = "cancelled";
      reject(error);
    };
    if (signal) {
      if (signal.aborted) {
        abortHandler();
        return;
      }
      signal.addEventListener("abort", abortHandler, { once: true });
    }
    const poll = async () => {
      try {
        const data = await requestJson(taskDetailUrl(taskId), { signal });
        if (stopped) return;
        const task = data.task || {};
        if (isFinished(task)) {
          finish(task);
          return;
        }
        if (onUpdate) onUpdate(task);
        timer = setTimeout(poll, intervalMs);
      } catch (error) {
        if (stopped) return;
        cleanup();
        reject(error);
      }
    };
    poll();
  });
}

/**
 * Start a task and watch it. ``onUpdate`` receives the initial task and every
 * poll; 409 responses keep ``error.conflict`` / ``error.activeTask`` so the UI
 * can offer to open the Task Monitor.
 */
export async function runMonitoredTask(path, body = {}, { onUpdate, signal, host, intervalMs } = {}) {
  const started = await startTask(path, body, { signal });
  const task = started.task || {};
  if (onUpdate) onUpdate(task);
  if (!task.task_id) {
    return task.result !== undefined && task.result !== null ? task.result : task;
  }
  if (isFinished(task)) {
    return task.result !== undefined && task.result !== null ? task.result : task;
  }
  return watchTask(task.task_id, { onUpdate, signal, intervalMs });
}
