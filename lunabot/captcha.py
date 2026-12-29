"""The game's "Verify Captcha" window: find the code, read it (no AI, no internet), type it, click OK.

The window has a short countdown (about 40 s); without an answer the character is stuck. The window is found
by its title "Verify Captcha" (templates/captcha.png); the code panel is right under the title, the input box and
OK under that. OK is the same button picture the login uses (templates/ok.png), with a fallback by position.

Reading, two ways (no AI):
1. Digit pictures ("template matching", the usual way for a captcha with one fixed font): the code is cut into
   single digits, each compared with example pictures of 0-9. Examples come with the app (templates/angka) and
   are LEARNED: every answer the game accepts adds its digits (captcha-log/angka). The more captchas, the surer.
2. Windows' own OCR, for digits that don't match an example well enough yet.

Second kind (since 2026-12-06), "Pick the one that matches.": one symbol in the panel and a row of symbol buttons
under it; read_pick compares the shapes (red fill + symmetry) and Solver._answer_pick clicks the closest one.
Third kind, "Pick the one that is different." / "Pick the lit button.": only text in the panel, the buttons hold
3+ symbols of which one is unlike the rest (a star among arrows, the circle with a glow): read_odd.
Fourth kind, "Type the digit in another colour.": separate digits, one with yellow fill and red outline (the
others red fill, yellow outline): type only that digit (read_colour_digit).
The order sentence in the panel is also read (read_instruction, OCR): its keyword (matches / different / lit /
colour) picks the right reader by MEANING, so a new order whose answer is not "the odd one" is not answered
blindly; when the sentence can't be read the bot falls back to choosing the reader by layout as before.

Typing: click the middle of the input box, clear it, press the digits one at a time (typed fast the game drops
some: 3689 arrived as "36"), then read the box back before OK and retype when it differs (Solver._fill).

Every captcha is recorded (captcha_log: Excel with account, character, picture taken after typing, what the input
box showed before OK, time, result). Result "Salah" = the game refused the code that was in the box (misread);
"Salah ketik" = the box held something else than the code (typing failed, the reading was right).
"""
import logging
import re
import time
import uuid

import cv2
import numpy as np

from . import captcha_log

log = logging.getLogger("lunabot")

DEFAULTS = {
    "enabled": True,
    "max_tries": 3,                    # wrong answers in a row on one window before giving up on it
}
CHECK_EVERY = 0.5          # s between looks for the window while it is not there
RETRY_AFTER = 2.0          # s before trying again after a failed reading


# ---------- finding the window ----------
# The window's title "Verify Captcha" (templates/captcha.png, without the countdown) is found like the login
# windows. The code panel, input box and OK sit at fixed places under it (measured on the game window).
CODE_FROM_TITLE = (-1, 30, 179, 53)      # code panel (x, y, w, h) from the title picture's top-left
OK_FROM_TITLE = (71, 123)                 # OK button picture's top-left from the title picture's top-left
TITLE_LOOSE = 0.75         # title this similar is enough when OK sits right under it (quest text over the title)
# When the game window is made small, Chrome draws the game smaller and the frame is scaled back up to the
# game's own size -> the title blurs and the sharp template drops below the thresholds above (0.5x window:
# title match only 0.60), so the captcha goes undetected and the bot never answers it. Blur BOTH template and
# frame and the match is blur-invariant again (0.5x -> 0.94); corroborate with the OK button below the title
# so a chance match on other blue UI text is not taken for a captcha.
TITLE_BLUR = 0.88
OK_BLUR = 0.88
_BLUR_SIGMA = 1.2


def _blur(img):
    return cv2.GaussianBlur(img, (0, 0), _BLUR_SIGMA)


def _find_title_blurred(gray):
    """Top-left of the captcha title found blur-against-blur (for a small, upscaled-and-blurred game window),
    corroborated by the OK button in the band below it; None when not found or not corroborated. Tries every
    language variant of the title template (English "Verify Captcha", Indonesian "Verifikasi Captcha", ...)."""
    from . import autologin
    ok = autologin._tpl("ok")
    gb = _blur(gray)
    best = None                                    # (score, top-left, title template)
    for name in autologin._variant_names("captcha"):
        cap = autologin._tpl_opt(name)
        if cap is None or gray.shape[0] < cap.shape[0] or gray.shape[1] < cap.shape[1]:
            continue
        _, ts, _, cand = cv2.minMaxLoc(cv2.matchTemplate(gb, _blur(cap), cv2.TM_CCOEFF_NORMED))
        if ts >= TITLE_BLUR and (best is None or ts > best[0]):
            best = (ts, cand, cap)
    if best is None:
        return None
    _, cand, cap = best
    tx, ty = cand
    y0 = min(gray.shape[0] - ok.shape[0], ty + cap.shape[0] + 20)
    y1 = min(gray.shape[0], ty + cap.shape[0] + 170)
    x0, x1 = max(0, tx - 30), min(gray.shape[1], tx + cap.shape[1] + 40)
    if y1 - y0 < ok.shape[0] or x1 - x0 < ok.shape[1]:
        return None
    _, os, _, _ = cv2.minMaxLoc(cv2.matchTemplate(_blur(gray[y0:y1, x0:x1]), _blur(ok), cv2.TM_CCOEFF_NORMED))
    return cand if os >= OK_BLUR else None


def find_box(frame):
    """(x, y, w, h) of the panel with the code, or None when the captcha window is not open."""
    from . import autologin
    if frame is None or frame.size == 0:
        return None
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    try:
        loc = autologin.find(gray, "captcha")
        if loc is None:
            # the green quest list ("[Daily] Hunt 40 Monsters") may be drawn over the title: accept a less
            # similar title when the OK button is exactly where it belongs under it
            t = autologin._tpl("captcha")
            _, score, _, cand = cv2.minMaxLoc(cv2.matchTemplate(gray, t, cv2.TM_CCOEFF_NORMED))
            if score >= TITLE_LOOSE:
                ox, oy = cand[0] + OK_FROM_TITLE[0], cand[1] + OK_FROM_TITLE[1]
                if autologin.find(gray, "ok", (ox - 3, oy - 3, ox + 34, oy + 20)) is not None:
                    loc = cand
        if loc is None:                        # small window -> blurred title: match blur-vs-blur
            loc = _find_title_blurred(gray)
    except FileNotFoundError:
        return None
    if loc is None:
        return None
    dx, dy, w, h = CODE_FROM_TITLE
    fh, fw = frame.shape[:2]
    x, y = loc[0] + dx, loc[1] + dy
    if x < 0 or y < 0 or x + w > fw or y + h > fh:
        return None
    return x, y, w, h


def ok_button(frame, box):
    """Centre of the OK button under the code panel."""
    from . import autologin
    x, y, w, h = box
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    area = (x - w // 2, y + h, x + w + w // 2, y + h + 3 * h)
    try:
        loc = autologin.find(gray, "ok", area)
    except FileNotFoundError:
        loc = None
    if loc is not None:
        return autologin.center("ok", loc)
    return x + w // 2, int(y + h + 0.89 * h)                   # measured on the game window


def input_box(box, ok):
    """Centre of the input box: its middle sits ~30 px (0.57 x panel height) above the OK button's centre
    (measured on the logged captcha pictures; the old midpoint formula hit the box's top border)."""
    x, y, w, h = box
    return x + w // 2, int(ok[1] - 0.57 * h)


# ---------- "Pick the one that matches." (second kind of captcha window) ----------
# Same window and title, but the panel shows ONE symbol (moon, 8, arrow, plus, ...) and under it a row of
# buttons with symbols: click the button whose symbol is the same as the panel's. Symbols are yellow / red /
# pink on blue (the button frames are not), so a "warm colour" mask cuts them out cleanly.
PICK_STRIP = (90, 25, 95)    # option row: x from box x - 90 to box right + 90, y from panel bottom + 25 to + 95
PICK_SIZE = 32               # symbols are compared at this size (panel and buttons draw them at different sizes)


def _warm(img):
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    H, S, V = (hsv[:, :, i].astype(np.int16) for i in range(3))
    return (((H < 35) | (H > 150)) & (S > 90) & (V > 120)).astype(np.uint8)


def _symbols(img, min_area=120):
    """Warm-coloured blobs: [(x, y, w, h, mask cut to the blob)]."""
    n, lab, st, _ = cv2.connectedComponentsWithStats(_warm(img), connectivity=8)
    return [(int(st[i][0]), int(st[i][1]), int(st[i][2]), int(st[i][3]),
             (lab[st[i][1]:st[i][1] + st[i][3], st[i][0]:st[i][0] + st[i][2]] == i).astype(np.uint8) * 255)
            for i in range(1, n) if st[i][4] >= min_area]


def _red_part(img, sym):
    """The red / pink fill inside a symbol (its thick yellow outline makes every symbol a round blob; the fill
    keeps the real shape: cross, moon, 8, arrow). Cut to its own box; None when there is no red."""
    x, y, w, h, mask = sym
    hsv = cv2.cvtColor(img[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    H, S, V = (hsv[:, :, i].astype(np.int16) for i in range(3))
    m = (((H < 12) | (H > 150)) & (S > 80) & (V > 80)).astype(np.uint8) * 255
    m[mask == 0] = 0
    ys, xs = np.nonzero(m)
    if len(xs) < 12:
        return None
    return m[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def _norm(mask):
    """Mask -> PICK_SIZE x PICK_SIZE floats, centred on a square (keeps the aspect ratio)."""
    h, w = mask.shape
    s = max(h, w)
    sq = np.zeros((s, s), np.uint8)
    sq[(s - h) // 2:(s - h) // 2 + h, (s - w) // 2:(s - w) // 2 + w] = mask
    return cv2.resize(sq, (PICK_SIZE, PICK_SIZE), interpolation=cv2.INTER_AREA).astype(np.float32) / 255


def _iou(a, b):
    return float(np.minimum(a, b).sum() / max(1e-6, np.maximum(a, b).sum()))


def _feats(mask):
    """Shape numbers that survive the size difference between panel and buttons: mirror up/down, mirror
    left/right, mirror on the diagonal (a cross has all three, an arrow only left/right), how full it is."""
    n = _norm(mask)
    return np.array([_iou(n, n[::-1]), _iou(n, n[:, ::-1]), _iou(n, n.T), float((mask > 0).mean())])


def _pick_distance(t_img, t_sym, o_img, o_sym):
    """0 = same symbol; bigger = more different. Mostly the red fill, a little the outline."""
    d = 0.5 * float(np.abs(_feats(t_sym[4]) - _feats(o_sym[4])).sum())
    tr, orr = _red_part(t_img, t_sym), _red_part(o_img, o_sym)
    if tr is not None and orr is not None:
        # overlap of the red fills counts double: symmetry alone put a skewed panel arrow nearer a star
        d += 0.5 * float(np.abs(_feats(tr) - _feats(orr)).sum()) + 2.0 * (1.0 - _iou(_norm(tr), _norm(orr)))
    elif (tr is None) != (orr is None):
        d += 1.0                                                  # one red-filled, the other not
    return d


def read_pick(frame, box):
    """The window is the "pick the matching symbol" kind: {"target": (w, h), "options": [(cx, cy, score)],
    "best": index, "detail": str}; None when it is the usual "type the four digits" kind. Digit captchas have one
    wide blob in the panel (the digits touch) and only the input box under it, never a row of symbols."""
    x, y, w, h = box
    fh, fw = frame.shape[:2]
    target = [s for s in _symbols(frame[y:y + h, x:x + w]) if s[2] <= 1.6 * s[3] and s[3] <= 1.6 * s[2]]
    if len(target) != 1:
        return None
    panel = frame[y:y + h, x:x + w]
    tx, ty, tw, th, _ = target[0]
    sx0, sy0 = max(0, x - PICK_STRIP[0]), min(fh, y + h + PICK_STRIP[1])
    strip = frame[sy0:min(fh, y + h + PICK_STRIP[2]), sx0:min(fw, x + w + PICK_STRIP[0])]
    if strip.size == 0:
        return None
    opts = [s for s in _symbols(strip) if 0.6 * th <= s[3] <= 2.0 * th and 0.5 * tw <= s[2] <= 2.2 * tw]
    if len(opts) < 2:
        return None
    opts.sort(key=lambda s: s[0])                                 # left to right
    options = [(sx0 + s[0] + s[2] // 2, sy0 + s[1] + s[3] // 2, _pick_distance(panel, target[0], strip, s))
               for s in opts]
    best = min(range(len(options)), key=lambda i: options[i][2])
    detail = "simbol %dx%d | beda per pilihan (kecil = mirip): %s" % (
        tw, th, " ".join("%d:%.2f" % (i + 1, o[2]) for i, o in enumerate(options)))
    return {"target": (tw, th), "options": options, "best": best, "detail": detail}


def read_odd(frame, box):
    """The "odd one out" kinds: "Pick the one that is different." (3 arrows and a star) and "Pick the lit
    button." (4 red circles, one with a glow and rays). The panel holds only white text (no symbol), the buttons
    3+ symbols of about one size: click the one most unlike the others. Same answer shape as read_pick;
    None when the window is not this kind."""
    x, y, w, h = box
    fh, fw = frame.shape[:2]
    if _symbols(frame[y:y + h, x:x + w], 60):
        return None                                   # a symbol (matching kind) or digits in the panel
    sx0, sy0 = max(0, x - PICK_STRIP[0]), min(fh, y + h + PICK_STRIP[1])
    strip = frame[sy0:min(fh, y + h + PICK_STRIP[2]), sx0:min(fw, x + w + PICK_STRIP[0])]
    if strip.size == 0:
        return None
    opts = [s for s in _symbols(strip, 150) if 0.6 <= s[2] / s[3] <= 1.6 and s[3] >= 12]
    if len(opts) < 3:
        return None
    mid = float(np.median([s[3] for s in opts]))
    opts = sorted([s for s in opts if 0.6 * mid <= s[3] <= 1.6 * mid], key=lambda s: s[0])
    if len(opts) < 3:
        return None
    n = len(opts)
    dist = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            dist[i][j] = dist[j][i] = _pick_distance(strip, opts[i], strip, opts[j])
    odd = [sum(row) / (n - 1) for row in dist]        # how unlike the others each one is (big = odd one out)
    options = [(sx0 + s[0] + s[2] // 2, sy0 + s[1] + s[3] // 2, d) for s, d in zip(opts, odd)]
    best = max(range(n), key=lambda i: odd[i])
    detail = "cari yang beda | beda dari yang lain (besar = beda): %s" % " ".join(
        "%d:%.2f" % (i + 1, d) for i, d in enumerate(odd))
    return {"target": None, "options": options, "best": best, "detail": detail, "kind": "beda"}


# ---------- reading the instruction sentence ----------
# The panel carries a short English order: "Pick the one that matches." / "Pick the one that is different." /
# "Pick the lit button." / "Type the digit in another colour.". Reading it (OCR) lets the bot choose the right
# reader by MEANING, not only by layout: a future order whose answer is not "the odd one" would otherwise be
# answered wrong. The sentence sits in the panel, above the option row (buttons start at panel bottom + 25).
_INSTR = [(r"match", "cocok"), (r"differ", "beda"), (r"\blit\b", "nyala"), (r"colou?r", "warna")]


def read_instruction(frame, box):
    """OCR the panel's order; return what to do: 'cocok' (pick the match) | 'beda' (pick the different one) |
    'nyala' (pick the lit one) | 'warna' (type the odd-coloured digit) | '' (no known order read). Only
    keywords are matched, so OCR noise from the symbols does not matter."""
    x, y, w, h = box
    fh, fw = frame.shape[:2]
    strip = frame[max(0, y):min(fh, y + h + 22), max(0, x - 4):min(fw, x + w + 4)]
    if strip.size == 0:
        return ""
    from . import textread
    text = ""
    for s in (2, 3):
        text += " " + " ".join(textread.ocr_lines(
            cv2.resize(strip, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC))).lower()
    for pat, kw in _INSTR:
        if re.search(pat, text):
            return kw
    return ""


def _red_yellow(img):
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    H, S, V = (hsv[:, :, i].astype(np.int16) for i in range(3))
    warm = (S > 80) & (V > 90)
    return warm & ((H < 12) | (H > 150)), warm & (H >= 15) & (H < 35)


def _read_glyph(glyph):
    """One digit from a white-on-black picture: digit examples and Windows OCR. (digit, how)."""
    from . import textread
    d = _norm_digit(glyph)
    if d is None:
        return "", "-"
    ex = _examples()
    lab, s, sure = match_digit(d, ex) if ex else ("", 0.0, False)
    ys, xs = np.nonzero(glyph)
    g = glyph[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    img = cv2.cvtColor(255 - g, cv2.COLOR_GRAY2BGR)
    votes = {}
    for f in (2, 3, 4):
        big = cv2.copyMakeBorder(cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC), 25, 25, 25, 25,
                                 cv2.BORDER_CONSTANT, value=(255, 255, 255))
        t = re.sub(r"[^0-9]", "", "".join(textread.ocr_lines(big)).translate(_FIX))
        if len(t) == 1:
            votes[t] = votes.get(t, 0) + 1
    o = max(votes, key=votes.get) if votes else ""
    if o and (o == lab or votes[o] >= 2 or not lab):
        return o, f"contoh {lab or '?'}({s:.2f}) OCR {o}x{votes[o]}"
    return lab, f"contoh {lab or '?'}({s:.2f}) OCR {o or '-'}"


def read_colour_digit(frame, box):
    """"Type the digit in another colour.": separate digits, most red with a yellow outline, one (or more) the
    other way round (yellow fill, red outline). Answer = the digit(s) whose OUTLINE colour is the odd one,
    read from their fill. {"code", "how", "detail", ...like read_code}; None when not this kind (the usual
    captcha has all digits alike, mostly touching each other)."""
    x, y, w, h = box
    panel = frame[y:y + h, x:x + w]
    syms = sorted([s for s in _symbols(panel, 60) if s[3] >= 0.3 * h and s[2] <= 1.3 * s[3]], key=lambda s: s[0])
    if not 3 <= len(syms) <= 6:
        return None
    red, yellow = _red_yellow(panel)
    kernel = np.ones((3, 3), np.uint8)
    rings = []
    for sx, sy, sw, sh, m in syms:
        inner = cv2.erode(m, kernel, iterations=2)
        ring = (m > 0) & (inner == 0)
        r, yl = red[sy:sy + sh, sx:sx + sw][ring].sum(), yellow[sy:sy + sh, sx:sx + sw][ring].sum()
        rings.append(r / max(1, r + yl))                         # share of red on the outline
    odd = [i for i, v in enumerate(rings) if v >= 0.5]    # outline merah  → fill kuning
    normal = [i for i, v in enumerate(rings) if v < 0.5]  # outline kuning → fill merah
    if not odd or not normal:
        return None
    # angka yg "berbeda warna" = kelompok minoritas (lebih sedikit dari mayoritas)
    if len(odd) < len(normal) and len(normal) >= 2:
        minority, fill_mask = odd, yellow    # fill kuning = bentuk angka
    elif len(normal) < len(odd) and len(odd) >= 2:
        minority, fill_mask = normal, red    # fill merah = bentuk angka
    else:
        return None
    code, how = "", []
    for i in minority:
        sx, sy, sw, sh, m = syms[i]
        fill = (fill_mask[sy:sy + sh, sx:sx + sw] & (m > 0)).astype(np.uint8) * 255
        fill = cv2.morphologyEx(fill, cv2.MORPH_OPEN, kernel)
        dg, info = _read_glyph(fill)
        code += dg
        how.append(f"angka ke-{i + 1}: {info}")
    detail = "warna lain di angka ke-%s | garis luar merah: %s | %s" % (
        ",".join(str(i + 1) for i in minority), " ".join("%.2f" % v for v in rings), "; ".join(how))
    return {"code": code, "how": "angka warna lain", "detail": detail, "guess_tpl": "-", "guess_ocr": "-",
            "digits": []}


def code_area(frame, box):
    x, y, w, h = box
    pad = max(2, h // 12)
    return frame[y + pad:y + h - pad, x + pad:x + w - pad]


def _masks(code_bgr):
    """Black-digits-on-white pictures of the code, made in different ways (the captcha colours may differ):
    1. only the red / pink fill of the digits (the yellow outline makes digits touch, the line through them drops)
    2. everything that is not the blue background
    3. plain grey, dark/light flipped so the digits are dark"""
    hsv = cv2.cvtColor(code_bgr, cv2.COLOR_BGR2HSV)
    H, S, V = (hsv[:, :, i].astype(np.int16) for i in range(3))
    out = {}
    red = (((H < 12) | (H > 150)) & (S > 80) & (V > 90)).astype(np.uint8) * 255
    if red.mean() > 255 * 0.03:
        out["merah"] = 255 - red
    fg = (~((H > 90) & (H < 135) & (S > 60))).astype(np.uint8) * 255
    fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    if fg.mean() > 255 * 0.03:
        out["bukan-biru"] = 255 - fg
    g = cv2.cvtColor(code_bgr, cv2.COLOR_BGR2GRAY)
    out["abu"] = 255 - cv2.normalize(g, None, 0, 255, cv2.NORM_MINMAX)
    return out


# ---------- Windows OCR ----------
_FIX = str.maketrans({"O": "0", "o": "0", "D": "0", "Q": "0", "I": "1", "l": "1", "i": "1", "|": "1", "!": "1",
                      "Z": "2", "z": "2", "S": "5", "s": "5", "G": "6", "b": "6", "T": "7", "B": "8",
                      "g": "9", "q": "9"})


CODE_LEN = 4               # every captcha seen so far has 4 digits


def read_ocr(masks, want=CODE_LEN):
    """Digits read by Windows OCR on several pictures / sizes / thicknesses; the reading seen most wins (one
    reading sometimes drops a digit). A reading seen once is still used: a wrong answer costs one try, typing
    nothing costs them all."""
    from . import textread
    votes = {}
    for mask in masks.values():
        for thick in (0, 1):
            m = cv2.erode(mask, np.ones((2, 2), np.uint8)) if thick else mask     # erode white = thicker digits
            for f in (2.0, 2.5, 3.0):
                v = cv2.GaussianBlur(cv2.resize(m, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC), (3, 3), 0)
                v = cv2.cvtColor(cv2.copyMakeBorder(v, 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=255),
                                 cv2.COLOR_GRAY2BGR)
                t = re.sub(r"[^0-9]", "", "".join(textread.ocr_lines(v)).translate(_FIX))
                if 3 <= len(t) <= 8:
                    votes[t] = votes.get(t, 0) + 1
    if not votes:
        return "", "-", {}
    # a reading with the expected number of digits first (a dropped digit gives "374" for 3743), then votes
    best = max(votes, key=lambda t: (len(t) == want, votes[t], len(t)))
    return best, ", ".join(f"{t}x{n}" for t, n in sorted(votes.items(), key=lambda kv: -kv[1])), votes


# ---------- digit pictures (template matching, learned) ----------
DIGIT_SIZE = 28            # each digit is compared as a 28x28 picture
MATCH_OK = 0.85            # similarity a digit needs to count as recognised ("sure")
MATCH_GAP = 0.08           # ... and this much better than the best other digit
SURE_ALONE = 0.93          # an example overrules a different OCR digit only this sure (8 vs 6 scored 0.86)
EXAMPLES_PER_DIGIT = 30


def _digit_dirs():
    from .config import BUNDLE
    return [BUNDLE / "lunabot" / "templates" / "angka", captcha_log.DIR / "angka"]


def _norm_digit(binary):
    """White digit on black, cropped -> DIGIT_SIZE square (aspect kept, centred), slightly blurred."""
    ys, xs = np.nonzero(binary)
    if len(xs) == 0:
        return None
    d = binary[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    h, w = d.shape
    s = (DIGIT_SIZE - 4) / max(h, w)
    d = cv2.resize(d, (max(1, int(round(w * s))), max(1, int(round(h * s)))), interpolation=cv2.INTER_AREA)
    out = np.zeros((DIGIT_SIZE, DIGIT_SIZE), np.uint8)
    y0, x0 = (DIGIT_SIZE - d.shape[0]) // 2, (DIGIT_SIZE - d.shape[1]) // 2
    out[y0:y0 + d.shape[0], x0:x0 + d.shape[1]] = d
    return cv2.GaussianBlur(out, (3, 3), 0)


def _split_widest(cols):
    """cols: list of (x0, x1, mask). Split the widest piece where it has the least ink (two touching digits)."""
    i = max(range(len(cols)), key=lambda k: cols[k][1] - cols[k][0])
    x0, x1, m = cols[i]
    ink = (m[:, x0:x1] > 0).sum(axis=0)
    w = x1 - x0
    lo, hi = int(w * 0.3), int(w * 0.7)
    if hi - lo < 2:
        return None
    cut = x0 + lo + int(np.argmin(ink[lo:hi]))
    left, right = m.copy(), m.copy()
    left[:, cut:] = 0
    right[:, :cut] = 0
    return cols[:i] + [(x0, cut, left), (cut, x1, right)] + cols[i + 1:]


def segment(masks, want=CODE_LEN):
    """The code cut into single digits (left to right), as normalised pictures. [] when it can't be cut.
    Digits that touch (8 and 2 in "3826") come out as one piece: the widest piece is split until there are
    `want` digits, when it is clearly wider than one digit."""
    for key in ("merah", "bukan-biru"):
        if key not in masks:
            continue
        fg = (masks[key] < 128).astype(np.uint8) * 255
        n, lab, st, _ = cv2.connectedComponentsWithStats(fg, connectivity=8)
        comps = [[int(v) for v in st[i][:5]] + [i] for i in range(1, n)]
        if not comps:
            continue
        big = max(c[4] for c in comps)
        # the line through the code cuts a digit into a top and a bottom piece: join pieces first (they overlap
        # left-right), then drop what is too low to be a digit (bits of the line)
        comps = sorted([c for c in comps if c[4] >= 0.15 * big], key=lambda c: c[0])
        groups = []                                  # pieces of one digit (overlapping left-right) together
        for c in comps:
            if groups:
                g = groups[-1]
                gx0, gx1 = min(p[0] for p in g), max(p[0] + p[2] for p in g)
                overlap = min(gx1, c[0] + c[2]) - max(gx0, c[0])
                if overlap > 0.5 * min(c[2], gx1 - gx0):
                    g.append(c)
                    continue
            groups.append([c])
        cols = []
        for g in groups:
            top, bottom = min(c[1] for c in g), max(c[1] + c[3] for c in g)
            if bottom - top < 0.3 * fg.shape[0]:
                continue                             # a bit of the line (~3 px high), not a digit (a small, low
                #                                      "8" in "2287" was 17 px of 45: 0.4 dropped it)
            m = np.isin(lab, [c[5] for c in g]).astype(np.uint8) * 255
            cols.append((min(c[0] for c in g), max(c[0] + c[2] for c in g), m))
        while 0 < len(cols) < want:
            widths = sorted(c[1] - c[0] for c in cols)
            if widths[-1] < 1.5 * widths[len(widths) // 2] and len(cols) > 1:
                break                                # nothing clearly wider than a digit: don't cut a digit
            new = _split_widest(cols)
            if new is None:
                break
            cols = new
        pairs = [(d, m) for d, m in ((_norm_digit(m), m) for _, _, m in cols) if d is not None]
        if 3 <= len(pairs) <= 8:
            segment.raw = [m for _, m in pairs]          # un-normalised pictures (for the hole check)
            return [d for d, _ in pairs]
    segment.raw = []
    return []


def _holes(binary, close, min_part):
    """(top, bottom): the digit has a hole in its upper / lower part. close = px gaps closed first."""
    ys, xs = np.nonzero(binary)
    if len(xs) == 0:
        return False, False
    d = binary[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    if close:
        d = cv2.morphologyEx(d, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (close, close)))
    d = cv2.copyMakeBorder(d, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0)
    n, lab, st, _ = cv2.connectedComponentsWithStats((d == 0).astype(np.uint8), connectivity=4)
    outside = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]])))
    area = d.shape[0] * d.shape[1]
    top = bottom = False
    for i in range(1, n):
        if i in outside or st[i][4] < min_part * area:
            continue
        cy = (st[i][1] + st[i][3] / 2) / d.shape[0]
        top |= cy < 0.45
        bottom |= cy > 0.55
    return top, bottom


def is_eight(binary):
    """Sure it is an 8: a hole up top (seen as it is) and one down below (after closing small gaps). On the
    captchas so far every 6 / 9 failed this test and 4 of 5 eights passed it (the line through the code often
    breaks the 8's top loop, which then looks like a 6)."""
    return _holes(binary, 0, 0.02)[0] and _holes(binary, 3, 0.04)[1]


def upper_two_sides(digit):
    """Share of the rows in the upper part of a digit picture that have ink on the left AND on the right side.
    An 8 has its top loop there (both sides), a 6 only its stem (left). Survives the line through the code that
    opens the 8's top hole (8743 was read 6743 by OCR; the hole test missed it). Measured on the examples:
    6 = 0.0-0.57, 8 = 0.38-0.88 (so only the clear ends decide, and only when OCR and examples disagree)."""
    ys, xs = np.nonzero(digit > 127)
    if len(xs) == 0:
        return 0.0
    d = (digit[ys.min():ys.max() + 1, xs.min():xs.max() + 1] > 127).astype(np.int8)
    H, W = d.shape
    rows = d[int(0.12 * H):max(int(0.12 * H) + 1, int(0.42 * H))]
    both = 0
    for r in rows:
        edges = np.diff(np.concatenate([[0], r, [0]]))
        starts, ends = np.nonzero(edges == 1)[0], np.nonzero(edges == -1)[0]
        if len(starts) >= 2 and starts[0] <= 0.35 * W and ends[-1] >= 0.7 * W:
            both += 1
    return both / len(rows)


SIX_EIGHT = (0.35, 0.60)     # at most / at least: surely 6 / surely 8 (all known 6s <= 0.57, 8s down to 0.38)


def six_or_eight(digit):
    """"6", "8" or "" (not sure) from the digit's shape alone."""
    f = upper_two_sides(digit)
    return "6" if f <= SIX_EIGHT[0] else "8" if f >= SIX_EIGHT[1] else ""


def _examples():
    ex = []
    for base in _digit_dirs():
        for d in range(10):
            folder = base / str(d)
            if not folder.is_dir():
                continue
            for f in folder.glob("*.png"):
                im = cv2.imread(str(f), cv2.IMREAD_GRAYSCALE)
                if im is not None:
                    ex.append((str(d), cv2.resize(im, (DIGIT_SIZE, DIGIT_SIZE))))
    return ex


SHIFT = 3                  # px a digit may sit off-centre (the captcha jiggles digits a little)


def _similar(a, b):
    """Similarity of two digit pictures, best over small shifts of one against the other."""
    big = cv2.copyMakeBorder(a, SHIFT, SHIFT, SHIFT, SHIFT, cv2.BORDER_CONSTANT, value=0).astype(np.float32)
    return float(cv2.matchTemplate(big, b.astype(np.float32), cv2.TM_CCOEFF_NORMED).max())


def match_digit(d, examples):
    """(digit, similarity, sure) of the best example for this digit picture."""
    best = {}
    for label, im in examples:
        s = _similar(d, im)
        if s > best.get(label, -1):
            best[label] = s
    if not best:
        return "", 0.0, False
    order = sorted(best.items(), key=lambda kv: -kv[1])
    lab, s = order[0]
    second = order[1][1] if len(order) > 1 else -1
    return lab, s, s >= MATCH_OK and s - second >= MATCH_GAP


def learn(digits, code, base=None):
    """The game accepted `code`: keep its digit pictures as examples (skips near copies). Returns how many."""
    if not digits or len(digits) != len(code):
        return 0
    base = base or captcha_log.DIR / "angka"
    added = 0
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for i, (d, ch) in enumerate(zip(digits, code)):
        folder = base / ch
        folder.mkdir(parents=True, exist_ok=True)
        have = [cv2.imread(str(f), cv2.IMREAD_GRAYSCALE) for f in folder.glob("*.png")]
        have = [cv2.resize(h, (DIGIT_SIZE, DIGIT_SIZE)) for h in have if h is not None]
        if len(have) >= EXAMPLES_PER_DIGIT or any(_similar(d, h) > 0.97 for h in have):
            continue
        cv2.imwrite(str(folder / f"{stamp}-{uuid.uuid4().hex[:6]}.png"), d)
        added += 1
    return added


def read_code(frame, box):
    """Everything read from the code: {"code" (to type), "how", "detail", "digits" (pictures),
    "guess_tpl" (by digit examples, ? = not sure), "guess_ocr" (Windows OCR)}.

    Both ways always run and are compared digit by digit (one way alone confused 8 with 6):
    - both say the same digit -> that digit
    - they differ on 6 / 8 and the shape is clear (six_or_eight) -> the shape
    - else they differ -> OCR when it read this code 2+ times, else the example
    - OCR read another number of digits -> examples only when every digit is sure, else the OCR reading"""
    masks = _masks(code_area(frame, box))
    digits = segment(masks)
    examples = _examples()
    tpl = [match_digit(d, examples) for d in digits] if examples else []
    # (the old is_eight override, "two holes -> surely 8", is off since 2026-12-07: it took the 9 of 7698 and
    # 6739 for a sure 8; with the 6/8 shape check and the OCR-votes rule below every known code reads right
    # without it, 44/44)
    tpl_txt = " ".join(f"{lab or '?'}({s:.2f}{'' if sure else '?'})" for lab, s, sure in tpl)
    guess_tpl = "".join(lab if sure else (lab or "?") + "?" for lab, _, sure in tpl)
    ocr, votes_txt, votes = read_ocr(masks, len(digits) or CODE_LEN)
    if tpl and votes:
        # among the OCR readings with the right length, the one that fits the digit examples best (OCR alone
        # chose "2355" over "2385" at 2 votes each, and "0000" x3 over "3289")
        fits = [t for t in votes if len(t) == len(tpl)]
        if fits:
            def fit(t):
                return votes[t] + sum(2 * s for (lab, s, _), o in zip(tpl, t) if lab == o)
            ocr = max(fits, key=fit)
    detail = (f"contoh: {tpl_txt}" if tpl else f"dipotong {len(digits)} angka") + f" | OCR: {votes_txt}"
    out = {"digits": digits, "detail": detail, "guess_tpl": guess_tpl or "-", "guess_ocr": ocr or "-"}
    if tpl and ocr and len(ocr) == len(tpl):
        # where they differ: the 6/8 shape when it is clear, else OCR when it read this code 2+ times, else the
        # examples. "Very sure" examples used to win: they read 9 as 8 (7698 -> 7688, 6739 -> 6738) against an
        # OCR that had it right 6x / 2x; and OCR seen once lost: 6789 (x1) for 8789. 44/44 on all known codes.
        ocr_votes = votes.get(ocr, 0)
        code, used_tpl = "", 0
        for (lab, s, sure), o, pic in zip(tpl, ocr, digits):
            if {lab, o} == {"6", "8"} and six_or_eight(pic):
                code += six_or_eight(pic)                 # the two ways disagree on 6 / 8: the shape decides
                used_tpl += code[-1] != o
            elif lab == o:
                code += lab
            elif ocr_votes >= 2:
                code += o                                 # OCR read this code at least twice: OCR
            else:
                code += lab                               # OCR saw it only once: the digit examples
                used_tpl += 1
        agree = sum(lab == o for (lab, _, _), o in zip(tpl, ocr))
        how = ("contoh = OCR" if agree == len(ocr) else
               f"contoh + OCR ({agree}/{len(ocr)} sama)")
        return {**out, "code": code, "how": how}
    # examples alone only when the cut gave the right number of digits: "2287" cut into 3 pieces gave a
    # very sure "227" while OCR had read 2287
    if tpl and len(tpl) == CODE_LEN and all(sure for _, _, sure in tpl) and len(ocr) != CODE_LEN:
        return {**out, "code": "".join(lab for lab, _, _ in tpl), "how": "contoh angka"}
    if ocr:
        return {**out, "code": ocr, "how": "OCR" if len(digits) == len(ocr) else
                f"OCR (dipotong {len(digits)} angka)"}
    if tpl and all(sure for _, _, sure in tpl):
        return {**out, "code": "".join(lab for lab, _, _ in tpl), "how": "contoh angka"}
    return {**out, "code": "", "how": "OCR"}


def read_input(frame, box):
    """Digits in the input box under the code (what the player / the bot typed), read by OCR: the box has a
    plain white font, which reads well. The typing cursor (thin line at the end) is removed first."""
    from . import textread
    cx, cy = input_box(box, ok_button(frame, box))
    c = frame[max(0, cy - 9):cy + 9, max(0, cx - 55):cx + 55]
    if c.size == 0:
        return ""
    white = (c.min(axis=2) > 150).astype(np.uint8) * 255
    n, lab, st, _ = cv2.connectedComponentsWithStats(white, connectivity=8)
    comps = sorted([list(st[i]) + [i] for i in range(1, n) if st[i][4] >= 3], key=lambda s: s[0])
    if not comps:
        return ""
    last = comps[-1]
    if last[2] <= 2 and last[3] >= 0.6 * max(s[3] for s in comps):
        white[lab == last[5]] = 0                     # the typing cursor
    img = cv2.cvtColor(255 - white, cv2.COLOR_GRAY2BGR)
    votes = {}
    for s in (2, 3, 4):
        big = cv2.copyMakeBorder(cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC), 20, 20, 20, 20,
                                 cv2.BORDER_CONSTANT, value=(255, 255, 255))
        t = re.sub(r"[^0-9]", "", "".join(textread.ocr_lines(big)).translate(_FIX))
        if t:
            votes[t] = votes.get(t, 0) + 1
    if not votes:
        return ""
    best = max(votes, key=votes.get)
    return best if votes[best] >= 2 else ""


# ---------- answering ----------
class Solver:
    """One captcha window = one "round": the bot tries up to max_tries answers. After that (or when the player
    types the code himself) it waits, and watches the input box: when the window closes after a code the bot
    did NOT type, that code was the right one -> its digits become examples (learning from the player's answer,
    so the same digits are read right next time)."""

    def __init__(self, bot):
        self.bot = bot
        self.next_check = 0.0
        self.tries = 0
        self.warned_at = 0.0
        self.slot = 1                   # set by the worker: window number and game account (for the record)
        self.account = None
        self.open = False               # captcha window on screen (the bot leaves the keyboard alone then)
        self.seen = 0                   # captcha windows found so far (the app watches this number)
        self._char_name = ""
        self._round = None              # current window: {"shot", "box", "r" (reading), "typed" (bot), "seen"}
        self.configure(bot.cfg)

    def configure(self, cfg):
        self.cfg = {**DEFAULTS, **(cfg.get("captcha") or {})}

    def character(self, frame):
        """ "karakter 2 · ShiroeSyn": character number of the account + name read above the HP bar (once)."""
        if getattr(self.bot, "char_name", ""):
            self._char_name = self.bot.char_name          # agreed on by several readings (window title)
        if not self._char_name:
            reg = (getattr(self.bot, "regions", None) or {}).get("hp_bar")
            if reg:
                from . import textread
                self._char_name = textread.char_name(frame, reg)   # one reading, same way as the title
        num = (self.account or {}).get("character")
        return " · ".join(p for p in (f"karakter {num}" if num else "", self._char_name) if p)

    def _answer_pick(self, frame, box, pick):
        """"Pick the one that matches.": click the button whose symbol is most like the panel's."""
        bot = self.bot
        n = pick["best"] + 1
        cx, cy, _ = pick["options"][pick["best"]]
        odd = pick.get("kind") == "beda"
        r = {"code": f"gambar {n}", "how": "cari yang beda" if odd else "cocokkan gambar", "detail": pick["detail"], "guess_tpl": "",
             "guess_ocr": "", "digits": []}
        self._round.update(shot=frame, box=box, r=r)
        log.info("Captcha pilih gambar (percobaan %d): klik pilihan %d dari %d (%s)", self.tries, n,
                 len(pick["options"]), pick["detail"])
        bot.click(cx, cy, why=f"Captcha: pilih gambar {n}")
        bot._note(f"🖼{n}", "Captcha: pilih gambar yang beda" if odd else "Captcha: pilih gambar yang sama")
        bot._sleep(1.2)
        if find_box(bot.grab()) is None:
            log.info("Captcha pilih gambar selesai (benar).")
            self._record(frame, box, r, "Benar")
            self._round, self.open, self.tries = None, False, 0
        else:
            log.warning("Captcha masih terbuka setelah klik gambar %d (salah pilih?)", n)
            self._record(frame, box, r, "Salah")
        self.next_check = time.time() + 0.5
        return True

    def _record(self, frame, box, r, result, code=None, how=None, seen=""):
        x, y, w, h = box
        # wide enough for the option buttons of the "pick the matching symbol" window
        win = frame[max(0, y - 45):y + 3 * h, max(0, x - 60):x + w + 60].copy()
        pic = captcha_log.record(win, slot=self.slot, account=(self.account or {}).get("username"),
                           character=self.character(frame), code=r["code"] if code is None else code,
                           method=how or r["how"], result=result, attempt=self.tries, detail=r["detail"],
                           guess_tpl=r["guess_tpl"], guess_ocr=r["guess_ocr"], seen=seen,
                           model={"cocokkan gambar": "pilih gambar", "cari yang beda": "pilih yang beda",
                                  "angka warna lain": "angka warna lain"}.get(
                               r.get("how"), "angka"))
        self._notify(result, r["code"] if code is None else code, pic)

    def _notify_open(self):
        """Windows notification the moment the captcha window is found, BEFORE the bot answers it (sent from
        here, not from the app's screen refresh, which only noticed it after the answer)."""
        if not self.cfg.get("notify", True):
            return
        from . import notify
        where = notify.who(self.slot, self.account, getattr(self.bot, "char_name", "") or "")
        notify.toast("Captcha muncul!", f"{where} — bot sedang menjawab; cek kalau gagal.")

    def _notify(self, result, code, pic=None):
        """Windows notification with the outcome of each try: right / wrong, and at which try."""
        if not self.cfg.get("notify", True):
            return
        from . import notify
        most = int(self.cfg.get("max_tries", 3))
        name = getattr(self.bot, "char_name", "") or ""
        where = notify.who(self.slot, self.account, name)
        n = f"percobaan {self.tries}/{most}"
        if result.startswith("Benar"):
            title = "✅ Captcha benar" + (" (diisi manual)" if "manual" in result else f" — {n}")
            notify.toast(title, f"{where}\nJawaban: {code}. Bot lanjut berburu.", quiet=True, image=pic)
            return
        title = {"Salah": "❌ Captcha salah", "Salah ketik": "❌ Captcha salah ketik",
                 "Tidak terbaca": "⚠ Captcha tidak terbaca",
                 "Dialog hilang (belum diisi)": "⚠ Captcha hilang sebelum diisi"}.get(result, f"Captcha: {result}")
        what = {"Salah": f"Jawaban {code} ditolak game.", "Salah ketik": f"Kode {code} tidak masuk utuh ke kotak.",
                "Tidak terbaca": "Kodenya tidak bisa dibaca.",
                "Dialog hilang (belum diisi)": "Jendela captcha hilang saat dibaca."}.get(result, "")
        nxt = ("Bot mencoba lagi." if self.tries < most else
               "Percobaan habis — ISI CAPTCHA MANUAL sekarang (bot menunggu).")
        notify.toast(f"{title} — {n}", f"{where}\n{what} {nxt}".strip(), image=pic)

    def _fill(self, box, ok, code, rounds=3):
        """Clear the input box and type the code one key at a time, then read the box back: the game sometimes
        drops keys typed fast (a box left with "36" for 3689), so retype until the box shows the code.
        Returns (what the box shows, picture after typing); "" when the box could not be read."""
        bot = self.bot
        seen, shot = "", None
        for n in range(rounds):
            bot.click(*input_box(box, ok), why="Klik kotak isian captcha")
            time.sleep(0.3)
            bot.io.press("end")
            for _ in range(8):
                bot.io.press("backspace")
                time.sleep(0.04)
            for ch in code:
                bot.io.press(ch)
                time.sleep(0.15)
            time.sleep(0.35)
            shot = bot.grab()
            seen = read_input(shot, box)
            if seen == code or not seen:        # right, or the box can't be read: don't retype blindly
                break
            log.warning("Captcha: kotak isian berisi %r, bukan %s -> hapus & ketik ulang (%d/%d)",
                        seen, code, n + 1, rounds)
        return seen, shot

    def _closed(self):
        """The window went away. Typed by the player (not one of the bot's codes) -> learn from it."""
        rd, self._round = self._round, None
        tries, self.tries = self.tries, 0
        if not rd or not rd.get("seen"):
            return
        code = rd["seen"]
        if code in rd["typed"]:
            return                              # the bot's own answer (already recorded)
        r = rd["r"]
        n = learn(r["digits"], code) if len(code) == len(r["digits"]) else 0
        log.info("Captcha diisi manual: %s -> diterima game.%s", code,
                 f" {n} contoh angka dipelajari dari jawaban ini." if n else "")
        self.tries = tries + 1                  # the player's answer = the try after the bot's
        self._record(rd["shot"], rd["box"], r, "Benar (diisi manual)", code=code, how="manual (dipelajari)")
        self.tries = 0

    def _watch_input(self, frame, box, now):
        """While the window is open and the bot isn't typing: remember what is in the input box."""
        if self._round is None or now < self._round.get("read_at", 0):
            return
        self._round["read_at"] = now + 1.0
        code_now = cv2.cvtColor(code_area(frame, box), cv2.COLOR_BGR2GRAY).astype(np.float32)
        before = self._round.get("code_pic")
        if self._round.get("r") is None or before is None or before.shape != code_now.shape or                 float(np.abs(before - code_now).mean()) > 12:
            self._round.update(shot=frame, box=box, r=read_code(frame, box), code_pic=code_now)
        t = read_input(frame, box)
        if t and len(t) >= 3:
            self._round["seen"] = t

    def _diag_miss(self, frame, now):
        """The game routes the keyboard into its hidden text box (typing_active), yet no captcha window was
        recognised. Either the player is really chatting, OR a captcha window is open but its title does not
        match the template (window resized -> blurred frame, or a new window style). Save the frame AS THE BOT
        SEES IT (project root, kalib-captcha-miss.png) and log it, so detection can be fixed from a real picture.
        Throttled to once per 15 s; never raises."""
        try:
            check = getattr(self.bot.io, "typing_active", None)
            if not check or not check():
                return
            if now - getattr(self, "_miss_at", 0.0) < 15:
                return
            self._miss_at = now
            from . import diag
            p = diag.path("kalib-captcha-miss.png")
            if frame is not None and frame.size:
                diag.save("kalib-captcha-miss.png", frame)
            log.warning("Kotak teks game aktif tapi jendela captcha TIDAK dikenali (judul 'Verify Captcha' tidak "
                        "cocok dengan template). Jika ini captcha, kirim gambar: %s", p)
        except Exception:
            pass

    def check(self, frame):
        """Answer the captcha window if it is open. True when the tick is used up (the bot does nothing else
        while the window is open: hunting keys would be typed into the input box)."""
        now = time.time()
        if not self.cfg.get("enabled", True):
            return False
        if now < self.next_check:
            return self.open
        box = find_box(frame)
        if box is None:
            if self.open:
                self._closed()
            self.open = False
            self.next_check = now + CHECK_EVERY
            self._diag_miss(frame, now)        # text box has the keyboard but no captcha found? save a picture
            return False
        if not self.open:
            self.seen += 1                      # the app counts these and brings itself to the front
            self._notify_open()
        self.open = True
        bot = self.bot
        if self._round is None:
            self._round = {"shot": frame, "box": box, "r": None, "typed": [], "seen": ""}
        if self.tries >= int(self.cfg.get("max_tries", 3)):
            if now - self.warned_at > 30:
                self.warned_at = now
                log.error("Captcha gagal dijawab %d kali -> isi manual (bot menunggu; jawaban Anda dipelajari).",
                          self.tries)
                bot._note("⚠", "Captcha: isi manual, bot menunggu")
            bot.doing("Menunggu captcha diisi manual")
            self._watch_input(frame, box, now)
            self.next_check = now + 0.5
            return True

        self.tries += 1
        bot.doing("Jawab captcha")
        want = read_instruction(frame, box)       # perintah captcha dibaca (OCR): 'cocok'/'beda'/'nyala'/'warna'/''
        if want:
            log.info("Captcha: perintah terbaca = %r", want)
        # pilih-gambar: perintah menentukan urutan coba; tata-letak tetap jadi cadangan bila OCR kosong
        if want in ("beda", "nyala"):
            pick = read_odd(frame, box) or read_pick(frame, box)
        elif want == "cocok":
            pick = read_pick(frame, box) or read_odd(frame, box)
        elif want == "warna":
            pick = None                            # perintah angka: jangan pilih gambar
        else:
            pick = read_pick(frame, box) or read_odd(frame, box)
        if pick:
            pick["detail"] = ("perintah %r | " % want if want else "") + pick["detail"]
            return self._answer_pick(frame, box, pick)
        r = read_colour_digit(frame, box) or read_code(frame, box)   # "digit in another colour" first
        if want:
            r["detail"] = "perintah %r | %s" % (want, r["detail"])
        self._round.update(shot=frame, box=box, r=r,
                           code_pic=cv2.cvtColor(code_area(frame, box), cv2.COLOR_BGR2GRAY).astype(np.float32))
        code, how = r["code"], r["how"]
        log.info("Captcha percobaan %d: tebakan contoh angka %s, tebakan OCR %s (%s)", self.tries,
                 r["guess_tpl"], r["guess_ocr"], r["detail"])
        if not code:
            log.warning("Captcha: kodenya tidak terbaca -> coba lagi (lihat captcha-log/captcha.xlsx)")
            self._record(frame, box, r, "Tidak terbaca")
            self.next_check = time.time() + RETRY_AFTER
            return True

        # the window may have moved / gone while reading: look again on a fresh picture
        shot = frame
        frame = bot.grab()
        box2 = find_box(frame)
        if box2 is None:
            self._record(shot, box, r, "Dialog hilang (belum diisi)")
            return True
        ok = ok_button(frame, box2)
        log.info("Captcha terbaca: %s (%s, percobaan %d) -> isi & OK", code, how, self.tries)
        seen, typed_shot = self._fill(box2, ok, code)
        self._round["typed"].append(code)
        bot._note(code, "Ketik kode captcha")
        bot.click(*ok, why="OK captcha")
        bot._sleep(1.2)
        if find_box(bot.grab()) is None:
            n = learn(r["digits"], code)
            log.info("Captcha selesai (benar).%s", f" {n} contoh angka baru dipelajari." if n else "")
            self._record(typed_shot, box2, r, "Benar", seen=seen)
            self._round = None
            self.open = False
            self.tries = 0
        else:
            bad_typing = bool(seen) and seen != code
            log.warning("Captcha masih terbuka setelah OK (%s)", f"kotak berisi {seen}, bukan {code}" if bad_typing
                        else f"jawaban {code} salah?")
            self._record(typed_shot, box2, r, "Salah ketik" if bad_typing else "Salah", seen=seen)
        self.next_check = time.time() + 0.3
        return True
