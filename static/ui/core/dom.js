/* TorBox Media Hub - module: core/dom.js (dipisah dari home.js) */
import { clampPercent } from "./format.js";
import { operationStatusLabel, operationStatusTone, statusToneClass } from "./status.js";
/* --------------------------- DOM helpers ------------------------------ */

  const $ = (sel, root) => (root || document).querySelector(sel);

function el(tag, props, ...children) {
    const node = document.createElement(tag);
    if (props) {
      for (const key in props) {
        const val = props[key];
        if (val == null || val === false) continue;
        if (key === "class") node.className = val;
        else if (key === "text") node.textContent = val;
        else if (key === "html") node.innerHTML = val;
        else if (key.startsWith("on") && typeof val === "function") {
          node.addEventListener(key.slice(2).toLowerCase(), val);
        } else if (key === "dataset") {
          Object.assign(node.dataset, val);
        } else {
          node.setAttribute(key, val === true ? "" : val);
        }
      }
    }
    for (const child of children.flat()) {
      if (child == null || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }

const svg = (path, extra) =>
    `<svg class="btn__svg" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"
      ${extra || ""}>${path}</svg>`;

const ICON = {
    play: svg('<path d="M8 5v14l11-7z" fill="currentColor" stroke="none"/>'),
    check: svg('<path d="M20 6 9 17l-5-5"/>'),
    // D-21a: the two positive Library states are carried by an icon, so the
    // verdict is readable at a glance without printing a sentence on a poster.
    bookmarkCheck: svg('<path d="M6 4h12a1 1 0 0 1 1 1v16l-7-4.4L5 21V5a1 1 0 0 1 1-1z"/><path d="m9.2 10.4 2.1 2.1 3.8-3.8"/>'),
    bookmark: svg('<path d="M6 4h12a1 1 0 0 1 1 1v16l-7-4.4L5 21V5a1 1 0 0 1 1-1z"/>'),
    history: svg('<path d="M3 12a9 9 0 1 0 3-6.7"/><path d="M3 4v5h5"/><path d="M12 8v4.3l3 1.9"/>'),
    plus: svg('<path d="M12 5v14M5 12h14"/>'),
    back: svg('<path d="m15 18-6-6 6-6"/>'),
    chevL: svg('<path d="m15 18-6-6 6-6"/>'),
    chevR: svg('<path d="m9 18 6-6-6-6"/>'),
    search: svg('<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>'),
    refresh: svg('<path d="M21 12a9 9 0 1 1-2.6-6.4M21 3v6h-6"/>'),
    trash: svg('<path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14"/>'),
    download: svg('<path d="M12 3v12m0 0 4-4m-4 4-4-4M4 19h16"/>'),
    x: svg('<path d="M18 6 6 18M6 6l12 12"/>'),
    list: svg('<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>'),
    film: svg('<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 4v16M17 4v16M3 9h4M3 15h4M17 9h4M17 15h4"/>'),
    tv: svg('<rect x="3" y="7" width="18" height="13" rx="2"/><path d="m8 3 4 4 4-4"/>'),
    activity: svg('<path d="M3 12h4l3 8 4-16 3 8h4"/>'),
    folder: svg('<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'),
    star: svg('<path d="m12 3 2.7 5.6 6.1.9-4.4 4.3 1 6.1-5.4-2.9-5.4 2.9 1-6.1L3.2 9.5l6.1-.9z"/>'),
    external: svg('<path d="M14 3h7v7M21 3l-9 9M10 5H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-5"/>'),
    spark: svg('<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5 18 18M18 6l-2.5 2.5M8.5 15.5 6 18"/>'),
    filter: svg('<path d="M3 4h18l-7 8.2V20l-4-2.2v-5.6z"/>'),
    chevD: svg('<path d="m6 9 6 6 6-6"/>'),
  };

function progressBar(value, extraClass) {
    return el(
      "div",
      { class: "progress" + (extraClass ? " " + extraClass : ""), role: "progressbar", "aria-valuenow": String(Math.round(clampPercent(value))), "aria-valuemin": "0", "aria-valuemax": "100" },
      el("div", { class: "progress__fill", style: `width:${clampPercent(value)}%` })
    );
  }

/* ------------------------------- Views -------------------------------- */

  const main = () => $("#v2-main");

function pill(status) {
    const tone = statusToneClass("pill", operationStatusTone(status)) || "pill--idle";
    return el("span", { class: `pill ${tone}`, text: operationStatusLabel(status) });
  }
export { $, ICON, el, main, pill, progressBar, svg };