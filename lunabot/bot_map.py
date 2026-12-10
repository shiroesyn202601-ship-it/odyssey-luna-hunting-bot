"""Peta dunia, navigasi, titik berburu & overlay peta (split dari bot.py; tanpa ubah perilaku)."""
from .bot_common import *          # noqa: F401,F403


class MapMixin:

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
        self._clear_target_on_start = True   # drop any leftover target (from before the pause) before hunting again
        if not self.home:
            return
        frame = self.grab()
        cur = self.coords(frame)
        if cur is None:
            return
        dist = math.hypot(cur[0] - self.home["pos"][0], cur[1] - self.home["pos"][1])
        if dist > self.acfg["radius"]:
            log.info("Karakter %.0f dari titik lama %s -> titik baru di sini.",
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
                log.info("Terlalu jauh dari titik (jarak %.0f) -> balik ke %s", dist, self.home["pos"])
                until, leash = tol, True
            elif after_kill and dist > tol:
                log.info("Tidak ada monster -> balik ke titik %s (jarak %.0f)", self.home["pos"], dist)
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
                log.info("Sampai titik tujuan -> cari monster")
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
            log.info("Di titik berburu %s -> cari monster", self.home["pos"])
        elif res == "othermap":
            log.warning("Karakter di map lain -> 'balik ke titik' dimatikan sampai "
                        "titik ditandai ulang.")
            self.home = None
            self.stats["home"] = None
        elif res == "timeout":
            log.warning("Belum sampai titik berburu -> berburu di sini dulu, coba lagi 20 dtk.")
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
            name = ""
            try:
                name = textread.map_name(frame, self.coord_anchor) or ""
            except Exception:
                pass
            lines = ["# zona=%s kanvas=%s (koordinat_dunia -> pixel_pin)" % (name, info["canvas"])]
            lines += ["%d,%d -> %d,%d" % (w[0], w[1], p[0], p[1]) for w, p in samples]
            diag.text("kalib-map-samples.txt", "\n".join(lines), append=False)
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
            diag.save("kalib-map-walk.png", img)
        except Exception as e:
            log.warning("Simpan diagnostik jalan-peta gagal: %s", e)

    def _save_map_diag(self, frame, info):
        """Annotated picture of the open map (canvas box, tab box, player pin, read position) to the project
        root, so the geometry/marker detection can be checked and tuned from a real frame."""
        try:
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
            diag.save("kalib-map.png", img)
            diag.save("kalib-map-kanvas.png", frame[y:y + h, x:x + w])
            log.info("Peta terbuka terdeteksi (skor %.2f) -> diagnostik: diagnostik/kalib-map.png (pin %s, posisi %s)",
                     info["score"], info.get("pin"), world)
        except Exception as e:
            log.warning("Simpan diagnostik peta gagal: %s", e)
