# TMH UI Design — aturan tata letak GUI v6

Status: **normatif untuk tata letak dan komposisi kontrol.**
Berlaku untuk: shell v6 (`templates/home_v6.html`, `static/ui/gui-v6.css`,
`static/ui/gui-v6.js`) dan semua view di dalamnya, terutama Discovery Hub.

Dokumen ini menjawab satu pertanyaan: **"bentuknya harus seperti apa, dan
angkanya berapa?"** Ia tidak menggantikan dokumen lain:

| Dokumen | Isinya |
| --- | --- |
| `docs/TMH_UI_CONTRACT.md` | Kontrak fungsi & data: tombol, status, kartu, download, poster proxy, aksesibilitas. **Menang** kalau bertabrakan dengan dokumen ini. |
| `docs/UI_STREAMING_STYLE.md` | Alasan/narasi di balik keputusan visual (catatan kerja, bukan spesifikasi). |
| `docs/UI-DESIGN.md` (ini) | Angka dan aturan komposisi yang bisa diaudit dan diukur. |
| `scripts/measure.py` | Wasit: mengukur DOM hasil render dan membandingkannya dengan aturan di sini. |

Kalau aturan dan implementasi berbeda, salah satunya harus diperbaiki —
jangan biarkan dokumen ini berbohong.

---

## 1. Prinsip

1. **Tidak ada build step.** ES module + `static/ui/core/dom.js`. Tanpa
   React/SPA, tanpa framework CSS, tanpa CDN untuk v6.
2. **Nav adalah judul.** Top nav sudah menyebut view; view tidak mencetak
   heading-nya sendiri lagi. (D-01)
3. **Dua baris kontrol, lalu konten.** Di atas grid maksimal: tab kanal →
   satu toolbar → satu meta strip. Sisanya dilipat. (D-03, D-04, D-05)
4. **Restraint.** Isi rata (flat), bukan gradien + glow. State aktif memakai
   tint lembut. Label kecil, huruf normal, bukan kapital semua.
5. **Kontrol pendek.** Lebar kontrol mengikuti isinya, bukan memenuhi baris.
   Ruang sisa diserahkan ke spacer, bukan ke kontrol. (D-08)
6. **Informasi sekunder dilipat, bukan dihapus.** Peringatan, katalog, daftar
   sumber, dan info pencarian tetap ada — di dalam `<details>`. (D-15)

---

## 2. Token

Sumber: `:root` di `static/ui/gui-v6.css`. Jangan menulis nilai literal baru di
view; pakai var atau kelas yang sudah ada.

| Peran | Token | Nilai |
| --- | --- | --- |
| Latar aplikasi | `--v6-bg` | `#05070c` |
| Permukaan toolbar | *(literal, lihat D-06)* | `#131720` |
| Kartu | `--v6-bg-card` | `rgba(20, 27, 40, 0.92)` |
| Garis rambut | `--v6-border` | `rgba(255,255,255,0.07)` |
| Garis tab kanal | *(literal)* | `1px solid rgba(255,255,255,0.08)` |
| Teks utama | `--v6-text` | `#f3f6fb` |
| Teks sekunder | `--v6-text-muted` | `#93a1b7` |
| Teks paling redup | `--v6-text-dim` | `#6b7a90` |
| Teks meta strip | *(literal)* | `#94a3b8` |
| Aksen | `--v6-accent` | `#00a8e1` |
| Aksen terang (aktif) | `--v6-accent-strong` | `#22c3f5` |
| Radius panel | `--v6-radius` | `12px` |
| Radius kapsul/pil | *(literal)* | `999px` |
| Teks xs / sm / base | `--v6-text-xs/sm/base` | `12px` / `13px` / `14px` |

---

## 3. Anatomi tab Discovery

Urutan wajib, dari atas: (D-02 … D-04)

```
┌ .v6-channel-tabs ─────────────────────────────────────────────┐
│ Film & Serial   Film Kurasi   English Adult 18+   …           │  1 baris, underline
└───────────────────────────────────────────────────────────────┘
┌ .v6-discover-toolbar ──────────────────────────── #131720 ────┐
│ [segmented] │ [Urut ▾] │ [🔍 cari ….. ×  Cari]      [aksi]    │  1 baris
└───────────────────────────────────────────────────────────────┘
40 judul · Film · Trending                                      meta strip (muted)
▸ Katalog situs Indo · 11 situs                                 fold opsional
▸ Info pencarian · 5 catatan                                    fold opsional
[ grid poster ]                                                 konten
```

Larangan keras:

- Tidak ada heading halaman yang mengulang nama tab. (D-01)
- Tidak ada baris chip pil di atas grid. (D-20)
- Tidak ada form pencarian selebar panel; pencarian selalu kapsul. (D-11)
- Tidak ada tombol `Reset` global; reset dilakukan oleh `×` pada kapsul atau
  dengan memilih ulang nilai kontrol. (D-20)

### 3.1 Tab kanal (D-02)

- Kelas: `.v6-channel-tabs` + `.v6-channel-tab`, `role="tablist"` dan
  `role="tab"`, `aria-selected`.
- Indikator aktif: **underline** (`border-bottom: 2px solid var(--v6-accent)`)
  plus teks `--v6-accent-strong`, di atas garis rambut `rgba(255,255,255,0.08)`
  sepanjang baris. Pil/chip untuk navigasi kanal dilarang.
- Sub-tab (Film Kurasi) memakai primitive yang sama dengan
  `.v6-channel-tabs--sub`: teks 12px, padding `8px 10px`, tetap underline.
- **D-02b** Di ≥1100px ketujuh tab kanal berada dalam satu baris (baris
  membungkus hanya di layar sempit, dan tabs menggeser horizontal).
- Baris tab tidak dibungkus; di layar sempit ia menggeser horizontal
  (`overflow-x: auto`, scrollbar disembunyikan).

### 3.2 Toolbar (D-03 … D-14)

Satu toolbar **utama** per tab Discovery, dan toolbar itu yang berada langsung di
atas meta strip. Panel sekunder yang punya alur sendiri (mis. "Mesin Pencari
Film") boleh membawa toolbar sendiri, tetapi **wajib dilipat** menjadi satu baris
`<details>` bila berada di atas grid — tidak boleh menambah baris kontrol tetap.
Isinya, berurutan:

| Posisi | Komponen | Aturan |
| --- | --- | --- |
| Kiri | Tipe/kategori → `.v6-segmented` (+`.v6-segmented__btn.is-active`) | D-09 |
| Kiri | Urutan → `.v6-sort` + `.v6-sort__select` | D-10 |
| Tengah | Pencarian → `discoverySearchCapsule(...)` | D-11, D-12, D-13 |
| Kanan | Aksi kontekstual (filter, exit 18+, segarkan feed) | D-08, D-14 |
| Antara grup | `.v6-toolbar__divider` (1×22px) | D-07 |

- **D-06** Permukaan: `background: #131720`, `border: 1px solid
  var(--v6-border)`, `border-radius: 12px`, `padding: 8px 12px`,
  `gap: 10px` (`8px` di bawah 900px), `margin-bottom: 12px`. Tidak ada
  border-radius lain di toolbar.
- **D-07** Divider: elemen `<span class="v6-toolbar__divider" aria-hidden>`.
  Maksimal satu divider di antara dua grup kontrol; dua divider tidak boleh
  berurutan. Di bawah 900px semua divider disembunyikan (D-19). Toolbar yang
  hanya punya satu grup kontrol (mis. Film Kurasi) tidak wajib punya divider.
- **D-08** Aksi kanan didorong oleh **satu** spacer `<span style="flex: 1 1
  auto">`. Pengecualian yang sah: `.v6-filter-toggle` sudah membawa
  `margin-left: auto`. Jangan memakai keduanya sekaligus di satu toolbar.
  Aturan ini diukur pada toolbar satu baris; pada toolbar yang membungkus,
  kontrol terakhir boleh memulai baris baru di kiri.
- **D-09** Segmented: `.v6-segmented` (wadah pil redup) + `.v6-segmented__btn`
  (tinggi minimum 28px, padding `5px 12px`, 12px, 600) dan tepat satu
  `.is-active` yang menyala (gradien aksen, teks `#04121a`).
- **D-10** Urutan: `<label class="v6-sort">` berisi label redup `Urut`/`Sumber`,
  `<select class="v6-sort__select">`, dan caret `▾` (dekoratif). Bukan chip,
  bukan tombol siklus. Nama provider panjang memakai `.v6-sort--provider`
  (`max-width: 220px`, ellipsis).

### 3.3 Kapsul pencarian (D-11 … D-13)

Dibuat oleh `discoverySearchCapsule(spec)` di `gui-v6.js`; view tidak menulis
input pencarian sendiri. Bentuk: ikon 16×16 → input → `×` → tombol submit
aksen. `role="search"`, submit menangani Enter, `×` hanya terlihat saat input
berisi teks.

- **D-11** Default: lebar `280px` (min `180px`), saat fokus `360px`.
- **D-12** Varian `wide` (dipakai panel "Mesin Pencari Film" yang dilipat di tab
  Film Kurasi): `380px` → `460px`. Skrip membuka fold itu sebentar untuk
  mengukurnya, lalu menutupnya lagi.
- **D-13** Input teks harus mendapat ruang nyata: **≥ 140px** pada lebar
  viewport ≥ 900px. Ikon SVG wajib punya `width`/`height` eksplisit —
  SVG `viewBox` tanpa ukuran pernah memakan seluruh kapsul dan menyisakan
  input 16px.
- **D-19** Di bawah `900px` divider disembunyikan dan kapsul tumbuh mengisi
  sisa baris: `flex: 1 1 240px; width: 100%`, dengan lebar nyata **≥ 240px**.
  Angka 280/360 hanya berlaku di ≥ 900px.

### 3.4 Toggle filter (D-14)

Boolean (mis. "Sembunyikan di Library") memakai `.v6-filter-toggle` dengan
`role="switch"` dan `aria-checked`, berisi titik status
(`.v6-filter-toggle__dot`) + label. Saat aktif: `background:
var(--v6-accent-soft)`, teks aksen, titik aksen. Tinggi sama dengan kontrol
toolbar lain (≈30–34px).

### 3.5 Meta strip (D-17)

- Satu elemen `<p class="v6-discover-meta">` tepat di atas grid, dibuat oleh
  `intro` pada `renderCatalog` atau `host.append(...)`.
- Nilai: `font-size: 12px`, `color: #94a3b8`, `margin: 0 0 10px`.
- Format: bagian dipisah ` · ` (U+00B7, spasi di kedua sisi). Contoh:
  - `40 judul · Film · Trending`
  - `40 judul · Cari "dune" · 3 di Library disembunyikan`
  - `500 film · Letterboxd Top 500 · halaman 1/11`
  - `60 item · Semua sumber · Populer`
  - `80 hasil Indo · Urut Relevan · 2 kata kunci otomatis · 11 situs Indo`
- Angka memakai `numberLabel()`; jangan mencetak angka mentah dengan pemisah
  ribuan sendiri.
- Meta strip tidak boleh menjadi paragraf penjelasan. Kalimat penjelas,
  peringatan, dan daftar sumber masuk ke fold (D-15).

### 3.6 Fold sekunder (D-15, D-16)

Permukaan sekunder memakai `<details class="v6-warning-fold">` (atau varian
`v6-manual-sources`, `v6-indo-catalog-bar`, `v6-indo-info`, `v6-indo-paste`)
dengan `<summary>` yang menyebut isi + jumlah:

- `Katalog situs Indo · 11 situs`
- `Sumber pencarian: 11 situs video Indonesia`
- `Info pencarian · 5 catatan`
- `Mesin Pencari Film` (Film Kurasi)
- `2 sumber manual`
- `4 peringatan sumber`

- **D-15** Fold tertutup secara default, kecuali state yang dipilih pengguna
  (mis. `catalog.open`). State buka disimpan di `state`, bukan di DOM, karena
  view dirender ulang.
- **D-16** Satu baris summary ≤ **24px** (baseline 19px). Body fold:
  `display: grid; gap: 6px; margin-top: 6px`.
- Fold tidak boleh menggantikan kontrol utama: pencarian, urutan, dan tipe
  selalu terlihat, tidak pernah dilipat.

### 3.7 Kartu Discovery (D-21)

Keenam permukaan Discovery — Film & Serial, Film Kurasi, English Adult 18+,
Discovery Feeds 18+, Adults Media Finder, Smart Indo Finder — memakai satu
bentuk kartu. Yang boleh berbeda hanya rasio media (D-21e).

- **D-21a Badge poster maksimal dua: rating dan status Library.** Poster hanya
  membawa `★ rating` dan satu badge status Library. Status Library adalah
  **ikon 26×26**, bukan kalimat: `IN` = bookmark bercentang (hijau), `WAS` =
  jam riwayat (kuning). `NOT IN LIBRARY` adalah keadaan default dan **tidak
  dirender sama sekali**, supaya grid tidak dipenuhi chip abu-abu dan label
  `WAS` tidak terpotong di kartu 160px. Label lengkap tetap hidup di `title`
  dan teks pembaca layar. Label sumber, WebDL, durasi, tanggal, id, quality,
  ukuran, Tomat, dan skor ranking tidak boleh menjadi badge poster. Satu
  pengecualian state: `Link mati` pada kartu Indo.
- **D-21b Satu baris fakta:** `tahun | durasi | batas usia`, dipisah ` | `,
  urut tetap. Field yang tidak tersedia **dihilangkan**, bukan diisi `—`.
  Contoh: `2019 | 1j 42m | 18+`. Kalau tidak ada satu pun, baris tidak
  dirender. Hanya Film Kurasi yang saat ini punya ketiganya.
- **D-21c Tidak mengulang label tab.** Badge kategori hanya muncul bila
  kategori baris berbeda dari tipe aktif (mis. hasil pencarian campuran). Tab
  18+ tidak mencetak `18+` karena tabnya sudah menyatakannya.
- **D-21d Aksi dan info lain pindah ke sheet detail.** Tombol `Send to TorBox`
  tidak berada di kartu; kirim, ukuran, seeds/peers/leech/ratio, quality,
  views, tanggal rilis, alasan ranking, dan Tomat tampil di detail. Kartu
  tinggal satu aksi: membuka detail. Di dalam sheet, kalau baris itu **sudah
  ada di Library** (`libraryMatch.media_id`), aksi primer adalah `Putar`
  (pemutar web) dengan `Putar VLC/MPV` sebagai sekunder dan `Cari rilis`
  turun pangkat; kalau belum ada, `Cari rilis` tetap primer. Dengan begitu
  alur tonton tetap ≤ 2 klik untuk judul yang sudah dimiliki (UX-26).
- **D-21e Grid:** `.v6-grid--discovery` = **8 kolom** di ≥1400px, 6 kolom di
  1100–1399px, 4 kolom di 700–1099px, 2 kolom di bawah 700px;
  `grid-auto-rows: 1fr` menyamakan tinggi baris. Lebar kartu mengikuti lebar
  halaman, bukan sebaliknya. Rasio media tetap per permukaan: poster 2/3 untuk
  Film & Serial, 16/10 untuk lima permukaan 18+ yang memakai hover-cover.
- **D-21f Satu layar = 40 kartu; `Muat lebih banyak` menambah 40.** Endpoint
  yang tidak menerima ukuran halaman (adult feed, feeds 18+, indo) mengikuti
  batch provider (≤60/80) sampai batas server diubah.

---

## 4. Batas & breakpoint

Viewport acuan (D-05, D-18, D-19):

| Lebar | Toolbar | Divider | Kapsul |
| --- | --- | --- | --- |
| 1440 | 1 baris (≤ 60px) | tampil | 280 (360 saat fokus) |
| 1280 | 1 baris (≤ 60px) | tampil | 280 (360) |
| 1100 | 1 baris (≤ 60px) | tampil | 280 (360) |
| 900 | ≤ 2 baris | disembunyikan | 100% baris |
| 860 | ≤ 2 baris (≤ 100px) | disembunyikan | 100% baris |
| 390 | ≤ 3 baris (≤ 160px) | disembunyikan | 100% baris |

- **D-05** Jumlah baris kontrol diukur dari kotak anak toolbar yang terlihat:
  anak-anak yang tumpang-tindih vertikal dihitung satu baris (flex
  memusatkan anak satu baris, jadi `top`-nya beda beberapa piksel). Di
  ≥ 1100px wajib **1**. Tinggi toolbar: ≤ **60px** di ≥ 1100px, ≤ **100px** di
  860–900px, dan di bawah 860px dibatasi `48px × baris + 16px` — satu baris
  adalah target 40px plus jarak 8px, ditambah padding atas/bawah 8px — supaya
  kontrol tidak terpotong (≈ 160px untuk tiga baris). Di 390px toolbar wajib
  **3 baris**: pita tipe/urutan (`.v6-toolbar__lead`) menggulir mendatar, kapsul
  pencarian dan aksi kanan masing-masing mengambil satu baris penuh.
- **D-18** Jarak dari atas halaman ke grid poster: ≤ **420px** pada ≥ 1100px,
  ≤ **480px** pada 860–900px. Ini menjaga poster pertama tetap di atas lipatan.
  Pengecualian tertulis: Film Kurasi boleh **≤ 440px** di ≥ 1100px karena ia
  membawa satu baris sub-tab tambahan plus baris fold "Mesin Pencari Film".
  Di bawah 860px aturan ini tidak diukur, karena toolbar memang membungkus
  menjadi tiga baris di layar ponsel.
- **D-19** Breakpoint implementasi (`@media (max-width: 900px)`) menangani
  gap toolbar 8px, divider hilang, dan kapsul penuh.
- **D-20b** Target sentuh di < 860px: setiap kontrol (tombol, tautan, tab,
  input, select) minimal **40×40px**, diukur `manifest.metrics.smallTargets`
  (UX-21). Kapsul pencarian dan kolom header tingginya **42px** di luar supaya
  field di dalam border 1px tetap 40px. Checkbox/radio diukur dari elemen
  `<label>` pembungkusnya. Dua pengecualian tertulis: ringkasan fold
  (`summary`, dikunci 24px oleh D-16) dan tautan teks di dalam paragraf.

---

## 5. Copy & bahasa

- Bahasa UI Indonesia; istilah teknis yang sudah lazim boleh Inggris
  (`Library`, `Trending`, `WebDL`).
- Huruf normal, sentence case. Bukan KAPITAL SEMUA, kecuali badge status
  sesuai `TMH_UI_CONTRACT.md`.
- Label kontrol pendek: `Film`, `Serial TV`, `Urut`, `Sumber`, `Cari`.
- Pemisah bagian: ` · ` — bukan `|`, bukan `-`. Pengecualian tertulis: baris
  fakta kartu Discovery memakai ` | ` (D-21b) dan baris fakta film di sheet
  feed juga ` | `.
- Jangan mencetak `null`, `undefined`, `[object Object]`, atau nama kelas ke UI.

---

## 6. Peta implementasi

| Aturan | Kode |
| --- | --- |
| Tab kanal, urutan tab | `renderDiscover()` di `static/ui/gui-v6.js` (~3053) |
| Kapsul | `discoverySearchCapsule()` (~3130) |
| Film & Serial | `renderMainstreamDiscover()` (~3181) |
| Film Kurasi | `renderMovies()` (~6947) → `renderCuratedFeeds()` (~6984); panel pencarian dilipat lewat `movieSearchPanel()` (~7350) |
| English Adult 18+ | `renderAdultDiscover()` (~3725) |
| Smart Indo Finder | `renderIndoFinder()` (~5612), `indoCatalogBar`, `indoInfoFold`, `indoPasteNode` |
| Kartu Discovery (D-21) | `discoveryCardBadges()`, `discoveryRatingBadge()`, `discoveryFactLine()` di `static/ui/gui-v6.js`; badge ikon di `libraryStatusNode({ iconOnly })` (`components/library-status.js`); builder `adultCard`, `feedCard`, `finderCard`, `indoCard`, dan spec `videoCard` di `renderMainstreamDiscover()`; `openDiscoverDetail()` untuk tombol `Putar`; kelas `.v6-grid--discovery` (CSS ~1195) |
| CSS Discovery | `static/ui/gui-v6.css` blok "Discovery channel tabs & toolbar" (~642) |
| CSS fold | `.v6-warning-fold*` (~2839), `.v6-movie-search` (~976), `.v6-indo-*` (~3281) |
| Tes struktur | `tests/test_gui_v6_contract.py`, `tests/test_discovery_finder_layout.py` |
| Pengukur visual | `scripts/measure.py` (+ `scripts/measure.ps1`) |
| Screenshot review | `scripts/shots.py` (+ `scripts/shots.ps1`), `docs/UX-REVIEW-RUBRIC.md` |

---

## 7. Alur kerja verifikasi

1. Ubah CSS/JS.
2. `node --check static/ui/gui-v6.js` dan tes kontrak:
   `python -m unittest tests.test_gui_v6_contract tests.test_discovery_finder_layout`.
3. Ukur dengan Chrome:
   - jalankan `python app.py` di satu terminal;
   - jalankan `powershell -File scripts/measure.ps1` di terminal lain. Skrip
     itu menyalakan Chrome headless sementara, memanggil
     `python scripts/measure.py --debug-port …`, lalu mematikan browser.
     Opsi: `-Tab indo`, `-Viewport 1440,860`, `-NoGate`,
     `-Json report.json`.
   - `python scripts/measure.py --start-server` mencoba menyalakan Chrome
     sendiri; kalau lingkungan Anda membuat Chrome langsung keluar (proses di
     dalam job object, umum di shell agen/IDE), pakai `scripts/measure.ps1`
     atau attach ke Chrome yang sudah jalan dengan `--debug-port`.
   - untuk review visual: `powershell -File scripts/shots.ps1` menghasilkan PNG
     semua layar + `manifest.md` di `tmp/shots`; nilainya dengan
     `docs/UX-REVIEW-RUBRIC.md`.
   Hasilnya tabel `RULE | tab | viewport | actual | limit | status`, keluar
   dengan kode 1 bila ada pelanggaran.
4. Kalau angka melenceng: perbaiki kode **atau** ubah aturan di dokumen ini —
   lalu sesuaikan `measure.py` di commit yang sama.

Aturan yang diukur otomatis: **D-01, D-02 (termasuk D-02b), D-03, D-04,
D-05, D-06, D-07, D-08, D-09, D-10, D-11, D-12, D-13, D-14, D-16, D-17, D-18,
D-19, D-20, D-21e**. D-15 (state fold) diperiksa lewat tes kontrak dan review
kode, karena hanya terlihat saat fold dibuka/tutup. D-21a–D-21d dan D-21f
diperiksa tes kontrak (`test_discovery_core_contract`,
`test_discovery_capabilities_ui`) dan review screenshot; jumlah kartu
(D-21f) dilaporkan `measure.py` tanpa gate karena tiga permukaan mengikuti
batch provider.

Ambang di atas adalah target dengan toleransi ±2px (pembulatan subpiksel
Chrome). Jangan mengunci angka lebih ketat dari itu.

---

## 8. Protokol perubahan

- Perubahan visual yang mengubah angka di §3–§4 wajib memperbarui dokumen ini
  **dan** `scripts/measure.py`.
- Perubahan yang hanya mengubah isi/kata boleh tanpa menyentuh angka.
- Jangan menaikkan `APP_VERSION`, jangan membuat tag/rilis hanya untuk
  perubahan tata letak; catat di `docs/CHANGELOG.md`.
- Jangan mengubah endpoint, gate 18+, kebijakan hover cover, atau nama kelas
  fungsional demi tampilan.
