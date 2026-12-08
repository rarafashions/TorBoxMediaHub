# Handoff

## Version

Code current at `v1.12.9`. Work remains uncommitted in working tree and must be committed in staged module groups.

## Current UI

GUI v6 serves `/`. `/gui-v6` remains alias. Retired preview routes redirect to `/`. `/legacy` remains temporary compatibility surface.

## Completed

- Compact `/api/bootstrap` list payload with detail fetch through `/api/media/<media_id>`.
- Modal stack in GUI v6; Escape closes top modal first.
- Task progress and API busy state in browser title.
- Offline detection and clear network errors.

## Commit plan

Use short messages and separate module history:

1. `core: sync v1.4-v1.6`
2. `media: sync v1.7-v1.9`
3. `ui: sync v1.10-v1.12`
4. `docs: sync v1.12.9`

Run tests before each commit. Create `v1.12.9` tag only after full suite passes. User owns commit and push unless explicitly requested.

## Known test note

Fresh temporary DB tests may fail when fixtures do not initialize `settings`; classify those failures separately from UI changes.
