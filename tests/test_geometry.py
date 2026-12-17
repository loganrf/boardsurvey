"""Tests for geometry.py, outline.py, and grid.py."""

import math

import numpy as np
import pytest
import shapely
from shapely.geometry import LineString, Polygon, box

from boardsurvey import geometry as G
from boardsurvey.grid import Cancelled, TooManyCells, cell_areas, make_grid
from boardsurvey.outline import board_region
from synthetic import rectangle_outline


# geometry.py -----------------------------------------------------------------

def test_arc_points_keep_end_points_and_follow_mid():
    start, mid, end = (1.0, 0.0), (0.0, 1.0), (-1.0, 0.0)
    points = G.arc_points(start, mid, end)
    assert points[0] == start and points[-1] == end
    assert all(y >= -1e-12 for _, y in points)  # The arc goes through the mid point (y > 0).
    for x, y in points:
        assert math.hypot(x, y) == pytest.approx(1.0, abs=1e-9)


def test_arc_points_other_direction():
    points = G.arc_points((1.0, 0.0), (0.0, -1.0), (-1.0, 0.0))
    assert all(y <= 1e-12 for _, y in points)


def test_arc_points_tolerance():
    points = G.arc_points((10.0, 0.0), (0.0, 10.0), (-10.0, 0.0), tolerance=0.001)
    for a, b in zip(points, points[1:]):
        mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        assert 10.0 - math.hypot(*mid) <= 0.001 + 1e-9


def test_arc_points_collinear_is_a_segment():
    assert G.arc_points((0, 0), (1, 1), (2, 2)) == [(0, 0), (2, 2)]


def test_stroke_area_has_round_ends():
    area = G.stroke([(0, 0), (10, 0)], 0.2).area
    assert area == pytest.approx(10 * 0.2 + math.pi * 0.01, rel=1e-3)
    assert G.stroke([(0, 0), (10, 0)], 0).is_empty


# A circle is a polygon with 64 sides. Its area is 0.16 % less than a true circle.
CIRCLE_TOLERANCE = 2e-3


def test_zero_length_stroke_is_a_disk():
    area = G.stroke([(1, 1), (1, 1)], 0.5).area
    assert area == pytest.approx(math.pi * 0.0625, rel=CIRCLE_TOLERANCE)


def test_vectorized_segments_and_disks():
    segments = G.segments([(0, 0), (0, 1)], [(5, 0), (0, 4)], [0.2, 0.4])
    expected = [5 * 0.2 + math.pi * 0.01, 3 * 0.4 + math.pi * 0.04]
    assert [s.area for s in segments] == pytest.approx(expected, rel=CIRCLE_TOLERANCE)
    disks = G.disks([(0, 0)], [1.0])
    assert disks[0].area == pytest.approx(math.pi * 0.25, rel=CIRCLE_TOLERANCE)


def test_oblong_orientation():
    horizontal = G.oblong((0, 0), 3.0, 1.0, 0.0)
    vertical = G.oblong((0, 0), 1.0, 3.0, 0.0)
    rotated = G.oblong((0, 0), 3.0, 1.0, 90.0)
    assert horizontal.bounds == pytest.approx((-1.5, -0.5, 1.5, 0.5), abs=1e-6)
    assert vertical.bounds == pytest.approx((-0.5, -1.5, 0.5, 1.5), abs=1e-6)
    assert rotated.bounds == pytest.approx((-0.5, -1.5, 0.5, 1.5), abs=1e-6)


def test_polygonal_repairs_fractured_zone_fill():
    # KiCad zone fills are "fractured": a zero-width bridge joins the hole to the outline.
    fractured = Polygon([(0, 0), (10, 0), (10, 10), (0, 10), (0, 5), (4, 5), (4, 6), (6, 6),
                         (6, 4), (4, 4), (4, 5), (0, 5)])
    repaired = G.polygonal(fractured)
    assert repaired.is_valid
    assert repaired.area == pytest.approx(100 - 4)


# outline.py ------------------------------------------------------------------

def test_rectangle_outline():
    region, warnings = board_region(rectangle_outline(0, 0, 30, 20))
    assert region.area == pytest.approx(600)
    assert warnings == []


def test_cutout_and_island_use_even_odd_rule():
    lines = (rectangle_outline(0, 0, 30, 30) + rectangle_outline(5, 5, 25, 25)
             + rectangle_outline(10, 10, 20, 20))
    region, _ = board_region(lines)
    assert region.area == pytest.approx(900 - 400 + 100)


def test_circle_cutout_and_npth_hole():
    lines = rectangle_outline(0, 0, 30, 30) + [LineString(G.circle_points((15, 15), 5))]
    region, _ = board_region(lines, npth_holes=[G.circle((3, 3), 1)])
    expected = 900 - G.circle((15, 15), 5).area - G.circle((3, 3), 1).area
    assert region.area == pytest.approx(expected)


def test_open_outline_uses_copper_bounding_box():
    lines = rectangle_outline(0, 0, 30, 30)[:3]  # One side is missing.
    region, warnings = board_region(lines, fallback=box(2, 2, 8, 9))
    assert region.bounds == (2, 2, 8, 9)
    assert any("not closed" in w for w in warnings)


def test_extra_open_line_gives_a_warning():
    lines = rectangle_outline(0, 0, 30, 30) + [LineString([(40, 0), (50, 0)])]
    region, warnings = board_region(lines)
    assert region.area == pytest.approx(900)
    assert any("not part of a closed outline" in w for w in warnings)


def test_no_outline_and_no_copper():
    region, warnings = board_region([])
    assert region.is_empty and warnings


# grid.py ---------------------------------------------------------------------

def test_grid_from_board_corner():
    grid = make_grid((2.0, 3.0, 12.0, 9.0), 1.5)
    assert (grid.x0, grid.y0, grid.cols, grid.rows) == (2.0, 3.0, 7, 4)


def test_grid_aligned_to_origin():
    grid = make_grid((2.0, 3.0, 12.0, 9.0), 1.5, origin=(0.0, 0.0))
    assert grid.x0 == pytest.approx(1.5) and grid.y0 == pytest.approx(3.0)
    assert grid.x0 <= 2.0 and grid.x0 + grid.cols * 1.5 >= 12.0
    assert grid.y0 + grid.rows * 1.5 >= 9.0


def test_grid_cell_lookup():
    grid = make_grid((0, 0, 10, 10), 2.0)
    assert grid.cell_at(3.0, 5.0) == (2, 1)
    assert grid.cell_at(-1, 0) is None
    assert grid.cell_bounds(2, 1) == (2.0, 4.0, 4.0, 6.0)


def test_too_many_cells():
    with pytest.raises(TooManyCells, match="1,000,000"):
        make_grid((0, 0, 500, 500), 0.1)


@pytest.mark.parametrize("size", [1.5, 1.3, 0.7])
def test_cell_areas_match_exact_intersections(size):
    geometry = (box(0, 0, 30, 30).difference(G.circle((15, 15), 5))
                .union(G.stroke([(-2, 3), (33, 28)], 0.3)).intersection(box(0, 0, 30, 30)))
    grid = make_grid(geometry.bounds, size)
    areas = cell_areas(geometry, grid)
    exact = np.array([[shapely.intersection(geometry, box(*grid.cell_bounds(r, c))).area
                       for c in range(grid.cols)] for r in range(grid.rows)])
    assert np.abs(areas - exact).max() < 1e-9
    assert areas.sum() == pytest.approx(geometry.area)


def test_cell_areas_of_empty_geometry():
    grid = make_grid((0, 0, 3, 3), 1.0)
    assert cell_areas(Polygon(), grid).sum() == 0


def test_cell_areas_cancel():
    grid = make_grid((0, 0, 10, 10), 1.0)
    with pytest.raises(Cancelled):
        cell_areas(box(0, 0, 10, 10), grid, cancel=lambda: True)
