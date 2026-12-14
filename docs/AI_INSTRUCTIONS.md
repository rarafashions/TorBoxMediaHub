# Instruksi Kerja AI — TorBox Media Hub (TMH)

Dokumen ini **wajib dibaca seluruhnya sebelum mengubah file apa pun** di repositori ini.
Tujuannya: AI apa pun (baru atau pengganti) bekerja sistematis, output sesuai ekspektasi,
hemat token, dan **tidak menimbulkan regresi fatal** karena mengeksekusi perintah tanpa
pemahaman menyeluruh.

> **Pelajaran penting:** regresi fatal pernah terjadi ketika AI pengganti menjalankan
> perintah begitu saja tanpa memahami aplikasi secara utuh. Aturan #1 di bawah ada untuk itu.

---

## 1. Aturan #1 — Pahami dulu, baru eksekusi

Sebelum mengetik satu baris kode pun:

1. **Pahami permintaannya.** Jika ambigu atau berpotensi merusak (menghapus data, mengubah
   skema, mengganti perilaku yang sudah jalan), **tanya user dulu** — jangan menebak.
2. **Pahami lingkup modul yang tersentuh.** Baca file yang akan diubah dan file yang
   memanggilnya (`grep` nama fungsi/rute). Perubahan kecil di satu fungsi bisa mematahkan
   kontrak yang diandalkan modul lain atau tes kontrak.
3. **Muat skill `tbh-*` yang relevan** (tabel di bagian 6) sebelum menyentuh area tersebut.
4. **Baca dokumen status**: `docs/DEVELOPMENT_STATUS.md`, `docs/TMH_DEVELOPMENT_ROADMAP.md`,
   `docs/CHANGELOG.md` bagian `[Unreleased]`, dan `docs/HANDOFF.md` agar selaras dengan
   keadaan terakhir.
5. **Punya rencana uji.** Tentukan tes mana yang membuktikan perubahan Anda benar dan tes
   mana yang menjaga perilaku lama tetap utuh.

Dilarang: refactor besar-besaran, "perapian" yang tidak diminta, menghapus file/variabel
yang tidak Anda pahami, atau mengubah perilaku yang sudah dilindungi tes kontrak.

---

## 2. Peta aplikasi (ringkas — untuk orientasi, bukan pengganti membaca kode)

| Area | File utama | Catatan |
| --- | --- | --- |
| Entry & konstanta | `app.py` | `APP_VERSION = "v1.9"` sumber tunggal versi; tag git harus sama; v1.10 work remains unreleased |
| HTTP routes | `routes_*.py` (admin, adult, curated, discovery, media, movies, pages, playlists, smart, subtitle_quality, system, tasks, trakt) | Semua response `/api/*` memakai kontrak error JSON global |
| Database | `database_manager.py` | SQLite; skema dibuat lewat fungsi `migrate_*_schema` saat startup |
| Film Kurasi | `curated_films.py`, `routes_curated.py` | Parser offline + crawl incremental Porn DB |
| Mesin media | `classification_engine.py`, `metadata_engine.py`, `intelligence_service.py`, `link_resolver.py`, `manifest_policy.py`, `playlist_service.py` | Logika domain — ubah dengan hati-hati, ada tes klasifikasi emas |
| Adult stack | `adult_*.py`, `indo_*.py` | Banyak sub-sistem; jangan ubah satu tanpa cek pemanggil |
| Front-end | `static/ui/` (`gui-v6-entry.js` modul native, `gui-v6.js` fallback/bridge, `core/`, `views/`, `components/`), `templates/` | **Zero-framework, zero-CDN, offline**; pelajari pola yang ada, jangan masukkan dependensi |
| Tes | `tests/test_*.py` | Baseline penuh terbaru: **1.639 OK** (2026-12-14, Fase 13 E1-E5 + scroll lock + egress probe + pack series + curation, resumable sync + sync audit report, startup safety) |
| Dokumen | `docs/` | `CHANGELOG.md` wajib; `DEVELOPMENT_STATUS.md` + `HANDOFF.md` adalah status |

Prinsip arsitektur yang tidak boleh dilanggar:

- **UI tetap zero-framework, zero-CDN, offline-compatible.** Tidak ada React/Vue/CDN.
  `gui-v6.js` dipertahankan sebagai fallback; modul native di `static/ui/core/v6-*.js`
  dan bridge-nya terdaftar di `static/ui/core/v6-domains.js` (sumber kebenaran migrasi —
  daftar `native`/`bridges` harus cocok dengan perilaku entry module).
- **Angka katalog** berasal dari agregat server (`/api/bootstrap` → `get_telemetry_stats()`),
  bukan dari panjang halaman yang termuat di browser.
- **Cache-busting aset**: `ASSET_VERSION` = SHA-256 isi front-end; jangan kembali ke
  cache-buster manual per rilis. HTML selalu `no-store`.
- **Skema SQLite aditif**: tambahkan lewat fungsi `migrate_*_schema` / `ALTER TABLE ...
  ADD COLUMN` yang idempoten. Tidak ada `DROP`/rebuild destruktif tanpa persetujuan eksplisit.
- **Jaga perubahan yang sudah ada**: mulai dengan `git status --short` dan `git diff --stat`.
  Anggap semua perubahan working tree sebagai pekerjaan user; jangan reset, checkout,
  atau menimpa file yang tidak Anda buat.
- **Runtime aktif selalu v6**: `/` dan `/gui-v6` adalah shell utama. Route `/roxxy`
  dan aset standalone Roxxy (`templates/roxxy.html`,
  `static/ui/views/roxxy-entry.js`) sudah dihapus di Fase 9; Roxxy hidup di
  `gui-v6.js` + `views/roxxy-native-entry.js`/`roxxy-catalog.js`/`roxxy-playback.js`.
- **Kontrak operasi bersama**: gunakan `runAsyncAction()` untuk aksi tombol dan
  `createV6ApiClient()` untuk request. Pertahankan state `queued/running/completed/
  failed/cancelled`, `aria-busy`, timeout, retry read-only, dan cancellation.
- **Status provider bukan status Library**: cache/WebDL/provider health, Library state,
  dan operation state harus ditampilkan melalui vocabulary masing-masing. Jangan
  menggabungkan `cached`, `webdl_supported`, `in_library`, dan `operation_state`.
- **Umpan balik proses lambat (wajib)**: setiap proses API yang bisa memakan waktu
  lebih dari ~1 detik harus memberi tahu user apa yang sedang berjalan, bukan hanya
  spinner. Sebutkan tahapnya (mis. "Tahap 1: indexer publik", "Tahap 2:
  Prowlarr/Jackett"), tampilkan hasil yang sudah siap agar bisa langsung dipakai,
  dan pertahankan catatan status sampai proses selesai atau gagal. Bila satu proses
  lambat bisa dipisah, render bagian cepat lebih dulu lalu tambahkan bagian lambat.

---

## 3. Alur kerja wajib (per perubahan)

1. **Survei** — `grep`/`glob` dulu, lalu `read` hanya bagian yang perlu (`offset`/`limit`
    untuk file besar). Jangan membaca seluruh file besar jika hanya butuh satu fungsi.
2. **Rencana** — sebutkan file yang akan diubah dan alasannya, singkat. Jika menemukan
   bug di luar lingkup, catat dulu; jangan memperluas pekerjaan diam-diam.
3. **Edit terarah** — pakai edit string eksak, bukan menulis ulang seluruh file. Pertahankan
   gaya, penamaan, dan pola kode di sekitarnya.
4. **Tes bertingkat** — tulis/perbarui tes untuk perilaku baru; jalankan focused suite
   dulu, lalu full suite setelah kode stabil. Jangan menganggap static contract test
   cukup untuk bug runtime.
5. **Sintaks dan hygiene** — setelah mengubah JS: `node --check <file>`; jalankan
   `python -m py_compile` untuk modul Python yang berubah dan `git diff --check`.
6. **Smoke test web** — bila ada perubahan UI/routing, jalankan server lokal dan cek
   root/v6 alias, redirect compatibility, asset utama, dan endpoint yang disentuh.
   Ini bukan pengganti manual browser QA. Jangan menambahkan browser smoke test permanen
   tanpa permintaan user; catat keterbatasan automation bila browser tidak tersedia.
7. **Catat di `docs/CHANGELOG.md`** bagian `[Unreleased]` (Added/Changed/Fixed).
   Tidak ada pengecualian, termasuk perubahan kecil.
8. **Perbarui status** — jika milestone/fase berubah, selaraskan
   `DEVELOPMENT_STATUS.md` dan `TMH_DEVELOPMENT_ROADMAP.md`.
9. **Laporkan** — jelaskan perubahan, hasil tes, smoke test, dan hal yang perlu user review.

### Aturan encoding (penting di Windows)

- `static/ui/gui-v6.js` **memakai CRLF** — jaga agar tidak
  berubah. Periksa dengan menghitung baris tanpa `\r` (harus 0):
  ```powershell
  (Get-Content static\ui\gui-v6.js -Raw) -split "`n" | Where-Object { $_ -notmatch "`r$" } | Measure-Object
  ```
- `gui-v6-entry.js` memang LF sejak HEAD — itu bukan regresi.
- Jangan menulis ulang file CRLF dengan tool yang mengubah line ending.

---

## 4. Verifikasi (standar minim)

```powershell
$env:TBH_DATA_DIR="$env:TEMP\opencode\<nama-sesi>"; $env:PYTHONPATH="$PWD;tests"
python -m unittest discover -s tests
```

- Baseline terverifikasi pada checkpoint ini: **1.639 OK** (2026-12-14, setelah
  Fase 13 E1-E5 + egress probe + pack series + curation, resumable sync + sync audit report, startup safety; sebelumnya **1.553** pada `c5f2a58`). Jika jumlah turun atau ada
  failure yang bukan akibat perubahan Anda, **berhenti dan selidiki** — jangan
  "perbaiki" tes agar lolos dengan mengubah ekspektasinya.
- Catatan: exit code 1 dari PowerShell bisa muncul dari noise stderr, bukan kegagalan
  tes — baca ringkasan `OK`/`FAILED`-nya.
- Setelah mengubah file JS front-end: `node --check static\ui\<file>.js`.
- CI (`.github/workflows/ci.yml`) menjalankan suite yang sama otomatis pada setiap push ke
  `main` dan setiap pull request, di `ubuntu-latest` dan `windows-latest`. Kalau push Anda
  merah, baca log job — jangan mengandalkan run lokal saja.
- Tes kontrak yang sering jadi penjaga regresi: `test_gui_v6_contract.py`,
  `test_api_contract.py`, `test_catalog_totals.py`, `test_curated_films.py`,
  `test_bootstrap_pagination_stream.py`.
- Untuk perubahan Adult/Indo/Roxxy, tambahkan test provider/queue/player yang paling dekat;
  full suite wajib tetap offline dan provider network harus dimock.
- Untuk perubahan JavaScript, contract test Python memverifikasi string/route, tetapi
  manual browser tetap diperlukan untuk modal, focus, AbortController, player, dan layout.

---

## 5. Hemat token (wajib)

- **Baca terarah:** `grep` untuk menemukan lokasi, lalu `read` dengan `offset`/`limit`.
  Hindari `read` seluruh file >500 baris jika hanya butuh sebagian.
- **Edit, bukan rewrite:** gunakan edit string eksak; hindari `write` ulang file besar.
- **Jangan refetch:** jika suatu file sudah dibaca di percakapan ini dan belum berubah,
  jangan baca ulang — andalkan konteks yang ada.
- **Satu survei, bukan sepuluh:** gabungkan pencarian independen dalam satu putaran panggilan.
- **Tes bertingkat:** jalankan tes modul terkait saat iterasi; suite penuh cukup sekali
  setelah kode stabil. Setelah itu, edit dokumentasi saja tidak memerlukan full suite ulang.
- **Ringkas dalam melapor:** laporkan fakta dan angka, bukan tempel ulang isi file.
- **Jangan kerjakan di luar lingkup:** jika menemukan bug lain, catat dan tanyakan —
  jangan memperluas perubahan tanpa diminta.

---

## 6. Skill `tbh-*` — muat sebelum menyentuh area terkait

| Skill | Muat saat akan... |
| --- | --- |
| `tbh-codebase-map` | Mencari lokasi kode/rute/tabel/tahap pipeline sebelum audit atau edit |
| `tbh-flask-safety` | Mengubah handler Flask, thread background, job state in-memory, task manager, konkurensi |
| `tbh-media-domain` | Mengubah klasifikasi, enrichment metadata, subtitle, semantik unduhan TorBox, pipeline Roxxy D1/D2/D3 |
| `tbh-pytest-triage` | Menjalankan/mengategorikan/memperbaiki/memperluas suite tes, tes klasifikasi emas, mock provider offline |
| `tbh-security-review` | Mengaudit request handling, fetch/proxy URL, penyajian file, masking rahasia, access control |
| `tbh-sqlite-guard` | Mengubah skema, migrasi, backup/restore, endpoint DB destruktif, diagnosis state SQLite |
| `tbh-ui-audit` | Mengaudit/memperbaiki GUI (`templates/home_v6.html`, `gui-v6.js`, modul `static/ui/views/*`), fetch handling, escaping, layout, aksesibilitas |
| `windows-media-runtime` | Kerja runtime Windows: lingkungan Python, ffmpeg/ffprobe, yt-dlp, aria2c, deteksi VLC/MPV, quoting PowerShell, port, path |

---

## 7. Jebakan regresi yang sudah pernah terjadi (jangan diulang)

- **`calculate_content_length()` di hook `/api/`** — mematikan streaming (video ter-buffer
  penuh sebelum byte pertama). Hook harus membaca header `Content-Length`. Ada tes penjaganya.
- **Deteksi HLS di player** — parameter `url=` pada proxy `/api/adult/indo-site/stream`
  harus didekode sebelum mencocokkan ekstensi; kartu sumber wajib membawa `is_hls` eksplisit.
- **Tautan `/stream/*`** — redirect berumur pendek (URL TorBox bertanda tangan); wajib
  `Cache-Control: no-store`, dan target divalidasi `http(s)` (tolak skema lain).
- **Jumlah katalog** — jangan dihitung dari item yang termuat di halaman; pakai agregat server.
- **Cache-busting** — jangan kembali ke `?v=fallback` / pin `immutable` tanpa hash isi.
- **IMDb diblok (202)** — parser hanya mencatat status `blocked`; jangan menambah retry sia-sia.
- **Crawl Porn DB bersifat incremental** — katalog di `curated_films` bersifat permanen;
  `?force=1` (Segarkan) **tidak boleh** mengosongkan katalog atau me-reset cursor
  (`crawl_page`/`crawl_total_pages`/`crawl_complete`). Batch 8 halaman per "Muat lebih banyak".
- **Rate limit crawl Film Kurasi** — `?force=1`/`?more=1` dibatasi `CRAWL_RATE_LIMIT`
  (6/menit per klien) karena keduanya memicu crawl jaringan; buka cache tanpa flag tetap
  tanpa batas. Jangan hapus batas ini tanpa alasan yang disepakati.
- **Cover unduhan dari Discovery Hub** - cover bisa datang sebagai `thumb` (feed katalog)
  atau `poster_url` (site search/detail). Semua pembangun metadata unduhan wajib memakai
  fallback `poster_url || thumb` (dan sebaliknya); kalau hanya satu kunci dibaca, modal
  tetap menampilkan cover tetapi item Library hasil impor kehilangan cover.
  Sejak D8 lanjutan, kartu dan detail tidak lagi menulis daftar kunci sendiri:
  panggil `coverUrlFrom(item)` tanpa argumen kedua supaya semua permukaan membaca
  satu urutan (`DEFAULT_COVER_KEYS` di `core/cover.js`). Daftar kunci per layar
  adalah cara sebuah kartu kehilangan cover ketika provider memakai kunci lain.
- **Situs Indo bukan sumber TorBox** — `source_kind = "indo_site"` adalah halaman web
  yang tidak dapat diunduh TorBox hosted. Server mengirim `webdl: "unsupported"` untuk
  baris itu; jangan menampilkan tombol kirim ke TorBox/WebDL atau badge WebDL (termasuk
  "Tanpa WebDL"); hanya tautan halaman, pemutar, dan unduhan lokal yt-dlp/aria2c.
  Magnet/NZB hasil pencarian Indo tetap boleh dikirim ke TorBox. Tempel-tautan hanya
  menawarkan WebDL bila `hoster_supported === true`, dan `/api/adult/link/webdl`
  menolak host lain.
- **Izin WebDL dibaca dari `capabilities`, pesan negatif hanya di kartu sumber** —
  tombol kirim WebDL muncul hanya bila `canSendWebdl(item)` benar (server:
  `capabilities.webdl`, host didukung). Kartu katalog memakai label positif saja
  (`WebDL`, `WebDL?`); informasi "Website ini tidak didukung TorBox WebDL" hanya
  hidup di `capabilityNote` (`components/source-display.js`) pada kartu sumber
  panel unduhan. Jangan menambah badge "Tanpa WebDL" baru atau pesan negatif
  kedua di kartu/detail.
- **Gate dan nama feed adalah data, bukan tebakan id** — sub-kurasi dewasa membawa
  `gate: true` dari `curated_films.feeds_payload`; Film Kurasi wajib menampilkan gate
  sebelum fetch. Feed film Rotten Tomatoes memakai id `rt_sexiest_all_time`
  (`FEED_ALIASES` hanya untuk kompatibilitas); `sexiest_all_time` adalah kurasi dewasa.
  Sort ukuran hasil adult hanya boleh terjadi pada mode `size` yang benar-benar ditawarkan.
- **Satu registry unduhan dan janji cover** — payload unduhan Discovery dibangun
  `core/discovery/download.js` (`downloadRequest`), bukan inline di view. Kirim
  `sourceKey`; kategori, gate, dan metadata berasal dari `discovery_sources.py` di server,
  bukan tabel kategori di klien. Surface baru memakai `POST /api/download/submit`; endpoint
  lama (`/api/torbox/add-cached`, `/api/adult/webdl`, `/api/adult/link/webdl`,
  `/api/torbox/webdl/add`, `/api/roxxy/local/start`) hanya shim ke core yang sama, jadi URL
  tidak boleh berubah. Server menambahkan
  `poster: {url, source, status}` (`download_service.poster_promise`, HTTPS saja) dan worker
  import menyelesaikan `pending` sekali lewat `metadata_engine.resolve_cover_url`, lalu mencatat
  `poster_status`/`poster_source`. Jangan menambah jalur resolusi cover kedua; impor
  Indo/IndonesiaMovies dikecualikan karena covernya milik Roxxy.
- **Satu bentuk item Discovery di server** — setiap endpoint katalog/dewasa
  membangun barisnya lewat `discovery_catalog.normalize_item/normalize_items`
  dan membalas lewat `discovery_catalog.response/failure`. Jangan menambah
  endpoint katalog baru yang mengembalikan dict buatan sendiri: kartu mengandalkan
  `id`/`stable_id`, `poster{url,source,status}`, `library_state`, dan
  `capabilities`. Field provider lama wajib dipertahankan (aditif), dan tab baru
  yang menampilkan badge Library harus menganotasi `library_state` di server
  (`adult_service.annotate_*`), bukan membiarkan klien menebak "belum ada".
- **Kartu video satu builder** — setiap permukaan yang menampilkan kartu video wajib
  memakai builder bersama dengan spec (badge, hover, aksi) dan wajib menyertakan badge
  Library tiga keadaan di permukaan non-Library. Jangan menyalin markup
  `v6-card`/`v6-card__badges` ke layar baru.
- **Anatomi kartu Discovery** — satu badge Library (`libraryStatusNode`), di baris badge
  media, selalu tiga keadaan (IN/WAS/NOT), bukan di body. Body kartu hanya fakta
  (`subLine`), catatan, lalu aksi. **Tautan halaman rilis dan daftar "Juga di" hanya
  hidup di detail**, bukan di kartu. Jangan menambah badge Library kedua atau tautan
  keluar di body kartu.
- **Detail harus membawa cover yang sama dengan kartu** — detail tidak boleh memilih
  `og:image` halaman di atas cover katalog yang sudah tampil, karena host itu bisa
  memblokir hotlink dan impor akhirnya menyimpan cover kosong. Cover detail, metadata
  unduhan, dan hint impor memakai URL yang sama; metadata, cover, dan subtitle (bila ada)
  wajib diteruskan ke jalur unduhan/auto-add, bukan hanya ditampilkan.
- **Cover dewasa wajib lewat proxy** — ISP memblokir host situs dewasa, jadi hanya TMDb
  yang boleh di-hotlink. Semua cover lain (adult, Indo, feed, registry, banner, antrean
  Roxxy) wajib lewat `/api/discover/poster-proxy` melalui `coverAttrs`/`coverSrc`/`resolveCover`;
  jangan menulis `src` eksternal mentah di layar baru dan jangan menambah pembungkus proxy
  lokal kedua. Endpoint ini sudah memakai DoH pin untuk host yang di-sinkhole. Payload
  server (mis. `poster_url` WebDL) justru wajib URL HTTPS mentah, bukan path proxy.
- **Blokir ISP hanya ditembus VPN, bukan proxy gambar** — `dns_pin` hanya menang
  melawan DNS hijack (default pin `film-adult.video`; `SSLError`/`ConnectTimeout`
  saja). Blokir IP/SNI tetap 502. Untuk pengguna VPN full-tunnel, panel
  **Settings → Jaringan & VPN** memanggil `GET /api/system/egress` untuk
  memastikan server, `yt-dlp`, dan `aria2c` keluar lewat tunnel. Detail dan
  panduan split-tunnel: `docs/NETWORK_EGRESS.md`. Jangan membangun klien
  VPN/routing di aplikasi.
- **Paket multi-file satu parent = satu series** — `consolidate_series_groups()`
  menggabungkan parent TorBox dengan ≥3 file video tanpa SxxExx/NxNN menjadi
  `series_title` dari nama parent, `season_num = 1`, `episode_num` dari nomor
  awal file atau urutan nama file. Syarat bukti paket: parent berlabel
  `site rip`/`siterip` **atau** semua file bernomor unik di awal nama. Tanpa itu
  (kompilasi klip, film tunggal yang dipecah jadi `scene 1..N`), baris tetap
  terpisah. Kategori TV/anime/donghua tidak disentuh (tetap lewat SxxExx), dan
  paket berkode JAV/Indo tidak digabung. Kategori dewasa **tidak** diubah dan
  tetap di balik gate 18+; Series view memuat `english_adult`/`jav`/`indo` hanya
  setelah konfirmasi. Judul manual tidak boleh dinomori ulang, nama parent
  berupa hash diabaikan, dan `fetch_official_series_seasons()` wajib melewati
  kategori dewasa (jangan sampai TMDb mencocokkan acara lain).
- **Kurasi paket lewat `pack_settings`** — jangan menambal `media_items` manual.
  Mode `auto`/`sequential`/`manual`/`off` disimpan per `pack_key`
  (`<kind>:<item_id>`), audit ada di `pack_audit`, dan setiap perubahan override
  wajib memanggil ulang `consolidate_series_groups()`. Mode `off` hanya
  membatalkan season/episode hasil paket, bukan judul hasil Stage A.
- **Sync penuh harus bisa dilanjutkan** — staging `sync_pending_entries` dan
  `sync_checkpoints` diisi per halaman inventory. Sync yang dilanjutkan tidak
  boleh melakukan rekonsiliasi arsip karena inventory parsial tidak membuktikan
  file hilang. Checkpoint kedaluwarsa 1 jam dan dibersihkan setelah sync bersih.
- **Audit sync wajib dicatat** — setiap sync menulis baris `sync_runs` (jumlah file
  per sumber, dilewati, diarsipkan, error, resumed) dan ditampilkan lewat
  `GET /api/sync/reports`. Jangan menghapus pencatatan ini; run `running` yang
  tertinggal harus ditandai `interrupted` saat sync baru mulai.
- **Startup aman** — `init_db()` menjalankan `PRAGMA quick_check` dan backup
  mingguan (`STARTUP_BACKUP_MAX_AGE_DAYS`) sebelum migrasi. Jangan menghapus
  langkah ini demi mempercepat start; DB corrupt harus gagal dengan pesan jelas.
- **Tes perilaku UI** — logika murni (mis. `static/ui/core/series-groups.js`)
  diuji lewat Node (`tests/ui/*.mjs`), bukan hanya grep string di file view.
  `static/ui/package.json` menandai modul sebagai ESM untuk Node.
- **Series view dewasa butuh bukti paket** — kategori `english_adult`/`jav`/
  `indo` hanya tampil bila grup punya **≥3 baris dan ≥3 episode bernomor**
  (`MIN_ADULT_PACK_ITEMS`, sama dengan ambang paket DB). Jangan tampilkan film
  tunggal/JAV code yang hanya punya `series_title` sebagai "series" satu
  episode. Film split-scene tanpa nomor episode juga dikecualikan; chip kategori
  yang tidak punya paket valid harus hilang/reset ke "Semua serial". Serial
  TV/anime/donghua tidak kena ambang ini.
- **Detail satu shell** — poster detail wajib memakai `detailPoster`/`setDetailCover` dari
  `core/discovery/detail.js`; jangan menulis ulang markup `v6-detail__poster` atau
  `v6-detail__head`. Detail tanpa cover menampilkan tombol **Cari cover** yang memanggil
  `POST /api/discovery/cover/resolve` (urutan 8 kunci + satu lookup provider, tervalidasi
  SSRF). Jangan menambah endpoint cover baru per tab.
- **Timestamp cache** — cache berbasis `time.monotonic()` harus menolak timestamp non-positif
  sebagai invalid/expired. Jangan menulis test expiry yang bergantung pada uptime proses
  tanpa mempertimbangkan bahwa `monotonic()` pada proses baru bisa lebih kecil dari TTL.
- **AbortController** — abort request harus menghasilkan state `cancelled`, bukan network
  failure; request yang dibatalkan tidak boleh menjalankan retry kedua. Bersihkan controller
  ketika modal/view ditutup atau konteks berubah.
- **Player fallback** — VLC/MPV gagal harus mencoba Web player sekali; HLS/progressive harus
  dideteksi dari URL asli/proxy yang sudah didekode dan `is_hls`, bukan dengan menebak dari
  proxy URL saja.
- **Stage D1/D2/D3** — jangan mengubah duplicate gate D2 atau `metadata_source='roxxy'`;
  tampilkan stage server sebagai checklist, bukan mengganti state Library final.
- **Legacy removal** — `/roxxy` dan template standalone sudah dihapus; jangan
  menghidupkan kembali route, iframe, atau template legacy. Roxxy aktif hanya
  melalui GUI v6 native.

---

## 8. Larangan absolut (tanpa persetujuan eksplisit user)

- `DROP TABLE` / `DELETE FROM` / migrasi destruktif / menghapus file data atau `backups/`.
- `git commit`, `git tag`, `git push`, `git reset --hard`, atau membuang perubahan user
  yang belum di-commit. Pekerjaan yang belum di-commit selalu milik user; commit
  dilakukan bertahap per modul hanya jika user memintanya. Jangan menganggap working
  tree bersih hanya karena checkpoint atau dokumentasi lama menyatakannya.
- Mengubah `APP_VERSION` tanpa instruksi rilis.
- Menambah dependensi eksternal, framework front-end, atau aset CDN.
- Menonaktifkan/menghapus tes agar lolos, atau mengubah ekspektasi tes kontrak tanpa alasan
  yang disepakati.

---

## 9. Referensi cepat

- Status & serah-terima: `docs/DEVELOPMENT_STATUS.md`, `docs/HANDOFF.md`
- Riwayat perubahan: `docs/CHANGELOG.md` (wajib diisi per perubahan)
- Manual Finder (provider torrent/NZB, broadening, skor): `docs/TMH_MANUAL_FINDER.md`
- Rencana Fase 13 (Discovery contract end-to-end, belum dimulai): `docs/TMH_FASE13_PLAN.md`
- Nilai konstanta kunci Film Kurasi: lihat `curated_films.py`
  (`FILMADULT_PAGE_ITEMS`, `CRAWL_BATCH_PAGES`, `CURATED_TTL_SECONDS`)
- Sampel HTML sumber untuk parser offline: `%TEMP%\opencode\curated_samples\`
- Kontrak GUI v6: `static/ui/core/v6-domains.js`, tes di `tests/test_gui_v6_contract.py`

---

## 10. Aturan Tambahan Khusus Gemini CLI

Bagian ini **melengkapi** (tidak menggantikan) seluruh aturan di `docs/AI_INSTRUCTIONS.md`.

### 1. Disiplin Konteks & Hemat Kuota
- **Jangan membaca seluruh file besar sekaligus.** Untuk file berukuran besar (seperti `static/ui/gui-v6.js` atau modul Python ribuan baris), gunakan pencarian simbol/`grep` terlebih dahulu dan baca hanya rentang baris yang relevan.
- **Jangan memuat seluruh histori `CHANGELOG.md` ke memori permanen.** Baca dokumen status hanya saat dibutuhkan di awal dan akhir sesi.
- **Kerjakan satu slice kecil per eksekusi.** Fokus pada satu target aktif dari `docs/TMH_DEVELOPMENT_ROADMAP.md` (siklus v1.10) agar perubahan mudah diaudit dan tidak boros token.

### 2. Alur Kerja Otomatis per Slice
Setiap kali diminta mengerjakan tugas pengembangan, jalankan urutan berikut:
1. **Cek Status:** Baca bagian aktif di `docs/TMH_DEVELOPMENT_ROADMAP.md` dan `docs/HANDOFF.md` untuk menentukan slice berikutnya.
2. **Rencana Singkat:** Jelaskan file yang akan diubah dan alasannya sebelum mengedit kode.
3. **Edit Terarah:** Lakukan perubahan minimal sesuai aturan anti-regresi di `docs/AI_INSTRUCTIONS.md`, sertakan atau perbarui unit test terkait.
4. **Verifikasi Otomatis:** Jalankan pengecekan sebelum menganggap tugas selesai:
   - Test tertarget terlebih dahulu: `.venv\Scripts\python.exe -m unittest tests/test_<target>.py`
   - Cek sintaks JS: `node --check static/ui/gui-v6.js`
   - Cek whitespace/diff: `git diff --check`
   - Jalankan full suite (`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`) sebelum menutup milestone.
5. **Sinkronisasi 4 Dokumen Status:** Hanya **setelah test lulus**, perbarui keempat dokumen pelacak berikut secara konsisten:
   - `docs/TMH_DEVELOPMENT_ROADMAP.md` (checkpoint & status fase)
   - `docs/HANDOFF.md` (status serah-terima terbaru)
   - `docs/DEVELOPMENT_STATUS.md` (ringkasan pekerjaan terbaru & jumlah test)
   - `docs/CHANGELOG.md` (tambahkan di bawah `## [Unreleased]` untuk siklus setelah v1.9)

### 3. Batasan Eksekusi CLI
- Jangan menjalankan `git commit` atau `git push` otomatis kecuali diminta secara eksplisit.
- Jika ada test gagal, perbaiki akar masalahnya terlebih dahulu sebelum memperbarui dokumen status `.md`.
