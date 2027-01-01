/* Settings view module (migrated from gui-v6.js with full parity). */
export const SETTINGS_VIEW = Object.freeze({
  name: "settings",
  fallback: "gui-v6.js",
  status: "migrated",
});

const INDEXER_STATUS_LABELS = {
  ok: "Healthy",
  idle: "Not tested yet",
  cooldown: "Cooldown",
  rate_limited: "Rate limited",
  blocked: "Access blocked",
  auth_error: "Key rejected",
  degraded: "Degraded",
  error: "Error",
  unconfigured: "Not configured",
};

function applySettingsData(ctx, data) {
  const s = ctx.state.settings;
  const cfg = data.settings || {};
  const defaults = data.default_paths || {};
  s.data = data;
  s.player = ["vlc", "mpv", "custom"].includes(cfg.media_player) ? cfg.media_player : "vlc";
  s.playerPaths = {
    vlc: cfg.vlc_path || defaults.vlc || "",
    mpv: cfg.mpv_path || defaults.mpv || "",
    custom: cfg.custom_player_path || "",
  };
  s.customArgs = cfg.custom_player_args || "";
  let paths = [];
  try { paths = JSON.parse(cfg.local_scan_paths || "[]"); } catch (_) { paths = []; }
  s.localPaths = Array.isArray(paths) ? paths.join("\n") : "";
  s.indonesian = Boolean((data.subtitle_preferences || {}).indonesian_enabled);
  s.downloadDefault = data.default_download_path || "";
  s.downloadPath = cfg.local_download_path || cfg.roxxy_download_path || "";
  s.keyDrafts = { torbox: "", tpdb: "", drunkenslug: "", nzbgeek: "", nzbfinder: "", newznab: "", prowlarr: "", opensubtitles: "", subdl: "", trakt: "" };
  s.indexerDrafts = {
    newznabUrl: cfg.newznab_url || "",
    prowlarrUrl: cfg.prowlarr_url || "",
  };
  s.tmdbDraft = "";
  s.ai = {
    provider: ["disabled", "gemini", "openai", "ollama"].includes(cfg.ai_provider) ? cfg.ai_provider : "disabled",
    geminiKey: "",
    geminiModel: cfg.ai_gemini_model || "gemini-3.5-flash-lite",
    openaiKey: "",
    openaiModel: cfg.ai_openai_model || "gpt-4o-mini",
    openaiBaseUrl: cfg.ai_openai_base_url || "https://api.openai.com/v1",
    ollamaUrl: cfg.ai_ollama_url || "http://127.0.0.1:11434",
    ollamaModel: cfg.ai_ollama_model || "llama3.2",
    testResult: null,
  };
  s.error = "";
}

export async function loadSettingsView(ctx, force) {
  const { state, api, render } = ctx;
  const s = state.settings;
  if (s.loading || (s.data && !force)) return;
  s.loading = true;
  s.error = "";
  render();
  try {
    applySettingsData(ctx, await api("/api/settings"));
  } catch (err) {
    s.error = err.message;
  } finally {
    s.loading = false;
    if (state.view === "settings") render();
  }
}

export async function saveSettingsView(ctx) {
  const { state, api, jsonBody, toast, render, refreshBootstrap, SECRET_FIELDS } = ctx;
  const s = state.settings;
  if (s.saving || !s.data) return;
  const defaults = s.data.default_paths || {};
  const payload = {
    local_scan_paths: s.localPaths.split(/\r?\n/).map((x) => x.trim()).filter(Boolean),
    local_download_path: (s.downloadPath || "").trim(),
    media_player: s.player,
    vlc_path: s.playerPaths.vlc || defaults.vlc || "",
    mpv_path: s.playerPaths.mpv || defaults.mpv || "",
    custom_player_path: s.playerPaths.custom || "",
    custom_player_args: (s.customArgs || "").trim(),
    indonesian_enabled: s.indonesian,
    newznab_url: (s.indexerDrafts.newznabUrl || "").trim(),
    prowlarr_url: (s.indexerDrafts.prowlarrUrl || "").trim(),
  };
  for (const field of SECRET_FIELDS) {
    const value = (s.keyDrafts[field.draft] || "").trim();
    if (value) payload[field.setting] = value;
  }
  const tmdbDraft = String(s.tmdbDraft || "").trim();
  if (tmdbDraft) payload.tmdb_api_key = tmdbDraft;
  if (s.ai) {
    payload.ai_provider = s.ai.provider || "disabled";
    payload.ai_gemini_model = (s.ai.geminiModel || "gemini-3.5-flash-lite").trim();
    payload.ai_openai_model = (s.ai.openaiModel || "gpt-4o-mini").trim();
    payload.ai_openai_base_url = (s.ai.openaiBaseUrl || "https://api.openai.com/v1").trim();
    payload.ai_ollama_url = (s.ai.ollamaUrl || "http://127.0.0.1:11434").trim();
    payload.ai_ollama_model = (s.ai.ollamaModel || "llama3.2").trim();
    if ((s.ai.geminiKey || "").trim()) payload.ai_gemini_api_key = s.ai.geminiKey.trim();
    if ((s.ai.openaiKey || "").trim()) payload.ai_openai_api_key = s.ai.openaiKey.trim();
  }

  s.saving = true;
  render();
  try {
    const saved = await api("/api/settings", jsonBody(payload));
    applySettingsData(ctx, await api("/api/settings"));
    if (saved.repair_hint) toast(saved.repair_hint);
    else if (saved.warnings && saved.warnings.length) toast(saved.warnings[0]);
    else toast("Settings saved");
    await refreshBootstrap(false);
  } catch (err) {
    toast(err.message);
  } finally {
    s.saving = false;
    if (state.view === "settings") render();
  }
}

function addLocalScanPath(ctx, path) {
  if (!path) return;
  const { state, toast, render } = ctx;
  const s = state.settings;
  const lines = s.localPaths.split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
  if (lines.includes(path)) {
    toast("Folder is already in the list.");
    return;
  }
  lines.push(path);
  s.localPaths = lines.join("\n");
  render();
  toast(`Folder added: ${path}`);
}

function openFsBrowser(ctx, mode, onPick) {
  const { el, row, api, openModal } = ctx;
  const pathLabel = el("p", { class: "v6-panel__note", text: "Loading..." });
  const listHost = el("div", { class: "v6-rowlist" });
  let currentPath = "";
  let selectButton = null;

  const pick = (path) => {
    if (!path) return;
    onPick(path);
    modal.close();
  };

  const load = async (path) => {
    listHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Loading..." }));
    try {
      const params = new URLSearchParams({
        mode: mode === "dir" ? "dir" : "file",
        path: path || "",
      });
      const data = await api(`/api/system/list-fs?${params.toString()}`);
      currentPath = data.current_path || "";
      pathLabel.textContent = currentPath || "Select a drive or folder.";
      const rows = [];
      if (data.parent_path) {
        rows.push(row("..", data.parent_path, el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Up",
          onclick: () => load(data.parent_path),
        })));
      }
      (Array.isArray(data.entries) ? data.entries : []).forEach((entry) => {
        rows.push(row(
          entry.name,
          entry.is_dir ? "Folder" : "File",
          entry.is_dir
            ? el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Open", onclick: () => load(entry.path) })
            : el("button", { class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Select", onclick: () => pick(entry.path) })
        ));
      });
      listHost.replaceChildren(...(rows.length
        ? rows
        : [el("p", { class: "v6-panel__empty", text: "No selectable entries in this folder." })]));
      if (selectButton) selectButton.disabled = !currentPath;
    } catch (err) {
      listHost.replaceChildren(el("p", { class: "v6-panel__empty", text: err.message }));
    }
  };

  selectButton = mode === "dir"
    ? el("button", { class: "v6-btn v6-btn--primary", type: "button", text: "Select this folder", onclick: () => pick(currentPath) })
    : null;
  const modal = openModal(
    mode === "dir" ? "Select media folder" : "Select player executable",
    el("div", null, pathLabel, selectButton ? el("div", { class: "v6-inline" }, selectButton) : null, listHost)
  );
  load("");
}

async function browsePlayerPath(ctx) {
  const { state, api, jsonBody, toast, render, PLAYER_LABELS } = ctx;
  const s = state.settings;
  try {
    const data = await api("/api/system/browse-file", jsonBody({ title: `Select ${PLAYER_LABELS[s.player]} executable` }));
    if (data.path) {
      s.playerPaths[s.player] = data.path;
      render();
      toast("Player path selected");
    }
  } catch (err) {
    toast("System dialog is unavailable; opening the server browser.");
    openFsBrowser(ctx, "file", (path) => {
      s.playerPaths[s.player] = path;
      render();
      toast(`Player path selected: ${path}`);
    });
  }
}

async function browseLocalFolder(ctx) {
  const { api, jsonBody, toast } = ctx;
  try {
    const data = await api("/api/system/browse-folder", jsonBody({}));
    if (data.path) addLocalScanPath(ctx, data.path);
  } catch (err) {
    toast("System dialog is unavailable; opening the server browser.");
    openFsBrowser(ctx, "dir", (path) => addLocalScanPath(ctx, path));
  }
}

function secretStatusText(ctx, cfg, setting, flag) {
  if (!cfg[flag]) return "Not saved yet";
  const len = Number(cfg[`${setting}_length`] || 0);
  return len > 0 ? `Saved · ${ctx.numberLabel(len)} characters` : "Saved";
}

function keyFieldNode(ctx, opts) {
  const { el } = ctx;
  const { input, config, hint, testButton, docsUrl, docsLabel } = opts;
  const label = opts.label.replace("API Key", "API key");
  input.setAttribute("aria-label", label);
  if (config && config.setting) input.addEventListener("input", () => clearKeyProbeResults(config.setting));
  if (opts.required) input.setAttribute("aria-required", "true");
  const saved = config && config.flag ? Boolean(config.cfg[config.flag]) : false;
  const stateText = config && config.cfg
    ? secretStatusText(ctx, config.cfg, config.setting, config.flag)
    : "";
  return el("div", { class: "v6-key-field" },
    el("div", { class: "v6-key-field__top" },
      el("span", { class: "v6-key-field__label", text: label + (opts.required ? " (required)" : "") }),
      el("span", { class: "v6-key-state" + (saved ? " v6-key-state--ok" : ""), text: stateText || "Not saved yet" }),
      el("span", { style: "flex:1 1 auto" }),
      docsUrl
        ? el("a", {
          class: "v6-key-link", href: docsUrl, target: "_blank",
          rel: "noopener noreferrer", title: `Open ${docsLabel || "documentation"} in a new tab`,
          text: `${docsLabel || "Get key"} \u2197`,
        })
        : null
    ),
    el("div", { class: "v6-inline" }, input, testButton),
    hint ? el("span", { class: "v6-field__hint", text: hint }) : null
  );
}

function settingsPanel(ctx, title, note, children, actions) {
  const { el } = ctx;
  // Fase 11.7: a real fieldset + pill legend groups each Settings block.
  // No id/name/value of any input changes here.
  const actionList = (actions || []).filter(Boolean);
  const introRow = (note || actionList.length)
    ? el("div", { class: "tmh-settings-panel__intro" },
        note ? el("p", { class: "v6-panel__note", text: note }) : el("span", { style: "flex:1 1 auto" }),
        actionList.length ? el("div", { class: "tmh-settings-panel__actions" }, ...actionList) : null
      )
    : null;
  return el("fieldset", { class: "v6-panel v6-panel--fieldset" },
    el("legend", { class: "v6-legend", text: title }),
    el("div", { class: "v6-settings" },
      introRow,
      ...children.filter(Boolean)
    )
  );
}

function probeSummary(ctx, data) {
  const parts = [];
  if (data.message) parts.push(data.message.replace(/\s+$/, ""));
  else if (data.valid === true) parts.push("Key valid.");
  else if (data.valid === false) parts.push("Key rejected.");
  else parts.push("Connection could not be verified yet.");
  if (data.xxx_categories === true) parts.push("XXX categories detected.");
  else if (data.xxx_categories === false) {
    parts.push("XXX categories (6000-6099) were not detected; add an XXX indexer.");
  }
  if (data.indexer_count != null) parts.push(`${ctx.numberLabel(data.indexer_count)} indexers registered.`);
  else if (data.categories_count != null) parts.push(`${ctx.numberLabel(data.categories_count)} categories found.`);
  if (data.key_shape) {
    parts.push(`Shape: ${data.key_shape}, ${ctx.numberLabel(data.key_length)} characters${data.cleaned ? " (input was cleaned first)" : ""}.`);
  }
  return parts.join(" ");
}

function clearKeyProbeResults(setting) {
  document.querySelectorAll(".v6-probe-control").forEach((control) => {
    if (control.dataset.setting !== setting) return;
    const status = control.querySelector(".v6-probe-result");
    if (status) { status.textContent = ""; status.removeAttribute("data-state"); status.removeAttribute("title"); }
  });
}

function keyProbeControl(ctx, options) {
  const { el, api, jsonBody, toast, runAsyncAction } = ctx;
  const { setting, valueOf, hasSaved, urlOf, label, requireUrl } = options;
  const status = el("span", { class: "v6-probe-result", role: "status", "aria-live": "polite" });
  const button = el("button", {
    class: "v6-btn v6-btn--sm", type: "button", text: label,
    title: urlOf ? "Test the indexer URL and API key together" : "Validate this key with the provider",
    onclick: async (event) => {
      const node = event.currentTarget;
      clearKeyProbeResults(setting);
      const value = String(valueOf() || "").trim();
      const url = urlOf ? String(urlOf() || "").trim() : "";
      if (requireUrl && !url) { status.textContent = "Enter the indexer URL first."; status.dataset.state = "unknown"; return; }
      if (!value && !hasSaved) { status.textContent = "Enter an API key first."; status.dataset.state = "unknown"; return; }
      try {
        await runAsyncAction(node, async () => {
          const payload = { setting, value };
          if (urlOf) payload.url = url;
          const data = await api("/api/settings/test-key", jsonBody(payload));
          if (String(valueOf() || "").trim() !== value || (urlOf && String(urlOf() || "").trim() !== url)) {
            status.textContent = "Details changed. Test again.";
            status.dataset.state = "unknown";
            return;
          }
          const summary = probeSummary(ctx, data);
          status.textContent = data.valid === true ? "✓ Verified" : data.valid === false ? "✕ Key rejected" : "Could not verify";
          status.dataset.state = data.valid === true ? "valid" : data.valid === false ? "invalid" : "unknown";
          status.title = summary;
          toast(summary);
        }, { busyText: urlOf ? "Testing connection..." : "Testing..." });
      } catch (err) {
        if (String(valueOf() || "").trim() !== value || (urlOf && String(urlOf() || "").trim() !== url)) {
          status.textContent = "Details changed. Test again.";
        } else {
          status.textContent = "Could not verify";
          status.title = err.message || "Connection error";
          toast(err.message);
        }
        status.dataset.state = "unknown";
      }
    },
  });
  return el("span", { class: "v6-probe-control", "data-setting": setting }, button, status);
}

function keyTestButton(ctx, setting, valueOf, hasSaved, urlOf) {
  return keyProbeControl(ctx, { setting, valueOf, hasSaved, urlOf, label: "Test" });
}

function indexerConnectionButton(ctx, setting, urlOf, keyOf, hasSaved) {
  return keyProbeControl(ctx, { setting, valueOf: keyOf, hasSaved, urlOf, requireUrl: true, label: "Test connection" });
}

function indexerGuideNode(ctx) {
  const { el } = ctx;
  const tips = [
    "Prowlarr: add an XXX indexer (e.g. Sukebei, 1337x, or a private tracker) under Indexers, then fill in the Prowlarr URL without /api and the API key from Settings > General.",
    "Jackett: install an XXX tracker, make sure its Torznab feed is active, then use /api/v2.0/indexers/all/results/torznab as the Newznab/Jackett URL.",
    "The standard XXX category range is 6000-6099 (Newznab 6000, Torznab 6000-6040). Indexers without those categories will not appear in adult searches.",
    "The Test connection button reads Prowlarr/Jackett caps: when XXX categories are not detected, Manual Finder adult results stay empty even if the connection works.",
    "TorBox needs an infohash. Jackett feeds that only return a .torrent file without an infohash or magnet produce no torrent rows; Prowlarr is usually more complete.",
    "DrunkenSlug is the main NZB indexer for adult (category 6000). The DrunkenSlug field under API keys runs a real search test before reading caps.",
    "NZBGeek and NZBFinder require premium accounts and API keys; both are tested directly against their own caps/search endpoints.",
  ];
  return el("details", { class: "v6-settings-guide" },
    el("summary", { class: "v6-settings-guide__summary", text: "Prowlarr/Jackett XXX category guide" }),
    el("ul", { class: "v6-settings-guide__tips" },
      ...tips.map((text) => el("li", { text }))
    )
  );
}

function indexerHealthDot(status) {
  if (status === "ok") return "v6-healthrow__dot--ok";
  if (status === "unconfigured") return "v6-healthrow__dot--off";
  if (status === "auth_error" || status === "error") return "v6-healthrow__dot--off";
  return "v6-healthrow__dot--warn";
}

function indexerHealthText(ctx, rowItem) {
  const { numberLabel } = ctx;
  const parts = [rowItem.kind === "nzb" ? "NZB" : "Torrent"];
  if (rowItem.premium) parts.push("premium");
  if (rowItem.configured) {
    if (rowItem.success_rate != null && rowItem.samples) parts.push(`success ${numberLabel(rowItem.success_rate)}%`);
    if (rowItem.last_latency_ms) parts.push(`${numberLabel(rowItem.last_latency_ms)} ms`);
    if (rowItem.limit_note) parts.push(`quota ${rowItem.limit_note}`);
    const retryAfter = Number(rowItem.retry_after_seconds || rowItem.cooldown_seconds || 0);
    if (retryAfter > 0) {
      const wait = retryAfter >= 3600
        ? `${Math.ceil(retryAfter / 3600)}h`
        : retryAfter >= 60
          ? `${Math.ceil(retryAfter / 60)}m`
          : `${numberLabel(retryAfter)}s`;
      parts.push(`retry in ${wait}`);
    }
    if (retryAfter > 0 && rowItem.paused_until) {
      const until = new Date(rowItem.paused_until);
      if (!Number.isNaN(until.getTime())) {
        parts.push(`until ${until.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}`);
      }
    }
  } else {
    const missing = Array.isArray(rowItem.missing_labels)
      ? rowItem.missing_labels
      : (Array.isArray(rowItem.missing) ? rowItem.missing : []);
    if (missing.length) parts.push(`needs ${missing.join(", ")}`);
  }
  return parts.join(" · ");
}

function indexerHealthRowNode(ctx, rowItem) {
  const { el } = ctx;
  const status = String(rowItem.status || "");
  return el("div", { class: "v6-healthrow" },
    el("div", { class: "v6-healthrow__head" },
      el("span", { class: "v6-healthrow__dot " + indexerHealthDot(status) }),
      el("span", { class: "v6-healthrow__label", text: rowItem.label || rowItem.id || "indexer" }),
      el("span", { class: "v6-healthrow__meta", text: INDEXER_STATUS_LABELS[status] || status })
    ),
    el("span", { class: "v6-healthrow__meta", text: indexerHealthText(ctx, rowItem) }),
    rowItem.last_error
      ? el("span", { class: "v6-healthrow__meta", text: `Last: ${rowItem.last_error}` })
      : null
  );
}

async function refreshIndexerHealth(ctx) {
  const { state, api, render } = ctx;
  const h = state.settings.indexerHealth;
  if (h.busy) return;
  h.busy = true;
  h.error = "";
  h.enrichmentError = "";
  render();
  try {
    const data = await api("/api/discover/providers");
    h.rows = Array.isArray(data.providers) ? data.providers : [];
    h.checkedAt = Date.now();
    try {
      const taskData = await api("/api/tasks");
      const tasks = [
        ...(Array.isArray(taskData.tasks) ? taskData.tasks : []),
        ...(Array.isArray(taskData.recent) ? taskData.recent : []),
      ];
      const latest = tasks
        .filter((task) => task && task.result && (
          task.task_type === "batch_enrich"
          || Object.prototype.hasOwnProperty.call(task.result, "enrich_deferred")
        ))
        .sort((a, b) => String(b.finished_at || b.updated_at || "").localeCompare(String(a.finished_at || a.updated_at || "")))[0];
      if (latest) {
        const result = latest.result || {};
        h.enrichment = {
          deferred: Math.max(0, Number(result.deferred || result.enrich_deferred) || 0),
          retryAfter: Math.max(0, Number(result.retry_after_seconds || result.enrich_retry_after_seconds) || 0),
          updatedAt: latest.finished_at || latest.updated_at || "",
          status: latest.status || "unknown",
        };
      } else {
        h.enrichment = null;
      }
    } catch (err) {
      h.enrichmentError = err.message || "Could not read recent enrichment task status.";
    }
  } catch (err) {
    h.error = err.message;
  } finally {
    h.busy = false;
    if (state.view === "settings") render();
  }
}

function coverHealthSummary(ctx, data) {
  const { numberLabel } = ctx;
  const lib = data && data.library ? data.library : {};
  const proxy = data && data.proxy ? data.proxy : {};
  const ds = data && data.drunkenslug ? data.drunkenslug : null;
  const parts = [
    `Library: ${numberLabel(lib.found || 0)} with covers`,
    `${numberLabel(lib.pending || 0)} pending`,
    `${numberLabel(lib.missing || 0)} missing covers`,
    `Proxy: ${numberLabel(proxy.hits || 0)} hit, ${numberLabel(proxy.fetches || 0)} fetch, ${numberLabel(proxy.errors || 0)} error`,
  ];
  if (ds) {
    const unchecked = Math.max(0, Number(ds.unchecked) || 0);
    const notFound = Math.max(0, Number(ds.not_found) || 0);
    parts.push(
      `DrunkenSlug: ${numberLabel(ds.cached || 0)} of ${numberLabel(ds.rows || 0)} cached, ${numberLabel(ds.missing || 0)} missing (${numberLabel(unchecked)} unchecked, ${numberLabel(notFound)} not found)`
    );
  }
  return parts.join(" \u00b7 ");
}

function coverSweepStateOf(data) {
  const ds = data && data.drunkenslug ? data.drunkenslug : null;
  const sweep = ds && ds.sweep && typeof ds.sweep === "object" ? ds.sweep : null;
  return sweep;
}

function coverSweepNote(ctx, sweep) {
  const { numberLabel } = ctx;
  if (!sweep || !Number(sweep.total)) return "";
  const total = Math.max(0, Number(sweep.total) || 0);
  const done = Math.max(0, Number(sweep.done) || 0);
  if (sweep.running) {
    if (sweep.stop_requested) {
      return `Stopping cover retry: ${numberLabel(done)} of ${numberLabel(total)} checked.`;
    }
    return `Retrying covers: ${numberLabel(done)} of ${numberLabel(total)} checked.`;
  }
  const parts = [
    `${numberLabel(done)} checked`,
    `${numberLabel(sweep.cached || 0)} cached`,
    `${numberLabel(sweep.missing || 0)} still missing`,
  ];
  const failed = Number(sweep.failed) || 0;
  if (failed) parts.push(`${numberLabel(failed)} failed`);
  const error = String(sweep.error || "").trim();
  const label = Number(sweep.batch) > 0 ? "Last cover batch:" : "Last cover retry:";
  let line = `${label} ${parts.join(" \u00b7 ")}${error ? ` \u00b7 ${error}` : ""}.`;
  const remaining = Math.max(0, Number(sweep.remaining) || 0);
  if (!error && remaining > 0) {
    line += ` ${numberLabel(remaining)} left for the next batch.`;
  }
  return line;
}

// The sweep runs in a server thread, so the panel polls the same read-only
// health payload that supplies the counts; no second endpoint and no URL.
let coverSweepTimer = 0;

function scheduleCoverSweepPoll(ctx) {
  if (coverSweepTimer) return;
  const { state, api, render } = ctx;
  coverSweepTimer = setTimeout(async () => {
    coverSweepTimer = 0;
    const h = state.settings.coverHealth;
    try {
      h.data = await api("/api/discovery/cover/health");
      h.checkedAt = Date.now();
      h.error = "";
    } catch (err) {
      h.error = err.message;
      if (state.view === "settings") render();
      return;
    }
    if (state.view === "settings") render();
    const sweep = coverSweepStateOf(h.data);
    if (sweep && sweep.running) scheduleCoverSweepPoll(ctx);
  }, 1200);
}

async function startCoverSweep(ctx, limit = 0) {
  const { state, api, render, toast } = ctx;
  const h = state.settings.coverHealth;
  if (h.busy || h.sweepBusy) return;
  const batchLimit = Math.max(0, Math.floor(Number(limit) || 0));
  h.sweepBusy = true;
  h.error = "";
  render();
  try {
    const data = batchLimit > 0
      ? await api("/api/adult/drunkenslug/cover/retry-all", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ limit: batchLimit }),
      })
      : await api("/api/adult/drunkenslug/cover/retry-all", { method: "POST" });
    const total = Number(data && data.total) || 0;
    if (data && data.sweep && h.data && h.data.drunkenslug) {
      // Adopt the returned sweep snapshot so the button disables and the
      // progress line appears before the first health poll.
      h.data = {
        ...h.data,
        drunkenslug: { ...h.data.drunkenslug, sweep: data.sweep },
      };
    }
    if (total > 0) {
      const scope = batchLimit > 0 ? `the next ${total}` : `${total}`;
      toast(`Retrying ${scope} missing cover${total === 1 ? "" : "s"} in the background.`);
      scheduleCoverSweepPoll(ctx);
    } else {
      toast("Every saved DrunkenSlug cover is already cached.");
    }
  } catch (err) {
    h.error = err.message;
    toast(err.message);
  } finally {
    h.sweepBusy = false;
    if (state.view === "settings") render();
  }
}

async function retryCoverRow(ctx, mediaId) {
  const { api, toast } = ctx;
  const data = await api(`/api/media/${encodeURIComponent(mediaId)}/poster/retry`, { method: "POST" });
  toast(data && data.ok ? "Cover fetched again." : "Cover is still unavailable.");
}

async function stopCoverSweep(ctx) {
  const { state, api, render, toast } = ctx;
  const h = state.settings.coverHealth;
  if (h.busy || h.sweepStopBusy) return;
  h.sweepStopBusy = true;
  h.error = "";
  render();
  try {
    const data = await api(
      "/api/adult/drunkenslug/cover/retry-all/stop",
      { method: "POST" }
    );
    if (data && data.sweep && h.data && h.data.drunkenslug) {
      // Show the stopping state immediately; the health poll then reports the
      // finished sweep with the stopped note and final counts.
      h.data = {
        ...h.data,
        drunkenslug: { ...h.data.drunkenslug, sweep: data.sweep },
      };
    }
    if (data && data.stopped) {
      toast("Stopping the cover retry after the current request.");
      scheduleCoverSweepPoll(ctx);
    } else {
      toast("No cover retry is running.");
    }
  } catch (err) {
    h.error = err.message;
    toast(err.message);
  } finally {
    h.sweepStopBusy = false;
    if (state.view === "settings") render();
  }
}

function coverHealthPanel(ctx) {
  const { state, el, api, toast, render, numberLabel, runAsyncAction } = ctx;
  const h = state.settings.coverHealth;
  const data = h.data;
  const items = data && Array.isArray(data.items) ? data.items : [];
  const note = h.error
    ? h.error
    : data
      ? `${coverHealthSummary(ctx, data)}. Row retry and the sweep reuse the poster proxy cache.`
      : "Status not loaded yet.";
  const sweep = coverSweepStateOf(data);
  const sweepRunning = Boolean(sweep && sweep.running);
  if (sweepRunning) scheduleCoverSweepPoll(ctx);
  const sweepBusy = Boolean(h.sweepBusy) || sweepRunning;
  const sweepStopping = Boolean(sweep && sweep.stop_requested);
  const stopBusy = Boolean(h.sweepStopBusy) || sweepStopping;
  const missingCovers = Math.max(0, Number(data && data.drunkenslug && data.drunkenslug.missing) || 0);
  const batchSize = Math.max(
    1,
    Number(data && data.drunkenslug && data.drunkenslug.batch_size) || 25
  );
  const batchCovers = Math.min(batchSize, missingCovers);
  const sweepNote = coverSweepNote(ctx, sweep);
  const body = !data
    ? el("p", { class: "v6-panel__note", text: h.busy ? "Checking covers..." : "Click Check to read cover health." })
    : items.length
      ? el("div", { class: "v6-rowlist" }, ...items.map((item) => el("div", { class: "v6-healthrow" },
          el("div", { class: "v6-healthrow__head" },
            el("span", { class: "v6-healthrow__dot v6-healthrow__dot--off" }),
            el("span", { class: "v6-healthrow__label", text: item.title || `Media ${item.id}` }),
            el("span", { class: "v6-healthrow__meta", text: item.poster_status || "missing" })
          ),
          el("button", {
            class: "v6-btn v6-btn--sm", type: "button", text: "Refetch cover",
            onclick: (e) => runAsyncAction(e.currentTarget, async () => {
              await retryCoverRow(ctx, item.id);
              h.data = await api("/api/discovery/cover/health");
              h.checkedAt = Date.now();
              if (state.view === "settings") render();
            }, { busyText: "Fetching..." }).catch((err) => toast(err.message)),
          })
        )))
      : el("p", { class: "v6-panel__note", text: "No missing-cover rows in this sample." });
  const retryAll = data && missingCovers > 0
    ? el("button", {
      class: "v6-btn v6-btn--sm", type: "button",
      text: sweepBusy ? "Retrying..." : "Try all missing covers",
      disabled: sweepBusy || h.busy,
      title: "Fetch every saved cover that is not cached yet, one request at a time.",
      onclick: () => startCoverSweep(ctx),
    })
    : null;
  const batchSweep = data && missingCovers > 0
    ? el("button", {
      class: "v6-btn v6-btn--sm", type: "button",
      text: `Retry next ${batchCovers}`,
      disabled: sweepBusy || h.busy,
      title: `Retry the next ${batchCovers} covers, unchecked covers first, then covers that answered 404.`,
      onclick: () => startCoverSweep(ctx, batchSize),
    })
    : null;
  const stopSweep = sweepRunning
    ? el("button", {
      class: "v6-btn v6-btn--sm", type: "button",
      text: stopBusy ? "Stopping..." : "Stop sweep",
      disabled: stopBusy || h.busy,
      title: "Stop after the current cover request; already-fetched covers stay cached.",
      onclick: () => stopCoverSweep(ctx),
    })
    : null;
  return settingsPanel(
    ctx,
    "Cover health",
    note,
    [
      body,
      el("p", {
        class: "v6-panel__note v6-ds-cover-sweep",
        role: "status",
        "aria-live": "polite",
        "aria-atomic": "true",
        text: sweepNote,
      }),
    ],
    [retryAll, batchSweep, stopSweep, el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: h.busy ? "Checking..." : "Check",
      disabled: h.busy,
      onclick: async () => {
        if (h.busy) return;
        h.busy = true;
        h.error = "";
        render();
        try {
          h.data = await api("/api/discovery/cover/health");
          h.checkedAt = Date.now();
        } catch (err) {
          h.error = err.message;
        } finally {
          h.busy = false;
          if (state.view === "settings") render();
        }
      },
    })]
  );
}

function egressPanel(ctx) {
  const { state, el, api, render } = ctx;
  if (!state.settings.egress) {
    state.settings.egress = { busy: false, data: null, error: "", checkedAt: 0 };
  }
  const e = state.settings.egress;
  const data = e.data || null;
  const proxy = data && data.proxy ? data.proxy : null;
  const rows = [];
  if (proxy) {
    const parts = (proxy.entries || []).map((entry) => {
      const port = entry.port ? `:${entry.port}` : "";
      const creds = entry.has_credentials ? " (credentials hidden)" : "";
      return `${entry.scheme || "http"}://${entry.host}${port}${creds}`;
    });
    rows.push(el("span", { text: "Environment proxy" }));
    rows.push(el("strong", { text: proxy.configured ? parts.join(", ") : "None (direct connection)" }));
    rows.push(el("span", { text: "DoH pin host" }));
    rows.push(el("strong", { text: (data.pinned_hosts || []).join(", ") || "-" }));
  }
  const body = data
    ? el("div", { class: "v6-kv" },
        el("span", { text: "Server egress IP" }),
        el("strong", { text: data.public_ip || (e.busy ? "Checking..." : "Unreadable") }),
        ...rows
      )
    : el("p", { class: "v6-panel__note", text: e.busy ? "Checking network..." : "Click Check to see the server egress IP and environment proxy." });
  const note = e.error
    ? e.error
    : data && data.ip_error
      ? `Egress IP unreadable: ${data.ip_error}`
      : "Without a tunnel, this egress IP matches your ISP IP. A local DNS resolver such as Cloudflare only changes how domain names are resolved, not the egress IP; IP/SNI blocking still needs a VPN or full-tunnel proxy. When this IP differs from the ISP IP, the server, yt-dlp, and aria2c also go through the tunnel.";
  return settingsPanel(
    ctx,
    "Network & VPN",
    note,
    [body],
    [el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: e.busy ? "Checking..." : "Check",
      disabled: e.busy,
      onclick: async () => {
        if (e.busy) return;
        e.busy = true;
        e.error = "";
        render();
        try {
          e.data = await api("/api/system/egress");
          e.checkedAt = Date.now();
        } catch (err) {
          e.error = err.message;
        } finally {
          e.busy = false;
          if (state.view === "settings") render();
        }
      },
    })]
  );
}

const PACK_REASON_LABELS = {
  auto: "automatic",
  sequential: "sequential",
  manual: "manual",
  grouped: "grouped",
  sxxe: "already SxxExx (unchanged)",
  split_scenes: "movie split by scene",
  no_evidence: "no pack evidence",
  manual_title: "manual title",
  no_title: "unusable parent name",
  off: "off",
};

function packPanel(ctx) {
  const { state, el, api, render, numberLabel, toast } = ctx;
  if (!state.settings.packs) state.settings.packs = { busy: false, rows: null, error: "" };
  const p = state.settings.packs;

  const load = async () => {
    if (p.busy) return;
    p.busy = true;
    p.error = "";
    render();
    try {
      const data = await api("/api/packs");
      p.rows = Array.isArray(data.items) ? data.items : [];
    } catch (err) {
      p.error = err.message;
    } finally {
      p.busy = false;
      if (state.view === "settings") render();
    }
  };

  const save = async (item, modeInput, titleInput, startInput) => {
    try {
      const data = await api("/api/packs/update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          kind: item.kind,
          item_id: item.item_id,
          mode: modeInput.value,
          series_title: titleInput.value,
          episode_start: Number(startInput.value || 1),
        }),
      });
      toast(data.message || "Pack updated");
      await load();
    } catch (err) {
      toast(err.message);
    }
  };

  const reset = async (item) => {
    try {
      const data = await api("/api/packs/reset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind: item.kind, item_id: item.item_id }),
      });
      toast(data.message || "Override removed");
      await load();
    } catch (err) {
      toast(err.message);
    }
  };

  const rows = Array.isArray(p.rows) ? p.rows : [];
  const ungroupedRows = rows.filter((r) => r.decision !== "grouped");
  const grouped = rows.length - ungroupedRows.length;
  const skipped = ungroupedRows.length;
  const list = ungroupedRows.map((item) => {
    const modeInput = el("select", { class: "v6-input" },
      ...["auto", "sequential", "manual", "off"].map((mode) =>
        el("option", { value: mode, selected: item.mode === mode, text: mode })
      )
    );
    const titleInput = el("input", {
      class: "v6-input", type: "text", value: item.series_title || "",
      placeholder: "Series title", maxlength: "300",
    });
    const startInput = el("input", {
      class: "v6-input", type: "number", min: "1", value: String(item.episode_start || 1),
    });
    const reason = PACK_REASON_LABELS[item.reason] || item.reason || "-";
    const sceneHint = item.reason === "split_scenes" && !item.overridden
      ? " · choose sequential/manual to merge"
      : "";
    return el("div", { class: "v6-field" },
      el("span", {
        class: "v6-field__label",
        text: `${item.parent_name || item.pack_key} · ${numberLabel(item.video_files)} ${Number(item.video_files) === 1 ? "file" : "files"}`,
      }),
      el("span", {
        class: "v6-field__hint",
        text: `${item.decision === "grouped" ? "Series" : "Ungrouped"} · ${reason}${sceneHint}${item.overridden ? " · override active" : ""}`,
      }),
      el("div", { class: "v6-chips" },
        modeInput, titleInput, startInput,
        el("button", {
          class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Save",
          onclick: (e) => ctx.runAsyncAction
            ? ctx.runAsyncAction(e.currentTarget, () => save(item, modeInput, titleInput, startInput), { busyText: "Saving..." })
            : save(item, modeInput, titleInput, startInput),
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Reset",
          disabled: !item.overridden,
          onclick: (e) => ctx.runAsyncAction
            ? ctx.runAsyncAction(e.currentTarget, () => reset(item), { busyText: "Resetting..." })
            : reset(item),
        })
      )
    );
  });

  const body = p.error
    ? el("p", { class: "v6-panel__empty", text: p.error })
    : !p.rows
      ? el("p", { class: "v6-panel__note", text: p.busy ? "Loading packs..." : "Load the list to see ungrouped multi-file packs." })
      : ungroupedRows.length
        ? el("div", { class: "v6-rowlist" }, ...list)
        : rows.length
          ? el("p", { class: "v6-panel__empty", text: "All detected multi-file packs are already grouped." })
          : el("p", { class: "v6-panel__empty", text: "No multi-file packs detected in adult categories yet." });

  return settingsPanel(
    ctx,
    "Series packs (site rip)",
    rows.length
      ? `${numberLabel(skipped)} ungrouped shown · ${numberLabel(grouped)} already grouped. Sequential/manual modes merge ungrouped packs using the filename order (or "Scene N").`
      : "Multi-file packs under one TorBox parent can be merged into a single series. The parent name is used as the title; adult stays behind the 18+ gate.",
    [body],
    [el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: p.busy ? "Loading..." : "Load packs",
      disabled: p.busy, onclick: load,
    })]
  );
}

const SYNC_STATUS_LABELS = {
  running: "running",
  completed: "completed",
  warning: "completed with warnings",
  failed: "failed",
  interrupted: "interrupted",
};

function syncReportPanel(ctx) {
  const { state, el, api, render, numberLabel } = ctx;
  if (!state.settings.syncReports) state.settings.syncReports = { busy: false, runs: null, error: "" };
  const r = state.settings.syncReports;

  const load = async () => {
    if (r.busy) return;
    r.busy = true;
    r.error = "";
    render();
    try {
      const data = await api("/api/sync/reports");
      r.runs = Array.isArray(data.runs) ? data.runs : [];
    } catch (err) {
      r.error = err.message;
    } finally {
      r.busy = false;
      if (state.view === "settings") render();
    }
  };

  const runs = Array.isArray(r.runs) ? r.runs : [];
  const list = runs.map((run) => {
    const status = SYNC_STATUS_LABELS[run.status] || run.status || "-";
    const flags = [
      run.resumed ? "resumed from checkpoint" : "",
      run.incremental ? "incremental" : "full",
    ].filter(Boolean).join(" · ");
    const sourceText = `Torrent ${numberLabel(run.torrent_files || 0)} · Usenet ${numberLabel(run.usenet_files || 0)} · WebDL ${numberLabel(run.webdl_files || 0)}`;
    const errors = Array.isArray(run.errors) ? run.errors : [];
    return el("div", { class: "v6-field" },
      el("span", { class: "v6-field__label", text: `${run.started_at || "-"} · ${status}` }),
      el("span", {
        class: "v6-field__hint",
        text: `${numberLabel(run.discovered || 0)} files processed · ${sourceText} · skipped ${numberLabel(run.skipped || 0)} · archived ${numberLabel(run.archived || 0)} · ${flags}`,
      }),
      errors.length
        ? el("span", { class: "v6-field__hint", text: `Warnings: ${errors.slice(0, 2).join(" | ")}` })
        : null
    );
  });

  const body = r.error
    ? el("p", { class: "v6-panel__empty", text: r.error })
    : !r.runs
      ? el("p", { class: "v6-panel__note", text: r.busy ? "Loading reports..." : "Load reports to see the latest TorBox sync results." })
      : runs.length
        ? el("div", { class: "v6-rowlist" }, ...list)
        : el("p", { class: "v6-panel__empty", text: "No TorBox sync history yet." });

  return settingsPanel(
    ctx,
    "TorBox sync audit",
    "Summary of each full sync: files processed per source, items skipped without video, archived items, and warnings. Syncs resumed from a checkpoint are marked.",
    [body],
    [el("button", {
      class: "v6-btn v6-btn--sm", type: "button",
      text: r.busy ? "Loading..." : "Load reports",
      disabled: r.busy, onclick: load,
    })]
  );
}

function indexerHealthPanel(ctx) {
  const { state, el, numberLabel } = ctx;
  const h = state.settings.indexerHealth;
  const rows = Array.isArray(h.rows) ? h.rows : [];
  const issues = rows.filter((r) => ["auth_error", "blocked", "rate_limited", "error", "degraded", "cooldown"].includes(r.status)).length;
  const refreshedAt = h.checkedAt
    ? new Date(h.checkedAt).toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false })
    : "";
  const note = h.error
    ? h.error
    : rows.length
      ? `${numberLabel(rows.length)} indexers · ${numberLabel(issues)} need attention${refreshedAt ? ` · panel refreshed ${refreshedAt}` : ""}.`
      : "No indexer data loaded yet.";
  const enrichment = h.enrichment;
  const retry = Number(enrichment && enrichment.retryAfter) || 0;
  const enrichmentText = h.enrichmentError
    ? `Recent metadata deferral status unavailable: ${h.enrichmentError}`
    : enrichment
      ? Number(enrichment.deferred) > 0
        ? `Latest metadata task deferred ${numberLabel(enrichment.deferred)} item(s)${retry > 0 ? `; retry in about ${retry >= 3600 ? `${Math.ceil(retry / 3600)}h` : retry >= 60 ? `${Math.ceil(retry / 60)}m` : `${numberLabel(retry)}s`}` : ""}.`
        : `Latest metadata task recorded no provider-deferred items (${enrichment.status}).`
      : "No recent metadata deferral result is recorded.";
  const body = rows.length
    ? el("div", { class: "v6-rowlist" },
      ...rows.map((r) => indexerHealthRowNode(ctx, r)),
      el("p", { class: "v6-panel__note", role: "status", "aria-live": "polite", text: enrichmentText })
    )
    : el("p", { class: "v6-panel__note", text: h.busy ? "Checking indexers..." : "Click Check to read indexer health." });
  return settingsPanel(
    ctx,
    "Provider health",
    `${note} Discovery indexer status comes from recorded searches. Refresh reads status only; it does not send provider requests.`,
    [body],
    [el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: h.busy ? "Refreshing..." : "Refresh status",
      disabled: h.busy, onclick: () => refreshIndexerHealth(ctx),
    })]
  );
}

async function runDbAction(ctx, path, label, confirmText, payload) {
  const { state, confirmDialog, api, jsonBody, refreshBootstrap, toast, render } = ctx;
  const s = state.settings;
  if (s.busy || s.saving || !s.data) return;
  if (confirmText && !await confirmDialog({
    title: label || "Confirm",
    message: confirmText,
    confirmLabel: "Continue",
  })) return;
  s.busy = label;
  render();
  try {
    const data = await api(path, jsonBody(payload || {}));
    if (Array.isArray(data.backups)) s.data.backups = data.backups;
    if (path === "/api/db/erase-all") {
      state.q = "";
      const input = document.getElementById("v6-search-input");
      if (input) input.value = "";
    }
    if (path !== "/api/db/backup") await refreshBootstrap(false);
    toast(`${label} complete`);
  } catch (err) {
    toast(err.message);
  } finally {
    s.busy = "";
    if (state.view === "settings") render();
  }
}

function settingsDbPanel(ctx) {
  const { state, el, row, numberLabel } = ctx;
  const s = state.settings;
  const backups = Array.isArray((s.data || {}).backups) ? s.data.backups : [];
  const busy = Boolean(s.busy);
  const backupRows = backups.slice(0, 12).map((backup) => row(
    backup.file_name || "-",
    `${backup.created_at || "-"} · ${numberLabel(Math.round(Number(backup.size_kb) || 0))} KB${backup.has_smart ? " - News AI included" : ""}`,
    el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Restore",
      disabled: busy,
      onclick: () => runDbAction(
        ctx,
        "/api/db/restore", "Restore database",
        `The active database will be replaced with ${backup.file_name}. An automatic backup is created first.`,
        { file_name: backup.file_name }
      ),
    })
  ));
  return settingsPanel(
    ctx,
    "Database & cache",
    busy ? `Operation running: ${busy}` : "Backup creates a safe copy of the library and News AI data; restore replaces the active database after creating an automatic backup.",
    [
      el("div", { class: "v6-chips" },
        el("button", {
          class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Backup database",
          disabled: busy, onclick: () => runDbAction(ctx, "/api/db/backup", "Backup database"),
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Maintenance & cleanup",
          disabled: busy, onclick: () => runDbAction(ctx, "/api/db/maintenance", "Maintenance"),
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Reset metadata & poster",
          disabled: busy,
          onclick: () => runDbAction(ctx, "/api/db/reset-metadata", "Reset metadata",
            "Enriched metadata and the poster cache will be removed. Media files and playlists stay safe."),
        }),
        el("button", {
          class: "v6-btn v6-btn--sm v6-btn--danger", type: "button", text: "Erase all media data",
          disabled: busy,
          onclick: () => runDbAction(ctx, "/api/db/erase-all", "Erase media data",
            "All items, playlists, caches, and private News AI data (taste profile, topic watches, search signals) will be removed. Editorial news content and API keys are kept. This cannot be undone."),
        })
      ),
      backupRows.length
        ? el("div", { class: "v6-rowlist" }, ...backupRows)
        : el("p", { class: "v6-panel__empty", text: "No database backups yet." }),
      el("p", { class: "v6-panel__note", text: `Saved: ${numberLabel(backups.length)} backups.` }),
    ]
  );
}

function runtimeEnvPanel(ctx, env) {
  const { el } = ctx;
  const statusPill = (ok, yesText, noText) => el("span", {
    class: "tmh-env-badge " + (ok ? "tmh-env-badge--ok" : "tmh-env-badge--muted"),
    text: ok ? yesText : noText,
  });
  return settingsPanel(
    ctx,
    "Runtime environment",
    "Set TBH_HOST=0.0.0.0 for LAN access or TBH_DATA_DIR for a Docker volume.",
    [
      el("div", { class: "v6-kv tmh-env-grid" },
        el("span", { text: "Platform" }), el("strong", { text: `${env.os_platform || "-"} (${env.arch || "-"})` }),
        el("span", { text: "Python" }), el("strong", { text: env.python_version || "-" }),
        el("span", { text: "Mode" }), el("strong", { text: `${env.is_headless ? "Headless" : "Desktop"}${env.is_docker ? " · Docker" : ""}` }),
        el("span", { text: "FFprobe" }), el("strong", null, statusPill(env.ffprobe_available, "Installed", "Not found")),
        el("span", { text: "FFmpeg" }), el("strong", null, statusPill(env.ffmpeg_available, "Installed", "Not found")),
        el("span", { text: "MPV" }), el("strong", null, statusPill(env.mpv_available, "Installed", "Not found")),
        el("span", { text: "Bind host" }), el("strong", { text: `${env.host || "127.0.0.1"}:${env.port || 5050}` }),
        el("span", { text: "LAN access" }),
        env.lan_url
          ? el("a", { href: env.lan_url, target: "_blank", rel: "noopener noreferrer", text: env.lan_url })
          : el("strong", { text: "-" }),
        el("span", { text: "Data dir" }), el("strong", { text: env.data_dir || "-" })
      ),
    ]
  );
}

function hasUnsavedSettings(s) {
  if (!s || !s.data) return false;
  const cfg = s.data.settings || {};
  const defaults = s.data.default_paths || {};
  let savedPaths = [];
  try { savedPaths = JSON.parse(cfg.local_scan_paths || "[]"); } catch (_) { savedPaths = []; }
  const norm = (str) => String(str || "").split(/\r?\n/).map((x) => x.trim()).filter(Boolean).join("\n");
  if (norm(s.localPaths) !== (Array.isArray(savedPaths) ? savedPaths.map((x) => String(x).trim()).filter(Boolean).join("\n") : "")) return true;
  if (String(s.downloadPath || "").trim() !== String(cfg.local_download_path || cfg.roxxy_download_path || "").trim()) return true;
  const savedPlayer = ["vlc", "mpv", "custom"].includes(cfg.media_player) ? cfg.media_player : "vlc";
  if (s.player !== savedPlayer) return true;
  if (String((s.playerPaths || {}).vlc || "") !== String(cfg.vlc_path || defaults.vlc || "")) return true;
  if (String((s.playerPaths || {}).mpv || "") !== String(cfg.mpv_path || defaults.mpv || "")) return true;
  if (String((s.playerPaths || {}).custom || "") !== String(cfg.custom_player_path || "")) return true;
  if (String(s.customArgs || "").trim() !== String(cfg.custom_player_args || "").trim()) return true;
  if (Boolean(s.indonesian) !== Boolean((s.data.subtitle_preferences || {}).indonesian_enabled)) return true;
  if (String((s.indexerDrafts || {}).newznabUrl || "").trim() !== String(cfg.newznab_url || "").trim()) return true;
  if (String((s.indexerDrafts || {}).prowlarrUrl || "").trim() !== String(cfg.prowlarr_url || "").trim()) return true;
  if (String(s.tmdbDraft || "").trim()) return true;
  for (const val of Object.values(s.keyDrafts || {})) {
    if (String(val || "").trim()) return true;
  }
  const ai = s.ai || {};
  const savedAiProvider = ["disabled", "gemini", "openai", "ollama"].includes(cfg.ai_provider) ? cfg.ai_provider : "disabled";
  if ((ai.provider || "disabled") !== savedAiProvider) return true;
  if (String(ai.geminiKey || "").trim() || String(ai.openaiKey || "").trim()) return true;
  if (String(ai.geminiModel || "gemini-3.5-flash-lite").trim() !== String(cfg.ai_gemini_model || "gemini-3.5-flash-lite").trim()) return true;
  if (String(ai.openaiModel || "gpt-4o-mini").trim() !== String(cfg.ai_openai_model || "gpt-4o-mini").trim()) return true;
  if (String(ai.openaiBaseUrl || "https://api.openai.com/v1").trim() !== String(cfg.ai_openai_base_url || "https://api.openai.com/v1").trim()) return true;
  if (String(ai.ollamaUrl || "http://127.0.0.1:11434").trim() !== String(cfg.ai_ollama_url || "http://127.0.0.1:11434").trim()) return true;
  if (String(ai.ollamaModel || "llama3.2").trim() !== String(cfg.ai_ollama_model || "llama3.2").trim()) return true;
  return false;
}

let activeSettingsSection = "folders";

export function renderSettingsView(host, ctx) {
  const {
    state, el, api, toast, numberLabel, render, runAsyncAction,
    dashWrap, dashHead, dashGrid, settingsField,
    SECRET_FIELDS, PLAYER_LABELS, TMDB_DOCS_URL,
  } = ctx;
  const s = state.settings;
  if (!s.data && !s.loading) { loadSettingsView(ctx, false); return; }
  if (!s.data) {
    host.append(el("p", { class: "v6-panel__empty v6-inline", role: "status", "aria-live": "polite" },
      s.error ? null : el("span", { class: "v6-spinner", "aria-hidden": "true" }),
      el("span", { text: s.error || "Loading settings..." })));
    return;
  }

  const cfg = s.data.settings || {};
  const detected = Array.isArray(s.data.detected_players) ? s.data.detected_players : [];
  const env = s.data.env || {};
  const subStats = s.data.subtitle_language_stats || {};

  let dirtyBadge = null;
  let stickySaveBar = null;
  const syncDirtyUi = () => {
    const dirty = hasUnsavedSettings(s);
    if (dirtyBadge) {
      dirtyBadge.hidden = !dirty || s.saving;
    }
    if (stickySaveBar) {
      stickySaveBar.classList.toggle("is-visible", dirty && !s.saving);
      stickySaveBar.setAttribute("aria-hidden", String(!dirty || s.saving));
    }
  };

  const makeSaveBtn = (extraClass = "") => el("button", {
    class: `v6-btn v6-btn--primary${extraClass ? " " + extraClass : ""}`, type: "button",
    text: s.saving ? "Saving..." : "Save settings",
    disabled: s.saving, onclick: () => saveSettingsView(ctx),
  });

  dirtyBadge = el("span", {
    class: "tmh-unsaved-pill",
    role: "status",
    "aria-live": "polite",
    hidden: true,
    text: "Unsaved changes",
  });

  const requiredKeys = [];
  const optionalKeys = [];
  const tmdbInput = el("input", {
    class: "v6-input", type: "password", autocomplete: "off",
    placeholder: cfg.has_tmdb_api_key ? "Saved — enter a value to replace" : "Not configured",
    value: s.tmdbDraft || "",
    oninput: (e) => { s.tmdbDraft = e.target.value; syncDirtyUi(); },
  });
  requiredKeys.push(keyFieldNode(ctx, {
    label: "TMDb API Key", required: true,
    input: tmdbInput,
    testButton: keyTestButton(ctx, "tmdb_api_key", () => s.tmdbDraft, Boolean(cfg.has_tmdb_api_key)),
    config: { cfg, setting: "tmdb_api_key", flag: "has_tmdb_api_key" },
    hint: "Required for Discovery Movies/TV Shows.",
    docsUrl: TMDB_DOCS_URL,
    docsLabel: "TMDb API Settings",
  }));
  SECRET_FIELDS.forEach((field) => {
    const input = el("input", {
      class: "v6-input", type: "password", autocomplete: "off",
      placeholder: cfg[field.flag] ? "Saved — enter a value to replace" : "Not configured",
      value: s.keyDrafts[field.draft] || "",
      oninput: (e) => { s.keyDrafts[field.draft] = e.target.value; syncDirtyUi(); },
    });
    const keyNode = keyFieldNode(ctx, {
      label: field.label,
      required: ["torbox_api_key", "tpdb_api_key"].includes(field.setting),
      input,
      testButton: keyTestButton(
        ctx,
        field.setting,
        () => s.keyDrafts[field.draft],
        Boolean(cfg[field.flag]),
        field.urlDraft ? () => s.indexerDrafts[field.urlDraft] : null
      ),
      config: { cfg, setting: field.setting, flag: field.flag },
      hint: field.setting === "tpdb_api_key" ? "Required for adult/JAV metadata lookup." : field.hint,
      docsUrl: field.docs,
      docsLabel: field.docsLabel,
    });
    if (field.setting === "torbox_api_key") requiredKeys.unshift(keyNode);
    else if (field.setting === "tpdb_api_key") requiredKeys.push(keyNode);
    else optionalKeys.push(keyNode);
  });

  const newznabUrlInput = el("input", {
    class: "v6-input", type: "text", value: s.indexerDrafts.newznabUrl || "",
    placeholder: "http://127.0.0.1:9117/api/v2.0/indexers/all/results/torznab",
    oninput: (e) => { s.indexerDrafts.newznabUrl = e.target.value; clearKeyProbeResults("newznab_api_key"); syncDirtyUi(); },
  });
  const prowlarrUrlInput = el("input", {
    class: "v6-input", type: "text", value: s.indexerDrafts.prowlarrUrl || "",
    placeholder: "http://127.0.0.1:9696",
    oninput: (e) => { s.indexerDrafts.prowlarrUrl = e.target.value; clearKeyProbeResults("prowlarr_api_key"); syncDirtyUi(); },
  });

  const playerSelect = el("select", { class: "v6-input" },
    ...Object.entries(PLAYER_LABELS).map(([value, label]) => el("option", { value, text: label, selected: s.player === value }))
  );
  playerSelect.addEventListener("change", () => { s.player = playerSelect.value; render(); });

  const playerCards = el("div", { class: "tmh-player-cards", role: "radiogroup", "aria-label": "Choose media player" },
    ...Object.entries(PLAYER_LABELS).map(([value, label]) => {
      const match = detected.find((d) => d.type === value);
      const isSelected = s.player === value;
      const meta = match && match.path
        ? "Detected on this system"
        : value === "custom"
          ? "Custom executable & flags"
          : "Manual path or default";
      return el("button", {
        type: "button",
        role: "radio",
        "aria-checked": String(isSelected),
        class: "tmh-player-card" + (isSelected ? " is-selected" : ""),
        onclick: () => {
          s.player = value;
          if (match && match.path && !s.playerPaths[value]) s.playerPaths[value] = match.path;
          render();
        },
      },
        el("span", { class: "tmh-player-card__head" },
          el("strong", { text: label }),
          match && match.path ? el("span", { class: "tmh-player-card__badge", text: "Detected" }) : null
        ),
        el("span", { class: "tmh-player-card__meta", text: meta })
      );
    })
  );

  const pathInput = el("input", {
    class: "v6-input", type: "text", value: s.playerPaths[s.player] || "",
    placeholder: "Executable path or click Browse",
    oninput: (e) => { s.playerPaths[s.player] = e.target.value; syncDirtyUi(); },
  });
  const customArgs = el("input", {
    class: "v6-input", type: "text", value: s.customArgs || "",
    placeholder: "--fullscreen (optional)",
    oninput: (e) => { s.customArgs = e.target.value; syncDirtyUi(); },
  });
  const detectedChips = detected.length
    ? el("div", { class: "v6-chips" }, ...detected.map((p) => el("button", {
      class: "v6-chip", type: "button", text: `${p.label}${p.path ? " · detected" : ""}`, title: p.path || "",
      onclick: () => {
        const type = ["vlc", "mpv", "custom"].includes(p.type) ? p.type : "custom";
        s.player = type;
        s.playerPaths[type] = p.path;
        render();
        toast(`Using player: ${p.label}`);
      },
    })))
    : el("p", { class: "v6-panel__note", text: "No standard media player detected." });

  const detectPlayers = async (e) => {
    const btn = e.currentTarget;
    try {
      await runAsyncAction(btn, async () => {
        const data = await api("/api/players/detect");
        s.data.detected_players = Array.isArray(data.players) ? data.players : [];
        s.data.default_paths = data.default_paths || s.data.default_paths;
        const count = s.data.detected_players.length;
        toast(count ? `${count} media players detected` : "No standard player found; paste the path manually");
        render();
      }, { busyText: "Detecting..." });
    } catch (err) {
      toast(err.message);
    }
  };

  const scanArea = el("textarea", {
    class: "v6-input v6-textarea", rows: 4, spellcheck: "false",
    placeholder: "E:\\Media\\Movies\nD:\\Series",
    oninput: (e) => { s.localPaths = e.target.value; syncDirtyUi(); },
  });
  scanArea.value = s.localPaths;

  const parsedFolders = s.localPaths.split(/\r?\n/).map((x) => x.trim()).filter(Boolean);

  const downloadInput = el("input", {
    class: "v6-input", type: "text", value: s.downloadPath || "",
    placeholder: s.downloadDefault ? `Default: ${s.downloadDefault}` : "Absolute destination folder path",
    oninput: (e) => { s.downloadPath = e.target.value; syncDirtyUi(); },
  });
  const downloadHint = s.downloadDefault
    ? `Leave blank to use the default: ${s.downloadDefault}. The folder is created automatically when its parent exists.`
    : "Use an absolute path. The folder is created automatically when its parent exists.";

  const folderPanel = settingsPanel(
    ctx,
    "Local library folders",
    "Add your media folders first. Scan local reads supported videos and their included artwork, metadata and subtitles.",
    [
      settingsField("Local scan folders", scanArea, "One path per line. Used by the Scan local button."),
      el("div", { class: "v6-inline" },
        el("button", { class: "v6-btn v6-btn--sm tmh-action-secondary", type: "button", text: "+ Browse folder", onclick: () => browseLocalFolder(ctx) }),
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Server browser", onclick: () => openFsBrowser(ctx, "dir", (path) => addLocalScanPath(ctx, path)) })
      ),
    ]
  );

  const downloadPanel = settingsPanel(
    ctx,
    "Local download folder (yt-dlp/aria2c)",
    "One destination folder for Discovery Hub and Roxxy downloads. The path is validated on the server before saving.",
    [
      settingsField("Destination folder", el("div", { class: "v6-inline" }, downloadInput,
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Server browser",
          onclick: () => openFsBrowser(ctx, "dir", (path) => {
            s.downloadPath = path;
            render();
            toast(`Download folder selected: ${path}`);
          }),
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Use default",
          onclick: () => {
            s.downloadPath = "";
            render();
          },
        })
      ), downloadHint),
    ]
  );

  const apiPanel = settingsPanel(
    ctx,
    "Core & metadata connections",
    "TorBox powers cloud sync; TMDb supports Movies/TV discovery and metadata. ThePornDB is required for adult/JAV metadata lookup, but not for other workflows. Other listed providers are optional. Saved keys stay hidden; leave a field empty to keep its current value.",
    requiredKeys
  );

  const optionalPanel = settingsPanel(
    ctx,
    "Optional providers",
    "Connect optional metadata, subtitle, Trakt, or indexer providers when you are ready to expand discovery.",
    optionalKeys
  );

  const indexersPanel = el("details", { class: "v6-setup-optional" },
    el("summary", { text: "Optional indexer endpoints (Newznab / Jackett / Prowlarr)" }),
    settingsPanel(ctx, "Configured indexers", "URL and API key are read by the server, so the key is never sent to the browser. Fill in both the URL and the API key, then use Test connection to confirm XXX categories are found.", [
      settingsField(
        "Newznab / Jackett URL",
        el("div", { class: "v6-inline" }, newznabUrlInput,
          indexerConnectionButton(
            ctx, "newznab_api_key",
            () => s.indexerDrafts.newznabUrl,
            () => s.keyDrafts.newznab,
            Boolean(cfg.has_newznab_api_key)
          )),
        "Newznab example: https://indexer.example/api · Jackett example: http://127.0.0.1:9117/api/v2.0/indexers/all/results/torznab"
      ),
      settingsField(
        "Prowlarr URL",
        el("div", { class: "v6-inline" }, prowlarrUrlInput,
          indexerConnectionButton(
            ctx, "prowlarr_api_key",
            () => s.indexerDrafts.prowlarrUrl,
            () => s.keyDrafts.prowlarr,
            Boolean(cfg.has_prowlarr_api_key)
          )),
        "Prowlarr base URL without /api, for example http://127.0.0.1:9696. The API key is entered in the API keys panel."
      ),
      indexerGuideNode(ctx),
    ])
  );

  const playerPanel = settingsPanel(
    ctx,
    "Media player",
    "Choose the external desktop player and executable path used when launching videos outside the browser.",
    [
      playerCards,
      settingsField("Selected player", playerSelect),
      settingsField("Executable path", el("div", { class: "v6-inline" }, pathInput,
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Browse", onclick: () => browsePlayerPath(ctx) }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Server browser",
          onclick: () => openFsBrowser(ctx, "file", (path) => {
            s.playerPaths[s.player] = path;
            render();
            toast(`Player path selected: ${path}`);
          }),
        }),
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Reset", onclick: () => { const defaults = s.data.default_paths || {}; s.playerPaths[s.player] = defaults[s.player] || ""; render(); } })
      )),
      s.player === "custom" ? settingsField("Extra arguments", customArgs) : null,
      el("div", { class: "v6-inline" },
        el("button", { class: "v6-btn v6-btn--sm tmh-action-secondary", type: "button", text: "Detect players", onclick: detectPlayers }),
        detectedChips
      ),
    ]
  );

  const subtitlePanel = settingsPanel(
    ctx,
    "Subtitles",
    "English subtitles are always prioritized. Enable Indonesian to search and keep bilingual subtitle tracks.",
    [
      el("label", { class: "v6-toggle-row tmh-toggle-card" },
        el("input", {
          type: "checkbox",
          checked: s.indonesian,
          onchange: (e) => { s.indonesian = e.target.checked; syncDirtyUi(); },
        }),
        el("span", { class: "tmh-toggle-card__copy" },
          el("strong", { text: "Enable Indonesian subtitle search" }),
          el("small", { text: "Searches Indonesian tracks alongside English when running Find subtitles." })
        )
      ),
      el("div", { class: "tmh-sub-metrics" },
        el("div", { class: "tmh-sub-metric" },
          el("span", { class: "tmh-sub-metric__label", text: "Complete" }),
          el("strong", { class: "tmh-sub-metric__val", text: numberLabel(subStats.complete || 0) })
        ),
        el("div", { class: "tmh-sub-metric" },
          el("span", { class: "tmh-sub-metric__label", text: "Ready" }),
          el("strong", { class: "tmh-sub-metric__val", text: numberLabel(subStats.ready || 0) })
        ),
        el("div", { class: "tmh-sub-metric" },
          el("span", { class: "tmh-sub-metric__label", text: "Partial" }),
          el("strong", { class: "tmh-sub-metric__val", text: numberLabel(subStats.partial || 0) })
        )
      ),
      el("p", { class: "v6-panel__note", text: `Subtitle — Complete ${numberLabel(subStats.complete || 0)} · Ready ${numberLabel(subStats.ready || 0)} · Partial ${numberLabel(subStats.partial || 0)}` }),
    ]
  );

  const diagnosticsPanels = [
    indexerHealthPanel(ctx),
    coverHealthPanel(ctx),
    syncReportPanel(ctx),
    egressPanel(ctx),
  ];

  const maintenancePanels = [
    settingsDbPanel(ctx),
    packPanel(ctx),
    runtimeEnvPanel(ctx, env),
  ];

  const ai = s.ai || {};
  const aiProvider = ai.provider || "disabled";
  const aiProviderSelect = el("select", {
    class: "v6-select",
    "aria-label": "Smart News AI provider",
    onchange: (e) => {
      s.ai.provider = e.target.value;
      s.ai.testResult = null;
      syncDirtyUi();
      render();
    },
  },
    el("option", { value: "disabled", text: "Local heuristic (no external LLM)", selected: aiProvider === "disabled" }),
    el("option", { value: "gemini", text: "Google Gemini", selected: aiProvider === "gemini" }),
    el("option", { value: "openai", text: "OpenAI / OpenAI-compatible", selected: aiProvider === "openai" }),
    el("option", { value: "ollama", text: "Ollama (local & private)", selected: aiProvider === "ollama" })
  );

  const aiFields = [
    settingsField(
      "AI provider",
      aiProviderSelect,
      "Powers Smart News query planning, taste profiling, and live scraping orchestration. Ollama runs 100% locally for maximum privacy."
    ),
  ];

  if (aiProvider === "gemini") {
    aiFields.push(
      settingsField(
        "Gemini API key",
        el("input", {
          class: "v6-input",
          type: "password",
          autocomplete: "off",
          placeholder: cfg.has_ai_gemini_api_key ? "Saved — enter a value to replace" : "Enter Gemini API key",
          value: ai.geminiKey || "",
          oninput: (e) => { s.ai.geminiKey = e.target.value; syncDirtyUi(); },
        }),
        "Used for Gemini REST API requests."
      ),
      settingsField(
        "Gemini model",
        el("input", {
          class: "v6-input",
          type: "text",
          placeholder: "gemini-3.5-flash-lite",
          value: ai.geminiModel || "gemini-3.5-flash-lite",
          oninput: (e) => { s.ai.geminiModel = e.target.value; syncDirtyUi(); },
        }),
        "Recommended: gemini-3.5-flash-lite."
      )
    );
  } else if (aiProvider === "openai") {
    aiFields.push(
      settingsField(
        "OpenAI API key",
        el("input", {
          class: "v6-input",
          type: "password",
          autocomplete: "off",
          placeholder: cfg.has_ai_openai_api_key ? "Saved — enter a value to replace" : "Enter OpenAI API key",
          value: ai.openaiKey || "",
          oninput: (e) => { s.ai.openaiKey = e.target.value; syncDirtyUi(); },
        }),
        "Stored locally on the server."
      ),
      settingsField(
        "OpenAI base URL",
        el("input", {
          class: "v6-input",
          type: "text",
          placeholder: "https://api.openai.com/v1",
          value: ai.openaiBaseUrl || "https://api.openai.com/v1",
          oninput: (e) => { s.ai.openaiBaseUrl = e.target.value; syncDirtyUi(); },
        }),
        "Override for OpenAI-compatible endpoints (e.g. OpenRouter, Groq, LM Studio)."
      ),
      settingsField(
        "Model name",
        el("input", {
          class: "v6-input",
          type: "text",
          placeholder: "gpt-4o-mini",
          value: ai.openaiModel || "gpt-4o-mini",
          oninput: (e) => { s.ai.openaiModel = e.target.value; syncDirtyUi(); },
        })
      )
    );
  } else if (aiProvider === "ollama") {
    aiFields.push(
      settingsField(
        "Ollama server URL",
        el("input", {
          class: "v6-input",
          type: "text",
          placeholder: "http://127.0.0.1:11434",
          value: ai.ollamaUrl || "http://127.0.0.1:11434",
          oninput: (e) => { s.ai.ollamaUrl = e.target.value; syncDirtyUi(); },
        }),
        "Local Ollama daemon URL."
      ),
      settingsField(
        "Ollama model",
        el("input", {
          class: "v6-input",
          type: "text",
          placeholder: "llama3.2",
          value: ai.ollamaModel || "llama3.2",
          oninput: (e) => { s.ai.ollamaModel = e.target.value; syncDirtyUi(); },
        }),
        "Examples: llama3.2, qwen2.5, mistral."
      )
    );
  }

  const caps = (s.data && s.data.scraper_capabilities) || {};
  const playwrightReady = Boolean(caps.playwright_available || caps.playwright);
  aiFields.push(
    el("div", { class: "v6-inline", style: "margin-top:8px;flex-wrap:wrap" },
      el("button", {
        type: "button",
        class: "v6-btn v6-btn--sm",
        text: "Test AI connection",
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          const cur = s.ai || {};
          const payload = {
            provider: cur.provider || "disabled",
            api_key: cur.provider === "gemini" ? cur.geminiKey : (cur.provider === "openai" ? cur.openaiKey : ""),
            model: cur.provider === "gemini"
              ? cur.geminiModel
              : (cur.provider === "openai" ? cur.openaiModel : cur.ollamaModel),
            base_url: cur.provider === "openai"
              ? cur.openaiBaseUrl
              : (cur.provider === "ollama" ? cur.ollamaUrl : ""),
          };
          const res = await api("/api/settings/test-ai", ctx.jsonBody(payload));
          s.ai.testResult = res;
          toast(res.message || (res.valid ? "AI connection tested." : "AI connection failed."), res.valid ? "ok" : "error");
          render();
        }, { busyText: "Testing..." }),
      }),
      el("button", {
        type: "button",
        class: "v6-btn v6-btn--sm",
        text: "Reset learning data",
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          await api("/api/news/agent/taste/reset", ctx.jsonBody({}));
          if (state.news) {
            state.news.forYou = null;
            state.news.forYouCategory = "";
          }
          toast("Learned taste profile reset.", "ok");
        }, { busyText: "Resetting..." }),
      }),
      el("span", {
        class: playwrightReady ? "v6-tag v6-tag--ok" : "v6-tag v6-tag--warn",
        text: `Playwright Browser Scraper: ${playwrightReady ? "Ready" : "Not Installed"}`,
      }),
      ai.testResult
        ? el("span", {
          class: ai.testResult.valid ? "v6-tag v6-tag--ok" : "v6-tag v6-tag--failed",
          text: ai.testResult.message || (ai.testResult.valid ? "Connected" : "Failed"),
        })
        : null
    )
  );

  const aiAgentPanel = settingsPanel(
    ctx,
    "Smart News AI Agent",
    "Choose an optional LLM provider (Gemini, OpenAI, or local Ollama) for News curation and user taste learning. Falls back to local rules when disabled.",
    aiFields
  );

  const sections = [
    ["folders", "Library folders", "M3 6h7l2 2h9v10H3z", [folderPanel, downloadPanel]],
    ["connections", "API connections", "M8 12h8M8 8h2m4 8h2M5 4h14v16H5z", [apiPanel, optionalPanel, indexersPanel, aiAgentPanel]],
    ["playback", "Playback", "M8 5l11 7-11 7z", [playerPanel]],
    ["subtitles", "Subtitles", "M4 6h16v12H4zM7 12h3m3 0h4m-10 3h7m2 0h1", [subtitlePanel]],
    ["diagnostics", "Diagnostics", "M3 12h4l3-7 4 14 3-7h4", diagnosticsPanels],
    ["maintenance", "Maintenance", "M12 3l8 4v5c0 5-3.5 8-8 9-4.5-1-8-4-8-9V7l8-4z", maintenancePanels],
  ];

  if (state.settingsSection && sections.some(([key]) => key === state.settingsSection)) {
    activeSettingsSection = state.settingsSection;
    state.settingsSection = "";
  }
  if (!sections.some(([key]) => key === activeSettingsSection)) {
    activeSettingsSection = "folders";
  }

  const nav = el("nav", { class: "tmh-settings-nav", "aria-label": "Settings sections" });
  nav.addEventListener("keydown", (event) => {
    const buttons = Array.from(nav.querySelectorAll("button.tmh-settings-nav__item"));
    const index = buttons.indexOf(document.activeElement);
    if (index < 0 || !buttons.length) return;
    let next = null;
    if (event.key === "ArrowRight") next = (index + 1) % buttons.length;
    else if (event.key === "ArrowLeft") next = (index - 1 + buttons.length) % buttons.length;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = buttons.length - 1;
    if (next == null) return;
    event.preventDefault();
    const target = buttons[next];
    if (target && target.dataset.section) selectSection(target.dataset.section);
    target.focus();
  });
  const content = el("div", { class: "tmh-settings-sections" });

  const selectSection = (key) => {
    activeSettingsSection = key;
    nav.querySelectorAll("button").forEach((button) => {
      const selected = button.dataset.section === key;
      button.classList.toggle("is-active", selected);
      button.setAttribute("aria-pressed", String(selected));
    });
    content.querySelectorAll("[data-settings-section]").forEach((section) => {
      section.hidden = section.dataset.settingsSection !== key;
    });
  };

  sections.forEach(([key, label, iconPath, panels]) => {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", iconPath);
    svg.append(path);
    const button = el("button", {
      type: "button",
      class: "tmh-settings-nav__item",
      onclick: () => selectSection(key),
    }, svg, el("span", { text: label }));
    button.dataset.section = key;
    nav.append(button);

    const section = el("section", { class: "tmh-settings-section", "aria-label": label }, ...panels);
    section.dataset.settingsSection = key;
    content.append(section);
  });

  const requiredProviderKeys = [
    ["TorBox", cfg.has_torbox_api_key],
    ["TMDb", cfg.has_tmdb_api_key],
    ["ThePornDB", cfg.has_tpdb_api_key],
  ];
  const requiredCount = requiredProviderKeys.filter(([, configured]) => configured).length;
  const missingRequired = requiredProviderKeys.filter(([, configured]) => !configured).map(([label]) => label);
  const overviewCards = [
    {
      section: "connections",
      label: "Required workflow keys",
      value: `${requiredCount} / ${requiredProviderKeys.length} saved`,
      tone: requiredCount === requiredProviderKeys.length ? "ok" : requiredCount > 0 ? "warn" : "muted",
      note: requiredCount === requiredProviderKeys.length
        ? "TorBox, TMDb & ThePornDB ready"
        : `Add ${missingRequired.join(", ")} for their listed workflows`,
    },
    {
      section: "folders",
      label: "Local folders",
      value: parsedFolders.length ? `${numberLabel(parsedFolders.length)} ${parsedFolders.length === 1 ? "folder" : "folders"}` : "None set",
      tone: parsedFolders.length ? "ok" : "muted",
      note: s.downloadPath ? "Custom download path set" : "Using default download folder",
    },
    {
      section: "playback",
      label: "External player",
      value: PLAYER_LABELS[s.player] || s.player,
      tone: s.playerPaths[s.player] ? "ok" : "muted",
      note: s.playerPaths[s.player] ? "Executable path configured" : "Default system path",
    },
    {
      section: "subtitles",
      label: "Subtitles",
      value: s.indonesian ? "EN + ID" : "English only",
      tone: "ok",
      note: `${numberLabel(subStats.complete || 0)} complete · ${numberLabel(subStats.ready || 0)} ready`,
    },
  ];

  const overviewRibbon = el("div", { class: "tmh-settings-overview", "aria-label": "Configuration summary" },
    ...overviewCards.map((card) => el("button", {
      type: "button",
      class: "tmh-overview-card",
      onclick: () => selectSection(card.section),
    },
      el("span", { class: "tmh-overview-card__top" },
        el("span", { class: "tmh-overview-card__label", text: card.label }),
        el("span", { class: `tmh-overview-dot tmh-overview-dot--${card.tone}`, "aria-hidden": "true" })
      ),
      el("strong", { class: "tmh-overview-card__value", text: card.value }),
      el("span", { class: "tmh-overview-card__note", text: card.note })
    ))
  );

  stickySaveBar = el("div", { class: "tmh-settings-savebar", "aria-hidden": "true" },
    el("span", { class: "tmh-settings-savebar__text", text: "You have unsaved changes in Settings." }),
    el("div", { class: "tmh-settings-savebar__actions" },
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Discard",
        disabled: s.saving,
        onclick: () => { applySettingsData(ctx, s.data); render(); toast("Unsaved changes discarded"); },
      }),
      makeSaveBtn("v6-btn--sm")
    )
  );

  const readyNextBanner = !state.items.length && (cfg.has_torbox_api_key || parsedFolders.length > 0)
    ? el("div", { class: "v6-panel v6-panel--cta", style: "margin-bottom:14px" },
      el("h2", { class: "v6-panel__title", text: "Ready to build your catalog" }),
      el("p", { class: "v6-panel__note", text: "Your media source is configured. Run your first scan or cloud sync now." }),
      el("div", { class: "v6-inline" },
        cfg.has_torbox_api_key
          ? el("button", { class: "v6-btn v6-btn--primary", type: "button", text: "Run Sync Cloud", onclick: () => ctx.runTask("sync") })
          : null,
        parsedFolders.length > 0
          ? el("button", { class: "v6-btn" + (cfg.has_torbox_api_key ? "" : " v6-btn--primary"), type: "button", text: "Run Scan local", onclick: () => ctx.runTask("scan") })
          : null
      )
    )
    : null;

  const layout = dashWrap(
    dashHead(
      "Settings",
      "Configure library storage, API connections, playback, subtitles, and system maintenance.",
      [el("div", { class: "tmh-settings-head-actions" }, dirtyBadge, makeSaveBtn())]
    ),
    overviewRibbon,
    readyNextBanner,
    dashGrid(el("div", { class: "tmh-settings-layout" }, nav, content)),
    stickySaveBar
  );

  selectSection(activeSettingsSection);
  syncDirtyUi();

  layout.classList.add("v6-setup-flow");
  const breadcrumb = el("div", { class: "tmh-settings-breadcrumb", "aria-label": "Current location" },
    el("span", { text: "System" }), el("span", { "aria-hidden": "true", text: "/" }), el("span", { text: "Settings" }));
  layout.insertBefore(breadcrumb, layout.firstElementChild);
  host.append(layout);
}
