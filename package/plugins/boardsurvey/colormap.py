"""Color scales and scale modes (docs/SPEC.md, section 7)."""

from __future__ import annotations

from typing import Dict, List, Tuple

import numpy as np

RGB = Tuple[int, int, int]

# Stops at t = 0, 0.5, and 1. Linear interpolation in sRGB between the stops.
SCALES: Dict[str, List[RGB]] = {
    "red-green": [(0x1A, 0x98, 0x50), (0xFF, 0xFF, 0xBF), (0xD7, 0x30, 0x27)],
    "viridis": [(0x44, 0x01, 0x54), (0x21, 0x91, 0x8C), (0xFD, 0xE7, 0x25)],
    "grayscale": [(0xFF, 0xFF, 0xFF), (0x80, 0x80, 0x80), (0x00, 0x00, 0x00)],
}

SCALE_LABELS = {
    "red-green": "Red-green",
    "viridis": "Viridis (for red-green color blindness)",
    "grayscale": "Grayscale",
}


def value_range(values: np.ndarray, mask: np.ndarray, mode: str, clip_pct: float = 0.0,
                manual: Tuple[float, float] = (0.0, 0.5)) -> Tuple[float, float]:
    """Return the values at the two ends of the scale (low, high). Refer to section 7.1.

    absolute: 0 and 1. normalized: the lowest and highest values, or the
    percentiles clip_pct and 100 - clip_pct. manual: the given range (0 to 1).
    """
    if mode == "manual":
        return float(manual[0]), float(manual[1])
    if mode == "normalized" and mask.any():
        selected = values[mask]
        if clip_pct > 0.0:
            low, high = np.percentile(selected, [clip_pct, 100.0 - clip_pct])
            return float(low), float(high)
        return float(selected.min()), float(selected.max())
    return 0.0, 1.0


def positions(values: np.ndarray, mask: np.ndarray, mode: str, clip_pct: float = 0.0,
              manual: Tuple[float, float] = (0.0, 0.5)) -> np.ndarray:
    """Return the scale position t (0 to 1) of each value. NaN outside the mask.

    Values outside the range get the color at the end of the scale.
    """
    low, high = value_range(values, mask, mode, clip_pct, manual)
    t = np.full(values.shape, np.nan)
    if high > low:
        t[mask] = (values[mask] - low) / (high - low)
    else:
        t[mask] = 0.0  # All values are the same (section 7.1).
    return np.clip(t, 0.0, 1.0)


def scale_options(settings) -> Dict[str, object]:
    """Return the keyword arguments of value_range and positions for the settings."""
    return {"mode": settings.mode, "clip_pct": settings.clip_pct,
            "manual": (settings.range_min_pct / 100.0, settings.range_max_pct / 100.0)}


def colors(t: np.ndarray, scale: str) -> np.ndarray:
    """Return an array (..., 3) of uint8 sRGB colors for the scale positions t.

    NaN positions give black. Use a mask to make them transparent.
    """
    stops = np.array(SCALES[scale], dtype=float)
    t = np.nan_to_num(np.asarray(t, dtype=float), nan=0.0)
    count = len(stops) - 1
    scaled = np.clip(t, 0.0, 1.0) * count
    index = np.minimum(scaled.astype(int), count - 1)
    fraction = (scaled - index)[..., None]
    rgb = stops[index] * (1.0 - fraction) + stops[index + 1] * fraction
    return np.rint(rgb).astype(np.uint8)


def color(t: float, scale: str) -> RGB:
    r, g, b = colors(np.array([t]), scale)[0]
    return int(r), int(g), int(b)
