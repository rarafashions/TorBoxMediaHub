# Development Status

## Current version

- Code version: `v1.12.9`
- Default UI: GUI v6 at `/`
- GUI v6 alias: `/gui-v6`
- Retired UI aliases: `/v2`, `/gui-preview`, `/gui-preview-2`, `/gui-v5` redirect to `/`
- Legacy UI: `/legacy`, retained temporarily for compatibility

## Recent work

- GUI v6 shared UI modules and modal stack
- Bootstrap compact payload and media detail loading
- Offline network handling and document-title task progress
- Retired duplicate preview routes

## Git state

Work from v1.4 through v1.12 remains in working tree. Split commits by module before release. Do not mix UI, API, database, and documentation changes.

Suggested short commit messages:

- `core: sync v1.4-v1.6`
- `media: sync v1.7-v1.9`
- `ui: sync v1.10-v1.12`
- `docs: sync v1.12.9`

Create release tag after verification:

```text
git tag v1.12.9
```

## Verification

- Run targeted tests after each module commit.
- Run full test suite before tagging.
- Keep rollback points at every module commit.
