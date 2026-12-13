# TMH Manual Finder — Provider & Query Reference

Status: **v1.10 development (unreleased)**
Last updated: 2026-12-13
Related: [`CHANGELOG.md`](CHANGELOG.md), [`DEVELOPMENT_STATUS.md`](DEVELOPMENT_STATUS.md),
[`TMH_DEVELOPMENT_ROADMAP.md`](TMH_DEVELOPMENT_ROADMAP.md)

Dokumen ini mencatat perilaku tab **Finder Manual → Cek ketersediaan langsung**
setelah slice v1.10: cakupan provider torrent/NZB, normalisasi kata kunci,
progressive broadening, skor kecocokan, dan panduan UI. Baca dokumen ini sebelum
mengubah `adult_availability.py`, `adult_torrent_discovery.py`,
`adult_nzb_discovery.py`, `discovery_indexers.py`, atau
`static/ui/views/finder-manual.js`.

## 1. Permukaan dan endpoint

| Permukaan | Endpoint | Scope cache |
| --- | --- | --- |
| Finder Manual (tab Discovery Hub) | `GET /api/adult/availability/search?q=&content=all\|english_adult\|jav&force=&nzb=&stage=` | `manual` |
| Katalog adult (kartu rilis) | `GET /api/adult/catalog/release/<uuid>/availability` | `release` |
| Feed/curated adult | internal `resolve_cached(scope="feed")` | `feed` |

- `q` divalidasi `validate_query()`: 2–120 karakter, karakter kontrol ditolak,
  dan URL ditolak sebelum ada pencarian indexer.
- `content` hanya memengaruhi kategori library dan apakah kode JAV dipakai
  sebagai query. `all` otomatis mendeteksi kode JAV.
- Rate limit manual: `MANUAL_RATE_LIMIT = 12` permintaan per
  `MANUAL_RATE_WINDOW = 60.0` detik per IP (`routes_adult.py`).
- `nzb=0` melewati jalur Usenet. `force=1` melewati cache hasil.
- `stage` membagi pencarian menjadi dua tahap: `local` (indexer publik + API
  key langsung seperti NZBGeek/NZBFinder, tanpa Prowlarr/Jackett), `configured`
  (hanya Prowlarr/Jackett), dan `all` (default, perilaku lama untuk pemanggil
  yang belum mengirim `stage`). Nilai lain ditolak 400. UI memakai `local`
  lebih dulu, lalu `configured`.
- `POST /api/torbox/add-cached` tetap menolak `cache_mode=cached` dengan 409
  untuk sumber yang belum terbukti cached; perilaku ini disengaja.

## 2. Alur resolver

1. `manual_release()` membangun payload berbentuk rilis katalog (tanpa URL
   upstream) dan menormalkan kode JAV (`sivr_544` → `SIVR-544`, kategori `jav`).
2. `resolve()` menjalankan `adult_torrent.search` dan `adult_nzb.search`
   paralel (`ThreadPoolExecutor(2)`) untuk satu varian query. Parameter `stage`
   diteruskan ke keduanya: `local` tidak menyentuh Prowlarr/Jackett, sedangkan
   `configured` hanya memanggil Prowlarr/Jackett. `configured_stage_summary()`
   melaporkan apakah tahap 2 punya indexer aktif.
3. Kandidat difilter `match_score` (ambang `MATCH_THRESHOLD = 0.72`), lalu
   hash torrent dicek ke TorBox per 25 hash (`_check_torbox_cached_hashes`).
4. Bila tidak ada kandidat cocok, resolver mencoba **satu** varian query
   berikutnya (lihat bagian 4).
5. `resolve_cached()` menyimpan hasil di memori: TTL **240 s** untuk hasil penuh,
   **60 s** bila ada error indexer/cache, maksimum **64** entri. Cache key =
   `scope | query | kategori | include_nzb | stage | 16 hex fingerprint API key`,
   sehingga berganti akun TorBox tidak memakai ulang hasil akun lain dan hasil
   tahap 1/tahap 2 tidak saling menimpa. `adult_torrent`/`adult_nzb` juga
   menyimpan cache pencarian per `(query, stage)`.

## 3. Matriks provider

### Torrent publik (`adult_torrent_discovery._SEARCHERS`)

| Provider | Sumber | Kategori/label | Batas |
| --- | --- | --- | --- |
| SolidTorrents | `solidtorrents.eu/api/v1/search` | `category=10` | 30 |
| APIBay | `apibay.org/q.php` | `cat=500` | 40 |
| Sukebei | `sukebei.nyaa.net` RSS | `c=2_2` | 40 |
| Knaben | `search_knaben_torrents` | `english_adult → [5000000]` | 30 |
| 1337x | `search_1337x_torrents` (mirror `TBH_1337X_MIRRORS`) | pencarian umum | 20 |
| BTDigg | `search_btdigg_torrents` (base `TBH_BTDIGG_BASE`) | DHT | 20 |
| TorrentsCSV | `search_torrentscsv_torrents` | CSV publik | 20 |

### Torrent terkonfigurasi (`_configured_searchers()`)

| Provider | Setting | Catatan |
| --- | --- | --- |
| Prowlarr | `prowlarr_url` + `prowlarr_api_key` | `want="torrent"`, kategori XXX `6000–6040` |
| Newznab/Jackett | `newznab_url` + `newznab_api_key` | `want="torrent"`; hanya baris dengan infohash/magnet yang dipakai |

Keduanya adalah **tahap 2**: hanya dipanggil pada `stage=configured` atau
`stage=all`, dan `stage=local` melewatinya. Prowlarr/Jackett hanya dipanggil
bila URL **dan** API key terisi. Jackett yang hanya menyediakan `.torrent`
tanpa `infohash` tidak menghasilkan baris torrent, karena TorBox membutuhkan
infohash. Karena beberapa tracker Prowlarr (mis.
Free JAV Torrent) mengembalikan baris `downloadUrl` tanpa `infoHash`, adapter
memindai seluruh respons dan berhenti setelah cukup baris valid, bukan memotong
40 baris pertama sebelum filter. Pencarian Prowlarr memakai
`_CONFIGURED_TIMEOUT = (5, 30)` karena satu pencarian cold memanggil semua
indexer dan butuh 8–40 detik; batas 10 detik lama membuatnya gagal
(`Max retries exceeded`) saat berjalan paralel dengan provider lain.

### NZB publik (`adult_nzb_discovery._SEARCHERS`)

| Provider | Metode |
| --- | --- |
| NZBIndex | RSS `nzbindex.com` |
| Binsearch | HTML `binsearch.info` |
| NZBKing | HTML `nzbking.com`, `video_only=True` |

### NZB terkonfigurasi (`_configured_searchers()`)

| Provider | Setting | Catatan |
| --- | --- | --- |
| NZBFinder | `nzbfinder_api_key` | Newznab XML, butuh akun premium |
| NZBGeek | `nzbgeek_api_key` | Newznab JSON, butuh akun premium |
| Newznab | `newznab_url` + `newznab_api_key` | `want="nzb"` |
| Prowlarr | `prowlarr_url` + `prowlarr_api_key` | `want="nzb"` |

NZBFinder dan NZBGeek adalah **tahap 1** (API key langsung, ikut `stage=local`);
Newznab/Jackett dan Prowlarr adalah **tahap 2** (`stage=configured`). Batas hasil
terkonfigurasi: `MAX_RESULTS_PER_INDEXER = 30` untuk jalur NZB, 40 untuk adapter
`discovery_indexers`.

## 4. Normalisasi dan progressive broadening

`adult_availability.query_variants(item)` mengembalikan maksimal
`MAX_QUERY_ATTEMPTS = 2` query unik:

| Kondisi | Varian 1 | Varian 2 |
| --- | --- | --- |
| Kode JAV di `external_id` | `SIVR-544` | `SIVR544` |
| Judul diawali kode (`SIVR-544 Judul…`) | judul lengkap | `SIVR-544` |
| Judul dengan tag kualitas (`[1080p] XXX`) | judul lengkap | core tanpa tag/kurung |
| Judul biasa | judul lengkap | hingga 6 kata kunci paling khas |

Aturan pendukung:

- `_leading_code()` konservatif: separator `-`/`_` selalu diterima, spasi hanya
  bila prefiks kapital, sehingga prosa seperti `Anal 123` bukan kode.
- `_core_query()` membuang isi kurung, resolusi (`1080p`, `2160p`, `4k`), codec
  (`x264`, `h265`, `hevc`), sumber (`webrip`, `bdrip`), dan tag (`XXX`, `mp4`).
- `_keyword_query()` memakai token ≥4 karakter, membuang stopword umum, maksimal
  6 kata.
- Broadening hanya berjalan bila percobaan sebelumnya **tidak menghasilkan
  kandidat cocok** dan pencarian itu sendiri tidak gagal total. Bila semua
  sumber error, resolver langsung menampilkan kegagalan (502) tanpa percobaan
  kedua.
- `scope="feed"` menonaktifkan broadening (`resolve(broaden=False)`) agar feed
  yang me-resolve banyak rilis tidak menggandakan query indexer.
- Pesan hasil menyebut varian yang berhasil
  (`Sumber ditemukan dengan variasi kata kunci: «…»`) atau bahwa varian longgar
  juga tidak menemukan apa pun.

## 5. Skor kecocokan

`match_score(item, candidate_title)`:

- Kode JAV yang cocok (dengan/tanpa separator) = **1.0** dan decisive.
- Selain itu memakai `metadata_engine._title_similarity`; bila ≥85% kata
  bermakna dari judul rilis muncul di kandidat, skor dinaikkan ke
  `coverage × 0.95` (toleran terhadap prefiks situs dan tag uploader).
- `MATCH_THRESHOLD = 0.72`, `COVERAGE_THRESHOLD = 0.85`.
- Setiap baris torrent/NZB di respons membawa `match_score` (3 desimal).
- UI menampilkan `Kecocokan N%` per baris.

## 6. Keamanan dan kredensial

- API key TorBox hanya dipakai di header pemeriksaan cache dan fingerprint cache;
  tidak pernah masuk respons.
- API key indexer dibaca dari database server pada setiap panggilan
  (`configured_credentials`); browser tidak pernah menerimanya.
- Baris NZB hanya membawa `nzb_item_id` opaque. Unduhan NZB terjadi server-side
  melalui `download_public_nzb` / `_download_configured_nzb`.
- Redirect unduhan dibatasi: Newznab/NZBFinder/Prowlarr harus origin yang sama;
  NZBGeek boleh berpindah host tetapi hanya di dalam `nzbgeek.info`.
- Browser tidak bisa meminta server mengambil URL arbitrer: query manual
  menolak URL, poster/rilis difilter ke `https`, dan magnet dibatasi panjangnya.
- `nzb_url` tidak pernah dikirim ke klien pada payload availability.

## 7. Bentuk respons (field penting)

```json
{
  "ok": true,
  "stage": "local|configured|all",
  "stage2": {"configured": true, "indexers": ["prowlarr", "newznab"], "torrent": true, "nzb": true},
  "release": {"title": "...", "category": "english_adult|jav", "...": "..."},
  "query": "query awal",
  "matched_query": "varian yang menghasilkan sumber",
  "query_attempts": [{"query": "...", "broadened": false}],
  "torrents": {"cached": [], "uncached": [], "unknown": []},
  "nzb": [],
  "cache": {"ok": true, "checked": 12, "cached": 3},
  "recommended_order": [{"id": "torbox_cached", "rank": 1, "count": 3}],
  "search": {"torrent": [], "nzb": [], "errors": []},
  "counts": {"cached": 3, "uncached": 9, "unknown": 0, "nzb": 2, "filtered": 5},
  "message": "",
  "elapsed_ms": 1840
}
```

`search.errors[]` kini memuat `query` selain `source`/`error`. Baris
`counts.filtered` menjumlahkan kandidat yang gugur di semua percobaan. Setiap
entri `search.torrent[]`/`search.nzb[]` juga membawa `error` bila provider
gagal (mis. `Max retries exceeded`), sehingga kegagalan Prowlarr bisa dibedakan
dari “tidak ada hasil”.

`stage2.configured=false` berarti tidak ada Prowlarr/Jackett aktif; UI tidak
memanggil tahap 2 sama sekali. `stage2.indexers` berisi id stabil
(`prowlarr`, `newznab`) tanpa URL atau API key, sehingga aman ditampilkan di
browser.

## 8. Perilaku UI (`static/ui/views/finder-manual.js`)

- `finderAvailabilityMeta()` menampilkan `Kecocokan N%` sebelum info
  source/ukuran/seed/leech.
- Panel menampilkan `Percobaan kata kunci: 1. «…» → 2. «…» (diperlonggar)` hanya
  bila `query_attempts` lebih dari satu.
- Blok collapsible **“Panduan kata kunci & indexer”** menjelaskan format kode
  JAV, judul berawalan kode, judul English tanpa tag kualitas, penambahan
  studio/situs, larangan URL, arti persentase kecocokan, dan daftar indexer
  aktif.
- Catatan pembuka form menyebut pencarian diulang otomatis dengan variasi yang
  lebih longgar.
- `runManualAvailability()` memanggil `stage=local` lebih dulu. Begitu respons
  tiba, panel langsung dirender dengan catatan **“Tahap 2 berjalan”**
  (menyebut Prowlarr/Jackett) selama `stage2.configured`; hasil tahap 1 sudah
  bisa dikirim ke TorBox.
- Tahap 2 lalu dipanggil dengan `stage=configured` dan digabung lewat
  `mergeAvailability()`: duplikat infohash disatukan (bucket terkuat menang,
  sumber digabung, seed/leech dan `match_score` tertinggi dipertahankan).
  Urutan akhir tetap Cached → NZB lengkap → Uncached indexer → Uncached
  Prowlarr.
- Grup **3 · Torrent uncached** membagi barisnya menjadi dua `<details>`
  collapsible: **“Aplikasi Indexer”** (publik + API key langsung) dan
  **“Prowlarr / Jackett”** (tahap 2). Bila Prowlarr/Jackett tidak aktif, tahap
  2 dilewati tanpa request dan panel menjelaskannya.
- Gaya memakai kelas `v6-manual__guide`, `v6-manual__guide-summary`,
  `v6-manual__tips`, `v6-availability__subgroup`, dan
  `v6-availability__stage` di `static/ui/gui-v6.css`.

## 9. Verifikasi

```powershell
$env:PYTHONWARNINGS="ignore"
python -m unittest tests.test_adult_availability
python -m unittest tests.test_discovery_indexers
python -m unittest tests.test_gui_v6_contract
node --check static/ui/views/finder-manual.js   # lewat salinan .mjs bila perlu
```

- `tests/test_adult_availability.py`: 57 test (varian query, broadening, skor,
  guard feed, cache, stage split, `stage2`, route `stage`).
- `tests/test_discovery_indexers.py`: 55 test (wiring provider, NZBGeek,
  redirect, probe koneksi + kategori XXX, pemindaian Prowlarr melewati baris
  tanpa infohash, stage `local`/`configured` di kedua modul discovery).
- `tests/test_gui_v6_contract.py`: kontrak UI skor/percobaan/panduan, dua
  tahap, dan subgrup Aplikasi Indexer/Prowlarr.
- Full suite terakhir: **1,355 test OK**; CI `main` hijau di `ubuntu-latest`
  dan `windows-latest`.

## 10. Commit slice v1.10

- `deb5e32` feat: wire extra adult finder indexers
- `97c0ae4` feat: broaden adult availability queries
- `4fe00f6` feat: show match confidence in manual finder
- `a1fbaf6` docs: record v1.10 manual finder work

## 11. Batasan yang diketahui

- Jackett/Torznab tanpa `infohash` tidak bisa dipakai untuk torrent.
- Prowlarr dipanggil dua kali per pencarian manual bila `nzb` aktif (sekali
  `want="torrent"`, sekali `want="nzb"`). Belum ada cache bersama; kandidat
  optimasi berikutnya.
- Broadening dibatasi dua percobaan; query yang sangat umum tetap bisa
  menghasilkan banyak kandidat dan difilter oleh `match_score`.
- Kategori XXX Prowlarr memakai rentang `6000–6040`; tracker yang memakai
  kategori non-standar perlu dipetakan di `_PROWLARR_CAT_MAP`.

## 12. Rencana berikutnya (P4)

1. ~~Panduan setup **Prowlarr/Jackett** untuk kategori XXX (Newznab `6000`,
   Torznab `6000–6040`) langsung di Pengaturan, termasuk contoh konfigurasi.~~
   Done: blok collapsible “Panduan Prowlarr/Jackett kategori XXX” di panel
   Indexer (`static/ui/views/settings-entry.js`, kelas `v6-settings-guide`).
2. ~~Tombol **tes koneksi** indexer terkonfigurasi (Prowlarr/Newznab/NZBFinder/
   NZBGeek) yang hanya memanggil endpoint server-side dan tidak pernah
   menampilkan API key.~~ Done: tombol **Tes koneksi** per URL mengirim
   `{setting, value, url}` ke `/api/settings/test-key`; probe melaporkan
   `xxx_categories`, `indexer_count` (Prowlarr), dan `categories_count`
   (Newznab caps). NZBGeek kini diuji lewat `t=caps`.
3. Kandidat lanjutan: cache bersama respons Prowlarr per query agar jalur
   torrent dan NZB tidak melakukan dua permintaan.

### 12.1 Kode uji koneksi

- `settings_service._probe_api_key(setting, value, url=...)` mengembalikan
  `valid` (True/False/None) plus detail `xxx_categories`, `indexer_count`,
  `categories_count` bila dapat dibaca.
- `XXX_CATEGORY_MIN = 6000`, `XXX_CATEGORY_MAX = 6099`; `_caps_category_ids`
  membaca caps XML (`<category id="6000">`) atau JSON, sedangkan
  `_prowlarr_category_ids` membaca `capabilities.categories` dari
  `/api/v1/indexer`.
- `/api/settings/test-key` meneruskan detail itu ke browser; key tidak pernah
  diserialisasi balik.
- Override host NZBGeek: `TBH_NZBGEEK_BASE` (default
  `https://api.nzbgeek.info`).
