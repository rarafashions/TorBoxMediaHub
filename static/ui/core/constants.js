/* TorBox Media Hub - module: core/constants.js (dipisah dari home.js) */
const CATEGORY_LABEL = {
    general_movie: "Film",
    tv_show: "Serial TV",
    anime: "Anime",
    donghua: "Donghua",
    jav: "JAV",
    english_adult: "Adult",
    indo: "Indonesia",
    indo_movie: "Indonesia Movies",
    uncategorized: "Belum Dikategorikan",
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
    newest: "Terbaru",
    oldest: "Terlama",
    title: "Judul A-Z",
    rating: "Rating tertinggi",
    year: "Tahun terbaru",
    size: "Ukuran terbesar",
    episodes: "Episode terbanyak",
    progress: "Progres terendah",
  };

const VIEW_TITLE = {
    home: "Beranda",
    discover: "Discovery",
    library: "Library",
    intelligence: "Library Intelligence",
    series: "Serial",
    playlists: "Playlist",
    downloads: "Unduhan",
    stats: "Statistik",
    settings: "Pengaturan",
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

const SUBTITLE_EXEMPT_CATEGORIES = new Set(["indo", "indo_movie", "english_adult"]);

/* Panel unduhan bisa memuat puluhan riwayat; tampilkan sebagian agar
     halaman tetap terbaca, sisanya diberi catatan jumlah. */
  const ROW_LIMIT = 8;

/* ------------------------------ Settings ------------------------------ */

  const PLAYER_LABEL = { vlc: "VLC", mpv: "MPV", custom: "Custom Player" };

const SECRET_FIELDS = [
    {
      draft: "torbox",
      setting: "torbox_api_key",
      flag: "has_torbox_api_key",
      label: "TorBox API Key",
      hint: "Dipakai untuk sinkronisasi TorBox Cloud dan unduhan.",
    },
    {
      draft: "tpdb",
      setting: "tpdb_api_key",
      flag: "has_tpdb_api_key",
      label: "ThePornDB API Key",
      hint: "Fallback metadata English Adult dan JAV.",
    },
    {
      draft: "nzbgeek",
      setting: "nzbgeek_api_key",
      flag: "has_nzbgeek_api_key",
      label: "NZBGeek API Key (premium)",
      hint: "Indexer NZB berbayar untuk pencarian episode baru. Opsional; tanpa key, pencarian hanya memakai NZB gratis.",
    },
    {
      draft: "opensubtitles",
      setting: "opensubtitles_api_key",
      flag: "has_opensubtitles_api_key",
      label: "OpenSubtitles API Key",
      hint: "Opsional. Dicoba setelah SubtitleDB bila subtitle EN/ID tidak ditemukan.",
    },
  ];

const KEY_FORMAT = {
    torbox_api_key: { length: 36, hex: false },
    tmdb_api_key: { length: 32, hex: true },
    nzbgeek_api_key: { length: 32, hex: true },
  };

/* ----------------------------- Discovery v2 ---------------------------- */

  const DISCOVER_CATEGORIES = [
    { id: "general_movie", label: "Film" },
    { id: "tv_show", label: "Serial TV" },
    { id: "anime", label: "Anime" },
    { id: "donghua", label: "Donghua" },
  ];

const DISCOVER_FEEDS = [
    { id: "trending", label: "Trending" },
    { id: "popular", label: "Populer" },
    { id: "top_rated", label: "Rating" },
  ];

const ADULT_STATUS_LABEL = {
    ok: "aktif",
    cooldown: "jeda sementara",
    blocked: "terblokir",
    search_only: "hanya pencarian",
    disabled: "nonaktif",
    mode_unsupported: "mode tidak didukung",
  };

const ADULT_GATE_KEY = "tbh_adult_v2_gate";
export { ADULT_GATE_KEY, ADULT_STATUS_LABEL, CATEGORY_LABEL, CATEGORY_ORDER, DISCOVER_CATEGORIES, DISCOVER_FEEDS, KEY_FORMAT, PLAYER_LABEL, QUALITY_LABEL, QUALITY_TOKENS, ROW_LIMIT, SECRET_FIELDS, SERIES_CATEGORIES, SORT_LABEL, SUBTITLE_EXEMPT_CATEGORIES, VIEW_TITLE };