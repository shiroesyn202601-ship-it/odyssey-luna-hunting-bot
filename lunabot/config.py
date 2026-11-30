import shutil
import sys
from pathlib import Path

import yaml

if getattr(sys, "frozen", False):
    # .exe: user files live next to the exe, bundled defaults inside the package
    ROOT = Path(sys.executable).resolve().parent
    BUNDLE = Path(getattr(sys, "_MEIPASS", ROOT))
else:
    ROOT = Path(__file__).resolve().parent.parent
    BUNDLE = ROOT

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
