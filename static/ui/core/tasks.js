/* TorBox Media Hub - module: core/tasks.js (dipisah dari home.js) */
import { api, jsonBody, logError, sleep, toast } from "./api.js";
import { ICON } from "./dom.js";
import { numberLabel, pct } from "./format.js";
import { state, ui } from "./state.js";
import { loadAll } from "./store.js";
import { loadDownloads } from "../views/downloads.js";
async function waitForTask(timeoutMs) {
    const limit = Number(timeoutMs) || 45000;
    const started = Date.now();
    while (Date.now() - started < limit) {
      await sleep(800);
      try {
        const data = await api("/api/task/status");
        if (data && data.task) state.task = data.task;
        if (!data || !data.task || !data.task.running) return data ? data.task : null;
      } catch (err) {
        logError(err);
      }
    }
    return null;
  }

/* Satu poller untuk seluruh aplikasi: sebelumnya status tugas hanya dipantau
     ketika view Unduhan terbuka, sehingga Sinkronisasi/Scan/Enrich selesai tanpa
     notifikasi dan katalog tetap memakai snapshot lama. */
  const TASK_LABELS = {
    sync_torbox: "Sinkronisasi TorBox",
    scan_local: "Scan folder lokal",
    batch_enrich: "Enrich metadata",
    classify_pending: "Klasifikasi ulang",
    batch_subtitle: "Pencarian subtitle",
  };

let taskTimer = null;

function taskLabel(type) {
    return TASK_LABELS[type] || "Tugas latar";
  }

function taskChip() {
    return document.getElementById("v2-task-chip");
  }

function syncTaskChip() {
    const chip = taskChip();
    if (!chip) return;
    const task = state.task;
    const running = Boolean(task && task.running);
    chip.hidden = !running;
    if (!running) return;
    const label = chip.querySelector("[data-task-label]");
    const meta = chip.querySelector("[data-task-meta]");
    if (label) label.textContent = task.message || `${taskLabel(task.task_type)}...`;
    if (meta) {
      const total = Number(task.total) || 0;
      const current = Number(task.current) || 0;
      meta.textContent = total > 0 ? `${Math.round(pct(current, total))}%` : "...";
    }
  }

function stopTaskWatch() {
    if (taskTimer) {
      clearInterval(taskTimer);
      taskTimer = null;
    }
  }

function startTaskWatch() {
    if (taskTimer) return;
    taskTimer = setInterval(pollTaskWatch, 2500);
  }

async function pollTaskWatch() {
    if (document.hidden) return;
    let data = null;
    try {
      data = await api("/api/task/status");
    } catch (err) {
      logError(err);
      return;
    }
    const task = (data && data.task) || null;
    if (!task) return;
    state.task = task;
    syncTaskChip();
    if (task.running) {
      ui.taskWasRunning = true;
      return;
    }
    stopTaskWatch();
    if (!ui.taskWasRunning) return;
    ui.taskWasRunning = false;
    const failed = /fail|error|gagal/i.test(String(task.message || ""));
    if (failed) {
      toast(task.message || "Tugas gagal.", "error");
    } else {
      const total = Number(task.total) || 0;
      const current = Number(task.current) || 0;
      const count = total > 0 ? ` · ${numberLabel(current)}/${numberLabel(total)}` : "";
      toast(`${taskLabel(task.task_type)} selesai${count}`, "ok");
    }
    state.downloads.lastLoaded = 0;
    if (state.view === "downloads") loadDownloads({ silent: true });
    await loadAll({ silent: true });
  }

const TASK_ENDPOINTS = {
    sync: { path: "/api/tasks/sync-torbox", label: "Sinkronisasi TorBox", icon: ICON.refresh },
    scan: { path: "/api/tasks/scan-local", label: "Scan folder lokal", icon: ICON.folder },
    classify: { path: "/api/tasks/classify-pending", label: "Klasifikasi ulang", icon: ICON.spark },
    enrich: { path: "/api/tasks/batch-enrich", label: "Enrich metadata", icon: ICON.film },
    enrichFilmAdult: { path: "/api/tasks/batch-enrich-film-adult", label: "Enrich film-adult", icon: ICON.film },
    subtitle: { path: "/api/tasks/batch-subtitle", label: "Cari subtitle", icon: ICON.list },
  };

async function runTask(type, label) {
    const task = TASK_ENDPOINTS[type];
    if (!task) return;
    if (state.task && state.task.running) {
      toast("Tugas lain masih berjalan. Tunggu sampai selesai.", "warn");
      return;
    }
    try {
      const data = await api(task.path, jsonBody({ auto_enrich: false }));
      if (data && data.task) state.task = data.task;
      ui.taskWasRunning = true;
      syncTaskChip();
      startTaskWatch();
      toast(label ? `${label} dimulai` : "Tugas dimulai", "ok");
      state.downloads.lastLoaded = 0;
      if (state.view === "downloads") loadDownloads();
    } catch (err) {
      toast(err.message, "error");
    }
  }
export { TASK_ENDPOINTS, TASK_LABELS, pollTaskWatch, runTask, startTaskWatch, stopTaskWatch, syncTaskChip, taskChip, taskLabel, taskTimer, waitForTask };