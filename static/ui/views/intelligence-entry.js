/* Intelligence view module (migrated from gui-v6.js with full parity). */
import {
  tasteActionButton, tasteBarsNode, tasteChipsNode, tasteFactsNode, tasteLibraryLink,
} from "./taste-panel.js";
import { runMonitoredTask } from "../core/task-client.js";
import {
  libraryGapProvenance,
  libraryGapProvenanceText,
  libraryMissingCount,
} from "./library-gap-provenance.js";

export const INTELLIGENCE_VIEW = Object.freeze({
  name: "intelligence",
  fallback: "gui-v6.js",
  status: "migrated",
});

export async function loadIntelligenceView(ctx, force) {
  const { state, api, render } = ctx;
  const intel = state.intelligence;
  if (intel.loading || (!force && intel.data && Date.now() - intel.loadedAt < 30000)) return;
  intel.loading = true;
  intel.error = "";
  render();
  const [main, deletions, promo] = await Promise.allSettled([
    api("/api/library-intelligence"),
    api("/api/library-intelligence/deletions?days=7&limit=30"),
    api("/api/intelligence/promo-ads"),
  ]);
  if (main.status === "fulfilled") {
    intel.data = main.value;
  } else {
    intel.error = (main.reason && main.reason.message) || "Failed to load Library Intelligence.";
  }
  if (deletions.status === "fulfilled") {
    intel.deletions = deletions.value;
    intel.deletionsError = "";
  } else {
    intel.deletionsError = (deletions.reason && deletions.reason.message) || "Failed to load the deletion report.";
  }
  if (promo.status === "fulfilled" && promo.value) {
    intel.promoAds = Array.isArray(promo.value.items) ? promo.value.items : [];
    intel.promoBytes = Number(promo.value.total_bytes || 0);
  } else if (!Array.isArray(intel.promoAds)) {
    intel.promoAds = [];
    intel.promoBytes = 0;
  }
  intel.loadedAt = Date.now();
  intel.loading = false;
  render();
}

async function loadMaintenance(ctx) {
  const { state, api, render } = ctx;
  const intel = state.intelligence;
  if (intel.maintenanceLoading) return;
  intel.maintenanceLoading = true;
  try {
    intel.maintenance = await api("/api/library-maintenance");
    intel.maintenanceError = "";
  } catch (error) {
    intel.maintenanceError = error.message;
  } finally {
    intel.maintenanceLoading = false;
    if (state.view === "intelligence") render();
  }
}

async function runMaintenance(ctx, kind, fileName) {
  const { state, api, render, confirmDialog, toast } = ctx;
  const intel = state.intelligence;
  if (intel.maintenanceBusy || (state.task && state.task.running)) return;
  const messages = {
    reset: "A verified backup is created first. Provider metadata and non-manual provider covers are reset for eligible videos. Built-in inventory, manual choices, subtitles, watch history, playlists and source files are kept. Cache files are not deleted. Continue?",
    restore: "This replaces the entire database, including library, settings, API keys, subtitles, playlists, News AI taste data and watch history. A verified backup of the current state is created first. Existing conflicting cache files block restore. Continue?",
  };
  if (messages[kind] && !await confirmDialog({ title: kind === "reset" ? "Reset enrichment metadata" : "Restore library backup", message: messages[kind], confirmLabel: kind === "reset" ? "Reset metadata" : "Restore backup" })) return;
  intel.maintenanceBusy = kind;
  render();
  try {
    const result = await api(`/api/library-maintenance/${kind}`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(fileName ? { file_name: fileName } : {}), timeout: 0,
    });
    toast(kind === "reset" ? `Metadata reset for ${result.reset_items} videos` : kind === "restore" ? "Library backup restored" : "Verified backup created");
    await loadMaintenance(ctx);
  } catch (error) {
    toast(error.message);
  } finally {
    intel.maintenanceBusy = false;
    if (state.view === "intelligence") render();
  }
}

async function repairSeries(ctx, group) {
  const { state, api, render, confirmDialog, toast } = ctx;
  const intel = state.intelligence;
  if (intel.maintenanceBusy || (state.task && state.task.running)) return;
  const message = group.ids.length + " videos in " + group.source + " will be reviewed: "
    + group.category_changes + " category changes, " + group.metadata_resets + " TMDb metadata resets, "
    + group.poster_resets + " provider poster resets. A verified backup is created first. "
    + "Manual choices and protected items remain unchanged. Continue?";
  if (!await confirmDialog({ title: "Correct Series metadata", message, confirmLabel: "Back up and correct" })) return;
  intel.maintenanceBusy = "repair";
  render();
  try {
    const result = await api("/api/library-maintenance/repair-series", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source: group.source, fingerprint: group.fingerprint }), timeout: 0,
    });
    toast("Series corrected for " + result.classified + " videos. Verified backup created.");
    if (typeof ctx.refreshBootstrap === "function") await ctx.refreshBootstrap(false);
    await loadMaintenance(ctx);
  } catch (error) { toast(error.message); }
  finally { intel.maintenanceBusy = false; if (state.view === "intelligence") render(); }
}

async function recomputeSeriesTitles(ctx) {
  const { state, api, render, confirmDialog, toast } = ctx;
  const intel = state.intelligence;
  if (intel.maintenanceBusy || (state.task && state.task.running)) return;
  const preview = (intel.maintenance && intel.maintenance.series_title_recompute) || {};
  const message = (preview.eligible || 0) + " stored series titles can be refreshed from their titles. "
    + "Manual titles, locks, provider identities and pack groups stay unchanged. A verified backup is created first. Continue?";
  if (!await confirmDialog({ title: "Recompute series titles", message, confirmLabel: "Back up and refresh" })) return;
  intel.maintenanceBusy = "recompute-titles";
  render();
  try {
    const result = await api("/api/library-maintenance/recompute-series-titles", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}), timeout: 0,
    });
    toast("Refreshed " + result.updated + " series titles. Verified backup created.");
    if (typeof ctx.refreshBootstrap === "function") await ctx.refreshBootstrap(false);
    await loadMaintenance(ctx);
  } catch (error) { toast(error.message); }
  finally { intel.maintenanceBusy = false; if (state.view === "intelligence") render(); }
}

function maintenancePanel(ctx) {
  const { state, el, panel, row, numberLabel } = ctx;
  const intel = state.intelligence;
  const data = intel.maintenance;
  if (!data && !intel.maintenanceLoading && !intel.maintenanceError) loadMaintenance(ctx);
  const busy = Boolean(intel.maintenanceBusy || (state.task && state.task.running));
  const preview = (data && data.preview) || {};
  const titlePreview = (data && data.series_title_recompute) || {};
  const backups = (data && data.backups) || [];
  const backupRows = backups.slice(0, 12).map((backup) => row(
    backup.file_name,
    `${new Date(backup.created_at * 1000).toLocaleString()} · ${numberLabel(Math.round(backup.size_bytes / 1048576))} MB`,
    el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Restore", disabled: busy,
      onclick: () => runMaintenance(ctx, "restore", backup.file_name) })
  ));
  return panel("Library maintenance", [], el("div", null,
    el("p", { class: "v6-panel__note", text: "Back up your library or reset enrichment metadata before running Enrich metadata again." }),
    intel.maintenanceBusy ? el("p", { class: "v6-panel__note v6-inline", role: "status", "aria-live": "polite" },
      el("span", { class: "v6-spinner", "aria-hidden": "true" }),
      el("span", { text: "Working... Please wait until this operation finishes." })) : null,
    !data && !intel.maintenanceError
      ? el("p", { class: "v6-panel__note v6-inline", role: "status", "aria-live": "polite" },
        el("span", { class: "v6-spinner", "aria-hidden": "true" }),
        el("span", { text: "Loading maintenance details..." }))
      : el("p", { class: "v6-panel__note", text: data ? `${numberLabel(preview.eligible || 0)} eligible · ${numberLabel(preview.preserved || 0)} already clear, protected or source-specific` : intel.maintenanceError }),
    el("div", { class: "v6-chips tmh-maint-actions" },
      el("button", { class: "v6-btn v6-btn--sm tmh-action-primary", type: "button", text: "Create backup", disabled: busy || !data, onclick: () => runMaintenance(ctx, "backup") }),
      el("button", { class: "v6-btn v6-btn--sm tmh-action-secondary", type: "button", text: "Reset enrichment metadata", disabled: busy || !data || !preview.eligible, onclick: () => runMaintenance(ctx, "reset") }),
      el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Recompute series titles", disabled: busy || !data || !titlePreview.eligible, onclick: () => recomputeSeriesTitles(ctx) }),
      intel.maintenanceError ? el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Retry", disabled: busy, onclick: () => loadMaintenance(ctx) }) : null
    ),
    titlePreview.eligible
      ? el("p", { class: "v6-panel__note", text: `${numberLabel(titlePreview.eligible)} stored series titles can be refreshed from their titles. Manual titles, locks, provider identities and pack groups stay unchanged. A verified backup is created first.` })
      : null,
    Array.isArray(data && data.series_repair) && data.series_repair.length
      ? el("section", { class: "tmh-series-review", "aria-label": "Series metadata review" },
        el("h3", { text: "Series metadata review" }),
        el("p", { class: "v6-panel__note", text: "Review each confirmed source before correction. A verified backup is created first." }),
        el("div", { class: "v6-rowlist" },
          ...data.series_repair.map((group) => row(group.source,
            numberLabel(group.ids.length) + " videos · " + numberLabel(group.category_changes) + " category changes · " + numberLabel(group.metadata_resets) + " metadata resets · " + numberLabel(group.protected) + " protected",
            el("button", { class: "v6-btn v6-btn--sm tmh-action-secondary", type: "button", text: "Review correction",
              disabled: busy || !group.ids.length || (!group.category_changes && !group.metadata_resets), onclick: () => repairSeries(ctx, group) })))
        ))
      : null,
    el("p", { class: "v6-panel__note tmh-maint-privacy", text: "Backups contain the library database, News AI data, cache and playlist files, including saved settings and API keys. Keep them private." }),
    backupRows.length ? el("div", { class: "v6-rowlist" }, ...backupRows) : el("p", { class: "v6-panel__empty", text: "No library maintenance backups yet." })
  ));
}

const PACK_REASON_LABELS = {
  auto: "automatic",
  sequential: "sequential",
  manual: "manual",
  grouped: "grouped",
  sxxe: "already SxxExx (unchanged)",
  split_scenes: "movie split by scene",
  no_evidence: "no pack evidence",
  manual_title: "manual title protected",
  classification_locked: "classification locked",
  no_title: "unusable parent name",
  off: "off",
};

async function loadPackReview(ctx, force = false) {
  const { state, api, render } = ctx;
  const intel = state.intelligence;
  if (!intel.packs) intel.packs = { rows: null, loading: false, error: "" };
  const packs = intel.packs;
  if (packs.loading || (packs.rows !== null && !force)) return;
  packs.loading = true;
  packs.error = "";
  if (force && state.view === "intelligence") render();
  try {
    const payload = await api("/api/packs");
    packs.rows = Array.isArray(payload.items) ? payload.items : [];
  } catch (error) {
    packs.error = (error && error.message) || "Failed to load series packs.";
  } finally {
    packs.loading = false;
    if (state.view === "intelligence") render();
  }
}

function packReviewPanel(ctx) {
  const {
    state, el, api, jsonBody, panel, numberLabel, toast, confirmDialog, render,
    runAsyncAction,
  } = ctx;
  const intel = state.intelligence;
  if (!intel.packs) intel.packs = { rows: null, loading: false, error: "" };
  const packs = intel.packs;
  if (packs.rows === null && !packs.loading && !packs.error) {
    loadPackReview(ctx).catch(() => {});
  }
  const rows = Array.isArray(packs.rows) ? packs.rows : [];
  const needsAttention = rows.filter((pack) => pack.decision !== "grouped");
  const grouped = rows.length - needsAttention.length;
  const lockedPacks = needsAttention.filter((pack) => Number(pack.classification_locked_files || 0) > 0).length;
  const refresh = el("button", {
    class: "v6-btn v6-btn--sm",
    type: "button",
    text: packs.loading ? "Refreshing..." : "Refresh",
    disabled: packs.loading,
    onclick: () => loadPackReview(ctx, true),
  });
  let body;
  if (packs.error && !rows.length) {
    body = el("p", { class: "v6-panel__empty", text: `Series packs could not load: ${packs.error}` });
  } else if (packs.rows === null) {
    body = el("p", { class: "v6-panel__note", text: packs.loading ? "Loading series packs..." : "No pack data loaded yet." });
  } else if (!rows.length) {
    body = el("p", { class: "v6-panel__empty", text: "No multi-file TorBox packs have been detected yet." });
  } else if (!needsAttention.length) {
    body = el("p", { class: "v6-panel__empty", text: `All ${numberLabel(rows.length)} detected packs are already grouped.` });
  } else {
    const field = (label, control) => el("label", { class: "v6-field" },
      el("span", { class: "v6-field__label", text: label }),
      control
    );
    const list = needsAttention.map((pack) => {
      const lockedFiles = Number(pack.classification_locked_files || 0);
      const manualFiles = Number(pack.manual_title_files || 0);
      const mode = el("select", { class: "v6-input", "aria-label": `Pack mode for ${pack.parent_name || pack.pack_key}` },
        ...[["auto", "Automatic"], ["sequential", "Sequential"], ["manual", "Manual"], ["off", "Off"]].map(([value, label]) =>
          el("option", { value, text: label, selected: value === (pack.mode || "auto") })
        )
      );
      const start = el("input", {
        class: "v6-input", type: "number", min: "1", value: String(pack.episode_start || 1),
        "aria-label": `Pack episode start for ${pack.parent_name || pack.pack_key}`,
      });
      const title = el("input", {
        class: "v6-input", type: "text", value: pack.series_title || "",
        "aria-label": `Pack series title for ${pack.parent_name || pack.pack_key}`,
      });
      const override = el("input", {
        type: "checkbox",
        "aria-label": `Override lock for ${pack.parent_name || pack.pack_key}`,
        disabled: manualFiles > 0,
      });
      const badges = el("span", { class: "v6-inline" },
        lockedFiles
          ? el("span", { class: "v6-tag v6-tag--warn", text: `LOCKED · ${numberLabel(lockedFiles)}` })
          : el("span", { class: "v6-tag v6-tag--ok", text: "UNLOCKED" }),
        manualFiles
          ? el("span", { class: "v6-tag v6-tag--failed", text: `MANUAL TITLE · ${numberLabel(manualFiles)}` })
          : null,
        pack.overridden ? el("span", { class: "v6-tag", text: "OVERRIDE ACTIVE" }) : null
      );
      const save = el("button", {
        class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Save pack",
        onclick: (event) => runAsyncAction(event.currentTarget, async () => {
          if (manualFiles > 0) {
            toast("Manually edited titles protect this pack. Resolve them in Series Manage first.");
            return;
          }
          if (lockedFiles > 0 && !override.checked) {
            toast("Enable Override lock to unlock and regroup this pack.");
            return;
          }
          if (override.checked && lockedFiles > 0) {
            const confirmed = await confirmDialog({
              title: "Override pack lock",
              message: `Unlock ${numberLabel(lockedFiles)} classification-locked file(s) in "${pack.parent_name || pack.pack_key}" and regroup this pack? Manually edited titles stay protected.`,
              confirmLabel: "Override lock",
            });
            if (!confirmed) return;
          }
          const res = await api("/api/packs/update", jsonBody({
            kind: pack.kind,
            item_id: pack.item_id,
            pack_key: pack.pack_key,
            mode: mode.value,
            series_title: title.value.trim(),
            episode_start: Number(start.value) || 1,
            force: Boolean(override.checked),
          }));
          toast(res.message || "Pack updated");
          await loadPackReview(ctx, true);
        }, { busyText: "Updating..." }).catch((error) => toast(error.message)),
      });
      const syncSave = () => {
        save.disabled = manualFiles > 0 || (lockedFiles > 0 && !override.checked);
        save.title = manualFiles > 0
          ? "Manually edited titles protect this pack."
          : (lockedFiles > 0 && !override.checked ? "Enable Override lock to regroup this pack." : "");
      };
      override.addEventListener("change", syncSave);
      syncSave();
      const reset = pack.overridden ? el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Reset override",
        onclick: (event) => runAsyncAction(event.currentTarget, async () => {
          const res = await api("/api/packs/reset", jsonBody({
            kind: pack.kind, item_id: pack.item_id, pack_key: pack.pack_key,
          }));
          toast(res.message || "Pack override removed");
          await loadPackReview(ctx, true);
        }, { busyText: "Resetting..." }).catch((error) => toast(error.message)),
      }) : null;
      return el("details", { class: "v6-pack-review__row" },
        el("summary", null,
          el("strong", { text: pack.parent_name || pack.pack_key || "Pack" }),
          el("span", {
            class: "v6-panel__note",
            text: `${numberLabel(pack.video_files || 0)} files · ${pack.decision || "unknown"}${pack.reason ? ` · ${PACK_REASON_LABELS[pack.reason] || pack.reason}` : ""}`,
          }),
          badges
        ),
        el("div", { class: "v6-pack-review__body" },
          el("p", { class: "v6-panel__note", text: "Saving re-consolidates the affected rows. Override lock clears classification locks for locked file(s) in this pack; manually edited titles remain protected." }),
          el("div", { class: "v6-curate" },
            field("Mode", mode),
            field("Episode start", start),
            field("Series title", title)
          ),
          lockedFiles > 0 ? el("label", { class: "v6-toggle-row" },
            override,
            el("span", { text: `Override lock (unlock ${numberLabel(lockedFiles)} classification lock${lockedFiles === 1 ? "" : "s"} for this pack)` })
          ) : null,
          manualFiles > 0 ? el("p", {
            class: "v6-panel__note",
            text: `${numberLabel(manualFiles)} manually edited title${manualFiles === 1 ? "" : "s"} remain protected; resolve them in Series Manage.`,
          }) : null,
          el("div", { class: "v6-inline" }, save, reset)
        )
      );
    });
    body = el("div", null,
      el("p", {
        class: "v6-panel__note",
        text: `${numberLabel(rows.length)} packs · ${numberLabel(grouped)} grouped · ${numberLabel(needsAttention.length)} need attention · ${numberLabel(lockedPacks)} locked. Expand a pack to review numbering and lock status.`,
      }),
      el("div", { class: "v6-pack-review" }, ...list)
    );
  }
  return panel("Series packs", [refresh], body, rows.length ? `${numberLabel(rows.length)} packs` : "");
}

function openLibrarySearch(ctx, keyword) {
  const { state, recordSearch, showView } = ctx;
  state.q = String(keyword || "").trim();
  state.cat = "all";
  recordSearch(state.q, "library");
  const input = document.getElementById("v6-search-input");
  if (input) input.value = state.q;
  showView("library");
}

function promoAdsPanel(ctx) {
  const { state, el, row, panel, api, jsonBody, render, toast, confirmDialog, runAsyncAction, numberLabel, formatBytes, refreshBootstrap } = ctx;
  const intel = state.intelligence;
  const items = Array.isArray(intel.promoAds) ? intel.promoAds : [];
  if (!(intel.promoSelection instanceof Set)) intel.promoSelection = new Set();
  const validIds = new Set(items.map((x) => Number(x.id)));
  for (const id of Array.from(intel.promoSelection)) {
    if (!validIds.has(id)) intel.promoSelection.delete(id);
  }

  const deleteIds = async (ids, label) => {
    if (!ids.length) return;
    if (!await confirmDialog({
      title: "Delete promo/ad files",
      message: `Delete ${numberLabel(ids.length)} ${ids.length === 1 ? "promo/ad file" : "promo/ad files"} (${label}) from its source? Multi-file TorBox packs with main videos are kept on TorBox and removed from the hub.`,
      confirmLabel: "Delete files",
    })) return;
    const res = await api("/api/intelligence/promo-ads/delete", jsonBody({ candidate_ids: ids }));
    intel.promoAds = Array.isArray(res.items) ? res.items : [];
    intel.promoBytes = Number(res.total_bytes || 0);
    const failures = (Array.isArray(res.results) ? res.results : []).filter((r) => !r.ok);
    const failedIds = new Set(failures.map((r) => Number(r.candidate_id)));
    for (const id of ids) {
      if (!failedIds.has(Number(id))) intel.promoSelection.delete(id);
    }
    if (res.failed) {
      const reason = failures[0] && (failures[0].error || failures[0].note);
      toast(reason ? `${numberLabel(res.deleted)} deleted, ${numberLabel(res.failed)} kept: ${reason}` : `${numberLabel(res.deleted)} deleted, ${numberLabel(res.failed)} could not be deleted.`, "error");
    } else {
      toast(`${numberLabel(res.deleted)} promo/ad file(s) deleted.`, "ok");
    }
    render();
  };

  const scanBtn = el("button", {
    class: "v6-btn v6-btn--sm",
    type: "button",
    text: "Scan catalog",
    onclick: (e) => runAsyncAction(e.currentTarget, async () => {
      const res = await runMonitoredTask("/api/intelligence/promo-ads/scan", {});
      if (res && (res.status === "failed" || res.status === "cancelled")) {
        throw new Error(res.error || res.message || "Promo/ad scan did not finish.");
      }
      intel.promoAds = Array.isArray(res.items) ? res.items : [];
      intel.promoBytes = Number(res.total_bytes || 0);
      if (res.moved > 0 && typeof refreshBootstrap === "function") await refreshBootstrap(false);
      toast(res.moved ? `Moved ${numberLabel(res.moved)} promo/ad item(s) out of Catalog.` : "No new promo/ad videos found in Catalog.");
      render();
    }, { busyText: "Scanning..." }).catch((err) => toast(err.message)),
  });

  if (!items.length) {
    return panel(
      "Promo & ad videos",
      [scanBtn],
      el("p", { class: "v6-panel__empty", text: "No bundled promo or ad videos queued. Scan catalog or sync to detect them automatically." }),
      "0 detected"
    );
  }

  const allSelected = items.length > 0 && intel.promoSelection.size === items.length;
  const toolbar = el("div", { class: "v6-inline", style: "margin-bottom:10px" },
    el("button", {
      class: "v6-btn v6-btn--sm",
      type: "button",
      text: allSelected ? "Clear selection" : "Select all",
      onclick: () => {
        if (allSelected) intel.promoSelection.clear();
        else items.forEach((x) => intel.promoSelection.add(Number(x.id)));
        render();
      },
    }),
    el("button", {
      class: "v6-btn v6-btn--sm v6-btn--danger",
      type: "button",
      text: `Delete selected (${numberLabel(intel.promoSelection.size)})`,
      disabled: intel.promoSelection.size === 0,
      onclick: (e) => runAsyncAction(e.currentTarget, () => deleteIds(Array.from(intel.promoSelection), "selected"), { busyText: "Deleting..." }).catch((err) => toast(err.message)),
    })
  );

  const list = el("div", { class: "v6-rowlist" }, ...items.map((item) => {
    const cid = Number(item.id);
    const check = el("input", {
      type: "checkbox",
      checked: intel.promoSelection.has(cid),
      "aria-label": `Select ${item.file_name || "promo file"}`,
      onchange: (e) => {
        if (e.currentTarget.checked) intel.promoSelection.add(cid);
        else intel.promoSelection.delete(cid);
        render();
      },
    });
    const sourceLabel = item.source_type === "local" ? "Local" : "TorBox";
    const sub = [sourceLabel, formatBytes(item.file_size), item.reason, item.parent_name ? `Pack: ${item.parent_name}` : ""].filter(Boolean).join(" · ");
    const r = row(
      item.file_name || "promo.mp4",
      sub,
      el("button", {
        class: "v6-btn v6-btn--sm v6-btn--danger",
        type: "button",
        text: "Delete",
        onclick: (e) => runAsyncAction(e.currentTarget, () => deleteIds([cid], item.file_name || "1 item"), { busyText: "Deleting..." }).catch((err) => toast(err.message)),
      })
    );
    r.prepend(check);
    return r;
  }));

  return panel(
    "Promo & ad videos",
    [scanBtn],
    el("div", null, toolbar, list),
    `${numberLabel(items.length)} · ${formatBytes(intel.promoBytes || 0)}`
  );
}

function commandPanel(ctx) {
  const { state, el, panel, numberLabel, goLibrary, runTask } = ctx;
  const stats = state.stats || null;
  const count = (key) => (stats ? numberLabel(Number(stats[key] || 0)) : "—");
  const uncategorized = Number((stats || {}).uncategorized_count || 0);
  const missingMetadata = stats
    ? Number(libraryMissingCount(stats, "missing_metadata_count", Number(stats.total || 0), Number(stats.has_metadata_count || 0)))
    : null;
  const metadataProvenance = stats
    ? libraryGapProvenance(stats, "metadata", missingMetadata)
    : null;
  const metadataNote = stats
    ? metadataProvenance
      ? `Breakdown · ${libraryGapProvenanceText(metadataProvenance, numberLabel)}`
      : "Provider-actionable split unavailable; total may include source-only or unclassified items."
    : "Statistics are not available yet.";
  const taskRunning = Boolean(state.task && state.task.running);
  const openUncategorized = () => {
    state.q = "";
    const input = document.getElementById("v6-search-input");
    if (input) input.value = "";
    goLibrary({
      cat: "uncategorized",
      filters: {
        scope: "all", source: "all", quality: "all", watched: "all",
        sub: "all", meta: "all", poster: "all", review: "all", subq: "all",
        genre: "", director: "", cast: "",
      },
    });
  };
  const statCell = (value, label, note) => el("div", { class: "tmh-command__stat" },
    el("strong", { text: value }),
    el("span", { text: label }),
    el("small", { text: note })
  );
  const step = (number, title, description, actionLabel, kind, variant) => el("div", { class: "tmh-command__step" },
    el("div", { class: "tmh-command__step-head" },
      el("span", { class: "tmh-command__step-num", "aria-hidden": "true", text: String(number) }),
      el("strong", { text: title })
    ),
    el("p", { text: description }),
    el("button", {
      class: "v6-btn v6-btn--sm " + variant,
      type: "button",
      text: actionLabel,
      disabled: taskRunning,
      title: taskRunning ? "Wait for the current task to finish" : null,
      onclick: () => runTask(kind),
    })
  );
  const viewButton = el("button", {
    class: "v6-btn v6-btn--sm",
    type: "button",
    text: "View uncategorized",
    disabled: Boolean(stats) && uncategorized === 0,
    title: stats && uncategorized === 0 ? "No uncategorized videos" : "Open Library filtered to uncategorized videos",
    onclick: openUncategorized,
  });
  return panel(
    "Command",
    [viewButton],
    el("div", { class: "tmh-command" },
      el("p", { class: "v6-panel__note", text: "Uncategorized videos are skipped by Re-Enrich Pending. Reclassify them first, then enrich metadata for the classified items." }),
      el("div", { class: "tmh-command__stats" },
        statCell(count("uncategorized_count"), "Uncategorized videos", "skipped by Re-Enrich Pending"),
        statCell(count("needs_reclassify_count"), "Need reclassification", "pending or older classifier"),
        statCell(count("classification_needs_review_count"), "Needs review", "low-confidence suggestions"),
        statCell(stats ? numberLabel(missingMetadata) : "—", "Missing metadata", metadataNote)
      ),
      el("div", { class: "tmh-command__steps" },
        step(1, "Reclassify Pending", "Runs Naming & Classification locally — no providers. It re-checks uncategorized, pending and outdated rows; manual titles, locks and covers stay unchanged.", "Reclassify Pending", "classify", "tmh-action-primary"),
        step(2, "Re-Enrich Pending", "Runs Enrich Metadata for classified items only. Uncategorized and needs-review rows stay skipped, so finish step 1 first.", "Re-Enrich Pending", "enrich", "tmh-action-secondary"),
        step(3, "Re-enrich Gradually", "Retries rate-limited metadata lookups in small paced batches with cooldown-aware waits, so ThePornDB limits are respected. Safe to stop anytime; already-saved results stay.", "Re-enrich Gradually", "gradualEnrich", "tmh-action-secondary")
      )
    ),
    stats ? `${numberLabel(uncategorized)} uncategorized` : ""
  );
}

export function renderIntelligenceView(host, ctx) {
  const {
    state, el, row, panel, pill, emptyState, api, confirmDialog, toast,
    numberLabel, openMediaDetail, discoveryDateLabel, discoveryRemovalReason, runAsyncAction, runTask,
    loadTasteProfile, goLibrary,
    dashWrap, dashHead, dashGrid, dashCol, miniStats, miniStat,
  } = ctx;
  const intel = state.intelligence;
  if (!intel.data && !intel.loading) { loadIntelligenceView(ctx, false); return; }
  const data = intel.data || {};

  // The taste profile is independent of Library Intelligence; share the Home
  // cache and only fetch when this is the first panel visit.
  const taste = state.taste || {};
  if (!taste.loaded && !taste.loading && typeof loadTasteProfile === "function") {
    loadTasteProfile();
  }

  if (intel.loading && !intel.data) {
    host.append(el("p", { class: "v6-panel__empty v6-inline", role: "status", "aria-live": "polite" },
      el("span", { class: "v6-spinner", "aria-hidden": "true" }),
      el("span", { text: "Loading library intelligence..." })));
    return;
  }
  if (intel.error) {
    host.append(emptyState("Library Intelligence could not load", intel.error));
    return;
  }

  const tags = (data.tags || []).slice(0, 80);
  const clampTags = tags.length > 12;
  const tagChips = el("div", {
    class: clampTags ? "v6-chips v6-chips--clamp" : "v6-chips",
    id: "intel-tag-chips",
  });
  tags.forEach((entry) => tagChips.append(el("button", {
    class: "v6-chip", type: "button", title: `Show ${numberLabel(entry.count)} videos tagged ${entry.tag}`,
    onclick: () => openLibrarySearch(ctx, entry.tag),
  }, `${entry.tag} (${numberLabel(entry.count)})`)));

  // The tag wall is the densest block on Intelligence. It stays clamped on
  // every viewport so the deletion report leads the page, and an explicit
  // expand control keeps every tag one tap away instead of hiding them behind
  // a silent sideways scroll.
  const tagPanelBody = el("div", { class: "v6-chips-wrap" }, tagChips);
  if (clampTags) {
    const expandLabel = `Show all tags (${numberLabel(tags.length)})`;
    const tagExpand = el("button", {
      class: "v6-chip v6-chip--more",
      type: "button",
      "aria-controls": "intel-tag-chips",
      "aria-expanded": "false",
      text: expandLabel,
    });
    tagExpand.addEventListener("click", () => {
      const expanded = tagChips.classList.toggle("is-expanded");
      tagExpand.setAttribute("aria-expanded", String(expanded));
      tagExpand.textContent = expanded ? "Show fewer tags" : expandLabel;
      if (!expanded) tagExpand.scrollIntoView({ block: "nearest" });
    });
    tagPanelBody.append(tagExpand);
  }

  const searches = (data.searches || []).slice(0, 25);
  const searchRows = searches.map((entry, index) => {
    const node = row(
      `${index + 1}. ${entry.keyword}`,
      `${numberLabel(entry.search_count || 1)} searches · last from ${entry.last_source || "library"}`,
      pill(entry.search_count || 1)
    );
    node.tabIndex = 0;
    node.setAttribute("role", "button");
    node.setAttribute("aria-label", `Repeat search ${entry.keyword}`);
    node.style.cursor = "pointer";
    node.addEventListener("click", () => openLibrarySearch(ctx, entry.keyword));
    node.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      openLibrarySearch(ctx, entry.keyword);
    });
    return node;
  });

  const related = (data.related || []).slice(0, 20);
  const relatedRows = related.map((entry) => row(
    `${entry.title || entry.series_title || "Untitled"}${entry.year ? ` (${entry.year})` : ""}`,
    entry.shared_tag ? `Shared tag: ${entry.shared_tag}` : (entry.genres || []).slice(0, 3).join(" · "),
    el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Open",
      onclick: () => {
        const item = state.items.find((x) => Number(x.id) === Number(entry.id));
        if (item) openMediaDetail(item);
        else openLibrarySearch(ctx, entry.title || "");
      },
    })
  ));

  const deletionData = intel.deletions || {};
  const deleteTotals = deletionData.totals || {};
  const tombstoneStats = deletionData.tombstones || {};
  const periodDays = deletionData.window_days || 7;
  const recentDeletions = (deletionData.recent || []).slice(0, 20);
  const tombstoneFailures = (deletionData.tombstone_failures || []).slice(0, 10);
  const storageLabel = (value) => (value === "local" ? "Local Disk" : value === "cloud" ? "TorBox Cloud" : "Unknown source");
  const deletionRows = recentDeletions.map((entry) => {
    const status = ["deleted", "skipped", "failed"].includes(entry.status) ? entry.status : "failed";
    const detail = [
      storageLabel(entry.source_type),
      discoveryDateLabel(entry.created_at),
      entry.playlist_id ? `Playlist #${entry.playlist_id}` : "",
      entry.error || "",
    ].filter(Boolean).join(" · ");
    return row(
      entry.title || entry.file_name || `Media #${entry.media_id || "?"}`,
      detail,
      pill(status)
    );
  });
  const sourceRows = (deletionData.by_source || []).map((entry) => row(
    storageLabel(entry.source),
    `${numberLabel(entry.deleted)} deleted · ${numberLabel(entry.skipped)} skipped · ${numberLabel(entry.failed)} failed`,
    el("span", { class: "v6-row__sub", text: numberLabel(entry.total) })
  ));
  const failureRows = tombstoneFailures.map((entry) => row(
    entry.title || entry.file_name || `Media #${entry.media_id || "?"}`,
    `${discoveryDateLabel(entry.created_at)} · ${entry.error || "Tombstone not saved"}`,
    el("span", { class: "v6-pill v6-pill--failed", text: "TOMBSTONE" })
  ));
  const tombstoneRecent = (deletionData.tombstone_recent || []).slice(0, 10);
  const tombstoneRows = tombstoneRecent.map((entry) => row(
    entry.title || entry.file_name || "Untitled",
    [
      storageLabel(entry.source_type),
      discoveryRemovalReason(entry.delete_reason),
      discoveryDateLabel(entry.deleted_at),
    ].filter(Boolean).join(" · "),
    el("span", { class: "v6-pill v6-pill--deleted", text: "HISTORY" })
  ));

  const deletionPanel = panel("Deletion report", [], el("div", null,
    miniStats(
      miniStat(numberLabel(deleteTotals.deleted), "Files deleted", "this period"),
      miniStat(numberLabel(deleteTotals.skipped), "Skipped", "storage not selected"),
      miniStat(numberLabel(deleteTotals.failed), "Failed", "delete incomplete")
    ),
    el("p", { class: "v6-panel__note", style: "margin:10px 0 0", text: `${numberLabel(deleteTotals.tombstone_failed)} tombstones failed · ${numberLabel(tombstoneStats.total)} tombstones stored` }),
    sourceRows.length
      ? el("div", { class: "v6-rowlist", style: "margin-top:8px" }, ...sourceRows)
      : el("p", { class: "v6-panel__empty", text: intel.deletionsError || "No media deletion activity in this period." })
  ), `${numberLabel(deleteTotals.total)} actions`);

  // Full taste profile: the Home strip keeps five entries per group, this
  // panel shows the whole top ten with proportional bars and the rating mix.
  const tasteProfile = taste.profile || null;
  const showGenre = (entry) => tasteLibraryLink(goLibrary, "genre", entry);
  const showCategory = (entry) => tasteLibraryLink(goLibrary, "category", entry);
  const showDirector = (entry) => tasteLibraryLink(goLibrary, "director", entry);
  const showCast = (entry) => tasteLibraryLink(goLibrary, "cast", entry);
  const tasteBasis = (tasteProfile && tasteProfile.basis) || {};
  const tasteHasBasis = Number(tasteBasis.titles || 0) > 0;
  const tasteGroups = tasteProfile ? [
    tasteBarsNode(ctx, "Rating mix", tasteProfile.rating_bands, {
      getName: (entry) => entry.label,
    }),
    tasteBarsNode(ctx, "Top genres", tasteProfile.top_genres, {
      getName: (entry) => entry.name,
      onSelect: showGenre,
    }),
    tasteBarsNode(ctx, "Top directors", tasteProfile.top_directors, {
      getName: (entry) => entry.name,
      onSelect: showDirector,
    }),
    tasteChipsNode(ctx, "Top cast", tasteProfile.top_cast, {
      getName: (entry) => entry.name,
      onSelect: showCast,
      limit: 10,
    }),
    tasteChipsNode(ctx, "Favorite categories", tasteProfile.favorite_categories, {
      getName: (entry) => entry.label || entry.id,
      onSelect: showCategory,
      limit: 10,
    }),
  ].filter(Boolean) : [];
  const tasteBody = taste.error
    ? el("p", { class: "v6-panel__note", text: `Taste profile could not load: ${taste.error}` })
    : !tasteProfile
      ? el("p", { class: "v6-panel__empty", text: "Loading taste profile..." })
      : el("div", { class: "v6-taste__body" },
          String(tasteProfile.summary || "").trim()
            ? el("p", { class: "v6-taste__summary", text: String(tasteProfile.summary).trim() })
            : null,
          tasteHasBasis ? tasteFactsNode(ctx, tasteProfile) : null,
          tasteGroups.length ? el("div", { class: "v6-taste__groups" }, ...tasteGroups) : null
        );
  const tasteActions = taste.error
    ? [tasteActionButton(ctx, "Try again", "Loading...")]
    : tasteHasBasis
      ? [tasteActionButton(ctx, "Refresh taste", "Refreshing...")]
      : [];
  const tastePanel = panel(
    "Your taste",
    tasteActions,
    tasteBody,
    tasteHasBasis ? `${numberLabel(tasteBasis.titles)} titles` : ""
  );

  const insightRow = (symbol, title, description, action, onclick) => el("div", {class:"tmh-insight-row"},
    el("span", {class:"tmh-dashboard-icon", "aria-hidden":"true", text:symbol}),
    el("div", {class:"tmh-insight-copy"}, el("strong", {text:title}), el("small", {text:description})),
    el("button", {class:"v6-btn v6-btn--sm tmh-action-secondary", type:"button", text:action, onclick}));
  const layout = dashWrap(
    dashHead(
      "Intelligence",
      "Useful signals and safe tools for your library.",
      [
        el("button", { class: "v6-btn v6-btn--sm tmh-action-secondary", type: "button", text: "Refresh", disabled: intel.loading, onclick: async (e) => {
          await runAsyncAction(e.currentTarget, () => loadIntelligenceView(ctx, true), { busyText: "Loading..." });
        } }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Clear history",
          disabled: !(data.searches || []).length,
           onclick: async (e) => {
            if (!await confirmDialog({
              title: "Clear search history",
              message: "Clear all search history?",
              confirmLabel: "Clear history",
            })) return;
             try {
               await runAsyncAction(e.currentTarget, async () => {
                 await api("/api/library-intelligence/searches", { method: "DELETE" });
                 await loadIntelligenceView(ctx, true);
                 toast("Search history cleared");
               }, { busyText: "Deleting..." });
             } catch (err) { toast(err.message); }
          },
        }),
      ]
    ),
    commandPanel(ctx),
    miniStats(
      miniStat(state.stats ? numberLabel(state.stats.classification_needs_review_count || 0) : "—", "Needs review", "classification suggestions"),
      miniStat(state.stats && Number(state.stats.total) ? `${Math.round(100 * Number(state.stats.has_metadata_count || 0) / Number(state.stats.total))}%` : "—", "Metadata coverage", "of library videos"),
      miniStat(state.stats && Number(state.stats.total) ? `${Math.round(100 * Number(state.stats.has_subtitle_count || 0) / Number(state.stats.total))}%` : "—", "Subtitles available", "of library videos"),
      miniStat(numberLabel(deleteTotals.total), "Recent activity", `deletion actions in ${numberLabel(periodDays)} days`)
    ),
    dashGrid(
      dashCol(
        panel("Library insights", [], el("div", { class: "v6-rowlist tmh-insights" },
          el("p", {class:"v6-panel__note", text:"Start with the items that need attention"}),
          insightRow("✧", "Review classifications", state.stats ? `${numberLabel(state.stats.classification_needs_review_count || 0)} classification suggestions` : "Statistics are not available yet", "Review", () => ctx.showView("stats")),
          insightRow("⊞", "Complete missing covers", state.stats ? `${numberLabel(state.stats.missing_poster_count ?? Math.max(0, Number(state.stats.total || 0) - Number(state.stats.has_poster_count || 0)))} videos without a cover` : "Statistics are not available yet", "Explore", () => ctx.showView("library")),
          insightRow("⌁", "Find subtitles", "Search after enriching metadata", "Open tasks", () => ctx.showView("downloads")),
          row("Keywords", `${numberLabel(searches.length)} recent searches`)
        )),
        deletionPanel,
        panel("Recent deletions", [], recentDeletions.length
          ? el("div", { class: "v6-rowlist" }, ...deletionRows)
          : el("p", { class: "v6-panel__empty", text: intel.deletionsError || "History fills in after you delete files." }), `${numberLabel(recentDeletions.length)} recent`),
        tastePanel
      ),
      dashCol(
        promoAdsPanel(ctx),
        maintenancePanel(ctx),
        packReviewPanel(ctx),
        panel("Tombstone failures", [], tombstoneFailures.length
          ? el("div", { class: "v6-rowlist" }, ...failureRows)
          : el("p", { class: "v6-panel__empty", text: intel.deletionsError || "No tombstone failures." }), `${numberLabel(tombstoneFailures.length)} recent`),
        panel("Recent tombstone history", [], tombstoneRows.length
          ? el("div", { class: "v6-rowlist" }, ...tombstoneRows)
          : el("p", { class: "v6-panel__empty", text: "No tombstone history yet." }), `${numberLabel(tombstoneStats.total)} stored`),
        panel("Related in Library", [], relatedRows.length
          ? el("div", { class: "v6-rowlist" }, ...relatedRows)
          : el("p", { class: "v6-panel__empty", text: "No related recommendations yet." }), `${numberLabel(related.length)} items`)
      ),
      dashCol(
        panel("Top searches", [], searchRows.length
          ? el("div", { class: "v6-rowlist" }, ...searchRows)
          : el("p", { class: "v6-panel__empty", text: "History fills in as you search from Library, Discovery, or Roxxy." }), `${numberLabel(searches.length)} keywords`),
        panel("Genre tags", [], tagChips.childElementCount
          ? tagPanelBody
          : el("p", { class: "v6-panel__empty", text: "No genre tags in the library metadata yet." }), `${numberLabel(tags.length)} tags`)
      )
    )
  );
  const metricCards = layout.querySelectorAll(":scope > .v6-mini-stats .v6-mini-stat");
  const countTotal = Number((state.stats || {}).total) || 0;
  if (countTotal > 0 && metricCards.length >= 3) {
    [Number(state.stats.has_metadata_count || 0), Number(state.stats.has_subtitle_count || 0)].forEach((value, index) => {
      metricCards[index + 1].append(el("progress", {class: "tmh-metric-progress", max: String(countTotal), value: String(Math.max(0, Math.min(countTotal, value))), "aria-label": index === 0 ? "Metadata coverage" : "Subtitles available"}));
    });
  }
  const grid = layout.querySelector(".v6-dash__grid");
  const columns = grid && grid.querySelectorAll(":scope > .v6-dash__col");
  if (columns && columns.length >= 2) {
    const insights = columns[0].firstElementChild;
    const maintenance = columns[1].firstElementChild;
    if (insights && maintenance) {
      layout.insertBefore(el("div", {class:"tmh-intel-feature"}, insights, maintenance), grid);
      const history = panel("Recent activity", [el("button", {class:"tmh-text-action", type:"button", text:"View history", onclick: () => grid.scrollIntoView({behavior:"smooth"})})],
        el("div", null, el("p", {class:"v6-panel__note", text:"Recent library deletion activity"}),
          recentDeletions.length ? el("div", {class:"v6-rowlist"}, ...recentDeletions.slice(0, 3).map(entry => row(entry.title || entry.file_name || "Untitled", discoveryDateLabel(entry.created_at), pill(entry.status || "failed")))) : el("p", {class:"v6-panel__empty", text:intel.deletionsError || "No recent activity available."})));
      layout.insertBefore(history, grid);
    }
  }
  host.append(layout);
}
