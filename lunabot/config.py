import shutil
import sys
from pathlib import Path

import yaml

if getattr(sys, "frozen", False):
    # .exe: user files live next to the exe, bundled defaults inside the package
    ROOT = Path(sys.executable).resolve().parent
    BUNDLE = Path(getattr(sys, "_MEIPASS", ROOT))
    # captcha-log: when running from inside a dev build (dist/…) use the project root
    # so the log is committed to git and survives rebuilds; installer users keep it next to the exe
    _project = ROOT.parent.parent
    CAPTCHA_ROOT = _project if (_project / "lunabot").is_dir() else ROOT
else:
    ROOT = Path(__file__).resolve().parent.parent
    BUNDLE = ROOT
    CAPTCHA_ROOT = ROOT

DEFAULT_PATH = ROOT / "config.yaml"
LOG_PATH = ROOT / "bot.log"
_current = None       # this copy of the app's settings file (window #2 -> config-2.yaml, ...)


def use_slot(n: int) -> Path:
    """Window #1 keeps config.yaml; window #n gets its own config-n.yaml (skills, potions, buffs, calibration),
    first made as a copy of window #1's settings."""
    global _current
    _current = DEFAULT_PATH if n == 1 else ROOT / f"config-{n}.yaml"
    if n != 1 and not _current.exists() and DEFAULT_PATH.exists():
        shutil.copy(DEFAULT_PATH, _current)
    return _current


CHAR_DIR = ROOT / "karakter"   # bot settings per game character: karakter/<akun> - K<karakter>/ (server: any)


def _slot_file(n: int) -> Path:
    return DEFAULT_PATH if n == 1 else ROOT / f"config-{n}.yaml"


def _safe(username: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in username.strip()) or "akun"


def character_dir(username: str, character: int) -> Path:
    """Account + character slot only: the same character on another server keeps the same settings."""
    return CHAR_DIR / f"{_safe(username)} - K{int(character)}"


def use_character(username: str, character: int, number: int = 0) -> Path:
    """Bot settings (skills, buffs, potions, calibration, avoid list ...) belong to the game character, not to
    the window number: changing the order of the accounts (or of the windows) keeps each character's own
    settings. First time: copied from the window that used this account so far (account n -> window #n:
    config.yaml / config-n.yaml, avoid.yaml / avoid-n.yaml), else from window #1."""
    global _current
    folder = character_dir(username, character)
    cfg = folder / "config.yaml"
    if not cfg.exists():                  # folder of an earlier version with the server in it: take it over
        old = sorted(CHAR_DIR.glob(f"{_safe(username)} - S* K{int(character)}"),
                     key=lambda d: (d / "config.yaml").stat().st_mtime if (d / "config.yaml").exists() else 0)
        if old and (old[-1] / "config.yaml").exists() and not folder.exists():
            old[-1].rename(folder)
    if not cfg.exists():
        folder.mkdir(parents=True, exist_ok=True)
        src = _slot_file(number) if number >= 1 and _slot_file(number).exists() else DEFAULT_PATH
        if src.exists():
            shutil.copy(src, cfg)
            avoid_src = src.with_name(src.name.replace("config", "avoid", 1))
            if avoid_src.exists():
                shutil.copy(avoid_src, folder / "avoid.yaml")
    _current = cfg
    return cfg


def current_path() -> Path:
    return _current or DEFAULT_PATH


# Kalibrasi = tata letak layar game (posisi bar HP/MP/EXP, titik karakter, baris buff, slot hotbar). Itu sama
# untuk SEMUA karakter/window (UI game identik), jadi disimpan di SATU file bersama di folder program, bukan di
# tiap config karakter. Yang tetap per-karakter: skill/buff/potion, targeting, area berburu, dll.
GLOBAL_CAL_PATH = ROOT / "calibration.yaml"


def load_global_cal() -> dict:
    """Seluruh isi file kalibrasi bersama: {kind: {regions, character_pos, hotbar, colors, ...}}."""
    try:
        if GLOBAL_CAL_PATH.exists():
            with open(GLOBAL_CAL_PATH, encoding="utf-8") as f:
                return yaml.safe_load(f) or {}
    except Exception:
        pass
    return {}


def save_global_cal(kind: str, block: dict) -> None:
    """Simpan/timpa blok kalibrasi satu kind ke file bersama -> dipakai semua window (saat start berikutnya)."""
    data = load_global_cal()
    data[kind] = block
    with open(GLOBAL_CAL_PATH, "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, sort_keys=False, allow_unicode=True, default_flow_style=None)


def _merge_global_cal(cfg: dict) -> None:
    """Tempelkan kalibrasi bersama ke cfg saat dimuat (global menang). Sekaligus MIGRASI: kalau file bersama
    belum punya entri untuk sebuah kind tapi config karakter ini sudah terkalibrasi, benihkan ke file bersama."""
    if not isinstance(cfg, dict):
        return
    g = load_global_cal()
    local = cfg.get("calibration") or {}
    changed = False
    for kind, block in local.items():
        if kind not in g and ((block or {}).get("regions") or {}).get("hp_bar"):
            g[kind] = block
            changed = True
    if changed:
        try:
            with open(GLOBAL_CAL_PATH, "w", encoding="utf-8") as f:
                yaml.safe_dump(g, f, sort_keys=False, allow_unicode=True, default_flow_style=None)
        except Exception:
            pass
    if g:
        cal = cfg.setdefault("calibration", {})
        for kind, block in g.items():
            cal[kind] = block


def load(path=None) -> dict:
    path = Path(path or current_path())
    if not path.exists() and (BUNDLE / "config.default.yaml").exists():
        shutil.copy(BUNDLE / "config.default.yaml", path)   # first run of the exe
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    _merge_global_cal(cfg)
    _merge_global_settings(cfg)
    return cfg


# Pengaturan UMUM = berlaku untuk semua profil/karakter/window: cara buka game, tampilan (tema, ukuran teks,
# panel, tutup otomatis) dan captcha. Disimpan di SATU file bersama; config karakter tetap menyimpan yang per
# profil (skill/buff/potion, berburu, area, hindari). Window yang sudah terbuka memakainya saat dibuka ulang.
GLOBAL_SETTINGS_PATH = ROOT / "pengaturan-umum.yaml"
GLOBAL_TOP_KEYS = ("mode", "captcha")
GLOBAL_UI_KEYS = ("combined", "theme", "scale", "panel", "annotate", "auto_close_minutes")


def global_part(cfg: dict) -> dict:
    """The general (all-profile) settings out of a full config."""
    out = {k: cfg[k] for k in GLOBAL_TOP_KEYS if k in cfg}
    ui = {k: v for k, v in (cfg.get("ui") or {}).items() if k in GLOBAL_UI_KEYS}
    if ui:
        out["ui"] = ui
    return out


def load_global_settings() -> dict:
    try:
        if GLOBAL_SETTINGS_PATH.exists():
            with open(GLOBAL_SETTINGS_PATH, encoding="utf-8") as f:
                return yaml.safe_load(f) or {}
    except Exception:
        pass
    return {}


def save_global_settings(cfg: dict) -> None:
    """Write the general part of cfg to the shared file (only from the settings screen: a worker's older copy of
    the config must never overwrite what the player changed later)."""
    data = load_global_settings()
    part = global_part(cfg)
    ui = {**(data.get("ui") or {}), **(part.pop("ui", {}) or {})}
    data.update(part)
    if ui:
        data["ui"] = ui
    with open(GLOBAL_SETTINGS_PATH, "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, sort_keys=False, allow_unicode=True, default_flow_style=None)


def _merge_global_settings(cfg: dict) -> None:
    """Shared general settings win over the character's own copy. First run (no shared file yet): seeded from
    this config, so nothing the player set is lost."""
    if not isinstance(cfg, dict):
        return
    g = load_global_settings()
    if not g:
        # seed from the main window's settings (config.yaml) when there is one: those are the ones the player
        # set up; a second window's copy may lack some (seen: text size missing -> panel / game size changed)
        src = cfg
        try:
            if DEFAULT_PATH.exists():
                with open(DEFAULT_PATH, encoding="utf-8") as f:
                    src = yaml.safe_load(f) or cfg
        except Exception:
            src = cfg
        part = global_part(src)
        if part:
            try:
                with open(GLOBAL_SETTINGS_PATH, "w", encoding="utf-8") as f:
                    yaml.safe_dump(part, f, sort_keys=False, allow_unicode=True, default_flow_style=None)
            except Exception:
                pass
        g = part                # and use them right away
    for k in GLOBAL_TOP_KEYS:
        if k in g:
            cfg[k] = g[k]
    if g.get("ui"):
        cfg.setdefault("ui", {}).update({k: v for k, v in g["ui"].items() if k in GLOBAL_UI_KEYS})


def save(cfg: dict, path=None) -> None:
    path = Path(path or current_path())
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, sort_keys=False, allow_unicode=True, default_flow_style=None)
