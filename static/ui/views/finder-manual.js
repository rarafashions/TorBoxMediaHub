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
    parts.push(`Match ${Math.round(Math.min(1, score) * 100)}%`);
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
    ? "Sent"
    : sending
      ? "Sending..."
      : row.kind === "usenet"
        ? "Send NZB"
        : mode === "cached" ? "Send cached" : "Send uncached";
  return el("div", { class: "v6-availability__row" },
    el("div", { class: "v6-availability__copy" },
      el("strong", { class: "v6-availability__title", text: row.title || "Source" }),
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

// Same order as `source_priority.PRIORITY` on the server; the GUI contract test
// fails when the two drift apart. DrunkenSlug is the primary adult indexer, then
// TorBox, then the other NZB indexers and the local engines.
export const SOURCE_PRIORITY = [
  ["drunkenslug", "DrunkenSlug"],
  ["torbox_cached", "Cached TorBox"],
  ["torrent_uncached", "Torrent uncached"],
  ["nzb_other", "Other NZB indexers"],
  ["prowlarr", "Prowlarr / Jackett"],
  ["ytdlp", "Local yt-dlp stream"],
  ["aria2c", "Local aria2 download"],
];

function priorityOrder(counts) {
  const source = counts || {};
  return SOURCE_PRIORITY.map(([id, label], index) => ({
    id,
    rank: index + 1,
    label,
    count: Number(source[id] || 0),
  }));
}

function priorityRank(order, id) {
  const row = (Array.isArray(order) ? order : []).find((entry) => entry && entry.id === id);
  return row ? Number(row.rank || 0) : 0;
}

function nzbBuckets(rows) {
  const groups = { drunkenslug: [], nzb_other: [], prowlarr: [] };
  for (const row of Array.isArray(rows) ? rows : []) {
    if (!row) continue;
    const indexer = String(row.indexer || "").toLowerCase();
    if (indexer === "drunkenslug") groups.drunkenslug.push(row);
    else if (indexer === "prowlarr" || indexer === "jackett") groups.prowlarr.push(row);
    else groups.nzb_other.push(row);
  }
  return groups;
}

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
  const nzbGroups = nzbBuckets(nzb);

  const counts = {
    cached: torrents.cached.length,
    uncached: torrents.uncached.length,
    unknown: torrents.unknown.length,
    nzb: nzb.length,
    drunkenslug: nzbGroups.drunkenslug.length,
    nzb_other: nzbGroups.nzb_other.length + nzbGroups.prowlarr.length,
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
    nzb_groups: nzbGroups,
    counts,
    cache,
    release_page_url: base.release_page_url || extra.release_page_url || "",
    release_page_label: base.release_page_label || "Open release page",
    webdl: base.webdl || extra.webdl || "unknown",
    webdl_supported: Boolean(base.webdl_supported || extra.webdl_supported),
    recommended_order: priorityOrder({
      drunkenslug: counts.drunkenslug,
      torbox_cached: counts.cached,
      torrent_uncached: counts.uncached,
      nzb_other: counts.nzb_other,
      prowlarr: nzbGroups.prowlarr.length,
    }),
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

function finderAvailabilityUncachedGroup(ctx, rows, av, rank) {
  const { el, numberLabel } = ctx;
  if (!Array.isArray(rows) || !rows.length) return null;
  const indexerRows = rows.filter((row) => !isConfiguredOnlyRow(row));
  const configuredRows = rows.filter((row) => isConfiguredOnlyRow(row));
  return el("section", { class: "v6-availability__group" },
    el("div", { class: "v6-availability__group-head" },
      el("h4", {
        class: "v6-availability__group-title",
        text: `${rank || 3} · Torrent uncached (${numberLabel(rows.length)})`,
      }),
      el("span", { class: "v6-panel__note", text: "TorBox will download from the swarm." })
    ),
    finderAvailabilitySubgroup(ctx, "Indexers", "Public indexers and direct API keys.", indexerRows, "uncached", av),
    finderAvailabilitySubgroup(ctx, "Prowlarr / Jackett", "Stage 2 results from Prowlarr or Jackett.", configuredRows, "uncached", av)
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
        text: "Prowlarr/Jackett is not active (URL or API key missing), so stage 2 is skipped without a search call.",
      });
    }
    return null;
  }
  const label = stage2SourceLabel(stage2);
  if (stage2.state === "running") {
    return el("p", {
      class: "v6-panel__note v6-availability__stage",
      text: `Stage 2 running: ${label} is searching every active indexer. Stage 1 results are already usable; new rows are added automatically.`,
    });
  }
  if (stage2.state === "error") {
    return el("p", {
      class: "v6-panel__note v6-availability__stage",
      text: `Stage 2 (${label}) failed: ${stage2.error || "unknown"}. Stage 1 results are still shown.`,
    });
  }
  if (stage2.state === "done") {
    return el("p", {
      class: "v6-panel__note",
      text: `Stage 2 done: ${label} checked in ${numberLabel(stage2.elapsed_ms || 0)} ms.`,
    });
  }
  return null;
}

export function finderAvailabilityPanel(ctx, av) {
  const { el, numberLabel } = ctx;
  // The Adults Media Finder is a two-source surface: DrunkenSlug NZB and
  // cached TorBox. The manual Finder keeps the wider indexer list.
  const finderOnly = Boolean(ctx.finderOnly);
  const box = el("section", { class: "v6-availability" },
    el("div", { class: "v6-section-head" },
      el("h3", { class: "v6-section-title", text: av.label || "TorBox availability" }),
      av.data ? el("span", {
        class: "v6-panel__note",
        text: av.data.cache_state && av.data.cache_state.hit
          ? `cache · ${numberLabel(av.data.cache_state.age_seconds || 0)}s`
          : `${numberLabel(av.data.elapsed_ms || 0)} ms`,
      }) : null
    )
  );
  if (av.loading) {
    box.append(el("p", {
      class: "v6-panel__note",
      text: "Stage 1: searching public indexers and checking TorBox cache status...",
    }));
    return box;
  }
  if (av.error) {
    box.append(
      el("p", { class: "v6-panel__note", text: av.error }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Try again",
        onclick: () => av.onCheck(false),
      })
    );
    return box;
  }
  if (!av.data) {
    box.append(
      el("p", {
        class: "v6-panel__note",
        text: finderOnly
          ? "Check DrunkenSlug NZB and TorBox cache status for this release. The Finder only uses DrunkenSlug NZB and cached TorBox."
          : "Search public torrent/NZB indexers and check the TorBox cache. Metadata and covers are read from the release page; no media is downloaded from here.",
      }),
      el("button", {
        class: "v6-btn v6-btn--primary", type: "button",
        text: "Check TorBox availability", onclick: () => av.onCheck(false),
      })
    );
    return box;
  }

  const data = av.data;
  const counts = data.counts || {};
  const order = Array.isArray(data.recommended_order) ? data.recommended_order : [];
  const nzbGroups = data.nzb_groups && typeof data.nzb_groups === "object"
    ? {
      drunkenslug: Array.isArray(data.nzb_groups.drunkenslug) ? data.nzb_groups.drunkenslug : [],
      nzb_other: Array.isArray(data.nzb_groups.nzb_other) ? data.nzb_groups.nzb_other : [],
    }
    : nzbBuckets(data.nzb);
  const chips = finderOnly
    ? [
      ["DrunkenSlug", counts.drunkenslug || 0],
      ["Cached", counts.cached || 0],
    ]
    : [
      ["DrunkenSlug", counts.drunkenslug || 0],
      ["Cached", counts.cached || 0],
      ["Uncached", counts.uncached || 0],
      ...(counts.unknown ? [["Unknown", counts.unknown]] : []),
      ["Other NZB", counts.nzb_other != null ? counts.nzb_other : counts.nzb || 0],
    ];
  box.append(el("div", { class: "v6-tagrow" },
    ...chips.map(([label, value]) => el("span", {
      class: "v6-tag", text: `${label}: ${numberLabel(value)}`,
    }))
  ));
  if (data.release_page_url) {
    box.append(el("div", { class: "v6-tagrow" },
      el("a", {
        class: "v6-btn v6-btn--sm",
        href: data.release_page_url,
        target: "_blank",
        rel: "noopener noreferrer",
        text: data.release_page_label || "Open release page",
      })
    ));
  }
  // WebDL is an action for a supported host, not a ranked download row, so it
  // never appears in the order above. The send button lives in the release
  // detail panel; here the panel only states the capability honestly.
  if (data.webdl_supported) {
    box.append(el("p", {
      class: "v6-panel__note",
      text: "This release page host supports TorBox WebDL. The WebDL send button is in the release detail panel.",
    }));
  }
  if (order.length && !finderOnly) {
    box.append(el("p", {
      class: "v6-panel__note",
      text: "Source recommendation order: "
        + order
          .slice()
          .sort((a, b) => (a.rank || 0) - (b.rank || 0))
          .map((row) => `${numberLabel(row.rank || 0)}. ${row.label || row.id}`
            + (row.count ? ` (${numberLabel(row.count)})` : ""))
          .join(" → ")
        + ". Trailers/samples do not count as a full video.",
    }));
  }
  if (data.cache && data.cache.ok === false) {
    box.append(el("p", {
      class: "v6-panel__note",
      text: finderOnly
        ? `TorBox cache status could not be verified${data.cache.http_status ? ` (HTTP ${data.cache.http_status})` : ""}.`
        : `TorBox cache status could not be verified${data.cache.http_status ? ` (HTTP ${data.cache.http_status})` : ""}. The torrent can still be sent as uncached.`,
    }));
  } else if (data.cache && data.cache.checked) {
    box.append(el("p", {
      class: "v6-panel__note",
      text: `${numberLabel(data.cache.cached)} of ${numberLabel(data.cache.checked)} matching torrents are already cached on TorBox.`,
    }));
  }
  if (data.cache_state && data.cache_state.hit) {
    box.append(el("p", {
      class: "v6-panel__note",
      text: `Results from the local cache (${numberLabel(data.cache_state.age_seconds || 0)} seconds). Press Check again for the latest status.`,
    }));
  }
  const stage2Note = finderStage2Note(ctx, av);
  if (stage2Note) box.append(stage2Note);
  if (data.message) box.append(el("p", { class: "v6-panel__note", text: data.message }));
  const attempts = Array.isArray(data.query_attempts) ? data.query_attempts : [];
  if (attempts.length > 1) {
    box.append(el("p", {
      class: "v6-panel__note",
      text: "Keyword attempts: "
        + attempts
          .map((row, index) => `${index + 1}. «${row.query}»${row.broadened ? " (broadened)" : ""}`)
          .join(" → ")
        + ".",
    }));
  }

  const dsRank = priorityRank(order, "drunkenslug") || 1;
  const cachedRank = priorityRank(order, "torbox_cached") || 2;
  const uncachedRank = priorityRank(order, "torrent_uncached") || 3;
  const otherRank = priorityRank(order, "nzb_other") || 4;
  const dsGroup = finderAvailabilityGroup(
    ctx,
    `${dsRank} · DrunkenSlug`,
    "Primary NZB indexer: one straight shot to the NZB file.",
    nzbGroups.drunkenslug,
    "nzb",
    av
  );
  const cachedGroup = finderAvailabilityGroup(
    ctx,
    `${cachedRank} · Cached on TorBox`,
    "Fastest: already available in the TorBox account.",
    data.torrents.cached,
    "cached",
    av
  );
  const groups = (finderOnly
    ? [dsGroup, cachedGroup]
    : [
      dsGroup,
      cachedGroup,
      finderAvailabilityUncachedGroup(ctx, data.torrents.uncached, av, uncachedRank),
      finderAvailabilityGroup(
        ctx,
        `${otherRank} · Other NZB indexers`,
        "NZBGeek, NZBFinder, Newznab, NZBIndex, and similar.",
        nzbGroups.nzb_other,
        "nzb",
        av
      ),
      finderAvailabilityGroup(ctx, "Cache status unknown", "Send as uncached if you still want to try.", data.torrents.unknown, "uncached", av),
    ]).filter(Boolean);
  if (groups.length) box.append(...groups);
  else if (finderOnly) {
    box.append(el("p", {
      class: "v6-panel__note",
      text: "No DrunkenSlug or cached TorBox source matches this release.",
    }));
  } else {
    const stage2Running = Boolean(av.stage2 && av.stage2.state === "running");
    box.append(el("p", {
      class: "v6-panel__note",
      text: stage2Running
        ? "Stage 1 found no matching source yet. Stage 2 (Prowlarr/Jackett) is still running and its results will be added automatically."
        : "No matching source in the public indexers. Try checking again in a moment.",
    }));
  }
  if (data.auto_add && data.auto_add.note) {
    box.append(el("p", { class: "v6-panel__note", text: String(data.auto_add.note) }));
  }
  box.append(el("button", {
    class: "v6-btn v6-btn--sm", type: "button", text: "Check again",
    disabled: Boolean(av.sending), onclick: () => av.onCheck(true),
  }));
  return box;
}

export async function finderSendSource(ctx, row, mode, av, release, repaint) {
  const { api, jsonBody, toast } = ctx;
  if (!row || av.sending) return;
  const detail = release || {};
  const kind = row.kind === "usenet" ? "usenet" : "torrent";
  const key = `${row.kind}:${row.hash}:${mode}`;
  av.sending = key;
  repaint();
  try {
    const title = row.title || detail.title || "Adults Media Finder";
    const poster = detail.poster_url || detail.thumb || detail.cover_url || "";
    const sourceKey = detail.source_kind === "drunkenslug" || detail.source_kind === "registry_site"
      ? "adult_finder"
      : "manual";
    // The import policy only accepts known provenance values; an unknown
    // source would be dropped and the row would be filed as Roxxy.
    const metadataSource = detail.source_kind === "drunkenslug" || detail.source_kind === "registry_site"
      ? detail.source_kind
      : "adult_finder";
    // Standard auto-add contract: the submit envelope carries the source key
    // and metadata so the TorBox monitor imports the finished download into
    // the right Library shelf without asking the user again.
    const metadata = {
      name: title,
      description: String(detail.description || "").trim(),
      poster,
      site: detail.site || detail.provider || "",
      _metadataSource: metadataSource,
    };
    const request = downloadRequest(kind, {
      magnet: row.magnet,
      nzbIndexer: row.indexer,
      nzbItemId: row.nzb_item_id,
      cacheMode: mode === "cached" ? "cached" : "uncached",
      title,
      category: detail.category === "jav" || detail.metadata_endpoint === "jav" || detail.content === "jav"
        ? "jav"
        : "english_adult",
      sourceKey,
      metadata,
      posterUrl: poster,
      deleteRemoteOnReplace: true,
    });
    const data = await api(request.endpoint, jsonBody(request.body));
    av.sent.add(key);
    toast(data.message || "Sent to TorBox Cloud.");
  } catch (err) {
    const extra = err.data || {};
    const hint = extra.premium
      ? "This NZBFinder key is only active for premium accounts."
      : kind === "usenet"
        ? "Try another NZB source or an alternative torrent in the list."
        : "Try another magnet or check the TorBox status.";
    toast(`Failed to send to TorBox: ${err.message} ${hint}`);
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
    toast("The keyword needs at least 2 characters.");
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
        error: extra.ok === false ? (extra.error || "Stage 2 failed.") : "",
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
    "JAV: type the release code like MIDV-123, MIDV_123, or MIDV123. When nothing matches, the search is automatically retried without hyphens.",
    "Titles that start with a code (e.g. \"SIVR-544 Long Title\") are also searched by the code alone.",
    "English adult: use the scene title as-is; quality tags like 1080p or XXX are not needed.",
    "A studio or site name works as an extra keyword when the title is too generic, e.g. \"Brazzers coffee morning\".",
    "Paste just the title or code, never a URL. Spaces and simple punctuation are enough as separators.",
    "The match percentage on each result shows how close the indexer title is to your keyword.",
    "Search runs in two stages: public indexers appear first, then Prowlarr/Jackett is added automatically in stage 2 when its URL and API key are active.",
    "Active indexers: 1337x, BTDigg, TorrentsCSV, Knaben, APIBay, Sukebei, plus NZBGeek/NZBFinder/Newznab/Prowlarr when API keys are set in Settings.",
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
    el("summary", { class: "v6-manual__guide-summary", text: "Keyword & indexer guide" }),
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
      text: examples ? "Keyword examples" : "Recent searches",
    }),
    el("div", { class: "v6-chips" },
      ...items.map((query) => el("button", {
        class: "v6-chip",
        type: "button",
        text: query,
        title: examples ? `Fill the field with "${query}"` : `Search again for "${query}"`,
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
    el("span", { text: "Check availability directly" }),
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
    placeholder: "Release title or JAV code, e.g. MIDV-123",
    "aria-label": "TorBox availability keyword",
    style: "flex:1 1 260px",
  });
  input.addEventListener("input", () => {
    m.q = input.value;
    if (m.loading) m.requestKey = "";
  });
  const contentRow = el("div", { class: "v6-chips" });
  [["all", "All"], ["english_adult", finderContentLabel("english_adult")], ["jav", finderContentLabel("jav")]]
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
      text: m.loading ? "Searching..." : "Check availability",
      disabled: m.loading,
    })
  );
  body.append(
    el("p", {
      class: "v6-panel__note",
      text: "Enter a release title or code that is not in the catalog yet, for example MIDV-123 or a scene title as-is. Text only, never a URL; cached, uncached, and NZB results can be sent straight to TorBox. When nothing matches, the search is retried with looser keyword variations.",
    }),
    form,
    el("div", { class: "v6-filter" },
      el("span", { class: "v6-filter__label", text: "Content type" }),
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
    label: m.data && m.data.query ? `TorBox availability · ${m.data.query}` : "TorBox availability",
    onCheck: (force) => runManualAvailability(ctx, Boolean(force)),
    onSend: (row, mode) => finderSendSource(ctx, row, mode, av, (m.data && m.data.release) || {}, render),
  };
  if (m.loading || m.error || m.data) body.append(finderAvailabilityPanel(ctx, av));
  details.append(summary, body);
  return details;
}
