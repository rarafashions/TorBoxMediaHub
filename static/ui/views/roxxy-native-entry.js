/* Native v6 Roxxy render boundary.
   The controller still owns the domain renderer during incremental migration,
   while this entry keeps the view contract explicit and injectable. */

export const ROXXY_NATIVE_VIEW = Object.freeze({
  name: "roxxy",
  fallback: "gui-v6.js",
  status: "native",
});

export function renderRoxxyView(host, ctx) {
  if (!ctx || typeof ctx.renderRoxxy !== "function") {
    throw new Error("Roxxy view context missing renderRoxxy");
  }
  return ctx.renderRoxxy(host);
}
