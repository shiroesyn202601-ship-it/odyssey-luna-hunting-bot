"""Istirahat, koordinat, kematian & kebangkitan (split dari bot.py; tanpa ubah perilaku)."""
from .bot_common import *          # noqa: F401,F403


class RecoverMixin:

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
        """Map coordinates (x, y) from the top-right panel, or None. One reading per frame (cached), and a
        sudden big jump is only believed once a second frame reads the same place: one misread digit used to
        record a wrong hunting spot / send the character walking to a place far away."""
        cache = getattr(self, "_coord_cache", None)
        if frame is not None and cache is not None and cache[0] is frame:
            return cache[1]
        c = self._coord_filter(self._coords_raw(frame))
        self._coord_cache = (frame, c)
        return c

    def _coord_filter(self, c):
        if c is None:
            return None
        now = time.time()
        last = getattr(self, "_coord_last", None)
        if last and now - last[1] < 3.0 and math.hypot(c[0] - last[0][0], c[1] - last[0][1]) > COORD_JUMP:
            pend = getattr(self, "_coord_pend", None)
            if not (pend and math.hypot(c[0] - pend[0], c[1] - pend[1]) <= 2):
                self._coord_pend = c            # wait for the next frame to read (about) the same place
                return None
            log.info("Koordinat pindah %s -> %s (terkonfirmasi 2 bacaan)", last[0], c)
        self._coord_pend = None
        self._coord_last = (c, now)
        return c

    def _coords_raw(self, frame):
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
        self._buff_active_since = [0.0] * len(self.buffs)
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
            self._note("✖", "Gagal kembali: koordinat tak terbaca")
            self._end_rest("✖ GAGAL kembali setelah mati: koordinat tidak terbaca -> berburu di sini saja")
        elif res == "othermap":
            log.error("Safe zone ada di map lain -> tidak bisa jalan balik otomatis. Bot berhenti.")
            self.stop_reason = ("karakter mati, bangkit di Safe zone yang ada di map lain -> tidak bisa jalan balik "
                                "ke titik berburu")
            self.rest = None
            return False
        elif res == "arrived":
            self._note("✔", "Berhasil kembali ke " + rs.get("goto_name", "tempat mati"))
            self._end_rest(f"✔ BERHASIL kembali ke {rs.get('goto_name', 'tempat mati')} {rs['cur']} setelah mati "
                           f"({now - rs.get('nav_start', now):.0f} dtk) -> lanjut berburu")
        elif res == "timeout":
            self._note("✖", "Gagal kembali ke " + rs.get("goto_name", "tempat mati"))
            self._end_rest(f"✖ GAGAL kembali ke {rs.get('goto_name', 'tempat mati')}: belum sampai setelah "
                           f"{self.dcfg['nav_max_minutes']:.0f} menit (sisa jarak {rs['dist']:.0f}) -> berburu di sini")
        return True
