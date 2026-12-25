/* Shared Discovery download requests (Fase 12.5 / D4, Fase 13 E3).
 *
 * Every Discovery surface used to spell out its own `fetch` body: the release
 * list, feed source rows, adult detail, Indo detail, stream analysis and the
 * local engine each repeated the same endpoints and field names. This module
 * owns that envelope so a new surface picks a request kind instead of copying
 * a payload.
 *
 * Since Fase 13 E3 every builder targets the single `POST /api/download/submit`
 * dispatcher. The server resolves the Library category and 18+ gate from
 * `source_key` + `kind`, so an old endpoint is never named by the client again.
 *
 * It stays pure: `downloadRequest()` returns `{endpoint, body}` and the caller
 * still sends it through the shared `api()` client, so busy indicators,
 * aborts, and the request policy keep working exactly as before.
 *
 * Definitions:
 *   torrent        cached or uncached magnet -> TorBox
 *   usenet         NZB file/indexer item     -> TorBox Usenet
 *   webdl          provider page             -> TorBox WebDL
 *   webdl_link     page URL with a category  -> TorBox WebDL (Indo)
 *   webdl_hoster   direct/hoster link        -> TorBox WebDL (generic route)
 *   local          yt-dlp/aria2c job         -> local engine
 */

export const DOWNLOAD_ENDPOINTS = {
  submit: "/api/download/submit",
};

/** Only an absolute HTTPS URL is worth handing to the server; it re-downloads
 * the cover itself, so a proxied `/api/...` path would be useless there. */
export function downloadablePoster(url) {
  const raw = String(url || "").trim();
  return /^https:\/\//i.test(raw) ? raw : "";
}

function unwrapPosterUrl(url) {
  const direct = downloadablePoster(url);
  if (direct) return direct;
  const raw = String(url || "").trim();
  const qIdx = raw.indexOf("?");
  if (raw.startsWith("/api/") && qIdx !== -1) {
    try {
      return downloadablePoster(new URLSearchParams(raw.slice(qIdx + 1)).get("url"));
    } catch {
      return "";
    }
  }
  return "";
}

function resolvedPosterUrl(spec) {
  return (
    unwrapPosterUrl(spec.posterUrl)
    || unwrapPosterUrl(spec.metadata && spec.metadata.poster)
    || unwrapPosterUrl(spec.metadata && spec.metadata.background)
  );
}

function appendCommon(body, spec) {
  if (spec.title != null) body.title = spec.title;
  if (spec.category) body.category = spec.category;
  if (spec.sourceKey) body.source_key = String(spec.sourceKey).toLowerCase();
  if (spec.metadata) body.metadata = spec.metadata;
  if (spec.subtitles != null) body.subtitles = Array.isArray(spec.subtitles) ? spec.subtitles : [];
  if (spec.expectedFilename) body.expected_filename = spec.expectedFilename;
  if (spec.seriesTitle) body.series_title = spec.seriesTitle;
  if (spec.season != null) body.season = spec.season;
  if (spec.episode != null) body.episode = spec.episode;
  if (spec.replaceMediaId) body.replace_media_id = spec.replaceMediaId;
  if (spec.deleteRemoteOnReplace) body.delete_remote_on_replace = true;
  const poster = downloadablePoster(spec.posterUrl);
  const resolved = poster || resolvedPosterUrl(spec);
  if (resolved) body.poster_url = resolved;
  return body;
}

function submitRequest(body) {
  return { endpoint: DOWNLOAD_ENDPOINTS.submit, body };
}

/** Torrent or Usenet submission. `kind` defaults to torrent. */
export function torboxRequest(spec = {}) {
  const usenet = spec.kind === "usenet";
  const body = {
    kind: usenet ? "usenet" : "torrent",
    cache_mode: usenet || spec.cacheMode !== "cached" ? "uncached" : "cached",
  };
  if (usenet) {
    if (spec.nzbUrl) body.nzb_url = spec.nzbUrl;
    if (spec.nzbIndexer) body.nzb_indexer = spec.nzbIndexer;
    if (spec.nzbItemId) body.nzb_item_id = spec.nzbItemId;
  } else if (spec.magnet) {
    body.magnet = spec.magnet;
  }
  appendCommon(body, spec);
  return submitRequest(body);
}

/** Provider page -> TorBox WebDL (English Adult detail). */
export function webdlPageRequest(spec = {}) {
  const body = { kind: "webdl", url: spec.url || "", title: spec.title || "" };
  if (spec.sourceKey) body.source_key = String(spec.sourceKey).toLowerCase();
  if (spec.metadata) body.metadata = spec.metadata;
  const poster = downloadablePoster(spec.posterUrl);
  const resolved = poster || resolvedPosterUrl(spec);
  if (resolved) body.poster_url = resolved;
  return submitRequest(body);
}

/** Page URL plus an explicit library category (Indo sites). */
export function webdlLinkRequest(spec = {}) {
  const body = { kind: "webdl_link", url: spec.url || "", title: spec.title || "" };
  if (spec.category) body.category = spec.category;
  if (spec.sourceKey) body.source_key = String(spec.sourceKey).toLowerCase();
  const poster = downloadablePoster(spec.posterUrl);
  const resolved = poster || resolvedPosterUrl(spec);
  if (resolved) body.poster_url = resolved;
  return submitRequest(body);
}

/** Generic hoster/direct link -> TorBox WebDL (feed stream rows and Roxxy). */
export function webdlHosterRequest(spec = {}) {
  const body = { kind: "webdl_hoster", url: spec.url || "", title: spec.title || "" };
  if (spec.provider) body.provider = spec.provider;
  if (spec.providerId != null) body.provider_id = spec.providerId;
  appendCommon(body, spec);
  return submitRequest(body);
}

/** Local yt-dlp/aria2c job; the engine name is validated server-side. */
export function localRequest(spec = {}) {
  const body = {
    kind: "local",
    stream: spec.stream,
    meta: spec.meta || {},
    subtitles: Array.isArray(spec.subtitles) ? spec.subtitles : [],
  };
  if (spec.sourceKey) body.source_key = String(spec.sourceKey).toLowerCase();
  if (spec.engine === "yt-dlp" || spec.engine === "aria2c") body.engine = spec.engine;
  if (spec.convertMp4) body.convert_mp4 = true;
  return submitRequest(body);
}

/**
 * One dispatcher: `kind` picks the server-side field set, while every builder
 * returns the same `submit` endpoint. Unknown kinds fall back to `torrent`,
 * matching the server's own default.
 */
export function downloadRequest(kind, spec = {}) {
  switch (String(kind || "").toLowerCase()) {
    case "usenet":
      return torboxRequest({ ...spec, kind: "usenet" });
    case "webdl":
      return webdlPageRequest(spec);
    case "webdl_link":
      return webdlLinkRequest(spec);
    case "webdl_hoster":
      return webdlHosterRequest(spec);
    case "local":
      return localRequest(spec);
    default:
      return torboxRequest({ ...spec, kind: "torrent" });
  }
}
