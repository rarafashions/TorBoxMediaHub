/* One safe source-card vocabulary for Discovery, Series and Roxxy. */
import { el } from "../core/dom.js";
import { normalizeSourceSummary } from "../core/media-contract.js";

export function sourceCard(raw) {
  const card = raw && typeof raw.source_card === "object" ? raw.source_card : raw || {};
  const type = String(card.type || card.kind || "direct").toLowerCase();
  return {
    ...normalizeSourceSummary(card),
    ...card,
    type,
    label: card.label || card.source || card.provider || (type === "usenet" ? "NZB indexer" : type === "torrent" ? "Torrent indexer" : "Direct link"),
    size_bytes: card.size_bytes || card.size || card.file_size || null,
    subtitle_languages: Array.isArray(card.subtitle_languages) ? card.subtitle_languages : [],
    cache_state: card.cache_state || (card.cached === true ? "cached" : card.cached === false ? "uncached" : "unknown"),
  };
}

export function sourceFacts(raw, { bytesLabel, numberLabel } = {}) {
  const card = sourceCard(raw);
  const facts = [
    card.filename ? `File: ${card.filename}` : "",
    card.size_bytes && bytesLabel ? `Size: ${bytesLabel(card.size_bytes)}` : "",
    card.quality ? `Quality: ${card.quality}` : "",
    card.subtitle_languages.length ? `Subtitle: ${card.subtitle_languages.join(", ")}` : "",
  ];
  if (card.type === "torrent") {
    facts.push(
      `Seeds: ${card.seeders == null ? "—" : numberLabel(card.seeders)}`,
      `Peers: ${card.peers == null ? "—" : numberLabel(card.peers)}`,
      `Leech: ${card.leechers == null ? "—" : numberLabel(card.leechers)}`,
      card.health_ratio != null ? `Health: ${card.health_ratio}` : "",
      card.tracker_count ? `Tracker: ${card.tracker_count}` : "",
    );
  }
  return facts.filter(Boolean);
}

export function sourceFactsNode(raw, ctx) {
  const facts = sourceFacts(raw, ctx);
  return facts.length ? el("p", { class: "source-card__facts", text: facts.join(" · ") }) : null;
}

export function sourceLinkNode(raw) {
  const card = sourceCard(raw);
  if (!card.original_url) return null;
  return el("a", {
    class: "source-card__link",
    href: card.original_url,
    target: "_blank",
    rel: "noopener noreferrer nofollow",
    text: "Original URL",
    title: card.original_url,
  });
}

export function capabilityNote(raw) {
  const card = sourceCard(raw);
  if (card.type === "direct" || card.type === "webdl") {
    // One place states whether the host is sendable: the source card. The
    // catalogue cards only show a positive WebDL label.
    if (card.webdl_supported === false) return card.webdl_note || "This website is not supported by TorBox WebDL.";
    if (card.webdl_supported === true) return card.webdl_note || "This website is supported by TorBox WebDL.";
    return "TorBox WebDL support has not been verified.";
  }
  if (card.capabilities?.browser) return "";
  return "Direct play is not available yet: send this source to TorBox first.";
}

function groupKey(raw) {
  const card = sourceCard(raw);
  if (raw?._source_kind === "nzb") return "nzb";
  if (raw?._source_kind === "torrent-cached") return "torrent-cached";
  if (raw?._source_kind === "torrent-uncached") return "torrent-uncached";
  if (raw?._source_kind === "local") return "local";
  const route = String(raw?.route_hint || card.route_hint || "").toLowerCase();
  if (route.includes("yt_dlp") || route.includes("yt-dlp") || route.includes("aria")) return "local";
  if (card.type === "usenet") return "nzb";
  if (card.type === "torrent") return card.cache_state === "cached" ? "torrent-cached" : "torrent-uncached";
  return "direct";
}

export function sourceGroupKey(raw) {
  return groupKey(raw);
}

export function sourceGroupNode(title, children, { open = true, count = null, className = "" } = {}) {
  const items = (Array.isArray(children) ? children : []).filter(Boolean);
  if (!items.length) return null;
  const suffix = count == null ? "" : ` (${count})`;
  return el("details", {
    class: `source-group ${className}`.trim(),
    open,
  },
    el("summary", { class: "source-group__summary" },
      el("span", { class: "source-group__title", text: `${title}${suffix}` }),
      el("span", { class: "source-group__toggle", text: "Expand / Minimize" })
    ),
    el("div", { class: "source-group__body" }, ...items)
  );
}

export function groupedSourceNodes(rows, render, { includeEmpty = false } = {}) {
  const buckets = new Map([
    ["direct", []],
    ["torrent-cached", []],
    ["torrent-uncached", []],
    ["nzb", []],
    ["local", []],
  ]);
  (Array.isArray(rows) ? rows : []).forEach((row) => {
    const key = groupKey(row);
    if (!buckets.has(key)) buckets.set(key, []);
    buckets.get(key).push(row);
  });
  const labels = {
    direct: "Direct Link",
    "torrent-cached": "Torrents · Cached TorBox",
    "torrent-uncached": "Torrents · Uncached · Best health",
    nzb: "NZB",
    local: "yt-dlp / aria2c",
  };
  const healthSort = (a, b) => {
    const left = Number(sourceCard(a).health_ratio);
    const right = Number(sourceCard(b).health_ratio);
    return (Number.isFinite(right) ? right : -1) - (Number.isFinite(left) ? left : -1);
  };
  (buckets.get("torrent-uncached") || []).sort(healthSort);
  const nodes = [];
  const direct = buckets.get("direct") || [];
  if (direct.length || includeEmpty) {
    nodes.push(sourceGroupNode("Direct Link", direct.map((row) => render(row, "direct")), {
      count: direct.length, open: true,
    }));
  }
  const cached = buckets.get("torrent-cached") || [];
  const uncached = buckets.get("torrent-uncached") || [];
  if (cached.length || uncached.length || includeEmpty) {
    const torrentChildren = [
      cached.length ? sourceGroupNode(labels["torrent-cached"], cached.map((row) => render(row, "torrent-cached")), { count: cached.length, open: true }) : null,
      uncached.length ? sourceGroupNode(labels["torrent-uncached"], uncached.map((row) => render(row, "torrent-uncached")), { count: uncached.length, open: true }) : null,
    ];
    nodes.push(sourceGroupNode("Torrent sources", torrentChildren, {
      count: cached.length + uncached.length, open: true, className: "source-group--torrent",
    }));
  }
  const nzb = buckets.get("nzb") || [];
  if (nzb.length || includeEmpty) {
    nodes.push(sourceGroupNode("NZB", nzb.map((row) => render(row, "nzb")), {
      count: nzb.length, open: true,
    }));
  }
  const local = buckets.get("local") || [];
  if (local.length || includeEmpty) {
    nodes.push(sourceGroupNode("yt-dlp / aria2c", local.map((row) => render(row, "local")), {
      count: local.length, open: true,
    }));
  }
  return nodes.filter(Boolean);
}
