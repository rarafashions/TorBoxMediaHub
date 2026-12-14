# Development Status

## Current version

- Release version: `v1.9` (matches `APP_VERSION` in `app.py` and the git tag)
- Development cycle: `v1.10` (unreleased)
- Previous release: `v1.8`
- Default UI: GUI v6 at `/`
- GUI v6 alias: `/gui-v6`
- Retired UI aliases (`/v2`, `/gui-preview`, `/gui-preview-2`, `/gui-v5`, `/legacy`, `/roxxy`): removed in v1.8 Fase 9 — unknown paths now return 404

## v1.5.1 stability work

- Film Kurasi crawl triggers (`?force=1` / `?more=1`) are rate limited per client
- Rate-limit buckets are pruned so one-off clients cannot grow the map without bound
- Crawl docstrings realigned with the non-destructive `force` behaviour
- Release documentation realigned after the v1.5 tag

## Post-v1.5.1 work

- Discovery download cover regression fixed: catalog feeds expose the cover as `thumb`, download metadata now resolves `poster_url || thumb` server-side and in the UI
- CI workflow (`.github/workflows/ci.yml`): the full suite runs on every push to `main` and every pull request, on `ubuntu-latest` and `windows-latest`, plus a `node --check` pass over all UI scripts

## Recent work

- GUI v6 shared UI modules and modal stack
- GUI v6 native view migration: native entry modules now cover downloads, intelligence, playlists, series, settings, stats, and Trakt
- Discovery, Home, and Library now dispatch through native entry modules with explicit contexts, while Roxxy's active surface is native in `gui-v6.js` and no longer embeds the standalone page
- **UI foundation contract:** `docs/TMH_UI_CONTRACT.md` is now the active design/UX boundary. GUI v6 is the only development shell; retired v2-v5/legacy and standalone Roxxy pages receive compatibility or security fixes only. The active home no longer contains a duplicate catalogue browser, and `/roxxy` now returns 404.
- **Development roadmap:** `docs/TMH_DEVELOPMENT_ROADMAP.md` defines the phased migration from UI foundation through Roxxy parity, Your Videos, Trakt, legacy removal, and release QA.
- **v1.7 starting inventory:** `docs/TMH_UI_INVENTORY.md` records current v6 view ownership, shared component gaps, backend boundaries, and the first extraction backlog.
- **v1.7 Fase 1 foundation complete:** shared v6 API execution, request policy, async action lifecycle, media payload normalization, and native-view contract coverage are implemented. The next milestone is incremental Home and Library extraction.
- **v1.7 Fase 2/3 started:** Home and Library dispatch through their native entry modules with explicit contexts; the controller remains the temporary domain-helper owner until parity extraction is complete.
- **v1.7 Home/Library helper slice complete:** the Home Explore Hub and Library Filter Bar now live in `static/ui/views/home-library-components.js`, with controller calls removed and parity coverage updated.
- **v1.7 Home rails slice complete:** smart rails, regular rails, and TMDb Top 10 rails now live in `static/ui/views/home-rails.js`.
- **v1.7 Home Hero and badge slice complete:** the Hero carousel now lives in `static/ui/views/home-hero.js`. Loaded catalog items are explicitly treated as `IN LIBRARY` in reused Home media cards, fixing false `NOT IN LIBRARY` badges.
- **v1.7 Fase 4 Your Videos lifecycle audit complete:** stale filter fetches now use `AbortController`, pending Your Videos requests are cancelled when leaving the view, and watched/bulk actions use the shared async button lifecycle.
- **v1.7 Your Videos interaction slice complete:** retry mount, Sync/Scan, detail/sidebar focus return, and bulk playlist creation now use explicit lifecycle and accessibility handling.
- **v1.7 Your Videos responsive/parity audit complete:** breakpoints for 390px, 768px, and 1280px are covered, and the manual action matrix is documented in `docs/TMH_YOUR_VIDEOS_PARITY.md`.
- **v1.7 Fase 5 Roxxy catalog slice started:** pure manifest/catalog helpers now live in `static/ui/views/roxxy-catalog.js` and are consumed by the active native v6 Roxxy controller.
- **v1.7 Roxxy metadata/stream slice:** download metadata, subtitle normalization, playback URL shaping, and stream-kind detection now use `static/ui/views/roxxy-playback.js`.
- **v1.7 Roxxy source action lifecycle:** WebDL submission and stream retry now use shared async-action busy/error handling.
- **v1.7 Roxxy local queue/D1-D3 slice:** local cancel, retry, and history-clear actions use shared lifecycle handling; Library queue rows now render server-provided D1/D2/D3 stage chips.
- **v1.7 Roxxy native boundary:** active v6 routing now dispatches through `static/ui/views/roxxy-native-entry.js`; standalone `roxxy-entry.js` remains compatibility-only.
- **v1.7 Roxxy detail cancellation:** metadata, TorBox status, and stream requests are aborted when the detail modal closes.
- **v1.7 Roxxy action parity:** general WebDL submission and manifest-save actions now use shared busy/error cleanup.
- **v1.7 Roxxy browser fix:** modal-scoped request helper is now passed into metadata rendering, fixing stream and TorBox status requests that previously raised `request is not defined`.
- **v1.7 Fase 6 operation slice:** English Adult and Indo detail WebDL actions now use shared async busy/error cleanup without changing their gates or endpoints.
- **v1.7 Fase 6 source action slice:** Adult feed Torrent/NZB and direct WebDL cards now use shared lifecycle handling while keeping provider and Library status separate.
- **v1.7 Fase 6 Smart Indo action slice:** paste-link inspection, WebDL submission, and local MP4 download now use shared lifecycle handling.
- **v1.7 Fase 6 NZB action slice:** English Adult NZB submission and alternate torrent search now use shared lifecycle handling with existing premium-indexer guidance preserved.
- **v1.7 Fase 6 Adult stream action slice:** TorBox cached/uncached submission and local yt-dlp/aria2c download now use shared lifecycle handling.
- **v1.7 Fase 6 Adult utility actions:** manual-link inspection and download-status refresh now use shared lifecycle handling.
- **v1.7 Fase 6 catalogue-card actions:** Adult and Indo card WebDL submissions now use shared lifecycle handling with provider endpoint mapping and Library badges preserved.
- **v1.7 Fase 6 cache hardening:** Adult discovery cache ignores non-positive timestamps as expired, fixing stale detail lookups on fresh processes.
- **v1.7 Fase 7 Trakt retry slice:** feed and liked-list failures now expose explicit retry actions with shared busy/error cleanup.
- **v1.7 Fase 7 Trakt cancellation:** feed and liked-list requests now use modal/view-scoped `AbortController` cancellation when navigation changes.
- **v1.7 Fase 7 Trakt status cancellation:** connection-status refreshes now cancel stale requests during repeated refresh or navigation.
- **Historical v1.7 Fase 7 scope note:** Trakt search/sync were queued at that
  checkpoint; safe endpoints and UI were completed in v1.9.
- **v1.7 Fase 8 operation classification:** shared v6 API errors now distinguish `cancelled`, `offline`, `timeout`, `network_error`, and `http_error`; explicit cancellation skips safe-read retry.
- **v1.7 Fase 8 operation observability:** shared async actions now publish `queued`, `running`, `completed`, `failed`, or `cancelled` through button dataset state and an optional callback.
- **v1.7 Fase 8 timeout audit:** provider GET requests now use endpoint-specific timeout rules; explicit `timeout: 0` remains available for intentional caller overrides.
- **Roadmap checkpoint (2026-12-11):** Fase 0, Fase 1, Fase 2, Fase 4, and Fase 5 are marked **Done** at implementation/contract level. Fase 3, Fase 6, Fase 7, and Fase 8 remain **Active**. Fase 6's initial source/capability operation slice and Fase 8's cancellation/observability/timeout slices are complete; broader parity audit remains. Fase 9 remains **Blocked** pending legacy-test migration.
- **Historical roadmap checkpoint (2026-12-12, v1.8):** Fase 8 was marked
  Done at that checkpoint; Fase 3, Fase 6, Fase 7, and Fase 9 were still being
  closed. The current v1.9 checkpoint above is authoritative.
- **Historical Fase 5 acceptance:** `/roxxy` was first redirected during migration; the active runtime now has no iframe/legacy Roxxy shell, native Roxxy catalog/metadata/player/WebDL/cache/queue/D1-D2-D3 paths are covered, and the standalone route returns 404.
- **Historical Fase 9 checkpoint (2026-12-12):** legacy removal was then
  being closed. It is now complete in v1.9, including removal of the
  standalone Roxxy assets and route aliases.
- **v1.8 Fase 3 Library card/grid slice:** Library media cards (`renderLibraryCard`), grid composition (`renderLibraryGrid`), pagination (`renderLibraryPagination`), and Library view assembly (`renderLibraryContent`) now live in `static/ui/views/library-grid.js` and are re-exported by `static/ui/views/library-entry.js`. `gui-v6.js` delegates `mediaCard` and `renderLibrary` via `libraryContext()`, keeping bulk action bar, subtitle audit panel, and catalog fetch/mutation handlers injected until the next selection/audit slice.
- **v1.8 Fase 3 Library bulk/audit slice:** Library bulk selection and batch actions (`renderBulkBar`, `toggleSelectPage`, `toggleSelectFiltered`, `bulkPlay`, `bulkSetWatched`, `bulkAddToPlaylist`, `bulkCreatePlaylist`) plus the subtitle audit lifecycle (`startSubtitleAudit`, `loadSubtitleAuditResults`, `renderSubtitleAuditPanel`) now live in `static/ui/views/library-actions.js` and are re-exported by `static/ui/views/library-entry.js`. `gui-v6.js` keeps only thin delegations wired through `libraryActionsContext()`.
- **v1.8 Downloads idle-poll & snapshot fix:** Downloads polling in `static/ui/views/downloads-entry.js` and `static/ui/gui-v6.js` now stops automatically once no TorBox active/syncing, local queue, Library queue, or background `TASK_MGR` work remains active (`hasActiveDownloadsWork`), and skips redundant `render()` calls when `downloadsSnapshotKey` is unchanged.
- **v1.8 Fase 8 Series detail async lifecycle:** the Series detail "Cari episode hilang", "Cek cache TorBox", and "Tandai season ditonton" actions in `static/ui/views/series-entry.js` now use `runAsyncAction()` with operation state and `aria-busy` instead of manual `btn.disabled` toggles; the cancellable episode-search path keeps its `AbortController` + Batal button.
- **v1.8 Fase 8 GUI v6 live-action audit:** the remaining live manual `btn.disabled` toggles in `static/ui/gui-v6.js` were migrated to `runAsyncAction()` across the media detail modal (`findSubtitle`, `runStageRetry`, TorBox status, rating, enrich, cover, audit, metadata, classification, playlist, permanent delete, related), Your Videos playlist picker, Discover `add-cached`/adult torrent send buttons, the WebDL feed button, and the Settings key-test button. Terminal "Terkirim" release buttons keep an explicit post-success disabled flag. Derived disabled states, batch orchestrations (`refreshButton`, `roxxyPlayerBar`, the playlist delete toolbar), and the now-unused inline Series/Downloads panels in `gui-v6.js` were deliberately excluded.
- **v1.8 Fase 8 playlists-entry live-action migration:** the live Playlist manager "Keluarkan" item action in `static/ui/views/playlists-entry.js` (the active v6 boundary) now uses `runAsyncAction()`; the equivalent `openPlaylistManager` inside `gui-v6.js` was confirmed dead (defined but never called). With this, **no live manual `btn.disabled`/`button.textContent` async toggle remains** anywhere in the gui-v6 shell or its native entry modules. All remaining manual toggles live in dead `views/*.js` (the retired `home.js` ecosystem) or compatibility-only `roxxy-entry.js`.
- **v1.8 pending item:** browser player watch-progress optimization was
  completed in v1.9 with a 20-second throttle, minimum delta, and final close
  snapshot.
- **v1.8 Fase 8 Home rail cancellation:** `loadSmartHome` and `loadHomeTop10` in `gui-v6.js` now create and store `AbortController`s, pass `signal` to the shared API client, skip surfacing cancelled reads as errors, and `render()` calls `cancelHomeRequests(state)` whenever the active view is not Home. Before this, `cancelHomeRequests()` aborted controllers the loaders never created (a no-op). Next Fase 8 slice: Discover inline loaders still rely on `loading` guards only.
- **v1.8 Fase 8 Discover mainstream stale-request fix:** `loadDiscover` in `gui-v6.js` now coalesces a mid-flight category/feed/query change via `pending` + a fresh `loadDiscover(true)` reload (the newest selection is never dropped) and rejects stale responses via a `loadKey` identity guard, matching `loadAdultFeed`/`loadFinderSearch`/`loadIndoFinder`/`loadFeedItems`/`loadCuratedItems`. State init gained `pending`/`loadKey` for the mainstream Discover object.
- **v1.8 Fase 8 Discover movie-search stale guard:** `runMovieSearch` now rejects a stale `/api/movies/search` response when the query changed mid-flight (`if (s.q !== q) return;`), so a late result for an older keyword cannot overwrite the newer one. Load-once loaders (`loadFeedDefinitions`, `loadAdultProviders`, `loadFinderRegistry`) are intentionally kept on their `loading`/`loaded` guards.
- **v1.8 Fase 3 dead inline code sweep:** removed the never-called inline Series cluster, inline Playlists pair (`openPlaylistManager`), inline Downloads panels (`torboxPanel`/`localQueuePanel`/`libraryQueuePanel`), `featuredSeriesFor`, and `openLibrarySearch` from `gui-v6.js` (~650 lines) — live versions already live in `series-entry.js`/`playlists-entry.js`/`downloads-entry.js`. The currentTarget-capture contract heuristic was re-baselined from 5 to the true live count 3 (dead code had been inflating it; the bug guards are unchanged). Next Fase 3 slice: verify cross-surface loading/empty/error/retry consistency across Home+Library.
- **v1.8 Fase 3 dead Trakt/Settings/Intelligence helpers:** removed never-called `connectTrakt`, `disconnectTrakt`, `traktCardNode`, `traktListCardNode`, `loadTraktList`, `loadIntelligence`, `loadSettings`, `saveSettings` from `gui-v6.js` — live versions are in `trakt-entry.js`/`intelligence-entry.js`/`settings-entry.js`. A defined-but-never-called scan across the whole UI reports zero remaining dead functions in `gui-v6.js`.
- **v1.8 Fase 3 Home+Library consistency:** `renderLibraryContent` now shows the same "Katalog masih kosong" Sync Cloud / Scan Lokal CTA Home shows on a fresh empty catalog (previously it showed the misleading "Tidak ada item yang cocok" filter-empty state). `runTask` added to `libraryContext()`. Home rail loading/error/retry and bootLoading/bootError skeletons were already consistent with Library after Fase 8. Fase 3 cleanup + consistency is now functionally complete at the implementation/contract level.
- **v1.8 Fase 3 Home entry wiring fix (re-audit):** a re-audit of Fase 3 found `renderHomeContent` in `home-entry.js` was exported but never called — Home actually rendered through an inline `renderHome(host)` duplicate in `gui-v6.js`. The controller now delegates `heroCarouselDestroy = renderHomeContent(host, homeContext())`, `homeContext()` gained `appendAll`/`refreshBootstrap` and lost its dead helper keys, and ~470 lines of dead Home helpers (`smartRailNode`, `smartHomeNode`, `top10Card`, `top10Rail`, `homeTop10Node`, `homeRail`, `heroSlides`, `renderHomeHero`) plus four unused imports were removed. `test_gui_v6_contract.py` was migrated to assert the funnel from `home-entry.js` (65 tests pass). This makes the earlier "functionally complete" claim structurally true: Home now dispatches through its native entry module exactly as Library does.
- **Historical v1.9 release verification (2026-12-12):** full suite passed with
  **1,311 tests**; focused Downloads/Monitor/UI contract tests passed, and
  native v6 assets passed syntax and local HTTP smoke checks. The latest
  v1.10 development verification is recorded below.
- **v1.8 Fase 5 closure + Fase 9 Slice F (2026-12-12):** Fase 5 is formally **Done** — all Roxxy functions are native in v6, the `/roxxy` route is gone entirely (Slice G policy, now 404 instead of redirect), and no runtime renders `roxxy.html`. Slice F removed `templates/roxxy.html` and `views/roxxy-entry.js` (2,579 + 2,234 lines) after migrating every surviving contract to the live v6 surface: `RoxxyTemplateGenreTests`→`RoxxyCatalogParityTests` (gui-v6.js + roxxy-catalog.js), `RoxxyTemplateAnalysisTests`→`RoxxyAnalysisContractTests`, `RoxxyTemplateContractTests`→`RoxxyViewContractTests` (gui-v6.js + downloads-entry.js for local-cancel), `test_was_in_library_ui.py` badge checks now read the native controller, and the proxy-decode contract test no longer asserts the deleted standalone copies. Full suite: **1299 passed + 2 pre-existing RSS failures** (`test_discovery_indexers.py` SubsPlease size, `test_series_release_search.py` Nyaa seeders — reproduced at the pre-Slice-F baseline via git stash, not caused by this slice).
- **Historical v1.8 Fase 7 scope decision:** search/sync were deferred at the
  time; both were completed in v1.9 with safe backend contracts.
- **v1.8 Fase 6 closure + RSS parser fix (2026-12-12):** Discovery/adult/Indo acceptance audit passed (`286 passed`, `617 subtests`): provider diagnostics remain separate from Library state, PornDB remains a separate curated catalogue, and adult surfaces remain explicitly gated/isolated. Fixed the shared RSS helper so XML namespace-stripped tags (`infoHash`, `size`) match their namespaced contract (`nyaa:infoHash`, `subsplease:size`). The two previously failing RSS tests now pass; the focused Discovery/series release suite is `67 passed`.
- **v1.8 blank Home fix (2026-12-12):** Browser smoke found two undeclared Home carousel state variables (`heroCarouselDestroy` and `heroSlideIndex`) that stopped the ES module before bootstrap. Both are restored in `gui-v6.js`, regression assertions were added, and Playwright confirmed zero page errors, successful `/api/bootstrap`, and rendered Home results. Full suite remains **1301 passed / 964 subtests**.
- **v1.9 release gate (2026-12-12):** Manual browser QA passed at
  390/768/1280px, including empty Library, offline handling, adult gate,
  playback, and download flows. `APP_VERSION` is `v1.9`; Fase 10 is complete.
- **Post-v1.9 pending:** No release blocker or scheduled feature remains.
- **Post-v1.8 UI audit:** Corrected Library-state badge semantics. Katalog and Your Videos no longer show the tautological `IN LIBRARY` badge; Discovery and discovery-backed Home cards retain the three-state badge, while Home local/smart rails omit it. The Katalog category badge is no longer crowded out.
- **v1.9 preparation — Web Player progress:** Completed the first next-cycle slice. Normal watch-progress writes now use a 20-second throttle and ignore changes below 5 seconds; closing the player sends the final JSON snapshot through `navigator.sendBeacon()` with a normal POST fallback. Pause/ended saves remain immediate and closing no longer duplicates the final save.
- **v1.9 preparation — `v6-manual` extraction:** Completed the Adult Finder direct-availability extraction into `static/ui/views/finder-manual.js`. The module owns public indexer search results, cached/uncached/NZB grouping, retry state, and TorBox submission actions; the parent controller remains responsible for the adult gate and injected API/UI context.
- **Finder Manual Discovery tab:** Exposed the extracted checker as a dedicated **Finder Manual** tab immediately after **Smart Indo Finder**. The old nested panel was removed from Adults Media Finder; the standalone tab keeps the same adult gate and actions.
- **v1.9 preparation — Trakt search/sync:** Completed. Trakt now supports server-side title search for movies/serials and an explicit “Sync Library watched” action. Only watched local items with known TMDB IDs are submitted to Trakt History; tokens never reach the browser and no automatic sync was added.
- **Trakt cinema dashboard UI:** Refreshed the native v6 view with a stronger hero/status hierarchy, compact search layout, feed summary cards, and segmented feed navigation. Desktop and mobile smoke checks pass without page errors.
- **Adult Finder multi-site search:** Fixed the registry selector so multiple websites are sent as `sites=a,b` and merged server-side. Site selection without a keyword now explains that a title, scene code, or performer is required.
- **Trakt watched two-way sync:** Added an explicit `scope=two_way` operation.
  It pushes local watched items, pulls Trakt watched movies/episodes, and
  additively marks exact Library matches watched without clearing local state.
- **Latest v1.10 validation:** full suite passed with **1,457 tests / 1,203
  subtests**; focused Trakt, subtitle, provider, Roxxy, and UI contract tests
  passed, and active v6 assets passed syntax checks.
- **v1.10 Manual Finder provider coverage:** The adult direct-availability
  search now queries **1337x**, **BTDigg**, and **TorrentsCSV** for torrents and
  treats the configured **Prowlarr/Jackett** (Newznab/Torznab) endpoints as
  torrent sources. **NZBGeek** is wired as an adult NZB indexer using an opaque
  item id and a server-side download path, so its API key never reaches the
  browser and redirects are only followed inside `nzbgeek.info`. Latest full
  suite: **1,345 tests**.
- **v1.10 Manual Finder query broadening:** `adult_availability.query_variants`
  normalizes a query and retries once when the exact search finds nothing
  (separator-less JAV code, leading embedded code, tag-stripped core, or
  keyword set). Results carry `match_score`; payloads expose `matched_query`
  and `query_attempts`. Feed scope keeps the single exact query.
- **v1.10 Manual Finder UI guidance:** `finder-manual.js` now shows a match
  percentage per result, lists the keyword attempts when a search was
  broadened, and adds a collapsible keyword/indexer guide. Locked by
  `test_gui_v6_contract` assertions.
- **v1.10 Manual Finder reference:** `docs/TMH_MANUAL_FINDER.md` documents the
  endpoint surface, provider matrix, query variants, match scoring, security
  boundaries, response fields, and the P4 follow-up plan.
  `test_manual_finder_reference_stays_in_sync` keeps the key facts present.
- **v1.10 Prowlarr/Jackett connection test:** the Settings indexer panel now
  offers a **Tes koneksi** button per URL that probes the draft URL and API key
  together. The probe reports `xxx_categories` (6000-6099), `indexer_count`
  (Prowlarr) and `categories_count` (Newznab caps), so a working connection
  with no adult tracker is distinguishable from a broken key. NZBGeek gained a
  caps-based probe, and the panel includes a collapsible Prowlarr/Jackett XXX
  setup guide.
- **v1.10 Prowlarr scan fix:** `search_prowlarr` and `search_newznab` now scan
  the whole response and stop once enough usable rows are collected, instead of
  slicing the first 40 entries before filtering. Download-only torrent rows
  without an infohash used to fill that slice; a live `Dorm Party` search
  returned 176 Prowlarr releases and 0 adapter rows before the fix, 40 after.
  Configured indexers also use `_CONFIGURED_TIMEOUT = (5, 30)` because a cold
  Prowlarr fan-out (8–40 s) exceeded the shared 10 s read timeout under the
  parallel availability search, and provider `error` strings now appear in the
  availability payload.
- **v1.10 Manual Finder two-stage availability:** `/api/adult/availability/search`
  accepts `stage=local|configured|all` (default `all`), and both discovery
  modules gained the same `stage` switch, so public/direct indexers no longer
  wait for a slow Prowlarr/Jackett fan-out. The browser renders stage 1 first
  with a "Tahap 2 berjalan" note, then merges stage 2 into collapsible
  "Aplikasi Indexer" and "Prowlarr / Jackett" groups under Uncached; the
  quality order is unchanged (Cached → NZB → Uncached indexer → Uncached
  Prowlarr). The payload exposes `stage` and `stage2`
  (`configured`/`indexers`/`torrent`/`nzb`), stage 2 is skipped without a
  request when nothing is configured, and the stage is part of the result
  cache key. Full suite: **1,355 tests**.
- `static/ui/core/v6-domains.js` is migration source of truth; `native` and `bridges` lists must match entry-module behavior
- Content-derived asset cache buster: `?v={{ asset_version }}` hashes all JS/CSS under `static/ui` and `static/your-videos` at startup, so browser caches refresh after any front-end edit without bumping `APP_VERSION`
- Stable playback redirects: `/stream/id/<media_id>` (opaque, used in generated M3U files) and legacy `/stream/<unique_key>`; both resolve fresh TorBox `requestdl` links at playback time, never cache the 302, and reject non-http(s) targets
- Indo-site inline playback: `playbackKind` unwraps the percent-encoded `url` param of `/api/adult/indo-site/stream` before matching an extension, and each source card ships an explicit `is_hls` flag. Without both, a PornOne MP4 behind `?lang=en` was treated as `hls`/`unknown`, handed to hls.js, and downloaded in full without a `Range` request before failing.
- Streamed responses are never buffered by the metrics hook: `after_request` reads the `Content-Length` header instead of calling `calculate_content_length()`, which used to drain a proxy video generator into memory before the first byte was sent (TTFB ~1 s → 178 ms). Never reintroduce `calculate_content_length()` on an `/api/` response.
- Catalog totals come from server aggregates (`/api/bootstrap` `stats`), not the loaded page length; Library pages through the catalog with "Muat lebih banyak"
- Bootstrap compact payload and media detail loading
- Offline network handling and document-title task progress
- Downloads UX hardening: visible request/button spinners, per-endpoint timeouts, one safe read retry, descriptive timeout errors, complete status pills, and durable TorBox import-stage checklist (`metadata`, `cover`, `subtitle`, `auto_add`)
- TorBox auto-add uses an incremental fast path from the monitor's completed parent snapshot; monitor polling uses `mylist?id=...` with per-kind full-list fallback, while full paginated inventory reconciliation remains available through manual Sync Cloud and as an automatic fallback when the snapshot lacks file inventory
- Subtitle matching now normalizes release names, supports original/alternate title aliases, rejects unrelated provider candidates, and records structured failure reasons in subtitle events/API responses
- Comet ElfHosted integration audited against the current `/configure` + `/{b64config}/stream/...` API; requests now include a server-generated TorBox debrid config when the TorBox key is configured
- Download unification first phase is active: shared request envelope/validation plus aggregated `/api/downloads` status; legacy submission routes remain intact for rollback safety
- Source display standard is active across Discovery/Series/Adult/Roxxy; pre-import cards show safe public URLs and capability reasons, while TorBox direct stream links remain available only after import through the existing playback endpoint
- The standard now covers all Discovery tabs: mainstream Film/Series/Anime/Donghua, Film Kurasi, English Adult 18+, Discovery Feeds 18+, Adults Media Finder, and Smart Indo Finder. Channel-specific search, provider allowlists, metadata providers, and adult gate behavior remain unchanged.
- Retired duplicate preview routes

## Fase 11 — Post-UI hardening (Done, 2026-12-13)

The canonical plan and measured results live in
[`TMH_DEVELOPMENT_ROADMAP.md`](TMH_DEVELOPMENT_ROADMAP.md) §Fase 11; this is the
outcome only. All eleven work packages are **Done** and pushed:

- **11.1** Scroll integrity, modal-stack overflow restore, shared back-to-top.
- **11.2** Catalog pages drain while a Library filter is active.
- **11.3** One status vocabulary in `static/ui/core/status.js`.
- **11.4** In / Was / Not-in-Library stays consistent across Discovery.
- **11.5** Trakt sync is honest: exact episodes, `not_found` and skip counters.
- **11.6** Accessibility pass: skip link, live task chip, modal label/trap.
- **11.7** Shared page header and Settings split into eight fieldsets.
- **11.8** Poster `srcset` (185/342/500) with bounded proxy cache (−81% bytes).
- **11.9** 41 alpha tokens replace 157 repeated `rgba()` literals.
- **11.10** Honest indexer status (`auth_error`/`blocked`/`rate_limited`/…),
  quota and `Retry-After` parsing, and a named job registry with a bounded
  shutdown budget.
- **11.11** Subtitle track kinds (`full`/`sdh`/`forced`), provider state, and
  offline timing shift with byte-identical roundtrip.

Validation: full suite **1,457 passed / 1,203 subtests**, zero browser console
errors on the checked surfaces, and live checks for poster variants, provider
notices, job status, and subtitle shift. No work package remains planned or
blocked in Fase 11.

The 13 `docs/assets/TMH-*.png` screenshots are documentation assets and are
committed with the Fase 13 E1 slice.

## Fase 13 — Discovery contract end-to-end (E1–E5 done, 2026-12-14)

The plan lives in [`TMH_FASE13_PLAN.md`](TMH_FASE13_PLAN.md). E1–E5 are
complete:

- **E1** `static/ui/core/media-contract.js` exports `capabilitiesOf()` plus
  `canSendTorbox()/canSendWebdl()/canStream()/canDownloadLocal()`. The adult,
  finder, and Indo cards and both detail sheets read `item.capabilities`
  instead of comparing `webdl`/`source_kind`; rows from endpoints without
  `capabilities` fall back to the old `ok`/`conditional` rule. Catalogue cards
  keep only positive WebDL labels and the send button only for a supported
  host; "Website ini tidak didukung TorBox WebDL" lives only in
  `capabilityNote` on the source card.
- **E2** `/api/discover` annotates `library_state`/`in_library`/
  `library_count`/`library_match` through `adult_service.annotate_title_library`
  before caching (cache key `v2:`). `discoveryBadgeNode`/`discoveryStatusNode`
  and the "hide Library" filter prefer an annotated `in_library`/
  `was_in_library`; the local index remains the fallback for negatives.
- **E3** `static/ui/core/discovery/download.js` names only
  `submit: "/api/download/submit"`. Every builder writes an explicit `kind`
  (six kinds) and the server resolves category/gate from `source_key`. The GUI,
  both Roxxy WebDL forms, the Manual Finder send action, and the Series
  "+ TorBox" buttons use the shared builders; old routes remain shims and no
  client file contains an old download-endpoint literal.
- **E4** the poster proxy counts `hits`/`fetches`/`errors` (global and per
  host) in memory, and `GET /api/discovery/cover/health` exposes those plus
  Library buckets from `media_items.poster_status` and at most 20 `missing`
  rows. The Settings panel is read-only apart from the existing
  `POST /api/media/<id>/poster/retry`. No new table or write path.
- **E5** `discovery_catalog.py` dropped its unused `CAPABILITY_KEYS`/
  `_WEBDL_SENDABLE` copies and `gui-v6.js` dropped the `posterAttrs()` alias in
  favour of `coverAttrs()`. `roxxyCategoryForSource()` stays because it feeds
  the Roxxy WebDL `category`.

QA recurrence fix (same cycle): the page scroll bar could disappear because
GUI v6 modals and the Your Videos drawer each wrote `body.style.overflow`. The
drawer captured the page's current overflow; opening a second detail while the
first drawer was open captured the already-`hidden` value and restored it on
close. `static/ui/core/scroll-lock.js` now owns the lock through a reference
count, loaded before both controllers, and is pinned by three contract tests.

Validation for this slice: full suite **1,590 tests** OK
(`python -m unittest discover -s tests`), `node --check` clean, and a test-client
smoke of `/`, `/gui-v6`, `/api/discovery/cover/health`, and the module assets.

## Git state

`v1.5`, `v1.5.1`, `v1.6`, `v1.7`, `v1.8`, and `v1.9` are released.
`main` includes the unreleased v1.10 work — Trakt two-way sync, the Manual
Finder slices, and Fase 11 post-UI hardening (`dff4518`) — and is pushed to
`origin` (remote: `https://github.com/rarafashions/TorBoxMediaHub.git`). The
v1.9 GitHub Release is published. Verify `git status` rather than relying on
this historical note.

One versioning rule from now on: the git tag must equal `APP_VERSION` in `app.py`. Bump `APP_VERSION` in the same commit that finalizes a release, then tag that commit. The old `v1.xDT` / `v1.12.9` sync labels belong to commit messages only, never to `APP_VERSION` again.

Release commit history (staged by module, never mixed):

- `78e4d04` `core: schema init, health endpoint, API error contract, asset cache hash, curated blueprint`
- `a3741f3` `media: stable /stream/id playback redirects, no-store caches, streamed response metrics`
- `270a72c` `curated: Film Kurasi feeds with incremental Porn DB crawl`
- `c80cf4a` `ui: GUI v6 native entry modules, Film Kurasi chips, content-derived cache buster`
- `c81b352` `tests: regression suite (1225 tests) with offline provider mocks`
- `b32fca7` `Finalizing Movies Discovery` — tagged `v1.5`

## Verification

- Run targeted tests after each module commit.
- Run full test suite before tagging.
- Latest full-suite result: `PYTHONPATH=tests; python -m unittest discover -s tests` —
  **1,639 tests OK** (Fase 13 E1-E5 + scroll lock + egress probe + pack series + curation, resumable sync + sync audit report, startup safety, 2026-12-14).
- CI (`.github/workflows/ci.yml`) runs the same suite on every push to `main` and every pull request (ubuntu + windows); a red CI run blocks a release.
- Keep rollback points at every module commit.
