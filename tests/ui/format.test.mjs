/* Behaviour test for the pure format helpers and their en-GB locale contract.
 *
 * Run directly with:  node tests/ui/format.test.mjs
 * The Python suite invokes this file and skips when Node is unavailable.
 */

import assert from "node:assert/strict";
import {
  bytesLabel,
  catLabel,
  dateLabel,
  numberLabel,
  runtimeLabel,
} from "../../static/ui/core/format.js";

// en-GB grouping: comma thousands, never the Indonesian dot separator.
assert.equal(numberLabel(1234567), "1,234,567");
assert.equal(numberLabel(2500), "2,500");
assert.equal(numberLabel(999), "999");
assert.equal(numberLabel(0), "0");
assert.equal(numberLabel(null), "0");
assert.equal(numberLabel(-1234567), "-1,234,567");

// en-GB short date: day before month, English month abbreviation.
assert.equal(dateLabel("2026-12-13T12:00:00"), "13 Dec 2026");
assert.equal(dateLabel("2026-01-02T12:00:00"), "2 Jan 2026");
assert.equal(dateLabel(""), "");
assert.equal(dateLabel("2026-99-99"), "2026-99-99");
assert.equal(dateLabel("2026-99-99T00:00:00"), "2026-99-99");

// Runtime uses the h/m suffixes, never the old Indonesian "j" for hours.
assert.equal(runtimeLabel(125), "2h 5m");
assert.equal(runtimeLabel(121), "2h 1m");
assert.equal(runtimeLabel(90), "1h 30m");
assert.equal(runtimeLabel(45), "45m");
assert.equal(runtimeLabel(0), "");
assert.equal(runtimeLabel(-5), "");

// Shared fallbacks stay aligned with the rest of the UI copy.
assert.equal(catLabel("general_movie"), "Movies");
assert.equal(catLabel("unknown-category"), "Other");
assert.equal(bytesLabel(0), "");
assert.equal(bytesLabel(500), "500 B");
assert.equal(bytesLabel(1536), "1.5 KB");

console.log("format behaviour tests passed");
