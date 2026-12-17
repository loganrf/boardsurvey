"""Data objects that go between the modules.

These objects do not use kipy or wx. Lengths are in millimeters and areas
in square millimeters. The Y axis goes down, as in KiCad.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Limits of docs/SPEC.md, section 5.
GRID_MIN_MM = 0.1
GRID_MAX_MM = 50.0
GRID_STEP_MM = 0.05
MAX_CELLS = 1_000_000
PARTIAL_LIMIT = 0.25  # Partial cell: available area < 25 % of the full cell area.

SCALE_NAMES = ("red-green", "viridis", "grayscale")
MODES = ("absolute", "normalized")
ORIGINS = ("board", "grid")
DEFAULT_OVERLAY_LAYER = "Eco2.User"


@dataclass
class Layer:
    """A copper layer of the board."""

    id: int  # kipy BoardLayer value
    name: str  # Name that the user sees (user name, if set)


@dataclass
class BoardSnapshot:
    """The board data that the analysis needs, read from KiCad one time."""

    name: str
    layers: List[Layer]  # Enabled copper layers, in stack order
    edge_lines: List[Any] = field(default_factory=list)  # shapely LineStrings on Edge.Cuts
    npth_holes: List[Any] = field(default_factory=list)  # shapely Polygons
    routing: Dict[int, List[Any]] = field(default_factory=dict)  # Tracks, vias, pads, shapes, teardrops
    zones: Dict[int, List[Any]] = field(default_factory=dict)  # Copper zone fills
    unfilled_zones: List[Tuple[str, List[int]]] = field(default_factory=list)  # (name, layer ids)
    grid_origin: Optional[Tuple[float, float]] = None  # KiCad grid origin, mm
    board_file: str = ""
    project_dir: str = ""
    warnings: List[str] = field(default_factory=list)


@dataclass
class Settings:
    """User settings of docs/SPEC.md, section 5."""

    layers: Optional[List[str]] = None  # Selected layer names. None: all copper layers.
    grid_mm: float = 1.5
    scale: str = "red-green"
    mode: str = "absolute"  # DEC-1
    include_zones: bool = True  # DEC-2
    origin: str = "board"
    hide_partial: bool = False
    overlay_layer: str = DEFAULT_OVERLAY_LAYER  # DEC-6

    def validate(self) -> List[str]:
        """Return a list of problems. Each problem is a message for the user."""
        problems = []
        if not (GRID_MIN_MM <= self.grid_mm <= GRID_MAX_MM):
            problems.append(
                f"The grid size must be from {GRID_MIN_MM} mm to {GRID_MAX_MM} mm."
            )
        if self.layers is not None and not self.layers:
            problems.append("Select one or more copper layers.")
        if self.scale not in SCALE_NAMES:
            problems.append(f"Unknown color scale '{self.scale}'.")
        if self.mode not in MODES:
            problems.append(f"Unknown scale mode '{self.mode}'.")
        if self.origin not in ORIGINS:
            problems.append(f"Unknown grid origin '{self.origin}'.")
        return problems

    def selected_layers(self, layers: List[Layer]) -> List[Layer]:
        if self.layers is None:
            return list(layers)
        wanted = set(self.layers)
        return [layer for layer in layers if layer.name in wanted]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Settings":
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        settings = cls(**known)
        defaults = cls()
        # Replace values of the wrong type with the defaults.
        for name in ("scale", "mode", "origin", "overlay_layer"):
            if not isinstance(getattr(settings, name), str):
                setattr(settings, name, getattr(defaults, name))
        try:
            settings.grid_mm = float(settings.grid_mm)
        except (TypeError, ValueError):
            settings.grid_mm = defaults.grid_mm
        if settings.layers is not None and not isinstance(settings.layers, list):
            settings.layers = None
        return settings


def default_output_stem(snapshot: BoardSnapshot) -> Path:
    """Return <project folder>/<board name>-boardsurvey (without extension). Refer to 8.1."""
    stem = Path(snapshot.name).stem or "board"
    if snapshot.project_dir:
        folder = Path(snapshot.project_dir)
    elif snapshot.board_file and Path(snapshot.board_file).is_absolute():
        folder = Path(snapshot.board_file).parent
    else:
        folder = Path.home()
    return folder / f"{stem}-boardsurvey"


def unfilled_on(snapshot: BoardSnapshot, layers: List[Layer]) -> List[str]:
    """Return the names of the unfilled copper zones on the given layers (CAL-10)."""
    ids = {layer.id for layer in layers}
    return [name for name, zone_layers in snapshot.unfilled_zones if ids.intersection(zone_layers)]
