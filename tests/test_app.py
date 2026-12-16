"""Tests for the start-up and error handling of the plugin (docs/SPEC.md, section 10)."""

import sys
import types

import pytest

from boardsurvey import app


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
    return shown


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


def test_connected(monkeypatch, no_window):
    board = types.SimpleNamespace(
        name="demo.kicad_pcb",
        get_copper_layer_count=lambda: 4,
        get_enabled_layers=lambda: (_ for _ in ()).throw(RuntimeError("old API")),
    )
    install_fake_kipy(monkeypatch, version=FakeVersion(10, 0), board=board)
    assert app.main() == 0
    text, error = no_window[0]
    assert not error
    assert "demo.kicad_pcb" in text
    assert "Copper layers: 4" in text


def test_unexpected_error_points_to_log(monkeypatch, no_window, tmp_path):
    install_fake_kipy(monkeypatch, version=FakeVersion(10, 0))
    monkeypatch.setattr(app, "connect", lambda: 1 / 0)
    assert app.main() == 1
    text, error = no_window[0]
    assert error
    assert str(tmp_path / "boardsurvey.log") in text
    assert "ZeroDivisionError" in (tmp_path / "boardsurvey.log").read_text()
