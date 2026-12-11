/* Home view module owns home rendering contract. Controller supplies domain renderer. */
export const HOME_VIEW = Object.freeze({ name: "home", fallback: "gui-v6.js", status: "native" });
export { renderHomeExplore } from "./home-library-components.js";

export function renderHomeView(host, ctx) {
  if (!ctx || typeof ctx.renderHome !== "function") {
    throw new Error("Home view context missing renderHome");
  }
  return ctx.renderHome(host);
}
