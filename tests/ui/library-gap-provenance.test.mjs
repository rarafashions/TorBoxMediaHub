/* Pure contract tests for the additive Library gap provenance UI. */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  libraryGapProvenance,
  libraryGapProvenanceText,
  libraryMissingCount,
} from "../../static/ui/views/library-gap-provenance.js";

const valid = {
  missing_metadata_count: 8,
  missing_metadata_actionable_count: 4,
  missing_metadata_source_only_count: 3,
  missing_metadata_unclassified_count: 1,
  missing_poster_count: 3,
  missing_poster_actionable_count: 1,
  missing_poster_source_only_count: 2,
  missing_poster_unclassified_count: 0,
};

assert.deepEqual(libraryGapProvenance(valid, "metadata", 8), {
  actionable: 4, sourceOnly: 3, unclassified: 1,
});
assert.deepEqual(libraryGapProvenance(valid, "poster", 3), {
  actionable: 1, sourceOnly: 2, unclassified: 0,
});
assert.equal(
  libraryGapProvenanceText(libraryGapProvenance(valid, "poster", 3), String),
  "Actionable 1 · Source-only 2 · Needs classification 0",
);

// A legacy response never turns absent split fields into zeroes.
const legacy = { missing_metadata_count: 5, total: 12, has_poster_count: 9 };
assert.equal(libraryGapProvenance(legacy, "metadata", 5), null);
assert.equal(libraryGapProvenance(legacy, "poster", 3), null);
assert.equal(libraryMissingCount(legacy, "missing_poster_count", 12, 9), 3);
assert.equal(libraryMissingCount({ missing_poster_count: 4 }, "missing_poster_count", 12, 9), 4);

// Partial, inconsistent, oversized, negative and non-integer counts fail closed.
assert.equal(libraryGapProvenance({
  ...valid, missing_metadata_source_only_count: undefined,
}, "metadata", 8), null);
assert.equal(libraryGapProvenance({
  ...valid, missing_metadata_unclassified_count: 2,
}, "metadata", 8), null);
assert.equal(libraryGapProvenance({
  ...valid,
  missing_metadata_actionable_count: 9,
  missing_metadata_source_only_count: 0,
  missing_metadata_unclassified_count: 0,
}, "metadata", 8), null);
assert.equal(libraryGapProvenance({
  ...valid, missing_metadata_source_only_count: -1,
}, "metadata", 8), null);
assert.equal(libraryGapProvenance({
  ...valid, missing_metadata_source_only_count: 2.5,
}, "metadata", 8), null);

// A complete zero split is valid and distinct from an unavailable split.
const zero = {
  missing_metadata_actionable_count: 0,
  missing_metadata_source_only_count: 0,
  missing_metadata_unclassified_count: 0,
};
assert.deepEqual(libraryGapProvenance(zero, "metadata", 0), {
  actionable: 0, sourceOnly: 0, unclassified: 0,
});

// The separate provider-health surface must not consume this catalog-gap mapper.
const settingsEntry = readFileSync(new URL("../../static/ui/views/settings-entry.js", import.meta.url), "utf8");
assert.match(settingsEntry, /function indexerHealthPanel\(ctx\)/);
assert.match(settingsEntry, /Latest metadata task deferred/);
assert.doesNotMatch(settingsEntry, /libraryGapProvenance/);

console.log("library gap provenance behaviour tests passed");
