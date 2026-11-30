"""The game's "Verify Captcha" window: find the code, read it with Windows' own OCR, type it, click OK.

The window has a short countdown (about 40 s); without an answer the character is stuck. The window is found
by its title "Verify Captcha" (templates/captcha.png); the code panel is right under the title, the input box and
OK under that. OK is the same button picture the login uses (templates/ok.png), with a fallback by position.
"""
import logging
import re
import time

import cv2
import numpy as np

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


def find_box(frame):
    """(x, y, w, h) of the panel with the code, or None when the captcha window is not open."""
    from . import autologin
    if frame is None or frame.size == 0:
        return None
    try:
        loc = autologin.find(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), "captcha")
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


# ---------- Windows OCR ----------
_FIX = str.maketrans({"O": "0", "o": "0", "D": "0", "Q": "0", "I": "1", "l": "1", "i": "1", "|": "1", "!": "1",
                      "Z": "2", "z": "2", "S": "5", "s": "5", "G": "6", "b": "6", "T": "7", "B": "8",
                      "g": "9", "q": "9"})


def _digit_mask(code_bgr):
    """Black digits on white: only the red / pink fill of the digits. The yellow outline (makes the digits
    touch) and the thin line through them drop out."""
    hsv = cv2.cvtColor(code_bgr, cv2.COLOR_BGR2HSV)
    H, S, V = (hsv[:, :, i].astype(np.int16) for i in range(3))
    red = (((H < 12) | (H > 150)) & (S > 80) & (V > 90)).astype(np.uint8) * 255
    if red.mean() < 255 * 0.03:                 # other colours: everything that isn't the blue background
        red = (~((H > 90) & (H < 130) & (S > 60))).astype(np.uint8) * 255
        red = cv2.morphologyEx(red, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    return 255 - red


def read_ocr(frame, box):
    """Digits read by Windows OCR: several enlargements / thicknesses, the reading seen most wins (a single
    reading sometimes drops a digit; on the game's captcha a wrong 4-digit reading was never seen)."""
    from . import textread
    x, y, w, h = box
    pad = max(2, h // 12)
    mask = _digit_mask(frame[y + pad:y + h - pad, x + pad:x + w - pad])
    votes = {}
    for thick in (0, 1):
        m = cv2.erode(mask, np.ones((2, 2), np.uint8)) if thick else mask     # erode white = thicker digits
        for f in (2.0, 2.5, 3.0):
            v = cv2.GaussianBlur(cv2.resize(m, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC), (3, 3), 0)
            v = cv2.cvtColor(cv2.copyMakeBorder(v, 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=255),
                             cv2.COLOR_GRAY2BGR)
            t = re.sub(r"[^0-9]", "", "".join(textread.ocr_lines(v)).translate(_FIX))
            if t:
                votes[t] = votes.get(t, 0) + 1
    if not votes:
        return ""
    # most votes; on a tie the longer one (a dropped digit makes a shorter reading)
    best = max(votes, key=lambda t: (votes[t], len(t)))
    log.info("Captcha OCR: %s", ", ".join(f"{t}x{n}" for t, n in sorted(votes.items(), key=lambda kv: -kv[1])))
    return best if votes[best] >= 2 else ""


# ---------- answering ----------
class Solver:
    def __init__(self, bot):
        self.bot = bot
        self.next_check = 0.0
        self.tries = 0
        self.warned_at = 0.0
        self.configure(bot.cfg)

    def configure(self, cfg):
        self.cfg = {**DEFAULTS, **(cfg.get("captcha") or {})}

    def check(self, frame):
        """Answer the captcha window if it is open. True when something was done (the tick is used up)."""
        now = time.time()
        if not self.cfg.get("enabled", True) or now < self.next_check:
            return False
        box = find_box(frame)
        if box is None:
            self.tries = 0
            self.next_check = now + CHECK_EVERY
            return False
        bot = self.bot
        if self.tries >= int(self.cfg.get("max_tries", 3)):
            if now - self.warned_at > 30:
                self.warned_at = now
                log.error("Captcha gagal dijawab %d kali -> isi manual.", self.tries)
                bot._note("⚠", "Captcha gagal dijawab, isi manual")
            self.next_check = now + 5
            return False

        self.tries += 1
        bot.doing("Jawab captcha")
        code = read_ocr(frame, box)
        if not code:
            log.warning("Captcha: OCR Windows tidak bisa membaca kodenya -> coba lagi")
            self.next_check = time.time() + RETRY_AFTER
            return True

        # the window may have moved / gone while reading: look again on a fresh picture
        frame = bot.grab()
        box = find_box(frame)
        if box is None:
            return True
        ok = ok_button(frame, box)
        log.info("Captcha terbaca: %s (percobaan %d) -> isi & OK", code, self.tries)
        bot.click(*input_box(box, ok), why="Klik kotak isian captcha")
        time.sleep(0.25)
        bot.io.press("end")
        for _ in range(12):
            bot.io.press("backspace")
        bot.io.type_text(code)
        bot._note(code, "Ketik kode captcha")
        time.sleep(0.25)
        bot.click(*ok, why="OK captcha")
        bot._sleep(1.2)
        if find_box(bot.grab()) is None:
            log.info("Captcha selesai.")
            self.tries = 0
        else:
            log.warning("Captcha masih terbuka setelah OK (jawaban salah?)")
        self.next_check = time.time() + 0.3
        return True
