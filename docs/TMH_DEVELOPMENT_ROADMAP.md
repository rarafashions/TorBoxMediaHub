# TMH Development Roadmap

Status: **active**  
Owner: TorBox Media Hub  
Related contract: [`TMH_UI_CONTRACT.md`](TMH_UI_CONTRACT.md)

Dokumen ini adalah rencana pengembangan utama setelah konsolidasi GUI v6.
GUI v6 menjadi satu-satunya shell aplikasi aktif. Versi v2-v5, template
legacy, dan standalone Roxxy hanya dipertahankan sementara untuk kompatibilitas
dan tidak menerima fitur baru.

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

Status saat roadmap ini dibuat:

| Fase | Status |
| --- | --- |
| 0. Baseline dan inventory | Active |
| 1. UI/data foundation | Active |
| 2. Shell dan responsive layout | Planned |
| 3. Home dan Katalog | Active |
| 4. Your Videos | Active |
| 5. Roxxy parity | Active |
| 6. Discovery/adult/Indo | Active |
| 7. Trakt TV | Planned |
| 8. Async operations | Active |
| 9. Penghapusan legacy | Blocked |
| 10. Release quality gate | Planned |

## Fase 0 — Baseline dan inventory

### Scope

- Inventaris route Flask, template, asset, API, worker, dan tabel database.
- Tandai view sebagai native v6, bridge, legacy, atau kandidat penghapusan.
- Petakan seluruh dependency Roxxy:
  `roxxy_module.py`, `roxxy_download_engine.py`,
  `static/ui/views/roxxy-entry.js`, dan template lama.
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

### Aturan backend

- `media_items.unique_key` tetap menjadi idempotency key.
- JAV duplicate gate D2 tidak boleh dilewati.
- Manual metadata locks tetap bertahan.
- D3 tetap menggunakan `metadata_source='roxxy'`.
- Tidak ada perubahan schema tanpa backup, migration, dan test.

### Acceptance criteria

- `/roxxy` hanya compatibility redirect ke v6.
- Tidak ada iframe atau `render_template("roxxy.html")` pada runtime aktif.
- Semua fungsi Roxxy tersedia di v6.
- Template/bridge lama dapat dihapus setelah seluruh test dipindahkan.

## Fase 6 — Discovery, curated, adult, dan Indo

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

## Fase 8 — Async operation dan observability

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

Status fase ini **Blocked** sampai Roxxy parity dan v6 coverage selesai.

### Kandidat

- `templates/home_v2.html`
- `templates/home_v3.html`
- `templates/home_v4.html`
- `templates/home_v5.html`
- `templates/index.html`
- `templates/roxxy.html`
- CSS/JS legacy yang tidak lagi direferensikan
- route alias lama, bila compatibility window sudah berakhir

### Prosedur wajib

1. Cari semua production reference.
2. Cari semua test dan fixture reference.
3. Migrasikan test ke v6.
4. Tambahkan test yang membuktikan file/route tidak lagi dipakai.
5. Hapus secara bertahap.
6. Jalankan full suite dan manual smoke test.

## Fase 10 — Release quality gate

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
- Fase 5 harus selesai sebelum `templates/roxxy.html` dihapus.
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
