# Changelog

All notable changes to TorBox Media Hub. Format follows [Keep a Changelog](https://keepachangelog.com/); versions follow the git tags and `APP_VERSION` in `app.py`.

## [Unreleased]

Future development after `v1.9` will be recorded here.

### Added

- **Application documentation set.** `docs/TMH_APPLICATION_GUIDE.md` explains
  how the app is put together and operated (installation, environment,
  architecture, screens, pipelines, security boundaries, tests,
  troubleshooting). `docs/TMH_API_REFERENCE.md` lists every HTTP route per
  module, and `docs/TMH_DATA_MODEL.md` documents the SQLite tables. The three
  files are kept **local only** (`docs/*.md` is git-ignored) and link to the
  existing normative contracts instead of duplicating them.

### Changed

- **Discovery tab is compact and hierarchical.** The duplicate "Discovery"
  heading is gone and the seven channel tabs are underlined text tabs over a
  single hairline instead of pill chips. Film & Serial now stacks only two
  control rows above the grid: one glass toolbar (`#131720`, 12px radius) with
  a segmented type control (Film/Serial TV/Anime/Donghua), a divider, an
  "Urut" dropdown, a compact search capsule (icon + input + clear `×` + `Cari`,
  280px that widens to 360px on focus), and a "Sembunyikan di Library" toggle
  at the far right; then a muted `#94A3B8` meta strip such as
  `40 judul · Film · Trending`. Behaviour, endpoints, and the adult/feed/finder
  tabs are unchanged.
- **Film Kurasi follows the same hierarchy.** The two stacked pill rows and the
  duplicate "Film Kurasi" heading are replaced by underlined main-category
  sub-tabs (General Movies / Sexiest Movies of all time), one glass toolbar
  with the sub-categories as a segmented control and the refresh/enrich
  actions at the right, and a muted meta strip such as
  `500 film · Letterboxd Top 500 · halaman 1/11`. "Mesin Pencari Film" now
  uses the shared compact search capsule (wide variant) instead of its own
  full-width input row, and the tool folds into a single "Mesin Pencari Film"
  `<details>` row so it no longer adds a third control block above the grid.
  The 18+ gate and endpoints are unchanged.
- **English Adult 18+ follows the same hierarchy.** The stacked provider row,
  chip mode row, and full-width search input collapse into one glass toolbar:
  the "Sumber" dropdown, divider, mode segments (Populer/Terbaru/Rating
  Tertinggi), the shared compact search capsule, and the "Sembunyikan 18+"
  action at the right, with a muted meta strip such as
  `60 item · Semua sumber · Populer`. Blocked-source manual links fold into a
  `<details>` summary instead of taking a row above the grid. Provider and feed
  behaviour is unchanged.
- **The Discovery toolbar is three rows on a phone.** Below 860px the type
  and order controls travel together in one sideways-scrolling band
  (`.v6-toolbar__lead`), the search capsule takes the next row, and the
  remaining actions the third. Every control keeps a 40px target, so the
  measured height at 390px is 156px inside the D-05 budget of
  `48px × rows + 16px` (160px for three rows). Desktop rows are unchanged.
- **Smart Indo Finder follows the same hierarchy.** The duplicate "Smart Indo
  Finder" heading, the sort chip row, the standalone search bar, and the wall
  of one-line notes above the results are replaced by one glass toolbar (an
  "Urut" dropdown, divider, the shared compact search capsule, and the 18+
  exit), a muted meta strip such as
  `80 hasil Indo · Urut Relevan · 11 situs Indo`, then the grid. The catalog
  site/category selectors, the paste-link tool, the source list, and search
  intelligence/warnings/auto-add notes now fold into compact `<details>` rows
  (`Katalog situs Indo · 11 situs`, `Sumber pencarian: 11 situs video
  Indonesia`, `Info pencarian · 5 catatan`), cutting the poster grid's top
  offset roughly in half. Endpoints and the Indo isolation from English Adult
  are unchanged.
- **One card standard across the six Discovery surfaces (D-21).** Film &
  Serial, Film Kurasi, English Adult 18+, Discovery Feeds 18+, Adults Media
  Finder, and Smart Indo Finder now render the same card: at most two poster
  badges (rating and the three-state Library verdict) and one fact line
  `tahun | durasi | batas usia`, with missing fields omitted instead of padded
  to `—`. The category pill no longer repeats the active type tab. Source
  labels, WebDL, duration, date, id, quality, size, views, seeds/peers/leech/
  ratio, Tomat, and ranker reasons moved into the detail sheets, and the
  "Send to TorBox" button moved there too, so a card has one action (open the
  detail) and the artwork is never buried. Film & Serial also drops the episode
  count from the card and shows it in the sheet. The grids share
  `.v6-grid--discovery`: 8 columns at >=1400px, then 6, 4, and 2, with equal
  row heights; the first page requests 40 cards and "Muat lebih banyak" adds
  40 (adult feed, feeds 18+, and indo keep their provider batches until those
  server caps change). Endpoints and every fetch path are unchanged, and this
  supersedes the earlier per-card badge trimming in this release. Measured by
  `measure.py` rule D-21e and the discovery contract tests.
- **Discovery cards: Library state is an icon, and a Library item plays from
  the sheet.** "Not in Library" is the default and is no longer painted, so the
  grid stops showing a grey chip on every poster; "In Library" and "Was in
  Library" render as a 26px bookmark/history badge that cannot be clipped at a
  160px card width, with the full label kept in the tooltip and the
  screen-reader text. Opening a card whose live Library row is known now shows
  `Putar` (web player) as the primary action with `Putar VLC/MPV` beside it,
  and `Cari rilis` drops to secondary; the local Discovery index keeps the
  media id, so the sheet needs no extra request. D-21a/D-21d.

### Fixed

- **Overflowing view tabs are discoverable and always reachable.** Twelve
  view tabs are wider than the header's middle cell below ~1750px, and D-18
  forbids a second header row. `.v6-nav` is now an explicit scroll rail: the
  edge that still hides tabs fades (42px mask), `scroll-snap` keeps a label
  from resting half-cut, and `scrollNavToActive()` brings the selected tab into
  view, so "Statistik" and "Pengaturan" are never off-screen once chosen.
  Fitting all twelve labels at 1440px would need shorter copy or a second row,
  so it stays an open product decision.
- **"WAS IN LIBRARY" no longer runs past the poster.** Card badges clip to the
  card with an ellipsis (`inline-block` is what makes `text-overflow` apply),
  and the badge date drops the clock time and the year ("· 13 Des"); the full
  timestamp stays in the tooltip and aria text. The D-21a icon badge above
  supersedes the sentence on Discovery cards; the text form remains in detail
  sheets.
- **A button toggled with `hidden` is actually hidden.** `.v6-btn` sets
  `display: inline-flex`, which outranked the browser's `[hidden]` rule, so the
  `Batal` button next to `Cari rilis` was visible before any search had
  started. `.v6-btn[hidden] { display: none }` closes that gap.
- **The search capsule's clear button is a real target.** It is 28x28 on a
  pointer device and 40x40 on touch (the capsule is already 42px there), instead
  of a 23x16 glyph.
- **The busy indicator sits out of the way.** It moved from under the header
  (where it covered the Trakt `@me` link and page actions) to the bottom-left,
  above the footer, and the screenshot set now waits for idle so the pill no
  longer appears in every frame.

- **Top navigation bar is balanced on wide screens.** `.v6-header` is now a
  three-cell CSS grid (`auto minmax(0, 1fr) auto`) instead of flex with an
  absolutely centred nav, so the `v6-nav` pill is centred inside the flexible
  middle cell with equal gaps to the brand and the search/Sync Cloud/Scan Lokal
  group. Below 1180px the header becomes a two-row grid (brand + tools, then the
  nav spanning both columns) so the pill scrolls without overlapping the tools.
- **Series view no longer lists single adult/JAV films as one-episode series.**
  Every adult row and every JAV code carries a `series_title`, so the Series
  view previously grouped them as fake series. A category in
  `english_adult`/`jav`/`indo` now appears only when its group has at least
  three rows and at least three numbered episodes (`MIN_ADULT_PACK_ITEMS`),
  matching the database pack threshold. Split-scene films with a shared title
  but no episode numbers are excluded, and a category chip that no longer has
  a qualifying pack disappears/resets to "Semua serial". Mainstream
  TV/anime/donghua series are unaffected.
- **A broken poster is a labelled placeholder, not an empty box.** When a
  cover URL 404s, `markCoverMissing()` in `core/video-card.js` tags the media
  box (`is-cover-missing`) and appends "Poster belum tersedia" under the
  initials, which switch from a 26%-opacity watermark to a readable monogram on
  a calm gradient tile. The Library grid still reports the failure to
  `/api/media/:id/poster/load-error` for a retry.
- **Phone tap targets are 40×40px.** Below 860px the nav, brand, chips,
  buttons, text inputs, segmented controls, filter toggles, sort selects, key
  links and task chips keep a 40px height; the header and Discovery search
  capsules are 42px outside so the field inside the 1px border is 40px; hero
  arrows and slide dots get a 40px target (the dot keeps its 4px bar); and the
  Your Videos drawer, filter pills, advanced inputs and grid/list switch do the
  same. Checkboxes are hit through their 40px label. In the phone screens the
  only remaining small target is one inline text link in Settings; fold
  summaries stay 24px because D-16 requires it.
- **The layout gate waits for the page it is measuring.** `measure.py` now
  waits for the meta strip and poster grid on every Discovery tab, not only
  adult and Indo; a slow feed used to be recorded as "D-04 meta missing" and
  silently drop five checks. It also enforces three toolbar rows at 390px
  instead of four.

### Added

- **Written layout rules and a measurable visual gate.** `docs/UI-DESIGN.md`
  states the Discovery hierarchy as numbered rules (D-01–D-20b: one primary
  toolbar per tab, glass surface `#131720`/12px, capsule widths, dividers,
  copy, phone target sizes, breakpoints at 1440/1280/1100/900/860/390). `scripts/measure.py` drives
  a headless Chrome over DevTools, switches every Discovery tab, and checks the
  live layout against those rule IDs — 639 checks over four tabs and six
  viewports, exiting 1 on a violation. `scripts/measure.ps1` owns the throwaway
  browser, because Chrome launched from a job-object process exits before
  binding its DevTools port.
- **Screenshot set and UX review rubric.** `scripts/shots.py` captures 45 screens
  (11 views × 1440/390, four Discovery tabs × four widths, and seven states:
  detail modal, search typing/empty, both folds open, adult hover, 18+ gate)
  with `manifest.json`/`manifest.md` recording horizontal overflow, small tap
  targets, page height, and console errors per screen.
  `docs/UX-REVIEW-RUBRIC.md` turns those screens into a repeatable review:
  UX-01–UX-30 with severity (S1 blocks, S2 breaks a task, S3 polish), weights
  for the TorBox user / film enthusiast / movie addict personas, a 1–5 aesthetic
  scale with anchors, and an evidence rule that forbids judging from memory.
- **Multi-file TorBox parents group into one Library series.** During auto-add
  and full sync, a TorBox parent with at least three video files, no
  SxxExx/NxNN, and clear pack evidence (a `site rip`/`siterip` parent name or
  files numbered `001`, `002`, …) now becomes one series: `series_title` from
  the cleaned parent name, `season_num = 1`, and `episode_num` from a leading
  filename number or sorted file order. The pass is idempotent inside
  `consolidate_series_groups()`, so existing site-rip rows are repaired on the
  next start/sync without re-import. Unbranded, unnumbered multi-file parents
  (clip collections) and single films split into scenes stay individual rows;
  mainstream TV/anime packs keep their SxxExx consolidation and JAV/Indo code
  packs are not grouped. Adult packs keep their adult category and appear in
  Series behind the existing 18+ gate with hover-revealed covers; TMDb season
  lookup is skipped for adult categories. Manual titles are never renumbered
  and hash-like parent names are ignored.
- **Pack curation with numbering modes.** Settings gains a **Paket series
  (site rip)** panel fed by `GET /api/packs`. Each detected parent shows the
  last decision and reason (`grouped`, `sxxe`, `split_scenes`, `no_evidence`,
  `manual_title`, `off`) plus controls for `auto`, `sequential`, `manual`
  (start number), and `off` (split back). Overrides persist in `pack_settings`
  and are applied by every consolidation; `POST /api/packs/update` and
  `POST /api/packs/reset` re-run grouping immediately. Decisions are stored in
  `pack_audit`, and a pack's cover is shared across its episodes when only one
  file resolved a poster.
- **Resumable full sync.** `sync_checkpoints` and `sync_pending_entries` stage
  each inventory page and every discovered file, so a crashed or restarted full
  sync continues from the saved page instead of re-reading the whole TorBox
  catalogue. A resumed run never archives missing Library rows (partial
  inventory cannot prove absence). Checkpoints expire after one hour and are
  cleared after a clean sync. Progress messages now include the running video
  count per page.
- **Sync audit report.** Every TorBox sync now writes a `sync_runs` row with
  discovered file counts per source, skipped/archived totals, errors, and
  whether it resumed from a checkpoint. Runs still marked `running` when a new
  sync starts become `interrupted`. Settings gains an **Audit sync TorBox** panel
  backed by `GET /api/sync/reports` so the last runs survive a page reload.
- **Startup database safety.** `init_db()` runs `PRAGMA quick_check` before any
  migration and raises a clear error when the file is corrupt; it also keeps a
  rolling weekly backup (`STARTUP_BACKUP_MAX_AGE_DAYS = 7`), on top of the
  existing pre-migration backup.
- **Series grouping behaviour tests.** The pure grouping rules moved to
  `static/ui/core/series-groups.js`. A Node test (`tests/ui/series-groups.test.mjs`,
  invoked by `tests/test_series_groups_ui.py`) exercises categories, per-season
  gaps, aliases, poster choice, and sort order instead of grepping view strings.
- **Outbound network identity probe for VPN users.** `GET /api/system/egress`
  reports the public IP the server actually leaves from, the proxy variables
  `requests` honours (scheme/host/port only; credentials are never returned), and
  the current DoH-pinned hosts. Settings gains a read-only **Jaringan & VPN**
  panel with a "Periksa" button, so a full-tunnel user can confirm the tunnel
  covers Flask, `yt-dlp`, and `aria2c` — not just the browser. The route always
  returns `200`; a failed IP lookup is reported in `ip_error`. See
  `docs/NETWORK_EGRESS.md`.
- **Read-only cover health panel (Fase 13 E4).** `GET
  /api/discovery/cover/health` reports Library cover buckets
  (`found`/`pending`/`missing`) from the existing `media_items.poster_status`
  column, plus in-memory poster-proxy counters (hit/fetch/error, per host).
  Settings shows a small panel with up to 20 `missing` rows; "Ambil ulang
  cover" calls the existing `POST /api/media/<id>/poster/retry`, so there is
  no second write path and no URL or error text leaves the server.
- **Trakt watched two-way sync.** The existing explicit local-to-Trakt
  `scope=watched` flow remains unchanged. The new explicit `scope=two_way`
  flow also reads Trakt watched movies and exact show episode records, then
  marks matching Library items watched by TMDB ID and season/episode without
  ever marking local items unwatched.
- **Manual Finder provider coverage.** The adult direct-availability search
  now also queries 1337x, BTDigg, and TorrentsCSV for torrents, and treats the
  configured Prowlarr/Jackett (Newznab/Torznab) endpoints as torrent sources.
  NZBGeek is now a first-class adult NZB indexer with a server-side download
  path that keeps its API key out of the browser, joining NZBFinder, Newznab,
  and Prowlarr.
- **Manual Finder query broadening.** When the exact title finds nothing, the
  resolver retries once with a normalized query: the JAV code without its
  separator, a leading release code embedded in a title, a quality-tag-stripped
  core title, or the most distinctive keywords. Every result reports its
  `match_score`, and the response exposes `matched_query` plus
  `query_attempts` so the UI can explain which query produced the hits. Feed
  resolution keeps the single exact query so bulk lookups stay cheap.
- **Manual Finder result confidence and guidance.** Each torrent/NZB row now
  shows a match percentage, the panel lists the keyword attempts that ran when
  a search was broadened, and a collapsible "Panduan kata kunci & indexer"
  explains JAV code formats, English scene titles, and which indexers are
  active.
- **Manual Finder two-stage search.** `/api/adult/availability/search` now
  accepts `stage=local|configured|all` (default `all`, so existing callers keep
  working). The browser requests public/direct indexers first, renders them
  immediately with a note that stage 2 is running, then loads Prowlarr/Jackett
  and merges the rows. Uncached torrents are grouped into collapsible
  "Aplikasi Indexer" and "Prowlarr / Jackett" sections while the quality order
  stays Cached → NZB → Uncached indexer → Uncached Prowlarr. When Prowlarr or
  Jackett is not configured the second stage is skipped without an extra
  request, and the response exposes `stage` plus `stage2`
  (`configured`, `indexers`, `torrent`, `nzb`) so the UI can explain the
  status. Stage is part of the availability cache key, and the API keys still
  never reach the browser.

- **Poster width variants and bounded poster cache.** The poster proxy accepts
  a whitelisted `&w=` token (`w92`–`w780`, `original`), rewrites only
  `image.tmdb.org/t/p/<size>/…` URLs, and keys the cache per width. Cards emit a
  `srcset` at 185/342/500 px through `static/ui/core/posters.js`; the cache is
  pruned to 1200 files. Measured payload dropped 81% on a 390 px viewport.
- **Subtitle track honesty and offline timing.** `media_subtitles` gained
  `track_kind` (`full`/`sdh`/`forced`); forced tracks stay playable but never
  satisfy `has_subtitle`. Provider state reports `ok`/`error`/`cooling_down`
  with `Retry-After` cooldown, and `POST /api/media/<id>/subtitle/<language>/shift`
  shifts SRT/VTT/ASS in place with a byte-identical inverse roundtrip.
- **Honest indexer status and named jobs.** Every discovery source now reports
  through one diagnostic shape with `auth_error`, `blocked`, `rate_limited`,
  `http_error`, `request_error`, `cooldown`, quota `limit_note`, and
  `paused_until`; legacy searches feed the same breaker. `job_registry.py`
  tracks long-running workers and joins them under one shutdown budget,
  exposed at `/api/task/status`.

### Changed

- **Dead Discovery symbols removed (Fase 13 E5).** `discovery_catalog.py` no
  longer carries the unused `CAPABILITY_KEYS`/`_WEBDL_SENDABLE` copies (the
  live vocabulary is in `discovery_sources.py`), and `gui-v6.js` drops the
  `posterAttrs()` alias: every card calls the shared `coverAttrs()` directly.
  `roxxyCategoryForSource()` stays a named helper because the Roxxy WebDL form
  uses it for the Library `category`, not just a label.
- **One download endpoint for the whole client (Fase 13 E3).**
  `static/ui/core/discovery/download.js` now names only
  `POST /api/download/submit`; every builder (`torrent`, `usenet`, `webdl`,
  `webdl_link`, `webdl_hoster`, `local`) writes an explicit `kind` and the
  server resolves the Library category and 18+ gate from `source_key`. The GUI
  cards/detail sheets, both Roxxy WebDL forms, the Manual Finder send action,
  and the Series "+ TorBox" buttons all use the shared builders, so no client
  file contains an `api("/api/torbox/add-cached"`-style literal anymore. The
  old routes stay registered as shims for addons and stale clients.
- **Film & Serial Library badge comes from the server (Fase 13 E2).**
  `/api/discover` now annotates every row with
  `adult_service.annotate_title_library()` before the response is cached, so
  `library_state`/`in_library`/`library_count`/`library_match` are real values
  instead of `unknown`. The cache key gained a `v2:` prefix so pre-deploy
  entries are never reused. The GUI prefers an annotated `in_library` /
  `was_in_library` in `discoveryBadgeNode`, `discoveryStatusNode`, and the
  "hide Library" filter; the local index stays the fallback for rows without a
  positive annotation, because it can still match by `tmdb_id`/series where the
  server matcher is title-scoped.
- **Discovery action permissions come from server capabilities (Fase 13 E1).**
  `static/ui/core/media-contract.js` now owns `capabilitiesOf()` plus
  `canSendTorbox()/canSendWebdl()/canStream()/canDownloadLocal()`. The adult,
  finder, and Indo cards and the adult/feed detail sheets ask `canSendWebdl()`
  instead of comparing `item.webdl` to `"ok"/"conditional"` or branching on
  `source_kind === "indo_site"`. Rows without `capabilities` fall back to the
  old rule (only `ok`/`conditional` are sendable, `indo_site` never is).
  Catalogue cards keep only positive WebDL labels (`WebDL`, `WebDL?`) and show
  the send button only for a supported host; the "not supported" fact is one
  message on the source card (`capabilityNote`, now Indonesian). A new
  `tests/test_discovery_capabilities_ui.py` pins the helper, the card call
  sites, the message placement, and parity with `discovery_sources.CAPABILITY_KEYS`
  / `_WEBDL_SENDABLE`.
- **Status vocabulary and UI foundation.** All badge/pill labels and tones come
  from `static/ui/core/status.js`; pages gained a shared page header, Settings is
  grouped into eight fieldsets, and 41 alpha colour tokens replace repeated
  `rgba()` literals.

- **Manual Finder reference doc.** `docs/TMH_MANUAL_FINDER.md` now records the
  endpoint surface, provider matrix, query-variant rules, match scoring,
  credential boundaries, response fields, and the remaining P4 plan.
  `test_manual_finder_reference_stays_in_sync` keeps the key facts in place.
- **Indexer connection test and XXX guidance.** Settings now has a "Tes
  koneksi" button beside each indexer URL that probes the URL and API key
  together, and `/api/settings/test-key` reports whether the caps exposed XXX
  categories (6000-6099), how many indexers Prowlarr has, and how many
  categories Newznab returned. NZBGeek gained a caps-based key probe, and the
  Indexer panel carries a collapsible Prowlarr/Jackett XXX setup guide.

### Fixed

- **Page scroll bar disappearing after overlays.** GUI v6 modals and the Your
  Videos detail drawer each wrote `document.body.style.overflow` on their own.
  The drawer captured the page's current overflow, so opening a second detail
  while the first drawer was already open stored the already-`hidden` value and
  restored it on close — the page then had no scrollbar until a reload. A new
  `static/ui/core/scroll-lock.js` is now the single reference-counted owner:
  every overlay takes one lock on open and releases one on close, and `body`
  is only unlocked when the last overlay is gone.
- **Adults Media Finder and English Adult filter layout.** The site picker
  passed its option nodes as one array child, so the dropdown listed
  `[object HTMLLabelElement]` instead of website names; it now spreads the
  options and is no longer wrapped in a `<label>`. Selecting exactly one site
  browses that site's public page without a keyword (the server already
  supported it); multi-site selection still asks for a keyword. Layout: the
  `.v6-inline` flex-basis now applies to direct children only, so a `<select>`
  inside a column filter no longer renders 240px tall, the adult search row is
  capped at 560px, and provider warnings collapse into one `<details>` line
  instead of up to ten `<p>` rows above the grid.
- **Scroll, modal, and paging integrity.** Locked-height dashboards now scroll,
  closing the innermost modal no longer keeps `body` overflow hidden, a shared
  back-to-top button appears after 600 px, and Library pages drain the catalog
  while a filter is active.
- **Library-state and Trakt consistency.** Discovery badges no longer flicker
  between In/Was/Not-in-Library across buckets, and the Trakt toast reports
  `submitted`/`skipped`/`not_found` counts instead of claiming success for rows
  without a TMDB ID.
- **Prowlarr/Newznab results hidden behind download-only rows.** Prowlarr
  merges every enabled indexer, and torrent trackers such as Free JAV Torrent
  return rows with a download URL but no infohash. Those unusable rows used to
  consume the 40-row slice before filtering, so a query like `Dorm Party`
  returned 176 Prowlarr releases but zero usable rows. The adapter now scans
  past unusable entries until it has enough real candidates, and the same fix
  applies to mixed Torznab feeds.
- **Prowlarr read timeout during availability search.** A cold Prowlarr search
  fans out to every enabled indexer and takes 8–40 s. The shared `(5, 10)`
  indexer timeout aborted it under the parallel availability load with
  `Max retries exceeded`, so Prowlarr silently reported zero rows. Configured
  Prowlarr/Newznab searches now use `_CONFIGURED_TIMEOUT = (5, 30)`, and the
  availability payload exposes each provider's `error` string instead of only
  `status: "error"`.

## [v1.9] - 2026-12-12

The v1.9 release adds the source-linked application blueprint and completes the
post-v1.8 UI, Trakt, Adult Finder, and operational improvements.

### Fixed

- **Web Player progress writes.** Normal watch-progress updates now use a
  20-second throttle with a 5-second minimum position delta. Modal close sends
  the final JSON snapshot via `navigator.sendBeacon()` with POST fallback,
  while pause/ended saves remain immediate and are not duplicated on close.
- **Adult Finder `v6-manual` extraction.** Moved the direct-availability
  checker into `static/ui/views/finder-manual.js`, including public indexer
  search, cached/uncached/NZB grouping, retry handling, and TorBox submission.
  The adult gate and the rest of Discovery remain in the main controller.
- **Finder Manual Discovery tab.** Added a dedicated tab immediately after
  Smart Indo Finder, so direct availability can be opened as its own Discovery
  view instead of being nested inside Adults Media Finder.
- **Library-state badge surface semantics.** Removed the redundant `IN LIBRARY`
  badge from Katalog cards and Your Videos cards/detail, where every displayed
  item is already in Library. Discovery and discovery-backed Home cards retain
  `IN/WAS/NOT IN LIBRARY` so users can distinguish a new candidate from a
  current or previously removed Library item. This also keeps the Katalog
  category badge visible.

## [v1.8] - 2026-12-12

The v1.8 release completes the GUI v6 migration, Discovery/adult/Indo parity,
legacy removal, and async operation contract.

### Fixed

- **v1.8 blank Home boot.** Restored the missing `heroCarouselDestroy` and
  `heroSlideIndex` declarations in `gui-v6.js`, which previously caused a
  strict-mode `ReferenceError` before `/api/bootstrap` and left the shell
  blank. Added contract assertions and verified the fix with Playwright.
- **v1.8 non-API routing misses return 404 instead of 500.** The JSON API
  catch-all handler in `app.py` intercepted every `HTTPException` and re-raised
  it for non-`/api/` paths, which surfaced as a propagated 500 instead of the
  normal status. Non-API `HTTPException`s now return their own response, so an
  unknown URL — including the removed legacy routes — yields a plain 404.
  `tests/test_ui_routes.py` covers this.
- **v1.8 Downloads idle polling and redundant re-render.** `loadDownloadsView`
  (`static/ui/views/downloads-entry.js`) and GUI v6's Downloads poller
  (`static/ui/gui-v6.js`) now stop the 5-second interval once no TorBox
  active/syncing items, local queue jobs, Library D1-D3 tasks, or background
  `TASK_MGR` jobs are active (`hasActiveDownloadsWork`), and only call `render()`
  when the serialized Downloads snapshot (`downloadsSnapshotKey`) actually
  changes.

### Changed

- **Release gate completed.** Manual browser QA passed at 390px, 768px, and
  1280px, including empty Library, offline handling, adult gate, playback, and
  download flows.
- **v1.8 Fase 6 closure.** Discovery/adult/Indo parity audit passed: provider
  diagnostics remain separate from Library state, PornDB remains a separate
  curated catalogue, and all adult surfaces retain their explicit gate and
  provider-specific isolation. Contract/provider/adult test coverage passed
  (`286 passed`, `617 subtests`).
- **v1.8 RSS namespace parsing fix.** `feed_parser.feed_tag()` now accepts both
  namespaced and namespace-stripped XML element names. This restores
  SubsPlease size parsing and Nyaa seeders/size parsing without changing
  expected values.

- **v1.8 Home render now dispatches through its native entry (Fase 3).**
  `renderHomeContent` in `static/ui/views/home-entry.js` was exported but never
  called — `renderHomeView(host, ctx)` invoked `ctx.renderHome`, which pointed at
  an inline `renderHome(host)` in `gui-v6.js` that duplicated the entire Home
  funnel (bootLoading/bootError skeleton+retry, hero, continue-watching, smart,
  newest, top-rated, category hub, Top 10). The controller now delegates
  `heroCarouselDestroy = renderHomeContent(host, homeContext())` and the entry
  owns the funnel, mirroring the Library delegation. Removed ~470 lines of dead
  duplicate helpers from `gui-v6.js` (`smartRailNode`, `smartHomeNode`,
  `top10Card`, `top10Rail`, `homeTop10Node`, `homeRail`, `heroSlides`,
  `renderHomeHero`) plus four now-unused imports; `homeContext()` now supplies
  `appendAll`/`refreshBootstrap` and drops the dead helper keys. Five contract
  tests were migrated to read the funnel from `home-entry.js`. No behavior
  change. This closes Fase 3 acceptance criterion 3 structurally.
- **v1.8 Library card, grid, and pagination extraction (Fase 3).** Extracted
  `renderLibraryCard`, `renderLibraryGrid`, `renderLibraryPagination`, and
  `renderLibraryContent` into `static/ui/views/library-grid.js` and
  re-exported them from `static/ui/views/library-entry.js`. `static/ui/gui-v6.js`
  now delegates `mediaCard` and `renderLibrary` through `libraryContext()`
  without changing card badges, bulk selection checkboxes, keyboard activation,
  filter behavior, `catalogTotals()` stats, or pagination.
- **v1.8 Library bulk/audit extraction (Fase 3).** Extracted `renderBulkBar`,
  `renderSubtitleAuditPanel`, `startSubtitleAudit`, `loadSubtitleAuditResults`,
  `toggleSelectPage`, `toggleSelectFiltered`, `bulkPlay`, `bulkSetWatched`,
  `bulkAddToPlaylist`, and `bulkCreatePlaylist` into
  `static/ui/views/library-actions.js` and re-exported them from
  `static/ui/views/library-entry.js`. `static/ui/gui-v6.js` now injects a
  `libraryActionsContext()` (state, api, `adoptTask`, `filteredItems`, and
  render primitives) and delegates the local handlers, so bulk-selection and
  subtitle-audit lifecycles no longer live in the controller.
- **v1.8 Series detail async lifecycle (Fase 8).** The Series detail "Cari
  episode hilang", "Cek cache TorBox", and "Tandai season ditonton" actions in
  `static/ui/views/series-entry.js` now use `runAsyncAction()` with operation
  state and `aria-busy`, instead of manual `btn.disabled` toggles. The
  cancellable episode-search path keeps its `AbortController` + Batal button.
- **v1.8 GUI v6 detail/playlist/discover async lifecycle (Fase 8).** Migrated
  the remaining live manual `btn.disabled` toggles in `static/ui/gui-v6.js` to
  `runAsyncAction()`: the media detail modal (`findSubtitle`, `runStageRetry`,
  TorBox status, rating, enrich, cover, subtitle audit, metadata, classification,
  playlist, delete-permanent, and related-video actions), the Your Videos
  playlist picker, the Discover release/`add-cached` and adult torrent send
  buttons, the WebDL feed button, and the Settings key-test button. Release
  buttons that reach a terminal "Terkirim" state keep an explicit post-success
  `disabled` flag. Derived `disabled` states, batch orchestrations
  (`refreshButton`, `roxxyPlayerBar`, playlists delete toolbar), and the
  now-unused inline Series/Downloads panels are intentionally left as-is.
- **v1.8 GUI v6 playlists-entry async lifecycle (Fase 8).** The live Playlist
  manager "Keluarkan" item action in `static/ui/views/playlists-entry.js` now
  uses `runAsyncAction()`. The equivalent `openPlaylistManager` still in
  `gui-v6.js` was confirmed dead (defined, never called) and is left for legacy
  cleanup. No live manual `btn.disabled`/`textContent` async toggle remains in
  the gui-v6 shell or its native entry modules; the residual toggles sit in dead
  `views/*.js` (retired `home.js` ecosystem) and compatibility-only
  `roxxy-entry.js`.
- **v1.8 Pending (deferred).** Browser player watch-progress throttle in
  `openBrowserPlayer` (10 s + forced saves) is parked; see
  `docs/HANDOFF.md` → Pending tasks.
- **v1.8 Home rail cancellation (Fase 8).** `loadSmartHome` and `loadHomeTop10`
  in `gui-v6.js` now create an `AbortController`, pass `signal` to the shared
  API client, and clear the controller when finished; `render()` calls
  `cancelHomeRequests(state)` whenever the active view is not Home. Previously
  `cancelHomeRequests()` aborted controllers that the loaders never created, so
  Home smart-rail and TMDb Top 10 reads were not actually cancellable. A
  cancelled request is no longer surfaced as an error. Remaining Fase 8 gap:
  the Discover inline loaders (`loadDiscover`, curated/adult/feed/indo) still
  use only `loading` guards, so rapid category/feed switches can drop the newest
  request or render a stale response — next slice.
- **v1.8 Discover mainstream stale-request fix (Fase 8).** `loadDiscover` in
  `gui-v6.js` now follows the same operation contract as the other Discover
  loaders (`loadAdultFeed`, `loadFinderSearch`, `loadIndoFinder`,
  `loadFeedItems`, `loadCuratedItems`): a category/feed/query change during an
  in-flight read sets `pending` and queues a fresh reload instead of silently
  dropping the newest selection, and a `loadKey` identity guard rejects stale
  responses so they cannot overwrite newer results. State init gained
  `pending`/`loadKey` for the mainstream object. The remaining Discover loaders
  already used key guards + coalescing, so no other change was needed.
- **v1.8 Discover movie-search stale guard (Fase 8).** `runMovieSearch` now
  rejects a stale `/api/movies/search` response when the query changed while the
  previous request was still in flight, matching `loadIndoFinder`'s identity
  guard. Loaders that only load once (`loadFeedDefinitions`,
  `loadAdultProviders`, `loadFinderRegistry`) are intentionally left on their
  `loading`/`loaded` guards.

### Removed

- **v1.8 Fase 9 Slice F: standalone Roxxy surfaces removed.** Deleted
  `templates/roxxy.html` (2,579 lines) and `static/ui/views/roxxy-entry.js`
  (2,234 lines) after Fase 5 was formally closed — GUI v6 is the only Roxxy
  shell and it already covers catalog/genre/search, metadata, the web player,
  stream analysis, TorBox cache checks, WebDL, and the local queue. Every
  surviving test contract was migrated to the live v6 code
  (`test_roxxy_sources.py`, `test_roxxy_ux.py`, `test_was_in_library_ui.py`,
  `test_gui_v6_contract.py`); local-queue cancel/retry assertions now point at
  `views/downloads-entry.js`, the single owner of those endpoints. The
  `/api/roxxy/*` surface is untouched.
- **v1.8 Fase 9 legacy route aliases removed.** Dropped the bookmark redirect
  routes `/v2`, `/gui-preview`, `/gui-preview-2`, `/gui-v5`, `/legacy` (in
  `routes_pages.py`) and the standalone `/roxxy` page redirect (in
  `roxxy_module.py`). GUI v6 is the only shell; unknown paths now return 404.
  `tests/test_ui_routes.py` asserts the former routes are gone. The `/api/roxxy/*`
  surface is untouched.
- **v1.8 Fase 9 retired v2 shell removed.** Deleted the v2 Discovery shell and
  its dead module graph after migrating the surviving contracts to v6:
  `templates/home_v2.html`; the v2 entry and selection layer
  (`static/ui/home.js`, `static/ui/selection.js`); the dead core modules
  (`core/{api,catalog,modal,playback,registry,router,store,tasks}.js`); the dead
  non-entry views (`views/{detail,discover,downloads,home,intelligence,library,playlists,series,settings,stats}.js`);
  the unused component helpers (`components/{card,controls}.js`); and the v2
  stylesheets (`app.css`, `components.css`, `tokens.css`). `core/state.js`,
  `core/dom.js`, `core/format.js`, and the live entry modules stay.
  `tests/test_v2_ui.py` was removed (it only covered deleted assets), and
  `tests/test_was_in_library_ui.py` was migrated to assert the badge wiring in
  `gui-v6.js`, `core/discovery-index.js`, `gui-v6.css`, and `views/roxxy-entry.js`.
  `tests/test_ui_routes.py` now proves the retired templates and shell assets no
  longer exist.
- **v1.8 Fase 9 legacy `templates/index.html` removed.** The pre-v6 legacy SPA
  shell was never rendered in production (only `home_v6.html` is). Its adult
  tab contracts moved to GUI v6: `tests/test_adult_ui.py` now asserts the
  `/api/adult/*` endpoint wiring, Roxxy pipeline reuse, and unchanged mainstream
  Discovery route in `gui-v6.js`; the Indonesia-movie stat contract in
  `tests/test_roxxy_sources.py` now targets the v6 home stats mapping.

- **v1.8 Fase 9 retired templates removed.** Deleted
  `templates/home_v3.html`, `templates/home_v4.html`, and
  `templates/home_v5.html` — they were intermediate preview shells with no
  production or test reference. `tests/test_ui_routes.py` now proves they no
  longer exist.
- **v1.8 Fase 9 dead v6 adapter modules removed.** Deleted the isolated
  `static/ui/core/v6-{api,discovery,downloads,library,modal,playback,settings,state,task}.js`
  adapters — an abandoned first extraction attempt with zero references across
  the repo (no runtime import, no test, no manifest entry). The live shared
  modules (`v6-api-client.js`, `v6-domains.js`, `v6-request-policy.js`,
  `v6-ui.js`, `state.js`) are untouched.
- **v1.8 Fase 9 retired intermediate stylesheets removed.** Deleted
  `static/ui/gui-v3.css`, `gui-v4.css`, and `gui-v5.css`, the intermediate
  preview stylesheets matched to the removed `home_v3`–`home_v5` templates and
  referenced nowhere else.
- **v1.8 dead inline Series/Playlists/Downloads code sweep (Fase 3).** Removed
  never-called duplicates from `static/ui/gui-v6.js` whose live versions
  already migrated to the entry modules: the whole inline Series cluster
  (`seriesGroups`, `seriesGroupStatus`, `seriesStatusLabel`,
  `renderSeriesDownloads`, `renderEpisodeResults`, `renderSeriesCacheResults`,
  `openSeriesDetail`, `episodeTag`, `seriesProgressItem`, `seriesCard`,
  `featuredSeriesFor`), the inline Playlists pair (`playlistStorageLabel`,
  `openPlaylistManager`), the inline Downloads panels (`torboxPanel`,
  `localQueuePanel`, `libraryQueuePanel`), and `openLibrarySearch` — roughly
  650 lines. The live delegating stubs (`renderSeries`, `renderPlaylists`,
  `renderDownloads`, `renderIntelligence`) and the Downloads poll helpers are
  untouched. The `assertGreaterEqual("= e.currentTarget;", 5)` contract
  heuristic was corrected to the true live count (3) since the removed dead
  code had been inflating it; the `e.currentTarget.*` bug guards are unchanged.

- **v1.8 dead inline Trakt/Settings/Intelligence helpers (Fase 3).** Removed
  never-called leftovers from `static/ui/gui-v6.js` whose live versions live in
  the entry modules: `connectTrakt`, `disconnectTrakt`, `traktCardNode`,
  `traktListCardNode`, `loadTraktList` (list rendering/loading migrated to
  `trakt-entry.js`), `loadIntelligence` (`intelligence-entry.js`), and
  `loadSettings`/`saveSettings` (`settings-entry.js`). A whole-source
  defined-but-never-called scan now reports zero dead functions in `gui-v6.js`.

- **v1.8 Library empty-catalog CTA parity (Fase 3).** `renderLibraryContent`
  (`static/ui/views/library-grid.js`) now renders the same "Katalog masih
  kosong" Sync Cloud / Scan Lokal call-to-action Home shows on a fresh, empty
  catalog, instead of the misleading "Tidak ada item yang cocok" filter-empty
  state. The filter-empty state still applies when the catalog is non-empty but
  no item matches the active filters. `runTask` was added to `libraryContext()`
  in `gui-v6.js` so the Library view can trigger sync/scan tasks directly.

## [v1.7] - 2026-12-11

### Added

- **v1.7 UI foundation slice.** Extracted GUI v6 request timeout, retry,
  cancellation, and timeout-label policy into the shared DOM-free
  `static/ui/core/v6-request-policy.js` module. Added the shared
  `runAsyncAction()` lifecycle helper and applied it to local download cancel
  and retry actions.
- **v1.7 UI inventory.** Added `docs/TMH_UI_INVENTORY.md` to track v6 view
  ownership, shared component gaps, backend boundaries, and legacy removal
  conditions.
- **v1.7 UI foundation completion.** The shared API client now owns request
  execution, while native Downloads, Settings, Playlists, Stats, Series,
  Trakt, and Intelligence actions use the shared async lifecycle. Media
  payload normalization covers Library, watch, operation, and source summary
  states with contract fixtures and regression coverage.
- **v1.7 Home/Library boundary slice.** Home and Katalog/Library now dispatch
  through their native entry modules with explicit contexts. Existing hero,
  rail, filter, pagination, and selection helpers remain behaviorally
  unchanged while the next extraction slice moves their ownership out of the
  controller.
- **v1.7 Home/Library helper extraction.** The Home Explore Hub and Library
  Filter Bar now live in `views/home-library-components.js` with injected
  state and DOM dependencies; controller ownership is reduced without changing
  filter or rail behavior.
- **v1.7 Home rails extraction.** Smart rails, regular Home rails, and TMDb
  Top 10 rails now use `views/home-rails.js` with injected controller
  dependencies. Rail order, keyboard behavior, retry states, and discovery
  detail actions remain unchanged.
- **v1.7 Home Hero and Library badge fix.** The Hero carousel now uses
  `views/home-hero.js`. Home cards sourced from the loaded Library catalog are
  normalized to `IN LIBRARY`, preventing false `NOT IN LIBRARY` badges when the
  payload omits an explicit library-state flag.
- **v1.7 Your Videos lifecycle hardening.** Filter requests cancel stale
  requests with `AbortController`, pending work is cancelled on view exit, and
  watched/bulk actions now use the shared async-action lifecycle with visible
  error handling.
- **v1.7 Your Videos interaction lifecycle.** Retry mount, Sync/Scan actions,
  detail/sidebar focus return, and bulk playlist creation now have explicit
  busy, error, and accessibility behavior.
- **v1.7 Your Videos responsive/parity audit.** Added responsive behavior for
  390px, 768px, and 1280px targets plus a manual action parity matrix covering
  playback, filters, drawer, Sync/Scan, retry, and bulk operations.
- **v1.7 Roxxy catalog contract extraction.** Manifest normalization, catalog
  identity, search capability, required genre, file-size parsing, and sorting
  are now shared pure helpers used by native v6.
- **v1.7 Roxxy metadata/stream contract extraction.** Episode download metadata,
  playable subtitles, playback URL shaping, and stream-kind detection now use
  shared native helpers.
- **v1.7 Roxxy source action lifecycle.** WebDL submission and stream retry now
  expose shared busy and error handling instead of ad-hoc button state.
- **v1.7 Roxxy local queue and D1/D2/D3 visibility.** Cancel, retry, and
  history-clear actions now use shared async lifecycle; Library queue rows show
  the server-provided import stage checklist.
- **v1.7 Roxxy native entry boundary.** GUI v6 now routes Roxxy through a
  dedicated native entry module while retaining the standalone controller for
  compatibility only.
- **v1.7 Roxxy detail cancellation.** Closing a Roxxy detail modal now aborts
  its metadata, TorBox status, and stream requests.
- **v1.7 Roxxy action parity.** General WebDL submission and manifest-save
  actions now use the shared async lifecycle with reliable busy/error cleanup.
- **v1.7 Roxxy browser fix.** Stream loading and TorBox status now use the
  modal-scoped cancellable request helper correctly.
- **v1.7 Adult/Indo operation parity.** English Adult and Indo detail WebDL
  actions now use the shared async lifecycle while retaining existing
  provider gates and API routes.
- **v1.7 Adult feed source actions.** Cached/uncached Torrent, NZB, and direct
  WebDL submissions now share the async lifecycle and recover cleanly on error.
- **v1.7 Smart Indo paste actions.** Link inspection, WebDL submission, and
  local MP4 download now share the async lifecycle and recover cleanly on
  error.
- **v1.7 English Adult NZB actions.** NZB submission and alternate torrent
  search now share the async lifecycle while retaining premium-indexer error
  guidance.
- **v1.7 Adult stream actions.** TorBox cached/uncached submission and local
  yt-dlp/aria2c download now share the async lifecycle.
- **v1.7 Adult utility actions.** Manual-link inspection and download-status
  refresh now share the async lifecycle.
- **v1.7 Adult/Indo catalogue-card actions.** Card WebDL submissions now share
  the async lifecycle while retaining provider endpoint mapping and Library
  status badges.
- **v1.7 Adult discovery cache hardening.** Non-positive cache timestamps are
  treated as expired so stale catalogue entries cannot leak into detail views.
- **v1.7 Trakt retry actions.** Feed and liked-list failures now expose
  explicit retry actions with shared busy/error cleanup.
- **v1.7 Trakt cancellation.** Feed and liked-list requests are now aborted
  when switching context or leaving the Trakt view.
- **v1.7 Trakt status cancellation.** Connection-status refreshes now abort
  stale requests during repeated refresh or navigation.
- **v1.7 Trakt scope note.** Search and sync remain queued until the backend
  exposes corresponding safe endpoints; no speculative API was added.
- **v1.7 Async operation classification.** The shared v6 API client now
  distinguishes cancellation from offline, timeout, network, and HTTP errors,
  and skips retries after explicit cancellation.
- **v1.7 Async operation observability.** Shared async actions now publish
  `queued`, `running`, `completed`, `failed`, or `cancelled` state on the
  action button and through an optional callback.
- **v1.7 Provider timeout audit.** Provider GET requests now use the
  endpoint-specific timeout table instead of an unbounded default, while
  explicit `timeout: 0` overrides remain supported.

## [v1.6] - 2026-12-10

### Added

- **Film Kurasi Porn DB filters.** Added server-side filtering for the local `film-adult.video` catalog: search (title, overview, director, cast, genre), year range, minimum rating, genre with `OR`/`AND` mode, duration range, director, cast, metadata completeness (complete/incomplete/has cover/no cover), and deterministic sorting (rating, year, title, duration, newest added, metadata completeness, plus a composite "recommended" order). Query parameters are validated (`400` for invalid values) and results are server-paginated (`page`/`per_page`, ~52 KB per response instead of ~7 MB). The Porn DB v6 panel now exposes every filter with labels, preset chips (Critic Picks, Hidden Gems, Long-form Cinema, Vintage Archive, Fresh Discoveries, Database Cleanup), active filter chips, per-filter reset, and a local "load next page" control kept separate from the crawl-driven "load more" path. Filtering never triggers a network crawl.

- **Film-adult catalog metadata enrichment.** `film-adult.video` catalog crawl remains separate from detail enrichment. After catalog pages are loaded, a dedicated background task fills missing overview, director, cast, genres, duration, and rating without overwriting existing catalog or source metadata. The Film Kurasi `Porn DB` chip exposes `Enrich metadata katalog`.

- **Your Videos filter system (server-side).** The Your Videos view now filters the whole library server-side through `GET /api/media` instead of only the loaded bootstrap page. New filters: search across title/file/director/cast/genre, year range, minimum rating, genre with `OR`/`AND`, duration range (minutes), director, cast, metadata completeness and cover (complete/incomplete/has cover/no cover), watch status including `in_progress`, source and category (with `indo` grouping `indo` + `indo_movie`). Sorting is deterministic (newest/oldest, title A–Z/Z–A, year, rating, runtime, file size, metadata completeness). Invalid `sort_by`/`metadata`/`genre_mode`/numeric params return `400`. The sidebar exposes an expandable "Advanced Filters" panel with active chips, per-filter clear, and reset; the grid reports the server total. `GET /api/media/facets` provides per-category counts for the sidebar, and `compact=1` drops heavy per-row fields so the list payload stays small while the detail drawer lazy-loads the full record.

- **Cover recovery for DNS-hijacked catalogue hosts.** Porn DB covers had disappeared for users whose ISP hijacks DNS for `film-adult.video` and answers with a sinkhole block page, even though the catalogue data (6,164 films with poster URLs) and the site itself were perfectly healthy. New module `dns_pin.py` resolves the configured hosts (default `film-adult.video`, extendable or blank-disableable via `TBH_PINNED_HOSTS`) through public DNS-over-HTTPS, validates the addresses are globally routable, and connects to the real IP while keeping TLS SNI, the `Host` header, and certificate verification on the original hostname. Three paths now use it: the discovery poster proxy (Film Kurasi cards and detail modals route `film-adult.video` thumbs through `/api/discover/poster-proxy`, cached on disk), the `film-adult.video` catalogue crawler (`curated_films._fetch`), and poster downloads for imports (`metadata_engine.download_poster_image_result`). Hosts off the pin list behave exactly as before; the proxy keeps its SSRF, redirect-revalidation, content-type, and size-cap guards, and the download metadata keeps the original URL so the server-side poster download still works.

- **Self-healing fetches for ISP-blocked Adult and Indo sources.** The same ISP DNS sinkhole that broke the catalogue also blanked the Adult feeds, Adult Finder, Indo Finder, and Indo playback: every provider resolved to a local block page and reported `ssl_error`/timeout, so the grids came back empty. `dns_pin.fetch_response()` now wraps the plain `session.get` path used by `adult_discovery._fetch`, `adult_site_search._fetch` (which also backs the Indo sites), the stream resolver `indo_play._fetch`, and `adult_local_sources._adapter_fetch`; on a TLS failure or connect timeout it transparently retries the request through the existing DoH + pinned-IP path and hands back a `requests.Response`-shaped shim. Working hosts pay nothing and untouched providers are unchanged. Adult and Indo cards, finder results, and Indo detail modals now render their covers through the local poster proxy (`proxiedImage()` in `gui-v6.js`), so a single cover host being sinkholed no longer blacks out the grid. Live smoke: Best Porn Movies 60 items, Sexiest Movies 124, For You 60, Indo 80, Adult Finder 48, covers 5/5 through the proxy on each surface.

- **Downloads UX hardening and import-stage visibility.** GUI v6 now shows a visible spinner for active API work and per-command buttons, applies endpoint-specific request timeouts, retries safe GET/HEAD requests once, and reports descriptive timeout/network reasons without retrying mutations that could duplicate a POST. Download status pills now distinguish `queued`, `running`, `completed`, `failed`, and `cancelled`. TorBox auto-import progress reports durable stages for metadata, classification, cover, subtitles, and `auto_add`; the Downloads tab renders a compact checklist such as `Meta ✓ · Cover ✓ · Subtitles ✓ · Auto-add ✓`, while the existing `media_process_events` timeline preserves the details across monitor expiry and application restarts.

- **Incremental TorBox auto-add.** When the in-process monitor observes one of its tracked downloads finish, it now fetches that parent through the TorBox `mylist?id=...` endpoint and passes the completed response directly to the import worker. Auto-add processes only that parent and its files instead of fetching every page from all three TorBox inventories. Full `Sync Cloud` still performs the authoritative paginated inventory scan and reconciliation for downloads added elsewhere, deleted cloud files, and restart recovery; an unavailable per-item response or incomplete monitor snapshot falls back to that full scan.

- **Subtitle matching diagnostics.** Subtitle sidecar and TorBox cloud matching now ignore release-only noise such as resolution, codec, source, and language tags, while preserving strict season/episode checks. Provider candidates are ranked against title aliases/original titles and unrelated titles are rejected. Missing-subtitle events and API responses now expose reasons such as `title_mismatch`, `provider_no_match`, `opensubtitles_api_key_missing`, `torbox_cloud_subtitle_not_found`, and `policy_english_adult_public_search_disabled`.

- **Comet ElfHosted configuration audit.** The public Comet endpoint no longer works as an unconfigured torrent lookup for this integration: current ElfHosted Comet expects a Base64 configuration path containing a debrid service. Discovery now builds that path with the saved TorBox service configuration for movie/series requests; the API key remains server-side and is never included in candidate titles or diagnostics. Requests without a configured TorBox key remain unconfigured and are reported by the existing provider diagnostics.

- **Unified download contract (safe first phase).** Torrent, Usenet, WebDL, and local downloads now pass through shared request validation and receive one normalized status view at `GET /api/downloads`. Existing endpoints remain compatibility wrappers, so TorBox monitoring, local yt-dlp/aria2c execution, and the D1/D2/D3 import pipeline are not duplicated or replaced.
- **Unified source display.** Discovery Hub, Series, Adult discovery, and Roxxy now expose a shared source-card shape: public original/indexer URL, provider(s), filename, size, quality, subtitle languages, cache state, seed/peer/leech counts, health ratio, and tracker count. Torrent candidates with the same hash merge tracker lists before submission; signed TorBox stream URLs remain server-side.
- **All Discovery channels use the source contract.** Anime and Donghua remain on the AniList/series search logic; Film Kurasi uses the editorial/TMDb resolver; Discovery Feeds 18+, Adults Media Finder, and Smart Indo Finder retain their own 18+/provider/site restrictions while returning the same source-card fields; Roxxy keeps its direct-stream analysis and local engine choices.
- **Discovery source-search cancellation.** Source searches no longer use the GUI's fixed 25-second abort budget. They can run until the server responds, expose a nearby **Batal** action, and treat a user abort separately from a provider/network error; provider jobs remain parallel and diagnostics preserve partial provider success.
- **All long-running Discovery reads are cancellable.** Adult, feed, curated, finder, Indo, Roxxy, and series read/search requests now use the same no-short-client-timeout policy; the global busy indicator can cancel active cancellable reads, while local release/episode search controls remain available beside their actions.
- **Grouped download sources.** Source panels now order Direct Link, playback controls, nested Torrents (Cached TorBox then Uncached sorted by health), NZB, and local yt-dlp/aria2c sources. Groups use expandable tree sections and direct sources show TorBox WebDL support or an explicit unsupported/unverified reason.
- **Unified Library state badges.** Video cards across Home, Library, Your Videos, Discovery Hub, Series/Anime/Donghua, Adult/Indo Finder, Trakt, and Roxxy now use the same `IN LIBRARY`, `WAS IN LIBRARY`, and `NOT IN LIBRARY` vocabulary and state precedence.
- **Curated/PornDB catalogue coverage.** Film Kurasi, Sexiest Movies of All Time, Soft, Hard, and PornDB now receive Library-state annotations from their own feed payloads. PornDB remains a separate provider/catalogue database; only safe title/category matching against the main Library and tombstones is performed.


- **CI workflow (`.github/workflows/ci.yml`) — backlog #10 closed.** The full test suite now runs automatically on every push to `main`, every pull request, and manual dispatch, on both `ubuntu-latest` and `windows-latest` with Python 3.12 and the `requirements.txt` dependencies. The Windows leg keeps the Windows-only guardrail test honest; the Ubuntu leg additionally runs `node --check` over every script under `static/` and `templates/`. `TBH_DATA_DIR` points at `${{ runner.temp }}` so generated DB/poster files never dirty the checkout.

### Fixed

- **Test suite isolation (regression).** `tests/test_curated_films.py` truncated `curated_films` in setUp, and because another test module imported `database_manager` first during suite discovery, the suite could write to the production database and wipe the live Porn DB catalogue. The test module now pins `database_manager.DB_PATH`/`DB_DIR`/`BACKUP_DIR`/`CACHE_DIR` to a per-run temp directory, a `tests/__init__.py` bootstrap sets `TBH_DATA_DIR`, and the catalogue lost during an earlier run was recovered from the SQLite freelist (6,164 of 6,170 films, including enriched metadata).

- **Discovery downloads lost their cover when the feed row carried it as `thumb` instead of `poster_url` (e.g. JAV releases like `FC2-PPV-…`).** The detail modal displayed the cover (its painters fall back across both keys) but the download metadata builders read only one key, so `/api/torbox/add-cached` received an empty `poster_url` and the imported Library item ended up without a cover. Fixed in three places: `release_public` now resolves `poster_url or thumb` server-side, `feedDownloadMeta`/`finderDownloadMeta`/`finderSendSource` fall back across both keys, and the feed detail response refreshes `meta.poster` so a cover resolved during the source check (TMDB poster, provider thumb) is carried into the torrent/NZB submission.

## [v1.5.1] - 2026-12-09

### Added

- **Crawl rate limit for Film Kurasi.** `/api/curated/feeds/<sub_id>` now applies a per-client budget (`CRAWL_RATE_LIMIT`, 6 requests/minute) to `?force=1` and `?more=1` — the two flags that trigger network crawls — while cached opens stay unlimited. The shared rate map also prunes expired buckets so one-off clients cannot grow it without bound.

### Changed

- **`APP_VERSION` = `v1.5.1`**, matching the new release tag. `v1.5` remains the previous release.

### Fixed

- **Crawl semantics documentation.** The `ensure_sub` and `_crawl_paged_sub` docstrings claimed `?force=1` resets the crawl cursor and rebuilds from page 1; the implementation refreshes the first batch's metadata while keeping the accumulated catalogue and cursor. The docstrings now match the code, so a future change cannot "restore" the destructive behaviour by trusting them.
- **Release documentation realigned.** The completed Film Kurasi block moved from `[Unreleased]` under `[v1.5]`; `DEVELOPMENT_STATUS.md`, `HANDOFF.md` and `AI_INSTRUCTIONS.md` no longer claim the v1.5 work is uncommitted, and the release commit history is recorded.

## [v1.5] - 2026-12-09

### Added

- Schema initialization on application startup (fresh databases reach routes with settings present).
- SQLite bounded retry (`busy_timeout` + backoff) for transient lock errors.
- `/api/health` database and dependency checks.
- Global JSON error contract for `/api/*`.
- Bootstrap pagination: `/api/bootstrap` accepts `limit`/`offset` and returns `total`/`has_more`/`next_offset`.
- GUI v6 modular migration: native entry modules for downloads, intelligence, playlists, series, settings, stats, and Trakt; bridge modules for Discovery, Home, Library, and Roxxy.
- Content-derived asset cache buster (`ASSET_VERSION`).
- **Film Kurasi: two-chip curated film surface.** The Discovery "Film Kurasi" tab now offers **General Movies** (Top 500 Movies / Super Hero / Sci-fi from Letterboxd and Taste.io) and **Sexiest Movies of all time** (Soft / Hard / Porn DB from Rotten Tomatoes, thelordofporn, film-adult.video and Letterboxd), each sub-category scraping its sources into `curated_films` + `curated_feed_state` (new `migrate_curated_films_schema`).
- **`curated_films` / `curated_feed_state` schema**: one row per movie keeps cover, overview, director, cast, actresses, genres, rating + source, age rating, duration and category so a download can be resolved without re-scraping. A per-sub-category row records the build timestamp, provider status and last error for the on-demand TTL.
- **`curated_films.py`** scrapers for Letterboxd list markup (`posteritem`, deterministic `a.ltrbxd.com` poster), Taste.io `__NEXT_DATA__`, film-adult.video poster grids + movie detail pages (director/cast/genre/duration/metadata), thelordofporn top slides, and the existing Rotten Tomatoes editorial parser. Builds are on demand behind a 12-hour TTL and a per-sub-category lock.
- **`/api/curated/feeds`, `/api/curated/feeds/<sub_id>` (with `?force=1` and `?more=1`), `/api/curated/feeds/<sub_id>/<film_key>/sources`** (`routes_curated.py`). The browser only sends a fixed sub-category id and the server-side `film_key`.
- **Incremental offline+online crawl for the Porn DB catalogue.** film-adult's `/en/movies/` is 400+ pages (~6.000 films); instead of fetching everything (slow and bot-hostile) the feed now crawls it batch by batch. The first open stores pages 1–8, each **Muat lebih banyak** click appends the next 8 pages to the permanent SQLite catalogue, and the crawl cursor (`crawl_page`/`crawl_total_pages`/`crawl_complete` on `curated_feed_state`) survives restarts. Already-crawled films are served instantly from the offline store; only new batches touch the network. **Segarkan** refreshes the first batch's metadata without shrinking the accumulated catalogue.
- **Hybrid source resolution**: General Movies resolves via TMDB + TorBox cached/torrent/NZB in `general_movie`; Sexiest Movies resolves via `adult_availability` for `english_adult`. film-adult movies lazily fill director/cast/duration from their detail page and persist it.
- **Live HTTP M3U redirect `/stream/id/<media_id>`** — opaque stable playback URL for M3U files. Remote M3U entries now use the media id form so the playlist no longer embeds the server's local file paths (the legacy `/stream/<unique_key>` form still resolves for previously saved M3U files).
- `docs/AI_INSTRUCTIONS.md` — instruksi kerja AI: wajib pahami menyeluruh sebelum eksekusi (anti-regresi), peta modul, alur kerja test-first, aturan CRLF/encoding, hemat token, peta skill `tbh-*`, dan larangan destruktif tanpa konfirmasi. Ditambah agar AI pengganti tidak mengeksekusi perintah tanpa memahami aplikasi secara utuh.
- `docs/CHANGELOG.md` — every change to this repository is now recorded here before release.

### Changed

- Film Kurasi UI (`renderMovies`) now renders two chip rows (main category, then sub-category) from the curated API instead of the single `sexiest_all_time` feed; `feedDownloadMeta` files each item into `general_movie` or `english_adult` from its item `category`.
- `/stream/*` redirect responses now send `Cache-Control: no-store`: the redirect targets a short-lived signed TorBox URL, so caching the 302 would replay an expired link.
- `/api/media/<id>/remote-m3u` and `/api/playlists/<id>/download` also send `Cache-Control: no-store` so regenerated playlists always reach the client.
- Cloud stream targets are validated to be `http`/`https` before redirecting; anything else yields 502 instead of an open redirect to an arbitrary scheme.
- `APP_VERSION` follows the release tag (`v1.5`); internal sync labels (`v1.3DT` … `v1.12.9`) live in commit messages only.
- GUI v6 is the default surface at `/`; retired aliases (`/v2`, `/gui-preview`, `/gui-preview-2`, `/gui-v5`) redirect to `/`.

### Fixed

- Catalog display totals: the GUI previously reported "Total katalog 250" for a 700-item library because every headline number was computed from the loaded page. Totals now come from the `/api/bootstrap` server aggregates (`state.stats`), and Library pages through the catalog with a "Muat lebih banyak" button.
- Stale front-end after deployment: versioned static assets were pinned `immutable` for one year behind a release-only cache buster, and the fallback loader requested `?v=fallback`. `ASSET_VERSION` is now derived from the front-end source contents; HTML pages are `no-store`.
- **PornOne (and other query-string MP4) sources could not play in the Web player.** The inline player detects HLS-vs-progressive from the URL, but the same-origin proxy URL hides the real target as a percent-encoded `url=` parameter (`.mp4?lang=en` becomes `.mp4%3F...`), so a 1080p progressive MP4 was classified as `unknown`. The player then handed it to hls.js, which tried to parse it as a manifest and downloaded the entire file without a `Range` request before failing. `playbackKind` now decodes the proxy `url` param (all three surfaces: `gui-v6.js`, `roxxy-entry.js`, `templates/roxxy.html`), and each Indo source card ships an explicit `is_hls` flag from the server so the player never has to guess.
- **Proxied video playback stalled until the whole file was buffered.** The `/api/` metrics hook called `Response.calculate_content_length()` in `after_request`, which materializes a streamed generator response into memory before the first byte is sent. For the Indo-site media proxy this meant a video only started playing after the entire upstream file had been pulled through the server (TTFB ~1 s for a 1 s stream). The hook now reads the `Content-Length` header (`response.content_length`) instead, so streamed bodies flow immediately; a regression test guards both the contract and the hook source.

## [v1.4] - 2026-12-08

Consolidated application updates (see git history for module-level detail).

## [v1.3] - 2026-11-29

Consolidated update: surfaced provider failures, validated API keys, repaired Adult fallback, tombstones and "WAS IN LIBRARY" badges.

## [v1.1] - 2026-11-22

6-category Discovery Hub, instant TorBox cache checker, series episode tracking, multi-OS player support.

## [v1.0] - 2026-11-21

Initial public release: visual metadata catalog, auto-subtitles, `.m3u` playlist builder for VLC/MPV.
- **Trakt search and watched sync.** Added server-side movie/serial title
  search and an explicit **Sync Library watched** action. Only watched Library
  rows with known TMDB IDs are sent to Trakt History; credentials remain
  backend-only and no background sync is introduced.
- **Trakt cinema dashboard refresh.** Reworked the Trakt view with a branded
  hero/status area, compact responsive search controls, feed summary cards,
  and a clearer Recommended/Watchlist/Liked Lists navigator.
- **Adult Finder multi-site search.** Adults Media Finder can now select
  several registry websites and merge their results in one request. Selecting
  sites without a keyword now shows a clear instruction instead of presenting
  an empty result as if the search had failed.
