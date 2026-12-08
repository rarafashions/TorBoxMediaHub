/* TorBox Media Hub - module: views/roxxy.js (dipisah dari home.js) */
import { el } from "../core/dom.js";
function renderRoxxy() {
    const frame = el("iframe", {
      class: "roxxy-view__frame",
      src: document.body.classList.contains("v4-preview") ? "/roxxy?embed=1&visual=2" : "/roxxy?embed=1",
      title: "Katalog dan Video Feeds Roxxy",
      loading: "eager",
      referrerpolicy: "same-origin",
    });
    return el("section", { class: "view view--roxxy" },
      el("div", { class: "roxxy-view__shell" }, frame));
  }
export { renderRoxxy };