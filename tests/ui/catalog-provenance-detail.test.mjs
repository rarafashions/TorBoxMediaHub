import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  catalogProvenanceErrorMessage,
  catalogReferenceDecision,
} from "../../static/ui/core/catalog-provenance.js";

const validRef = {
  catalog_item_id: 42,
  namespace: "jav_code",
  value: "ABCD-123",
  match_method: "exact_canonical_jav_code",
};
const jav = { content_category: "jav", catalog_refs: [validRef] };

assert.deepEqual(catalogReferenceDecision(jav), { kind: "lookup", catalogItemId: 42 });
assert.deepEqual(catalogReferenceDecision({ content_category: "jav", catalog_refs: [] }), { kind: "none" });
assert.deepEqual(catalogReferenceDecision({ content_category: "jav" }), { kind: "legacy" });
for (const catalog_refs of [
  [validRef, validRef],
  [null],
  [{ ...validRef, catalog_item_id: "42" }],
  [{ ...validRef, catalog_item_id: 0 }],
  [{ ...validRef, namespace: "title" }],
  [{ ...validRef, value: " " }],
  [{ ...validRef, match_method: "approximate" }],
  "invalid",
]) {
  assert.deepEqual(catalogReferenceDecision({ content_category: "jav", catalog_refs }), { kind: "none" });
}
assert.deepEqual(catalogReferenceDecision({ content_category: "general_movie", catalog_refs: [validRef] }), { kind: "none" });
assert.equal(catalogProvenanceErrorMessage(404), "Catalog item was not found.");
assert.equal(catalogProvenanceErrorMessage(500), "Catalog data is unavailable.");
assert.equal(catalogProvenanceErrorMessage(undefined), "Local catalog provenance could not be loaded.");

const source = readFileSync(new URL("../../static/ui/core/catalog-provenance.js", import.meta.url), "utf8");
assert.match(source, /FIELD_LABELS/);
assert.match(source, /ASSET_STATES/);
for (const forbidden of ["content_hash", "reference_url", "file_path", "source_url"]) {
  assert.doesNotMatch(source, new RegExp(`\\[\\s*[\"']${forbidden}[\"']`));
}
console.log("catalog provenance reference and privacy tests passed");
