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
| 11. Post-UI hardening dan audit temuan | Active |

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
The `v6-manual` direct-availability checker has been extracted into its
dedicated native module. The earlier decision not to extract the inline
Discover view is **superseded by Fase 12**: the audit in
[`TMH_DISCOVERY_INVENTORY.md`](TMH_DISCOVERY_INVENTORY.md) counted seven
catalog renderers, five card builders, and seven detail painters for the same
six concerns, so Fase 12 now standardises them behind one shared surface with
per-source specs.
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

Fase 11 (post-UI hardening) is complete: all eleven work packages are Done and
pushed through `dff4518`, with **1,457 tests / 1,203 subtests**. The next
planned phase is **Fase 12 — Discovery Core**; its evidence lives in
[`TMH_DISCOVERY_INVENTORY.md`](TMH_DISCOVERY_INVENTORY.md) and no work package
has started.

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

## Fase 11 — Post-UI hardening dan audit temuan

Status fase: **Done** (2026-12-13). Dibuka setelah pass UI streaming
([`UI_STREAMING_STYLE.md`](UI_STREAMING_STYLE.md)) selesai. Fase ini adalah
satu-satunya tempat rencana pasca-UI disimpan; `DEVELOPMENT_STATUS.md` dan
`HANDOFF.md` hanya menautkan ke sini dan tidak menyalin isinya.

Prinsip fase:

- Utamakan memperbaiki penyebab, bukan menambah penutup gejala.
- Tidak ada fitur baru yang mengubah semantik state, endpoint, atau data.
- Setiap work package (WP) punya satu pemilik dokumen (lihat matriks 11.11)
  sehingga tidak ada paragraf yang ditulis dua kali.
- Satu WP = satu slice commit yang bisa diuji sendiri; jangan gabungkan dua
  bug berbeda dalam satu commit.

### 11.1 Scroll integrity dan tombol kembali ke atas

Status: **Done** (2026-12-13) · Prioritas: **P0** · Dependency: —

**Masalah.** Beberapa permukaan mengunci tinggi (`100dvh` + `overflow: hidden`)
lalu hanya mengandalkan panel dalam untuk menggulir, sehingga pada sebagian
viewport isi terpotong dan halaman tidak punya scroller. Selain itu
`openModal()` menyimpan `document.body.style.overflow` sebelum menetapkan
`hidden`; pada modal bertumpuk nilai yang tersimpan bisa sudah `hidden` sehingga
menutup sheet terdalam memulihkan `hidden`, bukan `visible` — halaman terkunci.

**Scope.**

1. Audit `.v6-dash` (dashboard Settings/Intelligence/Stats) di 390/768/1024/
   1200/1280/1440. Ganti penguncian tinggi tetap menjadi `max-height` +
   `overflow: auto` pada pembungkus, atau lepas kunci saat isi melebihi.
2. Perbaiki tumpukan modal: simpan penghitung buka/tutup, pulihkan
   `body.overflow` hanya saat tumpukan kosong.
3. Tambah satu komponen "kembali ke atas" bersama: tombol mengambang pojok
   kanan bawah, muncul setelah ~600px gulir, `aria-label`, `prefers-reduced-
   motion` dihormati, tidak menutupi kontrol bawah (safe-area ponsel).

**File utama.** `static/ui/gui-v6.css` (blok `.v6-dash` dan `.v6-modal`),
`static/ui/gui-v6.js` (`openModal`/`close`, ~787–870), komponen tombol di
`static/ui/core/dom.js` atau view shell.

**Acceptance.** Untuk 12 view di 390/1280/1440: `documentElement.scrollHeight`
boleh lebih besar dari `clientHeight` dan tetap bisa digulir; buka–tutup modal
(termasuk dua bertumpuk) selalu mengembalikan `body` ke `visible`; tombol
kembali ke atas tampil setelah ambang, menyembunyikan diri di atas, dan tidak
menambah scroll horizontal.

**Dokumen.** Aturan detail di `UI_STREAMING_STYLE.md` §5; status di sini.

**Hasil (2026-12-13).** `.v6-dash` memakai `max-height` + `overflow-y: auto`
(tanpa kunci `height`/`overflow: hidden`), jadi dashboard yang isinya melebihi
layar tetap punya scroller. `openModal()` kini melepas `body.overflow` hanya
saat tumpukan sheet kosong, dan pemulihan dibungkus `finally`. Tombol
`.v6-to-top` bersama muncul setelah gulir jendela >600px atau gulir dalam
`.v6-dash` >200px, mendengarkan scroll fase capture, dan mengembalikan kedua
area ke atas. Diukur di Chromium: dash 1024/1062/2121 px menggulir pada 779px;
modal `overflow_open=hidden` → `overflow_closed=visible`; tombol tampil dan
`scrollY`/`dashTop` kembali 0 pada view jendela maupun dashboard.

### 11.2 Kebenaran paging katalog dan filter

Status: **Done** (2026-12-13) · Prioritas: **P0** · Dependency: —

**Masalah.** Library memuat katalog bertahap: `refreshBootstrap` mengambil
maksimal 250 baris pertama, lalu `filteredItems()` memfilter di klien dan
`pageItems` memotong `PAGE_SIZE` (36). Bila chip kategori/filter menyempit ke
kategori yang sedikit di 250 baris pertama (contoh JAV), halaman menampilkan
mis. **4 kartu** padahal server punya ratusan; setelah "Muat lebih banyak"
baru penuh. Penyebabnya filter diterapkan sebelum seluruh halaman server
tersedia, bukan setelahnya.

**Scope.**

1. Reproduksi dengan kategori nyata yang punya >36 item di server tetapi <36
   di 250 baris pertama; catat `state.items.length` vs `catalogTotal`.
2. Pilih satu arah yang konsisten:
   - **A (klien):** saat filter/kategori aktif dan `catalogHasMore`, muat semua
     halaman (`ensureFullCatalog`) sebelum memfilter, tampilkan indikator
     memuat, lalu paginasi 36.
   - **B (server):** kirim kategori/filter ke `/api/bootstrap` sehingga total
     dan `has_more` sudah benar; klien hanya memotong.
   A lebih murah dan tidak menyentuh kontrak server; pilih A kecuali hasil
   ukur membuktikan payload terlalu besar.
3. Pastikan pager discovery (`/api/discover`, offset) memakai batas 50 yang
   sama agar "satu halaman penuh" konsisten.
4. "Muat lebih banyak" disembunyikan saat hasil filter sudah lengkap.

**File utama.** `static/ui/gui-v6.js` (`refreshBootstrap`, `loadMoreCatalog`,
`ensureFullCatalog`), `static/ui/views/library-grid.js` (slice + pagination +
load-more), `routes_discovery.py` (bila memilih arah B).

**Acceptance.** Kategori dengan N≥36 menampilkan 36 kartu pada halaman 1 tanpa
"load more"; total halaman = `ceil(N/36)`; tanpa filter, perilaku lama tetap;
tidak ada render ganda atau loop fetch saat filter berubah.

**Dokumen.** Sini; catatan kontrak paging bila perlu di `TMH_UI_CONTRACT.md`.

**Hasil (2026-12-13).** Saat filter/kategori aktif dan `catalogHasMore` benar,
Library memuat sisa halaman (`ensureFullCatalog`) sekali lalu repaint; catatan
"Memuat seluruh katalog untuk filter…" tampil selama proses. Tanpa filter,
"Muat lebih banyak" tetap manual. Diukur pada data nyata: Film 5→36 (total 53),
Serial TV 0→36 (130), JAV 10→36 (169), Indo 4→36 (42), Anime 30 (total 30,
memang kurang dari satu halaman), English Adult 36 (649). Tidak ada error
konsol.

### 11.3 Satu kosakata status

Status: **Done** (2026-12-13) · Prioritas: **P1** · Dependency: —

**Masalah.** Ada empat bahasa status yang hidup sendiri: `LIBRARY_STATES` di
`components/library-status.js`, `pill()`, badge audit (`gui-v6.js:656`), dan
badge kategori/SUB (`gui-v6.js:8739`). Akibatnya label, warna, dan alasan bisa
berbeda untuk keadaan yang sama.

**Scope.** Satu modul `components/status.js` (atau perluasan `library-status.js`)
yang mengekspor `label`, `tone`, `icon`, `hint`, dan `aria` untuk setiap keadaan
(Library, subtitle, operasi, audit). Semua titik render memanggil modul ini;
tidak ada string status literal baru di view.

**File utama.** `static/ui/components/library-status.js`,
`static/ui/core/dom.js` (ikon), seluruh situs badge di `gui-v6.js`.

**Acceptance.** Pencarian string `WAS IN LIBRARY`/`NOT IN LIBRARY`/`IN LIBRARY`
dan padanan subtitle hanya muncul di modul status; contract test menegaskan
setiap keadaan punya label+tone; tes label adult tetap lulus.

**Dokumen.** Aturan visual di `UI_STREAMING_STYLE.md` §2; pemetaan di sini.

**Hasil (2026-12-13).** Modul baru `static/ui/core/status.js` menjadi
satu-satunya kosakata. Ia mengekspor `LIBRARY_STATUS`, `OPERATION_STATUS`,
`AUDIT_STATUS`, `removalReasonLabel`, `formatStatusDate`, dan `statusToneClass`
— masing-masing keadaan membawa `label`, `tone`, `icon`, `hint`, dan `aria`.
`components/library-status.js` kini hanya membangun node dari metadata itu
(label/tone/aria ikut), sehingga satu keadaan tidak bisa lagi punya warna
berbeda tergantung view. Titik render yang disatukan:

- `discoveryBadgeNode` dan `discoveryStatusNode` (Home/Discover/Trakt) memakai
  `libraryStatusNode` dengan `baseClass: "v6-badge"`.
- `roxxyLibraryBadge` dan `finderLibraryBadge` memakai builder yang sama dengan
  `baseClass: "v6-tag"` (sebelumnya Roxxy menulis `✓ IN LIBRARY` sendiri).
- `pill()` controller dan `pill()` di `core/dom.js` memakai
  `operationStatusTone`/`operationStatusLabel`; alias (`pending`,
  `needs_review`, `canceled`) tetap menampilkan kata aslinya tetapi berbagi
  tone yang benar.
- `libraryBadgeNode`/`wasLibraryBadgeNode` di `core/discovery-index.js` memakai
  metadata yang sama dan `statusToneClass` untuk keluarga `tag`/`card__lib-badge`.
- Panel Library Intelligence memakai `pill()` untuk baris hapus, bukan lagi
  memetakan "Dihapus/Dilewati/Gagal" secara lokal.

Tambahan perbaikan yang muncul dari unifikasi: tanggal "WAS IN LIBRARY"
sebelumnya bisa tampil sebagai ISO mentah di jalur discovery (hanya Roxxy yang
memformat); sekarang `formatStatusDate` dipakai semua jalur, jadi hasilnya
selalu `13 Des 2026, 01.01`. `removalReasonLabel` juga menjadi satu sumber
untuk "file lokal hilang atau mungkin dipindahkan" dan kawan-kawan.

Diukur di server nyata: Home/Discover/Trakt memakai kelas yang sama
(`v6-badge v6-badge--ok`, `v6-badge--was`, `v6-badge`), teks Trakt tidak lagi
memakai kelas `tag` legacy, dan tidak ada error konsol. Contract test baru
`StatusVocabularyTests` menegaskan literal `IN LIBRARY`/`WAS IN LIBRARY`/
`NOT IN LIBRARY` hanya ada di modul status, setiap keadaan punya
label+tone+icon+hint+aria, dan semua titik render memanggil builder bersama.
Tabel subtitle sengaja ditunda ke WP 11.11 karena belum ada titik render jenis
track (`full`/`sdh`/`forced`); yang ada sekarang baru ketersediaan subtitle.

### 11.4 Konsistensi In / Was / Not In Library di Discovery

Status: **Done** (2026-12-13) · Prioritas: **P0** · Dependency: **11.3**
(selesai; label/tone kini dari `core/status.js`)

**Masalah.** Matcher klien (`core/discovery-index.js`) mencari baris hidup
**per kategori** lebih dulu, lalu jatuh ke indeks tombstone. Dua celah membuat
"WAS IN LIBRARY" muncul padahal item masih tersedia:

1. Baris hidup dengan judul sama tetapi kategori berbeda tidak terlihat oleh
   `discoveryLibraryIndex().get(category)`, sehingga pencocokan jatuh ke
   tombstone dan tampil "WAS" walau item ada.
2. Pencocokan tombstone memakai *containment* judul (lebih pendek ≥4 karakter,
   ≥2 kata atau ≥8 karakter) tanpa wajib ID kanonik atau tahun, sehingga judul
   yang mirip memicu riwayat palsu.

**Scope.**

1. Bangun indeks "live global" lintas kategori untuk menekan tombstone: jika
   identitas (TMDB/AniList/kode/norm+tahun) ada di baris hidup mana pun, status
   minimal "IN", bukan "WAS".
2. Ketatkan pencocokan tombstone: utamakan ID kanonik/kode; containment hanya
   bila tahun cocok (mainstream) dan tidak ada kandidat live.
3. Samakan semantik klien dan server (`roxxy_module._library_state_for_meta`)
   agar detail dan kartu discovery sepakat.
4. Tambah regression fixture kasus nyata (mis. Spider-Man yang masih ada):
   ekspektasi **bukan** "WAS".

**File utama.** `static/ui/core/discovery-index.js` (74–195),
`static/ui/components/library-status.js`, `roxxy_module.py` (505–512),
fixture di `tests/`.

**Acceptance.** Untuk item yang punya baris hidup (kategori apa pun) tidak
pernah tampil "WAS"; item yang benar-benar dihapus tampil "WAS" dengan tanggal;
fixture Spider-Man lulus; tidak ada regresi pada tes adult/PornDB.

**Dokumen.** Sini; perilaku matcher di `TMH_UI_CONTRACT.md` bila kontraknya
berubah.

**Hasil (2026-12-13).** Akar masalah bertambah satu: indeks live/tombstone
di-cache berdasarkan identitas array, padahal `state.items` tumbuh di tempat
saat paging, sehingga indeks tetap memuat 250 baris pertama. Sekarang:

- pencocokan tombstone tidak lagi memakai containment judul; hanya ID kanonik/
  kode atau norm+tahun persis (dua salinan, controller dan modul bersama).
- baris hidup dicari lintas kategori sebelum tombstone (`discoveryGlobalLibraryMatch`);
  live selalu menang atas riwayat.
- cache indeks memakai jumlah baris, jadi indeks ikut tumbuh.
- view berbadge (Home, Discover, Trakt) memuat seluruh katalog sekali sebelum
  memutuskan status, sehingga item di luar 250 baris pertama tetap "IN".
- Trakt tidak lagi memakai matcher modul bersama yang membaca `core/state.js`
  (state yang tidak pernah diisi controller v6); controller menyuplai
  `discoveryStatusNode`-nya sendiri.

Diukur: `Resident Evil (2026)` — baris hidup di indeks 411/416 dari 1121 —
sebelumnya "WAS IN LIBRARY", sekarang "IN LIBRARY (2)"; `Dune: Part Three`
tetap "WAS" karena yang ada hanya `Dune Part Two (2024)` (riwayat sah).
Kosakata label/tone-nya kini dari WP 11.3 (`core/status.js`).

### 11.5 Keandalan sinkronisasi Trakt

Status: **Done** (2026-12-13) · Prioritas: **P0** · Dependency: —

**Masalah.** `sync_watched_library()` hanya mengirim baris
`watched_status="watched"` yang punya `tmdb_id > 0`; baris lain dilewati tanpa
alasan. `pull_watched_library()` butuh TMDB + season/episode persis. Bila data
lokal minim `tmdb_id` atau flag watched tidak set, hasilnya `submitted: 0`
tanpa penjelasan, dan toast UI hanya menampilkan `e.message` yang bisa kosong.

**Scope.**

1. Instrumentasi: kembalikan `skipped_no_tmdb` / `skipped_unwatched` dan
   alasan per tahap, bukan satu angka `skipped`.
2. Verifikasi alur token: refresh on 401, `connection_status`, dan scope
   (`watched` vs `two_way`).
3. Cek cakupan `tmdb_id` pada baris watched di DB nyata; bila penyebabnya data,
   tampilkan peringatan yang dapat ditindaklanjuti di UI.
4. UI: tampilkan ringkasan `submitted/added/existing/skipped` + alasan; error
   Trakt yang kosong diisi `code`/status.

**File utama.** `trakt_client.py` (645–805), `routes_trakt.py` (125–142),
`static/ui/views/trakt-entry.js` (123–137), `tests/test_trakt_client.py`.

**Acceptance.** Sinkronisasi watched dengan minimal satu item ber-`tmdb_id`
melaporkan `submitted ≥ 1`; bila 0, UI menjelaskan sebabnya (tanpa TMDB / belum
ditandai watched); `two_way` melaporkan `matched`/`already_watched`; tes klien
dengan Trakt tiruan lulus.

**Dokumen.** Sini; detail kontrak endpoint di `TMH_UI_CONTRACT.md`.

**Hasil (2026-12-13).** Penghalang utamanya bukan cakupan data: `/sync/history`
membalas `{"added": {"movies": n, "episodes": n}, ...}`, dan
`int(result.get("added"))` melempar `TypeError` sehingga setiap sync yang
benar-benar mengirim item berakhir **HTTP 500**. Diperbaiki bersama dua bug
tiped:

1. `_trakt_sync_count()` menjumlahkan balasan bertingkat; `not_found` ikut
   dilaporkan.
2. `media_items` tidak punya kolom `media_type`; `_trakt_media_kind()` menurunkan
   film/serial dari `content_category` + season/episode. Sebelumnya semua baris
   dianggap film, dan `pull` tidak pernah cocok karena `media_type` selalu None.
3. Serial dikirim sebagai episode persis (`seasons[].episodes[]`); baris serial
   tanpa nomor episode dilewati, bukan menandai satu seri penuh.
4. Respons memuat `skipped_no_id`/`skipped_no_episode`; toast UI menampilkan
   rincian dan berkata terus terang bila `submitted` 0.

Diukur di server nyata (Trakt terhubung): `POST /api/trakt/sync
{scope:"watched"}` → **200** `submitted:1, movies:1, skipped:7,
skipped_no_id:7, added:0, existing:0, not_found:0` (7 baris adult watched belum
punya TMDB). Tes klien menambah kasus balasan bertingkat dan baris tanpa
`media_type`.

### 11.6 Pass aksesibilitas

Status: **Done** (2026-12-13) · Prioritas: **P2** · Dependency: **11.3**

**Scope.** `aria-label` untuk tombol berikon, `aria-live` untuk hasil aksi
asinkron, `aria-current` pada navigasi, skip-link ke konten, dan fokus terlihat
yang konsisten. Tambahan murni, tanpa perubahan perilaku.

**File utama.** `templates/home_v6.html`, `static/ui/gui-v6.js`,
`static/ui/gui-v6.css`.

**Acceptance.** Tidak ada tombol berikon tanpa nama aksesibel; aksi async
mengumumkan selesai/gagal; skip-link berfungsi di keyboard; contract test
menambah asersi `aria-*`.

**Hasil (2026-12-13).** Audit DOM di server nyata untuk 12 view (termasuk modal
kartu, Pengaturan Roxxy, dan WebDL) menemukan **0** tombol/tautan tanpa nama
aksesibel, jadi tidak ada `aria-label` tambahan yang perlu ditambal. Yang
ditambahkan:

- Skip-link `.v6-skip` → `#v6-main` (target `role="main" tabindex="-1"`),
  tersembunyi sampai fokus keyboard lalu menempel di atas header.
- `#v6-main:focus { outline: none }` supaya lompatan skip-link tidak
  menggambar ring selebar halaman; elemen interaktif di dalamnya tetap memakai
  `:focus-visible`.
- Task chip `#v6-task-chip` memakai `role="status" aria-live="polite"
  aria-atomic="true"`, sehingga progres tugas dibacakan.
- `aria-current="page"` pada navigasi aktif sudah ada; kini dijaga contract
  test bersama trap fokus modal (`Tab`/`Escape`, `aria-modal`, `aria-label`).

Diukur dengan Playwright: `Tab` pertama memfokuskan `.v6-skip`, link terlihat
di dalam viewport, `Enter` memindahkan fokus ke `#v6-main`; tidak ada error
konsol. Contract test `AccessibilityContractTests` menjaga skip-link, label
navigasi, status chip, dan fokus modal.

### 11.7 Primitif halaman dan pengelompokan Settings

Status: **Done** (2026-12-13) · Prioritas: **P2** · Dependency: **11.3**

**Scope.** `.page-header` (garis + aksen bagian) dan `fieldset`/`legend` bergaya
pil untuk Settings agar bobot visual tidak rata. Murni CSS + markup, tanpa
fungsi baru.

**File utama.** `static/ui/gui-v6.css`, `static/ui/views/settings-entry.js`.

**Acceptance.** Setiap halaman punya kepala beridentitas; Settings terbagi
kelompok yang terbaca; tidak ada perubahan id/name setting.

**Hasil (2026-12-13).** Primitif baru `.v6-page-header` (hairline + aksen
gradien 64px) dipakai oleh kepala halaman yang sebelumnya polos: Katalog,
Statistik, Playlist, Roxxy, dan Discovery (kepala baru bernama "Discovery"),
plus `dashHead()` sehingga Unduhan, Library Intelligence, dan Pengaturan ikut
serta. Home, Serial, Trakt, dan Your Videos sudah punya hero sendiri, jadi
tidak diduplikasi.

Settings kini memakai `fieldset.v6-panel--fieldset` dengan `legend.v6-legend`
bergaya pil untuk 8 kelompok: API keys, Indexer terkonfigurasi, Kesehatan
indexer, Lingkungan runtime, Media player, Folder unduhan, Pemindaian lokal &
subtitle, dan Database & cache. Tidak ada id/name/input yang berubah — hanya
pembungkus dan legenda. Tombol aksi kelompok (mis. "Periksa") tampil di atas
isi kelompok, bukan di kepala panel.

Diukur di server nyata: 8 fieldset, 8 legenda, warna legenda
`rgb(34, 195, 245)` (accent-strong) dengan radius 999px; 16 input + 1 textarea
tetap ada dan tombol Simpan tetap aktif; tidak ada error konsol.

### 11.8 Poster bertingkat ukuran (`srcset`)

Status: **Done** (2026-12-13) · Prioritas: **P2** · Dependency: — (menyentuh server)

**Scope.** Tambah parameter ukuran pada `/api/discover/poster-proxy`, hasilkan
varian `w342`/`w500`, pakai `srcset`/`sizes` di grid dan rail. Ini satu-satunya
WP Fase 11 yang mengubah endpoint + cache; bahas terpisah.

**Acceptance.** Grid 100+ kartu mengunduh varian kecil pada layar kecil; poster
detail tetap resolusi tinggi; cache tidak tumbuh tanpa batas.

**Hasil (2026-12-13).** Endpoint menerima `&w=` dengan whitelist token TMDb
(`w92`–`w780`, `original`); hanya path `image.tmdb.org/t/p/<size>/` yang
ditulis ulang, host lain dilewatkan apa adanya, dan token asing dijawab **400**
sebelum ada permintaan keluar. Cache memakai hash URL hasil rewrite, jadi tiap
varian punya entri sendiri.

Klien: modul baru `static/ui/core/posters.js` (`posterVariant`,
`posterAttributes`, `POSTER_WIDTHS`, `CARD_SIZES`) yang memahami URL TMDb
mentah maupun URL proxy (membedah parameter `url=`). `posterAttrs()` di
`gui-v6.js` dipakai kartu Discovery, Adult, Finder, Indo, Feed, kandidat
download, rail Top 10, dan kartu Trakt. Poster detail tidak memakai `srcset`
kecil — tetap satu sumber resolusi penuh.

Cache poster kini dibatasi: `_prune_poster_cache()` memangkas ke **1200** file
bila melewati **1500**, maksimal sekali per 30 menit, menyisakan file terbaru.

Diukur di server nyata: Discover 1440px hanya meminta `w342`; viewport 390px
hanya meminta `w185`. Artwork yang sama lewat proxy: `w185` = **18.950 byte**,
`w500` = **101.587 byte** (−81%). `w=huge` → **400**. Tidak ada error konsol.
Tes: `tests/test_poster_variants.py` (rewrite, param, prune, kontrak `srcset`).

### 11.9 Tokenisasi warna sisa

Status: **Done** (2026-12-13) · Prioritas: **P3** · Dependency: —

**Scope.** Ganti ~265 `rgba()` hard-coded menjadi token yang sudah ada/dibuat.
Mekanis; verifikasi visual identik.

**Hasil (2026-12-13).** `gui-v6.css` punya **269** literal `rgba()`. Tujuh
keluarga warna sudah dipakai konsisten — putih, hitam, accent (`0,168,225`),
sky (`56,189,248`), emerald (`16,185,129`), amber (`245,158,11`), rose
(`244,63,94`) — jadi nilai yang muncul lebih dari sekali dipromosikan menjadi
token alpha: `--v6-<fam>-a<permil>` (mis. `a040` = 0.04, `a400` = 0.4).
Hasilnya **41 token** menggantikan **157 literal** (58%); 112 literal sisa
adalah nilai sekali pakai atau warna di luar tujuh keluarga.

Verifikasi identik dilakukan dengan memperluas kembali setiap `var()` ke
literal asalnya lalu membandingkan file lama dan baru baris per baris
(perbedaan: **0 baris**). Di browser, `--v6-white-a040` tetap
`rgba(255, 255, 255, 0.04)`, `--v6-accent-a600` tetap
`rgba(0, 168, 225, 0.6)`, dan gradien aksen halaman terhitung sama; tidak ada
error konsol. Contract test `ColorTokenTests` menjaga tidak ada token ganda,
tidak ada `var()` tanpa definisi, dan jumlah literal mentah tetap turun.

### 11.10 Ketahanan operasional provider dan job

Status: **Done** (2026-12-13) · Prioritas: **P3** · Dependency: **11.3**

**Scope.** Status provider jujur (`gagal` vs `dilewati karena limit` vs
`dipause sampai jam X`), parser `(n/m)` dan `retry in N`, serta registry job
dengan shutdown yang menunggu tugas selesai. Rujukan:
[`MEDIARIUM_STUDY.md`](MEDIARIUM_STUDY.md) §3.1 dan §4.

**Hasil (2026-12-13).**

1. **Satu bentuk diagnostik.** `discovery_indexers.provider_diagnostic()`
   menjadi satu-satunya bentuk baris status (`provider`, `key`, `status`,
   `count`, `http_status`, `retry_after_seconds`, `message`,
   `error_message`, `elapsed_ms`). Runner bersama (`run_provider_jobs`) dan
   empat pencarian lama di `search_providers.py` (Torrentio, EZTV, TPB, Nyaa)
   kini sama-sama melewati `record_provider_success`/`record_provider_failure`,
   jadi breaker dan panel kesehatan melihat **semua** sumber, bukan hanya
   yang lewat runner. `EZTV` ditambahkan ke katalog (22 sumber).
2. **Status yang jujur.** `auth_error` (401), `blocked` (403 — Cloudflare/geo,
   bukan otomatis key salah), `rate_limited` (429), `http_error`,
   `request_error`, `cooldown` (dilewati tanpa memanggil), `incomplete_config`
   (URL/key setengah terisi), `unconfigured`, `idle`, `degraded`, dan `ok`.
   Baris yang dilewati membawa `skipped: true` + `reason`, bukan `count: 0`
   tanpa alasan.
3. **Belajar limit dari jawaban indexer.** Parser membaca kuota `(n/m)` menjadi
   `limit_used`/`limit_total`/`limit_note` dan pesan `retry in N detik|menit|jam`
   (atau `Retry-After` header, termasuk tanggal HTTP) menjadi
   `retry_after_seconds`. Jeda 429 memakai angka provider yang dijepit 30–86.400
   dtk; 401/403 langsung menjeda 900 dtk. Panel kesehatan menampilkan
   `cooldown_seconds`, `paused_until` (jam selesai jeda), dan `limit_note`.
4. **Notices manusiawi.** `provider_notice_text()` menggantikan pesan mentah
   (`HTTP 403`, stack `HTTPConnectionPool`) dengan kalimat yang menyebut sumber
   dan alasannya; dipakai `/api/discover/search-cache`,
   `/api/movie-feeds/resolve`, dan `provider_notices` di UI. `provider_errors`
   kini mencakup `rate_limited`, `auth_error`, dan `blocked`.
5. **Registry job + shutdown berbatas.** Modul baru `job_registry.py` mencatat
   setiap pekerjaan bernama (sync TorBox, scan folder, klasifikasi, enrich,
   subtitle batch, playlist, audit subtitle, antrean/registrasi Roxxy, download
   Roxxy), mengeksposnya di `/api/task/status` → `jobs`
   (`name`, `label`, `running`, `seconds`, `error`), dan `shutdown_budget()`
   bergabung dengan **satu** tenggat bersama (default 5 dtk) saat proses keluar;
   job yang masih sibuk dicatat sebagai `lingering`, bukan menggantung exit.

**Verifikasi.** `tests/test_provider_honesty.py`: **22** tes + **6** subtest
(parser kuota/retry, header, 401 vs 403 vs 429, health payload, skip runner,
notices, jalur lama → breaker, registry job termasuk error worker dan tenggat
bersama, `/api/task/status`). Live: `/api/discover/providers` melaporkan
**22** sumber dengan `limit_note`/`paused_until`; pencarian "Dune Part Two"
menghasilkan notice `1337x memblokir permintaan (HTTP 403)`,
`NZBKing tidak merespons (HTTP 503)`, `Prowlarr tidak dapat dihubungi`,
sementara 40 rilis tetap tampil; `/api/task/status` menampilkan 2 job Roxxy
aktif dengan durasi. Suite penuh: **1457 passed, 1203 subtest**.

### 11.11 Kejujuran subtitle dan timing offline

Status: **Done** (2026-12-13) · Prioritas: **P3** · Dependency: **11.3**

**Scope.** Simpan jenis trek (`full`/`sdh`/`forced`) per bahasa, status per
bahasa + asal trek, bedakan "tidak ditemukan" vs "error 503", catat 429
OpenSubtitles, dan alat geser timing offline. Rujukan:
[`MEDIARIUM_STUDY.md`](MEDIARIUM_STUDY.md) §6.4.

**Hasil (2026-12-13).**

1. **Jenis trek.** `media_subtitles` mendapat kolom
   `track_kind TEXT NOT NULL DEFAULT 'full'` lewat migration aditif yang
   menjaga `PRAGMA table_info`; baris lama ber-`.forced.` ditandai `forced`.
   Jenis dideteksi dari nama sidecar (`.forced`, `.foreign`, `.sdh`, `.cc`,
   `.hi`) dan dari `disposition.forced`/judul stream ffprobe. `upsert_media_subtitle`
   menerima `track_kind`, dan `has_subtitle`/`subtitle_lang` hanya boleh diisi
   trek `full`/`sdh`; trek `forced` tetap tersimpan untuk pemutar tetapi tidak
   lagi mengiklankan "subtitle bahasa ini tersedia". Semua pemanggil
   (`import_policy`, `library_workers`, `roxxy_download_engine`, `routes_media`)
   meneruskan jenis. Payload `/api/media/<id>` kini memuat
   `subtitle_tracks[].kind` dan `source_label` (mis. "OpenSubtitles",
   "Tertanam di video"), dan `subtitle_languages` hanya berisi bahasa bertrek
   utama. Permintaan satu bahasa tidak berhenti pada trek forced: pencarian
   tetap lanjut, dan forced hanya dipakai sebagai fallback berlabel.
2. **Kejujuran provider.** `subtitle_engine` menyimpan status per provider
   (`ok`/`error`/`cooling_down`, `retry_after_seconds`, `http_status`, `message`).
   `Retry-After` (detik atau tanggal HTTP) dihormati dan dijepit 30–86.400 dtk;
   SubtitleDB yang sedang jeda tidak dihubungi lagi (`subtitledb_cooling_down`),
   OpenSubtitles 429 menaikkan `SubtitleProviderError` berisi sisa waktu, dan
   balasan 404 subtitle menyertakan `providers` sehingga UI bisa membedakan
   "kosong" dari "provider bermasalah". Diagnostik `subtitledb_error` tidak lagi
   tertelan. Bug laten `app.logger` (NameError di jalur provider gagal) pada
   `routes_media.py`/`routes_discovery.py` diperbaiki menjadi `logger`.
3. **Geser timing offline.** Modul baru `subtitle_timing.py` menggeser SRT/VTT
   dan ASS/SSA di tempat (timestamp dijepit di nol, offset maks ±60 dtk,
   encoding dan BOM asli dipertahankan, satu cadangan `.bak`). Endpoint
   `POST /api/media/<id>/subtitle/<language>/shift` menolak input salah (400),
   trek yang belum ada (404), dan trek tertanam (409); URL VTT pemutar memakai
   `?v=<mtime>` agar cache browser tidak menyajikan versi lama. Detail sheet
   menampilkan jenis trek di ringkasan subtitle dan baris geser
   (pilih bahasa + `−0,5 dtk`/`+0,5 dtk`) hanya untuk trek eksternal.

**Verifikasi.** Tes baru `tests/test_subtitle_honesty.py`: **37** tes + **17**
subtest (deteksi jenis, migration, payload, provider cooldown/`Retry-After`,
geser SRT/VTT/ASS, roundtrip byte-identik, rute). Live: DB produksi sudah
punya kolom `track_kind`; `/api/media/171` mengembalikan
`EN (FULL), ID (FULL)` dengan `source_label: "OpenSubtitles"`; geser `+100` lalu
`−100` ms mengembalikan file **byte-identik** (sha256 sama); offset `0` → **400**,
bahasa `xx` → **400**, trek tertanam → **409**; detail sheet menampilkan 1 select
(EN/ID) + dua tombol tanpa error konsol. Suite penuh: **1435 passed, 1203
subtest**.

### 11.12 Matriks kepemilikan dokumen (anti tumpang tindih)

| Dokumen | Isi yang menjadi miliknya | Tidak boleh memuat |
| --- | --- | --- |
| `TMH_DEVELOPMENT_ROADMAP.md` (ini) | Fase, WP, status, acceptance, dependency | Detail visual, potongan kode |
| `UI_STREAMING_STYLE.md` | Tipografi, kontrol, poster, detail sheet, resep CSS | Daftar fase/prioritas |
| `TMH_UI_CONTRACT.md` | Kontrak endpoint/payload yang diuji | Rencana pekerjaan |
| `TMH_UI_INVENTORY.md` | Peta view, modul, boundary | Opini desain |
| `TMH_DISCOVERY_INVENTORY.md` | Inventaris per tab Discovery: endpoint, katalog, kartu, detail, cover, unduh, auto-add, daftar tumpang tindih | Rencana fase (hanya merujuk Fase 12) |
| `DEVELOPMENT_STATUS.md` | Snapshot versi + hasil verifikasi terkini | Rencana bertahap |
| `HANDOFF.md` | Ringkasan checkpoint + tautan | Salinan tabel fase |
| `CHANGELOG.md` | Catatan rilis per versi | Status internal |

Aturan: setiap WP yang mengubah kontrak wajib memperbarui `TMH_UI_CONTRACT.md`;
yang mengubah tampilan memperbarui `UI_STREAMING_STYLE.md`; tabel fase **hanya**
di file ini.

### 11.13 Urutan eksekusi yang disarankan

1. 11.1 Scroll integrity + tombol kembali ke atas — P0, terasa di semua halaman.
2. 11.2 Paging katalog — P0, bug data yang menyesatkan.
3. 11.3 Kosakata status — prasyarat 11.4, 11.6, 11.10, 11.11.
4. 11.4 In/Was/Not In Library — P0, bergantung pada 11.3.
5. 11.5 Trakt sync — P0, berdiri sendiri.
6. 11.6 Aksesibilitas → 11.7 Primitif halaman → 11.8 Poster srcset →
   11.9 Token warna.
7. 11.10 / 11.11 operasional dan subtitle setelah fondasi status selesai.

## Fase 12 - Discovery Core: satu standar, banyak varian (D1-D8 + D1b/D4b/D5b done)

**Status: In progress (2026-12-13).** D1 selesai: `core/cover.js` +
`core/video-card.js` dan sepuluh permukaan kartu sudah memakai builder
bersama. D2 selesai: `core/discovery/catalog.js` menjadi satu ekor katalog
untuk Film & Serial, Film Kurasi, dan Discovery Feeds 18+. D3 selesai:
`core/discovery/detail.js` menjadi shell detail bersama dan
`POST /api/discovery/cover/resolve` mengisi tombol **Cari cover**. D4 selesai
(klien): `core/discovery/download.js` menjadi registry permintaan unduhan
untuk 15 titik panggilan. D5 selesai: setiap unduhan membawa janji cover
(`poster: {url, source, status}`) dan worker import menyelesaikannya sekali,
lalu mencatat `found`/`missing` + sumber. D6 selesai: sub-kurasi dewasa
membawa `gate: true` dan Film Kurasi menampilkan gate 18+ sebelum fetch; feed
Rotten Tomatoes dipisah menjadi `rt_sexiest_all_time` (id lama jadi alias); dan
sort ukuran hanya berlaku pada mode `size`. D7 selesai: situs Indo tidak lagi
menawarkan TorBox/WebDL (`webdl: "unsupported"` dari payload, kartu/detail
tanpa tombol, tempel-tautan hanya untuk hoster terdaftar, route menolak host
lain). D8 selesai: registry, banner, kartu Roxxy, dan `relatedCard` memakai
proxy yang sama. D5b selesai: `discovery_catalog.py` memberi ketujuh adapter
satu bentuk item/respons (`id`, `poster`, `library_state`, `capabilities`).
D4b selesai: `discovery_sources.py` menjadi satu tabel sumber dan
`POST /api/download/submit` menjadi dispatcher bersama; endpoint lama tetap
sebagai shim. D1b selesai: `v6-poster-card` (Roxxy) dan `v6-related-card`
memakai `coverImage(coverAttrs(...))` + badge Library bersama. Pemilik bukti:
`docs/TMH_DISCOVERY_INVENTORY.md` (inventaris per tab + 21 temuan tumpang
tindih). Fase ini **tidak menambah fitur**; ia mengganti salinan kode dengan
satu implementasi per sumbu, dengan varian dinyatakan sebagai data.

Masalah terukur: tujuh renderer katalog, sembilan permukaan kartu video, tujuh
detail painter, empat urutan cover berbeda, lima tabel kategori klien, dan dua
payload stream yang tidak sama untuk item yang sama. Akibatnya kebijakan cover
atau kategori harus diubah di banyak tempat, kartu antar-layar tidak seragam,
dan item bisa masuk Library dengan kategori atau tanpa cover tergantung tab
asal. Khusus Smart Indo Finder, tombol TorBox/WebDL masih muncul untuk halaman
situs yang tidak mungkin diunduh TorBox hosted. Selain itu, sebagian permukaan
dewasa masih hotlink cover langsung ke host yang diblokir ISP pengguna,
sehingga grid tampak kosong walau proxy server sudah tersedia.

Prinsip keputusan:

- Satu implementasi per sumbu (katalog, kartu, detail, cover, unduh).
- **Kartu video adalah standar wajib aplikasi**, bukan hanya Discovery: Home,
  Katalog, Your Videos, Trakt, playlist, Roxxy, dan seluruh tab Discovery
  memakai satu builder dengan spec berbeda.
- Provider tetap punya aturan sendiri, tetapi diekspresikan sebagai
  *capability flag* di spec, bukan cabang di dalam renderer.
- Semua tahap adalah refactor tanpa perubahan perilaku; setiap tahap menghapus
  minimal satu duplikasi dan menambah tes kontrak.
- Gate 18+, feed personal, dan crawl kurasi tetap milik provider.

### 12.1 Kontrak data Discovery (`discovery_catalog.py`) — Done (D5b, 2026-12-13)

Satu adapter server menormalkan setiap sumber ke bentuk yang sama:

```
item = { id, stable_id, source_key, source_kind, title, year, overview, rating,
         genres, duration_sec, episodes, page_url, category, media_type,
         poster: {url, source, status}, library_state,
         capabilities: {torbox, webdl, stream, nzb, local} }
response = { ok, items[], page, has_more, providers[], warnings[],
             notices[], auto_add, cache }
```

- `normalize_item()` menyalin baris apa adanya lalu **menambahkan** kunci
  kanonik: tidak ada field provider yang dibuang, jadi endpoint lama tetap
  kompatibel (`results` dan `items` menunjuk list yang sama). Tidak ada
  duplikat `raw`; field asli sudah ada di top level.
- `id` lama dipertahankan; bila baris belum punya `id`, dipakai
  `stable_id` = `"<source>:<native id>"`. Tab adult (feed/search) dan Finder
  Manual kini punya `id` stabil tanpa mengubah endpoint atau id feed.
- `poster` memakai urutan kunci yang sama dengan browser
  (`DEFAULT_COVER_KEYS`): `poster.url → poster_source → thumb → poster_url →
  background_url → page_meta.poster → tpdb.poster_url`; label source dari
  `poster.source` atau host (`image.tmdb.org` → `tmdb`, AniList → `anilist`).
  `status` = `found|pending|missing`; Finder Manual selalu eksplisit
  `missing` bila tidak ada cover, bukan field kosong.
- `library_state` berasal dari anotasi Library yang sudah dipakai Film Kurasi
  (`in_library|was_in_library|not_in_library`). Tab English Adult sebelumnya
  **tidak pernah** menganotasi, sehingga semua kartunya menampilkan "Belum di
  Library"; `/api/adult/feed` dan `/api/adult/search` kini menganotasi lebih
  dulu. Permukaan yang belum menganotasi (Film & Serial) mengirim `unknown`,
  bukan `not_in_library` palsu, karena badge-nya dihitung klien.
- `capabilities` ditentukan server dari field yang sudah ada
  (`webdl`, `kind`, `page_url`); `source_kind = "indo_site"` selalu
  `{torbox:false, webdl:false, stream:true, local:true}`.
- Adapter yang memakai modul ini: `/api/discover`, `/api/curated/feeds/<sub>`,
  `/api/adult/feed`, `/api/adult/search`, `/api/adult/feeds/<id>`,
  `/api/adult/finder/search`, `/api/adult/indo-finder`, dan
  `/api/adult/availability/search` (satu kartu, tetap memakai key `cache`
  laporan cache TorBox yang dibaca Finder Manual).
- Endpoint lama tetap menjadi adapter; tidak ada perubahan URL.

**Acceptance:** `tests/test_discovery_catalog.py` menutup urutan kunci cover,
tiga status, label source, `library_state`, capabilities Indo, envelope,
`id` yang tidak direkomposisi, dan bentuk baris di kelima endpoint. Suite
penuh hijau: **1.536 tes, 1.326 subtes**.

### 12.2 Kartu video standar wajib (seluruh aplikasi) — Done (D1, 2026-12-13)

Modul: `static/ui/core/cover.js` dan `static/ui/core/video-card.js`.

- `videoCard(item, spec)` adalah **satu-satunya** builder kartu video.
  Sepuluh permukaan sudah dimigrasikan: `adultCard`, `feedCard`,
  `finderCard`, `indoCard`, kartu inline Film & Serial, kartu tempel Indo,
  `renderLibraryCard` (`views/library-grid.js`), kartu Trakt
  (`views/trakt-entry.js`), rail Top 10 (`views/home-rails.js`), dan kartu
  Serial (`views/series-entry.js`).
- Slot kartu bersifat tetap: media (fallback → cover → `mediaPre` → badge row
  → `mediaNodes`) lalu judul dan body dari spec. Spec menentukan isi badge dan
  aksi, tetapi tidak boleh mengubah urutan atau menambah paragraf.
- Badge Library tiga keadaan tetap wajib di setiap permukaan non-Library
  (`libraryStatusNode`, `discoveryBadgeNode`/`discoveryStatusNode`). Sejak
  konsistensi D7 lanjutan, keempat kartu Discovery (`adultCard`, `feedCard`,
  `finderCard`, `indoCard`) memakai satu `libraryStatusNode` di baris badge
  media dengan tiga keadaan yang sama; `finderLibraryBadge` hanya untuk detail.
  Permukaan Library tetap menampilkan badge kategori, `SUB`, audit subtitle,
  progress, dan checkbox seleksi.
- Tautan halaman rilis dan daftar "Juga di" hanya dirender di detail; body
  kartu hanya fakta, catatan, lalu aksi.
- Aksesibilitas (`role`, `tabindex`, `aria-label`, Enter/Space),
  `referrerpolicy`, `onerror` sekali, dan atribut cover adalah bagian builder.
- `coverAttrs()` memakai `posterAttributes()` untuk TMDb (`srcset`) dan
  memproksikan **semua** host lain; `coverUrlFrom(item)` tanpa daftar kunci
  menjadi satu-satunya urutan fallback (kartu, detail, dan hint impor memakai
  urutan yang sama); `resolveCover()` mengembalikan status
  `found`/`pending`/`missing`.
- `posterAttrs()` di `gui-v6.js` kini hanya delegasi ke `coverAttrs()`.

**Acceptance (D1):** `tests/test_discovery_core_contract.py` menutup urutan
slot, aksesibilitas, delegasi proxy, tiga status cover, dan larangan markup
`class: "v6-card__media"` di lima berkas permukaan. Suite penuh hijau:
**1.465 tes, 1.245 subtes**.

**D1b (2026-12-13).** Dua keluarga kartu dengan markup sendiri kini memakai
helper cover dan badge yang sama:

- `v6-poster-card` (Roxxy) mengganti `...posterAttrs(poster)` dengan
  `coverImage(coverAttrs(poster))` dan fallback `fallbackNode`, jadi TMDb tetap
  `srcset` dan host lain tetap lewat proxy.
- `v6-related-card` membaca cover lewat `coverUrlFrom(item)`, memasang
  `coverImage(coverAttrs(image))`, dan menampilkan satu badge Library
  (`libraryStatusNode(item, { baseClass: "v6-badge" })`) hanya bila baris
  membawa sinyal Library. Baris terkait yang tidak punya sinyal tidak
  menampilkan "Belum di Library" di atas thumbnail-nya.
- Keduanya tetap memakai kelas markup dan CSS lamanya, jadi tampilan tidak
  berubah; yang dihapus hanya salinan aturan cover dan badge.

**Sisa D1b (selesai 2026-12-13).** Lihat D1b di atas.

### 12.3 Katalog bersama (`catalog.js`) — Done (D2, 2026-12-13)

Modul: `static/ui/core/discovery/catalog.js` dengan `renderCatalog(host, spec)`
dan `providerNote(providers)`.

- Satu urutan tetap untuk seluruh tab: `intro` (subjudul feed) → error →
  loading → `filters` → catatan jumlah → empty → `message` → grid →
  catatan jumlah setelah grid → blok "muat lebih banyak" → catatan provider.
- Varian sebagai data: `error/errorTitle/errorActions`, `loading/loadingText`,
  `empty {title, body, actions}`, `countBeforeText`, `countAfterText`,
  `message`, `hasMore`, `moreVariant` (`"pagination"` untuk Film & Serial,
  panel untuk Feeds/Kurasi), `moreLabel`, `moreLoading`, `moreNote`, `onMore`,
  dan `providers`.
- Tab Film & Serial, Film Kurasi, dan Discovery Feeds 18+ sudah memanggil
  `renderCatalog`; tidak ada lagi `class: "v6-grid"` yang ditulis di ketiga
  blok itu.
- Yang tetap milik pemanggil: header, chip, form pencarian, `emptyState`
  (gaya panel), state, dan fetch. `filters` menerima node jadi supaya panel
  filter Kurasi tidak perlu dipindah.

**Acceptance (D2):** `tests/test_discovery_core_contract.py` menutup urutan
tetap, delegasi ketiga tab, `moreVariant` Film & Serial, serta label dan
catatan provider Feeds/Kurasi. Suite penuh hijau: **1.469 tes, 1.254 subtes**.

**Catatan jujur.** `renderCatalog` **belum** memiliki drain filter-aktif,
guard `loadedKey`/`pending`, dan force refresh; ketiganya masih di pemanggil
dan menjadi syarat D2 lanjutan sebelum 12.5. Tidak ada perubahan perilaku
fetch pada tahap ini.

### 12.4 Detail bersama dan tombol Cari cover — Done (D3, 2026-12-13)

Modul: `static/ui/core/discovery/detail.js`.

- `detailPoster`, `setDetailCover`, `detailHead`, `detailInfo`, `detailTagRow`,
  `detailSection` menjadi shell bersama. Tujuh detail memakai `detailPoster`:
  Film & Serial, Kurasi (feed), English Adult, Finder, Indo, Roxxy, dan detail
  Library (`openMediaDetail`). Tidak ada lagi markup `v6-detail__poster`,
  `v6-detail__head`, atau `v6-detail__info` yang ditulis di `gui-v6.js`.
- Poster detail kini mengikuti kebijakan kartu: TMDb langsung, host lain lewat
  `/api/discover/poster-proxy`. `setDetailCover` dipakai saat feed movie
  mengirim cover setelah detail terbuka, sehingga cover susulan juga diproksi.
- Tombol **Cari cover** (`coverSearchNode`) ada di enam detail Discovery dan
  memanggil `POST /api/discovery/cover/resolve`. Route itu tipis di atas
  `metadata_engine.resolve_cover_url`, yang mengulang urutan kunci
  `poster_url → thumb → background_url → cover_url → image → poster.url →
  page_meta.poster → tpdb.poster_url`, lalu satu lookup provider (JAV/TPDB,
  English Adult/TPDB, atau TMDb). Setiap kandidat divalidasi
  `_poster_url_is_public` dan diunduh lewat cache poster yang sama; status
  `found` hanya bila gambar nyata tersimpan.
- `displayImageUrl` (proksi khusus `film-adult.video`) dihapus karena kartu
  dan detail sudah memakai resolver bersama.

**Acceptance (D3):** `tests/test_discovery_cover_resolve.py` menutup urutan
kunci, fallback provider, guard SSRF, route 200/400/404, dan larangan markup
poster ganda; `tests/test_poster_variants.py` menutup detail tanpa `srcset`.
Suite penuh hijau: **1.482 tes, 1.271 subtes**.

**Sisa D3b.** `paintFeedItem` masih menyusun baris sumber sendiri (stream,
cached/uncached, NZB) dan tiap detail masih merakit section aksi; pemindahan
itu menunggu D4 (registry unduhan) agar tidak menduplikasi dispatcher.

### 12.5 Unduh bersama dan registry kategori — Done (D4 + D4b, 2026-12-13)

**D4 (2026-12-13):** `static/ui/core/discovery/download.js` menjadi satu
registry permintaan unduhan. `downloadRequest(kind, spec)` mengembalikan
`{endpoint, body}`; pemanggil tetap mengirim lewat `api()` bersama sehingga
busy indicator, abort, dan request policy tidak berubah. Kind: `torrent`,
`usenet`, `webdl`, `webdl_link`, `webdl_hoster`, `local`.

- 15 titik panggilan dimigrasikan: baris rilis, baris sumber feed, WebDL detail
  adult/Indo, kartu adult/Indo, Finder Manual paste, stream analysis
  (TorBox/lokal), NZB/torrent adult, dan row stream feed.
- Aturan yang kini hanya ada di modul: `cache_mode` (usenet selalu uncached),
  `magnet` vs `nzb_url`/`nzb_indexer`/`nzb_item_id`, `category`, `metadata`,
  `subtitles`, `expected_filename`, seri (`series_title`/`season`/`episode`),
  `replace_media_id`, `delete_remote_on_replace`, dan **`poster_url` hanya
  bila HTTPS** (server mengunduh cover sendiri, jadi path proxy dibuang).
- `engine` lokal bersifat opsional: Indo paste membiarkan server memilih
  yt-dlp/aria2c dari hasil inspeksi, sedangkan stream analysis tetap mengirim
  pilihan pengguna. `convert_mp4` tetap didukung.
- Endpoint lama dan kategori klien masih tersisa di D4; D4b menutup keduanya
  tanpa mengubah URL.

**D4b (2026-12-13).** `discovery_sources.py` sekarang menjadi satu-satunya
tabel `source_key → kategori, gate, metadata, capabilities`, dan
`POST /api/download/submit` menjadi dispatcher bersama.

- Tabel berisi `mainstream`, `curated`, `curated_adult`, `adult_feed`,
  `adult_finder`, `manual`, `indo`, `indo_site`, dan lima selector Roxxy
  (`jav`, `english_adult`, `onlyfans`, `indo_movie`, `donghua`). Alias lama
  `main`/`extra` tetap dikenali; key tak dikenal tidak menghasilkan kategori
  dan tidak menyalakan gate.
- `prepare(payload)` hanya **mengisi** yang kosong: kategori eksplisit dari
  klien selalu menang, metadata tambahan bersifat aditif. Core submit
  (`_add_cached_payload`, `_adult_webdl_payload`, `_link_webdl_payload`,
  `webdl_service._webdl_submit`) memanggilnya, sehingga `source_key` cukup
  dikirim tanpa `category`.
- `capabilities` kartu Discovery kini berasal dari
  `discovery_sources.capabilities_for_item`; tabel hanya boleh **mencabut**
  channel, tidak menambah. `source_kind = "indo_site"` tetap selalu
  `{torbox:false, webdl:false, stream, local}`.
- `POST /api/download/submit` menerima body gabungan lama + `source_key`
  (+ `kind` opsional) dan memanggil core yang sama. `kind` tak dikenal
  ditolak `400`; tanpa `kind`, sumber yang mengizinkan WebDL dan membawa
  `url` dikirim sebagai WebDL, sumber `indo` sebagai `webdl_link`, sisanya
  torrent (default lama).
- Endpoint lama menjadi shim tipis: `api_torbox_add_cached`,
  `api_adult_webdl`, `api_adult_link_webdl`, dan `api_local_start` hanya
  meneruskan body ke `_add_cached_payload`, `_adult_webdl_payload`,
  `_link_webdl_payload`, dan `_local_start_payload`. Tidak ada URL yang
  berubah dan payload lama tetap jalan.
- Klien berhenti menebak kategori: `download.js` meneruskan `sourceKey`, dan
  pemanggil Roxxy/Adult/Indo mengirim `source_key` alih-alih tabel kategori
  lokal. `roxxyCategoryForSource` tidak lagi dipakai untuk submission.

**Acceptance D4:** `tests/test_discovery_download_registry.py` menutup tabel
endpoint vs route Flask (POST), field envelope torrent/usenet/WebDL/lokal,
aturan poster HTTPS-only, `category` khusus Indo, engine opsional, fallback
kind tak dikenal, dan larangan payload inline di `gui-v6.js`. Suite penuh
hijau: **1.490 tes, 1.308 subtes**.

**Acceptance D4b:** `tests/test_discovery_sources.py` menutup isi tabel,
alias, gate, metadata, `prepare` (isi vs pertahankan), kemampuan yang hanya
bisa dicabut, capability Indo, dispatcher untuk keenam kind, reject kind/body
tak dikenal, default kind, dan shim `add-cached`. Suite penuh hijau:
**1.553 tes, 1.344 subtes**.

### 12.6 Poster promise saat auto-add — Done (D5, 2026-12-13)

Envelope unduhan selalu membawa `poster: {url, source, status}`. Bila kosong,
`status = "pending"` dan worker import menjalankan resolusi 6 langkah sekali
sebelum menulis baris Library; bila tetap gagal, baris dibuat dengan
`poster_status="missing"` **dan** `poster_source` yang dapat di-retry dari
detail Library.

- `download_service.poster_promise(payload)` adalah satu-satunya penentu
  janji cover: hanya URL **HTTPS** yang diteruskan (path proxy `/api/...`
  dibuang), `source` diambil dari `poster_source` → `_metadataSource` →
  `_roxxySource`, dan URL kosong menjadi `pending`. Promise masuk ke envelope
  `canonicalize_request` dan dinaikkan ke payload oleh
  `attach_request_envelope`, sehingga kedua adapter (`add-cached` dan WebDL)
  meneruskannya tanpa aturan tambahan.
- `TORBOX_MONITOR.track(poster=...)` menyimpan promise di hint
  (`torbox_import_hints.metadata_json → poster`) dan memakai URL promise bila
  `poster_url` kosong.
- `torbox_sync._resolve_import_posters` berjalan **sebelum** transaksi tulis
  Library, hanya untuk baris baru dengan promise `pending` dan tanpa URL.
  Sukses menulis `poster_status="found"` + `poster_source` + `local_poster_path`;
  gagal menulis `"missing"` + `poster_source="none"` (dapat di-retry).
  Kategori `indo`/`indo_movie` dilewati karena covernya milik Roxxy.
- Promise yang membawa URL tetapi gagal disimpan saat import dicatat
  `missing` dengan sumbernya; hint lama tanpa promise tetap berperilaku
  seperti sebelumnya.

**Acceptance (D5):** `tests/test_discovery_poster_promise.py` menutup aturan
HTTPS, fallback `metadata.poster`, envelope + legacy payload, penyimpanan hint,
resolusi sekali (found/missing), larangan lookup Indo, dan wiring kedua
adapter; `tests/test_torbox_webdl.py` membuktikan payload
`pending`/`found` sampai ke monitor. Suite penuh hijau: **1.503 tes,
1.308 subtes**.

**Sisa D5b (selesai 2026-12-13).** Lihat 12.1: `discovery_catalog.py` kini
dipakai ketujuh adapter, dan promise cover menjadi salah satu kolomnya.

### 12.7 Gate 18+ yang konsisten — Done (D6, 2026-12-13)

Server menandai maksud gate secara data: `curated_films.feeds_payload` memberi
`gate: true` pada setiap sub berkategori `english_adult` (main
`sexiest_all_time`, sub `sexiest_soft/hard/porn_db`). `renderCuratedFeeds`
menampilkan `adultGateNode("Film Kurasi 18+")` alih-alih katalog, dan
`loadCuratedItems` menolak melakukan fetch selama gate belum dikonfirmasi;
`approveAdultGate` memuat ulang sub aktif. `General Movies` dan Mesin Pencari
Film tetap terbuka. Gate tetap keputusan klien (localStorage), bukan consent
server; tab dewasa lain tidak berubah.

**Acceptance terpenuhi:** memilih Film Kurasi tanpa konfirmasi 18+ tidak
memuat sub dewasa; `tests/test_gui_v6_contract.py`
(`test_curated_adult_subcategory_carries_the_18_gate`) dan
`tests/test_curated_films.py` menutup flag per kategori.

### 12.8 Nama ganda dan sort yang menyesatkan — Done (D6, 2026-12-13)

- Feed Rotten Tomatoes kini `rt_sexiest_all_time` (`adult_feeds.FEEDS`,
  `movie_feeds.FEED_ID`, `MOVIE_FEED_ID` di GUI); id lama
  `sexiest_all_time` tetap di `FEED_ALIASES` agar klien/bookmark lama tidak
  404, tetapi tidak lagi diiklankan. `sexiest_all_time` sekarang hanya berarti
  kurasi dewasa di Film Kurasi.
- Kategori publik feed diambil dari definisi feed (`category`), bukan dari
  id yang dipanggil, sehingga alias tidak bisa berubah menjadi kategori adult.
- Pengurutan ulang ukuran hanya terjadi bila mode `size` aktif **dan** penyedia
  menawarkannya (`adultProviderModes`); mode popular/new/top_rated dan hasil
  torrent memakai urutan server (seeds lalu rasio), sesuai label UI.

**Acceptance terpenuhi:** tidak ada dua arti untuk satu id feed; label sort
dan urutan data sama; tes menutup alias, kategori, gate, dan `sizeSort`
(`test_adult_feed_keeps_server_order_unless_size_mode`,
`test_legacy_sexiest_all_time_key_is_an_alias`).

### 12.9 Smart Indo Finder: situs tanpa TorBox/WebDL — Done (D7, 2026-12-13)

Hasil dari katalog situs Indo (`source_kind = "indo_site"`) adalah halaman
situs, bukan magnet/NZB, dan hostnya tidak dapat diunduh oleh TorBox hosted.

- Server menyatakan capability lewat `webdl: "unsupported"` +
  `webdl_supported: false` di `indo_sites._item` dan `indo_sites.detail`;
  `adult_indo_finder._decorate` menormalkan ulang setiap baris situs dan
  `_source_summary` membawa `source_kind` sehingga daftar "juga di" tidak
  menampilkan tag WebDL untuk situs.
- `indoCard` memakai `isSitePage` dan tidak merender badge WebDL maupun tombol
  kirim; kartu juga tidak lagi memuat tombol "Halaman rilis" atau daftar
  "Juga di" — keduanya pindah ke detail. `paintIndoSiteDetail` hanya menyisakan
  tautan halaman, pemutar, dan unduhan lokal; cover detail memakai urutan yang
  sama dengan kartu (`thumb` dulu) agar auto-add menyimpan cover yang tampil.
  `indoPasteNode` menyembunyikan tombol kirim kecuali
  `hoster_supported === true`.
- `/api/adult/link/webdl` menolak host yang tidak ada di daftar hoster TorBox
  dengan 400 dan pesan yang jelas (tidak ada kegagalan senyap di monitor).
- Torrent dan NZB dari pencarian Indo (bukan `indo_site`) tetap boleh dikirim
  ke TorBox; jalur capability-nya tidak berubah.

**Acceptance terpenuhi:** tidak ada tombol atau badge TorBox/WebDL pada item
`indo_site` di kartu, detail, maupun tempel-tautan
(`test_indo_site_cards_never_offer_torbox`, `test_indo_site_cards_never_advertise_webdl`,
`test_webdl_endpoint_rejects_unknown_hoster`); pemutar dan unduhan lokal tetap
berfungsi.

### 12.10 Proxy cover wajib di seluruh permukaan dewasa — Done (kartu + detail D1/D3; banner/registry/Roxxy D8)

ISP pengguna memblokir host Discovery dewasa (DNS sinkhole / halaman blokir).
Browser karena itu tidak boleh memuat cover langsung; semua gambar harus lewat
`/api/discover/poster-proxy`, yang sudah memiliki DoH pin, cache harian, batas
ukuran, dan validasi redirect. Masalahnya bukan endpoint, melainkan permukaan
yang masih mem-bypass:

| Permukaan | Bukti | Perilaku sekarang |
| --- | --- | --- |
| Detail feed/kurasi | `gui-v6.js:7542-7557` | `displayImageUrl` hanya memproksikan `film-adult.video` |
| Poster film di detail | `:7608-7627` | URL mentah, tanpa proxy |
| Kartu registry situs | `:4087-4098` | `site.cover_url` mentah |
| Banner situs aktif | `:4889-4908` | `site.cover_url` mentah |
| Detail Film & Serial | `:2948` | URL mentah (AniList) |
| Kartu Roxxy | `:8842` | `item.poster` mentah |

Aturan:

- Satu helper `coverAttrs(url, {proxy})` dipakai semua `<img>`: TMDb tetap
  `srcset` langsung (tidak diblokir), **semua host lain diproksikan**, dan
  tidak ada lagi `src` eksternal mentah di permukaan dewasa/Indo/Finder/Roxxy.
- `resolveCover()` dari 12.2 menjadi satu-satunya jalan mendapatkan URL cover;
  bypass dihapus, bukan ditambal per layar.
- Server tetap memakai DoH pin dan retry untuk host sinkhole; host yang
  terdaftar di `TBH_PINNED_HOSTS` (default `film-adult.video`) diperluas sesuai
  situs yang dipakai katalog, dan `TBH_POSTER_HOST_ALLOWLIST` tetap opsional.
- Cache proxy menyimpan per URL (bukan per tab), sehingga cover yang sama
  tidak diambil ulang di Home/Discovery/Finder.
- Tes penjaga: (a) tidak ada `img[src^="http"]` pada render permukaan adult,
  (b) host ter-pin dilayani lewat DoH, (c) host privat/metadata ditolak 403,
  (d) cache hit tidak melakukan request keluar.

**Status D1/D3/D8.** Semua kartu (adult, feed/kurasi, finder, Indo, Film &
Serial, Trakt, Top 10, Library, Serial, tempel Indo) dan **semua poster detail**
(Film & Serial, Kurasi, Adult, Finder, Indo, Roxxy, Library) sudah lewat
`coverAttrs()`/`coverSrc()` → proxy. D8 menutup `<img>` di luar kartu/detail:
kartu registry situs, banner situs aktif, kartu Roxxy (`v6-poster-card`), dan
`relatedCard`; `proxiedImage` lokal dihapus. Payload WebDL Roxxy kini mengirim
URL HTTPS mentah, bukan path proxy, agar server dapat mengunduh cover.

**Catatan batas.** Proxy ini untuk **gambar**. Pemutaran media langsung tetap
memakai URL stream apa adanya (opsi VLC/MPV/lokal tetap tersedia); membuat
proxy video penuh adalah pekerjaan terpisah karena menyangkut bandwidth.

### 12.11 Urutan eksekusi dan bukti

| Tahap | Isi | Prasyarat | Bukti selesai |
| --- | --- | --- | --- |
| D1 | 12.2 cover + kartu (10 permukaan) | — | **Done 2026-12-13**: `tests/test_discovery_core_contract.py`; tidak ada markup `v6-card__media` di permukaan |
| D1b | Keluarga `v6-poster-card` (Roxxy) dan `v6-related-card` | D1 | **Done 2026-12-13**: keduanya `coverImage(coverAttrs(...))` + badge Library; `tests/test_discovery_core_contract.py`, `tests/test_gui_v6_contract.py` |
| D2 | 12.3 katalog | D1 | **Done 2026-12-13**: `core/discovery/catalog.js`; urutan/empty/paging/provider dijaga tes |
| D3 | 12.4 detail + Cari cover | D1 | **Done 2026-12-13**: `core/discovery/detail.js`; `tests/test_discovery_cover_resolve.py` |
| D4 | 12.5 unduh + registry | D2, D3 | **Done 2026-12-13**: `core/discovery/download.js` + `discovery_sources.py`; `POST /api/download/submit`; endpoint lama jadi shim; `tests/test_discovery_download_registry.py`, `tests/test_discovery_sources.py` |
| D5 | 12.6 poster promise (+ 12.1) | D4 | **Done 2026-12-13 (D5b)**: `discovery_catalog.py` menormalkan tujuh adapter (`id`, `poster`, `library_state`, `capabilities`); `tests/test_discovery_catalog.py`. Promise cover: `download_service.poster_promise`, `torbox_sync._resolve_import_posters` |
| D6 | 12.7 gate + 12.8 nama/sort | D2 | **Done 2026-12-13**: gate per sub (`gate: true`), `rt_sexiest_all_time` + alias, sort hanya mode `size` |
| D7 | 12.9 Indo tanpa TorBox/WebDL | D3, D4 | **Done 2026-12-13**: payload `webdl: "unsupported"` untuk `indo_site`, kartu/detail/paste tanpa jalur TorBox, route menolak host non-hoster |
| D8 | 12.10 proxy cover seluruh permukaan dewasa | D1 | **Done 2026-12-13**: registry, banner, Roxxy, `relatedCard` via `posterAttrs`/`coverSrc`; `proxiedImage` dihapus; WebDL Roxxy kirim URL mentah |

Aturan: setiap tahap harus lulus suite penuh dan tidak boleh menambah
duplikasi baru. `TMH_UI_INVENTORY.md` dan `TMH_UI_CONTRACT.md` diperbarui pada
tahap yang mengubah boundary atau payload.

## Fase 13 - Discovery Contract End-to-End (E1-E5 done 2026-12-14)

Fase 12 menyatukan bentuk data dan markup kartu, tetapi dua ujung kontraknya
masih terbelah: klien belum membaca `capabilities` server, Film & Serial masih
mengirim `library_state = "unknown"`, dan klien masih menembak lima endpoint
unduhan lama walau semuanya sudah shim.

Rencana lengkap, kondisi kode saat ini, dan acceptance per paket ada di
[`TMH_FASE13_PLAN.md`](TMH_FASE13_PLAN.md).

| Paket | Isi | Bergantung pada | Status |
|---|---|---|---|
| E1 | Klien membaca `capabilities` server (izin aksi, bukan label) | — | **Done** (`2026-12-14`) |
| E2 | Anotasi Library server untuk `/api/discover` | E1 (opsional) | **Done** (`2026-12-14`) |
| E3 | Klien memakai `POST /api/download/submit` | E1, E2 | **Done** (`2026-12-14`) |
| E4 | Panel kesehatan cover + metrik proxy (read-only) | — (paralel) | **Done** (`2026-12-14`) |
| E5 | Pembersihan simbol mati (`CAPABILITY_KEYS`, `posterAttrs`, `roxxyCategoryForSource`) | E1-E3 | **Done** (`2026-12-14`) |

E1 detail: `capabilitiesOf()`/`canSendTorbox()`/`canSendWebdl()`/`canStream()`/
`canDownloadLocal()` live in `static/ui/core/media-contract.js`; the four
Discovery cards and the adult/feed detail sheets read them instead of
`webdl === "ok" || webdl === "conditional"`. `canSendWebdl()` falls back to the
old rule for rows without `capabilities`, and `WEBDL_SENDABLE` is asserted to
match `discovery_sources._WEBDL_SENDABLE`. Contract test:
`tests/test_discovery_capabilities_ui.py`.

E2 detail: `api_discover` runs `annotate_title_library(normalized, category)`
before writing `_DISCOVER_CACHE`, and the cache key is prefixed `v2:` so old
entries without annotation are not served. Client: `discoveryBadgeNode`,
`discoveryStatusNode`, and the "hide Library" filter read an annotated
`in_library`/`was_in_library` first; the local index stays the fallback for
negatives (it can match `tmdb_id`/series where the server matcher is
title-scoped). Tests: `DiscoverLibraryStateTests` in
`tests/test_discovery_catalog.py` and `DiscoveryLibraryAnnotationTests` in
`tests/test_discovery_core_contract.py`.

E3 detail: `DOWNLOAD_ENDPOINTS` in `static/ui/core/discovery/download.js` names
only `submit: "/api/download/submit"`; every builder writes an explicit `kind`
(`torrent`, `usenet`, `webdl`, `webdl_link`, `webdl_hoster`, `local`) and
`webdlHosterRequest()` also carries `provider`/`provider_id` for the Roxxy
forms. The GUI cards/detail sheets, both Roxxy WebDL forms, the Manual Finder
send action, and the Series "+ TorBox" buttons call those builders, so no
client file names an old download route. Server routes stay as shims.
`tests/test_discovery_download_registry.py` pins the single-endpoint table,
per-kind `kind` fields, and the absence of legacy literals; `DispatcherTests`
in `tests/test_discovery_sources.py` covers the six kinds.

E4 detail: the poster proxy increments in-memory hit/fetch/error counters
(global and per host) without touching the DB. `GET
/api/discovery/cover/health` returns the three Library buckets from
`media_items.poster_status`, at most 20 `missing` rows (id, title, status
only), the proxy counters, and the existing `retry_endpoint` template. The
Settings panel is read-only apart from calling
`POST /api/media/<id>/poster/retry`. `tests/test_discovery_cover_health.py`
pins the payload keys, the counter wiring, and the no-URL-leak rule.

E5 detail: `discovery_catalog.py` lost its unused `CAPABILITY_KEYS` and
`_WEBDL_SENDABLE` copies; `gui-v6.js` lost the `posterAttrs()` alias and calls
`coverAttrs()` directly (the context objects no longer pass an unused
`posterAttrs`). `roxxyCategoryForSource()` stays because it feeds the Roxxy
WebDL `category`, not a label. No output changed.

Fase 13 tidak menambah fitur pengguna selain panel read-only E4, dan tidak
mengubah URL, skema database, atau gate 18+.

## Dependency and sequencing rules

- Fase 1 harus mendahului refactor besar pada Fase 3–7.
- ~~Fase 5 harus selesai sebelum `templates/roxxy.html` dihapus~~ —
  terpenuhi (2026-12-12): Fase 5 Done, aset dihapus di Fase 9 Slice F.
- Fase 8 harus selesai sebelum menyatakan seluruh UI operation contract selesai.
- Fase 9 tidak boleh dimulai hanya karena route lama sudah redirect.
- Fase 11.3 (kosakata status) harus mendahului 11.4, 11.6, 11.10, dan 11.11;
  jangan mulai UI subtitle atau job sebelum label/tone/hint seragam.
- Fase 11.1 dan 11.2 boleh berjalan paralel karena tidak menyentuh modul yang
  sama; 11.4 dan 11.5 juga paralel setelah 11.3 selesai.
- Setiap perubahan route, table, migration, atau module boundary harus
  memperbarui dokumentasi arsitektur terkait.
- Fase 12 tidak boleh dimulai sebelum Fase 11 selesai (terpenuhi 2026-12-13)
  dan sebelum inventaris Discovery diperbarui; 12.2 mendahului 12.3–12.4
  karena keduanya memakai `discoveryCard`/`resolveCover`. 12.1 dan 12.6
  dikerjakan setelah 12.5 agar envelope unduh sudah seragam.

## Definition of Done

Sebuah fase dianggap selesai hanya jika:

1. Implementasi selesai di v6.
2. Tidak ada duplicate implementation baru.
3. Contract test tersedia.
4. Error/loading/cancel/accessibility telah diperiksa.
5. Dokumentasi dan route/module map diperbarui.
6. Test suite terkait lulus.
7. Tidak ada perubahan destructive pada database tanpa migration safety.
