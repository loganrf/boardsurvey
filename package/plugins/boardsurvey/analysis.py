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
    available: float
    partial: bool
    utilization: float
    layers: List[Tuple[str, float]]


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
    available: np.ndarray  # (rows, cols), mm²
    copper: np.ndarray  # (layers, rows, cols), mm²
    warnings: List[str] = field(default_factory=list)
    seconds: float = 0.0

    @property
    def in_result(self) -> np.ndarray:
        return self.available > MIN_AREA

    @property
    def partial(self) -> np.ndarray:
        return self.in_result & (self.available < PARTIAL_LIMIT * self.grid.cell_area)

    @property
    def shown(self) -> np.ndarray:
        """Cells that have a color: in the result, less partial cells if IN-8 is on."""
        mask = self.in_result
        if self.settings.hide_partial:
            mask = mask & ~self.partial
        return mask

    @property
    def utilization(self) -> np.ndarray:
        """Combined utilization, 0 to 1. NaN for cells that are not in the result."""
        n = len(self.layers)
        with np.errstate(divide="ignore", invalid="ignore"):
            value = self.copper.sum(axis=0) / (n * self.available)
        value = np.clip(value, 0.0, 1.0)
        value[~self.in_result] = np.nan
        return value

    def layer_utilization(self, index: int) -> np.ndarray:
        with np.errstate(divide="ignore", invalid="ignore"):
            value = self.copper[index] / self.available
        value = np.clip(value, 0.0, 1.0)
        value[~self.in_result] = np.nan
        return value

    def view(self, index: Optional[int] = None) -> np.ndarray:
        """Combined utilization (index None) or the utilization of one layer."""
        return self.utilization if index is None else self.layer_utilization(index)

    def statistics(self, index: Optional[int] = None, top: int = 5) -> Statistics:
        values = self.view(index)
        mask = self.shown
        cells = int(mask.sum())
        if cells == 0:
            return Statistics(0, float("nan"), float("nan"), float("nan"), float("nan"), [])
        selected = values[mask]
        copper = self.copper.sum(axis=0) if index is None else self.copper[index]
        layers = len(self.layers) if index is None else 1
        overall = float(copper[mask].sum() / (layers * self.available[mask].sum()))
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
        available = float(self.available[row, col])
        layers = [(layer.name, float(min(1.0, self.copper[i, row, col] / available)))
                  for i, layer in enumerate(self.layers)]
        return CellInfo(row, col, self.grid.cell_bounds(row, col), available,
                        bool(self.partial[row, col]), float(self.utilization[row, col]), layers)


def _all_bounds(snapshot: BoardSnapshot, layers: List[Layer]) -> Optional[BaseGeometry]:
    geoms = []
    for layer in layers:
        geoms += snapshot.routing.get(layer.id, []) + snapshot.zones.get(layer.id, [])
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
    available = cell_areas(region, grid, cancel)

    # The layers are independent. shapely releases the GIL in GEOS operations,
    # so threads calculate the layers in parallel.
    copper = np.zeros((len(layers), grid.rows, grid.cols), dtype=float)
    lock = threading.Lock()
    finished = 0

    def layer_area(index: int) -> None:
        nonlocal finished
        layer = layers[index]
        items = list(snapshot.routing.get(layer.id, []))
        if settings.include_zones:
            items += snapshot.zones.get(layer.id, [])
        items = [g for g in items if g is not None and not g.is_empty]
        if items:
            merged = shapely.union_all(items)  # Overlapping copper counts one time (CAL-9).
            merged = shapely.intersection(merged, region)
            copper[index] = cell_areas(merged, grid, cancel)
        with lock:
            finished += 1
            report(0.1 + 0.9 * finished / len(layers), f"Calculated {layer.name}")

    workers = max(1, min(len(layers), os.cpu_count() or 1))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(layer_area, i) for i in range(len(layers))]
        for future in futures:
            future.result()  # Raises Cancelled or an error from a thread.

    report(1.0, "Done")
    return Result(snapshot.name, settings, grid, layers, region,
                  available, copper, warnings, time.perf_counter() - started)
