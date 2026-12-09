/* Library view module. Owns the Library render contract; the controller supplies
   its domain renderer plus shared state and primitives until full extraction. */
export const LIBRARY_VIEW = Object.freeze({
  name: "library",
  fallback: "gui-v6.js",
  status: "native",
});

export function renderLibraryView(host, ctx) {
  if (!ctx || typeof ctx.render !== "function") {
    throw new Error("Library view context missing render");
  }
  return ctx.render(host);
}
