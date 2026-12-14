/* Shared v6 media payload normalization.
 *
 * Providers may omit fields or serialize flags differently. Views consume this
 * normalized vocabulary instead of inventing provider-specific states.
 */

export const LIBRARY_STATES = Object.freeze({
  IN: "in_library",
  WAS: "was_in_library",
  NOT: "not_in_library",
});

export const WATCH_STATES = Object.freeze({
  WATCHED: "watched",
  IN_PROGRESS: "in_progress",
  UNWATCHED: "unwatched",
});

export const OPERATION_STATES = Object.freeze({
  QUEUED: "queued",
  RUNNING: "running",
  COMPLETED: "completed",
  FAILED: "failed",
  CANCELLED: "cancelled",
});

/* Channels the server describes in `item.capabilities`; kept identical to
 * `discovery_sources.CAPABILITY_KEYS` so client and server read one vocabulary.
 */
export const CAPABILITY_CHANNELS = Object.freeze(["torbox", "webdl", "stream", "nzb", "local"]);

/* Only these WebDL states mean "the TorBox host can fetch this page". The same
 * set lives in `discovery_sources._WEBDL_SENDABLE` on the server.
 */
export const WEBDL_SENDABLE = Object.freeze(["ok", "conditional"]);

function flag(value) {
  return value === true || value === 1 || value === "1" || String(value).toLowerCase() === "true";
}

/* Capabilities derived from the old provider fields. Only used for rows from an
 * endpoint that predates `capabilities`, so a half-migrated surface keeps the
 * exact permission it had before.
 */
export function legacyCapabilities(item) {
  const row = item || {};
  const kind = String(row.source_kind || "").trim().toLowerCase();
  const pageUrl = String(row.page_url || row.url || "").trim();
  const webdl = String(row.webdl || (row.webdl_supported ? "ok" : "")).trim().toLowerCase();
  const rowKind = String(row.kind || "").trim().toLowerCase();
  const sendable = kind !== "indo_site" && pageUrl !== "" && WEBDL_SENDABLE.includes(webdl);
  return {
    torbox: sendable || rowKind === "torrent" || rowKind === "usenet",
    webdl: sendable,
    stream: pageUrl !== "",
    nzb: rowKind === "usenet",
    local: pageUrl !== "",
  };
}

export function capabilitiesOf(item) {
  const row = item || {};
  const caps = row.capabilities;
  if (caps && typeof caps === "object" && CAPABILITY_CHANNELS.some((channel) => channel in caps)) {
    return caps;
  }
  return legacyCapabilities(row);
}

export function canSendTorbox(item) {
  return Boolean(capabilitiesOf(item).torbox);
}

export function canSendWebdl(item) {
  return Boolean(capabilitiesOf(item).webdl);
}

export function canStream(item) {
  return Boolean(capabilitiesOf(item).stream);
}

export function canDownloadLocal(item) {
  return Boolean(capabilitiesOf(item).local);
}

export function normalizeLibraryState(item) {
  const row = item || {};
  const value = String(row.library_state || "").toLowerCase();
  if (value === LIBRARY_STATES.IN || flag(row.in_library)) return LIBRARY_STATES.IN;
  if (value === LIBRARY_STATES.WAS || flag(row.was_in_library)) return LIBRARY_STATES.WAS;
  return LIBRARY_STATES.NOT;
}

export function normalizeWatchState(item) {
  const row = item || {};
  const value = String(row.watch_state || "").toLowerCase();
  if (value === WATCH_STATES.WATCHED || flag(row.is_watched)) return WATCH_STATES.WATCHED;
  const position = Number(row.watch_position_sec || 0);
  if (value === WATCH_STATES.IN_PROGRESS || position > 5) return WATCH_STATES.IN_PROGRESS;
  return WATCH_STATES.UNWATCHED;
}

export function normalizeOperationState(item) {
  const value = String((item || {}).operation_state || (item || {}).status || "").toLowerCase();
  if (value === "canceled") return OPERATION_STATES.CANCELLED;
  return Object.values(OPERATION_STATES).includes(value) ? value : "";
}

export function normalizeSourceSummary(item) {
  const row = item || {};
  return row.source_summary || {
    source_type: row.source_type || "",
    provider: row.provider || "",
    cached: row.cached,
    kind: row.kind || row.source_kind || "",
  };
}

export function normalizeMediaContract(item) {
  const row = item || {};
  return {
    ...row,
    identity: row.identity || {
      id: row.id ?? null,
      tmdb_id: row.tmdb_id ?? null,
      imdb_id: row.imdb_id ?? null,
      external_id: row.external_id ?? null,
    },
    metadata: row.metadata || {
      year: row.year ?? null,
      genres: Array.isArray(row.genres) ? row.genres : [],
      rating: row.rating ?? null,
    },
    library_state: normalizeLibraryState(row),
    watch_state: normalizeWatchState(row),
    source_summary: normalizeSourceSummary(row),
    capabilities: row.capabilities || {},
    operation_state: normalizeOperationState(row),
  };
}

export function mediaContractFixture() {
  return normalizeMediaContract({
    id: 1,
    title: "Fixture Media",
    in_library: true,
    was_in_library: true,
    is_watched: false,
    watch_position_sec: 30,
    operation_state: "running",
    source_type: "cloud",
  });
}
