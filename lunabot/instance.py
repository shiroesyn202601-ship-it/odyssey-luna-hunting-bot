"""Several copies of the app at once, each with its own Chrome profile (own login, own game window).

Copy #1 uses `browser-profile` (as before), copy #2 `browser-profile-2`, and so on. Each running copy holds
a lock file, so the next copy that starts takes the first free number. A new profile starts as a copy of an
existing one: the game's downloaded data (~700 MB, kept by the page in the profile) comes along, so the game
does not download again and opens at the login screen.
"""
import logging
import msvcrt
import os
import shutil
import time
from pathlib import Path

from . import config
from .config import ROOT

log = logging.getLogger("lunabot")

MAX_SLOTS = 20
SLOT = 1
_lock = None          # open lock file of this copy, held until the app closes

# copied when a new profile is made: everything but Chrome's locks and throw-away caches
_SKIP = {"SingletonLock", "SingletonCookie", "SingletonSocket", "lockfile", "Cache", "Code Cache", "GPUCache",
         "GrShaderCache", "ShaderCache", "GraphiteDawnCache", "DawnGraphiteCache", "DawnWebGPUCache",
         "optimization_guide_model_store", "DeferredBrowserMetrics", "BrowserMetrics", "Crashpad",
         "component_crx_cache", "Safe Browsing", "segmentation_platform", "BrowserMetrics-spare.pma"}


def _lock_path(n):
    return ROOT / f".instance-{n}.lock"


def _try_lock(n):
    f = open(_lock_path(n), "a+")
    try:
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        return f
    except OSError:
        f.close()
        return None


def claim() -> int:
    """Take the first free number for this copy of the app."""
    global SLOT, _lock
    for n in range(1, MAX_SLOTS + 1):
        f = _try_lock(n)
        if f:
            SLOT, _lock = n, f
            config.use_slot(n)              # own settings file per window
            return n
    SLOT = MAX_SLOTS + 1
    return SLOT


def in_use(n) -> bool:
    if n == SLOT:
        return True
    f = _try_lock(n)
    if not f:
        return True
    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    f.close()
    return False


def _state_path(n):
    return ROOT / f".instance-{n}.json"


def set_account(username: str) -> None:
    """Note which game account this window logs in with ("" = none), so other windows can list free ones."""
    import json
    try:
        data = {}
        p = _state_path(SLOT)
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8")) or {}
            except (OSError, ValueError):
                data = {}
        data["account"] = username or ""
        p.write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass


def publish(state: dict) -> None:
    """Write this window's live status (status, HP/MP, kills, ...) to its state file, so the "Semua Jendela"
    dashboard in any window can show every running copy at a glance. Keeps the "account" key other windows
    read to list free accounts. Cheap: a tiny JSON file, written a few times a second at most."""
    import json
    import time as _time
    try:
        p = _state_path(SLOT)
        data = {}
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8")) or {}
            except (OSError, ValueError):
                data = {}
        data.update(state)
        data["slot"] = SLOT
        data["pid"] = os.getpid()
        data["updated_at"] = _time.time()
        p.write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass


def all_states() -> list:
    """Live status dicts for every running window (this one included), sorted by window number. Each dict
    carries whatever publish() last wrote plus "slot"; a window that has not published yet still appears with
    just its account. Used by the dashboard."""
    import json
    out = []
    for n in range(1, MAX_SLOTS + 1):
        p = _state_path(n)
        if not p.exists() or not in_use(n):
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8")) or {}
        except (OSError, ValueError):
            continue
        data["slot"] = n
        out.append(data)
    out.sort(key=lambda d: d.get("slot", 0))
    return out


def accounts_in_use() -> dict:
    """{username: window number} for the accounts open in running windows (this one included)."""
    import json
    out = {}
    for n in range(1, MAX_SLOTS + 1):
        p = _state_path(n)
        if not p.exists() or not in_use(n):
            continue
        try:
            name = json.loads(p.read_text(encoding="utf-8")).get("account") or ""
        except (OSError, ValueError):
            continue
        if name:
            out[name] = n
    return out


def profile_name(base, n=None):
    n = SLOT if n is None else n
    return base if n == 1 else f"{base}-{n}"


def log_path():
    return ROOT / ("bot.log" if SLOT == 1 else f"bot-{SLOT}.log")


def title_suffix():
    return "" if SLOT == 1 else f"  #{SLOT}"


def prepare_profile(base) -> Path:
    """This copy's profile folder; a new one is first filled from an existing profile (game data)."""
    target = ROOT / profile_name(base)
    if SLOT == 1:
        return target
    marker = target / ".copying"           # left behind by a copy that was cut off -> copy again
    if target.exists() and not marker.exists():
        return target
    # prefer a profile no running copy is using (its files are not being written), else any with data
    sources = [ROOT / profile_name(base, n) for n in range(1, MAX_SLOTS + 1) if n != SLOT]
    sources = [s for s in sources if (s / "Default").exists() and not (s / ".copying").exists()]
    sources.sort(key=lambda s: in_use(_slot_of(base, s)))
    if not sources:
        return target
    src = sources[0]
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True, exist_ok=True)
    marker.write_text("profile copy in progress")
    log.info("Membuat profil Chrome baru (%s) dari %s, supaya game tidak download ulang. Sekali saja, "
             "tunggu sebentar...", target.name, src.name)
    t = time.time()
    failed = []

    def copy(s, d):
        try:
            shutil.copy2(s, d)
        except OSError:
            failed.append(s)

    try:
        shutil.copytree(src, target, ignore=lambda _d, names: [x for x in names if x in _SKIP],
                        copy_function=copy, dirs_exist_ok=True)
    except shutil.Error:
        pass
    marker.unlink(missing_ok=True)
    log.info("Profil %s siap (%.0f detik%s).", target.name, time.time() - t,
             f", {len(failed)} file Chrome yang sedang dipakai dilewati" if failed else "")
    return target


def _slot_of(base, path):
    name = path.name
    if name == base:
        return 1
    try:
        return int(name.rsplit("-", 1)[1])
    except (IndexError, ValueError):
        return 0
