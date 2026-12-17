"""Tests for the start-up and error handling of the plugin (docs/SPEC.md, section 10)."""

import sys
import types

import pytest

from boardsurvey import app, settings
from fake_kicad import F, FakeBoard, rectangle_outline, zone


class FakeConnectionError(Exception):
    pass


class FakeApiError(Exception):
    pass


class FakeVersion:
    def __init__(self, major, minor):
        self.major, self.minor, self.patch = major, minor, 0
        self.full_version = f"{major}.{minor}.0"


def install_fake_kipy(monkeypatch, *, version=None, board=None, connect_error=False):
    class KiCad:
        def __init__(self, client_name=None):
            pass

        def get_version(self):
            if connect_error:
                raise FakeConnectionError("no socket")
            return version

        def get_board(self):
            if board is None:
                raise FakeApiError("no board")
            return board

    kipy = types.ModuleType("kipy")
    kipy.KiCad = KiCad
    errors = types.ModuleType("kipy.errors")
    errors.ApiError = FakeApiError
    errors.ConnectionError = FakeConnectionError
    monkeypatch.setitem(sys.modules, "kipy", kipy)
    monkeypatch.setitem(sys.modules, "kipy.errors", errors)


@pytest.fixture(autouse=True)
def no_window(monkeypatch, tmp_path):
    shown = []
    monkeypatch.setattr(app, "show_message", lambda text, error=False: shown.append((text, error)))
    monkeypatch.setattr(app, "config_dir", lambda: tmp_path)
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path)
    yield shown
    for handler in list(app.log.handlers):
        app.log.removeHandler(handler)
        handler.close()


def test_no_connection(monkeypatch, no_window):
    install_fake_kipy(monkeypatch, connect_error=True)
    assert app.main() == 1
    assert no_window == [("Cannot connect to KiCad. Turn on the API server in Preferences > Plugins.", True)]


def test_old_kicad(monkeypatch, no_window):
    install_fake_kipy(monkeypatch, version=FakeVersion(9, 0))
    assert app.main() == 1
    assert "KiCad 10.0 or later" in no_window[0][0]


def test_no_board(monkeypatch, no_window):
    install_fake_kipy(monkeypatch, version=FakeVersion(10, 0))
    assert app.main() == 1
    assert no_window == [("Open a board in the PCB Editor, then try again.", True)]


def test_window_when_wx_is_available(monkeypatch, no_window):
    board = FakeBoard(name="demo.kicad_pcb", project_dir="/work/demo")
    install_fake_kipy(monkeypatch, version=FakeVersion(10, 0), board=board)
    monkeypatch.setitem(sys.modules, "wx", types.ModuleType("wx"))
    calls = []
    monkeypatch.setattr(app, "run_gui", lambda b, key: calls.append((b, key)) or 0)
    assert app.main() == 0
    assert calls == [(board, "/work/demo/demo.kicad_pcb")]
    assert no_window == []


def test_files_without_wx(monkeypatch, no_window, tmp_path):
    board = FakeBoard(name="demo.kicad_pcb", project_dir=str(tmp_path),
                      shapes=rectangle_outline(0, 0, 3, 3),
                      zones=[zone({F: [([(0, 0), (3, 0), (3, 3), (0, 3)], [])]})])
    monkeypatch.setattr(app, "connect", lambda: (FakeVersion(10, 0), board))
    monkeypatch.setitem(sys.modules, "wx", None)  # "import wx" fails.
    settings.save(app.board_key(board), settings.Settings(layers=["F.Cu"]))
    assert app.main() == 0
    assert (tmp_path / "demo-boardsurvey.png").exists()
    lines = (tmp_path / "demo-boardsurvey.csv").read_text(encoding="utf-8").splitlines()
    assert lines[0].endswith("utilization_pct,F.Cu_pct")
    assert len(lines) == 5


def test_board_key():
    assert app.board_key(FakeBoard(name="a.kicad_pcb", project_dir="/p")) == "/p/a.kicad_pcb"
    assert app.board_key(FakeBoard(name="/abs/a.kicad_pcb", project_dir="/p")) == "/abs/a.kicad_pcb"
    assert app.board_key(types.SimpleNamespace(name="b.kicad_pcb")) == "b.kicad_pcb"


def test_unexpected_error_points_to_log(monkeypatch, no_window, tmp_path):
    install_fake_kipy(monkeypatch, version=FakeVersion(10, 0))
    monkeypatch.setattr(app, "connect", lambda: 1 / 0)
    assert app.main() == 1
    text, error = no_window[0]
    assert error
    assert str(tmp_path / "boardsurvey.log") in text
    assert "ZeroDivisionError" in (tmp_path / "boardsurvey.log").read_text()
