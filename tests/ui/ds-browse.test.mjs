/* Behaviour test for the pure DrunkenSlug Browse decisions.
 *
 * Run directly with:  node tests/ui/ds-browse.test.mjs
 * The Python suite invokes this file and skips when Node is unavailable.
 */

import assert from "node:assert/strict";
import { dsBrowseAddedIds, dsBrowseJump } from "../../static/ui/core/ds-browse.js";

// Fetch new releases from page 2 follows the anchored release to its new page.
assert.deepEqual(
  dsBrowseJump({ action: "update", prevPage: 2, target: 2, anchorPage: 3 }),
  { page: 3, action: "update-jump" }
);
// Page 1, a known anchor page, or a missing anchor never jump.
assert.equal(dsBrowseJump({ action: "update", prevPage: 1, target: 1, anchorPage: 2 }), null);
assert.equal(dsBrowseJump({ action: "update", prevPage: 2, target: 2, anchorPage: 2 }), null);
assert.equal(dsBrowseJump({ action: "update", prevPage: 2, target: 2, anchorPage: 0 }), null);

// Fetch older jumps to the tail page that holds the newly appended rows.
assert.deepEqual(
  dsBrowseJump({
    action: "older", prevPage: 1, target: 1, added: 50,
    stale: false, total: 150, perPage: 50, maxPage: 40,
  }),
  { page: 3, action: "older-jump" }
);
// Failed or empty fetches stay on the current page.
assert.equal(
  dsBrowseJump({ action: "older", prevPage: 1, target: 1, added: 0, total: 150 }),
  null
);
assert.equal(
  dsBrowseJump({ action: "older", prevPage: 1, target: 1, added: 50, stale: true, total: 150 }),
  null
);
// The tail jump never passes the 40-page archive window.
assert.deepEqual(
  dsBrowseJump({
    action: "older", prevPage: 1, target: 1, added: 50,
    total: 4000, perPage: 50, maxPage: 40,
  }),
  { page: 40, action: "older-jump" }
);

// Added ids are trimmed, deduplicated, and never include junk.
assert.deepEqual(dsBrowseAddedIds(["a", "a", " b ", "", "c"]), ["a", "b", "c"]);
assert.deepEqual(dsBrowseAddedIds(null), []);
assert.deepEqual(dsBrowseAddedIds(["x".repeat(81), "ok"]), ["ok"]);

console.log("ds-browse behaviour tests passed");
