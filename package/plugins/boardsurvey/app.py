"""Start-up, connection to KiCad, error handling, and the main flow.

Refer to docs/SPEC.md, sections 9 and 10.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Optional

from . import __version__
from . import settings as stored
from .settings import config_dir

TITLE = "boardsurvey"
MIN_KICAD_VERSION = (10, 0)

log = logging.getLogger("boardsurvey")


class UserError(Exception):
    """An error that has a message for the user (docs/SPEC.md, section 10)."""


def log_path() -> Path:
    return config_dir() / "boardsurvey.log"


def configure_logging() -> Path:
    """Send log records to boardsurvey.log and return the path of that file."""
    path = log_path()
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


def board_key(board) -> str:
    """Return a key for the board in the settings file: the full board path, if known."""
    try:
        name = board.document.board_filename
        folder = board.document.project.path
        if name and folder and not os.path.isabs(name):
            return os.path.join(folder, name)
        if name:
            return name
    except Exception:
        log.exception("Cannot read the board file name")
    return board.name


def show_message(text: str, error: bool = False) -> None:
    """Show a message box. If wxPython is not available, write to stderr."""
    try:
        import wx
    except ImportError:
        print(text, file=sys.stderr)
        return

    app = wx.App.Get() or wx.App(False)
    style = wx.OK | (wx.ICON_ERROR if error else wx.ICON_INFORMATION)
    wx.MessageBox(text, TITLE, style)
    if not app.IsMainLoopRunning():
        app.Destroy()


# ---------------------------------------------------------------------------
# Without wxPython (GEN-8, ERR-7)
# ---------------------------------------------------------------------------


def run_headless(board, key: str) -> int:
    """Analyze with the last settings and write the PNG and CSV files."""
    from .analysis import analyze
    from .export import write_csv
    from .kicad_io import read_board
    from .model import default_output_stem
    from .render import save_png

    log.warning("wxPython is not available. Using the last settings without a window.")
    settings = stored.load(key)
    snapshot = read_board(board, settings=settings)
    result = analyze(snapshot, settings)
    stem = default_output_stem(snapshot)
    png, csv = stem.with_suffix(".png"), stem.with_suffix(".csv")
    try:
        save_png(result, png)
        write_csv(result, csv)
    except OSError as exc:
        raise UserError(f"Cannot write {exc.filename}: {exc.strerror}") from exc
    message = (f"wxPython is not available, so boardsurvey did not open a window.\n"
               f"It used the last settings and wrote:\n{png}\n{csv}")
    log.info(message.replace("\n", " "))
    print(message, file=sys.stderr)
    return 0


# ---------------------------------------------------------------------------
# With wxPython
# ---------------------------------------------------------------------------


class Controller:
    """The main flow: settings dialog, analysis, result window."""

    def __init__(self, board, key: str):
        from .kicad_io import copper_layers
        from .overlay import overlay_layers

        self.board = board
        self.key = key
        self.settings = stored.load(key)
        self.layers = copper_layers(board)
        self.overlay_names = [user for _, _, user in overlay_layers(board)]
        self.snapshot = None
        self.result = None
        self.frame = None

    def start(self) -> bool:
        """Show the settings dialog. Return False if the user stops."""
        return self.ask_settings(None)

    def ask_settings(self, parent) -> bool:
        import wx

        from .kicad_io import selected_references
        from .ui import SettingsDialog

        while True:
            dialog = SettingsDialog(parent, self.board.name, [l.name for l in self.layers],
                                    self.overlay_names, self.settings,
                                    get_selection=lambda: selected_references(self.board))
            answer = dialog.ShowModal()
            if answer == wx.ID_OK:
                self.settings = dialog.settings()
                stored.save(self.key, self.settings)
            dialog.Destroy()
            if answer != wx.ID_OK:
                return False
            outcome = self.analyze(parent)
            if outcome != "retry":
                return outcome == "done"

    def analyze(self, parent) -> str:
        """Read the board and calculate. Return "done", "stopped", or "retry"."""
        from .analysis import analyze
        from .grid import Cancelled, TooManyCells
        from .kicad_io import read_board
        from .model import unfilled_on
        from .ui import ResultFrame, ask_unfilled, run_with_progress, show_error

        try:
            snapshot = run_with_progress(parent, "boardsurvey: reading the board",
                                         lambda p, c: read_board(self.board, p, c, self.settings))
            unfilled = unfilled_on(snapshot, self.settings.selected_layers(snapshot.layers))
            if unfilled:
                choice = ask_unfilled(parent, unfilled)
                if choice == "stop":
                    return "stopped"
                if choice == "refill":
                    def refill(progress, cancel):
                        progress(0.1, "Refilling the zones")
                        self.board.refill_zones()
                        return read_board(self.board, lambda f, t: progress(0.5 + f / 2, t), cancel,
                                          self.settings)

                    snapshot = run_with_progress(parent, "boardsurvey: refilling the zones", refill)
                else:
                    snapshot.warnings.append(
                        "These zones are not filled and have no copper in the analysis: "
                        + ", ".join(unfilled))
            result = run_with_progress(parent, "boardsurvey: calculating",
                                       lambda p, c: analyze(snapshot, self.settings, p, c))
        except Cancelled:
            return "stopped"
        except (ValueError, TooManyCells) as exc:
            show_error(parent, str(exc))
            return "retry"

        log.info("Analysis of %s: %d x %d cells, %.2f s", snapshot.name, result.grid.cols,
                 result.grid.rows, result.seconds)
        self.snapshot = snapshot
        self.result = result
        if self.frame is None:
            self.frame = ResultFrame(self, result)
            self.frame.Show()
        else:
            self.frame.show_result(result)
            self.frame.Raise()
        return "done"

    def export(self, kind: str, parent, index: Optional[int]) -> None:
        import wx

        from .export import write_csv, write_json
        from .model import default_output_stem
        from .render import save_png
        from .ui import save_dialog, show_error

        stem = default_output_stem(self.snapshot)
        path = save_dialog(parent, kind, stem.with_suffix("." + kind))
        if not path:
            return
        try:
            with wx.BusyCursor():
                if kind == "png":
                    save_png(self.result, path, index)
                else:
                    write_csv(self.result, path)
                    write_json(self.result, str(Path(path).with_suffix(".json")))
        except OSError as exc:  # ERR-8
            show_error(parent, f"Cannot write {exc.filename or path}:\n{exc.strerror or exc}")
            return
        parent.SetStatusText(f"Wrote {path}")

    def place_overlay(self, parent, index: Optional[int]) -> None:
        import wx

        from .overlay import place
        from .ui import show_error

        try:
            with wx.BusyCursor():
                place(self.board, self.result, self.settings.overlay_layer, self.key, index)
        except ValueError as exc:
            show_error(parent, str(exc))
            return
        except Exception as exc:
            log.exception("Cannot place the overlay")
            show_error(parent, f"Cannot place the overlay: {exc}\nRefer to the log file:\n{log_path()}")
            return
        parent.SetStatusText(f"Overlay placed on {self.settings.overlay_layer}. "
                             "Use Undo in KiCad to remove it.")

    def remove_overlay(self, parent) -> None:
        import wx

        from .overlay import remove
        from .ui import show_error

        try:
            with wx.BusyCursor():
                count = remove(self.board, self.key)
        except Exception as exc:
            log.exception("Cannot remove the overlay")
            show_error(parent, f"Cannot remove the overlay: {exc}\nRefer to the log file:\n{log_path()}")
            return
        parent.SetStatusText("Overlay removed." if count else "There is no boardsurvey overlay to remove.")


def run_gui(board, key: str) -> int:
    import wx

    app = wx.App(False)
    controller = Controller(board, key)
    if not controller.start():
        app.Destroy()
        return 0
    app.MainLoop()
    return 0


def main() -> int:
    log_file = configure_logging()
    log.info("boardsurvey %s started (Python %s)", __version__, sys.version.split()[0])

    try:
        version, board = connect()
        log.info("Connected to KiCad %s, board %s", version.full_version, board.name)
        key = board_key(board)
        try:
            import wx  # noqa: F401
        except ImportError:
            return run_headless(board, key)
        return run_gui(board, key)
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
