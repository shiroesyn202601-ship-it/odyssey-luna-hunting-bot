"""Record of every captcha: captcha-log/ next to the app, readable in Excel (captcha.xlsx).

One row per answer try: time, window, account, character, the captcha picture, what was typed, what the
input box showed before OK, how it was read
and whether the game accepted it. All windows (separate processes) write into the same folder: a lock file
keeps them taking turns. The rows are kept in captcha.jsonl (always appendable); captcha.xlsx is made again
from it after every captcha, so a row is never lost while the Excel file is open (it is updated next time).
"""
import json
import logging
import time

import cv2

from .config import CAPTCHA_ROOT

log = logging.getLogger("lunabot")

DIR = CAPTCHA_ROOT / "captcha-log"
PICS = DIR / "gambar"
JOURNAL = DIR / "captcha.jsonl"
XLSX = DIR / "captcha.xlsx"
LOCK = DIR / ".lock"

COLUMNS = (("No", 6), ("Waktu", 20), ("Jendela", 9), ("Akun", 18), ("Karakter", 22), ("Gambar captcha", 30),
           ("Percobaan", 11), ("Model", 13), ("Tebakan contoh angka", 20), ("Tebakan OCR", 14), ("Kode diketik", 14),
           ("Isi kotak sebelum OK", 14), ("Cara baca", 16), ("Hasil", 18), ("Detail baca", 40), ("File gambar", 34))
COL = {name: i + 1 for i, (name, _) in enumerate(COLUMNS)}
RESULT_FILL = {"Benar": "C6EFCE", "Salah": "FFC7CE", "Salah ketik": "F4B084", "Tidak terbaca": "FFEB9C",
               "Dialog hilang (belum diisi)": "D9D9D9"}


class _Lock:
    """Cross-process lock (msvcrt) on captcha-log/.lock; waits up to ~10 s."""
    def __enter__(self):
        import msvcrt
        DIR.mkdir(parents=True, exist_ok=True)
        self.f = open(LOCK, "a+b")
        for _ in range(100):
            try:
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
                return self
            except OSError:
                time.sleep(0.1)
        return self                      # could not lock: write anyway (worst case two rows interleave)

    def __exit__(self, *exc):
        import msvcrt
        try:
            self.f.seek(0)
            msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        self.f.close()


def record(picture, *, slot, account, character, code, method, result, attempt, detail="", guess_tpl="",
           guess_ocr="", seen="", model="angka"):
    """Save the picture and add a row; returns the picture's path (None without one). Never raises (a broken
    record must not stop the hunting)."""
    try:
        with _Lock():
            PICS.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            name = f"{stamp}-jendela{slot}-coba{attempt}-{code or 'tidakterbaca'}.png"
            if picture is not None:
                cv2.imwrite(str(PICS / name), picture)
            row = {"waktu": time.strftime("%Y-%m-%d %H:%M:%S"), "jendela": slot, "akun": account or "-",
                   "karakter": character or "-", "kode": code or "", "cara": method, "hasil": result,
                   "percobaan": attempt, "model": model, "tebak_contoh": guess_tpl, "tebak_ocr": guess_ocr, "isi_kotak": seen,
                   "detail": detail, "gambar": name if picture is not None else ""}
            with open(JOURNAL, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            _write_xlsx()
            return PICS / name if picture is not None else None
    except Exception as e:
        log.warning("Catatan captcha gagal disimpan: %s", e)
    return None


def _rows():
    rows = []
    if JOURNAL.exists():
        for line in JOURNAL.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows


def _write_xlsx():
    try:
        from openpyxl import Workbook
        from openpyxl.drawing.image import Image as XLImage
        from openpyxl.styles import Alignment, Font, PatternFill
    except ImportError:
        log.warning("openpyxl tidak ada: catatan captcha hanya di captcha.jsonl")
        return
    rows = _rows()
    wb = Workbook()
    ws = wb.active
    ws.title = "Captcha"
    ws.append([c for c, _ in COLUMNS])
    for i, (_, width) in enumerate(COLUMNS):
        ws.column_dimensions[chr(65 + i)].width = width
        ws.cell(row=1, column=i + 1).font = Font(bold=True, color="FFFFFF")
        ws.cell(row=1, column=i + 1).fill = PatternFill("solid", fgColor="1F4E78")
    ws.freeze_panes = "A2"
    for n, r in enumerate(rows, start=1):
        ws.append([n, r.get("waktu"), f"#{r.get('jendela')}", r.get("akun"), r.get("karakter"), "",
                   r.get("percobaan"), r.get("model") or "angka", r.get("tebak_contoh", ""), r.get("tebak_ocr", ""), r.get("kode"),
                   r.get("isi_kotak", ""), r.get("cara"), r.get("hasil"), r.get("detail"), r.get("gambar")])
        rr = n + 1
        for c in range(1, len(COLUMNS) + 1):
            ws.cell(row=rr, column=c).alignment = Alignment(vertical="center", wrap_text=c == COL["Detail baca"])
        for c in ("Tebakan contoh angka", "Tebakan OCR", "Kode diketik", "Isi kotak sebelum OK"):
            ws.cell(row=rr, column=COL[c]).font = Font(name="Consolas", size=12, bold=c == "Kode diketik")
        fill = RESULT_FILL.get(r.get("hasil"))
        if fill:
            ws.cell(row=rr, column=COL["Hasil"]).fill = PatternFill("solid", fgColor=fill)
        pic = PICS / (r.get("gambar") or "")
        if r.get("gambar") and pic.exists():
            img = XLImage(str(pic))
            scale = min(1.0, 200 / max(1, img.width), 110 / max(1, img.height))
            img.width, img.height = int(img.width * scale), int(img.height * scale)
            ws.add_image(img, f"F{rr}")
            ws.row_dimensions[rr].height = img.height * 0.78 + 6
    ws.auto_filter.ref = f"A1:{chr(64 + len(COLUMNS))}{len(rows) + 1}"

    # summary per account
    sm = wb.create_sheet("Ringkasan")
    sm.append(["Akun", "Karakter", "Captcha (percobaan)", "Benar", "Salah", "Salah ketik", "Tidak terbaca", "Terakhir",
               "Contoh angka benar", "OCR benar"])
    for c in range(1, 11):
        sm.cell(row=1, column=c).font = Font(bold=True)
    per = {}
    for r in rows:
        k = (r.get("akun"), r.get("karakter"))
        d = per.setdefault(k, {"n": 0, "Benar": 0, "Salah": 0, "Salah ketik": 0, "Tidak terbaca": 0, "last": "", "tpl": 0, "ocr": 0})
        d["n"] += 1
        d[r.get("hasil")] = d.get(r.get("hasil"), 0) + 1
        if r.get("hasil") == "Benar":           # which guess matched the accepted answer
            d["tpl"] += r.get("tebak_contoh") == r.get("kode")
            d["ocr"] += r.get("tebak_ocr") == r.get("kode")
        d["last"] = max(d["last"], r.get("waktu") or "")
    for (akun, kar), d in sorted(per.items(), key=lambda kv: str(kv[0])):
        sm.append([akun, kar, d["n"], d["Benar"], d["Salah"], d["Salah ketik"], d["Tidak terbaca"], d["last"], d["tpl"], d["ocr"]])
    for col, w in zip("ABCDEFGHIJ", (18, 22, 20, 8, 8, 12, 14, 20, 18, 12)):
        sm.column_dimensions[col].width = w

    try:
        tmp = XLSX.with_suffix(".tmp.xlsx")
        wb.save(tmp)
        tmp.replace(XLSX)
    except PermissionError:
        log.info("captcha.xlsx sedang dibuka di Excel -> diperbarui di captcha berikutnya "
                 "(catatan tetap tersimpan di captcha.jsonl)")
        try:
            tmp.unlink()
        except OSError:
            pass
