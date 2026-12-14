/**
 * Shared scroll lock — the single owner of `document.body.style.overflow`.
 *
 * Two independent controllers used to write `body.style.overflow` directly:
 * GUI v6 modals and the Your Videos detail drawer. When the drawer captured
 * the page's current overflow while a modal had already set it to `hidden`,
 * the capture stored `hidden`, and closing the drawer restored `hidden` — the
 * whole page lost its scrollbar until a reload.
 *
 * A small reference counter keeps every overlay balanced: the page stays
 * locked while at least one overlay is open and is always released to the
 * empty value when the last one closes. Load it before any controller that
 * opens an overlay.
 */
(function () {
  "use strict";

  let locks = 0;

  function apply() {
    document.body.style.overflow = locks > 0 ? "hidden" : "";
  }

  window.TorBoxScrollLock = {
    lock() {
      locks += 1;
      apply();
    },
    unlock() {
      locks = Math.max(0, locks - 1);
      apply();
    },
    // Drop every outstanding lock, e.g. when a view is torn down.
    release() {
      locks = 0;
      apply();
    },
    get count() {
      return locks;
    },
  };
})();
