# Rencana Pengembangan Filter Film

> **Status implementasi (Des 2026):**
> - Porn DB backend: filter lengkap Phase 1 + Phase 2 (search, tahun, rating,
>   genre OR/AND, durasi, sutradara, cast, kelengkapan metadata + cover,
>   sorting deterministik) selesai. Parameter divalidasi (`400` saat invalid);
>   server-side pagination aktif (payload turun dari ~7 MB ke ~52 KB per halaman).
>   Filter hanya membaca katalog lokal, tidak memicu crawl.
> - Porn DB UI v6: panel filter, preset (Critic Picks, Hidden Gems, Long-form
>   Cinema, Vintage Archive, Fresh Discoveries, Database Cleanup), active chips,
>   reset filter, dan tombol "Muat halaman berikutnya" (lokal) terpisah dari
>   crawl. Render filter muncul bahkan saat hasil 0 agar user dapat menyesuaikan.
> - Your Videos: **selesai** — filter server-side via `GET /api/media` (search
>   judul/file/sutradara/cast/genre, tahun, rating, genre OR/AND, durasi,
>   sutradara, cast, kelengkapan metadata + cover, watched/in-progress, sumber,
>   kategori dengan grup "indo"), sorting deterministik (rating, tahun, judul,
>   durasi, terbaru/terlama, kelengkapan metadata), validasi `400`, dan facet
>   counts per-kategori via `/api/media/facets`. Panel "Advanced Filters"
>   expandable di sidebar v6, active chips per-filter, reset filter, dan payload
>   ringkas (`compact=1`) — detail drawer lazy-loads data lengkap per-item.
>   Filter dijalankan server-side; hanya resolusi (dari nama file) dan status
>   putar tersisa client-side.
> - Pemulihan katalog: katalog 6.170 film sempat terhapus saat suite test lama
>   menulis ke DB produksi; dipulihkan dari freelist (6.164 film, metadata
>   utuh). Suite test sekarang terisolasi via `tests/__init__.py` dan override
>   `database_manager.DB_PATH`.

## Tujuan

Membangun sistem filter, pencarian, sorting, dan rekomendasi untuk dua surface:

1. `Film Kurasi → Sexiest Movies of all time → Porn DB`
2. `Your Videos`

Keduanya memakai konsep filter sama, tetapi sumber data berbeda:

- **Porn DB**: katalog lokal `film-adult.video` pada tabel `curated_films`.
- **Your Videos**: media yang sudah dimiliki user pada tabel `media_items`.

Filter tidak boleh mencampur metadata katalog dengan metadata Library secara sembarangan. Field yang tidak tersedia pada suatu surface harus disembunyikan atau diberi status `tidak tersedia`.

## Prinsip Produk

- Search dan filter berjalan server-side agar aman untuk ribuan item.
- Query memakai parameter terstruktur, bukan SQL mentah dari browser.
- Filter aktif terlihat jelas dan dapat dihapus satu per satu.
- Filter sederhana tampil langsung; filter lanjutan berada di panel expandable.
- Sorting stabil dan deterministic.
- Existing metadata tidak diubah oleh filter atau enrichment.
- Discovery Hub tetap memakai jalur metadata lazy saat `v6-detail`.
- Filter hanya membaca data; filter tidak memicu crawl atau download.
- `film-adult.video` tetap menjadi provider katalog lokal setelah crawl selesai.
- Your Videos tetap menjadi surface playback/library, bukan catalog crawler.

## Model Data

### Porn DB

Sumber: `curated_films` dengan:

```text
sub_category = sexiest_porn_db
source = film_adult
```

Field utama:

- `film_key`
- `title`
- `year`
- `poster_url`
- `overview`
- `director`
- `cast_json`
- `genres_json`
- `rating`
- `duration_sec`
- `source_url`
- `metadata_json`
- `created_at`
- `updated_at`

Database katalog sudah dianggap lengkap setelah:

```text
crawl_page = crawl_total_pages
crawl_complete = 1
```

### Your Videos

Sumber: `media_items`.

Field yang digunakan bergantung pada schema yang sudah tersedia:

- `title`
- `file_name`
- `year`
- `content_category`
- `poster_url`
- `overview` atau metadata description
- `director`
- `cast`
- `genres`
- `runtime`
- `watched`
- `metadata_source`
- `has_metadata`
- `has_poster`
- `source_type`
- `created_at`

Implementasi wajib memetakan field secara eksplisit. Jangan menganggap schema `curated_films` dan `media_items` identik.

## Filter Tahap 1

Filter berikut wajib tersedia pada Porn DB dan Your Videos bila field tersedia.

### Search

Cari pada:

- judul
- nama file, khusus Your Videos
- sutradara
- cast
- genre
- provider ID atau kode bila tersedia

Search memakai case-insensitive matching dan normalisasi whitespace.

### Tahun

Preset:

- semua tahun
- 2020-an
- 2010-an
- 2000-an
- 1990-an
- custom minimum/maksimum

### Rating

Preset minimum:

- semua rating
- `>= 5`
- `>= 6`
- `>= 7`
- `>= 8`

Rating kosong tidak boleh dianggap rating tinggi. Sorting rating harus menempatkan item tanpa rating di bawah item ber-rating.

### Genre

Multi-select dengan mode:

- `OR`: salah satu genre cocok
- `AND`: semua genre wajib cocok

Genre harus dinormalisasi agar kapitalisasi dan spasi berbeda tidak membuat duplikat.

### Durasi

Preset:

- `< 30 menit`
- `30–60 menit`
- `60–90 menit`
- `> 90 menit`
- custom minimum/maksimum

### Kelengkapan metadata

Pilihan:

- semua
- metadata lengkap
- metadata belum lengkap
- ada cover
- tanpa cover
- detail belum berhasil diambil

Definisi metadata lengkap harus eksplisit dan berbeda per surface. Porn DB minimal memeriksa overview, director, cast, genres, duration, dan cover. Your Videos memakai indikator `has_metadata`/`has_poster` plus field yang tersedia.

## Filter Tahap 2

### Sutradara

- exact match atau pilihan dari daftar nilai tersimpan
- search autocomplete
- hanya tampilkan opsi yang ada pada dataset aktif

### Cast

- satu atau beberapa performer
- mode include/exclude bila schema mendukung

### Status katalog/Library

Porn DB:

- baru dicrawl
- metadata lengkap
- metadata belum lengkap
- enrichment gagal
- sudah ada di Library
- belum ada di Library

Your Videos:

- belum ditonton
- sudah ditonton
- sedang diputar
- favorit/rating pribadi jika tersedia
- pernah didownload
- source type
- category

### Similar movies

Mulai dari weighted overlap:

- genre
- cast
- director
- decade
- rating range
- duration range

Belum memakai machine learning. Skor dan bobot harus dapat diuji secara offline.

## Sorting

Pilihan:

- rating tertinggi
- rating terendah
- terbaru
- terlama
- judul A–Z
- judul Z–A
- durasi terpanjang
- durasi terpendek
- metadata terlengkap
- baru ditambahkan
- relevansi search

Default Porn DB:

```text
rating DESC,
metadata_completeness DESC,
year DESC,
title ASC
```

Default Your Videos:

```text
created_at DESC,
title ASC
```

Semua sorting harus memiliki tie-breaker agar pagination tidak bergeser secara acak.

## Preset Filter

### Critic Picks

```text
rating >= 7
metadata lengkap
sort rating DESC
```

### Hidden Gems

```text
rating >= 6
sort rating DESC
```

Jika jumlah vote/rating count belum tersedia, jangan pura-pura memakai popularitas. Tampilkan preset tanpa klaim popularitas.

### Director Focus

```text
director = pilihan user
sort year DESC
```

### Long-form Cinema

```text
duration_sec >= 3600
```

### Vintage Archive

```text
year < 2000
sort year DESC
```

### Fresh Discoveries

```text
year >= 2020
sort rating DESC
```

### Database Cleanup

```text
overview kosong
OR director kosong
OR cast kosong
OR genres kosong
OR duration kosong
OR poster kosong
```

## API Plan

### Porn DB

Tambahkan query terstruktur pada endpoint katalog curated, contoh:

```text
GET /api/curated/feeds/sexiest_porn_db
  ?q=
  &year_from=
  &year_to=
  &rating_min=
  &genre=
  &genre_mode=or
  &director=
  &cast=
  &duration_min=
  &duration_max=
  &metadata=complete
  &sort=rating_desc
  &page=1
  &per_page=48
```

Aturan:

- endpoint tetap membaca katalog lokal
- parameter divalidasi dan dibatasi
- tidak ada fetch ke sumber asli saat filter dipakai
- crawl hanya terjadi melalui alur `Muat lebih banyak film`
- pagination server-side wajib untuk 6.170+ film

### Your Videos

Buat endpoint query khusus atau perluas endpoint Library yang sudah ada, tanpa menyalin logika filter ke frontend.

Contoh konsep:

```text
GET /api/your-videos
  ?q=
  &category=
  &year_from=
  &year_to=
  &genre=
  &director=
  &watched=
  &metadata=
  &sort=created_desc
  &page=1
  &per_page=48
```

Endpoint harus mempertahankan kontrak `{"ok": bool, ...}`.

## UI Plan

### Film Kurasi → Porn DB

Tambahkan panel `Filter katalog` di atas grid:

- search
- sort
- rating minimum
- tahun
- genre
- tombol `Filter lanjutan`

Filter lanjutan:

- director
- cast
- durasi
- metadata completeness
- status Library
- preset

Tampilkan:

- jumlah hasil
- jumlah total katalog
- chip filter aktif
- tombol `Reset filter`
- loading state
- empty state spesifik

`Muat lebih banyak film` tetap hanya untuk crawl database. Jangan gabungkan dengan pagination hasil filter.

### Your Videos

Gunakan komponen filter yang sama secara visual, tetapi konfigurasi field berbeda:

- filter kategori
- search judul/nama file
- watched status
- metadata/cover completeness
- tahun, genre, director, cast bila tersedia
- sorting playback-oriented

Komponen filter harus reusable, tetapi query adapter harus terpisah:

```text
CuratedFilmFilterAdapter
YourVideosFilterAdapter
```

## Enrichment Rules

Bulk enrichment non-Discovery:

```text
check = true  -> field sudah ada, skip
check = false -> isi field kosong
```

Tidak boleh menghapus atau mengganti:

- cover existing
- overview existing
- director existing
- cast existing
- genres existing
- duration existing
- metadata manual

Discovery Hub tidak masuk bulk enrichment ini. Discovery merekam metadata saat `v6-detail`, lalu auto-add memakai hint tersebut.

`film-adult.video` enrichment hanya berjalan setelah katalog selesai dibangun sampai EOF. Enrichment detail tidak boleh berjalan saat crawl katalog masih berlangsung.

## Rekomendasi dan Next to Watch

Tahap berikutnya memakai data lokal:

1. Similar movies berdasarkan weighted overlap.
2. Next to watch berdasarkan:
   - belum ditonton
   - genre yang sering ditonton
   - director/cast overlap
   - rating minimum
   - durasi yang sesuai kebiasaan user
3. Exclude:
   - sudah ditonton
   - item gagal diputar
   - item tanpa sumber valid jika status sumber tersedia

Semua skor harus menyertakan alasan singkat, contoh:

```text
Mirip karena genre, director, dan cast.
```

## Urutan Implementasi

### Fase 1 — backend filter Porn DB

- query builder aman
- pagination server-side
- search, tahun, rating, genre, durasi, metadata completeness
- sorting deterministic
- tests query dan empty state

### Fase 2 — UI Porn DB

- panel filter
- active filter chips
- preset critic
- reset filter
- kontrak UI

### Fase 3 — filter Your Videos

- endpoint/adaptor Your Videos
- reuse komponen filter
- watched/Library status
- metadata completeness
- tests route dan pagination

### Fase 4 — filter lanjutan

- director
- cast
- status katalog/Library
- Hidden Gems, Director Focus, Vintage Archive

### Fase 5 — recommendation

- similar movies
- next to watch
- score explanation
- personal taste profile

## Test Plan

### Backend

- query tanpa filter mengembalikan total benar
- search case-insensitive
- filter tahun inklusif
- rating kosong tidak lolos `rating_min`
- genre OR
- genre AND
- durasi boundary
- metadata lengkap/tidak lengkap
- sorting tie-breaker
- pagination tidak duplikat dan tidak melewatkan item
- parameter invalid ditolak dengan JSON error
- filter tidak memicu network crawl

### Data safety

- enrichment field lengkap tidak menimpa nilai existing
- filter tidak mengubah row database
- Discovery metadata hint tidak tersentuh
- crawl state tetap `413/413` setelah query filter

### UI

- filter panel muncul pada Porn DB
- filter panel muncul pada Your Videos
- `Muat lebih banyak film` tetap berbeda dari pagination filter
- reset filter mengembalikan dataset awal
- loading/error/empty state
- keyboard accessibility
- `node --check` seluruh JS yang berubah

### Baseline

```powershell
$env:TBH_DATA_DIR="$env:TEMP\opencode\filter-test"
$env:PYTHONPATH="$PWD;tests"
python -m unittest discover -s tests
```

Target: seluruh suite tetap `OK`.

## Dokumentasi dan Release

Setiap fase wajib:

- menambah catatan `docs/CHANGELOG.md` pada `[Unreleased]`
- menambah tests sebelum commit final
- memperbarui `docs/DEVELOPMENT_STATUS.md` bila route/schema berubah
- memperbarui route/schema reference bila endpoint atau tabel berubah
- menjaga aturan tag = `APP_VERSION`

Implementasi awal hanya membuat filter. Tidak mengubah klasifikasi, jalur Discovery Hub, subtitle policy, atau semantik auto-add.
