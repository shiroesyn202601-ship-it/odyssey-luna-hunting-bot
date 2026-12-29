"""Luna Hunting Bot - aplikasi Windows (UI)."""
import copy
import logging
import math
import os
import queue
import re
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path
from tkinter import messagebox

import customtkinter as ctk
import cv2
import tkinter as tk

from PIL import Image, ImageTk, ImageFont, ImageDraw

from lunabot import accounts, avoid, captcha, config, instance, update
from lunabot.version import __version__
from lunabot.screen import set_dpi_aware
from lunabot.idle_watch import IdleWatch, MouseWatch
from lunabot.worker import BotWorker

SLOT_KEYS = [str(i) for i in range(1, 10)] + ["0"] + [f"C+{i}" for i in range(1, 10)] + ["C+0"]
TARGET_KEYS = [f"F{i}" for i in range(1, 8)]        # F1 = diri sendiri, F2..F7 = anggota party ke-1..6

# panduan verifikasi di game asli, ditampilkan di jendela dalam aplikasi (versi lengkap: PANDUAN-VERIFIKASI.md)
VERIFY_GUIDE = """Pastikan bot membaca layar game dengan tepat sebelum ditinggal lama. Lakukan sekali per \
karakter / map baru. Semua berkas diagnostik ada di folder "diagnostik/" (tombol "Buka folder diagnostik" di \
bawah). Untuk uji aman pakai akun test, jangan akun utama.

0. SIAPKAN
   • Buka game, login, masuk ke map.
   • Klik Kalibrasi sekali.
   • Aktifkan Setelan → Tampilan → "Tandai area di preview" (kotak penanda muncul di atas game).

1. BAR HP / MP & EXP (OCR)
   • Kotak HP (merah) & MP (biru) harus pas di bar HP/MP kiri atas.
   • Angka di kartu HP/MP harus SAMA dengan angka asli di game; EXP % mendekati nilai game.
   • Diagnostik: diagnostik/kalib-vitals.png

2. TARGET MONSTER
   • Tekan Tab ke monster. Kotak TARGET harus menyala hijau di bar HP monster dan berkurang saat diserang.
   • Nama monster terbaca: diagnostik/nama-monster/

3. SKILL
   • Tab Log menampilkan tiap serangan skill ("Serang monster (skill)") saat ada target.
   • Pastikan tombol skill di tab Skill cocok dengan hotbar di game.

4. BUFF
   • Chip "Ikon buff dipelajari" di atas jadi ✔ setelah buff pertama. Diagnostik: diagnostik/kalib-buff.png

5. PETA & TITIK BERBURU
   • Klik Mulai, buka peta dunia (W). Titik + radius merah harus di posisi karakter yang benar.
   • Diagnostik: diagnostik/kalib-map.png, kalib-map-walk.png

6. CAPTCHA
   • "Verify Captcha" dijawab otomatis (cek Log + log captcha Excel). Kalau tak dikenali, bot menyimpan
     diagnostik/kalib-captcha-miss.png — kirim gambar itu.

7. LOGIN OTOMATIS
   • Kalau login macet / layar tak dikenali, dump di diagnostik/login/

KALAU ADA YANG SALAH
   Klik "Buat laporan (zip)" di bawah → file laporan-diagnostik-<tanggal>.zip muncul di folder program.
   Kirim zip itu ke pembuat bot.
"""
MODES = {"Chrome milik bot  ★": "browser", "Chrome biasa": "window"}
MODE_INFO = {
    "browser": (
        "✔  PC tetap bisa dipakai — misal sambil nonton YouTube\n\n"
        "• Bot membuka jendela Chrome sendiri. Login sekali di situ (tersimpan untuk berikutnya).\n"
        "• Jendela boleh disembunyikan / ketutup jendela lain; tombol & klik bot tidak bentrok dengan Anda.\n"
        "• Buka YouTube dll. di Chrome Anda sendiri — JANGAN buka tab lain di jendela Chrome milik bot.\n"
        "• Jangan main game ini di Chrome biasa dengan akun yang sama (bisa ke-logout).\n"
        "• Jangan biarkan PC sleep/hibernate. Kalau PC berat, bot bisa telat minum potion."),
    "window": (
        "⚠  Bot membaca Chrome yang sudah Anda buka, tapi PC TIDAK bisa dipakai\n\n"
        "• Jendela game harus tampil di depan; kalau ketutup/di-minimize, bot berhenti sementara.\n"
        "• Bot memakai keyboard & mouse asli, jadi tombolnya bisa nyasar ke aplikasi lain.\n"
        "• Judul tab harus mengandung \"Odyssey Luna - Google Chrome\"."),
}
PREVIEW_W = 480
PREVIEW_H = PREVIEW_W * 9 // 16
FONT = "Segoe UI"

# ---------- palette ----------
# The accent / semantic colours below stay the same in both themes (they read fine on dark and light
# surfaces); only the surface / text colours are swapped by apply_palette() for the light theme.
ACCENT = "#4f8cff"           # soft blue accent
ACCENT_HOVER = "#6a9eff"
GOLD = "#f5c451"             # highlights / "mine"
GREEN = "#34d08a"
GREEN_HOVER = "#45e0a0"
AMBER = "#e8962a"
AMBER_HOVER = "#f4a83c"
RED = "#ff6b79"
BLUE = "#4fb0ff"
SWITCH_OFF = "#a23642"       # switch track when OFF = red (ON = green), so the state is always visible

# surface / text colours, filled by apply_palette() — start on the dark theme so any module-level use
# (and the import-time default) is valid before the app picks the saved theme.
BG = SURFACE = SURFACE2 = BORDER = TEXT = MUTED = TITLE = DISABLED = DISABLED_TEXT = ""

THEMES = {
    "dark": {   # dark modern minimalist (near-black panels)
        "appearance": "dark",
        "BG": "#070a11", "SURFACE": "#121826", "SURFACE2": "#222b3d", "BORDER": "#2d394d",
        "TEXT": "#e8edf7", "MUTED": "#8a93a8", "TITLE": "#0e1726",
        "DISABLED": "#182030", "DISABLED_TEXT": "#59627a",
    },
    "light": {  # soft light theme (white panels on a cool grey window)
        "appearance": "light",
        "BG": "#eef1f6", "SURFACE": "#ffffff", "SURFACE2": "#e7ecf4", "BORDER": "#c7d0e0",
        "TEXT": "#1b2330", "MUTED": "#5e6a80", "TITLE": "#dde6f5",
        "DISABLED": "#dde3ec", "DISABLED_TEXT": "#9aa6ba",
    },
    "monokai": {    # Monokai (as in VS Code): olive-black panels, pink / green / yellow / purple accents
        "appearance": "dark",
        "BG": "#1e1f1c", "SURFACE": "#272822", "SURFACE2": "#3e3d32", "BORDER": "#49483e",
        "TEXT": "#f8f8f2", "MUTED": "#a59f85", "TITLE": "#2d2e27",
        "DISABLED": "#2f302a", "DISABLED_TEXT": "#75715e",
        # accents too (the other themes keep the default ones below)
        "ACCENT": "#9668f5", "ACCENT_HOVER": "#ae81ff", "GOLD": "#e6db74",
        "GREEN": "#7fae22", "GREEN_HOVER": "#a6e22e", "AMBER": "#e8860f", "AMBER_HOVER": "#fd971f",
        "RED": "#f92672", "BLUE": "#66d9ef", "SWITCH_OFF": "#a3204f",
        "SB_BG": "#414339", "SB_BTN": "#5b5d4e", "SB_BTN_HOVER": "#75715e",
    },
}
THEME_NAMES = {"Monokai": "monokai", "Gelap": "dark", "Terang": "light"}   # label in Pengaturan -> key in config
DEFAULT_THEME = "monokai"
# accent / status-bar colours: themes may override them (Monokai does); these are the defaults
_ACCENT_KEYS = ("ACCENT", "ACCENT_HOVER", "GOLD", "GREEN", "GREEN_HOVER", "AMBER", "AMBER_HOVER", "RED", "BLUE",
                "SWITCH_OFF", "SB_BG", "SB_BTN", "SB_BTN_HOVER")
SB_BG, SB_BTN, SB_BTN_HOVER = ACCENT, "#1d4fb8", "#2a5fd0"      # status bar along the bottom
_ACCENT_DEFAULTS = {k: globals()[k] for k in _ACCENT_KEYS}


def apply_palette(name):
    """Swap the surface / text (and, for Monokai, accent) colours to the chosen theme. Call before building the UI."""
    theme = THEMES.get(name) or THEMES[DEFAULT_THEME]
    g = globals()
    for k in ("BG", "SURFACE", "SURFACE2", "BORDER", "TEXT", "MUTED", "TITLE", "DISABLED", "DISABLED_TEXT"):
        g[k] = theme[k]
    for k in _ACCENT_KEYS:
        g[k] = theme.get(k, _ACCENT_DEFAULTS[k])
    g["STATUS_COLORS"] = {"Berburu": g["GREEN"], "Pulihkan & balik": g["BLUE"], "Jeda": g["AMBER"],
                          "Balik untuk jeda": g["AMBER"], "Bangkit...": g["RED"], "Pause": g["AMBER"],
                          "Kalibrasi...": g["ACCENT"], "Membuka game...": g["BLUE"],
                          "Login otomatis...": g["BLUE"]}
    try:
        ctk.set_appearance_mode(theme["appearance"])
    except Exception:
        pass


apply_palette("dark")        # import-time default; App.__init__ re-applies the saved theme

# widget text / size scaling: label shown in Pengaturan -> customtkinter scale factor
UI_SCALES = {"Kecil": 0.9, "Normal": 1.0, "Besar": 1.12, "Sangat besar": 1.25}

PANEL_SIZES = {"Normal": 500, "Besar": 640}
NEW_GAME_TEXT = "+ Game Lagi"       # bot panel width when the game is inside the app
DEATH_ACTIONS = {"Here!": "here", "Safe zone": "safe", "Berhenti": "stop"}
STATUS_COLORS = {"Berburu": GREEN, "Pulihkan & balik": BLUE, "Jeda": AMBER, "Balik untuk jeda": AMBER, "Bangkit...": RED, "Pause": AMBER, "Kalibrasi...": ACCENT, "Membuka game...": BLUE, "Login otomatis...": BLUE}

ctk.set_default_color_theme("blue")


def _apply_theme():
    """Recolor the default widgets so every control matches the palette."""
    t = ctk.ThemeManager.theme

    def put(widget, **kw):
        for k, v in kw.items():
            t[widget][k] = [v, v]

    put("CTk", fg_color=BG)
    put("CTkFrame", fg_color=SURFACE, top_fg_color=SURFACE, border_color=BORDER)
    put("CTkLabel", text_color=TEXT)
    put("CTkButton", fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=TEXT, border_color=BORDER,
        text_color_disabled=DISABLED_TEXT)
    put("CTkEntry", fg_color=SURFACE2, border_color=BORDER, text_color=TEXT)
    put("CTkOptionMenu", fg_color=SURFACE2, button_color=BORDER, button_hover_color=ACCENT, text_color=TEXT)
    put("DropdownMenu", fg_color=SURFACE2, hover_color=ACCENT, text_color=TEXT)
    put("CTkCheckBox", fg_color=ACCENT, hover_color=ACCENT_HOVER, border_color=MUTED, text_color=TEXT)
    put("CTkSwitch", progress_color=GREEN, fg_color=SWITCH_OFF, button_color="#eef4fb",
        button_hover_color="#ffffff", text_color=TEXT)
    put("CTkSlider", fg_color=BORDER, progress_color=ACCENT, button_color=TEXT, button_hover_color=GOLD)
    put("CTkProgressBar", fg_color=SURFACE2, border_color=BORDER)
    put("CTkScrollbar", button_color=BORDER, button_hover_color=ACCENT)
    put("CTkScrollableFrame", label_fg_color=SURFACE)
    put("CTkTextbox", fg_color=BG, border_color=BORDER, text_color=TEXT,
        scrollbar_button_color=BORDER, scrollbar_button_hover_color=ACCENT)
    put("CTkSegmentedButton", fg_color=SURFACE2, selected_color=ACCENT, selected_hover_color=ACCENT_HOVER,
        unselected_color=SURFACE2, unselected_hover_color=BORDER, text_color=TEXT)


def F(size=13, weight="normal"):
    return ctk.CTkFont(family=FONT, size=size, weight=weight)


class QueueLogHandler(logging.Handler):
    def __init__(self, q):
        super().__init__()
        self.q = q

    def emit(self, record):
        self.q.put((record.levelno, self.format(record)))


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.withdraw()                     # stay hidden until configured (the startup profile picker runs first)
        instance.claim()                    # copy #1, #2, ... of the app: own Chrome profile, own log
        account = self._pick_account()      # account this window logs in with (or None)
        login_override = self._login_override()
        if self._startup_prompt_needed():   # opened by hand with accounts saved: ask which profile to open
            account = self._startup_pick(account)
            if getattr(self, "_startup_login", None):   # character / channel / server picked in that dialog
                login_override = self._startup_login    # this window only (Pengaturan > Akun stays as it is)
        self.deiconify()
        if account:                         # bot settings of that game character (not of the window number)
            who = {**account, **(login_override or {})}
            config.use_character(who["username"], who["character"], accounts.number_of(account["username"]))
        self.title(f"v{__version__} · Luna Hunting Bot" + instance.title_suffix())
        self.geometry("1180x740")
        self.minsize(1080, 680)
        ico = config.BUNDLE / "icon.ico"
        if ico.exists():
            self.iconbitmap(str(ico))

        self.cfg = config.load()
        ui0 = self.cfg.get("ui") or {}
        self._theme = ui0.get("theme") if ui0.get("theme") in THEMES else DEFAULT_THEME
        apply_palette(self._theme)
        self._scale_name = ui0.get("scale") if ui0.get("scale") in UI_SCALES else "Normal"
        try:
            ctk.set_widget_scaling(UI_SCALES[self._scale_name])
        except Exception:
            pass
        _apply_theme()
        self.configure(fg_color=BG)
        self.log_q = queue.Queue()
        h = QueueLogHandler(self.log_q)
        h.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))
        logger = logging.getLogger("lunabot")
        logger.setLevel(logging.INFO)
        logger.addHandler(h)
        fh = logging.FileHandler(instance.log_path(), encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%Y-%m-%d %H:%M:%S"))   # with time: to analyse
        logger.addHandler(fh)
        try:
            from lunabot import diag
            logger.addHandler(diag.char_log_handler())   # karakter/<nama>/log/bot.log: kept after the app closes
        except Exception as e:
            logger.warning("Log per karakter tidak bisa dibuat: %s", e)
        try:
            from lunabot import diag
            diag.activity_logger()              # diagnostik/aktivitas*.log: everything the bot did, in time order
        except Exception:
            pass
        cur = config.current_path()
        where = f"{cur.parent.name}" if cur.parent != config.ROOT else cur.name
        self._profile_name = where if cur.parent != config.ROOT else (
            "jendela #%d" % instance.SLOT if instance.SLOT > 1 else "utama")
        try:
            from lunabot import diag
            last = diag.last_close_note()       # the app closed by itself last time: say why, with the picture
            if last:
                logger.warning("Terakhir kali aplikasi ditutup otomatis:")
                for ln in last.strip().splitlines():
                    logger.warning("   %s", ln)
                logger.info("Log lengkap karakter ini: %s", diag.char_log_dir().resolve().as_uri())
        except Exception:
            pass
        if account:
            logger.info("Pengaturan bot milik karakter: %s (folder karakter/).", where)
        elif instance.SLOT > 1:
            logger.info("Aplikasi #%d: profil Chrome sendiri (%s) & pengaturan bot sendiri (%s).", instance.SLOT,
                        instance.profile_name((self.cfg.get("browser") or {}).get("profile_dir", "browser-profile")),
                        where)

        ui = self.cfg.get("ui") or {}
        self.combined = self.cfg.get("mode", "browser") == "browser" and ui.get("combined", True)
        self.worker = BotWorker(copy.deepcopy(self.cfg))
        self.worker.show_preview = not self.combined     # game visible itself: no extra screen grabs
        self.worker.slot = instance.SLOT
        self.worker.account = account
        self.worker.account_chosen = "--account" in sys.argv or getattr(self, "_startup_open", False)
        self.worker.login_override = login_override
        instance.set_account(self.worker.account["username"] if self.worker.account else "")
        self.worker.start()
        self._hidden = False
        self._wrap = 370 if self.combined else 480     # combined: the panel is narrower (icon bar beside it)
        self.preview = None
        if self.combined:
            self._build_combined(ui)
        else:
            self.grid_columnconfigure(0, weight=0)
            self.grid_columnconfigure(1, weight=1)
            self.grid_rowconfigure(1, weight=1)
            self._build_header()
            self._build_left()
            self._build_right()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self._idle = IdleWatch()
        self._mouse = MouseWatch()              # player moving the mouse over the game: camera turns wait
        self._active_at = time.time()       # last hunting progress (kill / EXP) or user touch on this window
        self._progress = None
        self._idle_warned = False
        self.after(200, self.refresh)
        self.after(1500, lambda: __import__("lunabot.notify", fromlist=["warm"]).warm())  # quick first toast
        self._shown_frame = None
        self._big = None
        self._chart_samples = []        # (elapsed_s, exp_pct, kills) sampled while hunting, for the session chart
        self._chart_at = 0.0
        self._stat_epoch = None         # worker.started_at of the current session: resets chart + captcha count
        self._captcha_count = 0         # captcha windows seen this session
        self._dash = None               # the "Semua Jendela" dashboard window, when open
        self._wizard = None             # the first-run guide window, when open
        self._vguide = None             # the in-game verification guide window, when open
        self.after(250, self.refresh_preview)
        self.after(1500, self._publish_state_loop)   # share this window's live status with the dashboard
        self.after(300, self._map_overlay_loop)     # draw the map overlay on its own fast, light loop
        launched_to_play = "--open" in sys.argv or getattr(self, "_startup_open", False)
        if launched_to_play:                # launched to play: open the game now
            self.after(1500, self.open_game)
        else:                               # opened by hand & first run: show the guide once
            self.after(1800, lambda: self.open_wizard(force=False))

    @staticmethod
    def _logo(size):
        try:
            img = Image.open(config.BUNDLE / "icon.ico").convert("RGBA")
            return ctk.CTkImage(light_image=img, dark_image=img, size=(size, size))
        except Exception:
            return None

    _emoji_cache = {}

    @classmethod
    def _emoji_image(cls, ch, size=22, dim=False):
        """Full-color emoji rendered to a CTkImage (Tkinter itself only draws emoji monochrome).

        Uses Segoe UI Emoji (seguiemj.ttf) with embedded_color=True so the glyphs keep their
        real colors, matching the mockup. With dim=True the glyph is turned greyscale and faded,
        so a disabled button's icon reads as disabled too (CTk greys the text but not the image).
        Cached per (char, size, dim)."""
        key = (ch, size, dim)
        if key in cls._emoji_cache:
            return cls._emoji_cache[key]
        img = None
        try:
            # seguiemj glyphs render at fixed bitmap sizes (109 px); draw big then downscale sharp.
            # Draw on a canvas bigger than the glyph so nothing clips at the edges, crop to the real
            # ink, then scale KEEPING ASPECT RATIO into a size×size box (plain resize to a square
            # stretches non-square glyphs like 👁️ until they look huge / cut off).
            draw_px = 96
            font = ImageFont.truetype("C:/Windows/Fonts/seguiemj.ttf", draw_px)
            big = draw_px * 2
            canvas = Image.new("RGBA", (big, big), (0, 0, 0, 0))
            d = ImageDraw.Draw(canvas)
            d.text((big // 2, big // 2), ch, font=font, embedded_color=True, anchor="mm")
            bbox = canvas.getbbox()
            if bbox:
                canvas = canvas.crop(bbox)
            w, h = canvas.size
            inset = max(2, round(size * 0.12))          # keep the glyph a touch smaller than the box so it
            box = size - inset * 2                       # never touches / clips the edge
            scale = box / max(w, h)
            nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
            canvas = canvas.resize((nw, nh), Image.LANCZOS)
            # width fixed (consistent horizontal centering), height trimmed to the glyph + a small pad so the
            # label underneath sits close to the icon instead of under a tall square of empty space
            pad = max(1, inset // 2)
            out = Image.new("RGBA", (size, nh + pad * 2), (0, 0, 0, 0))
            out.paste(canvas, ((size - nw) // 2, pad), canvas)
            canvas = out
            if dim:
                r, g, b, al = canvas.split()
                grey = Image.merge("RGB", (r, g, b)).convert("L")          # monochrome
                al = al.point(lambda p: int(p * 0.45))                     # faded
                canvas = Image.merge("RGBA", (grey, grey, grey, al))
            img = ctk.CTkImage(light_image=canvas, dark_image=canvas, size=canvas.size)
        except Exception:
            img = None
        cls._emoji_cache[key] = img
        return img

    @staticmethod
    def _slot_icon(path, size=34):
        """CTkImage of a skill/buff slot icon saved at calibration, or None when there is no (valid) file."""
        try:
            if path and Path(path).is_file():
                img = Image.open(path).convert("RGBA")
                return ctk.CTkImage(light_image=img, dark_image=img, size=(size, size))
        except Exception:
            pass
        return None

    # ================= ONE WINDOW, VS Code style: icon bar | settings panel | game =================
    # (key, icon, title) of each view in the panel; Kontrol also holds the log
    VIEWS = [("home", "⌂", "KONTROL"), ("skill", "⚔", "SKILL & BUFF"),
             ("potion", "✚", "POTION"), ("set", "☰", "SETELAN PROFIL"), ("stat", "📊", "STATISTIK"),
             ("update", "⟳", "UPDATE")]
    BOTTOM_VIEWS = [("umum", "⚙", "PENGATURAN UMUM")]      # at the bottom of the icon bar (like VS Code's gear)
    SAVE_VIEWS = ("skill", "potion", "set", "umum")
    PROFILE_VIEWS = ("skill", "potion", "set")              # their settings belong to this character only      # views with settings to save: Simpan button under them

    def _build_combined(self, ui):
        self.panel_size = ctk.StringVar(value=ui.get("panel") if ui.get("panel") in PANEL_SIZES else "Normal")
        self.grid_columnconfigure(0, weight=0)          # icon bar
        self.grid_columnconfigure(1, weight=0)          # settings panel
        self.grid_columnconfigure(2, weight=1)          # game
        self.grid_rowconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=0)             # status bar (under the two left columns only)
        self._build_activity_bar()
        # icon bar + panel together are exactly as wide as the old bot panel -> the game keeps its old size
        self.sidebar = ctk.CTkFrame(self, fg_color=BG, corner_radius=0,
                                    width=PANEL_SIZES[self.panel_size.get()] - self.ACT_W)
        self.sidebar.grid(row=0, column=1, sticky="nsw")
        self.sidebar.grid_propagate(False)
        self.sidebar.grid_columnconfigure(0, weight=1)
        self.sidebar.grid_rowconfigure(1, weight=1)
        head = ctk.CTkFrame(self.sidebar, fg_color="transparent", height=36)
        head.grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 0))
        self._side_title = ctk.CTkLabel(head, text="", font=F(11, "bold"), text_color=MUTED, height=28)
        self._side_title.pack(side="left")
        self._side_scope = ctk.CTkLabel(head, text="", font=F(10), text_color=MUTED, height=28)
        self._side_scope.pack(side="right")
        self._side_body = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        self._side_body.grid(row=1, column=0, sticky="nsew")
        self._build_views(self._side_body)
        self.btn_save = ctk.CTkButton(self.sidebar, text="💾  Simpan Pengaturan", height=42, corner_radius=12,
                                      font=F(14, "bold"), command=self.save_settings)
        self.btn_save.grid(row=2, column=0, sticky="ew", padx=12, pady=(8, 12))
        self._show_view("home")
        self._build_status_bar()

        self.game_host = tk.Frame(self, bg="#000000", highlightthickness=0, bd=0)
        self.game_host.grid(row=0, column=2, rowspan=2, sticky="nsew")     # full height, as before
        self.game_ph = ctk.CTkLabel(self.game_host, text="\nGame akan tampil di sini\nKlik  \u201cBuka Game\u201d  di menu Kontrol (ikon \u2302)",
                                    image=self._logo(96), compound="top", font=F(15), text_color=MUTED,
                                    fg_color="#000000")
        self.game_ph.place(relx=0.5, rely=0.5, anchor="center")
        self.game_host.bind("<Configure>", lambda _: self._schedule_fit())
        self._fit_job = None

        # privacy cover: a plain screen over the game; the game keeps running (and the bot keeps seeing it)
        self.cover = tk.Frame(self.game_host, bg=BG, highlightthickness=0, bd=0)
        box = ctk.CTkFrame(self.cover, fg_color=SURFACE, corner_radius=14, border_width=1, border_color=BORDER)
        box.place(relx=0.5, rely=0.5, anchor="center")
        ctk.CTkLabel(box, text="Layar disembunyikan", font=F(15, "bold"), text_color=MUTED).pack(padx=40, pady=(22, 4))
        ctk.CTkLabel(box, text="Bot tetap berjalan di belakang.", font=F(12), text_color=MUTED).pack(padx=40)
        ctk.CTkButton(box, text="Tampilkan Game", width=160, height=36, corner_radius=10, font=F(13, "bold"),
                      command=self.toggle_game).pack(pady=(14, 22))
        # ON / PAUSE toast: a see-through popup over the game for a moment when the bot starts or pauses (a
        # window of the app, not part of the page: the bot's screenshots of the game never contain it)
        self.toast = Overlay(self, alpha=0.75, font_size=28)
        self.feed = ActionFeed(self)            # what the bot pressed / clicked and why, right-middle
        self.feed_skill = SkillFeed(self)       # pemantau skill TERPISAH (release/cooldown), tepat di bawah feed
        self.status_badge = StatusBadge(self)   # small: "bot aktif", camera turns on / paused (countdown)
        self.map_overlay = MapOverlay(self)     # translucent radius area over the open world map
        self.map_center = MapCenter(self)       # dense red dot at the hunting spot, above the faint radius area
        self.map_radar = MapRadar(self)         # radar sweep on the pin while the map scale is still being learned
        self.annot_overlay = AnnotateOverlay(self)   # "Tandai area di preview": bot's view boxes over the game
        self.inspector = InspectorOverlay(self)      # inspektur area baca (info + kalibrasi manual), menutupi game
        self._ov_fr = self._ov_info = None      # cache: last frame detect_map ran on + its result (per-frame, not per-tick)
        self._popups = (self.toast, self.feed, self.feed_skill, self.status_badge, self.map_overlay,
                        self.map_center, self.map_radar, self.annot_overlay, self.inspector)
        self._badge_state = None
        self._toast_job = None
        self.game_hidden = bool(ui.get("hide_game", False))
        if self.game_hidden:
            self.after(200, self._apply_cover)
        self.bind("<Control-h>", lambda _: self.toggle_game())
        # a normal maximized window: title bar with minimize / maximize / close stays
        self.after(150, lambda: self.state("zoomed"))

    ACT_W = 40          # icon bar width (CTk units, scaled with the text size like the panel)

    def _build_activity_bar(self):
        """Column 1: thin bar of icons (like VS Code). An icon opens its view in the panel next to it."""
        bar = ctk.CTkFrame(self, fg_color=TITLE, corner_radius=0, width=self.ACT_W)
        bar.grid(row=0, column=0, sticky="ns")
        bar.pack_propagate(False)
        tk.Frame(bar, bg=BORDER, width=1).pack(side="right", fill="y")
        logo = self._logo(22)
        ctk.CTkLabel(bar, text="" if logo else "☾", image=logo, font=F(15), text_color=GOLD,
                     fg_color=TITLE, width=38, height=34).pack(side="top", pady=(6, 4))
        self._act_btns = {}
        for key, icon, title in self.VIEWS:
            self._act_btns[key] = self._activity_button(bar, icon, title.capitalize(),
                                                        lambda k=key: self._show_view(k), side="top")
        # bottom: general settings (all profiles), then tools that open their own window
        self._activity_button(bar, "❔", "Panduan / bantuan", lambda: self.open_wizard(force=True),
                              side="bottom", pady=(0, 8))
        for key, icon, title in self.BOTTOM_VIEWS:
            self._act_btns[key] = self._activity_button(bar, icon, "Pengaturan umum (semua profil)",
                                                        lambda k=key: self._show_view(k), side="bottom")
        self._activity_button(bar, "🖥", "Semua jendela (dashboard)", self.open_dashboard, side="bottom")

    def _activity_button(self, bar, icon, tip, command, side="top", pady=0):
        row = tk.Frame(bar, bg=TITLE, highlightthickness=0, bd=0)
        row.pack(side=side, fill="x", pady=pady)
        ind = tk.Frame(row, bg=TITLE, width=2, highlightthickness=0, bd=0)       # active marker (left edge)
        ind.pack(side="left", fill="y")
        btn = ctk.CTkButton(row, text=icon, width=34, height=34, corner_radius=6, font=F(15),
                            fg_color="transparent", hover_color=SURFACE2, text_color=MUTED, command=command)
        btn.pack(side="left", padx=(0, 3), pady=1)
        self._tooltip(btn, tip)
        return btn, ind

    def _tooltip(self, widget, text):
        """Small label next to an icon while the mouse is on it."""
        tip = {"win": None}

        def show(_e=None):
            if tip["win"] is not None:
                return
            w = tk.Toplevel(self)
            w.overrideredirect(True)
            w.attributes("-topmost", True)
            tk.Label(w, text=text, bg=SURFACE2, fg=TEXT, font=(FONT, 10, "bold"), padx=8, pady=4,
                     highlightthickness=1, highlightbackground=BORDER).pack()
            w.geometry("+%d+%d" % (widget.winfo_rootx() + widget.winfo_width() + 6,
                                   widget.winfo_rooty() + widget.winfo_height() // 2 - 12))
            tip["win"] = w

        def hide(_e=None):
            if tip["win"] is not None:
                tip["win"].destroy()
                tip["win"] = None
        widget.bind("<Enter>", show, add="+")
        widget.bind("<Leave>", hide, add="+")
        widget.bind("<ButtonPress>", hide, add="+")

    def _build_views(self, parent):
        """Column 2: one frame per view, only the chosen one is shown. Kontrol = brand, status, buttons + log."""
        self._tab_panels = {}
        home = ctk.CTkFrame(parent, fg_color="transparent")
        self._tab_panels["home"] = home
        self._build_header(home)
        self._build_left(home)
        logwrap = ctk.CTkFrame(home, fg_color="transparent")
        logwrap.pack(fill="both", expand=True, padx=12, pady=(8, 6))
        ctk.CTkLabel(logwrap, text="LOG", font=F(9, "bold"), text_color=MUTED, height=16).pack(anchor="w")
        self._build_log(logwrap)
        for key, _icon, _title in self.VIEWS[1:] + self.BOTTOM_VIEWS:
            card = ctk.CTkFrame(parent, corner_radius=12, fg_color=SURFACE, border_width=1, border_color=BORDER)
            inner = (ctk.CTkScrollableFrame(card, fg_color="transparent") if key == "stat"
                     else ctk.CTkFrame(card, fg_color="transparent"))
            inner.pack(fill="both", expand=True, padx=8 if key == "skill" else 12, pady=8 if key == "skill" else 12)
            card._inner = inner
            self._tab_panels[key] = card
        inner = lambda k: self._tab_panels[k]._inner
        # skill list on top, buff list under it (one view; each half scrolls on its own)
        sb = inner("skill")
        sb.grid_columnconfigure(0, weight=1)
        for r, (title, build) in enumerate((("SKILL", self._build_skill_tab), ("BUFF", self._build_buff_tab))):
            sec = ctk.CTkFrame(sb, fg_color="transparent")
            sec.grid(row=r, column=0, sticky="nsew", pady=(0 if r == 0 else 10, 0))
            sb.grid_rowconfigure(r, weight=1)      # spare height shared out -> the rows grow to fill it
            top = ctk.CTkFrame(sec, fg_color="transparent")
            top.pack(fill="x")
            ctk.CTkLabel(top, text=title, font=F(10, "bold"), text_color=GOLD, height=18).pack(side="left", padx=2)
            build(sec)
        self._build_potion_tab(inner("potion"))
        self._build_stat_tab(inner("stat"))
        self.gen = {}
        self._build_general_tab(inner("set"), self.PROFILE_SECTIONS)
        gen = inner("umum")
        self._build_general_tab(gen, self.GENERAL_SECTIONS)
        gen.bind("<Configure>", lambda e: self.mode_info.configure(wraplength=max(250, e.width - 60)), add="+")
        self._build_update_tab(inner("update"))

    def _show_view(self, key):
        self._cur_tab = key
        for k, panel in self._tab_panels.items():
            panel.pack_forget()
        pad = (0, 0) if key == "home" else (12, 12)
        self._tab_panels[key].pack(fill="both", expand=True, padx=pad, pady=(4, 0 if key == "home" else 4))
        for k, (btn, ind) in self._act_btns.items():
            on = k == key
            btn.configure(text_color=TEXT if on else MUTED, fg_color=SURFACE2 if on else "transparent")
            ind.configure(bg=ACCENT if on else TITLE)
        self._side_title.configure(text=dict((k, t) for k, _i, t in self.VIEWS + self.BOTTOM_VIEWS)[key])
        self._side_scope.configure(
            text=("👤 profil: " + self._profile_name) if key in self.PROFILE_VIEWS else
            ("🌐 berlaku untuk semua profil" if key == "umum" else ""),
            text_color=GOLD if key in self.PROFILE_VIEWS else BLUE)
        if key in self.SAVE_VIEWS:
            self.btn_save.grid()
        else:
            self.btn_save.grid_remove()
        if key == "stat":
            try:
                self._update_stat_tab(self.worker, self.worker.bot, self.worker.bot.stats if self.worker.bot else {})
            except Exception:
                pass

    def _build_status_bar(self):
        """Thin bar under the two left columns (like VS Code's): status, kills, time + start / pause, in view
        whatever panel is open. Not under the game: the game keeps its full height."""
        bar = ctk.CTkFrame(self, fg_color=SB_BG, corner_radius=0, height=28)
        bar.grid(row=1, column=0, columnspan=2, sticky="ew")
        bar.pack_propagate(False)
        white = "#ffffff"
        self.sb_dot = ctk.CTkLabel(bar, text="●", font=F(12), text_color=white, height=26)
        self.sb_dot.pack(side="left", padx=(12, 4))
        self.sb_status = ctk.CTkLabel(bar, text="", font=F(11, "bold"), text_color=white, height=26)
        self.sb_status.pack(side="left", padx=(0, 14))
        self.sb_kills = ctk.CTkLabel(bar, text="", font=F(11), text_color=white, height=26)
        self.sb_kills.pack(side="left", padx=(0, 14))
        self.sb_time = ctk.CTkLabel(bar, text="", font=F(11), text_color=white, height=26)
        self.sb_time.pack(side="left")
        self.sb_main = ctk.CTkButton(bar, text="▶  Mulai", width=96, height=22, corner_radius=6,
                                     font=F(11, "bold"), fg_color=SB_BTN, hover_color=SB_BTN_HOVER,
                                     text_color=white, text_color_disabled="#b9b9b0", command=self.toggle_run)
        self.sb_main.pack(side="right", padx=(0, 8), pady=3)

    def _update_status_bar(self, w, stats, el):
        if not hasattr(self, "sb_status"):
            return
        self.sb_status.configure(text=w.status or "-")
        col = STATUS_COLORS.get(w.status, "#ffffff")
        self.sb_dot.configure(text_color="#ffffff" if col == ACCENT else col)    # accent dot vanishes on the bar
        kills = stats.get("kills")
        self.sb_kills.configure(text=f"⚔ Kill {kills if kills is not None else '-'}")
        self.sb_time.configure(text=f"⏱ {el // 3600:02d}:{el % 3600 // 60:02d}:{el % 60:02d}")

    def _schedule_fit(self):
        if self._fit_job:
            self.after_cancel(self._fit_job)
        self._fit_job = self.after(120, self._fit_game)

    def _fit_game(self):
        self._fit_job = None
        io = self.worker.io
        if io is not None and getattr(io, "embedded", False):
            io.resize(self.game_host.winfo_width(), self.game_host.winfo_height())


    def set_panel_size(self, name):
        self.sidebar.configure(width=PANEL_SIZES[name] - self.ACT_W)   # + icon bar = the old panel width
        saved = config.load()
        saved.setdefault("ui", {})["panel"] = name      # remembered without touching other unsaved settings
        config.save(saved)
        config.save_global_settings(saved)
        self.cfg.setdefault("ui", {})["panel"] = name

    def _apply_scale(self, name):
        """Text / widget size: applies live (customtkinter rescales every widget) and is remembered."""
        self._scale_name = name
        try:
            ctk.set_widget_scaling(UI_SCALES.get(name, 1.0))
        except Exception:
            pass
        saved = config.load()
        saved.setdefault("ui", {})["scale"] = name
        config.save(saved)
        config.save_global_settings(saved)
        self.cfg.setdefault("ui", {})["scale"] = name

    def open_game(self):
        if self.combined:
            self.update_idletasks()
            self.worker.send("open", (self.game_host.winfo_id(), self.game_host.winfo_width(),
                                      self.game_host.winfo_height()))
        else:
            self.worker.send("open")

    # ================= HEADER (brand row, dark-modern) =================
    def _compact(self):
        """VS Code layout: the Kontrol view is drawn small and dense."""
        return bool(getattr(self, "_act_btns", None))

    def _build_header_compact(self, parent):
        """One thin line: account on the left, status on the right (logo / version: icon bar & title bar)."""
        bar = ctk.CTkFrame(parent, fg_color="transparent", height=24)
        bar.pack(fill="x", padx=12, pady=(2, 0))
        self.account_lbl = ctk.CTkLabel(bar, text="", font=F(11, "bold"), text_color=MUTED, height=22)
        self.account_lbl.pack(side="left")
        self._show_account()
        self.status_lbl = ctk.CTkLabel(bar, text="", font=F(11, "bold"), height=22)
        self.status_lbl.pack(side="right")
        self.status_dot = ctk.CTkLabel(bar, text="●", font=F(11), text_color=MUTED, height=22)
        self.status_dot.pack(side="right", padx=(0, 4))

    def _build_header(self, parent=None):
        if parent is not None and self._compact():
            return self._build_header_compact(parent)
        bar = ctk.CTkFrame(parent or self, fg_color="transparent")
        if parent:
            bar.pack(fill="x", padx=14, pady=(12, 4))
        else:
            bar.grid(row=0, column=0, columnspan=2, sticky="ew", padx=20, pady=(14, 4))
        bar.grid_columnconfigure(1, weight=1)

        # rounded gradient-ish logo tile
        logo_tile = ctk.CTkFrame(bar, width=42, height=42, corner_radius=12, fg_color=SURFACE2,
                                 border_width=1, border_color=BORDER)
        logo_tile.grid(row=0, column=0, rowspan=2, padx=(0, 11))
        logo_tile.grid_propagate(False)
        img = self._logo(26)
        ctk.CTkLabel(logo_tile, text="" if img else "☾", image=img, font=F(22), text_color=GOLD).place(
            relx=0.5, rely=0.5, anchor="center")

        title = ctk.CTkFrame(bar, fg_color="transparent")
        title.grid(row=0, column=1, sticky="w")
        ctk.CTkLabel(title, text="LUNA", font=F(15, "bold"), text_color=GOLD, height=18).pack(side="left")
        ctk.CTkLabel(title, text=" HUNTING BOT", font=F(15, "bold"), height=18).pack(side="left", padx=(3, 0))

        sub = ctk.CTkFrame(bar, fg_color="transparent")
        sub.grid(row=1, column=1, sticky="w", pady=(4, 0))
        chip = ctk.CTkLabel(sub, text=f"v{__version__}", font=F(10, "bold"), text_color=MUTED, fg_color=SURFACE2,
                            corner_radius=10, height=18, width=46)
        chip.pack(side="left", padx=(0, 7))
        self.account_lbl = ctk.CTkLabel(sub, text="", font=F(11, "bold"), text_color=MUTED, height=18)
        self.account_lbl.pack(side="left")
        self._show_account()

        # quick tools: dashboard (all windows) + help/wizard
        if not getattr(self, "_act_btns", None):     # VS Code layout: these sit in the icon bar instead
            tools = ctk.CTkFrame(bar, fg_color="transparent")
            tools.grid(row=0, column=2, rowspan=2, sticky="e", padx=(0, 8))
            tbtn = dict(width=34, height=30, corner_radius=9, fg_color=SURFACE2, hover_color=ACCENT,
                        border_width=1, border_color=BORDER, font=F(15, "bold"), text_color=TEXT)
            ctk.CTkButton(tools, text="🖥", command=self.open_dashboard, **tbtn).pack(side="left", padx=(0, 5))
            ctk.CTkButton(tools, text="❔", command=lambda: self.open_wizard(force=True), **tbtn).pack(side="left")

        # status pill (soft-tinted, pushed to the right)
        pill = ctk.CTkFrame(bar, fg_color=SURFACE, corner_radius=16, border_width=1, border_color=BORDER)
        pill.grid(row=0, column=3, rowspan=2, sticky="e")
        self.status_dot = ctk.CTkLabel(pill, text="●", font=F(13), text_color=MUTED, height=24)
        self.status_dot.pack(side="left", padx=(12, 5), pady=5)
        self.status_lbl = ctk.CTkLabel(pill, text="", font=F(12, "bold"), height=24)
        self.status_lbl.pack(side="left", padx=(0, 13), pady=5)

    # ================= LEFT: preview, status, controls =================
    def _build_left(self, parent=None):
        if parent:
            left = ctk.CTkFrame(parent, fg_color="transparent")
            left.pack(fill="x", padx=12)
        else:
            # fixed width, so long numbers in the stat cards never push the settings panel aside
            left = ctk.CTkFrame(self, fg_color="transparent", width=PREVIEW_W + 14)
            left.grid(row=1, column=0, sticky="nsew", padx=(20, 8), pady=(4, 16))
            left.pack_propagate(False)
            self._build_preview(left)
        self._build_status(left)

    def _build_preview(self, left):
        pv = ctk.CTkFrame(left, corner_radius=12, border_width=1)
        pv.pack(fill="x")
        self.preview = ctk.CTkLabel(
            pv, text="\nPreview game muncul di sini\nKlik  “Buka Game”  untuk mulai",
            image=self._logo(72), compound="top",
            width=PREVIEW_W, height=PREVIEW_H, fg_color=BG, corner_radius=10,
            font=F(13), text_color=MUTED)
        self.preview.pack(padx=6, pady=6)
        self.preview.bind("<Double-Button-1>", lambda _: self.open_big_preview())
        ctk.CTkButton(pv, text="⛶", width=34, height=30, corner_radius=8, font=F(16, "bold"),
                      fg_color=SURFACE2, hover_color=ACCENT, border_width=1, border_color=BORDER,
                      command=self.open_big_preview).place(relx=1.0, x=-14, y=14, anchor="ne")

    def _build_status_compact(self, left):
        """Kontrol view, VS Code style: thin steps, slim vitals, one stats strip, small buttons."""
        gap = 6
        steps = ctk.CTkFrame(left, fg_color="transparent")
        steps.pack(fill="x", pady=(6, 0))
        self.step_lbls = []
        for i, name in enumerate(("Buka Game", "Masuk Map", "Kalibrasi", "Mulai")):
            lbl = ctk.CTkLabel(steps, text="", font=F(9, "bold"), corner_radius=5, height=20,
                               fg_color=SURFACE, text_color=MUTED)
            lbl.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 3, 0))
            steps.grid_columnconfigure(i, weight=1, uniform="step")
            self.step_lbls.append((lbl, name))
        card = ctk.CTkFrame(left, corner_radius=6, border_width=1)
        card.pack(fill="x", pady=(gap, 0))
        card.grid_columnconfigure(1, weight=1)
        self.hp_bar, self.hp_lbl = self._vital_row(card, "HP", RED, 0)
        self.mp_bar, self.mp_lbl = self._vital_row(card, "MP", BLUE, 1)
        self.exp_bar, self.exp_lbl = self._vital_row(card, "EXP", GOLD, 2)
        stats = ctk.CTkFrame(left, corner_radius=6, fg_color=BORDER)
        stats.pack(fill="x", pady=(gap, 0))
        self.stat_lbls = {}
        for i, (k, t, color) in enumerate([("kills", "KILL", GOLD), ("kph", "KILL/JAM", GOLD),
                                           ("xph", "EXP/JAM", GOLD), ("eta", "NAIK LVL", TEXT),
                                           ("time", "WAKTU", TEXT)]):
            cell = ctk.CTkFrame(stats, fg_color=SURFACE, corner_radius=0)
            cell.grid(row=0, column=i, sticky="nsew", padx=(1, 1 if i == 4 else 0), pady=1)
            stats.grid_columnconfigure(i, weight=1, uniform="stat")
            ctk.CTkLabel(cell, text=t, font=F(8, "bold"), text_color=MUTED, height=12).pack(pady=(3, 0))
            self.stat_lbls[k] = ctk.CTkLabel(cell, text="-", font=F(12, "bold"), text_color=color, height=17)
            self.stat_lbls[k].pack(pady=(0, 3))
        self.btn_main = ctk.CTkButton(left, text="", height=32, corner_radius=6, font=F(13, "bold"),
                                      command=self.toggle_run)
        self.btn_main.pack(fill="x", pady=(gap, 0))
        row = ctk.CTkFrame(left, fg_color="transparent")
        row.pack(fill="x", pady=(gap, 0))
        tool = dict(height=26, corner_radius=5, fg_color=SURFACE, hover_color=SURFACE2, border_width=1,
                    border_color=BORDER, font=F(10, "bold"), text_color=TEXT, compound="left")
        ic = 15
        self._ic_open = (self._emoji_image("🖥️", ic), self._emoji_image("🖥️", ic, dim=True))
        self._ic_cal = (self._emoji_image("🎯", ic), self._emoji_image("🎯", ic, dim=True))
        self._ic_reset = (self._emoji_image("🔄", ic), self._emoji_image("🔄", ic, dim=True))
        self._ic_hide = (self._emoji_image("🙈", ic), self._emoji_image("🙈", ic, dim=True))
        self._ic_show = (self._emoji_image("👀", ic), self._emoji_image("👀", ic, dim=True))
        self.btn_open = ctk.CTkButton(row, text="Buka", image=self._ic_open[0], command=self.open_game, **tool)
        self.btn_cal = ctk.CTkButton(row, text="Kalibrasi", image=self._ic_cal[0],
                                     command=lambda: self.worker.send("calibrate"), **tool)
        self.btn_vis = ctk.CTkButton(row, text="Sembunyi", image=self._ic_hide[0], command=self.toggle_window, **tool)
        self.btn_reset = ctk.CTkButton(row, text="Reset", image=self._ic_reset[0],
                                       command=lambda: self.worker.send("reset_stats"), **tool)
        btns = [self.btn_open, self.btn_cal, self.btn_vis, self.btn_reset]
        self.btn_new = None
        if self.cfg.get("mode", "browser") == "browser":
            plus = dict(tool)
            plus.update(text_color=ACCENT, border_color=ACCENT)
            self.btn_new = ctk.CTkButton(row, text="Game", image=self._emoji_image("➕", ic),
                                         command=self.open_another, **plus)
            btns.append(self.btn_new)
        for i, b in enumerate(btns):
            b.grid(row=0, column=i, padx=(0 if i == 0 else 4, 0), sticky="ew")
            row.grid_columnconfigure(i, weight=1, uniform="act")

    def _build_status(self, left):
        if self._compact():
            return self._build_status_compact(left)
        gap = 8
        # ---- stepper: 4 pills with step numbers, chevrons between ----
        steps = ctk.CTkFrame(left, fg_color="transparent")
        steps.pack(fill="x", pady=(8, 0))
        self.step_lbls = []
        for i, name in enumerate(("Buka Game", "Masuk Map", "Kalibrasi", "Mulai")):
            lbl = ctk.CTkLabel(steps, text="", font=F(10, "bold"), corner_radius=8, height=26,
                               fg_color=SURFACE, text_color=MUTED)
            lbl.grid(row=0, column=i * 2, sticky="ew")
            steps.grid_columnconfigure(i * 2, weight=1, uniform="step")
            if i < 3:
                ctk.CTkLabel(steps, text="›", font=F(13, "bold"), text_color=BORDER, width=12).grid(
                    row=0, column=i * 2 + 1)
            self.step_lbls.append((lbl, name))

        # ---- vitals: HP / MP / EXP as thin stacked bars inside one card ----
        card = ctk.CTkFrame(left, corner_radius=12, border_width=1)
        card.pack(fill="x", pady=(gap, 0))
        card.grid_columnconfigure(1, weight=1)
        self.hp_bar, self.hp_lbl = self._vital_row(card, "HP", RED, 0)
        self.mp_bar, self.mp_lbl = self._vital_row(card, "MP", BLUE, 1)
        self.exp_bar, self.exp_lbl = self._vital_row(card, "EXP", GOLD, 2)

        # ---- session stats: seamless 5-cell grid ----
        stats = ctk.CTkFrame(left, corner_radius=12, fg_color=BORDER)      # gaps show through as hairlines
        stats.pack(fill="x", pady=(gap, 0))
        self.stat_lbls = {}
        for i, (k, t, color) in enumerate([("kills", "KILL", GOLD), ("kph", "KILL/JAM", GOLD),
                                           ("xph", "EXP/JAM", GOLD), ("eta", "NAIK LVL", TEXT),
                                           ("time", "WAKTU", TEXT)]):
            cell = ctk.CTkFrame(stats, fg_color=SURFACE, corner_radius=0)
            cell.grid(row=0, column=i, sticky="nsew", padx=(1, 1 if i == 4 else 0), pady=1)
            stats.grid_columnconfigure(i, weight=1, uniform="stat")
            ctk.CTkLabel(cell, text=t, font=F(9, "bold"), text_color=MUTED, height=14).pack(pady=(7, 0))
            self.stat_lbls[k] = ctk.CTkLabel(cell, text="-", font=F(16, "bold"), text_color=color, height=22)
            self.stat_lbls[k].pack(pady=(0, 7))

        # ---- primary action: full-width ----
        self.btn_main = ctk.CTkButton(left, text="", height=46, corner_radius=12, font=F(16, "bold"),
                                      command=self.toggle_run)
        self.btn_main.pack(fill="x", pady=(gap, 0))

        # ---- secondary actions: 5-col grid, icon over label ----
        row = ctk.CTkFrame(left, fg_color="transparent")
        row.pack(fill="x", pady=(gap, 0))
        ghost = dict(height=52, corner_radius=9, fg_color=SURFACE, hover_color=SURFACE2, border_width=1,
                     border_color=BORDER, font=F(10, "bold"), text_color=TEXT, compound="top")
        ic = 25  # colored-emoji icon size (rendered via Pillow, kept as CTkImage refs below)
        # each icon: (bright, dimmed-monochrome) — _update_buttons swaps to the dim one when disabled
        self._ic_open = (self._emoji_image("🖥️", ic), self._emoji_image("🖥️", ic, dim=True))
        self._ic_cal = (self._emoji_image("🎯", ic), self._emoji_image("🎯", ic, dim=True))
        self._ic_reset = (self._emoji_image("🔄", ic), self._emoji_image("🔄", ic, dim=True))
        self._ic_hide = (self._emoji_image("🙈", ic), self._emoji_image("🙈", ic, dim=True))   # Sembunyikan
        self._ic_show = (self._emoji_image("👀", ic), self._emoji_image("👀", ic, dim=True))   # Tampilkan
        self.btn_open = ctk.CTkButton(row, text="Buka Game", image=self._ic_open[0],
                                      command=self.open_game, **ghost)
        self.btn_cal = ctk.CTkButton(row, text="Kalibrasi", image=self._ic_cal[0],
                                     command=lambda: self.worker.send("calibrate"), **ghost)
        self.btn_vis = ctk.CTkButton(row, text="Sembunyi", image=self._ic_hide[0],
                                     command=self.toggle_window, **ghost)
        self.btn_reset = ctk.CTkButton(row, text="Reset", image=self._ic_reset[0],
                                       command=lambda: self.worker.send("reset_stats"), **ghost)
        btns = [self.btn_open, self.btn_cal, self.btn_vis, self.btn_reset]
        self.btn_new = None
        if self.cfg.get("mode", "browser") == "browser":
            plus = dict(ghost)
            plus.update(fg_color=SURFACE2, text_color=ACCENT, border_color=ACCENT)
            self.btn_new = ctk.CTkButton(row, text="Game Lagi", image=self._emoji_image("➕", ic),
                                         command=self.open_another, **plus)
            btns.append(self.btn_new)
        for i, b in enumerate(btns):
            b.grid(row=0, column=i, padx=(0 if i == 0 else 6, 0), sticky="ew")
            row.grid_columnconfigure(i, weight=1, uniform="act")

    # ----- which game account this window uses -----
    def _pick_account(self):
        """--account N from "Buka Game Lagi" (0 = none); started by hand: the account with this window's
        number, unless another window already has it open."""
        argv = sys.argv
        if "--account" in argv:
            try:
                n = int(argv[argv.index("--account") + 1])
            except (IndexError, ValueError):
                n = 0
            return accounts.by_number(n) if n > 0 else None
        acc = accounts.for_window(instance.SLOT)
        if acc and acc["username"] in accounts_in_use_elsewhere():
            return None
        return acc

    @staticmethod
    def _startup_prompt_needed():
        """Opened by hand (double-click / shortcut, no --account / --open from "Buka Game Lagi") and at least one
        usable account is saved -> ask which profile to open. Windows spawned by the picker pass --account/--open
        and skip this."""
        argv = sys.argv
        if "--account" in argv or "--open" in argv:
            return False
        return any(a["username"] and a["password"] for a in accounts.load()["accounts"])

    def _startup_pick(self, default):
        """Show the startup profile picker and return the chosen account (dict), or None for manual login. Closing
        it without choosing cancels the launch (the app quits)."""
        picker = StartupPicker(self, default)
        self.wait_window(picker)
        if not picker.done:                 # closed / Esc / Batal without choosing -> do not open a window
            self.destroy()
            raise SystemExit(0)
        self._startup_open = picker.result is not None   # a profile was chosen -> open its game straight away
        self._startup_login = picker.override            # server / character / channel picked for this window, or None
        return picker.result

    @staticmethod
    def _login_override():
        """--login S,C,CH from "Buka Game Lagi": server, character, channel for this window only."""
        argv = sys.argv
        if "--login" not in argv:
            return None
        try:
            sv, ch, cn = (int(v) for v in argv[argv.index("--login") + 1].split(","))
            return {"server": min(3, max(1, sv)), "character": min(5, max(1, ch)), "channel": min(3, max(1, cn))}
        except (IndexError, ValueError):
            return None

    def _show_account(self):
        acc = self.worker.account
        if acc:
            text, color = f"👤  Akun: {acc['username']}", GOLD
        else:
            text, color = "👤  Login manual (tanpa akun)", MUTED
        self.account_lbl.configure(text=text, text_color=color)

    def open_another(self):
        """"Buka Game Lagi": choose an account that no window has open yet, or none."""
        AccountPicker(self)

    def launch_window(self, account_number, login=None):
        """Start one more copy of the app: it takes the next number (#2, #3, ...), its own Chrome profile
        (made from an existing one, no new download), opens its game right away and logs in with account
        `account_number` (0 = no account, log in by hand)."""
        import subprocess
        args = ["--open", "--account", str(account_number)]
        if login and account_number:            # server, character, channel picked in the dialog
            args += ["--login", "%d,%d,%d" % tuple(login)]
        if getattr(sys, "frozen", False):
            cmd = [sys.executable] + args
        else:
            cmd = [sys.executable, str(Path(__file__).resolve())] + args
        try:
            subprocess.Popen(cmd, cwd=str(config.ROOT))
            logging.getLogger("lunabot").info("Membuka aplikasi baru untuk game berikutnya...")
            # several windows opened one after the other: keep the button's own text, not "Membuka..."
            self._btn_new_text = text = getattr(self, "_btn_new_text", None) or self.btn_new.cget("text")
            self.btn_new.configure(state="disabled", text="Membuka...")
            if getattr(self, "_btn_new_job", None):
                self.after_cancel(self._btn_new_job)
            self._btn_new_job = self.after(6000, lambda: self.btn_new.configure(state="normal", text=text))
        except Exception as e:
            messagebox.showerror("Luna Hunting Bot", f"Gagal membuka aplikasi baru:\n\n{e}", parent=self)

    def _vital_row(self, card, name, color, idx):
        """One HP/MP/EXP line inside the shared vitals card: colored tag, thin bar, value on the right. Compact."""
        c = self._compact()
        pady = ((4 if c else 6) if idx == 0 else (1 if c else 2), (4 if c else 6) if idx == 2 else (1 if c else 2))
        ctk.CTkLabel(card, text=name, font=F(10 if c else 11, "bold"), text_color=color, width=30,
                     height=14 if c else 16, anchor="w").grid(row=idx, column=0, sticky="w",
                                                              padx=(10 if c else 12, 6 if c else 8), pady=pady)
        bar = ctk.CTkProgressBar(card, progress_color=color, fg_color=SURFACE2, height=5 if c else 7, corner_radius=3)
        bar.set(0)
        bar.grid(row=idx, column=1, sticky="ew", pady=pady)
        lbl = ctk.CTkLabel(card, text="-", font=ctk.CTkFont(family="Consolas", size=10, weight="bold"),
                           text_color=MUTED, width=150, height=14 if c else 16, anchor="e")
        lbl.grid(row=idx, column=2, sticky="e", padx=(8, 10 if c else 12), pady=pady)
        return bar, lbl

    # ================= RIGHT: settings & log =================
    def _build_right(self, parent=None):
        right = ctk.CTkFrame(parent or self, fg_color="transparent")
        if parent:
            right.pack(fill="both", expand=True, padx=16, pady=(10, 14))
        else:
            right.grid(row=1, column=1, sticky="nsew", padx=(8, 20), pady=(4, 16))
        right.grid_rowconfigure(0, weight=1)
        right.grid_columnconfigure(0, weight=1)

        right.grid_rowconfigure(0, weight=0)        # tab nav
        right.grid_rowconfigure(1, weight=1)        # tab body (fills height)
        right.grid_rowconfigure(2, weight=0)        # save bar

        # pill tab nav (own rounded container), content card below it
        nav = ctk.CTkFrame(right, corner_radius=11, fg_color=SURFACE, border_width=1, border_color=BORDER)
        nav.grid(row=0, column=0, sticky="ew")
        body = ctk.CTkFrame(right, corner_radius=12, fg_color=SURFACE, border_width=1, border_color=BORDER)
        body.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        self._tab_btns, self._tab_panels = {}, {}
        tabs = [("skill", "⚔ Skill"), ("buff", "✦ Buff"), ("potion", "✚ Potion"), ("set", "⚙ Setelan"),
                ("stat", "📊 Statistik"), ("update", "⟳ Update"), ("log", "☰ Log")]
        last = len(tabs) - 1
        for i, (key, label) in enumerate(tabs):
            b = ctk.CTkButton(nav, text=label, height=34, corner_radius=8, font=F(11, "bold"),
                              fg_color="transparent", hover_color=SURFACE2, text_color=MUTED,
                              command=lambda k=key: self._show_tab(k))
            b.grid(row=0, column=i, sticky="ew", padx=(4 if i == 0 else 2, 4 if i == last else 0), pady=4)
            nav.grid_columnconfigure(i, weight=1, uniform="tab")
            self._tab_btns[key] = b
            # Statistik bisa lebih tinggi dari panel (kesiapan + grafik + ringkasan) -> scrollable biar RINGKASAN
            # tidak terpotong di window pendek. Tab lain cukup frame biasa.
            self._tab_panels[key] = (ctk.CTkScrollableFrame(body, fg_color="transparent") if key == "stat"
                                     else ctk.CTkFrame(body, fg_color="transparent"))

        self._build_skill_tab(self._tab_panels["skill"])
        self._build_buff_tab(self._tab_panels["buff"])
        self._build_potion_tab(self._tab_panels["potion"])
        self._build_stat_tab(self._tab_panels["stat"])
        gen = self._tab_panels["set"]
        self._build_general_tab(gen)
        # wrap the mode info to the panel width so it is not cut off on small windows
        gen.bind("<Configure>", lambda e: self.mode_info.configure(wraplength=max(250, e.width - 60)), add="+")
        self._build_update_tab(self._tab_panels["update"])
        self._build_log(self._tab_panels["log"])
        self._show_tab("log")

        self.btn_save = ctk.CTkButton(right, text="💾  Simpan Pengaturan", height=44, corner_radius=12,
                                      font=F(14, "bold"), command=self.save_settings)
        self.btn_save.grid(row=2, column=0, sticky="ew", pady=(10, 0))

    def _build_log(self, log_tab):
        self.log_box = ctk.CTkTextbox(log_tab, font=ctk.CTkFont(family="Consolas", size=11 if self._compact() else 12),
                                      corner_radius=6 if self._compact() else 8,
                                      border_width=1)
        self.log_box.pack(fill="both", expand=True)
        tb = self.log_box._textbox
        tb.tag_config("warn", foreground=AMBER)
        tb.tag_config("error", foreground=RED)
        tb.tag_config("good", foreground=GREEN)
        tb.tag_config("kill", foreground=GOLD)
        tb.tag_config("link", foreground="#4ea3ff", underline=True)
        tb.tag_bind("link", "<Enter>", lambda _e: tb.configure(cursor="hand2"))
        tb.tag_bind("link", "<Leave>", lambda _e: tb.configure(cursor=""))
        tb.tag_bind("link", "<Button-1>", self._open_log_link)
        self.log_box.configure(state="disabled")

    def _show_tab(self, key):
        if getattr(self, "_act_btns", None):        # VS Code layout: tabs are views of the side panel
            self._show_view({"log": "home", "buff": "skill"}.get(key, key))
            return
        self._cur_tab = key
        for k, panel in self._tab_panels.items():
            panel.pack_forget()
            self._tab_btns[k].configure(fg_color="transparent", text_color=MUTED)
        self._tab_panels[key].pack(fill="both", expand=True, padx=12, pady=12)
        self._tab_btns[key].configure(fg_color=ACCENT, text_color=TEXT)
        if key == "stat":
            try:
                self._update_stat_tab(self.worker, self.worker.bot, self.worker.bot.stats if self.worker.bot else {})
            except Exception:
                pass

    def _hint(self, parent, text):
        return ctk.CTkLabel(parent, text=text, wraplength=self._wrap, justify="left", font=F(12), text_color=MUTED)

    # (title, width, weight) — only TOMBOL stretches to absorb slack; value cols stay small; ✕ fixed at the right
    _SKILL_COLS = [("#", 22, 0), ("IKON", 34, 0), ("AKTIF", 44, 0), ("TOMBOL", 80, 1),
                   ("COOLDOWN (dtk)", 90, 1)]

    @staticmethod
    def _config_cols(frame, cols):
        for i, (_, ms, wt) in enumerate(cols):
            frame.grid_columnconfigure(i, weight=wt, minsize=ms)

    @staticmethod
    def _autohide_sb(sf):
        """Hide a CTkScrollableFrame's vertical scrollbar (and reclaim its width) while all the
        content fits, so a short list no longer leaves an empty scrollbar gutter on the right."""
        def check(_=None):
            try:
                cv = sf._parent_canvas
                sb = sf._scrollbar
                cv.update_idletasks()
                bbox = cv.bbox("all")
                need = bool(bbox) and (bbox[3] - bbox[1]) > cv.winfo_height() + 1
                (sb.grid if need else sb.grid_remove)()
            except Exception:
                pass
        sf.bind("<Configure>", check, add="+")
        try:
            sf._parent_canvas.bind("<Configure>", check, add="+")
        except Exception:
            pass
        sf.after(120, check)

    def _build_skill_tab(self, tab):
        head = ctk.CTkFrame(tab, fg_color="transparent")
        head.pack(fill="x", padx=6, pady=(0, 0))
        self._config_cols(head, self._SKILL_COLS)
        for i, (t, _, _) in enumerate(self._SKILL_COLS):
            ctk.CTkLabel(head, text=t, anchor="w", font=F(self.ROW_FONT - 2, "bold"), text_color=MUTED,
                         height=16).grid(row=0, column=i, padx=4, sticky="ew")
        self.skill_frame = self._rows_frame(tab)
        self.skill_frame.pack(fill="both", expand=True)
        self.skill_rows = []
        for s in self.cfg.get("skills") or []:
            self._add_skill_row(s)
        self._fill_skill_rows()

    SKILL_ROWS = 10     # always 10 skill rows (keys 1..0), no add / remove buttons

    def _fill_skill_rows(self):
        """Top the skill list up to 10 rows: the free 1..0 keys, OFF (the bot only uses the ones ticked AKTIF)."""
        used = {str(r["key"].get()).upper() for r in self.skill_rows}
        free = [k for k in SLOT_KEYS if not k.startswith("C+") and k not in used]
        while len(self.skill_rows) < self.SKILL_ROWS:
            self._add_skill_row({"key": free.pop(0) if free else "0", "cooldown": 1.0, "enabled": False})

    # (title, width, weight) — only TOMBOL stretches to absorb slack; value cols stay small; ✕ fixed at the right
    def _rows_frame(self, tab):
        """Holder of the 10 skill / buff rows. VS Code layout: a plain frame whose rows stretch to fill the panel
        height (no scrolling, no empty gap); the old layout keeps its scrolling list."""
        if getattr(self, "_act_btns", None):
            return ctk.CTkFrame(tab, fg_color="transparent")
        return ctk.CTkScrollableFrame(tab, fg_color="transparent")

    ROW_FONT = 10       # skill / buff row text
    ROW_H = 20          # skill / buff row height: compact, so 10 skills + 10 buffs fit without scrolling
    _BUFF_COLS = [("#", 22, 0), ("IKON", 34, 0), ("AKTIF", 44, 0), ("TOMBOL", 78, 1), ("TARGET", 48, 0),
                  ("PILIH", 56, 0), ("TIAP (mnt)", 56, 0)]

    def _build_buff_tab(self, tab):
        bo = self.cfg.get("buff_options") or {}
        self.buff_check_active = ctk.BooleanVar(value=bool(bo.get("check_active", True)))
        ctk.CTkCheckBox(tab, text="Saat mulai, lewati buff yang masih aktif (ikonnya tampil di kanan info karakter)",
                        variable=self.buff_check_active, font=F(self.ROW_FONT - 1), height=18, checkbox_width=18,
                        checkbox_height=18).pack(anchor="w", pady=(0, 2))
        head = ctk.CTkFrame(tab, fg_color="transparent")
        head.pack(fill="x", padx=6, pady=(0, 0))
        self._config_cols(head, self._BUFF_COLS)
        for i, (t, _, _) in enumerate(self._BUFF_COLS):
            ctk.CTkLabel(head, text=t, anchor="w", font=F(self.ROW_FONT - 2, "bold"), text_color=MUTED,
                         height=16).grid(row=0, column=i, padx=4, sticky="ew")
        self.buff_frame = self._rows_frame(tab)
        self.buff_frame.pack(fill="both", expand=True)
        self.buff_rows = []
        for b in self.cfg.get("buffs") or []:
            self._add_buff_row(b)
        self._fill_buff_rows()

    BUFF_ROWS = 10      # always 10 buff rows (one per buff-row slot), no add / remove buttons

    def _fill_buff_rows(self):
        """Top the buff list up to 10 rows: the free C+1..C+0 keys, OFF (the bot only casts the ones ticked AKTIF)."""
        used = {str(r["key"].get()).upper() for r in self.buff_rows}
        free = [k for k in SLOT_KEYS if k.startswith("C+") and k not in used]
        while len(self.buff_rows) < self.BUFF_ROWS:
            self._add_buff_row({"key": free.pop(0) if free else "C+0", "interval": 600, "enabled": False})

    def _add_buff_row(self, b):
        if len(self.buff_rows) >= self.BUFF_ROWS:
            return
        # target: which key to select before this buff (F1 = self, F2..F7 = party). Backward-compat with old "pre".
        tgt = str(b.get("target", "F1")).strip().upper()
        if tgt not in TARGET_KEYS:
            tgt = "F1"
        f = ctk.CTkFrame(self.buff_frame, fg_color=SURFACE2, corner_radius=5)
        f.pack(fill="both", expand=True, pady=1)     # grows with the spare height (fixed 10 rows)
        f.grid_rowconfigure(0, weight=1)
        H = self.ROW_H
        self._config_cols(f, self._BUFF_COLS)
        row = {"frame": f, "enabled": ctk.BooleanVar(value=b.get("enabled", True)),
               "key": ctk.StringVar(value=str(b.get("key", "5"))), "icon": b.get("icon", ""),
               "target_on": ctk.BooleanVar(value=bool(b.get("target_on", b.get("pre", True)))),
               "target": ctk.StringVar(value=tgt)}
        cw = [c for _, c, _ in self._BUFF_COLS]
        row["num"] = ctk.CTkLabel(f, text="", font=F(self.ROW_FONT, "bold"), text_color=GOLD, height=H)
        row["num"].grid(row=0, column=0, padx=(4, 0), pady=1)
        row["_img"] = self._slot_icon(row["icon"], H - 2)
        ctk.CTkLabel(f, text="", image=row["_img"], height=H).grid(row=0, column=1, padx=4)
        ctk.CTkCheckBox(f, text="", width=20, height=H, checkbox_width=16, checkbox_height=16, variable=row["enabled"]).grid(row=0, column=2, padx=4)
        ctk.CTkOptionMenu(f, values=SLOT_KEYS, variable=row["key"], width=cw[3], height=H,
                          font=F(self.ROW_FONT), dropdown_font=F(self.ROW_FONT)).grid(row=0, column=3, padx=4, sticky="ew")
        tgt_menu = ctk.CTkOptionMenu(f, values=TARGET_KEYS, variable=row["target"], width=cw[5], height=H,
                                     font=F(self.ROW_FONT), dropdown_font=F(self.ROW_FONT), dynamic_resizing=False)
        sw = ctk.CTkSwitch(f, text="", width=cw[4], switch_width=28, switch_height=14,
                           variable=row["target_on"],
                           command=lambda: tgt_menu.configure(state="normal" if row["target_on"].get() else "disabled"))
        sw.grid(row=0, column=4, padx=4)
        tgt_menu.grid(row=0, column=5, padx=4)
        tgt_menu.configure(state="normal" if row["target_on"].get() else "disabled")
        row["interval"] = ctk.CTkEntry(f, width=cw[6], height=H, border_width=1, justify="center",
                                       font=F(self.ROW_FONT))
        row["interval"].insert(0, f"{float(b.get('interval', 600)) / 60:g}")
        row["interval"].grid(row=0, column=6, padx=4)

        self.buff_rows.append(row)
        self._renumber_buffs()

    def _add_skill_row(self, s):
        if len(self.skill_rows) >= self.SKILL_ROWS:
            return
        f = ctk.CTkFrame(self.skill_frame, fg_color=SURFACE2, corner_radius=5)
        f.pack(fill="both", expand=True, pady=1)     # grows with the spare height (fixed 10 rows)
        f.grid_rowconfigure(0, weight=1)
        H = self.ROW_H
        self._config_cols(f, self._SKILL_COLS)
        row = {"frame": f, "enabled": ctk.BooleanVar(value=s.get("enabled", True)),
               "key": ctk.StringVar(value=str(s.get("key", "1"))), "icon": s.get("icon", "")}
        cw = [c for _, c, _ in self._SKILL_COLS]
        row["num"] = ctk.CTkLabel(f, text="", font=F(self.ROW_FONT, "bold"), text_color=GOLD, height=H)
        row["num"].grid(row=0, column=0, padx=(4, 0), pady=1)
        row["_img"] = self._slot_icon(row["icon"], H - 2)
        ctk.CTkLabel(f, text="", image=row["_img"], height=H).grid(row=0, column=1, padx=4)
        ctk.CTkCheckBox(f, text="", width=20, height=H, checkbox_width=16, checkbox_height=16, variable=row["enabled"]).grid(row=0, column=2, padx=4)
        ctk.CTkOptionMenu(f, values=SLOT_KEYS, variable=row["key"], width=cw[3], height=H, font=F(self.ROW_FONT),
                          dropdown_font=F(self.ROW_FONT)).grid(
            row=0, column=3, padx=4, sticky="ew")
        row["cooldown"] = ctk.CTkEntry(f, width=cw[4], height=H, border_width=1, justify="center",
                                       font=F(self.ROW_FONT))
        row["cooldown"].insert(0, str(s.get("cooldown", 1.0)))
        row["cooldown"].grid(row=0, column=4, padx=4, sticky="ew")
        self.skill_rows.append(row)
        self._renumber_skills()

    def _remove_skill_row(self, row):
        row["frame"].destroy()
        self.skill_rows.remove(row)
        self._renumber_skills()

    def _apply_detected_hotbar(self):
        """Calibration found the skill bar and filled worker.cfg skills/buffs: pull them in and rebuild the
        Skill & Buff tabs so the detected rows (with icons) show up. The user can edit, delete, then Save."""
        self._seen_hotbar_rev = self.worker.hotbar_rev
        wcfg = self.worker.cfg
        self.cfg["skills"] = [dict(s) for s in (wcfg.get("skills") or [])]
        self.cfg["buffs"] = [dict(b) for b in (wcfg.get("buffs") or [])]
        if hasattr(self, "skill_frame"):
            for r in list(self.skill_rows):
                r["frame"].destroy()
            self.skill_rows.clear()
            for s in self.cfg["skills"]:
                self._add_skill_row(s)
            self._fill_skill_rows()
        if hasattr(self, "buff_frame"):
            for r in list(self.buff_rows):
                r["frame"].destroy()
            self.buff_rows.clear()
            for b in self.cfg["buffs"]:
                self._add_buff_row(b)
            self._fill_buff_rows()

    def _renumber_skills(self):
        for i, r in enumerate(self.skill_rows, 1):
            r["num"].configure(text=str(i))

    def _renumber_buffs(self):
        for i, r in enumerate(self.buff_rows, 1):
            r["num"].configure(text=str(i))

    def _build_potion_tab(self, tab):
        self.pot = {}
        for kind, color in (("hp", RED), ("mp", BLUE)):
            p = (self.cfg.get("potions") or {}).get(kind) or {}
            box = ctk.CTkFrame(tab, fg_color=SURFACE2, corner_radius=10, border_width=1)
            box.pack(fill="x", pady=6)
            box.grid_columnconfigure(0, weight=0)
            for c in (1, 2, 3):
                box.grid_columnconfigure(c, weight=1, uniform="potcol")
            w = {"enabled": ctk.BooleanVar(value=p.get("enabled", True)),
                 "key": ctk.StringVar(value=str(p.get("key", "C+9" if kind == "hp" else "C+0")))}
            # switch = enable + name (the mockup had no on/off; this adds it)
            ctk.CTkSwitch(box, text=kind.upper(), variable=w["enabled"], text_color=color,
                          font=F(16, "bold"), switch_width=40, switch_height=20).grid(
                row=0, column=0, sticky="w", padx=(14, 10), pady=12)

            def field(col, label):
                fr = ctk.CTkFrame(box, fg_color="transparent")
                fr.grid(row=0, column=col, sticky="ew", padx=6, pady=10)
                ctk.CTkLabel(fr, text=label, font=F(9, "bold"), text_color=MUTED, anchor="w").pack(
                    anchor="w", padx=2)
                return fr

            ctk.CTkOptionMenu(field(1, "TOMBOL"), values=SLOT_KEYS, variable=w["key"], height=30,
                              font=F(12, "bold")).pack(fill="x", pady=(2, 0))
            w["threshold"] = ctk.CTkEntry(field(2, "AMBANG (%)"), height=30, border_width=1, justify="center")
            w["threshold"].insert(0, str(round(p.get("threshold", 0.5) * 100)))
            w["threshold"].pack(fill="x", pady=(2, 0))
            w["cooldown"] = ctk.CTkEntry(field(3, "JEDA (dtk)"), height=30, border_width=1, justify="center")
            w["cooldown"].insert(0, str(p.get("cooldown", 1.5)))
            w["cooldown"].pack(fill="x", pady=(2, 0))
            self.pot[kind] = w
        self._note(tab, "💡 Minum otomatis saat HP/MP turun di bawah ambang. Game juga punya auto-potion bawaan "
                        "(ikon 50% / 30% di kanan bawah) — pakai angka yang berbeda supaya tidak minum dobel.")

    # ----- Statistik: kesiapan kalibrasi + grafik sesi + ringkasan angka -----
    _CAL_ITEMS = [("hp", "Bar HP"), ("mp", "Bar MP"), ("exp", "Bar EXP"), ("target", "Bar HP monster"),
                  ("hotbar", "Skill bar terdeteksi"), ("buff", "Ikon buff dipelajari")]
    # colour None = use the current theme's TEXT colour (resolved at build time, not frozen at import)
    _STAT2_ITEMS = [("kills", "KILL", GOLD), ("deaths", "MATI", RED), ("captcha", "CAPTCHA", "#ff6fd0"),
                    ("pot_hp", "POTION HP", RED), ("pot_mp", "POTION MP", BLUE), ("buffs", "BUFF", GREEN),
                    ("unstuck", "ANTI-MACET", AMBER), ("rests", "ISTIRAHAT", BLUE),
                    ("kph", "KILL/JAM", GOLD), ("xph", "EXP/JAM", GOLD), ("eta", "NAIK LVL", None),
                    ("time", "WAKTU", None)]

    def _build_stat_tab(self, tab):
        # --- calibration readiness: one chip per thing the bot needs to "see" ---
        ctk.CTkLabel(tab, text="KESIAPAN KALIBRASI", font=F(10, "bold"), text_color=GOLD).pack(
            anchor="w", padx=2, pady=(0, 2))
        calbox = ctk.CTkFrame(tab, corner_radius=10, border_width=1)
        calbox.pack(fill="x", pady=(0, 8))
        wrap = ctk.CTkFrame(calbox, fg_color="transparent")
        wrap.pack(fill="x", padx=8, pady=8)
        self._cal_chips = {}
        for i, (k, label) in enumerate(self._CAL_ITEMS):
            chip = ctk.CTkLabel(wrap, text=f"•  {label}", font=F(11, "bold"), text_color=MUTED,
                                fg_color=SURFACE2, corner_radius=8, height=26, anchor="w")
            chip.grid(row=i // 2, column=i % 2, sticky="ew", padx=3, pady=3, ipadx=8)
            wrap.grid_columnconfigure(i % 2, weight=1, uniform="cal")
            self._cal_chips[k] = (chip, label)
        self.cal_hint = ctk.CTkLabel(tab, text="", font=F(11), text_color=MUTED, anchor="w",
                                     wraplength=self._wrap - 20, justify="left")
        self.cal_hint.pack(anchor="w", padx=4, pady=(0, 6))
        ctk.CTkButton(tab, text="📖  Panduan verifikasi di game", height=30, corner_radius=8, font=F(12, "bold"),
                      fg_color=SURFACE2, hover_color=ACCENT, border_width=1, border_color=BORDER,
                      command=self.open_verify_guide).pack(fill="x", pady=(0, 6))
        # diagnostics: one folder for every kalib-*.png / log the bot writes, + a zip to send to the maker
        drow = ctk.CTkFrame(tab, fg_color="transparent")
        drow.pack(fill="x", pady=(0, 8))
        dbtn = dict(height=28, corner_radius=8, font=F(11, "bold"), fg_color=SURFACE2, hover_color=ACCENT,
                    border_width=1, border_color=BORDER)
        ctk.CTkButton(drow, text="📁 Buka folder diagnostik", command=self._open_diag_folder, **dbtn).pack(
            side="left", expand=True, fill="x", padx=(0, 4))
        ctk.CTkButton(drow, text="📦 Buat laporan (zip)", command=self._make_diag_report, **dbtn).pack(
            side="left", expand=True, fill="x", padx=(4, 0))
        self.diag_status = ctk.CTkLabel(tab, text="", font=F(10), text_color=MUTED, anchor="w",
                                        wraplength=self._wrap - 20, justify="left")
        self.diag_status.pack(anchor="w", padx=4, pady=(0, 6))

        # --- session chart: EXP % gained + kills over time ---
        ctk.CTkLabel(tab, text="GRAFIK SESI", font=F(10, "bold"), text_color=GOLD).pack(anchor="w", padx=2)
        chartbox = ctk.CTkFrame(tab, corner_radius=10, border_width=1)
        chartbox.pack(fill="x", pady=(2, 8))
        self.chart = ChartCanvas(chartbox, height=150)
        self.chart.pack(fill="x", padx=8, pady=8)

        # --- numeric summary: seamless grid of tiles ---
        ctk.CTkLabel(tab, text="RINGKASAN", font=F(10, "bold"), text_color=GOLD).pack(anchor="w", padx=2)
        grid = ctk.CTkFrame(tab, corner_radius=10, fg_color=BORDER)   # gaps show as hairlines
        grid.pack(fill="x", pady=(2, 0))
        self._stat2 = {}
        cols = 4
        for i, (k, t, color) in enumerate(self._STAT2_ITEMS):
            r, c = i // cols, i % cols
            cell = ctk.CTkFrame(grid, fg_color=SURFACE, corner_radius=0)
            cell.grid(row=r, column=c, sticky="nsew", padx=(1, 1 if c == cols - 1 else 0),
                      pady=(1, 1 if r == (len(self._STAT2_ITEMS) - 1) // cols else 0))
            grid.grid_columnconfigure(c, weight=1, uniform="st2")
            ctk.CTkLabel(cell, text=t, font=F(8, "bold"), text_color=MUTED, height=12).pack(pady=(6, 0))
            self._stat2[k] = ctk.CTkLabel(cell, text="-", font=F(15, "bold"), text_color=color or TEXT, height=20)
            self._stat2[k].pack(pady=(0, 6))

    def _update_stat_tab(self, w, bot, stats):
        """Fill the Statistik tab (only when it is the visible tab, to save work)."""
        if not getattr(self, "_cal_chips", None):
            return
        # calibration chips
        regions = getattr(bot, "regions", {}) if bot else {}
        tpl = getattr(bot, "_buff_tpl", {}) if bot else {}
        state = {"hp": bool(regions.get("hp_bar")), "mp": bool(regions.get("mp_bar")),
                 "exp": bool(regions.get("exp_bar")),
                 "target": bool(regions.get("target_bar")),
                 "hotbar": bool((self.cfg.get("skills") or []) or (self.cfg.get("buffs") or [])),
                 "buff": bool(tpl)}
        for k, (chip, label) in self._cal_chips.items():
            ok = state.get(k)
            chip.configure(text=f"{'✔' if ok else '•'}  {label}",
                           text_color="#5ee39a" if ok else MUTED,
                           fg_color="#0c4a46" if ok else SURFACE2)
        if not bot:
            hint = "Buka game & login ke map, lalu klik Kalibrasi."
        elif not state["hp"]:
            hint = "Klik Kalibrasi: bar HP/MP & skill bar dibaca otomatis."
        elif not state["target"]:
            hint = "Bar HP monster dipelajari otomatis saat ketemu monster pertama — sudah bisa Mulai."
        else:
            hint = "Siap berburu. Ikon buff & cooldown dipelajari saat berjalan."
        self.cal_hint.configure(text=hint)
        # numeric summary
        kills = stats.get("kills") or 0
        el = int(time.time() - w.started_at) if w.started_at else 0
        rate = bot.exp.rate_per_hour() if bot and w.running else None
        eta = bot.exp.eta_seconds() if bot and w.running else None
        vals = {
            "kills": str(kills), "deaths": str(stats.get("deaths") or 0),
            "captcha": str(self._captcha_count),
            "pot_hp": str(stats.get("potion_hp") or 0), "pot_mp": str(stats.get("potion_mp") or 0),
            "buffs": str(stats.get("buffs") or 0), "unstuck": str(stats.get("unstuck") or 0),
            "rests": str(stats.get("rests") or 0),
            "kph": f"{kills * 3600 / el:.1f}" if kills and el >= 60 else "-",
            "xph": f"{rate * 100:.2f}%" if rate else "-",
            "eta": _short_duration(eta) if eta else "-",
            "time": f"{el // 3600:02d}:{el % 3600 // 60:02d}:{el % 60:02d}",
        }
        for k, lbl in self._stat2.items():
            if lbl.cget("text") != vals[k]:
                lbl.configure(text=vals[k])
        self.chart.draw(self._chart_samples)

    # Pengaturan: a small menu of sections on top, one short page each (no long scrolling)
    _SECTIONS = ("Berburu", "Area", "Hindari", "Captcha", "Akun", "Tampilan")
    PROFILE_SECTIONS = ("Berburu", "Area", "Hindari")       # this character only
    GENERAL_SECTIONS = ("Captcha", "Akun", "Tampilan")      # all profiles (pengaturan-umum.yaml / accounts.yaml)

    def _build_general_tab(self, tab, sections=None):
        """The settings sections (all of them, or only `sections`: VS Code layout builds the profile ones and the
        general ones in two separate views)."""
        sections = tuple(sections or self._SECTIONS)
        t = self.cfg["targeting"]
        if not hasattr(self, "gen"):
            self.gen = {}
        sec_var = ctk.StringVar(value=sections[0])
        pages = {}

        def show(name):
            for f in pages.values():
                f.pack_forget()
            pages[name].pack(fill="both", expand=True)
        for name in sections:                   # _open_section("Akun") -> right view + right sub-page
            self.__dict__.setdefault("_sections", {})[name] = (sec_var, show)
        ctk.CTkSegmentedButton(tab, values=list(sections), variable=sec_var, command=show,
                               font=F(12, "bold"), height=28, selected_color=ACCENT,
                               selected_hover_color=ACCENT_HOVER, unselected_color=SURFACE2,
                               unselected_hover_color=BORDER, text_color=TEXT).pack(fill="x", padx=2, pady=(2, 8))
        body = ctk.CTkFrame(tab, fg_color="transparent")
        body.pack(fill="both", expand=True)
        for name in sections:
            if name == "Akun":
                pages[name] = ctk.CTkScrollableFrame(body, fg_color="transparent")
            else:
                pages[name] = ctk.CTkFrame(body, fg_color="transparent")

        if "Berburu" in pages:
            self._build_sec_hunt(pages["Berburu"], t)
        if "Area" in pages:
            self._build_sec_area(pages["Area"])
        if "Hindari" in pages:
            self._build_avoid(pages["Hindari"])
        if "Captcha" in pages:
            self._build_captcha(pages["Captcha"])
        if "Akun" in pages:
            self._build_accounts(pages["Akun"])
            self._autohide_sb(pages["Akun"])
        if "Tampilan" in pages:
            self._build_sec_view(pages["Tampilan"])
        show(sections[0])

    def _open_section(self, name):
        """Show a settings sub-page (e.g. "Akun"), switching to its view first in the VS Code layout."""
        if getattr(self, "_act_btns", None):
            self._show_view("set" if name in self.PROFILE_SECTIONS else "umum")
        var, show = self._sections[name]
        var.set(name)
        show(name)

    def _build_sec_hunt(self, pg, t):
        self._row(pg, "Tombol pilih monster", "target_key", t.get("target_key", "tab"))
        self._row(pg, "Lepas target setelah (detik)", "max_time_per_target", t.get("max_time_per_target", 25))
        self._row(pg, "Jalan-jalan setelah gagal cari (kali)", "roam_after_failures", t.get("roam_after_failures", 3))
        self._row(pg, "Jarak jalan-jalan (pixel)", "roam_radius", t.get("roam_radius", 250))
        self._row(pg, "Jeda antar skill / buff (detik)", "action_gap",
                  (self.cfg.get("timing") or {}).get("action_gap", 0.3))
        self.anti_stuck = ctk.BooleanVar(value=t.get("anti_stuck", True))
        self._switch(pg, "Anti-nyangkut (ganti target / arah kalau macet)", self.anti_stuck)
        self._row(pg, "Ganti target kalau HP monster tetap (detik)", "stuck_seconds", t.get("stuck_seconds", 10))
        dc = self.cfg.get("death") or {}
        legacy = "stop" if self.cfg.get("safety", {}).get("stop_on_death", True) else "here"
        drow = ctk.CTkFrame(pg, fg_color="transparent")
        drow.pack(fill="x", padx=6, pady=(8, 2))
        ctk.CTkLabel(drow, text="Kalau mati", font=F(12)).pack(side="left")
        self.death_var = ctk.StringVar(value=next(k for k, v in DEATH_ACTIONS.items()
                                                  if v == dc.get("action", legacy)))
        ctk.CTkSegmentedButton(drow, values=list(DEATH_ACTIONS), variable=self.death_var, font=F(11, "bold"),
                               height=26).pack(side="right")
        self._note(pg, "Safe zone: klik Safe zone + Yes, tunggu HP & MP penuh, pasang buff, lalu jalan balik ke titik berburu.")


    def _build_sec_area(self, pg):
        ac = self.cfg.get("hunt_area") or {}
        self.area_on = ctk.BooleanVar(value=ac.get("enabled", True))
        self._switch(pg, "Berburu di sekitar titik awal saja", self.area_on)
        self._slider(pg, "Batas terseret dari titik", "area_radius", ac.get("radius", 30), 5, 150, 5)
        bc = self.cfg.get("break") or {}
        self.break_on = ctk.BooleanVar(value=bc.get("enabled", True))
        self._switch(pg, "Jeda berkala di titik awal", self.break_on)
        self._row(pg, "Jeda setiap ... menit berburu", "break_every", bc.get("every_minutes", 30))
        self._row(pg, "Lama jeda (menit)", "break_minutes", bc.get("minutes", 2))
        home_row = ctk.CTkFrame(pg, fg_color=SURFACE2, corner_radius=8)
        home_row.pack(fill="x", padx=6, pady=(8, 4))
        self.home_lbl = ctk.CTkLabel(home_row, text="Titik berburu: belum dicatat", font=F(12, "bold"),
                                     text_color=GOLD)
        self.home_lbl.pack(side="left", padx=10, pady=6)
        ctk.CTkButton(home_row, text="📍 Tandai di sini", height=26, width=120, corner_radius=8, font=F(11, "bold"),
                      fg_color=SURFACE, hover_color=ACCENT, border_width=1, border_color=BORDER,
                      command=lambda: self.worker.send("mark_home")).pack(side="right", padx=6)
        self._note(pg, "Titik dicatat saat Mulai. Pulang lewat world map (W): game sendiri yang cari jalan, "
                       "tepat ke titik. Di dalam batas monster didahulukan; keluar batas: pulang dulu, hanya lawan "
                       "yang menyerang.")
        cam = self.cfg.get("camera") or {}
        self.camera_on = ctk.BooleanVar(value=cam.get("enabled", True))
        self._switch(pg, "Putar kamera acak (tahan klik kanan + geser mouse)", self.camera_on)
        self._row(pg, "Jeda paling cepat (detik)", "camera_every_min", cam.get("every_min", 20))
        self._row(pg, "Jeda paling lama (detik)", "camera_every_max", cam.get("every_max", 90))
        self._row(pg, "Lama geser paling singkat (detik)", "camera_drag_min", cam.get("drag_min", 0.6))
        self._row(pg, "Lama geser paling lama (detik)", "camera_drag_max", cam.get("drag_max", 3.0))
        self._note(pg, "Waktu, arah geser, dan lamanya acak tiap kali. Klik kanan mulai dari tanah kosong di "
                       "kanan bawah (kiri tombol-tombol menu). Tidak dilakukan saat baru kena pukul / world map "
                       "terbuka.")


    def _build_sec_view(self, pg):
        self.mode_var = ctk.StringVar(value=next(k for k, v in MODES.items() if v == self.cfg.get("mode", "browser")))
        ctk.CTkLabel(pg, text="Cara buka game", font=F(12)).pack(anchor="w", padx=6, pady=(2, 4))
        ctk.CTkSegmentedButton(pg, values=list(MODES), variable=self.mode_var, font=F(12, "bold"), height=28,
                               command=lambda _: self._update_mode_info()).pack(fill="x", padx=6)
        self.mode_info = ctk.CTkLabel(pg, text="", wraplength=400, justify="left", font=F(11))
        self.mode_info.pack(anchor="w", padx=8, pady=(6, 4))
        self.combined_var = ctk.BooleanVar(value=(self.cfg.get("ui") or {}).get("combined", True))
        self._switch(pg, "Game tampil di dalam aplikasi (1 jendela)", self.combined_var)
        if getattr(self, "panel_size", None) is not None:       # only when the game sits inside the app
            prow = ctk.CTkFrame(pg, fg_color="transparent")
            prow.pack(fill="x", padx=6, pady=(4, 2))
            ctk.CTkLabel(prow, text="Ukuran panel kiri", font=F(12)).pack(side="left")
            ctk.CTkSegmentedButton(prow, values=list(PANEL_SIZES), variable=self.panel_size, font=F(11, "bold"),
                                   height=26, command=self.set_panel_size).pack(side="right")
        # tema warna (gelap / terang) — berlaku setelah aplikasi dibuka ulang
        trow = ctk.CTkFrame(pg, fg_color="transparent")
        trow.pack(fill="x", padx=6, pady=(4, 2))
        ctk.CTkLabel(trow, text="Tema warna", font=F(12)).pack(side="left")
        self.theme_var = ctk.StringVar(value=next(k for k, v in THEME_NAMES.items() if v == self._theme))
        ctk.CTkSegmentedButton(trow, values=list(THEME_NAMES), variable=self.theme_var, font=F(11, "bold"),
                               height=26).pack(side="right")
        # ukuran teks / tampilan (skala) — langsung berubah
        srow = ctk.CTkFrame(pg, fg_color="transparent")
        srow.pack(fill="x", padx=6, pady=(4, 2))
        ctk.CTkLabel(srow, text="Ukuran teks", font=F(12)).pack(side="left")
        self.scale_var = ctk.StringVar(value=self._scale_name)
        ctk.CTkSegmentedButton(srow, values=list(UI_SCALES), variable=self.scale_var, font=F(11, "bold"),
                               height=26, command=self._apply_scale).pack(side="right")
        self.annotate_var = ctk.BooleanVar(value=bool((self.cfg.get("ui") or {}).get("annotate", False)))
        self._switch(pg, "Tandai area di preview (bar HP/MP, target, posisi karakter)", self.annotate_var)
        ctk.CTkButton(pg, text="🔎  Inspektur area baca (info + kalibrasi manual)", height=34, corner_radius=10,
                      fg_color=SURFACE2, hover_color=BORDER, border_width=1, border_color=BORDER,
                      font=F(12, "bold"), command=self.open_inspector).pack(fill="x", padx=6, pady=(8, 2))
        self._note(pg, "Overlay menutupi layar game untuk melihat bagian layar mana yang bot pakai mengolah data. "
                       "Mode Info: arahkan kursor ke kotak untuk keterangannya. Mode Kalibrasi manual: seret kotak "
                       "HP/MP/EXP/target & titik karakter, lalu Simpan. (Game harus tampil di dalam aplikasi.)")
        self._row(pg, "Tutup aplikasi kalau tidak berburu (menit, 0 = mati)", "auto_close_minutes",
                  (self.cfg.get("ui") or {}).get("auto_close_minutes", 15))
        self._note(pg, "Ganti mode / tampilan: Simpan, tutup aplikasi, lalu buka lagi. Tutup otomatis: tidak ada "
                       "kill/EXP (mati, putus koneksi, macet) dan jendela ini tidak disentuh (mouse/klik/keyboard).")
        self._update_mode_info()

    # ----- captcha ("Verify Captcha" window, read by Windows OCR) -----
    def _build_captcha(self, pg):
        cc = {**captcha.DEFAULTS, **(self.cfg.get("captcha") or {})}
        self.captcha_on = ctk.BooleanVar(value=cc.get("enabled", True))
        self._switch(pg, "Jawab captcha otomatis", self.captcha_on)
        self.captcha_notify = ctk.BooleanVar(value=cc.get("notify", True))
        self._switch(pg, "Notifikasi Windows saat captcha (+ buka jendela ini)", self.captcha_notify)
        self._row(pg, "Maks. coba per captcha (kali)", "captcha_max_tries", cc.get("max_tries", 3))
        ctk.CTkButton(pg, text="📑  Lihat log captcha (Excel)", height=30, corner_radius=8, font=F(12, "bold"),
                      fg_color=SURFACE2, hover_color=ACCENT, border_width=1, border_color=BORDER,
                      command=self._open_captcha_log).pack(fill="x", padx=6, pady=(6, 2))
        self._note(pg, "Kalau jendela \"Verify Captcha\" muncul, bot membaca angkanya dua cara (contoh gambar angka "
                       "+ OCR bawaan Windows, tanpa internet), mengetik angka satu per satu, mengecek isi kotak "
                       "(diketik ulang kalau ada angka hilang), lalu klik OK. Model lain juga dijawab: \"digit in "
                       "another colour\" (ketik angka yang warnanya beda), \"matches\" (klik gambar yang sama), "
                       "\"different\" / \"lit button\" (klik gambar yang paling beda). "
                       "Gagal terus: isi manual; jawaban Anda "
                       "dipelajari. Semua percobaan dicatat di captcha-log\\captcha.xlsx (kolom Hasil: \"Salah\" = "
                       "salah baca, \"Salah ketik\" = bacaan benar tapi ketikan gagal).")

    def _open_captcha_log(self):
        """Buka captcha-log/captcha.xlsx di Excel; kalau belum ada, buka foldernya atau beri tahu."""
        from lunabot import captcha_log
        try:
            if captcha_log.XLSX.exists():
                os.startfile(str(captcha_log.XLSX))
            elif captcha_log.DIR.exists():
                os.startfile(str(captcha_log.DIR))
            else:
                messagebox.showinfo("Luna Hunting Bot", "Belum ada log captcha.\n\nFile captcha.xlsx dibuat otomatis "
                                    "setelah bot menjawab captcha pertama.", parent=self)
        except Exception as e:
            messagebox.showerror("Luna Hunting Bot", f"Gagal membuka log captcha:\n\n{e}", parent=self)

    def _open_diag_folder(self):
        """Buka folder diagnostik (semua kalib-*.png, dump login, nama monster) di Explorer."""
        from lunabot import diag
        try:
            os.startfile(str(diag.dir_for()))
        except Exception as e:
            messagebox.showerror("Luna Hunting Bot", f"Gagal membuka folder diagnostik:\n\n{e}", parent=self)

    def _make_diag_report(self):
        """Kemas folder diagnostik + log jadi satu .zip untuk dikirim ke pembuat bot, lalu buka Explorer."""
        from lunabot import diag
        if getattr(self, "diag_status", None) is not None:
            self.diag_status.configure(text="Membuat laporan…", text_color=MUTED)
            self.update_idletasks()
        p = diag.report_zip()
        if p is None:
            if getattr(self, "diag_status", None) is not None:
                self.diag_status.configure(text="Gagal membuat laporan (tidak ada data diagnostik?).", text_color=AMBER)
            return
        if getattr(self, "diag_status", None) is not None:
            self.diag_status.configure(text=f"Laporan dibuat: {p.name} (di folder program).", text_color=GREEN)
        try:
            os.startfile(str(p.parent))
        except Exception:
            pass

    # ----- monsters to avoid (one list for every character and map, used from the next Tab on) -----
    def _build_avoid(self, pg):
        top = ctk.CTkFrame(pg, fg_color="transparent")
        top.pack(fill="x", padx=4, pady=(0, 4))
        ctk.CTkButton(top, text="＋ Tambah monster yang sedang ditarget", height=28, corner_radius=8,
                      font=F(11, "bold"), command=lambda: self.worker.send("avoid_add")).pack(side="left")
        ctk.CTkButton(top, text="Hapus semua", height=28, width=96, corner_radius=8, font=F(11, "bold"),
                      fg_color=SURFACE2, hover_color="#5a2a3a", border_width=1, border_color=BORDER,
                      text_color=RED, command=self._avoid_clear).pack(side="right")
        self.avoid_count = ctk.CTkLabel(pg, text="", anchor="w", font=F(11), text_color=MUTED)
        self.avoid_count.pack(fill="x", padx=8)
        self.avoid_frame = ctk.CTkScrollableFrame(pg, fg_color="transparent", height=150)
        self.avoid_frame.pack(fill="both", expand=True, padx=2)
        self._note(pg, "Monster yang macet otomatis masuk sini dan langsung dilewati saat Tab (juga setelah "
                       "aplikasi dibuka lagi). Tambah manual: klik / Tab monsternya di game, lalu tekan tombol di "
                       "atas. Dikenali dari gambar nama + level-nya (kiri). Satu daftar untuk semua karakter & "
                       "semua map: dihindari sekali = dihindari di mana saja.")
        self._avoid_ver = None
        self._avoid_imgs = []
        self._avoid_redraw()

        # --- koreksi nama monster (OCR kadang salah baca font tertentu) ---
        ctk.CTkFrame(pg, height=1, fg_color=BORDER).pack(fill="x", padx=8, pady=(12, 8))
        ctk.CTkLabel(pg, text="Betulkan nama monster", anchor="w", font=F(13, "bold")).pack(fill="x", padx=6)
        ntop = ctk.CTkFrame(pg, fg_color="transparent")
        ntop.pack(fill="x", padx=4, pady=(4, 4))
        ctk.CTkButton(ntop, text="✎ Betulkan nama monster yang ditarget", height=28, corner_radius=8,
                      font=F(11, "bold"), command=self._name_fix_prompt).pack(side="left")
        ctk.CTkButton(ntop, text="Hapus semua", height=28, width=96, corner_radius=8, font=F(11, "bold"),
                      fg_color=SURFACE2, hover_color="#5a2a3a", border_width=1, border_color=BORDER,
                      text_color=RED, command=self._name_clear).pack(side="right")
        self.name_count = ctk.CTkLabel(pg, text="", anchor="w", font=F(11), text_color=MUTED)
        self.name_count.pack(fill="x", padx=8)
        self.name_frame = ctk.CTkScrollableFrame(pg, fg_color="transparent", height=120)
        self.name_frame.pack(fill="both", expand=True, padx=2)
        self._note(pg, "Kalau nama monster salah dibaca (mis. 'Bloody Queen' jadi 'BlcxxiyQueen'), klik / Tab "
                       "monsternya di game, tekan tombol di atas, lalu ketik nama yang benar. Nama diikat ke "
                       "gambar namanya (kiri), jadi monster itu selalu tampil benar tanpa mengganggu monster "
                       "lain. Berlaku untuk semua karakter & semua map.")
        self._name_ver = None
        self._name_imgs = []
        self._name_redraw()

    def _avoid_redraw(self):
        self._avoid_ver = avoid.store.version
        for c in self.avoid_frame.winfo_children():
            c.destroy()
        self._avoid_imgs = []
        items = avoid.store.snapshot()
        self.avoid_count.configure(text=f"{len(items)} monster dihindari (semua karakter & semua map)" if items else
                                   "Belum ada monster yang dihindari.")
        for e in reversed(items):                       # newest on top
            row = ctk.CTkFrame(self.avoid_frame, fg_color=SURFACE2, corner_radius=8)
            row.pack(fill="x", pady=2)
            img = e["img"]
            ci = ctk.CTkImage(Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB)),
                              size=(img.shape[1], img.shape[0]))
            self._avoid_imgs.append(ci)
            ctk.CTkLabel(row, text="", image=ci).grid(row=0, column=0, rowspan=2, padx=(6, 8), pady=4, sticky="w")
            info = "  ·  ".join((("ketemu di " + e["map"]) if e["map"] else "map belum terbaca", e["added"],
                                 "manual" if e["source"] == "manual" else
                                 "otomatis (macet)" if e.get("checked", True) else "otomatis, belum pasti (dicoba lagi)"))
            ctk.CTkLabel(row, text=info, font=F(11), text_color=MUTED, anchor="w").grid(
                row=0, column=1, rowspan=2, sticky="w")
            ctk.CTkButton(row, text="✕", width=30, height=26, fg_color="transparent", hover_color="#5a2a3a",
                          text_color=RED, command=lambda eid=e["id"]: self._avoid_remove(eid)).grid(
                row=0, column=2, rowspan=2, padx=6)
            row.grid_columnconfigure(1, weight=1)

    def _avoid_remove(self, eid):
        avoid.store.remove(eid)
        self._avoid_redraw()

    def _avoid_clear(self):
        if avoid.store.snapshot_count() and messagebox.askyesno(
                "Luna Hunting Bot", "Hapus semua monster dari daftar hindari? (berlaku untuk semua karakter)", parent=self):
            avoid.store.clear()
            self._avoid_redraw()

    def _name_fix_prompt(self):
        from tkinter import simpledialog
        name = simpledialog.askstring(
            "Betulkan nama monster",
            "Target dulu monsternya di game, lalu ketik nama yang benar:", parent=self)
        if name and name.strip():
            self.worker.send("name_fix", name.strip())

    def _name_redraw(self):
        self._name_ver = avoid.names.version
        for c in self.name_frame.winfo_children():
            c.destroy()
        self._name_imgs = []
        items = avoid.names.snapshot()
        self.name_count.configure(text=f"{len(items)} nama dibetulkan (semua karakter & semua map)" if items else
                                  "Belum ada koreksi nama.")
        for e in reversed(items):                       # newest on top
            row = ctk.CTkFrame(self.name_frame, fg_color=SURFACE2, corner_radius=8)
            row.pack(fill="x", pady=2)
            img = e["img"]
            ci = ctk.CTkImage(Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB)),
                              size=(img.shape[1], img.shape[0]))
            self._name_imgs.append(ci)
            ctk.CTkLabel(row, text="", image=ci).grid(row=0, column=0, padx=(6, 8), pady=4, sticky="w")
            label = ("Lv %s  %s" % (e["level"], e["name"])).replace("Lv   ", "").strip() or e["name"]
            ctk.CTkLabel(row, text=label, font=F(12, "bold"), text_color=TEXT, anchor="w").grid(
                row=0, column=1, sticky="w")
            ctk.CTkButton(row, text="✕", width=30, height=26, fg_color="transparent", hover_color="#5a2a3a",
                          text_color=RED, command=lambda eid=e["id"]: self._name_remove(eid)).grid(
                row=0, column=2, padx=6)
            row.grid_columnconfigure(1, weight=1)

    def _name_remove(self, eid):
        avoid.names.remove(eid)
        self._name_redraw()

    def _name_clear(self):
        if avoid.names.snapshot_count() and messagebox.askyesno(
                "Luna Hunting Bot", "Hapus semua koreksi nama monster? (berlaku untuk semua karakter)", parent=self):
            avoid.names.clear()
            self._name_redraw()

    def _row(self, parent, label, key, val):
        """One setting: label on the left, a small box on the right."""
        f = ctk.CTkFrame(parent, fg_color="transparent")
        f.pack(fill="x", padx=6, pady=2)
        ctk.CTkLabel(f, text=label, anchor="w", font=F(12)).pack(side="left")
        e = ctk.CTkEntry(f, width=78, height=26, border_width=1, justify="center")
        e.insert(0, str(val))
        e.pack(side="right")
        self.gen[key] = e

    def _slider(self, parent, label, key, val, lo, hi, step):
        """One setting as a step slider: label left, live value + slider right. Stored in self.gen[key]."""
        f = ctk.CTkFrame(parent, fg_color="transparent")
        f.pack(fill="x", padx=6, pady=(4, 2))
        ctk.CTkLabel(f, text=label, anchor="w", font=F(12)).pack(side="left")
        var = ctk.DoubleVar(value=float(val))
        valx = ctk.CTkLabel(f, text=f"{int(float(val))}", width=34, anchor="e", font=F(14, "bold"), text_color=ACCENT)
        valx.pack(side="right")
        ctk.CTkSlider(f, from_=lo, to=hi, number_of_steps=max(1, int(round((hi - lo) / step))), variable=var,
                      command=lambda v: valx.configure(text=f"{int(round(float(v)))}")).pack(
            side="right", fill="x", expand=True, padx=(10, 8))
        self.gen[key] = var
        return var

    def _switch(self, parent, text, var):
        sw = ctk.CTkSwitch(parent, text=text, variable=var, font=F(12), switch_width=34, switch_height=18)
        sw.pack(anchor="w", padx=6, pady=(4, 4))
        _dim_when_off(sw, var)

    def _note(self, parent, text):
        ctk.CTkLabel(parent, text=text, wraplength=self._wrap - 30, justify="left", font=F(11),
                     text_color=MUTED).pack(anchor="w", padx=6, pady=(6, 2))

    # ----- accounts (auto login): one card per account -----
    SERVERS = ["1 SG", "2 ID", "3 TH"]
    CHANNELS = ["1", "2", "3 War Zone"]

    def _build_accounts(self, parent):
        data = accounts.load()
        top = ctk.CTkFrame(parent, fg_color="transparent")
        top.pack(fill="x", padx=4, pady=(2, 2))
        self.auto_login_var = ctk.BooleanVar(value=data["auto_login"])
        ctk.CTkSwitch(top, text="Login otomatis saat Buka Game (server, karakter & channel)",
                      variable=self.auto_login_var, font=F(12), switch_width=34, switch_height=18).pack(anchor="w")
        self._note(top, "Kartu bertanda JENDELA INI = akun yang dipakai jendela ini. Seret ⠿ untuk ubah urutan, "
                        "lalu Simpan. Pengaturan bot ikut karakternya. Password disimpan terenkripsi.")
        self.acc_box = ctk.CTkFrame(parent, fg_color="transparent")
        self.acc_box.pack(fill="x", padx=4)
        self.acc_rows = []
        for a in data["accounts"]:
            self._add_account_row(a)
        if not self.acc_rows:
            self._add_account_row(None)
        btns = ctk.CTkFrame(parent, fg_color="transparent")
        btns.pack(fill="x", padx=4, pady=(6, 8))
        small = dict(height=30, corner_radius=8, font=F(12, "bold"), fg_color=SURFACE2, hover_color=ACCENT,
                     border_width=1, border_color=BORDER)
        ctk.CTkButton(btns, text="+  Tambah akun", command=lambda: self._add_account_row(None), **small).pack(
            side="left")
        ctk.CTkButton(btns, text="🔑  Login sekarang", command=self._login_now, **small).pack(side="right")

    def _acc_field(self, card, col, label, widget_fn, colspan=1):
        """A small label over an input, in the card's grid."""
        cell = ctk.CTkFrame(card, fg_color="transparent")
        cell.grid(row=self._acc_grid_row, column=col, columnspan=colspan, sticky="ew", padx=4, pady=(0, 6))
        ctk.CTkLabel(cell, text=label, font=F(9, "bold"), text_color=MUTED, height=14, anchor="w").pack(
            fill="x", padx=2)
        w = widget_fn(cell)
        w.pack(fill="x")
        return w

    def _add_account_row(self, a):
        a = a or {"username": "", "password": "", "server": 1, "character": 1, "channel": 1}
        card = ctk.CTkFrame(self.acc_box, fg_color=SURFACE2, corner_radius=10, border_width=1, border_color=BORDER)
        card.pack(fill="x", pady=4)
        for c in range(3):
            card.grid_columnconfigure(c, weight=1, uniform="acc")
        # --- head: grip, number, name, "this window" badge, remove
        head = ctk.CTkFrame(card, fg_color="transparent")
        head.grid(row=0, column=0, columnspan=3, sticky="ew", padx=6, pady=(6, 2))
        grip = ctk.CTkLabel(head, text="⠿", width=18, font=F(15, "bold"), text_color=MUTED, cursor="fleur")
        grip.pack(side="left")
        num = ctk.CTkLabel(head, text="", font=F(11, "bold"), text_color=MUTED)
        num.pack(side="left", padx=(4, 6))
        name = ctk.CTkLabel(head, text="", font=F(13, "bold"), text_color=TEXT)
        name.pack(side="left")
        badge = ctk.CTkLabel(head, text=" JENDELA INI ", font=F(9, "bold"), text_color=BG, fg_color=GOLD,
                             corner_radius=6, height=18)
        r = {"frame": card, "grip": grip, "num": num, "name": name, "badge": badge}
        ctk.CTkButton(head, text="✕", width=26, height=24, fg_color="transparent", hover_color="#5a2a3a",
                      text_color=RED, command=lambda: self._remove_account_row(r)).pack(side="right")
        # --- login: username + password (with show / hide)
        self._acc_grid_row = 1
        user = self._acc_field(card, 0, "USERNAME", lambda p: ctk.CTkEntry(
            p, height=28, border_width=1, placeholder_text="username"), colspan=2)
        user.insert(0, a["username"])

        def pw_box(p):
            f = ctk.CTkFrame(p, fg_color="transparent")
            e = ctk.CTkEntry(f, width=60, height=28, border_width=1, show="•", placeholder_text="password")
            e.pack(side="left", fill="x", expand=True)
            eye = ctk.CTkButton(f, text="👁", width=28, height=28, corner_radius=6, fg_color="transparent",
                                hover_color=BORDER, text_color=MUTED, font=F(12))
            eye.configure(command=lambda: e.configure(show="" if e.cget("show") else "•"))
            eye.pack(side="left", padx=(2, 0))
            f.entry = e
            return f
        pw = self._acc_field(card, 2, "PASSWORD", pw_box).entry
        pw.insert(0, a["password"])
        # --- where to log in
        self._acc_grid_row = 2
        opt = dict(height=28, font=F(12, "bold"), dynamic_resizing=False)
        server = self._acc_field(card, 0, "SERVER", lambda p: ctk.CTkOptionMenu(p, values=self.SERVERS, **opt))
        server.set(self.SERVERS[a["server"] - 1])
        char = self._acc_field(card, 1, "KARAKTER KE-", lambda p: ctk.CTkOptionMenu(
            p, values=[str(i) for i in range(1, 6)], **opt))
        char.set(str(a["character"]))
        chan = self._acc_field(card, 2, "CHANNEL", lambda p: ctk.CTkOptionMenu(p, values=self.CHANNELS, **opt))
        chan.set(self.CHANNELS[min(3, max(1, int(a["channel"]))) - 1])
        r.update(user=user, pw=pw, server=server, char=char, chan=chan)
        user.bind("<KeyRelease>", lambda _e: self._number_account_rows(), add="+")
        grip.bind("<ButtonPress-1>", lambda e, rr=r: self._acc_drag_start(rr))
        grip.bind("<B1-Motion>", lambda e, rr=r: self._acc_drag_motion(rr, e))
        grip.bind("<ButtonRelease-1>", lambda e, rr=r: self._acc_drag_end(rr))
        self.acc_rows.append(r)
        self._number_account_rows()

    def _remove_account_row(self, r):
        r["frame"].destroy()
        self.acc_rows.remove(r)
        self._number_account_rows()

    # ----- drag & drop to reorder accounts (nomor = jendela #; saved with "Simpan Pengaturan") -----
    def _acc_drag_start(self, r):
        r["frame"].configure(fg_color=BORDER)          # highlight the card being dragged

    def _acc_drag_motion(self, r, e):
        y = e.y_root
        i = self.acc_rows.index(r)
        j = i
        for k, other in enumerate(self.acc_rows):
            fr = other["frame"]
            mid = fr.winfo_rooty() + fr.winfo_height() / 2
            if y < mid:
                j = k
                break
            j = k
        if j != i:
            self.acc_rows.insert(j, self.acc_rows.pop(i))
            for row in self.acc_rows:
                row["frame"].pack_forget()
            for row in self.acc_rows:
                row["frame"].pack(fill="x", pady=4)
                row["frame"].configure(fg_color=BORDER if row is r else SURFACE2)
            self._number_account_rows()

    def _acc_drag_end(self, r):
        r["frame"].configure(fg_color=SURFACE2)

    def _number_account_rows(self):
        own = (self.worker.account or {}).get("username")
        for i, r in enumerate(self.acc_rows, 1):
            name = r["user"].get().strip()
            mine = bool(own) and name == own                  # the account this window logs in with
            r["grip"].configure(text_color=GOLD if mine else MUTED)
            r["num"].configure(text=f"AKUN {i}")
            r["name"].configure(text=name or "(akun baru)", text_color=TEXT if name else MUTED)
            r["frame"].configure(border_color=GOLD if mine else BORDER, border_width=2 if mine else 1)
            if mine:
                r["badge"].pack(side="left", padx=(8, 0))
            else:
                r["badge"].pack_forget()

    def _collect_accounts(self):
        return {"auto_login": self.auto_login_var.get(),
                "accounts": [{"username": r["user"].get().strip(), "password": r["pw"].get(),
                              "server": int(r["server"].get()[0]), "character": int(r["char"].get()),
                              "channel": int(r["chan"].get()[0])} for r in self.acc_rows]}

    def _login_now(self):
        accounts.save(self._collect_accounts())
        if self.worker.bot is None:
            self.open_game()            # opening the game logs in by itself
        else:
            self.worker.send("login", True)

    def _update_mode_info(self):
        mode = MODES[self.mode_var.get()]
        self.mode_info.configure(text=MODE_INFO[mode], text_color=TEXT if mode == "browser" else AMBER)

    # ================= actions =================
    def collect_settings(self) -> dict:
        cfg = copy.deepcopy(self.cfg)
        cfg["skills"] = [{"enabled": r["enabled"].get(), "key": r["key"].get(),
                          "cooldown": _num(r["cooldown"].get(), 1.0), "icon": r.get("icon", "")}
                         for r in self.skill_rows]
        for kind, w in self.pot.items():
            cfg.setdefault("potions", {})[kind] = {
                "enabled": w["enabled"].get(), "key": w["key"].get(),
                "threshold": round(min(99, max(1, _num(w["threshold"].get(), 50))) / 100, 2),
                "cooldown": _num(w["cooldown"].get(), 1.5)}
        cfg["buffs"] = [{"enabled": r["enabled"].get(), "key": r["key"].get(),
                         "interval": max(10.0, _num(r["interval"].get(), 10) * 60),
                         "icon": r.get("icon", ""),
                         "target_on": r["target_on"].get(), "target": r["target"].get()}
                        for r in self.buff_rows]
        cfg["buff_options"] = {"pre_delay": 0.1,   # jeda tetap (disembunyikan)
                               "check_active": self.buff_check_active.get()}
        t = cfg["targeting"]
        t["target_key"] = self.gen["target_key"].get().strip() or "tab"
        for k in ("max_time_per_target", "roam_after_failures", "roam_radius"):
            t[k] = _num(self.gen[k].get(), t.get(k, 0))
        t["anti_stuck"] = self.anti_stuck.get()
        t["stuck_seconds"] = max(3.0, _num(self.gen["stuck_seconds"].get(), 10))
        cfg.setdefault("timing", {})["action_gap"] = min(3.0, max(0.0, _num(self.gen["action_gap"].get(), 0.3)))
        ha = cfg.setdefault("hunt_area", {})
        ha["enabled"] = self.area_on.get()
        ha["radius"] = min(300.0, max(5.0, _num(self.gen["area_radius"].get(), 30)))
        ha.pop("return_every", None)            # "back every N kills" was replaced by "back when past the radius"
        bc = cfg.setdefault("break", {})
        bc["enabled"] = self.break_on.get()
        bc["every_minutes"] = min(600.0, max(1.0, _num(self.gen["break_every"].get(), 30)))
        bc["minutes"] = min(120.0, max(0.1, _num(self.gen["break_minutes"].get(), 2)))
        cfg["mode"] = MODES[self.mode_var.get()]
        action = DEATH_ACTIONS[self.death_var.get()]
        cfg.setdefault("death", {})["action"] = action
        cfg.setdefault("safety", {})["stop_on_death"] = action == "stop"
        cfg.setdefault("ui", {})["combined"] = self.combined_var.get()
        cfg["ui"]["auto_close_minutes"] = max(0.0, _num(self.gen["auto_close_minutes"].get(), 15))
        if getattr(self, "theme_var", None) is not None:
            cfg["ui"]["theme"] = THEME_NAMES.get(self.theme_var.get(), DEFAULT_THEME)
        if getattr(self, "scale_var", None) is not None:
            cfg["ui"]["scale"] = self.scale_var.get()
        if getattr(self, "annotate_var", None) is not None:
            cfg["ui"]["annotate"] = self.annotate_var.get()
        rc = cfg.get("rest")
        if isinstance(rc, dict):                # "Istirahat" (sit until MP is full) was removed
            for k in ("enabled", "sit_key", "below", "until", "walk_steps", "max_minutes", "confirm_seconds"):
                rc.pop(k, None)
            if not rc:
                cfg.pop("rest", None)
        cam = cfg.setdefault("camera", {})
        cam["enabled"] = self.camera_on.get()
        cam["every_min"] = min(3600.0, max(3.0, _num(self.gen["camera_every_min"].get(), 20)))
        cam["every_max"] = min(3600.0, max(cam["every_min"], _num(self.gen["camera_every_max"].get(), 90)))
        cam["drag_min"] = min(10.0, max(0.2, _num(self.gen["camera_drag_min"].get(), 0.6)))
        cam["drag_max"] = min(15.0, max(cam["drag_min"], _num(self.gen["camera_drag_max"].get(), 3.0)))
        cc = cfg.setdefault("captcha", {})
        cc["enabled"] = self.captcha_on.get()
        cc["notify"] = self.captcha_notify.get()
        for old in ("api_key", "model", "method"):     # left from the Gemini version
            cc.pop(old, None)
        cc["max_tries"] = int(min(10, max(1, _num(self.gen["captcha_max_tries"].get(), 3))))
        return cfg

    def save_settings(self, quiet=False):
        new = self.collect_settings()
        # keep calibration done by the worker since the app started
        new["calibration"] = self.worker.cfg.get("calibration", new.get("calibration"))
        mode_changed = (new["mode"] != self.cfg.get("mode") or
                        (new.get("ui") or {}).get("combined", True) != (self.cfg.get("ui") or {}).get("combined", True) or
                        (new.get("ui") or {}).get("theme", "dark") != (self.cfg.get("ui") or {}).get("theme", "dark"))
        # tulis ke Log (panel kanan) apa saja skill/buff yang barusan diubah, sebelum self.cfg ditimpa
        log = logging.getLogger("lunabot")
        for line in (_diff_rows(self.cfg.get("skills") or [], new.get("skills") or [], "skill", SKILL_DIFF_FIELDS) +
                     _diff_rows(self.cfg.get("buffs") or [], new.get("buffs") or [], "buff", BUFF_DIFF_FIELDS)):
            log.info(line)
        general_changed = config.global_part(new) != config.global_part(self.cfg)
        self.cfg = new
        config.save(new)
        if general_changed:     # not on every Start: another window may have changed them since this one opened
            config.save_global_settings(new)
        accounts.save(self._collect_accounts())
        self.worker.send("apply_config", copy.deepcopy(new), quiet)
        if mode_changed:
            logging.getLogger("lunabot").info("Mode/tampilan diganti. Tutup & buka lagi aplikasi supaya berlaku.")
            messagebox.showinfo("Luna Hunting Bot", "Mode / tampilan diganti.\n\n"
                                "Tutup lalu buka lagi aplikasi supaya berlaku.", parent=self)
        self.btn_save.configure(text="✔  Tersimpan", fg_color=GREEN, hover_color=GREEN_HOVER)
        self.after(1500, lambda: self.btn_save.configure(text="💾  Simpan Pengaturan", fg_color=ACCENT,
                                                         hover_color=ACCENT_HOVER))

    def start(self):
        self.save_settings(quiet=True)
        self.worker.send("start", 0)        # tanpa batas waktu (fitur "Stop otomatis" dihapus dari UI)

    def toggle_run(self):
        if self.worker.autologin:
            self.worker.send("cancel_login")
        elif self.worker.running:
            self.worker.send("pause")
        else:
            self.start()

    def _watch_game_keyboard(self, io):
        """The embedded game never sees its window lose focus, so a Ctrl/Alt let go outside it (Alt+Tab,
        clicking this panel) stayed held in the game and the keyboard seemed dead. When the keyboard leaves
        the game, tell it every key is up."""
        if io is None:
            self._game_kb = False
            return
        from lunabot import embed
        now = embed.has_focus(io.hwnd)
        if getattr(self, "_game_kb", False) and not now:
            self.worker.send("release_keys")
        self._game_kb = now

    def toggle_game(self):
        """Show / hide the game picture (privacy). The game and the bot keep running underneath."""
        self.game_hidden = not self.game_hidden
        self._apply_cover()
        saved = config.load()
        saved.setdefault("ui", {})["hide_game"] = self.game_hidden     # remembered for the next start
        config.save(saved)
        self.cfg.setdefault("ui", {})["hide_game"] = self.game_hidden

    def _apply_cover(self):
        if self.game_hidden:
            self.cover.place(x=0, y=0, relwidth=1, relheight=1)
            self._raise_cover()
        else:
            self.cover.place_forget()

    def _raise_cover(self):
        """Chrome is a native child window of the same frame: put the cover above it (Windows z-order)."""
        if self.game_hidden and self.cover.winfo_ismapped():
            import ctypes
            ctypes.windll.user32.SetWindowPos(self.cover.winfo_id(), 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)

    _TOASTS = {   # bot on / off -> (text, background, frame)
        True: ("●  BOT AKTIF", "#178a4a", "#5ee39a"),
        False: ("❚❚  BOT PAUSE", "#b8650f", "#f6c94e"),
    }

    def _update_badge(self, w, shown):
        """When the bot starts or pauses, a see-through toast pops up over the game for a moment."""
        state = bool(w.running) if shown else None
        old, self._badge_state = self._badge_state, state
        if state is None:
            self.toast.hide()
            return
        if old is None or old == state or self.game_hidden or self.state() == "iconic":
            return
        self.show_toast(*self._TOASTS[state])

    def show_toast(self, text, bg, frame, ms=1500):
        self.toast.show(text, bg, frame, None, None)
        gx, gy = self.game_host.winfo_rootx(), self.game_host.winfo_rooty()
        x = gx + self.game_host.winfo_width() // 2 - self.toast.winfo_reqwidth() // 2
        y = gy + self.game_host.winfo_height() // 3
        self.toast.show(text, bg, frame, x, y, alpha=0.75)
        if self._toast_job:
            self.after_cancel(self._toast_job)
        self._toast_job = self.after(ms, lambda: self.toast.fade_out(self.after))

    def _watch_chat(self, w, bot, shown):
        """The player types in the game chat: the bot holds its skills / clicks -> say so over the game,
        and again when it goes on hunting (the toast never takes the keyboard from the chat box)."""
        waiting = bool(shown and w.running and bot and getattr(bot, "_chat_wait", False))
        was, self._chat_was = getattr(self, "_chat_was", False), waiting
        if waiting == was or self.game_hidden or self.state() == "iconic":
            return
        if waiting:
            self.show_toast("💬  SEDANG CHAT — BOT MENUNGGU %g DETIK" % __import__("lunabot.bot", fromlist=["CHAT_IDLE"]).CHAT_IDLE, "#1d5fa8", "#7fb8f5", ms=3000)
        elif w.running:
            self.show_toast("●  CHAT SELESAI — BOT LANJUT BERBURU", "#178a4a", "#5ee39a", ms=2000)

    def _watch_captcha(self, w, bot):
        """Captcha window just appeared: Windows notification + this window (and the game) to the front, so the
        player sees it while doing something else."""
        # The bot counts each captcha window it finds (and sends the Windows notification itself, at once):
        # watching the count instead of the open flag also catches a captcha answered between two refreshes.
        cap = getattr(bot, "captcha", None) if bot else None
        seen = getattr(cap, "seen", 0) if cap else 0
        if cap is not getattr(self, "_captcha_obj", None):
            self._captcha_obj, self._captcha_seen = cap, 0      # new bot: its count starts again
        new = seen - getattr(self, "_captcha_seen", 0)
        self._captcha_seen = seen
        if new <= 0:
            return
        self._captcha_count = getattr(self, "_captcha_count", 0) + new  # session captcha counter (Statistik tab)
        if not (self.cfg.get("captcha") or {}).get("notify", True):
            return
        from lunabot import notify
        if self.combined:
            if self.game_hidden:
                self.toggle_game()                  # show the game picture (it was covered)
        elif self._hidden:
            self._hidden = False
        if not self.combined:
            w.send("front")
        if self.state() in ("iconic", "withdrawn"):
            self.deiconify()
        self.update_idletasks()
        try:
            import ctypes
            notify.bring_to_front(ctypes.windll.user32.GetParent(self.winfo_id()) or self.winfo_id())
        except Exception:
            self.lift()

    def toggle_window(self):
        if self.combined:
            self.toggle_game()
            return
        self._hidden = not self._hidden
        self.worker.send("window", "minimized" if self._hidden else "normal")

    def _append_log(self, level, text):
        if level >= logging.ERROR:
            tag = "error"
        elif level >= logging.WARNING:
            tag = "warn"
        elif "kill" in text.lower():
            tag = "kill"
        elif any(w in text for w in ("berhasil", "mulai berburu", "Game dibuka", "disimpan")):
            tag = "good"
        else:
            tag = None
        self.log_box.configure(state="normal")
        i = text.find("file:///")
        if i >= 0:                              # a picture / folder link: clickable
            self.log_box.insert("end", text[:i], tag)
            self.log_box.insert("end", text[i:].split()[0], "link")
            self.log_box.insert("end", text[i:][len(text[i:].split()[0]):] + "\n", tag)
        else:
            self.log_box.insert("end", text + "\n", tag)
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _open_log_link(self, event):
        """Click on a file:/// link in the Log tab: open that picture / folder."""
        try:
            tb = self.log_box._textbox
            idx = tb.index(f"@{event.x},{event.y}")
            rng = tb.tag_prevrange("link", idx + "+1c")
            if not rng:
                return
            from urllib.parse import unquote, urlparse
            path = unquote(urlparse(tb.get(*rng)).path).lstrip("/")
            os.startfile(path)
        except Exception as e:
            logging.getLogger("lunabot").warning("Link tidak bisa dibuka: %s", e)

    def refresh(self):
        w = self.worker
        if getattr(self, "_seen_hotbar_rev", 0) != w.hotbar_rev:
            self._apply_detected_hotbar()               # calibration auto-filled skills/buffs from the skill bar
        if getattr(self, "_avoid_ver", None) is not None and self._avoid_ver != avoid.store.version:
            self._avoid_redraw()                        # the bot added a stuck monster
        if getattr(self, "_name_ver", None) is not None and self._name_ver != avoid.names.version:
            self._name_redraw()                         # a name was corrected (this or another window)
        while not self.log_q.empty():
            self._append_log(*self.log_q.get())

        self.status_lbl.configure(text=w.status)
        if w.alert:
            msg, w.alert = w.alert, None
            messagebox.showwarning("Luna Hunting Bot", msg, parent=self)
        self.status_dot.configure(text_color=STATUS_COLORS.get(w.status, MUTED))

        bot = w.bot
        stats = bot.stats if bot else {}
        in_map = bool(bot and (w.running or stats.get("in_game")))
        shown = (lambda k: stats.get(k) if in_map else None)   # login screens have no HP/MP bars to read
        # HP / MP: bar shows the fill %, label shows the fill % + exact "cur / max" (OCR) + session potions
        for bar, lbl, v, numtext, pots in (
                (self.hp_bar, self.hp_lbl, shown("hp"), shown("hp_text"), stats.get("potion_hp")),
                (self.mp_bar, self.mp_lbl, shown("mp"), shown("mp_text"), stats.get("potion_mp"))):
            bar.set(v or 0)
            text = "-" if v is None else f"{v * 100:.1f}%"
            if v is not None and numtext:
                text += f"  ·  {numtext}"
            if pots:
                text += f"  ·{pots}✚"             # potions drunk by the bot this session
            lbl.configure(text=text)
        # EXP: prefer the exact % read from the game's own text (OCR); fall back to the bar-fill estimate
        expv = shown("exp")
        self.exp_bar.set(expv or 0)
        exp_pct = shown("exp_pct")
        if exp_pct is not None:
            self.exp_lbl.configure(text=f"{exp_pct:.2f}%")
        else:
            self.exp_lbl.configure(text="-" if expv is None else f"{expv * 100:.2f}%")
        kills = stats.get("kills")
        el = int(time.time() - w.started_at) if w.started_at else 0
        self.stat_lbls["kills"].configure(text="-" if kills is None else str(kills))
        self.stat_lbls["kph"].configure(text=f"{kills * 3600 / el:.1f}" if kills and el >= 60 else "-")
        rate = bot.exp.rate_per_hour() if bot and w.running else None
        eta = bot.exp.eta_seconds() if bot and w.running else None
        self.stat_lbls["xph"].configure(text=f"{rate * 100:.2f}%" if rate else "-")
        self.stat_lbls["eta"].configure(text=_short_duration(eta) if eta else "-")
        self.stat_lbls["time"].configure(text=f"{el // 3600:02d}:{el % 3600 // 60:02d}:{el % 60:02d}")
        self._update_status_bar(w, stats, el)

        # session chart + captcha count: reset when a new session starts (or stats were reset)
        if w.started_at != self._stat_epoch:
            self._stat_epoch = w.started_at
            self._chart_samples = []
            self._captcha_count = 0
            self._chart_at = 0.0
        now = time.time()
        if bot and w.running and now - self._chart_at >= 5.0:
            self._chart_at = now
            y = exp_pct if exp_pct is not None else (expv * 100 if expv is not None else None)
            if y is not None:
                self._chart_samples.append((el, y, kills or 0))
                if len(self._chart_samples) > 1440:         # ~2 h at 5 s; keep memory bounded
                    self._chart_samples = self._chart_samples[-1440:]
        if getattr(self, "_cur_tab", None) == "stat":
            self._update_stat_tab(w, bot, stats)
        if self._dash is not None and self._dash.winfo_exists():
            self._dash.refresh_now()

        # step guide: done = green check, current = accent, upcoming = muted
        done = [bot is not None, in_map, bool(bot and bot.calibrated) and in_map, w.running]
        current = done.index(False) if False in done else None
        for i, (lbl, name) in enumerate(self.step_lbls):
            if done[i]:
                lbl.configure(text=f"✔ {name}", fg_color="#0c4a46", text_color="#5ee39a")
            elif i == current:
                lbl.configure(text=f"{i + 1} {name}", fg_color=ACCENT, text_color=TEXT)
            else:
                lbl.configure(text=f"{i + 1} {name}", fg_color=SURFACE, text_color=MUTED)

        self._update_buttons(w, bot, stats)
        home = bot.home["pos"] if bot and bot.home else None
        home_text = f"Titik berburu: {home[0]}, {home[1]}" if home else "Titik berburu: belum dicatat"
        if self.home_lbl.cget("text") != home_text:
            self.home_lbl.configure(text=home_text)
        if self.combined:
            self._raise_cover()             # stay above Chrome (it may be (re)embedded after the cover)
            shown = w.io is not None and getattr(w.io, "embedded", False)
            self._watch_game_keyboard(w.io if shown else None)
            if shown and self.game_ph.winfo_ismapped():
                self.game_ph.place_forget()
                self._schedule_fit()
            elif not shown and not self.game_ph.winfo_ismapped():
                self.game_ph.place(relx=0.5, rely=0.5, anchor="center")
            self._update_badge(w, shown)
            self._update_feed(w, shown)
            self._update_status(w, shown)
            self._watch_chat(w, bot, shown)       # map overlay has its own fast loop (_map_overlay_loop)
        self._watch_captcha(w, bot)
        self._update_title(bot)
        if self._check_idle(w, bot, stats):
            return                          # the app was closed

        self.after(200, self.refresh)       # a bit snappier: the map overlay appears / clears quickly

    def _publish_state_loop(self):
        """Every ~2 s, write this window's live status to its state file so the "Semua Jendela" dashboard in
        any window can show every running copy. Light: a tiny JSON file."""
        try:
            w = self.worker
            bot = w.bot
            stats = bot.stats if bot else {}
            in_map = bool(bot and (w.running or stats.get("in_game")))
            kills = stats.get("kills") if in_map else None
            el = int(time.time() - w.started_at) if w.started_at else 0
            rate = bot.exp.rate_per_hour() if bot and w.running else None
            eta = bot.exp.eta_seconds() if bot and w.running else None
            instance.publish({
                "account": (w.account or {}).get("username") or "",
                "char": getattr(bot, "char_name", "") if bot else "",
                "status": w.status, "running": bool(w.running),
                "hp": stats.get("hp") if in_map else None,
                "mp": stats.get("mp") if in_map else None,
                "exp_pct": stats.get("exp_pct") if in_map else None,
                "kills": kills, "elapsed": el,
                "kph": (kills * 3600 / el) if kills and el >= 60 else None,
                "xph": (rate * 100) if rate else None,
                "eta": eta,
            })
        except Exception:
            pass
        self.after(2000, self._publish_state_loop)

    def open_dashboard(self):
        """Open (or focus) the "Semua Jendela" dashboard: live status of every running copy of the app."""
        if self._dash is not None and self._dash.winfo_exists():
            self._dash.lift()
            self._dash.focus_force()
            return
        self._dash = DashboardWindow(self)

    def open_wizard(self, force=False):
        """Show the first-run guide. force=True (❔ button) always shows it; force=False shows it only until the
        player ticks 'Jangan tampilkan lagi'."""
        if not force and (self.cfg.get("ui") or {}).get("wizard_done"):
            return
        if getattr(self, "_wizard", None) is not None and self._wizard.winfo_exists():
            self._wizard.lift()
            self._wizard.focus_force()
            return
        self._wizard = WizardWindow(self)

    def open_verify_guide(self):
        """Tampilkan panduan verifikasi di game dalam jendela teks; tombol untuk membuka doc lengkap juga ada."""
        if getattr(self, "_vguide", None) is not None and self._vguide.winfo_exists():
            self._vguide.lift()
            self._vguide.focus_force()
            return
        self._vguide = VerifyGuide(self)

    def _update_title(self, bot):
        """Logged in: "v<versi> · Luna Hunting Bot - <character>" (name read over the HP bar), so the windows of
        several characters are told apart in the taskbar, and the app version is always visible in the title."""
        name = getattr(bot, "char_name", "") if bot else ""
        title = f"v{__version__} · Luna Hunting Bot" + (f" - {name}" if name else "") + instance.title_suffix()
        if title != getattr(self, "_title", None):
            self._title = title
            self.title(title)

    @staticmethod
    def _who(w, bot):
        from lunabot import notify
        return notify.who(w.slot, w.account, getattr(bot, "char_name", "") if bot else "")

    @staticmethod
    def _idle_reason(w, bot):
        """Why nothing was hunted, in detail (captcha, death, disconnect, idle, War Zone): auto-close notification."""
        try:
            return w.trouble()
        except Exception as e:
            return f"tidak diketahui ({e})"

    def _check_idle(self, w, bot, stats):
        """Close the app when it has been useless for N minutes: no kill (dead, disconnected, stuck in
        login, paused, ...) and nobody touched this window (no mouse move, click or key)."""
        minutes = float((self.cfg.get("ui") or {}).get("auto_close_minutes", 15) or 0)
        now = time.time()
        try:
            touched = self._idle.user_active(int(self.wm_frame(), 16))
        except Exception:
            touched = False
        progress = stats.get("kills") if bot and w.running else None
        moved = progress is not None and self._progress is not None and progress != self._progress
        self._progress = progress
        if touched or moved or minutes <= 0:
            if self._idle_warned:
                logging.getLogger("lunabot").info("Tutup otomatis dibatalkan (ada aktivitas lagi).")
            self._active_at, self._idle_warned = now, False
            return False
        left = self._active_at + minutes * 60 - now
        if left <= 60 and not self._idle_warned:
            self._idle_warned = True
            msg = (f"Tidak berburu & tidak disentuh {max(0, minutes - 1):.0f} menit -> aplikasi ditutup dalam 1 menit. "
                   "Gerakkan mouse di jendela ini untuk batal.")
            logging.getLogger("lunabot").warning(msg)
            if bot:
                bot._note("⏻", "Aplikasi ditutup 1 menit lagi (gerakkan mouse = batal)")
            from lunabot import notify
            notify.toast("⏻ Aplikasi tutup 1 menit lagi",
                         f"{self._who(w, bot)}\nAlasan: {self._idle_reason(w, bot)}. Gerakkan mouse di jendela bot "
                         "untuk batal.")
        if left <= 0:
            logging.getLogger("lunabot").warning("Aplikasi ditutup otomatis: %.0f menit tidak berburu & tidak "
                                                 "disentuh.", minutes)
            try:
                from lunabot import diag
                fr = bot.last_frame if bot else None
                age = (now - bot._preview_at) if bot and getattr(bot, "_preview_at", 0) else None
                diag.save_close_shot(fr, f"{minutes:.0f} menit tanpa kill & tidak disentuh; "
                                         f"{self._idle_reason(w, bot)}", age)
            except Exception:
                pass
            from lunabot import notify
            notify.toast("⛔ Game & aplikasi ditutup",
                         f"{self._who(w, bot)}\n{minutes:.0f} menit tanpa kill. Alasan: {self._idle_reason(w, bot)}.")
            self.on_close()
            return True
        return False

    def _update_feed(self, w, shown):
        """Chat-like list at the right middle of the game: each key / click of the bot and what it is for,
        8 lines at most, the oldest goes away when a new one comes. Only while the bot runs."""
        bot = w.bot
        # while paused it still shows for a while after something new (saved settings, marked spot, ...)
        fresh = bool(bot and bot.actions and time.time() - bot.actions[-1][0] < 12)
        if not (shown and (w.running or fresh) and bot and bot.actions) or self.game_hidden \
                or self.state() == "iconic" or self._inspector_active():
            self.feed.hide()
            self.feed_skill.hide()
            return
        self.feed.set_lines([(_key_name(what), why, n, t) for t, what, why, n in list(bot.actions)])
        self.feed.update_idletasks()
        gx, gy = self.game_host.winfo_rootx(), self.game_host.winfo_rooty()
        gw, gh = self.game_host.winfo_width(), self.game_host.winfo_height()
        x = gx + gw - self.feed.winfo_reqwidth() - 14
        y = gy + gh // 2 - self.feed.winfo_reqheight() // 2
        self.feed.place_at(x, y)
        # overlay TERPISAH pemantau skill, tepat di bawah daftar aksi (rata-atas, jadi menempel di bawahnya)
        mon = getattr(bot, "skill_mon", None)
        sacts = list(mon.actions) if mon else []
        if w.running and sacts:
            self.feed_skill.set_lines([(str(num), text, n, t) for t, num, text, n in sacts])
            self.feed_skill.update_idletasks()
            sx = gx + gw - self.feed_skill.winfo_reqwidth() - 14
            sy = y + self.feed.winfo_reqheight() + 18    # jarak dari feed atas (biar jelas terpisah)
            self.feed_skill.place_at(sx, sy)
        else:
            self.feed_skill.hide()

    def _update_status(self, w, shown):
        """Player moves the mouse over the game -> camera turns wait until the mouse was still 1 minute. A small
        see-through badge above the action list: bot active, camera turns active / paused with a countdown."""
        bot = w.bot
        if not (shown and w.running and bot) or self.game_hidden or self.state() == "iconic" \
                or self._inspector_active():
            self.status_badge.hide()
            return
        from lunabot.bot import CAMERA_HOLD
        gx, gy = self.game_host.winfo_rootx(), self.game_host.winfo_rooty()
        gw, gh = self.game_host.winfo_width(), self.game_host.winfo_height()
        now = time.time()
        cam_on = bool(getattr(bot, "ccfg", {}).get("enabled", False))
        if cam_on:
            try:
                if self._mouse.touched(int(self.wm_frame(), 16), (gx, gy, gw, gh)):
                    if now >= bot.camera_hold_until:
                        logging.getLogger("lunabot").info(
                            "Mouse digerakkan pemain -> putar kamera acak dijeda (lanjut setelah mouse diam 1 menit)")
                    bot.camera_hold_until = now + CAMERA_HOLD
            except Exception:
                pass
        left = bot.camera_hold_until - now if cam_on else 0
        pause_left = bot.break_left(now) if hasattr(bot, "break_left") else None
        parts = [("●", "Bot aktif", "#5ee39a")] if pause_left is None else \
            [("‖", "Jeda %d:%02d" % divmod(int(pause_left + 0.99), 60), "#ffc94d")]
        chat_left = bot.chat_left() if hasattr(bot, "chat_left") else None
        if chat_left is not None:          # player chatting: hunting waits, countdown restarts at every key
            parts = [("💬", "Chat - lanjut %d dtk" % int(chat_left + 0.99), "#7fb8f5")]
        if cam_on and left > 0:
            parts.append(("‖", "Kamera jeda %d:%02d" % divmod(int(left + 0.99), 60), "#ffc94d"))
        elif cam_on:
            parts.append(("⟳", "Kamera acak", "#6ff2dc"))
        self.status_badge.set_parts(parts)
        self.status_badge.update_idletasks()
        fh = self.feed.winfo_reqheight()
        x = gx + gw - self.status_badge.winfo_reqwidth() - 14
        y = gy + gh // 2 - fh // 2 - self.status_badge.winfo_reqheight() - 4
        self.status_badge.place_at(x, y)

    def _map_overlay_loop(self):
        """Fast loop dedicated to the map overlay, separate from the heavier main refresh: it detects the open map
        on the latest (kept-fresh) frame and draws the circle, so it appears / clears within ~0.1-0.2 s of opening /
        closing the map instead of waiting for the slower full refresh."""
        try:
            if getattr(self, "combined", False):
                w = self.worker
                shown = w.io is not None and getattr(w.io, "embedded", False)
                self._update_map_overlay(w, shown)
                self._update_annotate_overlay(w, shown)
        except Exception:
            pass
        self.after(140, self._map_overlay_loop)

    def _update_annotate_overlay(self, w, shown):
        """Draw the bot's view boxes (HP/MP/target bars, character) over the embedded game, when the player
        turned on 'Tandai area di preview'. Hidden while the game picture is hidden or minimized."""
        bot = w.bot
        on = (self._annotate_on() and shown and bot is not None and bot.last_frame is not None
              and not self.game_hidden and self.state() != "iconic" and not self._inspector_active())
        if not on:
            self.annot_overlay.hide()
            return
        try:
            fr = bot.last_frame
            fh, fw = fr.shape[:2]
            gx, gy = self.game_host.winfo_rootx(), self.game_host.winfo_rooty()
            gw, gh = self.game_host.winfo_width(), self.game_host.winfo_height()
            if fw <= 0 or fh <= 0 or gw <= 0 or gh <= 0:
                self.annot_overlay.hide()
                return
            sx, sy = gw / fw, gh / fh
            regions = getattr(bot, "regions", {}) or {}
            stats = getattr(bot, "stats", {})
            spec = []
            for key, label, color in (("hp_bar", "HP", "#ff5a5a"), ("mp_bar", "MP", "#5ab0ff")):
                reg = regions.get(key)
                if reg and len(reg) >= 4:
                    x, y, rw, rh = reg[:4]
                    spec.append(("rect", x * sx, y * sy, rw * sx, rh * sy, color, label))
            reg = regions.get("target_bar")
            if reg and len(reg) >= 4:
                x, y, rw, rh = reg[:4]
                has = bool(stats.get("target"))
                spec.append(("rect", x * sx, y * sy, rw * sx, rh * sy,
                             "#3dff57" if has else "#4fd0ff", "TARGET" if has else "target"))
            char = getattr(bot, "char", None)
            if char and len(char) >= 2:
                spec.append(("cross", char[0] * sx, char[1] * sy))
            if not spec:
                self.annot_overlay.hide()
                return
            self.annot_overlay.show(gx, gy, gw, gh, tuple(spec))
        except Exception:
            self.annot_overlay.hide()

    def _update_map_overlay(self, w, shown):
        """Draw the hunting home point + radius ring over the open world map (Peta/Map tab), only while the bot is
        active. The bot worked out where home sits on the map (map_view["home_px"], in game-frame pixels); here it
        is placed on screen over the map canvas. Hidden on the other map tabs, a closed map, or when no home yet."""
        bot = w.bot
        fr = bot.last_frame if bot else None
        # map_watch keeps last_frame fresh on the bot thread (every ~0.1 s) even during the bot's own waits, so
        # the detect below always runs on an up-to-date picture; the circle appears / clears fast.
        watch = bool(shown and w.running and bot and bot.home) and not self.game_hidden \
            and self.state() != "iconic" and not self._inspector_active()
        if bot is not None:
            bot.map_watch = watch
        if not watch or fr is None:
            self.map_overlay.hide()
            self.map_center.hide()
            return
        try:
            # detect_map (full-frame template match) is the costly part. last_frame only changes a few times a
            # second, but this loop runs more often -> cache the detection per frame object, so detect_map runs
            # at most once per new frame (not once per loop tick). This is the main thing that kept 2 windows light.
            if fr is getattr(self, "_ov_fr", None):
                info = self._ov_info
            else:
                info = bot.detect_map(fr)
                if info:
                    bot._add_overlay_geometry(fr, info)
                    if not info.get("home_px"):
                        self._overlay_why(info.get("why") or "?")
                elif bot._map_open(fr):
                    self._overlay_why("peta terbuka tapi tab 'Peta' tidak dikenali (tab lain aktif?)")
                self._ov_fr, self._ov_info = fr, info
            if not info or not info.get("canvas") or not (info.get("home_px") or info.get("scanning")):
                self.map_overlay.hide()
                self.map_center.hide()
                self.map_radar.hide()
                return
            fh, fw = fr.shape[:2]
            gx, gy = self.game_host.winfo_rootx(), self.game_host.winfo_rooty()
            gw, gh = self.game_host.winfo_width(), self.game_host.winfo_height()
            if fw <= 0 or fh <= 0 or gw <= 0 or gh <= 0:
                self.map_overlay.hide()
                self.map_center.hide()
                self.map_radar.hide()
                return
            sx, sy = gw / fw, gh / fh
            cx, cy, cw, ch = info["canvas"]
            ox, oy, ow, oh = gx + cx * sx, gy + cy * sy, cw * sx, ch * sy
            if info.get("home_px"):                                # scale known -> the real home point + radius ring
                hxp, hyp = info["home_px"]
                r = float(info.get("radius_px") or 8) * sx
                lx, ly = (hxp - cx) * sx, (hyp - cy) * sy
                self.map_overlay.show(ox, oy, ow, oh, lx, ly, r)   # faint translucent radius area
                self.map_center.show(ox, oy, ow, oh, lx, ly)       # dense red dot on top, centred on the spot
                self.map_radar.hide()
            else:                                                  # scale not learned yet -> radar sweep on the pin
                px, py = info["pin"]
                self.map_radar.show(ox, oy, ow, oh, (px - cx) * sx, (py - cy) * sy)
                self.map_overlay.hide()
                self.map_center.hide()
        except Exception as e:
            self._overlay_why("error: %s" % e)
            self.map_overlay.hide()
            self.map_center.hide()
            self.map_radar.hide()

    def _overlay_why(self, why):
        """Why the hunting-radius ring is not drawn on the open map: into the log / activity record (at most every
        15 s), so a ring that goes missing in the real game can be traced afterwards."""
        now = time.time()
        if now < getattr(self, "_ov_why_at", 0.0) and why == getattr(self, "_ov_why_last", None):
            return
        self._ov_why_at, self._ov_why_last = now + 15, why
        logging.getLogger("lunabot").info("Overlay peta: lingkaran radius tidak digambar -> %s", why)

    def _update_buttons(self, w, bot, stats):
        """Each button is usable only when what it does makes sense now (game open, in a map, calibrated)."""
        opened = bot is not None
        busy = w.status in ("Membuka game...", "Kalibrasi...") or bool(w.autologin)
        in_map = opened and (w.running or bool(stats.get("in_game")))
        calibrated = bool(opened and bot.calibrated)
        embedded = w.io is not None and getattr(w.io, "embedded", False)

        if w.running:
            main = ("❚❚   PAUSE", True, AMBER, AMBER_HOVER)
        elif w.autologin:
            main = ("⏳  LOGIN OTOMATIS...  (klik = batal)", True, ACCENT, ACCENT_HOVER)
        elif busy:
            main = (f"⏳   {w.status.upper()}", False, DISABLED, DISABLED)
        elif not opened:
            main = ("BUKA GAME DULU", False, DISABLED, DISABLED)
        elif not in_map:
            main = ("LOGIN & MASUK KE MAP DULU", False, DISABLED, DISABLED)
        elif not calibrated:
            main = ("KLIK KALIBRASI DULU", False, DISABLED, DISABLED)
        else:
            main = ("▶   MULAI BERBURU", True, GREEN, GREEN_HOVER)
        hidden = self.game_hidden if self.combined else self._hidden
        states = {
            "main": main,
            "open": not opened and not busy,
            # also before the map check sees the map: calibrating says so itself when no HP bar is there,
            # and a calibrated window counts as "in a map" from its own bars (no dead end)
            "cal": opened and not w.running and not busy,
            "vis": (embedded if self.combined else opened, "Tampilkan" if hidden else "Sembunyi"),
            "reset": opened,
        }
        if states == getattr(self, "_btn_states", None):
            return                              # nothing changed: no redraw (no flicker)
        self._btn_states = states
        text, on, color, hover = main
        self.btn_main.configure(text=text, state="normal" if on else "disabled", fg_color=color, hover_color=hover)
        if hasattr(self, "sb_main"):                # same action in the status bar, short text
            short = "❚❚  Pause" if w.running else ("✕  Batal login" if w.autologin else "▶  Mulai")
            self.sb_main.configure(text=short, state="normal" if on else "disabled",
                                   fg_color=color if on else SB_BTN, hover_color=hover if on else SB_BTN)
        self.btn_open.configure(state="normal" if states["open"] else "disabled",
                                image=self._ic_open[0 if states["open"] else 1])
        self.btn_cal.configure(state="normal" if states["cal"] else "disabled",
                               image=self._ic_cal[0 if states["cal"] else 1])
        vis_on, vis_text = states["vis"]
        vis_enabled = vis_on or hidden
        vis_icon = (self._ic_show if hidden else self._ic_hide)[0 if vis_enabled else 1]
        self.btn_vis.configure(text=vis_text, image=vis_icon,
                               state="normal" if vis_enabled else "disabled")
        self.btn_reset.configure(state="normal" if states["reset"] else "disabled",
                                 image=self._ic_reset[0 if states["reset"] else 1])

    def open_big_preview(self):
        if self._big and self._big.winfo_exists():
            self._big.lift()
            self._big.focus_force()
            return
        self._big = BigPreview(self)

    def _annotate_on(self):
        return bool(getattr(self, "annotate_var", None) is not None and self.annotate_var.get())

    def _annotated(self, frame, bot, w):
        """A copy of the game frame (game-pixel space, so calibration regions line up) with the bot's view drawn
        on it: HP/MP bars, the monster HP bar (lit when a target is locked) and the character position. Helps the
        player confirm the bot "sees" the right things. BGR colours (OpenCV)."""
        img = frame.copy()
        try:
            h, wd = img.shape[:2]
            th = max(1, round(min(wd, h) / 360))                 # line thickness scales with the frame
            regions = getattr(bot, "regions", {}) or {}
            stats = getattr(bot, "stats", {}) if bot else {}
            has_target = bool(stats.get("target"))
            items = [("hp_bar", "HP", (90, 90, 255)), ("mp_bar", "MP", (255, 170, 80))]
            for key, label, color in items:
                reg = regions.get(key)
                if not reg or len(reg) < 4:
                    continue
                x, y, rw, rh = (int(round(v)) for v in reg[:4])
                cv2.rectangle(img, (x, y), (x + rw, y + rh), color, th)
                cv2.putText(img, label, (x, max(10, y - 4)), cv2.FONT_HERSHEY_SIMPLEX,
                            0.4, color, max(1, th), cv2.LINE_AA)
            reg = regions.get("target_bar")
            if reg and len(reg) >= 4:
                x, y, rw, rh = (int(round(v)) for v in reg[:4])
                color = (60, 255, 70) if has_target else (70, 210, 255)   # lit green when a target is locked
                cv2.rectangle(img, (x, y), (x + rw, y + rh), color, th + (1 if has_target else 0))
                cv2.putText(img, "TARGET" if has_target else "target", (x, max(10, y - 4)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.42, color, max(1, th), cv2.LINE_AA)
            char = getattr(bot, "char", None)
            if char and len(char) >= 2:
                cx, cy = int(round(char[0])), int(round(char[1]))
                s = max(5, round(min(wd, h) / 90))
                cv2.line(img, (cx - s, cy), (cx + s, cy), (0, 255, 255), th)
                cv2.line(img, (cx, cy - s), (cx, cy + s), (0, 255, 255), th)
        except Exception:
            return frame
        return img

    def refresh_preview(self):
        """Live preview, ~12 fps; only redrawn when the worker has a new frame."""
        w = self.worker
        annotate = (self.preview is not None and self._annotate_on()
                    and w.bot is not None and w.bot.last_frame is not None)
        src = w.bot.last_frame if annotate else (w.preview if self.preview is not None else None)
        if src is not None and (src is not self._shown_frame or annotate != getattr(self, "_shown_anno", None)):
            self._shown_frame = src
            self._shown_anno = annotate
            frame = self._annotated(src, w.bot, w) if annotate else src
            # fit inside the 16:9 preview box whatever the game's aspect ratio is
            h, wd = frame.shape[:2]
            scale = min(PREVIEW_W / wd, PREVIEW_H / h)
            pw, ph = max(1, int(wd * scale)), max(1, int(h * scale))
            img = Image.fromarray(cv2.cvtColor(cv2.resize(frame, (pw, ph), interpolation=cv2.INTER_AREA),
                                               cv2.COLOR_BGR2RGB))
            self._preview_img = ctk.CTkImage(light_image=img, dark_image=img, size=(pw, ph))
            self.preview.configure(image=self._preview_img, text="")
        self.after(80, self.refresh_preview)

    # ---------- inspektur area baca (per kelompok: Vitals / Skill & Buff / Peta / Berburu) ----------
    INSPECT_GROUPS = (("vitals", "❤ Vitals"), ("skill", "✦ Skill & Buff"),
                      ("peta", "🗺 Peta"), ("berburu", "⚔ Berburu"))

    def _inspect_spec(self, bot, fw, fh):
        """Daftar region (piksel FRAME) yang bot pakai mengolah data. Tiap kotak punya 'group' supaya inspektur
        bisa menampilkannya per-kelompok (biar tidak tumpang tindih). 'region_key' = kunci di calibration.regions,
        'skill_key' = tombol skill (disimpan ke hotbar), 'editable' = bisa digeser di mode Kalibrasi."""
        regs = getattr(bot, "regions", {}) or {}
        out = []

        def rect(group, key, region_key, x, y, w, h, label, color, desc, editable):
            out.append(dict(group=group, key=key, region_key=region_key, shape="rect", x=float(x), y=float(y),
                            w=float(w), h=float(h), label=label, color=color, desc=desc, editable=editable))

        # ---- VITALS: bar HP/MP/EXP, bar HP monster, titik karakter ----
        for rk, label, color, desc in (
            ("hp_bar", "BAR HP", "#ff5a5a",
             "BAR HP\nDiambil: persen isi bar (warna merah) + angka HP cur/max (OCR teks di bar)."),
            ("mp_bar", "BAR MP", "#5ab0ff",
             "BAR MP\nDiambil: persen isi bar (warna biru) + angka MP cur/max (OCR teks di bar)."),
            ("exp_bar", "BAR EXP", "#ffd23d",
             "BAR EXP\nDiambil: persen EXP (teks persen di dekat bar)."),
            ("target_bar", "BAR HP MONSTER", "#3dff57",
             "BAR HP MONSTER (target)\nDiambil: ada/tidaknya target terkunci + persen HP monster\n"
             "(turun = sedang kena serang)."),
        ):
            r = regs.get(rk)
            if r and len(r) >= 4:
                x, y, w, h = r[:4]
                rect("vitals", rk, rk, x, y, w, h, label, color, desc, True)
        char = getattr(bot, "char", None)
        if char and len(char) >= 2:
            out.append(dict(group="vitals", key="char", region_key=None, shape="cross",
                            x=float(char[0]), y=float(char[1]), label="TITIK KARAKTER", color="#ffe100",
                            desc="TITIK KARAKTER (pusat layar)\nAcuan jarak ke monster & radius area berburu.\n"
                                 "(bisa digeser di mode Kalibrasi)", editable=True))

        # ---- SKILL & BUFF: area hotbar (tempat gambar skill/buff diambil), slot skill, baris buff status ----
        try:
            panel = bot._hotbar_panel(bot.last_frame)      # read-only (cv2 saja): (xl, xr, top, bot)
        except Exception:
            panel = None
        if panel:
            xl, xr, ptop, pbot = panel
            rect("skill", "hotbar", None, xl, ptop, xr - xl, pbot - ptop, "AREA HOTBAR (SKILL & BUFF)", "#ffb14d",
                 "AREA HOTBAR\nDari sini bot MENGAMBIL GAMBAR tiap ikon skill & buff saat Kalibrasi\n"
                 "(untuk mengisi daftar skill/buff & belajar ikonnya). Baris bawah = skill (1..0),\n"
                 "baris atas (kalau terbuka) = buff (C+1..C+0).", False)

        def skill_box(num, key, x, y, w, h, extra=""):
            out.append(dict(group="skill", key="skill%d" % num, region_key=None, skill_key=key, shape="rect",
                            x=float(x), y=float(y), w=float(w), h=float(h),
                            label="SKILL %d" % num, color="#ff8a3d",
                            desc="IKON SKILL %d\nKecerahan ikon dipantau untuk tahu kapan skill RELEASE & kapan\n"
                                 "COOLDOWN selesai (panel Pantau Skill).\n"
                                 "(bisa digeser/ubah ukuran di mode Kalibrasi — disimpan ke hotbar)%s"
                                 % (num, extra), editable=True))

        mon = getattr(bot, "skill_mon", None)
        skills = getattr(bot, "skills", []) or []
        skill_nums = getattr(bot, "skill_nums", []) or []
        slots = getattr(mon, "slots", None) or {}
        if slots:
            num_key = {int(num): s.get("key") for s, num in zip(skills, skill_nums)}
            for num, slot in sorted(slots.items()):
                x, y, w, h = slot
                skill_box(num, num_key.get(num), x, y, w, h)
        elif skills:
            n = len(skills)
            sz = max(26, int(fw * 0.034)); gap = max(4, int(sz * 0.25))
            x0 = max(4, (fw - (n * sz + (n - 1) * gap)) // 2); y0 = int(fh * 0.90) - sz
            for i, (s, num) in enumerate(zip(skills, skill_nums)):
                skill_box(int(num), s.get("key"), x0 + i * (sz + gap), y0, sz, sz,
                          "\n⚠ Posisi default (hotbar belum dikalibrasi) — geser ke ikon skill lalu Simpan.")
        try:
            bb = bot._buff_bar(bot.last_frame)
        except Exception:
            bb = None
        if bb:
            (bx, by, bw, bh), _cell = bb
            rect("skill", "buffbar", "buff_bar", bx, by, bw, bh, "BARIS BUFF AKTIF", "#5dff7e",
                 "BARIS BUFF AKTIF (dekat HUD)\nDicek apakah ikon buff masih tampil (buff aktif) supaya tidak\n"
                 "dipasang ulang saat start. (beda dari baris buff di hotbar.)\n"
                 "(bisa digeser/ubah ukuran di mode Kalibrasi)", True)
        else:
            rect("skill", "buffbar", "buff_bar", int(fw * 0.20), int(fh * 0.06), int(fw * 0.26), int(fh * 0.07),
                 "BARIS BUFF AKTIF", "#5dff7e",
                 "BARIS BUFF AKTIF (dekat HUD)\nDicek apakah ikon buff masih tampil (buff aktif).\n"
                 "⚠ Posisi default (belum terdeteksi) — geser ke baris ikon buff lalu Simpan.", True)

        # ---- PETA: jangkar koordinat + deteksi peta dunia (W) terbuka ----
        a = getattr(bot, "coord_anchor", None)
        if a and len(a) >= 4:
            x, y, w, h = a[:4]
            rect("peta", "anchor", None, x, y, w, h, "JANGKAR KOORDINAT", "#b98bff",
                 "JANGKAR KOORDINAT (tombol channel)\nKoordinat (x,y) karakter dibaca DI KANAN kotak ini;\n"
                 "nama & sinyal map dibaca DI ATASnya. (otomatis)", False)
        cx, cy = fw // 2, fh // 2
        rect("peta", "mapopen", None, cx + 150, max(0, cy - 200), min(fw, cx + 375) - (cx + 150),
             min(fh, cy + 280) - max(0, cy - 200), "DETEKSI PETA TERBUKA", "#7fd0ff",
             "DETEKSI PETA DUNIA TERBUKA (tombol W)\nBot menekan W (keyboard) untuk buka/tutup peta dunia.\n"
             "Peta dianggap TERBUKA jika panel info biru-gelap muncul di sini (plus garis judul di atas).\n"
             "Dipakai agar klik jalan tidak ketelan dialog peta. (otomatis)", False)

        # ---- BERBURU: area pindai monster + area putar kamera ----
        rect("berburu", "scan", None, 2, 2, fw - 4, fh - 4, "AREA PINDAI MONSTER", "#8a9a6a",
             "AREA PINDAI MONSTER\nSeluruh layar dipindai warna monster (monster_colors) untuk mendeteksi &\n"
             "menghitung monster. Area yang dikecualikan (exclude_regions) tidak dihitung.", False)
        try:
            from lunabot.bot import CAMERA_FROM
            fx0, fx1, fy0, fy1 = CAMERA_FROM
            rect("berburu", "camera", None, fw - fx0, fh - fy0, fx0 - fx1, fy0 - fy1, "AREA PUTAR KAMERA", "#2ff5d2",
                 "AREA PUTAR KAMERA\nDi tanah kanan-bawah ini bot menahan klik-kanan lalu geser mouse\n"
                 "untuk memutar kamera (acak).", False)
        except Exception:
            pass
        return out

    def _inspector_active(self):
        ins = getattr(self, "inspector", None)
        return bool(ins and getattr(ins, "active", False))

    def open_inspector(self):
        w = self.worker
        bot = getattr(w, "bot", None)
        logg = logging.getLogger("lunabot")
        if not getattr(self, "combined", False) or self.game_hidden:
            logg.warning("Inspektur: game harus tampil di dalam aplikasi (Setelan → Tampilan).")
            return
        if bot is None or bot.last_frame is None:
            logg.warning("Inspektur: buka game & klik Kalibrasi dulu.")
            return
        fr = bot.last_frame
        fh, fw = fr.shape[:2]
        gx, gy = self.game_host.winfo_rootx(), self.game_host.winfo_rooty()
        gw, gh = self.game_host.winfo_width(), self.game_host.winfo_height()
        if min(fw, fh, gw, gh) <= 0:
            return
        sx, sy = gw / fw, gh / fh
        boxes = []
        for s in self._inspect_spec(bot, fw, fh):
            b = dict(s)
            if s["shape"] == "cross":
                b["x"], b["y"] = s["x"] * sx, s["y"] * sy
            else:
                b["x"], b["y"], b["w"], b["h"] = s["x"] * sx, s["y"] * sy, s["w"] * sx, s["h"] * sy
            boxes.append(b)
        self.inspector.open(gx, gy, gw, gh, boxes, (sx, sy))

    def _save_inspector(self, boxes):
        """Mode kalibrasi manual: tulis posisi kotak (yang editable) kembali ke calibration, simpan & terapkan."""
        w = self.worker
        bot = getattr(w, "bot", None)
        if bot is None or w.io is None:
            return False
        sx, sy = self.inspector.scale
        new = copy.deepcopy(w.cfg)
        cal = new.setdefault("calibration", {}).setdefault(w.io.kind, {})
        regs = cal.setdefault("regions", {})
        hotbar = cal.setdefault("hotbar", {})
        hb_skills = hotbar.setdefault("skills", [])
        for b in boxes:
            if not b.get("editable"):
                continue
            if b["shape"] == "cross":
                # the box is in this window's pixels; the shared calibration uses the calibration's screen size
                cal["character_pos"] = bot.to_cal_point([int(round(b["x"] / sx)), int(round(b["y"] / sy))])
            elif b.get("skill_key") is not None:        # kotak ikon skill -> simpan ke hotbar (per tombol)
                slot = [int(round(b["x"] / sx)), int(round(b["y"] / sy)),
                        int(round(b["w"] / sx)), int(round(b["h"] / sy))]
                key = str(b["skill_key"])
                ent = next((e for e in hb_skills if str(e.get("key")) == key), None)
                if ent is None:
                    hb_skills.append({"key": b["skill_key"], "slot": slot})
                else:
                    ent["slot"] = slot
            elif b.get("region_key"):
                r = [int(round(b["x"] / sx)), int(round(b["y"] / sy)),
                     int(round(b["w"] / sx)), int(round(b["h"] / sy))]
                if b["region_key"] == "target_bar":     # centred on screen: undo this window's size shift
                    r = bot.to_cal_space(r)
                regs[b["region_key"]] = r
        cal["game_px"] = True          # posisi diset manual di frame game -> jangan digeser ulang oleh relocate
        self.cfg["calibration"] = new.get("calibration", self.cfg.get("calibration"))
        config.save(new)
        config.save_global_cal(w.io.kind, cal)          # kalibrasi global: dibagi ke semua window (saat start)
        self.worker.send("apply_config", copy.deepcopy(new), True)
        logging.getLogger("lunabot").info("Kalibrasi manual disimpan global (dipakai semua window).")
        return True

    # ---------- cek & pasang update dari GitHub Releases ----------
    def _build_update_tab(self, tab):
        self._hint(tab, "Versi aplikasi ini ada di judul jendela (paling atas). Di sini kamu bisa cek rilis "
                        "terbaru di GitHub. Kalau ada yang lebih baru, tekan “Update sekarang” — "
                        "aplikasi akan tertutup saat memasang, jadi hentikan dulu bot yang sedang berburu.").pack(
            anchor="w", pady=(2, 8))
        self.upd_latest_lbl = ctk.CTkLabel(tab, text="Versi terbaru di GitHub:  (mengecek…)",
                                           font=F(15, "bold"), text_color=MUTED)
        self.upd_latest_lbl.pack(anchor="w", pady=(0, 8))
        row = ctk.CTkFrame(tab, fg_color="transparent")
        row.pack(fill="x")
        self.upd_check_btn = ctk.CTkButton(row, text="Cek update", width=120, height=30, corner_radius=10,
                                           fg_color=SURFACE2, hover_color=BORDER, border_width=1, border_color=BORDER,
                                           font=F(12, "bold"), command=self._check_update_async)
        self.upd_check_btn.pack(side="left")
        self.upd_update_btn = ctk.CTkButton(row, text="⬇  Update sekarang", width=170, height=30, corner_radius=10,
                                            fg_color=GREEN, hover_color="#1c8f4e", font=F(12, "bold"),
                                            command=self._do_update, state="disabled")
        self.upd_update_btn.pack(side="left", padx=8)
        ctk.CTkButton(row, text="Buka halaman rilis", width=150, height=30, corner_radius=10, fg_color="transparent",
                      hover_color=SURFACE2, border_width=1, border_color=BORDER, font=F(12),
                      command=lambda: webbrowser.open(update.RELEASES_PAGE)).pack(side="left")
        self.upd_status = ctk.CTkLabel(tab, text="", font=F(11), text_color=MUTED)
        self.upd_status.pack(anchor="w", pady=(8, 2))
        ctk.CTkLabel(tab, text="Catatan rilis terbaru (apa saja yang berubah):", font=F(11, "bold"),
                     text_color=MUTED).pack(anchor="w", pady=(4, 2))
        self.upd_notes = ctk.CTkTextbox(tab, font=F(12), corner_radius=8, border_width=1)
        self.upd_notes.pack(fill="both", expand=True)
        self.upd_notes.configure(state="disabled")
        self._upd_info = None
        self.after(1200, self._check_update_async)      # cek otomatis sekali saat aplikasi dibuka

    def _check_update_async(self):
        self.upd_check_btn.configure(state="disabled")
        self.upd_latest_lbl.configure(text="Versi terbaru:  (mengecek…)", text_color=MUTED)
        threading.Thread(target=self._check_update_worker, daemon=True).start()

    def _check_update_worker(self):
        try:
            info, err = update.check_latest(), None
        except Exception as e:
            info, err = None, str(e)
        self.after(0, lambda: self._check_update_done(info, err))

    def _check_update_done(self, info, err):
        self.upd_check_btn.configure(state="normal")
        if not info:
            self.upd_latest_lbl.configure(text="Versi terbaru:  gagal cek (periksa koneksi internet)", text_color=AMBER)
            self.upd_status.configure(text=(f"Detail: {err}" if err else ""), text_color=MUTED)
            return
        self._upd_info = info
        if update.is_newer(info["version"], __version__):
            self.upd_latest_lbl.configure(text=f"Versi terbaru:  {info['version']}   —   ADA UPDATE!",
                                          text_color=GREEN)
            self.upd_update_btn.configure(state="normal" if info.get("url") else "disabled")
            self.upd_status.configure(
                text=("" if info.get("url") else "Installer tidak ditemukan di rilis — pakai tombol halaman rilis."),
                text_color=MUTED)
        else:
            self.upd_latest_lbl.configure(text=f"Versi terbaru:  {info['version']}   (sudah versi terbaru ✓)",
                                          text_color=MUTED)
            self.upd_update_btn.configure(state="disabled")
            self.upd_status.configure(text="")
        self.upd_notes.configure(state="normal")
        self.upd_notes.delete("1.0", "end")
        self.upd_notes.insert("1.0", self._pretty_notes(info.get("notes")) or "(tidak ada catatan rilis)")
        self.upd_notes.configure(state="disabled")

    @staticmethod
    def _pretty_notes(md):
        """Catatan rilis GitHub ditulis dalam Markdown (##, **, -, [teks](url)). Kotak teks biasa tidak
        merender Markdown, jadi bersihkan jadi teks yang enak dibaca: judul jadi baris biasa, **tebal**
        tanpa bintang, poin jadi '•', tautan jadi 'teks (url)'."""
        out = []
        for raw in (md or "").splitlines():
            s = raw.rstrip()
            s = re.sub(r"`([^`]*)`", r"\1", s)                       # `kode` -> kode
            s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)                  # **tebal** -> tebal
            s = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"\1", s)         # *miring* -> miring
            s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", s)     # [teks](url) -> teks (url)
            st = s.lstrip()
            lead = s[:len(s) - len(st)]
            if st.startswith("#"):
                out.append("")                                       # baris kosong sebelum judul
                out.append(st.lstrip("#").strip().upper())           # judul jadi HURUF BESAR biar menonjol
            elif st.startswith("> "):
                out.append(lead + st[2:])
            elif st.startswith("- ") or st.startswith("* "):
                out.append(lead + "• " + st[2:])
            else:
                out.append(s)
        return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()

    def _do_update(self):
        info = self._upd_info
        if not info or not info.get("url"):
            return
        if not messagebox.askyesno("Update", f"Unduh & pasang versi {info['version']} sekarang?\n\n"
                                   "Aplikasi akan tertutup saat memasang. Pastikan bot tidak sedang berburu, dan "
                                   "tutup dulu window Luna Hunting Bot lain kalau ada."):
            return
        self.upd_update_btn.configure(state="disabled")
        self.upd_check_btn.configure(state="disabled")
        threading.Thread(target=self._do_update_worker, args=(info,), daemon=True).start()

    def _do_update_worker(self, info):
        dest = str(Path(tempfile.gettempdir()) / f"LunaHuntingBot-Setup-{info['version']}.exe")

        def prog(done, total):
            txt = f"Mengunduh… {done * 100 // total}%" if total else f"Mengunduh… {done // 1024} KB"
            self.after(0, lambda: self.upd_status.configure(text=txt, text_color=MUTED))

        try:
            update.download(info["url"], dest, progress=prog)
        except Exception as e:
            self.after(0, lambda: (self.upd_status.configure(text=f"Gagal mengunduh: {e}", text_color=RED),
                                   self.upd_update_btn.configure(state="normal"),
                                   self.upd_check_btn.configure(state="normal")))
            return
        self.after(0, lambda: self._launch_installer(dest))

    def _launch_installer(self, path):
        self.upd_status.configure(text="Membuka installer… aplikasi akan ditutup.", text_color=GREEN)
        try:
            os.startfile(path)
        except Exception as e:
            self.upd_status.configure(text=f"Gagal membuka installer: {e}", text_color=RED)
            self.upd_update_btn.configure(state="normal")
            self.upd_check_btn.configure(state="normal")
            return
        self.after(900, self.on_close)      # tutup app supaya installer bisa menimpa file program

    def on_close(self):
        self.worker.send("quit")
        self.worker.join(timeout=5)
        self.destroy()


class Overlay(tk.Toplevel):
    """A borderless see-through popup owned by the app window: it floats over the game, goes away with the
    app (minimize), never takes the keyboard from the game and is not in the bot's screenshots."""

    def __init__(self, app, alpha=0.8, font_size=12, on_click=None):
        super().__init__(app)
        self.withdraw()
        self.overrideredirect(True)
        self.transient(app)
        self.attributes("-alpha", alpha)
        self.lbl = tk.Label(self, text="", font=(FONT, font_size, "bold"), fg="#ffffff", bd=0,
                            padx=max(14, font_size), pady=max(5, font_size // 3), highlightthickness=2)
        self.lbl.pack()
        if on_click:
            self.lbl.configure(cursor="hand2")
            self.lbl.bind("<Button-1>", lambda _: on_click())
        self._shown = None
        self.update_idletasks()
        try:                                    # no activation (keyboard stays in the game), no taskbar button
            import ctypes
            hwnd = int(self.wm_frame(), 16)
            u = ctypes.windll.user32
            u.GetWindowLongW.restype = ctypes.c_long
            ex = u.GetWindowLongW(hwnd, -20)
            u.SetWindowLongW(hwnd, -20, ctypes.c_long(ex | 0x08000000 | 0x00000080))
        except Exception:
            pass

    def show(self, text, bg, frame, x, y, alpha=None):
        if self.lbl.cget("text") != text or self.lbl.cget("bg") != bg:
            self.lbl.configure(text=text, bg=bg, highlightbackground=frame, highlightcolor=frame)
            self.update_idletasks()
        if x is None:
            return
        self._fade_gen = getattr(self, "_fade_gen", 0) + 1      # stop a fade still running
        if alpha is not None:
            self.attributes("-alpha", alpha)
            self._alpha = alpha
        pos = (x, y)
        if self._shown != pos:
            self.geometry(f"+{x}+{y}")
            self._shown = pos
        if self.state() == "withdrawn":
            self.deiconify()
            self.lift()                         # Tk only really shows a borderless window on lift
        _stack_on_owner(self, self.master)      # right above its app window, not above every program

    def fade_out(self, after, steps=8, ms=35):
        """Fade away, then hide."""
        gen = self._fade_gen = getattr(self, "_fade_gen", 0) + 1
        start = getattr(self, "_alpha", 0.75)

        def tick(i):
            if gen != self._fade_gen:
                return                          # shown again meanwhile
            if i >= steps:
                self.hide()
                return
            self.attributes("-alpha", start * (1 - (i + 1) / steps))
            after(ms, lambda: tick(i + 1))
        tick(0)

    def hide(self):
        if self.state() != "withdrawn":
            self.withdraw()
        self._shown = None


def _key_name(key):
    """'C+9' -> 'Ctrl+9', 'tab' -> 'Tab', 'klik' -> 'Klik' (as shown in the action list)."""
    k = str(key)
    for short, full in (("C+", "Ctrl+"), ("A+", "Alt+"), ("S+", "Shift+")):
        if k.upper().startswith(short):
            k = full + k[2:]
    parts = k.split("+")
    return "+".join(p if len(p) <= 1 else p[:1].upper() + p[1:] for p in parts)


def _stack_on_owner(popup, owner):
    """Put a see-through popup right above its own app window in the Windows z-order (not above every
    window): another program over the app covers the popup too, and each bot window keeps its own."""
    try:
        import ctypes
        u = ctypes.windll.user32
        u.GetWindow.restype = ctypes.c_void_p
        u.GetWindowLongW.restype = ctypes.c_long
        me = int(popup.wm_frame(), 16)
        app = int(owner.wm_frame(), 16)
        above = u.GetWindow(ctypes.c_void_p(app), 3)            # GW_HWNDPREV: the window right above the app
        if above == me:
            return                                              # already in place
        mine = {me}
        for other in getattr(owner, "_popups", ()):
            try:
                mine.add(int(other.wm_frame(), 16))
            except Exception:
                pass
        while above and above in mine:                          # our other popups may sit there: go past them
            above = u.GetWindow(ctypes.c_void_p(above), 3)
        app_top = u.GetWindowLongW(ctypes.c_void_p(app), -20) & 0x8           # app itself "always on top"
        if not above:
            above = -1 if app_top else 0                        # HWND_TOPMOST / HWND_TOP
        elif not app_top and u.GetWindowLongW(ctypes.c_void_p(above), -20) & 0x8:
            above = 0                                           # a topmost window: top of the normal windows
        me_top = u.GetWindowLongW(ctypes.c_void_p(me), -20) & 0x8
        if me_top and not app_top:
            u.SetWindowPos(ctypes.c_void_p(me), ctypes.c_void_p(-2), 0, 0, 0, 0, 0x1 | 0x2 | 0x10 | 0x200)
        # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_NOOWNERZORDER
        u.SetWindowPos(ctypes.c_void_p(me), ctypes.c_void_p(above), 0, 0, 0, 0, 0x1 | 0x2 | 0x10 | 0x200)
    except Exception:
        popup.lift(owner)


def _mix(a, b, t):
    """Colour between a and b ('#rrggbb'), t = 0..1."""
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


# colour of a line in the action list, by what it is for (first match wins)
FEED_GROUPS = [
    (("captcha",), "#ff6fd0"),                                                      # captcha: pink
    (("potion", "duduk", "berdiri", "mp sudah", "istirahat"), "#4fd8ff"),           # HP / MP: light blue
    (("buff", "diri sendiri"), "#5dff7e"),                                          # buff: green
    (("serang", "skill"), "#ff8a3d"),                                               # attack: orange
    (("cari", "pilih monster", "macet", "hindari", "target"), "#ffe100"),           # finding a monster: yellow
    (("map", "jalan", "titik", "balik", "pindah"), "#a98bff"),                      # moving: purple
    (("kamera",), "#2ff5d2"),                                                       # camera turn: teal
]
FEED_OTHER = "#ffffff"                                                              # the rest (focus, chat ...)


def _feed_color(why):
    w = (why or "").lower()
    for words, color in FEED_GROUPS:
        if any(k in w for k in words):
            return color
    return FEED_OTHER


class ActionFeed(tk.Toplevel):
    """Chat-like list over the game: coloured text (by kind of action) with a thin dark outline, no box behind
    it. Newest line at the bottom, 8 at most. A new line slides the others up and lights up white for a moment;
    older lines get dimmer. Clicks pass through it to the game, it never takes the keyboard and is not in the
    bot's screenshots (it is a window of the app, not part of the page). It sits right above its own app window
    only, so other programs over the app cover it."""
    LINES = 8
    TOP_ALIGN = False                           # False: baris terbaru di bawah; True: blok rata-atas (feed di bawah)
    HEADER = None                               # kalau diisi: judul di baris paling atas (menandai feed terpisah)
    KEY = "#010203"                             # this colour is see-through (the whole background)
    W, LINE_H = 560, 20
    FRAME_MS = 20                               # animation frame
    FLASH_S = 0.9                               # new line / counter up: white -> its own colour
    DIM = 0.22                                  # oldest line this much darker (same colour, still bright)

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.withdraw()
        self.overrideredirect(True)
        self.transient(app)
        self.configure(bg=self.KEY)
        self.attributes("-transparentcolor", self.KEY)
        self._hdr_rows = 1 if self.HEADER else 0        # satu baris ekstra di atas untuk judul (feed terpisah)
        self.canvas = tk.Canvas(self, width=self.W, height=(self.LINES + self._hdr_rows) * self.LINE_H + 6,
                                bg=self.KEY, highlightthickness=0, bd=0)
        self.canvas.pack()
        self.font = ("Segoe UI Semibold", 10)   # semibold: bright enough over the game, not as heavy as bold
        import tkinter.font as tkfont
        self._fontobj = tkfont.Font(family="Segoe UI Semibold", size=10)   # to measure text width (ellipsis)
        self._lines = []                        # [(key, why, n, time)]
        self._born = []                         # when each line appeared / last counted up
        self._slide = 0.0                       # lines still to slide up (animation)
        self._job = None
        self._pos = None

    def _style(self):
        """No activation (keyboard stays in the game), no taskbar button, clicks go through."""
        try:
            import ctypes
            hwnd = int(self.wm_frame(), 16)
            u = ctypes.windll.user32
            u.GetWindowLongW.restype = ctypes.c_long
            ex = u.GetWindowLongW(hwnd, -20)
            want = 0x08000000 | 0x00000080 | 0x00000020
            if ex & want != want:
                u.SetWindowLongW(hwnd, -20, ctypes.c_long(ex | want))
        except Exception:
            pass

    def set_lines(self, lines):
        lines = list(lines[-self.LINES:])
        if lines == self._lines:
            return
        old, now = self._lines, time.time()
        ids = [(ln[0], ln[1]) for ln in lines]
        prev = [(ln[0], ln[1]) for ln in old]
        shift = len(lines)                      # how many lines are new (the rest moved up)
        for s in range(len(lines) + 1):
            keep = len(lines) - s
            if keep <= len(prev) and ids[:keep] == prev[len(prev) - keep:]:
                shift = s
                break
        keep = len(lines) - shift
        born = (self._born[len(self._born) - keep:] if keep else []) + [now] * shift
        if shift == 0 and lines and old and lines[-1][2] != old[-1][2]:
            born[-1] = now                      # the same line counted up (x2, x3 ...): light it up again
        self._born, self._lines = born, lines
        if shift and old:
            self._slide = min(float(self.LINES), self._slide + shift)
        self._animate()

    def _animate(self):
        if self._job:
            self.after_cancel(self._job)
            self._job = None
        self._draw()
        now = time.time()
        if self._slide > 0 or any(now - b < self.FLASH_S for b in self._born):
            self._job = self.after(self.FRAME_MS, self._tick)

    def _tick(self):
        self._job = None
        if self._slide > 0:
            self._slide = max(0.0, self._slide - max(0.08, self._slide / 4))   # ease out
        self._animate()

    def _draw(self):
        c = self.canvas
        c.delete("all")
        lines, now = self._lines, time.time()
        hdr = self._hdr_rows
        if hdr:                                 # judul panel (feed terpisah): baris paling atas
            self._draw_header(c)
        top = hdr + (0 if self.TOP_ALIGN else self.LINES - len(lines))   # newest at bottom, or a top-aligned block
        bottom = (self.LINES + hdr) * self.LINE_H + 6
        for i, (key, why, n, *rest) in enumerate(lines):
            age = len(lines) - 1 - i
            y = 3 + (top + i + self._slide) * self.LINE_H + self.LINE_H // 2
            if y - self.LINE_H // 2 > bottom:
                continue                        # still below the list (sliding in)
            tail = f"  ×{n}" if n > 1 else ""
            text = f"[{key}]  {why}{tail}"       # no time here: it is in diagnostik/aktivitas*.log
            maxw = self.W - 26                   # keep the line inside the window: ellipsize instead of clipping
            if self._fontobj.measure(text) > maxw:
                prefix = f"[{key}]  "
                avail = maxw - self._fontobj.measure(prefix + "…" + tail)
                w = why
                while w and self._fontobj.measure(w) > avail:
                    w = w[:-1]
                text = prefix + w.rstrip() + "…" + tail
            color = _mix(self._color_for(key, why), "#000000", self.DIM * age / (self.LINES - 1))
            fresh = 1 - min(1.0, (now - self._born[i]) / self.FLASH_S) if i < len(self._born) else 0
            if fresh > 0:
                color = _mix(color, "#ffffff", fresh)
            x = self.W - 16
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (1, 1)):  # thin outline + shadow: readable
                c.create_text(x + dx, y + dy, text=text, font=self.font, fill="#000000", anchor="e")
            c.create_text(x, y, text=text, font=self.font, fill=color, anchor="e")
            r = 4 if age == 0 else 3            # coloured dot: kind of action at a glance; newest is bigger
            c.create_oval(x + 8 - r, y - r, x + 8 + r, y + r, fill=color, outline="#000000")

    def place_at(self, x, y):
        if self._pos != (x, y):
            self.geometry(f"+{x}+{y}")
            self._pos = (x, y)
        if self.state() == "withdrawn":
            self.deiconify()
            self.lift()                         # Tk only really shows a borderless window on lift
        self._style()                           # Tk may put its own style back (show / lift)
        _stack_on_owner(self, self.app)         # right above its app window, not above every program

    def _draw_header(self, c):
        """Judul panel (feed terpisah) di baris atas. Default: teks abu rata-kanan + garis pemisah tipis."""
        hy, hx = 3 + self.LINE_H // 2, self.W - 16
        hfont = ("Segoe UI Semibold", 8)
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (1, 1)):
            c.create_text(hx + dx, hy + dy, text=self.HEADER, font=hfont, fill="#000000", anchor="e")
        c.create_text(hx, hy, text=self.HEADER, font=hfont, fill="#aeb9c6", anchor="e")
        c.create_line(16, self.LINE_H - 1, self.W - 14, self.LINE_H - 1, fill="#5a6673")

    @staticmethod
    def _round_pill(c, x0, y0, x1, y1, fill, outline):
        """Badge membulat (sama seperti pill status 'Bot aktif')."""
        r = (y1 - y0) // 2
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1,
               x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        return c.create_polygon(*pts, smooth=True, fill=fill, outline=outline)

    def _color_for(self, key, why):
        """Warna satu baris. Default: menurut jenis aksi (why). Subkelas bisa menimpanya (mis. per nomor skill)."""
        return _feed_color(why)

    def hide(self):
        if self.state() != "withdrawn":
            self.withdraw()
        self._pos = None


class SkillFeed(ActionFeed):
    """Overlay TERPISAH, tepat di bawah daftar aksi: catatan pemantau skill (release / selesai cooldown /
    lama cooldown). Isinya dari bot.skill_mon.actions. Warna dibedakan per NOMOR skill (bukan jenis aksi),
    jadi semua baris skill yang sama berwarna sama; rata-atas supaya menempel di bawah daftar aksi."""
    LINES = 6
    TOP_ALIGN = True
    HEADER = "PANTAU SKILL"
    HDR_DOT = "#7fb8f5"                          # titik header (bergaya pill status 'Bot aktif')
    PALETTE = ["#ff8a3d", "#4fd8ff", "#5dff7e", "#ffe100", "#a98bff", "#2ff5d2",
               "#ff6fd0", "#8fd14f", "#ff5a5a", "#59b0ff"]   # warna per nomor skill (diulang kalau >10)

    def _draw_header(self, c):
        """Header bergaya PILL STATUS (seperti 'Bot aktif'): titik warna + teks pada badge membulat, rata-kanan."""
        import tkinter.font as tkfont
        if not hasattr(self, "_hfont"):
            self._hfont = tkfont.Font(family=FONT, size=9)
        cy, dot = self.LINE_H // 2, 4
        tw = self._hfont.measure(self.HEADER)
        x1, y0, y1 = self.W - 14, 1, self.LINE_H - 1
        w = 9 + dot * 2 + 6 + tw + 10
        x0 = x1 - w
        self._round_pill(c, x0, y0, x1, y1, "#14171c", "#3a404a")
        dx = x0 + 9 + dot
        c.create_oval(dx - dot, cy - dot, dx + dot, cy + dot, fill=self.HDR_DOT, outline="#000000")
        c.create_text(dx + dot + 6, cy, text=self.HEADER, font=(FONT, 9), fill="#e8eaed", anchor="w")

    def _color_for(self, key, why):
        try:
            num = int(str(key))
        except (TypeError, ValueError):
            return _feed_color(why)
        return self.PALETTE[(num - 1) % len(self.PALETTE)]


class StatusBadge(tk.Toplevel):
    """Small see-through status pill over the game (right, above the action list): bot active, random camera
    turns active / paused with a countdown. Clicks pass through, never takes the keyboard."""
    KEY = "#010203"
    H = 20

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.withdraw()
        self.overrideredirect(True)
        self.transient(app)
        self.configure(bg=self.KEY)
        self.attributes("-transparentcolor", self.KEY)
        self.attributes("-alpha", 0.72)
        self.canvas = tk.Canvas(self, width=10, height=self.H, bg=self.KEY, highlightthickness=0, bd=0)
        self.canvas.pack()
        self.font = (FONT, 9)
        self._parts = None
        self._pos = None

    def set_parts(self, parts):
        if parts == self._parts:
            return
        self._parts = parts
        c = self.canvas
        c.delete("all")
        x, items = 8, []
        for i, (icon, text, color) in enumerate(parts):
            if i:
                items.append(c.create_text(x, self.H // 2, text="·", font=self.font, fill="#9aa0a6", anchor="w"))
                x = c.bbox(items[-1])[2] + 5
            items.append(c.create_text(x, self.H // 2, text=icon, font=self.font, fill=color, anchor="w"))
            x = c.bbox(items[-1])[2] + 3
            items.append(c.create_text(x, self.H // 2, text=text, font=self.font, fill="#e8eaed", anchor="w"))
            x = c.bbox(items[-1])[2] + 6
        w = x + 2
        r = self.H // 2 - 1
        bg = c.create_polygon(r, 0, w - r, 0, w, 0, w, r, w, self.H - 1 - r, w, self.H - 1, w - r, self.H - 1,
                              r, self.H - 1, 0, self.H - 1, 0, self.H - 1 - r, 0, r, 0, 0,
                              smooth=True, fill="#14171c", outline="#3a404a")
        c.tag_lower(bg)
        c.configure(width=w + 1)

    def place_at(self, x, y):
        if self._pos != (x, y):
            self.geometry(f"+{x}+{y}")
            self._pos = (x, y)
        if self.state() == "withdrawn":
            self.deiconify()
            self.lift()                         # Tk only really shows a borderless window on lift
        ActionFeed._style(self)                 # clicks go through, no activation, no taskbar button
        _stack_on_owner(self, self.app)

    def hide(self):
        if self.state() != "withdrawn":
            self.withdraw()
        self._pos = None


def accounts_in_use_elsewhere():
    """{username: window number} of the accounts open in the other running windows."""
    return {u: n for u, n in instance.accounts_in_use().items() if n != instance.SLOT}


class MapOverlay(tk.Toplevel):
    """See-through overlay over the open world map: the hunting home point (a filled dot) and its radius (a ring).
    Built like the action feed -- a borderless, click-through window whose background colour is transparent, so
    only the ring and dot show and the bot's screenshots never contain it. The window covers just the map canvas,
    so the ring is clipped to the map (it never spills onto the panel beside it)."""
    KEY = "#010203"                             # this colour is see-through (the whole background)

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.withdraw()
        self.overrideredirect(True)
        self.transient(app)
        self.configure(bg=self.KEY)
        self.attributes("-transparentcolor", self.KEY)
        self.attributes("-alpha", 0.22)         # faint translucent red radius area (the centre dot is a separate window)
        self.canvas = tk.Canvas(self, bg=self.KEY, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self._pos = None
        self._size = None
        self._shape = None

    def _style(self):
        """No activation (keyboard stays in the game), no taskbar button, clicks go through to the game."""
        try:
            import ctypes
            hwnd = int(self.wm_frame(), 16)
            u = ctypes.windll.user32
            u.GetWindowLongW.restype = ctypes.c_long
            ex = u.GetWindowLongW(hwnd, -20)
            want = 0x08000000 | 0x00000080 | 0x00000020     # layered | no-activate | transparent (click-through)
            if ex & want != want:
                u.SetWindowLongW(hwnd, -20, ctypes.c_long(ex | want))
        except Exception:
            pass

    def show(self, x, y, w, h, hx, hy, r):
        """Window at screen (x, y), size w x h (the map canvas); draw the home dot at canvas-local (hx, hy) with
        radius ring r. Parts of the ring outside the window are clipped (stay on the map)."""
        w, h, r = max(1, int(round(w))), max(1, int(round(h))), max(3, int(round(r)))
        if self._size != (w, h):
            self.canvas.configure(width=w, height=h)
            self._size = (w, h)
        shape = (int(round(hx)), int(round(hy)), r)
        if shape != self._shape:
            self._shape = shape
            hx, hy = shape[0], shape[1]
            c = self.canvas
            c.delete("all")
            c.create_oval(hx - r, hy - r, hx + r, hy + r, fill="#ff2a2a", outline="")   # translucent red radius area
        if self._pos != (int(x), int(y)):
            self.geometry(f"+{int(round(x))}+{int(round(y))}")
            self._pos = (int(x), int(y))
        if self.state() == "withdrawn":
            self.deiconify()
            self.lift()
        self._style()                           # Tk may put its own style back on show / lift
        _stack_on_owner(self, self.app)

    def hide(self):
        if self.state() != "withdrawn":
            self.withdraw()
        self._pos = None
        self._shape = None


class MapCenter(tk.Toplevel):
    """The home marker drawn over the open world map: a small translucent red dot on the spot.
    A separate window from MapOverlay so it can carry a stronger (denser) alpha than the faint radius area
    -- a single window-wide alpha cannot give the ring and the centre two different opacities. Click-through,
    see-through background, covers the map canvas (so the dot is clipped to the map like the radius)."""
    KEY = "#010203"
    DOT_R = 6                                    # dot radius on screen (px)

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.withdraw()
        self.overrideredirect(True)
        self.transient(app)
        self.configure(bg=self.KEY)
        self.attributes("-transparentcolor", self.KEY)
        self.attributes("-alpha", 0.6)           # denser red than the radius area (0.22), so the centre stands out
        self.canvas = tk.Canvas(self, bg=self.KEY, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self._pos = self._size = self._at = None

    def _style(self):
        try:
            import ctypes
            hwnd = int(self.wm_frame(), 16)
            u = ctypes.windll.user32
            u.GetWindowLongW.restype = ctypes.c_long
            ex = u.GetWindowLongW(hwnd, -20)
            want = 0x08000000 | 0x00000080 | 0x00000020     # layered | no-activate | click-through
            if ex & want != want:
                u.SetWindowLongW(hwnd, -20, ctypes.c_long(ex | want))
        except Exception:
            pass

    def show(self, x, y, w, h, hx, hy):
        """Window over the map canvas at screen (x, y) size w x h; draw the red dot centred at canvas-local
        (hx, hy). Clipped to the canvas like the radius, so it never spills onto the panel beside the map."""
        w, h = max(1, int(round(w))), max(1, int(round(h)))
        if self._size != (w, h):
            self.canvas.configure(width=w, height=h)
            self._size = (w, h)
        at = (int(round(hx)), int(round(hy)))
        if at != self._at:
            self._at = at
            r = self.DOT_R
            c = self.canvas
            c.delete("all")
            c.create_oval(at[0] - r, at[1] - r, at[0] + r, at[1] + r, fill="#ff2a2a", outline="")   # dense red dot
        if self._pos != (int(x), int(y)):
            self.geometry(f"+{int(round(x))}+{int(round(y))}")
            self._pos = (int(x), int(y))
        if self.state() == "withdrawn":
            self.deiconify()
        self.lift()
        self._style()
        _stack_on_owner(self, self.app)

    def hide(self):
        if self.state() != "withdrawn":
            self.withdraw()
        self._pos = self._at = None


class MapRadar(tk.Toplevel):
    """Animated radar sweep drawn on the player pin while the open-map scale is still being learned -- i.e. before
    the real radius ring can be placed (Opsi C). A see-through, click-through window over the map canvas like
    MapOverlay. _update_map_overlay calls show() ~7x/s; each call advances the sweep one step."""
    KEY = "#010203"                              # see-through background
    COLOR = "#39ff6a"                            # radar green
    STEP = 20                                    # degrees the sweep turns per frame (~full turn every ~2.5 s)

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.withdraw()
        self.overrideredirect(True)
        self.transient(app)
        self.configure(bg=self.KEY)
        self.attributes("-transparentcolor", self.KEY)
        self.attributes("-alpha", 0.5)
        self.canvas = tk.Canvas(self, bg=self.KEY, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self._pos = self._size = None
        self._ang = 0

    def _style(self):
        try:
            import ctypes
            hwnd = int(self.wm_frame(), 16)
            u = ctypes.windll.user32
            u.GetWindowLongW.restype = ctypes.c_long
            ex = u.GetWindowLongW(hwnd, -20)
            want = 0x08000000 | 0x00000080 | 0x00000020     # layered | no-activate | click-through
            if ex & want != want:
                u.SetWindowLongW(hwnd, -20, ctypes.c_long(ex | want))
        except Exception:
            pass

    def show(self, x, y, w, h, cx, cy):
        """Window over the map canvas at screen (x, y), size w x h; draw an animated radar sweep centred on the
        player pin at canvas-local (cx, cy). Redraws (and advances the sweep) every call; clipped to the canvas."""
        w, h = max(1, int(round(w))), max(1, int(round(h)))
        if self._size != (w, h):
            self.canvas.configure(width=w, height=h)
            self._size = (w, h)
        cx, cy = int(round(cx)), int(round(cy))
        R = max(22, min(72, min(w, h) // 2 - 4))
        self._ang = (self._ang - self.STEP) % 360               # turn clockwise
        c = self.canvas
        c.delete("all")
        for rr in (R // 3, 2 * R // 3, R):                      # concentric range rings
            c.create_oval(cx - rr, cy - rr, cx + rr, cy + rr, outline=self.COLOR, width=1)
        c.create_line(cx - R, cy, cx + R, cy, fill=self.COLOR, width=1)     # cross-hair
        c.create_line(cx, cy - R, cx, cy + R, fill=self.COLOR, width=1)
        c.create_arc(cx - R, cy - R, cx + R, cy + R, start=self._ang, extent=42,
                     style="pieslice", fill=self.COLOR, outline="")          # sweeping wedge
        rad = math.radians(self._ang + 42)
        c.create_line(cx, cy, cx + R * math.cos(rad), cy - R * math.sin(rad),
                      fill="#d7ffe0", width=2)                                # bright leading edge
        c.create_oval(cx - 3, cy - 3, cx + 3, cy + 3, fill=self.COLOR, outline="")   # centre blip
        if self._pos != (int(x), int(y)):
            self.geometry(f"+{int(round(x))}+{int(round(y))}")
            self._pos = (int(x), int(y))
        if self.state() == "withdrawn":
            self.deiconify()
        self.lift()
        self._style()
        _stack_on_owner(self, self.app)

    def hide(self):
        if self.state() != "withdrawn":
            self.withdraw()
        self._pos = None


class AnnotateOverlay(tk.Toplevel):
    """See-through, click-through overlay over the embedded game (combined mode) that draws what the bot
    "sees": the calibrated HP/MP bars, the monster HP bar (lit when a target is locked) and the character
    position. Toggled by 'Tandai area di preview'. Same window technique as MapOverlay (transparent key
    colour, no activation, clicks pass through, not in the bot's screenshots)."""
    KEY = "#010203"

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.withdraw()
        self.overrideredirect(True)
        self.transient(app)
        self.configure(bg=self.KEY)
        self.attributes("-transparentcolor", self.KEY)
        self.attributes("-alpha", 0.9)
        self.canvas = tk.Canvas(self, bg=self.KEY, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self._pos = self._size = self._spec = None

    def _style(self):
        try:
            import ctypes
            hwnd = int(self.wm_frame(), 16)
            u = ctypes.windll.user32
            u.GetWindowLongW.restype = ctypes.c_long
            ex = u.GetWindowLongW(hwnd, -20)
            want = 0x08000000 | 0x00000080 | 0x00000020     # layered | no-activate | click-through
            if ex & want != want:
                u.SetWindowLongW(hwnd, -20, ctypes.c_long(ex | want))
        except Exception:
            pass

    def show(self, x, y, w, h, spec):
        w, h = max(1, int(round(w))), max(1, int(round(h)))
        if self._size != (w, h):
            self.canvas.configure(width=w, height=h)
            self._size = (w, h)
        if spec != self._spec:
            self._spec = spec
            c = self.canvas
            c.delete("all")
            for item in spec:
                if item[0] == "rect":
                    _, rx, ry, rw, rh, color, label = item
                    rx, ry, rw, rh = int(rx), int(ry), int(rw), int(rh)
                    c.create_rectangle(rx, ry, rx + rw, ry + rh, outline=color, width=2)
                    c.create_text(rx + 1, max(1, ry - 9), text=label, anchor="w", fill=color,
                                  font=(FONT, 8, "bold"))
                elif item[0] == "cross":
                    _, cx, cy = item
                    cx, cy = int(cx), int(cy)
                    s = 9
                    c.create_line(cx - s, cy, cx + s, cy, fill="#ffe100", width=2)
                    c.create_line(cx, cy - s, cx, cy + s, fill="#ffe100", width=2)
        if self._pos != (int(x), int(y)):
            self.geometry(f"+{int(round(x))}+{int(round(y))}")
            self._pos = (int(x), int(y))
        if self.state() == "withdrawn":
            self.deiconify()
            self.lift()
        self._style()
        _stack_on_owner(self, self.app)

    def hide(self):
        if self.state() != "withdrawn":
            self.withdraw()
        self._pos = self._spec = None


class InspectorOverlay(tk.Toplevel):
    """Overlay inspektur yang MENUTUPI layar game. Terdiri dari 3 jendela:
      1. kanvas besar semi-transparan (kotak + salib) -> game di bawah tetap terlihat;
      2. TOOLBAR opak terpisah (tombol asli, tidak transparan) di kiri-atas;
      3. TOOLTIP opak terpisah -> keterangan terbaca jelas (tidak ikut transparan).
    Tampilan DIPISAH per KELOMPOK (Vitals / Skill & Buff / Peta / Berburu) supaya tidak tumpang tindih; pilih
    kelompok lewat tombol di toolbar. Toggle '✎ Kalibrasi' membuat kotak editable di kelompok itu bisa digeser
    (seret = pindah, pojok kanan-bawah = ubah ukuran, tahan Shift = persegi), lalu Simpan. Tanpa toggle: hover
    kotak -> keterangan data yang diambil bot.
    Kotak dalam koordinat LAYAR game; skala + origin dipakai untuk konversi balik ke piksel frame."""
    BG = "#0b1020"

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.active = False
        self.withdraw()
        self.overrideredirect(True)
        self.transient(app)
        self.configure(bg=self.BG)
        self.attributes("-alpha", 0.45)         # semi-transparan: game tetap terlihat, mouse tetap ditangkap
        self.attributes("-topmost", True)
        self.canvas = tk.Canvas(self, bg=self.BG, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        import tkinter.font as tkfont
        self._f = tkfont.Font(family=FONT, size=9)
        self.group = "vitals"       # kelompok yang sedang tampil (Vitals / Skill & Buff / Peta / Berburu)
        self.edit = False           # mode kalibrasi (kotak editable di grup ini bisa digeser)
        self.boxes = []
        self.scale = (1.0, 1.0)
        self._geo = (0, 0, 0, 0)
        self._hover = None
        self._drag = None
        self._tip_job = None
        # ---- TOOLBAR opak (jendela sendiri, alpha penuh -> tombol tidak transparan) ----
        self.bar = tk.Toplevel(app)
        self.bar.withdraw()
        self.bar.overrideredirect(True)
        self.bar.configure(bg="#11182b", highlightthickness=1, highlightbackground="#3a4a63")
        self.bar.attributes("-topmost", True)
        self._build_bar()
        # ---- TOOLTIP opak (jendela sendiri) ----
        self.tip = tk.Toplevel(app)
        self.tip.withdraw()
        self.tip.overrideredirect(True)
        self.tip.attributes("-topmost", True)
        self.tip.configure(bg="#0a0f1c", highlightthickness=2, highlightbackground="#5a6673")
        self.tip_title = tk.Label(self.tip, font=(FONT, 10, "bold"), bg="#0a0f1c", fg="#e8eaed",
                                  justify="left", anchor="w")
        self.tip_body = tk.Label(self.tip, font=(FONT, 9), bg="#0a0f1c", fg="#cdd6e0",
                                 justify="left", anchor="w")
        self.tip_title.pack(anchor="w", padx=10, pady=(7, 0))
        self.tip_body.pack(anchor="w", padx=10, pady=(1, 8))
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", lambda e: self._hide_tip())
        self.canvas.bind("<Button-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        for wdg in (self, self.bar):
            wdg.bind("<Escape>", lambda e: self.close())

    def _build_bar(self):
        b = self.bar
        # pegangan geser (biar toolbar bisa dipindah kalau menutupi area yang dipindai bot)
        self.grip = tk.Label(b, text="⠿", font=(FONT, 12, "bold"), bg="#11182b", fg="#6b7a90", cursor="fleur")
        self.grip.pack(side="left", padx=(8, 2), pady=5)

        def mk(text, cmd, color, pad=10):
            btn = tk.Button(b, text=text, command=cmd, font=(FONT, 9, "bold"), bg=color, fg="#e8eaed",
                            activebackground="#2d6cdf", activeforeground="#ffffff", relief="flat", bd=0,
                            padx=pad, pady=5, cursor="hand2")
            btn.pack(side="left", padx=3, pady=5)
            return btn

        # tombol pilih KELOMPOK (biar tampilan tidak tumpang tindih): Vitals / Skill & Buff / Peta / Berburu
        self.grp_btns = {}
        for key, label in self.app.INSPECT_GROUPS:
            self.grp_btns[key] = mk(label, lambda k=key: self._set_group(k), "#1b2740", pad=8)
        tk.Frame(b, width=2, bg="#3a4a63").pack(side="left", fill="y", padx=6, pady=4)
        self.btn_cal = mk("✎  Kalibrasi", self._toggle_edit, "#1b2740")
        self.btn_save = mk("💾  Simpan", self._save, "#1c8f4e")
        mk("✕  Tutup", self.close, "#5a2130")
        self.lbl_hint = tk.Label(b, text="", font=(FONT, 9), bg="#11182b", fg="#9fb4c7", cursor="fleur")
        self.lbl_hint.pack(side="left", padx=(8, 12))
        self._bar_drag = None
        for wdg in (b, self.grip, self.lbl_hint):
            wdg.bind("<Button-1>", self._bar_press)
            wdg.bind("<B1-Motion>", self._bar_move)
            wdg.bind("<ButtonRelease-1>", self._bar_release)

    def _bar_press(self, e):
        self._bar_drag = (e.x_root, e.y_root, self.bar.winfo_rootx(), self.bar.winfo_rooty())

    def _bar_move(self, e):
        if not self._bar_drag:
            return
        px, py, ox, oy = self._bar_drag
        self.bar.geometry(f"+{ox + (e.x_root - px)}+{oy + (e.y_root - py)}")

    def _bar_release(self, e):
        self._bar_drag = None

    # ---------- buka / tutup ----------
    def open(self, gx, gy, gw, gh, boxes, scale):
        self.boxes, self.scale, self._hover = boxes, scale, None
        self.group, self.edit = "vitals", False
        self._geo = (int(gx), int(gy), int(gw), int(gh))
        self.active = True
        self.canvas.configure(width=gw, height=gh)
        self.geometry(f"{int(gw)}x{int(gh)}+{int(gx)}+{int(gy)}")
        if self.state() == "withdrawn":
            self.deiconify()
        self._place_bar()
        if self.bar.state() == "withdrawn":
            self.bar.deiconify()
        self._update_bar()
        self._draw()
        for wdg in (self, self.bar):
            wdg.lift()
            wdg.attributes("-topmost", True)
        try:
            self.bar.focus_force()
        except Exception:
            pass

    def _place_bar(self):
        gx, gy, gw, gh = self._geo
        self.bar.update_idletasks()
        bh = self.bar.winfo_reqheight() or 40
        self.bar.geometry(f"+{gx + 12}+{gy + gh - bh - 14}")   # bawah-kiri (hindari area pindai di atas); bisa digeser

    def close(self):
        self.active = False
        self._hide_tip()
        for wdg in (self, self.bar):
            if wdg.state() != "withdrawn":
                wdg.withdraw()

    def _set_group(self, g):
        self.group = g
        self._hover = None
        self._hide_tip()
        self._update_bar()
        self._draw()

    def _toggle_edit(self):
        self.edit = not self.edit
        self._hover = None
        self._hide_tip()
        self._update_bar()
        self._draw()

    def _update_bar(self):
        act, idle = "#2d6cdf", "#1b2740"
        for key, btn in self.grp_btns.items():
            btn.configure(bg=act if key == self.group else idle)
        self.btn_cal.configure(bg="#1c8f4e" if self.edit else idle)
        n_edit = sum(1 for b in self.boxes if b.get("group") == self.group and b.get("editable"))
        if self.edit:
            self.btn_save.configure(state="normal")
            self.lbl_hint.configure(
                text=("Seret = pindah · pojok = ubah ukuran (tahan Shift = persegi) · Simpan"
                      if n_edit else "Tidak ada kotak yang bisa dikalibrasi di kelompok ini"),
                fg="#9fb4c7")
        else:
            self.btn_save.configure(state="disabled")
            self.lbl_hint.configure(text="Hover kotak untuk lihat data bot   |   ✎ Kalibrasi untuk geser · ⠿ pindah bar",
                                    fg="#9fb4c7")
        self.bar.lift()

    def _save(self):
        ok = bool(getattr(self.app, "_save_inspector", lambda _b: False)(self.boxes))
        self.lbl_hint.configure(text="Tersimpan ✓ (dipakai semua window saat start)" if ok else "Gagal menyimpan",
                                fg="#5ee39a" if ok else "#ff7a7a")
        self.after(1800, lambda: self._update_bar() if self.active else None)

    # ---------- gambar ----------
    def _visible(self, b):
        """Hanya tampilkan kotak milik kelompok yang sedang dipilih (biar tidak tumpang tindih)."""
        return b.get("group") == self.group

    def _draw(self):
        c = self.canvas
        c.delete("all")
        for b in self.boxes:
            if self._visible(b):
                self._draw_box(b, b is self._hover and not self.edit)

    def _draw_box(self, b, hot):
        c = self.canvas
        col = b["color"]
        if b["shape"] == "cross":
            cx, cy, s = int(b["x"]), int(b["y"]), 11
            c.create_line(cx - s, cy, cx + s, cy, fill=col, width=2)
            c.create_line(cx, cy - s, cx, cy + s, fill=col, width=2)
            c.create_text(cx + 13, cy, text=b["label"], anchor="w", fill=col, font=(FONT, 8, "bold"))
            if self.edit and b.get("editable"):
                c.create_oval(cx - 4, cy - 4, cx + 4, cy + 4, outline=col, width=2)
            return
        x, y, w, h = int(b["x"]), int(b["y"]), int(b["w"]), int(b["h"])
        dash = () if (b.get("editable") or not self.edit) else (3, 3)
        c.create_rectangle(x, y, x + w, y + h, outline=col, width=3 if hot else 2, dash=dash)
        c.create_text(x + 3, max(6, y - 8), text=b["label"], anchor="w", fill=col, font=(FONT, 8, "bold"))
        if self.edit and b.get("editable"):
            c.create_rectangle(x + w - 7, y + h - 7, x + w + 7, y + h + 7, fill=col, outline="#000000")

    # ---------- tooltip opak ----------
    def _show_tip(self, b):
        lines = b["desc"].split("\n")
        self.tip_title.configure(text=lines[0], fg=b["color"])
        self.tip_body.configure(text="\n".join(lines[1:]) or " ")
        self.tip.configure(highlightbackground=b["color"])
        self.tip.update_idletasks()
        gx, gy, gw, gh = self._geo
        tw, th = self.tip.winfo_reqwidth(), self.tip.winfo_reqheight()
        if b["shape"] == "cross":
            bx, by = b["x"] + 16, b["y"] + 16
        else:
            bx, by = b["x"], b["y"] + b.get("h", 0) + 10
        tx = min(max(gx + 6, gx + int(bx)), gx + gw - tw - 6)
        ty = min(max(gy + 6, gy + int(by)), gy + gh - th - 6)
        self.tip.geometry(f"+{int(tx)}+{int(ty)}")
        if self.tip.state() == "withdrawn":
            self.tip.deiconify()
        self.tip.lift()

    def _hide_tip(self):
        if self.tip.state() != "withdrawn":
            self.tip.withdraw()

    # ---------- hit testing ----------
    def _box_at(self, x, y, editable_only=False):
        for b in reversed(self.boxes):
            if not self._visible(b) or (editable_only and not b.get("editable")):
                continue
            if b["shape"] == "cross":
                if abs(x - b["x"]) <= 11 and abs(y - b["y"]) <= 11:
                    return b
            elif b["x"] <= x <= b["x"] + b["w"] and b["y"] <= y <= b["y"] + b["h"]:
                return b
        return None

    def _handle_at(self, x, y):
        for b in reversed(self.boxes):
            if not b.get("editable") or b["shape"] == "cross" or not self._visible(b):
                continue
            if abs(x - (b["x"] + b["w"])) <= 9 and abs(y - (b["y"] + b["h"])) <= 9:
                return b
        return None

    # ---------- mouse ----------
    def _on_motion(self, e):
        if self._drag or self.edit:
            return
        b = self._box_at(e.x, e.y)
        if b is not self._hover:
            self._hover = b
            self._draw()
            if b:
                self._show_tip(b)
            else:
                self._hide_tip()

    def _on_press(self, e):
        if not self.edit:
            return
        hb = self._handle_at(e.x, e.y)
        if hb:
            self._drag = (hb, "resize", 0, 0)
            return
        b = self._box_at(e.x, e.y, editable_only=True)
        if b:
            self._drag = (b, "point" if b["shape"] == "cross" else "move", e.x - b["x"], e.y - b["y"])

    def _on_drag(self, e):
        if not self._drag:
            return
        b, kind, dx, dy = self._drag
        if kind in ("move", "point"):
            b["x"], b["y"] = e.x - dx, e.y - dy
        elif kind == "resize":
            w, h = max(6, e.x - b["x"]), max(6, e.y - b["y"])
            if e.state & 0x0001:            # Shift ditahan -> kunci jadi persegi sempurna (w = h)
                w = h = max(w, h)
            b["w"], b["h"] = w, h
        self._draw()

    def _on_release(self, e):
        self._drag = None


class StartupPicker(ctk.CTkToplevel):
    """Shown when the app is opened by hand (double-click / shortcut): which saved profile/account this window
    opens with. One button per account (the one this window would use by default is highlighted), or open with
    manual login. Closing it without choosing cancels the launch."""

    _SERVERS = ["1 SG", "2 ID", "3 TH"]

    def __init__(self, app, default):
        super().__init__(app)
        self.result = None
        self.override = None                 # server / character / channel chosen for the picked account (or None)
        self.done = False
        self._sel = {}                       # username -> (server, character, channel) option menus
        self.title("Luna Hunting Bot — pilih profil")
        self.configure(fg_color=BG)
        self.resizable(False, False)
        accs = accounts.load()["accounts"]
        busy = accounts_in_use_elsewhere()
        default_name = default["username"] if default else ""

        bar = ctk.CTkFrame(self, fg_color=TITLE, corner_radius=8, border_width=2, border_color=BORDER)
        bar.pack(fill="x", padx=14, pady=(14, 8))
        ctk.CTkLabel(bar, text="Buka window pakai profil mana?", font=F(15, "bold")).pack(padx=14, pady=10)
        body = ctk.CTkFrame(self, corner_radius=10, border_width=1)
        body.pack(fill="x", padx=14)
        opt = dict(height=32, font=F(12, "bold"), dynamic_resizing=False)
        has_acc = has_ok = False
        for i, a in enumerate(accs, start=1):
            if not a["username"]:
                continue
            has_acc = True
            where = busy.get(a["username"])
            if where:
                text, ok = f"{i}.  {a['username']}   —   sudah dibuka di #{where}", False
            elif not a["password"]:
                text, ok = f"{i}.  {a['username']}   —   password belum diisi", False
            else:
                text, ok = f"{i}.  {a['username']}", True
            row = ctk.CTkFrame(body, fg_color="transparent")
            row.pack(fill="x", padx=10, pady=(8, 0))
            if ok:
                has_ok = True
                # pick character / channel / server for THIS window (Pengaturan > Akun stays as it is)
                sv = ctk.CTkOptionMenu(row, width=72, values=self._SERVERS, **opt)
                sv.set(self._SERVERS[a["server"] - 1])
                ch = ctk.CTkOptionMenu(row, width=86, values=[f"Kar. {k}" for k in range(1, 6)], **opt)
                ch.set(f"Kar. {a['character']}")
                cn = ctk.CTkOptionMenu(row, width=76, values=[f"Ch. {k}" for k in range(1, 4)], **opt)
                cn.set(f"Ch. {a['channel']}")
                for wdg in (cn, ch, sv):
                    wdg.pack(side="right", padx=(6, 0))
                self._sel[a["username"]] = (sv, ch, cn)
                hi = a["username"] == default_name
                ctk.CTkButton(row, text=("➤  " if hi else "     ") + text, anchor="w", height=40, corner_radius=8,
                              font=F(13, "bold"), fg_color=ACCENT if hi else SURFACE2,
                              hover_color=ACCENT_HOVER if hi else BORDER,
                              command=lambda a=a: self._choose(a)).pack(side="left", fill="x", expand=True)
            else:
                ctk.CTkButton(row, text="     " + text, anchor="w", height=40, corner_radius=8, font=F(13, "bold"),
                              fg_color=DISABLED, state="disabled").pack(fill="x", expand=True)
        if not has_acc:
            ctk.CTkLabel(body, text="Belum ada akun terdaftar (Pengaturan → Akun).", font=F(12),
                         text_color=MUTED).pack(padx=10, pady=(10, 0))
        elif has_ok:
            ctk.CTkLabel(body, text="Karakter / channel / server di sini hanya untuk window ini "
                                    "(data di Pengaturan → Akun tidak berubah).", font=F(11), text_color=MUTED,
                         wraplength=560, justify="left").pack(anchor="w", padx=12, pady=(8, 0))
        ctk.CTkButton(body, text="Login manual (tanpa akun)", height=38, corner_radius=8, font=F(13, "bold"),
                      fg_color=SURFACE2, hover_color=BORDER, border_width=1, border_color=BORDER,
                      command=lambda: self._choose(None)).pack(fill="x", padx=10, pady=10)
        ctk.CTkButton(self, text="Batal", width=100, height=32, corner_radius=8, fg_color="transparent",
                      hover_color=SURFACE2, border_width=1, border_color=BORDER, command=self.destroy).pack(
            pady=(8, 14))
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.bind("<Escape>", lambda _: self.destroy())
        self.update_idletasks()
        w = max(600, self.winfo_reqwidth())
        h = self.winfo_reqheight()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(0, (sh - h) // 3)}")
        self.after(50, lambda: (self.lift(), self.focus_force(), self.grab_set()))

    def _choose(self, account):
        self.result = account
        if account:
            sel = self._sel.get(account["username"])
            if sel:
                sv, ch, cn = sel
                self.override = {"server": self._SERVERS.index(sv.get()) + 1,
                                 "character": int(ch.get().split()[-1]), "channel": int(cn.get().split()[-1])}
        self.done = True
        self.destroy()


class AccountPicker(ctk.CTkToplevel):
    """"Buka Game Lagi": which account the new window logs in with."""
    _SERVERS = ["1 SG", "2 ID", "3 TH"]

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("Buka Game Lagi")
        self.configure(fg_color=BG)
        self.resizable(False, False)
        self.transient(app)
        accs = accounts.load()["accounts"]
        busy = instance.accounts_in_use()                  # this window's account too

        bar = ctk.CTkFrame(self, fg_color=TITLE, corner_radius=8, border_width=2, border_color=BORDER)
        bar.pack(fill="x", padx=14, pady=(14, 8))
        ctk.CTkLabel(bar, text="Buka game di jendela baru — pakai akun mana?", font=F(14, "bold")).pack(
            padx=14, pady=10)
        body = ctk.CTkFrame(self, corner_radius=10, border_width=1)
        body.pack(fill="x", padx=14)
        free = 0
        self._picks = []                                   # (account number, checkbox var, server, char, channel)
        opt = dict(height=32, font=F(12, "bold"), dynamic_resizing=False)
        for i, a in enumerate(accs, start=1):
            if not a["username"]:
                continue
            where = busy.get(a["username"])
            if where:
                text = f"{i}.  {a['username']}   —   sudah dibuka di jendela #{where}"
            elif not a["password"]:
                text = f"{i}.  {a['username']}   —   password belum diisi"
            else:
                text = f"{i}.  {a['username']}"
            ok = not where and bool(a["password"])
            free += ok
            row = ctk.CTkFrame(body, fg_color="transparent")
            row.pack(fill="x", padx=10, pady=(8, 0))
            if ok:      # login choices for this new window only (Pengaturan > Akun stays as it is)
                sv = ctk.CTkOptionMenu(row, width=78, values=self._SERVERS, **opt)
                sv.set(self._SERVERS[a["server"] - 1])
                ch = ctk.CTkOptionMenu(row, width=92, values=[f"Kar. {k}" for k in range(1, 6)], **opt)
                ch.set(f"Kar. {a['character']}")
                cn = ctk.CTkOptionMenu(row, width=82, values=[f"Ch. {k}" for k in range(1, 4)], **opt)
                cn.set(f"Ch. {a['channel']}")
                for w in (cn, ch, sv):
                    w.pack(side="right", padx=(6, 0))
                var = tk.BooleanVar(value=False)
                self._picks.append((i, var, sv, ch, cn))
                # tick one or more accounts, then "Buka N game" opens them all (one new window each)
                ctk.CTkCheckBox(row, text=text, variable=var, height=36, font=F(13, "bold"), checkbox_width=22,
                                checkbox_height=22, fg_color=ACCENT, hover_color=ACCENT_HOVER,
                                command=self._count).pack(side="left", fill="x", expand=True, padx=(4, 0))
            else:
                ctk.CTkButton(row, text=text, anchor="w", height=36, corner_radius=8, font=F(13, "bold"),
                              fg_color=DISABLED, state="disabled").pack(side="left", fill="x", expand=True)
        if free:
            tools = ctk.CTkFrame(body, fg_color="transparent")
            tools.pack(fill="x", padx=10, pady=(10, 0))
            self._all = tk.BooleanVar(value=False)
            if free > 1:
                ctk.CTkCheckBox(tools, text="Pilih semua", variable=self._all, font=F(12), checkbox_width=18,
                                checkbox_height=18, command=self._toggle_all).pack(side="left", padx=(4, 0))
            self._btn_go = ctk.CTkButton(tools, text="", height=36, corner_radius=8, font=F(13, "bold"),
                                         fg_color=ACCENT, hover_color=ACCENT_HOVER, command=self._go_many)
            self._btn_go.pack(side="right")
            self._count()
            ctk.CTkLabel(body, text="Server / karakter / channel di sini hanya untuk jendela baru ini "
                                    "(data di Pengaturan → Akun tidak berubah).", font=F(11), text_color=MUTED,
                         wraplength=560, justify="left").pack(anchor="w", padx=12, pady=(6, 0))
        if not accs:
            ctk.CTkLabel(body, text="Belum ada akun terdaftar (Pengaturan → Akun).", font=F(12),
                         text_color=MUTED).pack(padx=10, pady=(10, 0))
        elif not free:
            ctk.CTkLabel(body, text="Semua akun terdaftar sudah dibuka.", font=F(12), text_color=MUTED).pack(
                padx=10, pady=(10, 0))
        ctk.CTkButton(body, text="Buka game tanpa isi akun  (login manual)", height=36, corner_radius=8,
                      font=F(13, "bold"), fg_color=SURFACE2, hover_color=BORDER, border_width=1,
                      border_color=BORDER, command=lambda: self._go(0)).pack(fill="x", padx=10, pady=10)
        ctk.CTkButton(self, text="Batal", width=100, height=32, corner_radius=8, fg_color="transparent",
                      hover_color=SURFACE2, border_width=1, border_color=BORDER, command=self.destroy).pack(
            pady=(8, 14))
        self.bind("<Escape>", lambda _: self.destroy())
        self.update_idletasks()
        w = max(620, self.winfo_reqwidth())
        x = app.winfo_rootx() + 40
        y = app.winfo_rooty() + 120
        self.geometry(f"{w}x{self.winfo_reqheight()}+{x}+{y}")
        self.after(50, lambda: (self.lift(), self.focus_force(), self.grab_set()))

    def _go(self, n, login=None):
        self.destroy()
        self.app.launch_window(n, login)

    def _chosen(self):
        return [(n, (self._SERVERS.index(sv.get()) + 1, int(ch.get().split()[-1]), int(cn.get().split()[-1])))
                for n, var, sv, ch, cn in self._picks if var.get()]

    def _count(self):
        k = len(self._chosen())
        self._all.set(k == len(self._picks))
        self._btn_go.configure(text=f"▶  Buka {k} game" if k else "Centang akun yang mau dibuka",
                               state="normal" if k else "disabled")

    def _toggle_all(self):
        for _, var, *_ in self._picks:
            var.set(self._all.get())
        self._count()

    def _go_many(self):
        """Open every ticked account, each in its own new window, a few seconds apart (each new window takes
        its number and copies a Chrome profile on start: one after the other, not all at the same moment)."""
        chosen = self._chosen()
        self.destroy()
        for k, (n, login) in enumerate(chosen):
            self.app.after(k * 4000, lambda n=n, login=login: self.app.launch_window(n, login))
        if len(chosen) > 1:
            logging.getLogger("lunabot").info("Membuka %d game sekaligus (jeda 4 detik per jendela)...", len(chosen))


class BigPreview(ctk.CTkToplevel):
    """Large live view of the game. F11 / double-click = full screen, Esc = leave full screen / close."""

    def __init__(self, app):
        super().__init__(app)
        self.app, self._shown, self._full = app, None, False
        self.title("Luna Hunting Bot - Preview")
        self.configure(fg_color="#000000")
        self.geometry("1280x760")
        self.minsize(480, 300)
        ico = config.BUNDLE / "icon.ico"
        if ico.exists():
            self.after(250, lambda: self.iconbitmap(str(ico)))
        self.view = tk.Label(self, bg="#000000", fg=MUTED, text="Preview game belum ada", font=(FONT, 13))
        self.view.pack(fill="both", expand=True)
        bar = ctk.CTkFrame(self, fg_color=SURFACE, corner_radius=0, height=36)
        bar.pack(fill="x", side="bottom")
        self.info = ctk.CTkLabel(bar, text="", font=F(12), text_color=MUTED)
        self.info.pack(side="left", padx=12)
        self.btn_full = ctk.CTkButton(bar, text="⛶  Layar penuh (F11)", width=170, height=28, font=F(12, "bold"),
                                      fg_color=ACCENT, hover_color=ACCENT_HOVER, command=self.toggle_full)
        self.btn_full.pack(side="right", padx=8, pady=4)
        self.bar = bar
        self.bind("<F11>", lambda _: self.toggle_full())
        self.bind("<Escape>", lambda _: self.toggle_full() if self._full else self.destroy())
        self.view.bind("<Double-Button-1>", lambda _: self.toggle_full())
        self.after(50, self.focus_force)
        self.tick()

    def toggle_full(self):
        self._full = not self._full
        self.attributes("-fullscreen", self._full)
        if self._full:
            self.bar.pack_forget()
        else:
            self.bar.pack(fill="x", side="bottom")
        self._shown = None                                  # redraw at the new size

    def tick(self):
        if not self.winfo_exists():
            return
        w = self.app.worker
        annotate = (self.app._annotate_on() and w.bot is not None and w.bot.last_frame is not None)
        src = w.bot.last_frame if annotate else w.preview
        vw, vh = self.view.winfo_width(), self.view.winfo_height()
        if src is not None and vw > 10 and vh > 10 and (src is not self._shown or (vw, vh) != self._size
                                                        or annotate != getattr(self, "_anno", None)):
            self._shown, self._size, self._anno = src, (vw, vh), annotate
            frame = self.app._annotated(src, w.bot, w) if annotate else src
            h, wd = frame.shape[:2]
            scale = min(vw / wd, vh / h)
            pw, ph = max(1, int(wd * scale)), max(1, int(h * scale))
            interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
            img = Image.fromarray(cv2.cvtColor(cv2.resize(frame, (pw, ph), interpolation=interp), cv2.COLOR_BGR2RGB))
            self._img = ImageTk.PhotoImage(img)
            self.view.configure(image=self._img, text="")
        self.info.configure(text=f"{w.status}   ·   Esc = tutup   ·   F11 / double-click = layar penuh")
        self.after(60, self.tick)

    _size = (0, 0)


class ChartCanvas(tk.Canvas):
    """A small line chart of the session: EXP % (gold, left axis) and kills (blue, right axis) over time.
    Plain tkinter drawing (no extra libraries). Reads the palette globals at draw time, so it follows the
    chosen theme. Redraws on resize from the samples it was last given."""

    def __init__(self, parent, height=150):
        super().__init__(parent, height=height, highlightthickness=0, bd=0, bg=SURFACE)
        self._samples = []
        self._h = height
        self.bind("<Configure>", lambda _e: self._redraw())

    def draw(self, samples):
        self._samples = list(samples or [])
        self._redraw()

    def _redraw(self):
        c = self
        c.configure(bg=SURFACE)
        c.delete("all")
        w = c.winfo_width() or 400
        h = self._h
        pad_l, pad_r, pad_t, pad_b = 34, 36, 10, 18
        x0, x1 = pad_l, w - pad_r
        y0, y1 = pad_t, h - pad_b
        if x1 - x0 < 20:
            return
        s = self._samples
        # frame + gridlines
        for gy in range(5):
            yy = y0 + (y1 - y0) * gy / 4
            c.create_line(x0, yy, x1, yy, fill=BORDER)
            c.create_text(x0 - 4, yy, text=f"{100 - gy * 25}", anchor="e", fill=MUTED, font=(FONT, 8))
        if len(s) < 2:
            c.create_text((x0 + x1) / 2, (y0 + y1) / 2, fill=MUTED, font=(FONT, 10),
                          text="Grafik muncul setelah berburu beberapa menit…")
            return
        t0, t1 = s[0][0], s[-1][0]
        span = max(1, t1 - t0)
        kmax = max(1, max(k for _, _, k in s))

        def px(t):
            return x0 + (x1 - x0) * (t - t0) / span

        def py_exp(v):
            return y1 - (y1 - y0) * max(0.0, min(100.0, v)) / 100.0

        def py_k(k):
            return y1 - (y1 - y0) * k / kmax
        # kills line (behind), blue
        kpts = [(px(t), py_k(k)) for t, _, k in s]
        if len(kpts) >= 2:
            c.create_line(*[v for p in kpts for v in p], fill=BLUE, width=1, smooth=True)
        # exp line (front), gold
        epts = [(px(t), py_exp(v)) for t, v, _ in s]
        c.create_line(*[v for p in epts for v in p], fill=GOLD, width=2, smooth=True)
        # axis labels
        mins = int(span / 60)
        c.create_text(x0, y1 + 9, text="0m", anchor="w", fill=MUTED, font=(FONT, 8))
        c.create_text(x1, y1 + 9, text=f"{mins}m", anchor="e", fill=MUTED, font=(FONT, 8))
        c.create_text(x1 + 4, y0, text=f"{kmax}", anchor="w", fill=BLUE, font=(FONT, 8))
        c.create_text(x1 + 4, y1, text="0", anchor="w", fill=BLUE, font=(FONT, 8))
        # legend
        c.create_text(x0 + 4, y0 + 2, text="● EXP %", anchor="nw", fill=GOLD, font=(FONT, 8, "bold"))
        c.create_text(x0 + 60, y0 + 2, text="● Kill", anchor="nw", fill=BLUE, font=(FONT, 8, "bold"))


class DashboardWindow(ctk.CTkToplevel):
    """ "Semua Jendela": a live card per running copy of the app (this one included), read from the shared
    state files. Status, HP/MP, kills, kill/hour and session time at a glance — handy when several accounts
    run at once. Refreshes ~1 s; a window that stopped writing is shown greyed out."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("Luna Hunting Bot — Semua Jendela")
        self.configure(fg_color=BG)
        self.geometry("520x620")
        self.minsize(380, 360)
        ico = config.BUNDLE / "icon.ico"
        if ico.exists():
            self.after(250, lambda: self.iconbitmap(str(ico)))
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=14, pady=(12, 4))
        ctk.CTkLabel(bar, text="🖥  Semua Jendela", font=F(16, "bold"), text_color=GOLD).pack(side="left")
        ctk.CTkButton(bar, text="＋ Game Lagi", width=110, height=30, corner_radius=9, font=F(12, "bold"),
                      fg_color=SURFACE2, hover_color=ACCENT, border_width=1, border_color=BORDER,
                      command=app.open_another).pack(side="right")
        self.body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=10, pady=(4, 12))
        self._cards = {}
        self._slots = None
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.refresh_now()
        self._loop()

    def _loop(self):
        if not self.winfo_exists():
            return
        self.refresh_now()
        self.after(1000, self._loop)

    def refresh_now(self):
        try:
            states = instance.all_states()
        except Exception:
            states = []
        slots = tuple(s.get("slot") for s in states)
        if slots != self._slots:
            self._slots = slots
            self._rebuild(states)
        else:
            for st in states:
                self._fill(self._cards.get(st.get("slot")), st)

    def _rebuild(self, states):
        for c in self.body.winfo_children():
            c.destroy()
        self._cards = {}
        if not states:
            ctk.CTkLabel(self.body, text="Belum ada jendela aktif.", font=F(12), text_color=MUTED).pack(pady=20)
            return
        for st in states:
            self._cards[st.get("slot")] = self._make_card(st)

    def _make_card(self, st):
        mine = st.get("slot") == instance.SLOT
        card = ctk.CTkFrame(self.body, corner_radius=12, border_width=2 if mine else 1,
                            border_color=GOLD if mine else BORDER)
        card.pack(fill="x", pady=5)
        top = ctk.CTkFrame(card, fg_color="transparent")
        top.pack(fill="x", padx=12, pady=(10, 2))
        w = {}
        w["dot"] = ctk.CTkLabel(top, text="●", font=F(14), text_color=MUTED, width=16)
        w["dot"].pack(side="left")
        w["title"] = ctk.CTkLabel(top, text="", font=F(13, "bold"), anchor="w")
        w["title"].pack(side="left", padx=(4, 0))
        w["status"] = ctk.CTkLabel(top, text="", font=F(11, "bold"), text_color=MUTED, anchor="e")
        w["status"].pack(side="right")
        # HP / MP mini bars
        bars = ctk.CTkFrame(card, fg_color="transparent")
        bars.pack(fill="x", padx=12, pady=(2, 2))
        bars.grid_columnconfigure(1, weight=1)
        w["hp"] = self._bar_row(bars, "HP", RED, 0)
        w["mp"] = self._bar_row(bars, "MP", BLUE, 1)
        # stat row
        stat = ctk.CTkFrame(card, fg_color="transparent")
        stat.pack(fill="x", padx=12, pady=(2, 10))
        w["kills"] = self._stat_cell(stat, "KILL", 0)
        w["kph"] = self._stat_cell(stat, "KILL/JAM", 1)
        w["xph"] = self._stat_cell(stat, "EXP/JAM", 2)
        w["time"] = self._stat_cell(stat, "WAKTU", 3)
        for i in range(4):
            stat.grid_columnconfigure(i, weight=1, uniform="dash")
        self._fill(w, st)
        return w

    @staticmethod
    def _bar_row(parent, name, color, idx):
        ctk.CTkLabel(parent, text=name, font=F(10, "bold"), text_color=color, width=24, anchor="w").grid(
            row=idx, column=0, sticky="w", pady=1)
        bar = ctk.CTkProgressBar(parent, progress_color=color, fg_color=SURFACE2, height=7, corner_radius=4)
        bar.set(0)
        bar.grid(row=idx, column=1, sticky="ew", padx=(6, 6), pady=1)
        lbl = ctk.CTkLabel(parent, text="-", font=ctk.CTkFont(family="Consolas", size=10), text_color=MUTED,
                           width=46, anchor="e")
        lbl.grid(row=idx, column=2, sticky="e", pady=1)
        return (bar, lbl)

    @staticmethod
    def _stat_cell(parent, title, col):
        cell = ctk.CTkFrame(parent, fg_color="transparent")
        cell.grid(row=0, column=col, sticky="nsew")
        ctk.CTkLabel(cell, text=title, font=F(8, "bold"), text_color=MUTED, height=12).pack()
        val = ctk.CTkLabel(cell, text="-", font=F(14, "bold"), text_color=GOLD, height=20)
        val.pack()
        return val

    def _fill(self, w, st):
        if not w:
            return
        import time as _t
        stale = (_t.time() - st.get("updated_at", 0)) > 8
        acc = st.get("account") or "tanpa akun"
        char = st.get("char") or ""
        title = f"#{st.get('slot')}  ·  {acc}" + (f"  ·  {char}" if char else "")
        w["title"].configure(text=title, text_color=(DISABLED_TEXT if stale else TEXT))
        status = "tidak merespon" if stale else (st.get("status") or "-")
        w["status"].configure(text=status,
                              text_color=(DISABLED_TEXT if stale else STATUS_COLORS.get(st.get("status"), MUTED)))
        w["dot"].configure(text_color=(DISABLED_TEXT if stale else STATUS_COLORS.get(st.get("status"), MUTED)))
        for key in ("hp", "mp"):
            bar, lbl = w[key]
            v = st.get(key)
            bar.set(v or 0)
            lbl.configure(text="-" if v is None else f"{v * 100:.0f}%", text_color=(DISABLED_TEXT if stale else MUTED))
        kills = st.get("kills")
        el = int(st.get("elapsed") or 0)
        w["kills"].configure(text="-" if kills is None else str(kills))
        w["kph"].configure(text=f"{st['kph']:.1f}" if st.get("kph") else "-")
        w["xph"].configure(text=f"{st['xph']:.2f}%" if st.get("xph") else "-")
        w["time"].configure(text=f"{el // 3600:02d}:{el % 3600 // 60:02d}:{el % 60:02d}")


class WizardWindow(ctk.CTkToplevel):
    """First-run guide: walks the player through Buka Game → Login & masuk map → Kalibrasi → Mulai, with a
    button for each step that triggers the real action and auto-advances once the bot reaches that state. Also
    reachable any time from the ❔ button in the header."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("Luna Hunting Bot — Panduan")
        self.configure(fg_color=BG)
        self.resizable(False, False)
        ico = config.BUNDLE / "icon.ico"
        if ico.exists():
            self.after(250, lambda: self.iconbitmap(str(ico)))
        self.page = 0
        # (title, body, action label or None, action fn, done-check fn(app) or None)
        self._pages = [
            ("Selamat datang 👋",
             "Panduan singkat ini menyiapkan bot dalam 4 langkah. Kamu bisa menutupnya kapan saja dan memakai "
             "tombol-tombol di panel kiri secara langsung. Buka lagi lewat tombol ❔ di pojok kanan atas.",
             None, None, None),
            ("Langkah 1 — Buka Game",
             "Klik tombol di bawah untuk membuka jendela game. Kalau akun sudah diisi di Setelan → Akun, bot "
             "akan login sendiri.",
             "🖥  Buka Game", lambda a: a.open_game(), lambda a: a.worker.bot is not None),
            ("Langkah 2 — Login & masuk ke map",
             "Pastikan karakter sudah masuk ke dalam map (bukan layar login / pilih karakter). Kalau login "
             "manual, lakukan sekarang di jendela game.",
             None, None, lambda a: bool(a.worker.bot and (a.worker.running or a.worker.bot.stats.get("in_game")))),
            ("Langkah 3 — Kalibrasi",
             "Klik Kalibrasi sekali. Bot membaca bar HP/MP dan skill bar otomatis. Bar HP monster dipelajari "
             "nanti saat ketemu monster pertama.",
             "🎯  Kalibrasi", lambda a: a.worker.send("calibrate"),
             lambda a: bool(a.worker.bot and a.worker.bot.calibrated)),
            ("Langkah 4 — Mulai berburu",
             "Semua siap! Klik Mulai. Titik berburu dicatat otomatis di posisi sekarang. Pantau statistik di "
             "tab 📊 Statistik, atau semua jendela lewat tombol 🖥.",
             "▶  Mulai berburu", lambda a: a.start(), lambda a: bool(a.worker.running)),
            ("Selesai 🎉",
             "Bot sedang berburu. Tips: aktifkan 'Tandai area di preview' (Setelan → Tampilan) untuk melihat "
             "apa yang dibaca bot, atur skill/potion/buff di tab masing-masing, dan baca "
             "'📖 Panduan verifikasi di game' di tab 📊 Statistik untuk memastikan bot membaca HUD dengan benar.",
             None, None, None),
        ]
        head = ctk.CTkFrame(self, fg_color=TITLE, corner_radius=10, border_width=1, border_color=BORDER)
        head.pack(fill="x", padx=16, pady=(16, 8))
        self.step_lbl = ctk.CTkLabel(head, text="", font=F(11, "bold"), text_color=ACCENT)
        self.step_lbl.pack(anchor="w", padx=14, pady=(8, 0))
        self.title_lbl = ctk.CTkLabel(head, text="", font=F(17, "bold"), anchor="w")
        self.title_lbl.pack(anchor="w", padx=14, pady=(0, 10))
        self.body_lbl = ctk.CTkLabel(self, text="", font=F(13), wraplength=440, justify="left", text_color=TEXT)
        self.body_lbl.pack(fill="x", padx=20, pady=(0, 8))
        self.action_btn = ctk.CTkButton(self, text="", height=42, corner_radius=10, font=F(14, "bold"),
                                        command=self._do_action)
        self.state_lbl = ctk.CTkLabel(self, text="", font=F(11, "bold"), text_color=MUTED)
        self.state_lbl.pack(padx=20, pady=(0, 4))
        nav = ctk.CTkFrame(self, fg_color="transparent")
        nav.pack(fill="x", padx=16, pady=(4, 10))
        self.dont_show = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(nav, text="Jangan tampilkan lagi", variable=self.dont_show, font=F(11)).pack(side="left")
        self.next_btn = ctk.CTkButton(nav, text="Lanjut ›", width=100, height=32, corner_radius=9,
                                      font=F(12, "bold"), command=self._next)
        self.next_btn.pack(side="right")
        self.prev_btn = ctk.CTkButton(nav, text="‹ Kembali", width=100, height=32, corner_radius=9, font=F(12),
                                      fg_color=SURFACE2, hover_color=BORDER, border_width=1, border_color=BORDER,
                                      command=self._prev)
        self.prev_btn.pack(side="right", padx=(0, 8))
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda _e: self._close())
        self._render()
        self._poll()
        self.update_idletasks()
        x = app.winfo_rootx() + 70
        y = app.winfo_rooty() + 90
        self.geometry(f"480x430+{x}+{y}")
        self.after(60, lambda: (self.lift(), self.focus_force()))

    def _render(self):
        title, body, act, _fn, _done = self._pages[self.page]
        steps = len(self._pages) - 2       # pages 1..N are the real steps (0 = welcome, last = done)
        self.step_lbl.configure(text=f"Langkah {self.page} dari {steps}" if 0 < self.page <= steps else "Panduan")
        self.title_lbl.configure(text=title)
        self.body_lbl.configure(text=body)
        if act:
            self.action_btn.configure(text=act)
            self.action_btn.pack(fill="x", padx=20, pady=(2, 4), before=self.state_lbl)
        else:
            self.action_btn.pack_forget()
        self.prev_btn.configure(state="normal" if self.page > 0 else "disabled")
        last = self.page == len(self._pages) - 1
        self.next_btn.configure(text="Selesai" if last else "Lanjut ›")
        self._update_state()

    def _update_state(self):
        _t, _b, _a, _fn, done = self._pages[self.page]
        if done is None:
            self.state_lbl.configure(text="")
            return
        try:
            ok = bool(done(self.app))
        except Exception:
            ok = False
        self.state_lbl.configure(text=("✔  Selesai — klik Lanjut" if ok else "⏳  Menunggu langkah ini selesai…"),
                                 text_color=(GREEN if ok else MUTED))

    def _poll(self):
        if not self.winfo_exists():
            return
        self._update_state()
        # auto-advance once the current step's condition is met (so the guide keeps pace with the bot)
        _t, _b, _a, _fn, done = self._pages[self.page]
        if done is not None and self.page < len(self._pages) - 1:
            try:
                if done(self.app) and not getattr(self, "_auto_done_%d" % self.page, False):
                    setattr(self, "_auto_done_%d" % self.page, True)
                    self.after(700, self._next)
            except Exception:
                pass
        self.after(600, self._poll)

    def _do_action(self):
        _t, _b, _a, fn, _done = self._pages[self.page]
        if fn:
            try:
                fn(self.app)
            except Exception:
                pass

    def _next(self):
        if self.page >= len(self._pages) - 1:
            self._close()
            return
        self.page += 1
        self._render()

    def _prev(self):
        if self.page > 0:
            self.page -= 1
            self._render()

    def _close(self):
        if self.dont_show.get():
            try:
                saved = config.load()
                saved.setdefault("ui", {})["wizard_done"] = True
                config.save(saved)
                self.app.cfg.setdefault("ui", {})["wizard_done"] = True
            except Exception:
                pass
        self.destroy()


class VerifyGuide(ctk.CTkToplevel):
    """Jendela panduan verifikasi di game asli (teks dari VERIFY_GUIDE), + tombol buka folder diagnostik
    dan dokumen lengkap di GitHub."""

    DOC_URL = "https://github.com/shiroesyn202601-ship-it/odyssey-luna-hunting-bot/blob/main/PANDUAN-VERIFIKASI.md"

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("Luna Hunting Bot — Panduan verifikasi di game")
        self.configure(fg_color=BG)
        self.geometry("620x640")
        self.minsize(460, 400)
        ico = config.BUNDLE / "icon.ico"
        if ico.exists():
            self.after(250, lambda: self.iconbitmap(str(ico)))
        ctk.CTkLabel(self, text="📖  Panduan verifikasi di game asli", font=F(16, "bold"), text_color=GOLD).pack(
            anchor="w", padx=16, pady=(14, 4))
        box = ctk.CTkTextbox(self, font=F(12), corner_radius=10, border_width=1, wrap="word")
        box.pack(fill="both", expand=True, padx=14, pady=(0, 8))
        box.insert("1.0", VERIFY_GUIDE)
        box.configure(state="disabled")
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=14, pady=(0, 12))
        b = dict(height=32, corner_radius=9, font=F(12, "bold"), fg_color=SURFACE2, hover_color=ACCENT,
                 border_width=1, border_color=BORDER)
        ctk.CTkButton(bar, text="📁 Buka folder diagnostik", command=app._open_diag_folder, **b).pack(
            side="left", padx=(0, 6))
        ctk.CTkButton(bar, text="🌐 Dokumen lengkap", command=lambda: webbrowser.open(self.DOC_URL), **b).pack(
            side="left")
        ctk.CTkButton(bar, text="Tutup", width=90, height=32, corner_radius=9, font=F(12, "bold"),
                      command=self.destroy).pack(side="right")
        self.bind("<Escape>", lambda _e: self.destroy())
        self.update_idletasks()
        x = app.winfo_rootx() + 80
        y = app.winfo_rooty() + 60
        self.geometry(f"620x640+{x}+{y}")
        self.after(60, lambda: (self.lift(), self.focus_force()))


def _short_duration(sec):
    """5400 -> '1j 30m', 552 -> '9m 12d', 40 -> '40d', > 4 days -> '>99j'."""
    sec = int(sec)
    m = sec // 60
    if m >= 99 * 60:
        return ">99j"
    if m >= 60:
        return f"{m // 60}j {m % 60:02d}m"
    return f"{m}m {sec % 60:02d}d" if m else f"{sec}d"


def _dim_when_off(sw, var):
    """Switch text a bit dimmer while off: on / off is seen at a glance (with the green / grey track)."""
    def paint(*_):
        try:
            sw.configure(text_color=TEXT if var.get() else MUTED)
        except Exception:
            pass
    var.trace_add("write", paint)
    paint()


def _num(s, default):
    try:
        return float(str(s).replace(",", "."))
    except ValueError:
        return default


def _fmt_num(v):
    """1.0 -> "1", 1.5 -> "1.5" (buang nol di belakang supaya enak dibaca di Log)."""
    try:
        return f"{float(v):g}"
    except (TypeError, ValueError):
        return str(v)


def _onoff(d):
    return "diaktifkan" if d.get("enabled", True) else "dinonaktifkan"


# Tiap fungsi menerima satu dict skill/buff dan mengembalikan satu frasa yang menjelaskan nilainya;
# bila frasa untuk versi lama != versi baru, berarti field itu berubah dan frasa barunya dipakai di Log.
SKILL_DIFF_FIELDS = [
    _onoff,
    lambda d: f"tombol menjadi {d.get('key')}",
    lambda d: f"cooldown menjadi {_fmt_num(d.get('cooldown'))} detik",
]
BUFF_DIFF_FIELDS = [
    _onoff,
    lambda d: f"tombol menjadi {d.get('key')}",
    lambda d: f"jeda menjadi {_fmt_num(float(d.get('interval', 600)) / 60)} menit",
    lambda d: (f"target menjadi {d.get('target')}" if d.get("target_on") else "target dimatikan"),
]


def _diff_rows(old, new, label, fields):
    """Bandingkan dua daftar baris (skill/buff) per posisi dan susun baris Log perubahan.
    1 baris berubah -> rinci (field + nilai barunya); >1 baris -> daftar nomornya saja.
    Baris ditambah/dihapus dihitung sebagai perubahan juga."""
    changes = {}  # nomor baris (mulai 1) -> daftar frasa
    for i in range(max(len(old), len(new))):
        num = i + 1
        o = old[i] if i < len(old) else None
        n = new[i] if i < len(new) else None
        if n is None:
            changes[num] = ["dihapus"]
        elif o is None:
            changes[num] = ["ditambahkan"]
        else:
            phrases = [f(n) for f in fields if f(o) != f(n)]
            if phrases:
                changes[num] = phrases
    if not changes:
        return []
    if len(changes) == 1:
        num, phrases = next(iter(changes.items()))
        if phrases in (["ditambahkan"], ["dihapus"]):        # baris baru / dihapus: kalimatnya dibalik
            return [f"{label.capitalize()} {num} {phrases[0]}, tersimpan."]
        return [f"Perubahan {label} {num}, {', '.join(phrases)} tersimpan."]
    nums = ", ".join(str(k) for k in sorted(changes))
    return [f"Perubahan pada {label} {nums} tersimpan."]


if __name__ == "__main__":
    set_dpi_aware()
    App().mainloop()
