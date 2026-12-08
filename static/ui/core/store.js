/* TorBox Media Hub - module: core/store.js (dipisah dari home.js) */
import { api, logError, toast } from "./api.js";
import { openFromHash, render } from "./router.js";
import { state, ui } from "./state.js";
import { startTaskWatch, syncTaskChip } from "./tasks.js";
import { ensureDiscoveryView } from "../views/discover.js";
let loadController = null;

async function loadAll(options) {
    const opts = options || {};
    if (loadController) loadController.abort();
    const controller = new AbortController();
    loadController = controller;
    if (!opts.silent) {
      state.loading = true;
      state.error = null;
      render();
    }
    try {
      const data = await api("/api/bootstrap?playlist_scope=all", { signal: controller.signal });
      if (controller.signal.aborted) return;
      state.items = Array.isArray(data.items) ? data.items : [];
      state.playlists = Array.isArray(data.playlists) ? data.playlists : [];
      state.marks = Array.isArray(data.marks) ? data.marks : [];
      state.stats = data.stats || null;
      state.env = data.env || null;
      state.version = data.version || "";
      state.task = data.task || state.task;
      state.error = null;
      buildSearchIndex();
      syncTaskChip();
      if (state.task && state.task.running) {
        // Tugas yang sudah berjalan sebelum halaman dibuka tetap dilaporkan
        // selesai lewat toast, bukan berhenti diam-diam.
        ui.taskWasRunning = true;
        startTaskWatch();
      }
    } catch (err) {
      if (err.name === "AbortError" || controller.signal.aborted) return;
      logError(err);
      if (!opts.silent) {
        state.error = err.message;
        if (state.items.length) toast(`Gagal menyegarkan katalog: ${err.message}`, "error");
      }
    } finally {
      if (loadController === controller) loadController = null;
      state.loading = false;
      render();
      openFromHash();
      ensureDiscoveryView();
    }
  }

function buildSearchIndex() {
    state.searchIndex = new Map();
    for (const it of state.items) {
      const parts = [
        it.title,
        it.original_title,
        it.file_name,
        it.series_title,
        it.code_id,
        it.studio,
        it.director,
        it.year,
      ];
      if (Array.isArray(it.genres)) parts.push(...it.genres);
      if (Array.isArray(it.actresses)) parts.push(...it.actresses);
      state.searchIndex.set(
        Number(it.id),
        parts.filter(Boolean).join(" ").toLowerCase()
      );
    }
  }

async function refreshPlaylists() {
    const data = await api("/api/playlists");
    state.playlists = Array.isArray(data.playlists) ? data.playlists : state.playlists;
    if (data.stats) state.stats = data.stats;
  }
export { buildSearchIndex, loadAll, loadController, refreshPlaylists };