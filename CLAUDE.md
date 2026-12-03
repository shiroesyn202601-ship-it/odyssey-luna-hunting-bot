# Luna Hunting Bot

## Rilis / update untuk orang lain
- Rilis atau update yang dibagikan ke orang lain SELALU lewat installer: `build-installer.bat <versi>`
  → `installer/LunaHuntingBot-Setup-<versi>.exe`. Jangan membagikan folder `dist/`.
- Setelah build, unggah installer ke GitHub Releases (pengguna download dari .../releases/latest):
  `"C:\Program Files\GitHub CLI\gh.exe" release create v<versi> installer\LunaHuntingBot-Setup-<versi>.exe --title "Luna Hunting Bot <versi>" --notes-file <catatan.md> --latest`
- Naikkan versi setiap rilis (MAJOR.MINOR.PATCH), lalu perbarui baris "Rilis terakhir" di README.md
  bagian "Rilis / update untuk orang lain".
- Build installer memakai `build/installer-dist/`, terpisah dari `dist/LunaHuntingBot/` (yang berisi data
  login/config milik user). Jadi build installer tidak perlu backup data.
- Lokasi install per-user `%LOCALAPPDATA%\Programs\Luna Hunting Bot` dipilih karena data user ditulis di sebelah
  exe (`lunabot/config.py` ROOT). Jangan pindah ke Program Files tanpa memindahkan lokasi data itu dulu.
- Detail lengkap: README.md, bagian "Rilis / update untuk orang lain (installer)".
