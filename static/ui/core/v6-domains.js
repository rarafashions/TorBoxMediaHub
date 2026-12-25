/* GUI v6 domain registry. Native ES modules, no bundler. */
export const V6_DOMAINS = Object.freeze([
  "state", "api", "modal", "task", "playback", "library", "discovery", "news", "settings", "downloads", "intelligence", "stats", "playlists", "series", "trakt", "home", "roxxy",
]);

/*
 * Migration contract consumed by tooling and tests. Native entries own their
 * runtime and do not call back into legacy controller.
 */
export const V6_MIGRATION = Object.freeze({
  fallback: "gui-v6.js",
  entry: "gui-v6-entry.js",
  modules: Object.freeze({
    downloads: "views/downloads-entry.js",
    discovery: "views/discover-entry.js",
    home: "views/home-entry.js",
    intelligence: "views/intelligence-entry.js",
    library: "views/library-entry.js",
    news: "views/news-entry.js",
    playlists: "views/playlists-entry.js",
    roxxy: "views/roxxy-native-entry.js",
    series: "views/series-entry.js",
    settings: "views/settings-entry.js",
    stats: "views/stats-entry.js",
    trakt: "views/trakt-entry.js",
  }),
  // Home and Library now own the render boundary through explicit contexts.
  // Their domain helpers remain in the controller during this incremental
  // extraction; moving those helpers is the next safe slice.
  migrated: ["downloads", "intelligence", "news", "playlists", "series", "settings", "stats", "trakt", "home", "library"],
  native: ["downloads", "discovery", "intelligence", "news", "playlists", "series", "settings", "stats", "trakt", "home", "library", "roxxy"],
});
