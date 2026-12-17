"""Synthetic boards for the tests (no KiCad necessary)."""

import random

import shapely
from shapely.geometry import LineString, box

from boardsurvey import geometry as G
from boardsurvey.model import BoardSnapshot, Layer

LAYER_NAMES = ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"]


def rectangle_outline(x0, y0, x1, y1):
    points = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    return [LineString([a, b]) for a, b in zip(points, points[1:])]


def layers(count):
    names = LAYER_NAMES[:count - 1] + ["B.Cu"] if count > 1 else ["F.Cu"]
    return [Layer(i, name) for i, name in enumerate(names)]


def reference_board(seed=1, width=100.0, height=80.0, layer_count=6, tracks=2000, vias=500,
                    plane_layers=(1, 4)):
    """The PRF-1 reference board of docs/SPEC.md, section 11."""
    rng = random.Random(seed)
    board_layers = layers(layer_count)
    routing = {layer.id: [] for layer in board_layers}

    starts, ends, widths, owners = [], [], [], []
    for _ in range(tracks):
        x, y = rng.uniform(1, width - 1), rng.uniform(1, height - 1)
        length = rng.uniform(1, 20)
        dx, dy = rng.choice([(1, 0), (0, 1), (0.7071, 0.7071), (0.7071, -0.7071)])
        ex = min(max(x + dx * length, 0.5), width - 0.5)
        ey = min(max(y + dy * length, 0.5), height - 0.5)
        starts.append((x, y))
        ends.append((ex, ey))
        widths.append(rng.choice([0.1, 0.15, 0.2, 0.25]))
        owners.append(rng.choice([l.id for l in board_layers if l.id not in plane_layers]))
    for geom, owner in zip(G.segments(starts, ends, widths), owners):
        routing[owner].append(geom)

    centers = [(rng.uniform(1, width - 1), rng.uniform(1, height - 1)) for _ in range(vias)]
    via_disks = G.disks(centers, [0.45] * vias)
    for layer in board_layers:
        routing[layer.id] += via_disks

    clearances = shapely.union_all(G.disks(centers, [1.0] * vias))
    plane = box(0.3, 0.3, width - 0.3, height - 0.3).difference(clearances)
    zones = {layer_id: [plane] for layer_id in plane_layers}

    return BoardSnapshot("reference.kicad_pcb", board_layers,
                         edge_lines=rectangle_outline(0, 0, width, height),
                         routing=routing, zones=zones)
