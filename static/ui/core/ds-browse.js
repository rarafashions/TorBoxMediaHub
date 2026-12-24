/* Pure decisions for the DrunkenSlug Browse tab.
 *
 * The tab pages the saved SQLite table locally and only spends DrunkenSlug API
 * calls on Fetch new releases (page 1) and Fetch older (next API scan page).
 * When new releases arrive, the release that was at the top of the grid can
 * move to a later saved page, so the tab follows that release (anchor) instead
 * of trusting the old page number. Fetch older appends to the tail, so the tab
 * jumps to the last saved page to show what it just added. These rules live
 * here so Node behaviour tests and the browser both exercise the same code.
 */

export function dsBrowseAddedIds(value) {
  if (!Array.isArray(value)) return [];
  const seen = new Set();
  const out = [];
  for (const raw of value) {
    const id = String(raw == null ? "" : raw).trim();
    if (!id || id.length > 80 || seen.has(id)) continue;
    seen.add(id);
    out.push(id);
  }
  return out;
}

export function dsBrowseJump(input) {
  const opts = input || {};
  const action = String(opts.action || "");
  const prevPage = Math.max(1, Number(opts.prevPage) || 1);
  const target = Math.max(1, Number(opts.target) || 1);
  const anchorPage = Number(opts.anchorPage) || 0;
  const added = Number(opts.added) || 0;
  const stale = opts.stale === true;
  if (
    action === "update"
    && prevPage > 1
    && anchorPage > 0
    && anchorPage !== target
  ) {
    return { page: anchorPage, action: "update-jump" };
  }
  if (action === "older" && added > 0 && !stale) {
    const perPage = Math.max(1, Number(opts.perPage) || 50);
    const maxPage = Math.max(1, Number(opts.maxPage) || 40);
    const total = Math.max(0, Number(opts.total) || 0);
    const lastPage = Math.min(maxPage, Math.max(1, Math.ceil(total / perPage)));
    if (lastPage > target) {
      return { page: lastPage, action: "older-jump" };
    }
  }
  return null;
}

function httpsUrl(value) {
  const text = String(value == null ? "" : value).trim();
  return /^https:\/\//i.test(text) ? text : "";
}

/* Cover decisions for the DrunkenSlug detail sheet.
 *
 * The server sends the release's own cover, the cached fallback of a matching
 * upload, and whether the own sample is a known 404. A known 404 skips the
 * broken image request and shows the missing-thumbnail note immediately; a
 * sibling source or fallback shows the borrowed-cover note instead of
 * pretending the artwork belongs to this upload.
 */
export function dsCoverPlan(item) {
  const row = item && typeof item === "object" ? item : {};
  const poster = row.poster && typeof row.poster === "object" ? row.poster : {};
  const posterUrl = httpsUrl(poster.url);
  const ownUrl = httpsUrl(row.cover_url) || httpsUrl(row.poster_url);
  const fallbackUrl = httpsUrl(row.fallback_cover_url);
  const fromSibling = String(poster.source || "") === "drunkenslug-sibling" && Boolean(posterUrl);
  const missing = poster.status === "missing" || row.poster_missing === true;
  let url = fromSibling ? posterUrl : (posterUrl || ownUrl);
  let fallback = !fromSibling && fallbackUrl && fallbackUrl !== url ? fallbackUrl : "";
  let usedFallback = fromSibling;
  let note = fromSibling ? "Cover from a matching upload." : "";
  if (missing && !fromSibling) {
    if (fallback) {
      url = fallback;
      note = "Cover from a matching upload.";
      usedFallback = true;
      fallback = "";
    } else {
      url = "";
      note = "No thumbnail on DrunkenSlug.";
    }
  }
  return { url, fallback, missing, fromSibling, usedFallback, note };
}

/* What the detail poster does after its current image fails to load. */
export function dsCoverErrorFallback(plan, usedFallback) {
  const current = plan && typeof plan === "object" ? plan : {};
  const fallback = httpsUrl(current.fallback);
  if (fallback && usedFallback !== true) {
    return {
      url: fallback,
      note: "Cover from a matching upload.",
      usedFallback: true,
    };
  }
  return {
    url: "",
    note: "No thumbnail on DrunkenSlug.",
    usedFallback: usedFallback === true,
  };
}

/* Seed card for opening a sibling upload's own detail sheet.
 *
 * The saved Browse row speaks the card vocabulary (published/size_bytes), so
 * the seed fills the grid-card date and id aliases the sheet already reads.
 */
export function dsSiblingDetailItem(sibling) {
  if (!sibling || typeof sibling !== "object") return null;
  const guid = String(sibling.nzb_item_id || "").trim();
  if (!guid) return null;
  const published = String(sibling.published || sibling.date || "");
  const size = Math.max(0, Number(sibling.size_bytes || sibling.file_size) || 0);
  const seed = {
    id: String(sibling.id || `drunkenslug:${guid}`),
    nzb_item_id: guid,
    title: String(sibling.title || "DrunkenSlug release"),
    published,
    date: published,
    size_bytes: size,
    file_size: size,
    source_kind: "drunkenslug",
  };
  if (sibling.grabs != null) seed.grabs = sibling.grabs;
  if (sibling.category) seed.category = String(sibling.category);
  const releaseUrl = httpsUrl(sibling.release_url);
  if (releaseUrl) seed.release_url = releaseUrl;
  const cover = String(sibling.poster_url || sibling.cover_url || "");
  if (cover) {
    seed.cover_url = cover;
    seed.poster_url = cover;
  }
  if (sibling.poster && typeof sibling.poster === "object") {
    seed.poster = sibling.poster;
  }
  return seed;
}

/* Short marker telling which sibling upload has a working cover. */
export function dsSiblingCoverLabel(status) {
  const value = String(status || "").trim().toLowerCase();
  if (value === "cached" || value === "found") return "Cover cached";
  if (value === "missing") return "No cover";
  if (value === "unknown") return "Cover unchecked";
  return "";
}

/* "N uploads" count: the open upload plus every listed sibling. */
export function dsUploadCount(siblings, declared) {
  const listed = Array.isArray(siblings) ? siblings.length : 0;
  const total = Math.max(0, Math.floor(Number(declared) || 0));
  return Math.max(listed + 1, total + 1);
}

/* Marker for a grid card whose cover would come from another upload, or whose
 * own DrunkenSlug sample already answered 404.
 *
 * The DrunkenSlug grid still uses a monogram tile, so this marker is plain
 * text beside the facts. A sibling marker comes first because it means the
 * card has artwork to borrow; ``poster_missing`` is only set for a fresh 404,
 * never for a cover the worker has not checked yet.
 */
export function dsCardCoverNote(item) {
  const row = item && typeof item === "object" ? item : {};
  const poster = row.poster && typeof row.poster === "object" ? row.poster : {};
  if (String(poster.source || "") === "drunkenslug-sibling") {
    return "Cover from another upload";
  }
  if (httpsUrl(row.fallback_cover_url)) return "Cover from another upload";
  if (row.poster_missing === true) return "No thumbnail on DrunkenSlug";
  return "";
}
