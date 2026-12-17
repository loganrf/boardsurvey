"""Analysis grid and cell areas (docs/SPEC.md, section 6.2)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

import numpy as np
import shapely
from shapely.geometry.base import BaseGeometry

from .model import MAX_CELLS

Cancel = Callable[[], bool]


# A row piece with this number of cells or less is cut into cells in one call.
LEAF_CELLS = 8
FULL_TOLERANCE = 1e-9  # mm


class TooManyCells(ValueError):
    pass


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Grid:
    x0: float  # Left edge of column 0, mm
    y0: float  # Top edge of row 0, mm (the Y axis goes down)
    size: float  # Grid size, mm
    cols: int
    rows: int

    @property
    def cell_area(self) -> float:
        return self.size * self.size

    @property
    def bounds(self) -> Tuple[float, float, float, float]:
        return (self.x0, self.y0, self.x0 + self.cols * self.size, self.y0 + self.rows * self.size)

    def cell_bounds(self, row: int, col: int) -> Tuple[float, float, float, float]:
        x = self.x0 + col * self.size
        y = self.y0 + row * self.size
        return (x, y, x + self.size, y + self.size)

    def cell_at(self, x: float, y: float) -> Optional[Tuple[int, int]]:
        col = int(math.floor((x - self.x0) / self.size))
        row = int(math.floor((y - self.y0) / self.size))
        if 0 <= col < self.cols and 0 <= row < self.rows:
            return row, col
        return None


def make_grid(bounds: Tuple[float, float, float, float], size: float,
              origin: Optional[Tuple[float, float]] = None) -> Grid:
    """Return the grid that covers ``bounds`` (CAL-5).

    Without ``origin``, the grid starts at the top-left corner of the bounds.
    With ``origin`` (the KiCad grid origin), a grid line goes through it.
    """
    minx, miny, maxx, maxy = bounds
    if origin is None:
        x0, y0 = minx, miny
    else:
        ox, oy = origin
        x0 = ox - math.ceil((ox - minx) / size - 1e-9) * size
        y0 = oy - math.ceil((oy - miny) / size - 1e-9) * size
    cols = max(1, int(math.ceil((maxx - x0) / size - 1e-9)))
    rows = max(1, int(math.ceil((maxy - y0) / size - 1e-9)))
    if cols * rows > MAX_CELLS:
        raise TooManyCells(
            f"A grid size of {size:g} mm makes {cols * rows:,} cells. "
            f"The maximum is {MAX_CELLS:,}. Use a larger grid size."
        )
    return Grid(x0, y0, size, cols, rows)


def cell_areas(geometry: BaseGeometry, grid: Grid, cancel: Optional[Cancel] = None) -> np.ndarray:
    """Return the area of ``geometry`` in each cell, as an array (rows, cols) in mm².

    The function cuts the geometry in two halves again and again (along the
    longer side of the cell range) until each piece covers a few cells. Each
    cut then works on a smaller piece. This is much faster than one
    intersection of the full geometry with each row or cell.

    shapely.intersection is used, not shapely.clip_by_rect: clip_by_rect can
    return invalid polygons when a hole crosses the rectangle, and the areas
    of later cuts are then wrong.
    """
    areas = np.zeros((grid.rows, grid.cols), dtype=float)
    if geometry is None or geometry.is_empty:
        return areas

    size = grid.size
    minx, miny, maxx, maxy = geometry.bounds
    r0 = max(0, int(math.floor((miny - grid.y0) / size)))
    r1 = min(grid.rows, int(math.floor((maxy - grid.y0) / size)) + 1)
    c0 = max(0, int(math.floor((minx - grid.x0) / size)))
    c1 = min(grid.cols, int(math.floor((maxx - grid.x0) / size)) + 1)
    if r0 >= r1 or c0 >= c1:
        return areas

    def x(col: int) -> float:
        return grid.x0 + col * size

    def y(row: int) -> float:
        return grid.y0 + row * size

    def fill(geom: BaseGeometry, r0: int, r1: int, c0: int, c1: int) -> None:
        if cancel is not None and cancel():
            raise Cancelled()
        if geom.is_empty:
            return
        rows, cols = r1 - r0, c1 - c0
        # A geometry that fills all of this block: all the cells are full.
        block_area = rows * cols * size * size
        gminx, gminy, gmaxx, gmaxy = geom.bounds
        if (gminx >= x(c0) - FULL_TOLERANCE and gmaxx <= x(c1) + FULL_TOLERANCE
                and gminy >= y(r0) - FULL_TOLERANCE and gmaxy <= y(r1) + FULL_TOLERANCE
                and geom.area >= block_area * (1.0 - 1e-12)):
            areas[r0:r1, c0:c1] = size * size
            return
        if rows == 1 and cols <= LEAF_CELLS:
            xs = grid.x0 + np.arange(c0, c1) * size
            boxes = shapely.box(xs, y(r0), xs + size, y(r1))
            areas[r0, c0:c1] = shapely.area(shapely.intersection(geom, boxes))
            return
        if rows >= cols:
            middle = (r0 + r1) // 2
            cut = y(middle)
            if gmaxy <= cut:
                fill(geom, r0, middle, c0, c1)
            elif gminy >= cut:
                fill(geom, middle, r1, c0, c1)
            else:
                halves = shapely.intersection(geom, [shapely.box(x(c0), y(r0), x(c1), cut),
                                                     shapely.box(x(c0), cut, x(c1), y(r1))])
                fill(halves[0], r0, middle, c0, c1)
                fill(halves[1], middle, r1, c0, c1)
        else:
            middle = (c0 + c1) // 2
            cut = x(middle)
            if gmaxx <= cut:
                fill(geom, r0, r1, c0, middle)
            elif gminx >= cut:
                fill(geom, r0, r1, middle, c1)
            else:
                halves = shapely.intersection(geom, [shapely.box(x(c0), y(r0), cut, y(r1)),
                                                     shapely.box(cut, y(r0), x(c1), y(r1))])
                fill(halves[0], r0, r1, c0, middle)
                fill(halves[1], r0, r1, middle, c1)

    fill(geometry, r0, r1, c0, c1)
    return areas
