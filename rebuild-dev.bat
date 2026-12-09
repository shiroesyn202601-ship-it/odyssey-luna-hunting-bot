@echo off
rem Rebuild exe untuk TEST LOKAL tanpa menghilangkan data user.
rem Bangun ke folder bersih (build\dev-dist), lalu salin HANYA file program
rem (_internal\ + LunaHuntingBot.exe) ke dist\LunaHuntingBot. Data user di dist
rem (browser-profile*, karakter\, accounts.yaml, config*.yaml, avoid*.yaml, dll)
rem TIDAK disentuh -- jadi tidak perlu backup/restore manual.
rem Pakai: rebuild-dev.bat
setlocal
cd /d "%~dp0"

rem PENTING: tutup dulu semua window LunaHuntingBot sebelum build. File di dist\ (exe + _internal)
rem terkunci oleh proses yang hidup -> robocopy/copy bisa menggantung lama. (robocopy di bawah
rem sudah /R:3 /W:1 supaya gagal cepat, bukan menggantung berjam-jam, kalau masih ada yang terkunci.)

echo [1/2] PyInstaller (ke build\dev-dist, folder bersih)...
pyinstaller --noconfirm --distpath build\dev-dist --workpath build\dev-work LunaHuntingBot.spec || exit /b 1

set "SRC=build\dev-dist\LunaHuntingBot"
set "DST=dist\LunaHuntingBot"
if not exist "%DST%" mkdir "%DST%"

echo [2/2] Salin file program ke %DST% (data user tetap)...
rem /MIR aman di _internal: folder itu hanya berisi file program, tanpa data user.
rem /R:3 /W:1 = kalau ada file terkunci, gagal cepat (3x retry @1s), JANGAN menggantung berjam-jam.
robocopy "%SRC%\_internal" "%DST%\_internal" /MIR /R:3 /W:1 /NFL /NDL /NJH /NJS /NP >nul
copy /y "%SRC%\LunaHuntingBot.exe" "%DST%\LunaHuntingBot.exe" >nul

echo.
echo Selesai. dist\LunaHuntingBot diperbarui; data user tidak tersentuh.
endlocal
