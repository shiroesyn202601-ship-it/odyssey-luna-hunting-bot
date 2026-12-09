@echo off
rem Build installer Luna Hunting Bot -> installer\LunaHuntingBot-Setup-<versi>.exe
rem Pakai: build-installer.bat [versi]      contoh: build-installer.bat 1.0.1
rem Build dilakukan ke build\installer-dist (terpisah), jadi dist\ beserta data di dalamnya tidak tersentuh.
setlocal
cd /d "%~dp0"
set VER=%~1
rem Tanpa argumen: ambil versi dari lunabot\version.py (sumber tunggal nomor versi).
if "%VER%"=="" for /f "usebackq delims=" %%v in (`python -c "from lunabot.version import __version__; print(__version__)"`) do set VER=%%v
if "%VER%"=="" set VER=1.0.0

set ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe
if not exist "%ISCC%" set ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe
if not exist "%ISCC%" (
  echo Inno Setup 6 belum terpasang. Jalankan: winget install JRSoftware.InnoSetup
  exit /b 1
)

echo [1/2] PyInstaller...
pyinstaller --noconfirm --distpath build\installer-dist --workpath build\installer-work LunaHuntingBot.spec || exit /b 1

echo [2/2] Inno Setup...
"%ISCC%" /DAppVersion=%VER% installer.iss || exit /b 1

echo.
echo Selesai: installer\LunaHuntingBot-Setup-%VER%.exe
