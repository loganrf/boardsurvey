"""Read the board from KiCad through kipy (docs/SPEC.md, section 6.3).

This module changes kipy objects into plain shapely geometry in millimeters.
It does not change the board. Refer to overlay.py for the changes.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import shapely
from shapely.geometry import LineString, Polygon
from shapely.geometry.base import BaseGeometry

from kipy.board_types import (
    ArcTrack,
    BoardArc,
    BoardBezier,
    BoardCircle,
    BoardPolygon,
    BoardRectangle,
    BoardSegment,
    BoardShape,
    Track,
)
from kipy.proto.board import board_commands_pb2, board_types_pb2
from kipy.proto.board.board_types_pb2 import BoardLayer
from kipy.util.board_layer import COPPER_LAYERS, is_copper_layer

from . import geometry as G
from .grid import Cancelled
from .model import BoardSnapshot, FootprintInfo, Layer, Settings

log = logging.getLogger("boardsurvey")

Progress = Callable[[float, str], None]
Cancel = Callable[[], bool]

NM_TO_MM = 1e-6
COPPER_ORDER = {layer: index for index, layer in enumerate(COPPER_LAYERS)}


def mm(vector) -> Tuple[float, float]:
    return vector.x * NM_TO_MM, vector.y * NM_TO_MM


# ---------------------------------------------------------------------------
# Polygons and shapes
# ---------------------------------------------------------------------------


def polyline_points(polyline) -> List[Tuple[float, float]]:
    """Return the points of a kipy PolyLine. Arc nodes become short segments."""
    points: List[Tuple[float, float]] = []
    for node in polyline.nodes:
        if node.has_point:
            points.append(mm(node.point))
        elif node.has_arc:
            arc = node.arc
            part = G.arc_points(mm(arc.start), mm(arc.mid), mm(arc.end))
            if points and points[-1] == part[0]:
                part = part[1:]
            points += part
    return points


def polygon_with_holes(polygon) -> BaseGeometry:
    """Return a valid shapely geometry for a kipy PolygonWithHoles."""
    outline = polyline_points(polygon.outline)
    holes = [polyline_points(hole) for hole in polygon.holes]
    return G.polygon(outline, holes)


def _closed(points: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    return points if points and points[0] == points[-1] else points + points[:1]


def shape_lines(shape: BoardShape) -> List[BaseGeometry]:
    """Return the center lines of a graphic shape. Used for Edge.Cuts."""
    if isinstance(shape, BoardSegment):
        return [LineString([mm(shape.start), mm(shape.end)])]
    if isinstance(shape, BoardArc):
        return [LineString(G.arc_points(mm(shape.start), mm(shape.mid), mm(shape.end)))]
    if isinstance(shape, BoardCircle):
        return [LineString(G.circle_points(mm(shape.center), shape.radius() * NM_TO_MM))]
    if isinstance(shape, BoardRectangle):
        (x0, y0), (x1, y1) = mm(shape.top_left), mm(shape.bottom_right)
        return [LineString([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)])]
    if isinstance(shape, BoardPolygon):
        lines = []
        for polygon in shape.polygons:
            lines.append(LineString(_closed(polyline_points(polygon.outline))))
            lines += [LineString(_closed(polyline_points(h))) for h in polygon.holes]
        return [line for line in lines if len(line.coords) >= 2]
    if isinstance(shape, BoardBezier):
        return [LineString(G.bezier_points(mm(shape.start), mm(shape.control1),
                                           mm(shape.control2), mm(shape.end)))]
    return []


def shape_area(shape: BoardShape) -> BaseGeometry:
    """Return the copper area of a graphic shape on a copper layer."""
    width = shape.attributes.stroke.width * NM_TO_MM
    filled = shape.attributes.fill.filled
    if isinstance(shape, BoardSegment):
        return G.stroke([mm(shape.start), mm(shape.end)], width)
    if isinstance(shape, BoardArc):
        return G.stroke(G.arc_points(mm(shape.start), mm(shape.mid), mm(shape.end)), width)
    if isinstance(shape, BoardBezier):
        return G.stroke(G.bezier_points(mm(shape.start), mm(shape.control1),
                                        mm(shape.control2), mm(shape.end)), width)

    if isinstance(shape, BoardCircle):
        center, radius = mm(shape.center), shape.radius() * NM_TO_MM
        inside = G.circle(center, radius)
        edge = G.stroke(G.circle_points(center, radius), width)
    elif isinstance(shape, BoardRectangle):
        (x0, y0), (x1, y1) = mm(shape.top_left), mm(shape.bottom_right)
        ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
        inside = G.polygon(ring)
        edge = G.stroke(ring, width)
    elif isinstance(shape, BoardPolygon):
        polygons = list(shape.polygons)
        if not polygons:
            return Polygon()
        inside = shapely.union_all([polygon_with_holes(p) for p in polygons])
        edge = shapely.union_all([G.stroke(_closed(polyline_points(p.outline)), width)
                                  for p in polygons])
    else:
        return Polygon()
    return shapely.union_all([inside, edge]) if filled else edge


# ---------------------------------------------------------------------------
# Vias
# ---------------------------------------------------------------------------


def copper_span(start: int, end: int) -> List[int]:
    """Return the copper layers from start to end (both included), in stack order."""
    a, b = COPPER_ORDER.get(start), COPPER_ORDER.get(end)
    if a is None or b is None:
        return list(COPPER_LAYERS)
    if a > b:
        a, b = b, a
    return list(COPPER_LAYERS[a:b + 1])


def via_diameter(via, layer: int) -> float:
    """Return the via pad diameter (mm) on a layer, for each padstack mode."""
    padstack = via.padstack
    entries = list(padstack.copper_layers)
    if not entries:
        return 0.0
    mode = padstack.type
    entry = None
    if mode == board_types_pb2.PadStackType.PST_CUSTOM:
        entry = padstack.copper_layer(layer)
    elif mode == board_types_pb2.PadStackType.PST_FRONT_INNER_BACK:
        if layer in (BoardLayer.BL_F_Cu, BoardLayer.BL_B_Cu):
            key = layer
        else:
            key = BoardLayer.BL_In1_Cu
        entry = padstack.copper_layer(key)
    entry = entry or entries[0]
    return entry.size.x * NM_TO_MM


# ---------------------------------------------------------------------------
# Board
# ---------------------------------------------------------------------------


def copper_layers(board) -> List[Layer]:
    """Return the enabled copper layers of the board, in stack order."""
    enabled = [layer for layer in board.get_enabled_layers() if is_copper_layer(layer)]
    enabled.sort(key=lambda layer: COPPER_ORDER.get(layer, 999))
    layers = []
    for layer in enabled:
        try:
            name = board.get_layer_name(layer)
        except Exception:  # Older KiCad: use the canonical name.
            log.exception("Cannot read the name of layer %s", layer)
            name = BoardLayer.Name(layer).replace("BL_", "").replace("_", ".")
        layers.append(Layer(int(layer), name))
    return layers


def footprint_info(footprint) -> FootprintInfo:
    """Return the data of a footprint that the filters use (section 6.5)."""
    try:
        reference = footprint.reference_field.text.value
    except Exception:
        reference = ""
    try:
        library = str(footprint.definition.id)
    except Exception:
        library = ""
    attributes = getattr(footprint, "attributes", None)
    return FootprintInfo(
        reference=reference,
        library="" if library == ":" else library,
        not_in_schematic=bool(getattr(attributes, "not_in_schematic", False)),
        exclude_from_bom=bool(getattr(attributes, "exclude_from_bill_of_materials", False)),
        do_not_populate=bool(getattr(attributes, "do_not_populate", False)),
    )


def selected_references(board) -> List[str]:
    """Return the references of the footprints that are selected in the PCB Editor (FIL-3)."""
    from kipy.board_types import FootprintInstance
    from kipy.proto.common.types.enums_pb2 import KiCadObjectType

    items = board.get_selection(types=[KiCadObjectType.KOT_PCB_FOOTPRINT])
    references = [footprint_info(item).reference for item in items
                  if isinstance(item, FootprintInstance)]
    return sorted({r for r in references if r}, key=natural_key)


def natural_key(text: str):
    """Sort key: "H2" before "H10"."""
    import re

    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", text)]


def pad_layers(board, pads: Sequence, layers: Sequence[int]) -> Dict[str, set]:
    """Return {pad ID: the layers where the pad has copper}.

    KiCad answers with PAD::FlashLayer: the pad layer set, the removal of
    unconnected inner layers, and NPTH pads without copper. If the call
    fails, the plugin uses the layer set of the pad (no copper for NPTH pads).
    """
    if not pads or not layers:
        return {}
    try:
        presence = board.check_padstack_presence_on_layers(pads, layers)
        return {pad.id.value: {layer for layer, present in presence.get(pad, {}).items() if present}
                for pad in pads}
    except Exception:
        log.exception("check_padstack_presence_on_layers failed for pads; using the pad layer sets")
    wanted = set(layers)
    return {pad.id.value: (set() if pad.pad_type == board_types_pb2.PadType.PT_NPTH
                           else wanted.intersection(pad.padstack.layers))
            for pad in pads}


def _zone_label(zone, names: Dict[int, str]) -> str:
    if zone.name:
        return zone.name
    layers = ", ".join(names.get(layer, str(layer)) for layer in zone.layers)
    return f"zone on {layers}" if layers else "zone"


def read_board(board, progress: Optional[Progress] = None,
               cancel: Optional[Cancel] = None, settings: Optional[Settings] = None) -> BoardSnapshot:
    """Read the board data that the analysis needs (all copper layers).

    The footprint filters of the settings (section 6.5) decide which
    footprints are obstacles. The other settings do not change the data.
    """
    report = progress or (lambda fraction, text: None)
    settings = settings or Settings()

    def step(fraction: float, text: str) -> None:
        if cancel is not None and cancel():
            raise Cancelled()
        report(fraction, text)

    step(0.0, "Reading the layers")
    layers = copper_layers(board)
    ids = [layer.id for layer in layers]
    id_set = set(ids)
    names = {layer.id: layer.name for layer in layers}
    routing: Dict[int, List[BaseGeometry]] = defaultdict(list)
    zones: Dict[int, List[BaseGeometry]] = defaultdict(list)
    warnings: List[str] = []

    # Tracks
    step(0.1, "Reading the tracks")
    straight: Dict[int, Tuple[list, list, list]] = defaultdict(lambda: ([], [], []))
    for track in board.get_tracks():
        if track.layer not in id_set:
            continue
        if isinstance(track, ArcTrack):
            points = G.arc_points(mm(track.start), mm(track.mid), mm(track.end))
            routing[track.layer].append(G.stroke(points, track.width * NM_TO_MM))
        elif isinstance(track, Track):
            starts, ends, widths = straight[track.layer]
            starts.append(mm(track.start))
            ends.append(mm(track.end))
            widths.append(track.width * NM_TO_MM)
    for layer, (starts, ends, widths) in straight.items():
        routing[layer] += G.segments(starts, ends, widths)

    # Vias: the pad on each layer where the via has copper.
    step(0.25, "Reading the vias")
    vias = list(board.get_vias())
    presence = None
    if vias and ids:
        try:
            presence = board.check_padstack_presence_on_layers(vias, ids)
        except Exception:
            log.exception("check_padstack_presence_on_layers failed; using the drill span")
    via_centers: Dict[int, Tuple[list, list]] = defaultdict(lambda: ([], []))
    for via in vias:
        if presence is not None and via in presence:
            on = [layer for layer, present in presence[via].items() if present]
        else:
            drill = via.padstack.drill
            on = [layer for layer in copper_span(drill.start_layer, drill.end_layer)
                  if layer in id_set]
        for layer in on:
            diameter = via_diameter(via, layer)
            if diameter > 0:
                centers, diameters = via_centers[layer]
                centers.append(mm(via.position))
                diameters.append(diameter)
    for layer, (centers, diameters) in via_centers.items():
        routing[layer] += G.disks(centers, diameters)

    # Footprints: the filters make some footprints obstacles (FIL-1).
    step(0.35, "Reading the footprints")
    footprints = list(board.get_footprints())
    excluded_pads = set()
    excluded_refs: List[str] = []
    footprint_shapes: List[Tuple[BoardShape, bool]] = []
    for footprint in footprints:
        info = footprint_info(footprint)
        excluded = settings.excludes(info)
        definition = footprint.definition
        if excluded:
            excluded_refs.append(info.reference or "?")
            excluded_pads.update(pad.id.value for pad in definition.pads)
        footprint_shapes += [(shape, excluded) for shape in definition.shapes]

    # Pads: KiCad gives the pad shape for each layer. kipy does not tell
    # which pad a polygon is for, so each group of pads has its own call.
    step(0.4, "Reading the pads")
    pads = list(board.get_pads())
    npth_holes: List[BaseGeometry] = []
    groups: Dict[str, list] = {"excluded": [], "tht": [], "other": []}
    for pad in pads:
        if pad.pad_type == board_types_pb2.PadType.PT_NPTH:
            drill = pad.padstack.drill
            size = drill.diameter
            if size.x > 0:
                if drill.shape == board_types_pb2.DrillShape.DS_OBLONG:
                    hole = G.oblong(mm(pad.position), size.x * NM_TO_MM, size.y * NM_TO_MM,
                                    pad.padstack.angle.degrees)
                else:
                    hole = G.circle(mm(pad.position), size.x * NM_TO_MM / 2.0)
                npth_holes.append(hole)
        if pad.id.value in excluded_pads:
            groups["excluded"].append(pad)
        elif pad.pad_type == board_types_pb2.PadType.PT_PTH:
            groups["tht"].append(pad)
        else:
            groups["other"].append(pad)
    obstacles: Dict[int, List[BaseGeometry]] = defaultdict(list)
    tht_pads: Dict[int, List[BaseGeometry]] = defaultdict(list)
    targets = {"excluded": obstacles, "tht": tht_pads, "other": routing}
    on_layer = pad_layers(board, pads, ids)
    if pads:
        for i, layer in enumerate(ids):
            step(0.4 + 0.2 * i / len(ids), f"Reading the pads on {names[layer]}")
            for group, members in groups.items():
                # KiCad gives a pad shape for each layer that it is asked for,
                # also where the pad has no copper. Send only the pads on this layer.
                members = [pad for pad in members if layer in on_layer.get(pad.id.value, ())]
                if not members:
                    continue
                for polygon in board.get_pad_shapes_as_polygons(members, layer):
                    if polygon is not None:
                        targets[group][layer].append(polygon_with_holes(polygon))

    # Zones: copper zones go to "zones" (IN-6), teardrops go to "routing".
    step(0.6, "Reading the zones")
    unfilled: List[Tuple[str, List[int]]] = []
    for zone in board.get_zones():
        zone_type = zone.type
        if zone_type not in (board_types_pb2.ZoneType.ZT_COPPER,
                             board_types_pb2.ZoneType.ZT_TEARDROP):
            continue
        on_selected = [layer for layer in zone.layers if layer in id_set]
        if not on_selected:
            continue
        if zone_type == board_types_pb2.ZoneType.ZT_COPPER and not zone.filled:
            unfilled.append((_zone_label(zone, names), on_selected))
            continue
        target = zones if zone_type == board_types_pb2.ZoneType.ZT_COPPER else routing
        for layer, polygons in zone.filled_polygons.items():
            if layer in id_set:
                target[layer] += [polygon_with_holes(p) for p in polygons]

    # Graphic shapes: Edge.Cuts outline, and shapes on copper layers.
    step(0.75, "Reading the board outline and graphic shapes")
    shapes = [(shape, False) for shape in board.get_shapes()] + footprint_shapes
    edge_lines: List[BaseGeometry] = []
    for shape, excluded in shapes:
        layer = shape.layer
        if layer == BoardLayer.BL_Edge_Cuts:
            edge_lines += shape_lines(shape)
        elif layer in id_set:
            area = shape_area(shape)
            if not area.is_empty:
                (obstacles if excluded else routing)[layer].append(area)

    # Copper text is not part of the analysis (docs/SPEC.md, section 6.3).
    try:
        texts = [t for t in board.get_text() if getattr(t, "layer", None) in id_set]
        if texts:
            warnings.append(f"The analysis ignores text on copper layers ({len(texts)} items).")
    except Exception:
        log.exception("Cannot read the board text")

    step(0.9, "Reading the board properties")
    origin = None
    try:
        origin = mm(board.get_origin(board_commands_pb2.BoardOriginType.BOT_GRID))
    except Exception:
        log.exception("Cannot read the grid origin")

    board_file, project_dir = "", ""
    try:
        board_file = board.document.board_filename
        project_dir = board.document.project.path
    except Exception:
        log.exception("Cannot read the board file name")

    report(1.0, "Board read")
    return BoardSnapshot(
        name=board.name,
        layers=layers,
        edge_lines=edge_lines,
        npth_holes=npth_holes,
        routing=dict(routing),
        zones=dict(zones),
        tht_pads=dict(tht_pads),
        obstacles=dict(obstacles),
        excluded=sorted(excluded_refs, key=natural_key),
        unfilled_zones=unfilled,
        grid_origin=origin,
        board_file=board_file,
        project_dir=project_dir,
        warnings=warnings,
    )
