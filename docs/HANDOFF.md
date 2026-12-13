# Handoff

> Baca **`docs/AI_INSTRUCTIONS.md`** lebih dulu — aturan kerja anti-regresi, hemat token, dan peta modul. Dokumen ini melengkapi instruksi tersebut dengan status serah-terima.

## Version

Runtime version is `v1.9` (`APP_VERSION` and release tag); the branch also
contains unreleased v1.10 work: Trakt watched two-way sync and the Manual
Finder provider/broadening/UI slice. That slice is complete; the next candidate
is the Prowlarr/Jackett settings guidance (P4).

## Current UI

GUI v6 serves `/`. `/gui-v6` remains alias. Retired preview routes and `/legacy`
are gone; unknown legacy paths return 404.

## Completed

- Compact `/api/bootstrap` list payload with detail fetch through `/api/media/<media_id>`.
- Modal stack in GUI v6; Escape closes top modal first.
- Task progress and API busy state in browser title.
- Downloads UX: visible request/button spinners, endpoint-specific request deadlines, one safe GET/HEAD retry, descriptive timeout errors, complete status pills, and persistent TorBox import-stage checklist.
- TorBox auto-import stages are written to the existing `media_process_events` table and mirrored in the live monitor: metadata, classification, cover, subtitle, and `auto_add`.
- Tracked TorBox completions use the incremental auto-add path and per-item monitor polling; do not remove the full paginated sync because it remains responsible for external additions, missing-file reconciliation, and restart recovery.
- Subtitle retrieval now uses normalized name matching and title aliases; preserve the `diagnostics` reason list when adding providers or changing subtitle UI messaging.
- Comet is not a plain public `/stream/...` endpoint anymore. Keep the Base64 config path and TorBox `debridServices` payload in sync with ElfHosted/g0ldyy Comet; never log or expose the generated URL because it contains the TorBox API key.
- The safe download-unification phase adds `download_service.py` and `GET /api/downloads`; keep existing TorBox/local route wrappers until the unified submit adapter has equivalent validation, idempotency, and failure coverage.
- Source cards use `download_service.standardize_source()`. Do not expose magnet/NZB credentials or signed TorBox CDN URLs as "Original URL"; use the server playback endpoint after import for TorBox direct links.
- The same source-card contract is consumed by curated films (`movie_feeds`), adult feeds (`adult_feeds`), Adults Media Finder (`adult_availability`), Smart Indo direct streams (`routes_adult`/`indo_media`), mainstream Discovery/Series, and Roxxy analysis. Keep channel-specific safety gates and provider restrictions in their original modules.
- Discovery/Series and other provider reads use the shared endpoint-specific timeout policy with `AbortController`. Keep explicit `timeout: 0` only where an intentionally unbounded operation has a nearby cancellation escape hatch; do not use it as a blanket default.
- `gui-v6.js` also registers cancellable `/api/discover`, `/api/series`, `/api/adult`, `/api/curated`, and `/api/roxxy` read/search requests in the global busy indicator. Mutating WebDL/local/player/add routes remain excluded from global cancellation.
- Source grouping is centralized in `static/ui/components/source-display.js` (`groupedSourceNodes`). Keep source actions separate from grouping so cached/uncached ordering and capability messaging remain consistent across Discovery, Series, Adult feeds, and Roxxy.
- Discovery Library-state presentation is centralized in
  `static/ui/components/library-status.js`; `in_library` always wins over
  `was_in_library`, and candidates without either flag explicitly show
  `NOT IN LIBRARY`. Do not add this badge to Katalog or Your Videos: both are
  already Library surfaces. Home local/smart rails likewise omit it; only
  discovery-backed Home rails show the three states. Keep `NEEDS REVIEW`,
  watched, category, and source badges separate.
- Curated catalogue endpoints annotate `general_movie` and `english_adult` rows through `adult_service.annotate_title_library()`. Do not merge ThePornDB records into `media_items`; PornDB is an external catalogue and its state must remain a safe, title/category-scoped hint.
- Offline detection and clear network errors.
- V6 domain registry and native/bridge migration contract in `static/ui/core/v6-domains.js`.

## GUI v6 extraction status

Native entry modules: Discovery, Home, Library, downloads, intelligence, playlists, series, settings, stats, Trakt.

Roxxy is rendered natively by the v6 controller; the standalone page and
`/roxxy` route are retired. `/roxxy` returns 404.

## v1.9 checkpoint

- Fase 6 initial Adult/Indo source, capability, Library-state, and async-action
  slices are complete; provider-specific endpoints and adult safety gates remain
  unchanged. Adult discovery cache reads reject invalid/non-positive monotonic
  timestamps.
- Fase 7 Trakt feed, liked-list, connection-status retry/cancellation, title
  search, and watched-history sync are complete. Search remains read-only;
  `scope=watched` submits local watched items, while explicit `scope=two_way`
  also pulls exact remote movie/episode matches and never marks local rows
  unwatched.
- Fase 8 shared API errors distinguish `cancelled`, `offline`, `timeout`,
  `network_error`, and `http_error`; cancelled requests skip retry. Shared
  async actions expose `queued/running/completed/failed/cancelled` through
  `data-operation-state` and an optional callback. Provider reads use
  endpoint-specific timeouts.
- Latest validation: full suite **1314 passed / 975 subtests**; focused UI,
  Trakt, and Adult Finder checks passed; browser smoke confirmed zero page
  errors on the active native surfaces.
- Released as `v1.9`; tag and GitHub Release are published. No release blocker
  or scheduled deferred work remains.

## v1.10 checkpoint — Manual Finder providers & query broadening

Reference: [`TMH_MANUAL_FINDER.md`](TMH_MANUAL_FINDER.md). Commits
`deb5e32`, `97c0ae4`, `4fe00f6`, `a1fbaf6`; CI green on `ubuntu-latest` and
`windows-latest`.

- **Torrent coverage:** the adult path now queries 1337x, BTDigg, and
  TorrentsCSV in addition to SolidTorrents/APIBay/Sukebei/Knaben, and treats
  configured Prowlarr and Newznab/Jackett endpoints as torrent sources
  (`want="torrent"`, categories `6000–6040`).
- **NZBGeek:** registered as a first-class configured indexer. Search returns
  only an opaque `nzb_item_id`; downloads are server-side and redirects are
  followed only inside `nzbgeek.info`.
- **Query normalization:** `adult_availability.query_variants()` retries once
  when the exact query finds nothing — separator-less JAV code, leading
  embedded code, quality-tag-stripped core, or a compact keyword set. Feed
  scope keeps the single exact query (`broaden=False`).
- **Response contract:** payloads expose `matched_query` and `query_attempts`;
  every torrent/NZB row carries `match_score`. `search.errors[]` includes the
  attempted `query`.
- **UI:** `finder-manual.js` shows `Kecocokan N%` per result, lists the keyword
  attempts when broadened, and adds the collapsible “Panduan kata kunci &
  indexer” block.
- **Tests:** `test_adult_availability` 51, `test_discovery_indexers` 41,
  contract assertions in `test_gui_v6_contract`. Full suite **1,334 OK**.

Known limitation: with `nzb` enabled, Prowlarr is queried twice per manual
search (torrent and NZB wants). A shared response cache is the next optional
optimization.

The active UI contract is documented in `docs/TMH_UI_CONTRACT.md`; the phased
implementation plan, dependencies, acceptance criteria, and release gates are
documented in `docs/TMH_DEVELOPMENT_ROADMAP.md`.

## Pending tasks

### Release gate (completed)

- Manual browser QA passed at 390px, 768px, and 1280px, including empty
  Library, offline handling, adult gate, playback, and download flows.
- `APP_VERSION` is `v1.9`, the `v1.9` tag is published, and release notes are
  finalized.

No scheduled pending task remains. Next candidate (P4, not started): Settings
guidance for Prowlarr/Jackett XXX categories plus a server-side indexer
connection test. Details in [`TMH_MANUAL_FINDER.md`](TMH_MANUAL_FINDER.md)
section 12.

Completed follow-ups:

- **Web player progress throttle:** completed in the v1.9 preparation slice.
  `openBrowserPlayer` saves normal progress at most once per 20 seconds and
  ignores changes below 5 seconds; modal close uses `navigator.sendBeacon()`
  with a normal POST fallback. Pause/ended saves remain immediate.
- **`v6-manual` direct-availability checker:** completed in the v1.9
  preparation slice. `static/ui/views/finder-manual.js` owns
  `finderManualNode`, `runManualAvailability`, availability grouping, and
  `finderSendSource`. The rest of the inline Discover view remains in
  `gui-v6.js`; there is no plan to extract the whole Discover view.

- **Trakt search/sync:** completed in v1.9. Search is read-only and watched
  history sync is explicit, one-way, and TMDB-ID based.

- **Adult Finder multi-site search:** completed in v1.9. Selected registry
  websites are sent as a merged backend search request.

- **Application blueprint:** completed in
  `docs/readme/TorBoxMediaHub-Application-Blueprint-v1.9.pdf`.

- **Trakt watched two-way sync:** completed in the unreleased v1.10 cycle through
  `POST /api/trakt/sync` payload `{"scope":"two_way"}`. Pull matching is
  TMDB-based for movies and TMDB + season + episode for shows; it is additive
  and never marks local rows unwatched.

## Release history

`v1.5` was committed in staged module groups and tagged; `v1.5.1` follows with the crawl rate limit and documentation realignment, `v1.6` with the unified GUI v6 foundation, and `v1.7` with the UI foundation, Home/Library extraction, Roxxy/Adult/Indo operation parity, and async operation contract. For future releases use the same shape:

1. one commit per module (`core`, `media`, `curated`, `ui`, `tests`, `docs`)
2. `APP_VERSION` bumped in the release commit
3. full suite green before `git tag -a vX.Y.Z`

User owns commit and push unless explicitly requested.

## Known test note

Fresh temporary DB tests may fail when fixtures do not initialize `settings`; classify those failures separately from UI changes.
