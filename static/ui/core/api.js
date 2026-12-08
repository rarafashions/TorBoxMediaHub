/* TorBox Media Hub - module: core/api.js (dipisah dari home.js) */
import { el } from "./dom.js";
/* ------------------------------ Toast --------------------------------- */

  let toastHost = null;

function toast(message, kind) {
    if (!toastHost) {
      toastHost = el("div", { class: "toast-host", role: "status", "aria-live": "polite" });
      document.body.append(toastHost);
    }
    const node = el("div", { class: `toast toast--${kind || "ok"}`, text: message });
    toastHost.append(node);
    setTimeout(() => {
      node.style.transition = "opacity .3s, transform .3s";
      node.style.opacity = "0";
      node.style.transform = "translateY(8px)";
      setTimeout(() => node.remove(), 320);
    }, 3400);
  }

/* ------------------------------ API ----------------------------------- */

  function logError(err) {
    if (window.console && console.warn) console.warn("[TMH/v2]", err);
  }

async function api(path, options) {
    const res = await fetch(path, options);
    let data = null;
    try {
      data = await res.json();
    } catch (_) {
      /* respons non-JSON (mis. 404 teks kosong) */
    }
    if (!res.ok || (data && data.ok === false)) {
      throw new Error((data && data.error) || `HTTP ${res.status}`);
    }
    return data;
  }

function jsonBody(payload) {
    return {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    };
  }

function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }
export { api, jsonBody, logError, sleep, toast, toastHost };