"""Acceptance tests AT-1 to AT-7 and PRF-1 of docs/SPEC.md, and colormap tests."""

import math
import time

import numpy as np
import pytest
from shapely.geometry import box

from boardsurvey import geometry as G
from boardsurvey.analysis import analyze
from boardsurvey.colormap import SCALES, color, colors, positions, value_range
from boardsurvey.grid import Cancelled
from boardsurvey.model import BoardSnapshot, Layer, Settings, unfilled_on
from synthetic import rectangle_outline, reference_board

F, B = 0, 2
TWO_LAYERS = [Layer(F, "F.Cu"), Layer(B, "B.Cu")]


def plane_board():
    """AT-1: 30 mm x 30 mm, a zone on all of F.Cu (0.5 mm from the edge), nothing on B.Cu."""
    return BoardSnapshot("at1.kicad_pcb", TWO_LAYERS, edge_lines=rectangle_outline(0, 0, 30, 30),
                         zones={F: [box(0.5, 0.5, 29.5, 29.5)]})


def interior(values):
    return values[1:-1, 1:-1]


def test_at1_plane_on_one_of_two_layers_gives_50_percent():
    result = analyze(plane_board(), Settings())
    assert (result.grid.cols, result.grid.rows) == (20, 20)
    assert interior(result.utilization) == pytest.approx(0.5, abs=0.005)


def test_at2_single_layer_selection():
    board = plane_board()
    assert interior(analyze(board, Settings(layers=["F.Cu"])).utilization) == pytest.approx(1.0)
    assert np.nanmax(analyze(board, Settings(layers=["B.Cu"])).utilization) == 0.0


def test_at3_track_on_zone_counts_one_time():
    board = plane_board()
    before = analyze(board, Settings()).utilization
    board.routing = {F: G.segments([(1, 5)], [(29, 5)], [0.3])}
    after = analyze(board, Settings()).utilization
    assert interior(after) == pytest.approx(interior(before))


def test_at4_track_through_cell_center():
    board = BoardSnapshot("at4", [Layer(F, "F.Cu")], edge_lines=rectangle_outline(0, 0, 3, 3),
                          routing={F: G.segments([(-1, 0.75)], [(4, 0.75)], [0.2])})
    result = analyze(board, Settings())
    assert result.utilization[0, 0] * 100 == pytest.approx(0.2 * 1.5 / 2.25 * 100, abs=0.5)
    assert result.utilization[0, 0] * 100 == pytest.approx(13.333, abs=0.01)


def test_at5_half_cell_is_not_partial():
    board = BoardSnapshot("at5", [Layer(F, "F.Cu")], edge_lines=rectangle_outline(0, 0, 3.75, 3))
    result = analyze(board, Settings())
    assert result.board_area[0, 2] == pytest.approx(1.125)
    assert result.mean_available[0, 2] == pytest.approx(1.125)
    assert not result.partial.any()


def test_partial_cells_and_hide_partial():
    board = BoardSnapshot("p", [Layer(F, "F.Cu")], edge_lines=rectangle_outline(0, 0, 3.3, 3),
                          zones={F: [box(0, 0, 3.3, 3)]})
    result = analyze(board, Settings())
    assert result.partial[:, 2].all() and not result.partial[:, :2].any()
    assert result.statistics().cells == 6
    hidden = analyze(board, Settings(hide_partial=True))
    assert hidden.statistics().cells == 4
    assert not hidden.shown[:, 2].any()


def test_at6_normalized_mode_colors():
    values = np.array([[0.2, 0.4, 0.6]])
    mask = np.ones_like(values, dtype=bool)
    t = positions(values, mask, "normalized")
    assert t[0].tolist() == pytest.approx([0.0, 0.5, 1.0])
    rgb = colors(t, "red-green")[0].tolist()
    assert rgb == [list(SCALES["red-green"][0]), list(SCALES["red-green"][1]),
                   list(SCALES["red-green"][2])]  # green, yellow, red
    assert value_range(values, mask, "normalized") == (0.2, 0.6)


def test_at7_absolute_mode_positions():
    values = np.array([[0.2, 0.6]])
    t = positions(values, np.ones_like(values, dtype=bool), "absolute")
    assert t[0].tolist() == pytest.approx([0.2, 0.6])


def test_normalized_with_equal_values():
    values = np.array([[0.3, 0.3]])
    assert positions(values, np.ones_like(values, dtype=bool), "normalized").tolist() == [[0.0, 0.0]]


def test_linear_interpolation_between_stops():
    assert color(0.25, "grayscale") == (0xC0, 0xC0, 0xC0)
    low, high = SCALES["viridis"][0], SCALES["viridis"][2]
    assert color(0.0, "viridis") == low and color(1.0, "viridis") == high


def test_zones_can_be_excluded():
    board = plane_board()
    board.routing = {F: [box(5, 5, 6.5, 6.5)]}
    result = analyze(board, Settings(include_zones=False))
    assert np.nansum(result.copper) == pytest.approx(1.5 * 1.5)


def test_copper_outside_the_board_does_not_count():
    board = BoardSnapshot("o", [Layer(F, "F.Cu")], edge_lines=rectangle_outline(0, 0, 3, 3),
                          routing={F: [box(-5, -5, 8, 8)]})
    result = analyze(board, Settings())
    assert np.nanmax(result.utilization) == pytest.approx(1.0)
    assert result.copper.sum() == pytest.approx(9.0)


def test_statistics_and_cell_info():
    board = BoardSnapshot("s", [Layer(F, "F.Cu")], edge_lines=rectangle_outline(0, 0, 3, 3),
                          routing={F: [box(0, 0, 1.5, 1.5), box(1.5, 0, 3, 0.75)]})
    result = analyze(board, Settings())
    stats = result.statistics()
    assert stats.cells == 4
    assert (stats.minimum, stats.maximum) == (0.0, 1.0)
    assert stats.mean == pytest.approx(0.375)
    assert stats.overall == pytest.approx((2.25 + 1.125) / 9)
    assert stats.top[:2] == [(0, 0, 1.0), (0, 1, pytest.approx(0.5))]
    info = result.cell(0, 1)
    assert info.layers == [("F.Cu", pytest.approx(0.5))]
    assert info.bounds == (1.5, 0.0, 3.0, 1.5)
    assert result.cell(5, 5) is None


def test_bad_settings():
    with pytest.raises(ValueError, match="grid size"):
        analyze(plane_board(), Settings(grid_mm=0.01))
    with pytest.raises(ValueError, match="Select one or more"):
        analyze(plane_board(), Settings(layers=["In7.Cu"]))


def test_cancel():
    with pytest.raises(Cancelled):
        analyze(plane_board(), Settings(), cancel=lambda: True)


def test_unfilled_zones_on_selected_layers():
    board = plane_board()
    board.unfilled_zones = [("GND", [B]), ("VCC", [F])]
    assert unfilled_on(board, [TWO_LAYERS[1]]) == ["GND"]


def test_settings_round_trip_and_bad_values():
    settings = Settings(layers=["F.Cu"], grid_mm=0.5, scale="viridis", mode="normalized")
    assert Settings.from_dict(settings.to_dict()) == settings
    repaired = Settings.from_dict({"grid_mm": "x", "scale": 3, "layers": "F.Cu", "unknown": 1})
    assert repaired == Settings()


def test_prf1_reference_board_is_fast_enough():
    board = reference_board()
    started = time.perf_counter()
    result = analyze(board, Settings())
    elapsed = time.perf_counter() - started
    assert (result.grid.cols, result.grid.rows) == (67, 54)
    assert elapsed < 10.0, f"PRF-1: {elapsed:.1f} s"
    assert 0.3 < result.statistics().overall < 0.5
