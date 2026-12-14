# Handoff

> Baca **`docs/AI_INSTRUCTIONS.md`** lebih dulu — aturan kerja anti-regresi, hemat token, dan peta modul. Dokumen ini melengkapi instruksi tersebut dengan status serah-terima.

## Version

Runtime version is `v1.9` (`APP_VERSION` and release tag); the branch also
contains unreleased v1.10 work: Trakt watched two-way sync, the Manual Finder
provider/broadening/UI slice, the Settings indexer connection test with
Prowlarr/Jackett XXX guidance, the completed Fase 11 post-UI hardening, and
Fase 13 E1–E5 (Discovery capabilities, server-annotated Library state, the
single download dispatcher, cover health, and dead-symbol cleanup). That slice
is complete.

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
- **Discovery action permission is one client rule (Fase 13 E1).** Read
  `static/ui/core/media-contract.js` (`capabilitiesOf`, `canSendWebdl`, …)
  instead of comparing `item.webdl` to `"ok"/"conditional"` or branching on
  `source_kind === "indo_site"` for permission; the server's
  `item.capabilities` wins and rows without it fall back to the old rule.
  Catalogue cards show only positive WebDL labels (`WebDL`, `WebDL?`) and the
  send button only for a supported host; "Website ini tidak didukung TorBox
  WebDL" lives only in `capabilityNote` on the source card.
  `WEBDL_SENDABLE` must stay equal to `discovery_sources._WEBDL_SENDABLE`.
- **Film & Serial Library state is a server annotation (Fase 13 E2).**
  `/api/discover` runs `adult_service.annotate_title_library()` before caching
  (cache keys carry a `v2:` prefix; keep bumping it when the row shape grows).
  The GUI trusts an annotated `in_library`/`was_in_library` first and keeps the
  local index only as a fallback for negatives, because the server matcher is
  title-scoped while the index also knows `tmdb_id` and series rows.
- **One client download endpoint (Fase 13 E3).** `static/ui/core/discovery/
  download.js` exposes only `submit: "/api/download/submit"`; every builder
  writes an explicit `kind` and the server resolves category/gate from
  `source_key`. Add a new surface by calling `downloadRequest(kind, spec)` —
  never by recreating an old payload or naming a legacy route. The old routes
  stay registered as shims for addons and stale clients.
- **Cover health is read-only (Fase 13 E4).** The poster proxy keeps
  in-memory hit/fetch/error counters; `GET /api/discovery/cover/health` adds
  Library buckets from `media_items.poster_status` and at most 20 `missing`
  rows (id/title/status only). Retry uses `POST
  /api/media/<id>/poster/retry`; never add a second cover write path or put a
  stored URL/error into this payload.
- Offline detection and clear network errors.
- V6 domain registry and native/bridge migration contract in `static/ui/core/v6-domains.js`.
- Status labels/tones come from `static/ui/core/status.js` only; views must not
  hard-code a label or tone class (`statusToneClass()` maps tone → CSS family).
- Discovery indexer state is one diagnostic shape from
  `discovery_indexers.provider_diagnostic()`; do not add a second status schema.
  `provider_notice_text()` turns failures into human sentences — never surface a
  raw `HTTP 403` or stack text.
- Long-running workers must be started through `job_registry.spawn()` so
  `/api/task/status` can list them and shutdown can join them under one budget.
- Subtitle tracks carry `track_kind` (`full`/`sdh`/`forced`); a forced track is
  playable but never sets `has_subtitle`/`subtitle_languages`.
- Poster proxies accept only documented width tokens; a shift/edit to subtitle
  timing must keep encoding, BOM, and line endings byte-identical roundtrip.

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
- **Settings:** a **Tes koneksi** button per indexer URL probes URL + key
  together and reports `xxx_categories` (6000–6099), `indexer_count`
  (Prowlarr) and `categories_count` (Newznab caps). NZBGeek gained a caps
  probe, and the Indexer panel carries a Prowlarr/Jackett XXX setup guide.
- **Prowlarr scan fix:** the adapter now scans the whole Prowlarr/Torznab
  response and stops once it has enough usable rows, instead of slicing the
  first 40 entries before filtering. Previously, download-only torrent rows
  (no infohash, e.g. Free JAV Torrent) filled the slice and hid every usable
  Knaben/TPB/xxxtor row; a `Dorm Party` search returned 176 releases and 0
  adapter rows. Configured Prowlarr/Newznab searches also use
  `_CONFIGURED_TIMEOUT = (5, 30)`: a cold Prowlarr fan-out takes 8–40 s and the
  shared 10 s read timeout aborted it during the parallel availability search
  (`Max retries exceeded`). Provider `error` strings are now returned in the
  availability payload.
- **Tests:** `test_adult_availability` 57, `test_discovery_indexers` 55,
  contract assertions in `test_gui_v6_contract`. Full suite **1,355 OK**.

Known limitation: with `nzb` enabled, Prowlarr is queried twice per manual
search (torrent and NZB wants). A shared response cache is the next optional
optimization.

## v1.10 checkpoint — Manual Finder two-stage availability

- **API stage split:** `/api/adult/availability/search` accepts
  `stage=local|configured|all` (default `all` for backward compatibility), and
  `adult_torrent.search()` / `adult_nzb.search()` take the same switch.
  `local` runs public/direct indexers (including NZBGeek/NZBFinder) and skips
  Prowlarr/Jackett; `configured` runs only Prowlarr/Jackett. Each stage has its
  own discovery cache entry, and `adult_availability` includes the stage in its
  own result cache key.
- **Response contract:** the payload now carries `stage` and
  `stage2 = {configured, indexers, torrent, nzb}`.
  `configured_stage_indexers()` in both discovery modules reports the stage-2
  ids without exposing URLs or keys.
- **UI:** `finder-manual.js` fetches stage 1, renders it immediately with a
  "Tahap 2 berjalan" note, then fetches stage 2 and merges via
  `mergeAvailability()` (infohash-keyed, strongest cache bucket wins, sources
  union). Uncached rows are split into collapsible "Aplikasi Indexer" and
  "Prowlarr / Jackett" groups. Ordering stays Cached → NZB → Uncached indexer
  → Uncached Prowlarr. When nothing is configured, stage 2 is skipped without a
  request and the panel says so.
- **Guidance rule:** slow API steps must explain the stage and keep partial
  results usable; recorded in `docs/AI_INSTRUCTIONS.md` and
  `docs/TMH_UI_CONTRACT.md`.
- **Tests:** stage/cache-key/summary/route coverage added; full suite
  **1,355 OK**.

The active UI contract is documented in `docs/TMH_UI_CONTRACT.md`; the phased
implementation plan, dependencies, acceptance criteria, and release gates are
documented in `docs/TMH_DEVELOPMENT_ROADMAP.md`.

## v1.10 checkpoint — Fase 11 post-UI hardening (Done)

Canonical plan and measured results: `docs/TMH_DEVELOPMENT_ROADMAP.md` §Fase 11.
All eleven WPs are complete and pushed (`e419597`, `cb723f1`, `0d1d355`,
`dff4518`).

- **Status vocabulary (11.3):** `static/ui/core/status.js` owns every
  label/tone/hint; all badge and pill sites route through it.
- **Library-state and paging (11.1/11.2/11.4):** scroll/modal fixes, back-to-top,
  filter-aware catalog drain, tombstone matching, live-wins reconciliation.
- **Trakt (11.5):** episode-exact push, `not_found` reporting, skip counters.
- **Accessibility and layout (11.6/11.7):** skip link, live task chip, modal
  label/trap assertions, page header, Settings fieldsets.
- **Poster variants (11.8):** `&w=` whitelist on the proxy, `core/posters.js`
  `srcset` 185/342/500, cache pruned 1500→1200 files (−81% bytes).
- **Colour tokens (11.9):** 41 `--v6-*-a<permil>` tokens replace 157 literals.
- **Provider honesty and jobs (11.10):** one diagnostic shape for shared and
  legacy sources, `auth_error`/`blocked`/`rate_limited`/`cooldown`, quota and
  `Retry-After` parsing, `paused_until`/`limit_note`, and `job_registry` with a
  shared shutdown budget exposed at `/api/task/status`.
- **Subtitle honesty and timing (11.11):** `track_kind`, provider state,
  404/503 `providers`, `POST /api/media/<id>/subtitle/<language>/shift`, and
  byte-identical SRT/VTT/ASS roundtrip.
- **Tests:** `tests/test_subtitle_honesty.py` (37) and
  `tests/test_provider_honesty.py` (22) plus contract suites. Full suite
  **1,457 passed / 1,203 subtests**.

## Pending tasks

### Release gate (completed)

- Manual browser QA passed at 390px, 768px, and 1280px, including empty
  Library, offline handling, adult gate, playback, and download flows.
- `APP_VERSION` is `v1.9`, the `v1.9` tag is published, and release notes are
  finalized.

No scheduled pending task remains. Fase 11 post-UI hardening is complete
(`docs/TMH_DEVELOPMENT_ROADMAP.md` §Fase 11) and the Manual Finder slice,
including the P4 Settings connection test and Prowlarr/Jackett XXX guidance, is
complete ([`TMH_MANUAL_FINDER.md`](TMH_MANUAL_FINDER.md)). Fase 12 (Discovery
Core, D1-D8 + D1b/D4b/D5b) is done at `fb9d9a8` with **1.553 tests / 1.345
subtests**.

### Current phase (complete)

Fase 13 E1–E5 are done: the client reads server `capabilities`, `/api/discover`
annotates `library_state`, every client submission uses
`POST /api/download/submit`, `GET /api/discovery/cover/health` backs a
read-only cover panel, and the dead Discovery symbols are gone. Full suite
**1.585 tests OK** (2026-12-14). Plan and per-package acceptance:
[`TMH_FASE13_PLAN.md`](TMH_FASE13_PLAN.md).

Open follow-ups that are not part of a phase:

- **Optional optimization:** with `nzb` enabled, Prowlarr is queried twice per
  manual search (torrent and NZB wants); a shared response cache would remove
  the duplicate call. No correctness impact.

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
