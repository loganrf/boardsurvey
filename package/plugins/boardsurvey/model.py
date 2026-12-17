"""Data objects that go between the modules.

These objects do not use kipy or wx. Lengths are in millimeters and areas
in square millimeters. The Y axis goes down, as in KiCad.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Limits of docs/SPEC.md, section 5.
GRID_MIN_MM = 0.1
GRID_MAX_MM = 50.0
GRID_STEP_MM = 0.05
MAX_CELLS = 1_000_000
PARTIAL_LIMIT = 0.25  # Partial cell: available area < 25 % of the full cell area.
CLIP_MAX_PCT = 10.0  # Normalized mode: the most outlier cells that can be ignored at each end

SCALE_NAMES = ("red-green", "viridis", "grayscale")
MODES = ("absolute", "normalized", "manual")
ORIGINS = ("board", "grid")
THT_ACTIONS = ("copper", "obstacle", "ignore")  # What to do with through-hole pads (FIL-5)
DEFAULT_OVERLAY_LAYER = "Eco2.User"
DEFAULT_EXCLUDE = "H*"  # Mounting holes (FIL-2)


@dataclass
class Layer:
    """A copper layer of the board."""

    id: int  # kipy BoardLayer value
    name: str  # Name that the user sees (user name, if set)


@dataclass
class FootprintInfo:
    """The footprint data that the filters use (docs/SPEC.md, section 6.5)."""

    reference: str
    library: str = ""  # "Library:Footprint"
    not_in_schematic: bool = False
    exclude_from_bom: bool = False
    do_not_populate: bool = False


@dataclass
class BoardSnapshot:
    """The board data that the analysis needs, read from KiCad one time."""

    name: str
    layers: List[Layer]  # Enabled copper layers, in stack order
    edge_lines: List[Any] = field(default_factory=list)  # shapely LineStrings on Edge.Cuts
    npth_holes: List[Any] = field(default_factory=list)  # shapely Polygons
    routing: Dict[int, List[Any]] = field(default_factory=dict)  # Tracks, vias, pads, shapes, teardrops
    zones: Dict[int, List[Any]] = field(default_factory=dict)  # Copper zone fills
    tht_pads: Dict[int, List[Any]] = field(default_factory=dict)  # Plated through-hole pads (FIL-5)
    obstacles: Dict[int, List[Any]] = field(default_factory=dict)  # Copper of excluded footprints (FIL-1)
    excluded: List[str] = field(default_factory=list)  # References of the excluded footprints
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
    # Filters (section 6.5)
    exclude_refs: str = DEFAULT_EXCLUDE  # References and patterns, for example "H*, J5"
    exclude_not_in_schematic: bool = True
    exclude_not_in_bom: bool = False
    exclude_dnp: bool = False
    tht_pads: str = "copper"
    # Scale range (section 7.1)
    clip_pct: float = 0.0  # Normalized mode: ignore this percent of the cells at each end
    range_min_pct: float = 0.0  # Manual mode
    range_max_pct: float = 50.0  # Manual mode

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
        if self.tht_pads not in THT_ACTIONS:
            problems.append(f"Unknown through-hole pad option '{self.tht_pads}'.")
        if not (0.0 <= self.clip_pct <= CLIP_MAX_PCT):
            problems.append(f"The outlier cells to ignore must be from 0 % to {CLIP_MAX_PCT:g} %.")
        if self.mode == "manual" and not (0.0 <= self.range_min_pct < self.range_max_pct <= 100.0):
            problems.append("The manual range must be from 0 % to 100 %, "
                            "and the minimum must be less than the maximum.")
        return problems

    def exclude_patterns(self) -> List[str]:
        return exclude_patterns(self.exclude_refs)

    def excludes(self, footprint: FootprintInfo) -> bool:
        """Return True if the filters make this footprint an obstacle (FIL-1 to FIL-4)."""
        if self.exclude_not_in_schematic and footprint.not_in_schematic:
            return True
        if self.exclude_not_in_bom and footprint.exclude_from_bom:
            return True
        if self.exclude_dnp and footprint.do_not_populate:
            return True
        reference = footprint.reference.upper()
        return any(fnmatchcase(reference, pattern) for pattern in self.exclude_patterns())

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
        for name in ("scale", "mode", "origin", "overlay_layer", "exclude_refs", "tht_pads"):
            if not isinstance(getattr(settings, name), str):
                setattr(settings, name, getattr(defaults, name))
        for name in ("include_zones", "hide_partial", "exclude_not_in_schematic",
                     "exclude_not_in_bom", "exclude_dnp"):
            if not isinstance(getattr(settings, name), bool):
                setattr(settings, name, getattr(defaults, name))
        for name in ("grid_mm", "clip_pct", "range_min_pct", "range_max_pct"):
            value = getattr(settings, name)
            try:
                if isinstance(value, bool):
                    raise TypeError(name)
                setattr(settings, name, float(value))
            except (TypeError, ValueError):
                setattr(settings, name, getattr(defaults, name))
        if settings.layers is not None and not isinstance(settings.layers, list):
            settings.layers = None
        return settings


def exclude_patterns(text: str) -> List[str]:
    """Split a list of references and patterns. Commas, semicolons, and spaces separate them."""
    return [part.upper() for part in re.split(r"[\s,;]+", text or "") if part]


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
