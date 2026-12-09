# Handoff

> Baca **`docs/AI_INSTRUCTIONS.md`** lebih dulu — aturan kerja anti-regresi, hemat token, dan peta modul. Dokumen ini melengkapi instruksi tersebut dengan status serah-terima.

## Version

Code current at `v1.5` (matches `APP_VERSION` and the `v1.5` release tag). Work remains uncommitted in working tree and must be committed in staged module groups. Record every change in `docs/CHANGELOG.md` under `Unreleased` as you work; move the block under a version heading only when tagging.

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

## Commit plan

Use short messages and separate module history:

1. `core: sync v1.4-v1.6`
2. `media: sync v1.7-v1.9`
3. `ui: sync v1.10-v1.12`
4. `docs: sync v1.5`

Run tests before each commit. Create the `v1.5` annotated tag only after full suite passes, and keep `APP_VERSION` in `app.py` equal to the tag name. User owns commit and push unless explicitly requested.

## Known test note

Fresh temporary DB tests may fail when fixtures do not initialize `settings`; classify those failures separately from UI changes.
