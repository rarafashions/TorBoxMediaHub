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

function flag(value) {
  return value === true || value === 1 || value === "1" || String(value).toLowerCase() === "true";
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
