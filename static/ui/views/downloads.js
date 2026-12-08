/* TorBox Media Hub - module: views/downloads.js (dipisah dari home.js) */
import { api, jsonBody, toast } from "../core/api.js";
import { ROW_LIMIT } from "../core/constants.js";
import { ICON, el, pill, progressBar } from "../core/dom.js";
import { bytesLabel, normalizeProgress, numberLabel, pct } from "../core/format.js";
import { state, ui } from "../core/state.js";
import { TASK_ENDPOINTS, runTask, startTaskWatch, syncTaskChip } from "../core/tasks.js";
/* ------------------------------ Downloads ----------------------------- */

  let downloadsBody = null;

let downloadsTimer = null;

async function loadDownloads(options) {
    const opts = options || {};
    if (state.downloads.loading) return;
    state.downloads.loading = true;
    if (!opts.silent && downloadsBody) fillDownloadsBody(downloadsBody);

    const jobs = await Promise.allSettled([
      api("/api/torbox/watch-status"),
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
      if (state.task && state.task.running) {
        ui.taskWasRunning = true;
        startTaskWatch();
      }
    }
    if (queue.status === "fulfilled") state.downloads.queue = queue.value.jobs || [];
    if (library.status === "fulfilled") state.downloads.library = library.value.tasks || [];

    const failures = jobs.filter((x) => x.status === "rejected");
    if (failures.length === jobs.length) {
      state.downloads.error = failures[0].reason ? failures[0].reason.message : "Gagal memuat status unduhan.";
    } else if (failures.length) {
      state.downloads.error = `${failures.length} sumber status gagal dimuat.`;
    } else {
      state.downloads.error = "";
    }
    state.downloads.loading = false;
    state.downloads.lastLoaded = Date.now();

    if (state.view === "downloads" && downloadsBody && document.body.contains(downloadsBody)) {
      fillDownloadsBody(downloadsBody);
    }
  }

function startDownloadsPoll() {
    stopDownloadsPoll();
    downloadsTimer = setInterval(() => {
      if (state.view !== "downloads") {
        stopDownloadsPoll();
        return;
      }
      if (document.hidden) return;
      loadDownloads({ silent: true });
    }, 5000);
  }

function stopDownloadsPoll() {
    if (downloadsTimer) {
      clearInterval(downloadsTimer);
      downloadsTimer = null;
    }
  }

function remainderNote(hidden, noun, hint) {
    if (hidden <= 0) return null;
    return el(
      "p",
      {
        class: "panel__empty",
        text: `…dan ${numberLabel(hidden)} ${noun} lain disembunyikan.${hint ? " " + hint : ""}`,
      }
    );
  }

function statusTally(tasks, matcher) {
    return tasks.filter((task) => matcher(String(task.status || "").toLowerCase())).length;
  }

function taskPanel() {
    const task = state.downloads.task || state.task;
    const running = Boolean(task && task.running);
    const current = Number(task && task.current) || 0;
    const total = Number(task && task.total) || 0;
    const progress = total > 0 ? pct(current, total) : running ? 5 : 0;
    const logs = (task && task.logs) || [];

    return el(
      "div",
      { class: "panel panel--wide" },
      el(
        "div",
        { class: "panel__head" },
        el("h2", { class: "panel__title", text: "Tugas latar" }),
        pill(running ? "downloading" : "idle"),
        el("span", { style: "flex:1 1 auto" }),
        el("span", { class: "panel__count", text: task && task.task_type ? String(task.task_type) : "tidak aktif" })
      ),
      el(
        "div",
        { class: "panel__body" },
        el("p", {
          class: "task-summary",
          text: (task && task.message) || "Tidak ada tugas latar yang berjalan.",
        }),
        total > 0
          ? el(
              "div",
              { class: "meterline" },
              progressBar(progress),
              el("span", { class: "meterline__val", text: `${numberLabel(current)}/${numberLabel(total)}` })
            )
          : null,
        logs.length
          ? el("pre", { class: "task-log", text: logs.slice(-8).join("\n") })
          : null
      )
    );
  }

function torboxPanel() {
    const data = state.downloads.watch;
    const active = data && Array.isArray(data.active) ? data.active : [];
    const syncing = data && Array.isArray(data.syncing) ? data.syncing : [];
    const imported = data && Array.isArray(data.newly_imported) ? data.newly_imported : [];
    const rows = [];

    for (const item of active) {
      rows.push(
        el(
          "div",
          { class: "row" },
          el(
            "span",
            { class: "row__main" },
            el("span", { class: "row__title", text: item.title || "TorBox item" }),
            el("span", {
              class: "row__sub",
              text: [item.source_label, item.category, item.kind ? item.kind.toUpperCase() : "", item.download_state || "queued"].filter(Boolean).join(" · "),
            }),
            el(
              "div",
              { class: "meterline" },
              progressBar(normalizeProgress(item.progress)),
              el("span", { class: "meterline__val", text: `${Math.round(normalizeProgress(item.progress))}%` })
            )
          )
        )
      );
    }
    for (const item of syncing) {
      rows.push(
        el(
          "div",
          { class: "row" },
          el(
            "span",
            { class: "row__main" },
            el("span", { class: "row__title", text: item.title || "TorBox item" }),
            el("span", {
              class: "row__sub",
              text: [item.source_label, item.category, item.library_stage || "import", item.library_message || "Menyiapkan Library..."].filter(Boolean).join(" · "),
            })
          ),
          pill("downloading")
        )
      );
    }
    for (const item of imported) {
      rows.push(
        el(
          "div",
          { class: "row" },
          el(
            "span",
            { class: "row__main" },
            el("span", { class: "row__title", text: item.title || "Item baru" }),
            el("span", { class: "row__sub", text: [item.source_label, item.category, item.library_message || "Baru diimpor ke Library"].filter(Boolean).join(" · ") })
          ),
          item.library_stage === "skipped" || item.skipped ? pill("failed") : pill("completed")
        )
      );
    }

    return el(
      "div",
      { class: "panel" },
      el(
        "div",
        { class: "panel__head" },
        el("h2", { class: "panel__title", text: "TorBox Cloud" }),
        el("span", { class: "panel__count", text: `${numberLabel(data ? data.active_count || 0 : 0)} aktif` })
      ),
      el(
        "div",
        { class: "panel__body" },
        rows.length
          ? el("div", { class: "rowlist" }, ...rows)
          : el("p", { class: "panel__empty", text: "Tidak ada unduhan TorBox yang dipantau saat ini." })
      )
    );
  }

function localQueuePanel() {
    const jobs = Array.isArray(state.downloads.queue) ? state.downloads.queue : [];
    const rows = jobs.map((job) => {
      const status = String(job.status || "idle").toLowerCase();
      const progress = normalizeProgress(job.progress);
      const libraryNote = job.library_message
        ? el("span", { class: "row__sub", text: `${job.library_status || "library"} · ${job.library_message}` })
        : null;
      return el(
        "div",
        { class: "row", style: "align-items:flex-start" },
        el(
          "span",
          { class: "row__main" },
          el("span", { class: "row__title row__title--wrap", text: job.title || job.filename || "Unduhan lokal" }),
          el("span", {
            class: "row__sub",
            text: [job.filename, job.engine_active || job.engine, job.message].filter(Boolean).join(" · "),
          }),
          el(
            "div",
            { class: "meterline" },
            progressBar(progress, status === "completed" ? "progress__fill--success" : ""),
            el("span", { class: "meterline__val", text: `${Math.round(progress)}%` })
          ),
          libraryNote
        ),
        el(
          "span",
          { style: "display:flex;flex-direction:column;gap:6px;align-items:flex-end" },
          pill(status),
          status === "failed"
            ? el("button", {
                class: "btn btn--ghost btn--sm",
                type: "button",
                html: `${ICON.refresh}<span>Coba ulang</span>`,
                onclick: async (ev) => {
                  const btn = ev.currentTarget;
                  btn.disabled = true;
                  try {
                    await api(`/api/roxxy/local/retry/${job.id}`, jsonBody({}));
                    toast("Download dicoba ulang", "ok");
                    loadDownloads();
                  } catch (err) {
                    btn.disabled = false;
                    toast(err.message, "error");
                  }
                },
              })
            : null
        )
      );
    });

    return el(
      "div",
      { class: "panel" },
      el(
        "div",
        { class: "panel__head" },
        el("h2", { class: "panel__title", text: "Unduhan lokal" }),
        el("span", { class: "panel__count", text: `${numberLabel(jobs.length)} job` }),
        el("span", { style: "flex:1 1 auto" }),
        el("button", {
          class: "btn btn--ghost btn--sm",
          type: "button",
          text: "Bersihkan riwayat",
          onclick: async () => {
            try {
              const data = await api("/api/roxxy/local/clear", jsonBody({}));
              toast(`Riwayat dibersihkan (${data.removed || 0} job)`, "ok");
              loadDownloads();
            } catch (err) {
              toast(err.message, "error");
            }
          },
        })
      ),
      el(
        "div",
        { class: "panel__body" },
        rows.length
          ? el(
              "div",
              { class: "rowlist" },
              ...rows.slice(0, ROW_LIMIT),
              remainderNote(rows.length - ROW_LIMIT, "job")
            )
          : el("p", { class: "panel__empty", text: "Belum ada unduhan lokal di sesi ini." })
      )
    );
  }

function libraryQueuePanel() {
    const tasks = Array.isArray(state.downloads.library) ? state.downloads.library : [];
    const failedCount = statusTally(tasks, (status) => status.includes("fail") || status.includes("error"));
    const rows = tasks.map((task) =>
      el(
        "div",
        { class: "row" },
        el(
          "span",
          { class: "row__main" },
          el("span", { class: "row__title", text: task.title || task.file_name || "Tugas Library" }),
          el("span", {
            class: "row__sub",
            text: [task.jav_code || task.code_id || "", bytesLabel(task.file_size), task.message || task.error_message || ""].filter(Boolean).join(" · "),
          })
        ),
        pill(task.status || "idle")
      )
    );
    return el(
      "div",
      { class: "panel" },
      el(
        "div",
        { class: "panel__head" },
        el("h2", { class: "panel__title", text: "Validasi & registrasi Library" }),
        el("span", {
          class: "panel__count",
          text: `${numberLabel(tasks.length)} tugas${failedCount ? ` · ${numberLabel(failedCount)} gagal` : ""}`,
        })
      ),
      el(
        "div",
        { class: "panel__body" },
        rows.length
          ? el(
              "div",
              { class: "rowlist" },
              ...rows.slice(0, ROW_LIMIT),
              remainderNote(
                rows.length - ROW_LIMIT,
                "tugas",
                "Buka Video Feeds untuk daftar lengkap."
              )
            )
          : el("p", { class: "panel__empty", text: "Tidak ada tugas registrasi yang menunggu." })
      )
    );
  }

function fillDownloadsBody(host) {
    const task = state.downloads.task || state.task;
    const running = Boolean(task && task.running);
    const buttons = Object.entries(TASK_ENDPOINTS).map(([key, meta]) =>
      el("button", {
        class: "btn btn--ghost btn--sm",
        type: "button",
        html: `${meta.icon}<span>${meta.label}</span>`,
        disabled: running || state.downloads.loading,
        onclick: () => runTask(key, meta.label),
      })
    );

    const body = [
      el(
        "div",
        { class: "taskbar" },
        ...buttons,
        el("span", { class: "taskbar__spacer" }),
        el("button", {
          class: "btn btn--ghost btn--sm",
          type: "button",
          html: `${ICON.refresh}<span>${state.downloads.loading ? "Memuat..." : "Segarkan"}</span>`,
          disabled: state.downloads.loading,
          onclick: () => loadDownloads(),
        })
      ),
    ];

    if (state.downloads.error) {
      body.push(
        el("div", { class: "view" }, el("p", {
          class: "task-summary",
          style: "margin:0 var(--gutter) 10px;color:var(--danger)",
          text: state.downloads.error,
        }))
      );
    }

    body.push(
      el(
        "div",
        { class: "dl-grid" },
        taskPanel(),
        torboxPanel(),
        localQueuePanel(),
        libraryQueuePanel()
      )
    );

    host.replaceChildren(...body);
  }

function renderDownloads() {
    const head = el(
      "div",
      { class: "view__head" },
      el(
        "div",
        { class: "view__heading" },
        el("h1", { class: "view__title", text: "Unduhan" }),
        el("p", {
          class: "view__sub",
          text: "Pantau TorBox Cloud, antrean lokal, dan tugas latar. Diperbarui otomatis tiap 5 detik.",
        })
      ),
      el(
        "div",
        { class: "view__actions" },
        el("a", { class: "btn btn--ghost btn--sm", href: "/roxxy", html: `${ICON.external}<span>Video Feeds</span>` })
      )
    );

    const bodyHost = el("div");
    downloadsBody = bodyHost;
    fillDownloadsBody(bodyHost);
    if (!state.downloads.lastLoaded) {
      bodyHost.prepend(el("p", { class: "panel__empty", text: "Memuat status unduhan..." }));
      setTimeout(() => loadDownloads(), 30);
    }
    if (state.view === "downloads") startDownloadsPoll();

    return el("section", { class: "view" }, head, bodyHost);
  }
export { downloadsBody, downloadsTimer, fillDownloadsBody, libraryQueuePanel, loadDownloads, localQueuePanel, remainderNote, renderDownloads, startDownloadsPoll, statusTally, stopDownloadsPoll, taskPanel, torboxPanel };