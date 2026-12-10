# Changelog

All notable changes to TorBox Media Hub. Format follows [Keep a Changelog](https://keepachangelog.com/); versions follow the git tags and `APP_VERSION` in `app.py`.

## [Unreleased]

Development after the `v1.6` release is reserved for `v1.7`.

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
