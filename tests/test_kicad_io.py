"""Tests for the board reader (kicad_io) with real kipy objects and a fake board."""

import math

import pytest
import shapely
from kipy.proto.board import board_types_pb2 as bt

from boardsurvey import kicad_io
from boardsurvey.analysis import analyze
from boardsurvey.grid import Cancelled
from boardsurvey.model import Settings
from fake_kicad import (B, BL, EDGE, F, IN1, IN2, FakeBoard, arc, arc_track, circle, footprint,
                        mounting_hole, pad, rectangle, rectangle_outline, segment, track, via, zone)

FOUR = (F, IN1, IN2, B)
CIRCLE_TOLERANCE = 2e-3  # A circle is a polygon with 64 sides.


def area(snapshot, layer, kind="routing"):
    return shapely.union_all(getattr(snapshot, kind).get(layer, [])).area


def test_layers_in_stack_order_with_user_names():
    board = FakeBoard(layers=(B, IN2, F, IN1), layer_names={IN1: "GND"})
    names = [layer.name for layer in kicad_io.copper_layers(board)]
    assert names == ["F.Cu", "GND", "In2.Cu", "B.Cu"]


def test_tracks_and_arc_tracks():
    board = FakeBoard(tracks=[
        track(F, (0, 0), (10, 0), 0.2),
        track(F, (0, 5), (10, 5), 0.2),
        track(B, (0, 0), (0, 10), 0.5),
        arc_track(B, (10, 0), (15, 5), (10, 10), 0.2),
    ])
    snapshot = kicad_io.read_board(board)
    track_area = 10 * 0.2 + math.pi * 0.01
    assert area(snapshot, F) == pytest.approx(2 * track_area, rel=CIRCLE_TOLERANCE)
    half_circle = math.pi * 5 * 0.2 + math.pi * 0.01
    assert area(snapshot, B) == pytest.approx(10 * 0.5 + math.pi * 0.0625 + half_circle,
                                              rel=CIRCLE_TOLERANCE)


def test_via_spans_and_padstack_modes():
    board = FakeBoard(layers=FOUR, vias=[
        via((0, 0), 1.0),                                   # Through via
        via((10, 0), 0.8, start=F, end=IN1),                # Blind via
        via((20, 0), 0.6, start=F, end=B, mode=bt.PadStackType.PST_FRONT_INNER_BACK,
            sizes={F: 0.6, IN1: 0.4, B: 0.5}),
        via((30, 0), 0.6, start=F, end=B, mode=bt.PadStackType.PST_CUSTOM,
            sizes={F: 0.6, IN1: 0.3, IN2: 0.35, B: 0.7}),
    ])
    snapshot = kicad_io.read_board(board)
    assert board.calls.count("check_padstack_presence_on_layers") == 1

    def disk(d):
        return math.pi * d * d / 4

    expected = {
        F: disk(1.0) + disk(0.8) + disk(0.6) + disk(0.6),
        IN1: disk(1.0) + disk(0.8) + disk(0.4) + disk(0.3),
        IN2: disk(1.0) + disk(0.4) + disk(0.35),
        B: disk(1.0) + disk(0.5) + disk(0.7),
    }
    for layer, value in expected.items():
        assert area(snapshot, layer) == pytest.approx(value, rel=CIRCLE_TOLERANCE), layer


def test_via_span_fallback_when_presence_check_fails():
    class OldBoard(FakeBoard):
        def check_padstack_presence_on_layers(self, items, layers):
            raise RuntimeError("not supported")

    board = OldBoard(layers=FOUR, vias=[via((0, 0), 1.0, start=IN1, end=B)])
    snapshot = kicad_io.read_board(board)
    assert F not in snapshot.routing
    assert area(snapshot, IN2) == pytest.approx(math.pi / 4, rel=CIRCLE_TOLERANCE)


def test_pads_and_npth_holes():
    board = FakeBoard(pads=[
        pad((5, 5), (2, 1), layers=(F,)),
        pad((5, 10), (1, 1), layers=(F, B), pad_type=bt.PadType.PT_PTH, drill=(0.5, 0.5)),
        pad((20, 20), (0, 0), layers=(), pad_type=bt.PadType.PT_NPTH, drill=(3.0, 3.0)),
        pad((30, 20), (0, 0), layers=(), pad_type=bt.PadType.PT_NPTH, drill=(3.0, 1.0),
            drill_shape=bt.DrillShape.DS_OBLONG, angle=90.0),
    ])
    snapshot = kicad_io.read_board(board)
    assert area(snapshot, F) == pytest.approx(2.0)  # SMD pad
    assert B not in snapshot.routing
    assert area(snapshot, F, "tht_pads") == pytest.approx(1.0)  # Through-hole pad (FIL-5)
    assert area(snapshot, B, "tht_pads") == pytest.approx(1.0)
    # One presence call for all pads. Then one call for each group of pads
    # (through-hole, other) that has copper on the layer: B.Cu has no SMD pad.
    assert board.calls.count("check_padstack_presence_on_layers") == 1
    assert [c for c in board.calls if isinstance(c, tuple)] == \
        [("get_pad_shapes_as_polygons", F)] * 2 + [("get_pad_shapes_as_polygons", B)]
    round_hole, slot = snapshot.npth_holes
    assert round_hole.area == pytest.approx(math.pi * 2.25, rel=CIRCLE_TOLERANCE)
    assert slot.bounds == pytest.approx((29.5, 18.5, 30.5, 21.5), abs=1e-6)


def test_zones_teardrops_rule_areas_and_unfilled_zones():
    square = [(0, 0), (10, 0), (10, 10), (0, 10)]
    hole = [(4, 4), (6, 4), (6, 6), (4, 6)]
    board = FakeBoard(zones=[
        zone({F: [(square, [hole])], B: [(square, [])]}, name="GND"),
        zone({F: [([(20, 0), (21, 0), (21, 1)], [])]}, zone_type=bt.ZoneType.ZT_TEARDROP),
        zone({F: [([(30, 0), (40, 0), (40, 10)], [])]}, zone_type=bt.ZoneType.ZT_RULE_AREA),
        zone({}, layers=[B], filled=False, name="VCC"),
        zone({}, layers=[B], filled=False),
    ])
    snapshot = kicad_io.read_board(board)
    assert area(snapshot, F, "zones") == pytest.approx(96.0)
    assert area(snapshot, B, "zones") == pytest.approx(100.0)
    assert area(snapshot, F) == pytest.approx(0.5)  # The teardrop is routing.
    assert snapshot.unfilled_zones == [("VCC", [B]), ("zone on B.Cu", [B])]


def test_graphic_shapes_on_copper_and_footprints():
    board = FakeBoard(
        shapes=[
            segment(F, (0, 0), (10, 0), 0.2),
            circle(F, (20, 20), 2.0, width=0.0, filled=True),
            rectangle(B, (0, 0), (4, 2), width=0.0, filled=True),
            rectangle(B, (10, 10), (14, 12), width=0.1, filled=False),
            *rectangle_outline(0, 0, 50, 40),
        ],
        footprints=[footprint("U1", [segment(B, (0, 30), (5, 30), 0.5),
                                     arc(EDGE, (60, 0), (65, 5), (60, 10))])],
    )
    snapshot = kicad_io.read_board(board)
    segment_area = 10 * 0.2 + math.pi * 0.01
    assert area(snapshot, F) == pytest.approx(segment_area + math.pi * 4, rel=CIRCLE_TOLERANCE)
    open_rectangle = 2 * (4 + 2) * 0.1 + (math.pi - 4) * 0.05 ** 2  # Ring with round corners
    footprint_line = 5 * 0.5 + math.pi * 0.0625
    assert area(snapshot, B) == pytest.approx(8 + open_rectangle + footprint_line, rel=5e-3)
    assert len(snapshot.edge_lines) == 5


def test_board_properties():
    board = FakeBoard(name="demo.kicad_pcb", project_dir="/work/demo")
    snapshot = kicad_io.read_board(board)
    assert snapshot.name == "demo.kicad_pcb"
    assert snapshot.grid_origin == (1.0, 1.0)
    assert (snapshot.board_file, snapshot.project_dir) == ("demo.kicad_pcb", "/work/demo")


def test_progress_and_cancel():
    seen = []
    kicad_io.read_board(FakeBoard(), progress=lambda f, text: seen.append(f))
    assert seen[0] == 0.0 and seen[-1] == 1.0 and seen == sorted(seen)
    with pytest.raises(Cancelled):
        kicad_io.read_board(FakeBoard(), cancel=lambda: True)


def test_read_and_analyze():
    board = FakeBoard(
        shapes=rectangle_outline(0, 0, 3, 3),
        zones=[zone({F: [([(0, 0), (3, 0), (3, 3), (0, 3)], [])]})],
    )
    result = analyze(kicad_io.read_board(board), Settings())
    assert result.utilization.ravel().tolist() == pytest.approx([0.5] * 4)
    assert BL.BL_Eco2_User in board.get_enabled_layers()


def test_pads_only_on_their_layers():
    """Regression (0.3.0): KiCad 10 gives a pad shape for each layer that it is asked for.

    The SMD pads of a footprint on the back must not be copper on F.Cu.
    """
    front = pad((5, 5), (2, 2), layers=(F,))
    back = pad((15, 5), (2, 2), layers=(B,))
    inner = pad((25, 5), (2, 2), layers=(F, B), pad_type=bt.PadType.PT_PTH, drill=(1.0, 1.0))
    hole = pad((35, 5), (3, 3), layers=(F, B), pad_type=bt.PadType.PT_NPTH, drill=(3.0, 3.0))
    board = FakeBoard(layers=FOUR, pads=[front, back, inner, hole])
    snapshot = kicad_io.read_board(board)
    assert area(snapshot, F) == pytest.approx(4.0)
    assert area(snapshot, B) == pytest.approx(4.0)
    assert IN1 not in snapshot.routing and IN2 not in snapshot.routing
    assert area(snapshot, F, "tht_pads") == area(snapshot, B, "tht_pads") == pytest.approx(4.0)
    assert IN1 not in snapshot.tht_pads  # Unconnected inner layers: no copper (FlashLayer)
    assert len(snapshot.npth_holes) == 1


def test_pad_layers_without_presence_call():
    class OldBoard(FakeBoard):
        def check_padstack_presence_on_layers(self, items, layers):
            raise RuntimeError("not supported")

    back = pad((15, 5), (2, 2), layers=(B,))
    hole = pad((35, 5), (3, 3), layers=(F, B), pad_type=bt.PadType.PT_NPTH, drill=(3.0, 3.0))
    snapshot = kicad_io.read_board(OldBoard(pads=[back, hole]))
    assert F not in snapshot.routing
    assert area(snapshot, B) == pytest.approx(4.0)
