# Jaringan, VPN, dan Proxy Keluar (Egress)

Dokumen ini menjelaskan apa yang sebenarnya dilakukan "proxy" di TorBox Media
Hub (TMH), batas kerasnya terhadap blokir ISP, dan jalur yang didukung untuk
pengguna VPN. Ringkasnya: **untuk situs yang diblokir ISP, lapisan yang
didukung adalah VPN full-tunnel di level OS.** Proxy gambar dan DoH-pin hanyalah
penambal untuk kasus tertentu, bukan pengganti VPN.

## 1. Tiga hal berbeda yang disebut "proxy"

| Lapisan | Kode | Yang diselesaikan | Yang **tidak** diselesaikan |
| --- | --- | --- | --- |
| Proxy gambar server-side | `routes_discovery.py` (`/api/discover/poster-proxy`) | Hotlink protection (Referer/UA), cache disk, varian lebar TMDb, guard SSRF/redirect/tipe/ukuran | Blokir ISP level IP/SNI; proxy ini keluar memakai IP publik mesin |
| DoH + pinned IP | `dns_pin.py` | DNS hijacking/sinkhole: resolve lewat DoH lalu sambung ke IP asli dengan SNI/Host/sertifikat nama asli | Blokir berbasis IP atau SNI, TCP reset, timeout biasa |
| Proxy media/HLS | `indo_play.py` | CORS dan playback same-origin (rewrite URI HLS) | Sensor ISP; hanya mengubah siapa yang mengambil stream, bukan dari mana |

Tetapkan ekspektasi: tidak ada kode di aplikasi yang bisa menembus blokir ISP
tanpa tunnel eksternal (VPN/proxy) yang disediakan pengguna.

## 2. Batas `dns_pin` dan penyebab 502 pada `cdn.theporndb.net`

- `TBH_PINNED_HOSTS` default hanya `film-adult.video`. Host lain, termasuk
  `cdn.theporndb.net`, memakai resolver sistem dan rute normal.
- `dns_pin.fetch_response` hanya mencoba ulang lewat DoH pada `SSLError` dan
  `ConnectTimeout` (gejala khas DNS sinkhole).
- Bila ISP melakukan TCP reset, `ReadTimeout`, atau blokir IP, error naik ke
  handler poster-proxy dan berakhir **502**.
- Sebagian request bisa tetap 200 karena CDN punya banyak edge/IP; yang lolos
  dan yang di-reset bercampur.

Kesimpulan: **DoH-pin hanya menang melawan DNS poisoning.** Untuk `theporndb`
(tidak di-pin) dan untuk blokir IP/SNI, hasilnya tetap gagal.

## 3. VPN full-tunnel: jalur yang didukung

TMH berjalan sebagai Flask di mesin pengguna. Bila pengguna menyalakan VPN
**full-tunnel** di OS, seluruh proses otomatis lewat tunnel:

- server Flask (metadata, feed dewasa, cover, indexer),
- subprocess `yt-dlp`,
- subprocess `aria2c`,
- browser.

Tidak ada yang perlu ditambahkan aplikasi. Inilah cara yang didukung untuk
mengakses host yang diblokir ISP.

### Verifikasi cepat

Buka **Settings → Jaringan & VPN → Periksa**. Panel ini memanggil
`GET /api/system/egress` dan menampilkan:

- **IP keluar server** — IP publik yang benar-benar dipakai server saat ini.
- **Proxy lingkungan** — apakah `HTTPS_PROXY`/`HTTP_PROXY`/`ALL_PROXY` terdeteksi
  (kredensial selalu disamarkan).
- **Host DoH pin** — daftar host yang di-pin saat ini.

Bandingkan IP keluar dengan IP ISP Anda. Bila berbeda, tunnel sudah mencakup
server. Bila sama, VPN belum mencakup proses Python (mis. split-tunnel salah
konfigurasi) dan host yang diblokir akan tetap gagal (502).

## 4. Split-tunnel: untuk kecepatan

Full-tunnel merutekan **semua** traffic, sehingga bisa lebih lambat. Split-tunnel
mengarahkan hanya sebagian traffic lewat tunnel dan sisanya langsung.

Panduan pemilihan:

- **ISP memblokir situs dewasa** → gunakan **full-tunnel**. Mengakses situs itu
  memang butuh IP tunnel; mencoba split-tunnel untuk host tersebut akan gagal.
- **ISP tidak memblokir situs dewasa** → **split-tunnel** lebih cepat: cukup
  rutekan host yang benar-benar butuh tunnel (mis. torrent/TorBox), biarkan
  metadata, cover TMDb, Usenet, dan LAN langsung.

Atur split-tunnel di level OS atau router (bukan di TMH). TMH tidak membangun
klien VPN/split-tunnel sendiri.

## 5. Catatan proxy lingkungan

- `requests` otomatis menghormati `HTTPS_PROXY`/`HTTP_PROXY`/`ALL_PROXY` untuk
  jalur non-pin.
- Jalur **pinned** (`dns_pin._PinnedHTTPSConnection`) memakai raw socket, jadi
  **tidak** ikut proxy env. Ini batasan yang diketahui; jangan mengandalkan proxy
  env untuk host yang di-pin.
- `yt-dlp` dan `aria2c` dipanggil sebagai subprocess dan **tidak** menerima
  `--proxy`/`--all-proxy`; proxy env hanya efektif bila tool menghormatinya.
  Untuk deployment proxy-only (Gluetun/Tor/seedbox) tanpa full-tunnel, ini perlu
  disambungkan secara eksplisit — di luar cakupan dokumen ini.

## 6. Rekomendasi

1. Untuk situs yang diblokir ISP: **VPN full-tunnel**. Verifikasi lewat panel
   Jaringan & VPN.
2. Untuk kecepatan saat ISP tidak memblokir: **split-tunnel** di OS/router, hanya
   host yang perlu lewat tunnel.
3. **Jangan** memaksa semua traffic lewat tunnel bila tidak perlu — itu yang
   memperlambat.
4. Jangan menambah klien VPN/routing engine baru di aplikasi hanya untuk menembus
   blokir; manfaatnya sempit dan menduplikasi split-tunnel OS/router.

## 7. Endpoint `/api/system/egress`

`GET /api/system/egress`

- `?ip=0` melewati lookup IP publik (dipakai tes dan panel yang hanya ingin
  membaca konfigurasi proxy).
- Respons selalu `200`; kegagalan lookup IP dilaporkan di `ip_error`, bukan
  sebagai error HTTP.
- Tidak pernah mengembalikan kredensial proxy — hanya `scheme`, `host`, `port`,
  dan `has_credentials`.
