"""Reading short texts from the game picture with the OCR built into Windows (no extra install).

Only for labels shown to the player (map name, monster level / name): good on the map name, fine on the
level, so-so on monster names. Returns "" when Windows OCR is not available.
"""
import asyncio
import concurrent.futures
import logging
import re

import cv2
import numpy as np

log = logging.getLogger("lunabot")
_engine = False          # False = not tried yet, None = not available
# OCR runs on its own thread: the bot thread already has Playwright's event loop, asyncio.run() fails there
_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="ocr")
_warned = False


def _get_engine():
    global _engine
    if _engine is False:
        try:
            from winrt.windows.globalization import Language
            from winrt.windows.media.ocr import OcrEngine
            _engine = (OcrEngine.try_create_from_language(Language("en-US"))
                       or OcrEngine.try_create_from_user_profile_languages())
        except Exception as e:
            log.info("Baca teks (OCR Windows) tidak tersedia: %s", e)
            _engine = None
    return _engine


def _ocr_now(bgr):
    eng = _get_engine()
    if eng is None:
        return []
    import winrt.windows.storage.streams as ss
    from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
    bgra = np.ascontiguousarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA))
    h, w = bgra.shape[:2]
    dw = ss.DataWriter()
    dw.write_bytes(bgra.tobytes())
    sb = SoftwareBitmap.create_copy_from_buffer(dw.detach_buffer(), BitmapPixelFormat.BGRA8, w, h,
                                                BitmapAlphaMode.PREMULTIPLIED)

    async def run():
        return await eng.recognize_async(sb)
    return [ln.text for ln in asyncio.run(run()).lines]


def ocr_lines(bgr):
    global _warned
    if bgr is None or bgr.size == 0:
        return []
    try:
        return _pool.submit(_ocr_now, bgr).result(timeout=10)
    except Exception as e:
        if not _warned:
            _warned = True
            log.warning("Baca teks (OCR Windows) gagal: %r", e)
        return []


def map_name(frame, anchor):
    """Map name from the bar above the channel / coordinates box, e.g. "The Gate of Alker"."""
    if frame is None or not anchor:
        return ""
    x, y, bw, bh = anchor
    c = frame[max(0, y - 2 * bh - 8):max(1, y - 1), max(0, x - 8 * bw):x + 6 * bw]
    lines = ocr_lines(cv2.resize(c, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)) if c.size else []
    best = max(lines, key=len, default="")
    return re.split(r"\s*[\[\(\{]", best)[0].strip()


def target_name(line_bgr):
    """(level, name) from the target's name line picture ("Lv. 10 Bambooboo"). Either may be ""."""
    if line_bgr is None or line_bgr.size == 0:
        return "", ""
    best = ("", "")
    for s in (2, 3, 6):
        b = cv2.resize(line_bgr, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)
        b = cv2.copyMakeBorder(b, 30, 30, 30, 30, cv2.BORDER_REPLICATE)
        for text in ocr_lines(b):
            m = re.search(r"[LI1l][vV]\s*\.?\s*([0-9OoIl]{1,3})\s*(.*)", text)
            if not m:
                continue
            lv = m.group(1).translate(str.maketrans("OoIl", "0011"))
            name = re.sub(r"[^A-Za-z' -]", "", m.group(2)).strip()
            if len(name) > len(best[1]) or not best[0]:
                best = (lv, name if len(name) >= len(best[1]) else best[1])
    return best
