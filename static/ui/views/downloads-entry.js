/* Downloads view module (migrated from gui-v6.js with full parity). */
export const DOWNLOADS_VIEW = Object.freeze({
  name: "downloads",
  fallback: "gui-v6.js",
  status: "migrated",
});

// Cloud counters belong to a phase. Older servers leave the inventory
// count at 100% while they check subtitles.
export function taskDisplay(task) {
  const total = Number(task.total) || 0;
  const current = Number(task.current) || 0;
  const cloud = task.running && ["sync_torbox", "auto_import_torbox", "retry_builtin_cloud"].includes(task.task_type);
  const message = task.message || task.task_type || "No background task is running.";
  if (!cloud) {
    if (task.task_type === "batch_subtitle" && task.running) {
      const elapsed = Number(task.elapsed_seconds) || 0;
      const seconds = task.stage_remaining_seconds;
      const estimate = Number.isFinite(seconds) && seconds >= 0
        ? (seconds < 60 ? "less than 1 minute" : `about ${Math.ceil(seconds / 60)} min`)
        : "still estimating";
      return { label: "Searching subtitles", detail: `${message} · ${Math.floor(elapsed / 60)}m ${elapsed % 60}s elapsed · Estimated remaining: ${estimate}`, current, total };
    }
    return { label: message, detail: message, current, total };
  }
  const elapsed = Number(task.elapsed_seconds) || 0;
  const idle = Number(task.idle_seconds) || 0;
  const timing = elapsed ? " · " + Math.floor(elapsed / 60) + "m " + elapsed % 60 + "s elapsed" : "";
  const quiet = idle >= 30 ? " · Last update " + idle + "s ago" : "";
  const seconds = task.stage_remaining_seconds;
  const estimate = Number.isFinite(seconds) && seconds >= 0
    ? " · Estimated time for this stage: " + (seconds < 60 ? "less than 1 minute" : "about " + Math.ceil(seconds / 60) + " min")
    : " · Estimating time for this stage";
  if (total && current >= total) {
    return {
      label: "Sync still running",
      detail: "File count reached. Cloud sync is still running. Waiting for the next update." + timing + quiet,
      current: 0, total: 0,
    };
  }
  const label = task.stage || "Cloud sync";
  return { label, detail: label + " · " + message + timing + quiet + (task.stage && total > 0 ? estimate : ""), current, total };
}

const ACTIVE_LOCAL_STATUSES = new Set(["queued", "downloading", "starting", "running", "retrying"]);
const PENDING_LIBRARY_STATUSES = new Set([
  "queued", "validating", "identified", "registering",
  "metadata", "classification", "cover", "subtitle", "running",
]);

export function hasActiveDownloadsWork(downloadsState, globalTask) {
  const d = downloadsState || {};
  const watch = d.watch || {};
  if (Number(watch.active_count || 0) > 0) return true;
  if (Array.isArray(watch.active) && watch.active.length > 0) return true;
  if (Array.isArray(watch.syncing) && watch.syncing.length > 0) return true;
  if (d.task && d.task.running) return true;
  if (globalTask && globalTask.running) return true;
  const queue = Array.isArray(d.queue) ? d.queue : [];
  if (queue.some((job) => {
    const status = String((job && job.status) || "").toLowerCase();
    const libStatus = String((job && job.library_status) || "").toLowerCase();
    return ACTIVE_LOCAL_STATUSES.has(status) || PENDING_LIBRARY_STATUSES.has(libStatus);
  })) return true;
  const library = Array.isArray(d.library) ? d.library : [];
  if (library.some((task) => PENDING_LIBRARY_STATUSES.has(String((task && task.status) || "").toLowerCase()))) {
    return true;
  }
  return false;
}

export function downloadsSnapshotKey(downloadsState, globalTask) {
  const d = downloadsState || {};
  return JSON.stringify({
    watch: d.watch || null,
    task: d.task || globalTask || null,
    queue: Array.isArray(d.queue) ? d.queue : [],
    library: Array.isArray(d.library) ? d.library : [],
    error: d.error || "",
    taskStatusKnown: Boolean(d.taskStatusKnown),
  });
}

export async function loadDownloadsView(ctx) {
  const {
    state, api, syncTaskChip, startTaskWatch, render,
    startDownloadsPoll, stopDownloadsPoll,
  } = ctx;
  if (state.downloads.loading) return;
  state.downloads.loading = true;
  const prevKey = state.downloads.snapshotKey || "";
  const jobs = await Promise.allSettled([
    api("/api/torbox/watch-status?consume_imported=0"),
    api("/api/tasks"),
    api("/api/roxxy/local/queue"),
    api("/api/roxxy/library-queue"),
  ]);
  const [watch, task, queue, library] = jobs;
  if (watch.status === "fulfilled") state.downloads.watch = watch.value;
  state.downloads.taskStatusKnown = task.status === "fulfilled";
  if (task.status === "fulfilled") {
    state.downloads.task = task.value.task || null;
    if (task.value.task) state.task = task.value.task;
    syncTaskChip();
    if (state.task && state.task.running) startTaskWatch();
  }
  if (queue.status === "fulfilled") state.downloads.queue = queue.value.jobs || [];
  if (library.status === "fulfilled") state.downloads.library = library.value.tasks || [];
  const failures = jobs.filter((x) => x.status === "rejected");
  state.downloads.error = failures.length
    ? (failures.length === jobs.length ? "Failed to load download status." : `${failures.length} status sources failed to load.`)
    : "";
  state.downloads.loading = false;
  state.downloads.lastLoaded = Date.now();
  const nextKey = downloadsSnapshotKey(state.downloads, state.task);
  state.downloads.snapshotKey = nextKey;
  if (state.view === "downloads") {
    if (nextKey !== prevKey || !state.downloads.taskStatusKnown) render();
    if (hasActiveDownloadsWork(state.downloads, state.task)) {
      if (typeof startDownloadsPoll === "function") startDownloadsPoll();
    } else if (typeof stopDownloadsPoll === "function") {
      stopDownloadsPoll();
    }
  } else if (typeof stopDownloadsPoll === "function") {
    stopDownloadsPoll();
  }
}

function torboxStateLabel(item) {
  const state = String((item && item.download_state) || "").trim().toLowerCase();
  const labels = {
    queued: "Queued",
    downloading: "Downloading",
    processing: "Preparing files — waiting for TorBox to make them available",
    uploading: "Finalizing",
    completed: "Completed",
    paused: "Paused",
    error: "Failed",
    failed: "Failed",
    deleted: "Removed",
  };
  return labels[state] || (state ? state.charAt(0).toUpperCase() + state.slice(1) : "Queued");
}

function buildTorboxPanel(ctx) {
  const {
    state, el, progressBar, normalizeProgress, numberLabel, panel, row, pill, stageChips,
    confirmDialog, api, jsonBody, toast, loadDownloads, runAsyncAction,
  } = ctx;
  const data = state.downloads.watch;
  const active = data && Array.isArray(data.active) ? data.active : [];
  const syncing = data && Array.isArray(data.syncing) ? data.syncing : [];
  const imported = data && Array.isArray(data.newly_imported) ? data.newly_imported : [];
  const rows = [];
  for (const item of active) {
    const finished = Boolean(item.finished);
    const label = torboxStateLabel(item);
    const cancelButton = finished
      ? el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Cancel", disabled: true })
      : el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Cancel",
        onclick: async (e) => {
          const btn = e.currentTarget;
          if (!await confirmDialog({
            title: "Cancel download",
            message: "Cancel this download and stop monitoring it? The TorBox cloud download will be deleted.",
            confirmLabel: "Cancel download",
          })) return;
          try {
            await runAsyncAction(btn, async () => {
              await api(
                `/api/torbox/watch/${encodeURIComponent(item.kind || "torrent")}/${encodeURIComponent(item.item_id || "")}/cancel`,
                jsonBody({})
              );
              toast("Download cancelled.");
              loadDownloads();
            }, { busyText: "Cancelling..." });
          } catch (err) {
            toast(`Failed to cancel: ${err.message}`);
          }
        },
      });
    rows.push(row(
      item.title || "TorBox item",
      [item.source_label, item.category, (item.kind || "").toUpperCase(), label].filter(Boolean).join(" · "),
      el("div", { class: "v6-row__meter" },
        progressBar(normalizeProgress(item.progress)),
        el("span", { class: "v6-meterline__val", text: `${Math.round(normalizeProgress(item.progress))}%` }),
        cancelButton
      )
    ));
  }
  for (const item of syncing) {
    const chips = stageChips(item.stages);
    rows.push(row(
      item.title || "TorBox item",
      [item.source_label, item.category, item.library_stage || "import", item.library_message || "Preparing Library..."].filter(Boolean).join(" · "),
      chips ? el("div", null, pill("running"), chips) : pill("running")
    ));
  }
  for (const item of imported) {
    const skipped = item.library_stage === "skipped" || item.skipped;
    const chips = stageChips(item.stages);
    rows.push(row(
      item.title || "New item",
      [item.source_label, item.category, item.library_message || "Newly imported to Library"].filter(Boolean).join(" · "),
      chips ? el("div", null, skipped ? pill("failed") : pill("completed"), chips) : (skipped ? pill("failed") : pill("completed"))
    ));
  }
  return panel(
    "TorBox Cloud",
    [],
    rows.length ? el("div", { class: "v6-rowlist" }, ...rows) : el("p", { class: "v6-panel__empty", text: "No TorBox downloads monitored right now." }),
    `${numberLabel(data ? data.active_count || 0 : 0)} active`
  );
}

function buildLocalQueuePanel(ctx) {
  const {
    state, el, progressBar, normalizeProgress, numberLabel,
    panel, row, pill, stageChips, confirmDialog, api, jsonBody, toast,
    ROXXY_CANCELABLE, loadDownloads, runAsyncAction,
  } = ctx;
  const jobs = Array.isArray(state.downloads.queue) ? state.downloads.queue : [];
  const activeJobs = jobs.filter((job) => ["queued", "downloading", "starting"].includes(String(job.status || "").toLowerCase()));
  const failedJobs = jobs.filter((job) => String(job.status || "").toLowerCase() === "failed");
  const rows = jobs.map((job) => {
    const status = String(job.status || "idle").toLowerCase();
    const attempts = Number(job.attempts) || 0;
    const progress = normalizeProgress(job.progress);
    const trailing = el("div", { class: "v6-row__meter" },
      pill(status),
      status === "downloading" || (progress > 0 && progress < 100)
        ? el("div", { class: "v6-meterline" },
          progressBar(progress),
          el("span", { class: "v6-meterline__val", text: `${Math.round(progress)}%` })
        )
        : null,
      ROXXY_CANCELABLE.has(status)
        ? el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Cancel",
          onclick: async (e) => {
            const btn = e.currentTarget;
            if (!await confirmDialog({
              title: "Cancel download",
              message: "Cancel this download? The downloader process will stop.",
              confirmLabel: "Cancel download",
            })) return;
             try {
               await runAsyncAction(btn, async () => {
                 await api(`/api/roxxy/local/cancel/${encodeURIComponent(job.id)}`, jsonBody({}));
                 toast("Download cancelled.");
                 loadDownloads();
               }, { busyText: "Cancelling..." });
             } catch (err) {
               toast(`Failed to cancel: ${err.message}`);
             }
          },
        })
        : null,
      status === "failed" && attempts < 3
        ? el("button", {
          class: "v6-btn v6-btn--sm", type: "button",
          text: attempts ? `Retry (${attempts}/3)` : "Retry",
          onclick: async (e) => {
            const btn = e.currentTarget;
             try {
               await runAsyncAction(btn, async () => {
                 await api(`/api/roxxy/local/retry/${job.id}`, jsonBody({}));
                 toast("Download retried");
                 loadDownloads();
               }, { busyText: "Retrying..." });
             } catch (err) {
               toast(err.message);
             }
          },
        })
        : null,
      status === "failed" && attempts >= 3
        ? el("span", { class: "v6-panel__note", text: "Retry limit reached (3)" })
        : null
    );
    return row(
      job.title || job.filename || "Local download",
      [
        job.filename,
        job.engine_active || job.engine,
        job.message,
        attempts ? `Attempt ${attempts}/3` : "",
        job.library_status ? `Library: ${job.library_status}` : "",
        job.library_message || "",
      ].filter(Boolean).join(" · "),
      trailing
    );
  });
  return panel(
    "Local downloads",
    [el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Clear history",
      disabled: !jobs.length,
      onclick: async (event) => {
        if (!await confirmDialog({
          title: "Clear history",
          message: "Clear finished local download history? Active jobs are kept.",
          confirmLabel: "Clear",
          danger: false,
        })) return;
        try {
          await runAsyncAction(event.currentTarget, async () => {
            const data = await api("/api/roxxy/local/clear", jsonBody({}));
            toast(`History cleared (${data.removed || 0} jobs)`);
            loadDownloads();
          }, { busyText: "Clearing..." });
        } catch (err) { toast(err.message); }
      },
    })],
    rows.length ? el("div", { class: "v6-rowlist" }, ...rows) : el("p", { class: "v6-panel__empty", text: "No local downloads in this session yet." }),
    `${numberLabel(activeJobs.length)} active · ${numberLabel(failedJobs.length)} failed · ${numberLabel(jobs.length)} jobs`
  );
}

function buildLibraryQueuePanel(ctx) {
  const { state, el, formatBytes, numberLabel, panel, row, pill, stageChips } = ctx;
  const tasks = Array.isArray(state.downloads.library) ? state.downloads.library : [];
  const rows = tasks.slice(0, 12).map((task) => {
    const chips = stageChips(task.stages);
    return row(
      task.title || task.file_name || "Library task",
      [task.jav_code || task.code_id || "", formatBytes(task.file_size), task.message || task.error_message || ""].filter(Boolean).join(" · "),
      chips ? el("div", null, pill(task.status || "idle"), chips) : pill(task.status || "idle")
    );
  });
  return panel(
    "Library queue (D1/D2/D3)",
    [],
    rows.length ? el("div", { class: "v6-rowlist" }, ...rows) : el("p", { class: "v6-panel__empty", text: "No Library tasks yet." }),
    `${numberLabel(tasks.length)} tasks`
  );
}

function dashboardIcon(name) {
  const paths = {
    cover: "M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z",
    metadata: "M12 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2zM19 16v4m-2-2h4",
    subtitles: "M3 12h4l3-7 4 14 3-7h4",
  };
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", paths[name] || paths.cover);
  svg.append(path);
  return svg;
}

function builtinInspectionPanel(ctx, task) {
  const { el, panel, numberLabel } = ctx;
  const progress = task && task.builtin_progress;
  const groups = [["cover", "Cover", "Artwork included with videos"], ["metadata", "Metadata", "Video and supplied details"], ["subtitles", "Subtitles", "Embedded and supplied files"]];
  const rows = groups.map(([key, label, description]) => {
    const item = (progress && progress[key]) || {};
    const total = Math.max(0, Number(item.total) || 0);
    const checked = Math.min(total, Math.max(0, Number(item.checked) || 0));
    const count = total ? `${numberLabel(checked)} of ${numberLabel(total)}` : "No checks yet";
    const skippedText = Number(item.skipped) > 0 ? ` · ${numberLabel(item.skipped)} unchanged` : "";
    const detail = `${numberLabel(item.found || 0)} found · ${numberLabel(item.not_found || 0)} not found · ${numberLabel(item.failed || 0)} could not be checked${skippedText}`;
    return el("div", { class: "tmh-inspection__row" },
      el("div", { class: "tmh-inspection__top" },
        el("span", { class: "tmh-dashboard-icon" }, dashboardIcon(key)),
        el("div", { class: "tmh-inspection__name" }, el("strong", { text: label }), el("small", { text: description })),
        el("div", { class: "tmh-inspection__count" }, el("strong", { text: total ? `${Math.round(100 * checked / total)}%` : "—" }), el("small", { text: count }))),
      el("progress", { class: "tmh-inspection__meter", max: String(total || 1), value: String(checked), "aria-label": `${label}: ${count}` }),
      el("p", { class: "tmh-inspection__detail", text: progress ? detail : task && task.task_type === "batch_subtitle" ? "Not part of this subtitle search" : "Waiting for inspection results" }));
  });
  const details = el("details", { class: "tmh-inspection-details" },
    el("summary", { text: "View details" }),
    el("p", { text: "The checks run together for each video. A completed check does not mean an item was found. Found counts include embedded details and supplied files; failed checks remain unknown." }));
  return panel("What we are checking", [], el("div", { class: "tmh-inspection-wrap" },
    el("div", { class: "tmh-inspection-bar" },
      el("p", { class: "tmh-inspection__intro", text: "Progress for details included with your videos" }),
      details
    ),
    el("div", { class: "tmh-inspection" }, ...rows),
    !progress ? el("p", { class: "tmh-inspection__footnote", text: task && task.task_type === "batch_subtitle" ? "These cards describe built-in checks during Scan local or Sync cloud, not external subtitle search." : task && task.running ? "Inspection results appear after videos are discovered." : "Run Scan local or Sync cloud to see inspection results." }) : null));
}

function recentActivityPanel(ctx, task) {
  const { el, panel } = ctx;
  const logs = Array.isArray(task && task.logs) ? task.logs : [];
  const rows = logs.slice(-4).map(line => {
    const match = String(line).match(/^\[([^\]]+)\]\s*(.*)$/);
    return el("div", { class: "tmh-activity-row" },
      el("time", { text: match ? match[1] : "—" }),
      el("span", { text: match ? match[2] : String(line) }));
  });
  return panel("Recent activity", [el("button", {
    class: "tmh-text-action", type: "button", text: "View task log",
    onclick: () => document.getElementById("tmh-full-task-log")?.scrollIntoView({ behavior: "smooth", block: "start" }),
  })], el("div", null,
    el("p", { class: "v6-panel__note", text: "Latest events from the current or most recent task" }),
    rows.length ? el("div", { class: "tmh-activity-list" }, ...rows) : el("p", { class: "v6-panel__empty", text: "No task activity yet." })));
}

function watchWhileWaitingPanel(ctx) {
  const { el, panel, showView } = ctx;
  return panel("Make the wait yours", [], el("div", { class: "tmh-watch-card" },
    el("span", { class: "tmh-watch-icon", "aria-hidden": "true", text: "▶" }),
    el("div", { class: "tmh-watch-card__body" },
      el("strong", { class: "tmh-watch-card__title", text: "Keep watching while tasks run" }),
      el("p", { class: "v6-panel__note", text: "Your library stays ready to browse and play even during scans or syncs." }),
      el("div", { class: "tmh-watch-card__actions" },
        el("button", { class: "v6-btn v6-btn--sm tmh-action-secondary", type: "button", text: "▶  Browse catalog", onclick: () => showView("library") }),
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Series", onclick: () => showView("series") })
      )
    )
  ));
}

function taskStatusText(task) {
  const status = String((task && task.status) || "").toLowerCase();
  if (status === "cancelling") return "Stopping...";
  if (status === "cancelled") return "Cancelled by user — saved changes were kept.";
  if (status === "failed") return task.error || task.message || "Failed";
  if (status === "completed") return task.message || "Completed";
  return task.stage || task.message || status || "Running";
}

function buildTaskMonitorPanel(ctx) {
  const { state, el, panel, pill, progressBar, pct, numberLabel, api, jsonBody, toast, loadDownloads } = ctx;
  const task = state.task || {};
  const active = Array.isArray(task.tasks) && task.tasks.length
    ? task.tasks
    : (task.running ? [task] : []);
  const recent = Array.isArray(task.recent) ? task.recent.slice(0, 5) : [];
  const cancel = async (event, item) => {
    const btn = event.currentTarget;
    btn.disabled = true;
    btn.textContent = "Stopping...";
    try {
      const data = await api(`/api/tasks/${encodeURIComponent(item.task_id)}/cancel`, jsonBody({}));
      if (data.task) {
        const list = Array.isArray(state.task && state.task.tasks) ? state.task.tasks : [];
        const index = list.findIndex((row) => row.task_id === data.task.task_id);
        if (index >= 0) list[index] = data.task;
      }
      toast("Stopping task; saved changes will be kept.", "warn");
      await loadDownloads();
    } catch (error) {
      btn.disabled = false;
      btn.textContent = "Cancel";
      toast(error.message, "error");
    }
  };
  const rows = active.map((item) => {
    const total = Math.max(0, Number(item.total) || 0);
    const current = Math.min(total, Math.max(0, Number(item.current) || 0));
    const elapsed = Number(item.elapsed_seconds) || 0;
    const idle = Number(item.idle_seconds) || 0;
    const logs = Array.isArray(item.logs) ? item.logs.slice(-5) : [];
    return el("div", { class: "tmh-task-monitor__item", "data-task-id": item.task_id || "" },
      el("div", { class: "tmh-task-monitor__head" },
        el("strong", { text: item.label || item.task_type || "Background task" }),
        pill(item.cancel_requested ? "cancelling" : (item.status || "running"))),
      el("p", { class: "v6-panel__note", text: taskStatusText(item) }),
      el("div", { class: "v6-inline tmh-task-monitor__meta" },
        el("span", { text: `${item.task_type || "task"} · ${Math.floor(elapsed / 60)}m ${elapsed % 60}s` }),
        total > 0 ? el("span", { text: `${numberLabel(current)}/${numberLabel(total)}` }) : null,
        idle >= 30 ? el("span", { class: "tmh-task-monitor__idle", text: `No update for ${idle}s` }) : null),
      total > 0 ? progressBar(pct(current, total)) : null,
      item.cancellable && !item.cancel_requested
        ? el("button", {
          class: "v6-btn v6-btn--sm v6-btn--danger", type: "button", text: "Cancel",
          onclick: (event) => cancel(event, item),
        })
        : item.cancel_requested
          ? el("span", { class: "v6-panel__note", text: "Waiting for the active step to stop..." })
          : null,
      logs.length
        ? el("details", { class: "tmh-task-monitor__logs" },
          el("summary", { text: "Log" }),
          el("pre", { class: "v6-task-log", text: logs.join("\n") }))
        : null
    );
  });
  const recentRows = recent.map((item) => el("div", { class: "tmh-task-monitor__recent", "data-task-id": item.task_id || "" },
    el("span", { text: item.label || item.task_type || "Task" }),
    pill(String(item.status || "completed").toLowerCase()),
    el("span", { class: "v6-panel__note", text: taskStatusText(item) })));
  return panel(
    "Task Monitor",
    [el("span", { class: "v6-panel__note", text: `${numberLabel(active.length)} running` })],
    el("div", { class: "tmh-task-monitor" },
      rows.length
        ? el("div", { class: "tmh-task-monitor__list" }, ...rows)
        : el("p", { class: "v6-panel__empty", text: "No background tasks running." }),
      recentRows.length
        ? el("div", { class: "tmh-task-monitor__history" }, el("h3", { text: "Recent tasks" }), ...recentRows)
        : null)
  );
}

export function renderDownloadsView(host, ctx) {
  const {
    state, el, progressBar, numberLabel, pct,
    dashWrap, dashHead, dashGrid, dashCol, miniStats, miniStat, panel, pill,
    TASKS, runTask, loadDownloads, showView, api, jsonBody, toast,
  } = ctx;
  if (!state.downloads.lastLoaded && !state.downloads.loading) loadDownloads();

  const d = state.downloads;
  if (!d.lastLoaded || !d.taskStatusKnown) {
    const loading = !d.lastLoaded || d.loading;
    const layout = dashWrap(
      dashHead("Activity and downloads", "Follow library scans, cloud sync and downloads in one place.", []),
      panel("Background tasks", [], el("div", null,
        loading
          ? el("p", { class: "v6-panel__note v6-inline", role: "status", "aria-live": "polite" },
            el("span", { class: "v6-spinner", "aria-hidden": "true" }),
            el("span", { text: "Loading task status... Please wait." }))
          : el("p", { class: "v6-panel__note", role: "alert", text: "Unable to load task status. Try again before starting a task." }),
        !loading ? el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Retry", onclick: () => { loadDownloads(); ctx.render(); } }) : null
      ))
    );
    host.append(layout);
    return;
  }
  const task = state.task || d.task || {};
  const display = taskDisplay(task);
  const queue = Array.isArray(d.queue) ? d.queue : [];
  const library = Array.isArray(d.library) ? d.library : [];
  const watch = d.watch || {};
  const activeCount = Number(watch.active_count || 0);
  const localActive = queue.filter((job) => ["queued", "downloading", "starting"].includes(String(job.status || "").toLowerCase())).length;
  const localFailed = queue.filter((job) => String(job.status || "").toLowerCase() === "failed").length;
  const running = Boolean(task && task.running);

  const summaryStats = miniStats(
    miniStat(numberLabel(activeCount), "TorBox active", "Cloud queue"),
    miniStat(numberLabel(localActive), "Local active", `${numberLabel(queue.length)} ${queue.length === 1 ? "job" : "jobs"}`),
    miniStat(numberLabel(localFailed), "Local failed", `${numberLabel(library.length)} Library`),
    miniStat(running ? "Running" : "Idle", "Background task", task.task_type || "none")
  );
  summaryStats.classList.add("tmh-dash-kpis");

  const layout = dashWrap(
    dashHead(
      "Dashboard",
      "Follow library scans, cloud sync and downloads in one place.",
      // F16: the task launchers live once, in the Background tasks panel.
      // The header used to repeat Enrich and Fetch Subtitles under different
      // labels, so the same job had two entry points with two names.
      [
        el("button", { class: "v6-btn v6-btn--sm tmh-action-secondary", type: "button", text: "Refresh", onclick: () => loadDownloads() }),
      ]
    ),
    d.error ? el("p", { class: "v6-panel__note tmh-dash-alert", role: "alert", text: d.error }) : null,
    summaryStats,
    dashGrid(
      dashCol(
        panel("Background tasks", [running
          ? el("span", { class: "v6-inline" },
            el("span", { class: "v6-spinner", "aria-hidden": "true" }),
            pill("running"))
          : pill("idle")], el("div", null,
          el("div", { class: "tmh-task-headline" },
            el("strong", {
              text: running
                ? display.label
                : /fail|error|gagal/i.test(String(task.message || ""))
                  ? "Last task failed"
                  : task.task_type === "batch_subtitle"
                    ? "Subtitle search finished"
                    : task.task_type && !["idle", "none"].includes(String(task.task_type).toLowerCase()) && state.items.length > 0
                      ? "Your library is ready"
                      : "No background task has run yet",
            }),
            display.total > 0 ? el("span", { text: `${Math.round(pct(display.current, display.total))}%` }) : null),
          el("p", { class: "v6-panel__note", text: display.detail }),
          running ? el("p", { class: "v6-panel__note", text: "Please wait until this task finishes before starting another. You can browse your catalog and watch available videos while it runs." }) : el("p", { class: "v6-panel__note", text: "Scan and sync read your videos and included details. Afterward, use Enrich metadata or Search subtitles to find additional information from configured providers." }),
          display.total > 0
            ? el("div", { class: "v6-meterline" },
              progressBar(task.stage ? Math.min(99, pct(display.current, display.total)) : pct(display.current, display.total)),
              el("span", { class: "v6-meterline__val", text: `${numberLabel(task.current || 0)}/${numberLabel(task.total)}` }))
            : null,
          running && task.cancellable ? el("button", {
            class: "v6-btn v6-btn--sm v6-btn--danger", type: "button", text: task.cancel_requested ? "Stopping..." : "Cancel task",
            disabled: Boolean(task.cancel_requested),
            onclick: async (event) => {
              event.currentTarget.disabled = true;
              try {
                const result = await api(`/api/tasks/${encodeURIComponent(task.task_id)}/cancel`, jsonBody({}));
                state.task = result.task || state.task;
                await loadDownloads();
              } catch (error) {
                event.currentTarget.disabled = false;
                toast(error.message);
              }
            },
          }) : null,
          running && task.cancellable ? el("p", { class: "v6-panel__note", text: "Stopping waits for active requests. Changes already saved will remain." }) : null,
          el("section", { class: "tmh-monitor-actions", "aria-label": "Library tasks" },
            el("h3", { text: "Library tasks" }),
            el("p", { class: "v6-panel__note", text: "After scanning, enrich metadata first, then find subtitles." }),
            el("div", { class: "tmh-task-group" },
              el("div", { class: "v6-chips v6-chips--tasks" },
                ...[["enrich", "Enrich metadata"], ["subtitle", "Find subtitles"]].map(([key, label]) => el("button", {
                  class: "v6-btn v6-btn--sm " + (key === "enrich" ? "tmh-action-primary" : "tmh-action-secondary"), type: "button", text: label,
                  disabled: running, title: running ? "Wait for the current task to finish" : null, onclick: () => runTask(key),
                }))
              )
            ),
            el("div", { class: "tmh-task-group" },
              el("h3", { text: "Scan and sync" }),
              el("label", { class: "v6-toggle-row" },
                el("input", {
                  type: "checkbox",
                  checked: Boolean(state.downloads.refreshExisting),
                  onchange: (event) => {
                    state.downloads.refreshExisting = event.currentTarget.checked;
                  },
                }),
                el("span", { text: "Refresh existing metadata too" })
              ),
              el("p", { class: "v6-panel__note", text: "Off by default: existing Library items are skipped. When enabled, Sync Cloud re-checks their metadata, supplied subtitles and classification verdicts. Manual locks are preserved." }),
              el("div", { class: "v6-chips v6-chips--tasks" },
                ...["sync", "scan", "retryCloud"].map((key) => el("button", {
                  class: "v6-btn v6-btn--sm", type: "button", text: TASKS[key].label,
                  disabled: running,
                  onclick: () => runTask(key, key === "sync" ? { refresh_existing: Boolean(state.downloads.refreshExisting) } : undefined),
                }))
              )
            ),
            el("div", { class: "tmh-task-group" },
              el("h3", { text: "Advanced metadata" }),
              el("div", { class: "v6-chips v6-chips--tasks" },
                ...["classify", "enrichFilmAdult", "dsCatalog", "selectedKeywords"].map((key) => el("button", {
                  class: "v6-btn v6-btn--sm", type: "button", text: TASKS[key].label,
                  disabled: running, onclick: () => runTask(key),
                }))
              )
            )
          )
        ), running ? "active" : ""),
        builtinInspectionPanel(ctx, task),
        panel("Task log", [], (task && Array.isArray(task.logs) && task.logs.length)
          ? el("pre", { class: "v6-task-log", text: task.logs.slice(-14).join("\n") })
          : el("p", { class: "v6-panel__empty", text: "No task log yet." })),
        buildTaskMonitorPanel(ctx)
      ),
      dashCol(
        buildTorboxPanel(ctx),
        buildLibraryQueuePanel(ctx),
        buildLocalQueuePanel(ctx)
      )
    )
  );
  layout.classList.add("v6-activity-flow");
  const taskColumn = layout.querySelector(".v6-dash__grid > .v6-dash__col");
  const taskActions = taskColumn && taskColumn.querySelector(".tmh-monitor-actions");
  if (taskActions) {
    taskActions.querySelector("h3")?.remove();
    taskColumn.insertBefore(panel("Library tasks", [], taskActions), taskColumn.children[2] || null);
  }
  if (taskColumn) {
    const grid = taskColumn.parentElement;
    const hero = taskColumn.children[0];
    const inspection = taskColumn.children[1];
    if (hero && inspection && grid) {
      hero.classList.add("tmh-task-hero");
      if (running) hero.classList.add("is-running");
      const heroBody = hero.querySelector(".v6-panel__body");
      const main = heroBody && heroBody.firstElementChild;
      if (heroBody && main) {
        main.classList.add("tmh-task-main");
        const seconds = task.stage_remaining_seconds;
        const estimate = running && task.stage && Number.isFinite(seconds) && seconds >= 0
          ? (seconds < 60 ? "Less than 1 minute estimated for this stage" : `About ${Math.ceil(seconds / 60)} min estimated for this stage`)
          : running ? "Estimating time for this stage" : "Start a task to see its progress.";
        const status = running ? (Number(task.idle_seconds || 0) >= 30 ? "Waiting for an update" : "Task in progress") : "No task running";
        heroBody.append(el("aside", { class: "tmh-task-stage" + (running ? " is-running" : ""), "aria-label": "Current task stage" },
          el("span", { class: "tmh-task-stage__status", text: status }),
          el("span", { class: "tmh-task-stage__label", text: "Current stage" }),
          el("strong", { text: running ? (task.stage || display.label) : "Ready" }),
          el("p", { text: estimate })));
      }
      inspection.classList.add("tmh-inspection-section");
      layout.insertBefore(hero, grid);
      layout.insertBefore(inspection, grid);
      const activity = el("div", { class: "tmh-dashboard-activity" }, recentActivityPanel(ctx, task), watchWhileWaitingPanel(ctx));
      layout.insertBefore(activity, grid);
      const taskLog = Array.from(taskColumn.querySelectorAll(":scope > .v6-panel")).find(node => node.querySelector(".v6-panel__title")?.textContent === "Task log");
      if (taskLog) {
        taskLog.id = "tmh-full-task-log";
        taskLog.classList.add("tmh-task-log-panel");
      }
    }
  }
  host.append(layout);
}
