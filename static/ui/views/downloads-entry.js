/* Downloads view module (migrated from gui-v6.js with full parity). */
export const DOWNLOADS_VIEW = Object.freeze({
  name: "downloads",
  fallback: "gui-v6.js",
  status: "migrated",
});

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
    api("/api/task/status"),
    api("/api/roxxy/local/queue"),
    api("/api/roxxy/library-queue"),
  ]);
  const [watch, task, queue, library] = jobs;
  if (watch.status === "fulfilled") state.downloads.watch = watch.value;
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
    ? (failures.length === jobs.length ? "Gagal memuat status unduhan." : `${failures.length} sumber status gagal dimuat.`)
    : "";
  state.downloads.loading = false;
  state.downloads.lastLoaded = Date.now();
  const nextKey = downloadsSnapshotKey(state.downloads, state.task);
  state.downloads.snapshotKey = nextKey;
  if (state.view === "downloads") {
    if (nextKey !== prevKey) render();
    if (hasActiveDownloadsWork(state.downloads, state.task)) {
      if (typeof startDownloadsPoll === "function") startDownloadsPoll();
    } else if (typeof stopDownloadsPoll === "function") {
      stopDownloadsPoll();
    }
  } else if (typeof stopDownloadsPoll === "function") {
    stopDownloadsPoll();
  }
}

function buildTorboxPanel(ctx) {
  const { state, el, progressBar, normalizeProgress, numberLabel, panel, row, pill, stageChips } = ctx;
  const data = state.downloads.watch;
  const active = data && Array.isArray(data.active) ? data.active : [];
  const syncing = data && Array.isArray(data.syncing) ? data.syncing : [];
  const imported = data && Array.isArray(data.newly_imported) ? data.newly_imported : [];
  const rows = [];
  for (const item of active) {
    rows.push(row(
      item.title || "TorBox item",
      [item.source_label, item.category, (item.kind || "").toUpperCase(), item.download_state || "queued"].filter(Boolean).join(" · "),
      el("div", { class: "v6-row__meter" },
        progressBar(normalizeProgress(item.progress)),
        el("span", { class: "v6-meterline__val", text: `${Math.round(normalizeProgress(item.progress))}%` })
      )
    ));
  }
  for (const item of syncing) {
    const chips = stageChips(item.stages);
    rows.push(row(
      item.title || "TorBox item",
      [item.source_label, item.category, item.library_stage || "import", item.library_message || "Menyiapkan Library..."].filter(Boolean).join(" · "),
      chips ? el("div", null, pill("running"), chips) : pill("running")
    ));
  }
  for (const item of imported) {
    const skipped = item.library_stage === "skipped" || item.skipped;
    const chips = stageChips(item.stages);
    rows.push(row(
      item.title || "Item baru",
      [item.source_label, item.category, item.library_message || "Baru diimpor ke Library"].filter(Boolean).join(" · "),
      chips ? el("div", null, skipped ? pill("failed") : pill("completed"), chips) : (skipped ? pill("failed") : pill("completed"))
    ));
  }
  return panel(
    "TorBox Cloud",
    [],
    rows.length ? el("div", { class: "v6-rowlist" }, ...rows) : el("p", { class: "v6-panel__empty", text: "Tidak ada unduhan TorBox yang dipantau saat ini." }),
    `${numberLabel(data ? data.active_count || 0 : 0)} aktif`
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
          class: "v6-btn v6-btn--sm", type: "button", text: "Batal",
          onclick: async (e) => {
            const btn = e.currentTarget;
            if (!await confirmDialog({
              title: "Batalkan unduhan",
              message: "Batalkan unduhan ini? Proses downloader dihentikan.",
              confirmLabel: "Batalkan unduhan",
            })) return;
             try {
               await runAsyncAction(btn, async () => {
                 await api(`/api/roxxy/local/cancel/${encodeURIComponent(job.id)}`, jsonBody({}));
                 toast("Download dibatalkan.");
                 loadDownloads();
               }, { busyText: "Membatalkan..." });
             } catch (err) {
               toast(`Gagal membatalkan: ${err.message}`);
             }
          },
        })
        : null,
      status === "failed" && attempts < 3
        ? el("button", {
          class: "v6-btn v6-btn--sm", type: "button",
          text: attempts ? `Coba ulang (${attempts}/3)` : "Coba ulang",
          onclick: async (e) => {
            const btn = e.currentTarget;
             try {
               await runAsyncAction(btn, async () => {
                 await api(`/api/roxxy/local/retry/${job.id}`, jsonBody({}));
                 toast("Download dicoba ulang");
                 loadDownloads();
               }, { busyText: "Mengulang..." });
             } catch (err) {
               toast(err.message);
             }
          },
        })
        : null,
      status === "failed" && attempts >= 3
        ? el("span", { class: "v6-panel__note", text: "Batas 3 percobaan" })
        : null
    );
    return row(
      job.title || job.filename || "Unduhan lokal",
      [
        job.filename,
        job.engine_active || job.engine,
        job.message,
        attempts ? `Percobaan ${attempts}/3` : "",
        job.library_status ? `Library: ${job.library_status}` : "",
        job.library_message || "",
      ].filter(Boolean).join(" · "),
      trailing
    );
  });
  return panel(
    "Unduhan lokal",
    [el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Bersihkan riwayat",
      disabled: !jobs.length,
      onclick: async (event) => {
        if (!await confirmDialog({
          title: "Bersihkan riwayat",
          message: "Bersihkan riwayat unduhan lokal yang sudah selesai? Job aktif tetap dipertahankan.",
          confirmLabel: "Bersihkan",
          danger: false,
        })) return;
        try {
          await runAsyncAction(event.currentTarget, async () => {
            const data = await api("/api/roxxy/local/clear", jsonBody({}));
            toast(`Riwayat dibersihkan (${data.removed || 0} job)`);
            loadDownloads();
          }, { busyText: "Membersihkan..." });
        } catch (err) { toast(err.message); }
      },
    })],
    rows.length ? el("div", { class: "v6-rowlist" }, ...rows) : el("p", { class: "v6-panel__empty", text: "Belum ada unduhan lokal di sesi ini." }),
    `${numberLabel(activeJobs.length)} aktif · ${numberLabel(failedJobs.length)} gagal · ${numberLabel(jobs.length)} job`
  );
}

function buildLibraryQueuePanel(ctx) {
  const { state, el, formatBytes, numberLabel, panel, row, pill, stageChips } = ctx;
  const tasks = Array.isArray(state.downloads.library) ? state.downloads.library : [];
  const rows = tasks.slice(0, 12).map((task) => {
    const chips = stageChips(task.stages);
    return row(
      task.title || task.file_name || "Tugas Library",
      [task.jav_code || task.code_id || "", formatBytes(task.file_size), task.message || task.error_message || ""].filter(Boolean).join(" · "),
      chips ? el("div", null, pill(task.status || "idle"), chips) : pill(task.status || "idle")
    );
  });
  return panel(
    "Antrean Library (D1/D2/D3)",
    [],
    rows.length ? el("div", { class: "v6-rowlist" }, ...rows) : el("p", { class: "v6-panel__empty", text: "Belum ada tugas Library." }),
    `${numberLabel(tasks.length)} tugas`
  );
}

export function renderDownloadsView(host, ctx) {
  const {
    state, el, progressBar, numberLabel, pct,
    dashWrap, dashHead, dashGrid, dashCol, miniStats, miniStat, panel, pill,
    TASKS, runTask, loadDownloads,
  } = ctx;
  if (!state.downloads.lastLoaded && !state.downloads.loading) loadDownloads();

  const d = state.downloads;
  const task = d.task || state.task || {};
  const queue = Array.isArray(d.queue) ? d.queue : [];
  const library = Array.isArray(d.library) ? d.library : [];
  const watch = d.watch || {};
  const activeCount = Number(watch.active_count || 0);
  const localActive = queue.filter((job) => ["queued", "downloading", "starting"].includes(String(job.status || "").toLowerCase())).length;
  const localFailed = queue.filter((job) => String(job.status || "").toLowerCase() === "failed").length;
  const running = Boolean(task && task.running);

  host.append(dashWrap(
    dashHead(
      "Unduhan",
      "TorBox Cloud, unduhan lokal, dan antrean Library dalam satu layar.",
      [
        el("button", {
          class: "v6-btn v6-btn--sm v6-btn--primary", type: "button",
          text: running ? "Tugas berjalan..." : "Enrich Meta (massal)",
          disabled: running, onclick: () => runTask("enrich"),
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button",
          text: running ? "Tugas berjalan..." : "Fetch Subtitles (massal)",
          disabled: running, onclick: () => runTask("subtitle"),
        }),
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Segarkan", onclick: () => loadDownloads() }),
      ]
    ),
    d.error ? el("p", { class: "v6-panel__note", text: d.error }) : null,
    miniStats(
      miniStat(numberLabel(activeCount), "TorBox aktif", "Cloud queue"),
      miniStat(numberLabel(localActive), "Lokal aktif", `${numberLabel(queue.length)} job`),
      miniStat(numberLabel(localFailed), "Lokal gagal", `${numberLabel(library.length)} Library`),
      miniStat(running ? "Jalan" : "Idle", "Tugas latar", task.task_type || "tidak ada")
    ),
    dashGrid(
      dashCol(
        panel("Tugas latar", [running
          ? el("span", { class: "v6-inline" },
            el("span", { class: "v6-spinner", "aria-hidden": "true" }),
            pill("running"))
          : pill("idle")], el("div", null,
          el("p", { class: "v6-panel__note", text: (task && task.message) || "Tidak ada tugas latar yang berjalan." }),
          Number(task.total) > 0
            ? el("div", { class: "v6-meterline" },
              progressBar(pct(task.current || 0, task.total)),
              el("span", { class: "v6-meterline__val", text: `${numberLabel(task.current || 0)}/${numberLabel(task.total)}` }))
            : null,
          el("div", { class: "v6-chips", style: "margin:10px 0 0" },
            ...Object.entries(TASKS).map(([key, cfg]) => el("button", {
              class: "v6-btn v6-btn--sm", type: "button", text: cfg.label,
              disabled: running, onclick: () => runTask(key),
            }))
          )
        ), running ? "aktif" : ""),
        panel("Log tugas", [], (task && Array.isArray(task.logs) && task.logs.length)
          ? el("pre", { class: "v6-task-log", text: task.logs.slice(-14).join("\n") })
          : el("p", { class: "v6-panel__empty", text: "Belum ada log tugas." }))
      ),
      dashCol(
        buildTorboxPanel(ctx),
        buildLibraryQueuePanel(ctx)
      ),
      dashCol(
        buildLocalQueuePanel(ctx)
      )
    )
  ));
}
