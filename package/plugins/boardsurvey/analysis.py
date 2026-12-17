"""The copper utilization calculation (docs/SPEC.md, sections 6.3 and 6.4)."""

from __future__ import annotations

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

import numpy as np
import shapely
from shapely.geometry.base import BaseGeometry

from .grid import Cancel, Cancelled, Grid, cell_areas, make_grid
from .model import PARTIAL_LIMIT, BoardSnapshot, Layer, Settings
from .outline import board_region

Progress = Callable[[float, str], None]

# Cells with less available area than this (mm²) are not in the result (CAL-6).
MIN_AREA = 1e-9


@dataclass
class CellInfo:
    row: int
    col: int
    bounds: Tuple[float, float, float, float]
    available: float  # Mean available area of the selected layers, mm²
    partial: bool
    utilization: float
    layers: List[Tuple[str, float]]  # NaN for a layer that has no available area in the cell


@dataclass
class Statistics:
    cells: int
    minimum: float
    maximum: float
    mean: float  # Mean of the cell values
    overall: float  # Total copper area / total available area
    top: List[Tuple[int, int, float]]  # (row, col, value), highest first


@dataclass
class Result:
    snapshot_name: str
    settings: Settings
    grid: Grid
    layers: List[Layer]
    region: BaseGeometry
    board_area: np.ndarray  # (rows, cols): area of the cell in the board region, mm²
    available: np.ndarray  # (layers, rows, cols): board area less the obstacles, mm²
    copper: np.ndarray  # (layers, rows, cols), mm²
    warnings: List[str] = field(default_factory=list)
    seconds: float = 0.0
    excluded: List[str] = field(default_factory=list)  # References of the excluded footprints
    obstacle_area: float = 0.0  # Total obstacle area on the selected layers, mm²
    obstacles: Optional[BaseGeometry] = None  # Union of the obstacles of all selected layers

    @property
    def in_result(self) -> np.ndarray:
        """Cells with available area on one or more selected layers (CAL-6)."""
        return self.available.sum(axis=0) > MIN_AREA

    @property
    def mean_available(self) -> np.ndarray:
        """Mean available area of the selected layers (rows, cols), mm²."""
        return self.available.mean(axis=0)

    @property
    def partial(self) -> np.ndarray:
        return self.in_result & (self.mean_available < PARTIAL_LIMIT * self.grid.cell_area)

    @property
    def shown(self) -> np.ndarray:
        """Cells that have a color: in the result, less partial cells if IN-8 is on."""
        mask = self.in_result
        if self.settings.hide_partial:
            mask = mask & ~self.partial
        return mask

    def mask(self, index: Optional[int] = None) -> np.ndarray:
        """Cells that have a value in a view: a layer view needs available area on that layer."""
        if index is None:
            return self.shown
        return self.shown & (self.available[index] > MIN_AREA)

    @property
    def utilization(self) -> np.ndarray:
        """Combined utilization, 0 to 1. NaN for cells that are not in the result."""
        with np.errstate(divide="ignore", invalid="ignore"):
            value = self.copper.sum(axis=0) / self.available.sum(axis=0)
        value = np.clip(value, 0.0, 1.0)
        value[~self.in_result] = np.nan
        return value

    def layer_utilization(self, index: int) -> np.ndarray:
        available = self.available[index]
        with np.errstate(divide="ignore", invalid="ignore"):
            value = self.copper[index] / available
        value = np.clip(value, 0.0, 1.0)
        value[~self.in_result | (available <= MIN_AREA)] = np.nan
        return value

    def view(self, index: Optional[int] = None) -> np.ndarray:
        """Combined utilization (index None) or the utilization of one layer."""
        return self.utilization if index is None else self.layer_utilization(index)

    def statistics(self, index: Optional[int] = None, top: int = 5) -> Statistics:
        values = self.view(index)
        mask = self.mask(index)
        cells = int(mask.sum())
        if cells == 0:
            return Statistics(0, float("nan"), float("nan"), float("nan"), float("nan"), [])
        selected = values[mask]
        copper = self.copper.sum(axis=0) if index is None else self.copper[index]
        available = self.available.sum(axis=0) if index is None else self.available[index]
        overall = float(copper[mask].sum() / available[mask].sum())
        flat = np.where(mask, values, -1.0).ravel()
        order = np.argsort(-flat, kind="stable")[:top]
        best = [(int(i // self.grid.cols), int(i % self.grid.cols), float(flat[i]))
                for i in order if flat[i] >= 0]
        return Statistics(cells, float(selected.min()), float(selected.max()),
                          float(selected.mean()), overall, best)

    def cell(self, row: int, col: int) -> Optional[CellInfo]:
        if not (0 <= row < self.grid.rows and 0 <= col < self.grid.cols):
            return None
        if not self.in_result[row, col]:
            return None
        layers = [(layer.name, float(self.layer_utilization(i)[row, col]))
                  for i, layer in enumerate(self.layers)]
        return CellInfo(row, col, self.grid.cell_bounds(row, col),
                        float(self.mean_available[row, col]), bool(self.partial[row, col]),
                        float(self.utilization[row, col]), layers)


def _all_bounds(snapshot: BoardSnapshot, layers: List[Layer]) -> Optional[BaseGeometry]:
    geoms = []
    for layer in layers:
        for items in (snapshot.routing, snapshot.zones, snapshot.tht_pads, snapshot.obstacles):
            geoms += items.get(layer.id, [])
    geoms = [g for g in geoms if g is not None and not g.is_empty]
    if not geoms:
        return None
    return shapely.box(*shapely.total_bounds(geoms))


def analyze(snapshot: BoardSnapshot, settings: Settings, progress: Optional[Progress] = None,
            cancel: Optional[Cancel] = None) -> Result:
    """Calculate the utilization of each cell. Raises ValueError for bad settings."""
    started = time.perf_counter()
    report = progress or (lambda fraction, text: None)

    problems = settings.validate()
    if problems:
        raise ValueError("\n".join(problems))
    layers = settings.selected_layers(snapshot.layers)
    if not layers:
        raise ValueError("Select one or more copper layers.")

    report(0.0, "Making the board outline")
    region, warnings = board_region(snapshot.edge_lines, snapshot.npth_holes,
                                    fallback=_all_bounds(snapshot, snapshot.layers))
    warnings = list(snapshot.warnings) + warnings
    if region.is_empty:
        raise ValueError("The board has no outline and no copper. There is nothing to analyze.")

    origin = snapshot.grid_origin if settings.origin == "grid" else None
    grid = make_grid(region.bounds, settings.grid_mm, origin)

    if cancel is not None and cancel():
        raise Cancelled()
    report(0.05, "Calculating the available area")
    board_area = cell_areas(region, grid, cancel)

    # The layers are independent. shapely releases the GIL in GEOS operations,
    # so threads calculate the layers in parallel.
    copper = np.zeros((len(layers), grid.rows, grid.cols), dtype=float)
    available = np.repeat(board_area[None, :, :], len(layers), axis=0)
    obstacle_area = [0.0] * len(layers)
    obstacle_parts: List[BaseGeometry] = []
    lock = threading.Lock()
    finished = 0

    def valid(items):
        return [g for g in items if g is not None and not g.is_empty]

    def layer_area(index: int) -> None:
        nonlocal finished
        layer = layers[index]
        items = list(snapshot.routing.get(layer.id, []))
        if settings.include_zones:
            items += snapshot.zones.get(layer.id, [])
        blocked = list(snapshot.obstacles.get(layer.id, []))  # Excluded footprints (FIL-1)
        tht = snapshot.tht_pads.get(layer.id, [])  # FIL-5
        if settings.tht_pads == "copper":
            items += tht
        elif settings.tht_pads == "obstacle":
            blocked += tht
        items, blocked = valid(items), valid(blocked)

        # Obstacles are not routing space (FIL-6): remove them from the
        # available area of this layer, and from the copper on it.
        layer_region = region
        if blocked:
            obstacles = shapely.intersection(shapely.union_all(blocked), region)
            if not obstacles.is_empty:
                obstacle_area[index] = obstacles.area
                with lock:
                    obstacle_parts.append(obstacles)
                available[index] = np.maximum(board_area - cell_areas(obstacles, grid, cancel), 0.0)
                layer_region = shapely.difference(region, obstacles)
        if items:
            merged = shapely.union_all(items)  # Overlapping copper counts one time (CAL-9).
            merged = shapely.intersection(merged, layer_region)
            copper[index] = np.minimum(cell_areas(merged, grid, cancel), available[index])
        with lock:
            finished += 1
            report(0.1 + 0.9 * finished / len(layers), f"Calculated {layer.name}")

    workers = max(1, min(len(layers), os.cpu_count() or 1))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(layer_area, i) for i in range(len(layers))]
        for future in futures:
            future.result()  # Raises Cancelled or an error from a thread.

    report(1.0, "Done")
    return Result(snapshot.name, settings, grid, layers, region, board_area, available, copper,
                  warnings, time.perf_counter() - started, excluded=list(snapshot.excluded),
                  obstacle_area=float(sum(obstacle_area)),
                  obstacles=shapely.union_all(obstacle_parts) if obstacle_parts else None)
