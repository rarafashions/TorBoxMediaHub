/* Playlists view module (migrated from gui-v6.js with full parity). */
export const PLAYLISTS_VIEW = Object.freeze({
  name: "playlists",
  fallback: "gui-v6.js",
  status: "migrated",
});

function playlistStorageLabel(item) {
  const source = String(item.source_type || "").toLowerCase();
  if (source === "local") return "Local Disk";
  if (source === "cloud") {
    const kind = String(item.torbox_kind || "torrent").toLowerCase();
    if (kind === "usenet") return "TorBox Usenet";
    if (kind === "webdl") return "TorBox WebDL";
    return "TorBox Torrent";
  }
  return "Sumber tidak dikenal";
}

function openPlaylistManager(ctx, pl) {
  const {
    state, el, row, pill, api, jsonBody, toast, confirmDialog, runAsyncAction,
    openModal, refreshBootstrap, render, numberLabel, formatBytes, CAT_LABELS,
  } = ctx;
  const box = el("div", { class: "v6-playlist-manager" });
  const modal = openModal(pl.name || "Playlist", box);
  let items = Array.isArray(pl.items) ? pl.items.slice() : [];
  let selection = new Set();
  let busy = false;

  const listHost = el("div", { class: "v6-rowlist v6-playlist-items" });
  const resultHost = el("div");

  const sourceCount = (kind) => items.filter((item) => {
    const source = String(item.source_type || "").toLowerCase();
    return kind === "local" ? source === "local" : source === "cloud";
  }).length;

  const localBox = el("input", { type: "checkbox", checked: true, "aria-label": "Hapus file fisik di Local Disk" });
  const remoteBox = el("input", { type: "checkbox", checked: true, "aria-label": "Hapus file fisik di TorBox Cloud" });
  const localLabel = el("span");
  const remoteLabel = el("span");
  const selectAllBtn = el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Pilih semua" });
  const selectionNote = el("span", { class: "v6-panel__count" });
  const deleteBtn = el("button", {
    class: "v6-btn v6-btn--sm v6-btn--danger", type: "button", text: "Hapus file terpilih",
  });

  const selectedItems = () => items.filter((item) => selection.has(Number(item.id)));

  const syncToolbar = () => {
    const selected = selectedItems().length;
    const allSelected = items.length > 0 && selected === items.length;
    selectionNote.textContent = `${numberLabel(selected)} dari ${numberLabel(items.length)} dipilih`;
    selectAllBtn.textContent = allSelected ? "Bersihkan pilihan" : "Pilih semua";
    selectAllBtn.disabled = busy || items.length === 0;
    localBox.disabled = busy;
    remoteBox.disabled = busy;
    deleteBtn.disabled = busy || selected === 0;
    deleteBtn.textContent = busy ? "Menghapus..." : "Hapus file terpilih";
    localLabel.textContent = `Local Disk (${numberLabel(sourceCount("local"))})`;
    remoteLabel.textContent = `TorBox Cloud (${numberLabel(sourceCount("cloud"))})`;
  };

  const renderList = () => {
    if (!items.length) {
      listHost.replaceChildren(el("p", { class: "v6-panel__empty", text: "Playlist ini belum berisi item." }));
      syncToolbar();
      return;
    }
    listHost.replaceChildren(...items.map((item) => {
      const idNum = Number(item.id);
      const select = el("input", {
        type: "checkbox",
        class: "v6-row__check",
        checked: selection.has(idNum),
        "aria-label": `Pilih ${item.title || item.file_name || "media"}`,
        onchange: (e) => {
          if (e.currentTarget.checked) selection.add(idNum);
          else selection.delete(idNum);
          syncToolbar();
        },
      });
      const removeBtn = el("button", {
        class: "v6-btn v6-btn--sm v6-btn--danger", type: "button", text: "Keluarkan",
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          await api(`/api/playlists/${pl.id}/items/${item.id}`, { method: "DELETE" });
          toast("Item dikeluarkan dari playlist tanpa menghapus file fisik");
          selection.delete(idNum);
          await reloadItems();
          renderList();
          render();
        }).catch((err) => toast(err.message)),
      });
      return row(
        item.title || item.file_name || `Media ${item.id}`,
        [
          CAT_LABELS[item.content_category] || "",
          item.year ? String(item.year) : "",
          formatBytes(item.file_size),
          playlistStorageLabel(item),
        ].filter(Boolean).join(" · "),
        [
          el("label", { class: "v6-check", title: "Pilih untuk hapus file fisik" }, select),
          removeBtn,
        ]
      );
    }));
    syncToolbar();
  };

  const reloadItems = async () => {
    await refreshBootstrap(false);
    const fresh = state.playlists.find((p) => Number(p.id) === Number(pl.id));
    items = fresh && Array.isArray(fresh.items) ? fresh.items.slice() : [];
    const live = new Set(items.map((item) => Number(item.id)));
    selection = new Set([...selection].filter((id) => live.has(id)));
  };

  const renderDeleteResults = (data) => {
    const results = Array.isArray(data.results) ? data.results : [];
    const skipped = results.filter((entry) => !entry.ok && entry.skipped);
    const failed = results.filter((entry) => !entry.ok && !entry.skipped);
    const parts = [`${numberLabel(Number(data.deleted_count) || 0)} dihapus`];
    if (skipped.length) parts.push(`${numberLabel(skipped.length)} dilewati`);
    if (failed.length) parts.push(`${numberLabel(failed.length)} gagal`);
    const notes = [`Hasil hapus fisik: ${parts.join(" · ")}.`];
    if (data.m3u_regenerated) notes.push("M3U playlist sudah diperbarui.");
    if (data.m3u_error) notes.push(data.m3u_error);
    resultHost.replaceChildren(
      el("p", { class: "v6-panel__note", text: notes.join(" ") }),
      ...(skipped.length || failed.length
        ? [el("div", { class: "v6-rowlist" },
          ...skipped.concat(failed).map((entry) => row(
            entry.title || `Media ${entry.media_id}`,
            entry.error || entry.remote_skipped_reason || "Tidak dihapus.",
            pill(entry.skipped ? "idle" : "failed")
          ))
        )]
        : [])
    );
  };

  selectAllBtn.addEventListener("click", () => {
    const allSelected = items.length > 0 && items.every((item) => selection.has(Number(item.id)));
    if (allSelected) selection.clear();
    else items.forEach((item) => selection.add(Number(item.id)));
    renderList();
  });

  deleteBtn.addEventListener("click", async () => {
    if (busy) return;
    const chosen = selectedItems();
    if (!chosen.length) return;
    const isLocal = (item) => String(item.source_type || "").toLowerCase() === "local";
    const isCloud = (item) => String(item.source_type || "").toLowerCase() === "cloud";
    const selectedLocal = chosen.filter(isLocal).length;
    const selectedCloud = chosen.filter(isCloud).length;
    const scopes = [];
    if (localBox.checked && selectedLocal) scopes.push(`Local Disk (${numberLabel(selectedLocal)} item)`);
    if (remoteBox.checked && selectedCloud) scopes.push(`TorBox Cloud (${numberLabel(selectedCloud)} item)`);
    if (!scopes.length) {
      toast("Item terpilih tidak cocok dengan lokasi penyimpanan yang dipilih.");
      return;
    }
    const preview = chosen.slice(0, 3)
      .map((item) => item.title || item.file_name || `Media ${item.id}`)
      .join(", ");
    const more = chosen.length > 3 ? `, +${numberLabel(chosen.length - 3)} lainnya` : "";
    if (!await confirmDialog({
      title: "Hapus file fisik playlist",
      message:
        `Hapus permanen file fisik untuk ${numberLabel(chosen.length)} item playlist?\n` +
        `Target: ${scopes.join(" + ")}.\n` +
        `${preview}${more}\n\n` +
        "File pada penyimpanan terpilih dan record Library akan dihapus. Tindakan ini tidak bisa dibatalkan.",
      confirmLabel: "Hapus permanen",
    })) return;

    resultHost.replaceChildren();
    try {
      await runAsyncAction(deleteBtn, async () => {
        busy = true;
        box.classList.add("is-busy");
        syncToolbar();
        const data = await api(`/api/playlists/${pl.id}/delete-physical`, jsonBody({
          media_ids: chosen.map((item) => Number(item.id)),
          delete_local: localBox.checked,
          delete_remote: remoteBox.checked,
        }));
        renderDeleteResults(data);
        const detailErrors = (Array.isArray(data.results) ? data.results : [])
          .filter((entry) => !entry.ok)
          .map((entry) => `${entry.title || `Media ${entry.media_id}`}: ${entry.error || "alasan tidak tersedia"}`);
        if (detailErrors.length) toast(detailErrors.join(" | "), "error");
        await reloadItems();
        const failing = new Set(
          (Array.isArray(data.results) ? data.results : [])
            .filter((entry) => !entry.ok && !entry.skipped)
            .map((entry) => Number(entry.media_id))
        );
        selection = new Set(items
          .map((item) => Number(item.id))
          .filter((id) => failing.has(id)));
        renderList();
        render();
        toast(data.message || "Hapus fisik selesai.");
      }, { busyText: "Menghapus..." });
    } catch (err) {
      toast(err.message);
    } finally {
      busy = false;
      box.classList.remove("is-busy");
      syncToolbar();
    }
  });

  box.append(
    el("div", { class: "v6-playlist-toolbar" },
      selectAllBtn,
      selectionNote,
      el("span", { style: "flex:1 1 auto" }),
      el("label", { class: "v6-check" }, localBox, localLabel),
      el("label", { class: "v6-check" }, remoteBox, remoteLabel),
      deleteBtn
    ),
    el("p", { class: "v6-panel__note", text: "Pilih item lalu tentukan target hapus fisik. Item dari Local Disk hanya terpengaruh opsi Local Disk, item TorBox hanya terpengaruh opsi TorBox Cloud." }),
    resultHost,
    listHost
  );

  renderList();
  return modal;
}

export function renderPlaylistsView(host, ctx) {
  const {
    state, el, row, emptyState, api, jsonBody, toast,
    confirmDialog, refreshBootstrap, render, numberLabel, runAsyncAction,
  } = ctx;

  host.append(el("div", { class: "v6-section-head v6-page-header" },
    el("h2", { class: "v6-section-title", text: `Playlist (${numberLabel(state.playlists.length)})` }),
    el("span", { class: "v6-panel__note", text: "Playlist dikelola dari sini dan dari Katalog (pilih item lalu buat playlist)." })
  ));
  if (!state.playlists.length) {
    host.append(emptyState("Belum ada playlist", "Buka Katalog, aktifkan Pilih item, lalu buat playlist dari item yang dipilih."));
    return;
  }
  const list = el("div", { class: "v6-rowlist" });
  state.playlists.forEach((pl) => {
    const count = Array.isArray(pl.items) ? pl.items.length : Number(pl.item_count) || 0;
    const name = pl.name || "Tanpa Nama";
    const fileLabel = pl.file_name || "M3U belum dibuat";
    // #28: four stacked buttons made a phone row ~190px tall and the technical
    // file name filled the subtitle. Keep the two frequent actions inline, fold
    // the rest into a menu, and move the file name into the subtitle tooltip.
    const node = row(name, `${numberLabel(count)} item`, [
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Kelola",
        onclick: () => openPlaylistManager(ctx, pl),
      }),
      el("button", {
        class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Putar",
        disabled: count === 0,
        onclick: async () => {
          try {
            const res = await api(`/api/playlists/${pl.id}/play`, jsonBody({}));
            toast(res.message || "Memutar playlist");
          } catch (err) { toast(err.message); }
        },
      }),
      el("details", { class: "v6-row__more" },
        el("summary", {
          title: `Aksi lain untuk ${name}`,
          "aria-label": `Aksi lain untuk ${name}`,
          text: "\u22EF",
        }),
        el("div", { class: "v6-row__more-menu" },
          el("a", {
            class: "v6-btn v6-btn--sm",
            href: `/api/playlists/${pl.id}/download`,
            text: "Unduh M3U",
            title: fileLabel,
          }),
          el("button", {
            class: "v6-btn v6-btn--sm v6-btn--danger", type: "button", text: "Hapus playlist",
            onclick: async () => {
              if (!await confirmDialog({
                title: "Hapus playlist",
                message: `Hapus playlist "${pl.name}"?`,
                confirmLabel: "Hapus playlist",
              })) return;
              try {
                await api(`/api/playlists/${pl.id}`, { method: "DELETE" });
                toast("Playlist dihapus");
                await refreshBootstrap(false);
                render();
              } catch (err) { toast(err.message); }
            },
          })
        )
      ),
    ]);
    const sub = node.querySelector(".v6-row__sub");
    if (sub) sub.title = fileLabel;
    node.classList.add("v6-row--playlist");
    list.append(node);
  });
  host.append(list);
}
