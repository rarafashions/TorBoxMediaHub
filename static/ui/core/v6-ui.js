/* GUI v6 shared UI primitives. Native ES module, no bundler. */
import { el } from "./dom.js";

let toastHost = null;

export function toast(msg, kind) {
  if (!toastHost || !toastHost.isConnected) {
    toastHost = el("div", { class: "v6-toast-host", role: "status", "aria-live": "polite" });
    document.body.append(toastHost);
  }
  const tone = kind === "error" || kind === "warn" || kind === "ok"
    ? kind
    : (/gagal|error|ditolak|tidak valid|terputus/i.test(String(msg || "")) ? "error" : "ok");
  const node = el("div", { class: `v6-toast v6-toast--${tone}`, text: msg });
  toastHost.append(node);
  setTimeout(() => {
    node.classList.add("is-leaving");
    setTimeout(() => node.remove(), 240);
  }, 3400);
}

export function progressBar(value, cls) {
  const pct = Math.min(100, Math.max(0, Number(value) || 0));
  return el("div", {
    class: "v6-meter",
    role: "progressbar",
    "aria-valuenow": String(Math.round(pct)),
    "aria-valuemin": "0",
    "aria-valuemax": "100",
  }, el("span", {
    class: `v6-meter__fill ${cls || ""}`.trim(),
    style: `width:${pct}%`,
  }));
}

export function skeletonGrid(count, withHero) {
  const cards = Array.from({ length: count || 6 }, () =>
    el("div", { class: "v6-skeleton v6-skeleton--card", "aria-hidden": "true" })
  );
  return el("div", { "aria-busy": "true", "aria-label": "Memuat katalog..." },
    withHero ? el("div", { class: "v6-skeleton v6-skeleton--hero", "aria-hidden": "true" }) : null,
    el("div", { class: "v6-grid" }, ...cards)
  );
}

export function createConfirmDialog(openModal) {
  return function confirmDialog(options) {
    const opts = options || {};
    return new Promise((resolve) => {
      let settled = false;
      let dialog = null;
      const finish = (value) => {
        if (settled) return;
        settled = true;
        if (dialog) dialog.close();
        resolve(value);
      };
      const body = el("div", null,
        el("p", {
          class: "v6-panel__note",
          style: "margin:0 0 16px;white-space:pre-line;line-height:1.55",
          text: opts.message || "",
        }),
        el("div", { class: "v6-inline", style: "justify-content:flex-end" },
          el("button", {
            class: "v6-btn v6-btn--sm", type: "button",
            text: opts.cancelLabel || "Batal", onclick: () => finish(false),
          }),
          el("button", {
            class: "v6-btn v6-btn--sm " + (opts.danger === false ? "v6-btn--primary" : "v6-btn--danger"),
            type: "button", text: opts.confirmLabel || "Lanjutkan",
            onclick: () => finish(true),
          })
        )
      );
      dialog = openModal(opts.title || "Konfirmasi", body, () => {
        if (!settled) {
          settled = true;
          resolve(false);
        }
      });
    });
  };
}
