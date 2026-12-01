"""Hunting logic. One call to step() = check HP/MP -> potion -> keep attacking or find a new target."""
import logging
import collections
import copy
import math
import random
import time

import cv2
import numpy as np

from . import avoid, captcha, textread, vision
from .tracker import ExpTracker

log = logging.getLogger("lunabot")

PREVIEW_INTERVAL = 0.12           # seconds between live-preview grabs while the bot waits

REST_DEFAULTS = {
    "enabled": True,
    "sit_key": "C+8",           # sit/stand toggle key in the game (Ctrl+8)
    "below": 0.15,              # start resting when MP < this and MP potions are gone
    "until": 0.95,              # stand up again at this MP
    "walk_steps": 2,            # steps (of roam_radius) to walk away from the hunting spot
    "max_minutes": 5.0,         # never sit longer than this
    "confirm_seconds": 25.0,    # HP/MP must start rising within this time, else press sit again once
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
    "action": "here",           # here = resurrect on the spot | safe = safe zone, sit, walk back | stop
    "return_tolerance": 4,      # map units: close enough to the death spot
    "nav_max_minutes": 6.0,     # give up walking back after this long (then hunt where it is)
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
LOST_TARGET_HP = 0.5   # target gone while the monster still had this much HP -> lost, not killed
HOME_QUIET = 4.0       # s without any target (and Tab finding nothing) before walking back to the spot
LOST_GRACE = 8.0       # s after a target was lost with HP left: look for it again (Tab), never walk back
FAR_LEASH = 2.0        # farther than this x the area limit: walk back before looking for new monsters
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
        self._next_action_at = 0.0      # no skill / buff key before this (cast time + gap of the last one)
        self.home = None                # hunting spot {"pos": (x, y), "map": signature}, set on the first start
        self.homing = None              # walking back to it (nav state)
        self.home_block_until = 0.0
        self._home_pending = False
        self._after_kill = False
        self.live_preview = False       # set by the worker; off in tests
        self.activity = ""              # what the bot is doing now
        self.actions = collections.deque(maxlen=8)   # (time, key/click, why, count): chat-like list over the game
        self._preview_at = 0.0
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
        old_buff = dict(zip((b["key"] for b in getattr(self, "buffs", [])), getattr(self, "buff_ready_at", [])))
        old_buff_iv = {b["key"]: float(b.get("interval", 300)) for b in getattr(self, "buffs", [])}
        self.skills = [s for s in (cfg.get("skills") or []) if s.get("enabled", True) and s.get("key")]
        self.skill_ready_at = [old_skill.get(s["key"], 0.0) for s in self.skills]
        self.potion_ready_at = {"hp": 0.0, "mp": 0.0}
        self.buffs = [b for b in (cfg.get("buffs") or []) if b.get("enabled", True) and b.get("key")]
        self.buff_ready_at = []         # 0 -> cast once right after start
        for b in self.buffs:
            ready = old_buff.get(b["key"], 0.0)
            if ready:                   # cast before: next cast = last cast + the (maybe changed) interval
                ready = ready - old_buff_iv[b["key"]] + float(b.get("interval", 300))
            self.buff_ready_at.append(ready)
        self.blocked_angles = []
        self.rcfg = {**REST_DEFAULTS, **(cfg.get("rest") or {})}
        self.ccfg = {**CAMERA_DEFAULTS, **(cfg.get("camera") or {})}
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
        return bool(self.regions.get("hp_bar") and self.regions.get("target_bar"))

    # ---------- helpers ----------
    def _sleep(self, base):
        dur = max(0.0, base + random.uniform(0, self.cfg["timing"].get("humanize", 0)))
        if not self.live_preview:
            time.sleep(dur)
            return
        end = time.time() + dur
        while True:                      # keep the preview moving while waiting (skill cast, walking, sitting)
            now = time.time()
            if now >= end:
                return
            if now - self._preview_at >= PREVIEW_INTERVAL:
                self.refresh_preview()
            time.sleep(max(0.0, min(0.05, end - time.time())))

    def refresh_preview(self):
        self._preview_at = time.time()
        try:
            self.preview_frame = self.io.grab_preview()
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
        if key:
            self._note(str(key), why)
            self.io.press(key)

    def click(self, x, y, why=None):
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

    def target_hp(self, frame):
        reg = self.regions.get("target_bar")
        return vision.bar_ratio(frame, reg, self.colors["target_bar"]) if reg else 0.0

    def has_target(self, frame) -> bool:
        reg = self.regions.get("target_bar")
        return bool(reg) and vision.bar_ratio(frame, reg, self.colors["target_bar"]) > 0.01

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
        """Skills and buffs never overlap: each press waits for the previous one's cast time (done right after
        it) plus this minimum gap, so a CAST value set a bit short in the settings still can't make the game
        swallow the next key while the character is still casting."""
        wait = self._next_action_at - time.time()
        if wait > 0:
            time.sleep(wait)

    def _action_done(self):
        self._next_action_at = time.time() + float(self.cfg["timing"].get("action_gap", 0.3))

    def handle_buffs(self):
        """Cast each buff every `interval` seconds, independent of the attack rotation. When a buff and a
        skill are due at the same moment the buff goes first; several due buffs go one per tick."""
        now = time.time()
        for i, b in enumerate(self.buffs):
            if now >= self.buff_ready_at[i]:
                self._wait_action_gap()
                now = time.time()
                bo = self.cfg.get("buff_options") or {}
                pre = str(bo.get("pre_key", "F1") or "").strip()
                if pre:                 # e.g. F1 = select yourself first, so the buff lands on you
                    self.press(pre, "Pilih diri sendiri (untuk buff)")
                    time.sleep(float(bo.get("pre_delay", 0.2)))
                log.info("Buff [%s]%s (tiap %.0f menit)", b["key"], f" setelah [{pre}]" if pre else "",
                         float(b.get("interval", 300)) / 60)
                self.press(b["key"], "Buff")
                self._skill_at = time.time()
                self.buff_ready_at[i] = now + float(b.get("interval", 300))
                self.stats["buffs"] += 1
                self._sleep(float(b.get("cast_time", 1.0)))
                if pre:                 # the pre key took the target away: pick a monster again
                    self.reset_fight()
                    self.press(self.tcfg.get("target_key") or "tab", "Cari monster lagi")
                    time.sleep(0.3)
                self._action_done()
                return True             # one buff per tick, so potions are still checked in between
        return False

    def use_skill(self):
        """The first ready skill from the top of the list (priority); the others wait their turn."""
        now = time.time()
        for i, s in enumerate(self.skills):
            if now >= self.skill_ready_at[i]:
                self._wait_action_gap()
                self.press(s["key"], "Serang monster (skill)")
                self._skill_at = time.time()
                self.skill_ready_at[i] = time.time() + float(s.get("cooldown", 1.0))
                self._sleep(float(s.get("cast_time", 0.5)))
                self._action_done()
                return
        self._sleep(0.2)

    # ---------- monsters to avoid (stuck ones, kept per profile in avoid.yaml) ----------
    def _target_line(self, frame):
        """Colour picture of the target's name line ("Lv. 10 Bambooboo", just above the target HP bar)."""
        reg = self.regions.get("target_bar")
        if not reg or frame is None:
            return None
        x, y, w, h = reg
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
                # the monster-name font reads differently per crop: keep the most frequent (then longest) reading
                lv = max(set(lvs), key=lvs.count) if lvs else ""
                name = max(set(names), key=lambda n: (names.count(n), n[:1].isupper(), len(n))) if names else ""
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
        return lv, name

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
        Not when MP is (almost) empty: then the skill simply didn't come out, the monster itself was fine."""
        if mp is not None and mp < 0.10:
            return
        line = self._target_line(frame)
        kills = avoid.store.kills(line)
        if kills >= avoid.KILLED_OK:
            lv, name = self._monster_label(frame, line)
            label = _label(lv, name)
            log.info("Monster macet: %s, tapi sudah %d kali berhasil dibunuh -> anomali (terhalang sesaat?), "
                     "TIDAK dimasukkan ke daftar hindari", label, kills)
            self._note("ℹ", f"{label} macet sekali, biasanya bisa dibunuh -> tidak dihindari")
            return
        res = self.avoid_target(frame, "auto")
        if not res:
            return
        e, new = res
        label = _label(e["level"], e["name"])
        log.info("Monster macet -> %s disimpan di daftar hindari%s (hapus di Pengaturan > Hindari)",
                 label, " (" + e["map"] + ")" if e["map"] else "")
        self._note("⛔", f"Hindari {label}" + (" (disimpan)" if new else ""))

    def _is_bad_target(self, frame):
        """True when the picked target has the name of a monster on the avoid list."""
        if not avoid.store.snapshot_count():
            return False
        e = avoid.store.find(self._target_line(frame))
        if e is None:
            return False
        if not e.get("checked", True):
            # saved before kills were counted: maybe a normal monster that got stuck once. Fight it: killed ->
            # it comes off the list, stuck again -> it stays (checked)
            seen = self.__dict__.setdefault("_recheck_logged", set())
            if e["id"] not in seen:
                seen.add(e["id"])
                log.info("%s ada di daftar hindari (lama, belum pasti) -> dicoba sekali lagi",
                         _label(e["level"], e["name"]))
            return False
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
            self._sleep(0.3)
            f = self.grab()
            if self.has_target(f):
                for _ in range(3):                  # the stuck one again? Tab once more for the next monster
                    if not self._is_bad_target(f):
                        return True
                    self.press(self.tcfg["target_key"], "Monster yang macet tadi -> cari yang lain")
                    self._sleep(0.3)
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
        """Walk somewhere nearby. With anti-stuck on, check the screen actually moved;
        if not (wall, fence, cliff), remember that direction and try a different one."""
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

    def _away_angle(self, frame):
        """Direction away from visible monsters (needs monster colors), else a free random direction."""
        if self.tcfg.get("monster_colors") and self.tcfg.get("mode") in ("color", "both"):
            cx, cy = self.char_pos(frame)
            hits = vision.find_color_blobs(frame, self.tcfg["monster_colors"],
                                           exclude_regions=self.tcfg.get("exclude_regions") or [],
                                           **self.tcfg.get("monster_blob", {}))
            if hits:
                dx = sum(cx - x for x, _, _ in hits)
                dy = sum(cy - y for _, y, _ in hits)
                if abs(dx) + abs(dy) > 1:
                    ang = math.atan2(dy, dx) + random.uniform(-0.4, 0.4)
                    if all(abs((ang - b + math.pi) % (2 * math.pi) - math.pi) > math.pi / 3
                           for b in self.blocked_angles):
                        return ang
        return self._pick_angle()

    # ---------- rest (MP & potion empty -> sit somewhere quiet nearby) ----------
    def _should_rest(self, mp, now):
        rc = self.rcfg
        if not rc["enabled"] or mp is None or now < self.rest_block_until:
            return False
        p = (self.cfg.get("potions") or {}).get("mp") or {}
        no_potion = self.pot_empty["mp"] or not (p.get("enabled", True) and p.get("key"))
        if not (no_potion and mp < rc["below"]):
            return False
        if not rc.get("sit_key"):
            log.warning("MP & potion habis, tapi 'Tombol duduk' belum diisi di Pengaturan -> tidak bisa istirahat.")
            self.rest_block_until = now + 120
            return False
        return True

    def _start_rest(self, mp):
        log.warning("MP %.0f%% & potion MP habis -> cari tempat aman untuk duduk", mp * 100)
        self.doing("cari tempat aman untuk istirahat")
        self.press(self.tcfg.get("clear_target_key") or "esc", "Lepas target, mau istirahat")
        self.reset_fight()
        self.stats["rests"] += 1
        self.rest = {"phase": "go", "path": [], "tries": 0, "checks": 0, "started": time.time()}

    def _sit(self, rs, hp, mp, now):
        rc = self.rcfg
        log.info("Duduk [%s] sampai %s %.0f%%", rc["sit_key"], "HP & MP" if rs.get("need_hp") else "MP",
                 rc["until"] * 100)
        self.press(rc["sit_key"], "Duduk sampai MP penuh")
        rs.update(phase="sit", sit_at=now, sit_start=now, mp_ref=mp, hp_ref=hp, hp_ref0=hp,
                  sitting=False, sit_presses=1)

    def _fight_back(self):
        rs, self.rest = self.rest, None
        if rs.get("phase") == "sit" and rs.get("sitting") and self.rcfg.get("sit_key"):
            self.press(self.rcfg["sit_key"], "Berdiri (diserang)")
            self._sleep(0.5)
        log.warning("Diserang saat MP habis -> tetap serang (serangan biasa tanpa MP), istirahat nanti")
        self.doing("Lawan monster yang menyerang (MP habis)")
        self.reset_fight()
        self.press(self.tcfg.get("target_key") or "tab", "Pilih monster yang menyerang")
        self._sleep(0.3)

    def _end_rest(self, msg):
        log.info(msg)
        self.rest = None
        self.reset_fight()

    def _rest_step(self, frame, hp, mp, now):
        """One tick of resting: go (walk away) -> check (any monster here?) -> sit -> back."""
        rs, rc = self.rest, self.rcfg
        if rs["phase"] == "go":
            ang = self._away_angle(frame)
            moved, _ = self._walk(frame, ang)
            rs["tries"] += 1
            if moved is not False:
                rs["path"].append(ang)                     # remembered to walk back later
            if len(rs["path"]) >= rs.get("goal", rc["walk_steps"]) or rs["tries"] >= rc["walk_steps"] + 3:
                rs["phase"] = "check"
            return True

        if rs["phase"] == "check":
            key = self.tcfg.get("target_key")
            if key and rs["checks"] < 2:
                self.press(key, "Cek monster dekat tempat istirahat")
                self._sleep(0.4)
                if self.has_target(self.grab()):
                    self.press(self.tcfg.get("clear_target_key") or "esc", "Lepas target")
                    rs["checks"] += 1
                    rs.update(phase="go", tries=0, goal=len(rs["path"]) + 1)
                    log.info("Masih ada monster di dekat sini -> geser sedikit lagi")
                    return True
            self._sit(rs, hp, mp, now)
            return True

        if rs["phase"] == "sit":
            if hp is not None and rs["hp_ref"] is not None:
                if hp < rs["hp_ref"] - 0.05:
                    if rs["sitting"]:
                        self.press(rc["sit_key"], "Berdiri (diserang)")
                    self.rest_block_until = now + 30
                    self._end_rest("Diserang saat duduk -> berdiri & lawan dulu")
                    return True
                rs["hp_ref"] = max(rs["hp_ref"], hp)
            if not rs["sitting"] and (_rose(mp, rs["mp_ref"], 0.01) or (rs.get("need_hp") and _rose(hp, rs["hp_ref0"], 0.01))):
                rs["sitting"] = True
            if not rs["sitting"] and now - rs["sit_at"] > rc["confirm_seconds"]:
                if rs["sit_presses"] < 2:
                    log.info("HP/MP belum naik -> tekan tombol duduk lagi")
                    self.press(rc["sit_key"], "Duduk lagi")
                    rs.update(sit_at=now, mp_ref=mp, hp_ref0=hp, sit_presses=2)
                elif rs["sit_presses"] == 2:
                    log.warning("HP/MP tidak naik setelah duduk. Cek 'Tombol duduk' di Pengaturan. Tetap menunggu.")
                    rs["sit_presses"] = 3
            full = mp is not None and mp >= rc["until"]
            if rs.get("need_hp"):
                full = full and hp is not None and hp >= rc["until"]
            if full or now - rs["sit_start"] > rc["max_minutes"] * 60:
                if rs["sitting"]:
                    self.press(rc["sit_key"], "Berdiri, MP sudah penuh")
                    self._sleep(0.8)
                log.info("HP %s, MP %s -> berdiri", _pct(hp), _pct(mp))
                if rs.get("goto"):
                    log.info("Jalan balik ke tempat mati %s", rs["goto"])
                    rs.update(phase="nav", nav_start=now, nav_fail=0, stuck=0)
                else:
                    log.info("Kembali ke spot berburu")
                    rs["phase"] = "back"
            self._sleep(0.5)
            return True

        if rs["phase"] == "nav":
            return self._nav_step(frame, rs, now)

        # back: retrace the steps in reverse
        if rs["path"]:
            ang = rs["path"].pop() + math.pi
            self._walk(frame, ang)
            return True
        self.rest_block_until = now + 20
        self._end_rest("Lanjut berburu")
        return True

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
        self.rest = None
        self.reset_fight()
        self.death = {"phase": "dialog", "since": now, "clicks": 0, "spot": spot, "map": sig}

    def _death_step(self, frame, hp, now):
        d = self.death
        if d["phase"] == "dialog":
            btns = vision.find_dialog_buttons(frame)
            if btns:
                here, safe = btns
                pt = here if self.dcfg["action"] == "here" else safe
                log.info("Klik '%s'", "Here!" if pt is here else "Safe zone")
                self.click(int(pt[0]), int(pt[1]), "Bangkit (" + ("Here!" if pt is here else "Safe zone") + ")")
                d.update(phase="wait", clicked_at=now, clicks=d["clicks"] + 1)
            elif hp is not None and hp > 0.02 and now - d["since"] > 2:
                d.update(phase="wait", clicked_at=now)          # already alive (dialog gone)
            elif now - d["since"] > 20:
                log.error("Dialog 'Here! / Safe zone' tidak ketemu -> bot berhenti.")
                self.death = None
                return False
            self._sleep(0.8)
            return True

        # wait until HP comes back
        if hp is not None and hp > 0.02:
            self._resurrected(frame, hp, now)
            return True
        if now - d["clicked_at"] > 10:
            if d["clicks"] >= 3:
                log.error("Gagal bangkit setelah 3 kali klik -> bot berhenti.")
                self.death = None
                return False
            d.update(phase="dialog", since=now)
        self._sleep(0.5)
        return True

    def _resurrected(self, frame, hp, now):
        d, self.death = self.death, None
        self.buff_ready_at = [0.0] * len(self.buffs)           # buffs are gone after dying
        self.pot_check = {"hp": None, "mp": None}
        self.reset_fight()
        if self.dcfg["action"] == "here":
            log.info("Bangkit di tempat -> lanjut berburu")
            return
        self._sleep(2.0)                                        # let the safe zone load
        if not self.rcfg.get("sit_key"):
            log.warning("Bangkit di Safe zone, tapi 'Tombol duduk' kosong -> langsung jalan balik.")
        _, mp = self.read_bars(self.grab())
        rs = {"phase": "sit", "path": [], "need_hp": True, "goto": d["spot"], "map": d["map"],
              "started": now}
        if d["spot"] is None:
            log.warning("Koordinat tempat mati tidak terbaca -> setelah penuh, berburu di sekitar Safe zone.")
        self.rest = rs
        if self.rcfg.get("sit_key"):
            self._sit(rs, hp, mp, now)
        else:
            rs.update(phase="nav" if d["spot"] else "back", nav_start=now, nav_fail=0, stuck=0)

    def _nav_step(self, frame, rs, now):
        """Walk back to the place of death (rs['goto']) after resting in the safe zone."""
        self.doing("jalan balik ke tempat mati")
        res = self._nav_move(frame, rs, rs["goto"], self.dcfg["return_tolerance"], now)
        if res == "nocoords":
            self._end_rest("Koordinat tidak terbaca -> berburu di sini saja")
        elif res == "othermap":
            log.error("Safe zone ada di map lain -> tidak bisa jalan balik otomatis. Bot berhenti.")
            self.rest = None
            return False
        elif res == "arrived":
            self._end_rest(f"Sampai di tempat mati {rs['cur']} -> lanjut berburu")
        elif res == "timeout":
            self._end_rest(f"Belum sampai setelah {self.dcfg['nav_max_minutes']:.0f} menit "
                           f"(sisa jarak {rs['dist']:.0f}) -> berburu di sini")
        return True

    # ---------- walking with the world map (W): the game walks there itself, around walls ----------
    MAP_KEY = "w"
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
        """Centre of the red arrow (the character) on the open world map, or None."""
        x0, y0, x1, y1 = self._map_area(frame)
        h, w = frame.shape[:2]
        x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
        if x1 - x0 < 50 or y1 - y0 < 50:
            return None
        hsv = cv2.cvtColor(frame[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
        m = (((hsv[..., 0] < 8) | (hsv[..., 0] > 170)) & (hsv[..., 1] > 120) & (hsv[..., 2] > 120)).astype(np.uint8)
        n, _, st, cen = cv2.connectedComponentsWithStats(m)
        best = None
        for i in range(1, n):
            bw, bh, area = st[i][2], st[i][3], st[i][4]
            if 40 <= area <= 160 and 8 <= bw <= 20 and 8 <= bh <= 20 and (best is None or area > best[0]):
                best = (area, (x0 + bw / 2 + st[i][0], y0 + bh / 2 + st[i][1]))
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
        if not self._map_open(self.grab()):
            self.press(self.MAP_KEY, "Buka world map")
            self._sleep(0.9)
        f = self.grab()
        is_open = self._map_open(f)
        mk = self._map_marker(f) if is_open else None
        if mk is None:
            if is_open:                 # map open, but no arrow on it: close it again
                self.press(self.MAP_KEY, "Tutup world map")
                self._sleep(0.3)
            return False
        now_c = self.coords(f) or cur
        prev = st.get("mk_prev")
        if prev:                        # learn map pixels per map unit from the arrow moving
            dc = math.hypot(now_c[0] - prev[1][0], now_c[1] - prev[1][1])
            dm = math.hypot(mk[0] - prev[0][0], mk[1] - prev[0][1])
            if dc >= 15 and 0.2 < dm / dc < 5:
                self.map_k = dm / dc
        st["mk_prev"] = (mk, now_c)
        k = getattr(self, "map_k", 1.0)
        # the exact spot isn't walkable (water, house, crowd)? try a little beside it on the next clicks
        ox, oy = ((0, 0), (0, 0), (4, 0), (-4, 0), (0, 4), (0, -4))[min(st.get("mw_tries", 0), 5)]
        gx, gy = goal[0] + ox, goal[1] + oy
        tx, ty = mk[0] + (gx - now_c[0]) * k, mk[1] - (gy - now_c[1]) * k   # map y grows upward
        x0, y0, x1, y1 = self._map_area(f)
        tx = min(max(tx, x0 + 4), x1 - 4)       # goal beyond the picture: go as far as the edge first
        ty = min(max(ty, y0 + 4), y1 - 4)
        self.click(int(round(tx)), int(round(ty)), "Klik di world map: jalan ke %s,%s" % tuple(goal))
        self._sleep(0.4)
        self.press(self.MAP_KEY, "Tutup world map")
        self._sleep(0.6)
        if self._map_open(self.grab()):         # W not taken yet: W once more (never Esc: that opens the game Menu)
            self._sleep(0.6)
            if self._map_open(self.grab()):
                self.press(self.MAP_KEY, "Tutup world map")
                self._sleep(0.4)
        return True

    def _nav_move(self, frame, st, goal, tolerance, now, max_minutes=None):
        """Walk toward map coordinates `goal` by clicking it on the world map; waits while the character walks.
        Same results as _click_move ("moving", "arrived", "nocoords", "othermap", "timeout"), which is used
        instead when the world map doesn't work (several clicks without getting closer)."""
        if self._portal_dialog_no(frame):
            return "moving"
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
                return "othermap"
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
                return "othermap"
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
        cur = self.coords(frame) if self.home else None
        if cur is None:
            return 0.0
        return math.hypot(cur[0] - self.home["pos"][0], cur[1] - self.home["pos"][1])

    def _very_far(self, frame):
        """Farther than the hunt-area limit from the spot."""
        if not (self.home and self.acfg.get("enabled", True)) or time.time() < self.home_block_until:
            return False
        cur = self.coords(frame)
        if cur is None:
            return False
        dist = math.hypot(cur[0] - self.home["pos"][0], cur[1] - self.home["pos"][1])
        if dist <= self.acfg["radius"]:
            self._far_logged = False
            return False
        if not getattr(self, "_far_logged", False):
            self._far_logged = True
            log.info("Keluar batas area (jarak %.0f > %.0f) -> jalan balik, hanya lawan monster yang menyerang",
                     dist, self.acfg["radius"])
        return True

    def on_resume(self):
        """Start after a pause: no walk / wait left over from before, and when the player moved the character
        somewhere else during the pause, that new place becomes the hunting spot (the old one could be far
        away -> it walked there for minutes, passing monsters)."""
        self.homing = None
        self.home_block_until = 0.0
        self._after_kill = False
        if not self.home or not self.acfg.get("enabled", True):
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
            tol, radius = self.acfg["tolerance"], self.acfg["radius"]
            if dist > radius:
                log.info("Terlalu jauh dari titik berburu (jarak %.0f) -> balik ke %s", dist, self.home["pos"])
                until, leash = tol, True
            elif after_kill and dist > tol:
                log.info("Tidak ada monster lagi -> balik ke titik berburu %s (jarak %.0f)", self.home["pos"], dist)
                until, leash = tol, False
            else:
                return False
            self.homing = {"nav_start": now, "nav_fail": 0, "stuck": 0, "map": self.home["map"],
                           "until": until, "leash": leash}
        self.doing("balik ke titik berburu %s,%s" % tuple(self.home["pos"]))
        home = tuple(self.home["pos"])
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
            log.info("Sudah dekat titik berburu %s -> cari monster", self.home["pos"])
        elif res == "othermap":
            log.warning("Karakter ada di map lain dari titik berburu -> fitur 'balik ke titik' dimatikan sampai "
                        "titik ditandai ulang.")
            self.home = None
            self.stats["home"] = None
        elif res == "timeout":
            log.warning("Belum sampai ke titik berburu -> berburu di sini dulu, coba lagi nanti.")
            self.home_block_until = now + 60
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
        self.release_stuck_keys(force=True)
        check = getattr(self.io, "typing_active", None)
        if check and check():
            log.warning("Keyboard game sedang masuk ke kotak teks (chat/input aktif) -> tekan Esc")
            self.press("esc", "Tutup kotak chat")
            time.sleep(0.3)
            if check():
                self.io.focus_game()
        self._kb_check_at = time.time() + 2.0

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
        self._keyboard_guard()
        if self.need_focus and self.focus_pt:
            self.click(*self.focus_pt, why="Fokus ke layar game")
            time.sleep(0.2)
        self.need_focus = False

        frame = self.grab()
        if self.captcha.check(frame):           # "Verify Captcha" window open: answer it first
            return True
        hp, mp = self.read_bars(frame)
        self.stats.update(hp=hp, mp=mp)
        self.read_exp(frame)
        now = time.time()
        self._detect_hit(hp, now)
        if self.acfg.get("enabled", True):
            self._track(frame, now)
        if self.death:
            return self._death_step(frame, hp, now)
        if self._dead(hp):
            if self.dcfg["action"] == "stop":
                log.error("Karakter mati -> bot berhenti.")
                return False
            self._start_death(frame, now)
            return True
        self.handle_potions(hp, mp)
        hit = now - getattr(self, "_hit_at", 0.0)
        if self.rest and hit < 1.0 and not self.rest.get("goto"):
            self._fight_back()          # hit while resting / looking for a quiet place: fight, even without MP
            return True
        if self.rest:
            return self._rest_step(frame, hp, mp, now)
        if self._camera_step(frame, now):
            return True
        # MP gone: rest only when nothing is fighting the character (8 s without a hit, no target); without
        # MP the skill key still makes the character hit with its normal attack, standing still just dies
        if hit > 8.0 and self._should_rest(mp, now) and not self.has_target(frame):
            self._start_rest(mp)
            return True
        if self.buffs and self.handle_buffs():
            return True

        if self.has_target(frame):
            self.stats["target"] = True
            now = time.time()
            self._target_seen_at = now
            if self.homing:                     # walking back, a monster got targeted: fight it first
                log.info("Ada monster ditarget saat balik ke titik -> bunuh dulu, balik setelah aman")
                self.homing = None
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
                self._remember_bad_target(frame, mp)
                self.press(self.tcfg.get("clear_target_key") or "esc", "Lepas target yang macet")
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
            # a monster close by always comes first (Tab picks the nearest one, also one that is hitting the
            # character); only when none is in reach does the character walk (one step per tick) back to the
            # spot, so a monster met on the way is fought first too
            after_kill = self._after_kill
            self.doing("Cari monster")
            # dragged very far from the spot (Tab kept picking the next monster further away): walk back and
            # only fight what is hitting the character, until it is back within twice the limit
            # being hit: kill the attacker first, walk back only when nothing has hit for SAFE_AFTER_HIT s
            if self._under_attack(now):
                if self.homing:
                    log.info("Diserang saat balik ke titik -> lawan dulu monster yang menyerang, balik setelah aman")
                    self.homing = None
                self.doing("Diserang -> cari penyerang")
                if self.acquire_target(frame):
                    self.find_failures = 0
                self._sleep(self.cfg["timing"].get("tick", 0.15))
                return True
            # the monster being fought comes first: walk back only when no monster was targeted for HOME_QUIET s,
            # none was lost with HP left in the last LOST_GRACE s, and Tab finds nothing now. A target bar
            # missing for a moment (monster behind something, lost target, a kill counted too early) used to
            # open the world map right away, leaving a monster that was still alive
            quiet = (now - getattr(self, "_target_seen_at", 0.0) >= HOME_QUIET
                     and now - getattr(self, "_lost_at", 0.0) >= LOST_GRACE)
            far = self._very_far(frame)
            if far and quiet and self._home_dist(frame) > FAR_LEASH * self.acfg["radius"]:
                if self._home_check(frame, now, after_kill=True):      # dragged very far: back first
                    self._after_kill = False
                    self._sleep(self.cfg["timing"].get("tick", 0.15))
                    return True
            if self.acquire_target(frame):
                if self.homing:
                    log.info("Ada monster di dekat -> hajar dulu, lanjut balik ke titik setelahnya")
                    self.homing = None
                self._after_kill = False
                self.find_failures = 0
            elif not quiet and not self.homing:
                self.doing("Cek monster di sekitar sebelum balik ke titik")    # wait a moment, Tab again
            elif self._home_check(self.last_frame, time.time(),
                                  after_kill=after_kill or far or self.homing is not None):
                self._after_kill = False           # no monster in reach -> one step back to the spot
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
        """Reason to give up on the current target, or None."""
        if now - self.target_since > self.tcfg.get("max_time_per_target", 25):
            return "Target terlalu lama -> ganti target"
        if not self.tcfg.get("anti_stuck", True):
            return None
        thp = self.target_hp(frame)
        if self.target_low is None or thp < self.target_low - 0.01:
            self.target_low, self.target_progress_at = thp, now
            return None
        limit = self.tcfg.get("stuck_seconds", 10)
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

    # ---------- auto calibration ----------
    def auto_calibrate(self) -> dict:
        """Find HP/MP bars (top-left) and the target HP bar (press Tab, look top-center)."""
        frame = self.grab()
        h, w = frame.shape[:2]
        red = [[[0, 120, 100], [10, 255, 255]], [[170, 120, 100], [180, 255, 255]]]
        blue = [[[95, 120, 100], [130, 255, 255]]]

        hp = vision.find_bars(frame, red, (0, 0, min(500, w), min(300, h)))
        if not hp:
            raise RuntimeError("Bar HP tidak ketemu. Pastikan sudah masuk game & karakter terlihat.")
        hp = list(hp[0])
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
        length = max(hp[2], mp[2] if mp else 0)
        if same_place(old_reg.get("hp_bar"), hp):
            length = max(length, old_reg["hp_bar"][2] + 2)
        hp[2] = length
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

        # target bar: select a monster and look for a new red bar in the top-center area
        self.io.click(*cal["focus_click"])
        time.sleep(0.2)
        area = (w // 3, 0, w // 3, min(220, h))
        for _ in range(4):
            self.press(self.tcfg.get("target_key") or "tab")
            time.sleep(0.8)
            bars = vision.find_bars(self.grab(), red, area)
            if bars:
                cal["regions"]["target_bar"] = inset(bars[0])
                cal["colors"]["target_bar"] = vision.derive_hsv_ranges(self.last_frame, cal["regions"]["target_bar"])
                break
        if not cal["regions"]["target_bar"]:
            raise RuntimeError("Bar HP monster tidak ketemu. Pastikan ada monster di dekat karakter.")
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


def _rose(now_val, ref, by=0.02):
    return now_val is not None and ref is not None and now_val > ref + by


def _pct(v):
    return f"{v * 100:.0f}%" if v is not None else "?"


def inset(b, px=1):
    x, y, w, h = b
    return [x + px, y + px, w - 2 * px, h - 2 * px]
