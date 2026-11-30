"""Monsters to avoid, kept per profile (avoid.yaml next to config.yaml, avoid-2.yaml next to config-2.yaml).

A monster is recognised by the picture of its name line above the target HP bar ("Lv. 10 Bambooboo"):
the game draws it on a canvas and text reading of that font is unreliable, the picture is not. The name,
level and map are text labels for the player (read by Windows OCR when available, editable in the app).

The same file keeps how often each monster was killed. A monster that is killed regularly but got stuck once
(blocked by a wall for a moment) is not avoided, and one on the list that gets killed anyway is taken off it.
"""
import base64
import logging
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
SAME_NAME_DIFF = 10          # mean grey difference of two name pictures that still counts as the same name


def path():
    cur = config.current_path()
    return cur.with_name(cur.name.replace("config", "avoid", 1))


def _encode(img):
    ok, buf = cv2.imencode(".png", img)
    return base64.b64encode(buf.tobytes()).decode("ascii") if ok else ""


def _decode(s):
    try:
        img = cv2.imdecode(np.frombuffer(base64.b64decode(s), np.uint8), cv2.IMREAD_COLOR)
        return img
    except Exception:
        return None


def grey(img):
    return img.mean(axis=2).astype(np.float32) if img.ndim == 3 else img.astype(np.float32)


def same_name(a, b):
    """a, b: grey name pictures. A different window size gives a slightly different width: compare scaled."""
    if a is None or b is None or a.size == 0 or b.size == 0:
        return False
    if a.shape != b.shape:
        if abs(a.shape[0] - b.shape[0]) > 3 or abs(a.shape[1] - b.shape[1]) > 0.15 * b.shape[1]:
            return False
        a = cv2.resize(a, (b.shape[1], b.shape[0]), interpolation=cv2.INTER_AREA)
    return float(np.abs(a - b).mean()) <= SAME_NAME_DIFF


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
            if not p.exists():
                return self
            try:
                data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            except Exception as e:
                log.warning("Daftar monster dihindari tidak bisa dibaca (%s): mulai kosong.", e)
                return self
            for d in data.get("monsters") or []:
                img = _decode(d.get("img", ""))
                if img is None:
                    continue
                self.entries.append({"id": str(d.get("id") or uuid.uuid4().hex[:8]), "name": str(d.get("name") or ""),
                                     "level": str(d.get("level") or ""), "map": str(d.get("map") or ""),
                                     "added": str(d.get("added") or ""), "source": str(d.get("source") or "auto"),
                                     # saved before kills were counted: an auto entry may be a normal monster
                                     # that got stuck once -> try it once more before trusting it
                                     "checked": bool(d.get("checked", d.get("source") == "manual")),
                                     "img": img, "grey": grey(img)})
            for d in data.get("killed") or []:
                img = _decode(d.get("img", ""))
                if img is not None:
                    self.killed.append({"name": str(d.get("name") or ""), "level": str(d.get("level") or ""),
                                        "kills": int(d.get("kills") or 0), "img": img, "grey": grey(img)})
            self.version += 1
        return self

    def _ensure(self):
        if not self._loaded:
            self.load()

    def _save(self):
        data = {"monsters": [{k: e[k] for k in ("id", "name", "level", "map", "added", "source", "checked")} |
                             {"img": _encode(e["img"])} for e in self.entries],
                "killed": [{k: e[k] for k in ("name", "level", "kills")} | {"img": _encode(e["img"])}
                           for e in self.killed]}
        p = self._path()
        tmp = p.with_suffix(".tmp")
        tmp.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
        tmp.replace(p)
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
        """Add (or refresh) a monster. Returns (entry, is_new)."""
        self._ensure()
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
