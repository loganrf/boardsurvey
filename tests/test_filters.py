"""Tests for the obstacles and filters (docs/SPEC.md, section 6.5) and the scale range (7.1)."""

import json
import math

import numpy as np
import pytest
from kipy.proto.board import board_types_pb2 as bt
from shapely.geometry import box

from boardsurvey import export, kicad_io, render
from boardsurvey.analysis import analyze
from boardsurvey.colormap import positions, scale_options, value_range
from boardsurvey.model import BoardSnapshot, FootprintInfo, Layer, Settings, exclude_patterns
from fake_kicad import (B, F, FakeBoard, footprint, mounting_hole, pad, rectangle_outline,
                        segment, zone)
from synthetic import rectangle_outline as outline

TWO_LAYERS = [Layer(F, "F.Cu"), Layer(B, "B.Cu")]
CELL = 1.5 * 1.5


def plane_board(**items):
    """30 mm x 30 mm, two layers. A zone fill covers all of F.Cu. B.Cu has no copper."""
    return BoardSnapshot("filters", TWO_LAYERS, edge_lines=outline(0, 0, 30, 30),
                         zones={F: [box(0, 0, 30, 30)]}, **items)


# ---------------------------------------------------------------------------
# Footprint filters (FIL-2)
# ---------------------------------------------------------------------------


def test_exclude_patterns():
    assert exclude_patterns(" h*, J5;MH1   tp? ,") == ["H*", "J5", "MH1", "TP?"]
    assert exclude_patterns("") == []


@pytest.mark.parametrize("info, settings, excluded", [
    (FootprintInfo("H1"), Settings(), True),  # Default pattern H*
    (FootprintInfo("h12"), Settings(), True),  # Case is not important
    (FootprintInfo("U1"), Settings(), False),
    (FootprintInfo("J5"), Settings(exclude_refs="J5, MH*"), True),
    (FootprintInfo("J50"), Settings(exclude_refs="J5"), False),
    (FootprintInfo("REF**", not_in_schematic=True), Settings(), True),
    (FootprintInfo("REF**", not_in_schematic=True), Settings(exclude_not_in_schematic=False), False),
    (FootprintInfo("TP1", exclude_from_bom=True), Settings(), False),
    (FootprintInfo("TP1", exclude_from_bom=True), Settings(exclude_not_in_bom=True), True),
    (FootprintInfo("R7", do_not_populate=True), Settings(exclude_dnp=True), True),
])
def test_footprint_filter(info, settings, excluded):
    assert settings.excludes(info) is excluded


def test_settings_validation_and_storage():
    assert Settings(mode="manual", range_min_pct=10, range_max_pct=40).validate() == []
    assert "minimum must be less" in Settings(mode="manual", range_min_pct=40,
                                               range_max_pct=40).validate()[0]
    assert "from 0 % to 10 %" in Settings(clip_pct=11).validate()[0]
    assert "through-hole" in Settings(tht_pads="keep").validate()[0]
    chosen = Settings(exclude_refs="H*, J5", exclude_dnp=True, tht_pads="obstacle", mode="manual",
                      clip_pct=2.5, range_min_pct=5, range_max_pct=45)
    assert Settings.from_dict(json.loads(json.dumps(chosen.to_dict()))) == chosen
    # Settings of version 0.2.0 have no filter values: the defaults apply.
    assert Settings.from_dict({"grid_mm": 1.0}).exclude_refs == "H*"
    assert Settings.from_dict({"exclude_dnp": "yes", "clip_pct": True}) == Settings()


# ---------------------------------------------------------------------------
# Obstacles in the calculation (FIL-6, section 6.4)
# ---------------------------------------------------------------------------


def test_at14_mounting_hole_is_not_part_of_the_scale():
    hole = box(6, 6, 12, 12)  # 4 x 4 cells
    board = plane_board(routing={B: [box(0, 0, 30, 1.5)]})
    normal = analyze(board, Settings(mode="normalized"))
    board.tht_pads = {F: [hole], B: [hole]}
    as_copper = analyze(board, Settings(mode="normalized"))
    as_obstacle = analyze(board, Settings(mode="normalized", tht_pads="obstacle"))

    assert np.nanmax(as_copper.utilization) == pytest.approx(1.0)
    assert np.nanmax(as_obstacle.utilization) == pytest.approx(np.nanmax(normal.utilization))
    assert not as_obstacle.in_result[4:8, 4:8].any()
    assert as_obstacle.statistics().cells == normal.statistics().cells - 16
    # The other cells do not change.
    keep = np.ones_like(normal.in_result)
    keep[4:8, 4:8] = False
    assert np.allclose(as_obstacle.utilization[keep], normal.utilization[keep])
    assert as_obstacle.obstacle_area == pytest.approx(2 * 36.0)
    assert as_obstacle.obstacles.area == pytest.approx(36.0)


def test_through_hole_pads_ignored_are_empty_board():
    board = plane_board(tht_pads={B: [box(0, 0, 1.5, 1.5)]})
    assert analyze(board, Settings()).utilization[0, 0] == pytest.approx(1.0)
    ignored = analyze(board, Settings(tht_pads="ignore"))
    assert ignored.utilization[0, 0] == pytest.approx(0.5)
    assert ignored.in_result[0, 0]


def test_at15_obstacle_on_one_layer():
    """An obstacle on F.Cu only: the cell keeps the available area of B.Cu."""
    board = plane_board(obstacles={F: [box(0, 0, 1.5, 1.5)]}, routing={B: [box(0, 0, 1.5, 0.75)]})
    result = analyze(board, Settings())
    assert result.available[:, 0, 0] == pytest.approx([0.0, CELL])
    assert result.utilization[0, 0] == pytest.approx(0.5)  # (0 + 1.125) / (0 + 2.25)
    assert math.isnan(result.layer_utilization(0)[0, 0])
    assert not result.mask(0)[0, 0] and result.mask(1)[0, 0]
    info = result.cell(0, 0)
    assert info.available == pytest.approx(CELL / 2)
    assert math.isnan(info.layers[0][1]) and info.layers[1] == ("B.Cu", pytest.approx(0.5))
    assert not result.partial[0, 0]  # Mean available area is 50 %.
    stats = result.statistics(0)
    assert stats.cells == result.statistics().cells - 1 and not math.isnan(stats.minimum)


def test_cell_that_is_mostly_obstacle_is_partial():
    blocked = box(0, 0, 1.5, 1.2)  # 80 % of the cell, on both layers
    board = plane_board(obstacles={F: [blocked], B: [blocked]})
    result = analyze(board, Settings())
    assert result.mean_available[0, 0] == pytest.approx(0.2 * CELL)
    assert result.partial[0, 0]
    assert not analyze(board, Settings(hide_partial=True)).shown[0, 0]


def test_copper_in_an_obstacle_does_not_count():
    """A track that goes through a mounting hole: only the part outside counts."""
    hole = box(0, 0, 1.5, 3)
    board = plane_board(obstacles={B: [hole]}, routing={B: [box(0, 2.0, 3.0, 2.25)]})
    result = analyze(board, Settings(layers=["B.Cu"]))
    assert result.copper[0, 1, 0] == 0.0
    assert result.layer_utilization(0)[1, 1] == pytest.approx(1.5 * 0.25 / CELL)


def test_outputs_with_obstacles(tmp_path):
    board = plane_board(obstacles={F: [box(0, 0, 1.5, 1.5)]}, excluded=["H1", "H2"])
    result = analyze(board, Settings(tht_pads="obstacle"))
    path = tmp_path / "out.csv"
    export.write_csv(result, path)
    first = path.read_text(encoding="utf-8").splitlines()[1].split(",")
    assert first[6] == f"{CELL / 2:.6f}"  # available_mm2: mean of the layers
    assert first[9] == ""  # F.Cu has no available area in this cell.
    data = export.summary(result)
    assert data["excluded_footprints"] == ["H1", "H2"]
    assert data["obstacle_area_mm2"] == pytest.approx(CELL)
    assert render.filters_text(result) == ("Obstacle footprints: H1, H2  |  "
                                           "Through-hole pads: obstacles")
    many = analyze(plane_board(excluded=[f"H{i}" for i in range(1, 12)]), Settings())
    assert render.filters_text(many).startswith("Obstacle footprints: H1, H2, H3, H4, H5, H6, H7, "
                                                "H8 and 3 more")
    image = render.report_image(result)
    assert image.width >= 900  # Wide enough for the text lines


# ---------------------------------------------------------------------------
# Scale range (section 7.1)
# ---------------------------------------------------------------------------


def test_outlier_clip():
    values = np.array([np.r_[np.linspace(0.1, 0.3, 96), [1.0, 1.0, 1.0, 1.0]]])
    mask = np.ones_like(values, dtype=bool)
    assert value_range(values, mask, "normalized") == (pytest.approx(0.1), 1.0)
    low, high = value_range(values, mask, "normalized", clip_pct=5.0)
    assert low == pytest.approx(np.percentile(values, 5))
    assert high == pytest.approx(np.percentile(values, 95))
    assert high < 0.31
    t = positions(values, mask, "normalized", clip_pct=5.0)
    assert t.max() == 1.0 and t.min() == 0.0  # Outliers get the end colors.


def test_manual_range():
    values = np.array([[0.05, 0.2, 0.35, 0.8]])
    mask = np.ones_like(values, dtype=bool)
    settings = Settings(mode="manual", range_min_pct=10, range_max_pct=30)
    options = scale_options(settings)
    assert value_range(values, mask, **options) == (0.1, 0.3)
    assert positions(values, mask, **options)[0].tolist() == pytest.approx([0.0, 0.5, 1.0, 1.0])
    # AT-16: a 75 % cell with a 60 % to 90 % range
    at16 = scale_options(Settings(mode="manual", range_min_pct=60, range_max_pct=90))
    assert positions(np.array([[0.75]]), np.array([[True]]), **at16)[0, 0] == pytest.approx(0.5)


def test_at16_legend_shows_cells_outside_the_range():
    board = plane_board(routing={B: [box(0, 0, 3, 3)]})
    manual = analyze(board, Settings(mode="manual", range_min_pct=60, range_max_pct=90))
    assert render.legend_labels(manual) == ("<= 60.0 %", "75.0 %", ">= 90.0 %")
    assert render.legend_labels(analyze(board, Settings())) == ("0.0 %", "50.0 %", "100.0 %")
    assert "Manual scale 60 % to 90 %" in render.settings_text(manual)
    clipped = analyze(board, Settings(mode="normalized", clip_pct=2))
    assert "2 % outliers ignored" in render.settings_text(clipped)


# ---------------------------------------------------------------------------
# Reading the footprints (FIL-1 to FIL-3)
# ---------------------------------------------------------------------------


def filter_board():
    smd = pad((20, 20), (2, 1), layers=(F,))
    copper_line = segment(F, (20, 25), (25, 25), 0.5)
    return FakeBoard(
        shapes=rectangle_outline(0, 0, 40, 30),
        zones=[zone({F: [([(0, 0), (40, 0), (40, 30), (0, 30)], [])]})],
        footprints=[
            mounting_hole("H2", (5, 5)),
            mounting_hole("H10", (35, 5)),
            footprint("U1", [smd, copper_line]),
            footprint("REF**", [pad((10, 20), (1, 1), layers=(F, B), pad_type=bt.PadType.PT_PTH,
                                    drill=(0.5, 0.5))], not_in_schematic=True),
            footprint("J1", [pad((30, 20), (1, 1), layers=(F, B), pad_type=bt.PadType.PT_PTH,
                                 drill=(0.5, 0.5))]),
        ],
    )


def area(items, layer):
    import shapely

    return shapely.union_all(items.get(layer, [])).area


def test_read_obstacle_footprints():
    board = filter_board()
    snapshot = kicad_io.read_board(board)
    assert snapshot.excluded == ["H2", "H10", "REF**"]
    assert area(snapshot.obstacles, F) == pytest.approx(36 + 36 + 1)
    assert area(snapshot.obstacles, B) == pytest.approx(36 + 36 + 1)
    assert area(snapshot.tht_pads, F) == pytest.approx(1.0)  # J1
    segment_area = 5 * 0.5 + math.pi * 0.0625
    assert area(snapshot.routing, F) == pytest.approx(2.0 + segment_area, rel=2e-3)  # U1
    pad_calls = [c for c in board.calls if isinstance(c, tuple)]
    # F.Cu: obstacle, through-hole, and other pads. B.Cu: no other (SMD) pads.
    assert len(pad_calls) == 3 + 2

    everything = kicad_io.read_board(filter_board(), settings=Settings(
        exclude_refs="", exclude_not_in_schematic=False))
    assert everything.excluded == [] and everything.obstacles == {}
    assert area(everything.tht_pads, F) == pytest.approx(36 + 36 + 1 + 1)

    chosen = kicad_io.read_board(filter_board(), settings=Settings(exclude_refs="U1",
                                                                   exclude_not_in_schematic=False))
    assert chosen.excluded == ["U1"]
    assert area(chosen.obstacles, F) == pytest.approx(2.0 + segment_area, rel=2e-3)
    assert F not in chosen.routing


def test_selected_references():
    board = filter_board()
    board.selection = [board.footprints[i] for i in (1, 4, 0)]
    assert kicad_io.selected_references(board) == ["H2", "H10", "J1"]


def test_read_and_analyze_with_mounting_holes():
    snapshot = kicad_io.read_board(filter_board())
    result = analyze(snapshot, Settings(layers=["F.Cu"], include_zones=False, mode="normalized"))
    assert result.excluded == ["H2", "H10", "REF**"]
    assert np.nanmax(result.utilization) < 1.0
