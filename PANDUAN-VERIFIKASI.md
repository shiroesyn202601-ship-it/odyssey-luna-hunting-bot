# Panduan verifikasi di game asli

Sebelum meninggalkan bot berburu lama, pastikan bot benar-benar **membaca layar game dengan tepat**.
Banyak fungsi (HP/MP, EXP, bar monster, peta) bergantung pada pembacaan gambar — kalau posisinya meleset,
bot bisa salah ambil keputusan. Lakukan pengecekan singkat ini sekali per karakter / map baru.

> Semua berkas diagnostik yang disebut di bawah ada di folder **`diagnostik/`** (di sebelah program).
> Buka cepat lewat tab **📊 Statistik → "📁 Buka folder diagnostik"**.
> Kalau ada yang salah, klik **"📦 Buat laporan (zip)"** lalu kirim file zip-nya ke pembuat bot.
> Untuk uji aman, pakai akun test (mis. **shiroesyn01**), jangan akun utama.

## 0. Siapkan
1. Buka game, login, masuk ke dalam map.
2. Klik **Kalibrasi** sekali.
3. Aktifkan **Setelan → Tampilan → "Tandai area di preview"**. Kotak penanda akan tampil di atas game.

## 1. Bar HP / MP dan EXP (OCR)
- Kotak **HP** (merah) dan **MP** (biru) harus **pas** menutupi bar HP/MP di kiri atas game.
- Angka di kartu HP/MP (panel kiri) harus **sama** dengan angka asli di game (cur/max).
- Angka **EXP %** harus mendekati nilai di game.
- Diagnostik: **`diagnostik/kalib-vitals.png`** (frame + kotak area). Kalau meleset, kirim gambar ini.

## 2. Target monster
- Tekan **Tab** (atau tombol pilih monster) ke sebuah monster.
- Kotak **TARGET** harus menyala **hijau** tepat di bar HP monster, dan **berkurang** saat diserang.
- Nama monster yang dibaca ada di **`diagnostik/nama-monster/`** (potongan gambar + `kalib-nama-monster.txt`).

## 3. Skill & cooldown
- Lihat **tab Log**: tiap serangan muncul "Serang monster (skill)".
- **Rotasi kondisional** (KONDISI = AoE / Fokus di tab Skill): Log akan menyebut
  **"Serang AoE (n monster)"** atau **"Serang fokus (n monster)"** — pastikan `n` masuk akal.
- Jumlah monster dibaca dari **warna** (Setelan → Berburu → monster_colors). Kalau warna belum disetel,
  kondisi **diabaikan** dan skill tetap nembak seperti "Selalu". Setel warna agar AoE/Fokus akurat.

## 4. Buff
- Di **tab Statistik**, chip **"Ikon buff dipelajari"** jadi ✔ setelah buff pertama dipasang.
- Saat start, buff yang ikonnya masih tampil tidak dipasang ulang.
- Diagnostik: **`diagnostik/kalib-buff.png`** (kotak baris buff).

## 5. Peta & titik berburu
- Klik **Mulai** (titik berburu dicatat), lalu buka **peta dunia (W)** atau tab Peta.
- Titik merah + area radius harus muncul **di posisi karakter yang benar** di peta.
- Diagnostik: **`diagnostik/kalib-map.png`**, **`kalib-map-walk.png`**, **`kalib-map-samples.txt`**.

## 6. Captcha
- Kalau jendela **"Verify Captcha"** muncul, bot membaca & mengisi otomatis (cek **tab Log** + log captcha Excel).
- Kalau kotak teks game aktif tapi captcha **tidak dikenali**, bot menyimpan **`diagnostik/kalib-captcha-miss.png`** —
  kirim gambar itu agar deteksi diperbaiki.

## 7. Login otomatis
- Kalau login macet / layar login tak dikenali, dump tersimpan di **`diagnostik/login/`**.

## Kalau ada yang tidak beres
Tab **📊 Statistik → "📦 Buat laporan (zip)"** → file `laporan-diagnostik-<tanggal>.zip` (berisi folder
diagnostik + bot.log) muncul di folder program. Kirim zip itu ke pembuat bot.
