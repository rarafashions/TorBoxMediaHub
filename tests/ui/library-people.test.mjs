/* Behaviour test for the pure Library person suggestion rules.
 *
 * Run directly with:  node tests/ui/library-people.test.mjs
 * The Python suite invokes this file and skips when Node is unavailable.
 */

import assert from "node:assert/strict";
import {
  libraryPeopleEntries,
  libraryPeopleNames,
  peopleFacetEntries,
  peopleFacetNames,
  peopleOptionLabel,
  withActivePerson,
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

// The local fallback ranks by how many rows carry each person, and a title's
// own cast/actresses never count the same person twice.
const rankedItems = [
  { content_category: "general_movie", director: "Beta", cast: [{ name: "Zed" }], actresses: ["Ana"] },
  {
    content_category: "general_movie",
    director: "Alpha",
    cast: [],
    actresses: ["Zed", "zed", "Ana", { name: "Ana" }],
  },
  { content_category: "general_movie", director: "Beta", cast: [], actresses: ["Ana", "Mia"] },
];
assert.deepEqual(libraryPeopleNames(rankedItems, "director", "all"), ["Beta", "Alpha"]);
assert.deepEqual(libraryPeopleNames(rankedItems, "cast", "all"), ["Ana", "Zed", "Mia"]);
// The entry view keeps the counts so the datalist can label popular names.
assert.deepEqual(libraryPeopleEntries(rankedItems, "cast", "all"), [
  { name: "Ana", count: 3 },
  { name: "Zed", count: 2 },
  { name: "Mia", count: 1 },
]);

// Server facets return {name, count} entries; names are trimmed, ranked by
// count (highest first), de-duplicated case-insensitively, and tie-broken by
// locale order.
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
  ["Zoe Kravitz", "abe", "Direct Name"]
);
// Equal counts keep locale order, so the list stays deterministic; invalid or
// negative counts rank as zero.
assert.deepEqual(
  peopleFacetNames(
    {
      cast: [
        { name: "Big Ass", count: 122 },
        { name: "All Idols", count: 122 },
        { name: "Top Star", count: 200 },
        { name: "Rare Guest", count: 1 },
        { name: "Negative", count: -5 },
        { name: "String Only" },
        { name: "Bad Count", count: "many" },
      ],
    },
    "cast"
  ),
  ["Top Star", "All Idols", "Big Ass", "Rare Guest", "Bad Count", "Negative", "String Only"]
);
// The entry view keeps {name, count} so the datalist can label popular names.
assert.deepEqual(
  peopleFacetEntries(
    {
      director: [
        { name: "Anurag Basu", count: 2 },
        { name: " Aaron Sorkin ", count: 1 },
        "Christopher Nolan",
      ],
    },
    "director"
  ),
  [
    { name: "Anurag Basu", count: 2 },
    { name: "Aaron Sorkin", count: 1 },
    { name: "Christopher Nolan", count: 0 },
  ]
);

// Labels show the count only when a person recurs; singletons stay plain.
assert.equal(peopleOptionLabel({ name: "All Idols", count: 122 }), "All Idols (122)");
assert.equal(peopleOptionLabel({ name: "Anurag Basu", count: 2 }), "Anurag Basu (2)");
assert.equal(peopleOptionLabel({ name: "Christopher Nolan", count: 1 }), "Christopher Nolan");
assert.equal(peopleOptionLabel({ name: "Zero", count: 0 }), "Zero");
assert.equal(peopleOptionLabel({ name: "Bad", count: "many" }), "Bad");
assert.equal(peopleOptionLabel({ name: "String Two", count: "2" }), "String Two (2)");
assert.equal(peopleOptionLabel({ name: " Padded ", count: 3 }), "Padded (3)");
assert.equal(peopleOptionLabel(null), "");
// String-only and mixed payloads keep working; unknown lists fall back empty.
assert.deepEqual(
  peopleFacetNames({ cast: ["Tom Holland", { name: "tom holland" }, { name: "Ana" }] }, "cast"),
  ["Ana", "Tom Holland"]
);
assert.deepEqual(peopleFacetNames({ cast: [] }, "cast"), []);
assert.deepEqual(peopleFacetNames({ director: "not-a-list" }, "director"), []);
assert.deepEqual(peopleFacetNames(null, "director"), []);
assert.deepEqual(peopleFacetNames(undefined, "cast"), []);

// A capped facet list can miss the value a filter is currently set to, so the
// active name is appended without a count instead of being silently dropped.
const rankedCast = [
  { name: "All Idols", count: 122 },
  { name: "Big Ass", count: 122 },
];
assert.deepEqual(withActivePerson(rankedCast, "Rare Guest"), [
  { name: "All Idols", count: 122 },
  { name: "Big Ass", count: 122 },
  { name: "Rare Guest", count: 0 },
]);
assert.deepEqual(withActivePerson(rankedCast, " Padded ").at(-1), { name: "Padded", count: 0 });
assert.deepEqual(withActivePerson(rankedCast, "all idols"), rankedCast);
assert.deepEqual(withActivePerson(rankedCast, "  "), rankedCast);
assert.deepEqual(withActivePerson(rankedCast, null), rankedCast);
assert.deepEqual(withActivePerson(rankedCast, "x".repeat(121)), rankedCast);
assert.deepEqual(withActivePerson(null, "Ana"), [{ name: "Ana", count: 0 }]);

console.log("library people behaviour tests passed");
