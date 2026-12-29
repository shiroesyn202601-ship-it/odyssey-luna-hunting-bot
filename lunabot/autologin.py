"""Log in by itself: server -> ID/password -> character -> channel, until the character stands in a map.

Each step looks at the screen, recognises which window of the game is open (small pictures of their titles,
lunabot/templates) and does one thing. Clicks are placed from where that title was found, so they still hit
when the game area has another size.
"""
import logging
import time

import cv2

from .config import BUNDLE

log = logging.getLogger("lunabot")

TPL_DIR = BUNDLE / "lunabot" / "templates"
MATCH = 0.9

# click points, from the top-left corner of each title / button picture (game pixels)
SERVER_ROW = (20, 44, 18)          # x, y of row 1, row height
SERVER_CONNECT = (3, 235)
LOGIN_ID = (23, 49)
LOGIN_PW = (35, 81)
CHANNEL_ROW = (10, 47, 18)
CHANNEL_CONNECT = (13, 238)
CHAR_ROW = (42, 94, 21.7)          # from the "Create Character" button
CHAR_CONNECT = (42, 216)

MAX_TRIES = {"server": 6, "login": 4, "char": 4, "channel": 4, "yes": 6}
WAIT_LOGGING_ON = 20.0             # "Logging on. Please wait." that long -> Cancel and try again
GIVE_UP_AFTER = 180.0              # nothing reached the map in this time -> stop


_tpls = {}
_variants = {}
_matched = {}          # logical name -> (w, h) of the language variant that last matched (for center())


def _tpl(name):
    if name not in _tpls:
        im = cv2.imread(str(TPL_DIR / f"{name}.png"), cv2.IMREAD_GRAYSCALE)
        if im is None:
            raise FileNotFoundError(f"template {name} tidak ada di {TPL_DIR}")
        _tpls[name] = im
    return _tpls[name]


def _tpl_opt(name):
    """Load a template, or None when the file is missing (used for optional language variants)."""
    if name not in _tpls:
        _tpls[name] = cv2.imread(str(TPL_DIR / f"{name}.png"), cv2.IMREAD_GRAYSCALE)
    return _tpls[name]


def _variant_names(name):
    """A screen's base template plus any language variants beside it: 'server' -> ['server', 'server-id', ...]
    (English stays the default; add Indonesian as server-id.png, login-id.png, ...)."""
    if name not in _variants:
        _variants[name] = [name] + sorted(p.stem for p in TPL_DIR.glob(f"{name}-*.png"))
    return _variants[name]


def find(gray, name, area=None):
    """Top-left (x, y) of the picture `name` in the frame (inside area=(x0, y0, x1, y1)), or None. Tries every
    language variant of the template (English + Indonesian) and keeps the best match."""
    x0, y0 = 0, 0
    if area:
        h, w = gray.shape[:2]
        x0, y0 = max(0, area[0]), max(0, area[1])
        x1, y1 = min(w, area[2]), min(h, area[3])
        gray = gray[y0:y1, x0:x1]
    best = None
    for vname in _variant_names(name):
        t = _tpl_opt(vname)
        if t is None or gray.shape[0] < t.shape[0] or gray.shape[1] < t.shape[1]:
            continue
        _, score, _, loc = cv2.minMaxLoc(cv2.matchTemplate(gray, t, cv2.TM_CCOEFF_NORMED))
        if score >= MATCH and (best is None or score > best[0]):
            best = (score, loc[0] + x0, loc[1] + y0, (t.shape[1], t.shape[0]))
    if best:
        _matched[name] = best[3]
        return best[1], best[2]
    return None


def center(name, loc):
    w, h = _matched.get(name) or (lambda t: (t.shape[1], t.shape[0]))(_tpl(name))
    return loc[0] + w // 2, loc[1] + h // 2


class AutoLogin:
    def __init__(self, bot, account, slot=1):
        self.bot = bot
        self.io = bot.io
        self.acc = account
        self.slot = slot
        self.started = time.time()
        self.tries = {k: 0 for k in MAX_TRIES}
        self.next_at = 0.0             # don't act again before this (the game needs a moment to react)
        self.waiting_since = None      # "Logging on" shown since
        self.last_screen = None
        self.channel_at = None         # when the channel was picked (the last step)
        self.clear_since = None        # no login window seen since
        self._dump_at = 0.0            # throttle for saving unrecognised login screens
        self._dumps = 0
        self.warm = None               # jalan pembuka setelah masuk map: {left} langkah tersisa, None = belum mulai
        self.warm_wait = 0.0           # kapan mulai menunggu koordinat terbaca untuk jalan pembuka (batas waktu)
        log.info("Login otomatis (jendela #%d): akun %s, server %d, karakter %d, channel %d.", slot,
                 account["username"], account["server"], account["character"], account["channel"])

    # ----- helpers -----
    def _click(self, x, y, pause=0.35):
        self.io.click(int(x), int(y))
        time.sleep(pause)

    def _type_into(self, x, y, text):
        self._click(x, y, 0.3)
        self.io.press("end")
        for _ in range(32):                       # clear what the box had (remembered ID)
            self.io.press("backspace")
        self.io.type_text(text)
        time.sleep(0.2)

    def _tried(self, what):
        self.tries[what] += 1
        if self.tries[what] > MAX_TRIES[what]:
            raise _Fail({"server": "Tidak bisa masuk server.",
                         "login": "Login gagal berkali-kali. Cek username / password akun di Pengaturan.",
                         "char": f"Karakter nomor {self.acc['character']} tidak bisa dipilih (slot kosong?).",
                         "channel": "Tidak bisa masuk channel.",
                         "yes": "Akun masih tersambung di tempat lain dan tidak bisa diputus."}[what])

    # ----- one step -----
    def step(self):
        """Returns "done" (in a map), "fail" (stopped, see log) or None (still working)."""
        try:
            return self._step()
        except _Fail as e:
            log.warning("Login otomatis berhenti: %s", e)
            return "fail"

    def _step(self):
        now = time.time()
        frame = self.bot.grab()
        g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        h, w = g.shape[:2]
        mid = (w // 4, h // 6, 3 * w // 4, 5 * h // 6)
        screen = (find(g, "notice") or find(g, "channel", mid) or find(g, "char", (w // 2, 0, w, h // 2))
                  or find(g, "login", mid) or find(g, "server", mid))
        if not screen and self.bot.detect_in_game(frame):
            if self._warmup(now, frame):               # jalan pembuka dulu, baru serahkan ke bot berburu
                return None
            log.info("Login otomatis selesai: karakter sudah di map (%.0f detik).", now - self.started)
            return "done"
        # channel picked and no login window of any kind for a while: the character is in the map even if
        # the map check didn't see it (it stays "logging in" forever otherwise, and Start stays locked)
        if screen or not self.channel_at:
            self.clear_since = None
        else:
            self.clear_since = self.clear_since or now
            if now - self.clear_since >= 10:
                if self._warmup(now, frame):           # jalan pembuka dulu, baru serahkan ke bot berburu
                    return None
                log.info("Login otomatis selesai: layar login sudah tidak terlihat (%.0f detik).", now - self.started)
                self.bot._in_game_at = now
                self.bot.stats["in_game"] = True
                return "done"
        if now - self.started > GIVE_UP_AFTER:
            raise _Fail("Terlalu lama, belum juga masuk map.")
        if now < self.next_at:
            return None

        # a notice box is on top of everything else: answer it first
        n = find(g, "notice")
        if n:
            area = (n[0] - 40, n[1], n[0] + 280, n[1] + 330)
            yes, ok, cancel = find(g, "yes", area), find(g, "ok", area), find(g, "cancel", area)
            if yes:
                self._tried("yes")
                log.info("Akun masih tersambung (sesi lama) -> putuskan (Yes).")
                self._click(*center("yes", yes))
                self.next_at = now + 2.0
                return None
            if ok:
                self._click(*center("ok", ok))
                self.next_at = now + 1.5
                return None
            if cancel:                            # "Logging on. Please wait."
                self.waiting_since = self.waiting_since or now
                if now - self.waiting_since > WAIT_LOGGING_ON:
                    log.info("Menunggu server terlalu lama -> batal & coba lagi.")
                    self._click(*center("cancel", cancel))
                    self.waiting_since = None
                    self.next_at = now + 1.5
                return None
            return None
        self.waiting_since = None

        acc = self.acc
        c = find(g, "channel", (w // 4, h // 6, 3 * w // 4, 5 * h // 6))
        if c:
            self._tried("channel")
            x, y, step = CHANNEL_ROW
            self._click(c[0] + x, c[1] + y + step * (acc["channel"] - 1), 0.5)
            self._click(c[0] + CHANNEL_CONNECT[0], c[1] + CHANNEL_CONNECT[1])
            log.info("Pilih channel %d.", acc["channel"])
            self.channel_at = now
            self.next_at = now + 4.0
            return None

        ch = find(g, "char", (w // 2, 0, w, h // 2))
        if ch:
            self._tried("char")
            x, y, step = CHAR_ROW
            self._click(ch[0] + x, ch[1] + y + step * (acc["character"] - 1), 0.8)
            self._click(ch[0] + CHAR_CONNECT[0], ch[1] + CHAR_CONNECT[1])
            log.info("Pilih karakter %d.", acc["character"])
            self.next_at = now + 3.0
            return None

        lg = find(g, "login", (w // 4, h // 6, 3 * w // 4, 5 * h // 6))
        if lg:
            self._tried("login")
            self._type_into(lg[0] + LOGIN_ID[0], lg[1] + LOGIN_ID[1], acc["username"])
            self._type_into(lg[0] + LOGIN_PW[0], lg[1] + LOGIN_PW[1], acc["password"])
            self.io.press("enter")
            log.info("Login sebagai %s.", acc["username"])
            self.next_at = now + 4.0
            return None

        s = find(g, "server", (w // 4, h // 6, 3 * w // 4, 5 * h // 6))
        if s:
            self._tried("server")
            x, y, step = SERVER_ROW
            self._click(s[0] + x, s[1] + y + step * (acc["server"] - 1), 0.5)
            self._click(s[0] + SERVER_CONNECT[0], s[1] + SERVER_CONNECT[1])
            log.info("Pilih server %d.", acc["server"])
            self.next_at = now + 3.0
            return None
        self._debug_dump(frame, now)              # unrecognised screen: save it so new templates can be cut
        return None                               # loading / something else: wait

    def _warmup(self, now, frame):
        """Pertama kali masuk map (bagian dari login otomatis): jalan dulu beberapa langkah dengan klik area
        sekitar (dekat) SEBELUM login otomatis dianggap selesai dan bot mulai berburu. Supaya karakter
        benar-benar bergerak lebih dulu, sekaligus bot belajar arah jalan dari gerakan itu.
        Kembalikan True selama masih jalan pembuka (caller return None), False kalau sudah selesai/dilewati."""
        bot = self.bot
        cfg = bot.cfg.get("warmup") or {}
        steps = int(cfg.get("steps", 4) or 0)
        if not cfg.get("enabled", True) or steps <= 0:
            return False
        if bot.has_target(frame) or bot._under_attack(now):     # sudah ada monster -> langsung berburu saja
            if self.warm is not None:
                log.info("Ada monster saat jalan pembuka -> langsung berburu.")
            return False
        if self.warm is None:
            if bot.coords(frame) is None:           # tunggu koordinat terbaca (benar2 di dalam map), tapi
                self.warm_wait = self.warm_wait or now   # jangan menunggu selamanya -> mulai saja setelah 8 dtk
                if now - self.warm_wait <= 8:
                    return True
            self.warm = {"left": steps}
            log.info("Masuk map: jalan %d langkah dulu (klik area sekitar, dekat) sebelum berburu.", steps)
        reach = int(cfg.get("reach", 170) or 170)
        bot._walk(frame, bot._pick_angle(), reach=reach)
        self.warm["left"] -= 1
        if self.warm["left"] <= 0:
            log.info("Selesai jalan pembuka -> login otomatis selesai, siap berburu.")
            return False
        return True

    def _debug_dump(self, frame, now):
        """Save the raw game picture when no login screen was recognised, so templates (e.g. a new language)
        can be cut from exactly what the bot sees. Throttled and capped; folder: <ROOT>/calib-login/."""
        if self._dumps >= 60 or now < self._dump_at:
            return
        self._dump_at = now + 2.5
        try:
            from . import diag
            diag.save("stuck-%s-%02d.png" % (time.strftime("%H%M%S"), self._dumps), frame, sub="login")
            self._dumps += 1
            if self._dumps == 1:
                log.info("Layar login tak dikenali -> gambar mentah disimpan di %s (kirim ke pembuat bot "
                         "untuk membuat template bahasa baru).", diag.dir_for("login"))
        except Exception as e:
            log.debug("Simpan frame login gagal: %s", e)


class _Fail(Exception):
    pass
