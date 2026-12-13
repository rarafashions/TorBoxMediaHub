/* TorBox Media Hub - module: core/discovery-index.js (dipisah dari home.js) */
import { ICON, el } from "./dom.js";
import { state } from "./state.js";
import { libraryStatusNode, withLibraryState, LIBRARY_STATES } from "../components/library-status.js";
/* ------------------- Library match untuk Discovery --------------------- */

  let libraryIndexCache = null;

let tombstoneIndexCache = null;

function normalizeMatchText(value) {
    return String(value || "")
      .normalize("NFKC")
      .toLowerCase()
      .replace(/[._-]+/g, " ")
      .replace(/[^\p{L}\p{N}\s]/gu, " ")
      .replace(/\s+/g, " ")
      .trim();
  }

function buildDiscoveryIndex(rows) {
    const byCategory = new Map();
    for (const row of rows) {
      const category = String(row.content_category || "").toLowerCase();
      if (!category) continue;
      let bucket = byCategory.get(category);
      if (!bucket) {
        bucket = { tmdb: new Map(), anilist: new Map(), code: new Map(), exact: new Map(), rows: [] };
        byCategory.set(category, bucket);
      }
      const tmdb = String(row.tmdb_id || "").trim();
      if (tmdb) bucket.tmdb.set(tmdb, (bucket.tmdb.get(tmdb) || 0) + 1);
      const anilist = String(row.anilist_id || "").trim();
      if (anilist) bucket.anilist.set(anilist, (bucket.anilist.get(anilist) || 0) + 1);
      const code = String(row.code_id || row.jav_code || row.movie_code || row.code || "")
        .trim()
        .toUpperCase();
      if (code) bucket.code.set(code, (bucket.code.get(code) || 0) + 1);
      const norm = normalizeMatchText(
        row.title || row.original_title || row.normalized_title || row.series_title || row.file_name
      );
      const year = String(row.year || "").trim();
      if (!norm && !tmdb && !anilist && !code) continue;
      const key = `${norm}|${year}`;
      if (norm) bucket.exact.set(key, (bucket.exact.get(key) || 0) + 1);
      bucket.rows.push({
        norm, year, code, tmdb, anilist,
        deleted_at: row.deleted_at || "",
        delete_reason: row.delete_reason || "",
        title: row.title || row.file_name || "",
      });
    }
    return byCategory;
  }

function discoveryLibraryIndex() {
    const items = Array.isArray(state.items) ? state.items : [];
    // Catalog paging appends to the same array, so the length must be part of
    // the cache key or the index stays pinned to the first page.
    if (libraryIndexCache && libraryIndexCache.items === items && libraryIndexCache.count === items.length) {
      return libraryIndexCache.byCategory;
    }
    const byCategory = buildDiscoveryIndex(items);
    libraryIndexCache = { items, count: items.length, byCategory };
    return byCategory;
  }

function discoveryTombstoneIndex() {
    const marks = Array.isArray(state.marks) ? state.marks : [];
    if (tombstoneIndexCache && tombstoneIndexCache.marks === marks && tombstoneIndexCache.count === marks.length) {
      return tombstoneIndexCache.byCategory;
    }
    const byCategory = buildDiscoveryIndex(marks);
    tombstoneIndexCache = { marks, count: marks.length, byCategory };
    return byCategory;
  }

function matchDiscoveryBucket(bucket, item, options) {
    const allowContainment = !options || options.allowContainment !== false;
    if (!bucket || !item) return { count: 0 };
    const result = (rows, count = rows.length) => {
      const latest = rows
        .filter((row) => row.deleted_at)
        .sort((a, b) => String(b.deleted_at).localeCompare(String(a.deleted_at)))[0];
      return {
        count,
        deleted_at: latest ? latest.deleted_at : "",
        delete_reason: latest ? latest.delete_reason : "",
      };
    };

    // Canonical IDs from TMDb/AniList are the strongest signal.
    const tmdb = String(item.tmdb_id || "").trim();
    if (tmdb && bucket.tmdb.has(tmdb)) {
      return result(bucket.rows.filter((row) => row.tmdb === tmdb), bucket.tmdb.get(tmdb));
    }
    const anilist = String(item.anilist_id || "").trim();
    if (anilist && bucket.anilist.has(anilist)) {
      return result(bucket.rows.filter((row) => row.anilist === anilist), bucket.anilist.get(anilist));
    }
    const code = String(item.code_id || item.jav_code || item.movie_code || item.code || "")
      .trim()
      .toUpperCase();
    if (code && bucket.code.has(code)) {
      return result(bucket.rows.filter((row) => row.code === code), bucket.code.get(code));
    }

    const norm = normalizeMatchText(item.title || item.original_title || "");
    if (!norm) return { count: 0 };
    const year = String(item.year || "").trim();
    const direct = bucket.exact.get(`${norm}|${year}`);
    if (direct) return result(bucket.rows.filter((row) => row.norm === norm && row.year === year), direct);

    // Tombstones must not use loose substring containment: a short removed
    // title ("Spider-Man") would otherwise mark an unrelated still-present
    // title as "WAS IN LIBRARY". Only canonical IDs, codes, and exact
    // title+year are safe historical signals.
    if (!allowContainment) return { count: 0 };

    const matchedRows = [];
    const isAdult = String(item.category || "").toLowerCase() === "english_adult";
    for (const row of bucket.rows) {
      if (!row.norm) continue;
      if (row.norm === norm) {
        if (isAdult || !year || !row.year || row.year === year) matchedRows.push(row);
        continue;
      }
      const shorter = norm.length <= row.norm.length ? norm : row.norm;
      const longer = shorter === norm ? row.norm : norm;
      // Containment only for distinctive titles: at least two words or 8+ chars.
      if (shorter.length < 4 || !longer.includes(shorter)) continue;
      if (shorter.split(" ").length < 2 && shorter.length < 8) continue;
      // Mainstream keeps the year guard; the adult hint mirrors the server
      // matcher, which ignores year because provider years are unreliable.
      if (!isAdult && year && row.year && year !== row.year) continue;
      matchedRows.push(row);
    }
    return result(matchedRows);
  }

function discoverLibraryMatch(item) {
    if (!item) return { count: 0 };
    const category = String(item.category || "").toLowerCase();
    if (!category) return { count: 0 };
    return matchDiscoveryBucket(discoveryLibraryIndex().get(category), item);
  }

// A live row can sit under a different content category than the discovery
// item (classifier drift, adult vs mainstream, provider category). A tombstone
// must never win over a live row that exists anywhere, so check every bucket.
function discoverGlobalLibraryMatch(item) {
    if (!item) return { count: 0 };
    const direct = discoverLibraryMatch(item);
    if (direct.count) return direct;
    for (const bucket of discoveryLibraryIndex().values()) {
      const match = matchDiscoveryBucket(bucket, item);
      if (match.count) return match;
    }
    return { count: 0 };
  }

function discoverTombstoneMatch(item) {
    if (!item) return { count: 0 };
    const category = String(item.category || "").toLowerCase();
    if (!category) return { count: 0 };
    return matchDiscoveryBucket(discoveryTombstoneIndex().get(category), item, { allowContainment: false });
  }

function libraryBadgeNode(count, opts) {
    if (!count) return null;
    const options = opts || {};
    const label = `IN LIBRARY${count > 1 ? ` (${count})` : ""}`;
    const node = el("span", {
      class: options.tag ? "tag tag--ok tag--lib" : "card__lib-badge",
      html: `${ICON.check}<span>${label}</span>`,
    });
    node.title = `Sudah ada di Library${count > 1 ? ` (${count} item)` : ""}`;
    return node;
  }

function libraryHistoryReason(reason) {
    if (reason === "physical_delete") return "file dihapus";
    if (reason === "missing_local_file") return "file lokal hilang atau mungkin dipindahkan";
    if (reason === "missing_cloud_file") return "file sudah tidak ada di TorBox Cloud";
    if (reason === "record_delete") return "record dihapus dari Library";
    return "pernah ada di Library";
  }

function formatLibraryDate(value) {
    if (!value) return "";
    const date = new Date(String(value).replace(" ", "T"));
    return Number.isNaN(date.getTime())
      ? String(value)
      : date.toLocaleString("id-ID", { dateStyle: "medium", timeStyle: "short" });
  }

function wasLibraryBadgeNode(count, opts, match) {
    if (!count) return null;
    const options = opts || {};
    const date = formatLibraryDate(match && match.deleted_at);
    const label = `WAS IN LIBRARY${count > 1 ? ` (${count})` : ""}${date ? ` · ${date}` : ""}`;
    const node = el("span", {
      class: options.tag ? "tag tag--was tag--lib" : "card__lib-badge card__lib-badge--was",
      html: `${ICON.refresh}<span>${label}</span>`,
    });
    const reason = libraryHistoryReason(match && match.delete_reason);
    node.title = `${reason}${date ? ` · ${date}` : ""}${count > 1 ? ` · ${count} item` : ""}`;
    return node;
  }

function discoveryBadgeNode(item, opts) {
    const lib = discoverGlobalLibraryMatch(item);
    if (lib.count) return libraryBadgeNode(lib.count, opts);
    const was = discoverTombstoneMatch(item);
    if (was.count) return wasLibraryBadgeNode(was.count, opts, was);
    return null;
}

function discoveryStatusNode(item, opts) {
    const lib = discoverGlobalLibraryMatch(item);
    if (lib.count) return libraryStatusNode(withLibraryState(item, LIBRARY_STATES.IN), { ...(opts || {}), count: lib.count });
    const was = discoverTombstoneMatch(item);
    if (was.count) return libraryStatusNode(withLibraryState(item, LIBRARY_STATES.WAS, { was_library_match: was }), { ...(opts || {}), count: was.count, date: was.deleted_at });
    return libraryStatusNode(withLibraryState(item, LIBRARY_STATES.NOT), opts);
}
export { buildDiscoveryIndex, discoverLibraryMatch, discoverGlobalLibraryMatch, discoverTombstoneMatch, discoveryBadgeNode, discoveryStatusNode, discoveryLibraryIndex, discoveryTombstoneIndex, formatLibraryDate, libraryBadgeNode, libraryHistoryReason, libraryIndexCache, matchDiscoveryBucket, normalizeMatchText, tombstoneIndexCache, wasLibraryBadgeNode };
