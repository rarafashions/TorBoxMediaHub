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
4. **Baca dokumen status**: `docs/DEVELOPMENT_STATUS.md`, `docs/CHANGELOG.md` bagian
   `[Unreleased]`, dan `docs/HANDOFF.md` agar selaras dengan keadaan terakhir.
5. **Punya rencana uji.** Tentukan tes mana yang membuktikan perubahan Anda benar dan tes
   mana yang menjaga perilaku lama tetap utuh.

Dilarang: refactor besar-besaran, "perapian" yang tidak diminta, menghapus file/variabel
yang tidak Anda pahami, atau mengubah perilaku yang sudah dilindungi tes kontrak.

---

## 2. Peta aplikasi (ringkas — untuk orientasi, bukan pengganti membaca kode)

| Area | File utama | Catatan |
| --- | --- | --- |
| Entry & konstanta | `app.py` | `APP_VERSION = "v1.5.1"` sumber tunggal versi; tag git harus sama |
| HTTP routes | `routes_*.py` (admin, adult, curated, discovery, media, movies, pages, playlists, smart, subtitle_quality, system, tasks, trakt) | Semua response `/api/*` memakai kontrak error JSON global |
| Database | `database_manager.py` | SQLite; skema dibuat lewat fungsi `migrate_*_schema` saat startup |
| Film Kurasi | `curated_films.py`, `routes_curated.py` | Parser offline + crawl incremental Porn DB |
| Mesin media | `classification_engine.py`, `metadata_engine.py`, `intelligence_service.py`, `link_resolver.py`, `manifest_policy.py`, `playlist_service.py` | Logika domain — ubah dengan hati-hati, ada tes klasifikasi emas |
| Adult stack | `adult_*.py`, `indo_*.py` | Banyak sub-sistem; jangan ubah satu tanpa cek pemanggil |
| Front-end | `static/ui/` (`gui-v6-entry.js` modul native, `gui-v6.js` fallback/bridge, `core/`, `views/`, `components/`), `templates/` | **Zero-framework, zero-CDN, offline**; pelajari pola yang ada, jangan masukkan dependensi |
| Tes | `tests/test_*.py` | Baseline penuh: **1.231 OK** (lihat bagian 4) |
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

---

## 3. Alur kerja wajib (per perubahan)

1. **Survei** — `grep`/`glob` dulu, lalu `read` hanya bagian yang perlu (`offset`/`limit`
   untuk file besar). Jangan membaca seluruh file besar jika hanya butuh satu fungsi.
2. **Rencana** — sebutkan file yang akan diubah dan alasannya, singkat.
3. **Edit terarah** — pakai edit string eksak, bukan menulis ulang seluruh file. Pertahankan
   gaya, penamaan, dan pola kode di sekitarnya.
4. **Tes** — tulis/perbarui tes untuk perilaku baru; jalankan tes terkait dulu, lalu
   suite penuh sebelum menyelesaikan tugas (perintah di bagian 4).
5. **Sintaks front-end** — setelah mengubah JS: `node --check <file>`.
6. **Catat di `docs/CHANGELOG.md`** bagian `[Unreleased]` (Added/Changed/Fixed).
   Tidak ada pengecualian, termasuk perubahan kecil.
7. **Laporkan** — jelaskan perubahan, hasil tes, dan hal yang perlu user review.

### Aturan encoding (penting di Windows)

- `static/ui/gui-v6.js` dan `templates/roxxy.html` **memakai CRLF** — jaga agar tidak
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

- Baseline saat dokumen ini ditulis: **1.231 OK**. Jika jumlah turun atau ada failure
  yang bukan akibat perubahan Anda, **berhenti dan selidiki** — jangan "perbaiki" tes
  agar lolos dengan mengubah ekspektasinya.
- Catatan: exit code 1 dari PowerShell bisa muncul dari noise stderr, bukan kegagalan
  tes — baca ringkasan `OK`/`FAILED`-nya.
- Setelah mengubah file JS front-end: `node --check static\ui\<file>.js`.
- CI (`.github/workflows/ci.yml`) menjalankan suite yang sama otomatis pada setiap push ke
  `main` dan setiap pull request, di `ubuntu-latest` dan `windows-latest`. Kalau push Anda
  merah, baca log job — jangan mengandalkan run lokal saja.
- Tes kontrak yang sering jadi penjaga regresi: `test_gui_v6_contract.py`,
  `test_api_contract.py`, `test_catalog_totals.py`, `test_curated_films.py`,
  `test_bootstrap_pagination_stream.py`.

---

## 5. Hemat token (wajib)

- **Baca terarah:** `grep` untuk menemukan lokasi, lalu `read` dengan `offset`/`limit`.
  Hindari `read` seluruh file >500 baris jika hanya butuh sebagian.
- **Edit, bukan rewrite:** gunakan edit string eksak; hindari `write` ulang file besar.
- **Jangan refetch:** jika suatu file sudah dibaca di percakapan ini dan belum berubah,
  jangan baca ulang — andalkan konteks yang ada.
- **Satu survei, bukan sepuluh:** gabungkan pencarian independen dalam satu putaran panggilan.
- **Tes bertingkat:** jalankan tes modul terkait saat iterasi; suite penuh cukup sekali
  di akhir. Jangan jalankan ulang suite penuh setelah edit dokumentasi.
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
| `tbh-ui-audit` | Mengaudit/memperbaiki GUI (`index.html`, `roxxy.html`, `gui-v6.js`), fetch handling, escaping, layout, aksesibilitas |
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
- **Cover unduhan dari Discovery Hub** — cover bisa datang sebagai `thumb` (feed katalog)
  atau `poster_url` (site search/detail). Semua pembangun metadata unduhan wajib memakai
  fallback `poster_url || thumb` (dan sebaliknya); kalau hanya satu kunci dibaca, modal
  tetap menampilkan cover tetapi item Library hasil impor kehilangan cover.

---

## 8. Larangan absolut (tanpa persetujuan eksplisit user)

- `DROP TABLE` / `DELETE FROM` / migrasi destruktif / menghapus file data atau `backups/`.
- `git commit`, `git tag`, `git push`, `git reset --hard`, atau membuang perubahan user
  yang belum di-commit. Pekerjaan yang belum di-commit selalu milik user; commit
  dilakukan bertahap per modul hanya jika user memintanya. (Per `v1.5.1` working tree
  bersih, tetapi aturan ini berlaku untuk perubahan apa pun yang sedang berjalan.)
- Mengubah `APP_VERSION` tanpa instruksi rilis.
- Menambah dependensi eksternal, framework front-end, atau aset CDN.
- Menonaktifkan/menghapus tes agar lolos, atau mengubah ekspektasi tes kontrak tanpa alasan
  yang disepakati.

---

## 9. Referensi cepat

- Status & serah-terima: `docs/DEVELOPMENT_STATUS.md`, `docs/HANDOFF.md`
- Riwayat perubahan: `docs/CHANGELOG.md` (wajib diisi per perubahan)
- Nilai konstanta kunci Film Kurasi: lihat `curated_films.py`
  (`FILMADULT_PAGE_ITEMS`, `CRAWL_BATCH_PAGES`, `CURATED_TTL_SECONDS`)
- Sampel HTML sumber untuk parser offline: `%TEMP%\opencode\curated_samples\`
- Kontrak GUI v6: `static/ui/core/v6-domains.js`, tes di `tests/test_gui_v6_contract.py`
