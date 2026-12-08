/* ==========================================================================
   TorBox Media Hub - App v2 entry (native ES modules, tanpa build step)
   Data: GET /api/bootstrap?playlist_scope=all
   Aksi: media, playlist, task, unduhan lokal, TorBox monitor.

   Prinsip:
   - Semua teks dari server dipasang lewat textContent (bukan innerHTML).
   - Satu sumber state; tampilan dirender ulang dari state.
   - Tidak ada URL bertanda tangan / API key yang ditampilkan.
   ========================================================================== */
import { state } from "./core/state.js";
import { registerViews } from "./core/registry.js";
import { loadAll } from "./core/store.js";
import { initNavbar, setView, viewFromHash } from "./core/router.js";
import { openDetail, openSeries, closeDetail } from "./views/detail.js";
import { groupSeries, mixedEntries, isEpisodeItem } from "./core/catalog.js";
import { loadDownloads } from "./views/downloads.js";
import { adultGateApproved } from "./views/discover.js";
import { renderHome } from "./views/home.js";
import { renderLibrary } from "./views/library.js";
import { renderSeriesView } from "./views/series.js";
import { renderPlaylistsView } from "./views/playlists.js";
import { renderDownloads } from "./views/downloads.js";
import { renderStats } from "./views/stats.js";
import { renderSettings } from "./views/settings.js";
import { renderLibraryIntelligence } from "./views/intelligence.js";
import { renderDiscover } from "./views/discover.js";
import { renderRoxxy } from "./views/roxxy.js";

registerViews({
  home: renderHome,
  library: renderLibrary,
  series: renderSeriesView,
  playlists: renderPlaylistsView,
  downloads: renderDownloads,
  stats: renderStats,
  settings: renderSettings,
  intelligence: renderLibraryIntelligence,
  discover: renderDiscover,
  roxxy: renderRoxxy,
});

document.addEventListener("DOMContentLoaded", () => {
  initNavbar();
  const startView = viewFromHash();
  state.view = startView;
  state.discover.adultApproved = adultGateApproved();
  if (location.hash && !String(location.hash).startsWith("#media-") && location.hash !== `#/${startView}`) {
    history.replaceState({ view: startView }, "", `#/${startView}`);
  }
  loadAll();
});

// Ekspos minimal untuk debugging manual di konsol
window.TMH = {
  state,
  load: loadAll,
  setView,
  openDetail,
  openSeries,
  closeDetail,
  groupSeries,
  mixedEntries,
  isEpisodeItem,
  loadDownloads,
};
