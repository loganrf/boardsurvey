"""Geometry helpers. All values are in millimeters.

The functions make shapely geometry from the primitives that KiCad uses:
segments with round ends, arcs given by start, mid, and end points, circles,
and Bezier curves.
"""

from __future__ import annotations

import math
from typing import Iterable, List, Sequence, Tuple

import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry

Point2 = Tuple[float, float]

# Maximum distance between a true arc and its polyline approximation.
ARC_TOLERANCE_MM = 0.001
# Segments for a quarter circle in round ends and circles.
QUAD_SEGS = 16
BEZIER_SEGMENTS = 32


def arc_points(start: Point2, mid: Point2, end: Point2,
               tolerance: float = ARC_TOLERANCE_MM) -> List[Point2]:
    """Return points along the arc through start, mid, and end.

    The first and the last points are exactly start and end. If the three
    points are on a line, the result is the straight segment start-end.
    """
    (ax, ay), (bx, by), (cx, cy) = start, mid, end
    d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return [start, end]

    a2, b2, c2 = ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy
    ux = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / d
    uy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / d
    radius = math.hypot(ax - ux, ay - uy)

    a0 = math.atan2(ay - uy, ax - ux)
    am = math.atan2(by - uy, bx - ux)
    a1 = math.atan2(cy - uy, cx - ux)
    two_pi = 2.0 * math.pi
    sweep = (a1 - a0) % two_pi
    to_mid = (am - a0) % two_pi
    if to_mid > sweep:  # The arc goes the other way.
        sweep -= two_pi
    if abs(sweep) < 1e-12:  # Start and end at the same point: full circle.
        sweep = two_pi if to_mid > 0 else -two_pi

    if tolerance >= radius:
        step = math.pi / 2
    else:
        step = 2.0 * math.acos(1.0 - tolerance / radius)
    count = max(2, int(math.ceil(abs(sweep) / step)))
    points = [start]
    for i in range(1, count):
        angle = a0 + sweep * i / count
        points.append((ux + radius * math.cos(angle), uy + radius * math.sin(angle)))
    points.append(end)
    return points


def bezier_points(p0: Point2, p1: Point2, p2: Point2, p3: Point2,
                  segments: int = BEZIER_SEGMENTS) -> List[Point2]:
    points = []
    for i in range(segments + 1):
        t = i / segments
        u = 1.0 - t
        b0, b1, b2, b3 = u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t
        points.append((b0 * p0[0] + b1 * p1[0] + b2 * p2[0] + b3 * p3[0],
                       b0 * p0[1] + b1 * p1[1] + b2 * p2[1] + b3 * p3[1]))
    return points


def stroke(points: Sequence[Point2], width: float) -> BaseGeometry:
    """Return the area of a line through the points, with round ends.

    A width of zero gives an empty geometry.
    """
    if width <= 0:
        return Polygon()
    if len(points) == 1 or all(p == points[0] for p in points):
        return Point(points[0]).buffer(width / 2.0, quad_segs=QUAD_SEGS)
    return LineString(points).buffer(width / 2.0, quad_segs=QUAD_SEGS)


def segments(starts: Sequence[Point2], ends: Sequence[Point2],
             widths: Sequence[float]) -> List[BaseGeometry]:
    """Return the areas of many straight segments with round ends (vectorized)."""
    if not len(starts):
        return []
    lines = shapely.linestrings(
        [[s, e] for s, e in zip(starts, ends)]
    )
    halves = [w / 2.0 for w in widths]
    return list(shapely.buffer(lines, halves, quad_segs=QUAD_SEGS))


def disks(centers: Sequence[Point2], diameters: Sequence[float]) -> List[BaseGeometry]:
    """Return the areas of many circles (vectorized)."""
    if not len(centers):
        return []
    points = shapely.points(list(centers))
    return list(shapely.buffer(points, [d / 2.0 for d in diameters], quad_segs=QUAD_SEGS))


def circle(center: Point2, radius: float) -> Polygon:
    return Point(center).buffer(radius, quad_segs=QUAD_SEGS)


def circle_points(center: Point2, radius: float) -> List[Point2]:
    """Return a closed list of points on a circle."""
    ring = circle(center, radius).exterior
    return list(ring.coords)


def oblong(center: Point2, size_x: float, size_y: float, angle_deg: float) -> BaseGeometry:
    """Return an oblong (slot) shape. The angle is counterclockwise in KiCad terms."""
    width = min(size_x, size_y)
    length = max(size_x, size_y) - width
    if length <= 0:
        return circle(center, width / 2.0)
    half = length / 2.0
    # KiCad angles are counterclockwise on screen. The Y axis goes down.
    theta = math.radians(angle_deg if size_x >= size_y else angle_deg + 90.0)
    dx, dy = half * math.cos(theta), -half * math.sin(theta)
    cx, cy = center
    return stroke([(cx - dx, cy - dy), (cx + dx, cy + dy)], width)


def polygonal(geometry: BaseGeometry) -> BaseGeometry:
    """Make a geometry valid and keep only its polygon parts.

    KiCad gives zone fills as "fractured" polygons, with zero-width bridges
    from holes to the outline. make_valid changes these into normal polygons
    with holes.
    """
    if geometry.is_empty:
        return geometry
    if not geometry.is_valid:
        geometry = shapely.make_valid(geometry)
    if geometry.geom_type in ("Polygon", "MultiPolygon"):
        return geometry
    parts = [p for p in shapely.get_parts(geometry) if p.geom_type in ("Polygon", "MultiPolygon")]
    return shapely.union_all(parts) if parts else Polygon()


def polygon(outline: Sequence[Point2], holes: Iterable[Sequence[Point2]] = ()) -> BaseGeometry:
    """Return a valid polygon from an outline and holes."""
    holes = [h for h in holes if len(h) >= 3]
    if len(outline) < 3:
        return Polygon()
    return polygonal(Polygon(outline, holes))
