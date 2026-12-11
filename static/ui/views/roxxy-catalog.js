/* Pure Roxxy manifest/catalog helpers shared by the native v6 controller. */

export function normalizeRoxxyManifest(payload, fallbackSources) {
  const data = payload && typeof payload === "object" ? payload : {};
  const fallback = Array.isArray(fallbackSources) ? fallbackSources : [];
  const sources = Array.isArray(data.sources) && data.sources.length
    ? data.sources
    : fallback.map((source) => ({
      key: source.key,
      label: source.label,
      configured: false,
      catalog_count: 0,
    }));
  return {
    catalogs: Array.isArray(data.catalogs) ? data.catalogs : [],
    sources: sources.map((source) => ({ ...source, label: source.label || source.key })),
  };
}

export function roxxyCatalogKey(catalog) {
  return `${catalog?.source || "english_adult"}:${catalog?.type || ""}:${catalog?.id || ""}`;
}

export function roxxySupportsSearch(catalog) {
  const extra = Array.isArray(catalog?.extra)
    ? catalog.extra
    : catalog?.extra ? [catalog.extra] : [];
  return extra.some((entry) => entry && entry.name === "search");
}

export function roxxyRequiredGenre(catalog) {
  const extra = Array.isArray(catalog?.extra)
    ? catalog.extra.find((entry) => entry && entry.name === "genre")
    : catalog?.extra?.name === "genre" ? catalog.extra : null;
  const options = Array.isArray(extra?.options) ? extra.options.filter(Boolean) : [];
  return extra?.isRequired ? (options[0] || "") : "";
}

export function roxxyFileSizeBytes(item) {
  const hints = item?.behaviorHints || {};
  const values = [
    item?.file_size, item?.filesize, item?.fileSize, item?.video_size,
    item?.videoSize, item?.size, hints.videoSize, hints.fileSize,
  ];
  for (const value of values) {
    if (typeof value === "number" && Number.isFinite(value) && value > 0) return value;
    const match = String(value || "").match(/([\d.,]+)\s*(bytes?|[KMGT]i?B)?\b/i);
    if (!match) continue;
    const amount = Number(match[1].replace(/,/g, ""));
    const power = {
      "": 0, b: 0, byte: 0, bytes: 0, kb: 1, kib: 1, mb: 2, mib: 2,
      gb: 3, gib: 3, tb: 4, tib: 4,
    }[(match[2] || "").toLowerCase()];
    if (Number.isFinite(amount) && power !== undefined && amount > 0) {
      return amount * (1024 ** power);
    }
  }
  const described = String(item?.description || "")
    .match(/(?:file\s*)?size\s*[:：]\s*([\d.,]+\s*(?:bytes?|[KMGT]i?B))/i);
  return described ? roxxyFileSizeBytes({ size: described[1] }) : 0;
}

function releaseTimestamp(item) {
  const raw = String(item?.released || item?.release_date || item?.released_at || item?.year || item?.releaseInfo || "").trim();
  if (!raw) return 0;
  const parsed = Date.parse(raw.replace(" ", "T"));
  if (Number.isFinite(parsed)) return parsed;
  const year = raw.match(/\b(?:19|20)\d{2}\b/);
  return year ? Number(year[0]) : 0;
}

export function sortRoxxyItems(items, sort = "default") {
  const list = Array.isArray(items) ? items.slice() : [];
  if (sort === "recent") {
    return list.sort((a, b) => releaseTimestamp(b) - releaseTimestamp(a)
      || roxxyFileSizeBytes(b) - roxxyFileSizeBytes(a));
  }
  if (sort === "size") {
    return list.sort((a, b) => roxxyFileSizeBytes(b) - roxxyFileSizeBytes(a)
      || releaseTimestamp(b) - releaseTimestamp(a)
      || String(a?.name || "").localeCompare(String(b?.name || ""), "id"));
  }
  if (sort === "title") {
    return list.sort((a, b) => String(a?.name || "").localeCompare(String(b?.name || ""), "id"));
  }
  if (sort === "year") {
    return list.sort((a, b) =>
      (Number(String(b?.year || "").match(/\b(?:19|20)\d{2}\b/)?.[0]) || 0)
      - (Number(String(a?.year || "").match(/\b(?:19|20)\d{2}\b/)?.[0]) || 0));
  }
  if (sort === "rating") {
    return list.sort((a, b) => (Number(b?.imdbRating || b?.rating || b?.vote_average) || 0)
      - (Number(a?.imdbRating || a?.rating || a?.vote_average) || 0));
  }
  return list;
}
