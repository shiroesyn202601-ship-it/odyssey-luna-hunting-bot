"""Konstanta, impor, dan helper bersama untuk logika bot (dipakai bot.py + modul mixin-nya).
Hasil pemecahan bot.py; tanpa perubahan perilaku."""
import logging
import collections
import copy
import math
import random
import re
import time

import cv2
import numpy as np

from . import avoid, captcha, diag, skill_monitor, textread, vision
from .tracker import ExpTracker

log = logging.getLogger("lunabot")

PREVIEW_INTERVAL = 0.12           # seconds between live-preview grabs while the bot waits
MAP_FRAME_INTERVAL = 0.2          # seconds between frame refreshes while the map overlay is being watched
                                  # (5 Hz: enough for the overlay to react; 20 Hz hammered CDP/Chrome -> lag with 2 windows)
BUFF_RECHECK = 15.0              # buff icon still on at Start -> look again this often until it is gone
BUFF_LEARN_SETTLE = 1.5          # seconds to let a buff's icon appear before learning it (first cast only)

REST_DEFAULTS = {                # (no resting by sitting any more: sitting doesn't regenerate faster in this game)
    "potion_fail_count": 4,     # potion presses without the bar rising -> "potion empty"
    "potion_recheck": 120.0,    # while "empty", still try one potion every N seconds (restocked?)
}

AREA_DEFAULTS = {
    "enabled": True,            # hunt only around the spot where the bot was first started
    "radius": 30,               # farther than this (map coordinates) -> walk back, fight only attackers
    "tolerance": 2,             # "at the spot" when this close (walking by world-map click is exact)
    "arrive": 7,                # back at the hunting spot when within this (map units): a little off still
                                #   counts as "berhasil kembali" (map clicks rarely land exactly on it)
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
KILL_SURE_HP = 0.03   # target bar gone at/below this HP = surely dead (no 'still alive?' check)
LOST_TARGET_HP = 0.5  # target gone while the monster still had this much HP -> lost, not killed
HOME_QUIET = 1.5       # s without any target before walking back to the spot (target bar may flicker)
RETURN_STUCK = 14.0    # s balik ke titik tanpa makin dekat sedikit pun -> nyangkut: lawan monster di sini
                       #   (jangan ESC terus), dan world map dipelajari ulang (tetap lewat world map)
HARD_STUCK = 60.0      # s target HP tak turun sama sekali -> lepas PAKSA & pindah tempat (juga monster yang tak
                       #   dihindari / MP habis): dulu diserang selamanya ("bot diam padahal nyala")
UA_TAB_TRIES = 4       # "diserang" tapi Tab tak dapat monster sekian kali (racun/DoT/pemain/noise bar) -> aturan
                       #   biasa lagi (balik ke titik / geser), jangan berdiri menekan Tab terus
FAR_LEASH = 2.0        # lebih jauh dari radius x ini: "diserang" tak dilawan lagi, terus balik ke titik
COORD_JUMP = 15.0      # koordinat melompat lebih dari ini sekejap -> salah baca? tunggu 1 bacaan konfirmasi
ROAM_SHARE = 0.6      # no monster: walk to a random point this far (x the area limit) around the spot at most
LOST_GRACE = 8.0       # s after a target was lost with HP left: look for it again (Tab), never walk back
POTION_CONFIRM = 3.5   # after a potion, wait (max) this long for the bar to go up before another one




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

# ekspor semua nama (termasuk yang berawalan _) agar `from .bot_common import *` di tiap mixin
# memberi akses penuh ke konstanta/helper/impor yang dipakai metode yang dipindah.
__all__ = [n for n in dir() if not n.startswith("__")]
