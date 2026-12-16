"""Start-up, connection to KiCad, and error handling.

This release only connects to KiCad and shows information about the open
board. The analysis is not implemented yet. Refer to docs/SPEC.md.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from . import __version__

TITLE = "boardsurvey"
MIN_KICAD_VERSION = (10, 0)

log = logging.getLogger("boardsurvey")


class UserError(Exception):
    """An error that has a message for the user (docs/SPEC.md, section 10)."""


def config_dir() -> Path:
    """Return the boardsurvey folder in the user configuration folder."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "boardsurvey"


def configure_logging() -> Path:
    """Send log records to boardsurvey.log and return the path of that file."""
    path = config_dir() / "boardsurvey.log"
    for old in list(log.handlers):
        log.removeHandler(old)
        old.close()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler: logging.Handler = logging.FileHandler(path, encoding="utf-8")
    except OSError:
        handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    return path


def connect():
    """Connect to KiCad and return (version, board).

    Raises UserError with the messages ERR-1, ERR-2, and ERR-3 of the spec.
    """
    try:
        from kipy import KiCad
        from kipy.errors import ApiError
        from kipy.errors import ConnectionError as KiCadConnectionError
    except ImportError as exc:
        raise UserError(
            "The kicad-python package is not installed in the plugin environment.\n"
            "Reinstall boardsurvey with the Plugin and Content Manager."
        ) from exc

    try:
        kicad = KiCad(client_name=TITLE)
        version = kicad.get_version()
    except KiCadConnectionError as exc:
        raise UserError(
            "Cannot connect to KiCad. Turn on the API server in Preferences > Plugins."
        ) from exc

    if (version.major, version.minor) < MIN_KICAD_VERSION:
        raise UserError(
            f"boardsurvey needs KiCad {MIN_KICAD_VERSION[0]}.{MIN_KICAD_VERSION[1]} or later. "
            f"This KiCad is version {version.full_version}."
        )

    try:
        board = kicad.get_board()
    except (ApiError, KiCadConnectionError) as exc:
        raise UserError("Open a board in the PCB Editor, then try again.") from exc

    return version, board


def describe(version, board) -> str:
    """Return a short text about the connection and the board."""
    try:
        from kipy.util.board_layer import is_copper_layer

        names = [
            board.get_layer_name(layer)
            for layer in board.get_enabled_layers()
            if is_copper_layer(layer)
        ]
        layers = f"{len(names)} ({', '.join(names)})"
    except Exception:  # Cosmetic only: fall back to the layer count.
        log.exception("Cannot read the copper layer names")
        layers = str(board.get_copper_layer_count())

    return (
        f"boardsurvey {__version__} is installed and connected to KiCad "
        f"{version.full_version}.\n\n"
        f"Board: {board.name}\n"
        f"Copper layers: {layers}\n\n"
        "This is a development release. The copper utilization analysis "
        "is not implemented yet."
    )


def show_message(text: str, error: bool = False) -> None:
    """Show a message box. If wxPython is not available, write to stderr."""
    try:
        import wx
    except ImportError:
        log.warning("wxPython is not available; message not shown in a window")
        print(text, file=sys.stderr)
        return

    app = wx.App(False)
    style = wx.OK | (wx.ICON_ERROR if error else wx.ICON_INFORMATION)
    wx.MessageBox(text, TITLE, style)
    app.Destroy()


def main() -> int:
    log_file = configure_logging()
    log.info("boardsurvey %s started (Python %s)", __version__, sys.version.split()[0])

    try:
        version, board = connect()
        message = describe(version, board)
    except UserError as exc:
        log.warning("%s", exc, exc_info=exc.__cause__ is not None)
        show_message(str(exc), error=True)
        return 1
    except Exception:
        log.exception("Unexpected error")
        show_message(
            "boardsurvey stopped because of an unexpected error.\n"
            f"Refer to the log file:\n{log_file}",
            error=True,
        )
        return 1

    log.info("Connected to KiCad %s, board %s", version.full_version, board.name)
    show_message(message)
    return 0
