const GAP_FIELDS = Object.freeze({
  metadata: Object.freeze([
    "missing_metadata_actionable_count",
    "missing_metadata_source_only_count",
    "missing_metadata_unclassified_count",
  ]),
  poster: Object.freeze([
    "missing_poster_actionable_count",
    "missing_poster_source_only_count",
    "missing_poster_unclassified_count",
  ]),
});

/** Return a split only when the complete additive contract reconciles to its legacy aggregate. */
export function libraryGapProvenance(stats, kind, aggregate) {
  const keys = GAP_FIELDS[kind];
  if (!keys || !stats || typeof stats !== "object") return null;
  if (!Number.isSafeInteger(aggregate) || aggregate < 0) return null;
  if (!keys.every((key) => Object.prototype.hasOwnProperty.call(stats, key))) return null;

  const values = keys.map((key) => stats[key]);
  if (!values.every((value) => Number.isSafeInteger(value) && value >= 0)) return null;
  if (values.some((value) => value > aggregate)) return null;
  if (values.reduce((sum, value) => sum + value, 0) !== aggregate) return null;

  return {
    actionable: values[0],
    sourceOnly: values[1],
    unclassified: values[2],
  };
}

/** Preserve the existing missing-count fields and their loaded-total fallback. */
export function libraryMissingCount(stats, key, total, covered) {
  return stats && stats[key] != null ? stats[key] : total - covered;
}

export function libraryGapProvenanceText(split, numberLabel) {
  if (!split) return "Provenance breakdown unavailable for this response.";
  return `Actionable ${numberLabel(split.actionable)} · Source-only ${numberLabel(split.sourceOnly)} · Needs classification ${numberLabel(split.unclassified)}`;
}
