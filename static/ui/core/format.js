/* TorBox Media Hub - module: core/format.js (dipisah dari home.js) */
import { CATEGORY_LABEL } from "./constants.js";
/* --------------------------- Format helpers --------------------------- */

  function initials(title) {
    const words = String(title || "?")
      .replace(/[^\p{L}\p{N}\s]/gu, " ")
      .split(/\s+/)
      .filter(Boolean)
      .slice(0, 2);
    return words.map((w) => w[0].toUpperCase()).join("") || "?";
  }

function runtimeLabel(minutes) {
    const m = Number(minutes) || 0;
    if (m <= 0) return "";
    const h = Math.floor(m / 60);
    const rest = m % 60;
    return h > 0 ? `${h}j ${rest}m` : `${rest}m`;
  }

function bytesLabel(bytes) {
    const b = Number(bytes) || 0;
    if (b <= 0) return "";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let i = 0;
    let v = b;
    while (v >= 1024 && i < units.length - 1) {
      v /= 1024;
      i++;
    }
    return `${v.toFixed(v >= 10 || i === 0 ? 0 : 1)} ${units[i]}`;
  }

function numberLabel(n) {
    const v = Number(n) || 0;
    try {
      return new Intl.NumberFormat("id-ID").format(v);
    } catch (_) {
      return String(v);
    }
  }

function dateLabel(value) {
    if (!value) return "";
    const d = new Date(String(value));
    if (Number.isNaN(d.getTime())) return String(value).slice(0, 10);
    try {
      return d.toLocaleDateString("id-ID", { day: "numeric", month: "short", year: "numeric" });
    } catch (_) {
      return String(value).slice(0, 10);
    }
  }

function catLabel(cat) {
    return CATEGORY_LABEL[cat] || "Lainnya";
  }

function categoryBadgeTone(category) {
    const tones = {
      general_movie: "film",
      tv_show: "series",
      anime: "anime",
      donghua: "donghua",
      jav: "adult",
      english_adult: "adult",
      onlyfans: "adult",
      indo: "indonesia",
      indo_movie: "indonesia",
      uncategorized: "other",
    };
    return tones[String(category || "").toLowerCase()] || "other";
  }

function truthyFlag(value) {
    if (value === true) return true;
    return Number(value) === 1;
  }

function clampPercent(value) {
    const n = Number(value) || 0;
    return Math.max(0, Math.min(100, n));
  }

function normalizeProgress(value) {
    let n = Number(value) || 0;
    if (n > 0 && n <= 1) n *= 100;
    return clampPercent(n);
  }

function pct(part, total) {
    const t = Number(total) || 0;
    if (t <= 0) return 0;
    return clampPercent((Number(part) / t) * 100);
  }
export { bytesLabel, catLabel, categoryBadgeTone, clampPercent, dateLabel, initials, normalizeProgress, numberLabel, pct, runtimeLabel, truthyFlag };