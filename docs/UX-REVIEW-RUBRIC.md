# TMH UX Review Rubric — cara menilai tampilan, bukan cara membangunnya

Status: **panduan penilaian (review), bukan spesifikasi implementasi.**
Dipakai bersama:

| Dokumen | Perannya |
| --- | --- |
| `docs/UI-DESIGN.md` | Angka tata letak (D-01 … D-20). Sumber kebenaran untuk "berapa". |
| `docs/TMH_UI_CONTRACT.md` | Kontrak fungsi/data (tombol, status, download). Menang atas dokumen ini. |
| `docs/UX-REVIEW-RUBRIC.md` (ini) | Kriteria menilai hasil (UX-01 … UX-30) + bobot persona + skala skor. |
| `scripts/measure.py` | Mengukur layout (D-xx) secara otomatis. |
| `scripts/shots.py` | Mengambil PNG semua layar + `manifest.json`/`manifest.md`. |

Dokumen ini dipakai manusia **dan** model vision. Tujuannya: penilaian yang bisa
diulang, bukan "menurut saya kurang modern".

---

## 1. Aturan bukti (wajib)

1. **Pisahkan fakta terukur dari penilaian.** `manifest.json` memberi fakta
   (`overflowX`, `smallTargets`, `scrollHeight`, `errors`), screenshot memberi
   konteks visual, aturan di bawah memberi vonis. Jangan menyebut angka yang
   tidak ada di manifest atau di `measure.py`.
2. **Setiap temuan menyebut scene + ID aturan.** Contoh: `UX-21 · discover-adult-390
   · smallTargets 83`. Temuan tanpa layar adalah opini.
3. **Jangan mengarang fitur.** Kalau menyebut perilaku (mis. "harusnya
   auto-play"), cek dulu di `docs/TMH_UI_CONTRACT.md` atau kode. Fitur yang tidak
   ada dinilai sebagai *usulan*, bukan *cacat*.
4. **Jangan menilai isi 18+.** Untuk layar dewasa, nilai chrome-nya saja: gate,
   hierarki, poster fallback, keterbacaan label. Jangan mendeskripsikan judul,
   adegan, atau sampul.
5. **Jangan memakai kata tanpa isi**: "modern", "clean", "premium", "kurang
   menarik". Ganti dengan penyebab konkret (kontras, jarak, jumlah baris,
   ukuran target, konsistensi).
6. Kalau tidak yakin (mis. warna belum jelas di PNG), tandai `unknown` dan
   sebutkan apa yang harus diukur untuk memastikan. Jangan menebak.

---

## 2. Persona & bobot

Bobot dipakai untuk mengurutkan perbaikan, bukan untuk mengubah fakta.

| Persona | Yang dia kejar | Kategori bobot utama |
| --- | --- | --- |
| **Pengguna TorBox** | "Film ini bisa diputar sekarang atau tidak?" | State sistem (UX-10…15), status sumber (UX-25), waktu ke play (UX-26) |
| **Pemerhati film** | Katalog rapi, metadata benar, subtitle jelas | Tipografi (UX-06…09), poster (UX-24), subtitle (UX-27), koleksi (UX-28) |
| **Movie addict** | Menemukan judul baru cepat, tanpa kehilangan konteks | Hirarki & kepadatan (UX-01…05), discovery (UX-02), navigasi (UX-23) |

Aturan praktis: **S1 selalu menang** atas bobot persona. Bobot hanya dipakai saat
memilih 5 perbaikan teratas dari daftar S2/S3.

---

## 3. Aturan

Severity default: **S1** memblokir rilis, **S2** merusak tugas utama, **S3**
mengganggu kenyamanan. Severity final ditentukan konteks (layar mana, persona
mana), tetapi tidak boleh diturunkan hanya karena "jarang dipakai".

### A. Hierarki & kepadatan

- **UX-01 · S2 · Satu pesan utama per layar.** Elemen dengan bobot visual
  terbesar harus elemen terpenting (grid/hero), bukan kontrol. *Bukti*:
  screenshot. *Lulus*: pandangan pertama jatuh ke konten, bukan ke toolbar.
- **UX-02 · S2 · Tanpa baris kontrol mati.** Setiap baris di atas konten
  membawa minimal satu kontrol berguna; maksimal tab + toolbar + meta strip
  (`D-03`, `D-04`). Baris kosong/spacer besar = temuan.
- **UX-03 · S3 · Kepadatan poster.** Di ≥1280px lebar kartu 160–220px, gutter
  12–16px, minimal 5 kolom terlihat. Poster tidak terpotong (`object-fit` benar).
- **UX-04 · S3 · Ritme spasi.** Jarak antarblok memakai skala 8/12/16/24. Tidak
  ada dua jarak berbeda untuk hubungan yang sama di layar yang sama.
- **UX-05 · S1 · Tanpa scroll horizontal.** `manifest.metrics.overflowX` harus
  `false` di semua lebar 390–1440.

### B. Tipografi, kontras, warna

- **UX-06 · S1 · Kontras.** Teks normal ≥ 4.5:1, teks besar (≥24px atau ≥18.66px
  bold) ≥ 3:1 terhadap latarnya. Meta strip `#94a3b8` di atas `#05070c` lolos;
  teks redup di atas kartu gelap perlu dicek per kasus.
- **UX-07 · S3 · Skala terbatas.** Maksimal 5 ukuran teks per layar; hierarki
  dibangun dari berat/warna, bukan ukuran acak.
- **UX-08 · S2 · Pemotongan teks.** Judul panjang memakai ellipsis pada 1–2
  baris, bukan melipat 4 baris dan mendorong grid turun. Label tombol tidak
  terpotong di tengah kata.
- **UX-09 · S3 · Konsistensi angka.** `40 judul`, `1080p`, `2.4 GB`,
  `halaman 1/11` memakai format yang sama di semua tab.

### C. State & kejujuran sistem

- **UX-10 · S2 · Loading jujur.** Ada indikator; tombol yang memicu request
  `disabled` sampai selesai; klik dua kali tidak menggandakan aksi.
- **UX-11 · S2 · Empty menjelaskan.** State kosong menyebut sebab dan langkah
  berikutnya ("Belum ada unduhan lokal. Tambah dari detail film."), bukan "No
  data" atau layar kosong.
- **UX-12 · S1 · Error terlihat.** Pesan server ditampilkan (bukan ditelan),
  ada aksi coba lagi, dan tidak ada spinner abadi tanpa teks > 10 detik.
- **UX-13 · S2 · Status sumber sebelum gagal.** Kesehatan provider
  (ok/cooldown/blocked) terlihat sebelum user menekan Cari, bukan setelah
  permintaan gagal.
- **UX-14 · S1 · Gate 18+ tegas.** Satu layar, satu tombol, tidak bisa
  dilewati dengan scroll; setelah disetujui tidak muncul lagi sampai direset.
- **UX-15 · S2 · Poster rusak punya fallback.** URL 404 (lihat
  `manifest.errors`) harus menjadi placeholder berlabel (judul/inisial), bukan
  kotak kosong atau ikon pecah.

### D. Interaksi & feedback

- **UX-16 · S2 · Umpan balik ≤ 1 detik.** Setiap klik menghasilkan perubahan
  yang terlihat (disabled/progress/teks), walau data belum datang.
- **UX-17 · S2 · Keyboard.** Fokus terlihat (ring), urutan Tab masuk akal,
  `Escape` menutup modal, fokus kembali ke pemicu.
- **UX-18 · S2 · Hover bukan satu-satunya jalan.** Cover yang tersembunyi juga
  tampil lewat fokus keyboard dan tap (`@media (hover: none)`).
- **UX-19 · S3 · Modal terkendali.** Latar tidak ikut ter-scroll, isi bisa
  di-scroll, tombol tutup selalu terlihat; ≤ 920px di desktop, sheet penuh di
  390px.
- **UX-20 · S2 · Aksi destruktif aman.** Hapus/exit 18+ memakai konfirmasi atau
  undo, tidak langsung mengeksekusi.

### E. Mobile & sentuh

- **UX-21 · S1 · Target sentuh ≥ 40×40px** di < 860px. Target:
  `manifest.metrics.smallTargets` = 0; maksimum 5 bila semuanya sekunder
  (mis. tautan teks di dalam paragraf, atau ringkasan fold yang tingginya
  dikunci `D-16`). Angka 80–117 (settings, intelligence, adult) adalah temuan,
  bukan catatan. Checkbox diukur lewat `<label>` pembungkusnya karena label
  itulah yang ditekan, bukan glyph 16–20px di dalamnya.
- **UX-22 · S1 · Toolbar HP tidak terpotong.** Tinggi toolbar ≤ 160px di 390px
  (`D-05`), tidak ada kontrol keluar viewport, tidak ada teks terpotong.
- **UX-23 · S2 · Navigasi tetap terjangkau.** Nav bisa di-scroll/di-sticky;
  tidak ada menu yang hilang di layar sempit dan tidak ada item yang tidak bisa
  diklik.

### F. Domain film

- **UX-24 · S2 · Poster adalah informasi utama.** Rasio konsisten 2:3, tidak
  stretch, tidak blur karena upscale, dan judul + tahun terbaca tanpa hover.
- **UX-25 · S2 · Sumber terlihat sebelum klik.** Badge resolusi/source/status
  (cached, WebDL, magnet) ada di kartu atau meta strip, bukan hanya di modal.
- **UX-26 · S1 · Waktu ke putar ≤ 2 klik** dari layar Discovery: kartu → play.
  Tombol play adalah aksi primer di detail, bukan salah satu dari banyak tombol
  setara.
- **UX-27 · S2 · Subtitle terlihat sebelum memutar.** Bahasa yang tersedia
  tampil di detail; filter bahasa konsisten dengan pilihan subtitle.
- **UX-28 · S3 · Koleksi pribadi dibedakan.** Library vs katalog Discovery
  dibedakan oleh label/ikon/badge, bukan hanya warna.

### G. Kepercayaan & keselamatan

- **UX-29 · S1 · Tidak ada kebocoran 18+.** Tidak ada thumbnail/judul dewasa di
  layar non-18+ (Home, pencarian global, rail rekomendasi).
- **UX-30 · S2 · Tidak ada teks mentah.** `null`, `undefined`,
  `[object Object]`, stack trace, atau nama kelas tidak pernah tampil.

---

## 4. Skor & keputusan rilis

Hitung temuan per layar, lalu beri skor estetika 1–5 dengan anchor:

| Skor | Anchor |
| --- | --- |
| 5 | Tidak ada S1/S2, ≤ 2 S3, konsisten dengan layar lain; terasa "selesai". |
| 4 | Maksimal 1 S2, sisanya S3; tidak ada yang mengganggu tugas. |
| 3 | 2–3 S2, atau 1 S1; berfungsi tetapi kasar. |
| 2 | > 3 S2, atau > 1 S1; beberapa alur terasa rusak. |
| 1 | Layout pecah, overflow, teks mentah, gate bisa dilewati. |

Keputusan: **rilis boleh bila 0 S1 dan ≤ 2 S2** untuk alur utama (Discovery →
detail → play, Library, Unduhan). Skor estetika tidak memblokir rilis; S1/S2
memblokir.

Skor rata-rata saja tidak cukup: laporkan juga sebaran (mis. 3 layar skor 2).

---

## 5. Format keluaran review

```markdown
## Ringkasan
- Layar diperiksa: 45 (shots.py, 6 lebar) · S1: 2 · S2: 7 · S3: 11
- Skor estetika rata-rata: 3.2 (terendah: view-settings-390 = 2)

## Temuan
| ID | Layar | Sev | Bukti | Masalah | Perbaikan |
| --- | --- | --- | --- | --- | --- |
| UX-21 | discover-adult-390 | S1 | smallTargets 83 | tombol filter 28×28 | naikkan min-height 44px |
| UX-15 | discover-movies-1440 | S2 | 404 poster x2 | kartu kosong | placeholder berlabel |

## 5 perbaikan teratas (urut persona + severity)
1. …

## Yang sudah baik (jangan diutak-atik)
- …
```

Aturan keluaran: maksimal 15 temuan per iterasi; setiap temuan harus bisa
ditutup dengan satu perubahan konkret; sebutkan layar yang **tidak** ditemukan
masalah agar regresi berikutnya punya pembanding.

---

## 6. Checklist cepat per layar (10 pertanyaan)

1. Apa hal pertama yang saya lihat? Apakah itu yang terpenting?
2. Berapa baris kontrol di atas konten? Apakah semuanya membawa tindakan?
3. Apakah ada dua elemen yang bersaing sebagai "judul"?
4. Apakah semua teks terbaca tanpa menyipitkan mata? Kontrasnya cukup?
5. Apakah poster utuh, proporsional, dan tidak kosong/pecah?
6. Kalau data belum datang / gagal / kosong, apakah layarnya tetap jujur?
7. Berapa klik ke aksi utama (play/Cari/unduh)? Apakah ≤ 2?
8. Kalau saya pakai keyboard saja, bisakah menyelesaikan alur itu?
9. Di 390px: ada yang terpotong, terlipat aneh, atau terlalu kecil untuk jari?
10. Ada `null`, angka aneh, atau label campur bahasa?

---

## 7. Anti-pattern dalam review

- Menilai dari judul/konten film, bukan dari UI.
- Mengusulkan fitur baru tanpa menyebut persona, alur, dan biaya.
- Menyamakan "beda dari aplikasi lain" dengan "salah".
- Memakai screenshot lama setelah CSS berubah: ambil ulang dengan
  `scripts/shots.ps1`.
- Melaporkan masalah yang sudah diukur `measure.py` sebagai temuan baru tanpa
  menyebut ID `D-xx` yang relevan.
- Menurunkan severity karena "halaman ini jarang dibuka" — kelangkaan bukan
  alasan.
