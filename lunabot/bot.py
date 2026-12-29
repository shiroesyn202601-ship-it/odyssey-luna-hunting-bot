"""Logika berburu. Satu panggilan step() = cek HP/MP -> potion -> terus menyerang atau cari target baru.

Kelas HuntingBot dirakit dari mixin di modul sejajar (bot_targeting, bot_recover, bot_map, bot_calibrate);
konstanta/impor/helper bersama ada di bot_common. Pemecahan saja: perilaku tidak berubah."""
from .bot_common import *          # noqa: F401,F403
from .bot_calibrate import CalibrateMixin
from .bot_map import MapMixin
from .bot_recover import RecoverMixin
from .bot_targeting import TargetingMixin


class HuntingBot(TargetingMixin, RecoverMixin, MapMixin, CalibrateMixin):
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
        self._clear_target_on_start = False   # on start/resume: drop a leftover target once before hunting
        self._leash_off_until = 0.0     # balik ke titik nyangkut -> lawan monster di sekitar sampai waktu ini
        self._ua_fail = 0               # Tab gagal berturut-turut saat "diserang" (lihat UA_TAB_TRIES)
        self._hit_pending = False       # HP turun 1x; "kena pukul" baru dihitung kalau bacaan berikutnya juga turun
        self._far_logged_at = 0.0
        self._map_tick_at = 0.0
        self._map_diag_at = 0.0
        self.map_k = 1.0                # world-map pixels per map unit (1 px = 1 unit, measured); refined from moves
        self.map_k_learned = True       # the 1.0 is measured on several maps: no short "bootstrap" clicks needed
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
        # only enabled skills rotate; keep each one's number = its row in the Skill list (1-based), so the
        # overlay can say "Serang skill [5]" using the row the user sees, not its place among enabled ones
        self.skills, self.skill_nums = [], []
        for idx, s in enumerate(cfg.get("skills") or []):
            if s.get("enabled", True) and s.get("key"):
                self.skills.append(s)
                self.skill_nums.append(idx + 1)
        self.skill_ready_at = []        # keep each skill's running cooldown, but re-time it to the (maybe changed)
        for s in self.skills:           # cooldown so lowering the number brings a long cooldown forward at once
            ready = old_skill.get(s["key"], 0.0)
            if ready and s["key"] in old_skill_cd:
                ready = ready - old_skill_cd[s["key"]] + float(s.get("cooldown", 1.0))
            self.skill_ready_at.append(ready)
        self._skill_rot = 0             # posisi rotasi skill berjalan (0 = skill ke-1); reset tiap monster baru
        # pemantau skill TERPISAH (cuma info: catat release & cooldown di overlay sendiri; tak sentuh nyerang)
        if not hasattr(self, "skill_mon"):
            self.skill_mon = skill_monitor.SkillMonitor()
        self.skill_mon.configure(self.skills, self.skill_nums, cal.get("hotbar"))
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
        self._buff_active_since = [0.0] * len(self.buffs)   # first time its icon was seen still on (0 = not)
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
        self.target_progress_at = None  # last time that HP went down (reset by "keep hitting" too)
        self.target_hit_at = None       # last time that HP REALLY went down (for the hard give-up, HARD_STUCK)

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
        # record each change of what the bot is busy with (numbers stripped: a countdown is not a change)
        norm = re.sub(r"\d+", "#", text or "")
        if norm != getattr(self, "_doing_norm", None):
            self._doing_norm = norm
            self._record("·", "status: " + (text or "-"))

    def _note(self, what, why):
        """Remember a key / click for the chat-like list over the game. The same one again right after
        (Tab every tick while looking for monsters) only counts up, so it doesn't push everything out.
        Every entry is also written to diagnostik/aktivitas*.log (see _record), to look back at later."""
        why = why or self.activity
        last = self.actions[-1] if self.actions else None
        if last and last[1] == what and last[2] == why:
            self.actions[-1] = (time.time(), what, why, last[3] + 1)
            self._rec_repeat = (last[3] + 1, time.time())
        else:
            self.actions.append((time.time(), what, why, 1))
            self._record(what, why)
        if what == "✖":
            self._snap_fail(why)

    def _record(self, what, why):
        """One line in the activity record (diagnostik/aktivitas*.log): [key / mark] what it was for. A line that
        was repeated (x5 Tab) gets a short "diulang" line when the next different one comes. Never raises."""
        try:
            act = diag.activity_logger()
            rep = getattr(self, "_rec_repeat", None)
            if rep:
                act.info("    ↳ diulang x%d (terakhir %s)", rep[0], time.strftime("%H:%M:%S", time.localtime(rep[1])))
                self._rec_repeat = None
            act.info("[%s] %s", what, why)
        except Exception:
            pass

    def _snap_fail(self, why):
        """A failure (✖): keep a picture of the game at that moment (diagnostik/aktivitas/), at most one every
        20 s and the newest 40, so what went wrong can be seen afterwards."""
        now = time.time()
        if now < getattr(self, "_snap_at", 0.0) or self.last_frame is None:
            return
        self._snap_at = now + 20
        try:
            safe = re.sub(r"[^A-Za-z0-9]+", "-", why)[:40].strip("-")
            diag.save("gagal-%s-%s.png" % (time.strftime("%Y%m%d-%H%M%S"), safe), self.last_frame, sub="aktivitas")
            old = sorted(diag.dir_for("aktivitas").glob("gagal-*.png"))
            for f in old[:-40]:
                f.unlink()
        except Exception:
            pass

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
        self.last_frame_at = time.time()        # when this picture was taken (cooldown timing uses it)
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
        base = (self._cal_size or old)[0]
        dw2 = (w - base) // 2 - (old[0] - base) // 2      # same rounding as to_cal_space (no 1 px drift)
        tb = self.regions.get("target_bar")
        if tb:
            self.regions["target_bar"] = [tb[0] + dw2] + list(tb[1:])
        if self.char:
            self.char = [self.char[0] + dw2, int(self.char[1] * h / old[1])]
        self.coord_anchor = None
        self._coord_last = self._coord_pend = self._coord_cache = None
        self._reset_map_model("ukuran layar game berubah")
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
                diag.save("nama-karakter-terbaca.png", area)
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
        # always the fixed orange: a per-session derived colour was unreliable (read blue when EXP was low ->
        # the bar then showed 100%). This also repairs old configs that stored that wrong (blue) colour.
        value = vision.bar_ratio(frame, reg, vision.EXP_COLORS)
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
            vis = frame.copy()
            for name, color in (("hp_bar", (0, 0, 255)), ("mp_bar", (255, 128, 0)), ("exp_bar", (0, 200, 255))):
                reg = self.regions.get(name)
                if reg:
                    x, y, w, h = (int(v) for v in reg)
                    cv2.rectangle(vis, (x, y), (x + w, y + h), color, 1)
            diag.save("kalib-vitals.png", vis)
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
        bars = [b for b in bars if 6 <= b[3] <= self.TBAR_MAX_H and b[2] <= self.TBAR_MAX_W]
        if not bars:
            return None
        reg = inset(bars[0])
        try:
            cols = vision.derive_hsv_ranges(frame, reg)
        except ValueError:
            cols = self.TARGET_RED
        return reg, cols

    def _target_bar_left(self, frame):
        """(x, y, w, h) of the monster's red HP bar as it shows now (any HP: its LEFT edge is where the bar
        starts), found near the calibrated bar's row in the top-centre of the screen; None when not seen.
        The digits over the bar are bridged so they don't cut it in pieces."""
        reg = self.regions.get("target_bar")
        H, W = frame.shape[:2]
        y0 = max(0, (reg[1] - 25) if reg else 0)
        y1 = min(H, (reg[1] + reg[3] + 25) if reg else min(220, H))
        x0, x1 = W // 4, W * 3 // 4
        cols = self.colors.get("target_bar") or self.TARGET_RED
        mask = vision.color_mask(frame[y0:y1, x0:x1], cols)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 11), np.uint8))
        best = None
        for c in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
            x, y, w, h = cv2.boundingRect(c)
            # the monster HP bar is a thin strip (~8-12 px high, ~170 px long when full). Bigger blobs are red
            # things merged together (seen: 280x17 -> box saved wide and too low), tiny ones damage numbers
            if not (6 <= h <= self.TBAR_MAX_H and 12 <= w <= self.TBAR_MAX_W and w >= 3 * h):
                continue
            if reg and abs((y0 + y) - reg[1]) > 12:
                continue
            if best is None or w * h > best[2] * best[3]:
                best = (x0 + x, y0 + y, w, h)
        return best

    def _check_target_bar(self, frame, now, force=False):
        """The calibrated monster-HP-bar box must start where the bar really starts. A box shifted to the right
        (seen: x 686 while the bar starts at 579) reads a full bar as 37 % and NO bar once the monster is below
        that -> "dead", the bot Tab-ed to another monster while this one still lived. Checked every few
        seconds while a target is shown (and right after a Tab that showed nothing); twice the same shift ->
        the box is moved, saved to the calibration and reported."""
        reg = self.regions.get("target_bar")
        if not reg or (not force and now < getattr(self, "_tbar_check_at", 0.0)):
            return False
        self._tbar_check_at = now + 3.0
        bar = self._target_bar_left(frame)
        if not bar:
            return False
        x, y, w, h = bar
        if abs(x - reg[0]) <= 4 and x + w <= reg[0] + reg[2] + 6:
            self._tbar_shift = []
            return False
        # the same left edge must be seen several checks in a row (a passing red thing -- damage numbers,
        # another bar -- moves or goes away); seen before: the box jumped to x 835 / 413 / 387 and back
        seen = [s for s in (getattr(self, "_tbar_shift", None) or []) if abs(s[0] - x) <= 3 and abs(s[1] - y) <= 3]
        seen.append((x, y, w, h))
        self._tbar_shift = seen
        if len(seen) < self.TBAR_CONFIRM:
            return False
        # keep the box's own length unless a (nearly) full bar is seen now: a damaged monster shows a short bar
        full_w = max(s[2] for s in seen)
        new_w = full_w - 2 if full_w >= 0.9 * reg[2] else int(reg[2])
        new_h = max(4, min(int(h) - 2, self.TBAR_MAX_H - 2))
        new = [int(x) + 1, int(y) + 1, int(new_w), new_h]
        log.warning("Letak bar HP monster melenceng (%s, bar sebenarnya mulai x=%d) -> diperbaiki jadi %s untuk "
                    "sesi ini (tidak disimpan ke kalibrasi bersama; klik Kalibrasi di dekat monster supaya permanen).",
                    reg, x, new)
        self._note("✔", "Letak bar HP monster diperbaiki otomatis (sesi ini)")
        self.regions["target_bar"] = new
        self._tbar_shift = []
        # NOT saved: a wrong fix written to the shared calibration.yaml spread to every window (each with its
        # own game size), which then "fixed" it back -> the box drifted further on every start
        return True

    TBAR_MAX_H = 16         # monster HP bar: thin strip
    TBAR_MAX_W = 220        # ~170 px long when full
    TBAR_CONFIRM = 3        # checks in a row (3 s apart) with the same left edge before the box is moved

    def to_cal_space(self, reg):
        """A centred region (monster HP bar) in this frame's pixels -> the calibration's screen size, undoing
        _adapt. Saved calibrations must use that size: they are shared by windows of different game sizes."""
        cs, fs = self._cal_size, self._frame_size
        if not reg or not cs or not fs or tuple(cs) == tuple(fs):
            return list(reg) if reg else reg
        return [int(reg[0]) - (fs[0] - cs[0]) // 2] + list(reg[1:])

    def to_cal_point(self, pt):
        """The character point in this frame's pixels -> the calibration's screen size (undoing _adapt)."""
        cs, fs = self._cal_size, self._frame_size
        if not pt or not cs or not fs or tuple(cs) == tuple(fs):
            return list(pt) if pt else pt
        return [int(pt[0]) - (fs[0] - cs[0]) // 2, int(round(pt[1] * cs[1] / fs[1]))]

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
            log.info("✔ Potion %s berhasil: %.0f%% -> %.0f%%", kind.upper(), chk[0] * 100, value * 100)
            if self.pot_empty[kind]:
                log.info("Potion %s ada lagi.", kind.upper())
            self.pot_miss[kind], self.pot_empty[kind] = 0, False
            return
        self.pot_miss[kind] += 1
        log.info("✖ Potion %s tidak terasa: bar tetap %.0f%% (%dx berturut-turut; habis? / cooldown?)",
                 kind.upper(), value * 100, self.pot_miss[kind])
        if self.pot_miss[kind] >= self.rcfg["potion_fail_count"] and not self.pot_empty[kind]:
            self.pot_empty[kind] = True
            self.pot_recheck_at[kind] = now + self.rcfg["potion_recheck"]
            log.warning("Potion %s sepertinya habis (%d x minum, bar tak naik).",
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
    BUFF_MIN_STD = 30               # a real icon has contrast; less = grabbed while fading in
    BUFF_MIN_SHARP = 4500           # Laplacian variance; less = blurry (mid fade-in)
    BUFF_DUP_SIM = 0.85             # this similar to another buff's icon = the wrong icon was grabbed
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
                if im is None:
                    continue
                g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
                bad = self._buff_icon_bad(g, tpl)
                if bad:                     # captured mid fade-in / same picture as another buff -> learn again
                    log.info("Ikon buff [%s] yang tersimpan %s -> dibuang, dipelajari ulang saat buff dipasang",
                             b["key"], bad)
                    try:
                        p.unlink()
                    except Exception:
                        pass
                    continue
                tpl[b["key"]] = g
        return tpl

    @classmethod
    def _buff_icon_bad(cls, g, others):
        """Why a learned icon picture is unusable, or "" if it is fine: too flat / blurry (grabbed while the
        icon was still fading in) or (almost) the same picture as another buff's icon."""
        if g is None or g.size == 0:
            return "kosong"
        std = float(g.std())
        sharp = float(cv2.Laplacian(g, cv2.CV_64F).var())
        if std < cls.BUFF_MIN_STD or sharp < cls.BUFF_MIN_SHARP:
            return "buram (tertangkap saat ikon baru muncul)"
        for k, o in (others or {}).items():
            if o is None or o.shape != g.shape:
                continue
            if float(cv2.matchTemplate(g, o, cv2.TM_CCOEFF_NORMED).max()) >= cls.BUFF_DUP_SIM:
                return "sama dengan ikon buff [%s]" % k
        return ""

    def _buff_bar(self, frame):
        """(x, y, w, h) of the buff-icon grid and one icon's size, from the HP bar: the grid sits just
        right of and a little above the HP/MP bars (8 icons per row, up to 4 rows). None if no HP bar yet."""
        if frame is None:
            return None
        ov = self.regions.get("buff_bar")           # override kalibrasi manual (inspektur): pakai langsung kalau ada
        if ov and len(ov) >= 4:
            bx, by, bw, bh = (int(round(v)) for v in ov[:4])
            cell = bw / 8.4
            H, W = frame.shape[:2]
            bx = max(0, bx); by = max(0, by)
            bw = min(bw, W - bx); bh = min(bh, H - by)
            if bw < cell or bh < cell:
                return None
            return (bx, by, bw, bh), cell
        hp = self.regions.get("hp_bar")
        if not hp:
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
        best = float(cv2.matchTemplate(g, tpl, cv2.TM_CCOEFF_NORMED).max())
        if best < self.BUFF_MATCH_THRESH:   # top row of the grid may be cut by the screen edge
            part = tpl[int(tpl.shape[0] * 0.3):]
            if part.shape[0] >= 8:
                best = max(best, float(cv2.matchTemplate(g, part, cv2.TM_CCOEFF_NORMED).max()))
        return best >= self.BUFF_MATCH_THRESH

    def _learn_buff_icon(self, key, before, bar):
        """A buff was just cast: the icon that appeared is the change between the before/after buff-bar crops.
        Crop a cell-sized picture of it and keep it (in memory + on disk) as this buff's icon."""
        if before is None or bar is None or key in self._buff_tpl:
            return False
        why = "ikon baru tidak terlihat"
        for attempt in range(3):            # the icon fades in: if the grab is still blurry, look again a bit later
            if attempt:
                self._sleep(0.6)
            icon = self._grab_new_buff_icon(before, bar)
            if icon is None:
                continue
            g = cv2.cvtColor(icon, cv2.COLOR_BGR2GRAY)
            others = {k: v for k, v in self._buff_tpl.items() if k != key}
            why = self._buff_icon_bad(g, others)
            if not why:
                break
        else:
            log.info("Buff [%s]: ikonnya belum bisa dipelajari (%s) -> dicoba lagi saat dipasang berikutnya", key, why)
            return False
        self._buff_tpl[key] = g
        d2 = self._buff_dir()
        if d2:
            try:
                d2.mkdir(parents=True, exist_ok=True)
                cv2.imwrite(str(d2 / (self._buff_key_file(key) + ".png")), icon)
            except Exception:
                pass
        log.info("✔ Buff [%s] dipasang, ikonnya dipelajari", key)
        return True

    def _grab_new_buff_icon(self, before, bar):
        """The cell-sized picture of the icon that appeared since `before` (BGR), or None."""
        after, _ = self._buff_region(self.grab())
        if after is None or after.shape != before.shape:
            return None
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
            return None
        cx, cy = best[1], best[2]
        x0 = max(0, min(after.shape[1] - c, cx - c // 2))
        y0 = max(0, min(after.shape[0] - c, cy - c // 2))
        return after[y0:y0 + c, x0:x0 + c].copy()

    def _save_buff_diag(self, frame, bar):
        """Diagnostic: the whole frame with the buff-bar box drawn on it (throttled), so the region can be
        checked against a real screenshot. Saved to the project root (survives rebuilds), like the others."""
        now = time.time()
        if now < self._buff_diag_at:
            return
        self._buff_diag_at = now + 10.0
        try:
            (bx, by, bw, bh), _ = bar
            vis = frame.copy()
            cv2.rectangle(vis, (bx, by), (bx + bw, by + bh), (0, 0, 255), 2)
            diag.save("kalib-buff.png", vis)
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
        self._verify_buffs(now)
        if fighting:                    # buffs only before a fight / after a kill, never in the middle of one
            if any(now >= t for t in self.buff_ready_at) and not getattr(self, "_buff_wait_logged", False):
                self._buff_wait_logged = True
                log.info("Buff ditunda -> bunuh monster dulu")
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
                    # Still showing -> don't recast, but we do NOT know how much of it is left (it may run out in a
                    # few seconds) -> look again soon instead of waiting a whole interval (which left the
                    # character without the buff for up to one interval after a restart). Safety cap: a buff
                    # can't stay on longer than one interval past the first sighting -> then cast anyway
                    # (guards against an icon that is mistaken for another one forever).
                    since = self._buff_active_since[i] or now
                    iv_full = float(b.get("interval", 300))
                    if now - since < iv_full and self._buff_is_active(fr, self._buff_tpl[b["key"]]):
                        if not self._buff_active_since[i]:
                            log.info("Buff [%s] masih aktif -> tidak dipasang ulang; dicek lagi tiap %.0f dtk "
                                     "sampai ikonnya hilang", b["key"], BUFF_RECHECK)
                        self._buff_active_since[i] = since
                        self.buff_ready_at[i] = now + BUFF_RECHECK
                        self._buff_done[i] = False          # next look is again an "is it still active?" check
                        continue                            # nothing pressed -> other buffs / the hunt go on
                    if self._buff_active_since[i]:
                        log.info("Ikon buff [%s] sudah hilang -> dipasang sekarang", b["key"])
                    self._buff_active_since[i] = 0.0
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
                if b["key"] in self._buff_tpl and not learn:     # icon known: check it appeared (result)
                    self.__dict__.setdefault("_buff_verify", []).append((b["key"], time.time()))
                self.buff_ready_at[i] = now + float(b.get("interval", 300))
                self.stats["buffs"] += 1
                if learn:               # first cast of a new buff: let its icon appear, then learn it
                    self._sleep(BUFF_LEARN_SETTLE)
                    if not self._learn_buff_icon(b["key"], before, bar_geom):
                        self._buff_done[i] = False      # not learned -> try again at its next cast
                if use_pre:             # the self-select is dropped right after (no extra wait: the buff fires on
                    self.reset_fight()  # the keypress; which monster comes next is up to the hunting rules)
                    if self.has_target(self.grab()):
                        self.press(self.tcfg.get("clear_target_key") or "esc", "Lepas pilihan diri sendiri")
                self._action_done()     # only ONE "Jeda antar skill/buff" gap between buffs, not two
                return True             # one buff per tick, so potions are still checked in between
        return False

    def _verify_buffs(self, now):
        """Report each buff cast: did its (learned) icon show up in the buff bar within a few seconds?"""
        pend = getattr(self, "_buff_verify", None)
        if not pend or self.last_frame is None:
            return
        keep = []
        for key, t in pend:
            if now - t < 1.2:
                keep.append((key, t))
                continue
            tpl = self._buff_tpl.get(key)
            if tpl is None:
                continue                      # icon dropped meanwhile (being relearned)
            miss = self.__dict__.setdefault("_buff_miss", {})
            if self._buff_is_active(self.last_frame, tpl):
                log.info("✔ Buff [%s] berhasil (ikon muncul)", key)
                miss.pop(key, None)
            elif now - t < 6.0:
                keep.append((key, t))         # not yet: look again on the next ticks
            else:
                miss[key] = miss.get(key, 0) + 1
                if miss[key] == 1:            # most likely the learned picture is wrong, not the buff
                    log.info("Buff [%s]: ikon yang dipelajari tidak ditemukan di bar buff -> ikon dipelajari ulang "
                             "saat buff ini dipasang berikutnya", key)
                    self._forget_buff_icon(key)
                else:
                    log.warning("✖ Buff [%s] gagal? ikonnya tidak muncul (MP kurang / tombol salah / sedang cast)",
                                key)
                    self._note("✖", "Buff [%s] tidak terpasang?" % key)
        self._buff_verify = keep

    def _forget_buff_icon(self, key):
        """Drop a (wrong) learned icon: the next cast of this buff learns it again."""
        self._buff_tpl.pop(key, None)
        d = self._buff_dir()
        if d:
            try:
                (d / (self._buff_key_file(key) + ".png")).unlink()
            except Exception:
                pass
        for i, b in enumerate(self.buffs):
            if b["key"] == key:
                self._buff_done[i] = False

    def _still_alive(self, last_hp):
        """The monster's HP bar went away while it still had some HP (last_hp): dead, or only gone for a moment?
        Looks twice more; still gone -> Tab once: the SAME monster (same name, about the same HP) comes back =
        alive, keep fighting it. Otherwise it died (a monster Tab picked meanwhile stays selected for the next
        fight, except outside the hunting area: there it is let go, the walk back comes first)."""
        line0 = getattr(self, "_fight_line", None)
        g0 = avoid.grey(line0) if line0 is not None else None

        def same(f):
            if not self.has_target(f):
                return False
            if g0 is not None and not avoid.same_name(g0, avoid.grey(self._target_line(f))):
                return False
            return abs(self.target_hp(f) - last_hp) <= 0.12
        for _ in range(2):                          # the bar blinked (hit animation / knock-back)?
            time.sleep(0.15)
            f = self.grab()
            if not self.has_target(f) and self._check_target_bar(f, time.time(), force=True):
                f = self.grab()                     # the box was off: the bar is still there -> alive
                if self.has_target(f):
                    log.info("Bar HP monster masih ada (kotak bar dibetulkan) -> belum mati, serang terus")
                    return True
            if same(f):
                log.info("Bar HP monster hilang sesaat (HP %d%%) -> belum mati, serang terus", round(last_hp * 100))
                return True
        if not self.tcfg.get("target_key"):
            return False
        self.press(self.tcfg["target_key"], "Cek: monster tadi (HP %d%%) masih hidup?" % round(last_hp * 100))
        time.sleep(0.25)
        f = self.grab()
        if same(f):
            log.info("Monster tadi masih hidup (HP %d%%) -> dipilih lagi, serang terus", round(last_hp * 100))
            self._note("✔", "Monster belum mati (HP %d%%) -> lanjut serang" % round(last_hp * 100))
            return True
        if self.has_target(f) and self._anchored(time.time()):
            d = self._home_dist(f)
            if d is not None and d > self.acfg["radius"]:
                self.press(self.tcfg.get("clear_target_key") or "esc", "Lepas: di luar area, balik ke titik dulu")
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
            self._skill_rot = 0             # monster baru -> rotasi skill mulai lagi dari skill 1
        self.was_targeting = True
        self._last_thp = self.target_hp(f)
        self.use_skill()

    def use_skill(self):
        """Skills are cast in turn: skill 1, 2, 3 ... up to the last, then back to skill 1, over and over on
        the SAME monster until it dies (the rotation restarts at skill 1 for every new monster, see _engage /
        the hunting loop). A skill still on cooldown when its turn comes is skipped so the rotation never
        stalls; with one skill it just repeats. The overlay shows which skill in the line was pressed."""
        now = time.time()
        n = len(self.skills)
        if not n:
            self._sleep(0.2)
            return
        start = getattr(self, "_skill_rot", 0) % n
        for off in range(n):                # scan forward from the current spot, wrapping round, for a ready one
            i = (start + off) % n
            if now >= self.skill_ready_at[i]:
                s = self.skills[i]
                self._wait_action_gap()
                self.press(s["key"], "Serang skill [%d]" % self.skill_nums[i])
                self.skill_mon.note_press(self.skill_nums[i], time.time())    # exact start of its cooldown
                self._skill_at = time.time()
                self.skill_ready_at[i] = time.time() + float(s.get("cooldown", 1.0))
                self._skill_rot = i + 1     # next attack continues from the next skill in line (wraps to 1)
                self._action_done()         # next key waits only the "Jeda antar skill/buff" gap
                return
        self._sleep(0.2)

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
        # the input clock below counts ALL Windows input (typing in another program too): only count it when
        # Windows sends the keyboard to the game itself, else a text box left open in the game + the player
        # using the PC for something else parked the bot in this wait forever
        hwnd = getattr(self.io, "hwnd", None)
        if hwnd:
            try:
                from .embed import has_focus
                if not has_focus(hwnd):
                    return False
            except Exception:
                pass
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
            log.warning("HP %.0f%% saat chat -> tutup chat, minum potion dulu", hp * 100)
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
            log.info("Pemain chat -> skill/klik ditahan sampai %g dtk tanpa ketikan", CHAT_IDLE)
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
        """Run one iteration. Returns False when the bot must stop (e.g. character died). A slow iteration while
        walking (the bot can't notice "arrived" in between) is written to the activity record."""
        t0 = time.time()
        walking = bool(self.homing)
        self._tp, self._tp_at = {}, t0
        ok = self._step()
        dt = time.time() - t0
        if walking and dt > 1.5:
            self._prof("sisa")
            top = sorted(self._tp.items(), key=lambda kv: -kv[1])[:4]
            self._record("⏱", "tick lambat saat jalan: %.1f dtk (status: %s) -> %s" % (
                dt, self.activity or "-", ", ".join("%s %.1f" % kv for kv in top if kv[1] >= 0.1)))
        return ok

    def _prof(self, name):
        """Time since the previous mark goes to section `name` (only to tell which part of a slow tick was slow)."""
        now = time.time()
        tp = getattr(self, "_tp", None)
        if tp is not None:
            tp[name] = tp.get(name, 0.0) + now - getattr(self, "_tp_at", now)
        self._tp_at = now

    def _step(self) -> bool:
        if not self.io.is_ready():
            self.need_focus = True
            time.sleep(0.3)
            return True
        frame = self.grab()
        self._prof("ambil layar")
        if self.captcha.check(frame):           # "Verify Captcha" window open: answer it FIRST, before the
            return True                         # chat check -- the captcha input box also grabs the game's
            #                                     keyboard (typing_active), which must never be taken for the
            #                                     player chatting (that would park the bot in a 20 s wait and
            #                                     leave the captcha unanswered). Running it first also keeps
            #                                     captcha.open fresh for player_chatting() below.
        self._prof("captcha")
        if self._chat_hold():
            return True
        self._keyboard_guard()
        self._prof("cek chat/keyboard")
        if self.need_focus and self.focus_pt:
            self.click(*self.focus_pt, why="Fokus ke layar game")
            time.sleep(0.2)
        self.need_focus = False

        frame = self.grab()
        self._prof("ambil layar")
        if self.captcha.check(frame):           # look again: the window may have opened during the steps above
            return True
        # Start / resume: a target bar left selected from before (stale, or the one fought before the pause) would
        # make the bot dump skills into it before ever pressing Tab -> drop it once so hunting begins clean with a
        # fresh Tab. Only when a target is actually showing; otherwise just clear the flag and carry on.
        if self._clear_target_on_start:
            self._clear_target_on_start = False
            if self.has_target(frame):
                self.press(self.tcfg.get("clear_target_key") or "esc", "Mulai berburu: lepas target lama dulu")
                self.was_targeting = False
                self._last_thp = 0.0
                self._fight_line = self._fight_frame = None
                self._sleep(0.2)
                return True
        if self._home_pending and not self.home and not self.death:
            self.mark_home(frame)               # coordinates weren't readable at Start: record the spot now
        hp, mp = self.read_bars(frame)
        self.stats.update(hp=hp, mp=mp)
        self.read_exp(frame)
        self._prof("captcha")
        self.read_vitals_text(frame)        # exact HP/MP numbers + EXP % from the HUD text (OCR, throttled)
        self._prof("baca HP/MP/EXP")
        now = time.time()
        self.skill_mon.observe(frame, getattr(self, "last_frame_at", None) or now)      # pemantau TERPISAH: cuma catat release/cooldown skill (info)
        self._detect_hit(hp, now)
        self._prof("pantau skill")
        if self.acfg.get("enabled", True):
            self._track(frame, now)
        self._prof("lacak posisi")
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
        self._prof("potion/jeda/kamera")
        walking = bool(self.homing) or bool(self.brk and self.brk.get("phase") == "home")
        if self.buffs and not walking and self.handle_buffs(fighting=self.has_target(frame)):
            return True

        if self.has_target(frame) and self._check_target_bar(frame, time.time()):
            frame = self.grab()                     # box moved: read the monster's HP again with the right box
        if self.has_target(frame):
            self.stats["target"] = True
            now = time.time()
            self._target_seen_at = now
            if self.homing:
                # returning to spot (leash=True) + target just appeared (not yet attacked) + not being attacked
                # → ESC to release, keep walking back; don't interrupt the return for a bystander monster.
                # BUT when the return is stuck (can't get closer: map scale unlearnable / path blocked) releasing
                # every monster forever is the "ga mau cari monster lagi" loop the user sees -> fight them instead.
                stuck = self._return_stuck(now) or now < self._leash_off_until
                if (not self.was_targeting and self.homing.get("leash") and not self._under_attack(now)
                        and not stuck):
                    log.info("Monster lain muncul saat balik (bukan penyerang) -> ESC, lanjut balik")
                    self.press(self.tcfg.get("clear_target_key") or "esc", "Lepas monster, lanjut balik ke titik")
                    self._sleep(0.2)
                    return True
                if stuck:
                    # clear the monsters around for a short while before trying to return again (avoids re-waiting
                    # the whole stuck timeout after every kill when truly surrounded)
                    self._leash_off_until = now + 20
                    log.info("Balik ke titik nyangkut -> lawan monster di sini dulu (jangan ESC terus)")
                    self._walk_done("stop", "nyangkut, lawan monster di sekitar dulu")
                elif self.homing.get("roam"):
                    self._walk_done("ok", "ketemu monster di jalan")
                else:
                    log.info("Monster dilawan saat jalan -> bunuh dulu, lanjut setelahnya")
                    self._walk_done("stop", "monster dilawan dulu")
            if now >= getattr(self, "_avoid_check_at", 0.0):
                # a monster on the avoid list is never fought, also when it got targeted another way than the
                # bot's Tab (clicked by the player, added with "+ Tambah" while fighting it, picked by the game)
                self._avoid_check_at = now + 0.5
                if self._is_bad_target(frame):
                    log.info("Target ada di daftar hindari -> lepas, cari lain")
                    self.press(self.tcfg.get("clear_target_key") or "esc", "Lepas monster yang dihindari")
                    self.target_since = self.target_low = self.target_progress_at = self.target_hit_at = None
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
                        msg = (f"{self._no_damage} monster berturut-turut tanpa damage -> skill tak keluar? "
                               "Cek baris skill di game (halaman hotbar?) & tombol di tab Skill")
                        log.warning(msg)
                        self._note("⚠", "Skill tidak kena! Cek baris skill (halaman 1?) / tombolnya")
                # hard limit: no damage at all for HARD_STUCK s -> let go whatever the reason (not avoided because
                # it was killed before, or MP empty): it used to be hit forever behind a wall = "bot diam"
                hard = self.target_hit_at is not None and now - self.target_hit_at > HARD_STUCK
                if not hard and not self._remember_bad_target(frame, mp):
                    # not on the avoid list: a target is only let go when it is avoided (or for a buff) -> keep
                    # hitting it, check again after the same time
                    log.info("%s -> tidak dihindari, serang terus sampai mati", reason.split(" -> ")[0])
                    self.target_progress_at = now
                    self.use_skill()
                    return True
                if hard:
                    log.warning("HP monster tidak turun %.0f dtk -> lepas paksa & pindah tempat",
                                now - self.target_hit_at)
                    self._note("⚠", "Monster tak bisa dipukul %.0f dtk -> lepas & pindah" % (now - self.target_hit_at))
                self.press(self.tcfg.get("clear_target_key") or "esc",
                           "Lepas monster macet" if hard else "Lepas monster yang dihindari")
                self.target_since = self.target_low = self.target_progress_at = self.target_hit_at = None
                self.was_targeting = False
                self.stats["unstuck"] += 1
                self.roam(frame, reason)
                return True
            if not self.was_targeting:
                self._fight_line, self._fight_frame = self._target_line(frame), frame
                self._skill_rot = 0         # monster baru -> rotasi skill mulai lagi dari skill 1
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
                log.info("Target lepas (HP masih %d%%, belum mati) -> tak dihitung kill, "
                         "cari lagi", round(last_hp * 100))
                self._lost_at = now
            elif self.was_targeting and last_hp > KILL_SURE_HP and self._still_alive(last_hp):
                # the bar went away with HP left (the monster was knocked back / the bar blinked): it is NOT dead
                # -> keep hitting it instead of counting a kill and Tab-ing to a new monster
                self._last_thp = self.target_hp(self.last_frame)
                self.target_since = self.target_since or now
                self.use_skill()
                return True
            elif self.was_targeting:
                self.stats["kills"] += 1
                try:
                    self._log_kill()
                except Exception as e:          # the kill record must never stop the hunting
                    log.warning("Catat kill gagal (%s) -> lanjut berburu. Total %d", e, self.stats["kills"])
                self._no_damage = 0
                self.was_targeting = False
                self._after_kill = True
            self._last_thp = 0.0
            self.target_since = self.target_low = self.target_progress_at = self.target_hit_at = None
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
            # far outside the area (2x the radius): attackers / a lost monster are not chased any more, the walk
            # back goes on (attackers follow and are fought at the spot). Fighting every attacker on the way
            # was a chain of Tab-nearest fights that drifted the character farther and farther away.
            d_far = self._home_dist(frame) if self._anchored(now) else None
            too_far = d_far is not None and d_far > self.acfg["radius"] * FAR_LEASH
            outside_now = d_far is not None and d_far > self.acfg["radius"]
            if too_far and self._under_attack(now) and now - self._far_logged_at > 15:
                self._far_logged_at = now
                log.info("Diserang tapi sudah jauh dari titik (jarak %.0f) -> terus balik, tidak dikejar", d_far)
            if not self._under_attack(now):
                self._ua_fail = 0
            if self._under_attack(now) and not too_far and self._ua_fail < UA_TAB_TRIES:
                if self.homing:
                    log.info("Diserang saat jalan -> lawan penyerang dulu")
                    self._walk_done("stop", "diserang, lawan penyerang dulu")
                self.doing("Diserang -> cari penyerang")
                if self.acquire_target(frame):
                    self._ua_fail = 0
                    self.find_failures = 0
                    self._engage()
                    return True
                self._ua_fail += 1
                if self._ua_fail >= UA_TAB_TRIES:
                    log.info("HP turun tapi tak ada monster yang bisa di-Tab (racun / pemain / salah baca?) "
                             "-> lanjut aturan biasa")
                self._sleep(tick)
                return True
            if now - getattr(self, "_lost_at", 0.0) < LOST_GRACE and not outside_now:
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
                    log.info("Ada monster di dekat (masih di area) -> hajar dulu, lanjut balik")
                    self._walk_done("stop", "ada monster di dekat (masih di area), hajar dulu")
                    self._after_kill = False
                    self.find_failures = 0
                    self._engage()                      # serang langsung, jangan tunggu tick berikutnya
                    return True
                if not self.homing:
                    self._start_homing(now, f"Di luar area (jarak {d:.0f} > {self.acfg['radius']:.0f}) "
                                            f"-> balik ke titik {tuple(self.home['pos'])}, lawan penyerang saja")
                self._prof("cek target/area")
                walking = self._home_check(frame, now, after_kill=True)
                self._prof("jalan (peta/tunggu)")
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
                    if self.homing.get("roam"):
                        self._walk_done("ok", "ketemu monster")
                    else:
                        log.info("Ada monster di dekat -> hajar dulu")
                        self._walk_done("stop", "ada monster di dekat, hajar dulu")
                # d was None earlier (coords unreadable) so outside=False; re-check now that Tab ran
                if anchored and self.home:
                    cur = self.coords(frame)
                    d_now = (None if cur is None
                             else math.hypot(cur[0] - self.home["pos"][0], cur[1] - self.home["pos"][1]))
                    if d_now is not None and d_now > self.acfg["radius"]:
                        log.info("Monster dari Tab di luar area (%.0f > %d) -> ESC, balik ke titik",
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
        low = hp < max(v for _, v in hist) - HIT_DROP
        if low and self._hit_pending:           # two readings in a row lower: real damage, not a 1-px misread
            self._hit_pending = False
            self._hit_at = now                  # HP went down: something is hitting the character
            # count it once: the lower HP is the new reference, a further drop is the next hit
            hist.clear()
            hist.append((now, hp))
        else:
            self._hit_pending = low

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
            log.info("%g menit berburu -> balik ke titik awal, lalu jeda %g menit",
                     float(c["every_minutes"]), float(c.get("minutes", 2)))
        if self.has_target(frame):
            return False                        # fighting (an attacker): the normal rules kill it first
        tick = self.cfg["timing"].get("tick", 0.15)
        if self._under_attack(now):
            self.doing("Diserang saat mau jeda -> lawan dulu")
            self.acquire_target(frame)
            self._sleep(tick)
            return True
        tol = self._home_tol()
        d = self._home_dist(frame) if self.home else None
        if self.brk["phase"] == "home":
            if d is None or d <= tol or now - self.brk["since"] > 5 * 60:
                if d is not None and d > tol:
                    log.warning("Belum sampai titik awal setelah 5 menit -> jeda di sini (jarak %.0f)", d)
                minutes = float(c.get("minutes", 2))
                self.brk = {"phase": "pause", "until": now + minutes * 60}
                if d is not None and d > tol:
                    self._walk_done("fail", "5 menit belum sampai, jeda di sini")
                elif self.homing:
                    self._walk_done("ok", "sampai, mulai jeda")
                else:
                    self.homing = None
                log.info("Di titik awal%s -> jeda %g menit, lalu lanjut berburu",
                         "" if d is None else f" {self.coords(frame)}", minutes)
                self._note("‖", "Jeda %g menit di titik awal" % minutes)
                return True
            if not self.homing or self.homing.get("roam"):
                self._start_homing(now, f"Jeda berkala -> jalan ke titik awal {tuple(self.home['pos'])} (jarak {d:.0f})",
                                   purpose="Ke titik awal untuk jeda")
            self.doing("Balik ke titik awal untuk jeda")
            res = self._nav_move(frame, self.homing, tuple(self.home["pos"]), tol, now, 5.0)
            if res not in ("moving", "arrived"):
                log.warning("Tidak bisa jalan ke titik awal (%s) -> jeda di sini", res)
                self.brk["since"] = 0           # pause right here on the next tick
                self._walk_done("fail", self._NAV_FAIL.get(res, res) + ", jeda di sini")
            elif res == "arrived":
                self._walk_done("ok", "sampai, mulai jeda")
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
        if self.homing:
            res = self._nav_move(frame, self.homing, tuple(self.home["pos"]), tol, now, 2.0)
            if res == "arrived":
                self._walk_done("ok", "kembali ke tempat jeda")
            elif res != "moving":
                self._walk_done("fail", self._NAV_FAIL.get(res, res))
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
            log.info("Mouse digerakkan pemain -> putar kamera batal, lanjut setelah mouse diam 1 menit")
        finally:
            try:
                self.io.mouse_up(int(x), int(y), "right")
            except Exception as e:
                log.debug("Lepas klik kanan gagal: %s", e)
        log.info("Putar kamera: klik kanan %.1f dtk, %d gerakan, geser %+d px", dur, legs, int(x - x0))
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
            self.target_low, self.target_progress_at, self.target_hit_at = thp, now, now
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
