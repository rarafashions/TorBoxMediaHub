/* Prepared Library classification controls. The host supplies selection,
   transport and confirmation; no request is made until a user acts. */

const MAX_BATCH = 500;
const CATEGORIES = [
  ["general_movie", "General Movie"], ["tv_show", "TV Show"],
  ["anime", "Anime"], ["donghua", "Donghua"], ["indo_movie", "Indo Movie"],
  ["jav", "JAV"], ["english_adult", "English Adult"], ["indo", "Indo"],
];

function validIds(values) {
  return [...new Set((Array.isArray(values) ? values : [])
    .map(Number).filter((id) => Number.isSafeInteger(id) && id > 0))];
}

/** Build standalone tools; the host owns mounting and preserving selection. */
export function createClassificationTools({ el, api, jsonBody, confirmDialog, selectedIds, onUpdated, beforeWrite, afterWrite, onResult }) {
  if (![el, api, jsonBody, confirmDialog, selectedIds].every((value) => typeof value === "function")) {
    throw new TypeError("Classification tools require UI, transport, confirmation and selection callbacks.");
  }
  let busy = false;
  let disposed = false;
  let rules = [];
  const status = el("div", { class: "v6-panel__note", role: "status", "aria-live": "polite" });
  const rulesHost = el("div", { class: "v6-classification-rules" });
  const previewHost = el("div", { class: "v6-classification-preview" });
  const category = el("select", { class: "v6-input", "aria-label": "Classification category" },
    el("option", { value: "", text: "Choose a category" }),
    ...CATEGORIES.map(([value, text]) => el("option", { value, text }))
  );
  const learn = el("input", { type: "checkbox", checked: true, "aria-label": "Learn from this classification" });
  const lock = el("input", { type: "checkbox", checked: true, "aria-label": "Lock classification" });
  const apply = el("button", { class: "v6-btn v6-btn--primary", type: "button", text: "Classify selected" });
  const load = el("button", { class: "v6-btn", type: "button", text: "Load learned rules" });
  const sync = el("button", { class: "v6-btn", type: "button", text: "Learn from manual classifications" });
  const preview = el("button", { class: "v6-btn", type: "button", text: "Preview suggested classifications" });
  const controls = [category, learn, lock, apply, load, sync, preview];
  function setBusy(value) {
    busy = value;
    controls.forEach((node) => { node.disabled = value; });
    rulesHost.querySelectorAll("button").forEach((node) => { node.disabled = value; });
  }
  function report(message) { if (!disposed) status.textContent = message; else if (typeof onResult === "function") onResult(message); }
  function drawRules() {
    if (disposed) return;
    rulesHost.replaceChildren();
    if (!rules.length) {
      rulesHost.append(el("p", { class: "v6-panel__note", text: "No learned rules found." }));
      return;
    }
    const list = el("ul", { class: "v6-classification-rules__list" });
    rules.forEach((rule) => {
      const id = Number(rule.id);
      const label = `${String(rule.rule_type || "Rule")}: ${String(rule.pattern || "")} → ${String(rule.category || "")} · used ${Number(rule.hit_count) || 0} time(s)`;
      const remove = el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Delete rule", "aria-label": `Delete rule ${String(rule.pattern || id)}` });
      remove.addEventListener("click", async () => {
        if (busy || !Number.isSafeInteger(id) || id <= 0) return;
        setBusy(true);
        try {
          if (!await confirmDialog({ title: "Delete learned rule?", message: `Delete ${String(rule.pattern || "this rule")}? Existing classifications stay unchanged.`, confirmLabel: "Delete rule" }) || disposed) return;
          if (typeof beforeWrite === "function") await beforeWrite();
          const response = await api(`/api/classification/learned-rules/${id}`, { method: "DELETE" });
          if (!response || response.ok === false) throw new Error("Rule deletion was not confirmed.");
          rules = rules.filter((item) => Number(item.id) !== id);
          drawRules();
          report("Rule deleted. Existing classifications were not changed.");
        } catch (error) { report(error && error.classificationBusy ? "Another Library task or classification is running. Wait for it to finish." : "Could not confirm rule deletion. Refresh the list before retrying."); }
        finally { if (typeof afterWrite === "function") afterWrite(); setBusy(false); }
      });
      list.append(el("li", {}, el("span", { text: label }), " ", remove));
    });
    rulesHost.append(list);
  }
  load.addEventListener("click", async () => {
    if (busy) return;
    setBusy(true); report("Loading learned rules...");
    try {
      const response = await api("/api/classification/learned-rules");
      if (!response || response.ok === false || !Array.isArray(response.rules)) throw new Error("Invalid rules response");
      rules = response.rules; drawRules();
      report(`${rules.length} learned rule(s) loaded (maximum 500).`);
    } catch (_) { report("Could not load learned rules. Please try again."); }
    finally { setBusy(false); }
  });
  sync.addEventListener("click", async () => {
    if (busy) return;
    setBusy(true);
    let confirmed = false;
    try {
      confirmed = await confirmDialog({
        title: "Learn from manual classifications?",
        message: "Add missing learned rules from every manually classified item. Existing categories, locks and history are not changed.",
        confirmLabel: "Sync rules",
        danger: false,
      });
    } catch (_) { report("Could not open confirmation. Learned rules were not changed."); }
    if (!confirmed || disposed) { setBusy(false); return; }
    try {
      report("Learning from manual classifications...");
      if (typeof beforeWrite === "function") await beforeWrite();
      const response = await api("/api/classification/learned-rules/sync", jsonBody({}));
      if (!response || response.ok === false) throw new Error("Invalid sync response");
      const summary = `Scanned ${Number(response.scanned) || 0} manually classified item(s); added ${Number(response.rules_added) || 0}, updated ${Number(response.rules_updated) || 0}, unchanged ${Number(response.rules_unchanged) || 0} rule(s).`;
      report(summary);
      const loaded = await api("/api/classification/learned-rules");
      if (loaded && Array.isArray(loaded.rules)) { rules = loaded.rules; drawRules(); }
    } catch (error) {
      report(error && error.classificationBusy ? "Another Library task or classification is running. Wait for it to finish." : "Could not learn from manual classifications. No media classifications were changed.");
    } finally {
      if (typeof afterWrite === "function") afterWrite();
      setBusy(false);
    }
  });
  preview.addEventListener("click", async () => {
    if (busy) return;
    setBusy(true); report("Preparing a read-only preview...");
    try {
      const response = await api("/api/classification/learned-rules/preview", jsonBody({ limit: 200 }));
      if (!response || response.ok === false || !Array.isArray(response.matches)) throw new Error("Invalid preview response");
      previewHost.replaceChildren(el("p", { class: "v6-panel__note", text: `Scanned ${Number(response.scanned) || 0} (maximum 200); ${response.matches.length} suggestion(s). No classifications were changed.` }));
      const list = el("ul", {});
      response.matches.forEach((item) => list.append(el("li", { text: `${String(item.title || item.file_name || "Untitled")} · ${String(item.current_category || "uncategorized")} → ${String(item.proposed_category || "unknown")} · ${String(item.matched_rule || "")}` })));
      previewHost.append(list); report("Preview ready. Review each item before making changes.");
    } catch (_) { report("Could not prepare the preview. No classifications were changed."); }
    finally { setBusy(false); }
  });
  apply.addEventListener("click", async () => {
    if (busy) return;
    const ids = validIds(selectedIds());
    const chosen = category.value;
    if (!ids.length) { report("Select at least one Library item."); return; }
    if (!CATEGORIES.some(([value]) => value === chosen)) { report("Choose a classification category."); return; }
    const learning = Boolean(learn.checked), locking = Boolean(lock.checked);
    setBusy(true);
    let confirmed = false;
    try {
      confirmed = await confirmDialog({ title: "Classify selected items?", message: `${ids.length} item(s) will be classified as ${CATEGORIES.find(([value]) => value === chosen)[1]}. Locked items will be skipped. Learning is ${learning ? "on" : "off"}; classification lock is ${locking ? "on" : "off"}.`, confirmLabel: "Classify", danger: false });
    } catch (_) {
      report("Could not open confirmation. No items were changed.");
    }
    if (!confirmed || disposed) { setBusy(false); return; }
    const totals = { requested: ids.length, updated: 0, skipped: 0, skipped_locked: 0, skipped_not_found: 0, skipped_already_classified: 0, learned_rules_added: 0, failed_count: 0, learning_failed_count: 0, updated_ids: [], processed: 0 };
    let failed = false;
    let blocked = false;
    try {
      for (let offset = 0; offset < ids.length; offset += MAX_BATCH) {
        if (disposed) break;
        if (typeof beforeWrite === "function") await beforeWrite();
        const batch = ids.slice(offset, offset + MAX_BATCH);
        report(`Classifying ${offset + 1}–${offset + batch.length} of ${ids.length}...`);
        const response = await api("/api/media/bulk-classification", jsonBody({ media_ids: batch, category: chosen, lock: locking, learn: learning, include_locked: false }));
        if (!response || response.ok === false || !Array.isArray(response.updated_ids)) throw new Error("Invalid classification response");
        for (const key of ["updated", "skipped", "skipped_locked", "skipped_not_found", "skipped_already_classified", "learned_rules_added"]) totals[key] += Math.max(0, Number(response[key]) || 0);
        totals.failed_count += Math.max(0, Number(response.failed_count) || 0);
        totals.learning_failed_count += Math.max(0, Number(response.learning_failed_count) || 0);
        totals.updated_ids.push(...validIds(response.updated_ids).filter((id) => batch.includes(id)));
        totals.processed += batch.length;
        if (response.partial) failed = true;
      }
    } catch (error) { failed = true; blocked = Boolean(error && (error.classificationBusy || (error.status === 409 && error.conflict))); }
    finally {
      if (totals.processed && typeof onUpdated === "function") {
        try { await onUpdated(totals); } catch (_) { failed = true; }
      }
      const summary = `Updated ${totals.updated}; skipped ${totals.skipped} (locked ${totals.skipped_locked}, missing ${totals.skipped_not_found}, already classified ${totals.skipped_already_classified}); failed ${totals.failed_count}; learned-rule saves failed ${totals.learning_failed_count}; recorded ${totals.learned_rules_added} rule update(s).`;
      report(failed ? `${summary} ${blocked ? "Blocked by an active Library task (HTTP 409); no rows in the rejected batch were changed." : "Some items or rule updates failed."} ${ids.length - totals.processed} item(s) not confirmed; review before retrying.` : `${summary}${totals.processed < ids.length ? ` ${ids.length - totals.processed} item(s) not processed.` : ""}`);
      if (typeof afterWrite === "function") afterWrite();
      setBusy(false);
    }
  });
  const node = el("section", { class: "v6-tool v6-classification-tools", "aria-label": "Bulk classification and learned rules" },
    el("h3", { class: "v6-tool__title", text: "Classify selected" }),
    el("p", { class: "v6-panel__note", text: "Classify selected Library items and optionally learn from your choices. Locked items are skipped." }),
    el("div", { class: "v6-inline" }, category,
      el("label", {}, learn, " Learn from this"), el("label", {}, lock, " Lock classification"), apply),
    el("h3", { class: "v6-tool__title", text: "Learned rules" }),
    el("div", { class: "v6-inline" }, load, sync, preview), status, rulesHost, previewHost
  );
  return { node, dispose() { disposed = true; } };
}
