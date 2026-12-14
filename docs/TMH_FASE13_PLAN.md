# Fase 13 — Discovery Contract End-to-End (Rencana)

> Status: **E1–E5 Done (2026-12-14)**. Ditulis 2026-12-14.
> Prasyarat: Fase 11 dan Fase 12 (D1–D8 + D1b/D4b/D5b) selesai; suite penuh
> hijau **1.553 tes / 1.345 subtes** pada `fb9d9a8`; setelah E1–E5,
> **1.590 tes** (`python -m unittest discover -s tests`).
>
> Baca `docs/AI_INSTRUCTIONS.md` dan `docs/TMH_DISCOVERY_INVENTORY.md` lebih
> dulu. Dokumen ini hanya merencanakan pekerjaan, bukan mengganti aturan kerja.

## Latar belakang

Fase 12 menyatukan **bentuk data** dan **markup kartu** Discovery, tetapi dua
ujung kontrak masih terbelah:

1. Server mengirim `capabilities{torbox, webdl, stream, nzb, local}` untuk
   setiap baris, namun UI masih memutuskan tombol dari `item.webdl` dan
   `source_kind === "indo_site"` tersebar di beberapa renderer.
2. Server menormalkan `library_state` untuk enam permukaan, tetapi Film &
   Serial (`/api/discover`) masih mengirim `unknown`; badge-nya dihitung klien
   lewat `discoveryGlobalLibraryMatch` + indeks tombstone.
3. Dispatcher `POST /api/download/submit` dan `discovery_sources.py` sudah ada,
   tetapi klien masih memanggil lima endpoint lama walaupun semuanya sudah jadi
   shim.

Fase 13 menutup ketiganya supaya satu kontrak Discovery berlaku dari database
sampai tombol, lalu menambah observability cover dan membersihkan sisa
duplikasi. **Tidak menambah fitur baru bagi pengguna** selain panel kesehatan
cover (E4) yang eksplisit diminta untuk observability.

## Prinsip

- Perubahan aditif dan kompatibel: payload/endpoint lama tetap jalan sampai
  seluruh pemanggil pindah; tidak ada URL yang berubah.
- Satu aturan per sumbu: capability dibaca dari `item.capabilities`, kategori
  dari `discovery_sources.py`, cover dari `coverUrlFrom`/`coverAttrs`.
- Setiap work package menambah contract test dan harus lulus suite penuh
  sebelum lanjut.

## Work packages

### E1 — Klien membaca `capabilities` server

> **Status: Done (2026-12-14).** Helper ada di `static/ui/core/media-contract.js`
> (`capabilitiesOf`, `canSendTorbox`, `canSendWebdl`, `canStream`,
> `canDownloadLocal`), `gui-v6.js` memakai `canSendWebdl()` di `adultCard`,
> `finderCard`, `indoCard`, `paintAdultDetail`, dan `paintFeedItem`. Tes:
> `tests/test_discovery_capabilities_ui.py` (15 tes) plus assert yang diperbarui
> di `tests/test_gui_v6_contract.py`. Suite penuh **1.571 tests OK**.

**Tujuan:** keputusan "bisa kirim TorBox/WebDL/stream/lokal" hanya dari
`item.capabilities`, bukan dari string provider.

**Kondisi sekarang** (`static/ui/gui-v6.js`):
- `3813/3815`, `5576/5578`: `const isSitePage = item.source_kind === "indo_site";`
  lalu `canSend = !isSitePage && item.page_url && (webdl === "ok" || webdl === "conditional")`.
- `4141`: pola yang sama tanpa guard `isSitePage`.
- `5950/5951`, `7536/7537`: detail adult memakai `webdlState`/`canWebdl`.
- `static/ui/components/source-display.js:64` baru membaca
  `card.capabilities?.browser`; channel lain tidak dipakai.

**Perubahan:**
- Tambah helper bersama di `static/ui/core/media-contract.js` (sudah punya
  `normalize*` dan `capabilities`):
  ```js
  export function canSendTorbox(item) { return Boolean(capabilitiesOf(item).torbox); }
  export function canSendWebdl(item)  { return Boolean(capabilitiesOf(item).webdl); }
  export function canStream(item)     { return Boolean(capabilitiesOf(item).stream); }
  export function canDownloadLocal(item) { return Boolean(capabilitiesOf(item).local); }
  ```
  `capabilitiesOf(item)` mengembalikan `item.capabilities` bila ada; bila tidak
  (endpoint lama tanpa normalisasi), jatuhkan ke turunan lama
  (`webdl === "ok" | "conditional"`, `source_kind !== "indo_site"`, `page_url`)
  supaya tidak ada regresi selama migrasi.
- Ganti `canSend`/`canWebdl` di renderer kartu dan detail (`adultCard`,
  `feedCard`, `finderCard`, `indoCard`, `paintAdultDetail`, `openFeedItem`)
  dengan helper di atas.
- Badge teks WebDL (`3495`, `5952`) tetap boleh membaca `webdl` untuk label;
  yang dipindah hanya **izin aksi**. Hanya label positif (`WebDL`, `WebDL?`)
  yang tampil di kartu katalog; pesan "Website ini tidak didukung TorBox
  WebDL" hanya di kartu sumber panel unduhan (`capabilityNote`), dan tombol
  WebDL detail disembunyikan bila host tidak didukung.
- `isSitePage` boleh tetap dipakai untuk label/atribut, bukan untuk izin.

**Acceptance:**
- `tests/test_discovery_core_contract.py`: blok `adultCard`/`feedCard`/
  `finderCard`/`indoCard` tidak lagi memuat
  `webdl === "ok" || webdl === "conditional"`; memakai `canSendWebdl(`.
- `tests/test_gui_v6_contract.py`: `source-display.js` tetap satu sumber untuk
  pesan dukungan; tambahkan assert helper capability.
- Tes baru `tests/test_discovery_capabilities_ui.py` (atau perluas
  `test_discovery_catalog.py`) memverifikasi: baris `indo_site` → WebDL false,
  baris `adult_feed` dengan `webdl: "ok"` → true, baris tanpa
  `capabilities` → fallback lama.
- Suite penuh hijau.

**Risiko:** endpoint lama mengirim `webdl: "unsupported"` (Indo) — fallback
harus memperlakukan nilai itu sebagai false. Mitigasi: helper menganggap
hanya `ok`/`conditional` sebagai sendable, sama seperti
`discovery_sources._WEBDL_SENDABLE`.

### E2 — Anotasi Library untuk Film & Serial

> **Status: Done (2026-12-14).** `api_discover` memanggil
> `annotate_title_library(normalized, category)` sebelum menulis cache, dan
> cache key memakai prefix `v2:`. Klien mendahulukan `library_state`
> `in_library`/`was_in_library` di `discoveryBadgeNode`, `discoveryStatusNode`,
> dan filter "sembunyikan Library"; indeks lokal tetap fallback untuk negatif
> karena bisa mencocokkan `tmdb_id`/series yang tidak dicakup pencocok judul
> server. Tes: `DiscoverLibraryStateTests` (4) +
> `DiscoveryLibraryAnnotationTests` (3). Suite penuh **1.578 tests OK**.

**Tujuan:** `/api/discover` mengirim `library_state` nyata, sehingga badge
ketujuh permukaan punya arti yang sama dan klien tidak perlu menebak.

**Kondisi sekarang:** `routes_discovery.api_discover` tidak memanggil
`annotate_*`; `discovery_catalog.library_state_for` mengembalikan `unknown`.
Klien memakai `discoveryGlobalLibraryMatch()` + `discoveryTombstoneIndex()`
(`gui-v6.js:574`, `:639`) untuk tiga keadaan.

**Perubahan:**
- Di `api_discover`, setelah `catalog.normalize_items(...)`, panggil
  `adult_service.annotate_title_library(normalized, category)`; kategori baris
  berasal dari `item["category"]` (sudah diisi `/api/discover`).
- Anotasi dilakukan **sebelum** baris masuk `_DISCOVER_CACHE` supaya cache hit
  mengembalikan bentuk yang sama (sudah menjadi aturan D5b).
- Naikkan versi cache (`cache_key` prefix `v2:`) agar entri lama tanpa
  anotasi tidak dipakai ulang setelah deploy.
- Klien: `discoveryStatusNode`/`discoveryBadgeNode` mendahulukan
  `item.library_state` bila ada; indeks tombstone hanya fallback untuk baris
  tanpa anotasi. Jangan hapus indeks tombstone pada E2 ini (masih dipakai
  permukaan lain sampai E1/E2 stabil).

**Acceptance:**
- Tes baru di `tests/test_discovery_catalog.py` atau
  `tests/test_discovery_library_state.py`: `/api/discover` dengan baris
  `general_movie` yang cocok di Library → `library_state = "in_library"`,
  tombstone → `"was_in_library"`, tidak ada match → `"not_in_library"`.
- Cache hit mengembalikan `library_state`, bukan `unknown`.
- `tests/test_discovery_core_contract.py` membuktikan klien mendahulukan
  `library_state`.

**Risiko:** pencocokan judul terlalu longgar untuk katalog besar. Mitigasi:
pakai aturan `annotate_title_library` yang sudah dipakai Film Kurasi (tmdb_id/
anilist_id lebih dulu, lalu judul+tahun dengan batas minimal yang sama), dan
jangan menambah heuristik baru.

### E3 — Klien memakai `POST /api/download/submit`

> **Status: Done (2026-12-14).** `DOWNLOAD_ENDPOINTS` hanya berisi
> `submit: "/api/download/submit"`; keenam builder menulis `kind` eksplisit dan
> `webdlHosterRequest()` meneruskan `provider`/`provider_id` untuk form Roxxy.
> `gui-v6.js` (termasuk dua form WebDL Roxxy), `views/finder-manual.js`, dan
> `views/series-entry.js` memakai builder bersama; tidak ada lagi literal
> `api("/api/torbox/..."` di klien. Route lama tetap shim. Tes:
> `test_discovery_download_registry.py` (tabel endpoint tunggal, `kind` per
> builder, tanpa literal lama) + `DispatcherTests` (6 kind). Suite penuh
> **1.590 tests OK**.

**Tujuan:** satu endpoint unduhan dari klien; kategori/gate sepenuhnya server.

**Kondisi sekarang:** `static/ui/core/discovery/download.js` masih menembak
`/api/torbox/add-cached`, `/api/adult/webdl`, `/api/adult/link/webdl`,
`/api/torbox/webdl/add`, `/api/roxxy/local/start`. Server sudah punya
dispatcher dan semua endpoint lama sudah shim (`routes_downloads.py`).

**Perubahan:**
- Tambah `submit: "/api/download/submit"` di `DOWNLOAD_ENDPOINTS` dan buat
  `downloadRequest()` selalu mengembalikan endpoint dispatcher; `kind` ikut
  ditulis ke body.
- Keenam builder (`torboxRequest`, `webdlPageRequest`, `webdlLinkRequest`,
  `webdlHosterRequest`, `localRequest`) tetap ada sebagai penyusun field,
  tetapi semuanya mengarah ke dispatcher.
- Pastikan field yang dibaca dispatcher lengkap: `kind`, `source_key`,
  `magnet`, `nzb_url`/`nzb_indexer`/`nzb_item_id`, `url`, `title`, `category`,
  `metadata`, `subtitles`, `expected_filename`, seri, `poster_url`,
  `replace_media_id`, `delete_remote_on_replace`, `stream`/`meta`/`engine`/
  `convert_mp4`.
- Hapus konstanta endpoint lama dari modul klien; **jangan** hapus route
  server (tetap shim untuk klien lama/addon).

**Acceptance:**
- `tests/test_discovery_download_registry.py` diperbarui: `DOWNLOAD_ENDPOINTS`
  hanya berisi dispatcher; `downloadRequest(kind)` menulis `kind` + `source_key`.
- Tes baru/berlanjut memastikan `POST /api/download/submit` menangani keenam
  kind (sudah ada di `tests/test_discovery_sources.py::DispatcherTests`).
- `gui-v6.js` tidak lagi memuat literal `api("/api/torbox/add-cached"`,
  `api("/api/adult/webdl"`, dst.

**Risiko:** `webdl` vs `webdl_link` salah peta di dispatcher. Mitigasi: klien
selalu mengirim `kind` eksplisit (tidak mengandalkan default server), dan
dispatcher menolak kind tak dikenal dengan 400.

### E4 — Kesehatan cover + metrik proxy

> **Status: Done (2026-12-14).** Proxy menghitung `hits`/`fetches`/`errors`
> per host di memori (tanpa DB); `GET /api/discovery/cover/health`
> mengembalikan `{ok, library, items, proxy, retry_endpoint}` dan Settings
> menampilkan panel read-only dengan tombol retry ke endpoint lama. Tes:
> `tests/test_discovery_cover_health.py` (shape, counter, tanpa URL). Suite
> penuh **1.590 tests OK**.

**Tujuan:** regresi cover terlihat sebagai angka, bukan ditemukan lewat
screenshot; baris `missing` bisa di-retry.

**Perubahan:**
- `routes_discovery.py` poster-proxy (`:686`): tambah penghitung proses
  (hit cache / fetch / error, per host) di memori, dibaca lewat endpoint baru
  `GET /api/discovery/cover/health` (read-only). Jangan menambah penulisan DB.
- Endpoint mengembalikan:
  ```json
  {"ok": true,
   "library": {"found": 0, "pending": 0, "missing": 0},
   "proxy": {"hits": 0, "fetches": 0, "errors": 0, "hosts": {}},
   "retry_endpoint": "/api/media/<id>/poster/retry"}
  ```
  Hitungan `library` dipetakan dari `media_items.poster_status` yang sudah ada
  (`found`/`manual` → `found`; `not_checked` → `pending`; `missing`/`invalid_url`/
  `invalid_image`/`unreachable`/`load_error` → `missing`), dibaca read-only.
  `retry` memakai endpoint yang sudah ada (`POST /api/media/<id>/poster/retry`,
  `routes_media.py`), tidak membuat jalur kedua.
- UI: panel kecil di Settings/Intelligence (read-only) — jumlah per status,
  daftar baris `missing` (maks 20) dengan tombol retry yang memanggil endpoint
  lama.
- Tidak ada perubahan pada kebijakan SSRF/DoH proxy.

**Acceptance:**
- `tests/test_discovery_poster_promise.py`/tes baru: endpoint mengembalikan
  key yang stabil, hitungan naik setelah proxy dipakai (mock), dan tidak
  membocorkan URL internal.
- Kontrak UI: panel membaca endpoint yang sama, tanpa fetch host luar.

**Risiko:** scope membesar menjadi dashboard baru. Mitigasi: read-only,
maks 20 baris, tanpa chart.

### E5 — Pembersihan sisa duplikasi

> **Status: Done (2026-12-14).** `discovery_catalog.py` tidak lagi menyimpan
> `CAPABILITY_KEYS`/`_WEBDL_SENDABLE`; `gui-v6.js` memakai `coverAttrs()`
> langsung (alias `posterAttrs()` dihapus, termasuk dari context object).
> `roxxyCategoryForSource()` dipertahankan karena mengisi `category` WebDL
> Roxxy. `docs/assets/TMH-*.png` sudah ter-commit bersama E1.

**Tujuan:** menghapus aturan mati tanpa mengubah perilaku.

- `discovery_catalog.py`: `CAPABILITY_KEYS` dan `_WEBDL_SENDABLE` sudah tidak
  dipakai (logika pindah ke `discovery_sources.py`) — hapus.
- `gui-v6.js`: `posterAttrs()` kini hanya alias `coverAttrs()` (definisi
  `:7288`, delapan pemakai). Ganti pemakai dengan `coverAttrs` langsung lalu
  hapus alias, atau pertahankan bila masih nyaman sebagai nama domain.
- `roxxyCategoryForSource()` tinggal satu pemakai (`:9142`, label UI). Bila
  memang hanya untuk label, ganti dengan `ROXXY_SOURCE_LABELS`; jika tidak,
  biarkan dan catat alasannya.
- `docs/assets/TMH-*.png`: putuskan di-commit atau masuk `.gitignore`
  (jangan biarkan untracked selamanya).

**Acceptance:** `grep` tidak menemukan simbol mati; suite penuh hijau; tidak
ada perubahan output.

## Urutan dan ketergantungan

| Urutan | Paket | Bergantung pada | Kenapa |
|---|---|---|---|
| 1 | E1 | — | Menutup aturan capability; aman karena server sudah mengirim field |
| 2 | E2 | E1 (opsional) | Anotasi server; klien fallback tetap ada |
| 3 | E3 | E1/E2 | Dispatcher butuh `source_key` yang konsisten |
| 4 | E4 | — | Paralel, read-only |
| 5 | E5 | E1–E3 | Setelah pemakai `posterAttrs`/kategori stabil |

E4 boleh dikerjakan kapan saja; E5 paling akhir agar tidak menghapus simbol
yang masih dipakai saat migrasi.

## Verifikasi

```powershell
cd C:\Users\Imaulana\Projects\TorBoxMediaHub
$env:PYTHONPATH="tests;"
py -m pytest tests/test_discovery_sources.py tests/test_discovery_catalog.py `
  tests/test_discovery_core_contract.py tests/test_discovery_download_registry.py `
  tests/test_discovery_cover_resolve.py tests/test_gui_v6_contract.py -q
py -m pytest tests -q
```

Baseline saat dokumen ini ditulis: **1.553 passed, 1.345 subtests**.

## Definition of Done (per paket)

1. Implementasi v6 selesai, tanpa endpoint/URL baru kecuali E4.
2. Tidak ada duplikasi aturan baru; sumber tunggal diperbarui.
3. Contract test menutup perilaku baru dan perilaku lama yang harus tetap.
4. Error/empty/loading/aksesibilitas diperiksa untuk UI yang berubah.
5. `docs/TMH_DEVELOPMENT_ROADMAP.md`, `docs/TMH_DISCOVERY_INVENTORY.md`, dan
   `docs/AI_INSTRUCTIONS.md` diperbarui bila boundary berubah.
6. Suite penuh hijau sebelum commit; commit + push hanya dengan persetujuan.

## Di luar cakupan

- Feed/Prowlarr/Cardigann ala Mediarium (TMH tetap memakai Feeds Mandiri).
- Proxy video penuh (bukan hanya cover).
- Perubahan skema database; E4 hanya membaca kolom `poster_status` yang ada.
- Migrasi provider baru atau perubahan gate 18+.
