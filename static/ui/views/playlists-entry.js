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
  return "Unknown source";
}

function playlistSourceSummary(items) {
  let local = 0;
  let cloud = 0;
  for (const item of items) {
    const source = String(item.source_type || "").toLowerCase();
    if (source === "local") local += 1;
    else if (source === "cloud") cloud += 1;
  }
  return [local ? "Local" : "", cloud ? "TorBox" : ""].filter(Boolean).join(" + ");
}

// F18: a bare list of names made every playlist look identical. Three mini
// posters give each row an identity; adult covers follow the same hover-reveal
// policy as the library cards. An empty playlist still keeps its placeholder.
function playlistPreview(ctx, items) {
  const { el, posterUrl, initials, HOVER_REVEAL_CATEGORIES } = ctx;
  const box = el("div", { class: "v6-pl-preview", "aria-hidden": "true" });
  const sample = items.slice(0, 3);
  if (!sample.length) {
    box.classList.add("v6-pl-preview--empty");
    box.append(el("span", { class: "v6-pl-preview__none", text: "♫" }));
    return box;
  }
  for (const item of sample) {
    const url = posterUrl(item);
    const reveal = HOVER_REVEAL_CATEGORIES
      && HOVER_REVEAL_CATEGORIES.has(String(item.content_category || "").toLowerCase());
    const cell = el("span", { class: "v6-pl-preview__item" + (reveal ? " v6-pl-preview__item--reveal" : "") });
    if (url) {
      const img = el("img", {src:url,alt:"",loading:"lazy"});
      img.addEventListener("error",()=>img.replaceWith(el("span",{class:"v6-pl-preview__fallback",text:initials(item.title || item.file_name || "?")})),{once:true});
      cell.append(img);
    } else {
      cell.append(el("span", { class: "v6-pl-preview__fallback", text: initials(item.title || item.file_name || "?") }));
    }
    box.append(cell);
  }
  return box;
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

  const localBox = el("input", { type: "checkbox", checked: true, "aria-label": "Delete physical files on Local Disk" });
  const remoteBox = el("input", { type: "checkbox", checked: true, "aria-label": "Delete physical files on TorBox Cloud" });
  const localLabel = el("span");
  const remoteLabel = el("span");
  const selectAllBtn = el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Select all" });
  const selectionNote = el("span", { class: "v6-panel__count" });
  const deleteBtn = el("button", {
    class: "v6-btn v6-btn--sm v6-btn--danger", type: "button", text: "Delete selected files",
  });

  const selectedItems = () => items.filter((item) => selection.has(Number(item.id)));

  const syncToolbar = () => {
    const selected = selectedItems().length;
    const allSelected = items.length > 0 && selected === items.length;
    selectionNote.textContent = `${numberLabel(selected)} of ${numberLabel(items.length)} selected`;
    selectAllBtn.textContent = allSelected ? "Clear selection" : "Select all";
    selectAllBtn.disabled = busy || items.length === 0;
    localBox.disabled = busy;
    remoteBox.disabled = busy;
    deleteBtn.disabled = busy || selected === 0;
    deleteBtn.textContent = busy ? "Deleting..." : "Delete selected files";
    localLabel.textContent = `Local Disk (${numberLabel(sourceCount("local"))})`;
    remoteLabel.textContent = `TorBox Cloud (${numberLabel(sourceCount("cloud"))})`;
  };

  const renderList = () => {
    if (!items.length) {
      listHost.replaceChildren(el("p", { class: "v6-panel__empty", text: "This playlist has no items yet." }));
      syncToolbar();
      return;
    }
    listHost.replaceChildren(...items.map((item) => {
      const idNum = Number(item.id);
      const select = el("input", {
        type: "checkbox",
        class: "v6-row__check",
        checked: selection.has(idNum),
        "aria-label": `Select ${item.title || item.file_name || "media"}`,
        onchange: (e) => {
          if (e.currentTarget.checked) selection.add(idNum);
          else selection.delete(idNum);
          syncToolbar();
        },
      });
      const removeBtn = el("button", {
        class: "v6-btn v6-btn--sm v6-btn--danger", type: "button", text: "Remove",
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          await api(`/api/playlists/${pl.id}/items/${item.id}`, { method: "DELETE" });
          toast("Item removed from the playlist without deleting the physical file");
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
          el("label", { class: "v6-check", title: "Select to delete physical files" }, select),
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
    const parts = [`${numberLabel(Number(data.deleted_count) || 0)} deleted`];
    if (skipped.length) parts.push(`${numberLabel(skipped.length)} skipped`);
    if (failed.length) parts.push(`${numberLabel(failed.length)} failed`);
    const notes = [`Physical delete result: ${parts.join(" · ")}.`];
    if (data.m3u_regenerated) notes.push("M3U playlist updated.");
    if (data.m3u_error) notes.push(data.m3u_error);
    resultHost.replaceChildren(
      el("p", { class: "v6-panel__note", text: notes.join(" ") }),
      ...(skipped.length || failed.length
        ? [el("div", { class: "v6-rowlist" },
          ...skipped.concat(failed).map((entry) => row(
            entry.title || `Media ${entry.media_id}`,
            entry.error || entry.remote_skipped_reason || "Not deleted.",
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
    if (localBox.checked && selectedLocal) scopes.push(`Local Disk (${numberLabel(selectedLocal)} items)`);
    if (remoteBox.checked && selectedCloud) scopes.push(`TorBox Cloud (${numberLabel(selectedCloud)} items)`);
    if (!scopes.length) {
      toast("Selected items do not match the chosen storage location.");
      return;
    }
    const preview = chosen.slice(0, 3)
      .map((item) => item.title || item.file_name || `Media ${item.id}`)
      .join(", ");
    const more = chosen.length > 3 ? `, +${numberLabel(chosen.length - 3)} more` : "";
    if (!await confirmDialog({
      title: "Delete playlist physical files",
      message:
        `Permanently delete physical files for ${numberLabel(chosen.length)} playlist items?\n` +
        `Targets: ${scopes.join(" + ")}.\n` +
        `${preview}${more}\n\n` +
        "Files on the selected storage and the Library record will be deleted. This cannot be undone.",
      confirmLabel: "Delete permanently",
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
          .map((entry) => `${entry.title || `Media ${entry.media_id}`}: ${entry.error || "reason unavailable"}`);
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
        toast(data.message || "Physical delete complete.");
      }, { busyText: "Deleting..." });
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
    el("p", { class: "v6-panel__note", text: "Select items then choose the physical delete targets. Local Disk items are only affected by the Local Disk option; TorBox items only by the TorBox Cloud option." }),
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
    posterUrl, initials, HOVER_REVEAL_CATEGORIES,
  } = ctx;

  host.append(el("div", { class: "v6-section-head v6-page-header film-header" },
    el("h1", {class:"v6-section-title"}, "Playlists",el("span",{text:numberLabel(state.playlists.length)})),
    el("button",{class:"v6-btn v6-btn--primary",type:"button",text:"+ Create from Catalog",
      disabled: !state.items.length,
      title: !state.items.length ? "Add items to your catalog first" : null,
      onclick:()=>{state.library.selectMode=true;ctx.showView("library");}})
  ));
  if (!state.playlists.length) {
    host.append(emptyState("No playlists yet", "Open Catalog, select items, then create a playlist from the selection."));
    return;
  }
  const search=el("input",{class:"v6-input",type:"search",placeholder:"Find a playlist or video", "aria-label":"Find a playlist or video"});
  const status=el("span",{role:"status"});
  host.append(el("div",{class:"playlist-guide"},
    el("div",{},el("strong",{text:"Choose a playlist"}),el("p",{text:"Open the cover to manage videos. Play starts the playlist. Use ⋯ to download an M3U file or delete the playlist."})),
    el("div",{},search,status)));
  const list = el("div", { class: "collection-playlists" });
  const searchEmpty = el("p", { class: "v6-panel__empty", text: "No playlists match your search.", hidden: true, style: "flex-basis:100%" });
  const entries=[];
  search.addEventListener("input",()=>{
    const query=search.value.trim().toLowerCase();
    let count=0;
    for(const [card,words] of entries){
      card.hidden=!words.includes(query);
      if(!card.hidden) count++;
    }
    searchEmpty.hidden = !query || count > 0;
    status.textContent=query ? (count ? count+" of "+entries.length+" playlists" : "No matches. Try a different name.") : "";
  });
  state.playlists.forEach((pl) => {
    const items = Array.isArray(pl.items) ? pl.items : [];
    const count = items.length || Number(pl.item_count) || 0;
    const name = pl.name || "Untitled";
    const fileLabel = pl.file_name || "M3U not generated yet";
    const sources = playlistSourceSummary(items);
    const timed=items.filter(x=>Number(x.runtime)>0);
    const runtime=Math.round(timed.reduce((sum,x)=>sum+Number(x.runtime),0));
    const duration=runtime ? [Math.floor(runtime/60) ? Math.floor(runtime/60)+"h" : "",runtime%60 ? runtime%60+"m" : ""].filter(Boolean).join(" ")+(timed.length<count ? "+" : "") : "";
    const subText=[sources || (count ? "Playlist" : "No videos yet"),duration].filter(Boolean).join(" · ");
    // #28: four stacked buttons made a phone row ~190px tall and the technical
    // file name filled the subtitle. Keep the two frequent actions inline, fold
    // the rest into a menu, and move the file name into the subtitle tooltip.
    const moreMenu = el("details", {
      class: "v6-row__more",
      onkeydown: (e) => {
        if (e.key !== "Escape" || !e.currentTarget.open) return;
        e.preventDefault();
        e.stopPropagation();
        e.currentTarget.open = false;
        const summaryEl = e.currentTarget.querySelector("summary");
        if (summaryEl) summaryEl.focus();
      },
    },
      el("summary", {
        title: `More actions for ${name}`,
        "aria-label": `More actions for ${name}`,
        text: "\u22EF",
      }),
      el("div", { class: "v6-row__more-menu" },
        el("a", {
          class: "v6-btn v6-btn--sm",
          href: `/api/playlists/${pl.id}/download`,
          text: "Download M3U",
          title: fileLabel,
        }),
        el("button", {
          class: "v6-btn v6-btn--sm v6-btn--danger", type: "button", text: "Delete playlist",
          onclick: async () => {
            if (!await confirmDialog({
              title: "Delete playlist",
              message: `Delete playlist "${name}"?`,
              confirmLabel: "Delete playlist",
            })) return;
            try {
              await api(`/api/playlists/${pl.id}`, { method: "DELETE" });
              toast("Playlist deleted");
              await refreshBootstrap(false);
              render();
            } catch (err) { toast(err.message); }
          },
        })
      )
    );
    const node = row(name, subText, [
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Manage",
        onclick: () => openPlaylistManager(ctx, pl),
      }),
      el("button", {
        class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Play",
        disabled: count === 0,
        title: count === 0 ? "This playlist is empty" : `Play ${name}`,
        onclick: async () => {
          if (count === 0) return;
          try {
            const res = await api(`/api/playlists/${pl.id}/play`, jsonBody({}));
            toast(res.message || "Playing playlist");
          } catch (err) { toast(err.message); }
        },
      }),
      moreMenu,
    ]);
    const sub = node.querySelector(".v6-row__sub");
    if (sub) sub.title = fileLabel;
    node.classList.add("v6-row--playlist");
    node.prepend(el("button", {type:"button",class:"collection-cover",
      "aria-label":"Manage " + name,onclick:()=>openPlaylistManager(ctx,pl)},
      playlistPreview(ctx,items),el("span",{class:"collection-count",text:count ? numberLabel(count) + (count===1 ? " video" : " videos") : "Empty"})));
    entries.push([node,[name,...items.map(x=>x.title || x.file_name || "")].join(" ").toLowerCase()]);
    if(timed.length<count && duration) sub.title=fileLabel+" · Some durations are unknown";
    list.append(node);
  });
  list.append(searchEmpty);
  host.append(list);
}
