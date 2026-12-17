"""Tests for the outputs: report image, overlay image, CSV, JSON, settings and overlay placement."""

import csv
import io
import json
from datetime import datetime

import numpy as np
import pytest
from PIL import Image
from shapely.geometry import box

from boardsurvey import export, overlay, render, settings
from boardsurvey.analysis import analyze
from boardsurvey.model import BoardSnapshot, Layer, Settings
from fake_kicad import BL, FakeBoard
from synthetic import rectangle_outline

F, B = 0, 2


@pytest.fixture
def result():
    """A 6 mm x 4.5 mm board with a 1.5 mm grid (4 x 3 cells) and a hole in the middle."""
    edge = rectangle_outline(0, 0, 6, 4.5) + rectangle_outline(2.5, 1.75, 3.5, 2.75)
    board = BoardSnapshot("demo.kicad_pcb", [Layer(F, "F.Cu"), Layer(B, "B.Cu")], edge,
                          routing={F: [box(0, 0, 3, 1.5)]}, zones={B: [box(0, 0, 6, 4.5)]})
    return analyze(board, Settings())


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path / "config")
    return tmp_path / "config"


def test_report_image(result, tmp_path):
    image = render.report_image(result, when=datetime(2026, 12, 17, 9, 30))
    assert image.mode == "RGB"
    assert max(image.size) <= 1600
    path = tmp_path / "report.png"
    render.save_png(result, path, index=0)
    assert Image.open(path).size[0] > 400


def test_report_text():
    edge = rectangle_outline(0, 0, 3, 3)
    empty = analyze(BoardSnapshot("e", [Layer(F, "F.Cu")], edge), Settings(mode="normalized"))
    assert render.legend_labels(empty) == ("0.0 %", "0.0 %", "0.0 %")
    assert "Normalized scale" in render.settings_text(empty)
    assert render.percent(float("nan")) == "n/a"


def test_overlay_image_size_scale_and_alpha(result):
    picture = render.overlay_image(result)
    image = Image.open(io.BytesIO(picture.png))
    assert image.mode == "RGBA"
    assert picture.pixels_per_cell >= render.OVERLAY_MIN_PX
    assert picture.size_px == image.size == (4 * picture.pixels_per_cell, 3 * picture.pixels_per_cell)
    assert image.info["dpi"] == pytest.approx((render.OVERLAY_PPI, render.OVERLAY_PPI), abs=0.01)
    natural_width_mm = image.width / render.OVERLAY_PPI * 25.4
    assert natural_width_mm * picture.scale == pytest.approx(6.0)
    assert picture.center_mm == (3.0, 2.25)
    alpha = np.asarray(image.getchannel("A"))
    assert alpha[2, 2] == round(255 * render.OVERLAY_ALPHA)
    center = (image.height // 2, image.width // 2)
    assert alpha[center] == 0  # The hole in the board


def test_overlay_image_limit_for_large_grids():
    board = BoardSnapshot("big", [Layer(F, "F.Cu")], rectangle_outline(0, 0, 900, 30) + rectangle_outline(100, 10, 101, 11))
    picture = render.overlay_image(analyze(board, Settings(grid_mm=0.5)))
    assert max(picture.size_px) <= render.OVERLAY_MAX_SIDE
    assert picture.pixels_per_cell == 2


def test_csv(result, tmp_path):
    path = tmp_path / "out.csv"
    rows = export.write_csv(result, path)
    with open(path, newline="", encoding="utf-8") as f:
        table = list(csv.reader(f))
    assert table[0] == ["col", "row", "x_min_mm", "y_min_mm", "x_max_mm", "y_max_mm",
                        "available_mm2", "partial", "utilization_pct", "F.Cu_pct", "B.Cu_pct"]
    assert rows == len(table) - 1 == 12
    first = dict(zip(table[0], table[1]))
    assert first["utilization_pct"] == "100.000"
    assert (first["F.Cu_pct"], first["B.Cu_pct"]) == ("100.000", "100.000")
    assert first["available_mm2"] == "2.250000"


def test_json(result, tmp_path):
    path = tmp_path / "out.json"
    export.write_json(result, path, when=datetime(2026, 12, 17, 9, 30))
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["date"] == "2026-12-17T09:30:00"
    assert data["layers"] == ["F.Cu", "B.Cu"]
    assert data["grid"] == {"x0_mm": 0.0, "y0_mm": 0.0, "size_mm": 1.5, "cols": 4, "rows": 3}
    assert data["per_layer"]["B.Cu"]["overall_pct"] == 100.0
    assert data["combined"]["cells"] == 12


def test_settings_storage(config):
    assert settings.load("board-a") == Settings()
    chosen = Settings(layers=["B.Cu"], grid_mm=2.0, overlay_layer="User.1")
    settings.save("board-a", chosen)
    settings.save_value("other", 1)
    assert settings.load("board-a") == chosen
    assert settings.load("board-b") == Settings()
    assert settings.load_value("other") == 1
    (config / "settings.json").write_text("not json", encoding="utf-8")
    assert settings.load("board-a") == Settings()


def test_overlay_place_replace_and_remove(result, config):
    board = FakeBoard(layer_names={BL.BL_Dwgs_User: "Drawings"})
    assert [name for _, name, _ in overlay.overlay_layers(board)] == ["Eco2.User", "Dwgs.User"]
    first = overlay.place(board, result, "Eco2.User", "key")
    second = overlay.place(board, result, "Drawings", "key", index=1)
    assert first != second
    assert [image.id.value for image in board.reference_images] == [second]
    image = board.reference_images[0]
    assert image.layer == BL.BL_Dwgs_User
    assert (image.position.x, image.position.y) == (3_000_000, 2_250_000)
    assert board.open_commits == 0
    assert overlay.remove(board, "key") == 1
    assert board.reference_images == []
    assert overlay.remove(board, "key") == 0


def test_overlay_keeps_other_images(result, config):
    board = FakeBoard()
    overlay.place(board, result, "Eco2.User", "key")
    other = overlay.place(board, result, "Eco2.User", "other-board")
    overlay.place(board, result, "Eco2.User", "key")
    assert other in [image.id.value for image in board.reference_images]
    assert len(board.reference_images) == 2


def test_overlay_errors(result, config):
    board = FakeBoard()
    with pytest.raises(ValueError, match="not enabled"):
        overlay.place(board, result, "User.9", "key")

    class Failing(FakeBoard):
        def create_items(self, items):
            raise RuntimeError("KiCad is busy")

    failing = Failing()
    with pytest.raises(RuntimeError):
        overlay.place(failing, result, "Eco2.User", "key")
    assert "drop_commit" in failing.calls and failing.open_commits == 0
