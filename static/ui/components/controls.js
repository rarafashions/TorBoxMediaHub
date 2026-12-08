/* TorBox Media Hub - module: components/controls.js (dipisah dari home.js) */
import { CATEGORY_ORDER, SORT_LABEL } from "../core/constants.js";
import { el } from "../core/dom.js";
import { catLabel, numberLabel } from "../core/format.js";
/* ------------------------------ Library ------------------------------- */

  function chipRow(options) {
    const row = el("div", { class: "chips", role: "group", "aria-label": options.label || "Kategori" });
    for (const item of options.items) {
      const btn = el(
        "button",
        {
          class: "chip" + (item.active ? " is-active" : ""),
          type: "button",
          "aria-pressed": item.active ? "true" : "false",
          onclick: item.onclick,
        },
        el("span", { text: item.label }),
        item.count != null ? el("span", { class: "chip__count", text: numberLabel(item.count) }) : null
      );
      row.append(btn);
    }
    return row;
  }

function filterField(labelText, selectNode) {
    return el(
      "label",
      { class: "field" },
      el("span", { class: "field__label", text: labelText }),
      selectNode
    );
  }

function selectNode(options, current, onChange) {
    const node = el("select", { class: "select" });
    for (const opt of options) {
      node.append(el("option", { value: opt.value, text: opt.label }));
    }
    node.value = current;
    node.addEventListener("change", () => onChange(node.value));
    return node;
  }

function sortOptionsFor(view) {
    const base = ["newest", "oldest", "title", "rating", "year", "size"];
    if (view === "series") base.push("episodes", "progress");
    return base.map((v) => ({ value: v, label: SORT_LABEL[v] }));
  }

/* ---------------------------- Curation -------------------------------- */

  function field(labelText, control) {
    return el("label", { class: "field" }, el("span", { class: "field__label", text: labelText }), control);
  }

function textInput(value, attrs) {
    const props = Object.assign(
      { class: "input", type: "text", value: value == null ? "" : String(value) },
      attrs || {}
    );
    return el("input", props);
  }

function categorySelect(current) {
    const node = el("select", { class: "select" });
    for (const cat of CATEGORY_ORDER) {
      node.append(el("option", { value: cat, text: catLabel(cat) }));
    }
    node.value = CATEGORY_ORDER.includes(current) ? current : "uncategorized";
    return node;
  }
export { categorySelect, chipRow, field, filterField, selectNode, sortOptionsFor, textInput };