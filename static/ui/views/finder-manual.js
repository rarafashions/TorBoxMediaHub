/* Adult Finder direct-availability panel.
 *
 * This module owns the optional v6-manual flow only. The parent Discovery
 * controller injects state, API policy, shared DOM helpers, and adult labels;
 * the mainstream/adult Finder view remains in gui-v6.js.
 */
import { downloadRequest } from "../core/discovery/download.js";
import { foldableInfo } from "../core/discovery/catalog.js";
import { sourceTabs } from "../core/discovery/detail.js";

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
  const { el, sourceLinkNode, parseReleaseMeta } = ctx;
  const key = `${row.kind}:${row.hash}:${mode}`;
  const sent = av.sent.has(key);
  const sending = av.sending === key;
  const label = sent
    ? "✓ Sent · Monitoring"
    : sending
      ? "Sending..."
      : row.kind === "usenet"
        ? "Send NZB"
        : mode === "cached" ? "Send cached" : "Send uncached";
  const btnChildren = sending
    ? [el("span", { class: "v6-spinner", "aria-hidden": "true" }), el("span", { text: label })]
    : [label];
  const rawTitle = String(row.title || "Source");
  const displayTitle = rawTitle.replace(/[._]+/g, " ").replace(/\s+/g, " ").trim() || rawTitle;
  const meta = typeof parseReleaseMeta === "function"
    ? parseReleaseMeta(rawTitle, {
      cached: mode === "cached" ? true : (row.kind === "usenet" ? false : row.cached),
      kind: row.kind,
      has_subtitle_files: Boolean(row.has_subtitle_files),
    })
    : { badges: [], resBucket: "other" };
  const badges = [...(meta.badges || [])];
  const score = Number(row.match_score);
  if (row.match_score != null && Number.isFinite(score) && score > 0) {
    badges.push({ text: `Match ${Math.round(Math.min(1, score) * 100)}%`, tone: "subtle" });
  }
  const badgeRowNode = badges.length
    ? el("div", { class: "tmh-release-badges" },
      ...badges.map((b) => el("span", {
        class: `tmh-rel-badge tmh-rel-badge--${b.tone || "subtle"}`,
        text: b.text,
      }))
    )
    : null;
  const linkNode = sourceLinkNode(row);
  return el("div", {
    class: "v6-availability__row tmh-release-card",
    dataset: { res: meta.resBucket || "other" },
  },
    el("div", { class: "v6-availability__copy tmh-release-main" },
      el("strong", {
        class: "v6-availability__title tmh-release-title",
        text: displayTitle,
        title: rawTitle,
      }),
      badgeRowNode,
      el("span", { class: "v6-panel__note tmh-release-sub", text: finderAvailabilityMeta(ctx, row) }),
      linkNode
    ),
    el("div", { class: "tmh-release-actions" },
      el("button", {
        class: "v6-btn v6-btn--sm"
          + (mode === "cached" && !sent ? " v6-btn--play" : (row.kind === "usenet" && !sent ? " v6-btn--cyan" : ""))
          + (sending ? " is-busy" : ""),
        type: "button",
        disabled: sent || Boolean(av.sending),
        onclick: () => av.onSend(row, mode),
      }, ...btnChildren),
      sending && typeof av.cancelSend === "function"
        ? el("button", {
          class: "v6-btn v6-btn--sm",
          type: "button",
          text: "Cancel",
          onclick: () => av.cancelSend(),
        })
        : null
    )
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

const SMART_QUERY_RE = /\b(pick\s+for\s+me|list\s+up|list\s+out|show\s+me|display\s+(?:their|thier|the)?|give\s+me|who\s+are|top\s+\d+|porn\s+cast|most\s+beautiful|best\s+videos|most\s+popular|softcore|best\s+ever|recommend|suggest|greatest)\b/i;

export function finderAvailabilityPanel(ctx, av) {
  const { el, numberLabel, progressBar } = ctx;
  // The Adults Media Finder is a two-source surface: DrunkenSlug NZB and
  // cached TorBox. The manual Finder keeps the wider indexer list.
  const finderOnly = Boolean(ctx.finderOnly);
  const queryText = String((av.data && av.data.query) || (ctx.state && ctx.state.discover && ctx.state.discover.finder && ctx.state.discover.finder.manual && ctx.state.discover.finder.manual.q) || "").trim();
  const isSmart = SMART_QUERY_RE.test(queryText) || Boolean(av.data && av.data.smart_intent);
  const box = el("section", { class: "v6-availability" },
    el("div", { class: "v6-section-head" },
      el("h3", { class: "v6-section-title", text: av.label || "TorBox availability" }),
      av.data ? el("span", {
        class: "v6-panel__note tmh-tabular",
        text: av.data.cache_state && av.data.cache_state.hit
          ? `Cached · ${numberLabel(av.data.cache_state.age_seconds || 0)}s`
          : `${numberLabel(av.data.elapsed_ms || 0)} ms`,
      }) : null,
      el("span", { style: "flex:1 1 auto" }),
      av.data ? el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Check again",
        disabled: Boolean(av.sending) || Boolean(av.loading), onclick: () => av.onCheck(true),
      }) : null
    )
  );
  if (av.loading) {
    const steps = isSmart
      ? [
        ["active", `Step 1: Looking up DuckDuckGo for «${queryText}»`],
        ["pending", "Step 2: Matching cast & best videos from online providers"],
        ["pending", "Step 3: Searching DrunkenSlug (Site Rip → fallback) & TorBox cache"],
        ["pending", "Step 4: Checking Prowlarr / Jackett"],
      ]
      : [
        ["active", `Step 1: Searching DrunkenSlug («${queryText} Site Rip» → «${queryText}») & TorBox cache`],
        ["pending", "Step 2: Checking Prowlarr / Jackett"],
      ];
    box.append(el("div", { class: "tmh-manual-progress", role: "status", "aria-live": "polite" },
      el("div", { class: "tmh-manual-progress__head" },
        el("span", { class: "v6-spinner", "aria-hidden": "true" }),
        el("strong", { text: isSmart ? "Smart Finder is resolving your query..." : "Searching indexers & TorBox cache..." })
      ),
      el("ul", { class: "tmh-progress-steps" },
        ...steps.map(([st, txt]) => el("li", { class: `is-${st}`, text: txt }))
      ),
      typeof progressBar === "function" ? progressBar(isSmart ? 35 : 45) : null
    ));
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
          : "Search DrunkenSlug, Prowlarr, and TorBox cache. No media is downloaded until you choose a source.",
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
      prowlarr: Array.isArray(data.nzb_groups.prowlarr) ? data.nzb_groups.prowlarr : [],
      nzb_other: Array.isArray(data.nzb_groups.nzb_other) ? data.nzb_groups.nzb_other : [],
    }
    : nzbBuckets(data.nzb);

  const cachedRows = Array.isArray(data.torrents && data.torrents.cached) ? data.torrents.cached : [];
  const uncachedRows = [
    ...(Array.isArray(data.torrents && data.torrents.uncached) ? data.torrents.uncached : []),
    ...(Array.isArray(data.torrents && data.torrents.unknown) ? data.torrents.unknown : []),
  ];
  const nzbRows = [
    ...nzbGroups.drunkenslug,
    ...nzbGroups.prowlarr,
    ...nzbGroups.nzb_other,
  ];

  const infoNotes = [];
  if (data.webdl_supported) {
    infoNotes.push("This release page host supports TorBox WebDL. The WebDL send button is in the release detail panel.");
  }
  if (data.cache && data.cache.ok === false) {
    infoNotes.push(
      finderOnly
        ? `TorBox cache status could not be verified${data.cache.http_status ? ` (HTTP ${data.cache.http_status})` : ""}.`
        : `TorBox cache status could not be verified${data.cache.http_status ? ` (HTTP ${data.cache.http_status})` : ""}. The torrent can still be sent as uncached.`
    );
  } else if (data.cache && data.cache.checked) {
    infoNotes.push(`${numberLabel(data.cache.cached)} of ${numberLabel(data.cache.checked)} matching torrents are already cached on TorBox.`);
  }
  if (data.cache_state && data.cache_state.hit) {
    infoNotes.push(`Results from local cache (${numberLabel(data.cache_state.age_seconds || 0)}s). Press Check again for the latest status.`);
  }
  const stage2Running = Boolean(av.stage2 && av.stage2.state === "running");
  const stage2Label = stage2SourceLabel(av.stage2);
  if (av.stage2 && av.stage2.state === "done") {
    infoNotes.push(`Stage 2 done: ${stage2Label} checked in ${numberLabel(av.stage2.elapsed_ms || 0)} ms.`);
  } else if (av.stage2 && av.stage2.state === "error") {
    infoNotes.push(`Stage 2 (${stage2Label}) failed: ${av.stage2.error || "connection error"}`);
  }
  if (data.message) infoNotes.push(data.message);
  if (data.smart_intent && Array.isArray(data.smart_intent.steps)) {
    data.smart_intent.steps.forEach((step) => infoNotes.push(step));
  }
  const attempts = Array.isArray(data.query_attempts) ? data.query_attempts : [];
  if (attempts.length > 0) {
    infoNotes.push(
      "Keyword attempts: "
        + attempts
          .map((row, index) => `${index + 1}. «${row.query}»${row.broadened ? " (broadened)" : ""}`)
          .join(" → ")
        + "."
    );
  }

  if (finderOnly) {
    const chips = [
      ["DrunkenSlug", counts.drunkenslug || 0],
      ["Cached", counts.cached || 0],
    ];
    box.append(el("div", { class: "tmh-discover-metabar" },
      el("div", { class: "v6-tagrow" },
        ...chips.map(([label, value]) => el("span", {
          class: "v6-tag tmh-tabular", text: `${label}: ${numberLabel(value)}`,
        }))
      ),
      infoNotes.length ? foldableInfo("Search info", infoNotes) : null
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
    const dsGroup = finderAvailabilityGroup(
      ctx,
      `${priorityRank(order, "drunkenslug") || 1} · DrunkenSlug`,
      "Primary NZB indexer: one straight shot to the NZB file.",
      nzbGroups.drunkenslug,
      "nzb",
      av
    );
    const cachedGroup = finderAvailabilityGroup(
      ctx,
      `${priorityRank(order, "torbox_cached") || 2} · Cached on TorBox`,
      "Fastest: already available in the TorBox account.",
      cachedRows,
      "cached",
      av
    );
    const groups = (finderOnly
    ? [dsGroup, cachedGroup]
    : []).filter(Boolean);
    if (groups.length) box.append(...groups);
    else {
      box.append(el("p", {
        class: "v6-panel__note",
        text: "No DrunkenSlug or cached TorBox source matches this release.",
      }));
    }
    return box;
  }

  const matchedLabel = data.matched_query && data.matched_query !== data.query
    ? `Matched: «${data.matched_query}»`
    : (data.query ? `Query: «${data.query}»` : "");
  box.append(el("div", { class: "tmh-discover-metabar" },
    el("div", { class: "v6-tagrow" },
      el("span", { class: "v6-tag v6-tag--ok tmh-tabular", text: `Cached TorBox: ${numberLabel(cachedRows.length)}` }),
      el("span", { class: "v6-tag tmh-tabular", text: `NZB: ${numberLabel(nzbRows.length)}` }),
      el("span", { class: "v6-tag tmh-tabular", text: `Uncached: ${numberLabel(uncachedRows.length)}` }),
      matchedLabel ? el("span", { class: "v6-tag", text: matchedLabel }) : null
    ),
    infoNotes.length ? foldableInfo("Search info", infoNotes) : null
  ));

  if (data.smart_intent && Array.isArray(data.smart_picks) && data.smart_picks.length) {
    const intent = data.smart_intent;
    const pickCards = data.smart_picks.map((pick) => {
      const pickMeta = [
        pick.provider || "",
        pick.year ? String(pick.year) : "",
        Number(pick.rating) > 0 ? `★ ${Number(pick.rating).toFixed(1)}` : "",
      ].filter(Boolean).join(" · ");
      const posterSrc = /^https?:\/\//i.test(String(pick.poster_url || ""))
        ? `/api/discover/poster-proxy?url=${encodeURIComponent(pick.poster_url)}`
        : "";
      const thumbNode = posterSrc
        ? el("img", {
          class: "tmh-smart-pick__thumb",
          src: posterSrc,
          alt: "",
          loading: "lazy",
          decoding: "async",
          onerror: (e) => e.currentTarget.remove(),
        })
        : null;
      return el("article", { class: "tmh-smart-pick" },
        el("div", { class: "tmh-smart-pick__row" },
          thumbNode,
          el("div", { class: "tmh-smart-pick__head" },
            pick.cast ? el("span", { class: "v6-tag v6-tag--ok", text: `Cast: ${pick.cast}` }) : null,
            el("strong", { class: "tmh-smart-pick__title", text: pick.title || "Untitled" }),
            pickMeta ? el("span", { class: "v6-panel__note tmh-tabular", text: pickMeta }) : null,
            pick.reason ? el("span", { class: "tmh-smart-pick__reason", text: pick.reason }) : null
          )
        ),
        el("button", {
          class: "v6-btn v6-btn--sm v6-btn--cyan",
          type: "button",
          text: "Find sources",
          onclick: () => {
            const m = ctx.state.discover.finder.manual;
            m.q = pick.title || "";
            if (pick.category === "jav") m.content = "jav";
            runManualAvailability(ctx, false);
          },
        })
      );
    });
    box.append(el("section", { class: "tmh-smart-picks" },
      el("div", { class: "tmh-smart-picks__head" },
        el("strong", { text: `Smart Picks · ${intent.summary || "Curated matches"}` }),
        el("span", {
          class: "v6-panel__note",
          text: `Sources for «${intent.resolved_keyword || data.query}» are shown below, or pick any title:`,
        })
      ),
      el("div", { class: "tmh-smart-picks__grid" }, ...pickCards)
    ));
  }

  if (stage2Running) {
    const stepLabel = isSmart
      ? `Step 4: Checking ${stage2Label} for «${(data.smart_intent && data.smart_intent.resolved_keyword) || data.query}»...`
      : `Step 2: Checking ${stage2Label} for more NZB & torrent sources...`;
    box.append(el("div", { class: "tmh-manual-progress is-compact", role: "status", "aria-live": "polite" },
      el("div", { class: "tmh-manual-progress__head" },
        el("span", { class: "v6-spinner", "aria-hidden": "true" }),
        el("span", { text: stepLabel })
      ),
      typeof progressBar === "function" ? progressBar(80) : null
    ));
  }

  const makeTabList = (rows, mode, emptyText) => {
    if (!rows.length) return el("p", { class: "v6-panel__note", text: emptyText });
    const rowNodes = rows.map((row) => finderAvailabilityRow(ctx, row, mode, av));
    const listWrap = el("div", { class: "tmh-release-scroll" }, ...rowNodes);
    const resCounts = { all: rows.length, "4k": 0, "1080p": 0, "720p": 0 };
    rowNodes.forEach((node) => {
      const r = node.dataset.res;
      if (r && resCounts[r] != null) resCounts[r] += 1;
    });
    const availRes = [["all", "All qualities"]].concat(
      [["4k", "4K"], ["1080p", "1080p"], ["720p", "720p"]].filter(([k]) => resCounts[k] > 0)
    );
    if (availRes.length <= 1) return listWrap;
    let activeRes = "all";
    const filterBar = el("div", { class: "tmh-release-filters" });
    const applyFilter = () => {
      rowNodes.forEach((node) => {
        node.hidden = activeRes !== "all" && node.dataset.res !== activeRes;
      });
      Array.from(filterBar.children).forEach((btn) => {
        btn.classList.toggle("is-active", btn.dataset.filter === activeRes);
      });
    };
    availRes.forEach(([key, label]) => {
      filterBar.append(el("button", {
        class: "tmh-filter-chip" + (key === "all" ? " is-active" : ""),
        type: "button",
        dataset: { filter: key },
        text: `${label} (${numberLabel(resCounts[key])})`,
        onclick: () => { activeRes = key; applyFilter(); },
      }));
    });
    return el("div", {}, filterBar, listWrap);
  };

  const defaultTab = cachedRows.length ? "cached" : (nzbRows.length ? "nzb" : "uncached");
  if (cachedRows.length || nzbRows.length || uncachedRows.length) {
    box.append(sourceTabs([
      {
        id: "cached",
        label: `Cached TorBox (${numberLabel(cachedRows.length)})`,
        node: makeTabList(cachedRows, "cached", "No cached TorBox torrents match this keyword."),
      },
      {
        id: "nzb",
        label: `NZB (${numberLabel(nzbRows.length)})`,
        node: makeTabList(nzbRows, "nzb", "No validated full-video NZBs found on DrunkenSlug or Prowlarr."),
      },
      {
        id: "uncached",
        label: `Uncached torrents (${numberLabel(uncachedRows.length)})`,
        node: makeTabList(uncachedRows, "uncached", "No uncached torrents match this keyword."),
      },
    ], { ariaLabel: "Manual finder download sources", active: defaultTab }));
  } else {
    box.append(el("p", {
      class: "v6-panel__note",
      text: stage2Running
        ? "Stage 1 found no matching source yet. Stage 2 (Prowlarr/Jackett) is still running and its results will be added automatically."
        : "No matching source found. Try checking again or simplifying the keyword.",
    }));
  }
  if (data.auto_add && data.auto_add.note) {
    box.append(el("p", { class: "v6-panel__note", text: String(data.auto_add.note) }));
  }
  return box;
}

export async function finderSendSource(ctx, row, mode, av, release, repaint) {
  const { api, jsonBody, toast } = ctx;
  if (!row || av.sending) return;
  const detail = release || {};
  const kind = row.kind === "usenet" ? "usenet" : "torrent";
  const key = `${row.kind}:${row.hash}:${mode}`;
  const controller = new AbortController();
  av.sending = key;
  av.cancelSend = () => controller.abort();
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
    const data = await api(request.endpoint, {
      ...jsonBody(request.body),
      timeout: 0,
      signal: controller.signal,
    });
    av.sent.add(key);
    toast(data.message || "Sent to TorBox Cloud.");
  } catch (err) {
    if (err.cancelled || controller.signal.aborted) {
      toast("Send to TorBox cancelled.");
      return;
    }
    const extra = err.data || {};
    const hint = extra.premium
      ? "This NZBFinder key is only active for premium accounts."
      : kind === "usenet"
        ? "Try another NZB source or an alternative torrent in the list."
        : "Try another magnet or check the TorBox status.";
    toast(`Failed to send to TorBox: ${err.message} ${hint}`);
  } finally {
    av.sending = "";
    av.cancelSend = null;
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
    "Smart Finder keywords: combine phrases like \"list up\", \"show me\", \"display their best videos\", \"who are\", \"top N\", \"porn cast\", \"most beautiful\", \"best videos\", \"most popular\", \"softcore\", or \"pick for me\".",
    "Priority search: DrunkenSlug tries \"<keyword> Site Rip\" first (e.g. Wife Swap Site Rip), then falls back to broader variations and Prowlarr.",
    "Download source priority: 1. Cached TorBox, 2. Validated full-video NZB (no samples/trailers/errors), 3. Uncached torrents.",
    "JAV: type the release code like MIDV-123, MIDV_123, or MIDV123. When nothing matches, the search is automatically retried without hyphens.",
    "English adult: use the scene title as-is; quality tags like 1080p or XXX are not needed.",
    "Paste just the title or code, never a URL. Spaces and simple punctuation are enough as separators.",
    "The match percentage on each result shows how close the indexer title is to your keyword.",
    "Search runs in stages: DuckDuckGo + online providers (for smart prompts), DrunkenSlug + TorBox cache, then Prowlarr/Jackett.",
  ];
  return foldableInfo("Keyword & indexer guide", tips);
}

const MANUAL_RECENT_KEY = "tbh_manual_recent_v1";
const MANUAL_RECENT_MAX = 5;
/* Shown until the user has searched once: three shapes of a valid query say
 * more about the accepted format than repeating the rule in prose (#27). */
const MANUAL_EXAMPLES = ["Wife Swap", "MIDV-123", "Brazzers coffee morning"];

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
  const body = el("section", { class: "v6-manual tmh-manual-surface" });
  const input = el("input", {
    class: "v6-input", type: "search", value: m.q,
    placeholder: "Smart Finder: try \"list up the most beautiful porn cast\", \"Wife Swap\", or \"MIDV-123\"",
    "aria-label": "TorBox availability keyword",
    style: "flex:1 1 260px",
  });
  input.addEventListener("input", () => {
    m.q = input.value;
    if (m.loading) m.requestKey = "";
  });
  const contentBar = el("div", {
    class: "v6-segmented", role: "group", "aria-label": "Content type",
  });
  [["all", "All"], ["english_adult", finderContentLabel("english_adult")], ["jav", finderContentLabel("jav")]]
    .forEach(([key, label]) => {
      contentBar.append(el("button", {
        class: "v6-segmented__btn" + (m.content === key ? " is-active" : ""),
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
      text: m.loading ? "Searching..." : "Search",
      disabled: m.loading,
    })
  );
  body.append(
    el("div", { class: "tmh-smart-banner" },
      el("span", { class: "v6-tag v6-tag--ok", text: "Smart Finder" }),
      el("span", {
        class: "v6-panel__note",
        text: "Supports smart prompts (list up, show me, display their best videos, who are, top N, porn cast, most beautiful, best videos, most popular) as well as exact titles & JAV codes.",
      })
    ),
    el("div", { class: "v6-discover-toolbar" },
      contentBar,
      el("span", { class: "v6-toolbar__divider", "aria-hidden": "true" }),
      form
    ),
    el("div", { class: "tmh-discover-metabar" },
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
    )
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
  return body;
}
