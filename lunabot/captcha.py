"""The game's "Verify Captcha" window: find the code, read it (no AI, no internet), type it, click OK.

The window has a short countdown (about 40 s); without an answer the character is stuck. The window is found
by its title "Verify Captcha" (templates/captcha.png); the code panel is right under the title, the input box and
OK under that. OK is the same button picture the login uses (templates/ok.png), with a fallback by position.

Reading, two ways (no AI):
1. Digit pictures ("template matching", the usual way for a captcha with one fixed font): the code is cut into
   single digits, each compared with example pictures of 0-9. Examples come with the app (templates/angka) and
   are LEARNED: every answer the game accepts adds its digits (captcha-log/angka). The more captchas, the surer.
2. Windows' own OCR, for digits that don't match an example well enough yet.
Every captcha is recorded (captcha_log: Excel with account, character, picture, time, result).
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
    """Centre of the input box: between the code panel and OK."""
    x, y, w, h = box
    return x + w // 2, int((y + h + ok[1] - 0.25 * h) / 2)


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
    - they differ -> the example only when it is very sure (SURE_ALONE), else OCR
    - OCR read another number of digits -> examples only when every digit is sure, else the OCR reading"""
    masks = _masks(code_area(frame, box))
    digits = segment(masks)
    examples = _examples()
    tpl = [match_digit(d, examples) for d in digits] if examples else []
    raw = getattr(segment, "raw", [])
    if tpl and len(raw) == len(tpl):
        tpl = [("8", max(s, SURE_ALONE), True) if is_eight(m) else (lab, s, sure)
               for (lab, s, sure), m in zip(tpl, raw)]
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
        code, used_tpl = "", 0
        for (lab, s, sure), o in zip(tpl, ocr):
            if lab == o or (sure and s >= SURE_ALONE):
                code += lab
                used_tpl += lab != o
            else:
                code += o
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
        self._char_name = ""
        self._round = None              # current window: {"shot", "box", "r" (reading), "typed" (bot), "seen"}
        self.configure(bot.cfg)

    def configure(self, cfg):
        self.cfg = {**DEFAULTS, **(cfg.get("captcha") or {})}

    def character(self, frame):
        """ "karakter 2 · ShiroeSyn": character number of the account + name read above the HP bar (once)."""
        if not self._char_name:
            reg = (getattr(self.bot, "regions", None) or {}).get("hp_bar")
            if reg:
                from . import textread
                x, y, w, h = reg
                c = frame[max(0, y - 19):max(1, y - 2), max(0, x - 4):x + w]
                names = []
                if c.size:
                    for f in (3, 4):
                        big = cv2.copyMakeBorder(cv2.resize(c, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC),
                                                 20, 20, 20, 20, cv2.BORDER_REPLICATE)
                        names += [re.sub(r"[^A-Za-z0-9_]", "", t) for t in textread.ocr_lines(big)]
                self._char_name = max(names, key=len, default="")
        num = (self.account or {}).get("character")
        return " · ".join(p for p in (f"karakter {num}" if num else "", self._char_name) if p)

    def _record(self, frame, box, r, result, code=None, how=None):
        x, y, w, h = box
        win = frame[max(0, y - 45):y + 3 * h, max(0, x - 15):x + w + 15].copy()
        captcha_log.record(win, slot=self.slot, account=(self.account or {}).get("username"),
                           character=self.character(frame), code=r["code"] if code is None else code,
                           method=how or r["how"], result=result, attempt=self.tries, detail=r["detail"],
                           guess_tpl=r["guess_tpl"], guess_ocr=r["guess_ocr"])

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
            return False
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
        r = read_code(frame, box)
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
        bot.click(*input_box(box2, ok), why="Klik kotak isian captcha")
        time.sleep(0.25)
        bot.io.press("end")
        for _ in range(12):
            bot.io.press("backspace")
        bot.io.type_text(code)
        self._round["typed"].append(code)
        bot._note(code, "Ketik kode captcha")
        time.sleep(0.25)
        bot.click(*ok, why="OK captcha")
        bot._sleep(1.2)
        if find_box(bot.grab()) is None:
            n = learn(r["digits"], code)
            log.info("Captcha selesai (benar).%s", f" {n} contoh angka baru dipelajari." if n else "")
            self._record(shot, box, r, "Benar")
            self._round = None
            self.open = False
            self.tries = 0
        else:
            log.warning("Captcha masih terbuka setelah OK (jawaban %s salah?)", code)
            self._record(shot, box, r, "Salah")
        self.next_check = time.time() + 0.3
        return True
