"""Satu tempat untuk semua berkas diagnostik (gambar + catatan) yang dibuat bot saat kalibrasi / berburu.

Dulu berkas kalib-*.png, nama-*.png, calib-login, dst. berserakan di folder program (di sebelah .exe), jadi
sulit dibersihkan dan dikirim ke pembuat bot. Sekarang semuanya masuk ke satu folder `diagnostik/`:

    diagnostik/
        kalib-vitals.png, kalib-buff.png, kalib-map.png, kalib-hotbar.png, ...
        login/        (dump layar login yang tak dikenali)
        nama-monster/ (potongan nama monster untuk mengecek OCR)

Fungsi save()/text() aman dipanggil dari mana saja (tidak pernah melempar error) dan membuat folder otomatis.
report_zip() mengemas folder ini + bot.log jadi satu .zip yang enak dikirim ke pembuat bot.
"""
import logging
import time
import zipfile
from pathlib import Path

import cv2

from .config import CAPTCHA_ROOT, ROOT

log = logging.getLogger("lunabot")

DIR = CAPTCHA_ROOT / "diagnostik"       # dev build: folder project (ikut tersimpan antar-rebuild) — sama seperti captcha-log


def dir_for(sub: str = "") -> Path:
    """Pastikan folder diagnostik (atau subfoldernya) ada, lalu kembalikan Path-nya."""
    d = DIR / sub if sub else DIR
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return d


def path(name: str, sub: str = "") -> Path:
    """Path lengkap sebuah berkas diagnostik (folder dibuat otomatis). name boleh mengandung subfolder."""
    return dir_for(sub) / name


def save(name: str, image, sub: str = "") -> Path | None:
    """Simpan gambar BGR (numpy) ke diagnostik/[sub/]name. Tidak pernah melempar error."""
    try:
        p = path(name, sub)
        cv2.imwrite(str(p), image)
        return p
    except Exception as e:
        log.debug("Simpan diagnostik %s gagal: %s", name, e)
        return None


def text(name: str, line: str, sub: str = "", append: bool = True) -> None:
    """Tulis / tambah satu baris teks ke berkas diagnostik. Tidak pernah melempar error."""
    try:
        with open(path(name, sub), "a" if append else "w", encoding="utf-8") as f:
            f.write(line if line.endswith("\n") else line + "\n")
    except Exception as e:
        log.debug("Tulis diagnostik %s gagal: %s", name, e)


def report_zip() -> Path | None:
    """Kemas seluruh folder diagnostik + bot.log menjadi satu .zip bertimestamp, untuk dikirim ke pembuat bot.
    Dikembalikan path .zip-nya (None kalau gagal / tidak ada apa-apa)."""
    try:
        dir_for()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        out = ROOT / f"laporan-diagnostik-{stamp}.zip"
        logs = sorted(ROOT.glob("bot*.log"))
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for f in DIR.rglob("*"):
                if f.is_file():
                    z.write(f, Path("diagnostik") / f.relative_to(DIR))
            for lg in logs:
                try:
                    z.write(lg, lg.name)
                except OSError:
                    pass
        return out
    except Exception as e:
        log.debug("Buat laporan diagnostik gagal: %s", e)
        return None
