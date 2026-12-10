# Luna Hunting Bot

Bot hunting untuk Odyssey Luna (https://play.odysseyluna.com/) dengan tampilan aplikasi Windows.

## Cara install (PC baru)
Installer selalu **lengkap & versi terbaru** — tidak perlu memasang versi lama dulu, dan nomor versi boleh loncat
(dari versi berapa pun langsung ke yang terbaru).

1. Pasang **Google Chrome** kalau belum ada (https://www.google.com/chrome/).
2. Buka https://github.com/shiroesyn202601-ship-it/odyssey-luna-hunting-bot/releases/latest lalu download
   **`LunaHuntingBot-Setup-<versi>.exe`** di bagian *Assets*.
3. Jalankan file itu → **Next → Install → Finish**. Tidak perlu admin.
   Kalau muncul "Windows protected your PC", klik **More info → Run anyway** (installer belum bertanda tangan digital).
4. Buka **Luna Hunting Bot** dari Desktop / Start Menu.

Update (sudah ada versi lama): download installer terbaru lalu jalankan **di atas** yang lama (tidak perlu uninstall).
Pengaturan, akun, dan browser-profile tidak hilang.

## Fitur
- Pilih monster terdekat otomatis (Tab), pakai skill sesuai prioritas & cooldown.
- Minum potion HP/MP otomatis di bawah batas yang Anda atur.
- **Buff berkala**: tombol buff ditekan tiap N menit (tab ✦ Buff), terpisah dari rotasi serang.
- **Pelacak EXP**: baca bar EXP → tampil EXP/jam & perkiraan waktu naik level (naik level ikut terhitung).
- **Anti-nyangkut pintar**: ganti target kalau HP monster tidak berkurang (terhalang), dan saat jalan-jalan
  bot mengecek karakter benar-benar bergerak; kalau tidak, coba arah lain.
- **Bisa jalan di belakang**: bot punya jendela Chrome sendiri yang boleh di-minimize.
  Chrome Anda yang biasa tetap bebas dipakai.
- Preview game, status HP/MP, jumlah kill, potion, dan waktu berburu.
- **Kalau mati** (pilih di Pengaturan):
  - **Here!**: bangkit di tempat, lalu lanjut berburu.
  - **Safe zone** (bawaan): klik Safe zone lalu Yes di dialog konfirmasi, tunggu sampai HP & MP penuh, pasang
    semua buff, lalu jalan balik ke titik awal berburu (lewat world map) dan lanjut berburu.
  - **Berhenti**: bot berhenti.
- **Notifikasi game tertutup** (selalu aktif, menyebut jendela/akun/karakter dan alasannya):
  - **⛔ Game tertutup**: Chrome atau tab game tertutup bukan lewat aplikasi (tombol X Chrome, Task Manager, Chrome
    berhenti sendiri). Kalau memori Windows hampir penuh, notifikasi menyebut itu sebagai kemungkinan penyebab.
  - **⚠ Game crash — dimuat ulang**: Chrome menampilkan "Aw, Snap!"; bot memuat ulang & login lagi (maks. 3x).
    **⛔ Game crash — berhenti**: sudah 3x crash, bot tidak memuat ulang lagi.
  - **⛔ Bot berhenti**: bot berhenti sendiri (bukan di-pause), dengan alasannya.
  - **⏻ Aplikasi tutup 1 menit lagi** lalu **⛔ Game & aplikasi ditutup**: tutup otomatis karena lama tanpa kill.
    Alasan yang disebut (dicek berurutan):
    | Alasan di notifikasi | Artinya |
    |---|---|
    | tidak bisa mengisi captcha (gagal dijawab 3x, tidak diisi manual) | percobaan habis dan captcha tidak diisi |
    | captcha belum terjawab | jendela captcha masih terbuka |
    | login otomatis tidak selesai | login ulang macet (lihat tab Log) |
    | koneksi terputus — karakter keluar dari map N menit lalu | > 1 menit tidak di map: layar login / pilih karakter |
    | karakter mati dan tidak bangun lagi (…) | dialog bangkit tidak ketemu / Yes tidak muncul / gagal 3x klik |
    | karakter mati (pengaturan: bot berhenti saat mati) | pilihan saat mati = berhenti |
    | karakter mati, bangkit di Safe zone yang ada di map lain | tidak bisa jalan balik ke titik berburu |
    | karakter idle ketika bot aktif — tidak menemukan monster N menit | salah tempat, semua monster dihindari, nyangkut |
    | karakter idle ketika bot aktif — menyerang tapi tidak ada monster yang mati | skill tidak kena (cek baris skill) |
    | bot di-pause (dihentikan manual) / game tidak terbuka | — |

    Kalau jendela itu login di **channel 3 (War Zone)** dan karakternya mati, alasannya diawali
    **"mati di zona perang (channel 3), kemungkinan dibunuh pemain lain"** (atau ditambah "sebelumnya mati di zona
    perang" kalau mati dalam 20 menit terakhir lalu terjadi hal lain, mis. koneksi terputus).
- **Captcha otomatis (tanpa AI, tanpa internet)**: kalau jendela "Verify Captcha" muncul, muncul **notifikasi Windows**
  dan jendela bot dibawa ke depan. Angkanya dibaca dua cara yang dibandingkan per angka: contoh gambar angka 0-9
  (template matching) dan OCR Windows. Selama captcha terbuka bot tidak menekan tombol apa pun.
  - **Notifikasi hasil**: setiap jawaban memunculkan notifikasi Windows dengan jendela, akun, karakter, dan nomor
    percobaan (mis. "percobaan 2/3"), plus **gambar captcha-nya** (kotak isian kelihatan). ✅ benar → notifikasi singkat tanpa suara. ❌ salah / salah ketik / ⚠ tidak
    terbaca → dengan suara, plus "Bot mencoba lagi" atau, kalau percobaan habis, "ISI CAPTCHA MANUAL sekarang".
    Semua notifikasi captcha ikut sakelar Pengaturan → Captcha → "Notifikasi Windows".
  - **Model captcha** (dikenali otomatis dari isi panel & tombolnya; kolom **Model** di Excel):
    | Tulisan di captcha | Model di Excel | Yang dilakukan bot |
    |---|---|---|
    | "Type the four digits." | angka | baca 4 angka lalu ketik (lihat di bawah) |
    | "Type the digit in another colour." | angka warna lain | angka-angka terpisah; yang **garis luarnya merah & isinya kuning** (lainnya kebalikannya) = jawaban → ketik **angka itu saja** |
    | "Pick the one that matches." | pilih gambar | 1 simbol di panel + deretan tombol → klik tombol yang **bentuknya paling mirip** |
    | "Pick the one that is different." | pilih yang beda | panel hanya tulisan + deretan tombol → klik tombol yang **paling beda** dari yang lain (mis. bintang di antara panah) |
    | "Pick the lit button." | pilih yang beda | sama: lingkaran yang menyala (ada sinar) = paling beda |
    - Bentuk simbol dibandingkan dari **isian merahnya** (garis kuning membuat semua simbol tampak bulat): seberapa
      bertumpuk isiannya (bobot terbesar) dan simetrinya (atas-bawah, kiri-kanan, diagonal). Di Excel: kode
      "gambar N" dan nilai beda per pilihan di Detail baca.
    - Contoh tiap model ada di `tests/captcha/` (`model-...-jawab-N.png`, `warna-<jawaban>-dari-<angka>.png`) dan ikut
      diuji `python tests/test_captcha.py`.
  - **Kalau contoh angka dan OCR berbeda pendapat** (per angka):
    1. antara 6 dan 8, dan bentuknya jelas → bentuk yang menentukan (8 punya lingkaran atas: tinta di kiri & kanan
       bagian atas; 6 hanya batang kiri). Tahan terhadap garis captcha yang memotong lingkaran 8 (8743 ≠ 6743).
    2. selain itu → **OCR kalau bacaan OCR-nya muncul ≥ 2 kali**, kalau hanya 1 kali → contoh angka.
    Aturan ini benar untuk semua kode yang diketahui (44/44), termasuk 7698 & 6739 (9 dibaca 8 oleh contoh angka)
    dan 8789 (8 dibaca 6 oleh OCR).
  - **Cara mengisi**: klik tengah kotak isian, hapus isinya, ketik angka **satu per satu** (game kadang kehilangan
    angka kalau diketik cepat, mis. 3689 masuk sebagai "36"). **Sebelum klik OK, isi kotak dibaca ulang**; kalau
    tidak sama dengan kode, dihapus & diketik ulang (maks. 3x). Kalau isi kotak tidak terbaca, langsung OK.
  - Gagal 3x: bot menunggu Anda mengisi manual. Jawaban Anda (dibaca dari kotak isian) **dipelajari**: angka-angkanya
    jadi contoh baru (`captcha-log/angka/`), jadi captcha serupa terbaca benar berikutnya. Jawaban bot yang benar juga
    dipelajari.
  - **Setiap percobaan dicatat** di `captcha-log/captcha.xlsx`: waktu, jendela, akun, karakter, gambar captcha
    (diambil setelah mengetik, jadi isi kotak ikut terlihat), tebakan contoh angka, tebakan OCR, kode diketik,
    **isi kotak sebelum OK**, hasil. Sheet Ringkasan: jumlah per hasil & akurasi per akun.
  - Arti kolom **Hasil**:
    | Hasil | Artinya |
    |---|---|
    | Benar | Game menerima jawaban bot (jendela captcha tertutup) |
    | Salah | Kotak berisi kode yang dibaca, tapi game menolak → **angkanya salah baca**; cek gambarnya |
    | Salah ketik | Kotak berisi angka lain dari kode (angka hilang/sisa ketikan) → **bacaan benar, ketikan yang gagal** |
    | Tidak terbaca | Kode tidak bisa dibaca sama sekali → bot coba lagi 2 detik kemudian |
    | Dialog hilang (belum diisi) | Jendela captcha hilang/bergeser saat dibaca → dicoba lagi |
    | Benar (diisi manual) | Anda yang mengisi setelah bot gagal 3x; angkanya dipelajari |
  - Catatan sebelum 2026-12-05 belum punya kolom "Isi kotak sebelum OK"; banyak baris "Salah" di sana sebenarnya
    salah ketik (bacaannya benar).
  - Developer: captcha yang pernah salah → salin gambarnya ke `tests/captcha/<jawaban-benar>.png`, lalu
    `python tests/test_captcha.py --seed` (contoh angka bawaan) dan `python tests/test_captcha.py` (uji).
- **Putar kamera acak**: sesekali bot menahan klik kanan di tanah kosong kanan bawah lalu menggeser mouse;
  jeda (20-90 dtk), arah, dan lama geser (0,6-3 dtk) acak, bisa diatur di Pengaturan → Area. Mouse Anda bergerak di
  atas game → putar kamera dijeda sampai mouse diam 1 menit (hitung mundur di pil status kecil di atas daftar aksi).
- **Daftar aksi di atas game**: warna per jenis aksi, baris baru meluncur naik; hanya tampil di atas jendela bot-nya.
- Monster yang sedang diserang dihabisi dulu; balik ke titik berburu baru setelah 4 detik tanpa monster.
- Berhenti otomatis setelah sekian menit.

## Versi .exe
Aplikasi siap pakai ada di folder **`dist/LunaHuntingBot/`**. Jalankan **`LunaHuntingBot.exe`**.
Tidak perlu Python. Folder ini boleh dipindah ke mana saja, asalkan dipindah **satu folder utuh**.
Isinya: `config.yaml` (pengaturan), `browser-profile/` (login & data game), `bot.log`.

Build ulang (developer): `pyinstaller --noconfirm --clean LunaHuntingBot.spec`.
Build ulang **menghapus** isi `dist/LunaHuntingBot/`, jadi backup dulu `config.yaml` & `browser-profile/`.

## Rilis / update untuk orang lain (installer)
Setiap rilis atau update yang dibagikan ke orang lain **wajib** memakai installer, bukan dengan menyalin folder `dist/`.

```bat
build-installer.bat 1.0.1
```
- Hasilnya `installer/LunaHuntingBot-Setup-<versi>.exe`. Bagikan file ini saja.
- **Naikkan nomor versi setiap rilis.** Pakai format `MAJOR.MINOR.PATCH`: perbaikan bug = PATCH, fitur baru = MINOR.
  Rilis terakhir: **1.8.0** (2026-12-10): enam fitur UI baru — **Dashboard "Semua Jendela"** (tombol 🖥: status live semua jendela/akun dalam satu tempat), tab **📊 Statistik** (grafik EXP%/kill per waktu + indikator kesiapan kalibrasi + ringkasan angka sesi termasuk jumlah captcha), **overlay "Tandai area di preview"** (kotak bar HP/MP, target, posisi karakter untuk memverifikasi penglihatan bot), **Panduan first-run** (wizard 4 langkah, tombol ❔), serta **tema Gelap/Terang** dan **ukuran teks** yang bisa diatur (Setelan → Tampilan).
  Sebelumnya **1.7.1** (2026-12-09): tab **Akun** dirapikan — kolom USERNAME/PASSWORD/SERVER mengisi penuh (SERVER/KAR./CH. tidak terpotong lagi), tombol hapus ✕ jadi merah, dan scrollbar kanan otomatis sembunyi saat akun muat. Ikon tombol aksi yang **disabled** kini tampil **monochrome redup** (bukan berwarna terang).
  Sebelumnya **1.7.0** (2026-12-09): tampilan baru (tema gelap modern minimalis) — header, stepper status, kartu HP/MP/EXP ringkas, dan navigasi tab pil. **HP/MP kini menampilkan angka asli** (cur/max) dan **EXP persen akurat** dibaca langsung dari HUD game lewat OCR. Tab **Buff**: tombol F1–F7 sekarang berarti **target** (F1 = diri sendiri, F2–F7 = anggota party ke-1..6) dengan sakelar "pakai target?"; buff diberi nomor urut; input casting dihapus. Tab **Potion** mengikuti tata letak baru + sakelar aktif per-potion. **Urutan akun diatur lewat drag-and-drop**. Tab **Captcha**: tombol "Lihat log captcha (Excel)". Ikon 5 tombol aksi kini **berwarna**.
  Sebelumnya **1.6.1** (2026-12-09): nomor versi aplikasi kini tampil di **judul jendela** (sebelum nama aplikasi); tab **Update** dirapikan dan catatan rilis ditampilkan sebagai teks yang enak dibaca (bukan Markdown mentah).
  Sebelumnya **1.6.0** (2026-12-09): tab **Update** di aplikasi — tampil versi terpasang + versi terbaru di GitHub, catatan rilis, dan tombol "Update sekarang" (unduh + jalankan installer; app menutup sendiri saat memasang). Versi app disimpan di [lunabot/version.py](lunabot/version.py) (sumber tunggal; build-installer.bat tanpa argumen memakai versi ini).
  Sebelumnya **1.5.0** (2026-12-09): overlay peta (titik berburu + lingkaran radius di atas peta zona yang terbuka — radius merah transparan + titik tengah merah pekat); buff cek-aktif (saat mulai, buff yang ikonnya masih tampil tidak dipasang ulang — ikon tiap buff dipelajari otomatis, bisa dimatikan di tab Buff); tombol "pilih diri sendiri" (F1) kini per-buff (centang per baris, bukan global); dialog pilih akun saat buka bot bisa atur nomor karakter/channel/server; perbaikan lag saat buka banyak window (refresh overlay dipangkas); hindari FIELD BOSS; captcha-log pindah ke folder program (tidak terhapus saat update).
- Setelah installer jadi, unggah ke GitHub Releases:
  `gh release create v<versi> installer/LunaHuntingBot-Setup-<versi>.exe --title "Luna Hunting Bot <versi>" --notes "..."`
- Skrip ini build PyInstaller ke `build/installer-dist/` (terpisah dari `dist/`, jadi data Anda di `dist/` aman
  dan tidak perlu backup). Setelah itu Inno Setup mengompilasi [installer.iss](installer.iss).
- Butuh Inno Setup 6. Kalau belum ada: `winget install JRSoftware.InnoSetup`.
- Installer memasang aplikasi per-user ke `%LOCALAPPDATA%\Programs\Luna Hunting Bot` (tanpa admin), karena aplikasi
  menulis config/log/browser-profile di sebelah .exe. **Jangan** ubah ke Program Files tanpa memindahkan dulu
  lokasi data user di `lunabot/config.py` dan `lunabot/instance.py`.
- Update cukup dengan menjalankan installer versi baru di atas versi lama. Config, akun, dan browser-profile
  pengguna tidak hilang (uninstall pun tidak menghapusnya).
- Isi installer hanya program (exe + `_internal`). Data pribadi seperti `accounts.yaml` atau `browser-profile/`
  tidak pernah ikut.
- Pengguna wajib sudah punya Google Chrome. Kalau belum, installer memberi tahu dan menawarkan membuka halaman download Chrome.
- Sebelum dibagikan, tes dulu: jalankan installer, buka aplikasinya, lalu uninstall.

## Instalasi dari source (untuk developer)
```bash
pip install -r requirements.txt
```
Butuh Google Chrome terpasang.

## Cara pakai
1. Double-click **`Luna Hunting Bot.bat`** (atau `python app.py`).
2. Klik **🌐 Buka Game**. Jendela Chrome milik bot akan terbuka.
   - Pertama kali, game mengunduh data (~560 MB). Tunggu sampai selesai.
   - Pilih bahasa & **PC Lite**, lalu login, lalu masuk ke map berburu.
   - Tutup game di Chrome biasa kalau sedang login dengan akun yang sama.
3. Klik **🎯 Kalibrasi** (sekali saja; pastikan ada monster di dekat karakter).
4. Atur skill & potion di tab **⚔ Skill** dan **🧪 Potion**, lalu klik **💾 Simpan**.
5. Klik **▶ MULAI**. Setelah itu boleh klik **🗕 Sembunyikan**.

### Mengisi tombol skill/potion
| Baris skill bar | Tombol | Pilih di aplikasi |
|---|---|---|
| Bawah | 1 … 0 | `1` … `0` |
| Atas  | Ctrl+1 … Ctrl+0 | `C+1` … `C+0` |

## Mode: bisa sambil kerja lain?
| Mode | PC bisa dipakai (misal YouTube)? | Keterangan |
|---|---|---|
| **Chrome milik bot** (default) | ✅ Ya | Bot buka Chrome sendiri; boleh di-minimize. Tombol & klik dikirim langsung ke tab game, tidak bentrok dengan Anda. |
| **Chrome biasa** | ❌ Tidak | Bot baca Chrome yang sudah Anda buka, tapi jendela game harus di depan dan bot memakai keyboard/mouse asli. |

Di mode Chrome milik bot:
- Buka YouTube dll. di Chrome Anda sendiri, **jangan** di jendela Chrome milik bot.
- Jangan main game ini di Chrome biasa dengan akun yang sama (bisa ke-logout).
- Jangan biarkan PC sleep/hibernate. Kalau PC berat, reaksi bot (potion/skill) bisa telat.

## Catatan
- Jangan buka tab lain di jendela Chrome milik bot.
- Semua pengaturan disimpan di `config.yaml`. Login & data game disimpan di folder `browser-profile/`.
- Tanpa UI: `python run.py --duration 600 --minimize`.
- Menggunakan bot kemungkinan **melanggar aturan server** dan akun bisa di-banned. Risiko ditanggung sendiri.
