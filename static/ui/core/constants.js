/* TorBox Media Hub - module: core/constants.js (split from home.js) */
const CATEGORY_LABEL = {
    general_movie: "Movies",
    tv_show: "TV series",
    anime: "Anime",
    donghua: "Donghua",
    jav: "JAV",
    english_adult: "Adult",
    indo: "Indonesia",
    indo_movie: "Indonesia Movies",
    uncategorized: "Uncategorized",
  };

const CATEGORY_ORDER = [
    "general_movie",
    "tv_show",
    "anime",
    "donghua",
    "jav",
    "english_adult",
    "indo",
    "indo_movie",
    "uncategorized",
  ];

const SERIES_CATEGORIES = new Set(["tv_show", "anime", "donghua"]);

const SORT_LABEL = {
    newest: "Newest",
    oldest: "Oldest",
    title: "Title A-Z",
    rating: "Highest rating",
    year: "Newest year",
    size: "Largest size",
    episodes: "Most episodes",
    progress: "Lowest progress",
  };

const VIEW_TITLE = {
    home: "Home",
    discover: "Discovery",
    library: "Library",
    intelligence: "Library Intelligence",
    series: "Series",
    playlists: "Playlists",
    downloads: "Downloads",
    stats: "Stats",
    settings: "Settings",
  };

const QUALITY_TOKENS = [
    [/\b(2160p|4k|uhd)\b/i, 2160],
    [/\b(1440p|qhd)\b/i, 1440],
    [/\b(1080p|fhd|fullhd)\b/i, 1080],
    [/\b(720p)\b/i, 720],
    [/\b(576p|540p)\b/i, 576],
    [/\b(480p|sd)\b/i, 480],
    [/\b(360p)\b/i, 360],
  ];

const QUALITY_LABEL = {
    2160: "4K",
    1440: "1440p",
    1080: "1080p",
    720: "720p",
    576: "576p",
    540: "540p",
    480: "480p",
    360: "360p",
  };

const SUBTITLE_EXEMPT_CATEGORIES = new Set(["indo", "indo_movie"]);

/* The download panel can hold dozens of history rows; show a subset so the
     page stays readable and note the remaining count. */
  const ROW_LIMIT = 8;

/* ------------------------------ Settings ------------------------------ */

  const PLAYER_LABEL = { vlc: "VLC", mpv: "MPV", custom: "Custom Player" };

const SECRET_FIELDS = [
    {
      draft: "torbox",
      setting: "torbox_api_key",
      flag: "has_torbox_api_key",
      label: "TorBox API Key",
      hint: "Used for TorBox Cloud sync and downloads.",
    },
    {
      draft: "tpdb",
      setting: "tpdb_api_key",
      flag: "has_tpdb_api_key",
      label: "ThePornDB API Key",
      hint: "Metadata fallback for English Adult and JAV.",
    },
    {
      draft: "stashdb",
      setting: "stashdb_api_key",
      flag: "has_stashdb_api_key",
      label: "StashDB API Key",
      hint: "Optional English Adult fallback after ThePornDB (stash-box GraphQL).",
    },
    {
      draft: "nzbgeek",
      setting: "nzbgeek_api_key",
      flag: "has_nzbgeek_api_key",
      label: "NZBGeek API Key (premium)",
      hint: "Paid NZB indexer for finding new episodes. Optional; without a key, search only uses free NZB sources.",
    },
    {
      draft: "opensubtitles",
      setting: "opensubtitles_api_key",
      flag: "has_opensubtitles_api_key",
      label: "OpenSubtitles API Key",
      hint: "Optional. Tried after SubtitleDB when EN/ID subtitles are not found.",
    },
    {
      draft: "subdl",
      setting: "subdl_api_key",
      flag: "has_subdl_api_key",
      label: "SubDL API Key",
      hint: "Optional. Recommended for EN/ID subtitles, adult/alternative releases, and non-English titles (e.g. Czech).",
    },
  ];

const KEY_FORMAT = {
    torbox_api_key: { length: 36, hex: false },
    tmdb_api_key: { length: 32, hex: true },
    nzbgeek_api_key: { length: 32, hex: true },
  };

/* ----------------------------- Discovery v2 ---------------------------- */

  const DISCOVER_CATEGORIES = [
    { id: "general_movie", label: "Movies" },
    { id: "tv_show", label: "TV series" },
    { id: "anime", label: "Anime" },
    { id: "donghua", label: "Donghua" },
  ];

const DISCOVER_FEEDS = [
    { id: "trending", label: "Trending" },
    { id: "popular", label: "Popular" },
    { id: "top_rated", label: "Rating" },
  ];

const ADULT_STATUS_LABEL = {
    ok: "active",
    cooldown: "temporary cooldown",
    blocked: "blocked",
    search_only: "search only",
    disabled: "disabled",
    mode_unsupported: "mode unsupported",
  };

const ADULT_GATE_KEY = "tbh_adult_v2_gate";
export { ADULT_GATE_KEY, ADULT_STATUS_LABEL, CATEGORY_LABEL, CATEGORY_ORDER, DISCOVER_CATEGORIES, DISCOVER_FEEDS, KEY_FORMAT, PLAYER_LABEL, QUALITY_LABEL, QUALITY_TOKENS, ROW_LIMIT, SECRET_FIELDS, SERIES_CATEGORIES, SORT_LABEL, SUBTITLE_EXEMPT_CATEGORIES, VIEW_TITLE };