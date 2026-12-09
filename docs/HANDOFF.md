# Handoff

> Baca **`docs/AI_INSTRUCTIONS.md`** lebih dulu — aturan kerja anti-regresi, hemat token, dan peta modul. Dokumen ini melengkapi instruksi tersebut dengan status serah-terima.

## Version

Code current at `v1.5.1` (matches `APP_VERSION` and the `v1.5.1` release tag). The working tree is clean and both `main` and the release tags are pushed. New work is recorded in `docs/CHANGELOG.md` under `Unreleased` as you go; move the block under a version heading only when tagging.

## Current UI

GUI v6 serves `/`. `/gui-v6` remains alias. Retired preview routes redirect to `/`. `/legacy` remains temporary compatibility surface.

## Completed

- Compact `/api/bootstrap` list payload with detail fetch through `/api/media/<media_id>`.
- Modal stack in GUI v6; Escape closes top modal first.
- Task progress and API busy state in browser title.
- Offline detection and clear network errors.
- V6 domain registry and native/bridge migration contract in `static/ui/core/v6-domains.js`.

## GUI v6 extraction status

Native entry modules: downloads, intelligence, playlists, series, settings, stats, Trakt.

Bridge entry modules: Discovery, Home, Library, Roxxy. These preserve parity by delegating to legacy controller helpers. Do not mark bridge module native until helper ownership moves out of `gui-v6.js`.

## Release history

`v1.5` was committed in staged module groups and tagged; `v1.5.1` follows with the crawl rate limit and documentation realignment. For future releases use the same shape:

1. one commit per module (`core`, `media`, `curated`, `ui`, `tests`, `docs`)
2. `APP_VERSION` bumped in the release commit
3. full suite green before `git tag -a vX.Y.Z`

User owns commit and push unless explicitly requested.

## Known test note

Fresh temporary DB tests may fail when fixtures do not initialize `settings`; classify those failures separately from UI changes.
