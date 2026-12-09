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


def char_name_area(frame, hp_bar):
    """The strip over the HP bar where the character's name is written, wide to the left as well (the name starts
    left of the bar: without the extra margin the first 1-2 chars get cut off)."""
    if frame is None or not hp_bar:
        return None
    x, y, w, h = hp_bar
    c = frame[max(0, y - 22):max(1, y - 1), max(0, x - 120):x + w + 20]
    return c if c.size else None


def char_name(frame, hp_bar):
    """Character name over the HP bar, read like map_name (wide strip, 2x / 3x, longest line), without the
    level ("Lv 50") or lone numbers. "" when nothing readable."""
    c = char_name_area(frame, hp_bar)
    if c is None:
        return ""
    words = []
    for s in (2, 3, 4):           # 4x added: some names (e.g. "Naotsugu") only read whole at the larger size
        for line in ocr_lines(cv2.resize(c, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)):
            for w in re.split(r"\s+", line):
                w = re.sub(r"[^A-Za-z0-9_]", "", w)
                if len(w) >= 3 and re.search(r"[A-Za-z]{2}", w) and not re.fullmatch(r"(?i)l[vy]l?\d*", w):
                    words.append(w)
    return max(words, key=len, default="")


_AMOUNT_RE = re.compile(r"([0-9][0-9.,]*)\s*/\s*([0-9][0-9.,]*)")
_PCT_RE = re.compile(r"([0-9]{1,3})[.,]([0-9]{1,2})\s*%")
_DIGIT_FIX = str.maketrans("OoIlBsS", "0011855")


def _digits(s):
    return re.sub(r"[^0-9]", "", s.translate(_DIGIT_FIX))


def bar_amount(frame, region):
    """OCR the "cur / max" numbers printed on a bar (HP/MP), e.g. "35273 / 35273".
    Returns (current, maximum) as ints with current<=maximum, or None when not readable."""
    if frame is None or not region:
        return None
    x, y, w, h = (int(v) for v in region)
    pad = max(6, int(h * 0.9))                   # numbers can sit a touch above/below the colored fill
    c = frame[max(0, y - pad):y + h + pad, max(0, x):x + w]
    if c.size == 0:
        return None
    for s in (3, 4):
        b = cv2.resize(c, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)
        b = cv2.copyMakeBorder(_sharpen(b), 18, 18, 18, 18, cv2.BORDER_REPLICATE)
        for text in ocr_lines(b):
            m = _AMOUNT_RE.search(text)
            if m:
                cur, mx = _digits(m.group(1)), _digits(m.group(2))
                if cur and mx and int(cur) <= int(mx) and int(mx) > 0:
                    return int(cur), int(mx)
    return None


_PCT_ANY = re.compile(r"([0-9]{1,3})[.,]([0-9]{1,2})\s*(%?)")


def percent_near(frame, region, hint=None, up=2.4, side=1.2):
    """OCR a percentage with decimals, e.g. "47.65%", in/around a bar region (the EXP text may sit on the bar
    or just above it). The "%" glyph often fails OCR, so a bare decimal is accepted too; when `hint` (0..1, the
    bar-fill estimate) is given, the decimal closest to it wins and a far-off reading is rejected (avoids
    grabbing an unrelated number). Returns a float percent (0..100) or None."""
    if frame is None or not region:
        return None
    x, y, w, h = (int(v) for v in region)
    gy, gx = int(h * up) + 8, int(w * side)
    c = frame[max(0, y - gy):y + h + gy, max(0, x - gx):x + w + gx]
    if c.size == 0:
        return None
    cands = []                                   # (value, had_percent_sign)
    for s in (3, 4):
        b = cv2.resize(c, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)
        b = cv2.copyMakeBorder(_sharpen(b), 18, 18, 18, 18, cv2.BORDER_REPLICATE)
        for text in ocr_lines(b):
            for m in _PCT_ANY.finditer(text.translate(_DIGIT_FIX)):
                val = float(f"{m.group(1)}.{m.group(2)}")
                if 0 <= val <= 100:
                    cands.append((val, bool(m.group(3))))
    if not cands:
        return None
    if hint is not None:
        h100 = hint * 100
        val, _ = min(cands, key=lambda c: (abs(c[0] - h100), not c[1]))
        return val if abs(val - h100) <= 6 else None   # sanity: must be near the bar estimate
    pct = [v for v, sign in cands if sign]
    return pct[0] if pct else cands[0][0]


_LVL_RE = re.compile(r"[LI1l][vVyY]\s*\.?\s*([0-9OoIl]{1,3})\s*(.*)")
_LVL_LEAK = re.compile(r"^\s*[LI1l][vVyY]\s*\.?\s*[0-9OoIl]{0,3}\s*")


def _clean_monster_name(rest):
    """A monster name from an OCR fragment: keep only letters / space / apostrophe / hyphen, drop lone 1-letter
    bits, and reject a reading with an unreadable character (OCR could not make out a letter -> not trustworthy)."""
    if "�" in rest:
        return ""
    name = re.sub(r"[^A-Za-z' -]", " ", rest)
    name = re.sub(r"\s+", " ", name).strip()
    return " ".join(t for t in name.split(" ") if len(t) >= 2)


def _sharpen(b):
    """Unsharp mask: brings back thin strokes (e.g. the 'l' in "Blue") that upscaling blurs away -- the game font
    is thin and outlined, and without this the OCR drops those strokes ("Blue" -> "Bue")."""
    blur = cv2.GaussianBlur(b, (0, 0), 2)
    return cv2.addWeighted(b, 1.7, blur, -0.7, 0)


def target_name(line_bgr):
    """(level, name) from the target's name-line picture ("Lv. 10 Bambooboo"). Either may be "". Reads the
    picture upscaled, both sharpened and plain, and keeps the level/name that the most readings agree on.
    Garbled fragments are dropped: lone letters, an unreadable character (replacement glyph), a merged word, and
    a "Lv 10" that leaked into the name text. The best name wins by agreement, then by looking most like a
    proper name (every word capitalised), then length -- so a clean reading is not beaten by a longer garbled one."""
    if line_bgr is None or line_bgr.size == 0:
        return "", ""
    lv_votes, name_votes = [], []
    for s in (3, 4):
        base = cv2.resize(line_bgr, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)
        for b in (_sharpen(base), base):
            b = cv2.copyMakeBorder(b, 26, 26, 26, 26, cv2.BORDER_REPLICATE)
            for text in ocr_lines(b):
                m = _LVL_RE.search(text)
                if m:
                    lv_votes.append(m.group(1).translate(str.maketrans("OoIl", "0011")))
                    rest = m.group(2)
                else:                   # no level read here: it may have leaked into the name text -> strip it
                    rest = _LVL_LEAK.sub("", text)
                name = _clean_monster_name(rest)
                if len(name) >= 3 and re.search(r"[A-Za-z]{3}", name):
                    name_votes.append(name)
    lv = max(set(lv_votes), key=lv_votes.count) if lv_votes else ""
    name = max(name_votes, key=lambda n: (name_votes.count(n),
               all(w[:1].isupper() for w in n.split()), len(n))) if name_votes else ""
    return lv, name
