# Development Status

## Current version

- Release version: `v1.5` (matches `APP_VERSION` in `app.py` and the git tag)
- Previous release: `v1.4` (tag on commit `cc49f91`)
- Default UI: GUI v6 at `/`
- GUI v6 alias: `/gui-v6`
- Retired UI aliases: `/v2`, `/gui-preview`, `/gui-preview-2`, `/gui-v5` redirect to `/`
- Legacy UI: `/legacy`, retained temporarily for compatibility

## v1.5 stability work

- Schema initialization on application startup
- SQLite bounded retry for transient lock errors
- `/api/health` database and dependency checks
- Global JSON error contract for `/api/*`
- API contract regression tests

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

All work is uncommitted in the working tree on top of `v1.4`. Split commits by module before release. Do not mix UI, API, database, and documentation changes.

One versioning rule from now on: the git tag must equal `APP_VERSION` in `app.py`. Bump `APP_VERSION` in the same commit that finalizes a release, then tag that commit. The old `v1.xDT` / `v1.12.9` sync labels belong to commit messages only, never to `APP_VERSION` again.

Suggested short commit messages:

- `core: sync v1.4-v1.6`
- `media: sync v1.7-v1.9`
- `ui: sync v1.10-v1.12`
- `docs: sync v1.5`

Create release tag after verification:

```text
git tag -a v1.5 -m "v1.5 release"
```

## Verification

- Run targeted tests after each module commit.
- Run full test suite before tagging.
- Keep rollback points at every module commit.
