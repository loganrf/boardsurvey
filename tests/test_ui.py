"""Tests for the windows (docs/SPEC.md, section 9). They need wxPython and a display."""

import os
import sys

import pytest

wx = pytest.importorskip("wx")
if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
    pytest.skip("No display (use xvfb-run)", allow_module_level=True)

from shapely.geometry import box  # noqa: E402

from boardsurvey import ui  # noqa: E402
from boardsurvey.analysis import analyze  # noqa: E402
from boardsurvey.model import BoardSnapshot, Layer, Settings  # noqa: E402
from synthetic import rectangle_outline  # noqa: E402


@pytest.fixture(scope="module")
def wx_app():
    app = wx.App(False)
    yield app
    for window in wx.GetTopLevelWindows():
        window.Destroy()
    app.Destroy()


@pytest.fixture
def result():
    board = BoardSnapshot("demo.kicad_pcb", [Layer(0, "F.Cu"), Layer(2, "B.Cu")],
                          rectangle_outline(0, 0, 6, 4.5),
                          zones={0: [box(0, 0, 6, 4.5)]}, routing={2: [box(0, 0, 1.5, 1.5)]})
    return analyze(board, Settings())


class Controller:
    def __init__(self):
        self.calls = []

    def export(self, kind, parent, index):
        self.calls.append(("export", kind, index))

    def place_overlay(self, parent, index):
        self.calls.append(("place", index))

    def remove_overlay(self, parent):
        self.calls.append(("remove",))


def test_settings_dialog(wx_app):
    chosen = Settings(layers=["F.Cu", "B.Cu"], grid_mm=0.5, scale="viridis", mode="normalized",
                      include_zones=False, origin="grid", hide_partial=True, overlay_layer="Drawings",
                      exclude_refs="H*, J5", exclude_not_in_schematic=False, exclude_not_in_bom=True,
                      exclude_dnp=True, tht_pads="obstacle", clip_pct=2.5, range_min_pct=10,
                      range_max_pct=40)
    dialog = ui.SettingsDialog(None, "demo.kicad_pcb", ["F.Cu", "GND", "B.Cu"],
                               ["Eco2.User", "Drawings"], chosen)
    try:
        assert dialog.settings() == chosen
        assert dialog.clip.IsEnabled() and not dialog.range_min.IsEnabled()
        assert not dialog.use_selection.IsEnabled()  # No selection callback
        dialog._check_all(True)
        assert dialog.settings().layers is None  # All layers
        dialog._check_all(False)
        dialog._on_analyze(None)
        assert dialog.problem.GetLabel() == "Select one or more copper layers."
    finally:
        dialog.Destroy()


def test_manual_range_and_selection(wx_app):
    selections = [["H1", "J5", "MH2"], []]
    dialog = ui.SettingsDialog(None, "demo.kicad_pcb", ["F.Cu"], ["Eco2.User"], Settings(),
                               get_selection=lambda: selections.pop(0))
    try:
        dialog.mode.SetSelection(2)
        dialog._update_mode()
        assert dialog.range_max.IsEnabled() and not dialog.clip.IsEnabled()
        dialog.range_min.SetValue(50.0)
        dialog.range_max.SetValue(20.0)
        dialog._on_analyze(None)
        assert "minimum must be less" in dialog.problem.GetLabel()

        dialog.exclude.SetValue("H*, j5")
        dialog._on_use_selection(None)
        assert dialog.exclude.GetValue() == "H*, j5, H1, MH2"
        assert dialog.problem.GetLabel() == ""
        dialog._on_use_selection(None)  # Nothing is selected.
        assert "Select one or more footprints" in dialog.problem.GetLabel()
    finally:
        dialog.Destroy()


def test_result_window(wx_app, result):
    controller = Controller()
    frame = ui.ResultFrame(controller, result)
    try:
        frame.Show()
        assert frame.view.GetItems() == ["All selected layers", "F.Cu", "B.Cu"]
        assert "Overall: 54.2 %" in frame.stats.GetLabel()  # (27 + 2.25) / 54

        frame.view.SetSelection(2)
        frame._on_view(None)
        assert frame.index == 1
        assert "Overall: 8.3 %" in frame.stats.GetLabel()

        frame._on_hover((0, 0))
        assert "All selected layers 100.0 %" in frame.status.GetStatusText()
        assert "B.Cu 100.0 %" in frame.status.GetStatusText()
        frame._on_hover(None)
        assert frame.status.GetStatusText() == ""

        frame._on_png(None)
        frame._on_place(None)
        frame._on_remove(None)
        assert controller.calls == [("export", "png", 1), ("place", 1), ("remove",)]

        frame.show_result(analyze(result_snapshot(result), Settings(mode="normalized")))
        assert frame.view.GetStringSelection() == "B.Cu"  # The view stays the same.
    finally:
        frame.Destroy()


def result_snapshot(result):
    return BoardSnapshot(result.snapshot_name, list(result.layers), rectangle_outline(0, 0, 6, 4.5))


def test_pil_to_wx(wx_app, result):
    from boardsurvey.render import report_image

    image = report_image(result)
    converted = ui.pil_to_wx(image)
    assert (converted.GetWidth(), converted.GetHeight()) == image.size
