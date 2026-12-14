# Inventaris & Peta Fungsi Tab Discovery

> Dokumen kerja, 2026-12-13. Scope: GUI v6 `state.view === "discover"` beserta
> endpoint yang dipanggilnya. Tujuan: (1) mendata apa yang benar-benar ada per
> tab, (2) menunjukkan titik tumpang tindih, (3) mengusulkan satu lapisan
> standar yang bisa dipanggil dengan variasi.

Referensi kode memakai `file:line` pada commit `de79cf7`.

---

## 1. Peta tab

Tab strip dibuat di `static/ui/gui-v6.js:3023` dan didispatch di `:3033-3057`.

| # | Label tab | Key | 18+ gate | Renderer | Sumber data utama |
|---|-----------|-----|----------|----------|-------------------|
| 1 | Film & Serial | `mainstream` | tidak | `renderMainstreamDiscover` `:3089` | `/api/discover` (TMDb + AniList) |
| 2 | Film Kurasi | `movies` | **tidak** (lihat §5.3) | `renderMovies` `:6938` | `/api/curated/feeds*` + `/api/movies/search` |
| 3 | English Adult 18+ | `adult` | ya | `renderAdultDiscover` `:3600` | `/api/adult/feed`, `/api/adult/search`, `/api/adult/nzb/*` |
| 4 | Discovery Feeds 18+ | `feeds` | ya | `renderFeeds` `:6823` | `/api/adult/feeds*` |
| 5 | Adults Media Finder | `finder` | ya | `renderFinder` `:4702` | `/api/adult/registry`, `/api/adult/finder/*` |
| 6 | Smart Indo Finder | `indo` | ya | `renderIndoFinder` `:5472` | `/api/adult/indo-finder`, `/api/adult/indo-site/*` |
| 7 | Finder Manual | `manual` | ya | `renderFinderManualTab` `:5009` | `/api/adult/availability/search` |

Di dalam tab 1 ada empat kategori katalog: **Film** (`general_movie`),
**Serial TV** (`tv_show`), **Anime** (`anime`), **Donghua** (`donghua`).
Tab 2 punya dua blok: **katalog kurasi** dan **Mesin Pencari Film**.
Tab 3 punya enam penyedia/pseudo-penyedia: `jav`, `english_adult`, `onlyfans`,
plus pseudo `free_nzb`, `free_torrent`, dan mode pencarian per penyedia.

Gate 18+ murni klien: `localStorage["tbh_adult_v2_gate"]`
(`gui-v6.js:117, 3197-3256`); tidak ada pemeriksaan consent di server. Server
menandai maksud gate secara data: sub-kurasi dewasa membawa `gate: true`
(`curated_films.feeds_payload`, D6) sehingga klien tidak menebak dari id.

---

## 2. Enam sumbu yang menentukan "rasa" setiap tab

Semua perbedaan antar-tab bisa dipetakan ke enam sumbu ini. Usulan standar
(§6) dibangun tepat di atas enam sumbu yang sama.

1. **Katalog** — bagaimana daftar dimuat: filter, sort, paging, drain, cache,
   guard permintaan usang, empty/error state.
2. **Kartu** — cover, badge, sub-line, aksi inline, kebijakan hover-reveal.
3. **Detail** — poster, metadata apa yang tampil, dari mana asalnya, apa yang
   bisa diedit, bagaimana rilis dicari.
4. **Unduh** — metode apa yang ditawarkan (WebDL / cached / uncached / NZB /
   yt-dlp / aria2c / stream), endpoint dan payload-nya.
5. **Cover** — field sumber, proxy/`srcset`, fallback saat gagal.
6. **Auto-add** — kategori Library yang ditulis, hint metadata, pemantauan,
   dan apa yang terjadi bila cover tidak ada.

### Izin aksi satu aturan (Fase 13 E1, 2026-12-14)

Keputusan "bisa kirim TorBox/WebDL/stream/lokal" tidak lagi dibaca dari string
provider. Server mengirim `capabilities{torbox, webdl, stream, nzb, local}` per
baris (`discovery_catalog.normalize_item` → `discovery_sources`), dan klien
memakai helper di `static/ui/core/media-contract.js`:
`capabilitiesOf()`, `canSendTorbox()`, `canSendWebdl()`, `canStream()`,
`canDownloadLocal()`. Kartu `adultCard`/`finderCard`/`indoCard` dan detail
`paintAdultDetail`/`paintFeedItem` memanggil `canSendWebdl()`. Baris dari
endpoint tanpa `capabilities` jatuh ke aturan lama (hanya `ok`/`conditional`
yang sendable, `indo_site` tidak pernah), jadi tab yang belum dimigrasi tidak
berubah. Kartu katalog hanya menampilkan label WebDL positif (`WebDL`,
`WebDL?`) dan tombol kirim muncul hanya bila host didukung; info "Website ini
tidak didukung TorBox WebDL" adalah satu-satunya pesan negatif dan hidup di
kartu sumber panel unduhan (`capabilityNote` di
`components/source-display.js`).

---

## 3. Detail per tab

### 3.1 Film & Serial (`mainstream`)

**Katalog.** `loadDiscover` `:2727` → `GET /api/discover`
(`routes_discovery.py:96-346`). Param: `category`, `feed`
(`trending|popular|top_rated`), `query`, `limit` (≤ 50), `offset`.
Cache server 12 batch per kunci, TTL ~10 menit (`routes_discovery.py:123-139`).
Sejak Fase 13 E2 kunci cache berprefix `v2:` dan baris dianotasi Library sebelum
disimpan (`annotate_title_library`), jadi cache hit tetap membawa status Library.
Kartu dirender inline (bukan builder bersama) di `:3156-3182`, grid `v6-grid`,
`Muat lebih banyak` memakai `has_more`. Filter klien: `hideLibrary` (`:3115`).
Drain katalog saat filter aktif dikerjakan Fase 11.2.

Item shape (`routes_discovery.py:204-217` / `:284-298`):
`id (tmdb:<id>|anilist:<id>)`, `tmdb_id`, `anilist_id`, `title`, `year`,
`rating`, `poster_url`, `overview` (240 char), `category`, `search_query`,
plus `episodes` untuk anime/donghua. Setelah E2 tiap baris juga membawa
`library_state` (`in_library|was_in_library|not_in_library`), `in_library`,
`was_in_library`, `library_count`, `library_match`, dan `was_library_match`
(khusus tombstone: `deleted_at`, `delete_reason`).

**Kartu.** Poster `posterAttrs(it.poster_url)` → `srcset` 185/342/500 untuk
TMDb, proxy untuk AniList (`:3159-3162`). Badge: label kategori, `★ rating`,
badge In/WAS/NOT-IN Library. `discoveryBadgeNode`/`discoveryStatusNode` dan
filter `hideLibrary` membaca `item.library_state` lebih dulu; indeks lokal tetap
jadi fallback untuk baris negatif (bisa mencocokkan `tmdb_id`/series). Sub-line:
tahun + jumlah episode. Klik → `openDiscoverDetail`. Cover tampil langsung
(tanpa hover-reveal).

**Detail.** `openDiscoverDetail` `:2934-3012`. Poster memakai
`src: item.poster_url` **mentah** (`:2948`) — TMDb di-hotlink tanpa `srcset`,
AniList di-hotlink tanpa proxy; `onerror` menghapus gambar dan menyisakan
inisial. Metadata: sinopsis, label kategori, tahun, rating, jumlah episode,
badge Library. Serial menampilkan input Season/Episode. Aksi: satu tombol
**Cari rilis**. Tidak ada edit poster/enrich/rating.

**Unduh.** `runReleaseSearch` `:2846-2915` → `POST /api/discover/search-cache`
(`routes_discovery.py:804-903`), lalu tiap baris `releaseRowNode` `:2797`
memanggil `downloadRequest("torrent"|"usenet", …)` sehingga klien mengirim
`POST /api/download/submit` dengan
`{kind, magnet|nzb_url, cache_mode, title, category, season, episode,
poster_url, metadata, replace_media_id, delete_remote_on_replace}`
(`:2825-2836`). `metadata` dibangun `:2805-2815` dengan `_metadataSource`
`tmdb` atau `anilist`. Tidak ada WebDL, tidak ada streaming langsung, tidak ada
unduhan lokal.

**Auto-add.** `TORBOX_MONITOR.track(...)` `routes_discovery.py:1331-1347` →
pemantauan → `auto_import_torbox` (`torbox_monitor.py:334-371`). Kategori
mengikuti payload (`general_movie`, `tv_show`, `anime`, `donghua`).

---

### 3.2 Film Kurasi (`movies`)

**Katalog A — kurasi.** `renderCuratedFeeds` `:6947` → `loadCuratedFeeds`
`:7226` → `loadCuratedItems` `:7251`. Endpoint `GET /api/curated/feeds`
(`routes_curated.py:59`) dan `GET /api/curated/feeds/<sub>` (`:65-150`).
Dua main: `general_movies` dan `sexiest_all_time` (kategori
`english_adult`), dengan sub seperti `general_top_500`, `sexiest_soft`,
`sexiest_porn_db` (`curated_films.py:77-148`).
Filter server lengkap: `q`, `year_from/to`, `rating_min`, `genre(+mode)`,
`duration_min/max`, `metadata=all|complete|incomplete|poster|no_poster`,
`director`, `cast`, `sort` (12 nilai), `page`, `per_page`. Cache 12 jam +
SQLite persisten (`curated_films.py:43, 1133-1190`). Rate limit crawl 6/menit,
sumber 12/menit (`routes_curated.py:22-24`).

Item shape (`curated_films.py:1066-1094`): `id`, `feed`, `provider`,
`provider_id`, `page_url`, `title`, `thumb`, `poster_url`, `year`, `rank`,
`overview`, `director`, `cast`, `actresses`, `genres`, `rating`,
`rating_source`, `age_rating`, `duration_sec`, `media_type`, `category`,
`site_label`, `tomato_score`, `quality`.

**Katalog B — Mesin Pencari Film.** `movieSearchPanel` `:7331` →
`GET /api/movies/search?q=` (`routes_movies.py:49`). Tanpa paging, tanpa cache.
Hasil di-render dengan `feedCard` yang sama.

**Kartu.** `feedCard` `:7458-7513`. Cover `item.thumb || item.poster_url`
(hanya `https`) via `displayImageUrl` + `posterAttrs`; inisial selalu
dirender lebih dulu sebagai fallback. Badge: `site_label`, durasi,
`Tomat NN%`, badge Library. Sub-line: tahun, rating, jumlah tayangan.
Kelas `v6-card--adult v6-card--hover-cover` (`:7495`) → **cover
disembunyikan sampai hover**, termasuk untuk film kurasi non-dewasa.

**Detail.** Tidak ada detail khusus kurasi; `openFeedItem` `:7536` →
`paintFeedItem` `:7602`. Untuk `media_type === "movie"` server mengisi
`data.poster_url` dari TMDb (`movie_feeds.resolve_item_sources`
`movie_feeds.py:756-892`). Metadata tampil: site label, tahun, Tomat, rating,
`rating_source`, sutradara, 4 pemain, sinopsis, status TMDb ("key belum
diatur" / "metadata tidak ditemukan"), trailer, sampai 4 tautan sumber.
Film kurasi dewasa tidak lewat TMDb (`curated_films._adult_sources`
`curated_films.py:1365-1442`): hanya baris kurasi + tautan halaman asli.
Tidak ada field yang bisa diedit.

**Unduh.** `GET /api/curated/feeds/<sub>/<film_key>/sources` (`:7588`) atau
`/api/movies/search/sources` untuk hasil pencarian (`:7580`). Baris yang
ditawarkan: cached / uncached / unknown-cache torrent dan NZB. **Tidak ada
WebDL** (`webdl: "unsupported"`), **tidak ada stream/lokal**
(`streams_unsupported`). Pengiriman lewat `downloadRequest("torrent"|"usenet")`
→ `POST /api/download/submit`; meta dari `feedDownloadMeta` `:7515-7534`.

**Auto-add.** Sama seperti §3.1. Kategori: `general_movie` untuk kurasi
umum, `english_adult` + `_roxxySource` untuk sub dewasa.

---

### 3.3 English Adult 18+ (`adult`)

**Katalog.** `renderAdultDiscover` `:3600`, loader `loadAdultFeed` `:3341`.
Tiga jalur endpoint (`:3377-3389`): `GET /api/adult/nzb/search`,
`GET /api/adult/nzb/torrents`, `GET /api/adult/search` (bila ada `q`) atau
`GET /api/adult/feed` (`routes_adult.py:376-386, 468-478, 505-526`).
Penyedia dari `GET /api/adult/providers` (`adult_discovery.providers_payload`
`adult_discovery.py:2217`). Paging maksimum 20 halaman
(`adult_discovery.py:58, 1788`), cache 600 s per provider/mode/page.
Query minimal 2 karakter. **Sejak D6** urutan hasil mengikuti server kecuali
mode `size` dipilih dan penyedia memang menawarkannya (baru diurutkan menurun
berdasarkan ukuran); catatan "seeds lalu rasio" untuk torrent tetap benar.

Item shape: `provider`, `provider_id`, `page_url`, `title`, `thumb`,
`duration_sec`, `file_size`, `views`, `rating`, `published`, `tags`,
`site_label`, `source_kind`, plus `seeders/peers/leechers/health_ratio/
sources/magnet` untuk torrent. **Tidak ada `id` stabil.**

**Kartu.** `adultCard` `:3779-3879`. Cover `posterAttrs(thumb || poster_url)`,
selalu diproksikan bila bukan TMDb. Badge: site label, `WebDL`/`WebDL?`
(hanya label positif), sumber torrent, ukuran, durasi, badge Library — badge
Library tidak pernah terisi status karena item tidak membawa `library_state`.
Info "website tidak didukung WebDL" tidak ada di kartu katalog; tempatnya di
kartu sumber panel unduhan (`capabilityNote`). Aksi inline: tautan halaman
rilis dan **Send to TorBox** (WebDL) hanya bila host didukung. Klik
diarahkan menurut `source_kind` (`usenet`/`torrent`/lainnya).

**Detail.** `openAdultProviderDetail` `:5961` → `paintAdultDetail` `:6040`.
Dua panggilan paralel: `GET /api/adult/detail` (`routes_adult.py:923`) dan
`POST /api/adult/streams` (`:1012`). Poster =
`proxiedImage(page.poster || merged.poster || merged.thumb)`;
**`tpdb.poster_url` yang sudah dikirim server diabaikan** (`:6043` vs `:6050`).
Metadata: site label, durasi, rating, tayangan, tag WebDL, sinopsis dari
halaman (`page.description || tpdb.plot`), sampai 8 tag, catatan Library yang
teks kategorinya di-hardcode. Tidak ada edit.

**Unduh.** Semua lewat `downloadRequest()` → `POST /api/download/submit`:
`kind: webdl` (kategori dipaksa server `english_adult`), `torrent`/`usenet`
cached-uncached, `local` untuk yt-dlp/aria2c, plus pencarian torrent
alternatif. Pemutar web/VLC/MPV **tidak** dirender di detail tab ini
(`:6148-6154`).

**Auto-add.** Dispatcher memanggil core yang sama: `add-cached` → monitor;
WebDL → `webdl_service._webdl_submit` `webdl_service.py:141-273`; lokal →
antrean Roxxy. Kategori selalu `english_adult`.

---

### 3.4 Discovery Feeds 18+ (`feeds`)

**Katalog.** `renderFeeds` `:6823`, `loadFeedItems` `:6735` →
`GET /api/adult/feeds/<feed>?page=N&force=1` (`routes_adult.py:395`).
Definisi feed: `best_all_time`, `sexiest_all_time` (delegasi ke
`movie_feeds.build_payload()`), `for_you` (personal berbasis preferensi)
(`adult_feeds.py:39-61`). Cache 600 s per feed+halaman. Paging maksimum 20.
Item shape `adult_feeds.py:172-210`: mirip feed lain, plus `poster_url`
untuk baris film.

**Kartu & detail.** `feedCard` + `openFeedItem`/`paintFeedItem` — **kode yang
sama persis dengan Film Kurasi**. Sumber detail
`GET /api/adult/feeds/<feed>/<id>/sources` (`routes_adult.py:412`).
Untuk feed non-film, metadata halaman (`page_meta`: og:title/description/
og:image/duration) **tidak dirender**; hanya tag row + ketersediaan + baris
unduh. Stream player TIDAK dirender di sini untuk film; `feedStreamNode`
merender baris stream + `roxxyPlayerBar` bila payload membawa `streams`.
WebDL rilis halaman memakai `POST /api/adult/feeds/<feed>/<id>/webdl`
(kategori dipaksa `english_adult`, `routes_adult.py:441-465`).

**Unduh & auto-add.** Semua lewat `POST /api/download/submit`: torrent/NZB
`kind: torrent|usenet`, WebDL rilis halaman (`webdl`), dan **stream langsung**
`kind: webdl_hoster` yang hanya mengirim `{url, title, source_key}`
(`:7847-7850`) sehingga kategori/metadata hilang — beda dengan tab adult. Lokal
yt-dlp/aria2c tidak ditawarkan dari detail ini.

---

### 3.5 Adults Media Finder (`finder`)

**Katalog.** Registry `GET /api/adult/registry` (`routes_adult.py:124`),
pencarian `GET /api/adult/finder/search?page&per_page=24&order&q&sites&content&smart=1`
(`:657`). Hasil: `items`, `has_more`, `configured`, `smart_applied`,
`manual_sites`, `warnings`, `sites`. Item berasal dari `adult_site_search`
(`_item` `adult_site_search.py:667-742`), cover hasil derivasi halaman
(`adult_streams.page_metadata`), bukan TMDb/ThePornDB.

Pemilih situs adalah `<details>` multi-checkbox; tanpa kata kunci, tepat satu
situs akan membuka halaman browse publiknya (`search.browse`), sedangkan
beberapa situs tetap butuh kata kunci (server menolak multi-site browse dengan
400). Tanpa situs terpilih, halaman menampilkan kartu registry.

**Kartu.** `finderCard` `:4154`; cover `coverAttrs(poster_url || background_url)`;
badge konten/WebDL/Library; aksi WebDL langsung dari kartu (`:4200`).

**Detail.** `openFinderDetail` `:4511` / `openSiteFinderDetail` `:4519`,
painter `paintFinderDetail` `:4430`. Empat panggilan: `/related`, `/sources`,
`/availability`, `/release` (`routes_adult.py:694-830`). Poster
`proxiedImage(merged.poster_url || merged.background_url)`. Metadata dari
kartu situs; ketersediaan dikelompokkan `cached/uncached/unknown` dengan
rekomendasi `torbox_cached > nzb > torrent_uncached`
(`adult_local_sources.py:1114-1131`).

**Unduh.** `downloadRequest()` → `POST /api/download/submit`: torrent/NZB,
WebDL halaman, lokal yt-dlp/aria2c. Kategori: `jav` bila
`detail.category === "jav"` atau `metadata_endpoint === "jav"`, selain itu
`english_adult` (`finderDownloadMeta` `:4257`).

---

### 3.6 Smart Indo Finder (`indo`)

**Katalog.** `GET /api/adult/indo-finder?sort&page&q&sites`
(`routes_adult.py:481` → `adult_indo_finder.find`). Respons kaya:
`items`, `warnings`, `queries`, `intent`, `expansion`, `duplicates_merged`,
`feeders`, `auto_add`, `smart_message`, `sites`. Katalog situs:
`GET /api/adult/indo-site/category` (`:847`). Tempel tautan:
`POST /api/adult/link/resolve` (`:5255`).

**Kartu.** `indoCard` `:5619`, cover `posterAttrs(thumb || poster_url)`.
Detail `openIndoSiteDetail` `:5812` → `/indo-site/detail` + `/indo-site/streams`
(`routes_adult.py:864, 882`), painter `paintIndoSiteDetail` `:5868`,
poster `proxiedImage(poster_url || thumb)`.

**Unduh & auto-add.** `downloadRequest()` → `POST /api/download/submit`:
WebDL `kind: webdl_link` (kategori `indo`), lokal `kind: local`, torrent/NZB
`kind: torrent|usenet`. `auto_add.category = "indo"`
(`adult_indo_finder.py:630-637`).

**Catatan penting.** Situs Indo adalah halaman web, bukan magnet/NZB, dan
host-nya tidak dapat diunduh TorBox hosted. **Sejak D7** payload tidak lagi
mengiklankan WebDL: `indo_sites._item`/`detail` memberi `webdl: "unsupported"`
untuk `source_kind = "indo_site"`, `adult_indo_finder._decorate` menormalkan
ulang, `indoCard` tidak merender badge/tombol, `paintIndoSiteDetail` hanya
menyisakan tautan halaman + pemutar + unduhan lokal, dan tempel-tautan
menyembunyikan tombol kirim kecuali `hoster_supported === true` (route
`/api/adult/link/webdl` menolak host lain dengan 400). Torrent/NZB hasil
pencarian Indo tetap boleh ke TorBox.

---

### 3.7 Finder Manual (`manual`)

**Katalog.** Tidak ada katalog dan **tidak ada poster sama sekali**. UI
`static/ui/views/finder-manual.js`: `GET /api/adult/availability/search?q&content&stage=local|configured&force=1`
dipanggil dua tahap lalu digabung di klien (`mergeAvailability` `:136`).
Baris ketersediaan: `id`, `title`, `site`, `network`, `date`, `external_id`,
`poster_url`, `url`, `metadata_endpoint` (`adult_availability.py:213-228`).

**Unduh.** `finderSendSource` (`:412-442`) memanggil
`downloadRequest(kind)` → `POST /api/download/submit` dengan
`{kind, cache_mode, title, category, poster_url, magnet|nzb_indexer+
nzb_item_id}`. `poster_url` selalu string kosong dari server
(`adult_availability.py:164-182`), jadi auto-add berjalan tanpa cover.
Kategori `jav`/`english_adult` — satu-satunya permukaan adult yang bisa
mengisi `jav`.

---

## 4. Matriks perbandingan

| Aspek | Film & Serial | Film Kurasi | English Adult | Feeds 18+ | Finder | Indo | Manual |
|---|---|---|---|---|---|---|---|
| Endpoint katalog | `/api/discover` | `/api/curated/feeds*` | `/api/adult/feed|search|nzb/*` | `/api/adult/feeds/<id>` | `/api/adult/finder/search` | `/api/adult/indo-finder` | `/api/adult/availability/search` |
| Paging | offset + `has_more` | server page / crawl `more` | page ≤ 20 | page ≤ 20 | page + `per_page=24` | page | dua tahap |
| Filter | feed + query + hideLibrary | 12 filter + sort | provider/mode/query | feed | site/content/order/smart | sort/query/sites | q/content/stage |
| Cache server | ~10 menit | 12 jam + SQLite | 600 s | 600 s | — | — | — |
| Builder kartu | inline `:3156` | `feedCard` | `adultCard` | `feedCard` | `finderCard` | `indoCard` | — |
| Cover saat diam | tampil | hover | hover | hover | hover | hover | — |
| `srcset` TMDb | ya (kartu) | ya | ya | ya | ya | ya | — |
| Proxy non-TMDb | ya | ya | ya | ya | ya | ya | — |
| Detail | `openDiscoverDetail` | `openFeedItem` | `openAdultProviderDetail` | `openFeedItem` | `openFinderDetail` | `openIndoSiteDetail` | — |
| Poster detail | URL mentah | thumb → tmdb | page → merged | thumb → tmdb | merged → background | poster → thumb | — |
| Metadata kaya | sinopsis/rating/eps | TMDb penuh | halaman + tag | halaman (tak dirender non-film) | halaman | halaman | — |
| Edit poster/enrich | tidak | tidak | tidak | tidak | tidak | tidak | — |
| WebDL | tidak | **tidak** | ya | ya (rilis halaman) | ya | **tidak** (D7) | tidak |
| Cover via proxy | ya | ya | **sebagian** | **sebagian** | ya | ya | — |
| Stream langsung | tidak | tidak | opsi unduh saja | baris stream + player | opsi unduh | opsi unduh | tidak |
| yt-dlp/aria2c | tidak | tidak | ya | tidak | ya | ya | tidak |
| Pemutar web/VLC/MPV | tidak | tidak | **tidak** | ya | ya | tidak | tidak |
| Payload kategori | klien | klien | dipaksa server | campuran | klien | klien | klien |
| Cover saat import | hint `poster_url` | `metadata.poster` | page poster | `metadata.poster` | poster | poster | **kosong** |

---

## 5. Duplikasi dan tumpang tindih (terukur)

Diurutkan dari yang paling mahal untuk dirawat.

1. **Lima renderer katalog** (`:3089`, `:6947`, `:3600`, `:6735/+6823`,
   `:4702`, `:5472`, `:5009`) masing-masing mengurus loading, error, empty,
   paging, guard `loadedKey`/`pending`, dan force refresh dengan cara sendiri.
   Hanya tab 1 yang punya drain filter; hanya tab 2/3 yang punya guard
   `pending` eksplisit.
2. **Sembilan permukaan kartu video** menyalin markup yang sama: lima di
   Discovery (`feedCard`, `adultCard`, `finderCard`, `indoCard`, kartu inline
   Film & Serial) ditambah `renderLibraryCard` (`views/library-grid.js:9`),
   kartu Trakt (`views/trakt-entry.js:83`), rail Top 10
   (`views/home-rails.js:83`), dan kartu hasil tempel Indo (`:5223`).
   Semuanya menyalin urutan: fallback inisial → `<img no-referrer>` →
   `onerror` hapus → badge row → sub-line. Kebijakan badge Library, hover,
   aksesibilitas, dan `srcset` berbeda-beda; mis. kartu Trakt tidak punya
   `role`/`aria-label`, kartu Library tidak punya badge Library (benar) tetapi
   juga tidak memakai builder bersama.
3. **Tujuh detail painter** dengan urutan cover berbeda-beda (§4). Kasus
   "detail tanpa cover" punya empat perilaku berbeda: URL mentah, thumb→TMDb,
   page→merged, merged→background.
4. **Cover tidak pernah "dijanjikan" pada auto-add.** `add-cached`
   mengambil `payload.poster_url || metadata.poster`, tetapi Finder Manual
   mengirim `poster_url: ""` dan tanpa `metadata.poster`; adult detail
   mengabaikan `tpdb.poster_url`; curated NZB tidak mengirim `poster_url`
   (bergantung pada `metadata.poster` yang hanya terisi bila `thumb` https).
   Tidak ada satu pun jalur yang menandai `poster_status="pending"` agar
   worker import mencoba lagi.
   **Status: selesai di D5.** Envelope kini selalu membawa
   `poster: {url, source, status}`; `pending` diselesaikan sekali oleh
   `torbox_sync._resolve_import_posters` dan hasilnya dicatat (`found` +
   `poster_source`, atau `missing` + sumber retry).
5. **Kategori ditentukan di klien** pada hampir semua jalur, dengan tabel
   berbeda: `feedDownloadMeta` (`general_movie`/`english_adult`),
   `finderDownloadMeta` (`jav`/`english_adult`), `adultWebdlPayload`
   (`english_adult`), Indo (`indo`), manual (`jav`/`english_adult`). Server
   hanya memaksa kategori di WebDL adult.
6. **Stream langsung mengirim payload berbeda**: child feed memakai
   `kind: webdl_hoster` dengan `{url, title, source_key}`; tab adult memakai
   `kind: webdl` dengan `metadata + poster_url + category`. Keduanya kini lewat
   `POST /api/download/submit`, tetapi item yang sama masih bisa masuk Library
   dengan kategori berbeda tergantung dari tab mana dikirim.
7. **Gate 18+ tidak konsisten**: `switchDiscoverTab("movies")` memuat kurasi
   tanpa gate, padahal main `sexiest_all_time` berkategori `english_adult`.
   Sementara `feeds`, `finder`, `indo`, `adult` semuanya digate.
   **Status: selesai di D6.** Sub berkategori dewasa kini membawa `gate: true`
   dari server; `renderCuratedFeeds` menampilkan `adultGateNode` dan
   `loadCuratedItems` menolak fetch sebelum konfirmasi. Main
   `General Movies` dan Mesin Pencari Film tetap tanpa gate.
8. **`sexiest_all_time` dipakai dua arti**: main kurasi dewasa di Film Kurasi,
   dan feed film Rotten Tomatoes berkategori `general_movie` di Feeds 18+.
   **Status: selesai di D6.** Feed Rotten Tomatoes kini `rt_sexiest_all_time`
   (`FEEDS`, `movie_feeds.FEED_ID`, `MOVIE_FEED_ID`); id lama dipertahankan
   sebagai `FEED_ALIASES` agar bookmark/klien lama tidak 404, tetapi tidak
   diiklankan lagi.
9. **WebDL tidak seragam**: Film Kurasi tidak pernah menawarkan WebDL;
   Feeds 18+ menawarkan untuk rilis halaman; adult menawarkan untuk item dan
   halaman. Bila payload feed 18+ kehilangan `webdl`, tombol akan memanggil
   endpoint feed non-adult dan 404.
10. **Pemutar media tidak seragam**: hanya Feeds 18+ yang merender
    `roxxyPlayerBar`; tab adult dan Indo tidak, walau stream sudah dianalisis.
11. **Badge Library kosong di tab adult** karena item tidak membawa
    `library_state`, sedangkan Feeds 18+ membawanya.
12. **Sort bertentangan dengan label** di tab adult (ukuran file vs seeds).
    **Status: selesai di D6.** Pengurutan ulang hanya terjadi bila mode `size`
    aktif dan penyedia menawarkannya; mode lain memakai urutan server.
13. **Cache/TTL dan rate limit berbeda** tanpa alasan domain: 10 menit,
    12 jam, 600 s, tanpa cache. Retry/force pun tidak seragam.
14. **Registry card dan banner situs mem-bypass proxy** (`site.cover_url`
    di-hotlink, `:4087-4098, 4889-4908`), satu-satunya cover yang tidak lewat
    `posterAttrs`. **Status: selesai di D8.**
15. **Tidak ada `id` stabil di tab adult**, sehingga detail memakai
    `provider+provider_id`, sementara tab lain memakai `id`.
    **Status: selesai di D5b.** `discovery_catalog.normalize_item` menambah
    `id` = `"<provider>:<provider_id>"` bila baris belum punya `id`, plus
    `stable_id` untuk semua baris; id feed/kurasi yang sudah ada tidak diubah.
16. **Metadata yang sudah tersedia dibuang**: `tpdb.poster_url` (adult detail),
    `page_meta` (Feeds 18+ non-film), `rank/quality/rating_source` (kartu
    kurasi).
    **Status cover: selesai di D8 lanjutan.** Kartu dan detail tidak lagi
    menulis daftar kunci cover sendiri; semuanya memanggil `coverUrlFrom(item)`
    sehingga `poster.url`, `thumb`, `poster_url`, dan `tpdb.poster_url` dibaca
    dengan urutan yang sama.
17. **Edit/enrich hanya ada di detail Library**, tidak di Discovery, padahal
    endpoint-nya (`/poster/retry`, `/poster/manual`, `/enrich`) netral
    terhadap asal item.
18. **Tiga definisi "kategori"**: `DISCOVERY_CATEGORIES` (katalog),
    `DOWNLOAD_CATEGORIES` (`download_service.py:19-22`), dan label UI
    (`CAT_LABELS`). Ketiganya harus diubah bersamaan.
19. **Situs Indo menawarkan TorBox yang tidak mungkin berhasil**: badge/tombol
    WebDL dirender untuk `source_kind = "indo_site"` (`:5637-5697`,
    `:5882-5946`, `:5270-5284`) padahal host situs tidak didukung TorBox
    hosted; kegagalan baru terlihat setelah submit.
    **Status: selesai di D7.** Payload situs `webdl: "unsupported"`, kartu dan
    detail tidak merender badge/tombol TorBox, tempel-tautan hanya menawarkan
    WebDL untuk hoster terdaftar, dan `/api/adult/link/webdl` menolak host
    lain dengan 400.
20. **Kartu tidak wajib satu builder**: karena tidak ada aturan tunggal, kartu
    baru (Trakt, Top 10, playlist) lahir dengan badge/aksesibilitas berbeda;
    badge Library hanya dijamin di Discovery, bukan di semua permukaan
    non-Library.
    **Status sebagian (D7 lanjutan):** keempat kartu Discovery kini memakai
    satu `libraryStatusNode` di baris badge media (tiga keadaan) dan tidak lagi
    merender tombol "Halaman rilis"/daftar "Juga di" di body. `finderCard` dan
    `indoCard` tidak lagi memakai `finderLibraryBadge` di kartu. **Status: selesai.**
    D1b memindahkan `v6-poster-card`/`v6-related-card` ke
    `coverImage(coverAttrs(...))` + `libraryStatusNode` yang sama.
21. **Proxy cover belum wajib di semua permukaan dewasa**: endpoint
    `/api/discover/poster-proxy` sudah punya DoH pin + cache, tetapi detail
    feed memakai `displayImageUrl` yang hanya memproksikan `film-adult.video`
    (`:7542-7557`), penggantian poster film memakai URL mentah (`:7608-7627`),
    kartu registry (`:4087`) dan banner situs (`:4889`) memakai
    `site.cover_url` mentah, kartu Roxxy memakai `item.poster` mentah
    (`:8842`), dan detail Film & Serial hotlink AniList (`:2948`). Di ISP yang
    memblokir host tersebut, cover gagal padahal server bisa mengambilnya.
    **Status: selesai di D8.** Kartu registry, banner situs, kartu Roxxy, dan
    `relatedCard` memakai `coverAttrs`/`coverSrc`; tidak ada lagi
    `proxiedImage` lokal. Payload WebDL Roxxy mengirim URL HTTPS mentah (bukan
    path proxy) agar server bisa mengunduh cover. Tes:
    `test_registry_and_banner_covers_use_the_proxy`,
    `test_roxxy_poster_and_related_cards_use_the_proxy`,
    `test_roxxy_webdl_sends_the_raw_cover_not_the_proxy_path`.
22. **Regresi cover tidak terlihat sebagai angka.** Proxy hanya cache di disk,
    tanpa hitungan; baris Library tanpa cover hanya muncul di grid. **Status:
    selesai di E4.** Proxy menyimpan hitungan hit/fetch/error di memori per
    host; `GET /api/discovery/cover/health` menambah bucket Library dari
    `media_items.poster_status` dan maks 20 baris `missing` (id/judul/status).
    Panel Settings read-only; retry memakai `POST
    /api/media/<id>/poster/retry`.

---

## 6. Usulan: satu lapisan "Discovery Core"

Prinsip: **satu implementasi per sumbu, varian dinyatakan sebagai data
(spec), bukan sebagai salinan kode.** Provider tetap boleh punya aturan
sendiri, tetapi aturan itu menjadi *capability flag* di spec, bukan bifurcasi
di dalam renderer.

### 6.1 Kontrak data server (satu bentuk item + satu bentuk respons)

**Status: selesai (D5b).** `discovery_catalog.py` menormalkan tujuh adapter;
endpoint lama tetap ada (kompatibel) dan kini mengembalikan bentuk ini.

```
item = {
  id, source_key, source_kind,        # id stabil: "<source>:<native id>"
  title, year, overview, rating, genres, duration_sec, episodes,
  poster: {url, source, width_hint},  # source: tmdb|anilist|page|site|none
  page_url, category, media_type,
  library_state,                       # in_library|was_in_library|not_in_library
  capabilities: ["webdl", "stream", "nzb", "local"],
  raw: {...}                           # payload asli, tidak dirender langsung
}

response = {
  ok, items[], page, has_more,
  providers[], warnings[], notices[],
  auto_add: {enabled, category, note},
  cache: {hit, built_at, ttl},
}
```

Keuntungan langsung: tab adult mendapat `id` dan `library_state`, Finder
Manual mendapat `poster` eksplisit (boleh kosong dengan `source: "none"`),
dan semua tab bicara bahasa yang sama ke UI.

### 6.2 Modul klien (satu folder, lima berkas)

`static/ui/core/discovery/` (kartu dipakai seluruh aplikasi, jadi `video-card.js`
boleh berada di `static/ui/core/`)

| Modul | Fungsi tunggal | Varian lewat |
|---|---|---|
| `catalog.js` | `renderCatalog(host, spec)` — filter bar, grid, empty/error, paging + drain, guard `loadedKey`, force, hide-in-library | `spec.fetch(query)`, `spec.filters[]`, `spec.paging`, `spec.cacheLabel` |
| `video-card.js` | `videoCard(item, spec)` — fallback inisial, cover, badge slot, sub-line, aksi, hover policy, aksesibilitas | `spec.badges[]`, `spec.actions[]`, `spec.hoverReveal`, `spec.libraryBadge` |
| `detail.js` | `openDiscoveryDetail(item, spec)` — poster, metadata rows, actions, panel rilis | `spec.metadataRows(item, data)`, `spec.sources(data)`, `spec.coverOrder` |
| `cover.js` | `resolveCover(item, ctx)` + `coverAttrs(url)` — urutan fallback, `posterAttributes`, proxy wajib non-TMDb | `ctx.prefer` (tmdb/page/site), `ctx.proxy` |
| `download.js` | `downloadRequest(kind, spec)` - satu envelope, satu endpoint dispatcher | `spec.kind` (`torrent`, `usenet`, `webdl`, `webdl_link`, `webdl_hoster`, `local`), `spec.category` |

`download.js` (D4, done) mengembalikan `{endpoint, body}` dan pemanggil tetap
mengirim lewat `api()` bersama; aturan kategori/poster/field hanya ada di satu
tempat. D4b (done) menambahkan `POST /api/download/submit` sebagai dispatcher
kanonik di atas `discovery_sources.prepare` + `download_service`, dan endpoint
lama (`/api/torbox/add-cached`, `/api/adult/webdl`, `/api/adult/link/webdl`,
`/api/torbox/webdl/add`, `/api/roxxy/local/start`) menjadi shim tipis ke core
yang sama. E3 (done) memindahkan seluruh pemanggil klien ke dispatcher:
`DOWNLOAD_ENDPOINTS` hanya berisi `submit`, tiap builder menulis `kind`, dan
tidak ada lagi literal endpoint lama di `static/ui`. Tidak ada URL yang
berubah.

### 6.3 Resolusi cover berlapis (menjawab "detail tanpa cover")

Satu urutan, dipakai kartu **dan** detail:

```
1. item.poster.url                      (sudah final)
2. item.poster_source                   (field server eksplisit)
3. thumb / background_url               (feed/site)
4. page_meta.poster                     (og:image / JSON-LD)
5. tpdb.poster_url                      (bila provider menyediakannya)
6. kosong → inisial + status "missing"
```

Aturan tambahan:

- Detail **selalu** memakai `posterAttributes()` (srcset/proxy), tidak pernah
  URL mentah. Ini menghapus hotlink AniList dan `site.cover_url`.
- Bila langkah 1–5 gagal, detail menampilkan tombol **"Cari cover"** yang
  memanggil `POST /api/discovery/cover/resolve` (baru) dengan
  `{item, source}`; server mencoba provider yang relevan
  (TMDb/AniList/TPDB/og:image). Endpoint ini tipis di atas
  `metadata_engine.download_poster_image_result` yang sudah ada.
- **Poster promise saat auto-add**: envelope selalu membawa
  `poster: {url, source, status}` (D5, done). Bila kosong, kirim
  `status: "pending"`, dan worker import menjalankan langkah 1–5 sekali lagi
  sebelum menulis baris Library. Bila tetap gagal, baris tetap dibuat dengan
  `poster_status="missing"` (perilaku sekarang) **plus** `poster_source`
  yang bisa di-retry dari detail Library — bukan diam-diam kosong.

### 6.4 Satu registry sumber & kategori (server)

**Status: selesai (D4b, 2026-12-13).** Registry permintaan unduhan sudah tunggal
di `static/ui/core/discovery/download.js`, dan tabel sumber/kategori ada di
`discovery_sources.py`. Klien mengirim `source_key`; server mengisi kategori,
gate, metadata, dan capabilities, lalu dispatcher memilih core submit.

Satu tabel di `discovery_sources.py`:

```
SOURCE = {
  "mainstream":   {category: "", gate: false, capabilities: [torbox, nzb, stream, local]},
  "curated":      {category: ""},
  "curated_adult":{gate: true, category: "english_adult"},
  "adult_feed":   {gate: true, category: "english_adult", capabilities: [torbox, webdl, nzb, local]},
  "adult_finder": {gate: true, category: "english_adult"},
  "manual":       {gate: true, category: "english_adult"},
  "indo":         {gate: true, category: "indo", capabilities: [stream, local]},
  "indo_site":    {gate: true, category: "indo", capabilities: [stream, local]},
  "jav" / "english_adult" / "onlyfans" / "indo_movie" / "donghua": selector Roxxy
}
```

Kategori akhir ditentukan **server** dari `source_key` + metadata, bukan dari
klien; kategori eksplisit yang dikirim klien tetap menang, jadi tidak ada
perubahan perilaku untuk klien lama. Ini menghapus tabel kategori klien dan
memperbaiki inkonsistensi #5–#6.

### 6.5 Bentuk pemanggilan per tab (setelah refactor)

```js
// Film & Serial
renderCatalog(host, {
  sourceKey: "mainstream",
  filters: [feedChips, categoryChips, search, hideLibrary],
  fetch: (q) => api(`/api/discover?${qs(q)}`),
  card: (item) => discoveryCard(item, { hoverReveal: false }),
});

// Film Kurasi
renderCatalog(host, {
  sourceKey: "curated",
  filters: [mainChips, subChips, filterPanel, sort],
  fetch: (q) => api(`/api/curated/feeds/${id}?${qs(q)}`),
  card: (item) => discoveryCard(item, { hoverReveal: true }),
});

// English Adult 18+, Feeds 18+, Finder, Indo, Manual
// bentuk sama; yang berbeda hanya spec.
```

**Status D2 (2026-12-13).** `renderCatalog` sudah hidup dan dipakai tiga tab,
tetapi tahap ini baru memindahkan **ekor render** (intro → error → loading →
filters → jumlah → empty → message → grid → jumlah/aksi muat lebih → provider).
Header, chip, pencarian, state, dan fetch masih di pemanggil; `fetch`/`card`
belum menjadi bagian spec. Bentuk di atas adalah target setelah drain/guard
dipindahkan (syarat 12.5).

Detail:

```js
openDiscoveryDetail(item, {
  sourceKey: "adult",
  coverOrder: ["page", "tpdb", "thumb"],
  metadataRows: adultRows,          // sinopsis, tag, durasi, rating
  sources: (data) => adultSourceRows(data),
  capabilities: ["webdl", "torrent", "nzb", "local"],
});
```

### 6.6 Yang tetap spesifik (jangan diseragamkan)

- **Gate 18+** tetap keputusan klien (`localStorage`) dan tidak menjadi
  autentikasi server; server hanya menandai `gate: true` pada sub-kurasi dewasa
  agar klien tidak menebak dari id.
- **Capability per sumber**: WebDL tersedia/tidak, analisis stream, pemilihan
  engine yt-dlp vs aria2c, dan aturan "hanya Pro untuk NZB".
- **Preferensi/feed personal** (`for_you`) dan crawl kurasi tetap milik
  provider.
- **Teks produk** (judul panel, catatan privasi) boleh berbeda per tab.

### 6.7 Kartu video adalah standar wajib aplikasi

**Status: diterapkan (D1, 2026-12-13).** `core/video-card.js` sekarang
merender sepuluh permukaan: lima kartu Discovery, kartu tempel Indo,
`renderLibraryCard`, kartu Trakt, rail Top 10, dan kartu Serial. Kontraknya
dijaga `tests/test_discovery_core_contract.py`.

Cakupan builder bersama bukan hanya Discovery, melainkan **sepuluh**
permukaan: lima kartu Discovery, `renderLibraryCard`, kartu Trakt, rail Top 10
Home, kartu Serial, dan kartu hasil tempel Indo.

Slot kartu bersifat tetap dan tidak bisa diubah per layar:
`media` (fallback → cover → `mediaPre` → badge row → progress) → `judul` → body
dari spec. Spec hanya menentukan **isi** badge/aksi:

| Permukaan | Badge Library | Badge wajib lain |
|---|---|---|
| Film & Serial, Kurasi, Feeds, Finder, Indo, Trakt, Top 10 | `IN`/`WAS`/`NOT IN` | kategori/sumber, rating, status sumber |
| Katalog, Your Videos | tidak | kategori, `SUB`, audit subtitle, progress |
| Rail lokal/Home, Serial | tidak | kategori, episode/season, status kelengkapan |

Aksesibilitas (`role`, `tabindex`, `aria-label`, Enter/Space),
`referrerpolicy`, `onerror` sekali, dan `posterAttributes()` adalah bagian
builder. Menambah kartu baru tanpa builder harus gagal di CI.

### 6.8 Situs Indo tanpa TorBox/WebDL

`source_kind = "indo_site"` mewakili halaman situs yang host-nya tidak
didukung TorBox hosted. Karena itu capability-nya:

```
{ torbox: false, webdl: false, stream: true, local: true }
```

- Tidak ada badge WebDL, tidak ada tombol "Kirim ke TorBox"/"Simpan ke TorBox
  Cloud (WebDL)" di kartu, detail, maupun tempel-tautan.
- Status **D7 (2026-12-13)**: capability di atas diekspresikan dengan
  `webdl: "unsupported"` dari `indo_sites._item`/`detail` (bukan objek
  capability penuh; normalisasi 12.1 = D5b), `indoCard` memakai
  `isSitePage`, `paintIndoSiteDetail` tidak lagi punya jalur WebDL, dan
  tempel-tautan memakai `hoster_supported`.
- Tetap ada: tautan **Halaman rilis**, pemutar web/VLC/MPV, dan unduhan lokal
  yt-dlp/aria2c.
- Torrent/NZB hasil pencarian Indo (bukan `indo_site`) tetap
  `{torbox: true}` karena itu magnet/indexer.
- Server menolak host non-hoster dengan pesan jelas sebelum memanggil TorBox,
  agar tidak ada kegagalan senyap di monitor.

### 6.9 Proxy cover wajib di seluruh permukaan dewasa

**Status: selesai (D1/D3/D8).** Semua kartu, semua poster detail, banner situs,
kartu registry, dan kartu Roxxy (`v6-poster-card`) lewat `coverAttrs()`/`coverSrc()`
→ proxy. Detail juga punya tombol **Cari cover** lewat
`POST /api/discovery/cover/resolve`.

ISP pengguna memblokir host situs dewasa (DNS sinkhole/halaman blokir). Karena
itu browser tidak boleh memuat cover langsung dari host mana pun selain TMDb.

Aturan:

- Satu helper `coverAttrs(url, {proxy})`: TMDb → `srcset` langsung; **host lain
  → `/api/discover/poster-proxy`**. Tidak ada `src` eksternal mentah di kartu,
  detail, banner, maupun antrean Roxxy.
- Semua bypass dihapus (detail feed `:7542`, poster film `:7618`, registry
  `:4092`, banner `:4902`, detail Film & Serial `:2948`, kartu Roxxy `:8842`).
- Server memakai DoH pin + retry untuk host sinkhole; `TBH_PINNED_HOSTS`
  diperluas sesuai situs yang dipakai katalog, `TBH_POSTER_HOST_ALLOWLIST`
  tetap opsional.
- Cache proxy per URL (bukan per tab), sehingga Home/Discovery/Finder berbagi
  hasil.
- Tes penjaga: tidak ada `img[src^="http"]` pada permukaan adult; host ter-pin
  lewat DoH; host privat ditolak 403; cache hit tanpa request keluar.

Batas: proxy hanya untuk **gambar**. Pemutaran media langsung tetap memakai
URL stream apa adanya (VLC/MPV/lokal tetap tersedia); proxy video penuh adalah
pekerjaan terpisah.

### 6.10 Rencana migrasi bertahap

| Tahap | Isi | Risiko | Bukti selesai |
|---|---|---|---|
| **D1** | `cover.js` + `video-card.js`; migrasikan sepuluh permukaan kartu (+ D1b: `v6-poster-card`/`v6-related-card`) | Rendah, visual identik | **Done 2026-12-13 (D1+D1b)**: `tests/test_discovery_core_contract.py`, `tests/test_gui_v6_contract.py` |
| **D2** | `catalog.js`; migrasikan tab 1, 2, 4 (ekor katalog bersama) | Rendah, tanpa perubahan fetch | **Done 2026-12-13**: urutan tetap, delegasi tiga tab, paging/provider dijaga tes |
| **D3** | `detail.js`; shell detail bersama + tombol "Cari cover" | Sedang | **Done 2026-12-13**: `tests/test_discovery_cover_resolve.py` (urutan 8 kunci, fallback provider, SSRF, route) |
| **D4** | `download.js`; registry permintaan unduhan + `discovery_sources.py` | Selesai | **Done 2026-12-13 (D4+D4b)**: `tests/test_discovery_download_registry.py`, `tests/test_discovery_sources.py`; `POST /api/download/submit`; endpoint lama = shim |
| **D5** | Poster promise (`poster{url,source,status}`) + resolusi import | Rendah bila D4 stabil | **Done 2026-12-13 (D5+D5b)**: `tests/test_discovery_poster_promise.py`, `tests/test_discovery_catalog.py` (`id`, `poster`, `library_state`, `capabilities`) |
| **D6** | Gate 18+ Film Kurasi + nama feed ganda + sort | Rendah | **Done 2026-12-13**: `curated gate` per sub, `rt_sexiest_all_time` + alias, sort hanya mode `size` |
| **D7** | Capability Indo `indo_site` tanpa TorBox/WebDL | Rendah | **Done 2026-12-13**: `webdl: "unsupported"` dari server, kartu/detail/paste tanpa tombol, `/link/webdl` menolak host non-hoster |
| **D8** | Wajibkan proxy cover di semua permukaan dewasa | Rendah | Tidak ada `img[src^="http"]`; DoH/cache/403 teruji |

Setiap tahap harus menjaga perilaku (bukan menambah fitur), dan setiap tahap
menghapus minimal satu duplikasi dari §5. Suite penuh hijau saat ini **1.553
tes, 1.344 subtes**; D4b menambah shim server + registry kategori, D5b
menormalkan payload katalog.

### 6.11 Hasil yang diharapkan

- Satu tempat untuk mengubah kebijakan cover → 9 kartu + 7 detail otomatis
  ikut.
- Satu tempat untuk kategori → tidak ada lagi item masuk Library dengan
  kategori berbeda tergantung tab asal.
- Detail tanpa cover tidak lagi berarti auto-add tanpa cover.
- Tidak ada lagi tombol TorBox/WebDL yang menawarkan sesuatu yang mustahil
  (situs Indo).
- Semua cover dewasa tetap tampil di ISP yang memblokir hostnya, karena
  browser hanya memuat gambar dari server TMH.
- Tab baru (mis. OnlyFans sebagai tab sendiri) cukup menambah satu `spec`,
  bukan menyalin ±900 baris renderer.

---

## 7. Lampiran: indeks endpoint Discovery

| Endpoint | Metode | Dipakai tab | Berkas |
|---|---|---|---|
| `/api/discover` | GET | Film & Serial | `routes_discovery.py:96` |
| `/api/discover/search-cache` | POST | Film & Serial | `routes_discovery.py:804` |
| `/api/discover/providers` | GET | Settings kesehatan | `routes_discovery.py` |
| `/api/discover/poster-proxy` | GET | semua cover | `routes_discovery.py:686` |
| `/api/discovery/cover/health` | GET | Settings (read-only) | `routes_discovery.py` |
| `/api/download/submit` | POST | semua unduhan klien (dispatcher `kind`) | `routes_downloads.py:88` |
| `/api/torbox/add-cached` | POST | shim: torrent/NZB | `routes_discovery.py:1214` |
| `/api/torbox/webdl/add` | POST | shim: Feeds 18+ stream | `routes_discovery.py` |
| `/api/curated/feeds` | GET | Film Kurasi | `routes_curated.py:59` |
| `/api/curated/feeds/<sub>` | GET | Film Kurasi | `routes_curated.py:65` |
| `/api/curated/feeds/<sub>/<key>/sources` | GET | Film Kurasi | `routes_curated.py:153` |
| `/api/movies/search` | GET | Film Kurasi | `routes_movies.py:49` |
| `/api/movies/search/sources` | POST | Film Kurasi | `routes_movies.py:70` |
| `/api/adult/providers` | GET | English Adult | `routes_adult.py` |
| `/api/adult/feed` | GET | English Adult | `routes_adult.py:376` |
| `/api/adult/search` | GET | English Adult | `routes_adult.py:468` |
| `/api/adult/nzb/search` | GET | English Adult | `routes_adult.py:505` |
| `/api/adult/nzb/torrents` | GET | English Adult | `routes_adult.py:517` |
| `/api/adult/detail` | GET | English Adult, Indo | `routes_adult.py:923` |
| `/api/adult/streams` | POST | English Adult | `routes_adult.py:1012` |
| `/api/adult/webdl` | POST | shim: Adult/Finder | `routes_adult.py:586` |
| `/api/adult/link/webdl` | POST | shim: Indo | `routes_adult.py:665` |
| `/api/adult/feeds` | GET | Feeds 18+ | `routes_adult.py:389` |
| `/api/adult/feeds/<id>` | GET | Feeds 18+ | `routes_adult.py:395` |
| `/api/adult/feeds/<id>/<item>/sources` | GET | Feeds 18+ | `routes_adult.py:412` |
| `/api/adult/feeds/<id>/<item>/webdl` | POST | Feeds 18+ | `routes_adult.py:441` |
| `/api/adult/registry` | GET | Finder | `routes_adult.py:124` |
| `/api/adult/finder/search` | GET | Finder | `routes_adult.py:657` |
| `/api/adult/finder/{release,related,availability,sources}` | GET | Finder | `routes_adult.py:694-830` |
| `/api/adult/indo-finder` | GET | Indo | `routes_adult.py:481` |
| `/api/adult/indo-site/{category,detail,streams,stream}` | GET | Indo | `routes_adult.py:847-916` |
| `/api/adult/link/resolve` | POST | Indo | `routes_adult.py` |
| `/api/adult/availability/search` | GET | Finder Manual | `routes_adult.py:254` |
| `/api/roxxy/local/start` | POST | shim: lokal Adult/Finder/Indo | `roxxy_download_engine.py:1441` |
| `/api/media/<id>/poster*` | GET/POST | setelah import | `routes_media.py:147-278` |
