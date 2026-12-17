"""Make the board region from the Edge.Cuts lines (docs/SPEC.md, section 6.1)."""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

import shapely
from shapely.geometry import Polygon, box
from shapely.geometry.base import BaseGeometry

from .geometry import polygonal


def board_region(edge_lines: Sequence[BaseGeometry], npth_holes: Sequence[BaseGeometry] = (),
                 fallback: Optional[BaseGeometry] = None) -> Tuple[BaseGeometry, List[str]]:
    """Return (board region, warnings).

    The lines can touch only at their end points, as in a normal KiCad board
    outline. The closed contours are found with shapely.polygonize. A point is
    in the board if it is inside an odd number of contours (even-odd rule):
    the outermost contour is the outline and the contours inside it are cutouts.

    If no closed contour is found, the region is the bounding box of
    ``fallback`` (normally all copper), and the warnings tell the user (CAL-3).
    """
    warnings: List[str] = []
    lines = [g for g in edge_lines if g is not None and not g.is_empty]
    region: BaseGeometry = Polygon()

    if lines:
        noded = shapely.union_all(lines)  # Split the lines where they touch or cross.
        faces, cuts, dangles, invalid = shapely.polygonize_full(shapely.get_parts(noded))
        contours = [Polygon(face.exterior) for face in shapely.get_parts(faces)]
        for contour in contours:
            region = region.symmetric_difference(contour)
        region = polygonal(region)
        open_parts = len(shapely.get_parts(dangles)) + len(shapely.get_parts(cuts))
        if open_parts and not region.is_empty:
            warnings.append(
                "Some lines on Edge.Cuts are not part of a closed outline. "
                "The analysis ignores them."
            )

    if region.is_empty:
        if fallback is not None and not fallback.is_empty:
            region = box(*fallback.bounds)
            warnings.append(
                "The board outline on Edge.Cuts is not closed. "
                "The analysis uses the bounding box of the copper as the board area."
            )
        else:
            warnings.append("The board has no outline on Edge.Cuts and no copper.")
            return Polygon(), warnings

    holes = [h for h in npth_holes if h is not None and not h.is_empty]
    if holes:
        region = polygonal(region.difference(shapely.union_all(holes)))
    return region, warnings
