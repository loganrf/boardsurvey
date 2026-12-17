"""CSV and JSON files (docs/SPEC.md, sections 8.2 and OUT-8)."""

from __future__ import annotations

import csv
import json
import math
from datetime import datetime
from typing import Optional

from . import __version__
from .analysis import Result


def _pct(value: float) -> str:
    return "" if math.isnan(value) else f"{value * 100:.3f}"


def write_csv(result: Result, path) -> int:
    """Write one row for each cell in the result. Return the number of rows."""
    grid = result.grid
    utilization = result.utilization
    layer_values = [result.layer_utilization(i) for i in range(len(result.layers))]
    in_result, partial = result.in_result, result.partial
    available = result.mean_available
    header = ["col", "row", "x_min_mm", "y_min_mm", "x_max_mm", "y_max_mm", "available_mm2",
              "partial", "utilization_pct"] + [f"{layer.name}_pct" for layer in result.layers]
    rows = 0
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        for row in range(grid.rows):
            for col in range(grid.cols):
                if not in_result[row, col]:
                    continue
                x0, y0, x1, y1 = grid.cell_bounds(row, col)
                writer.writerow(
                    [col, row, f"{x0:.4f}", f"{y0:.4f}", f"{x1:.4f}", f"{y1:.4f}",
                     f"{available[row, col]:.6f}", int(partial[row, col]),
                     _pct(utilization[row, col])]
                    + [_pct(values[row, col]) for values in layer_values]
                )
                rows += 1
    return rows


def summary(result: Result, when: Optional[datetime] = None) -> dict:
    def stats(index):
        s = result.statistics(index)
        return {
            "cells": s.cells,
            "minimum_pct": None if math.isnan(s.minimum) else round(s.minimum * 100, 3),
            "maximum_pct": None if math.isnan(s.maximum) else round(s.maximum * 100, 3),
            "mean_pct": None if math.isnan(s.mean) else round(s.mean * 100, 3),
            "overall_pct": None if math.isnan(s.overall) else round(s.overall * 100, 3),
            "top": [{"row": r, "col": c, "utilization_pct": round(v * 100, 3)} for r, c, v in s.top],
        }

    grid = result.grid
    return {
        "plugin": "boardsurvey",
        "version": __version__,
        "date": (when or datetime.now()).isoformat(timespec="seconds"),
        "board": result.snapshot_name,
        "settings": result.settings.to_dict(),
        "grid": {"x0_mm": grid.x0, "y0_mm": grid.y0, "size_mm": grid.size,
                 "cols": grid.cols, "rows": grid.rows},
        "layers": [layer.name for layer in result.layers],
        "excluded_footprints": result.excluded,
        "obstacle_area_mm2": round(result.obstacle_area, 4),
        "combined": stats(None),
        "per_layer": {layer.name: stats(i) for i, layer in enumerate(result.layers)},
        "warnings": result.warnings,
        "seconds": round(result.seconds, 3),
    }


def write_json(result: Result, path, when: Optional[datetime] = None) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(summary(result, when), f, indent=2, ensure_ascii=False)
        f.write("\n")
