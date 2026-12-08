/* TorBox Media Hub - module: core/modal.js (dipisah dari home.js) */
import { ICON, el } from "./dom.js";
/* ------------------------------ Modal --------------------------------- */

  const modalStack = [];

function openModal(options) {
    const opts = options || {};
    const overlay = el("div", {
      class: "modal",
      role: "dialog",
      "aria-modal": "true",
      "aria-label": opts.title || "Dialog",
    });
    const sheet = el("div", { class: "sheet" + (opts.wide ? " sheet--wide" : "") });
    const closeBtn = el("button", {
      class: "sheet__close",
      type: "button",
      "aria-label": "Tutup",
      html: ICON.x,
      onclick: () => closeModal(overlay),
    });

    const head = el(
      "div",
      { class: "sheet__head" },
      el(
        "div",
        { class: "sheet__heading" },
        el("h2", { class: "sheet__title", text: opts.title || "" }),
        opts.subtitle ? el("p", { class: "sheet__sub", text: opts.subtitle }) : null
      ),
      closeBtn
    );

    sheet.append(head);
    if (opts.body) sheet.append(el("div", { class: "sheet__body" }, opts.body));
    if (opts.footer) sheet.append(el("div", { class: "sheet__foot" }, opts.footer));
    overlay.append(sheet);

    overlay.addEventListener("click", (ev) => {
      if (ev.target === overlay) closeModal(overlay);
    });
    overlay.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") {
        ev.stopPropagation();
        closeModal(overlay);
      }
      if (ev.key === "Tab") {
        const focusable = sheet.querySelectorAll(
          'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
        );
        if (!focusable.length) return;
        const first = focusable[0];
        const last = focusable[focusable.length - 1];
        if (ev.shiftKey && document.activeElement === first) {
          ev.preventDefault();
          last.focus();
        } else if (!ev.shiftKey && document.activeElement === last) {
          ev.preventDefault();
          first.focus();
        }
      }
    });

    document.body.append(overlay);
    document.body.style.overflow = "hidden";
    modalStack.push({ overlay, sheet });
    requestAnimationFrame(() => overlay.classList.add("is-open"));
    const focusTarget = sheet.querySelector(".sheet__body input, .sheet__body button, .sheet__close");
    if (focusTarget) focusTarget.focus();

    if (opts.onClose) {
      overlay.addEventListener("tmh:closed", opts.onClose);
    }
    return { overlay, sheet, close: () => closeModal(overlay) };
  }

function closeModal(target) {
    let index = modalStack.length - 1;
    if (target) index = modalStack.findIndex((m) => m.overlay === target);
    if (index < 0) return;
    const entry = modalStack[index];
    modalStack.splice(index, 1);
    entry.overlay.dispatchEvent(new Event("tmh:closed"));
    entry.overlay.remove();
    if (!modalStack.length && !document.querySelector(".detail")) {
      document.body.style.overflow = "";
    }
  }

function closeAllModals() {
    while (modalStack.length) closeModal(modalStack[modalStack.length - 1].overlay);
  }

function confirmDialog(options) {
    const opts = options || {};
    return new Promise((resolve) => {
      let settled = false;
      const finish = (value) => {
        if (settled) return;
        settled = true;
        modal.close();
        resolve(value);
      };
      const footer = el(
        "div",
        { style: "display:flex;gap:8px;justify-content:flex-end;width:100%" },
        el("button", { class: "btn btn--ghost", type: "button", text: "Batal", onclick: () => finish(false) }),
        el("button", {
          class: "btn " + (opts.danger === false ? "btn--primary" : "btn--danger"),
          type: "button",
          text: opts.confirmLabel || "Lanjutkan",
          onclick: () => finish(true),
        })
      );
      const modal = openModal({
        title: opts.title || "Konfirmasi",
        body: el("p", { style: "margin:0;color:var(--text-2);line-height:1.6", text: opts.message || "" }),
        footer,
        onClose: () => {
          if (!settled) {
            settled = true;
            resolve(false);
          }
        },
      });
    });
  }
export { closeAllModals, closeModal, confirmDialog, modalStack, openModal };