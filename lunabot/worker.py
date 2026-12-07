"""Background thread that owns the browser + bot. The UI talks to it only through send() and state."""
import logging
import queue
import threading
import time
import traceback

from . import avoid, config
from .bot import PREVIEW_INTERVAL, HuntingBot
from .io_backends import BrowserIO, WindowIO

log = logging.getLogger("lunabot")


class BotWorker(threading.Thread):
    def __init__(self, cfg: dict):
        super().__init__(daemon=True)
        self.cfg = cfg
        self.cmds = queue.Queue()
        self.io = None
        self.bot = None
        self.running = False      # hunting on/off
        self.status = "Game belum dibuka"
        self.started_at = None
        self.stop_at = None       # optional auto-stop time
        self._quit = False
        self.alert = None         # message the UI should show in a popup
        self.show_preview = True  # False when the game is shown inside the app (no preview grabs needed)
        self.autologin = None     # AutoLogin while logging in by itself after the game opened
        self.slot = 1             # this window's number (#1, #2, ...)
        self.account = None       # game account this window logs in with (dict), None = log in by hand
        self.login_override = None  # {server, character, channel} picked in "Buka Game Lagi" (this window only)
        self.account_chosen = False   # picked in "Buka Game Lagi": log in even with auto login switched off

    @property
    def preview(self):
        """Newest frame (BGR) for the UI."""
        return self.bot.preview_frame if self.bot else None

    # ----- called from UI thread -----
    def send(self, cmd, *args):
        self.cmds.put((cmd, args))

    # ----- thread -----
    def run(self):
        last_preview = 0.0
        while not self._quit:
            try:
                self._drain_commands()
                if self.io and not self.io.alive():
                    log.warning("Jendela game ditutup.")
                    self._close_io()
                if self.io and getattr(self.io, "crashed", False):
                    self._after_crash()
                if self.running and self.bot:
                    if self.stop_at and time.time() >= self.stop_at:
                        log.info("Durasi selesai -> bot berhenti.")
                        self._set_running(False)
                    elif not self.bot.step():
                        self._set_running(False)
                    elif not getattr(self.bot, "char_name", "") and time.time() >= getattr(self.bot, "_name_at", 0.0):
                        self.bot.read_char_name(self.bot.grab())    # window title gets the character name
                    else:
                        brk = self.bot.brk
                        self.status = ("Bangkit..." if self.bot.death else
                                       "Pulihkan & balik" if self.bot.rest else
                                       "Jeda" if brk and brk.get("phase") == "pause" else
                                       "Balik untuk jeda" if brk else "Berburu")
                elif self.autologin and self.bot:
                    if time.time() - last_preview >= 1.0:
                        last_preview = time.time()
                        self.status = "Login otomatis..."
                        result = self.autologin.step()
                        if result:
                            self.autologin = None
                            self.status = "Pause"
                            if result == "fail":
                                self.alert = ("Login otomatis berhenti. Lihat tab Log untuk alasannya.\n\n"
                                              "Silakan login manual, atau cek akun di Pengaturan.")
                    else:
                        time.sleep(0.05)
                elif self.bot and time.time() - last_preview > (1.0 if self.show_preview else 2.0):
                    frame = self.bot.grab()             # idle: keep HP/MP fresh (full-size grab)
                    hp, mp = self.bot.read_bars(frame)
                    self.bot.stats.update(hp=hp, mp=mp, target=self.bot.has_target(frame))
                    self.bot.read_exp(frame, track=False)
                    self.bot.detect_in_game(frame)      # buttons in the app are enabled by this
                    last_preview = time.time()
                elif self.bot and self.show_preview and time.time() - self.bot._preview_at >= PREVIEW_INTERVAL:
                    self.bot.refresh_preview()          # idle: live preview in between
                else:
                    time.sleep(0.05)
            except Exception as e:
                log.error("Error: %s", e)
                log.warning(traceback.format_exc())
                self._set_running(False)
                time.sleep(0.5)
        self._close_io()

    def _drain_commands(self):
        while True:
            try:
                cmd, args = self.cmds.get_nowait()
            except queue.Empty:
                return
            getattr(self, f"_cmd_{cmd}")(*args)

    def _set_running(self, on):
        self.running = on
        if on:
            if not self.started_at:          # new session
                self.bot.exp.reset()
            self.started_at = self.started_at or time.time()
            self.bot.reset_fight()
            self.bot.rest = self.bot.death = None
            self.status = "Berburu"
        else:
            self.stop_at = None
            self.status = "Pause" if self.bot else "Game belum dibuka"
            try:
                avoid.store.flush()
            except Exception as e:
                log.debug("Simpan hitungan kill gagal: %s", e)

    def _close_io(self):
        if self.io:
            try:
                self.io.close()
            except Exception:
                pass
        self.io = self.bot = None
        self.autologin = None
        self.running = False
        self.status = "Game belum dibuka"

    # ----- commands -----
    def _after_crash(self):
        """Chrome crashed ("Aw, Snap!"): load the game again (3 times at most), log in again."""
        self._crashes = getattr(self, "_crashes", 0) + 1
        was_running = self.running
        self._set_running(False)
        self.autologin = None
        from .sysmem import low_memory_warning
        warn = low_memory_warning()
        if self._crashes > 3:
            self.io.crashed = False
            self.alert = ("Game crash berkali-kali di Chrome (\"Aw, Snap!\").\n\n" + (warn or
                          "Coba tutup program lain lalu klik Reload di halaman game."))
            log.error("Game crash %d kali -> berhenti mencoba muat ulang.", self._crashes)
            return
        log.warning("Muat ulang game (percobaan %d/3)%s", self._crashes,
                    " - memori Windows hampir penuh, tutup program lain" if warn else "")
        time.sleep(3)
        try:
            self.io.reload_game()
        except Exception as e:
            log.warning("Muat ulang gagal: %s", e)
            return
        self.status = "Pause"
        if was_running:
            log.info("Setelah game masuk lagi, klik Mulai untuk lanjut berburu.")
        self._cmd_login()

    def _cmd_open(self, embed=None):
        if self.io and self.io.alive():
            self.io.set_window("normal")
            return
        from .sysmem import low_memory_warning
        warn = low_memory_warning()
        if warn:
            log.warning(warn.split("\n")[0])
            self.alert = warn
        mode = self.cfg.get("mode", "browser")
        self.io = BrowserIO(self.cfg, embed) if mode == "browser" else WindowIO(self.cfg)
        self.status = "Membuka game..."
        try:
            self.io.open()
        except Exception as e:
            self.io = None
            self.status = "Game belum dibuka"
            log.error("Gagal buka game: %s", e)
            if mode == "window":
                self.alert = ("Mode sekarang: \"Chrome biasa\".\n\nDi mode ini bot TIDAK membuka browser. "
                              "Bot mencari jendela Chrome yang sudah Anda buka dengan game Odyssey Luna "
                              "di tab yang aktif, dan jendela itu tidak ketemu.\n\n"
                              "Kalau mau bot membuka Chrome sendiri: tab Pengaturan > pilih "
                              "\"Chrome milik bot\" > Simpan > tutup & buka lagi aplikasi.")
            else:
                self.alert = f"Gagal membuka game:\n\n{e}"
            return
        self.bot = HuntingBot(self.cfg, self.io)
        self.bot.live_preview = self.show_preview
        self.bot.captcha.slot, self.bot.captcha.account = self.slot, self.account   # for the captcha record
        self.status = "Pause"
        log.info("Game dibuka (%s). Login & masuk ke map, lalu klik Kalibrasi (sekali saja).", mode)
        self._cmd_login()

    def _cmd_login(self, force=False):
        """Log in by itself with this window's account (chosen when the window was opened), if it has one.
        force: "Login sekarang" button (runs even when auto login is switched off)."""
        if not self.bot:
            return
        from . import accounts
        from .autologin import AutoLogin
        if not self.account:
            if force:
                log.warning("Jendela ini dibuka tanpa akun -> login manual, atau buka lewat 'Buka Game Lagi' "
                            "dan pilih akunnya.")
            return
        if not force and not self.account_chosen and not accounts.load()["auto_login"]:
            return
        acc = dict(accounts.find(self.account["username"]) or self.account)   # latest password / server / ...
        if self.login_override:                 # picked when this window was opened: wins over Pengaturan > Akun
            acc.update(self.login_override)
        self.autologin = AutoLogin(self.bot, acc, self.slot)

    def info(self, text):
        """A line in the yellow list over the game: the player sees the change was applied."""
        if self.bot:
            self.bot._note("✔", text)

    def _cmd_mark_home(self):
        if not self.bot:
            log.warning("Buka game dulu.")
            return
        if self.bot.mark_home(force=True):
            self.info("Titik berburu ditandai di %s, %s" % tuple(self.bot.home["pos"]))
        else:
            log.warning("Koordinat karakter belum terbaca (pastikan sudah di map) -> dicoba lagi otomatis.")
            self.info("Koordinat belum terbaca -> titik dicoba ditandai lagi otomatis")

    def _cmd_avoid_add(self):
        """Player button: the monster targeted in the game now goes on the avoid list."""
        if not self.bot:
            log.warning("Buka game dulu.")
            return
        if not self.bot.regions.get("target_bar"):
            log.warning("Bar HP monster belum dikalibrasi -> klik Kalibrasi dulu.")
            return
        res = self.bot.avoid_target(source="manual")
        if not res:
            log.warning("Tidak ada monster yang ditarget (atau namanya tertutup): klik / Tab monsternya di game "
                        "dulu, lalu tekan tombol ini.")
            self.info("Target dulu monsternya di game, lalu tekan lagi")
            return
        e, new = res
        label = ("Lv %s %s" % (e["level"], e["name"])).replace("Lv  ", "").strip() or "monster ini"
        log.info("%s %s di daftar hindari%s.", label, "ditambahkan" if new else "sudah ada",
                 " (" + e["map"] + ")" if e["map"] else "")
        self.info(("Ditambahkan ke daftar hindari: " if new else "Sudah ada di daftar hindari: ") + label)
        self.bot._avoid_check_at = 0.0          # the one targeted now is let go at the next tick (not killed first)

    def _cmd_cancel_login(self):
        if self.autologin:
            self.autologin = None
            self.status = "Pause"
            log.info("Login otomatis dibatalkan.")

    def _cmd_start(self, duration=0):
        if not self.bot:
            log.warning("Buka game dulu.")
            return
        if not self.bot.calibrated:
            log.warning("Belum dikalibrasi. Klik tombol Kalibrasi dulu.")
            return
        self.stop_at = time.time() + duration if duration else None
        self.autologin = None
        try:
            self.bot.prepare_keyboard()
        except Exception as e:
            log.warning("Cek keyboard game gagal: %s", e)
        try:
            self.bot.on_resume()
            # first start: remember the hunting spot (kept on resume). Always, also with "hunt around the spot"
            # off: after dying in the safe zone the bot walks back to it
            if not self.bot.mark_home():
                log.info("Koordinat belum terbaca -> titik berburu dicatat begitu koordinat terbaca.")
        except Exception as e:
            log.warning("Titik berburu belum bisa dicatat: %s", e)
        self._set_running(True)
        log.info("Bot mulai berburu.")
        home = self.bot.home
        self.info("Bot mulai berburu" + (" (titik %s, %s)" % tuple(home["pos"]) if home else ""))

    def _cmd_release_keys(self):
        """The keyboard left the embedded game (bot panel / other window): no key stays held in the game."""
        if self.io and hasattr(self.io, "release_keys"):
            self.io.release_keys()

    def _cmd_pause(self):
        if self.running:
            self._set_running(False)
            log.info("Bot di-pause.")
            self.info("Bot di-pause")

    def _cmd_reset_stats(self):
        if self.bot:
            self.bot.stats.update(kills=0, potion_hp=0, potion_mp=0, buffs=0, unstuck=0, rests=0, deaths=0)
            self.bot.exp.reset()
        self.started_at = time.time() if self.running else None

    def _cmd_calibrate(self):
        if not self.bot:
            log.warning("Buka game dulu.")
            return
        self._set_running(False)
        self.status = "Kalibrasi..."
        cal = self.bot.auto_calibrate()
        self.cfg.setdefault("calibration", {})[self.io.kind] = cal
        config.save(self.cfg)
        self.bot.apply_config(self.cfg)
        self.status = "Pause"
        self.info("Kalibrasi berhasil" + ("" if cal["regions"].get("mp_bar") else " (MP tidak terbaca)"))
        log.info("Kalibrasi berhasil: HP=%s MP=%s Target=%s", cal["regions"]["hp_bar"],
                 cal["regions"]["mp_bar"], cal["regions"]["target_bar"])

    _SECTIONS = (("skills", "skill"), ("buffs", "buff"), ("buff_options", "buff (F1)"), ("potions", "potion"),
                 ("hunt_area", "area berburu"), ("targeting", "target / anti-nyangkut"), ("timing", "jeda"),
                 ("death", "saat mati"), ("break", "jeda berkala"), ("camera", "putar kamera"))

    def _cmd_apply_config(self, cfg, quiet=False):
        old, self.cfg = self.cfg, cfg
        if self.bot:
            self.bot.apply_config(cfg)
        log.info("Pengaturan disimpan.")
        changed = []
        for key, name in self._SECTIONS:
            if (old or {}).get(key) != cfg.get(key):
                if key == "hunt_area":
                    a = cfg.get("hunt_area") or {}
                    name += f" ({'aktif' if a.get('enabled', True) else 'mati'}, batas {a.get('radius', 30):g})"
                if name not in changed:
                    changed.append(name)
        if changed:
            self.info("Pengaturan diterapkan: " + ", ".join(changed))
        elif not quiet:                     # (Start saves too: no line for that when nothing changed)
            self.info("Pengaturan disimpan (tidak ada yang berubah)")

    def _cmd_window(self, state):
        if self.io:
            self.io.set_window(state)

    def _cmd_front(self):
        """Captcha: show the game's own Chrome window (game not inside the app) in front."""
        if not self.io:
            return
        try:
            self.io.set_window("normal")
            page = getattr(self.io, "page", None)
            if page is not None:
                page.bring_to_front()
        except Exception as e:
            log.debug("Jendela game tidak bisa dibawa ke depan: %s", e)

    def _cmd_close(self):
        self._close_io()

    def _cmd_quit(self):
        self._quit = True
