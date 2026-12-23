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
