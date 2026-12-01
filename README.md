# Luna Hunting Bot

Bot hunting untuk Odyssey Luna (https://play.odysseyluna.com/) dengan tampilan aplikasi Windows.

## Fitur
- Pilih monster terdekat otomatis (Tab), pakai skill sesuai prioritas & cooldown.
- Minum potion HP/MP otomatis di bawah batas yang Anda atur.
- **Buff berkala**: tombol buff ditekan tiap N menit (tab ✦ Buff), terpisah dari rotasi serang.
- **Pelacak EXP**: baca bar EXP → tampil EXP/jam & perkiraan waktu naik level (naik level ikut terhitung).
- **Anti-nyangkut pintar**: ganti target kalau HP monster tidak berkurang (terhalang), dan saat jalan-jalan
  bot mengecek karakter benar-benar bergerak; kalau tidak, coba arah lain.
- **Istirahat otomatis**: kalau potion MP habis & MP hampir kosong, bot menjauh beberapa langkah dari monster,
  duduk sampai MP penuh, lalu berdiri & jalan balik ke spot berburu. Isi **Tombol duduk** di tab Pengaturan.
- **Bisa jalan di belakang**: bot punya jendela Chrome sendiri yang boleh di-minimize.
  Chrome Anda yang biasa tetap bebas dipakai.
- Preview game, status HP/MP, jumlah kill, potion, dan waktu berburu.
- **Kalau mati** (pilih di Pengaturan):
  - **Here!**: bangkit di tempat, lalu lanjut berburu.
  - **Safe zone**: bangkit di safe zone, duduk (Ctrl+8) sampai HP & MP penuh, lalu jalan balik ke
    koordinat tempat mati (dibaca dari pojok kanan atas) dan lanjut berburu.
  - **Berhenti**: bot berhenti.
- **Captcha otomatis (tanpa AI, tanpa internet)**: kalau jendela "Verify Captcha" muncul, muncul **notifikasi Windows**
  dan jendela bot dibawa ke depan. Angkanya dibaca dua cara yang dibandingkan per angka: contoh gambar angka 0-9
  (template matching) dan OCR Windows. Selama captcha terbuka bot tidak menekan tombol apa pun.
  - Gagal 3x: bot menunggu Anda mengisi manual. Jawaban Anda (dibaca dari kotak isian) **dipelajari**: angka-angkanya
    jadi contoh baru (`captcha-log/angka/`), jadi captcha serupa terbaca benar berikutnya. Jawaban bot yang benar juga
    dipelajari.
  - **Setiap percobaan dicatat** di `captcha-log/captcha.xlsx`: waktu, jendela, akun, karakter, gambar captcha,
    tebakan contoh angka, tebakan OCR, kode diketik, hasil. Sheet Ringkasan: akurasi per akun.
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
  Rilis terakhir: **1.3.0** (2026-12-01): putar kamera acak (jeda saat mouse dipakai) + pil status; daftar aksi berwarna & menempel di jendela bot; monster yang diserang dihabisi dulu sebelum balik ke titik.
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
- Pengguna wajib sudah punya Google Chrome.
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
