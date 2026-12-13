# TMH UI/UX Contract

Status: **active foundation for GUI v6**  
Scope: Home, Katalog, Your Videos, Series, Discovery Hub, Video Feeds/Roxxy,
Trakt, Playlist, Downloads, Intelligence, Settings, and all adult-gated
surfaces.

## Product boundary

- GUI v6 is the only actively developed application shell.
- v2, v3, v4, v5, `index.html`, and `templates/roxxy.html` are retired
  compatibility surfaces. They must not receive new features.
- Roxxy functionality is native inside the v6 `roxxy` view. `/roxxy` is not a
  second application UI.
- Adult provider boundaries, PornDB's separate catalogue, 18+ gates, and
  source-specific safety rules remain intact.

## Component contracts

### Buttons

Use shared v6 button classes and semantic roles:

| Role | Visual meaning |
| --- | --- |
| Primary | Main next action |
| Secondary | Supporting action |
| Success | Completed/available/send cached |
| Warning | Incomplete, uncertain, upgrade |
| Danger | Delete, disconnect, destructive action |
| Cancel | Abort an active operation; red outline/fill |

Every async button must disable itself, show progress text, restore itself in
`finally`, and expose the server error. Disabled buttons must explain why.

### Status vocabulary

Library state is exactly one of:

- `IN LIBRARY`
- `WAS IN LIBRARY`
- `NOT IN LIBRARY`

Other state families must not be mixed into Library badges:

- watch: `UNWATCHED`, `IN PROGRESS`, `WATCHED`
- source cache: `CACHED`, `UNCACHED`, `CACHE UNKNOWN`
- operation: `QUEUED`, `RUNNING`, `COMPLETED`, `FAILED`, `CANCELLED`

### Video cards

The compact order is poster, relevant state badges, title, one metadata line,
and one primary action. Secondary metadata belongs in hover/focus detail or the
detail drawer. Do not put a paragraph of provider text inside a card.

Library-state badges answer a discovery question: whether a provider result
already exists in the user's Library, existed there before, or has never been
added. Therefore:

- **Discovery, Video Feeds, Adult/Indo Finder, and Home discovery rails** may
  show `IN LIBRARY`, `WAS IN LIBRARY`, or `NOT IN LIBRARY`.
- **Finder Manual** is a dedicated Discovery tab immediately after Smart Indo
  Finder. It remains behind the adult gate and is limited to text/code
  availability searches plus cached/uncached/NZB submission actions.
- **Katalog** is already the Library surface, so its cards must not show an
  `IN LIBRARY` badge. The category badge remains visible.
- **Your Videos** is also a Library subset, so its cards and detail drawer must
  not show an `IN LIBRARY` badge.
- **Home local/smart rails** are Library rows and must not show the badge;
  only discovery-backed Home rails use the three-state status.

**Satu builder wajib.** Setiap kartu video di aplikasi — Home, Katalog, Your
Videos, Discovery (Film & Serial, Film Kurasi, English Adult, Feeds 18+,
Finder, Indo), Trakt, playlist, Serial, dan Roxxy — harus dirender oleh satu
builder kartu bersama (`static/ui/core/video-card.js`, `videoCard(item, spec)`).
Yang boleh berbeda hanya spec-nya: badge yang ditampilkan, kebijakan hover,
aksi, dan perilaku klik. Konsekuensi yang mengikat:

- Urutan fallback cover (poster → sumber → thumb/background → og:image →
  tpdb → inisial) dan atribut `srcset`/proxy tidak boleh ditulis ulang per
  layar.
- Badge Library (`IN`/`WAS`/`NOT IN`) memakai `libraryStatusNode` dan wajib ada
  di setiap permukaan non-Library yang menampilkan kandidat.
- Aksesibilitas kartu (`role`, `tabindex`, `aria-label`, Enter/Space) adalah
  bagian dari builder, bukan tambahan opsional.

**Indo Finder tidak menawarkan TorBox.** Hasil `source_kind = "indo_site"`
adalah halaman situs yang tidak dapat diunduh oleh TorBox (hosted). Kartu,
detail, dan tempel-tautan untuk sumber itu tidak boleh menampilkan tombol
kirim ke TorBox atau WebDL, dan tidak boleh menampilkan badge WebDL. Yang tetap
tersedia: tautan halaman rilis, pemutar web, serta unduhan lokal yt-dlp/aria2c.
Torrent dan NZB hasil pencarian Indo tetap boleh dikirim ke TorBox karena itu
magnet/indexer, bukan halaman situs.

### Search and filters

Search fields are compact by default and expand on focus. Filters use compact
chips or small inline selects; large standalone form boxes are prohibited
unless the field is multi-line or requires explanation.

### Async operations

Long operations use the shared operation contract: loading state, partial
results, provider-level diagnostics, progress where available, and a visible
red **Batal** control. User cancellation is not shown as a network failure.

Every API step that can take more than about a second must explain what is
happening instead of leaving a bare spinner: name the stage ("tahap 1",
"tahap 2", "indexer publik", "Prowlarr/Jackett"), say that already-rendered
results are usable, and keep the note visible until the step finishes or
fails. When a slow step is split into stages, render the fast stage first and
append the slow stage afterwards; never block the whole panel on the slowest
provider.

## Surface rules

### Home

Home is a cinematic dashboard: continue watching, recently added, smart rails,
and discovery highlights. It must not duplicate the complete Katalog browser
or expose a second Browse Katalog control.

### Your Videos

Your Videos is the premium/luxury home-theater surface. Cards are artwork-first
and command-light: no action-button rows on cards. Filtering is limited to
search, category, watched state, source, and compact advanced filters. Playback
and editing actions belong in the focused detail drawer.

### Discovery and Video Feeds

Discovery cards use the shared Library state, source card, capability, and
operation contracts. Direct Link, playback, torrents, NZB, and local engines
retain their provider-specific rules but share presentation.

#### Poster proxy and width variants

`GET /api/discover/poster-proxy?url=<absolute image URL>[&w=<token>]` streams a
remote cover through the server (public-URL guard, host allowlist, redirect
re-validation, size cap) and caches the body. Contracts:

- `url` must be `http(s)` and pass the public-URL guard; otherwise `403`.
- `w` is optional and only accepts `w92`, `w154`, `w185`, `w342`, `w500`,
  `w780`, or `original`. Anything else is `400` before any outbound request.
- Only `image.tmdb.org/t/p/<size>/…` paths are rewritten to `w`; every other
  host is served unchanged. The cache key is the rewritten URL, so each width
  is cached separately.
- The cache directory is pruned to 1200 files once it exceeds 1500 (at most
  once per 30 minutes), newest files retained.

Cards advertise `srcset` through `static/ui/core/posters.js`
(`posterAttributes`, `POSTER_WIDTHS = [185, 342, 500]`, `CARD_SIZES`). Sources
without width variants keep a single `src`. Detail sheets always use one
full-resolution source.

#### Cover loading policy (wajib)

- TMDb artwork may load directly (`srcset`). **Every other host must load
  through `/api/discover/poster-proxy`**; the browser never hotlinks an adult,
  Indo, feed, or site cover. A surface that renders `src="https://…"` for a
  non-TMDb cover is a defect.
- The proxy retries DNS-hijacked hosts through DoH with a pinned address, so a
  cover still resolves when the ISP sinkholes the site. Hosts listed in
  `TBH_PINNED_HOSTS` are pinned eagerly; other hosts are retried after a
  sinkhole-looking failure.
- One `coverAttrs(url)` helper (TMDb `srcset` vs proxied `src`) is used by
  cards, detail sheets, registry banners, and the Roxxy queue. Details use
  `coverSrc(url)` through `core/discovery/detail.js`; provider-specific cover
  hosts are not handled per screen.
- A detail sheet with no cover shows the initials fallback and a **Cari cover**
  control. It calls `POST /api/discovery/cover/resolve` (thin over
  `metadata_engine.resolve_cover_url`), which repeats the same fallback order,
  validates every candidate, and caches the image server-side. The returned
  URL is applied through `setDetailCover`, so it obeys this policy too.
- Streaming URLs are not proxied by this endpoint; playback keeps its
  VLC/MPV/local fallbacks.

#### Download submissions (wajib)

- One module builds every Discovery download envelope:
  `static/ui/core/discovery/download.js`. `downloadRequest(kind, spec)` returns
  `{endpoint, body}` for `torrent`, `usenet`, `webdl`, `webdl_link`,
  `webdl_hoster`, or `local`; callers send it through the shared `api()` client.
- Do not build an `add-cached` / `adult/webdl` / `link/webdl` / `local/start`
  body inline in a view. New fields belong in the module, not in a call site.
- The module enforces the shared rules: Usenet is always `uncached`; `poster_url`
  is forwarded only when it is an absolute **HTTPS** URL (the server downloads
  the cover itself, so proxied `/api/...` paths are dropped); the local `engine`
  is optional so the server can pick yt-dlp/aria2c from its own inspection.
- `webdl_link` carries the library `category` (Indo pages use `indo`); provider
  pages use `webdl` with the import metadata.
- Every submission carries a cover promise: `download_service.poster_promise`
  derives `poster: {url, source, status}` from `poster_url`/`metadata.poster`
  (HTTPS only) and marks it `pending` when empty. The import worker resolves a
  pending promise once through `metadata_engine.resolve_cover_url` and records
  `poster_status` `found` + `poster_source`, or `missing` + the attempted
  source. Indo/IndonesiaMovies imports are exempt (their covers belong to
  Roxxy). Do not add a second poster-resolution path in a view.

### Status vocabulary

Every status on every surface comes from `static/ui/core/status.js`. The module
exports, for each state, a `label`, `tone`, `icon`, `hint`, and `aria`:

- `LIBRARY_STATUS` — `IN LIBRARY`, `WAS IN LIBRARY`, `NOT IN LIBRARY`.
- `OPERATION_STATUS` — queued, downloading, running, starting, completed, ok,
  failed, cancelled, skipped, deleted, idle.
- `AUDIT_STATUS` — verified, flagged, missing, failed.

Views must not hard-code a status label or tone class. `statusToneClass()`
maps a tone to the CSS family (`v6-badge`, `v6-tag`, `library-status`, `tag`,
`card__lib-badge`, `v6-pill`, `pill`), so one state cannot render with a
different colour in another view. Removal reasons come from
`removalReasonLabel()`, and every date rendered inside a status uses
`formatStatusDate()` (id-ID, e.g. `13 Des 2026, 01.01`) instead of a raw ISO
string.

### Discovery provider status

Indexer state is reported per source, not as a single "search failed" flag.

- Every source row comes from `discovery_indexers.provider_diagnostic()` with
  `provider`, `key`, `status`, `count`, `http_status`, `retry_after_seconds`,
  `message`, `error_message`, and `elapsed_ms`. A skipped source adds
  `skipped: true` and `reason` (for example `cooldown` or `incomplete_config`).
- `status` is one of `results`, `no_results`, `auth_error` (401),
  `blocked` (403: the source refused access; not proof of a bad key),
  `rate_limited` (429), `http_error`, `request_error`, `cooldown`, `degraded`,
  `error`, `incomplete_config`, `unconfigured`, `idle`, `ok`.
- Quota text such as `(4990/5000)` becomes `limit_used`, `limit_total`, and
  `limit_note`; `retry in N` messages and the `Retry-After` header become
  `retry_after_seconds`, clamped to 30–86400 s for a 429.
  `provider_health_payload()` also exposes `paused_until` (local clock time a
  cooldown ends) and `limit_note` in `/api/discover/providers`.
- `/api/discover/search-cache` and `/api/movie-feeds/resolve` return
  `provider_notices` as human sentences produced by
  `provider_notice_text()` — never a bare `HTTP 403` or a raw exception. The UI
  renders them as note paragraphs and lists failing sources in
  `provider_errors`.
- The Settings indexer panel reads the same statuses, with
  `INDEXER_STATUS_LABELS` including `rate_limited` and `blocked`.

### Background jobs

- Every long-running worker is spawned through `job_registry.spawn()` with a
  stable name. `/api/task/status` returns
  `jobs: {active, total, jobs: [{name, label, running, seconds, error}]}`.
- Shutdown calls `job_registry.shutdown_budget(timeout)` which joins all tracked
  jobs under one shared deadline (default 5 s) and logs any `lingering` job, so
  a provider cannot hang process exit and a killed job is not silent.

### Subtitle honesty and timing

Subtitles are described per track, not just per language.

- `media_subtitles.track_kind` is `full`, `sdh`, or `forced`. A forced track is
  stored and playable but never satisfies `has_subtitle` or
  `subtitle_languages`; SDH does. `POST /api/media/<id>/subtitle/<language>`
  keeps searching when only a forced track exists and returns that track — with
  `track_kind: "forced"` — only as a labelled fallback.
- `/api/media/<id>` exposes `subtitle_tracks[]` as
  `{language, source: "embedded"|"external", kind, source_label}`. The UI shows
  the kind (`FULL`/`SDH`/`FORCED`) through `subtitleKindMeta()` in
  `static/ui/core/status.js`; views must not hard-code those labels.
- A missing subtitle is reported separately from a provider failure. Provider
  rows come from `subtitle_engine.subtitle_provider_states()` and carry
  `status` (`ok`/`error`/`cooling_down`), `retry_after_seconds`, `http_status`,
  and `message`. 404/503 responses include `providers`; a 429 starts a cooldown
  derived from `Retry-After` (clamped 30–86400 s) instead of pretending the
  provider found nothing.
- `POST /api/media/<id>/subtitle/<language>/shift` with
  `{"offset_ms": ±N}` rewrites a local SRT/VTT/ASS/SSA track in place
  (`|N| ≤ 60000`, `≠ 0`). Responses: `400` bad input, `404` unknown media/track,
  `409` embedded track, `200` `{offset_ms, backup}`. Exactly one `<file>.bak` is
  kept; encoding, BOM, and line endings are preserved, so a shift followed by
  its inverse is byte-identical. `/api/media/<id>/play` returns
  `subtitles[].kind` and a `vtt_url` with `?v=<mtime>` so a rewritten file is
  not served from browser cache.

### Trakt

Trakt follows the existing `docs/TraktTV-Base-Design.md` cinema dashboard
direction, while using TMH's shared card, badge, button, loading, and error
contracts.

The Trakt view is presented as a cinema dashboard: a branded hero/status area,
compact search controls and feed summary cards that also act as the
Recommended/Watchlist/Liked Lists navigator. It provides a read-only
movie/serial title search and an explicit **Sync watched** action. Sync is
one-way from local watched Library items to Trakt History, skips rows without
TMDB IDs, and never runs automatically.

`POST /api/trakt/sync` (`scope: "watched" | "two_way"`) returns
`submitted`, `movies`, `shows`, `skipped`, `skipped_no_id`,
`skipped_no_episode`, `added`, `existing`, and `not_found`. Counters are
flattened from Trakt's per-type objects (`added.movies`, `added.episodes`, …)
so a successful call never fails with a cast error. Shows are pushed as exact
episodes (`seasons[].episodes[]`); a show row without an episode number is
skipped rather than marking the whole series watched. `media_items` has no
`media_type` column, so the client/server derive movie vs show from
`content_category` and season/episode fields. The UI toast reports the skipped
breakdown and says so explicitly when nothing was submitted.

## Accessibility and responsive requirements

- Keyboard focus must be visible.
- Modals trap focus and return focus to the opener.
- Async changes use `aria-live` and `aria-busy`.
- No status may rely on color alone.
- Touch targets should be at least 44px.
- Layouts are verified at 390px, 768px, and 1280px.

## Migration rule

New UI work goes into v6 modules/components only. A legacy surface may receive
only a security, data-integrity, or compatibility fix. Before removing a
retired route or file, confirm no active v6 route, redirect, test fixture, or
API consumer still depends on its page shell.
