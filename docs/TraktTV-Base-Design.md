# DESIGN.md — Dark-Mode Trakt Media Dashboard

## 1. Aesthetic Direction & Atmosphere
- **Theme:** Cinema-grade obsidian dark mode inspired by modern streaming hubs and Trakt's signature crimson accent.
- **Core Principle:** Media artwork (posters and backdrops) provides the primary color; the UI shell remains low-contrast, matte, and unobtrusive so covers pop without eye strain.
- **Motion & Depth:** Subtle surface elevation via hairline borders (`1px solid rgba(255, 255, 255, 0.08)`) rather than heavy drop shadows. Smooth `150ms cubic-bezier(0.2, 0, 0, 1)` hover transitions.

## 2. Color System (CSS Custom Properties)
Define these tokens in the root stylesheet and use them strictly instead of raw hex values:

```css
:root {
  /* Backgrounds & Surfaces */
  --bg-canvas: #0b0d12;          /* Main page background */
  --bg-surface: #131720;         /* Cards, sidebar, navigation */
  --bg-surface-hover: #1a202c;   /* Interactive hover states */
  --bg-glass: rgba(19, 23, 32, 0.82); /* Sticky headers & scrobble bar */

  /* Brand & Accents */
  --accent-primary: #ed1c24;     /* Trakt Crimson (primary actions, progress) */
  --accent-primary-hover: #ff2e36;
  --accent-secondary: #8b5cf6;   /* Recommendations / AI match badges */

  /* Semantic Status */
  --status-watched: #10b981;     /* Watched checkmarks & synced state */
  --status-airing: #f59e0b;      /* Upcoming calendar air-time badges */
  --status-error: #ef4444;

  /* Typography */
  --text-primary: #f8fafc;       /* Titles, primary headings */
  --text-secondary: #94a3b8;     /* Metadata, years, episode codes */
  --text-muted: #64748b;         /* Timestamps, secondary labels */

  /* Borders */
  --border-subtle: rgba(255, 255, 255, 0.08);
  --border-focus: rgba(237, 28, 36, 0.5);
}
```

## 3. Typography & Hierarchy
- **Primary Font:** `'Inter', system-ui, -apple-system, sans-serif` for clean UI legibility.
- **Tabular Numbers:** Apply `font-variant-numeric: tabular-nums` to all episode codes (`S02E08`), runtime minutes, percentages (`74%`), and calendar air dates.
- **Scale:**
  - Page Title: `1.5rem` (24px), weight `700`, tracking `-0.02em`.
  - Section Header: `1.125rem` (18px), weight `600`.
  - Media Card Title: `0.9375rem` (15px), weight `600`, single-line truncate (`line-clamp-1`).
  - Metadata / Subtitles: `0.8125rem` (13px), weight `400`, `--text-secondary`.

## 4. Layout & Navigation Architecture
- **Shell Structure:**
  - **Left Sidebar (`240px` fixed on desktop, collapsible drawer on mobile):** Logo, primary views (*Dashboard*, *Up Next / Calendar*, *Watchlist & Lists*, *History*, *Recommendations*), and Trakt connection status pill at the bottom.
  - **Top Utility Bar (`64px` height, `backdrop-filter: blur(12px)`):** Global search input (for resolving Trakt/IMDb/TMDB IDs), explicit watched sync controls, and user avatar.
  - **Main Content Area:** Max width `1440px`, centered with `24px` (`1.5rem`) outer padding and `32px` vertical spacing between sections.
  - **Persistent Bottom Scrobble Bar (`72px` height, fixed bottom when active):** Displays currently playing title, episode code, live progress bar (`--accent-primary`), and **Pause / Stop** scrobble controls.

## 5. Core Media Components

### A. Poster Card (Movies, Shows, Recommendations)
- **Aspect Ratio:** Strictly `2:3` (`aspect-ratio: 2 / 3`) with `border-radius: 10px` and `overflow: hidden`.
- **Fallback Artwork:** When TMDB/Fanart poster URLs are missing, render a styled `--bg-surface` placeholder with centered title typography—never a broken image icon.
- **Hover Overlay:** Reveal quick-action icon buttons in the top-right corner (`+ Watchlist`, `✓ Mark Watched`) with a dark gradient scrim (`linear-gradient(to top, rgba(11,13,18,0.95), transparent)`).
- **Footer:** Title (`line-clamp-1`) + muted row showing release year and Trakt rating badge (e.g., `★ 8.4`).

### B. Episode / Calendar Card (Up Next & Airing Schedule)
- **Aspect Ratio:** `16:9` wide thumbnail (`border-radius: 10px`) for episode stills/backdrops.
- **Badges:** Top-left pill displaying season/episode code (`S03E04`) in `--bg-glass`; top-right pill displaying air time or relative date (`Tonight · 21:00`) in `--status-airing`.
- **Action:** Primary single-click `Check-in / Mark Watched` button aligned right.

### C. Active Scrobble Player Bar
- **Layout:** 3-column flex bar (`Now Playing Info` | `Interactive Progress Slider + Timestamp` | `Play / Pause / Stop Scrobble Actions`).
- **Threshold Indicator:** Subtle marker at `80%` on the progress track indicating Trakt's auto-watch completion threshold.

## 6. Interaction & State Rules (Python + HTMX / Jinja2)
- **Optimistic UI:** Watchlist toggles and "Mark Watched" buttons must swap button state immediately (`hx-swap="outerHTML"`) with a subtle loading spinner during API calls.
- **Skeleton Loaders:** Use pulsing `--bg-surface` placeholders matching exact `2:3` or `16:9` card dimensions while fetching `/recommendations` or `/calendars`.
- **Empty States:** Every list or calendar view must include a clean empty-state card with a clear call-to-action button (e.g., *"No episodes airing this week — Browse Recommendations"*).
- **Watched synchronization:** `scope=watched` is an explicit local-to-Trakt
  push. `scope=two_way` additionally pulls watched movies and exact show
  episodes, then additively marks matching local Library rows watched; it never
  clears local watched state.
- **Responsive Breakpoints:**
  - Poster Grids: `grid-template-columns: repeat(auto-fill, minmax(165px, 1fr))` with `16px` gap.
  - Episode Grids: `grid-template-columns: repeat(auto-fill, minmax(280px, 1fr))` with `16px` gap.
