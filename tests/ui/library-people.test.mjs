/* Behaviour test for the pure Library person suggestion rules.
 *
 * Run directly with:  node tests/ui/library-people.test.mjs
 * The Python suite invokes this file and skips when Node is unavailable.
 */

import assert from "node:assert/strict";
import {
  libraryPeopleNames,
  peopleFacetNames,
} from "../../static/ui/views/home-library-components.js";

const items = [
  {
    content_category: "general_movie",
    director: " Christopher Nolan ",
    cast: [{ name: "Tom Holland" }, { name: "  " }],
    actresses: ["Tom Holland", "Anne Hathaway"],
  },
  {
    content_category: "anime",
    director: "Hiroki Kazama",
    cast: [],
    actresses: [],
  },
  {
    content_category: "general_movie",
    director: "Christopher Nolan",
    cast: [{ name: "Anne Hathaway" }],
    actresses: ["tom holland "],
  },
];

// Director names come trimmed, sorted, and de-duplicated case-insensitively.
assert.deepEqual(libraryPeopleNames(items, "director", "all"), [
  "Christopher Nolan",
  "Hiroki Kazama",
]);
// A category view only suggests people who appear in that category.
assert.deepEqual(libraryPeopleNames(items, "director", "general_movie"), [
  "Christopher Nolan",
]);
assert.deepEqual(libraryPeopleNames(items, "director", "tv_show"), []);

// Cast merges TMDb objects with plain-name rows without duplicates.
assert.deepEqual(libraryPeopleNames(items, "cast", "all"), [
  "Anne Hathaway",
  "Tom Holland",
]);
assert.deepEqual(libraryPeopleNames(items, "cast", "general_movie"), [
  "Anne Hathaway",
  "Tom Holland",
]);
assert.deepEqual(libraryPeopleNames(items, "cast", "anime"), []);

// Empty, blank, non-array, and overly long values are ignored.
assert.deepEqual(
  libraryPeopleNames(
    [
      { director: "" },
      { director: "   " },
      { director: "x".repeat(121) },
      { director: "Ok" },
      null,
    ],
    "director",
    "all"
  ),
  ["Ok"]
);
assert.deepEqual(libraryPeopleNames(null, "cast", "all"), []);
assert.deepEqual(
  libraryPeopleNames([{ cast: "not-an-array", actresses: ["Ana"] }], "cast", ""),
  ["Ana"]
);

// Server facets return {name, count} entries; names are trimmed, de-duplicated
// case-insensitively, and sorted the same way as the local fallback.
assert.deepEqual(
  peopleFacetNames(
    {
      director: [
        { name: "Zoe Kravitz", count: 2 },
        { name: " abe ", count: 1 },
        { name: "Zoe Kravitz", count: 3 },
        "Direct Name",
        { name: "" },
        { name: "x".repeat(121) },
        { count: 4 },
        null,
      ],
    },
    "director"
  ),
  ["abe", "Direct Name", "Zoe Kravitz"]
);
// String-only and mixed payloads keep working; unknown lists fall back empty.
assert.deepEqual(
  peopleFacetNames({ cast: ["Tom Holland", { name: "tom holland" }, { name: "Ana" }] }, "cast"),
  ["Ana", "Tom Holland"]
);
assert.deepEqual(peopleFacetNames({ cast: [] }, "cast"), []);
assert.deepEqual(peopleFacetNames({ director: "not-a-list" }, "director"), []);
assert.deepEqual(peopleFacetNames(null, "director"), []);
assert.deepEqual(peopleFacetNames(undefined, "cast"), []);

console.log("library people behaviour tests passed");
