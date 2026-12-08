/* TorBox Media Hub - module: selection.js (dipisah dari home.js) */
import { api, jsonBody, toast } from "./core/api.js";
import { entryIds, libraryEntries, readItem } from "./core/catalog.js";
import { ICON, el } from "./core/dom.js";
import { numberLabel } from "./core/format.js";
import { closeModal, openModal } from "./core/modal.js";
import { render } from "./core/router.js";
import { state, ui } from "./core/state.js";
import { refreshPlaylists } from "./core/store.js";
import { waitForTask } from "./core/tasks.js";
import { openCreatePlaylistModal } from "./views/playlists.js";
function toggleSelectMode() {
    state.selectMode = !state.selectMode;
    if (!state.selectMode) state.selection.clear();
    render();
  }

function clearSelection() {
    state.selection.clear();
  }

function toggleEntrySelection(entry, card) {
    const ids = entryIds(entry);
    const allSelected = ids.length > 0 && ids.every((id) => state.selection.has(id));
    if (allSelected) {
      for (const id of ids) state.selection.delete(id);
      if (card) card.classList.remove("is-selected");
      if (card) card.setAttribute("aria-pressed", "false");
    } else {
      for (const id of ids) state.selection.add(id);
      if (card) card.classList.add("is-selected");
      if (card) card.setAttribute("aria-pressed", "true");
    }
    const check = card ? card.querySelector(".card__select") : null;
    if (check) check.textContent = allSelected ? "" : "✓";
    syncBulkbar();
  }

function selectedIds() {
    return Array.from(state.selection);
  }

function syncBulkbar() {
    if (!state.selection.size) {
      if (ui.bulkbarNode) ui.bulkbarNode.remove();
      ui.bulkbarNode = null;
      return;
    }
    if (!ui.bulkbarNode || !document.body.contains(ui.bulkbarNode)) {
      render();
      return;
    }
    const count = ui.bulkbarNode.querySelector(".bulkbar__count");
    if (count) count.textContent = `${numberLabel(state.selection.size)} item dipilih`;
  }

function renderBulkbar() {
    const bar = el(
      "div",
      { class: "bulkbar", role: "region", "aria-label": "Aksi massal" },
      el("span", { class: "bulkbar__count", text: `${numberLabel(state.selection.size)} item dipilih` }),
      el(
        "div",
        { class: "bulkbar__actions" },
        el("button", {
          class: "btn btn--light btn--sm",
          type: "button",
          html: `${ICON.play}<span>Putar</span>`,
          onclick: () => playSelected(),
        }),
        el("button", {
          class: "btn btn--ghost btn--sm",
          type: "button",
          html: `${ICON.check}<span>Tandai ditonton</span>`,
          onclick: () => watchedBulk(true),
        }),
        el("button", {
          class: "btn btn--ghost btn--sm",
          type: "button",
          html: `${ICON.plus}<span>Belum ditonton</span>`,
          onclick: () => watchedBulk(false),
        }),
        el("button", {
          class: "btn btn--ghost btn--sm",
          type: "button",
          html: `${ICON.list}<span>Tambah ke playlist</span>`,
          onclick: () => openBulkPlaylistModal(),
        }),
        el("button", {
          class: "btn btn--ghost btn--sm",
          type: "button",
          html: `${ICON.plus}<span>Playlist baru</span>`,
          onclick: () => openCreatePlaylistModal(selectedIds()),
        }),
        el("button", {
          class: "btn btn--ghost btn--sm",
          type: "button",
          text: "Pilih semua hasil",
          onclick: () => selectAllVisible(),
        })
      ),
      el("button", {
        class: "bulkbar__close",
        type: "button",
        "aria-label": "Bersihkan pilihan",
        html: ICON.x,
        onclick: () => {
          clearSelection();
          state.selectMode = false;
          render();
        },
      })
    );
    ui.bulkbarNode = bar;
    return bar;
  }

function selectAllVisible() {
    for (const entry of libraryEntries()) {
      for (const id of entryIds(entry)) state.selection.add(id);
    }
    render();
  }

async function playSelected() {
    const ids = selectedIds();
    if (!ids.length) return;
    try {
      const data = await api("/api/media/play-batch", jsonBody({ media_ids: ids, label: `Pilihan Library (${ids.length})` }));
      toast(data.message || `${ids.length} item dikirim ke player`, "ok");
    } catch (err) {
      toast(err.message, "error");
    }
  }

async function watchedBulk(value) {
    const ids = selectedIds();
    if (!ids.length) return;
    let failures = 0;
    let done = 0;
    const workers = [];
    const queue = ids.slice();
    const run = async () => {
      while (queue.length) {
        const id = queue.shift();
        try {
          await api(`/api/media/${id}/watched`, jsonBody({ is_watched: value ? 1 : 0 }));
          const item = readItem(id);
          if (item) item.is_watched = value ? 1 : 0;
        } catch (err) {
          failures += 1;
        }
        done += 1;
        if (done % 8 === 0) syncBulkbar();
      }
    };
    for (let i = 0; i < Math.min(4, ids.length); i++) workers.push(run());
    await Promise.all(workers);
    toast(
      failures
        ? `${done - failures} item diperbarui, ${failures} gagal`
        : `${done} item ditandai ${value ? "sudah" : "belum"} ditonton`,
      failures ? "error" : "ok"
    );
    clearSelection();
    render();
  }

function openBulkPlaylistModal() {
    const ids = selectedIds();
    if (!ids.length) return;
    const rows = [];
    for (const pl of state.playlists) {
      const existing = new Set(
        (Array.isArray(pl.items) ? pl.items : []).map((it) => Number(it.id))
      );
      const fresh = ids.filter((id) => !existing.has(id)).length;
      rows.push(
        el(
          "div",
          { class: "row" },
          el(
            "span",
            { class: "row__main" },
            el("span", { class: "row__title", text: pl.name || "Tanpa Nama" }),
            el("span", {
              class: "row__sub",
              text: `${numberLabel(existing.size)} item · ${fresh} dari ${ids.length} item akan ditambahkan`,
            })
          ),
          el("button", {
            class: "btn btn--light btn--sm",
            type: "button",
            text: fresh ? `Tambah ${fresh}` : "Sudah ada",
            disabled: fresh === 0,
            onclick: async (ev) => {
              const btn = ev.currentTarget;
              btn.disabled = true;
              try {
                await api(`/api/playlists/${pl.id}/items`, jsonBody({ media_ids: ids }));
                closeModal();
                toast(`Menambahkan ${warningCount(fresh)} item ke "${pl.name}"...`, "ok");
                await waitForTask();
                await refreshPlaylists();
                clearSelection();
                state.selectMode = false;
                render();
              } catch (err) {
                btn.disabled = false;
                toast(err.message, "error");
              }
            },
          })
        )
      );
    }

    const body = el(
      "div",
      { class: "picker" },
      state.playlists.length
        ? el("div", { class: "rowlist" }, ...rows)
        : el("p", { class: "panel__empty", text: "Belum ada playlist. Buat playlist terlebih dahulu." })
    );

    openModal({
      title: "Tambah ke playlist",
      subtitle: `${numberLabel(ids.length)} item dipilih`,
      body,
      footer: el(
        "div",
        { style: "display:flex;gap:8px;justify-content:flex-end;width:100%" },
        el("button", { class: "btn btn--ghost btn--sm", type: "button", text: "Batal", onclick: () => closeModal() }),
        el("button", {
          class: "btn btn--light btn--sm",
          type: "button",
          html: `${ICON.plus}<span>Playlist baru</span>`,
          onclick: () => {
            closeModal();
            openCreatePlaylistModal(ids);
          },
        })
      ),
      wide: true,
    });
  }

function warningCount(n) {
    return numberLabel(n);
  }
export { clearSelection, openBulkPlaylistModal, playSelected, renderBulkbar, selectAllVisible, selectedIds, syncBulkbar, toggleEntrySelection, toggleSelectMode, warningCount, watchedBulk };