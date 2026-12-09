/* GUI v6 state domain. Adapter keeps legacy state canonical during migration. */
export { state, ui } from "./state.js";
export const V6_STATE_DOMAIN = Object.freeze({ name: "state", status: "adapter", source: "state.js" });
