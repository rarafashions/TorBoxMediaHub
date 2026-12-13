# TMH Development Roadmap

Status: **v1.9 released**
Owner: TorBox Media Hub  
Related contract: [`TMH_UI_CONTRACT.md`](TMH_UI_CONTRACT.md)

Dokumen ini adalah rencana pengembangan utama setelah konsolidasi GUI v6.
GUI v6 menjadi satu-satunya shell aplikasi aktif. Versi v2-v5, template
legacy, dan standalone Roxxy sudah dihapus; tidak ada legacy shell yang menerima
fitur baru.

## Tujuan akhir

- Satu shell aplikasi: GUI v6.
- Satu vocabulary UI untuk card, source, badge, status, loading, error, dan
  cancellation.
- Satu kontrak payload media lintas katalog.
- Roxxy tersedia penuh secara native di v6.
- Your Videos menjadi katalog home-theater premium yang command-light.
- Trakt TV mengikuti desain dashboard sinematik tanpa membuat design system
  terpisah.
- PornDB tetap menjadi provider/catalogue terpisah dan tidak digabungkan ke
  `media_items`.
- Legacy surface dapat dihapus setelah parity dan regression coverage selesai.

## Status vocabulary

Setiap fase menggunakan status berikut:

- **Planned** — belum dimulai.
- **Active** — sedang dikerjakan.
- **Blocked** — menunggu dependency atau keputusan.
- **Done** — implementasi, test, dan dokumentasi selesai.

Status checkpoint 2026-12-13 (v1.9 + v1.10 development):

| Fase | Status |
| --- | --- |
| 0. Baseline dan inventory | Done |
| 1. UI/data foundation | Done |
| 2. Shell dan responsive layout | Done |
| 3. Home dan Katalog | Done |
| 4. Your Videos | Done |
| 5. Roxxy parity | Done |
| 6. Discovery/adult/Indo | Done |
| 7. Trakt TV | Done |
| 8. Async operations | Done |
| 9. Penghapusan legacy | Done |
| 10. Release quality gate | Done |

## Current execution checkpoint

The v1.9 release is complete (`APP_VERSION=v1.9`, tag `v1.9`). Fase 0–10 are
complete at the implementation, contract, QA, and release level:

1. maintain `docs/TMH_UI_INVENTORY.md` as the source map for active v6 views,
   shared components, backend boundaries, and legacy removal conditions;
2. extract API/request behavior from the controller into shared v6 modules;
3. add contract fixtures before changing individual view renderers;
4. extract Home and Library incrementally, preserving existing behavior;
5. review Your Videos against the resulting action and detail contracts.

### Post-v1.9 development

No mandatory post-v1.9 candidate remains. The completed follow-up slices are
tracked below as unreleased v1.10 development history:

1. ~~Optimize Web Player watch-progress writes (longer throttle, final
   `sendBeacon`, or minimum-delta suppression).~~ Done in the current v1.9
   preparation slice: 20-second throttle, 5-second minimum delta, and
   `sendBeacon` on modal close.
2. ~~Extract the Adult Finder `v6-manual` direct-availability checker into a
   dedicated native module, only if maintenance benefit justifies the boundary.~~
   Done: `static/ui/views/finder-manual.js` now owns the search, availability
   groups, cache/NZB/torrent actions, and TorBox submission flow; `gui-v6.js`
   retains only an explicit context bridge.
   The feature is exposed as the dedicated Discovery Hub **Finder Manual** tab,
   immediately after **Smart Indo Finder**, rather than remaining nested inside
   Adults Media Finder.
3. ~~Add Trakt search/sync only after safe backend endpoints and an explicit
   operation contract are available.~~ Done: `/api/trakt/search` is a
   token-safe read-only title search, and `/api/trakt/sync` explicitly sends
    watched local Library items with known TMDB IDs to Trakt History. The
    follow-up `scope=two_way` operation also pulls exact watched movie/episode
    matches and additively marks local Library rows watched.
4. ~~Strengthen the Manual Finder direct-availability check from the provider
   and query side.~~ Done: added 1337x, BTDigg, and TorrentsCSV torrent
   providers plus configured Prowlarr/Newznab torrent queries, wired NZBGeek as
   a first-class adult NZB indexer, and normalized/broadened the query with
   `match_score`, `matched_query`, and `query_attempts` surfaced to the UI.
   Reference: [`TMH_MANUAL_FINDER.md`](TMH_MANUAL_FINDER.md).
5. ~~Add Prowlarr/Jackett XXX setup guidance and an indexer connection test.~~
   Done: Settings has a per-URL **Tes koneksi** button that reports
   `xxx_categories` (6000–6099), `indexer_count` (Prowlarr) and
   `categories_count` (Newznab caps), plus a collapsible Prowlarr/Jackett XXX
   guide. NZBGeek gained a caps probe.
6. ~~Split the Manual Finder search into a fast public stage and a slow
   Prowlarr/Jackett stage.~~ Done: `/api/adult/availability/search` accepts
   `stage=local|configured|all`; the UI renders public/direct indexer results
   first with a "Tahap 2 berjalan" note, then merges Prowlarr/Jackett rows into
   collapsible **Aplikasi Indexer** and **Prowlarr / Jackett** groups. Stage is
   part of both discovery caches and the availability result cache, and stage 2
   is skipped without a request when nothing is configured.

Items 1–6 are complete. Home and Library now have explicit native entry
boundaries, their shared helpers and rails are extracted, and the Library
selection/audit actions are covered by the native boundary. The UI audit removes
redundant Library-state badges from Katalog and Your Videos while retaining
discovery-backed states. Downloads polling stops when no work remains and skips
redundant renders for unchanged snapshots. The latest full verification passed
with **1,355 tests**.

Fase 4 is complete at the implementation/contract level: filter requests
cancel stale fetches, navigation cancels pending work, watched plus bulk
actions use the shared async-action lifecycle, and retry mount, Sync/Scan,
focus return, and bulk playlist creation are covered.
Responsive verification and manual action parity are documented in
`docs/TMH_YOUR_VIDEOS_PARITY.md`, covering 390px, 768px, and 1280px.

Fase 5 acceptance is met for the active runtime: `/roxxy` is committed to the
Fase 9 policy and the route is now removed entirely (404), there is no active
iframe/legacy Roxxy shell, native catalog/metadata/player/WebDL/cache/queue/
D1-D2-D3 behavior is covered, and manual browser smoke confirmed the
stream/status request boundary. The former compatibility/test assets
`templates/roxxy.html` and `roxxy-entry.js` were removed in the Fase 9
migration (Slice F) after all their tests moved to the live v6 contract.

Fase 6's initial source/capability and operation-lifecycle slice is complete.
Fase 6 is scoped to shared-contract parity across the Discovery channels; there
is no plan to extract the whole inline Discover view. The `v6-manual`
direct-availability checker has been extracted into its dedicated native module.
Fase 7 is complete, including the server-side title search and explicit watched
history sync endpoints.
Fase 8 is complete at the implementation/contract level: every live manual
`btn.disabled` async toggle was migrated to the shared `runAsyncAction()`
lifecycle, and the background-operation audit gives every live loader and poller
either real `AbortController` cancellation on navigation or an identity token
guard plus `pending` coalescing. The shared v6 API client classifies
cancellation separately from offline, timeout, network, and HTTP failures and
never retries an explicitly cancelled request. The shared async-action helper
exposes `queued/running/completed/failed/cancelled` on `data-operation-state`,
and provider GET requests use the endpoint-specific timeout table instead of an
unbounded default; callers may still explicitly request `timeout: 0`.
The latest v1.10 development verification passed with **1,355 full-suite tests**.
Playwright smoke also confirmed the active native surfaces
render without page errors.

No legacy asset is removed until its inventory entry has no production/test
dependency and its replacement has parity coverage.

## Fase 0 — Baseline dan inventory

### Scope

- Inventaris route Flask, template, asset, API, worker, dan tabel database.
- Tandai view sebagai native v6, bridge, legacy, atau kandidat penghapusan.
- Petakan seluruh dependency Roxxy:
  `roxxy_module.py`, `roxxy_download_engine.py`, dan modul view Roxxy v6.
- Perbarui route inventory, architecture map, dan database reference setiap
  kali boundary berubah.

### Acceptance criteria

- Tidak ada route aktif yang tidak tercatat.
- Semua template lama memiliki alasan keberadaan yang terdokumentasi.
- Setiap kandidat penghapusan memiliki regression test atau migration note.

## Fase 1 — UI dan data foundation

### Scope

Bangun dan gunakan komponen bersama untuk:

- button: primary, secondary, success, warning, danger, cancel;
- badge: Library, watch, cache/source, operation;
- media card dan source card;
- loading, skeleton, empty state, error, retry;
- modal/drawer dengan focus management;
- `AbortController`, cancellation, timeout, dan `aria-busy`.

Payload media bersama harus mencakup:

```text
identity
title
media_type
category
poster/backdrop
metadata
library_state
watch_state
source_summary
capabilities
operation_state
```

### Acceptance criteria

- Library state selalu memakai `IN LIBRARY`, `WAS IN LIBRARY`, atau
  `NOT IN LIBRARY`.
- `in_library` mengalahkan `was_in_library`.
- Source ordering konsisten: Direct Link, playback, cached/uncached torrent,
  NZB, yt-dlp/aria2c.
- PornDB tidak menulis atau bergabung ke `media_items`.

## Fase 2 — Shell dan responsive layout

### Scope

- Standarkan header, navigation, page heading, section heading, grid, modal,
  drawer, footer, dan toast.
- Terapkan token spacing, typography, color, border, elevation, dan motion.
- Audit layout pada 390px, 768px, 1024px, dan 1280px.
- Hapus search field, dropdown, padding, dan teks penjelasan yang berlebihan.

### Acceptance criteria

- Semua view memiliki hierarchy visual yang sama.
- Focus keyboard terlihat.
- Touch target utama minimal 44px.
- Tidak ada status yang hanya dibedakan dengan warna.

## Fase 3 — Home dan Katalog

Status: **Done** (implementation/contract level).

### Home

Home hanya menampilkan:

1. Hero atau continue watching.
2. Smart rails.
3. Recently added.
4. Highest rated.
5. Compact category hub.
6. Discovery highlights.

Home tidak menjadi duplikasi penuh Katalog.

### Katalog/Library

Katalog menjadi tempat untuk:

- search;
- category;
- source;
- subtitle;
- watched state;
- Library state;
- sorting;
- bulk action;
- detail drawer.

### Acceptance criteria

- Tidak ada Browse Katalog duplikat di Home.
- Kartu Home dan Katalog menggunakan shared card/status contract.
- Loading, empty, error, retry, dan cancellation konsisten.

## Fase 4 — Your Videos premium experience

### Scope

- Artwork-first poster grid.
- Compact search dan filter.
- Tidak ada command toolbar pada kartu.
- Playback, playlist, edit, delete, dan metadata lengkap berada di detail
  drawer.
- Hover/focus reveal tetap dapat digunakan dengan keyboard.

### Acceptance criteria

- Your Videos terasa seperti katalog home-theater, bukan admin panel.
- Filter utama mencakup search, category, watched, source, subtitle, dan
  advanced filter seperlunya.
- Semua operasi memiliki loading, error, retry, dan cancel.
- Layout nyaman pada mobile, tablet, dan desktop.

## Fase 5 — Roxxy parity dan migrasi native

Status: **Done** (2026-12-12). Semua fungsi Roxxy tersedia di v6 native
(`roxxy-native-entry.js` + inline `renderRoxxy` di `gui-v6.js`); sebagai ganti
compatibility redirect (kriteria lama), route `/roxxy` dihapus total di
Fase 9 Slice G dan kini 404, sejalan dengan kebijakan penghapusan Fase 9.
Template `templates/roxxy.html` dan modul `views/roxxy-entry.js` dihapus di
Fase 9 Slice F setelah seluruh test dimigrasi ke v6.

### Scope

Verifikasi dan selesaikan parity untuk:

- manifest dan katalog;
- search, filter, sorting;
- metadata dan episode;
- stream/source;
- player;
- WebDL dan TorBox cache;
- local queue;
- cancel/retry;
- D1, D2, dan D3 registration.

The first v1.7 slice extracts pure Roxxy manifest/catalog helpers into
`static/ui/views/roxxy-catalog.js`; the active v6 controller now uses that
contract for manifest normalization, catalog keys, search capability, required
genres, file-size parsing, and sorting.
The follow-up slice extracted pure metadata and stream-shape helpers into
`static/ui/views/roxxy-playback.js`; player orchestration remains in the
controller.
The source/stream slice now also applies the shared async-action lifecycle to
Roxxy WebDL submission and stream retry actions, with visible busy and error
states.
The local queue slice now applies the same lifecycle to cancel, retry, and
history-clear actions, while Library queue rows expose the D1/D2/D3 stage
checklist when supplied by the server.
The native v6 router now dispatches Roxxy through
`views/roxxy-native-entry.js`; the former `roxxy-entry.js` compatibility
module was removed in Fase 9 Slice F.
Roxxy detail requests now keep per-modal `AbortController` instances and abort
metadata, TorBox status, and stream requests when the detail closes.
The remaining Roxxy WebDL submission and manifest-save actions now use the
shared async-action lifecycle as well, including busy and error cleanup.

Fase 6 initial slice now applies the same operation contract to English Adult
and Indo detail WebDL actions, while preserving their existing adult gate,
provider rules, and endpoints.
Adult feed source cards now use the same lifecycle for cached/uncached
Torrent, NZB, and direct WebDL submissions.
Smart Indo Finder paste actions now use the same lifecycle for link inspection,
WebDL submission, and local MP4 download.
English Adult NZB submission and alternate torrent search now use the same
busy/error cleanup contract, including premium-indexer guidance.
Adult stream cards now use the same lifecycle for TorBox cached/uncached
submission and local yt-dlp/aria2c download.
Adult manual-link inspection and download-status refresh now use the same
busy/error lifecycle as the submission actions.
Adult and Indo catalogue-card WebDL actions now use the same lifecycle while
retaining their provider-specific endpoint mapping and Library badges.
Adult discovery cache reads now reject invalid/non-positive monotonic
timestamps, keeping expired catalogue entries out of detail lookups.

Fase 7 initial slice now gives Trakt feed and liked-list failures an explicit
retry action with shared busy/error cleanup; connected, disconnected, and OAuth
flows remain unchanged.
Trakt feed and liked-list requests now cancel when switching tabs/lists or
leaving the Trakt view, preventing stale network work from updating the shell.
Trakt connection-status requests now share the same cancellation boundary,
including repeated refreshes and navigation away from the view.
The current Trakt backend contract exposes status, OAuth, feeds, and liked-list
items only; search and sync remain queued until corresponding safe endpoints
are specified.

### Aturan backend

- `media_items.unique_key` tetap menjadi idempotency key.
- JAV duplicate gate D2 tidak boleh dilewati.
- Manual metadata locks tetap bertahan.
- D3 tetap menggunakan `metadata_source='roxxy'`.
- Tidak ada perubahan schema tanpa backup, migration, dan test.

### Acceptance criteria

- ~~`/roxxy` hanya compatibility redirect ke v6~~ — direvisi: route `/roxxy`
  dihapus total (Fase 9 Slice G), bookmark lama 404 sesuai kebijakan alias.
- Tidak ada iframe atau `render_template("roxxy.html")` pada runtime aktif.
- Semua fungsi Roxxy tersedia di v6.
- ~~Template/bridge lama dapat dihapus setelah seluruh test dipindahkan~~ —
  terpenuhi: `templates/roxxy.html` + `views/roxxy-entry.js` dihapus
  (Fase 9 Slice F), test dimigrasi ke kontrak v6.

## Fase 6 — Discovery, curated, adult, dan Indo

Status: **Done** (2026-12-12). Audit acceptance lulus: provider status tetap
terpisah dari Library state, PornDB tetap berada pada katalog/tabel curated
terpisah tanpa merge ke `media_items`, dan seluruh adult surface tetap gated
serta terisolasi dari Discovery mainstream.

### Scope

- Terapkan shared media card, source display, capability, dan operation
  contract.
- Terapkan Library state ke curated dan adult catalogue.
- Pertahankan adult gate dan provider-specific safety rules.
- Pertahankan PornDB sebagai database/catalogue terpisah.
- Standarkan Direct Link, playback, torrent, NZB, yt-dlp, aria2c, dan WebDL.

### Acceptance criteria

- Provider status tidak tercampur dengan Library status.
- PornDB tetap dapat digunakan tanpa merge ke `media_items`.
- Adult content tetap terisolasi dan gated.

## Fase 7 — Trakt TV

Status: **Done** (2026-12-12). Dashboard, feed (Up Next/Calendar),
Watchlist/Lists, History, Recommendations, connection status, server-side
title search, and explicit watched-history sync are complete.

### Scope

Implementasikan kebutuhan dari `docs/TraktTV-Base-Design.md`:

- dashboard;
- Up Next/Calendar;
- Watchlist dan Lists;
- History;
- Recommendations;
- connection status;
- search dan sync.

Trakt boleh memiliki content layout sendiri, tetapi wajib menggunakan shared
card, badge, button, loading, error, modal, dan operation contract.

### Acceptance criteria

- Trakt memiliki visual dashboard sinematik yang konsisten dengan v6.
- Sync memiliki progress, retry, cancellation, dan status yang jelas.
- Tidak ada design system Trakt kedua.
- Search is read-only and sync is explicit, one-way, and limited to watched
  local items with known TMDB IDs.

## Fase 8 — Async operation dan observability

Status: **Done** (implementation/contract level).

### Scope

- Audit seluruh `fetch` dan background operation.
- Gunakan endpoint-specific timeout.
- Retry otomatis hanya untuk read yang aman.
- Mutation tidak boleh di-retry otomatis.
- Tampilkan provider diagnostics.
- Tampilkan stage chips untuk download/import.
- Bedakan timeout, offline, failed, dan cancelled.

### Acceptance criteria

Operation state selalu dapat dipetakan ke:

```text
QUEUED
RUNNING
COMPLETED
FAILED
CANCELLED
```

Cancellation tidak ditampilkan sebagai network failure.

## Fase 9 — Penghapusan legacy

Status fase ini **Done**: seluruh kandidat legacy, termasuk aset Roxxy
standalone, sudah dihapus dan ter-push (Slice G & F tuntas).

### Progres

| Slice | Target | Status | Commit |
| --- | --- | --- | --- |
| A | `templates/home_v3/v4/v5.html` | Done | `6823f0a` |
| B | 9 adapter mati `core/v6-{api,discovery,downloads,library,modal,playback,settings,state,task}.js` | Done | `e38121c` |
| C | `static/ui/gui-v3/v4/v5.css` | Done | `a09dbe6` |
| D | Ekosistem v2: `home_v2.html`, `home.js`, `selection.js`, `components/{card,controls}.js`, mati `core/*.js`, non-entry `views/*.js`, `app/components/tokens.css` | Done | `9744f89` |
| E | `templates/index.html` + migrasi kontrak adult/stats ke v6 | Done | `b834483` |
| G | Route alias `/v2`, `/gui-preview`, `/gui-preview-2`, `/gui-v5`, `/legacy`, `/roxxy` | Done | `d1395a7` |
| F | `templates/roxxy.html` + `views/roxxy-entry.js` | **Done** | `4209622` |

### Kandidat tersisa

Tidak ada.

### Prosedur wajib

1. Cari semua production reference.
2. Cari semua test dan fixture reference.
3. Migrasikan test ke v6.
4. Tambahkan test yang membuktikan file/route tidak lagi dipakai.
5. Hapus secara bertahap.
6. Jalankan full suite dan manual smoke test.

## Fase 10 — Release quality gate

Status: **Done** (2026-12-12). Manual browser QA passed at 390px, 768px, and
1280px, including empty Library, offline handling, adult gate, playback, and
download flows. `APP_VERSION` is `v1.9`; release tag and notes are finalized.

### Static checks

```powershell
python -m py_compile app.py database_manager.py metadata_engine.py roxxy_module.py
node --check static/ui/gui-v6.js
git diff --check
```

### Test gates

- full Python test suite;
- UI contract tests;
- route and redirect tests;
- Roxxy parity tests;
- source/capability tests;
- adult/PornDB boundary tests;
- SQLite migration and backup tests;
- cancellation and timeout tests.

### Manual QA

- 390px, 768px, 1280px;
- empty library;
- offline mode;
- slow provider;
- cancelled search;
- cancelled download;
- duplicate media;
- deleted and re-imported media;
- adult gate;
- PornDB catalogue;
- Trakt disconnected and connected.

## Dependency and sequencing rules

- Fase 1 harus mendahului refactor besar pada Fase 3–7.
- ~~Fase 5 harus selesai sebelum `templates/roxxy.html` dihapus~~ —
  terpenuhi (2026-12-12): Fase 5 Done, aset dihapus di Fase 9 Slice F.
- Fase 8 harus selesai sebelum menyatakan seluruh UI operation contract selesai.
- Fase 9 tidak boleh dimulai hanya karena route lama sudah redirect.
- Setiap perubahan route, table, migration, atau module boundary harus
  memperbarui dokumentasi arsitektur terkait.

## Definition of Done

Sebuah fase dianggap selesai hanya jika:

1. Implementasi selesai di v6.
2. Tidak ada duplicate implementation baru.
3. Contract test tersedia.
4. Error/loading/cancel/accessibility telah diperiksa.
5. Dokumentasi dan route/module map diperbarui.
6. Test suite terkait lulus.
7. Tidak ada perubahan destructive pada database tanpa migration safety.
