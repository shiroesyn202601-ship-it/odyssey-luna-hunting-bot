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


_act = None


class _ActFormat(logging.Formatter):
    """Activity lines as they are; bot-log messages marked "LOG" so both read apart in one file."""

    def format(self, record):
        line = super().format(record)
        if record.name != "lunabot.aktivitas":
            head, _, msg = line.partition("  ")
            line = f"{head}  LOG {msg}"
        return line


def activity_logger() -> logging.Logger:
    """Activity record diagnostik/aktivitas[-N].log: every bot action (key / click / walk result), every change
    of what the bot is busy with, AND every message of the bot log, one timestamped line each, in time order --
    to read back afterwards what the bot really did. 5 MB, then one .1 backup. Set up once per app."""
    global _act
    if _act is not None:
        return _act
    import logging.handlers
    try:
        from . import instance
        slot = instance.SLOT
    except Exception:
        slot = 1
    act = logging.getLogger("lunabot.aktivitas")
    act.setLevel(logging.INFO)
    act.propagate = False                       # its lines stay out of bot.log / the Log tab
    try:
        h = logging.handlers.RotatingFileHandler(path("aktivitas.log" if slot == 1 else f"aktivitas-{slot}.log"),
                                                 maxBytes=5 * 1024 * 1024, backupCount=1, encoding="utf-8")
        h.setFormatter(_ActFormat("%(asctime)s.%(msecs)03d  %(message)s", "%Y-%m-%d %H:%M:%S"))
        h.setLevel(logging.INFO)
        act.addHandler(h)
        log.addHandler(h)                       # the bot log too, in the same file (marked LOG)
    except Exception as e:
        log.debug("Rekaman aktivitas tidak bisa dibuat: %s", e)
    _act = act
    return act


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


# ---------------------------------------------------------------------------------------------------------------
# Log per karakter: karakter/<nama>/log/bot.log (+ satu file per hari yang lalu, 30 hari), tetap ada setelah
# aplikasi ditutup. Tutup otomatis: screenshot terakhir + alasannya disimpan di sana juga, dan ditampilkan lagi
# saat aplikasi dibuka berikutnya (supaya jelas kenapa / pada layar apa bot tertutup).

LAST_CLOSE = "terakhir-ditutup.txt"


def char_log_dir() -> Path:
    """log/ folder of the character this window plays (karakter/<nama>/log), or <program>/log without one."""
    from . import config
    cur = config.current_path()
    base = cur.parent if cur.parent != ROOT else ROOT
    d = base / "log"
    d.mkdir(parents=True, exist_ok=True)
    return d


def char_log_handler() -> logging.Handler:
    """File handler for the character's own log: one file, a new one every midnight, 30 days kept."""
    import logging.handlers
    h = logging.handlers.TimedRotatingFileHandler(char_log_dir() / "bot.log", when="midnight", backupCount=30,
                                                  encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%Y-%m-%d %H:%M:%S"))
    return h


def save_close_shot(frame, reason: str, frame_age: float | None = None, what: str = "Aplikasi ditutup otomatis",
                    note: bool = True) -> Path | None:
    """The app closes by itself: keep the last game picture + the reason in the character's log folder
    (log/tutup/, newest 30), write both into the log with a clickable file:// link, and leave a note that is
    shown when the app is opened again. Returns the picture's path (None without a picture). Never raises."""
    log = logging.getLogger("lunabot")
    shot = None
    try:
        d = char_log_dir() / "tutup"
        d.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        if frame is not None:
            shot = d / f"{'tutup' if note else 'berhenti'}-{stamp}.png"
            if not cv2.imwrite(str(shot), frame):
                shot = None
        for old in sorted(d.glob("tutup-*.png"))[:-30] + sorted(d.glob("berhenti-*.png"))[:-30]:
            try:
                old.unlink()
            except Exception:
                pass
        age = f" (layar {frame_age:.0f} dtk sebelum ditutup)" if frame_age is not None and frame_age >= 2 else ""
        link = shot.resolve().as_uri() if shot else "(tidak ada gambar layar)"
        log.warning("%s. Alasan: %s", what, reason)
        log.warning("Screenshot terakhir%s: %s", age, link)
        if note:
            (char_log_dir() / LAST_CLOSE).write_text(
                f"waktu: {time.strftime('%Y-%m-%d %H:%M:%S')}\nalasan: {reason}\nscreenshot: {link}\n",
                encoding="utf-8")
    except Exception as e:
        log.warning("Simpan screenshot saat tutup gagal: %s", e)
    return shot


def last_close_note() -> str | None:
    """The note left by the last automatic close (once: it is marked as read afterwards), or None."""
    try:
        p = char_log_dir() / LAST_CLOSE
        if not p.exists():
            return None
        txt = p.read_text(encoding="utf-8")
        p.replace(p.with_suffix(".dibaca.txt"))
        return txt
    except Exception:
        return None
