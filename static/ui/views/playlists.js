/* TorBox Media Hub - module: views/playlists.js (dipisah dari home.js) */
import { api, jsonBody, toast } from "../core/api.js";
import { episodeLabel, isSeriesCategory, posterUrl, subtitleBadgeText } from "../core/catalog.js";
import { ICON, el } from "../core/dom.js";
import { bytesLabel, catLabel, initials, numberLabel } from "../core/format.js";
import { closeModal, confirmDialog, openModal } from "../core/modal.js";
import { playItem } from "../core/playback.js";
import { render, renderWithHead, viewHead } from "../core/router.js";
import { state } from "../core/state.js";
import { refreshPlaylists } from "../core/store.js";
import { waitForTask } from "../core/tasks.js";
import { clearSelection } from "../selection.js";
/* ------------------------------ Playlists ---------------------------- */

  function renderPlaylistsView() {
    const actions = [
      el("button", {
        class: "btn btn--primary btn--sm",
        type: "button",
        html: `${ICON.plus}<span>Playlist baru</span>`,
        onclick: () => openCreatePlaylistModal([]),
      }),
      el("button", {
        class: "btn btn--ghost btn--sm",
        type: "button",
        html: `${ICON.refresh}<span>Segarkan</span>`,
        onclick: async () => {
          try {
            await refreshPlaylists();
            render();
            toast("Playlist disegarkan", "ok");
          } catch (err) {
            toast(err.message, "error");
          }
        },
      }),
    ];

    const grid = el("div", { class: "pl-grid" });
    if (!state.playlists.length) {
      grid.append(
        el(
          "div",
          { class: "empty", style: "grid-column:1/-1" },
          el("p", { class: "empty__title", text: "Belum ada playlist" }),
          el("p", { text: "Buat playlist dari item Library atau dari tombol Playlist baru." }),
          el("button", {
            class: "btn btn--light",
            style: "margin-top:14px",
            type: "button",
            text: "Buat playlist",
            onclick: () => openCreatePlaylistModal([]),
          })
        )
      );
    } else {
      for (const pl of state.playlists) {
        const count = Array.isArray(pl.items) ? pl.items.length : 0;
        grid.append(
          el(
            "div",
            { class: "pl-card" },
            el("button", {
              class: "pl-card__name",
              type: "button",
              style: "background:none;text-align:left;padding:0",
              text: pl.name || "Tanpa Nama",
              onclick: () => openPlaylistModal(pl.id),
            }),
            el("span", {
              class: "pl-card__meta",
              text: `${numberLabel(count)} item · ${pl.file_name || "M3U belum dibuat"}`,
            }),
            el(
              "div",
              { class: "pl-card__actions" },
              el("button", {
                class: "btn btn--light btn--sm",
                type: "button",
                html: `${ICON.play}<span>Putar</span>`,
                disabled: count === 0,
                onclick: async (ev) => {
                  const btn = ev.currentTarget;
                  btn.disabled = true;
                  try {
                    const data = await api(`/api/playlists/${pl.id}/play`, jsonBody({}));
                    toast(data.message || `Playlist "${pl.name}" dikirim ke player`, "ok");
                  } catch (err) {
                    toast(err.message, "error");
                  } finally {
                    btn.disabled = false;
                  }
                },
              }),
              el("a", {
                class: "btn btn--ghost btn--sm",
                href: `/api/playlists/${pl.id}/download`,
                html: `${ICON.download}<span>M3U</span>`,
              }),
              el("button", {
                class: "btn btn--ghost btn--sm",
                type: "button",
                html: `${ICON.list}<span>Kelola</span>`,
                onclick: () => openPlaylistModal(pl.id),
              })
            )
          )
        );
      }
    }

    return renderWithHead(
      "playlists",
      viewHead("Playlist", `${numberLabel(state.playlists.length)} playlist · putar berurutan atau unduh M3U`, actions),
      grid
    );
  }

function openPlaylistModal(playlistId) {
    const pl = state.playlists.find((p) => Number(p.id) === Number(playlistId));
    if (!pl) {
      toast("Playlist tidak ditemukan", "error");
      return;
    }
    const items = Array.isArray(pl.items) ? pl.items : [];

    const list = el("div", { class: "rowlist" });
    if (!items.length) {
      list.append(el("p", { class: "panel__empty", text: "Playlist ini masih kosong." }));
    } else {
      items.forEach((item, index) => {
        const meta = [
          episodeLabel(item.episode_num),
          item.year,
          bytesLabel(item.file_size),
          subtitleBadgeText(item),
        ]
          .filter(Boolean)
          .join(" · ");
        list.append(
          el(
            "div",
            { class: "episode" },
            el("span", { class: "episode__num", text: String(index + 1), "aria-hidden": "true" }),
            el(
              "div",
              { class: "episode__body" },
              el("span", { class: "episode__title", text: item.title || item.file_name || "Tanpa Judul" }),
              el("span", {
                class: "episode__file",
                text: [item.series_title, meta].filter(Boolean).join(" · ") || item.file_name || "",
              })
            ),
            el(
              "div",
              { class: "episode__actions" },
              el("button", {
                class: "btn btn--ghost btn--sm",
                type: "button",
                html: `${ICON.play}<span>Putar</span>`,
                onclick: () => playItem(item),
              }),
              el("button", {
                class: "btn btn--ghost btn--sm",
                type: "button",
                title: "Hapus dari playlist",
                "aria-label": `Hapus ${item.title || item.file_name} dari playlist`,
                html: ICON.trash,
                onclick: async (ev) => {
                  const btn = ev.currentTarget;
                  btn.disabled = true;
                  try {
                    await api(`/api/playlists/${pl.id}/items/${item.id}`, { method: "DELETE" });
                    await refreshPlaylists();
                    closeModal();
                    render();
                    toast("Item dihapus dari playlist", "ok");
                    openPlaylistModal(pl.id);
                  } catch (err) {
                    btn.disabled = false;
                    toast(err.message, "error");
                  }
                },
              })
            )
          )
        );
      });
    }

    const footer = el(
      "div",
      { style: "display:flex;flex-wrap:wrap;gap:8px;width:100%;align-items:center" },
      el("button", {
        class: "btn btn--danger btn--sm",
        type: "button",
        html: `${ICON.trash}<span>Hapus playlist</span>`,
        onclick: async () => {
          const ok = await confirmDialog({
            title: "Hapus playlist?",
            message: `Playlist "${pl.name}" beserta file M3U-nya akan dihapus. Item media tidak ikut terhapus.`,
            confirmLabel: "Hapus playlist",
          });
          if (!ok) return;
          try {
            await api(`/api/playlists/${pl.id}`, { method: "DELETE" });
            await refreshPlaylists();
            closeModal();
            render();
            toast("Playlist dihapus", "ok");
          } catch (err) {
            toast(err.message, "error");
          }
        },
      }),
      el("span", { style: "flex:1 1 auto" }),
      el("a", {
        class: "btn btn--ghost btn--sm",
        href: `/api/playlists/${pl.id}/download`,
        html: `${ICON.download}<span>Unduh M3U</span>`,
      }),
      el("button", {
        class: "btn btn--ghost btn--sm",
        type: "button",
        html: `${ICON.plus}<span>Tambah media</span>`,
        onclick: () => {
          closeModal();
          openAddToPlaylistModal(pl.id);
        },
      }),
      el("button", {
        class: "btn btn--light btn--sm",
        type: "button",
        html: `${ICON.play}<span>Putar playlist</span>`,
        disabled: items.length === 0,
        onclick: async (ev) => {
          const btn = ev.currentTarget;
          btn.disabled = true;
          try {
            const data = await api(`/api/playlists/${pl.id}/play`, jsonBody({}));
            toast(data.message || "Playlist dikirim ke player", "ok");
          } catch (err) {
            toast(err.message, "error");
          } finally {
            btn.disabled = false;
          }
        },
      })
    );

    openModal({
      title: pl.name || "Playlist",
      subtitle: `${numberLabel(items.length)} item · ${pl.file_name || "M3U belum dibuat"}`,
      body: list,
      footer,
      wide: true,
    });
  }

function openAddToPlaylistModal(playlistId) {
    const pl = state.playlists.find((p) => Number(p.id) === Number(playlistId));
    if (!pl) return;
    const existing = new Set(
      (Array.isArray(pl.items) ? pl.items : []).map((it) => Number(it.id))
    );
    const selected = new Set();

    const picker = buildMediaPicker(selected, {
      multi: true,
      exclude: existing,
      emptyText: "Semua media sudah ada di playlist ini.",
      onChange: () => {
        addBtn.textContent = selected.size ? `Tambah ${selected.size} item` : "Tambah item";
        addBtn.disabled = selected.size === 0;
      },
    });

    const addBtn = el("button", {
      class: "btn btn--light btn--sm",
      type: "button",
      text: "Tambah item",
      disabled: true,
      onclick: async () => {
        if (!selected.size) return;
        addBtn.disabled = true;
        addBtn.textContent = "Menambahkan...";
        try {
          await api(`/api/playlists/${pl.id}/items`, jsonBody({ media_ids: Array.from(selected) }));
          closeModal();
          toast(`Menambahkan ${selected.size} item ke "${pl.name}"...`, "ok");
          await waitForTask();
          await refreshPlaylists();
          render();
          openPlaylistModal(pl.id);
        } catch (err) {
          toast(err.message, "error");
          addBtn.disabled = false;
          addBtn.textContent = `Tambah ${selected.size} item`;
        }
      },
    });

    openModal({
      title: `Tambah media ke "${pl.name}"`,
      subtitle: `${numberLabel(existing.size)} item saat ini`,
      body: picker.node,
      footer: el(
        "div",
        { style: "display:flex;gap:8px;justify-content:flex-end;width:100%" },
        el("button", { class: "btn btn--ghost btn--sm", type: "button", text: "Batal", onclick: () => closeModal() }),
        addBtn
      ),
      wide: true,
    });
  }

function openCreatePlaylistModal(preselectedIds) {
    const selected = new Set((preselectedIds || []).map((x) => Number(x)));
    const nameInput = el("input", {
      class: "input",
      type: "text",
      placeholder: "Nama playlist, mis. Nonton Akhir Pekan",
      maxlength: "80",
      "aria-label": "Nama playlist",
    });

    const picker = buildMediaPicker(selected, {
      multi: true,
      onChange: () => {
        createBtn.disabled = !selected.size || !nameInput.value.trim();
        countLine.textContent = `${numberLabel(selected.size)} item dipilih`;
      },
    });

    const countLine = el("p", { class: "sheet__sub", style: "margin:8px 0 0", text: `${numberLabel(selected.size)} item dipilih` });

    const createBtn = el("button", {
      class: "btn btn--light btn--sm",
      type: "button",
      text: "Buat playlist",
      disabled: !selected.size,
      onclick: async () => {
        const name = nameInput.value.trim();
        if (!name || !selected.size) return;
        createBtn.disabled = true;
        createBtn.textContent = "Membuat...";
        try {
          await api("/api/playlists", jsonBody({ name, media_ids: Array.from(selected) }));
          closeModal();
          clearSelection();
          state.selectMode = false;
          toast(`Playlist "${name}" sedang dibuat...`, "ok");
          await waitForTask();
          await refreshPlaylists();
          render();
          const created = state.playlists.find((p) => p.name === name);
          if (created) openPlaylistModal(created.id);
        } catch (err) {
          toast(err.message, "error");
          createBtn.disabled = false;
          createBtn.textContent = "Buat playlist";
        }
      },
    });

    nameInput.addEventListener("input", () => {
      createBtn.disabled = !selected.size || !nameInput.value.trim();
    });

    openModal({
      title: "Playlist baru",
      subtitle: "Pilih item, beri nama, lalu buat",
      body: el(
        "div",
        { class: "picker" },
        el("div", {}, el("label", { class: "sheet__label", text: "Nama playlist" }), nameInput, countLine),
        picker.node
      ),
      footer: el(
        "div",
        { style: "display:flex;gap:8px;justify-content:flex-end;width:100%" },
        el("button", { class: "btn btn--ghost btn--sm", type: "button", text: "Batal", onclick: () => closeModal() }),
        createBtn
      ),
      wide: true,
    });
  }

function buildMediaPicker(selectedSet, options) {
    const opts = options || {};
    const exclude = opts.exclude || new Set();
    const multi = opts.multi !== false;
    let query = "";
    let limit = 80;

    const listHost = el("div", { class: "picker__list" });
    const searchInput = el("input", {
      class: "input",
      type: "search",
      placeholder: "Cari judul, kode, atau genre...",
      "aria-label": "Cari media untuk playlist",
    });

    function candidates() {
      const q = query.trim().toLowerCase();
      return state.items.filter((it) => {
        if (exclude.has(Number(it.id))) return false;
        if (!q) return true;
        const idx = state.searchIndex.get(Number(it.id)) || "";
        return idx.includes(q);
      });
    }

    function paint() {
      const rows = candidates();
      const visible = rows.slice(0, limit);
      const nodes = [];
      for (const item of visible) {
        const on = selectedSet.has(Number(item.id));
        const thumb = item.has_poster
          ? el("img", { class: "picker-row__thumb", alt: "", loading: "lazy", src: posterUrl(item) })
          : el("div", { class: "picker-row__thumb", style: "display:grid;place-items:center;font-size:11px;font-weight:800", text: initials(item.title || item.file_name) });
        nodes.push(
          el(
            "button",
            {
              class: "picker-row" + (on ? " is-on" : ""),
              type: "button",
              "aria-pressed": on ? "true" : "false",
              onclick: (ev) => {
                const btn = ev.currentTarget;
                if (!multi) selectedSet.clear();
                if (selectedSet.has(Number(item.id))) selectedSet.delete(Number(item.id));
                else selectedSet.add(Number(item.id));
                btn.classList.toggle("is-on", selectedSet.has(Number(item.id)));
                btn.setAttribute("aria-pressed", selectedSet.has(Number(item.id)) ? "true" : "false");
                const check = btn.querySelector(".picker-row__check");
                if (check) check.textContent = selectedSet.has(Number(item.id)) ? "✓" : "";
                if (opts.onChange) opts.onChange();
              },
            },
            thumb,
            el(
              "span",
              { class: "picker-row__body" },
              el("span", { class: "picker-row__title", text: item.title || item.file_name || "Tanpa Judul" }),
              el("span", {
                class: "picker-row__sub",
                text: [
                  isSeriesCategory(item.content_category) ? catLabel(item.content_category) : catLabel(item.content_category),
                  item.series_title && item.series_title !== item.title ? item.series_title : "",
                  item.episode_num != null ? episodeLabel(item.episode_num) : "",
                  item.year || "",
                  item.source_type === "local" ? "Lokal" : "Cloud",
                ]
                  .filter(Boolean)
                  .join(" · "),
              })
            ),
            el("span", { class: "picker-row__check", text: on ? "✓" : "", "aria-hidden": "true" })
          )
        );
      }
      if (!visible.length) {
        nodes.push(el("p", { class: "panel__empty", text: opts.emptyText || "Tidak ada media yang cocok." }));
      } else if (rows.length > limit) {
        nodes.push(
          el(
            "div",
            { style: "display:flex;justify-content:center;padding:6px" },
            el("button", {
              class: "btn btn--ghost btn--sm",
              type: "button",
              text: `Muat lebih banyak (${numberLabel(rows.length - limit)} tersisa)`,
              onclick: () => {
                limit += 80;
                paint();
              },
            })
          )
        );
      }
      listHost.replaceChildren(...nodes);
    }

    searchInput.addEventListener("input", () => {
      query = searchInput.value;
      limit = 80;
      paint();
    });
    paint();

    return {
      node: el("div", { class: "picker" }, searchInput, listHost),
      getSelected: () => Array.from(selectedSet),
    };
  }
export { buildMediaPicker, openAddToPlaylistModal, openCreatePlaylistModal, openPlaylistModal, renderPlaylistsView };