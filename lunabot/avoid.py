"""Monsters to avoid: ONE list for every character and every map (karakter/hindari-semua.yaml). A monster
avoided once (by hand or because it got stuck) is avoided by all characters, in every map.

A monster is recognised by the picture of its name line above the target HP bar ("Lv. 10 Bambooboo"):
the game draws it on a canvas and text reading of that font is unreliable, the picture is not. Only the
letters are compared (not the blue box around them: the same name differed more in grey values than two
different names did). The name, level and map are text labels for the player (Windows OCR).
Several app windows (one process each) share the file: a change by another window is read in again.

The same file keeps how often each monster was killed. A monster that is killed regularly but got stuck once
(blocked by a wall for a moment) is not avoided, and one on the list that gets killed anyway is taken off it.
"""
import base64
import logging
import os
import threading
import time
import uuid

import cv2
import numpy as np
import yaml

from . import config

log = logging.getLogger("lunabot")

MAX_ENTRIES = 100
MAX_KILLED = 60
KILLED_OK = 2                # killed this often -> never put on the list because it got stuck once
SAME_NAME_MISS = 0.04        # share of letter pixels of one name picture missing in the other: still the same name
SYNC_EVERY = 2.0             # seconds between checks whether another window changed the file
_CROSS = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))


def path():
    return config.CHAR_DIR / "hindari-semua.yaml"


def _old_files():
    """The per-character / per-window lists from before (merged into the shared one once)."""
    files = sorted(config.CHAR_DIR.glob("*/avoid.yaml")) if config.CHAR_DIR.exists() else []
    return files + sorted(config.ROOT.glob("avoid*.yaml"))


def is_name_line(img):
    """A monster name line: letters on the blue target box (regular monsters) or on a dark background
    (FIELD BOSS / boss bars). Pictures taken while the box wasn't there (a white or red bar, a party /
    NPC panel) must never get on the list: they matched things that are no monster."""
    if img is None or img.ndim != 3 or img.size == 0:
        return False
    b, g, r = (img[..., i].astype(np.int16) for i in range(3))
    blue = float(((b > r + 40) & (b > g + 10)).mean())
    # Boss / FIELD BOSS bars use a dark navy background instead of the standard blue box
    maxc = np.maximum(b, np.maximum(g, r))
    dark = float((maxc < 80).mean())
    text = float(name_mask(img).mean())
    return (blue >= 0.7 or dark >= 0.4) and 0.02 <= text <= 0.4


def _encode(img):
    ok, buf = cv2.imencode(".png", img)
    return base64.b64encode(buf.tobytes()).decode("ascii") if ok else ""


def _decode(s):
    try:
        img = cv2.imdecode(np.frombuffer(base64.b64decode(s), np.uint8), cv2.IMREAD_COLOR)
        return img
    except Exception:
        return None


def name_mask(img):
    """Letter pixels of a name line: white / grey name, yellow / green / white level (not the blue box)."""
    b, g, r = (img[..., i].astype(np.int16) for i in range(3))
    return (((r > 140) & (g > 140)) | ((g > 150) & (r > 90) & (g > b + 20))).astype(np.uint8)


def grey(img):
    """Comparable form of a name picture (its letter pixels). Name kept for the callers."""
    if img is None or img.size == 0:
        return None
    return name_mask(img) if img.ndim == 3 else img.astype(np.uint8)


def same_name(a, b):
    """a, b: grey() of two name pictures. Same name when (nearly) every letter pixel of each lies on / next to
    a letter pixel of the other, allowing a shift of a pixel or two (text drawn a little thicker / thinner,
    with or without shadow, a pixel off). A different window size gives another width: compared scaled."""
    if a is None or b is None or a.size == 0 or b.size == 0:
        return False
    if a.shape != b.shape:
        if abs(a.shape[0] - b.shape[0]) > 3 or abs(a.shape[1] - b.shape[1]) > 0.15 * b.shape[1]:
            return False
        b = cv2.resize(b, (a.shape[1], a.shape[0]), interpolation=cv2.INTER_NEAREST)
    na, nb = int(a.sum()), int(b.sum())
    if na < 4 or nb < 4 or min(na, nb) < 0.4 * max(na, nb):
        return False
    da, db = cv2.dilate(a, _CROSS), cv2.dilate(b, _CROSS)
    not_da = 1 - da
    for dy in (0, -1, 1):
        for dx in (0, -1, 1, -2, 2):
            sb = np.roll(db, (dy, dx), (0, 1))
            if int((a & (1 - sb)).sum()) > SAME_NAME_MISS * na:
                continue
            m = np.roll(b, (dy, dx), (0, 1))
            if int((m & not_da).sum()) <= SAME_NAME_MISS * nb:
                return True
    return False


class AvoidList:
    def __init__(self, file=None):
        self.file = file
        self.lock = threading.Lock()
        self.entries = []            # dicts: id, name, level, map, added, source, checked, img (colour BGR)
        self.killed = []             # dicts: name, level, kills, img: monsters killed (by name picture)
        self.version = 0             # bumped on every change (the app redraws its list)
        self._loaded = False

    def _path(self):
        return self.file or path()

    def load(self):
        with self.lock:
            self._loaded = True
            self.entries = []
            self.killed = []
            p = self._path()
            self._sync_at = time.time() + SYNC_EVERY
            if not p.exists():
                if self.file is None:
                    self._merge_old()
                return self
            self._mtime = self._stat()
            self._read(p)
            self.version += 1
        return self

    def _stat(self):
        try:
            return self._path().stat().st_mtime_ns
        except OSError:
            return None

    def _merge_old(self):
        """First start with the shared list: take the monsters (and kill counts) of the old per-character
        lists into it, each name once, without the pictures that are no monster name."""
        files = _old_files()
        for f in files:
            self._read(f, merge=True)
        keep = []
        for e in self.entries:
            k = self._killed_entry(e["grey"])
            if e["source"] != "manual" and k and k["kills"] >= KILLED_OK:
                log.info("%s macet sekali di satu karakter tapi sudah %d kali dibunuh -> tidak ikut dihindari",
                         (f"Lv {e['level']} {e['name']}").strip(), k["kills"])
                continue
            keep.append(e)
        self.entries = keep
        if self.entries or self.killed:
            log.info("Daftar hindari sekarang satu untuk semua karakter & map: %d monster digabung dari %d file "
                     "lama.", len(self.entries), len(files))
        try:
            self._save()
        except OSError as e:
            log.warning("Daftar hindari bersama tidak bisa ditulis: %s", e)

    def _sync(self):
        """Another window changed the shared file: read it in again (its additions count here too)."""
        if not self._loaded:
            self.load()
            return
        now = time.time()
        if now < getattr(self, "_sync_at", 0.0) or self.file is not None:
            return
        self._sync_at = now + SYNC_EVERY
        m = self._stat()
        if m is not None and m != getattr(self, "_mtime", None):
            with self.lock:
                self.entries, self.killed = [], []
                self._mtime = m
                self._read(self._path())
                self.version += 1

    def _read(self, p, merge=False):
        try:
            data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except Exception as e:
            log.warning("Daftar monster dihindari %s tidak bisa dibaca (%s).", p.name, e)
            return
        for d in data.get("monsters") or []:
            img = _decode(d.get("img", ""))
            if img is None or not is_name_line(img):
                continue
            g = grey(img)
            old = next((e for e in self.entries if same_name(g, e["grey"])), None) if merge else None
            if old is not None:             # the same monster from another character's list
                for k in ("name", "level", "map"):
                    v = str(d.get(k) or "")
                    if v and (not old[k] or len(v) > len(old[k])):
                        old[k] = v
                if d.get("source") == "manual":
                    old["source"] = "manual"
                continue
            self.entries.append({"id": str(d.get("id") or uuid.uuid4().hex[:8]), "name": str(d.get("name") or ""),
                                 "level": str(d.get("level") or ""), "map": str(d.get("map") or ""),
                                 "added": str(d.get("added") or ""), "source": str(d.get("source") or "auto"),
                                 # saved before kills were counted: an auto entry may be a normal monster
                                 # that got stuck once -> try it once more before trusting it
                                 "checked": bool(d.get("checked", d.get("source") == "manual")),
                                 "img": img, "grey": g})
        for d in data.get("killed") or []:
            img = _decode(d.get("img", ""))
            if img is None or not is_name_line(img):
                continue
            g = grey(img)
            old = next((k for k in self.killed if same_name(g, k["grey"])), None) if merge else None
            if old is not None:
                old["kills"] += int(d.get("kills") or 0)
                continue
            self.killed.append({"name": str(d.get("name") or ""), "level": str(d.get("level") or ""),
                                "kills": int(d.get("kills") or 0), "img": img, "grey": g})
        self.entries = self.entries[-MAX_ENTRIES:]
        self.killed = self.killed[-MAX_KILLED:]

    def _ensure(self):
        self._sync()

    def _save(self):
        data = {"monsters": [{k: e[k] for k in ("id", "name", "level", "map", "added", "source", "checked")} |
                             {"img": _encode(e["img"])} for e in self.entries],
                "killed": [{k: e[k] for k in ("name", "level", "kills")} | {"img": _encode(e["img"])}
                           for e in self.killed]}
        p = self._path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f"{p.stem}.{os.getpid()}.tmp")
        tmp.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
        for _ in range(5):                  # another window may be writing it this very moment
            try:
                tmp.replace(p)
                break
            except PermissionError:
                time.sleep(0.1)
        self._mtime = self._stat()
        self.version += 1

    def snapshot(self):
        self._ensure()
        with self.lock:
            return [dict(e) for e in self.entries]

    def snapshot_count(self):
        self._ensure()
        return len(self.entries)

    def find(self, img):
        """The entry with this name picture (colour or grey), or None."""
        self._ensure()
        if img is None:
            return None
        g = grey(img)
        with self.lock:
            for e in self.entries:
                if same_name(g, e["grey"]):
                    return e
        return None

    def add(self, img, name="", level="", map_name="", source="auto"):
        """Add (or refresh) a monster. Returns (entry, is_new), or None when the picture is no monster name."""
        self._ensure()
        if not is_name_line(img):
            log.info("Gambar nama monster tidak jelas (bar target tertutup / bukan monster) -> tidak disimpan "
                     "di daftar hindari")
            return None
        g = grey(img)
        with self.lock:
            for e in self.entries:
                if same_name(g, e["grey"]):
                    for k, v in (("name", name), ("level", level), ("map", map_name)):
                        if v and not e[k]:
                            e[k] = v
                    if source == "manual":
                        e["source"] = "manual"
                    e["checked"] = True             # stuck again (or added by hand): sure now
                    self._save()
                    return e, False
            e = {"id": uuid.uuid4().hex[:8], "name": name, "level": level, "map": map_name,
                 "added": time.strftime("%d/%m %H:%M"), "source": source, "checked": True,
                 "img": img.copy(), "grey": g}
            self.entries.append(e)
            self.entries = self.entries[-MAX_ENTRIES:]
            self._save()
            return e, True

    # ----- kills -----
    def _killed_entry(self, g):
        for k in self.killed:
            if same_name(g, k["grey"]):
                return k
        return None

    def kills(self, img):
        """How often the monster with this name picture was killed (this profile)."""
        self._ensure()
        if img is None:
            return 0
        with self.lock:
            k = self._killed_entry(grey(img))
            return k["kills"] if k else 0

    def record_kill(self, img, name="", level=""):
        """Count a kill. Returns (kills of this monster, avoid entry taken off the list or None): a monster on
        the list (put there automatically) that gets killed was no problem monster."""
        self._ensure()
        if img is None or img.size == 0:
            return 0, None
        g = grey(img)
        with self.lock:
            k = self._killed_entry(g)
            if k is None:
                k = {"name": name, "level": level, "kills": 0, "img": img.copy(), "grey": g}
                self.killed.append(k)
                self.killed = self.killed[-MAX_KILLED:]
            else:
                # most recent last (oldest drops out first). By identity: list.remove() compares the dicts,
                # and comparing their pictures (numpy) raises "truth value of an array is ambiguous"
                self.killed = [x for x in self.killed if x is not k] + [k]
            k["kills"] += 1
            for f, v in (("name", name), ("level", level)):
                if v and not k[f]:
                    k[f] = v
            removed = None
            for e in self.entries:
                if e["source"] != "manual" and same_name(g, e["grey"]):
                    removed = e
                    break
            if removed:
                self.entries = [x for x in self.entries if x is not removed]
            # write now and then (every kill would rewrite the file every few seconds)
            if removed or k["kills"] <= KILLED_OK + 1 or k["kills"] % 10 == 0:
                self._save()
            return k["kills"], removed

    def update(self, eid, **fields):
        self._ensure()
        with self.lock:
            for e in self.entries:
                if e["id"] == eid:
                    for k in ("name", "level", "map"):
                        if k in fields:
                            e[k] = str(fields[k]).strip()
                    self._save()
                    return True
        return False

    def remove(self, eid):
        self._ensure()
        with self.lock:
            n = len(self.entries)
            self.entries = [e for e in self.entries if e["id"] != eid]
            if len(self.entries) != n:
                self._save()
                return True
        return False

    def clear(self):
        self._ensure()
        with self.lock:
            self.entries = []
            self._save()

    def flush(self):
        """Write the kill counts (called when hunting stops)."""
        if self._loaded:
            with self.lock:
                self._save()


store = AvoidList()          # this profile's list, shared by the bot (worker thread) and the app


def names_path():
    return config.CHAR_DIR / "nama-koreksi.yaml"


class NameOverrides:
    """Monster names the player corrected by hand. Windows OCR misreads some fonts ("Bloody Queen" ->
    "BlcxxiyQueen"); matching avoids that because it compares the name PICTURE, not text. Here the player
    types the right name once and it is bound to that picture (grey() of the name line), so from then on the
    monster always shows correctly, without touching OCR for any other monster. One file for every character
    and map, like the avoid list, and shared the same way between the bot thread and the app windows."""

    def __init__(self):
        self.lock = threading.Lock()
        self.entries = []            # dicts: id, name, level, img (colour BGR), grey
        self.version = 0
        self._loaded = False

    def _path(self):
        return names_path()

    def _stat(self):
        try:
            return self._path().stat().st_mtime_ns
        except OSError:
            return None

    def load(self):
        with self.lock:
            self._loaded = True
            self.entries = []
            p = self._path()
            self._sync_at = time.time() + SYNC_EVERY
            if p.exists():
                self._mtime = self._stat()
                self._read(p)
            self.version += 1
        return self

    def _read(self, p):
        try:
            data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except Exception as e:
            log.warning("Koreksi nama monster %s tidak bisa dibaca (%s).", p.name, e)
            return
        for d in data.get("names") or []:
            img = _decode(d.get("img", ""))
            if img is None or not is_name_line(img):
                continue
            self.entries.append({"id": str(d.get("id") or uuid.uuid4().hex[:8]),
                                 "name": str(d.get("name") or ""), "level": str(d.get("level") or ""),
                                 "img": img, "grey": grey(img)})
        self.entries = self.entries[-MAX_ENTRIES:]

    def _save(self):
        data = {"names": [{"id": e["id"], "name": e["name"], "level": e["level"], "img": _encode(e["img"])}
                          for e in self.entries]}
        p = self._path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f"{p.stem}.{os.getpid()}.tmp")
        tmp.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
        for _ in range(5):                  # another window may be writing it this very moment
            try:
                tmp.replace(p)
                break
            except PermissionError:
                time.sleep(0.1)
        self._mtime = self._stat()
        self.version += 1

    def _sync(self):
        if not self._loaded:
            self.load()
            return
        now = time.time()
        if now < getattr(self, "_sync_at", 0.0):
            return
        self._sync_at = now + SYNC_EVERY
        m = self._stat()
        if m is not None and m != getattr(self, "_mtime", None):
            with self.lock:
                self.entries = []
                self._mtime = m
                self._read(self._path())
                self.version += 1

    def lookup(self, img_or_grey):
        """The (level, name) the player set for this name picture (colour or grey), or None."""
        self._sync()
        if img_or_grey is None:
            return None
        g = img_or_grey if img_or_grey.ndim == 2 else grey(img_or_grey)
        if g is None or g.size == 0:
            return None
        with self.lock:
            for e in self.entries:
                if same_name(g, e["grey"]):
                    return e["level"], e["name"]
        return None

    def set(self, img, name, level=""):
        """Bind a corrected name to this name picture. Returns the entry, or None when it is no name line."""
        self._sync()
        if not is_name_line(img):
            log.info("Gambar nama monster tidak jelas (bar target tertutup / bukan monster) -> nama tidak "
                     "bisa dibetulkan")
            return None
        g = grey(img)
        with self.lock:
            e = next((x for x in self.entries if same_name(g, x["grey"])), None)
            if e is None:
                e = {"id": uuid.uuid4().hex[:8], "img": img.copy(), "grey": g}
                self.entries.append(e)
                self.entries = self.entries[-MAX_ENTRIES:]
            e["name"] = str(name or "").strip()
            e["level"] = str(level or e.get("level", "")).strip()
            self._save()
            return e

    def remove(self, eid):
        self._sync()
        with self.lock:
            n = len(self.entries)
            self.entries = [e for e in self.entries if e["id"] != eid]
            if len(self.entries) != n:
                self._save()
                return True
        return False

    def clear(self):
        self._sync()
        with self.lock:
            self.entries = []
            self._save()

    def snapshot(self):
        self._sync()
        with self.lock:
            return [dict(e) for e in self.entries]

    def snapshot_count(self):
        self._sync()
        return len(self.entries)


names = NameOverrides()      # player-corrected monster names, shared like the avoid list
