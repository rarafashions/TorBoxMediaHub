# Development Status

## Current version

- Release version: `v1.5.1` (matches `APP_VERSION` in `app.py` and the git tag)
- Previous release: `v1.5` (tag on commit `b32fca7`)
- Default UI: GUI v6 at `/`
- GUI v6 alias: `/gui-v6`
- Retired UI aliases: `/v2`, `/gui-preview`, `/gui-preview-2`, `/gui-v5` redirect to `/`
- Legacy UI: `/legacy`, retained temporarily for compatibility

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
- Bridge modules remain for Discovery, Home, Library, and Roxxy; these still delegate rendering to `gui-v6.js`
- `static/ui/core/v6-domains.js` is migration source of truth; `native` and `bridges` lists must match entry-module behavior
- Content-derived asset cache buster: `?v={{ asset_version }}` hashes all JS/CSS under `static/ui` and `static/your-videos` at startup, so browser caches refresh after any front-end edit without bumping `APP_VERSION`
- Stable playback redirects: `/stream/id/<media_id>` (opaque, used in generated M3U files) and legacy `/stream/<unique_key>`; both resolve fresh TorBox `requestdl` links at playback time, never cache the 302, and reject non-http(s) targets
- Indo-site inline playback: `playbackKind` unwraps the percent-encoded `url` param of `/api/adult/indo-site/stream` before matching an extension, and each source card ships an explicit `is_hls` flag. Without both, a PornOne MP4 behind `?lang=en` was treated as `hls`/`unknown`, handed to hls.js, and downloaded in full without a `Range` request before failing.
- Streamed responses are never buffered by the metrics hook: `after_request` reads the `Content-Length` header instead of calling `calculate_content_length()`, which used to drain a proxy video generator into memory before the first byte was sent (TTFB ~1 s → 178 ms). Never reintroduce `calculate_content_length()` on an `/api/` response.
- Catalog totals come from server aggregates (`/api/bootstrap` `stats`), not the loaded page length; Library pages through the catalog with "Muat lebih banyak"
- Bootstrap compact payload and media detail loading
- Offline network handling and document-title task progress
- Retired duplicate preview routes

## Git state

`v1.5` and `v1.5.1` are released: the working tree is clean and `main` plus both tags are pushed to `origin` (remote: `https://github.com/rarafashions/TorBoxMediaHub.git`). New work starts on top of `v1.5.1` and is recorded under `Unreleased` in `docs/CHANGELOG.md` until the next tag.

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
- CI (`.github/workflows/ci.yml`) runs the same suite on every push to `main` and every pull request (ubuntu + windows); a red CI run blocks a release.
- Keep rollback points at every module commit.
