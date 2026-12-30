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
      const updated = items.length - failed;
      const itemWord = (count) => `${numberLabel(count)} ${count === 1 ? "item" : "items"}`;
      state.library.selection.clear();
      await refreshBootstrap(false);
      toast(failed
        ? `${itemWord(updated)} updated, ${numberLabel(failed)} failed.`
        : `${itemWord(items.length)} updated.`);
    } finally {
      state.library.busy = "";
      render();
    }
  };
  if (btn && typeof runAsyncAction === "function") {
    await runAsyncAction(btn, run, { busyText: "Saving..." });
  } else {
    await run();
  }
}

export async function bulkAddToPlaylist(ctx, btn) {
  const { state, api, jsonBody, adoptTask, adoptConflictTask, render, toast, runAsyncAction } = ctx;
  const target = Number(state.library.playlistTarget);
  const ids = Array.from(state.library.selection);
  if (!target) { toast("Choose a destination playlist first."); return; }
  if (!ids.length || state.library.busy) return;
  const playlist = state.playlists.find((pl) => Number(pl.id) === target);
  const run = async () => {
    state.library.busy = "playlist";
    render();
    try {
      const data = await api(`/api/playlists/${target}/items`, jsonBody({ media_ids: ids }));
      adoptTask(data, `Adding item to playlist ${playlist ? playlist.name : target}`);
      state.library.selection.clear();
      toast(`Added to playlist ${playlist ? playlist.name : target}`);
    } catch (err) {
      if (typeof adoptConflictTask !== "function" || !adoptConflictTask(err)) toast(err.message);
    } finally {
      state.library.busy = "";
      render();
    }
  };
  if (btn && typeof runAsyncAction === "function") {
    await runAsyncAction(btn, run, { busyText: "Adding..." });
  } else {
    await run();
  }
}

export async function bulkCreatePlaylist(ctx, btn) {
  const { state, api, jsonBody, adoptTask, adoptConflictTask, render, toast, runAsyncAction } = ctx;
  const name = String(state.library.newPlaylistName || "").trim();
  const ids = Array.from(state.library.selection);
  if (!name) { toast("Enter a new playlist name first."); return; }
  if (!ids.length || state.library.busy) return;
  const run = async () => {
    state.library.busy = "playlist";
    render();
    try {
      const data = await api("/api/playlists", jsonBody({ name, media_ids: ids }));
      adoptTask(data, `Creating playlist ${name}`);
      state.library.newPlaylistName = "";
      state.library.selection.clear();
      toast(`Playlist "${name}" is being created`);
    } catch (err) {
      if (typeof adoptConflictTask !== "function" || !adoptConflictTask(err)) toast(err.message);
    } finally {
      state.library.busy = "";
      render();
    }
  };
  if (btn && typeof runAsyncAction === "function") {
    await runAsyncAction(btn, run, { busyText: "Creating..." });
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
      const count = items.length;
      if (count >= 10) {
        toast(`Preparing ${numberLabel(count)} items for external player...`);
      }
      const data = await api("/api/media/play-batch", jsonBody({
        media_ids: items.map((item) => item.id),
        label: "Library selection",
      }));
      toast(data.message || `${numberLabel(count)} ${count === 1 ? "item" : "items"} sent to the player`);
    } catch (err) {
      toast(err.message);
    } finally {
      state.library.busy = "";
      render();
    }
  };
  if (btn && typeof runAsyncAction === "function") {
    await runAsyncAction(btn, run, { busyText: "Starting..." });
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
  const count = ids.length;
  const countText = `${numberLabel(count)} ${count === 1 ? "item" : "items"}`;
  toast(allSelected
    ? `Selection cleared (${countText})`
    : `Selected ${countText} from the filtered results`);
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
  const { state, el, selectInput, numberLabel, render, openClassificationTools } = ctx;
  const busy = Boolean(state.library.busy);
  const count = state.library.selection.size;
  const playlistOptions = [["", "Choose a destination playlist..."], ...state.playlists.map((pl) => [String(pl.id), pl.name || "Untitled"])];
  const nameInput = el("input", {
    class: "v6-input", type: "text", placeholder: "New playlist name",
    value: state.library.newPlaylistName || "",
    "aria-label": "New playlist name",
    oninput: (e) => { state.library.newPlaylistName = e.target.value; },
  });
  return el("div", { class: "v6-bulkbar" + (count ? "" : " is-empty"), id: "v6-bulkbar" },
    el("div", { class: "v6-bulkbar__head" },
      el("strong", { id: "v6-bulk-count", text: `${numberLabel(count)} selected` }),
      el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Select all on this page", disabled: busy, onclick: () => toggleSelectPage(ctx) }),
      el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Select all filtered results", disabled: busy, onclick: () => toggleSelectFiltered(ctx) }),
      el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Clear", disabled: busy || !count, onclick: () => { state.library.selection.clear(); render(); } })
    ),
    el("div", { class: "v6-bulkbar__actions" },
      el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Classify selected", disabled: busy || !count, onclick: () => openClassificationTools() }),
      el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Play selected", disabled: busy || !count, onclick: (e) => { const btn = e.currentTarget; return bulkPlay(ctx, btn); } }),
      el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Mark watched", disabled: busy || !count, onclick: (e) => { const btn = e.currentTarget; return bulkSetWatched(ctx, 1, btn); } }),
      el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Mark unwatched", disabled: busy || !count, onclick: (e) => { const btn = e.currentTarget; return bulkSetWatched(ctx, 0, btn); } }),
      el("div", { class: "v6-inline" },
        selectInput(playlistOptions, state.library.playlistTarget, (v) => { state.library.playlistTarget = v; }, "Destination playlist"),
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Add", disabled: busy || !count, onclick: (e) => { const btn = e.currentTarget; return bulkAddToPlaylist(ctx, btn); } })
      ),
      el("div", { class: "v6-inline" },
        nameInput,
        el("button", { class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Create playlist", disabled: busy || !count, onclick: (e) => { const btn = e.currentTarget; return bulkCreatePlaylist(ctx, btn); } })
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
  const { state, api, jsonBody, filteredItems, adoptTask, adoptConflictTask, toast, numberLabel, render } = ctx;
  const audit = state.library.audit;
  if (audit.busy) return;
  if (state.task && state.task.running) {
    if (typeof adoptConflictTask === "function") adoptConflictTask({ activeTask: state.task });
    else toast("Another task is still running. Wait for it to finish.");
    return;
  }
  const ids = filteredItems().slice(0, 500).map((item) => Number(item.id)).filter((id) => id > 0);
  if (!ids.length) {
    toast("No visible items to audit.");
    return;
  }
  audit.busy = true;
  audit.error = "";
  render();
  try {
    const data = await api("/api/subtitle-quality/audit-visible", jsonBody({ media_ids: ids }));
    adoptTask(data, "Visible subtitle audit");
    toast(`${numberLabel(ids.length)} ${ids.length === 1 ? "item" : "items"} queued for subtitle audit.`);
  } catch (err) {
    audit.busy = false;
    if (typeof adoptConflictTask !== "function" || !adoptConflictTask(err)) toast(err.message);
    render();
  }
}

export function renderSubtitleAuditPanel(ctx) {
  const { state, el, row, panel, numberLabel, AUDIT_STATUS_LABEL, runAsyncAction } = ctx;
  const audit = state.library.audit;
  if (audit.error) {
    const retryBtn = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Try again",
      onclick: async (e) => {
        const btn = e.currentTarget;
        const reload = () => loadSubtitleAuditResults(ctx);
        if (typeof runAsyncAction === "function") {
          await runAsyncAction(btn, reload, { busyText: "Loading..." });
        } else {
          await reload();
        }
      },
    });
    return el("div", { class: "v6-inline" },
      el("p", { class: "v6-panel__note", text: `Subtitle audit failed to load: ${audit.error}` }),
      retryBtn
    );
  }
  if (audit.busy) {
    const task = state.task || {};
    const isAuditTask = task.running && task.task_type === "subtitle_quality_audit";
    const progressText = isAuditTask && Number(task.total) > 0
      ? `Auditing visible subtitles (${numberLabel(task.current || 0)}/${numberLabel(task.total)})…`
      : "Auditing visible subtitles…";
    return el("div", { class: "v6-inline", role: "status", "aria-live": "polite" },
      el("p", { class: "v6-panel__note", text: progressText })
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
      text: `Audit: ${numberLabel(audit.summary.audited || 0)} items · healthy: ${numberLabel(counts.healthy || 0)} · needs review: ${numberLabel(counts.warning || 0)} · problems: ${numberLabel(counts.invalid || 0)} · embedded: ${numberLabel(counts.not_applicable || 0)} · no track: ${numberLabel(counts.not_available || 0)}.`,
    }),
    el("p", {
      class: "v6-panel__note",
      text: `DB flags: ${numberLabel(audit.summary.db_has_subtitle_count || 0)} · items with verified tracks: ${numberLabel(audit.summary.verified_track_media_count || 0)} · gap: ${numberLabel(audit.summary.db_flag_without_verified_tracks || 0)} flag-only, ${numberLabel(audit.summary.verified_tracks_without_db_flag || 0)} track-only.`,
    }),
  ];
  if (flagged.length) {
    body.push(el("div", { class: "v6-rowlist" }, ...flagged.map((result) => {
      const tracks = Array.isArray(result.tracks) ? result.tracks : [];
      const detail = tracks.map((track) => `${String(track.language || "?").toUpperCase()}: ${AUDIT_STATUS_LABEL[track.status] || track.status || "-"}`).join(" · ") || "No track";
      return row(
        result.title || `Media ${result.media_id}`,
        detail,
        el("span", { class: "v6-panel__note", text: AUDIT_STATUS_LABEL[result.status] || result.status || "-" })
      );
    })));
  }
  const auditedCount = Number(audit.summary.audited || 0);
  return panel("Visible subtitle audit", [], el("div", null, ...body), `${numberLabel(auditedCount)} ${auditedCount === 1 ? "item" : "items"}`);
}
