"""Heatmap images: the report image (OUT-5) and the overlay image (OUT-6)."""

from __future__ import annotations

import io
import math
from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional, Sequence, Tuple

import numpy as np
import shapely
from PIL import Image, ImageChops, ImageDraw, ImageFont

from . import __version__
from .analysis import Result
from .colormap import SCALE_LABELS, color, colors, positions, scale_options, value_range

OUTLINE_COLOR = (40, 40, 40, 255)
OBSTACLE_COLOR = (120, 120, 120, 255)
BACKGROUND = (255, 255, 255, 255)
TEXT_COLOR = (20, 20, 20, 255)
OVERLAY_ALPHA = 0.6  # OVL-2
OVERLAY_MIN_PX = 8  # OVL-3
OVERLAY_MAX_SIDE = 4096  # OVL-3
OVERLAY_PPI = 300  # Written in the PNG file, and used for the scale in KiCad.


def view_name(result: Result, index: Optional[int]) -> str:
    return "All selected layers" if index is None else result.layers[index].name


def percent(value: float) -> str:
    if value is None or math.isnan(value):
        return "n/a"
    return f"{value * 100:.1f} %"


# With this number of pixels for each cell or more, the color is clipped to the board region.
CLIP_MIN_PX = 4


def heatmap_rgba(result: Result, index: Optional[int] = None, pixels_per_cell: int = 1,
                 alpha: float = 1.0) -> Image.Image:
    """Return the heatmap as an RGBA image, one block of pixels for each cell.

    Cells that have no color (COL-3) are transparent. If each cell has enough
    pixels, the areas outside the board region (edge, cutouts) are also
    transparent.
    """
    values = result.view(index)
    mask = result.mask(index)
    t = positions(values, mask, **scale_options(result.settings))
    rgb = colors(t, result.settings.scale)
    a = np.where(mask, int(round(alpha * 255)), 0).astype(np.uint8)
    rgba = np.dstack([rgb, a])
    if pixels_per_cell > 1:
        rgba = np.repeat(np.repeat(rgba, pixels_per_cell, axis=0), pixels_per_cell, axis=1)
    image = Image.fromarray(np.ascontiguousarray(rgba))  # uint8 (h, w, 4): RGBA
    if pixels_per_cell >= CLIP_MIN_PX:
        region = region_mask(result, pixels_per_cell)
        image.putalpha(ImageChops.darker(image.getchannel("A"), region))
    return image


def region_mask(result: Result, pixels_per_cell: int) -> Image.Image:
    """Return an "L" image: 255 inside the board region, 0 outside."""
    grid = result.grid
    scale = pixels_per_cell / grid.size
    mask = Image.new("L", (grid.cols * pixels_per_cell, grid.rows * pixels_per_cell), 0)
    draw = ImageDraw.Draw(mask)

    def pixels(ring):
        return [((x - grid.x0) * scale, (y - grid.y0) * scale) for x, y in ring.coords]

    for part in shapely.get_parts(result.region):
        if part.geom_type != "Polygon":
            continue
        draw.polygon(pixels(part.exterior), fill=255)
        for hole in part.interiors:
            draw.polygon(pixels(hole), fill=0)
    return mask


def _font(size: int) -> ImageFont.ImageFont:
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow before 10.1
        return ImageFont.load_default()


def _rings(result: Result, geometry=None) -> List[Sequence[Tuple[float, float]]]:
    """Return the rings of the board region, or of another geometry."""
    rings = []
    geometry = result.region if geometry is None else geometry
    for part in shapely.get_parts(geometry):
        if part.geom_type != "Polygon":
            continue
        rings.append(list(part.exterior.coords))
        rings += [list(hole.coords) for hole in part.interiors]
    return rings


def legend_labels(result: Result, index: Optional[int] = None) -> Tuple[str, str, str]:
    """Return the labels (low, middle, high) of the legend (COL-1, COL-2).

    If cells are outside the range (COL-5), the end label starts with ">=" or "<=".
    """
    values, mask = result.view(index), result.mask(index)
    low, high = value_range(values, mask, **scale_options(result.settings))
    low_label, high_label = percent(low), percent(high)
    if mask.any() and high > low:
        if values[mask].max() > high + 1e-12:
            high_label = ">= " + high_label
        if values[mask].min() < low - 1e-12:
            low_label = "<= " + low_label
    return low_label, percent((low + high) / 2.0), high_label


def scale_text(settings) -> str:
    if settings.mode == "manual":
        return f"Manual scale {settings.range_min_pct:g} % to {settings.range_max_pct:g} %"
    if settings.mode == "normalized" and settings.clip_pct > 0:
        return f"Normalized scale ({settings.clip_pct:g} % outliers ignored at each end)"
    return f"{settings.mode.capitalize()} scale"


def settings_text(result: Result) -> str:
    s = result.settings
    layers = ", ".join(layer.name for layer in result.layers)
    zones = "zones included" if s.include_zones else "zones excluded"
    return (f"Grid {s.grid_mm:g} mm  |  Layers: {layers}  |  {scale_text(s)}, "
            f"{SCALE_LABELS[s.scale].split(' (')[0]}  |  {zones}")


THT_TEXT = {"copper": "counted as copper", "obstacle": "obstacles", "ignore": "ignored"}


def filters_text(result: Result, limit: int = 8) -> str:
    """Return a line about the obstacles and filters (section 6.5)."""
    refs = result.excluded
    if refs:
        shown = ", ".join(refs[:limit])
        if len(refs) > limit:
            shown += f" and {len(refs) - limit} more"
        footprints = f"Obstacle footprints: {shown}"
    else:
        footprints = "Obstacle footprints: none"
    return f"{footprints}  |  Through-hole pads: {THT_TEXT[result.settings.tht_pads]}"


def statistics_text(result: Result, index: Optional[int] = None) -> str:
    st = result.statistics(index)
    return (f"Cells: {st.cells}  |  Minimum {percent(st.minimum)}  |  Maximum {percent(st.maximum)}"
            f"  |  Mean {percent(st.mean)}  |  Overall {percent(st.overall)}")


@dataclass
class Layout:
    """Position of the board drawing in an image."""

    left: float
    top: float
    scale: float  # Pixels for each millimeter

    def to_pixels(self, x: float, y: float, grid_x0: float, grid_y0: float) -> Tuple[float, float]:
        return self.left + (x - grid_x0) * self.scale, self.top + (y - grid_y0) * self.scale


def report_image(result: Result, index: Optional[int] = None, max_size: int = 1600,
                 when: Optional[datetime] = None) -> Image.Image:
    """Return the PNG report image: title, heatmap, board outline, and legend (OUT-5)."""
    when = when or datetime.now()
    grid = result.grid
    margin, legend_width, title_height, footer_height = 40, 110, 116, 40
    width_mm, height_mm = grid.cols * grid.size, grid.rows * grid.size
    scale = max(1.0, min((max_size - 2 * margin - legend_width) / width_mm,
                         (max_size - 2 * margin - title_height - footer_height) / height_mm))
    pixels_per_cell = max(1, int(round(grid.size * scale)))
    scale = pixels_per_cell / grid.size  # Integer pixels for each cell
    map_w, map_h = grid.cols * pixels_per_cell, grid.rows * pixels_per_cell
    height = map_h + 2 * margin + title_height + footer_height
    title_font, text_font = _font(22), _font(14)
    title = f"boardsurvey: {result.snapshot_name} ({view_name(result, index)})"
    lines = [settings_text(result), filters_text(result),
             f"{when:%Y-%m-%d %H:%M}  |  boardsurvey {__version__}"]
    footer = statistics_text(result, index)
    measure = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    text_width = max([measure.textlength(title, font=title_font)]
                     + [measure.textlength(t, font=text_font) for t in lines + [footer]])
    width = max(map_w + 2 * margin + legend_width, int(text_width) + 2 * margin)

    image = Image.new("RGBA", (width, height), BACKGROUND)
    draw = ImageDraw.Draw(image)
    draw.text((margin, 16), title, fill=TEXT_COLOR, font=title_font)
    for i, line in enumerate(lines):
        draw.text((margin, 50 + 20 * i), line, fill=TEXT_COLOR, font=text_font)

    layout = Layout(margin, margin + title_height, scale)
    heat = heatmap_rgba(result, index, pixels_per_cell)
    image.alpha_composite(heat, (int(layout.left), int(layout.top)))

    for ring in _rings(result):
        points = [layout.to_pixels(x, y, grid.x0, grid.y0) for x, y in ring]
        draw.line(points, fill=OUTLINE_COLOR, width=2)
    if result.obstacles is not None:  # FIL-4
        for ring in _rings(result, result.obstacles):
            points = [layout.to_pixels(x, y, grid.x0, grid.y0) for x, y in ring]
            draw.line(points, fill=OBSTACLE_COLOR, width=1)

    # Legend (COL-1): high value at the top.
    bar_left = margin + map_w + 30
    bar_top, bar_height, bar_width = layout.top, min(map_h, 400), 24
    for i in range(bar_height):
        t = 1.0 - i / max(1, bar_height - 1)
        draw.line([(bar_left, bar_top + i), (bar_left + bar_width, bar_top + i)],
                  fill=color(t, result.settings.scale) + (255,))
    draw.rectangle([bar_left, bar_top, bar_left + bar_width, bar_top + bar_height],
                   outline=OUTLINE_COLOR)
    low, middle, high = legend_labels(result, index)
    for label, y in ((high, bar_top), (middle, bar_top + bar_height / 2), (low, bar_top + bar_height)):
        draw.text((bar_left + bar_width + 6, y - 8), label, fill=TEXT_COLOR, font=text_font)

    draw.text((margin, height - footer_height), footer, fill=TEXT_COLOR, font=text_font)
    return image.convert("RGB")


def save_png(result: Result, path, index: Optional[int] = None) -> None:
    report_image(result, index).save(path, "PNG")


@dataclass
class OverlayImage:
    png: bytes
    pixels_per_cell: int
    size_px: Tuple[int, int]
    size_mm: Tuple[float, float]
    center_mm: Tuple[float, float]
    scale: float  # KiCad image scale for OVERLAY_PPI


def overlay_image(result: Result, index: Optional[int] = None) -> OverlayImage:
    """Return the overlay image and its position on the board (OVL-1 to OVL-3)."""
    grid = result.grid
    longest = max(grid.cols, grid.rows)
    pixels_per_cell = max(1, min(OVERLAY_MAX_SIDE // longest, 16))
    if longest * OVERLAY_MIN_PX <= OVERLAY_MAX_SIDE:
        pixels_per_cell = max(pixels_per_cell, OVERLAY_MIN_PX)
    image = heatmap_rgba(result, index, pixels_per_cell, OVERLAY_ALPHA)
    buffer = io.BytesIO()
    image.save(buffer, "PNG", dpi=(OVERLAY_PPI, OVERLAY_PPI))
    width_mm, height_mm = grid.cols * grid.size, grid.rows * grid.size
    natural_width_mm = image.width / OVERLAY_PPI * 25.4
    return OverlayImage(
        png=buffer.getvalue(),
        pixels_per_cell=pixels_per_cell,
        size_px=(image.width, image.height),
        size_mm=(width_mm, height_mm),
        center_mm=(grid.x0 + width_mm / 2.0, grid.y0 + height_mm / 2.0),
        scale=width_mm / natural_width_mm,
    )
