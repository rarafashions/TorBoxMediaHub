/* Library bulk selection, batch actions, and subtitle audit panel.
 *
 * All DOM construction and batch action lifecycles live here while catalog
 * state, API transport, and bootstrap refresh remain injected from gui-v6.js.
 */

function selectedItems(ctx) {
  const { state } = ctx;
  return state.items.filter((item) => state.library.selection.has(Number(item.id)));
}

export async function bulkSetWatched(ctx, value, btn) {
  const { state, api, jsonBody, refreshBootstrap, render, toast, numberLabel, runAsyncAction } = ctx;
  const items = selectedItems(ctx);
  if (!items.length || state.library.busy) return;
  const run = async () => {
    state.library.busy = value ? "watched" : "unwatched";
    render();
    try {
      const results = await Promise.allSettled(items.map((item) =>
        api(`/api/media/${item.id}/watched`, jsonBody({ is_watched: value })).then(() => {
          item.is_watched = value;
        })
      ));
      const failed = results.filter((r) => r.status === "rejected").length;
      state.library.selection.clear();
      await refreshBootstrap(false);
      toast(failed
        ? `${numberLabel(items.length - failed)} item diperbarui, ${numberLabel(failed)} gagal.`
        : `${numberLabel(items.length)} item diperbarui.`);
    } finally {
      state.library.busy = "";
      render();
    }
  };
  if (btn && typeof runAsyncAction === "function") {
    await runAsyncAction(btn, run, { busyText: "Menyimpan..." });
  } else {
    await run();
  }
}

export async function bulkAddToPlaylist(ctx, btn) {
  const { state, api, jsonBody, adoptTask, render, toast, runAsyncAction } = ctx;
  const target = Number(state.library.playlistTarget);
  const ids = Array.from(state.library.selection);
  if (!target) { toast("Pilih playlist tujuan lebih dulu."); return; }
  if (!ids.length || state.library.busy) return;
  const playlist = state.playlists.find((pl) => Number(pl.id) === target);
  const run = async () => {
    state.library.busy = "playlist";
    render();
    try {
      const data = await api(`/api/playlists/${target}/items`, jsonBody({ media_ids: ids }));
      adoptTask(data, `Menambah item ke playlist ${playlist ? playlist.name : target}`);
      state.library.selection.clear();
      toast(`Ditambahkan ke playlist ${playlist ? playlist.name : target}`);
    } catch (err) {
      toast(err.message);
    } finally {
      state.library.busy = "";
      render();
    }
  };
  if (btn && typeof runAsyncAction === "function") {
    await runAsyncAction(btn, run, { busyText: "Menambah..." });
  } else {
    await run();
  }
}

export async function bulkCreatePlaylist(ctx, btn) {
  const { state, api, jsonBody, adoptTask, render, toast, runAsyncAction } = ctx;
  const name = String(state.library.newPlaylistName || "").trim();
  const ids = Array.from(state.library.selection);
  if (!name) { toast("Isi nama playlist baru lebih dulu."); return; }
  if (!ids.length || state.library.busy) return;
  const run = async () => {
    state.library.busy = "playlist";
    render();
    try {
      const data = await api("/api/playlists", jsonBody({ name, media_ids: ids }));
      adoptTask(data, `Membuat playlist ${name}`);
      state.library.newPlaylistName = "";
      state.library.selection.clear();
      toast(`Playlist "${name}" sedang dibuat`);
    } catch (err) {
      toast(err.message);
    } finally {
      state.library.busy = "";
      render();
    }
  };
  if (btn && typeof runAsyncAction === "function") {
    await runAsyncAction(btn, run, { busyText: "Membuat..." });
  } else {
    await run();
  }
}

export async function bulkPlay(ctx, btn) {
  const { state, api, jsonBody, render, toast, numberLabel, runAsyncAction } = ctx;
  const items = selectedItems(ctx);
  if (!items.length || state.library.busy) return;
  const run = async () => {
    state.library.busy = "play";
    render();
    try {
      const data = await api("/api/media/play-batch", jsonBody({
        media_ids: items.map((item) => item.id),
        label: "Pilihan Library",
      }));
      toast(data.message || `${numberLabel(items.length)} item dikirim ke player`);
    } catch (err) {
      toast(err.message);
    } finally {
      state.library.busy = "";
      render();
    }
  };
  if (btn && typeof runAsyncAction === "function") {
    await runAsyncAction(btn, run, { busyText: "Memutar..." });
  } else {
    await run();
  }
}

export function toggleSelectFiltered(ctx) {
  const { state, filteredItems, numberLabel, toast, render } = ctx;
  const ids = filteredItems().map((item) => Number(item.id)).filter((id) => id > 0);
  if (!ids.length) return;
  const allSelected = ids.every((id) => state.library.selection.has(id));
  ids.forEach((id) => {
    if (allSelected) state.library.selection.delete(id);
    else state.library.selection.add(id);
  });
  toast(allSelected
    ? `Pilihan ${numberLabel(ids.length)} item dibersihkan`
    : `${numberLabel(ids.length)} item pada hasil filter dipilih`);
  render();
}

export function toggleSelectPage(ctx) {
  const { state, render } = ctx;
  const ids = state.library.pageIds || [];
  if (!ids.length) return;
  const allSelected = ids.every((id) => state.library.selection.has(id));
  ids.forEach((id) => {
    if (allSelected) state.library.selection.delete(id);
    else state.library.selection.add(id);
  });
  render();
}

export function renderBulkBar(ctx) {
  const { state, el, selectInput, numberLabel, render } = ctx;
  const busy = Boolean(state.library.busy);
  const count = state.library.selection.size;
  const playlistOptions = [["", "Pilih playlist tujuan..."], ...state.playlists.map((pl) => [String(pl.id), pl.name || "Tanpa Nama"])];
  const nameInput = el("input", {
    class: "v6-input", type: "text", placeholder: "Nama playlist baru",
    value: state.library.newPlaylistName || "",
    "aria-label": "Nama playlist baru",
    oninput: (e) => { state.library.newPlaylistName = e.target.value; },
  });
  return el("div", { class: "v6-bulkbar" + (count ? "" : " is-empty"), id: "v6-bulkbar" },
    el("div", { class: "v6-bulkbar__head" },
      el("strong", { id: "v6-bulk-count", text: `${numberLabel(count)} dipilih` }),
      el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Pilih semua di halaman", disabled: busy, onclick: () => toggleSelectPage(ctx) }),
      el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Pilih semua hasil filter", disabled: busy, onclick: () => toggleSelectFiltered(ctx) }),
      el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Bersihkan", disabled: busy || !count, onclick: () => { state.library.selection.clear(); render(); } })
    ),
    el("div", { class: "v6-bulkbar__actions" },
      el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Putar terpilih", disabled: busy || !count, onclick: (e) => { const btn = e.currentTarget; return bulkPlay(ctx, btn); } }),
      el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Tandai ditonton", disabled: busy || !count, onclick: (e) => { const btn = e.currentTarget; return bulkSetWatched(ctx, 1, btn); } }),
      el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Tandai belum ditonton", disabled: busy || !count, onclick: (e) => { const btn = e.currentTarget; return bulkSetWatched(ctx, 0, btn); } }),
      el("div", { class: "v6-inline" },
        selectInput(playlistOptions, state.library.playlistTarget, (v) => { state.library.playlistTarget = v; }, "Playlist tujuan"),
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Tambahkan", disabled: busy || !count, onclick: (e) => { const btn = e.currentTarget; return bulkAddToPlaylist(ctx, btn); } })
      ),
      el("div", { class: "v6-inline" },
        nameInput,
        el("button", { class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Buat playlist", disabled: busy || !count, onclick: (e) => { const btn = e.currentTarget; return bulkCreatePlaylist(ctx, btn); } })
      )
    )
  );
}

export async function loadSubtitleAuditResults(ctx) {
  const { state, api, render } = ctx;
  const audit = state.library.audit;
  try {
    const data = await api("/api/subtitle-quality/audit-visible/results");
    const results = Array.isArray(data.results) ? data.results : [];
    const byId = {};
    results.forEach((result) => { byId[Number(result.media_id)] = result; });
    audit.results = results;
    audit.byId = byId;
    audit.summary = data.summary || null;
    audit.error = "";
    audit.busy = false;
    if (state.view === "library") render();
  } catch (err) {
    audit.error = err.message;
    audit.busy = false;
    if (state.view === "library") render();
  }
}

export async function startSubtitleAudit(ctx) {
  const { state, api, jsonBody, filteredItems, adoptTask, toast, numberLabel, render } = ctx;
  const audit = state.library.audit;
  if (audit.busy) return;
  if (state.task && state.task.running) {
    toast("Tugas lain masih berjalan. Tunggu sampai selesai.");
    return;
  }
  const ids = filteredItems().slice(0, 500).map((item) => Number(item.id)).filter((id) => id > 0);
  if (!ids.length) {
    toast("Tidak ada item yang terlihat untuk diaudit.");
    return;
  }
  audit.busy = true;
  audit.error = "";
  render();
  try {
    const data = await api("/api/subtitle-quality/audit-visible", jsonBody({ media_ids: ids }));
    adoptTask(data, "Audit subtitle terlihat");
    toast(`${numberLabel(ids.length)} item masuk antrean audit subtitle.`);
  } catch (err) {
    audit.busy = false;
    toast(err.message);
    render();
  }
}

export function renderSubtitleAuditPanel(ctx) {
  const { state, el, row, panel, numberLabel, AUDIT_STATUS_LABEL, runAsyncAction } = ctx;
  const audit = state.library.audit;
  if (audit.error) {
    const retryBtn = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Coba lagi",
      onclick: async (e) => {
        const btn = e.currentTarget;
        const reload = () => loadSubtitleAuditResults(ctx);
        if (typeof runAsyncAction === "function") {
          await runAsyncAction(btn, reload, { busyText: "Memuat..." });
        } else {
          await reload();
        }
      },
    });
    return el("div", { class: "v6-inline" },
      el("p", { class: "v6-panel__note", text: `Audit subtitle gagal dimuat: ${audit.error}` }),
      retryBtn
    );
  }
  if (!audit.summary) return null;
  const counts = audit.summary.counts || {};
  const flagged = audit.results
    .filter((result) => result.status === "warning" || result.status === "invalid")
    .slice(0, 12);
  const body = [
    el("p", {
      class: "v6-panel__note",
      text: `Audit: ${numberLabel(audit.summary.audited || 0)} media · ${numberLabel(counts.healthy || 0)} sehat · ${numberLabel(counts.warning || 0)} perlu dicek · ${numberLabel(counts.invalid || 0)} bermasalah · ${numberLabel(counts.not_applicable || 0)} embedded · ${numberLabel(counts.not_available || 0)} tanpa track.`,
    }),
    el("p", {
      class: "v6-panel__note",
      text: `Flag DB: ${numberLabel(audit.summary.db_has_subtitle_count || 0)} · media dengan track terverifikasi: ${numberLabel(audit.summary.verified_track_media_count || 0)} · selisih: ${numberLabel(audit.summary.db_flag_without_verified_tracks || 0)} flag-only, ${numberLabel(audit.summary.verified_tracks_without_db_flag || 0)} track-only.`,
    }),
  ];
  if (flagged.length) {
    body.push(el("div", { class: "v6-rowlist" }, ...flagged.map((result) => {
      const tracks = Array.isArray(result.tracks) ? result.tracks : [];
      const detail = tracks.map((track) => `${String(track.language || "?").toUpperCase()}: ${AUDIT_STATUS_LABEL[track.status] || track.status || "-"}`).join(" · ") || "Tidak ada track";
      return row(
        result.title || `Media ${result.media_id}`,
        detail,
        el("span", { class: "v6-panel__note", text: AUDIT_STATUS_LABEL[result.status] || result.status || "-" })
      );
    })));
  }
  return panel("Audit subtitle terlihat", [], el("div", null, ...body), `${numberLabel(audit.summary.audited || 0)} media`);
}
