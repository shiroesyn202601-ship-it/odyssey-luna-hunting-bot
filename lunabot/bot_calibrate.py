"""Deteksi skill bar/hotbar & kalibrasi (split dari bot.py; tanpa ubah perilaku)."""
from .bot_common import *          # noqa: F401,F403


class CalibrateMixin:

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
    MEASURE_CHANGE = 0.08     # icon brightness within this fraction of baseline = "ready" again (was 0.14: declared
                              # ready too early, at ~86% recovered -> cooldown read short -> recast kepagian)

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
        changed, ready, stable, ready_t = {}, {}, {}, {}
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
                diff = abs(cur - b0) > max(6.0, self.MEASURE_CHANGE * b0)
                if k not in changed:
                    if diff:
                        changed[k] = now
                elif not diff:
                    s = stable.get(k, 0) + 1            # ikon pulih mendekati baseline (ambang ketat -> benar2 penuh)
                    stable[k] = s
                    if s == 1:
                        ready_t[k] = now                # catat waktu PERTAMA pulih (bukan frame ke-2 -> tanpa bias +1 frame)
                    if s >= 2:                          # butuh 2 frame beruntun (anti-kedip) sebelum pasti "siap"
                        ready[k] = ready_t[k]
                else:
                    stable[k] = 0                       # sempat berubah lagi -> belum benar-benar siap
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
                # the EXP bar is always the same orange -> use that fixed colour, never derive it from the region.
                # Deriving read BLUE when EXP was low (the empty track dominates), which made the bar read 100%.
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
                diag_frame = self.grab()
                diag.save("kalib-hotbar.png", diag_frame)
                log.info("Frame kalibrasi skill bar disimpan di diagnostik/kalib-hotbar.png (ukuran %dx%d).",
                         diag_frame.shape[1], diag_frame.shape[0])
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
