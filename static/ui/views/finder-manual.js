/* Adult Finder direct-availability panel.
 *
 * This module owns the optional v6-manual flow only. The parent Discovery
 * controller injects state, API policy, shared DOM helpers, and adult labels;
 * the mainstream/adult Finder view remains in gui-v6.js.
 */
import { downloadRequest } from "../core/discovery/download.js";

export function finderAvailabilityMeta(ctx, row) {
  const { formatBytes, numberLabel } = ctx;
  const parts = [];
  const score = Number(row.match_score);
  if (row.match_score != null && Number.isFinite(score) && score > 0) {
    parts.push(`Kecocokan ${Math.round(Math.min(1, score) * 100)}%`);
  }
  if (Array.isArray(row.sources) && row.sources.length) parts.push(row.sources.join(", "));
  else if (row.indexer_label) parts.push(row.indexer_label);
  if (row.size_bytes) parts.push(formatBytes(row.size_bytes));
  if (row.seeders != null) parts.push(`Seed ${numberLabel(row.seeders)}`);
  if (row.leechers != null) parts.push(`Leech ${numberLabel(row.leechers)}`);
  if (row.published) parts.push(String(row.published).slice(0, 10));
  return parts.join(" · ");
}

export function finderAvailabilityRow(ctx, row, mode, av) {
  const { el, sourceFactsNode, sourceLinkNode, formatBytes, numberLabel } = ctx;
  const key = `${row.kind}:${row.hash}:${mode}`;
  const sent = av.sent.has(key);
  const sending = av.sending === key;
  const label = sent
    ? "Terkirim"
    : sending
      ? "Mengirim..."
      : row.kind === "usenet"
        ? "Kirim NZB"
        : mode === "cached" ? "Kirim cached" : "Kirim uncached";
  return el("div", { class: "v6-availability__row" },
    el("div", { class: "v6-availability__copy" },
      el("strong", { class: "v6-availability__title", text: row.title || "Sumber" }),
      el("span", { class: "v6-panel__note", text: finderAvailabilityMeta(ctx, row) }),
      sourceFactsNode(row, { bytesLabel: formatBytes, numberLabel }),
      sourceLinkNode(row)
    ),
    el("button", {
      class: "v6-btn v6-btn--sm" + (mode === "cached" && !sent ? " v6-btn--primary" : ""),
      type: "button",
      text: label,
      disabled: sent || Boolean(av.sending),
      onclick: () => av.onSend(row, mode),
    })
  );
}

export function finderAvailabilityGroup(ctx, title, note, rows, mode, av) {
  const { el, numberLabel } = ctx;
  if (!Array.isArray(rows) || !rows.length) return null;
  return el("section", { class: "v6-availability__group" },
    el("div", { class: "v6-availability__group-head" },
      el("h4", { class: "v6-availability__group-title", text: `${title} (${numberLabel(rows.length)})` }),
      note ? el("span", { class: "v6-panel__note", text: note }) : null
    ),
    ...rows.map((row) => finderAvailabilityRow(ctx, row, mode, av))
  );
}

// Prowlarr and Jackett are queried in a second stage after the public
// indexers, so their rows are grouped separately inside the uncached bucket.
const CONFIGURED_SOURCE_NAMES = new Set(["prowlarr", "newznab"]);
const STAGE2_SOURCE_LABELS = { prowlarr: "Prowlarr", newznab: "Newznab (Jackett)" };

function rowSources(row) {
  if (Array.isArray(row && row.sources) && row.sources.length) return row.sources;
  const label = (row && (row.indexer_label || row.source)) || "";
  return label ? [label] : [];
}

function isConfiguredOnlyRow(row) {
  const sources = rowSources(row);
  return sources.length > 0
    && sources.every((name) => CONFIGURED_SOURCE_NAMES.has(String(name || "").trim().toLowerCase()));
}

export function stage2SourceLabel(stage2) {
  const ids = Array.isArray(stage2 && stage2.indexers) ? stage2.indexers : [];
  const labels = ids.map((id) => STAGE2_SOURCE_LABELS[String(id || "").toLowerCase()] || String(id || ""));
  return labels.filter(Boolean).join(" + ") || "Prowlarr / Jackett";
}

export function finderAvailabilitySubgroup(ctx, title, note, rows, mode, av) {
  const { el, numberLabel } = ctx;
  if (!Array.isArray(rows) || !rows.length) return null;
  return el("details", { class: "v6-availability__subgroup", open: true },
    el("summary", {
      class: "v6-availability__subgroup-summary",
      text: `${title} (${numberLabel(rows.length)})`,
    }),
    note ? el("p", { class: "v6-panel__note", text: note }) : null,
    ...rows.map((row) => finderAvailabilityRow(ctx, row, mode, av))
  );
}

const AVAILABILITY_BUCKETS = ["cached", "uncached", "unknown"];
const BUCKET_RANK = { cached: 0, uncached: 1, unknown: 2 };

function mergeSearchStates(base, extra) {
  const seen = { torrent: new Set(), nzb: new Set() };
  const merge = (name) => {
    const rows = [];
    for (const payload of [base, extra]) {
      for (const row of ((payload && payload.search && payload.search[name]) || [])) {
        const key = `${row && (row.id || row.provider)}:${row && row.status}`;
        if (seen[name].has(key)) continue;
        seen[name].add(key);
        rows.push(row);
      }
    }
    return rows;
  };
  return {
    torrent: merge("torrent"),
    nzb: merge("nzb"),
    errors: [
      ...(((base.search || {}).errors) || []),
      ...(((extra.search || {}).errors) || []),
    ],
  };
}

/**
 * Combine the stage-1 (public indexers) payload with the stage-2
 * (Prowlarr/Jackett) payload into one availability view.
 *
 * Buckets are keyed by infohash so an overlap keeps a single row, prefers the
 * strongest quality bucket (cached > uncached > unknown), merges the source
 * labels, and keeps the highest seed count.
 */
export function mergeAvailability(base, extra) {
  if (!base) return extra || null;
  if (!extra || extra.ok === false) return base;
  const rows = new Map();
  for (const payload of [base, extra]) {
    const torrents = (payload && payload.torrents) || {};
    for (const bucket of AVAILABILITY_BUCKETS) {
      for (const row of torrents[bucket] || []) {
        if (!row || !row.hash) continue;
        const key = `${row.kind || "torrent"}:${row.hash}`;
        const existing = rows.get(key);
        if (!existing) {
          rows.set(key, { bucket, row: { ...row, sources: [...rowSources(row)] } });
          continue;
        }
        if (BUCKET_RANK[bucket] < BUCKET_RANK[existing.bucket]) existing.bucket = bucket;
        if (Array.isArray(row.sources) && row.sources.length) {
          existing.row.sources = [...new Set([...existing.row.sources, ...row.sources])];
        }
        for (const field of ["seeders", "leechers"]) {
          if (row[field] != null && (existing.row[field] == null || row[field] > existing.row[field])) {
            existing.row[field] = row[field];
          }
        }
        if (row.match_score != null
          && (existing.row.match_score == null || row.match_score > existing.row.match_score)) {
          existing.row.match_score = row.match_score;
        }
      }
    }
  }
  const torrents = { cached: [], uncached: [], unknown: [] };
  rows.forEach(({ bucket, row }) => torrents[bucket].push(row));
  for (const bucket of AVAILABILITY_BUCKETS) {
    torrents[bucket] = torrents[bucket]
      .slice()
      .sort((a, b) => (b.seeders ?? -1) - (a.seeders ?? -1));
  }

  const nzbByKey = new Map();
  for (const payload of [base, extra]) {
    for (const row of (payload && payload.nzb) || []) {
      if (!row) continue;
      const key = row.hash || `${row.indexer}:${row.nzb_item_id}`;
      if (!nzbByKey.has(key)) nzbByKey.set(key, row);
    }
  }
  const nzb = [...nzbByKey.values()];

  const counts = {
    cached: torrents.cached.length,
    uncached: torrents.uncached.length,
    unknown: torrents.unknown.length,
    nzb: nzb.length,
    filtered: Number(((base.counts || {}).filtered) || 0)
      + Number(((extra.counts || {}).filtered) || 0),
  };

  const cacheParts = [base.cache, extra.cache].filter(Boolean);
  const cache = cacheParts.length
    ? {
      ok: cacheParts.every((part) => part.ok !== false),
      checked: cacheParts.reduce((sum, part) => sum + Number(part.checked || 0), 0),
      cached: cacheParts.reduce((sum, part) => sum + Number(part.cached || 0), 0),
      ...(cacheParts.find((part) => part.http_status)
        ? { http_status: cacheParts.find((part) => part.http_status).http_status }
        : {}),
    }
    : base.cache;

  const baseAttempts = Array.isArray(base.query_attempts) ? base.query_attempts : [];
  const extraAttempts = Array.isArray(extra.query_attempts) ? extra.query_attempts : [];
  const hasResults = counts.cached + counts.uncached + counts.unknown + counts.nzb > 0;

  return {
    ...base,
    stage: "merged",
    torrents,
    nzb,
    counts,
    cache,
    recommended_order: [
      { id: "torbox_cached", rank: 1, label: "Cached TorBox", count: counts.cached },
      { id: "nzb", rank: 2, label: "NZB lengkap", count: counts.nzb },
      { id: "torrent_uncached", rank: 3, label: "Torrent uncached", count: counts.uncached },
    ],
    matched_query: hasResults
      ? (base.matched_query || extra.matched_query || base.matched_query)
      : (extra.matched_query || base.matched_query),
    query_attempts: extraAttempts.length > baseAttempts.length ? extraAttempts : baseAttempts,
    search: mergeSearchStates(base, extra),
    elapsed_ms: Number(base.elapsed_ms || 0) + Number(extra.elapsed_ms || 0),
    message: base.message || extra.message || "",
    stage2: extra.stage2 || base.stage2 || null,
  };
}

function finderAvailabilityUncachedGroup(ctx, rows, av) {
  const { el, numberLabel } = ctx;
  if (!Array.isArray(rows) || !rows.length) return null;
  const indexerRows = rows.filter((row) => !isConfiguredOnlyRow(row));
  const configuredRows = rows.filter((row) => isConfiguredOnlyRow(row));
  return el("section", { class: "v6-availability__group" },
    el("div", { class: "v6-availability__group-head" },
      el("h4", {
        class: "v6-availability__group-title",
        text: `3 · Torrent uncached (${numberLabel(rows.length)})`,
      }),
      el("span", { class: "v6-panel__note", text: "TorBox akan mengunduh dari swarm." })
    ),
    finderAvailabilitySubgroup(ctx, "Aplikasi Indexer", "Indexer publik dan API key langsung.", indexerRows, "uncached", av),
    finderAvailabilitySubgroup(ctx, "Prowlarr / Jackett", "Hasil tahap 2 dari Prowlarr atau Jackett.", configuredRows, "uncached", av)
  );
}

function finderStage2Note(ctx, av) {
  const { el, numberLabel } = ctx;
  const stage2 = av.stage2;
  if (!stage2) return null;
  if (!stage2.configured) {
    if (stage2.state === "skipped") {
      return el("p", {
        class: "v6-panel__note",
        text: "Prowlarr/Jackett tidak aktif (URL atau API key belum diisi), jadi tahap 2 dilewati tanpa panggilan pencarian.",
      });
    }
    return null;
  }
  const label = stage2SourceLabel(stage2);
  if (stage2.state === "running") {
    return el("p", {
      class: "v6-panel__note v6-availability__stage",
      text: `Tahap 2 berjalan: ${label} sedang mencari di semua indexer aktif. Hasil tahap 1 sudah bisa dipakai; baris baru akan ditambahkan otomatis.`,
    });
  }
  if (stage2.state === "error") {
    return el("p", {
      class: "v6-panel__note v6-availability__stage",
      text: `Tahap 2 (${label}) gagal: ${stage2.error || "tidak diketahui"}. Hasil tahap 1 tetap ditampilkan.`,
    });
  }
  if (stage2.state === "done") {
    return el("p", {
      class: "v6-panel__note",
      text: `Tahap 2 selesai: ${label} diperiksa dalam ${numberLabel(stage2.elapsed_ms || 0)} ms.`,
    });
  }
  return null;
}

export function finderAvailabilityPanel(ctx, av) {
  const { el, numberLabel } = ctx;
  const box = el("section", { class: "v6-availability" },
    el("div", { class: "v6-section-head" },
      el("h3", { class: "v6-section-title", text: av.label || "Ketersediaan TorBox" }),
      av.data ? el("span", {
        class: "v6-panel__note",
        text: av.data.cache_state && av.data.cache_state.hit
          ? `cache · ${numberLabel(av.data.cache_state.age_seconds || 0)} dtk`
          : `${numberLabel(av.data.elapsed_ms || 0)} ms`,
      }) : null
    )
  );
  if (av.loading) {
    box.append(el("p", {
      class: "v6-panel__note",
      text: "Tahap 1: mencari indexer publik dan memeriksa status cache TorBox...",
    }));
    return box;
  }
  if (av.error) {
    box.append(
      el("p", { class: "v6-panel__note", text: av.error }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Coba lagi",
        onclick: () => av.onCheck(false),
      })
    );
    return box;
  }
  if (!av.data) {
    box.append(
      el("p", {
        class: "v6-panel__note",
        text: "Cari sumber di indexer torrent/NZB publik dan cek cache TorBox. Metadata dan cover dibaca dari halaman rilis; tidak ada media yang diunduh dari sini.",
      }),
      el("button", {
        class: "v6-btn v6-btn--primary", type: "button",
        text: "Cek ketersediaan TorBox", onclick: () => av.onCheck(false),
      })
    );
    return box;
  }

  const data = av.data;
  const counts = data.counts || {};
  const chips = [
    ["Cached", counts.cached || 0],
    ["Uncached", counts.uncached || 0],
    ...(counts.unknown ? [["Unknown", counts.unknown]] : []),
    ["NZB", counts.nzb || 0],
  ];
  box.append(el("div", { class: "v6-tagrow" },
    ...chips.map(([label, value]) => el("span", {
      class: "v6-tag", text: `${label}: ${numberLabel(value)}`,
    }))
  ));
  const order = Array.isArray(data.recommended_order) ? data.recommended_order : [];
  if (order.length) {
    box.append(el("p", {
      class: "v6-panel__note",
      text: "Urutan rekomendasi sumber: "
        + order
          .slice()
          .sort((a, b) => (a.rank || 0) - (b.rank || 0))
          .map((row) => `${numberLabel(row.rank || 0)}. ${row.label || row.id}`
            + (typeof row.count === "number" ? ` (${numberLabel(row.count)})` : ""))
          .join(" → ")
        + ". Trailer/sampel tidak dihitung sebagai video penuh.",
    }));
  }
  if (data.cache && data.cache.ok === false) {
    box.append(el("p", {
      class: "v6-panel__note",
      text: `Status cache TorBox tidak dapat diverifikasi${data.cache.http_status ? ` (HTTP ${data.cache.http_status})` : ""}. Torrent tetap bisa dikirim sebagai uncached.`,
    }));
  } else if (data.cache && data.cache.checked) {
    box.append(el("p", {
      class: "v6-panel__note",
      text: `${numberLabel(data.cache.cached)} dari ${numberLabel(data.cache.checked)} torrent cocok sudah cached di TorBox.`,
    }));
  }
  if (data.cache_state && data.cache_state.hit) {
    box.append(el("p", {
      class: "v6-panel__note",
      text: `Hasil dari cache lokal (${numberLabel(data.cache_state.age_seconds || 0)} detik). Tekan Periksa ulang untuk status terbaru.`,
    }));
  }
  const stage2Note = finderStage2Note(ctx, av);
  if (stage2Note) box.append(stage2Note);
  if (data.message) box.append(el("p", { class: "v6-panel__note", text: data.message }));
  const attempts = Array.isArray(data.query_attempts) ? data.query_attempts : [];
  if (attempts.length > 1) {
    box.append(el("p", {
      class: "v6-panel__note",
      text: "Percobaan kata kunci: "
        + attempts
          .map((row, index) => `${index + 1}. «${row.query}»${row.broadened ? " (diperlonggar)" : ""}`)
          .join(" → ")
        + ".",
    }));
  }

  const groups = [
    finderAvailabilityGroup(ctx, "1 · Cached di TorBox", "Paling cepat: langsung tersedia di akun TorBox.", data.torrents.cached, "cached", av),
    finderAvailabilityGroup(ctx, "2 · NZB lengkap", "Usenet lewat TorBox; file NZB diambil dari indexer.", data.nzb, "nzb", av),
    finderAvailabilityUncachedGroup(ctx, data.torrents.uncached, av),
    finderAvailabilityGroup(ctx, "Status cache tidak diketahui", "Kirim sebagai uncached bila ingin tetap mencoba.", data.torrents.unknown, "uncached", av),
  ].filter(Boolean);
  if (groups.length) box.append(...groups);
  else {
    const stage2Running = Boolean(av.stage2 && av.stage2.state === "running");
    box.append(el("p", {
      class: "v6-panel__note",
      text: stage2Running
        ? "Tahap 1 belum menemukan sumber yang cocok. Tahap 2 (Prowlarr/Jackett) masih berjalan dan hasilnya akan ditambahkan otomatis."
        : "Tidak ada sumber yang cocok di indexer publik. Coba periksa ulang beberapa saat lagi.",
    }));
  }
  box.append(el("button", {
    class: "v6-btn v6-btn--sm", type: "button", text: "Periksa ulang",
    disabled: Boolean(av.sending), onclick: () => av.onCheck(true),
  }));
  return box;
}

export async function finderSendSource(ctx, row, mode, av, release, repaint) {
  const { api, confirmDialog, jsonBody, toast } = ctx;
  if (!row || av.sending) return;
  const detail = release || {};
  const kind = row.kind === "usenet" ? "usenet" : "torrent";
  const label = kind === "usenet" ? "NZB" : mode === "cached" ? "cached" : "uncached";
  if (!await confirmDialog({
    title: "Kirim ke TorBox",
    message: `Kirim "${row.title || detail.title || "rilis"}" ke TorBox sebagai ${label}?`,
    confirmLabel: "Kirim",
    danger: false,
  })) return;
  const key = `${row.kind}:${row.hash}:${mode}`;
  av.sending = key;
  repaint();
  try {
    const request = downloadRequest(kind, {
      magnet: row.magnet,
      nzbIndexer: row.indexer,
      nzbItemId: row.nzb_item_id,
      cacheMode: mode === "cached" ? "cached" : "uncached",
      title: row.title || detail.title || "Adults Media Finder",
      category: detail.category === "jav" || detail.metadata_endpoint === "jav" ? "jav" : "english_adult",
      posterUrl: detail.poster_url || detail.thumb || "",
      deleteRemoteOnReplace: true,
    });
    const data = await api(request.endpoint, jsonBody(request.body));
    av.sent.add(key);
    toast(data.message || "Dikirim ke TorBox Cloud.");
  } catch (err) {
    const extra = err.data || {};
    const hint = extra.premium
      ? "Key NZBFinder hanya aktif untuk akun premium."
      : kind === "usenet"
        ? "Coba sumber NZB lain atau torrent alternatif di daftar."
        : "Coba magnet lain atau periksa status TorBox.";
    toast(`Gagal mengirim ke TorBox: ${err.message} ${hint}`);
  } finally {
    av.sending = "";
    repaint();
  }
}

export async function runManualAvailability(ctx, force) {
  const { state, api, toast, render } = ctx;
  const m = state.discover.finder.manual;
  const q = m.q.trim();
  if (q.length < 2) {
    toast("Kata kunci minimal 2 karakter.");
    return;
  }
  if (m.loading) return;
  rememberQuery(q);
  const key = `${q}|${m.content}`;
  if (m.requestKey !== key) {
    m.sent = new Set();
    m.data = null;
  }
  m.requestKey = key;
  m.loading = true;
  m.error = "";
  m.stage2 = null;
  render();
  // Stage 2 runs after stage 1 has cleared `loading`, so a second search can
  // start while it is still in flight. The run id makes the older run drop its
  // late response instead of overwriting the newer one.
  const runId = (m.runId || 0) + 1;
  m.runId = runId;
  const current = () => m.requestKey === key && m.runId === runId;
  const params = new URLSearchParams({ q, content: m.content });
  if (force) params.set("force", "1");
  const loadStage = async (stage) => {
    const stageParams = new URLSearchParams(params);
    stageParams.set("stage", stage);
    return api(`/api/adult/availability/search?${stageParams.toString()}`);
  };
  try {
    // Stage 1: public indexers. Render as soon as they answer so the user can
    // already send a source while Prowlarr/Jackett is still working.
    const base = await loadStage("local");
    if (!current()) return;
    m.data = base;
    m.loading = false;
    const summary = base.stage2 || {};
    m.stage2 = { ...summary, state: summary.configured ? "running" : "skipped" };
    render();
    if (!summary.configured) return;

    // Stage 2: Prowlarr/Jackett only, and only when configured. The result is
    // merged into the stage-1 view so the quality order stays intact.
    try {
      const extra = await loadStage("configured");
      if (!current()) return;
      m.data = mergeAvailability(base, extra);
      m.stage2 = {
        ...summary,
        state: extra.ok === false ? "error" : "done",
        error: extra.ok === false ? (extra.error || "Tahap 2 gagal.") : "",
        elapsed_ms: extra.elapsed_ms || 0,
      };
    } catch (err) {
      if (!current()) return;
      m.stage2 = { ...summary, state: "error", error: err.message };
    }
    render();
  } catch (err) {
    if (!current()) return;
    m.error = err.message;
  } finally {
    if (current()) {
      m.loading = false;
      render();
    }
  }
}

function finderManualGuide(ctx) {
  const { el, state } = ctx;
  const m = state.discover.finder.manual;
  const tips = [
    "JAV: ketik kode rilis seperti MIDV-123, MIDV_123, atau MIDV123. Bila tidak ada hasil, pencarian otomatis diulang tanpa tanda hubung.",
    "Judul yang diawali kode (mis. \"SIVR-544 Judul Panjang\") juga dicari memakai kodenya saja.",
    "English adult: pakai judul scene apa adanya; tag kualitas seperti 1080p atau XXX tidak perlu ditulis.",
    "Studio atau nama situs boleh jadi kata kunci tambahan bila judul terlalu umum, mis. \"Brazzers coffee morning\".",
    "Tempel judul atau kode saja, bukan URL. Pemisah kata cukup spasi dan tanda baca sederhana.",
    "Persentase kecocokan pada tiap hasil menunjukkan kedekatan judul indexer dengan kata kunci Anda.",
    "Pencarian berjalan dua tahap: indexer publik tampil lebih dulu, lalu Prowlarr/Jackett ditambahkan otomatis di tahap 2 bila URL dan API key-nya aktif.",
    "Indexer yang aktif: 1337x, BTDigg, TorrentsCSV, Knaben, APIBay, Sukebei, plus NZBGeek/NZBFinder/Newznab/Prowlarr jika API key diisi di Pengaturan.",
  ];
  // #27: an empty panel above ~480px of dead space looked unfinished. The guide
  // starts open while there is nothing to read yet and steps aside once a result
  // exists; an explicit toggle wins from then on.
  const open = m.guideOpen != null
    ? Boolean(m.guideOpen)
    : !(m.data || m.loading || m.error);
  const details = el("details", { class: "v6-manual__guide", open: open ? true : null });
  details.addEventListener("toggle", () => { m.guideOpen = details.open; });
  details.append(
    el("summary", { class: "v6-manual__guide-summary", text: "Panduan kata kunci & indexer" }),
    el("ul", { class: "v6-manual__tips" },
      ...tips.map((text) => el("li", { text }))
    )
  );
  return details;
}

const MANUAL_RECENT_KEY = "tbh_manual_recent_v1";
const MANUAL_RECENT_MAX = 5;
/* Shown until the user has searched once: three shapes of a valid query say
 * more about the accepted format than repeating the rule in prose (#27). */
const MANUAL_EXAMPLES = ["MIDV-123", "SIVR-544", "Brazzers coffee morning"];

export function loadRecentQueries() {
  try {
    const raw = JSON.parse(localStorage.getItem(MANUAL_RECENT_KEY) || "[]");
    if (!Array.isArray(raw)) return [];
    return raw
      .filter((query) => typeof query === "string" && query.trim().length >= 2)
      .slice(0, MANUAL_RECENT_MAX);
  } catch (_) {
    return [];
  }
}

function rememberQuery(query) {
  const value = String(query || "").trim();
  if (value.length < 2) return loadRecentQueries();
  const next = [
    value,
    ...loadRecentQueries().filter((old) => old.toLowerCase() !== value.toLowerCase()),
  ].slice(0, MANUAL_RECENT_MAX);
  try {
    localStorage.setItem(MANUAL_RECENT_KEY, JSON.stringify(next));
  } catch (_) {
    /* Mode privat: riwayat hanya berlaku selama sesi ini. */
  }
  return next;
}

function manualRecentRow(ctx, onPick) {
  const { el } = ctx;
  const recent = loadRecentQueries();
  const examples = recent.length === 0;
  const items = examples ? MANUAL_EXAMPLES : recent;
  return el("div", { class: "v6-manual__recent" },
    el("span", {
      class: "v6-filter__label",
      text: examples ? "Contoh kata kunci" : "Pencarian terakhir",
    }),
    el("div", { class: "v6-chips" },
      ...items.map((query) => el("button", {
        class: "v6-chip",
        type: "button",
        text: query,
        title: examples ? `Isi kolom dengan "${query}"` : `Cari ulang "${query}"`,
        onclick: () => onPick(query, examples),
      }))
    )
  );
}

export function finderManualNode(ctx) {
  const { state, el, numberLabel, finderContentLabel, render } = ctx;
  const f = state.discover.finder;
  const m = f.manual;
  const details = el("details", {
    class: "v6-manual",
    open: m.open ? true : null,
  });
  details.addEventListener("toggle", () => { m.open = details.open; });
  const summary = el("summary", { class: "v6-manual__summary" },
    el("span", { text: "Cek ketersediaan langsung" }),
    m.data
      ? el("span", {
        class: "v6-panel__note",
        text: ` · ${numberLabel((m.data.counts || {}).cached || 0)} cached`,
      })
      : null
  );
  const body = el("div", { class: "v6-manual__body" });
  const input = el("input", {
    class: "v6-input", type: "search", value: m.q,
    placeholder: "Judul rilis atau kode JAV, mis. MIDV-123",
    "aria-label": "Kata kunci ketersediaan TorBox",
    style: "flex:1 1 260px",
  });
  input.addEventListener("input", () => {
    m.q = input.value;
    if (m.loading) m.requestKey = "";
  });
  const contentRow = el("div", { class: "v6-chips" });
  [["all", "Semua"], ["english_adult", finderContentLabel("english_adult")], ["jav", finderContentLabel("jav")]]
    .forEach(([key, label]) => {
      contentRow.append(el("button", {
        class: "v6-chip" + (m.content === key ? " is-active" : ""),
        type: "button", text: label,
        "aria-pressed": m.content === key ? "true" : "false",
        onclick: () => {
          m.content = key;
          m.data = null;
          m.stage2 = null;
          m.error = "";
          m.requestKey = "";
          render();
        },
      }));
    });
  const form = el("form", {
    class: "v6-manual__form",
    onsubmit: (event) => {
      event.preventDefault();
      m.q = input.value;
      runManualAvailability(ctx, false);
    },
  },
    input,
    el("button", {
      class: "v6-btn v6-btn--primary", type: "submit",
      text: m.loading ? "Mencari..." : "Cek ketersediaan",
      disabled: m.loading,
    })
  );
  body.append(
    el("p", {
      class: "v6-panel__note",
      text: "Masukkan judul atau kode rilis yang belum ada di katalog, misalnya MIDV-123 atau nama scene apa adanya. Hanya teks, bukan URL; hasil cached, uncached, dan NZB bisa langsung dikirim ke TorBox. Bila tidak ada hasil, pencarian diulang dengan variasi kata kunci yang lebih longgar.",
    }),
    form,
    el("div", { class: "v6-filter" },
      el("span", { class: "v6-filter__label", text: "Jenis konten" }),
      contentRow
    ),
    manualRecentRow(ctx, (query, examplesOnly) => {
      input.value = query;
      m.q = query;
      if (examplesOnly) {
        input.focus();
        return;
      }
      runManualAvailability(ctx, false);
    }),
    finderManualGuide(ctx)
  );
  const av = {
    loading: m.loading, sending: m.sending, error: m.error, data: m.data,
    stage2: m.stage2 || null,
    sent: m.sent,
    label: m.data && m.data.query ? `Ketersediaan TorBox · ${m.data.query}` : "Ketersediaan TorBox",
    onCheck: (force) => runManualAvailability(ctx, Boolean(force)),
    onSend: (row, mode) => finderSendSource(ctx, row, mode, av, (m.data && m.data.release) || {}, render),
  };
  if (m.loading || m.error || m.data) body.append(finderAvailabilityPanel(ctx, av));
  details.append(summary, body);
  return details;
}
