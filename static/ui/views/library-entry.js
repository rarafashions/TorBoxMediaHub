/* Library view module. Owns the Library render contract; the controller supplies
   its domain renderer plus shared state and primitives until full extraction. */
export const LIBRARY_VIEW = Object.freeze({
  name: "library",
  fallback: "gui-v6.js",
  status: "native",
});
export { renderLibraryFilters } from "./home-library-components.js";
export {
  renderLibraryCard,
  renderLibraryGrid,
  renderLibraryPagination,
  renderLibraryContent,
} from "./library-grid.js";
export {
  renderBulkBar,
  renderSubtitleAuditPanel,
  startSubtitleAudit,
  loadSubtitleAuditResults,
  toggleSelectPage,
  toggleSelectFiltered,
  bulkPlay,
  bulkSetWatched,
  bulkAddToPlaylist,
  bulkCreatePlaylist,
} from "./library-actions.js";

export function renderLibraryView(host, ctx) {
  if (!ctx || typeof ctx.renderLibrary !== "function") {
    throw new Error("Library view context missing renderLibrary");
  }
  return ctx.renderLibrary(host);
}
