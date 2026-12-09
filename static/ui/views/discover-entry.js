/* GUI v6 Discovery view. Native entry owns Discovery mounting contract while
 * controller supplies shared state and primitives. Keep API surface explicit. */
export const DISCOVER_VIEW = Object.freeze({ name: "discover", fallback: "gui-v6.js", status: "native" });

const REQUIRED = ["render", "state", "api", "el", "openModal", "toast"];

export function createDiscoverView(ctx) {
  if (!ctx || REQUIRED.some((key) => !ctx[key])) {
    throw new Error("Discovery view context incomplete");
  }
  return Object.freeze({
    render: (host) => ctx.render(host),
    state: ctx.state,
    load: ctx.load || (() => undefined),
    switchTab: ctx.switchTab || (() => undefined),
  });
}

export function renderDiscoverView(host, ctx) {
  return createDiscoverView(ctx).render(host);
}
