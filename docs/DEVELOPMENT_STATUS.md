# Development Status

## Current version

- Release version: `v1.6` (matches `APP_VERSION` in `app.py` and the git tag)
- Previous release: `v1.5` (tag on commit `b32fca7`)
- Default UI: GUI v6 at `/`
- GUI v6 alias: `/gui-v6`
- Retired UI aliases: `/v2`, `/gui-preview`, `/gui-preview-2`, `/gui-v5` redirect to `/`
- Legacy UI: `/legacy`, compatibility redirect to GUI v6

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
- Bridge modules remain for Discovery, Home, and Library; Roxxy's active surface is native in `gui-v6.js` and no longer embeds the standalone page
- **UI foundation contract:** `docs/TMH_UI_CONTRACT.md` is now the active design/UX boundary. GUI v6 is the only development shell; retired v2-v5/legacy and standalone Roxxy pages receive compatibility or security fixes only. The active home no longer contains a duplicate catalogue browser, and standalone `/roxxy` redirects to GUI v6.
- **Development roadmap:** `docs/TMH_DEVELOPMENT_ROADMAP.md` defines the phased migration from UI foundation through Roxxy parity, Your Videos, Trakt, legacy removal, and release QA.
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

## Git state

`v1.5`, `v1.5.1`, and `v1.6` are released and `main` plus the release tags are pushed to `origin` (remote: `https://github.com/rarafashions/TorBoxMediaHub.git`). Subsequent work is recorded under `Unreleased` in `docs/CHANGELOG.md` for `v1.7`. Verify `git status` rather than relying on this historical release note.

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
