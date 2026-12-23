/* Behaviour test for the pure DrunkenSlug Browse decisions.
 *
 * Run directly with:  node tests/ui/ds-browse.test.mjs
 * The Python suite invokes this file and skips when Node is unavailable.
 */

import assert from "node:assert/strict";
import {
  dsBrowseAddedIds,
  dsBrowseJump,
  dsCardCoverNote,
  dsCoverErrorFallback,
  dsCoverPlan,
  dsSiblingCoverLabel,
  dsSiblingDetailItem,
  dsUploadCount,
} from "../../static/ui/core/ds-browse.js";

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

// A known 404 skips the broken image request and explains the empty thumbnail.
const emptyCover = dsCoverPlan({
  cover_url: "https://drunkenslug.com/covers/sample/a_thumb.jpg",
  poster_missing: true,
  poster: { url: "https://drunkenslug.com/covers/sample/a_thumb.jpg", status: "missing", source: "drunkenslug" },
});
assert.equal(emptyCover.url, "");
assert.equal(emptyCover.note, "No thumbnail on DrunkenSlug.");
assert.equal(emptyCover.fallback, "");

// A sibling poster carries the borrowed-cover note instead of a missing note.
const borrowed = dsCoverPlan({
  fallback_cover_url: "https://drunkenslug.com/covers/sample/b_thumb.jpg",
  poster_missing: true,
  poster: {
    url: "https://drunkenslug.com/covers/sample/b_thumb.jpg",
    status: "found",
    source: "drunkenslug-sibling",
  },
});
assert.equal(borrowed.url, "https://drunkenslug.com/covers/sample/b_thumb.jpg");
assert.equal(borrowed.note, "Cover from a matching upload.");
assert.equal(borrowed.fallback, "");

// An unknown 404 still falls back to the cached sibling on image error once.
const pending = dsCoverPlan({
  cover_url: "https://drunkenslug.com/covers/sample/a_thumb.jpg",
  fallback_cover_url: "https://drunkenslug.com/covers/sample/b_thumb.jpg",
  poster: { url: "https://drunkenslug.com/covers/sample/a_thumb.jpg", status: "found", source: "drunkenslug" },
});
assert.equal(pending.url, "https://drunkenslug.com/covers/sample/a_thumb.jpg");
assert.equal(pending.fallback, "https://drunkenslug.com/covers/sample/b_thumb.jpg");
assert.equal(dsCoverErrorFallback(pending, false).url, pending.fallback);
assert.equal(dsCoverErrorFallback(pending, false).note, "Cover from a matching upload.");
assert.equal(dsCoverErrorFallback(pending, true).note, "No thumbnail on DrunkenSlug.");

// A sibling row becomes a detail seed for its own GUID.
const seed = dsSiblingDetailItem({
  id: "drunkenslug:abc",
  nzb_item_id: "abc",
  title: "FNS.288.1080p",
  published: "2026-12-22T19:19:02+00:00",
  size_bytes: 119151,
  grabs: 4,
  cover_url: "https://drunkenslug.com/covers/sample/abc_thumb.jpg",
  category: "XXX",
  release_url: "https://drunkenslug.com/details/abc",
  cover_status: "cached",
});
assert.equal(seed.nzb_item_id, "abc");
assert.equal(seed.date, "2026-12-22T19:19:02+00:00");
assert.equal(seed.source_kind, "drunkenslug");
assert.equal(seed.cover_url, "https://drunkenslug.com/covers/sample/abc_thumb.jpg");
assert.equal(seed.category, "XXX");
assert.equal(seed.release_url, "https://drunkenslug.com/details/abc");
assert.equal(dsSiblingDetailItem({ title: "No id" }), null);

// Cover markers and the uploads fold count.
assert.equal(dsSiblingCoverLabel("cached"), "Cover cached");
assert.equal(dsSiblingCoverLabel("missing"), "No cover");
assert.equal(dsSiblingCoverLabel("unknown"), "Cover unchecked");
assert.equal(dsSiblingCoverLabel(""), "");
assert.equal(dsUploadCount([{ nzb_item_id: "a" }], 1), 2);
assert.equal(dsUploadCount([], 3), 4);
assert.equal(dsUploadCount(null, 0), 1);

// The grid marker names a borrowed cover without changing the monogram tile.
assert.equal(
  dsCardCoverNote({ fallback_cover_url: "https://drunkenslug.com/covers/sample/b_thumb.jpg" }),
  "Cover from another upload"
);
assert.equal(
  dsCardCoverNote({
    poster: {
      url: "https://drunkenslug.com/covers/sample/b_thumb.jpg",
      source: "drunkenslug-sibling",
      status: "found",
    },
  }),
  "Cover from another upload"
);
assert.equal(
  dsCardCoverNote({ cover_url: "https://drunkenslug.com/covers/sample/a_thumb.jpg" }),
  ""
);
assert.equal(dsCardCoverNote({ fallback_cover_url: "http://insecure.example/x.jpg" }), "");
assert.equal(dsCardCoverNote(null), "");
// A fresh 404 says so on the card; an unchecked cover stays silent.
assert.equal(
  dsCardCoverNote({
    poster_missing: true,
    poster: {
      url: "https://drunkenslug.com/covers/sample/a_thumb.jpg",
      source: "drunkenslug",
      status: "missing",
    },
  }),
  "No thumbnail on DrunkenSlug"
);
assert.equal(
  dsCardCoverNote({
    poster_missing: false,
    poster: {
      url: "https://drunkenslug.com/covers/sample/a_thumb.jpg",
      source: "drunkenslug",
      status: "found",
    },
  }),
  ""
);
// Borrowed artwork still wins over the 404 marker.
assert.equal(
  dsCardCoverNote({
    poster_missing: true,
    fallback_cover_url: "https://drunkenslug.com/covers/sample/b_thumb.jpg",
  }),
  "Cover from another upload"
);

console.log("ds-browse behaviour tests passed");
