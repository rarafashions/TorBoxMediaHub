const FIELD_LABELS = Object.freeze({
  title: "Title",
  release_date: "Release date",
  year: "Year",
  runtime: "Runtime",
  studio: "Studio",
  director: "Director",
  actresses: "Actresses",
  genres: "Genres",
  rating: "Rating",
});

const ASSET_STATES = Object.freeze([
  "candidate", "found", "missing", "invalid_url", "invalid_image",
  "unreachable", "load_error", "unsupported",
]);

/** Accept only the explicit media-to-catalog reference from the read contract. */
export function catalogReferenceDecision(mediaItem) {
  if (!mediaItem || typeof mediaItem !== "object" || mediaItem.content_category !== "jav") {
    return { kind: "none" };
  }
  if (!Object.prototype.hasOwnProperty.call(mediaItem, "catalog_refs")) {
    return { kind: "legacy" };
  }
  const refs = mediaItem.catalog_refs;
  if (!Array.isArray(refs) || refs.length !== 1) return { kind: "none" };
  const ref = refs[0];
  if (!ref || typeof ref !== "object"
    || !Number.isSafeInteger(ref.catalog_item_id) || ref.catalog_item_id <= 0
    || ref.namespace !== "jav_code"
    || typeof ref.value !== "string" || !ref.value.trim()
    || ref.match_method !== "exact_canonical_jav_code") {
    return { kind: "none" };
  }
  return { kind: "lookup", catalogItemId: ref.catalog_item_id };
}

function countLabel(value) {
  return Number.isSafeInteger(value) && value >= 0 ? String(value) : "Unavailable";
}

function textValue(value) {
  if (value == null) return "";
  if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  if (Array.isArray(value)) return value.map(textValue).filter(Boolean).join(", ");
  return "";
}

function definitionList(el, pairs) {
  const valid = pairs.filter(([, value]) => value !== "");
  if (!valid.length) return null;
  return el("dl", { class: "film-credits" }, ...valid.flatMap(([label, value]) => [
    el("dt", { text: label }), el("dd", { text: value }),
  ]));
}

function statusLabel(status) {
  if (status === "single_source") return "Single stored value";
  if (status === "conflict") return "Conflicting stored values";
  if (status === "missing") return "Missing";
  return "Status unavailable";
}

function renderMetadata(el, metadata) {
  const fields = Array.isArray(metadata.fields) ? metadata.fields : [];
  const fieldMap = new Map(fields
    .filter((field) => field && Object.prototype.hasOwnProperty.call(FIELD_LABELS, field.field_key))
    .map((field) => [field.field_key, field]));
  const missing = new Set(Array.isArray(metadata.missing_fields)
    ? metadata.missing_fields.filter((key) => Object.prototype.hasOwnProperty.call(FIELD_LABELS, key))
    : []);
  const rows = Object.entries(FIELD_LABELS).map(([key, label]) => {
    const field = fieldMap.get(key);
    const status = field && ["missing", "single_source", "conflict"].includes(field.status)
      ? field.status : missing.has(key) ? "missing" : "unavailable";
    const values = field && Array.isArray(field.values) ? field.values : [];
    const details = values.map((value) => definitionList(el, [
      ["Value", textValue(value && value.value)],
      ["Providers", textValue(value && value.provider_keys)],
      ["Observations", value && Number.isSafeInteger(value.observation_count) && value.observation_count >= 0 ? String(value.observation_count) : ""],
      ["First observed", textValue(value && value.first_observed_at)],
      ["Last observed", textValue(value && value.last_observed_at)],
    ])).filter(Boolean);
    return el("div", { class: "v6-tool", "data-catalog-field": key },
      el("h4", { class: "v6-tool__title", text: `${label} · ${statusLabel(status)}` }),
      ...(details.length ? details : [el("p", { class: "v6-panel__note", text: "No stored value." })]),
      field && field.truncated === true
        ? el("p", { class: "v6-panel__note", text: "More stored values exist than are shown here." })
        : null
    );
  });
  return el("section", { class: "v6-tool", "data-catalog-metadata": "true" },
    el("h3", { class: "v6-tool__title", text: `Metadata · ${statusLabel(metadata.status)} · ${countLabel(metadata.total_observations)} observations` }),
    metadata.truncated === true
      ? el("p", { class: "v6-panel__note", text: "Some metadata values are not shown because this response is bounded." })
      : null,
    ...rows
  );
}

function renderAssets(el, assets) {
  const counts = assets.counts && typeof assets.counts === "object" ? assets.counts : {};
  const validCounts = ASSET_STATES.every((state) => Number.isSafeInteger(counts[state]) && counts[state] >= 0)
    && Number.isSafeInteger(assets.total) && assets.total >= 0
    && ASSET_STATES.reduce((sum, state) => sum + counts[state], 0) === assets.total;
  const countsText = validCounts
    ? ASSET_STATES.map((state) => `${state.replaceAll("_", " ")} ${counts[state]}`).join(" · ")
    : "Asset state counts unavailable for this response.";
  const items = Array.isArray(assets.items) ? assets.items : [];
  const rows = items.map((asset) => definitionList(el, [
    ["Asset", textValue(asset && asset.asset_kind)],
    ["Provider", textValue(asset && asset.provider_key)],
    ["State", ASSET_STATES.includes(asset && asset.state) ? asset.state.replaceAll("_", " ") : "Unknown"],
    ["MIME type", textValue(asset && asset.mime_type)],
    ["Size", Number.isSafeInteger(asset && asset.byte_size) && asset.byte_size >= 0 ? `${asset.byte_size} bytes` : ""],
    ["Verified", textValue(asset && asset.verified_at)],
    ["Updated", textValue(asset && asset.updated_at)],
    ["Local file", asset && typeof asset.has_local_file === "boolean" ? (asset.has_local_file ? "Available" : "Not stored locally") : "Unknown"],
  ])).filter(Boolean);
  return el("section", { class: "v6-tool", "data-catalog-assets": "true" },
    el("h3", { class: "v6-tool__title", text: `Assets · ${countLabel(assets.total)} total` }),
    el("p", { class: "v6-panel__note", text: countsText }),
    assets.truncated === true
      ? el("p", { class: "v6-panel__note", text: `Showing ${items.length} of ${countLabel(assets.total)} asset records.` })
      : null,
    ...(rows.length ? rows : [el("p", { class: "v6-panel__note", text: "No asset records." })])
  );
}

/** Build bounded, text-only catalog provenance. Only allowlisted contract fields are rendered. */
export function renderCatalogProvenance(el, item) {
  const metadata = item && item.metadata;
  const assets = item && item.assets;
  const section = el("section", { class: "v6-tool", "data-catalog-provenance": "true" },
    el("h3", { class: "v6-tool__title", text: "Local catalog provenance" }));
  if (!metadata || typeof metadata !== "object" || !assets || typeof assets !== "object") {
    section.append(el("p", { class: "v6-panel__note", text: "Provenance details unavailable from this server version." }));
    return section;
  }
  const rows = Array.isArray(metadata.fields) ? metadata.fields : [];
  const assetItems = Array.isArray(assets.items) ? assets.items : [];
  const emptyAssetCounts = ASSET_STATES.every((state) => assets.counts
    && Object.prototype.hasOwnProperty.call(assets.counts, state)
    && assets.counts[state] === 0);
  if (metadata.status === "missing" && rows.length === 0
    && metadata.total_observations === 0 && assets.total === 0
    && assetItems.length === 0 && emptyAssetCounts) {
    section.append(el("p", { class: "v6-panel__note", text: "No local observations/assets recorded." }));
    return section;
  }
  section.append(renderMetadata(el, metadata), renderAssets(el, assets));
  return section;
}

export function catalogProvenanceErrorMessage(status) {
  if (status === 404) return "Catalog item was not found.";
  if (status === 500) return "Catalog data is unavailable.";
  return "Local catalog provenance could not be loaded.";
}
