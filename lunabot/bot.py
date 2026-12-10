"""Hunting logic. One call to step() = check HP/MP -> potion -> keep attacking or find a new target."""
import logging
import collections
import copy
import math
import random
import re
import time

import cv2
import numpy as np

from . import avoid, captcha, textread, vision
from .tracker import ExpTracker

log = logging.getLogger("lunabot")

PREVIEW_INTERVAL = 0.12           # seconds between live-preview grabs while the bot waits
MAP_FRAME_INTERVAL = 0.2          # seconds between frame refreshes while the map overlay is being watched
                                  # (5 Hz: enough for the overlay to react; 20 Hz hammered CDP/Chrome -> lag with 2 windows)
BUFF_LEARN_SETTLE = 0.8           # seconds to let a buff's icon appear before learning it (first cast only)

REST_DEFAULTS = {                # (no resting by sitting any more: sitting doesn't regenerate faster in this game)
    "potion_fail_count": 4,     # potion presses without the bar rising -> "potion empty"
    "potion_recheck": 120.0,    # while "empty", still try one potion every N seconds (restocked?)
}

AREA_DEFAULTS = {
    "enabled": True,            # hunt only around the spot where the bot was first started
    "radius": 30,               # farther than this (map coordinates) -> walk back, fight only attackers
    "tolerance": 2,             # "at the spot" when this close (walking by world-map click is exact)
    "max_minutes": 3,           # give up walking back after this long (try again a minute later)
}
DEATH_DEFAULTS = {
    "action": "safe",           # here = resurrect on the spot | safe = safe zone, sit, buff, walk back | stop
    "return_tolerance": 4,      # map units: close enough to the death spot
    "nav_max_minutes": 6.0,     # give up walking back after this long (then hunt where it is)
    "full": 0.98,               # safe zone: wait (standing) until HP and MP are this full
    "wait_max_minutes": 10.0,   # ... but never longer than this
}
BREAK_DEFAULTS = {
    "enabled": True,            # every N minutes of hunting: back to the spot, pause there, then hunt again
    "every_minutes": 30.0,
    "minutes": 2.0,             # how long the pause lasts
}


class _PlayerMouse(Exception):
    """The player moved the mouse over the game while the bot was turning the camera."""


CAMERA_DEFAULTS = {
    "enabled": True,            # now and then: hold the right mouse button and drag = turn the camera
    "every_min": 20.0,          # seconds between two turns: random in [every_min, every_max]
    "every_max": 90.0,
    "drag_min": 0.6,            # how long the button is held while dragging: random in [drag_min, drag_max]
    "drag_max": 3.0,
}
# where the right-button drag starts: empty ground left of the bottom-right buttons, under "WAR ZONE"
# (game pixels from the right / bottom edge: x from W-262 to W-198, y from H-52 to H-32)
CAMERA_FROM = (262, 198, 52, 32)
CAMERA_HOLD = 60.0     # s: the player moved the mouse over the game -> no camera turn until it was still this long


MIN_CLICK = 160        # px: a shorter walking click can land on the character itself (zoomed out) -> no step
HIT_WINDOW = 3.0        # s: HP compared with the highest HP of this long ago ...
HIT_DROP = 0.008        # ... lower by this much (about 1 px of the HP bar) = the character got hit
SAFE_AFTER_HIT = 6.0    # s without a hit before walking back to the spot
CHAT_IDLE = 20.0      # s without the player's key/mouse input -> a chat box left open is no longer "chatting"
LOST_TARGET_HP = 0.5  # target gone while the monster still had this much HP -> lost, not killed
HOME_QUIET = 1.5       # s without any target before walking back to the spot (target bar may flicker)
ROAM_SHARE = 0.6       # no monster: walk to a random point this far (x the area limit) around the spot at most
LOST_GRACE = 8.0       # s after a target was lost with HP left: look for it again (Tab), never walk back
POTION_CONFIRM = 3.5   # after a potion, wait (max) this long for the bar to go up before another one


class HuntingBot:
    def __init__(self, cfg: dict, io):
        self.io = io
        self.stats = {"kills": 0, "potion_hp": 0, "potion_mp": 0, "hp": None, "mp": None, "exp": None,
                      "buffs": 0, "unstuck": 0, "rests": 0, "deaths": 0, "target": False, "started": None}
        self.exp = ExpTracker()
        self.last_frame = None
        self.preview_frame = None       # newest picture for the UI (also refreshed while waiting)
        self._kb_check_at = 0.0
        self._next_action_at = 0.0      # no skill / buff key before this (the gap after the last one)
        self.home = None                # hunting spot {"pos": (x, y), "map": signature}, set on the first start
        self.homing = None              # walking back to it (nav state)
        self.home_block_until = 0.0
        self._home_pending = False
        self._after_kill = False
        self.live_preview = False       # set by the worker; off in tests
        self.map_watch = False          # set by the UI: keep last_frame fresh while the map overlay is on
        self._map_frame_at = 0.0
        self.activity = ""              # what the bot is doing now
        self.actions = collections.deque(maxlen=8)   # (time, key/click, why, count): chat-like list over the game
        self._preview_at = 0.0
        self.map_view = None            # geometry of the open zone map (canvas + player pin) for the overlay, or None
        self._overlay_hold = None       # frozen (home_px, radius_px, cur, k) so the circle stays still when idle
        self._overlay_k = None          # zone-map scale (px per map unit) for the overlay, fit from pin samples
        self._map_tick_at = 0.0
        self._map_diag_at = 0.0
        self.map_k = 1.0                # world-map pixels per map unit; refined once the arrow is seen moving
        self.map_k_learned = False      # True once map_k came from a real move (not the 1.0 guess)
        self._map_walk_diag_at = 0.0    # throttle for the kalib-map-walk.png diagnostic
        self.apply_config(cfg)

    # ---------- config ----------
    def apply_config(self, cfg):
        self.cfg = cfg
        cal = cfg.get("calibration", {}).get(self.io.kind) or {}
        self.regions = copy.deepcopy(cal.get("regions") or {})
        # screen size at calibration time (old calibrations: the browser viewport of that time)
        vp = cal.get("viewport") or (cfg.get("browser", {}).get("viewport") if self.io.kind == "browser" else None)
        self._cal_size = tuple(vp) if vp else None
        self._frame_size = None
        # calibrations made before frames were taken in game pixels (game inside the app): the bars may sit a
        # few pixels away now -> look for them again near the old place on the first frames
        self._relocate = self.io.kind == "browser" and not cal.get("game_px") and bool(self.regions.get("hp_bar"))
        self._relocate_at = 0.0
        self.colors = cal.get("colors") or {}
        self.char = list(cal["character_pos"]) if cal.get("character_pos") else None
        self.focus_pt = cal.get("focus_click")
        self.tcfg = cfg["targeting"]
        # settings are saved on every Start: keep the cooldown / buff timers of keys that are still there,
        # otherwise every resume re-cast all buffs at once (F1 + buff + Tab, over and over) instead of hitting
        old_skill = dict(zip((s["key"] for s in getattr(self, "skills", [])), getattr(self, "skill_ready_at", [])))
        old_skill_cd = {s["key"]: float(s.get("cooldown", 1.0)) for s in getattr(self, "skills", [])}
        old_buff = dict(zip((b["key"] for b in getattr(self, "buffs", [])), getattr(self, "buff_ready_at", [])))
        old_buff_iv = {b["key"]: float(b.get("interval", 300)) for b in getattr(self, "buffs", [])}
        self.skills = [s for s in (cfg.get("skills") or []) if s.get("enabled", True) and s.get("key")]
        self.skill_ready_at = []        # keep each skill's running cooldown, but re-time it to the (maybe changed)
        for s in self.skills:           # cooldown so lowering the number brings a long cooldown forward at once
            ready = old_skill.get(s["key"], 0.0)
            if ready and s["key"] in old_skill_cd:
                ready = ready - old_skill_cd[s["key"]] + float(s.get("cooldown", 1.0))
            self.skill_ready_at.append(ready)
        self.potion_ready_at = {"hp": 0.0, "mp": 0.0}
        self.buffs = [b for b in (cfg.get("buffs") or []) if b.get("enabled", True) and b.get("key")]
        self.buff_ready_at = []         # 0 -> cast once right after start
        for b in self.buffs:
            ready = old_buff.get(b["key"], 0.0)
            if ready:                   # cast before: next cast = last cast + the (maybe changed) interval
                ready = ready - old_buff_iv[b["key"]] + float(b.get("interval", 300))
            self.buff_ready_at.append(ready)
        # "already active?" check: at the first cast after Start, skip a buff whose icon is still showing.
        # Each buff's icon is learned once (the picture that appears when it is cast) and kept per character.
        self._buff_done = [False] * len(self.buffs)     # this buff's first-cast decision made this session?
        self._buff_tpl = self._load_buff_icons()        # key -> learned icon (grayscale), from disk
        self._buff_diag_at = 0.0
        self.blocked_angles = []
        self.rcfg = {**REST_DEFAULTS, **(cfg.get("rest") or {})}
        self.ccfg = {**CAMERA_DEFAULTS, **(cfg.get("camera") or {})}
        self.bcfg = {**BREAK_DEFAULTS, **(cfg.get("break") or {})}
        self.brk = getattr(self, "brk", None)                   # periodic pause: None | {"phase": "home" / "pause"}
        self._break_next = getattr(self, "_break_next", None)
        self._camera_at = getattr(self, "_camera_at", None)     # next camera turn (kept across saves)
        self.camera_hold_until = getattr(self, "camera_hold_until", 0.0)   # player using the mouse (set by the app)
        # potion stock guess: a potion that doesn't raise the bar several times in a row = empty
        self.pot_check = {"hp": None, "mp": None}     # (value when pressed, time) waiting to be judged
        self.pot_last = {}              # kind -> (value, time) of the last potion: wait until the bar shows it
        self.pot_miss = {"hp": 0, "mp": 0}
        self.pot_empty = {"hp": False, "mp": False}
        self.pot_recheck_at = {"hp": 0.0, "mp": 0.0}
        self.rest = None                # resting state (dict) or None while hunting
        self._no_damage = 0             # targets in a row whose HP never went down (skill not coming out?)
        self.rest_block_until = 0.0
        legacy = "stop" if (cfg.get("safety") or {}).get("stop_on_death", True) else "here"
        self.dcfg = {**DEATH_DEFAULTS, "action": legacy, **(cfg.get("death") or {})}
        self.acfg = {**AREA_DEFAULTS, **(cfg.get("hunt_area") or {})}
        self.death = None               # resurrect state (dict) or None
        self.stop_reason = ""           # why the bot stopped by itself (for the notification), "" = not stopped
        self.last_death_at = 0.0        # time of the last death (the notification says "mati" when recent)
        self.coord_anchor = None        # channel drop-down button; map coordinates are next to it
        self.coord_search_at = 0.0
        # (screen offset, map delta) pairs -> learns click direction; kept across saves (same camera)
        self.nav_samples = getattr(self, "nav_samples", [])
        if getattr(self, "captcha", None):
            self.captcha.configure(cfg)
        else:
            self.captcha = captcha.Solver(self)
        self.reset_fight()

    def reset_fight(self):
        self.target_since = None
        self.was_targeting = False
        self.find_failures = 0
        self.zero_hp_since = None
        self.need_focus = True
        self.target_low = None          # lowest monster HP seen on the current target
        self.target_progress_at = None  # last time that HP went down

    @property
    def calibrated(self):
        # the monster HP bar is learned automatically from the first target while hunting, so it is not
        # required up front: the player HP bar (found with the skill list) is enough to start.
        return bool(self.regions.get("hp_bar"))

    # ---------- helpers ----------
    def _sleep(self, base):
        dur = max(0.0, base + random.uniform(0, self.cfg["timing"].get("humanize", 0)))
        if not self.live_preview and not self.map_watch:
            time.sleep(dur)
            return
        end = time.time() + dur
        while True:                      # keep the preview / map overlay fresh while waiting (cast, walk, sit)
            now = time.time()
            if now >= end:
                return
            if self.live_preview and now - self._preview_at >= PREVIEW_INTERVAL:
                self.refresh_preview()
            if self.map_watch and now - self._map_frame_at >= MAP_FRAME_INTERVAL:
                self._refresh_map_frame()
            time.sleep(max(0.0, min(0.05, end - time.time())))

    def refresh_preview(self):
        self._preview_at = time.time()
        try:
            self.preview_frame = self.io.grab_preview()
        except Exception:
            pass

    def _refresh_map_frame(self):
        """Refresh last_frame (the game-size frame the UI reads) while the bot is waiting, so the map overlay
        appears / clears as soon as the map is opened / closed. Without this, during a long wait last_frame only
        changes at the bot loop's own pace, and the circle shows up / disappears seconds late. Combined mode has
        no live preview (the game is shown directly), so this is the only thing keeping last_frame fresh then."""
        self._map_frame_at = time.time()
        try:
            self.last_frame = self.io.grab()
            self.preview_frame = self.last_frame
            self._preview_at = self._map_frame_at
        except Exception:
            pass

    def doing(self, text):
        self.activity = text

    def _note(self, what, why):
        """Remember a key / click for the chat-like list over the game. The same one again right after
        (Tab every tick while looking for monsters) only counts up, so it doesn't push everything out."""
        why = why or self.activity
        last = self.actions[-1] if self.actions else None
        if last and last[1] == what and last[2] == why:
            self.actions[-1] = (time.time(), what, why, last[3] + 1)
        else:
            self.actions.append((time.time(), what, why, 1))

    def press(self, key, why=None):
        if key and self.player_chatting():
            return                      # the player is typing in the game chat: the key would land in the text
        if key:
            self._note(str(key), why)
            self.io.press(key)

    def click(self, x, y, why=None):
        if self.player_chatting():
            return                      # a click on the game picture would take the keyboard from the chat box
        self._note("klik", why)
        self.io.click(x, y)

    def grab(self):
        self.last_frame = self.io.grab()
        self._adapt(self.last_frame)
        if self._relocate:
            self._relocate_bars(self.last_frame)
        self.preview_frame = self.last_frame
        self._preview_at = time.time()
        return self.last_frame

    def _adapt(self, frame):
        """The game area changed size (game inside the app, full screen, panel width): the HP/MP bars stay
        top-left, but the monster HP bar is centred and the character sits in the middle -> shift them."""
        h, w = frame.shape[:2]
        if self._frame_size == (w, h):
            return
        old, self._frame_size = self._frame_size or self._cal_size, (w, h)
        if not old or tuple(old) == (w, h):
            return
        dw = w - old[0]
        tb = self.regions.get("target_bar")
        if tb:
            self.regions["target_bar"] = [tb[0] + dw // 2] + list(tb[1:])
        if self.char:
            self.char = [self.char[0] + dw // 2, int(self.char[1] * h / old[1])]
        self.coord_anchor = None
        log.info("Ukuran layar game %dx%d -> %dx%d: posisi bar HP monster & karakter disesuaikan.",
                 old[0], old[1], w, h)

    _RED = [[[0, 120, 100], [10, 255, 255]], [[170, 120, 100], [180, 255, 255]]]
    _BLUE = [[[95, 120, 100], [130, 255, 255]]]

    def read_char_name(self, frame):
        """Name of the character over the HP bar (Windows OCR, the same way as the map name: textread.char_name).
        Read every 3 s while in a map; after 3 readings the name is the one most readings agree with, where a
        cut-off reading counts for the longer name holding it ("rman" for "Bomberman"), so a part never wins."""
        name = getattr(self, "char_name", "")
        now = time.time()
        if name or now < getattr(self, "_name_at", 0.0) or not self.regions.get("hp_bar") or frame is None:
            return name
        self._name_at = now + 3.0
        read = textread.char_name(frame, self.regions["hp_bar"])
        reads = self.__dict__.setdefault("_name_votes", {})
        if read:
            reads[read] = reads.get(read, 0) + 1
        total = sum(reads.values())
        if total < 3:
            return ""

        def support(cand):
            return sum(n for r, n in reads.items() if r.lower() in cand.lower())
        best = max(reads, key=lambda c: (support(c), len(c)))
        if support(best) >= 2:
            self.char_name = best
            log.info("Nama karakter: %s (dari %d bacaan: %s)", best, total,
                     ", ".join(f"{r} x{n}" for r, n in reads.items()))
            try:                                    # the strip that was read, to check a wrong name by eye
                area = textread.char_name_area(frame, self.regions["hp_bar"])
                from .config import ROOT
                cv2.imwrite(str(ROOT / "nama-karakter-terbaca.png"), area)
            except Exception:
                pass
        elif total >= 12:
            reads.clear()                           # no agreement after many readings: start over
        return getattr(self, "char_name", "")

    def detect_in_game(self, frame) -> bool:
        """Character is in a map (not the login / server / character screens): the channel + coordinates box
        by the minimap, or the HP bar with the MP bar under it at the top left. Kept a few seconds so the
        buttons don't flicker (loading screens, a dialog over the bars)."""
        now = time.time()
        seen = False
        checks = (lambda: vision.find_coord_anchor(frame) is not None, self._bars_pair_seen, self._calibrated_bars_seen)
        for check in checks:            # each one on its own: an error in one must not skip the others
            try:
                if check() if check is checks[0] else check(frame):
                    seen = True
                    break
            except Exception as e:
                if not getattr(self, "_detect_err_logged", False):
                    self._detect_err_logged = True
                    log.warning("Cek 'sudah di map' error (%s): %s", getattr(check, "__name__", "?"), e)
        if seen:
            self._in_game_at = now
            self.read_char_name(frame)
        elif getattr(self, "char_name", "") and now - getattr(self, "_in_game_at", 0.0) > 30:
            self.char_name, self._name_votes = "", {}       # back at the character screen: maybe another one
        self.stats["in_game"] = now - getattr(self, "_in_game_at", 0.0) < 6.0
        return self.stats["in_game"]

    def _bars_pair_seen(self, frame):
        """A red bar with a blue bar right under it at the top left (HP over MP)."""
        h, w = frame.shape[:2]
        area = (0, 0, min(500, w), min(300, h))
        reds = vision.find_bars(frame, self._RED, area, min_w=30, min_aspect=4)
        blues = vision.find_bars(frame, self._BLUE, area, min_w=30, min_aspect=4)
        return any(abs(b[0] - r[0]) < 12 and 4 < b[1] - r[1] < 30 for r in reds for b in blues)

    def _calibrated_bars_seen(self, frame):
        """Calibrated already: the HP and MP bars read something where the calibration put them."""
        if not (self.regions.get("hp_bar") and self.regions.get("mp_bar")):
            return False
        hp, mp = self.read_bars(frame)
        return bool(hp and mp and hp > 0.02 and mp > 0.02)

    def _relocate_bars(self, frame):
        """Old calibration: find the HP bar again close to where it was and move every region by the same
        offset (the whole game picture moved). Tried every 2 s until the HP bar is seen (after login)."""
        now = time.time()
        if now < self._relocate_at:
            return
        self._relocate_at = now + 2.0
        old = self.regions.get("hp_bar")
        ranges = self.colors.get("hp_bar")
        if not old or not ranges:
            self._relocate = False
            return
        h, w = frame.shape[:2]
        bars = vision.find_bars(frame, ranges, (0, 0, min(500, w), min(300, h)), min_w=30, min_aspect=3)
        near = [inset(b) for b in bars if abs(b[0] - old[0]) <= 40 and abs(b[1] - old[1]) <= 40]
        if not near:
            return
        self._relocate = False
        best = min(near, key=lambda b: abs(b[0] - old[0]) + abs(b[1] - old[1]))
        dx, dy = best[0] - old[0], best[1] - old[1]
        if abs(dx) <= 1 and abs(dy) <= 1:
            return
        for name in ("hp_bar", "mp_bar"):
            r = self.regions.get(name)
            if r:
                self.regions[name] = [r[0] + dx, r[1] + dy] + list(r[2:])
        tb = self.regions.get("target_bar")
        if tb:
            self.regions["target_bar"] = [tb[0], tb[1] + dy] + list(tb[2:])
        self.regions.pop("exp_bar", None)       # found again from the moved HP/MP bars
        if self.focus_pt:
            self.focus_pt = [self.focus_pt[0] + dx, self.focus_pt[1] + dy]
        log.info("Posisi bar HP/MP bergeser (%+d, %+d) dari kalibrasi lama -> disesuaikan otomatis. "
                 "Klik Kalibrasi sekali lagi supaya permanen.", dx, dy)

    def read_bars(self, frame):
        hp = mp = None
        if self.regions.get("hp_bar"):
            hp = vision.bar_ratio(frame, self.regions["hp_bar"], self.colors["hp_bar"])
        if self.regions.get("mp_bar"):
            mp = vision.bar_ratio(frame, self.regions["mp_bar"], self.colors["mp_bar"])
        return hp, mp

    def read_exp(self, frame, track=True):
        """EXP bar fill (0..1). The bar is found on the fly, so old calibrations work too.
        track=False only shows the value (idle), without counting it toward EXP/hour."""
        reg = self.regions.get("exp_bar")
        if not reg and self.regions.get("hp_bar") and self.regions.get("mp_bar"):
            reg = vision.find_exp_bar(frame, self.regions["hp_bar"], self.regions["mp_bar"])
            if reg:
                self.regions["exp_bar"] = reg
                log.info("Bar EXP ditemukan di %s", reg)
        if not reg:
            return None
        value = vision.bar_ratio(frame, reg, self.colors.get("exp_bar") or vision.EXP_COLORS)
        if track:
            self.exp.update(value)
        self.stats["exp"] = value
        return value

    def read_vitals_text(self, frame):
        """Throttled OCR of the exact numbers on the HUD: HP/MP "cur / max" printed on their bars, and the
        EXP percentage (more precise than the bar-fill estimate). Fills stats hp_text/mp_text/exp_pct.
        Best-effort: when a value is not readable the old bar-based value stays. Runs ~every 2.5 s."""
        now = time.time()
        if now < getattr(self, "_vitals_text_at", 0.0):
            return
        self._vitals_text_at = now + 2.5
        for key, reg in (("hp", self.regions.get("hp_bar")), ("mp", self.regions.get("mp_bar"))):
            amt = textread.bar_amount(frame, reg)
            if amt:
                self.stats[key + "_text"] = "%s / %s" % (f"{amt[0]:,}".replace(",", "."),
                                                         f"{amt[1]:,}".replace(",", "."))
                self.stats[key + "_amt"] = amt
        hint = self.stats.get("exp")                 # bar-fill estimate; the exact text should be near it
        pct = textread.percent_near(frame, self.regions.get("exp_bar"), hint=hint)
        if pct is None and self.regions.get("mp_bar"):   # fallback: the "47.65%" text sits just under the MP bar
            x, y, w, h = (int(v) for v in self.regions["mp_bar"])
            pct = textread.percent_near(frame, (x, y + h, w, max(10, int(h * 1.6))), hint=hint, up=1.2, side=0.5)
        if pct is not None:
            self.stats["exp_pct"] = pct              # exact EXP %, read from the game's own text
        if now >= getattr(self, "_vitals_diag_at", 0.0):
            self._vitals_diag_at = now + 10.0
            self._save_vitals_diag(frame)

    def _save_vitals_diag(self, frame):
        """Diagnostic: the frame with the HP/MP/EXP regions the OCR reads, to check placement on the real game."""
        try:
            from .config import CAPTCHA_ROOT
            vis = frame.copy()
            for name, color in (("hp_bar", (0, 0, 255)), ("mp_bar", (255, 128, 0)), ("exp_bar", (0, 200, 255))):
                reg = self.regions.get(name)
                if reg:
                    x, y, w, h = (int(v) for v in reg)
                    cv2.rectangle(vis, (x, y), (x + w, y + h), color, 1)
            cv2.imwrite(str(CAPTCHA_ROOT / "kalib-vitals.png"), vis)
        except Exception:
            pass

    def target_hp(self, frame):
        reg = self.regions.get("target_bar")
        return vision.bar_ratio(frame, reg, self.colors["target_bar"]) if reg else 0.0

    def has_target(self, frame) -> bool:
        reg = self.regions.get("target_bar")
        return bool(reg) and vision.bar_ratio(frame, reg, self.colors["target_bar"]) > 0.01

    TARGET_RED = [[[0, 120, 100], [10, 255, 255]], [[170, 120, 100], [180, 255, 255]]]

    def _scan_target_bar(self, frame):
        """Find the monster's HP bar: a red bar in the top-centre third of the screen. Returns
        (region, colors) or None. Does not press anything; the caller selects a target first."""
        h, w = frame.shape[:2]
        bars = vision.find_bars(frame, self.TARGET_RED, (w // 3, 0, w // 3, min(220, h)))
        if not bars:
            return None
        reg = inset(bars[0])
        try:
            cols = vision.derive_hsv_ranges(frame, reg)
        except ValueError:
            cols = self.TARGET_RED
        return reg, cols

    def _learn_target_bar(self, frame) -> bool:
        """Learn where the monster HP bar is from a just-selected target, so calibration need not be done
        next to a monster. Sets the region + colors once and returns True; a no-op once already known."""
        if self.regions.get("target_bar"):
            return True
        found = self._scan_target_bar(frame)
        if not found:
            return False
        self.regions["target_bar"], self.colors["target_bar"] = found
        log.info("Bar HP monster dipelajari otomatis saat berburu: %s", self.regions["target_bar"])
        cb = getattr(self, "on_target_learned", None)
        if cb:
            try:
                cb(self.regions["target_bar"], self.colors["target_bar"])
            except Exception:
                pass
        return True

    def char_pos(self, frame):
        if self.char:
            return self.char
        h, w = frame.shape[:2]
        return w // 2, h // 2

    # ---------- actions ----------
    def handle_potions(self, hp, mp):
        now = time.time()
        for kind, value in (("hp", hp), ("mp", mp)):
            p = (self.cfg.get("potions") or {}).get(kind)
            if not p or not p.get("enabled", True) or not p.get("key") or value is None:
                continue
            self._judge_potion(kind, value, now, p.get("cooldown", 1.5))
            last = self.pot_last.get(kind)
            if last and now - last[1] < POTION_CONFIRM and value <= last[0] + 0.02:
                continue                # the last potion hasn't shown on the bar yet: don't drink a 2nd one
            if value < p["threshold"] and now >= self.potion_ready_at[kind]:
                if self.pot_empty[kind]:
                    if now < self.pot_recheck_at[kind]:
                        continue
                    self.pot_recheck_at[kind] = now + self.rcfg["potion_recheck"]  # try once in a while
                log.info("%s %.0f%% -> minum potion [%s]", kind.upper(), value * 100, p["key"])
                self.press(p["key"], f"Minum potion {kind.upper()} ({value * 100:.0f}%)")
                self.potion_ready_at[kind] = now + p.get("cooldown", 1.5)
                self.pot_check[kind] = (value, now)
                self.pot_last[kind] = (value, now)
                self.stats[f"potion_{kind}"] += 1

    def _judge_potion(self, kind, value, now, wait):
        """After a potion press: did the bar go up? If not several times in a row, the potion ran out."""
        chk = self.pot_check[kind]
        if not chk or now - chk[1] < max(1.0, wait):
            return
        self.pot_check[kind] = None
        if kind == "hp" and getattr(self, "_hit_at", 0.0) >= chk[1] - 0.5:
            return                      # hit meanwhile: the damage can hide the heal, not a sign of no potion
        if kind == "mp" and value > 0.05 and getattr(self, "_skill_at", 0.0) >= chk[1] - 0.5:
            return                      # a skill spent MP meanwhile: it can hide the potion (MP still left)
        if value > chk[0] + 0.02:
            if self.pot_empty[kind]:
                log.info("Potion %s ada lagi.", kind.upper())
            self.pot_miss[kind], self.pot_empty[kind] = 0, False
            return
        self.pot_miss[kind] += 1
        if self.pot_miss[kind] >= self.rcfg["potion_fail_count"] and not self.pot_empty[kind]:
            self.pot_empty[kind] = True
            self.pot_recheck_at[kind] = now + self.rcfg["potion_recheck"]
            log.warning("Potion %s sepertinya habis (%d kali diminum, bar tidak naik).",
                        kind.upper(), self.pot_miss[kind])

    def _wait_action_gap(self):
        """Skills and buffs never overlap: each press waits this gap ("Jeda antar skill/buff") after the
        previous one, so two keys are never sent back to back. Raise the gap if a long-casting skill makes
        the game swallow the next key."""
        wait = self._next_action_at - time.time()
        if wait > 0:
            time.sleep(wait)

    def _action_done(self):
        self._next_action_at = time.time() + float(self.cfg["timing"].get("action_gap", 0.3))

    # ---------- "is this buff still active?" (learn each buff's icon once, skip re-casting it when present) ----------
    BUFF_MATCH_THRESH = 0.72        # template score to call a learned icon "present" in the buff bar
    BUFF_DIFF_THRESH = 22           # per-pixel change (0-255) for the before/after diff that finds a new icon

    @staticmethod
    def _buff_key_file(key):
        return "".join(c if c.isalnum() else "_" for c in str(key)) or "key"

    def _buff_dir(self):
        """Folder for this character's learned buff icons (next to its settings, so it survives rebuilds)."""
        try:
            from pathlib import Path
            from . import config
            return Path(config.current_path()).parent / "buff-icons"
        except Exception:
            return None

    def _load_buff_icons(self):
        tpl = {}
        d = self._buff_dir()
        if not d or not d.is_dir():
            return tpl
        for b in getattr(self, "buffs", []):
            p = d / (self._buff_key_file(b["key"]) + ".png")
            if p.exists():
                im = cv2.imread(str(p))
                if im is not None:
                    tpl[b["key"]] = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        return tpl

    def _buff_bar(self, frame):
        """(x, y, w, h) of the buff-icon grid and one icon's size, from the HP bar: the grid sits just
        right of and a little above the HP/MP bars (8 icons per row, up to 4 rows). None if no HP bar yet."""
        hp = self.regions.get("hp_bar")
        if not hp or frame is None:
            return None
        x, y, w, h = hp
        cell = w / 6.0                              # one icon ~ 1/6 of the HP-bar width (measured on a real frame)
        bx = int(round(x + 1.02 * w)); by = int(round(y - 0.16 * w))
        bw = int(round(8.4 * cell)); bh = int(round(4.3 * cell))
        H, W = frame.shape[:2]
        bx = max(0, bx); by = max(0, by)
        bw = min(bw, W - bx); bh = min(bh, H - by)
        if bw < cell or bh < cell:
            return None
        return (bx, by, bw, bh), cell

    def _buff_region(self, frame):
        """The buff-bar area of the frame (BGR crop) and its geometry, or (None, None)."""
        bar = self._buff_bar(frame)
        if not bar:
            return None, None
        (bx, by, bw, bh), cell = bar
        return frame[by:by + bh, bx:bx + bw].copy(), bar

    def _buff_is_active(self, frame, tpl):
        """A learned icon (tpl) is showing somewhere in the buff bar -> that buff is still active."""
        reg, bar = self._buff_region(frame)
        if reg is None or tpl is None:
            return False
        g = cv2.cvtColor(reg, cv2.COLOR_BGR2GRAY)
        if g.shape[0] < tpl.shape[0] or g.shape[1] < tpl.shape[1]:
            return False
        res = cv2.matchTemplate(g, tpl, cv2.TM_CCOEFF_NORMED)
        return float(res.max()) >= self.BUFF_MATCH_THRESH

    def _learn_buff_icon(self, key, before, bar):
        """A buff was just cast: the icon that appeared is the change between the before/after buff-bar crops.
        Crop a cell-sized picture of it and keep it (in memory + on disk) as this buff's icon."""
        if before is None or bar is None or key in self._buff_tpl:
            return
        after, _ = self._buff_region(self.grab())
        if after is None or after.shape != before.shape:
            return
        c = int(round(bar[1]))
        d = cv2.GaussianBlur(cv2.cvtColor(cv2.absdiff(before, after), cv2.COLOR_BGR2GRAY), (5, 5), 0)
        _, th = cv2.threshold(d, self.BUFF_DIFF_THRESH, 255, cv2.THRESH_BINARY)
        k = max(2, c // 3)
        th = cv2.morphologyEx(th, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))
        n, _, stats, _ = cv2.connectedComponentsWithStats(th)
        best = None
        for idx in range(1, n):
            x, y, ww, hh, area = stats[idx]
            if area < 0.25 * c * c or not (0.5 <= ww / max(1, hh) <= 2.0):
                continue
            s = area - abs(ww - c) - abs(hh - c)
            if best is None or s > best[0]:
                best = (s, x + ww // 2, y + hh // 2)
        if best is None:
            return
        cx, cy = best[1], best[2]
        x0 = max(0, min(after.shape[1] - c, cx - c // 2))
        y0 = max(0, min(after.shape[0] - c, cy - c // 2))
        icon = after[y0:y0 + c, x0:x0 + c].copy()
        self._buff_tpl[key] = cv2.cvtColor(icon, cv2.COLOR_BGR2GRAY)
        d2 = self._buff_dir()
        if d2:
            try:
                d2.mkdir(parents=True, exist_ok=True)
                cv2.imwrite(str(d2 / (self._buff_key_file(key) + ".png")), icon)
            except Exception:
                pass
        log.info("Belajar ikon buff [%s]", key)

    def _save_buff_diag(self, frame, bar):
        """Diagnostic: the whole frame with the buff-bar box drawn on it (throttled), so the region can be
        checked against a real screenshot. Saved to the project root (survives rebuilds), like the others."""
        now = time.time()
        if now < self._buff_diag_at:
            return
        self._buff_diag_at = now + 10.0
        try:
            from .config import CAPTCHA_ROOT
            (bx, by, bw, bh), _ = bar
            vis = frame.copy()
            cv2.rectangle(vis, (bx, by), (bx + bw, by + bh), (0, 0, 255), 2)
            cv2.imwrite(str(CAPTCHA_ROOT / "kalib-buff.png"), vis)
        except Exception:
            pass

    def handle_buffs(self, fighting=False):
        """Cast each buff every `interval` seconds, independent of the attack rotation. When a buff and a
        skill are due at the same moment the buff goes first; several due buffs go one per tick.
        fighting = a monster is targeted: a buff with a pre key (F1 = select yourself) would drop that target
        and Tab afterwards picks the nearest monster, maybe another one -> such buffs wait until it is dead."""
        now = time.time()
        bo = self.cfg.get("buff_options") or {}
        default_target = str(bo.get("pre_key", "F1") or "F1").strip()    # kompat lama
        pre_delay = float(bo.get("pre_delay", 0.1))
        check_active = bool(bo.get("check_active", True))
        if fighting:                    # buffs only before a fight / after a kill, never in the middle of one
            if any(now >= t for t in self.buff_ready_at) and not getattr(self, "_buff_wait_logged", False):
                self._buff_wait_logged = True
                log.info("Buff ditunda: monster yang diserang dibunuh dulu")
            return False
        self._buff_wait_logged = False
        for i, b in enumerate(self.buffs):
            if now >= self.buff_ready_at[i]:
                first = not self._buff_done[i]      # the first time this buff comes up since Start
                self._buff_done[i] = True
                # at the first cast after Start: if the buff's icon is still showing, it is active -> don't recast
                if first and check_active and b["key"] in self._buff_tpl:
                    fr = self.grab()
                    bar = self._buff_bar(fr)
                    if bar:
                        self._save_buff_diag(fr, bar)
                    if self._buff_is_active(fr, self._buff_tpl[b["key"]]):
                        self.buff_ready_at[i] = now + float(b.get("interval", 300))
                        log.info("Buff [%s] masih aktif -> tidak dipasang ulang", b["key"])
                        return True
                # target buff: F1 = diri sendiri, F2..F7 = anggota party ke-1..6 (pilih dulu sebelum buff)
                target_key = str(b.get("target", default_target) or default_target).strip()
                use_pre = bool(b.get("target_on", b.get("pre", True))) and bool(target_key)
                self._wait_action_gap()
                now = time.time()
                learn = first and check_active and b["key"] not in self._buff_tpl
                before = bar_geom = None
                if learn:
                    fr = self.grab()
                    before, bar_geom = self._buff_region(fr)
                    if bar_geom:
                        self._save_buff_diag(fr, bar_geom)
                if use_pre:             # pilih target dulu (F1 = diri sendiri), supaya buff kena ke sasaran itu
                    who = "diri sendiri" if target_key.upper() == "F1" else f"anggota party ({target_key})"
                    self.press(target_key, f"Pilih {who} (untuk buff)")
                    time.sleep(pre_delay)
                iv = float(b.get("interval", 300))
                log.info("Buff [%s]%s (tiap %s)", b["key"], f" target [{target_key}]" if use_pre else "",
                         f"{iv / 60:.0f} menit" if iv >= 60 else f"{iv:.0f} dtk")
                self.press(b["key"], "Buff")
                self._skill_at = time.time()
                self.buff_ready_at[i] = now + float(b.get("interval", 300))
                self.stats["buffs"] += 1
                if learn:               # first cast of a new buff: let its icon appear, then learn it
                    self._sleep(BUFF_LEARN_SETTLE)
                    self._learn_buff_icon(b["key"], before, bar_geom)
                if use_pre:             # the self-select is dropped right after (no extra wait: the buff fires on
                    self.reset_fight()  # the keypress; which monster comes next is up to the hunting rules)
                    if self.has_target(self.grab()):
                        self.press(self.tcfg.get("clear_target_key") or "esc", "Lepas pilihan diri sendiri")
                self._action_done()     # only ONE "Jeda antar skill/buff" gap between buffs, not two
                return True             # one buff per tick, so potions are still checked in between
        return False

    def _engage(self):
        """A monster was just picked (acquire_target): attack it at once, in the same tick. Waiting for the
        next tick first (tick pause + screenshot + all checks again) made a visible gap between Tab and the hit."""
        f = self.last_frame
        if f is None or not self.has_target(f) or self.death or self.rest:
            return
        now = time.time()
        self._target_seen_at = now
        self.target_since = self.target_since or now
        self.stats["target"] = True
        if not self.was_targeting:
            self._fight_line, self._fight_frame = self._target_line(f), f
        self.was_targeting = True
        self._last_thp = self.target_hp(f)
        self.use_skill()

    def use_skill(self):
        """The first ready skill from the top of the list (priority); the others wait their turn."""
        now = time.time()
        for i, s in enumerate(self.skills):
            if now >= self.skill_ready_at[i]:
                self._wait_action_gap()
                self.press(s["key"], "Serang monster (skill)")
                self._skill_at = time.time()
                self.skill_ready_at[i] = time.time() + float(s.get("cooldown", 1.0))
                self._action_done()        # next key waits only the "Jeda antar skill/buff" gap
                return
        self._sleep(0.2)

    # ---------- monsters to avoid (stuck ones, kept per profile in avoid.yaml) ----------
    def _target_line(self, frame):
        """Colour picture of the target's name line (just above the target HP bar).
        Regular monsters: ~13 px above the bar. FIELD BOSS / boss bars: name sits higher,
        so the strip extends up to 35 px above to catch it."""
        reg = self.regions.get("target_bar")
        if not reg or frame is None:
            return None
        x, y, w, h = reg
        # Try the normal narrow strip first; fall back to a taller strip for boss bars
        for top in (17, 35):
            y0 = max(0, y - top)
            strip = frame[y0:max(y0 + 1, y - 4), max(0, x):x + w]
            if strip.size and avoid.is_name_line(strip):
                return strip.copy()
        # Neither strip passed is_name_line; return the standard one for the caller to handle
        y0 = max(0, y - 17)
        strip = frame[y0:max(y0 + 1, y - 4), max(0, x):x + w]
        return strip.copy() if strip.size else None

    def _target_sig(self, frame):
        """(grey picture of the target's name line, target HP) or None."""
        line = self._target_line(frame)
        if line is None:
            return None
        return avoid.grey(line), self.target_hp(frame)

    def _same_name(self, a, b):
        return avoid.same_name(a, b)

    def _read_target_text(self, frame, with_map=True):
        """(level, name, map) as text for the avoid list; "" where it can't be read."""
        try:
            reg = self.regions.get("target_bar")
            lv = name = ""
            if reg:
                x, y, w, h = reg
                lvs, names = [], []
                for top, left, right in ((27, 30, 0), (27, 30, 60), (20, 30, 30), (24, 30, 60), (20, 90, 60)):
                    a, b = textread.target_name(frame[max(0, y - top):max(1, y - 1), max(0, x - left):x + w + right])
                    lvs += [a] if a else []
                    names += [b] if len(b) >= 3 else []
                # the monster-name font reads differently per crop: keep the most frequent reading, then the one
                # that looks most like a proper name (every word capitalised), then the longest
                lv = max(set(lvs), key=lvs.count) if lvs else ""
                name = max(names, key=lambda n: (names.count(n), all(w[:1].isupper() for w in n.split()),
                                                 len(n))) if names else ""
            if not with_map:
                return lv, name, ""
            anchor = self.coord_anchor or vision.find_coord_anchor(frame)
            return lv, name, textread.map_name(frame, anchor)
        except Exception as e:
            log.debug("Baca nama monster gagal: %s", e)
            return "", "", ""

    def avoid_target(self, frame=None, source="auto"):
        """Put the monster that is targeted now on the avoid list. Returns (entry, is_new) or None."""
        frame = frame if frame is not None else self.grab()
        if not self.has_target(frame):
            return None
        line = self._target_line(frame)
        if line is None:
            return None
        lv, name, mp = self._read_target_text(frame)
        return avoid.store.add(line, name=name, level=lv, map_name=mp, source=source)

    def _monster_label(self, frame, line):
        """(level, name) of the targeted monster. Read once per name picture (OCR is slow), then remembered."""
        if line is None:
            return "", ""
        g = avoid.grey(line)
        cache = self.__dict__.setdefault("_name_cache", [])
        for cg, lv, name in cache:
            if avoid.same_name(g, cg):
                return lv, name
        lv, name, _ = self._read_target_text(frame, with_map=False)
        cache.append((g, lv, name))
        del cache[:-40]
        self._save_name_diag(frame, line, lv, name)
        return lv, name

    def _save_name_diag(self, frame, line, lv, name):
        """Save the monster name-line picture + what was read (one file per distinct reading, named after it),
        so misreads can be checked on the real pixels and the OCR tuned. Throttled; only while diagnostics help."""
        now = time.time()
        if line is None or now < getattr(self, "_name_diag_at", 0.0):
            return
        self._name_diag_at = now + 2.0
        try:
            from .config import ROOT
            seen = self.__dict__.setdefault("_name_diag_seen", set())
            safe = re.sub(r"[^A-Za-z0-9]+", "_", name or "kosong")[:24] or "kosong"
            if safe not in seen and len(seen) < 60:
                seen.add(safe)
                big = cv2.resize(line, None, fx=3, fy=3, interpolation=cv2.INTER_NEAREST)
                cv2.imwrite(str(ROOT / ("kalib-nama-%s.png" % safe)), big)
            # a wider strip around the target bar too (the narrow line may clip the name)
            reg = self.regions.get("target_bar")
            if reg and frame is not None:
                x, y, w, h = reg
                wide = frame[max(0, y - 30):max(1, y - 1), max(0, x - 40):x + w + 40]
                if wide.size:
                    cv2.imwrite(str(ROOT / "kalib-nama-monster.png"),
                                cv2.resize(wide, None, fx=3, fy=3, interpolation=cv2.INTER_NEAREST))
            with open(ROOT / "kalib-nama-monster.txt", "a", encoding="utf-8") as f:
                f.write("%s  Lv %s  '%s'\n" % (time.strftime("%H:%M:%S"), lv, name))
        except Exception:
            pass

    def _log_kill(self):
        """ "Berhasil membunuh Lv 20 <name>", counted per monster (avoid.yaml). A kill of a monster on the
        avoid list (put there automatically) takes it off: it was no problem monster."""
        line, frame = getattr(self, "_fight_line", None), getattr(self, "_fight_frame", None)
        self._fight_line = self._fight_frame = None
        lv, name = self._monster_label(frame, line) if frame is not None else ("", "")
        label = _label(lv, name)
        n, removed = avoid.store.record_kill(line, name=name, level=lv) if line is not None else (0, None)
        log.info("Berhasil membunuh %s%s. Total kill: %d", label, f" (ke-{n})" if n else "", self.stats["kills"])
        if removed:
            log.info("%s ada di daftar hindari tapi berhasil dibunuh -> anomali, dihapus dari daftar hindari",
                     _label(removed["level"], removed["name"]) if removed["name"] else label)
            self._note("✔", f"{label} dihapus dari daftar hindari (bisa dibunuh)")

    def _remember_bad_target(self, frame, mp=None):
        """A target got stuck: avoid every monster with that name from now on (saved, also after a restart).
        Not when MP is (almost) empty: then the skill simply didn't come out, the monster itself was fine.
        True when it is on the avoid list now (only then may the bot let go of it)."""
        if mp is not None and mp < 0.10:
            return False
        line = self._target_line(frame)
        kills = avoid.store.kills(line)
        if kills >= avoid.KILLED_OK:
            lv, name = self._monster_label(frame, line)
            label = _label(lv, name)
            log.info("Monster macet: %s, tapi sudah %d kali berhasil dibunuh -> anomali (terhalang sesaat?), "
                     "TIDAK dimasukkan ke daftar hindari", label, kills)
            self._note("ℹ", f"{label} macet sekali, biasanya bisa dibunuh -> tidak dihindari")
            return False
        res = self.avoid_target(frame, "auto")
        if not res:
            return False
        e, new = res
        label = _label(e["level"], e["name"])
        log.info("Monster macet -> %s disimpan di daftar hindari%s (hapus di Pengaturan > Hindari)",
                 label, " (" + e["map"] + ")" if e["map"] else "")
        self._note("⛔", f"Hindari {label}" + (" (disimpan)" if new else ""))
        return True

    def _is_bad_target(self, frame):
        """True when the picked target has the name of a monster on the avoid list."""
        if not avoid.store.snapshot_count():
            return False
        e = avoid.store.find(self._target_line(frame))
        if e is None:
            return False
        seen = self.__dict__.setdefault("_avoid_logged", set())
        if e["id"] not in seen:
            seen.add(e["id"])
            log.info("%s ada di daftar hindari -> tidak diserang, cari monster lain", _label(e["level"], e["name"]))
        tried = self.__dict__.setdefault("_label_tried", set())
        if (not e["map"] or not e["level"] or not e["name"]) and e["id"] not in tried:
            tried.add(e["id"])                  # saved without text (OCR failed then): fill it in now, once
            lv, name, mp = self._read_target_text(frame)
            fill = {k: v for k, v in (("level", lv), ("name", name), ("map", mp)) if v and not e[k]}
            if fill:
                avoid.store.update(e["id"], **fill)
        return True

    def acquire_target(self, frame) -> bool:
        if self.tcfg.get("target_key"):
            self.press(self.tcfg["target_key"], "Cari monster terdekat")
            time.sleep(0.1)                     # the target bar shows almost at once: look early, once more later
            f = self.grab()
            if not self.regions.get("target_bar"):  # first target of the session: learn where its HP bar is
                self._learn_target_bar(f)
            if not self.has_target(f):
                time.sleep(0.15)
                f = self.grab()
                if not self.regions.get("target_bar"):
                    self._learn_target_bar(f)
            if self.has_target(f):
                for _ in range(3):                  # the stuck one again? Tab once more for the next monster
                    if not self._is_bad_target(f):
                        return True
                    self.press(self.tcfg["target_key"], "Monster yang macet tadi -> cari yang lain")
                    time.sleep(0.2)
                    f = self.grab()
                    if not self.has_target(f):
                        break
                else:
                    log.info("Tab terus memilih monster yang macet -> lepas & pindah tempat")
                    self.press(self.tcfg.get("clear_target_key") or "esc", "Lepas monster yang macet")
                    self.find_failures = self.tcfg.get("roam_after_failures", 3)
                    return False
        if self.tcfg.get("mode") in ("color", "both") and self.tcfg.get("monster_colors"):
            cx, cy = self.char_pos(frame)
            hits = vision.find_color_blobs(frame, self.tcfg["monster_colors"],
                                           exclude_regions=self.tcfg.get("exclude_regions") or [],
                                           **self.tcfg.get("monster_blob", {}))
            hits.sort(key=lambda h: math.hypot(h[0] - cx, h[1] - cy))
            for x, y, _ in hits[:3]:
                self.click(x, y, "Pilih monster (warna)")
                self._sleep(0.35)
                if self.has_target(self.grab()):
                    return True
        return False

    def roam(self, frame, reason="Tidak ada monster, jalan-jalan sebentar"):
        """Walk somewhere nearby. Hunting around the spot: to a random point INSIDE the area (world map),
        never just any direction (that walked the character away step by step). Otherwise one ground click;
        with anti-stuck on, check the screen actually moved; if not (wall, fence, cliff), try another direction."""
        now = time.time()
        if self._anchored(now) and self.coords(frame) is not None:
            r = self.acfg["radius"] * ROAM_SHARE
            hx, hy = self.home["pos"]
            cur = self.coords(frame)
            best = None
            for _ in range(12):             # a place inside the area, away from where it stands (new monsters)
                ang, dist = random.uniform(0, 2 * math.pi), random.uniform(r * 0.4, r)
                g = (int(round(hx + dist * math.cos(ang))), int(round(hy + dist * math.sin(ang))))
                far = math.hypot(g[0] - cur[0], g[1] - cur[1])
                if best is None or far > best[0]:
                    best = (far, g)
                if far >= max(10, r * 0.6):
                    break
            goal = best[1]
            self.doing("cari monster di dalam area berburu")
            self._start_homing(now, f"{reason} -> geser ke {goal} (masih di dalam area titik {tuple(self.home['pos'])})",
                               goal=goal, until=3, roam=True, purpose="Geser tempat cari monster")
            return
        smart = self.tcfg.get("anti_stuck", True)
        log.info(reason)
        self.doing("cari monster di tempat lain" if reason.startswith("Tidak ada") else "ganti tempat (target macet)")
        for _ in range(3 if smart else 1):
            moved, frame = self._walk(frame, self._pick_angle())
            if moved is not False:
                return
            self.stats["unstuck"] += 1
            log.info("Karakter tidak bergerak (terhalang?) -> coba arah lain")

    def _walk(self, frame, ang):
        """Click one step in direction `ang`. Returns (moved, new_frame); moved is None when
        anti-stuck is off (not checked). Blocked directions are remembered for _pick_angle()."""
        before = vision.scene_signature(frame)
        start = self.coords(frame) if self.home else None
        off = self._click_dir(frame, ang)
        if not self.tcfg.get("anti_stuck", True):
            return None, frame
        frame = self.grab()
        if start is not None:           # every walk also teaches the click -> map direction (camera may turn)
            end = self.coords(frame)
            if end is not None and abs(end[0] - start[0]) + abs(end[1] - start[1]) >= 1:
                self.nav_samples = (self.nav_samples + [(off, (end[0] - start[0], end[1] - start[1]))])[-10:]
        if vision.scene_diff(before, vision.scene_signature(frame)) >= self.tcfg.get("stuck_scene_diff", 4.0):
            self.blocked_angles = self.blocked_angles[-2:]
            return True, frame
        self.blocked_angles = (self.blocked_angles + [ang])[-4:]
        return False, frame

    def _click_dir(self, frame, ang, r=None):
        """Click r (default roam_radius) away from the character in direction `ang`; returns the screen offset."""
        cx, cy = self.char_pos(frame)
        r = max(r or self.tcfg.get("roam_radius", 250), MIN_CLICK)
        h, w = frame.shape[:2]
        for _ in range(8):              # shorter until the spot is ground, not a window / button of the game
            x = min(max(int(cx + r * math.cos(ang)), 10), w - 10)
            y = min(max(int(cy + r * 0.6 * math.sin(ang)), 10), h - 10)
            if abs(x - cx) < 8:         # straight above / below the character: the game ignores that click
                x = cx + (8 if math.cos(ang) >= 0 else -8)
            if not _ui_zone(x, y, w, h) or r * 0.8 < MIN_CLICK:
                break
            r *= 0.8
        self.click(x, y, "Jalan: " + (self.activity or "pindah tempat"))
        self._sleep(1.5)
        return x - cx, y - cy

    # ---------- after dying in the safe zone: wait until full -> buffs -> walk back ----------
    # (no "rest by sitting": sitting doesn't make HP / MP come back faster in this game)
    def _end_rest(self, msg):
        log.info(msg)
        self.rest = None
        self.reset_fight()

    def _rest_step(self, frame, hp, mp, now):
        """One tick of the recovery after dying: fill (stand and wait until HP & MP are full) -> buff -> nav."""
        rs = self.rest
        if rs["phase"] == "fill":
            self.doing("Tunggu HP & MP penuh (safe zone)")
            if hp is not None and rs.get("hp_ref") is not None and hp < rs["hp_ref"] - 0.05:
                self._end_rest("Diserang saat menunggu HP/MP penuh -> lawan dulu")
                return True
            if hp is not None:
                rs["hp_ref"] = max(rs.get("hp_ref") or 0.0, hp)
            until = rs.get("until", 0.98)
            full = mp is not None and mp >= until and hp is not None and hp >= until
            if full or now - rs["fill_start"] > rs.get("max_minutes", 10.0) * 60:
                log.info("HP %s, MP %s%s -> pasang buff", _pct(hp), _pct(mp), "" if full else " (waktu tunggu habis)")
                rs["phase"] = "buff"
            self._sleep(0.5)
            return True

        if rs["phase"] == "buff":
            # the buffs are gone after dying: cast every one (one per tick) before walking back
            self.doing("Pasang buff setelah bangkit")
            if self.buffs and self.handle_buffs():
                return True
            if rs.get("goto"):
                log.info("HP & MP penuh, buff terpasang -> jalan balik ke %s %s", rs.get("goto_name", "tempat mati"),
                         rs["goto"])
                rs.update(phase="nav", nav_start=now, nav_fail=0, stuck=0)
            else:
                self._end_rest("HP & MP penuh, buff terpasang -> berburu di sini")
            return True

        return self._nav_step(frame, rs, now)

    # ---------- death: resurrect "Here!" or "Safe zone" ----------
    def coords(self, frame):
        """Map coordinates (x, y) from the top-right panel, or None."""
        if self.coord_anchor:
            c = vision.read_coords(frame, self.coord_anchor)
            if c is not None:
                return c
        if time.time() >= self.coord_search_at:
            self.coord_search_at = time.time() + 3
            self.coord_anchor = vision.find_coord_anchor(frame)
            if self.coord_anchor:
                return vision.read_coords(frame, self.coord_anchor)
        return None

    def _start_death(self, frame, now):
        action = self.dcfg["action"]
        spot = self.coords(frame)
        sig = vision.map_signature(frame, self.coord_anchor) if self.coord_anchor else None
        log.warning("Karakter mati di %s -> bangkit %s", spot or "?",
                    "di tempat (Here!)" if action == "here" else "di Safe zone")
        self.stats["deaths"] += 1
        self.last_death_at = now
        self.rest = None
        self.reset_fight()
        self.death = {"phase": "dialog", "since": now, "clicks": 0, "spot": spot, "map": sig}

    def _resurrect_yes(self, frame):
        """Centre of the Yes button of "You will be resurrected after moved to safe place. Yes / No", or None.
        Found by its picture: that dialog also has two equal blue buttons, and the right one there is No."""
        from . import autologin
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape[:2]
        try:
            yes = autologin.find(gray, "yes", (w // 5, h // 5, w * 4 // 5, h * 9 // 10))
        except FileNotFoundError:
            return None
        return autologin.center("yes", yes) if yes is not None else None

    def _death_step(self, frame, hp, now):
        d = self.death
        if d["phase"] in ("dialog", "wait"):
            # both choices ask once more: Safe zone "You will be resurrected after moved to safe place" and Here!
            # "[Warning] If you resurrect at the same location ... experience losses" -> Yes
            yes = self._resurrect_yes(frame)
            if yes is not None and now - d.get("yes_at", 0.0) > 2.5:
                where = "Safe zone" if self.dcfg["action"] == "safe" else "Here!"
                log.info("Konfirmasi bangkit (%s) -> klik Yes", where)
                self.click(int(yes[0]), int(yes[1]), f"Bangkit {where} (Yes)")
                d.update(phase="wait", clicked_at=now, yes_at=now)
                self._sleep(1.0)
                return True
        if d["phase"] == "dialog":
            if now - d.get("safe_at", 0.0) < 3:
                self._sleep(0.5)                # just clicked Here! / Safe zone: its Yes / No comes next
                return True
            btns = vision.find_dialog_buttons(frame)
            if btns:
                here, safe = btns
                pt = here if self.dcfg["action"] == "here" else safe
                log.info("Klik '%s'", "Here!" if pt is here else "Safe zone")
                self.click(int(pt[0]), int(pt[1]), "Bangkit (" + ("Here!" if pt is here else "Safe zone") + ")")
                # stay here: the Yes of the next dialog is clicked above
                d.update(safe_at=now, since=now, clicks=d["clicks"] + 1)
                if d["clicks"] > 4:
                    log.error("Dialog konfirmasi bangkit (Yes) tidak muncul -> bot berhenti.")
                    self.stop_reason = "karakter mati dan tidak bangun lagi (konfirmasi bangkit 'Yes' tidak muncul)"
                    self.death = None
                    return False
            elif hp is not None and hp > 0.02 and now - d["since"] > 2:
                d.update(phase="wait", clicked_at=now)          # already alive (dialog gone)
            elif now - d["since"] > 45:
                log.error("Dialog 'Here! / Safe zone' tidak ketemu -> bot berhenti.")
                self.stop_reason = "karakter mati dan tidak bangun lagi (tombol Here! / Safe zone tidak ketemu)"
                self.death = None
                return False
            self._sleep(0.8)
            return True

        # wait until HP comes back
        if hp is not None and hp > 0.02:
            self._resurrected(frame, hp, now)
            return True
        if now - d["clicked_at"] > (20 if self.dcfg["action"] == "safe" else 10):
            if d["clicks"] >= 3:
                log.error("Gagal bangkit setelah 3 kali klik -> bot berhenti.")
                self.stop_reason = "karakter mati dan tidak bangun lagi (gagal bangkit setelah 3x klik)"
                self.death = None
                return False
            d.update(phase="dialog", since=now)
        self._sleep(0.5)
        return True

    def _resurrected(self, frame, hp, now):
        d, self.death = self.death, None
        self.buff_ready_at = [0.0] * len(self.buffs)           # buffs are gone after dying
        self._buff_done = [False] * len(self.buffs)            # ... so none counts as "still active" now
        self.pot_check = {"hp": None, "mp": None}
        self.reset_fight()
        if self.dcfg["action"] == "here":
            log.info("Bangkit di tempat -> lanjut berburu")
            return
        self._sleep(2.0)                                        # let the safe zone load
        # back to the hunting spot (where the bot was started), else to the place of death
        if self.home:
            goto, sig, name = tuple(self.home["pos"]), self.home["map"], "titik berburu"
        else:
            goto, sig, name = d["spot"], d["map"], "tempat mati"
        self.rest = {"phase": "fill", "fill_start": now,
                     "purpose": "Kembali ke " + ("titik awal" if self.home else "tempat mati") + " (setelah mati)", "hp_ref": hp, "goto": goto, "map": sig, "goto_name": name,
                     "started": now, "until": float(self.dcfg.get("full", 0.98)),
                     "max_minutes": float(self.dcfg.get("wait_max_minutes", 10.0))}
        log.info("Bangkit di Safe zone -> tunggu HP & MP penuh, pasang buff, lalu balik ke %s %s", name, goto or "?")
        if goto is None:
            log.warning("Koordinat tidak pernah terbaca (titik berburu belum tercatat) -> setelah penuh, berburu "
                        "di sekitar Safe zone.")

    def _nav_step(self, frame, rs, now):
        """Walk back to the place of death (rs['goto']) after resting in the safe zone."""
        home = rs.get("goto_name") == "titik berburu"
        self.doing("jalan balik ke " + rs.get("goto_name", "tempat mati"))
        res = self._nav_move(frame, rs, rs["goto"],
                             self.acfg["tolerance"] if home else self.dcfg["return_tolerance"], now)
        if res == "nocoords":
            self._end_rest("Koordinat tidak terbaca -> berburu di sini saja")
        elif res == "othermap":
            log.error("Safe zone ada di map lain -> tidak bisa jalan balik otomatis. Bot berhenti.")
            self.stop_reason = ("karakter mati, bangkit di Safe zone yang ada di map lain -> tidak bisa jalan balik "
                                "ke titik berburu")
            self.rest = None
            return False
        elif res == "arrived":
            self._end_rest(f"Sampai di {rs.get('goto_name', 'tempat mati')} {rs['cur']} -> lanjut berburu")
        elif res == "timeout":
            self._end_rest(f"Belum sampai setelah {self.dcfg['nav_max_minutes']:.0f} menit "
                           f"(sisa jarak {rs['dist']:.0f}) -> berburu di sini")
        return True

    # ---------- walking with the world map (W): the game walks there itself, around walls ----------
    MAP_KEY = "w"
    MAP_NEAR = 6                    # this close = "there": a world-map click can't place the character finer
    MAP_TRIES = 5                   # map clicks without getting closer -> walk with ground clicks instead

    @staticmethod
    def _map_area(frame):
        """Picture of the world map inside the W window (fixed size, centred in the game)."""
        h, w = frame.shape[:2]
        cx, cy = w // 2, h // 2
        return cx - 374, cy - 210, cx + 121, cy + 287

    @staticmethod
    def _map_open(frame):
        """The W window is open: its info panel right of the map picture is dark blue."""
        h, w = frame.shape[:2]
        cx, cy = w // 2, h // 2
        r = frame[max(0, cy - 200):cy + 280, cx + 150:min(w, cx + 375)]
        if r.size == 0:
            return False
        hsv = cv2.cvtColor(r, cv2.COLOR_BGR2HSV)
        if float(((hsv[..., 0] > 95) & (hsv[..., 0] < 125) & (hsv[..., 1] > 100)).mean()) <= 0.6:
            return False
        # dark blue water (swamp, night) looks like that panel too: the window's title bar must be there as well,
        # a long saturated blue line just above the Map / Monster & NPC / Boss tabs
        t = frame[max(0, cy - 272):max(1, cy - 250), max(0, cx - 330):cx + 320]
        if t.size == 0:
            return False
        ht = cv2.cvtColor(t, cv2.COLOR_BGR2HSV)
        line = (ht[..., 0] >= 98) & (ht[..., 0] <= 112) & (ht[..., 1] > 200) & (ht[..., 2] > 140)
        return float(line.mean(axis=1).max()) > 0.7

    def _map_marker(self, frame):
        """Centre of the red arrow (the character) on the open world map, or None. Same robust red-blob find as
        the map overlay's pin: a morphological close joins the arrow's split parts and the colour band is a little
        wider, so the arrow is still found over dark/watery maps (where the old stricter test often missed it and
        the bot then closed the map without clicking)."""
        x0, y0, x1, y1 = self._map_area(frame)
        h, w = frame.shape[:2]
        x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
        if x1 - x0 < 50 or y1 - y0 < 50:
            return None
        red = self._red_mask(frame[y0:y1, x0:x1])
        red = cv2.morphologyEx(red, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        n, _, st, _ = cv2.connectedComponentsWithStats(red, 8)
        best = None
        for i in range(1, n):
            bx, by, bw, bh, area = st[i]
            if not (25 <= area <= 260 and 5 <= bw <= 24 and 6 <= bh <= 28 and 0.4 <= bw / bh <= 1.8):
                continue
            if area < 0.4 * bw * bh:
                continue
            if best is None or area > best[0]:
                best = (area, (x0 + bx + bw / 2, y0 + by + bh / 2))
        return best[1] if best else None

    def _portal_dialog_no(self, frame):
        """Walking over a map exit asks "Are you going to move to ...? Yes / No": answer No (staying in this
        map). Esc can't be used blindly: with nothing open it opens the game menu. True when answered."""
        from . import autologin
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape[:2]
        area = (w // 4, h // 4, w * 3 // 4, h * 3 // 4)
        if autologin.find(gray, "notice", area) is None:
            return False
        yes = autologin.find(gray, "yes", area)
        if yes is None:
            return False
        x, y = autologin.center("yes", yes)
        log.info("Dialog pindah map muncul (lewat pintu keluar) -> pilih No, tetap di map ini")
        self.click(x + 70, y, "Tolak pindah map (No)")
        self._sleep(0.6)
        return True

    def _map_walk(self, cur, goal, st):
        """Open the world map, click the goal on it, close it. The game walks there by itself (also with the
        map closed) and finds the way around houses and walls. True when the click was made."""
        purpose = st.get("purpose", "Jalan")
        if not self._map_open(self.grab()):
            self.press(self.MAP_KEY, f"Buka world map ({purpose})")
            self._sleep(0.9)
        f = self.grab()
        is_open = self._map_open(f)
        mk = self._map_marker(f) if is_open else None
        if mk is None:
            if is_open:                 # map open, but no arrow on it: close it again
                self.press(self.MAP_KEY, f"Tutup world map ({purpose})")
                self._sleep(0.3)
            return False
        now_c = self.coords(f) or cur
        prev = st.get("mk_prev")
        if prev:                        # learn map pixels per map unit from the arrow moving
            dc = math.hypot(now_c[0] - prev[1][0], now_c[1] - prev[1][1])
            dm = math.hypot(mk[0] - prev[0][0], mk[1] - prev[0][1])
            if dc >= 15 and 0.2 < dm / dc < 5:
                self.map_k = dm / dc
                self.map_k_learned = True   # a real move: the scale is trusted from here on
        st["mk_prev"] = (mk, now_c)
        k = self.map_k
        # the exact spot isn't walkable (water, house, crowd)? try a little beside it on the next clicks
        ox, oy = ((0, 0), (0, 0), (4, 0), (-4, 0), (0, 4), (0, -4))[min(st.get("mw_tries", 0), 5)]
        gx, gy = goal[0] + ox, goal[1] + oy
        tx, ty = mk[0] + (gx - now_c[0]) * k, mk[1] - (gy - now_c[1]) * k   # map y grows upward
        # BOOTSTRAP: until the scale is learned, k is only the 1.0 guess. A full-distance click with a wrong
        # guess lands off walkable ground -> the character doesn't move -> the game never drops a destination
        # icon and the scale is never learned: the "buka map, klik tak kena, tutup map" loop the user sees. The
        # DIRECTION to the goal is correct whatever k is (the world map is north-up, no camera rotation), so step
        # only a safe, modest pixel distance toward the goal: right around the arrow the ground is walkable, the
        # character moves, and the next map open learns k from that move. Afterwards clicks go the full distance.
        near = False
        if not self.map_k_learned:
            dpx = math.hypot(tx - mk[0], ty - mk[1])
            cap = 70.0
            if dpx > cap:
                s = cap / dpx
                tx, ty = mk[0] + (tx - mk[0]) * s, mk[1] + (ty - mk[1]) * s
                near = True
        x0, y0, x1, y1 = self._map_area(f)
        cx, cy = min(max(tx, x0 + 4), x1 - 4), min(max(ty, y0 + 4), y1 - 4)
        edge = (cx, cy) != (tx, ty)             # goal beyond the picture: go as far as the edge first
        tx, ty = cx, cy
        self._save_map_walk_diag(f, mk, (tx, ty), goal, near or not self.map_k_learned)
        tag = " (mendekat dulu, skala map belum terukur)" if near else (
            " (tepi map dulu, terlalu jauh)" if edge else "")
        self.click(int(round(tx)), int(round(ty)), "%s: klik map -> %s,%s%s" % (
            purpose, goal[0], goal[1], tag))
        self._sleep(0.4)
        self.press(self.MAP_KEY, f"Tutup world map ({purpose})")
        self._sleep(0.6)
        if self._map_open(self.grab()):         # W not taken yet: W once more (never Esc: that opens the game Menu)
            self._sleep(0.6)
            if self._map_open(self.grab()):
                self.press(self.MAP_KEY, f"Tutup world map ({purpose})")
                self._sleep(0.4)
        return True

    def _nav_move(self, frame, st, goal, tolerance, now, max_minutes=None):
        """Walk toward map coordinates `goal` by clicking it on the world map; waits while the character walks.
        Same results as _click_move ("moving", "arrived", "nocoords", "othermap", "timeout"), which is used
        instead when the world map doesn't work (several clicks without getting closer)."""
        if self._portal_dialog_no(frame):
            return "moving"
        # a map click is not finer than a few units: closer than that it clicked the same point again and again
        # (open map, click, close, ...) while the character didn't move at all
        tolerance = max(tolerance, self.MAP_NEAR)
        if st.get("ground"):
            return self._click_move(frame, st, goal, tolerance, now, max_minutes)
        cur = self.coords(frame)
        if cur is None:
            st["nav_fail"] += 1
            if st["nav_fail"] > 10:
                return "nocoords"
            self._sleep(0.5)
            return "moving"
        st["nav_fail"] = 0
        anchor = self.coord_anchor or vision.find_coord_anchor(frame)
        if st.get("map") is not None and anchor:
            self.coord_anchor = anchor
            sig = vision.map_signature(frame, anchor)
            if sig is not None and float(abs(sig - st["map"]).mean()) > 15:
                # the map-name bar looks different: only "another map" when it stays so (a window being closed,
                # a dialog, ... changed it for a moment, and the spot was switched off while still in the map)
                st["other_since"] = st.get("other_since") or now
                st["other_n"] = st.get("other_n", 0) + 1
                if st["other_n"] >= 6 and now - st["other_since"] >= 3:
                    return "othermap"
                self._sleep(0.4)
                return "moving"
            st["other_since"], st["other_n"] = None, 0
        dist = math.hypot(goal[0] - cur[0], goal[1] - cur[1])
        st["cur"], st["dist"] = cur, dist
        if dist <= tolerance:
            return "arrived"
        if now - st["nav_start"] > (max_minutes or self.dcfg["nav_max_minutes"]) * 60:
            return "timeout"
        if st.get("mw_at"):                     # walking after a map click: wait while it keeps moving
            if cur != st["mw_pos"]:
                st["mw_pos"], st["mw_moved"] = cur, now
            if now - st["mw_moved"] < 1.6 and now - st["mw_at"] < 90:
                self._sleep(0.3)
                return "moving"
        # the game stops a step or two short of a map click: that is "there" (it opened the map a second time
        # for the same point only to walk 1-2 more units)
        if st.get("mw_at") and dist <= max(tolerance, 4):
            return "arrived"
        # (re)click: first time, stopped short (crowd / monster in the way) or not walking at all
        if dist < st.get("mw_best", 1e9) - 1.5:
            st["mw_best"], st["mw_tries"] = dist, 0
        else:
            st["mw_tries"] = st.get("mw_tries", 0) + 1
            if dist <= max(tolerance, 4):
                return "arrived"        # the game stops a step short; another click doesn't get closer
        if st["mw_tries"] >= self.MAP_TRIES:
            log.info("Jalan lewat world map tidak mendekat di %s -> jalan dengan klik di tanah", cur)
            st.update(ground=True, stuck=0)
            return "moving"
        if self._map_walk(cur, goal, st):
            st.update(mw_at=now, mw_pos=cur, mw_moved=now + 1.0)
        else:
            log.info("World map (tombol W) tidak terbuka / panah karakter tidak ketemu")
            st["mw_tries"] += 1
        return "moving"

    def _click_move(self, frame, st, goal, tolerance, now, max_minutes=None):
        """One click toward map coordinates `goal`. st keeps nav_start, nav_fail, stuck, map (signature or
        None). Returns "moving", "arrived", "nocoords", "othermap" or "timeout". The click direction -> map
        direction relation is learned from the moves themselves (least squares), so camera angle doesn't
        matter."""
        cur = self.coords(frame)
        if cur is None:
            st["nav_fail"] += 1
            if st["nav_fail"] > 10:
                return "nocoords"
            self._sleep(0.5)
            return "moving"
        st["nav_fail"] = 0
        anchor = self.coord_anchor or vision.find_coord_anchor(frame)   # reset when the game area resizes
        if st.get("map") is not None and anchor:
            self.coord_anchor = anchor
            sig = vision.map_signature(frame, anchor)
            if sig is not None and float(abs(sig - st["map"]).mean()) > 15:
                st["other_since"] = st.get("other_since") or now       # only when it stays different (see
                st["other_n"] = st.get("other_n", 0) + 1                # _nav_move)
                if st["other_n"] >= 6 and now - st["other_since"] >= 3:
                    return "othermap"
                self._sleep(0.4)
                return "moving"
            st["other_since"], st["other_n"] = None, 0
        dx, dy = goal[0] - cur[0], goal[1] - cur[1]
        dist = math.hypot(dx, dy)
        st["cur"], st["dist"] = cur, dist
        if dist <= tolerance:
            return "arrived"
        if now - st["nav_start"] > (max_minutes or self.dcfg["nav_max_minutes"]) * 60:
            return "timeout"

        ang = self._nav_angle(dx, dy)
        if st["stuck"]:                                         # blocked: swing around the obstacle
            k = (st["stuck"] + 1) // 2
            ang += (1 if st["stuck"] % 2 else -1) * min(k, 3) * math.pi / 4
        # a near goal (next point of the way back) gets a short click: a long one may land on a rock / wall
        # beyond it, where the character doesn't walk
        reach = None if st["stuck"] else self._nav_reach(dx, dy)
        off = self._click_dir(frame, ang, reach)
        new = self.coords(self.grab())
        if new is None:
            return "moving"
        moved = (new[0] - cur[0], new[1] - cur[1])
        if abs(moved[0]) + abs(moved[1]) >= 1:
            if self._nav_disagrees(off, moved):
                log.info("Arah jalan tidak sesuai perkiraan (kamera diputar?) -> pelajari arah lagi")
                self.nav_samples = []
            self.nav_samples = (self.nav_samples + [(off, moved)])[-10:]
            if math.hypot(goal[0] - new[0], goal[1] - new[1]) < dist - 0.5:
                st["stuck"] = st["away"] = 0
            else:                       # walked, but not closer (wrong direction / sliding along a wall)
                st["away"] = st.get("away", 0) + 1
                st["stuck"] += 1
                if st["away"] == 2:
                    log.info("Jalan tapi tidak makin dekat di %s -> coba arah lain", new)
        else:
            st["stuck"] += 1
            if st["stuck"] in (1, 4):
                log.info("Tidak bergerak di %s -> coba memutar", cur)
            if st["stuck"] == 2 and self._map_open(frame):   # the world map takes the clicks: close it (no Esc:
                self.press(self.MAP_KEY, "Tutup world map yang menghalangi klik")   # that opens the Menu)
                self._sleep(0.3)
        return "moving"

    # ---------- hunt area: stay around the spot where the bot was started ----------
    def mark_home(self, frame=None, force=False):
        """Remember where the character stands as the hunting spot (first start, or on request)."""
        if self.home and not force:
            return True
        frame = frame if frame is not None else self.grab()
        cur = self.coords(frame)
        if cur is None:
            self._home_pending = True           # try again on the next frames (coordinates not read yet)
            return False
        self._home_pending = False
        sig = vision.map_signature(frame, self.coord_anchor) if self.coord_anchor else None
        self.home = {"pos": cur, "map": sig}
        self.homing = None
        self.trail = [cur]
        self.stats["home"] = cur
        log.info("Titik berburu dicatat di %s: setelah monster habis, karakter balik ke sini.", cur)
        return True

    TRAIL_STEP = 3          # map units between remembered points of the way the character walked
    TRAIL_REACH = 8         # walk back to the earliest remembered point at most this far (straight line)

    def _track(self, frame, now):
        """Remember the way from the hunting spot to where the character is (no loops): walking back along it
        never runs into a cliff or a wall the way a straight line does."""
        if not self.home or now < getattr(self, "_track_at", 0.0):
            return
        self._track_at = now + 0.5
        cur = self.coords(frame)
        if cur is None:
            return
        trail = getattr(self, "trail", None) or [tuple(self.home["pos"])]
        for i, p in enumerate(trail):            # back at a place it walked before: cut the loop off
            if math.hypot(cur[0] - p[0], cur[1] - p[1]) < self.TRAIL_STEP:
                self.trail = trail[:i + 1]
                return
        trail.append(tuple(cur))
        self.trail = trail[-600:]

    def _waypoint(self, cur):
        """The next point on the way back: the earliest remembered point (closest to the spot along the way)
        that is still a short straight walk away."""
        trail = getattr(self, "trail", None) or []
        for i, p in enumerate(trail):
            d = math.hypot(cur[0] - p[0], cur[1] - p[1])
            if d <= self.TRAIL_REACH:
                # standing on it already: the point before it (one step closer to the spot), however far
                return trail[i - 1] if d <= 3 and i > 0 else p
        return tuple(self.home["pos"])

    def _home_dist(self, frame):
        """Distance (map units) from the hunting spot, or None (no spot / coordinates not readable). Read at most
        every 0.4 s (the coordinate reading is not free)."""
        if not self.home:
            return None
        now = time.time()
        cache = getattr(self, "_dist_cache", None)
        if cache and now - cache[0] < 0.4:
            return cache[1]
        cur = self.coords(frame)
        d = None if cur is None else math.hypot(cur[0] - self.home["pos"][0], cur[1] - self.home["pos"][1])
        self._dist_cache = (now, d)
        return d

    def _anchored(self, now):
        """Hunting tied to the spot where the bot was started ("Berburu di sekitar titik awal saja")."""
        return bool(self.home and self.acfg.get("enabled", True)) and now >= self.home_block_until

    def _start_homing(self, now, why, goal=None, until=None, roam=False, purpose=None):
        """Walk (world map) to the hunting spot, or to `goal` (a random point inside the area when roaming).
        purpose: what the walk is for, shown with every map key / click (overlay + log)."""
        log.info(why)
        self._dist_cache = None
        self.homing = {"nav_start": now, "nav_fail": 0, "stuck": 0, "map": self.home["map"],
                       "until": self.acfg["tolerance"] if until is None else until, "leash": not roam,
                       "goal": goal, "roam": roam,
                       "purpose": purpose or ("Geser tempat cari monster" if roam else "Kembali ke titik awal")}

    def on_resume(self):
        """Start after a pause: no walk / wait left over from before, and when the player moved the character
        somewhere else during the pause, that new place becomes the hunting spot (the old one could be far
        away -> it walked there for minutes, passing monsters)."""
        self.homing = None
        self.home_block_until = 0.0
        self._after_kill = False
        self.brk = None                 # the periodic pause counts from (re)start
        self._break_next = None
        if not self.home:
            return
        frame = self.grab()
        cur = self.coords(frame)
        if cur is None:
            return
        dist = math.hypot(cur[0] - self.home["pos"][0], cur[1] - self.home["pos"][1])
        if dist > self.acfg["radius"]:
            log.info("Karakter sekarang %.0f dari titik berburu lama %s -> titik baru di sini.",
                     dist, self.home["pos"])
            self.mark_home(frame, force=True)

    def _home_check(self, frame, now, after_kill):
        """No monster targeted: walk back to the hunting spot when the character is away from it.
        Returns True while walking (one click per tick)."""
        if not self.acfg.get("enabled", True):
            return False
        if self._home_pending and not self.home:
            self.mark_home(frame)
        if not self.home:
            return False
        if self.homing is None:
            if now < self.home_block_until:
                return False
            cur = self.coords(frame)
            if cur is None:
                return False
            dist = math.hypot(cur[0] - self.home["pos"][0], cur[1] - self.home["pos"][1])
            tol, radius = max(self.acfg["tolerance"], self.MAP_NEAR), self.acfg["radius"]
            if dist > radius:
                log.info("Terlalu jauh dari titik berburu (jarak %.0f) -> balik ke %s", dist, self.home["pos"])
                until, leash = tol, True
            elif after_kill and dist > tol:
                log.info("Tidak ada monster lagi -> balik ke titik berburu %s (jarak %.0f)", self.home["pos"], dist)
                until, leash = tol, False
            else:
                return False
            self.homing = {"nav_start": now, "nav_fail": 0, "stuck": 0, "map": self.home["map"],
                           "until": until, "leash": leash, "purpose": "Kembali ke titik awal"}
        home = tuple(self.home["pos"])
        if self.homing.get("goal"):             # roaming: a random point inside the area
            self.doing("jalan ke %s,%s (dalam area berburu)" % tuple(self.homing["goal"]))
            res = self._nav_move(frame, self.homing, tuple(self.homing["goal"]), self.homing["until"], now, 1.0)
            if res == "moving":
                return True
            self.homing = None
            if res == "arrived":
                log.info("Sampai di titik tujuan dalam area -> cari monster")
            return res == "arrived"
        self.doing("balik ke titik berburu %s,%s" % tuple(self.home["pos"]))
        goal = home
        if self.homing.get("ground"):           # world map failed: follow the way it came, backwards
            cur = self.coords(frame)
            if cur is not None and math.hypot(cur[0] - home[0], cur[1] - home[1]) > self.homing["until"]:
                goal = self._waypoint(cur)
        res = self._nav_move(frame, self.homing, goal, self.homing["until"] if goal == home else 3, now,
                             self.acfg["max_minutes"])
        if res == "moving" or (res == "arrived" and goal != home):
            return True
        self.homing = None
        if res == "arrived":
            log.info("Sudah di titik berburu %s -> cari monster", self.home["pos"])
        elif res == "othermap":
            log.warning("Karakter ada di map lain dari titik berburu -> fitur 'balik ke titik' dimatikan sampai "
                        "titik ditandai ulang.")
            self.home = None
            self.stats["home"] = None
        elif res == "timeout":
            log.warning("Belum sampai ke titik berburu -> berburu di sini dulu, coba lagi 20 detik lagi.")
            self.home_block_until = now + 20
        else:
            self.home_block_until = now + 10
        return False

    def _nav_angle(self, dx, dy):
        """Screen direction that moves the character by (dx, dy) on the map."""
        n = len(self.nav_samples)
        if n >= 2:
            S = np.array([s for s, _ in self.nav_samples], float)
            W = np.array([m for _, m in self.nav_samples], float)
            B, *_ = np.linalg.lstsq(S, W, rcond=None)           # map_delta = screen_offset @ B
            if abs(np.linalg.det(B)) > 1e-9:
                sx, sy = np.array([dx, dy], float) @ np.linalg.inv(B)
                return math.atan2(sy / 0.6, sx)                 # undo the 0.6 vertical squash of clicks
        # not learned yet: measured in the game (fixed camera): right = map x+, up = map y+, about 34 screen px
        # per map unit sideways and 17 up/down (the 0.6 squash of the clicks is undone here as above)
        return math.atan2(-dy * 17 / 0.6, dx * 34)

    def _nav_disagrees(self, off, moved):
        """The character went the other way than the learned click direction says (> 120 degrees off) and
        moved far enough to be sure: the camera was turned, the old learning is wrong."""
        if len(self.nav_samples) < 3 or math.hypot(*moved) < 3:
            return False
        S = np.array([s for s, _ in self.nav_samples], float)
        W = np.array([m for _, m in self.nav_samples], float)
        B, *_ = np.linalg.lstsq(S, W, rcond=None)
        px, py = np.array(off, float) @ B
        n = math.hypot(px, py) * math.hypot(*moved)
        return n > 0 and (px * moved[0] + py * moved[1]) / n < -0.5

    def _nav_reach(self, dx, dy):
        """Screen distance (px) of a click that moves the character by (dx, dy) on the map, from the learned
        relation; None when not learned yet (then the usual long click)."""
        sx, sy = dx * 34.0, -dy * 17.0                          # measured in the game (see _nav_angle)
        if len(self.nav_samples) >= 2:
            S = np.array([s for s, _ in self.nav_samples], float)
            W = np.array([m for _, m in self.nav_samples], float)
            B, *_ = np.linalg.lstsq(S, W, rcond=None)
            if abs(np.linalg.det(B)) > 1e-9:
                sx, sy = np.array([dx, dy], float) @ np.linalg.inv(B)
        r = math.hypot(sx, sy / 0.6) * 1.3                       # a bit past it, so it doesn't stop short
        return int(min(max(r, MIN_CLICK), self.tcfg.get("roam_radius", 250)))

    def _pick_angle(self):
        """Random direction, at least 60 degrees away from directions that were blocked recently."""
        for _ in range(20):
            ang = random.uniform(0, 2 * math.pi)
            if all(abs((ang - b + math.pi) % (2 * math.pi) - math.pi) > math.pi / 3 for b in self.blocked_angles):
                return ang
        return random.uniform(0, 2 * math.pi)

    def release_stuck_keys(self, force=False):
        """The bot's own keys are pressed and let go at once, so a key the game still thinks is held is a
        leftover from the player (Ctrl/Alt let go outside the game). Clear it unless a key is really held."""
        release = getattr(self.io, "release_keys", None)
        if not release:
            return
        if not force:
            try:
                from .embed import keys_held
                if keys_held():
                    return
            except Exception:
                pass
        release()

    def prepare_keyboard(self):
        """Before (re)starting: no key left held in the game, no text box holding the keyboard."""
        self._chat_wait = False
        self.release_stuck_keys(force=True)
        check = getattr(self.io, "typing_active", None)
        if check and check():
            log.warning("Keyboard game sedang masuk ke kotak teks (chat/input aktif) -> tekan Esc")
            self.press("esc", "Tutup kotak chat")
            time.sleep(0.3)
            if check():
                self.io.focus_game()
        self._kb_check_at = time.time() + 2.0

    def player_chatting(self) -> bool:
        """The player is typing in the game's chat box: a text box has the keyboard AND there was real key /
        mouse input in the last CHAT_IDLE s. The bot then sends no key and no click (they would be typed into
        the chat / take its focus). A text box left open with nobody typing is closed by _keyboard_guard."""
        if getattr(self, "_chat_force", False):
            return False
        check = getattr(self.io, "typing_active", None)
        if not check or getattr(getattr(self, "captcha", None), "open", False):
            return False
        try:
            from .idle_watch import seconds_since_input
            if seconds_since_input() > CHAT_IDLE:
                return False
        except Exception:
            return False
        return bool(check())

    def chat_left(self):
        """Seconds until the bot hunts again while the player chats (None: not waiting). Counts down from
        CHAT_IDLE and starts over at every key / mouse input of the player."""
        if not getattr(self, "_chat_wait", False):
            return None
        try:
            from .idle_watch import seconds_since_input
            return max(0.0, CHAT_IDLE - seconds_since_input())
        except Exception:
            return None

    def _chat_hold(self) -> bool:
        """Player chatting: hunting waits (bars and captcha are still read). Returns True while waiting.
        HP below the potion threshold: survival first -> the chat is closed and the bot drinks."""
        if not self.player_chatting():
            if getattr(self, "_chat_wait", False):
                self._chat_wait = False
                log.info("Pemain selesai chat -> bot lanjut berburu")
                self._kb_check_at = time.time() + 1.0
            return False
        frame = self.grab()
        if self.captcha.check(frame):
            return True
        hp, mp = self.read_bars(frame)
        self.stats.update(hp=hp, mp=mp)
        p = (self.cfg.get("potions") or {}).get("hp") or {}
        if hp is not None and p.get("enabled", True) and p.get("key") and hp < p.get("threshold", 0):
            log.warning("HP %.0f%% saat pemain chat -> kotak chat ditutup, minum potion dulu", hp * 100)
            self._chat_force = True
            try:
                self.press("esc", "Tutup chat (HP rendah)")
                time.sleep(0.2)
                if self.io.typing_active():
                    self.io.focus_game()
            finally:
                self._chat_force = False
            self._chat_wait = False
            return False
        if not getattr(self, "_chat_wait", False):
            self._chat_wait = True
            log.info("Pemain sedang chat di game -> skill/klik bot ditahan sampai %g detik tanpa ketikan", CHAT_IDLE)
            self._note("💬", "Pemain chat -> bot menunggu %g dtk" % CHAT_IDLE)
        left = self.chat_left()
        self.doing("Pemain sedang chat -> menunggu" + (" (%d dtk)" % int(left + 0.99) if left is not None else ""))
        time.sleep(0.3)
        return True

    def _keyboard_guard(self):
        """Browser mode: if a text box in the game took the keyboard (keys would be typed into it instead
        of casting skills), close it with Esc, or hand the keyboard back to the game picture."""
        check = getattr(self.io, "typing_active", None)
        now = time.time()
        if not check or now < self._kb_check_at:
            return
        if getattr(getattr(self, "captcha", None), "open", False):
            return                      # the captcha input box has the keyboard on purpose: no Esc
        self._kb_check_at = now + 2.0
        self.release_stuck_keys()
        if not check():
            return
        self.stats["kb_fix"] = self.stats.get("kb_fix", 0) + 1
        log.warning("Keyboard game sedang masuk ke kotak teks (chat/input aktif) -> tekan Esc")
        self.press("esc", "Tutup kotak chat")
        time.sleep(0.3)
        if check():
            log.warning("Masih di kotak teks -> kembalikan fokus keyboard ke layar game")
            self.io.focus_game()

    # ---------- one tick ----------
    def step(self) -> bool:
        """Run one iteration. Returns False when the bot must stop (e.g. character died)."""
        if not self.io.is_ready():
            self.need_focus = True
            time.sleep(0.3)
            return True
        frame = self.grab()
        if self.captcha.check(frame):           # "Verify Captcha" window open: answer it FIRST, before the
            return True                         # chat check -- the captcha input box also grabs the game's
            #                                     keyboard (typing_active), which must never be taken for the
            #                                     player chatting (that would park the bot in a 20 s wait and
            #                                     leave the captcha unanswered). Running it first also keeps
            #                                     captcha.open fresh for player_chatting() below.
        if self._chat_hold():
            return True
        self._keyboard_guard()
        if self.need_focus and self.focus_pt:
            self.click(*self.focus_pt, why="Fokus ke layar game")
            time.sleep(0.2)
        self.need_focus = False

        frame = self.grab()
        if self.captcha.check(frame):           # look again: the window may have opened during the steps above
            return True
        if self._home_pending and not self.home and not self.death:
            self.mark_home(frame)               # coordinates weren't readable at Start: record the spot now
        hp, mp = self.read_bars(frame)
        self.stats.update(hp=hp, mp=mp)
        self.read_exp(frame)
        self.read_vitals_text(frame)        # exact HP/MP numbers + EXP % from the HUD text (OCR, throttled)
        now = time.time()
        self._detect_hit(hp, now)
        if self.acfg.get("enabled", True):
            self._track(frame, now)
        if self.death:
            return self._death_step(frame, hp, now)
        if self._dead(hp):
            if self.dcfg["action"] == "stop":
                log.error("Karakter mati -> bot berhenti.")
                self.stats["deaths"] += 1
                self.last_death_at = now
                self.stop_reason = "karakter mati (pengaturan: bot berhenti saat mati, tidak bangkit otomatis)"
                return False
            self._start_death(frame, now)
            return True
        self.handle_potions(hp, mp)
        if self.rest:                   # after dying in the safe zone: full HP & MP -> buffs -> back to the spot
            return self._rest_step(frame, hp, mp, now)
        if self._break_step(frame, now):
            return True
        if self._camera_step(frame, now):
            return True
        walking = bool(self.homing) or bool(self.brk and self.brk.get("phase") == "home")
        if self.buffs and not walking and self.handle_buffs(fighting=self.has_target(frame)):
            return True

        if self.has_target(frame):
            self.stats["target"] = True
            now = time.time()
            self._target_seen_at = now
            if self.homing:
                # returning to spot (leash=True) + target just appeared (not yet attacked) + not being attacked
                # → ESC to release, keep walking back; don't interrupt the return for a bystander monster
                if not self.was_targeting and self.homing.get("leash") and not self._under_attack(now):
                    log.info("Target baru muncul saat jalan balik (bukan penyerang) -> ESC, lanjut balik ke titik")
                    self.press(self.tcfg.get("clear_target_key") or "esc", "Lepas monster, lanjut balik ke titik")
                    self._sleep(0.2)
                    return True
                log.info("Ada monster yang dilawan saat jalan -> bunuh dulu, lanjut jalan setelahnya")
                self.homing = None
            if now >= getattr(self, "_avoid_check_at", 0.0):
                # a monster on the avoid list is never fought, also when it got targeted another way than the
                # bot's Tab (clicked by the player, added with "+ Tambah" while fighting it, picked by the game)
                self._avoid_check_at = now + 0.5
                if self._is_bad_target(frame):
                    log.info("Monster yang ditarget ada di daftar hindari -> lepas, cari monster lain")
                    self.press(self.tcfg.get("clear_target_key") or "esc", "Lepas monster yang dihindari")
                    self.target_since = self.target_low = self.target_progress_at = None
                    self.was_targeting = False
                    self._fight_line = self._fight_frame = None
                    self._last_thp = 0.0
                    self._lost_at = 0.0
                    self._sleep(0.2)
                    return True
            self.target_since = self.target_since or now
            reason = self._target_stuck(frame, now)
            if reason:
                if reason.startswith("HP monster"):
                    self._no_damage += 1
                    if self._no_damage % 3 == 0:
                        msg = (f"{self._no_damage} monster berturut-turut tidak kena damage -> skill tidak keluar? "
                               "Cek baris skill di game (halaman hotbar berubah / kosong?) & tombol skill di tab Skill")
                        log.warning(msg)
                        self._note("⚠", "Skill tidak kena! Cek baris skill (halaman 1?) / tombolnya")
                if not self._remember_bad_target(frame, mp):
                    # not on the avoid list: a target is only let go when it is avoided (or for a buff) -> keep
                    # hitting it, check again after the same time
                    log.info("%s -> tidak masuk daftar hindari, tetap diserang sampai mati", reason.split(" -> ")[0])
                    self.target_progress_at = now
                    self.use_skill()
                    return True
                self.press(self.tcfg.get("clear_target_key") or "esc", "Lepas monster yang dihindari")
                self.target_since = self.target_low = self.target_progress_at = None
                self.was_targeting = False
                self.stats["unstuck"] += 1
                self.roam(frame, reason)
                return True
            if not self.was_targeting:
                self._fight_line, self._fight_frame = self._target_line(frame), frame
            self.was_targeting = True
            self._last_thp = self.target_hp(frame)
            self.use_skill()
        else:
            self.stats["target"] = False
            last_hp = getattr(self, "_last_thp", 0.0) or 0.0
            if self.was_targeting and last_hp >= LOST_TARGET_HP:
                # the target bar went away while the monster still had much HP: not dead, the target was lost
                # (deselected / out of sight). Not a kill: Tab picks it (or the nearest one) again
                self.was_targeting = False
                self._fight_line = self._fight_frame = None
                self.stats["lost"] = self.stats.get("lost", 0) + 1
                log.info("Target lepas padahal HP monster masih %d%% (belum mati) -> tidak dihitung kill, "
                         "cari/serang lagi", round(last_hp * 100))
                self._lost_at = now
            elif self.was_targeting:
                self.stats["kills"] += 1
                try:
                    self._log_kill()
                except Exception as e:          # the kill record must never stop the hunting
                    log.warning("Catat kill gagal (%s) -> lanjut berburu. Total kill: %d", e, self.stats["kills"])
                self._no_damage = 0
                self.was_targeting = False
                self._after_kill = True
            self._last_thp = 0.0
            self.target_since = self.target_low = self.target_progress_at = None
            # Hunting tied to the spot where the bot was started, in this order:
            #  1. something is hitting the character -> fight it (Tab picks the nearest = usually the attacker)
            #  2. a monster was lost with HP left a moment ago -> Tab to find it again
            #  3. walking back because it left the area -> straight to the spot (only attackers are fought on
            #     the way; no buff, no camera turn: both stop the walk). Moving to a point inside the area to find
            #     monsters -> a monster on the way is fought (Tab)
            #  4. outside the area -> walk back (after HOME_QUIET s: the target bar may only flicker)
            #  5. inside -> Tab for the nearest monster; none for a while: move to a random point inside the area
            #     (never just any direction: that walked away step by step). Back to the spot only past the radius
            after_kill = self._after_kill
            self.doing("Cari monster")
            tick = self.cfg["timing"].get("tick", 0.15)
            if self._under_attack(now):
                if self.homing:
                    log.info("Diserang saat jalan -> lawan dulu monster yang menyerang, lanjut setelah aman")
                    self.homing = None
                self.doing("Diserang -> cari penyerang")
                if self.acquire_target(frame):
                    self.find_failures = 0
                    self._engage()
                    return True
                self._sleep(tick)
                return True
            if now - getattr(self, "_lost_at", 0.0) < LOST_GRACE:
                self.doing("Cari lagi monster yang lepas")
                if self.acquire_target(frame):
                    self.find_failures = 0
                    self._engage()
                    return True
                self._sleep(tick)
                return True
            anchored = self._anchored(now)
            d = self._home_dist(frame) if anchored else None
            outside = d is not None and d > self.acfg["radius"]
            if anchored and (outside or (self.homing and not self.homing.get("roam"))):
                if not self.homing and now - getattr(self, "_target_seen_at", 0.0) < HOME_QUIET:
                    self.doing("Pastikan monster mati, lalu balik ke titik")     # no Tab, wait a moment
                    self._sleep(tick)
                    return True
                if not outside and self.homing and not self.homing.get("leash") and self.acquire_target(frame):
                    log.info("Ada monster di dekat (masih di dalam area) -> hajar dulu, lanjut balik setelahnya")
                    self.homing = None
                    self._after_kill = False
                    self.find_failures = 0
                    self._engage()                      # serang langsung, jangan tunggu tick berikutnya
                    return True
                if not self.homing:
                    self._start_homing(now, f"Di luar batas area (jarak {d:.0f} > {self.acfg['radius']:.0f}) "
                                            f"-> balik ke titik berburu {tuple(self.home['pos'])}, hanya lawan "
                                            f"monster yang menyerang")
                walking = self._home_check(frame, now, after_kill=True)
                self._after_kill = False
                # begitu sampai di titik (tidak jalan lagi & sudah di dalam area): langsung cari & serang monster
                # di tick yang sama, supaya tidak ada jeda sesaat setelah berhenti di titik awal
                if not walking and not outside and self.acquire_target(frame):
                    self.find_failures = 0
                    self._engage()
                    return True
                self._sleep(tick)
                return True
            if self.acquire_target(frame):
                if self.homing:
                    log.info("Ada monster di dekat -> hajar dulu")
                    self.homing = None
                # d was None earlier (coords unreadable) so outside=False; re-check now that Tab ran
                if anchored and self.home:
                    cur = self.coords(frame)
                    d_now = (None if cur is None
                             else math.hypot(cur[0] - self.home["pos"][0], cur[1] - self.home["pos"][1]))
                    if d_now is not None and d_now > self.acfg["radius"]:
                        log.info("Tab dapat monster tapi ternyata di luar area (%.0f > %d) -> ESC, balik ke titik",
                                 d_now, self.acfg["radius"])
                        self.press(self.tcfg.get("clear_target_key") or "esc",
                                   "Lepas monster, di luar area -> balik ke titik")
                        self._sleep(0.2)
                        self._start_homing(now, f"Di luar area (%.0f > %d) -> balik ke titik %s" %
                                           (d_now, self.acfg["radius"], tuple(self.home["pos"])))
                        return True
                self._after_kill = False
                self.find_failures = 0
                self._engage()
                return True
            elif self.homing:                      # moving to a point inside the area to find monsters
                self._home_check(self.last_frame, time.time(), after_kill=False)
            else:
                self.find_failures += 1
                if self.find_failures >= self.tcfg.get("roam_after_failures", 3):
                    self.find_failures = 0
                    self.roam(frame)
        self._sleep(self.cfg["timing"].get("tick", 0.15))
        return True

    def _detect_hit(self, hp, now):
        """Something is hitting the character: HP below the highest HP of the last few seconds. Compared over a
        window (not tick to tick): small hits on a character with much HP (1 hit = under 1%) and damage that
        comes bit by bit were not seen before, and the bot walked back to its spot while being beaten."""
        if hp is None:
            return
        hist = self.__dict__.setdefault("_hp_hist", collections.deque())
        hist.append((now, hp))
        while hist and now - hist[0][0] > HIT_WINDOW:
            hist.popleft()
        if hp < max(v for _, v in hist) - HIT_DROP:
            self._hit_at = now                  # HP went down: something is hitting the character
            # count it once: the lower HP is the new reference, a further drop is the next hit
            hist.clear()
            hist.append((now, hp))

    # ---------- periodic pause at the hunting spot ----------
    def break_left(self, now=None):
        """Seconds left of the pause at the spot (None: not pausing)."""
        if not self.brk or self.brk.get("phase") != "pause":
            return None
        return max(0.0, self.brk["until"] - (now or time.time()))

    def _break_step(self, frame, now):
        """Every N minutes (Pengaturan > Area): finish the monster being fought, walk back to the hunting spot,
        pause there for M minutes (no keys), then hunt again. A monster attacking is still fought (the character
        doesn't stand still while beaten); the captcha and dying are handled as always. True = this tick used."""
        c = self.bcfg
        if not c.get("enabled", True) or float(c.get("every_minutes", 30) or 0) <= 0:
            self.brk = None
            return False
        if self._break_next is None:
            self._break_next = now + float(c["every_minutes"]) * 60
        if self.brk is None:
            if now < self._break_next or self.has_target(frame):
                return False                    # not yet / a monster is being fought: it is killed first
            self.brk = {"phase": "home", "since": now}
            log.info("Sudah %g menit berburu -> balik ke titik awal, lalu jeda %g menit",
                     float(c["every_minutes"]), float(c.get("minutes", 2)))
        if self.has_target(frame):
            return False                        # fighting (an attacker): the normal rules kill it first
        tick = self.cfg["timing"].get("tick", 0.15)
        if self._under_attack(now):
            self.doing("Diserang saat mau jeda -> lawan dulu")
            self.acquire_target(frame)
            self._sleep(tick)
            return True
        tol = max(self.acfg["tolerance"], self.MAP_NEAR)
        d = self._home_dist(frame) if self.home else None
        if self.brk["phase"] == "home":
            if d is None or d <= tol or now - self.brk["since"] > 5 * 60:
                if d is not None and d > tol:
                    log.warning("Belum sampai titik awal setelah 5 menit -> jeda di sini (jarak %.0f)", d)
                minutes = float(c.get("minutes", 2))
                self.brk = {"phase": "pause", "until": now + minutes * 60}
                self.homing = None
                log.info("Di titik awal%s -> jeda %g menit, lalu lanjut berburu",
                         "" if d is None else f" {self.coords(frame)}", minutes)
                self._note("‖", "Jeda %g menit di titik awal" % minutes)
                return True
            if not self.homing or self.homing.get("roam"):
                self._start_homing(now, f"Jeda berkala: jalan ke titik awal {tuple(self.home['pos'])} (jarak {d:.0f})",
                                   purpose="Ke titik awal untuk jeda")
            self.doing("Balik ke titik awal untuk jeda")
            res = self._nav_move(frame, self.homing, tuple(self.home["pos"]), tol, now, 5.0)
            if res not in ("moving", "arrived"):
                log.warning("Tidak bisa jalan ke titik awal (%s) -> jeda di sini", res)
                self.brk["since"] = 0           # pause right here on the next tick
            if res != "moving":
                self.homing = None
            self._sleep(tick)
            return True
        # pausing
        left = self.brk["until"] - now
        if left <= 0:
            self.brk = None
            self._break_next = now + float(c["every_minutes"]) * 60
            log.info("Jeda selesai -> lanjut berburu (jeda berikutnya %g menit lagi)", float(c["every_minutes"]))
            return False
        if d is not None and d > tol + 3 and not self.homing:      # pushed away by a fight: back to the spot
            self._start_homing(now, "Bergeser saat jeda -> balik ke titik awal", purpose="Ke titik awal untuk jeda")
        if self.homing and self._nav_move(frame, self.homing, tuple(self.home["pos"]), tol, now, 2.0) != "moving":
            self.homing = None
        self.doing("Jeda di titik awal (%d:%02d)" % divmod(int(left + 0.99), 60))
        self._sleep(0.5)
        return True

    # ---------- random camera turns ----------
    def _camera_step(self, frame, now):
        """Every few seconds (random), hold the right mouse button on empty ground near the bottom-right and
        drag it around for a random time along a random path: the camera turns like a player would turn it.
        True when it turned the camera (this step is used up)."""
        c = self.ccfg
        if not c.get("enabled", True):
            return False
        lo = max(3.0, float(c.get("every_min", 20)))
        hi = max(lo, float(c.get("every_max", 90)))
        if now < self.camera_hold_until:        # the player is using the mouse: wait until it was still 1 minute
            if self._camera_at is None or self._camera_at < self.camera_hold_until:
                self._camera_at = self.camera_hold_until + random.uniform(1, 6)
            return False
        if self._camera_at is None:
            self._camera_at = now + random.uniform(lo, hi)
            return False
        if now < self._camera_at:
            return False
        if self.homing or (self.brk and self.brk.get("phase") == "home"):
            self._camera_at = max(self._camera_at, now + random.uniform(3, 8))   # walking: a right-click stops it
            return False
        if not self.has_target(frame) and now - getattr(self, "_target_seen_at", 0.0) < 5.0:
            return False                        # a monster just died: find the next one first, turn later
        if self._under_attack(now) and now - getattr(self, "_hit_at", 0.0) < 1.5 or self._map_open(frame):
            self._camera_at = now + random.uniform(2, 6)       # just hit / world map open: a bit later
            return False
        self._camera_at = now + random.uniform(lo, hi)
        dmin = max(0.2, float(c.get("drag_min", 0.6)))
        dur = random.uniform(dmin, max(dmin, float(c.get("drag_max", 3.0))))
        self._turn_camera(frame, dur)
        return True

    def _turn_camera(self, frame, dur):
        h, w = frame.shape[:2]
        fx0, fx1, fy0, fy1 = CAMERA_FROM
        x, y = random.uniform(w - fx0, w - fx1), random.uniform(h - fy0, h - fy1)
        x0, y0 = x, y
        # allowed area for the pointer while dragging: mostly sideways (turn), a little up / down (tilt)
        xmin, xmax, ymin, ymax = w * 0.3, w - 12, h - 160, h - 6
        # a random path: 1-4 legs, each to a random point, with short random pauses in between
        legs = random.randint(1, 4)
        cuts = sorted(random.uniform(0, 1) for _ in range(legs - 1))
        shares = [b - a for a, b in zip([0.0] + cuts, cuts + [1.0])]
        self._note("klik kanan", "Putar kamera acak (%.1f dtk)" % dur)
        self.doing("Putar kamera acak")
        self.io.mouse_down(int(x), int(y), "right")
        try:
            for share in shares:
                leg = max(0.15, dur * share)
                pause = random.uniform(0, min(0.4, leg * 0.3)) if random.random() < 0.4 else 0.0
                move = leg - pause
                tx = min(xmax, max(xmin, x + random.choice((-1, 1)) * random.uniform(40, 360)))
                ty = min(ymax, max(ymin, y + random.uniform(-70, 50)))
                sx, sy, t0 = x, y, time.time()
                while True:
                    if time.time() < self.camera_hold_until:
                        raise _PlayerMouse()
                    k = min(1.0, (time.time() - t0) / move)
                    e = k * k * (3 - 2 * k)                             # ease in-out
                    x = sx + (tx - sx) * e + random.uniform(-1.5, 1.5)
                    y = sy + (ty - sy) * e + random.uniform(-1.0, 1.0)
                    x, y = min(xmax, max(xmin, x)), min(ymax, max(ymin, y))
                    self.io.mouse_move(int(x), int(y))
                    if k >= 1.0:
                        break
                    time.sleep(random.uniform(0.015, 0.035))
                if pause:
                    time.sleep(pause)
        except _PlayerMouse:
            log.info("Mouse digerakkan pemain -> putar kamera dihentikan, lanjut setelah mouse diam 1 menit")
        finally:
            try:
                self.io.mouse_up(int(x), int(y), "right")
            except Exception as e:
                log.debug("Lepas klik kanan gagal: %s", e)
        log.info("Putar kamera acak: tahan klik kanan %.1f dtk, %d gerakan, geser %+d px", dur, legs, int(x - x0))
        # the screen -> map direction learned from walking is wrong after a turn: learn it again
        self.nav_samples = []
        self.blocked_angles = []
        time.sleep(0.15)

    def _under_attack(self, now):
        return now - getattr(self, "_hit_at", 0.0) < SAFE_AFTER_HIT

    def _target_stuck(self, frame, now):
        """Reason to give up on the current target, or None. Only when its HP doesn't go down at all for a while
        (out of reach / behind something): a monster whose HP still goes down is fought until it is dead, however
        long that takes."""
        thp = self.target_hp(frame)
        if self.target_low is None or thp < self.target_low - 0.01:
            self.target_low, self.target_progress_at = thp, now
            return None
        limit = self.tcfg.get("stuck_seconds", 10)
        if not self.tcfg.get("anti_stuck", True):
            limit = max(limit, self.tcfg.get("max_time_per_target", 25))
        if now - self.target_progress_at > limit:
            return f"HP monster tidak berkurang {limit:.0f} detik (terhalang/tidak terjangkau?) -> ganti target"
        return None

    def _dead(self, hp) -> bool:
        if hp is None:
            return False
        if hp <= 0.0:
            self.zero_hp_since = self.zero_hp_since or time.time()
            if time.time() - self.zero_hp_since > 3:
                self.zero_hp_since = None
                return True
        else:
            self.zero_hp_since = None
        return False

    # ---------- skill bar (hotbar) detection ----------
    # The two rows of 10 slots at the bottom-centre. Found by its light-blue panel; each row split into 10
    # cells; a cell counts as "filled" when its icon has enough edges. Bottom row -> attack skills (keys 1..0),
    # top row -> buffs (keys C+1..C+0). Tuning knobs below are set finer on the live game.
    HOTBAR_BAND = 0.80        # search the bottom (1 - this) of the picture for the blue panel
    HOTBAR_CENTER = (0.22, 0.78)   # the bar sits in this horizontal middle; skip chat (left) & bag UI (right)
    HOTBAR_CLOSE = 61         # px: close horizontal gaps this wide, so a row full of icons still reads as one panel
    HOTBAR_ARROW = 0.134      # left part of the panel taken by the page-number + up/down arrow box (fraction of panel width)
    HOTBAR_FILL = 0.20        # a slot with more than this fraction of non-blue pixels holds an icon (else empty)
    HOTBAR_EDGE = 0.20        # ...or this much edge/texture: catches an icon that is itself mostly blue
    HOTBAR_BOTTOM = 2         # px: a slot row's bottom sits this far above the detected panel bottom
    HOTBAR_TWO_ROW = 1.7      # panel taller than this many cells => the buff row is open (two rows shown)
    _SLOT_KEYS = [str(i) for i in range(1, 10)] + ["0"]

    # ---------- open-zone map overlay (titik awal + radius) ----------
    # The full-zone map dialog opens from the minimap "W" button and shows three tabs: Peta/Map, Monster & NPC,
    # Boss. The overlay is drawn ONLY while the Peta/Map tab is the active one; on the other two tabs (or a
    # closed map) it hides. Detection anchors on the bright "active" Peta/Map tab pill (template map-tab*), at
    # ~1:1 game scale; the map canvas sits a fixed offset below it. Geometry below was measured on the live game.
    MAP_TAB_THRESH = 0.75           # template score to call the Peta/Map tab open AND active
    MAP_TAB_BLUE = 0.5              # ...and the matched pill must be at least this bright-light-blue (anti false-positive)
    MAP_PIN_THRESH = 0.55           # player-pin (red teardrop) template score inside the canvas
    MAP_CANVAS_DX = -4              # map-canvas top-left X from the tab template's top-left
    MAP_CANVAS_DY = 32             # ...and Y
    MAP_CANVAS_W = 498             # map canvas size (nearly square)
    MAP_CANVAS_H = 498
    MAP_TICK = 0.6                  # seconds between map-detection passes while hunting (worker: diagnostics)

    def _map_tpls(self, name, gray=True):
        """Lazy-load a map template and its language variants (base English + '-id' Indonesian, like the login
        screens): returns a list of images. Missing files are skipped."""
        key = (name, gray)
        cache = self.__dict__.setdefault("_map_tpl", {})
        if key not in cache:
            from .config import BUNDLE
            d = BUNDLE / "lunabot" / "templates"
            flag = cv2.IMREAD_GRAYSCALE if gray else cv2.IMREAD_COLOR
            out = []
            try:
                names = [name] + sorted(p.stem for p in d.glob(f"{name}-*.png"))
            except Exception:
                names = [name]
            for v in names:
                im = cv2.imread(str(d / f"{v}.png"), flag)
                if im is not None:
                    out.append(im)
            cache[key] = out
        return cache[key]

    @staticmethod
    def _red_mask(bgr):
        """Binary mask of bright-red pixels (the player pin colour), 0/255."""
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        H, S, V = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
        return (((H <= 10) | (H >= 160)) & (S >= 110) & (V >= 110)).astype(np.uint8) * 255

    def _find_map_pin(self, frame, canvas):
        """Player marker (red teardrop) inside the map canvas. Found as the biggest compact bright-red blob:
        template matching was too brittle (missed the pin on some maps), while other red map things -- place
        labels like "Nera Castletown", boss icons -- break into small fragments, so the one solid pin-sized blob
        wins. Returns the pin tip (x, y) in frame pixels (bottom-centre of the blob), or None."""
        x, y, w, h = canvas
        sub = frame[y:y + h, x:x + w]
        if sub.size == 0:
            return None
        red = self._red_mask(sub)
        red = cv2.morphologyEx(red, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        n, _, st, _ = cv2.connectedComponentsWithStats(red, 8)
        best = None
        for i in range(1, n):
            bx, by, bw, bh, a = st[i]
            if not (25 <= a <= 260 and 5 <= bw <= 24 and 6 <= bh <= 28 and 0.4 <= bw / bh <= 1.8):
                continue
            if a < 0.4 * bw * bh:
                continue
            if best is None or a > best[0]:
                best = (a, int(bx), int(by), int(bw), int(bh))
        if best is None:
            return None
        _, bx, by, bw, bh = best
        return (int(x + bx + bw // 2), int(y + by + bh - 1))     # tip = bottom-centre of the blob

    def detect_map(self, frame):
        """When the full-zone map dialog is open AND its Peta/Map tab is the active one, return its geometry
        {canvas, pin, tab, score}; otherwise None (so the overlay hides on the other tabs or a closed map)."""
        if frame is None:
            return None
        tpls = self._map_tpls("map-tab", gray=True)
        if not tpls:
            return None
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        # coarse pass at half resolution (template match is the costly part; the overlay loop runs often, so detect
        # must be cheap), then refine at full resolution in a small window around the best coarse hit.
        S = 0.5
        small = cv2.resize(gray, None, fx=S, fy=S, interpolation=cv2.INTER_AREA)
        coarse = None
        for t in tpls:
            ts = cv2.resize(t, None, fx=S, fy=S, interpolation=cv2.INTER_AREA)
            if small.shape[0] < ts.shape[0] or small.shape[1] < ts.shape[1]:
                continue
            _, sc, _, loc = cv2.minMaxLoc(cv2.matchTemplate(small, ts, cv2.TM_CCOEFF_NORMED))
            if coarse is None or sc > coarse[0]:
                coarse = (sc, loc, t)
        if coarse is None or coarse[0] < self.MAP_TAB_THRESH - 0.08:   # looser here: downscaling lowers the score
            return None
        _, loc, t = coarse
        tw, th = t.shape[1], t.shape[0]
        ax, ay = int(loc[0] / S), int(loc[1] / S)                      # back to full-res (approximate)
        x0, y0 = max(0, ax - 6), max(0, ay - 6)
        win = gray[y0:min(gray.shape[0], ay + th + 6), x0:min(gray.shape[1], ax + tw + 6)]
        if win.shape[0] < th or win.shape[1] < tw:
            return None
        _, score, _, rloc = cv2.minMaxLoc(cv2.matchTemplate(win, t, cv2.TM_CCOEFF_NORMED))
        if score < self.MAP_TAB_THRESH:
            return None
        tx, ty = x0 + rloc[0], y0 + rloc[1]
        # colour gate: the active Peta/Map tab pill is bright light-blue. A grey template can still score high on
        # a dark game texture (false positive over the world), so require the matched region to really be that
        # blue. This is also language-free -- the English "Map" pill is the same blue -- and is what stops the
        # overlay drawing itself onto the open world when no map is up.
        reg = frame[ty:ty + th, tx:tx + tw]
        if reg.size:
            rh = cv2.cvtColor(reg, cv2.COLOR_BGR2HSV)
            blue = (rh[:, :, 0] > 95) & (rh[:, :, 0] < 120) & (rh[:, :, 1] > 60) & (rh[:, :, 2] > 150)
            if float(blue.mean()) < self.MAP_TAB_BLUE:
                return None
        h, w = frame.shape[:2]
        cx = max(0, int(tx + self.MAP_CANVAS_DX))
        cy = max(0, int(ty + self.MAP_CANVAS_DY))
        cw = min(self.MAP_CANVAS_W, w - cx)
        ch = min(self.MAP_CANVAS_H, h - cy)
        if cw < 50 or ch < 50:
            return None
        canvas = (cx, cy, cw, ch)
        return {"canvas": canvas, "pin": self._find_map_pin(frame, canvas),
                "tab": (int(tx), int(ty), int(tw), int(th)), "score": float(score)}

    def map_overlay_tick(self, frame):
        """Called while hunting: refresh self.map_view (open-map geometry for the overlay) at most every
        MAP_TICK; the first time a map is seen, save a diagnostic picture so detection can be tuned. Never raises."""
        now = time.time()
        if now < getattr(self, "_map_tick_at", 0.0):
            return
        self._map_tick_at = now + self.MAP_TICK
        try:
            info = self.detect_map(frame)
        except Exception as e:
            if not getattr(self, "_map_err", False):
                self._map_err = True
                log.warning("Deteksi peta error: %s", e)
            info = None
        if info:
            self._add_overlay_geometry(frame, info)
        self.map_view = info
        if info:
            self._record_map_sample(frame, info)
            if now >= getattr(self, "_map_diag_at", 0.0):
                self._map_diag_at = now + 8.0
                self._save_map_diag(frame, info)

    def _add_overlay_geometry(self, frame, info):
        """Work out where the hunting home point sits on the open map, and the radius in map pixels, so the UI can
        draw the "titik awal + radius" circle. The player pin is the reference for the current position; map_k is
        pixels per map unit (learned while the bot walks with the world map; ~1 before it has learned). Map y
        grows upward, so it is subtracted. Stored in frame pixels; the UI scales to the screen."""
        info["home_px"] = None
        info["radius_px"] = None
        pin = info.get("pin")
        if not pin or not self.home:
            self._overlay_hold = None
            return
        cur = None
        try:
            cur = self.coords(frame)
        except Exception:
            cur = None
        if not cur:
            return
        # C: the ring needs a real scale (px per map unit). Prefer the overlay's own scale, fit from the pin
        # samples collected as the character moves with the map open; fall back to the navigation scale once a
        # world-map walk taught it. Until we have one, draw nothing and flag "scanning" so the UI shows a radar
        # sweep on the pin. A circle drawn with the 1.0 guess would be the wrong size and jump once the scale lands.
        k = self._overlay_k
        if not k and self.map_k_learned:
            k = float(self.map_k or 0.0)
        if not k:
            self._overlay_hold = None
            info["scanning"] = True
            return
        hx, hy = self.home["pos"]
        raw_home = (pin[0] + (hx - cur[0]) * k, pin[1] - (hy - cur[1]) * k)
        raw_rad = max(4.0, self.acfg["radius"] * k)
        # A: hold the circle still while the player is standing (coords within 1 unit) and the result barely moved
        # (the red-pin blob jitters a pixel or two per frame) -> ignore that wobble so it stays put at the spot;
        # recompute only on a real move or when the scale just changed.
        hold = self._overlay_hold
        if (hold and hold[3] == k
                and abs(hold[2][0] - cur[0]) <= 1 and abs(hold[2][1] - cur[1]) <= 1
                and math.hypot(raw_home[0] - hold[0][0], raw_home[1] - hold[0][1]) <= 4.0):
            info["home_px"], info["radius_px"] = hold[0], hold[1]
        else:
            info["home_px"], info["radius_px"] = raw_home, raw_rad
            self._overlay_hold = (raw_home, raw_rad, cur, k)

    def _fit_overlay_scale(self, samples):
        """Estimate the zone-map scale (pixels per map unit) for the overlay from the (world, pin) pairs collected
        while the map is open, so the radius ring can be drawn without waiting for a world-map walk. One isotropic
        scale k, with pin_x ~ +k*world_x and pin_y ~ -k*world_y (north-up map), by least squares over both axes.
        Needs the player to have moved a little (spread in the coords); until then _overlay_k stays None (radar)."""
        n = len(samples)
        if n < 4:
            return
        wxs = [w[0] for w, _ in samples]
        wys = [w[1] for w, _ in samples]
        if (max(wxs) - min(wxs)) + (max(wys) - min(wys)) < 8:   # barely moved: not enough to measure a scale yet
            return
        mwx, mwy = sum(wxs) / n, sum(wys) / n
        mpx = sum(p[0] for _, p in samples) / n
        mpy = sum(p[1] for _, p in samples) / n
        sxx = syy = sxpx = sypy = 0.0
        for (wx, wy), (px, py) in samples:
            dwx, dwy = wx - mwx, wy - mwy
            sxx += dwx * dwx
            syy += dwy * dwy
            sxpx += dwx * (px - mpx)
            sypy += dwy * (py - mpy)
        denom = sxx + syy
        if denom <= 0:
            return
        k = (sxpx - sypy) / denom
        if 0.05 < k < 50:                       # sane pixels-per-unit -> trust it
            self._overlay_k = k

    def _record_map_sample(self, frame, info):
        """Collect (world coordinate, player-pin pixel) pairs while the map is open -> fits the world->pixel
        scale (per zone) for drawing the home point + radius. Saved to kalib-map-samples.txt for tuning."""
        pin = info.get("pin")
        if not pin:
            return
        try:
            world = self.coords(frame)
        except Exception:
            world = None
        if not world:
            return
        samples = self.__dict__.setdefault("_map_samples", [])
        if any(abs(w[0] - world[0]) + abs(w[1] - world[1]) < 3 for w, _ in samples):
            return                                  # too close to one we already have: no new information
        samples.append((tuple(world), tuple(pin)))
        del samples[:-300]
        self._fit_overlay_scale(samples)
        try:
            from .config import ROOT
            name = ""
            try:
                name = textread.map_name(frame, self.coord_anchor) or ""
            except Exception:
                pass
            with open(ROOT / "kalib-map-samples.txt", "w", encoding="utf-8") as f:
                f.write("# zona=%s kanvas=%s (koordinat_dunia -> pixel_pin)\n" % (name, info["canvas"]))
                for w, p in samples:
                    f.write("%d,%d -> %d,%d\n" % (w[0], w[1], p[0], p[1]))
        except Exception:
            pass

    def _save_map_walk_diag(self, frame, marker, target, goal, only_until_learned):
        """Annotated picture of a WORLD-MAP walk click (the W map used to travel, not the overlay's zone map):
        the assumed map area, the character arrow, and the pixel actually clicked. Saved to the project root so
        it can be checked when the bot "opens the map, clicks nothing useful, closes it". Throttled; while the
        scale is still being learned it is kept fresh every few seconds, then left alone."""
        if only_until_learned and self.map_k_learned:
            return
        now = time.time()
        if now < self._map_walk_diag_at:
            return
        self._map_walk_diag_at = now + 3.0
        try:
            from .config import ROOT
            img = frame.copy()
            x0, y0, x1, y1 = self._map_area(frame)
            cv2.rectangle(img, (int(x0), int(y0)), (int(x1), int(y1)), (0, 255, 0), 2)
            mx, my = int(marker[0]), int(marker[1])
            cv2.circle(img, (mx, my), 7, (255, 0, 255), 2)                 # arrow (current position)
            tx, ty = int(target[0]), int(target[1])
            cv2.line(img, (tx - 10, ty), (tx + 10, ty), (0, 0, 255), 2)    # click target (red cross)
            cv2.line(img, (tx, ty - 10), (tx, ty + 10), (0, 0, 255), 2)
            cv2.line(img, (mx, my), (tx, ty), (0, 200, 255), 1)
            label = "k=%.3f%s  panah=%s  klik=%s  tuju=%s,%s" % (
                self.map_k, "" if self.map_k_learned else " (belum terukur)",
                (mx, my), (tx, ty), goal[0], goal[1])
            org = (int(x0), max(16, int(y0) - 8))
            cv2.putText(img, label, org, cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 3)
            cv2.putText(img, label, org, cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
            cv2.imwrite(str(ROOT / "kalib-map-walk.png"), img)
        except Exception as e:
            log.warning("Simpan diagnostik jalan-peta gagal: %s", e)

    def _save_map_diag(self, frame, info):
        """Annotated picture of the open map (canvas box, tab box, player pin, read position) to the project
        root, so the geometry/marker detection can be checked and tuned from a real frame."""
        try:
            from .config import ROOT
            img = frame.copy()
            x, y, w, h = info["canvas"]
            cv2.rectangle(img, (x, y), (x + w, y + h), (0, 255, 0), 2)
            tx, ty, tw, th = info["tab"]
            cv2.rectangle(img, (tx, ty), (tx + tw, ty + th), (0, 200, 255), 2)
            world = None
            try:
                world = self.coords(frame)
            except Exception:
                pass
            if info.get("pin"):
                px, py = info["pin"]
                cv2.circle(img, (px, py), 6, (255, 0, 255), 2)
                cv2.line(img, (px, py - 16), (px, py), (255, 0, 255), 1)
            label = "skor %.2f  pin %s  posisi %s" % (info["score"], info.get("pin"), world)
            org = (x, max(16, y - 8))
            cv2.putText(img, label, org, cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 3)
            cv2.putText(img, label, org, cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
            cv2.imwrite(str(ROOT / "kalib-map.png"), img)
            cv2.imwrite(str(ROOT / "kalib-map-kanvas.png"), frame[y:y + h, x:x + w])
            log.info("Peta terbuka terdeteksi (skor %.2f) -> diagnostik: kalib-map.png (pin %s, posisi %s)",
                     info["score"], info.get("pin"), world)
        except Exception as e:
            log.warning("Simpan diagnostik peta gagal: %s", e)

    def _hotbar_panel(self, frame):
        """Locate the light-blue skill-bar panel. Returns (xl, xr, top, bot) in game pixels, or None. Works for a
        full row too: the blue shows only between/around the icons, so the mask is closed over icon-wide gaps and
        the largest blob in the bottom-centre is taken (a contiguous-run search broke on every filled slot)."""
        import numpy as np
        h, w = frame.shape[:2]
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        H, S, V = (hsv[:, :, i].astype(int) for i in range(3))
        blue = ((H > 95) & (H < 125) & (S > 50) & (V > 70)).astype(np.uint8)
        blue[:int(h * self.HOTBAR_BAND)] = 0
        blue[:, :int(w * self.HOTBAR_CENTER[0])] = 0
        blue[:, int(w * self.HOTBAR_CENTER[1]):] = 0
        closed = cv2.morphologyEx(blue, cv2.MORPH_CLOSE,
                                  cv2.getStructuringElement(cv2.MORPH_RECT, (self.HOTBAR_CLOSE, 5)))
        n, _, stats, _ = cv2.connectedComponentsWithStats(closed, 8)
        if n <= 1:
            log.info("Skill bar: tak ada area biru di tengah-bawah layar (tinggi %d).", h)
            return None
        idx = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        x, y, ww, hh = (int(v) for v in stats[idx, :4])
        if ww < w * 0.2:
            log.info("Skill bar: panel biru terlebar cuma %d px (perlu >%d); y %d..%d.",
                     ww, int(w * 0.2), y, y + hh)
            return None
        return x, x + ww, y, y + hh

    def _hotbar_geom(self, frame, xl, xr, top, bot):
        """Slot grid from the panel box and frame. Returns (sx, cell, nrows, rows): sx/cell = the first slot's
        left edge and the square slot width; nrows = 1 (buffs hidden) or 2 (buff row open); rows = a list of
        (y0, y1) row bands, top to bottom. The detected 'top' can sit above the slots -- the '+' nub inflates it
        for a single row -- so the real top of the slots is re-measured from the blue in the slot columns, within
        the panel the detector already isolated (so grass above it is not picked up). The buff and skill rows are
        two separate panels with a small gap between them, so the rows evenly split the span (top..rb) instead of
        being exactly one cell apart (the slot box is a bit taller than the cell is wide)."""
        import numpy as np
        sx = xl + int((xr - xl) * self.HOTBAR_ARROW)
        cell = (xr - sx) / 10.0
        rb = bot - self.HOTBAR_BOTTOM
        if cell <= 0:
            return sx, cell, 1, [(int(rb - 1), int(rb))]
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        H, S, V = (hsv[:, :, i].astype(int) for i in range(3))
        blue = (H > 95) & (H < 125) & (S > 50) & (V > 70)
        col = blue[:, int(sx):int(sx + 10 * cell)].mean(axis=1)
        lo = max(0, int(top))
        ys = np.where(col[lo:int(rb)] > 0.4)[0]           # topmost blue row across the slot columns = real top
        true_top = (lo + int(ys[0])) if len(ys) else int(top)
        span = rb - true_top
        nrows = 2 if span >= self.HOTBAR_TWO_ROW * cell else 1
        pitch = span / float(nrows)
        rows = [(int(true_top + i * pitch), int(true_top + (i + 1) * pitch)) for i in range(nrows)]
        return sx, cell, nrows, rows

    def expand_buff_row(self):
        """The buff row (top, keys C+1..C+0) is hidden by default; a small "+" above the bar's top-left opens it.
        Click it only when just one row is visible, so a second calibration does not toggle it shut again."""
        frame = self.grab()
        p = self._hotbar_panel(frame)
        if not p:
            return False
        xl, xr, top, bot = p
        sx, cell, nrows, rows = self._hotbar_geom(frame, xl, xr, top, bot)
        if nrows >= 2:
            log.info("Baris buff sudah terbuka (panel tinggi %d, sel %.0f); '+' tidak ditekan.", bot - top, cell)
            return False                       # buff row already open -- do not toggle it shut
        px = xl + int(cell * 0.3)              # the "+" circle sits just inside the top-left corner, above row 1
        py = top + int(cell * 0.25)
        log.info("Buka baris buff: klik '+' di (%d, %d) [panel x %d..%d y %d..%d, sel %.0f].",
                 px, py, xl, xr, top, bot, cell)
        self.io.click(px, py)
        time.sleep(0.5)
        q = self._hotbar_panel(self.grab())    # confirm the panel actually grew taller (the row opened)
        if q and (q[3] - q[2]) - (bot - top) >= cell * 0.6:
            log.info("Baris buff terbuka: tinggi panel %d -> %d.", bot - top, q[3] - q[2])
            return True
        log.info("Baris buff belum terbuka setelah klik '+': tinggi panel %d -> %s.",
                 bot - top, (q[3] - q[2]) if q else "tak terdeteksi")
        return False

    def detect_hotbar(self, frame):
        """Find the skill bar and which slots hold something. Returns
        {"box":[x,y,w,h], "skills":[{key,icon,...}], "buffs":[{key,icon,...}]} or None. Icons are saved as
        PNG next to the exe (ikon/) and their paths put in each entry, for the settings window to show.
        One visible row = attack skills only (keys 1..0); two rows = buffs on top (C+1..C+0), skills below."""
        from .config import ROOT
        h, w = frame.shape[:2]
        p = self._hotbar_panel(frame)
        if not p:
            return None
        xl, xr, top, bot = p
        sx, cell, nrows, rows = self._hotbar_geom(frame, xl, xr, top, bot)
        icon_dir = ROOT / "ikon"
        try:
            if icon_dir.exists():
                for f in icon_dir.glob("*.png"):
                    f.unlink()
            icon_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        skills, buffs = [], []
        for ri, (ry0, ry1) in enumerate(rows):
            is_buff = (nrows == 2 and ri == 0)        # top row of two = buffs; a lone row = skills
            for i in range(10):
                cx0, cx1 = int(sx + i * cell), int(sx + (i + 1) * cell)
                pad = max(4, int(cell * 0.18))   # trim the blue frame and the slot's corner number -> tidy icon
                inner = frame[ry0 + pad:ry1 - pad, cx0 + pad:cx1 - pad]
                if inner.size == 0:
                    continue
                ihsv = cv2.cvtColor(inner, cv2.COLOR_BGR2HSV)
                ih, isa, iv = (ihsv[:, :, k].astype(int) for k in range(3))
                is_blue = (ih > 95) & (ih < 125) & (isa > 50) & (iv > 70)
                dens = float((~is_blue).mean())        # icon pixels are not the panel blue; empty slot ~ all blue
                edge = float((cv2.Canny(cv2.cvtColor(inner, cv2.COLOR_BGR2GRAY), 60, 160) > 0).mean())
                key = ("C+" + self._SLOT_KEYS[i]) if is_buff else self._SLOT_KEYS[i]
                filled = dens > self.HOTBAR_FILL or edge > self.HOTBAR_EDGE   # blue-but-textured icon still counts
                log.info("Hotbar baris %d slot %s: non-biru %.3f tepi %.3f%s", ri, key, dens, edge,
                         " (terisi)" if filled else " (kosong)")
                icon_path = ""
                if filled:                             # empty (blue) slots are still listed, just disabled
                    try:
                        ip = icon_dir / (("buff-" if is_buff else "skill-") + key.replace("+", "") + ".png")
                        cv2.imwrite(str(ip), cv2.resize(inner, (40, 40), interpolation=cv2.INTER_AREA))
                        icon_path = str(ip)
                    except Exception:
                        pass
                slot = [cx0, ry0, int(cell), int(ry1 - ry0)]
                if is_buff:
                    buffs.append({"enabled": filled, "key": key, "interval": 600,
                                  "icon": icon_path, "slot": slot})
                else:
                    skills.append({"enabled": filled, "key": key, "cooldown": 1.0,
                                   "icon": icon_path, "slot": slot})
        nsk = sum(1 for s in skills if s["enabled"])
        nbf = sum(1 for b in buffs if b["enabled"])
        box_top, box_bot = rows[0][0], rows[-1][1]
        log.info("Hotbar terdeteksi: %d baris, skill %d/%d aktif, buff %d/%d aktif, slot x %d..%d y %d..%d, sel %.0f",
                 nrows, nsk, len(skills), nbf, len(buffs), sx, int(sx + 10 * cell), box_top, box_bot, cell)
        return {"box": [sx, box_top, int(10 * cell), box_bot - box_top], "skills": skills, "buffs": buffs}

    MEASURE_GAP = 0.35        # s between the test presses while measuring
    MEASURE_MAXWAIT = 20.0    # s to wait for the longest cooldown to finish
    MEASURE_CHANGE = 0.14     # icon brightness must change by at least this fraction to count as "on cooldown"

    @staticmethod
    def _slot_bright(frame, slot):
        x, y, w, h = slot
        pad = max(3, int(min(w, h) * 0.12))
        c = frame[y + pad:y + h - pad, x + pad:x + w - pad]
        return None if c.size == 0 else float(cv2.cvtColor(c, cv2.COLOR_BGR2GRAY).mean())

    def measure_hotbar(self, hotbar):
        """Press each detected skill/buff once and watch its icon to read the REAL cooldown: the game's
        effective cooldown is often shorter than the skill's nominal one, so it is measured, not assumed. The
        cooldown written is the time from the press until the icon is ready again (what the bot must wait before
        pressing it again). Needs a target selected for attack skills; run right after calibration finds one."""
        entries = [("skill", e) for e in hotbar.get("skills") or []] + \
                  [("buff", e) for e in hotbar.get("buffs") or []]
        entries = [(k, e) for k, e in entries if e.get("slot") and e.get("enabled")]
        if not entries:
            return
        base = {}
        frame = self.grab()
        for _, e in entries:
            base[id(e)] = self._slot_bright(frame, e["slot"])
        press_t = {}
        for _, e in entries:               # fire each once (small gap so the game does not drop keys)
            self.io.press(e["key"])
            press_t[id(e)] = time.time()
            time.sleep(self.MEASURE_GAP)
        changed, ready = {}, {}
        t0 = time.time()
        while time.time() - t0 < self.MEASURE_MAXWAIT and len(ready) < len(entries):
            frame = self.grab()
            now = time.time()
            for _, e in entries:
                k = id(e)
                if k in ready:
                    continue
                b0, cur = base[k], self._slot_bright(frame, e["slot"])
                if b0 is None or cur is None:
                    continue
                diff = abs(cur - b0) > max(8.0, self.MEASURE_CHANGE * b0)
                if k not in changed:
                    if diff:
                        changed[k] = now
                elif not diff:
                    ready[k] = now
            time.sleep(0.04)
        for kind, e in entries:
            k = id(e)
            if k not in changed:
                log.info("Ukur %s %s: ikon tak berubah (skill tak tertembak?) -> pakai default", kind, e["key"])
                continue
            if k in ready:
                cd = round(max(0.2, ready[k] - press_t[k]), 2)
                if kind == "skill":
                    e["cooldown"] = cd
                log.info("Ukur %s %s: cooldown nyata = %.2fs", kind, e["key"], cd)
            else:
                log.info("Ukur %s %s: belum siap setelah %.0fs -> pakai default", kind, e["key"],
                         self.MEASURE_MAXWAIT)

    # ---------- auto calibration ----------
    def auto_calibrate(self) -> dict:
        """Find HP/MP bars (top-left) and the target HP bar (press Tab, look top-center)."""
        frame = self.grab()
        h, w = frame.shape[:2]
        red = [[[0, 120, 100], [10, 255, 255]], [[170, 120, 100], [180, 255, 255]]]
        blue = [[[95, 120, 100], [130, 255, 255]]]

        # HP bar: the red fill, in the very top-left. The height is kept short so party-member bars lower down
        # are not taken for it. A low/short HP bar (e.g. 34%) used to be missed (default min_w=100) and aborted
        # calibration, so look down to a short stub like the MP bar below; the true full length is recovered
        # further down from the MP bar or the previous calibration (a half-full bar's red part is not the
        # whole length).
        hp = vision.find_bars(frame, red, (0, 0, min(500, w), min(60, h)), min_w=10, min_aspect=2.5)
        if not hp:
            raise RuntimeError("Bar HP tidak ketemu. Pastikan sudah masuk game & karakter terlihat.")
        hp = list(hp[0])
        hp_fill_w = hp[2]        # red (filled) width; the full bar length is worked out below
        # MP bar: same start and length as the HP bar, just under it. Looked for down to a short stub, because
        # a half-empty MP bar is short (it used to be missed below ~60% -> MP None) and its filled part
        # alone must not become the full length (a 50% bar would then read 100%).
        mps = [b for b in vision.find_bars(frame, blue, (0, 0, min(500, w), min(300, h)), min_w=6, min_aspect=1.5)
               if abs(b[0] - hp[0]) < 10 and 0 < b[1] - hp[1] < 30]
        mp = max(mps, key=lambda b: b[2]) if mps else None
        old = (self.cfg.get("calibration", {}).get(self.io.kind) or {})
        old_reg, old_col = old.get("regions") or {}, old.get("colors") or {}

        def same_place(r, b):
            return r and abs(r[0] - (b[0] + 1)) <= 3 and abs(r[1] - (b[1] + 1)) <= 3

        # bar length: the longest of HP / MP / the previous calibration at the same place (HP not full)
        anchored = same_place(old_reg.get("hp_bar"), hp)
        length = max(hp[2], mp[2] if mp else 0)
        if anchored:
            length = max(length, old_reg["hp_bar"][2] + 2)
        hp[2] = length
        if not anchored and length <= hp_fill_w + 2:
            log.warning("Bar HP terisi sebagian saat kalibrasi & tak ada kalibrasi lama sebagai acuan panjang "
                        "penuh -> persen HP bisa terbaca lebih tinggi dari sebenarnya. Kalibrasi ulang saat "
                        "HP penuh untuk hasil akurat.")
        cal = {"regions": {"hp_bar": inset(hp), "mp_bar": None, "target_bar": None},
               "colors": {}, "character_pos": [w // 2, int(h * 0.55)],
               "focus_click": [hp[0] + hp[2] // 2, max(2, hp[1] - 12)], "viewport": [w, h],
               "game_px": True}
        cal["colors"]["hp_bar"] = vision.derive_hsv_ranges(frame, cal["regions"]["hp_bar"])
        if mp:
            cal["regions"]["mp_bar"] = inset([hp[0], mp[1], length, mp[3]])
            try:
                cal["colors"]["mp_bar"] = vision.derive_hsv_ranges(frame, inset(mp))
            except ValueError:
                cal["colors"]["mp_bar"] = old_col.get("mp_bar") or blue
        elif old_reg.get("mp_bar") and old_col.get("mp_bar"):
            cal["regions"]["mp_bar"], cal["colors"]["mp_bar"] = old_reg["mp_bar"], old_col["mp_bar"]
            log.warning("Bar MP tidak terlihat (MP habis?) -> pakai posisi MP dari kalibrasi sebelumnya.")
        else:                           # MP empty and never calibrated: right under HP, the usual gap
            cal["regions"]["mp_bar"] = inset([hp[0], hp[1] + hp[3] + 3, length, hp[3] + 2])
            cal["colors"]["mp_bar"] = blue
            log.warning("Bar MP tidak terlihat (MP habis?) -> posisi ditebak di bawah HP. "
                        "Kalibrasi ulang saat MP penuh supaya pas.")

        # EXP bar: the orange band just below MP, same x/width as HP. Done here (no monster needed) so the
        # progress + "time to level" work from the start. If EXP is ~0% there is nothing orange to find; it is
        # then found later, on the fly, from the HP/MP positions.
        try:
            exp = vision.find_exp_bar(frame, cal["regions"]["hp_bar"], cal["regions"]["mp_bar"])
            if exp:
                cal["regions"]["exp_bar"] = exp
                try:
                    cal["colors"]["exp_bar"] = vision.derive_hsv_ranges(frame, exp)
                except ValueError:
                    cal["colors"]["exp_bar"] = vision.EXP_COLORS
                log.info("Bar EXP terkalibrasi di %s", exp)
            else:
                log.info("Bar EXP tak terlihat sekarang (EXP ~0%%?) -> dicari otomatis nanti dari posisi HP/MP.")
        except Exception as e:
            log.debug("Kalibrasi EXP dilewati: %s", e)

        # skill bar: reading the icons does NOT need a monster, so do it before the target step (which may fail
        # when none is near). Open the hidden buff row first, then detect both rows and save their icons.
        hb = None
        try:
            try:                               # save what the bot sees, to tune skill-bar detection by eye
                from .config import ROOT
                diag = self.grab()
                cv2.imwrite(str(ROOT / "kalib-hotbar.png"), diag)
                log.info("Frame kalibrasi skill bar disimpan di %s (ukuran %dx%d).",
                         ROOT / "kalib-hotbar.png", diag.shape[1], diag.shape[0])
            except Exception as e:
                log.debug("Simpan frame skill bar gagal: %s", e)
            try:
                if self.expand_buff_row():     # buff row is hidden by default; open it so both rows are read
                    log.info("Baris buff dibuka sebelum deteksi skill bar.")
            except Exception as e:
                log.warning("Buka baris buff gagal: %s", e)
            hb = self.detect_hotbar(self.grab())
            if hb:
                cal["hotbar"] = hb
        except Exception as e:
            log.warning("Deteksi skill bar gagal: %s", e)

        # target bar: try once (no waiting) in case a monster is already selected/near, but it is NOT required
        # here -- the monster HP bar is learned automatically from the first target while hunting, and the real
        # cooldowns are measured then too (needs skills actually firing at a monster). So calibration right
        # on entering the map, with no monster around, is enough for HP/MP/EXP + the skill & buff list.
        found = self._scan_target_bar(self.grab())
        if not found:                             # nudge: select the nearest, then look once more
            self.press(self.tcfg.get("target_key") or "tab")
            time.sleep(0.4)
            found = self._scan_target_bar(self.grab())
        if found:
            cal["regions"]["target_bar"], cal["colors"]["target_bar"] = found
        elif old_reg.get("target_bar") and old_col.get("target_bar"):
            cal["regions"]["target_bar"], cal["colors"]["target_bar"] = old_reg["target_bar"], old_col["target_bar"]
            cal["target_missing"] = True
            log.info("Bar HP monster tak terlihat sekarang -> pakai posisi dari kalibrasi sebelumnya "
                     "(atau akan dipelajari otomatis saat ketemu monster pertama).")
        else:
            cal["target_missing"] = True
            log.info("Bar HP monster belum terkalibrasi (tak ada monster di dekat) -> akan dipelajari otomatis "
                     "saat ketemu monster pertama. Cooldown skill juga diukur saat itu.")
        return cal


def _label(lv, name):
    """ "Lv 20 Bambooboo"; whatever of it could be read."""
    if lv and name:
        return f"Lv {lv} {name}"
    return name or (f"monster Lv {lv}" if lv else "monster (nama tidak terbaca)")


def _ui_zone(x, y, w, h):
    """Windows / buttons of the game around the edges (game picture of about 1420x1009): a walking click there
    opens the map (minimap W button), the bag (bottom right), a skill slot, the chat... instead of walking."""
    return ((x < 270 and y < 200)                       # own HP/MP + party
            or (x > w - 210 and y < 370)                # minimap + its buttons, timer box, quest list
            or (300 < x < w - 300 and y < 85)           # monster HP bar
            or (x < 390 and y > h - 260)                # chat
            or (440 < x < 960 and y > h - 70)           # skill bar
            or (x > w - 180 and y > h - 120))           # potion slots, bag / settings buttons


def _pct(v):
    return f"{v * 100:.0f}%" if v is not None else "?"


def inset(b, px=1):
    x, y, w, h = b
    return [x + px, y + px, w - 2 * px, h - 2 * px]
