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


def load(path=None) -> dict:
    path = Path(path or current_path())
    if not path.exists() and (BUNDLE / "config.default.yaml").exists():
        shutil.copy(BUNDLE / "config.default.yaml", path)   # first run of the exe
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def save(cfg: dict, path=None) -> None:
    path = Path(path or current_path())
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, sort_keys=False, allow_unicode=True, default_flow_style=None)
