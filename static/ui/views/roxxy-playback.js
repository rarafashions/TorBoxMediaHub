/* Pure Roxxy metadata and stream-shape helpers. DOM/player orchestration stays
   in the controller; these functions only normalize provider payloads. */

export function roxxyDownloadMeta(meta, episode) {
  if (!meta) return {};
  if (!episode) return { ...meta };
  const seriesName = meta.name || "";
  const label = episode.label || (episode.episode ? `E${episode.episode}` : "");
  const name = [seriesName, label, episode.display_title || ""].filter(Boolean).join(" - ");
  const base = { ...meta };
  delete base.videos;
  delete base.series;
  delete base.links;
  return {
    ...base,
    name,
    title: name,
    series_title: seriesName,
    season_num: episode.season_group,
    episode_num: episode.episode,
    episode_title: episode.title || "",
    episode_id: episode.id,
    id: episode.id,
    in_library: Boolean(episode.in_library),
    library_match: episode.library_match || null,
  };
}

export function roxxyPlayableSubtitles(subtitles) {
  const tracks = [];
  const seen = new Set();
  (Array.isArray(subtitles) ? subtitles : []).forEach((entry) => {
    if (!entry) return;
    const url = String(entry.url || entry.vtt_url || entry.subtitle_url || "").trim();
    const rawLang = String(entry.lang || entry.language || entry.langName || entry.name || "").trim();
    const language = rawLang.toLowerCase();
    if (!url || !language || seen.has(language)) return;
    seen.add(language);
    tracks.push({
      url,
      lang: language,
      label: String(entry.label || entry.name || rawLang || language).slice(0, 64),
    });
  });
  return tracks;
}

export function playbackUrlShape(raw) {
  let url = String(raw || "");
  if (!url.includes("/api/adult/indo-site/stream?")) return url;
  const match = url.match(/[?&]url=([^&]+)/i);
  if (match) {
    try { url = decodeURIComponent(match[1]); } catch (_) { /* keep proxy form */ }
  }
  return url;
}

export function playbackKind(result, stream) {
  if (result && result.is_hls === true) return "hls";
  if (result && result.is_hls === false && !result.hls_unknown) return "progressive";
  if (stream && stream.is_hls === true) return "hls";
  if (stream && stream.is_hls === false) return "progressive";
  const url = playbackUrlShape((result && result.url) || (stream && stream.url) || "");
  if (/\.m3u8(?:[?#]|$)/i.test(url)) return "hls";
  if (/\.(?:mp4|m4v|webm|mov|mkv|avi|wmv|flv|mpd)(?:[?#]|$)/i.test(url)) return "progressive";
  const label = String((stream && (stream.name || stream.title)) || "");
  if (/\bhls\b/i.test(label)) return "hls";
  return "unknown";
}
