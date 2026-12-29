"""Peta dunia, navigasi, titik berburu & overlay peta (split dari bot.py; tanpa ubah perilaku)."""
from .bot_common import *          # noqa: F401,F403


class MapMixin:

    # ---------- walking with the world map (W): the game walks there itself, around walls ----------
    MAP_KEY = "w"
    MAP_NEAR = 6                    # this close = "there": a world-map click can't place the character finer
    MAP_TRIES = 6                   # map clicks without getting closer -> learn the map again (still by world map)
    MAP_K_DEFAULT = 1.0             # world map: 1 px = 1 map unit (measured on Alker Harbor, Gate of Alker, Nera Harbor)
    MAP_STALL = 25.0                # s of map walking without getting closer -> change how the click is placed
    # the exact spot isn't walkable (ship wreck, rock, crowd)? the next clicks go to spots around it -- any of them
    # is still "at the spot" for hunting (see _near_ok)
    GOAL_OFFSETS = ((0, 0), (0, 0), (5, 0), (-5, 0), (0, 5), (0, -5), (7, 7), (-7, -7), (7, -7), (-7, 7))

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
        """The character's pin on the open world map (same point as the overlay's pin, so the walk and the overlay
        agree), or None. Uses the detected map canvas when the Peta tab is found, else the fixed map area."""
        canvas = None
        try:
            info = self.detect_map(frame)
            canvas = info and info.get("canvas")
        except Exception:
            canvas = None
        if not canvas:
            x0, y0, x1, y1 = self._map_area(frame)
            h, w = frame.shape[:2]
            x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
            if x1 - x0 < 50 or y1 - y0 < 50:
                return None
            canvas = (x0, y0, x1 - x0, y1 - y0)
        return self._find_map_pin(frame, canvas)

    def _map_ref(self):
        """Overlay model for world-coordinate -> map pixel: (k, world0, pin0), where k is pixels per map unit
        (fit from the pin samples collected while hunting) and (world0, pin0) is a recent sample. Lets the
        world-map walk place its click from the known coordinate, without re-finding the arrow in the frame
        (which can lock onto other red map markers). None until the overlay has a trusted scale and a sample."""
        k = self._overlay_k
        samples = getattr(self, "_map_samples", None)
        if not k or not samples:
            return None
        world0, pin0 = samples[-1]
        return float(k), (float(world0[0]), float(world0[1])), (float(pin0[0]), float(pin0[1]))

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
        f = self.grab()
        if not self._map_open(f):
            self.press(self.MAP_KEY, f"Buka world map ({purpose})")
            f = self._wait_map(True, 1.5)       # go on as soon as it shows (was a fixed 0.9 s wait)
        is_open = self._map_open(f)
        now_c = self.coords(f) or cur
        # PREFER the overlay's model (scale + a reference world->pin sample, fit while hunting) over finding the
        # arrow in the frame: on some maps (e.g. Nera Harbor / War Zone) the "largest red blob" arrow search
        # locks onto another red map marker (a place pin, a map-scroll arrow) far from the real character arrow,
        # so every click went the wrong way and the walk never arrived (the loop the user saw). The model gives
        # the arrow's pixel straight from the known coordinate, and the goal's pixel the same way -- no guessing.
        ref = self._map_ref() if is_open and not st.get("no_model") else None
        if ref and now_c:
            k0, world0, pin0 = ref
            mk = (pin0[0] + (now_c[0] - world0[0]) * k0, pin0[1] - (now_c[1] - world0[1]) * k0)
            self.map_k, self.map_k_learned = k0, True   # overlay scale is measured: no bootstrap cap needed
        else:
            mk = self._map_marker(f) if is_open else None
        if mk is None:
            if is_open:                 # map open, but no arrow on it: close it again
                self.press(self.MAP_KEY, f"Tutup world map ({purpose})")
                self._sleep(0.3)
            return False
        prev = st.get("mk_prev")
        if prev and not ref:            # learn map pixels per map unit from the arrow moving (only without a model)
            dc = math.hypot(now_c[0] - prev[1][0], now_c[1] - prev[1][1])
            dm = math.hypot(mk[0] - prev[0][0], mk[1] - prev[0][1])
            if dc >= 15 and 0.2 < dm / dc < 5:
                self.map_k = dm / dc
                self.map_k_learned = True   # a real move: the scale is trusted from here on
        st["mk_prev"] = (mk, now_c)
        k = self.map_k
        # the exact spot isn't walkable (water, wreck, crowd)? the next clicks go to spots around it
        ox, oy = self.GOAL_OFFSETS[st.get("off_i", 0) % len(self.GOAL_OFFSETS)]
        bx_, by_ = getattr(self, "_click_bias", (0.0, 0.0))
        gx, gy = goal[0] + ox, goal[1] + oy
        if st.get("half"):          # long way the game won't path: click a point part of the way first
            dd = math.hypot(gx - now_c[0], gy - now_c[1])
            if dd > 30:
                s_ = max(20.0, dd * 0.5) / dd
                gx, gy = now_c[0] + (gx - now_c[0]) * s_, now_c[1] + (gy - now_c[1]) * s_
        st["click_goal"], st["click_from"] = (gx, gy), tuple(now_c)
        # learned correction: where the character really stopped vs where it was sent (see _learn_click_bias)
        cgx, cgy = gx - bx_, gy - by_
        tx, ty = mk[0] + (cgx - now_c[0]) * k, mk[1] - (cgy - now_c[1]) * k   # map y grows upward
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
        mv = self.map_view                      # the detected map canvas is more exact than the fixed guess
        if mv and mv.get("canvas"):
            cxs, cys, cw, ch = mv["canvas"]
            x0, y0, x1, y1 = cxs, cys, cxs + cw, cys + ch
        else:
            x0, y0, x1, y1 = self._map_area(f)
        cx, cy = min(max(tx, x0 + 4), x1 - 4), min(max(ty, y0 + 4), y1 - 4)
        edge = (cx, cy) != (tx, ty)             # goal beyond the picture: go as far as the edge first
        tx, ty = cx, cy
        self._save_map_walk_diag(f, mk, (tx, ty), goal, False if ref else (near or not self.map_k_learned))
        tag = " (mendekat dulu, skala map belum terukur)" if near else (
            " (tepi map dulu, terlalu jauh)" if edge else "")
        self.click(int(round(tx)), int(round(ty)), "%s: klik map -> %s,%s%s" % (
            purpose, int(round(gx)), int(round(gy)), tag))
        if st.get("off_i") or st.get("relearn"):
            log.info("Klik map ke %d,%d (dari %s, panah %s%s)", round(gx), round(gy), now_c,
                     (int(mk[0]), int(mk[1])), ", model skala" if ref else ", panah dicari di peta")
        self._sleep(0.2)
        self.press(self.MAP_KEY, f"Tutup world map ({purpose})")
        if self._map_open(self._wait_map(False, 1.2)):  # W not taken yet: W once more (never Esc: game Menu)
            self.press(self.MAP_KEY, f"Tutup world map ({purpose})")
            self._wait_map(False, 0.8)
        st["walk_t0"] = time.time()             # walk trace (see _walk_trace)
        return True

    def _wait_map(self, want_open, limit):
        """Look every ~0.12 s until the world map is open (want_open) / closed, at most `limit` s; the last frame."""
        end = time.time() + limit
        time.sleep(0.12)
        f = self.grab()
        while bool(self._map_open(f)) != want_open and time.time() < end:
            time.sleep(0.12)
            f = self.grab()
        if want_open and self._map_open(f):
            time.sleep(0.15)                    # the map is drawn: give the arrow a moment to be painted too
            f = self.grab()
        return f

    def _walk_trace(self, st, cur, dist, now):
        """Activity record while walking after a map click: the position each time it changes (at most every
        0.7 s) and how long since the map was closed, to see in the log how fast "arrived" is noticed."""
        t0 = st.get("walk_t0")
        if not t0 or cur == st.get("tr_pos") or now - st.get("tr_at", 0.0) < 0.7:
            return
        st["tr_pos"], st["tr_at"] = cur, now
        self._record("~", "jalan: posisi %s,%s jarak %.0f (+%.1f dtk setelah klik)" % (cur[0], cur[1], dist, now - t0))

    def _nav_move(self, frame, st, goal, tolerance, now, max_minutes=None):
        """Walk toward map coordinates `goal` by clicking it on the world map; waits while the character walks.
        Results: "moving", "arrived", "nocoords", "othermap", "timeout". Always by the world map (open, click,
        close): ground clicks got lost on the way back too often. When the map clicks don't get closer, the way the
        click is placed is learned again (see _map_relearn) instead of switching to ground clicks."""
        if self._portal_dialog_no(frame):
            return "moving"
        self._prof("cek dialog portal")
        # a map click is not finer than a few units: closer than that it clicked the same point again and again
        # (open map, click, close, ...) while the character didn't move at all
        tolerance = max(tolerance, self.MAP_NEAR)
        cur = self.coords(frame)
        if cur is None:
            st["nav_fail"] += 1
            if st["nav_fail"] > 10:
                return "nocoords"
            self._sleep(0.5)
            return "moving"
        st["nav_fail"] = 0
        self._prof("baca koordinat")
        other = self._other_map_check(frame, st, now)
        self._prof("cek map lain")
        if other:
            return other
        dist = math.hypot(goal[0] - cur[0], goal[1] - cur[1])
        st["cur"], st["dist"] = cur, dist
        self._walk_trace(st, cur, dist, now)
        if dist <= tolerance:
            return self._arrived()
        if now - st["nav_start"] > (max_minutes or self.dcfg["nav_max_minutes"]) * 60:
            return "timeout"
        # nyangkut: sudah lama buka/klik/tutup world map tanpa makin dekat -> cara menaruh klik di map dipelajari
        # ulang (model skala salah / panah salah dikenali), tetap lewat world map
        stall = self._nav_progress(st, dist, now)
        near_ok = self._near_ok(tolerance)
        if stall > RETURN_STUCK and dist <= near_ok:
            log.info("Cukup dekat dengan tujuan (jarak %.0f, klik map tak bisa lebih dekat) -> dianggap sampai", dist)
            return self._arrived()
        if stall > self.MAP_STALL:
            self._map_relearn(st, cur, now, "%.0f dtk tak makin dekat" % self.MAP_STALL)
            return "moving"
        if st.get("mw_at"):                     # walking after a map click: wait while it keeps moving
            if cur != st["mw_pos"]:
                st["mw_pos"], st["mw_moved"] = cur, now
            if now - st["mw_moved"] < 1.6 and now - st["mw_at"] < 60:
                self._sleep(0.3)
                return "moving"
        self._learn_click_bias(st, cur)
        # the game stops a step or two short of a map click: that is "there" (it opened the map a second time
        # for the same point only to walk 1-2 more units)
        if st.get("mw_at") and dist <= max(tolerance, 4):
            return self._arrived()
        # (re)click: first time, stopped short (crowd / monster in the way) or not walking at all
        if dist < st.get("mw_best", 1e9) - 1.5:
            st["mw_best"], st["mw_tries"] = dist, 0
        else:
            st["mw_tries"] = st.get("mw_tries", 0) + 1
            if dist <= max(tolerance, 4):
                return self._arrived()        # the game stops a step short; another click doesn't get closer
            if st["mw_tries"] >= 2 and dist <= near_ok:
                log.info("Klik map tak bisa lebih dekat (jarak %.0f) -> dianggap sampai", dist)
                return self._arrived()
            if st.get("mw_at"):
                st["off_i"] = st.get("off_i", 0) + 1    # next click: a spot beside the goal
        if st["mw_tries"] >= self.MAP_TRIES:
            self._map_relearn(st, cur, now, "%d klik map tak makin dekat" % self.MAP_TRIES)
            return "moving"
        if self._map_walk(cur, goal, st):
            st.update(mw_at=now, mw_pos=cur, mw_moved=now + 1.0)
        else:
            log.info("World map (tombol W) tidak terbuka / panah karakter tidak ketemu")
            st["mw_tries"] += 1
        self._save_nav(st, now)
        return "moving"

    def _learn_click_bias(self, st, cur):
        """After a map click the character stopped: if it walked (>= 3 units) and stopped near the clicked
        goal (<= 15), the difference is how far map clicks land off (pin reading / map offset). Averaged into
        _click_bias (map units) and taken off the next clicks, so they land on the goal itself."""
        goal, start = st.get("click_goal"), st.get("click_from")
        if not goal or not start or cur is None:
            return
        st["click_goal"] = None
        if math.hypot(cur[0] - start[0], cur[1] - start[1]) < 3:
            return                          # didn't walk (blocked / fight): says nothing about the click
        ex, ey = cur[0] - goal[0], cur[1] - goal[1]
        if math.hypot(ex, ey) > 15:
            return                          # stopped far away (blocked on the way): not a click offset
        bx, by = getattr(self, "_click_bias", (0.0, 0.0))
        bx = max(-10.0, min(10.0, bx * 0.6 + ex * 0.4))
        by = max(-10.0, min(10.0, by * 0.6 + ey * 0.4))
        self._click_bias = (bx, by)
        if abs(ex) + abs(ey) >= 3:
            log.info("Klik map mendarat %+.0f,%+.0f dari tujuan -> koreksi klik berikutnya %+.1f,%+.1f",
                     ex, ey, -bx, -by)

    def _home_tol(self):
        """How close counts as "back at the hunting spot": a little off is fine (Pengaturan hunt_area.arrive,
        default 7 units), never more than a third of the hunting radius."""
        arrive = float(self.acfg.get("arrive", 7) or 0)
        arrive = min(arrive, max(3.0, float(self.acfg.get("radius", 30)) / 3.0))
        return max(float(self.acfg.get("tolerance", 2)), self.MAP_NEAR, arrive)

    def _arrived(self):
        self._nav_mem = None            # a new walk later starts fresh (no old "stuck" time carried over)
        return "arrived"

    def _near_ok(self, tolerance):
        """Close enough to stop trying for a map click that doesn't get closer (the spot itself may not be
        walkable): a third of the hunting radius, at most 10 units, never less than the tolerance."""
        return max(tolerance, min(10.0, float(self.acfg.get("radius", 30)) * 0.3))

    def _map_relearn(self, st, cur, now, why):
        """The world-map clicks don't bring the character closer: change how the click is placed, step by step,
        and keep walking by the world map. 1st time: stop using the overlay model (scale + reference pin; maybe from
        an old map / window place) and find the red arrow on the map instead. After that: forget the measured scale
        too, so the clicks go a short safe distance toward the goal and the scale is measured again from the move."""
        st["relearn"] = st.get("relearn", 0) + 1
        if st["relearn"] % 2 == 1:
            log.info("Jalan lewat world map tak mendekat di %s (%s) -> panah karakter dicari langsung di peta, "
                     "klik setengah jalan dulu", cur, why)
            st["no_model"] = True
            st["half"] = True
        else:
            log.info("Jalan lewat world map tetap tak mendekat di %s (%s) -> pakai model skala lagi, skala %.2f",
                     cur, why, self.MAP_K_DEFAULT)
            st["no_model"] = False
            st["half"] = not st.get("half")
            self.map_k, self.map_k_learned = self.MAP_K_DEFAULT, True
        st.update(mw_tries=0, mw_best=1e9, mk_prev=None, mw_at=None, prog_best=1e9, prog_at=now)
        self._save_nav(st, now)

    _NAV_KEEP = ("no_model", "half", "off_i", "relearn", "prog_best", "prog_at")

    def _save_nav(self, st, now):
        if st.get("goal_pos") is not None:
            self._nav_mem = {"goal": st["goal_pos"], "at": now, **{k: st.get(k) for k in self._NAV_KEEP}}

    def _other_map_check(self, frame, st, now):
        """Has the character left the map of this walk? None (same map), "moving" (looks different, waiting to be
        sure) or "othermap". The map-name bar is compared as a picture first; when it stays different, the map
        NAME is read (OCR) and compared with the hunting spot's: a popup over the bar, a notification, day/night
        light... changed the picture but not the map -> the walk goes on with the new picture. That false
        "another map" used to switch the hunting spot off for good (the bot then hunted anywhere, far away)."""
        anchor = self.coord_anchor or vision.find_coord_anchor(frame)   # reset when the game area resizes
        if st.get("map") is None or not anchor:
            return None
        self.coord_anchor = anchor
        sig = vision.map_signature(frame, anchor)
        if sig is None or float(abs(sig - st["map"]).mean()) <= 15:
            st["other_since"], st["other_n"] = None, 0
            return None
        # the map-name bar looks different: only "another map" when it stays so (a window being closed,
        # a dialog, ... changed it for a moment)
        st["other_since"] = st.get("other_since") or now
        st["other_n"] = st.get("other_n", 0) + 1
        if st["other_n"] >= 6 and now - st["other_since"] >= 3:
            same = self._same_map_name(frame, anchor)
            if same:
                log.info("Gambar bar nama map berubah tapi namanya sama (%s) -> tetap di map ini", same)
                if self.home and self.home.get("map") is st["map"]:
                    self.home["map"] = sig
                st["map"] = sig
                st["other_since"], st["other_n"] = None, 0
                return None
            return "othermap"
        self._sleep(0.4)
        return "moving"

    @staticmethod
    def _norm_name(n):
        return re.sub(r"[^a-z0-9]", "", (n or "").lower())

    def _same_map_name(self, frame, anchor):
        """The map name now is (about) the hunting spot's map name -> that name, else "" (other map / unknown).
        When the name can't be read now, the spot's map is assumed (better than dropping the spot)."""
        ref = self._norm_name((self.home or {}).get("name"))
        if not ref:
            return ""
        try:
            now_name = textread.map_name(frame, anchor)
        except Exception:
            now_name = ""
        cur = self._norm_name(now_name)
        if not cur:
            return self.home["name"]
        import difflib
        if difflib.SequenceMatcher(None, ref, cur).ratio() >= 0.75:
            return now_name
        log.info("Nama map sekarang '%s' != titik berburu '%s'", now_name, self.home["name"])
        return ""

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
        other = self._other_map_check(frame, st, now)
        if other:
            return other
        dx, dy = goal[0] - cur[0], goal[1] - cur[1]
        dist = math.hypot(dx, dy)
        st["cur"], st["dist"] = cur, dist
        self._nav_progress(st, dist, now)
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
        if cur is not None:                     # a second frame must read the same place (one misread digit
            time.sleep(0.25)                    # recorded a spot far away -> the bot walked there / hunted far)
            frame2 = self.grab()
            cur2 = self.coords(frame2)
            if cur2 is None or math.hypot(cur2[0] - cur[0], cur2[1] - cur[1]) > 2:
                log.info("Koordinat titik berburu belum stabil (%s / %s) -> baca lagi", cur, cur2)
                cur = None
            else:
                cur, frame = cur2, frame2
        if cur is None:
            self._home_pending = True           # try again on the next frames (coordinates not read yet)
            return False
        self._home_pending = False
        sig = vision.map_signature(frame, self.coord_anchor) if self.coord_anchor else None
        name = ""
        try:
            name = textread.map_name(frame, self.coord_anchor) if self.coord_anchor else ""
        except Exception:
            pass
        self.home = {"pos": cur, "map": sig, "name": name}
        self._home_name_at = time.time() + 20
        self.homing = None
        self.trail = [cur]
        self.stats["home"] = cur
        log.info("Titik berburu dicatat di %s%s: setelah monster habis, karakter balik ke sini.", cur,
                 f" ({name})" if name else "")
        return True

    TRAIL_STEP = 3          # map units between remembered points of the way the character walked
    TRAIL_REACH = 8         # walk back to the earliest remembered point at most this far (straight line)

    def _track(self, frame, now):
        """Remember the way from the hunting spot to where the character is (no loops): walking back along it
        never runs into a cliff or a wall the way a straight line does."""
        if not self.home or now < getattr(self, "_track_at", 0.0):
            return
        self._track_at = now + 0.5
        if not self.home.get("name") and self.coord_anchor and now >= getattr(self, "_home_name_at", 0.0):
            self._home_name_at = now + 20       # map name not read when the spot was set: try again (OCR)
            try:
                name = textread.map_name(frame, self.coord_anchor)
            except Exception:
                name = ""
            if name:
                self.home["name"] = name
                log.info("Nama map titik berburu: %s", name)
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
                       "until": self._home_tol() if until is None else until, "leash": not roam,
                       "goal": goal, "roam": roam,
                       "purpose": purpose or ("Geser tempat cari monster" if roam else "Kembali ke titik awal")}
        self._carry_nav(self.homing, tuple(goal) if goal else tuple(self.home["pos"]), now)

    def _carry_nav(self, st, goal, now):
        """A walk to the same goal restarted soon after (it stopped to fight while stuck): keep what the last one
        learned (which click placing failed, the spots beside the goal already tried), don't start from zero."""
        st["goal_pos"] = goal
        mem = getattr(self, "_nav_mem", None)
        if mem and mem.get("goal") == goal and now - mem.get("at", 0) < 180:
            st.update({k: v for k, v in mem.items() if k not in ("goal", "at") and v is not None})
        elif mem and mem.get("goal") != goal:
            self._nav_mem = None

    def _walk_done(self, outcome, detail=""):
        """End the current walk (self.homing) and REPORT how it went, in the log and the list over the game:
        outcome "ok" = ✔ BERHASIL, "fail" = ✖ GAGAL, "stop" = ■ dihentikan (something more urgent came first)."""
        st = self.homing
        self.homing = None
        if not st:
            return
        now = time.time()
        what = st.get("purpose") or "Jalan"
        secs = now - st.get("nav_start", now)
        cur, dist = st.get("cur"), st.get("dist")
        goal = st.get("goal") or (self.home or {}).get("pos")
        where = "posisi %s, sisa jarak %.0f" % (tuple(cur), dist) if cur is not None and dist is not None else ""
        info = ", ".join(x for x in ("%.0f dtk" % secs, where) if x)
        if outcome == "ok":
            log.info("✔ BERHASIL %s%s%s (%s)", what, " " + str(tuple(goal)) if goal else "",
                     ": " + detail if detail else "", info)
            self._note("✔", "Berhasil: %s%s" % (what, " (" + detail + ")" if detail else ""))
            key = "walk_ok"
        elif outcome == "fail":
            log.warning("✖ GAGAL %s%s: %s (%s)", what, " " + str(tuple(goal)) if goal else "", detail or "?", info)
            self._note("✖", "Gagal: %s (%s)" % (what, detail or "?"))
            key = "walk_fail"
        else:
            log.info("■ %s dihentikan: %s (%s)", what, detail or "?", info)
            self._note("■", "%s dihentikan: %s" % (what, detail or "?"))
            key = "walk_stop"
        self.stats[key] = self.stats.get(key, 0) + 1

    _NAV_FAIL = {"timeout": "waktu habis, belum sampai", "nocoords": "koordinat tidak terbaca",
                 "othermap": "karakter di map lain"}

    def on_resume(self):
        """Start after a pause: no walk / wait left over from before, and when the player moved the character
        somewhere else during the pause, that new place becomes the hunting spot (the old one could be far
        away -> it walked there for minutes, passing monsters)."""
        self._walk_done("stop", "bot dimulai ulang")
        self.home_block_until = 0.0
        self._leash_off_until = 0.0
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
        elif self.home.get("name") and self.coord_anchor and not self._same_map_name(frame, self.coord_anchor):
            log.info("Karakter di map lain dari titik lama -> titik baru di sini.")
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
            tol, radius = self._home_tol(), self.acfg["radius"]
            if dist > radius:
                log.info("Terlalu jauh dari titik (jarak %.0f) -> balik ke %s", dist, self.home["pos"])
                until, leash = tol, True
            elif after_kill and dist > tol:
                log.info("Tidak ada monster -> balik ke titik %s (jarak %.0f)", self.home["pos"], dist)
                until, leash = tol, False
            else:
                return False
            # always by the world map (open, click the spot, close): the game walks there itself
            self.homing = {"nav_start": now, "nav_fail": 0, "stuck": 0, "map": self.home["map"],
                           "until": until, "leash": leash, "purpose": "Kembali ke titik awal"}
            self._carry_nav(self.homing, tuple(self.home["pos"]), now)
        home = tuple(self.home["pos"])
        if self.homing.get("goal"):             # roaming: a random point inside the area
            self.doing("jalan ke %s,%s (dalam area berburu)" % tuple(self.homing["goal"]))
            res = self._nav_move(frame, self.homing, tuple(self.homing["goal"]), self.homing["until"], now, 1.0)
            if res == "moving":
                return True
            if res == "arrived":
                self._walk_done("ok", "sampai, cari monster di sini")
            else:
                self._walk_done("fail", self._NAV_FAIL.get(res, res))
            return res == "arrived"
        self.doing("balik ke titik berburu %s,%s" % tuple(self.home["pos"]))
        res = self._nav_move(frame, self.homing, home, self.homing["until"], now, self.acfg["max_minutes"])
        if res == "moving":
            return True
        if res == "arrived":
            off = self.homing.get("dist") or 0
            self._walk_done("ok", "sampai di titik berburu, cari monster" if off < 1.5 else
                            "sampai (melenceng %.0f unit, masih dianggap titik awal), cari monster" % off)
        else:
            self._walk_done("fail", self._NAV_FAIL.get(res, res) + (
                " -> berburu di sini dulu" if res in ("timeout", "nocoords") else ""))
        if res == "arrived":
            pass
        elif res == "othermap":
            # NOT switched off for good any more (a false "other map" made the bot hunt anywhere, far away):
            # hunt here for a minute, then check again. A real move to another map is taken over on Start.
            log.warning("Karakter sepertinya di map lain -> berburu di sini dulu, cek lagi 60 dtk "
                        "(Tandai titik / Mulai ulang untuk titik baru di map ini).")
            self.home_block_until = now + 60
        elif res == "timeout":
            log.warning("Belum sampai titik berburu -> berburu di sini dulu, coba lagi 20 dtk.")
            self.home_block_until = now + 20
        else:
            self.home_block_until = now + 10
        return False

    def _nav_progress(self, st, dist, now):
        """Catat kapan terakhir makin dekat ke tujuan (dist turun > 1 unit). Kembalikan berapa detik
        TIDAK ada kemajuan -- dipakai untuk mendeteksi 'balik ke titik' yang nyangkut."""
        if dist < st.get("prog_best", 1e9) - 1.0:
            st["prog_best"], st["prog_at"] = dist, now
        else:
            st.setdefault("prog_best", dist)
            st.setdefault("prog_at", now)
        return now - st["prog_at"]

    def _return_stuck(self, now, secs=RETURN_STUCK):
        """Sedang balik ke titik tapi sudah `secs` detik tak makin dekat sedikit pun: nyangkut.
        Saat begini lebih baik lawan monster di sekitar daripada ESC terus (loop buka/tutup map)."""
        h = self.homing
        if not h:
            return False
        return now - h.get("prog_at", h.get("nav_start", now)) > secs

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

    PIN_EDGE = 16                   # px: red blobs this close to the canvas side are map exits ("Nera Castletown >")
    PIN_NEAR = 30                   # px: a blob this close to where the pin should be (from the last sample) is it

    def _find_map_pin(self, frame, canvas):
        """Player marker (red arrow with a white view cone) inside the map canvas. Returns the arrow's centre
        (x, y) in frame pixels (= where the character stands), or None.
        Other red things are on the map too: the exit arrow by "Nera Castletown >" at the map side, chests, boss
        icons. "Biggest red blob" picked the exit arrow on Nera Harbor -> the walk clicked from the wrong place
        (character didn't move: "stuck balik ke titik") and the overlay never learned its scale (green radar
        forever). Now: (1) blobs at the canvas side are skipped (map exits), (2) when the pin's place is known from
        the last sample (coordinate -> pixel, 1 px per unit), the blob nearest that place wins, (3) otherwise the
        blob with the white view cone next to it wins."""
        x, y, w, h = canvas
        sub = frame[y:y + h, x:x + w]
        if sub.size == 0:
            return None
        red = self._red_mask(sub)
        red = cv2.morphologyEx(red, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        n, _, st, _ = cv2.connectedComponentsWithStats(red, 8)
        hsv = cv2.cvtColor(sub, cv2.COLOR_BGR2HSV)
        white = (hsv[..., 1] < 60) & (hsv[..., 2] > 205)
        blobs = [tuple(int(v) for v in st[i]) for i in range(1, n) if st[i][4] >= 8]
        cands = []
        for bx, by, bw, bh, a in blobs:
            # the arrow turns with the character and its white cone cuts into it: often under 40% filled
            # (it was dropped then, and a letter of the red "Nera Castletown" label won)
            if not (25 <= a <= 260 and 5 <= bw <= 24 and 6 <= bh <= 28 and 0.4 <= bw / bh <= 1.8):
                continue
            if a < 0.28 * bw * bh:
                continue
            if bx < self.PIN_EDGE or bx + bw > w - self.PIN_EDGE:
                continue                    # map exit arrow at the side of the map
            cyb = by + bh / 2
            row = sum(1 for ox, oy, ow, oh, _ in blobs
                      if (ox, oy) != (bx, by) and abs(oy + oh / 2 - cyb) < 6
                      and min(abs(ox - (bx + bw)), abs(bx - (ox + ow))) < 14)
            if row >= 2:
                continue                    # a letter of a red place label (several red blobs side by side)
            # white view cone right around the arrow (capped: a cloud nearby must not win by itself)
            wx0, wy0 = max(0, bx - 12), max(0, by - 12)
            cone = int(white[wy0:by + bh + 12, wx0:bx + bw + 12].sum())
            # the CENTRE of the arrow is where the character stands: clicks placed from the arrow's bottom tip
            # landed ~7 units south of the goal every time (never "there" -> open/click/close over and over)
            mid = (x + bx + bw / 2.0, y + by + bh / 2.0)
            cands.append((a + min(cone, 80), mid, cone))
        if not cands:
            return None
        pred = self._predict_pin(frame)
        if pred is not None:
            near = min(cands, key=lambda c: math.hypot(c[1][0] - pred[0], c[1][1] - pred[1]))
            if math.hypot(near[1][0] - pred[0], near[1][1] - pred[1]) <= self.PIN_NEAR:
                return (int(near[1][0]), int(near[1][1]))
        best = max(cands, key=lambda c: c[0])
        if pred is not None and best[2] >= 8:
            # nothing where the old samples say the pin is, but a clear pin (with its cone) elsewhere: the old
            # samples were wrong (taken from another red marker) -> start the scale over from this pin
            self._reset_map_model("pin pemain ketemu di tempat lain")
        return (int(best[1][0]), int(best[1][1]))

    def _predict_pin(self, frame):
        """Where the pin should be on the open map from the newest (coordinate, pin) sample, or None."""
        samples = getattr(self, "_map_samples", None)
        if not samples:
            return None
        try:
            cur = self.coords(frame)
        except Exception:
            cur = None
        if not cur:
            return None
        k = self._overlay_k or self.MAP_K_DEFAULT
        (wx, wy), (px, py) = samples[-1]
        return (px + (cur[0] - wx) * k, py - (cur[1] - wy) * k)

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
        info["why"] = ""
        if not self.home:
            self._overlay_hold = None
            info["why"] = "titik berburu belum dicatat"
            return
        cur = None
        try:
            cur = self.coords(frame)
        except Exception:
            cur = None
        if not cur:
            # coordinates not readable on this very frame (or a jump waiting for confirmation): the last good
            # reading of a moment ago is fine for drawing -- the ring must not vanish for one bad read
            last = getattr(self, "_coord_last", None)
            if last and time.time() - last[1] < 5.0:
                cur = last[0]
        if not cur:
            info["why"] = "koordinat karakter tidak terbaca"
            return
        pin = info.get("pin")
        if not pin:
            pin = self._predict_pin(frame)          # pin not found: where it should be from the last sample
            if pin:
                info["pin"] = (int(pin[0]), int(pin[1]))
        if not pin:
            self._overlay_hold = None
            info["why"] = "pin pemain (panah merah) tidak ketemu di peta"
            return
        # C: the ring needs a real scale (px per map unit). Prefer the overlay's own scale, fit from the pin
        # samples collected as the character moves with the map open; fall back to the navigation scale once a
        # world-map walk taught it. Until we have one, draw nothing and flag "scanning" so the UI shows a radar
        # sweep on the pin. A circle drawn with the 1.0 guess would be the wrong size and jump once the scale lands.
        # no fitted scale yet: the world map is 1 px per map unit (measured on several maps) -> draw with that at
        # once instead of the green radar sweep that waited (often forever) for enough pin samples
        k = self._overlay_k or self.MAP_K_DEFAULT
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

    def _reset_map_model(self, why):
        """Forget the zone-map scale / reference samples (another map, the window moved, the game resized)."""
        if getattr(self, "_map_samples", None) or self._overlay_k:
            log.info("Skala peta dipelajari ulang (%s)", why)
        self._map_samples = []
        self._overlay_k = None
        self._overlay_hold = None
        self._map_samples_canvas = None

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
        # the model holds for ONE zone and ONE map-window place: samples of another map (other scale) or of the
        # window at another spot sent the world-map walk's clicks the wrong way -> start over when either changes
        canvas = tuple(info.get("canvas") or ())
        old_c = getattr(self, "_map_samples_canvas", None)
        if old_c and canvas and max(abs(a - b) for a, b in zip(old_c, canvas)) > 6:
            self._reset_map_model("jendela peta bergeser")
        self._map_samples_canvas = canvas or old_c
        samples = self.__dict__.setdefault("_map_samples", [])
        if any(abs(w[0] - world[0]) + abs(w[1] - world[1]) < 3 for w, _ in samples):
            return                                  # too close to one we already have: no new information
        name = ""
        try:
            name = textread.map_name(frame, self.coord_anchor) or ""
        except Exception:
            pass
        zone = self._norm_name(name)
        old_z = getattr(self, "_map_samples_zone", "")
        if zone and old_z:
            import difflib
            if difflib.SequenceMatcher(None, zone, old_z).ratio() < 0.75:
                self._reset_map_model("map berganti ke %s" % name)
                samples = self.__dict__.setdefault("_map_samples", [])
        if zone:
            self._map_samples_zone = zone
        samples.append((tuple(world), tuple(pin)))
        del samples[:-300]
        self._fit_overlay_scale(samples)
        try:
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
        self._map_walk_diag_at = now + 8.0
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
