# Handoff

> Baca **`docs/AI_INSTRUCTIONS.md`** lebih dulu — aturan kerja anti-regresi, hemat token, dan peta modul. Dokumen ini melengkapi instruksi tersebut dengan status serah-terima.

## Version

Code current at `v1.7` (matches `APP_VERSION` and the `v1.7` release tag). Development after this release is recorded in `docs/CHANGELOG.md` under `Unreleased` for `v1.8`.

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
- Library-card state presentation is centralized in `static/ui/components/library-status.js`; `in_library` always wins over `was_in_library`, and cards without either flag explicitly show `NOT IN LIBRARY`. Keep `NEEDS REVIEW`, watched, and source badges separate from the Library-state badge.
- Curated catalogue endpoints annotate `general_movie` and `english_adult` rows through `adult_service.annotate_title_library()`. Do not merge ThePornDB records into `media_items`; PornDB is an external catalogue and its state must remain a safe, title/category-scoped hint.
- Offline detection and clear network errors.
- V6 domain registry and native/bridge migration contract in `static/ui/core/v6-domains.js`.

## GUI v6 extraction status

Native entry modules: Discovery, Home, Library, downloads, intelligence, playlists, series, settings, stats, Trakt.

Roxxy is rendered natively by the v6 controller; the standalone page and
`/roxxy` route are retired. `/roxxy` returns 404.

## v1.7 checkpoint

- Fase 6 initial Adult/Indo source, capability, Library-state, and async-action
  slices are complete; provider-specific endpoints and adult safety gates remain
  unchanged. Adult discovery cache reads reject invalid/non-positive monotonic
  timestamps.
- Fase 7 Trakt feed, liked-list, and connection-status retry/cancellation are
  complete for the available backend contract. Search/sync remain queued because
  no safe backend endpoints exist.
- Fase 8 shared API errors distinguish `cancelled`, `offline`, `timeout`,
  `network_error`, and `http_error`; cancelled requests skip retry. Shared
  async actions expose `queued/running/completed/failed/cancelled` through
  `data-operation-state` and an optional callback. Provider reads use
  endpoint-specific timeouts.
- Latest validation: full suite **1301 passed / 964 subtests**, focused Fase 6
  suite **286 passed / 617 subtests**, RSS parser suite **67 passed**, and
  Playwright browser smoke confirmed zero page errors and rendered Home results.
- Released as `v1.7` (see Release history). Next `v1.8` cycle started with the
  Fase 3 Library card/grid/pagination extraction into
  `static/ui/views/library-grid.js` (re-exported via `views/library-entry.js`),
  plus idle-poll stopping and snapshot-diff rendering in
  `static/ui/views/downloads-entry.js` and `static/ui/gui-v6.js`.

The active UI contract is documented in `docs/TMH_UI_CONTRACT.md`; the phased
implementation plan, dependencies, acceptance criteria, and release gates are
documented in `docs/TMH_DEVELOPMENT_ROADMAP.md`.

## Pending tasks

### Release gate (next required work)

- Manual browser QA at 390px, 768px, and 1280px.
- Verify empty Library, offline handling, adult gate, playback, and download
  flows.
- Bump `APP_VERSION` from `v1.7` to `v1.8`, commit, tag `v1.8`, and publish
  release notes.

### Deferred, not scheduled

- **Web player progress throttle (Fase 8 observability, optional):** the browser
  player in `gui-v6.js` (`openBrowserPlayer`) saves watch progress at most once
  per 10 seconds plus forced saves on pause/ended/close. Candidate
  optimizations: raise the throttle window (20-30 s), use
  `navigator.sendBeacon()` for the final save, or ignore server writes when the
  position changed by less than N seconds. No backend task is involved.
- **`v6-manual` direct-availability checker extraction (deferred):** the
  "Cek ketersediaan langsung" panel in the Adult Finder
  (`finderManualNode` + `runManualAvailability`, plus the shared
  `finderAvailabilityPanel`/`finderSendSource` helpers in `gui-v6.js`) is the
  only Discover sub-feature that may move to its own module later. It is a
  self-contained engine that checks cached/uncached/NZB availability across all
  Torrents and NZB indexers and sends results to TorBox. This extraction is
  optional and should wait until all other roadmap phases are complete. The
  rest of the inline Discover view stays in `gui-v6.js` — there is no plan to
  extract the whole Discover view.

## Release history

`v1.5` was committed in staged module groups and tagged; `v1.5.1` follows with the crawl rate limit and documentation realignment, `v1.6` with the unified GUI v6 foundation, and `v1.7` with the UI foundation, Home/Library extraction, Roxxy/Adult/Indo operation parity, and async operation contract. For future releases use the same shape:

1. one commit per module (`core`, `media`, `curated`, `ui`, `tests`, `docs`)
2. `APP_VERSION` bumped in the release commit
3. full suite green before `git tag -a vX.Y.Z`

User owns commit and push unless explicitly requested.

## Known test note

Fresh temporary DB tests may fail when fixtures do not initialize `settings`; classify those failures separately from UI changes.
