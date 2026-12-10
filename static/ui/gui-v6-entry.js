/* GUI v6 application entry. The controller is the active v6 shell; retired
   page shells are compatibility-only and are not loaded here. */
import { V6_DOMAINS, V6_MIGRATION } from "./core/v6-domains.js";

export { V6_DOMAINS, V6_MIGRATION };

export function loadGuiV6Fallback() {
  const existing = document.querySelector('script[data-v6-fallback="1"]');
  if (existing) return existing;
  const script = document.createElement("script");
  script.type = "module";
  // The page stamps its content-derived version on <html data-app-version>.
  // Without it, fall back to an unversioned URL: those are short-lived (300s)
  // instead of being pinned immutable for a year like `?v=` URLs.
  const version = document.documentElement.dataset.appVersion || "";
  script.src = `/static/ui/gui-v6.js${version ? `?v=${encodeURIComponent(version)}` : ""}`;
  script.dataset.v6Fallback = "1";
  script.async = false;
  document.head.append(script);
  return script;
}

// Native v6 views may still use shared controller helpers until extraction is
// complete; no retired page shell is part of the runtime path.
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", loadGuiV6Fallback, { once: true });
} else {
  loadGuiV6Fallback();
}
