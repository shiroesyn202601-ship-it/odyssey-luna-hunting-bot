"""Pencarian/pemilihan & penghindaran monster + jalan-jalan (split dari bot.py; tanpa ubah perilaku)."""
from .bot_common import *          # noqa: F401,F403


class TargetingMixin:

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

    def correct_target_name(self, name):
        """Bind the name the player typed to the picture of the monster targeted right now, so it always shows
        correctly from here on. Returns the saved entry, or None when nothing is targeted / the bar is hidden."""
        frame = self.grab()
        if not self.has_target(frame):
            return None
        line = self._target_line(frame)
        if line is None:
            return None
        lv, _, _ = self._read_target_text(frame, with_map=False)      # keep the level read from the bar
        e = avoid.names.set(line, name, lv)
        if e is not None:
            self._name_cache = []          # drop cached readings so the corrected name shows at once
        return e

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
        ov = avoid.names.lookup(g)          # a name the player corrected by hand wins over OCR
        if ov:
            lv = ov[0] or lv
            name = ov[1] or name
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
            seen = self.__dict__.setdefault("_name_diag_seen", set())
            safe = re.sub(r"[^A-Za-z0-9]+", "_", name or "kosong")[:24] or "kosong"
            if safe not in seen and len(seen) < 60:
                seen.add(safe)
                big = cv2.resize(line, None, fx=3, fy=3, interpolation=cv2.INTER_NEAREST)
                diag.save("kalib-nama-%s.png" % safe, big, sub="nama-monster")
            # a wider strip around the target bar too (the narrow line may clip the name)
            reg = self.regions.get("target_bar")
            if reg and frame is not None:
                x, y, w, h = reg
                wide = frame[max(0, y - 30):max(1, y - 1), max(0, x - 40):x + w + 40]
                if wide.size:
                    diag.save("kalib-nama-monster.png",
                              cv2.resize(wide, None, fx=3, fy=3, interpolation=cv2.INTER_NEAREST), sub="nama-monster")
            diag.text("kalib-nama-monster.txt", "%s  Lv %s  '%s'" % (time.strftime("%H:%M:%S"), lv, name),
                      sub="nama-monster")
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
        log.info("Membunuh %s%s. Total %d", label, f" (ke-{n})" if n else "", self.stats["kills"])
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
            log.info("%s macet tapi sudah %d kali terbunuh -> mungkin kehalang sesaat, "
                     "tidak dihindari", label, kills)
            self._note("ℹ", f"{label} macet sekali, biasanya bisa dibunuh -> tidak dihindari")
            return False
        res = self.avoid_target(frame, "auto")
        if not res:
            return False
        e, new = res
        label = _label(e["level"], e["name"])
        log.info("%s macet -> masuk daftar hindari%s (hapus di Pengaturan > Hindari)",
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
            log.info("%s dihindari -> cari monster lain", _label(e["level"], e["name"]))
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
            if not self.has_target(f) and self.regions.get("target_bar"):
                # nothing in the bar box: maybe the box is off (a monster below the shifted part reads as "none")
                for _ in range(2):
                    if self._check_target_bar(f, time.time(), force=True):
                        f = self.grab()
                        break
                    time.sleep(0.1)
                    f = self.grab()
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
                    log.info("Tab selalu kena monster macet -> lepas & pindah tempat")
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

    def roam(self, frame, reason="Tidak ada monster -> jalan sebentar"):
        """Walk somewhere nearby. Hunting around the spot: to a random point INSIDE the area (world map),
        never just any direction (that walked the character away step by step). Otherwise one ground click;
        with anti-stuck on, check the screen actually moved; if not (wall, fence, cliff), try another direction."""
        now = time.time()
        tied = bool(self.home and self.acfg.get("enabled", True))
        if tied and self.coords(frame) is None:
            # hunting tied to a spot but the coordinates can't be read now: a walk in a random direction can't
            # be checked against the area and walked the character away step by step -> stay, Tab only
            if now - getattr(self, "_roam_nocoord_log", 0.0) > 30:
                self._roam_nocoord_log = now
                log.warning("Koordinat tidak terbaca -> tidak jalan acak (bisa menjauh), tetap di sini cari monster")
            self.doing("Koordinat tak terbaca -> tunggu monster di sini")
            return
        if tied:            # also while the walk back is paused (home_block_until): pick a point INSIDE the area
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
            self._start_homing(now, f"{reason} -> geser ke {goal} (masih di area titik {tuple(self.home['pos'])})",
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
            log.info("Tidak bergerak (terhalang?) -> coba arah lain")

    def _walk(self, frame, ang, reach=None):
        """Click one step in direction `ang` (reach px away, default roam distance). Returns (moved, new_frame);
        moved is None when anti-stuck is off (not checked). Blocked directions are remembered for _pick_angle()."""
        before = vision.scene_signature(frame)
        start = self.coords(frame) if self.home else None
        off = self._click_dir(frame, ang, reach)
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
