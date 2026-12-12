# TMH UI and Runtime Inventory

Status: **active baseline**  
Last reviewed: 2026-12-10  
Related documents:

- [`TMH_UI_CONTRACT.md`](TMH_UI_CONTRACT.md)
- [`TMH_DEVELOPMENT_ROADMAP.md`](TMH_DEVELOPMENT_ROADMAP.md)

This inventory is the working baseline for the v6 migration. The source code,
route registration, and tests remain authoritative when this document differs.

## Active application shell

| Surface | Runtime entry | Status | Notes |
| --- | --- | --- | --- |
| Root application | `templates/home_v6.html` | Active | Sole page shell for `/` |
| Controller fallback | `static/ui/gui-v6.js` | Active | Shared state, API, modal, task, playback, and remaining renderers |
| Native entry | `static/ui/gui-v6-entry.js` | Active | Loads the v6 fallback controller and migration registry |
| Your Videos | `static/your-videos/your-videos.js` | Active | Separate premium catalogue controller mounted by v6 |
| Shared UI | `static/ui/components/` and `static/ui/core/` | Active | Contract primitives and domain helpers |

## v6 view ownership

| View | Route state | Entry module | Current ownership | Next boundary |
| --- | --- | --- | --- | --- |
| Home | `home` | `views/home-entry.js` | v6 entry boundary; controller domain renderer | Move hero/rails into Home module after parity fixtures |
| Katalog/Library | `library` | `views/library-entry.js` | Native entry + `views/library-grid.js` (cards, grid, pagination) | Move bulk selection bar and subtitle audit panel out of controller |
| Your Videos | `yourvideos` | `static/your-videos/` | Separate module | Align detail drawer and operation contract |
| Discovery | `discover` | `views/discover-entry.js` | Controller renderer (inline in `gui-v6.js`) | None planned; only the `v6-manual` direct-availability checker is a deferred extraction candidate |
| Series | `series` | `views/series-entry.js` | Native entry | Verify shared card/source/detail parity |
| Trakt | `trakt` | `views/trakt-entry.js` | Native entry | Complete product sections from Trakt design document |
| Roxxy | `roxxy` | `views/roxxy-native-entry.js` | Controller/native parity | Complete legacy feature parity, then remove old shell |
| Playlists | `playlists` | `views/playlists-entry.js` | Native entry | Verify destructive action and empty/error states |
| Downloads | `downloads` | `views/downloads-entry.js` | Native entry | Finish stage, cancellation, and retry consistency |
| Intelligence | `intelligence` | `views/intelligence-entry.js` | Native entry | Use shared dashboard and report components |
| Stats | `stats` | `views/stats-entry.js` | Native entry | Align compact metrics and responsive layout |
| Settings | `settings` | `views/settings-entry.js` | Native entry | Remove remaining legacy visual vocabulary |

The authoritative migration list is
`static/ui/core/v6-domains.js`. A view may be listed as native while still
using controller helpers during extraction; this is intentional until its
helper ownership is moved.

## Shared component inventory

| Component | File | Current role | Gap |
| --- | --- | --- | --- |
| Library state | `components/library-status.js` | `IN/WAS/NOT IN LIBRARY` vocabulary | Add contract tests for all payload variants |
| Source display | `components/source-display.js` | Source normalization, grouping, capability notes | Add direct rendering fixture coverage |
| Legacy card helper | `components/card.js` | v2-style cards and rails | Separate v6 card contract from preview-specific branches |
| Controls | `components/controls.js` | v2-style chips/selects/fields | Add v6 semantic button/filter primitives |
| Toast/progress/skeleton | `core/v6-ui.js` | Shared feedback primitives | Add focus and live-region behavior tests |
| DOM helper | `core/dom.js` | Safe element construction | Keep all server/user text on `textContent` paths |
| API helper | `gui-v6.js` | Timeout, retry, cancellation, busy state | Extract into a shared v6 API module |

## Backend and data boundaries

| Domain | Main modules | Contract boundary |
| --- | --- | --- |
| Main Library | `database_manager.py`, `routes_media.py`, `app.py` | `media_items` and tombstone/library matching |
| Downloads | `download_service.py`, `routes_downloads.py` | Normalized source and operation state |
| Roxxy | `roxxy_module.py`, `roxxy_download_engine.py` | Manifest, streams, local queue, D1/D2/D3 |
| Discovery | `routes_discovery.py`, `discovery_indexers.py` | Mainstream provider and source search |
| Curated catalogue | `movie_feeds.py`, `routes_curated.py` | External catalogue payloads with safe Library hints |
| Adult catalogue | `adult_feeds.py`, `adult_service.py`, `routes_adult.py` | Adult gate and provider-specific restrictions |
| PornDB | Curated/adult catalogue services | Separate database/provider; never merge into `media_items` |
| Trakt | `static/ui/views/trakt-entry.js` and Trakt routes | Trakt account/feed/sync data |

## Legacy and compatibility inventory

| Asset/route | Runtime state | Removal condition |
| --- | --- | --- |
| `/v2` | Redirect compatibility | No supported bookmark requirement, or permanent redirect policy approved |
| `/gui-preview` | Redirect compatibility | Same as above |
| `/gui-preview-2` | Redirect compatibility | Same as above |
| `/gui-v5` | Redirect compatibility | Same as above |
| `/legacy` | Redirect compatibility | Same as above |
| `/roxxy` | Redirect compatibility | Native v6 parity and test migration complete |
| `templates/home_v2.html` | Retired artifact | No test or production dependency |
| `templates/home_v3.html` | Retired artifact | No test or production dependency |
| `templates/home_v4.html` | Retired artifact | No test or production dependency |
| `templates/home_v5.html` | Retired artifact | No test or production dependency |
| `templates/index.html` | Retired artifact | No test or production dependency |
| `templates/roxxy.html` | Retired artifact | Roxxy parity and legacy test migration complete |

No new feature may be implemented in these assets.

## First implementation backlog

The next work items are deliberately small and testable:

1. ~~Complete the v6 shared API extraction by moving the controller's request
   execution and busy/cancellation callbacks behind the policy module.~~ Done.
2. ~~Extend the v6 semantic button/action helper to all migrated views.~~ Done
   for the current native view actions.
3. ~~Add contract fixtures for Library state, source grouping, operation status,
   and normalized media payloads.~~ Done.
4. Home and Library now render through explicit native entry boundaries. The
   Explore Hub and Library Filter Bar are extracted to
   `views/home-library-components.js`. Home rails (smart, regular, and TMDb
   Top 10) are extracted to `views/home-rails.js` and the Hero carousel to
   `views/home-hero.js`. Library cards, grid, pagination, and view assembly are
   now extracted to `views/library-grid.js` (re-exported by
   `views/library-entry.js`); the remaining Fase 3 Library slice is moving
   bulk selection and subtitle audit helpers out of the controller.
5. Audit Your Videos detail actions against the same async/action contract.
6. Update this inventory and the migration registry after each extraction.

## Baseline verification

Before starting a new work item:

```powershell
python -m unittest discover -s tests -p "test_*.py"
node --check static/ui/gui-v6.js
git diff --check
```

Every completed item must add or update a focused regression test and must not
change database semantics without the SQLite backup/migration procedure.
