/* Download-source storage dashboard. Backend operations are injected so this
 * view can be verified without touching the user's database. */

const number = (value) => Number.isFinite(Number(value)) ? Math.max(0, Number(value)) : 0;
const formatCount = (value) => number(value).toLocaleString();
const formatBytes = (value) => {
  const bytes = number(value);
  if (!bytes) return "0 B";
  const units = ["B", "KiB", "MiB", "GiB"];
  const unit = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
  return `${(bytes / (1024 ** unit)).toFixed(unit ? 1 : 0)} ${units[unit]}`;
};
const formatDate = (value) => {
  if (!value) return "Not available";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "Not available" : date.toLocaleString();
};

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text != null) element.textContent = text;
  if (className) element.className = className;
  return element;
}

/** Create a dashboard. Callbacks supply read-only summary, confirmation and
 * the explicit cleanup action. No request is made before load() is called. */
export function createSourceStorageDashboard({ loadSummary, deleteExpired, confirmDelete, cancelCleanup }) {
  const root = node("section", null, "tmh-source-storage");
  root.setAttribute("aria-label", "Download source storage");
  const status = node("p", "", "tmh-source-storage__status");
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");
  const content = node("div", null, "tmh-source-storage__content");
  const refresh = node("button", "Refresh summary", "v6-btn v6-btn--sm");
  refresh.type = "button";
  const cleanup = node("button", "Delete records older than 90 days", "v6-btn v6-btn--sm");
  cleanup.type = "button";
  cleanup.disabled = true;
  const head = node("div", null, "tmh-source-storage__head");
  const heading = node("div");
  heading.append(node("h2", "Download source storage"), node("p", "Review saved source records and decide when to remove older entries."));
  head.append(heading, refresh);
  const actions = node("div", null, "tmh-source-storage__actions");
  const cancel = node("button", "Cancel cleanup", "v6-btn v6-btn--sm");
  cancel.type = "button";
  cancel.hidden = true;
  actions.append(cancel, cleanup);
  root.append(head, status, content, actions);

  let summary = null;
  let busy = false;
  let disposed = false;
  let activeTaskId = "";
  const setBusy = (value) => {
    busy = value;
    refresh.disabled = value;
    cleanup.disabled = value || !summary || number(summary.expired_sources) === 0;
    root.setAttribute("aria-busy", String(value));
  };
  const card = (label, value, note) => {
    const item = node("div", null, "tmh-source-storage__metric");
    item.append(node("span", label), node("strong", value), node("small", note));
    return item;
  };
  const render = () => {
    content.replaceChildren();
    if (!summary) return;
    const metrics = node("div", null, "tmh-source-storage__metrics");
    metrics.append(
      card("Saved sources", formatCount(summary.total_sources), "Across all categories"),
      card("Within 90 days", formatCount(summary.recent_sources), "Last observed recently"),
      card("Older than 90 days", formatCount(summary.expired_sources), "Eligible for manual deletion"),
      card("Smart App database", summary.database_size_bytes == null ? "Not available" : formatBytes(summary.database_size_bytes), "Main file only; excludes WAL and backups")
    );
    const details = node("div", null, "tmh-source-storage__details");
    details.append(
      node("p", "Age is measured from when a provider last returned the source. Availability checks do not extend this period."),
      node("p", "Sources remain stored and searchable until you choose to delete them. Their availability may have changed; refresh the status before use."),
      node("p", `Oldest observation: ${formatDate(summary.oldest_observed_at)} · Newest observation: ${formatDate(summary.newest_observed_at)}`),
      node("p", "Deleting removes old source records and their links after creating a verified Smart App backup. It does not remove Library items, downloads, queued jobs or video files. SQLite may reuse freed space without shrinking the database file immediately.")
    );
    const breakdown = Array.isArray(summary.providers) ? summary.providers : [];
    if (breakdown.length) {
      const table = node("table", null, "tmh-source-storage__table");
      const caption = node("caption", "Sources by provider");
      const thead = document.createElement("thead");
      const tr = document.createElement("tr");
      for (const label of ["Provider", "Total", "Older than 90 days"]) {
        const th = node("th", label); th.scope = "col"; tr.append(th);
      }
      thead.append(tr);
      const tbody = document.createElement("tbody");
      for (const entry of breakdown) {
        const row = document.createElement("tr");
        const label = node("th", String(entry.provider || "Unknown")); label.scope = "row";
        row.append(label, node("td", formatCount(entry.total)), node("td", formatCount(entry.expired)));
        tbody.append(row);
      }
      table.append(caption, thead, tbody); details.append(table);
    } else {
      details.append(node("p", number(summary.total_sources) ? "Provider breakdown is unavailable." : "No source records are stored yet."));
    }
    content.append(metrics, details);
  };
  const load = async () => {
    if (busy || disposed) return false;
    setBusy(true); status.textContent = "Loading storage summary...";
    try {
      const result = await loadSummary();
      if (disposed) return false;
      if (!result || result.ok === false) throw new Error("Storage summary is unavailable.");
      summary = result; render(); status.textContent = "Storage summary updated.";
      return true;
    } catch (_) {
      summary = null;
      if (!disposed) status.textContent = "Could not load storage summary. Please try again; previously displayed counts may be out of date.";
      return false;
    } finally {
      if (!disposed) setBusy(false);
    }
  };
  refresh.addEventListener("click", load);
  cancel.addEventListener("click", async () => {
    if (!activeTaskId || typeof cancelCleanup !== "function") return;
    cancel.disabled = true;
    try {
      await cancelCleanup(activeTaskId);
      if (!disposed) status.textContent = "Stopping cleanup. Completed batches remain deleted.";
    } catch (_) {
      if (!disposed) status.textContent = "Could not request cancellation. Check Task Monitor.";
    } finally {
      if (!disposed) cancel.disabled = false;
    }
  });
  cleanup.addEventListener("click", async () => {
    if (busy || !summary || !number(summary.expired_sources)) return;
    setBusy(true);
    try {
      const confirmed = await confirmDelete({
        count: number(summary.expired_sources),
        message: `Delete source records older than 90 days? The latest summary contains ${formatCount(summary.expired_sources)} eligible records. Library items and video files are not deleted.`,
      });
      if (!confirmed || disposed) return;
      status.textContent = "Deleting old source records...";
      const result = await deleteExpired({ onUpdate: (task) => {
        if (disposed || !task) return;
        if (task.task_id) activeTaskId = task.task_id;
        cancel.hidden = !activeTaskId || typeof cancelCleanup !== "function";
        if (task.message) status.textContent = task.message;
      }});
      if (!result || result.ok === false) throw new Error("Cleanup failed.");
      summary = null;
      status.textContent = `Deleted ${formatCount(result.deleted)} source record(s).`;
      setBusy(false);
      const loaded = await load();
      const remaining = result.remaining == null ? "" : ` ${formatCount(result.remaining)} older record(s) remain.`;
      if (!disposed) status.textContent = loaded
        ? `Deleted ${formatCount(result.deleted)} source record(s).${remaining} Storage summary updated.`
        : `Deleted ${formatCount(result.deleted)} source record(s).${remaining} Could not refresh the summary.`;
    } catch (error) {
      if (!disposed) {
        summary = null;
        setBusy(false);
        const loaded = await load();
        if (error && error.code === "other_task_active") {
          status.textContent = `${error.activeLabel || "Another task"} is running. Check Task Monitor and try again.`;
        } else {
          status.textContent = loaded
            ? "Cleanup stopped or failed. Completed batches may have been deleted; review the updated summary."
            : "Cleanup stopped or failed. Completed batches may have been deleted; the summary could not be refreshed.";
        }
      }
    } finally {
      activeTaskId = "";
      if (!disposed) { cancel.hidden = true; setBusy(false); }
    }
  });
  return { element: root, load, dispose: () => { disposed = true; } };
}
