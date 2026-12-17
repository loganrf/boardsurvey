"""Keep the last settings for each board file (IN-12).

The settings are in settings.json in the boardsurvey folder of the user
configuration folder, not in the project folder.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from typing import Any, Dict

from .model import Settings

log = logging.getLogger("boardsurvey")


def config_dir() -> Path:
    """Return the boardsurvey folder in the user configuration folder."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "boardsurvey"


def _path() -> Path:
    return config_dir() / "settings.json"


def _read() -> Dict[str, Any]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load(board_key: str) -> Settings:
    boards = _read().get("boards", {})
    data = boards.get(board_key) if isinstance(boards, dict) else None
    return Settings.from_dict(data) if isinstance(data, dict) else Settings()


def save(board_key: str, settings: Settings) -> None:
    data = _read()
    boards = data.get("boards")
    if not isinstance(boards, dict):
        boards = {}
    boards[board_key] = settings.to_dict()
    data["boards"] = boards
    path = _path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        log.exception("Cannot save the settings to %s", path)


def load_value(name: str, default: Any = None) -> Any:
    return _read().get(name, default)


def save_value(name: str, value: Any) -> None:
    data = _read()
    data[name] = value
    path = _path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        log.exception("Cannot save the settings to %s", path)
