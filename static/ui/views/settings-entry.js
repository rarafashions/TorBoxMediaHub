/* Settings view module (migrated from gui-v6.js with full parity). */
export const SETTINGS_VIEW = Object.freeze({
  name: "settings",
  fallback: "gui-v6.js",
  status: "migrated",
});

const INDEXER_STATUS_LABELS = {
  ok: "Sehat",
  idle: "Belum diuji",
  cooldown: "Jeda",
  auth_error: "Key ditolak",
  degraded: "Sebagian gagal",
  error: "Bermasalah",
  unconfigured: "Belum diatur",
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
  s.keyDrafts = { torbox: "", tpdb: "", nzbgeek: "", nzbfinder: "", newznab: "", prowlarr: "", opensubtitles: "", trakt: "" };
  s.indexerDrafts = {
    newznabUrl: cfg.newznab_url || "",
    prowlarrUrl: cfg.prowlarr_url || "",
  };
  s.tmdbDraft = "";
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

  s.saving = true;
  render();
  try {
    const saved = await api("/api/settings", jsonBody(payload));
    applySettingsData(ctx, await api("/api/settings"));
    if (saved.repair_hint) toast(saved.repair_hint);
    else if (saved.warnings && saved.warnings.length) toast(saved.warnings[0]);
    else toast("Pengaturan disimpan");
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
    toast("Folder sudah ada di daftar.");
    return;
  }
  lines.push(path);
  s.localPaths = lines.join("\n");
  render();
  toast(`Folder ditambahkan: ${path}`);
}

function openFsBrowser(ctx, mode, onPick) {
  const { el, row, api, openModal } = ctx;
  const pathLabel = el("p", { class: "v6-panel__note", text: "Memuat..." });
  const listHost = el("div", { class: "v6-rowlist" });
  let currentPath = "";
  let selectButton = null;

  const pick = (path) => {
    if (!path) return;
    onPick(path);
    modal.close();
  };

  const load = async (path) => {
    listHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Memuat..." }));
    try {
      const params = new URLSearchParams({
        mode: mode === "dir" ? "dir" : "file",
        path: path || "",
      });
      const data = await api(`/api/system/list-fs?${params.toString()}`);
      currentPath = data.current_path || "";
      pathLabel.textContent = currentPath || "Pilih drive atau folder.";
      const rows = [];
      if (data.parent_path) {
        rows.push(row("..", data.parent_path, el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Naik",
          onclick: () => load(data.parent_path),
        })));
      }
      (Array.isArray(data.entries) ? data.entries : []).forEach((entry) => {
        rows.push(row(
          entry.name,
          entry.is_dir ? "Folder" : "File",
          entry.is_dir
            ? el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Buka", onclick: () => load(entry.path) })
            : el("button", { class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Pilih", onclick: () => pick(entry.path) })
        ));
      });
      listHost.replaceChildren(...(rows.length
        ? rows
        : [el("p", { class: "v6-panel__empty", text: "Tidak ada entri yang dapat dipilih di folder ini." })]));
      if (selectButton) selectButton.disabled = !currentPath;
    } catch (err) {
      listHost.replaceChildren(el("p", { class: "v6-panel__empty", text: err.message }));
    }
  };

  selectButton = mode === "dir"
    ? el("button", { class: "v6-btn v6-btn--primary", type: "button", text: "Pilih folder ini", onclick: () => pick(currentPath) })
    : null;
  const modal = openModal(
    mode === "dir" ? "Pilih folder media" : "Pilih executable player",
    el("div", null, pathLabel, selectButton ? el("div", { class: "v6-inline" }, selectButton) : null, listHost)
  );
  load("");
}

async function browsePlayerPath(ctx) {
  const { state, api, jsonBody, toast, render, PLAYER_LABELS } = ctx;
  const s = state.settings;
  try {
    const data = await api("/api/system/browse-file", jsonBody({ title: `Pilih executable ${PLAYER_LABELS[s.player]}` }));
    if (data.path) {
      s.playerPaths[s.player] = data.path;
      render();
      toast("Path player dipilih");
    }
  } catch (err) {
    toast("Dialog sistem tidak tersedia; membuka browser server.");
    openFsBrowser(ctx, "file", (path) => {
      s.playerPaths[s.player] = path;
      render();
      toast(`Path player dipilih: ${path}`);
    });
  }
}

async function browseLocalFolder(ctx) {
  const { api, jsonBody, toast } = ctx;
  try {
    const data = await api("/api/system/browse-folder", jsonBody({}));
    if (data.path) addLocalScanPath(ctx, data.path);
  } catch (err) {
    toast("Dialog sistem tidak tersedia; membuka browser server.");
    openFsBrowser(ctx, "dir", (path) => addLocalScanPath(ctx, path));
  }
}

function secretStatusText(ctx, cfg, setting, flag) {
  if (!cfg[flag]) return "Belum tersimpan";
  const len = Number(cfg[`${setting}_length`] || 0);
  return len > 0 ? `Tersimpan · ${ctx.numberLabel(len)} karakter` : "Tersimpan";
}

function keyFieldNode(ctx, opts) {
  const { el } = ctx;
  const { label, input, config, hint, testButton, docsUrl, docsLabel } = opts;
  const saved = config && config.flag ? Boolean(config.cfg[config.flag]) : false;
  const stateText = config && config.cfg
    ? secretStatusText(ctx, config.cfg, config.setting, config.flag)
    : "";
  return el("div", { class: "v6-key-field" },
    el("div", { class: "v6-key-field__top" },
      el("span", { class: "v6-key-field__label", text: label }),
      el("span", { class: "v6-key-state" + (saved ? " v6-key-state--ok" : ""), text: stateText || "Belum tersimpan" }),
      el("span", { style: "flex:1 1 auto" }),
      docsUrl
        ? el("a", {
          class: "v6-key-link", href: docsUrl, target: "_blank",
          rel: "noopener noreferrer", title: `Buka halaman ${docsLabel || "dokumentasi"} di tab baru`,
          text: `${docsLabel || "Dapatkan key"} \u2197`,
        })
        : null
    ),
    el("div", { class: "v6-inline" }, input, testButton),
    hint ? el("span", { class: "v6-field__hint", text: hint }) : null
  );
}

function settingsPanel(ctx, title, note, children, actions) {
  const { el, panel } = ctx;
  return panel(title, actions, el("div", { class: "v6-settings" },
    note ? el("p", { class: "v6-panel__note", text: note }) : null,
    ...children.filter(Boolean)
  ));
}

function keyTestButton(ctx, setting, valueOf, hasSaved, urlOf) {
  const { el, api, jsonBody, toast, runAsyncAction } = ctx;
  return el("button", {
    class: "v6-btn v6-btn--sm", type: "button", text: "Uji",
    title: "Validasi key ini ke provider",
    onclick: async (e) => {
      const btn = e.currentTarget;
      const value = String(valueOf() || "").trim();
      if (!value && !hasSaved) {
        toast("Isi key baru dulu untuk diuji.");
        return;
      }
      try {
        await runAsyncAction(btn, async () => {
          const probePayload = { setting, value };
          if (urlOf) probePayload.url = String(urlOf() || "").trim();
          const data = await api("/api/settings/test-key", jsonBody(probePayload));
          const shapeNote = data.key_shape
            ? ` Bentuk: ${data.key_shape}, ${data.key_length} karakter${data.cleaned ? " (input dibersihkan dulu)" : ""}.`
            : "";
          if (data.valid === true) toast((data.message || "Key valid.") + shapeNote);
          else if (data.valid === false) toast((data.message || "Key ditolak.") + shapeNote);
          else toast((data.message || "Key belum dapat dipastikan.") + shapeNote);
        }, { busyText: "Menguji..." });
      } catch (err) {
        toast(err.message);
      }
    },
  });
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
    if (rowItem.success_rate != null && rowItem.samples) parts.push(`sukses ${numberLabel(rowItem.success_rate)}%`);
    if (rowItem.last_latency_ms) parts.push(`${numberLabel(rowItem.last_latency_ms)} ms`);
    if (rowItem.cooldown_seconds) parts.push(`jeda ${numberLabel(rowItem.cooldown_seconds)} dtk`);
  } else {
    const missing = Array.isArray(rowItem.missing_labels)
      ? rowItem.missing_labels
      : (Array.isArray(rowItem.missing) ? rowItem.missing : []);
    if (missing.length) parts.push(`butuh ${missing.join(", ")}`);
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
      ? el("span", { class: "v6-healthrow__meta", text: `Terakhir: ${rowItem.last_error}` })
      : null
  );
}

async function refreshIndexerHealth(ctx) {
  const { state, api, render } = ctx;
  const h = state.settings.indexerHealth;
  if (h.busy) return;
  h.busy = true;
  h.error = "";
  render();
  try {
    const data = await api("/api/discover/providers");
    h.rows = Array.isArray(data.providers) ? data.providers : [];
    h.checkedAt = Date.now();
  } catch (err) {
    h.error = err.message;
  } finally {
    h.busy = false;
    if (state.view === "settings") render();
  }
}

function indexerHealthPanel(ctx) {
  const { state, el, numberLabel } = ctx;
  const h = state.settings.indexerHealth;
  const rows = Array.isArray(h.rows) ? h.rows : [];
  const issues = rows.filter((r) => ["auth_error", "error", "degraded", "cooldown"].includes(r.status)).length;
  const note = h.error
    ? h.error
    : rows.length
      ? `${numberLabel(rows.length)} indexer diperiksa · ${numberLabel(issues)} perlu perhatian.`
      : "Status belum dimuat.";
  const body = rows.length
    ? el("div", { class: "v6-rowlist" }, ...rows.map((r) => indexerHealthRowNode(ctx, r)))
    : el("p", { class: "v6-panel__note", text: h.busy ? "Memeriksa indexer..." : "Klik Periksa untuk membaca kesehatan indexer." });
  return settingsPanel(
    ctx,
    "Kesehatan indexer",
    `${note} Status dihitung dari pencarian nyata; indexer yang belum pernah dipakai tampil \"Belum diuji\".`,
    [body],
    [el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: h.busy ? "Memeriksa..." : "Periksa",
      disabled: h.busy, onclick: () => refreshIndexerHealth(ctx),
    })]
  );
}

async function runDbAction(ctx, path, label, confirmText, payload) {
  const { state, confirmDialog, api, jsonBody, refreshBootstrap, toast, render } = ctx;
  const s = state.settings;
  if (s.busy || s.saving || !s.data) return;
  if (confirmText && !await confirmDialog({
    title: label || "Konfirmasi",
    message: confirmText,
    confirmLabel: "Lanjutkan",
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
    toast(`${label} selesai`);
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
    `${backup.created_at || "-"} · ${numberLabel(Math.round(Number(backup.size_kb) || 0))} KB`,
    el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Restore",
      disabled: busy,
      onclick: () => runDbAction(
        ctx,
        "/api/db/restore", "Restore database",
        `Database aktif akan diganti dengan ${backup.file_name}. Backup otomatis dibuat lebih dulu.`,
        { file_name: backup.file_name }
      ),
    })
  ));
  return settingsPanel(
    ctx,
    "Database & cache",
    busy ? `Operasi berjalan: ${busy}` : "Backup membuat salinan aman; restore mengganti database aktif setelah membuat backup otomatis.",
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
            "Metadata hasil enrich dan cache poster akan dihapus. File media dan playlist tetap aman."),
        }),
        el("button", {
          class: "v6-btn v6-btn--sm v6-btn--danger", type: "button", text: "Hapus semua data media",
          disabled: busy,
          onclick: () => runDbAction(ctx, "/api/db/erase-all", "Hapus data media",
            "Semua item, playlist, dan cache di database ini dihapus. API key tetap disimpan. Tindakan ini tidak bisa dibatalkan."),
        })
      ),
      backupRows.length
        ? el("div", { class: "v6-rowlist" }, ...backupRows)
        : el("p", { class: "v6-panel__empty", text: "Belum ada backup database." }),
      el("p", { class: "v6-panel__note", text: `Tersimpan: ${numberLabel(backups.length)} backup.` }),
    ]
  );
}

export function renderSettingsView(host, ctx) {
  const {
    state, el, api, toast, numberLabel, render,
    dashWrap, dashHead, dashGrid, dashCol, settingsField,
    SECRET_FIELDS, PLAYER_LABELS, TMDB_DOCS_URL,
  } = ctx;
  const s = state.settings;
  if (!s.data && !s.loading) { loadSettingsView(ctx, false); return; }
  if (!s.data) {
    host.append(el("p", { class: "v6-panel__empty", text: s.error || "Memuat pengaturan..." }));
    return;
  }

  const cfg = s.data.settings || {};
  const detected = Array.isArray(s.data.detected_players) ? s.data.detected_players : [];
  const env = s.data.env || {};

  const makeSaveBtn = () => el("button", {
    class: "v6-btn v6-btn--primary", type: "button", text: s.saving ? "Menyimpan..." : "Simpan pengaturan",
    disabled: s.saving, onclick: () => saveSettingsView(ctx),
  });

  const keyFields = [];
  const tmdbInput = el("input", {
    class: "v6-input", type: "password", autocomplete: "off",
    placeholder: cfg.has_tmdb_api_key ? "Tersimpan — isi untuk mengganti" : "Belum diatur",
    value: s.tmdbDraft || "",
    oninput: (e) => { s.tmdbDraft = e.target.value; },
  });
  keyFields.push(keyFieldNode(ctx, {
    label: "TMDb API Key",
    input: tmdbInput,
    testButton: keyTestButton(ctx, "tmdb_api_key", () => s.tmdbDraft, Boolean(cfg.has_tmdb_api_key)),
    config: { cfg, setting: "tmdb_api_key", flag: "has_tmdb_api_key" },
    hint: "Wajib untuk Discovery Film/Serial TV.",
    docsUrl: TMDB_DOCS_URL,
    docsLabel: "TMDb API Settings",
  }));
  SECRET_FIELDS.forEach((field) => {
    const input = el("input", {
      class: "v6-input", type: "password", autocomplete: "off",
      placeholder: cfg[field.flag] ? "Tersimpan — isi untuk mengganti" : "Belum diatur",
      value: s.keyDrafts[field.draft] || "",
      oninput: (e) => { s.keyDrafts[field.draft] = e.target.value; },
    });
    keyFields.push(keyFieldNode(ctx, {
      label: field.label,
      input,
      testButton: keyTestButton(
        ctx,
        field.setting,
        () => s.keyDrafts[field.draft],
        Boolean(cfg[field.flag]),
        field.urlDraft ? () => s.indexerDrafts[field.urlDraft] : null
      ),
      config: { cfg, setting: field.setting, flag: field.flag },
      hint: field.hint,
      docsUrl: field.docs,
      docsLabel: field.docsLabel,
    }));
  });

  const newznabUrlInput = el("input", {
    class: "v6-input", type: "text", value: s.indexerDrafts.newznabUrl || "",
    placeholder: "http://127.0.0.1:9117/api/v2.0/indexers/all/results/torznab",
    oninput: (e) => { s.indexerDrafts.newznabUrl = e.target.value; },
  });
  const prowlarrUrlInput = el("input", {
    class: "v6-input", type: "text", value: s.indexerDrafts.prowlarrUrl || "",
    placeholder: "http://127.0.0.1:9696",
    oninput: (e) => { s.indexerDrafts.prowlarrUrl = e.target.value; },
  });

  const playerSelect = el("select", { class: "v6-input" },
    ...Object.entries(PLAYER_LABELS).map(([value, label]) => el("option", { value, text: label, selected: s.player === value }))
  );
  playerSelect.addEventListener("change", () => { s.player = playerSelect.value; render(); });

  const pathInput = el("input", {
    class: "v6-input", type: "text", value: s.playerPaths[s.player] || "",
    placeholder: "Path executable atau klik Browse",
    oninput: (e) => { s.playerPaths[s.player] = e.target.value; },
  });
  const customArgs = el("input", {
    class: "v6-input", type: "text", value: s.customArgs || "",
    placeholder: "--fullscreen (opsional)",
    oninput: (e) => { s.customArgs = e.target.value; },
  });
  const detectedChips = detected.length
    ? el("div", { class: "v6-chips" }, ...detected.map((p) => el("button", {
      class: "v6-chip", type: "button", text: `${p.label}${p.path ? " · terdeteksi" : ""}`, title: p.path || "",
      onclick: () => {
        const type = ["vlc", "mpv", "custom"].includes(p.type) ? p.type : "custom";
        s.player = type;
        s.playerPaths[type] = p.path;
        render();
        toast(`Player dipakai: ${p.label}`);
      },
    })))
    : el("p", { class: "v6-panel__note", text: "Tidak ada media player standar yang terdeteksi." });

  const detectPlayers = async (e) => {
    const btn = e.currentTarget;
    try {
      await runAsyncAction(btn, async () => {
        const data = await api("/api/players/detect");
        s.data.detected_players = Array.isArray(data.players) ? data.players : [];
        s.data.default_paths = data.default_paths || s.data.default_paths;
        const count = s.data.detected_players.length;
        toast(count ? `${count} media player terdeteksi` : "Tidak ada player standar; tempel path manual");
        render();
      }, { busyText: "Mendeteksi..." });
    } catch (err) {
      toast(err.message);
    }
  };

  const scanArea = el("textarea", {
    class: "v6-input v6-textarea", rows: 4, spellcheck: "false",
    placeholder: "E:\\Media\\Movies\nD:\\Series",
    oninput: (e) => { s.localPaths = e.target.value; },
  });
  scanArea.value = s.localPaths;

  const downloadInput = el("input", {
    class: "v6-input", type: "text", value: s.downloadPath || "",
    placeholder: s.downloadDefault ? `Default: ${s.downloadDefault}` : "Path absolut folder tujuan",
    oninput: (e) => { s.downloadPath = e.target.value; },
  });
  const downloadHint = s.downloadDefault
    ? `Kosongkan untuk memakai default: ${s.downloadDefault}. Folder dibuat otomatis bila induknya ada.`
    : "Gunakan path absolut. Folder dibuat otomatis bila induknya ada.";

  host.append(dashWrap(
    dashHead(
      "Pengaturan",
      "API key, indexer, pemutar, dan penyimpanan dalam satu layar.",
      [makeSaveBtn()]
    ),
    dashGrid(
      dashCol(
        settingsPanel(ctx, "API keys", "Nilai tersimpan hanya ditampilkan tersamarkan. Kolom kosong berarti key lama dipertahankan. Tautan \u2197 membuka halaman resmi tempat key dibuat.", keyFields)
      ),
      dashCol(
        settingsPanel(ctx, "Indexer terkonfigurasi", "URL dan API key dibaca server, jadi key tidak pernah dikirim ke browser. Isi URL dan API key berdua.", [
          settingsField(
            "URL Newznab / Jackett",
            newznabUrlInput,
            "Contoh Newznab: https://indexer.example/api · Contoh Jackett: http://127.0.0.1:9117/api/v2.0/indexers/all/results/torznab"
          ),
          settingsField(
            "URL Prowlarr",
            prowlarrUrlInput,
            "Base URL Prowlarr tanpa /api, misalnya http://127.0.0.1:9696. API key diisi di panel API keys."
          ),
        ]),
        indexerHealthPanel(ctx),
        settingsPanel(ctx, "Lingkungan runtime", "Set TBH_HOST=0.0.0.0 untuk akses LAN atau TBH_DATA_DIR untuk volume Docker.", [
          el("div", { class: "v6-kv" },
            el("span", { text: "Platform" }), el("strong", { text: `${env.os_platform || "-"} (${env.arch || "-"})` }),
            el("span", { text: "Python" }), el("strong", { text: env.python_version || "-" }),
            el("span", { text: "Mode" }), el("strong", { text: `${env.is_headless ? "Headless" : "Desktop"}${env.is_docker ? " · Docker" : ""}` }),
            el("span", { text: "FFprobe" }), el("strong", { text: env.ffprobe_available ? "Terpasang" : "Tidak ada" }),
            el("span", { text: "FFmpeg" }), el("strong", { text: env.ffmpeg_available ? "Terpasang" : "Tidak ada" }),
            el("span", { text: "MPV" }), el("strong", { text: env.mpv_available ? "Terpasang" : "Tidak ada" }),
            el("span", { text: "Bind host" }), el("strong", { text: `${env.host || "127.0.0.1"}:${env.port || 5050}` }),
            el("span", { text: "Akses LAN" }),
            env.lan_url
              ? el("a", { href: env.lan_url, target: "_blank", rel: "noopener noreferrer", text: env.lan_url })
              : el("strong", { text: "-" }),
            el("span", { text: "Data dir" }), el("strong", { text: env.data_dir || "-" })
          )
        ])
      ),
      dashCol(
        settingsPanel(ctx, "Media player", "Player dan path executable yang dipakai saat memutar media.", [
          settingsField("Pilihan player", playerSelect),
          settingsField("Executable path", el("div", { class: "v6-inline" }, pathInput,
            el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Browse", onclick: () => browsePlayerPath(ctx) }),
            el("button", {
              class: "v6-btn v6-btn--sm", type: "button", text: "Browser server",
              onclick: () => openFsBrowser(ctx, "file", (path) => {
                s.playerPaths[s.player] = path;
                render();
                toast(`Path player dipilih: ${path}`);
              }),
            }),
            el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Reset", onclick: () => { const defaults = s.data.default_paths || {}; s.playerPaths[s.player] = defaults[s.player] || ""; render(); } })
          )),
          s.player === "custom" ? settingsField("Argumen tambahan", customArgs) : null,
          el("div", { class: "v6-inline" },
            el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Deteksi player", onclick: detectPlayers }),
            detectedChips
          ),
        ]),
        settingsPanel(ctx, "Folder unduhan lokal (yt-dlp/aria2c)", "Satu folder tujuan untuk unduhan Discovery Hub dan Roxxy. Path divalidasi di server sebelum disimpan.", [
          settingsField("Folder tujuan", el("div", { class: "v6-inline" }, downloadInput,
            el("button", {
              class: "v6-btn v6-btn--sm", type: "button", text: "Browser server",
              onclick: () => openFsBrowser(ctx, "dir", (path) => {
                s.downloadPath = path;
                render();
                toast(`Folder unduhan dipilih: ${path}`);
              }),
            }),
            el("button", {
              class: "v6-btn v6-btn--sm", type: "button", text: "Pakai default",
              onclick: () => {
                s.downloadPath = "";
                render();
              },
            })
          ), downloadHint),
        ]),
        settingsPanel(ctx, "Pemindaian lokal & subtitle", "Path folder yang dipindai dan preferensi subtitle dua bahasa.", [
          settingsField("Folder pemindaian lokal", scanArea, "Satu path per baris. Dipakai tombol Scan Lokal."),
          el("div", { class: "v6-inline" },
            el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "+ Browse Folder", onclick: () => browseLocalFolder(ctx) }),
            el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Browser server", onclick: () => openFsBrowser(ctx, "dir", (path) => addLocalScanPath(ctx, path)) })
          ),
          el("label", { class: "v6-toggle-row" },
            el("input", { type: "checkbox", checked: s.indonesian, onchange: (e) => { s.indonesian = e.target.checked; } }),
            el("span", { text: "Aktifkan pencarian subtitle Indonesia" })
          ),
          el("p", { class: "v6-panel__note", text: `Subtitle — Complete ${numberLabel((s.data.subtitle_language_stats || {}).complete || 0)} · Ready ${numberLabel((s.data.subtitle_language_stats || {}).ready || 0)} · Partial ${numberLabel((s.data.subtitle_language_stats || {}).partial || 0)}` }),
        ]),
        settingsDbPanel(ctx)
      )
    )
  ));
}
