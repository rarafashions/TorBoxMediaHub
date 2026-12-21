/* One status vocabulary for every surface.
 *
 * Before this module, four dialects lived apart: `LIBRARY_STATES` in
 * components/library-status.js, `pill()`, the discovery/audit badge in
 * gui-v6.js, and the Roxxy/Finder category badge. The same state could render
 * with a different label, tone, or reason depending on the view.
 *
 * Rules:
 * - Every state exports `label`, `tone`, `icon`, `hint`, and `aria`.
 * - Views never hard-code a status string; they call this module.
 * - Tone names match the existing CSS suffixes so no class churn is needed.
 */
import { LIBRARY_STATES } from "./media-contract.js";

/* ------------------------------- helpers -------------------------------- */

function countSuffix(count) {
  return Number(count) > 1 ? ` (${Number(count)})` : "";
}

// Accept either an ISO timestamp (from tombstones) or an already formatted
// date so every "WAS IN LIBRARY" badge reads the same. Before this, discovery
// surfaces appended a raw ISO string while Roxxy formatted its own dates.
export function formatStatusDate(value, options = {}) {
  if (!value) return "";
  const text = String(value);
  if (!/^\d{4}-\d{2}-\d{2}/.test(text)) return text;
  const date = new Date(text.replace(" ", "T"));
  if (Number.isNaN(date.getTime())) return text;
  // A card badge carries the day only; the clock time stays in the hint and
  // aria text where there is room for it. "WAS IN LIBRARY · 13 Dec 2026,
  // 01:01" was wider than the poster and got clipped at the card edge.
  if (options.dateOnly) {
    return date.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
  }
  return date.toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
}

// Removal audit reason. Shared by discovery badges, Roxxy history, and the
// library intelligence view so "file deleted" always means the same thing.
export function removalReasonLabel(reason) {
  if (reason === "physical_delete") return "File deleted";
  if (reason === "missing_local_file") return "Local file is missing or may have moved";
  if (reason === "missing_cloud_file") return "File is no longer in TorBox Cloud";
  if (reason === "record_delete") return "Record deleted from Library";
  return "Previously in Library";
}

/* ------------------------------- library -------------------------------- */

export const LIBRARY_STATUS = Object.freeze({
  [LIBRARY_STATES.IN]: Object.freeze({
    tone: "ok",
    icon: "check",
    label: ({ count = 0 } = {}) => `IN LIBRARY${countSuffix(count)}`,
    hint: ({ count = 0, title = "" } = {}) => (
      Number(count) > 1
        ? `Already in Library (${count} items)`
        : title
          ? `Already in Library: ${title}`
          : "Already in Library"
    ),
    aria: ({ count = 0 } = {}) => (
      `${Number(count) || 1} ${Number(count) > 1 ? "copies" : "copy"} already in Library`
    ),
  }),
  [LIBRARY_STATES.WAS]: Object.freeze({
    tone: "was",
    icon: "refresh",
    label: ({ count = 0, date = "" } = {}) => {
      const shown = formatStatusDate(date, { dateOnly: true });
      return `WAS IN LIBRARY${countSuffix(count)}${shown ? ` · ${shown}` : ""}`;
    },
    hint: ({ count = 0, date = "", reason = "" } = {}) => {
      const shown = formatStatusDate(date);
      const base = removalReasonLabel(reason);
      return `${base}${shown ? ` · ${shown}` : ""}${Number(count) > 1 ? ` · ${count} items` : ""}`;
    },
    aria: ({ count = 0, date = "" } = {}) => {
      const shown = formatStatusDate(date);
      return `Previously in Library${Number(count) > 1 ? ` (${count} items)` : ""}${shown ? `, removed ${shown}` : ""}`;
    },
  }),
  [LIBRARY_STATES.NOT]: Object.freeze({
    tone: "",
    icon: "",
    label: () => "NOT IN LIBRARY",
    hint: () => "Not in Library",
    aria: () => "Not in Library",
  }),
});

export function libraryStatusMeta(state) {
  return LIBRARY_STATUS[state] || LIBRARY_STATUS[LIBRARY_STATES.NOT];
}

/* ------------------------------ operations ------------------------------- */

// Aliases keep the label honest while the tone stays correct: a "pending" job
// still renders the word PENDING but shares the queued colour.
const OPERATION_ALIASES = Object.freeze({
  pending: "queued",
  needs_review: "queued",
  missing: "queued",
  info: "idle",
  canceled: "cancelled",
});

export const OPERATION_STATUS = Object.freeze({
  queued: { tone: "queued", icon: "clock", hint: "Waiting in queue" },
  downloading: { tone: "downloading", icon: "download", hint: "Downloading" },
  running: { tone: "running", icon: "play", hint: "Running" },
  starting: { tone: "starting", icon: "play", hint: "Starting" },
  completed: { tone: "completed", icon: "check", hint: "Completed" },
  ok: { tone: "ok", icon: "check", hint: "Succeeded" },
  failed: { tone: "failed", icon: "x", hint: "Failed" },
  cancelled: { tone: "cancelled", icon: "x", hint: "Cancelled" },
  skipped: { tone: "skipped", icon: "minus", hint: "Skipped" },
  deleted: { tone: "deleted", icon: "trash", hint: "Deleted" },
  idle: { tone: "idle", icon: "", hint: "No activity" },
});

export function normalizeOperationStatus(status) {
  return String(status || "idle").trim().toLowerCase() || "idle";
}

export function operationStatusMeta(status) {
  const key = normalizeOperationStatus(status);
  return OPERATION_STATUS[OPERATION_ALIASES[key] || key] || OPERATION_STATUS.idle;
}

export function operationStatusTone(status) {
  return operationStatusMeta(status).tone;
}

export function operationStatusLabel(status) {
  return normalizeOperationStatus(status).toUpperCase();
}

/* --------------------------------- audit --------------------------------- */

// Audit/verification states used by library intelligence and subtitle audits.
export const AUDIT_STATUS = Object.freeze({
  verified: { tone: "ok", icon: "check", label: "VERIFIED", hint: "Verified track exists in the file" },
  flagged: { tone: "warn", icon: "flag", label: "FLAG ONLY", hint: "DB flags a subtitle, but the track is not verified" },
  missing: { tone: "warn", icon: "minus", label: "MISSING", hint: "No subtitle detected" },
  failed: { tone: "fail", icon: "x", label: "FAILED", hint: "Check failed" },
});

export function auditStatusMeta(status) {
  return AUDIT_STATUS[normalizeOperationStatus(status)] || AUDIT_STATUS.missing;
}

/* ------------------------------- subtitles ------------------------------- */

// Fase 11.11 — subtitle honesty. A language may have a forced-only track; that
// is not the same as "subtitle available". Provider states separate "empty"
// from "provider is erroring" or "cooldown after a limit".
export const SUBTITLE_KIND = Object.freeze({
  full: { label: "Full", short: "FULL", hint: "Covers all dialogue" },
  sdh: { label: "SDH/CC", short: "SDH", hint: "Includes sound and music descriptions" },
  forced: { label: "Forced", short: "FORCED", hint: "Only foreign dialogue in scenes spoken in another language" },
});

export function subtitleKindMeta(kind) {
  return SUBTITLE_KIND[String(kind || "full").toLowerCase()] || SUBTITLE_KIND.full;
}

export const SUBTITLE_PROVIDER_STATE = Object.freeze({
  ok: { tone: "ok", label: "Ready" },
  error: { tone: "warn", label: "Error" },
  cooling_down: { tone: "warn", label: "Cooldown" },
  unknown: { tone: "", label: "Not used yet" },
});

export function subtitleProviderStateMeta(state) {
  return SUBTITLE_PROVIDER_STATE[String(state || "unknown").toLowerCase()] || SUBTITLE_PROVIDER_STATE.unknown;
}

export function subtitleProviderStateText(provider) {
  const meta = subtitleProviderStateMeta(provider?.status);
  const name = provider?.label || provider?.provider || "Provider";
  if (meta.tone === "warn" && provider?.status === "cooling_down") {
    const seconds = Number(provider?.retry_after_seconds) || 0;
    return `${name}: cooldown ${seconds >= 60 ? `${Math.ceil(seconds / 60)} min` : `${seconds}s`}`;
  }
  if (provider?.status === "error") {
    const http = provider?.http_status ? ` (HTTP ${provider.http_status})` : "";
    return `${name}: error${http}`;
  }
  return `${name}: ${meta.label.toLowerCase()}`;
}

/* ------------------------------ tone classes ----------------------------- */

// Tone names are shared, but each CSS family spells its modifier differently
// (v6-badge uses --was, v6-tag uses --warn). One map keeps that in a single
// place instead of scattering class strings across views.
const TONE_CLASS = Object.freeze({
  "library-status": { ok: "library-status--in", was: "library-status--was" },
  "v6-badge": { ok: "v6-badge--ok", was: "v6-badge--was", warn: "v6-badge--warn", danger: "v6-badge--danger" },
  "v6-tag": { ok: "v6-tag--ok", was: "v6-tag--warn", warn: "v6-tag--warn" },
  tag: { ok: "tag--ok", was: "tag--was", warn: "tag--warn" },
  "card__lib-badge": { was: "card__lib-badge--was" },
  "v6-pill": {
    queued: "v6-pill--queued", downloading: "v6-pill--downloading", running: "v6-pill--running",
    starting: "v6-pill--starting", completed: "v6-pill--completed", ok: "v6-pill--ok",
    failed: "v6-pill--failed", cancelled: "v6-pill--cancelled", skipped: "v6-pill--skipped",
    deleted: "v6-pill--deleted",
  },
  pill: {
    queued: "pill--queued", downloading: "pill--downloading", running: "pill--running",
    starting: "pill--starting", completed: "pill--completed", ok: "pill--ok",
    failed: "pill--failed", cancelled: "pill--cancelled", skipped: "pill--skipped",
    deleted: "pill--deleted",
  },
});

export function statusToneClass(baseClass, tone) {
  if (!tone) return "";
  const family = TONE_CLASS[baseClass];
  return (family && family[tone]) || "";
}
